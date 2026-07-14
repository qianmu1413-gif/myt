#!/usr/bin/env bash
set -euo pipefail

: "${FRP_SERVER_ADDR:?Set FRP_SERVER_ADDR to the public server IP or domain}"
: "${FRP_TOKEN:?Set FRP_TOKEN to the same token used by frps}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../../.." && pwd)"

FRP_VERSION="${FRP_VERSION:-0.68.1}"
FRP_SERVER_PORT="${FRP_SERVER_PORT:-7000}"
FRP_REMOTE_PORT="${FRP_REMOTE_PORT:-18080}"
FRP_PROXY_NAME="${FRP_PROXY_NAME:-moyunteng-web}"
LOCAL_HOST="${LOCAL_HOST:-127.0.0.1}"
LOCAL_PORT="${LOCAL_PORT:-18000}"
PUBLIC_URL="${PUBLIC_URL:-}"

RUN_DIR="$ROOT_DIR/run-logs/public-relay"
BIN_DIR="$RUN_DIR/bin"
CONFIG_FILE="$RUN_DIR/frpc-web.toml"
PID_FILE="$RUN_DIR/frpc.pid"
LOG_FILE="$RUN_DIR/frpc.log"
STDOUT_LOG="$RUN_DIR/frpc.stdout.log"

mkdir -p "$BIN_DIR"

is_integer() {
  [[ "${1:-}" =~ ^[0-9]+$ ]]
}

validate_port() {
  local name="$1"
  local value="$2"

  if ! is_integer "$value" || (( 10#$value < 1 || 10#$value > 65535 )); then
    echo "$name must be a TCP port between 1 and 65535, got: $value" >&2
    exit 1
  fi
}

toml_escape() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  printf '%s' "$value"
}

pid_cmdline() {
  ps -p "$1" -o command= 2>/dev/null || true
}

is_managed_frpc_pid() {
  local pid="${1:-}"
  local cmdline

  is_integer "$pid" || return 1
  kill -0 "$pid" 2>/dev/null || return 1

  cmdline="$(pid_cmdline "$pid")"
  [[ "$cmdline" == *"$FRPC_BIN"* && "$cmdline" == *"$CONFIG_FILE"* ]]
}

stop_managed_frpc_pid() {
  local pid="${1:-}"

  if ! is_managed_frpc_pid "$pid"; then
    echo "Ignoring stale or unmanaged frpc pid file entry: ${pid:-<empty>}"
    rm -f "$PID_FILE"
    return 0
  fi

  echo "Stopping previous managed frpc process: ${pid}"
  kill "$pid" || true
  for _ in {1..10}; do
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$PID_FILE"
      return 0
    fi
    sleep 1
  done

  if is_managed_frpc_pid "$pid"; then
    echo "Previous managed frpc process did not stop after SIGTERM: ${pid}" >&2
    exit 1
  fi

  rm -f "$PID_FILE"
}

validate_port FRP_SERVER_PORT "$FRP_SERVER_PORT"
validate_port FRP_REMOTE_PORT "$FRP_REMOTE_PORT"
validate_port LOCAL_PORT "$LOCAL_PORT"

for value_name in FRP_SERVER_ADDR FRP_TOKEN FRP_PROXY_NAME LOCAL_HOST LOG_FILE; do
  value="${!value_name}"
  if [[ "$value" == *$'\n'* || "$value" == *$'\r'* ]]; then
    echo "$value_name must be a single-line value." >&2
    exit 1
  fi
done

FRP_SERVER_ADDR_TOML="$(toml_escape "$FRP_SERVER_ADDR")"
FRP_TOKEN_TOML="$(toml_escape "$FRP_TOKEN")"
FRP_PROXY_NAME_TOML="$(toml_escape "$FRP_PROXY_NAME")"
LOCAL_HOST_TOML="$(toml_escape "$LOCAL_HOST")"
LOG_FILE_TOML="$(toml_escape "$LOG_FILE")"

OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"
case "$OS:$ARCH" in
  darwin:x86_64)
    FRP_OS="darwin"
    FRP_ARCH="amd64"
    ;;
  darwin:arm64)
    FRP_OS="darwin"
    FRP_ARCH="arm64"
    ;;
  linux:x86_64|linux:amd64)
    FRP_OS="linux"
    FRP_ARCH="amd64"
    ;;
  linux:aarch64|linux:arm64)
    FRP_OS="linux"
    FRP_ARCH="arm64"
    ;;
  *)
    echo "Unsupported local system: $(uname -s) $ARCH" >&2
    exit 1
    ;;
