#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.xhs_q14_reusable_env_runner import (  # noqa: E402
    XHS_PACKAGE,
    required_failures,
    run_xhs_bounded_repair,
)


DEFAULT_OUT_ROOT = PROJECT_ROOT / "run-logs" / "xhs-a16-reusable-env-runner"
DEFAULT_SERIAL = "192.168.2.125:30100"
DEFAULT_API_BASE = "http://192.168.2.125:30101"
DEFAULT_LAT = 31.2989
DEFAULT_LON = 120.5853
DEFAULT_RADIUS_KM = 150.0
RUNTIME_SCRIPT_CANDIDATES = (
    "/data/local/myt-v3-runtime-fix.sh",
    "/dev/myt-v3-runtime/myt-v3-runtime-fix.sh",
    "/system/bin/myt-v3-runtime-fix.sh",
    "/data/local/tmp/myt-v3-runtime-fix.sh",
)
PHONE_BASELINE_CANDIDATES = (
    "/data/local/myt-phone-baseline.sh",
    "/dev/myt-v3-runtime/myt-phone-baseline.sh",
    "/system/bin/myt-phone-baseline.sh",
    "/data/local/tmp/myt-phone-baseline.sh",
)
HOST_HAL_REQUIRED_FAILURES = {
    "location_surface_plausible",
    "modem_activity_info_valid",
    "graphics_stack_surface_clean",
}
PROVEN_WARNING_FAILURES = {
    "mobile_network_sub_id_consistent",
    "cpufreq_regular_files",
    "xt_qtaguid_stats_available",
}
PHONE_SURFACE_MINIMUMS = {
    "contacts": 5,
    "sms": 3,
    "call_log": 5,
    "media_files": 8,
    "media_images": 3,
}


@dataclass
class CommandResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def to_json(self, *, tail: int = 4000) -> dict[str, Any]:
        return {
            "args": self.args,
            "returncode": self.returncode,
            "stdout_tail": self.stdout[-tail:],
            "stderr_tail": self.stderr[-tail:],
        }


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def run_cmd(args: list[str], *, timeout: int = 30) -> CommandResult:
    try:
        completed = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(PROJECT_ROOT),
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CommandResult(
            args=args,
            returncode=124,
            stdout=str(stdout or ""),
            stderr=(str(stderr or "").strip() + f"\ntimeout after {timeout}s").strip(),
        )
    return CommandResult(args=args, returncode=completed.returncode, stdout=completed.stdout or "", stderr=completed.stderr or "")


def adb_args(adb_bin: str, serial: str, *parts: str) -> list[str]:
    return [adb_bin, "-s", serial, *parts]


def adb_shell(adb_bin: str, serial: str, command: str, *, timeout: int = 30) -> CommandResult:
    return run_cmd(adb_args(adb_bin, serial, "shell", command), timeout=timeout)


def http_get(url: str, *, timeout: int = 20) -> CommandResult:
    return run_cmd(
        [
            sys.executable,
            "-c",
            "import sys, urllib.request; print(urllib.request.urlopen(sys.argv[1], timeout=int(sys.argv[2])).read().decode('utf-8', 'replace'))",
            url,
            str(timeout),
        ],
        timeout=timeout + 5,
    )


def wait_for_adb(adb_bin: str, serial: str, timeout_seconds: int) -> CommandResult:
    deadline = time.time() + timeout_seconds
    last = run_cmd([adb_bin, "connect", serial], timeout=15)
    while time.time() < deadline:
        state = run_cmd(adb_args(adb_bin, serial, "get-state"), timeout=10)
        if state.stdout.strip() == "device":
            return state
        last = state
        time.sleep(2)
        run_cmd([adb_bin, "connect", serial], timeout=10)
    return last


