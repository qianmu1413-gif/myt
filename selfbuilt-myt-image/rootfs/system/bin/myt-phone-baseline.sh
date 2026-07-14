#!/system/bin/sh

STATE_DIR="${MYT_AGENT_STATE_DIR:-/data/local/tmp/myt-agent-state}"
BASELINE_VERSION="20260622b"
CONTENT_TIMEOUT_SECONDS="${MYT_PHONE_CONTENT_TIMEOUT_SECONDS:-8}"
FRAMEWORK_CMD_TIMEOUT_SECONDS="${MYT_PHONE_FRAMEWORK_CMD_TIMEOUT_SECONDS:-8}"
MEDIA_SCAN_TIMEOUT_SECONDS="${MYT_PHONE_MEDIA_SCAN_TIMEOUT_SECONDS:-12}"
MMSSMS_DB="/data/user_de/0/com.android.providers.telephony/databases/mmssms.db"

log_msg() {
  /system/bin/mkdir -p "$STATE_DIR" 2>/dev/null || true
  echo "$(/system/bin/date '+%Y-%m-%d %H:%M:%S' 2>/dev/null) $*" >> "$STATE_DIR/phone-baseline.log" 2>/dev/null || true
  if [ -w /dev/kmsg ]; then
    echo "myt-phone-baseline: $*" > /dev/kmsg 2>/dev/null || true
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

primary_media_path() {
  case "$1" in
    /sdcard/*)
      printf '/data/media/0/%s\n' "${1#/sdcard/}"
      ;;
    /storage/emulated/0/*)
      printf '/data/media/0/%s\n' "${1#/storage/emulated/0/}"
      ;;
    *)
      printf '%s\n' "$1"
      ;;
  esac
}

public_media_path() {
  case "$1" in
    /data/media/0/*)
      printf '/storage/emulated/0/%s\n' "${1#/data/media/0/}"
      ;;
    /sdcard/*)
      printf '/storage/emulated/0/%s\n' "${1#/sdcard/}"
      ;;
    *)
      printf '%s\n' "$1"
      ;;
  esac
}

prepare_media_path() {
  path="$1"
  dir="${path%/*}"
  /system/bin/mkdir -p "$dir" 2>/dev/null || true
  /system/bin/chown media_rw:media_rw "$dir" 2>/dev/null || true
  /system/bin/chmod 0775 "$dir" 2>/dev/null || true
  /system/bin/chcon u:object_r:media_rw_data_file:s0 "$dir" 2>/dev/null || true
}

finish_media_file() {
  path="$1"
  /system/bin/chown media_rw:media_rw "$path" 2>/dev/null || true
  /system/bin/chmod 0664 "$path" 2>/dev/null || true
  /system/bin/chcon u:object_r:media_rw_data_file:s0 "$path" 2>/dev/null || true
}

is_disabled() {
  [ "$(/system/bin/getprop persist.myt.phone_baseline 2>/dev/null)" = "0" ]
}

is_boot_completed() {
  [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = "1" ]
}

framework_services_ready() {
  is_boot_completed || return 1
  /system/bin/service check settings 2>/dev/null | /system/bin/grep -q found || return 1
  /system/bin/service check activity 2>/dev/null | /system/bin/grep -q found || return 1
  /system/bin/service check package 2>/dev/null | /system/bin/grep -q found || return 1
  /system/bin/service check appops 2>/dev/null | /system/bin/grep -q found || return 1
  /system/bin/settings get global private_dns_mode >/dev/null 2>&1 || return 1
  return 0
}

wait_for_boot_completed() {
  i=0
  while ! is_boot_completed && [ "$i" -lt 45 ]; do
    /system/bin/sleep 2
    i=$((i + 1))
  done
  is_boot_completed
}

mark_done() {
  /system/bin/touch "$STATE_DIR/$1.$BASELINE_VERSION.done" 2>/dev/null || true
}

is_done() {
  [ -f "$STATE_DIR/$1.$BASELINE_VERSION.done" ]
}

clear_done() {
  name="$1"
  /system/bin/rm -f "$STATE_DIR/$name."*.done 2>/dev/null || true
}

acquire_lock() {
  lock_dir="$STATE_DIR/phone-baseline.lock"
  if /system/bin/mkdir "$lock_dir" 2>/dev/null; then
    /system/bin/date +%s > "$lock_dir/created_at" 2>/dev/null || true
    return 0
  fi

  now_s="$(/system/bin/date +%s 2>/dev/null || echo 0)"
  lock_s="$(cat "$lock_dir/created_at" 2>/dev/null || echo 0)"
  age_s=$((now_s - lock_s))
  if [ "$age_s" -gt 600 ] || [ "$lock_s" -le 0 ]; then
    /system/bin/rm -rf "$lock_dir" 2>/dev/null || true
    /system/bin/mkdir "$lock_dir" 2>/dev/null || return 1
    /system/bin/date +%s > "$lock_dir/created_at" 2>/dev/null || true
    log_msg "recovered stale lock"
    return 0
  fi

  return 1
}

ensure_dirs() {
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

write_sample_png() {
  target="$1"
  primary="$(primary_media_path "$target")"
  if [ -s "$target" ] || [ -s "$primary" ]; then
    return
  fi
  prepare_media_path "$primary"
  cat <<'EOF' | /system/bin/base64 -d > "$primary" 2>/dev/null || true
iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=
EOF
  finish_media_file "$primary"
}

write_text_file() {
  target="$1"
  body="$2"
  primary="$(primary_media_path "$target")"
  if [ -s "$target" ] || [ -s "$primary" ]; then
    return
  fi
  prepare_media_path "$primary"
  printf "%s\n" "$body" > "$primary" 2>/dev/null || true
  finish_media_file "$primary"
}

write_sample_pdf() {
  target="$1"
  primary="$(primary_media_path "$target")"
  if [ -s "$target" ] || [ -s "$primary" ]; then
    return
  fi
  prepare_media_path "$primary"
  cat > "$primary" 2>/dev/null <<'EOF' || true
%PDF-1.1
1 0 obj
<< /Type /Catalog /Pages 2 0 R >>
endobj
2 0 obj
<< /Type /Pages /Kids [3 0 R] /Count 1 >>
endobj
3 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R >>
endobj
4 0 obj
<< /Length 44 >>
stream
BT /F1 12 Tf 40 80 Td (Local test document) Tj ET
endstream
endobj
xref
0 5
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000204 00000 n
trailer
<< /Root 1 0 R /Size 5 >>
startxref
298
%%EOF
EOF
  finish_media_file "$primary"
}

touch_media_time() {
  target="$1"
  stamp="$2"
  primary="$(primary_media_path "$target")"
  /system/bin/touch -t "$stamp" "$primary" 2>/dev/null || /system/bin/touch -t "$stamp" "$target" 2>/dev/null || true
}

scan_media_file() {
  target="$1"
  primary="$(primary_media_path "$target")"
  public="$(public_media_path "$target")"
  [ -e "$target" ] || [ -e "$primary" ] || return
  run_with_timeout "$MEDIA_SCAN_TIMEOUT_SECONDS" /system/bin/cmd media scan-file "$public" >/dev/null 2>&1 \
    || run_with_timeout "$MEDIA_SCAN_TIMEOUT_SECONDS" /system/bin/am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "file://$public" >/dev/null 2>&1 \
    || true
}

seed_media_library() {
  ensure_dirs
  if is_done media; then
    if media_complete; then
      return
    fi
    clear_done media
    log_msg "media marker stale files=$media_files images=$media_images, reseeding"
  fi

  if media_complete; then
    mark_done media
    log_msg "media already complete files=$media_files images=$media_images"
    return
  fi

  run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/appops set com.android.providers.media READ_MEDIA_IMAGES allow 2>/dev/null || true
  run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/appops set com.android.providers.media READ_MEDIA_VIDEO allow 2>/dev/null || true
  run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/appops set com.android.providers.media READ_MEDIA_AUDIO allow 2>/dev/null || true

  write_sample_png /sdcard/DCIM/Camera/IMG_20260601_092300.png
  touch_media_time /sdcard/DCIM/Camera/IMG_20260601_092300.png 202606010923.00
  write_sample_png /sdcard/DCIM/Camera/IMG_20260602_183455.png
  touch_media_time /sdcard/DCIM/Camera/IMG_20260602_183455.png 202606021834.55
  write_sample_png /sdcard/DCIM/Camera/IMG_20260604_121040.png
  touch_media_time /sdcard/DCIM/Camera/IMG_20260604_121040.png 202606041210.40
  write_sample_png /sdcard/DCIM/Camera/IMG_20260606_201507.png
  touch_media_time /sdcard/DCIM/Camera/IMG_20260606_201507.png 202606062015.07
  write_sample_png /sdcard/DCIM/Camera/IMG_20260608_160211.png
  touch_media_time /sdcard/DCIM/Camera/IMG_20260608_160211.png 202606081602.11
  write_sample_png /sdcard/Pictures/Screenshots/Screenshot_20260603-214503.png
  touch_media_time /sdcard/Pictures/Screenshots/Screenshot_20260603-214503.png 202606032145.03
  write_sample_png /sdcard/Pictures/Screenshots/Screenshot_20260609-091122.png
  touch_media_time /sdcard/Pictures/Screenshots/Screenshot_20260609-091122.png 202606090911.22

  write_text_file /sdcard/Download/travel_notes.txt "Local Android test note"
  touch_media_time /sdcard/Download/travel_notes.txt 202606071015.00
  write_text_file /sdcard/Documents/todo.txt "backup photos, check messages, test browser"
  touch_media_time /sdcard/Documents/todo.txt 202606081120.00
  write_sample_pdf /sdcard/Download/local_test_document.pdf
  touch_media_time /sdcard/Download/local_test_document.pdf 202606051530.00

  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://media/external/images/media \
    --bind "mime_type:s:image/png" \
    --bind "_data:s:/storage/emulated/0/DCIM/Camera/IMG_20260601_092300.png" >/dev/null 2>&1 || true
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://media/external/images/media \
    --bind "mime_type:s:image/png" \
    --bind "_data:s:/storage/emulated/0/DCIM/Camera/IMG_20260602_183455.png" >/dev/null 2>&1 || true
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://media/external/images/media \
    --bind "mime_type:s:image/png" \
    --bind "_data:s:/storage/emulated/0/DCIM/Camera/IMG_20260604_121040.png" >/dev/null 2>&1 || true

  if media_complete; then
    mark_done media
    log_msg "seeded media library files=$media_files images=$media_images"
    return
  fi

  for file in \
    /sdcard/DCIM/Camera/IMG_20260601_092300.png \
    /sdcard/DCIM/Camera/IMG_20260602_183455.png \
    /sdcard/DCIM/Camera/IMG_20260604_121040.png \
    /sdcard/DCIM/Camera/IMG_20260606_201507.png \
    /sdcard/DCIM/Camera/IMG_20260608_160211.png \
    /sdcard/Pictures/Screenshots/Screenshot_20260603-214503.png \
    /sdcard/Pictures/Screenshots/Screenshot_20260609-091122.png \
    /sdcard/Download/local_test_document.pdf; do
    scan_media_file "$file"
    if media_complete; then
      break
    fi
  done

  i=0
  while [ "$i" -lt 3 ]; do
    if media_complete; then
      break
    fi
    /system/bin/sleep 2
    i=$((i + 1))
  done

  if media_complete; then
    mark_done media
    log_msg "seeded media library"
  else
    log_msg "media incomplete files=$media_files images=$media_images"
  fi
}

latest_raw_contact_id() {
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content query --uri content://com.android.contacts/raw_contacts --projection _id --sort "_id DESC" 2>/dev/null \
    | /system/bin/head -1 \
    | /system/bin/sed -n 's/.*_id=\([0-9][0-9]*\).*/\1/p'
}

insert_contact() {
  name="$1"
  phone="$2"
  if [ "$MYT_SKIP_CONTACT_EXISTS" != "1" ] \
    && content_exists content://com.android.contacts/data "mimetype='vnd.android.cursor.item/phone_v2' AND data1='$phone'"; then
    return
  fi
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://com.android.contacts/raw_contacts \
    --bind account_type:n: \
    --bind account_name:n: >/dev/null 2>&1 || return
  raw_id="$(latest_raw_contact_id)"
  [ -n "$raw_id" ] || return
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://com.android.contacts/data \
    --bind "raw_contact_id:i:$raw_id" \
    --bind mimetype:s:vnd.android.cursor.item/name \
    --bind "data1:s:$name" >/dev/null 2>&1 || true
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://com.android.contacts/data \
    --bind "raw_contact_id:i:$raw_id" \
    --bind mimetype:s:vnd.android.cursor.item/phone_v2 \
    --bind "data1:s:$phone" \
    --bind data2:i:2 >/dev/null 2>&1 || true
}

insert_call_log() {
  number="$1"
  call_type="$2"
  date_ms="$3"
  duration="$4"
  if [ "$MYT_SKIP_CALL_EXISTS" != "1" ] \
    && content_exists content://call_log/calls "number='$number' AND date=$date_ms"; then
    return
  fi
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://call_log/calls \
    --bind "number:s:$number" \
    --bind "type:i:$call_type" \
    --bind "date:l:$date_ms" \
    --bind "duration:i:$duration" \
    --bind new:i:0 \
    --bind presentation:i:1 >/dev/null 2>&1 || true
}

insert_sms() {
  box="$1"
  number="$2"
  date_ms="$3"
  body="$4"
  msg_type=1
  uri="content://sms/inbox"
  if [ "$box" = "sent" ]; then
    msg_type=2
    uri="content://sms/sent"
  fi
  if [ "$MYT_SKIP_SMS_EXISTS" != "1" ] \
    && content_exists content://sms "address='$number' AND date=$date_ms AND type=$msg_type"; then
    return
  fi
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri "$uri" \
    --bind "address:s:$number" \
    --bind "body:s:$body" \
    --bind "date:l:$date_ms" \
    --bind "type:i:$msg_type" \
    --bind read:i:1 \
    --bind seen:i:1 >/dev/null 2>&1 || true
}

provider_count() {
  uri="$1"
  count="$(run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content query --uri "$uri" 2>/dev/null \
    | /system/bin/grep -c '^Row:' 2>/dev/null \
    | /system/bin/tr -d ' ')"
  case "$count" in
    ''|*[!0-9]*)
      echo 0
      ;;
    *)
      echo "$count"
      ;;
  esac
}

