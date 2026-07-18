#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="${GROWTH_CANVAS_HOST:-127.0.0.1}"
PORT="${GROWTH_CANVAS_PORT:-8899}"
PID_FILE="$ROOT_DIR/run-logs/growth-canvas-local-${PORT}.pid"

PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -n "$PID" ]] && kill -0 "$PID" >/dev/null 2>&1; then
  kill "$PID" >/dev/null 2>&1 || true
fi

PID="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
if [[ -n "$PID" ]]; then
  kill "$PID" >/dev/null 2>&1 || true
fi

for _ in {1..15}; do
  if ! curl -fsS "http://$HOST:$PORT/api/health" >/dev/null 2>&1; then
    rm -f "$PID_FILE"
    echo "✅ 创作画布已停止: $HOST:$PORT"
    exit 0
  fi
  sleep 1
done

echo "⚠️ 已请求停止，但端口 $PORT 仍可能占用。"
