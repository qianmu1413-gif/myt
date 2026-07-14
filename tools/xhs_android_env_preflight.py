#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime
import ipaddress
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


XHS_PACKAGE = "com.xingin.xhs"
XHS_PUSH_COMPONENTS = {
    "com.xingin.xhs.appwidget.travelwidget.TravelWidgetProvider",
    "com.xingin.xhs.appwidget.cl.ClwProvider",
    "com.xingin.hera.vcl.receiver.GrottoEventReceiver",
    "cn.jpush.android.service.DaemonService",
    "cn.jpush.android.service.DownloadProvider",
    "com.igexin.sdk.GService",
    "com.xingin.pushproxy.v.DAct",
    "com.xingin.pushproxy.v.GAct",
    "com.xingin.pushproxy.v.KAct",
    "com.xingin.pushproxy.v.XAct",
    "com.xingin.pushproxy.v.YAct",
    "com.xingin.pushproxy.GTPushService",
    "com.xingin.pushproxy.VokActivity",
    "com.xingin.strategy.service.StrategyMediaService",
}
CRITICAL_XHS_DOMAINS = [
    "modelportrait.xiaohongshu.com",
    "edith.xiaohongshu.com",
    "www.xiaohongshu.com",
    "upload.rnote.com",
    "s4.xiaohongshu.com",
]
XHS_MEDIA_REQUIRED_APP_OPS = [
    "READ_EXTERNAL_STORAGE",
    "READ_MEDIA_IMAGES",
    "READ_MEDIA_VIDEO",
    "READ_MEDIA_AUDIO",
    "READ_MEDIA_VISUAL_USER_SELECTED",
    "ACCESS_MEDIA_LOCATION",
    "WRITE_MEDIA_IMAGES",
    "WRITE_MEDIA_VIDEO",
    "WRITE_MEDIA_AUDIO",
]
XHS_MEDIA_REQUIRED_PERMISSIONS = [
    "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_AUDIO",
    "android.permission.READ_MEDIA_VISUAL_USER_SELECTED",
    "android.permission.ACCESS_MEDIA_LOCATION",
]
XHS_CONTEXT_REQUIRED_APP_OPS = [
    "FINE_LOCATION",
    "COARSE_LOCATION",
    "NEARBY_WIFI_DEVICES",
    "READ_CLIPBOARD",
    "WRITE_CLIPBOARD",
    "CAMERA",
    "RECORD_AUDIO",
]
XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT = [
    "GPS",
    "MONITOR_LOCATION",
    "MONITOR_HIGH_POWER_LOCATION",
    "WIFI_SCAN",
]
XHS_CONTEXT_REQUIRED_PERMISSIONS = [
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.CAMERA",
    "android.permission.RECORD_AUDIO",
]
XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT = [
    "android.permission.NEARBY_WIFI_DEVICES",
]
XHS_PUBLISH_MEDIA_RESIDUES = [
    "/storage/emulated/0/Download/ks.sr0",
    "/storage/emulated/0/Download/ks.sr0.tmp",
]
XHS_RECENT_DENIAL_PATTERNS = {
    "wifi_scan_denied": r"WifiService: Permission violation - getScanResults not allowed.*packageName=com\.xingin\.xhs",
    "clipboard_denied": r"ClipboardService: Denying clipboard access to com\.xingin\.xhs",
    "media_provider_denied": r"MediaProvider: Permission to access file: .* is denied",
}
STRICT_REUSABLE_REQUIRED_CHECKS = {
    "system_partition_integrity_consistent",
    "cloud_virtualization_markers_absent",
    "bluetooth_name_not_internal",
    "telephony_cell_surface_plausible",
    "cpu_sysfs_not_data_backed",
    "runtime_fix_embedded_or_staged",
    "webview_provider_valid",
    "location_surface_plausible",
    "modem_activity_info_valid",
    "graphics_stack_surface_clean",
}
RUNTIME_PROXY_MARKER_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("10.8.0.0/16"),
)


@dataclass
class ShellResult:
    ok: bool
    stdout: str
    stderr: str


def run_cmd(args: list[str], timeout: int = 20) -> ShellResult:
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        message = f"timeout after {timeout}s"
        return ShellResult(
            ok=False,
            stdout=str(stdout or "").strip(),
            stderr=(str(stderr or "").strip() or message),
        )
    return ShellResult(
        ok=completed.returncode == 0,
        stdout=(completed.stdout or "").strip(),
        stderr=(completed.stderr or "").strip(),
    )


def adb(serial: str, *parts: str, timeout: int = 20) -> ShellResult:
    return run_cmd(["adb", "-s", serial, *parts], timeout=timeout)


def adb_shell(serial: str, command: str, timeout: int = 20) -> ShellResult:
    return adb(serial, "shell", command, timeout=timeout)


def add_check(
    checks: list[dict[str, Any]],
    name: str,
    ok: bool,
    detail: str,
    value: Any = None,
    *,
    required: bool = True,
) -> None:
    checks.append(
        {
            "name": name,
            "ok": bool(ok),
            "required": bool(required),
            "detail": detail,
            "value": value,
        }
    )


def apply_strict_reusable_gate(checks: list[dict[str, Any]]) -> None:
    for item in checks:
        if item.get("name") not in STRICT_REUSABLE_REQUIRED_CHECKS:
            continue
        item["required"] = True
        detail = str(item.get("detail") or "")
        if detail.startswith("warning only:"):
            item["detail"] = "deep-base-risk gate: " + detail.split(":", 1)[1].strip()
        elif detail.startswith("warning only unless"):
            item["detail"] = "deep-base-risk gate: " + detail


def preflight_result_metadata(*, strict_reusable: bool, profile_ok: bool) -> dict[str, Any]:
    if strict_reusable:
        return {
            "ok": profile_ok,
            "profile_ok": profile_ok,
            "profile": "strict-reusable",
            "strict_reusable": True,
            "validation_scope": "deep-base-risk",
            "deep_base_clean": profile_ok,
            "self_healing_image_ready": "not_evaluated",
            "business_normal": "not_evaluated",
            "publish_proven": "not_evaluated",
            "interpretation": (
                "strict/deep preflight checks base and long-term reuse risk only; "
                "it does not evaluate publish success or override publish-window proof"
            ),
        }
    return {
        "ok": profile_ok,
        "profile_ok": profile_ok,
        "profile": "default",
        "strict_reusable": False,
        "validation_scope": "runtime-readiness",
        "deep_base_clean": "not_evaluated",
        "self_healing_image_ready": "not_evaluated",
        "business_normal": "not_evaluated",
        "publish_proven": "not_evaluated",
        "interpretation": (
            "default preflight checks runtime readiness only; publish success still requires "
            "publish-window domains, modelportrait, clean hard markers, and note/link proof"
        ),
    }


def grep_prop(text: str, key: str) -> str:
    match = re.search(rf"^\[{re.escape(key)}\]: \[(.*)\]$", text, re.MULTILINE)
    return match.group(1).strip() if match else ""


def parse_isub(text: str) -> dict[str, Any]:
    def find_int(pattern: str, default: int = -1) -> int:
        match = re.search(pattern, text)
        if not match:
            return default
        try:
            return int(match.group(1))
        except ValueError:
            return default

    sim_loaded = "mSimState[0]=LOADED" in text or "simSlotIndex=0" in text
    active_sub = find_int(r"activeDataSubId=(-?\d+)")
    default_data_sub = find_int(r"defaultDataSubId=(-?\d+)")
    carrier = ""
    carrier_match = re.search(r"carrierName=([^ ]+)", text)
    if carrier_match:
        carrier = carrier_match.group(1)
    return {
        "sim_loaded": sim_loaded,
        "active_data_sub_id": active_sub,
        "default_data_sub_id": default_data_sub,
        "carrier": carrier,
    }


def parse_connectivity(text: str) -> dict[str, Any]:
    first_network = ""
    first_network_upper = ""
    transports: set[str] = set()
    first_transports: set[str] = set()
    private_dns_active = False
    network_sub_id: int | None = None
    for line in text.splitlines():
        if "UsePrivateDns: true" in line:
            private_dns_active = True
        private_dns_match = re.search(r"ValidatedPrivateDnsAddresses:\s*\[([^\]]*)\]", line)
        if private_dns_match and private_dns_match.group(1).strip():
            private_dns_active = True
        if "NetworkAgentInfo" in line:
            first_network = line.strip()
            first_network_upper = first_network.upper()
            sub_match = re.search(r"mSubId\s*=\s*(-?\d+)", first_network)
            if sub_match:
                network_sub_id = int(sub_match.group(1))
            first_transport_match = re.search(r"Transports:\s*([^]\n]+)", first_network_upper)
            if first_transport_match:
                for token in re.split(r"[^A-Z0-9_]+", first_transport_match.group(1)):
                    if token:
                        first_transports.add(token)
            break
    for match in re.finditer(r"Transports:\s*([^]\n]+)", text):
        for token in re.split(r"[^A-Z0-9_]+", match.group(1).upper()):
            if token:
                transports.add(token)
    first_network_is_mobile = bool({"MOBILE", "CELLULAR"} & first_transports) or "MOBILE[" in first_network_upper
    first_network_is_ethernet = "ETHERNET" in first_network_upper or "INTERFACENAME: ETH" in first_network_upper
    return {
        "active_mobile": first_network_is_mobile and not first_network_is_ethernet,
        "has_mobile": bool({"MOBILE", "CELLULAR"} & transports),
        "validated": "VALIDATED" in text or "firstValidated" in text,
        "partial": "PARTIAL_CONNECTIVITY" in text or "partialConnectivity" in text or "validation failed" in text,
        "private_dns": private_dns_active,
        "first_network": first_network[:1400],
        "network_sub_id": network_sub_id,
        "first_network_transports": sorted(first_transports),
        "transports": sorted(transports),
    }


def parse_partition_integrity(text: str) -> dict[str, Any]:
    values = parse_key_value_lines(text)
    main_release = values.get("ro.build.version.release", "")
    main_sdk = values.get("ro.build.version.sdk", "")
    main_tags = values.get("ro.build.tags", "")
    main_type = values.get("ro.build.type", "")
    main_fingerprint = values.get("ro.build.fingerprint", "")
    main_incremental = values.get("ro.build.version.incremental", "")
    partitions = ["bootimage", "vendor", "odm", "system_dlkm", "vendor_dlkm"]
    release_mismatches: dict[str, dict[str, str]] = {}
    sdk_mismatches: dict[str, dict[str, str]] = {}
    tag_mismatches: dict[str, str] = {}
    rows: dict[str, dict[str, str]] = {}
    for part in partitions:
        prefix = f"ro.{part}.build"
        release = values.get(f"{prefix}.version.release", "")
        sdk = values.get(f"{prefix}.version.sdk", "")
        tags = values.get(f"{prefix}.tags", "")
        rows[part] = {
            "release": release,
            "sdk": sdk,
            "tags": tags,
            "type": values.get(f"{prefix}.type", ""),
            "fingerprint": values.get(f"{prefix}.fingerprint", ""),
            "incremental": values.get(f"{prefix}.version.incremental", ""),
        }
        if main_release and release and release != main_release:
            release_mismatches[part] = {"main": main_release, "partition": release}
        if main_sdk and sdk and sdk != main_sdk:
            sdk_mismatches[part] = {"main": main_sdk, "partition": sdk}
        if tags in {"test-keys", "dev-keys"}:
            tag_mismatches[part] = tags
    mismatched_parts = set(release_mismatches) | set(sdk_mismatches)
    ota_kernel_parts = {"bootimage", "vendor_dlkm"}
    ota_kernel_like = (
        bool(mismatched_parts)
        and mismatched_parts <= ota_kernel_parts
        and not tag_mismatches
        and main_tags == "release-keys"
        and main_type == "user"
    )
    ota_evidence: dict[str, Any] = {
        "accepted": False,
        "reason": "",
        "mismatched_parts": sorted(mismatched_parts),
    }
    if ota_kernel_like:
        shared_incrementals = {
            rows[part]["incremental"]
            for part in ota_kernel_parts
            if rows.get(part, {}).get("incremental")
        }
        if main_incremental:
            shared_incrementals.add(main_incremental)
        fingerprint_parts = [main_fingerprint] + [
            rows[part]["fingerprint"]
            for part in ota_kernel_parts
            if rows.get(part, {}).get("fingerprint")
        ]
        all_release_keys = all(":user/release-keys" in fp for fp in fingerprint_parts if fp)
        same_incremental = len(shared_incrementals) == 1 and bool(shared_incrementals)
        product_families = set()
        for fp in fingerprint_parts:
            parts = fp.split("/")
            if len(parts) < 3:
                continue
            device = parts[2].split(":", 1)[0]
            product_families.add("/".join([parts[0], parts[1], device]))
        same_product_family = len(product_families) <= 1
        if same_incremental and all_release_keys and same_product_family:
            ota_evidence = {
                "accepted": True,
                "reason": "bootimage/vendor_dlkm release/sdk mismatch is consistent with an OTA kernel/DLKM lineage",
                "mismatched_parts": sorted(mismatched_parts),
                "incremental": next(iter(shared_incrementals)),
                "fingerprints": fingerprint_parts,
            }
    blocking_release_mismatches = {
        part: row
        for part, row in release_mismatches.items()
        if not (ota_evidence["accepted"] and part in ota_kernel_parts)
    }
    blocking_sdk_mismatches = {
        part: row
        for part, row in sdk_mismatches.items()
        if not (ota_evidence["accepted"] and part in ota_kernel_parts)
    }
    return {
        "main": {
            "release": main_release,
            "sdk": main_sdk,
            "tags": main_tags,
            "type": main_type,
            "fingerprint": main_fingerprint,
            "incremental": main_incremental,
        },
        "partitions": rows,
        "release_mismatches": release_mismatches,
        "sdk_mismatches": sdk_mismatches,
        "tag_mismatches": tag_mismatches,
        "ota_kernel_dlkm_mismatch": ota_evidence,
        "blocking_release_mismatches": blocking_release_mismatches,
        "blocking_sdk_mismatches": blocking_sdk_mismatches,
    }


