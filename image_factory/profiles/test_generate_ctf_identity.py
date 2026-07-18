from __future__ import annotations

import copy
import re
import unittest

from generate_ctf_identity import (
    generate_identity,
    is_valid_iccid,
    is_valid_imei,
    luhn_check_digit,
)


RECIPE = {
    "schema_version": "aif.telephony-identity-recipe/v1",
    "recipe_id": "android14_ctf_telephony_identity_v1",
    "profile_id": "android14_aosp_arm64_device_v1",
    "namespace": "android-image-factory/authorized-ctf/v1",
    "device_serial_prefix": "AIF14",
    "tacs": ["35824005", "35824005"],
    "operator": {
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
    },
}


class CtfIdentityTests(unittest.TestCase):
    def test_luhn_check_digit_round_trip(self):
        synthetic_body = "12345678901234"
        check_digit = luhn_check_digit(synthetic_body)
        self.assertTrue(is_valid_imei(synthetic_body + check_digit))

    def test_same_recipe_profile_instance_and_generation_are_reproducible(self):
        first = generate_identity(RECIPE, "ctf-a14-001", 0)
        second = generate_identity(copy.deepcopy(RECIPE), "ctf-a14-001", 0)
        self.assertEqual(first, second)
        self.assertEqual(first["schema_version"], "aif.telephony-identity/v1")

    def test_recipe_profile_instance_and_generation_are_derivation_inputs(self):
        baseline = generate_identity(RECIPE, "ctf-a14-001", 0)["identity_sha256"]
        changed_recipe = copy.deepcopy(RECIPE)
        changed_recipe["recipe_id"] = "android14_ctf_telephony_identity_v2"
        changed_profile = copy.deepcopy(RECIPE)
        changed_profile["profile_id"] = "android14_aosp_arm64_device_v2"

        variants = [
            generate_identity(changed_recipe, "ctf-a14-001", 0),
            generate_identity(changed_profile, "ctf-a14-001", 0),
            generate_identity(RECIPE, "ctf-a14-002", 0),
            generate_identity(RECIPE, "ctf-a14-001", 1),
        ]
        self.assertTrue(all(item["identity_sha256"] != baseline for item in variants))

    def test_dual_imeis_are_distinct_and_luhn_valid(self):
        identity = generate_identity(RECIPE, "ctf-a14-001", 0)
        self.assertEqual(len(identity["imeis"]), 2)
        self.assertEqual(len(set(identity["imeis"])), 2)
        self.assertTrue(all(is_valid_imei(value) for value in identity["imeis"]))
        self.assertEqual(identity["imei"], identity["imei1"])
        self.assertEqual(identity["imei1"], identity["imeis"][0])
        self.assertEqual(identity["imei2"], identity["imeis"][1])

    def test_cn_operator_imsi_iccid_and_msisdn_are_consistent(self):
        identity = generate_identity(RECIPE, "ctf-a14-001", 0)
        operator = identity["operator"]

        self.assertEqual(operator["country_iso"], "CN")
        self.assertEqual(operator["plmn"], operator["mcc"] + operator["mnc"])
        self.assertRegex(identity["imsi"], r"^46000\d{10}$")
        self.assertRegex(identity["iccid"], r"^898600\d{14}$")
        self.assertTrue(is_valid_iccid(identity["iccid"]))
        self.assertRegex(identity["msisdn_national"], r"^1\d{10}$")
        self.assertEqual(
            identity["msisdn_e164"], "+86" + identity["msisdn_national"]
        )
        self.assertEqual(identity["msisdn"], identity["msisdn_e164"])
        self.assertIn(identity["msisdn_national"][:3], RECIPE["operator"]["msisdn_prefixes"])

    def test_msisdn_is_explicitly_internal_only(self):
        policy = generate_identity(RECIPE, "ctf-a14-001", 0)["msisdn_policy"]
        self.assertEqual(policy["usage"], "internal_device_surface_only")
        self.assertFalse(policy["routable_claimed"])
        self.assertFalse(policy["outbound_use_allowed"])
        self.assertFalse(policy["sms_delivery_claimed"])

    def test_serial_and_macs_are_stable_valid_local_device_values(self):
        identity = generate_identity(RECIPE, "ctf-a14-001", 0)
        self.assertRegex(identity["serial"], r"^AIF14[0-9A-F]{12}$")

        macs = [identity["wifi_mac"], identity["bluetooth_mac"]]
        self.assertEqual(len(set(macs)), 2)
        for mac in macs:
            self.assertTrue(re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac))
            first_octet = int(mac.split(":")[0], 16)
            self.assertEqual(first_octet & 0x01, 0, "MAC must be unicast")
            self.assertEqual(first_octet & 0x02, 0x02, "MAC must be locally administered")

    def test_claims_and_runtime_status_do_not_overstate_implementation(self):
        identity = generate_identity(RECIPE, "ctf-a14-001", 0)
        self.assertTrue(all(value is False for value in identity["claims"].values()))
        self.assertTrue(identity["operator"]["template_only"])
        self.assertFalse(identity["operator"]["carrier_assignment_claimed"])
        self.assertFalse(identity["operator"]["network_registration_claimed"])
        self.assertEqual(identity["runtime_integration"]["result"], "NotRun")
        self.assertEqual(identity["runtime_integration"]["status"], "Unknown")
        self.assertFalse(identity["runtime_integration"]["property_fallback_allowed"])

    def test_legacy_recipe_keeps_stable_valid_primary_imei(self):
        legacy_recipe = {
            "schema_version": "aif.identity-recipe/v1",
            "recipe_id": "android14_ctf_imei_v1",
            "profile_id": "android14_aosp_arm64_device_v1",
            "namespace": "android-image-factory/authorized-ctf/v1",
            "tac": "35824005",
        }
        identity = generate_identity(legacy_recipe, "aif-a14-ctf-candidate-001", 0)
        repeated = generate_identity(legacy_recipe, "aif-a14-ctf-candidate-001", 0)
        self.assertEqual(identity["imei"], repeated["imei"])
        self.assertTrue(is_valid_imei(identity["imei"]))
        self.assertEqual(identity["schema_version"], "aif.telephony-identity/v1")
        self.assertEqual(len(identity["imeis"]), 2)

    def test_invalid_tac_and_operator_mismatch_are_rejected(self):
        invalid_tac = copy.deepcopy(RECIPE)
        invalid_tac["tacs"] = ["123", "35824005"]
        with self.assertRaises(ValueError):
            generate_identity(invalid_tac, "ctf-a14-001", 0)

        inconsistent_operator = copy.deepcopy(RECIPE)
        inconsistent_operator["operator"]["plmn"] = "46001"
        with self.assertRaises(ValueError):
            generate_identity(inconsistent_operator, "ctf-a14-001", 0)


if __name__ == "__main__":
    unittest.main()
