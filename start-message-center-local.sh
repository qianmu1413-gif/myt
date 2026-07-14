#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/mytxt-ui"
LOG_DIR="$ROOT_DIR/run-logs"
mkdir -p "$LOG_DIR"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-18000}"
PID_FILE="$LOG_DIR/message-center-local-${PORT}.pid"
OUT_LOG="$LOG_DIR/message-center-local-${PORT}.out.log"
ERR_LOG="$LOG_DIR/message-center-local-${PORT}.err.log"

if [[ -f "$PID_FILE" ]]; then
  EXISTING_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$EXISTING_PID" ]] && kill -0 "$EXISTING_PID" 2>/dev/null; then
    echo "✅ 私信聚合服务已在运行: PID=$EXISTING_PID"
    echo "🌐 访问地址: http://$HOST:$PORT/messages"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

if [[ -x "$BACKEND_DIR/.venv-312/bin/python" ]]; then
  PYTHON_BIN="$BACKEND_DIR/.venv-312/bin/python"
elif [[ -x "$BACKEND_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$BACKEND_DIR/.venv/bin/python"
elif [[ -x "$BACKEND_DIR/.venv/Scripts/python" ]]; then
  PYTHON_BIN="$BACKEND_DIR/.venv/Scripts/python"
elif [[ -x "$BACKEND_DIR/.venv/Scripts/python.exe" ]]; then
  PYTHON_BIN="$BACKEND_DIR/.venv/Scripts/python.exe"
else
  PYTHON_BIN="python3"
fi

echo "=========================================="
echo "启动小红书私信聚合工作台（本地可直接使用版）"
echo "=========================================="
echo "项目目录: $ROOT_DIR"
echo "Python: $PYTHON_BIN"
echo "地址: http://$HOST:$PORT/messages"
echo ""

echo "📦 构建前端..."
(cd "$FRONTEND_DIR" && env PATH="/usr/local/bin:$PATH" npm run build >/dev/null)

echo "🚀 启动后端（将自动托管前端 dist）..."
(
  cd "$BACKEND_DIR"
  nohup env \
    PYTHONUNBUFFERED=1 \
    XHS_MESSAGE_AUTO_SYNC_ENABLED=true \
    XHS_MESSAGE_REALTIME_ENABLED=true \
    XHS_MESSAGE_REALTIME_INTERVAL_SECONDS=2 \
    XHS_MESSAGE_REALTIME_STARTUP_DELAY_SECONDS=2 \
    XHS_MESSAGE_REALTIME_MAX_CONCURRENCY=8 \
    XHS_MESSAGE_REALTIME_EMPTY_COOLDOWN_SECONDS=3 \
    XHS_MESSAGE_FULL_SYNC_CHECK_INTERVAL_SECONDS=120 \
    XHS_MESSAGE_FULL_SYNC_MAX_AGE_SECONDS=900 \
    XHS_MESSAGE_FULL_SYNC_COOLDOWN_SECONDS=300 \
    XHS_MESSAGE_FULL_SYNC_MAX_DEVICES_PER_RUN=1 \
    XHS_MESSAGE_WAKEUP_ON_EMPTY_COOLDOWN_SECONDS=30 \
    XHS_MESSAGE_WAKEUP_ON_EMPTY_WAIT_SECONDS=3 \
    XHS_ACCOUNT_PROFILE_SYNC_ENABLED=true \
    XHS_ACCOUNT_PROFILE_SYNC_INTERVAL_SECONDS=30 \
    XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_MAX_AGE_SECONDS=120 \
    XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_COOLDOWN_SECONDS=15 \
    INBOX_ONLINE_OBSERVATION_MAX_AGE_SECONDS=300 \
    INBOX_WORKBENCH_CACHE_TTL_SECONDS=1 \
    "$PYTHON_BIN" -m uvicorn app.main:app --host "$HOST" --port "$PORT" >"$OUT_LOG" 2>"$ERR_LOG" </dev/null &
  echo $! > "$PID_FILE"
)

STARTED=0
for _ in {1..40}; do
  if curl -fsS "http://$HOST:$PORT/health" >/dev/null 2>&1; then
    STARTED=1
    break
  fi
  sleep 1
done

if [[ "$STARTED" != "1" ]]; then
  echo "❌ 启动失败，请查看日志:"
  echo "  stdout: $OUT_LOG"
  echo "  stderr: $ERR_LOG"
  exit 1
fi

echo ""
echo "✅ 启动成功"
echo "🌐 工作台: http://$HOST:$PORT/messages"
echo "📚 API 文档: http://$HOST:$PORT/docs"
echo "🩺 健康检查: http://$HOST:$PORT/health"
echo "📝 日志: $OUT_LOG / $ERR_LOG"
echo "🛑 停止命令: $ROOT_DIR/stop-message-center-local.sh $PORT"
