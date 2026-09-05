#!/usr/bin/env python3
"""Compile a restricted r45 CTF instance from a formal artifact and frozen profile."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import stat
from pathlib import Path
from typing import Any

from image_factory.ctf_control.artifact import REQUIRED_ARTIFACTS
from image_factory.ctf_control.common import ContractError, canonical_sha256, ensure_outside_repository, file_sha256, load_object, require_sha256, verify_signed_json_receipt_with_digests, write_new_json
from image_factory.ctf_control.ctf_attestation import issue_instance_keybox, validate_authority, validate_identity_sources
from image_factory.ctf_control.identity_lifecycle import create_identity


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTRACT = HERE / "build_contract.json"
CONTRACT_SHA256 = "d7a4f438ca0c5383ae5526a14353d0a1d4fb58acee05cdb7e06131487164ecb9"
MATRIX = ROOT / "image_factory/ctf_control/config/profile_matrix.v1.json"
RECIPE = ROOT / "image_factory/profiles/aif_phone14_identity_recipe.json"
SEALED_ROOT = Path(os.environ.get("AIF_CTF_SEALED_ROOT", "/sealed/aif")).expanduser().resolve()
GLOBAL_COLLISION_INDEX = SEALED_ROOT / "identity-collision-index.json"
GLOBAL_KEYBOX_ISSUANCE_INDEX = SEALED_ROOT / "keybox-issuance-index.json"
INSTANCE_COMPILER_TRUST = HERE / "instance_compiler_trust.v1.json"
INSTANCE_COMPILER_TRUST_SHA256 = "253cc62a14819f9c6ccf7e6b056376736c4099d28151d0fb6266f7df0915628d"
ATTESTATION_TRUST = ROOT / "image_factory/ctf_control/config/ctf_attestation_trust.v1.json"
ATTESTATION_TRUST_SHA256 = "00eed92f07152948934317842ebbbae49785d56d3591d359a62c85d18ba3b2f4"


def _passed(value: Any) -> bool:
    return isinstance(value, dict) and value.get("result") == "Passed" and value.get("status") == "Confirmed"


def _reserve_deployment_output(path: Path) -> tuple[int, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ContractError("deployment output cannot be a symbolic link")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600)
    except FileExistsError as exc:
        raise ContractError("deployment output already exists") from exc
    except OSError as exc:
        raise ContractError("cannot reserve deployment output before instance state changes") from exc
    try:
        details = os.fstat(descriptor)
        return details.st_dev, details.st_ino
    finally:
        os.close(descriptor)


def _commit_deployment_output(
    path: Path, value: dict[str, Any], reservation: tuple[int, int]
) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(16)}.tmp")
    try:
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
    except OSError as exc:
        raise ContractError("deployment output temporary file cannot be created") from exc
    try:
        try:
            remaining = memoryview(payload.encode("utf-8"))
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise ContractError("deployment output commit was incomplete")
                remaining = remaining[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        reserved = os.stat(path, follow_symlinks=False)
        if (
            (reserved.st_dev, reserved.st_ino) != reservation
            or not stat.S_ISREG(reserved.st_mode)
            or reserved.st_uid != os.getuid()
            or reserved.st_nlink != 1
            or stat.S_IMODE(reserved.st_mode) != 0o600
            or reserved.st_size != 0
        ):
            raise ContractError("deployment output reservation changed before commit")
        os.replace(temporary, path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    finally:
        if temporary.exists():
            temporary.unlink()


def _verify_formal_artifact(
    *, manifest_path: Path, signature_path: Path, public_key_path: Path,
    trusted_public_key_sha256: set[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    manifest_file = ensure_outside_repository(manifest_path, ROOT)
    signature_file = ensure_outside_repository(signature_path, ROOT)
    public_key_file = ensure_outside_repository(public_key_path, ROOT)
    manifest, signed_digests = verify_signed_json_receipt_with_digests(
        receipt_path=manifest_file,
        signature_path=signature_file,
        public_key_path=public_key_file,
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    files = manifest.get("files")
    if (
        manifest.get("schema_version") != "aif.artifact-manifest/v1"
        or manifest.get("source_revision") != "android-14.0.0_r45"
        or manifest.get("product") != "AIF Phone 14"
        or manifest.get("variant") != "formal"
        or manifest.get("runtime_target") != "independent_arm64_kvm"
        or manifest.get("build_contract_sha256") != CONTRACT_SHA256
        or not all(_passed(manifest.get(name)) for name in (
            "signing_gate", "avb_gate", "forbidden_payload_gate", "formal_artifact_ready"
        ))
        or not isinstance(files, dict)
        or set(files) != set(REQUIRED_ARTIFACTS)
    ):
        raise ContractError("signed artifact manifest is not a complete formal r45 artifact")
    for name, record in files.items():
        if (
            not isinstance(record, dict)
            or set(record) != {"sha256", "size"}
            or require_sha256(record.get("sha256"), f"artifact {name} sha256") != record["sha256"]
            or isinstance(record.get("size"), bool)
            or not isinstance(record.get("size"), int)
            or record["size"] <= 0
        ):
            raise ContractError(f"signed artifact record is malformed: {name}")
    if manifest.get("artifact_set_sha256") != canonical_sha256(files):
        raise ContractError("signed artifact-set digest mismatch")
    signed_images = {
        name: files[name]["sha256"]
        for name in sorted(REQUIRED_ARTIFACTS)
        if name.endswith(".img") and name != "userdata.img"
    }
    if manifest.get("signed_partition_set_sha256") != canonical_sha256(signed_images):
        raise ContractError("signed partition-set digest mismatch")
    require_sha256(manifest.get("source_lineage_sha256"), "source lineage sha256")
    require_sha256(manifest.get("build_context_sha256"), "build context sha256")
    claims = manifest.get("claims")
    if not isinstance(claims, dict) or any(
        claims.get(name) is not False
        for name in ("oem_certification", "gsma_assignment", "google_certification", "carrier_certification")
    ):
        raise ContractError("formal artifact makes an unsupported certification claim")
    return manifest, {
        "manifest_sha256": signed_digests["receipt_sha256"],
        "signature_sha256": signed_digests["signature_sha256"],
        "signer_public_key_sha256": signed_digests["public_key_sha256"],
    }


def compile_instance(
    *, artifact_manifest_path: Path, artifact_manifest_signature_path: Path,
    artifact_manifest_public_key_path: Path, trusted_artifact_public_key_sha256: set[str],
    profile_id: str, instance_id: str, generation: int,
    collision_index_path: Path, restricted_identity_path: Path, public_identity_manifest_path: Path,
    attestation_authority_dir: Path, trusted_ctf_authorities: set[tuple[str, str, str]],
    keybox_output_dir: Path, keybox_issuance_index_path: Path, keybox_validity_days: int,
    output_path: Path,
) -> dict[str, Any]:
    if file_sha256(CONTRACT) != CONTRACT_SHA256:
        raise ContractError("r45 build contract digest changed without review")
    contract = load_object(CONTRACT)
    if (
        contract.get("schema_version") != "aif.phone14-r45-ctf-build-contract/v1"
        or contract.get("source", {}).get("revision") != "android-14.0.0_r45"
        or contract.get("product", {}).get("product") != "aif_phone14"
    ):
        raise ContractError("r45 build contract is inconsistent")
    artifact, artifact_proof = _verify_formal_artifact(
        manifest_path=artifact_manifest_path,
        signature_path=artifact_manifest_signature_path,
        public_key_path=artifact_manifest_public_key_path,
        trusted_public_key_sha256=trusted_artifact_public_key_sha256,
    )
    if collision_index_path.resolve() != GLOBAL_COLLISION_INDEX:
        raise ContractError("instance compilation requires the sealed global collision index")
    if keybox_issuance_index_path.resolve() != GLOBAL_KEYBOX_ISSUANCE_INDEX:
        raise ContractError("instance compilation requires the sealed global Keybox issuance index")
    for path in (restricted_identity_path, public_identity_manifest_path, keybox_output_dir, output_path):
        ensure_outside_repository(path, ROOT)
    validate_authority(
        repository=ROOT,
        authority_dir=attestation_authority_dir,
        trusted_ctf_authorities=trusted_ctf_authorities,
        minimum_validity_days=keybox_validity_days,
    )
    deployment_reservation = _reserve_deployment_output(output_path)
    identity_inputs_exist = (restricted_identity_path.exists(), public_identity_manifest_path.exists())
    if any(identity_inputs_exist):
        if not all(identity_inputs_exist):
            raise ContractError("instance retry found an incomplete identity pair")
        identity_manifest = validate_identity_sources(
            identity_path=public_identity_manifest_path,
            restricted_identity_path=restricted_identity_path,
            collision_index_path=collision_index_path,
            profile_id=profile_id,
            instance_id=instance_id,
            generation=generation,
        )
    else:
        identity_manifest = create_identity(
            matrix_path=MATRIX, recipe_template_path=RECIPE, profile_id=profile_id,
            instance_id=instance_id, generation=generation,
            collision_index_path=collision_index_path,
            restricted_identity_path=restricted_identity_path,
            public_manifest_path=public_identity_manifest_path,
        )
    try:
        keybox_issuance = issue_instance_keybox(
            repository=ROOT,
            authority_dir=attestation_authority_dir,
            identity_manifest_path=public_identity_manifest_path,
            restricted_identity_path=restricted_identity_path,
            collision_index_path=collision_index_path,
            issuance_index_path=keybox_issuance_index_path,
            trusted_ctf_authorities=trusted_ctf_authorities,
            profile_id=profile_id,
            instance_id=instance_id,
            generation=generation,
            output_dir=keybox_output_dir,
            validity_days=keybox_validity_days,
        )
    except Exception as exc:
        failure_path = output_path.with_name(output_path.name + ".failed.json")
        if not failure_path.exists():
            write_new_json(
                failure_path,
                {
                    "schema_version": "aif.r45-ctf-instance-preparation-failure/v1",
                    "result": "Failed",
                    "status": "Confirmed",
                    "phase": "keybox_issuance",
                    "profile_id": profile_id,
                    "instance_id_sha256": canonical_sha256(instance_id),
                    "generation": generation,
                    "identity_sha256": identity_manifest["identity_sha256"],
                    "reason": str(exc),
                    "recovery": "retry exact identity only if issuance ledger is unconsumed; otherwise increment generation",
                },
                mode=0o600,
            )
        raise
    keybox_binding_path = keybox_output_dir / "keybox_binding_manifest.json"
    keybox_binding = load_object(keybox_binding_path)
    if (
        keybox_binding.get("keybox_verified", {}).get("result") != "Blocked"
        or keybox_binding.get("layers", {}).get("file_integrity", {}).get("result") != "Passed"
    ):
        raise ContractError("new CTF Keybox must pass intake and remain blocked before runtime")
    deployment = {
        "schema_version": "aif.r45-ctf-instance/v1",
        "allowed_environment": "authorized_isolated_ctf",
        "build_contract_sha256": CONTRACT_SHA256,
        "artifact": {
            **artifact_proof,
            "artifact_set_sha256": artifact.get("artifact_set_sha256"),
            "source_lineage_sha256": artifact.get("source_lineage_sha256"),
            "signed_partition_set_sha256": artifact.get("signed_partition_set_sha256"),
            "runtime_target": artifact.get("runtime_target"),
        },
        "profile_id": profile_id,
        "instance_id_sha256": canonical_sha256(instance_id),
        "generation": generation,
        "identity_manifest_sha256": file_sha256(public_identity_manifest_path),
        "identity_manifest_canonical_sha256": canonical_sha256(identity_manifest),
        "identity_sha256": identity_manifest["identity_sha256"],
        "keybox": {
            "issuance_manifest_sha256": file_sha256(keybox_output_dir / "issuance_manifest.json"),
            "issuance_manifest_signature_sha256": file_sha256(keybox_output_dir / "issuance_manifest.sig"),
            "issuance_reference_sha256": file_sha256(keybox_output_dir / "issuance_manifest.reference.json"),
            "binding_manifest_sha256": canonical_sha256(keybox_binding),
            "binding_manifest_file_sha256": file_sha256(keybox_binding_path),
            "identity_manifest_sha256": keybox_issuance["binding"]["identity_manifest_sha256"],
            "identity_sha256": keybox_issuance["binding"]["identity_sha256"],
            "provisioning_state": keybox_issuance["provisioning_state"],
            "runtime_eligible": keybox_issuance["runtime_eligible"],
            "security_level": "SOFTWARE",
            "keymint_loaded": False,
            "keybox_verified": "Blocked",
            "private_material_bundled": False,
            "oem_or_google_trust_claimed": False,
        },
        "runtime_requirements": contract["runtime_requirements"],
        "business_apps_bundled": False,
        "account_data_bundled": False,
        "result": "Passed", "status": "Confirmed",
        "assertion_boundary": "Compilation binds project-owned CTF material; KeyMint load, boot, MagicCloud, and XHS gates remain NotRun.",
    }
    try:
        _commit_deployment_output(output_path, deployment, deployment_reservation)
    except Exception as exc:
        failure_path = output_path.with_name(output_path.name + ".failed.json")
        if not failure_path.exists():
            write_new_json(
                failure_path,
                {
                    "schema_version": "aif.r45-ctf-instance-preparation-failure/v1",
                    "result": "Failed", "status": "Confirmed",
                    "phase": "deployment_commit",
                    "profile_id": profile_id,
                    "instance_id_sha256": canonical_sha256(instance_id),
                    "generation": generation,
                    "identity_sha256": identity_manifest["identity_sha256"],
                    "reason": str(exc),
                    "recovery": "the generation is consumed; preserve evidence and increment generation after storage repair",
                },
                mode=0o600,
            )
        raise
    return deployment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-manifest", type=Path, required=True)
    parser.add_argument("--artifact-manifest-signature", type=Path, required=True)
    parser.add_argument("--artifact-manifest-public-key", type=Path, required=True)
    parser.add_argument("--profile-id", required=True)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--generation", type=int, required=True)
    parser.add_argument("--collision-index", type=Path, default=GLOBAL_COLLISION_INDEX)
    parser.add_argument("--restricted-identity", type=Path, required=True)
    parser.add_argument("--public-identity-manifest", type=Path, required=True)
    parser.add_argument("--attestation-authority-dir", type=Path, required=True)
    parser.add_argument("--keybox-output-dir", type=Path, required=True)
    parser.add_argument("--keybox-issuance-index", type=Path, default=GLOBAL_KEYBOX_ISSUANCE_INDEX)
    parser.add_argument("--keybox-validity-days", type=int, default=30)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if file_sha256(INSTANCE_COMPILER_TRUST) != INSTANCE_COMPILER_TRUST_SHA256:
        raise ContractError("instance compiler trust policy changed without review")
    trust = load_object(INSTANCE_COMPILER_TRUST)
    if trust.get("schema_version") != "aif.r45-instance-compiler-trust/v1":
        raise ContractError("unsupported instance compiler trust policy")
    trusted_artifact_keys = set(trust.get("artifact_manifest_public_key_sha256", []))
    if not trusted_artifact_keys:
        raise ContractError("no formal artifact-manifest signer is approved")
    if trust.get("result") != "Passed" or trust.get("status") != "Confirmed":
        raise ContractError("instance compiler trust policy is not approved")
    for digest in trusted_artifact_keys:
        require_sha256(digest, "artifact manifest trust key")
    if file_sha256(ATTESTATION_TRUST) != ATTESTATION_TRUST_SHA256:
        raise ContractError("CTF attestation trust policy changed without review")
    attestation_trust = load_object(ATTESTATION_TRUST)
    authority_entries = attestation_trust.get("authorities")
    if attestation_trust.get("schema_version") != "aif.ctf-attestation-trust/v1" or not isinstance(authority_entries, list) or not authority_entries:
        raise ContractError("no project CTF attestation authority is approved and pinned")
    if attestation_trust.get("result") != "Passed" or attestation_trust.get("status") != "Confirmed":
        raise ContractError("CTF attestation trust policy is not approved")
    trusted_authorities: set[tuple[str, str, str]] = set()
    for entry in authority_entries:
        if not isinstance(entry, dict) or set(entry) != {"authority_id", "public_key_spki_sha256", "certificate_sha256_fingerprint"}:
            raise ContractError("CTF attestation trust policy contains a malformed authority")
        trusted_authorities.add((
            entry["authority_id"],
            require_sha256(entry["public_key_spki_sha256"], "CTF attestation authority SPKI"),
            require_sha256(entry["certificate_sha256_fingerprint"], "CTF attestation authority certificate"),
        ))
    result = compile_instance(
        artifact_manifest_path=args.artifact_manifest,
        artifact_manifest_signature_path=args.artifact_manifest_signature,
        artifact_manifest_public_key_path=args.artifact_manifest_public_key,
        trusted_artifact_public_key_sha256=trusted_artifact_keys,
        profile_id=args.profile_id,
        instance_id=args.instance_id, generation=args.generation,
        collision_index_path=args.collision_index,
        restricted_identity_path=args.restricted_identity,
        public_identity_manifest_path=args.public_identity_manifest,
        attestation_authority_dir=args.attestation_authority_dir,
        trusted_ctf_authorities=trusted_authorities,
        keybox_output_dir=args.keybox_output_dir,
        keybox_issuance_index_path=args.keybox_issuance_index,
        keybox_validity_days=args.keybox_validity_days,
        output_path=args.output,
    )
    print(json.dumps({"result": result["result"], "instance_id_sha256": result["instance_id_sha256"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
