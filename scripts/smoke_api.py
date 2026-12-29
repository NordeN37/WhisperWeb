"""Проверка HTTP-слоя целиком, в одном процессе и без открытого порта.

Гоняет реальный файл через очередь: загрузка → перекодирование → расшифровка →
все пять форматов на выходе. Нужна, чтобы после переезда пакета в другой проект
одной командой убедиться, что живы не только движок (это делает selfcheck.py),
но и API со страницей.

    python scripts/smoke_api.py [файл.mp3]
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PHRASE = "Проверка интерфейса: очередь, форматы и страница."


def sample(dst: Path) -> Path:
    """Короткая фраза системным синтезатором; иначе — 3 секунды тона."""
    if shutil.which("say"):
        voices = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
        voice = next((l.split()[0] for l in voices.splitlines() if "ru_RU" in l), "")
        out = dst / "sample.aiff"
        subprocess.run(["say", *(["-v", voice] if voice else []), "-o", str(out), PHRASE], check=True)
        return out
    out = dst / "sample.wav"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=3", str(out)],
        check=True,
    )
    return out


def main() -> int:
    try:
        from fastapi.testclient import TestClient
    except ImportError:
        print("нужен httpx: pip install httpx", file=sys.stderr)
        return 2

    from app.main import app

    ok = True

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and condition
        print(f"  {'✓' if condition else '✗'} {name}{f' — {detail}' if detail else ''}")

    with tempfile.TemporaryDirectory() as tmp, TestClient(app) as client:
        print("служебное:")
        check("GET /api/ping", client.get("/api/ping").status_code == 200)
        health = client.get("/api/health").json()
        check("GET /api/health", health["status"] == "ok",
              f"{health['engine']['model']} · {health['engine']['device']}/{health['engine']['compute_type']}")
        page = client.get("/")
        check("GET / (страница)", page.status_code == 200 and "whisper-lab" in page.text)
        for asset in ("/static/app.js", "/static/styles.css"):
            check(f"GET {asset}", client.get(asset).status_code == 200)

        src = Path(sys.argv[1]) if len(sys.argv) > 1 else sample(Path(tmp))
        print(f"\nзадача ({src.name}):")
        with src.open("rb") as fh:
            created = client.post(
                "/api/jobs",
                files={"file": (src.name, fh, "application/octet-stream")},
                data={"language": "ru", "beam_size": "1"},
            )
        check("POST /api/jobs", created.status_code == 202, str(created.status_code))
        if created.status_code != 202:
            print(created.text[:500], file=sys.stderr)
            return 1

        job_id = created.json()["id"]
        deadline = time.time() + 600
        status = ""
        while time.time() < deadline:
            job = client.get(f"/api/jobs/{job_id}").json()
            status = job["status"]
            if status in ("done", "error", "canceled"):
                break
            time.sleep(1)
        check("задача досчиталась", status == "done", job.get("error") or status)
        if status != "done":
            return 1

        full = client.get(f"/api/jobs/{job_id}?full=true").json()
        text = full["result"]["text"]
        check("текст не пустой", bool(text.strip()), text[:70])
        check("сегменты с таймингами", bool(full["result"]["segments"][0]["words"]))
        check("GET /api/jobs (список)", any(j["id"] == job_id for j in client.get("/api/jobs").json()))
        check("GET audio", client.get(f"/api/jobs/{job_id}/audio").status_code == 200)

        print("\nформаты:")
        for fmt, marker in (("txt", ""), ("srt", "-->"), ("vtt", "WEBVTT"), ("md", "#"), ("json", "segments")):
            res = client.get(f"/api/jobs/{job_id}/download?format={fmt}")
            body = res.text
            check(fmt, res.status_code == 200 and marker in body and len(body) > 10, f"{len(body)} байт")
        check("неизвестный формат → 422",
              client.get(f"/api/jobs/{job_id}/download?format=doc").status_code == 422)

        print("\nуборка:")
        check("DELETE", client.delete(f"/api/jobs/{job_id}").status_code == 200)
        check("после удаления → 404", client.get(f"/api/jobs/{job_id}").status_code == 404)

    print("\n" + ("всё зелёное." if ok else "есть провалы, см. ✗ выше"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
