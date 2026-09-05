#!/usr/bin/env python3
"""Create and verify profile-bound CTF identities without exposing raw IDs in reports."""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

from image_factory.build.aif_phone14.identity_collision_index import reserve
from image_factory.profiles.generate_ctf_identity import generate_identity

from .common import (
    ContractError,
    canonical_sha256,
    file_sha256,
    load_object,
    redact_digest,
    verdict,
    write_new_json,
)


IDENTITY_MANIFEST_SCHEMA = "aif.ctf-identity-manifest/v1"
PROFILE_MATRIX_SCHEMA = "aif.ctf-profile-matrix/v1"


def _profile(matrix: dict[str, Any], profile_id: str) -> dict[str, Any]:
    if matrix.get("schema_version") != PROFILE_MATRIX_SCHEMA:
        raise ContractError("unsupported profile matrix")
    matches = [item for item in matrix.get("profiles", []) if item.get("profile_id") == profile_id]
    if len(matches) != 1:
        raise ContractError("profile must exist exactly once in the frozen matrix")
    profile = matches[0]
    tacs = profile.get("ctf_tacs")
    if (
        not isinstance(tacs, list)
        or len(tacs) != 2
        or len(set(tacs)) != 2
        or any(not isinstance(value, str) or len(value) != 8 or not value.isdigit() for value in tacs)
    ):
        raise ContractError("profile must declare two distinct eight-digit CTF TACs")
    policy = matrix.get("tac_policy", {})
    if (
        policy.get("gsma_or_oem_allocation_claimed") is not False
        or policy.get("external_use_allowed") is not False
        or policy.get("copy_live_identifiers_allowed") is not False
    ):
        raise ContractError("profile TAC policy crosses the authorized CTF boundary")
    return profile


def create_identity(
    *,
    matrix_path: Path,
    recipe_template_path: Path,
    profile_id: str,
    instance_id: str,
    generation: int,
    collision_index_path: Path,
    restricted_identity_path: Path,
    public_manifest_path: Path,
) -> dict[str, Any]:
    matrix = load_object(matrix_path)
    profile = _profile(matrix, profile_id)
    recipe = copy.deepcopy(load_object(recipe_template_path))
    recipe["profile_id"] = profile_id
    recipe["recipe_id"] = f"{profile_id}_ctf_telephony_identity_v1"
    recipe["namespace"] = "android-image-factory/authorized-isolated-ctf/profile-v1"
    recipe["tacs"] = list(profile["ctf_tacs"])
    recipe["tac_provenance"] = {
        "kind": "project_test_namespace",
        "namespace": matrix["tac_policy"]["namespace"],
        "gsma_or_oem_allocation_claimed": False,
        "external_use_allowed": False,
    }
    identity = generate_identity(recipe, instance_id, generation)
    restricted_document = {
        "schema_version": "aif.instance-deployment-input/v1",
        "classification": "restricted_instance_configuration",
        "profile": {
            "id": profile_id,
            "version": profile.get("online_version", "project-v1"),
            "ctf_tacs": profile["ctf_tacs"],
            "ctf_tac_namespace": matrix["tac_policy"]["namespace"],
        },
        "instance": {
            "id": instance_id,
            "generation": generation,
            "identity": identity,
        },
    }
    reservation = reserve(restricted_document, collision_index_path)
    write_new_json(restricted_identity_path, restricted_document, mode=0o600)
    collision_index = load_object(collision_index_path)
    collision_record = collision_index["records"][f"{profile_id}:{instance_id}:{generation}"]
    collision_lineage = collision_index["lineages"][
        hashlib.sha256(f"{profile_id}:{instance_id}".encode()).hexdigest()
    ]
    manifest = {
        "schema_version": IDENTITY_MANIFEST_SCHEMA,
        "allowed_environment": "authorized_isolated_ctf",
        "identity_class": "factory_generated_ctf",
        "profile": {
            "profile_id": profile_id,
            "display_name": profile["display_name"],
            "layer": profile["layer"],
            "ctf_tacs": profile["ctf_tacs"],
            "tac_namespace": matrix["tac_policy"]["namespace"],
            "gsma_or_oem_allocation_claimed": False,
        },
        "instance": {"instance_id": instance_id, "generation": generation},
        "derivation": {
            "algorithm": identity["algorithm"],
            "recipe_id": identity["recipe_id"],
            "recipe_sha256": identity["recipe_sha256"],
            "inputs": ["profile_id", "instance_id", "generation"],
        },
        "identity_sha256": identity["identity_sha256"],
        "identifier_digests": {
            "imei1_sha256": redact_digest(identity["imei1"], "imei"),
            "imei2_sha256": redact_digest(identity["imei2"], "imei"),
            "imsi_sha256": redact_digest(identity["imsi"], "imsi"),
            "iccid_sha256": redact_digest(identity["iccid"], "iccid"),
            "serial_sha256": redact_digest(identity["serial"], "serial"),
        },
        "restricted_identity_file_sha256": file_sha256(restricted_identity_path),
        "collision_index_sha256": file_sha256(collision_index_path),
        "collision_record_sha256": canonical_sha256(collision_record),
        "collision_lineage_sha256": canonical_sha256(collision_lineage),
        "collision_reservation": reservation,
        "lifecycle": {
            "stable_across_reboot": "required",
            "stable_across_backup_restore": "required",
            "rotation_trigger": "explicit_new_device_generation_increment_only",
            "cross_instance_unique": "required",
        },
        "runtime_consistency": verdict(
            "NotRun",
            "Unknown",
            required_chains=["framework", "at_command", "ctf_factory_api", "radio_aidl_state_machine"],
            property_or_settings_fallback_allowed=False,
        ),
        "external_use_allowed": False,
    }
    write_new_json(public_manifest_path, manifest)
    return manifest


