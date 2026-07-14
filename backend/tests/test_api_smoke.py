import asyncio
import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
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

if "playwright.async_api" not in sys.modules:
    playwright_module = types.ModuleType("playwright")
    async_api_module = types.ModuleType("playwright.async_api")
    async_api_module.BrowserContext = object
    async_api_module.Page = object
    async_api_module.async_playwright = lambda: None
    playwright_module.async_api = async_api_module
    sys.modules["playwright"] = playwright_module
    sys.modules["playwright.async_api"] = async_api_module

from fastapi.testclient import TestClient  # noqa: E402
from app.database import ensure_database_schema  # noqa: E402
import app.main as app_main  # noqa: E402
from app.main import app  # noqa: E402
import app.services.slot_config_service as slot_config_service  # noqa: E402


class ApiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        asyncio.run(ensure_database_schema())
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def _get_json(self, path: str, **params):
        response = self.client.get(path, params=params or None)
        self.assertEqual(response.status_code, 200, msg=f"{path} -> {response.text[:300]}")
        return response.json()

    def test_health_endpoint(self):
        payload = self._get_json("/health")
        self.assertEqual(payload["status"], "healthy")

    def test_console_token_protects_api_when_enabled(self):
        with mock.patch.object(app_main.settings, "CONSOLE_API_TOKEN", "unit-token"):
            response = self.client.get("/api/v1/ws/stats")
            self.assertEqual(response.status_code, 401)

            response = self.client.get("/api/v1/ws/stats", headers={"X-Console-Token": "unit-token"})
            self.assertEqual(response.status_code, 200, msg=response.text[:300])

            response = self.client.get("/api/v1/ws/stats", headers={"Authorization": "Bearer unit-token"})
            self.assertEqual(response.status_code, 200, msg=response.text[:300])

            response = self.client.get("/health")
            self.assertEqual(response.status_code, 200, msg=response.text[:300])

    def test_core_read_endpoints(self):
        endpoint_checks = [
            ("/api/v1/statistics/overview", {}, ("success", "data")),
            ("/api/v1/devices/", {"limit": 5}, ("total", "devices")),
            ("/api/v1/devices/statistics", {}, ("total", "online")),
            ("/api/v1/tasks/", {"limit": 5}, ("success", "data")),
            ("/api/v1/accounts/", {"limit": 5}, ("total", "accounts")),
            ("/api/v1/accounts/overview", {"limit": 5}, ("summary", "accounts")),
            ("/api/v1/slots/", {"limit": 5}, ("total", "slots")),
            ("/api/v1/slot-configs/", {}, ("success", "data")),
            ("/api/v1/cloud-instances/", {"limit": 5}, ("total", "cloud_instances")),
            ("/api/v1/backups/jobs", {"page": 1, "page_size": 5}, ("success", "data")),
            ("/api/v1/backups/restore-jobs", {"page": 1, "page_size": 5}, ("success", "data")),
            ("/api/v1/covers/templates", {}, ("total", "templates")),
        ]

        for path, params, expected_keys in endpoint_checks:
            with self.subTest(path=path):
                payload = self._get_json(path, **params)
                for key in expected_keys:
                    self.assertIn(key, payload)

    def test_slot_config_preview_endpoint(self):
        response = self.client.post(
            "/api/v1/slot-configs/device/preview",
            json={
                "host_ip": "192.168.2.250",
                "host_api_url": "http://192.168.2.250:8000",
                "start_slot": 90,
                "end_slot": 91,
                "local_indexes": [1, 2],
                "device_names": ["xhs-reg-device90-slot1", "xhs-reg-device90-slot2"],
                "order_ids": [909001, 909002],
            },
        )
        self.assertEqual(response.status_code, 200, msg=response.text[:300])
        payload = response.json()
        self.assertTrue(payload["success"])
        data = payload["data"]
        self.assertTrue(data["validation"]["ok"], msg=data["validation"])
        self.assertEqual(len(data["bindings"]), 2)
        self.assertIn("slot_bindings", data["config"])

    def test_slot_config_inherits_pipeline_host_api_url_for_auto_preview(self):
        with mock.patch.object(
            slot_config_service,
            "flatten_config_bindings",
            return_value=[],
        ), mock.patch.object(
            slot_config_service,
            "discover_slot_config_paths",
            return_value=[],
        ):
            response = self.client.post(
                "/api/v1/slot-configs/device/preview",
                json={
                    "slot_bindings": [
                        {
                            "slot": 90,
                            "local_index": 1,
                            "device_name": "xhs-reg-device90-slot1",
                            "device_ip": "192.168.2.250",
                            "host_api_url": "http://192.168.2.250:8000",
                            "api_port": 30001,
                            "adb_port": 30000,
                            "order_id": 909001,
                        }
                    ]
                },
            )

        self.assertEqual(response.status_code, 200, msg=response.text[:300])
        data = response.json()["data"]
        self.assertTrue(data["validation"]["ok"], msg=data["validation"])
        self.assertEqual(data["config"]["pipeline"]["host_api_url"], "http://192.168.2.250:8000")

    def test_bootstrap_endpoints(self):
        endpoint_checks = [
            ("/api/v1/batch/register/flow", ("success", "data")),
            ("/api/v1/batch/register/bootstrap", ("success", "data")),
            ("/api/v1/account-ops/bootstrap", ("success", "data")),
            ("/api/v1/account-ops/publish-accounts", ("success", "data")),
            ("/api/v1/nurturing/bootstrap", ("success", "data")),
        ]

        for path, expected_keys in endpoint_checks:
            with self.subTest(path=path):
                payload = self._get_json(path)
                for key in expected_keys:
                    self.assertIn(key, payload)

    def test_persona_preview_forwards_excluded_nicknames(self):
        fake_persona = {
            "nickname": "测试昵称",
            "avatar": SimpleNamespace(filename="persona-preview.jpg", image_bytes=b"preview-bytes"),
            "avatar_meta": {"avatar_key": "avatar-demo-1"},
        }
        with mock.patch(
            "app.services.xhs_persona_service.XHSPersonaService.generate_batch",
            return_value=[fake_persona],
        ) as generate_batch:
            response = self.client.post(
                "/api/v1/batch/register/persona-preview",
                json={
                    "count": 1,
                    "gender": "female",
                    "age_range": "25-28",
                    "keyword_text": "家居,苏州",
                    "exclude_avatar_keys": ["avatar-demo-0"],
                    "exclude_nicknames": ["阿宁"],
                },
            )

        self.assertEqual(response.status_code, 200, msg=response.text[:300])
        kwargs = generate_batch.call_args.kwargs
        self.assertEqual(kwargs["exclude_avatar_keys"], ["avatar-demo-0"])
        self.assertEqual(kwargs["exclude_nicknames"], ["阿宁"])
        self.assertFalse(kwargs["remember_history"])
        payload = response.json()
        self.assertEqual(payload["data"]["items"][0]["nickname"], "测试昵称")


if __name__ == "__main__":
    unittest.main()
