#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent
RUN_HISTORY_ROOT = PROJECT_ROOT / "run-logs" / "restore-nurture-test"

DEFAULT_CLOUD_IP = "192.168.2.156"
DEFAULT_ADB_PORT = 30000
DEFAULT_API_PORT = 30001
DEFAULT_CLOUD_NAME = "xhs-reg-device2-slot1"
DEFAULT_HOST_API_URL = "http://192.168.2.156:8000"
DEFAULT_BUSINESS_SLOT = 8
DEFAULT_PROXY_ORDER_ID = "3271066"
DEFAULT_PROXY_TARGET_REGION = ""
DEFAULT_PROXY_TARGET_CITY = ""
DEFAULT_PROXY_MIN_DOWNLOAD_KBPS = 100.0
DEFAULT_TOTAL_TIME_BUDGET_SECONDS = 360.0
DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS = 8.0
DEFAULT_SEARCH_MAX_SCROLLS = 90
DEFAULT_SEARCH_SCROLL_SPEED_FACTOR = 1.55
DEFAULT_MIN_DWELL_SECONDS = 1.5
DEFAULT_MAX_DWELL_SECONDS = 3.0
DEFAULT_MIN_NOTE_SWIPES = 0
DEFAULT_MAX_NOTE_SWIPES = 0
DEFAULT_FAST_ACTION_CONFIRM = True
DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE = "reachable"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def extract_json_object_from_log(path: Path) -> dict[str, Any]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    for index, line in enumerate(lines):
        if not line.lstrip().startswith("{"):
            continue
        try:
            return json.loads("\n".join(lines[index:]))
        except json.JSONDecodeError:
            continue
    return {}


def mask_command(command: list[str]) -> list[str]:
    masked = list(command)
    for index, token in enumerate(masked):
        if str(token) == "--proxy-password" and index + 1 < len(masked):
            masked[index + 1] = "***"
    return masked


def run_logged_command(command: list[str], log_path: Path) -> dict[str, Any]:
    started = time.perf_counter()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as output:
        process = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            stdout=output,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
    return {
        "command": mask_command(command),
        "log_path": str(log_path),
        "returncode": process.returncode,
        "duration_seconds": round(time.perf_counter() - started, 3),
    }


def archive_manifest_path(archive: Path) -> Path:
    name = archive.name
    for suffix in (".tar.gz", ".tgz", ".tar"):
        if name.endswith(suffix):
            return archive.with_name(name[: -len(suffix)] + ".manifest.json")
    return archive.with_suffix(".manifest.json")


def parse_archive_backup_datetime(archive: Path, manifest: dict[str, Any] | None = None) -> datetime | None:
    manifest = dict(manifest or {})
    for key in ("created_at", "finished_at", "started_at", "estimated_at", "backup_at", "captured_at"):
        value = str(manifest.get(key) or "").strip()
        if not value:
            continue
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
    match = re.search(r"-xhs-app-(\d{8})_(\d{6})", archive.name)
    if not match:
        return None
    return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")


def validate_archive_is_before_today(archive: Path, *, allow_today_backup: bool = False) -> dict[str, Any]:
    manifest_path = archive_manifest_path(archive)
    manifest: dict[str, Any] = {}
    if manifest_path.exists():
        try:
            manifest = read_json(manifest_path)
        except Exception:
            manifest = {}
    backup_dt = parse_archive_backup_datetime(archive, manifest)
    today = datetime.now().astimezone().date()
    result: dict[str, Any] = {
        "status": "success",
        "archive": str(archive),
        "manifest_path": str(manifest_path),
        "backup_datetime": backup_dt.isoformat(timespec="seconds") if backup_dt else "",
        "today": today.isoformat(),
        "allow_today_backup": bool(allow_today_backup),
    }
    if backup_dt is None:
        result.update(
            {
                "status": "failed",
                "reason": "backup_datetime_unknown",
                "error": "无法从备份文件名或 manifest 判断备份日期，禁止继续固定流程",
            }
        )
        return result
    if backup_dt.date() >= today and not allow_today_backup:
        result.update(
            {
                "status": "failed",
                "reason": "backup_not_before_today",
                "error": f"固定流程只允许使用今天之前的备份账号，当前备份日期是 {backup_dt.date().isoformat()}",
            }
        )
    return result


