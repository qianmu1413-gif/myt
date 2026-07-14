#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

IMAGE_URL="${IMAGE_URL:?请设置 IMAGE_URL，例如 local/myt-dobox:selfbuilt-a16-official-v3-latest 或 docker.cnb.cool/your-org/myt-dobox:selfbuilt-a16-official-v3}"
BASE_IMAGE="${BASE_IMAGE:-registry.cn-guangzhou.aliyuncs.com/mytos/dobox:Q16_16_Xiaomi_25019PNF3C_gms-xp_202606041648}"
DOCKERFILE="${DOCKERFILE:-Dockerfile.a16-official-v3-derivative}"
PLATFORM="${PLATFORM:-linux/amd64}"
PUSH="${PUSH:-1}"
MYT_IMAGE_DATE="${MYT_IMAGE_DATE:-$(date +%Y%m%d%H%M%S)}"
MYT_IMAGE_M="${MYT_IMAGE_M:-Q16}"
MYT_MASK_CPUFREQ="${MYT_MASK_CPUFREQ:-0}"

echo "=== Build selfbuilt MYT image ==="
echo "Image:     ${IMAGE_URL}"
echo "Base:      ${BASE_IMAGE}"
echo "Dockerfile:${DOCKERFILE}"
echo "Platform:  ${PLATFORM}"
echo "Push:      ${PUSH}"
echo "MYT date:  ${MYT_IMAGE_DATE}"
echo "MYT model: ${MYT_IMAGE_M}"
echo "Mask CPUF: ${MYT_MASK_CPUFREQ}"
echo

if ! command -v docker >/dev/null 2>&1; then
  echo "docker 不可用。请在有 Docker/buildx 的机器上执行。" >&2
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon 未运行，无法构建镜像。请先启动 Docker Desktop，或在魔云腾盒子/宿主上执行。" >&2
  exit 1
fi

if [[ "${PUSH}" == "1" ]]; then
  docker buildx build \
    --platform "${PLATFORM}" \
    --build-arg "BASE_IMAGE=${BASE_IMAGE}" \
    --build-arg "MYT_IMAGE_DATE=${MYT_IMAGE_DATE}" \
    --build-arg "MYT_IMAGE_M=${MYT_IMAGE_M}" \
    --build-arg "MYT_MASK_CPUFREQ=${MYT_MASK_CPUFREQ}" \
    -f "${ROOT_DIR}/${DOCKERFILE}" \
    -t "${IMAGE_URL}" \
    --push \
    "${ROOT_DIR}"
else
  docker buildx build \
    --platform "${PLATFORM}" \
    --build-arg "BASE_IMAGE=${BASE_IMAGE}" \
    --build-arg "MYT_IMAGE_DATE=${MYT_IMAGE_DATE}" \
    --build-arg "MYT_IMAGE_M=${MYT_IMAGE_M}" \
    --build-arg "MYT_MASK_CPUFREQ=${MYT_MASK_CPUFREQ}" \
    -f "${ROOT_DIR}/${DOCKERFILE}" \
    -t "${IMAGE_URL}" \
    --load \
    "${ROOT_DIR}"
fi

echo
echo "完成：${IMAGE_URL}"
