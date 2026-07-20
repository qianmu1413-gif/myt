#!/usr/bin/env python3
"""Validate and atomically claim a fresh CNB build volume and OUT cache."""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import re
import stat
import sys
from pathlib import Path


SCHEMA_VERSION = "aif.redroid-empty-build-volume/v1"
CLAIMED_SCHEMA_VERSION = "aif.redroid-claimed-build-volume/v1"
LOCK_NAME = "aif-phone14-redroid-r45"
BUILD_ID = re.compile(r"^cnb-[a-z0-9]+-[a-z0-9]+$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SOURCE_SEAL = re.compile(r"^[0-9a-f]{64}$")
FRESH_OUT_NAME = re.compile(
    r"^android-14\.0\.0_r45-redroid-r48-fresh-[0-9a-f]{12}$"
)
RENAME_NOREPLACE = 1
DARWIN_RENAME_EXCL = 0x00000004


def _decode_mount_field(value: str) -> str:
    for encoded, decoded in (
        (r"\040", " "),
        (r"\011", "\t"),
        (r"\012", "\n"),
        (r"\134", "\\"),
    ):
        value = value.replace(encoded, decoded)
    return value


def _mount_options(mountinfo: str, root: Path) -> list[str]:
    matches: list[list[str]] = []
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) < 7:
            continue
        if _decode_mount_field(fields[4]) == str(root):
            matches.append(fields[5].split(","))
    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one mountinfo entry for {root}, observed {len(matches)}"
        )
    options = matches[0]
    if "rw" not in options or "ro" in options:
        raise ValueError(f"build volume is not mounted read-write: {root}")
    return sorted(options)


def _open_validated_empty_volume(
    root: Path,
    *,
    mountinfo: str | None = None,
    statvfs_flags: int | None = None,
) -> tuple[int, dict[str, object]]:
    if not root.is_absolute():
        raise ValueError("build volume path must be absolute")
    metadata = os.lstat(root)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"build volume root must be a real directory: {root}")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(root, flags)
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != (metadata.st_dev, metadata.st_ino):
            raise ValueError("build volume root changed during validation")
        first_entries = sorted(os.listdir(descriptor))
        observed_statvfs_flags = (
            os.fstatvfs(descriptor).f_flag
            if statvfs_flags is None
            else statvfs_flags
        )
        second_entries = sorted(os.listdir(descriptor))
        if first_entries != second_entries:
            raise ValueError("build volume contents changed during validation")
        if first_entries:
            raise ValueError(
                "fresh initialization requires a completely empty build volume: "
                + ", ".join(first_entries)
            )
        if observed_statvfs_flags & os.ST_RDONLY:
            raise ValueError(f"build volume is read-only according to statvfs: {root}")

        if mountinfo is None:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
        options = _mount_options(mountinfo, root)
        report: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "root": str(root),
            "initial_entries": [],
            "mount_options": options,
            "statvfs_read_only": False,
            "result": "Passed",
            "status": "Confirmed",
            "assertion_boundary": (
                "This proves only that the selected build volume was empty and writable "
                "before this pipeline acquired its owner lock."
            ),
        }
        return descriptor, report
    except Exception:
        os.close(descriptor)
        raise


def validate_empty_volume(
    root: Path,
    *,
    mountinfo: str | None = None,
    statvfs_flags: int | None = None,
) -> dict[str, object]:
    descriptor, report = _open_validated_empty_volume(
        root,
        mountinfo=mountinfo,
        statvfs_flags=statvfs_flags,
    )
    os.close(descriptor)
    return report


def _open_directory(parent_fd: int, name: str) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as error:
        raise ValueError(f"claimed build volume has an unsafe directory: {name}") from error


