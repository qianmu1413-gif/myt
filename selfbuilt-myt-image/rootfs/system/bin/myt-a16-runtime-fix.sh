#!/system/bin/sh

CPUFREQ_DIR="${MYT_CPUFREQ_DIR:-/system/etc/myt/cpufreq}"
RUNTIME_CPUFREQ_DIR="${MYT_RUNTIME_CPUFREQ_DIR:-/data/local/tmp/myt-cpufreq}"
LOG_FILE="/dev/kmsg"
STATE_DIR="${MYT_AGENT_STATE_DIR:-/data/local/tmp/myt-agent-state}"
DEFAULT_DNS_PRIMARY="223.5.5.5"
DEFAULT_DNS_SECONDARY="119.29.29.29"
CONNECTIVITY_HTTP_URL="http://connectivitycheck.platform.hicloud.com/generate_204"
CONNECTIVITY_HTTPS_URL="https://connectivitycheck.platform.hicloud.com/generate_204"
CONNECTIVITY_FALLBACK_URL="http://connect.rom.miui.com/generate_204"
PHASE="${1:-all}"

log_msg() {
  if [ -w "$LOG_FILE" ]; then
    echo "myt-a16-runtime-fix: $*" > "$LOG_FILE" 2>/dev/null || true
    return
  fi
  /system/bin/mkdir -p "$STATE_DIR" 2>/dev/null || true
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) $*" >> "$STATE_DIR/runtime-fix.log" 2>/dev/null || true
}

acquire_lock() {
  /system/bin/mkdir -p "$STATE_DIR" 2>/dev/null || true
  lock_dir="$STATE_DIR/runtime-fix.lock"
  if [ ! -d "$STATE_DIR" ]; then
    lock_dir="/dev/myt-runtime-fix.lock"
  fi

  if /system/bin/mkdir "$lock_dir" 2>/dev/null; then
    /system/bin/date +%s > "$lock_dir/created_at" 2>/dev/null || true
    return 0
  fi

  now_s="$(/system/bin/date +%s 2>/dev/null || echo 0)"
  lock_s="$(/system/bin/cat "$lock_dir/created_at" 2>/dev/null || echo 0)"
  age_s=$((now_s - lock_s))
  if [ "$age_s" -gt 120 ] || [ "$lock_s" -le 0 ]; then
    /system/bin/rm -rf "$lock_dir" 2>/dev/null || true
    /system/bin/mkdir "$lock_dir" 2>/dev/null || return 1
    /system/bin/date +%s > "$lock_dir/created_at" 2>/dev/null || true
    log_msg "recovered stale lock"
    return 0
  fi

  return 1
}

is_positive_file() {
  [ -f "$1" ] || return 1
  /system/bin/cat "$1" 2>/dev/null | /system/bin/grep -Eq '^[1-9][0-9]*$'
}

is_regular_file() {
  [ -f "$1" ] || return 1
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
    /sys/devices/system/cpu/cpu6/cpufreq/cpuinfo_max_freq; do
    case "$f" in
      */time_in_state)
        is_regular_file "$f" || return 1
        ;;
      *)
        is_positive_file "$f" || return 1
        ;;
    esac
  done
  return 0
}

copy_cpufreq_policy() {
  src="$1"
  dst="$2"
  [ -d "$src" ] || return 1
  /system/bin/rm -rf "$dst" 2>/dev/null || true
  /system/bin/mkdir -p "$dst" 2>/dev/null || true
  /system/bin/cp -R "$src"/. "$dst"/ 2>/dev/null || true
  /system/bin/chmod -R 0755 "$dst" 2>/dev/null || true
}

bind_cpufreq_dir() {
  src="$1"
  target="$2"
  [ -d "$src" ] || return 1
  [ -d "$target" ] || return 1
  i=0
  while [ "$i" -lt 8 ]; do
    /system/bin/umount "$target" >/dev/null 2>&1 || break
    i=$((i + 1))
  done
  /system/bin/mount -o bind "$src" "$target" 2>/dev/null || /system/bin/mount "$src" "$target" 2>/dev/null
}

