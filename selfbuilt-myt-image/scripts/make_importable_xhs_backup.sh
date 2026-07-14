#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

IMAGE_TAR="${IMAGE_TAR:-${ROOT_DIR}/run-logs/selfbuilt-myt-image/xhsapp-20260612/selfbuilt-a16-xhs-pass-xhsapp-latest.tar}"
SOURCE_BACKUP="${SOURCE_BACKUP:-${ROOT_DIR}/run-logs/selfbuilt-myt-image/xhsapp-20260612/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs.tar.gz}"
LOCAL_IMAGE="${LOCAL_IMAGE:-local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest}"
REMOTE_IMAGE="${REMOTE_IMAGE:-}"
OUTPUT_BACKUP="${OUTPUT_BACKUP:-${ROOT_DIR}/run-logs/selfbuilt-myt-image/xhsapp-20260613/codex-selfbuilt-a16-xhsapp-slot1-template-with-xhs-importable.tar.gz}"
PUSH_IMAGE="${PUSH_IMAGE:-1}"
PUSH_MODE="${PUSH_MODE:-docker}"

if [[ -z "${REMOTE_IMAGE}" ]]; then
  cat >&2 <<'EOF'
请设置 REMOTE_IMAGE 为目标宿主可拉取的真实镜像地址。

示例：
  REMOTE_IMAGE=docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612 \
  selfbuilt-myt-image/scripts/make_importable_xhs_backup.sh

如果镜像已经提前推送好了，可以加 PUSH_IMAGE=0 只生成可导入备份包。
如果 Docker daemon 不可用但已有镜像 tar，可以加 PUSH_MODE=archive 直接推 tar。
EOF
  exit 2
fi

if [[ ! -f "${SOURCE_BACKUP}" ]]; then
  echo "整机备份包不存在: ${SOURCE_BACKUP}" >&2
  exit 2
fi

if [[ "${PUSH_IMAGE}" == "1" ]]; then
  if [[ ! -f "${IMAGE_TAR}" ]]; then
    echo "镜像包不存在: ${IMAGE_TAR}" >&2
    exit 2
  fi

  if [[ "${PUSH_MODE}" == "archive" ]]; then
    echo "用镜像 tar 直接推送，无需 Docker daemon: ${IMAGE_TAR}"
    python3 "${ROOT_DIR}/selfbuilt-myt-image/scripts/push_oci_archive_to_registry.py" \
      --archive "${IMAGE_TAR}" \
      --image "${REMOTE_IMAGE}"
  else
    if ! command -v docker >/dev/null 2>&1; then
      echo "docker 不可用，无法推送镜像。请在有 Docker 的机器上执行，或设置 PUSH_MODE=archive / PUSH_IMAGE=0。" >&2
      exit 2
    fi
    if ! docker info >/dev/null 2>&1; then
      echo "Docker daemon 未运行，无法推送镜像。请先启动 Docker Desktop，或设置 PUSH_MODE=archive 直接推镜像 tar。" >&2
      exit 2
    fi

    echo "加载镜像包: ${IMAGE_TAR}"
    docker load -i "${IMAGE_TAR}"

    echo "打远端 tag: ${LOCAL_IMAGE} -> ${REMOTE_IMAGE}"
    docker tag "${LOCAL_IMAGE}" "${REMOTE_IMAGE}"

    echo "推送镜像: ${REMOTE_IMAGE}"
    docker push "${REMOTE_IMAGE}"
  fi
else
  echo "跳过镜像推送，仅 patch 备份包: ${REMOTE_IMAGE}"
fi

mkdir -p "$(dirname "${OUTPUT_BACKUP}")"
"${ROOT_DIR}/selfbuilt-myt-image/scripts/patch_backup_image.sh" \
  "${SOURCE_BACKUP}" \
  "${REMOTE_IMAGE}" \
  "${OUTPUT_BACKUP}"

echo
echo "可导入备份包: ${OUTPUT_BACKUP}"
echo "使用前确认目标宿主可以拉取: ${REMOTE_IMAGE}"
