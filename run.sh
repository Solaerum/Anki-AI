#!/usr/bin/env bash
# Starts the server and the ngrok tunnel. Runs inside Debian (proot) or any Linux box.
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
. .venv/bin/activate

python server.py > server.log 2>&1 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null' EXIT

for _ in $(seq 60); do
  curl -fs "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1 && break
  if ! kill -0 $SERVER_PID 2>/dev/null; then echo "Server failed to start:"; cat server.log; exit 1; fi
  sleep 1
done
echo "Server: $(curl -s "http://127.0.0.1:${PORT}/health")"
echo
echo "Connector URL for Claude (keep it private):"
echo "  https://${NGROK_DOMAIN}/${MCP_SECRET}/mcp"
echo
./ngrok http --url="${NGROK_DOMAIN}" "${PORT}" --log=stdout --log-level=warn
