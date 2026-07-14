#!/bin/sh
set -eu

LOG_FILE="/var/log/frp/frpc-watchdog.log"
SERVER_ADDR="43.155.218.15"
SERVER_PORT="7000"

mkdir -p /var/log/frp
touch "$LOG_FILE" 2>/dev/null || true

log() {
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG_FILE"
}

is_running() {
  pidof frpc >/dev/null 2>&1
}

has_established_conn() {
  netstat -tn 2>/dev/null | grep "${SERVER_ADDR}:${SERVER_PORT}" | grep ESTABLISHED >/dev/null 2>&1
}

server_reachable() {
  busybox nc -z -w 3 "$SERVER_ADDR" "$SERVER_PORT" >/dev/null 2>&1
}

restart_frpc() {
  rc-service frpc restart >/dev/null 2>&1 || {
    killall frpc >/dev/null 2>&1 || true
    rc-service frpc start >/dev/null 2>&1 || true
  }
  sleep 5
}

need_restart=0
reason=""

if ! is_running; then
  need_restart=1
  reason="${reason} process_down"
fi

if ! has_established_conn; then
  need_restart=1
  reason="${reason} no_established_conn"
fi

if [ "$need_restart" -eq 0 ]; then
  exit 0
fi

if ! server_reachable; then
  log "skip restart reason=${reason# } server_unreachable=${SERVER_ADDR}:${SERVER_PORT}"
  exit 0
fi

log "restart frpc reason=${reason# }"
restart_frpc

if is_running && has_established_conn; then
  log "restart frpc ok"
else
  log "restart frpc failed"
fi
