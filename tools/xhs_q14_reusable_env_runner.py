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

from tools.xhs_android_env_preflight import (  # noqa: E402
    XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT,
    XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT,
    XHS_CONTEXT_REQUIRED_APP_OPS,
    XHS_CONTEXT_REQUIRED_PERMISSIONS,
    XHS_MEDIA_REQUIRED_APP_OPS,
    XHS_MEDIA_REQUIRED_PERMISSIONS,
    XHS_PACKAGE,
    XHS_PUBLISH_MEDIA_RESIDUES,
    XHS_PUSH_COMPONENTS,
)

DEFAULT_OUT_ROOT = PROJECT_ROOT / "run-logs" / "xhs-env-deep-preflight"
DEFAULT_SERIAL = "192.168.2.125:30000"
DEFAULT_LAT = 31.2989
DEFAULT_LON = 120.5853
DEFAULT_RADIUS_KM = 150.0
DEFAULT_API_BASE = "http://192.168.2.125:30001"
DEFAULT_CELL_MCC = "460"
DEFAULT_CELL_MNC = "02"
DEFAULT_CELL_LAC = "43121"
DEFAULT_CELL_CID = "183724901"
DEFAULT_OPERATOR_CODE = "46002"
DEFAULT_OPERATOR_NAME = "China Mobile"
RUNTIME_SCRIPT = "/dev/myt-v3-runtime/myt-v3-runtime-fix.sh"
PHONE_BASELINE_SCRIPT = "/dev/myt-v3-runtime/myt-phone-baseline.sh"
PREFLIGHT_SCRIPT = PROJECT_ROOT / "tools" / "xhs_android_env_preflight.py"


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


