#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO


OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
OCI_LAYER = "application/vnd.oci.image.layer.v1.tar"

DEFAULT_VENDOR_OFFSET = 3_180_331_008
DEFAULT_VENDOR_SIZE = 191_324_160
DEBUGFS = "/opt/homebrew/opt/e2fsprogs/sbin/debugfs"
E2FSCK = "/opt/homebrew/opt/e2fsprogs/sbin/e2fsck"

Q14_VENDOR_INIT_RC = """# MYT_Q14_VENDOR_RUNTIME_INIT

on early-init
    mkdir /dev/myt-v3-runtime 0755 root root
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.runtime_fix_supervise_passes 21600
    setprop persist.myt.runtime_fix_supervise_interval 4
    setprop persist.myt.xhs_push_port_guard 1
    setprop persist.myt.xhs_component_baseline 1
    setprop persist.myt.xhs_media_access_baseline 1
    setprop persist.myt.xhs_context_access_baseline 1
    setprop persist.myt.xhs_media_residue_cleanup 1

on post-fs-data
    mkdir /dev/myt-v3-runtime 0755 root root
    copy /vendor/bin/myt-v3-runtime-fix.sh /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    copy /vendor/bin/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh
    chmod 0755 /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    chmod 0755 /dev/myt-v3-runtime/myt-phone-baseline.sh
    chown root root /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    chown root root /dev/myt-v3-runtime/myt-phone-baseline.sh
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.q14_runtime_bootstrap staged

on property:sys.boot_completed=1
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.xhs_push_port_guard 1
    setprop persist.myt.xhs_component_baseline 1
    setprop persist.myt.xhs_media_access_baseline 1
    setprop persist.myt.xhs_context_access_baseline 1
    setprop persist.myt.xhs_media_residue_cleanup 1
"""

