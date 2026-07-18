#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/mytxt-ui"
LOG_DIR="$ROOT_DIR/run-logs"
mkdir -p "$LOG_DIR"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
OUT_LOG="$LOG_DIR/website-local-${PORT}.out.log"
PID_FILE="$LOG_DIR/website-local-${PORT}.pid"

"$ROOT_DIR/start-growth-canvas-local.sh"

if [[ ! -f "$FRONTEND_DIR/dist/index.html" ]]; then
  echo "📦 前端 dist 不存在，先构建前端..."
  (cd "$FRONTEND_DIR" && env PATH="/usr/local/bin:$PATH" npm run build >/dev/null)
fi

if curl -fsS "http://$HOST:$PORT/health" >/dev/null 2>&1; then
  echo "✅ 网站已在运行: http://$HOST:$PORT"
  echo "📝 日志: $OUT_LOG"
  exit 0
fi

cd "$BACKEND_DIR"
nohup /usr/bin/env \
  PYTHONUNBUFFERED=1 \
  HOST="$HOST" \
  PORT="$PORT" \
  GROWTH_CANVAS_URL="${GROWTH_CANVAS_URL:-http://127.0.0.1:8899}" \
  SLOT_RUNTIME_SYNC_ENABLED=false \
  XHS_MESSAGE_AUTO_SYNC_ENABLED=true \
  XHS_MESSAGE_REALTIME_ENABLED=true \
  XHS_MESSAGE_REALTIME_INTERVAL_SECONDS=2 \
  XHS_MESSAGE_REALTIME_STARTUP_DELAY_SECONDS=2 \
  XHS_MESSAGE_REALTIME_MAX_CONCURRENCY=8 \
  XHS_MESSAGE_REALTIME_EMPTY_COOLDOWN_SECONDS=3 \
  XHS_MESSAGE_FULL_SYNC_CHECK_INTERVAL_SECONDS=30 \
  XHS_MESSAGE_FULL_SYNC_MAX_AGE_SECONDS=180 \
  XHS_MESSAGE_FULL_SYNC_COOLDOWN_SECONDS=60 \
  XHS_MESSAGE_FULL_SYNC_URGENT_COOLDOWN_SECONDS=15 \
  XHS_MESSAGE_FULL_SYNC_MAX_DEVICES_PER_RUN=6 \
  XHS_MESSAGE_WAKEUP_ON_EMPTY_ENABLED=false \
  XHS_MESSAGE_WAKEUP_ON_EMPTY_COOLDOWN_SECONDS=30 \
  XHS_MESSAGE_WAKEUP_ON_EMPTY_WAIT_SECONDS=3 \
  XHS_ACCOUNT_PROFILE_SYNC_ENABLED=true \
  XHS_ACCOUNT_PROFILE_SYNC_INTERVAL_SECONDS=30 \
  XHS_ACCOUNT_PROFILE_SYNC_MAX_CONCURRENCY=4 \
  XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_MAX_AGE_SECONDS=120 \
  XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_COOLDOWN_SECONDS=15 \
  INBOX_ONLINE_OBSERVATION_MAX_AGE_SECONDS=300 \
  INBOX_WORKBENCH_CACHE_TTL_SECONDS=1 \
  python3 -m uvicorn app.main:app --host "$HOST" --port "$PORT" >>"$OUT_LOG" 2>&1 < /dev/null &

SERVER_PID=$!
echo "$SERVER_PID" > "$PID_FILE"

STARTED=0
for _ in {1..40}; do
  if curl -fsS "http://$HOST:$PORT/health" >/dev/null 2>&1; then
    STARTED=1
    break
  fi
  sleep 1
done

if [[ "$STARTED" != "1" ]]; then
  echo "❌ 启动失败，请查看日志: $OUT_LOG"
  exit 1
fi

echo "✅ 网站已启动"
echo "🌐 地址: http://$HOST:$PORT"
echo "🩺 健康检查: http://$HOST:$PORT/health"
echo "📝 日志: $OUT_LOG"
echo "🧷 PID: ${SERVER_PID:-unknown}"
echo "🛑 停止命令: $ROOT_DIR/stop-website-local.sh $PORT"
