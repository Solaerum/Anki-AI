#!/data/data/com.termux/files/usr/bin/bash
# Starts the coach. Leave Termux open; Ctrl+C stops it.
APP="$(cd "$(dirname "$0")/.." && pwd)"
termux-wake-lock 2>/dev/null || true   # keep Android from sleeping the server
trap 'termux-wake-unlock 2>/dev/null || true' EXIT
proot-distro login debian --bind "$APP:/root/anki-voice-coach" -- bash /root/anki-voice-coach/run.sh
