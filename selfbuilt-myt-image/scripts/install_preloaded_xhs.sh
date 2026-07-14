#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APK_PATH="${APK_PATH:-${ROOT_DIR}/preload-apks/Xiaohongshu-9.33.4-9334801.apk}"
SERIAL="${1:-${SERIAL:-}}"
EXPECTED_VERSION_NAME="${EXPECTED_VERSION_NAME:-9.33.4}"
EXPECTED_VERSION_CODE="${EXPECTED_VERSION_CODE:-9334801}"

if [[ -z "${SERIAL}" ]]; then
  echo "用法：$0 <adb-serial，例如 192.168.2.156:30000>" >&2
  exit 2
fi

if [[ ! -f "${APK_PATH}" ]]; then
  echo "找不到 APK：${APK_PATH}" >&2
  exit 2
fi

adb_cmd=(adb)
if [[ -n "${ADB_SERVER_PORT:-}" ]]; then
  adb_cmd=(adb)
fi

"${adb_cmd[@]}" connect "${SERIAL}" >/dev/null
"${adb_cmd[@]}" -s "${SERIAL}" wait-for-device

echo "安装小红书：${APK_PATH}"
"${adb_cmd[@]}" -s "${SERIAL}" install -r "${APK_PATH}" >/dev/null

package_path="$("${adb_cmd[@]}" -s "${SERIAL}" shell 'pm path com.xingin.xhs' | tr -d '\r')"
version_info="$("${adb_cmd[@]}" -s "${SERIAL}" shell 'dumpsys package com.xingin.xhs | grep -E "versionName|versionCode" | head -8' | tr -d '\r')"

echo "${package_path}"
echo "${version_info}"

if ! grep -q "versionName=${EXPECTED_VERSION_NAME}" <<<"${version_info}"; then
  echo "版本名不符合预期：${EXPECTED_VERSION_NAME}" >&2
  exit 1
fi

if ! grep -q "versionCode=${EXPECTED_VERSION_CODE}" <<<"${version_info}"; then
  echo "版本号不符合预期：${EXPECTED_VERSION_CODE}" >&2
  exit 1
fi

"${adb_cmd[@]}" -s "${SERIAL}" shell 'monkey -p com.xingin.xhs 1 >/dev/null 2>&1' || true
echo "完成：com.xingin.xhs ${EXPECTED_VERSION_NAME}/${EXPECTED_VERSION_CODE}"
