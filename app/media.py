"""Работа с аудио через ffmpeg: нормализация, поиск тишины, нарезка на куски."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")


class MediaError(Exception):
    pass


def _run(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise MediaError(f"не найдена программа {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError("ffmpeg не успел обработать файл") from exc


def probe_duration(path: Path) -> float:
    proc = _run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        timeout=120,
    )
    if proc.returncode != 0:
        raise MediaError("не удалось прочитать файл: " + (proc.stderr.strip()[:300] or "неизвестный формат"))
    try:
        return float(proc.stdout.strip())
    except ValueError as exc:
        raise MediaError("не удалось определить длительность записи") from exc


def has_audio(path: Path) -> bool:
    proc = _run(
        [FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=codec_type", "-of", "default=nw=1:nk=1", str(path)],
        timeout=120,
    )
    return proc.returncode == 0 and "audio" in proc.stdout


def extract_audio(src: Path, dst: Path) -> None:
    """Первый аудиопоток → OggOpus 16 кГц моно (компактно для API v3)."""
    proc = _run(
        [FFMPEG, "-y", "-nostdin", "-v", "error", "-i", str(src),
         "-map", "0:a:0", "-vn", "-sn", "-dn",
         "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "32k",
         "-application", "voip", "-f", "ogg", str(dst)],
        timeout=1800,
    )
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size < 64:
        raise MediaError("не удалось извлечь звук: " + (proc.stderr.strip()[:300] or "нет аудиодорожки"))


def encode_slice(src: Path, dst: Path, start: float, length: float) -> None:
    """Кусок уже сжатого аудио (для очень длинных записей)."""
    proc = _run(
        [FFMPEG, "-y", "-nostdin", "-v", "error",
         "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(src),
         "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "32k",
         "-application", "voip", "-f", "ogg", str(dst)],
        timeout=600,
    )
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size < 64:
        raise MediaError("не удалось нарезать аудио: " + (proc.stderr.strip()[:200] or "пустой файл"))


def detect_silences(path: Path, noise_db: int = -32, min_duration: float = 0.35) -> list[tuple[float, float]]:
    """Паузы по данным silencedetect. Нужны, чтобы резать куски между словами."""
    proc = _run(
        [FFMPEG, "-nostdin", "-hide_banner", "-i", str(path),
         "-af", f"silencedetect=noise={noise_db}dB:d={min_duration}",
         "-f", "null", "-"],
        timeout=1800,
    )
    text = proc.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", text)]
    silences: list[tuple[float, float]] = []
    for i, start in enumerate(starts):
        end = ends[i] if i < len(ends) else start + min_duration
        if end > start:
            silences.append((start, end))
    silences.sort()
    return silences


def plan_chunks(
    duration: float,
    silences: list[tuple[float, float]],
    target: float,
    minimum: float,
    maximum: float,
) -> list[tuple[float, float]]:
    """План нарезки: (начало, длина). Режем по середине паузы, ближайшей к target."""
    if duration <= maximum:
        return [(0.0, round(duration, 3))]

    chunks: list[tuple[float, float]] = []
    pos = 0.0
    while duration - pos > maximum:
        desired = pos + target
        best: float | None = None
        for start, end in silences:
            if start < pos + minimum:
                continue
            if end > pos + maximum:
                continue
            middle = (start + end) / 2
            if middle < pos + minimum:
                continue
            if best is None or abs(middle - desired) < abs(best - desired):
                best = middle
        cut = best if best is not None else min(pos + target, duration)
        if cut - pos < minimum:
            cut = min(pos + minimum, duration)
        chunks.append((pos, round(min(cut, duration) - pos, 3)))
        pos = cut

    rest = duration - pos
    if chunks and rest < minimum:
        # короткий хвост лучше приклеить к предыдущему куску, если влезает в лимит
        prev_start, prev_len = chunks[-1]
        if prev_len + rest <= maximum:
            chunks[-1] = (prev_start, round(prev_len + rest, 3))
            return chunks
    chunks.append((round(pos, 3), round(rest, 3)))
    return chunks


def make_wav(src: Path, dst: Path) -> None:
    """WAV 16 кГц моно — вход для локального whisper.cpp."""
    proc = _run(
        [FFMPEG, "-y", "-nostdin", "-v", "error", "-i", str(src),
         "-map", "0:a:0", "-vn", "-sn", "-dn",
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)],
        timeout=1800,
    )
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size < 1024:
        raise MediaError("не удалось подготовить WAV: " + (proc.stderr.strip()[:200] or "нет аудио"))


def make_playback(src: Path, dst: Path) -> None:
    """Компактная копия записи для плеера в браузере (AAC, 48 кбит/с, моно)."""
    proc = _run(
        [FFMPEG, "-y", "-nostdin", "-v", "error", "-i", str(src),
         "-map", "0:a:0", "-vn", "-sn", "-dn",
         "-ac", "1", "-ar", "24000", "-c:a", "aac", "-b:a", "48k",
         "-movflags", "+faststart", str(dst)],
        timeout=1800,
    )
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size < 1024:
        raise MediaError("не удалось подготовить аудио для прослушивания: "
                         + (proc.stderr.strip()[:200] or "пустой файл"))


def make_test_audio(dst: Path) -> None:
    """Короткий сигнал для проверки ключа SpeechKit (не зависит от внешних файлов)."""
    proc = _run(
        [FFMPEG, "-y", "-nostdin", "-v", "error",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2:sample_rate=16000",
         "-ac", "1", "-c:a", "libopus", "-b:a", "32k", "-f", "ogg", str(dst)],
        timeout=60,
    )
    if proc.returncode != 0 or not dst.exists():
        raise MediaError("не удалось создать тестовый звук: " + proc.stderr.strip()[:200])
