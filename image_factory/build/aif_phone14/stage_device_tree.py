#!/usr/bin/env python3
"""Safely inspect or stage the AIF product overlay into a pinned AOSP tree."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            digest.update(f"D\0{relative}\n".encode())
        elif path.is_file():
            digest.update(f"F\0{relative}\0".encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
            digest.update(b"\n")
    return digest.hexdigest()


def stage(aosp_root: Path, source: Path, execute: bool) -> dict[str, Any]:
    required = [
        aosp_root / "build" / "envsetup.sh",
        aosp_root / "device" / "google" / "cuttlefish" / "vsoc_arm64_only" / "phone" / "aosp_cf.mk",
        aosp_root / ".repo",
    ]
    missing = [str(path) for path in required if not path.exists()]
    destination = aosp_root / "device" / "aif" / "aif_phone14"
    legacy_destination = aosp_root / "device" / "aif" / "phone14"
    source_digest = tree_digest(source)
    if missing:
        result = "Failed"
        action = "invalid_aosp_root"
    elif destination.exists():
        destination_digest = tree_digest(destination)
        if legacy_destination.exists():
            result = "Failed"
            action = "refuse_duplicate_legacy_tree"
        elif destination_digest == source_digest:
            result = "Passed"
            action = "already_identical"
        else:
            result = "Failed"
            action = "refuse_overwrite_nonidentical_tree"
    elif legacy_destination.exists():
        legacy_destination_digest = tree_digest(legacy_destination)
        if legacy_destination_digest != source_digest:
            result = "Failed"
            action = "refuse_migrate_nonidentical_legacy_tree"
        elif not execute:
            destination_digest = None
            result = "Passed"
            action = "would_migrate_identical_legacy_tree"
        else:
            os.rename(legacy_destination, destination)
            destination_digest = tree_digest(destination)
            result = "Passed" if destination_digest == source_digest else "Failed"
            action = "migrated_identical_legacy_tree" if result == "Passed" else "migration_digest_mismatch"
    elif execute:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_root = Path(
            tempfile.mkdtemp(prefix=".aif_phone14-stage.", dir=destination.parent)
        )
        temporary_destination = temporary_root / "aif_phone14"
        try:
            shutil.copytree(source, temporary_destination)
            destination_digest = tree_digest(temporary_destination)
            if destination_digest != source_digest:
                result = "Failed"
                action = "post_copy_digest_mismatch"
            elif destination.exists():
                result = "Failed"
                action = "refuse_concurrent_destination"
            else:
                os.rename(temporary_destination, destination)
                destination_digest = tree_digest(destination)
                result = "Passed" if destination_digest == source_digest else "Failed"
                action = "staged" if result == "Passed" else "post_publish_digest_mismatch"
        finally:
            shutil.rmtree(temporary_root, ignore_errors=True)
    else:
        destination_digest = None
        result = "Passed"
        action = "would_stage"
    return {
        "schema_version": "aif.device-tree-stage/v1",
        "mode": "stage" if execute else "check",
        "source": str(source.resolve()),
        "source_sha256": source_digest,
        "destination": str(destination.resolve()),
        "destination_sha256": destination_digest if "destination_digest" in locals() else None,
        "legacy_destination": str(legacy_destination.resolve()),
        "legacy_destination_sha256": (
            legacy_destination_digest if "legacy_destination_digest" in locals() else None
        ),
        "missing_requirements": missing,
        "action": action,
        "overall": {"result": result, "status": "Confirmed"},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(__file__).resolve().parent / "device_tree/device/aif/aif_phone14",
    )
    parser.add_argument("--stage", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    if not source.is_dir():
        raise SystemExit(f"device tree source is missing: {source}")
    report = stage(args.aosp_root.resolve(), source, args.stage)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite stage report: {args.output}") from exc
    print(rendered, end="")
    return 0 if report["overall"]["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