def _read_owner(parent_fd: int, name: str, expected: str) -> str:
    metadata = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if (
        not stat.S_ISREG(metadata.st_mode)
        or stat.S_IMODE(metadata.st_mode) != 0o444
        or metadata.st_nlink != 1
        or metadata.st_size > 128
    ):
        raise ValueError(f"claimed build volume has an unsafe owner file: {name}")
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(name, flags, dir_fd=parent_fd)
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or stat.S_IMODE(opened.st_mode) != 0o444
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino)
            != (metadata.st_dev, metadata.st_ino)
        ):
            raise ValueError(f"claimed build volume owner changed: {name}")
        payload = os.read(descriptor, 129).decode("ascii")
    finally:
        os.close(descriptor)
    if payload != expected + "\n":
        raise ValueError(f"claimed build volume owner mismatch: {name}")
    return expected


def _create_owner(parent_fd: int, name: str, content: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(name, flags, 0o444, dir_fd=parent_fd)
    try:
        payload = (content + "\n").encode("ascii")
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            view = view[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _rename_directory_noreplace(
    source_parent_fd: int,
    source_name: str,
    destination_parent_fd: int,
    destination_name: str,
) -> None:
    """Atomically publish a directory without replacing an existing target."""
    libc = ctypes.CDLL(None, use_errno=True)
    source = os.fsencode(source_name)
    destination = os.fsencode(destination_name)
    if sys.platform.startswith("linux"):
        renameat2 = getattr(libc, "renameat2", None)
        if renameat2 is not None:
            renameat2.argtypes = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            )
            renameat2.restype = ctypes.c_int
            result = renameat2(
                source_parent_fd,
                source,
                destination_parent_fd,
                destination,
                RENAME_NOREPLACE,
            )
        else:
            syscall_number = {"x86_64": 316, "aarch64": 276}.get(os.uname().machine)
            if syscall_number is None:
                raise OSError(errno.ENOTSUP, "renameat2 is unavailable")
            libc.syscall.restype = ctypes.c_long
            result = libc.syscall(
                syscall_number,
                source_parent_fd,
                source,
                destination_parent_fd,
                destination,
                RENAME_NOREPLACE,
            )
    elif sys.platform == "darwin":
        renameatx_np = libc.renameatx_np
        renameatx_np.argtypes = (
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        )
        renameatx_np.restype = ctypes.c_int
        result = renameatx_np(
            source_parent_fd,
            source,
            destination_parent_fd,
            destination,
            DARWIN_RENAME_EXCL,
        )
    else:
        raise OSError(errno.ENOTSUP, "atomic no-replace rename is unsupported")
    if result != 0:
        error_number = ctypes.get_errno()
        if error_number == errno.EEXIST:
            raise FileExistsError(
                error_number,
                "refusing to replace an existing claimed directory",
                destination_name,
            )
        raise OSError(error_number, os.strerror(error_number), destination_name)


def _remove_staging_directory(
    parent_fd: int, name: str, allowed_files: set[str]
) -> bool:
    """Remove only a staging directory containing our safe regular files."""
    try:
        staging_fd = _open_directory(parent_fd, name)
    except (FileNotFoundError, ValueError):
        return False
    try:
        entries = sorted(os.listdir(staging_fd))
        if not set(entries).issubset(allowed_files):
            return False
        for entry in entries:
            metadata = os.stat(entry, dir_fd=staging_fd, follow_symlinks=False)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or stat.S_IMODE(metadata.st_mode) != 0o444
                or metadata.st_nlink != 1
            ):
                return False
        for entry in entries:
            os.unlink(entry, dir_fd=staging_fd)
    finally:
        os.close(staging_fd)
    os.rmdir(name, dir_fd=parent_fd)
    return True


def _verify_owner_lock(root_fd: int, build_id: str, commit: str) -> None:
    locks_fd = _open_directory(root_fd, "locks")
    try:
        lock_fd = _open_directory(locks_fd, LOCK_NAME)
        try:
            if sorted(os.listdir(lock_fd)) != ["build_id", "commit"]:
                raise ValueError("build volume owner lock has an invalid shape")
            _read_owner(lock_fd, "build_id", build_id)
            _read_owner(lock_fd, "commit", commit)
        finally:
            os.close(lock_fd)
    finally:
        os.close(locks_fd)


