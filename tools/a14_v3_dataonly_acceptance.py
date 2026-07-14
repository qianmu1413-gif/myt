#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests


DEFAULT_DOCKER_API = "http://192.168.2.125:8000/docker"
DEFAULT_CONTAINER = "codex-myt-a14-dataonly-m2-20260711"
DEFAULT_IMAGE = "local/myt-a14-dataonly:m2-20260711"
DEFAULT_SERIAL = "192.168.2.125:31600"
DEFAULT_AGENT = "http://192.168.2.125:31601"
SAFE_MODE_LABEL = "direct-docker-no-myt-android"
SAFE_BUILD_LABEL = "compatibility-probe"


class AcceptanceFailure(RuntimeError):
    pass


class SafetyAbort(RuntimeError):
    pass


def run(command: list[str], timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)


def adb(serial: str, *args: str, timeout: int = 30, check: bool = True) -> bytes:
    result = run(["adb", "-s", serial, *args], timeout=timeout)
    if check and result.returncode != 0:
        raise AcceptanceFailure(
            f"adb {' '.join(args)} failed rc={result.returncode}: {result.stderr.decode(errors='replace').strip()}"
        )
    return result.stdout


def adb_shell(serial: str, command: str, timeout: int = 30, check: bool = True) -> str:
    return adb(serial, "shell", command, timeout=timeout, check=check).decode(errors="replace").replace("\r", "")


