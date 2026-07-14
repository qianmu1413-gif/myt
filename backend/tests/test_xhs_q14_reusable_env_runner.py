import subprocess
import unittest
from unittest.mock import patch
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_FIX_SOURCE = PROJECT_ROOT / "selfbuilt-myt-image" / "rootfs" / "usr" / "local" / "bin" / "myt-v3-runtime-fix.sh"
import sys

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.xhs_q14_reusable_env_runner import (  # noqa: E402
    CommandResult,
    PHONE_BASELINE_SCRIPT,
    RUNTIME_SCRIPT,
    apply_q14_fingerprint,
    apply_xhs_state_safety_defaults,
    build_runner_summary,
    required_failures,
    run_cmd,
    run_preflight,
    run_q14_runtime_once,
    run_xhs_bounded_repair,
    verify_q14_target,
)


class XHSQ14ReusableEnvRunnerTests(unittest.TestCase):
    def test_runtime_fix_safe_q14_mode_does_not_mount_cpufreq_profiles(self):
        source = RUNTIME_FIX_SOURCE.read_text(encoding="utf-8")
        safe_branch = source.split('if [ "$MYT_DISABLE_CPUFREQ_WHOLE_TREE" = "1" ]; then', 1)[1].split(
            'if [ "$MYT_ENABLE_CPUFREQ_PROFILE" != "1" ]',
            1,
        )[0]

        self.assertIn("persist.myt.cpufreq_whole_tree 0", safe_branch)
        self.assertIn("persist.myt.cpufreq_profile 0", safe_branch)
        self.assertIn("cpufreq profile disabled for safe Q14 mode", safe_branch)
        self.assertIn("return", safe_branch)
        self.assertLess(
            source.index("cpufreq profile disabled for safe Q14 mode"),
            source.index('bind_dir "$src" "$target"'),
        )

    def test_runtime_once_uses_q14_safe_cpufreq_and_staged_scripts(self):
        captured = {}

        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            captured["adb_bin"] = adb_bin
            captured["serial"] = serial
            captured["command"] = command
            captured["timeout"] = timeout
            from tools.xhs_q14_reusable_env_runner import CommandResult

            return CommandResult(args=[], returncode=0, stdout="", stderr="")

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            run_q14_runtime_once("adb", "192.168.2.125:30000", use_su=True, timeout=77)

        self.assertIn("su -c", captured["command"])
        self.assertIn("persist.myt.cpufreq_profile 0", captured["command"])
        self.assertIn("persist.myt.cpufreq_whole_tree 0", captured["command"])
        self.assertIn("MYT_DISABLE_CPUFREQ_WHOLE_TREE=1", captured["command"])
        self.assertIn(RUNTIME_SCRIPT, captured["command"])
        self.assertIn(PHONE_BASELINE_SCRIPT, captured["command"])
        self.assertEqual(captured["timeout"], 77)

    def test_xhs_bounded_repair_uses_short_host_side_steps(self):
        commands = []

        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            commands.append((command, timeout))
            if command.startswith("pm path"):
                return CommandResult(args=[], returncode=0, stdout="package:/data/app/com.xingin.xhs/base.apk", stderr="")
            return CommandResult(args=[], returncode=0, stdout="", stderr="")

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = run_xhs_bounded_repair(
                "adb",
                "192.168.2.125:30000",
                use_su=True,
                allow_app_mutations=True,
            )

        self.assertTrue(result["ok"])
        self.assertFalse(result["skipped"])
        combined = "\n".join(command for command, _timeout in commands)
        self.assertIn("pm grant com.xingin.xhs", combined)
        self.assertIn("appops set com.xingin.xhs", combined)
        self.assertIn("cmd package default-state --user 0", combined)
        self.assertIn("/storage/emulated/0/Download/ks.sr0", combined)
        self.assertIn("--dports 5226,7004", combined)
        self.assertIn("persist.myt.cpufreq_whole_tree 0", combined)
        self.assertLessEqual(max(timeout for _command, timeout in commands), 60)

    def test_xhs_bounded_repair_does_not_mutate_without_explicit_opt_in(self):
        commands = []

        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            commands.append(command)
            return CommandResult(
                args=[],
                returncode=0,
                stdout="package:/data/app/com.xingin.xhs/base.apk",
                stderr="",
            )

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = run_xhs_bounded_repair("adb", "192.168.2.125:30000", use_su=True)

        self.assertTrue(result["ok"])
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "xhs state mutations require explicit opt-in")
        self.assertEqual(commands, ["pm path com.xingin.xhs 2>&1"])

    def test_require_xhs_defaults_to_read_only_state_protection(self):
        from argparse import Namespace

        args = Namespace(
            require_xhs=True,
            allow_xhs_state_repair=False,
            skip_runtime=False,
            skip_bounded_xhs_repair=False,
            skip_fingerprint=False,
        )

        self.assertTrue(apply_xhs_state_safety_defaults(args))
        self.assertTrue(args.skip_runtime)
        self.assertTrue(args.skip_bounded_xhs_repair)
        self.assertTrue(args.skip_fingerprint)

    def test_xhs_bounded_repair_skips_when_xhs_missing_without_require_xhs(self):
        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            return CommandResult(args=[], returncode=0, stdout="", stderr="not found")

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = run_xhs_bounded_repair("adb", "192.168.2.125:30000", use_su=True)

        self.assertTrue(result["ok"])
        self.assertTrue(result["skipped"])
        self.assertEqual(result["steps"], [])

    def test_xhs_bounded_repair_fails_when_require_xhs_and_missing(self):
        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            return CommandResult(args=[], returncode=0, stdout="", stderr="not found")

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = run_xhs_bounded_repair(
                "adb",
                "192.168.2.125:30000",
                use_su=True,
                require_xhs=True,
            )

        self.assertFalse(result["ok"])
        self.assertTrue(result["skipped"])
        self.assertEqual(result["reason"], "xhs package not installed")

    def test_verify_q14_target_accepts_android_14(self):
        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            return CommandResult(
                args=[],
                returncode=0,
                stdout=(
                    "release=14\n"
                    "sdk=34\n"
                    "model=SM-S9010\n"
                    "brand=samsung\n"
                    "fingerprint=samsung/r0qzcx/r0q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys\n"
                ),
                stderr="",
            )

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = verify_q14_target("adb", "192.168.2.125:30000")

        self.assertTrue(result["ok"])
        self.assertEqual(result["values"]["release"], "14")

    def test_verify_q14_target_rejects_a16_25019(self):
        def fake_adb_shell(adb_bin, serial, command, *, timeout=30):
            return CommandResult(
                args=[],
                returncode=0,
                stdout=(
                    "release=16\n"
                    "sdk=36\n"
                    "model=25019PNF3C_16\n"
                    "brand=Xiaomi\n"
                    "fingerprint=Xiaomi/xuanyuan/xuanyuan:16/BP4A.251205.006/123:user/release-keys\n"
                ),
                stderr="",
            )

        with patch("tools.xhs_q14_reusable_env_runner.adb_shell", side_effect=fake_adb_shell):
            result = verify_q14_target("adb", "192.168.2.125:30000")

        self.assertFalse(result["ok"])
        self.assertIn("release=16", result["reason"])
        self.assertIn("A16/25019", result["reason"])

    def test_required_failures_extracts_required_only(self):
        payload = {
            "checks": [
                {"name": "a", "ok": False, "required": True, "detail": "bad", "value": {"x": 1}},
                {"name": "b", "ok": False, "required": False, "detail": "warn"},
                {"name": "c", "ok": True, "required": True},
            ]
        }

        failures = required_failures(payload)

        self.assertEqual(failures, [{"name": "a", "detail": "bad", "value": {"x": 1}}])

    def test_runner_summary_separates_runner_and_strict_reusable_status(self):
        failures = [{"name": "location_surface_plausible", "detail": "drifted", "value": {}}]

        summary = build_runner_summary(
            {"serial": "192.168.2.125:30000"},
            preflight={
                "ok": False,
                "deep_base_clean": False,
                "validation_scope": "deep-base-risk",
            },
            preflight_returncode=2,
            failures=failures,
            preflight_path=Path("/tmp/preflight.json"),
        )

        self.assertFalse(summary["ok"])
        self.assertTrue(summary["runner_ok"])
        self.assertFalse(summary["strict_reusable_ok"])
        self.assertFalse(summary["deep_base_clean"])
        self.assertEqual(summary["validation_scope"], "deep-base-risk")
        self.assertEqual(summary["business_normal"], "not_evaluated_by_runner")
        self.assertEqual(summary["publish_proven"], "not_evaluated_by_runner")
        self.assertEqual(summary["deep_base_required_failures"], failures)

    def test_run_preflight_builds_strict_reusable_suzhou_command(self):
        from tools.xhs_q14_reusable_env_runner import CommandResult

        captured = {}

        def fake_run_cmd(args, *, timeout=30, env=None):
            captured["args"] = args
            captured["timeout"] = timeout
            return CommandResult(args=args, returncode=0, stdout='{"ok": true}', stderr="")

        with patch("tools.xhs_q14_reusable_env_runner.run_cmd", side_effect=fake_run_cmd):
            run_preflight(
                "192.168.2.125:30000",
                require_xhs=True,
                expected_lat=31.2989,
                expected_lon=120.5853,
                expected_radius_km=150,
            )

        args = captured["args"]
        self.assertIn("--strict-reusable", args)
        self.assertIn("--require-q14-identity", args)
        self.assertIn("--read-only", args)
        self.assertIn("--require-xhs", args)
        self.assertNotIn("--require-phone-baseline-embedded", args)
        self.assertIn("31.2989", args)
        self.assertIn("120.5853", args)
        self.assertEqual(captured["timeout"], 120)

    def test_apply_q14_fingerprint_writes_cmd7_cell_payload(self):
        from argparse import Namespace
        from tempfile import TemporaryDirectory
        from tools.xhs_q14_reusable_env_runner import CommandResult

        captured = []

        def fake_http_get(url, *, timeout=20):
            captured.append(url)
            return CommandResult(args=[], returncode=0, stdout='{"code":200,"msg":"OK"}', stderr="")

        args = Namespace(
            api_base_url="http://127.0.0.1:30001",
            expected_location_lat=31.2989,
            expected_location_lon=120.5853,
            country="CN",
            language="zh",
            timezone="Asia/Shanghai",
            cell_mcc="460",
            cell_mnc="02",
            cell_lac="43121",
            cell_cid="183724901",
            operator_code="46002",
            operator_name="China Mobile",
        )
        with TemporaryDirectory() as tmp:
            with patch("tools.xhs_q14_reusable_env_runner.http_get", side_effect=fake_http_get):
                result = apply_q14_fingerprint(args, Path(tmp))

        self.assertTrue(result["ok"])
        self.assertEqual(len(captured), 3)
        self.assertIn("cmd=7", captured[0])
        self.assertIn("183724901", captured[0])
        self.assertIn("43121", captured[0])
        self.assertIn("cmd=12", captured[1])
        self.assertIn("cmd=13", captured[2])

    def test_run_cmd_converts_timeout_to_result(self):
        timeout = subprocess.TimeoutExpired(["adb", "shell"], 5, output="partial", stderr="slow")

        with patch("subprocess.run", side_effect=timeout):
            result = run_cmd(["adb", "shell"], timeout=5)

        self.assertEqual(result.returncode, 124)
        self.assertIn("partial", result.stdout)
        self.assertIn("slow", result.stderr)
        self.assertIn("timeout after 5s", result.stderr)


if __name__ == "__main__":
    unittest.main()
