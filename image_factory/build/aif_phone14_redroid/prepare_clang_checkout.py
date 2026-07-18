#!/usr/bin/env python3
"""Prepare one contract-pinned checkout after an exact interrupted repo sync."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


SCHEMA_VERSION = "aif.redroid-clang-checkout-recovery/v2"


def git(checkout: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ["git", "-C", str(checkout), *args], stderr=subprocess.STDOUT
    )


def porcelain(checkout: Path) -> bytes:
    return git(checkout, "status", "--porcelain=v1", "-z", "--untracked-files=all")


def deletion_counts(status: bytes) -> dict[str, int]:
    entries = status.split(b"\0")
    if entries[-1] != b"":
        raise ValueError("porcelain status is not NUL terminated")
    entries.pop()
    if not entries:
        raise ValueError("interrupted checkout has no deleted files")
    allowed = {b"D ": "index", b" D": "worktree"}
    invalid = [entry[:80] for entry in entries if entry[:2] not in allowed]
    if invalid:
        raise ValueError(
            "refusing Clang recovery: status contains changes other than "
            f"pure tracked deletions: {invalid[:3]!r}"
        )
    if any(len(entry) <= 3 or entry[2:3] != b" " for entry in entries):
        raise ValueError("porcelain status contains an empty path")
    counts = {"index": 0, "worktree": 0}
    for entry in entries:
        counts[allowed[entry[:2]]] += 1
    return counts


def prepare(
    checkout: Path,
    expected_head: str,
    interrupted_head: str,
    deletion_list_output: Path,
    project: str = "prebuilts/clang/host/linux-x86",
) -> dict[str, object]:
    if checkout.is_symlink():
        raise ValueError(f"Clang checkout root must not be a symlink: {checkout}")
    checkout = checkout.resolve()
    if not checkout.exists():
        return {
            "schema_version": SCHEMA_VERSION,
            "project": project,
            "action": "sync_missing_checkout",
            "expected_commit": expected_head,
            "pre_recovery_head": "unavailable",
            "result": "Prepared",
            "status": "Confirmed",
        }
    if not checkout.is_dir():
        raise ValueError(f"Clang checkout is not a directory: {checkout}")

    top_level = Path(
        git(checkout, "rev-parse", "--show-toplevel").decode().strip()
    ).resolve()
    if top_level != checkout:
        raise ValueError(f"Clang Git top-level mismatch: {top_level} != {checkout}")

    observed_head = git(checkout, "rev-parse", "HEAD").decode().strip()
    status = porcelain(checkout)
    git_dir = Path(
        git(checkout, "rev-parse", "--absolute-git-dir").decode().strip()
    ).resolve()
    index_lock = git_dir / "index.lock"
    index_lock_present = index_lock.exists() or index_lock.is_symlink()

    if observed_head == expected_head and not status and not index_lock_present:
        return {
            "schema_version": SCHEMA_VERSION,
            "project": project,
            "action": "already_healthy",
            "expected_commit": expected_head,
            "pre_recovery_head": observed_head,
            "result": "Passed",
            "status": "Confirmed",
        }

    if observed_head != interrupted_head:
        raise ValueError(
            "refusing Clang recovery from unexpected HEAD: "
            f"{observed_head} != {interrupted_head}"
        )
    if not index_lock.is_file() or index_lock.is_symlink():
        raise ValueError("known interrupted Clang checkout has no regular index.lock")

    deleted = deletion_counts(status)
    deletion_list_output.parent.mkdir(parents=True, exist_ok=True)
    with deletion_list_output.open("xb") as handle:
        handle.write(status)
    status_sha256 = hashlib.sha256(status).hexdigest()
    lock_bytes = index_lock.read_bytes()
    lock_sha256 = hashlib.sha256(lock_bytes).hexdigest()

    index_lock.unlink()
    subprocess.run(
        ["git", "-C", str(checkout), "reset", "--hard", interrupted_head],
        check=True,
    )
    if git(checkout, "rev-parse", "HEAD").decode().strip() != interrupted_head:
        raise RuntimeError("Clang reset changed the known interrupted HEAD")
    if porcelain(checkout):
        raise RuntimeError("Clang checkout is still dirty after exact reset")

    return {
        "schema_version": SCHEMA_VERSION,
        "project": project,
        "action": "reset_known_interrupted_checkout_then_sync",
        "expected_commit": expected_head,
        "pre_recovery_head": observed_head,
        "required_interrupted_head": interrupted_head,
        "deleted_entry_count": sum(deleted.values()),
        "deletion_status_counts": deleted,
        "deletion_list_sha256": status_sha256,
        "index_lock_sha256": lock_sha256,
        "index_lock_size": len(lock_bytes),
        "reset_commit": interrupted_head,
        "force_sync_required": True,
        "result": "Prepared",
        "status": "Confirmed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--expected-head", required=True)
    parser.add_argument("--interrupted-head", required=True)
    parser.add_argument("--deletion-list-output", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = prepare(
        args.checkout,
        args.expected_head,
        args.interrupted_head,
        args.deletion_list_output,
        args.project,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
