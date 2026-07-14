#!/system/bin/sh

PHASE="${1:-once}"
STATE_DIR="${MYT_AGENT_STATE_DIR:-/data/local/tmp/myt-agent-state}"
BOOT_STATE_DIR="/dev/myt-v3-runtime"
CPUFREQ_DIR="${MYT_RUNTIME_CPUFREQ_DIR:-/data/local/tmp/myt-v3-cpufreq}"
DEFAULT_DNS_PRIMARY="223.5.5.5"
DEFAULT_DNS_SECONDARY="119.29.29.29"
XHS_PACKAGE="com.xingin.xhs"
PHONE_BASELINE_SCRIPT="${MYT_PHONE_BASELINE_SCRIPT:-/system/bin/myt-phone-baseline.sh}"
PHONE_BASELINE_SCRIPT_CANDIDATES="${MYT_PHONE_BASELINE_SCRIPT_CANDIDATES:-$PHONE_BASELINE_SCRIPT /dev/myt-v3-runtime/myt-phone-baseline.sh /data/local/tmp/myt-phone-baseline.sh}"
XHS_PUSH_GUARD_PORTS="5226,7004"
XHS_PUSH_COMPONENTS="
com.xingin.xhs.appwidget.travelwidget.TravelWidgetProvider
com.xingin.xhs.appwidget.cl.ClwProvider
com.xingin.hera.vcl.receiver.GrottoEventReceiver
cn.jpush.android.service.DaemonService
cn.jpush.android.service.DownloadProvider
com.igexin.sdk.GService
com.xingin.pushproxy.v.DAct
com.xingin.pushproxy.v.GAct
com.xingin.pushproxy.v.KAct
com.xingin.pushproxy.v.XAct
com.xingin.pushproxy.v.YAct
com.xingin.pushproxy.GTPushService
com.xingin.pushproxy.VokActivity
com.xingin.strategy.service.StrategyMediaService
"
XHS_MEDIA_APP_OPS="
POST_NOTIFICATION
READ_EXTERNAL_STORAGE
READ_MEDIA_IMAGES
READ_MEDIA_VIDEO
READ_MEDIA_AUDIO
READ_MEDIA_VISUAL_USER_SELECTED
ACCESS_MEDIA_LOCATION
WRITE_MEDIA_IMAGES
WRITE_MEDIA_VIDEO
WRITE_MEDIA_AUDIO
"
XHS_CONTEXT_APP_OPS="
FINE_LOCATION
COARSE_LOCATION
GPS
MONITOR_LOCATION
MONITOR_HIGH_POWER_LOCATION
WIFI_SCAN
NEARBY_WIFI_DEVICES
READ_CLIPBOARD
WRITE_CLIPBOARD
CAMERA
RECORD_AUDIO
"
XHS_MEDIA_RUNTIME_PERMISSIONS="
android.permission.POST_NOTIFICATIONS
android.permission.READ_EXTERNAL_STORAGE
android.permission.READ_MEDIA_IMAGES
android.permission.READ_MEDIA_VIDEO
android.permission.READ_MEDIA_AUDIO
android.permission.READ_MEDIA_VISUAL_USER_SELECTED
android.permission.ACCESS_MEDIA_LOCATION
"
XHS_CONTEXT_RUNTIME_PERMISSIONS="
android.permission.ACCESS_FINE_LOCATION
android.permission.ACCESS_COARSE_LOCATION
android.permission.NEARBY_WIFI_DEVICES
android.permission.CAMERA
android.permission.RECORD_AUDIO
"
XHS_PUBLISH_MEDIA_RESIDUES="
/storage/emulated/0/Download/ks.sr0
/storage/emulated/0/Download/ks.sr0.tmp
"
XHS_MEDIA_RESIDUE_MIN_AGE_SECONDS="${MYT_XHS_MEDIA_RESIDUE_MIN_AGE_SECONDS:-120}"
XHS_NARROW_GUARD_PASSES="${MYT_XHS_NARROW_GUARD_PASSES:-18}"
XHS_NARROW_GUARD_INTERVAL_SECONDS="${MYT_XHS_NARROW_GUARD_INTERVAL_SECONDS:-10}"
NTP_DIRECT_SERVERS="${MYT_NTP_DIRECT_SERVERS:-203.107.6.88 120.25.115.20}"
NTP_DIRECT_ROUTE_TABLE="${MYT_NTP_DIRECT_ROUTE_TABLE:-88}"
SUPERVISE_DEFAULT_PASSES="${MYT_RUNTIME_FIX_SUPERVISE_PASSES:-21600}"
SUPERVISE_INTERVAL_SECONDS="${MYT_RUNTIME_FIX_SUPERVISE_INTERVAL_SECONDS:-4}"
state_dir() {
  if /system/bin/mkdir -p "$STATE_DIR" 2>/dev/null && [ -w "$STATE_DIR" ]; then
    echo "$STATE_DIR"
    return
  fi
  /system/bin/mkdir -p "$BOOT_STATE_DIR" 2>/dev/null || true
  echo "$BOOT_STATE_DIR"
}

