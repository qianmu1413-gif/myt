"""Small shared validators for the r45 CNB formal lane."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from image_factory.ctf_control.artifact import BUILD_RECEIPT_NAMES
from image_factory.ctf_control.common import (
    ContractError,
    canonical_sha256,
    file_sha256,
    load_object,
    require_sha256,
)


SOURCE_REVISION = "android-14.0.0_r45"
MANIFEST_COMMIT = "cdd65f69a8434b04def0262e13b55af8da8527cd"


def validate_verified_prerequisites(preflight: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Validate the exact prerequisite proofs emitted by the signed preflight."""
    prerequisites = preflight.get("prerequisites")
    if not isinstance(prerequisites, dict) or set(prerequisites) != BUILD_RECEIPT_NAMES:
        raise ContractError("preflight omitted signed prerequisite evidence")
    checks = preflight.get("checks")
    if not isinstance(checks, dict):
        raise ContractError("preflight omitted signed prerequisite checks")
    prerequisite_fields = {
        "role", "capability", "payload_sha256", "signer_public_key_sha256",
        "host_fingerprint_sha256", "evidence_sha256",
    }
    records: dict[str, dict[str, str]] = {}
    for capability in sorted(BUILD_RECEIPT_NAMES):
        prerequisite = prerequisites.get(capability)
        check = checks.get(capability)
        signed_evidence = check.get("signed_evidence") if isinstance(check, dict) else None
        if (
            not isinstance(prerequisite, dict)
            or set(prerequisite) != prerequisite_fields
            or prerequisite.get("role") != "prerequisite_receipt"
            or prerequisite.get("capability") != capability
            or not isinstance(signed_evidence, dict)
            or check.get("result") != "Passed"
            or check.get("status") != "Confirmed"
        ):
            raise ContractError(f"preflight prerequisite is not verified: {capability}")
        record = {
            field: require_sha256(prerequisite.get(field), f"{capability} {field}")
            for field in (
                "payload_sha256", "signer_public_key_sha256",
                "host_fingerprint_sha256", "evidence_sha256",
            )
        }
        if signed_evidence != record:
            raise ContractError(f"preflight prerequisite proof mismatch: {capability}")
        records[capability] = record
    if preflight.get("receipt_set_sha256") != canonical_sha256(records):
        raise ContractError("preflight prerequisite receipt-set mismatch")
    return prerequisites


def load_bound_context(path: Path, *, contract_path: Path, build_id: str) -> dict[str, Any]:
    context = load_object(path)
    if (
        context.get("schema_version") != "aif.r45-cnb-build-context/v1"
        or context.get("source_revision") != SOURCE_REVISION
        or context.get("contract_sha256") != file_sha256(contract_path)
        or context.get("build_id") != build_id
        or context.get("result") != "Passed"
        or context.get("status") != "Confirmed"
    ):
        raise ContractError("r45 CNB build context is not bound to this invocation")
    for field in (
        "pipeline_sha256", "pipeline_commit", "repository_slug", "request_id",
        "shared_preflight_sha256", "build_context_sha256", "receipt_set_sha256",
        "authorization_sha256", "nonce_sha256",
    ):
        if not isinstance(context.get(field), str) or not context[field]:
            raise ContractError(f"r45 CNB build context is missing {field}")
    return context


def select_one(root: Path, patterns: Iterable[str], label: str) -> Path:
    matches: set[Path] = set()
    for pattern in patterns:
        matches.update(path for path in root.rglob(pattern) if path.is_file() and not path.is_symlink())
    if len(matches) != 1:
        raise ContractError(f"expected exactly one {label}, found {len(matches)}")
    return next(iter(matches))
