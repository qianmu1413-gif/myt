#!/usr/bin/env python3
"""Collect one unsigned/test-key r45 compile result without promoting it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path


IMAGE_NAMES = (
    "boot.img",
    "init_boot.img",
    "vendor_boot.img",
    "vbmeta.img",
    "vbmeta_system.img",
    "vbmeta_vendor_dlkm.img",
    "super.img",
    "system.img",
    "system_ext.img",
    "product.img",
    "vendor.img",
    "odm.img",
    "vendor_dlkm.img",
    "userdata.img",
)

EVIDENCE_NAMES = (
    "request_claim.json",
    "builder_preflight.json",
    "repo_manifest.xml",
    "device_tree_stage.json",
    "modem_source_patch.json",
    "carrier_source_audit.json",
    "build_execution.json",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_digest = sha256(source)
    with source.open("rb") as reader, destination.open("xb") as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)
        writer.flush()
        os.fsync(writer.fileno())
    if sha256(destination) != source_digest:
        raise ValueError(f"copied output digest changed: {source}")


def _inside(path: Path, root: Path, label: str) -> Path:
    if path.is_symlink():
        raise ValueError(f"{label} cannot be a symlink")
    resolved = path.resolve(strict=path.exists())
    if not resolved.is_relative_to(root):
        raise ValueError(f"{label} escapes the isolated build root")
    return resolved


def _regular_nonempty(path: Path, label: str) -> Path:
    if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
        raise ValueError(f"{label} must be a non-empty regular file")
    return path


def _select_target_files(dist_dir: Path) -> Path:
    matches = sorted(
        {
            *dist_dir.glob("*target_files*.zip"),
            *dist_dir.glob("*target-files*.zip"),
        }
    )
    matches = [path for path in matches if path.is_file() and not path.is_symlink()]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one target-files archive, found {len(matches)}")
    selected = _regular_nonempty(matches[0], "target-files archive")
    if not zipfile.is_zipfile(selected):
        raise ValueError("target-files archive is not a ZIP file")
    return selected


def collect(
    *,
    product_out: Path,
    dist_dir: Path,
    evidence_dir: Path,
    output_dir: Path,
    build_root: Path,
    contract_path: Path,
    pipeline_path: Path,
    build_id: str,
    request_id: str,
    factory_commit: str,
    repository: str,
) -> dict:
    if build_root.is_symlink() or not build_root.is_dir():
        raise ValueError("isolated build root must be a real directory")
    build_root = build_root.resolve(strict=True)
    product_out = _inside(product_out, build_root, "product output")
    dist_dir = _inside(dist_dir, build_root, "dist directory")
    evidence_dir = _inside(evidence_dir, build_root, "evidence directory")
    output_dir = _inside(output_dir, build_root, "output directory")
    if output_dir.exists():
        raise ValueError(f"refusing to overwrite output directory: {output_dir}")
    missing = [
        name for name in IMAGE_NAMES
        if (product_out / name).is_symlink()
        or not (product_out / name).is_file()
        or (product_out / name).stat().st_size <= 0
    ]
    missing.extend(
        name for name in EVIDENCE_NAMES
        if (evidence_dir / name).is_symlink()
        or not (evidence_dir / name).is_file()
        or (evidence_dir / name).stat().st_size <= 0
    )
    target_files = _select_target_files(dist_dir)
    if missing:
        raise ValueError("missing compile-only outputs: " + ", ".join(sorted(missing)))

    if re.fullmatch(r"[0-9a-f]{40}", factory_commit) is None:
        raise ValueError("factory commit must be 40 lowercase hex characters")
    _regular_nonempty(contract_path, "build contract")
    _regular_nonempty(pipeline_path, "pipeline")

    staging = output_dir.with_name(f".{output_dir.name}.staging-{os.getpid()}")
    if staging.exists():
        raise ValueError(f"staging directory already exists: {staging}")
    staging.mkdir(parents=True)
    try:
        for name in IMAGE_NAMES:
            _copy(product_out / name, staging / "images" / name)
        _copy(target_files, staging / "support" / "unsigned_target_files.zip")
        _copy(contract_path, staging / "support" / "build_contract.json")
        _copy(pipeline_path, staging / "support" / "pipeline.yml")
        for name in EVIDENCE_NAMES:
            _copy(evidence_dir / name, staging / "evidence" / name)

        frozen_evidence = staging / "evidence"
        execution = json.loads(
            (frozen_evidence / "build_execution.json").read_text(encoding="utf-8")
        )
        expected_execution = {
            "schema_version": "aif.r45-compile-only-execution/v1",
            "source_revision": "android-14.0.0_r45",
            "build_id": build_id,
            "request_id": request_id,
            "pipeline_commit": factory_commit,
            "result": "Passed",
            "status": "Confirmed",
            "promotion_eligible": False,
        }
        if any(execution.get(key) != value for key, value in expected_execution.items()):
            raise ValueError("build execution evidence is not bound to this compile-only request")
        preflight = json.loads(
            (frozen_evidence / "builder_preflight.json").read_text(encoding="utf-8")
        )
        if preflight.get("overall", {}).get("result") != "Passed":
            raise ValueError("builder preflight did not pass")
        request_claim = json.loads(
            (frozen_evidence / "request_claim.json").read_text(encoding="utf-8")
        )
        expected_claim = {
            "schema_version": "aif.r45-compile-only-request-claim/v1",
            "request_id": request_id,
            "build_id": build_id,
            "pipeline_commit": factory_commit,
        }
        if any(request_claim.get(key) != value for key, value in expected_claim.items()):
            raise ValueError("request claim is not bound to this compile-only build")
        if not isinstance(request_claim.get("consumed_at"), str):
            raise ValueError("request claim consumption time is missing")

        files = {
            path.relative_to(staging).as_posix(): {
                "size": path.stat().st_size,
                "sha256": sha256(path),
            }
            for path in sorted(staging.rglob("*"))
            if path.is_file()
        }
        manifest = {
            "schema_version": "aif.r45-compile-only-artifact/v1",
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_revision": "android-14.0.0_r45",
            "product": "AIF Phone 14",
            "android_variant": "user",
            "signing": "aosp_test_keys_not_release_keys",
            "build_id": build_id,
            "request_id": request_id,
            "factory_commit": factory_commit,
            "repository": repository,
            "build_contract_sha256": sha256(staging / "support" / "build_contract.json"),
            "pipeline_sha256": sha256(staging / "support" / "pipeline.yml"),
            "files": files,
            "compile_result": {"result": "Passed", "status": "Confirmed"},
            "promotion_eligible": False,
            "gates": {
                "release_signing": {"result": "NotRun", "status": "Unknown"},
                "arm64_host_package": {"result": "NotRun", "status": "Unknown"},
                "runtime_boot": {"result": "NotRun", "status": "Unknown"},
                "avb_tamper_negative": {"result": "NotRun", "status": "Unknown"},
                "keybox": {"result": "NotRun", "status": "Unknown"},
                "magiccloud": {"result": "NotRun", "status": "Unknown"},
                "xiaohongshu": {"result": "NotRun", "status": "Unknown"},
            },
            "assertion_boundary": (
                "This proves only that the pinned r45 AIF user target compiled and its exact "
                "test-key outputs were collected. It is not a formal, signed, booted, "
                "MagicCloud-ready, Keybox-verified, or Xiaohongshu-validated image."
            ),
        }
        (staging / "AIF_R45_COMPILE_ONLY_MANIFEST.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        for directory_path in (staging, staging.parent):
            descriptor = os.open(directory_path, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        os.replace(staging, output_dir)
        descriptor = os.open(output_dir.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-out", type=Path, required=True)
    parser.add_argument("--dist-dir", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--pipeline", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--factory-commit", required=True)
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    try:
        manifest = collect(
            product_out=args.product_out,
            dist_dir=args.dist_dir,
            evidence_dir=args.evidence_dir,
            output_dir=args.output_dir,
            build_root=args.build_root,
            contract_path=args.contract.resolve(),
            pipeline_path=args.pipeline.resolve(),
            build_id=args.build_id,
            request_id=args.request_id,
            factory_commit=args.factory_commit,
            repository=args.repository,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"AIF_R45_COMPILE_ONLY_COLLECTION_BLOCKED: {exc}") from exc
    print(json.dumps({"result": manifest["compile_result"], "output": str(args.output_dir)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
