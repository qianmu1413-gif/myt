#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
PROFILE_DIR="${XHS_BROWSER_PROFILE_DIR:-$BACKEND_DIR/tmp/xhs-browser-profile}"
TARGET_URL="${1:-https://www.rednote.com/search_result?keyword=%E6%9C%97%E4%BA%91&source=web_explore_feed&type=51}"
PROXY_URL="${XHS_BROWSER_PROXY_URL:-http://127.0.0.1:17890}"
CHROME_APP="/Applications/Google Chrome.app"

mkdir -p "$PROFILE_DIR"

if [[ ! -d "$CHROME_APP" ]]; then
  echo "未找到 Google Chrome.app"
  exit 1
fi

open -na "$CHROME_APP" --args \
  --user-data-dir="$PROFILE_DIR" \
  --no-first-run \
  --disable-background-networking \
  --disable-component-update \
  --disable-sync \
  --disable-features=OptimizationHints,OptimizationGuideModelDownloading,OptimizationGuideOnDeviceModel \
  --disable-blink-features=AutomationControlled \
  --proxy-server="$PROXY_URL" \
  "$TARGET_URL"

echo "已打开专用浏览器资料夹：$PROFILE_DIR"
echo "代理：${PROXY_URL}（代理桥只放行小红书/Rednote 域名）"
