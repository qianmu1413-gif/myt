#!/usr/bin/env python3
"""Validate the frozen AIF Phone 14 profile without claiming runtime success."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping


PROFILE_SCHEMA = "aif.device-profile/v2"
EXPECTED_GATES = {
    "G7",
    "G8",
    "G9",
    "G10",
    "G11",
    "G12",
    "G13",
    "G14",
    "G15",
    "M5",
    "M6",
    "X1",
    "X2",
}
EXPECTED_CONTRACTS = {
    "integrity": ("integrity", "G7"),
    "hal": ("hal", "G8"),
    "sensor": ("sensor", "G9"),
    "camera": ("camera", "G10"),
    "identity": ("identity", "G11"),
    "app_identity": ("app_identity", "G11"),
    "telephony": ("telephony", "G11"),
    "graphics": ("graphics", "G12"),
    "audio": ("audio", "G13"),
    "gnss_network_power": ("gnss_network_power", "G14"),
    "storage": ("storage", "M5/M6"),
    "security": ("security", "G15"),
}
REQUIRED_IMAGES = {
    "boot.img",
    "init_boot.img",
    "vendor_boot.img",
    "vbmeta.img",
    "vbmeta_system.img",
    "vbmeta_vendor_dlkm.img",
    "super.img",
    "system.img",
    "system_ext.img",
    "product.img",
    "vendor.img",
    "odm.img",
    "vendor_dlkm.img",
    "userdata.img",
}
REQUIRED_IMMUTABLE = {
    "boot",
    "init_boot",
    "vendor_boot",
    "system",
    "system_ext",
    "product",
    "vendor",
    "odm",
}
OEM_TOKENS = {
    "xiaomi",
    "redmi",
    "samsung",
    "galaxy",
    "qualcomm",
    "mediatek",
    "pixel",
    "google",
}


class ProfileValidationError(ValueError):
    pass


def _schema_issues(value: Any, schema: Mapping[str, Any], path: str) -> list[str]:
    """Validate the bounded profile schema without a third-party dependency."""
    issues: list[str] = []
    if "const" in schema and value != schema["const"]:
        issues.append(f"{path} must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        issues.append(f"{path} is outside the schema enum")
    expected_type = schema.get("type")
    type_ok = True
    if expected_type == "object":
        type_ok = isinstance(value, dict)
    elif expected_type == "array":
        type_ok = isinstance(value, list)
    elif expected_type == "string":
        type_ok = isinstance(value, str)
    elif expected_type == "integer":
        type_ok = isinstance(value, int) and not isinstance(value, bool)
    elif expected_type == "boolean":
        type_ok = isinstance(value, bool)
    if expected_type is not None and not type_ok:
        issues.append(f"{path} must have schema type {expected_type}")
        return issues

    if isinstance(value, dict):
        required = set(schema.get("required", []))
        missing = sorted(required - set(value))
        issues.extend(f"{path}.{key} is required by schema" for key in missing)
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in properties:
                issues.extend(_schema_issues(item, properties[key], f"{path}.{key}"))
            elif additional is False:
                issues.append(f"{path}.{key} is not allowed by schema")
            elif isinstance(additional, dict):
                issues.extend(_schema_issues(item, additional, f"{path}.{key}"))
        if len(value) < schema.get("minProperties", 0):
            issues.append(f"{path} has fewer properties than the schema minimum")

    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            issues.append(f"{path} has fewer items than the schema minimum")
        if schema.get("uniqueItems"):
            canonical = [json.dumps(item, ensure_ascii=False, sort_keys=True) for item in value]
            if len(canonical) != len(set(canonical)):
                issues.append(f"{path} must contain unique items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                issues.extend(_schema_issues(item, item_schema, f"{path}[{index}]"))

    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            issues.append(f"{path} is shorter than the schema minimum")
        pattern = schema.get("pattern")
        if pattern and re.fullmatch(pattern, value) is None:
            issues.append(f"{path} does not match the schema pattern")

    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            issues.append(f"{path} is below the schema minimum")
        if "maximum" in schema and value > schema["maximum"]:
            issues.append(f"{path} is above the schema maximum")
    return issues


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ProfileValidationError(f"missing JSON file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ProfileValidationError(f"invalid JSON file {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProfileValidationError(f"JSON root must be an object: {path}")
    return value


def _mapping(value: Any, field: str, issues: list[str]) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        issues.append(f"{field} must be an object")
        return {}
    return value


def _relative_file(profile_dir: Path, value: Any, field: str, issues: list[str]) -> Path | None:
    if not isinstance(value, str) or not value:
        issues.append(f"{field} must be a non-empty relative path")
        return None
    path = Path(value)
    if path.is_absolute():
        issues.append(f"{field} must remain repository-relative")
        return None
    repository = profile_dir.parents[1].resolve()
    resolved = Path(os.path.abspath(profile_dir / path))
    try:
        relative = resolved.relative_to(repository)
    except ValueError:
        issues.append(f"{field} escapes the repository: {value}")
        return None
    current = repository
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            issues.append(f"{field} cannot traverse a symlink: {value}")
            return None
    if not resolved.is_file():
        issues.append(f"{field} does not resolve to a file: {value}")
        return None
    return resolved


def _relative_directory(
    profile_dir: Path, value: Any, field: str, issues: list[str]
) -> Path | None:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        issues.append(f"{field} must be a non-empty relative path")
        return None
    repository = profile_dir.parents[1].resolve()
    resolved = Path(os.path.abspath(profile_dir / value))
    try:
        relative = resolved.relative_to(repository)
    except ValueError:
        issues.append(f"{field} escapes the repository: {value}")
        return None
    current = repository
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            issues.append(f"{field} cannot traverse a symlink: {value}")
            return None
    if not resolved.is_dir():
        issues.append(f"{field} does not resolve to a directory: {value}")
        return None
    return resolved


def validate_profile(profile: Mapping[str, Any], profile_dir: Path) -> list[str]:
    schema = _read_json(profile_dir / "aif_phone14.schema.json")
    issues: list[str] = _schema_issues(profile, schema, "profile")
    if profile.get("schema_version") != PROFILE_SCHEMA:
        issues.append(f"schema_version must be {PROFILE_SCHEMA}")
    if profile.get("profile_id") != "aif_phone14":
        issues.append("profile_id must be aif_phone14")

    product = _mapping(profile.get("product"), "product", issues)
    expected_product = {
        "brand": "AIF",
        "manufacturer": "AIF Project",
        "model": "AIF Phone 14",
        "product": "aif_phone14",
        "device": "aif_phone14",
        "android_release": "14",
        "api_level": 34,
        "architecture": "arm64",
        "build_variant": "user",
        "build_tags": "release-keys",
        "gms": False,
    }
    for field, expected in expected_product.items():
        if product.get(field) != expected:
            issues.append(f"product.{field} must equal {expected!r}")
    product_identity = " ".join(
        str(product.get(field, ""))
        for field in ("brand", "manufacturer", "model", "product", "device")
    ).lower()
    leaked_oems = sorted(token for token in OEM_TOKENS if token in product_identity)
    if leaked_oems:
        issues.append(f"product identity contains forbidden OEM claims: {', '.join(leaked_oems)}")

    source = _mapping(profile.get("source"), "source", issues)
    if source.get("manifest_url") != "https://android.googlesource.com/platform/manifest":
        issues.append("source.manifest_url must use the official AOSP manifest")
    if source.get("revision") != "android-platform-14.0.0_r28":
        issues.append("source.revision must remain pinned to android-platform-14.0.0_r28")
    if source.get("base_product") != "aosp_cf_arm64_only_phone":
        issues.append("source.base_product must be aosp_cf_arm64_only_phone")
    manifest_commit = source.get("manifest_commit")
    if not isinstance(manifest_commit, str) or len(manifest_commit) != 40:
        issues.append("source.manifest_commit must be a 40-character commit id")

    runtime = _mapping(profile.get("runtime"), "runtime", issues)
    for field, expected in {
        "canonical": "cuttlefish_vm",
        "architecture": "arm64",
        "kvm_required": True,
        "independent_boot_chain": True,
    }.items():
        if runtime.get(field) != expected:
            issues.append(f"runtime.{field} must equal {expected!r}")

    display = _mapping(profile.get("display"), "display", issues)
    for field, expected in {
        "width": 1080,
        "height": 2400,
        "refresh_rate_hz": 60,
        "gpu_primary": "gfxstream_host_vulkan",
        "gpu_fallback": "swiftshader_explicit_degraded",
    }.items():
        if display.get(field) != expected:
            issues.append(f"display.{field} must equal {expected!r}")
    if not isinstance(display.get("dpi"), int) or not 320 <= display["dpi"] <= 420:
        issues.append("display.dpi must be an integer between 320 and 420")

    partitions = _mapping(profile.get("partition_model"), "partition_model", issues)
    required_images = set(partitions.get("required_images", []))
    missing_images = sorted(REQUIRED_IMAGES - required_images)
    if missing_images:
        issues.append(f"partition_model.required_images missing: {', '.join(missing_images)}")
    immutable = set(partitions.get("immutable", []))
    missing_immutable = sorted(REQUIRED_IMMUTABLE - immutable)
    if missing_immutable:
        issues.append(f"partition_model.immutable missing: {', '.join(missing_immutable)}")
    if set(partitions.get("mutable", [])) != {"userdata", "metadata"}:
        issues.append("partition_model.mutable must contain only userdata and metadata")
    if partitions.get("dynamic_partitions") is not True:
        issues.append("partition_model.dynamic_partitions must be true")
    if partitions.get("avb_required") is not True:
        issues.append("partition_model.avb_required must be true")

    identity_path = _relative_file(
        profile_dir, profile.get("identity_recipe"), "identity_recipe", issues
    )
    if identity_path is not None:
        identity_recipe = _read_json(identity_path)
        if identity_recipe.get("schema_version") != "aif.telephony-identity-recipe/v1":
            issues.append(
                "identity recipe schema must be aif.telephony-identity-recipe/v1"
            )

    contracts = _mapping(profile.get("capability_contracts"), "capability_contracts", issues)
    missing_contracts = sorted(set(EXPECTED_CONTRACTS) - set(contracts))
    extra_contracts = sorted(set(contracts) - set(EXPECTED_CONTRACTS))
    if missing_contracts:
        issues.append(f"capability_contracts missing: {', '.join(missing_contracts)}")
    if extra_contracts:
        issues.append(f"capability_contracts unexpected: {', '.join(extra_contracts)}")
    for name, (expected_domain, expected_gate) in EXPECTED_CONTRACTS.items():
        if name not in contracts:
            continue
        contract_path = _relative_file(
            profile_dir, contracts[name], f"capability_contracts.{name}", issues
        )
        if contract_path is None:
            continue
        contract = _read_json(contract_path)
        if contract.get("schema_version") != "aif.provider-contract/v1":
            issues.append(f"{name} provider has unsupported schema")
        if contract.get("domain") != expected_domain:
            issues.append(f"{name} provider domain must be {expected_domain}")
        validation = contract.get("validation")
        if not isinstance(validation, dict) or validation.get("gate") != expected_gate:
            issues.append(f"{name} provider validation gate must be {expected_gate}")
        backend = contract.get("backend")
        if not isinstance(backend, dict):
            issues.append(f"{name} provider backend must be an object")
        elif backend.get("selected") is not None and backend.get("selected") not in backend.get("allowed", []):
            issues.append(f"{name} selected backend is not allowed")

    gates = profile.get("validation_gates")
    if not isinstance(gates, list) or set(gates) != EXPECTED_GATES:
        issues.append("validation_gates must contain exactly G7-G15, M5, M6, X1 and X2")

    references = profile.get("reference_devices")
    if not isinstance(references, list):
        issues.append("reference_devices must be an array")
    else:
        roles = set()
        for index, reference in enumerate(references):
            if not isinstance(reference, dict):
                issues.append(f"reference_devices[{index}] must be an object")
                continue
            roles.add(reference.get("role"))
            dataset = _relative_directory(
                profile_dir,
                reference.get("dataset"),
                f"reference_devices[{index}].dataset",
                issues,
            )
            if dataset is not None and not (dataset / "device.json").is_file():
                issues.append(f"reference_devices[{index}] has no device.json summary")
        if roles != {"android14_primary", "cross_vendor_control"}:
            issues.append("reference_devices must define primary and cross-vendor roles")

    app_policy = _mapping(profile.get("application_policy"), "application_policy", issues)
    for field in ("business_apps_bundled", "xiaohongshu_bundled", "business_userdata_allowed"):
        if app_policy.get(field) is not False:
            issues.append(f"application_policy.{field} must be false")

    assertion = _mapping(profile.get("assertion"), "assertion", issues)
    if assertion.get("result") not in {"NotRun", "Passed", "Failed"}:
        issues.append("assertion.result is invalid")
    if assertion.get("status") not in {"Confirmed", "Probable", "Unknown"}:
        issues.append("assertion.status is invalid")
    if assertion.get("result") == "Passed":
        issues.append("profile metadata alone cannot claim the runtime candidate Passed")
    forbidden_claims = assertion.get("forbidden_claims")
    if not isinstance(forbidden_claims, list) or len(forbidden_claims) < 3:
        issues.append("assertion.forbidden_claims must document at least three boundaries")
    return issues


def validate_profile_path(path: Path) -> dict[str, Any]:
    profile = _read_json(path)
    issues = validate_profile(profile, path.parent)
    dependencies: dict[str, str] = {}
    dependency_specs: list[tuple[str, str]] = [
        ("capability.schema", "../capability/provider_contract.schema.json"),
        ("identity_recipe", profile.get("identity_recipe")),
    ]
    dependency_specs.extend(
        (f"capability.{name}", value)
        for name, value in sorted(profile.get("capability_contracts", {}).items())
        if isinstance(value, str)
    )
    dependency_specs.extend(
        (
            f"reference.{reference.get('role')}",
            str(Path(reference["dataset"]) / "device.json"),
        )
        for reference in profile.get("reference_devices", [])
        if isinstance(reference, dict)
        and isinstance(reference.get("dataset"), str)
    )
    dependency_issues: list[str] = []
    for name, value in dependency_specs:
        dependency = _relative_file(path.parent, value, name, dependency_issues)
        if dependency is not None:
            dependencies[name] = hashlib.sha256(dependency.read_bytes()).hexdigest()
    issues.extend(dependency_issues)
    return {
        "schema_version": "aif.profile-validation/v1",
        "profile": str(path.resolve()),
        "profile_id": profile.get("profile_id"),
        "profile_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "schema_sha256": hashlib.sha256(
            (path.parent / "aif_phone14.schema.json").read_bytes()
        ).hexdigest(),
        "dependency_sha256": dependencies,
        "reference_scope": "summary_only_no_captures",
        "overall": {
            "result": "Passed" if not issues else "Failed",
            "status": "Confirmed",
        },
        "issues": issues,
        "assertion_boundary": (
            "This validates the factory profile and referenced contracts only; "
            "it does not prove an Android image was built or booted."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "profile",
        type=Path,
        nargs="?",
        default=Path(__file__).with_name("aif_phone14.json"),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = validate_profile_path(args.profile)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite profile report: {args.output}") from exc
    print(rendered, end="")
    return 0 if report["overall"]["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
