#!/usr/bin/env python3
"""Compile an AIF Phone 14 profile and identity into a restricted deployment input."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any


HERE = Path(__file__).resolve().parent
PROFILE_DIR = HERE.parents[1] / "profiles"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(PROFILE_DIR) not in sys.path:
    sys.path.insert(0, str(PROFILE_DIR))

from generate_ctf_identity import generate_identity  # noqa: E402
from validate_aif_phone14 import validate_profile_path as validate_canonical_profile  # noqa: E402
from validate_aif_phone14_redroid import (  # noqa: E402
    validate_profile_path as validate_redroid_profile,
)
from verify_oci_registry import verify_registry_artifact  # noqa: E402


DIGEST_IDENTITY = re.compile(r"^(.+)@(sha256:[0-9a-f]{64})$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
CANONICAL_CONTRACT_ID = "aif_phone14_android14_arm64_v2"
REDROID_CONTRACT_ID = "aif_phone14_redroid_android14_r45_provider_validation_v1"
CANONICAL_CONTRACT_SHA256 = (
    "6a8b7ee4021531aa8e25d617050f306a30fed37e804953915c5900a87eb8f1e1"
)
# Updated only when the reviewed ReDroid contract changes.
REDROID_CONTRACT_SHA256 = (
    "cb0c2eecb267f50d7f5b1e1f86a4026bb6fb4608898bdc84323d613c2fece85a"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _contract_kind(build_contract: dict[str, Any]) -> str:
    contract_id = build_contract.get("contract_id")
    target = build_contract.get("target", {})
    runtime = build_contract.get("runtime", {})
    if (
        contract_id == REDROID_CONTRACT_ID
        and build_contract.get("role") == "lifecycle_and_provider_validation_only"
        and target.get("product") == "aif_phone14_redroid"
        and target.get("variant") == "userdebug"
        and runtime.get("kind") == "redroid_container"
    ):
        return "redroid_container"
    if (
        contract_id == CANONICAL_CONTRACT_ID
        and build_contract.get("role") is None
        and target.get("product") == "aif_phone14"
        and target.get("variant") == "user"
        and runtime.get("launch", {}).get("enable_modem_simulator") is True
    ):
        return "cuttlefish_vm"
    raise ValueError("unsupported or internally inconsistent AIF build contract")


def _validate_contract_digest(build_contract_path: Path, contract_kind: str) -> None:
    expected = {
        "cuttlefish_vm": CANONICAL_CONTRACT_SHA256,
        "redroid_container": REDROID_CONTRACT_SHA256,
    }[contract_kind]
    if _sha256(build_contract_path) != expected:
        raise ValueError("build contract is not the reviewed immutable contract")


def _validate_remote_descriptor(value: Any, expected_digest: str) -> None:
    if isinstance(value, list):
        if len(value) != 1:
            raise ValueError("registry descriptor must contain exactly one manifest")
        value = value[0]
    if not isinstance(value, dict) or not isinstance(value.get("Descriptor"), dict):
        raise ValueError("registry descriptor is missing Descriptor")
    descriptor = value["Descriptor"]
    if descriptor.get("digest") != expected_digest:
        raise ValueError("registry descriptor digest mismatch")
    platform = descriptor.get("platform")
    if not isinstance(platform, dict) or (
        platform.get("os"), platform.get("architecture")
    ) != ("linux", "arm64"):
        raise ValueError("registry descriptor platform must be linux/arm64")


def _artifact_binding(
    build_contract: dict[str, Any],
    build_contract_path: Path,
    receipt_path: Path | None,
    descriptor_path: Path | None,
) -> dict[str, Any]:
    if receipt_path is None and descriptor_path is None:
        return {
            "result": "NotRun",
            "status": "Unknown",
            "canonical_identity": None,
            "runtime_availability": {"result": "NotRun", "status": "Unknown"},
        }
    if receipt_path is None or descriptor_path is None:
        raise ValueError("registry receipt and remote descriptor must be supplied together")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    expected_repository = build_contract.get("outputs", {}).get("oci_repository")
    expected_probe_repository = build_contract.get("outputs", {}).get(
        "validation_probe_repository"
    )
    identity = receipt.get("canonical_identity")
    match = DIGEST_IDENTITY.fullmatch(identity or "")
    if match is None or match.group(1) != expected_repository:
        raise ValueError("registry receipt canonical identity is outside the build contract")
    digest = match.group(2)
    checks = {
        "schema": receipt.get("schema_version") == "aif.redroid-registry-receipt/v2",
        "repository": receipt.get("repository") == expected_repository,
        "digest": receipt.get("digest") == digest,
        "scope": receipt.get("build_scope") == "smoke",
        "factory_release": receipt.get("factory_release_id")
        == build_contract.get("factory_release_id"),
        "build_contract": receipt.get("build_contract_sha256")
        == _sha256(build_contract_path),
        "pipeline_commit": bool(COMMIT.fullmatch(str(receipt.get("pipeline_commit", "")))),
        "source_seal": bool(
            re.fullmatch(
                r"[0-9a-f]{64}", str(receipt.get("source_seal_sha256", ""))
            )
        ),
        "descriptor_sha256": receipt.get("remote_manifest_descriptor_sha256")
        == _sha256(descriptor_path),
        "platform": receipt.get("platform") == {"os": "linux", "architecture": "arm64"},
        "build": receipt.get("build") == {"result": "Passed", "status": "Confirmed"},
        "runtime_unclaimed": receipt.get("runtime")
        == {"result": "NotRun", "status": "Unknown"},
        "promotion_incomplete": receipt.get("promotion_complete") is False,
    }
    failed = sorted(name for name, passed in checks.items() if not passed)
    if failed:
        raise ValueError("registry receipt validation failed: " + ", ".join(failed))
    _validate_remote_descriptor(descriptor, digest)
    expected_labels = {
        "org.opencontainers.image.revision": receipt["pipeline_commit"],
        "com.imagefactory.runtime-role": "provider-validation-only",
        "com.imagefactory.g7-inheritance": "none",
        "com.imagefactory.g7-result": "NotApplicable",
        "com.imagefactory.business-apps": "excluded",
        "com.imagefactory.build-scope": "smoke",
        "com.imagefactory.source-seal": receipt["source_seal_sha256"],
        "com.imagefactory.factory-release": receipt["factory_release_id"],
        "com.imagefactory.build-contract-sha256": receipt["build_contract_sha256"],
    }
    live_readback = verify_registry_artifact(identity, expected_labels)
    if live_readback.get("result") != "Passed" or live_readback.get("status") != "Confirmed":
        raise ValueError("live registry readback did not pass")

    probe = receipt.get("validation_probe")
    if build_contract.get("outputs", {}).get("validation_probe_required") is not True:
        raise ValueError("build contract must require the validation probe artifact")
    if not isinstance(probe, dict):
        raise ValueError("registry receipt has no validation probe binding")
    probe_identity = probe.get("canonical_identity")
    probe_match = DIGEST_IDENTITY.fullmatch(str(probe_identity or ""))
    probe_digest = probe_match.group(2) if probe_match is not None else None
    probe_apk_sha256 = probe.get("apk_sha256")
    probe_manifest_sha256 = probe.get("manifest_sha256")
    probe_descriptor_sha256 = probe.get("remote_manifest_descriptor_sha256")
    probe_checks = {
        "schema": probe.get("schema_version") == "aif.r48-probe-binding/v1",
        "repository": probe.get("repository") == expected_probe_repository,
        "identity": probe_match is not None
        and probe_match.group(1) == expected_probe_repository,
        "digest": probe.get("digest") == probe_digest,
        "main_artifact": probe.get("main_artifact_digest") == digest,
        "pipeline_commit": probe.get("pipeline_commit") == receipt.get("pipeline_commit"),
        "build_contract": probe.get("build_contract_sha256")
        == _sha256(build_contract_path),
        "apk_sha256": isinstance(probe_apk_sha256, str)
        and bool(re.fullmatch(r"[0-9a-f]{64}", probe_apk_sha256)),
        "manifest_sha256": isinstance(probe_manifest_sha256, str)
        and bool(re.fullmatch(r"[0-9a-f]{64}", probe_manifest_sha256)),
        "remote_manifest_descriptor_sha256": isinstance(
            probe_descriptor_sha256, str
        )
        and bool(re.fullmatch(r"[0-9a-f]{64}", probe_descriptor_sha256)),
    }
    failed_probe = sorted(name for name, passed in probe_checks.items() if not passed)
    if failed_probe:
        raise ValueError(
            "validation probe receipt failed: " + ", ".join(failed_probe)
        )
    expected_probe_labels = {
        "org.opencontainers.image.revision": receipt["pipeline_commit"],
        "com.imagefactory.artifact-role": "r48-capability-probe",
        "com.imagefactory.bound-main-digest": digest,
        "com.imagefactory.factory-release": receipt["factory_release_id"],
        "com.imagefactory.build-contract-sha256": receipt["build_contract_sha256"],
        "com.imagefactory.probe-apk-sha256": probe_apk_sha256,
    }
    probe_readback = verify_registry_artifact(str(probe_identity), expected_probe_labels)
    if (
        probe_readback.get("result") != "Passed"
        or probe_readback.get("status") != "Confirmed"
    ):
        raise ValueError("validation probe live registry readback did not pass")
    return {
        "result": "Passed",
        "status": "Confirmed",
        "canonical_identity": identity,
        "registry_receipt_sha256": _sha256(receipt_path),
        "remote_manifest_descriptor_sha256": _sha256(descriptor_path),
        "pipeline_commit": receipt["pipeline_commit"],
        "source_seal_sha256": receipt["source_seal_sha256"],
        "live_registry_readback": live_readback,
        "validation_probe": {
            "canonical_identity": probe_identity,
            "apk_sha256": probe_apk_sha256,
            "manifest_sha256": probe_manifest_sha256,
            "remote_manifest_descriptor_sha256": probe_descriptor_sha256,
            "live_registry_readback": probe_readback,
        },
        "runtime_availability": {"result": "NotRun", "status": "Unknown"},
        "assertion_boundary": "Receipt and remote descriptor binding passed; boot and runtime gates remain unobserved.",
    }


def _runtime_input(
    build_contract: dict[str, Any], contract_kind: str, identity: dict[str, Any]
) -> dict[str, Any]:
    runtime = build_contract["runtime"]
    if contract_kind == "redroid_container":
        boot_arguments = list(runtime["boot_arguments"])
        boot_arguments.append(f"androidboot.serialno={identity['serial']}")
        return {
            "kind": "redroid_container",
            "architecture": runtime["architecture"],
            "kvm_required": runtime["kvm_required"],
            "launch": {
                "boot_arguments": boot_arguments,
                "fresh_userdata_required": True,
            },
            "modem_state": {
                "backend": "aif_in_guest_modem_simulator",
                "identity_manifest_sha256": identity["identity_sha256"],
                "adapter_result": "NotRun",
                "adapter_status": "Unknown",
                "property_fallback_allowed": False,
            },
            "identity_handoff": {
                "serial": {
                    "mechanism": "androidboot.serialno",
                    "value": identity["serial"],
                    "runtime_result": "NotRun",
                    "runtime_status": "Unknown",
                },
                "wifi_mac": {
                    "mechanism": "provider_required",
                    "value": identity["wifi_mac"],
                    "runtime_result": "NotRun",
                    "runtime_status": "Unknown",
                },
                "bluetooth_mac": {
                    "mechanism": "provider_required",
                    "value": identity["bluetooth_mac"],
                    "runtime_result": "NotRun",
                    "runtime_status": "Unknown",
                },
            },
        }

    if contract_kind != "cuttlefish_vm":
        raise ValueError("unsupported runtime contract")
    launch = runtime["launch"]
    return {
        "kind": "cuttlefish_vm",
        "architecture": "arm64",
        "launch": {
            "gpu_mode": launch["gpu_mode"],
            "display0": launch["display0"],
            "cpus": launch["cpus"],
            "memory_mb": launch["memory_mb"],
            "enable_modem_simulator": launch["enable_modem_simulator"],
            "modem_simulator_count": launch["modem_simulator_count"],
            "start_webrtc": launch["start_webrtc"],
        },
        "modem_state": {
            "backend": "cuttlefish_modem_simulator",
            "identity_manifest_sha256": identity["identity_sha256"],
            "adapter_result": "NotRun",
            "adapter_status": "Unknown",
            "property_fallback_allowed": False,
        },
    }


def compile_instance(
    profile_path: Path,
    recipe_path: Path,
    build_contract_path: Path,
    instance_id: str,
    generation: int,
    registry_receipt_path: Path | None = None,
    remote_descriptor_path: Path | None = None,
) -> dict[str, Any]:
    build_contract = json.loads(build_contract_path.read_text(encoding="utf-8"))
    contract_kind = _contract_kind(build_contract)
    _validate_contract_digest(build_contract_path, contract_kind)
    if contract_kind == "redroid_container":
        profile_report = validate_redroid_profile(profile_path, build_contract_path)
    else:
        profile_report = validate_canonical_profile(profile_path)
    if profile_report["overall"]["result"] != "Passed":
        raise ValueError("AIF Phone 14 profile contract is invalid")
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    if contract_kind == "redroid_container":
        canonical_profile_path = (
            profile_path.parent / profile["canonical_profile"]["path"]
        ).resolve()
        canonical_profile = json.loads(canonical_profile_path.read_text(encoding="utf-8"))
        profile_gates = canonical_profile["validation_gates"]
    else:
        profile_gates = profile["validation_gates"]
    recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    if recipe.get("profile_id") != profile.get("profile_id"):
        raise ValueError("identity recipe profile_id does not match the device profile")
    target = build_contract.get("target", {})
    if target.get("profile_id", target.get("product")) != profile.get("profile_id"):
        raise ValueError("build contract product does not match the device profile")
    identity = generate_identity(recipe, instance_id, generation)
    identity["recipe_sha256"] = _sha256(recipe_path)
    runtime_input = _runtime_input(build_contract, contract_kind, identity)
    artifact_binding = _artifact_binding(
        build_contract,
        build_contract_path,
        registry_receipt_path,
        remote_descriptor_path,
    )
    eligible_gates = build_contract.get("gates", {}).get("eligible")
    if not isinstance(eligible_gates, list):
        eligible_gates = profile_gates
    return {
        "schema_version": "aif.instance-deployment-input/v1",
        "classification": "restricted_instance_configuration",
        "profile": {
            "id": profile["profile_id"],
            "version": profile["profile_version"],
            "identity_namespace": "historical_aosp_test_baseline",
            "promotion_eligible": False,
            "sha256": _sha256(profile_path),
            "runtime_role": profile.get("role", "canonical_candidate"),
            "canonical_artifact_inherited": contract_kind == "cuttlefish_vm",
            "dependency_sha256": profile_report.get("dependency_sha256", {}),
            "reference_scope": profile_report.get("reference_scope"),
        },
        "build_contract": {
            "id": build_contract["contract_id"],
            "sha256": _sha256(build_contract_path),
            "artifact_binding": artifact_binding,
        },
        "instance": {
            "id": instance_id,
            "generation": generation,
            "identity": identity,
        },
        "runtime": runtime_input,
        "validation": {
            "profile_gates": profile_gates,
            "runtime_eligible_gates": eligible_gates,
            "result": "NotRun",
            "status": "Unknown",
        },
        "safety": {
            "generated_msisdn_external_use_allowed": False,
            "business_apps_bundled": False,
            "business_userdata_allowed": False,
            "a16_input_allowed": False,
        },
        "assertion_boundary": (
            "This file is an instance input. It does not prove artifact availability, "
            "modem-state translation, Android Telephony exposure, boot or any gate."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--generation", type=int, default=0)
    parser.add_argument("--profile", type=Path, default=PROFILE_DIR / "aif_phone14.json")
    parser.add_argument("--recipe", type=Path, default=PROFILE_DIR / "aif_phone14_identity_recipe.json")
    parser.add_argument("--build-contract", type=Path, default=HERE / "build_contract.json")
    parser.add_argument("--registry-receipt", type=Path)
    parser.add_argument("--remote-descriptor", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = compile_instance(
        args.profile.resolve(),
        args.recipe.resolve(),
        args.build_contract.resolve(),
        args.instance_id,
        args.generation,
        args.registry_receipt.resolve() if args.registry_receipt else None,
        args.remote_descriptor.resolve() if args.remote_descriptor else None,
    )
    rendered = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite deployment input: {args.output}") from exc
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(rendered)
    receipt = {
        "schema_version": "aif.restricted-output-receipt/v1",
        "kind": "instance_deployment_input",
        "output_sha256": hashlib.sha256(rendered.encode()).hexdigest(),
        "identity_sha256": manifest["instance"]["identity"]["identity_sha256"],
        "raw_identifiers_emitted_to_stdout": False,
        "result": "Passed",
        "status": "Confirmed",
    }
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
