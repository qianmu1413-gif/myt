from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

try:
    from .identity_collision_index import IdentityCollisionError, SCHEMA, reserve
    from .identity_validation import (
        IdentityValidationError,
        canonical_sha256,
        validate_deployment_identity,
    )
    from .render_modem_identity import render
except ImportError:
    from identity_collision_index import IdentityCollisionError, SCHEMA, reserve
    from identity_validation import (
        IdentityValidationError,
        canonical_sha256,
        validate_deployment_identity,
    )
    from render_modem_identity import render


def luhn(body: str) -> str:
    total = 0
    for index, character in enumerate(reversed(body)):
        value = int(character)
        if index % 2 == 0:
            value *= 2
            value = value // 10 + value % 10
        total += value
    return str((10 - total % 10) % 10)


def deployment(seed: int) -> dict:
    imei_bodies = (
        "35824005" + f"{seed % 1_000_000:06d}",
        "35824005" + f"{(seed + 500_000) % 1_000_000:06d}",
    )
    imeis = [body + luhn(body) for body in imei_bodies]
    imsi = "46000" + f"{seed % 10_000_000_000:010d}"
    iccid_body = "898600" + f"{seed % 10_000_000_000_000:013d}"
    iccid = iccid_body + luhn(iccid_body)
    national = "138" + f"{seed % 100_000_000:08d}"
    e164 = "+86" + national
    identity = {
        "schema_version": "aif.telephony-identity/v1",
        "identity_class": "factory_generated_ctf",
        "allowed_environment": "authorized_isolated_ctf",
        "profile_id": "aif_phone14",
        "instance_id": f"ctf-{seed}",
        "generation": 0,
        "imei": imeis[0],
        "imei1": imeis[0],
        "imei2": imeis[1],
        "imeis": imeis,
        "imei_slots": [
            {"slot_index": index, "imei": imei, "tac": imei[:8]}
            for index, imei in enumerate(imeis)
        ],
        "imsi": imsi,
        "iccid": iccid,
        "msisdn": e164,
        "msisdn_e164": e164,
        "msisdn_national": national,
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
            "msisdn_e164": e164,
            "msisdn_national": national,
        },
        "operator": {
            "template_id": "cn_ctf_46000_v1",
            "country_iso": "CN",
            "country_calling_code": "+86",
            "mcc": "460",
            "mnc": "00",
            "plmn": "46000",
            "spn": "China Mobile",
            "spn_short": "CMCC",
            "spn_localized_zh_cn": "中国移动",
            "apn": "cmnet",
            "template_only": True,
            "carrier_assignment_claimed": False,
            "network_registration_claimed": False,
        },
        "serial": f"AIF14{seed:012X}",
        "wifi_mac": f"02:00:00:00:{seed // 256 % 256:02x}:{seed % 256:02x}",
        "bluetooth_mac": f"06:00:00:00:{seed // 256 % 256:02x}:{seed % 256:02x}",
        "claims": {
            "physical_device_identity": False,
            "gsma_allocation": False,
            "carrier_assignment": False,
            "radio_registration": False,
            "oem_identity": False,
            "oem_attestation": False,
        },
    }
    refresh_hash(identity)
    return {
        "schema_version": "aif.instance-deployment-input/v1",
        "classification": "restricted_instance_configuration",
        "profile": {
            "id": "aif_phone14",
            "identity_namespace": "historical_aosp_test_baseline",
            "promotion_eligible": False,
        },
        "instance": {
            "id": identity["instance_id"],
            "generation": identity["generation"],
            "identity": identity,
        },
    }


def refresh_hash(identity: dict) -> None:
    identity["identity_sha256"] = canonical_sha256(
        {
            "profile_id": identity["profile_id"],
            "instance_id": identity["instance_id"],
            "generation": identity["generation"],
            "imeis": identity["imeis"],
            "imsi": identity["imsi"],
            "iccid": identity["iccid"],
            "msisdn": identity["msisdn"],
            "serial": identity["serial"],
            "wifi_mac": identity["wifi_mac"],
            "bluetooth_mac": identity["bluetooth_mac"],
        }
    )


