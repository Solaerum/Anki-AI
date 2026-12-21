#!/data/data/com.termux/files/usr/bin/bash
# One-time setup inside Termux. No root needed; nothing outside Termux is touched.
# Usage: bash ~/anki-voice-coach/termux/install.sh
set -euo pipefail
APP="$(cd "$(dirname "$0")/.." && pwd)"

pkg update -y
# cloudflared: the tunnel. termux-api: clipboard + notification (also install the Termux:API app)
pkg install -y proot-distro cloudflared termux-api
# Debian provides the standard Linux C library that Anki's prebuilt engine needs.
proot-distro install debian || true   # harmless "already installed" error on re-runs

proot-distro login debian --bind "$APP:/root/anki-voice-coach" -- \
  bash /root/anki-voice-coach/termux/setup-debian.sh