ensure_cpufreq_profile() {
  if [ "$(/system/bin/getprop persist.myt.cpufreq_profile 2>/dev/null)" = "0" ]; then
    log_msg "cpufreq profile disabled"
    return
  fi

  if has_complete_cpufreq_profile; then
    log_msg "cpufreq files already readable, skip profile"
    return
  fi

  if [ ! -d "$CPUFREQ_DIR" ]; then
    log_msg "cpufreq profile dir missing: $CPUFREQ_DIR"
    return
  fi

  /system/bin/rm -rf "$RUNTIME_CPUFREQ_DIR" 2>/dev/null || true
  /system/bin/mkdir -p "$RUNTIME_CPUFREQ_DIR/policies" 2>/dev/null || true
  /system/bin/cp -R "$CPUFREQ_DIR"/. "$RUNTIME_CPUFREQ_DIR/policies"/ 2>/dev/null || true
  /system/bin/chmod -R 0755 "$RUNTIME_CPUFREQ_DIR" 2>/dev/null || true

  if [ -d /sys/devices/system/cpu/cpufreq ]; then
    bind_cpufreq_dir "$RUNTIME_CPUFREQ_DIR/policies" /sys/devices/system/cpu/cpufreq \
      && log_msg "mounted cpufreq profile" \
      || true
  fi

  for cpu in 0 1 2 3; do
    [ -d "/sys/devices/system/cpu/cpu$cpu/cpufreq" ] || continue
    copy_cpufreq_policy "$RUNTIME_CPUFREQ_DIR/policies/policy0" "$RUNTIME_CPUFREQ_DIR/cpu$cpu"
    bind_cpufreq_dir "$RUNTIME_CPUFREQ_DIR/cpu$cpu" "/sys/devices/system/cpu/cpu$cpu/cpufreq" \
      && log_msg "mounted cpufreq cpu$cpu policy0" \
      || true
  done
  for cpu in 4 5; do
    [ -d "/sys/devices/system/cpu/cpu$cpu/cpufreq" ] || continue
    copy_cpufreq_policy "$RUNTIME_CPUFREQ_DIR/policies/policy4" "$RUNTIME_CPUFREQ_DIR/cpu$cpu" \
      || copy_cpufreq_policy "$RUNTIME_CPUFREQ_DIR/policies/policy0" "$RUNTIME_CPUFREQ_DIR/cpu$cpu"
    bind_cpufreq_dir "$RUNTIME_CPUFREQ_DIR/cpu$cpu" "/sys/devices/system/cpu/cpu$cpu/cpufreq" \
      && log_msg "mounted cpufreq cpu$cpu policy4" \
      || true
  done
  for cpu in 6 7; do
    [ -d "/sys/devices/system/cpu/cpu$cpu/cpufreq" ] || continue
    copy_cpufreq_policy "$RUNTIME_CPUFREQ_DIR/policies/policy6" "$RUNTIME_CPUFREQ_DIR/cpu$cpu" \
      || copy_cpufreq_policy "$RUNTIME_CPUFREQ_DIR/policies/policy0" "$RUNTIME_CPUFREQ_DIR/cpu$cpu"
    bind_cpufreq_dir "$RUNTIME_CPUFREQ_DIR/cpu$cpu" "/sys/devices/system/cpu/cpu$cpu/cpufreq" \
      && log_msg "mounted cpufreq cpu$cpu policy6" \
      || true
  done
}

repair_adb_and_route() {
  /system/bin/ip rule add pref 30000 from all lookup main 2>/dev/null || true

  if /system/bin/ip route show default dev eth0 2>/dev/null | /system/bin/grep -q '^default '; then
    /system/bin/setprop service.adb.tcp.port 5555 2>/dev/null || true
    /system/bin/setprop persist.adb.tcp.port 5555 2>/dev/null || true
    return
  fi

  gateway=""
  cidr="$(/system/bin/ip -4 addr show dev eth0 2>/dev/null | /system/bin/awk '/inet / {print $2; exit}')"
  ip="${cidr%/*}"
  if [ -n "$ip" ] && [ "$ip" != "$cidr" ]; then
    gateway="$(echo "$ip" | /system/bin/awk -F. '{print $1"."$2"."$3".1"}')"
  fi
  if [ -n "$gateway" ]; then
    /system/bin/ip route replace default via "$gateway" dev eth0 onlink 2>/dev/null || true
  fi

  /system/bin/setprop service.adb.tcp.port 5555 2>/dev/null || true
  /system/bin/setprop persist.adb.tcp.port 5555 2>/dev/null || true
}

