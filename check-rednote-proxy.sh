#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROXY_URL="${XHS_BROWSER_PROXY_URL:-}"
TARGET_URL="${1:-https://www.rednote.com/search_result?keyword=%E6%9C%97%E4%BA%91&source=web_explore_feed&type=51}"

if [[ -z "$PROXY_URL" && -f "$ROOT_DIR/backend/.env" ]]; then
  PROXY_URL="$(ROOT_DIR="$ROOT_DIR" python3 - <<'PY'
import os
from pathlib import Path
env_path = Path(os.environ["ROOT_DIR"]) / "backend" / ".env"
value = ""
for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
    if not line.startswith("XHS_BROWSER_PROXY_URL="):
        continue
    value = line.split("=", 1)[1].strip().strip('"').strip("'")
    break
print(value)
PY
)"
fi

if [[ -z "$PROXY_URL" ]]; then
  echo "未配置 XHS_BROWSER_PROXY_URL"
  exit 1
fi

TMP_FILE="$(mktemp -t rednote-proxy-check.XXXXXX.html)"
trap 'rm -f "$TMP_FILE"' EXIT

curl -sSL --max-time 25 --proxy "$PROXY_URL" "$TARGET_URL" -o "$TMP_FILE"

if rg -q "300012|IP存在风险|访问异常|访问受限|风险验证" "$TMP_FILE"; then
  echo "代理已连通，但 rednote 仍返回风险/受限页面"
  exit 2
fi

if rg -q "<!doctype html|<html" "$TMP_FILE"; then
  echo "代理可用，rednote 页面已正常返回"
  exit 0
fi

echo "代理请求已完成，但返回内容异常"
exit 3
