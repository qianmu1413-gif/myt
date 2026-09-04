#!/usr/bin/env python3
"""Fail-closed build preflight and signed artifact manifest creation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import ContractError, canonical_sha256, file_sha256, load_object, verdict, write_new_json


ARTIFACT_SCHEMA = "aif.artifact-manifest/v1"
BUILD_RECEIPT_NAMES = {
    "cnb_budget_live",
    "cross_build_cache_persistent",
    "apk_apex_release_sign_mapping",
    "signing_key_domain_separated_from_keybox",
    "arm64_kvm_present",
    "drm_render_node_present",
}
REQUIRED_ARTIFACTS = (
    "boot.img",
    "init_boot.img",
    "vendor_boot.img",
    "vbmeta.img",
    "vbmeta_system.img",
    "vbmeta_vendor_dlkm.img",
    "super.img",
    "system.img",
    "system_ext.img",
    "product.img",
    "vendor.img",
    "odm.img",
    "vendor_dlkm.img",
    "userdata.img",
    "signed_target_files.zip",
    "cvd-host_package.tar.gz",
    "sbom.spdx.json",
    "oci-manifest.json",
    "signing_manifest.json",
)


def evaluate_build_preconditions(document: dict[str, Any], repository: Path) -> dict[str, Any]:
    if document.get("schema_version") != "aif.ctf-build-preconditions/v1":
        raise ContractError("unsupported build preconditions")
    if document.get("source_revision") != "android-14.0.0_r45":
        raise ContractError("formal source revision must remain android-14.0.0_r45")
    if document.get("sync_retry_limit") != 2:
        raise ContractError("sync retry limit must remain exactly 2")
    receipts = document.get("required_receipts")
    if not isinstance(receipts, dict) or set(receipts) != BUILD_RECEIPT_NAMES:
        raise ContractError("build preconditions must contain the exact frozen receipt set")
    checks: dict[str, Any] = {}
    for name in sorted(BUILD_RECEIPT_NAMES):
        receipt = receipts[name]
        passed = False
        reason = "receipt_not_supplied"
        if isinstance(receipt, dict):
            relative = receipt.get("path")
            expected = receipt.get("sha256")
            if isinstance(relative, str) and relative and not Path(relative).is_absolute():
                path = (repository / relative).resolve()
                if repository.resolve() in path.parents and path.is_file():
                    if isinstance(expected, str) and len(expected) == 64 and file_sha256(path) == expected:
                        payload = load_object(path)
                        passed = (
                            payload.get("schema_version") == "aif.ctf-prerequisite-receipt/v1"
                            and payload.get("capability") == name
                            and payload.get("result") == "Passed"
                            and payload.get("status") == "Confirmed"
                            and isinstance(payload.get("evidence_sha256"), str)
                            and len(payload["evidence_sha256"]) == 64
                            and isinstance(payload.get("observed_at"), str)
                            and isinstance(payload.get("producer"), str)
                            and bool(payload["producer"])
                        )
                        reason = "receipt_passed" if passed else "receipt_did_not_pass"
                    else:
                        reason = "receipt_digest_mismatch"
                else:
                    reason = "receipt_missing_or_outside_repository"
        checks[name] = verdict("Passed" if passed else "Blocked", "Confirmed", reason=reason)
    authorization = document.get("build_authorization")
    authorized = (
        isinstance(authorization, dict)
        and authorization.get("schema_version") == "aif.ctf-one-shot-build-authorization/v1"
        and authorization.get("approved") is True
        and authorization.get("source_revision") == "android-14.0.0_r45"
        and isinstance(authorization.get("build_nonce"), str)
        and len(authorization["build_nonce"]) >= 16
        and authorization.get("signature_verified") is True
    )
    checks["explicit_build_authorization"] = verdict(
        "Passed" if authorized else "Blocked", "Confirmed",
        build_nonce_sha256=canonical_sha256(authorization.get("build_nonce")) if authorized else None,
    )
    ready = bool(checks) and all(item["result"] == "Passed" for item in checks.values())
    return {
        "schema_version": "aif.ctf-build-preflight-report/v1",
        "source_revision": document["source_revision"],
        "checks": checks,
        "build_may_start": ready,
        "result": "Passed" if ready else "Blocked",
        "status": "Confirmed",
        "sync_retry_limit": document.get("sync_retry_limit"),
        "single_controlled_formal_build": True,
    }


def create_artifact_manifest(
    *,
    artifact_dir: Path,
    build_receipt_path: Path,
    output_path: Path,
    runtime_target: str,
    variant: str,
) -> dict[str, Any]:
    if runtime_target not in {"independent_arm64_kvm", "magiccloud_v3"}:
        raise ContractError("unsupported runtime target")
    if variant not in {"diagnostic", "formal"}:
        raise ContractError("unsupported image variant")
    receipt = load_object(build_receipt_path)
    if (
        receipt.get("schema_version") != "aif.ctf-formal-build-receipt/v1"
        or receipt.get("result") != "Passed"
        or receipt.get("status") != "Confirmed"
        or receipt.get("source_revision") != "android-14.0.0_r45"
    ):
        raise ContractError("build receipt is not a confirmed r45 success")
    files: dict[str, Any] = {}
    missing: list[str] = []
    for name in REQUIRED_ARTIFACTS:
        path = artifact_dir / name
        if not path.is_file():
            missing.append(name)
            continue
        files[name] = {"sha256": file_sha256(path), "size": path.stat().st_size}
    if missing:
        raise ContractError("artifact set is incomplete: " + ", ".join(missing))

    signing = load_object(artifact_dir / "signing_manifest.json")
    signed_images = signing.get("artifacts", {})
    required_signed_images = {
        name for name in REQUIRED_ARTIFACTS if name.endswith(".img") and name != "userdata.img"
    }
    signing_passed = (
        signing.get("schema_version") == "aif.release-signing-manifest/v1"
        and signing.get("profile") == "aif_phone14_ctf_release_v1"
        and signing.get("result") == "Passed"
        and signing.get("status") == "Confirmed"
        and signing.get("default_aosp_test_keys_absent") is True
        and signing.get("signed_target_files_sha256") == files["signed_target_files.zip"]["sha256"]
        and isinstance(signed_images, dict)
        and required_signed_images <= set(signed_images)
        and all(signed_images[name] == files[name]["sha256"] for name in required_signed_images)
    )
    avb = receipt.get("avb", {})
    source_lineage_sha256 = receipt.get("source_lineage_sha256")
    if not isinstance(source_lineage_sha256, str) or len(source_lineage_sha256) != 64 or any(character not in "0123456789abcdef" for character in source_lineage_sha256):
        raise ContractError("build receipt has no source lineage digest")
    avb_passed = (
        isinstance(avb, dict)
        and avb.get("positive_boot") == "Passed"
        and avb.get("tamper_negative") == "Passed"
    )
    forbidden = receipt.get("forbidden_payload_scan", {})
    payload_clean = (
        isinstance(forbidden, dict)
        and forbidden.get("xiaohongshu_absent") is True
        and forbidden.get("account_data_absent") is True
        and forbidden.get("gms_absent") is True
        and (
            variant != "formal"
            or forbidden.get("debug_or_hook_components_absent") is True
        )
    )
    formal_gate = signing_passed and avb_passed and payload_clean and variant == "formal"
    manifest = {
        "schema_version": ARTIFACT_SCHEMA,
        "source_revision": "android-14.0.0_r45",
        "product": "AIF Phone 14",
        "variant": variant,
        "runtime_target": runtime_target,
        "build_receipt_sha256": file_sha256(build_receipt_path),
        "files": files,
        "artifact_set_sha256": canonical_sha256(files),
        "signed_partition_set_sha256": canonical_sha256(
            {name: files[name]["sha256"] for name in sorted(required_signed_images)}
        ),
        "source_lineage_sha256": source_lineage_sha256,
        "signing_gate": verdict("Passed" if signing_passed else "Failed", "Confirmed"),
        "avb_gate": verdict("Passed" if avb_passed else "Failed", "Confirmed"),
        "forbidden_payload_gate": verdict("Passed" if payload_clean else "Failed", "Confirmed"),
        "formal_artifact_ready": verdict(
            "Passed" if formal_gate else "Failed", "Confirmed"
        ),
        "claims": {
            "oem_certification": False,
            "gsma_assignment": False,
            "google_certification": False,
            "carrier_certification": False,
        },
    }
    write_new_json(output_path, manifest)
    return manifest
