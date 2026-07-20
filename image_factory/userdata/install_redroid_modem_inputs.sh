#!/usr/bin/env bash
set -euo pipefail

input_dir="${1:-}"
target_volume="${2:-}"
launch_nonce="${3:-}"
docker_bin="${DOCKER_BIN:-docker}"
helper_image="alpine@sha256:48b0309ca019d89d40f670aa1bc06e426dc0931948452e8491e3d65087abc07d"
launch_label="com.imagefactory.launch-nonce"

if [[ -z "$input_dir" || -z "$target_volume" || -z "$launch_nonce" ]]; then
  printf 'Usage: %s MODEM_INPUT_DIR NEW_USERDATA_VOLUME LAUNCH_NONCE\n' "$0" >&2
  exit 2
fi
if [[ ! "$target_volume" =~ ^[A-Za-z0-9_.-]+$ ]]; then
  printf 'Invalid Docker volume name.\n' >&2
  exit 2
fi
if [[ ! "$launch_nonce" =~ ^[0-9a-f]{32}$ ]]; then
  printf 'LAUNCH_NONCE must be a 128-bit lowercase hexadecimal value.\n' >&2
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

helper_name="aif-modem-install-${launch_nonce}"
helper_id=""
helper_completed=0
cleanup_helper() {
  rc=$?
  trap - EXIT INT TERM
  cleanup_incomplete=0
  cleaned_by_id=0
  if (( helper_completed == 0 )) && [[ "$helper_id" =~ ^[0-9a-f]{12,64}$ ]]; then
    if "$docker_bin" container rm --force "$helper_id" >/dev/null 2>&1; then
      cleaned_by_id=1
    fi
  fi
  if (( helper_completed == 0 && cleaned_by_id == 0 )); then
    if ! resources=$("$docker_bin" container ls --all --quiet \
      --filter "label=${launch_label}=${launch_nonce}" 2>/dev/null); then
      cleanup_incomplete=1
    else
      while IFS= read -r resource; do
        [[ -n "$resource" ]] || continue
        if ! metadata=$("$docker_bin" container inspect -f \
          '{{.Id}}|{{.Name}}|{{index .Config.Labels "com.imagefactory.launch-nonce"}}' \
          "$resource" 2>/dev/null); then
          cleanup_incomplete=1
          continue
        fi
        IFS='|' read -r resource_id resource_name resource_nonce <<<"$metadata"
        if [[ "$resource_name" != "/$helper_name" || "$resource_nonce" != "$launch_nonce" ]]; then
          cleanup_incomplete=1
          continue
        fi
        "$docker_bin" container rm --force "$resource_id" >/dev/null 2>&1 || cleanup_incomplete=1
      done <<<"$resources"
    fi
  fi
  if (( cleanup_incomplete == 1 )); then
    printf 'AIF_MODEM_INSTALL_CLEANUP_INCOMPLETE\n' >&2
  fi
  exit "$rc"
}
trap cleanup_helper EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

helper_id="$("$docker_bin" create --rm --interactive --platform linux/arm64 \
  --name "$helper_name" \
  --label "${launch_label}=${launch_nonce}" \
  --network none \
  --read-only \
  --security-opt no-new-privileges \
  --mount "type=volume,source=$target_volume,target=/userdata" \
  "$helper_image" \
  sh -eu -c '
    parent=/userdata/vendor/aif
    target="$parent/modem"
    stage="$parent/.modem-install-$$"
    test ! -e "$target"
    test ! -L "$target"
    mkdir -p "$parent"
    chown 0:1001 "$parent"
    chmod 0750 "$parent"
    umask 077
    mkdir "$stage"
    cleanup() { rm -rf "$stage"; }
    trap cleanup EXIT INT TERM
    tar -xf - -C "$stage"
    for name in \
      aif_modem_identity.json \
      iccprofile_for_sim0.xml \
      modem_nvram.json
    do
      test -f "$stage/$name"
      test ! -L "$stage/$name"
      chown 0:1001 "$stage/$name"
      chmod 0440 "$stage/$name"
      test "$(stat -c "%u:%g:%a" "$stage/$name")" = "0:1001:440"
    done
    test "$(find "$stage" -mindepth 1 -maxdepth 1 -type f | wc -l)" -eq 3
    test "$(find "$stage" -mindepth 1 -maxdepth 1 ! -type f | wc -l)" -eq 0
    chown 0:1001 "$stage"
    chmod 0750 "$stage"
    test "$(stat -c "%u:%g:%a" "$stage")" = "0:1001:750"
    sync
    mv "$stage" "$target"
    trap - EXIT INT TERM
    sync
  ')"
if [[ ! "$helper_id" =~ ^[0-9a-f]{12,64}$ ]]; then
  printf 'Docker returned an invalid modem installer container ID.\n' >&2
  exit 1
fi

COPYFILE_DISABLE=1 tar -C "$input_dir" -cf - -- "${required_files[@]}" | \
  "$docker_bin" start --attach --interactive "$helper_id"
helper_completed=1
helper_id=""

printf '{"schema_version":"aif.redroid-modem-input-install/v1","volume":"%s","result":"Passed","status":"Confirmed","runtime":"NotRun"}\n' \
  "$target_volume"
