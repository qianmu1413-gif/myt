import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import select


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

import app.services.device_manager as device_manager_module  # noqa: E402
from app.models.account import Account, AccountStatus  # noqa: E402
from app.models.account_runtime_binding import AccountRuntimeBinding  # noqa: E402
from app.models.cloud_instance import CloudInstance  # noqa: E402
from app.models.device import DeviceStatus  # noqa: E402
from app.models.slot import Slot  # noqa: E402
from app.services.account_manager import AccountManager  # noqa: E402
from app.services.account_overview_service import AccountOverviewService  # noqa: E402
from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.services.device_manager import DeviceManager  # noqa: E402
from app.services.slot_runtime_service import SlotRuntimeService  # noqa: E402
import app.services.slot_runtime_service as slot_runtime_service_module  # noqa: E402


class FakeHostAPI:
    payloads_by_url = {}
    constructed_urls = []

    def __init__(self, base_url: str, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.closed = False
        self.constructed_urls.append(self.base_url)

    async def list_android_clouds(self):
        return self.payloads_by_url.get(self.base_url, {"data": {"list": []}})

    @staticmethod
    def extract_items(payload):
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and isinstance(data.get("list"), list):
            return data["list"]
        return []

    async def close(self):
        self.closed = True


class FakeLifecycleHostAPI:
    constructed_urls = []
    actions = []

    def __init__(self, base_url: str, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.constructed_urls.append(self.base_url)

    async def start_android_cloud(self, name: str):
        self.actions.append(("start", self.base_url, name))
        return {"success": True}

    async def stop_android_cloud(self, name: str):
        self.actions.append(("stop", self.base_url, name))
        return {"success": True}

    async def restart_android_cloud(self, name: str):
        self.actions.append(("restart", self.base_url, name))
        return {"success": True}

    async def close(self):
        pass


class DeviceMultiHostSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeHostAPI.payloads_by_url = {
            "http://10.0.0.10:8000": {
                "data": {
                    "list": [
                        {
                            "id": "a" * 64,
                            "name": "primary-host-device",
                            "indexNum": 1,
                            "androidType": "V3",
                            "status": "running",
                            "portBindings": {"9082/tcp": [{"HostPort": "30001"}]},
                        }
                    ]
                }
            },
            "http://10.0.0.20:8000": {
                "data": {
                    "list": [
                        {
                            "id": "b" * 64,
                            "name": "second-host-device",
                            "indexNum": 2,
                            "androidType": "V3",
                            "status": "running",
                            "portBindings": {"9082/tcp": [{"HostPort": "30101"}]},
                        }
                    ]
                }
            },
        }
        FakeHostAPI.constructed_urls = []

    @staticmethod
    def _resolve_endpoint(host_api_url=None, host_ip=None, timeout=None):
        api_url = (host_api_url or "http://10.0.0.10:8000").rstrip("/")
        resolved_host_ip = host_ip
        if not resolved_host_ip:
            resolved_host_ip = api_url.split("//", 1)[-1].split(":", 1)[0]
        return SimpleNamespace(base_url=api_url, host_ip=resolved_host_ip, timeout=timeout or 20)

    def _patch_sync_boundaries(self):
        bindings = [
            {
                "slot": 1,
                "local_index": 1,
                "host_ip": "10.0.0.10",
                "device_ip": "10.0.0.10",
                "host_api_url": "http://10.0.0.10:8000",
                "device_name": "primary-host-device",
            },
            {
                "slot": 8,
                "local_index": 1,
                "host_ip": "10.0.0.20",
                "device_ip": "10.0.0.20",
                "host_api_url": "http://10.0.0.20:8000",
                "device_name": "second-host-device",
            },
        ]
        return [
            mock.patch.object(device_manager_module, "MoyuntengHostAPI", FakeHostAPI),
            mock.patch.object(device_manager_module, "resolve_host_api_config", side_effect=self._resolve_endpoint),
            mock.patch(
                "app.services.register_slot_binding_service.collect_register_slot_bindings",
                return_value=bindings,
            ),
            mock.patch.object(
                device_manager_module,
                "collect_register_slot_bindings",
                return_value=bindings,
                create=True,
            ),
            mock.patch.object(DeviceManager, "get_device_by_device_id", new=mock.AsyncMock(return_value=None)),
            mock.patch.object(DeviceManager, "get_official_device_by_endpoint", new=mock.AsyncMock(return_value=None)),
            mock.patch.object(DeviceManager, "create_device", new=mock.AsyncMock()),
            mock.patch.object(DeviceManager, "update_device", new=mock.AsyncMock()),
            mock.patch.object(DeviceManager, "reconcile_official_endpoint_records", new=mock.AsyncMock(return_value=0)),
            mock.patch.object(DeviceManager, "cleanup_official_v3_duplicates", new=mock.AsyncMock(return_value=0)),
        ]

    async def test_official_sync_without_host_api_url_scans_registered_slot_hosts(self):
        patches = self._patch_sync_boundaries()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6] as create_device, patches[7], patches[8], patches[9]:
            result = await DeviceManager.sync_devices_from_official(db=mock.Mock())

        self.assertTrue(result["success"], msg=result)
        self.assertEqual(result["synced_count"], 2)
        self.assertCountEqual(
            FakeHostAPI.constructed_urls,
            ["http://10.0.0.10:8000", "http://10.0.0.20:8000"],
        )
        self.assertEqual(create_device.await_count, 2)
        self.assertCountEqual(
            [call.args[1]["device_id"] for call in create_device.await_args_list],
            ["a" * 64, "b" * 64],
        )

    async def test_new_device_from_secondary_host_uses_secondary_host_ip_address(self):
        patches = self._patch_sync_boundaries()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6] as create_device, patches[7], patches[8], patches[9]:
            result = await DeviceManager.sync_devices_from_official(
                db=mock.Mock(),
                host_api_url="http://10.0.0.20:8000",
            )

        self.assertTrue(result["success"], msg=result)
        created_payloads = [call.args[1] for call in create_device.await_args_list]
        self.assertEqual(len(created_payloads), 1)
        second_host_payload = next(payload for payload in created_payloads if payload["device_id"] == "b" * 64)
        self.assertEqual(second_host_payload["device_name"], "second-host-device")
        self.assertEqual(second_host_payload["status"], DeviceStatus.ONLINE)
        self.assertEqual(second_host_payload["ip_address"], "10.0.0.20")

    async def test_cloud_instance_lifecycle_uses_instance_host_api_url(self):
        FakeLifecycleHostAPI.constructed_urls = []
        FakeLifecycleHostAPI.actions = []
        instance = SimpleNamespace(
            id=77,
            cloud_name="second-host-device",
            host_ip="10.0.0.20",
            status="running",
            is_running=True,
        )
        db = mock.AsyncMock()
        db.get = mock.AsyncMock(return_value=instance)

        with mock.patch.object(slot_runtime_service_module, "MoyuntengHostAPI", FakeLifecycleHostAPI), mock.patch.object(
            DeviceManager,
            "_wait_for_cloud_lifecycle",
            new=mock.AsyncMock(return_value={"status": DeviceStatus.ONLINE}),
        ), mock.patch.object(
            DeviceManager,
            "sync_devices_from_official",
            new=mock.AsyncMock(return_value={"success": True}),
        ) as sync_devices, mock.patch.object(
            SlotRuntimeService,
            "sync_runtime_topology",
            new=mock.AsyncMock(return_value={"success": True}),
        ):
            result = await SlotRuntimeService.perform_cloud_instance_lifecycle_action(db, 77, "restart")

        self.assertTrue(result["success"], msg=result)
        self.assertEqual(FakeLifecycleHostAPI.constructed_urls, ["http://10.0.0.20:8000"])
        self.assertEqual(FakeLifecycleHostAPI.actions, [("restart", "http://10.0.0.20:8000", "second-host-device")])
        sync_devices.assert_awaited_once()
        self.assertEqual(sync_devices.await_args.kwargs["host_api_url"], "http://10.0.0.20:8000")
        self.assertEqual(sync_devices.await_args.kwargs["host_ip"], "10.0.0.20")

    async def test_runtime_target_discovery_uses_slot_bindings_when_default_host_missing(self):
        bindings = [
            {
                "slot": 8,
                "local_index": 1,
                "host_ip": "10.0.0.20",
                "device_ip": "10.0.0.20",
                "host_api_url": "http://10.0.0.20:8000",
            }
        ]
        db = mock.Mock()
        db.execute = mock.AsyncMock(side_effect=RuntimeError("db not needed"))

        with mock.patch.object(slot_runtime_service_module, "resolve_host_api_config", side_effect=RuntimeError("missing default host")), mock.patch.object(
            slot_runtime_service_module,
            "collect_register_slot_bindings",
            return_value=bindings,
        ):
            targets = await SlotRuntimeService._discover_host_api_targets(db)

        self.assertEqual(targets, [("http://10.0.0.20:8000", "10.0.0.20", 5)])

    async def test_account_overview_reports_global_slot_and_local_index(self):
        slot = Slot(id=10, slot_code="10.0.0.20-slot-1", slot_name="坑位1", host_ip="10.0.0.20", index_num=1)
        cloud = CloudInstance(
            id=20,
            slot_id=10,
            local_device_id=30,
            cloud_provider_id="provider-20",
            cloud_name="second-host-device",
            api_port=30001,
            adb_port=30000,
            runtime_ip="172.18.0.2",
            host_ip="10.0.0.20",
            status="running",
            is_running=True,
        )
        device = SimpleNamespace(id=30, device_name="second-host-device", port=30001, proxy_ip="8.8.8.8", proxy_region="江苏")
        binding = AccountRuntimeBinding(
            id=40,
            account_id=50,
            slot_id=10,
            cloud_instance_id=20,
            is_current=True,
            metadata_json={},
        )
        account = Account(
            id=50,
            phone="13800000000",
            password="x",
            nickname="账号A",
            status=AccountStatus.ACTIVE,
        )
        with mock.patch.object(slot_runtime_service_module, "collect_register_slot_bindings", return_value=[
            {"slot": 8, "local_index": 1, "host_ip": "10.0.0.20", "device_ip": "10.0.0.20"},
        ]):
            preview = AccountOverviewService._build_runtime_preview(binding, slot, cloud, device)
            serialized = AccountManager._serialize_account(account, slot=slot, cloud_instance=cloud, runtime_binding=binding)

        self.assertEqual(preview["slot_index"], 8)
        self.assertEqual(preview["local_index"], 1)
        self.assertEqual(serialized["current_slot_index"], 8)
        self.assertEqual(serialized["current_local_index"], 1)

    async def test_batch_nurture_target_uses_global_slot_but_host_api_uses_local_index(self):
        class FakeNurtureHostAPI:
            calls = []

            def __init__(self, base_url: str, timeout: int = 30):
                self.base_url = base_url.rstrip("/")
                self.timeout = timeout

            async def list_android_clouds(self, index_num=None, name=None):
                self.calls.append(("list", self.base_url, index_num, name))
                return {"data": {"list": [
                    {
                        "name": "second-host-device",
                        "indexNum": 1,
                        "status": "running",
                        "ip": "172.18.0.2",
                        "portBindings": {
                            "9082/tcp": [{"HostPort": "30001"}],
                            "5555/tcp": [{"HostPort": "30000"}],
                        },
                    }
                ]}}

            @staticmethod
            def extract_items(payload):
                return payload["data"]["list"]

            async def stop_android_cloud(self, name: str):
                self.calls.append(("stop", self.base_url, None, name))

            async def start_android_cloud(self, name: str):
                self.calls.append(("start", self.base_url, None, name))
                return {"success": True}

            @staticmethod
            def is_success(payload):
                return bool(payload.get("success"))

            async def wait_for_cloud(self, name: str, desired_status: str = "running", timeout: int = 240):
                return {
                    "name": name,
                    "indexNum": 1,
                    "status": desired_status,
                    "ip": "172.18.0.2",
                    "portBindings": {
                        "9082/tcp": [{"HostPort": "30001"}],
                        "5555/tcp": [{"HostPort": "30000"}],
                    },
                }

            async def close(self):
                pass

        FakeNurtureHostAPI.calls = []
        service = object.__new__(BatchNurtureService)
        service.settings = SimpleNamespace(MYT_HOST_IP="10.0.0.10", MYT_HOST_API_TIMEOUT=20)
        service.host_api = FakeNurtureHostAPI("http://10.0.0.10:8000")

        with mock.patch.object(
            device_manager_module,
            "resolve_device_host",
            side_effect=lambda host, port=None: host,
        ), mock.patch.object(
            slot_runtime_service_module,
            "collect_register_slot_bindings",
            return_value=[{"slot": 8, "local_index": 1, "host_ip": "10.0.0.20", "device_ip": "10.0.0.20"}],
        ), mock.patch.object(
            __import__("app.services.batch_nurture_service", fromlist=["MoyuntengHostAPI"]),
            "MoyuntengHostAPI",
            FakeNurtureHostAPI,
        ):
            result = await service._ensure_target_cloud_running(
                {
                    "slot_index": 8,
                    "local_index": 1,
                    "cloud_name": "second-host-device",
                    "host_ip": "10.0.0.20",
                    "source_host_ip": "10.0.0.20",
                }
            )

        self.assertEqual(result["slot"], 8)
        self.assertEqual(result["local_index"], 1)
        self.assertEqual(result["host_api_url"], "http://10.0.0.20:8000")
        self.assertIn(("list", "http://10.0.0.20:8000", 1, None), FakeNurtureHostAPI.calls)
        self.assertNotIn(("list", "http://10.0.0.20:8000", 8, None), FakeNurtureHostAPI.calls)

    async def test_operations_center_keeps_same_local_index_on_different_hosts(self):
        from app.services.operations_center import OperationsCenterService  # noqa: E402

        slot_a = SimpleNamespace(id=1, host_ip="10.0.0.10", index_num=1, slot_name="坑位1", active_cloud_instance_id=None)
        slot_b = SimpleNamespace(id=2, host_ip="10.0.0.20", index_num=1, slot_name="坑位1", active_cloud_instance_id=None)

        rows = OperationsCenterService._build_runtime_overview_devices([slot_a, slot_b], [], [])

        self.assertEqual([row.id for row in rows], ["slot-1", "slot-2"])

    async def test_related_instance_records_are_scoped_to_device_host(self):
        target = SimpleNamespace(
            id=1,
            port=30001,
            api_version="v3",
            ip_address="10.0.0.20",
            updated_at=None,
            created_at=None,
        )
        same_host = SimpleNamespace(
            id=2,
            port=30001,
            api_version="v3",
            ip_address="10.0.0.20",
            updated_at=None,
            created_at=None,
        )
        other_host = SimpleNamespace(
            id=3,
            port=30001,
            api_version="v3",
            ip_address="10.0.0.10",
            updated_at=None,
            created_at=None,
        )

        class FakeScalarResult:
            def all(self):
                return [target, same_host]

        class FakeExecuteResult:
            def scalars(self):
                return FakeScalarResult()

        db = mock.Mock()
        db.execute = mock.AsyncMock(return_value=FakeExecuteResult())

        records = await DeviceManager._get_related_instance_records(db, target)

        self.assertEqual([item.id for item in records], [1, 2])
        executed_query = db.execute.await_args.args[0]
        query_text = str(executed_query.compile(compile_kwargs={"literal_binds": True}))
        self.assertIn("devices.ip_address = '10.0.0.20'", query_text)
        self.assertNotIn(other_host, records)


if __name__ == "__main__":
    unittest.main()