log_msg() {
  dir="$(state_dir)"
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) [$PHASE] $*" >> "$dir/v3-runtime-fix.log" 2>/dev/null || true
  if [ -w /dev/kmsg ]; then
    echo "myt-v3-runtime-fix: [$PHASE] $*" > /dev/kmsg 2>/dev/null || true
  fi
}

run_with_timeout() {
  seconds="$1"
  shift
  if [ -x /system/bin/timeout ]; then
    /system/bin/timeout -k 1 "$seconds" "$@"
    return $?
  fi
  (
    "$@"
  ) &
  cmd_pid=$!
  (
    /system/bin/sleep "$seconds"
    /system/bin/kill -TERM "$cmd_pid" >/dev/null 2>&1 || true
    /system/bin/sleep 1
    /system/bin/kill -KILL "$cmd_pid" >/dev/null 2>&1 || true
  ) &
  watchdog_pid=$!
  wait "$cmd_pid" >/dev/null 2>&1
  rc=$?
  /system/bin/kill "$watchdog_pid" >/dev/null 2>&1 || true
  wait "$watchdog_pid" >/dev/null 2>&1 || true
  return "$rc"
}

prepare_phone_storage_dirs() {
  for suffix in \
    DCIM \
    DCIM/Camera \
    Pictures \
    Pictures/Screenshots \
    Download \
    Documents \
    Movies \
    Music \
    Android/data; do
    for root in /data/media/0 /sdcard; do
      dir="$root/$suffix"
      /system/bin/mkdir -p "$dir" 2>/dev/null || true
      /system/bin/chown media_rw:media_rw "$dir" 2>/dev/null || true
      /system/bin/chmod 0775 "$dir" 2>/dev/null || true
      case "$dir" in
        /data/media/0/*)
          /system/bin/chcon u:object_r:media_rw_data_file:s0 "$dir" 2>/dev/null || true
          ;;
      esac
    done
  done
}

now_seconds() {
  value="$(/system/bin/date +%s 2>/dev/null || echo 0)"
  case "$value" in
    ''|*[!0-9]*)
      echo 0
      ;;
    *)
      echo "$value"
      ;;
  esac
}

should_run_interval() {
  [ "$PHASE" = "supervise" ] || return 0
  name="$1"
  seconds="$2"
  case "$seconds" in
    ''|*[!0-9]*)
      seconds=0
      ;;
  esac
  [ "$seconds" -gt 0 ] || return 0

  dir="$(state_dir)"
  file="$dir/runtime-interval-$name.last"
  now="$(now_seconds)"
  [ "$now" -gt 0 ] || return 0
  last="$(/system/bin/cat "$file" 2>/dev/null || echo 0)"
  case "$last" in
    ''|*[!0-9]*)
      last=0
      ;;
  esac
  if [ "$last" -gt 0 ] && [ "$((now - last))" -lt "$seconds" ]; then
    return 1
  fi
  echo "$now" > "$file" 2>/dev/null || true
  return 0
}

reset_interval_markers() {
  dir="$(state_dir)"
  /system/bin/rm -f "$dir"/runtime-interval-*.last 2>/dev/null || true
}

write_file() {
  path="$1"
  value="$2"
  dir="${path%/*}"
  /system/bin/mkdir -p "$dir" 2>/dev/null || true
  printf '%s\n' "$value" > "$path" 2>/dev/null || true
}

write_policy() {
  policy="$1"
  cur="$2"
  max="$3"
  min="$4"
  freqs="$5"
  dir="$CPUFREQ_DIR/policies/$policy"

  /system/bin/mkdir -p "$dir/stats" 2>/dev/null || true
  write_file "$dir/scaling_cur_freq" "$cur"
  write_file "$dir/cpuinfo_cur_freq" "$cur"
  write_file "$dir/scaling_max_freq" "$max"
  write_file "$dir/cpuinfo_max_freq" "$max"
  write_file "$dir/scaling_min_freq" "$min"
  write_file "$dir/cpuinfo_min_freq" "$min"
  write_file "$dir/scaling_governor" "schedutil"
  write_file "$dir/scaling_available_frequencies" "$freqs"
  printf '%s\n' "$freqs" | /system/bin/tr ' ' '\n' | while read -r freq; do
    [ -n "$freq" ] && printf '%s %s\n' "$freq" 100
  done > "$dir/stats/time_in_state" 2>/dev/null || true
  /system/bin/chmod -R 0755 "$dir" 2>/dev/null || true
}

prepare_cpufreq_profiles() {
  /system/bin/mkdir -p "$CPUFREQ_DIR/policies" 2>/dev/null || true
  write_policy policy0 806400 1804800 300000 "300000 403200 595200 806400 1209600 1411200 1804800"
  write_policy policy4 1536000 2419200 710400 "710400 940800 1209600 1536000 1804800 2016000 2419200"
  write_policy policy6 1804800 3014400 844800 "844800 1075200 1324800 1536000 1804800 2246400 2592000 3014400"
}

is_regular_positive_file() {
  [ "$(/system/bin/stat -c %F "$1" 2>/dev/null)" = "regular file" ] || return 1
  /system/bin/cat "$1" 2>/dev/null | /system/bin/grep -Eq '^[1-9][0-9]*$'
}

is_regular_readable_file() {
  [ "$(/system/bin/stat -c %F "$1" 2>/dev/null)" = "regular file" ] || return 1
  /system/bin/cat "$1" >/dev/null 2>&1
}

has_complete_cpufreq_profile() {
  for f in \
    /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq \
    /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq \
    /sys/devices/system/cpu/cpu0/cpufreq/stats/time_in_state \
    /sys/devices/system/cpu/cpu4/cpufreq/scaling_cur_freq \
    /sys/devices/system/cpu/cpu4/cpufreq/cpuinfo_max_freq \
    /sys/devices/system/cpu/cpu4/cpufreq/stats/time_in_state \
    /sys/devices/system/cpu/cpu6/cpufreq/scaling_cur_freq \
    /sys/devices/system/cpu/cpu6/cpufreq/cpuinfo_max_freq \
    /sys/devices/system/cpu/cpu6/cpufreq/stats/time_in_state; do
    case "$f" in
      */time_in_state)
        is_regular_readable_file "$f" || return 1
        ;;
      *)
        is_regular_positive_file "$f" || return 1
        ;;
    esac
  done
  return 0
}

