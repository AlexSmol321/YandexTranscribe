"""DeepSeek API (OpenAI-совместимый): краткое содержание, протокол, задачи, вопросы.

Модели нового API: deepseek-flash (V4.1 Flash) и deepseek-v4-pro.
Thinking-режим включается полем `thinking` и по умолчанию выключен — для
редактуры расшифровок он не нужен и только замедляет ответ.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .config import Config
from .net import urlopen as net_urlopen

MODEL_PRESETS = ["deepseek-flash", "deepseek-v4-pro"]

SYSTEM_PROMPT = (
    "Ты — аккуратный редактор расшифровок аудио и встреч. Отвечай по-русски, "
    "кратко и по делу, опирайся только на предоставленный текст. "
    "Ничего не выдумывай: если данных нет, так и напиши."
)

ACTIONS: dict[str, dict[str, str]] = {
    "summary": {
        "label": "Краткое содержание",
        "prompt": (
            "Ниже автоматическая расшифровка аудиозаписи. Сделай краткое содержание:\n"
            "- 5–8 пунктов, каждый в одно-два предложения;\n"
            "- выдели тему, ключевые факты, имена и числа;\n"
            "- если это встреча или звонок, добавь строку «Итог:».\n"
            "Только факты из текста."
        ),
    },
    "minutes": {
        "label": "Протокол встречи",
        "prompt": (
            "Составь протокол по расшифровке. Формат:\n"
            "**Тема** — одно предложение.\n"
            "**Участники** — только те, кто назван по имени.\n"
            "**Обсудили** — 3–7 пунктов.\n"
            "**Решения** — нумерованный список.\n"
            "**Задачи** — таблица: задача | ответственный | срок.\n\n"
            "Если чего-то нет в тексте — пиши «не указано», не придумывай."
        ),
    },
    "tasks": {
        "label": "Задачи и поручения",
        "prompt": (
            "Извлеки из расшифровки все поручения, договорённости и сроки.\n"
            "Таблица: № | задача | ответственный | срок | подтверждающая цитата.\n"
            "Включай только то, что реально прозвучало. Пустые поля — «не указано»."
        ),
    },
    "clean": {
        "label": "Литературная редакция",
        "prompt": (
            "Приведи расшифровку в читаемый вид: убери слова-паразиты, повторы и "
            "явные ошибки распознавания, расставь знаки препинания и разбей на абзацы. "
            "Сохрани смысл, имена, числа и порядок. Ничего не сокращай и не добавляй. "
            "Верни только готовый текст без комментариев."
        ),
    },
}


class LlmError(Exception):
    pass


def _chat_url(base_url: str) -> str:
    base = (base_url or Config.DEEPSEEK_BASE_URL).rstrip("/")
    return base + "/chat/completions"


def _is_yandex(base_url: str, model: str) -> bool:
    return (model or "").startswith("gpt://") or "yandex" in (base_url or "").lower()


def _request(url: str, key: str, payload: dict | None, timeout: int, method: str = "POST",
             scheme: str = "Bearer") -> tuple[int, dict]:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"{scheme} {key.strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with net_urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"error": {"message": body[:500]}}
        return exc.code, parsed
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LlmError(f"Сервис ИИ недоступен: {exc}") from exc


def _error_text(status: int, payload: dict, yandex: bool = False) -> str:
    error = payload.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or "")
    else:
        message = str(payload.get("message") or payload.get("detail") or "")
    if status in (401, 403):
        if yandex:
            return ("Yandex AI отклонил ключ или у сервисного аккаунта нет роли "
                    "ai.languageModels.user. Проверьте ключ и каталог.")
        return "DeepSeek отклонил API-ключ. Проверьте ключ в настройках."
    if status == 402:
        return "На балансе DeepSeek недостаточно средств."
    if status == 429:
        return ("Yandex AI ограничил частоту запросов, попробуйте через минуту."
                if yandex else "DeepSeek ограничил частоту запросов, попробуйте через минуту.")
    name = "Yandex AI" if yandex else "DeepSeek"
    return f"Ошибка {name} {status}: {message or 'без описания'}"


def chat(
    messages: list[dict],
    *,
    api_key: str,
    base_url: str,
    model: str,
    thinking: bool = False,
    max_tokens: int = 4096,
    timeout: int | None = None,
) -> dict:
    yandex = _is_yandex(base_url, model)
    payload: dict = {
        "model": model or Config.DEEPSEEK_MODEL,
        "messages": messages,
        "max_tokens": min(max_tokens, 2000) if yandex else max_tokens,
        "stream": False,
    }
    if yandex:
        payload["temperature"] = 0.2
    elif thinking:
        payload["thinking"] = {"type": "enabled"}
        payload["reasoning_effort"] = "high"
    else:
        payload["thinking"] = {"type": "disabled"}
        payload["temperature"] = 0.2

    last_error = ""
    for attempt in range(3):
        status, body = _request(_chat_url(base_url), api_key, payload, timeout or Config.DEEPSEEK_TIMEOUT,
                                scheme="Api-Key" if yandex else "Bearer")
        if status == 200:
            choices = body.get("choices") or []
            if not choices:
                raise LlmError("Сервис ИИ вернул пустой ответ.")
            message = choices[0].get("message") or {}
            content = (message.get("content") or "").strip()
            if not content:
                raise LlmError("Сервис ИИ вернул ответ без текста.")
            served = str(body.get("model") or model)
            if len(served) > 80 or "/" in served or "\\" in served:
                served = model
            return {"content": content, "model": served, "usage": body.get("usage") or {}}
        last_error = _error_text(status, body, yandex=yandex)
        if status in (429, 500, 502, 503, 504) and attempt < 2:
            time.sleep(2 * (attempt + 1))
            continue
        raise LlmError(last_error)
    raise LlmError(last_error or "Сервис ИИ не ответил.")


def test_connection(api_key: str, base_url: str, model: str) -> dict:
    if _is_yandex(base_url, model):
        try:
            result = chat(
                [{"role": "user", "content": "Ответь одним словом: привет"}],
                api_key=api_key, base_url=base_url, model=model, max_tokens=20, timeout=60,
            )
            return {"ok": True, "message": f"Ключ принят, модель {model} отвечает.",
                    "models": [model], "sample": result["content"][:80]}
        except LlmError as exc:
            return {"ok": False, "message": str(exc)}
    base = (base_url or Config.DEEPSEEK_BASE_URL).rstrip("/")
    status, body = _request(base + "/models", api_key, None, timeout=30, method="GET")
    if status == 200:
        models = [m.get("id") for m in (body.get("data") or []) if isinstance(m, dict)]
        hint = ", ".join(m for m in models if m)[:300]
        return {"ok": True, "message": "Ключ принят. Доступные модели: " + (hint or "не показаны"), "models": models}
    if status in (401, 403):
        return {"ok": False, "message": _error_text(status, body)}
    # некоторые шлюзы не отдают /models — проверяем коротким запросом
    try:
        result = chat(
            [{"role": "user", "content": "ping"}],
            api_key=api_key, base_url=base_url, model=model, max_tokens=5, timeout=60,
        )
        return {"ok": True, "message": f"Ключ принят, модель {result['model']} отвечает.", "models": []}
    except LlmError as exc:
        return {"ok": False, "message": str(exc)}


def _split_text(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for paragraph in text.split("\n"):
        if len(current) + len(paragraph) + 1 > limit and current:
            parts.append(current)
            current = ""
        while len(paragraph) > limit:
            parts.append(paragraph[:limit])
            paragraph = paragraph[limit:]
        current += paragraph + "\n"
    if current.strip():
        parts.append(current)
    return parts or [text]


def _compress(text: str, *, api_key: str, base_url: str, model: str, thinking: bool) -> str:
    result = chat(
        [
            {"role": "system", "content": "Ты сжимаешь фрагменты расшифровок, сохраняя факты, имена, числа и решения."},
            {"role": "user", "content": "Сожми фрагмент расшифровки в 8–12 предложений, без потери важных деталей:\n\n" + text},
        ],
        api_key=api_key, base_url=base_url, model=model, thinking=thinking, max_tokens=2048,
    )
    return result["content"]


def run_action(
    action: str,
    transcript: str,
    *,
    api_key: str,
    base_url: str,
    model: str,
    thinking: bool = False,
    prompt: str = "",
    max_chars: int | None = None,
) -> dict:
    if action not in ACTIONS and action != "custom":
        raise LlmError("Неизвестное действие.")
    limit = max_chars or Config.AI_MAX_CHARS

    if action == "custom":
        question = (prompt or "").strip()
        if not question:
            raise LlmError("Введите вопрос по расшифровке.")
        instruction = (
            "Ответь на вопрос пользователя, опираясь только на расшифровку ниже. "
            "Если ответа в тексте нет — так и скажи.\n\nВопрос: " + question
        )
        text = transcript[:limit]
        note = "\n\n[Текст сокращён из-за длины]" if len(transcript) > len(text) else ""
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": instruction + "\n\nРасшифровка:\n" + text + note},
        ]
        result = chat(messages, api_key=api_key, base_url=base_url, model=model,
                      thinking=thinking, max_tokens=4096)
        return result

    spec = ACTIONS[action]
    if action == "clean":
        text = transcript[:limit]
        note = "\n\n[Текст сокращён из-за длины]" if len(transcript) > len(text) else ""
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": spec["prompt"] + "\n\nРасшифровка:\n" + text + note},
        ]
        return chat(messages, api_key=api_key, base_url=base_url, model=model,
                    thinking=thinking, max_tokens=16000)

    if len(transcript) > limit:
        parts = _split_text(transcript, max(2000, limit // 2))
        summaries = []
        for part in parts:
            summaries.append(_compress(part, api_key=api_key, base_url=base_url,
                                       model=model, thinking=thinking))
        source = "\n\n".join(summaries)
        header = "Ниже конспекты фрагментов длинной расшифровки. Составь итоговый результат по ним.\n\n"
    else:
        source = transcript
        header = ""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": header + spec["prompt"] + "\n\nРасшифровка:\n" + source},
    ]
    return chat(messages, api_key=api_key, base_url=base_url, model=model,
                thinking=thinking, max_tokens=6000)