provider_count_where() {
  uri="$1"
  where="$2"
  count="$(run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content query --uri "$uri" --where "$where" 2>/dev/null \
    | /system/bin/grep -c '^Row:' 2>/dev/null \
    | /system/bin/tr -d ' ')"
  case "$count" in
    ''|*[!0-9]*)
      echo 0
      ;;
    *)
      echo "$count"
      ;;
  esac
}

content_exists() {
  uri="$1"
  where="$2"
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content query --uri "$uri" --projection _id --where "$where" 2>/dev/null \
    | /system/bin/head -1 \
    | /system/bin/grep -q '^Row: .*_id='
}

media_files_count() {
  /system/bin/find /data/media/0/DCIM/Camera /data/media/0/Pictures/Screenshots /data/media/0/Download /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Download -type f 2>/dev/null \
    | /system/bin/sort -u \
    | /system/bin/wc -l \
    | /system/bin/tr -d ' '
}

media_images_count() {
  provider_count content://media/external/images/media
}

media_complete() {
  media_files="$(media_files_count)"
  media_images="$(media_images_count)"
  [ "$media_files" -ge 8 ] && [ "$media_images" -ge 3 ]
}

communications_complete() {
  contacts_count="$(provider_count content://com.android.contacts/contacts)"
  sms_count="$(provider_count content://sms)"
  calls_count="$(provider_count content://call_log/calls)"
  [ "$contacts_count" -ge 5 ] && [ "$sms_count" -ge 3 ] && [ "$calls_count" -ge 5 ]
}