def validate_claimed_volume(
    root: Path,
    *,
    build_id: str,
    commit: str,
    mountinfo: str | None = None,
    statvfs_flags: int | None = None,
) -> dict[str, object]:
    if not root.is_absolute():
        raise ValueError("build volume path must be absolute")
    if not BUILD_ID.fullmatch(build_id):
        raise ValueError("invalid claimed build ID")
    if not COMMIT.fullmatch(commit):
        raise ValueError("invalid claimed pipeline commit")
    metadata = os.lstat(root)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"build volume root must be a real directory: {root}")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    root_fd = os.open(root, flags)
    try:
        opened = os.fstat(root_fd)
        if (opened.st_dev, opened.st_ino) != (metadata.st_dev, metadata.st_ino):
            raise ValueError("build volume root changed during claim validation")
        if sorted(os.listdir(root_fd)) != ["locks"]:
            raise ValueError("claimed build volume contains entries outside the owner lock")
        locks_fd = _open_directory(root_fd, "locks")
        try:
            if sorted(os.listdir(locks_fd)) != [LOCK_NAME]:
                raise ValueError("claimed build volume contains an unexpected lock")
            lock_fd = _open_directory(locks_fd, LOCK_NAME)
            try:
                if sorted(os.listdir(lock_fd)) != ["build_id", "commit"]:
                    raise ValueError("claimed build volume owner lock has an invalid shape")
                observed_build = _read_owner(lock_fd, "build_id", build_id)
                observed_commit = _read_owner(lock_fd, "commit", commit)
            finally:
                os.close(lock_fd)
        finally:
            os.close(locks_fd)
        observed_statvfs_flags = (
            os.fstatvfs(root_fd).f_flag
            if statvfs_flags is None
            else statvfs_flags
        )
    finally:
        os.close(root_fd)
    if observed_statvfs_flags & os.ST_RDONLY:
        raise ValueError(f"claimed build volume is read-only: {root}")
    if mountinfo is None:
        mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    options = _mount_options(mountinfo, root)
    return {
        "schema_version": CLAIMED_SCHEMA_VERSION,
        "root": str(root),
        "mount_options": options,
        "build_id": observed_build,
        "pipeline_commit": observed_commit,
        "top_level_entries": ["locks"],
        "result": "Passed",
        "status": "Confirmed",
        "assertion_boundary": (
            "This proves that the previously empty build volume was claimed only "
            "by this pipeline owner lock before source or OUT directories were created."
        ),
    }


