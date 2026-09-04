#!/usr/bin/env python3
"""Validate restricted AIF Phone 14 telephony identity inputs."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any


DEPLOYMENT_SCHEMA = "aif.instance-deployment-input/v1"
IDENTITY_SCHEMA = "aif.telephony-identity/v1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAC_RE = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$")
SERIAL_RE = re.compile(r"^AIF14[0-9A-F]{12}$")
LEGACY_IMEI_TACS = ("35824005", "35824005")
CTF_TAC_NAMESPACE = "aif-authorized-ctf-non-gsma-claim/v1"
FROZEN_PROFILE_TACS = {
    "aif_phone14": ("99001401", "99001402"),
    "magiccloud_182_sm_s9210_v21": ("99001411", "99001412"),
    "magiccloud_162_24053py09c_v21": ("99001421", "99001422"),
    "magiccloud_160_23117rk66c_v21": ("99001431", "99001432"),
    "magiccloud_227_sm_f7210": ("99001441", "99001442"),
    "magiccloud_233_rmx3841": ("99001451", "99001452"),
}

SUPPORTED_OPERATOR_TEMPLATES = {
    "cn_ctf_46000_v1": {
        "country_iso": "CN",
        "country_calling_code": "+86",
        "mcc": "460",
        "mnc": "00",
        "plmn": "46000",
        "apn": "cmnet",
        "spn": "China Mobile",
        "spn_short": "CMCC",
        "spn_localized_zh_cn": "中国移动",
        "imsi_prefix": "46000",
        "iccid_iin": "898600",
        "msisdn_prefixes": ("134", "135", "136", "137", "138", "139"),
    }
}


class IdentityValidationError(ValueError):
    """Raised when restricted deployment identity data is inconsistent."""


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _luhn_check_digit(body: str) -> str:
    if not body or not body.isdigit():
        raise IdentityValidationError("Luhn input must contain digits")
    total = 0
    for index, character in enumerate(reversed(body)):
        value = int(character)
        if index % 2 == 0:
            value *= 2
            value = value // 10 + value % 10
        total += value
    return str((10 - total % 10) % 10)


def _valid_luhn(value: Any, length: int) -> bool:
    return (
        isinstance(value, str)
        and len(value) == length
        and value.isdigit()
        and value[-1] == _luhn_check_digit(value[:-1])
    )


def _object(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise IdentityValidationError(f"{field} must be an object")
    return value


def _string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise IdentityValidationError(f"{field} must be a non-empty string")
    return value


def _integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise IdentityValidationError(f"{field} must be a non-negative integer")
    return value


def _validate_mac(value: Any, field: str) -> str:
    value = _string(value, field)
    if not MAC_RE.fullmatch(value):
        raise IdentityValidationError(f"{field} has an invalid MAC format")
    first_octet = int(value[:2], 16)
    if first_octet & 0x01 or not first_octet & 0x02:
        raise IdentityValidationError(f"{field} must be locally administered unicast")
    return value


def validate_deployment_identity(deployment: dict[str, Any]) -> dict[str, Any]:
    """Return a validated identity or fail before rendering/reservation."""
    if deployment.get("schema_version") != DEPLOYMENT_SCHEMA:
        raise IdentityValidationError("unsupported deployment input schema")
    if deployment.get("classification") != "restricted_instance_configuration":
        raise IdentityValidationError("deployment input is not classified as restricted")

    profile = _object(deployment.get("profile"), "deployment.profile")
    profile_id = _string(profile.get("id"), "deployment.profile.id")
    instance = _object(deployment.get("instance"), "deployment.instance")
    instance_id = _string(instance.get("id"), "deployment.instance.id")
    generation = _integer(instance.get("generation"), "deployment.instance.generation")
    identity = _object(instance.get("identity"), "deployment.instance.identity")

    if identity.get("schema_version") != IDENTITY_SCHEMA:
        raise IdentityValidationError("deployment input has no AIF telephony identity")
    if identity.get("identity_class") != "factory_generated_ctf":
        raise IdentityValidationError("identity class is not factory_generated_ctf")
    if identity.get("allowed_environment") != "authorized_isolated_ctf":
        raise IdentityValidationError("identity allowed environment is invalid")
    if identity.get("profile_id") != profile_id:
        raise IdentityValidationError("identity profile_id does not match deployment profile")
    if identity.get("instance_id") != instance_id:
        raise IdentityValidationError("identity instance_id does not match deployment instance")
    if identity.get("generation") != generation:
        raise IdentityValidationError("identity generation does not match deployment instance")

    imeis = identity.get("imeis")
    if not isinstance(imeis, list) or len(imeis) != 2:
        raise IdentityValidationError("identity must contain exactly two IMEIs")
    if len(set(imeis)) != 2:
        raise IdentityValidationError("identity IMEIs must be distinct")
    if not all(_valid_luhn(value, 15) for value in imeis):
        raise IdentityValidationError("identity contains an invalid IMEI or Luhn digit")
    declared_tacs = profile.get("ctf_tacs")
    if declared_tacs is None:
        if (
            profile.get("identity_namespace") != "historical_aosp_test_baseline"
            or profile.get("promotion_eligible") is not False
        ):
            raise IdentityValidationError("legacy AOSP TACs require an explicit non-promotable namespace")
        supported_tacs = LEGACY_IMEI_TACS
    else:
        frozen_tacs = FROZEN_PROFILE_TACS.get(profile_id)
        if (
            profile.get("ctf_tac_namespace") != CTF_TAC_NAMESPACE
            or frozen_tacs is None
            or not isinstance(declared_tacs, list)
            or len(declared_tacs) != 2
            or len(set(declared_tacs)) != 2
            or any(
                not isinstance(value, str) or len(value) != 8 or not value.isdigit()
                for value in declared_tacs
            )
        ):
            raise IdentityValidationError("deployment profile CTF TAC declaration is invalid")
        supported_tacs = tuple(declared_tacs)
        if supported_tacs != frozen_tacs:
            raise IdentityValidationError("deployment profile CTF TACs do not match the frozen matrix")
    if tuple(value[:8] for value in imeis) != supported_tacs:
        raise IdentityValidationError("identity IMEI TAC is outside the frozen recipe")
    if (
        identity.get("imei") != imeis[0]
        or identity.get("imei1") != imeis[0]
        or identity.get("imei2") != imeis[1]
    ):
        raise IdentityValidationError("identity IMEI aliases do not match the slot list")

    imei_slots = identity.get("imei_slots")
    if not isinstance(imei_slots, list) or len(imei_slots) != 2:
        raise IdentityValidationError("identity must contain two IMEI slot records")
    for index, slot_value in enumerate(imei_slots):
        slot = _object(slot_value, f"identity.imei_slots[{index}]")
        if (
            slot.get("slot_index") != index
            or slot.get("imei") != imeis[index]
            or slot.get("tac") != imeis[index][:8]
        ):
            raise IdentityValidationError("identity IMEI slot record is inconsistent")

    operator = _object(identity.get("operator"), "identity.operator")
    template_id = _string(operator.get("template_id"), "identity.operator.template_id")
    expected_operator = SUPPORTED_OPERATOR_TEMPLATES.get(template_id)
    if expected_operator is None:
        raise IdentityValidationError("identity operator template is unsupported")
    for field in (
        "country_iso",
        "country_calling_code",
        "mcc",
        "mnc",
        "plmn",
        "apn",
        "spn",
        "spn_short",
        "spn_localized_zh_cn",
    ):
        if operator.get(field) != expected_operator[field]:
            raise IdentityValidationError(f"identity operator {field} is inconsistent")
    if operator.get("plmn") != operator.get("mcc", "") + operator.get("mnc", ""):
        raise IdentityValidationError("identity operator PLMN does not match MCC+MNC")
    if (
        operator.get("template_only") is not True
        or operator.get("carrier_assignment_claimed") is not False
        or operator.get("network_registration_claimed") is not False
    ):
        raise IdentityValidationError("identity operator claim boundary is invalid")

    imsi = _string(identity.get("imsi"), "identity.imsi")
    if (
        len(imsi) != 15
        or not imsi.isdigit()
        or not imsi.startswith(expected_operator["imsi_prefix"])
    ):
        raise IdentityValidationError("identity IMSI is inconsistent with the operator")
    iccid = identity.get("iccid")
    if not _valid_luhn(iccid, 20) or not iccid.startswith(expected_operator["iccid_iin"]):
        raise IdentityValidationError("identity ICCID is invalid or inconsistent with the operator")

    national = _string(identity.get("msisdn_national"), "identity.msisdn_national")
    e164 = _string(identity.get("msisdn_e164"), "identity.msisdn_e164")
    if (
        len(national) != 11
        or not national.isdigit()
        or national[:3] not in expected_operator["msisdn_prefixes"]
        or e164 != expected_operator["country_calling_code"] + national
        or identity.get("msisdn") != e164
    ):
        raise IdentityValidationError("identity MSISDN is inconsistent with the operator")

    sim_profile = _object(identity.get("sim_profile"), "identity.sim_profile")
    if (
        identity.get("sim_slot") != 0
        or sim_profile.get("slot_index") != 0
        or sim_profile.get("manifest_state") != "inserted"
        or sim_profile.get("imsi") != imsi
        or sim_profile.get("iccid") != iccid
        or sim_profile.get("msisdn_e164") != e164
        or sim_profile.get("msisdn_national") != national
    ):
        raise IdentityValidationError("identity SIM profile is inconsistent")

    msisdn_policy = _object(identity.get("msisdn_policy"), "identity.msisdn_policy")
    if (
        msisdn_policy.get("usage") != "internal_device_surface_only"
        or msisdn_policy.get("routable_claimed") is not False
        or msisdn_policy.get("outbound_use_allowed") is not False
        or msisdn_policy.get("sms_delivery_claimed") is not False
    ):
        raise IdentityValidationError("identity MSISDN policy is unsafe")

    serial = _string(identity.get("serial"), "identity.serial")
    if not SERIAL_RE.fullmatch(serial):
        raise IdentityValidationError("identity serial is outside the frozen recipe")
    wifi_mac = _validate_mac(identity.get("wifi_mac"), "identity.wifi_mac")
    bluetooth_mac = _validate_mac(identity.get("bluetooth_mac"), "identity.bluetooth_mac")
    if wifi_mac == bluetooth_mac:
        raise IdentityValidationError("identity Wi-Fi and Bluetooth MACs must be distinct")

    claims = _object(identity.get("claims"), "identity.claims")
    required_claims = (
        "physical_device_identity",
        "gsma_allocation",
        "carrier_assignment",
        "radio_registration",
        "oem_identity",
        "oem_attestation",
    )
    if any(claims.get(field) is not False for field in required_claims):
        raise IdentityValidationError("identity contains an unsupported physical or OEM claim")

    expected_hash = canonical_sha256(
        {
            "profile_id": profile_id,
            "instance_id": instance_id,
            "generation": generation,
            "imeis": imeis,
            "imsi": imsi,
            "iccid": iccid,
            "msisdn": e164,
            "serial": serial,
            "wifi_mac": wifi_mac,
            "bluetooth_mac": bluetooth_mac,
        }
    )
    observed_hash = identity.get("identity_sha256")
    if not isinstance(observed_hash, str) or not SHA256_RE.fullmatch(observed_hash):
        raise IdentityValidationError("identity_sha256 has an invalid format")
    if observed_hash != expected_hash:
        raise IdentityValidationError("identity_sha256 does not match the identity material")
    return identity
