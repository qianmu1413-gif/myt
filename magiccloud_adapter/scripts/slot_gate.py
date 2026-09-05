#!/usr/bin/env python3
"""Verify signed MagicCloud inventory and create-only CAS deployment evidence."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Any

from image_factory.ctf_control.common import (
    ContractError,
    file_sha256,
    load_object,
    verify_signed_json_receipt_with_digests,
)


INVENTORY_SCHEMA = "aif.magiccloud-slot-inventory/v2"
GATE_SCHEMA = "aif.magiccloud-slot-gate/v2"
REQUEST_SCHEMA = "aif.magiccloud-cas-deployment-request/v2"
RECEIPT_SCHEMA = "aif.magiccloud-deployment-receipt/v2"
VALIDATION_SCHEMA = "aif.magiccloud-deployment-receipt-validation/v2"
SLOT_FIELDS = {
    "slot", "occupied", "running", "historical_resource_count", "resource_id_sha256"
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SlotGateError(ValueError):
    pass


def _parse_time(value: Any, field: str) -> dt.datetime:
    if not isinstance(value, str):
        raise SlotGateError(f"{field} is missing")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SlotGateError(f"{field} is invalid") from exc
    if parsed.tzinfo is None:
        raise SlotGateError(f"{field} must include a timezone")
    return parsed.astimezone(dt.timezone.utc)


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or SHA256_RE.fullmatch(value) is None:
        raise SlotGateError(f"{field} is invalid")
    return value


def _verified_document(
    *,
    document_path: Path,
    signature_path: Path,
    public_key_path: Path,
    trusted_public_key_sha256: set[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    try:
        document, signed_digests = verify_signed_json_receipt_with_digests(
            receipt_path=document_path,
            signature_path=signature_path,
            public_key_path=public_key_path,
            trusted_public_key_sha256=trusted_public_key_sha256,
        )
    except ContractError as exc:
        raise SlotGateError(f"detached server signature verification failed: {exc}") from exc
    return document, {
        "document_sha256": signed_digests["receipt_sha256"],
        "signature_sha256": signed_digests["signature_sha256"],
        "public_key_sha256": signed_digests["public_key_sha256"],
    }


def _validate_inventory(
    document: dict[str, Any], *, now: dt.datetime | None, ttl_seconds: int,
) -> tuple[dict[int, dict[str, Any]], dict[str, dt.datetime]]:
    if document.get("schema_version") != INVENTORY_SCHEMA:
        raise SlotGateError("unsupported slot inventory")
    if document.get("read_only_capture") is not True:
        raise SlotGateError("slot inventory must come from a read-only capture")
    host = document.get("host")
    if not isinstance(host, str) or not host:
        raise SlotGateError("slot inventory host is missing")
    _require_sha256(document.get("host_fingerprint_sha256"), "host_fingerprint_sha256")
    revision = document.get("inventory_revision")
    if not isinstance(revision, str) or not revision:
        raise SlotGateError("slot inventory revision is missing")

    captured_at = _parse_time(document.get("captured_at"), "captured_at")
    issued_at = _parse_time(document.get("issued_at"), "issued_at")
    expires_at = _parse_time(document.get("expires_at"), "expires_at")
    if not captured_at <= issued_at < expires_at:
        raise SlotGateError("slot inventory signature timeline is invalid")
    if expires_at > captured_at + dt.timedelta(seconds=ttl_seconds):
        raise SlotGateError("slot inventory validity exceeds the maximum TTL")
    if now is not None:
        checked_at = now.astimezone(dt.timezone.utc)
        if not issued_at <= checked_at <= expires_at:
            raise SlotGateError("slot inventory is stale or not yet valid")

    records = document.get("slots")
    if not isinstance(records, list):
        raise SlotGateError("slot inventory records are missing")
    by_slot: dict[int, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict) or set(record) != SLOT_FIELDS:
            raise SlotGateError("slot record has an unsupported shape")
        slot = record.get("slot")
        if isinstance(slot, bool) or not isinstance(slot, int) or slot < 1 or slot > 5:
            raise SlotGateError("slot records must be limited to 1-5")
        if slot in by_slot:
            raise SlotGateError("slot inventory contains duplicate records")
        occupied = record.get("occupied")
        running = record.get("running")
        count = record.get("historical_resource_count")
        resource = record.get("resource_id_sha256")
        if not isinstance(occupied, bool) or not isinstance(running, bool):
            raise SlotGateError("slot occupied/running state must be boolean")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise SlotGateError("slot historical resource count is invalid")
        if running and not occupied:
            raise SlotGateError("an unoccupied slot cannot be running")
        if occupied:
            _require_sha256(resource, "resource_id_sha256")
            if count < 1:
                raise SlotGateError("an occupied slot must have resource history")
        elif resource is not None:
            raise SlotGateError("an unoccupied slot cannot name a resource")
        by_slot[slot] = record
    if set(by_slot) != {1, 2, 3, 4, 5}:
        raise SlotGateError("slot inventory must cover exactly slots 1-5")
    return by_slot, {
        "captured_at": captured_at,
        "issued_at": issued_at,
        "expires_at": expires_at,
    }


def _slot_state(document: dict[str, Any]) -> dict[str, Any]:
    return {
        "host": document["host"],
        "host_fingerprint_sha256": document["host_fingerprint_sha256"],
        "inventory_revision": document["inventory_revision"],
        "slots": document["slots"],
    }


def _evaluate_verified_inventory(
    *,
    inventory_path: Path,
    signature_path: Path,
    public_key_path: Path,
    trusted_public_key_sha256: set[str],
    now: dt.datetime,
    ttl_seconds: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    document, proof = _verified_document(
        document_path=inventory_path,
        signature_path=signature_path,
        public_key_path=public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    by_slot, times = _validate_inventory(document, now=now, ttl_seconds=ttl_seconds)
    clean = [
        slot for slot in range(1, 6)
        if by_slot[slot]["occupied"] is False
        and by_slot[slot]["running"] is False
        and by_slot[slot]["historical_resource_count"] == 0
    ]
    gate = {
        "schema_version": GATE_SCHEMA,
        "host": document["host"],
        "host_fingerprint_sha256": document["host_fingerprint_sha256"],
        "inventory_revision": document["inventory_revision"],
        "inventory_sha256": proof["document_sha256"],
        "inventory_signature_sha256": proof["signature_sha256"],
        "server_public_key_sha256": proof["public_key_sha256"],
        "slot_state_sha256": _canonical_sha256(_slot_state(document)),
        "captured_at": times["captured_at"].isoformat(),
        "issued_at": times["issued_at"].isoformat(),
        "expires_at": times["expires_at"].isoformat(),
        "evaluated_at": now.isoformat(),
        "allowed_slots": [1, 2, 3, 4, 5],
        "clean_slots": clean,
        "selected_slot": clean[0] if clean else None,
        "result": "Passed" if clean else "Blocked",
        "status": "Confirmed",
        "existing_instances_modified": False,
        "cas_required": True,
        "create_only": True,
        "stop_existing": False,
        "replace_existing": False,
        "delete_existing": False,
        "reason": None if clean else "no explicitly empty clean slot in range 1-5",
    }
    return gate, document


def evaluate_slot_inventory(
    document: dict[str, Any] | None = None,
    *,
    inventory_path: Path | None = None,
    signature_path: Path | None = None,
    public_key_path: Path | None = None,
    trusted_public_key_sha256: set[str] | None = None,
    now: dt.datetime | None = None,
    ttl_seconds: int = 60,
) -> dict[str, Any]:
    if document is not None:
        raise SlotGateError("unsigned inventory objects are not accepted; provide detached-signed file paths")
    if any(path is None for path in (inventory_path, signature_path, public_key_path)) or not trusted_public_key_sha256:
        raise SlotGateError("signed inventory paths and a pinned server key are required")
    if ttl_seconds < 1 or ttl_seconds > 60:
        raise SlotGateError("inventory TTL must be between 1 and 60 seconds")
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    gate, _ = _evaluate_verified_inventory(
        inventory_path=inventory_path,
        signature_path=signature_path,
        public_key_path=public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
        now=checked_at,
        ttl_seconds=ttl_seconds,
    )
    return gate


def create_cas_deployment_request(
    gate: dict[str, Any],
    *,
    live_inventory: dict[str, Any] | None = None,
    live_inventory_path: Path | None = None,
    live_inventory_signature_path: Path | None = None,
    server_public_key_path: Path | None = None,
    trusted_public_key_sha256: set[str] | None = None,
    artifact_sha256: str,
    instance_id_sha256: str,
    now: dt.datetime | None = None,
    request_ttl_seconds: int = 15,
    cas_timeout_seconds: int = 10,
) -> dict[str, Any]:
    if live_inventory is not None:
        raise SlotGateError("unsigned live inventory objects are not accepted; provide detached-signed file paths")
    if any(path is None for path in (
        live_inventory_path, live_inventory_signature_path, server_public_key_path,
    )) or not trusted_public_key_sha256:
        raise SlotGateError("signed live inventory paths and a pinned server key are required")
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    if gate.get("schema_version") != GATE_SCHEMA or gate.get("result") != "Passed" or gate.get("status") != "Confirmed":
        raise SlotGateError("slot gate did not pass")
    if any(gate.get(field) is not value for field, value in (
        ("cas_required", True), ("create_only", True), ("stop_existing", False),
        ("replace_existing", False), ("delete_existing", False),
    )):
        raise SlotGateError("slot gate permits an unsafe deployment action")
    if request_ttl_seconds < 1 or request_ttl_seconds > 30:
        raise SlotGateError("deployment request TTL must be between 1 and 30 seconds")
    if cas_timeout_seconds < 1 or cas_timeout_seconds > request_ttl_seconds:
        raise SlotGateError("CAS timeout must fit inside the request TTL")

    live_gate, live_inventory = _evaluate_verified_inventory(
        inventory_path=live_inventory_path,
        signature_path=live_inventory_signature_path,
        public_key_path=server_public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
        now=checked_at,
        ttl_seconds=60,
    )
    fields = (
        "host", "host_fingerprint_sha256", "inventory_revision", "selected_slot",
        "slot_state_sha256", "server_public_key_sha256",
    )
    if any(live_gate.get(field) != gate.get(field) for field in fields):
        raise SlotGateError("slot inventory changed before CAS create")
    _require_sha256(artifact_sha256, "artifact_sha256")
    _require_sha256(instance_id_sha256, "instance_id_sha256")
    nonce = secrets.token_hex(32)
    expires_at = min(
        checked_at + dt.timedelta(seconds=request_ttl_seconds),
        _parse_time(live_gate["expires_at"], "live inventory expires_at"),
    )
    if expires_at <= checked_at:
        raise SlotGateError("slot inventory expired before CAS request creation")
    base = {
        "schema_version": REQUEST_SCHEMA,
        "host": gate["host"],
        "host_fingerprint_sha256": gate["host_fingerprint_sha256"],
        "slot": gate["selected_slot"],
        "expected_inventory_revision": gate["inventory_revision"],
        "pre_inventory_sha256": live_gate["inventory_sha256"],
        "pre_inventory_signature_sha256": live_gate["inventory_signature_sha256"],
        "server_public_key_sha256": live_gate["server_public_key_sha256"],
        "expected_slot_state_sha256": live_gate["slot_state_sha256"],
        "expected_slots": live_inventory["slots"],
        "artifact_sha256": artifact_sha256,
        "instance_id_sha256": instance_id_sha256,
        "request_nonce": nonce,
        "create_only": True,
        "stop_existing": False,
        "replace": False,
        "delete": False,
        "cas_timeout_seconds": cas_timeout_seconds,
        "created_at": checked_at.isoformat(),
        "expires_at": expires_at.isoformat(),
    }
    return {**base, "idempotency_key": _canonical_sha256({"domain": "aif.magiccloud-create/v2", **base})}


def _validate_request(request: dict[str, Any]) -> tuple[dt.datetime, dt.datetime]:
    if request.get("schema_version") != REQUEST_SCHEMA:
        raise SlotGateError("unsupported deployment request")
    for field in (
        "host_fingerprint_sha256", "pre_inventory_sha256", "pre_inventory_signature_sha256",
        "server_public_key_sha256", "expected_slot_state_sha256", "artifact_sha256",
        "instance_id_sha256", "request_nonce", "idempotency_key",
    ):
        _require_sha256(request.get(field), field)
    if any(request.get(field) is not value for field, value in (
        ("create_only", True), ("stop_existing", False), ("replace", False), ("delete", False),
    )):
        raise SlotGateError("deployment request permits an unsafe action")
    timeout = request.get("cas_timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1 or timeout > 30:
        raise SlotGateError("deployment request CAS timeout is invalid")
    created_at = _parse_time(request.get("created_at"), "request.created_at")
    expires_at = _parse_time(request.get("expires_at"), "request.expires_at")
    if not created_at < expires_at or expires_at > created_at + dt.timedelta(seconds=30):
        raise SlotGateError("deployment request timeline is invalid")
    base = dict(request)
    supplied_key = base.pop("idempotency_key")
    if supplied_key != _canonical_sha256({"domain": "aif.magiccloud-create/v2", **base}):
        raise SlotGateError("deployment request idempotency key is invalid")
    return created_at, expires_at


def validate_deployment_receipt(
    request: dict[str, Any],
    receipt: dict[str, Any] | None = None,
    *,
    receipt_path: Path | None = None,
    receipt_signature_path: Path | None = None,
    receipt_public_key_path: Path | None = None,
    pre_inventory_path: Path | None = None,
    pre_inventory_signature_path: Path | None = None,
    post_inventory_path: Path | None = None,
    post_inventory_signature_path: Path | None = None,
    inventory_public_key_path: Path | None = None,
    trusted_public_key_sha256: set[str] | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Validate only detached-signed server evidence; unsigned ``receipt`` is rejected."""
    del receipt  # Kept only to make old callers fail closed with a clear error.
    required_paths = (
        receipt_path, receipt_signature_path, receipt_public_key_path,
        pre_inventory_path, pre_inventory_signature_path,
        post_inventory_path, post_inventory_signature_path, inventory_public_key_path,
    )
    if any(path is None for path in required_paths) or not trusted_public_key_sha256:
        raise SlotGateError("signed receipt plus signed pre/post inventory and pinned keys are required")
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    request_created, request_expires = _validate_request(request)

    pre, pre_proof = _verified_document(
        document_path=pre_inventory_path,
        signature_path=pre_inventory_signature_path,
        public_key_path=inventory_public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    post, post_proof = _verified_document(
        document_path=post_inventory_path,
        signature_path=post_inventory_signature_path,
        public_key_path=inventory_public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    pre_slots, pre_times = _validate_inventory(pre, now=None, ttl_seconds=60)
    post_slots, post_times = _validate_inventory(post, now=None, ttl_seconds=60)
    signed_receipt, receipt_proof = _verified_document(
        document_path=receipt_path,
        signature_path=receipt_signature_path,
        public_key_path=receipt_public_key_path,
        trusted_public_key_sha256=trusted_public_key_sha256,
    )
    if signed_receipt.get("schema_version") != RECEIPT_SCHEMA:
        raise SlotGateError("unsupported deployment receipt")

    receipt_issued = _parse_time(signed_receipt.get("issued_at"), "receipt.issued_at")
    receipt_expires = _parse_time(signed_receipt.get("expires_at"), "receipt.expires_at")
    resource_created = _parse_time(signed_receipt.get("created_at"), "receipt.created_at")
    if not receipt_issued <= checked_at <= receipt_expires:
        raise SlotGateError("deployment receipt is expired or not yet valid")
    if receipt_expires > receipt_issued + dt.timedelta(hours=72):
        raise SlotGateError("deployment receipt validity exceeds 72 hours")
    if not (
        pre_times["captured_at"] <= pre_times["issued_at"] <= request_created
        <= resource_created <= post_times["captured_at"]
        <= post_times["issued_at"] <= receipt_issued
        <= request_expires <= pre_times["expires_at"]
        and resource_created <= request_created + dt.timedelta(seconds=request["cas_timeout_seconds"])
        and receipt_issued <= post_times["expires_at"]
        and request_expires < receipt_expires
    ):
        raise SlotGateError("deployment evidence timeline is invalid")

    expected_matches = {
        "host": request.get("host"),
        "host_fingerprint_sha256": request.get("host_fingerprint_sha256"),
        "slot": request.get("slot"),
        "artifact_sha256": request.get("artifact_sha256"),
        "instance_id_sha256": request.get("instance_id_sha256"),
        "request_sha256": _canonical_sha256(request),
        "request_nonce": request.get("request_nonce"),
        "idempotency_key": request.get("idempotency_key"),
        "expected_inventory_revision": request.get("expected_inventory_revision"),
        "pre_inventory_sha256": pre_proof["document_sha256"],
        "post_inventory_sha256": post_proof["document_sha256"],
        "post_create_inventory_revision": post.get("inventory_revision"),
    }
    if any(signed_receipt.get(field) != value for field, value in expected_matches.items()):
        raise SlotGateError("deployment receipt is not bound to the CAS request and inventories")
    if (
        request.get("pre_inventory_sha256") != pre_proof["document_sha256"]
        or request.get("pre_inventory_signature_sha256") != pre_proof["signature_sha256"]
        or request.get("server_public_key_sha256") != pre_proof["public_key_sha256"]
        or request.get("expected_slot_state_sha256") != _canonical_sha256(_slot_state(pre))
        or request.get("expected_slots") != pre.get("slots")
        or pre.get("inventory_revision") != request.get("expected_inventory_revision")
    ):
        raise SlotGateError("signed pre-inventory does not match the CAS request")
    if any(post.get(field) != pre.get(field) for field in ("host", "host_fingerprint_sha256")):
        raise SlotGateError("post-inventory belongs to another host")
    if post.get("inventory_revision") == pre.get("inventory_revision"):
        raise SlotGateError("CAS did not advance the inventory revision")

    cas = signed_receipt.get("cas_result")
    if (
        not isinstance(cas, dict)
        or cas.get("result") != "Created" or cas.get("status") != "Confirmed"
        or cas.get("conflict") is not False or cas.get("timed_out") is not False
        or cas.get("expected_inventory_revision") != request.get("expected_inventory_revision")
        or cas.get("observed_inventory_revision") != pre.get("inventory_revision")
    ):
        raise SlotGateError("CAS conflict, timeout, or revision mismatch")
    if any(signed_receipt.get(field) is not False for field in ("stop_existing", "replace", "delete")):
        raise SlotGateError("deployment receipt reports an unsafe action")

    selected = request.get("slot")
    if isinstance(selected, bool) or not isinstance(selected, int) or selected not in pre_slots:
        raise SlotGateError("deployment request selected slot is invalid")
    before = pre_slots[selected]
    after = post_slots[selected]
    created_resource = _require_sha256(
        signed_receipt.get("created_resource_id_sha256"), "created_resource_id_sha256"
    )
    existing_resource_ids = {
        record["resource_id_sha256"] for record in pre_slots.values()
        if record["resource_id_sha256"] is not None
    }
    if not (
        before["occupied"] is False and before["running"] is False
        and before["historical_resource_count"] == 0 and before["resource_id_sha256"] is None
        and after["occupied"] is True
        and after["historical_resource_count"] == 1
        and after["resource_id_sha256"] == created_resource
        and created_resource not in existing_resource_ids
    ):
        raise SlotGateError("post-inventory does not prove creation in the selected empty slot")
    if any(pre_slots[number] != post_slots[number] for number in pre_slots if number != selected):
        raise SlotGateError("post-inventory changed an existing slot")

    create = signed_receipt.get("create_result")
    if isinstance(create, dict):
        _require_sha256(create.get("evidence_sha256"), "create_result.evidence_sha256")
    if (
        not isinstance(create, dict) or create.get("result") != "Passed"
        or create.get("status") != "Confirmed"
        or _parse_time(create.get("observed_at"), "create_result.observed_at") != resource_created
        or not isinstance(create.get("producer"), str) or not create["producer"]
    ):
        raise SlotGateError("deployment create result is incomplete")

    return {
        "schema_version": VALIDATION_SCHEMA,
        "result": "Passed",
        "status": "Confirmed",
        "request_sha256": _canonical_sha256(request),
        "receipt_sha256": receipt_proof["document_sha256"],
        "receipt_signature_sha256": receipt_proof["signature_sha256"],
        "receipt_public_key_sha256": receipt_proof["public_key_sha256"],
        "pre_inventory_sha256": pre_proof["document_sha256"],
        "pre_inventory_signature_sha256": pre_proof["signature_sha256"],
        "post_inventory_sha256": post_proof["document_sha256"],
        "post_inventory_signature_sha256": post_proof["signature_sha256"],
        "inventory_public_key_sha256": post_proof["public_key_sha256"],
        "created_resource_id_sha256": created_resource,
        "existing_slots_unchanged": True,
        "unsafe_actions_used": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--inventory-signature", type=Path, required=True)
    parser.add_argument("--server-public-key", type=Path, required=True)
    parser.add_argument("--trust-policy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    trust = load_object(args.trust_policy)
    result = evaluate_slot_inventory(
        inventory_path=args.inventory,
        signature_path=args.inventory_signature,
        public_key_path=args.server_public_key,
        trusted_public_key_sha256=set(trust.get("trusted_public_key_sha256", [])),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite: {args.output}") from exc
    print(json.dumps({"result": result["result"], "selected_slot": result["selected_slot"]}))
    return 0 if result["result"] == "Passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