def wait_for_framework(adb_bin: str, serial: str, timeout_seconds: int) -> dict[str, Any]:
    deadline = time.time() + timeout_seconds
    last_probe: dict[str, Any] = {}
    while time.time() < deadline:
        boot = adb_shell(adb_bin, serial, "getprop sys.boot_completed", timeout=10)
        services = adb_shell(
            adb_bin,
            serial,
            "service check settings; service check package; service check activity; service check appops",
            timeout=15,
        )
        settings = adb_shell(adb_bin, serial, "settings get global private_dns_mode >/dev/null 2>&1; echo $?", timeout=10)
        last_probe = {
            "boot_completed": boot.stdout.strip(),
            "settings_probe": settings.stdout.strip(),
            "services_tail": (services.stdout or services.stderr)[-1000:],
        }
        if boot.stdout.strip() == "1" and settings.stdout.strip().endswith("0") and "not found" not in services.stdout:
            return {"ok": True, "probe": last_probe}
        time.sleep(2)
    return {"ok": False, "probe": last_probe}


def shell_quote_list(values: tuple[str, ...]) -> str:
    return " ".join(shlex.quote(value) for value in values)


def find_runtime_script(adb_bin: str, serial: str) -> dict[str, Any]:
    probe = adb_shell(
        adb_bin,
        serial,
        "for p in " + shell_quote_list(RUNTIME_SCRIPT_CANDIDATES) + '; do [ -x "$p" ] && { echo "$p"; exit 0; }; done; exit 1',
        timeout=20,
    )
    return {"ok": probe.ok, "path": probe.stdout.strip().splitlines()[:1][0] if probe.stdout.strip() else "", "probe": probe.to_json()}


def find_phone_baseline_script(adb_bin: str, serial: str) -> dict[str, Any]:
    probe = adb_shell(
        adb_bin,
        serial,
        "for p in " + shell_quote_list(PHONE_BASELINE_CANDIDATES) + '; do [ -x "$p" ] && { echo "$p"; exit 0; }; done; exit 1',
        timeout=20,
    )
    return {"ok": probe.ok, "path": probe.stdout.strip().splitlines()[:1][0] if probe.stdout.strip() else "", "probe": probe.to_json()}


def run_a16_runtime_once(adb_bin: str, serial: str, *, use_su: bool, timeout: int) -> CommandResult:
    runtime = find_runtime_script(adb_bin, serial)
    if not runtime["ok"] or not runtime["path"]:
        return CommandResult(args=[], returncode=127, stdout="", stderr="runtime fix script not found")
    runtime_command = (
        "setprop persist.myt.cpufreq_profile 0; "
        "setprop persist.myt.cpufreq_whole_tree 0; "
        "export MYT_ENABLE_CPUFREQ_PROFILE=0; "
        "export MYT_DISABLE_CPUFREQ_WHOLE_TREE=1; "
        "export MYT_AGENT_STATE_DIR=/data/local/tmp/myt-agent-state; "
        "export MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="
        + shlex.quote(" ".join(PHONE_BASELINE_CANDIDATES))
        + "; "
        f"/system/bin/sh {shlex.quote(runtime['path'])} once"
    )
    command = f"su -c {shlex.quote(runtime_command)}" if use_su else runtime_command
    return adb_shell(adb_bin, serial, command, timeout=timeout)


def run_phone_baseline_once(adb_bin: str, serial: str, *, use_su: bool, timeout: int) -> CommandResult:
    baseline = find_phone_baseline_script(adb_bin, serial)
    if not baseline["ok"] or not baseline["path"]:
        return CommandResult(args=[], returncode=127, stdout="", stderr="phone baseline script not found")
    baseline_command = (
        "export MYT_AGENT_STATE_DIR=/data/local/tmp/myt-agent-state; "
        "export MYT_PHONE_CONTENT_TIMEOUT_SECONDS=8; "
        "export MYT_PHONE_FRAMEWORK_CMD_TIMEOUT_SECONDS=8; "
        "export MYT_PHONE_MEDIA_SCAN_TIMEOUT_SECONDS=12; "
        f"/system/bin/sh {shlex.quote(baseline['path'])} once"
    )
    command = f"su -c {shlex.quote(baseline_command)}" if use_su else baseline_command
    return adb_shell(adb_bin, serial, command, timeout=timeout)


