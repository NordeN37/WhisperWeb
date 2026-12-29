# Third-party components

WhisperWeb's release embeds independent redistribution components. Their original licenses and notices apply; they are not relicensed by this project.

- OpenAI Whisper (MIT): https://github.com/openai/whisper — converted CTranslate2 weights https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo/tree/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf (MIT).
- pyannote segmentation 3.0 (MIT): https://huggingface.co/pyannote/segmentation-3.0 ; ONNX distribution https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models.
- 3D-Speaker ERes2Net (Apache 2.0): https://github.com/modelscope/3D-Speaker ; ONNX distribution https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models.
- FFmpeg: public release builds use the independent LGPL FFmpeg 7.1.1 executable built by `desktop/build_ffmpeg.sh` without GPL/nonfree libraries. Corresponding exact source archive, license files and build recipe are in `licenses/` inside each public release. https://github.com/FFmpeg/FFmpeg/tree/n7.1.1. Local developer builds can use the separate `imageio-ffmpeg` executable instead; those are not the public release builds.
- Qt/PySide6 6.10.2 (LGPL/GPL alternatives): https://download.qt.io/official_releases/qt/6.10/6.10.2/single/ and https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.10.2. Qt WebEngine's third-party notices are provided by Qt (https://doc.qt.io/qt-6/licenses-used-in-qt.html), libraries remain dynamically bundled and replaceable. Qt WebEngine source: https://download.qt.io/official_releases/qt/6.10/6.10.2/submodules/.
- Python and other runtime dependencies: https://pypi.org/; CTranslate2 and faster-whisper (MIT), sherpa-onnx (Apache 2.0), ONNX Runtime (MIT), PyAV (BSD). Upstream sources and package metadata are retained as applicable.
