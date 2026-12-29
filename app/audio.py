"""Приведение любого входа к 16 кГц моно через ffmpeg.

faster-whisper умеет декодировать сам (через PyAV), но мы всё равно гоним
файл через ffmpeg заранее по трём причинам:

  * из двухгигабайтного mp4 сразу выкидывается видеодорожка — дальше по
    конвейеру едет несколько десятков мегабайт, а не весь фильм;
  * ffprobe даёт точную длительность ДО расшифровки, а без неё прогресс
    показать нечем: сегменты приходят потоком и знать, сколько их будет,
    невозможно;
  * поддерживается ровно то, что поддерживает ffmpeg, — включая экзотику
    вроде .amr с диктофона и .mkv с несколькими дорожками.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

TARGET_RATE = 16000
# Conservative speech-oriented preset; no silence removal or time stretching.
SPEECH_FILTER = ("highpass=f=70,afftdn=nr=8:nf=-50:tn=1:gs=5,"
                 "dynaudnorm=f=250:g=15:p=0.85:m=8:r=0.12:t=0.004")


class AudioError(RuntimeError):
    pass


def ffmpeg_exe() -> str:
    return os.environ.get("WHISPER_FFMPEG_EXE") or shutil.which("ffmpeg") or "ffmpeg"


def ensure_ffmpeg() -> None:
    if not shutil.which(ffmpeg_exe()):
        raise AudioError("FFmpeg не найден")
    if not os.environ.get("WHISPER_FFMPEG_EXE") and not shutil.which("ffprobe"):
        raise AudioError("ffprobe не найден в PATH")


def probe_duration(path: Path) -> float:
    """Длительность в секундах. 0.0 — если контейнер её не сообщает."""
    if os.environ.get("WHISPER_FFMPEG_EXE"):
        import av
        with av.open(str(path)) as container:
            stream = container.streams.audio[0]
            if stream.duration is not None:
                return float(stream.duration * stream.time_base)
            return float(container.duration or 0) / av.time_base
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AudioError(f"ffprobe не смог прочитать файл: {proc.stderr.strip()[:400]}")
    try:
        return float(json.loads(proc.stdout)["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError):
        return 0.0


def _convert(src: Path, dst: Path, codec: str, filters: str = "") -> float:
    """Normalize once, selecting the first audio track, without video or metadata."""
    ensure_ffmpeg()
    dst.parent.mkdir(parents=True, exist_ok=True)
    opts = ["-compression_level", "5", "-sample_fmt", "s16"] if codec == "flac" else []
    filter_args = ["-af", filters] if filters else []
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-protocol_whitelist", "file,pipe,crypto,data", "-i", str(src),
         "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
         "-ac", "1", "-ar", str(TARGET_RATE), *filter_args, "-c:a", codec, *opts, str(dst)],
        capture_output=True, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if proc.returncode != 0:
        dst.unlink(missing_ok=True)
        raise AudioError(f"ffmpeg не смог декодировать файл: {proc.stderr.strip()[:400]}")
    duration = probe_duration(dst)
    if duration <= 0:
        dst.unlink(missing_ok=True)
        raise AudioError("В файле нет звука или его длительность равна нулю")
    return duration


def to_wav(src: Path, dst: Path) -> float:
    """Legacy CLI format: 16 kHz mono PCM WAV."""
    return _convert(src, dst, "pcm_s16le")


def to_flac(src: Path, dst: Path) -> float:
    """16 kHz mono 16-bit lossless FLAC; no extra compression artifacts."""
    return _convert(src, dst, "flac")


def enhance_speech(src: Path, dst: Path) -> float:
    """Apply the optional conservative speech preset to normalized audio."""
    return _convert(src, dst, "flac", SPEECH_FILTER)

def decode_pcm(path: Path):
    """Decode the normalized audio straight into float32 samples, not a disk WAV."""
    from faster_whisper.audio import decode_audio
    return decode_audio(str(path), sampling_rate=TARGET_RATE)
