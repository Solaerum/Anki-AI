#!/data/data/com.termux/files/usr/bin/bash
# Starts the Anki server and a free Cloudflare quick tunnel (no account needed),
# then puts the connector URL on your clipboard. Ctrl+C stops everything.
set -uo pipefail
APP="$(cd "$(dirname "$0")/.." && pwd)"
PORT="$(grep -E '^PORT=' "$APP/.env" | cut -d= -f2-)"; PORT="${PORT:-8765}"
SECRET="$(grep -E '^MCP_SECRET=' "$APP/.env" | cut -d= -f2-)"
LOG="$APP/tunnel.log"

cleanup() {
  kill "${TUNNEL_PID:-}" "${SERVER_PID:-}" 2>/dev/null
  termux-wake-unlock 2>/dev/null || true
}
trap cleanup EXIT INT TERM
termux-wake-lock 2>/dev/null || true   # keep Android from sleeping the server

# 1. Anki server, inside Debian
proot-distro login debian --bind "$APP:/root/anki-voice-coach" -- bash /root/anki-voice-coach/run.sh &
SERVER_PID=$!
echo "Starting server (first run downloads your collection)..."
for _ in $(seq 120); do
  curl -fs "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1 && break
  kill -0 "$SERVER_PID" 2>/dev/null || { echo "Server failed:"; tail -20 "$APP/server.log"; exit 1; }
  sleep 1
done
echo "Server: $(curl -s "http://127.0.0.1:${PORT}/health")"

# 2. Quick tunnel; its random URL appears in the log
: > "$LOG"
cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:${PORT}" > "$LOG" 2>&1 &
TUNNEL_PID=$!
URL=""
for _ in $(seq 60); do
  URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" | head -1)"
  [ -n "$URL" ] && break
  kill -0 "$TUNNEL_PID" 2>/dev/null || break
  sleep 1
done
[ -n "$URL" ] || { echo "Tunnel failed:"; tail -20 "$LOG"; exit 1; }

# 3. Hand the connector URL over
CONNECTOR="${URL}/${SECRET}/mcp"
echo
echo "Connector URL (copied to clipboard; keep it private):"
echo "  $CONNECTOR"
echo "Paste it in Claude: Settings > Connectors > Anki Voice Coach (edit) or Add custom connector."
if command -v termux-clipboard-set >/dev/null; then
  printf '%s' "$CONNECTOR" | termux-clipboard-set
  termux-notification --id anki-coach --title "Anki Voice Coach running" \
    --content "Connector URL copied. Paste it into Claude's connector settings." 2>/dev/null || true
else
  echo "(Install the Termux:API app + 'pkg install termux-api' for auto-copy.)"
fi
echo
echo "Running. Ctrl+C to stop."
wait "$TUNNEL_PID"