copy_cpu_policy() {
  cpu="$1"
  policy="$2"
  dst="$CPUFREQ_DIR/tree/cpu$cpu/cpufreq"
  /system/bin/rm -rf "$dst" 2>/dev/null || true
  /system/bin/mkdir -p "$dst" 2>/dev/null || true
  /system/bin/cp -R "$CPUFREQ_DIR/policies/$policy"/. "$dst"/ 2>/dev/null || return 1
  echo 1 > "$CPUFREQ_DIR/tree/cpu$cpu/online" 2>/dev/null || true
}

bind_dir() {
  src="$1"
  target="$2"
  [ -d "$src" ] || return 1
  [ -d "$target" ] || return 1

  i=0
  while /system/bin/mount 2>/dev/null | /system/bin/grep -q " on $target "; do
    /system/bin/umount "$target" >/dev/null 2>&1 || break
    i=$((i + 1))
    [ "$i" -lt 4 ] || break
  done

  /system/bin/mount -o bind "$src" "$target" 2>/dev/null || /system/bin/mount "$src" "$target" 2>/dev/null
}

unmount_if_mounted() {
  target="$1"
  i=0
  while /system/bin/mount 2>/dev/null | /system/bin/grep -q " on $target "; do
    /system/bin/umount "$target" >/dev/null 2>&1 || break
    i=$((i + 1))
    [ "$i" -lt 4 ] || break
  done
}

unmount_existing_cpufreq_mounts() {
  for cpu in 0 1 2 3 4 5 6 7 8 9; do
    unmount_if_mounted "/sys/devices/system/cpu/cpu$cpu/cpufreq"
  done
  for policy in 0 1 2 3 4 5 6 7 8 9; do
    unmount_if_mounted "/sys/devices/system/cpu/cpufreq/policy$policy"
  done
  unmount_if_mounted "/sys/devices/system/cpu"
}

ensure_cpufreq_profile() {
  unmount_existing_cpufreq_mounts
  if [ "$MYT_DISABLE_CPUFREQ_WHOLE_TREE" = "1" ]; then
    /system/bin/setprop persist.myt.cpufreq_whole_tree 0 2>/dev/null || true
    /system/bin/setprop persist.myt.cpufreq_profile 0 2>/dev/null || true
    log_msg "cpufreq profile disabled for safe Q14 mode"
    return
  fi
  if [ "$MYT_ENABLE_CPUFREQ_PROFILE" != "1" ] || [ "$(/system/bin/getprop persist.myt.cpufreq_profile 2>/dev/null)" != "1" ]; then
    /system/bin/setprop persist.myt.cpufreq_profile 0 2>/dev/null || true
    log_msg "cpufreq profile disabled by default"
    return
  fi

  [ -d /sys/devices/system/cpu ] || return
  if has_complete_cpufreq_profile; then
    return
  fi

  prepare_cpufreq_profiles
  /system/bin/rm -rf "$CPUFREQ_DIR/tree" 2>/dev/null || true
  /system/bin/mkdir -p "$CPUFREQ_DIR/tree" 2>/dev/null || true
  echo 0-7 > "$CPUFREQ_DIR/tree/online" 2>/dev/null || true
  echo 0-7 > "$CPUFREQ_DIR/tree/possible" 2>/dev/null || true
  echo 0-7 > "$CPUFREQ_DIR/tree/present" 2>/dev/null || true
  echo 0-7 > "$CPUFREQ_DIR/tree/offline" 2>/dev/null || true

  for cpu in 0 1 2 3; do
    copy_cpu_policy "$cpu" policy0 || true
  done
  for cpu in 4 5; do
    copy_cpu_policy "$cpu" policy4 || true
  done
  for cpu in 6 7; do
    copy_cpu_policy "$cpu" policy6 || true
  done

  /system/bin/chmod -R 0755 "$CPUFREQ_DIR/tree" 2>/dev/null || true

  mounted=0
  for cpu in 0 1 2 3 4 5 6 7; do
    target="/sys/devices/system/cpu/cpu$cpu/cpufreq"
    src="$CPUFREQ_DIR/tree/cpu$cpu/cpufreq"
    [ -d "$target" ] || continue
    bind_dir "$src" "$target" && {
      mounted=$((mounted + 1))
      log_msg "mounted cpufreq cpu$cpu"
    }
  done

  if [ "$mounted" -ge 4 ]; then
    return
  fi

  if [ "$(/system/bin/getprop persist.myt.cpufreq_whole_tree 2>/dev/null)" != "0" ]; then
    /system/bin/mount -o bind "$CPUFREQ_DIR/tree" /sys/devices/system/cpu 2>/dev/null \
      && log_msg "mounted cpufreq whole tree" \
      || true
  else
    log_msg "skip whole-tree cpufreq mount mounted=$mounted"
  fi
}

