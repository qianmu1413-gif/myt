#!/bin/bash
set -euo pipefail

PORT="${1:-${PORT:-8000}}"
HOST="${HOST:-127.0.0.1}"
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
PID_FILE="$ROOT_DIR/run-logs/website-local-${PORT}.pid"

PID=""
if [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
fi

if [[ -n "$PID" ]] && kill -0 "$PID" >/dev/null 2>&1; then
  kill "$PID" >/dev/null 2>&1 || true
fi

PID="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
if [[ -n "$PID" ]]; then
  kill "$PID" >/dev/null 2>&1 || true
fi

for _ in {1..10}; do
  if ! curl -fsS "http://$HOST:$PORT/health" >/dev/null 2>&1; then
    rm -f "$PID_FILE"
    echo "✅ 网站已停止: $HOST:$PORT"
    exit 0
  fi
  sleep 1
done

echo "⚠️ 已请求停止，但端口 $PORT 仍可能占用，请手动检查。"
exit 0
