#!/usr/bin/env python3
"""Seal a signed AIF Phone 14 image set without promoting runtime gates."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tarfile
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from audit_carrier_sources import audit as audit_carrier_sources
from patch_cuttlefish_modem import (
    patched_nvram_source,
    patched_sim_source,
    patched_source,
)
from scan_target_files_keys import scan as scan_target_files_keys
from stage_device_tree import tree_digest


HEX64 = re.compile(r"^[0-9a-f]{64}$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def digest_path(path: Path) -> dict[str, Any]:
    if path.is_file():
        return {
            "kind": "file",
            "sha256": sha256_file(path),
            "size_bytes": path.stat().st_size,
        }
    if not path.is_dir():
        raise FileNotFoundError(path)
    digest = hashlib.sha256()
    size = 0
    entries = 0
    for item in sorted(path.rglob("*"), key=lambda value: value.relative_to(path).as_posix()):
        relative = item.relative_to(path).as_posix()
        if item.is_symlink():
            digest.update(f"L\0{relative}\0{item.readlink()}\n".encode())
        elif item.is_dir():
            digest.update(f"D\0{relative}\n".encode())
        elif item.is_file():
            item_size = item.stat().st_size
            size += item_size
            digest.update(f"F\0{relative}\0{item_size}\0{sha256_file(item)}\n".encode())
        entries += 1
    return {"kind": "directory", "sha256": digest.hexdigest(), "size_bytes": size, "entry_count": entries}


def write_new_atomic(path: Path, data: str) -> None:
    """Publish a complete new file without ever replacing an existing path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def inspect_host_package(path: Path) -> dict[str, Any]:
    try:
        with tarfile.open(path, "r:*") as archive:
            members = archive.getmembers()
            candidates = [
                item
                for item in members
                if item.isfile()
                and Path(item.name.lstrip("./")).name
                in {"adb", "cvd", "launch_cvd", "stop_cvd"}
            ]
            inspected: dict[str, str] = {}
            for item in candidates:
                handle = archive.extractfile(item)
                header = handle.read(64) if handle else b""
                if len(header) < 20 or header[:4] != b"\x7fELF":
                    continue
                byte_order = "little" if header[5] == 1 else "big" if header[5] == 2 else None
                if byte_order is None:
                    continue
                machine = int.from_bytes(header[18:20], byte_order)
                inspected[item.name] = {183: "arm64", 62: "x86_64"}.get(
                    machine, f"elf_machine_{machine}"
                )
            launcher_arm64 = any(
                Path(name.lstrip("./")).name in {"cvd", "launch_cvd"}
                and architecture == "arm64"
                for name, architecture in inspected.items()
            )
            foreign_elf = sorted(
                name for name, architecture in inspected.items() if architecture != "arm64"
            )
            package_shape = len(members) >= 10
            passed = launcher_arm64 and not foreign_elf and package_shape
            return {
                "result": "Passed" if passed else "Failed",
                "status": "Confirmed",
                "required": "ARM64 cvd/launch_cvd and non-trivial host package",
                "member_count": len(members),
                "inspected_elf": inspected,
                "foreign_elf": foreign_elf,
            }
    except (OSError, tarfile.TarError) as exc:
        return {
            "result": "Failed",
            "status": "Confirmed",
            "reason": f"host package cannot be inspected: {type(exc).__name__}",
        }
    return {
        "result": "Failed",
        "status": "Confirmed",
        "reason": "host package inspection did not complete",
    }