def parse_phone_surface_probe(text: str) -> dict[str, Any]:
    values: dict[str, int] = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        try:
            values[key] = int(value)
        except ValueError:
            values[key] = 0
    missing_dirs = [name for name in ("camera_dir", "screenshots_dir") if values.get(name, 0) != 1]
    low = {
        name: {"observed": values.get(name, 0), "expected_min": minimum}
        for name, minimum in PHONE_SURFACE_MINIMUMS.items()
        if values.get(name, 0) < minimum
    }
    return {
        "ok": not missing_dirs and not low,
        "missing_dirs": missing_dirs,
        "low": low,
        "values": values,
        "raw_tail": (text or "")[-2000:],
    }


def probe_phone_surface(adb_bin: str, serial: str) -> dict[str, Any]:
    probe = adb_shell(
        adb_bin,
        serial,
        "echo camera_dir=$(if [ -d /sdcard/DCIM/Camera ]; then echo 1; else echo 0; fi); "
        "echo screenshots_dir=$(if [ -d /sdcard/Pictures/Screenshots ]; then echo 1; else echo 0; fi); "
        "echo contacts=$(content query --uri content://com.android.contacts/contacts 2>/dev/null | grep -c '^Row:'); "
        "echo sms=$(content query --uri content://sms 2>/dev/null | grep -c '^Row:'); "
        "echo call_log=$(content query --uri content://call_log/calls 2>/dev/null | grep -c '^Row:'); "
        "echo media_files=$(find /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Download -type f 2>/dev/null | wc -l); "
        "echo media_images=$(content query --uri content://media/external/images/media 2>/dev/null | grep -c '^Row:')",
        timeout=30,
    )
    parsed = parse_phone_surface_probe(probe.stdout or probe.stderr)
    return {"ok": bool(parsed["ok"]), "parsed": parsed, "command": probe.to_json(tail=2000)}


def wait_for_phone_surface(adb_bin: str, serial: str, timeout_seconds: int) -> dict[str, Any]:
    deadline = time.time() + timeout_seconds
    attempts = 0
    last: dict[str, Any] = {}
    while time.time() < deadline:
        attempts += 1
        last = probe_phone_surface(adb_bin, serial)
        if last.get("ok"):
            return {"ok": True, "attempts": attempts, "probe": last}
        time.sleep(3)
    return {"ok": False, "attempts": attempts, "probe": last}


def apply_host_profile(args: argparse.Namespace) -> dict[str, Any]:
    base = str(args.api_base_url or "").rstrip("/")
    if not base:
        return {"ok": True, "skipped": True, "reason": "api base empty"}
    fingerprint = {
        "lat": str(args.expected_location_lat),
        "lon": str(args.expected_location_lon),
        "country": args.country,
        "language": args.language,
        "timezone": args.timezone,
        "mcc": args.cell_mcc,
        "mnc": args.cell_mnc,
        "lac": args.cell_lac,
        "cid": args.cell_cid,
        "opercode": args.operator_code,
        "opername": args.operator_name,
        "operfullname": args.operator_name,
    }
    urls = [
        f"{base}/modifydev?cmd=7&{urlencode({'data': json.dumps(fingerprint, ensure_ascii=False)})}",
        f"{base}/modifydev?"
        + urlencode(
            {
                "cmd": "12",
                "language": args.language,
                "country": args.country,
                "lat": args.expected_location_lat,
                "lng": args.expected_location_lon,
            }
        ),
        f"{base}/modifydev?"
        + urlencode(
            {
                "cmd": "13",
                "language": args.language,
                "country": args.country,
                "lat": args.expected_location_lat,
                "lon": args.expected_location_lon,
                "lng": args.expected_location_lon,
            }
        ),
    ]
    results = [http_get(url, timeout=20) for url in urls]
    return {
        "ok": all(result.ok for result in results),
        "fingerprint": fingerprint,
        "results": [result.to_json(tail=1200) for result in results],
    }


