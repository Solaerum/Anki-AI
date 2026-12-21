#!/usr/bin/env bash
# Runs the server in the foreground (inside Debian/proot, or on any Linux host).
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
exec .venv/bin/python server.py > server.log 2>&1
