from datetime import datetime, timezone

from app import pricing
from app.jobs import build_transcript
from app.media import plan_chunks


def test_short_audio_is_single_chunk():
    assert plan_chunks(8.0, [], 14, 8, 14) == [(0.0, 8.0)]


def test_chunks_cover_duration_and_respect_limits():
    duration = 121.0
    silences = [(13.0, 13.4), (27.6, 28.0), (41.2, 41.7), (55.9, 56.2),
                (69.5, 69.9), (84.1, 84.4), (98.3, 98.8), (112.0, 112.5)]
    chunks = plan_chunks(duration, silences, 14, 8, 14)
    assert chunks[0][0] == 0.0
    assert abs(sum(length for _, length in chunks) - duration) < 0.05
    for start, length in chunks:
        assert 0 < length <= 14.001
        assert start + length <= duration + 0.001


def test_silence_midpoint_used_as_cut():
    chunks = plan_chunks(40.0, [(12.0, 14.0), (25.0, 27.0)], 14, 8, 14)
    assert chunks[0] == (0.0, 13.0)


def test_billing_minimum_15s_per_request():
    assert pricing.stt_billed_seconds([14.0, 14.0]) == 30
    assert pricing.stt_billed_seconds([15.0]) == 15
    assert pricing.stt_billed_seconds([15.5]) == 16
    assert pricing.stt_billed_seconds([80.2]) == 81
    assert pricing.stt_cost_rub(30, 0.1626) == 0.3252


def test_deepseek_token_breakdown_and_cost():
    usage = {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "prompt_cache_hit_tokens": 400,
        "prompt_cache_miss_tokens": 600,
    }
    tokens = pricing.token_breakdown(usage)
    assert tokens == {"prompt": 1000, "completion": 500, "cached": 400, "miss": 600}

    peak = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)      # среда, peak
    night = datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)    # off-peak
    assert pricing.is_peak(peak) is True
    assert pricing.is_peak(night) is False
    assert pricing.is_peak(datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)) is False  # суббота

    cost_peak = pricing.deepseek_cost_usd("deepseek-flash", usage, peak)
    cost_night = pricing.deepseek_cost_usd("deepseek-flash", usage, night)
    assert cost_peak["usd"] > cost_night["usd"] > 0
    assert abs(cost_night["usd"] * 2 - cost_peak["usd"]) < 1e-9


def test_deepseek_unknown_model_falls_back_to_flash():
    assert pricing.model_rates("custom-model") == pricing.DEEPSEEK_PRICING["deepseek-flash"]


def test_transcript_groups_paragraphs():
    segments = [{"text": "Раз. " * 100}, {"text": "Два. " * 100}, {"text": "Три. " * 100}]
    text = build_transcript(segments)
    assert "\n\n" in text
    assert text.count("Раз.") == 100
    assert text.count("Три.") == 100


def test_tidy_and_paragraphs():
    from app.stt import format_paragraphs, tidy_text

    assert tidy_text("закончить к 15. Декабря, а тест") == "закончить к 15 декабря, а тест"
    assert tidy_text("закончить к 15 . Декабря, а тест") == "закончить к 15 декабря, а тест"
    assert tidy_text("к 15. декабря, а тест") == "к 15 декабря, а тест"
    assert tidy_text("текст , с пробелами .") == "текст, с пробелами."
    long_text = " ".join([f"Это предложение номер {i}." for i in range(40)])
    paragraphs = format_paragraphs(long_text, limit=200)
    assert "\n\n" in paragraphs
    assert all(len(p) <= 260 for p in paragraphs.split("\n\n"))


def test_group_segments_into_paragraphs():
    from app.main import group_segments

    segments = [
        {"start": 0, "end": 1, "text": "а" * 400},
        {"start": 1, "end": 2, "text": "б" * 400},
        {"start": 2, "end": 3, "text": "в" * 50},
    ]
    paragraphs = group_segments(segments)
    assert len(paragraphs) == 2
    assert len(paragraphs[0]) == 2
    assert len(paragraphs[1]) == 1


def test_local_ai_managed_url():
    from app import local_ai

    assert local_ai.is_managed_url("http://127.0.0.1:11435/v1")
    assert local_ai.is_managed_url("http://localhost:11435")
    assert not local_ai.is_managed_url("https://api.deepseek.com")
    assert not local_ai.is_managed_url("http://127.0.0.1:11434/v1")


def test_yandex_ai_cost_rub():
    usage = {"prompt_tokens": 1000, "completion_tokens": 500}
    assert pricing.yandex_ai_cost_rub("yandexgpt-lite/latest", usage) == 0.3
    assert pricing.yandex_ai_cost_rub("yandexgpt-5-pro/latest", usage) == 1.8
