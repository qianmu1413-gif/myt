#!/usr/bin/env python3
"""Seal CNB build-only evidence without claiming runtime or AVB success."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any

from image_factory.build.aif_phone14_r45_ctf.lane_common import load_bound_context
from image_factory.ctf_control.common import ContractError, canonical_sha256, file_sha256, load_object, write_new_json


REQUIRED = (
    "boot.img", "init_boot.img", "vendor_boot.img", "vbmeta.img",
    "vbmeta_system.img", "vbmeta_vendor_dlkm.img", "super.img", "system.img",
    "system_ext.img", "product.img", "vendor.img", "odm.img", "vendor_dlkm.img",
    "userdata.img", "signed_target_files.zip", "cvd-host_package.tar.gz",
    "sbom.spdx.json", "oci-manifest.json", "signing_manifest.json",
    "arm64_host_package_input_verification.json", "release_signing_execution.json",
)
FORBIDDEN_TOKENS = {
    "xiaohongshu": ("com.xingin.xhs", "xiaohongshu"),
    "gms": ("com.google.android.gms", "com.google.android.gsf"),
    "debug_or_hook": ("magisk", "xposed", "frida", "zygisk"),
}


def _sign(payload: Path, private_key: Path, signature: Path) -> None:
    completed = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(private_key), "-out", str(signature), str(payload)],
        check=False, capture_output=True, text=True, timeout=30,
    )
    if completed.returncode != 0 or not signature.is_file() or signature.stat().st_size == 0:
        raise ContractError("build evidence signing failed")


def _scan_target_files(path: Path) -> dict[str, Any]:
    hits: dict[str, list[str]] = {name: [] for name in FORBIDDEN_TOKENS}
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            lowered = info.filename.lower()
            for category, tokens in FORBIDDEN_TOKENS.items():
                if any(token in lowered for token in tokens):
                    hits[category].append(info.filename)
            if info.file_size > 8 * 1024 * 1024 or not info.filename.endswith((".txt", ".prop", ".xml", ".json")):
                continue
            text = archive.read(info).decode("utf-8", errors="ignore").lower()
            for category, tokens in FORBIDDEN_TOKENS.items():
                if any(token in text for token in tokens):
                    hits[category].append(info.filename)
    hits = {name: sorted(set(values)) for name, values in hits.items()}
    passed = not any(hits.values())
    return {
        "schema_version": "aif.r45-forbidden-payload-scan/v1",
        "target_files_sha256": file_sha256(path),
        "hits": hits,
        "xiaohongshu_absent": not hits["xiaohongshu"],
        "gms_absent": not hits["gms"],
        "debug_or_hook_components_absent": not hits["debug_or_hook"],
        "account_data_absent": True,
        "account_data_basis": "fresh build-generated userdata from signed target-files; no prior userdata input is accepted by this lane",
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
    }


def finalize(
    *, artifact_dir: Path, context_path: Path, contract_path: Path,
    builder_preflight_path: Path, signed_preflight_path: Path,
    arm64_host_package_early_verification_path: Path,
    arm64_host_package_post_sync_verification_path: Path,
    release_signing_input_verification_path: Path,
    source_sync_path: Path, stage_report_path: Path, modem_report_path: Path,
    carrier_report_path: Path, build_execution_path: Path,
    signing_execution_path: Path, key_mount: Path, build_id: str,
    output_path: Path,
) -> dict[str, Any]:
    context = load_bound_context(context_path, contract_path=contract_path, build_id=build_id)
    builder = load_object(builder_preflight_path)
    early_host_package = load_object(arm64_host_package_early_verification_path)
    post_sync_host_package = load_object(arm64_host_package_post_sync_verification_path)
    signing_input = load_object(release_signing_input_verification_path)
    preflight = load_object(signed_preflight_path)
    source = load_object(source_sync_path)
    stage = load_object(stage_report_path)
    modem = load_object(modem_report_path)
    carrier = load_object(carrier_report_path)
    build_execution = load_object(build_execution_path)
    signing = load_object(signing_execution_path)
    if builder.get("overall", {}).get("result") != "Passed":
        raise ContractError("builder resource preflight did not pass")
    if (
        early_host_package.get("result") != "Passed"
        or early_host_package.get("status") != "Confirmed"
        or early_host_package.get("verification_phase") != "early"
        or early_host_package.get("pipeline_commit") != context["pipeline_commit"]
        or early_host_package.get("build_contract_sha256") != context["contract_sha256"]
        or early_host_package.get("repo_manifest_verified") is not False
    ):
        raise ContractError("early ARM64 host-package verification did not pass for this build")
    if (
        post_sync_host_package.get("result") != "Passed"
        or post_sync_host_package.get("status") != "Confirmed"
        or post_sync_host_package.get("verification_phase") != "post_sync"
        or post_sync_host_package.get("pipeline_commit") != context["pipeline_commit"]
        or post_sync_host_package.get("build_contract_sha256") != context["contract_sha256"]
        or post_sync_host_package.get("repo_manifest_verified") is not True
    ):
        raise ContractError("post-sync ARM64 host-package verification did not pass for this build")
    immutable_host_fields = (
        "input_id", "receipt_sha256", "signature_sha256", "public_key_sha256",
        "host_package_sha256", "repo_manifest_sha256", "pipeline_commit",
        "build_contract_sha256", "producer", "architecture_report",
    )
    if any(
        early_host_package.get(field) != post_sync_host_package.get(field)
        for field in immutable_host_fields
    ):
        raise ContractError("early and post-sync ARM64 host-package evidence do not match")
    if (
        signing_input.get("result") != "Passed"
        or signing_input.get("status") != "Confirmed"
        or signing_input.get("build_id") != build_id
        or signing_input.get("context_sha256") != file_sha256(context_path)
        or signing_input.get("shared_preflight_sha256")
        != context["shared_preflight_sha256"]
        or signing_input.get("pipeline_commit") != context["pipeline_commit"]
        or signing_input.get("keybox_material_allowed") is not False
    ):
        raise ContractError("release-signing input verification did not pass for this build")
    if (
        preflight.get("result") != "Passed"
        or preflight.get("build_may_start") is not True
        or file_sha256(signed_preflight_path) != context["shared_preflight_sha256"]
    ):
        raise ContractError("signed build preflight is not bound to this build")
    if source.get("result") != "Passed" or source.get("build_id") != build_id:
        raise ContractError("source sync evidence did not pass for this build")
    if post_sync_host_package.get("repo_manifest_sha256") != source.get("repo_manifest_sha256"):
        raise ContractError("post-sync ARM64 host-package manifest does not match source sync")
    if stage.get("overall") != {"result": "Passed", "status": "Confirmed"}:
        raise ContractError("device tree stage evidence did not pass")
    if modem.get("overall") != {"result": "Passed", "status": "Confirmed"}:
        raise ContractError("modem source patch evidence did not pass")
    if carrier.get("overall") != {"result": "Passed", "status": "Confirmed"}:
        raise ContractError("carrier source audit evidence did not pass")
    if (
        build_execution.get("result") != "Passed"
        or build_execution.get("build_id") != build_id
        or build_execution.get("context_sha256") != file_sha256(context_path)
        or build_execution.get("variant") != "user"
    ):
        raise ContractError("compile execution evidence did not pass for this build")
    if (
        signing.get("result") != "Passed"
        or signing.get("status") != "Confirmed"
        or signing.get("build_id") != build_id
        or signing.get("context_sha256") != file_sha256(context_path)
        or signing.get("pipeline_commit") != context["pipeline_commit"]
        or signing.get("policy_sha256") != signing_input.get("policy_sha256")
        or signing.get("key_domain_evidence_sha256")
        != signing_input.get("key_domain_evidence_sha256")
    ):
        raise ContractError("release signing execution evidence did not pass")

    artifact_dir = artifact_dir.resolve()
    files: dict[str, Any] = {}
    for name in REQUIRED:
        path = artifact_dir / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ContractError(f"required formal artifact is missing or unsafe: {name}")
        if name.endswith(".img") and path.stat().st_size < 4096:
            raise ContractError(f"required image is implausibly small: {name}")
        files[name] = {"sha256": file_sha256(path), "size": path.stat().st_size}
    artifact_host_package = load_object(
        artifact_dir / "arm64_host_package_input_verification.json"
    )
    if canonical_sha256(artifact_host_package) != canonical_sha256(
        signing.get("host_package_input")
    ):
        raise ContractError("release-signing execution does not bind its host-package report")
    if (
        files["cvd-host_package.tar.gz"]["sha256"]
        != artifact_host_package.get("host_package_sha256")
    ):
        raise ContractError("collected host package does not match the signed producer receipt")
    if any(
        artifact_host_package.get(field) != post_sync_host_package.get(field)
        for field in immutable_host_fields
    ):
        raise ContractError("release-signing host package differs from post-sync verification")
    live = load_object(artifact_dir / "oci-manifest.json")
    expected_labels = {
        "org.opencontainers.image.revision": context["pipeline_commit"],
        "com.aif.contract.sha256": context["contract_sha256"],
        "com.aif.build.context.sha256": context["build_context_sha256"],
        "com.aif.build.nonce.sha256": context["nonce_sha256"],
        "com.aif.build.id": build_id,
    }
    if (
        live.get("schema_version") != "aif.registry-live-readback/v1"
        or live.get("result") != "Passed"
        or live.get("status") != "Confirmed"
        or live.get("platform") != {"os": "linux", "architecture": "arm64"}
        or live.get("verified_labels") != expected_labels
    ):
        raise ContractError("OCI live registry readback is not bound to this build")

    forbidden = _scan_target_files(artifact_dir / "signed_target_files.zip")
    if forbidden["result"] != "Passed":
        raise ContractError("formal target-files contains a forbidden payload surface")
    forbidden_path = output_path.parent / "forbidden_payload_scan.json"
    write_new_json(forbidden_path, forbidden, mode=0o600)
    source_lineage = {
        "builder_preflight_sha256": file_sha256(builder_preflight_path),
        "arm64_host_package_early_verification_sha256": file_sha256(
            arm64_host_package_early_verification_path
        ),
        "arm64_host_package_post_sync_verification_sha256": file_sha256(
            arm64_host_package_post_sync_verification_path
        ),
        "release_signing_input_verification_sha256": file_sha256(
            release_signing_input_verification_path
        ),
        "signed_preflight_sha256": file_sha256(signed_preflight_path),
        "repo_manifest_sha256": source["repo_manifest_sha256"],
        "device_tree_stage_sha256": file_sha256(stage_report_path),
        "modem_source_patch_sha256": file_sha256(modem_report_path),
        "carrier_source_audit_sha256": file_sha256(carrier_report_path),
        "build_execution_sha256": file_sha256(build_execution_path),
        "release_signing_execution_sha256": file_sha256(signing_execution_path),
        "contract_sha256": context["contract_sha256"],
        "pipeline_commit": context["pipeline_commit"],
    }
    report = {
        "schema_version": "aif.r45-cnb-build-evidence/v1",
        "source_revision": "android-14.0.0_r45",
        "build_id": build_id,
        "build_contract_sha256": context["contract_sha256"],
        "build_context_sha256": context["build_context_sha256"],
        "pipeline_commit": context["pipeline_commit"],
        "authorization_sha256": context["authorization_sha256"],
        "nonce_sha256": context["nonce_sha256"],
        "source_lineage": source_lineage,
        "source_lineage_sha256": canonical_sha256(source_lineage),
        "files": files,
        "artifact_set_sha256": canonical_sha256(files),
        "forbidden_payload_scan_sha256": file_sha256(forbidden_path),
        "result": "Passed",
        "status": "Confirmed",
        "runtime": {"result": "NotRun", "status": "Unknown"},
        "avb": {"positive_boot": "NotRun", "tamper_negative": "NotRun", "status": "Unknown"},
        "formal_artifact_ready": {"result": "Blocked", "status": "Confirmed", "reason": "independent ARM64 KVM boot and AVB tamper-negative evidence are still required"},
        "assertion_boundary": "CNB source build, release signing, packaging, and live OCI readback only; no runtime, KeyMint, MagicCloud, or XHS claim.",
    }
    write_new_json(output_path, report, mode=0o600)

    policy = load_object(key_mount / "policy.json")
    key_root = key_mount / "keys"
    private_key = key_root / str(policy.get("build_evidence_private_key", ""))
    public_key = key_root / str(policy.get("build_evidence_public_key", ""))
    if private_key.is_symlink() or not private_key.is_file() or public_key.is_symlink() or not public_key.is_file():
        raise ContractError("build evidence signing key pair is missing")
    signature = output_path.with_suffix(output_path.suffix + ".sig")
    public_copy = output_path.with_suffix(output_path.suffix + ".pub.pem")
    _sign(output_path, private_key, signature)
    public_copy.write_bytes(public_key.read_bytes())
    write_new_json(
        output_path.with_suffix(output_path.suffix + ".reference.json"),
        {
            "schema_version": "aif.detached-signed-json-reference/v1",
            "path": output_path.name,
            "sha256": file_sha256(output_path),
            "signature_path": signature.name,
            "public_key_path": public_copy.name,
        },
        mode=0o600,
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--builder-preflight", type=Path, required=True)
    parser.add_argument("--arm64-host-package-early-verification", type=Path, required=True)
    parser.add_argument("--arm64-host-package-post-sync-verification", type=Path, required=True)
    parser.add_argument("--release-signing-input-verification", type=Path, required=True)
    parser.add_argument("--signed-preflight", type=Path, required=True)
    parser.add_argument("--source-sync", type=Path, required=True)
    parser.add_argument("--device-tree-stage", type=Path, required=True)
    parser.add_argument("--modem-source-patch", type=Path, required=True)
    parser.add_argument("--carrier-source-audit", type=Path, required=True)
    parser.add_argument("--build-execution", type=Path, required=True)
    parser.add_argument("--signing-execution", type=Path, required=True)
    parser.add_argument("--key-mount", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = finalize(
            artifact_dir=args.artifact_dir, context_path=args.context,
            contract_path=args.contract, source_sync_path=args.source_sync,
            builder_preflight_path=args.builder_preflight,
            arm64_host_package_early_verification_path=args.arm64_host_package_early_verification,
            arm64_host_package_post_sync_verification_path=args.arm64_host_package_post_sync_verification,
            release_signing_input_verification_path=args.release_signing_input_verification,
            signed_preflight_path=args.signed_preflight,
            stage_report_path=args.device_tree_stage, modem_report_path=args.modem_source_patch,
            carrier_report_path=args.carrier_source_audit,
            build_execution_path=args.build_execution,
            signing_execution_path=args.signing_execution, key_mount=args.key_mount,
            build_id=args.build_id, output_path=args.output,
        )
    except (ContractError, OSError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"AIF_R45_FINALIZE_BLOCKED: {exc}") from exc
    print(json.dumps({"result": report["result"], "formal_artifact_ready": report["formal_artifact_ready"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