def resolve_pre_restore_proxy_target(args: argparse.Namespace, archive: Path) -> dict[str, Any]:
    explicit_region = str(getattr(args, "proxy_target_region", "") or "").strip()
    explicit_city = str(getattr(args, "proxy_target_city", "") or "").strip()
    manifest_path = archive_manifest_path(archive)
    result: dict[str, Any] = {
        "status": "success",
        "source": "explicit_args" if explicit_region or explicit_city else "archive_source_proxy_location",
        "manifest_path": str(manifest_path),
        "explicit_region": explicit_region,
        "explicit_city": explicit_city,
        "resolved_region": explicit_region,
        "resolved_city": explicit_city,
        "city_policy": "explicit_city_only",
    }
    if explicit_region and explicit_city:
        return result
    if not manifest_path.exists():
        result.update(
            {
                "status": "failed",
                "reason": "archive_manifest_missing",
                "error": f"找不到备份 manifest，无法按备份账号地区恢复前换 IP: {manifest_path}",
            }
        )
        return result

    try:
        manifest = read_json(manifest_path)
        proxy = (
            ((manifest.get("live_proxy_profile") or {}).get("proxy") or {})
            or ((manifest.get("myt_device_profile") or {}).get("proxy") or {})
            or ((manifest.get("strict_clone_readiness") or {}).get("source_proxy") or {})
        )
        if str(PROJECT_ROOT / "backend") not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT / "backend"))
        from app.services.xhs_app_backup_restore import XHSAppBackupRestoreService

        source_location = XHSAppBackupRestoreService._resolve_source_proxy_location(manifest, proxy)
    except Exception as exc:  # noqa: BLE001
        result.update(
            {
                "status": "failed",
                "reason": "archive_proxy_location_resolve_failed",
                "error": str(exc),
            }
        )
        return result

    source_region = str(source_location.get("effective_region_raw") or source_location.get("effective_region") or "").strip()
    source_city = str(source_location.get("effective_city_raw") or source_location.get("effective_city") or "").strip()
    resolved_region = explicit_region or source_region
    resolved_city = explicit_city
    result.update(
        {
            "source": "explicit_args_plus_archive" if explicit_region or explicit_city else "archive_source_proxy_location",
            "source_location": source_location,
            "source_region": source_region,
            "source_city": source_city,
            "resolved_region": resolved_region,
            "resolved_city": resolved_city,
            "advisory_city": source_city,
        }
    )
    if not resolved_region:
        result.update(
            {
                "status": "failed",
                "reason": "archive_proxy_location_incomplete",
                "error": "备份账号原代理省份不完整，禁止默认切到业务目标地区",
            }
        )
        return result

    args.proxy_target_region = resolved_region
    args.proxy_target_city = resolved_city
    return result


def normalize_geo_label(value: Any) -> str:
    text = str(value or "").strip()
    for suffix in ("省", "市", "自治区", "特别行政区"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return text.strip()


def proxy_speedtest_location_check(speedtest: dict[str, Any], target_region: str, target_city: str) -> dict[str, Any]:
    target_region_norm = normalize_geo_label(target_region)
    target_city_norm = normalize_geo_label(target_city)
    public_ip = ""
    for result in speedtest.get("results") or []:
        if isinstance(result, dict) and str(result.get("remote_ip") or "").strip():
            public_ip = str(result.get("remote_ip") or "").strip()
            break
    payload: dict[str, Any] = {
        "target_region": target_region,
        "target_city": target_city,
        "target_region_norm": target_region_norm,
        "target_city_norm": target_city_norm,
        "public_ip": public_ip,
        "matched": True,
        "checked": False,
    }
    if not target_region_norm and not target_city_norm:
        return payload
    if not public_ip:
        payload.update({"matched": False, "reason": "missing_speedtest_remote_ip"})
        return payload
    try:
        if str(PROJECT_ROOT / "backend") not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT / "backend"))
        from app.services.xhs_app_backup_restore import XHSAppBackupRestoreService

        geo = XHSAppBackupRestoreService._lookup_ip_location_sync(public_ip)
        labels = XHSAppBackupRestoreService._resolve_proxy_location_labels(geo)
    except Exception as exc:  # noqa: BLE001
        payload.update({"matched": False, "reason": "geo_lookup_failed", "error": str(exc)})
        return payload
    region_norm = normalize_geo_label(labels.get("display_region") or labels.get("geo_region"))
    city_norm = normalize_geo_label(labels.get("display_city") or labels.get("geo_city"))
    region_matched = not target_region_norm or bool(region_norm and region_norm == target_region_norm)
    city_matched = not target_city_norm or bool(city_norm and city_norm == target_city_norm)
    matched = region_matched if target_region_norm else city_matched
    payload.update(
        {
            "checked": True,
            "geo": geo,
            "labels": labels,
            "region_norm": region_norm,
            "city_norm": city_norm,
            "region_matched": region_matched,
            "city_matched": city_matched,
            "match_scope": "region" if target_region_norm else "city",
            "city_policy": "advisory_when_region_is_targeted",
            "matched": bool(matched),
        }
    )
    return payload


def build_proxy_override_from_status(proxy_status: dict[str, Any]) -> dict[str, Any]:
    from run_restore_nurture_5notes_test import parse_proxy_candidate_from_status

    candidate = parse_proxy_candidate_from_status(proxy_status)
    return {
        "ip": str(candidate.get("ip") or candidate.get("endpoint_host") or "").strip(),
        "port": int(candidate.get("port") or 0),
        "username": str(candidate.get("username") or "").strip(),
        "password": str(candidate.get("password") or "").strip(),
        "type": 2,
    }


