#!/system/bin/sh

RUNTIME_FIX="/usr/local/bin/myt-v3-runtime-fix.sh"
ANDROID_INIT="${MYT_ANDROID_INIT:-/init}"
BOOT_LOG="/dev/myt-v3-entrypoint.log"
PRELOAD_APK="/usr/local/share/myt-preload/Xiaohongshu.apk"
PRELOAD_PACKAGE="com.xingin.xhs"
PRELOAD_STATE_DIR="/data/local/tmp/myt-agent-state"
PRELOAD_APK_COPY="/data/local/tmp/myt-preload-Xiaohongshu.apk"

log_msg() {
  echo "myt-v3-entrypoint: $*" >> "$BOOT_LOG" 2>/dev/null || true
}

preload_xhs_app() {
  if [ ! -r "$PRELOAD_APK" ]; then
    log_msg "preload apk missing, skip: $PRELOAD_APK"
    return
  fi

  exec 9< "$PRELOAD_APK" || {
    log_msg "preload apk open failed: $PRELOAD_APK"
    return
  }

  i=0
  while [ "$i" -lt 90 ]; do
    if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] \
      && /system/bin/pm path android >/dev/null 2>&1; then
      break
    fi
    i=$((i + 1))
    /system/bin/sleep 2
  done

  /system/bin/mkdir -p "$PRELOAD_STATE_DIR" 2>/dev/null || true
  if /system/bin/pm path "$PRELOAD_PACKAGE" >/dev/null 2>&1; then
    log_msg "preload package already installed: $PRELOAD_PACKAGE"
    echo "installed" > "$PRELOAD_STATE_DIR/xhs-preload.status" 2>/dev/null || true
    return
  fi

  /system/bin/cat <&9 > "$PRELOAD_APK_COPY" 2>/dev/null || true
  /system/bin/chmod 0644 "$PRELOAD_APK_COPY" 2>/dev/null || true
  if [ ! -s "$PRELOAD_APK_COPY" ]; then
    log_msg "preload apk copy failed: $PRELOAD_APK_COPY"
    echo "failed: apk copy failed" > "$PRELOAD_STATE_DIR/xhs-preload.status" 2>/dev/null || true
    return
  fi

  result="$(/system/bin/pm install --user 0 -r "$PRELOAD_APK_COPY" 2>&1 || true)"
  log_msg "preload install result: ${result:-empty}"
  if /system/bin/pm path "$PRELOAD_PACKAGE" >/dev/null 2>&1; then
    echo "installed" > "$PRELOAD_STATE_DIR/xhs-preload.status" 2>/dev/null || true
  else
    echo "failed: ${result:-empty}" > "$PRELOAD_STATE_DIR/xhs-preload.status" 2>/dev/null || true
  fi
}

if [ -r "$RUNTIME_FIX" ]; then
  /system/bin/sh "$RUNTIME_FIX" supervise >/dev/myt-v3-runtime-fix.stdout 2>&1 &
  echo "$!" > /dev/myt-v3-runtime-fix.pid 2>/dev/null || true
  log_msg "started runtime fix supervisor"
else
  log_msg "runtime fix missing: $RUNTIME_FIX"
fi

if [ -r "$PRELOAD_APK" ]; then
  preload_xhs_app >/dev/myt-v3-preload-xhs.stdout 2>&1 &
  log_msg "started xhs preload worker"
else
  log_msg "xhs preload worker skipped"
fi

if [ -x "$ANDROID_INIT" ]; then
  exec "$ANDROID_INIT" "$@"
fi

log_msg "Android init not found: $ANDROID_INIT"
sleep 3600