Q14_RUNTIME_BOOTSTRAP_SH = """#!/system/bin/sh

MODE="${1:-once}"
STAGE_DIR="/dev/myt-v3-runtime"
STATE_DIR="$STAGE_DIR"
RUNTIME_FIX="/vendor/bin/myt-v3-runtime-fix.sh"
PHONE_BASELINE="/vendor/bin/myt-phone-baseline.sh"
STAGED_RUNTIME_FIX="$STAGE_DIR/myt-v3-runtime-fix.sh"
STAGED_PHONE_BASELINE="$STAGE_DIR/myt-phone-baseline.sh"
LOG_FILE="$STAGE_DIR/q14-runtime-bootstrap-${MODE}.log"

mkdir -p "$STAGE_DIR" 2>/dev/null || true
echo "$(date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) bootstrap start mode=$MODE" >> "$LOG_FILE" 2>/dev/null || true

copy_if_present() {
  src="$1"
  dst="$2"
  if [ -r "$src" ]; then
    cp "$src" "$dst" 2>/dev/null || true
    chmod 0755 "$dst" 2>/dev/null || true
    chown root:root "$dst" 2>/dev/null || true
  fi
}

wait_for_boot_completed() {
  i=0
  while [ "$i" -lt 90 ]; do
    if [ "$(getprop sys.boot_completed 2>/dev/null)" = "1" ]; then
      return 0
    fi
    sleep 2
    i=$((i + 1))
  done
  return 1
}

wait_for_framework_ready() {
  i=0
  while [ "$i" -lt 90 ]; do
    if /system/bin/service check settings 2>/dev/null | /system/bin/grep -q found \
      && /system/bin/service check activity 2>/dev/null | /system/bin/grep -q found \
      && /system/bin/service check package 2>/dev/null | /system/bin/grep -q found \
      && /system/bin/service check appops 2>/dev/null | /system/bin/grep -q found \
      && /system/bin/service check phone 2>/dev/null | /system/bin/grep -q found \
      && /system/bin/settings get global private_dns_mode >/dev/null 2>&1 \
      && /system/bin/cmd package list packages --user 0 >/dev/null 2>&1; then
      /system/bin/sleep 15
      return 0
    fi
    /system/bin/sleep 2
    i=$((i + 1))
  done
  return 1
}

read_process_env_var() {
  wanted="$1"
  for pid in $(/system/bin/pidof system_server zygote64 zygote app_process64 app_process adbd 2>/dev/null) $(/system/bin/ls -d /proc/[0-9]* 2>/dev/null | /system/bin/sed 's#/proc/##'); do
    [ -r "/proc/$pid/environ" ] || continue
    value="$(/system/bin/tr '\\0' '\\n' < "/proc/$pid/environ" 2>/dev/null | /system/bin/sed -n "s/^${wanted}=//p" | /system/bin/head -n 1)"
    if [ -n "$value" ]; then
      printf '%s\\n' "$value"
      return 0
    fi
  done
  return 1
}

prepare_android_command_env() {
  export ANDROID_ROOT=/system
  export ANDROID_DATA=/data
  export ANDROID_STORAGE=/storage
  export ANDROID_RUNTIME_ROOT=/apex/com.android.runtime
  export ANDROID_ART_ROOT=/apex/com.android.art
  export ANDROID_I18N_ROOT=/apex/com.android.i18n
  export ANDROID_TZDATA_ROOT=/apex/com.android.tzdata
  export PATH=/apex/com.android.runtime/bin:/apex/com.android.art/bin:/system/bin:/system/xbin:/vendor/bin:/odm/bin:/product/bin:/system_ext/bin

  BOOTCLASSPATH_VALUE="$(read_process_env_var BOOTCLASSPATH)"
  DEX2OATBOOTCLASSPATH_VALUE="$(read_process_env_var DEX2OATBOOTCLASSPATH)"
  SYSTEMSERVERCLASSPATH_VALUE="$(read_process_env_var SYSTEMSERVERCLASSPATH)"

  if [ -z "$BOOTCLASSPATH_VALUE" ]; then
    BOOTCLASSPATH_VALUE="$(/system/bin/getprop ro.bootclasspath 2>/dev/null)"
  fi
  if [ -z "$DEX2OATBOOTCLASSPATH_VALUE" ]; then
    DEX2OATBOOTCLASSPATH_VALUE="$(/system/bin/getprop ro.dex2oatbootclasspath 2>/dev/null)"
  fi
  if [ -z "$SYSTEMSERVERCLASSPATH_VALUE" ]; then
    SYSTEMSERVERCLASSPATH_VALUE="$(/system/bin/getprop ro.systemserverclasspath 2>/dev/null)"
  fi

  export BOOTCLASSPATH="$BOOTCLASSPATH_VALUE"
  export DEX2OATBOOTCLASSPATH="$DEX2OATBOOTCLASSPATH_VALUE"
  export SYSTEMSERVERCLASSPATH="$SYSTEMSERVERCLASSPATH_VALUE"

  echo "classpath_lengths boot=${#BOOTCLASSPATH} dex=${#DEX2OATBOOTCLASSPATH} systemserver=${#SYSTEMSERVERCLASSPATH}" >> "$LOG_FILE" 2>/dev/null || true
}

copy_if_present "$RUNTIME_FIX" "$STAGED_RUNTIME_FIX"
copy_if_present "$PHONE_BASELINE" "$STAGED_PHONE_BASELINE"

setprop persist.myt.cpufreq_whole_tree 0 2>/dev/null || true
setprop persist.myt.cpufreq_profile 0 2>/dev/null || true
setprop persist.myt.phone_baseline 1 2>/dev/null || true
setprop persist.myt.mobile_data_baseline 1 2>/dev/null || true
setprop persist.myt.device_name_baseline 1 2>/dev/null || true
setprop persist.myt.ntp_direct_route 1 2>/dev/null || true
setprop persist.myt.runtime_identity_watch 1 2>/dev/null || true
setprop persist.myt.runtime_fix_supervise_passes 21600 2>/dev/null || true
setprop persist.myt.runtime_fix_supervise_interval 4 2>/dev/null || true
setprop persist.myt.q14_runtime_bootstrap "$MODE" 2>/dev/null || true

if [ "$MODE" = "sdsh-supervise" ]; then
  LOCK_DIR="$STAGE_DIR/q14-runtime-sdsh-supervise.lock"
  if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "sdsh-supervise already running" >> "$LOG_FILE" 2>/dev/null || true
    exit 0
  fi
  wait_for_boot_completed || echo "sdsh-supervise boot_completed wait timed out" >> "$LOG_FILE" 2>/dev/null || true
  i=0
  while [ "$i" -lt 120 ]; do
    if [ -x /system/bin/sdsh ] && [ -x /data/local/myt-v3-runtime-runner.sh ]; then
      break
    fi
    /system/bin/sleep 1
    i=$((i + 1))
  done
  if [ ! -x /system/bin/sdsh ]; then
    echo "missing sdsh: /system/bin/sdsh" >> "$LOG_FILE" 2>/dev/null || true
    exit 0
  fi
  if [ ! -x /data/local/myt-v3-runtime-runner.sh ]; then
    echo "missing data-local runner: /data/local/myt-v3-runtime-runner.sh" >> "$LOG_FILE" 2>/dev/null || true
    exit 0
  fi
  before_size=0
  if [ -e /data/local/tmp/myt-v3-runtime-fix-runner.log ]; then
    before_size="$(/system/bin/wc -c /data/local/tmp/myt-v3-runtime-fix-runner.log 2>/dev/null | /system/bin/awk '{print $1}')"
  fi
  attempt=1
  while [ "$attempt" -le 12 ]; do
    echo "dispatching data-local runner via sdsh attempt=$attempt" >> "$LOG_FILE" 2>/dev/null || true
    /system/bin/sdsh -c "/system/bin/sh /data/local/myt-v3-runtime-runner.sh >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1 &" >> "$LOG_FILE" 2>&1
    /system/bin/sleep 8
    after_size=0
    if [ -e /data/local/tmp/myt-v3-runtime-fix-runner.log ]; then
      after_size="$(/system/bin/wc -c /data/local/tmp/myt-v3-runtime-fix-runner.log 2>/dev/null | /system/bin/awk '{print $1}')"
    fi
    if [ "${after_size:-0}" -gt "${before_size:-0}" ] || [ -d /data/local/tmp/myt-v3-runtime-fix-runner.lock ]; then
      echo "data-local runner confirmed attempt=$attempt" >> "$LOG_FILE" 2>/dev/null || true
      exit 0
    fi
    attempt=$((attempt + 1))
  done
  echo "data-local runner dispatch attempts exhausted" >> "$LOG_FILE" 2>/dev/null || true
  exit 0
fi

wait_for_boot_completed || echo "boot_completed wait timed out" >> "$LOG_FILE" 2>/dev/null || true
prepare_android_command_env
wait_for_framework_ready || echo "framework readiness wait timed out" >> "$LOG_FILE" 2>/dev/null || true
prepare_android_command_env

export MYT_DISABLE_CPUFREQ_WHOLE_TREE=1
export MYT_NTP_DIRECT_SERVERS="203.107.6.88 120.25.115.20"
export MYT_RUNTIME_FIX_SUPERVISE_PASSES=21600
export MYT_RUNTIME_FIX_SUPERVISE_INTERVAL_SECONDS=4
export MYT_AGENT_STATE_DIR="$STATE_DIR"
export MYT_PHONE_BASELINE_SCRIPT="$STAGED_PHONE_BASELINE"
export MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="$STAGED_PHONE_BASELINE $PHONE_BASELINE /system/bin/myt-phone-baseline.sh /data/local/tmp/myt-phone-baseline.sh"

if [ ! -r "$STAGED_RUNTIME_FIX" ]; then
  echo "missing staged runtime fix: $STAGED_RUNTIME_FIX" >> "$LOG_FILE" 2>/dev/null || true
  exit 0
fi

case "$MODE" in
  supervise)
    LOCK_DIR="$STAGE_DIR/q14-runtime-supervise.lock"
    if ! mkdir "$LOCK_DIR" 2>/dev/null; then
      echo "supervise already running" >> "$LOG_FILE" 2>/dev/null || true
      exit 0
    fi
    exec /system/bin/sh "$STAGED_RUNTIME_FIX" supervise >> "$LOG_FILE" 2>&1
    ;;
  *)
    LOCK_DIR="$STAGE_DIR/q14-runtime-once.lock"
    if ! mkdir "$LOCK_DIR" 2>/dev/null; then
      echo "once already running" >> "$LOG_FILE" 2>/dev/null || true
      exit 0
    fi
    /system/bin/sh "$STAGED_RUNTIME_FIX" once >> "$LOG_FILE" 2>&1 || true
    setprop persist.myt.q14_runtime_once_done 1 2>/dev/null || true
    ;;
esac
"""

