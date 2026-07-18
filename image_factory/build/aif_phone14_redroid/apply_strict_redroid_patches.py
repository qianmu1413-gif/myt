#!/usr/bin/env python3
"""Apply the pinned upstream ReDroid patch set without ignoring failures."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def run(command: list[str], *, cwd: Path | None = None, input_data: bytes | None = None) -> bytes:
    return subprocess.run(
        command,
        cwd=cwd,
        input=input_data,
        check=True,
        capture_output=True,
    ).stdout


def patch_id(data: bytes) -> str:
    output = run(["git", "patch-id", "--stable"], input_data=data).decode().strip()
    if not output:
        raise ValueError("patch has no stable patch-id")
    return output.split()[0]


def recent_patch_ids(repository: Path, limit: int = 80) -> set[str]:
    commits = run(
        ["git", "log", f"-{limit}", "--format=%H"], cwd=repository
    ).decode().splitlines()
    result: set[str] = set()
    for commit in commits:
        diff = run(
            ["git", "show", "--pretty=format:", "--binary", commit], cwd=repository
        )
        if diff.strip():
            try:
                result.add(patch_id(diff))
            except ValueError:
                pass
    return result


def apply(aosp_root: Path, patch_root: Path, tag: str, execute: bool) -> dict[str, object]:
    tag_root = patch_root.resolve() / tag
    if not tag_root.is_dir():
        raise FileNotFoundError(f"pinned ReDroid patch directory is missing: {tag_root}")
    patches = sorted(tag_root.rglob("*.patch"))
    if not patches:
        raise ValueError(f"no patches found for {tag}")
    reports: list[dict[str, object]] = []
    cache: dict[Path, set[str]] = {}
    for patch in patches:
        project = patch.parent.relative_to(tag_root)
        repository = aosp_root.resolve() / project
        if not (repository / ".git").exists():
            raise FileNotFoundError(f"AOSP project is missing for patch {patch}: {repository}")
        if repository not in cache:
            status = run(["git", "status", "--porcelain"], cwd=repository).decode()
            if status.strip():
                raise ValueError(f"AOSP project has uncommitted changes: {project}")
            cache[repository] = recent_patch_ids(repository)
        data = patch.read_bytes()
        identity = patch_id(data)
        if identity in cache[repository]:
            action = "already_applied"
        elif execute:
            try:
                # CNB may require signed commits globally; these patch commits are ephemeral.
                run(
                    [
                        "git",
                        "-c",
                        "commit.gpgsign=false",
                        "am",
                        "--committer-date-is-author-date",
                        "--3way",
                        str(patch),
                    ],
                    cwd=repository,
                )
            except subprocess.CalledProcessError as error:
                subprocess.run(
                    ["git", "-c", "commit.gpgsign=false", "am", "--abort"],
                    cwd=repository,
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                stderr = (error.stderr or b"").decode(
                    "utf-8", errors="replace"
                ).strip()
                raise RuntimeError(
                    f"failed to apply {patch.relative_to(tag_root)}: "
                    f"{stderr or 'git am returned no stderr'}"
                ) from error
            cache[repository].add(identity)
            action = "applied"
        else:
            action = "would_apply"
        reports.append(
            {
                "project": project.as_posix(),
                "patch": patch.name,
                "patch_sha256": hashlib.sha256(data).hexdigest(),
                "patch_id": identity,
                "action": action,
            }
        )
    return {
        "schema_version": "aif.strict-redroid-patch-application/v1",
        "tag": tag,
        "patch_count": len(reports),
        "patches": reports,
        "result": "Passed",
        "status": "Confirmed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--patch-root", type=Path, required=True)
    parser.add_argument("--tag", default="android-14.0.0_r45")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = apply(args.aosp_root, args.patch_root, args.tag, args.apply)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
