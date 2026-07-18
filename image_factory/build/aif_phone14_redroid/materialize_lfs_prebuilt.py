#!/usr/bin/env python3
"""Materialize and validate the pinned ARM64 WebView LFS prebuilt."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any, Mapping, Sequence


PROJECT_PATH = "external/chromium-webview/prebuilt/arm64"
APK_PATH = "webview.apk"
LFS_HEADER = b"version https://git-lfs.github.com/spec/v1\n"
LFS_OID = re.compile(rb"^oid sha256:([0-9a-f]{64})$", re.MULTILINE)
LFS_SIZE = re.compile(rb"^size ([0-9]+)$", re.MULTILINE)


class PrebuiltError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_apk(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "regular_file": False, "valid_apk": False}
    metadata = path.lstat()
    regular = stat.S_ISREG(metadata.st_mode)
    if regular:
        with path.open("rb") as handle:
            prefix = handle.read(1024)
    else:
        prefix = b""
    pointer = prefix.startswith(LFS_HEADER)
    result: dict[str, Any] = {
        "exists": True,
        "regular_file": regular,
        "size_bytes": metadata.st_size,
        "lfs_pointer": pointer,
        "valid_apk": False,
    }
    if pointer:
        oid = LFS_OID.search(prefix)
        size = LFS_SIZE.search(prefix)
        result["lfs_oid_sha256"] = oid.group(1).decode() if oid else None
        result["lfs_declared_size_bytes"] = int(size.group(1)) if size else None
        return result
    if not regular or metadata.st_size < 1024 * 1024 or not zipfile.is_zipfile(path):
        return result
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            bad_member = archive.testzip()
    except (OSError, zipfile.BadZipFile):
        return result
    result.update(
        {
            "android_manifest_present": "AndroidManifest.xml" in names,
            "zip_member_count": len(names),
            "zip_crc_error_member": bad_member,
            "sha256": sha256_file(path),
        }
    )
    result["valid_apk"] = (
        result["android_manifest_present"] is True and bad_member is None
    )
    return result


def run_git(repository: Path, arguments: Sequence[str]) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return completed.stdout.strip()


def run_git_streaming(
    repository: Path,
    arguments: Sequence[str],
    *,
    label: str,
    timeout_seconds: int = 20 * 60,
) -> None:
    process = subprocess.Popen(["git", "-C", str(repository), *arguments])
    deadline = time.monotonic() + timeout_seconds
    while True:
        return_code = process.poll()
        if return_code is not None:
            if return_code != 0:
                raise PrebuiltError(f"{label} failed with exit code {return_code}")
            print(f"AIF_LFS_{label}_DONE", flush=True)
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise PrebuiltError(f"{label} timed out after {timeout_seconds} seconds")
        print(
            f"AIF_LFS_{label}_HEARTBEAT remaining_seconds={int(remaining)}",
            flush=True,
        )
        time.sleep(min(30, remaining))


def select_remote(repository: Path) -> str:
    remotes = [item for item in run_git(repository, ["remote"]).splitlines() if item]
    if "lineage" in remotes:
        return "lineage"
    if "origin" in remotes:
        return "origin"
    if len(remotes) == 1:
        return remotes[0]
    raise PrebuiltError(f"cannot select the pinned LFS remote from {remotes!r}")


def expected_commit(contract: Mapping[str, Any]) -> str:
    try:
        revision = contract["source"]["projects"][PROJECT_PATH]
    except (KeyError, TypeError) as exc:
        raise PrebuiltError(f"build contract does not pin {PROJECT_PATH}") from exc
    if not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise PrebuiltError(f"invalid pinned revision for {PROJECT_PATH}")
    return revision


def materialize(
    aosp_root: Path,
    contract: Mapping[str, Any],
    *,
    repair: bool,
) -> dict[str, Any]:
    repository = aosp_root / PROJECT_PATH
    apk = repository / APK_PATH
    if not repository.is_dir():
        raise PrebuiltError(f"missing pinned project: {repository}")
    expected = expected_commit(contract)
    observed = run_git(repository, ["rev-parse", "HEAD"])
    if observed != expected:
        raise PrebuiltError(f"PIN_MISMATCH {PROJECT_PATH} {observed} {expected}")

    tracked = set(run_git(repository, ["lfs", "ls-files", "--name-only"]).splitlines())
    if APK_PATH not in tracked:
        raise PrebuiltError(f"{APK_PATH} is not tracked by Git LFS")
    before = inspect_apk(apk)
    action = "already_materialized"
    remote: str | None = None
    if not before["valid_apk"]:
        if not repair:
            raise PrebuiltError(f"{apk} is not a materialized valid APK")
        remote = select_remote(repository)
        print(
            "AIF_LFS_MATERIALIZE_START "
            f"artifact={APK_PATH} pointer={before.get('lfs_pointer')} "
            f"declared_size={before.get('lfs_declared_size_bytes')}",
            flush=True,
        )
        run_git_streaming(
            repository,
            ["lfs", "pull", f"--include={APK_PATH}", "--exclude=", remote],
            label="PULL",
        )
        run_git_streaming(
            repository,
            ["lfs", "checkout", APK_PATH],
            label="CHECKOUT",
            timeout_seconds=5 * 60,
        )
        action = "materialized_lfs_prebuilt"

    print(f"AIF_LFS_APK_CRC_START artifact={APK_PATH}", flush=True)
    after = inspect_apk(apk)
    print(
        "AIF_LFS_APK_CRC_DONE "
        f"valid={after.get('valid_apk')} size={after.get('size_bytes')} "
        f"sha256={after.get('sha256')}",
        flush=True,
    )
    if not after["valid_apk"]:
        raise PrebuiltError(f"{apk} remains invalid after LFS materialization")
    dirty = run_git(repository, ["status", "--porcelain"])
    if dirty:
        raise PrebuiltError(f"LFS materialization left a dirty project: {dirty}")
    return {
        "schema_version": "aif.redroid-lfs-prebuilt-materialization/v1",
        "project": PROJECT_PATH,
        "project_commit": observed,
        "artifact": APK_PATH,
        "action": action,
        "remote": remote,
        "before": before,
        "after": after,
        "result": "Passed",
        "status": "Confirmed",
        "assertion_boundary": (
            "This proves only that the pinned ARM64 WebView LFS object is a valid APK. "
            "It does not prove Android boot, WebView runtime behavior or application compatibility."
        ),
    }


def read_contract(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PrebuiltError(f"cannot read build contract {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PrebuiltError("build contract root must be an object")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = materialize(
        args.aosp_root.resolve(),
        read_contract(args.contract.resolve()),
        repair=args.materialize,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
