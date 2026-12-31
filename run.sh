#!/usr/bin/env bash
# Qataf: install once, run always.
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] && set -a && . ./.env && set +a
echo "Qataf -> http://127.0.0.1:${PORT:-8000}"
python app.py
