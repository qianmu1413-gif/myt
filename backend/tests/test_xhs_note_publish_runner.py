import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"


os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.xhs_note_publish_runner import (  # noqa: E402
    XHSNotePublishOptions,
    XHSNotePublishRuntime,
    run_note_publish,
)
import app.services.xhs_note_publish_runner as runner_module  # noqa: E402


class _FakeStdout:
    def __init__(self, lines):
        self._lines = [line.encode("utf-8") for line in lines]

    async def readline(self):
        await asyncio.sleep(0)
        if self._lines:
            return self._lines.pop(0)
        return b""


class _FakeProcess:
    def __init__(self):
        self.stdout = _FakeStdout(['{"success": true, "note_link": "http://xhslink.com/o/unit"}\n'])
        self.returncode = 0
        self.killed = False

    async def wait(self):
        await asyncio.sleep(0)
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class XHSNotePublishRunnerTests(unittest.IsolatedAsyncioTestCase):
    def test_bounded_environment_repair_stops_xhs_narrow_guard(self):
        commands = []

        def fake_adb_shell(serial, command, *, timeout):
            commands.append(command)
            if "pm path com.xingin.xhs" in command:
                return {"returncode": 0, "stdout_tail": "package:/data/app/xhs/base.apk", "stderr_tail": ""}
            return {"returncode": 0, "stdout_tail": "", "stderr_tail": ""}

        with mock.patch.object(runner_module, "_adb_shell_result", new=fake_adb_shell):
            result = runner_module._bounded_xhs_environment_repair_sync("192.168.2.125:30000")

        self.assertTrue(result["success"])
        self.assertIn("stop_xhs_narrow_guard", [step["name"] for step in result["steps"]])
        self.assertNotIn("start_xhs_narrow_guard", [step["name"] for step in result["steps"]])
        joined_commands = "\n".join(commands)
        self.assertIn("persist.myt.xhs_narrow_guard 0", joined_commands)
        self.assertIn("xhs-narrow-guard.pid", joined_commands)
        self.assertNotIn("nohup /system/bin/sh", joined_commands)

    def test_stop_xhs_narrow_guard_kills_pid_and_removes_pid_file(self):
        seen = []

        def fake_adb_shell(serial, command, *, timeout):
            seen.append((serial, command, timeout))
            return {"returncode": 0, "stdout_tail": "", "stderr_tail": ""}

        with mock.patch.object(runner_module, "_adb_shell_result", new=fake_adb_shell):
            result = runner_module._stop_xhs_narrow_guard_sync("192.168.2.125:30000")

        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["name"], "stop_xhs_narrow_guard")
        command = seen[0][1]
        self.assertIn("setprop persist.myt.xhs_narrow_guard 0", command)
        self.assertIn("kill \"$pid\"", command)
        self.assertIn("rm -f \"$pid_file\"", command)

    def test_environment_repair_keeps_bounded_success_when_full_runtime_offlines(self):
        events = []

        def fake_run_command(args, *, timeout):
            if args[:2] == ["adb", "connect"]:
                events.append("connect")
                return {"returncode": 0, "stdout_tail": "connected", "stderr_tail": "", "timed_out": False}
            if args[:3] == ["adb", "-s", "192.168.2.125:30000"] and "push" in args:
                events.append("push")
                return {"returncode": 0, "stdout_tail": "pushed", "stderr_tail": "", "timed_out": False}
            raise AssertionError(f"unexpected command: {args}")

        def fake_adb_shell(serial, command, *, timeout):
            if "myt-v3-runtime-fix.sh once" in command:
                events.append("runtime_once")
                return {"returncode": 255, "stdout_tail": "", "stderr_tail": "device offline", "timed_out": False}
            events.append("prepare")
            return {"returncode": 0, "stdout_tail": "", "stderr_tail": "", "timed_out": False}

        def fake_bounded(serial):
            events.append("bounded")
            return {"success": True, "xhs_skipped": False, "steps": [{"name": "stop_xhs_narrow_guard", "returncode": 0}]}

        with mock.patch.object(runner_module, "_run_command_result", new=fake_run_command), \
             mock.patch.object(runner_module, "_adb_shell_result", new=fake_adb_shell), \
             mock.patch.object(runner_module, "_bounded_xhs_environment_repair_sync", new=fake_bounded):
            result = runner_module.run_xhs_environment_repair_sync("192.168.2.125:30000")

        self.assertTrue(result["success"])
        self.assertEqual(result["returncode"], 0)
        self.assertTrue(result["runtime_failed_after_bounded"])
        self.assertEqual(events[:4], ["connect", "push", "prepare", "bounded"])
        self.assertEqual(events[4:], ["runtime_once", "connect"])

    def test_environment_repair_still_runs_bounded_when_push_fails(self):
        events = []

        def fake_run_command(args, *, timeout):
            if args[:2] == ["adb", "connect"]:
                events.append("connect")
                return {"returncode": 0, "stdout_tail": "connected", "stderr_tail": "", "timed_out": False}
            if args[:3] == ["adb", "-s", "192.168.2.125:30000"] and "push" in args:
                events.append("push")
                return {"returncode": 1, "stdout_tail": "", "stderr_tail": "push failed", "timed_out": False}
            raise AssertionError(f"unexpected command: {args}")

        def fake_adb_shell(serial, command, *, timeout):
            events.append("prepare")
            return {"returncode": 0, "stdout_tail": "", "stderr_tail": "", "timed_out": False}

        def fake_bounded(serial):
            events.append("bounded")
            return {"success": True, "xhs_skipped": False, "steps": []}

        with mock.patch.object(runner_module, "_run_command_result", new=fake_run_command), \
             mock.patch.object(runner_module, "_adb_shell_result", new=fake_adb_shell), \
             mock.patch.object(runner_module, "_bounded_xhs_environment_repair_sync", new=fake_bounded):
            result = runner_module.run_xhs_environment_repair_sync("192.168.2.125:30000")

        self.assertTrue(result["success"])
        self.assertFalse(result["push_success"])
        self.assertTrue(result["runtime_degraded"])
        self.assertEqual(result["runtime"]["reason"], "runtime_push_failed")
        self.assertEqual(events, ["connect", "push", "prepare", "bounded", "connect"])

    def test_environment_repair_fails_when_bounded_fails_even_if_runtime_succeeds(self):
        events = []

        def fake_run_command(args, *, timeout):
            if args[:2] == ["adb", "connect"]:
                events.append("connect")
                return {"returncode": 0, "stdout_tail": "connected", "stderr_tail": "", "timed_out": False}
            if args[:3] == ["adb", "-s", "192.168.2.125:30000"] and "push" in args:
                events.append("push")
                return {"returncode": 0, "stdout_tail": "pushed", "stderr_tail": "", "timed_out": False}
            raise AssertionError(f"unexpected command: {args}")

        def fake_adb_shell(serial, command, *, timeout):
            if "myt-v3-runtime-fix.sh once" in command:
                events.append("runtime_once")
            else:
                events.append("prepare")
            return {"returncode": 0, "stdout_tail": "", "stderr_tail": "", "timed_out": False}

        def fake_bounded(serial):
            events.append("bounded")
            return {"success": False, "xhs_skipped": False, "steps": [{"name": "grant_runtime_permissions", "returncode": 1}]}

        with mock.patch.object(runner_module, "_run_command_result", new=fake_run_command), \
             mock.patch.object(runner_module, "_adb_shell_result", new=fake_adb_shell), \
             mock.patch.object(runner_module, "_bounded_xhs_environment_repair_sync", new=fake_bounded):
            result = runner_module.run_xhs_environment_repair_sync("192.168.2.125:30000")

        self.assertFalse(result["success"])
        self.assertTrue(result["runtime_success"])
        self.assertNotEqual(result["returncode"], 0)
        self.assertEqual(events, ["connect", "push", "prepare", "bounded", "runtime_once"])

    def test_publish_environment_gate_freezes_xhs_before_preflight(self):
        events = []
        runtime = XHSNotePublishRuntime(host="192.168.2.125", adb_port=30200, api_port=30201)

        def fake_repair(serial):
            events.append(("repair", serial))
            return {"success": True}

        def fake_proxy(runtime_arg):
            events.append(("proxy", runtime_arg.host, runtime_arg.api_port))
            return {"success": True}

        def fake_freeze(serial):
            events.append(("freeze", serial))
            return {"success": True, "steps": []}

        def fake_run(*args, **kwargs):
            events.append(("preflight", args[0]))
            completed = mock.Mock()
            completed.returncode = 0
            completed.stdout = '{"ok": true, "checks": []}'
            completed.stderr = ""
            return completed

        with mock.patch.object(runner_module, "run_xhs_environment_repair_sync", new=fake_repair), \
             mock.patch.object(runner_module, "_stop_runtime_proxy_before_publish", new=fake_proxy), \
             mock.patch.object(runner_module, "_freeze_xhs_package_state_for_publish_sync", new=fake_freeze), \
             mock.patch.object(runner_module.time, "sleep", new=lambda seconds: events.append(("sleep", seconds))), \
             mock.patch.object(runner_module.subprocess, "run", new=fake_run):
            result = runner_module._run_publish_environment_gate_sync(runtime, settle_seconds=0)

        self.assertTrue(result["success"])
        self.assertEqual([event[0] for event in events], ["repair", "proxy", "freeze", "preflight"])
        self.assertEqual(result["xhs_package_freeze"]["success"], True)

    async def test_run_note_publish_runs_environment_gate_by_default(self):
        gate_calls = []
        seen_lines = []

        def fake_gate(runtime, *, settle_seconds=2.0):
            gate_calls.append((runtime, settle_seconds))
            return {"success": True, "serial": f"{runtime.host}:{runtime.adb_port}"}

        async def fake_create_subprocess_exec(*args, **kwargs):
            return _FakeProcess()

        async def line_callback(line):
            seen_lines.append(line)

        with mock.patch.object(runner_module, "_run_publish_environment_gate_sync", new=fake_gate), \
             mock.patch.object(runner_module.asyncio, "create_subprocess_exec", new=fake_create_subprocess_exec):
            result = await run_note_publish(
                XHSNotePublishRuntime(host="192.168.2.125", adb_port=30200, api_port=30201),
                options=XHSNotePublishOptions(environment_settle_seconds=0),
                line_callback=line_callback,
            )

        self.assertTrue(result["success"])
        self.assertEqual(len(gate_calls), 1)
        self.assertEqual(gate_calls[0][1], 0.0)
        self.assertEqual(result["environment_gate"]["serial"], "192.168.2.125:30200")
        self.assertIn("preflight_publish_environment_gate", seen_lines)

    async def test_run_note_publish_can_skip_environment_gate_after_external_preflight(self):
        async def fake_gate(*args, **kwargs):
            raise AssertionError("environment gate should be skipped")

        async def fake_create_subprocess_exec(*args, **kwargs):
            return _FakeProcess()

        with mock.patch.object(runner_module, "_run_publish_environment_gate_sync", new=fake_gate), \
             mock.patch.object(runner_module.asyncio, "create_subprocess_exec", new=fake_create_subprocess_exec):
            result = await run_note_publish(
                XHSNotePublishRuntime(host="192.168.2.125", adb_port=30200, api_port=30201),
                options=XHSNotePublishOptions(environment_gate=False),
            )

        self.assertTrue(result["success"])
        self.assertNotIn("environment_gate", result)


if __name__ == "__main__":
    unittest.main()
