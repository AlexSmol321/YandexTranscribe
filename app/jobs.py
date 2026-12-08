"""Очередь задач распознавания и фоновый обработчик."""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import llm, local_ai, local_stt, media, offline, pricing, stt
from .config import Config
from .db import execute, get_db, query_all, query_one, utcnow

log = logging.getLogger("transcribe.jobs")

_queue: queue.Queue[str] = queue.Queue()
_stop = threading.Event()
_worker: threading.Thread | None = None
_started = threading.Lock()


def new_id() -> str:
    return uuid.uuid4().hex[:20]


def audio_path(job_id: str):
    return Config.AUDIO_DIR / f"{job_id}.m4a"


def update_job(job_id: str, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = utcnow()
    columns = ", ".join(f"{name} = ?" for name in fields)
    execute(f"UPDATE jobs SET {columns} WHERE id = ?", (*fields.values(), job_id))


def get_job(job_id: str) -> dict | None:
    row = query_one(
        "SELECT j.*, u.login AS owner, (j.stt_cost + j.llm_cost) AS cost "
        "FROM jobs j LEFT JOIN users u ON u.id = j.user_id WHERE j.id = ?",
        (job_id,),
    )
    if row:
        try:
            row["segments_list"] = json.loads(row.get("segments") or "[]")
        except json.JSONDecodeError:
            row["segments_list"] = []
        row["audio"] = audio_path(job_id).exists()
    return row


def list_jobs(user_id: int | None, limit: int = 100) -> list[dict]:
    if user_id is None:
        return query_all(
            "SELECT j.*, u.login AS owner, (j.stt_cost + j.llm_cost) AS cost "
            "FROM jobs j LEFT JOIN users u ON u.id = j.user_id "
            "ORDER BY j.created_at DESC LIMIT ?", (limit,),
        )
    return query_all(
        "SELECT j.*, u.login AS owner, (j.stt_cost + j.llm_cost) AS cost "
        "FROM jobs j LEFT JOIN users u ON u.id = j.user_id "
        "WHERE j.user_id = ? ORDER BY j.created_at DESC LIMIT ?", (user_id, limit),
    )


def stats(user_id: int | None) -> dict:
    where = "" if user_id is None else "WHERE user_id = ?"
    params: tuple = () if user_id is None else (user_id,)
    row = query_one(
        f"SELECT COUNT(*) AS jobs, COALESCE(SUM(duration), 0) AS seconds, "
        f"COALESCE(SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), 0) AS done, "
        f"COALESCE(SUM(stt_cost), 0) AS stt_rub, COALESCE(SUM(llm_cost), 0) AS llm_rub "
        f"FROM jobs {where}", params,
    ) or {}
    return {
        "jobs": int(row.get("jobs") or 0),
        "done": int(row.get("done") or 0),
        "minutes": int((row.get("seconds") or 0) // 60),
        "rub": round(float(row.get("stt_rub") or 0) + float(row.get("llm_rub") or 0), 2),
        "stt_rub": round(float(row.get("stt_rub") or 0), 2),
        "llm_rub": round(float(row.get("llm_rub") or 0), 2),
    }


def create_job(user_id: int, source: Path, filename: str, language: str, size: int) -> str:
    job_id = new_id()
    target = Config.UPLOAD_DIR / f"{job_id}.bin"
    source.replace(target)
    title = Path(filename).stem.replace("_", " ").strip()[:120] or "Запись"
    now = utcnow()
    execute(
        "INSERT INTO jobs (id, user_id, title, filename, language, status, stage, progress, "
        "size, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'queued', 'В очереди', 0, ?, ?, ?)",
        (job_id, user_id, title, filename[:200], language, size, now, now),
    )
    _queue.put(job_id)
    return job_id


def delete_job(job_id: str) -> None:
    execute("DELETE FROM ai_runs WHERE job_id = ?", (job_id,))
    execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    for suffix in (".bin", ".wav"):
        (Config.UPLOAD_DIR / f"{job_id}{suffix}").unlink(missing_ok=True)
        (Config.TMP_DIR / f"{job_id}{suffix}").unlink(missing_ok=True)
    audio_path(job_id).unlink(missing_ok=True)


# ------------------------------------------------------------------ обработка

def _process(job_id: str) -> None:
    job = get_job(job_id)
    if not job:
        return
    source = Config.UPLOAD_DIR / f"{job_id}.bin"
    try:
        if not source.exists():
            raise RuntimeError("файл записи не найден на диске")

        update_job(job_id, status="processing", stage="Проверяем файл", progress=2)
        duration = media.probe_duration(source)
        if duration <= 0:
            raise RuntimeError("пустая или повреждённая запись")
        if duration > Config.MAX_DURATION_MIN * 60:
            raise RuntimeError(f"запись длиннее {Config.MAX_DURATION_MIN} минут — уменьшите файл")
        update_job(job_id, duration=round(duration, 2))

        from .settings_store import get_setting
        from .settings_store import pricing as pricing_settings
        provider = (get_setting("stt_provider") or "yandex").lower()
        local = provider == "local"
        engine = "local" if local else "yandex"
        update_job(job_id, engine=engine)

        last_update = [0.0]
        stage_text = "Распознаём локально (Whisper)" if local else "Распознаём речь"

        def progress(percent: int) -> None:
            now = time.time()
            if now - last_update[0] < 0.6:
                return
            last_update[0] = now
            value = 10 + int(max(0, min(100, percent)) * 0.82) if local else min(95, percent)
            update_job(job_id, progress=max(6, value), stage=stage_text)

        if local:
            model = get_setting("local_model") or offline.DEFAULT_MODEL
            if not offline.model_ready(model):
                raise RuntimeError(
                    "Локальная модель не скачана — откройте «Настройки → Офлайн-распознавание»"
                )
            update_job(job_id, stage="Распознаём локально (Whisper)", progress=10)
            result = local_stt.transcribe(
                source, duration, job["language"], model, progress_cb=progress,
            )
            billed, stt_cost = 0, 0.0
        else:
            api_key, folder_id, auth_type = _yandex()
            if not api_key:
                raise RuntimeError("Не задан API-ключ Yandex — откройте «Настройки» и сохраните ключ")
            update_job(job_id, stage="Готовим аудио", progress=6)
            result = stt.transcribe_file(
                source, duration, job["language"], api_key, folder_id, auth_type,
                progress_cb=progress,
            )
            billed = result.get("billed_seconds") or pricing.stt_billed_seconds([duration])
            stt_price, _ = pricing_settings()
            stt_cost = pricing.stt_cost_rub(billed, stt_price)

        segments = [s for s in result["segments"] if s.get("text")]
        if not segments and not result.get("text"):
            raise RuntimeError("Речь в записи не распознана")
        transcript = result.get("text") or build_transcript(segments)

        update_job(job_id, stage="Готовим аудио для прослушивания", progress=96)
        try:
            media.make_playback(source, audio_path(job_id))
        except Exception as exc:  # noqa: BLE001 — без плеера запись всё равно полезна
            log.warning("playback audio failed for %s: %s", job_id, exc)

        update_job(
            job_id, status="done", stage="Готово", progress=100, engine=engine,
            transcript=transcript, segments=json.dumps(segments, ensure_ascii=False),
            stt_billed=billed, stt_cost=stt_cost,
            finished_at=utcnow(),
        )
        log.info("job %s done: %.1f s, %d segments", job_id, duration, len(segments))
    except Exception as exc:  # noqa: BLE001 — любую ошибку показываем пользователю
        message = str(exc) or exc.__class__.__name__
        log.exception("job %s failed: %s", job_id, message)
        update_job(job_id, status="error", stage="Ошибка", error=message, finished_at=utcnow())
    finally:
        source.unlink(missing_ok=True)


def build_transcript(segments: list[dict]) -> str:
    paragraphs: list[str] = []
    current: list[str] = []
    length = 0
    for segment in segments:
        text = (segment.get("text") or "").strip()
        if not text:
            continue
        current.append(text)
        length += len(text)
        if length >= 700:
            paragraphs.append(" ".join(current))
            current, length = [], 0
    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(paragraphs)


def _yandex() -> tuple[str, str, str]:
    from .settings_store import yandex_credentials
    return yandex_credentials()


def _loop() -> None:
    while not _stop.is_set():
        try:
            job_id = _queue.get(timeout=0.5)
        except queue.Empty:
            continue
        if _stop.is_set():
            break
        try:
            _process(job_id)
        except Exception:  # noqa: BLE001 — воркер не должен умирать
            log.exception("unhandled error in worker")


def start_worker() -> None:
    global _worker
    with _started:
        if _worker and _worker.is_alive():
            return
        with get_db() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'error', stage = 'Ошибка', "
                "error = 'Сервис перезапускался во время обработки — загрузите запись заново', "
                "updated_at = ? WHERE status = 'processing'",
                (utcnow(),),
            )
            pending = [r["id"] for r in conn.execute("SELECT id FROM jobs WHERE status = 'queued'").fetchall()]
        _stop.clear()
        _worker = threading.Thread(target=_loop, name="stt-worker", daemon=True)
        _worker.start()
        for job_id in pending:
            _queue.put(job_id)
        log.info("worker started, queued jobs: %d", len(pending))


def stop_worker() -> None:
    _stop.set()
    if _worker:
        _worker.join(timeout=8)


# ------------------------------------------------------------------ ИИ

def run_ai(job: dict, action: str, prompt: str) -> dict:
    from .settings_store import ai_provider, deepseek_credentials, yandex_ai_credentials
    from .settings_store import pricing as pricing_settings

    provider = ai_provider()
    local = provider == "local"
    if provider == "yandex":
        api_key, folder, short_model = yandex_ai_credentials()
        if not api_key or not folder:
            raise llm.LlmError(
                "YandexGPT не настроен: добавьте API-ключ и Folder ID в «Настройки → Yandex AI»"
            )
        base_url = "https://ai.api.cloud.yandex.net/v1"
        model = f"gpt://{folder}/{short_model}"
        thinking = False
        display_model = short_model
        max_chars = 24000
    elif provider == "local":
        api_key, base_url, model, thinking = "local", "http://127.0.0.1:11435/v1", "local", False
        try:
            local_ai.ensure_server()
        except Exception as exc:  # noqa: BLE001
            raise llm.LlmError(f"Локальный ИИ не запустился: {exc}") from exc
        display_model = "local"
        max_chars = 12000
    else:
        api_key, base_url, model, thinking = deepseek_credentials()
        if not api_key:
            raise llm.LlmError("Не задан API-ключ DeepSeek — откройте «Настройки» и сохраните ключ")
        if local_ai.is_managed_url(base_url):
            try:
                local_ai.ensure_server()
            except Exception as exc:  # noqa: BLE001
                raise llm.LlmError(f"Локальный ИИ не запустился: {exc}") from exc
            local = True
            display_model = "local"
            max_chars = 12000
        else:
            display_model = model
            max_chars = None

    started = time.time()
    result = llm.run_action(
        action, job.get("transcript") or "", api_key=api_key, base_url=base_url,
        model=model, thinking=thinking, prompt=prompt, max_chars=max_chars,
    )
    elapsed = int((time.time() - started) * 1000)

    tokens = pricing.token_breakdown(result.get("usage"))
    if provider == "yandex":
        cost_rub = pricing.yandex_ai_cost_rub(display_model, result.get("usage"))
        cost_usd = 0.0
        peak = False
    elif local:
        cost_rub = 0.0
        cost_usd = 0.0
        peak = False
    else:
        _, usd_rub = pricing_settings()
        calc = pricing.deepseek_cost_usd(result["model"], result.get("usage"), datetime.now(timezone.utc))
        cost_usd = calc["usd"]
        cost_rub = pricing.usd_to_rub(cost_usd, usd_rub)
        peak = calc["peak"]

    run_id = new_id()
    execute(
        "INSERT INTO ai_runs (id, job_id, action, prompt, result, error, model, "
        "prompt_tokens, completion_tokens, cached_tokens, cost_usd, cost_rub, created_at, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, job["id"], action, prompt or "", result["content"], display_model,
         tokens["prompt"], tokens["completion"], tokens["cached"], cost_usd, cost_rub,
         utcnow(), elapsed),
    )
    execute(
        "UPDATE jobs SET llm_cost = llm_cost + ?, updated_at = ? WHERE id = ?",
        (cost_rub, utcnow(), job["id"]),
    )
    return {
        "id": run_id,
        "action": action,
        "content": result["content"],
        "model": display_model,
        "usage": result.get("usage") or {},
        "tokens": tokens,
        "cost_usd": cost_usd,
        "cost_rub": cost_rub,
        "peak": peak,
        "provider": provider,
        "duration_ms": elapsed,
    }


def ai_history(job_id: str, limit: int = 20) -> list[dict]:
    return query_all(
        "SELECT * FROM ai_runs WHERE job_id = ? ORDER BY created_at DESC LIMIT ?", (job_id, limit)
    )