def run_preflight(
    serial: str,
    *,
    require_xhs: bool,
    strict_reusable: bool,
    expected_lat: float | None = None,
    expected_lon: float | None = None,
    expected_radius_km: float = DEFAULT_RADIUS_KM,
    require_embedded: bool = False,
) -> CommandResult:
    cmd = [
        sys.executable,
        str(PROJECT_ROOT / "tools" / "xhs_android_env_preflight.py"),
        "--serial",
        serial,
        "--read-only",
        "--json",
    ]
    if require_xhs:
        cmd.append("--require-xhs")
    if strict_reusable:
        cmd.append("--strict-reusable")
        cmd.extend(
            [
                "--expected-location-lat",
                str(expected_lat),
                "--expected-location-lon",
                str(expected_lon),
                "--expected-location-radius-km",
                str(expected_radius_km),
            ]
        )
    if require_embedded:
        cmd.append("--require-runtime-fix-embedded")
        cmd.append("--require-phone-baseline-embedded")
    return run_cmd(cmd, timeout=120)


def parse_preflight(stdout: str) -> dict[str, Any]:
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "parse_error": str(exc), "raw_tail": stdout[-4000:]}
    return payload if isinstance(payload, dict) else {"ok": False, "parse_error": "preflight did not return an object"}


def failed_names(payload: dict[str, Any], *, required: bool | None = None) -> list[str]:
    names: list[str] = []
    for item in payload.get("checks", []):
        if item.get("ok"):
            continue
        if required is not None and bool(item.get("required")) != required:
            continue
        names.append(str(item.get("name") or ""))
    return names


