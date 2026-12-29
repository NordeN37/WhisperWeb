"""Конфигурация whisper-lab.

Всё читается из переменных окружения с рабочими значениями по умолчанию:
пакет должен запускаться `make run` в пустом каталоге, без единой настройки.
Правки нужны только для GPU-машины и для выноса под чужой домен.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Корень пакета: whisper-lab/. Все пути по умолчанию считаем от него, а не от
# текущего каталога — иначе `python -m app.main` из другого места разложит
# модели и результаты где попало.
BASE_DIR = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on", "да")


def _detect_device() -> str:
    """auto → cuda, если CTranslate2 видит карту; иначе cpu.

    Проверяем через сам ctranslate2, а не через nvidia-smi: важно не наличие
    драйвера в системе, а то, собран ли с CUDA тот рантайм, который будет
    считать. На Mac это всегда cpu — Metal в CTranslate2 не поддержан.
    """
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
    except Exception:
        pass
    return "cpu"


@dataclass(frozen=True)
class Settings:
    # --- модель ---
    # Имя из каталога faster-whisper (large-v3-turbo, large-v3, medium, small…)
    # либо repo_id на Hugging Face с уже сконвертированными весами CTranslate2.
    model: str = field(default_factory=lambda: _env("WHISPER_MODEL", "large-v3-turbo"))
    device: str = field(default_factory=lambda: _env("WHISPER_DEVICE", "auto"))
    # Пусто → выбираем по устройству: int8 на CPU, float16 на карте.
    compute_type: str = field(default_factory=lambda: _env("WHISPER_COMPUTE_TYPE"))
    # 0 → CTranslate2 сам возьмёт число ядер.
    cpu_threads: int = field(default_factory=lambda: _env_int("WHISPER_CPU_THREADS", 0))
    download_root: Path = field(
        default_factory=lambda: Path(_env("WHISPER_MODELS_DIR") or BASE_DIR / "models")
    )
    # Грузить веса на старте, а не на первом запросе. Для сервиса под нагрузкой
    # это правильно, для ноутбука — лишние полторы минуты при каждом рестарте.
    preload: bool = field(default_factory=lambda: _env_bool("WHISPER_PRELOAD", False))

    diarization_dir: Path = field(default_factory=lambda: Path(_env("WHISPER_DIARIZATION_DIR") or BASE_DIR / "models" / "diarization"))

    # --- хранилище ---
    data_dir: Path = field(
        default_factory=lambda: Path(_env("WHISPER_DATA_DIR") or BASE_DIR / "data")
    )
    max_upload_mb: int = field(default_factory=lambda: _env_int("WHISPER_MAX_UPLOAD_MB", 4096))
    # Держим нормализованный FLAC после расшифровки: страница синхронно
    # проигрывает звук и подсвечивает реплику. Сжатие FLAC без потерь.
    keep_audio: bool = field(default_factory=lambda: _env_bool("WHISPER_KEEP_AUDIO", True))
    # 0 → не удалять ничего.
    retention_hours: int = field(default_factory=lambda: _env_int("WHISPER_RETENTION_HOURS", 0))

    # --- сеть ---
    host: str = field(default_factory=lambda: _env("WHISPER_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("WHISPER_PORT", 8199))
    # Пусто → без авторизации. Это осознанный дефолт для localhost; при выносе
    # наружу токен обязателен, о чём кричит /api/health и README.
    api_token: str = field(default_factory=lambda: _env("WHISPER_API_TOKEN"))
    cors_origins: str = field(default_factory=lambda: _env("WHISPER_CORS_ORIGINS"))

    @property
    def resolved_device(self) -> str:
        return _detect_device() if self.device == "auto" else self.device

    @property
    def resolved_compute_type(self) -> str:
        if self.compute_type:
            return self.compute_type
        return "float16" if self.resolved_device == "cuda" else "int8"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    def ensure_dirs(self) -> None:
        for path in (self.download_root, self.data_dir, self.jobs_dir, self.uploads_dir):
            path.mkdir(parents=True, exist_ok=True)


settings = Settings()