def q14_identity_surface(release: str, model: str, fingerprint: str, brand: str = "") -> dict[str, Any]:
    combined = " ".join([release, model, fingerprint, brand]).lower()
    rejected_markers = ["25019pnf3c", "xuanyuan", ":16/", "android 16"]
    return {
        "release": release,
        "model": model,
        "brand": brand,
        "fingerprint": fingerprint,
        "android_14": release == "14",
        "forbidden_markers": [marker for marker in rejected_markers if marker in combined],
    }


def parse_cloud_markers(text: str) -> dict[str, str]:
    values = parse_key_value_lines(text)
    return {
        key: value
        for key, value in values.items()
        if value and value != "0" and (key.startswith("ro.boot.dobox_") or key.startswith("ro.boot.hypervisor"))
    }


def parse_telephony_surface(text: str) -> dict[str, Any]:
    sentinel_count = len(re.findall(r"\b2147483647\b", text or ""))
    registered_lte_cells = re.findall(
        r"CellInfoLte:\{(?=[^}]*mRegistered=YES)[^}]*CellIdentityLte:\{(?P<body>[^}]*)\}",
        text or "",
    )
    fallback_lte_cells = re.findall(
        r"(?:cellIdentity|mCellIdentity)=CellIdentityLte:\{(?P<body>[^}]*)\}",
        text or "",
    )
    candidate_cells = registered_lte_cells or fallback_lte_cells

    plausible_cells: list[dict[str, int | None]] = []
    placeholder_cells: list[dict[str, int | None]] = []
    for body in candidate_cells:
        ci = parse_first_int(re.search(r"\bmCi=(\d+)\b", body).group(1) if re.search(r"\bmCi=(\d+)\b", body) else "")
        tac = parse_first_int(re.search(r"\bmTac=(\d+)\b", body).group(1) if re.search(r"\bmTac=(\d+)\b", body) else "")
        pci = parse_first_int(re.search(r"\bmPci=(\d+)\b", body).group(1) if re.search(r"\bmPci=(\d+)\b", body) else "")
        cell = {"ci": ci or None, "tac": tac or None, "pci": pci or None}
        if ci > 0 and tac > 0 and ci != 2147483647 and tac != 2147483647:
            plausible_cells.append(cell)
        else:
            placeholder_cells.append(cell)
    has_cell_info_section = "mCellInfo=[" in (text or "")
    empty_cell_info = "mCellInfo=[]" in (text or "") and not plausible_cells
    return {
        "sentinel_2147483647_count": sentinel_count,
        "registered_lte_cell_count": len(registered_lte_cells),
        "candidate_lte_cell_count": len(candidate_cells),
        "plausible_lte_cells": plausible_cells[:5],
        "placeholder_lte_cells": placeholder_cells[:5],
        "has_plausible_registered_lte_cell": bool(plausible_cells),
        "zero_lte_cell_identity": bool(placeholder_cells) and not plausible_cells,
        "has_cell_info_section": has_cell_info_section,
        "empty_cell_info": empty_cell_info,
        "sample": (text or "")[:1800],
    }


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_km = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius_km * math.asin(math.sqrt(a))


def parse_location_surface(
    text: str,
    *,
    expected_lat: float | None,
    expected_lon: float | None,
    expected_radius_km: float,
) -> dict[str, Any]:
    match = re.search(
        r"last location=Location\[(?P<provider>\w+)\s+"
        r"(?P<lat>-?\d+(?:\.\d+)?),(?P<lon>-?\d+(?:\.\d+)?)"
        r"(?P<rest>[^\]]*)\]",
        text or "",
    )
    result: dict[str, Any] = {
        "last_provider": None,
        "last_lat": None,
        "last_lon": None,
        "horizontal_accuracy_m": None,
        "mock": False,
        "satellites_zero": "satellites=0" in (text or ""),
        "distance_to_expected_km": None,
        "expected": None,
        "sample": (text or "")[:2200],
    }
    if match:
        lat = float(match.group("lat"))
        lon = float(match.group("lon"))
        acc_match = re.search(r"hAcc=([0-9.]+)", match.group("rest"))
        result.update(
            {
                "last_provider": match.group("provider"),
                "last_lat": lat,
                "last_lon": lon,
                "horizontal_accuracy_m": float(acc_match.group(1)) if acc_match else None,
                "mock": " mock" in match.group("rest"),
            }
        )
        if expected_lat is not None and expected_lon is not None:
            distance = haversine_km(lat, lon, expected_lat, expected_lon)
            result["distance_to_expected_km"] = round(distance, 2)
            result["expected"] = {
                "lat": expected_lat,
                "lon": expected_lon,
                "radius_km": expected_radius_km,
            }
    return result


def parse_cpu_mount_surface(text: str) -> dict[str, Any]:
    rows = [line.strip() for line in (text or "").splitlines() if "/sys/devices/system/cpu" in line]
    data_mounts = [line for line in rows if " type f2fs " in line or " type ext4 " in line]
    return {"rows": rows, "data_backed_cpu_sysfs_mounts": data_mounts}


def parse_modem_activity_surface(text: str) -> dict[str, Any]:
    unknown_rat = "mRat=UNKNOWN" in (text or "")
    zero_rx = bool(re.search(r"mRxTimeMs=0", text or ""))
    zero_tx = bool(re.search(r"mTxTimeMs\[\]=\[(?:0,\s*){4}0\]", text or ""))
    return {
        "unknown_rat": unknown_rat,
        "zero_tx": zero_tx,
        "zero_rx": zero_rx,
        "sample": (text or "")[-2500:],
    }


def parse_hwc_surface(text: str) -> dict[str, Any]:
    get_luts_count = len(re.findall(r"getLuts failed", text or ""))
    display_id_missing = "no display identification data" in (text or "")
    gralloc_denied_count = len(re.findall(r"vendor\.gralloc\.", text or ""))
    return {
        "get_luts_failed_count": get_luts_count,
        "display_identification_missing": display_id_missing,
        "gralloc_property_denied_count": gralloc_denied_count,
        "sample": (text or "")[-2500:],
    }


def parse_webview_surface(text: str) -> dict[str, Any]:
    current_match = re.search(r"Current WebView package \(name, version\): \(([^,]+), ([^)]+)\)", text or "")
    relros_started_match = re.search(r"Number of relros started:\s*(\d+)", text or "")
    relros_finished_match = re.search(r"Number of relros finished:\s*(\d+)", text or "")
    relros_started = int(relros_started_match.group(1)) if relros_started_match else 0
    relros_finished = int(relros_finished_match.group(1)) if relros_finished_match else 0
    dirty = "WebView package dirty: true" in (text or "")
    any_installed = "Any WebView package installed: true" in (text or "")
    return {
        "current_package": current_match.group(1).strip() if current_match else "",
        "current_version": current_match.group(2).strip() if current_match else "",
        "relros_started": relros_started,
        "relros_finished": relros_finished,
        "dirty": dirty,
        "any_installed": any_installed,
        "sample": (text or "")[:1800],
    }


def parse_network_time_refresh(text: str) -> bool:
    normalized = (text or "").strip().lower()
    return normalized == "true" or normalized.endswith("\ntrue") or "true" in normalized.split()


def parse_network_time_dump(text: str) -> bool:
    return (
        "mTimeResult=TimeResult" in (text or "")
        and bool(re.search(r"mLastSuccessfulNtpServerUri=ntp://", text or ""))
    )


def is_ip_address(value: str) -> bool:
    try:
        ipaddress.ip_address(str(value).strip())
        return True
    except ValueError:
        return False


def parse_domain_resolution_probe(text: str) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("domain="):
            current = {"domain": stripped.split("=", 1)[1].strip(), "output": []}
            rows.append(current)
            continue
        if current is not None:
            current["output"].append(line)

    unresolved: list[str] = []
    proxy_marker_domains: list[str] = []
    proxy_marker_addresses: list[str] = []
    for row in rows:
        output = "\n".join(row.pop("output", []))
        addresses = [
            value
            for value in re.findall(r"\(([^()\s]+)\)", output)
            if is_ip_address(value)
        ]
        marker_addresses = [
            address
            for address in addresses
            if address_is_runtime_proxy_marker(address)
        ]
        has_address = bool(addresses)
        failed = not has_address and bool(
            re.search(
                r"unknown host|no address|name or service not known|bad address|temporary failure",
                output,
                re.IGNORECASE,
            )
        )
        resolved = has_address and not failed and not marker_addresses
        row["resolved"] = resolved
        row["addresses"] = addresses
        row["runtime_proxy_marker_addresses"] = marker_addresses
        row["sample"] = output[:500]
        if not resolved:
            unresolved.append(row["domain"])
        if marker_addresses:
            proxy_marker_domains.append(row["domain"])
            proxy_marker_addresses.extend(marker_addresses)

    return {
        "rows": rows,
        "unresolved": unresolved,
        "runtime_proxy_marker_domains": proxy_marker_domains,
        "runtime_proxy_marker_addresses": sorted(set(proxy_marker_addresses)),
    }


def address_is_runtime_proxy_marker(value: str) -> bool:
    try:
        address = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return False
    return any(address in network for network in RUNTIME_PROXY_MARKER_NETWORKS)


def parse_runtime_tun_fake_dns_probe(text: str) -> dict[str, Any]:
    suspicious_processes: list[str] = []
    table88_routes: list[str] = []
    table88_proxy_routes: list[str] = []
    marker_addresses: list[str] = []
    mode = ""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped in {"processes:", "ip_addr:", "ip_rule:", "table88:"}:
            mode = stripped[:-1]
            continue
        if mode == "processes" and re.search(r"\b(s2\.vendor|tun2proxy)\b", stripped):
            suspicious_processes.append(stripped)
        if mode == "table88" and stripped:
            table88_routes.append(stripped)
            if "dev t0" in stripped or any(
                address_is_runtime_proxy_marker(match)
                for match in re.findall(r"\b(?:198\.1[89]|10\.8)(?:\.\d{1,3}){2}\b", stripped)
            ):
                table88_proxy_routes.append(stripped)
        for match in re.findall(r"\b(?:198\.1[89]|10\.8)(?:\.\d{1,3}){2}\b", stripped):
            if address_is_runtime_proxy_marker(match):
                marker_addresses.append(match)

    return {
        "suspicious_processes": suspicious_processes,
        "has_s2_vendor": any("s2.vendor" in row for row in suspicious_processes),
        "has_tun2proxy": any("tun2proxy" in row for row in suspicious_processes),
        "has_t0_interface": bool(re.search(r"^\s*\d+:\s+t0:", text or "", re.MULTILINE)),
        "has_t0_gateway": "inet 10.8.0.1/16" in (text or ""),
        "has_lookup_88_rule": bool(re.search(r"\blookup 88\b", text or "")),
        "table88_routes": table88_routes,
        "table88_proxy_routes": table88_proxy_routes,
        "runtime_proxy_marker_addresses": sorted(set(marker_addresses)),
        "sample": (text or "")[:3000],
    }


def parse_cpufreq_probe(text: str) -> dict[str, Any]:
    rows: list[dict[str, str]] = []
    bad_entries: list[str] = []
    shape_warnings: list[str] = []
    positive_values = 0
    complete_positive_rows = 0
    for line in (text or "").splitlines():
        if not line.startswith("cpu="):
            continue
        row: dict[str, str] = {}
        for part in line.split():
            if "=" not in part:
                continue
            key, value = part.split("=", 1)
            row[key] = value
        rows.append(row)
        for key in ("scaling_type", "max_type", "time_type"):
            value = row.get(key, "")
            if value in {"missing", "error"}:
                bad_entries.append(f"{row.get('cpu', '?')}:{key}={value}")
            elif "regular" not in value:
                shape_warnings.append(f"{row.get('cpu', '?')}:{key}=not_regular:{value}")
        row_positive_values = 0
        for key in ("scaling_value", "max_value"):
            value = row.get(key, "")
            if re.fullmatch(r"[1-9][0-9]*", value):
                positive_values += 1
                row_positive_values += 1
        if (
            row_positive_values >= 2
            and row.get("scaling_type") not in {"missing", "error", ""}
            and row.get("max_type") not in {"missing", "error", ""}
            and row.get("time_type") not in {"missing", "error", ""}
        ):
            complete_positive_rows += 1
    return {
        "rows": rows,
        "bad_entries": bad_entries,
        "shape_warnings": shape_warnings,
        "positive_values": positive_values,
        "complete_positive_rows": complete_positive_rows,
    }


def normalize_component_name(value: str) -> str:
    name = (value or "").strip()
    if "/" in name:
        pkg, cls = name.split("/", 1)
        if cls.startswith("."):
            name = f"{pkg}{cls}"
        else:
            name = cls
    elif name.startswith("."):
        name = f"{XHS_PACKAGE}{name}"
    return name