seed_contact_rows() {
  MYT_SKIP_CONTACT_EXISTS="${1:-0}"
  insert_contact "Chen Yu" "+8613810001201"
  insert_contact "Li Ming" "+8613910002302"
  insert_contact "Wang Lei" "+8615010003403"
  insert_contact "Zhang Nan" "+8615810004504"
  insert_contact "Liu Xin" "+8618610005605"
  MYT_SKIP_CONTACT_EXISTS=0
}

seed_call_rows() {
  MYT_SKIP_CALL_EXISTS="${1:-0}"
  insert_call_log "+8613810001201" 1 1781140500000 42
  insert_call_log "+8613910002302" 2 1781134200000 118
  insert_call_log "+8615010003403" 3 1781093100000 0
  insert_call_log "+8615810004504" 1 1780915200000 256
  insert_call_log "+8618610005605" 2 1780539120000 73
  MYT_SKIP_CALL_EXISTS=0
}

seed_sms_rows() {
  MYT_SKIP_SMS_EXISTS="${1:-0}"
  insert_sms inbox "+8618810009019" 1781140500000 "Package delivered to pickup point."
  insert_sms inbox "10690012345" 1781137800000 "Your pickup code is 4821."
  insert_sms sent "+8613810001201" 1781134200000 "OK, see you later."
  insert_sms inbox "95588" 1781093100000 "Account notice for local testing."
  MYT_SKIP_SMS_EXISTS=0
}