def inspect_repo_manifest(path: Path, contract: Mapping[str, Any]) -> dict[str, Any]:
    issues: list[str] = []
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        return {
            "result": "Failed",
            "status": "Confirmed",
            "issues": ["manifest_unreadable:" + type(exc).__name__],
        }
    if root.tag != "manifest":
        issues.append("root_is_not_manifest")
    projects: dict[tuple[str, str], str] = {}
    for project in root.findall("project"):
        name = project.get("name")
        project_path = project.get("path") or name
        revision = project.get("revision")
        if not name or not project_path or not revision:
            continue
        key = (name, project_path)
        if key in projects:
            issues.append("duplicate_project:" + name + ":" + project_path)
        projects[key] = revision
    required = contract.get("source", {}).get("required_projects", [])
    if not isinstance(required, list) or not required:
        issues.append("contract_required_projects_missing")
    for item in required if isinstance(required, list) else []:
        if not isinstance(item, dict) or set(item) != {"name", "path"}:
            issues.append("contract_required_project_invalid")
            continue
        revision = projects.get((item["name"], item["path"]))
        if revision is None:
            issues.append("required_project_missing:" + item["name"])
        elif not re.fullmatch(r"[0-9a-f]{40}", revision):
            issues.append("required_project_not_revision_locked:" + item["name"])
    return {
        "result": "Passed" if not issues else "Failed",
        "status": "Confirmed",
        "project_count": len(projects),
        "issues": issues,
    }


def compare_target_files_images(
    target_files: Path, product_out: Path, names: list[str]
) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    issues: list[str] = []
    try:
        with zipfile.ZipFile(target_files) as archive:
            members = set(archive.namelist())
            for name in names:
                member = "IMAGES/" + name
                if member not in members:
                    checks[name] = {"result": "Failed", "reason": "missing_from_target_files"}
                    issues.append("target_files_image_missing:" + name)
                    continue
                product_path = product_out / name
                if not product_path.is_file():
                    checks[name] = {"result": "Failed", "reason": "missing_from_product_out"}
                    issues.append("product_out_image_missing:" + name)
                    continue
                archive_digest = hashlib.sha256(archive.read(member)).hexdigest()
                product_digest = sha256_file(product_path)
                matched = archive_digest == product_digest
                checks[name] = {
                    "result": "Passed" if matched else "Failed",
                    "target_files_sha256": archive_digest,
                    "product_out_sha256": product_digest,
                }
                if not matched:
                    issues.append("target_files_image_digest_mismatch:" + name)
    except (OSError, zipfile.BadZipFile) as exc:
        issues.append("target_files_unreadable:" + type(exc).__name__)
    return {
        "result": "Passed" if not issues else "Failed",
        "status": "Confirmed",
        "checks": checks,
        "issues": issues,
    }


def inspect_target_build_id(target_files: Path, expected_build_id: str) -> dict[str, Any]:
    observed: set[str] = set()
    try:
        with zipfile.ZipFile(target_files) as archive:
            for name in archive.namelist():
                if not name.endswith("build.prop"):
                    continue
                text = archive.read(name).decode("utf-8", errors="replace")
                observed.update(
                    line.split("=", 1)[1].strip()
                    for line in text.splitlines()
                    if line.startswith("ro.build.id=") and "=" in line
                )
    except (OSError, zipfile.BadZipFile):
        observed = set()
    passed = observed == {expected_build_id}
    return {
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "expected": expected_build_id,
        "observed": sorted(observed),
    }


