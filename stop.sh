#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
launchctl remove local.whisper-web 2>/dev/null || true
if [[ -f data/server.pid ]]; then
 pid=$(cat data/server.pid)
 if [[ "$pid" =~ ^[0-9]+$ ]] && ps -p "$pid" -o command= | grep -Fq ' -m app.main' && lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | grep -Fxq "n$PWD"; then kill "$pid"; fi
 rm -f data/server.pid
fi