def claim_empty_volume(
    root: Path,
    *,
    build_id: str,
    commit: str,
    mountinfo: str | None = None,
    statvfs_flags: int | None = None,
) -> dict[str, object]:
    if not BUILD_ID.fullmatch(build_id):
        raise ValueError("invalid claimed build ID")
    if not COMMIT.fullmatch(commit):
        raise ValueError("invalid claimed pipeline commit")
    root_fd, empty = _open_validated_empty_volume(
        root,
        mountinfo=mountinfo,
        statvfs_flags=statvfs_flags,
    )
    uncertain_fsync: tuple[str, OSError] | None = None
    try:
        if os.listdir(root_fd):
            raise ValueError("build volume changed before its owner lock was created")
        os.mkdir("locks", mode=0o755, dir_fd=root_fd)
        locks_fd = _open_directory(root_fd, "locks")
        staging_name = f".{LOCK_NAME}.claiming-{build_id}"
        staging_created = False
        try:
            if os.listdir(locks_fd):
                raise ValueError("build volume lock parent was not empty after creation")
            os.mkdir(staging_name, mode=0o755, dir_fd=locks_fd)
            staging_created = True
            lock_fd = _open_directory(locks_fd, staging_name)
            try:
                _create_owner(lock_fd, "build_id", build_id)
                _create_owner(lock_fd, "commit", commit)
                if sorted(os.listdir(lock_fd)) != ["build_id", "commit"]:
                    raise ValueError("build volume owner staging lock has an invalid shape")
                _read_owner(lock_fd, "build_id", build_id)
                _read_owner(lock_fd, "commit", commit)
                os.fsync(lock_fd)
            finally:
                os.close(lock_fd)
            _rename_directory_noreplace(
                locks_fd,
                staging_name,
                locks_fd,
                LOCK_NAME,
            )
            staging_created = False
            if sorted(os.listdir(locks_fd)) != [LOCK_NAME]:
                raise ValueError("build volume lock parent contains an unexpected entry")
            try:
                os.fsync(locks_fd)
            except OSError as error:
                uncertain_fsync = ("owner_lock_parent", error)
        except Exception:
            if staging_created:
                _remove_staging_directory(
                    locks_fd, staging_name, {"build_id", "commit"}
                )
            if not os.listdir(locks_fd):
                os.rmdir("locks", dir_fd=root_fd)
            raise
        finally:
            os.close(locks_fd)
        if sorted(os.listdir(root_fd)) != ["locks"]:
            raise ValueError("claimed build volume contains an unexpected entry")
        _verify_owner_lock(root_fd, build_id, commit)
        if os.fstatvfs(root_fd).f_flag & os.ST_RDONLY:
            raise ValueError(f"claimed build volume is read-only: {root}")
        if uncertain_fsync is None:
            try:
                os.fsync(root_fd)
            except OSError as error:
                uncertain_fsync = ("build_volume_root", error)
        claim_result = "Passed" if uncertain_fsync is None else "Blocked"
        claimed: dict[str, object] = {
            "schema_version": CLAIMED_SCHEMA_VERSION,
            "root": str(root),
            "mount_options": empty["mount_options"],
            "build_id": build_id,
            "pipeline_commit": commit,
            "top_level_entries": ["locks"],
            "result": claim_result,
            "status": "Confirmed",
            "assertion_boundary": (
                "This proves that the previously empty build volume was claimed only "
                "by this pipeline owner lock before source or OUT directories were created."
            ),
        }
        if uncertain_fsync is not None:
            boundary, error = uncertain_fsync
            claimed.update(
                {
                    "commit_state": "uncertain_after_atomic_publish",
                    "failed_durability_boundary": boundary,
                    "errno": error.errno,
                    "recovery_required": True,
                }
            )
    finally:
        os.close(root_fd)
    return {
        "schema_version": "aif.redroid-fresh-volume-claim/v1",
        "empty_validation": empty,
        "claim_validation": claimed,
        "result": claimed["result"],
        "status": "Confirmed",
    }


