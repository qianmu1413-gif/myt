#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
CANVAS_DIR="${GROWTH_CANVAS_DIR:-/Users/qian/Downloads/画布/fusion-workspace}"
HOST="${GROWTH_CANVAS_HOST:-127.0.0.1}"
PORT="${GROWTH_CANVAS_PORT:-8899}"
URL="http://$HOST:$PORT"
LOG_DIR="$ROOT_DIR/run-logs"
OUT_LOG="$LOG_DIR/growth-canvas-local-${PORT}.out.log"
PID_FILE="$LOG_DIR/growth-canvas-local-${PORT}.pid"

mkdir -p "$LOG_DIR"

if curl -fsS "$URL/api/health" >/dev/null 2>&1; then
  echo "✅ 创作画布已在运行: $URL"
  exit 0
fi

if [[ ! -x "$CANVAS_DIR/start-local.sh" ]]; then
  echo "❌ 未找到创作画布源码: $CANVAS_DIR"
  echo "   可通过 GROWTH_CANVAS_DIR 指定目录。"
  exit 1
fi

nohup /usr/bin/env \
  FUSION_HOST="$HOST" \
  FUSION_PORT="$PORT" \
  "$CANVAS_DIR/start-local.sh" >>"$OUT_LOG" 2>&1 < /dev/null &

SERVER_PID=$!
echo "$SERVER_PID" > "$PID_FILE"

for _ in {1..75}; do
  if curl -fsS "$URL/api/health" >/dev/null 2>&1; then
    echo "✅ 创作画布已启动: $URL"
    echo "📝 日志: $OUT_LOG"
    exit 0
  fi
  sleep 1
done

echo "❌ 创作画布启动失败，请查看日志: $OUT_LOG"
exit 1
