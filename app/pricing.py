"""Тарификация: стоимость распознавания и запросов к DeepSeek.

Оплата не подключена — сервис только считает и показывает расходы.
Цены DeepSeek берутся из официального прайса (за 1 млн токенов, USD) и зависят
от peak/off-peak; цены Yandex и курс USD задаются в настройках.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

# (off-peak, peak) — цены за 1 млн токенов, USD
DEEPSEEK_PRICING: dict[str, dict[str, tuple[float, float]]] = {
    "deepseek-flash": {
        "hit": (0.003, 0.006),
        "miss": (0.15, 0.30),
        "out": (0.60, 1.20),
    },
    "deepseek-v4-pro": {
        "hit": (0.022, 0.044),
        "miss": (0.66, 1.32),
        "out": (1.98, 3.96),
    },
}

YANDEX_AI_RATES: dict[str, tuple[float, float]] = {
    "yandexgpt-lite": (0.2, 0.2),       # ₽ за 1К входных / выходных токенов (ориентир)
    "yandexgpt-5-lite": (0.2, 0.2),
    "yandexgpt": (1.2, 1.2),
    "yandexgpt-5-pro": (1.2, 1.2),
}

DEFAULT_STT_PER_15S = 0.1515   # ₽ за 15 секунд асинхронного распознавания v3, с НДС
DEFAULT_USD_RUB = 83.0415      # курс ЦБ на 2026-12-02, меняется в настройках
DEFAULT_MODEL = "deepseek-flash"


def is_peak(at: datetime | None = None) -> bool:
    """Peak DeepSeek: 01:00–04:00 и 06:00–10:00 UTC по будням (праздники КНР не учитываем)."""
    moment = at or datetime.now(timezone.utc)
    if moment.weekday() >= 5:
        return False
    hour = moment.hour
    return (1 <= hour < 4) or (6 <= hour < 10)


def model_rates(model: str) -> dict[str, tuple[float, float]]:
    return DEEPSEEK_PRICING.get((model or "").strip(), DEEPSEEK_PRICING[DEFAULT_MODEL])


def _num(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def token_breakdown(usage: dict | None) -> dict[str, int]:
    usage = usage or {}
    prompt = _num(usage.get("prompt_tokens"))
    completion = _num(usage.get("completion_tokens"))
    hit = _num(usage.get("prompt_cache_hit_tokens"))
    if not hit:
        details = usage.get("prompt_tokens_details") or {}
        hit = _num(details.get("cached_tokens"))
    miss = _num(usage.get("prompt_cache_miss_tokens"))
    if not miss:
        miss = max(0, prompt - hit)
    return {"prompt": prompt, "completion": completion, "cached": hit, "miss": miss}


def deepseek_cost_usd(model: str, usage: dict | None, at: datetime | None = None) -> dict:
    rates = model_rates(model)
    peak = is_peak(at)
    index = 1 if peak else 0
    tokens = token_breakdown(usage)
    usd = (
        tokens["cached"] / 1_000_000 * rates["hit"][index]
        + tokens["miss"] / 1_000_000 * rates["miss"][index]
        + tokens["completion"] / 1_000_000 * rates["out"][index]
    )
    return {
        "usd": round(usd, 8),
        "peak": peak,
        "rates": {
            "hit": rates["hit"][index],
            "miss": rates["miss"][index],
            "out": rates["out"][index],
        },
        "tokens": tokens,
    }


def yandex_model_name(model: str) -> str:
    for part in str(model or "").split("/"):
        if part.startswith(("yandexgpt", "llama", "qwen", "deepseek")):
            return part
    return (model or "yandexgpt-lite").split("/")[-1]


def yandex_ai_cost_rub(model: str, usage: dict | None) -> float:
    name = yandex_model_name(model)
    rates = YANDEX_AI_RATES.get(name, YANDEX_AI_RATES["yandexgpt"])
    tokens = token_breakdown(usage)
    return round(
        tokens["prompt"] / 1000 * rates[0] + tokens["completion"] / 1000 * rates[1], 6
    )


def stt_billed_seconds(chunk_lengths: list[float]) -> int:
    """SpeechKit v3: каждый запрос — минимум 15 секунд, дальше посекундно."""
    return sum(max(15, int(math.ceil(length))) for length in chunk_lengths)


def stt_cost_rub(billed_seconds: int, price_per_15s: float) -> float:
    return round(max(0, billed_seconds) / 15.0 * max(0.0, price_per_15s), 6)


def usd_to_rub(usd: float, rate: float) -> float:
    return round(max(0.0, usd) * max(0.0, rate), 6)
