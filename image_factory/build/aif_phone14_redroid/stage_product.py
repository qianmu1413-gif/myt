#!/usr/bin/env python3
"""Atomically stage the AIF ReDroid validation product into a pinned AOSP tree."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode())
        digest.update(b"\0")
        if path.is_symlink():
            digest.update(b"L\0")
            digest.update(os.readlink(path).encode())
        elif path.is_file():
            digest.update(b"F\0")
            digest.update(path.read_bytes())
        elif path.is_dir():
            digest.update(b"D\0")
        digest.update(b"\0")
    return digest.hexdigest()


def recover_transaction(destination: Path) -> None:
    transaction = destination.parent / ".aif_phone14_redroid.transaction"
    if not transaction.exists() and not transaction.is_symlink():
        return
    if transaction.is_symlink() or not transaction.is_dir():
        raise FileExistsError(f"invalid stage transaction path: {transaction}")
    backup = transaction / "previous"
    replacement = transaction / destination.name
    if not destination.exists() and not destination.is_symlink():
        if backup.is_symlink() or not backup.is_dir():
            raise FileExistsError("incomplete stage transaction has no recoverable backup")
        os.replace(backup, destination)
    elif destination.is_symlink():
        raise FileExistsError(f"refusing staged destination symlink: {destination}")
    shutil.rmtree(replacement, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    transaction.rmdir()


def stage(
    aosp_root: Path,
    source: Path,
    execute: bool,
    allowed_replaced_digests: set[str] | None = None,
) -> dict[str, object]:
    aosp_root = aosp_root.resolve()
    source = source.resolve()
    if not (aosp_root / "build/envsetup.sh").is_file():
        raise ValueError("AOSP root is missing build/envsetup.sh")
    required = {
        "AndroidProducts.mk",
        "BoardConfig.mk",
        "aif_phone14_redroid.mk",
        "Android.bp",
        "aif_modem_simulator_main.cpp",
        "aif_modem_device_config.cpp",
        "aif_modem_simulator.rc",
        "aif_modem_identity_reader.cpp",
        "aif_modem_identity_reader.h",
        "aif_modem_identity_reader_test.cpp",
    }
    missing = sorted(name for name in required if not (source / name).is_file())
    if missing:
        raise ValueError("product source is incomplete: " + ", ".join(missing))
    destination = aosp_root / "device/aif/aif_phone14_redroid"
    destination.parent.mkdir(parents=True, exist_ok=True)
    recover_transaction(destination)
    source_sha256 = tree_digest(source)
    previous_sha256 = None
    allowed_replaced_digests = allowed_replaced_digests or set()
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink():
            raise FileExistsError(f"refusing staged destination symlink: {destination}")
        if not destination.is_dir():
            raise FileExistsError(f"refusing to replace non-identical tree: {destination}")
        previous_sha256 = tree_digest(destination)
        if previous_sha256 == source_sha256:
            action = "already_staged"
        elif previous_sha256 not in allowed_replaced_digests:
            raise FileExistsError(
                "refusing to replace unrecognized staged tree: "
                f"{destination} sha256={previous_sha256}"
            )
        elif execute:
            transaction = destination.parent / ".aif_phone14_redroid.transaction"
            transaction.mkdir()
            backup = transaction / "previous"
            replacement = transaction / destination.name
            try:
                shutil.copytree(source, replacement, symlinks=True)
                os.replace(destination, backup)
                try:
                    os.replace(replacement, destination)
                except Exception:
                    os.replace(backup, destination)
                    raise
                shutil.rmtree(backup)
                transaction.rmdir()
            except Exception:
                recover_transaction(destination)
                raise
            action = "upgraded_known_stage"
        else:
            action = "would_upgrade_known_stage"
    elif execute:
        temporary = Path(
            tempfile.mkdtemp(prefix=".aif_phone14_redroid.", dir=destination.parent)
        )
        try:
            shutil.copytree(source, temporary / destination.name, symlinks=True)
            os.replace(temporary / destination.name, destination)
            temporary.rmdir()
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        action = "staged"
    else:
        action = "would_stage"
    return {
        "schema_version": "aif.redroid-product-stage/v1",
        "source": str(source),
        "destination": str(destination),
        "tree_sha256": source_sha256,
        "previous_tree_sha256": previous_sha256,
        "action": action,
        "result": "Passed",
        "status": "Confirmed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(__file__).resolve().parent
        / "device_tree/device/aif/aif_phone14_redroid",
    )
    parser.add_argument("--stage", action="store_true")
    parser.add_argument("--allow-replace-sha256", action="append", default=[])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = stage(
        args.aosp_root,
        args.source,
        args.stage,
        set(args.allow_replace_sha256),
    )
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
