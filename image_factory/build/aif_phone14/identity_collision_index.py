#!/usr/bin/env python3
"""Atomically reserve generated AIF identity values without logging raw identifiers."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

try:
    from .identity_validation import IdentityValidationError, validate_deployment_identity
except ImportError:
    from identity_validation import IdentityValidationError, validate_deployment_identity


SCHEMA = "aif.identity-collision-index/v2"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
VALUE_FIELDS = (
    "imei1",
    "imei2",
    "imsi",
    "iccid",
    "msisdn_e164",
    "serial",
    "wifi_mac",
    "bluetooth_mac",
)


class IdentityCollisionError(ValueError):
    pass


def _collision_domain(field: str) -> str:
    return "imei" if field in {"imei1", "imei2"} else field


def _value_hash(field: str, value: str) -> str:
    domain = _collision_domain(field)
    return hashlib.sha256(f"{domain}\0{value}".encode()).hexdigest()


def _empty_index() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA,
        "classification": "restricted_hashed_identity_index",
        "lineages": {},
        "records": {},
    }


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _empty_index()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise IdentityCollisionError("identity collision index is unreadable") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != SCHEMA
        or value.get("classification") != "restricted_hashed_identity_index"
        or not isinstance(value.get("records"), dict)
        or not isinstance(value.get("lineages", {}), dict)
    ):
        raise IdentityCollisionError("identity collision index has an unsupported schema")
    if value["records"] and "lineages" not in value:
        raise IdentityCollisionError("identity collision index is malformed; nonempty legacy v2 requires offline migration")
    for key, record in value["records"].items():
        if not isinstance(key, str) or not key or not isinstance(record, dict):
            raise IdentityCollisionError("identity collision index record is malformed")
        identity_hash = record.get("identity_sha256")
        value_hashes = record.get("value_sha256")
        if (
            not isinstance(identity_hash, str)
            or not SHA256_RE.fullmatch(identity_hash)
            or not isinstance(value_hashes, dict)
            or set(value_hashes) != set(VALUE_FIELDS)
            or any(
                not isinstance(digest, str) or not SHA256_RE.fullmatch(digest)
                for digest in value_hashes.values()
            )
        ):
            raise IdentityCollisionError("identity collision index record is malformed")
    for lineage_hash, lineage in value.get("lineages", {}).items():
        if (
            not isinstance(lineage_hash, str)
            or not SHA256_RE.fullmatch(lineage_hash)
            or not isinstance(lineage, dict)
            or isinstance(lineage.get("latest_generation"), bool)
            or not isinstance(lineage.get("latest_generation"), int)
            or lineage["latest_generation"] < 0
            or not isinstance(lineage.get("latest_identity_sha256"), str)
            or not SHA256_RE.fullmatch(lineage["latest_identity_sha256"])
        ):
            raise IdentityCollisionError("identity collision index lineage is malformed")
    value.setdefault("lineages", {})
    return value


def _record(deployment: dict[str, Any]) -> tuple[str, str, int, dict[str, Any]]:
    try:
        identity = validate_deployment_identity(deployment)
    except IdentityValidationError as exc:
        raise IdentityCollisionError(f"deployment identity is invalid: {exc}") from exc

    values: dict[str, str] = {}
    seen_by_domain: dict[tuple[str, str], str] = {}
    for field in VALUE_FIELDS:
        value = identity.get(field)
        if not isinstance(value, str) or not value:
            raise IdentityCollisionError(f"identity field {field} is missing")
        digest = _value_hash(field, value)
        collision_key = (_collision_domain(field), digest)
        if collision_key in seen_by_domain:
            raise IdentityCollisionError(
                f"identity contains duplicate {_collision_domain(field)} values"
            )
        seen_by_domain[collision_key] = field
        values[field] = digest

    instance = deployment["instance"]
    lineage_key = f"{deployment['profile']['id']}:{instance['id']}"
    generation = instance["generation"]
    key = f"{lineage_key}:{generation}"
    return key, hashlib.sha256(lineage_key.encode()).hexdigest(), generation, {
        "identity_sha256": identity["identity_sha256"],
        "value_sha256": values,
    }


def reserve(deployment: dict[str, Any], index_path: Path) -> dict[str, Any]:
    key, lineage_hash, generation, record = _record(deployment)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = index_path.with_name(index_path.name + ".lock")
    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        index = _load(index_path)
        records = index["records"]
        lineages = index["lineages"]
        existing = records.get(key)
        lineage = lineages.get(lineage_hash)
        if lineage is None and generation != 0:
            raise IdentityCollisionError("first identity generation for a lineage must be 0")
        if lineage is not None:
            latest = lineage["latest_generation"]
            if generation < latest:
                raise IdentityCollisionError("identity generation rollback is forbidden")
            if generation > latest + 1:
                raise IdentityCollisionError("identity generation must increase exactly by one")
            if generation == latest and existing is None:
                raise IdentityCollisionError("latest lineage record is missing")
        if existing is not None:
            if existing != record:
                raise IdentityCollisionError(
                    "instance lineage is already reserved with different identity hashes"
                )
            action = "already_reserved"
        else:
            collisions: list[str] = []
            for other_key, other_record in records.items():
                other_values = other_record.get("value_sha256", {})
                if not isinstance(other_values, dict):
                    raise IdentityCollisionError("identity collision index record is malformed")
                for field, digest in record["value_sha256"].items():
                    domain = _collision_domain(field)
                    for other_field, other_digest in other_values.items():
                        if (
                            _collision_domain(other_field) == domain
                            and other_digest == digest
                        ):
                            collisions.append(f"{domain}:{other_key}")
            if collisions:
                domains = sorted({item.split(":", 1)[0] for item in collisions})
                raise IdentityCollisionError(
                    "generated identity collision detected for domains: "
                    + ", ".join(domains)
                )
            records[key] = record
            lineages[lineage_hash] = {
                "latest_generation": generation,
                "latest_identity_sha256": record["identity_sha256"],
            }
            payload = json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            fd, temporary_name = tempfile.mkstemp(
                prefix=index_path.name + ".",
                suffix=".tmp",
                dir=index_path.parent,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as temporary:
                    temporary.write(payload)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                os.replace(temporary_name, index_path)
            finally:
                if os.path.exists(temporary_name):
                    os.unlink(temporary_name)
            action = "reserved"
        return {
            "schema_version": "aif.identity-reservation-result/v2",
            "action": action,
            "instance_key_sha256": hashlib.sha256(key.encode()).hexdigest(),
            "identity_sha256": record["identity_sha256"],
            "reserved_field_count": len(record["value_sha256"]),
            "raw_identifiers_emitted": False,
            "result": "Passed",
            "status": "Confirmed",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-input", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    deployment = json.loads(args.deployment_input.read_text(encoding="utf-8"))
    try:
        result = reserve(deployment, args.index)
    except IdentityCollisionError as exc:
        raise SystemExit(f"identity reservation refused: {exc}") from exc
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        try:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite reservation report: {args.output}") from exc
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
