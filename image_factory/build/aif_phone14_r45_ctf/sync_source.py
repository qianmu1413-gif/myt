#!/usr/bin/env python3
"""Synchronize pinned AOSP r45 with exactly two lower-concurrency retries."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import time
from pathlib import Path
from typing import Callable

from image_factory.ctf_control.common import ContractError, file_sha256, write_new_json
from image_factory.build.aif_phone14_r45_ctf.lane_common import (
    MANIFEST_COMMIT,
    SOURCE_REVISION,
    load_bound_context,
)


SYNC_JOBS = (16, 8, 4)


def _run(command: list[str], cwd: Path) -> int:
    process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL)
    while process.poll() is None:
        print(
            "AIF_R45_SYNC_HEARTBEAT "
            + dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            flush=True,
        )
        time.sleep(30)
    return int(process.returncode)


def _manifest_head(source_root: Path) -> str:
    completed = subprocess.run(
        ["git", "-C", str(source_root / ".repo/manifests"), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return completed.stdout.strip()


def sync_source(
    *, source_root: Path, context_path: Path, contract_path: Path,
    build_id: str, output_path: Path,
    runner: Callable[[list[str], Path], int] = _run,
) -> dict:
    context = load_bound_context(context_path, contract_path=contract_path, build_id=build_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    source_root = source_root.resolve()
    if source_root.is_symlink():
        raise ContractError("AOSP source root cannot be a symlink")
    source_root.mkdir(parents=True, exist_ok=True)
    if not (source_root / ".repo").exists():
        result = runner(
            [
                "repo", "init", "--partial-clone", "--clone-filter=blob:limit=10M",
                "--no-use-superproject", "-u",
                "https://android.googlesource.com/platform/manifest", "-b", SOURCE_REVISION,
            ],
            source_root,
        )
        if result != 0:
            raise ContractError("repo init failed")
    if not (source_root / ".repo/manifests").is_dir() or _manifest_head(source_root) != MANIFEST_COMMIT:
        raise ContractError("repo manifest checkout is not the pinned r45 commit")

    attempts = []
    for ordinal, jobs in enumerate(SYNC_JOBS, start=1):
        returncode = runner(
            [
                "repo", "sync", "-c", f"-j{jobs}", "--fail-fast",
                "--no-clone-bundle", "--no-tags",
            ],
            source_root,
        )
        attempts.append({"attempt": ordinal, "jobs": jobs, "returncode": returncode})
        if returncode == 0:
            break
    if attempts[-1]["returncode"] != 0:
        raise ContractError("repo sync failed after the initial attempt and two bounded retries")
    if _manifest_head(source_root) != MANIFEST_COMMIT:
        raise ContractError("repo manifest commit changed during sync")
    manifest_path = output_path.parent / "repo_manifest.xml"
    completed = subprocess.run(
        ["repo", "manifest", "-r", "-o", str(manifest_path)],
        cwd=source_root, check=False, timeout=120,
    )
    if completed.returncode != 0 or not manifest_path.is_file():
        raise ContractError("revision-locked repo manifest could not be emitted")
    report = {
        "schema_version": "aif.r45-source-sync/v1",
        "source_revision": SOURCE_REVISION,
        "manifest_commit": MANIFEST_COMMIT,
        "build_id": build_id,
        "context_sha256": file_sha256(context_path),
        "pipeline_commit": context["pipeline_commit"],
        "attempts": attempts,
        "retry_count": len(attempts) - 1,
        "repo_manifest_sha256": file_sha256(manifest_path),
        "result": "Passed",
        "status": "Confirmed",
    }
    write_new_json(output_path, report, mode=0o600)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = sync_source(
            source_root=args.source_root, context_path=args.context,
            contract_path=args.contract, build_id=args.build_id,
            output_path=args.output,
        )
    except (ContractError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"AIF_R45_SYNC_BLOCKED: {exc}") from exc
    print(json.dumps({"result": result["result"], "attempts": result["attempts"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
