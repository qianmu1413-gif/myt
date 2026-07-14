#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo env FRP_TOKEN='...' bash install_rhel.sh" >&2
  exit 1
fi

: "${FRP_TOKEN:?Set FRP_TOKEN to the same token used by the local frpc client}"

FRP_VERSION="${FRP_VERSION:-0.68.1}"
FRP_BIND_PORT="${FRP_BIND_PORT:-7000}"
FRP_WEB_REMOTE_PORT="${FRP_WEB_REMOTE_PORT:-18080}"
NGINX_SERVER_NAME="${NGINX_SERVER_NAME:-_}"
BACKUP_DIR="/root/moyunteng-public-relay-backups/$(date +%Y%m%d-%H%M%S)"

validate_port() {
  local name="$1"
  local value="$2"

  if [[ ! "$value" =~ ^[0-9]+$ ]] || (( 10#$value < 1 || 10#$value > 65535 )); then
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

validate_port FRP_BIND_PORT "$FRP_BIND_PORT"
validate_port FRP_WEB_REMOTE_PORT "$FRP_WEB_REMOTE_PORT"

if [[ "$FRP_BIND_PORT" == "$FRP_WEB_REMOTE_PORT" ]]; then
  echo "FRP_BIND_PORT and FRP_WEB_REMOTE_PORT must be different." >&2
  exit 1
fi

if [[ "$FRP_WEB_REMOTE_PORT" == "80" || "$FRP_WEB_REMOTE_PORT" == "443" ]]; then
  echo "FRP_WEB_REMOTE_PORT must not be 80 or 443; nginx owns the public website entry." >&2
  exit 1
fi

if [[ "$FRP_TOKEN" == *$'\n'* || "$FRP_TOKEN" == *$'\r'* ]]; then
  echo "FRP_TOKEN must be a single-line token." >&2
  exit 1
fi

if [[ "$NGINX_SERVER_NAME" != "_" && ! "$NGINX_SERVER_NAME" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]]; then
  echo "NGINX_SERVER_NAME must be '_' or a valid DNS name." >&2
  exit 1
fi

FRP_TOKEN_TOML="$(toml_escape "$FRP_TOKEN")"

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64)
    FRP_ARCH="amd64"
    ;;
  aarch64|arm64)
    FRP_ARCH="arm64"
    ;;
  *)
    echo "Unsupported architecture: $ARCH" >&2
    exit 1
    ;;
esac

if command -v dnf >/dev/null 2>&1; then
  PKG_INSTALL=(dnf install -y)
elif command -v yum >/dev/null 2>&1; then
  PKG_INSTALL=(yum install -y)
else
  echo "This script requires dnf or yum." >&2
  exit 1
fi

FRP_PKG="frp_${FRP_VERSION}_linux_${FRP_ARCH}.tar.gz"
FRP_URL="https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/${FRP_PKG}"
WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

"${PKG_INSTALL[@]}" ca-certificates curl tar nginx

mkdir -p /usr/local/frp /etc/frp /var/log/frp "$BACKUP_DIR"
if ! id frp >/dev/null 2>&1; then
  useradd --system --home-dir /nonexistent --shell /sbin/nologin frp
fi

cd "$WORKDIR"
curl --fail --location --show-error --retry 3 --retry-delay 2 "$FRP_URL" -o "$FRP_PKG"
tar -xzf "$FRP_PKG"
install -m 0755 "frp_${FRP_VERSION}_linux_${FRP_ARCH}/frps" /usr/local/frp/frps

for file in \
  /etc/frp/frps.toml \
  /etc/systemd/system/frps.service \
  /etc/nginx/conf.d/moyunteng-public-relay.conf
do
  if [[ -e "$file" || -L "$file" ]]; then
    cp -a "$file" "$BACKUP_DIR/"
  fi
done

umask 077
cat > /etc/frp/frps.toml <<CFG
bindPort = ${FRP_BIND_PORT}
proxyBindAddr = "127.0.0.1"
allowPorts = [{ single = ${FRP_WEB_REMOTE_PORT} }]
maxPortsPerClient = 1

auth.method = "token"
auth.token = "${FRP_TOKEN_TOML}"

log.to = "/var/log/frp/frps.log"
log.level = "info"
log.maxDays = 7
CFG
umask 022

cat > /etc/systemd/system/frps.service <<'CFG'
[Unit]
Description=FRP server for Moyunteng public relay
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=frp
Group=frp
ExecStart=/usr/local/frp/frps -c /etc/frp/frps.toml
Restart=always
RestartSec=5
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
CFG

chown -R frp:frp /usr/local/frp /etc/frp /var/log/frp
systemctl daemon-reload
systemctl enable --now frps

if [[ -f /etc/nginx/nginx.conf ]]; then
  cp -a /etc/nginx/nginx.conf "$BACKUP_DIR/nginx.conf"
fi

# RHEL/OpenCloudOS package nginx.conf often declares the built-in welcome site
# as the default server inside nginx.conf before conf.d/*.conf is loaded. Move
# the default role to this relay site so direct IP access reaches Moyunteng.
if grep -Eq 'listen[[:space:]]+(\[::\]:)?80[[:space:]]+default_server' /etc/nginx/nginx.conf; then
  sed -i -E 's/(listen[[:space:]]+(\[::\]:)?80)[[:space:]]+default_server/\1/g' /etc/nginx/nginx.conf
fi

cat > /etc/nginx/conf.d/moyunteng-public-relay.conf <<CFG
map \$http_upgrade \$connection_upgrade {
    default upgrade;
    '' close;
}

server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name ${NGINX_SERVER_NAME};

    client_max_body_size 100m;

    location / {
        proxy_pass http://127.0.0.1:${FRP_WEB_REMOTE_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Port \$server_port;
        proxy_cache_bypass \$http_upgrade;
        proxy_redirect off;
        proxy_buffering off;
        proxy_request_buffering off;

        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }
}
CFG

nginx -t
systemctl enable --now nginx
systemctl reload nginx

if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-port=80/tcp
  firewall-cmd --permanent --add-port=443/tcp
  firewall-cmd --permanent --add-port="${FRP_BIND_PORT}/tcp"
  firewall-cmd --reload
fi

echo
echo "Moyunteng public relay server is installed."
echo "frps: systemctl status frps"
echo "nginx: systemctl status nginx"
echo "FRP bind port: ${FRP_BIND_PORT}/tcp"
echo "Nginx target: http://127.0.0.1:${FRP_WEB_REMOTE_PORT}"
echo "FRP web proxy bind: 127.0.0.1:${FRP_WEB_REMOTE_PORT} only"
echo "Backups, if any: ${BACKUP_DIR}"
echo
echo "Next: start the local client with:"
echo "FRP_SERVER_ADDR='<this-server-public-ip>' FRP_TOKEN='<same-token>' ./deploy/public-relay/local/start_local_public_relay.sh"
