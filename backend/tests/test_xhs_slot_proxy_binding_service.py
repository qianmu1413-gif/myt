import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import app.services.register_slot_binding_service as register_binding_module  # noqa: E402
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService  # noqa: E402


class XHSSlotProxyBindingServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.config_dir = self.root / "configs"
        self.scheduler_dir = self.root / "scheduler"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.scheduler_dir.mkdir(parents=True, exist_ok=True)

        (self.config_dir / "xhs_register_backup_standard.json").write_text(
            json.dumps(
                {
                    "pipeline": {"host_api_url": "http://192.168.2.156:8000"},
                    "slot_bindings": [
                        {
                            "slot": 2,
                            "local_index": 2,
                            "device_name": "xhs-regbackup-slot2",
                            "device_ip": "192.168.2.156",
                            "api_port": 30101,
                            "adb_port": 30100,
                            "order_id": 3789503,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.config_dir / "xhs_register_backup_device2.json").write_text(
            json.dumps(
                {
                    "slot_bindings": [
                        {
                            "slot": 2,
                            "device_name": "old-slot2",
                            "device_ip": "192.168.2.106",
                            "order_id": 3174302,
                            "enabled": False,
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.config_dir / "xhs_register_backup_device2_slots7-7.json").write_text(
            json.dumps(
                {
                    "disabled": True,
                    "slot_bindings": [
                        {
                            "slot": 7,
                            "device_name": "old-slot7",
                            "device_ip": "192.168.2.125",
                            "order_id": 3174298,
                            "enabled": False,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.scheduler_dir / "latest_run.json").write_text(
            json.dumps(
                {
                    "slots": [{"slot": 2, "order_id": 3174302}],
                    "proxy_binding_status": {"bindings": [{"slot": 2, "order_id": 3174302}]},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        self._patches = [
            mock.patch.object(register_binding_module, "CONFIG_DIR", self.config_dir.resolve()),
            mock.patch.object(XHSSlotProxyBindingService, "CONFIG_DIR", self.config_dir.resolve()),
            mock.patch.object(XHSSlotProxyBindingService, "SCHEDULER_DIR", self.scheduler_dir.resolve()),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self._patches):
            patcher.stop()
        self._tmpdir.cleanup()

    def test_active_register_binding_wins_over_old_scheduler_and_disabled_configs(self):
        binding = XHSSlotProxyBindingService.resolve_slot_order_id_from_local_artifacts(2)

        self.assertIsNotNone(binding)
        self.assertEqual(binding["order_id"], 3789503)
        self.assertEqual(binding["source"], "active_register_slot_binding")

    async def test_bulk_resolution_uses_active_register_binding_before_old_runtime_artifacts(self):
        bindings = await XHSSlotProxyBindingService.resolve_slot_order_bindings([2])

        self.assertEqual(bindings[2]["order_id"], 3789503)
        self.assertEqual(bindings[2]["source"], "active_register_slot_binding")

    def test_disabled_historical_local_config_does_not_resolve_old_slot_order(self):
        binding = XHSSlotProxyBindingService.resolve_slot_order_id_from_local_artifacts(7, strict=False)

        self.assertIsNone(binding)


if __name__ == "__main__":
    unittest.main()
