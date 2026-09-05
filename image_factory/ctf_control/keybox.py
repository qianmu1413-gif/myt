#!/usr/bin/env python3
"""Audit and bind user-supplied CTF Keybox material without copying private keys."""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .common import (
    ContractError,
    canonical_sha256,
    ensure_outside_repository,
    file_sha256,
    load_object_bytes,
    read_regular_file_once,
    require_sha256,
    verify_signed_json_receipt_with_digests,
    verdict,
    write_new_json,
)


AUTH_SCHEMA = "aif.keybox-authorization/v1"
AUTH_SCHEMA_V2 = "aif.keybox-authorization/v2"
BINDING_SCHEMA = "aif.keybox-binding-manifest/v1"
RUNTIME_SCHEMA = "aif.keybox-runtime-evidence/v1"
VERIFIER_RECEIPT_SCHEMA = "aif.keybox-verifier-receipt/v1"
REQUIRED_NEGATIVE_TESTS = {
    "wrong_challenge", "modified_keybox", "expired_or_revoked_certificate",
    "wrong_profile_or_instance", "old_generation_after_restore",
}
PEM_CERTIFICATE = re.compile(
    rb"-----BEGIN CERTIFICATE-----\s+.+?-----END CERTIFICATE-----\s*", re.DOTALL
)


def _parse_time(value: Any, field: str) -> dt.datetime:
    if not isinstance(value, str):
        raise ContractError(f"{field} must be an ISO-8601 timestamp")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ContractError(f"{field} must include a timezone")
    return parsed.astimezone(dt.timezone.utc)


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command, capture_output=True, text=True, timeout=20, check=False
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ContractError("OpenSSL is required for Keybox certificate audit") from exc


def _certificate_audit(chain_path: Path) -> dict[str, Any]:
    blocks = PEM_CERTIFICATE.findall(chain_path.read_bytes())
    if not blocks:
        raise ContractError("certificate chain contains no PEM certificates")
    certificates: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="aif-keybox-cert-") as temporary:
        root = Path(temporary)
        paths: list[Path] = []
        for index, block in enumerate(blocks):
            path = root / f"cert-{index}.pem"
            path.write_bytes(block)
            paths.append(path)
            result = _run(
                [
                    "openssl",
                    "x509",
                    "-in",
                    str(path),
                    "-noout",
                    "-fingerprint",
                    "-sha256",
                    "-serial",
                    "-subject",
                    "-issuer",
                    "-dates",
                    "-text",
                ]
            )
            if result.returncode != 0:
                raise ContractError(f"certificate {index} cannot be parsed")
            fingerprint_match = re.search(
                r"sha256 Fingerprint=([0-9A-F:]+)", result.stdout, re.IGNORECASE
            )
            if fingerprint_match is None:
                raise ContractError(f"certificate {index} has no SHA-256 fingerprint")
            fingerprint = fingerprint_match.group(1).replace(":", "").lower()
            serial = re.search(r"^serial=(.+)$", result.stdout, re.MULTILINE)
            subject = re.search(r"^subject=(.+)$", result.stdout, re.MULTILINE)
            issuer = re.search(r"^issuer=(.+)$", result.stdout, re.MULTILINE)
            before = re.search(r"^notBefore=(.+)$", result.stdout, re.MULTILINE)
            after = re.search(r"^notAfter=(.+)$", result.stdout, re.MULTILINE)
            certificate_public_pem = root / f"cert-{index}-public.pem"
            certificate_public_der = root / f"cert-{index}-public.der"
            extract_public = _run([
                "openssl", "x509", "-in", str(path), "-pubkey", "-noout",
                "-out", str(certificate_public_pem),
            ])
            normalize_public = _run([
                "openssl", "pkey", "-pubin", "-in", str(certificate_public_pem),
                "-outform", "DER", "-out", str(certificate_public_der),
            ])
            if extract_public.returncode != 0 or normalize_public.returncode != 0:
                raise ContractError(f"certificate {index} public key cannot be parsed")
            certificates.append(
                {
                    "position": index,
                    "sha256_fingerprint": fingerprint,
                    "serial": serial.group(1).strip() if serial else None,
                    "subject": subject.group(1).strip() if subject else None,
                    "issuer": issuer.group(1).strip() if issuer else None,
                    "not_before": before.group(1).strip() if before else None,
                    "not_after": after.group(1).strip() if after else None,
                    "key_usage_present": "X509v3 Key Usage" in result.stdout,
                    "extended_key_usage_present": "X509v3 Extended Key Usage" in result.stdout,
                    "basic_constraints_ca": "CA:TRUE" in result.stdout,
                    "public_key_spki_sha256": file_sha256(certificate_public_der),
                }
            )
        command = ["openssl", "verify", "-CAfile", str(paths[-1])]
        if len(paths) > 2:
            intermediate = root / "intermediates.pem"
            intermediate.write_bytes(b"".join(blocks[1:-1]))
            command.extend(["-untrusted", str(intermediate)])
        command.append(str(paths[0]))
        verified = _run(command)
        leaf_public_pem = root / "leaf-public.pem"
        leaf_public_der = root / "leaf-public.der"
        extract_leaf = _run([
            "openssl", "x509", "-in", str(paths[0]), "-pubkey", "-noout",
            "-out", str(leaf_public_pem),
        ])
        normalize_leaf = _run([
            "openssl", "pkey", "-pubin", "-in", str(leaf_public_pem),
            "-outform", "DER", "-out", str(leaf_public_der),
        ])
        if extract_leaf.returncode != 0 or normalize_leaf.returncode != 0:
            raise ContractError("cannot extract leaf certificate public key")
        leaf_public_key_sha256 = file_sha256(leaf_public_der)
    return {
        "certificate_count": len(certificates),
        "certificates": certificates,
        "chain_verification": verdict(
            "Passed" if verified.returncode == 0 else "Failed",
            "Confirmed",
            verifier="openssl verify",
            diagnostic=verified.stderr.strip() or verified.stdout.strip(),
        ),
        "leaf_public_key_sha256": leaf_public_key_sha256,
    }


