#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../../.." && pwd)"

LOCAL_HOST="${LOCAL_HOST:-127.0.0.1}"
LOCAL_PORT="${LOCAL_PORT:-18000}"
PUBLIC_URL="${PUBLIC_URL:-}"
RUN_DIR="$ROOT_DIR/run-logs/public-relay"
BIN_DIR="$RUN_DIR/bin"
CONFIG_FILE="$RUN_DIR/frpc-web.toml"
PID_FILE="$RUN_DIR/frpc.pid"
FRPC_BIN="$BIN_DIR/frpc"

is_integer() {
  [[ "${1:-}" =~ ^[0-9]+$ ]]
}

is_managed_frpc_pid() {
  local pid="${1:-}"
  local cmdline

  is_integer "$pid" || return 1
  kill -0 "$pid" 2>/dev/null || return 1

  cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ "$cmdline" == *"$FRPC_BIN"* && "$cmdline" == *"$CONFIG_FILE"* ]]
}

echo "Checking local web health..."
curl -fsS "http://${LOCAL_HOST}:${LOCAL_PORT}/health" >/dev/null
echo "OK: http://${LOCAL_HOST}:${LOCAL_PORT}/health"

if [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if is_managed_frpc_pid "$PID"; then
    echo "OK: managed frpc process is running: $PID"
  elif is_integer "$PID" && kill -0 "$PID" 2>/dev/null; then
    echo "WARN: pid file points to an unmanaged process: $PID"
  else
    echo "WARN: frpc pid file exists, but process is not running."
  fi
else
  echo "WARN: frpc pid file not found: $PID_FILE"
fi

if [[ -n "$PUBLIC_URL" ]]; then
  echo "Checking public health..."
  curl -fsS "${PUBLIC_URL%/}/health" >/dev/null
  echo "OK: ${PUBLIC_URL%/}/health"
fi
