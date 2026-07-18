from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from validate_aif_phone14 import validate_profile, validate_profile_path


PROFILE_DIR = Path(__file__).resolve().parent
PROFILE_PATH = PROFILE_DIR / "aif_phone14.json"


class AifPhone14ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))

    def test_frozen_profile_and_contracts_validate(self):
        report = validate_profile_path(PROFILE_PATH)
        self.assertEqual(report["overall"], {"result": "Passed", "status": "Confirmed"})
        self.assertEqual(report["issues"], [])
        self.assertIn("capability.telephony", report["dependency_sha256"])
        self.assertIn("reference.android14_primary", report["dependency_sha256"])
        self.assertEqual(report["reference_scope"], "summary_only_no_captures")

    def test_oem_identity_claim_is_rejected(self):
        profile = copy.deepcopy(self.profile)
        profile["product"]["model"] = "Xiaomi 14"
        issues = validate_profile(profile, PROFILE_DIR)
        self.assertTrue(any("forbidden OEM" in issue for issue in issues))

    def test_missing_integrity_image_is_rejected(self):
        profile = copy.deepcopy(self.profile)
        profile["partition_model"]["required_images"].remove("vbmeta.img")
        issues = validate_profile(profile, PROFILE_DIR)
        self.assertTrue(any("vbmeta.img" in issue for issue in issues))

    def test_business_app_bundling_is_rejected(self):
        profile = copy.deepcopy(self.profile)
        profile["application_policy"]["xiaohongshu_bundled"] = True
        issues = validate_profile(profile, PROFILE_DIR)
        self.assertIn("application_policy.xiaohongshu_bundled must be false", issues)

    def test_profile_metadata_cannot_self_assert_runtime_pass(self):
        profile = copy.deepcopy(self.profile)
        profile["assertion"]["result"] = "Passed"
        profile["assertion"]["status"] = "Confirmed"
        issues = validate_profile(profile, PROFILE_DIR)
        self.assertTrue(any("cannot claim" in issue for issue in issues))

    def test_schema_rejects_unknown_profile_and_nested_fields(self):
        profile = copy.deepcopy(self.profile)
        profile["oem_compatibility_override"] = True
        profile["product"]["claimed_soc"] = "OEM-only"
        issues = validate_profile(profile, PROFILE_DIR)
        self.assertTrue(any("oem_compatibility_override" in issue for issue in issues))
        self.assertTrue(any("claimed_soc" in issue for issue in issues))

    def test_dependency_path_cannot_escape_repository(self):
        profile = copy.deepcopy(self.profile)
        profile["capability_contracts"]["telephony"] = "../../../etc/passwd"
        issues = validate_profile(profile, PROFILE_DIR)
        self.assertTrue(any("escapes the repository" in issue for issue in issues))


if __name__ == "__main__":
    unittest.main()
