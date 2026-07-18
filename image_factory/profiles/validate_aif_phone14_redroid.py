#!/usr/bin/env python3
"""Validate the exact ReDroid lifecycle-only overlay and its dependencies."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any


PROFILE_SCHEMA = "aif.runtime-validation-profile/v1"
CONTRACT_ID = "aif_phone14_redroid_android14_r45_provider_validation_v1"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe_file(repository: Path, base: Path, value: Any) -> Path:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError("validation profile dependency must be repository-relative")
    repository = repository.resolve()
    candidate = Path(os.path.abspath(base / value))
    try:
        relative = candidate.relative_to(repository)
    except ValueError as exc:
        raise ValueError("validation profile dependency escapes the repository") from exc
    current = repository
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError("validation profile dependency cannot traverse a symlink")
    if not candidate.is_file():
        raise ValueError("validation profile dependency is missing")
    return candidate


def validate_profile_path(profile_path: Path, contract_path: Path) -> dict[str, Any]:
    profile_path = profile_path.resolve()
    contract_path = contract_path.resolve()
    repository = profile_path.parents[2]
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    issues: list[str] = []
    dependencies: dict[str, str] = {}

    def require(name: str, observed: Any, expected: Any) -> None:
        if observed != expected:
            issues.append(f"{name} mismatch")

    require("contract_id", contract.get("contract_id"), CONTRACT_ID)
    require("profile.schema_version", profile.get("schema_version"), PROFILE_SCHEMA)
    require("profile.profile_id", profile.get("profile_id"), contract.get("target", {}).get("profile_id"))
    require("profile.role", profile.get("role"), contract.get("role"))
    require("profile.source.revision", profile.get("source", {}).get("revision"), contract.get("source", {}).get("revision"))
    require("profile.source.manifest_commit", profile.get("source", {}).get("manifest_commit"), contract.get("source", {}).get("manifest_commit"))
    require("profile.product.product", profile.get("product", {}).get("product"), contract.get("target", {}).get("product"))
    require("profile.product.device", profile.get("product", {}).get("device"), contract.get("target", {}).get("product"))
    require("profile.product.build_variant", profile.get("product", {}).get("build_variant"), contract.get("target", {}).get("variant"))
    require("profile.product.expected_build_tags", profile.get("product", {}).get("expected_build_tags"), contract.get("target", {}).get("expected_build_tags"))
    require("profile.product.architecture", profile.get("product", {}).get("architecture"), contract.get("target", {}).get("guest_architecture"))
    require("profile.product.api_level", profile.get("product", {}).get("api_level"), contract.get("target", {}).get("api_level"))
    require("profile.runtime.kind", profile.get("runtime", {}).get("kind"), contract.get("runtime", {}).get("kind"))
    require("profile.runtime.architecture", profile.get("runtime", {}).get("architecture"), contract.get("runtime", {}).get("architecture"))
    require("profile.runtime.kvm_required", profile.get("runtime", {}).get("kvm_required"), contract.get("runtime", {}).get("kvm_required"))
    require("profile.runtime.independent_boot_chain", profile.get("runtime", {}).get("independent_boot_chain"), False)
    require("profile.gates.eligible", profile.get("gates", {}).get("eligible"), contract.get("gates", {}).get("eligible"))
    require("profile.gates.ineligible", profile.get("gates", {}).get("ineligible"), contract.get("gates", {}).get("ineligible"))
    require("profile.assertion.promotion_eligible", profile.get("assertion", {}).get("promotion_eligible"), False)

    configured_profile = contract.get("target", {}).get("validation_profile", {})
    require("contract.validation_profile.path", configured_profile.get("path"), profile_path.relative_to(repository).as_posix())
    require("contract.validation_profile.sha256", configured_profile.get("sha256"), _sha256(profile_path))
    canonical = profile.get("canonical_profile", {})
    require("canonical_profile.artifact_inheritance_allowed", canonical.get("artifact_inheritance_allowed"), False)
    require("canonical_profile.sha256", canonical.get("sha256"), configured_profile.get("canonical_profile_sha256"))

    dependency_specs: list[tuple[str, dict[str, Any]]] = []
    if isinstance(canonical, dict):
        dependency_specs.append(("canonical_profile", canonical))
    identity_recipe = profile.get("identity_recipe")
    if isinstance(identity_recipe, dict):
        dependency_specs.append(("identity_recipe", identity_recipe))
    for name, value in sorted(profile.get("capability_contracts", {}).items()):
        if isinstance(value, dict):
            dependency_specs.append((f"capability.{name}", value))
    references = profile.get("reference_summaries", [])
    if not isinstance(references, list) or len(references) != 2:
        issues.append("reference_summaries must contain exactly two summaries")
    else:
        require("reference_summary.roles", {item.get("role") for item in references if isinstance(item, dict)}, {"android14_primary", "cross_vendor_control"})
        for item in references:
            if not isinstance(item, dict) or item.get("captures_included") is not False:
                issues.append("reference summary must be summary-only")
                continue
            dependency_specs.append((f"reference.{item.get('role')}", item))

    for name, spec in dependency_specs:
        try:
            path = _safe_file(repository, profile_path.parent, spec.get("path"))
            observed = _sha256(path)
            dependencies[name] = observed
            if spec.get("sha256") != observed:
                issues.append(f"{name} SHA-256 mismatch")
        except (OSError, ValueError) as exc:
            issues.append(f"{name}: {exc}")

    return {
        "schema_version": "aif.runtime-validation-profile-report/v1",
        "profile_id": profile.get("profile_id"),
        "profile_sha256": _sha256(profile_path),
        "contract_sha256": _sha256(contract_path),
        "dependency_sha256": dependencies,
        "reference_scope": "summary_only_no_captures",
        "overall": {
            "result": "Passed" if not issues else "Failed",
            "status": "Confirmed",
        },
        "issues": issues,
        "assertion_boundary": "This overlay cannot inherit canonical Cuttlefish, G7, OEM, RF or hardware-backed conclusions.",
    }
