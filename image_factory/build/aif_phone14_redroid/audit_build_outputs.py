#!/usr/bin/env python3
"""Audit a ReDroid provider-validation build without claiming runtime success."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


HERE = Path(__file__).resolve().parent


def load_gate_module():
    spec = importlib.util.spec_from_file_location(
        "aif_redroid_g7_g12_gate", HERE / "g7_g12_gate.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


gate_module = load_gate_module()


FORBIDDEN_PROPERTY_PATTERNS = (
    re.compile(r"^(?:ro\.)?imei", re.IGNORECASE),
    re.compile(r"^(?:persist\.)?radio\.(?:imei|imsi|iccid|msisdn)", re.IGNORECASE),
    re.compile(r"^gsm\.(?:imei|imsi|sim\.operator|sim\.state)", re.IGNORECASE),
)
CANONICAL_MODEM_IDENTITY_PATH = (
    b"/data/vendor/aif/modem/aif_modem_identity.json"
)
UPSTREAM_LITERAL_IMEI = b"867400022047199"
ENVIRONMENT_HAL_NAMES = {"android.hardware.health", "android.hardware.thermal"}
POWER_HAL_NAMES = {"android.hardware.power"}
FORBIDDEN_ENVIRONMENT_ROOTFS = (
    "vendor/bin/hw/android.hardware.health-service.example",
    "vendor/bin/hw/android.hardware.power-service.example",
    "vendor/bin/hw/android.hardware.thermal@2.0-service.mock",
    "vendor/etc/init/android.hardware.health-service.example.rc",
    "vendor/etc/init/android.hardware.power-service.example.rc",
    "vendor/etc/init/power-default.rc",
    "vendor/etc/init/android.hardware.thermal@2.0-service.rc",
    "vendor/etc/vintf/manifest/android.hardware.health-service.example.xml",
    "vendor/etc/vintf/manifest/android.hardware.power.xml",
    "vendor/etc/vintf/manifest/power-default.xml",
    "vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.xml",
)


def path_entry_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_vintf_owners(
    root: Path, hal_names: set[str]
) -> tuple[list[dict[str, str]], list[str]]:
    owners: list[dict[str, str]] = []
    parse_errors: list[str] = []
    manifest_root = root / "vendor/etc/vintf/manifest"
    if not manifest_root.is_dir():
        return owners, parse_errors
    for path in sorted(manifest_root.rglob("*.xml")):
        raw = path.read_text(encoding="utf-8", errors="replace")
        if not any(name in raw for name in hal_names):
            continue
        relative = str(path.relative_to(root))
        try:
            document = ET.fromstring(raw)
        except ET.ParseError as error:
            parse_errors.append(f"{relative}:{error}")
            continue
        for hal in document.findall(".//hal"):
            name = (hal.findtext("name") or "").strip()
            if name not in hal_names:
                continue
            owners.append(
                {
                    "path": relative,
                    "name": name,
                    "format": hal.attrib.get("format", ""),
                    "version": (hal.findtext("version") or "").strip(),
                    "fqname": (hal.findtext("fqname") or "").strip(),
                }
            )
    return owners, parse_errors


def collect_environment_vintf(root: Path) -> tuple[list[dict[str, str]], list[str]]:
    return collect_vintf_owners(root, ENVIRONMENT_HAL_NAMES)


def collect_power_vintf(root: Path) -> tuple[list[dict[str, str]], list[str]]:
    return collect_vintf_owners(root, POWER_HAL_NAMES)


def audit(
    product_out: Path, contract_path: Path, rootfs: Path | None = None
) -> dict[str, object]:
    product_out = product_out.resolve()
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    root = (rootfs or product_out / "root").resolve()
    required_rootfs = [
        "init",
        "system/bin/app_process64",
        "system/etc/apns-conf.xml",
        "vendor/bin/aif-carrier-setup",
        "vendor/bin/hw/libcuttlefish-rild",
        "vendor/lib64/libril-modem-lib.so",
        "vendor/bin/hw/aif-modem-simulator",
        "vendor/bin/hw/android.hardware.sensors-service",
        "vendor/bin/hw/android.hardware.camera.provider.aif",
        "vendor/lib64/hw/gralloc.redroid.so",
        "vendor/apex/com.android.hardware.gnss.apex",
        "vendor/etc/aif/gnss_route.csv",
        "vendor/bin/hw/android.hardware.environment-service.aif",
        "vendor/etc/init/aif-environment-service.rc",
        "vendor/etc/vintf/manifest/aif-environment-service.xml",
        "vendor/bin/hw/android.hardware.power-service.aif",
        "vendor/etc/init/aif-power-service.rc",
        "vendor/etc/vintf/manifest/aif-power-service.xml",
        "vendor/etc/aif/power_thermal.conf",
        "vendor/etc/selinux/vendor_property_contexts",
        "vendor/etc/init/aif_modem_simulator.rc",
        "vendor/etc/init/aif-sensors-service.rc",
        "vendor/etc/vintf/manifest/aif-sensors-service.xml",
        "vendor/etc/vintf/manifest/android.hardware.camera.provider.aif.xml",
        "vendor/etc/permissions/aif-camera-feature-permission.xml",
        "vendor/etc/media_profiles_V1_0.xml",
        "vendor/etc/permissions/aif-unavailable-features.xml",
    ]
    missing_rootfs = sorted(
        name for name in required_rootfs if not path_entry_exists(root / name)
    )
    present_forbidden_environment_rootfs = sorted(
        name
        for name in FORBIDDEN_ENVIRONMENT_ROOTFS
        if path_entry_exists(root / name)
    )
    output_files: dict[str, dict[str, object]] = {}
    missing_outputs: list[str] = []
    for name in contract["outputs"]["required_build_outputs"]:
        path = product_out / name
        if not path.is_file():
            missing_outputs.append(name)
            continue
        output_files[name] = {
            "size_bytes": path.stat().st_size,
            "sha256": file_sha256(path),
        }

    forbidden_props: list[str] = []
    prop_files = sorted(root.glob("**/*build.prop")) + sorted(root.glob("**/*.prop"))
    for path in prop_files:
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            text = line.strip()
            if not text or text.startswith("#") or "=" not in text:
                continue
            key = text.split("=", 1)[0].strip()
            if any(pattern.search(key) for pattern in FORBIDDEN_PROPERTY_PATTERNS):
                forbidden_props.append(f"{path.relative_to(root)}:{line_number}:{key}")

    business_payloads = [
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file()
        and any(token in path.name.lower() for token in ("xiaohongshu", "xhs", "rednote"))
    ]
    radio_modem_library_path = root / "vendor/lib64/libril-modem-lib.so"
    radio_modem_library_bytes = (
        radio_modem_library_path.read_bytes()
        if radio_modem_library_path.is_file()
        else b""
    )
    modem_identity_reader = {
        "artifact": "vendor/lib64/libril-modem-lib.so",
        "canonical_path_present": CANONICAL_MODEM_IDENTITY_PATH
        in radio_modem_library_bytes,
        "upstream_literal_imei_absent": UPSTREAM_LITERAL_IMEI
        not in radio_modem_library_bytes,
    }
    gralloc_path = root / "vendor/lib64/hw/gralloc.redroid.so"
    gralloc_bytes = gralloc_path.read_bytes() if gralloc_path.is_file() else b""
    gralloc_ycbcr = {
        "artifact": "vendor/lib64/hw/gralloc.redroid.so",
        "lock_ycbcr_symbol_present": b"gralloc_lock_ycbcr" in gralloc_bytes,
        "runtime_allocator_result": "NotRun",
        "runtime_allocator_status": "Unknown",
    }
    property_context_path = root / "vendor/etc/selinux/vendor_property_contexts"
    property_context_text = (
        property_context_path.read_text(encoding="utf-8", errors="replace")
        if property_context_path.is_file()
        else ""
    )
    power_property_context_present = (
        "persist.vendor.aif.power.scenario "
        "u:object_r:vendor_aif_power_prop:s0 exact string"
    ) in property_context_text
    environment_vintf_owners, environment_vintf_parse_errors = (
        collect_environment_vintf(root)
    )
    expected_environment_vintf_owners = [
        {
            "path": "vendor/etc/vintf/manifest/aif-environment-service.xml",
            "name": "android.hardware.health",
            "format": "aidl",
            "version": "3",
            "fqname": "IHealth/default",
        },
        {
            "path": "vendor/etc/vintf/manifest/aif-environment-service.xml",
            "name": "android.hardware.thermal",
            "format": "aidl",
            "version": "2",
            "fqname": "IThermal/default",
        },
    ]
    environment_vintf_single_owner = (
        environment_vintf_owners == expected_environment_vintf_owners
        and not environment_vintf_parse_errors
    )
    power_vintf_owners, power_vintf_parse_errors = collect_power_vintf(root)
    expected_power_vintf_owners = [
        {
            "path": "vendor/etc/vintf/manifest/aif-power-service.xml",
            "name": "android.hardware.power",
            "format": "aidl",
            "version": "5",
            "fqname": "IPower/default",
        }
    ]
    power_vintf_single_owner = (
        power_vintf_owners == expected_power_vintf_owners
        and not power_vintf_parse_errors
    )
    gate_contract = gate_module.evaluate_contract(contract)
    passed = (
        not (
            missing_rootfs
            or present_forbidden_environment_rootfs
            or missing_outputs
            or forbidden_props
            or business_payloads
        )
        and power_property_context_present
        and environment_vintf_single_owner
        and power_vintf_single_owner
        and gralloc_ycbcr["lock_ycbcr_symbol_present"]
        and all(
            value for key, value in modem_identity_reader.items() if key != "artifact"
        )
        and gate_contract["overall"]["result"] == "Passed"
    )
    return {
        "schema_version": "aif.redroid-build-output-audit/v1",
        "contract_id": contract["contract_id"],
        "product_out": str(product_out),
        "target": contract["target"],
        "outputs": output_files,
        "rootfs": {
            "kind": "composite_system_vendor_ext4_extraction",
            "required_paths": required_rootfs,
            "missing_paths": missing_rootfs,
            "forbidden_environment_paths": list(FORBIDDEN_ENVIRONMENT_ROOTFS),
            "present_forbidden_environment_paths": present_forbidden_environment_rootfs,
            "production_metadata_restore_claimed": False,
        },
        "missing_outputs": missing_outputs,
        "forbidden_identity_properties": forbidden_props,
        "modem_identity_reader": modem_identity_reader,
        "gralloc_ycbcr": gralloc_ycbcr,
        "business_payloads": business_payloads,
        "power_property_context_present": power_property_context_present,
        "environment_vintf": {
            "owners": environment_vintf_owners,
            "expected_owners": expected_environment_vintf_owners,
            "parse_errors": environment_vintf_parse_errors,
            "single_owner": environment_vintf_single_owner,
        },
        "power_vintf": {
            "owners": power_vintf_owners,
            "expected_owners": expected_power_vintf_owners,
            "parse_errors": power_vintf_parse_errors,
            "single_owner": power_vintf_single_owner,
        },
        "gate_contract": gate_contract,
        "g7": {
            "result": "NotApplicable",
            "status": "Confirmed",
            "canonical_runtime_result": "NotRun",
            "canonical_runtime_status": "Unknown",
            "inheritance_allowed": False,
        },
        "g9": {
            "build_result": "Passed" if not missing_rootfs else "Failed",
            "build_status": "Confirmed",
            "runtime_result": "NotRun",
            "runtime_status": "Unknown",
        },
        "g10": {
            "build_shape_result": (
                "Passed"
                if not missing_rootfs and gralloc_ycbcr["lock_ycbcr_symbol_present"]
                else "Failed"
            ),
            "build_shape_status": "Confirmed",
            "runtime_result": "NotRun",
            "runtime_status": "Unknown",
            "hardware_backed_claimed": False,
        },
        "g11": {
            "build_shape_result": "Passed" if not missing_rootfs else "Failed",
            "build_shape_status": "Confirmed",
            "runtime_result": "NotRun",
            "runtime_status": "Unknown",
            "full_dual_slot_claimed": False,
        },
        "g12": {
            "build_contract_result": gate_contract["overall"]["result"],
            "build_contract_status": "Confirmed",
            "runtime_result": "NotRun",
            "runtime_status": "Unknown",
        },
        "g14": {
            "build_shape_result": (
                "Passed"
                if not missing_rootfs
                and not present_forbidden_environment_rootfs
                and environment_vintf_single_owner
                and power_vintf_single_owner
                else "Failed"
            ),
            "build_shape_status": "Confirmed",
            "runtime_result": "NotRun",
            "runtime_status": "Unknown",
            "physical_hardware_backed_claimed": False,
        },
        "overall": {
            "result": "Passed" if passed else "Failed",
            "status": "Confirmed",
        },
        "runtime": {"result": "NotRun", "status": "Unknown"},
        "assertion_boundary": (
            "This audit proves build output shape only. It does not prove OCI boot, "
            "Radio binding, cellular transport, G9 events, G10 frames, G11 runtime, G12 runtime, G14 runtime or Xiaohongshu "
            "SMS acceptance. G7 is NotApplicable to this ReDroid artifact and cannot be inherited."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-out", type=Path, required=True)
    parser.add_argument(
        "--contract", type=Path, default=Path(__file__).with_name("build_contract.json")
    )
    parser.add_argument("--rootfs", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.product_out, args.contract, args.rootfs)
    rendered = json.dumps(report, indent=2) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(rendered)
    print(rendered, end="")
    return 0 if report["overall"]["result"] == "Passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
