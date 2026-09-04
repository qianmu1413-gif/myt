#!/usr/bin/env python3
"""Shared fail-closed helpers for CTF control-plane manifests."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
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


def verify_signed_json_receipt(
    *,
    receipt_path: Path,
    signature_path: Path,
    public_key_path: Path,
    trusted_public_key_sha256: set[str],
) -> dict[str, Any]:
    for path in (receipt_path, signature_path, public_key_path):
        if not path.is_file() or path.is_symlink():
            raise ContractError(f"signed receipt input is missing or unsafe: {path}")
    key_digest = file_sha256(public_key_path)
    if key_digest not in trusted_public_key_sha256:
        raise ContractError("receipt signer is not in the frozen trust policy")
    try:
        verified = subprocess.run(
            [
                "openssl", "dgst", "-sha256", "-verify", str(public_key_path),
                "-signature", str(signature_path), str(receipt_path),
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
    return load_object(receipt_path)
