"""Веб-сервис транскрибации: маршруты, вход, настройки, выдача результатов."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import jobs, llm, local_ai, media, offline, pricing, stt
from .config import BASE_DIR, LANGUAGES, Config
from .db import execute, init_db, query_all, query_one, utcnow
from .security import SlidingWindowLimiter, hash_password, login_limiter, make_session, read_session, verify_password
from .settings_store import (
    ai_configured,
    ai_model_label,
    ai_provider,
    configured,
    deepseek_credentials,
    get_setting,
    public_settings,
    set_setting,
    settings_updated,
    yandex_ai_credentials,
    yandex_credentials,
)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("transcribe")

try:
    TZ = ZoneInfo(Config.APP_TZ)
except Exception:  # на Windows без tzdata — фиксированное московское время
    TZ = timezone(timedelta(hours=3))

DIST_DIR = Config.DATA_DIR / "dist"
DIST_FILE = DIST_DIR / "Transcribe-windows.zip"
DIST_META = DIST_DIR / "dist.json"
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# ------------------------------------------------------------------ шаблоны

def fmt_dt(value: str | None) -> str:
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(TZ).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return value


def fmt_duration(seconds: float | int | None) -> str:
    total = int(seconds or 0)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def fmt_money(value, digits: int = 2) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    formatted = f"{amount:,.{digits}f}".replace(",", " ").replace(".", ",")
    return f"{formatted} ₽"


def fmt_size(size: int | None) -> str:
    value = float(size or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            text = f"{value:.0f}" if unit == "Б" else f"{value:.1f}".replace(".", ",")
            return f"{text} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ"


def dist_info() -> dict | None:
    if not DIST_FILE.exists():
        return None
    meta: dict = {}
    if DIST_META.exists():
        try:
            meta = json.loads(DIST_META.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}
    return {
        "size": DIST_FILE.stat().st_size,
        "version": meta.get("version") or Config.VERSION,
        "sha256": meta.get("sha256") or "",
        "uploaded_at": meta.get("uploaded_at") or "",
    }


templates.env.filters["dt"] = fmt_dt
templates.env.filters["duration"] = fmt_duration
templates.env.filters["size"] = fmt_size
templates.env.filters["lang"] = lambda code: dict(LANGUAGES).get(code, code or "—")
templates.env.filters["money"] = lambda value: fmt_money(value, 2)
templates.env.filters["money4"] = lambda value: fmt_money(value, 4)
templates.env.globals.update(
    LANGUAGES=LANGUAGES,
    ACTION_LABELS={k: v["label"] for k, v in llm.ACTIONS.items()},
    VERSION=Config.VERSION,
)

STATUS_LABELS = {
    "queued": "В очереди",
    "processing": "Идёт распознавание",
    "done": "Готово",
    "error": "Ошибка",
}


def ctx(request: Request, **extra) -> dict:
    user = getattr(request.state, "user", None)
    session = getattr(request.state, "session", None)
    data = {
        "request": request,
        "user": user,
        "csrf": session["c"] if session else "",
        "configured": configured(),
        "status_labels": STATUS_LABELS,
        "version": Config.VERSION,
        "local_mode": os.environ.get("TRANSCRIBE_LOCAL") == "1",
        "site_url": (Config.SITE_URL or str(request.base_url).rstrip("/")),
        "og_title": "Транскрибация — расшифровка аудио и видео",
        "og_description": "Yandex SpeechKit, таймкоды и ИИ-протокол встречи. Облачное демо и версия для Windows.",
        "og_image": (Config.SITE_URL or str(request.base_url).rstrip("/")) + "/static/og.png?v=1",
        "message": request.query_params.get("m") or "",
        "message_kind": request.query_params.get("t") or "ok",
    }
    data.update(extra)
    return data


class AuthRedirect(Exception):
    def __init__(self, next_url: str):
        self.next_url = next_url


class CsrfError(Exception):
    pass


@asynccontextmanager
async def lifespan(_: FastAPI):
    Config.ensure_dirs()
    init_db()
    jobs.start_worker()
    log.info("service started, data dir %s", Config.DATA_DIR)
    yield
    local_ai.stop_server()
    jobs.stop_worker()


app = FastAPI(title="Транскрибация", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.middleware("http")
async def session_and_headers(request: Request, call_next):
    session = read_session(request.cookies.get("yt_session"))
    request.state.session = session
    request.state.user = None
    if session:
        request.state.user = query_one(
            "SELECT id, login, role, created_at FROM users WHERE id = ?", (session["u"],)
        )
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path not in ("/", "/login", "/download") and not request.url.path.startswith("/static/"):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'",
    )
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.exception_handler(AuthRedirect)
async def auth_redirect_handler(request: Request, exc: AuthRedirect):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "Требуется вход"}, status_code=401)
    return RedirectResponse(f"/login?next={quote(exc.next_url)}", status_code=303)


@app.exception_handler(CsrfError)
async def csrf_handler(request: Request, exc: CsrfError):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "Сессия устарела, обновите страницу"}, status_code=403)
    return HTMLResponse("<h1>403</h1><p>Сессия устарела, обновите страницу.</p>", status_code=403)


ai_limiter = SlidingWindowLimiter(40, 3600)


def require_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        target = request.url.path
        if request.url.query:
            target += "?" + request.url.query
        raise AuthRedirect(target)
    return user


def require_admin(request: Request) -> dict:
    user = require_user(request)
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Доступно только администратору")
    return user


def check_csrf(request: Request, token: str) -> None:
    session = getattr(request.state, "session", None)
    if not session or not token or not hmac.compare_digest(str(token), session["c"]):
        raise CsrfError()


def safe_next(value: str | None) -> str:
    if not value or not value.startswith("/") or value.startswith("//"):
        return "/"
    return value


def flash(url: str, message: str, kind: str = "ok") -> RedirectResponse:
    sep = "&" if "?" in url else "?"
    return RedirectResponse(f"{url}{sep}m={quote(message[:300])}&t={kind}", status_code=303)


# ------------------------------------------------------------------ вход

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if getattr(request.state, "user", None):
        return RedirectResponse(safe_next(next), status_code=303)
    return templates.TemplateResponse(
        request, "login.html", ctx(request, next_url=safe_next(next), error="")
    )


@app.post("/login")
def login(request: Request, login: str = Form(...), password: str = Form(...), next: str = Form("/")):
    ip = request.client.host if request.client else "unknown"
    if not login_limiter.allow(ip):
        return templates.TemplateResponse(
            request, "login.html",
            ctx(request, next_url=safe_next(next), error="Слишком много попыток. Подождите 10 минут."),
            status_code=429,
        )
    user = query_one("SELECT * FROM users WHERE login = ?", (login.strip().lower(),))
    if not user or not verify_password(password, user["password_hash"]):
        return templates.TemplateResponse(
            request, "login.html",
            ctx(request, next_url=safe_next(next), error="Неверный логин или пароль."),
            status_code=401,
        )
    login_limiter.reset(ip)
    cookie, _ = make_session(user["id"], user["login"], user["role"])
    response = RedirectResponse(safe_next(next), status_code=303)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        "yt_session", cookie, max_age=Config.SESSION_HOURS * 3600,
        httponly=True, samesite="lax", secure=secure, path="/",
    )
    return response


@app.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    check_csrf(request, csrf)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("yt_session", path="/")
    return response


# ------------------------------------------------------------------ инструкция

@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    return templates.TemplateResponse(
        request, "legal.html",
        ctx(request, legal_page="privacy", legal_title="Политика конфиденциальности",
            og_title="Политика конфиденциальности — Транскрибация"),
    )


@app.get("/code-signing", response_class=HTMLResponse)
def code_signing(request: Request):
    return templates.TemplateResponse(
        request, "legal.html",
        ctx(request, legal_page="code-signing", legal_title="Политика подписи кода",
            og_title="Политика подписи кода — Транскрибация"),
    )


@app.get("/guide", response_class=HTMLResponse)
def guide_page(request: Request):
    return templates.TemplateResponse(request, "guide.html", ctx(request))


# ------------------------------------------------------------------ дистрибутив

@app.get("/download", response_class=HTMLResponse)
def download_page(request: Request):
    return templates.TemplateResponse(
        request, "download.html",
        ctx(
            request, dist=dist_info(), max_dist_mb=Config.MAX_DIST_MB,
            og_title="Скачать Transcribe для Windows",
            og_description="Портативная версия сервиса: Python и ffmpeg внутри. Распаковать, запустить, слушать и расшифровывать локально.",
        ),
    )


@app.get("/download/sample")
def download_sample():
    sample = BASE_DIR / "static" / "sample" / "meeting.m4a"
    if not sample.exists():
        raise HTTPException(status_code=404, detail="Тестовая запись не найдена")
    return FileResponse(
        sample, media_type="audio/mp4", filename="test-meeting.m4a",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/download/disable-smart-app-control.reg")
def download_disable_sac():
    path = BASE_DIR / "static" / "disable-smart-app-control.reg"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return FileResponse(
        path, media_type="application/octet-stream",
        filename="disable-smart-app-control.reg",
    )


@app.get("/download/diagnostics.bat")
def download_diagnostics_bat():
    path = BASE_DIR / "static" / "diagnostics.bat"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Диагностика не найдена")
    return FileResponse(path, media_type="application/octet-stream", filename="Transcribe-diagnostics.bat")


@app.get("/download/diagnostics.ps1")
def download_diagnostics_ps1():
    path = BASE_DIR / "static" / "diagnostics.ps1"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Диагностика не найдена")
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename="Transcribe-diagnostics.ps1")


@app.get("/download/windows")
def download_windows():
    info = dist_info()
    if not info:
        raise HTTPException(status_code=404, detail="Дистрибутив ещё не собран")
    return FileResponse(
        DIST_FILE, media_type="application/zip",
        filename="Transcribe-windows.zip",
        headers={"X-Content-Type-Options": "nosniff"},
    )


# ------------------------------------------------------------------ записи

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        return templates.TemplateResponse(
            request, "login.html", ctx(request, next_url="/", error="")
        )
    own_only = None if user["role"] == "admin" else user["id"]
    return templates.TemplateResponse(
        request, "index.html",
        ctx(
            request,
            jobs=jobs.list_jobs(own_only, limit=60),
            stats=jobs.stats(own_only),
            max_mb=Config.MAX_FILE_MB,
            is_admin=user["role"] == "admin",
            stt_provider=get_setting("stt_provider") or "yandex",
        ),
    )


@app.get("/billing", response_class=HTMLResponse)
def billing_page(request: Request):
    require_admin(request)
    total = query_one(
        "SELECT COUNT(*) AS jobs, COALESCE(SUM(duration), 0) AS seconds, "
        "COALESCE(SUM(stt_billed), 0) AS billed, COALESCE(SUM(stt_cost), 0) AS stt, "
        "COALESCE(SUM(llm_cost), 0) AS llm FROM jobs"
    ) or {}
    month_start = datetime.now(TZ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = query_one(
        "SELECT COUNT(*) AS jobs, COALESCE(SUM(stt_cost), 0) AS stt, "
        "COALESCE(SUM(llm_cost), 0) AS llm FROM jobs WHERE created_at >= ?",
        (month_start.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z"),),
    ) or {}
    rows = query_all(
        "SELECT id, title, status, duration, stt_billed, stt_cost, llm_cost, created_at "
        "FROM jobs ORDER BY created_at DESC LIMIT 200"
    )
    by_action = query_all(
        "SELECT action, COUNT(*) AS n, COALESCE(SUM(cost_rub), 0) AS rub, "
        "COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens, "
        "COALESCE(SUM(completion_tokens), 0) AS completion_tokens "
        "FROM ai_runs GROUP BY action ORDER BY rub DESC"
    )
    stt_price, usd_rub = get_setting("pricing_stt_per_15s"), get_setting("pricing_usd_rub")
    return templates.TemplateResponse(
        request, "billing.html",
        ctx(
            request,
            total=total,
            month=month,
            rows=rows,
            by_action=by_action,
            action_labels={k: v["label"] for k, v in llm.ACTIONS.items()},
            stt_price=stt_price,
            usd_rub=usd_rub,
            deepseek_pricing=pricing.DEEPSEEK_PRICING,
            yandex_pricing=pricing.YANDEX_AI_RATES,
            month_label=month_start.strftime("%m.%Y"),
        ),
    )


@app.post("/jobs")
async def upload_job(
    request: Request,
    file: UploadFile = File(...),
    language: str = Form("ru-RU"),
    csrf: str = Form(""),
):
    user = require_user(request)
    check_csrf(request, csrf or request.headers.get("x-csrf-token", ""))
    wants_json = request.headers.get("x-requested-with") == "XMLHttpRequest"

    filename = (file.filename or "audio").strip()
    suffix = Path(filename).suffix.lower()
    allowed_lang = {code for code, _ in LANGUAGES}
    if language not in allowed_lang:
        language = "ru-RU"

    def fail(message: str, status: int = 400):
        if wants_json:
            return JSONResponse({"error": message}, status_code=status)
        return flash("/", message, "err")

    if suffix not in Config.ALLOWED_EXT:
        await file.close()
        return fail("Неподдерживаемый формат файла. Загрузите MP3, WAV, M4A, OGG, MP4 или MOV.")

    tmp = Config.TMP_DIR / f"upload_{os.getpid()}_{utcnow().replace(':', '').replace('-', '')}.part"
    size = 0
    limit = Config.MAX_FILE_MB * 1024 * 1024
    try:
        with tmp.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"Файл больше {Config.MAX_FILE_MB} МБ")
                handle.write(chunk)
    except ValueError as exc:
        tmp.unlink(missing_ok=True)
        return fail(str(exc), 413)
    except Exception:
        tmp.unlink(missing_ok=True)
        log.exception("upload failed")
        return fail("Не удалось сохранить файл, попробуйте ещё раз")
    finally:
        await file.close()

    if size == 0:
        tmp.unlink(missing_ok=True)
        return fail("Файл пустой")

    job_id = jobs.create_job(user["id"], tmp, filename, language, size)
    log.info("job %s queued by %s (%s, %.1f MB)", job_id, user["login"], language, size / 1048576)
    if wants_json:
        return JSONResponse({"job_id": job_id}, status_code=201)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str):
    user = require_user(request)
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    if user["role"] != "admin" and job["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Нет доступа к этой записи")
    return templates.TemplateResponse(
        request, "job.html",
        ctx(
            request,
            job=job,
            paragraphs=group_segments(job.get("segments_list") or []),
            ai_runs=jobs.ai_history(job_id),
            actions=llm.ACTIONS,
            ai_ready=ai_configured(),
            ai_provider=ai_provider(),
            model=ai_model_label(),
            thinking=(ai_provider() == "deepseek" and get_setting("deepseek_thinking") == "1"),
        ),
    )


@app.get("/jobs/{job_id}/audio")
def job_audio(request: Request, job_id: str):
    user = require_user(request)
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    if user["role"] != "admin" and job["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Нет доступа")
    path = jobs.audio_path(job_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Аудио для этой записи не сохранено")
    return FileResponse(
        path, media_type="audio/mp4",
        headers={"Cache-Control": "private, max-age=0, no-cache", "Accept-Ranges": "bytes"},
    )


@app.get("/api/jobs/{job_id}/status")
def job_status(request: Request, job_id: str):
    user = require_user(request)
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    if user["role"] != "admin" and job["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Нет доступа")
    return {
        "id": job["id"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": job["progress"],
        "error": job["error"],
        "duration": job["duration"],
        "engine": job.get("engine") or "yandex",
        "segments": len(job.get("segments_list") or []),
    }


@app.post("/jobs/{job_id}/delete")
def delete_job(request: Request, job_id: str, csrf: str = Form("")):
    user = require_user(request)
    check_csrf(request, csrf)
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    if user["role"] != "admin" and job["user_id"] != user["id"]:
        raise HTTPException(status_code=403)
    jobs.delete_job(job_id)
    return flash("/", "Запись удалена", "ok")


# ------------------------------------------------------------------ скачивание

def group_segments(segments: list[dict], limit: int = 700) -> list[list[dict]]:
    """Фрагменты → абзацы по ~700 символов для кликабельного текста."""
    paragraphs: list[list[dict]] = []
    current: list[dict] = []
    length = 0
    for segment in segments:
        text = (segment.get("text") or "").strip()
        if not text:
            continue
        current.append(segment)
        length += len(text)
        if length >= limit:
            paragraphs.append(current)
            current = []
            length = 0
    if current:
        paragraphs.append(current)
    return paragraphs


def srt_time(seconds: float) -> str:
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3606000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def srt_text(segments: list[dict]) -> str:
    lines: list[str] = []
    index = 0
    for segment in segments:
        text = (segment.get("text") or "").strip()
        if not text:
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]
        if not sentences:
            sentences = [text]
        total_chars = sum(len(s) for s in sentences) or 1
        start = float(segment.get("start") or 0)
        end = float(segment.get("end") or start + 1)
        cursor = start
        for sentence in sentences:
            share = (end - start) * len(sentence) / total_chars
            chunk_end = min(end, cursor + max(0.8, share))
            index += 1
            lines += [str(index), f"{srt_time(cursor)} --> {srt_time(chunk_end)}", sentence, ""]
            cursor = chunk_end
    return "\n".join(lines)


@app.get("/jobs/{job_id}/download/{fmt}")
def download(request: Request, job_id: str, fmt: str):
    user = require_user(request)
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404)
    if user["role"] != "admin" and job["user_id"] != user["id"]:
        raise HTTPException(status_code=403)
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail="Запись ещё не распознана")
    fmt = fmt.lower()
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", job["title"])[:40] or "transcript"
    if fmt == "srt":
        body = srt_text(job.get("segments_list") or [])
        return PlainTextResponse(body, headers={
            "Content-Disposition": f'attachment; filename="{base}.srt"'
        })
    if fmt == "json":
        payload = {
            "id": job["id"],
            "title": job["title"],
            "filename": job["filename"],
            "language": job["language"],
            "duration": job["duration"],
            "created_at": job["created_at"],
            "transcript": job["transcript"],
            "segments": job.get("segments_list") or [],
        }
        return PlainTextResponse(json.dumps(payload, ensure_ascii=False, indent=2),
                                 media_type="application/json", headers={
                                     "Content-Disposition": f'attachment; filename="{base}.json"'
                                 })
    header = f"{job['title']}\n{fmt_duration(job['duration'])} · {fmt_dt(job['created_at'])}\n\n"
    return PlainTextResponse(header + (job["transcript"] or ""), headers={
        "Content-Disposition": f'attachment; filename="{base}.txt"; filename*=UTF-8\'\'{quote(base)}.txt'
    })


# ------------------------------------------------------------------ ИИ

class AiRequest(BaseModel):
    action: str
    prompt: str = ""


@app.post("/api/jobs/{job_id}/ai")
def ai_run(request: Request, job_id: str, payload: AiRequest = Body(...)):
    user = require_user(request)
    check_csrf(request, request.headers.get("x-csrf-token", ""))
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404)
    if user["role"] != "admin" and job["user_id"] != user["id"]:
        raise HTTPException(status_code=403)
    if job["status"] != "done":
        return JSONResponse({"error": "Сначала дождитесь окончания распознавания"}, status_code=409)
    if not ai_limiter.allow(f"user:{user['id']}"):
        return JSONResponse({"error": "Слишком много запросов к ИИ — подождите час"}, status_code=429)
    try:
        result = jobs.run_ai(job, payload.action, payload.prompt)
        return result
    except llm.LlmError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    except Exception as exc:  # noqa: BLE001
        log.exception("ai failed")
        return JSONResponse({"error": f"Ошибка ИИ: {exc}"}, status_code=500)


# ------------------------------------------------------------------ настройки

@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    require_admin(request)
    disk = shutil.disk_usage(Config.DATA_DIR)
    db_size = Config.DB_PATH.stat().st_size if Config.DB_PATH.exists() else 0
    usage = {
        "disk_free": disk.free,
        "disk_total": disk.total,
        "db_size": db_size,
        "uploads": sum(1 for _ in Config.UPLOAD_DIR.glob("*.bin")),
        "audio_files": sum(1 for _ in Config.AUDIO_DIR.glob("*.m4a")),
        "audio_size": sum(p.stat().st_size for p in Config.AUDIO_DIR.glob("*.m4a")),
        "jobs": (query_one("SELECT COUNT(*) AS n FROM jobs") or {}).get("n", 0),
        "ai_runs": (query_one("SELECT COUNT(*) AS n FROM ai_runs") or {}).get("n", 0),
    }
    local_mode = os.environ.get("TRANSCRIBE_LOCAL") == "1"
    return templates.TemplateResponse(
        request, "settings.html",
        ctx(
            request,
            settings=public_settings(),
            ai_provider=ai_provider(),
            ai_label=ai_model_label(),
            users=query_all("SELECT id, login, role, created_at FROM users ORDER BY id"),
            configured=configured(),
            usage=usage,
            updated=settings_updated(),
            model_presets=llm.MODEL_PRESETS,
            ffmpeg_version=ffmpeg_version(),
            stt_price=get_setting("pricing_stt_per_15s"),
            usd_rub=get_setting("pricing_usd_rub"),
            deepseek_pricing=pricing.DEEPSEEK_PRICING,
            yandex_pricing=pricing.YANDEX_AI_RATES,
            data_dir=str(Config.DATA_DIR),
            dist=dist_info(),
            max_dist_mb=Config.MAX_DIST_MB,
            offline=offline.status(),
            offline_models=offline.MODELS,
            stt_provider=get_setting("stt_provider") or "yandex",
            local_model=get_setting("local_model") or offline.DEFAULT_MODEL,
            local_ai=local_ai.status() if local_mode else None,
            local_ai_models=local_ai.MODELS,
            local_ai_model=get_setting("local_ai_model") or local_ai.DEFAULT_MODEL,
            dev_mode=Config.DEV_MODE,
        ),
    )


def ffmpeg_version() -> str:
    try:
        out = subprocess.run([media.FFMPEG, "-version"], capture_output=True, text=True, timeout=5)
        first = (out.stdout or "").splitlines()[0]
        return first.replace("ffmpeg version ", "").split(" Copyright")[0]
    except Exception:  # noqa: BLE001
        return "не найден"


@app.post("/settings/yandex")
def save_yandex(
    request: Request,
    csrf: str = Form(""),
    api_key: str = Form(""),
    folder_id: str = Form(""),
    auth: str = Form("api_key"),
    clear_key: str = Form(""),
):
    require_admin(request)
    check_csrf(request, csrf)
    if clear_key:
        set_setting("yandex_api_key", "")
    elif api_key.strip():
        set_setting("yandex_api_key", api_key.strip())
    set_setting("yandex_folder_id", folder_id.strip())
    set_setting("yandex_auth", "iam" if auth == "iam" else "api_key")
    return flash("/settings", "Настройки Yandex сохранены")


@app.post("/settings/deepseek")
def save_deepseek(
    request: Request,
    csrf: str = Form(""),
    api_key: str = Form(""),
    base_url: str = Form(""),
    model: str = Form(""),
    thinking: str = Form(""),
    clear_key: str = Form(""),
):
    require_admin(request)
    check_csrf(request, csrf)
    if clear_key:
        set_setting("deepseek_api_key", "")
    elif api_key.strip():
        set_setting("deepseek_api_key", api_key.strip())
    set_setting("deepseek_base_url", (base_url.strip() or Config.DEEPSEEK_BASE_URL).rstrip("/"))
    set_setting("deepseek_model", (model.strip() or Config.DEEPSEEK_MODEL)[:80])
    set_setting("deepseek_thinking", "1" if thinking else "0")
    set_setting("ai_provider", "deepseek")
    return flash("/settings", "Настройки DeepSeek сохранены — ИИ переключён на DeepSeek")


@app.post("/settings/pricing")
def save_pricing(
    request: Request,
    csrf: str = Form(""),
    stt_price: str = Form(""),
    usd_rub: str = Form(""),
):
    require_admin(request)
    check_csrf(request, csrf)
    try:
        stt_value = float(stt_price.replace(",", "."))
        usd_value = float(usd_rub.replace(",", "."))
    except (TypeError, ValueError):
        return flash("/settings", "Цены должны быть числами", "err")
    if stt_value < 0 or usd_value <= 0:
        return flash("/settings", "Проверьте цены: курс должен быть больше нуля", "err")
    set_setting("pricing_stt_per_15s", f"{stt_value:g}")
    set_setting("pricing_usd_rub", f"{usd_value:g}")
    return flash("/settings", "Тарифы сохранены")


class OfflineDownloadRequest(BaseModel):
    model: str = ""


@app.post("/settings/offline")
def save_offline(
    request: Request,
    csrf: str = Form(""),
    provider: str = Form("yandex"),
    model: str = Form(""),
    mirror: str = Form(""),
):
    require_admin(request)
    check_csrf(request, csrf)
    if provider not in ("yandex", "local"):
        return flash("/settings", "Неизвестный движок распознавания", "err")
    if model and model not in offline.MODELS:
        return flash("/settings", "Неизвестная модель", "err")
    set_setting("stt_provider", provider)
    if model:
        set_setting("local_model", model)
    mirror = mirror.strip().rstrip("/")
    if mirror:
        set_setting("offline_model_base", mirror)
    message = "Движок распознавания сохранён"
    if provider == "local" and not offline.model_ready(get_setting("local_model") or offline.DEFAULT_MODEL):
        message += ". Модель ещё не скачана — нажмите «Скачать и включить»"
    return flash("/settings", message)


@app.post("/api/offline/download")
def offline_download(request: Request, payload: OfflineDownloadRequest = Body(...)):
    require_admin(request)
    check_csrf(request, request.headers.get("x-csrf-token", ""))
    try:
        return offline.start_download(payload.model or get_setting("local_model") or offline.DEFAULT_MODEL)
    except offline.OfflineError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/api/offline/status")
def offline_status(request: Request):
    require_admin(request)
    return offline.status()


class LocalAiDownloadRequest(BaseModel):
    model: str = ""


@app.post("/api/local-ai/download")
def local_ai_download(request: Request, payload: LocalAiDownloadRequest = Body(...)):
    require_admin(request)
    check_csrf(request, request.headers.get("x-csrf-token", ""))
    try:
        return local_ai.start_setup(payload.model or get_setting("local_ai_model") or local_ai.DEFAULT_MODEL)
    except local_ai.LocalAiError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/api/local-ai/status")
def local_ai_status(request: Request):
    require_admin(request)
    return local_ai.status()


@app.post("/settings/local-ai/disable")
def local_ai_disable(request: Request, csrf: str = Form("")):
    require_admin(request)
    check_csrf(request, csrf)
    local_ai.disable()
    return flash("/settings", "Локальный ИИ отключён, вернулись к облачному DeepSeek")


@app.post("/settings/dist")
async def upload_dist(request: Request, csrf: str = Form(""), file: UploadFile = File(...)):
    require_admin(request)
    check_csrf(request, csrf)
    if not (file.filename or "").lower().endswith(".zip"):
        await file.close()
        return flash("/settings", "Нужен ZIP-архив дистрибутива", "err")

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIST_DIR / "upload.part"
    hasher = hashlib.sha256()
    size = 0
    limit = Config.MAX_DIST_MB * 1024 * 1024
    try:
        with tmp.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"Архив больше {Config.MAX_DIST_MB} МБ")
                hasher.update(chunk)
                handle.write(chunk)
        if size == 0:
            raise ValueError("Архив пустой")
        os.replace(tmp, DIST_FILE)
        DIST_META.write_text(json.dumps({
            "version": Config.VERSION,
        "local_mode": os.environ.get("TRANSCRIBE_LOCAL") == "1",
        "site_url": (Config.SITE_URL or str(request.base_url).rstrip("/")),
        "og_title": "Транскрибация — расшифровка аудио и видео",
        "og_description": "Yandex SpeechKit, таймкоды и ИИ-протокол встречи. Облачное демо и версия для Windows.",
        "og_image": (Config.SITE_URL or str(request.base_url).rstrip("/")) + "/static/og.png?v=1",
            "size": size,
            "sha256": hasher.hexdigest(),
            "uploaded_at": utcnow(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except ValueError as exc:
        tmp.unlink(missing_ok=True)
        return flash("/settings", str(exc), "err")
    finally:
        await file.close()
    return flash("/settings", f"Дистрибутив загружен: {size / 1048576:.1f} МБ")


@app.post("/settings/yandex-ai")
def save_yandex_ai(
    request: Request,
    csrf: str = Form(""),
    api_key: str = Form(""),
    folder_id: str = Form(""),
    model: str = Form(""),
    clear_key: str = Form(""),
):
    require_admin(request)
    check_csrf(request, csrf)
    if clear_key:
        set_setting("yandex_ai_key", "")
    elif api_key.strip():
        set_setting("yandex_ai_key", api_key.strip())
    set_setting("yandex_ai_folder", folder_id.strip())
    set_setting("yandex_ai_model", (model.strip() or "yandexgpt-lite/latest")[:80])
    set_setting("ai_provider", "yandex")
    return flash("/settings", "YandexGPT сохранён — ИИ переключён на Yandex")


class YandexAiTestRequest(BaseModel):
    api_key: str = ""
    folder_id: str = ""
    model: str = ""


@app.post("/api/settings/test/yandex-ai")
def test_yandex_ai(request: Request, payload: YandexAiTestRequest = Body(default=YandexAiTestRequest())):
    require_admin(request)
    check_csrf(request, request.headers.get("x-csrf-token", ""))
    key, folder, model = yandex_ai_credentials()
    key = payload.api_key.strip() or key
    folder = payload.folder_id.strip() or folder
    model = payload.model.strip() or model
    if not key or not folder:
        return JSONResponse({"ok": False, "message": "Укажите API-ключ Yandex и Folder ID."})
    model_uri = model if model.startswith("gpt://") else f"gpt://{folder}/{model}"
    try:
        return JSONResponse(llm.test_connection(key, "https://ai.api.cloud.yandex.net/v1", model_uri))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": f"Не удалось проверить ключ: {exc}"})


class YandexTestRequest(BaseModel):
    api_key: str = ""
    folder_id: str = ""
    auth: str = ""


class DeepseekTestRequest(BaseModel):
    api_key: str = ""
    base_url: str = ""
    model: str = ""


@app.post("/api/settings/test/yandex")
def test_yandex(request: Request, payload: YandexTestRequest = Body(default=YandexTestRequest())):
    require_admin(request)
    check_csrf(request, request.headers.get("x-csrf-token", ""))
    key, folder_id, auth = yandex_credentials()
    key = payload.api_key.strip() or key
    folder_id = payload.folder_id.strip() or folder_id
    auth = payload.auth or auth
    if not key:
        return JSONResponse({"ok": False, "message": "Сначала введите и сохраните API-ключ Yandex."})
    try:
        return JSONResponse(stt.test_key(key, folder_id, auth))
    except stt.SttError as exc:
        return JSONResponse({"ok": False, "message": exc.message})
    except Exception as exc:  # noqa: BLE001
        log.exception("yandex test failed")
        return JSONResponse({"ok": False, "message": f"Не удалось проверить ключ: {exc}"})


@app.post("/api/settings/test/deepseek")
def test_deepseek(request: Request, payload: DeepseekTestRequest = Body(default=DeepseekTestRequest())):
    require_admin(request)
    check_csrf(request, request.headers.get("x-csrf-token", ""))
    key, base_url, model, _ = deepseek_credentials()
    key = payload.api_key.strip() or key
    base_url = payload.base_url.strip() or base_url
    model = payload.model.strip() or model
    if not key:
        return JSONResponse({"ok": False, "message": "Сначала введите и сохраните API-ключ DeepSeek."})
    if local_ai.is_managed_url(base_url):
        try:
            local_ai.ensure_server()
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, "message": f"Локальный ИИ не запустился: {exc}"})
    try:
        return JSONResponse(llm.test_connection(key, base_url, model))
    except llm.LlmError as exc:
        return JSONResponse({"ok": False, "message": str(exc)})
    except Exception as exc:  # noqa: BLE001
        log.exception("deepseek test failed")
        return JSONResponse({"ok": False, "message": f"Не удалось проверить ключ: {exc}"})


@app.post("/settings/users")
def add_user(
    request: Request,
    csrf: str = Form(""),
    login: str = Form(...),
    password: str = Form(...),
    role: str = Form("user"),
):
    require_admin(request)
    check_csrf(request, csrf)
    login = login.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", login):
        return flash("/settings", "Логин: 3–32 символа, латиница, цифры, точка, дефис или _", "err")
    if len(password) < 6:
        return flash("/settings", "Пароль должен быть не короче 6 символов", "err")
    if query_one("SELECT 1 AS x FROM users WHERE login = ?", (login,)):
        return flash("/settings", "Пользователь с таким логином уже есть", "err")
    execute(
        "INSERT INTO users (login, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
        (login, hash_password(password), "admin" if role == "admin" else "user", utcnow()),
    )
    return flash("/settings", f"Пользователь {login} добавлен")


@app.post("/settings/users/{user_id}/password")
def reset_password(request: Request, user_id: int, csrf: str = Form(""), password: str = Form(...)):
    require_admin(request)
    check_csrf(request, csrf)
    if len(password) < 6:
        return flash("/settings", "Пароль должен быть не короче 6 символов", "err")
    target = query_one("SELECT login FROM users WHERE id = ?", (user_id,))
    if not target:
        raise HTTPException(status_code=404)
    execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
    return flash("/settings", f"Пароль пользователя {target['login']} обновлён")


@app.post("/settings/users/{user_id}/delete")
def delete_user(request: Request, user_id: int, csrf: str = Form("")):
    user = require_admin(request)
    check_csrf(request, csrf)
    if user_id == user["id"]:
        return flash("/settings", "Нельзя удалить самого себя", "err")
    target = query_one("SELECT login, role FROM users WHERE id = ?", (user_id,))
    if not target:
        raise HTTPException(status_code=404)
    if target["role"] == "admin":
        admins = query_one("SELECT COUNT(*) AS n FROM users WHERE role = 'admin'") or {"n": 0}
        if admins["n"] <= 1:
            return flash("/settings", "Нельзя удалить последнего администратора", "err")
    execute("DELETE FROM users WHERE id = ?", (user_id,))
    return flash("/settings", f"Пользователь {target['login']} удалён")


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: TelegramBot\nAllow: /\n\n"
        "User-agent: Twitterbot\nAllow: /\n"
    )


@app.get("/healthz")
def healthz():
    query_one("SELECT 1 AS x")
    return {"status": "ok", "version": Config.VERSION}