seed_sms_rows_db_fallback() {
  if [ ! -f "$MMSSMS_DB" ]; then
    return
  fi
  if ! command -v sqlite3 >/dev/null 2>&1; then
    return
  fi

  backup_dir="$STATE_DIR/db-backups"
  /system/bin/mkdir -p "$backup_dir" 2>/dev/null || true
  if [ ! -f "$backup_dir/mmssms.$BASELINE_VERSION.before-seed.db" ]; then
    /system/bin/cp -p "$MMSSMS_DB" "$backup_dir/mmssms.$BASELINE_VERSION.before-seed.db" 2>/dev/null || true
  fi

  sqlite3 "$MMSSMS_DB" <<'SQL' >/dev/null 2>&1 || true
BEGIN;
INSERT OR IGNORE INTO canonical_addresses(address, sub_id) VALUES('10690012345', -1);
INSERT INTO threads(date,message_count,recipient_ids,snippet,snippet_cs,read,archived,type,error,has_attachment,sub_id)
SELECT 1781137800000,1,CAST(_id AS TEXT),'Your pickup code is 4821.',0,1,0,0,0,0,-1
FROM canonical_addresses
WHERE address='10690012345'
  AND NOT EXISTS (SELECT 1 FROM sms WHERE address='10690012345' AND date=1781137800000);
INSERT INTO sms(thread_id,address,date,date_sent,protocol,read,status,type,reply_path_present,subject,body,service_center,locked,sub_id,error_code,creator,seen)
SELECT t._id,'10690012345',1781137800000,0,NULL,1,-1,1,NULL,NULL,'Your pickup code is 4821.',NULL,0,-1,-1,'com.android.messaging',1
FROM threads t
JOIN canonical_addresses ca ON t.recipient_ids=CAST(ca._id AS TEXT)
WHERE ca.address='10690012345'
  AND NOT EXISTS (SELECT 1 FROM sms WHERE address='10690012345' AND date=1781137800000)
ORDER BY t._id DESC
LIMIT 1;
COMMIT;
SQL
  /system/bin/chown radio:radio "$MMSSMS_DB" "$MMSSMS_DB-journal" 2>/dev/null || true
  /system/bin/chmod 0660 "$MMSSMS_DB" "$MMSSMS_DB-journal" 2>/dev/null || true
  log_msg "sms db fallback attempted count=$(provider_count content://sms)"
}