def _material_public_key_sha256(material: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="aif-keybox-material-") as temporary:
        public_der = Path(temporary) / "material-public.der"
        extracted = _run([
            "openssl", "pkey", "-in", str(material), "-pubout", "-outform", "DER",
            "-out", str(public_der),
        ])
        if extracted.returncode != 0:
            raise ContractError("Keybox material must contain a parseable private key")
        return file_sha256(public_der)


def _public_key_spki_sha256(public_key: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="aif-keybox-authority-") as temporary:
        public_der = Path(temporary) / "authority-public.der"
        normalized = _run([
            "openssl", "pkey", "-pubin", "-in", str(public_key),
            "-outform", "DER", "-out", str(public_der),
        ])
        if normalized.returncode != 0:
            raise ContractError("Keybox authority public key cannot be normalized")
        return file_sha256(public_der)


def audit_and_bind(
    *,
    repository: Path,
    material_path: Path,
    certificate_chain_path: Path,
    authorization_path: Path,
    authorization_signature_path: Path | None = None,
    authorization_public_key_path: Path | None = None,
    trusted_authority_public_key_sha256: set[str] | None = None,
    trusted_ctf_authorities: set[tuple[str, str, str]] | None = None,
    identity_manifest_path: Path | None = None,
    profile_id: str,
    instance_id: str,
    generation: int,
    output_path: Path,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    material = ensure_outside_repository(material_path, repository)
    chain = ensure_outside_repository(certificate_chain_path, repository)
    authorization_file = ensure_outside_repository(authorization_path, repository)
    protected_output = ensure_outside_repository(output_path, repository)
    for path in (material, chain, authorization_file):
        if not path.is_file():
            raise ContractError(f"Keybox input is missing: {path}")
    if material_path.is_symlink() or certificate_chain_path.is_symlink() or authorization_path.is_symlink():
        raise ContractError("Keybox inputs cannot be symlinks")
    if os.stat(material).st_mode & 0o077:
        raise ContractError("Keybox material must not be group/world accessible")

    material_bytes = read_regular_file_once(material)
    chain_bytes = read_regular_file_once(chain)
    authorization_bytes = read_regular_file_once(authorization_file)
    material_digest = hashlib.sha256(material_bytes).hexdigest()
    chain_digest = hashlib.sha256(chain_bytes).hexdigest()
    authorization_file_digest = hashlib.sha256(authorization_bytes).hexdigest()
    authorization = load_object_bytes(authorization_bytes, "Keybox authorization")
    authorization_schema = authorization.get("schema_version")
    if authorization_schema not in {AUTH_SCHEMA, AUTH_SCHEMA_V2}:
        raise ContractError("unsupported Keybox authorization")
    authorization_signature: dict[str, Any] | None = None
    identity_manifest_sha256: str | None = None
    identity_sha256: str | None = None
    if authorization_schema == AUTH_SCHEMA_V2:
        if (
            authorization.get("trust_scope") != "project_owned_isolated_ctf"
            or authorization.get("authorization_signature_required") is not True
        ):
            raise ContractError("v2 Keybox authorization has an invalid CTF trust scope")
        if authorization_signature_path is None or authorization_public_key_path is None:
            raise ContractError("v2 Keybox authorization requires a detached authority signature")
        if not trusted_authority_public_key_sha256:
            raise ContractError("v2 Keybox authorization requires a pinned authority public key")
        signature_file = ensure_outside_repository(authorization_signature_path, repository)
        authority_public_key = ensure_outside_repository(authorization_public_key_path, repository)
        verified_authorization, authorization_digests = verify_signed_json_receipt_with_digests(
            receipt_path=authorization_file,
            signature_path=signature_file,
            public_key_path=authority_public_key,
            trusted_public_key_sha256=trusted_authority_public_key_sha256,
        )
        if verified_authorization != authorization:
            raise ContractError("signed Keybox authorization content changed during verification")
        authorization_file_digest = authorization_digests["receipt_sha256"]
        authority_public_key_digest = authorization_digests["public_key_sha256"]
        authority_public_key_spki_digest = authorization_digests["public_key_spki_sha256"]
        if authorization.get("authority_public_key_sha256") != authority_public_key_digest:
            raise ContractError("Keybox authorization authority public key digest mismatch")
        if (
            authorization.get("authority_public_key_spki_sha256") != authority_public_key_spki_digest
            or not trusted_ctf_authorities
            or (
                authorization.get("issuer"), authority_public_key_spki_digest,
                authorization.get("authority_certificate_sha256_fingerprint"),
            ) not in trusted_ctf_authorities
        ):
            raise ContractError("Keybox authorization signer is not the pinned CTF certificate authority")
        if identity_manifest_path is None:
            raise ContractError("v2 Keybox authorization requires an identity manifest")
        identity_file = ensure_outside_repository(identity_manifest_path, repository)
        if not identity_file.is_file() or identity_file.is_symlink():
            raise ContractError("Keybox identity manifest is missing or unsafe")
        identity_bytes = read_regular_file_once(identity_file)
        identity = load_object_bytes(identity_bytes, "Keybox identity manifest")
        identity_manifest_sha256 = hashlib.sha256(identity_bytes).hexdigest()
        identity_sha256 = identity.get("identity_sha256")
        if (
            identity.get("schema_version") != "aif.ctf-identity-manifest/v1"
            or identity.get("allowed_environment") != "authorized_isolated_ctf"
            or identity.get("external_use_allowed") is not False
            or identity.get("profile", {}).get("profile_id") != profile_id
            or identity.get("instance", {}).get("instance_id") != instance_id
            or identity.get("instance", {}).get("generation") != generation
            or authorization.get("identity_manifest_sha256") != identity_manifest_sha256
            or authorization.get("identity_sha256") != identity_sha256
        ):
            raise ContractError("Keybox authorization is not bound to this CTF identity manifest")
        authorization_signature = {
            "signature_sha256": authorization_digests["signature_sha256"],
            "authority_public_key_sha256": authority_public_key_digest,
            "authority_public_key_spki_sha256": authority_public_key_spki_digest,
            "verified": True,
        }
    if authorization.get("allowed_environment") != "authorized_isolated_ctf":
        raise ContractError("Keybox authorization is not limited to the isolated CTF")
    if authorization.get("oem_or_google_trust_claimed") is not False:
        raise ContractError("Keybox authorization makes an unsupported OEM/Google claim")
    allowed_profiles = authorization.get("allowed_profiles")
    if not isinstance(allowed_profiles, list) or profile_id not in allowed_profiles:
        raise ContractError("Keybox authorization does not allow this profile")
    allowed_instances = authorization.get("allowed_instance_ids", [])
    if allowed_instances and instance_id not in allowed_instances:
        raise ContractError("Keybox authorization does not allow this instance")
    if authorization.get("multi_instance_allowed") is not True and allowed_instances != [instance_id]:
        raise ContractError("single-instance Keybox authorization must name exactly this instance")
    security_levels = authorization.get("allowed_security_levels")
    if (
        not isinstance(security_levels, list)
        or not security_levels
        or any(level not in {"SOFTWARE", "TRUSTED_ENVIRONMENT", "STRONGBOX"} for level in security_levels)
    ):
        raise ContractError("Keybox authorization has invalid SecurityLevel scope")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0:
        raise ContractError("generation must be a non-negative integer")

    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    valid_from = _parse_time(authorization.get("valid_from"), "valid_from")
    expires_at = _parse_time(authorization.get("expires_at"), "expires_at")
    if not valid_from <= checked_at <= expires_at:
        raise ContractError("Keybox authorization is not currently valid")

    if authorization.get("material_sha256") != material_digest:
        raise ContractError("Keybox material SHA-256 is not authorized")
    if authorization.get("certificate_chain_sha256") != chain_digest:
        raise ContractError("Keybox certificate chain SHA-256 is not authorized")
    with tempfile.TemporaryDirectory(prefix="aif-keybox-input-snapshot-") as temporary:
        frozen_root = Path(temporary)
        frozen_material = frozen_root / "material.pem"
        frozen_chain = frozen_root / "chain.pem"
        frozen_material.write_bytes(material_bytes)
        frozen_chain.write_bytes(chain_bytes)
        frozen_material.chmod(0o600)
        frozen_chain.chmod(0o600)
        certificate_audit = _certificate_audit(frozen_chain)
        material_public_key_sha256 = _material_public_key_sha256(frozen_material)
    if authorization.get("material_public_key_sha256") != material_public_key_sha256:
        raise ContractError("Keybox material public key is not authorized")
    if certificate_audit["leaf_public_key_sha256"] != material_public_key_sha256:
        raise ContractError("Keybox material does not match the leaf certificate")
    if authorization_schema == AUTH_SCHEMA_V2:
        certificates = certificate_audit["certificates"]
        if (
            len(certificates) < 2
            or certificates[0].get("basic_constraints_ca") is not False
            or certificates[-1].get("basic_constraints_ca") is not True
            or certificates[-1].get("sha256_fingerprint") != authorization.get("authority_certificate_sha256_fingerprint")
            or certificates[-1].get("public_key_spki_sha256") != authorization.get("authority_public_key_spki_sha256")
        ):
            raise ContractError("v2 Keybox certificate chain is not anchored to the authorized CTF root")
    revoked = set(authorization.get("revoked_certificate_sha256", []))
    observed = {
        item["sha256_fingerprint"] for item in certificate_audit["certificates"]
    }
    if revoked & observed:
        raise ContractError("Keybox certificate chain contains a revoked certificate")
    if certificate_audit["chain_verification"]["result"] != "Passed":
        raise ContractError("Keybox certificate chain verification failed")

    binding = {
        "schema_version": BINDING_SCHEMA,
        "allowed_environment": "authorized_isolated_ctf",
        "authorization": {
            "authorization_id": authorization.get("authorization_id"),
            "authorization_sha256": authorization_file_digest,
            "issuer": authorization.get("issuer"),
            "valid_from": authorization.get("valid_from"),
            "expires_at": authorization.get("expires_at"),
            "multi_instance_allowed": authorization.get("multi_instance_allowed") is True,
            "allowed_security_levels": security_levels,
            "schema_version": authorization_schema,
            "trust_scope": authorization.get("trust_scope"),
            "signature": authorization_signature,
        },
        "binding": {
            "profile_id": profile_id,
            "instance_id_sha256": canonical_sha256(instance_id),
            "generation": generation,
            "identity_manifest_sha256": identity_manifest_sha256,
            "identity_sha256": identity_sha256,
            "bound_at": checked_at.isoformat(),
        },
        "material": {
            "material_sha256": material_digest,
            "certificate_chain_sha256": chain_digest,
            "material_public_key_sha256": material_public_key_sha256,
            "material_copied_into_repository": False,
            "private_key_logged": False,
            "certificate_audit": certificate_audit,
        },
        "layers": {
            "file_integrity": verdict("Passed", "Confirmed"),
            "keymint_loaded": verdict("NotRun", "Unknown"),
            "challenge_bound": verdict("NotRun", "Unknown"),
            "remote_verifier": verdict("NotRun", "Unknown"),
        },
        "negative_tests": {
            name: verdict("NotRun", "Unknown")
            for name in sorted(REQUIRED_NEGATIVE_TESTS)
        },
        "keybox_verified": verdict("Blocked", "Confirmed", reason="runtime verification not supplied"),
        "claims": {
            "ctf_lab_root_only": True,
            "google_root": False,
            "oem_root": False,
            "production_device_certification": False,
            "play_integrity_certification": False,
            "hardware_backed": False if authorization_schema == AUTH_SCHEMA_V2 else None,
        },
    }
    write_new_json(protected_output, binding, mode=0o600)
    return binding


def _reserve_challenge(challenge_id: str, binding_sha256: str, index_path: Path) -> None:
    digest = hashlib.sha256(challenge_id.encode("utf-8")).hexdigest()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = index_path.with_name(index_path.name + ".lock")
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if index_path.exists():
            try:
                index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ContractError("challenge ledger is unreadable") from exc
        else:
            index = {"schema_version": "aif.keybox-challenge-ledger/v1", "records": {}}
        if index.get("schema_version") != "aif.keybox-challenge-ledger/v1" or not isinstance(index.get("records"), dict):
            raise ContractError("challenge ledger is malformed")
        previous = index["records"].get(digest)
        if previous is not None:
            raise ContractError("challenge has already been consumed")
        if previous is None:
            index["records"][digest] = {
                "binding_sha256": binding_sha256,
                "sequence": len(index["records"]) + 1,
            }
            temporary = index_path.with_name(index_path.name + f".{os.getpid()}.tmp")
            try:
                with temporary.open("x", encoding="utf-8") as handle:
                    json.dump(index, handle, ensure_ascii=False, indent=2, sort_keys=True)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, index_path)
            finally:
                if temporary.exists():
                    temporary.unlink()


