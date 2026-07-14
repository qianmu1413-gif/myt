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
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app.services.slot_config_service as slot_config_service  # noqa: E402


class SlotConfigServiceTests(unittest.TestCase):
    def _write_json(self, path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def test_update_slot_binding_releases_previous_holder_for_same_order(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            config_dir = root / "configs"
            backup_root = root / "backups"
            config_dir.mkdir()

            previous_path = config_dir / "xhs_register_backup_device2_slots1-1.json"
            target_path = config_dir / "xhs_register_backup_device3_slots2-2.json"
            self._write_json(
                previous_path,
                {
                    "slot_bindings": [
                        {
                            "slot": 1,
                            "local_index": 1,
                            "device_name": "slot-one",
                            "device_ip": "192.168.2.10",
                            "host_api_url": "http://192.168.2.10:8000",
                            "api_port": 30001,
                            "adb_port": 30000,
                            "order_id": 1001,
                            "api_version": "v3",
                            "ensure_running": True,
                        }
                    ]
                },
            )
            self._write_json(
                target_path,
                {
                    "slot_bindings": [
                        {
                            "slot": 2,
                            "local_index": 2,
                            "device_name": "slot-two",
                            "device_ip": "192.168.2.11",
                            "host_api_url": "http://192.168.2.11:8000",
                            "api_port": 30101,
                            "adb_port": 30100,
                            "order_id": 2002,
                            "api_version": "v3",
                            "ensure_running": True,
                        }
                    ]
                },
            )

            with mock.patch.object(slot_config_service, "CONFIG_DIR", config_dir), mock.patch.object(
                slot_config_service,
                "BACKUP_ROOT",
                backup_root,
            ):
                result = slot_config_service.update_slot_binding(2, {"order_id": 1001, "enabled": True})
                self.assertTrue(result["success"])
                self.assertEqual(result["binding"]["order_id"], 1001)
                self.assertEqual([item["slot"] for item in result["released_bindings"]], [1])
                self.assertTrue(result["validation"]["ok"], msg=result["validation"])

                previous_payload = json.loads(previous_path.read_text(encoding="utf-8"))
                previous_binding = previous_payload["slot_bindings"][0]
                self.assertFalse(previous_binding["enabled"])
                self.assertIn("坑位 2", previous_binding["disabled_reason"])

                target_payload = json.loads(target_path.read_text(encoding="utf-8"))
                target_binding = target_payload["slot_bindings"][0]
                self.assertTrue(target_binding["enabled"])
                self.assertEqual(target_binding["order_id"], 1001)

                active_slots = slot_config_service.flatten_config_bindings()
                self.assertEqual([item["slot"] for item in active_slots], [2])
                self.assertTrue(slot_config_service.validate_slot_bindings(active_slots)["ok"])

    def test_validate_slot_bindings_warns_for_missing_order_without_blocking(self):
        validation = slot_config_service.validate_slot_bindings([
            {
                "slot": 6,
                "local_index": 6,
                "device_name": "slot-six",
                "device_ip": "192.168.2.10",
                "host_api_url": "http://192.168.2.10:8000",
                "api_port": 30501,
                "adb_port": 30500,
                "order_id": 0,
                "api_version": "v3",
                "ensure_running": True,
            }
        ])

        self.assertTrue(validation["ok"], msg=validation)
        self.assertEqual(validation["errors"], [])
        self.assertIn("暂未绑定 IP 订单", "；".join(validation["warnings"]))

    def test_update_slot_binding_prefers_enabled_binding_when_disabled_same_slot_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            config_dir = root / "configs"
            backup_root = root / "backups"
            config_dir.mkdir()

            disabled_path = config_dir / "xhs_register_backup_device3_slots11-13.json"
            active_path = config_dir / "xhs_register_backup_device2_slots8-12.json"
            self._write_json(
                disabled_path,
                {
                    "slot_bindings": [
                        {
                            "slot": 11,
                            "order_id": 3174300,
                            "enabled": False,
                            "disabled_reason": "old",
                        }
                    ]
                },
            )
            self._write_json(
                active_path,
                {
                    "slot_bindings": [
                        {
                            "slot": 11,
                            "local_index": 4,
                            "device_name": "slot-eleven",
                            "device_ip": "192.168.2.156",
                            "host_api_url": "http://192.168.2.156:8000",
                            "api_port": 30301,
                            "adb_port": 30300,
                            "order_id": 3738313,
                            "api_version": "v3",
                            "ensure_running": True,
                        }
                    ]
                },
            )

            with mock.patch.object(slot_config_service, "CONFIG_DIR", config_dir), mock.patch.object(
                slot_config_service,
                "BACKUP_ROOT",
                backup_root,
            ):
                result = slot_config_service.update_slot_binding(11, {"order_id": 3738314})

            self.assertEqual(result["file_name"], active_path.name)
            self.assertEqual(json.loads(active_path.read_text(encoding="utf-8"))["slot_bindings"][0]["order_id"], 3738314)
            self.assertEqual(json.loads(disabled_path.read_text(encoding="utf-8"))["slot_bindings"][0]["order_id"], 3174300)

    def test_slot_config_discovery_hides_disabled_history_and_rejects_retired_order(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            config_dir = root / "configs"
            backup_root = root / "backups"
            config_dir.mkdir()
            active_path = config_dir / "xhs_register_backup_device2_slots8-8.json"
            disabled_path = config_dir / "xhs_register_backup_device3_slots14-16.json"
            self._write_json(
                active_path,
                {
                    "slot_bindings": [
                        {
                            "slot": 8,
                            "local_index": 1,
                            "device_name": "slot-eight",
                            "device_ip": "192.168.2.156",
                            "host_api_url": "http://192.168.2.156:8000",
                            "api_port": 30001,
                            "adb_port": 30000,
                            "order_id": 3738310,
                            "api_version": "v3",
                            "ensure_running": True,
                        }
                    ]
                },
            )
            self._write_json(
                disabled_path,
                {
                    "disabled": True,
                    "slot_bindings": [
                        {
                            "slot": 14,
                            "order_id": 3174302,
                            "enabled": False,
                        }
                    ],
                },
            )

            with mock.patch.object(slot_config_service, "CONFIG_DIR", config_dir), mock.patch.object(
                slot_config_service,
                "BACKUP_ROOT",
                backup_root,
            ):
                self.assertEqual([path.name for path in slot_config_service.discover_slot_config_paths()], [active_path.name])
                with self.assertRaisesRegex(ValueError, "已退役"):
                    slot_config_service.update_slot_binding(8, {"order_id": 3174302})


if __name__ == "__main__":
    unittest.main()
