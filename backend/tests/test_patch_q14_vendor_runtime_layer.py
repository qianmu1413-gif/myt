import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_ROOT = PROJECT_ROOT / "selfbuilt-myt-image" / "scripts"
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from patch_q14_vendor_runtime_layer import (  # noqa: E402
    Q14_POST_FS_DATA_HOOK,
    Q14_RUNTIME_BOOTSTRAP_SH,
    Q14_RUNLOAD_RC_AUTORUN_HOOK,
    Q14_RUNLOAD_RC_HOOK,
    merge_runload_hook,
    select_effective_super_layer,
    validate_super_layer_stack,
)


class PatchQ14VendorRuntimeLayerTests(unittest.TestCase):
    def test_select_effective_super_layer_uses_last_super_img_layer(self):
        layers = [{"digest": f"sha256:{index}"} for index in range(5)]

        selected = select_effective_super_layer(layers, [0, 2, 4])

        self.assertEqual(selected, 4)

    def test_merge_runload_hook_keeps_existing_hook_without_replace(self):
        existing = "service runload /vendor/bin/runload\n\n" + Q14_RUNLOAD_RC_HOOK

        merged = merge_runload_hook(existing, Q14_RUNLOAD_RC_AUTORUN_HOOK, replace_existing=False)

        self.assertEqual(merged, existing)
        self.assertNotIn("MYT_Q14_RUNTIME_BOOTSTRAP_AUTORUN_HOOK", merged)

    def test_merge_runload_hook_replaces_staging_hook_for_autorun(self):
        existing = (
            "service runload /vendor/bin/runload\n"
            "    class main\n\n"
            + Q14_RUNLOAD_RC_HOOK
            + "\n# OTHER_VENDOR_HOOK\non boot\n    setprop example.keep 1\n"
        )

        merged = merge_runload_hook(existing, Q14_RUNLOAD_RC_AUTORUN_HOOK, replace_existing=True)

        self.assertIn("MYT_Q14_RUNTIME_BOOTSTRAP_AUTORUN_HOOK", merged)
        self.assertNotIn("service myt-v3-runtime-bootstrap", merged)
        self.assertNotIn("/system/bin/sh /vendor/bin/myt-q14-runtime-bootstrap.sh once", merged)
        self.assertNotIn("/system/bin/sh /vendor/bin/myt-q14-runtime-bootstrap.sh supervise", merged)
        self.assertIn("/system/bin/sh /vendor/bin/myt-q14-runtime-bootstrap.sh sdsh-supervise", merged)
        self.assertIn("# OTHER_VENDOR_HOOK", merged)
        self.assertNotIn("q14_runtime_bootstrap staged\n\non property:sys.boot_completed=1", merged)

    def test_post_fs_hook_autostarts_sdsh_supervise_after_android_ready(self):
        self.assertIn("q14-postfs-autostart.log", Q14_POST_FS_DATA_HOOK)
        self.assertIn("[ -x /system/bin/sdsh ]", Q14_POST_FS_DATA_HOOK)
        self.assertIn("[ -x /data/local/myt-v3-runtime-runner.sh ]", Q14_POST_FS_DATA_HOOK)
        self.assertIn("/vendor/bin/myt-q14-runtime-bootstrap.sh sdsh-supervise", Q14_POST_FS_DATA_HOOK)
        self.assertNotIn("/vendor/bin/myt-q14-runtime-bootstrap.sh once", Q14_POST_FS_DATA_HOOK)
        self.assertNotIn("/vendor/bin/myt-q14-runtime-bootstrap.sh supervise", Q14_POST_FS_DATA_HOOK)

    def test_sdsh_supervise_dispatches_runner_without_sdsh_probe(self):
        self.assertNotIn("wait_for_sdsh_runtime_ready", Q14_RUNTIME_BOOTSTRAP_SH)
        self.assertIn("dispatching data-local runner via sdsh attempt=$attempt", Q14_RUNTIME_BOOTSTRAP_SH)
        self.assertIn("data-local runner confirmed attempt=$attempt", Q14_RUNTIME_BOOTSTRAP_SH)
        self.assertIn("data-local runner dispatch attempts exhausted", Q14_RUNTIME_BOOTSTRAP_SH)
        self.assertIn('[ "$attempt" -le 12 ]', Q14_RUNTIME_BOOTSTRAP_SH)
        self.assertIn('/system/bin/sdsh -c "/system/bin/sh /data/local/myt-v3-runtime-runner.sh >> /data/local/tmp/myt-v3-runtime-fix-runner-boot.log 2>&1 &"', Q14_RUNTIME_BOOTSTRAP_SH)
        self.assertIn("exit 0", Q14_RUNTIME_BOOTSTRAP_SH)

    def test_validate_super_layer_stack_blocks_oversized_repatch(self):
        super_layers = [
            {"index": 0, "digest": "sha256:base", "size": 3_394_129_920},
            {"index": 2, "digest": "sha256:patched", "size": 3_390_617_600},
        ]

        with self.assertRaisesRegex(RuntimeError, "oversized archive"):
            validate_super_layer_stack(
                super_layers,
                max_existing_super_layers=1,
                allow_stacked_super_layers=False,
            )

    def test_validate_super_layer_stack_allows_explicit_diagnostic_repatch(self):
        super_layers = [
            {"index": 0, "digest": "sha256:base", "size": 3_394_129_920},
            {"index": 2, "digest": "sha256:patched", "size": 3_390_617_600},
        ]

        validate_super_layer_stack(
            super_layers,
            max_existing_super_layers=1,
            allow_stacked_super_layers=True,
        )


if __name__ == "__main__":
    unittest.main()
