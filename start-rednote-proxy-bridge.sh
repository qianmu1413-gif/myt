#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="$ROOT_DIR/run-logs"
mkdir -p "$LOG_DIR"

LOCAL_PORT="${LOCAL_PORT:-17890}"
PID_FILE="$LOG_DIR/rednote-proxy-bridge-${LOCAL_PORT}.pid"
HASH_FILE="$LOG_DIR/rednote-proxy-bridge-${LOCAL_PORT}.sha256"
OUT_LOG="$LOG_DIR/rednote-proxy-bridge-${LOCAL_PORT}.log"
UPSTREAM_RAW="${1:-${XHS_BROWSER_UPSTREAM_PROXY:-}}"

if [[ -z "$UPSTREAM_RAW" ]]; then
  echo "请提供上游代理，支持格式：host:port:user:pass 或完整 socks5://host:port#user:pass"
  exit 1
fi

UPSTREAM_URI="$UPSTREAM_RAW"
if [[ "$UPSTREAM_RAW" != *"://"* ]]; then
  IFS=':' read -r HOST PORT USER PASS <<<"$UPSTREAM_RAW"
  if [[ -z "${HOST:-}" || -z "${PORT:-}" || -z "${USER:-}" || -z "${PASS:-}" ]]; then
    echo "上游代理格式不对，应为 host:port:user:pass"
    exit 1
  fi
  UPSTREAM_URI="socks5://${HOST}:${PORT}#${USER}:${PASS}"
fi

UPSTREAM_HASH="$(printf '%s' "$UPSTREAM_URI" | shasum -a 256 | awk '{print $1}')"

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  OLD_HASH="$(cat "$HASH_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" >/dev/null 2>&1 && lsof -nP -iTCP:"$LOCAL_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    if [[ "$OLD_HASH" == "$UPSTREAM_HASH" ]]; then
      echo "桥接代理已在运行：http://127.0.0.1:${LOCAL_PORT}"
      exit 0
    fi
    kill "$OLD_PID" >/dev/null 2>&1 || true
    sleep 0.5
  fi
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" >/dev/null 2>&1; then
    kill "$OLD_PID" >/dev/null 2>&1 || true
  fi
  rm -f "$PID_FILE" "$HASH_FILE"
fi

if lsof -nP -iTCP:"$LOCAL_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "本地桥端口已被占用：http://127.0.0.1:${LOCAL_PORT}，请先停止旧桥或换 LOCAL_PORT"
  exit 1
fi

nohup env LOCAL_PORT="$LOCAL_PORT" UPSTREAM_URI="$UPSTREAM_URI" UPSTREAM_CONNECT_CONCURRENCY="${UPSTREAM_CONNECT_CONCURRENCY:-8}" \
  python3 "$ROOT_DIR/rednote_proxy_bridge.py" >"$OUT_LOG" 2>&1 &

BRIDGE_PID=$!
echo "$BRIDGE_PID" > "$PID_FILE"
echo "$UPSTREAM_HASH" > "$HASH_FILE"

for _ in 1 2 3 4 5 6 7 8 9 10; do
  if ! kill -0 "$BRIDGE_PID" >/dev/null 2>&1; then
    echo "桥接代理启动失败，日志见：$OUT_LOG"
    rm -f "$PID_FILE" "$HASH_FILE"
    exit 1
  fi
  if lsof -nP -iTCP:"$LOCAL_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "桥接代理已启动：http://127.0.0.1:${LOCAL_PORT}"
    echo "可用于浏览器搜索的代理地址：http://127.0.0.1:${LOCAL_PORT}"
    echo "日志：$OUT_LOG"
    exit 0
  fi
  sleep 0.5
done

echo "桥接代理启动超时，日志见：$OUT_LOG"
exit 1
