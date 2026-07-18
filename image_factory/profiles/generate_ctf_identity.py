#!/usr/bin/env python3
"""Generate a deterministic telephony identity for an authorized CTF instance."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "aif.telephony-identity/v1"
RECIPE_VERSION = "aif.telephony-identity-recipe/v1"
LEGACY_RECIPE_VERSION = "aif.identity-recipe/v1"

_DEFAULT_OPERATOR = {
    "template_id": "cn_ctf_46000_v1",
    "country_iso": "CN",
    "country_calling_code": "+86",
    "mcc": "460",
    "mnc": "00",
    "plmn": "46000",
    "spn": "中国移动",
    "apn": "cmnet",
    "imsi_prefix": "46000",
    "iccid_iin": "898600",
    "msisdn_prefixes": ["134", "135", "136", "137", "138", "139"],
}


def luhn_check_digit_for_body(body: str) -> str:
    """Return the Luhn digit appended to an arbitrary numeric body."""
    if not body or not body.isdigit():
        raise ValueError("Luhn body must contain digits")
    total = 0
    for index, character in enumerate(reversed(body)):
        value = int(character)
        if index % 2 == 0:
            value *= 2
            value = value // 10 + value % 10
        total += value
    return str((10 - total % 10) % 10)


def is_valid_luhn(value: str) -> bool:
    return (
        len(value) >= 2
        and value.isdigit()
        and value[-1] == luhn_check_digit_for_body(value[:-1])
    )


def luhn_check_digit(body: str) -> str:
    """Compatibility helper for the 14-digit IMEI body."""
    if len(body) != 14 or not body.isdigit():
        raise ValueError("IMEI body must contain exactly 14 digits")
    return luhn_check_digit_for_body(body)


def is_valid_imei(value: str) -> bool:
    return len(value) == 15 and is_valid_luhn(value)


def is_valid_iccid(value: str) -> bool:
    return len(value) == 20 and is_valid_luhn(value)


def _require_string(mapping: dict[str, Any], key: str, scope: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{scope} {key} must be non-empty")
    return value


def _validate_operator(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("recipe operator must be an object")
    operator = dict(raw)
    template_id = _require_string(operator, "template_id", "operator")
    country_iso = _require_string(operator, "country_iso", "operator")
    calling_code = _require_string(operator, "country_calling_code", "operator")
    mcc = _require_string(operator, "mcc", "operator")
    mnc = _require_string(operator, "mnc", "operator")
    plmn = _require_string(operator, "plmn", "operator")
    spn = _require_string(operator, "spn", "operator")
    spn_short = operator.get("spn_short", spn)
    spn_localized = operator.get("spn_localized_zh_cn", spn)
    if not isinstance(spn_short, str) or not spn_short:
        raise ValueError("operator spn_short must be non-empty")
    if not isinstance(spn_localized, str) or not spn_localized:
        raise ValueError("operator spn_localized_zh_cn must be non-empty")
    apn = _require_string(operator, "apn", "operator")
    imsi_prefix = _require_string(operator, "imsi_prefix", "operator")
    iccid_iin = _require_string(operator, "iccid_iin", "operator")
    prefixes = operator.get("msisdn_prefixes")

    if country_iso != "CN" or calling_code != "+86":
        raise ValueError("operator must be the bounded CN/+86 CTF template")
    if len(mcc) != 3 or not mcc.isdigit():
        raise ValueError("operator mcc must contain exactly 3 digits")
    if len(mnc) not in (2, 3) or not mnc.isdigit():
        raise ValueError("operator mnc must contain 2 or 3 digits")
    if plmn != mcc + mnc or imsi_prefix != plmn:
        raise ValueError("operator plmn/imsi_prefix must match mcc+mnc")
    if len(iccid_iin) >= 19 or not iccid_iin.isdigit():
        raise ValueError("operator iccid_iin must be a numeric ICCID prefix")
    if not isinstance(prefixes, list) or not prefixes:
        raise ValueError("operator msisdn_prefixes must be a non-empty list")
    if any(
        not isinstance(prefix, str)
        or len(prefix) != 3
        or not prefix.startswith("1")
        or not prefix.isdigit()
        for prefix in prefixes
    ):
        raise ValueError("operator MSISDN prefixes must be 3-digit CN mobile prefixes")

    return {
        "template_id": template_id,
        "country_iso": country_iso,
        "country_calling_code": calling_code,
        "mcc": mcc,
        "mnc": mnc,
        "plmn": plmn,
        "spn": spn,
        "spn_short": spn_short,
        "spn_localized_zh_cn": spn_localized,
        "apn": apn,
        "imsi_prefix": imsi_prefix,
        "iccid_iin": iccid_iin,
        "msisdn_prefixes": list(prefixes),
    }


def _tacs(recipe: dict[str, Any]) -> list[str]:
    raw_tacs = recipe.get("tacs")
    if raw_tacs is None:
        raw_tacs = [recipe.get("tac"), recipe.get("tac")]
    if (
        not isinstance(raw_tacs, list)
        or len(raw_tacs) != 2
        or any(
            not isinstance(tac, str) or len(tac) != 8 or not tac.isdigit()
            for tac in raw_tacs
        )
    ):
        raise ValueError("recipe tacs must contain exactly two 8-digit test TACs")
    return list(raw_tacs)


def _derive_digest(seed: bytes, label: str) -> bytes:
    return hashlib.sha256(seed + b"\0" + label.encode("ascii")).digest()


def _digits(seed: bytes, label: str, width: int) -> str:
    value = int.from_bytes(_derive_digest(seed, label), "big") % (10**width)
    return f"{value:0{width}d}"


def _mac_bytes(seed: bytes, label: str) -> bytearray:
    value = bytearray(_derive_digest(seed, label)[:6])
    value[0] = (value[0] | 0x02) & 0xFE
    return value


def _format_mac(value: bytearray) -> str:
    return ":".join(f"{part:02x}" for part in value)


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def generate_identity(
    recipe: dict[str, Any], instance_id: str, generation: int
) -> dict[str, Any]:
    recipe_version = recipe.get("schema_version")
    if recipe_version not in (RECIPE_VERSION, LEGACY_RECIPE_VERSION):
        raise ValueError(f"unsupported recipe schema: {recipe_version!r}")
    if not isinstance(instance_id, str) or not instance_id.strip():
        raise ValueError("instance_id must be non-empty")
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 0:
        raise ValueError("generation must be a non-negative integer")

    profile_id = _require_string(recipe, "profile_id", "recipe")
    namespace = _require_string(recipe, "namespace", "recipe")
    recipe_id = _require_string(recipe, "recipe_id", "recipe")
    tacs = _tacs(recipe)
    operator = _validate_operator(recipe.get("operator", _DEFAULT_OPERATOR))
    serial_prefix = recipe.get("device_serial_prefix", "AIF14")
    if not isinstance(serial_prefix, str) or not serial_prefix.isalnum():
        raise ValueError("recipe device_serial_prefix must be non-empty alphanumeric")

    seed = "\0".join(
        (namespace, recipe_id, profile_id, instance_id, str(generation))
    ).encode("utf-8")

    if recipe_version == LEGACY_RECIPE_VERSION:
        legacy_material = "\0".join(
            (namespace, profile_id, instance_id, str(generation))
        ).encode("utf-8")
        legacy_digest = hashlib.sha256(legacy_material).digest()
        imei_serials = [
            f"{int.from_bytes(legacy_digest[:8], 'big') % 1_000_000:06d}",
            _digits(seed, "imei/slot1", 6),
        ]
    else:
        imei_serials = [
            _digits(seed, "imei/slot0", 6),
            _digits(seed, "imei/slot1", 6),
        ]
    if tacs[0] + imei_serials[0] == tacs[1] + imei_serials[1]:
        imei_serials[1] = f"{(int(imei_serials[1]) + 1) % 1_000_000:06d}"

    imeis = []
    for tac, imei_serial in zip(tacs, imei_serials):
        body = tac + imei_serial
        imeis.append(body + luhn_check_digit(body))
    assert len(set(imeis)) == 2 and all(is_valid_imei(imei) for imei in imeis)

    imsi_width = 15 - len(operator["imsi_prefix"])
    if imsi_width <= 0:
        raise ValueError("operator imsi_prefix must be shorter than 15 digits")
    imsi = operator["imsi_prefix"] + _digits(seed, "sim/imsi", imsi_width)

    iccid_body_width = 19 - len(operator["iccid_iin"])
    if iccid_body_width <= 0:
        raise ValueError("operator iccid_iin must be shorter than 19 digits")
    iccid_body = operator["iccid_iin"] + _digits(
        seed, "sim/iccid", iccid_body_width
    )
    iccid = iccid_body + luhn_check_digit_for_body(iccid_body)
    assert is_valid_iccid(iccid)

    prefix_digest = _derive_digest(seed, "sim/msisdn-prefix")
    prefix_index = int.from_bytes(prefix_digest[:4], "big") % len(
        operator["msisdn_prefixes"]
    )
    msisdn_national = (
        operator["msisdn_prefixes"][prefix_index]
        + _digits(seed, "sim/msisdn-subscriber", 8)
    )
    msisdn_e164 = operator["country_calling_code"] + msisdn_national

    serial = serial_prefix.upper() + _derive_digest(seed, "device/serial").hex()[:12].upper()
    wifi_bytes = _mac_bytes(seed, "device/wifi-mac")
    bluetooth_bytes = _mac_bytes(seed, "device/bluetooth-mac")
    if wifi_bytes == bluetooth_bytes:
        bluetooth_bytes[-1] ^= 0x01
    wifi_mac = _format_mac(wifi_bytes)
    bluetooth_mac = _format_mac(bluetooth_bytes)

    identity_material = {
        "profile_id": profile_id,
        "instance_id": instance_id,
        "generation": generation,
        "imeis": imeis,
        "imsi": imsi,
        "iccid": iccid,
        "msisdn": msisdn_e164,
        "serial": serial,
        "wifi_mac": wifi_mac,
        "bluetooth_mac": bluetooth_mac,
    }

    public_operator = {
        key: value
        for key, value in operator.items()
        if key not in ("imsi_prefix", "iccid_iin", "msisdn_prefixes")
    }
    public_operator.update(
        {
            "template_only": True,
            "carrier_assignment_claimed": False,
            "network_registration_claimed": False,
        }
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "identity_class": "factory_generated_ctf",
        "allowed_environment": "authorized_isolated_ctf",
        "profile_id": profile_id,
        "instance_id": instance_id,
        "generation": generation,
        "recipe_id": recipe_id,
        "recipe_schema_version": recipe_version,
        "recipe_sha256": _canonical_sha256(recipe),
        "algorithm": "sha256-domain-separated-v1+luhn",
        "imei": imeis[0],
        "imei1": imeis[0],
        "imei2": imeis[1],
        "imeis": imeis,
        "tac": tacs[0],
        "tacs": tacs,
        "imei_serial": imei_serials[0],
        "imei_slots": [
            {
                "slot_index": index,
                "imei": imei,
                "tac": tacs[index],
                "imei_serial": imei_serials[index],
            }
            for index, imei in enumerate(imeis)
        ],
        "imsi": imsi,
        "iccid": iccid,
        "msisdn": msisdn_e164,
        "msisdn_e164": msisdn_e164,
        "msisdn_national": msisdn_national,
        "msisdn_policy": {
            "usage": "internal_device_surface_only",
            "routable_claimed": False,
            "outbound_use_allowed": False,
            "sms_delivery_claimed": False,
        },
        "sim_slot": 0,
        "sim_profile": {
            "slot_index": 0,
            "manifest_state": "inserted",
            "imsi": imsi,
            "iccid": iccid,
            "msisdn_e164": msisdn_e164,
            "msisdn_national": msisdn_national,
        },
        "operator": public_operator,
        "serial": serial,
        "wifi_mac": wifi_mac,
        "bluetooth_mac": bluetooth_mac,
        "identity_sha256": _canonical_sha256(identity_material),
        "claims": {
            "physical_device_identity": False,
            "gsma_allocation": False,
            "carrier_assignment": False,
            "radio_registration": False,
            "oem_identity": False,
            "oem_attestation": False,
        },
        "assertion_status": "Confirmed",
        "runtime_integration": {
            "required_surface": "Radio HAL -> Phone -> IPhoneSubInfo/TelephonyManager",
            "property_fallback_allowed": False,
            "result": "NotRun",
            "status": "Unknown",
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--generation", type=int, default=0)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    recipe_bytes = args.recipe.read_bytes()
    recipe = json.loads(recipe_bytes.decode("utf-8"))
    identity = generate_identity(recipe, args.instance_id, args.generation)
    identity["recipe_file_sha256"] = hashlib.sha256(recipe_bytes).hexdigest()
    rendered = json.dumps(identity, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite restricted identity: {args.output}") from exc
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(rendered)
    receipt = {
        "schema_version": "aif.restricted-output-receipt/v1",
        "kind": "telephony_identity",
        "output_sha256": hashlib.sha256(rendered.encode()).hexdigest(),
        "identity_sha256": identity["identity_sha256"],
        "raw_identifiers_emitted_to_stdout": False,
        "result": "Passed",
        "status": "Confirmed",
    }
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
