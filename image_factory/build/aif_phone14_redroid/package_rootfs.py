#!/usr/bin/env python3
"""Build a standalone ReDroid validation rootfs from raw ext4 images."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path


REQUIRED_MEMBERS = {
    "./init",
    "./system/bin/app_process64",
    "./vendor/bin/hw/aif-modem-simulator",
    "./vendor/bin/hw/libcuttlefish-rild",
}
VALID_INIT_LINK_TARGETS = {"/system/bin/init", "system/bin/init"}


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_ext4(image: Path, destination: Path) -> None:
    if any(character.isspace() for character in str(destination)):
        raise ValueError("debugfs extraction path must not contain whitespace")
    destination.mkdir(parents=True)
    completed = subprocess.run(
        ["debugfs", "-R", f"rdump / {destination}", str(image)],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()[-2000:]
        raise RuntimeError(f"debugfs failed for {image.name}: {detail}")


def validate_init_entry(path: Path) -> None:
    if path.is_symlink():
        target = os.readlink(path)
        if target not in VALID_INIT_LINK_TARGETS:
            raise ValueError(f"system init symlink has unsafe target: {target}")
        return
    if not path.is_file():
        raise ValueError("system image extraction has no init")


def compose_extracted_trees(
    system_tree: Path, vendor_tree: Path, rootfs: Path
) -> None:
    if rootfs.exists() or rootfs.is_symlink():
        raise FileExistsError(f"refusing to replace rootfs staging tree: {rootfs}")
    validate_init_entry(system_tree / "init")
    if not (system_tree / "system/bin/app_process64").is_file():
        raise ValueError("system image extraction has no app_process64")
    if not (vendor_tree / "bin/hw/libcuttlefish-rild").is_file():
        raise ValueError("vendor image extraction has no Cuttlefish RILD")
    if not (vendor_tree / "bin/hw/aif-modem-simulator").is_file():
        raise ValueError("vendor image extraction has no AIF modem simulator")

    vendor_mountpoint = system_tree / "vendor"
    if vendor_mountpoint.is_symlink() or vendor_mountpoint.is_file():
        vendor_mountpoint.unlink()
    elif vendor_mountpoint.is_dir():
        if any(vendor_mountpoint.iterdir()):
            raise ValueError("system image contains a non-empty vendor mountpoint")
        vendor_mountpoint.rmdir()
    os.replace(system_tree, rootfs)
    vendor_mountpoint = rootfs / "vendor"
    os.replace(vendor_tree, vendor_mountpoint)


def archive_rootfs(rootfs: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"refusing to overwrite rootfs archive: {output}")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", dir=output.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    temporary.unlink()
    try:
        subprocess.run(
            [
                "tar",
                "--xattrs",
                "--numeric-owner",
                "-cf",
                str(temporary),
                "-C",
                str(rootfs),
                ".",
            ],
            check=True,
        )
        observed = set(
            subprocess.check_output(["tar", "-tf", str(temporary)], text=True)
            .strip()
            .splitlines()
        )
        missing = sorted(REQUIRED_MEMBERS - observed)
        if missing:
            raise ValueError("rootfs archive is incomplete: " + ", ".join(missing))
        os.replace(temporary, output)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def package(product_out: Path, work_dir: Path, output: Path) -> dict[str, object]:
    if os.geteuid() != 0:
        raise PermissionError(
            "root is required so debugfs can preserve numeric ext4 ownership"
        )
    product_out = product_out.resolve()
    work_dir = work_dir.resolve()
    output = output.resolve()
    if work_dir.exists() or work_dir.is_symlink():
        raise FileExistsError(f"refusing to reuse rootfs work directory: {work_dir}")
    images = {name: product_out / name for name in ("system.img", "vendor.img")}
    missing = sorted(name for name, path in images.items() if not path.is_file())
    if missing:
        raise FileNotFoundError("missing ReDroid partition images: " + ", ".join(missing))

    work_dir.mkdir(parents=True)
    system_tree = work_dir / "system-partition"
    vendor_tree = work_dir / "vendor-partition"
    rootfs = work_dir / "rootfs"
    extract_ext4(images["system.img"], system_tree)
    extract_ext4(images["vendor.img"], vendor_tree)
    compose_extracted_trees(system_tree, vendor_tree, rootfs)
    archive_rootfs(rootfs, output)
    return {
        "schema_version": "aif.redroid-rootfs-package/v1",
        "source_images": {
            name: {"sha256": file_sha256(path), "size_bytes": path.stat().st_size}
            for name, path in images.items()
        },
        "rootfs": {
            "path": str(rootfs),
            "archive": str(output),
            "archive_sha256": file_sha256(output),
            "archive_size_bytes": output.stat().st_size,
            "composition": "system_ext4_plus_vendor_ext4",
            "extractor": "debugfs_rdump",
            "xattr_preservation": "Unknown",
            "selinux_metadata_preservation": "Unknown",
        },
        "overall": {"result": "Passed", "status": "Confirmed"},
        "runtime": {"result": "NotRun", "status": "Unknown"},
        "assertion_boundary": (
            "This proves standalone rootfs composition and required file presence. "
            "It does not prove boot, xattr/SELinux preservation, G7, M6 or G11."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-out", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    report = package(args.product_out, args.work_dir, args.output)
    rendered = json.dumps(report, indent=2) + "\n"
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open("x", encoding="utf-8") as handle:
        handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
