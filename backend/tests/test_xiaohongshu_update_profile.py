import sys
import unittest
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import xiaohongshu_update_profile as update_profile  # noqa: E402


class XiaohongshuUpdateProfileTests(unittest.TestCase):
    def test_quick_precheck_fails_fast_without_slow_profile_summary(self):
        class FakeClock:
            def __init__(self):
                self.now = 0.0

            def time(self):
                self.now += 0.2
                return self.now

            def sleep(self, seconds):
                self.now += float(seconds or 0)

        class FakeDevice:
            def dump_hierarchy(self):
                return "<hierarchy><node text='首页' /></hierarchy>"

        clock = FakeClock()
        ensure_calls = []

        with mock.patch.object(update_profile.time, "time", new=clock.time), \
             mock.patch.object(update_profile.time, "sleep", new=clock.sleep), \
             mock.patch.object(update_profile, "_close_avatar_share_prompt_if_present", return_value=False), \
             mock.patch.object(update_profile, "ensure_own_profile_for_profile_edit", side_effect=lambda *args, **kwargs: ensure_calls.append(kwargs) or False), \
             mock.patch.object(update_profile, "extract_profile_summary", side_effect=AssertionError("slow profile summary should not run in quick precheck")):
            with self.assertRaisesRegex(RuntimeError, "当前页不是自己的个人主页|未能进入个人主页"):
                update_profile._quick_collect_profile_for_precheck(FakeDevice(), timeout_seconds=1.0)

        self.assertGreaterEqual(len(ensure_calls), 1)
        self.assertLess(clock.now, 2.5)

    def test_precheck_failure_continues_to_profile_edit_flow(self):
        class FakeDevice:
            def screenshot(self, path):
                return True

        changed = {"done": False}

        def fake_extract_profile_summary(device):
            if not changed["done"]:
                raise AssertionError("slow profile summary should not run before editing")
            return {
                "nickname": "思雨",
                "xhs_user_id": "95852914966",
                "avatar_desc": "",
            }

        def fake_change_nickname(device, nickname):
            changed["done"] = True

        with mock.patch.object(update_profile, "ensure_adb_path", return_value=None), \
             mock.patch.object(update_profile, "connect_device", return_value=(FakeDevice(), None)), \
             mock.patch.object(update_profile, "start_xiaohongshu", return_value=True), \
             mock.patch.object(update_profile, "handle_system_dialogs", return_value=None), \
             mock.patch.object(update_profile, "account_ban_prompt_texts", return_value=[]), \
             mock.patch.object(update_profile, "security_protection_prompt_visible", return_value=False), \
             mock.patch.object(update_profile, "_close_avatar_share_prompt_if_present", return_value=False), \
             mock.patch.object(update_profile, "_quick_collect_profile_for_precheck", side_effect=RuntimeError("quick precheck miss")), \
             mock.patch.object(update_profile, "change_nickname", side_effect=fake_change_nickname), \
             mock.patch.object(update_profile, "is_edit_profile_xml", return_value=False), \
             mock.patch.object(update_profile, "extract_profile_summary", side_effect=fake_extract_profile_summary), \
             mock.patch.object(update_profile.time, "sleep", return_value=None):
            result = update_profile.run(
                cloud_ip="192.168.2.106",
                adb_port="30000",
                nickname="思雨",
                avatar_path=Path("/tmp/avatar.jpg"),
                remote_album_dir="/sdcard/DCIM/CodexProfile",
                skip_avatar=True,
                skip_nickname=False,
            )

        self.assertTrue(result["success"])
        self.assertTrue(changed["done"])
        self.assertFalse(result["profile_precheck"]["success"])
        self.assertEqual(result["persisted_profile"]["nickname"], "思雨")


if __name__ == "__main__":
    unittest.main()
