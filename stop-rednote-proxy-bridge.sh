#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="$ROOT_DIR/run-logs"
LOCAL_PORT="${1:-${LOCAL_PORT:-17890}}"
PID_FILE="$LOG_DIR/rednote-proxy-bridge-${LOCAL_PORT}.pid"
HASH_FILE="$LOG_DIR/rednote-proxy-bridge-${LOCAL_PORT}.sha256"

if [[ ! -f "$PID_FILE" ]]; then
  echo "未找到桥接代理 PID 文件"
  exit 0
fi

PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -n "$PID" ]]; then
  kill "$PID" >/dev/null 2>&1 || true
fi
rm -f "$PID_FILE" "$HASH_FILE"

echo "桥接代理已停止：http://127.0.0.1:${LOCAL_PORT}"
