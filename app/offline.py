"""Офлайн-распознавание: локальный whisper.cpp, модели и фоновая загрузка.

Движок лежит в дистрибутиве Windows (папка whisper рядом с Transcribe.exe),
модели скачиваются один раз в data/offline/models. После загрузки приложение
автоматически переключается на локальный движок.
"""
from __future__ import annotations

import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import Config
from .net import urlopen as net_urlopen

MODELS: dict[str, dict] = {
    "tiny": {
        "file": "ggml-tiny.bin",
        "size": 77_691_713,
        "label": "Tiny · 75 МБ · уже в комплекте",
    },
    "base": {
        "file": "ggml-base.bin",
        "size": 147_951_465,
        "label": "Base · 142 МБ · быстро",
    },
    "small": {
        "file": "ggml-small.bin",
        "size": 487_601_967,
        "label": "Small · 465 МБ · рекомендуется",
    },
    "medium": {
        "file": "ggml-medium.bin",
        "size": 1_533_763_059,
        "label": "Medium · 1,5 ГБ · точнее, медленнее",
    },
}

DEFAULT_MODEL = "small"
DEFAULT_MIRROR = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"
CHUNK = 1024 * 1024
MIN_FREE = 300 * 1024 * 1024


class OfflineError(Exception):
    pass


_state = {
    "state": "idle",
    "model": "",
    "received": 0,
    "total": 0,
    "error": "",
    "started_at": 0.0,
    "speed": 0,
}
_lock = threading.Lock()
_thread: threading.Thread | None = None


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def bundled_model_path(name: str) -> Path:
    if name not in MODELS:
        raise OfflineError("Неизвестная модель")
    return app_root() / "whisper" / "models" / MODELS[name]["file"]


def offline_dir() -> Path:
    return Config.DATA_DIR / "offline"


def models_dir() -> Path:
    return offline_dir() / "models"


def model_path(name: str) -> Path:
    if name not in MODELS:
        raise OfflineError("Неизвестная модель")
    target = models_dir() / MODELS[name]["file"]
    if target.exists():
        return target
    bundled = bundled_model_path(name)
    if bundled.exists():
        return bundled
    return target


def model_ready(name: str) -> bool:
    try:
        path = model_path(name)
    except OfflineError:
        return False
    return path.exists() and path.stat().st_size == MODELS[name]["size"]


def installed_models() -> list[str]:
    return [name for name in MODELS if model_ready(name)]


def whisper_binary() -> Path | None:
    env = os.environ.get("WHISPER_CLI", "").strip()
    if env:
        candidate = Path(env)
        if candidate.exists():
            return candidate
    names = ["whisper-cli.exe", "whisper-cli"]
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent / "whisper")
    roots.append(Path(__file__).resolve().parents[1] / "whisper")
    for root in roots:
        for name in names:
            candidate = root / name
            if candidate.exists():
                return candidate
    found = shutil.which("whisper-cli")
    return Path(found) if found else None


def status() -> dict:
    with _lock:
        state = dict(_state)
    total = state["total"] or 0
    received = state["received"] or 0
    percent = int(min(99, received * 100 / total)) if total else 0
    binary = whisper_binary()
    try:
        free = shutil.disk_usage(Config.DATA_DIR).free
    except OSError:
        free = 0
    from .settings_store import get_setting
    current = get_setting("local_model") or DEFAULT_MODEL
    ready_current = model_ready(current)
    return {
        **state,
        "percent": percent if state["state"] == "downloading" else (100 if (state["state"] == "ready" or ready_current) else 0),
        "binary": str(binary) if binary else "",
        "installed": installed_models(),
        "models": {key: {"label": value["label"], "size": value["size"]} for key, value in MODELS.items()},
        "free": free,
        "mirror": _mirror(),
    }


def _mirror() -> str:
    from .settings_store import get_setting
    value = (get_setting("offline_model_base") or DEFAULT_MIRROR).strip().rstrip("/")
    return value or DEFAULT_MIRROR


def start_download(model: str, base_url: str = "") -> dict:
    global _thread
    if model not in MODELS:
        raise OfflineError("Неизвестная модель")
    if not whisper_binary():
        raise OfflineError(
            "Локальный движок Whisper не найден в этой сборке. "
            "Офлайн-режим доступен в Windows-дистрибутиве."
        )
    if model_ready(model):
        _activate(model)
        return status()
    with _lock:
        if _state["state"] == "downloading":
            raise OfflineError("Загрузка уже идёт — дождитесь окончания")
        _state.update({
            "state": "downloading", "model": model, "received": 0,
            "total": MODELS[model]["size"], "error": "", "started_at": time.time(), "speed": 0,
        })
    _thread = threading.Thread(target=_download, args=(model, base_url or _mirror()), daemon=True)
    _thread.start()
    return status()


def _activate(model: str) -> None:
    from .settings_store import set_setting
    set_setting("local_model", model)
    set_setting("stt_provider", "local")
    with _lock:
        _state.update({"state": "ready", "model": model, "received": MODELS[model]["size"],
                       "total": MODELS[model]["size"], "error": ""})


def _download(model: str, base_url: str) -> None:
    final = model_path(model)
    part = final.with_suffix(final.suffix + ".part")
    expected = MODELS[model]["size"]
    try:
        models_dir().mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(Config.DATA_DIR).free
        if free < expected + MIN_FREE:
            raise OfflineError(
                f"Недостаточно места: нужно {expected / 1048576:.0f} МБ плюс запас, "
                f"свободно {free / 1048576:.0f} МБ"
            )
        existing = part.stat().st_size if part.exists() else 0
        if existing > expected:
            part.unlink(missing_ok=True)
            existing = 0
        headers = {"User-Agent": "Transcribe/1.0 (offline model)"}
        if existing:
            headers["Range"] = f"bytes={existing}-"
        url = base_url.rstrip("/") + "/" + MODELS[model]["file"]
        request = urllib.request.Request(url, headers=headers)
        with net_urlopen(request, timeout=90) as response:
            resumed = existing and response.status == 206
            mode = "ab" if resumed else "wb"
            received = existing if resumed else 0
            if not resumed:
                existing = 0
            total = expected
            started = time.time()
            with part.open(mode) as handle:
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    handle.write(chunk)
                    received += len(chunk)
                    elapsed = max(0.1, time.time() - started)
                    with _lock:
                        _state.update({"received": received, "total": total,
                                       "speed": int((received - (existing if resumed else 0)) / elapsed)})
                    if received > expected + CHUNK:
                        raise OfflineError("Сервер отдал файл большего размера, чем ожидалось")
        actual = part.stat().st_size if part.exists() else 0
        if actual != expected:
            raise OfflineError(
                f"Размер модели не совпал: получено {actual / 1048576:.1f} МБ, "
                f"ожидалось {expected / 1048576:.1f} МБ. Повторите загрузку."
            )
        os.replace(part, final)
        _activate(model)
    except OfflineError as exc:
        with _lock:
            _state.update({"state": "error", "error": str(exc), "speed": 0})
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        with _lock:
            _state.update({"state": "error", "speed": 0,
                           "error": f"Не удалось скачать модель: {exc}. Проверьте интернет и повторите."})
    except Exception as exc:  # noqa: BLE001 — фоновая загрузка не должна ронять сервис
        with _lock:
            _state.update({"state": "error", "error": f"Ошибка загрузки: {exc}", "speed": 0})
