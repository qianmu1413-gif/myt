#!/usr/bin/env bash
set -euo pipefail

HOST_API_URL="${HOST_API_URL:-http://192.168.2.125:8000}"
IMAGE_URL="${IMAGE_URL:?请设置 IMAGE_URL}"
OUTPUT_DIR="${OUTPUT_DIR:-./run-logs/selfbuilt-myt-image}"

mkdir -p "$OUTPUT_DIR"

echo "导出魔云腾本地镜像：${IMAGE_URL}"
EXPORT_JSON="$(curl -sS --max-time 1800 -X POST "${HOST_API_URL%/}/android/image/export" \
  -H "Content-Type: application/json" \
  -d "{\"imageUrl\":\"${IMAGE_URL}\"}")"
echo "$EXPORT_JSON"

FILENAME="$(python3 - "$EXPORT_JSON" <<'PY'
import json, sys
payload = json.loads(sys.argv[1])
data = payload.get("data") or {}
print(data.get("filename") or payload.get("filename") or "")
PY
)"

if [[ -z "$FILENAME" ]]; then
  echo "未从导出结果中解析到 filename" >&2
  exit 1
fi

DEST="${OUTPUT_DIR%/}/${FILENAME}"
echo "下载镜像包到：${DEST}"
curl -fL "${HOST_API_URL%/}/android/image/download?filename=${FILENAME}" -o "$DEST"
echo "完成：$DEST"
