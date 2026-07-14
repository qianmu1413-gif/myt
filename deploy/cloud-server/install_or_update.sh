#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/apps/moyunteng}"
PUBLIC_BACKEND_PORT="${PUBLIC_BACKEND_PORT:-18000}"
PUBLIC_HOST="${PUBLIC_HOST:-43.155.218.15}"
CADDYFILE="${CADDYFILE:-/opt/apps/xhs-caddy/Caddyfile}"
ENABLE_CADDY_ENTRY="${ENABLE_CADDY_ENTRY:-0}"
BACKUP_DIR="/root/moyunteng-cloud-backups/$(date +%Y%m%d-%H%M%S)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root." >&2
  exit 1
fi

if [[ ! -f "$APP_DIR/docker-compose.cloud.yml" ]]; then
  echo "Missing $APP_DIR/docker-compose.cloud.yml" >&2
  exit 1
fi

if [[ ! -f "$APP_DIR/.env.cloud" ]]; then
  echo "Missing $APP_DIR/.env.cloud" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

cd "$APP_DIR"

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose --env-file .env.cloud -f docker-compose.cloud.yml)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose --env-file .env.cloud -f docker-compose.cloud.yml)
else
  echo "Docker Compose is required." >&2
  exit 1
fi

"${COMPOSE[@]}" up -d --build

if docker volume inspect moyunteng-cloud_run_logs >/dev/null 2>&1; then
  docker run --rm -v moyunteng-cloud_run_logs:/run-logs alpine:3.20 \
    sh -lc 'mkdir -p /run-logs && chown -R 1000:1000 /run-logs'
  "${COMPOSE[@]}" up -d --force-recreate backend celery_worker celery_beat
fi

for _ in {1..60}; do
  if curl -fsS "http://127.0.0.1:${PUBLIC_BACKEND_PORT}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

curl -fsS "http://127.0.0.1:${PUBLIC_BACKEND_PORT}/health" >/dev/null

if [[ "$ENABLE_CADDY_ENTRY" == "1" && -f "$CADDYFILE" ]]; then
  cp -a "$CADDYFILE" "$BACKUP_DIR/Caddyfile"
  python3 - "$CADDYFILE" "$PUBLIC_HOST" "$PUBLIC_BACKEND_PORT" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
public_host = sys.argv[2]
port = sys.argv[3]
text = path.read_text()
block = f"""
# Moyunteng control system. Use a dedicated host; keep the old site on 80/443.
http://{public_host} {{
    encode zstd gzip
    reverse_proxy 127.0.0.1:{port}
}}
"""
needle = f"http://{public_host} {{"
if needle not in text:
    text = text.rstrip() + "\n" + block
    path.write_text(text)
PY
  if docker ps --format '{{.Names}}' | grep -qx 'xhs-caddy'; then
    docker exec xhs-caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
    docker restart xhs-caddy >/dev/null
  fi
elif [[ "$ENABLE_CADDY_ENTRY" == "1" ]]; then
  echo "Caddy entry requested but $CADDYFILE was not found; skipped."
else
  echo "Skipped Caddy entry update. Old site 80/443 remains unchanged."
fi

echo "Moyunteng cloud stack is running on http://127.0.0.1:${PUBLIC_BACKEND_PORT}"
echo "Use a dedicated public entry if needed, for example http://${PUBLIC_HOST}:${PUBLIC_BACKEND_PORT}"
echo "Keep the old site on 80/443. Set ENABLE_CADDY_ENTRY=1 only for a dedicated host/subdomain."
echo "Backup dir: ${BACKUP_DIR}"