def verify_three_chain(
    restricted_identity: dict[str, Any], evidence: dict[str, Any]
) -> dict[str, Any]:
    if evidence.get("schema_version") != "aif.ctf-identity-runtime-evidence/v1":
        raise ContractError("unsupported identity runtime evidence")
    observed_at = evidence.get("observed_at")
    try:
        parsed_observed_at = dt.datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ContractError("identity runtime evidence requires a timezone timestamp") from exc
    if parsed_observed_at.tzinfo is None:
        raise ContractError("identity runtime evidence requires a timezone timestamp")
    identity = restricted_identity.get("instance", {}).get("identity", {})
    expected = {
        "imeis": identity.get("imeis"),
        "imsi": identity.get("imsi"),
        "iccid": identity.get("iccid"),
    }
    if not isinstance(expected["imeis"], list) or len(expected["imeis"]) != 2:
        raise ContractError("restricted identity is incomplete")
    chains = evidence.get("chains")
    if not isinstance(chains, dict):
        raise ContractError("runtime evidence chains are missing")
    details: dict[str, Any] = {}
    failed = False
    for name in ("framework", "at_command", "ctf_factory_api"):
        observed = chains.get(name) if isinstance(chains.get(name), dict) else None
        matches = observed == expected
        failed = failed or not matches
        details[name] = {
            "result": "Passed" if matches else "Failed",
            "status": "Confirmed",
            "observed_sha256": canonical_sha256(observed) if isinstance(observed, dict) else None,
            "raw_identifiers_emitted": False,
        }
    egress_guard = (
        evidence.get("identity_egress_filter_active") is True
        and evidence.get("external_radio_registration") is False
    )
    radio = evidence.get("radio_state", {})
    radio_state_ok = (
        isinstance(radio, dict)
        and radio.get("radio_aidl_path_observed") is True
        and radio.get("sim_state") == "READY"
        and isinstance(radio.get("active_subscription_ids"), list)
        and len(radio["active_subscription_ids"]) >= 1
        and radio.get("default_data_sub_id") in radio["active_subscription_ids"]
        and radio.get("cell_info_result") == "Passed"
        and radio.get("modem_activity_result") == "Passed"
        and radio.get("data_network_state") == "CONNECTED"
    )
    failed = failed or not egress_guard or not radio_state_ok
    return {
        "schema_version": "aif.ctf-identity-runtime-verification/v1",
        "result": "Failed" if failed else "Passed",
        "status": "Confirmed",
        "identity_sha256": identity.get("identity_sha256"),
        "observed_at": observed_at,
        "chains": details,
        "property_or_settings_fallback_used": evidence.get("property_or_settings_fallback_used"),
        "fallback_gate": verdict(
            "Passed" if evidence.get("property_or_settings_fallback_used") is False else "Failed",
            "Confirmed",
        ),
        "egress_guard": verdict("Passed" if egress_guard else "Failed", "Confirmed"),
        "radio_state_machine": verdict(
            "Passed" if radio_state_ok else "Failed", "Confirmed",
            evidence_sha256=canonical_sha256(radio) if isinstance(radio, dict) else None,
        ),
    }


def update_public_runtime_result(
    public_manifest: dict[str, Any], verification: dict[str, Any]
) -> dict[str, Any]:
    updated = json.loads(json.dumps(public_manifest))
    fallback = verification.get("fallback_gate", {}).get("result")
    egress = verification.get("egress_guard", {}).get("result")
    radio = verification.get("radio_state_machine", {}).get("result")
    result = verification.get("result")
    updated["runtime_consistency"] = verdict(
        "Passed" if result == "Passed" and fallback == "Passed" and egress == "Passed" and radio == "Passed" else "Failed",
        "Confirmed",
        evidence_sha256=canonical_sha256(verification),
        observed_at=verification.get("observed_at"),
        required_chains=["framework", "at_command", "ctf_factory_api", "radio_aidl_state_machine"],
        property_or_settings_fallback_allowed=False,
    )
    return updated