def request_json(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    response = requests.request(method, url, timeout=kwargs.pop("timeout", 30), **kwargs)
    if response.status_code == 204:
        return {}
    if response.status_code >= 400:
        raise AcceptanceFailure(f"HTTP {response.status_code} {url}: {response.text[:300]}")
    if not response.content:
        return {}
    payload = response.json()
    if not isinstance(payload, dict):
        raise AcceptanceFailure(f"expected JSON object from {url}")
    return payload


def docker_json(api: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return request_json(method, f"{api}{path}", **kwargs)


def exact_container(api: str, name: str) -> dict[str, Any]:
    filters = quote(json.dumps({"name": [name]}))
    response = requests.get(f"{api}/containers/json?all=1&filters={filters}", timeout=20)
    response.raise_for_status()
    matches = []
    for item in response.json():
        names = [value.lstrip("/") for value in item.get("Names") or []]
        if name in names:
            matches.append(item)
    if len(matches) != 1:
        raise SafetyAbort(f"expected exactly one container named {name!r}, found {len(matches)}")
    return matches[0]


def safe_inspect(
    api: str,
    name: str,
    expected_image: str,
    expected_image_id: str,
    serial: str,
    agent_url: str,
) -> dict[str, Any]:
    summary = exact_container(api, name)
    if summary.get("Image") != expected_image:
        raise SafetyAbort(f"image mismatch: {summary.get('Image')!r} != {expected_image!r}")
    labels = summary.get("Labels") or {}
    if labels.get("mode") != SAFE_MODE_LABEL:
        raise SafetyAbort(f"unsafe mode label: {labels.get('mode')!r}")
    if labels.get("com.moyunteng.build-class") != SAFE_BUILD_LABEL:
        raise SafetyAbort(f"unsafe build label: {labels.get('com.moyunteng.build-class')!r}")
    if "T000" in name or not name.startswith("codex-"):
        raise SafetyAbort(f"refusing non-probe container name: {name}")
    inspect = docker_json(api, "GET", f"/containers/{summary['Id']}/json")
    if inspect.get("Name", "").lstrip("/") != name:
        raise SafetyAbort("inspect name changed during preflight")
    if inspect.get("Config", {}).get("Image") != expected_image:
        raise SafetyAbort("inspect image changed during preflight")
    actual_image_id = str(inspect.get("Image") or "")
    if not expected_image_id or actual_image_id != expected_image_id:
        raise SafetyAbort(f"image ID mismatch: {actual_image_id!r} != {expected_image_id!r}")

    docker_host = urlparse(api).hostname
    serial_host, serial_port_text = serial.rsplit(":", 1)
    parsed_agent = urlparse(agent_url)
    ports = inspect.get("NetworkSettings", {}).get("Ports") or {}

    def mapped_port(container_port: str) -> int:
        bindings = ports.get(container_port) or []
        if len(bindings) != 1:
            raise SafetyAbort(f"expected one binding for {container_port}, found {bindings}")
        return int(bindings[0]["HostPort"])

    if docker_host != serial_host or docker_host != parsed_agent.hostname:
        raise SafetyAbort(
            f"Docker/ADB/agent host mismatch: {docker_host!r}, {serial_host!r}, {parsed_agent.hostname!r}"
        )
    if int(serial_port_text) != mapped_port("5555/tcp"):
        raise SafetyAbort("ADB serial does not belong to the inspected probe container")
    if parsed_agent.port != mapped_port("9082/tcp"):
        raise SafetyAbort("agent URL does not belong to the inspected probe container")
    return inspect


def save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def wait_boot(serial: str, timeout_seconds: int) -> dict[str, str]:
    deadline = time.time() + timeout_seconds
    last: dict[str, str] = {}
    while time.time() < deadline:
        run(["adb", "connect", serial], timeout=15)
        state = run(["adb", "-s", serial, "get-state"], timeout=15)
        boot = run(["adb", "-s", serial, "shell", "getprop", "sys.boot_completed"], timeout=15)
        last = {
            "state": state.stdout.decode(errors="replace").strip(),
            "boot_completed": boot.stdout.decode(errors="replace").strip(),
        }
        if last == {"state": "device", "boot_completed": "1"}:
            return last
        time.sleep(3)
    raise AcceptanceFailure(f"ADB boot timeout: {last}")


def validate_png(data: bytes, source: str) -> dict[str, Any]:
    if len(data) < 4096 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AcceptanceFailure(f"{source} is not a substantial PNG: {len(data)} bytes")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise AcceptanceFailure(f"{source} has invalid dimensions {width}x{height}")
    return {"bytes": len(data), "width": width, "height": height, "sha256": hashlib.sha256(data).hexdigest()}


def agent_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def agent_json(agent_url: str, path: str, token: str) -> dict[str, Any]:
    return request_json(
        "GET",
        f"{agent_url.rstrip('/')}{path}",
        headers=agent_headers(token),
        timeout=20,
    )


def assert_agent_contract(serial: str, agent_url: str, token: str, cycle_dir: Path) -> dict[str, Any]:
    health = agent_json(agent_url, "/health", token)
    capabilities = agent_json(agent_url, "/capabilities", token)
    health_data = health.get("data") or {}
    if health.get("code") != 200 or not health_data.get("ready") or health_data.get("android") != "14":
        raise AcceptanceFailure(f"bad agent health: {health}")
    caps = capabilities.get("data") or {}
    supported = caps.get("supported") or {}
    if caps.get("build_class") != SAFE_BUILD_LABEL or caps.get("network_transport") != "ethernet":
        raise AcceptanceFailure(f"bad capability profile: {caps}")
    for required in ("health", "snapshot", "input", "files", "upload", "download", "app_start_stop"):
        if supported.get(required) is not True:
            raise AcceptanceFailure(f"required capability is not supported: {required}")
    for forbidden in ("shell", "clipboard"):
        if supported.get(forbidden) is not False:
            raise AcceptanceFailure(f"unsafe or unverified capability enabled: {forbidden}")
    unsupported = set(caps.get("unsupported") or [])
    for required in ("ril", "sim", "telephony", "sms", "contacts", "gnss", "location_injection", "device_identity_mutation", "fingerprint_mutation", "proxy", "clipboard", "video_stream"):
        if required not in unsupported:
            raise AcceptanceFailure(f"missing unsupported declaration: {required}")
    negative = {}
    for endpoint in ("sms", "addcontact", "proxy", "clipboard"):
        payload = agent_json(agent_url, f"/{endpoint}", token)
        negative[endpoint] = payload
        if payload.get("code") != 202 or "not supported" not in str(payload.get("msg", "")).lower():
            raise AcceptanceFailure(f"unsupported endpoint returned a fake success: {endpoint}: {payload}")
    identity = agent_json(agent_url, "/modifydev?cmd=2", token)
    negative["modifydev_cmd_2"] = identity
    if identity.get("code") != 202:
        raise AcceptanceFailure(f"device mutation did not fail explicitly: {identity}")

    payload = secrets.token_bytes(32768)
    remote_path = f"/data/local/tmp/m2-agent-{secrets.token_hex(8)}.bin"
    try:
        upload = requests.post(
            f"{agent_url.rstrip('/')}/upload",
            data={"path": remote_path},
            files={"file": ("probe.bin", payload)},
            headers=agent_headers(token),
            timeout=30,
        )
        upload.raise_for_status()
        upload_json = upload.json()
        if upload_json.get("code") != 200:
            raise AcceptanceFailure(f"upload failed: {upload_json}")
        download = requests.get(
            f"{agent_url.rstrip('/')}/download",
            params={"path": remote_path},
            headers=agent_headers(token),
            timeout=30,
        )
        download.raise_for_status()
        if hashlib.sha256(download.content).digest() != hashlib.sha256(payload).digest():
            raise AcceptanceFailure("upload/download SHA-256 mismatch")
    finally:
        adb_shell(serial, f"rm -f {remote_path}", check=False)
    result = {
        "health": health,
        "capabilities": capabilities,
        "negative": negative,
        "roundtrip": {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()},
    }
    save_json(cycle_dir / "agent.json", result)
    return result


def framework_and_network(serial: str, cycle_dir: Path) -> dict[str, Any]:
    props = adb_shell(
        serial,
        "getprop ro.build.version.release; getprop ro.build.version.sdk; getprop ro.product.cpu.abi; "
        "getprop ro.radio.noril; pm path com.xingin.xhs; pm list features | grep -i telephony || true",
    )
    lines = props.splitlines()
    if lines[:4] != ["14", "34", "arm64-v8a", "yes"]:
        raise AcceptanceFailure(f"unexpected A14/no-RIL props: {lines[:6]}")
    if "com.xingin.xhs" in props or "telephony" in props.lower():
        raise AcceptanceFailure(f"XHS or telephony feature present in clean data-only probe: {props}")

    services = adb_shell(serial, "service check SurfaceFlinger; service check package; service check activity; service check window; service check input")
    if services.count("found") != 5 or "not found" in services:
        raise AcceptanceFailure(f"framework services missing: {services}")

    connectivity = adb_shell(serial, "dumpsys connectivity")
    network_time = ""
    # Android's service uses a 60-second short retry interval and may need more
    # than one real UDP/123 attempt. Wait for the service's own result; never
    # invoke force_refresh or a tests-only override.
    network_time_deadline = time.time() + 180
    while time.time() < network_time_deadline:
        network_time = adb_shell(serial, "dumpsys network_time_update_service")
        if "mLastSuccessfulNtpServerUri=ntp://" in network_time and "mTimeResult=null" not in network_time:
            break
        time.sleep(3)
    default_match = re.search(r"^\s*mDefaultNetwork=(\d+)\s*$", network_time, re.MULTILINE)
    if not default_match:
        raise AcceptanceFailure("mDefaultNetwork is missing")
    default_id = default_match.group(1)
    default_lines = [
        line for line in connectivity.splitlines()
        if "NetworkAgentInfo{" in line and f"network{{{default_id}}}" in line
    ]
    if len(default_lines) != 1:
        raise AcceptanceFailure(f"could not uniquely resolve default network {default_id}: {len(default_lines)}")
    default_network = default_lines[0]
    for marker in ("Transports: ETHERNET", "VALIDATED", "NOT_VPN"):
        if marker not in default_network:
            raise AcceptanceFailure(f"default network missing {marker}: {default_network}")
    if "PARTIAL_CONNECTIVITY" in default_network or "Transports: CELLULAR" in default_network:
        raise AcceptanceFailure(f"default network is partial or fake cellular: {default_network}")

    if "mLastSuccessfulNtpServerUri=ntp://" not in network_time or "mTimeResult=null" in network_time:
        raise AcceptanceFailure("network time has no successful real result")
    now_device = int(adb_shell(serial, "date +%s").strip())
    now_host = int(time.time())
    if abs(now_device - now_host) >= 120:
        raise AcceptanceFailure(f"device time differs from host by {abs(now_device - now_host)} seconds")

    telephony = adb_shell(serial, "dumpsys telephony.registry | head -80")
    for marker in ("mActiveDataSubId=-1", "mCellIdentity=null", "mDataConnectionState=-1"):
        if marker not in telephony:
            raise AcceptanceFailure(f"no-RIL registry missing {marker}")
    if "IN_SERVICE" in telephony or "mCellIdentity=CellIdentity" in telephony:
        raise AcceptanceFailure("fabricated active telephony detected")

    logcat = adb_shell(serial, "logcat -d -v time")
    if "PROBE_HTTPS https://" not in logcat or "ret=204" not in logcat:
        raise AcceptanceFailure("no real HTTPS 204 probe evidence in Android NetworkMonitor")
    if "isSuccessful()=true" not in logcat:
        raise AcceptanceFailure("Android NetworkMonitor did not validate the HTTPS probe")

    storage_probe = "/sdcard/Download/m2-storage-stack-probe"
    storage = adb_shell(
        serial,
        "ls -ld /mnt/user/0 /mnt/runtime/default /storage/emulated/0 /sdcard/Download; "
        "mount | grep -E '/storage/emulated|/mnt/runtime' | head -20; "
        f"printf storage-stack-ok > {storage_probe}; cat {storage_probe}; rm -f {storage_probe}",
    )
    if "storage-stack-ok" not in storage or "No such file" in storage:
        raise AcceptanceFailure(f"standard Android storage stack is not writable: {storage}")

    payload = {
        "props": props,
        "services": services,
        "default_network": default_network,
        "network_time_excerpt": "\n".join(line for line in network_time.splitlines() if "mLastSuccessful" in line or "mTimeResult=" in line),
        "device_host_time_delta_seconds": abs(now_device - now_host),
        "telephony_excerpt": telephony,
        "storage_stack": storage,
    }
    save_json(cycle_dir / "framework-network.json", payload)
    (cycle_dir / "network-logcat.txt").write_text(
        "\n".join(line for line in logcat.splitlines() if "NetworkMonitor" in line or "SntpClient" in line),
        encoding="utf-8",
    )
    return payload


def screenshot_and_input(serial: str, agent_url: str, token: str, cycle_dir: Path) -> dict[str, Any]:
    adb_png = adb(serial, "exec-out", "screencap", "-p", timeout=30)
    adb_meta = validate_png(adb_png, "ADB screenshot")
    (cycle_dir / "adb-screen.png").write_bytes(adb_png)

    response = requests.get(
        f"{agent_url.rstrip('/')}/snapshot?quality=80",
        headers=agent_headers(token),
        timeout=30,
    )
    response.raise_for_status()
    agent_meta = validate_png(response.content, "agent screenshot")
    (cycle_dir / "agent-screen.png").write_bytes(response.content)

    adb_shell(serial, "am start -a android.settings.SETTINGS >/dev/null")
    time.sleep(2)
    before_focus = adb_shell(serial, "dumpsys window | grep -m1 mCurrentFocus").strip()
    before = adb(serial, "exec-out", "screencap", "-p")
    control = agent_json(agent_url, "/autoclick?action=keypress&id=1&code=3", token)
    if control.get("code") != 200:
        raise AcceptanceFailure(f"HOME input failed: {control}")
    time.sleep(2)
    after_focus = adb_shell(serial, "dumpsys window | grep -m1 mCurrentFocus").strip()
    after = adb(serial, "exec-out", "screencap", "-p")
    if before_focus == after_focus or hashlib.sha256(before).digest() == hashlib.sha256(after).digest():
        raise AcceptanceFailure(f"input returned success without UI change: {before_focus!r} -> {after_focus!r}")
    result = {"adb": adb_meta, "agent": agent_meta, "before_focus": before_focus, "after_focus": after_focus}
    save_json(cycle_dir / "input.json", result)
    return result


def check_stability(api: str, cid: str, serial: str, seconds: int) -> list[dict[str, Any]]:
    samples = []
    deadline = time.time() + seconds
    while time.time() < deadline:
        inspect = docker_json(api, "GET", f"/containers/{cid}/json")
        state = inspect.get("State") or {}
        adb_state = run(["adb", "-s", serial, "get-state"], timeout=15).stdout.decode(errors="replace").strip()
        boot = adb_shell(serial, "getprop sys.boot_completed", timeout=15, check=False).strip()
        sample = {
            "at": datetime.now(timezone.utc).isoformat(),
            "running": state.get("Running"),
            "restarting": state.get("Restarting"),
            "oom_killed": state.get("OOMKilled"),
            "adb": adb_state,
            "boot_completed": boot,
        }
        samples.append(sample)
        if sample["running"] is not True or sample["restarting"] or sample["oom_killed"] or adb_state != "device" or boot != "1":
            raise AcceptanceFailure(f"stability failure: {sample}")
        remaining = deadline - time.time()
        if remaining > 0:
            time.sleep(min(15, remaining))
    return samples


def crash_scan(serial: str) -> str:
    logcat = adb_shell(serial, "logcat -d -v time")
    markers = (
        "FATAL EXCEPTION IN SYSTEM PROCESS",
        "system_server_crash",
        "Watchdog killing system process",
        "ANR in system",
        "SurfaceFlinger fatal",
    )
    hits = [line for line in logcat.splitlines() if any(marker.lower() in line.lower() for marker in markers)]
    if hits:
        raise AcceptanceFailure("system crash markers detected: " + "\n".join(hits[-20:]))
    return "\n".join(hits)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safe three-cold-boot acceptance for the dedicated A14 data-only probe.")
    parser.add_argument("--docker-api-url", default=DEFAULT_DOCKER_API)
    parser.add_argument("--container", default=DEFAULT_CONTAINER)
    parser.add_argument("--expected-image", default=DEFAULT_IMAGE)
    parser.add_argument("--expected-image-id", required=True)
    parser.add_argument("--serial", default=DEFAULT_SERIAL)
    parser.add_argument("--agent-url", default=DEFAULT_AGENT)
    parser.add_argument("--agent-token-file", required=True)
    parser.add_argument(
        "--mutate-dedicated-probe",
        action="store_true",
        help="Required acknowledgement: stop/start and test writes are limited to the exact dedicated probe.",
    )
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--boot-timeout", type=int, default=240)
    parser.add_argument("--stability-seconds", type=int, default=1800)
    parser.add_argument("--out-dir", default="")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    api = args.docker_api_url.rstrip("/")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out_dir or f"run-logs/a14-clean-base/m2-dataonly-acceptance-{stamp}")
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "success": False,
        "classification": SAFE_BUILD_LABEL,
        "production_ready": False,
        "container": args.container,
        "expected_image": args.expected_image,
        "expected_image_id": args.expected_image_id,
        "cycles_requested": args.cycles,
        "stability_seconds_per_cycle": args.stability_seconds,
        "cycles": [],
    }
    marker = "m2-" + secrets.token_hex(16)
    marker_path = "/data/local/tmp/m2-persistence-marker"
    marker_written = False
    try:
        if not args.mutate_dedicated_probe:
            raise SafetyAbort("--mutate-dedicated-probe is required before any stop/start or test write")
        token_path = Path(args.agent_token_file).expanduser().resolve()
        token = token_path.read_text(encoding="utf-8").strip()
        if len(token) < 32:
            raise SafetyAbort("agent token file is missing or too short")
        inspect = safe_inspect(
            api,
            args.container,
            args.expected_image,
            args.expected_image_id,
            args.serial,
            args.agent_url,
        )
        cid = inspect["Id"]
        save_json(out_dir / "preflight-inspect.json", inspect)
        wait_boot(args.serial, args.boot_timeout)
        adb_shell(args.serial, f"umask 077; printf %s {marker} > {marker_path}")
        marker_written = True
        for cycle in range(1, args.cycles + 1):
            cycle_dir = out_dir / f"cycle-{cycle}"
            cycle_dir.mkdir(parents=True, exist_ok=True)
            docker_json(api, "POST", f"/containers/{cid}/stop?t=10", timeout=20)
            stopped = docker_json(api, "GET", f"/containers/{cid}/json")
            if stopped.get("State", {}).get("Running"):
                raise AcceptanceFailure(f"cycle {cycle}: container did not stop")
            docker_json(api, "POST", f"/containers/{cid}/start", timeout=30)
            boot_state = wait_boot(args.serial, args.boot_timeout)
            current_marker = adb_shell(args.serial, f"cat {marker_path}").strip()
            if current_marker != marker:
                raise AcceptanceFailure(f"cycle {cycle}: persistence marker mismatch")
            inspect_cycle = docker_json(api, "GET", f"/containers/{cid}/json")
            save_json(cycle_dir / "inspect.json", inspect_cycle)
            framework = framework_and_network(args.serial, cycle_dir)
            agent = assert_agent_contract(args.serial, args.agent_url, token, cycle_dir)
            graphics = screenshot_and_input(args.serial, args.agent_url, token, cycle_dir)
            samples = check_stability(api, cid, args.serial, args.stability_seconds)
            (cycle_dir / "crash-markers.txt").write_text(crash_scan(args.serial), encoding="utf-8")
            cycle_result = {
                "cycle": cycle,
                "boot": boot_state,
                "marker_sha256": hashlib.sha256(marker.encode()).hexdigest(),
                "framework": framework,
                "agent": agent,
                "graphics": graphics,
                "stability_samples": samples,
                "passed": True,
            }
            summary["cycles"].append(cycle_result)
            save_json(out_dir / "summary.partial.json", summary)
        summary["success"] = True
        summary["passed_cycles"] = len(summary["cycles"])
        return_code = 0
    except SafetyAbort as exc:
        summary["safety_abort"] = str(exc)
        return_code = 3
    except Exception as exc:
        summary["failure"] = f"{type(exc).__name__}: {exc}"
        return_code = 2
    finally:
        if marker_written:
            try:
                adb_shell(args.serial, f"rm -f {marker_path}", check=False)
            except Exception:
                summary["marker_cleanup_pending"] = True
        save_json(out_dir / "summary.json", summary)
        print(json.dumps({"exit_code": return_code, "out_dir": str(out_dir), **summary}, ensure_ascii=False, indent=2))
    return return_code


if __name__ == "__main__":
    sys.exit(main())
