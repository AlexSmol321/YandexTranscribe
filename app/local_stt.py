"""Локальное распознавание через whisper.cpp (без интернета)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import media, offline, stt
from .config import Config

LANGUAGE_MAP = {
    "ru-RU": "ru", "en-US": "en", "kk-KZ": "kk", "uz-UZ": "uz", "tr-TR": "tr",
    "de-DE": "de", "fr-FR": "fr", "es-ES": "es", "it-IT": "it", "pt-PT": "pt", "pl-PL": "pl",
}


class LocalSttError(Exception):
    pass


def _language(code: str) -> str:
    return LANGUAGE_MAP.get(code or "", (code or "ru")[:2].lower() or "ru")


def _threads() -> int:
    try:
        count = os.cpu_count() or 4
    except NotImplementedError:
        count = 4
    return max(1, min(8, count - 1))


def transcribe(source: Path, duration: float, language: str, model: str,
               progress_cb=None) -> dict:
    binary = offline.whisper_binary()
    if not binary:
        raise LocalSttError("Локальный движок Whisper не найден в этой сборке")
    if not offline.model_ready(model):
        raise LocalSttError(
            "Локальная модель не скачана. Откройте «Настройки → Офлайн-распознавание» "
            "и скачайте модель."
        )

    wav = Config.TMP_DIR / f"{source.stem}-local.wav"
    out_base = Config.TMP_DIR / f"{source.stem}-local-out"
    json_path = Path(str(out_base) + ".json")
    media.make_wav(source, wav)
    command = [
        str(binary), "-m", str(offline.model_path(model)), "-f", str(wav),
        "-l", _language(language), "-oj", "-of", str(out_base), "-pp",
        "-t", str(_threads()),
    ]
    started = time.time()
    timeout = min(6 * 3600, max(300, duration * 10))
    tail: list[str] = []
    try:
        try:
            proc = subprocess.Popen(
                command, cwd=str(binary.parent), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1,
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) == 4551:
                raise LocalSttError(
                    "Windows Application Control (Smart App Control) заблокировал "
                    "whisper-cli.exe, WinError 4551. Отключите Smart App Control "
                    "или используйте подписанную сборку."
                ) from exc
            raise
        assert proc.stdout is not None
        for line in proc.stdout:
            tail.append(line.rstrip())
            match = re.search(r"progress\s*=\s*(\d+)%", line)
            if match and progress_cb:
                progress_cb(int(match.group(1)))
            if time.time() - started > timeout:
                proc.kill()
                raise LocalSttError("Локальное распознавание не уложилось в отведённое время")
        code = proc.wait(timeout=30)
        if code != 0:
            detail = " | ".join(tail[-4:])[:400]
            raise LocalSttError(f"Whisper завершился с ошибкой: {detail}")
        if not json_path.exists():
            raise LocalSttError("Whisper не вернул файл с результатом")
        payload = json.loads(json_path.read_text(encoding="utf-8"))
    finally:
        wav.unlink(missing_ok=True)
        json_path.unlink(missing_ok=True)

    segments = []
    for row in payload.get("transcription") or []:
        text = (row.get("text") or "").strip()
        offsets = row.get("offsets") or {}
        if not text:
            continue
        try:
            start = float(offsets.get("from", 0)) / 1000
            end = float(offsets.get("to", 0)) / 1000
        except (TypeError, ValueError):
            continue
        segments.append({"start": round(start, 2), "end": round(end, 2), "text": text})

    if not segments:
        raise LocalSttError("Whisper не распознал речь в записи")
    raw_text = " ".join(segment["text"] for segment in segments)
    return {
        "text": stt.format_paragraphs(stt.tidy_text(raw_text)),
        "segments": segments,
        "billed_seconds": 0,
    }
