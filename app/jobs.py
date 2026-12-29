"""Очередь задач: один воркер, состояние в памяти, результат на диске.

Осознанно без Redis/Celery/БД — пакет должен запускаться одной командой на
чужой машине. Одного воркера достаточно, потому что расшифровка всё равно
упирается в CPU целиком: второй параллельный файл не ускорит ничего, зато
удвоит пиковую память.

Результат пишется в data/jobs/<id>/job.json и переживает рестарт: вчерашняя
расшифровка часовой лекции стоит слишком дорого, чтобы терять её из-за
перезапуска процесса.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import audio, diarization
from .config import Settings
from .engine import Engine, Progress, TranscribeOptions

log = logging.getLogger("whisper-lab.jobs")

QUEUED, RUNNING, DONE, ERROR, CANCELED = "queued", "running", "done", "error", "canceled"


@dataclass
class Job:
    id: str
    filename: str
    size: int
    options: dict
    status: str = QUEUED
    stage: str = "queued"
    progress: float = 0.0
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    duration: float = 0.0
    error: str = ""
    result: dict | None = None
    has_audio: bool = False
    optimized_size: int = 0
    original_audio_size: int = 0
    enhancement_warning: str = ""

    def public(self, with_result: bool = False) -> dict:
        data = asdict(self)
        result = data.pop("result")
        if with_result:
            data["result"] = result
        else:
            # В списке отдаём только сводку: сегменты часовой лекции — это
            # мегабайт JSON на каждую строку списка.
            data["summary"] = (
                {
                    "language": result.get("language"),
                    "speed": result.get("speed"),
                    "elapsed": result.get("elapsed"),
                    "chars": len(result.get("text") or ""),
                    "segments": len(result.get("segments") or []),
                }
                if result
                else None
            )
        return data


class JobStore:
    def __init__(self, settings: Settings, engine: Engine) -> None:
        self._settings = settings
        self._engine = engine
        self._jobs: dict[str, Job] = {}
        self._canceled: set[str] = set()
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")

    # --- пути ---

    def job_dir(self, job_id: str) -> Path:
        return self._settings.jobs_dir / job_id

    def audio_path(self, job_id: str) -> Path:
        directory = self.job_dir(job_id)
        flac = directory / "audio.flac"
        legacy = directory / "audio.wav"
        return legacy if not flac.exists() and legacy.exists() else flac

    def original_audio_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "audio-original.flac"

    # --- восстановление и уборка ---

    def restore(self) -> None:
        """Поднимает завершённые задачи с диска. Всё, что осталось в running
        или queued, — обрубки после падения процесса, помечаем ошибкой."""
        if not self._settings.jobs_dir.exists():
            return
        for path in sorted(self._settings.jobs_dir.glob("*/job.json")):
            try:
                data = json.loads(path.read_text("utf-8"))
                job = Job(**data)
            except Exception as exc:  # повреждённый файл не должен ронять старт
                log.warning("пропускаю %s: %s", path, exc)
                continue
            if job.status in (QUEUED, RUNNING):
                job.status = ERROR
                job.error = "процесс был перезапущен во время расшифровки"
            job.has_audio = self.audio_path(job.id).exists()
            original = self.original_audio_path(job.id)
            job.original_audio_size = original.stat().st_size if original.exists() else 0
            self._jobs[job.id] = job
        log.info("восстановлено задач: %d", len(self._jobs))

    def cleanup(self) -> int:
        """Удаляет задачи старше retention_hours."""
        hours = self._settings.retention_hours
        if hours <= 0:
            return 0
        deadline = time.time() - hours * 3600
        removed = 0
        for job in list(self._jobs.values()):
            if job.created_at < deadline:
                self.delete(job.id)
                removed += 1
        if removed:
            log.info("ретеншен: удалено задач %d", removed)
        return removed

    # --- CRUD ---

    def list(self) -> list[dict]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
        return [j.public() for j in jobs]

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def delete(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.status in (QUEUED,RUNNING):
                return False
            job = self._jobs.pop(job_id, None)
            self._canceled.discard(job_id)
        if job is None:
            return False
        shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
        return True

    def cancel(self, job_id: str) -> bool:
        """Мягкая отмена: очередь снимается сразу, идущая расшифровка — на
        ближайшей границе сегмента (прервать декодер посреди сегмента нечем)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status in (DONE, ERROR, CANCELED):
                return False
            self._canceled.add(job_id)
            if job.status == QUEUED:
                job.status = CANCELED
                job.stage = "canceled"
                job.finished_at = time.time()
                self._persist(job)
        return True

    def rename_speakers(self, job_id: str, names: dict[str, str]) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status not in (DONE,CANCELED) or not job.result:
                raise KeyError(job_id)
            labels = job.result.get("speaker_labels", {})
            if not names or any(k not in labels or not v.strip() or len(v.strip()) > 60 or any(ord(c)<32 for c in v) for k,v in names.items()):
                raise ValueError("Недопустимый спикер или имя (до 60 символов)")
            labels.update({k:v.strip() for k,v in names.items()})
            self._persist(job)
            return dict(labels)

    def set_segment_speaker(self, job_id: str, segment_id: int, speaker: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status not in (DONE,CANCELED) or not job.result:
                raise KeyError(job_id)
            labels = job.result.get("speaker_labels", {})
            if speaker not in labels:
                raise ValueError("Неизвестный спикер")
            segment = next((s for s in job.result.get("segments", []) if s.get("id") == segment_id), None)
            if segment is None:
                raise KeyError(segment_id)
            segment["speaker"] = speaker
            for word in segment.get("words") or []:
                word["speaker"] = speaker
            self._persist(job)
            return {"id":segment_id,"speaker":speaker}

    # --- постановка ---

    def submit(self, upload: Path, filename: str, size: int, options: TranscribeOptions) -> Job:
        # Уборка на каждой постановке, а не только на старте: сервис живёт
        # неделями, и без этого диск копил бы звук всех расшифровок подряд.
        self.cleanup()
        job_id = uuid.uuid4().hex[:12]
        target_dir = self.job_dir(job_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        source = target_dir / f"source{Path(filename).suffix.lower()[:12]}"
        shutil.move(str(upload), source)

        job = Job(id=job_id, filename=filename, size=size, options=asdict(options))
        with self._lock:
            self._jobs[job_id] = job
        self._persist(job)
        self._pool.submit(self._run, job_id, source, options)
        return job

    # --- воркер ---

    def _run(self, job_id: str, source: Path, options: TranscribeOptions) -> None:
        job = self.get(job_id)
        if job is None or job_id in self._canceled:
            return
        job.status = RUNNING
        job.stage = "convert"
        job.started_at = time.time()
        self._persist(job)

        try:
            media = self.job_dir(job_id) / "audio.flac"
            job.duration = audio.to_flac(source, media)
            if options.enhance:
                job.stage = "enhance"
                self._persist(job)
                original = self.original_audio_path(job_id)
                media.replace(original)
                try:
                    enhanced_duration = audio.enhance_speech(original, media)
                    if abs(enhanced_duration - job.duration) > 0.1:
                        raise audio.AudioError("После фильтрации изменилась длительность")
                    job.original_audio_size = original.stat().st_size
                except Exception as exc:
                    # No silent loss of the original or invented success.
                    media.unlink(missing_ok=True)
                    original.replace(media)
                    job.enhancement_warning = "Улучшение не сработало; использован обычный звук: " + str(exc)[:300]
                    log.exception("speech enhancement failed")
            job.optimized_size = media.stat().st_size
            source.unlink(missing_ok=True)  # оригинал больше не нужен: он самый тяжёлый
            job.has_audio = True
            job.stage = "transcribe"
            self._persist(job)

            def on_progress(p: Progress) -> None:
                # Прогресс живёт только в памяти: писать job.json на каждый
                # сегмент — это тысячи лишних записей на диск за расшифровку.
                job.progress = (0.8 if options.diarize else 1.0) * min(1.0, p.processed / p.total) if p.total else 0.0

            result = self._engine.transcribe(
                media,
                options,
                job.duration,
                on_progress=on_progress,
                is_canceled=lambda: job_id in self._canceled,
            )

            if options.diarize and job_id not in self._canceled:
                job.stage = "diarize"
                job.progress = 0.8
                try:
                    turns = diarization.diarize(media, self._settings.diarization_dir, options.num_speakers,
                        lambda p: setattr(job, "progress", 0.8 + 0.2 * min(1.0, max(0.0,p))),
                        lambda: job_id in self._canceled)
                    if job_id not in self._canceled:
                        result = diarization.associate(result, turns)
                except Exception as exc:
                    log.exception("speaker separation failed")
                    result["diarization_status"] = "error"
                    result["diarization_error"] = str(exc)[:400]

            if job_id in self._canceled:
                job.status = CANCELED
                job.stage = "canceled"
                # Частичную расшифровку сохраняем: полчаса работы лучше, чем ноль.
                job.result = result
            else:
                job.status = DONE
                job.stage = "done"
                job.progress = 1.0
                job.result = result

            if not self._settings.keep_audio:
                media.unlink(missing_ok=True)
                self.original_audio_path(job_id).unlink(missing_ok=True)
                job.original_audio_size = 0
                job.has_audio = False
        except Exception as exc:
            log.exception("задача %s упала", job_id)
            job.status = ERROR
            job.stage = "error"
            job.error = str(exc)[:1000]
        finally:
            job.finished_at = time.time()
            self._canceled.discard(job_id)
            self._persist(job)

    # --- диск ---

    def _persist(self, job: Job) -> None:
        path = self.job_dir(job.id)
        path.mkdir(parents=True, exist_ok=True)
        tmp = path / "job.json.tmp"
        tmp.write_text(json.dumps(asdict(job), ensure_ascii=False), "utf-8")
        tmp.replace(path / "job.json")
