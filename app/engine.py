"""Обёртка над faster-whisper: одна загруженная модель на процесс.

Почему faster-whisper, а не openai-whisper и не transformers: это CTranslate2,
без torch в зависимостях (весь пакет ставится за полминуты и весит ~200 МБ
против четырёх гигабайт), int8 на CPU из коробки и тот же самый large-v3-turbo
по качеству. Метал на Mac CTranslate2 не поддерживает — если нужен GPU на
ноутбуке, это whisper.cpp, о нём написано в README.

Модель грузится лениво и ровно один раз: 1.6 ГБ весов в оперативке — это
дорого, но перезагружать их на каждый файл ещё дороже. Расшифровки
сериализованы локом: CTranslate2 внутри и так забирает все ядра, параллельные
запросы просто отбирали бы их друг у друга и раздували пиковую память.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .config import Settings

log = logging.getLogger("whisper-lab.engine")


@dataclass
class TranscribeOptions:
    # None → определяем язык по первым 30 секундам.
    language: str | None = None
    # transcribe — как есть; translate — сразу на английский (обратно нельзя,
    # whisper умеет переводить только В английский).
    task: str = "transcribe"
    beam_size: int = 5
    vad: bool = True
    # Пословные тайминги нужны для караоке-субтитров и для нарезки клипов;
    # стоят примерно +15% времени.
    word_timestamps: bool = True
    # Затравка: имена, термины, названия брендов. Whisper дописывает текст
    # «после» неё и потому подхватывает написание.
    initial_prompt: str = ""
    # То же, но без влияния на стиль — просто словарь подсказок (faster-whisper).
    hotwords: str = ""
    diarize: bool = True
    num_speakers: int = 0
    enhance: bool = False


@dataclass
class Progress:
    stage: str = "transcribe"
    processed: float = 0.0
    total: float = 0.0
    segments: int = 0


ProgressFn = Callable[[Progress], None]
CancelFn = Callable[[], bool]


class Engine:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model = None
        self._load_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._loaded_at: float | None = None

    # --- состояние ---

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def info(self) -> dict:
        return {
            "model": "large-v3-turbo" if os.environ.get("WHISPER_DESKTOP") else self._settings.model,
            "device": self._settings.resolved_device,
            "compute_type": self._settings.resolved_compute_type,
            "loaded": self.is_loaded,
            "loaded_at": self._loaded_at,
            "busy": self._run_lock.locked(),
        }

    # --- загрузка ---

    def load(self):
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            from faster_whisper import WhisperModel

            started = time.time()
            device = self._settings.resolved_device
            compute_type = self._settings.resolved_compute_type
            log.info(
                "загружаю %s (device=%s, compute_type=%s)",
                self._settings.model,
                device,
                compute_type,
            )
            kwargs: dict = {
                "device": device,
                "compute_type": compute_type,
                "download_root": str(self._settings.download_root),
            }
            if self._settings.cpu_threads > 0:
                kwargs["cpu_threads"] = self._settings.cpu_threads
            self._model = WhisperModel(self._settings.model, **kwargs)
            self._loaded_at = time.time()
            log.info("модель готова за %.1f с", self._loaded_at - started)
            return self._model

    # --- работа ---

    def transcribe(
        self,
        wav_path: Path,
        options: TranscribeOptions,
        duration: float,
        on_progress: ProgressFn | None = None,
        is_canceled: CancelFn | None = None,
    ) -> dict:
        model = self.load()
        kwargs: dict = {
            "language": options.language or None,
            "task": options.task,
            "beam_size": max(1, options.beam_size),
            "vad_filter": options.vad,
            "word_timestamps": options.word_timestamps,
            # Ключевая настройка для длинных записей: с включённым
            # condition_on_previous_text whisper на паузе может «зациклиться» и
            # переписывать одну фразу до конца файла. Ценой чуть худшей связности
            # выключаем — на часовых лекциях это разница между расшифровкой и мусором.
            "condition_on_previous_text": False,
        }
        if options.initial_prompt:
            kwargs["initial_prompt"] = options.initial_prompt
        if options.hotwords:
            kwargs["hotwords"] = options.hotwords

        with self._run_lock:
            started = time.time()
            segments_iter, info = model.transcribe(str(wav_path), **kwargs)
            total = duration or float(getattr(info, "duration", 0.0) or 0.0)
            segments = list(
                self._drain(segments_iter, total, on_progress, is_canceled)
            )

        text = "".join(s["text"] for s in segments).strip()
        return {
            "language": info.language,
            "language_probability": round(float(info.language_probability or 0.0), 4),
            "duration": round(total, 3),
            "task": options.task,
            "model": "large-v3-turbo" if os.environ.get("WHISPER_DESKTOP") else self._settings.model,
            "elapsed": round(time.time() - started, 2),
            # Во сколько раз быстрее реального времени — самая наглядная метрика,
            # когда выбираешь между turbo, large-v3 и small.
            "speed": round(total / (time.time() - started), 2) if total else 0.0,
            "segments": segments,
            "text": text,
        }

    @staticmethod
    def _drain(
        segments_iter: Iterable,
        total: float,
        on_progress: ProgressFn | None,
        is_canceled: CancelFn | None,
    ):
        """Вытягивает ленивый генератор сегментов, попутно считая прогресс.

        Расшифровка начинается только здесь: model.transcribe() возвращает
        генератор и мгновенно отдаёт управление. Отмена возможна ровно в этой
        точке — между сегментами; прервать сам декодер нечем.
        """
        count = 0
        for seg in segments_iter:
            if is_canceled is not None and is_canceled():
                log.info("расшифровка отменена на %.1f с", seg.end)
                break
            count += 1
            words = None
            if seg.words:
                words = [
                    {
                        "start": round(w.start, 3),
                        "end": round(w.end, 3),
                        "word": w.word,
                        "prob": round(float(w.probability or 0.0), 3),
                    }
                    for w in seg.words
                ]
            yield {
                "id": seg.id,
                "start": round(seg.start, 3),
                "end": round(seg.end, 3),
                "text": seg.text,
                "words": words,
                # no_speech_prob > 0.6 при пустом тексте — верный признак того,
                # что модель «услышала» речь в тишине (классическая галлюцинация
                # вроде «Субтитры сделал DimaTorzok»).
                "no_speech_prob": round(float(seg.no_speech_prob or 0.0), 3),
                "avg_logprob": round(float(seg.avg_logprob or 0.0), 3),
            }
            if on_progress is not None:
                on_progress(
                    Progress(
                        stage="transcribe",
                        processed=float(seg.end),
                        total=total,
                        segments=count,
                    )
                )
