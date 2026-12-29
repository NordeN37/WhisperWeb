#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
[ -x .venv/bin/python ] || python3.13 -m venv .venv
.venv/bin/python -m pip install -r desktop/requirements-build.txt
.venv/bin/python desktop/build.py
