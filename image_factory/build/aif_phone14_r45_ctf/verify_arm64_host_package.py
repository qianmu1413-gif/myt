#!/usr/bin/env python3
"""Verify an externally produced, same-source ARM64 Cuttlefish host package."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from image_factory.build.aif_phone14.collect_cnb_build_outputs import host_package_architecture
from image_factory.build.aif_phone14_r45_ctf.lane_common import (
    MANIFEST_COMMIT,
    SOURCE_REVISION,
    load_bound_context,
)
from image_factory.ctf_control.common import (
    ContractError,
    file_sha256,
    load_object,
    require_sha256,
    verify_signed_json_receipt,
)


INPUT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$")
RECEIPT_NAMES = {
    "host_package": "cvd-host_package.tar.gz",
    "receipt": "host_package_receipt.json",
    "signature": "host_package_receipt.sig",
    "public_key": "host_package_receipt.pub.pem",
}


def _utc(value: Any, field: str) -> dt.datetime:
    if not isinstance(value, str) or not value:
        raise ContractError(f"{field} must be an ISO-8601 UTC timestamp")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{field} must be an ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != dt.timedelta(0):
        raise ContractError(f"{field} must use UTC")
    return parsed.astimezone(dt.timezone.utc)


def _input_directory(root: Path, input_id: str) -> Path:
    if not INPUT_ID_RE.fullmatch(input_id):
        raise ContractError("ARM64 host-package input ID is invalid")
    expanded = root.expanduser()
    if not expanded.is_absolute() or expanded.is_symlink() or not expanded.is_dir():
        raise ContractError("ARM64 host-package input root is unavailable or unsafe")
    directory = expanded / input_id
    if directory.is_symlink() or not directory.is_dir():
        raise ContractError("ARM64 host-package input directory is unavailable or unsafe")
    return directory


def verify_host_package_input(
    *, input_root: Path, input_id: str, trust_policy_path: Path,
    repo_manifest_path: Path, context_path: Path, contract_path: Path,
    build_id: str, now: dt.datetime | None = None,
) -> tuple[Path, dict[str, Any]]:
    context = load_bound_context(context_path, contract_path=contract_path, build_id=build_id)
    trust = load_object(trust_policy_path)
    if trust.get("schema_version") != "aif.r45-arm64-host-package-trust/v1":
        raise ContractError("unsupported ARM64 host-package trust policy")
    values = trust.get("producer_public_key_sha256")
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ContractError("ARM64 host-package trust policy must contain a signer digest list")
    trusted = {require_sha256(value, "producer public key SHA-256") for value in values}
    if len(trusted) != len(values):
        raise ContractError("ARM64 host-package trust policy contains duplicate signer digests")
    if not trusted:
        raise ContractError("no ARM64 host-package producer is trusted; independent ARM64 producer remains required")

    directory = _input_directory(input_root, input_id)
    paths = {name: directory / filename for name, filename in RECEIPT_NAMES.items()}
    receipt = verify_signed_json_receipt(
        receipt_path=paths["receipt"], signature_path=paths["signature"],
        public_key_path=paths["public_key"], trusted_public_key_sha256=trusted,
    )
    required = {
        "schema_version", "result", "status", "source_revision", "manifest_commit",
        "repo_manifest_sha256", "build_contract_sha256", "build_context_sha256",
        "pipeline_commit", "build_id", "architecture", "host_package_sha256",
        "issued_at", "observed_at", "expires_at", "producer",
    }
    if set(receipt) != required:
        raise ContractError("ARM64 host-package receipt has unexpected or missing fields")
    expected = {
        "schema_version": "aif.r45-arm64-host-package-receipt/v1",
        "result": "Passed",
        "status": "Confirmed",
        "source_revision": SOURCE_REVISION,
        "manifest_commit": MANIFEST_COMMIT,
        "repo_manifest_sha256": file_sha256(repo_manifest_path),
        "build_contract_sha256": context["contract_sha256"],
        "build_context_sha256": context["build_context_sha256"],
        "pipeline_commit": context["pipeline_commit"],
        "build_id": build_id,
        "architecture": "arm64",
    }
    for field, value in expected.items():
        if receipt.get(field) != value:
            raise ContractError(f"ARM64 host-package receipt binding mismatch: {field}")
    producer = receipt.get("producer")
    if not isinstance(producer, dict) or set(producer) != {"runner_id", "runner_architecture"}:
        raise ContractError("ARM64 host-package producer identity is invalid")
    if not isinstance(producer.get("runner_id"), str) or not producer["runner_id"]:
        raise ContractError("ARM64 host-package producer runner ID is missing")
    if producer.get("runner_architecture") not in {"arm64", "aarch64"}:
        raise ContractError("ARM64 host-package producer runner architecture is invalid")

    issued = _utc(receipt.get("issued_at"), "issued_at")
    observed = _utc(receipt.get("observed_at"), "observed_at")
    expires = _utc(receipt.get("expires_at"), "expires_at")
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None or current.utcoffset() != dt.timedelta(0):
        raise ContractError("verification time must use UTC")
    if expires <= issued or expires - issued > dt.timedelta(hours=48):
        raise ContractError("ARM64 host-package receipt validity window is invalid")
    if not issued <= observed <= current <= expires:
        raise ContractError("ARM64 host-package receipt is stale or not yet valid")

    package = paths["host_package"]
    if package.is_symlink() or not package.is_file() or package.stat().st_size == 0:
        raise ContractError("ARM64 Cuttlefish host package is missing or unsafe")
    if receipt.get("host_package_sha256") != file_sha256(package):
        raise ContractError("ARM64 Cuttlefish host-package digest mismatch")
    architecture = host_package_architecture(package)
    if architecture.get("result") != "Passed" or architecture.get("architectures") != ["aarch64"]:
        raise ContractError("external Cuttlefish host package is not ARM64")
    verified = {
        "schema_version": "aif.r45-arm64-host-package-input-verification/v1",
        "input_id": input_id,
        "receipt_sha256": file_sha256(paths["receipt"]),
        "signature_sha256": file_sha256(paths["signature"]),
        "public_key_sha256": file_sha256(paths["public_key"]),
        "host_package_sha256": file_sha256(package),
        "repo_manifest_sha256": expected["repo_manifest_sha256"],
        "producer": producer,
        "architecture_report": architecture,
        "result": "Passed",
        "status": "Confirmed",
    }
    return package, verified


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-root", type=Path, required=True)
    parser.add_argument("--input-id", required=True)
    parser.add_argument("--trust-policy", type=Path, required=True)
    parser.add_argument("--repo-manifest", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    args = parser.parse_args()
    try:
        package, report = verify_host_package_input(
            input_root=args.input_root, input_id=args.input_id,
            trust_policy_path=args.trust_policy, repo_manifest_path=args.repo_manifest,
            context_path=args.context, contract_path=args.contract,
            build_id=args.build_id,
        )
    except (ContractError, OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"AIF_R45_ARM64_HOST_PACKAGE_BLOCKED: {exc}") from exc
    print(json.dumps({"result": report["result"], "path": str(package)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