repair_network_time() {
  /system/bin/settings put global auto_time 1 2>/dev/null || true
  /system/bin/settings put global ntp_server ntp.aliyun.com 2>/dev/null || true
  /system/bin/settings put global ntp_timeout 7000 2>/dev/null || true
  /system/bin/cmd network_time_update_service set_server_config_for_tests \
    --server ntp://ntp.aliyun.com \
    --server ntp://time1.cloud.tencent.com \
    --timeout_millis 7000 2>/dev/null || true
  /system/bin/cmd network_time_update_service force_refresh >/dev/null 2>&1 \
    && log_msg "network time refreshed" \
    || log_msg "network time refresh skipped"
}

repair_dns_preferences() {
  /system/bin/settings put global private_dns_mode off 2>/dev/null || true
  /system/bin/settings delete global private_dns_specifier >/dev/null 2>&1 || true

  /system/bin/setprop net.dns1 "$DEFAULT_DNS_PRIMARY" 2>/dev/null || true
  /system/bin/setprop net.dns2 "$DEFAULT_DNS_SECONDARY" 2>/dev/null || true
  /system/bin/setprop net.eth0.dns1 "$DEFAULT_DNS_PRIMARY" 2>/dev/null || true
  /system/bin/setprop net.eth0.dns2 "$DEFAULT_DNS_SECONDARY" 2>/dev/null || true
}

write_redroid_ethernet_boot_props() {
  /system/bin/setprop ro.boot.redroid_net_ndns 2 2>/dev/null || true
  /system/bin/setprop ro.boot.redroid_net_dns1 "$DEFAULT_DNS_PRIMARY" 2>/dev/null || true
  /system/bin/setprop ro.boot.redroid_net_dns2 "$DEFAULT_DNS_SECONDARY" 2>/dev/null || true
  /system/bin/setprop ro.boot.dobox_net_ndns 2 2>/dev/null || true
  /system/bin/setprop ro.boot.dobox_net_dns1 "$DEFAULT_DNS_PRIMARY" 2>/dev/null || true
  /system/bin/setprop ro.boot.dobox_net_dns2 "$DEFAULT_DNS_SECONDARY" 2>/dev/null || true
}

refresh_ethernet_if_needed() {
  current_dns="$(/system/bin/dumpsys ethernet 2>/dev/null | /system/bin/grep -m1 'DNS servers:' || true)"
  case "$current_dns" in
    *"$DEFAULT_DNS_PRIMARY"*)
      return
      ;;
  esac

  log_msg "ethernet dns not refreshed yet: ${current_dns:-unknown}"
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" != "1" ]; then
    return
  fi
  if [ "$(/system/bin/getprop persist.myt.refresh_ethernet 2>/dev/null)" != "1" ]; then
    log_msg "skip disruptive ethernet refresh"
    return
  fi

  /system/bin/cmd network_time_update_service force_refresh >/dev/null 2>&1 || true
  /system/bin/am force-stop com.android.networkstack.inprocess >/dev/null 2>&1 || true
  /system/bin/am force-stop com.android.networkstack >/dev/null 2>&1 || true
  /system/bin/ip link set eth0 down 2>/dev/null || true
  /system/bin/sleep 1
  /system/bin/ip link set eth0 up 2>/dev/null || true
  log_msg "requested ethernet refresh"
}

repair_connectivity_probe() {
  /system/bin/settings put global captive_portal_mode 0 2>/dev/null || true
  /system/bin/settings put global captive_portal_use_https 0 2>/dev/null || true
  /system/bin/settings put global captive_portal_http_url \
    "$CONNECTIVITY_HTTP_URL" 2>/dev/null || true
  /system/bin/settings put global captive_portal_https_url \
    "$CONNECTIVITY_HTTPS_URL" 2>/dev/null || true
  /system/bin/settings put global captive_portal_fallback_url \
    "$CONNECTIVITY_FALLBACK_URL" 2>/dev/null || true
  /system/bin/settings put global captive_portal_other_fallback_urls \
    "$CONNECTIVITY_FALLBACK_URL" 2>/dev/null || true
  /system/bin/settings put global captive_portal_http_urls \
    "$CONNECTIVITY_HTTP_URL" 2>/dev/null || true
  /system/bin/settings put global captive_portal_https_urls \
    "$CONNECTIVITY_HTTPS_URL" 2>/dev/null || true
  /system/bin/settings put global captive_portal_fallback_urls \
    "$CONNECTIVITY_FALLBACK_URL" 2>/dev/null || true

  /system/bin/cmd device_config set_sync_disabled_for_tests persistent >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity captive_portal_mode 0 >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity captive_portal_use_https 0 >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity captive_portal_http_url \
    "$CONNECTIVITY_HTTP_URL" >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity captive_portal_http_urls \
    "$CONNECTIVITY_HTTP_URL" >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity captive_portal_https_url \
    "$CONNECTIVITY_HTTPS_URL" >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity captive_portal_https_urls \
    "$CONNECTIVITY_HTTPS_URL" >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity default_captive_portal_https_url \
    "$CONNECTIVITY_HTTPS_URL" >/dev/null 2>&1 || true
  /system/bin/cmd device_config put connectivity default_captive_portal_https_urls \
    "$CONNECTIVITY_HTTPS_URL" >/dev/null 2>&1 || true
}

