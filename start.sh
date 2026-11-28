#!/bin/sh
# Linux va macOS uchun
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -U -r requirements.txt
exec .venv/bin/python bot.py
