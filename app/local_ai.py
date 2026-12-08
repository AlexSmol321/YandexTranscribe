"""Локальный ИИ: портативный llama.cpp и GGUF-модель Qwen.

Движок и модель скачиваются из приложения, сервер llama-server запускается
на 127.0.0.1:11435 и отвечает по OpenAI-совместимому API. Интернет нужен
только для скачивания; после настройки ИИ работает офлайн.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from .config import Config
from .net import urlopen as net_urlopen

ENGINE_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13070/"
    "llama-b13070-bin-win-cpu-x64.zip"
)
ENGINE_SIZE = 25_642_368
ENGINE_SHA256 = "e8d11c4aa52db98957a50bcae9bcfd9599252d333ac5c0e0259b2810927c2bab"
PORT = 11435

MODELS: dict[str, dict] = {
    "qwen3b": {
        "file": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "size": 2_104_932_768,
        "label": "Qwen2.5 3B · 2,0 ГБ · качественнее",
        "urls": [
            "https://hf-mirror.com/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main",
            "https://modelscope.cn/models/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/master",
            "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main",
        ],
    },
    "qwen1.5b": {
        "file": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "size": 1_117_320_736,
        "label": "Qwen2.5 1.5B · 1,1 ГБ · быстрее",
        "urls": [
            "https://hf-mirror.com/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main",
            "https://modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/master",
            "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main",
        ],
    },
}

DEFAULT_MODEL = "qwen3b"
CHUNK = 1024 * 1024
MIN_FREE = 400 * 1024 * 1024


class LocalAiError(Exception):
    pass


_state = {
    "state": "idle",
    "phase": "",
    "model": "",
    "received": 0,
    "total": 0,
    "error": "",
    "started_at": 0.0,
}
_lock = threading.Lock()
_server_lock = threading.Lock()
_thread: threading.Thread | None = None
_process: subprocess.Popen | None = None
_running_model: str | None = None


def root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def llama_dir() -> Path:
    return Config.DATA_DIR / "offline" / "llama"


def engine_dir() -> Path:
    return llama_dir() / "engine"


def models_dir() -> Path:
    return llama_dir() / "models"


def log_path() -> Path:
    return llama_dir() / "llama-server.log"


def engine_bin() -> Path | None:
    env = os.environ.get("LLAMA_SERVER", "").strip()
    if env and Path(env).exists():
        return Path(env)
    names = ["llama-server.exe", "llama-server"]
    for base in (root() / "llama", engine_dir()):
        for name in names:
            candidate = base / name
            if candidate.exists():
                return candidate
    found = shutil.which("llama-server")
    return Path(found) if found else None


def model_path(name: str) -> Path:
    if name not in MODELS:
        raise LocalAiError("Неизвестная модель")
    return models_dir() / MODELS[name]["file"]


def model_ready(name: str) -> bool:
    try:
        path = model_path(name)
    except LocalAiError:
        return False
    return path.exists() and path.stat().st_size == MODELS[name]["size"]


def installed_models() -> list[str]:
    return [name for name in MODELS if model_ready(name)]


def _threads() -> int:
    try:
        count = os.cpu_count() or 4
    except NotImplementedError:
        count = 4
    return max(1, min(8, count - 1))


def is_managed_url(url: str) -> bool:
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return False
    return parsed.hostname in ("127.0.0.1", "localhost") and parsed.port == PORT


def configured() -> bool:
    from .settings_store import ai_provider
    return ai_provider() == "local"


def _health(timeout: float = 1.0) -> bool:
    for path in ("/health", "/v1/models"):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=timeout) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001 — сервер ещё стартует
            continue
    return False


def status() -> dict:
    with _lock:
        state = dict(_state)
    total = state["total"] or 0
    received = state["received"] or 0
    percent = int(min(99, received * 100 / total)) if total else 0
    try:
        free = shutil.disk_usage(Config.DATA_DIR).free
    except OSError:
        free = 0
    from .settings_store import get_setting
    current = get_setting("local_ai_model") or DEFAULT_MODEL
    return {
        **state,
        "percent": percent if state["state"] == "downloading" else (100 if (state["state"] == "ready" or model_ready(current)) else 0),
        "engine": bool(engine_bin()),
        "installed": installed_models(),
        "models": {key: {"label": value["label"], "size": value["size"]} for key, value in MODELS.items()},
        "configured": configured(),
        "base_url": f"http://127.0.0.1:{PORT}/v1",
        "running": _health(0.4),
        "free": free,
        "current": current,
        "default": DEFAULT_MODEL,
    }


def start_setup(model: str) -> dict:
    global _thread
    if model not in MODELS:
        raise LocalAiError("Неизвестная модель")
    if not engine_bin() and _health():
        raise LocalAiError("Порт 11435 уже занят другим процессом")
    with _lock:
        if _state["state"] in ("downloading", "starting"):
            raise LocalAiError("Настройка уже идёт — дождитесь окончания")
        ready_engine = bool(engine_bin())
        _state.update({"state": "downloading",
                       "phase": "engine" if not ready_engine else ("starting" if model_ready(model) else "model"),
                       "model": model, "received": 0, "total": 0, "error": "",
                       "started_at": time.time()})
    _thread = threading.Thread(target=_setup, args=(model,), daemon=True)
    _thread.start()
    return status()


def _setup(model: str) -> None:
    try:
        llama_dir().mkdir(parents=True, exist_ok=True)
        models_dir().mkdir(parents=True, exist_ok=True)
        need = 0
        if not engine_bin():
            need += ENGINE_SIZE
        if not model_ready(model):
            need += MODELS[model]["size"]
        free = shutil.disk_usage(Config.DATA_DIR).free
        if need and free < need + MIN_FREE:
            raise LocalAiError(
                f"Недостаточно места: нужно {need / 1048576:.0f} МБ плюс запас, "
                f"свободно {free / 1048576:.0f} МБ"
            )
        if not engine_bin():
            zip_path = llama_dir() / "llama-cpu.zip"
            _fetch(ENGINE_URL, zip_path, ENGINE_SIZE, "engine", model)
            _extract_engine(zip_path)
        if not model_ready(model):
            last_error: Exception | None = None
            for base in MODELS[model]["urls"]:
                try:
                    _fetch(base.rstrip("/") + "/" + MODELS[model]["file"],
                           model_path(model), MODELS[model]["size"], "model", model)
                    break
                except (urllib.error.URLError, TimeoutError, OSError, LocalAiError) as exc:
                    last_error = exc
                    continue
            else:
                raise LocalAiError(
                    "Не удалось скачать модель ни с одного зеркала. "
                    f"Последняя ошибка: {last_error}"
                )
        with _lock:
            _state.update({"state": "starting", "phase": "starting", "total": 0, "received": 0})
        _start_server(model)
        _configure(model)
        with _lock:
            _state.update({"state": "ready", "phase": "", "model": model, "error": ""})
    except LocalAiError as exc:
        with _lock:
            _state.update({"state": "error", "error": str(exc)})
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        with _lock:
            _state.update({"state": "error", "error": f"Ошибка сети: {exc}"})
    except Exception as exc:  # noqa: BLE001
        with _lock:
            _state.update({"state": "error", "error": f"Ошибка настройки: {exc}"})


def _fetch(url: str, dest: Path, expected: int, phase: str, model: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    existing = part.stat().st_size if part.exists() else 0
    if existing > expected:
        part.unlink(missing_ok=True)
        existing = 0
    headers = {"User-Agent": "Transcribe/1.0 (local-ai)"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
    with _lock:
        _state.update({"state": "downloading", "phase": phase, "model": model,
                       "received": existing, "total": expected})
    request = urllib.request.Request(url, headers=headers)
    with net_urlopen(request, timeout=90) as response:
        resumed = existing and response.status == 206
        mode = "ab" if resumed else "wb"
        received = existing if resumed else 0
        with part.open(mode) as handle:
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                handle.write(chunk)
                received += len(chunk)
                with _lock:
                    _state.update({"received": received, "total": expected})
                if received > expected + CHUNK:
                    raise LocalAiError("Сервер отдал файл большего размера, чем ожидалось")
    actual = part.stat().st_size if part.exists() else 0
    if actual != expected:
        part.unlink(missing_ok=True)
        raise LocalAiError(
            f"Размер файла не совпал: получено {actual / 1048576:.1f} МБ, "
            f"ожидалось {expected / 1048576:.1f} МБ"
        )
    if phase == "engine":
        digest = hashlib.sha256(part.read_bytes()).hexdigest()
        if digest != ENGINE_SHA256:
            part.unlink(missing_ok=True)
            raise LocalAiError("Контрольная сумма движка не совпала — повторите загрузку")
    os.replace(part, dest)


def _extract_engine(zip_path: Path) -> None:
    target = engine_dir()
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    root_path = target.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.namelist():
            resolved = (target / member).resolve()
            if not str(resolved).startswith(str(root_path) + os.sep) and resolved != root_path:
                raise LocalAiError("Архив движка содержит недопустимый путь")
        archive.extractall(target)
    zip_path.unlink(missing_ok=True)
    if not engine_bin():
        raise LocalAiError("В архиве не найден llama-server.exe")


def _start_server(model_name: str | None = None) -> None:
    global _process, _running_model
    from .settings_store import get_setting
    model = model_name or get_setting("local_ai_model") or DEFAULT_MODEL
    if _health(0.5):
        if _running_model in (None, model):
            _running_model = _running_model or model
            return
        stop_server()
    binary = engine_bin()
    if not binary:
        raise LocalAiError("Локальный движок llama.cpp не найден")
    if not model_ready(model):
        raise LocalAiError("Модель локального ИИ не скачана")
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    paths = [str(binary.parent), str(root() / "whisper"), str(root() / "_internal")]
    env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
    command = [
        str(binary), "-m", str(model_path(model)),
        "--host", "127.0.0.1", "--port", str(PORT),
        "-c", "16384", "-t", str(_threads()),
    ]
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with log.open("ab") as handle:
        try:
            _process = subprocess.Popen(
                command, cwd=str(binary.parent), stdout=handle, stderr=subprocess.STDOUT,
                env=env, creationflags=creationflags,
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) == 4551:
                raise LocalAiError(
                    "Windows Application Control (Smart App Control) заблокировал "
                    "llama-server.exe, WinError 4551. Отключите Smart App Control "
                    "или используйте подписанную сборку."
                ) from exc
            raise
    started = time.time()
    while time.time() - started < 240:
        if _health(1.0):
            _running_model = model
            return
        if _process.poll() is not None:
            tail = ""
            try:
                tail = " | ".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-5:])[:500]
            except OSError:
                pass
            raise LocalAiError(f"llama-server завершился при запуске: {tail}")
        time.sleep(1)
    raise LocalAiError("llama-server не запустился за 4 минуты — проверьте журнал data/offline/llama/llama-server.log")


def ensure_server() -> None:
    with _server_lock:
        if _health(0.5):
            return
        _start_server()


def stop_server() -> None:
    global _process, _running_model
    process, _process = _process, None
    _running_model = None
    if not process:
        return
    try:
        process.terminate()
        process.wait(timeout=8)
    except Exception:  # noqa: BLE001
        try:
            process.kill()
        except Exception:  # noqa: BLE001
            pass


def _configure(model: str) -> None:
    from .settings_store import set_setting
    set_setting("local_ai_model", model)
    set_setting("ai_provider", "local")


def disable() -> None:
    from .settings_store import set_setting
    stop_server()
    set_setting("ai_provider", "yandex")