refresh_connectivity_if_needed() {
  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" != "1" ]; then
    return
  fi
  network_line="$(/system/bin/dumpsys connectivity 2>/dev/null | /system/bin/grep -m1 'NetworkAgentInfo' || true)"
  case "$network_line" in
    *PARTIAL_CONNECTIVITY*)
      ;;
    *'&VALIDATED'*)
      return
      ;;
    "")
      return
      ;;
    *)
      log_msg "network not validated yet: $network_line"
      ;;
  esac
  if echo "$network_line" | /system/bin/grep -q 'PARTIAL_CONNECTIVITY'; then
    log_msg "partial connectivity detected, refreshing networkstack"
  fi

  if [ "$(/system/bin/getprop persist.myt.revalidate_partial_network 2>/dev/null)" = "0" ]; then
    log_msg "connectivity revalidation disabled"
    return
  fi

  /system/bin/cmd network_time_update_service force_refresh >/dev/null 2>&1 || true
  /system/bin/am force-stop com.android.networkstack.inprocess >/dev/null 2>&1 || true
  /system/bin/am force-stop com.android.networkstack >/dev/null 2>&1 || true
  /system/bin/ip link set eth0 down 2>/dev/null || true
  /system/bin/sleep 1
  /system/bin/ip link set eth0 up 2>/dev/null || true
}

apply_real_phone_baseline() {
  /system/bin/settings put global device_name "Galaxy S26 Ultra" 2>/dev/null || true
  /system/bin/settings put secure bluetooth_name "Galaxy S26 Ultra" 2>/dev/null || true
  /system/bin/settings put system screen_brightness 120 2>/dev/null || true
  /system/bin/settings put global airplane_mode_on 0 2>/dev/null || true
  /system/bin/settings put global mobile_data 1 2>/dev/null || true
  /system/bin/settings put global data_roaming 0 2>/dev/null || true
  /system/bin/settings put global wifi_on 1 2>/dev/null || true
  /system/bin/settings put secure location_mode 3 2>/dev/null || true
  /system/bin/appops set com.android.shell WRITE_SMS allow 2>/dev/null || true
  /system/bin/cmd appops set com.android.shell WRITE_SMS allow 2>/dev/null || true

  /system/bin/setprop persist.sys.locale zh-Hans-CN 2>/dev/null || true
  /system/bin/setprop persist.sys.timezone Asia/Shanghai 2>/dev/null || true

  /system/bin/wm size 1440x3120 2>/dev/null || true
  /system/bin/wm density 560 2>/dev/null || true
}

seed_phone_baseline() {
  if [ -x /system/bin/myt-phone-baseline.sh ]; then
    /system/bin/myt-phone-baseline.sh >/dev/null 2>&1 || true
  fi
}

run_early() {
  ensure_cpufreq_profile
  repair_adb_and_route
  write_redroid_ethernet_boot_props
  repair_dns_preferences
}

run_framework() {
  run_early
  repair_network_time
  repair_connectivity_probe
  refresh_ethernet_if_needed
  refresh_connectivity_if_needed
}

run_boot_completed() {
  run_framework
  apply_real_phone_baseline
  seed_phone_baseline
}

run_late_verify() {
  run_framework
  ensure_cpufreq_profile
}

main() {
  if [ "$PHASE" = "late_verify" ]; then
    /system/bin/sleep 12
  fi

  acquire_lock || exit 0
  trap '/system/bin/rm -rf "$lock_dir" 2>/dev/null || true' EXIT

  case "$PHASE" in
    early)
      run_early
      ;;
    framework)
      run_framework
      ;;
    boot_completed|all)
      run_boot_completed
      ;;
    late_verify)
      run_late_verify
      ;;
    *)
      log_msg "unknown phase: $PHASE"
      run_boot_completed
      ;;
  esac
}

main "$@"
