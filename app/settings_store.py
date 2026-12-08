"""Настройки сервиса в БД: ключи Yandex и DeepSeek, параметры моделей.

Секреты шифруются ключом, производным от SECRET_KEY, и никогда не отдаются
в браузер в открытом виде — только маска из последних четырёх символов.
"""
from __future__ import annotations

import os

from .config import Config
from .db import execute, query_all, query_one, utcnow
from .security import decrypt_secret, encrypt_secret, mask_secret

SECRET_KEYS = {"yandex_api_key", "deepseek_api_key", "deepseek_cloud_key", "yandex_ai_key"}

DEFAULTS: dict[str, str] = {
    "yandex_api_key": "",
    "yandex_folder_id": "",
    "yandex_auth": "api_key",          # api_key | iam
    "deepseek_api_key": "",
    "deepseek_base_url": Config.DEEPSEEK_BASE_URL,
    "deepseek_model": Config.DEEPSEEK_MODEL,
    "deepseek_thinking": "0",
    "pricing_stt_per_15s": "0.1515",
    "pricing_usd_rub": "83.0415",
    "stt_provider": "yandex",
    "local_model": "small",
    "local_ai_model": "qwen3b",
    "offline_model_base": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main",
    "ai_provider": "yandex",
    "yandex_ai_key": "",
    "yandex_ai_folder": "",
    "yandex_ai_model": "yandexgpt-lite/latest",
}

# стартовые значения из окружения — только при первом запуске
ENV_BOOTSTRAP = {
    "yandex_api_key": ("YANDEX_STT_API_KEY", "YANDEX_API_KEY"),
    "yandex_folder_id": ("YANDEX_FOLDER_ID",),
    "deepseek_api_key": ("DEEPSEEK_API_KEY",),
    "deepseek_base_url": ("DEEPSEEK_BASE_URL",),
    "deepseek_model": ("DEEPSEEK_MODEL",),
    "pricing_stt_per_15s": ("PRICING_STT_PER_15S",),
    "pricing_usd_rub": ("PRICING_USD_RUB",),
}


def _bootstrap_value(key: str) -> str:
    for env_name in ENV_BOOTSTRAP.get(key, ()):
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    return DEFAULTS.get(key, "")


def seed_settings() -> None:
    for key in DEFAULTS:
        if query_one("SELECT 1 AS x FROM settings WHERE key = ?", (key,)):
            continue
        value = _bootstrap_value(key)
        raw = encrypt_secret(value) if (key in SECRET_KEYS and value) else value
        execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            (key, raw, utcnow()),
        )


def get_setting(key: str, default: str | None = None) -> str:
    row = query_one("SELECT value FROM settings WHERE key = ?", (key,))
    if not row:
        return DEFAULTS.get(key, default or "")
    value = row["value"]
    if key in SECRET_KEYS:
        return decrypt_secret(value)
    return value


def set_setting(key: str, value: str) -> None:
    raw = encrypt_secret(value) if (key in SECRET_KEYS and value) else value
    now = utcnow()
    execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, raw, now),
    )


def public_settings() -> dict:
    """Безопасное представление для шаблона: секреты замаскированы."""
    result: dict[str, str] = {}
    for key in DEFAULTS:
        value = get_setting(key)
        result[key] = mask_secret(value) if key in SECRET_KEYS else value
    return result


def ai_provider() -> str:
    value = (get_setting("ai_provider") or "yandex").lower()
    return value if value in ("yandex", "deepseek", "local") else "yandex"


def yandex_ai_credentials() -> tuple[str, str, str]:
    key = get_setting("yandex_ai_key") or get_setting("yandex_api_key")
    folder = get_setting("yandex_ai_folder") or get_setting("yandex_folder_id")
    model = get_setting("yandex_ai_model") or "yandexgpt-lite/latest"
    return key, folder, model


def ai_configured() -> bool:
    provider = ai_provider()
    if provider == "yandex":
        key, folder, _ = yandex_ai_credentials()
        return bool(key and folder)
    if provider == "local":
        return True
    return bool(get_setting("deepseek_api_key"))


def ai_model_label() -> str:
    provider = ai_provider()
    if provider == "yandex":
        return get_setting("yandex_ai_model") or "yandexgpt-lite/latest"
    if provider == "local":
        return "local · локально"
    return get_setting("deepseek_model") or "deepseek-flash"


def configured() -> dict[str, bool]:
    return {
        "yandex": bool(get_setting("yandex_api_key")),
        "deepseek": bool(get_setting("deepseek_api_key")),
        "ai": ai_configured(),
    }


def yandex_credentials() -> tuple[str, str, str]:
    return (
        get_setting("yandex_api_key"),
        get_setting("yandex_folder_id"),
        get_setting("yandex_auth") or "api_key",
    )


def deepseek_credentials() -> tuple[str, str, str, bool]:
    return (
        get_setting("deepseek_api_key"),
        get_setting("deepseek_base_url") or Config.DEEPSEEK_BASE_URL,
        get_setting("deepseek_model") or Config.DEEPSEEK_MODEL,
        get_setting("deepseek_thinking") == "1",
    )


def pricing() -> tuple[float, float]:
    """(₽ за 15 секунд распознавания, курс USD→RUB)."""
    try:
        stt = float(get_setting("pricing_stt_per_15s") or "0.1515")
    except ValueError:
        stt = 0.1515
    try:
        rate = float(get_setting("pricing_usd_rub") or "83.0415")
    except ValueError:
        rate = 83.0415
    return max(0.0, stt), max(0.0, rate)


def settings_updated() -> list[dict]:
    return query_all("SELECT key, updated_at FROM settings ORDER BY key")
