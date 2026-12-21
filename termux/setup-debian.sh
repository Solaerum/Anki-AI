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

if [ ! -x ./ngrok ]; then
  case "$(uname -m)" in
    aarch64|arm64) A=arm64 ;; armv7l|armv8l) A=arm ;; x86_64) A=amd64 ;; *) A=386 ;;
  esac
  curl -fsSL "https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-${A}.tgz" | tar -xz ngrok
fi

if [ ! -f .env ]; then
  cp .env.example .env
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  sed -i "s|^MCP_SECRET=.*|MCP_SECRET=${SECRET}|" .env
fi
chmod 600 .env

cat <<MSG

Setup done. Two things left (see README, step 3):
  1. Fill in ANKIWEB_USER, ANKIWEB_PASS and NGROK_DOMAIN:   nano ~/anki-voice-coach/.env
  2. Give ngrok your token:   proot-distro login debian -- /root/anki-voice-coach/ngrok config add-authtoken YOUR_TOKEN
Then start it with:   bash ~/anki-voice-coach/termux/start.sh
MSG
