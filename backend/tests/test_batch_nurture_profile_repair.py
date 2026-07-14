import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402


class BatchNurtureProfileRepairTests(unittest.TestCase):
    def test_detects_default_xhs_nickname_only(self):
        self.assertTrue(BatchNurtureService._is_default_xhs_nickname("小红薯6A1EC999"))
        self.assertTrue(BatchNurtureService._is_default_xhs_nickname("小红书用户1234"))
        self.assertFalse(BatchNurtureService._is_default_xhs_nickname(""))
        self.assertFalse(BatchNurtureService._is_default_xhs_nickname("小红薯爱装修"))
        self.assertFalse(BatchNurtureService._is_default_xhs_nickname("阿宁"))

    def test_profile_repair_requires_matching_user_id_when_expected(self):
        self.assertTrue(BatchNurtureService._profile_repair_allowed(expected_xhs_user_id="123", observed_xhs_user_id="123"))
        self.assertFalse(BatchNurtureService._profile_repair_allowed(expected_xhs_user_id="123", observed_xhs_user_id="456"))
        self.assertFalse(BatchNurtureService._profile_repair_allowed(expected_xhs_user_id="123", observed_xhs_user_id=""))
        self.assertTrue(BatchNurtureService._profile_repair_allowed(expected_xhs_user_id="", observed_xhs_user_id="456"))
        self.assertFalse(BatchNurtureService._profile_repair_allowed(expected_xhs_user_id="", observed_xhs_user_id=""))


if __name__ == "__main__":
    unittest.main()
