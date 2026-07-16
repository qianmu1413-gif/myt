#!/usr/bin/env python3
"""Fail-closed resource discovery for the AIF Phone 14 CNB lanes."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping


GIB = 1024**3
KVM_GET_API_VERSION = 0xAE00
SAFE_CNB_ENVIRONMENT = (
    "CI",
    "CNB",
    "CNB_EVENT",
    "CNB_BRANCH",
    "CNB_BRANCH_SHA",
    "CNB_COMMIT",
    "CNB_REPO_SLUG",
    "CNB_BUILD_ID",
    "CNB_BUILD_WEB_URL",
    "CNB_CPUS",
    "CNB_MEMORY",
    "CNB_PIPELINE_DOCKER_IMAGE",
)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, OSError, UnicodeError):
        return None


def _positive_int(value: str | None) -> int | None:
    if value is None or value == "max":
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def _declared_memory_bytes(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:g|gb|gib)?\s*", value, re.IGNORECASE)
    if not match:
        return None
    gib = float(match.group(1))
    return int(gib * GIB) if gib > 0 else None


def _physical_memory_bytes() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError):
        return None


def _cgroup_memory_limit_bytes() -> int | None:
    candidates = (
        Path("/sys/fs/cgroup/memory.max"),
        Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    )
    limits = [value for path in candidates if (value := _positive_int(_read_text(path)))]
    return min(limits) if limits else None


def _parse_cpuset(value: str | None) -> int | None:
    if not value:
        return None
    cpus: set[int] = set()
    try:
        for item in value.split(","):
            bounds = item.strip().split("-", 1)
            start = int(bounds[0])
            end = int(bounds[-1])
            if start < 0 or end < start:
                return None
            cpus.update(range(start, end + 1))
    except ValueError:
        return None
    return len(cpus) or None


def _cgroup_cpu_quota() -> int | None:
    cpu_max = _read_text(Path("/sys/fs/cgroup/cpu.max"))
    if cpu_max:
        parts = cpu_max.split()
        if len(parts) == 2 and parts[0] != "max":
            quota = _positive_int(parts[0])
            period = _positive_int(parts[1])
            if quota and period:
                return max(1, math.floor(quota / period))
    quota = _positive_int(_read_text(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")))
    period = _positive_int(_read_text(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us")))
    if quota and period:
        return max(1, math.floor(quota / period))
    return None


def _effective_cpu_count() -> tuple[int | None, dict[str, int | None]]:
    visible = os.cpu_count()
    quota = _cgroup_cpu_quota()
    cpuset = _parse_cpuset(
        _read_text(Path("/sys/fs/cgroup/cpuset.cpus.effective"))
        or _read_text(Path("/sys/fs/cgroup/cpuset/cpuset.cpus"))
    )
    candidates = [value for value in (visible, quota, cpuset) if isinstance(value, int)]
    return (min(candidates) if candidates else None), {
        "visible": visible,
        "cgroup_quota": quota,
        "cpuset": cpuset,
    }


def _filesystem_type(path: Path) -> str | None:
    if platform.system() != "Linux":
        return None
    try:
        completed = subprocess.run(
            ["stat", "-f", "-c", "%T", str(path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _probe_kvm(path: Path = Path("/dev/kvm")) -> dict[str, Any]:
    result: dict[str, Any] = {
        "exists": path.exists(),
        "read_write": path.exists() and os.access(path, os.R_OK | os.W_OK),
        "openable": False,
        "api_version": None,
        "error": None,
    }
    if not result["exists"]:
        return result
    descriptor: int | None = None
    try:
        import fcntl

        descriptor = os.open(path, os.O_RDWR | getattr(os, "O_CLOEXEC", 0))
        result["openable"] = True
        result["api_version"] = int(fcntl.ioctl(descriptor, KVM_GET_API_VERSION))
    except (ImportError, OSError, ValueError) as exc:
        result["error"] = {
            "type": type(exc).__name__,
            "errno": getattr(exc, "errno", None),
        }
    finally:
        if descriptor is not None:
            os.close(descriptor)
    return result


def collect_facts(storage_path: Path) -> dict[str, Any]:
    storage_path = storage_path.resolve()
    usage = shutil.disk_usage(storage_path)
    physical_memory = _physical_memory_bytes()
    cgroup_memory = _cgroup_memory_limit_bytes()
    declared_memory = _declared_memory_bytes(os.environ.get("CNB_MEMORY"))
    memory_candidates = [
        value
        for value in (physical_memory, cgroup_memory, declared_memory)
        if isinstance(value, int)
    ]
    effective_cpus, cpu_sources = _effective_cpu_count()
    declared_cpus = _positive_int(os.environ.get("CNB_CPUS"))
    if declared_cpus is not None:
        effective_cpus = min(
            value for value in (effective_cpus, declared_cpus) if isinstance(value, int)
        )
    cpu_sources["cnb_declared"] = declared_cpus
    safe_environment = {
        name: os.environ[name]
        for name in SAFE_CNB_ENVIRONMENT
        if name in os.environ
    }
    return {
        "system": platform.system(),
        "machine": platform.machine().lower(),
        "release": platform.release(),
        "cpu_count": effective_cpus,
        "cpu_sources": cpu_sources,
        "ram_bytes": min(memory_candidates) if memory_candidates else None,
        "memory_sources": {
            "physical_bytes": physical_memory,
            "cgroup_limit_bytes": cgroup_memory,
            "cnb_declared_bytes": declared_memory,
        },
        "free_disk_bytes": usage.free,
        "total_disk_bytes": usage.total,
        "storage_path": str(storage_path),
        "filesystem_type": _filesystem_type(storage_path),
        "kvm": _probe_kvm(),
        "render_nodes": sorted(str(path) for path in Path("/dev/dri").glob("renderD*")),
        "tools": {
            name: shutil.which(name)
            for name in ("bash", "curl", "git", "python3", "repo")
        },
        "cnb_environment": safe_environment,
    }


def _check(check_id: str, passed: bool, observed: Any, required: Any) -> dict[str, Any]:
    return {
        "id": check_id,
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "observed": observed,
        "required": required,
    }


def evaluate(role: str, facts: Mapping[str, Any], contract: Mapping[str, Any]) -> dict[str, Any]:
    rules = contract["roles"][role]
    environment = facts.get("cnb_environment", {})
    checks = [
        _check(
            "provider.CI",
            environment.get("CI") == contract["provider"]["required_environment"]["CI"],
            environment.get("CI"),
            contract["provider"]["required_environment"]["CI"],
        ),
        _check(
            "provider.CNB",
            environment.get("CNB") == contract["provider"]["required_environment"]["CNB"],
            environment.get("CNB"),
            contract["provider"]["required_environment"]["CNB"],
        ),
        _check(
            "provider.event",
            environment.get("CNB_EVENT") in rules["events"],
            environment.get("CNB_EVENT"),
            rules["events"],
        ),
        _check("host.os", facts.get("system") == rules["os"], facts.get("system"), rules["os"]),
        _check(
            "host.architecture",
            facts.get("machine") in rules["architectures"],
            facts.get("machine"),
            rules["architectures"],
        ),
        _check(
            "host.cpu",
            isinstance(facts.get("cpu_count"), int)
            and facts["cpu_count"] >= rules["minimum_cpu_count"],
            facts.get("cpu_count"),
            f">= {rules['minimum_cpu_count']}",
        ),
        _check(
            "host.ram",
            isinstance(facts.get("ram_bytes"), int)
            and facts["ram_bytes"] >= rules["minimum_ram_gib"] * GIB,
            facts.get("ram_bytes"),
            f">= {rules['minimum_ram_gib']} GiB effective",
        ),
        _check(
            "host.disk",
            isinstance(facts.get("free_disk_bytes"), int)
            and facts["free_disk_bytes"] >= rules["minimum_free_disk_gib"] * GIB,
            facts.get("free_disk_bytes"),
            f">= {rules['minimum_free_disk_gib']} GiB free",
        ),
    ]
    if role in {"builder", "builder-cache"}:
        for tool in rules["required_tools"]:
            checks.append(
                _check(
                    f"tool.{tool}",
                    bool(facts.get("tools", {}).get(tool)),
                    facts.get("tools", {}).get(tool),
                    "on PATH",
                )
            )
    else:
        kvm = facts.get("kvm", {})
        checks.append(
            _check(
                "host.kvm",
                kvm.get("openable") is True
                and kvm.get("api_version") == rules["kvm_api_version"],
                kvm,
                f"openable /dev/kvm with API {rules['kvm_api_version']}",
            )
        )
        if rules["render_node_required"]:
            checks.append(
                _check(
                    "host.render_node",
                    bool(facts.get("render_nodes")),
                    facts.get("render_nodes"),
                    "at least one /dev/dri/renderD*",
                )
            )
    failed = [item["id"] for item in checks if item["result"] == "Failed"]
    result: dict[str, Any] = {
        "schema_version": "aif.cnb-node-preflight/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "role": role,
        "checks": checks,
        "overall": {
            "result": "Passed" if not failed else "Failed",
            "status": "Confirmed",
            "failed_checks": failed,
        },
        "safety": contract["safety"],
        "assertion_boundary": (
            "This report proves only the observed CNB node resources. It does not prove that "
            "AOSP was synced or built, that an ARM64 VM booted, or that any Android gate passed."
        ),
    }
    if role == "runtime-core":
        result["g12_acceleration"] = {
            "result": "Passed" if facts.get("render_nodes") else "Failed",
            "status": "Confirmed",
            "observed_render_nodes": facts.get("render_nodes"),
            "assertion_boundary": "A render node alone does not prove gfxstream or 60 Hz rendering.",
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--role",
        choices=("builder", "builder-cache", "runtime-core", "runtime-g12"),
        required=True,
    )
    parser.add_argument("--storage-path", type=Path, default=Path.cwd())
    parser.add_argument(
        "--contract", type=Path, default=Path(__file__).with_name("cnb_lane_contract.json")
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    facts = collect_facts(args.storage_path)
    report = evaluate(args.role, facts, contract)
    report["contract_id"] = contract["contract_id"]
    report["contract_sha256"] = hashlib.sha256(args.contract.read_bytes()).hexdigest()
    report["host"] = facts
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite CNB preflight report: {args.output}") from exc
    print(rendered, end="")
    return 0 if report["overall"]["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
