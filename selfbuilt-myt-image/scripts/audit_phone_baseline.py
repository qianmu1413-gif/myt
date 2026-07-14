#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests


DEFAULT_ADB = "/opt/homebrew/bin/adb"


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    value: Any = None


def run_cmd(args: list[str], *, timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def adb_shell(adb: str, serial: str, command: str, *, timeout: int = 20) -> tuple[int, str, str]:
    result = run_cmd([adb, "-s", serial, "shell", command], timeout=timeout)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def safe_int(value: str, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def parse_ints(text: str) -> list[int]:
    values: list[int] = []
    for token in text.replace(":", " ").replace("=", " ").split():
        try:
            values.append(int(token))
        except ValueError:
            continue
    return values


def missing_tokens(text: str, required: list[str]) -> list[str]:
    return [token for token in required if token not in text]


def has_any_token(text: str, candidates: list[str]) -> bool:
    return any(token in text for token in candidates)


def service_names(text: str) -> set[str]:
    names: set[str] = set()
    for line in text.splitlines():
        _, _, rest = line.partition("\t")
        if not rest:
            rest = line
        name, sep, _ = rest.partition(":")
        if sep:
            names.add(name.strip())
    return names


def add_check(checks: list[Check], name: str, ok: bool, detail: str, value: Any = None) -> None:
    checks.append(Check(name=name, ok=ok, detail=detail, value=value))


def count_query(adb: str, serial: str, uri: str, *, timeout: int = 30) -> tuple[int, str]:
    command = f"content query --uri {uri} 2>/dev/null | grep -c '^Row:'"
    code, out, err = adb_shell(adb, serial, command, timeout=timeout)
    if code != 0:
        return 0, err or out
    return safe_int(out), out


def probe_agent(agent_url: str | None) -> Check | None:
    if not agent_url:
        return None
    try:
        response = requests.get(f"{agent_url.rstrip('/')}/health", timeout=5)
        response.raise_for_status()
        payload = response.json()
        ready = bool(payload.get("ready", True))
        return Check("agent_health", ready, "agent /health 可访问", payload)
    except Exception as exc:  # noqa: BLE001
        return Check("agent_health", False, f"agent /health 不可访问: {exc}")


def agent_shell(agent_url: str | None, command: str, *, timeout: int = 20) -> tuple[int, str]:
    if not agent_url:
        return 127, "agent_url not configured"
    try:
        response = requests.get(
            f"{agent_url.rstrip('/')}/modifydev",
            params={"cmd": "6", "cmdline": command},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            return int(data.get("code") or 0), str(data.get("stdout") or data.get("output") or "")
        return 0, json.dumps(payload, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return 127, str(exc)


def collect(adb: str, serial: str, agent_url: str | None = None) -> dict[str, Any]:
    checks: list[Check] = []

    agent_check = probe_agent(agent_url)
    if agent_check:
        checks.append(agent_check)

    code, out, err = adb_shell(adb, serial, "getprop sys.boot_completed")
    add_check(checks, "boot_completed", code == 0 and out == "1", out or err, out)

    code, out, err = adb_shell(adb, serial, "getprop ro.build.version.release")
    add_check(checks, "android_version", code == 0 and bool(out), out or err, out)

    code, out, err = adb_shell(
        adb,
        serial,
        "printf 'model='; getprop ro.product.model; printf 'hardware='; getprop ro.hardware; printf 'boot_hardware='; getprop ro.boot.hardware",
    )
    hardware_ok = code == 0 and "model=" in out and "hardware=" in out
    add_check(checks, "device_props", hardware_ok, out or err, out)

    hardware_identity_ok = hardware_ok and "redroid" not in out.lower()
    add_check(
        checks,
        "hardware_identity",
        hardware_identity_ok,
        out or err or "hardware props unavailable",
        out,
    )

    code, out, err = adb_shell(adb, serial, "date '+%Y-%m-%d %H:%M:%S %Z'; settings get global ntp_server")
    add_check(checks, "time_config", code == 0 and bool(out), out or err, out)

    code, out, err = adb_shell(
        adb,
        serial,
        "ip route get 223.5.5.5 2>/dev/null | head -1; settings get global captive_portal_http_url",
    )
    add_check(checks, "route_and_probe_config", code == 0 and "223.5.5.5" in out, out or err, out)

    storage_command = "for d in /data/media/0 /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Download /mnt/user/0 /mnt/runtime/default; do [ -d \"$d\" ] && echo ok:$d || echo missing:$d; done"
    code, out = agent_shell(agent_url, storage_command)
    err = ""
    if code != 0:
        code, out, err = adb_shell(adb, serial, storage_command)
    missing = [line for line in out.splitlines() if line.startswith("missing:")]
    add_check(checks, "storage_dirs", code == 0 and not missing, out or err, out)

    contacts, detail = count_query(adb, serial, "content://com.android.contacts/contacts")
    add_check(checks, "contacts_provider", contacts >= 5, f"{contacts} contacts", contacts)

    sms, detail = count_query(adb, serial, "content://sms")
    add_check(checks, "sms_provider", sms >= 3, f"{sms} sms rows", sms)

    calls, detail = count_query(adb, serial, "content://call_log/calls")
    add_check(checks, "call_log_provider", calls >= 5, f"{calls} call rows", calls)

    code, out, err = adb_shell(
        adb,
        serial,
        "find /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Download -type f 2>/dev/null | wc -l",
    )
    media_files = safe_int(out)
    add_check(checks, "media_files", code == 0 and media_files >= 8, f"{media_files} files", media_files)

    images, detail = count_query(adb, serial, "content://media/external/images/media")
    add_check(checks, "media_provider_images", images >= 3, f"{images} image rows", images)

    code, out, err = adb_shell(
        adb,
        serial,
        "dumpsys usagestats 2>/dev/null | grep -E 'type=|package=' | head -40 | wc -l",
        timeout=30,
    )
    usage_events = safe_int(out)
    add_check(checks, "usage_stats_events", code == 0 and usage_events >= 3, f"{usage_events} recent lines", usage_events)

    code, out, err = adb_shell(
        adb,
        serial,
        "service check SurfaceFlinger; service check package; service check activity; service check window; service check input",
    )
    services_ok = code == 0 and "not found" not in out.lower() and out.count("found") >= 5
    add_check(checks, "core_android_services", services_ok, out or err, out)

    code, out, err = adb_shell(
        adb,
        serial,
        "service list",
        timeout=30,
    )
    services = service_names(out)
    required_telephony = {
        "phone",
        "isms",
        "isub",
        "iphonesubinfo",
        "carrier_config",
        "telephony.registry",
    }
    missing_telephony = sorted(required_telephony - services)
    add_check(
        checks,
        "telephony_services",
        code == 0 and not missing_telephony,
        out or err or f"missing: {', '.join(missing_telephony)}",
        {"missing": missing_telephony, "services": out},
    )

    required_radio_hal = [
        "android.hardware.radio.config",
        "android.hardware.radio.data",
        "android.hardware.radio.messaging",
        "android.hardware.radio.modem",
        "android.hardware.radio.network",
        "android.hardware.radio.sim",
        "android.hardware.radio.voice",
    ]
    missing_radio = missing_tokens(out, required_radio_hal)
    add_check(
        checks,
        "radio_hal_services",
        code == 0 and not missing_radio,
        out or err or f"missing: {', '.join(missing_radio)}",
        {"missing": missing_radio, "services": out},
    )

    code, out, err = adb_shell(
        adb,
        serial,
        "dumpsys telephony.registry 2>/dev/null | grep -E 'mDefaultPhoneId|mVoiceRegState|mDataRegState|availableServices|mOperatorAlphaLongRaw|mSignalStrength' | head -120",
        timeout=30,
    )
    default_phone_ok = "mDefaultPhoneId=-1" not in out and "mDefaultPhoneId=" in out
    in_service_ok = "IN_SERVICE" in out and has_any_token(out, ["VOICE,SMS", "VOICE, SMS", "SMS"])
    add_check(
        checks,
        "telephony_service_state",
        code == 0 and default_phone_ok and in_service_ok,
        out or err or "no usable telephony service state",
        out,
    )

    code, out, err = adb_shell(
        adb,
        serial,
        "for f in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq /sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq; do v=$(cat \"$f\" 2>/dev/null); case \"$v\" in [1-9]*) echo \"$f=$v\";; esac; done | head -32",
    )
    cpufreq_values = [value for value in parse_ints(out) if value > 0]
    add_check(
        checks,
        "cpufreq_status",
        code == 0 and bool(cpufreq_values),
        out or err or "no readable cpufreq frequency files",
        cpufreq_values,
    )

    code, out, err = adb_shell(
        adb,
        serial,
        "for f in /sys/class/thermal/thermal_zone*/temp; do [ -f \"$f\" ] && echo \"$f=$(cat \"$f\" 2>/dev/null)\"; done | head -32",
    )
    thermal_values = parse_ints(out)
    thermal_ok = bool(thermal_values) and all(-100000 < value < 200000 for value in thermal_values)
    add_check(checks, "thermal_status", code == 0 and thermal_ok, out or err or "no thermal temp files", thermal_values)

    code, out, err = adb_shell(
        adb,
        serial,
        "dumpsys ethernet 2>/dev/null | grep -m1 'DNS servers:'",
        timeout=30,
    )
    ethernet_dns_ok = code == 0 and "223.5.5.5" in out and "8.8.8.8" not in out
    add_check(checks, "ethernet_dns", ethernet_dns_ok, out or err or "no ethernet dns output", out)

    code, out, err = adb_shell(
        adb,
        serial,
        "dumpsys connectivity 2>/dev/null | grep -Ei 'VALIDATED|PARTIAL_CONNECTIVITY|DnsAddresses' | head -30",
        timeout=30,
    )
    network_ok = code == 0 and "VALIDATED" in out and "PARTIAL_CONNECTIVITY" not in out
    add_check(checks, "connectivity_validated", network_ok, out or err or "no connectivity output", out)

    mobile_default_ok = (
        code == 0
        and "MOBILE[LTE]" in out
        and "Transports: CELLULAR" in out
        and "InterfaceName: rmnet0" in out
        and "VALIDATED" in out
        and "PARTIAL_CONNECTIVITY" not in out
    )
    add_check(
        checks,
        "mobile_default_network",
        mobile_default_ok,
        out or err or "default network is not validated LTE/rmnet0",
        out,
    )

    passed = sum(1 for item in checks if item.ok)
    failed = len(checks) - passed
    return {
        "serial": serial,
        "passed": passed,
        "failed": failed,
        "checks": [item.__dict__ for item in checks],
    }


def print_human(report: dict[str, Any]) -> None:
    print(f"设备: {report['serial']}")
    print(f"通过: {report['passed']} / 失败: {report['failed']}")
    for item in report["checks"]:
        mark = "PASS" if item["ok"] else "FAIL"
        print(f"[{mark}] {item['name']}: {item['detail']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="检查自建镜像的本地 Android 手机基础环境")
    parser.add_argument("--serial", required=True, help="ADB 设备，例如 192.168.2.156:30000")
    parser.add_argument("--adb", default=DEFAULT_ADB if Path(DEFAULT_ADB).exists() else "adb")
    parser.add_argument("--agent-url", default="", help="可选，例如 http://192.168.2.156:30001")
    parser.add_argument("--connect", action="store_true", help="先执行 adb connect")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.connect:
        run_cmd([args.adb, "connect", args.serial], timeout=15)
        time.sleep(1)
    report = collect(args.adb, args.serial, args.agent_url or None)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human(report)
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