Q14_RUNLOAD_RC_HOOK = """

# MYT_Q14_RUNTIME_BOOTSTRAP_HOOK
on init
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.runtime_fix_supervise_passes 21600
    setprop persist.myt.runtime_fix_supervise_interval 4

on post-fs-data
    mkdir /dev/myt-v3-runtime 0755 root root
    copy /vendor/bin/myt-v3-runtime-fix.sh /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    copy /vendor/bin/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh
    chmod 0755 /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    chmod 0755 /dev/myt-v3-runtime/myt-phone-baseline.sh
    chown root root /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    chown root root /dev/myt-v3-runtime/myt-phone-baseline.sh
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.q14_runtime_bootstrap staged

on property:sys.boot_completed=1
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
"""

Q14_RUNLOAD_RC_AUTORUN_HOOK = """

# MYT_Q14_RUNTIME_BOOTSTRAP_HOOK
# MYT_Q14_RUNTIME_BOOTSTRAP_AUTORUN_HOOK
on init
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.runtime_fix_supervise_passes 21600
    setprop persist.myt.runtime_fix_supervise_interval 4

on post-fs-data
    mkdir /dev/myt-v3-runtime 0755 root root
    copy /vendor/bin/myt-v3-runtime-fix.sh /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    copy /vendor/bin/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh
    chmod 0755 /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    chmod 0755 /dev/myt-v3-runtime/myt-phone-baseline.sh
    chown root root /dev/myt-v3-runtime/myt-v3-runtime-fix.sh
    chown root root /dev/myt-v3-runtime/myt-phone-baseline.sh
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.q14_runtime_bootstrap staged

on property:init.svc.adbd=running
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.mobile_data_baseline 1
    exec_background - root root -- /system/bin/sh /vendor/bin/myt-q14-runtime-bootstrap.sh sdsh-supervise

on property:sys.boot_completed=1
    setprop persist.myt.cpufreq_whole_tree 0
    setprop persist.myt.cpufreq_profile 0
    setprop persist.myt.phone_baseline 1
    setprop persist.myt.mobile_data_baseline 1
    setprop persist.myt.device_name_baseline 1
    setprop persist.myt.ntp_direct_route 1
    setprop persist.myt.runtime_identity_watch 1
    setprop persist.myt.xhs_push_port_guard 1
    setprop persist.myt.xhs_component_baseline 1
    setprop persist.myt.xhs_media_access_baseline 1
    setprop persist.myt.xhs_context_access_baseline 1
    setprop persist.myt.xhs_media_residue_cleanup 1
    exec_background - root root -- /system/bin/sh /vendor/bin/myt-q14-runtime-bootstrap.sh sdsh-supervise
"""

