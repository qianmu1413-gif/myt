#!/usr/bin/env python3
"""Read-only build-host preflight for the A14 Clean Base project."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


MIN_MEMORY_GIB = 64
MIN_FREE_SPACE_GIB = 400
REQUIRED_TOOLS = (
    "repo",
    "git",
    "python3",
    "java",
    "javac",
    "ninja",
    "lpunpack",
    "lpdump",
    "lpmake",
    "avbtool",
    "mkbootimg",
)
REQUIRED_OUTPUTS = {"super.img", "boot.img", "init_boot.img", "vendor_boot.img", "vbmeta.img", "userdata.img"}
INPUT_STATUSES = {"verified", "missing", "received", "rejected"}
BUILD_MODES = {"full_source", "audited_hybrid"}
FULL_SOURCE_INPUT_IDS = {
    "aosp14_manifest_and_revision_lock",
    "reproducible_builder_toolchain_lock",
    "rk3588_kernel_source_defconfig_and_modules",
    "rk3588_device_tree_boardconfig_and_firmware_contract",
    "moyunteng_v3_host_runtime_and_kernel_abi_contract",
    "partition_layout_mount_contract_and_dynamic_partition_metadata",
    "boot_vendor_boot_vbmeta_avb_and_signing_authority",
    "vendor_hal_source_bundle",
    "radio_ril_sim_mobile_network_source_and_profile_contract",
    "gnss_location_hal_source_and_host_provider_contract",
    "graphics_hwc_gralloc_gpu_source_and_host_contract",
    "keystore_keymaster_tee_and_attestation_contract",
}
AUDITED_HYBRID_INPUT_IDS = {
    "aosp14_manifest_and_revision_lock",
    "reproducible_builder_toolchain_lock",
    "moyunteng_v3_host_runtime_and_kernel_abi_contract",
    "partition_layout_mount_contract_and_dynamic_partition_metadata",
    "boot_vendor_boot_vbmeta_avb_and_signing_authority",
    "authorized_vendor_blob_inventory",
    "hybrid_vendor_blob_compatibility_matrix",
}


def add_check(
    checks: list[dict[str, Any]],
    name: str,
    ok: bool,
    detail: str,
    value: Any = None,
    *,
    required: bool = True,
) -> None:
    checks.append(
        {
            "name": name,
            "ok": bool(ok),
            "required": bool(required),
            "detail": detail,
            "value": value,
        }
    )


def load_requirements(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read requirements JSON: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid requirements JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise ValueError("requirements JSON must contain an object at its top level")
    return value


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _non_missing_string(value: Any) -> bool:
    return _nonempty_string(value) and not value.strip().lower().startswith("missing")


def _has_evidence(value: Any) -> bool:
    if isinstance(value, str):
        return _non_missing_string(value)
    return isinstance(value, (dict, list)) and bool(value)


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{64}", value))


def _toolchain_evidence_issues(evidence: Any) -> list[str]:
    if not isinstance(evidence, dict):
        return ["toolchain evidence must be an object"]
    digest = evidence.get("builder_image_digest")
    issues = [] if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) else [
        "builder_image_digest must be sha256:<64 hex>"
    ]
    tools = evidence.get("tools")
    if not isinstance(tools, dict):
        return issues + ["tools must be an object"]
    for tool in REQUIRED_TOOLS:
        expected = tools.get(tool)
        if not isinstance(expected, dict) or not _nonempty_string(expected.get("expected_version")):
            issues.append(f"tools.{tool}.expected_version is required")
    return issues


def _aosp_manifest_evidence_issues(evidence: Any) -> list[str]:
    if not isinstance(evidence, dict):
        return ["AOSP manifest evidence must be an object"]
    issues = []
    if not _nonempty_string(evidence.get("manifest_lock_path")):
        issues.append("manifest_lock_path is required")
    if not _nonempty_string(evidence.get("pinned_revision")):
        issues.append("pinned_revision is required")
    return issues


def input_verification_issues(item: dict[str, Any]) -> list[str]:
    status = item.get("status")
    evidence = item.get("evidence")
    sha256 = item.get("sha256")
    authority = item.get("license_or_authority")
    if status == "missing":
        issues = []
        if evidence is not None:
            issues.append("missing input must set evidence to null")
        if sha256 is not None:
            issues.append("missing input must set sha256 to null")
        return issues
    if status != "verified":
        return []

    issues = []
    if not _has_evidence(evidence):
        issues.append("verified input requires non-empty evidence")
    if not _is_sha256(sha256):
        issues.append("verified input requires a 64-hex sha256")
    if not _non_missing_string(authority):
        issues.append("verified input requires non-missing license_or_authority")
    if item.get("id") == "reproducible_builder_toolchain_lock":
        issues.extend(_toolchain_evidence_issues(evidence))
    if item.get("id") == "aosp14_manifest_and_revision_lock":
        issues.extend(_aosp_manifest_evidence_issues(evidence))
    return issues


def validate_requirements(requirements: dict[str, Any], build_mode: str = "full_source") -> list[dict[str, Any]]:
    """Validate only the declared A14 build contract; never resolve remote inputs."""
    checks: list[dict[str, Any]] = []
    add_check(
        checks,
        "requirements.schema_version",
        type(requirements.get("schema_version")) is int and requirements.get("schema_version") == 1,
        "expects schema_version to be integer 1",
        requirements.get("schema_version"),
    )
    android_version = requirements.get("android_version")
    add_check(
        checks,
        "requirements.android_version",
        isinstance(android_version, (int, str)) and not isinstance(android_version, bool) and android_version in {14, "14"},
        "expects Android version 14",
        android_version,
    )
    declared_modes = requirements.get("build_modes")
    declared_mode_ids: set[str] = set()
    if isinstance(declared_modes, list):
        for index, item in enumerate(declared_modes):
            check_name = f"requirements.build_modes[{index}]"
            if not isinstance(item, dict):
                add_check(checks, check_name, False, "expects a build-mode object", item)
                continue
            mode_id = item.get("id")
            expected_blobs = mode_id == "audited_hybrid"
            mode_ok = (
                isinstance(mode_id, str)
                and mode_id in BUILD_MODES
                and _nonempty_string(item.get("status"))
                and _nonempty_string(item.get("definition"))
                and type(item.get("allows_vendor_binary_blobs")) is bool
                and item.get("allows_vendor_binary_blobs") == expected_blobs
                and mode_id not in declared_mode_ids
            )
            add_check(
                checks,
                check_name,
                mode_ok,
                "expects id/status/definition/allows_vendor_binary_blobs with the mode-specific blob policy",
                item,
            )
            if isinstance(mode_id, str):
                declared_mode_ids.add(mode_id)
    add_check(
        checks,
        "requirements.build_modes",
        isinstance(declared_modes, list) and BUILD_MODES <= declared_mode_ids,
        "expects build_modes to declare full_source and audited_hybrid",
        sorted(declared_mode_ids),
    )
    add_check(
        checks,
        "selected_build_mode",
        build_mode in BUILD_MODES and build_mode in declared_mode_ids,
        "expects selected build mode to be declared by requirements",
        build_mode,
    )

    target = requirements.get("target")
    if not isinstance(target, dict):
        add_check(checks, "requirements.target", False, "expects target object with product and arch", target)
    else:
        add_check(
            checks,
            "requirements.target.product",
            _nonempty_string(target.get("product")),
            "expects a non-empty target.product",
            target.get("product"),
        )
        add_check(
            checks,
            "requirements.target.arch",
            target.get("arch") == "arm64",
            "expects target.arch to be arm64",
            target.get("arch"),
        )

    outputs = requirements.get("required_outputs")
    outputs_ok = isinstance(outputs, list) and all(isinstance(item, str) for item in outputs)
    output_names = set(outputs) if outputs_ok else set()
    missing_outputs = sorted(REQUIRED_OUTPUTS - output_names)
    add_check(
        checks,
        "requirements.required_outputs",
        outputs_ok and not missing_outputs,
        "expects required_outputs to include super.img, boot.img, init_boot.img, vendor_boot.img, vbmeta.img, and userdata.img",
        {"missing": missing_outputs, "declared": outputs if isinstance(outputs, list) else outputs},
    )

    inputs = requirements.get("inputs")
    if not isinstance(inputs, list) or not inputs:
        add_check(
            checks,
            "requirements.inputs",
            False,
            "expects a non-empty inputs array; record each unavailable dependency with status=missing",
            inputs,
        )
        return checks

    input_ids: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(inputs):
        check_name = f"requirements.inputs[{index}]"
        if not isinstance(item, dict):
            add_check(checks, check_name, False, "expects an input object", item)
            continue

        input_id = item.get("id")
        status = item.get("status")
        required_for = item.get("required_for")
        required_for_ok = (
            isinstance(required_for, list)
            and bool(required_for)
            and all(isinstance(mode, str) and mode in BUILD_MODES for mode in required_for)
        )
        shape_ok = (
            _nonempty_string(input_id)
            and isinstance(status, str)
            and status in INPUT_STATUSES
            and required_for_ok
        )
        if not shape_ok:
            add_check(
                checks,
                check_name,
                False,
                "expects id, status (verified/missing/received/rejected), and non-empty required_for mode array",
                item,
            )
            continue
        if input_id in input_ids:
            add_check(checks, check_name, False, "input ids must be unique", item)
            continue
        input_ids[input_id] = item

        applies_to_selected_mode = build_mode in required_for
        verification_issues = input_verification_issues(item)
        verification_ok = not verification_issues
        # A value such as a path or URL is provenance only.  It is deliberately
        # not treated as proof that an input is available: only an in-scope
        # verified input with evidence satisfies the selected build-mode gate.
        add_check(
            checks,
            check_name,
            status == "verified" and verification_ok if applies_to_selected_mode else verification_ok,
            (
                f"{input_id}: declared status is {status}; required inputs must be verified with evidence"
                if applies_to_selected_mode
                else f"{input_id}: not required for selected mode {build_mode}"
            ),
            {
                "id": input_id,
                "required_for": required_for,
                "status": status,
                "applies_to_selected_mode": applies_to_selected_mode,
                "verification_issues": verification_issues,
                "evidence": item.get("evidence"),
                "sha256": item.get("sha256"),
                "license_or_authority": item.get("license_or_authority"),
            },
            required=applies_to_selected_mode,
        )

    required_input_ids = (
        FULL_SOURCE_INPUT_IDS
        if build_mode == "full_source"
        else AUDITED_HYBRID_INPUT_IDS
        if build_mode == "audited_hybrid"
        else set()
    )
    for input_id in sorted(required_input_ids):
        input_item = input_ids.get(input_id)
        status = input_item.get("status") if input_item else "missing"
        applies_to_selected_mode = bool(input_item and build_mode in input_item.get("required_for", []))
        verification_issues = input_verification_issues(input_item) if input_item else ["input record is missing"]
        add_check(
            checks,
            f"requirements.required_input.{input_id}",
            status == "verified" and applies_to_selected_mode and not verification_issues,
            (
                f"expects required input {input_id} with status=verified for {build_mode}"
                if input_item
                else f"missing required input record {input_id}"
            ),
            None if input_item is None else {
                "status": status,
                "required_for": input_item.get("required_for"),
                "applies_to_selected_mode": applies_to_selected_mode,
                "verification_issues": verification_issues,
                "evidence": input_item.get("evidence"),
                "sha256": input_item.get("sha256"),
                "license_or_authority": input_item.get("license_or_authority"),
            },
        )
    return checks


def _memory_total_gib() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024 / (1024**3)
    except (OSError, ValueError, IndexError):
        return None
    return None


def collect_host_checks(storage_path: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    system = platform.system()
    machine = platform.machine().lower()
    add_check(checks, "host.linux", system == "Linux", "expects a Linux build host", system)
    add_check(
        checks,
        "host.x86_64",
        machine in {"x86_64", "amd64"},
        "expects an x86_64 build host",
        machine,
    )
    memory_gib = _memory_total_gib()
    add_check(
        checks,
        "host.memory_64_gib",
        memory_gib is not None and memory_gib >= MIN_MEMORY_GIB,
        f"expects at least {MIN_MEMORY_GIB} GiB RAM",
        None if memory_gib is None else round(memory_gib, 2),
    )
    try:
        free_gib = os.statvfs(storage_path).f_bavail * os.statvfs(storage_path).f_frsize / (1024**3)
    except OSError as exc:
        free_gib = None
        storage_detail = f"cannot inspect free space: {exc}"
    else:
        storage_detail = f"expects at least {MIN_FREE_SPACE_GIB} GiB free at {storage_path}"
    add_check(
        checks,
        "host.free_space_400_gib",
        free_gib is not None and free_gib >= MIN_FREE_SPACE_GIB,
        storage_detail,
        None if free_gib is None else round(free_gib, 2),
    )
    return checks


def run_tool_version(tool_path: str) -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            [tool_path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
    return completed.returncode == 0, output


def version_output_matches(expected_version: str, version_output: str) -> bool:
    token_characters = r"0-9A-Za-z._+-"
    return bool(
        re.search(
            rf"(?<![{token_characters}]){re.escape(expected_version)}(?![{token_characters}])",
            version_output,
        )
    )


def collect_tool_checks(toolchain_input: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    toolchain_verified = bool(toolchain_input and toolchain_input.get("status") == "verified")
    evidence = toolchain_input.get("evidence") if toolchain_input else None
    expected_tools = evidence.get("tools") if isinstance(evidence, dict) and isinstance(evidence.get("tools"), dict) else {}
    for tool in REQUIRED_TOOLS:
        resolved = shutil.which(tool)
        add_check(
            checks,
            f"tool.{tool}",
            resolved is not None,
            f"expects {tool} on PATH",
            resolved,
        )
        if not toolchain_verified:
            continue
        expected = expected_tools.get(tool)
        expected_version = expected.get("expected_version") if isinstance(expected, dict) else None
        version_ok, version_output = run_tool_version(resolved) if resolved else (False, "tool is not on PATH")
        add_check(
            checks,
            f"tool_version.{tool}",
            version_ok and _nonempty_string(expected_version) and version_output_matches(expected_version, version_output),
            "expects --version output to contain the toolchain evidence expected_version",
            {"expected_version": expected_version, "output": version_output},
        )
    return checks


def collect_source_root_checks(source_root: Path | None) -> list[dict[str, Any]]:
    if source_root is None:
        checks: list[dict[str, Any]] = []
        add_check(checks, "source_root.provided", False, "requires --source-root for an AOSP checkout")
        return checks
    checks: list[dict[str, Any]] = []
    add_check(checks, "source_root.provided", True, "source root was provided", str(source_root))
    add_check(
        checks,
        "source_root.exists",
        source_root.is_dir(),
        "expects source root directory to exist",
        str(source_root),
    )
    add_check(
        checks,
        "source_root.repo_metadata",
        (source_root / ".repo").is_dir(),
        "expects source root to contain .repo",
        str(source_root / ".repo"),
    )
    add_check(
        checks,
        "source_root.envsetup",
        (source_root / "build" / "envsetup.sh").is_file(),
        "expects source root to contain build/envsetup.sh",
        str(source_root / "build" / "envsetup.sh"),
    )
    return checks


def run_repo_manifest(source_root: Path) -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            ["repo", "manifest", "-r"],
            cwd=source_root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if completed.returncode != 0:
        return False, "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
    return True, completed.stdout


def collect_aosp_manifest_lock_checks(
    requirements: dict[str, Any] | None,
    source_root: Path | None,
    build_mode: str,
) -> list[dict[str, Any]]:
    if not requirements:
        return []
    input_item = next(
        (
            item
            for item in requirements.get("inputs", [])
            if isinstance(item, dict) and item.get("id") == "aosp14_manifest_and_revision_lock"
        ),
        None,
    )
    if not input_item or input_item.get("status") != "verified" or build_mode not in input_item.get("required_for", []):
        return []

    checks: list[dict[str, Any]] = []
    evidence = input_item.get("evidence")
    evidence_issues = _aosp_manifest_evidence_issues(evidence)
    if evidence_issues:
        add_check(
            checks,
            "aosp_manifest_lock.evidence",
            False,
            "; ".join(evidence_issues),
            evidence,
        )
        return checks

    relative_path = Path(evidence["manifest_lock_path"])
    resolved_path: Path | None = None
    path_detail = "expects manifest_lock_path to be a file relative to --source-root"
    if source_root is None or not source_root.is_dir():
        path_ok = False
        path_detail = "requires an existing --source-root to verify manifest_lock_path"
    elif relative_path.is_absolute():
        path_ok = False
        path_detail = "manifest_lock_path must be relative to --source-root"
    else:
        root_path = source_root.resolve()
        candidate = (root_path / relative_path).resolve()
        try:
            candidate.relative_to(root_path)
        except ValueError:
            path_ok = False
            path_detail = "manifest_lock_path must not escape --source-root"
        else:
            resolved_path = candidate
            path_ok = candidate.is_file()
    add_check(
        checks,
        "aosp_manifest_lock.path",
        path_ok,
        path_detail,
        {"manifest_lock_path": str(relative_path), "resolved_path": None if resolved_path is None else str(resolved_path)},
    )

    contents: bytes | None = None
    if path_ok and resolved_path is not None:
        try:
            contents = resolved_path.read_bytes()
        except OSError:
            pass
    actual_sha256 = hashlib.sha256(contents).hexdigest() if contents is not None else None
    add_check(
        checks,
        "aosp_manifest_lock.sha256",
        contents is not None and actual_sha256 == input_item.get("sha256"),
        "expects manifest lock SHA-256 to match the input sha256",
        {"expected": input_item.get("sha256"), "actual": actual_sha256},
    )
    pinned_revision = evidence["pinned_revision"]
    contains_pinned_revision = contents is not None and version_output_matches(
        pinned_revision,
        contents.decode("utf-8", errors="replace"),
    )
    add_check(
        checks,
        "aosp_manifest_lock.pinned_revision",
        contains_pinned_revision,
        "expects manifest lock contents to contain the declared pinned_revision",
        pinned_revision,
    )
    if source_root is None or not source_root.is_dir():
        repo_ok = False
        repo_output = "requires an existing --source-root to run repo manifest -r"
    else:
        repo_ok, repo_output = run_repo_manifest(source_root)
    repo_manifest_sha256 = hashlib.sha256(repo_output.encode("utf-8")).hexdigest() if repo_ok else None
    add_check(
        checks,
        "aosp_manifest_lock.repo_manifest_sha256",
        repo_ok and repo_manifest_sha256 == input_item.get("sha256"),
        "expects repo manifest -r output SHA-256 to match the input sha256",
        {"expected": input_item.get("sha256"), "actual": repo_manifest_sha256, "output": repo_output},
    )
    add_check(
        checks,
        "aosp_manifest_lock.repo_manifest_pinned_revision",
        repo_ok and version_output_matches(pinned_revision, repo_output),
        "expects repo manifest -r output to contain the declared pinned_revision as a complete token",
        pinned_revision,
    )
    return checks


def preflight(
    requirements_path: Path,
    source_root: Path | None = None,
    build_mode: str = "full_source",
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    requirements: dict[str, Any] | None = None
    try:
        requirements = load_requirements(requirements_path)
    except ValueError as exc:
        add_check(checks, "requirements.json", False, str(exc), str(requirements_path))
    else:
        add_check(checks, "requirements.json", True, "requirements JSON parsed", str(requirements_path))
        checks.extend(validate_requirements(requirements, build_mode))

    storage_path = source_root if source_root is not None else Path.cwd()
    toolchain_input = next(
        (
            item
            for item in requirements.get("inputs", [])
            if isinstance(item, dict) and item.get("id") == "reproducible_builder_toolchain_lock"
        ),
        None,
    ) if requirements else None
    checks.extend(collect_host_checks(storage_path))
    checks.extend(collect_tool_checks(toolchain_input))
    checks.extend(collect_source_root_checks(source_root))
    checks.extend(collect_aosp_manifest_lock_checks(requirements, source_root, build_mode))
    required_failures = [item["name"] for item in checks if item["required"] and not item["ok"]]
    return {
        "ok": not required_failures,
        "requirements": str(requirements_path),
        "source_root": None if source_root is None else str(source_root),
        "build_mode": build_mode,
        "checks": checks,
        "required_failures": required_failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only A14 Clean Base build-host preflight.")
    parser.add_argument("--requirements", required=True, type=Path, help="Path to the A14 Clean Base requirements JSON")
    parser.add_argument("--source-root", type=Path, help="Optional AOSP source root to verify")
    parser.add_argument(
        "--build-mode",
        choices=sorted(BUILD_MODES),
        default="full_source",
        help="Build contract to preflight, default: full_source",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON only")
    args = parser.parse_args()

    result = preflight(args.requirements, args.source_root, args.build_mode)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("PASS" if result["ok"] else "FAIL")
        for item in result["checks"]:
            marker = "OK" if item["ok"] else "FAIL"
            print(f"- {marker} {item['name']}: {item['detail']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