def run_cmd(args: list[str], *, timeout: int = 30, env: dict[str, str] | None = None) -> CommandResult:
    try:
        completed = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(PROJECT_ROOT),
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        timeout_message = f"timeout after {timeout}s"
        return CommandResult(
            args=args,
            returncode=124,
            stdout=str(stdout or ""),
            stderr=(str(stderr or "").strip() + "\n" + timeout_message).strip(),
        )
    return CommandResult(
        args=args,
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


def adb_args(adb_bin: str, serial: str, *parts: str) -> list[str]:
    return [adb_bin, "-s", serial, *parts]


def adb_shell(adb_bin: str, serial: str, command: str, *, timeout: int = 30) -> CommandResult:
    return run_cmd(adb_args(adb_bin, serial, "shell", command), timeout=timeout)


def http_get(url: str, *, timeout: int = 20) -> CommandResult:
    return run_cmd([sys.executable, "-c", "import sys, urllib.request; print(urllib.request.urlopen(sys.argv[1], timeout=int(sys.argv[2])).read().decode('utf-8', 'replace'))", url, str(timeout)], timeout=timeout + 5)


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
        settings = adb_shell(adb_bin, serial, "settings get global private_dns_mode >/dev/null 2>&1; echo $?", timeout=10)
        services = adb_shell(
            adb_bin,
            serial,
            "service check settings; service check package; service check activity; service check appops",
            timeout=15,
        )
        last_probe = {
            "boot_completed": boot.stdout.strip(),
            "settings_probe": settings.stdout.strip(),
            "services_tail": (services.stdout or services.stderr)[-1000:],
        }
        if boot.stdout.strip() == "1" and settings.stdout.strip().endswith("0") and "not found" not in services.stdout:
            return {"ok": True, "probe": last_probe}
        time.sleep(2)
    return {"ok": False, "probe": last_probe}


def verify_staged_runtime(adb_bin: str, serial: str) -> dict[str, Any]:
    probe = adb_shell(
        adb_bin,
        serial,
        (
            f"echo runtime=$(if [ -r {RUNTIME_SCRIPT} ]; then echo 1; else echo 0; fi); "
            f"echo phone_baseline=$(if [ -r {PHONE_BASELINE_SCRIPT} ]; then echo 1; else echo 0; fi); "
            "echo cpufreq_profile=$(getprop persist.myt.cpufreq_profile 2>/dev/null); "
            "echo cpufreq_whole_tree=$(getprop persist.myt.cpufreq_whole_tree 2>/dev/null)"
        ),
        timeout=20,
    )
    values: dict[str, str] = {}
    for line in probe.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return {"ok": values.get("runtime") == "1", "values": values, "probe": probe.to_json()}


def verify_q14_target(adb_bin: str, serial: str) -> dict[str, Any]:
    probe = adb_shell(
        adb_bin,
        serial,
        (
            "echo release=$(getprop ro.build.version.release 2>/dev/null); "
            "echo sdk=$(getprop ro.build.version.sdk 2>/dev/null); "
            "echo model=$(getprop ro.product.model 2>/dev/null); "
            "echo brand=$(getprop ro.product.brand 2>/dev/null); "
            "echo fingerprint=$(getprop ro.build.fingerprint 2>/dev/null)"
        ),
        timeout=20,
    )
    values: dict[str, str] = {}
    for line in probe.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    release = values.get("release", "")
    model = values.get("model", "")
    fingerprint = values.get("fingerprint", "")
    combined = " ".join([release, model, fingerprint]).lower()
    rejected_markers = ("25019pnf3c", "xuanyuan", ":16/", "android 16")
    reasons: list[str] = []
    if release != "14":
        reasons.append(f"release={release or 'unknown'}")
    if any(marker in combined for marker in rejected_markers):
        reasons.append("target looks like the previous A16/25019 route")
    return {
        "ok": probe.ok and not reasons,
        "values": values,
        "reason": "; ".join(reasons),
        "probe": probe.to_json(),
    }


def run_q14_runtime_once(adb_bin: str, serial: str, *, use_su: bool, timeout: int) -> CommandResult:
    runtime_command = (
        "setprop persist.myt.cpufreq_profile 0; "
        "setprop persist.myt.cpufreq_whole_tree 0; "
        "export MYT_DISABLE_CPUFREQ_WHOLE_TREE=1; "
        "export MYT_AGENT_STATE_DIR=/dev/myt-v3-runtime; "
        f"export MYT_PHONE_BASELINE_SCRIPT={PHONE_BASELINE_SCRIPT}; "
        f"export MYT_PHONE_BASELINE_SCRIPT_CANDIDATES={PHONE_BASELINE_SCRIPT}; "
        f"/system/bin/sh {RUNTIME_SCRIPT} once"
    )
    if use_su:
        command = f"su -c {shlex.quote(runtime_command)}"
    else:
        command = runtime_command
    return adb_shell(adb_bin, serial, command, timeout=timeout)


def run_bounded_shell(
    adb_bin: str,
    serial: str,
    command: str,
    *,
    use_su: bool,
    timeout: int,
) -> CommandResult:
    wrapped = f"su -c {shlex.quote(command)}" if use_su else command
    return adb_shell(adb_bin, serial, wrapped, timeout=timeout)


def run_xhs_bounded_repair(
    adb_bin: str,
    serial: str,
    *,
    use_su: bool,
    require_xhs: bool = False,
    allow_app_mutations: bool = False,
) -> dict[str, Any]:
    package_probe = adb_shell(adb_bin, serial, f"pm path {XHS_PACKAGE} 2>&1", timeout=20)
    if not package_probe.stdout.startswith("package:"):
        return {
            "ok": not require_xhs,
            "skipped": True,
            "reason": "xhs package not installed",
            "package_probe": package_probe.to_json(),
            "steps": [],
        }

    if not allow_app_mutations:
        return {
            "ok": True,
            "skipped": True,
            "reason": "xhs state mutations require explicit opt-in",
            "package_probe": package_probe.to_json(),
            "steps": [],
        }

    def q(value: str) -> str:
        return shlex.quote(value)

    component_targets = " ".join(q(f"{XHS_PACKAGE}/{component}") for component in sorted(XHS_PUSH_COMPONENTS))
    media_permissions = " ".join(q(permission) for permission in XHS_MEDIA_REQUIRED_PERMISSIONS)
    context_permissions = " ".join(
        q(permission)
        for permission in XHS_CONTEXT_REQUIRED_PERMISSIONS + XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT
    )
    media_appops = " ".join(q(op) for op in XHS_MEDIA_REQUIRED_APP_OPS)
    context_appops = " ".join(q(op) for op in XHS_CONTEXT_REQUIRED_APP_OPS + XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT)
    residues = " ".join(q(path) for path in XHS_PUBLISH_MEDIA_RESIDUES)

    repair_steps: list[tuple[str, str, int]] = [
        (
            "safe_props",
            (
                "setprop persist.myt.cpufreq_profile 0; "
                "setprop persist.myt.cpufreq_whole_tree 0; "
                "setprop persist.myt.xhs_component_baseline 1; "
                "setprop persist.myt.xhs_media_access_baseline 1; "
                "setprop persist.myt.xhs_context_access_baseline 1; "
                "setprop persist.myt.xhs_media_residue_cleanup 1; "
                "setprop persist.myt.xhs_push_port_guard 1"
            ),
            20,
        ),
        (
            "grant_runtime_permissions",
            (
                f"for permission in {media_permissions} {context_permissions}; do "
                f"pm grant {q(XHS_PACKAGE)} \"$permission\" >/dev/null 2>&1 || true; "
                "done"
            ),
            45,
        ),
        (
            "allow_appops",
            (
                f"for op in {media_appops} {context_appops}; do "
                f"appops set {q(XHS_PACKAGE)} \"$op\" allow >/dev/null 2>&1 || true; "
                "done"
            ),
            60,
        ),
        (
            "default_push_components",
            (
                f"for component in {component_targets}; do "
                "cmd package default-state --user 0 \"$component\" >/dev/null 2>&1 "
                "|| pm default-state --user 0 \"$component\" >/dev/null 2>&1 "
                "|| true; "
                "done"
            ),
            60,
        ),
        (
            "cleanup_publish_residue",
            (
                f"rm -f {residues} >/dev/null 2>&1 || true; "
                "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                "-d file:///storage/emulated/0/Download >/dev/null 2>&1 || true"
            ),
            20,
        ),
        (
            "guard_push_ports",
            (
                f"uid=$(cmd package list packages -U {q(XHS_PACKAGE)} 2>/dev/null "
                "| sed -n 's/.*uid://p' | head -n 1); "
                "case \"$uid\" in ''|*[!0-9]*) exit 0;; esac; "
                "for ipt in /system/bin/iptables /system/bin/ip6tables; do "
                "[ -x \"$ipt\" ] || continue; "
                "$ipt -C OUTPUT -p tcp -m owner --uid-owner \"$uid\" "
                "-m multiport --dports 5226,7004 -j REJECT --reject-with tcp-reset >/dev/null 2>&1 "
                "|| $ipt -I OUTPUT 1 -p tcp -m owner --uid-owner \"$uid\" "
                "-m multiport --dports 5226,7004 -j REJECT --reject-with tcp-reset >/dev/null 2>&1 "
                "|| true; "
                "done; "
                f"for pid in $(pidof {q(XHS_PACKAGE + ':pushservice')} 2>/dev/null); do "
                "kill -9 \"$pid\" >/dev/null 2>&1 || true; "
                "done"
            ),
            35,
        ),
    ]

    results: list[dict[str, Any]] = []
    ok = True
    for name, command, timeout in repair_steps:
        result = run_bounded_shell(adb_bin, serial, command, use_su=use_su, timeout=timeout)
        results.append({"name": name, **result.to_json(tail=1200)})
        ok = ok and result.ok
    return {"ok": ok, "skipped": False, "package_probe": package_probe.to_json(), "steps": results}


def build_fingerprint(args: argparse.Namespace) -> dict[str, str]:
    return {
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


def apply_q14_fingerprint(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    fingerprint = build_fingerprint(args)
    write_json(out_dir / "q14_fingerprint.json", fingerprint)

    base = str(args.api_base_url or "").rstrip("/")
    cmd7_url = f"{base}/modifydev?cmd=7&{urlencode({'data': json.dumps(fingerprint, ensure_ascii=False)})}"
    cmd12_url = (
        f"{base}/modifydev?"
        + urlencode(
            {
                "cmd": "12",
                "language": args.language,
                "country": args.country,
                "lat": args.expected_location_lat,
                "lng": args.expected_location_lon,
            }
        )
    )
    cmd13_url = (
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
        )
    )
    cmd7 = http_get(cmd7_url, timeout=20)
    cmd12 = http_get(cmd12_url, timeout=20)
    cmd13 = http_get(cmd13_url, timeout=20)
    return {
        "fingerprint": fingerprint,
        "cmd7": cmd7.to_json(),
        "cmd12": cmd12.to_json(),
        "cmd13": cmd13.to_json(),
        "ok": cmd7.ok and cmd12.ok and cmd13.ok,
    }


def collect_runtime_logs(adb_bin: str, serial: str) -> CommandResult:
    return adb_shell(
        adb_bin,
        serial,
        (
            "cat /dev/myt-v3-runtime/v3-runtime-fix.log "
            "/dev/myt-v3-runtime/q14-runtime-bootstrap-once.log "
            "/dev/myt-v3-runtime/q14-runtime-bootstrap-supervise.log "
            "/dev/myt-v3-runtime/runtime-fix-supervise.log "
            "/data/local/tmp/myt-agent-state/phone-baseline.log "
            "2>/dev/null | tail -n 260 || true"
        ),
        timeout=25,
    )


def run_preflight(
    serial: str,
    *,
    require_xhs: bool,
    expected_lat: float,
    expected_lon: float,
    expected_radius_km: float,
) -> CommandResult:
    cmd = [
        sys.executable,
        str(PREFLIGHT_SCRIPT),
        "--serial",
        serial,
        "--read-only",
        "--strict-reusable",
        "--require-q14-identity",
        "--expected-location-lat",
        str(expected_lat),
        "--expected-location-lon",
        str(expected_lon),
        "--expected-location-radius-km",
        str(expected_radius_km),
        "--json",
    ]
    if require_xhs:
        cmd.append("--require-xhs")
    return run_cmd(cmd, timeout=120)


def parse_preflight(stdout: str) -> dict[str, Any]:
    try:
        payload = json.loads(stdout)
    except Exception:
        return {"ok": False, "parse_error": True, "checks": [], "stdout_tail": stdout[-4000:]}
    if not isinstance(payload, dict):
        return {"ok": False, "parse_error": True, "checks": [], "stdout_tail": stdout[-4000:]}
    return payload


def required_failures(preflight: dict[str, Any]) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for item in preflight.get("checks") or []:
        if item.get("ok") or not item.get("required", True):
            continue
        failures.append(
            {
                "name": item.get("name"),
                "detail": item.get("detail"),
                "value": item.get("value"),
            }
        )
    return failures


def build_runner_summary(
    steps: dict[str, Any],
    *,
    preflight: dict[str, Any],
    preflight_returncode: int,
    failures: list[dict[str, Any]],
    preflight_path: Path,
) -> dict[str, Any]:
    return {
        **steps,
        "ok": bool(preflight.get("ok")),
        "runner_ok": preflight_returncode in {0, 1, 2} and not preflight.get("parse_error"),
        "strict_reusable_ok": bool(preflight.get("ok")),
        "deep_base_clean": preflight.get("deep_base_clean", bool(preflight.get("ok"))),
        "validation_scope": preflight.get("validation_scope", "deep-base-risk"),
        "business_normal": "not_evaluated_by_runner",
        "publish_proven": "not_evaluated_by_runner",
        "stage": "preflight",
        "preflight_returncode": preflight_returncode,
        "required_failures": failures,
        "deep_base_required_failures": failures,
        "preflight_path": str(preflight_path),
    }


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_xhs_state_safety_defaults(args: argparse.Namespace) -> bool:
    """默认保护已安装的小红书状态，避免修复器在预检时改权限或设备字段。"""
    if not args.require_xhs or args.allow_xhs_state_repair:
        return False
    args.skip_runtime = True
    args.skip_bounded_xhs_repair = True
    args.skip_fingerprint = True
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the Q14 shell-equivalent runtime repair and save strict reusable preflight evidence."
    )
    parser.add_argument("--serial", default=DEFAULT_SERIAL, help=f"ADB serial, default {DEFAULT_SERIAL}")
    parser.add_argument("--adb-bin", default=os.environ.get("ADB", "adb"), help="ADB executable")
    parser.add_argument("--out-dir", help="Evidence directory. Defaults to a timestamped run-log directory.")
    parser.add_argument("--require-xhs", action="store_true", help="Require com.xingin.xhs during preflight")
    parser.add_argument("--skip-runtime", action="store_true", help="Only run the strict reusable preflight")
    parser.add_argument("--skip-bounded-xhs-repair", action="store_true", help="Skip host-side bounded XHS baseline repair")
    parser.add_argument("--skip-fingerprint", action="store_true", help="Skip Q14 cmd=7 cell/location fingerprint repair")
    parser.add_argument(
        "--allow-xhs-state-repair",
        action="store_true",
        help="Explicitly allow permission, component, push-rule, and device-field mutations",
    )
    parser.add_argument("--api-base-url", default=DEFAULT_API_BASE, help=f"Cloud API base URL, default {DEFAULT_API_BASE}")
    parser.add_argument("--no-su", action="store_true", help="Run the staged script without su -c")
    parser.add_argument("--adb-timeout", type=int, default=90)
    parser.add_argument("--framework-timeout", type=int, default=120)
    parser.add_argument("--runtime-timeout", type=int, default=180)
    parser.add_argument("--settle-seconds", type=float, default=2.0)
    parser.add_argument("--expected-location-lat", type=float, default=DEFAULT_LAT)
    parser.add_argument("--expected-location-lon", type=float, default=DEFAULT_LON)
    parser.add_argument("--expected-location-radius-km", type=float, default=DEFAULT_RADIUS_KM)
    parser.add_argument("--country", default="CN")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--timezone", default="Asia/Shanghai")
    parser.add_argument("--cell-mcc", default=DEFAULT_CELL_MCC)
    parser.add_argument("--cell-mnc", default=DEFAULT_CELL_MNC)
    parser.add_argument("--cell-lac", default=DEFAULT_CELL_LAC)
    parser.add_argument("--cell-cid", default=DEFAULT_CELL_CID)
    parser.add_argument("--operator-code", default=DEFAULT_OPERATOR_CODE)
    parser.add_argument("--operator-name", default=DEFAULT_OPERATOR_NAME)
    args = parser.parse_args()
    requested_mutation_flags = {
        "skip_runtime": args.skip_runtime,
        "skip_bounded_xhs_repair": args.skip_bounded_xhs_repair,
        "skip_fingerprint": args.skip_fingerprint,
    }
    xhs_state_protected = apply_xhs_state_safety_defaults(args)

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_OUT_ROOT / f"q14_ready_runner_{now_stamp()}"
    out_dir.mkdir(parents=True, exist_ok=True)

    steps: dict[str, Any] = {
        "serial": args.serial,
        "out_dir": str(out_dir),
        "require_xhs": args.require_xhs,
        "allow_xhs_state_repair": args.allow_xhs_state_repair,
        "xhs_state_protected": xhs_state_protected,
        "requested_mutation_flags": requested_mutation_flags,
        "skip_runtime": args.skip_runtime,
        "skip_bounded_xhs_repair": args.skip_bounded_xhs_repair,
        "skip_fingerprint": args.skip_fingerprint,
        "api_base_url": args.api_base_url,
        "expected_location": {
            "lat": args.expected_location_lat,
            "lon": args.expected_location_lon,
            "radius_km": args.expected_location_radius_km,
        },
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

    q14_target = verify_q14_target(args.adb_bin, args.serial)
    steps["q14_target"] = q14_target
    if not q14_target["ok"]:
        write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "q14_target"})
        print(
            json.dumps(
                {
                    "ok": False,
                    "stage": "q14_target",
                    "reason": q14_target.get("reason"),
                    "values": q14_target.get("values"),
                    "out_dir": str(out_dir),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    staged = verify_staged_runtime(args.adb_bin, args.serial)
    steps["staged_runtime"] = staged
    if not args.skip_runtime and not staged["ok"]:
        write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "staged_runtime"})
        print(json.dumps({"ok": False, "stage": "staged_runtime", "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
        return 1

    if not args.skip_runtime:
        runtime = run_q14_runtime_once(
            args.adb_bin,
            args.serial,
            use_su=not args.no_su,
            timeout=args.runtime_timeout,
        )
        steps["runtime_once"] = runtime.to_json()
        write_text(out_dir / "runtime_once_stdout.txt", runtime.stdout)
        write_text(out_dir / "runtime_once_stderr.txt", runtime.stderr)
        if not runtime.ok:
            if args.require_xhs and not args.skip_bounded_xhs_repair:
                bounded = run_xhs_bounded_repair(
                    args.adb_bin,
                    args.serial,
                    use_su=not args.no_su,
                    require_xhs=args.require_xhs,
                    allow_app_mutations=args.allow_xhs_state_repair,
                )
                steps["bounded_xhs_repair_after_runtime_failure"] = bounded
                if not bounded.get("ok"):
                    write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "runtime_once"})
                    print(json.dumps({"ok": False, "stage": "runtime_once", "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
                    return 1
            else:
                write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "runtime_once"})
                print(json.dumps({"ok": False, "stage": "runtime_once", "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
                return 1
        elif args.require_xhs and not args.skip_bounded_xhs_repair:
            steps["bounded_xhs_repair"] = run_xhs_bounded_repair(
                args.adb_bin,
                args.serial,
                use_su=not args.no_su,
                require_xhs=args.require_xhs,
                allow_app_mutations=args.allow_xhs_state_repair,
            )
        if args.settle_seconds > 0:
            time.sleep(args.settle_seconds)

    if not args.skip_fingerprint:
        fingerprint = apply_q14_fingerprint(args, out_dir)
        steps["q14_fingerprint"] = fingerprint
        if not fingerprint["ok"]:
            write_json(out_dir / "runner_summary.json", {**steps, "ok": False, "stage": "q14_fingerprint"})
            print(json.dumps({"ok": False, "stage": "q14_fingerprint", "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
            return 1
        if args.settle_seconds > 0:
            time.sleep(args.settle_seconds)

    runtime_logs = collect_runtime_logs(args.adb_bin, args.serial)
    steps["runtime_logs"] = runtime_logs.to_json(tail=1200)
    write_text(out_dir / "runtime_logs_tail.txt", runtime_logs.stdout or runtime_logs.stderr)

    preflight_result = run_preflight(
        args.serial,
        require_xhs=args.require_xhs,
        expected_lat=args.expected_location_lat,
        expected_lon=args.expected_location_lon,
        expected_radius_km=args.expected_location_radius_km,
    )
    preflight = parse_preflight(preflight_result.stdout)
    failures = required_failures(preflight)
    write_text(out_dir / "preflight_stderr.txt", preflight_result.stderr)
    write_json(out_dir / "preflight_strict_reusable_suzhou.json", preflight)

    summary = build_runner_summary(
        steps,
        preflight=preflight,
        preflight_returncode=preflight_result.returncode,
        failures=failures,
        preflight_path=out_dir / "preflight_strict_reusable_suzhou.json",
    )
    write_json(out_dir / "runner_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if preflight.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
