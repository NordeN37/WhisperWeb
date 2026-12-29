# WhisperWeb Desktop

Offline transcription in a standalone window. Whisper Large-v3 Turbo, speaker diarization models and FFmpeg are bundled. Nothing is sent to a cloud transcription service.

- Windows x64: extract the ZIP, run `Whisper Desktop.exe`.
- macOS 14+ Apple Silicon or Intel: choose the corresponding ZIP, extract, drag `Whisper Desktop.app` into Applications. Locally ad-hoc-signed, not Developer ID notarized. macOS may require manually allowing the app once.
- Linux x64 (Ubuntu 24.04 or compatible): extract the tar.gz and run `./Whisper Desktop/Whisper Desktop`; a graphical session and standard Qt/X11/OpenGL system libraries are required (Ubuntu: `sudo apt install libxcb-cursor0 libxcb-xinerama0 libxcb-shape0 libxcb-icccm4 libxcb-keysyms1 libxcb-image0 libxcb-render-util0 libxcb-xkb1 libxkbcommon-x11-0 libgl1 libegl1 libnss3 libasound2t64`).

Keep the entire unpacked application folder. MCP connection (localhost, token displayed in the desktop toolbar) shares the GUI queue and results. No separate Python or FFmpeg install, and no model download is needed at runtime. CPU inference; 8 GB RAM recommended. Results are saved in your local application-data directory.

If a package was split into `.part01`, `.part02` files because of GitHub's per-asset size cap, download all parts and concatenate in numeric order before extraction (`cat NAME.part* > NAME` on macOS/Linux; `copy /b NAME.part01+NAME.part02 NAME` in Windows Command Prompt). SHA256 manifests are included for integrity verification. The tag is published only after all platform builds/tests pass.
