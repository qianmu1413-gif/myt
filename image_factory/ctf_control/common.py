#!/usr/bin/env python3
"""Shared fail-closed helpers for CTF control-plane manifests."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any


RESULTS = {"Passed", "Failed", "Blocked", "NotRun"}
STATUSES = {"Confirmed", "Unknown"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ContractError(ValueError):
    """Raised when a control-plane contract is unsafe or inconsistent."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"unreadable JSON object: {path}") from exc
    if not isinstance(value, dict):
        raise ContractError(f"JSON root must be an object: {path}")
    return value


def load_object_bytes(payload: bytes, source: str) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"unreadable JSON object: {source}") from exc
    if not isinstance(value, dict):
        raise ContractError(f"JSON root must be an object: {source}")
    return value


def write_new_json(path: Path, value: Any, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    except FileExistsError as exc:
        raise ContractError(f"refusing to overwrite: {path}") from exc
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(payload)


def verdict(result: str, status: str, **details: Any) -> dict[str, Any]:
    if result not in RESULTS or status not in STATUSES:
        raise ContractError(f"invalid verdict: {result}/{status}")
    if result in {"Passed", "Failed", "Blocked"} and status != "Confirmed":
        raise ContractError("observed pass, failure, or block must be Confirmed")
    if result == "NotRun" and status != "Unknown":
        raise ContractError("NotRun must be Unknown")
    return {"result": result, "status": status, **details}


def aggregate(items: list[dict[str, Any]]) -> dict[str, Any]:
    results = [item.get("result") for item in items]
    if "Failed" in results:
        return verdict("Failed", "Confirmed")
    if "Blocked" in results:
        return verdict("Blocked", "Confirmed")
    if results and all(value == "Passed" for value in results):
        return verdict("Passed", "Confirmed")
    return verdict("NotRun", "Unknown")


def ensure_outside_repository(path: Path, repository: Path) -> Path:
    if path.expanduser().is_symlink():
        raise ContractError("restricted material cannot be a symlink")
    lexical = path.expanduser().absolute()
    lexical_repo = repository.expanduser().absolute()
    if lexical == lexical_repo or lexical_repo in lexical.parents:
        raise ContractError("restricted key material must remain outside the repository")
    resolved = path.expanduser().resolve()
    repo = repository.resolve()
    if resolved == repo or repo in resolved.parents:
        raise ContractError("restricted key material must remain outside the repository")
    return resolved


def redact_digest(value: str, domain: str) -> str:
    return hashlib.sha256(f"{domain}\0{value}".encode("utf-8")).hexdigest()


def require_sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ContractError(f"{field} must be a lowercase SHA-256 digest")
    return value


def read_regular_file_once(path: Path) -> bytes:
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise ContractError(f"signed receipt input is missing or unsafe: {path}") from exc
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
            raise ContractError(f"signed receipt input is missing or unsafe: {path}")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def verify_signed_json_receipt_with_digests(
    *,
    receipt_path: Path,
    signature_path: Path,
    public_key_path: Path,
    trusted_public_key_sha256: set[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    receipt_bytes = read_regular_file_once(receipt_path)
    signature_bytes = read_regular_file_once(signature_path)
    public_key_bytes = read_regular_file_once(public_key_path)
    digests = {
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "signature_sha256": hashlib.sha256(signature_bytes).hexdigest(),
        "public_key_sha256": hashlib.sha256(public_key_bytes).hexdigest(),
    }
    key_digest = digests["public_key_sha256"]
    if key_digest not in trusted_public_key_sha256:
        raise ContractError("receipt signer is not in the frozen trust policy")
    with tempfile.TemporaryDirectory(prefix="aif-signed-receipt-") as temporary:
        frozen_root = Path(temporary)
        frozen_receipt = frozen_root / "receipt.json"
        frozen_signature = frozen_root / "receipt.sig"
        frozen_public_key = frozen_root / "public.pem"
        frozen_public_der = frozen_root / "public.der"
        for path, payload in (
            (frozen_receipt, receipt_bytes),
            (frozen_signature, signature_bytes),
            (frozen_public_key, public_key_bytes),
        ):
            path.write_bytes(payload)
            path.chmod(0o600)
        try:
            verified = subprocess.run(
                [
                    "openssl", "dgst", "-sha256", "-verify", str(frozen_public_key),
                    "-signature", str(frozen_signature), str(frozen_receipt),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise ContractError("OpenSSL is required for signed receipt verification") from exc
        if verified.returncode != 0 or "Verified OK" not in verified.stdout:
            raise ContractError("signed receipt verification failed")
        try:
            normalized = subprocess.run(
                [
                    "openssl", "pkey", "-pubin", "-in", str(frozen_public_key),
                    "-outform", "DER", "-out", str(frozen_public_der),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise ContractError("OpenSSL is required for public-key normalization") from exc
        if normalized.returncode != 0:
            raise ContractError("signed receipt public key cannot be normalized")
        digests["public_key_spki_sha256"] = file_sha256(frozen_public_der)
    try:
        value = json.loads(receipt_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"unreadable JSON object: {receipt_path}") from exc
    if not isinstance(value, dict):
        raise ContractError(f"JSON root must be an object: {receipt_path}")
    return value, digests


def verify_signed_json_receipt(
    *,
    receipt_path: Path,
    signature_path: Path,
    public_key_path: Path,
    trusted_public_key_sha256: set[str],
) -> dict[str, Any]:
    value, _ = verify_signed_json_receipt_with_digests(
        receipt_path=receipt_path,
        signature_path=signature_path,
        public_key_path=public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    return value
