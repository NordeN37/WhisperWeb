"""Пакетная расшифровка без сервера: python -m app.cli <файлы или каталог>.

Тот же движок, что и у веб-страницы, но без HTTP — чтобы прогнать папку с
уроками ночью и получить рядом .srt и .txt, или встроить вызов в чужой скрипт.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import audio, formats
from .config import settings
from .engine import Engine, Progress, TranscribeOptions

MEDIA_EXT = {
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma", ".amr",
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts",
}


def collect(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files += sorted(p for p in path.rglob("*") if p.suffix.lower() in MEDIA_EXT)
        elif path.exists():
            files.append(path)
        else:
            print(f"пропускаю {path}: файла нет", file=sys.stderr)
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="whisper-lab",
        description="Расшифровка аудио и видео локально, на Whisper large-v3-turbo",
    )
    parser.add_argument("inputs", nargs="+", help="файлы или каталоги")
    parser.add_argument("-o", "--out", default="", help="каталог для результатов (по умолчанию рядом с исходником)")
    parser.add_argument("-f", "--formats", default="txt,srt", help="txt,srt,vtt,md,json")
    parser.add_argument("-l", "--language", default="", help="ru, en… (пусто — автоопределение)")
    parser.add_argument("--translate", action="store_true", help="перевести на английский")
    parser.add_argument("--no-vad", action="store_true", help="не вырезать тишину")
    parser.add_argument("--no-words", action="store_true", help="без пословных таймингов (быстрее)")
    parser.add_argument("--beam", type=int, default=5)
    parser.add_argument("--hotwords", default="", help="термины и имена собственные")
    parser.add_argument("--prompt", default="", help="затравка: контекст и стиль")
    parser.add_argument("--keep-wav", action="store_true", help="оставить перекодированный wav")
    args = parser.parse_args(argv)

    wanted = [f.strip() for f in args.formats.split(",") if f.strip()]
    unknown = [f for f in wanted if f not in formats.FORMATS]
    if unknown:
        parser.error(f"неизвестный формат: {', '.join(unknown)}; доступны {', '.join(formats.FORMATS)}")

    files = collect(args.inputs)
    if not files:
        parser.error("нечего расшифровывать")

    audio.ensure_ffmpeg()
    settings.ensure_dirs()
    engine = Engine(settings)
    options = TranscribeOptions(
        language=args.language or None,
        task="translate" if args.translate else "transcribe",
        beam_size=args.beam,
        vad=not args.no_vad,
        word_timestamps=not args.no_words,
        initial_prompt=args.prompt,
        hotwords=args.hotwords,
    )

    print(f"модель {settings.model} · {settings.resolved_device}/{settings.resolved_compute_type}")
    failed = 0
    for i, src in enumerate(files, start=1):
        out_dir = Path(args.out) if args.out else src.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        wav = out_dir / f"{src.stem}.16k.wav"
        print(f"[{i}/{len(files)}] {src.name}", flush=True)
        try:
            started = time.time()
            duration = audio.to_wav(src, wav)

            def on_progress(p: Progress, _total=duration) -> None:
                if not _total:
                    return
                pct = min(100, int(p.processed / _total * 100))
                print(f"\r    {pct:3d}%  {p.segments} реплик", end="", flush=True)

            result = engine.transcribe(wav, options, duration, on_progress=on_progress)
            print(f"\r    готово за {result['elapsed']} с ({result['speed']}× реального времени), язык {result['language']}")
            for fmt in wanted:
                body, _, ext = formats.render(result, fmt)
                (out_dir / f"{src.stem}.{ext}").write_text(body, "utf-8")
        except Exception as exc:
            failed += 1
            print(f"\r    ошибка: {exc}", file=sys.stderr)
        finally:
            if not args.keep_wav:
                wav.unlink(missing_ok=True)

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
