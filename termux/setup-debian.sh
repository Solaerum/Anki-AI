#!/usr/bin/env bash
# Runs inside Debian (proot) or on any Debian/Ubuntu server.
set -euo pipefail
cd "$(dirname "$0")/.."

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3 python3-venv curl ca-certificates

[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt


if [ ! -f .env ]; then
  cp .env.example .env
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  sed -i "s|^MCP_SECRET=.*|MCP_SECRET=${SECRET}|" .env
fi
chmod 600 .env

cat <<MSG

Setup done. One thing left:
  Fill in ANKIWEB_USER and ANKIWEB_PASS:   nano ~/anki-voice-coach/.env
Then start it with:   bash ~/anki-voice-coach/termux/start.sh
MSG
