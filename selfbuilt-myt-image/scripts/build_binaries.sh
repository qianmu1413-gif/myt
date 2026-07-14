#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GO_BIN="${GO_BIN:-go}"

mkdir -p "${ROOT_DIR}/build"

(
  cd "${ROOT_DIR}/agent"
  CGO_ENABLED=0 GOOS=linux GOARCH=arm64 "${GO_BIN}" build \
    -trimpath \
    -ldflags="-s -w" \
    -o "${ROOT_DIR}/build/myt-agent" \
    .
)

(
  cd "${ROOT_DIR}/init-wrapper"
  CGO_ENABLED=0 GOOS=linux GOARCH=arm64 "${GO_BIN}" build \
    -trimpath \
    -ldflags="-s -w" \
    -o "${ROOT_DIR}/build/init-wrapper" \
    .
)

chmod +x "${ROOT_DIR}/build/myt-agent" "${ROOT_DIR}/build/init-wrapper"
(
  tmp_dir="$(mktemp -d)"
  trap 'rm -rf "${tmp_dir}"' EXIT
  cp "${ROOT_DIR}/build/init-wrapper" "${tmp_dir}/init"
  chmod 0755 "${tmp_dir}/init"
  tar -C "${tmp_dir}" -cf "${ROOT_DIR}/build/init-overlay.tar" init
)
file "${ROOT_DIR}/build/myt-agent" "${ROOT_DIR}/build/init-wrapper" "${ROOT_DIR}/build/init-overlay.tar"
