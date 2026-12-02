"""Настройки приложения.

Всё, что можно поменять без пересборки, живёт в БД и редактируется на странице
«Настройки» (ключи Yandex и DeepSeek). Переменные окружения задают только
инфраструктуру и стартовые значения для первого запуска.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on", "да")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    # --- инфраструктура ---
    DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR.parent / "data"))).resolve()
    DB_PATH = Path(os.environ.get("DB_PATH", str(DATA_DIR / "app.db")))
    UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", str(DATA_DIR / "uploads")))
    TMP_DIR = Path(os.environ.get("TMP_DIR", str(DATA_DIR / "tmp")))
    AUDIO_DIR = Path(os.environ.get("AUDIO_DIR", str(DATA_DIR / "audio")))

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-secret-change-me")
    DEV_MODE = SECRET_KEY.startswith("dev-insecure")

    # --- вход ---
    ADMIN_LOGIN = os.environ.get("ADMIN_LOGIN", "demo")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "demo2026")
    SESSION_HOURS = _int("SESSION_HOURS", 12)
    LOGIN_ATTEMPTS = _int("LOGIN_ATTEMPTS", 10)
    LOGIN_WINDOW_MIN = _int("LOGIN_WINDOW_MIN", 10)

    # --- приём файлов ---
    MAX_FILE_MB = _int("MAX_FILE_MB", 500)
    MAX_DIST_MB = _int("MAX_DIST_MB", 400)
    MAX_DURATION_MIN = _int("MAX_DURATION_MIN", 240)
    ALLOWED_EXT = {
        ".mp3", ".wav", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".flac",
        ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".3gp", ".wma",
    }

    # --- распознавание ---
    STT_ENDPOINT = os.environ.get("STT_ENDPOINT", "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize")
    STT_MODEL = os.environ.get("STT_MODEL", "general")
    STT_CHUNK_SECONDS = _int("STT_CHUNK_SECONDS", 14)      # целевая длина куска
    STT_CHUNK_MAX = _int("STT_CHUNK_MAX", 14)              # ≤15 с = одна единица тарификации
    STT_CHUNK_MIN = _int("STT_CHUNK_MIN", 8)
    STT_CONCURRENCY = _int("STT_CONCURRENCY", 3)
    STT_TIMEOUT = _int("STT_TIMEOUT", 90)
    STT_RETRIES = _int("STT_RETRIES", 4)

    # --- ИИ ---
    DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
    DEEPSEEK_TIMEOUT = _int("DEEPSEEK_TIMEOUT", 240)
    AI_MAX_CHARS = _int("AI_MAX_CHARS", 180_000)

    # --- прочее ---
    APP_TZ = os.environ.get("APP_TZ", "Europe/Moscow")
    SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
    VERSION = "1.0.0"

    @classmethod
    def ensure_dirs(cls) -> None:
        for path in (cls.DATA_DIR, cls.UPLOAD_DIR, cls.TMP_DIR, cls.AUDIO_DIR):
            path.mkdir(parents=True, exist_ok=True)


LANGUAGES = [
    ("ru-RU", "Русский"),
    ("en-US", "Английский"),
    ("kk-KZ", "Казахский"),
    ("uz-UZ", "Узбекский"),
    ("tr-TR", "Турецкий"),
    ("de-DE", "Немецкий"),
    ("fr-FR", "Французский"),
    ("es-ES", "Испанский"),
    ("it-IT", "Итальянский"),
    ("pt-PT", "Португальский"),
    ("pl-PL", "Польский"),
]
