#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  echo "用法: $0 <source-backup.tar.gz> <pullable-image-url> [output-backup.tar.gz]" >&2
  exit 2
fi

SRC="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
IMAGE_URL="$2"
OUT="${3:-}"

if [[ ! -f "$SRC" ]]; then
  echo "备份包不存在: $SRC" >&2
  exit 2
fi

if [[ -z "$IMAGE_URL" ]]; then
  echo "镜像地址不能为空" >&2
  exit 2
fi

if [[ -z "$OUT" ]]; then
  base="$(basename "$SRC" .tar.gz)"
  OUT="$(dirname "$SRC")/${base}-patched-image.tar.gz"
fi

OUT_DIR="$(cd "$(dirname "$OUT")" && pwd)"
OUT="$OUT_DIR/$(basename "$OUT")"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/myt-backup-image.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

tar -xzf "$SRC" -C "$WORK_DIR"
ROOT_NAME="$(find "$WORK_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1 | xargs basename)"

if [[ -z "$ROOT_NAME" ]]; then
  echo "未识别到备份包根目录" >&2
  exit 1
fi

MYT_JSON="$WORK_DIR/$ROOT_NAME/myt.json"
if [[ ! -f "$MYT_JSON" ]]; then
  echo "备份包缺少 myt.json: $MYT_JSON" >&2
  exit 1
fi

IMAGE_URL="$IMAGE_URL" python3 - "$MYT_JSON" <<'PY'
import json
import os
import sys
from pathlib import Path

path = Path(sys.argv[1])
payload = json.loads(path.read_text(encoding="utf-8"))
config = payload.setdefault("config", {})
old_image = config.get("Image")
config["Image"] = os.environ["IMAGE_URL"]
path.write_text(json.dumps(payload, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
print(f"Image: {old_image} -> {config['Image']}")
PY

mkdir -p "$OUT_DIR"
tar -czf "$OUT" -C "$WORK_DIR" "$ROOT_NAME"
shasum -a 256 "$OUT"
