#!/usr/bin/env python3
"""Release-sign r45 target-files and collect the exact formal artifact set."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path
from typing import Any

from image_factory.build.aif_phone14.collect_cnb_build_outputs import host_package_architecture
from image_factory.build.aif_phone14.scan_target_files_keys import scan as scan_target_files_keys
from image_factory.build.aif_phone14_r45_ctf.lane_common import (
    load_bound_context,
    select_one,
    validate_verified_prerequisites,
)
from image_factory.build.aif_phone14_r45_ctf.verify_arm64_host_package import verify_host_package_input
from image_factory.ctf_control.common import ContractError, file_sha256, load_object, write_new_json


IMAGE_NAMES = (
    "boot.img", "init_boot.img", "vendor_boot.img", "vbmeta.img",
    "vbmeta_system.img", "vbmeta_vendor_dlkm.img", "super.img", "system.img",
    "system_ext.img", "product.img", "vendor.img", "odm.img", "vendor_dlkm.img",
    "userdata.img",
)


def _safe_relative(root: Path, value: Any, field: str, *, private: bool = False) -> Path:
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        raise ContractError(f"{field} must be a safe relative path")
    path = root / value
    current = root
    for part in Path(value).parts:
        current /= part
        if current.is_symlink():
            raise ContractError(f"{field} cannot contain symlinks")
    if not path.is_file():
        raise ContractError(f"{field} is missing")
    if private and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ContractError(f"{field} permissions must exclude group and other")
    return path


def _key_base(root: Path, value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        raise ContractError(f"{field} must be a safe relative key base")
    base = root / value
    candidates = [Path(str(base) + suffix) for suffix in (".pk8", ".pem")]
    private_keys = [path for path in candidates if path.is_file()]
    if len(private_keys) != 1:
        raise ContractError(f"{field} private key is missing")
    private_key = private_keys[0]
    if private_key.is_symlink() or stat.S_IMODE(private_key.stat().st_mode) & 0o077:
        raise ContractError(f"{field} private key is unsafe")
    return str(base)


def _metadata_digest(target_files: Path, name: str) -> str:
    with zipfile.ZipFile(target_files) as archive:
        try:
            return hashlib.sha256(archive.read("META/" + name)).hexdigest()
        except KeyError as exc:
            raise ContractError(f"target-files is missing META/{name}") from exc


def _run(command: list[str], cwd: Path) -> None:
    completed = subprocess.run(command, cwd=cwd, check=False)
    if completed.returncode != 0:
        raise ContractError(f"release signing command failed: {Path(command[0]).name}")


def _sign_json(payload: Path, private_key: Path, signature: Path) -> None:
    completed = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(private_key), "-out", str(signature), str(payload)],
        check=False, capture_output=True, text=True, timeout=30,
    )
    if completed.returncode != 0 or not signature.is_file() or signature.stat().st_size == 0:
        raise ContractError("release signing manifest detached signature failed")


def _extract_images(image_zip: Path, output_dir: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    with zipfile.ZipFile(image_zip) as archive:
        names = set(archive.namelist())
        for name in IMAGE_NAMES:
            candidates = [candidate for candidate in (name, "IMAGES/" + name) if candidate in names]
            if len(candidates) != 1:
                raise ContractError(f"signed image archive does not contain exactly one {name}")
            payload = archive.read(candidates[0])
            if len(payload) < 4096:
                raise ContractError(f"signed image is implausibly small: {name}")
            destination = output_dir / name
            destination.write_bytes(payload)
            digests[name] = file_sha256(destination)
    return digests


def verify_release_signing_inputs(
    *, context_path: Path, preflight_path: Path, contract_path: Path,
    key_mount: Path, build_id: str,
) -> tuple[dict[str, Any], dict[str, Any], Path, Path, dict[str, Any], Path]:
    """Fail before source sync/build if the governed signing mount is incomplete."""
    context = load_bound_context(context_path, contract_path=contract_path, build_id=build_id)
    preflight = load_object(preflight_path)
    if preflight.get("result") != "Passed" or preflight.get("build_may_start") is not True:
        raise ContractError("shared signed build preflight did not pass")
    if file_sha256(preflight_path) != context["shared_preflight_sha256"]:
        raise ContractError("shared signed build preflight digest mismatch")
    if (
        preflight.get("build_context_sha256") != context["build_context_sha256"]
        or preflight.get("receipt_set_sha256") != context["receipt_set_sha256"]
    ):
        raise ContractError("shared signed build preflight binding mismatch")
    prerequisites = validate_verified_prerequisites(preflight)
    key_mount = key_mount.expanduser()
    if not key_mount.is_absolute() or key_mount.is_symlink() or not key_mount.is_dir():
        raise ContractError("release key mount is unavailable or unsafe")
    policy_path = _safe_relative(key_mount, "policy.json", "release signing policy")
    domain_path = _safe_relative(key_mount, "key-domain-evidence.json", "key-domain evidence")
    if prerequisites.get("apk_apex_release_sign_mapping", {}).get("evidence_sha256") != file_sha256(policy_path):
        raise ContractError("release signing policy is not the signed APK/APEX mapping evidence")
    if prerequisites.get("signing_key_domain_separated_from_keybox", {}).get("evidence_sha256") != file_sha256(domain_path):
        raise ContractError("release key domain is not the signed separation evidence")
    policy = load_object(policy_path)
    if (
        policy.get("schema_version") != "aif.r45-release-signing-policy/v1"
        or policy.get("profile") != "aif_phone14_ctf_release_v1"
        or policy.get("key_domain") != "aif_r45_release_signing"
        or policy.get("keybox_material_allowed") is not False
    ):
        raise ContractError("release signing policy is unsupported or permits Keybox material")
    key_root = key_mount / "keys"
    if not key_root.is_dir() or key_root.is_symlink():
        raise ContractError("release key root is missing or unsafe")
    required_private = policy.get("required_private_key_files")
    if not isinstance(required_private, list) or not required_private:
        raise ContractError("release signing policy has no required private key set")
    for relative in required_private:
        _safe_relative(key_root, relative, "release private key", private=True)

    default_key_dir = policy.get("default_key_directory")
    if not isinstance(default_key_dir, str) or Path(default_key_dir).is_absolute() or ".." in Path(default_key_dir).parts:
        raise ContractError("default_key_directory is unsafe")
    default_key_path = key_root / default_key_dir
    if not default_key_path.is_dir() or default_key_path.is_symlink():
        raise ContractError("default release key directory is missing")
    for field in ("key_mappings", "extra_apks", "extra_apex_payload_keys"):
        if not isinstance(policy.get(field), dict):
            raise ContractError(f"{field} must be an object")
    for source, destination in policy["key_mappings"].items():
        if not isinstance(source, str) or not source or "=" in source:
            raise ContractError("key mapping source is invalid")
        _key_base(key_root, destination, "key mapping destination")
    for name, key in policy["extra_apks"].items():
        if not isinstance(name, str) or not name or "=" in name or "," in name:
            raise ContractError("extra APK name is invalid")
        if key != "PRESIGNED":
            _key_base(key_root, key, "extra APK key")
    for name, key in policy["extra_apex_payload_keys"].items():
        if not isinstance(name, str) or not name or "=" in name or "," in name:
            raise ContractError("extra APEX name is invalid")
        _key_base(key_root, key, "extra APEX payload key")

    certificates = policy.get("public_certificates")
    if not isinstance(certificates, list) or not certificates:
        raise ContractError("release signing policy has no public certificate set")
    for item in certificates:
        if not isinstance(item, dict) or set(item) != {"key_id", "path"}:
            raise ContractError("public certificate entry is invalid")
        _safe_relative(key_root, item["path"], "public release certificate")
    _safe_relative(
        key_root, policy.get("signing_manifest_private_key"),
        "signing manifest private key", private=True,
    )
    _safe_relative(
        key_root, policy.get("signing_manifest_public_key"),
        "signing manifest public key",
    )
    _safe_relative(
        key_root, policy.get("build_evidence_private_key"),
        "build evidence private key", private=True,
    )
    _safe_relative(
        key_root, policy.get("build_evidence_public_key"),
        "build evidence public key",
    )
    return context, prerequisites, policy_path, domain_path, policy, key_root


def sign_and_collect(
    *, source_root: Path, dist_dir: Path, context_path: Path, preflight_path: Path,
    contract_path: Path, key_mount: Path, repo_manifest_path: Path,
    host_package_input_root: Path, host_package_input_id: str,
    host_package_trust_policy: Path, build_id: str, output_dir: Path,
) -> dict[str, Any]:
    context, _prerequisites, policy_path, domain_path, policy, key_root = (
        verify_release_signing_inputs(
            context_path=context_path, preflight_path=preflight_path,
            contract_path=contract_path, key_mount=key_mount, build_id=build_id,
        )
    )

    target_files = select_one(dist_dir, ("*target_files*.zip", "*target-files*.zip"), "unsigned target-files")
    sbom = select_one(dist_dir, ("sbom.spdx.json",), "SPDX JSON SBOM")
    host_package, host_report = verify_host_package_input(
        input_root=host_package_input_root, input_id=host_package_input_id,
        trust_policy_path=host_package_trust_policy,
        repo_manifest_path=repo_manifest_path, context_path=context_path,
        contract_path=contract_path, build_id=build_id,
    )
    sbom_payload = load_object(sbom)
    if not str(sbom_payload.get("spdxVersion", "")).startswith("SPDX-") or not isinstance(sbom_payload.get("packages"), list):
        raise ContractError("SBOM is not an SPDX JSON document")

    source_root = source_root.resolve()
    sign_tool = source_root / "build/make/tools/releasetools/sign_target_files_apks.py"
    image_tool = source_root / "build/make/tools/releasetools/img_from_target_files.py"
    if not sign_tool.is_file() or not image_tool.is_file():
        raise ContractError("pinned AOSP release signing tools are missing")
    if output_dir.exists():
        raise ContractError("formal artifact directory already exists")
    output_dir.mkdir(parents=True, mode=0o700)
    work = output_dir / ".signing-work"
    work.mkdir(mode=0o700)
    signed_target = work / "signed_target_files.zip"
    signed_images = work / "signed_images.zip"

    default_key_dir = policy.get("default_key_directory")
    if not isinstance(default_key_dir, str) or Path(default_key_dir).is_absolute() or ".." in Path(default_key_dir).parts:
        raise ContractError("default_key_directory is unsafe")
    default_key_path = key_root / default_key_dir
    if not default_key_path.is_dir() or default_key_path.is_symlink():
        raise ContractError("default release key directory is missing")
    command = [str(sign_tool), "-o", "-d", str(default_key_path)]
    mappings = policy.get("key_mappings", {})
    if not isinstance(mappings, dict):
        raise ContractError("key_mappings must be an object")
    for source, destination in sorted(mappings.items()):
        if not isinstance(source, str) or not source or "=" in source:
            raise ContractError("key mapping source is invalid")
        command.extend(["-k", source + "=" + _key_base(key_root, destination, "key mapping destination")])
    extra_apks = policy.get("extra_apks", {})
    if not isinstance(extra_apks, dict):
        raise ContractError("extra_apks must be an object")
    for name, key in sorted(extra_apks.items()):
        if not isinstance(name, str) or not name or "=" in name or "," in name:
            raise ContractError("extra APK name is invalid")
        rendered_key = "PRESIGNED" if key == "PRESIGNED" else _key_base(key_root, key, "extra APK key")
        command.extend(["--extra_apks", name + "=" + rendered_key])
    extra_apex = policy.get("extra_apex_payload_keys", {})
    if not isinstance(extra_apex, dict):
        raise ContractError("extra_apex_payload_keys must be an object")
    for name, key in sorted(extra_apex.items()):
        if not isinstance(name, str) or not name or "=" in name or "," in name:
            raise ContractError("extra APEX name is invalid")
        command.extend(["--extra_apex_payload_key", name + "=" + _key_base(key_root, key, "extra APEX payload key")])
    command.extend([str(target_files), str(signed_target)])
    _run(command, source_root)
    _run([str(image_tool), str(signed_target), str(signed_images)], source_root)

    scan = scan_target_files_keys(signed_target)
    if scan.get("result") != "Passed":
        raise ContractError("signed target-files still exposes test/dev key surfaces")
    image_digests = _extract_images(signed_images, output_dir)
    shutil.copyfile(signed_target, output_dir / "signed_target_files.zip")
    collected_host_package = output_dir / "cvd-host_package.tar.gz"
    shutil.copyfile(host_package, collected_host_package)
    if file_sha256(collected_host_package) != host_report["host_package_sha256"]:
        raise ContractError("collected ARM64 host package differs from the signed receipt")
    collected_architecture = host_package_architecture(collected_host_package)
    if (
        collected_architecture.get("result") != "Passed"
        or collected_architecture.get("architectures") != ["aarch64"]
    ):
        raise ContractError("collected Cuttlefish host package is not ARM64")
    shutil.copyfile(sbom, output_dir / "sbom.spdx.json")
    write_new_json(output_dir / "arm64_host_package_input_verification.json", host_report, mode=0o600)

    certificates = policy.get("public_certificates")
    if not isinstance(certificates, list) or not certificates:
        raise ContractError("release signing policy has no public certificate set")
    public_certificates = []
    for item in certificates:
        if not isinstance(item, dict) or set(item) != {"key_id", "path"}:
            raise ContractError("public certificate entry is invalid")
        path = _safe_relative(key_root, item["path"], "public release certificate")
        public_certificates.append({"key_id": item["key_id"], "sha256": file_sha256(path)})
    issued = dt.datetime.now(dt.timezone.utc)
    signing_manifest = {
        "schema_version": "aif.release-signing-manifest/v1",
        "profile": "aif_phone14_ctf_release_v1",
        "source_revision": "android-14.0.0_r45",
        "build_contract_sha256": context["contract_sha256"],
        "build_context_sha256": context["build_context_sha256"],
        "result": "Passed",
        "status": "Confirmed",
        "default_aosp_test_keys_absent": True,
        "signed_target_files_sha256": file_sha256(output_dir / "signed_target_files.zip"),
        "apk_apex_mapping_evidence_sha256": file_sha256(policy_path),
        "public_certificates": public_certificates,
        "artifacts": {name: image_digests[name] for name in IMAGE_NAMES if name != "userdata.img"},
        "issued_at": issued.isoformat().replace("+00:00", "Z"),
        "observed_at": issued.isoformat().replace("+00:00", "Z"),
        "expires_at": (issued + dt.timedelta(hours=24)).isoformat().replace("+00:00", "Z"),
    }
    signing_manifest_path = output_dir / "signing_manifest.json"
    write_new_json(signing_manifest_path, signing_manifest, mode=0o600)
    manifest_private = _safe_relative(
        key_root, policy.get("signing_manifest_private_key"),
        "signing manifest private key", private=True,
    )
    manifest_public = _safe_relative(
        key_root, policy.get("signing_manifest_public_key"),
        "signing manifest public key",
    )
    signature_path = output_dir / "signing_manifest.sig"
    public_path = output_dir / "signing_manifest.pub.pem"
    _sign_json(signing_manifest_path, manifest_private, signature_path)
    shutil.copyfile(manifest_public, public_path)
    write_new_json(
        output_dir / "signing_manifest.reference.json",
        {
            "schema_version": "aif.detached-signed-json-reference/v1",
            "path": "signing_manifest.json",
            "sha256": file_sha256(signing_manifest_path),
            "signature_path": "signing_manifest.sig",
            "public_key_path": "signing_manifest.pub.pem",
        },
        mode=0o600,
    )
    execution = {
        "schema_version": "aif.r45-release-signing-execution/v1",
        "source_revision": "android-14.0.0_r45",
        "build_id": build_id,
        "context_sha256": file_sha256(context_path),
        "pipeline_commit": context["pipeline_commit"],
        "policy_sha256": file_sha256(policy_path),
        "key_domain_evidence_sha256": file_sha256(domain_path),
        "unsigned_target_files_sha256": file_sha256(target_files),
        "unsigned_apkcerts_sha256": _metadata_digest(target_files, "apkcerts.txt"),
        "unsigned_apexkeys_sha256": _metadata_digest(target_files, "apexkeys.txt"),
        "signed_target_files_sha256": file_sha256(output_dir / "signed_target_files.zip"),
        "signed_apkcerts_sha256": _metadata_digest(signed_target, "apkcerts.txt"),
        "signed_apexkeys_sha256": _metadata_digest(signed_target, "apexkeys.txt"),
        "test_key_scan": scan,
        "host_package_input": host_report,
        "sbom_sha256": file_sha256(output_dir / "sbom.spdx.json"),
        "result": "Passed",
        "status": "Confirmed",
        "assertion_boundary": "This proves release-tool execution and exact collected bytes; AVB boot and tamper rejection remain NotRun/Unknown.",
    }
    write_new_json(output_dir / "release_signing_execution.json", execution, mode=0o600)
    shutil.rmtree(work)
    return execution


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--dist-dir", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--preflight", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--key-mount", type=Path, required=True)
    parser.add_argument("--repo-manifest", type=Path, required=True)
    parser.add_argument("--host-package-input-root", type=Path, required=True)
    parser.add_argument("--host-package-input-id", required=True)
    parser.add_argument("--host-package-trust-policy", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = sign_and_collect(
            source_root=args.source_root, dist_dir=args.dist_dir,
            context_path=args.context, preflight_path=args.preflight,
            contract_path=args.contract, key_mount=args.key_mount,
            repo_manifest_path=args.repo_manifest,
            host_package_input_root=args.host_package_input_root,
            host_package_input_id=args.host_package_input_id,
            host_package_trust_policy=args.host_package_trust_policy,
            build_id=args.build_id, output_dir=args.output_dir,
        )
    except (ContractError, OSError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"AIF_R45_SIGNING_BLOCKED: {exc}") from exc
    print(json.dumps({"result": result["result"], "build_id": result["build_id"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
