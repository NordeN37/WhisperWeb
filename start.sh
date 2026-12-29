#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p data
chmod 700 data
if curl -fsS --max-time 1 http://127.0.0.1:8199/api/ping >/dev/null 2>&1; then echo 'Whisper Web: http://127.0.0.1:8199'; exit 0; fi
launchctl remove local.whisper-web 2>/dev/null || true
launchctl submit -l local.whisper-web -o "$PWD/data/server.log" -e "$PWD/data/server.log" -- /bin/bash -c 'cd "$1" && export WHISPER_HOST=127.0.0.1 WHISPER_PORT=8199 WHISPER_RETENTION_HOURS=0 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" && exec .venv/bin/python -m app.main' whisper-web "$PWD"
for i in {1..20}; do if curl -fsS --max-time 1 http://127.0.0.1:8199/api/ping >/dev/null 2>&1; then echo 'Whisper Web: http://127.0.0.1:8199'; exit 0; fi; sleep 1; done
tail -30 data/server.log; exit 1
