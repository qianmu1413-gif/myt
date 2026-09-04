#!/usr/bin/env python3
"""Build and validate complete cross-layer device profile manifests."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .common import ContractError, canonical_sha256, verdict


PROFILE_SCHEMA = "aif.device-profile-manifest/v1"
REQUIRED_SECTIONS = (
    "build",
    "partitions",
    "display_gpu",
    "telephony",
    "sensors",
    "camera",
    "audio",
    "battery_thermal",
    "gnss",
    "security",
    "packages_webview",
)
BUILD_FIELDS = (
    "brand",
    "manufacturer",
    "model",
    "product",
    "device",
    "board",
    "fingerprint",
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
REQUIRED_CAPABILITIES = (
    "telephony",
    "display_gpu",
    "sensors",
    "camera",
    "audio",
    "battery_thermal",
    "gnss",
    "security",
    "packages_webview",
)
REQUIRED_OBSERVATIONS = {
    "build": BUILD_FIELDS,
    "partitions": ("build_fingerprint", "partition_versions", "signatures", "patch_level", "boot_arguments"),
    "display_gpu": ("resolution", "dpi", "refresh_rate", "hwc_product", "gpu_capabilities"),
    "telephony": ("sim_state", "subscription_ids", "default_data_sub_id", "cell_info", "modem_activity", "data_network"),
    "sensors": ("sensor_list",), "camera": ("camera_ids", "capabilities"),
    "audio": ("input_devices", "output_devices"),
    "battery_thermal": ("battery", "thermal_zones"), "gnss": ("provider", "fix_evidence"),
    "security": ("keymint", "strongbox", "keyguard", "biometric"),
    "packages_webview": ("install_source", "webview", "system_packages"),
}
DEFAULT_MATRIX = Path(__file__).resolve().parent / "config/profile_matrix.v1.json"


def _nonempty_strings(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item for item in value)


def _nonempty_records(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) and bool(item) for item in value)


def _structured(value: Any) -> bool:
    return isinstance(value, (dict, list)) and bool(value)


def _valid_section_observations(name: str, value: dict[str, Any]) -> bool:
    """Reject placeholders while leaving hardware-specific schemas extensible."""
    if name == "build":
        return all(isinstance(value.get(field), str) and value[field] for field in BUILD_FIELDS)
    if name == "partitions":
        return (
            isinstance(value.get("build_fingerprint"), str) and bool(value["build_fingerprint"])
            and isinstance(value.get("partition_versions"), dict) and bool(value["partition_versions"])
            and isinstance(value.get("signatures"), dict) and bool(value["signatures"])
            and isinstance(value.get("patch_level"), str) and bool(value["patch_level"])
            and _structured(value.get("boot_arguments"))
        )
    if name == "display_gpu":
        resolution = value.get("resolution")
        return (
            isinstance(resolution, dict)
            and all(isinstance(resolution.get(field), int) and not isinstance(resolution[field], bool) and resolution[field] > 0 for field in ("width", "height"))
            and isinstance(value.get("dpi"), (int, float)) and not isinstance(value["dpi"], bool) and value["dpi"] > 0
            and isinstance(value.get("refresh_rate"), (int, float)) and not isinstance(value["refresh_rate"], bool) and value["refresh_rate"] > 0
            and isinstance(value.get("hwc_product"), str) and bool(value["hwc_product"])
            and _nonempty_strings(value.get("gpu_capabilities"))
        )
    if name == "telephony":
        subscriptions = value.get("subscription_ids")
        return (
            value.get("sim_state") == "READY"
            and isinstance(subscriptions, list) and bool(subscriptions)
            and all(isinstance(item, int) and not isinstance(item, bool) and item >= 0 for item in subscriptions)
            and value.get("default_data_sub_id") in subscriptions
            and _structured(value.get("cell_info"))
            and isinstance(value.get("modem_activity"), dict) and bool(value["modem_activity"])
            and value.get("data_network") in {"CONNECTED", "VALIDATED"}
        )
    if name == "sensors":
        return _nonempty_records(value.get("sensor_list"))
    if name == "camera":
        return _nonempty_strings(value.get("camera_ids")) and isinstance(value.get("capabilities"), dict) and bool(value["capabilities"])
    if name == "audio":
        return _nonempty_strings(value.get("input_devices")) and _nonempty_strings(value.get("output_devices"))
    if name == "battery_thermal":
        return isinstance(value.get("battery"), dict) and bool(value["battery"]) and _nonempty_records(value.get("thermal_zones"))
    if name == "gnss":
        fix = value.get("fix_evidence")
        return isinstance(value.get("provider"), str) and bool(value["provider"]) and isinstance(fix, dict) and fix.get("result") == "Passed" and fix.get("status") == "Confirmed"
    if name == "security":
        return all(isinstance(value.get(field), dict) and bool(value[field]) for field in ("keymint", "strongbox", "keyguard", "biometric"))
    if name == "packages_webview":
        return (
            isinstance(value.get("install_source"), str) and bool(value["install_source"])
            and isinstance(value.get("webview"), dict) and bool(value["webview"])
            and _nonempty_strings(value.get("system_packages"))
        )
    return False


def profile_from_matrix(matrix: dict[str, Any], profile_id: str) -> dict[str, Any]:
    matches = [item for item in matrix.get("profiles", []) if item.get("profile_id") == profile_id]
    if len(matches) != 1:
        raise ContractError("profile must exist exactly once in the matrix")
    return matches[0]


def create_profile_stub(matrix: dict[str, Any], profile_id: str) -> dict[str, Any]:
    selected = profile_from_matrix(matrix, profile_id)
    return {
        "schema_version": PROFILE_SCHEMA,
        "allowed_environment": "authorized_isolated_ctf",
        "profile": {
            "profile_id": profile_id,
            "display_name": selected["display_name"],
            "layer": selected["layer"],
            "online_id": selected.get("online_id"),
            "online_version": selected.get("online_version"),
            "android_version": selected.get("android_version", 14),
        },
        "source": {
            "kind": selected.get("source", "magiccloud_online_library"),
            "zero_account_disposable_instance": selected["layer"] != "neutral_baseline",
            "capture_sha256": None,
            "capture_path": None,
        },
        "system_binary_lineage_sha256": None,
        "sections": {
            name: verdict("NotRun", "Unknown", evidence_sha256=None, evidence_path=None)
            for name in REQUIRED_SECTIONS
        },
        "capability_declarations": [],
        "cross_layer_consistency": verdict(
            "Blocked", "Confirmed", reason="complete runtime capture not supplied"
        ),
        "profile_eligible": False,
        "claims": {
            "oem_equivalence": False,
            "physical_hardware_backing": False,
            "profile_consistency_only": True,
        },
    }


def validate_complete_profile(
    document: dict[str, Any], matrix: dict[str, Any] | None = None,
    evidence_root: Path | None = None,
) -> dict[str, Any]:
    issues: list[str] = []
    if document.get("schema_version") != PROFILE_SCHEMA:
        raise ContractError("unsupported device profile manifest")
    if document.get("allowed_environment") != "authorized_isolated_ctf":
        issues.append("environment_not_isolated_ctf")
    profile = document.get("profile")
    if not isinstance(profile, dict) or not profile.get("profile_id"):
        issues.append("profile_identity_missing")
    else:
        frozen_matrix = matrix
        if frozen_matrix is None:
            frozen_matrix = json.loads(DEFAULT_MATRIX.read_text(encoding="utf-8"))
        try:
            frozen = profile_from_matrix(frozen_matrix, profile["profile_id"])
        except ContractError:
            issues.append("profile_not_in_frozen_matrix")
        else:
            expected = {
                "display_name": frozen["display_name"],
                "layer": frozen["layer"],
                "online_id": frozen.get("online_id"),
                "online_version": frozen.get("online_version"),
                "android_version": frozen.get("android_version", 14),
            }
            for field, value in expected.items():
                if profile.get(field) != value:
                    issues.append(f"profile_matrix_mismatch:{field}")
            if document.get("source", {}).get("kind") != frozen.get("source", "magiccloud_online_library"):
                issues.append("profile_source_kind_mismatch")
            if document.get("source", {}).get("zero_account_disposable_instance") is not (frozen["layer"] != "neutral_baseline"):
                issues.append("zero_account_capture_policy_mismatch")
    if not isinstance(document.get("system_binary_lineage_sha256"), str) or not SHA256_RE.fullmatch(document.get("system_binary_lineage_sha256", "")):
        issues.append("system_binary_lineage_missing")
    source = document.get("source")
    if (
        not isinstance(source, dict)
        or not isinstance(source.get("capture_sha256"), str)
        or not SHA256_RE.fullmatch(source.get("capture_sha256", ""))
    ):
        issues.append("source_capture_missing")
    elif evidence_root is None:
        issues.append("profile_evidence_root_missing")
    else:
        capture_path = source.get("capture_path")
        if not _evidence_matches(evidence_root, capture_path, source["capture_sha256"]):
            issues.append("source_capture_digest_mismatch")
        else:
            capture = _load_evidence(evidence_root, capture_path)
            if (
                capture.get("schema_version") != "aif.profile-source-capture/v1"
                or capture.get("profile_id") != profile.get("profile_id")
                or capture.get("zero_account_disposable_instance") != source.get("zero_account_disposable_instance")
                or not _valid_timestamp(capture.get("captured_at"))
            ):
                issues.append("source_capture_contract_mismatch")

    sections = document.get("sections")
    if not isinstance(sections, dict):
        sections = {}
        issues.append("sections_missing")
    for name in REQUIRED_SECTIONS:
        section = sections.get(name)
        if not isinstance(section, dict) or section.get("result") != "Passed" or section.get("status") != "Confirmed":
            issues.append(f"section_not_passed:{name}")
        elif not isinstance(section.get("evidence_sha256"), str) or not SHA256_RE.fullmatch(section["evidence_sha256"]):
            issues.append(f"section_evidence_missing:{name}")
        elif evidence_root is not None and not _evidence_matches(
            evidence_root, section.get("evidence_path"), section["evidence_sha256"]
        ):
            issues.append(f"section_evidence_digest_mismatch:{name}")
        elif evidence_root is not None:
            evidence = _load_evidence(evidence_root, section.get("evidence_path"))
            observations = evidence.get("observations", {})
            if (
                evidence.get("schema_version") != "aif.profile-section-evidence/v1"
                or evidence.get("section") != name
                or evidence.get("profile_id") != profile.get("profile_id")
                or evidence.get("result") != "Passed" or evidence.get("status") != "Confirmed"
                or not _valid_timestamp(evidence.get("captured_at"))
                or not isinstance(observations, dict)
                or any(field not in observations for field in REQUIRED_OBSERVATIONS[name])
                or not _valid_section_observations(name, observations)
            ):
                issues.append(f"section_evidence_contract_mismatch:{name}")
            elif name == "build" and any(
                observations.get(field) != section.get("identity", {}).get(field)
                for field in BUILD_FIELDS
            ):
                issues.append("build_evidence_manifest_mismatch")
            elif name == "partitions" and observations.get("build_fingerprint") != section.get("build_fingerprint"):
                issues.append("partition_evidence_manifest_mismatch")

    build = sections.get("build", {}) if isinstance(sections, dict) else {}
    identity = build.get("identity", {}) if isinstance(build, dict) else {}
    if not isinstance(identity, dict) or any(not identity.get(field) for field in BUILD_FIELDS):
        issues.append("build_identity_incomplete")
    partition_fingerprint = sections.get("partitions", {}).get("build_fingerprint") if isinstance(sections.get("partitions"), dict) else None
    if identity.get("fingerprint") and partition_fingerprint != identity.get("fingerprint"):
        issues.append("build_partition_fingerprint_mismatch")

    declarations = document.get("capability_declarations")
    if not isinstance(declarations, list):
        issues.append("capability_declarations_missing")
        declarations = []
    names = [item.get("name") for item in declarations if isinstance(item, dict)]
    if sorted(names) != sorted(REQUIRED_CAPABILITIES):
        issues.append("capability_declarations_not_exact")
    for index, declaration in enumerate(declarations):
        if not isinstance(declaration, dict) or not declaration.get("name"):
            issues.append(f"capability_declaration_malformed:{index}")
            continue
        if declaration.get("declared") is True and (
            not declaration.get("backend")
            or declaration.get("runtime_result") != "Passed"
            or declaration.get("runtime_status") != "Confirmed"
        ):
            issues.append(f"declared_capability_without_backend:{declaration.get('name')}")
        if declaration.get("declared") is False and declaration.get("feature_xml_present") is True:
            issues.append(f"disabled_capability_feature_leak:{declaration.get('name')}")
        section = sections.get(declaration.get("name"), {})
        if declaration.get("declared") is True and isinstance(section, dict):
            evidence = _load_evidence(evidence_root, section.get("evidence_path")) if evidence_root is not None else {}
            observed_backend = evidence.get("backend")
            if observed_backend != declaration.get("backend"):
                issues.append(f"capability_backend_evidence_mismatch:{declaration.get('name')}")

    if (
        not isinstance(document.get("cross_layer_consistency"), dict)
        or document["cross_layer_consistency"].get("result") != "Passed"
        or document["cross_layer_consistency"].get("status") != "Confirmed"
    ):
        issues.append("cross_layer_consistency_not_passed")
    if document.get("profile_eligible") is not True:
        issues.append("profile_not_marked_eligible")

    claims = document.get("claims", {})
    if (
        not isinstance(claims, dict)
        or claims.get("oem_equivalence") is not False
        or claims.get("physical_hardware_backing") is not False
    ):
        issues.append("unsupported_oem_or_hardware_claim")

    passed = not issues
    return {
        "schema_version": "aif.device-profile-validation/v1",
        "profile_id": profile.get("profile_id") if isinstance(profile, dict) else None,
        "profile_manifest_sha256": canonical_sha256(document),
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "issues": issues,
        "profile_eligible": passed,
    }


def _evidence_matches(root: Path, relative: Any, expected: str) -> bool:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        return False
    path = (root.resolve() / relative).resolve()
    if root.resolve() not in path.parents or not path.is_file() or path.is_symlink():
        return False
    import hashlib
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest == expected


def _load_evidence(root: Path, relative: str) -> dict[str, Any]:
    try:
        value = json.loads((root.resolve() / relative).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _valid_timestamp(value: Any) -> bool:
    import datetime as dt
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return False
    return parsed.tzinfo is not None
