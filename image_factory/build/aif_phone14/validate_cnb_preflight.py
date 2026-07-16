#!/usr/bin/env python3
"""Validate a CNB preflight receipt before an expensive AOSP operation."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def validate(report_path: Path, contract_path: Path, role: str) -> dict[str, object]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    expected_hash = hashlib.sha256(contract_path.read_bytes()).hexdigest()
    if report.get("schema_version") != "aif.cnb-node-preflight/v1":
        errors.append("schema_version")
    if report.get("role") != role:
        errors.append("role")
    if report.get("contract_id") != contract.get("contract_id"):
        errors.append("contract_id")
    if report.get("contract_sha256") != expected_hash:
        errors.append("contract_sha256")
    if report.get("overall") != {"result": "Passed", "status": "Confirmed", "failed_checks": []}:
        errors.append("overall")
    if report.get("safety", {}).get("aosp_source_sync_allowed") is not False:
        errors.append("safety.aosp_source_sync_allowed")
    return {
        "schema_version": "aif.cnb-preflight-validation/v1",
        "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
        "role": role,
        "result": "Passed" if not errors else "Failed",
        "status": "Confirmed",
        "errors": errors,
        "assertion_boundary": (
            "A valid receipt unlocks planning for the next stage only; it does not itself run "
            "repo sync, compile Android, or prove a runtime gate."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument(
        "--contract", type=Path, default=Path(__file__).with_name("cnb_lane_contract.json")
    )
    parser.add_argument("--role", choices=("builder", "runtime-core", "runtime-g12"), required=True)
    args = parser.parse_args()
    result = validate(args.report, args.contract, args.role)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
