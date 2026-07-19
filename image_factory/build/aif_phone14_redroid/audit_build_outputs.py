#!/usr/bin/env python3
"""Audit a ReDroid provider-validation build without claiming runtime success."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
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


def path_entry_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        "vendor/bin/hw/aif-modem-simulator",
        "vendor/bin/hw/android.hardware.sensors-service",
        "vendor/bin/hw/android.hardware.camera.provider.aif",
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
    gate_contract = gate_module.evaluate_contract(contract)
    passed = not (
        missing_rootfs or missing_outputs or forbidden_props or business_payloads
    ) and gate_contract["overall"]["result"] == "Passed"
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
            "production_metadata_restore_claimed": False,
        },
        "missing_outputs": missing_outputs,
        "forbidden_identity_properties": forbidden_props,
        "business_payloads": business_payloads,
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
            "build_shape_result": "Passed" if not missing_rootfs else "Failed",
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
        "overall": {
            "result": "Passed" if passed else "Failed",
            "status": "Confirmed",
        },
        "runtime": {"result": "NotRun", "status": "Unknown"},
        "assertion_boundary": (
            "This audit proves build output shape only. It does not prove OCI boot, "
            "Radio binding, cellular transport, G9 events, G10 frames, G11 runtime, G12 runtime or Xiaohongshu "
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
