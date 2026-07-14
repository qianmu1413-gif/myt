import os
import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.cloud_restore_manager import CloudRestoreManager  # noqa: E402


class CloudRestoreManagerGateTests(unittest.TestCase):
    def test_target_index_guard_blocks_exited_residue_by_default(self):
        guard = CloudRestoreManager._build_target_index_guard(
            {
                "reusable": True,
                "running_items": [],
                "all_items": [
                    {
                        "name": "old-restore",
                        "status": "exited",
                        "indexNum": 1,
                    }
                ],
            },
            target_index=1,
            host_api_url="http://192.168.2.125:8000",
            allow_dirty_target_index=False,
        )

        self.assertTrue(guard["blocked"])
        self.assertFalse(guard["clean"])
        self.assertIn("历史云机残留", guard["summary"])

    def test_target_index_guard_respects_upstream_reusable_flag(self):
        guard = CloudRestoreManager._build_target_index_guard(
            {
                "reusable": False,
                "running_items": [],
                "all_items": [],
            },
            target_index=1,
            host_api_url="http://192.168.2.125:8000",
            allow_dirty_target_index=True,
        )

        self.assertTrue(guard["blocked"])
        self.assertIn("上游复用检查未通过", guard["summary"])

    def test_target_index_guard_allows_explicit_dirty_override(self):
        guard = CloudRestoreManager._build_target_index_guard(
            {
                "reusable": True,
                "running_items": [],
                "all_items": [
                    {
                        "name": "old-restore",
                        "status": "exited",
                        "indexNum": 1,
                    }
                ],
            },
            target_index=1,
            host_api_url="http://192.168.2.125:8000",
            allow_dirty_target_index=True,
        )

        self.assertFalse(guard["blocked"])
        self.assertFalse(guard["clean"])

    def test_restored_xhs_snapshot_gate_blocks_missing_mmkv_and_owner(self):
        guard = CloudRestoreManager._build_restored_xhs_snapshot_gate(
            {
                "status": "success",
                "has_owner_profile": False,
                "owner_profile": {},
                "stats": {"mmkv": {"selected": 0}},
            }
        )

        self.assertTrue(guard["blocked"])
        self.assertIn("MMKV", guard["summary"])
        self.assertIn("owner_profile", guard["summary"])

    def test_restored_xhs_snapshot_gate_requires_stable_owner_id(self):
        guard = CloudRestoreManager._build_restored_xhs_snapshot_gate(
            {
                "status": "success",
                "has_owner_profile": True,
                "owner_profile": {"owner_name": "emo"},
                "stats": {"mmkv": {"selected": 8}},
            }
        )

        self.assertTrue(guard["blocked"])
        self.assertIn("owner_profile", guard["summary"])

    def test_restored_xhs_snapshot_gate_accepts_full_first_frame(self):
        guard = CloudRestoreManager._build_restored_xhs_snapshot_gate(
            {
                "status": "success",
                "has_owner_profile": True,
                "owner_profile": {"owner_red_id": "49392747350"},
                "stats": {"mmkv": {"selected": 8}},
            }
        )

        self.assertFalse(guard["blocked"])
        self.assertEqual(guard["status"], "passed")


if __name__ == "__main__":
    unittest.main()
