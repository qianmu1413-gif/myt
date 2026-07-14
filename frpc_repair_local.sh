#!/bin/sh
set -eu

FRP_SERVER_ADDR="43.155.218.15"
FRP_SERVER_PORT="7000"
FRP_TOKEN="${FRP_TOKEN:?请通过环境变量 FRP_TOKEN 提供}"

if [ -x /usr/local/frp/frpc ]; then
  FRPC_BIN="/usr/local/frp/frpc"
elif [ -x /usr/local/bin/frpc ]; then
  mkdir -p /usr/local/frp
  cp -f /usr/local/bin/frpc /usr/local/frp/frpc
  chmod 755 /usr/local/frp/frpc
  FRPC_BIN="/usr/local/frp/frpc"
else
  echo "未找到 frpc 可执行文件，请先安装 frpc" >&2
  exit 1
fi

mkdir -p /usr/local/frp /var/log/frp

cat > /usr/local/frp/frpc.toml <<CFG
serverAddr = "$FRP_SERVER_ADDR"
serverPort = $FRP_SERVER_PORT

transport.tls.enable = true

auth.method = "token"
auth.token = "$FRP_TOKEN"

loginFailExit = false

log.to = "/var/log/frp/frpc.log"
log.level = "info"
log.maxDays = 7

[[proxies]]
name = "myt-ssh-6000"
type = "tcp"
localIP = "127.0.0.1"
localPort = 22
remotePort = 6000

[[proxies]]
name = "myt-host-8000"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8000
remotePort = 8000

[[proxies]]
name = "myt-host-8003"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8003
remotePort = 8003

[[proxies]]
name = "myt-host-81"
type = "tcp"
localIP = "127.0.0.1"
localPort = 81
remotePort = 81

[[proxies]]
name = "myt-host-83"
type = "tcp"
localIP = "127.0.0.1"
localPort = 83
remotePort = 83

[[proxies]]
name = "myt-host-84"
type = "tcp"
localIP = "127.0.0.1"
localPort = 84
remotePort = 84

[[proxies]]
name = "myt-host-7678"
type = "udp"
localIP = "127.0.0.1"
localPort = 7678
remotePort = 7678
CFG

for slot in 300 301 302 303 304 305 306; do
cat >> /usr/local/frp/frpc.toml <<CFG

[[proxies]]
name = "myt-device-${slot}01"
type = "tcp"
localIP = "127.0.0.1"
localPort = ${slot}01
remotePort = ${slot}01

[[proxies]]
name = "myt-device-${slot}03"
type = "tcp"
localIP = "127.0.0.1"
localPort = ${slot}03
remotePort = ${slot}03

[[proxies]]
name = "myt-device-${slot}07"
type = "tcp"
localIP = "127.0.0.1"
localPort = ${slot}07
remotePort = ${slot}07

[[proxies]]
name = "myt-device-${slot}08"
type = "udp"
localIP = "127.0.0.1"
localPort = ${slot}08
remotePort = ${slot}08
CFG
done

cat > /usr/local/frp/frpc-supervise.sh <<'CFG'
#!/bin/sh
set -eu
while true; do
  /usr/local/frp/frpc -c /usr/local/frp/frpc.toml
  sleep 5
done
CFG
chmod 755 /usr/local/frp/frpc-supervise.sh

cat > /etc/init.d/frpc <<'CFG'
#!/sbin/openrc-run
name="frpc"
command="/usr/local/frp/frpc-supervise.sh"
pidfile="/run/${RC_SVCNAME}.pid"
command_background="yes"

depend() {
  need net
}

start_pre() {
  checkpath --directory --mode 0755 /var/log/frp
  checkpath --directory --mode 0755 /usr/local/frp
}
CFG
chmod 755 /etc/init.d/frpc

cat > /usr/local/frp/frpc-watchdog.sh <<'CFG'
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
CFG
chmod 755 /usr/local/frp/frpc-watchdog.sh

if ! grep -Fq '/usr/local/frp/frpc-watchdog.sh' /etc/crontabs/root 2>/dev/null; then
  printf '*/2 * * * * /usr/local/frp/frpc-watchdog.sh\n' >> /etc/crontabs/root
fi
rc-update add crond default >/dev/null 2>&1 || true
rc-service crond start >/dev/null 2>&1 || true

: > /var/log/frp/frpc.log || true
killall frpc >/dev/null 2>&1 || true
rc-update add frpc default >/dev/null 2>&1 || true
rc-service frpc restart >/dev/null 2>&1 || rc-service frpc start >/dev/null 2>&1 || true
sleep 3

echo "frpc repaired"
echo "binary=$FRPC_BIN"
rc-service frpc status || true
echo "--- recent log ---"
tail -n 40 /var/log/frp/frpc.log || true
