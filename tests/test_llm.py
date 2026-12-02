import json
from datetime import datetime, timezone

import pytest

from app import llm, pricing


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode()


def fake_request_factory(calls):
    def _request(url, key, payload, timeout, method="POST"):
        calls.append({"url": url, "key": key, "payload": payload, "method": method})
        return 200, {
            "model": payload["model"],
            "choices": [{"message": {"content": "Готовый ответ"}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200,
                      "prompt_cache_hit_tokens": 300, "prompt_cache_miss_tokens": 700},
        }
    return _request


def test_chat_sends_thinking_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_request", fake_request_factory(calls))
    result = llm.chat([{"role": "user", "content": "привет"}],
                      api_key="sk-test", base_url="https://api.deepseek.com",
                      model="deepseek-flash", thinking=True)
    assert result["content"] == "Готовый ответ"
    body = calls[0]["payload"]
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"
    assert "temperature" not in body
    assert calls[0]["url"] == "https://api.deepseek.com/chat/completions"


def test_chat_non_thinking_sets_temperature(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "_request", fake_request_factory(calls))
    llm.chat([{"role": "user", "content": "привет"}],
             api_key="sk-test", base_url="https://api.deepseek.com",
             model="deepseek-flash", thinking=False)
    body = calls[0]["payload"]
    assert body["thinking"] == {"type": "disabled"}
    assert body["temperature"] == 0.2


def test_run_action_custom_requires_prompt():
    with pytest.raises(llm.LlmError):
        llm.run_action("custom", "текст", api_key="k", base_url="https://api.deepseek.com",
                       model="deepseek-flash", prompt="  ")


def test_cost_from_usage():
    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000,
             "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 1_000_000}
    peak = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)
    cost = pricing.deepseek_cost_usd("deepseek-flash", usage, at=peak)
    assert cost["tokens"]["miss"] == 1_000_000
    assert cost["usd"] == pytest.approx(1.5)
