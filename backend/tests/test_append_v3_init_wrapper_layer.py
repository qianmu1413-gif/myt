import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_ROOT = PROJECT_ROOT / "selfbuilt-myt-image" / "scripts"
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from append_v3_init_wrapper_layer import label_truthy  # noqa: E402


class AppendV3InitWrapperLayerTests(unittest.TestCase):
    def test_label_truthy_accepts_existing_patch_values(self):
        for value in ("true", "True", "1", "yes", "included"):
            with self.subTest(value=value):
                self.assertTrue(label_truthy(value))

    def test_label_truthy_rejects_overlay_only_values(self):
        for value in ("false", "0", "", None, "not-proven-overlay-only"):
            with self.subTest(value=value):
                self.assertFalse(label_truthy(value))

    def test_data_local_runner_repairs_when_existing_lock_is_active(self):
        source = PROJECT_ROOT / "selfbuilt-myt-image" / "rootfs" / "data-local" / "myt-v3-runtime-runner.sh"
        script = source.read_text(encoding="utf-8")

        self.assertIn("runner already locked active_pid=$lock_pid", script)
        self.assertIn('run_once_repair "active-lock"', script)
        self.assertIn("runner removing stale lock pid=$lock_pid", script)
        self.assertIn('echo "$$" > "$LOCK/pid"', script)


if __name__ == "__main__":
    unittest.main()