repair_network_time() {
  ensure_ntp_direct_routes
  /system/bin/settings put global auto_time 1 2>/dev/null || true
  /system/bin/settings put global auto_time_zone 1 2>/dev/null || true
  /system/bin/settings put global ntp_server 203.107.6.88 2>/dev/null || true
  /system/bin/settings put global ntp_timeout 7000 2>/dev/null || true
  run_with_timeout 8 /system/bin/cmd network_time_update_service set_server_config_for_tests \
    --server ntp://203.107.6.88 \
    --server ntp://120.25.115.20 \
    --server ntp://ntp.aliyun.com \
    --server ntp://time1.cloud.tencent.com \
    --server ntp://time.android.com \
    --timeout_millis 7000 >/dev/null 2>&1 || true
  run_with_timeout 12 /system/bin/cmd network_time_update_service force_refresh >/dev/null 2>&1 || true
}

ip_bin() {
  for candidate in /system/bin/ip /bin/ip ip; do
    if [ -x "$candidate" ] || [ "$candidate" = "ip" ]; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

rmnet_route_line() {
  ip="$1"
  "$ip" route show table rmnet0 2>/dev/null \
    | /system/bin/sed -n 's/^default via \([0-9.][0-9.]*\) dev \([^ ]*\).*/\1 \2/p' \
    | /system/bin/head -n 1
  "$ip" route show 2>/dev/null \
    | /system/bin/sed -n 's/^default via \([0-9.][0-9.]*\) dev \(rmnet[^ ]*\).*/\1 \2/p' \
    | /system/bin/head -n 1
}

rmnet_source_ip() {
  ip="$1"
  iface="$2"
  "$ip" -4 addr show dev "$iface" 2>/dev/null \
    | /system/bin/sed -n 's/.*inet \([0-9.][0-9.]*\)\/.*/\1/p' \
    | /system/bin/head -n 1
}

ensure_ntp_direct_routes() {
  if [ "$(/system/bin/getprop persist.myt.ntp_direct_route 2>/dev/null)" = "0" ]; then
    return
  fi
  ip="$(ip_bin)" || return
  route_line="$(rmnet_route_line "$ip" | /system/bin/head -n 1)"
  [ -n "$route_line" ] || return
  set -- $route_line
  gateway="$1"
  iface="$2"
  [ -n "$gateway" ] && [ -n "$iface" ] || return
  src="$(rmnet_source_ip "$ip" "$iface")"

  applied=0
  for server in $NTP_DIRECT_SERVERS; do
    case "$server" in
      *[!0-9.]*|"")
        continue
        ;;
    esac
    if [ -n "$src" ]; then
      run_with_timeout 4 "$ip" route replace "$server/32" via "$gateway" dev "$iface" table "$NTP_DIRECT_ROUTE_TABLE" src "$src" >/dev/null 2>&1 && applied=$((applied + 1))
    else
      run_with_timeout 4 "$ip" route replace "$server/32" via "$gateway" dev "$iface" table "$NTP_DIRECT_ROUTE_TABLE" >/dev/null 2>&1 && applied=$((applied + 1))
    fi
  done
  [ "$applied" -gt 0 ] && log_msg "ntp direct routes table=$NTP_DIRECT_ROUTE_TABLE iface=$iface gateway=$gateway applied=$applied"
}

active_private_dns() {
  /system/bin/dumpsys connectivity 2>/dev/null | /system/bin/grep -q 'UsePrivateDns: true'
}

settings_global() {
  /system/bin/settings get global "$1" 2>/dev/null | /system/bin/head -n 1
}

android_settings_ready() {
  [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] || return 1
  /system/bin/service check settings 2>/dev/null | /system/bin/grep -q found || return 1
  /system/bin/settings get global private_dns_mode >/dev/null 2>&1 || return 1
  return 0
}

android_package_ready() {
  android_settings_ready || return 1
  /system/bin/service check package 2>/dev/null | /system/bin/grep -q found || return 1
  /system/bin/cmd package list packages --user 0 >/dev/null 2>&1 || return 1
  return 0
}

android_appops_ready() {
  android_package_ready || return 1
  /system/bin/service check appops 2>/dev/null | /system/bin/grep -q found || return 1
  return 0
}

