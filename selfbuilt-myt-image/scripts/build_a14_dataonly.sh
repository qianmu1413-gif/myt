#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GO_BIN="${GO_BIN:-go}"

mkdir -p "${ROOT_DIR}/build"
(
  cd "${ROOT_DIR}/agent-dataonly"
  "${GO_BIN}" test ./...
  CGO_ENABLED=0 GOOS=linux GOARCH=arm64 "${GO_BIN}" build \
    -trimpath \
    -ldflags="-s -w" \
    -o "${ROOT_DIR}/build/myt-agent-dataonly" \
    .
)

(
  cd "${ROOT_DIR}/init-wrapper-dataonly"
  "${GO_BIN}" test ./...
  CGO_ENABLED=0 GOOS=linux GOARCH=arm64 "${GO_BIN}" build \
    -trimpath \
    -ldflags="-s -w" \
    -o "${ROOT_DIR}/build/myt-a14-dataonly-entrypoint" \
    .
)

chmod 0755 "${ROOT_DIR}/build/myt-agent-dataonly" "${ROOT_DIR}/build/myt-a14-dataonly-entrypoint"
file "${ROOT_DIR}/build/myt-agent-dataonly" "${ROOT_DIR}/build/myt-a14-dataonly-entrypoint"
