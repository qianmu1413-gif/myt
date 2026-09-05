#!/usr/bin/env python3
"""Create project-owned CTF attestation material outside the repository.

This module provisions a laboratory trust domain only.  It deliberately does
not claim Google/OEM trust or that the issued key has been loaded by KeyMint.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from image_factory.build.aif_phone14.identity_validation import (
    IdentityValidationError,
    validate_deployment_identity,
)

from .common import (
    ContractError,
    canonical_sha256,
    ensure_outside_repository,
    file_sha256,
    load_object,
    write_new_json,
)
from .keybox import audit_and_bind


AUTHORITY_SCHEMA = "aif.ctf-attestation-authority/v1"
AUTHORIZATION_SCHEMA = "aif.keybox-authorization/v2"
ISSUANCE_SCHEMA = "aif.ctf-keybox-issuance/v1"
IDENTITY_SCHEMA = "aif.ctf-identity-manifest/v1"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _require_safe_id(value: str, field: str) -> str:
    if not isinstance(value, str) or SAFE_ID.fullmatch(value) is None:
        raise ContractError(f"{field} must use only letters, digits, dot, underscore, or hyphen")
    return value


def _run(command: list[str], error: str) -> None:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=30, check=False
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ContractError("OpenSSL is required for CTF attestation provisioning") from exc
    if result.returncode != 0:
        raise ContractError(error)


def _new_private_directory(path: Path, repository: Path) -> Path:
    protected = ensure_outside_repository(path, repository)
    if protected.exists() or protected.is_symlink():
        raise ContractError(f"refusing to reuse attestation directory: {protected}")
    protected.mkdir(parents=True, mode=0o700)
    os.chmod(protected, 0o700)
    return protected


def _public_key_sha256(private_key: Path, public_key: Path) -> str:
    _run(
        ["openssl", "pkey", "-in", str(private_key), "-pubout", "-out", str(public_key)],
        "cannot derive CTF authority public key",
    )
    os.chmod(public_key, 0o644)
    return file_sha256(public_key)


def _public_key_spki_sha256(public_key: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="aif-ctf-spki-") as temporary:
        der = Path(temporary) / "public.der"
        _run(
            ["openssl", "pkey", "-pubin", "-in", str(public_key), "-outform", "DER", "-out", str(der)],
            "cannot normalize CTF authority public key",
        )
        return file_sha256(der)


def _secure_regular(path: Path, *, private: bool) -> None:
    try:
        details = os.lstat(path)
    except OSError as exc:
        raise ContractError(f"CTF authority file is missing: {path.name}") from exc
    if not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid() or details.st_nlink != 1:
        raise ContractError(f"CTF authority file is not owner-controlled: {path.name}")
    mode = stat.S_IMODE(details.st_mode)
    if (private and mode != 0o600) or (not private and mode & 0o022):
        raise ContractError(f"CTF authority file permissions are unsafe: {path.name}")


def _certificate_fingerprint(certificate: Path) -> str:
    try:
        result = subprocess.run(
            ["openssl", "x509", "-in", str(certificate), "-noout", "-fingerprint", "-sha256"],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ContractError("OpenSSL is required for CTF attestation provisioning") from exc
    match = re.search(r"Fingerprint=([0-9A-F:]+)", result.stdout, re.IGNORECASE)
    if result.returncode != 0 or match is None:
        raise ContractError("cannot inspect CTF authority certificate")
    return match.group(1).replace(":", "").lower()


def _certificate_public_key_spki_sha256(certificate: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="aif-ctf-cert-spki-") as temporary:
        public_pem = Path(temporary) / "certificate-public.pem"
        public_der = Path(temporary) / "certificate-public.der"
        _run(
            ["openssl", "x509", "-in", str(certificate), "-pubkey", "-noout", "-out", str(public_pem)],
            "cannot extract CTF authority certificate public key",
        )
        _run(
            ["openssl", "pkey", "-pubin", "-in", str(public_pem), "-outform", "DER", "-out", str(public_der)],
            "cannot normalize CTF authority certificate public key",
        )
        return file_sha256(public_der)


def _validate_authority_certificate(certificate: Path, public_key: Path, minimum_validity_days: int) -> None:
    try:
        inspection = subprocess.run(
            ["openssl", "x509", "-in", str(certificate), "-noout", "-subject", "-issuer", "-nameopt", "RFC2253", "-text"],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ContractError("OpenSSL is required for CTF attestation provisioning") from exc
    expected_name = "CN=AIF Authorized Isolated CTF Root,OU=Authorized Isolated CTF,O=AIF Project"
    subject = re.search(r"^subject=(.+)$", inspection.stdout, re.MULTILINE)
    issuer = re.search(r"^issuer=(.+)$", inspection.stdout, re.MULTILINE)
    if (
        inspection.returncode != 0
        or subject is None
        or issuer is None
        or subject.group(1).strip() != expected_name
        or issuer.group(1).strip() != expected_name
        or "CA:TRUE, pathlen:0" not in inspection.stdout
        or "Certificate Sign" not in inspection.stdout
        or "CRL Sign" not in inspection.stdout
    ):
        raise ContractError("CTF authority certificate is not the fixed laboratory-only CA profile")
    _run(
        ["openssl", "verify", "-CAfile", str(certificate), str(certificate)],
        "CTF authority certificate is not self-signed",
    )
    if _certificate_public_key_spki_sha256(certificate) != _public_key_spki_sha256(public_key):
        raise ContractError("CTF authority certificate does not match the pinned authority key")
    _run(
        ["openssl", "x509", "-in", str(certificate), "-checkend", str(minimum_validity_days * 86400), "-noout"],
        "CTF authority expires before the requested instance authorization",
    )


def initialize_authority(
    *,
    repository: Path,
    authority_dir: Path,
    authority_id: str,
    validity_days: int = 3650,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Create a private project CTF root; never place its private key in Git."""
    authority_id = _require_safe_id(authority_id, "authority_id")
    if isinstance(validity_days, bool) or not isinstance(validity_days, int) or not 30 <= validity_days <= 3650:
        raise ContractError("authority validity_days must be between 30 and 3650")
    root = _new_private_directory(authority_dir, repository)
    private_key = root / "authority-private.pem"
    certificate = root / "authority-cert.pem"
    public_key = root / "authority-public.pem"
    try:
        _run(
            [
                "openssl", "req", "-x509", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-keyout", str(private_key), "-out", str(certificate),
                "-days", str(validity_days), "-sha256",
                "-subj", "/O=AIF Project/OU=Authorized Isolated CTF/CN=AIF Authorized Isolated CTF Root",
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign,digitalSignature",
                "-addext", "subjectKeyIdentifier=hash",
            ],
            "cannot create project CTF attestation authority",
        )
        os.chmod(private_key, 0o600)
        os.chmod(certificate, 0o644)
        public_digest = _public_key_sha256(private_key, public_key)
        created_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
        manifest = {
            "schema_version": AUTHORITY_SCHEMA,
            "authority_id": authority_id,
            "created_at": created_at.isoformat(),
            "allowed_environment": "authorized_isolated_ctf",
            "trust_scope": "project_owned_isolated_ctf",
            "security_level": "SOFTWARE",
            "files": {
                "authority_private_key": {
                    "filename": private_key.name,
                    "sha256": file_sha256(private_key),
                    "mode": "0600",
                    "export_allowed": False,
                },
                "authority_certificate": {
                    "filename": certificate.name,
                    "sha256": file_sha256(certificate),
                    "certificate_sha256_fingerprint": _certificate_fingerprint(certificate),
                },
                "authority_public_key": {
                    "filename": public_key.name,
                    "sha256": public_digest,
                    "spki_sha256": _public_key_spki_sha256(public_key),
                },
            },
            "claims": {
                "ctf_lab_root_only": True,
                "google_root": False,
                "oem_root": False,
                "play_integrity_certification": False,
                "hardware_backed": False,
            },
        }
        write_new_json(root / "authority_manifest.json", manifest, mode=0o600)
        return manifest
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def _load_authority(
    authority_dir: Path, repository: Path, trusted_ctf_authorities: set[tuple[str, str, str]],
    minimum_validity_days: int = 0,
) -> tuple[dict[str, Any], Path, Path, Path]:
    root = ensure_outside_repository(authority_dir, repository)
    if not root.is_dir() or root.is_symlink():
        raise ContractError("CTF authority directory is missing or unsafe")
    root_details = os.stat(root)
    if root_details.st_uid != os.getuid() or stat.S_IMODE(root_details.st_mode) != 0o700:
        raise ContractError("CTF authority directory must be current-owner mode 0700")
    manifest_path = root / "authority_manifest.json"
    private_key = root / "authority-private.pem"
    certificate = root / "authority-cert.pem"
    public_key = root / "authority-public.pem"
    manifest = load_object(manifest_path)
    if (
        manifest.get("schema_version") != AUTHORITY_SCHEMA
        or manifest.get("allowed_environment") != "authorized_isolated_ctf"
        or manifest.get("trust_scope") != "project_owned_isolated_ctf"
        or manifest.get("security_level") != "SOFTWARE"
        or manifest.get("claims", {}).get("google_root") is not False
        or manifest.get("claims", {}).get("oem_root") is not False
        or manifest.get("claims", {}).get("hardware_backed") is not False
    ):
        raise ContractError("CTF authority manifest crosses the laboratory trust boundary")
    _secure_regular(manifest_path, private=True)
    _secure_regular(private_key, private=True)
    _secure_regular(certificate, private=False)
    _secure_regular(public_key, private=False)
    files = manifest.get("files", {})
    expected = {
        "authority_private_key": private_key,
        "authority_certificate": certificate,
        "authority_public_key": public_key,
    }
    for name, path in expected.items():
        if files.get(name, {}).get("sha256") != file_sha256(path):
            raise ContractError(f"CTF authority {name} digest mismatch")
    if files.get("authority_certificate", {}).get("certificate_sha256_fingerprint") != _certificate_fingerprint(certificate):
        raise ContractError("CTF authority certificate fingerprint mismatch")
    authority_spki = _public_key_spki_sha256(public_key)
    authority_certificate_fingerprint = _certificate_fingerprint(certificate)
    if (
        files.get("authority_public_key", {}).get("spki_sha256") != authority_spki
        or (
            manifest.get("authority_id"), authority_spki, authority_certificate_fingerprint
        ) not in trusted_ctf_authorities
    ):
        raise ContractError("CTF authority is not in the frozen attestation trust policy")
    _run(
        ["openssl", "pkey", "-in", str(private_key), "-check", "-noout"],
        "CTF authority private key is not parseable",
    )
    with tempfile.TemporaryDirectory(prefix="aif-ctf-authority-check-") as temporary:
        derived = Path(temporary) / "authority-public-check.pem"
        digest = _public_key_sha256(private_key, derived)
        if digest != file_sha256(public_key):
            raise ContractError("CTF authority private and public keys do not match")
    _validate_authority_certificate(certificate, public_key, minimum_validity_days)
    return manifest, private_key, certificate, public_key


