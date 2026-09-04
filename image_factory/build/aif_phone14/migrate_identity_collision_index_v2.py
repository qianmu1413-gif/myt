#!/usr/bin/env python3
"""Offline, non-destructive migration of a pre-lineage v2 collision index."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def migrate(source: Path, output: Path) -> dict:
    value = json.loads(source.read_text(encoding="utf-8"))
    if (
        value.get("schema_version") != "aif.identity-collision-index/v2"
        or value.get("classification") != "restricted_hashed_identity_index"
        or not isinstance(value.get("records"), dict) or "lineages" in value
    ):
        raise ValueError("source must be an unmigrated v2 collision index")
    grouped: dict[str, list[tuple[int, dict]]] = {}
    for key, record in value["records"].items():
        try:
            lineage_key, generation_text = key.rsplit(":", 1)
            generation = int(generation_text)
        except (AttributeError, ValueError) as exc:
            raise ValueError("collision record key has no generation") from exc
        if generation < 0 or not isinstance(record, dict):
            raise ValueError("collision record is malformed")
        grouped.setdefault(lineage_key, []).append((generation, record))
    lineages = {}
    for lineage_key, records in grouped.items():
        ordered = sorted(records)
        if [generation for generation, _ in ordered] != list(range(len(ordered))):
            raise ValueError("historical lineage generations are not contiguous from zero")
        latest_generation, latest = ordered[-1]
        identity_digest = latest.get("identity_sha256")
        if not isinstance(identity_digest, str) or len(identity_digest) != 64:
            raise ValueError("historical lineage identity digest is invalid")
        lineages[hashlib.sha256(lineage_key.encode()).hexdigest()] = {
            "latest_generation": latest_generation,
            "latest_identity_sha256": identity_digest,
        }
    migrated = {**value, "lineages": lineages}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(migrated, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return {
        "schema_version": "aif.identity-collision-index-migration/v1",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "source_preserved": True, "lineage_count": len(lineages),
        "result": "Passed", "status": "Confirmed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    report = migrate(args.source, args.output)
    with args.report.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
