#!/system/bin/sh
# MYT_V3_RUNTIME_FIX_DATA_BOOT_HOOK
LOG=/data/local/tmp/myt-v3-runtime-fix-boot-hook.log
SCRIPT=/data/local/myt-v3-runtime-fix.sh
RUNNER=/data/local/myt-v3-runtime-runner.sh

/system/bin/mkdir -p /data/local/tmp /data/local/tmp/myt-agent-state 2>/dev/null || true
echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook invoked args=$*" >> "$LOG" 2>/dev/null || true

i=0
while [ "$i" -lt 120 ]; do
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] && { [ -x "$SCRIPT" ] || [ -x "$RUNNER" ]; }; then
    break
  fi
  /system/bin/sleep 1
  i=$((i + 1))
done

if [ -x "$RUNNER" ]; then
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook starting runner=$RUNNER" >> "$LOG" 2>/dev/null || true
  before_size=0
  if [ -e /data/local/tmp/myt-v3-runtime-fix-runner.log ]; then
    before_size="$(/system/bin/wc -c /data/local/tmp/myt-v3-runtime-fix-runner.log 2>/dev/null | /system/bin/awk '{print $1}')"
  fi
  attempt=1
  while [ "$attempt" -le 12 ]; do
    if [ -x /system/bin/sdsh ]; then
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook dispatching runner via sdsh attempt=$attempt" >> "$LOG" 2>/dev/null || true
      /system/bin/sdsh -c "/system/bin/sh $RUNNER >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1 &" >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1
    else
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook dispatching runner directly attempt=$attempt" >> "$LOG" 2>/dev/null || true
      /system/bin/sh "$RUNNER" >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1 &
    fi
    /system/bin/sleep 8
    after_size=0
    if [ -e /data/local/tmp/myt-v3-runtime-fix-runner.log ]; then
      after_size="$(/system/bin/wc -c /data/local/tmp/myt-v3-runtime-fix-runner.log 2>/dev/null | /system/bin/awk '{print $1}')"
    fi
    if [ "${after_size:-0}" -gt "${before_size:-0}" ] || [ -d /data/local/tmp/myt-v3-runtime-fix-runner.lock ]; then
      echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook runner confirmed attempt=$attempt" >> "$LOG" 2>/dev/null || true
      exit 0
    fi
    attempt=$((attempt + 1))
  done
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook runner dispatch attempts exhausted" >> "$LOG" 2>/dev/null || true
  exit 0
fi

if [ ! -x "$SCRIPT" ]; then
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook missing script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  exit 0
fi

pass=1
while [ "$pass" -le 3 ]; do
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook running once pass=$pass script=$SCRIPT" >> "$LOG" 2>/dev/null || true
  /system/bin/sh "$SCRIPT" once >> /data/local/tmp/myt-v3-runtime-fix-boot-once.log 2>&1
  rc=$?
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) data-local boot hook once pass=$pass rc=$rc" >> "$LOG" 2>/dev/null || true
  /system/bin/sleep 4
  pass=$((pass + 1))
done

exit 0