def _confirmed_evidence(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("result") == "Passed"
        and value.get("status") == "Confirmed"
        and isinstance(value.get("evidence_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", value["evidence_sha256"]) is not None
    )


def keybox_promotion_contract_ready(_: dict[str, Any]) -> bool:
    """Remain fail-closed until signed issuance and remote CAS are verified."""
    return False


def finalize_binding(
    binding: dict[str, Any],
    runtime: dict[str, Any],
    *,
    repository: Path,
    verifier_receipt_path: Path,
    signature_path: Path,
    public_key_path: Path,
    trusted_public_key_sha256: set[str],
    challenge_index_path: Path,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    if binding.get("schema_version") != BINDING_SCHEMA:
        raise ContractError("unsupported Keybox binding manifest")
    if runtime.get("schema_version") != RUNTIME_SCHEMA:
        raise ContractError("unsupported Keybox runtime evidence")
    if runtime.get("binding_manifest_sha256") != canonical_sha256(binding):
        raise ContractError("runtime evidence is not bound to this Keybox manifest")
    if runtime.get("generation") != binding.get("binding", {}).get("generation"):
        raise ContractError("runtime evidence generation does not match binding")
    if not keybox_promotion_contract_ready(binding):
        raise ContractError(
            "Keybox finalization requires signed finalized issuance and remote "
            "append-only CAS verification; that promotion contract is not implemented"
        )
    receipt = ensure_outside_repository(verifier_receipt_path, repository)
    signature = ensure_outside_repository(signature_path, repository)
    signed, signed_digests = verify_signed_json_receipt_with_digests(
        receipt_path=receipt,
        signature_path=signature,
        public_key_path=public_key_path.resolve(),
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    if runtime.get("verifier_receipt_sha256") != signed_digests["receipt_sha256"]:
        raise ContractError("verifier receipt digest mismatch")
    if signed.get("schema_version") != VERIFIER_RECEIPT_SCHEMA:
        raise ContractError("unsupported Keybox verifier receipt")
    binding_digest = canonical_sha256(binding)
    expected_binding = binding.get("binding", {})
    if (
        signed.get("binding_manifest_sha256") != binding_digest
        or signed.get("profile_id") != expected_binding.get("profile_id")
        or signed.get("instance_id_sha256") != expected_binding.get("instance_id_sha256")
        or signed.get("generation") != expected_binding.get("generation")
    ):
        raise ContractError("signed verifier receipt is bound to another instance")
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    authorization = binding.get("authorization", {})
    if not _parse_time(authorization.get("valid_from"), "authorization.valid_from") <= checked_at <= _parse_time(authorization.get("expires_at"), "authorization.expires_at"):
        raise ContractError("Keybox authorization expired before runtime verification")
    if not _parse_time(signed.get("issued_at"), "issued_at") <= checked_at <= _parse_time(signed.get("expires_at"), "expires_at"):
        raise ContractError("signed verifier receipt is outside its validity window")

    challenge = signed.get("challenge", {})
    challenge_digest = challenge.get("challenge_sha256")
    returned_digest = challenge.get("returned_challenge_sha256")
    challenge_ok = (
        _confirmed_evidence(challenge)
        and require_sha256(challenge_digest, "challenge_sha256") == require_sha256(returned_digest, "returned_challenge_sha256")
        and isinstance(challenge.get("challenge_id"), str)
        and len(challenge["challenge_id"]) >= 16
        and challenge.get("replay_protection") is True
        and isinstance(challenge.get("device_state_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", challenge["device_state_sha256"]) is not None
    )
    if challenge_ok:
        _reserve_challenge(challenge["challenge_id"], binding_digest, challenge_index_path)
    remote = signed.get("remote_verifier", {})
    checks = {
        "keymint_loaded": _confirmed_evidence(signed.get("keymint_loaded")),
        "challenge_bound": challenge_ok,
        "remote_verifier": all(
            remote.get(field) == "Passed"
            for field in ("certificate_chain", "security_level", "verified_boot", "revocation")
        )
        and _confirmed_evidence(remote)
        and remote.get("security_level_value") in binding.get("authorization", {}).get("allowed_security_levels", [])
        and isinstance(remote.get("boot_state_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", remote["boot_state_sha256"]) is not None,
    }
    negatives = signed.get("negative_tests", {})
    required_negatives = set(binding.get("negative_tests", {}))
    if required_negatives != REQUIRED_NEGATIVE_TESTS:
        raise ContractError("Keybox binding must contain the exact negative-test set")
    if not isinstance(negatives, dict) or set(negatives) != REQUIRED_NEGATIVE_TESTS:
        raise ContractError("signed verifier receipt must contain the exact negative-test set")
    negative_checks = {
        name: isinstance(negatives, dict) and _confirmed_evidence(negatives.get(name))
        for name in required_negatives
    }
    updated = dict(binding)
    updated["layers"] = dict(binding["layers"])
    for name, passed in checks.items():
        updated["layers"][name] = verdict(
            "Passed" if passed else "Failed", "Confirmed"
        )
    updated["negative_tests"] = {
        name: verdict("Passed" if passed else "Failed", "Confirmed")
        for name, passed in negative_checks.items()
    }
    all_passed = all(checks.values()) and all(negative_checks.values())
    updated["keybox_verified"] = verdict(
        "Passed" if all_passed else "Failed",
        "Confirmed",
        pre_verification_binding_sha256=binding_digest,
        runtime_evidence_sha256=canonical_sha256(runtime),
        signed_verifier_receipt_sha256=signed_digests["receipt_sha256"],
        verifier_public_key_sha256=signed_digests["public_key_sha256"],
    )
    return updated
