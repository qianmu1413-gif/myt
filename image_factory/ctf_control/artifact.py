#!/usr/bin/env python3
"""Cryptographically bound build preflight and artifact manifests."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import struct
import subprocess
import tarfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .common import (
    ContractError, canonical_sha256, file_sha256, load_object, require_sha256,
    verdict, verify_signed_json_receipt_with_digests, write_new_json,
)


ARTIFACT_SCHEMA = "aif.artifact-manifest/v1"
TRUST_SCHEMA = "aif.ctf-build-evidence-trust/v1"
SIGNED_REFERENCE_SCHEMA = "aif.detached-signed-json-reference/v1"
SOURCE_REVISION = "android-14.0.0_r45"
BUILD_CONTRACT_RELATIVE = "image_factory/build/aif_phone14_r45_ctf/build_contract.json"
BUILD_PIPELINE_RELATIVE = ".cnb/aif_r45_ctf_build.yml"
BUILD_RECEIPT_NAMES = {
    "cnb_budget_live", "cross_build_cache_persistent",
    "apk_apex_release_sign_mapping", "signing_key_domain_separated_from_keybox",
    "arm64_kvm_present", "drm_render_node_present",
}
TRUST_ROLES = (
    "prerequisite_receipt_public_key_sha256",
    "build_authorization_public_key_sha256",
    "formal_build_receipt_public_key_sha256",
    "release_signing_manifest_public_key_sha256",
)
REQUIRED_ARTIFACTS = (
    "boot.img", "init_boot.img", "vendor_boot.img", "vbmeta.img",
    "vbmeta_system.img", "vbmeta_vendor_dlkm.img", "super.img", "system.img",
    "system_ext.img", "product.img", "vendor.img", "odm.img", "vendor_dlkm.img",
    "userdata.img", "signed_target_files.zip", "cvd-host_package.tar.gz",
    "sbom.spdx.json", "oci-manifest.json", "signing_manifest.json",
)
NONCE_RE = re.compile(r"^[A-Za-z0-9._:-]{32,128}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


def _utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ContractError(f"{field} must be an ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{field} must be an ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ContractError(f"{field} must use UTC")
    return parsed.astimezone(timezone.utc)


def _window(payload: dict[str, Any], now: datetime, *, maximum: timedelta) -> None:
    issued = _utc(payload.get("issued_at"), "issued_at")
    expires = _utc(payload.get("expires_at"), "expires_at")
    observed = _utc(payload.get("observed_at"), "observed_at")
    if expires <= issued or expires - issued > maximum:
        raise ContractError("signed evidence has an invalid validity window")
    if not issued <= observed <= expires:
        raise ContractError("observed_at is outside the signed validity window")
    if not issued <= now <= expires:
        raise ContractError("signed evidence is not currently valid")


def _regular_nonempty(path: Path, field: str) -> Path:
    if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
        raise ContractError(f"{field} must be a non-empty regular file")
    return path


def _relative_file(root: Path, value: Any, field: str) -> Path:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ContractError(f"{field} must be a non-empty relative path")
    resolved_root = root.resolve()
    candidate = resolved_root / value
    cursor = resolved_root
    for part in Path(value).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ContractError(f"{field} cannot traverse a symbolic link")
    path = candidate.resolve()
    if resolved_root not in path.parents:
        raise ContractError(f"{field} escapes its evidence root")
    return _regular_nonempty(path, field)


def _wrapper_file(root: Path, path: Path, field: str) -> Path:
    if path.expanduser().is_symlink():
        raise ContractError(f"{field} cannot be a symbolic link")
    resolved_root = root.expanduser().resolve()
    resolved = path.expanduser().resolve()
    if resolved_root not in resolved.parents:
        raise ContractError(f"{field} must remain inside the evidence root")
    return _regular_nonempty(resolved, field)


def _valid_sparse(path: Path) -> bool:
    with path.open("rb") as handle:
        header = handle.read(28)
        if len(header) != 28:
            return False
        magic, major, _minor, file_header, chunk_header, block_size, total_blocks, total_chunks, _checksum = struct.unpack("<IHHHHIIII", header)
        if magic != 0xED26FF3A or major != 1 or file_header < 28 or chunk_header < 12:
            return False
        if block_size < 4096 or block_size & (block_size - 1) or total_blocks <= 0 or total_chunks <= 0:
            return False
        handle.seek(file_header)
        represented = 0
        for _ in range(total_chunks):
            raw = handle.read(chunk_header)
            if len(raw) != chunk_header:
                return False
            chunk_type, _reserved, chunk_blocks, total_size = struct.unpack("<HHII", raw[:12])
            payload_size = {
                0xCAC1: chunk_blocks * block_size,
                0xCAC2: 4,
                0xCAC3: 0,
                0xCAC4: 4,
            }.get(chunk_type)
            if payload_size is None or total_size != chunk_header + payload_size:
                return False
            if len(handle.read(payload_size)) != payload_size:
                return False
            if chunk_type != 0xCAC4:
                represented += chunk_blocks
        return represented == total_blocks and handle.read(1) == b""


def _valid_filesystem_or_lp(path: Path) -> bool:
    with path.open("rb") as handle:
        prefix = handle.read(12288)
    if prefix[:4] == b"\x3a\xff\x26\xed":
        return _valid_sparse(path)
    if len(prefix) >= 1082 and prefix[1080:1082] == b"\x53\xef":  # ext4
        return True
    if len(prefix) >= 1028 and prefix[1024:1028] in {b"\xe2\xe1\xf5\xe0", b"\x10\x20\xf5\xf2"}:  # EROFS/F2FS
        return True
    return any(len(prefix) >= offset + 4 and prefix[offset:offset + 4] == b"gDla" for offset in (0, 4096, 8192))


def _validate_artifact_format(path: Path, name: str) -> None:
    if name in {"boot.img", "init_boot.img"}:
        with path.open("rb") as handle:
            magic = handle.read(8)
        if magic != b"ANDROID!":
            raise ContractError(f"{name} has no Android boot image magic")
    elif name == "vendor_boot.img":
        with path.open("rb") as handle:
            magic = handle.read(8)
        if magic != b"VNDRBOOT":
            raise ContractError("vendor_boot.img has no Android vendor boot magic")
    elif name.startswith("vbmeta") and name.endswith(".img"):
        with path.open("rb") as handle:
            magic = handle.read(4)
        if magic != b"AVB0":
            raise ContractError(f"{name} has no AVB0 magic")
    elif name.endswith(".img"):
        if not _valid_filesystem_or_lp(path):
            raise ContractError(f"{name} has no supported sparse/ext4/EROFS/F2FS/LP container")
    elif name == "signed_target_files.zip":
        try:
            with zipfile.ZipFile(path) as archive:
                if not archive.namelist() or archive.testzip() is not None:
                    raise ContractError("signed target-files ZIP is empty or corrupt")
        except (OSError, zipfile.BadZipFile) as exc:
            raise ContractError("signed target-files ZIP is unreadable") from exc
    elif name == "cvd-host_package.tar.gz":
        try:
            with tarfile.open(path, "r:*") as archive:
                if not archive.getmembers():
                    raise ContractError("CVD host package is empty")
        except (OSError, tarfile.TarError) as exc:
            raise ContractError("CVD host package is unreadable") from exc
    elif name == "sbom.spdx.json":
        payload = load_object(path)
        if not isinstance(payload.get("spdxVersion"), str) or not payload["spdxVersion"].startswith("SPDX-") or not all(isinstance(payload.get(field), str) and payload[field] for field in ("SPDXID", "name", "dataLicense")):
            raise ContractError("SBOM is not a minimally valid SPDX JSON document")
    elif name == "oci-manifest.json":
        payload = load_object(path)
        if payload.get("schema_version") == "aif.registry-live-readback/v1":
            identity = payload.get("canonical_identity")
            live_valid = (
                payload.get("result") == "Passed" and payload.get("status") == "Confirmed"
                and isinstance(identity, str) and re.search(r"@sha256:[0-9a-f]{64}$", identity) is not None
                and payload.get("manifest_digest") == identity.rsplit("@", 1)[1]
                and isinstance(payload.get("config_digest"), str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", payload["config_digest"]) is not None
                and payload.get("platform") == {"os": "linux", "architecture": "arm64"}
                and isinstance(payload.get("verified_labels"), dict) and bool(payload["verified_labels"])
            )
            if not live_valid:
                raise ContractError("OCI live readback is not a valid structured registry receipt")
            return
        layers = payload.get("layers") if isinstance(payload.get("layers"), list) else []
        descriptors = [payload.get("config"), *layers]
        valid_descriptors = bool(layers) and all(
            isinstance(item, dict)
            and isinstance(item.get("mediaType"), str) and bool(item["mediaType"])
            and isinstance(item.get("digest"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", item["digest"]) is not None
            and isinstance(item.get("size"), int) and item["size"] >= 0
            for item in descriptors
        )
        if payload.get("schemaVersion") != 2 or not isinstance(payload.get("mediaType"), str) or not valid_descriptors:
            raise ContractError("OCI manifest is not a minimally valid OCI image manifest")


def _git(repository: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), *arguments], capture_output=True,
        text=True, timeout=10, check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        raise ContractError("cannot verify pipeline identity against Git")
    return completed.stdout.strip()


def _remote_slug(url: str) -> str:
    value = url.strip().removesuffix(".git").rstrip("/")
    for marker in ("cnb.cool/", "cnb.cool:"):
        if marker in value:
            slug = value.split(marker, 1)[1]
            if SLUG_RE.fullmatch(slug):
                return slug
    raise ContractError("CNB Git remote does not contain a valid repository slug")


def _tracked_pipeline_sha256(repository: Path, commit: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), "show", f"{commit}:{BUILD_PIPELINE_RELATIVE}"],
        capture_output=True, timeout=10, check=False,
    )
    if completed.returncode != 0 or not completed.stdout:
        raise ContractError("formal pipeline is not tracked by the bound Git commit")
    return hashlib.sha256(completed.stdout).hexdigest()


def bind_pipeline_context(
    document: dict[str, Any], repository: Path, *, repository_slug: str,
    pipeline_commit: str, pipeline_sha256: str, pipeline_file: Path,
) -> dict[str, Any]:
    """Bind supplied CNB identity only after checking Git and the real pipeline file."""
    if not SLUG_RE.fullmatch(repository_slug):
        raise ContractError("repository_slug format is invalid")
    if not COMMIT_RE.fullmatch(pipeline_commit):
        raise ContractError("pipeline_commit must be a lowercase 40-hex Git commit")
    expected_pipeline_sha = require_sha256(pipeline_sha256, "pipeline sha256")
    repository = repository.resolve()
    expected_path = repository / BUILD_PIPELINE_RELATIVE
    if pipeline_file.expanduser().resolve() != expected_path:
        raise ContractError(f"formal pipeline path is frozen to {BUILD_PIPELINE_RELATIVE}")
    _regular_nonempty(expected_path, "CNB pipeline")
    if file_sha256(expected_path) != expected_pipeline_sha:
        raise ContractError(f"pipeline SHA-256 does not match the real {BUILD_PIPELINE_RELATIVE}")
    if _git(repository, "rev-parse", "HEAD") != pipeline_commit:
        raise ContractError("pipeline commit does not match repository HEAD")
    if _tracked_pipeline_sha256(repository, pipeline_commit) != expected_pipeline_sha:
        raise ContractError("pipeline SHA-256 does not match the file stored in the bound commit")
    if _remote_slug(_git(repository, "remote", "get-url", "cnb")) != repository_slug:
        raise ContractError("repository slug does not match the pinned CNB Git remote")
    bound = json.loads(json.dumps(document))
    bound["pipeline"] = {
        "path": BUILD_PIPELINE_RELATIVE, "git_remote": "cnb",
        "repository_slug": repository_slug, "pipeline_commit": pipeline_commit,
        "pipeline_sha256": expected_pipeline_sha,
    }
    context = {
        "schema_version": "aif.ctf-build-context/v1",
        "source_revision": bound.get("source_revision"), "product": bound.get("product"),
        "gms_policy": bound.get("gms_policy"), "variants": bound.get("variants"),
        "sync_retry_limit": bound.get("sync_retry_limit"),
        "build_contract_path": bound["build_contract"]["path"],
        "build_contract_sha256": bound["build_contract"]["sha256"],
        "pipeline": bound["pipeline"],
    }
    bound["build_context_sha256"] = canonical_sha256(context)
    return bound


def validate_build_trust_policy(policy: dict[str, Any] | None) -> dict[str, set[str]]:
    if not isinstance(policy, dict) or policy.get("schema_version") != TRUST_SCHEMA:
        raise ContractError("unsupported or missing build evidence trust policy")
    result: dict[str, set[str]] = {}
    for role in TRUST_ROLES:
        values = policy.get(role)
        if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
            raise ContractError(f"trust policy {role} must be a list")
        normalized = {require_sha256(item, role) for item in values}
        if len(normalized) != len(values):
            raise ContractError(f"trust policy {role} contains duplicate keys")
        result[role] = normalized
    return result


def _verify_reference(reference: Any, *, evidence_root: Path, trusted_keys: set[str]) -> tuple[dict[str, Any], dict[str, str]]:
    if not isinstance(reference, dict) or reference.get("schema_version") != SIGNED_REFERENCE_SCHEMA:
        raise ContractError("evidence must use a detached-signed JSON reference")
    if set(reference) != {"schema_version", "path", "sha256", "signature_path", "public_key_path"}:
        raise ContractError("signed reference has unexpected or missing fields")
    expected = require_sha256(reference.get("sha256"), "signed reference sha256")
    receipt_path = _relative_file(evidence_root, reference.get("path"), "signed payload")
    signature_path = _relative_file(evidence_root, reference.get("signature_path"), "detached signature")
    public_key_path = _relative_file(evidence_root, reference.get("public_key_path"), "public key")
    payload, signed_digests = verify_signed_json_receipt_with_digests(
        receipt_path=receipt_path, signature_path=signature_path,
        public_key_path=public_key_path, trusted_public_key_sha256=trusted_keys,
    )
    if signed_digests["receipt_sha256"] != expected:
        raise ContractError("signed payload digest mismatch")
    return payload, {
        "payload_path": str(receipt_path), "payload_sha256": expected,
        "signature_sha256": signed_digests["signature_sha256"],
        "public_key_sha256": signed_digests["public_key_sha256"],
    }


def build_context_sha256(document: dict[str, Any], repository: Path) -> str:
    contract = document.get("build_contract")
    if not isinstance(contract, dict) or set(contract) != {"path", "sha256"}:
        raise ContractError("build_contract must contain only path and sha256")
    if contract.get("path") != BUILD_CONTRACT_RELATIVE:
        raise ContractError("formal build contract path is frozen")
    expected = require_sha256(contract.get("sha256"), "build contract sha256")
    contract_path = _relative_file(repository, contract["path"], "build contract")
    if file_sha256(contract_path) != expected:
        raise ContractError("build contract digest mismatch")
    contract_payload = load_object(contract_path)
    if not isinstance(contract_payload.get("source"), dict) or contract_payload["source"].get("revision") != SOURCE_REVISION:
        raise ContractError("build contract is not bound to android-14.0.0_r45")
    pipeline = document.get("pipeline")
    if not isinstance(pipeline, dict) or set(pipeline) != {
        "path", "git_remote", "repository_slug", "pipeline_commit", "pipeline_sha256"
    }:
        raise ContractError("verified CNB pipeline identity is missing")
    if pipeline.get("path") != BUILD_PIPELINE_RELATIVE or pipeline.get("git_remote") != "cnb":
        raise ContractError("formal CNB pipeline path and remote are frozen")
    if not isinstance(pipeline.get("repository_slug"), str) or not SLUG_RE.fullmatch(pipeline["repository_slug"]):
        raise ContractError("repository_slug format is invalid")
    if not isinstance(pipeline.get("pipeline_commit"), str) or not COMMIT_RE.fullmatch(pipeline["pipeline_commit"]):
        raise ContractError("pipeline_commit format is invalid")
    require_sha256(pipeline.get("pipeline_sha256"), "pipeline sha256")
    actual_pipeline = _relative_file(repository, pipeline["path"], "CNB pipeline")
    if file_sha256(actual_pipeline) != pipeline["pipeline_sha256"]:
        raise ContractError("pipeline content no longer matches the frozen digest")
    if _git(repository, "rev-parse", "HEAD") != pipeline["pipeline_commit"]:
        raise ContractError("repository HEAD no longer matches the frozen pipeline commit")
    if _tracked_pipeline_sha256(repository, pipeline["pipeline_commit"]) != pipeline["pipeline_sha256"]:
        raise ContractError("bound Git commit no longer supplies the frozen pipeline bytes")
    if _remote_slug(_git(repository, "remote", "get-url", pipeline["git_remote"])) != pipeline["repository_slug"]:
        raise ContractError("CNB remote no longer matches the frozen repository slug")
    context = {
        "schema_version": "aif.ctf-build-context/v1",
        "source_revision": document.get("source_revision"), "product": document.get("product"),
        "gms_policy": document.get("gms_policy"), "variants": document.get("variants"),
        "sync_retry_limit": document.get("sync_retry_limit"),
        "build_contract_path": contract["path"], "build_contract_sha256": expected,
        "pipeline": pipeline,
    }
    digest = canonical_sha256(context)
    if document.get("build_context_sha256") != digest:
        raise ContractError("build context digest mismatch")
    return digest


def _validate_binding(payload: dict[str, Any], *, context_sha256: str, contract_sha256: str) -> None:
    if payload.get("source_revision") != SOURCE_REVISION:
        raise ContractError("signed evidence is not bound to android-14.0.0_r45")
    if payload.get("build_contract_sha256") != contract_sha256:
        raise ContractError("signed evidence build contract binding mismatch")
    if payload.get("build_context_sha256") != context_sha256:
        raise ContractError("signed evidence build context binding mismatch")


def _receipt_set(records: dict[str, dict[str, str]]) -> str:
    return canonical_sha256({name: records[name] for name in sorted(records)})


def _secure_fd(fd: int, field: str, *, directory: bool = False) -> None:
    details = os.fstat(fd)
    expected_type = stat.S_ISDIR(details.st_mode) if directory else stat.S_ISREG(details.st_mode)
    expected_mode = 0o700 if directory else 0o600
    if not expected_type or details.st_uid != os.getuid() or stat.S_IMODE(details.st_mode) != expected_mode:
        raise ContractError(f"{field} must be current-owner mode {expected_mode:o}")
    if not directory and details.st_nlink != 1:
        raise ContractError(f"{field} must not be hard-linked")


def consume_build_authorization(
    authorization: dict[str, Any], *, ledger_path: Path, authorization_sha256: str,
    consumed_at: datetime,
) -> dict[str, Any]:
    """Atomically consume a validated build nonce; replay raises ContractError."""
    nonce = authorization.get("build_nonce")
    if not isinstance(nonce, str) or not NONCE_RE.fullmatch(nonce):
        raise ContractError("build nonce format is invalid")
    if authorization.get("one_shot") is not True:
        raise ContractError("build authorization must be one-shot")
    authorization_sha256 = require_sha256(authorization_sha256, "authorization sha256")
    require_sha256(authorization.get("build_context_sha256"), "authorization build context sha256")
    require_sha256(authorization.get("receipt_set_sha256"), "authorization receipt-set sha256")
    if consumed_at.tzinfo is None or consumed_at.utcoffset() != timedelta(0):
        raise ContractError("authorization consumption time must use UTC")
    ledger_path = ledger_path.expanduser().absolute()
    parent = ledger_path.parent
    try:
        parent_details = os.lstat(parent)
    except OSError as exc:
        raise ContractError("authorization ledger parent must be pre-provisioned") from exc
    if stat.S_ISLNK(parent_details.st_mode) or not stat.S_ISDIR(parent_details.st_mode):
        raise ContractError("authorization ledger parent must be a real directory")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    try:
        parent_fd = os.open(parent, os.O_RDONLY | directory_flag | nofollow | cloexec)
    except OSError as exc:
        raise ContractError("cannot securely open authorization ledger parent") from exc
    nonce_sha256 = hashlib.sha256(b"aif-build-nonce\0" + nonce.encode("utf-8")).hexdigest()
    lock_fd: int | None = None
    temporary_name: str | None = None
    try:
        _secure_fd(parent_fd, "authorization ledger parent", directory=True)
        try:
            lock_fd = os.open(
                ledger_path.name + ".lock",
                os.O_RDWR | os.O_CREAT | nofollow | cloexec, 0o600, dir_fd=parent_fd,
            )
        except OSError as exc:
            raise ContractError("cannot securely open authorization ledger lock") from exc
        _secure_fd(lock_fd, "authorization ledger lock")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            ledger_fd = os.open(ledger_path.name, os.O_RDONLY | nofollow | cloexec, dir_fd=parent_fd)
        except FileNotFoundError:
            ledger = {"schema_version": "aif.ctf-build-authorization-ledger/v1", "consumed": {}}
            consumed = ledger["consumed"]
        except OSError as exc:
            raise ContractError("cannot securely open authorization ledger") from exc
        else:
            try:
                _secure_fd(ledger_fd, "authorization ledger")
                with os.fdopen(os.dup(ledger_fd), "r", encoding="utf-8") as handle:
                    try:
                        ledger = json.load(handle)
                    except json.JSONDecodeError as exc:
                        raise ContractError("authorization ledger is malformed") from exc
            finally:
                os.close(ledger_fd)
            consumed = ledger.get("consumed") if isinstance(ledger, dict) else None
            if ledger.get("schema_version") != "aif.ctf-build-authorization-ledger/v1" or not isinstance(consumed, dict):
                raise ContractError("unsupported or malformed authorization ledger")
        if nonce_sha256 in consumed:
            raise ContractError("build authorization nonce has already been consumed")
        consumed[nonce_sha256] = {
            "authorization_sha256": authorization_sha256,
            "build_context_sha256": authorization["build_context_sha256"],
            "receipt_set_sha256": authorization["receipt_set_sha256"],
            "consumed_at": consumed_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        temporary_name = f".{ledger_path.name}.{secrets.token_hex(12)}.tmp"
        try:
            temporary_fd = os.open(
                temporary_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow | cloexec,
                0o600, dir_fd=parent_fd,
            )
        except OSError as exc:
            raise ContractError("cannot securely create authorization ledger update") from exc
        try:
            _secure_fd(temporary_fd, "authorization ledger update")
            with os.fdopen(os.dup(temporary_fd), "w", encoding="utf-8") as handle:
                json.dump(ledger, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            os.close(temporary_fd)
        os.replace(temporary_name, ledger_path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        temporary_name = None
        os.fsync(parent_fd)
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        if lock_fd is not None:
            os.close(lock_fd)
        os.close(parent_fd)
    return {"nonce_sha256": nonce_sha256, "authorization_sha256": authorization_sha256}


def evaluate_build_preconditions(
    document: dict[str, Any], repository: Path, *, trust_policy: dict[str, Any] | None = None,
    authorization_ledger_path: Path | None = None, consume_authorization: bool = False,
    evidence_root: Path | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    if document.get("schema_version") != "aif.ctf-build-preconditions/v1":
        raise ContractError("unsupported build preconditions")
    if document.get("source_revision") != SOURCE_REVISION:
        raise ContractError("formal source revision must remain android-14.0.0_r45")
    if document.get("sync_retry_limit") != 2:
        raise ContractError("sync retry limit must remain exactly 2")
    checked_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    reference_root = (evidence_root or repository).expanduser()
    if reference_root.is_symlink() or not reference_root.is_dir():
        raise ContractError("build evidence root is missing or unsafe")
    resolved_evidence = reference_root.resolve()
    resolved_repository = repository.resolve()
    if consume_authorization and (
        resolved_evidence == resolved_repository or resolved_repository in resolved_evidence.parents
    ):
        raise ContractError("formal build evidence root must remain outside the repository")
    contract_sha = document["build_contract"]["sha256"]
    try:
        context_sha = build_context_sha256(document, repository)
    except ContractError as exc:
        checks = {
            name: verdict("Blocked", "Confirmed", reason="verified build context is unavailable")
            for name in sorted(BUILD_RECEIPT_NAMES)
        }
        checks["pipeline_context"] = verdict("Blocked", "Confirmed", reason=str(exc))
        checks["explicit_build_authorization"] = verdict("Blocked", "Confirmed", reason="verified build context is unavailable")
        checks["authorization_nonce_consumed"] = verdict("Blocked", "Confirmed", reason="verified build context is unavailable")
        return {
            "schema_version": "aif.ctf-build-preflight-report/v1", "source_revision": SOURCE_REVISION,
            "build_contract_sha256": contract_sha, "build_context_sha256": None,
            "receipt_set_sha256": None, "prerequisites": {}, "checks": checks, "build_may_start": False,
            "result": "Blocked", "status": "Confirmed", "sync_retry_limit": 2,
            "single_controlled_formal_build": True,
        }
    try:
        trust = validate_build_trust_policy(trust_policy)
    except ContractError as exc:
        trust = {role: set() for role in TRUST_ROLES}
        trust_error = str(exc)
    else:
        trust_error = None
    receipts = document.get("required_receipts")
    if not isinstance(receipts, dict) or set(receipts) != BUILD_RECEIPT_NAMES:
        raise ContractError("build preconditions must contain the exact frozen receipt set")
    checks: dict[str, Any] = {}
    checks["pipeline_context"] = verdict(
        "Passed", "Confirmed", repository_slug=document["pipeline"]["repository_slug"],
        pipeline_commit=document["pipeline"]["pipeline_commit"],
        pipeline_sha256=document["pipeline"]["pipeline_sha256"],
    )
    records: dict[str, dict[str, str]] = {}
    prerequisites: dict[str, dict[str, str]] = {}
    host_bindings: dict[str, str] = {}
    for name in sorted(BUILD_RECEIPT_NAMES):
        try:
            if trust_error:
                raise ContractError(trust_error)
            payload, proof = _verify_reference(
                receipts[name], evidence_root=reference_root,
                trusted_keys=trust["prerequisite_receipt_public_key_sha256"],
            )
            if payload.get("schema_version") != "aif.ctf-prerequisite-receipt/v1":
                raise ContractError("unsupported prerequisite receipt")
            if payload.get("capability") != name or payload.get("result") != "Passed" or payload.get("status") != "Confirmed":
                raise ContractError("prerequisite receipt did not pass")
            require_sha256(payload.get("evidence_sha256"), "prerequisite evidence sha256")
            host = require_sha256(payload.get("host_fingerprint_sha256"), "receipt host fingerprint")
            if not isinstance(payload.get("producer"), str) or not payload["producer"].strip():
                raise ContractError("prerequisite receipt producer is missing")
            _validate_binding(payload, context_sha256=context_sha, contract_sha256=contract_sha)
            _window(payload, checked_at, maximum=timedelta(hours=24))
            records[name] = {
                "payload_sha256": proof["payload_sha256"],
                "signer_public_key_sha256": proof["public_key_sha256"],
                "host_fingerprint_sha256": host,
                "evidence_sha256": payload["evidence_sha256"],
            }
            prerequisites[name] = {
                "role": "prerequisite_receipt",
                "capability": name,
                **records[name],
            }
            host_bindings[name] = host
            checks[name] = verdict("Passed", "Confirmed", signed_evidence=records[name])
        except ContractError as exc:
            checks[name] = verdict("Blocked", "Confirmed", reason=str(exc))
    receipt_set_sha = _receipt_set(records) if len(records) == len(BUILD_RECEIPT_NAMES) else None
    authorization: dict[str, Any] | None = None
    authorization_proof: dict[str, str] | None = None
    try:
        if trust_error:
            raise ContractError(trust_error)
        if receipt_set_sha is None:
            raise ContractError("complete signed receipt set is required")
        authorization, authorization_proof = _verify_reference(
            document.get("build_authorization"), evidence_root=reference_root,
            trusted_keys=trust["build_authorization_public_key_sha256"],
        )
        if authorization.get("schema_version") != "aif.ctf-one-shot-build-authorization/v1":
            raise ContractError("unsupported build authorization")
        if authorization.get("approved") is not True or authorization.get("one_shot") is not True:
            raise ContractError("build authorization is not an approved one-shot grant")
        if not isinstance(authorization.get("build_nonce"), str) or not NONCE_RE.fullmatch(authorization["build_nonce"]):
            raise ContractError("build nonce format is invalid")
        _validate_binding(authorization, context_sha256=context_sha, contract_sha256=contract_sha)
        if authorization.get("receipt_set_sha256") != receipt_set_sha:
            raise ContractError("authorization receipt-set binding mismatch")
        if authorization.get("receipt_host_fingerprints") != host_bindings:
            raise ContractError("authorization host bindings mismatch")
        for field in ("repository_slug", "pipeline_commit", "pipeline_sha256"):
            if authorization.get(field) != document["pipeline"][field]:
                raise ContractError(f"authorization {field} binding mismatch")
        _window(authorization, checked_at, maximum=timedelta(minutes=15))
        checks["explicit_build_authorization"] = verdict(
            "Passed", "Confirmed", payload_sha256=authorization_proof["payload_sha256"],
            signer_public_key_sha256=authorization_proof["public_key_sha256"],
        )
    except ContractError as exc:
        checks["explicit_build_authorization"] = verdict("Blocked", "Confirmed", reason=str(exc))
    if authorization is not None and checks["explicit_build_authorization"]["result"] == "Passed" and consume_authorization:
        try:
            if authorization_ledger_path is None:
                raise ContractError("controlled authorization ledger is required")
            consumed = consume_build_authorization(
                authorization, ledger_path=authorization_ledger_path,
                authorization_sha256=authorization_proof["payload_sha256"], consumed_at=checked_at,
            )
            checks["authorization_nonce_consumed"] = verdict("Passed", "Confirmed", **consumed)
        except ContractError as exc:
            checks["authorization_nonce_consumed"] = verdict("Blocked", "Confirmed", reason=str(exc))
    else:
        checks["authorization_nonce_consumed"] = verdict(
            "Blocked", "Confirmed", reason=(
                "one-shot authorization was not atomically consumed"
                if not consume_authorization else "authorization did not validate"
            ),
        )
    ready = all(item["result"] == "Passed" for item in checks.values())
    return {
        "schema_version": "aif.ctf-build-preflight-report/v1", "source_revision": SOURCE_REVISION,
        "build_contract_sha256": contract_sha, "build_context_sha256": context_sha,
        "receipt_set_sha256": receipt_set_sha, "prerequisites": prerequisites, "checks": checks,
        "build_may_start": ready, "result": "Passed" if ready else "Blocked",
        "status": "Confirmed", "sync_retry_limit": 2,
        "single_controlled_formal_build": True,
    }


def create_artifact_manifest(
    *, artifact_dir: Path, build_receipt_path: Path, output_path: Path,
    runtime_target: str, variant: str, signing_manifest_reference_path: Path | None = None,
    evidence_root: Path | None = None, trust_policy: dict[str, Any] | None = None,
    preconditions: dict[str, Any] | None = None, repository: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if runtime_target not in {"independent_arm64_kvm", "magiccloud_v3"}:
        raise ContractError("unsupported runtime target")
    if variant not in {"diagnostic", "formal"}:
        raise ContractError("unsupported image variant")
    if any(value is None for value in (signing_manifest_reference_path, evidence_root, trust_policy, preconditions, repository)):
        raise ContractError("signed artifact evidence, trust policy, and frozen preconditions are required")
    trust = validate_build_trust_policy(trust_policy)
    checked_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    context_sha = build_context_sha256(preconditions, repository)
    contract_sha = preconditions["build_contract"]["sha256"]
    if artifact_dir.is_symlink() or not artifact_dir.is_dir():
        raise ContractError("artifact directory is missing or unsafe")
    resolved_evidence = evidence_root.expanduser().resolve()
    resolved_repository = repository.resolve()
    if evidence_root.expanduser().is_symlink() or not resolved_evidence.is_dir():
        raise ContractError("artifact evidence root is missing or unsafe")
    if resolved_evidence == resolved_repository or resolved_repository in resolved_evidence.parents:
        raise ContractError("formal artifact evidence root must remain outside the repository")
    artifact_dir = artifact_dir.resolve()
    files: dict[str, Any] = {}
    missing: list[str] = []
    for name in REQUIRED_ARTIFACTS:
        path = artifact_dir / name
        try:
            _regular_nonempty(path, f"artifact {name}")
            _validate_artifact_format(path, name)
        except ContractError:
            missing.append(name)
            continue
        files[name] = {"sha256": file_sha256(path), "size": path.stat().st_size}
    if missing:
        raise ContractError("artifact set is incomplete or unsafe: " + ", ".join(missing))
    artifact_set_sha = canonical_sha256(files)
    receipt, receipt_proof = _verify_reference(
        load_object(_wrapper_file(evidence_root, build_receipt_path, "build receipt reference")), evidence_root=evidence_root,
        trusted_keys=trust["formal_build_receipt_public_key_sha256"],
    )
    signing, signing_proof = _verify_reference(
        load_object(_wrapper_file(evidence_root, signing_manifest_reference_path, "signing manifest reference")), evidence_root=evidence_root,
        trusted_keys=trust["release_signing_manifest_public_key_sha256"],
    )
    if Path(signing_proof["payload_path"]).resolve() != (artifact_dir / "signing_manifest.json").resolve():
        raise ContractError("signed signing manifest is not the artifact signing_manifest.json")
    if receipt.get("schema_version") != "aif.ctf-formal-build-receipt/v1" or receipt.get("result") != "Passed" or receipt.get("status") != "Confirmed":
        raise ContractError("build receipt is not a confirmed formal success")
    _validate_binding(receipt, context_sha256=context_sha, contract_sha256=contract_sha)
    _window(receipt, checked_at, maximum=timedelta(hours=24))
    require_sha256(receipt.get("source_lineage_sha256"), "source lineage sha256")
    require_sha256(receipt.get("host_fingerprint_sha256"), "build host fingerprint")
    if receipt.get("runtime_target") != runtime_target or receipt.get("variant") != variant:
        raise ContractError("build receipt target or variant binding mismatch")
    if receipt.get("artifact_set_sha256") != artifact_set_sha:
        raise ContractError("build receipt artifact-set binding mismatch")
    if receipt.get("signing_manifest_sha256") != files["signing_manifest.json"]["sha256"]:
        raise ContractError("build receipt signing-manifest binding mismatch")
    avb = receipt.get("avb")
    avb_passed = isinstance(avb, dict) and avb.get("positive_boot") == "Passed" and avb.get("tamper_negative") == "Passed"
    if avb_passed:
        require_sha256(avb.get("evidence_sha256"), "AVB evidence sha256")
    forbidden = receipt.get("forbidden_payload_scan")
    payload_clean = isinstance(forbidden, dict) and forbidden.get("xiaohongshu_absent") is True and forbidden.get("account_data_absent") is True and forbidden.get("gms_absent") is True and (variant != "formal" or forbidden.get("debug_or_hook_components_absent") is True)
    if payload_clean:
        require_sha256(forbidden.get("evidence_sha256"), "forbidden payload evidence sha256")
    signed_images = signing.get("artifacts")
    required_signed_images = {name for name in REQUIRED_ARTIFACTS if name.endswith(".img") and name != "userdata.img"}
    signing_passed = (
        signing.get("schema_version") == "aif.release-signing-manifest/v1"
        and signing.get("profile") == "aif_phone14_ctf_release_v1"
        and signing.get("result") == "Passed" and signing.get("status") == "Confirmed"
        and signing.get("default_aosp_test_keys_absent") is True
        and signing.get("source_revision") == SOURCE_REVISION
        and signing.get("build_contract_sha256") == contract_sha
        and signing.get("build_context_sha256") == context_sha
        and signing.get("signed_target_files_sha256") == files["signed_target_files.zip"]["sha256"]
        and isinstance(signed_images, dict) and set(signed_images) == required_signed_images
        and all(signed_images[name] == files[name]["sha256"] for name in required_signed_images)
    )
    if not signing_passed:
        raise ContractError("signed release signing manifest does not bind the exact artifacts")
    _window(signing, checked_at, maximum=timedelta(hours=24))
    require_sha256(signing.get("apk_apex_mapping_evidence_sha256"), "APK/APEX mapping evidence sha256")
    certificates = signing.get("public_certificates")
    if not isinstance(certificates, list) or not certificates:
        raise ContractError("release signing manifest must bind public certificates")
    for certificate in certificates:
        if not isinstance(certificate, dict) or not isinstance(certificate.get("key_id"), str) or not certificate["key_id"]:
            raise ContractError("release certificate entry is malformed")
        require_sha256(certificate.get("sha256"), "release certificate sha256")
    formal_gate = signing_passed and avb_passed and payload_clean and variant == "formal"
    manifest = {
        "schema_version": ARTIFACT_SCHEMA, "source_revision": SOURCE_REVISION,
        "product": "AIF Phone 14", "variant": variant, "runtime_target": runtime_target,
        "build_contract_sha256": contract_sha, "build_context_sha256": context_sha,
        "build_receipt_sha256": receipt_proof["payload_sha256"],
        "build_receipt_signer_public_key_sha256": receipt_proof["public_key_sha256"],
        "signing_manifest_signer_public_key_sha256": signing_proof["public_key_sha256"],
        "files": files, "artifact_set_sha256": artifact_set_sha,
        "signed_partition_set_sha256": canonical_sha256({name: files[name]["sha256"] for name in sorted(required_signed_images)}),
        "source_lineage_sha256": receipt["source_lineage_sha256"],
        "signing_gate": verdict("Passed", "Confirmed"),
        "avb_gate": verdict("Passed" if avb_passed else "Failed", "Confirmed"),
        "forbidden_payload_gate": verdict("Passed" if payload_clean else "Failed", "Confirmed"),
        "formal_artifact_ready": verdict("Passed" if formal_gate else "Failed", "Confirmed"),
        "claims": {"oem_certification": False, "gsma_assignment": False, "google_certification": False, "carrier_certification": False},
    }
    write_new_json(output_path, manifest)
    return manifest