toggle_mobile_data_once() {
  dir="$(state_dir)"
  count_file="$dir/private-dns-refresh-count"
  count="$(/system/bin/cat "$count_file" 2>/dev/null || echo 0)"
  case "$count" in
    ''|*[!0-9]*) count=0 ;;
  esac
  [ "$count" -lt 3 ] || return

  log_msg "refreshing mobile data to apply private_dns_mode=off"
  /system/bin/cmd phone data disable >/dev/null 2>&1 || /system/bin/svc data disable >/dev/null 2>&1 || true
  /system/bin/sleep 2
  /system/bin/cmd phone data enable >/dev/null 2>&1 || /system/bin/svc data enable >/dev/null 2>&1 || true
  count=$((count + 1))
  echo "$count" > "$count_file" 2>/dev/null || true
}

repair_private_dns() {
  before_mode="$(settings_global private_dns_mode)"
  before_default="$(settings_global private_dns_default_mode)"
  before_specifier="$(settings_global private_dns_specifier)"
  /system/bin/settings put global private_dns_mode off 2>/dev/null || true
  /system/bin/settings put global private_dns_default_mode off 2>/dev/null || true
  /system/bin/settings delete global private_dns_specifier >/dev/null 2>&1 || true
  /system/bin/setprop net.dns1 "$DEFAULT_DNS_PRIMARY" 2>/dev/null || true
  /system/bin/setprop net.dns2 "$DEFAULT_DNS_SECONDARY" 2>/dev/null || true
  after_mode="$(settings_global private_dns_mode)"
  after_default="$(settings_global private_dns_default_mode)"
  after_specifier="$(settings_global private_dns_specifier)"
  if [ "$before_mode" != "$after_mode" ] \
    || [ "$before_default" != "$after_default" ] \
    || [ "$before_specifier" != "$after_specifier" ]; then
    log_msg "private dns baseline mode=${before_mode:-empty}->${after_mode:-empty} default=${before_default:-empty}->${after_default:-empty} specifier=${before_specifier:-empty}->${after_specifier:-empty}"
  fi

  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] && active_private_dns; then
    toggle_mobile_data_once
    if active_private_dns; then
      log_msg "private dns still active after baseline write"
    else
      log_msg "private dns inactive after mobile data refresh"
    fi
  fi
}

is_internal_device_name() {
  value="$1"
  model="$2"
  product="$3"
  device="$4"

  case "$value" in
    ""|"null"|"unknown")
      return 0
      ;;
  esac
  [ -n "$product" ] && [ "$value" = "$product" ] && [ "$value" != "$model" ] && return 0
  [ -n "$device" ] && [ "$value" = "$device" ] && [ "$value" != "$model" ] && return 0
  return 1
}

repair_device_display_name() {
  if [ "$(/system/bin/getprop persist.myt.device_name_baseline 2>/dev/null)" = "0" ]; then
    log_msg "device display baseline disabled"
    return
  fi

  model="$(/system/bin/getprop ro.product.model 2>/dev/null)"
  product="$(/system/bin/getprop ro.product.name 2>/dev/null)"
  device="$(/system/bin/getprop ro.product.device 2>/dev/null)"
  [ -n "$model" ] || return

  current="$(/system/bin/settings get global device_name 2>/dev/null)"
  if is_internal_device_name "$current" "$model" "$product" "$device"; then
    /system/bin/settings put global device_name "$model" 2>/dev/null || true
    log_msg "repaired device_name from ${current:-empty} to $model"
  fi

  bluetooth="$(/system/bin/settings get secure bluetooth_name 2>/dev/null)"
  if is_internal_device_name "$bluetooth" "$model" "$product" "$device"; then
    /system/bin/settings put secure bluetooth_name "$model" 2>/dev/null || true
    log_msg "repaired bluetooth_name from ${bluetooth:-empty} to $model"
  fi
}

repair_mobile_data_baseline() {
  if [ "$(/system/bin/getprop persist.myt.mobile_data_baseline 2>/dev/null)" = "0" ]; then
    log_msg "mobile data baseline disabled"
    return
  fi

  before_mobile="$(settings_global mobile_data)"
  before_airplane="$(settings_global airplane_mode_on)"
  /system/bin/settings put global airplane_mode_on 0 2>/dev/null || true
  /system/bin/settings put global mobile_data 1 2>/dev/null || true
  /system/bin/settings put global data_roaming 0 2>/dev/null || true
  /system/bin/cmd phone data enable >/dev/null 2>&1 \
    || /system/bin/svc data enable >/dev/null 2>&1 \
    || true
  after_mobile="$(settings_global mobile_data)"
  after_airplane="$(settings_global airplane_mode_on)"
  if [ "$after_mobile" != "1" ] || [ "$after_airplane" != "0" ]; then
    /system/bin/sleep 1
    /system/bin/settings put global airplane_mode_on 0 2>/dev/null || true
    /system/bin/settings put global mobile_data 1 2>/dev/null || true
    /system/bin/cmd phone data enable >/dev/null 2>&1 \
      || /system/bin/svc data enable >/dev/null 2>&1 \
      || true
    after_mobile="$(settings_global mobile_data)"
    after_airplane="$(settings_global airplane_mode_on)"
  fi
  if [ "$before_mobile" != "$after_mobile" ] || [ "$before_airplane" != "$after_airplane" ]; then
    log_msg "mobile data baseline mobile=${before_mobile:-empty}->${after_mobile:-empty} airplane=${before_airplane:-empty}->${after_airplane:-empty}"
  fi
  if [ "$after_mobile" != "1" ] || [ "$after_airplane" != "0" ]; then
    log_msg "mobile data baseline not confirmed mobile=${after_mobile:-empty} airplane=${after_airplane:-empty}"
  fi
}

runtime_identity_fingerprint() {
  echo "model=$(/system/bin/getprop ro.product.model 2>/dev/null)"
  echo "product=$(/system/bin/getprop ro.product.name 2>/dev/null)"
  echo "device=$(/system/bin/getprop ro.product.device 2>/dev/null)"
  echo "android_id=$(/system/bin/settings get secure android_id 2>/dev/null)"
  echo "device_name=$(/system/bin/settings get global device_name 2>/dev/null)"
  echo "xhs_uid=$(package_uid "$XHS_PACKAGE")"
}

handle_runtime_identity_change() {
  if [ "$(/system/bin/getprop persist.myt.runtime_identity_watch 2>/dev/null)" = "0" ]; then
    return
  fi
  [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] || return

  dir="$(state_dir)"
  current="$dir/runtime-identity.current"
  next="$dir/runtime-identity.next"
  runtime_identity_fingerprint > "$next" 2>/dev/null || return
  [ -s "$next" ] || return
  if [ ! -f "$current" ]; then
    /system/bin/mv "$next" "$current" 2>/dev/null || true
    log_msg "runtime identity baseline recorded"
    return
  fi
  if /system/bin/cmp -s "$current" "$next" 2>/dev/null; then
    /system/bin/rm -f "$next" 2>/dev/null || true
    return
  fi

  /system/bin/mv "$next" "$current" 2>/dev/null || true
  /system/bin/rm -f "$dir/private-dns-refresh-count" 2>/dev/null || true
  reset_interval_markers
  log_msg "runtime identity changed; reset transient repair counters"
}

apply_phone_local_surface_baseline() {
  if [ "${MYT_PHONE_BASELINE_DISABLED:-0}" = "1" ]; then
    log_msg "phone local surface baseline disabled by image policy"
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.phone_baseline 2>/dev/null)" = "0" ]; then
    log_msg "phone local surface baseline disabled"
    return
  fi
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" != "1" ]; then
    return
  fi
  baseline_script=""
  for candidate in $PHONE_BASELINE_SCRIPT_CANDIDATES; do
    if [ -r "$candidate" ]; then
      baseline_script="$candidate"
      break
    fi
  done
  if [ -z "$baseline_script" ]; then
    log_msg "phone local surface baseline script missing candidates: $PHONE_BASELINE_SCRIPT_CANDIDATES"
    return
  fi

  log_msg "phone local surface baseline start script=$baseline_script"
  run_with_timeout 420 /system/bin/sh "$baseline_script" || true
  log_msg "phone local surface baseline end"
}

package_uid() {
  pkg="$1"
  /system/bin/cmd package list packages -U "$pkg" 2>/dev/null \
    | /system/bin/sed -n 's/.*uid://p' \
    | /system/bin/head -n 1
}

package_installed() {
  pkg="$1"
  /system/bin/pm path "$pkg" >/dev/null 2>&1
}

reset_xhs_component_default() {
  component="$1"
  run_with_timeout 4 /system/bin/cmd package default-state --user 0 "$XHS_PACKAGE/$component" \
    || run_with_timeout 4 /system/bin/pm default-state --user 0 "$XHS_PACKAGE/$component"
}

apply_xhs_component_baseline() {
  if [ "${MYT_XHS_BASELINES_DISABLED:-0}" = "1" ]; then
    log_msg "xhs component baseline disabled by image policy"
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.xhs_component_baseline 2>/dev/null)" = "0" ]; then
    log_msg "xhs component baseline disabled"
    return
  fi
  if ! android_package_ready; then
    log_msg "skip xhs component baseline: Android package service not ready"
    return
  fi
  package_installed "$XHS_PACKAGE" || return

  reset_count=0
  for component in $XHS_PUSH_COMPONENTS; do
    reset_xhs_component_default "$component" && reset_count=$((reset_count + 1))
  done
  log_msg "xhs push component baseline defaulted=$reset_count"
}

apply_xhs_media_access_baseline() {
  if [ "${MYT_XHS_BASELINES_DISABLED:-0}" = "1" ]; then
    log_msg "xhs media access baseline disabled by image policy"
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.xhs_media_access_baseline 2>/dev/null)" = "0" ]; then
    log_msg "xhs media access baseline disabled"
    return
  fi
  if ! android_appops_ready; then
    log_msg "skip xhs media access baseline: Android appops/package services not ready"
    return
  fi
  package_installed "$XHS_PACKAGE" || return

  grant_count=0
  for permission in $XHS_MEDIA_RUNTIME_PERMISSIONS; do
    run_with_timeout 3 /system/bin/pm grant "$XHS_PACKAGE" "$permission" && grant_count=$((grant_count + 1))
  done

  appops_count=0
  for op in $XHS_MEDIA_APP_OPS; do
    run_with_timeout 3 /system/bin/appops set "$XHS_PACKAGE" "$op" allow && appops_count=$((appops_count + 1))
  done
  log_msg "xhs media access baseline grants=$grant_count appops=$appops_count"
}

apply_xhs_context_access_baseline() {
  if [ "${MYT_XHS_BASELINES_DISABLED:-0}" = "1" ]; then
    log_msg "xhs context access baseline disabled by image policy"
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.xhs_context_access_baseline 2>/dev/null)" = "0" ]; then
    log_msg "xhs context access baseline disabled"
    return
  fi
  if ! android_appops_ready; then
    log_msg "skip xhs context access baseline: Android appops/package services not ready"
    return
  fi
  package_installed "$XHS_PACKAGE" || return

  grant_count=0
  for permission in $XHS_CONTEXT_RUNTIME_PERMISSIONS; do
    run_with_timeout 3 /system/bin/pm grant "$XHS_PACKAGE" "$permission" && grant_count=$((grant_count + 1))
  done

  appops_count=0
  for op in $XHS_CONTEXT_APP_OPS; do
    run_with_timeout 3 /system/bin/appops set "$XHS_PACKAGE" "$op" allow && appops_count=$((appops_count + 1))
  done
  log_msg "xhs context access baseline grants=$grant_count appops=$appops_count"
}

cleanup_xhs_publish_media_residue() {
  if [ "${MYT_XHS_BASELINES_DISABLED:-0}" = "1" ]; then
    log_msg "xhs media residue cleanup disabled by image policy"
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.xhs_media_residue_cleanup 2>/dev/null)" = "0" ]; then
    log_msg "xhs media residue cleanup disabled"
    return
  fi

  now="$(/system/bin/date +%s 2>/dev/null || echo 0)"
  case "$now" in
    ''|*[!0-9]*) now=0 ;;
  esac

  removed=0
  skipped=0
  for path in $XHS_PUBLISH_MEDIA_RESIDUES; do
    [ -e "$path" ] || continue
    mtime="$(/system/bin/stat -c %Y "$path" 2>/dev/null || echo 0)"
    case "$mtime" in
      ''|*[!0-9]*) mtime=0 ;;
    esac
    age=$((now - mtime))
    if [ "$now" -gt 0 ] && [ "$mtime" -gt 0 ] && [ "$age" -lt "$XHS_MEDIA_RESIDUE_MIN_AGE_SECONDS" ]; then
      skipped=$((skipped + 1))
      continue
    fi
    /system/bin/rm -f "$path" >/dev/null 2>&1 && removed=$((removed + 1))
  done

  if [ "$removed" -gt 0 ]; then
    /system/bin/am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///storage/emulated/0/Download >/dev/null 2>&1 || true
  fi
  [ "$removed" -gt 0 ] || [ "$skipped" -gt 0 ] || return
  log_msg "xhs publish media residue removed=$removed skipped_fresh=$skipped min_age=${XHS_MEDIA_RESIDUE_MIN_AGE_SECONDS}s"
}

apply_xhs_push_port_guard() {
  if [ "${MYT_XHS_BASELINES_DISABLED:-0}" = "1" ]; then
    log_msg "xhs push port guard disabled by image policy"
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.xhs_push_port_guard 2>/dev/null)" = "0" ]; then
    log_msg "xhs push port guard disabled"
    return
  fi
  if ! android_package_ready; then
    log_msg "skip xhs push port guard: Android package service not ready"
    return
  fi

  uid="$(package_uid "$XHS_PACKAGE")"
  case "$uid" in
    ''|*[!0-9]*)
      log_msg "skip xhs push port guard: package uid not found"
      return
      ;;
  esac

  applied=0
  for ipt in /system/bin/iptables /system/bin/ip6tables; do
    [ -x "$ipt" ] || continue
    run_with_timeout 4 "$ipt" -C OUTPUT -p tcp -m owner --uid-owner "$uid" -m multiport --dports "$XHS_PUSH_GUARD_PORTS" -j REJECT --reject-with tcp-reset >/dev/null 2>&1 \
      || run_with_timeout 4 "$ipt" -I OUTPUT 1 -p tcp -m owner --uid-owner "$uid" -m multiport --dports "$XHS_PUSH_GUARD_PORTS" -j REJECT --reject-with tcp-reset >/dev/null 2>&1 \
      || true
    run_with_timeout 4 "$ipt" -C OUTPUT -p tcp -m owner --uid-owner "$uid" -m multiport --dports "$XHS_PUSH_GUARD_PORTS" -j REJECT --reject-with tcp-reset >/dev/null 2>&1 \
      && applied=$((applied + 1))
  done

  if [ "$(/system/bin/getprop persist.myt.xhs_push_port_guard_kill 2>/dev/null)" != "0" ]; then
    for pid in $(/system/bin/pidof "$XHS_PACKAGE:pushservice" 2>/dev/null); do
      /system/bin/kill -9 "$pid" >/dev/null 2>&1 || true
    done
  fi

  log_msg "xhs push port guard uid=$uid ports=$XHS_PUSH_GUARD_PORTS applied=$applied"
}

