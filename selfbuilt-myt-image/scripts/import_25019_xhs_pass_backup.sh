#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

HOST_API_URL="${HOST_API_URL:-http://192.168.2.125:8000}"
TARGET_INDEX="${TARGET_INDEX:-1}"
TARGET_CLOUD_NAME="${TARGET_CLOUD_NAME:-xhs-25019-pass-slot${TARGET_INDEX}-$(date +%H%M%S)}"
WAIT_TIMEOUT="${WAIT_TIMEOUT:-600}"
BACKUP="${BACKUP:-${ROOT_DIR}/run-logs/cloud-backups/25019-xhs-pass/importable-20260613/codex-25019v23-xhs-pass-slot2-230131-2026061323-yEknsT-cnb-importable.tar.gz}"
REMOTE_IMAGE="${REMOTE_IMAGE:-docker.cnb.cool/myt.vbb/xiaohongshu:selfbuilt-a16-xhs-pass-base-25019-20260613}"
RUN_POST_IMPORT_FIX="${RUN_POST_IMPORT_FIX:-1}"

if [[ ! -f "${BACKUP}" ]]; then
  echo "备份包不存在: ${BACKUP}" >&2
  exit 2
fi

case "${TARGET_INDEX}" in
  ''|*[!0-9]*)
    echo "TARGET_INDEX 必须是数字，当前: ${TARGET_INDEX}" >&2
    exit 2
    ;;
esac

if (( TARGET_INDEX < 1 || TARGET_INDEX > 5 )); then
  echo "当前固定只建议导入坑位 1-5，当前: ${TARGET_INDEX}" >&2
  exit 2
fi

echo "导入 25019PNF3C_16 小红书通过基线"
echo "Host: ${HOST_API_URL}"
echo "Slot: ${TARGET_INDEX}"
echo "Name: ${TARGET_CLOUD_NAME}"
echo "Backup: ${BACKUP}"
echo "Image: ${REMOTE_IMAGE}"

echo "确认宿主已注册镜像 tag"
python3 - <<'PY' "${HOST_API_URL}" "${REMOTE_IMAGE}"
import json
import sys
import time
from urllib.parse import urljoin

import requests

host_api_url = sys.argv[1].rstrip("/")
remote_image = sys.argv[2]
session = requests.Session()
session.trust_env = False


def image_exists() -> bool:
    response = session.get(f"{host_api_url}/android/image", timeout=30)
    response.raise_for_status()
    payload = response.json()
    items = ((payload.get("data") or {}).get("list") or [])
    return any(str(item.get("imageUrl") or "") == remote_image for item in items)


if not image_exists():
    response = session.post(
        f"{host_api_url}/android/pullImage",
        json={"imageUrl": remote_image},
        timeout=1800,
        stream=True,
    )
    response.raise_for_status()
    for _ in response.iter_lines(decode_unicode=True):
        pass

deadline = time.time() + 120
while time.time() < deadline:
    if image_exists():
        print(f"镜像已就绪: {remote_image}")
        break
    time.sleep(3)
else:
    raise SystemExit(f"镜像拉取完成后仍未出现在宿主镜像列表: {remote_image}")
PY

python3 "${ROOT_DIR}/import_cloud_from_backup.py" \
  --host-api-url "${HOST_API_URL}" \
  --backup-file "${BACKUP}" \
  --pull-image-url "${REMOTE_IMAGE}" \
  --target-cloud-name "${TARGET_CLOUD_NAME}" \
  --target-index "${TARGET_INDEX}" \
  --wait-timeout "${WAIT_TIMEOUT}" \
  --no-verify-xhs-snapshot

if [[ "${RUN_POST_IMPORT_FIX}" != "1" ]]; then
  echo "已跳过导入后健康修复。"
  exit 0
fi

HOST="$(python3 - <<'PY' "${HOST_API_URL}"
from urllib.parse import urlparse
import sys
print(urlparse(sys.argv[1]).hostname or "127.0.0.1")
PY
)"
ADB_PORT=$((30000 + (TARGET_INDEX - 1) * 100))
SERIAL="${HOST}:${ADB_PORT}"

echo "等待 ADB: ${SERIAL}"
adb connect "${SERIAL}" >/dev/null || true
adb -s "${SERIAL}" wait-for-device

echo "执行导入后健康修复"
adb -s "${SERIAL}" push "${ROOT_DIR}/selfbuilt-myt-image/rootfs/usr/local/bin/myt-v3-runtime-fix.sh" /data/local/tmp/myt-v3-runtime-fix.sh >/dev/null
adb -s "${SERIAL}" shell 'settings put global private_dns_mode off; settings delete global private_dns_specifier 2>/dev/null || true; chmod 0755 /data/local/tmp/myt-v3-runtime-fix.sh; setprop persist.myt.cpufreq_whole_tree 1; /system/bin/sh /data/local/tmp/myt-v3-runtime-fix.sh once'

OUT_DIR="${ROOT_DIR}/run-logs/selfbuilt-myt-image/25019-import-slot${TARGET_INDEX}-$(date +%Y%m%d_%H%M%S)"
mkdir -p "${OUT_DIR}"

echo "预检: ${SERIAL}"
python3 "${ROOT_DIR}/tools/xhs_android_env_preflight.py" \
  --serial "${SERIAL}" \
  --require-xhs \
  --json | tee "${OUT_DIR}/preflight_after_import_fix.json"

echo
echo "完成。证据目录: ${OUT_DIR}"
