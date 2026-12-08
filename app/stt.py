"""Клиент Yandex SpeechKit v3 (асинхронное распознавание файла).

Преимущества перед v1: пунктуация и числительные (literatureText), таймкоды слов,
нет лимита 30 секунд на запрос и не нужен Object Storage — аудио уходит в base64.
Один файл до ~40 МБ OggOpus (примерно 2,5 часа) распознаётся одним запросом;
более длинные записи режутся по паузам на части.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import media
from .config import Config
from .net import urlopen as net_urlopen

STT_HOST = "https://stt.api.cloud.yandex.net"
OPERATION_HOST = "https://operation.api.cloud.yandex.net"
MAX_PART_BYTES = 38 * 1024 * 1024     # base64 такого файла ≈ 51 МБ
MAX_PART_SECONDS = 2400               # 40 минут


class SttError(Exception):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _headers(key: str, auth_type: str, folder_id: str = "") -> dict[str, str]:
    if (auth_type or "api_key").lower() in ("iam", "bearer", "token"):
        headers = {"Authorization": f"Bearer {key.strip()}"}
        if folder_id:
            headers["x-folder-id"] = folder_id.strip()
        return headers
    return {"Authorization": f"Api-Key {key.strip()}"}


def _request(url: str, key: str, auth_type: str, payload: dict | None = None,
             method: str = "POST", timeout: int = 120,
             folder_id: str = "") -> tuple[int, dict]:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={**_headers(key, auth_type, folder_id), "Content-Type": "application/json"},
    )
    try:
        with net_urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(body or "{}")
            except json.JSONDecodeError:
                return response.status, {"raw": body[:1000]}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"message": body[:500]}
        return exc.code, parsed
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SttError(f"Yandex SpeechKit недоступен: {exc}") from exc


def explain(status: int, payload: dict) -> str:
    code = str(payload.get("code") or payload.get("error_code") or "")
    message = str(payload.get("message") or payload.get("error_message") or "")
    if status in (401, 403) or code in ("UNAUTHENTICATED", "PERMISSION_DENIED", "FORBIDDEN"):
        return ("Yandex отклонил ключ или у него нет прав на SpeechKit. Проверьте API-ключ "
                "и роль ai.speechkit-stt.user в настройках.")
    if status == 429:
        return "Yandex ограничил частоту запросов, попробуйте позже."
    return f"Ошибка SpeechKit {status}: {message or 'без описания'}"


def _stream_objects(raw: str) -> list[dict]:
    """gRPC-gateway отдаёт поток JSON-объектов подряд, без массива."""
    decoder = json.JSONDecoder()
    objects: list[dict] = []
    index = 0
    while index < len(raw):
        while index < len(raw) and raw[index] in " \r\n\t":
            index += 1
        if index >= len(raw):
            break
        try:
            obj, index = decoder.raw_decode(raw, index)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict):
            objects.append(obj.get("result", obj))
    return objects


def _ms(value) -> float:
    try:
        return int(str(value)) / 1000.0
    except (TypeError, ValueError):
        return 0.0


PUNCT = ".,!?;:…«»\"'()[]—–-"


def _clean(token: str) -> str:
    return token.strip(PUNCT).lower()


def _align_words(normalized_text: str, words: list[dict]) -> list[dict]:
    """Сопоставляет токены нормализованного текста со словами, у которых есть таймкоды.

    Нормализация меняет числа («пятнадцатому» → «15»), поэтому при расхождении
    пропускаем столько слов, сколько нужно, чтобы совпал следующий токен.
    """
    tokens = [t for t in normalized_text.split() if t.strip()]
    aligned: list[dict] = []
    wi = 0
    for index, token in enumerate(tokens):
        clean = _clean(token)
        if not clean or wi >= len(words):
            continue
        if _clean(words[wi].get("text") or "") == clean:
            aligned.append({"text": token, "start": _ms(words[wi].get("startTimeMs")),
                            "end": _ms(words[wi].get("endTimeMs"))})
            wi += 1
            continue
        next_clean = _clean(tokens[index + 1]) if index + 1 < len(tokens) else ""
        found = None
        if next_clean:
            for offset in range(1, min(8, len(words) - wi)):
                if _clean(words[wi + offset].get("text") or "") == next_clean:
                    found = offset
                    break
        if found:
            aligned.append({"text": token, "start": _ms(words[wi].get("startTimeMs")),
                            "end": _ms(words[wi + found - 1].get("endTimeMs"))})
            wi += found
        else:
            aligned.append({"text": token, "start": _ms(words[wi].get("startTimeMs")),
                            "end": _ms(words[wi].get("endTimeMs"))})
            wi += 1
    return aligned


def _sentence_segments(normalized_text: str, words: list[dict]) -> list[dict]:
    aligned = _align_words(normalized_text, words)
    if len(aligned) < 3:
        return []

    sentences: list[list[dict]] = []
    current: list[dict] = []
    for token in aligned:
        current.append(token)
        if token["text"].endswith((".", "!", "?", "…")):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)

    segments: list[dict] = []
    for sentence in sentences:
        # длинное предложение режем по запятой ближе к середине (или по паузе между словами)
        if sentence[-1]["end"] - sentence[0]["start"] > 18 and len(sentence) > 12:
            middle = len(sentence) // 2
            commas = [i for i in range(4, len(sentence) - 4)
                      if sentence[i - 1]["text"].endswith((",", ";", ":"))]
            if commas:
                cut = min(commas, key=lambda i: abs(i - middle))
            else:
                gaps = [(sentence[i]["start"] - sentence[i - 1]["end"], i)
                        for i in range(4, len(sentence) - 4)]
                cut = min(gaps, key=lambda item: (abs(item[1] - middle) - item[0] * 2,))[1]
            parts = [sentence[:cut], sentence[cut:]]
        else:
            parts = [sentence]
        for part in parts:
            text = " ".join(t["text"] for t in part).strip()
            if not text:
                continue
            segments.append({
                "start": round(part[0]["start"], 2),
                "end": round(part[-1]["end"], 2),
                "text": text[:1].upper() + text[1:],
            })
    return segments


def _words_to_segments(words: list[dict]) -> list[dict]:
    """Слова с таймкодами → фрагменты по 1–12 секунд для SRT."""
    segments: list[dict] = []
    current: list[dict] = []

    def flush() -> None:
        if not current:
            return
        text = " ".join(w["text"] for w in current).strip()
        if text:
            segments.append({
                "start": round(current[0]["start"], 2),
                "end": round(current[-1]["end"], 2),
                "text": text[:1].upper() + text[1:],
            })
        current.clear()

    for word in words:
        text = (word.get("text") or "").strip()
        if not text:
            continue
        start, end = _ms(word.get("startTimeMs")), _ms(word.get("endTimeMs"))
        if current:
            gap = start - current[-1]["end"]
            length = start - current[0]["start"]
            if gap > 0.9 or length > 12 or len(current) >= 32:
                flush()
        current.append({"text": text, "start": start, "end": end})
    flush()
    return segments


MONTHS = {
    "января", "февраля", "марта", "апреля", "мая", "июня", "июля",
    "августа", "сентября", "октября", "ноября", "декабря",
}


def tidy_text(text: str) -> str:
    """Правит типовые артефакты пунктуатора: «к 15. Декабря» → «к 15 декабря»."""
    def month_fix(match: re.Match) -> str:
        word = match.group(2)
        if word.lower().rstrip(".") in MONTHS:
            return f"{match.group(1)} {word.lower()}"
        return match.group(0)

    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"(\d+)\.\s+([А-ЯЁа-яё][а-яё]+)", month_fix, text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def format_paragraphs(text: str, limit: int = 650) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]
    if not sentences:
        return text.strip()
    paragraphs: list[str] = []
    current = ""
    for sentence in sentences:
        if current and len(current) + len(sentence) + 1 > limit:
            paragraphs.append(current)
            current = ""
        current = f"{current} {sentence}".strip()
    if current:
        paragraphs.append(current)
    return "\n\n".join(paragraphs)


def _parse_result(objects: list[dict]) -> tuple[str, list[dict]]:
    texts: list[str] = []
    normalized: list[str] = []
    words: list[dict] = []
    for item in objects:
        final = item.get("final") or {}
        for alternative in final.get("alternatives") or []:
            if alternative.get("text"):
                texts.append(alternative["text"].strip())
            for word in alternative.get("words") or []:
                if word.get("text"):
                    words.append(word)
        refinement = (item.get("finalRefinement") or {}).get("normalizedText") or {}
        for alternative in refinement.get("alternatives") or []:
            if alternative.get("text"):
                normalized.append(alternative["text"].strip())

    text = tidy_text(" ".join(normalized if normalized else texts).strip())
    segments = _sentence_segments(text, words) if normalized else []
    if not segments:
        segments = _words_to_segments(words)
    return text, segments


def _recognize_part(path: Path, language: str, key: str, folder_id: str,
                    auth_type: str, duration: float,
                    progress: Callable[[float], None] | None = None) -> tuple[str, list[dict]]:
    content = base64.b64encode(path.read_bytes()).decode()
    payload = {
        "content": content,
        "recognitionModel": {
            "model": Config.STT_MODEL,
            "audioFormat": {"containerAudio": {"containerAudioType": "OGG_OPUS"}},
            "textNormalization": {
                "textNormalization": "TEXT_NORMALIZATION_ENABLED",
                "literatureText": True,
                "profanityFilter": False,
            },
            "languageRestriction": {
                "restrictionType": "WHITELIST",
                "languageCode": [language or "ru-RU"],
            },
        },
    }
    status, operation = _request(STT_HOST + "/stt/v3/recognizeFileAsync", key, auth_type,
                                 payload, timeout=180, folder_id=folder_id)
    if status != 200 or not operation.get("id"):
        message = explain(status, operation)
        if status in (401, 403):
            raise SttError(message, status=status)
        raise SttError(message, status=status)

    op_id = operation["id"]
    started = time.time()
    expected = max(6.0, duration / 25.0 + 3.0)
    timeout_at = time.time() + max(180.0, duration / 6.0 + 120.0)
    done = False
    while time.time() < timeout_at:
        time.sleep(2.0)
        status, state = _request(f"{OPERATION_HOST}/operations/{op_id}", key, auth_type,
                                 method="GET", timeout=30, folder_id=folder_id)
        if status != 200:
            raise SttError(explain(status, state), status=status)
        if progress:
            progress(min(0.9, (time.time() - started) / expected))
        if state.get("done"):
            done = True
            if state.get("error"):
                error = state["error"]
                raise SttError(f"SpeechKit не распознал запись: {error.get('message') or error.get('code')}")
            break
    if not done:
        raise SttError("SpeechKit не успел распознать запись за отведённое время")

    query = urllib.parse.urlencode({"operationId": op_id})
    raw = _get_stream(f"{STT_HOST}/stt/v3/getRecognition?{query}", key, auth_type, folder_id)
    if not raw:
        raise SttError("SpeechKit вернул пустой результат")
    return _parse_result(raw)


def _get_stream(url: str, key: str, auth_type: str, folder_id: str = "",
                timeout: int = 180) -> list[dict]:
    request = urllib.request.Request(url, headers=_headers(key, auth_type, folder_id), method="GET")
    try:
        with net_urlopen(request, timeout=timeout) as response:
            return _stream_objects(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {"message": body[:500]}
        raise SttError(explain(exc.code, payload), status=exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SttError(f"Yandex SpeechKit недоступен: {exc}") from exc


def transcribe_file(
    source: Path,
    duration: float,
    language: str,
    key: str,
    folder_id: str,
    auth_type: str,
    progress_cb: Callable[[int], None] | None = None,
) -> dict:
    """Кодирует аудио, при необходимости режет на части и распознаёт."""
    workdir = Config.TMP_DIR
    workdir.mkdir(parents=True, exist_ok=True)
    token = source.stem
    full = workdir / f"{token}-stt.ogg"
    parts: list[tuple[float, float, Path]] = []
    media.extract_audio(source, full)

    try:
        size = full.stat().st_size
        if size <= MAX_PART_BYTES and duration <= MAX_PART_SECONDS:
            parts = [(0.0, duration, full)]
        else:
            silences = media.detect_silences(full)
            plan = media.plan_chunks(duration, silences, 1800, 300, MAX_PART_SECONDS)
            parts = []
            for index, (start, length) in enumerate(plan):
                part_path = workdir / f"{token}-part{index:02d}.ogg"
                media.encode_slice(full, part_path, start, length)
                parts.append((start, length, part_path))

        texts: list[str] = []
        segments: list[dict] = []
        billed = 0
        for index, (offset, length, path) in enumerate(parts):
            def report(fraction: float, i=index) -> None:
                if progress_cb:
                    overall = (i + fraction) / len(parts)
                    progress_cb(int(min(95, 10 + overall * 85)))

            part_text, part_segments = _recognize_part(path, language, key, folder_id,
                                                       auth_type, length, report)
            if part_text:
                texts.append(part_text)
            for segment in part_segments:
                segment["start"] = round(segment["start"] + offset, 2)
                segment["end"] = round(segment["end"] + offset, 2)
                segments.append(segment)
            # оплата: минимум 15 секунд за запрос, дальше посекундно
            billed += max(15, int(length + 0.999))
            if progress_cb:
                progress_cb(int(min(96, 10 + (index + 1) / len(parts) * 85)))
    finally:
        full.unlink(missing_ok=True)
        for _, _, path in parts:
            path.unlink(missing_ok=True)

    if not texts and not segments:
        raise SttError("SpeechKit не распознал речь в записи")
    full_text = format_paragraphs("\n\n".join(texts))
    return {"text": full_text, "segments": segments, "billed_seconds": billed}


def test_key(key: str, folder_id: str, auth_type: str) -> dict:
    """Проверка ключа коротким сигналом через тот же v3-эндпоинт."""
    Config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    sample = Config.TMP_DIR / "stt-key-test.ogg"
    media.make_test_audio(sample)
    try:
        _recognize_part(sample, "ru-RU", key, folder_id, auth_type, 1.2)
        return {"ok": True, "message": "Ключ принят, SpeechKit v3 отвечает.", "status": 200}
    except SttError as exc:
        if exc.status in (401, 403):
            return {"ok": False, "message": exc.message, "status": exc.status}
        if "не распознал" in exc.message.lower():
            return {"ok": True, "message": "Ключ принят, сервис доступен (тестовый сигнал без речи).", "status": 200}
        return {"ok": False, "message": exc.message, "status": exc.status}
    finally:
        sample.unlink(missing_ok=True)
