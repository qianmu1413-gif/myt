#!/usr/bin/env python3
"""Validate a normalized read-only MagicCloud slot inventory before deployment."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any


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


def evaluate_slot_inventory(
    document: dict[str, Any], *, now: dt.datetime | None = None, ttl_seconds: int = 60
) -> dict[str, Any]:
    if document.get("schema_version") != "aif.magiccloud-slot-inventory/v1":
        raise SlotGateError("unsupported slot inventory")
    if document.get("read_only_capture") is not True:
        raise SlotGateError("slot inventory must come from a read-only capture")
    host = document.get("host")
    if not isinstance(host, str) or not host:
        raise SlotGateError("slot inventory host is missing")
    host_fingerprint = document.get("host_fingerprint_sha256")
    if not isinstance(host_fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", host_fingerprint):
        raise SlotGateError("slot inventory host fingerprint is missing")
    revision = document.get("inventory_revision")
    if not isinstance(revision, str) or not revision:
        raise SlotGateError("slot inventory revision is missing")
    if document.get("server_signature_verified") is not True:
        raise SlotGateError("slot inventory server signature is not verified")
    captured_at = _parse_time(document.get("captured_at"), "captured_at")
    evaluated_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    age = (evaluated_at - captured_at).total_seconds()
    if age < 0 or age > ttl_seconds:
        raise SlotGateError("slot inventory is stale")
    records = document.get("slots")
    if not isinstance(records, list):
        raise SlotGateError("slot inventory records are missing")
    by_slot: dict[int, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict):
            raise SlotGateError("slot record must be an object")
        slot = record.get("slot")
        if isinstance(slot, bool) or not isinstance(slot, int) or slot < 1 or slot > 5:
            raise SlotGateError("slot records must be limited to 1-5")
        if slot in by_slot:
            raise SlotGateError("slot inventory contains duplicate records")
        by_slot[slot] = record
    if set(by_slot) != {1, 2, 3, 4, 5}:
        raise SlotGateError("slot inventory must cover exactly slots 1-5")
    clean = [
        slot
        for slot in range(1, 6)
        if slot in by_slot
        and by_slot[slot].get("occupied") is False
        and by_slot[slot].get("running") is False
        and by_slot[slot].get("historical_resource_count") == 0
    ]
    return {
        "schema_version": "aif.magiccloud-slot-gate/v1",
        "host": host,
        "host_fingerprint_sha256": host_fingerprint,
        "inventory_revision": revision,
        "inventory_sha256": _canonical_sha256(document),
        "captured_at": captured_at.isoformat(),
        "evaluated_at": evaluated_at.isoformat(),
        "expires_at": (captured_at + dt.timedelta(seconds=ttl_seconds)).isoformat(),
        "allowed_slots": [1, 2, 3, 4, 5],
        "clean_slots": clean,
        "selected_slot": clean[0] if clean else None,
        "result": "Passed" if clean else "Blocked",
        "status": "Confirmed",
        "existing_instances_modified": False,
        "cas_required": True,
        "replace_existing": False,
        "delete_existing": False,
        "reason": None if clean else "no explicitly empty clean slot in range 1-5",
    }


def create_cas_deployment_request(
    gate: dict[str, Any], *, live_inventory: dict[str, Any], artifact_sha256: str,
    instance_id_sha256: str, now: dt.datetime | None = None,
) -> dict[str, Any]:
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    if gate.get("result") != "Passed" or gate.get("status") != "Confirmed":
        raise SlotGateError("slot gate did not pass")
    if checked_at > _parse_time(gate.get("expires_at"), "expires_at"):
        raise SlotGateError("slot gate expired before deployment")
    live_gate = evaluate_slot_inventory(live_inventory, now=checked_at)
    fields = ("host", "host_fingerprint_sha256", "inventory_revision", "selected_slot")
    if any(live_gate.get(field) != gate.get(field) for field in fields):
        raise SlotGateError("slot inventory changed before CAS create")
    for name, value in (("artifact_sha256", artifact_sha256), ("instance_id_sha256", instance_id_sha256)):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise SlotGateError(f"{name} is invalid")
    return {
        "schema_version": "aif.magiccloud-cas-deployment-request/v1",
        "host": gate["host"],
        "host_fingerprint_sha256": gate["host_fingerprint_sha256"],
        "slot": gate["selected_slot"],
        "expected_inventory_revision": gate["inventory_revision"],
        "artifact_sha256": artifact_sha256,
        "instance_id_sha256": instance_id_sha256,
        "replace": False,
        "delete": False,
        "create_only": True,
        "created_at": checked_at.isoformat(),
    }


def validate_deployment_receipt(request: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any]:
    if request.get("schema_version") != "aif.magiccloud-cas-deployment-request/v1":
        raise SlotGateError("unsupported deployment request")
    if receipt.get("schema_version") != "aif.magiccloud-deployment-receipt/v1":
        raise SlotGateError("unsupported deployment receipt")
    required_matches = {
        "host": request.get("host"),
        "host_fingerprint_sha256": request.get("host_fingerprint_sha256"),
        "slot": request.get("slot"),
        "artifact_sha256": request.get("artifact_sha256"),
        "instance_id_sha256": request.get("instance_id_sha256"),
        "expected_inventory_revision": request.get("expected_inventory_revision"),
    }
    if any(receipt.get(field) != value for field, value in required_matches.items()):
        raise SlotGateError("deployment receipt is not bound to the CAS request")
    create = receipt.get("create_result", {})
    if (
        create.get("result") != "Passed" or create.get("status") != "Confirmed"
        or not isinstance(create.get("evidence_sha256"), str)
        or re.fullmatch(r"[0-9a-f]{64}", create["evidence_sha256"]) is None
        or receipt.get("replace") is not False or receipt.get("delete") is not False
        or not isinstance(receipt.get("created_resource_id_sha256"), str)
        or re.fullmatch(r"[0-9a-f]{64}", receipt["created_resource_id_sha256"]) is None
        or receipt.get("post_create_inventory_revision") == request.get("expected_inventory_revision")
    ):
        raise SlotGateError("deployment create receipt did not prove a new resource")
    return {
        "schema_version": "aif.magiccloud-deployment-receipt-validation/v1",
        "result": "Passed", "status": "Confirmed",
        "request_sha256": _canonical_sha256(request),
        "receipt_sha256": _canonical_sha256(receipt),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate_slot_inventory(json.loads(args.inventory.read_text(encoding="utf-8")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite: {args.output}") from exc
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"result": result["result"], "selected_slot": result["selected_slot"]}))
    return 0 if result["result"] == "Passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