def initialize_fresh_out(
    root: Path,
    *,
    out_cache: Path,
    source_seal: str,
    build_id: str,
    commit: str,
) -> dict[str, object]:
    if not root.is_absolute() or not out_cache.is_absolute():
        raise ValueError("fresh OUT paths must be absolute")
    if not SOURCE_SEAL.fullmatch(source_seal):
        raise ValueError("invalid source seal")
    if not BUILD_ID.fullmatch(build_id) or not COMMIT.fullmatch(commit):
        raise ValueError("invalid fresh OUT owner")
    expected_parent = root / "out"
    if (
        out_cache.parent != expected_parent
        or not FRESH_OUT_NAME.fullmatch(out_cache.name)
        or not out_cache.name.endswith(commit[:12])
    ):
        raise ValueError("fresh OUT path is outside the reviewed scope")
    metadata = os.lstat(root)
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"build volume root must be a real directory: {root}")
    root_fd = os.open(
        root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    )
    uncertain_fsync: tuple[str, OSError] | None = None
    try:
        opened = os.fstat(root_fd)
        if (opened.st_dev, opened.st_ino) != (metadata.st_dev, metadata.st_ino):
            raise ValueError("build volume root changed during OUT initialization")
        _verify_owner_lock(root_fd, build_id, commit)
        try:
            os.stat("out", dir_fd=root_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError("fresh OUT parent already exists")
        os.mkdir("out", mode=0o755, dir_fd=root_fd)
        out_fd = _open_directory(root_fd, "out")
        staging_name = f".{out_cache.name}.initializing-{build_id}"
        staging_created = False
        try:
            if os.listdir(out_fd):
                raise ValueError("fresh OUT parent was not empty after creation")
            os.mkdir(staging_name, mode=0o755, dir_fd=out_fd)
            staging_created = True
            cache_fd = _open_directory(out_fd, staging_name)
            try:
                if os.listdir(cache_fd):
                    raise ValueError("fresh OUT cache was not empty after creation")
                _create_owner(cache_fd, ".aif_source_seal", source_seal)
                if _read_owner(
                    cache_fd, ".aif_source_seal", source_seal
                ) != source_seal:
                    raise ValueError("fresh OUT seal verification failed")
                if sorted(os.listdir(cache_fd)) != [".aif_source_seal"]:
                    raise ValueError("fresh OUT cache changed during initialization")
                os.fsync(cache_fd)
            finally:
                os.close(cache_fd)
            _rename_directory_noreplace(
                out_fd,
                staging_name,
                out_fd,
                out_cache.name,
            )
            staging_created = False
            if sorted(os.listdir(out_fd)) != [out_cache.name]:
                raise ValueError("fresh OUT parent contains an unexpected entry")
            try:
                os.fsync(out_fd)
            except OSError as error:
                uncertain_fsync = ("out_parent", error)
        except Exception:
            if staging_created:
                _remove_staging_directory(
                    out_fd, staging_name, {".aif_source_seal"}
                )
            if not os.listdir(out_fd):
                os.rmdir("out", dir_fd=root_fd)
            raise
        finally:
            os.close(out_fd)
        if uncertain_fsync is None:
            try:
                os.fsync(root_fd)
            except OSError as error:
                uncertain_fsync = ("build_volume_root", error)
    finally:
        os.close(root_fd)
    report: dict[str, object] = {
        "schema_version": "aif.redroid-fresh-out-initialization/v1",
        "build_id": build_id,
        "pipeline_commit": commit,
        "source_seal_sha256": source_seal,
        "out_cache": str(out_cache),
        "result": "Passed" if uncertain_fsync is None else "Blocked",
        "status": "Confirmed",
    }
    if uncertain_fsync is not None:
        boundary, error = uncertain_fsync
        report.update(
            {
                "commit_state": "uncertain_after_atomic_publish",
                "failed_durability_boundary": boundary,
                "errno": error.errno,
                "recovery_required": True,
                "assertion_boundary": (
                    "The complete OUT directory is visible, but its durability could not "
                    "be confirmed. The volume must be audited before reuse."
                ),
            }
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--claimed-build-id")
    parser.add_argument("--claimed-commit")
    parser.add_argument("--claim-build-id")
    parser.add_argument("--claim-commit")
    parser.add_argument("--initialize-out-cache", type=Path)
    parser.add_argument("--source-seal")
    parser.add_argument("--owner-build-id")
    parser.add_argument("--owner-commit")
    args = parser.parse_args()
    if bool(args.claimed_build_id) != bool(args.claimed_commit):
        parser.error("--claimed-build-id and --claimed-commit must be provided together")
    if bool(args.claim_build_id) != bool(args.claim_commit):
        parser.error("--claim-build-id and --claim-commit must be provided together")
    initialize_values = (
        args.initialize_out_cache,
        args.source_seal,
        args.owner_build_id,
        args.owner_commit,
    )
    if any(initialize_values) and not all(initialize_values):
        parser.error("fresh OUT initialization arguments must be provided together")
    selected_modes = sum(
        (bool(args.claimed_build_id), bool(args.claim_build_id), all(initialize_values))
    )
    if selected_modes > 1:
        parser.error("select exactly one build volume operation")
    if all(initialize_values):
        report = initialize_fresh_out(
            args.root,
            out_cache=args.initialize_out_cache,
            source_seal=args.source_seal,
            build_id=args.owner_build_id,
            commit=args.owner_commit,
        )
    elif args.claim_build_id:
        report = claim_empty_volume(
            args.root,
            build_id=args.claim_build_id,
            commit=args.claim_commit,
        )
    elif args.claimed_build_id:
        report = validate_claimed_volume(
            args.root,
            build_id=args.claimed_build_id,
            commit=args.claimed_commit,
        )
    else:
        report = validate_empty_volume(args.root)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
