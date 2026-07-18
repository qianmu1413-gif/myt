#!/usr/bin/env python3
"""Validate the canonical G7 boundary and ReDroid G12 evidence contract."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Mapping


DIGEST_IDENTITY = re.compile(r"^.+@sha256:[0-9a-f]{64}$")


def _check(check_id: str, passed: bool, observed: Any, required: Any) -> dict[str, Any]:
    return {
        "id": check_id,
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "observed": observed,
        "required": required,
    }


def _report(mode: str, checks: list[dict[str, Any]], boundary: str) -> dict[str, Any]:
    failed = [item["id"] for item in checks if item["result"] == "Failed"]
    return {
        "schema_version": "aif.g7-g12-gate/v1",
        "mode": mode,
        "checks": checks,
        "overall": {
            "result": "Passed" if not failed else "Failed",
            "status": "Confirmed",
            "failed_checks": failed,
        },
        "assertion_boundary": boundary,
    }


def evaluate_contract(contract: Mapping[str, Any]) -> dict[str, Any]:
    integrity = contract.get("integrity", {})
    canonical = integrity.get("canonical_requirements", {})
    redroid = integrity.get("redroid_boundary", {})
    graphics = contract.get("runtime", {}).get("graphics", {})
    display = graphics.get("display", {})
    gpu = graphics.get("host_gpu", {})
    eligible = contract.get("gates", {}).get("eligible", [])
    ineligible = contract.get("gates", {}).get("ineligible", [])
    software_renderers = {
        str(value).strip().lower()
        for value in gpu.get("software_renderers_forbidden_for_pass", [])
    }

    checks = [
        _check(
            "g7.canonical_runtime",
            integrity.get("canonical_runtime") == "cuttlefish_arm64_kvm",
            integrity.get("canonical_runtime"),
            "cuttlefish_arm64_kvm",
        ),
        _check("g7.variant", canonical.get("build_variant") == "user", canonical.get("build_variant"), "user"),
        _check("g7.tags", canonical.get("build_tags") == "release-keys", canonical.get("build_tags"), "release-keys"),
        _check("g7.selinux", canonical.get("selinux_mode") == "Enforcing", canonical.get("selinux_mode"), "Enforcing"),
        _check(
            "g7.immutable_partitions",
            set(canonical.get("immutable_partitions", []))
            == {"system", "system_ext", "product", "vendor", "odm"},
            canonical.get("immutable_partitions"),
            ["system", "system_ext", "product", "vendor", "odm"],
        ),
        _check("g7.independent_boot_chain", canonical.get("independent_guest_boot_chain") is True, canonical.get("independent_guest_boot_chain"), True),
        _check("g7.avb_positive", canonical.get("avb_positive_evidence_required") is True, canonical.get("avb_positive_evidence_required"), True),
        _check("g7.avb_tamper_negative", canonical.get("avb_tamper_negative_evidence_required") is True, canonical.get("avb_tamper_negative_evidence_required"), True),
        _check(
            "g7.redroid_ineligible",
            redroid.get("eligible") is False and "G7" in ineligible and "G7" not in eligible,
            {"boundary": redroid, "eligible": eligible, "ineligible": ineligible},
            "ReDroid G7 ineligible",
        ),
        _check(
            "g7.redroid_inheritance",
            redroid.get("inheritance_allowed") is False
            and redroid.get("result") == "NotApplicable",
            redroid,
            "inheritance forbidden / NotApplicable",
        ),
        _check("g12.eligible_runtime_gate", "G12_host_gpu_60hz_runtime" in eligible, eligible, "G12_host_gpu_60hz_runtime"),
        _check("g12.refresh_rate", display.get("target_refresh_rate_hz") == 60 and display.get("refresh_rate_tolerance_hz") == 1, display, "60 +/- 1 Hz"),
        _check(
            "g12.host_gpu",
            gpu.get("required_for_pass") is True
            and gpu.get("required_gpu_mode") == "host"
            and gpu.get("render_node_required") is True
            and gpu.get("hardware_acceleration_required") is True,
            gpu,
            "host GPU with render node and hardware acceleration",
        ),
        _check(
            "g12.software_renderer_policy",
            {"swiftshader", "llvmpipe", "softpipe"}.issubset(software_renderers)
            and gpu.get("swiftshader_policy") == "degraded_only_not_gate_pass",
            {"forbidden": sorted(software_renderers), "policy": gpu.get("swiftshader_policy")},
            "software renderers cannot pass",
        ),
    ]
    report = _report(
        "contract",
        checks,
        "Passing this mode proves only that the repository keeps canonical G7 separate from ReDroid and defines a fail-closed G12 runtime contract. It does not pass G7 or G12.",
    )
    report["g7"] = {
        "canonical_result": "NotRun",
        "canonical_status": "Unknown",
        "redroid_result": "NotApplicable",
        "redroid_status": "Confirmed",
        "inheritance_allowed": False,
    }
    report["g12"] = {"runtime_result": "NotRun", "runtime_status": "Unknown"}
    return report


def evaluate_g7_evidence(
    contract: Mapping[str, Any], evidence: Mapping[str, Any]
) -> dict[str, Any]:
    required = contract["integrity"]["canonical_requirements"]
    partitions = evidence.get("immutable_partitions", [])
    checks = [
        _check("artifact.identity", bool(DIGEST_IDENTITY.fullmatch(str(evidence.get("canonical_identity", "")))), "digest-addressed" if evidence.get("canonical_identity") else None, "repository@sha256:digest"),
        _check("runtime.kind", evidence.get("runtime") == contract["integrity"]["canonical_runtime"], evidence.get("runtime"), contract["integrity"]["canonical_runtime"]),
        _check("guest.architecture", evidence.get("guest_architecture") == required["guest_architecture"], evidence.get("guest_architecture"), required["guest_architecture"]),
        _check("build.variant", evidence.get("build_variant") == required["build_variant"], evidence.get("build_variant"), required["build_variant"]),
        _check("build.tags", evidence.get("build_tags") == required["build_tags"], evidence.get("build_tags"), required["build_tags"]),
        _check("selinux.mode", evidence.get("selinux_mode") == required["selinux_mode"], evidence.get("selinux_mode"), required["selinux_mode"]),
        _check("partitions.immutable", set(partitions) == set(required["immutable_partitions"]), partitions, required["immutable_partitions"]),
        _check("boot.independent", evidence.get("independent_guest_boot_chain") is True, evidence.get("independent_guest_boot_chain"), True),
        _check("avb.positive", evidence.get("avb_positive") is True, evidence.get("avb_positive"), True),
        _check("avb.tamper_negative", evidence.get("avb_tamper_negative") is True, evidence.get("avb_tamper_negative"), True),
    ]
    return _report(
        "g7-canonical-evidence",
        checks,
        "This mode can pass G7 only for the digest-addressed Cuttlefish ARM64 KVM artifact described by the evidence. No result is inherited by ReDroid.",
    )


def evaluate_g12_evidence(
    contract: Mapping[str, Any], evidence: Mapping[str, Any]
) -> dict[str, Any]:
    graphics = contract["runtime"]["graphics"]
    display_required = graphics["display"]
    gpu_required = graphics["host_gpu"]
    display = evidence.get("display", {})
    gpu = evidence.get("gpu", {})
    renderer = " ".join(
        str(gpu.get(name, ""))
        for name in ("egl_renderer", "gles_renderer", "vulkan_device")
    ).lower()
    forbidden_hits = [
        token
        for token in gpu_required["software_renderers_forbidden_for_pass"]
        if token.lower() in renderer
    ]
    refresh_rate = display.get("observed_refresh_rate_hz")
    target = display_required["target_refresh_rate_hz"]
    tolerance = display_required["refresh_rate_tolerance_hz"]
    refresh_ok = isinstance(refresh_rate, (int, float)) and abs(refresh_rate - target) <= tolerance
    checks = [
        _check("artifact.identity", bool(DIGEST_IDENTITY.fullmatch(str(evidence.get("canonical_identity", "")))), "digest-addressed" if evidence.get("canonical_identity") else None, "repository@sha256:digest"),
        _check("runtime.kind", evidence.get("runtime") == "redroid_container", evidence.get("runtime"), "redroid_container"),
        _check("runtime.architecture", evidence.get("architecture") == "arm64", evidence.get("architecture"), "arm64"),
        _check("gpu.mode", gpu.get("mode") == gpu_required["required_gpu_mode"], gpu.get("mode"), gpu_required["required_gpu_mode"]),
        _check("gpu.render_node", bool(gpu.get("render_nodes")), gpu.get("render_nodes"), "at least one host /dev/dri/renderD*"),
        _check("gpu.hardware_accelerated", gpu.get("hardware_accelerated") is True, gpu.get("hardware_accelerated"), True),
        _check("gpu.software_renderer_absent", not forbidden_hits, forbidden_hits, []),
        _check("display.size", display.get("width") == display_required["width"] and display.get("height") == display_required["height"] and display.get("dpi") == display_required["dpi"], display, {key: display_required[key] for key in ("width", "height", "dpi")}),
        _check("display.refresh_rate", refresh_ok, refresh_rate, f"{target} +/- {tolerance} Hz"),
    ]
    return _report(
        "g12-redroid-runtime-evidence",
        checks,
        "This mode proves only the observed ReDroid host-GPU and display capability for one immutable artifact/runtime pair. It does not pass or inherit G7.",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("contract", "g7-canonical-evidence", "g12-runtime-evidence"),
        required=True,
    )
    parser.add_argument(
        "--contract",
        type=Path,
        default=Path(__file__).with_name("build_contract.json"),
    )
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    if args.mode == "contract":
        report = evaluate_contract(contract)
    else:
        if args.evidence is None:
            parser.error(f"--evidence is required for {args.mode}")
        evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
        if args.mode == "g7-canonical-evidence":
            report = evaluate_g7_evidence(contract, evidence)
        else:
            report = evaluate_g12_evidence(contract, evidence)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0 if report["overall"]["result"] == "Passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
