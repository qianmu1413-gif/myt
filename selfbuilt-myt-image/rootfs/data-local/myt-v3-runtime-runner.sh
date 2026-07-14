#!/system/bin/sh
# MYT_V3_RUNTIME_FIX_DATA_RUNNER
RUNTIME_DIR=/data/local/tmp/myt-agent-state
LOG=/data/local/tmp/myt-v3-runtime-fix-runner.log
SUPERVISE_LOG=/data/local/tmp/myt-v3-runtime-fix-supervise.log
SCRIPT=/data/local/myt-v3-runtime-fix.sh
LOCK=/data/local/tmp/myt-v3-runtime-fix-runner.lock

/system/bin/mkdir -p "$RUNTIME_DIR" /data/local/tmp 2>/dev/null || true
echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner invoked pid=$$" >> "$LOG" 2>/dev/null || true

run_once_repair() {
  reason="$1"
  if [ ! -x "$SCRIPT" ]; then
    echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner once skipped missing script reason=$reason script=$SCRIPT" >> "$LOG" 2>/dev/null || true
    return 0
  fi
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner running once repair reason=$reason script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  MYT_AGENT_STATE_DIR="$RUNTIME_DIR" \
  MYT_DISABLE_CPUFREQ_WHOLE_TREE=1 \
  MYT_PHONE_BASELINE_SCRIPT=/data/local/myt-phone-baseline.sh \
  MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="/data/local/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh /system/bin/myt-phone-baseline.sh /data/local/tmp/myt-phone-baseline.sh" \
  /system/bin/sh "$SCRIPT" once >> "$SUPERVISE_LOG" 2>&1
  rc=$?
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner once repair reason=$reason rc=$rc" >> "$LOG" 2>/dev/null || true
}

if ! /system/bin/mkdir "$LOCK" 2>/dev/null; then
  lock_pid=""
  [ -r "$LOCK/pid" ] && lock_pid="$(/system/bin/cat "$LOCK/pid" 2>/dev/null)"
  if [ -n "$lock_pid" ] && /system/bin/kill -0 "$lock_pid" 2>/dev/null; then
    echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner already locked active_pid=$lock_pid" >> "$LOG" 2>/dev/null || true
    run_once_repair "active-lock"
    exit 0
  fi
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner removing stale lock pid=$lock_pid" >> "$LOG" 2>/dev/null || true
  /system/bin/rm -rf "$LOCK" 2>/dev/null || true
  if ! /system/bin/mkdir "$LOCK" 2>/dev/null; then
    echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runner lock reacquire failed" >> "$LOG" 2>/dev/null || true
    run_once_repair "reacquire-failed"
    exit 0
  fi
fi
echo "$$" > "$LOCK/pid" 2>/dev/null || true

i=0
while [ "$i" -lt 120 ]; do
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] && [ -x "$SCRIPT" ]; then
    break
  fi
  /system/bin/sleep 1
  i=$((i + 1))
done

if [ ! -x "$SCRIPT" ]; then
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runtime fix script missing: $SCRIPT" >> "$LOG" 2>/dev/null || true
  /system/bin/rmdir "$LOCK" 2>/dev/null || true
  exit 0
fi

echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) starting runtime fix supervise script=$SCRIPT" >> "$LOG" 2>/dev/null || true
MYT_AGENT_STATE_DIR="$RUNTIME_DIR" \
MYT_DISABLE_CPUFREQ_WHOLE_TREE=1 \
MYT_PHONE_BASELINE_SCRIPT=/data/local/myt-phone-baseline.sh \
MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="/data/local/myt-phone-baseline.sh /dev/myt-v3-runtime/myt-phone-baseline.sh /system/bin/myt-phone-baseline.sh /data/local/tmp/myt-phone-baseline.sh" \
/system/bin/sh "$SCRIPT" supervise >> "$SUPERVISE_LOG" 2>&1
rc=$?
echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) runtime fix supervise exited rc=$rc" >> "$LOG" 2>/dev/null || true
/system/bin/rm -rf "$LOCK" 2>/dev/null || true
exit "$rc"