xhs_narrow_guard_once() {
  package_installed "$XHS_PACKAGE" || return
  apply_xhs_component_baseline
  apply_xhs_media_access_baseline
  apply_xhs_context_access_baseline
  cleanup_xhs_publish_media_residue
  apply_xhs_push_port_guard
}

xhs_narrow_guard() {
  passes="$XHS_NARROW_GUARD_PASSES"
  case "$passes" in
    ''|*[!0-9]*)
      passes=180
      ;;
  esac
  interval="$XHS_NARROW_GUARD_INTERVAL_SECONDS"
  case "$interval" in
    ''|*[!0-9]*)
      interval=2
      ;;
  esac

  i=0
  while [ "$i" -lt "$passes" ]; do
    xhs_narrow_guard_once
    if [ "$((i % 10))" -eq 0 ]; then
      log_msg "xhs narrow guard pass=$i"
    fi
    i=$((i + 1))
    /system/bin/sleep "$interval"
  done
  log_msg "xhs narrow guard finished passes=$passes interval=${interval}s"
}

start_xhs_narrow_guard() {
  if [ "$(/system/bin/getprop persist.myt.xhs_narrow_guard 2>/dev/null)" != "1" ]; then
    log_msg "xhs narrow guard disabled"
    return
  fi
  android_appops_ready || return
  package_installed "$XHS_PACKAGE" || return

  dir="$(state_dir)"
  pid_file="$dir/xhs-narrow-guard.pid"
  existing_pid="$(/system/bin/cat "$pid_file" 2>/dev/null || true)"
  case "$existing_pid" in
    ''|*[!0-9]*) existing_pid="" ;;
  esac
  if [ -n "$existing_pid" ] && /system/bin/kill -0 "$existing_pid" >/dev/null 2>&1; then
    log_msg "xhs narrow guard already running pid=$existing_pid"
    return
  fi

  script_path="$0"
  if [ ! -r "$script_path" ]; then
    script_path="/data/local/tmp/myt-v3-runtime-fix.sh"
  fi
  if [ ! -r "$script_path" ] && [ -r /dev/myt-v3-runtime/myt-v3-runtime-fix.sh ]; then
    script_path="/dev/myt-v3-runtime/myt-v3-runtime-fix.sh"
  fi

  (
    export MYT_AGENT_STATE_DIR="$dir"
    export MYT_DISABLE_CPUFREQ_WHOLE_TREE=1
    /system/bin/sh "$script_path" xhs-guard
  ) >> "$dir/xhs-narrow-guard.log" 2>&1 &
  guard_pid=$!
  echo "$guard_pid" > "$pid_file" 2>/dev/null || true
  log_msg "xhs narrow guard started pid=$guard_pid"
}

run_once() {
  log_msg "run_once start"
  handle_runtime_identity_change
  prepare_phone_storage_dirs
  if android_settings_ready; then
    repair_private_dns
    repair_mobile_data_baseline
    repair_device_display_name
    should_run_interval network_time 60 && repair_network_time
  else
    log_msg "skip Android settings baseline: framework services not ready"
  fi
  should_run_interval phone_baseline 300 && apply_phone_local_surface_baseline
  if should_run_interval xhs_baseline 60; then
    apply_xhs_component_baseline
    apply_xhs_media_access_baseline
    apply_xhs_context_access_baseline
    cleanup_xhs_publish_media_residue
    apply_xhs_push_port_guard
  fi
  should_run_interval cpufreq 60 && ensure_cpufreq_profile
  start_xhs_narrow_guard
  log_msg "run_once end"
}

supervise() {
  passes="$(/system/bin/getprop persist.myt.runtime_fix_supervise_passes 2>/dev/null)"
  if [ -z "$passes" ]; then
    passes="$SUPERVISE_DEFAULT_PASSES"
  fi
  case "$passes" in
    ''|*[!0-9]*)
      passes="$SUPERVISE_DEFAULT_PASSES"
      ;;
  esac
  interval="$(/system/bin/getprop persist.myt.runtime_fix_supervise_interval 2>/dev/null)"
  if [ -z "$interval" ]; then
    interval="$SUPERVISE_INTERVAL_SECONDS"
  fi
  case "$interval" in
    ''|*[!0-9]*)
      interval=4
      ;;
  esac

  i=0
  while [ "$passes" = "0" ] || [ "$i" -lt "$passes" ]; do
    run_once
    if [ "$((i % 6))" -eq 0 ]; then
      log_msg "health pass $i boot_completed=$(/system/bin/getprop sys.boot_completed 2>/dev/null)"
    fi
    i=$((i + 1))
    /system/bin/sleep "$interval"
  done
  log_msg "supervisor finished passes=$passes interval=${interval}s"
}

case "$PHASE" in
  supervise)
    supervise
    ;;
  xhs-guard)
    xhs_narrow_guard
    ;;
  *)
    run_once
    ;;
esac
