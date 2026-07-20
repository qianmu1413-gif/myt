#!/usr/bin/env python3
"""Remove only obsolete environment HAL files from a ReDroid PRODUCT_OUT."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


EXPECTED_PRODUCT = "aif_phone14_redroid"
ALLOWED_RELATIVE_PATHS = (
    "vendor/bin/hw/android.hardware.health-service.example",
    "vendor/bin/hw/android.hardware.power-service.example",
    "vendor/bin/hw/android.hardware.thermal@2.0-service.mock",
    "vendor/etc/init/android.hardware.health-service.example.rc",
    "vendor/etc/init/android.hardware.power-service.example.rc",
    "vendor/etc/init/power-default.rc",
    "vendor/etc/init/android.hardware.thermal@2.0-service.rc",
    "vendor/etc/vintf/manifest/android.hardware.health-service.example.xml",
    "vendor/etc/vintf/manifest/android.hardware.power.xml",
    "vendor/etc/vintf/manifest/power-default.xml",
    "vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.xml",
)


@dataclass
class InspectedFile:
    relative_path: str
    parent_fd: int | None
    basename: str
    before: dict[str, object]

    def close(self) -> None:
        if self.parent_fd is not None:
            os.close(self.parent_fd)
            self.parent_fd = None


def validate_relative_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or value not in ALLOWED_RELATIVE_PATHS:
        raise ValueError(f"path is outside the stale Power allowlist: {value}")
    if not path.parts or any(part in ("", ".") for part in path.parts):
        raise ValueError(f"invalid stale Power relative path: {value}")
    return path


def validate_product_out(product_out: Path) -> Path:
    if product_out.is_symlink():
        raise ValueError(f"PRODUCT_OUT must not be a symlink: {product_out}")
    if not product_out.is_dir():
        raise ValueError(f"PRODUCT_OUT is not a directory: {product_out}")
    root = product_out.resolve(strict=True)
    if root == Path(root.anchor) or root.name != EXPECTED_PRODUCT:
        raise ValueError(f"unexpected PRODUCT_OUT scope: {root}")
    return root


def sha256_fd(fd: int) -> str:
    digest = hashlib.sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
    return digest.hexdigest()


def open_parent(root_fd: int, parts: tuple[str, ...]) -> int | None:
    current = os.dup(root_fd)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        for part in parts:
            try:
                child = os.open(part, flags, dir_fd=current)
            except FileNotFoundError:
                os.close(current)
                return None
            except OSError as error:
                raise ValueError(
                    f"non-directory or symlink inside PRODUCT_OUT scope: {part}"
                ) from error
            os.close(current)
            current = child
        return current
    except Exception:
        if current >= 0:
            os.close(current)
        raise


def inspect_file(root_fd: int, relative: str) -> InspectedFile:
    path = validate_relative_path(relative)
    parent_fd = open_parent(root_fd, path.parts[:-1])
    basename = path.parts[-1]
    if parent_fd is None:
        return InspectedFile(
            relative,
            None,
            basename,
            {"state": "absent", "type": "absent"},
        )
    try:
        try:
            metadata = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            os.close(parent_fd)
            return InspectedFile(
                relative,
                None,
                basename,
                {"state": "absent", "type": "absent"},
            )
        if not stat.S_ISREG(metadata.st_mode):
            kind = "symlink" if stat.S_ISLNK(metadata.st_mode) else "non_regular"
            raise ValueError(f"refusing stale Power {kind}: {relative}")
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
        file_fd = os.open(basename, flags, dir_fd=parent_fd)
        try:
            opened = os.fstat(file_fd)
            if not stat.S_ISREG(opened.st_mode) or (
                opened.st_dev,
                opened.st_ino,
            ) != (metadata.st_dev, metadata.st_ino):
                raise ValueError(f"stale Power file changed during inspection: {relative}")
            before = {
                "state": "present",
                "type": "regular_file",
                "size_bytes": opened.st_size,
                "sha256": sha256_fd(file_fd),
            }
        finally:
            os.close(file_fd)
        return InspectedFile(relative, parent_fd, basename, before)
    except Exception:
        os.close(parent_fd)
        raise


def atomic_write_json(output: Path, report: dict[str, object]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"refusing to overwrite cleanup evidence: {output}")
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{output.name}.", dir=output.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, output)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def clean(product_out: Path, output: Path) -> dict[str, object]:
    root = validate_product_out(product_out)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"refusing to overwrite cleanup evidence: {output}")

    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
    inspected: list[InspectedFile] = []
    try:
        for relative in ALLOWED_RELATIVE_PATHS:
            inspected.append(inspect_file(root_fd, relative))

        files: list[dict[str, object]] = []
        for item in inspected:
            if item.parent_fd is None:
                files.append(
                    {
                        "path": item.relative_path,
                        "before": item.before,
                        "action": "absent_before",
                        "after": {"state": "absent", "type": "absent"},
                    }
                )
                continue
            os.unlink(item.basename, dir_fd=item.parent_fd)
            try:
                os.stat(item.basename, dir_fd=item.parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise RuntimeError(f"stale Power file remains after unlink: {item.relative_path}")
            files.append(
                {
                    "path": item.relative_path,
                    "before": item.before,
                    "action": "removed",
                    "after": {"state": "absent", "type": "absent"},
                }
            )
    finally:
        os.close(root_fd)
        for item in inspected:
            item.close()

    report: dict[str, object] = {
        "schema_version": "aif.redroid-stale-power-product-out-cleanup/v1",
        "product_out": str(root),
        "allowed_relative_paths": list(ALLOWED_RELATIVE_PATHS),
        "files": files,
        "removed_count": sum(item["action"] == "removed" for item in files),
        "absent_before_count": sum(
            item["action"] == "absent_before" for item in files
        ),
        "result": "Passed",
        "status": "Confirmed",
    }
    atomic_write_json(output, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-out", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = clean(args.product_out, args.output)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
