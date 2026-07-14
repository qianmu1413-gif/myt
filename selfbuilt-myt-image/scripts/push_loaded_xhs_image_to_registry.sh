#!/usr/bin/env bash
set -euo pipefail

LOCAL_IMAGE="${LOCAL_IMAGE:-local/myt-dobox:selfbuilt-a16-xhs-pass-xhsapp-latest}"
REMOTE_IMAGE="${REMOTE_IMAGE:-}"
REGISTRY_HOST="${REGISTRY_HOST:-docker.cnb.cool}"
REGISTRY_USERNAME="${REGISTRY_USERNAME:-${CNB_USERNAME:-cnb}}"
REGISTRY_TOKEN="${REGISTRY_TOKEN:-${CNB_TOKEN:-}}"

if [[ -z "${REMOTE_IMAGE}" ]]; then
  cat >&2 <<'EOF'
请设置 REMOTE_IMAGE 为要推送的远端镜像地址。

示例：
  REMOTE_IMAGE=docker.cnb.cool/你的归属/你的仓库:selfbuilt-a16-xhs-pass-xhsapp-20260612 \
  CNB_TOKEN=你的令牌 \
  selfbuilt-myt-image/scripts/push_loaded_xhs_image_to_registry.sh
EOF
  exit 2
fi

if [[ -z "${REGISTRY_TOKEN}" ]]; then
  echo "缺少 REGISTRY_TOKEN/CNB_TOKEN，无法登录 ${REGISTRY_HOST}" >&2
  exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用。请在魔云腾盒子或有 Docker 的机器上执行。" >&2
  exit 2
fi

if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon 未运行，无法读取本地镜像。请先启动 Docker Desktop，或改用 push_oci_archive_to_registry.py 推镜像 tar。" >&2
  exit 2
fi

if ! docker image inspect "${LOCAL_IMAGE}" >/dev/null 2>&1; then
  echo "本地镜像不存在: ${LOCAL_IMAGE}" >&2
  echo "可用镜像:" >&2
  docker images --format '  {{.Repository}}:{{.Tag}} {{.ID}} {{.Size}}' >&2 || true
  exit 2
fi

echo "本地镜像: ${LOCAL_IMAGE}"
docker image inspect "${LOCAL_IMAGE}" --format 'ID={{.Id}} Size={{.Size}}'

echo "打远端 tag: ${REMOTE_IMAGE}"
docker tag "${LOCAL_IMAGE}" "${REMOTE_IMAGE}"

echo "登录 registry: ${REGISTRY_HOST}"
printf '%s' "${REGISTRY_TOKEN}" | docker login -u "${REGISTRY_USERNAME}" --password-stdin "${REGISTRY_HOST}"

echo "推送镜像: ${REMOTE_IMAGE}"
docker push "${REMOTE_IMAGE}"

echo
echo "完成，远端镜像地址:"
echo "${REMOTE_IMAGE}"