seed_communications() {
  if is_done communications; then
    if communications_complete; then
      return
    fi
    clear_done communications
    log_msg "communications marker stale contacts=$contacts_count sms=$sms_count calls=$calls_count, reseeding"
  fi

  if communications_complete; then
    mark_done communications
    log_msg "communications already complete contacts=$contacts_count sms=$sms_count calls=$calls_count"
    return
  fi

  run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/appops set com.android.shell WRITE_SMS allow 2>/dev/null || true
  run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/cmd appops set com.android.shell WRITE_SMS allow 2>/dev/null || true

  i=0
  while [ "$i" -lt 3 ]; do
    communications_complete && break
    log_msg "communications pass=$i contacts=$contacts_count sms=$sms_count calls=$calls_count"
    [ "$sms_count" -lt 3 ] && seed_sms_rows 1
    communications_complete || [ "$sms_count" -ge 3 ] || seed_sms_rows_db_fallback
    [ "$calls_count" -lt 5 ] && seed_call_rows 1
    [ "$contacts_count" -lt 5 ] && seed_contact_rows 1
    if communications_complete; then
      break
    fi
    /system/bin/sleep 5
    i=$((i + 1))
  done

  if communications_complete; then
    mark_done communications
    log_msg "seeded contacts sms and call logs"
  else
    log_msg "communications incomplete contacts=$contacts_count sms=$sms_count calls=$calls_count"
  fi
}

