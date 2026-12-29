"""Самопроверка: синтезируем фразу системным голосом и узнаём её обратно.

Смысл не в метрике качества (одна фраза ничего не измеряет), а в том, чтобы за
минуту убедиться на чужой машине: ffmpeg на месте, веса скачались, движок
считает, форматы рендерятся. Можно передать свой файл: selfcheck.py путь.wav
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import audio, formats  # noqa: E402
from app.config import settings  # noqa: E402
from app.engine import Engine, TranscribeOptions  # noqa: E402

PHRASE_RU = "Расшифровка урока по колористике идёт локально, без единого запроса наружу."
PHRASE_EN = "Local transcription works without a single request to the outside world."


def synthesize(dst: Path) -> tuple[str, str]:
    """→ (путь к файлу, ожидаемый текст). Пусто, если синтезатора нет."""
    if shutil.which("say"):  # macOS
        voices = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
        ru_voice = next(
            (line.split()[0] for line in voices.splitlines() if "ru_RU" in line), ""
        )
        aiff = dst.with_suffix(".aiff")
        if ru_voice:
            subprocess.run(["say", "-v", ru_voice, "-o", str(aiff), PHRASE_RU], check=True)
            return str(aiff), PHRASE_RU
        subprocess.run(["say", "-o", str(aiff), PHRASE_EN], check=True)
        return str(aiff), PHRASE_EN

    if shutil.which("espeak-ng") or shutil.which("espeak"):  # Linux
        binary = shutil.which("espeak-ng") or shutil.which("espeak")
        wav = dst.with_suffix(".espeak.wav")
        subprocess.run([binary, "-v", "ru", "-w", str(wav), PHRASE_RU], check=True)
        return str(wav), PHRASE_RU

    return "", ""


def overlap(expected: str, got: str) -> float:
    norm = lambda s: {w.strip(".,!?—:;»«").lower() for w in s.split() if len(w) > 2}
    exp, act = norm(expected), norm(got)
    return len(exp & act) / len(exp) if exp else 0.0


def main() -> int:
    audio.ensure_ffmpeg()
    settings.ensure_dirs()
    print(f"ffmpeg: ok\nмодель: {settings.model} · {settings.resolved_device}/{settings.resolved_compute_type}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        expected = ""
        if len(sys.argv) > 1:
            source = sys.argv[1]
        else:
            source, expected = synthesize(tmp_dir / "sample")
            if not source:
                print(
                    "Синтезатора речи в системе нет (say / espeak-ng). "
                    "Передайте свой файл: python scripts/selfcheck.py запись.mp3",
                    file=sys.stderr,
                )
                return 2
            print(f"синтезировал фразу: «{expected}»")

        wav = tmp_dir / "audio.wav"
        duration = audio.to_wav(Path(source), wav)
        print(f"перекодировал: {duration:.1f} с звука")

        engine = Engine(settings)
        options = TranscribeOptions(language="ru" if expected == PHRASE_RU else None)
        result = engine.transcribe(wav, options, duration)

        print(f"\nузнал ({result['language']}, {result['speed']}× реального времени):")
        print(f"  {result['text']}")

        srt = formats.to_srt(result)
        print(f"\nSRT: {len(srt.splitlines())} строк, реплик {srt.count('-->')}")
        assert "-->" in srt, "субтитры не собрались"
        assert formats.to_txt(result).strip(), "текст пустой"

        if expected:
            score = overlap(expected, result["text"])
            print(f"совпало слов: {score:.0%}")
            # Порог низкий намеренно: системный синтезатор — не человек, и
            # проверяем мы работоспособность конвейера, а не качество модели.
            if score < 0.5:
                print("подозрительно мало — проверьте модель и звук", file=sys.stderr)
                return 1
    print("\nвсё работает.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
