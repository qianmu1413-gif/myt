import importlib.util
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DataOnlyProbeSafetyTests(unittest.TestCase):
    def test_acceptance_safety_abort_never_touches_adb(self):
        module = load_module("a14_v3_dataonly_acceptance_test", PROJECT_ROOT / "tools/a14_v3_dataonly_acceptance.py")
        with TemporaryDirectory() as temp_dir:
            tmp_path = Path(temp_dir)
            token_file = tmp_path / "token"
            token_file.write_text("a" * 48, encoding="utf-8")
            argv = [
                "acceptance",
                "--expected-image-id",
                "sha256:test",
                "--agent-token-file",
                str(token_file),
                "--out-dir",
                str(tmp_path / "out"),
            ]
            with patch.object(sys, "argv", argv), patch.object(module, "adb_shell") as adb_mock:
                self.assertEqual(module.main(), 3)
                adb_mock.assert_not_called()

    def test_dataonly_replace_requires_dedicated_probe_confirmation(self):
        module = load_module(
            "direct_docker_run_test",
            PROJECT_ROOT / "selfbuilt-myt-image/scripts/direct_docker_run.py",
        )
        with TemporaryDirectory() as temp_dir:
            token_file = Path(temp_dir) / "token"
            token_file.write_text("b" * 48, encoding="utf-8")
            argv = [
                "direct-run",
                "--profile",
                "a14-dataonly",
                "--agent-token-file",
                str(token_file),
                "--name",
                "codex-safe-probe",
                "--replace",
            ]
            existing = {
                "Id": "probe-id",
                "Labels": {
                    "mode": "direct-docker-no-myt-android",
                    "com.moyunteng.build-class": "compatibility-probe",
                },
            }
            with patch.object(sys, "argv", argv), patch.object(module, "container_by_name", return_value=existing), patch.object(module, "docker_post") as post_mock:
                with self.assertRaisesRegex(SystemExit, "replace-dedicated-probe"):
                    module.main()
                post_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