def classify_failures(strict_preflight: dict[str, Any]) -> dict[str, Any]:
    required = set(failed_names(strict_preflight, required=True))
    warnings = set(failed_names(strict_preflight, required=False))
    return {
        "required": sorted(required),
        "warnings": sorted(warnings),
        "host_hal_required": sorted(required & HOST_HAL_REQUIRED_FAILURES),
        "image_runtime_required": sorted(required - HOST_HAL_REQUIRED_FAILURES),
        "proven_warning_only": sorted(warnings & PROVEN_WARNING_FAILURES),
    }


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the A16/25019 XHS reusable environment without claiming publish proof.")
    parser.add_argument("--serial", default=DEFAULT_SERIAL)
    parser.add_argument("--adb-bin", default=os.environ.get("ADB", "adb"))
    parser.add_argument("--api-base-url", default=DEFAULT_API_BASE)
    parser.add_argument("--out-dir")
    parser.add_argument("--require-xhs", action="store_true", default=True)
    parser.add_argument("--no-require-xhs", action="store_false", dest="require_xhs")
    parser.add_argument("--skip-runtime", action="store_true")
    parser.add_argument("--skip-bounded-xhs-repair", action="store_true")
    parser.add_argument("--apply-host-profile", action="store_true")
    parser.add_argument("--require-embedded", action="store_true")
    parser.add_argument("--no-su", action="store_true")
    parser.add_argument("--adb-timeout", type=int, default=90)
    parser.add_argument("--framework-timeout", type=int, default=120)
    parser.add_argument("--runtime-timeout", type=int, default=180)
    parser.add_argument("--phone-surface-wait-timeout", type=int, default=150)
    parser.add_argument("--settle-seconds", type=float, default=2.0)
    parser.add_argument("--expected-location-lat", type=float, default=DEFAULT_LAT)
    parser.add_argument("--expected-location-lon", type=float, default=DEFAULT_LON)
    parser.add_argument("--expected-location-radius-km", type=float, default=DEFAULT_RADIUS_KM)
    parser.add_argument("--country", default="CN")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--timezone", default="Asia/Shanghai")
    parser.add_argument("--cell-mcc", default="460")
    parser.add_argument("--cell-mnc", default="20")
    parser.add_argument("--cell-lac", default="43121")
    parser.add_argument("--cell-cid", default="183724901")
    parser.add_argument("--operator-code", default="46020")
    parser.add_argument("--operator-name", default="China Tietong")
    args = parser.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_OUT_ROOT / f"a16_25019_runner_{now_stamp()}"
    out_dir.mkdir(parents=True, exist_ok=True)

    steps: dict[str, Any] = {
        "serial": args.serial,
        "out_dir": str(out_dir),
        "require_xhs": args.require_xhs,
        "skip_runtime": args.skip_runtime,
        "apply_host_profile": args.apply_host_profile,
        "require_embedded": args.require_embedded,
        "validation_scope": "runtime-readiness-plus-deep-base-risk",
        "business_normal": "not_evaluated_by_runner",
        "publish_proven": "not_evaluated_by_runner",
    }

    adb_state = wait_for_adb(args.adb_bin, args.serial, args.adb_timeout)
    steps["adb"] = adb_state.to_json()
    if not adb_state.ok:
        write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "adb"})
        print(json.dumps({"ok": False, "stage": "adb", "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
        return 1

    framework = wait_for_framework(args.adb_bin, args.serial, args.framework_timeout)
    steps["framework"] = framework
    if not framework.get("ok"):
        write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "framework"})
        print(json.dumps({"ok": False, "stage": "framework", "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
        return 1

    if args.apply_host_profile:
        steps["host_profile"] = apply_host_profile(args)
        if args.settle_seconds > 0:
            time.sleep(args.settle_seconds)

    if not args.skip_runtime:
        runtime = run_a16_runtime_once(args.adb_bin, args.serial, use_su=not args.no_su, timeout=args.runtime_timeout)
        steps["runtime_once"] = runtime.to_json()
        write_text(out_dir / "runtime_once_stdout.txt", runtime.stdout)
        write_text(out_dir / "runtime_once_stderr.txt", runtime.stderr)
        baseline = run_phone_baseline_once(args.adb_bin, args.serial, use_su=not args.no_su, timeout=args.runtime_timeout)
        steps["phone_baseline_once"] = baseline.to_json()
        write_text(out_dir / "phone_baseline_once_stdout.txt", baseline.stdout)
        write_text(out_dir / "phone_baseline_once_stderr.txt", baseline.stderr)
        steps["phone_surface_wait"] = wait_for_phone_surface(
            args.adb_bin,
            args.serial,
            args.phone_surface_wait_timeout,
        )
        if args.require_xhs and not args.skip_bounded_xhs_repair:
            steps["bounded_xhs_repair"] = run_xhs_bounded_repair(args.adb_bin, args.serial, use_su=not args.no_su)
        if args.settle_seconds > 0:
            time.sleep(args.settle_seconds)

    default_result = run_preflight(
        args.serial,
        require_xhs=args.require_xhs,
        strict_reusable=False,
    )
    default_preflight = parse_preflight(default_result.stdout)
    write_text(out_dir / "preflight_runtime_readiness_stderr.txt", default_result.stderr)
    write_json(out_dir / "preflight_runtime_readiness.json", default_preflight)

    strict_result = run_preflight(
        args.serial,
        require_xhs=args.require_xhs,
        strict_reusable=True,
        expected_lat=args.expected_location_lat,
        expected_lon=args.expected_location_lon,
        expected_radius_km=args.expected_location_radius_km,
        require_embedded=args.require_embedded,
    )
    strict_preflight = parse_preflight(strict_result.stdout)
    write_text(out_dir / "preflight_strict_reusable_suzhou_stderr.txt", strict_result.stderr)
    write_json(out_dir / "preflight_strict_reusable_suzhou.json", strict_preflight)

    classification = classify_failures(strict_preflight)
    summary = {
        **steps,
        "ok": bool(default_preflight.get("ok")),
        "runtime_readiness_ok": bool(default_preflight.get("ok")),
        "strict_reusable_ok": bool(strict_preflight.get("ok")),
        "deep_base_clean": strict_preflight.get("deep_base_clean", bool(strict_preflight.get("ok"))),
        "default_preflight_returncode": default_result.returncode,
        "strict_preflight_returncode": strict_result.returncode,
        "runtime_required_failures": required_failures(default_preflight),
        "deep_base_required_failures": required_failures(strict_preflight),
        "classification": classification,
        "preflight_runtime_readiness_path": str(out_dir / "preflight_runtime_readiness.json"),
        "preflight_strict_reusable_path": str(out_dir / "preflight_strict_reusable_suzhou.json"),
    }
    write_json(out_dir / "runner_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if default_preflight.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
