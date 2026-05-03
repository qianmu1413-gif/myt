#"'!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${1:-18000}"
PID_FILE="$ROOT_DIR/run-logs/message-center-local-${PORT}.pid"

if [[ ! -f "$PID_FILE" ]]; then
  echo "未找到 PID 文件: $PID_FILE"
  exit 0
fi

PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -z "$PID" ]]; then
  rm -f "$PID_FILE"
  echo "PID 文件为空，已清理"
  exit 0
fi

if kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  echo "已停止服务: PID=$PID"
else
  echo "进程不存在，已清理 PID 文件"
fi
rm -f "$PID_FILE"