def parse_component_overrides(text: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {"enabled": [], "disabled": []}
    mode = ""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped == "enabledComponents:":
            mode = "enabled"
            continue
        if stripped == "disabledComponents:":
            mode = "disabled"
            continue
        if not stripped:
            mode = ""
            continue
        if stripped.endswith(":"):
            mode = ""
            continue
        if mode in result and " " not in stripped:
            result[mode].append(normalize_component_name(stripped))
    return result


def looks_like_internal_name(value: str, *, model: str, product_name: str, product_device: str) -> bool:
    normalized = (value or "").strip()
    if normalized in {"", "null", "unknown"}:
        return True
    return bool(
        (product_name and normalized == product_name and normalized != model)
        or (product_device and normalized == product_device and normalized != model)
    )


def parse_push_guard_probe(text: str) -> dict[str, Any]:
    values: dict[str, str] = {}
    rules4: list[str] = []
    rules6: list[str] = []
    sockets: list[str] = []
    mode = ""
    for line in (text or "").splitlines():
        if line.strip() == "rules4:":
            mode = "rules4"
            continue
        if line.strip() == "rules6:":
            mode = "rules6"
            continue
        if line.strip() == "sockets:":
            mode = "sockets"
            continue
        if "=" in line and mode == "":
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
            continue
        if mode == "rules4" and line.strip():
            rules4.append(line.strip())
        elif mode == "rules6" and line.strip():
            rules6.append(line.strip())
        elif mode == "sockets" and line.strip():
            sockets.append(line.strip())

    uid = values.get("uid", "")
    iptables_available = values.get("iptables_available") == "1"
    ip6tables_available = values.get("ip6tables_available") == "1"
    rules4_probe_ok = values.get("rules4_probe_ok") == "1"
    rules6_probe_ok = values.get("rules6_probe_ok") == "1"
    sockets_probe_ok = values.get("sockets_probe_ok") == "1"

    def ruleset_guards_xhs(rules: list[str]) -> bool:
        if not uid:
            return False
        port_pattern = re.compile(r"(?<!\d)(?:5226|7004)(?!\d)")
        block_pattern = re.compile(r"(?:^|\s)-j\s+(?:REJECT|DROP)(?:\s|$)", re.IGNORECASE)
        owner_pattern = re.compile(rf"--uid-owner\s+{re.escape(uid)}(?:\s|$)")
        any_owner_pattern = re.compile(r"--uid-owner\s+\S+")
        jump_pattern = re.compile(r"(?:^|\s)-j\s+(\S+)")

        owner_jump_targets: set[str] = set()
        for rule in rules:
            if owner_pattern.search(rule):
                jump = jump_pattern.search(rule)
                if jump:
                    owner_jump_targets.add(jump.group(1))
            if port_pattern.search(rule) and block_pattern.search(rule):
                if owner_pattern.search(rule) or not any_owner_pattern.search(rule):
                    return True

        for target in owner_jump_targets:
            chain_prefix = f"-A {target} "
            if any(
                rule.startswith(chain_prefix)
                and port_pattern.search(rule)
                and block_pattern.search(rule)
                for rule in rules
            ):
                return True
        return False

    has_guard4 = ruleset_guards_xhs(rules4)
    has_guard6 = ruleset_guards_xhs(rules6)
    # One guarded address family is already an artificial per-app network
    # mutation.  Requiring matching IPv4 and IPv6 rules would let a single
    # REJECT rule escape the natural-path gate.
    has_guard = bool(uid and (has_guard4 or has_guard6))
    return {
        "uid": uid,
        "iptables_available": iptables_available,
        "ip6tables_available": ip6tables_available,
        "rules4_probe_ok": rules4_probe_ok,
        "rules6_probe_ok": rules6_probe_ok,
        "sockets_probe_ok": sockets_probe_ok,
        "probe_complete": bool(
            uid
            and iptables_available
            and ip6tables_available
            and rules4_probe_ok
            and rules6_probe_ok
            and sockets_probe_ok
        ),
        "rules4": rules4,
        "rules6": rules6,
        "sockets": sockets,
        "has_guard": has_guard,
        "has_guard4": has_guard4,
        "has_guard6": has_guard6,
        "has_active_strong_socket": bool(sockets),
    }


def parse_davey_surface(text: str, *, impossible_duration_ms: int = 1_000_000) -> dict[str, Any]:
    durations = [
        int(value)
        for value in re.findall(r"Davey!\s+duration=(\d+)ms", text or "")
    ]
    impossible = [value for value in durations if value >= impossible_duration_ms]
    return {
        "probe_completed": "__DAVEY_PROBE_COMPLETED__" in (text or ""),
        "observation_count": len(durations),
        "impossible_duration_threshold_ms": impossible_duration_ms,
        "impossible_duration_count": len(impossible),
        "max_duration_ms": max(durations) if durations else 0,
        "impossible_duration_samples_ms": impossible[:10],
    }


def parse_oaid_probe(text: str) -> dict[str, Any]:
    values = parse_key_value_lines(text)
    return {
        "cfg_present": values.get("cfg_present") == "1",
        "cfg_count": parse_first_int(values.get("cfg_count", "0")),
        "cfg_valid_count": parse_first_int(values.get("cfg_valid_count", "0")),
        "cfg_unique_hash_count": parse_first_int(values.get("cfg_unique_hash_count", "0")),
        "cfg_all_consistent": values.get("cfg_all_consistent") == "1",
        "provider_present": values.get("provider_present") == "1",
        "cfg_length": parse_first_int(values.get("cfg_length", "0")),
        "provider_length": parse_first_int(values.get("provider_length", "0")),
        "cfg_vivo16hex": values.get("cfg_vivo16hex") == "1",
        "provider_vivo16hex": values.get("provider_vivo16hex") == "1",
        "cfg_hash": values.get("cfg_hash", ""),
        "provider_hash": values.get("provider_hash", ""),
        "system_provider_match": values.get("system_provider_match") == "1",
        "xhs_data_present": values.get("xhs_data_present") == "1",
        "xhs_cache_match": values.get("xhs_cache_match") == "1",
    }


def parse_fake_package_probe(text: str) -> dict[str, Any]:
    values = parse_key_value_lines(text)
    return {
        "xhs_uid_present": bool(values.get("xhs_uid", "")),
        "catalog_file_count": parse_first_int(values.get("catalog_file_count", "0")),
        "system_apps_key_count": parse_first_int(values.get("system_apps_key_count", "0")),
        "installed_app_count_key_count": parse_first_int(values.get("installed_app_count_key_count", "0")),
        "xhs_injection_log_count": parse_first_int(values.get("xhs_injection_log_count", "0")),
    }


def parse_xhs_private_state_probe(text: str) -> dict[str, Any]:
    values = parse_key_value_lines(text)
    return {
        "data_present": values.get("data_present") == "1",
        "data_mtime_epoch_seconds": parse_first_int(values.get("data_mtime_epoch_seconds", "0")),
        "safe_mode_device_id_present": values.get("safe_mode_device_id_present") == "1",
        "safe_mode_device_id_length": parse_first_int(values.get("safe_mode_device_id_length", "0")),
        "safe_mode_device_id_hash": values.get("safe_mode_device_id_hash", ""),
        "safe_mode_user_id_present": values.get("safe_mode_user_id_present") == "1",
    }


def parse_xhs_preinstall_absence_evidence(text: str) -> dict[str, Any]:
    values = parse_key_value_lines(text)
    normalized = "\n".join(line.strip() for line in (text or "").splitlines())
    return {
        "captured_epoch_seconds": parse_first_int(values.get("captured_epoch", "0")),
        "package_absent": bool(re.search(r"(?:^|\n)pm_path\nprivate_dir(?:\n|$)", normalized)),
        "private_dir_absent": bool(re.search(r"(?:^|\n)private_dir\nABSENT(?:\n|$)", normalized)),
        "external_dir_absent": bool(re.search(r"(?:^|\n)external_dir\nABSENT(?:\n|$)", normalized)),
    }


def parse_appops_modes(text: str) -> dict[str, str]:
    modes: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\s*([A-Z0-9_]+):\s*([a-zA-Z_]+)", line)
        if match:
            modes[match.group(1)] = match.group(2)
    return modes


def parse_runtime_permission_grants(text: str) -> dict[str, bool]:
    grants: dict[str, bool] = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\s*(android\.permission\.[A-Z0-9_]+):\s*granted=(true|false)", line)
        if match:
            grants[match.group(1)] = match.group(2) == "true"
    return grants


def bad_appops(
    appops_modes: dict[str, str],
    required_ops: list[str],
    optional_if_present_ops: list[str] | None = None,
) -> dict[str, str]:
    optional_if_present = set(optional_if_present_ops or [])
    bad: dict[str, str] = {}
    for op in required_ops + list(optional_if_present):
        mode = appops_modes.get(op)
        if mode == "allow":
            continue
        if mode is None and op in optional_if_present:
            continue
        bad[op] = mode or "missing"
    return bad


def missing_permissions(
    runtime_grants: dict[str, bool],
    required_permissions: list[str],
    optional_if_present_permissions: list[str] | None = None,
) -> list[str]:
    optional_if_present = set(optional_if_present_permissions or [])
    missing: list[str] = []
    for permission in required_permissions + list(optional_if_present):
        granted = runtime_grants.get(permission)
        if granted is True:
            continue
        if granted is None and permission in optional_if_present:
            continue
        missing.append(permission)
    return missing


def parse_media_residue_probe(text: str) -> dict[str, Any]:
    rows: list[dict[str, str]] = []
    for line in (text or "").splitlines():
        values: dict[str, str] = {}
        for key, value in re.findall(r"([a-zA-Z0-9_]+)=([^ ]*)", line):
            values[key] = value
        if values.get("path"):
            rows.append(values)
    return {
        "rows": rows,
        "paths": [row["path"] for row in rows],
    }


def parse_first_int(text: str) -> int:
    match = re.search(r"-?\d+", text or "")
    if not match:
        return 0
    try:
        return int(match.group(0))
    except ValueError:
        return 0


def parse_key_value_lines(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def parse_boot_timeline_probe(text: str) -> dict[str, Any]:
    values = parse_key_value_lines(text)

    def parse_number(key: str) -> float | None:
        raw = values.get(key, "").strip()
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    uptime_seconds = parse_number("uptime_seconds")
    monotonic_now_seconds = parse_number("monotonic_now_seconds")
    now_ms = parse_number("now_ms")
    firstboot_ms = parse_number("firstboot_ms")
    monotonic_offset_seconds = parse_number("timens_monotonic_seconds")
    boottime_offset_seconds = parse_number("timens_boottime_seconds")
    base_offset_seconds = parse_number("base_offset_seconds")
    base_offset_count = parse_number("base_offset_count")
    base_offset_unique_count = parse_number("base_offset_unique_count")
    base_offset_probe_completed = values.get("base_offset_probe_completed") == "1"

    wall_since_firstboot_seconds: float | None = None
    uptime_firstboot_drift_seconds: float | None = None
    firstboot_age_minus_boottime_seconds: float | None = None
    boottime_minus_monotonic_seconds: float | None = None
    if now_ms is not None and firstboot_ms is not None and now_ms >= firstboot_ms:
        wall_since_firstboot_seconds = (now_ms - firstboot_ms) / 1000.0
    if uptime_seconds is not None and wall_since_firstboot_seconds is not None:
        uptime_firstboot_drift_seconds = abs(uptime_seconds - wall_since_firstboot_seconds)
        firstboot_age_minus_boottime_seconds = wall_since_firstboot_seconds - uptime_seconds
    if uptime_seconds is not None and monotonic_now_seconds is not None:
        boottime_minus_monotonic_seconds = uptime_seconds - monotonic_now_seconds

    return {
        "uptime_seconds": uptime_seconds,
        "monotonic_now_seconds": monotonic_now_seconds,
        "now_ms": now_ms,
        "firstboot_ms": firstboot_ms,
        "wall_since_firstboot_seconds": wall_since_firstboot_seconds,
        "uptime_firstboot_drift_seconds": uptime_firstboot_drift_seconds,
        "firstboot_age_minus_boottime_seconds": firstboot_age_minus_boottime_seconds,
        "boottime_minus_monotonic_seconds": boottime_minus_monotonic_seconds,
        "timens_monotonic_seconds": monotonic_offset_seconds,
        "timens_boottime_seconds": boottime_offset_seconds,
        "base_offset_seconds": base_offset_seconds,
        "base_offset_count": base_offset_count,
        "base_offset_unique_count": base_offset_unique_count,
        "base_offset_probe_completed": base_offset_probe_completed,
    }


def boot_timeline_is_consistent(surface: dict[str, Any], *, max_drift_seconds: float = 300.0) -> bool:
    uptime_seconds = surface.get("uptime_seconds")
    monotonic_now_seconds = surface.get("monotonic_now_seconds")
    boottime_minus_monotonic_seconds = surface.get("boottime_minus_monotonic_seconds")
    monotonic_offset_seconds = surface.get("timens_monotonic_seconds")
    boottime_offset_seconds = surface.get("timens_boottime_seconds")
    base_offset_seconds = surface.get("base_offset_seconds")
    base_offset_count = surface.get("base_offset_count")
    base_offset_unique_count = surface.get("base_offset_unique_count")
    base_offset_probe_completed = surface.get("base_offset_probe_completed")
    if any(
        value is None
        for value in (
            uptime_seconds,
            monotonic_now_seconds,
            boottime_minus_monotonic_seconds,
            monotonic_offset_seconds,
            boottime_offset_seconds,
            base_offset_seconds,
            base_offset_count,
            base_offset_unique_count,
        )
    ):
        return False
    monotonic_offset = float(monotonic_offset_seconds)
    boottime_offset = float(boottime_offset_seconds)
    base_offset = float(base_offset_seconds)
    measured_clock_delta = float(boottime_minus_monotonic_seconds)
    configured_clock_delta = boottime_offset - monotonic_offset
    host_managed_offset = (
        abs(monotonic_offset) <= 5.0
        and abs(boottime_offset - base_offset) <= 5.0
    )
    # Do not accept a self-managed negative dual offset.  Although Android's
    # userspace clocks look mutually consistent in that namespace, GPU/HWC
    # timestamps can still come from the host clock.  The resulting frame
    # durations are hundreds of millions of milliseconds and are impossible
    # on a real phone.
    return (
        float(uptime_seconds) >= 0
        and float(monotonic_now_seconds) >= 0
        and measured_clock_delta >= -5.0
        and boottime_offset >= monotonic_offset - 5.0
        and abs(measured_clock_delta - configured_clock_delta) <= 10.0
        and bool(base_offset_probe_completed)
        and int(float(base_offset_count)) > 0
        and int(float(base_offset_unique_count)) == 1
        and host_managed_offset
    )


def parse_logcat_epoch_ms(line: str, reference_epoch_ms: float | None) -> float | None:
    if reference_epoch_ms is None:
        return None
    match = re.match(r"^\s*(\d{2})-(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\.(\d{3})\s", line)
    if not match:
        return None
    reference = datetime.fromtimestamp(reference_epoch_ms / 1000.0).astimezone()
    try:
        candidate = reference.replace(
            month=int(match.group(1)),
            day=int(match.group(2)),
            hour=int(match.group(3)),
            minute=int(match.group(4)),
            second=int(match.group(5)),
            microsecond=int(match.group(6)) * 1000,
        )
    except ValueError:
        return None
    if candidate.timestamp() * 1000.0 > reference_epoch_ms + 86_400_000:
        candidate = candidate.replace(year=candidate.year - 1)
    return candidate.timestamp() * 1000.0


def parse_modelportrait_observations(
    text: str,
    *,
    since_epoch_ms: float | None = None,
    reference_epoch_ms: float | None = None,
) -> list[dict[str, Any]]:
    observations: list[dict[str, Any]] = []
    pending_requests: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        line_epoch_ms = parse_logcat_epoch_ms(line, reference_epoch_ms)
        if since_epoch_ms is not None and (line_epoch_ms is None or line_epoch_ms < since_epoch_ms):
            continue
        json_start = line.find("{")
        if json_start < 0:
            continue
        try:
            payload = json.loads(line[json_start:])
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        param = payload.get("param")
        if isinstance(param, dict) and payload.get("query_type") == "dynamic" and "cpu_name" in param:
            pending_requests.append(
                {
                    "request": {
                        "cpu_cur_freq": param.get("cpu_cur_freq"),
                        "cpu_max_freq": param.get("cpu_max_freq"),
                        "cpu_name": param.get("cpu_name"),
                        "cpu_rate": param.get("cpu_rate"),
                        "cpu_temper": param.get("cpu_temper"),
                        "service_type": param.get("service_type"),
                        "query_type": payload.get("query_type"),
                    },
                    "response": None,
                    "request_epoch_ms": line_epoch_ms,
                    "response_epoch_ms": None,
                }
            )
            continue
        data = payload.get("data")
        if not isinstance(data, dict) or "score" not in data or "level" not in data:
            continue
        response = {
            "code": payload.get("code"),
            "success": payload.get("success"),
            "score": data.get("score"),
            "level": str(data.get("level") or "").lower(),
        }
        for observation in reversed(pending_requests):
            if observation["response"] is None:
                observation["response"] = response
                observation["response_epoch_ms"] = line_epoch_ms
                observations.append(observation)
                break
    return observations


def parse_recent_denials(text: str) -> dict[str, Any]:
    hits: dict[str, list[str]] = {key: [] for key in XHS_RECENT_DENIAL_PATTERNS}
    for line in (text or "").splitlines():
        for key, pattern in XHS_RECENT_DENIAL_PATTERNS.items():
            if re.search(pattern, line):
                hits[key].append(line.strip()[-500:])
    return {
        "counts": {key: len(value) for key, value in hits.items()},
        "samples": {key: value[:5] for key, value in hits.items() if value},
    }


def preflight(
    serial: str,
    *,
    require_xhs: bool,
    require_xhs_foreground: bool,
    require_runtime_fix_embedded: bool = False,
    require_phone_baseline_embedded: bool = False,
    strict_reusable: bool = False,
    require_q14_identity: bool = False,
    require_modelportrait_acceptable: bool = False,
    require_vivo_oaid_16hex: bool = False,
    require_natural_push_path_clean: bool = False,
    xhs_install_not_before_epoch_seconds: float | None = None,
    forbidden_xhs_safe_mode_hashes: list[str] | None = None,
    xhs_preinstall_absence_evidence_path: str | None = None,
    modelportrait_since_epoch_ms: float | None = None,
    modelportrait_max_age_seconds: float = 300.0,
    expected_location_lat: float | None = None,
    expected_location_lon: float | None = None,
    expected_location_radius_km: float = 150.0,
    read_only: bool = False,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    forbidden_xhs_safe_mode_hashes = [
        str(value).strip().lower()
        for value in (forbidden_xhs_safe_mode_hashes or [])
        if str(value).strip()
    ]
    preinstall_absence = {
        "provided": bool(xhs_preinstall_absence_evidence_path),
        "readable": False,
        "captured_epoch_seconds": 0,
        "package_absent": False,
        "private_dir_absent": False,
        "external_dir_absent": False,
    }
    if xhs_preinstall_absence_evidence_path:
        try:
            parsed_absence = parse_xhs_preinstall_absence_evidence(
                Path(xhs_preinstall_absence_evidence_path).read_text(encoding="utf-8")
            )
            preinstall_absence.update(parsed_absence)
            preinstall_absence["readable"] = True
        except (OSError, UnicodeError):
            pass

    connect = run_cmd(["adb", "connect", serial], timeout=15)
    state = adb(serial, "get-state", timeout=15)
    add_check(
        checks,
        "adb_device",
        state.ok and state.stdout.strip() == "device",
        state.stdout or state.stderr or connect.stdout or connect.stderr,
    )
    if not (state.ok and state.stdout.strip() == "device"):
        return {
            **preflight_result_metadata(strict_reusable=strict_reusable, profile_ok=False),
            "serial": serial,
            "checks": checks,
        }

    props_cmd = "getprop | grep -E 'ro.build.version.release|ro.product.model|ro.product.name|ro.product.device|ro.product.brand|ro.boot.hardware|ro.hardware|ro.radio.noril|gsm\\.sim|gsm\\.network|gsm\\.operator|gsm\\.version|ril\\.|ro.telephony'"
    props = adb_shell(serial, props_cmd, timeout=20)
    props_text = props.stdout
    release = grep_prop(props_text, "ro.build.version.release")
    noril = grep_prop(props_text, "ro.radio.noril").lower()
    model = grep_prop(props_text, "ro.product.model")
    product_name = grep_prop(props_text, "ro.product.name")
    product_device = grep_prop(props_text, "ro.product.device")
    brand = grep_prop(props_text, "ro.product.brand")
    hardware = grep_prop(props_text, "ro.hardware")
    sim_state = grep_prop(props_text, "gsm.sim.state")

    add_check(checks, "android_version", bool(release), release or "unknown", release)
    q14_identity = q14_identity_surface(
        release,
        model,
        grep_prop(props_text, "ro.build.fingerprint"),
        brand,
    )
    add_check(
        checks,
        "q14_identity_not_a16_route",
        q14_identity["android_14"] and not q14_identity["forbidden_markers"],
        "Q14 validation must target Android 14 and not the previous A16/25019 route",
        q14_identity,
        required=require_q14_identity,
    )
    add_check(checks, "radio_not_disabled", noril not in {"1", "true", "yes"}, f"ro.radio.noril={noril or 'unset'}", noril)
    add_check(checks, "device_identity_basic", bool(model and brand and hardware), f"{brand} {model} hardware={hardware}", {"brand": brand, "model": model, "hardware": hardware})

    boot_timeline_probe = adb_shell(
        serial,
        "clock_nonce=MYT_CLOCK_PROBE_$$.$(date +%s%N 2>/dev/null); "
        "log -t MYT_CLOCK_PROBE \"$clock_nonce\" 2>/dev/null; "
        "echo uptime_seconds=$(cut -d' ' -f1 /proc/uptime 2>/dev/null); "
        "echo monotonic_now_seconds=$(logcat -v monotonic -d -s MYT_CLOCK_PROBE:I '*:S' 2>/dev/null | "
        "grep -F \"$clock_nonce\" | tail -n1 | awk 'NF {print $1}'); "
        "echo now_ms=$(date +%s%3N 2>/dev/null); "
        "echo firstboot_ms=$(getprop ro.runtime.firstboot); "
        "echo timens_monotonic_seconds=$(awk '$1 == \"monotonic\" {print $2}' /proc/self/timens_offsets 2>/dev/null); "
        "echo timens_boottime_seconds=$(awk '$1 == \"boottime\" {print $2}' /proc/self/timens_offsets 2>/dev/null); "
        "base_offsets=''; base_offset_count=0; "
        "for f in /dev/.cfg-*/baseCfg.json; do "
        "[ -f \"$f\" ] || continue; "
        "base_value=$(sed -n 's/.*\"offset\"[[:space:]]*:[[:space:]]*\"\\{0,1\\}\\([^\",}]*\\).*/\\1/p' \"$f\" | head -n1); "
        "base_offset_count=$((base_offset_count + 1)); "
        "base_offsets=$(printf '%s\\n%s' \"$base_offsets\" \"$base_value\"); "
        "done; "
        "echo base_offset_seconds=$(printf '%s\\n' \"$base_offsets\" | sed '/^$/d' | head -n1); "
        "echo base_offset_count=$base_offset_count; "
        "echo base_offset_unique_count=$(printf '%s\\n' \"$base_offsets\" | sed '/^$/d' | sort -u | wc -l | tr -d ' '); "
        "echo base_offset_probe_completed=1",
        timeout=20,
    )
    boot_timeline = parse_boot_timeline_probe(boot_timeline_probe.stdout or boot_timeline_probe.stderr)
    add_check(
        checks,
        "boot_timeline_consistent",
        boot_timeline_is_consistent(boot_timeline),
        "expects host-managed time offsets, an unshifted monotonic clock, and boottime not earlier than monotonic",
        boot_timeline,
    )
    firstboot_drift = boot_timeline.get("uptime_firstboot_drift_seconds")
    add_check(
        checks,
        "boot_firstboot_drift_small",
        bool(firstboot_drift is not None and float(firstboot_drift) <= 300.0),
        "diagnostic only: ro.runtime.firstboot follows userdata initialization and can legitimately differ from host uptime",
        {"uptime_firstboot_drift_seconds": firstboot_drift},
        required=False,
    )

    frame_timeline_probe = adb_shell(
        serial,
        "if logcat -v threadtime -d >/dev/null 2>&1; then "
        "echo __DAVEY_PROBE_COMPLETED__; "
        "logcat -v threadtime -d 2>/dev/null | grep -E 'OpenGLRenderer.*Davey! duration=[0-9]+ms' | tail -n 2000 || true; "
        "else echo __DAVEY_PROBE_FAILED__; fi",
        timeout=20,
    )
    frame_timeline = parse_davey_surface(frame_timeline_probe.stdout or frame_timeline_probe.stderr)
    add_check(
        checks,
        "frame_timeline_clock_consistent",
        bool(frame_timeline["probe_completed"] and frame_timeline["impossible_duration_count"] == 0),
        "expects no million-millisecond FrameTimeline durations from a cross-clock mismatch",
        frame_timeline,
        required=require_q14_identity and require_xhs,
    )

    oaid_probe = adb_shell(
        serial,
        "cfg_oaid=''; cfg_count=0; cfg_valid_count=0; cfg_hashes=''; "
        "for cfg_file in /dev/.cfg-*/cfg.json; do "
        "[ -f \"$cfg_file\" ] || continue; "
        "cfg_value=$(sed -n 's/.*\"oaid\"[[:space:]]*:[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p' \"$cfg_file\" 2>/dev/null | head -n1); "
        "cfg_count=$((cfg_count + 1)); "
        "[ -n \"$cfg_oaid\" ] || cfg_oaid=$cfg_value; "
        "if printf %s \"$cfg_value\" | grep -Eq '^[0-9a-f]{16}$'; then cfg_valid_count=$((cfg_valid_count + 1)); fi; "
        "cfg_hash=$(printf %s \"$cfg_value\" | sha256sum 2>/dev/null | awk '{print $1}'); "
        "cfg_hashes=$(printf '%s\\n%s' \"$cfg_hashes\" \"$cfg_hash\"); "
        "done; "
        "cfg_unique_hash_count=$(printf '%s\\n' \"$cfg_hashes\" | sed '/^$/d' | sort -u | wc -l | tr -d ' '); "
        "provider_oaid=$(content query --uri content://com.vivo.vms.IdProvider/IdentifierId/OAID 2>/dev/null | sed -n 's/.*value=\\([^,[:space:]]*\\).*/\\1/p' | head -n1); "
        "[ -n \"$cfg_oaid\" ] && echo cfg_present=1 || echo cfg_present=0; "
        "echo cfg_count=$cfg_count; echo cfg_valid_count=$cfg_valid_count; echo cfg_unique_hash_count=$cfg_unique_hash_count; "
        "if [ \"$cfg_count\" -gt 0 ] && [ \"$cfg_valid_count\" -eq \"$cfg_count\" ] && [ \"$cfg_unique_hash_count\" -eq 1 ]; "
        "then echo cfg_all_consistent=1; else echo cfg_all_consistent=0; fi; "
        "[ -n \"$provider_oaid\" ] && echo provider_present=1 || echo provider_present=0; "
        "echo cfg_length=${#cfg_oaid}; echo provider_length=${#provider_oaid}; "
        "printf %s \"$cfg_oaid\" | grep -Eq '^[0-9a-f]{16}$' && echo cfg_vivo16hex=1 || echo cfg_vivo16hex=0; "
        "printf %s \"$provider_oaid\" | grep -Eq '^[0-9a-f]{16}$' && echo provider_vivo16hex=1 || echo provider_vivo16hex=0; "
        "echo cfg_hash=$(printf %s \"$cfg_oaid\" | sha256sum 2>/dev/null | awk '{print $1}'); "
        "echo provider_hash=$(printf %s \"$provider_oaid\" | sha256sum 2>/dev/null | awk '{print $1}'); "
        "[ -n \"$cfg_oaid\" ] && [ \"$cfg_oaid\" = \"$provider_oaid\" ] && echo system_provider_match=1 || echo system_provider_match=0; "
        "if [ -d /data/user/0/com.xingin.xhs ]; then "
        "echo xhs_data_present=1; "
        "if [ -n \"$provider_oaid\" ] && find /data/user/0/com.xingin.xhs/files/mmkv -type f -exec grep -aFq -- \"$provider_oaid\" {} \\; -print -quit 2>/dev/null | grep -q .; "
        "then echo xhs_cache_match=1; else echo xhs_cache_match=0; fi; "
        "else echo xhs_data_present=0; echo xhs_cache_match=0; fi",
        timeout=20,
    )
    oaid_surface = parse_oaid_probe(oaid_probe.stdout or oaid_probe.stderr)
    oaid_system_ok = bool(
        oaid_surface["cfg_present"]
        and oaid_surface["cfg_all_consistent"]
        and oaid_surface["provider_present"]
        and oaid_surface["system_provider_match"]
        and (
            not require_vivo_oaid_16hex
            or (oaid_surface["cfg_vivo16hex"] and oaid_surface["provider_vivo16hex"])
        )
    )
    add_check(
        checks,
        "oaid_system_provider_consistent",
        oaid_system_ok,
        "compares redacted OAID metadata only; optional Vivo-16hex policy is scoped to the current Q14 control",
        oaid_surface,
        required=require_vivo_oaid_16hex,
    )
    add_check(
        checks,
        "xhs_oaid_first_cache_consistent",
        bool(oaid_system_ok and oaid_surface["xhs_data_present"] and oaid_surface["xhs_cache_match"]),
        "expects the first XHS cache to consume the system/provider OAID without restoring old app identity state",
        {
            "xhs_data_present": oaid_surface["xhs_data_present"],
            "xhs_cache_match": oaid_surface["xhs_cache_match"],
            "provider_hash": oaid_surface["provider_hash"],
        },
        required=require_vivo_oaid_16hex and require_xhs,
    )

    deep_prop_probe = adb_shell(
        serial,
        "getprop | sed -n 's/^\\[\\([^]]*\\)\\]: \\[\\(.*\\)\\]$/\\1=\\2/p' | "
        "grep -E '^(ro\\.build\\.|ro\\.bootimage\\.build\\.|ro\\.vendor\\.build\\.|ro\\.odm\\.build\\.|ro\\.system_dlkm\\.build\\.|ro\\.vendor_dlkm\\.build\\.|ro\\.boot\\.dobox_|ro\\.boot\\.hypervisor)' || true",
        timeout=20,
    )
    deep_props_text = deep_prop_probe.stdout or deep_prop_probe.stderr
    partition_integrity = parse_partition_integrity(deep_props_text)
    add_check(
        checks,
        "system_partition_integrity_consistent",
        (
            not partition_integrity["blocking_release_mismatches"]
            and not partition_integrity["blocking_sdk_mismatches"]
            and not partition_integrity["tag_mismatches"]
        ),
        "warning only: expects product/vendor/odm build release/sdk/tags to be internally consistent; accepts proven OTA kernel/DLKM lineage mismatches",
        partition_integrity,
        required=False,
    )
    cloud_markers = parse_cloud_markers(deep_props_text)
    add_check(
        checks,
        "cloud_virtualization_markers_absent",
        not cloud_markers,
        "warning only: cloud-phone boot markers should not leak into app-readable properties",
        cloud_markers,
        required=False,
    )

    display_names = adb_shell(
        serial,
        "echo global_device_name=$(settings get global device_name 2>/dev/null); "
        "echo secure_bluetooth_name=$(settings get secure bluetooth_name 2>/dev/null); "
        "echo mobile_data=$(settings get global mobile_data 2>/dev/null)",
        timeout=20,
    )
    display_values: dict[str, str] = {}
    for line in (display_names.stdout or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            display_values[key.strip()] = value.strip()
    global_device_name = display_values.get("global_device_name", "")
    bluetooth_name = display_values.get("secure_bluetooth_name", "")
    mobile_data = display_values.get("mobile_data", "")
    add_check(
        checks,
        "device_display_name_consistent",
        not looks_like_internal_name(
            global_device_name,
            model=model,
            product_name=product_name,
            product_device=product_device,
        ),
        "global device_name must not expose internal product/device codename",
        {
            "device_name": global_device_name,
            "model": model,
            "product_name": product_name,
            "product_device": product_device,
            "bluetooth_name": bluetooth_name,
        },
    )
    add_check(
        checks,
        "bluetooth_name_not_internal",
        not looks_like_internal_name(
            bluetooth_name,
            model=model,
            product_name=product_name,
            product_device=product_device,
        ),
        "warning only: bluetooth_name should not expose internal codename",
        {
            "bluetooth_name": bluetooth_name,
            "model": model,
            "product_name": product_name,
            "product_device": product_device,
        },
        required=False,
    )
    add_check(
        checks,
        "mobile_data_setting_enabled",
        mobile_data in {"1", "true"},
        "expects mobile_data setting enabled after runtime baseline repair",
        mobile_data,
    )
    add_check(checks, "sim_prop_loaded", sim_state in {"LOADED", "READY"} or sim_state == "", f"gsm.sim.state={sim_state or 'not exposed'}", sim_state)

    services = adb_shell(serial, "service list | grep -Ei 'phone|telephony|radio|isub|isms|iphonesubinfo|carrier|sim|ims' || true", timeout=20)
    services_text = services.stdout
    radio_hal = adb_shell(serial, "lshal 2>/dev/null | grep -Ei 'android\\.hardware\\.radio(@|\\.)|IRadio' || true", timeout=20)
    radio_hal_text = radio_hal.stdout or radio_hal.stderr
    has_isub = "isub:" in services_text
    has_radio_hal = "android.hardware.radio" in services_text or "android.hardware.radio" in radio_hal_text
    add_check(
        checks,
        "telephony_services",
        has_isub and has_radio_hal,
        "requires isub and Radio HAL services",
        {
            "framework_services": services_text[:2000],
            "radio_hal": radio_hal_text[:2000],
        },
    )

    isub = adb_shell(serial, "dumpsys isub 2>&1 | head -n 140", timeout=20)
    isub_info = parse_isub(isub.stdout)
    add_check(
        checks,
        "active_subscription",
        bool(isub_info["sim_loaded"] and isub_info["active_data_sub_id"] > 0 and isub_info["default_data_sub_id"] > 0),
        f"sim_loaded={isub_info['sim_loaded']} activeDataSubId={isub_info['active_data_sub_id']} defaultDataSubId={isub_info['default_data_sub_id']}",
        isub_info,
    )

    telephony = adb_shell(serial, "dumpsys telephony.registry 2>&1 | head -n 120", timeout=20)
    tel_text = telephony.stdout
    in_service = "IN_SERVICE" in tel_text or "registrationState=HOME" in tel_text
    add_check(checks, "radio_in_service", in_service, "expects LTE/WWAN service state in service", tel_text[:2000])
    telephony_surface = parse_telephony_surface(tel_text)
    add_check(
        checks,
        "telephony_cell_surface_plausible",
        (
            telephony_surface["has_plausible_registered_lte_cell"]
            and not telephony_surface["zero_lte_cell_identity"]
            and not telephony_surface["empty_cell_info"]
        ),
        "warning only: active LTE cell identity should avoid CI/TAC 0 or empty registered cell info",
        telephony_surface,
        required=False,
    )

    connectivity = adb_shell(
        serial,
        "dumpsys connectivity 2>&1 | grep -E 'NetworkAgentInfo|Transports:|Capabilities:|InterfaceName|DnsAddresses|UsePrivateDns|ValidatedPrivateDnsAddresses|PARTIAL|VALIDATED|validation failed' | head -n 180",
        timeout=20,
    )
    conn = parse_connectivity(connectivity.stdout)
    add_check(checks, "mobile_network_validated", conn["active_mobile"] and conn["validated"] and not conn["partial"], "expects active default network to be MOBILE/CELLULAR, VALIDATED, no partial connectivity", conn)
    add_check(
        checks,
        "mobile_network_sub_id_consistent",
        conn["network_sub_id"] in {None, isub_info["active_data_sub_id"], isub_info["default_data_sub_id"]},
        "warning only: active mobile network subId should match telephony active/default data subId",
        {
            "network_sub_id": conn["network_sub_id"],
            "active_data_sub_id": isub_info["active_data_sub_id"],
            "default_data_sub_id": isub_info["default_data_sub_id"],
        },
        required=False,
    )

    private_dns_mode = adb_shell(serial, "settings get global private_dns_mode 2>/dev/null || true", timeout=20)
    private_dns_value = (private_dns_mode.stdout or "").strip()
    private_dns_disabled = private_dns_value in {"", "null", "off"} and not conn["private_dns"]
    add_check(
        checks,
        "private_dns_disabled",
        private_dns_disabled,
        "warning only: automatic Private DNS also appears on a proven publish baseline; runtime proxy/Fake-DNS remains blocking",
        {
            "private_dns_mode": private_dns_value,
            "connectivity_private_dns": conn["private_dns"],
        },
        required=False,
    )

    runtime_proxy_probe = adb_shell(
        serial,
        "echo processes:; ps -A 2>/dev/null | grep -E 's2\\.vendor|tun2proxy' || true; "
        "echo ip_addr:; ip addr 2>/dev/null || true; "
        "echo ip_rule:; ip rule 2>/dev/null || true; "
        "echo table88:; ip route show table 88 2>/dev/null || true",
        timeout=20,
    )
    runtime_proxy_surface = parse_runtime_tun_fake_dns_probe(
        runtime_proxy_probe.stdout or runtime_proxy_probe.stderr
    )
    runtime_proxy_clean = not (
        runtime_proxy_surface["suspicious_processes"]
        or runtime_proxy_surface["has_t0_interface"]
        or runtime_proxy_surface["has_t0_gateway"]
        or runtime_proxy_surface["has_lookup_88_rule"]
        or runtime_proxy_surface["table88_proxy_routes"]
        or runtime_proxy_surface["runtime_proxy_marker_addresses"]
    )
    add_check(
        checks,
        "runtime_tun_fake_dns_absent",
        runtime_proxy_clean,
        "expects Moyunteng runtime proxy/TUN/Fake-DNS to be off before XHS login/publish",
        runtime_proxy_surface,
    )

    domain_probe = adb_shell(
        serial,
        "for h in "
        + " ".join(CRITICAL_XHS_DOMAINS)
        + '; do echo domain=$h; '
        + 'for i in 1 2 3; do out=$(ping -c 1 -W 2 "$h" 2>&1); echo "$out" | head -n 2; echo "$out" | grep -Eq "^PING .*[\\(][0-9a-fA-F:.]+[\\)]" && break; sleep 1; done; '
        + "done",
        timeout=45,
    )
    domain_resolution = parse_domain_resolution_probe(domain_probe.stdout or domain_probe.stderr)
    add_check(
        checks,
        "critical_xhs_domains_resolve",
        bool(domain_resolution["rows"])
        and not domain_resolution["unresolved"]
        and not domain_resolution["runtime_proxy_marker_domains"],
        "expects core XHS publish/login domains to resolve to real public addresses, not 198.18/15 or 10.8/16 runtime proxy markers",
        domain_resolution,
    )

    cpufreq_probe = adb_shell(
        serial,
        "for cpu_dir in /sys/devices/system/cpu/cpu[0-9]*; do "
        "[ -d \"$cpu_dir\" ] || continue; "
        "cpu=${cpu_dir##*/}; "
        "scaling=$cpu_dir/cpufreq/scaling_cur_freq; "
        "maxf=$cpu_dir/cpufreq/cpuinfo_max_freq; "
        "timef=$cpu_dir/cpufreq/stats/time_in_state; "
        "scaling_type=$(stat -c %F \"$scaling\" 2>/dev/null || echo missing); "
        "max_type=$(stat -c %F \"$maxf\" 2>/dev/null || echo missing); "
        "time_type=$(stat -c %F \"$timef\" 2>/dev/null || echo missing); "
        "scaling_value=$(cat \"$scaling\" 2>/dev/null | head -n 1 | tr -d ' ' || true); "
        "max_value=$(cat \"$maxf\" 2>/dev/null | head -n 1 | tr -d ' ' || true); "
        "echo cpu=$cpu scaling_type=$scaling_type scaling_value=${scaling_value:-none} max_type=$max_type max_value=${max_value:-none} time_type=$time_type; "
        "done",
        timeout=20,
    )
    cpufreq = parse_cpufreq_probe(cpufreq_probe.stdout)
    add_check(
        checks,
        "cpufreq_regular_files",
        bool(cpufreq["rows"]) and not cpufreq["bad_entries"] and cpufreq["positive_values"] >= 8,
        "warning only: expects cpufreq nodes to expose non-zero readable frequency/stat values",
        cpufreq,
        required=False,
    )
    cpu_mount_probe = adb_shell(
        serial,
        "mount | grep '/sys/devices/system/cpu' || true",
        timeout=20,
    )
    cpu_mount_surface = parse_cpu_mount_surface(cpu_mount_probe.stdout or cpu_mount_probe.stderr)
    add_check(
        checks,
        "cpu_sysfs_not_data_backed",
        not cpu_mount_surface["data_backed_cpu_sysfs_mounts"],
        "warning only: /sys/devices/system/cpu should not be overmounted by /data f2fs/ext4 compatibility shims",
        cpu_mount_surface,
        required=False,
    )

    qtaguid = adb_shell(
        serial,
        "if [ -f /proc/net/xt_qtaguid/stats ]; then echo ok; head -n 1 /proc/net/xt_qtaguid/stats 2>/dev/null; else echo missing; fi",
        timeout=20,
    )
    add_check(
        checks,
        "xt_qtaguid_stats_available",
        qtaguid.stdout.startswith("ok"),
        "warning only: legacy Android traffic stats path is absent on some passing V3 controls too",
        qtaguid.stdout or qtaguid.stderr,
        required=False,
    )

    runtime_fix_probe = adb_shell(
        serial,
        "echo embedded_script=$(if [ -r /usr/local/bin/myt-v3-runtime-fix.sh ]; then echo 1; else echo 0; fi); "
        "echo vendor_script=$(if [ -r /vendor/bin/myt-v3-runtime-fix.sh ]; then echo 1; else echo 0; fi); "
        "echo staged_script=$(if [ -r /dev/myt-v3-runtime/myt-v3-runtime-fix.sh ]; then echo 1; else echo 0; fi); "
        "echo local_tmp_script=$(if [ -r /data/local/tmp/myt-v3-runtime-fix.sh ]; then echo 1; else echo 0; fi); "
        "echo android_init_rc=$(if [ -r /myt-v3-runtime.rc ]; then echo 1; else echo 0; fi); "
        "echo android_init_import=$(if grep -q '/myt-v3-runtime.rc' /init.environ.rc 2>/dev/null; then echo 1; else echo 0; fi); "
        "echo android_system_init_rc=$(if [ -r /system/etc/init/myt-v3-runtime-fix.rc ]; then echo 1; else echo 0; fi); "
        "echo android_system_init_marker=$(if grep -q 'MYT_V3_RUNTIME_ANDROID_INIT' /system/etc/init/myt-v3-runtime-fix.rc 2>/dev/null; then echo 1; else echo 0; fi); "
        "echo android_init_service=$(getprop init.svc.myt-v3-runtime-fix 2>/dev/null); "
        "echo vendor_init_service=$(getprop init.svc.myt-v3-runtime-bootstrap 2>/dev/null); "
        "echo entrypoint_pid=$(cat /dev/myt-v3-runtime-fix.pid 2>/dev/null || true); "
        "echo keeper_log=$(if [ -s /dev/myt-v3-runtime/runtime-fix-keeper.log ]; then echo 1; else echo 0; fi); "
        "echo supervise_log=$(if [ -s /dev/myt-v3-runtime/runtime-fix-supervise.log ]; then echo 1; else echo 0; fi); "
        "echo recent_log:; "
        "cat /dev/myt-v3-entrypoint.log /data/local/tmp/myt-agent-state/v3-runtime-fix.log /dev/myt-v3-runtime/runtime-fix-keeper.log /dev/myt-v3-runtime/runtime-fix-supervise.log /dev/myt-v3-runtime/v3-runtime-fix.log /dev/myt-v3-runtime/q14-runtime-bootstrap-once.log /dev/myt-v3-runtime/q14-runtime-bootstrap-supervise.log 2>/dev/null | tail -n 80 || true",
        timeout=20,
    )
    runtime_fix_text = runtime_fix_probe.stdout or runtime_fix_probe.stderr
    runtime_values: dict[str, str] = {}
    for line in runtime_fix_text.splitlines():
        if "=" in line and not line.startswith("20"):
            key, value = line.split("=", 1)
            runtime_values[key.strip()] = value.strip()
    embedded_present = runtime_values.get("embedded_script") == "1"
    vendor_present = runtime_values.get("vendor_script") == "1"
    staged_present = runtime_values.get("staged_script") == "1"
    android_init_present = runtime_values.get("android_init_rc") == "1" and runtime_values.get("android_init_import") == "1"
    android_system_init_present = (
        runtime_values.get("android_system_init_rc") == "1"
        and runtime_values.get("android_system_init_marker") == "1"
    )
    entrypoint_pid = runtime_values.get("entrypoint_pid", "")
    entrypoint_started = bool(re.fullmatch(r"\d+", entrypoint_pid))
    keeper_started = runtime_values.get("keeper_log") == "1" or runtime_values.get("supervise_log") == "1"
    android_init_service_started = runtime_values.get("android_init_service") in {"running", "stopped", "restarting"}
    vendor_init_service_started = runtime_values.get("vendor_init_service") in {"running", "stopped", "restarting"}
    runtime_log_has_xhs = "xhs push port guard" in runtime_fix_text or "xhs push component baseline" in runtime_fix_text
    add_check(
        checks,
        "runtime_fix_embedded_or_staged",
        embedded_present or vendor_present or staged_present or android_init_present or android_system_init_present or entrypoint_started or keeper_started or vendor_init_service_started,
        "warning only: reusable image should embed/stage and start the runtime fixer without manual /data/local/tmp push",
        {
            "embedded_script": embedded_present,
            "vendor_script": vendor_present,
            "staged_script": staged_present,
            "local_tmp_script": runtime_values.get("local_tmp_script") == "1",
            "android_init_rc": runtime_values.get("android_init_rc") == "1",
            "android_init_import": runtime_values.get("android_init_import") == "1",
            "android_system_init_rc": runtime_values.get("android_system_init_rc") == "1",
            "android_system_init_marker": runtime_values.get("android_system_init_marker") == "1",
            "android_init_service": runtime_values.get("android_init_service") or None,
            "android_init_service_started": android_init_service_started,
            "vendor_init_service": runtime_values.get("vendor_init_service") or None,
            "vendor_init_service_started": vendor_init_service_started,
            "entrypoint_pid": entrypoint_pid or None,
            "entrypoint_started": entrypoint_started,
            "keeper_started": keeper_started,
            "recent_log_has_xhs_baseline": runtime_log_has_xhs,
            "sample": runtime_fix_text[-3000:],
        },
        required=require_runtime_fix_embedded,
    )

    phone_baseline_probe = adb_shell(
        serial,
        "echo system_script=$(if [ -r /system/bin/myt-phone-baseline.sh ]; then echo 1; else echo 0; fi); "
        "echo staged_script=$(if [ -r /dev/myt-v3-runtime/myt-phone-baseline.sh ]; then echo 1; else echo 0; fi); "
        "echo local_tmp_script=$(if [ -r /data/local/tmp/myt-phone-baseline.sh ]; then echo 1; else echo 0; fi); "
        "echo disabled=$(getprop persist.myt.phone_baseline 2>/dev/null); "
        "echo markers=$(ls /data/local/tmp/myt-agent-state/*.done 2>/dev/null | grep -c 'phone\\|media\\|communication\\|usage' || true); "
        "echo log=$(if [ -s /data/local/tmp/myt-agent-state/phone-baseline.log ] || [ -s /dev/myt-v3-runtime/phone-baseline.log ]; then echo 1; else echo 0; fi); "
        "echo recent_log:; cat /data/local/tmp/myt-agent-state/phone-baseline.log /dev/myt-v3-runtime/phone-baseline.log 2>/dev/null | tail -n 80 || true",
        timeout=20,
    )
    phone_baseline_text = phone_baseline_probe.stdout or phone_baseline_probe.stderr
    phone_baseline_values = parse_key_value_lines(phone_baseline_text)
    phone_baseline_system_present = phone_baseline_values.get("system_script") == "1"
    phone_baseline_staged_present = phone_baseline_values.get("staged_script") == "1"
    add_check(
        checks,
        "phone_local_surface_baseline_embedded",
        (phone_baseline_system_present or phone_baseline_staged_present) and phone_baseline_values.get("disabled") != "0",
        "reusable-image check: expects local phone-surface baseline script embedded or init-wrapper staged and enabled",
        {
            "system_script_present": phone_baseline_system_present,
            "staged_script_present": phone_baseline_staged_present,
            "local_tmp_script_present": phone_baseline_values.get("local_tmp_script") == "1",
            "disabled_prop": phone_baseline_values.get("disabled") or "",
            "completion_markers": parse_first_int(phone_baseline_values.get("markers", "0")),
            "has_log": phone_baseline_values.get("log") == "1",
            "sample": phone_baseline_text[-2500:],
        },
        required=require_phone_baseline_embedded,
    )

    storage_dirs_probe = adb_shell(
        serial,
        "for d in /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Download "
        "/sdcard/Documents /sdcard/Movies /sdcard/Music /mnt/user/0 /mnt/runtime/default; "
        "do [ -d \"$d\" ] && echo \"$d=present\" || echo \"$d=missing\"; done",
        timeout=20,
    )
    storage_dirs = parse_key_value_lines(storage_dirs_probe.stdout or storage_dirs_probe.stderr)
    missing_storage_dirs = [
        path
        for path in (
            "/sdcard/DCIM/Camera",
            "/sdcard/Pictures/Screenshots",
            "/sdcard/Download",
            "/mnt/user/0",
            "/mnt/runtime/default",
        )
        if storage_dirs.get(path) != "present"
    ]
    add_check(
        checks,
        "phone_storage_dirs_present",
        not missing_storage_dirs,
        "expects normal camera/screenshots/download and Android storage mount directories",
        {"missing": missing_storage_dirs, "observed": storage_dirs},
    )

    local_counts_probe = adb_shell(
        serial,
        "echo contacts=$(content query --uri content://com.android.contacts/contacts 2>/dev/null | grep -c '^Row:'); "
        "echo sms=$(content query --uri content://sms 2>/dev/null | grep -c '^Row:'); "
        "echo call_log=$(content query --uri content://call_log/calls 2>/dev/null | grep -c '^Row:'); "
        "echo media_files=$(find /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Download -type f 2>/dev/null | wc -l); "
        "echo media_images=$(content query --uri content://media/external/images/media 2>/dev/null | grep -c '^Row:'); "
        "echo usage_events=$(dumpsys usagestats 2>/dev/null | grep -E 'type=|package=' | head -80 | wc -l)",
        timeout=45,
    )
    local_count_values = {
        key: parse_first_int(value)
        for key, value in parse_key_value_lines(local_counts_probe.stdout or local_counts_probe.stderr).items()
    }
    local_count_minimums = {
        "contacts": 5,
        "sms": 3,
        "call_log": 5,
        "media_files": 8,
        "media_images": 3,
        "usage_events": 3,
    }
    low_local_counts = {
        key: {"observed": local_count_values.get(key, 0), "expected_min": minimum}
        for key, minimum in local_count_minimums.items()
        if local_count_values.get(key, 0) < minimum
    }
    add_check(
        checks,
        "phone_local_surface_populated",
        not low_local_counts,
        "observation only: local provider counts are not a proven login or risk-control requirement",
        {"low": low_local_counts, "observed": local_count_values},
        required=False,
    )

    recent_log = adb_shell(
        serial,
        "logcat -d 2>/dev/null | grep -Ei 'QTagParser|xt_qtaguid|KernelCpuSpeedReader|cpu-freq|EISDIR|model_portrait/model_score|cpu_cur_freq|cpu_temper|\"score\".*\"level\"' | tail -n 1200 || true",
        timeout=20,
    )
    recent_log_text = recent_log.stdout
    modelportrait_log = adb_shell(
        serial,
        "logcat -v threadtime -d 2>/dev/null | "
        "grep -Ei 'model_portrait/model_score|cpu_cur_freq|cpu_temper|\"score\".*\"level\"' || true",
        timeout=20,
    )
    modelportrait_observations = parse_modelportrait_observations(
        modelportrait_log.stdout,
        since_epoch_ms=modelportrait_since_epoch_ms,
        reference_epoch_ms=boot_timeline.get("now_ms"),
    )
    latest_modelportrait = modelportrait_observations[-1] if modelportrait_observations else None
    latest_modelportrait_response = (latest_modelportrait or {}).get("response") or {}
    latest_modelportrait_level = str(
        latest_modelportrait_response.get("level") or ""
    ).lower()
    now_ms = boot_timeline.get("now_ms")
    response_epoch_ms = (latest_modelportrait or {}).get("response_epoch_ms")
    marker_age_seconds = (
        (float(now_ms) - float(modelportrait_since_epoch_ms)) / 1000.0
        if now_ms is not None and modelportrait_since_epoch_ms is not None
        else None
    )
    response_age_seconds = (
        (float(now_ms) - float(response_epoch_ms)) / 1000.0
        if now_ms is not None and response_epoch_ms is not None
        else None
    )
    modelportrait_acceptable = bool(
        latest_modelportrait
        and latest_modelportrait_response.get("code") == 0
        and latest_modelportrait_response.get("success") is True
        and latest_modelportrait_level in {"high", "best"}
        and marker_age_seconds is not None
        and 0 <= marker_age_seconds <= modelportrait_max_age_seconds
        and response_age_seconds is not None
        and 0 <= response_age_seconds <= modelportrait_max_age_seconds
    )
    add_check(
        checks,
        "xhs_modelportrait_recent_acceptable",
        modelportrait_acceptable,
        "requires a recent XHS modelportrait response classified as high or best when login validation is requested",
        {
            "latest": latest_modelportrait,
            "observation_count": len(modelportrait_observations),
            "accepted_levels": ["high", "best"],
            "since_epoch_ms": modelportrait_since_epoch_ms,
            "marker_age_seconds": marker_age_seconds,
            "response_age_seconds": response_age_seconds,
            "max_age_seconds": modelportrait_max_age_seconds,
        },
        required=require_modelportrait_acceptable,
    )
    recent_env_errors = bool(re.search(r"KernelCpuSpeedReader|cpu-freq|EISDIR", recent_log_text))
    add_check(
        checks,
        "recent_environment_log_clean",
        not recent_env_errors,
        "warning only: recent cpufreq reader logs are non-blocking on passing V3 controls",
        recent_log_text[-4000:],
        required=False,
    )

    network_time_dump = adb_shell(
        serial,
        "dumpsys network_time_update_service 2>&1 | head -n 120",
        timeout=10,
    )
    network_time_dump_ok = network_time_dump.ok and parse_network_time_dump(network_time_dump.stdout)
    if read_only:
        network_time = ShellResult(ok=True, stdout="skipped_read_only", stderr="")
        network_time_after = network_time_dump
        network_time_after_ok = network_time_dump_ok
    else:
        network_time = adb_shell(
            serial,
            "cmd network_time_update_service set_server_config_for_tests "
            "--server ntp://ntp.aliyun.com "
            "--server ntp://time1.cloud.tencent.com "
            "--server ntp://time.android.com "
            "--timeout_millis 7000 >/dev/null 2>&1 || true; "
            "cmd network_time_update_service force_refresh 2>&1",
            timeout=20,
        )
        network_time_after = adb_shell(
            serial,
            "dumpsys network_time_update_service 2>&1 | head -n 120",
            timeout=10,
        )
        network_time_after_ok = network_time_after.ok and parse_network_time_dump(network_time_after.stdout)
    network_time_ok = network_time_dump_ok or network_time_after_ok
    add_check(
        checks,
        "network_time_available",
        network_time_ok,
        "expects Android network time refresh to succeed",
        {
            "current_state": network_time_dump.stdout or network_time_dump.stderr,
            "force_refresh": network_time.stdout or network_time.stderr,
            "post_refresh_state": network_time_after.stdout or network_time_after.stderr,
        },
    )

    webview_probe = adb_shell(
        serial,
        "dumpsys webviewupdate 2>/dev/null | head -n 120",
        timeout=20,
    )
    webview_surface = parse_webview_surface(webview_probe.stdout or webview_probe.stderr)
    add_check(
        checks,
        "webview_provider_valid",
        bool(
            webview_surface["any_installed"]
            and webview_surface["current_package"]
            and not webview_surface["dirty"]
            and webview_surface["relros_started"] == webview_surface["relros_finished"]
        ),
        "warning only: WebView provider should be installed, clean, and relro-ready",
        webview_surface,
        required=False,
    )

    location_probe = adb_shell(
        serial,
        "dumpsys location 2>&1 | sed -n '1,220p'",
        timeout=20,
    )
    location_surface = parse_location_surface(
        location_probe.stdout or location_probe.stderr,
        expected_lat=expected_location_lat,
        expected_lon=expected_location_lon,
        expected_radius_km=expected_location_radius_km,
    )
    location_has_fix = (
        location_surface["last_lat"] is not None
        and location_surface["last_lon"] is not None
        and not location_surface["mock"]
    )
    location_matches_expected = True
    if location_surface["distance_to_expected_km"] is not None:
        location_matches_expected = location_surface["distance_to_expected_km"] <= expected_location_radius_km
    add_check(
        checks,
        "location_surface_plausible",
        location_has_fix and location_matches_expected,
        "warning only unless an expected location is supplied: last Android location should exist and match the intended region",
        location_surface,
        required=expected_location_lat is not None and expected_location_lon is not None,
    )

    package = adb_shell(serial, f"pm path {XHS_PACKAGE} 2>&1", timeout=20)
    package_installed = package.stdout.startswith("package:")
    add_check(
        checks,
        "xhs_installed",
        package_installed,
        "pm path com.xingin.xhs",
        package.stdout or package.stderr,
        required=require_xhs,
    )

    version = ""
    if package_installed:
        pkg_dump = adb_shell(serial, f"dumpsys package {XHS_PACKAGE} | grep -E 'versionName|versionCode' | head -n 5", timeout=20)
        version = pkg_dump.stdout
        add_check(checks, "xhs_version", bool(version), version or "version not found", version)
        fake_package_probe = adb_shell(
            serial,
            "xhs_uid=$(cmd package list packages -U com.xingin.xhs 2>/dev/null | sed -n 's/.*uid://p' | head -n1); "
            "catalog_file_count=0; system_apps_key_count=0; installed_app_count_key_count=0; "
            "for catalog in /dev/.cfg-*/device_info.json; do "
            "[ -f \"$catalog\" ] || continue; catalog_file_count=$((catalog_file_count + 1)); "
            "grep -q '\"systemApps\"' \"$catalog\" && system_apps_key_count=$((system_apps_key_count + 1)); "
            "grep -q '\"installedAppCount\"' \"$catalog\" && installed_app_count_key_count=$((installed_app_count_key_count + 1)); "
            "done; "
            "echo xhs_uid=$xhs_uid; echo catalog_file_count=$catalog_file_count; "
            "echo system_apps_key_count=$system_apps_key_count; "
            "echo installed_app_count_key_count=$installed_app_count_key_count; "
            "echo xhs_injection_log_count=$(logcat -d 2>/dev/null | grep -F \"injecting for callUid=$xhs_uid\" | wc -l | tr -d ' ')",
            timeout=20,
        )
        fake_package_surface = parse_fake_package_probe(fake_package_probe.stdout or fake_package_probe.stderr)
        add_check(
            checks,
            "xhs_fake_package_surface_absent",
            bool(
                fake_package_surface["xhs_uid_present"]
                and fake_package_surface["catalog_file_count"] > 0
                and fake_package_surface["system_apps_key_count"] == 0
                and fake_package_surface["installed_app_count_key_count"] == 0
                and fake_package_surface["xhs_injection_log_count"] == 0
            ),
            "expects the simulated package catalog to be absent and no PackageManager injection for the XHS UID",
            fake_package_surface,
            required=require_q14_identity,
        )
        private_state_probe = adb_shell(
            serial,
            "data_dir=/data/user/0/com.xingin.xhs; prefs=$data_dir/shared_prefs/safe_mode_sp.xml; "
            "did=$(sed -n -e 's/.*name=\"safe_mode_sp_device_id\"[^>]*value=\"\\([^\"]*\\)\".*/\\1/p' "
            "-e 's/.*name=\"safe_mode_sp_device_id\"[^>]*>\\([^<]*\\)<.*/\\1/p' \"$prefs\" 2>/dev/null | head -n1); "
            "user_id=$(sed -n -e 's/.*name=\"safe_mode_sp_user_id\"[^>]*value=\"\\([^\"]*\\)\".*/\\1/p' "
            "-e 's/.*name=\"safe_mode_sp_user_id\"[^>]*>\\([^<]*\\)<.*/\\1/p' \"$prefs\" 2>/dev/null | head -n1); "
            "[ -d \"$data_dir\" ] && echo data_present=1 || echo data_present=0; "
            "echo data_mtime_epoch_seconds=$(stat -c %Y \"$data_dir\" 2>/dev/null || echo 0); "
            "[ -n \"$did\" ] && echo safe_mode_device_id_present=1 || echo safe_mode_device_id_present=0; "
            "echo safe_mode_device_id_length=${#did}; "
            "echo safe_mode_device_id_hash=$(printf %s \"$did\" | sha256sum 2>/dev/null | awk '{print $1}'); "
            "[ -n \"$user_id\" ] && echo safe_mode_user_id_present=1 || echo safe_mode_user_id_present=0",
            timeout=20,
        )
        private_state = parse_xhs_private_state_probe(private_state_probe.stdout or private_state_probe.stderr)
        private_hash_reused = bool(
            private_state["safe_mode_device_id_present"]
            and private_state["safe_mode_device_id_hash"].lower() in forbidden_xhs_safe_mode_hashes
        )
        data_time_ok = bool(
            xhs_install_not_before_epoch_seconds is None
            or private_state["data_mtime_epoch_seconds"] >= float(xhs_install_not_before_epoch_seconds)
        )
        require_fresh_private_state = bool(
            xhs_install_not_before_epoch_seconds is not None
            or forbidden_xhs_safe_mode_hashes
            or xhs_preinstall_absence_evidence_path
        )
        preinstall_absence_ok = bool(
            preinstall_absence["provided"]
            and preinstall_absence["readable"]
            and preinstall_absence["package_absent"]
            and preinstall_absence["private_dir_absent"]
            and preinstall_absence["external_dir_absent"]
            and (
                xhs_install_not_before_epoch_seconds is None
                or preinstall_absence["captured_epoch_seconds"] >= float(xhs_install_not_before_epoch_seconds)
            )
        )
        add_check(
            checks,
            "xhs_private_state_fresh",
            bool(
                private_state["data_present"]
                and data_time_ok
                and preinstall_absence_ok
                and not private_state["safe_mode_user_id_present"]
                and not private_hash_reused
            ),
            "redacted gate: app data must belong to this install window and contain no restored user or forbidden historical device ID",
            {
                **private_state,
                "install_not_before_epoch_seconds": xhs_install_not_before_epoch_seconds,
                "forbidden_hash_count": len(forbidden_xhs_safe_mode_hashes),
                "private_hash_reused": private_hash_reused,
                "preinstall_absence": preinstall_absence,
            },
            required=require_fresh_private_state,
        )
        appops_dump = adb_shell(serial, f"cmd appops get {XHS_PACKAGE} 2>/dev/null", timeout=20)
        appops_modes = parse_appops_modes(appops_dump.stdout)
        bad_media_appops = bad_appops(appops_modes, XHS_MEDIA_REQUIRED_APP_OPS)
        add_check(
            checks,
            "xhs_media_appops_allow",
            not bad_media_appops,
            "observation only before first launch: media appops should follow the user's Android permission choices",
            {
                "bad": bad_media_appops,
                "observed": {op: appops_modes.get(op, "missing") for op in XHS_MEDIA_REQUIRED_APP_OPS},
            },
            required=False,
        )
        bad_context_appops = bad_appops(
            appops_modes,
            XHS_CONTEXT_REQUIRED_APP_OPS,
            XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT,
        )
        add_check(
            checks,
            "xhs_context_appops_allow",
            not bad_context_appops,
            "observation only before first launch: context appops should not be auto-granted on a fresh phone",
            {
                "bad": bad_context_appops,
                "observed": {
                    op: appops_modes.get(op, "missing")
                    for op in XHS_CONTEXT_REQUIRED_APP_OPS + XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT
                },
            },
            required=False,
        )
        permission_dump = adb_shell(
            serial,
            f"dumpsys package {XHS_PACKAGE} 2>/dev/null | sed -n '/runtime permissions:/,/disabledComponents:/p'",
            timeout=20,
        )
        runtime_grants = parse_runtime_permission_grants(permission_dump.stdout)
        missing_media_permissions = missing_permissions(runtime_grants, XHS_MEDIA_REQUIRED_PERMISSIONS)
        add_check(
            checks,
            "xhs_media_runtime_permissions",
            not missing_media_permissions,
            "observation only before first launch: media runtime permissions require a user-driven grant",
            {
                "missing": missing_media_permissions,
                "observed": {
                    permission: runtime_grants.get(permission)
                    for permission in XHS_MEDIA_REQUIRED_PERMISSIONS
                },
            },
            required=False,
        )
        missing_context_permissions = missing_permissions(
            runtime_grants,
            XHS_CONTEXT_REQUIRED_PERMISSIONS,
            XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT,
        )
        add_check(
            checks,
            "xhs_context_runtime_permissions",
            not missing_context_permissions,
            "observation only before first launch: context permissions require a user-driven grant",
            {
                "missing": missing_context_permissions,
                "observed": {
                    permission: runtime_grants.get(permission)
                    for permission in XHS_CONTEXT_REQUIRED_PERMISSIONS + XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT
                },
            },
            required=False,
        )
        media_residue_probe = adb_shell(
            serial,
            "for p in "
            + " ".join(XHS_PUBLISH_MEDIA_RESIDUES)
            + '; do [ -e "$p" ] || continue; '
            + 'echo path=$p owner=$(stat -c %u "$p" 2>/dev/null || echo unknown) '
            + 'group=$(stat -c %g "$p" 2>/dev/null || echo unknown) '
            + 'mode=$(stat -c %a "$p" 2>/dev/null || echo unknown) '
            + 'size=$(stat -c %s "$p" 2>/dev/null || echo unknown) '
            + 'mtime=$(stat -c %Y "$p" 2>/dev/null || echo unknown); '
            + "done",
            timeout=20,
        )
        media_residue = parse_media_residue_probe(media_residue_probe.stdout or media_residue_probe.stderr)
        stale_media_residue = [
            row
            for row in media_residue["rows"]
            if xhs_install_not_before_epoch_seconds is None
            or parse_first_int(str(row.get("mtime") or "0")) < float(xhs_install_not_before_epoch_seconds)
        ]
        add_check(
            checks,
            "xhs_publish_media_residue_clean",
            not stale_media_residue,
            "expects no publish temp residue older than the captured fresh-install window; current-session files are diagnostic only",
            {"stale_rows": stale_media_residue, "all_rows": media_residue["rows"]},
        )
        component_dump = adb_shell(
            serial,
            f"dumpsys package {XHS_PACKAGE} 2>/dev/null | sed -n '/User 0:/,/Queries:/p'",
            timeout=20,
        )
        component_overrides = parse_component_overrides(component_dump.stdout)
        watched_overrides = {
            "enabled": sorted(set(component_overrides["enabled"]) & XHS_PUSH_COMPONENTS),
            "disabled": sorted(set(component_overrides["disabled"]) & XHS_PUSH_COMPONENTS),
        }
        add_check(
            checks,
            "xhs_push_components_default",
            not watched_overrides["enabled"] and not watched_overrides["disabled"],
            "diagnostic after first launch: XHS may naturally select vendor push components; do not reset app-owned choices",
            {
                "watched_overrides": watched_overrides,
                "all_overrides": component_overrides,
            },
            required=False,
        )
        push_guard_probe = adb_shell(
            serial,
            "uid=$(cmd package list packages -U com.xingin.xhs 2>/dev/null | sed -n 's/.*uid://p' | head -n 1); "
            "iptables_available=0; ip6tables_available=0; rules4_probe_ok=0; rules6_probe_ok=0; sockets_probe_ok=0; "
            "rules4_output=''; rules6_output=''; sockets_output=''; "
            "if command -v iptables-save >/dev/null 2>&1; then iptables_available=1; "
            "if rules4_output=$(iptables-save 2>/dev/null); then rules4_probe_ok=1; fi; "
            "elif command -v iptables >/dev/null 2>&1; then iptables_available=1; "
            "if rules4_output=$(iptables -S 2>/dev/null); then rules4_probe_ok=1; fi; fi; "
            "if command -v ip6tables-save >/dev/null 2>&1; then ip6tables_available=1; "
            "if rules6_output=$(ip6tables-save 2>/dev/null); then rules6_probe_ok=1; fi; "
            "elif command -v ip6tables >/dev/null 2>&1; then ip6tables_available=1; "
            "if rules6_output=$(ip6tables -S 2>/dev/null); then rules6_probe_ok=1; fi; fi; "
            "if command -v ss >/dev/null 2>&1; then "
            "if sockets_output=$(ss -tnp 2>/dev/null); then sockets_probe_ok=1; fi; fi; "
            "echo uid=$uid; echo iptables_available=$iptables_available; echo ip6tables_available=$ip6tables_available; "
            "echo rules4_probe_ok=$rules4_probe_ok; echo rules6_probe_ok=$rules6_probe_ok; echo sockets_probe_ok=$sockets_probe_ok; "
            "echo rules4:; printf '%s\\n' \"$rules4_output\"; "
            "echo rules6:; printf '%s\\n' \"$rules6_output\"; "
            "echo sockets:; printf '%s\\n' \"$sockets_output\" | grep -E ':(5226|7004)([^0-9]|$)' || true",
            timeout=20,
        )
        push_guard = parse_push_guard_probe(push_guard_probe.stdout)
        add_check(
            checks,
            "xhs_push_strong_ports_guarded",
            bool(push_guard["has_guard"] and not push_guard["has_active_strong_socket"]),
            "observation only: a normal phone has no per-app iptables guard; do not add one automatically",
            push_guard,
            required=False,
        )
        add_check(
            checks,
            "xhs_push_natural_path_clean",
            bool(
                push_guard["probe_complete"]
                and not push_guard["has_guard"]
                and not push_guard["has_active_strong_socket"]
            ),
            "requires a complete firewall/socket probe with no host guard and no device-wide active 5226/7004 socket; app-owned component selection is reported separately",
            {
                "probe_complete": push_guard["probe_complete"],
                "guard_present": push_guard["has_guard"],
                "active_strong_socket": push_guard["has_active_strong_socket"],
                "watched_overrides": watched_overrides,
            },
            required=require_natural_push_path_clean,
        )

    modem_log = adb_shell(
        serial,
        "logcat -d -t 800 2>/dev/null | grep -E 'invalid ModemActivityInfo|Sending result to app: ModemActivityInfo' | tail -n 40 || true",
        timeout=20,
    )
    modem_log_text = modem_log.stdout or ""
    modem_activity = parse_modem_activity_surface(modem_log_text)
    add_check(
        checks,
        "modem_activity_info_valid",
        not (modem_activity["unknown_rat"] and modem_activity["zero_tx"] and modem_activity["zero_rx"]),
        "warning only: current radio HAL should not return all-zero UNKNOWN modem activity info",
        modem_activity,
        required=False,
    )

    hwc_probe = adb_shell(
        serial,
        "printf '__SF__\\n'; dumpsys SurfaceFlinger --display-id 2>/dev/null | head -n 40; "
        "printf '__LOG__\\n'; logcat -d -t 900 2>/dev/null | grep -E 'HWComposer|getLuts failed|vendor\\.gralloc|CompositionEngine|FAILED_TRANSACTION|mali|gles_error' | tail -n 120 || true",
        timeout=20,
    )
    hwc_surface = parse_hwc_surface(hwc_probe.stdout or hwc_probe.stderr)
    add_check(
        checks,
        "graphics_stack_surface_clean",
        (
            hwc_surface["get_luts_failed_count"] < 10
            and not hwc_surface["display_identification_missing"]
            and hwc_surface["gralloc_property_denied_count"] < 10
        ),
        "warning only: display/HWC/gralloc should not continuously emit unsupported or missing-identification signals",
        hwc_surface,
        required=False,
    )

    denial_log = adb_shell(
        serial,
        "logcat -d -t 2500 2>/dev/null | "
        "grep -E 'WifiService: Permission violation - getScanResults not allowed|ClipboardService: Denying clipboard access to com.xingin.xhs|MediaProvider: Permission to access file: .* is denied' || true",
        timeout=20,
    )
    recent_denials = parse_recent_denials(denial_log.stdout or "")
    add_check(
        checks,
        "xhs_recent_access_denials_clean",
        not any(recent_denials["counts"].values()),
        "expects no recent XHS Wi-Fi scan, clipboard, or media provider access denials after runtime repair",
        recent_denials,
    )

    focus = adb_shell(serial, "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' || true", timeout=20)
    xhs_foreground = XHS_PACKAGE in focus.stdout
    add_check(
        checks,
        "xhs_foreground",
        xhs_foreground or not require_xhs_foreground,
        "current focused app",
        focus.stdout,
    )

    if strict_reusable:
        apply_strict_reusable_gate(checks)

    ok = all(item["ok"] for item in checks if item.get("required", True))
    return {
        **preflight_result_metadata(strict_reusable=strict_reusable, profile_ok=ok),
        "serial": serial,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Preflight an Android cloud phone before XHS SMS/login testing.")
    parser.add_argument("--serial", required=True, help="ADB serial, for example 192.168.2.156:30200")
    parser.add_argument("--require-xhs", action="store_true", help="Fail if com.xingin.xhs is not installed")
    parser.add_argument("--require-xhs-foreground", action="store_true", help="Fail if XHS is not the foreground app")
    parser.add_argument(
        "--require-runtime-fix-embedded",
        action="store_true",
        help="Fail if the reusable image does not embed/stage the runtime fixer outside /data/local/tmp",
    )
    parser.add_argument(
        "--require-phone-baseline-embedded",
        action="store_true",
        help="Fail if the reusable image does not embed /system/bin/myt-phone-baseline.sh",
    )
    parser.add_argument(
        "--strict-reusable",
        action="store_true",
        help="Promote deep cloud-phone surface warnings to hard failures for reusable image/baseline validation",
    )
    parser.add_argument(
        "--require-q14-identity",
        action="store_true",
        help="Fail unless the target is Android 14 and does not look like the previous A16/25019 route",
    )
    parser.add_argument(
        "--require-modelportrait-acceptable",
        action="store_true",
        help="Fail unless this validation window contains a successful modelportrait response classified as high or best",
    )
    parser.add_argument(
        "--require-vivo-oaid-16hex",
        action="store_true",
        help="Current Q14/Vivo control only: require redacted cfg/provider/XHS-cache OAID consistency and 16 lowercase hex characters",
    )
    parser.add_argument(
        "--require-natural-push-path-clean",
        action="store_true",
        help="Fail if XHS 5226/7004 is hidden by UID firewall rules, component overrides, or an active strong-port socket",
    )
    parser.add_argument(
        "--xhs-install-not-before-epoch-seconds",
        type=float,
        help="Require XHS private data creation time to be at or after this captured pre-install epoch",
    )
    parser.add_argument(
        "--forbid-xhs-safe-mode-hash",
        action="append",
        default=[],
        help="Reject a redacted historical safe_mode_sp_device_id SHA-256; may be supplied more than once",
    )
    parser.add_argument(
        "--xhs-preinstall-absence-evidence",
        help="Path to a captured pre-install proof showing the package, private dir, and external dir were absent",
    )
    parser.add_argument(
        "--modelportrait-since-epoch-ms",
        type=float,
        help="Epoch milliseconds recorded immediately before this XHS guest/login validation window",
    )
    parser.add_argument(
        "--modelportrait-max-age-seconds",
        type=float,
        default=300.0,
        help="Maximum age of the explicit modelportrait validation window, default 300 seconds",
    )
    parser.add_argument("--expected-location-lat", type=float, help="Expected Android location latitude for region consistency checks")
    parser.add_argument("--expected-location-lon", type=float, help="Expected Android location longitude for region consistency checks")
    parser.add_argument(
        "--expected-location-radius-km",
        type=float,
        default=150.0,
        help="Allowed distance from the expected Android location, default 150km",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Avoid durable device-state changes; the boot clock probe emits one ephemeral logcat marker",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON only")
    args = parser.parse_args()

    if (args.expected_location_lat is None) != (args.expected_location_lon is None):
        parser.error("--expected-location-lat and --expected-location-lon must be provided together")
    if args.strict_reusable and (args.expected_location_lat is None or args.expected_location_lon is None):
        parser.error("--strict-reusable requires --expected-location-lat and --expected-location-lon")
    if args.require_modelportrait_acceptable and args.modelportrait_since_epoch_ms is None:
        parser.error("--require-modelportrait-acceptable requires --modelportrait-since-epoch-ms")

    result = preflight(
        args.serial,
        require_xhs=args.require_xhs,
        require_xhs_foreground=args.require_xhs_foreground,
        require_runtime_fix_embedded=args.require_runtime_fix_embedded,
        require_phone_baseline_embedded=args.require_phone_baseline_embedded,
        strict_reusable=args.strict_reusable,
        require_q14_identity=args.require_q14_identity,
        require_modelportrait_acceptable=args.require_modelportrait_acceptable,
        require_vivo_oaid_16hex=args.require_vivo_oaid_16hex,
        require_natural_push_path_clean=args.require_natural_push_path_clean,
        xhs_install_not_before_epoch_seconds=args.xhs_install_not_before_epoch_seconds,
        forbidden_xhs_safe_mode_hashes=args.forbid_xhs_safe_mode_hash,
        xhs_preinstall_absence_evidence_path=args.xhs_preinstall_absence_evidence,
        modelportrait_since_epoch_ms=args.modelportrait_since_epoch_ms,
        modelportrait_max_age_seconds=args.modelportrait_max_age_seconds,
        expected_location_lat=args.expected_location_lat,
        expected_location_lon=args.expected_location_lon,
        expected_location_radius_km=args.expected_location_radius_km,
        read_only=args.read_only,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if result["ok"] else "FAIL"
        print(f"{status}: {result['serial']}")
        for item in result["checks"]:
            if item["ok"]:
                marker = "OK"
            elif item.get("required", True):
                marker = "FAIL"
            else:
                marker = "WARN"
            print(f"- {marker} {item['name']}: {item['detail']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
