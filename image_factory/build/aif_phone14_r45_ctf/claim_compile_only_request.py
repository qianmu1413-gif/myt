#!/usr/bin/env python3
"""Consume one compile-only request ID and create its isolated build root."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path


REQUEST_RE = re.compile(r"r45co-[0-9a-f]{32}")
BUILD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{2,127}")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
SCHEMA = "aif.r45-compile-only-request-ledger/v1"


def _safe_directory(path: Path, label: str) -> Path:
    absolute = path.absolute()
    if absolute.is_symlink() or not absolute.is_dir():
        raise ValueError(f"{label} must be a real directory")
    return absolute.resolve(strict=True)


def _atomic_json(path: Path, payload: dict) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        data = (json.dumps(payload, sort_keys=True, indent=2) + "\n").encode()
        offset = 0
        while offset < len(data):
            offset += os.write(descriptor, data[offset:])
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(temporary, path)
    os.chmod(path, 0o600)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def claim(*, root: Path, request_id: str, build_id: str, pipeline_commit: str) -> dict:
    if REQUEST_RE.fullmatch(request_id) is None:
        raise ValueError("request ID must match r45co- plus 32 lowercase hex characters")
    if BUILD_RE.fullmatch(build_id) is None:
        raise ValueError("build ID contains unsafe characters")
    if COMMIT_RE.fullmatch(pipeline_commit) is None:
        raise ValueError("pipeline commit must be 40 lowercase hex characters")
    root = _safe_directory(root, "compile-only root")
    ledger = root / "consumed-requests.json"
    lock = root / "consumed-requests.lock"
    if ledger.is_symlink() or lock.is_symlink():
        raise ValueError("compile-only ledger paths cannot be symlinks")
    lock_fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        if ledger.exists():
            if not ledger.is_file():
                raise ValueError("compile-only ledger is not a regular file")
            document = json.loads(ledger.read_text(encoding="utf-8"))
        else:
            document = {"schema_version": SCHEMA, "consumed": {}}
        if document.get("schema_version") != SCHEMA or not isinstance(
            document.get("consumed"), dict
        ):
            raise ValueError("compile-only ledger is malformed")
        if request_id in document["consumed"]:
            raise ValueError("compile-only request ID was already consumed")

        builds_root = root / "builds"
        if builds_root.exists():
            if builds_root.is_symlink() or not builds_root.is_dir():
                raise ValueError("compile-only builds root must be a real directory")
        else:
            builds_root.mkdir(mode=0o700)
        build_root = builds_root / build_id
        if build_root.exists() or build_root.is_symlink():
            raise ValueError("compile-only build root already exists")
        build_root.mkdir(mode=0o700)
        claim_payload = {
            "schema_version": "aif.r45-compile-only-request-claim/v1",
            "request_id": request_id,
            "build_id": build_id,
            "pipeline_commit": pipeline_commit,
            "consumed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        document["consumed"][request_id] = claim_payload
        _atomic_json(ledger, document)
        _atomic_json(build_root / "request_claim.json", claim_payload)
        return claim_payload
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--pipeline-commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        payload = claim(
            root=args.root,
            request_id=args.request_id,
            build_id=args.build_id,
            pipeline_commit=args.pipeline_commit,
        )
        output = args.output.absolute()
        expected = (args.root.absolute() / "builds" / args.build_id / "request_claim.json").resolve()
        if output.resolve() != expected:
            raise ValueError("claim output must be the canonical build-root receipt")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"AIF_R45_COMPILE_ONLY_REQUEST_BLOCKED: {exc}") from exc
    print(json.dumps(payload, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