def replace_imei(identity: dict, slot: int, value: str) -> None:
    identity["imeis"][slot] = value
    identity["imei_slots"][slot]["imei"] = value
    identity["imei_slots"][slot]["tac"] = value[:8]
    if slot == 0:
        identity["imei"] = value
        identity["imei1"] = value
    else:
        identity["imei2"] = value
    refresh_hash(identity)


class IdentityValidationTests(unittest.TestCase):
    def test_valid_deployment_is_accepted(self):
        value = deployment(1)
        self.assertIs(validate_deployment_identity(value), value["instance"]["identity"])

    def test_tampered_identity_hash_is_rejected(self):
        value = deployment(2)
        value["instance"]["identity"]["serial"] = "AIF14DEADBEEF0000"
        with self.assertRaisesRegex(IdentityValidationError, "identity_sha256"):
            validate_deployment_identity(value)

    def test_wrong_allowed_environment_is_rejected(self):
        value = deployment(3)
        value["instance"]["identity"]["allowed_environment"] = "production"
        with self.assertRaisesRegex(IdentityValidationError, "allowed environment"):
            validate_deployment_identity(value)

    def test_invalid_imei_luhn_is_rejected_even_with_refreshed_hash(self):
        value = deployment(4)
        identity = value["instance"]["identity"]
        replacement = identity["imei1"][:-1] + str((int(identity["imei1"][-1]) + 1) % 10)
        replace_imei(identity, 0, replacement)
        with self.assertRaisesRegex(IdentityValidationError, "IMEI"):
            validate_deployment_identity(value)

    def test_invalid_iccid_luhn_is_rejected_even_with_refreshed_hash(self):
        value = deployment(5)
        identity = value["instance"]["identity"]
        identity["iccid"] = identity["iccid"][:-1] + str(
            (int(identity["iccid"][-1]) + 1) % 10
        )
        identity["sim_profile"]["iccid"] = identity["iccid"]
        refresh_hash(identity)
        with self.assertRaisesRegex(IdentityValidationError, "ICCID"):
            validate_deployment_identity(value)

    def test_operator_and_imsi_mismatch_is_rejected(self):
        value = deployment(6)
        identity = value["instance"]["identity"]
        identity["operator"]["mnc"] = "01"
        identity["operator"]["plmn"] = "46001"
        refresh_hash(identity)
        with self.assertRaisesRegex(IdentityValidationError, "operator"):
            validate_deployment_identity(value)

    def test_imsi_prefix_mismatch_is_rejected_with_refreshed_hash(self):
        value = deployment(7)
        identity = value["instance"]["identity"]
        identity["imsi"] = "46001" + identity["imsi"][5:]
        identity["sim_profile"]["imsi"] = identity["imsi"]
        refresh_hash(identity)
        with self.assertRaisesRegex(IdentityValidationError, "IMSI"):
            validate_deployment_identity(value)

    def test_tampered_operator_name_is_rejected_with_unchanged_hash(self):
        value = deployment(8)
        value["instance"]["identity"]["operator"]["spn"] = "Tampered Carrier"
        with self.assertRaisesRegex(IdentityValidationError, "operator spn"):
            validate_deployment_identity(value)

    def test_non_recipe_tac_is_rejected_with_valid_luhn_and_refreshed_hash(self):
        value = deployment(9)
        identity = value["instance"]["identity"]
        body = "49015420" + identity["imei1"][8:14]
        replace_imei(identity, 0, body + luhn(body))
        with self.assertRaisesRegex(IdentityValidationError, "TAC"):
            validate_deployment_identity(value)

    def test_non_recipe_serial_is_rejected_with_refreshed_hash(self):
        value = deployment(10)
        identity = value["instance"]["identity"]
        identity["serial"] = "AIF14lowercase00"
        refresh_hash(identity)
        with self.assertRaisesRegex(IdentityValidationError, "serial"):
            validate_deployment_identity(value)

    def test_renderer_rejects_tampered_identity_before_creating_output(self):
        value = deployment(11)
        value["instance"]["identity"]["serial"] = "AIF14BAD000000000"
        template_text = """<IccProfile><MF>
<EF id="2FE2"><CCID>0</CCID><SIMIO cmd="B0">144,0,00</SIMIO></EF>
<ADF name="USIM"><EF id="6F07"><CIMI>0</CIMI></EF>
<EF id="6FAD"><SIMIO cmd="B0">144,0,00000003</SIMIO></EF>
<EF id="6F40"><SIMIO cmd="B2">144,0,00</SIMIO></EF></ADF>
</MF></IccProfile>"""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            template = base / "template.xml"
            output = base / "output"
            template.write_text(template_text, encoding="utf-8")
            with self.assertRaisesRegex(IdentityValidationError, "identity_sha256"):
                render(value, template, output)
            self.assertFalse(output.exists())

    def test_renderer_emits_the_r45_lte_profile_without_runtime_rewrite(self):
        value = deployment(15)
        template_text = """<IccProfile><MF>
<EF id="2FE2"><CCID>0</CCID><SIMIO cmd="B0">144,0,00</SIMIO></EF>
<ADF name="USIM"><EF id="6F07"><CIMI>0</CIMI></EF>
<EF id="6FAD"><SIMIO cmd="B0">144,0,00000003</SIMIO></EF>
<EF id="6F40"><SIMIO cmd="B2">144,0,00</SIMIO></EF></ADF>
</MF></IccProfile>"""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            template = base / "template.xml"
            output = base / "output"
            template.write_text(template_text, encoding="utf-8")
            render(value, template, output)
            nvram = json.loads((output / "modem_nvram.json").read_text())
        for instance in nvram["instances"].values():
            self.assertEqual(instance["modem_technoloy"], 32)
            self.assertEqual(instance["preferred_network_mode"], 35)