esac

FRPC_BIN="$BIN_DIR/frpc"
if [[ ! -x "$FRPC_BIN" ]]; then
  FRP_PKG="frp_${FRP_VERSION}_${FRP_OS}_${FRP_ARCH}.tar.gz"
  FRP_URL="https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${FRP_PKG}"
  WORKDIR="$(mktemp -d)"
  trap 'rm -rf "$WORKDIR"' EXIT
  echo "Downloading frpc ${FRP_VERSION} for ${FRP_OS}/${FRP_ARCH}..."
  curl --fail --location --show-error --retry 3 --retry-delay 2 --connect-timeout 15 --max-time 180 "$FRP_URL" -o "$WORKDIR/$FRP_PKG"
  tar -xzf "$WORKDIR/$FRP_PKG" -C "$WORKDIR"
  install -m 0755 "$WORKDIR/frp_${FRP_VERSION}_${FRP_OS}_${FRP_ARCH}/frpc" "$FRPC_BIN"
fi

if ! curl -fsS "http://${LOCAL_HOST}:${LOCAL_PORT}/health" >/dev/null 2>&1; then
  echo "Starting local Moyunteng web entry on http://${LOCAL_HOST}:${LOCAL_PORT}..."
  HOST="$LOCAL_HOST" PORT="$LOCAL_PORT" "$ROOT_DIR/start-message-center-local.sh"
fi

for _ in {1..40}; do
  if curl -fsS "http://${LOCAL_HOST}:${LOCAL_PORT}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if ! curl -fsS "http://${LOCAL_HOST}:${LOCAL_PORT}/health" >/dev/null 2>&1; then
  echo "Local web entry is not healthy: http://${LOCAL_HOST}:${LOCAL_PORT}/health" >&2
  exit 1
fi

cat > "$CONFIG_FILE" <<CFG
serverAddr = "${FRP_SERVER_ADDR_TOML}"
serverPort = ${FRP_SERVER_PORT}

transport.tls.enable = true

auth.method = "token"
auth.token = "${FRP_TOKEN_TOML}"

loginFailExit = false

log.to = "${LOG_FILE_TOML}"
log.level = "info"
log.maxDays = 7

[[proxies]]
name = "${FRP_PROXY_NAME_TOML}"
type = "tcp"
localIP = "${LOCAL_HOST_TOML}"
localPort = ${LOCAL_PORT}
remotePort = ${FRP_REMOTE_PORT}
CFG
chmod 0600 "$CONFIG_FILE"

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  stop_managed_frpc_pid "$OLD_PID"
fi

echo "Starting frpc web relay..."
nohup "$FRPC_BIN" -c "$CONFIG_FILE" >> "$STDOUT_LOG" 2>&1 </dev/null &
FRPC_PID="$!"
echo "$FRPC_PID" > "$PID_FILE"

sleep 2
if ! is_managed_frpc_pid "$FRPC_PID"; then
  echo "frpc failed to start. Check $STDOUT_LOG and $LOG_FILE" >&2
  rm -f "$PID_FILE"
  exit 1
fi

echo
echo "Local public relay is running."
echo "Local web: http://${LOCAL_HOST}:${LOCAL_PORT}"
echo "Public server tunnel: ${FRP_SERVER_ADDR}:${FRP_REMOTE_PORT} -> ${LOCAL_HOST}:${LOCAL_PORT}"
echo "frpc PID: ${FRPC_PID}"
echo "Config: $CONFIG_FILE"
echo "Log: $LOG_FILE"

if [[ -n "$PUBLIC_URL" ]]; then
  echo
  echo "Checking public URL: ${PUBLIC_URL}/health"
  curl -fsS "${PUBLIC_URL%/}/health" >/dev/null
  echo "Public health check OK."
fi
