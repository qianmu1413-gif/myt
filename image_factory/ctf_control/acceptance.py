#!/usr/bin/env python3
"""Evaluate only signed, hash-bound CTF evidence bundles for promotion."""

from __future__ import annotations

import re
import datetime as dt
import hashlib
from pathlib import Path
from typing import Any

from .common import ContractError, canonical_sha256, file_sha256, load_object_bytes, read_regular_file_once, verdict, verify_signed_json_receipt_with_digests
from .keybox import keybox_promotion_contract_ready
from .profiles import validate_complete_profile

ACCEPTANCE_SCHEMA = "aif.acceptance-report/v1"
INPUT_SCHEMA = "aif.ctf-acceptance-input/v2"
INDEX_SCHEMA = "aif.ctf-evidence-index/v1"
XHS_VERSIONS = {"9.33.4": 9334801, "9.43.1": 9431801}
EVIDENCE_KEYS = {
    "artifact_independent", "artifact_magiccloud", "identity", "keybox", "profile",
    "keybox_verifier_receipt", "keybox_verifier_signature", "keybox_verifier_public_key",
    "identity_runtime_verification", "runtime", "lifecycle", "xhs", "slot_gate",
    "magiccloud_adapter_candidate", "magiccloud_adapter_bundle", "deployment_request",
    "magiccloud_pre_inventory", "magiccloud_pre_inventory_signature",
    "magiccloud_post_inventory", "magiccloud_post_inventory_signature",
    "magiccloud_inventory_public_key", "deployment_receipt",
    "deployment_receipt_signature", "deployment_receipt_public_key",
}
BINARY_EVIDENCE_KEYS = {
    "magiccloud_adapter_bundle", "keybox_verifier_receipt",
    "keybox_verifier_signature", "keybox_verifier_public_key",
    "magiccloud_pre_inventory", "magiccloud_pre_inventory_signature",
    "magiccloud_post_inventory", "magiccloud_post_inventory_signature",
    "magiccloud_inventory_public_key", "deployment_receipt",
    "deployment_receipt_signature", "deployment_receipt_public_key",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _passed(value: Any) -> bool:
    return isinstance(value, dict) and value.get("result") == "Passed" and value.get("status") == "Confirmed"


def _evidence_passed(value: Any) -> bool:
    if not (_passed(value) and isinstance(value.get("evidence_sha256"), str) and SHA256_RE.fullmatch(value["evidence_sha256"]) is not None):
        return False
    try:
        observed = dt.datetime.fromisoformat(value.get("observed_at", "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return observed.tzinfo is not None


def _observed_at(value: dict[str, Any]) -> dt.datetime:
    return dt.datetime.fromisoformat(value["observed_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def _xhs_file_evidence(value: Any, root: Path, allowed_sources: set[str]) -> bool:
    if (
        not _evidence_passed(value) or value.get("source_type") not in allowed_sources
        or value.get("source_type") == "pcap" or not isinstance(value.get("producer"), str)
        or not value["producer"]
    ):
        return False
    try:
        path = _resolve(root, value.get("path"))
    except ContractError:
        return False
    return file_sha256(path) == value["evidence_sha256"]


def _resolve(root: Path, relative: Any) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ContractError("evidence path must be relative")
    relative_path = Path(relative)
    if ".." in relative_path.parts:
        raise ContractError("evidence path cannot traverse outside the bundle")
    root_path = root.expanduser()
    if root_path.is_symlink() or not root_path.is_dir():
        raise ContractError("evidence root is missing or a symlink")
    current = root_path
    for part in relative_path.parts:
        current /= part
        if current.is_symlink():
            raise ContractError("evidence path cannot contain symlinks")
    path = current.resolve()
    if root_path.resolve() not in path.parents or not path.is_file():
        raise ContractError("evidence file is missing, outside the bundle, or a symlink")
    return path


def _load_signed_evidence(bundle: dict[str, Any], root: Path, trusted_keys: set[str], now: dt.datetime) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    wrapper = bundle.get("signed_evidence_index")
    if not isinstance(wrapper, dict):
        raise ContractError("signed evidence index reference is missing")
    index_path = _resolve(root, wrapper.get("path"))
    signature_path = _resolve(root, wrapper.get("signature_path"))
    public_key_path = _resolve(root, wrapper.get("public_key_path"))
    index, index_digests = verify_signed_json_receipt_with_digests(
        receipt_path=index_path, signature_path=signature_path, public_key_path=public_key_path,
        trusted_public_key_sha256=trusted_keys,
    )
    if wrapper.get("sha256") != index_digests["receipt_sha256"]:
        raise ContractError("evidence index digest mismatch")
    if index.get("schema_version") != INDEX_SCHEMA:
        raise ContractError("unsupported evidence index")
    try:
        issued = dt.datetime.fromisoformat(index.get("issued_at", "").replace("Z", "+00:00"))
        expires = dt.datetime.fromisoformat(index.get("expires_at", "").replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ContractError("evidence index validity window is invalid") from exc
    if issued.tzinfo is None or expires.tzinfo is None:
        raise ContractError("evidence index validity window requires timezone")
    issued = issued.astimezone(dt.timezone.utc)
    expires = expires.astimezone(dt.timezone.utc)
    if not issued <= now <= expires:
        raise ContractError("evidence index is outside its validity window")
    refs = index.get("files")
    if not isinstance(refs, dict) or set(refs) != EVIDENCE_KEYS:
        raise ContractError("evidence index must contain the exact frozen evidence set")
    loaded: dict[str, dict[str, Any]] = {}
    for name, ref in refs.items():
        if not isinstance(ref, dict):
            raise ContractError(f"evidence reference is malformed: {name}")
        path = _resolve(root, ref.get("path"))
        payload = read_regular_file_once(path)
        if ref.get("sha256") != hashlib.sha256(payload).hexdigest():
            raise ContractError(f"evidence digest mismatch: {name}")
        loaded[name] = (
            {"path": str(path), "sha256": ref["sha256"]}
            if name in BINARY_EVIDENCE_KEYS
            else load_object_bytes(payload, str(path))
        )
    return index, loaded


def _runtime_gate(runtime: dict[str, Any], target: str) -> dict[str, Any]:
    required = ("boot", "framework", "secure_adb", "selinux_enforcing", "verified_boot", "radio_state_machine")
    checks = runtime.get("targets", {}).get(target, {})
    ok = runtime.get("schema_version") == "aif.ctf-runtime-evidence/v1" and all(_evidence_passed(checks.get(name)) for name in required)
    return verdict("Passed" if ok else "Failed", "Confirmed", target=target, required=list(required))


def _lifecycle_gate(lifecycle: dict[str, Any]) -> dict[str, Any]:
    instances = lifecycle.get("instances")
    ok = (
        lifecycle.get("schema_version") == "aif.ctf-lifecycle-evidence/v1"
        and isinstance(instances, list) and len(instances) >= 2
        and all(
            isinstance(item, dict) and item.get("cold_boot_passes") == 3
            and item.get("identity_stable") is True and item.get("manual_repair_used") is False
            and _evidence_passed(item.get("evidence")) for item in instances
        )
        and _evidence_passed(lifecycle.get("new_device_generation_rotation"))
        and _evidence_passed(lifecycle.get("backup_restore_identity_stability"))
        and lifecycle.get("soak_hours", 0) >= 24 and lifecycle.get("cross_instance_unique") is True
        and lifecycle.get("static_placeholder_used") is False and _evidence_passed(lifecycle.get("soak_evidence"))
    )
    return verdict("Passed" if ok else "Failed", "Confirmed")


def _adapter_binding_ok(
    adapter: dict[str, Any], adapter_bundle: dict[str, Any],
    magic_artifact: dict[str, Any], binding: dict[str, Any],
    artifact_manifest_sha256: str,
) -> bool:
    """Bind the deployable bundle without conflating it with its source set."""
    return (
        adapter.get("schema_version") == "aif.magiccloud-adapter-candidate/v1"
        and adapter.get("result") == "Passed" and adapter.get("status") == "Confirmed"
        and adapter.get("self_contained") is True
        and adapter.get("manual_adb_repair_required") is False
        and adapter.get("cuttlefish_avb_verdict_inherited") is False
        and adapter.get("source_artifact_manifest_sha256") == artifact_manifest_sha256
        and adapter.get("source_lineage_sha256") == binding["source_lineage_sha256"]
        and adapter.get("signed_partition_set_sha256") == binding["signed_partition_set_sha256"]
        and magic_artifact.get("artifact_set_sha256") == binding["source_artifact_set_sha256"]
        and adapter.get("bundle_sha256") == adapter_bundle.get("sha256")
        and adapter.get("bundle_sha256") == binding["magiccloud_bundle_sha256"]
    )


def _xhs_gate(
    xhs: dict[str, Any], binding: dict[str, Any], *, now: dt.datetime,
    index_issued_at: dt.datetime, evidence_root: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    records = xhs.get("versions")
    policy = xhs.get("evidence_policy", {})
    by_version = {item.get("version_name"): item for item in records if isinstance(item, dict)} if isinstance(records, list) else {}
    initial = (
        xhs.get("schema_version") == "aif.xhs-business-evidence/v1"
        and policy.get("pcap_is_metadata_only") is True
        and policy.get("repeat_submission_for_recheck_allowed") is False
        and policy.get("diagnostic_image_business_proof_allowed") is False
    )
    business = comment = publish = initial
    details: dict[str, Any] = {}
    allowlist = {"status", "public_status", "invalid", "show_type", "show_type_text", "waiting_placeholder", "score", "toast", "code", "msg", "reason", "risk"}
    common_binding = {key: binding[key] for key in (
        "profile_id", "instance_id_sha256", "generation", "identity_sha256",
        "keybox_binding_sha256", "source_lineage_sha256", "signed_partition_set_sha256",
        "source_artifact_set_sha256", "magiccloud_bundle_sha256",
        "magiccloud_host_fingerprint_sha256", "magiccloud_slot",
    )}
    version_bindings = binding.get("xhs_versions")
    if not isinstance(version_bindings, dict) or set(version_bindings) != set(XHS_VERSIONS):
        initial = False
        version_bindings = {}
    uniqueness_fields = ("account_sha256", "userdata_lineage_sha256", "xhs_session_sha256")
    for field in uniqueness_fields:
        values = [version_bindings.get(name, {}).get(field) for name in XHS_VERSIONS]
        if any(not isinstance(value, str) or SHA256_RE.fullmatch(value) is None for value in values) or len(set(values)) != len(values):
            initial = False
    for name, code in XHS_VERSIONS.items():
        item = by_version.get(name, {})
        version_binding = version_bindings.get(name, {})
        required_binding = {**common_binding, **version_binding}
        fields = item.get("response_field_allowlist")
        rechecks = item.get("recheck_evidence", {})
        timeline_ok = all(_evidence_passed(rechecks.get(point)) for point in ("immediate", "2h", "24h"))
        if timeline_ok:
            immediate = _observed_at(rechecks["immediate"])
            two_hour = _observed_at(rechecks["2h"])
            twenty_four_hour = _observed_at(rechecks["24h"])
            publish_time = _observed_at(item["publish_proven"]) if _evidence_passed(item.get("publish_proven")) else None
            observations = [
                item.get("preflight_evidence"), item.get("login_evidence"), item.get("business_normal"),
                item.get("comment_proven"), item.get("other_account_visible"), item.get("publish_proven"),
                rechecks.get("immediate"), rechecks.get("2h"), rechecks.get("24h"),
            ]
            observation_times = [_observed_at(value) for value in observations if _evidence_passed(value)]
            timeline_ok = (
                publish_time is not None
                and publish_time <= immediate <= publish_time + dt.timedelta(minutes=30)
                and publish_time + dt.timedelta(hours=2) <= two_hour <= publish_time + dt.timedelta(hours=3)
                and publish_time + dt.timedelta(hours=24) <= twenty_four_hour <= publish_time + dt.timedelta(hours=30)
                and all(value <= now + dt.timedelta(minutes=5) for value in observation_times)
                and bool(observation_times) and index_issued_at >= max(observation_times)
            )
        fixed = (
            item.get("version_code") == code and item.get("fresh_userdata") is True
            and item.get("independent_ctf_account") is True and item.get("single_comment_submission") is True
            and item.get("single_publish_submission") is True and item.get("readonly_rechecks") == ["immediate", "2h", "24h"]
            and item.get("binding") == required_binding
            and all(
                isinstance(version_binding.get(field), str) and SHA256_RE.fullmatch(version_binding[field]) is not None
                for field in ("account_sha256", "userdata_lineage_sha256", "xhs_session_sha256", "install_apk_sha256", "comment_action_id_sha256", "publish_action_id_sha256")
            )
            and isinstance(fields, list) and bool(fields) and set(fields) <= allowlist
            and _xhs_file_evidence(item.get("zero_account_signal_evidence"), evidence_root, {"device_capture", "ctf_server_log"})
            and _xhs_file_evidence(item.get("preflight_evidence"), evidence_root, {"device_capture", "device_ui", "redacted_response", "ctf_server_log"})
            and _xhs_file_evidence(item.get("login_evidence"), evidence_root, {"device_ui", "redacted_response", "ctf_server_log"})
            and timeline_ok
        )
        business_ok = fixed and _xhs_file_evidence(item.get("business_normal"), evidence_root, {"device_ui", "redacted_response", "ctf_server_log"})
        comment_ok = fixed and _xhs_file_evidence(item.get("comment_proven"), evidence_root, {"device_ui", "redacted_response", "ctf_server_log"}) and _xhs_file_evidence(item.get("other_account_visible"), evidence_root, {"other_account_ui", "ctf_server_log"})
        publish_ok = fixed and _xhs_file_evidence(item.get("publish_proven"), evidence_root, {"detail_page", "effective_link", "ctf_server_log"}) and isinstance(item.get("detail_or_link_sha256"), str) and SHA256_RE.fullmatch(item["detail_or_link_sha256"]) is not None
        publish_ok = publish_ok and all(_xhs_file_evidence(rechecks.get(point), evidence_root, {"device_ui", "detail_page", "effective_link", "ctf_server_log"}) for point in ("immediate", "2h", "24h"))
        business = business and business_ok
        comment = comment and comment_ok
        publish = publish and publish_ok
        details[name] = {"business": business_ok, "comment": comment_ok, "publish": publish_ok}
    return (
        verdict("Passed" if business else "Failed", "Confirmed", versions=details),
        verdict("Passed" if comment else "Failed", "Confirmed", versions=details),
        verdict("Passed" if publish else "Failed", "Confirmed", versions=details),
    )


def _report(bundle: dict[str, Any], gates: dict[str, Any]) -> dict[str, Any]:
    promotable = all(_passed(item) for item in gates.values())
    return {
        "schema_version": ACCEPTANCE_SCHEMA, "allowed_environment": "authorized_isolated_ctf",
        "final_target": "magiccloud_v3", "gates": gates,
        "promotion": verdict("Passed" if promotable else "Blocked", "Confirmed", frozen_as_highest_priority_image=promotable),
        "input_sha256": canonical_sha256(bundle),
        "claim_boundary": {"production_xhs_generalization": False, "physical_oem_equivalence": False, "gsma_google_or_carrier_certification": False},
    }


def _blocked_report(bundle: dict[str, Any], reason: str) -> dict[str, Any]:
    names = ("runtime-ready", "identity-consistent", "keybox-verified", "profile-consistent", "self-healing-ready", "business-normal", "comment-proven", "publish-proven")
    return _report(bundle, {name: verdict("NotRun", "Unknown", reason=reason) for name in names})


def evaluate_acceptance(
    bundle: dict[str, Any], *, evidence_root: Path | None = None,
    trusted_public_key_sha256: set[str] | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    old_fields = ("artifact", "identity", "keybox", "profile", "runtime", "lifecycle", "xhs")
    if bundle.get("schema_version") == "aif.ctf-acceptance-input/v1" and all(not bundle.get(name) for name in old_fields):
        return _blocked_report(bundle, "signed evidence bundle not supplied")
    if bundle.get("schema_version") != INPUT_SCHEMA:
        raise ContractError("promotion requires signed acceptance input v2")
    if evidence_root is None or not trusted_public_key_sha256:
        raise ContractError("promotion requires an evidence root and frozen signer trust")
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    index, evidence = _load_signed_evidence(bundle, evidence_root.resolve(), trusted_public_key_sha256, checked_at)
    binding = index.get("binding")
    required_binding_fields = (
        "profile_id", "instance_id_sha256", "generation", "identity_sha256", "keybox_binding_sha256",
        "source_lineage_sha256", "signed_partition_set_sha256", "magiccloud_host_fingerprint_sha256",
        "magiccloud_slot", "source_artifact_set_sha256", "magiccloud_bundle_sha256",
        "xhs_versions",
    )
    if not isinstance(binding, dict) or any(field not in binding for field in required_binding_fields):
        raise ContractError("evidence binding is incomplete")

    independent, magic = evidence["artifact_independent"], evidence["artifact_magiccloud"]
    artifacts_ok = all(
        item.get("schema_version") == "aif.artifact-manifest/v1"
        and item.get("source_revision") == "android-14.0.0_r45"
        and item.get("product") == "AIF Phone 14" and item.get("variant") == "formal"
        and all(_passed(item.get(gate)) for gate in ("signing_gate", "avb_gate", "forbidden_payload_gate", "formal_artifact_ready"))
        for item in (independent, magic)
    )
    artifacts_ok = artifacts_ok and independent.get("runtime_target") == "independent_arm64_kvm" and magic.get("runtime_target") == "magiccloud_v3"
    lineage_ok = all(item.get("source_lineage_sha256") == binding["source_lineage_sha256"] and item.get("signed_partition_set_sha256") == binding["signed_partition_set_sha256"] for item in (independent, magic))
    runtime_independent = _runtime_gate(evidence["runtime"], "independent_arm64_kvm")
    runtime_magic = _runtime_gate(evidence["runtime"], "magiccloud_v3")
    common_runtime_binding = {key: binding[key] for key in (
        "profile_id", "instance_id_sha256", "generation", "identity_sha256", "keybox_binding_sha256",
        "source_lineage_sha256", "signed_partition_set_sha256", "magiccloud_host_fingerprint_sha256", "magiccloud_slot",
    )}
    runtime_binding_ok = evidence["runtime"].get("binding") == common_runtime_binding
    runtime_ready = _passed(runtime_independent) and _passed(runtime_magic) and artifacts_ok and lineage_ok and runtime_binding_ok

    identity = evidence["identity"]
    identity_runtime = evidence["identity_runtime_verification"]
    identity_ok = (
        identity.get("schema_version") == "aif.ctf-identity-manifest/v1"
        and identity.get("profile", {}).get("profile_id") == binding["profile_id"]
        and identity.get("profile", {}).get("tac_namespace") == "aif-authorized-ctf-non-gsma-claim/v1"
        and identity.get("profile", {}).get("gsma_or_oem_allocation_claimed") is False
        and identity.get("external_use_allowed") is False
        and canonical_sha256(identity.get("instance", {}).get("instance_id")) == binding["instance_id_sha256"]
        and identity.get("instance", {}).get("generation") == binding["generation"]
        and identity.get("identity_sha256") == binding["identity_sha256"] and _evidence_passed(identity.get("runtime_consistency"))
        and identity_runtime.get("schema_version") == "aif.ctf-identity-runtime-verification/v1"
        and identity_runtime.get("result") == "Passed" and identity_runtime.get("status") == "Confirmed"
        and identity_runtime.get("identity_sha256") == binding["identity_sha256"]
        and identity["runtime_consistency"].get("evidence_sha256") == canonical_sha256(identity_runtime)
        and all(identity_runtime.get(name, {}).get("result") == "Passed" for name in ("fallback_gate", "egress_guard", "radio_state_machine"))
        and all(identity_runtime.get("chains", {}).get(name, {}).get("result") == "Passed" for name in ("framework", "at_command", "ctf_factory_api"))
    )
    keybox = evidence["keybox"]
    keybox_layers = keybox.get("layers", {})
    keybox_negatives = keybox.get("negative_tests", {})
    verifier_wrapper = keybox.get("keybox_verified", {})
    issuance_cas_contract_ready = keybox_promotion_contract_ready(keybox)
    verifier_receipt_ok = False
    try:
        verifier_receipt, verifier_digests = verify_signed_json_receipt_with_digests(
            receipt_path=Path(evidence["keybox_verifier_receipt"]["path"]),
            signature_path=Path(evidence["keybox_verifier_signature"]["path"]),
            public_key_path=Path(evidence["keybox_verifier_public_key"]["path"]),
            trusted_public_key_sha256=trusted_public_key_sha256,
        )
        issued = dt.datetime.fromisoformat(verifier_receipt["issued_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        expires = dt.datetime.fromisoformat(verifier_receipt["expires_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        verifier_receipt_ok = (
            verifier_receipt.get("schema_version") == "aif.keybox-verifier-receipt/v1"
            and verifier_wrapper.get("signed_verifier_receipt_sha256") == evidence["keybox_verifier_receipt"]["sha256"]
            and verifier_wrapper.get("verifier_public_key_sha256") == evidence["keybox_verifier_public_key"]["sha256"]
            and verifier_wrapper.get("pre_verification_binding_sha256") == verifier_receipt.get("binding_manifest_sha256")
            and verifier_digests["receipt_sha256"] == evidence["keybox_verifier_receipt"]["sha256"]
            and verifier_digests["signature_sha256"] == evidence["keybox_verifier_signature"]["sha256"]
            and verifier_digests["public_key_sha256"] == evidence["keybox_verifier_public_key"]["sha256"]
            and verifier_receipt.get("profile_id") == binding["profile_id"]
            and verifier_receipt.get("instance_id_sha256") == binding["instance_id_sha256"]
            and verifier_receipt.get("generation") == binding["generation"]
            and issued <= checked_at <= expires
        )
    except (ContractError, KeyError, AttributeError, TypeError, ValueError):
        verifier_receipt_ok = False
    keybox_ok = (
        keybox.get("schema_version") == "aif.keybox-binding-manifest/v1" and canonical_sha256(keybox) == binding["keybox_binding_sha256"]
        and keybox.get("binding", {}).get("profile_id") == binding["profile_id"]
        and keybox.get("binding", {}).get("instance_id_sha256") == binding["instance_id_sha256"]
        and keybox.get("binding", {}).get("generation") == binding["generation"] and _passed(keybox.get("keybox_verified"))
        and set(keybox_layers) == {"file_integrity", "keymint_loaded", "challenge_bound", "remote_verifier"}
        and all(_passed(value) for value in keybox_layers.values())
        and set(keybox_negatives) == {"wrong_challenge", "modified_keybox", "expired_or_revoked_certificate", "wrong_profile_or_instance", "old_generation_after_restore"}
        and all(_passed(value) for value in keybox_negatives.values())
        and isinstance(keybox["keybox_verified"].get("signed_verifier_receipt_sha256"), str)
        and SHA256_RE.fullmatch(keybox["keybox_verified"]["signed_verifier_receipt_sha256"]) is not None
        and isinstance(keybox["keybox_verified"].get("verifier_public_key_sha256"), str)
        and SHA256_RE.fullmatch(keybox["keybox_verified"]["verifier_public_key_sha256"]) is not None
        and verifier_receipt_ok
        and issuance_cas_contract_ready
    )
    profile_validation = validate_complete_profile(evidence["profile"], evidence_root=evidence_root)
    profile_ok = profile_validation["result"] == "Passed" and profile_validation.get("profile_id") == binding["profile_id"] and evidence["profile"].get("system_binary_lineage_sha256") == binding["source_lineage_sha256"]
    slot, deployment_request = evidence["slot_gate"], evidence["deployment_request"]
    deployment_bytes = read_regular_file_once(
        Path(evidence["deployment_receipt"]["path"])
    )
    deployment = load_object_bytes(
        deployment_bytes, evidence["deployment_receipt"]["path"]
    )
    deployment_snapshot_ok = (
        hashlib.sha256(deployment_bytes).hexdigest()
        == evidence["deployment_receipt"]["sha256"]
    )
    adapter = evidence["magiccloud_adapter_candidate"]
    adapter_bundle = evidence["magiccloud_adapter_bundle"]
    adapter_ok = _adapter_binding_ok(
        adapter, adapter_bundle, magic, binding,
        index["files"]["artifact_magiccloud"]["sha256"],
    )
    from magiccloud_adapter.scripts.slot_gate import validate_deployment_receipt
    try:
        deployment_validation = validate_deployment_receipt(
            deployment_request,
            receipt_path=Path(evidence["deployment_receipt"]["path"]),
            receipt_signature_path=Path(evidence["deployment_receipt_signature"]["path"]),
            receipt_public_key_path=Path(evidence["deployment_receipt_public_key"]["path"]),
            pre_inventory_path=Path(evidence["magiccloud_pre_inventory"]["path"]),
            pre_inventory_signature_path=Path(evidence["magiccloud_pre_inventory_signature"]["path"]),
            post_inventory_path=Path(evidence["magiccloud_post_inventory"]["path"]),
            post_inventory_signature_path=Path(evidence["magiccloud_post_inventory_signature"]["path"]),
            inventory_public_key_path=Path(evidence["magiccloud_inventory_public_key"]["path"]),
            trusted_public_key_sha256=trusted_public_key_sha256,
            now=checked_at,
        )
    except (ContractError, OSError, ValueError):
        deployment_validation = {"result": "Failed"}
    try:
        gate_captured = dt.datetime.fromisoformat(slot["captured_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        gate_expires = dt.datetime.fromisoformat(slot["expires_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        request_created = dt.datetime.fromisoformat(deployment_request["created_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        deployment_time_ok = gate_captured <= request_created <= gate_expires <= checked_at
    except (KeyError, AttributeError, ValueError):
        deployment_time_ok = False
    deployment_ok = (
        slot.get("schema_version") == "aif.magiccloud-slot-gate/v2" and slot.get("result") == "Passed"
        and slot.get("host_fingerprint_sha256") == binding["magiccloud_host_fingerprint_sha256"] and slot.get("selected_slot") == binding["magiccloud_slot"]
        and slot.get("inventory_sha256") == evidence["magiccloud_pre_inventory"]["sha256"]
        and slot.get("inventory_signature_sha256") == evidence["magiccloud_pre_inventory_signature"]["sha256"]
        and slot.get("server_public_key_sha256") == evidence["magiccloud_inventory_public_key"]["sha256"]
        and deployment_request.get("host_fingerprint_sha256") == binding["magiccloud_host_fingerprint_sha256"]
        and deployment_request.get("slot") == binding["magiccloud_slot"]
        and deployment_request.get("instance_id_sha256") == binding["instance_id_sha256"]
        and deployment_request.get("artifact_sha256") == binding["magiccloud_bundle_sha256"]
        and deployment_request.get("expected_inventory_revision") == slot.get("inventory_revision")
        and deployment.get("schema_version") == "aif.magiccloud-deployment-receipt/v2" and _evidence_passed(deployment.get("create_result"))
        and deployment.get("host_fingerprint_sha256") == binding["magiccloud_host_fingerprint_sha256"] and deployment.get("slot") == binding["magiccloud_slot"]
        and deployment.get("artifact_sha256") == binding["magiccloud_bundle_sha256"]
        and magic.get("artifact_set_sha256") == binding["source_artifact_set_sha256"]
        and deployment.get("replace") is False and deployment.get("delete") is False
        and deployment_validation.get("result") == "Passed"
        and deployment_snapshot_ok
        and deployment_validation.get("receipt_sha256") == evidence["deployment_receipt"]["sha256"]
        and deployment_validation.get("receipt_signature_sha256") == evidence["deployment_receipt_signature"]["sha256"]
        and deployment_validation.get("receipt_public_key_sha256") == evidence["deployment_receipt_public_key"]["sha256"]
        and deployment_validation.get("pre_inventory_sha256") == evidence["magiccloud_pre_inventory"]["sha256"]
        and deployment_validation.get("pre_inventory_signature_sha256") == evidence["magiccloud_pre_inventory_signature"]["sha256"]
        and deployment_validation.get("post_inventory_sha256") == evidence["magiccloud_post_inventory"]["sha256"]
        and deployment_validation.get("post_inventory_signature_sha256") == evidence["magiccloud_post_inventory_signature"]["sha256"]
        and deployment_validation.get("inventory_public_key_sha256") == evidence["magiccloud_inventory_public_key"]["sha256"]
        and adapter_ok
        and deployment_time_ok
        and isinstance(deployment.get("created_resource_id_sha256"), str) and SHA256_RE.fullmatch(deployment["created_resource_id_sha256"]) is not None
        and deployment.get("post_create_inventory_revision") != deployment.get("expected_inventory_revision")
    )
    index_issued_at = dt.datetime.fromisoformat(index["issued_at"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    lifecycle_instances = evidence["lifecycle"].get("instances", [])
    lifecycle_binding_ok = evidence["lifecycle"].get("binding") == common_runtime_binding and isinstance(lifecycle_instances, list) and len({item.get("instance_id_sha256") for item in lifecycle_instances if isinstance(item, dict)}) == len(lifecycle_instances) and any(
        isinstance(item, dict) and item.get("instance_id_sha256") == binding["instance_id_sha256"]
        and item.get("generation") == binding["generation"] and item.get("identity_sha256") == binding["identity_sha256"]
        for item in lifecycle_instances
    )
    business, comment, publish = _xhs_gate(
        evidence["xhs"], binding, now=checked_at,
        index_issued_at=index_issued_at, evidence_root=evidence_root,
    )
    gates = {
        "runtime-ready": verdict("Passed" if runtime_ready and deployment_ok else "Failed", "Confirmed"),
        "identity-consistent": verdict("Passed" if identity_ok else "Failed", "Confirmed"),
        "keybox-verified": verdict("Passed" if keybox_ok else "Failed", "Confirmed"),
        "profile-consistent": verdict("Passed" if profile_ok else "Failed", "Confirmed", issues=profile_validation.get("issues", [])),
        "self-healing-ready": _lifecycle_gate(evidence["lifecycle"]) if lifecycle_binding_ok else verdict("Failed", "Confirmed", reason="lifecycle binding mismatch"),
        "business-normal": business, "comment-proven": comment, "publish-proven": publish,
    }
    return _report(bundle, gates)