class CollisionIndexTests(unittest.TestCase):
    def test_cross_slot_imei_collision_is_rejected(self):
        first = deployment(10)
        second = deployment(11)
        replace_imei(
            second["instance"]["identity"],
            0,
            first["instance"]["identity"]["imei2"],
        )
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "identity-index.json"
            reserve(first, index)
            with self.assertRaisesRegex(IdentityCollisionError, "imei"):
                reserve(second, index)

    def test_index_is_v2_idempotent_and_contains_no_raw_identity(self):
        value = deployment(12)
        identity = value["instance"]["identity"]
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "identity-index.json"
            first = reserve(value, index)
            second = reserve(copy.deepcopy(value), index)
            stored = index.read_text(encoding="utf-8")
        self.assertEqual(first["action"], "reserved")
        self.assertEqual(second["action"], "already_reserved")
        self.assertEqual(json.loads(stored)["schema_version"], SCHEMA)
        self.assertNotIn(identity["imei1"], stored)
        self.assertNotIn(identity["imei2"], stored)

    def test_malformed_v2_index_is_rejected(self):
        value = deployment(13)
        malformed = {
            "schema_version": SCHEMA,
            "classification": "restricted_hashed_identity_index",
            "records": {
                "aif_phone14:other:0": {
                    "identity_sha256": "0" * 64,
                    "value_sha256": {},
                }
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "identity-index.json"
            index.write_text(json.dumps(malformed), encoding="utf-8")
            with self.assertRaisesRegex(IdentityCollisionError, "malformed"):
                reserve(value, index)

    def test_v1_index_is_rejected_without_implicit_migration(self):
        value = deployment(14)
        legacy = {
            "schema_version": "aif.identity-collision-index/v1",
            "classification": "restricted_hashed_identity_index",
            "records": {},
        }
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "identity-index.json"
            index.write_text(json.dumps(legacy), encoding="utf-8")
            with self.assertRaisesRegex(IdentityCollisionError, "unsupported schema"):
                reserve(value, index)


if __name__ == "__main__":
    unittest.main()