def verify_modem_sources(
    report: Mapping[str, Any], source_paths: Mapping[str, Path]
) -> dict[str, Any]:
    patchers = {
        "misc_service.cpp": patched_source,
        "sim_service.cpp": patched_sim_source,
        "nvram_config.cpp": patched_nvram_source,
    }
    issues: list[str] = []
    files: dict[str, Any] = {}
    report_files = report.get("files", {})
    for name, patcher in patchers.items():
        path = source_paths[name]
        try:
            source = path.read_text(encoding="utf-8")
            _unchanged, action = patcher(source)
            digest = hashlib.sha256(source.encode()).hexdigest()
        except (OSError, ValueError) as exc:
            issues.append("modem_source_invalid:" + name + ":" + type(exc).__name__)
            files[name] = {"result": "Failed"}
            continue
        item = report_files.get(name, {}) if isinstance(report_files, dict) else {}
        matched = action == "already_patched" and item.get("after_sha256") == digest
        files[name] = {
            "result": "Passed" if matched else "Failed",
            "sha256": digest,
            "patch_state": action,
        }
        if not matched:
            issues.append("modem_source_report_or_patch_mismatch:" + name)
    return {
        "result": "Passed" if not issues else "Failed",
        "status": "Confirmed",
        "files": files,
        "issues": issues,
    }


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def seal(
    contract_path: Path,
    product_out: Path,
    repo_manifest: Path,
    target_files: Path,
    host_package: Path,
    host_provenance_path: Path,
    signing_manifest_path: Path,
    key_scan_path: Path,
    stage_report_path: Path,
    device_tree_source_path: Path,
    staged_device_tree_path: Path,
    modem_patch_report_path: Path,
    modem_misc_source_path: Path,
    modem_sim_source_path: Path,
    modem_nvram_source_path: Path,
    carrier_audit_path: Path,
    identity_recipe_path: Path,
    numeric_operator_path: Path,
    apn_config_path: Path,
    product_makefile_path: Path,
    build_id: str,
) -> dict[str, Any]:
    contract = _read_json(contract_path)
    signing = _read_json(signing_manifest_path)
    key_scan = _read_json(key_scan_path)
    stage_report = _read_json(stage_report_path)
    modem_patch = _read_json(modem_patch_report_path)
    carrier_audit = _read_json(carrier_audit_path)
    host_provenance = _read_json(host_provenance_path)
    issues: list[str] = []

    repo_audit = inspect_repo_manifest(repo_manifest, contract)
    if repo_audit["result"] != "Passed":
        issues.append("repo manifest is incomplete or not revision locked")

    if contract.get("schema_version") != "aif.build-contract/v1":
        issues.append("unsupported build contract")
    target_digest = sha256_file(target_files) if target_files.is_file() else None
    allowed_signing_fields = {
        "schema_version",
        "profile",
        "result",
        "status",
        "default_aosp_test_keys_absent",
        "signed_target_files_sha256",
        "public_certificates",
        "artifacts",
    }
    if set(signing) != allowed_signing_fields:
        issues.append("signing manifest fields do not match the frozen schema")
    expected_signing = {
        "schema_version": "aif.release-signing-manifest/v1",
        "profile": contract.get("signing", {}).get("profile"),
        "result": "Passed",
        "status": "Confirmed",
        "default_aosp_test_keys_absent": True,
        "signed_target_files_sha256": target_digest,
    }
    for field, expected in expected_signing.items():
        if signing.get(field) != expected:
            issues.append(f"signing manifest {field} mismatch")
    certificates = signing.get("public_certificates")
    if not isinstance(certificates, list) or not certificates:
        issues.append("signing manifest has no public certificate fingerprints")
    else:
        fingerprints: list[str] = []
        for item in certificates:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("key_id"), str)
                or not HEX64.fullmatch(str(item.get("certificate_sha256", "")))
            ):
                issues.append("signing manifest contains an invalid public certificate entry")
            else:
                fingerprints.append(item["certificate_sha256"])
        if len(fingerprints) != len(set(fingerprints)):
            issues.append("signing manifest contains duplicate public certificate fingerprints")

    if key_scan.get("schema_version") != "aif.test-key-scan/v1":
        issues.append("unsupported test-key scan report")
    if key_scan.get("target_files_sha256") != target_digest:
        issues.append("test-key scan target digest mismatch")
    if key_scan.get("result") != "Passed" or key_scan.get("status") != "Confirmed":
        issues.append("test-key scan did not pass")
    if key_scan.get("hits") != []:
        issues.append("test-key scan contains forbidden hits")
    if target_files.is_file() and key_scan != scan_target_files_keys(target_files):
        issues.append("test-key scan report does not match an independent rescan")

    try:
        if not device_tree_source_path.is_dir() or not staged_device_tree_path.is_dir():
            raise OSError("device tree input is not a directory")
        source_tree_digest = tree_digest(device_tree_source_path)
        staged_tree_digest = tree_digest(staged_device_tree_path)
    except OSError:
        source_tree_digest = None
        staged_tree_digest = None
    if (
        stage_report.get("schema_version") != "aif.device-tree-stage/v1"
        or stage_report.get("mode") != "stage"
        or stage_report.get("overall") != {"result": "Passed", "status": "Confirmed"}
        or stage_report.get("source_sha256") != stage_report.get("destination_sha256")
        or stage_report.get("source_sha256") != source_tree_digest
        or stage_report.get("destination_sha256") != staged_tree_digest
        or source_tree_digest != staged_tree_digest
        or stage_report.get("action") not in {"staged", "already_identical"}
    ):
        issues.append("AIF device tree was not reproducibly staged")
    patch_files = modem_patch.get("files", {})
    if (
        modem_patch.get("schema_version") != "aif.cuttlefish-modem-source-patch/v1"
        or modem_patch.get("mode") != "apply"
        or modem_patch.get("overall") != {"result": "Passed", "status": "Confirmed"}
        or not isinstance(patch_files, dict)
        or set(patch_files) != {"misc_service.cpp", "sim_service.cpp", "nvram_config.cpp"}
        or any(item.get("action") not in {"patched", "already_patched"} for item in patch_files.values())
        or any(
            not HEX64.fullmatch(str(item.get(field, "")))
            for item in patch_files.values()
            for field in ("before_sha256", "after_sha256")
        )
    ):
        issues.append("pinned Cuttlefish modem patch evidence is invalid")
    modem_source_audit = verify_modem_sources(
        modem_patch,
        {
            "misc_service.cpp": modem_misc_source_path,
            "sim_service.cpp": modem_sim_source_path,
            "nvram_config.cpp": modem_nvram_source_path,
        },
    )
    if modem_source_audit["result"] != "Passed":
        issues.append("Cuttlefish modem source does not match the pinned applied patch")
    if (
        carrier_audit.get("schema_version") != "aif.carrier-source-audit/v1"
        or carrier_audit.get("result") != "Passed"
        or carrier_audit.get("status") != "Confirmed"
        or carrier_audit.get("runtime_result") != "NotRun"
        or carrier_audit.get("runtime_status") != "Unknown"
    ):
        issues.append("carrier source audit is invalid or did not pass")
    try:
        independently_audited_carrier = audit_carrier_sources(
            identity_recipe_path,
            numeric_operator_path,
            apn_config_path,
            product_makefile_path,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        independently_audited_carrier = None
        issues.append(
            "carrier source inputs cannot be independently audited: "
            + type(exc).__name__
        )
    if carrier_audit != independently_audited_carrier:
        issues.append("carrier source audit does not match an independent recomputation")

    artifacts: dict[str, Any] = {}
    signed_artifacts = signing.get("artifacts", {})
    if not isinstance(signed_artifacts, dict) or set(signed_artifacts) != set(contract.get("required_outputs", [])):
        issues.append("signing manifest artifact set does not match required outputs")
    for name in contract.get("required_outputs", []):
        path = product_out / name
        if not path.is_file():
            issues.append(f"required output missing: {name}")
            artifacts[name] = {"result": "Failed", "status": "Confirmed", "sha256": None, "size_bytes": None}
            continue
        digest = sha256_file(path)
        if not isinstance(signed_artifacts, dict) or signed_artifacts.get(name) != digest:
            issues.append(f"signed artifact digest mismatch: {name}")
        artifacts[name] = {
            "result": "Passed",
            "status": "Confirmed",
            "sha256": digest,
            "size_bytes": path.stat().st_size,
        }

    target_files_image_audit = compare_target_files_images(
        target_files, product_out, list(contract.get("required_outputs", []))
    )
    if target_files_image_audit["result"] != "Passed":
        issues.append("product image set is not the IMAGES set from signed target-files")
    target_build_id_audit = inspect_target_build_id(target_files, build_id)
    if target_build_id_audit["result"] != "Passed":
        issues.append("target-files build ID does not match the sealed build ID")

    host_arch = inspect_host_package(host_package) if host_package.is_file() else {
        "result": "Failed", "status": "Confirmed", "reason": "host package is missing"
    }
    if host_arch["result"] != "Passed":
        issues.append("Cuttlefish host package is not ARM64")
    expected_host_provenance = {
        "schema_version": "aif.host-package-provenance/v1",
        "result": "Passed",
        "status": "Confirmed",
        "source_kind": "same_source_build",
        "build_id": build_id,
        "target_files_sha256": sha256_file(target_files) if target_files.is_file() else None,
        "host_package_sha256": sha256_file(host_package) if host_package.is_file() else None,
        "repo_manifest_sha256": sha256_file(repo_manifest) if repo_manifest.is_file() else None,
        "architecture": "arm64",
    }
    host_provenance_audit = {
        "result": "Passed" if host_provenance == expected_host_provenance else "Failed",
        "status": "Confirmed",
        "assertion_boundary": (
            "This binds the declared same-build receipt to canonical hashes; "
            "runtime cvd version evidence remains separately required."
        ),
    }
    if host_provenance_audit["result"] != "Passed":
        issues.append("host package provenance does not match canonical build inputs")

    runtime_artifacts: dict[str, Any] = {}
    for name in contract.get("required_runtime_paths", []):
        path = product_out / name
        try:
            runtime_artifacts[name] = {
                "result": "Passed",
                "status": "Confirmed",
                **digest_path(path),
            }
        except FileNotFoundError:
            issues.append(f"required runtime path missing: {name}")
            runtime_artifacts[name] = {
                "result": "Failed",
                "status": "Confirmed",
                "kind": None,
                "sha256": None,
                "size_bytes": None,
            }

    support_paths = {
        "repo_manifest.xml": repo_manifest,
        "signed_target_files.zip": target_files,
        "cvd-host_package.tar.gz": host_package,
        "host_package_provenance.json": host_provenance_path,
        "signing_manifest.json": signing_manifest_path,
        "test_key_scan.json": key_scan_path,
        "device_tree_stage.json": stage_report_path,
        "device_tree_source": device_tree_source_path,
        "staged_device_tree": staged_device_tree_path,
        "modem_source_patch.json": modem_patch_report_path,
        "misc_service.cpp": modem_misc_source_path,
        "sim_service.cpp": modem_sim_source_path,
        "nvram_config.cpp": modem_nvram_source_path,
        "carrier_source_audit.json": carrier_audit_path,
        "telephony_identity_recipe.json": identity_recipe_path,
        "numeric_operator.xml": numeric_operator_path,
        "apns-full-conf.xml": apn_config_path,
        "aosp_product.mk": product_makefile_path,
    }
    if set(support_paths) != set(contract.get("required_support_outputs", [])):
        issues.append("build contract support artifact set does not match the sealer")
    support: dict[str, Any] = {}
    for name, path in support_paths.items():
        if not path.exists() or path.is_symlink():
            issues.append(f"support input missing: {name}")
            support[name] = {"kind": None, "sha256": None, "size_bytes": None}
        else:
            support[name] = digest_path(path)

    return {
        "schema_version": "aif.phone14-candidate-manifest/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "build_id": build_id,
        "contract_id": contract.get("contract_id"),
        "contract_sha256": sha256_file(contract_path),
        "source": contract.get("source"),
        "target": contract.get("target"),
        "artifacts": artifacts,
        "runtime_artifacts": runtime_artifacts,
        "support": support,
        "host_package_architecture": host_arch,
        "source_provenance": {
            "repo_manifest": repo_audit,
            "device_tree": {
                "result": "Passed"
                if source_tree_digest == staged_tree_digest and source_tree_digest is not None
                else "Failed",
                "status": "Confirmed",
                "source_sha256": source_tree_digest,
                "staged_sha256": staged_tree_digest,
            },
            "modem_sources": modem_source_audit,
            "target_files_images": target_files_image_audit,
            "target_build_id": target_build_id_audit,
            "host_package": host_provenance_audit,
        },
        "candidate_artifact": {
            "result": "Passed" if not issues else "Failed",
            "status": "Confirmed",
            "issues": issues,
            "assurance": "lineage_and_metadata_only",
            "promotion_eligible": False,
        },
        "cryptographic_signature_verification": {
            "result": "NotRun",
            "status": "Unknown",
            "required_for": ["G7.controlled_release_signing", "G7.default_test_keys_absent"],
        },
        "runtime_gates": {
            "result": "NotRun",
            "status": "Unknown",
            "required": ["G7", "G8", "G9", "G10", "G11", "G12", "G13", "G14", "G15", "M5", "M6"],
        },
        "assertion_boundary": (
            "A sealed image set is not a booted candidate. G7 AVB positive/negative and all "
            "provider/lifecycle gates require independent ARM64 KVM runtime evidence."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--product-out", type=Path, required=True)
    parser.add_argument("--repo-manifest", type=Path, required=True)
    parser.add_argument("--target-files", type=Path, required=True)
    parser.add_argument("--host-package", type=Path, required=True)
    parser.add_argument("--host-package-provenance", type=Path, required=True)
    parser.add_argument("--signing-manifest", type=Path, required=True)
    parser.add_argument("--test-key-scan", type=Path, required=True)
    parser.add_argument("--device-tree-stage", type=Path, required=True)
    parser.add_argument("--device-tree-source", type=Path, required=True)
    parser.add_argument("--staged-device-tree", type=Path, required=True)
    parser.add_argument("--modem-source-patch", type=Path, required=True)
    parser.add_argument("--modem-misc-source", type=Path, required=True)
    parser.add_argument("--modem-sim-source", type=Path, required=True)
    parser.add_argument("--modem-nvram-source", type=Path, required=True)
    parser.add_argument("--carrier-source-audit", type=Path, required=True)
    parser.add_argument("--identity-recipe", type=Path, required=True)
    parser.add_argument("--numeric-operator", type=Path, required=True)
    parser.add_argument("--apns-conf", type=Path, required=True)
    parser.add_argument("--product-makefile", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sha256sums-output", type=Path, required=True)
    args = parser.parse_args()
    report = seal(
        args.contract,
        args.product_out,
        args.repo_manifest,
        args.target_files,
        args.host_package,
        args.host_package_provenance,
        args.signing_manifest,
        args.test_key_scan,
        args.device_tree_stage,
        args.device_tree_source,
        args.staged_device_tree,
        args.modem_source_patch,
        args.modem_misc_source,
        args.modem_sim_source,
        args.modem_nvram_source,
        args.carrier_source_audit,
        args.identity_recipe,
        args.numeric_operator,
        args.apns_conf,
        args.product_makefile,
        args.build_id,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    output_created = False
    try:
        write_new_atomic(args.output, rendered)
        output_created = True
        lines = []
        for name, item in sorted(report["artifacts"].items()):
            if item["sha256"]:
                lines.append(f"{item['sha256']}  artifacts/{name}")
        for name, item in sorted(report["runtime_artifacts"].items()):
            if item["sha256"]:
                lines.append(f"{item['sha256']}  runtime/{name}")
        for name, item in sorted(report["support"].items()):
            if item["sha256"]:
                lines.append(f"{item['sha256']}  support/{name}")
        lines.append(f"{sha256_file(args.output)}  manifest/{args.output.name}")
        write_new_atomic(args.sha256sums_output, "\n".join(lines) + "\n")
    except FileExistsError as exc:
        if output_created:
            args.output.unlink(missing_ok=True)
        raise SystemExit("refusing to overwrite candidate manifest or SHA256SUMS") from exc
    print(rendered, end="")
    return 0 if report["candidate_artifact"]["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
