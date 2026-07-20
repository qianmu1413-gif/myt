#!/usr/bin/env python3
"""Validate the R48 Android runtime contract without running business apps."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit


STATUSES = {"Passed", "Failed", "Unknown"}
CONTINUITY_SECONDS = 180
CONTINUITY_INTERVAL_SECONDS = 5
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
LOCAL_ADB_PATTERN = re.compile(r"^(?:127\.0\.0\.1|localhost):([0-9]{1,5})$")
# The factory already depends on this China-reachable, digest-addressed registry.
DEFAULT_CONNECTIVITY_ENDPOINT = "https://docker.cnb.cool/v2/"


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def run(command: list[str], timeout: int = 30) -> dict[str, object]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "command": command,
            "returncode": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        return {
            "command": command,
            "returncode": None,
            "stdout": "",
            "stderr": str(error),
        }


def adb(adb_bin: str, serial: str, *arguments: str, timeout: int = 30) -> dict[str, object]:
    return run([adb_bin, "-s", serial, *arguments], timeout=timeout)


def shell(adb_bin: str, serial: str, command: str, timeout: int = 30) -> dict[str, object]:
    return adb(adb_bin, serial, "shell", command, timeout=timeout)


def status(value: str, **details: object) -> dict[str, object]:
    if value not in STATUSES:
        raise ValueError(f"invalid runtime Gate status: {value}")
    return {"status": value, **details}


def command_ok(capture: dict[str, object]) -> bool:
    return capture.get("returncode") == 0


def output(capture: dict[str, object]) -> str:
    return str(capture.get("stdout", ""))


def selected_evidence(
    capture: dict[str, object], patterns: tuple[str, ...] = (), limit: int = 80
) -> dict[str, object]:
    raw = output(capture)
    lines = raw.splitlines()
    if patterns:
        expressions = tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)
        lines = [line for line in lines if any(item.search(line) for item in expressions)]
    return {
        "returncode": capture.get("returncode"),
        "stdout_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "stdout_bytes": len(raw.encode()),
        "selected_lines": lines[:limit],
        "stderr": str(capture.get("stderr", ""))[:2000],
    }


def parse_selected_properties(text: str) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\[([^]]+)\]=\[(.*)\]", line.strip())
        if match:
            properties[match.group(1)] = match.group(2)
    return properties


def parse_connectivity_endpoint(endpoint: str) -> tuple[str, int]:
    try:
        parsed = urlsplit(endpoint)
        parsed_port = parsed.port
    except ValueError as error:
        raise ValueError(f"invalid connectivity endpoint: {error}") from error
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("connectivity endpoint must be an absolute HTTPS URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("connectivity endpoint must not contain credentials")
    if parsed.query:
        raise ValueError("connectivity endpoint must not contain a query")
    if parsed.fragment:
        raise ValueError("connectivity endpoint must not contain a fragment")
    port = 443 if parsed_port is None else parsed_port
    if not 1 <= port <= 65535:
        raise ValueError("connectivity endpoint port must be between 1 and 65535")
    return parsed.hostname, port


def monitor_adb(
    adb_bin: str,
    serial: str,
    duration_seconds: int = CONTINUITY_SECONDS,
    interval_seconds: int = CONTINUITY_INTERVAL_SECONDS,
    runner: Callable[[list[str], int], dict[str, object]] = run,
    monotonic: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    started = monotonic()
    samples: list[dict[str, object]] = []
    while True:
        capture = runner([adb_bin, "-s", serial, "get-state"], 10)
        state_value = output(capture).strip()
        samples.append(
            {
                "elapsed_seconds": round(monotonic() - started, 3),
                "state": state_value,
                "returncode": capture.get("returncode"),
            }
        )
        elapsed = monotonic() - started
        if elapsed >= duration_seconds:
            break
        sleeper(min(interval_seconds, duration_seconds - elapsed))
    failed = [item for item in samples if item["returncode"] != 0 or item["state"] != "device"]
    return status(
        "Failed" if failed else "Passed",
        required_seconds=duration_seconds,
        observed_seconds=round(monotonic() - started, 3),
        interval_seconds=interval_seconds,
        sample_count=len(samples),
        failed_samples=failed,
        samples=samples,
    )


def inspect_artifact_binding(
    serial: str, expected_digest: str, docker_bin: str
) -> dict[str, object]:
    match = LOCAL_ADB_PATTERN.fullmatch(serial)
    if not match:
        return status(
            "Unknown",
            reason="ADB serial is not a local TCP mapping; runtime digest cannot be bound read-only",
            expected_digest=expected_digest,
        )
    port = int(match.group(1))
    if port > 65535:
        return status("Failed", reason="ADB serial port is invalid", expected_digest=expected_digest)
    listed = run([docker_bin, "ps", "-q"], timeout=20)
    if not command_ok(listed):
        return status(
            "Unknown",
            reason="Docker runtime inspection is unavailable",
            expected_digest=expected_digest,
            evidence=selected_evidence(listed),
        )
    ids = [item for item in output(listed).splitlines() if item.strip()]
    if not ids:
        return status("Unknown", reason="No running container matches the ADB endpoint")
    inspected = run([docker_bin, "inspect", *ids], timeout=30)
    if not command_ok(inspected):
        return status("Unknown", reason="Docker container inspection failed")
    try:
        containers = json.loads(output(inspected))
    except json.JSONDecodeError:
        return status("Unknown", reason="Docker inspection returned invalid JSON")
    matches: list[dict[str, str]] = []
    for container in containers:
        bindings = container.get("NetworkSettings", {}).get("Ports", {}).get("5555/tcp") or []
        if not any(str(binding.get("HostPort")) == str(port) for binding in bindings):
            continue
        matches.append(
            {
                "container_id": str(container.get("Id", ""))[:12],
                "container_name": str(container.get("Name", "")).lstrip("/"),
                "image_ref": str(container.get("Config", {}).get("Image", "")),
            }
        )
    if len(matches) != 1:
        return status(
            "Unknown",
            reason="ADB endpoint did not map to exactly one running container",
            matches=matches,
        )
    observed = matches[0]
    if not observed["image_ref"].endswith("@" + expected_digest):
        return status(
            "Failed",
            reason="Runtime image reference does not match expected digest",
            expected_digest=expected_digest,
            observed=observed,
        )
    return status("Passed", expected_digest=expected_digest, observed=observed)


def capture_runtime(
    adb_bin: str,
    serial: str,
    connectivity_endpoint: str = DEFAULT_CONNECTIVITY_ENDPOINT,
) -> dict[str, dict[str, object]]:
    connectivity_host, connectivity_port = parse_connectivity_endpoint(
        connectivity_endpoint
    )
    quoted_host = shlex.quote(connectivity_host)
    property_keys = (
        "sys.boot_completed",
        "ro.build.version.release",
        "ro.build.version.sdk",
        "gsm.operator.numeric",
        "gsm.operator.alpha",
        "gsm.operator.iso-country",
        "gsm.sim.operator.numeric",
        "gsm.sim.operator.alpha",
        "gsm.sim.operator.iso-country",
        "gsm.sim.state",
        "persist.sys.timezone",
    )
    property_command = "; ".join(
        f'printf "[{key}]=[%s]\\n" "$(getprop {key})"' for key in property_keys
    )
    commands = {
        "properties": property_command,
        "framework_services": (
            "service check activity; service check package; "
            "service check telephony.registry; service check connectivity"
        ),
        "subscription": "dumpsys isub | grep -E '^(activeDataSubId=|mSimState\\[)'",
        "apn": (
            "content query --uri content://telephony/carriers "
            "--projection _id:name:numeric:mcc:mnc:apn:type:carrier_enabled "
            "--where \"numeric='46000'\""
        ),
        "telephony": "dumpsys telephony.registry",
        "connectivity": "dumpsys connectivity",
        "network_stack": "dumpsys network_stack",
        "rmnet": (
            "ip -4 addr show dev rmnet_data0; "
            "ip -4 route get 223.5.5.5"
        ),
        "radio_log": "logcat -b radio -d -v threadtime",
        "dns": f"ping -c 1 -W 5 {quoted_host}",
        "tcp_connectivity": f"printf '' | nc -w 10 {quoted_host} {connectivity_port}",
        "timezone_offset": "date +%z",
    }
    return {
        name: shell(adb_bin, serial, command, timeout=40 if name == "radio_log" else 25)
        for name, command in commands.items()
    }


def extract_cellular_agent(connectivity: str) -> str:
    starts = [match.start() for match in re.finditer(r"NetworkAgentInfo", connectivity)]
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(connectivity)
        block = connectivity[start : min(end, start + 12000)]
        if "CELLULAR" in block and "rmnet_data0" in block:
            return block
    return ""


def evaluate(
    captures: dict[str, dict[str, object]],
    connectivity_endpoint: str = DEFAULT_CONNECTIVITY_ENDPOINT,
) -> dict[str, dict[str, object]]:
    connectivity_host, connectivity_port = parse_connectivity_endpoint(
        connectivity_endpoint
    )
    properties_capture = captures["properties"]
    properties = parse_selected_properties(output(properties_capture))
    services = output(captures["framework_services"])
    if not command_ok(properties_capture) or not command_ok(captures["framework_services"]):
        boot = status("Unknown", reason="boot property or service capture failed")
    else:
        boot_ok = (
            properties.get("sys.boot_completed") == "1"
            and properties.get("ro.build.version.release") == "14"
            and properties.get("ro.build.version.sdk") == "34"
            and services.lower().count("found") >= 4
        )
        boot = status(
            "Passed" if boot_ok else "Failed",
            boot_completed=properties.get("sys.boot_completed"),
            android_release=properties.get("ro.build.version.release"),
            api_level=properties.get("ro.build.version.sdk"),
            service_evidence=selected_evidence(captures["framework_services"]),
        )

    subscription = output(captures["subscription"])
    expected_alpha = {"China Mobile", "CMCC", "中国移动"}
    operator_values = {
        "network_numeric": properties.get("gsm.operator.numeric", ""),
        "network_alpha": properties.get("gsm.operator.alpha", ""),
        "network_country": properties.get("gsm.operator.iso-country", ""),
        "sim_numeric": properties.get("gsm.sim.operator.numeric", ""),
        "sim_spn": properties.get("gsm.sim.operator.alpha", ""),
        "sim_country": properties.get("gsm.sim.operator.iso-country", ""),
        "sim_state": properties.get("gsm.sim.state", ""),
    }
    if not command_ok(properties_capture) or not command_ok(captures["subscription"]):
        operator = status("Unknown", reason="operator or subscription capture failed")
    else:
        operator_ok = (
            operator_values["network_numeric"] == "46000"
            and operator_values["network_alpha"] in expected_alpha
            and operator_values["network_country"].lower() == "cn"
            and operator_values["sim_numeric"] == "46000"
            and operator_values["sim_spn"] in expected_alpha
            and operator_values["sim_country"].lower() == "cn"
            and any(state in operator_values["sim_state"].split(",") for state in ("LOADED", "READY"))
            and re.search(r"activeDataSubId=(?!-1)\d+", subscription) is not None
        )
        operator = status(
            "Passed" if operator_ok else "Failed",
            observed=operator_values,
            subscription_evidence=selected_evidence(
                captures["subscription"], (r"activeDataSubId", r"mSimState")
            ),
        )

    apn_text = output(captures["apn"])
    if not command_ok(captures["apn"]):
        apn = status("Unknown", reason="TelephonyProvider APN query failed")
    else:
        apn_ok = (
            "No result found" not in apn_text
            and re.search(r"\bnumeric=46000\b", apn_text) is not None
            and re.search(r"\bapn=cmnet\b", apn_text) is not None
            and re.search(r"\btype=[^\n]*default", apn_text) is not None
        )
        apn = status(
            "Passed" if apn_ok else "Failed",
            evidence=selected_evidence(captures["apn"], (r"46000", r"cmnet", r"No result")),
        )

    telephony_text = output(captures["telephony"])
    radio_text = output(captures["radio_log"])
    if not command_ok(captures["telephony"]) or not command_ok(captures["radio_log"]):
        data_call = status("Unknown", reason="Telephony or Radio log capture failed")
    else:
        state_match = re.search(r"mDataConnectionState=(-?\d+)", telephony_text)
        request_seen = re.search(r">\s*SETUP_DATA_CALL", radio_text) is not None
        response_seen = re.search(r"<\s*SETUP_DATA_CALL", radio_text) is not None
        if state_match is None or not request_seen or not response_seen:
            data_status = "Unknown" if state_match and state_match.group(1) == "2" else "Failed"
        else:
            data_status = "Passed" if state_match.group(1) == "2" else "Failed"
        data_call = status(
            data_status,
            data_connection_state=int(state_match.group(1)) if state_match else None,
            setup_request_seen=request_seen,
            setup_response_seen=response_seen,
            no_suitable_data_profile_count=radio_text.count("NO_SUITABLE_DATA_PROFILE"),
            telephony_evidence=selected_evidence(
                captures["telephony"], (r"mDataConnectionState", r"mActiveDataSubId")
            ),
            radio_evidence=selected_evidence(
                captures["radio_log"],
                (r"SETUP_DATA_CALL", r"NO_SUITABLE_DATA_PROFILE", r"%CTZV"),
            ),
        )

    connectivity_text = output(captures["connectivity"])
    cellular_block = extract_cellular_agent(connectivity_text)
    rmnet_text = output(captures["rmnet"])
    if not command_ok(captures["connectivity"]) or not command_ok(captures["rmnet"]):
        cellular = status("Unknown", reason="Connectivity or rmnet capture failed")
    else:
        cellular_ok = (
            bool(cellular_block)
            and "VALIDATED" in cellular_block
            and re.search(r"\binet\s+\d+\.\d+\.\d+\.\d+", rmnet_text) is not None
            and re.search(r"\bdev rmnet_data0\b", rmnet_text) is not None
        )
        cellular = status(
            "Passed" if cellular_ok else "Failed",
            network_agent_found=bool(cellular_block),
            validated="VALIDATED" in cellular_block,
            connectivity_sha256=hashlib.sha256(connectivity_text.encode()).hexdigest(),
            rmnet_evidence=selected_evidence(captures["rmnet"]),
        )

    dns_text = output(captures["dns"])
    if captures["dns"].get("returncode") is None:
        dns = status("Unknown", reason="DNS probe command was unavailable")
    else:
        resolved = re.search(r"PING\s+\S+\s+\(([^)]+)\)", dns_text) is not None
        dns = status(
            "Passed" if resolved else "Failed",
            endpoint=connectivity_endpoint,
            resolved_host=connectivity_host,
            evidence=selected_evidence(captures["dns"]),
        )

    tcp_ok = command_ok(captures["tcp_connectivity"])
    if captures["tcp_connectivity"].get("returncode") is None:
        tcp_connectivity = status(
            "Unknown", reason="Device-side TCP probe command was unavailable"
        )
    else:
        tcp_connectivity = status(
            "Passed" if tcp_ok and cellular.get("validated") is True else "Failed",
            endpoint=connectivity_endpoint,
            resolved_host=connectivity_host,
            resolved_port=connectivity_port,
            tcp_connected=tcp_ok,
            android_network_validated=cellular.get("validated") is True,
            validation_method="Android NetworkMonitor VALIDATED plus device-side DNS/TCP",
            tls_handshake_asserted=False,
            http_response_asserted=False,
            network_stack_evidence=selected_evidence(
                captures["network_stack"], (r"HTTPS", r"Validation", r"Probe")
            ),
        )

    offset = output(captures["timezone_offset"]).strip()
    nitz_seen = re.search(r"%CTZV:.*\+32:0:Asia!Shanghai", radio_text) is not None
    if not command_ok(properties_capture) or not command_ok(captures["timezone_offset"]):
        timezone = status("Unknown", reason="timezone property or offset capture failed")
    elif properties.get("persist.sys.timezone") != "Asia/Shanghai" or offset != "+0800":
        timezone = status(
            "Failed",
            timezone=properties.get("persist.sys.timezone"),
            utc_offset=offset,
            nitz_seen=nitz_seen,
        )
    else:
        timezone = status(
            "Passed" if nitz_seen else "Unknown",
            timezone=properties.get("persist.sys.timezone"),
            utc_offset=offset,
            nitz_seen=nitz_seen,
        )

    return {
        "boot": boot,
        "operator_sim_spn": operator,
        "apn_cmnet": apn,
        "data_call": data_call,
        "cellular_network_agent": cellular,
        "dns": dns,
        "tcp_connectivity": tcp_connectivity,
        "timezone_nitz": timezone,
    }


def aggregate(items: list[dict[str, object]]) -> str:
    values = [str(item.get("status")) for item in items]
    if any(value == "Failed" for value in values):
        return "Failed"
    if any(value != "Passed" for value in values):
        return "Unknown"
    return "Passed"


def validate_status_values(value: object) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in ("status", "overall_status") and nested not in STATUSES:
                raise ValueError(f"invalid status value: {nested}")
            validate_status_values(nested)
    elif isinstance(value, list):
        for nested in value:
            validate_status_values(nested)


def execute(
    adb_bin: str,
    serial: str,
    expected_digest: str,
    docker_bin: str,
    connectivity_endpoint: str = DEFAULT_CONNECTIVITY_ENDPOINT,
) -> dict[str, object]:
    artifact = inspect_artifact_binding(serial, expected_digest, docker_bin)
    continuity = monitor_adb(adb_bin, serial)
    captures = capture_runtime(adb_bin, serial, connectivity_endpoint)
    checks = evaluate(captures, connectivity_endpoint)
    overall = aggregate([artifact, continuity, *checks.values()])
    report = {
        "schema_version": "aif.phone14-r48-runtime-gate/v1",
        "generated_at": now(),
        "input": {
            "adb_serial": serial,
            "expected_digest": expected_digest,
            "continuity_seconds": CONTINUITY_SECONDS,
            "connectivity_endpoint": connectivity_endpoint,
        },
        "artifact_binding": artifact,
        "adb_continuity": continuity,
        "checks": checks,
        "overall_status": overall,
        "business_apps_executed": False,
        "assertion_boundary": (
            "This report validates the runtime lifecycle and cellular contract only. "
            "Its configured HTTPS endpoint probe proves device-side DNS/TCP reachability, not a TLS "
            "handshake or HTTP response. It does not prove G7, AVB, OEM certification, account "
            "compatibility or business-app acceptance."
        ),
    }
    validate_status_values(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb-serial", required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--adb-bin", default="adb")
    parser.add_argument("--docker-bin", default="docker")
    parser.add_argument(
        "--connectivity-endpoint",
        default=DEFAULT_CONNECTIVITY_ENDPOINT,
        help="HTTPS URL used for device-side DNS/TCP connectivity probes",
    )
    args = parser.parse_args()
    if not DIGEST_PATTERN.fullmatch(args.expected_digest):
        parser.error("--expected-digest must be sha256:<64 lowercase hex>")
    try:
        parse_connectivity_endpoint(args.connectivity_endpoint)
    except ValueError as error:
        parser.error(str(error))
    report = execute(
        args.adb_bin,
        args.adb_serial,
        args.expected_digest,
        args.docker_bin,
        args.connectivity_endpoint,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=True)
        handle.write("\n")
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report["overall_status"] == "Passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
