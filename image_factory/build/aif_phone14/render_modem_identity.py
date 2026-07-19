#!/usr/bin/env python3
"""Render restricted Cuttlefish modem/SIM inputs from an AIF deployment input."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

try:
    from .identity_validation import validate_deployment_identity
except ImportError:
    from identity_validation import validate_deployment_identity


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _swap_bcd(digits: str) -> str:
    if not digits.isdigit():
        raise ValueError("BCD input must contain digits only")
    if len(digits) % 2:
        digits += "F"
    return "".join(digits[index + 1] + digits[index] for index in range(0, len(digits), 2))


def _find_unique(root: ET.Element, expression: str) -> ET.Element:
    matches = root.findall(expression)
    if len(matches) != 1:
        raise ValueError(f"expected one XML node for {expression!r}, found {len(matches)}")
    return matches[0]


def _msisdn_record(national: str) -> str:
    if len(national) != 11 or not national.isdigit():
        raise ValueError("AIF Phone 14 national MSISDN must contain 11 digits")
    alpha_identifier = "F" * 28
    bcd_national = _swap_bcd(national)
    footer = "08" + "91" + "68" + bcd_national
    footer += "F" * (28 - len(footer))
    if len(footer) != 28:
        raise AssertionError("MSISDN footer must be 14 bytes")
    return alpha_identifier + footer


def _set_mnc_length(simio_response: str | None, mnc_length: int) -> str:
    if mnc_length not in (2, 3):
        raise ValueError("SIM MNC length must be 2 or 3 digits")
    if not isinstance(simio_response, str):
        raise ValueError("EF_AD SIMIO response is missing")
    parts = simio_response.split(",")
    if len(parts) != 3 or parts[:2] != ["144", "0"]:
        raise ValueError("EF_AD SIMIO response has an unexpected status")
    payload = parts[2]
    if len(payload) != 8 or any(character not in "0123456789abcdefABCDEF" for character in payload):
        raise ValueError("EF_AD SIMIO payload must contain exactly four bytes")
    return f"144,0,{payload[:-2]}{mnc_length:02X}"


def _spn_record(spn: str) -> str:
    try:
        encoded = spn.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("SIM SPN must use the bounded ASCII profile") from exc
    if not encoded or len(encoded) > 16:
        raise ValueError("SIM SPN must contain 1 to 16 bytes")
    return "00" + encoded.hex().upper() + "FF" * (16 - len(encoded))


def render(deployment: dict[str, Any], template: Path, output_dir: Path) -> dict[str, Any]:
    identity = validate_deployment_identity(deployment)
    imeis = identity["imeis"]

    tree = ET.parse(template)
    root = tree.getroot()
    if root.tag != "IccProfile":
        raise ValueError("Cuttlefish SIM template root must be IccProfile")

    iccid = identity["iccid"]
    imsi = identity["imsi"]
    national = identity["msisdn_national"]
    iccid_ef = _find_unique(root, ".//EF[@id='2FE2']")
    ccid = _find_unique(iccid_ef, "./CCID")
    ccid.text = iccid
    iccid_read = _find_unique(iccid_ef, "./SIMIO[@cmd='B0']")
    iccid_read.text = "144,0," + _swap_bcd(iccid)

    imsi_ef = _find_unique(root, ".//EF[@id='6F07']")
    _find_unique(imsi_ef, "./CIMI").text = imsi
    mnc = identity["operator"]["mnc"]
    ef_ad = _find_unique(root, ".//EF[@id='6FAD']")
    ef_ad_read = _find_unique(ef_ad, "./SIMIO[@cmd='B0']")
    ef_ad_read.text = _set_mnc_length(ef_ad_read.text, len(mnc))
    spn = identity["operator"]["spn_short"]
    usim = _find_unique(root, ".//ADF[@name='USIM']")
    existing_spn = usim.findall("./EF[@id='6F46']")
    if len(existing_spn) > 1:
        raise ValueError("SIM template contains duplicate EF_SPN files")
    if existing_spn:
        spn_ef = existing_spn[0]
        spn_read = _find_unique(spn_ef, "./SIMIO[@cmd='B0']")
    else:
        spn_ef = ET.SubElement(
            usim,
            "EF",
            {"name": "EF_SPN", "id": "6F46", "structure": "transparent"},
        )
        spn_fcp = ET.SubElement(
            spn_ef,
            "SIMIO",
            {"cmd": "C0", "p1": "0", "p2": "0", "p3": "F", "data": ""},
        )
        spn_fcp.text = "144,0,62178202412183026F468A01058B036F060180020011880118"
        spn_read = ET.SubElement(
            spn_ef,
            "SIMIO",
            {"cmd": "B0", "p1": "0", "p2": "0", "p3": "11", "data": ""},
        )
    spn_read.text = "144,0," + _spn_record(spn)
    msisdn_ef = _find_unique(root, ".//EF[@id='6F40']")
    msisdn_read = _find_unique(msisdn_ef, "./SIMIO[@cmd='B2']")
    msisdn_read.text = "144,0," + _msisdn_record(national)

    modem_identity = {
        "schema_version": "aif.cuttlefish-modem-identity/v1",
        "classification": "restricted_instance_configuration",
        "instance_id": deployment["instance"]["id"],
        "generation": deployment["instance"]["generation"],
        "identity_sha256": identity["identity_sha256"],
        "modems": [
            {"modem_id": 0, "imei": imeis[0]},
            {"modem_id": 1, "imei": imeis[1]},
        ],
        "sim": {
            "slot": 0,
            "profile": "iccprofile_for_sim0.xml",
            "operator_numeric": identity["operator"]["plmn"],
            "operator_alpha_long": identity["operator"]["spn"],
            "operator_alpha_short": identity["operator"]["spn_short"],
            "operator_alpha_localized_zh_cn": identity["operator"]["spn_localized_zh_cn"],
            "mnc_length": len(mnc),
            "sim_spn": spn,
            "default_apn": identity["operator"]["apn"],
        },
        "external_msisdn_use_allowed": False,
    }
    nvram = {
        "instances": {
            "0": {
                "network_selection_mode": 0,
                "operator_numeric": identity["operator"]["plmn"],
                "modem_technoloy": 32,
                "preferred_network_mode": 35,
                "emergency_mode": False,
            },
            "1": {
                "network_selection_mode": 0,
                "operator_numeric": identity["operator"]["plmn"],
                "modem_technoloy": 32,
                "preferred_network_mode": 35,
                "emergency_mode": False,
            },
        }
    }
    if output_dir.exists() or output_dir.is_symlink():
        raise FileExistsError(f"refusing to overwrite modem input directory: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=str(output_dir.parent))
    )
    try:
        sim_path = temporary / "iccprofile_for_sim0.xml"
        tree.write(sim_path, encoding="utf-8", xml_declaration=True)
        identity_path = temporary / "aif_modem_identity.json"
        identity_path.write_text(
            json.dumps(modem_identity, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        nvram_path = temporary / "modem_nvram.json"
        nvram_path.write_text(json.dumps(nvram, indent=2) + "\n", encoding="utf-8")
        for path in (identity_path, sim_path, nvram_path):
            os.chmod(path, 0o600)
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
        os.replace(temporary, output_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    identity_path = output_dir / "aif_modem_identity.json"
    sim_path = output_dir / "iccprofile_for_sim0.xml"
    nvram_path = output_dir / "modem_nvram.json"
    return {
        "schema_version": "aif.modem-input-render/v1",
        "classification": "sanitized_evidence",
        "source_identity_sha256": identity["identity_sha256"],
        "outputs": {
            path.name: {"sha256": _sha256(path), "size_bytes": path.stat().st_size}
            for path in (identity_path, sim_path, nvram_path)
        },
        "runtime_environment": {
            "AIF_MODEM_IDENTITY_FILE": "aif_modem_identity.json",
            "AIF_ICC_PROFILE_DIR": ".",
            "AIF_MODEM_NVRAM_FILE": "modem_nvram.json",
        },
        "result": "Passed",
        "status": "Confirmed",
        "runtime_integration": {"result": "NotRun", "status": "Unknown"},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-input", type=Path, required=True)
    parser.add_argument("--icc-template", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    deployment = json.loads(args.deployment_input.read_text(encoding="utf-8"))
    report = render(deployment, args.icc_template, args.output_dir)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report:
        try:
            with args.report.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite report: {args.report}") from exc
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