def validate_authority(
    *, repository: Path, authority_dir: Path,
    trusted_ctf_authorities: set[tuple[str, str, str]],
    minimum_validity_days: int = 0,
) -> dict[str, Any]:
    """Read-only authority preflight used before identity state is reserved."""
    manifest, _private, _certificate, _public = _load_authority(
        authority_dir, repository, trusted_ctf_authorities,
        minimum_validity_days,
    )
    return manifest


def validate_identity_sources(
    *, identity_path: Path, restricted_identity_path: Path, collision_index_path: Path,
    profile_id: str, instance_id: str, generation: int,
) -> dict[str, Any]:
    identity = load_object(identity_path)
    if (
        identity.get("schema_version") != IDENTITY_SCHEMA
        or identity.get("allowed_environment") != "authorized_isolated_ctf"
        or identity.get("identity_class") != "factory_generated_ctf"
        or identity.get("external_use_allowed") is not False
    ):
        raise ContractError("identity manifest is not an isolated CTF identity")
    if identity.get("profile", {}).get("profile_id") != profile_id:
        raise ContractError("identity manifest profile does not match Keybox request")
    if identity.get("instance", {}).get("instance_id") != instance_id:
        raise ContractError("identity manifest instance does not match Keybox request")
    if identity.get("instance", {}).get("generation") != generation:
        raise ContractError("identity manifest generation does not match Keybox request")
    if not isinstance(identity.get("identity_sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", identity["identity_sha256"]) is None:
        raise ContractError("identity manifest has no valid identity digest")
    restricted = load_object(restricted_identity_path)
    if identity.get("restricted_identity_file_sha256") != file_sha256(restricted_identity_path):
        raise ContractError("identity manifest does not bind the restricted identity file")
    try:
        validated = validate_deployment_identity(restricted)
    except IdentityValidationError as exc:
        raise ContractError(f"restricted CTF identity is invalid: {exc}") from exc
    if (
        restricted.get("profile", {}).get("id") != profile_id
        or restricted.get("instance", {}).get("id") != instance_id
        or restricted.get("instance", {}).get("generation") != generation
        or validated.get("identity_sha256") != identity.get("identity_sha256")
    ):
        raise ContractError("restricted identity does not match the public identity manifest")
    collision = load_object(collision_index_path)
    if (
        collision.get("schema_version") != "aif.identity-collision-index/v2"
        or collision.get("classification") != "restricted_hashed_identity_index"
    ):
        raise ContractError("identity collision ledger is missing or malformed")
    record_key = f"{profile_id}:{instance_id}:{generation}"
    lineage_sha256 = hashlib.sha256(f"{profile_id}:{instance_id}".encode()).hexdigest()
    record = collision.get("records", {}).get(record_key)
    lineage = collision.get("lineages", {}).get(lineage_sha256)
    reservation = identity.get("collision_reservation", {})
    if (
        not isinstance(record, dict)
        or record.get("identity_sha256") != identity.get("identity_sha256")
        or identity.get("collision_record_sha256") != canonical_sha256(record)
        or not isinstance(lineage, dict)
        or lineage.get("latest_generation") != generation
        or lineage.get("latest_identity_sha256") != identity.get("identity_sha256")
        or identity.get("collision_lineage_sha256") != canonical_sha256(lineage)
        or reservation.get("result") != "Passed"
        or reservation.get("identity_sha256") != identity.get("identity_sha256")
    ):
        raise ContractError("identity generation is not the current sealed collision-ledger lineage")
    return identity


def _reserve_issuance(
    *, index_path: Path, profile_id: str, instance_id: str, generation: int,
    identity_sha256: str, authority_spki_sha256: str, binding_sha256: str | None,
) -> str:
    record_key = hashlib.sha256(
        f"aif-keybox-issuance\0{profile_id}\0{instance_id}\0{generation}".encode()
    ).hexdigest()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    parent_details = os.lstat(index_path.parent)
    if (
        not stat.S_ISDIR(parent_details.st_mode)
        or parent_details.st_uid != os.getuid()
        or stat.S_IMODE(parent_details.st_mode) & 0o022
    ):
        raise ContractError("Keybox issuance ledger parent is not owner-controlled")
    lock_path = index_path.with_name(index_path.name + ".lock")
    if lock_path.is_symlink() or index_path.is_symlink():
        raise ContractError("Keybox issuance ledger cannot use symbolic links")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        lock_descriptor = os.open(
            lock_path, os.O_RDWR | os.O_CREAT | nofollow, 0o600
        )
    except OSError as exc:
        raise ContractError("cannot securely open Keybox issuance ledger lock") from exc
    with os.fdopen(lock_descriptor, "a+", encoding="utf-8") as lock:
        lock_details = os.fstat(lock.fileno())
        if not stat.S_ISREG(lock_details.st_mode) or lock_details.st_uid != os.getuid() or lock_details.st_nlink != 1:
            raise ContractError("Keybox issuance ledger lock is not owner-controlled")
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if index_path.exists():
            try:
                index_descriptor = os.open(index_path, os.O_RDONLY | nofollow)
            except OSError as exc:
                raise ContractError("cannot securely open Keybox issuance ledger") from exc
            try:
                index_details = os.fstat(index_descriptor)
                if (
                    not stat.S_ISREG(index_details.st_mode)
                    or index_details.st_uid != os.getuid()
                    or index_details.st_nlink != 1
                    or stat.S_IMODE(index_details.st_mode) != 0o600
                ):
                    raise ContractError("Keybox issuance ledger is not owner-controlled")
                with os.fdopen(os.dup(index_descriptor), "r", encoding="utf-8") as handle:
                    try:
                        index = json.load(handle)
                    except json.JSONDecodeError as exc:
                        raise ContractError("Keybox issuance ledger is malformed") from exc
            finally:
                os.close(index_descriptor)
        else:
            index = {"schema_version": "aif.keybox-issuance-ledger/v1", "records": {}}
        if not isinstance(index, dict) or index.get("schema_version") != "aif.keybox-issuance-ledger/v1" or not isinstance(index.get("records"), dict):
            raise ContractError("Keybox issuance ledger is malformed")
        previous = index["records"].get(record_key)
        if binding_sha256 is None:
            if previous is not None:
                raise ContractError("Keybox material was already issued or is pending for this identity generation")
            index["records"][record_key] = {
                "identity_sha256": identity_sha256,
                "authority_public_key_spki_sha256": authority_spki_sha256,
                "binding_sha256": None,
                "state": "Pending",
                "sequence": len(index["records"]) + 1,
            }
        else:
            if (
                not isinstance(previous, dict)
                or previous.get("state") != "Pending"
                or previous.get("identity_sha256") != identity_sha256
                or previous.get("authority_public_key_spki_sha256") != authority_spki_sha256
                or previous.get("binding_sha256") is not None
            ):
                raise ContractError("Keybox issuance cannot finalize a missing or mismatched Pending record")
            previous["binding_sha256"] = binding_sha256
            previous["state"] = "Finalized"
        temporary = index_path.with_name(index_path.name + f".{os.getpid()}.tmp")
        if temporary.exists() or temporary.is_symlink():
            raise ContractError("Keybox issuance ledger temporary path is unsafe")
        try:
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(index, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, index_path)
            os.chmod(index_path, 0o600)
        finally:
            if temporary.exists():
                temporary.unlink()
    return record_key


def _hold_collision_generation_lock(function):
    @functools.wraps(function)
    def locked(*args, **kwargs):
        collision_index = ensure_outside_repository(
            kwargs["collision_index_path"], kwargs["repository"]
        )
        lock_path = collision_index.with_name(collision_index.name + ".lock")
        if lock_path.is_symlink():
            raise ContractError("identity collision ledger lock cannot be a symbolic link")
        try:
            descriptor = os.open(
                lock_path,
                os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
        except OSError as exc:
            raise ContractError("cannot securely lock the identity generation") from exc
        with os.fdopen(descriptor, "a+", encoding="utf-8") as lock:
            details = os.fstat(lock.fileno())
            if (
                not stat.S_ISREG(details.st_mode)
                or details.st_uid != os.getuid()
                or details.st_nlink != 1
            ):
                raise ContractError("identity collision ledger lock is not owner-controlled")
            os.fchmod(lock.fileno(), 0o600)
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return function(*args, **kwargs)

    return locked


@_hold_collision_generation_lock
def issue_instance_keybox(
    *,
    repository: Path,
    authority_dir: Path,
    identity_manifest_path: Path,
    restricted_identity_path: Path,
    collision_index_path: Path,
    issuance_index_path: Path,
    trusted_ctf_authorities: set[tuple[str, str, str]],
    profile_id: str,
    instance_id: str,
    generation: int,
    output_dir: Path,
    validity_days: int = 30,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Issue and audit one software CTF attestation key for one identity generation."""
    _require_safe_id(profile_id, "profile_id")
    _require_safe_id(instance_id, "instance_id")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0:
        raise ContractError("generation must be a non-negative integer")
    if isinstance(validity_days, bool) or not isinstance(validity_days, int) or not 1 <= validity_days <= 365:
        raise ContractError("instance validity_days must be between 1 and 365")
    identity_path = ensure_outside_repository(identity_manifest_path, repository)
    if not identity_path.is_file() or identity_path.is_symlink():
        raise ContractError("identity manifest is missing or unsafe")
    restricted_identity = ensure_outside_repository(restricted_identity_path, repository)
    collision_index = ensure_outside_repository(collision_index_path, repository)
    issuance_index = ensure_outside_repository(issuance_index_path, repository)
    for source in (restricted_identity, collision_index):
        if not source.is_file() or source.is_symlink():
            raise ContractError("identity provenance input is missing or unsafe")
    _secure_regular(identity_path, private=False)
    _secure_regular(restricted_identity, private=True)
    _secure_regular(collision_index, private=True)
    identity = validate_identity_sources(
        identity_path=identity_path,
        restricted_identity_path=restricted_identity,
        collision_index_path=collision_index,
        profile_id=profile_id,
        instance_id=instance_id,
        generation=generation,
    )
    authority, root_key, root_certificate, root_public_key = _load_authority(
        authority_dir, repository, trusted_ctf_authorities,
        validity_days,
    )

    issuance_record_sha256 = _reserve_issuance(
        index_path=issuance_index,
        profile_id=profile_id,
        instance_id=instance_id,
        generation=generation,
        identity_sha256=identity["identity_sha256"],
        authority_spki_sha256=authority["files"]["authority_public_key"]["spki_sha256"],
        binding_sha256=None,
    )

    output = _new_private_directory(output_dir, repository)
    leaf_key = output / "attestation-private.pem"
    leaf_certificate = output / "attestation-cert.pem"
    chain = output / "attestation-chain.pem"
    authorization_path = output / "authorization.json"
    signature = output / "authorization.sig"
    public_copy = output / "authority-public.pem"
    binding_path = output / "keybox_binding_manifest.json"
    issuance_path = output / "issuance_manifest.json"
    issuance_signature = output / "issuance_manifest.sig"
    issuance_reference = output / "issuance_manifest.reference.json"
    issued_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    valid_from = issued_at - dt.timedelta(minutes=5)
    expires_at = issued_at + dt.timedelta(days=validity_days)
    try:
        with tempfile.TemporaryDirectory(prefix="aif-ctf-keybox-") as temporary:
            temporary_root = Path(temporary)
            csr = temporary_root / "attestation.csr"
            extensions = temporary_root / "leaf-extensions.cnf"
            serial = temporary_root / "authority.srl"
            extensions.write_text(
                "basicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature,keyAgreement\n"
                "subjectKeyIdentifier=hash\n"
                "authorityKeyIdentifier=keyid,issuer\n",
                encoding="utf-8",
            )
            _run(
                [
                    "openssl", "req", "-new", "-newkey", "ec",
                    "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", str(leaf_key), "-out", str(csr),
                    "-subj", f"/CN=AIF CTF {profile_id} {generation}",
                ],
                "cannot create per-instance CTF attestation key",
            )
            _run(
                [
                    "openssl", "x509", "-req", "-in", str(csr),
                    "-CA", str(root_certificate), "-CAkey", str(root_key),
                    "-CAserial", str(serial), "-CAcreateserial",
                    "-out", str(leaf_certificate), "-days", str(validity_days),
                    "-sha256", "-extfile", str(extensions),
                ],
                "cannot sign per-instance CTF attestation certificate",
            )
        os.chmod(leaf_key, 0o600)
        os.chmod(leaf_certificate, 0o644)
        with chain.open("xb") as handle:
            handle.write(leaf_certificate.read_bytes())
            handle.write(root_certificate.read_bytes())
        os.chmod(chain, 0o644)
        shutil.copyfile(root_public_key, public_copy)
        os.chmod(public_copy, 0o644)
        with tempfile.TemporaryDirectory(prefix="aif-ctf-leaf-check-") as temporary:
            leaf_public_der = Path(temporary) / "leaf-public.der"
            _run(
                ["openssl", "pkey", "-in", str(leaf_key), "-pubout", "-outform", "DER", "-out", str(leaf_public_der)],
                "cannot inspect per-instance CTF attestation key",
            )
            leaf_public_digest = file_sha256(leaf_public_der)
        authorization = {
            "schema_version": AUTHORIZATION_SCHEMA,
            "authorization_id": f"{authority['authority_id']}:{profile_id}:{canonical_sha256(instance_id)[:16]}:{generation}",
            "issuer": authority["authority_id"],
            "allowed_environment": "authorized_isolated_ctf",
            "trust_scope": "project_owned_isolated_ctf",
            "allowed_profiles": [profile_id],
            "allowed_instance_ids": [instance_id],
            "valid_from": valid_from.isoformat(),
            "expires_at": expires_at.isoformat(),
            "multi_instance_allowed": False,
            "identity_manifest_sha256": file_sha256(identity_path),
            "identity_sha256": identity["identity_sha256"],
            "material_sha256": file_sha256(leaf_key),
            "certificate_chain_sha256": file_sha256(chain),
            "material_public_key_sha256": leaf_public_digest,
            "revoked_certificate_sha256": [],
            "allowed_security_levels": ["SOFTWARE"],
            "authority_public_key_sha256": file_sha256(public_copy),
            "authority_public_key_spki_sha256": authority["files"]["authority_public_key"]["spki_sha256"],
            "authority_certificate_sha256_fingerprint": authority["files"]["authority_certificate"]["certificate_sha256_fingerprint"],
            "authorization_signature_required": True,
            "oem_or_google_trust_claimed": False,
        }
        write_new_json(authorization_path, authorization, mode=0o600)
        _run(
            ["openssl", "dgst", "-sha256", "-sign", str(root_key), "-out", str(signature), str(authorization_path)],
            "cannot sign per-instance CTF authorization",
        )
        os.chmod(signature, 0o600)
        binding = audit_and_bind(
            repository=repository,
            material_path=leaf_key,
            certificate_chain_path=chain,
            authorization_path=authorization_path,
            authorization_signature_path=signature,
            authorization_public_key_path=public_copy,
            trusted_authority_public_key_sha256={file_sha256(root_public_key)},
            trusted_ctf_authorities=trusted_ctf_authorities,
            identity_manifest_path=identity_path,
            profile_id=profile_id,
            instance_id=instance_id,
            generation=generation,
            output_path=binding_path,
            now=issued_at,
        )
        _reserve_issuance(
            index_path=issuance_index,
            profile_id=profile_id,
            instance_id=instance_id,
            generation=generation,
            identity_sha256=identity["identity_sha256"],
            authority_spki_sha256=authority["files"]["authority_public_key"]["spki_sha256"],
            binding_sha256=canonical_sha256(binding),
        )
        issuance = {
            "schema_version": ISSUANCE_SCHEMA,
            "allowed_environment": "authorized_isolated_ctf",
            "trust_scope": "project_owned_isolated_ctf",
            "authority_id": authority["authority_id"],
            "issued_at": issued_at.isoformat(),
            "binding": binding["binding"],
            "issuance_record_sha256": issuance_record_sha256,
            "issuance_ledger_sha256": file_sha256(issuance_index),
            "files": {
                "attestation_private_key": {"filename": leaf_key.name, "sha256": file_sha256(leaf_key), "mode": "0600", "export_allowed": False},
                "attestation_chain": {"filename": chain.name, "sha256": file_sha256(chain)},
                "authorization": {"filename": authorization_path.name, "sha256": file_sha256(authorization_path)},
                "authorization_signature": {"filename": signature.name, "sha256": file_sha256(signature)},
                "authority_public_key": {"filename": public_copy.name, "sha256": file_sha256(public_copy)},
                "keybox_binding_manifest": {"filename": binding_path.name, "sha256": file_sha256(binding_path)},
            },
            "provisioning_state": "material_issued_not_loaded",
            "runtime_eligible": False,
            "issuance_ledger": {
                "state": "Finalized",
                "scope": "local_sealed_filesystem_only",
                "rollback_protection": "Blocked",
                "remote_append_only_cas_receipt": None,
            },
            "keymint_loaded": False,
            "runtime_challenge_verified": False,
            "remote_ctf_verifier_passed": False,
            "claims": binding["claims"],
        }
        write_new_json(issuance_path, issuance, mode=0o600)
        _run(
            ["openssl", "dgst", "-sha256", "-sign", str(root_key), "-out", str(issuance_signature), str(issuance_path)],
            "cannot sign finalized CTF issuance manifest",
        )
        os.chmod(issuance_signature, 0o600)
        write_new_json(
            issuance_reference,
            {
                "schema_version": "aif.ctf-keybox-issuance-reference/v1",
                "issuance_manifest_sha256": file_sha256(issuance_path),
                "signature_sha256": file_sha256(issuance_signature),
                "authority_public_key_sha256": file_sha256(public_copy),
                "authority_public_key_spki_sha256": authority["files"]["authority_public_key"]["spki_sha256"],
                "runtime_eligible": False,
                "reason": "remote append-only issuance receipt and KeyMint load evidence are absent",
            },
            mode=0o600,
        )
        return issuance
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise
