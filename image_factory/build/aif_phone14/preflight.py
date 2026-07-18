#!/usr/bin/env python3
"""Read-only builder/runtime gate for the AIF Phone 14 canonical lane."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping


def _memory_bytes() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError):
        return None


def _check(check_id: str, passed: bool, observed: Any, required: Any) -> dict[str, Any]:
    return {
        "id": check_id,
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "observed": observed,
        "required": required,
    }


def collect_host_facts(storage_path: Path) -> dict[str, Any]:
    usage = shutil.disk_usage(storage_path)
    render_nodes = sorted(str(path) for path in Path("/dev/dri").glob("renderD*"))
    kvm = Path("/dev/kvm")
    tools = {
        name: shutil.which(name)
        for name in ("adb", "bash", "cvd", "git", "launch_cvd", "python3", "repo")
    }
    return {
        "system": platform.system(),
        "machine": platform.machine().lower(),
        "release": platform.release(),
        "cpu_count": os.cpu_count(),
        "ram_bytes": _memory_bytes(),
        "free_disk_bytes": usage.free,
        "storage_path": str(storage_path.resolve()),
        "kvm": {
            "exists": kvm.exists(),
            "read_write": kvm.exists() and os.access(kvm, os.R_OK | os.W_OK),
        },
        "render_nodes": render_nodes,
        "tools": tools,
    }


def evaluate(role: str, facts: Mapping[str, Any], contract: Mapping[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    if role == "builder":
        rules = contract["builder"]
        checks.extend(
            [
                _check("host.os", facts.get("system") == rules["os"], facts.get("system"), rules["os"]),
                _check(
                    "host.architecture",
                    facts.get("machine") in {"x86_64", "amd64"},
                    facts.get("machine"),
                    rules["architecture"],
                ),
                _check(
                    "host.ram",
                    isinstance(facts.get("ram_bytes"), int)
                    and facts["ram_bytes"] >= rules["minimum_ram_gib"] * 1024**3,
                    facts.get("ram_bytes"),
                    f">= {rules['minimum_ram_gib']} GiB",
                ),
                _check(
                    "host.disk",
                    isinstance(facts.get("free_disk_bytes"), int)
                    and facts["free_disk_bytes"] >= rules["minimum_free_disk_gib"] * 1024**3,
                    facts.get("free_disk_bytes"),
                    f">= {rules['minimum_free_disk_gib']} GiB free",
                ),
            ]
        )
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
        rules = contract["runtime"]
        checks.extend(
            [
                _check("host.os", facts.get("system") == rules["os"], facts.get("system"), rules["os"]),
                _check(
                    "host.architecture",
                    facts.get("machine") in {"arm64", "aarch64"},
                    facts.get("machine"),
                    rules["architecture"],
                ),
                _check(
                    "host.kvm",
                    facts.get("kvm", {}).get("read_write") is True,
                    facts.get("kvm"),
                    "read/write /dev/kvm",
                ),
                _check(
                    "host.render_node",
                    bool(facts.get("render_nodes")),
                    facts.get("render_nodes"),
                    "at least one /dev/dri/renderD* for G12",
                ),
                _check(
                    "tool.adb",
                    bool(facts.get("tools", {}).get("adb")),
                    facts.get("tools", {}).get("adb"),
                    "on PATH",
                ),
                _check(
                    "tool.cuttlefish",
                    bool(facts.get("tools", {}).get("cvd") or facts.get("tools", {}).get("launch_cvd")),
                    facts.get("tools", {}).get("cvd") or facts.get("tools", {}).get("launch_cvd"),
                    "cvd or launch_cvd on PATH",
                ),
            ]
        )
    failed = [item["id"] for item in checks if item["result"] == "Failed"]
    return {
        "schema_version": "aif.host-preflight/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "role": role,
        "checks": checks,
        "overall": {
            "result": "Passed" if not failed else "Failed",
            "status": "Confirmed",
            "failed_checks": failed,
        },
        "assertion_boundary": (
            "Host eligibility does not prove an Android image was built, signed, booted or passed a device gate."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("builder", "runtime"), required=True)
    parser.add_argument("--storage-path", type=Path, default=Path.cwd())
    parser.add_argument(
        "--contract",
        type=Path,
        default=Path(__file__).with_name("build_contract.json"),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    facts = collect_host_facts(args.storage_path)
    report = evaluate(args.role, facts, contract)
    report["contract_id"] = contract.get("contract_id")
    report["contract_sha256"] = hashlib.sha256(args.contract.read_bytes()).hexdigest()
    report["host"] = facts
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite preflight report: {args.output}") from exc
    print(rendered, end="")
    return 0 if report["overall"]["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
