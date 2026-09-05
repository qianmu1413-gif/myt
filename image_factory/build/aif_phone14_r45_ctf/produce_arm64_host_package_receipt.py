#!/usr/bin/env python3
"""Seal a prebuilt ARM64 Cuttlefish host package for a later r45 consumer."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path
from typing import Any

from image_factory.build.aif_phone14.collect_cnb_build_outputs import host_package_architecture
from image_factory.build.aif_phone14_r45_ctf.lane_common import MANIFEST_COMMIT, SOURCE_REVISION
from image_factory.build.aif_phone14_r45_ctf.verify_arm64_host_package import (
    PACKAGE_ARCHITECTURE,
    PRODUCER_ID_RE,
    PRODUCER_ARCHITECTURES,
    RECEIPT_NAMES,
    RECEIPT_SCHEMA,
)
from image_factory.ctf_control.common import (
    ContractError,
    file_sha256,
    load_object,
    verify_signed_json_receipt,
    write_new_json,
)


COMMIT = re.compile(r"^[0-9a-f]{40}$")


def _regular(path: Path, label: str, *, private: bool = False) -> Path:
    expanded = path.expanduser()
    if expanded.is_symlink() or not expanded.is_file() or expanded.stat().st_size == 0:
        raise ContractError(f"{label} is missing or unsafe")
    if private and stat.S_IMODE(expanded.stat().st_mode) & 0o077:
        raise ContractError(f"{label} permissions must exclude group and other")
    return expanded.resolve()


def _safe_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not PRODUCER_ID_RE.fullmatch(value):
        raise ContractError(f"{label} is invalid")
    return value


def produce_receipt(
    *, host_package: Path, repo_manifest: Path, contract_path: Path,
    pipeline_commit: str, producer_build_id: str, producer_runner_id: str,
    producer_architecture: str, private_key: Path, public_key: Path,
    output_dir: Path, validity_hours: int = 48,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    package = _regular(host_package, "host package")
    manifest = _regular(repo_manifest, "revision-locked repo manifest")
    contract_path = _regular(contract_path, "build contract")
    private_key = _regular(private_key, "producer private key", private=True)
    public_key = _regular(public_key, "producer public key")
    if not COMMIT.fullmatch(pipeline_commit):
        raise ContractError("pipeline commit must be a lowercase 40-hex Git commit")
    _safe_id(producer_build_id, "producer build ID")
    _safe_id(producer_runner_id, "producer runner ID")
    if producer_architecture not in PRODUCER_ARCHITECTURES:
        raise ContractError("producer runner architecture is unsupported")
    if not isinstance(validity_hours, int) or not 1 <= validity_hours <= 48:
        raise ContractError("receipt validity must be between 1 and 48 hours")

    contract = load_object(contract_path)
    source = contract.get("source")
    if not isinstance(source, dict) or (
        source.get("revision") != SOURCE_REVISION
        or source.get("manifest_commit") != MANIFEST_COMMIT
    ):
        raise ContractError("build contract is not pinned to the required r45 manifest")
    try:
        architecture = host_package_architecture(package)
    except (OSError, tarfile.TarError) as exc:
        raise ContractError("host package cannot be inspected") from exc
    if architecture.get("result") != "Passed" or architecture.get("architectures") != ["aarch64"]:
        raise ContractError("host package key executables are not AArch64")

    issued = now or dt.datetime.now(dt.timezone.utc)
    if issued.tzinfo is None or issued.utcoffset() != dt.timedelta(0):
        raise ContractError("receipt time must use UTC")
    issued = issued.astimezone(dt.timezone.utc)
    rendered_time = issued.isoformat().replace("+00:00", "Z")
    receipt = {
        "schema_version": RECEIPT_SCHEMA,
        "result": "Passed",
        "status": "Confirmed",
        "source_revision": SOURCE_REVISION,
        "manifest_commit": MANIFEST_COMMIT,
        "repo_manifest_sha256": file_sha256(manifest),
        "build_contract_sha256": file_sha256(contract_path),
        "pipeline_commit": pipeline_commit,
        "package_architecture": PACKAGE_ARCHITECTURE,
        "host_package_sha256": file_sha256(package),
        "issued_at": rendered_time,
        "observed_at": rendered_time,
        "expires_at": (issued + dt.timedelta(hours=validity_hours)).isoformat().replace("+00:00", "Z"),
        "producer": {
            "build_id": producer_build_id,
            "runner_id": producer_runner_id,
            "runner_architecture": producer_architecture,
        },
    }

    output = output_dir.expanduser()
    if not output.is_absolute() or output.is_symlink() or output.exists():
        raise ContractError("output directory already exists or is unsafe")
    if output.parent.is_symlink() or not output.parent.is_dir():
        raise ContractError("output directory parent is missing or unsafe")
    output.mkdir(mode=0o700)
    package_output = output / RECEIPT_NAMES["host_package"]
    shutil.copyfile(package, package_output)
    os.chmod(package_output, 0o600)
    if file_sha256(package_output) != receipt["host_package_sha256"]:
        raise ContractError("copied host-package digest mismatch")
    receipt_output = output / RECEIPT_NAMES["receipt"]
    signature_output = output / RECEIPT_NAMES["signature"]
    public_output = output / RECEIPT_NAMES["public_key"]
    write_new_json(receipt_output, receipt, mode=0o600)
    completed = subprocess.run(
        [
            "openssl", "dgst", "-sha256", "-sign", str(private_key),
            "-out", str(signature_output), str(receipt_output),
        ],
        check=False, capture_output=True, text=True, timeout=20,
    )
    if completed.returncode != 0 or not signature_output.is_file() or signature_output.stat().st_size == 0:
        raise ContractError("host-package receipt signing failed")
    shutil.copyfile(public_key, public_output)
    verify_signed_json_receipt(
        receipt_path=receipt_output,
        signature_path=signature_output,
        public_key_path=public_output,
        trusted_public_key_sha256={file_sha256(public_output)},
    )
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-package", type=Path, required=True)
    parser.add_argument("--repo-manifest", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--pipeline-commit", required=True)
    parser.add_argument("--producer-build-id", required=True)
    parser.add_argument("--producer-runner-id", required=True)
    parser.add_argument("--producer-architecture", choices=sorted(PRODUCER_ARCHITECTURES), required=True)
    parser.add_argument("--private-key", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--validity-hours", type=int, default=48)
    args = parser.parse_args()
    try:
        receipt = produce_receipt(
            host_package=args.host_package,
            repo_manifest=args.repo_manifest,
            contract_path=args.contract,
            pipeline_commit=args.pipeline_commit,
            producer_build_id=args.producer_build_id,
            producer_runner_id=args.producer_runner_id,
            producer_architecture=args.producer_architecture,
            private_key=args.private_key,
            public_key=args.public_key,
            output_dir=args.output_dir,
            validity_hours=args.validity_hours,
        )
    except (ContractError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"AIF_R45_HOST_PACKAGE_RECEIPT_BLOCKED: {exc}") from exc
    print(json.dumps({"result": receipt["result"], "output_dir": str(args.output_dir)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
