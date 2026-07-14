import sys
import unittest
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import xiaohongshu_mobile_common as common  # noqa: E402


class XiaohongshuMobileCommonTests(unittest.TestCase):
    def test_start_xiaohongshu_preserves_natural_permissions_by_default(self):
        class FakeDevice:
            def __init__(self):
                self.commands = []

            def app_current(self):
                return {}

            def shell(self, command):
                self.commands.append(command)
                return ""

        device = FakeDevice()
        with mock.patch.object(common, "wake_and_unlock_device"), \
             mock.patch.object(common, "ensure_xhs_permissions_pregranted") as pregrant, \
             mock.patch.object(common, "handle_system_dialogs"), \
             mock.patch.object(common, "recover_xhs_navigation_surface", return_value=True), \
             mock.patch.object(common.time, "sleep", return_value=None):
            self.assertTrue(common.start_xiaohongshu(device))

        pregrant.assert_not_called()
        self.assertTrue(any(command.startswith("am start -W") for command in device.commands))

    def test_start_xiaohongshu_can_pregrant_only_with_explicit_opt_in(self):
        class FakeDevice:
            def app_current(self):
                return {}

            def shell(self, _command):
                return ""

        device = FakeDevice()
        with mock.patch.object(common, "wake_and_unlock_device"), \
             mock.patch.object(common, "ensure_xhs_permissions_pregranted") as pregrant, \
             mock.patch.object(common, "handle_system_dialogs"), \
             mock.patch.object(common, "recover_xhs_navigation_surface", return_value=True), \
             mock.patch.object(common.time, "sleep", return_value=None):
            self.assertTrue(common.start_xiaohongshu(device, pregrant_permissions=True))

        pregrant.assert_called_once_with(device)

    def test_connect_device_recovers_when_health_check_goes_offline(self):
        class FakeU2:
            def __init__(self):
                self.calls = 0

            def connect(self, serial):
                self.calls += 1
                return object()

        fake_u2 = FakeU2()
        wake_calls = []

        def fake_wake(device, retries=2):
            wake_calls.append(device)
            if len(wake_calls) == 1:
                raise RuntimeError("device offline")
            return True

        with mock.patch.object(common, "_require_uiautomator2", return_value=fake_u2), \
             mock.patch.object(common, "wake_and_unlock_device", side_effect=fake_wake), \
             mock.patch.object(common, "ensure_hierarchy_ready", return_value="<hierarchy />"), \
             mock.patch.object(common, "_repair_uiautomator_runtime", return_value=None) as repair, \
             mock.patch.object(common.time, "sleep", return_value=None):
            device, adb_device = common.connect_device("192.168.2.125", "30200")

        self.assertIsNotNone(device)
        self.assertEqual(adb_device, "192.168.2.125:30200")
        self.assertEqual(fake_u2.calls, 2)
        repair.assert_called_once_with("192.168.2.125:30200")

    def test_open_edit_profile_force_restarts_after_two_shell_stalls(self):
        class FakeDevice:
            def __init__(self):
                self.restart_calls = 0

            def dump_hierarchy(self):
                return "<hierarchy />"

        fake_device = FakeDevice()
        times = [0.0]

        def fake_time():
            times[0] += 1.0
            return times[0]

        click_states = iter(["shell", "shell", "loaded"])

        with mock.patch.object(common.time, "time", side_effect=fake_time), \
             mock.patch.object(common.time, "sleep", return_value=None), \
             mock.patch.object(common, "assert_no_security_protection_prompt", return_value=None), \
             mock.patch.object(common, "is_edit_profile_loaded_xml", return_value=False), \
             mock.patch.object(common, "is_edit_profile_blank_xml", return_value=False), \
             mock.patch.object(common, "ensure_own_profile_for_profile_edit", return_value=True), \
             mock.patch.object(common, "_click_edit_profile_entry", side_effect=lambda *args, **kwargs: next(click_states)), \
             mock.patch.object(common, "_wait_edit_profile_loaded_or_shell", return_value="none"), \
             mock.patch.object(common, "_leave_blank_edit_profile", return_value=None), \
             mock.patch.object(common, "_recover_own_profile_after_blank_edit_profile", return_value=True), \
             mock.patch.object(common, "_restart_xhs_after_blank_edit_profile", side_effect=lambda d: setattr(d, "restart_calls", d.restart_calls + 1)), \
             mock.patch.object(common, "log", return_value=None):
            self.assertTrue(common.open_edit_profile(fake_device))

        self.assertEqual(fake_device.restart_calls, 1)


if __name__ == "__main__":
    unittest.main()
