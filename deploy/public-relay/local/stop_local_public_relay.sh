#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../../.." && pwd)"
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

if [[ ! -f "$PID_FILE" ]]; then
  echo "No frpc pid file found: $PID_FILE"
  exit 0
fi

PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if [[ -z "$PID" ]]; then
  rm -f "$PID_FILE"
  echo "Empty pid file removed."
  exit 0
fi

if is_managed_frpc_pid "$PID"; then
  kill "$PID"
  for _ in {1..10}; do
    if ! kill -0 "$PID" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  if is_managed_frpc_pid "$PID"; then
    echo "Managed frpc process did not stop after SIGTERM: $PID" >&2
    exit 1
  fi
  echo "Stopped managed frpc process: $PID"
elif is_integer "$PID" && kill -0 "$PID" 2>/dev/null; then
  echo "PID file points to an unmanaged process; not stopping it: $PID"
else
  echo "frpc process is not running: $PID"
fi

rm -f "$PID_FILE"