launch_if_installed() {
  package="$1"
  if run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/pm path "$package" >/dev/null 2>&1; then
    run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/monkey -p "$package" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 || true
    /system/bin/sleep 2
    /system/bin/input keyevent 3 >/dev/null 2>&1 || true
    /system/bin/sleep 1
  fi
}

seed_usage_events() {
  if is_done usage; then
    if usage_complete; then
      return
    fi
    clear_done usage
    log_msg "usage marker stale events=$usage_count, reseeding"
  fi
  launch_if_installed com.android.settings
  launch_if_installed com.android.contacts
  launch_if_installed com.google.android.contacts
  launch_if_installed com.android.dialer
  launch_if_installed com.google.android.dialer
  launch_if_installed com.google.android.apps.messaging
  launch_if_installed com.google.android.apps.photos
  launch_if_installed com.android.documentsui
  /system/bin/input keyevent 3 >/dev/null 2>&1 || true

  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://call_log/calls \
    --bind "number:s:10086" \
    --bind "type:i:2" \
    --bind "date:l:1781150000000" \
    --bind "duration:i:12" \
    --bind new:i:0 \
    --bind presentation:i:1 >/dev/null 2>&1 || true
  run_with_timeout "$CONTENT_TIMEOUT_SECONDS" /system/bin/content insert --uri content://sms/sent \
    --bind "address:s:10086" \
    --bind "body:s:Local test ping" \
    --bind "date:l:1781150005000" \
    --bind "type:i:2" \
    --bind read:i:1 \
    --bind seen:i:1 >/dev/null 2>&1 || true

  i=0
  while [ "$i" -lt 4 ]; do
    usage_complete && break
    /system/bin/sleep 3
    i=$((i + 1))
  done

  if usage_complete; then
    mark_done usage
    log_msg "seeded normal usage events"
  else
    log_msg "usage incomplete events=$usage_count"
  fi
}

usage_events_count() {
  run_with_timeout "$FRAMEWORK_CMD_TIMEOUT_SECONDS" /system/bin/dumpsys usagestats 2>/dev/null \
    | /system/bin/grep -E 'type=|package=' \
    | /system/bin/head -80 \
    | /system/bin/wc -l \
    | /system/bin/tr -d ' '
}

usage_complete() {
  usage_count="$(usage_events_count)"
  [ "$usage_count" -ge 3 ]
}

main() {
  log_msg "baseline start"
  if is_disabled; then
    log_msg "disabled by persist.myt.phone_baseline=0"
    exit 0
  fi

  /system/bin/mkdir -p "$STATE_DIR" 2>/dev/null || exit 0
  acquire_lock || exit 0
  trap '/system/bin/rm -rf "$lock_dir" 2>/dev/null || true' EXIT

  if ! wait_for_boot_completed; then
    log_msg "boot not complete, skip"
    exit 0
  fi

  if ! framework_services_ready; then
    log_msg "framework services not ready, skip"
    exit 0
  fi

  log_msg "seed_communications start"
  seed_communications
  log_msg "seed_communications end"
  log_msg "seed_media_library start"
  seed_media_library
  log_msg "seed_media_library end"
  log_msg "seed_usage_events start"
  seed_usage_events
  log_msg "seed_usage_events end"
  log_msg "baseline complete"
}

main "$@"
