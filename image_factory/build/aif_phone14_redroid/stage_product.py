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


def stage(aosp_root: Path, source: Path, execute: bool) -> dict[str, object]:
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
    }
    missing = sorted(name for name in required if not (source / name).is_file())
    if missing:
        raise ValueError("product source is incomplete: " + ", ".join(missing))
    destination = aosp_root / "device/aif/aif_phone14_redroid"
    source_sha256 = tree_digest(source)
    if destination.exists() or destination.is_symlink():
        if not destination.is_dir() or tree_digest(destination) != source_sha256:
            raise FileExistsError(f"refusing to replace non-identical tree: {destination}")
        action = "already_staged"
    elif execute:
        destination.parent.mkdir(parents=True, exist_ok=True)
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
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = stage(args.aosp_root, args.source, args.stage)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