Q14_POST_FS_DATA_HOOK = """

# MYT_Q14_RUNTIME_BOOTSTRAP_POSTFS
(
  LOG=/dev/myt-v3-runtime/q14-postfs-autostart.log
  /system/bin/mkdir -p /dev/myt-v3-runtime 2>/dev/null || true
  /system/bin/cp /vendor/bin/myt-v3-runtime-fix.sh /dev/myt-v3-runtime/myt-v3-runtime-fix.sh 2>/dev/null || true
  /system/bin/cp /vendor/bin/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh 2>/dev/null || true
  /system/bin/chmod 0755 /dev/myt-v3-runtime/myt-v3-runtime-fix.sh /dev/myt-v3-runtime/myt-phone-baseline.sh 2>/dev/null || true
  /system/bin/chown root:root /dev/myt-v3-runtime/myt-v3-runtime-fix.sh /dev/myt-v3-runtime/myt-phone-baseline.sh 2>/dev/null || true
  /system/bin/setprop persist.myt.cpufreq_whole_tree 0 2>/dev/null || true
  /system/bin/setprop persist.myt.cpufreq_profile 0 2>/dev/null || true
  /system/bin/setprop persist.myt.phone_baseline 1 2>/dev/null || true
  /system/bin/setprop persist.myt.mobile_data_baseline 1 2>/dev/null || true
  /system/bin/setprop persist.myt.device_name_baseline 1 2>/dev/null || true
  /system/bin/setprop persist.myt.ntp_direct_route 1 2>/dev/null || true
  /system/bin/setprop persist.myt.runtime_identity_watch 1 2>/dev/null || true
  /system/bin/setprop persist.myt.q14_runtime_bootstrap staged 2>/dev/null || true
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) postfs autostart watcher invoked" >> "$LOG" 2>/dev/null || true
  i=0
  while [ "$i" -lt 180 ]; do
    if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] \
      && [ -x /system/bin/sdsh ] \
      && [ -x /vendor/bin/myt-q14-runtime-bootstrap.sh ] \
      && [ -x /data/local/myt-v3-runtime-runner.sh ]; then
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) postfs autostart launching sdsh-supervise" >> "$LOG" 2>/dev/null || true
      exec /system/bin/sh /vendor/bin/myt-q14-runtime-bootstrap.sh sdsh-supervise >> "$LOG" 2>&1
    fi
    /system/bin/sleep 2
    i=$((i + 1))
  done
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) postfs autostart timed out" >> "$LOG" 2>/dev/null || true
) &
"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(archive: tarfile.TarFile, name: str) -> Any:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing archive member {name}")
    return json.load(handle)


def read_bytes(archive: tarfile.TarFile, name: str) -> bytes:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing archive member {name}")
    return handle.read()


def add_bytes(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = 0o644
    info.uid = 0
    info.gid = 0
    info.mtime = 0
    archive.addfile(info, io.BytesIO(data))


def normalized_member_name(name: str) -> str:
    return name.lstrip("./")


def copy_exact(src: BinaryIO, dst: BinaryIO, size: int) -> None:
    remaining = size
    while remaining > 0:
        chunk = src.read(min(1024 * 1024, remaining))
        if not chunk:
            raise RuntimeError(f"unexpected EOF while copying {size} bytes")
        dst.write(chunk)
        remaining -= len(chunk)


def select_effective_super_layer(layers: list[dict[str, Any]], super_layer_indexes: list[int]) -> int:
    if not super_layer_indexes:
        raise RuntimeError("super.img not found in image layers")
    last_index = max(super_layer_indexes)
    if last_index < 0 or last_index >= len(layers):
        raise RuntimeError(f"invalid super.img layer index: {last_index}")
    return last_index


def validate_super_layer_stack(
    super_layers: list[dict[str, Any]],
    *,
    max_existing_super_layers: int,
    allow_stacked_super_layers: bool,
) -> None:
    if max_existing_super_layers < 1:
        raise RuntimeError("--max-existing-super-layers must be >= 1")
    if allow_stacked_super_layers or len(super_layers) <= max_existing_super_layers:
        return
    layer_summary = ", ".join(
        f"index={item['index']} digest={item['digest']} size={item['size']}"
        for item in super_layers
    )
    raise RuntimeError(
        "input image already contains "
        f"{len(super_layers)} super.img layers; patching it again would append another "
        "multi-GB super replacement layer and produce an oversized archive. "
        "Rebuild from the original Q14 base archive or compact/flatten the image first. "
        "For local diagnostics only, pass --allow-stacked-super-layers. "
        f"Existing super layers: {layer_summary}"
    )


def inspect_super_layers(input_path: Path) -> list[dict[str, Any]]:
    with tarfile.open(input_path) as outer:
        index = read_json(outer, "index.json")
        manifest_digest = str(index["manifests"][0]["digest"]).split(":", 1)[1]
        manifest = read_json(outer, f"blobs/sha256/{manifest_digest}")
        layers = manifest.get("layers") or []
        super_layers: list[dict[str, Any]] = []
        for layer_index, layer in enumerate(layers):
            digest = str(layer["digest"]).split(":", 1)[1]
            layer_handle = outer.extractfile(f"blobs/sha256/{digest}")
            if layer_handle is None:
                continue
            with tarfile.open(fileobj=layer_handle, mode="r|") as layer_tar:
                for member in layer_tar:
                    if not member.isfile():
                        continue
                    if normalized_member_name(member.name) != "super.img":
                        continue
                    super_layers.append(
                        {
                            "index": layer_index,
                            "size": member.size,
                            "digest": f"sha256:{digest}",
                        }
                    )
                    break
        return super_layers


def strip_myt_q14_runtime_bootstrap_hook(text: str) -> str:
    marker = "# MYT_Q14_RUNTIME_BOOTSTRAP_HOOK"
    start = text.find(marker)
    if start < 0:
        return text
    next_marker = text.find("\n# ", start + len(marker))
    if next_marker < 0:
        return text[:start].rstrip() + "\n"
    return text[:start].rstrip() + "\n\n" + text[next_marker + 1 :].lstrip()


def merge_runload_hook(runload_text: str, runload_hook: str, *, replace_existing: bool) -> str:
    if "MYT_Q14_RUNTIME_BOOTSTRAP_HOOK" in runload_text:
        if not replace_existing:
            return runload_text
        runload_text = strip_myt_q14_runtime_bootstrap_hook(runload_text)
    return runload_text.rstrip() + runload_hook + "\n"


def extract_super_img(input_path: Path, super_path: Path) -> tuple[int, str]:
    with tarfile.open(input_path) as outer:
        index = read_json(outer, "index.json")
        manifest_digest = str(index["manifests"][0]["digest"]).split(":", 1)[1]
        manifest = read_json(outer, f"blobs/sha256/{manifest_digest}")
        layers = manifest.get("layers") or []
        super_layers: list[tuple[int, int, str]] = []
        for index, layer in enumerate(layers):
            digest = str(layer["digest"]).split(":", 1)[1]
            layer_handle = outer.extractfile(f"blobs/sha256/{digest}")
            if layer_handle is None:
                continue
            with tarfile.open(fileobj=layer_handle, mode="r|") as layer_tar:
                for member in layer_tar:
                    if not member.isfile():
                        continue
                    if normalized_member_name(member.name) != "super.img":
                        continue
                    super_layers.append((index, member.size, digest))
                    break
        selected_index = select_effective_super_layer(layers, [item[0] for item in super_layers])
        selected = next(item for item in super_layers if item[0] == selected_index)
        _selected_index, selected_size, selected_digest = selected
        layer_handle = outer.extractfile(f"blobs/sha256/{selected_digest}")
        if layer_handle is None:
            raise RuntimeError(f"effective super.img layer could not be opened: {selected_digest}")
        with tarfile.open(fileobj=layer_handle, mode="r|") as layer_tar:
            for member in layer_tar:
                if not member.isfile() or normalized_member_name(member.name) != "super.img":
                    continue
                source = layer_tar.extractfile(member)
                if source is None:
                    raise RuntimeError("super.img member could not be opened")
                super_path.parent.mkdir(parents=True, exist_ok=True)
                with super_path.open("wb") as dst:
                    shutil.copyfileobj(source, dst, length=1024 * 1024)
                return selected_size, selected_digest
        raise RuntimeError(f"effective super.img not found in selected layer: {selected_digest}")


def extract_vendor_img(super_path: Path, vendor_path: Path, *, offset: int, size: int) -> None:
    with super_path.open("rb") as src, vendor_path.open("wb") as dst:
        src.seek(offset)
        copy_exact(src, dst, size)


def write_vendor_back(super_path: Path, vendor_path: Path, *, offset: int, size: int) -> None:
    actual = vendor_path.stat().st_size
    if actual != size:
        raise RuntimeError(f"patched vendor size changed: {actual} != {size}")
    with super_path.open("r+b") as dst, vendor_path.open("rb") as src:
        dst.seek(offset)
        copy_exact(src, dst, size)


def run_debugfs(vendor_path: Path, commands: list[str]) -> str:
    proc = subprocess.run(
        [DEBUGFS, "-w", "-f", "-", str(vendor_path)],
        input="\n".join(commands) + "\n",
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"debugfs failed\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc.stdout + proc.stderr


def debugfs_read(vendor_path: Path, request: str) -> str:
    proc = subprocess.run(
        [DEBUGFS, "-R", request, str(vendor_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"debugfs request failed: {request}\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout + proc.stderr


def debugfs_cat(vendor_path: Path, path: str) -> str:
    proc = subprocess.run(
        [DEBUGFS, "-R", f"cat {path}", str(vendor_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout


def patch_vendor(
    project_root: Path,
    vendor_path: Path,
    work_dir: Path,
    *,
    auto_run_bootstrap: bool = False,
) -> dict[str, Any]:
    runtime_fix = project_root / "rootfs/usr/local/bin/myt-v3-runtime-fix.sh"
    phone_baseline = project_root / "rootfs/system/bin/myt-phone-baseline.sh"
    if not runtime_fix.is_file():
        raise RuntimeError(f"missing runtime fix script: {runtime_fix}")
    if not phone_baseline.is_file():
        raise RuntimeError(f"missing phone baseline script: {phone_baseline}")

    init_rc = work_dir / "myt-q14-vendor-runtime.rc"
    init_rc.write_text(Q14_VENDOR_INIT_RC, encoding="utf-8")
    bootstrap = work_dir / "myt-q14-runtime-bootstrap.sh"
    bootstrap.write_text(Q14_RUNTIME_BOOTSTRAP_SH, encoding="utf-8")

    runload_rc = work_dir / "init.runload.rc"
    runload_text = debugfs_cat(vendor_path, "/etc/init/init.runload.rc")
    runload_hook = Q14_RUNLOAD_RC_AUTORUN_HOOK if auto_run_bootstrap else Q14_RUNLOAD_RC_HOOK
    runload_text = merge_runload_hook(
        runload_text,
        runload_hook,
        replace_existing=auto_run_bootstrap,
    )
    runload_rc.write_text(runload_text, encoding="utf-8")

    post_fs = work_dir / "post-fs-data.dobox.sh"
    post_fs_text = debugfs_cat(vendor_path, "/bin/post-fs-data.dobox.sh")
    if "MYT_Q14_RUNTIME_BOOTSTRAP_POSTFS" not in post_fs_text:
        post_fs_text = post_fs_text.rstrip() + Q14_POST_FS_DATA_HOOK + "\n"
    post_fs.write_text(post_fs_text, encoding="utf-8")

    commands = [
        "rm /bin/myt-v3-runtime-fix.sh",
        "rm /bin/myt-phone-baseline.sh",
        "rm /bin/myt-q14-runtime-bootstrap.sh",
        "rm /etc/init/myt-q14-vendor-runtime.rc",
        "rm /etc/init/init.runload.rc",
        "rm /bin/post-fs-data.dobox.sh",
        f"write {runtime_fix} /bin/myt-v3-runtime-fix.sh",
        "sif /bin/myt-v3-runtime-fix.sh mode 0100755",
        "sif /bin/myt-v3-runtime-fix.sh uid 0",
        "sif /bin/myt-v3-runtime-fix.sh gid 2000",
        "ea_set /bin/myt-v3-runtime-fix.sh security.selinux u:object_r:vendor_file:s0",
        f"write {phone_baseline} /bin/myt-phone-baseline.sh",
        "sif /bin/myt-phone-baseline.sh mode 0100755",
        "sif /bin/myt-phone-baseline.sh uid 0",
        "sif /bin/myt-phone-baseline.sh gid 2000",
        "ea_set /bin/myt-phone-baseline.sh security.selinux u:object_r:vendor_file:s0",
        f"write {bootstrap} /bin/myt-q14-runtime-bootstrap.sh",
        "sif /bin/myt-q14-runtime-bootstrap.sh mode 0100755",
        "sif /bin/myt-q14-runtime-bootstrap.sh uid 0",
        "sif /bin/myt-q14-runtime-bootstrap.sh gid 2000",
        "ea_set /bin/myt-q14-runtime-bootstrap.sh security.selinux u:object_r:vendor_file:s0",
        f"write {init_rc} /etc/init/myt-q14-vendor-runtime.rc",
        "sif /etc/init/myt-q14-vendor-runtime.rc mode 0100644",
        "sif /etc/init/myt-q14-vendor-runtime.rc uid 0",
        "sif /etc/init/myt-q14-vendor-runtime.rc gid 0",
        "ea_set /etc/init/myt-q14-vendor-runtime.rc security.selinux u:object_r:vendor_configs_file:s0",
        f"write {runload_rc} /etc/init/init.runload.rc",
        "sif /etc/init/init.runload.rc mode 0100644",
        "sif /etc/init/init.runload.rc uid 0",
        "sif /etc/init/init.runload.rc gid 0",
        "ea_set /etc/init/init.runload.rc security.selinux u:object_r:vendor_configs_file:s0",
        f"write {post_fs} /bin/post-fs-data.dobox.sh",
        "sif /bin/post-fs-data.dobox.sh mode 0100755",
        "sif /bin/post-fs-data.dobox.sh uid 0",
        "sif /bin/post-fs-data.dobox.sh gid 2000",
        "ea_set /bin/post-fs-data.dobox.sh security.selinux u:object_r:vendor_file:s0",
    ]
    debugfs_log = run_debugfs(vendor_path, commands)

    fsck = subprocess.run(
        [E2FSCK, "-fy", str(vendor_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if fsck.returncode not in {0, 1}:
        raise RuntimeError(f"e2fsck failed rc={fsck.returncode}\n{fsck.stdout}\n{fsck.stderr}")

    verification = {
        "runtime_stat": debugfs_read(vendor_path, "stat /bin/myt-v3-runtime-fix.sh"),
        "phone_stat": debugfs_read(vendor_path, "stat /bin/myt-phone-baseline.sh"),
        "bootstrap_stat": debugfs_read(vendor_path, "stat /bin/myt-q14-runtime-bootstrap.sh"),
        "init_stat": debugfs_read(vendor_path, "stat /etc/init/myt-q14-vendor-runtime.rc"),
        "runload_head": debugfs_read(vendor_path, "cat /etc/init/init.runload.rc")[:4000],
        "post_fs_head": debugfs_read(vendor_path, "cat /bin/post-fs-data.dobox.sh")[:4000],
        "init_head": debugfs_read(vendor_path, "cat /etc/init/myt-q14-vendor-runtime.rc")[:4000],
    }
    if "MYT_Q14_VENDOR_RUNTIME_INIT" not in verification["init_head"]:
        raise RuntimeError("patched vendor init marker not found")
    if "MYT_Q14_RUNTIME_BOOTSTRAP_HOOK" not in verification["runload_head"]:
        raise RuntimeError("patched runload init hook marker not found")
    if "MYT_Q14_RUNTIME_BOOTSTRAP_POSTFS" not in verification["post_fs_head"]:
        raise RuntimeError("patched post-fs hook marker not found")

    return {
        "debugfs_log": debugfs_log[-4000:],
        "e2fsck_returncode": fsck.returncode,
        "e2fsck_output": (fsck.stdout + fsck.stderr)[-4000:],
        "verification": verification,
        "files": {
            "vendor_runtime_fix": "/vendor/bin/myt-v3-runtime-fix.sh",
            "vendor_phone_baseline": "/vendor/bin/myt-phone-baseline.sh",
            "vendor_runtime_bootstrap": "/vendor/bin/myt-q14-runtime-bootstrap.sh",
            "vendor_init_rc": "/vendor/etc/init/myt-q14-vendor-runtime.rc",
            "vendor_runload_rc": "/vendor/etc/init/init.runload.rc",
            "vendor_post_fs_data": "/vendor/bin/post-fs-data.dobox.sh",
        },
        "auto_run_bootstrap": auto_run_bootstrap,
    }


def create_super_layer(super_path: Path, layer_path: Path) -> None:
    with tarfile.open(layer_path, "w", format=tarfile.PAX_FORMAT) as archive:
        info = tarfile.TarInfo(name="super.img")
        info.size = super_path.stat().st_size
        info.mode = 0o644
        info.uid = 0
        info.gid = 0
        info.uname = "root"
        info.gname = "root"
        info.mtime = 0
        with super_path.open("rb") as handle:
            archive.addfile(info, handle)


def clone_archive(input_path: Path, output_path: Path) -> None:
    if output_path.exists():
        raise RuntimeError(f"output already exists: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["/bin/cp", "-c", str(input_path), str(output_path)], check=True)


class SingleFileTarStream:
    def __init__(self, source_path: Path, tar_name: str) -> None:
        self.source_path = source_path
        self.source = source_path.open("rb")
        self.source_size = source_path.stat().st_size
        info = tarfile.TarInfo(name=tar_name)
        info.size = self.source_size
        info.mode = 0o644
        info.uid = 0
        info.gid = 0
        info.uname = "root"
        info.gname = "root"
        info.mtime = 0
        self.header = info.tobuf(format=tarfile.USTAR_FORMAT)
        self.header_offset = 0
        self.file_remaining = self.source_size
        self.pad_remaining = (512 - (self.source_size % 512)) % 512
        self.end_remaining = 1024

    @property
    def total_size(self) -> int:
        return len(self.header) + self.source_size + self.pad_remaining + self.end_remaining

    def close(self) -> None:
        self.source.close()

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunks = []
            while True:
                chunk = self.read(1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)

        out = bytearray()
        while len(out) < size:
            want = size - len(out)
            if self.header_offset < len(self.header):
                end = min(len(self.header), self.header_offset + want)
                out.extend(self.header[self.header_offset:end])
                self.header_offset = end
                continue
            if self.file_remaining > 0:
                chunk = self.source.read(min(want, self.file_remaining, 1024 * 1024))
                if not chunk:
                    raise RuntimeError(f"unexpected EOF while streaming {self.source_path}")
                out.extend(chunk)
                self.file_remaining -= len(chunk)
                continue
            if self.pad_remaining > 0:
                count = min(want, self.pad_remaining)
                out.extend(b"\0" * count)
                self.pad_remaining -= count
                continue
            if self.end_remaining > 0:
                count = min(want, self.end_remaining)
                out.extend(b"\0" * count)
                self.end_remaining -= count
                continue
            break
        return bytes(out)


def hash_single_file_tar(source_path: Path, tar_name: str) -> tuple[str, int]:
    stream = SingleFileTarStream(source_path, tar_name)
    try:
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
        return digest.hexdigest(), total
    finally:
        stream.close()


def append_overlay_members(
    output_path: Path,
    *,
    config_digest: str,
    config_bytes: bytes,
    manifest_digest: str,
    manifest_bytes: bytes,
    layer_digest: str,
    layer_source_path: Path,
    layer_size: int,
    index_bytes: bytes,
    manifest_json_bytes: bytes,
    repositories_bytes: bytes,
) -> None:
    with tarfile.open(output_path, "a") as dst:
        add_bytes(dst, f"blobs/sha256/{config_digest}", config_bytes)
        add_bytes(dst, f"blobs/sha256/{manifest_digest}", manifest_bytes)
        info = tarfile.TarInfo(name=f"blobs/sha256/{layer_digest}")
        info.size = layer_size
        info.mode = 0o644
        info.uid = 0
        info.gid = 0
        info.mtime = 0
        stream = SingleFileTarStream(layer_source_path, "super.img")
        try:
            dst.addfile(info, stream)
        finally:
            stream.close()
        add_bytes(dst, "index.json", index_bytes)
        add_bytes(dst, "manifest.json", manifest_json_bytes)
        add_bytes(dst, "repositories", repositories_bytes)


def append_super_layer(input_path: Path, output_path: Path, super_path: Path, tag: str) -> dict[str, Any]:
    layer_digest, layer_size = hash_single_file_tar(super_path, "super.img")
    layer_desc = {
        "mediaType": OCI_LAYER,
        "digest": f"sha256:{layer_digest}",
        "size": layer_size,
    }

    with tarfile.open(input_path) as src:
        index = read_json(src, "index.json")
        manifest_desc = index["manifests"][0]
        old_manifest_digest = str(manifest_desc["digest"]).split(":", 1)[1]
        old_manifest_name = f"blobs/sha256/{old_manifest_digest}"
        manifest = read_json(src, old_manifest_name)
        old_config_digest = str(manifest["config"]["digest"]).split(":", 1)[1]
        old_config_name = f"blobs/sha256/{old_config_digest}"
        config = read_json(src, old_config_name)

        new_config = copy.deepcopy(config)
        image_config = new_config.setdefault("config", {})
        labels = image_config.setdefault("Labels", {})
        labels["myt.v3.normal_base_vendor_patch"] = "included"
        labels["myt.v3.normal_base_vendor_patch.mode"] = "super-img-replacement-layer"
        labels["myt.v3.dynamic_partitions_patched"] = "true"
        labels["myt.v3.cpufreq_whole_tree_default"] = "disabled"
        labels["myt.v3.ntp_direct_route"] = "included"
        labels["myt.v3.new_device_self_heal"] = "deprecated-name-not-used"
        env_updates = {
            "MYT_DISABLE_CPUFREQ_WHOLE_TREE": "1",
            "MYT_NTP_DIRECT_SERVERS": "203.107.6.88 120.25.115.20",
            "MYT_RUNTIME_FIX_SUPERVISE_PASSES": "21600",
            "MYT_RUNTIME_FIX_SUPERVISE_INTERVAL_SECONDS": "4",
        }
        env = [item for item in image_config.get("Env") or [] if item.split("=", 1)[0] not in env_updates]
        env.extend(f"{key}={value}" for key, value in env_updates.items())
        image_config["Env"] = env

        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        new_config["created"] = now
        new_config.setdefault("rootfs", {}).setdefault("diff_ids", []).append(f"sha256:{layer_digest}")
        new_config.setdefault("history", []).append(
            {
                "created": now,
                "created_by": "patch_q14_vendor_runtime_layer.py",
                "comment": "Replace super.img with a vendor-partition normal-base runtime staging hook.",
            }
        )
        config_bytes = json.dumps(new_config, ensure_ascii=False, separators=(",", ":")).encode()
        config_digest = sha256_bytes(config_bytes)

        new_manifest = copy.deepcopy(manifest)
        new_manifest["config"] = {
            "mediaType": OCI_CONFIG,
            "digest": f"sha256:{config_digest}",
            "size": len(config_bytes),
        }
        new_manifest.setdefault("layers", []).append(layer_desc)
        manifest_bytes = json.dumps(new_manifest, ensure_ascii=False, separators=(",", ":")).encode()
        manifest_digest = sha256_bytes(manifest_bytes)

        new_index = copy.deepcopy(index)
        new_index["manifests"][0]["digest"] = f"sha256:{manifest_digest}"
        new_index["manifests"][0]["size"] = len(manifest_bytes)
        new_index["manifests"][0]["mediaType"] = OCI_MANIFEST
        new_index["manifests"][0].setdefault("annotations", {})[
            "org.opencontainers.image.ref.name"
        ] = tag.rsplit(":", 1)[-1]
        index_bytes = json.dumps(new_index, ensure_ascii=False, separators=(",", ":")).encode()

        manifest_json = read_json(src, "manifest.json")
        if manifest_json:
            manifest_json[0]["Config"] = f"blobs/sha256/{config_digest}"
            manifest_json[0]["RepoTags"] = [tag]
            manifest_json[0].setdefault("Layers", []).append(f"blobs/sha256/{layer_digest}")
            manifest_json[0].setdefault("LayerSources", {})[f"sha256:{layer_digest}"] = layer_desc
        manifest_json_bytes = json.dumps(manifest_json, ensure_ascii=False, separators=(",", ":")).encode()

        repo, tag_name = tag.rsplit(":", 1)
        repositories = {repo: {tag_name: manifest_digest}}
        repositories_bytes = json.dumps(repositories, ensure_ascii=False, separators=(",", ":")).encode()

    clone_archive(input_path, output_path)
    append_overlay_members(
        output_path,
        config_digest=config_digest,
        config_bytes=config_bytes,
        manifest_digest=manifest_digest,
        manifest_bytes=manifest_bytes,
        layer_digest=layer_digest,
        layer_source_path=super_path,
        layer_size=layer_size,
        index_bytes=index_bytes,
        manifest_json_bytes=manifest_json_bytes,
        repositories_bytes=repositories_bytes,
    )
    return {
        "tag": tag,
        "manifest_digest": f"sha256:{manifest_digest}",
        "layer_digest": f"sha256:{layer_digest}",
        "layer_size": layer_size,
        "config_digest": f"sha256:{config_digest}",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Patch a Q14 OCI/Docker archive by overlaying a super.img with vendor init runtime staging."
    )
    parser.add_argument("--input", required=True, help="Source Q14 OCI/Docker archive tar")
    parser.add_argument("--output", required=True, help="Output candidate archive tar")
    parser.add_argument("--tag", required=True, help="Repo tag written into manifest.json/repositories")
    parser.add_argument("--summary", help="Optional JSON summary output")
    parser.add_argument("--work-dir", help="Optional working directory to keep intermediate images")
    parser.add_argument("--keep-work-dir", action="store_true", help="Keep temporary work directory")
    parser.add_argument("--vendor-offset", type=int, default=DEFAULT_VENDOR_OFFSET)
    parser.add_argument("--vendor-size", type=int, default=DEFAULT_VENDOR_SIZE)
    parser.add_argument(
        "--auto-run-bootstrap",
        action="store_true",
        help="Install the stronger staging/props hook after adbd or boot_completed without running framework commands from vendor init.",
    )
    parser.add_argument(
        "--allow-stacked-super-layers",
        action="store_true",
        help=(
            "Allow patching an image that already has multiple super.img replacement layers. "
            "This is intended only for local diagnostics because it creates oversized archives."
        ),
    )
    parser.add_argument(
        "--max-existing-super-layers",
        type=int,
        default=1,
        help="Maximum existing super.img layers allowed before patching without --allow-stacked-super-layers.",
    )
    parser.add_argument(
        "--project-root",
        default=str(Path(__file__).resolve().parents[1]),
        help="selfbuilt-myt-image project root",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    input_path = Path(args.input).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()
    project_root = Path(args.project_root).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if not Path(DEBUGFS).is_file():
        raise RuntimeError(f"missing debugfs: {DEBUGFS}")
    if not Path(E2FSCK).is_file():
        raise RuntimeError(f"missing e2fsck: {E2FSCK}")
    if output_path.exists():
        raise RuntimeError(f"output already exists: {output_path}")

    temp_ctx = None
    if args.work_dir:
        work_dir = Path(args.work_dir).expanduser().resolve()
        work_dir.mkdir(parents=True, exist_ok=False)
    else:
        temp_ctx = tempfile.TemporaryDirectory(prefix="q14-vendor-runtime-")
        work_dir = Path(temp_ctx.name)

    try:
        super_path = work_dir / "super.img"
        vendor_path = work_dir / "vendor.img"

        source_super_layers = inspect_super_layers(input_path)
        validate_super_layer_stack(
            source_super_layers,
            max_existing_super_layers=args.max_existing_super_layers,
            allow_stacked_super_layers=args.allow_stacked_super_layers,
        )
        super_size, source_layer_digest = extract_super_img(input_path, super_path)
        extract_vendor_img(super_path, vendor_path, offset=args.vendor_offset, size=args.vendor_size)
        before_vendor_sha = sha256_file(vendor_path)
        patch_result = patch_vendor(
            project_root,
            vendor_path,
            work_dir,
            auto_run_bootstrap=args.auto_run_bootstrap,
        )
        after_vendor_sha = sha256_file(vendor_path)
        write_vendor_back(super_path, vendor_path, offset=args.vendor_offset, size=args.vendor_size)
        super_sha = sha256_file(super_path)
        append_result = append_super_layer(input_path, output_path, super_path, args.tag)

        result = {
            "status": "success",
            "input": str(input_path),
            "output": str(output_path),
            "output_sha256": sha256_file(output_path),
            "work_dir": str(work_dir),
            "source_super": {
                "size": super_size,
                "layer_digest": f"sha256:{source_layer_digest}",
                "all_layers": source_super_layers,
            },
            "vendor_partition": {
                "offset": args.vendor_offset,
                "size": args.vendor_size,
                "sha256_before": before_vendor_sha,
                "sha256_after": after_vendor_sha,
            },
            "patched_super_sha256": super_sha,
            "oci": append_result,
            "patch": patch_result,
        }
        text = json.dumps(result, ensure_ascii=False, indent=2)
        print(text)
        if args.summary:
            summary_path = Path(args.summary).expanduser().resolve()
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            summary_path.write_text(text + "\n", encoding="utf-8")
    finally:
        if temp_ctx is not None and not args.keep_work_dir:
            temp_ctx.cleanup()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
