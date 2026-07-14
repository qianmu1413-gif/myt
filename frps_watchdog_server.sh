#!/usr/bin/env bash
set -euo pipefail

LOG_FILE="/var/log/frp/frps-watchdog.log"
mkdir -p /var/log/frp
touch "$LOG_FILE" 2>/dev/null || true

log() {
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG_FILE"
}

check_bind_7000() {
  timeout 4 bash -lc 'cat < /dev/null > /dev/tcp/127.0.0.1/7000' >/dev/null 2>&1
}

check_ssh_proxy() {
  timeout 4 bash -lc "exec 3<>/dev/tcp/127.0.0.1/6000; head -c 4 <&3 | grep -q 'SSH-'" >/dev/null 2>&1
}

check_host_api() {
  curl -fsS --connect-timeout 2 --max-time 5 http://127.0.0.1:8000/android >/dev/null 2>&1
}

need_restart=0
reasons=()

if ! systemctl is-active --quiet frps; then
  need_restart=1
  reasons+=(inactive)
fi

if ! check_bind_7000; then
  need_restart=1
  reasons+=(bind7000)
fi

ssh_ok=1
http_ok=1
check_ssh_proxy || ssh_ok=0
check_host_api || http_ok=0

if [[ "$ssh_ok" -eq 0 && "$http_ok" -eq 0 ]]; then
  need_restart=1
  reasons+=(all_user_ports_failed)
fi

if [[ "$need_restart" -eq 1 ]]; then
  log "restart frps reason=${reasons[*]} ssh_ok=${ssh_ok} http_ok=${http_ok}"
  systemctl restart frps
  sleep 5
  if systemctl is-active --quiet frps; then
    log "restart frps ok"
  else
    log "restart frps failed"
  fi
elif [[ "$ssh_ok" -eq 0 || "$http_ok" -eq 0 ]]; then
  log "warning partial failure ssh_ok=${ssh_ok} http_ok=${http_ok}"
fi
