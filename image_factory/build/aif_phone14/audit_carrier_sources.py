#!/usr/bin/env python3
"""Verify the pinned Cuttlefish operator and AOSP APN sources for the AIF SIM recipe."""

from __future__ import annotations

import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


APN_COPY_MAPPING = (
    "device/sample/etc/apns-full-conf.xml:"
    "$(TARGET_COPY_OUT_PRODUCT)/etc/apns-conf.xml"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(
    recipe_path: Path,
    operator_path: Path,
    apn_path: Path,
    product_makefile_path: Path,
) -> dict[str, Any]:
    recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    operator = recipe.get("operator", {})
    plmn = operator.get("plmn")
    expected_long = operator.get("spn")
    expected_short = operator.get("spn_short")
    mcc = operator.get("mcc")
    mnc = operator.get("mnc")
    expected_apn = operator.get("apn")

    numeric_root = ET.parse(operator_path).getroot()
    numeric_matches = [
        item for item in numeric_root.findall(".//item") if item.get("numeric") == plmn
    ]
    operator_match = False
    if len(numeric_matches) == 1 and isinstance(numeric_matches[0].text, str):
        alpha = numeric_matches[0].text.split("=", 1)
        operator_match = alpha == [expected_long, expected_short]

    apn_root = ET.parse(apn_path).getroot()
    apn_matches = []
    for item in apn_root.findall(".//apn"):
        types = {part.strip() for part in item.get("type", "").split(",") if part.strip()}
        if (
            item.get("mcc") == mcc
            and item.get("mnc") == mnc
            and item.get("apn") == expected_apn
            and "default" in types
        ):
            apn_matches.append(item)

    product_makefile = product_makefile_path.read_text(encoding="utf-8")

    checks = {
        "operator_numeric_unique_and_alpha_match": operator_match,
        "default_apn_present_for_mcc_mnc": bool(apn_matches),
        "product_apn_copy_mapping_present": APN_COPY_MAPPING in product_makefile,
    }
    passed = all(checks.values())
    return {
        "schema_version": "aif.carrier-source-audit/v1",
        "recipe_sha256": _sha256(recipe_path),
        "numeric_operator_sha256": _sha256(operator_path),
        "apns_conf_sha256": _sha256(apn_path),
        "product_makefile_sha256": _sha256(product_makefile_path),
        "operator_numeric": plmn,
        "checks": checks,
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "runtime_result": "NotRun",
        "runtime_status": "Unknown",
        "assertion_boundary": (
            "Source mappings do not prove SubscriptionManager, selected APN, cell state, "
            "or TRANSPORT_CELLULAR at runtime."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--numeric-operator", type=Path, required=True)
    parser.add_argument("--apns-conf", type=Path, required=True)
    parser.add_argument("--product-makefile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = audit(
        args.recipe,
        args.numeric_operator,
        args.apns_conf,
        args.product_makefile,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite carrier audit: {args.output}") from exc
    print(rendered, end="")
    return 0 if report["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
