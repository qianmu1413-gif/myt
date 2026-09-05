#!/usr/bin/env python3
"""Package one CNB AIF Phone 14 bring-up build without promoting it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


ELF_MACHINE = {
    62: "x86_64",
    183: "aarch64",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def link_or_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def elf_architecture(data: bytes) -> str | None:
    if len(data) < 20 or data[:4] != b"\x7fELF":
        return None
    byte_order = "little" if data[5] == 1 else "big" if data[5] == 2 else None
    if byte_order is None:
        return None
    return ELF_MACHINE.get(int.from_bytes(data[18:20], byte_order))


def host_package_architecture(path: Path) -> dict[str, Any]:
    preferred = ("bin/launch_cvd", "bin/cvd", "bin/run_cvd")
    observed: list[dict[str, str]] = []
    with tarfile.open(path, "r:*") as archive:
        members = [item for item in archive.getmembers() if item.isfile()]
        members.sort(
            key=lambda item: (
                next(
                    (index for index, suffix in enumerate(preferred) if item.name.endswith(suffix)),
                    len(preferred),
                ),
                item.name,
            )
        )
        for member in members:
            is_preferred = any(member.name.endswith(suffix) for suffix in preferred)
            if not is_preferred and (member.mode & 0o111) == 0:
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            header = extracted.read(64)
            architecture = elf_architecture(header)
            if architecture is None and header[:4] == b"\x7fELF":
                byte_order = "little" if header[5:6] == b"\x01" else "big" if header[5:6] == b"\x02" else None
                machine = int.from_bytes(header[18:20], byte_order) if byte_order and len(header) >= 20 else None
                architecture = f"unknown-elf-machine-{machine}" if machine is not None else "invalid-elf"
            if architecture:
                observed.append({"path": member.name, "architecture": architecture})
    architectures = sorted({item["architecture"] for item in observed})
    return {
        "result": "Passed" if architectures == ["aarch64"] else "Failed",
        "status": "Confirmed",
        "architectures": architectures,
        "evidence": observed,
        "required": "aarch64",
    }


def select_one(directory: Path, patterns: Iterable[str]) -> Path | None:
    matches: list[Path] = []
    for pattern in patterns:
        matches.extend(item for item in directory.glob(pattern) if item.is_file())
    unique = sorted(set(matches))
    return unique[0] if len(unique) == 1 else None


def package_build(
    *,
    contract_path: Path,
    product_out: Path,
    dist_dir: Path,
    evidence_dir: Path,
    output_dir: Path,
    build_id: str,
    source_commit: str,
    repository: str,
) -> dict[str, Any]:
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError(f"refusing to overwrite non-empty output directory: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    missing_outputs: list[str] = []
    for name in contract["required_outputs"]:
        source = product_out / name
        if not source.is_file():
            missing_outputs.append(name)
            continue
        link_or_copy(source, output_dir / "images" / name)

    missing_runtime_paths: list[str] = []
    for name in contract.get("required_runtime_paths", []):
        source = product_out / name
        destination = output_dir / "images" / name
        if source.is_file():
            link_or_copy(source, destination)
        elif source.is_dir():
            shutil.copytree(source, destination)
        else:
            missing_runtime_paths.append(name)

    support_sources: dict[str, Path | None] = {
        "repo_manifest.xml": evidence_dir / "repo_manifest.xml",
        "builder_preflight.json": evidence_dir / "builder_preflight.json",
        "device_tree_stage.json": evidence_dir / "device_tree_stage.json",
        "modem_source_patch.json": evidence_dir / "modem_source_patch.json",
        "carrier_source_audit.json": evidence_dir / "carrier_source_audit.json",
        "build_metadata.json": evidence_dir / "build_metadata.json",
        "target_files.zip": select_one(dist_dir, ("*target_files*.zip", "*target-files*.zip")),
        "cvd-host_package.tar.gz": select_one(dist_dir, ("cvd-host_package.tar.gz",)),
    }
    missing_support: list[str] = []
    for name, source in support_sources.items():
        if source is None or not source.is_file():
            missing_support.append(name)
            continue
        link_or_copy(source, output_dir / "support" / name)

    host_package = output_dir / "support" / "cvd-host_package.tar.gz"
    host_arch = (
        host_package_architecture(host_package)
        if host_package.is_file()
        else {
            "result": "Failed",
            "status": "Confirmed",
            "architectures": [],
            "evidence": [],
            "required": "aarch64",
        }
    )

    files = []
    for path in sorted(item for item in output_dir.rglob("*") if item.is_file()):
        files.append(
            {
                "path": path.relative_to(output_dir).as_posix(),
                "size": path.stat().st_size,
                "sha256": sha256(path),
            }
        )

    passed = not (
        missing_outputs
        or missing_runtime_paths
        or missing_support
        or host_arch["result"] != "Passed"
    )
    report = {
        "schema_version": "aif.cnb-bringup-build/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "build_id": build_id,
        "repository": repository,
        "source_commit": source_commit,
        "contract_id": contract["contract_id"],
        "contract_sha256": sha256(contract_path),
        "product": contract["target"],
        "partition_model": contract.get("partition_model", {}),
        "missing_outputs": missing_outputs,
        "missing_runtime_paths": missing_runtime_paths,
        "missing_support": missing_support,
        "host_package_architecture": host_arch,
        "files": files,
        "overall": {
            "result": "Passed" if passed else "Failed",
            "status": "Confirmed",
        },
        "build_class": "bringup",
        "promotion_eligible": False,
        "gate_status": {
            "G7": {"result": "NotRun", "status": "Unknown"},
            "G8": {"result": "NotRun", "status": "Unknown"},
            "G9": {"result": "NotRun", "status": "Unknown"},
            "G10": {"result": "NotRun", "status": "Unknown"},
            "G11": {"result": "NotRun", "status": "Unknown"},
            "G12": {"result": "NotRun", "status": "Unknown"},
        },
        "assertion_boundary": (
            "A packaged bring-up build is not a release-signed or runtime-validated candidate. "
            "It does not pass G7-G15, M5/M6, or any application gate."
        ),
    }
    manifest = output_dir / "AIF_BRINGUP_MANIFEST.json"
    manifest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--product-out", type=Path, required=True)
    parser.add_argument("--dist-dir", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args()
    try:
        report = package_build(
            contract_path=args.contract.resolve(),
            product_out=args.product_out.resolve(),
            dist_dir=args.dist_dir.resolve(),
            evidence_dir=args.evidence_dir.resolve(),
            output_dir=args.output_dir.resolve(),
            build_id=args.build_id,
            source_commit=args.source_commit,
            repository=args.repository,
        )
    except (OSError, ValueError, json.JSONDecodeError, tarfile.TarError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["overall"]["result"] == "Passed" or args.allow_incomplete else 1


if __name__ == "__main__":
    raise SystemExit(main())
