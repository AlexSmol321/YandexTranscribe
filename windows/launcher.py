"""Запуск сервиса транскрибации на Windows.

Портативная сборка: рядом с Transcribe.exe лежат ffmpeg.exe, ffprobe.exe и папка
_internal с Python и зависимостями. Данные (база, ключи, загрузки) хранятся в
папке data рядом с exe, поэтому сборку можно просто распаковать и запустить.
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def configure_ca() -> None:
    """Подсказать Python встроенный CA-бандл certifi (нужно на Windows)."""
    try:
        import certifi
        bundle = Path(certifi.where())
        if bundle.exists():
            os.environ["SSL_CERT_FILE"] = str(bundle)
            os.environ["REQUESTS_CA_BUNDLE"] = str(bundle)
    except Exception:  # noqa: BLE001 — на Linux/macOS есть системные сертификаты
        pass


def data_dir(root: Path) -> Path:
    portable = root / "data"
    if writable(portable):
        return portable
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Transcribe"
    base.mkdir(parents=True, exist_ok=True)
    return base / "data"


def ensure_secret(data: Path) -> str:
    path = data / "secret.key"
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    import secrets
    value = secrets.token_urlsafe(48)
    path.write_text(value, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value


def open_browser_when_ready(base_url: str, target: str) -> None:
    """Ждём, пока локальный сервер поднимется, и открываем нужную страницу."""
    import urllib.request
    for _ in range(120):
        try:
            with urllib.request.urlopen(base_url + "/healthz", timeout=1.5) as response:
                if response.status == 200:
                    break
        except Exception:  # noqa: BLE001 — сервер ещё стартует
            pass
        time.sleep(0.5)
    webbrowser.open(target)


def already_running(url: str) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/healthz", timeout=1.5) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001 — сервис просто не запущен
        return False


def free_port(start: int) -> int:
    for port in range(start, start + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def main() -> int:
    if os.name == "nt":
        os.system("chcp 65001 >nul 2>&1")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

    root = app_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    data = data_dir(root)
    first_run = not (data / "app.db").exists()
    if first_run:
        os.environ["TRANSCRIBE_FIRST_RUN"] = "1"
    os.environ["DATA_DIR"] = str(data)
    os.environ.setdefault("SECRET_KEY", ensure_secret(data))
    os.environ.setdefault("ADMIN_LOGIN", "demo")
    os.environ.setdefault("ADMIN_PASSWORD", "demo2026")
    os.environ.setdefault("APP_TZ", "Europe/Moscow")
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ["TRANSCRIBE_LOCAL"] = "1"
    configure_ca()

    ffmpeg = root / "ffmpeg.exe"
    ffprobe = root / "ffprobe.exe"
    if ffmpeg.exists():
        os.environ.setdefault("FFMPEG_BIN", str(ffmpeg))
    if ffprobe.exists():
        os.environ.setdefault("FFPROBE_BIN", str(ffprobe))

    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(logs / "transcribe.log", encoding="utf-8")],
    )

    try:
        base_port = int(os.environ.get("TRANSCRIBE_PORT", "8765"))
    except ValueError:
        base_port = 8765

    if already_running(f"http://127.0.0.1:{base_port}"):
        print(f"  Сервис уже запущен: http://127.0.0.1:{base_port}")
        if os.environ.get("TRANSCRIBE_NO_BROWSER") != "1":
            webbrowser.open(f"http://127.0.0.1:{base_port}")
        return 0

    port = free_port(base_port)
    url = f"http://127.0.0.1:{port}"

    print()
    print("  Транскрибация — локальный сервер")
    print("  " + "=" * 52)
    print(f"  Адрес:      {url}")
    print(f"  Данные:     {data}")
    print(f"  ffmpeg:     {'найден' if ffmpeg.exists() else 'НЕ НАЙДЕН (проверьте папку)'}")
    print("  Вход:       demo / demo2026")
    print()
    print("  Браузер откроется автоматически. Не закрывайте это окно,")
    print("  пока идёт распознавание. Остановка — Ctrl+C.")
    print()

    open_url = url + "/guide" if first_run else url
    if os.environ.get("TRANSCRIBE_NO_BROWSER") != "1":
        threading.Thread(target=open_browser_when_ready, args=(url, open_url), daemon=True).start()

    try:
        import uvicorn

        from app.main import app
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="info", access_log=False)
    except KeyboardInterrupt:
        print("\nОстановлено.")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        try:
            input("\nОшибка запуска. Нажмите Enter, чтобы закрыть окно…")
        except EOFError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
