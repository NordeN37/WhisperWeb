# Whisper Desktop

Native window (Qt WebEngine), FastAPI runs privately on a private loopback port (8200 by default) and stops with the application. No browser, Python, FFmpeg or internet access is required **after packaging**. Whisper large-v3-turbo and the two speaker models are bundled; all results are local. Data are stored in the user's application data directory, not inside the read-only app bundle. Uses CPU int8 by default, including on machines without CUDA.

## Build on the target OS/architecture

Python 3.13 (64-bit):

```sh
python -m venv .venv
# macOS/Linux:
.venv/bin/python -m pip install -r desktop/requirements-build.txt
.venv/bin/python desktop/build.py
# Windows PowerShell:
.venv\Scripts\python.exe -m pip install -r desktop/requirements-build.txt
.venv\Scripts\python.exe desktop/build.py
```

Run `python desktop/fetch_models.py` to fetch and verify pinned public model assets before a fresh build. Builder expects the offline assets in `models/`: `whisper/{config.json,model.bin,tokenizer.json,vocabulary.json,preprocessor_config.json}` (or existing Hugging Face model cache snapshot), and `diarization/{embedding.onnx,segmentation.onnx}`. `--models PATH` accepts the same asset layout from a separate model archive. The existing model snapshot is revision `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf` of `mobiuslabsgmbh/faster-whisper-large-v3-turbo`. The builder embeds the target platform's FFmpeg from `imageio-ffmpeg` and checks required filters. It records SHA-256 for bundled assets. No model is downloaded at application startup. For cross-platform builds, transfer only the model assets (dereferenced files, not cache symlinks) and source, then install target-platform build dependencies; do not copy this Mac's virtual environment.

Output `dist-desktop/Whisper Desktop.app` (macOS), `dist-desktop/Whisper Desktop/Whisper Desktop.exe` (Windows), or `dist-desktop/Whisper Desktop/Whisper Desktop` (Linux). Distribute the **entire** `.app` or portable directory, not just the executable. Separate builds for native architectures. macOS build targets macOS 14+ and is ad-hoc signed locally (not notarized for public distribution); Windows signing and Linux system Qt/GL/XCB libraries may be necessary depending on the host. Packaging is not cross-compiling. Tested platforms are recorded in the root README; do not claim others have been verified until run on those platforms.

Smoke test: pass `--self-test path/to/spoken-audio.wav` to executable; it exercises bundled FFmpeg, enhancement, Whisper and diarization. For Windows use a console build if stdout is needed. The GUI has standard save-file dialogs for export.

MCP: click **MCP** in the desktop toolbar for its stable URL, show/copy the private token and copy Claude Code JSON. The endpoint shares the exact GUI queue and outputs. No remote bind. The optional `WHISPER_DESKTOP_PORT` changes its port; changing the port requires reconfiguring clients. See `../MCP.md` for clients.
