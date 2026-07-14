#!/system/bin/sh

echo "== props =="
for p in \
  ro.product.model \
  ro.product.brand \
  ro.product.manufacturer \
  ro.build.version.release \
  ro.build.version.sdk \
  ro.hardware \
  ro.boot.hardware \
  ro.radio.noril \
  sys.boot_completed \
  persist.sys.timezone; do
  printf "%s=" "$p"
  /system/bin/getprop "$p"
done

echo "== network =="
/system/bin/dumpsys connectivity 2>/dev/null \
  | /system/bin/grep -m1 'NetworkAgentInfo' \
  || true

echo "== telephony =="
/system/bin/dumpsys telephony.registry 2>/dev/null \
  | /system/bin/grep -m1 'mServiceState' \
  || true
/system/bin/getprop 2>/dev/null \
  | /system/bin/grep -Ei 'gsm|operator|sim|ril|radio' \
  | /system/bin/sort \
  || true

echo "== cpufreq =="
for f in \
  /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq \
  /sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq; do
  value="$(/system/bin/cat "$f" 2>/dev/null || true)"
  case "$value" in
    [1-9]*)
      echo "$f=$value"
      ;;
  esac
done | /system/bin/head -32

echo "== thermal =="
for f in /sys/class/thermal/thermal_zone*/temp; do
  [ -f "$f" ] && echo "$f=$(/system/bin/cat "$f" 2>/dev/null)"
done | /system/bin/head -16

echo "== dns-time =="
/system/bin/getprop 2>/dev/null \
  | /system/bin/grep -E 'net\.dns|private_dns|ntp|captive_portal' \
  | /system/bin/sort \
  || true
/system/bin/date -u
