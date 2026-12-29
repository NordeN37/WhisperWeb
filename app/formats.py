"""Экспорт результата: txt, srt, vtt, json, md.

Отдельный модуль, потому что вся ценность расшифровки — в том, во что её потом
превращают: субтитры к уроку, текст для статьи, тайм-коды для нарезки клипов.

Главное здесь — пересборка субтитров. Сегменты whisper бывают по 15 секунд и на
120 символов; в кадр такое не влезает. Если есть пословные тайминги, режем
сегмент на реплики по длине, паузе и длительности — как это делают нормальные
субтитровщики.
"""

from __future__ import annotations

import json
from .diarization import label
from typing import Iterator

# Ориентиры Netflix/BBC: 42 символа в строке, максимум две строки, реплика не
# длиннее 7 секунд и не короче ~0.7.
MAX_LINE = 42
MAX_LINES = 2
MAX_CUE_SEC = 6.0
MIN_CUE_SEC = 0.7
# Пауза между словами, по которой всегда рвём реплику: это конец фразы.
SPLIT_GAP = 0.7


def _ts(seconds: float, sep: str = ",") -> str:
    seconds = max(0.0, float(seconds))
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _wrap(text: str, width: int = MAX_LINE, max_lines: int = MAX_LINES) -> str:
    """Жадный перенос по словам. Хвост, не влезший в max_lines, дописываем в
    последнюю строку — обрезать текст субтитра нельзя ни при каких условиях."""
    words = text.split()
    if not words:
        return ""
    lines: list[str] = [""]
    for word in words:
        candidate = f"{lines[-1]} {word}".strip()
        if len(candidate) <= width or not lines[-1]:
            lines[-1] = candidate
        elif len(lines) < max_lines:
            lines.append(word)
        else:
            lines[-1] = candidate
    return "\n".join(lines)


def _cues(result: dict, max_line: int, max_cue_sec: float) -> Iterator[dict]:
    """Реплики для субтитров: из слов, если они есть, иначе — из сегментов."""
    # Небольшой запас: две строки по max_line не всегда собираются из реплики
    # ровно в 2×max_line символов — границы слов почти никогда не совпадают с
    # границей строки, и последнее слово вылезало бы за край.
    limit = max_line * MAX_LINES - 4
    for seg in result.get("segments", []):
        words = seg.get("words")
        text = (seg.get("text") or "").strip()
        if not words:
            if text:
                yield {"start": seg["start"], "end": seg["end"], "text": text, "speaker": seg.get("speaker")}
            continue

        chunk: list[dict] = []
        for word in words:
            if chunk:
                gap = word["start"] - chunk[-1]["end"]
                length = len("".join(w["word"] for w in chunk).strip()) + len(word["word"])
                too_long = length > limit
                too_slow = word["end"] - chunk[0]["start"] > max_cue_sec
                if gap > SPLIT_GAP or too_long or too_slow:
                    yield dict(_cue(chunk), speaker=seg.get("speaker"))
                    chunk = []
            chunk.append(word)
        if chunk:
            yield dict(_cue(chunk), speaker=seg.get("speaker"))


def _cue(words: list[dict]) -> dict:
    text = "".join(w["word"] for w in words).strip()
    start = words[0]["start"]
    end = words[-1]["end"]
    # Однословную реплику («Да.») иначе не успевают прочитать.
    if end - start < MIN_CUE_SEC:
        end = start + MIN_CUE_SEC
    return {"start": start, "end": end, "text": text}


def to_srt(result: dict, max_line: int = MAX_LINE, max_cue_sec: float = MAX_CUE_SEC) -> str:
    out: list[str] = []
    for i, cue in enumerate(_cues(result, max_line, max_cue_sec), start=1):
        out.append(
            f"{i}\n{_ts(cue['start'])} --> {_ts(cue['end'])}\n{_wrap((label(result,cue.get('speaker'))+": " if cue.get('speaker') else "")+cue['text'], max_line)}\n"
        )
    return "\n".join(out)


def to_vtt(result: dict, max_line: int = MAX_LINE, max_cue_sec: float = MAX_CUE_SEC) -> str:
    out = ["WEBVTT\n"]
    for cue in _cues(result, max_line, max_cue_sec):
        out.append(
            f"{_ts(cue['start'], '.')} --> {_ts(cue['end'], '.')}\n"
            f"{_wrap((label(result,cue.get('speaker'))+": " if cue.get('speaker') else "")+cue['text'], max_line)}\n"
        )
    return "\n".join(out)


def to_txt(result: dict) -> str:
    """Сплошной текст абзацами: новый абзац на паузе длиннее двух секунд."""
    if result.get("speaker_labels"):
        return "\n".join(f"[{_ts(seg['start'], '.')[:8]}] {label(result,seg.get('speaker'))}: {seg['text'].strip()}" for seg in result.get("segments",[]) if seg.get("text", "").strip())+"\n"
    paragraphs: list[list[str]] = [[]]
    prev_end: float | None = None
    for seg in result.get("segments", []):
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if prev_end is not None and seg["start"] - prev_end > 2.0 and paragraphs[-1]:
            paragraphs.append([])
        paragraphs[-1].append(text)
        prev_end = seg["end"]
    return "\n\n".join(" ".join(p) for p in paragraphs if p).strip() + "\n"


def to_md(result: dict) -> str:
    """Текст с тайм-кодами каждые полминуты — удобно вычитывать и цитировать."""
    head = [
        "# Расшифровка",
        "",
        f"- язык: `{result.get('language')}` "
        f"(уверенность {result.get('language_probability')})",
        f"- длительность: {_ts(result.get('duration', 0), '.')}",
        f"- модель: `{result.get('model')}`, "
        f"скорость {result.get('speed')}× реального времени",
        "",
    ]
    if result.get("speaker_labels"):
        return "\n".join(head)+"\n"+"\n\n".join(f"**[{_ts(seg['start'], '.')[:8]}] {label(result,seg.get('speaker'))}:** {seg['text'].strip()}" for seg in result.get("segments",[]) if seg.get("text", "").strip())+"\n"
    body: list[str] = []
    next_mark = 0.0
    for seg in result.get("segments", []):
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if seg["start"] >= next_mark:
            body.append(f"\n**[{_ts(seg['start'], '.')[:8]}]**\n")
            next_mark = seg["start"] + 30
        body.append(text)
    return "\n".join(head) + " ".join(body).strip() + "\n"


def to_json(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


FORMATS = {
    "txt": ("text/plain; charset=utf-8", "txt", to_txt),
    "srt": ("application/x-subrip; charset=utf-8", "srt", to_srt),
    "vtt": ("text/vtt; charset=utf-8", "vtt", to_vtt),
    "md": ("text/markdown; charset=utf-8", "md", to_md),
    "json": ("application/json; charset=utf-8", "json", to_json),
}


def render(result: dict, fmt: str) -> tuple[str, str, str]:
    """→ (содержимое, mime, расширение). KeyError, если формат неизвестен."""
    mime, ext, fn = FORMATS[fmt]
    return fn(result), mime, ext