def prepare_pre_restore_proxy(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    from run_restore_nurture_5notes_test import (
        build_runtime_target_from_args,
        locked_proxy_speed_gate_passed,
        proxy_status_matches_order,
        query_slot_proxy_status,
        refresh_proxy_with_registration_flow,
        speedtest_runtime_proxy_status,
    )

    runtime_target = build_runtime_target_from_args(args)
    before_status: dict[str, Any]
    try:
        before_status = query_slot_proxy_status(str(args.cloud_ip), int(args.api_port))
    except Exception as exc:  # noqa: BLE001
        before_status = {"success": False, "error": str(exc)}

    before_order_matches = proxy_status_matches_order(before_status, str(args.proxy_order_id or ""))
    before_speedtest: dict[str, Any] = {}
    before_location_check: dict[str, Any] = {}
    if before_order_matches:
        before_speedtest = speedtest_runtime_proxy_status(
            before_status,
            min_download_kbps=float(args.proxy_min_download_kbps or DEFAULT_PROXY_MIN_DOWNLOAD_KBPS),
            timeout_seconds=float(args.proxy_speedtest_timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS),
        )
        before_location_check = proxy_speedtest_location_check(
            before_speedtest,
            str(args.proxy_target_region or ""),
            str(args.proxy_target_city or ""),
        )
        before_speed_gate_passed = locked_proxy_speed_gate_passed(
            before_speedtest,
            mode=str(getattr(args, "restore_locked_proxy_speed_gate", DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE)),
        )
        if before_speed_gate_passed and before_location_check.get("matched"):
            try:
                proxy_override = build_proxy_override_from_status(before_status)
            except Exception as exc:  # noqa: BLE001
                proxy_override = {"error": str(exc)}
            success = bool(proxy_override.get("ip") and proxy_override.get("port"))
            return {
                "status": "success" if success else "failed",
                "success": success,
                "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
                "target_order_id": str(args.proxy_order_id or ""),
                "target_region": str(args.proxy_target_region or ""),
                "target_city": str(args.proxy_target_city or ""),
                "before_status": before_status,
                "assignment": {
                    "requested": False,
                    "success": success,
                    "reason": "current_target_order_proxy_reused",
                    "current_order_matched": True,
                    "speed_gate": str(
                        getattr(args, "restore_locked_proxy_speed_gate", DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE)
                    ),
                    "speed_gate_passed": before_speed_gate_passed,
                    "location_check": before_location_check,
                },
                "after_status": before_status,
                "speedtest": before_speedtest,
                "order_matches": True,
                "location_check": before_location_check,
                "proxy_override": proxy_override,
                "duration_seconds": round(time.perf_counter() - started, 3),
            }

    assignment = refresh_proxy_with_registration_flow(
        runtime_target,
        args,
        proxy_status=before_status,
    )
    try:
        after_status = query_slot_proxy_status(str(args.cloud_ip), int(args.api_port))
    except Exception as exc:  # noqa: BLE001
        after_status = {"success": False, "error": str(exc)}

    speedtest = speedtest_runtime_proxy_status(
        after_status,
        min_download_kbps=float(args.proxy_min_download_kbps or DEFAULT_PROXY_MIN_DOWNLOAD_KBPS),
        timeout_seconds=float(args.proxy_speedtest_timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS),
    )
    order_matches = proxy_status_matches_order(after_status, str(args.proxy_order_id or ""))
    proxy_override: dict[str, Any] = {}
    location_check = proxy_speedtest_location_check(
        speedtest,
        str(args.proxy_target_region or ""),
        str(args.proxy_target_city or ""),
    )
    try:
        proxy_override = build_proxy_override_from_status(after_status)
    except Exception as exc:  # noqa: BLE001
        proxy_override = {"error": str(exc)}

    speed_gate_passed = locked_proxy_speed_gate_passed(
        speedtest,
        mode=str(getattr(args, "restore_locked_proxy_speed_gate", DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE)),
    )
    success = bool(
        order_matches
        and speed_gate_passed
        and location_check.get("matched")
        and proxy_override.get("ip")
        and proxy_override.get("port")
    )
    return {
        "status": "success" if success else "failed",
        "success": success,
        "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
        "target_order_id": str(args.proxy_order_id or ""),
        "target_region": str(args.proxy_target_region or ""),
        "target_city": str(args.proxy_target_city or ""),
        "before_status": before_status,
        "before_speedtest": before_speedtest,
        "before_order_matches": before_order_matches,
        "before_location_check": before_location_check,
        "assignment": assignment,
        "after_status": after_status,
        "speedtest": speedtest,
        "speed_gate": str(getattr(args, "restore_locked_proxy_speed_gate", DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE)),
        "speed_gate_passed": speed_gate_passed,
        "order_matches": order_matches,
        "location_check": location_check,
        "proxy_override": proxy_override,
        "duration_seconds": round(time.perf_counter() - started, 3),
    }


def stabilize_xhs_foreground(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    serial = f"{args.cloud_ip}:{args.adb_port}"
    command = ["adb", "connect", serial]
    connect_proc = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    attempts: list[dict[str, Any]] = []
    focused_xhs = False
    focus_lines: list[str] = []
    launch_proc: subprocess.CompletedProcess[str] | None = None
    focus_proc: subprocess.CompletedProcess[str] | None = None
    for attempt_index in range(1, 5):
        launch_proc = subprocess.run(
            [
                "adb",
                "-s",
                serial,
                "shell",
                "am",
                "start",
                "-W",
                "-n",
                "com.xingin.xhs/.index.v2.IndexActivityV2",
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        time.sleep(2.0)
        focus_proc = subprocess.run(
            ["adb", "-s", serial, "shell", "dumpsys", "window"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        focus_lines = [
            line.strip()
            for line in str(focus_proc.stdout or "").splitlines()
            if "mCurrentFocus" in line or "mFocusedApp" in line
        ][:8]
        focus_text = "\n".join(focus_lines)
        focused_xhs = "com.xingin.xhs" in focus_text
        attempt_record: dict[str, Any] = {
            "attempt": attempt_index,
            "launch_returncode": launch_proc.returncode,
            "focus_returncode": focus_proc.returncode,
            "focus_lines": focus_lines,
            "focused_xhs": focused_xhs,
        }
        if focused_xhs:
            attempts.append(attempt_record)
            break
        if "com.android.settings" in focus_text:
            back_proc = subprocess.run(
                ["adb", "-s", serial, "shell", "input", "keyevent", "4"],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            attempt_record["back_from_settings_returncode"] = back_proc.returncode
            time.sleep(1.2)
        elif attempt_index >= 2:
            settings_stop_proc = subprocess.run(
                ["adb", "-s", serial, "shell", "am", "force-stop", "com.android.settings"],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            attempt_record["force_stop_settings_returncode"] = settings_stop_proc.returncode
            time.sleep(1.0)
        attempts.append(attempt_record)
    return {
        "connect_returncode": connect_proc.returncode,
        "connect_stdout": str(connect_proc.stdout or "").strip(),
        "connect_stderr": str(connect_proc.stderr or "").strip(),
        "launch_returncode": launch_proc.returncode if launch_proc else None,
        "launch_stdout": str((launch_proc.stdout if launch_proc else "") or "").strip(),
        "launch_stderr": str((launch_proc.stderr if launch_proc else "") or "").strip(),
        "focus_returncode": focus_proc.returncode if focus_proc else None,
        "focus_lines": focus_lines,
        "focused_xhs": focused_xhs,
        "attempts": attempts,
        "duration_seconds": round(time.perf_counter() - started, 3),
    }


def base_device_args(args: argparse.Namespace) -> list[str]:
    return [
        "--cloud-ip",
        str(args.cloud_ip),
        "--adb-port",
        str(args.adb_port),
        "--api-port",
        str(args.api_port),
        "--cloud-name",
        str(args.cloud_name),
        "--host-api-url",
        str(args.host_api_url),
        "--slot",
        str(args.slot),
        "--proxy-order-id",
        str(args.proxy_order_id),
        "--proxy-target-region",
        str(args.proxy_target_region),
        "--proxy-target-city",
        str(args.proxy_target_city),
        "--proxy-min-download-kbps",
        str(args.proxy_min_download_kbps),
    ]


def build_restore_command(args: argparse.Namespace, proxy_override: dict[str, Any] | None = None) -> list[str]:
    command = [
        sys.executable,
        "xhs_app_backup_restore.py",
        "--host-api-url",
        str(args.host_api_url),
        "restore",
        "--cloud-name",
        str(args.cloud_name),
        "--archive",
        str(Path(args.archive).expanduser()),
        "--restore-mode",
        "fast-safe",
        "--allow-identity-mismatch",
        "--strict-clone",
        "--clear-existing",
    ]
    if not getattr(args, "restore_restart_app", False):
        command.append("--no-restart-app")
    if proxy_override and proxy_override.get("ip") and proxy_override.get("port"):
        command.extend(
            [
                "--proxy-ip",
                str(proxy_override["ip"]),
                "--proxy-port",
                str(int(proxy_override["port"])),
                "--proxy-username",
                str(proxy_override.get("username") or ""),
                "--proxy-password",
                str(proxy_override.get("password") or ""),
                "--proxy-type",
                str(int(proxy_override.get("type") or 2)),
            ]
        )
    return command


def build_nurture_command(
    args: argparse.Namespace,
    run_dir: Path,
    *,
    preflight_only: bool = False,
    time_budget_seconds: float | None = None,
) -> list[str]:
    proxy_speedtest_timeout_seconds = getattr(args, "proxy_speedtest_timeout_seconds", DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS)
    proxy_selection_attempts = getattr(args, "proxy_selection_attempts", None)
    proxy_speedtest_retry_limit = getattr(args, "proxy_speedtest_retry_limit", None)
    proxy_selection_retry_delay_seconds = getattr(args, "proxy_selection_retry_delay_seconds", None)
    search_max_scrolls = getattr(args, "search_max_scrolls", DEFAULT_SEARCH_MAX_SCROLLS)
    search_scroll_speed_factor = getattr(args, "search_scroll_speed_factor", DEFAULT_SEARCH_SCROLL_SPEED_FACTOR)
    min_dwell_seconds = getattr(args, "min_dwell_seconds", DEFAULT_MIN_DWELL_SECONDS)
    max_dwell_seconds = getattr(args, "max_dwell_seconds", DEFAULT_MAX_DWELL_SECONDS)
    min_note_swipes = getattr(args, "min_note_swipes", DEFAULT_MIN_NOTE_SWIPES)
    max_note_swipes = getattr(args, "max_note_swipes", DEFAULT_MAX_NOTE_SWIPES)
    fast_action_confirm = bool(getattr(args, "fast_action_confirm", DEFAULT_FAST_ACTION_CONFIRM))
    restore_locked_proxy_speed_gate = getattr(args, "restore_locked_proxy_speed_gate", DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE)
    command = [
        sys.executable,
        "run_restore_nurture_5notes_test.py",
        str(run_dir),
        *base_device_args(args),
        "--keyword",
        str(args.keyword),
    ]
    if preflight_only:
        command.append("--preflight-only")
    command.extend(
        [
            "--proxy-speedtest-timeout-seconds",
            str(proxy_speedtest_timeout_seconds),
            "--search-max-scrolls",
            str(search_max_scrolls),
            "--search-scroll-speed-factor",
            str(search_scroll_speed_factor),
            "--min-dwell-seconds",
            str(min_dwell_seconds),
            "--max-dwell-seconds",
            str(max_dwell_seconds),
            "--min-note-swipes",
            str(min_note_swipes),
            "--max-note-swipes",
            str(max_note_swipes),
            "--restore-locked-proxy-speed-gate",
            str(restore_locked_proxy_speed_gate),
        ]
    )
    if proxy_selection_attempts is not None:
        command.extend(["--proxy-selection-attempts", str(proxy_selection_attempts)])
    if proxy_speedtest_retry_limit is not None:
        command.extend(["--proxy-speedtest-retry-limit", str(proxy_speedtest_retry_limit)])
    if proxy_selection_retry_delay_seconds is not None:
        command.extend(["--proxy-selection-retry-delay-seconds", str(proxy_selection_retry_delay_seconds)])
    if fast_action_confirm:
        command.append("--fast-action-confirm")
    else:
        command.append("--no-fast-action-confirm")
    if getattr(args, "enforce_time_budget", False) and time_budget_seconds is not None and float(time_budget_seconds) > 0:
        command.extend(["--time-budget-seconds", str(round(float(time_budget_seconds), 3))])
    if getattr(args, "reuse_current_proxy_if_fast", True):
        command.append("--reuse-current-proxy-if-fast")
    if not getattr(args, "like", True):
        command.append("--no-like")
    if not getattr(args, "collect", True):
        command.append("--no-collect")
    if not getattr(args, "follow_author", True):
        command.append("--no-follow-author")
    if not getattr(args, "comment", True):
        command.append("--no-comment")
    for note_link in args.note_link or []:
        command.extend(["--note-link", str(note_link)])
    if args.note_links_file:
        command.extend(["--note-links-file", str(args.note_links_file)])
    for specs_path in args.target_specs_json or []:
        command.extend(["--target-specs-json", str(specs_path)])
    if args.replace_targets:
        command.append("--replace-targets")
    return command


def parse_account_hint(archive: Path) -> str:
    name = archive.name
    marker = "-xhs-app-"
    return name.split(marker, 1)[0] if marker in name else archive.stem


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="固定流程：先按备份账号原地区切目标订单 IP，再恢复账号、预检、搜索互动")
    parser.add_argument("run_dir", help="本轮总输出目录")
    parser.add_argument("--archive", required=True, help="今天之前备份的账号归档 .tar.gz")
    parser.add_argument("--keyword", default="建发璟园", help="主搜索词")
    parser.add_argument("--cloud-ip", default=DEFAULT_CLOUD_IP)
    parser.add_argument("--adb-port", type=int, default=DEFAULT_ADB_PORT)
    parser.add_argument("--api-port", type=int, default=DEFAULT_API_PORT)
    parser.add_argument("--cloud-name", default=DEFAULT_CLOUD_NAME)
    parser.add_argument("--host-api-url", default=DEFAULT_HOST_API_URL)
    parser.add_argument("--slot", type=int, default=DEFAULT_BUSINESS_SLOT, help="业务坑位编号")
    parser.add_argument("--proxy-order-id", default=DEFAULT_PROXY_ORDER_ID)
    parser.add_argument("--proxy-target-region", default=DEFAULT_PROXY_TARGET_REGION, help="恢复前换 IP 目标省份；默认从备份账号原代理地区解析")
    parser.add_argument("--proxy-target-city", default=DEFAULT_PROXY_TARGET_CITY, help="恢复前换 IP 目标城市；默认不限制城市，只要求同省")
    parser.add_argument("--proxy-min-download-kbps", type=float, default=DEFAULT_PROXY_MIN_DOWNLOAD_KBPS)
    parser.add_argument("--time-budget-seconds", type=float, default=DEFAULT_TOTAL_TIME_BUDGET_SECONDS, help="软目标耗时秒数，默认只统计不截断")
    parser.add_argument("--enforce-time-budget", action="store_true", help="排障用：把 time budget 作为硬截止时间传给内层互动")
    parser.add_argument("--proxy-speedtest-timeout-seconds", type=float, default=DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS)
    parser.add_argument(
        "--restore-locked-proxy-speed-gate",
        choices=("reachable", "threshold", "off"),
        default=DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE,
        help="恢复前/恢复后同一订单代理的放行口径，默认小红书可达即可",
    )
    parser.add_argument("--proxy-selection-attempts", type=int, default=None)
    parser.add_argument("--proxy-speedtest-retry-limit", type=int, default=None)
    parser.add_argument("--proxy-selection-retry-delay-seconds", type=float, default=None)
    parser.add_argument("--search-max-scrolls", type=int, default=DEFAULT_SEARCH_MAX_SCROLLS)
    parser.add_argument("--search-scroll-speed-factor", type=float, default=DEFAULT_SEARCH_SCROLL_SPEED_FACTOR)
    parser.add_argument("--min-dwell-seconds", type=float, default=DEFAULT_MIN_DWELL_SECONDS)
    parser.add_argument("--max-dwell-seconds", type=float, default=DEFAULT_MAX_DWELL_SECONDS)
    parser.add_argument("--min-note-swipes", type=int, default=DEFAULT_MIN_NOTE_SWIPES)
    parser.add_argument("--max-note-swipes", type=int, default=DEFAULT_MAX_NOTE_SWIPES)
    parser.add_argument("--fast-action-confirm", dest="fast_action_confirm", action="store_true", default=DEFAULT_FAST_ACTION_CONFIRM)
    parser.add_argument("--no-fast-action-confirm", dest="fast_action_confirm", action="store_false")
    parser.add_argument("--reuse-current-proxy-if-fast", action="store_true", default=True)
    parser.add_argument("--no-reuse-current-proxy-if-fast", dest="reuse_current_proxy_if_fast", action="store_false")
    parser.add_argument("--restore-restart-app", action="store_true", help="排障用：恢复脚本内部也拉起小红书；默认由后置 foreground 步骤统一拉起")
    parser.add_argument("--separate-preflight", action="store_true", help="排障模式：正式互动前额外跑一遍独立预检")
    parser.add_argument("--no-like", dest="like", action="store_false", help="禁用点赞动作")
    parser.add_argument("--no-collect", dest="collect", action="store_false", help="禁用收藏动作")
    parser.add_argument("--no-follow-author", dest="follow_author", action="store_false", help="禁用关注作者动作")
    parser.add_argument("--no-comment", dest="comment", action="store_false", help="禁用评论动作")
    parser.add_argument("--comment", dest="comment", action="store_true", help="启用评论动作")
    parser.set_defaults(like=True, collect=True, follow_author=True, comment=True)
    parser.add_argument("--note-link", action="append", default=[], help="追加小红书笔记链接，可重复传入")
    parser.add_argument("--note-links-file", default="", help="包含小红书笔记链接/分享文案的文本文件")
    parser.add_argument("--target-specs-json", action="append", default=[], help="追加或替换目标规格 JSON")
    parser.add_argument("--replace-targets", action="store_true", help="只使用外部目标，不带默认9篇")
    parser.add_argument("--allow-today-backup", action="store_true", help="排障用：允许使用今天生成的备份包")
    parser.add_argument("--skip-restore", action="store_true", help="仅排障使用：跳过恢复，直接从当前账号预检")
    parser.add_argument("--skip-preflight", action="store_true", help="仅排障使用：跳过预检，直接互动")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    run_dir = Path(args.run_dir).expanduser().resolve()
    archive = Path(args.archive).expanduser().resolve()
    if not archive.exists():
        raise FileNotFoundError(f"账号备份不存在: {archive}")
    backup_date_check = validate_archive_is_before_today(
        archive,
        allow_today_backup=bool(args.allow_today_backup),
    )
    proxy_target_plan = (
        {
            "status": "skipped",
            "reason": "skip_restore_requested",
            "resolved_region": str(args.proxy_target_region or "").strip(),
            "resolved_city": str(args.proxy_target_city or "").strip(),
        }
        if args.skip_restore
        else resolve_pre_restore_proxy_target(args, archive)
    )

    run_dir.mkdir(parents=True, exist_ok=True)
    summary_path = run_dir / "fixed_flow.summary.json"
    started = time.perf_counter()
    payload: dict[str, Any] = {
        "status": "running",
        "success": None,
        "started_at": now_iso(),
        "run_dir": str(run_dir),
        "account_hint": parse_account_hint(archive),
        "archive": str(archive),
        "backup_date_check": backup_date_check,
        "device_context": {
            "cloud_ip": args.cloud_ip,
            "adb_port": args.adb_port,
            "api_port": args.api_port,
            "cloud_name": args.cloud_name,
            "host_api_url": args.host_api_url,
            "slot": args.slot,
            "proxy_order_id": args.proxy_order_id,
            "proxy_target_region": args.proxy_target_region,
            "proxy_target_city": args.proxy_target_city,
            "proxy_min_download_kbps": args.proxy_min_download_kbps,
            "keyword": args.keyword,
        },
        "pre_restore_proxy_target_plan": proxy_target_plan,
        "time_budget_seconds": max(0.0, float(args.time_budget_seconds or 0.0)),
        "optimization_profile": {
            "separate_preflight": bool(args.separate_preflight and not args.skip_preflight),
            "reuse_current_proxy_if_fast": bool(args.reuse_current_proxy_if_fast),
            "completion_first": not bool(args.enforce_time_budget),
            "time_budget_enforced": bool(args.enforce_time_budget),
            "proxy_speedtest_timeout_seconds": args.proxy_speedtest_timeout_seconds,
            "restore_locked_proxy_speed_gate": args.restore_locked_proxy_speed_gate,
            "search_max_scrolls": args.search_max_scrolls,
            "search_scroll_speed_factor": args.search_scroll_speed_factor,
            "min_dwell_seconds": args.min_dwell_seconds,
            "max_dwell_seconds": args.max_dwell_seconds,
            "min_note_swipes": args.min_note_swipes,
            "max_note_swipes": args.max_note_swipes,
            "fast_action_confirm": bool(args.fast_action_confirm),
            "pre_restore_proxy_lock": True,
            "restore_restart_app": bool(args.restore_restart_app),
            "like": bool(args.like),
            "collect": bool(args.collect),
            "follow_author": bool(args.follow_author),
            "comment": bool(args.comment),
        },
        "steps": {},
    }
    write_json(summary_path, payload)
    if backup_date_check.get("status") != "success":
        payload.update({"status": "backup_date_check_failed", "success": False})
        payload["duration_seconds"] = round(time.perf_counter() - started, 3)
        payload["finished_at"] = now_iso()
        write_json(summary_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 7

    try:
        if not args.skip_restore:
            if proxy_target_plan.get("status") != "success":
                payload.update({"status": "proxy_target_resolve_failed", "success": False})
                payload["duration_seconds"] = round(time.perf_counter() - started, 3)
                payload["finished_at"] = now_iso()
                write_json(summary_path, payload)
                print(json.dumps(payload, ensure_ascii=False, indent=2))
                return 8
            proxy_prepare_result = prepare_pre_restore_proxy(args)
            payload["steps"]["pre_restore_proxy"] = proxy_prepare_result
            write_json(summary_path, payload)
            if not proxy_prepare_result.get("success"):
                payload.update({"status": "proxy_prepare_failed", "success": False})
                payload["duration_seconds"] = round(time.perf_counter() - started, 3)
                payload["finished_at"] = now_iso()
                write_json(summary_path, payload)
                print(json.dumps(payload, ensure_ascii=False, indent=2))
                return 9

            restore_dir = run_dir / "01_restore"
            restore_command = build_restore_command(args, proxy_prepare_result.get("proxy_override") or {})
            restore_result = run_logged_command(restore_command, restore_dir / "restore.log")
            restore_summary = extract_json_object_from_log(restore_dir / "restore.log")
            restore_result["summary"] = restore_summary
            payload["steps"]["restore"] = restore_result
            write_json(summary_path, payload)
            if restore_result["returncode"] != 0 or restore_summary.get("status") != "success":
                payload.update({"status": "restore_failed", "success": False})
                payload["duration_seconds"] = round(time.perf_counter() - started, 3)
                payload["finished_at"] = now_iso()
                write_json(summary_path, payload)
                print(json.dumps(payload, ensure_ascii=False, indent=2))
                return 10
            stabilize_result = stabilize_xhs_foreground(args)
            payload["steps"]["post_restore_foreground"] = stabilize_result
            write_json(summary_path, payload)
        else:
            payload["steps"]["pre_restore_proxy"] = {
                "skipped": True,
                "reason": "skip_restore_requested",
                "duration_seconds": 0.0,
            }
            write_json(summary_path, payload)

        if not args.skip_preflight and args.separate_preflight:
            preflight_dir = run_dir / "02_preflight"
            remaining_budget = max(0.0, float(args.time_budget_seconds or 0.0) - (time.perf_counter() - started))
            preflight_command = build_nurture_command(
                args,
                preflight_dir,
                preflight_only=True,
                time_budget_seconds=remaining_budget if args.time_budget_seconds and args.enforce_time_budget else None,
            )
            preflight_result = run_logged_command(preflight_command, preflight_dir / "preflight.log")
            preflight_summary_path = preflight_dir / "five_notes_test.summary.json"
            preflight_summary = read_json(preflight_summary_path) if preflight_summary_path.exists() else {}
            preflight_result["summary"] = preflight_summary
            payload["steps"]["preflight"] = preflight_result
            write_json(summary_path, payload)
            if preflight_result["returncode"] != 0 or preflight_summary.get("status") != "preflight_success":
                payload.update({"status": "preflight_failed", "success": False})
                payload["duration_seconds"] = round(time.perf_counter() - started, 3)
                payload["finished_at"] = now_iso()
                write_json(summary_path, payload)
                print(json.dumps(payload, ensure_ascii=False, indent=2))
                return 11
        else:
            payload["steps"]["preflight"] = {
                "skipped": True,
                "reason": "combined_with_full_flow" if not args.skip_preflight else "skip_preflight_requested",
                "duration_seconds": 0.0,
            }
            write_json(summary_path, payload)

        full_dir = run_dir / "03_full"
        remaining_budget = max(0.0, float(args.time_budget_seconds or 0.0) - (time.perf_counter() - started))
        full_command = build_nurture_command(
            args,
            full_dir,
            time_budget_seconds=remaining_budget if args.time_budget_seconds and args.enforce_time_budget else None,
        )
        full_result = run_logged_command(full_command, full_dir / "run.log")
        full_summary_path = full_dir / "five_notes_test.summary.json"
        full_summary = read_json(full_summary_path) if full_summary_path.exists() else {}
        full_result["summary"] = full_summary
        payload["steps"]["full"] = full_result

        full_success = full_result["returncode"] == 0 and full_summary.get("status") == "success"
        elapsed_seconds = round(time.perf_counter() - started, 3)
        budget_seconds = max(0.0, float(args.time_budget_seconds or 0.0))
        payload.update(
            {
                "status": "success" if full_success else str(full_summary.get("status") or "full_failed"),
                "success": bool(full_success),
                "duration_seconds": elapsed_seconds,
                "finished_at": now_iso(),
                "final_summary_file": str(full_summary_path),
                "processed_target_counts": full_summary.get("processed_target_counts"),
                "remaining_target_users": full_summary.get("remaining_target_users"),
                "remaining_target_spec_keys": full_summary.get("remaining_target_spec_keys"),
                "comments_sent_count": full_summary.get("comments_sent_count"),
                "timings": {
                    "pre_restore_proxy_seconds": payload["steps"].get("pre_restore_proxy", {}).get("duration_seconds"),
                    "restore_seconds": payload["steps"].get("restore", {}).get("duration_seconds"),
                    "post_restore_foreground_seconds": payload["steps"].get("post_restore_foreground", {}).get("duration_seconds"),
                    "preflight_seconds": payload["steps"].get("preflight", {}).get("duration_seconds"),
                    "full_flow_seconds": full_result.get("duration_seconds"),
                    "full_inner_timings": full_summary.get("timings"),
                },
                "time_budget": {
                    "seconds": budget_seconds,
                    "enforced": bool(args.enforce_time_budget),
                    "mode": "hard_deadline" if args.enforce_time_budget else "soft_target",
                    "within_budget": True if budget_seconds <= 0 else elapsed_seconds <= budget_seconds,
                    "remaining_seconds": None if budget_seconds <= 0 else round(max(0.0, budget_seconds - elapsed_seconds), 3),
                    "full_inner_budget": full_summary.get("time_budget"),
                },
            }
        )
        write_json(summary_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if full_success else 12
    except Exception as exc:  # noqa: BLE001
        payload.update(
            {
                "status": "error",
                "success": False,
                "error": str(exc),
                "duration_seconds": round(time.perf_counter() - started, 3),
                "finished_at": now_iso(),
            }
        )
        write_json(summary_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
