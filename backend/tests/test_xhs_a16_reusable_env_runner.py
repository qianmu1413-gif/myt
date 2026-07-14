import sys
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.xhs_a16_reusable_env_runner import (  # noqa: E402
    CommandResult,
    classify_failures,
    parse_phone_surface_probe,
    run_a16_runtime_once,
    run_phone_baseline_once,
    run_preflight,
    wait_for_phone_surface,
)


class XHSA16ReusableEnvRunnerTests(unittest.TestCase):
    def test_runtime_once_disables_cpufreq_overmounts_and_uses_found_script(self):
        captured = {}

        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            if command.startswith("for p in "):
                return CommandResult(args=[], returncode=0, stdout="/data/local/myt-v3-runtime-fix.sh\n", stderr="")
            captured["command"] = command
            captured["timeout"] = timeout
            return CommandResult(args=[], returncode=0, stdout="", stderr="")

        with patch("tools.xhs_a16_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = run_a16_runtime_once("adb", "192.168.2.125:30100", use_su=True, timeout=77)

        self.assertTrue(result.ok)
        self.assertIn("su -c", captured["command"])
        self.assertIn("MYT_ENABLE_CPUFREQ_PROFILE=0", captured["command"])
        self.assertIn("MYT_DISABLE_CPUFREQ_WHOLE_TREE=1", captured["command"])
        self.assertIn("/data/local/myt-v3-runtime-fix.sh", captured["command"])
        self.assertEqual(captured["timeout"], 77)

    def test_runtime_once_reports_missing_script_without_shelling_empty_path(self):
        with patch(
            "tools.xhs_a16_reusable_env_runner.adb_shell",
            return_value=CommandResult(args=[], returncode=1, stdout="", stderr=""),
        ):
            result = run_a16_runtime_once("adb", "serial", use_su=True, timeout=77)

        self.assertEqual(result.returncode, 127)
        self.assertIn("runtime fix script not found", result.stderr)

    def test_phone_baseline_once_uses_longer_content_timeouts(self):
        captured = {}

        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            if command.startswith("for p in "):
                return CommandResult(args=[], returncode=0, stdout="/data/local/myt-phone-baseline.sh\n", stderr="")
            captured["command"] = command
            captured["timeout"] = timeout
            return CommandResult(args=[], returncode=0, stdout="", stderr="")

        with patch("tools.xhs_a16_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = run_phone_baseline_once("adb", "192.168.2.125:30300", use_su=True, timeout=99)

        self.assertTrue(result.ok)
        self.assertIn("MYT_PHONE_CONTENT_TIMEOUT_SECONDS=8", captured["command"])
        self.assertIn("MYT_PHONE_MEDIA_SCAN_TIMEOUT_SECONDS=12", captured["command"])
        self.assertIn("/data/local/myt-phone-baseline.sh", captured["command"])
        self.assertEqual(captured["timeout"], 99)

    def test_parse_phone_surface_probe_requires_dirs_and_minimum_counts(self):
        incomplete = parse_phone_surface_probe(
            "camera_dir=0\nscreenshots_dir=1\ncontacts=2\nsms=5\ncall_log=9\nmedia_files=0\nmedia_images=0\n"
        )
        self.assertFalse(incomplete["ok"])
        self.assertEqual(incomplete["missing_dirs"], ["camera_dir"])
        self.assertIn("contacts", incomplete["low"])
        self.assertIn("media_files", incomplete["low"])

        complete = parse_phone_surface_probe(
            "camera_dir=1\nscreenshots_dir=1\ncontacts=6\nsms=6\ncall_log=10\nmedia_files=18\nmedia_images=3\n"
        )
        self.assertTrue(complete["ok"])
        self.assertFalse(complete["missing_dirs"])
        self.assertFalse(complete["low"])

    def test_wait_for_phone_surface_retries_until_probe_ok(self):
        probes = [
            "camera_dir=0\nscreenshots_dir=0\ncontacts=2\nsms=5\ncall_log=9\nmedia_files=0\nmedia_images=0\n",
            "camera_dir=1\nscreenshots_dir=1\ncontacts=6\nsms=6\ncall_log=10\nmedia_files=18\nmedia_images=3\n",
        ]

        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            return CommandResult(args=[], returncode=0, stdout=probes.pop(0), stderr="")

        with patch("tools.xhs_a16_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            with patch("tools.xhs_a16_reusable_env_runner.time.sleep", return_value=None):
                result = wait_for_phone_surface("adb", "serial", timeout_seconds=30)

        self.assertTrue(result["ok"])
        self.assertEqual(result["attempts"], 2)

    def test_run_preflight_keeps_embedded_requirement_opt_in(self):
        captured = {}

        def fake_run_cmd(args, *, timeout=30):
            captured["args"] = args
            captured["timeout"] = timeout
            return CommandResult(args=args, returncode=0, stdout='{"ok": true}', stderr="")

        with patch("tools.xhs_a16_reusable_env_runner.run_cmd", side_effect=fake_run_cmd):
            run_preflight(
                "192.168.2.125:30100",
                require_xhs=True,
                strict_reusable=True,
                expected_lat=31.2989,
                expected_lon=120.5853,
                require_embedded=False,
            )

        self.assertIn("--strict-reusable", captured["args"])
        self.assertIn("--require-xhs", captured["args"])
        self.assertNotIn("--require-runtime-fix-embedded", captured["args"])
        self.assertNotIn("--require-phone-baseline-embedded", captured["args"])
        self.assertEqual(captured["timeout"], 120)

    def test_classify_failures_separates_host_hal_from_image_runtime(self):
        payload = {
            "checks": [
                {"name": "location_surface_plausible", "ok": False, "required": True},
                {"name": "modem_activity_info_valid", "ok": False, "required": True},
                {"name": "graphics_stack_surface_clean", "ok": False, "required": True},
                {"name": "runtime_fix_embedded_or_staged", "ok": False, "required": True},
                {"name": "cpufreq_regular_files", "ok": False, "required": False},
                {"name": "xt_qtaguid_stats_available", "ok": False, "required": False},
            ]
        }

        classification = classify_failures(payload)

        self.assertEqual(
            classification["host_hal_required"],
            ["graphics_stack_surface_clean", "location_surface_plausible", "modem_activity_info_valid"],
        )
        self.assertEqual(classification["image_runtime_required"], ["runtime_fix_embedded_or_staged"])
        self.assertEqual(classification["proven_warning_only"], ["cpufreq_regular_files", "xt_qtaguid_stats_available"])


if __name__ == "__main__":
    unittest.main()
