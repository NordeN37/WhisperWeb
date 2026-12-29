"""HTTP-слой whisper-lab: JSON-API + статическая страница.

Границы пакета намеренно узкие — файл на вход, текст и субтитры на выход. Ни
базы, ни очередей, ни знания о том, кто его дёргает. Именно поэтому его можно
целиком скопировать в другой проект: `cp -r whisper-lab /куда-нибудь`.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import audio, formats
from .config import BASE_DIR, settings
from .engine import Engine, TranscribeOptions
from .jobs import JobStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("whisper-lab")

engine = Engine(settings)
store = JobStore(settings, engine)
mcp = None
if settings.api_token and (os.environ.get("WHISPER_DESKTOP") or os.environ.get("WHISPER_MCP_ENABLED", "").lower() in ("1", "true", "yes", "on")):
    from .mcp_server import create_mcp
    mcp = create_mcp(store, settings)

STATIC_DIR = BASE_DIR / "static"
CHUNK = 1 << 20  # 1 МБ: заливка двухгигабайтного mp4 не должна лежать в памяти


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    audio.ensure_ffmpeg()
    store.restore()
    store.cleanup()
    if settings.preload:
        engine.load()
    if not settings.api_token and settings.host not in ("127.0.0.1", "localhost"):
        log.warning(
            "сервис слушает %s без WHISPER_API_TOKEN — расшифровки открыты всем, "
            "кто дотянется до порта",
            settings.host,
        )
    if mcp is not None:
        async with mcp.session_manager.run():
            yield
    else:
        yield


app = FastAPI(title="Whisper Web", version="2.3.0", lifespan=lifespan)
if mcp is not None:
    app.mount("/mcp", mcp.asgi_app)

if settings.cors_origins:
    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )


def require_token(request: Request, token: str = Query("", include_in_schema=False)) -> None:
    """Токен из заголовка X-Api-Token либо из ?token= — второе нужно для тегов
    <audio> и прямых ссылок на скачивание, куда заголовок не подставить."""
    if not settings.api_token:
        return
    supplied = request.headers.get("x-api-token", "") or token
    if not secrets.compare_digest(supplied, settings.api_token):
        raise HTTPException(status_code=401, detail="неверный или отсутствующий токен")


Auth = Depends(require_token)


# --- служебное ---


@app.get("/api/ping")
def ping() -> dict:
    """Без авторизации: healthcheck контейнера не должен знать токен, а сам
    факт «процесс жив» секретом не является."""
    return {"status": "ok"}


@app.get("/api/health")
def health(_: None = Auth) -> dict:
    return {
        "status": "ok",
        "engine": engine.info(),
        "queue": sum(1 for j in store.list() if j["status"] in ("queued", "running")),
        "limits": {"max_upload_mb": settings.max_upload_mb},
        "auth": bool(settings.api_token) and not bool(os.environ.get("WHISPER_DESKTOP")),
        "keep_audio": settings.keep_audio,
        "retention_hours": settings.retention_hours,
        "mcp_enabled": mcp is not None,
    }


@app.post("/api/model/load")
def model_load(_: None = Auth) -> dict:
    """Прогрев: первый вызов скачивает веса (~1.6 ГБ) и держит их в памяти."""
    engine.load()
    return engine.info()


# --- задачи ---


@app.get("/api/jobs")
def jobs_list(_: None = Auth) -> list[dict]:
    return store.list()


@app.post("/api/jobs", status_code=202)
async def jobs_create(
    _: None = Auth,
    file: UploadFile = File(...),
    language: str = Form(""),
    task: str = Form("transcribe"),
    beam_size: int = Form(5),
    vad: bool = Form(True),
    word_timestamps: bool = Form(True),
    initial_prompt: str = Form(""),
    hotwords: str = Form(""),
    diarize: bool = Form(True),
    num_speakers: int = Form(0, ge=0, le=20),
    enhance: bool = Form(False),
) -> dict:
    if task not in ("transcribe", "translate"):
        raise HTTPException(422, "task: transcribe или translate")

    limit = settings.max_upload_mb * 1024 * 1024
    settings.ensure_dirs()
    size = 0
    with tempfile.NamedTemporaryFile(
        dir=settings.uploads_dir, delete=False, suffix=".upload"
    ) as tmp:
        tmp_path = Path(tmp.name)
        while chunk := await file.read(CHUNK):
            size += len(chunk)
            if size > limit:
                tmp.close()
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(413, f"файл больше {settings.max_upload_mb} МБ")
            tmp.write(chunk)
    if size == 0:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(422, "пустой файл")

    options = TranscribeOptions(
        language=(language or "").strip() or None,
        task=task,
        beam_size=beam_size,
        vad=vad,
        word_timestamps=word_timestamps or diarize,
        initial_prompt=initial_prompt.strip(),
        hotwords=hotwords.strip(),
        diarize=diarize,
        num_speakers=num_speakers,
        enhance=enhance,
    )
    job = store.submit(tmp_path, file.filename or "audio", size, options)
    return job.public()


@app.get("/api/jobs/{job_id}")
def jobs_get(job_id: str, _: None = Auth, full: bool = False) -> dict:
    job = store.get(job_id)
    if job is None:
        raise HTTPException(404, "задача не найдена")
    return job.public(with_result=full)


@app.patch("/api/jobs/{job_id}/speakers")
def jobs_rename_speakers(job_id: str, names: dict[str,str] = Body(...), _: None = Auth) -> dict:
    try:
        return {"speaker_labels": store.rename_speakers(job_id,names)}
    except KeyError:
        raise HTTPException(404,"Нет готовой расшифровки")
    except ValueError as exc:
        raise HTTPException(422,str(exc))


@app.patch("/api/jobs/{job_id}/segments/{segment_id}/speaker")
def jobs_segment_speaker(job_id: str, segment_id: int, body: dict[str,str] = Body(...), _: None = Auth) -> dict:
    try:
        return store.set_segment_speaker(job_id,segment_id,body.get("speaker", ""))
    except KeyError:
        raise HTTPException(404,"Нет готовой реплики")
    except ValueError as exc:
        raise HTTPException(422,str(exc))


@app.post("/api/jobs/{job_id}/cancel")
def jobs_cancel(job_id: str, _: None = Auth) -> dict:
    if not store.cancel(job_id):
        raise HTTPException(409, "задача уже завершена или не найдена")
    return {"status": "canceling"}


@app.delete("/api/jobs/{job_id}")
def jobs_delete(job_id: str, _: None = Auth) -> dict:
    if not store.delete(job_id):
        raise HTTPException(404, "задача не найдена")
    return {"status": "deleted"}


@app.get("/api/jobs/{job_id}/audio")
def jobs_audio(job_id: str, _: None = Auth, variant: str = Query("processed", pattern="^(processed|original)$")) -> FileResponse:
    job = store.get(job_id)
    if job is None:
        raise HTTPException(404, "задача не найдена")
    path = store.original_audio_path(job_id) if variant == "original" else store.audio_path(job_id)
    if not path.exists():
        raise HTTPException(404, "звук не сохранён (WHISPER_KEEP_AUDIO=false)")
    return FileResponse(path, media_type="audio/flac" if path.suffix == ".flac" else "audio/wav")


@app.get("/api/jobs/{job_id}/download")
def jobs_download(
    job_id: str,
    fmt: str = Query("txt", alias="format"),
    max_line: int = Query(formats.MAX_LINE, ge=16, le=120),
    max_cue_sec: float = Query(formats.MAX_CUE_SEC, ge=1.0, le=15.0),
    inline: bool = False,
    _: None = Auth,
) -> Response:
    job = store.get(job_id)
    if job is None or job.result is None:
        raise HTTPException(404, "результата ещё нет")
    if fmt not in formats.FORMATS:
        raise HTTPException(422, f"формат: {', '.join(formats.FORMATS)}")

    kwargs = {"max_line": max_line, "max_cue_sec": max_cue_sec} if fmt in ("srt", "vtt") else {}
    body = formats.FORMATS[fmt][2](job.result, **kwargs)
    mime, ext = formats.FORMATS[fmt][0], formats.FORMATS[fmt][1]

    if inline:
        return PlainTextResponse(body, media_type=mime)
    stem = re.sub(r"[^\w.\-]+", "_", Path(job.filename).stem)[:80] or job.id
    filename = f"{stem}.{ext}"
    ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
    return Response(body, media_type=mime, headers={"Content-Disposition": disposition})


# --- страница ---

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.exception_handler(audio.AudioError)
def audio_error(_: Request, exc: audio.AudioError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=500)


def run() -> None:
    import uvicorn

    settings.ensure_dirs()
    log.info(
        "whisper-lab → http://%s:%d  (модель %s, %s/%s)",
        settings.host,
        settings.port,
        settings.model,
        settings.resolved_device,
        settings.resolved_compute_type,
    )
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        # Заливка гигабайтного файла по медленному каналу не должна отваливаться
        # по таймауту keep-alive.
        timeout_keep_alive=120,
    )


if __name__ == "__main__":
    run()
