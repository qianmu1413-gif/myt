#!/usr/bin/env bash
set -euo pipefail

input_dir="${1:-}"
target_volume="${2:-}"
docker_bin="${DOCKER_BIN:-docker}"
helper_image="alpine@sha256:48b0309ca019d89d40f670aa1bc06e426dc0931948452e8491e3d65087abc07d"

if [[ -z "$input_dir" || -z "$target_volume" ]]; then
  printf 'Usage: %s MODEM_INPUT_DIR NEW_USERDATA_VOLUME\n' "$0" >&2
  exit 2
fi
if [[ ! "$target_volume" =~ ^[A-Za-z0-9_.-]+$ ]]; then
  printf 'Invalid Docker volume name.\n' >&2
  exit 2
fi
if [[ ! -d "$input_dir" ]]; then
  printf 'Modem input directory does not exist.\n' >&2
  exit 1
fi
input_dir="$(cd "$input_dir" && pwd -P)"

required_files=(
  aif_modem_identity.json
  iccprofile_for_sim0.xml
  modem_nvram.json
)
for name in "${required_files[@]}"; do
  if [[ ! -f "$input_dir/$name" || -L "$input_dir/$name" ]]; then
    printf 'Required modem input is missing or unsafe: %s\n' "$name" >&2
    exit 1
  fi
done

if ! "$docker_bin" volume inspect "$target_volume" >/dev/null 2>&1; then
  printf 'Target userdata volume does not exist: %s\n' "$target_volume" >&2
  exit 1
fi

attached_users="$(
  "$docker_bin" ps -a --filter "volume=$target_volume" --format '{{.Names}}'
)"
if [[ -n "$attached_users" ]]; then
  printf 'Target userdata volume is already attached to a container: %s\n' \
    "$attached_users" >&2
  exit 1
fi

if ! "$docker_bin" image inspect "$helper_image" >/dev/null 2>&1; then
  "$docker_bin" pull --platform linux/arm64 "$helper_image" >/dev/null
fi

"$docker_bin" run --rm --platform linux/arm64 \
  --network none \
  --read-only \
  --security-opt no-new-privileges \
  --mount "type=bind,source=$input_dir,target=/input,readonly" \
  --mount "type=volume,source=$target_volume,target=/userdata" \
  "$helper_image" \
  sh -eu -c '
    parent=/userdata/vendor/aif
    target="$parent/modem"
    stage="$parent/.modem-install-$$"
    test ! -e "$target"
    test ! -L "$target"
    mkdir -p "$parent"
    chown 1001:1001 "$parent"
    chmod 0770 "$parent"
    umask 077
    mkdir "$stage"
    cleanup() { rm -rf "$stage"; }
    trap cleanup EXIT INT TERM
    for name in \
      aif_modem_identity.json \
      iccprofile_for_sim0.xml \
      modem_nvram.json
    do
      test -f "/input/$name"
      test ! -L "/input/$name"
      cp "/input/$name" "$stage/$name"
      chown 1001:1001 "$stage/$name"
      chmod 0600 "$stage/$name"
      test "$(stat -c "%u:%g:%a" "$stage/$name")" = "1001:1001:600"
    done
    chown 1001:1001 "$stage"
    chmod 0770 "$stage"
    test "$(stat -c "%u:%g:%a" "$stage")" = "1001:1001:770"
    sync
    mv "$stage" "$target"
    trap - EXIT INT TERM
    sync
  '

printf '{"schema_version":"aif.redroid-modem-input-install/v1","volume":"%s","result":"Passed","status":"Confirmed","runtime":"NotRun"}\n' \
  "$target_volume"
