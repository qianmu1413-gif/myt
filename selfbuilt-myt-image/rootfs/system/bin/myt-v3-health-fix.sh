#!/system/bin/sh

LOG_FILE="/data/local/tmp/myt-v3-health-fix.log"
PHASE="${1:-boot}"
DEFAULT_DNS_PRIMARY="223.5.5.5"
DEFAULT_DNS_SECONDARY="119.29.29.29"

log_msg() {
  /system/bin/mkdir -p /data/local/tmp 2>/dev/null || true
  echo "$(date '+%Y-%m-%d %H:%M:%S') [$PHASE] $*" >> "$LOG_FILE" 2>/dev/null || true
}

refresh_network_time() {
  /system/bin/settings put global auto_time 1 2>/dev/null || true
  /system/bin/settings put global auto_time_zone 1 2>/dev/null || true
  /system/bin/settings put global ntp_server ntp.aliyun.com 2>/dev/null || true
  /system/bin/settings put global ntp_timeout 7000 2>/dev/null || true
  /system/bin/setprop persist.sys.timezone Asia/Shanghai 2>/dev/null || true

  /system/bin/cmd network_time_update_service set_server_config_for_tests \
    --server ntp://ntp.aliyun.com \
    --server ntp://time1.cloud.tencent.com \
    --server ntp://time.android.com \
    --timeout_millis 7000 >/dev/null 2>&1 || true

  result="$(/system/bin/cmd network_time_update_service force_refresh 2>&1 || true)"
  log_msg "network_time_force_refresh=${result:-empty}"
}

active_private_dns() {
  /system/bin/dumpsys connectivity 2>/dev/null | /system/bin/grep -q 'UsePrivateDns: true'
}

repair_private_dns() {
  /system/bin/settings put global private_dns_mode off 2>/dev/null || true
  /system/bin/settings put global private_dns_default_mode off 2>/dev/null || true
  /system/bin/settings delete global private_dns_specifier >/dev/null 2>&1 || true
  /system/bin/setprop net.dns1 "$DEFAULT_DNS_PRIMARY" 2>/dev/null || true
  /system/bin/setprop net.dns2 "$DEFAULT_DNS_SECONDARY" 2>/dev/null || true

  if [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ] && active_private_dns; then
    log_msg "refreshing mobile data for private_dns_mode=off"
    /system/bin/cmd phone data disable >/dev/null 2>&1 || /system/bin/svc data disable >/dev/null 2>&1 || true
    /system/bin/sleep 2
    /system/bin/cmd phone data enable >/dev/null 2>&1 || /system/bin/svc data enable >/dev/null 2>&1 || true
  fi
}

main() {
  if [ "$PHASE" = "late" ]; then
    /system/bin/sleep 20
  fi
  repair_private_dns
  refresh_network_time
}

main "$@"
