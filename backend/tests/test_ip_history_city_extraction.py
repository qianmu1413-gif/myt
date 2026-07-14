import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.services.xhs_app_backup_restore import XHSAppBackupRestoreService  # noqa: E402


class IPHistoryCityExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "ip-history-test.db"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}")
        self.session_factory = sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
            autocommit=False,
        )
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    CREATE TABLE accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        xhs_user_id VARCHAR(100),
                        phone VARCHAR(32),
                        nickname VARCHAR(100),
                        display_name VARCHAR(100),
                        current_ip VARCHAR(64),
                        proxy_region VARCHAR(128)
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE account_profile_observations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        account_id INTEGER NOT NULL,
                        source VARCHAR(64),
                        observed_ip VARCHAR(64),
                        proxy_region VARCHAR(128),
                        payload_json TEXT,
                        observed_at DATETIME
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE devices (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        device_name VARCHAR(128),
                        proxy_region VARCHAR(128),
                        proxy_ip VARCHAR(64)
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE slots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        index_num INTEGER
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE cloud_instances (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        slot_id INTEGER,
                        local_device_id INTEGER,
                        cloud_name VARCHAR(255),
                        runtime_ip VARCHAR(64),
                        host_ip VARCHAR(64),
                        api_port INTEGER,
                        adb_port INTEGER,
                        status VARCHAR(32),
                        is_running INTEGER
                    )
                    """
                )
            )

    async def asyncTearDown(self):
        await self.engine.dispose()
        self._tmpdir.cleanup()

    async def _new_service(self):
        session = self.session_factory()
        service = object.__new__(BatchNurtureService)
        service.db = session
        return service, session

    async def test_load_account_proxy_history_extracts_city_and_order(self):
        async with self.session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO account_profile_observations (account_id, source, observed_ip, proxy_region, payload_json, observed_at)
                    VALUES
                    (:account_id, 'nurture_proxy_switch', '36.212.11.11', '江苏省', :payload_new, '2026-04-24 10:00:00'),
                    (:account_id, 'register_proxy_assignment', '36.212.22.22', '江苏省', :payload_old, '2026-04-24 09:00:00')
                    """
                ),
                {
                    "account_id": 1,
                    "payload_new": json.dumps(
                        {
                            "selected_proxy": {
                                "ip": "36.212.11.11",
                                "area_name": "江苏省",
                                "regionName": "江苏省",
                                "city": "苏州市",
                                "order_id": 9001,
                                "match_scope": "city",
                            }
                        },
                        ensure_ascii=False,
                    ),
                    "payload_old": json.dumps(
                        {
                            "selected_proxy": {
                                "ip": "36.212.22.22",
                                "area_name": "江苏省",
                                "regionName": "江苏省",
                                "city": "无锡市",
                                "order_id": 9001,
                                "match_scope": "city",
                            }
                        },
                        ensure_ascii=False,
                    ),
                },
            )
            await session.commit()

        service, session = await self._new_service()
        try:
            result = await service._load_account_proxy_history(1, None)
        finally:
            await session.close()

        self.assertEqual(result["current_ip"], "36.212.11.11")
        self.assertEqual(result["proxy_region"], "江苏省")
        self.assertEqual(result["proxy_city"], "苏州")
        self.assertEqual(result["order_id"], 9001)
        self.assertEqual(result["ip_history"], ["36.212.11.11", "36.212.22.22"])

    async def test_load_account_proxy_history_ignores_mismatched_city_region(self):
        async with self.session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO account_profile_observations (account_id, source, observed_ip, proxy_region, payload_json, observed_at)
                    VALUES (:account_id, 'register_proxy_assignment', '36.212.33.33', '江苏省', :payload_json, '2026-04-24 10:00:00')
                    """
                ),
                {
                    "account_id": 2,
                    "payload_json": json.dumps(
                        {
                            "selected_proxy": {
                                "ip": "36.212.33.33",
                                "area_name": "江苏省",
                                "regionName": "浙江省",
                                "city": "杭州市",
                                "order_id": 9002,
                                "match_scope": "city",
                            }
                        },
                        ensure_ascii=False,
                    ),
                },
            )
            await session.commit()

        service, session = await self._new_service()
        try:
            result = await service._load_account_proxy_history(2, None)
        finally:
            await session.close()

        self.assertEqual(result["current_ip"], "36.212.33.33")
        self.assertEqual(result["proxy_region"], "江苏省")
        self.assertEqual(result["proxy_city"], "")
        self.assertEqual(result["order_id"], 9002)

    async def test_load_account_proxy_history_falls_back_to_device_when_readonly_sync_has_no_public_ip(self):
        async with self.session_factory() as session:
            await session.execute(
                text("INSERT INTO devices (id, proxy_region, proxy_ip) VALUES (9, '安徽省', '36.99.88.77')")
            )
            await session.execute(
                text(
                    """
                    INSERT INTO account_profile_observations (account_id, source, observed_ip, proxy_region, payload_json, observed_at)
                    VALUES (:account_id, 'readonly_sync', '10.0.0.8', '', '{}', '2026-04-24 10:00:00')
                    """
                ),
                {"account_id": 3},
            )
            await session.commit()

        service, session = await self._new_service()
        try:
            result = await service._load_account_proxy_history(3, 9)
        finally:
            await session.close()

        self.assertEqual(result["current_ip"], "36.99.88.77")
        self.assertEqual(result["proxy_region"], "安徽省")
        self.assertEqual(result["proxy_city"], "")
        self.assertEqual(result["ip_history"], ["36.99.88.77"])

    async def test_restore_proxy_location_can_extract_city_from_geo_lookup(self):
        with mock.patch.object(
            XHSAppBackupRestoreService,
            "_lookup_ip_location_sync",
            return_value={
                "regionName": "浙江省",
                "city": "杭州市",
                "query": "36.212.55.55",
            },
        ):
            result = XHSAppBackupRestoreService._resolve_source_proxy_location(
                {},
                {"ip": "36.212.55.55"},
                binding={},
            )

        self.assertEqual(result["source"], "ip_geo_lookup")
        self.assertEqual(result["effective_region"], "浙江")
        self.assertEqual(result["effective_city"], "杭州")

    async def test_load_offline_cloud_fallbacks_recovers_slot_from_cloud_instance(self):
        async with self.session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO accounts (id, xhs_user_id, phone, nickname, display_name)
                    VALUES (68, '95875154866', '+61468293451', '小红薯69D59D69', '小红薯69D59D69')
                    """
                )
            )
            await session.execute(
                text(
                    """
                    INSERT INTO devices (id, device_name, proxy_region, proxy_ip)
                    VALUES (11, '95875154866', '江苏省', '36.212.66.66')
                    """
                )
            )
            await session.execute(
                text(
                    """
                    INSERT INTO slots (id, index_num)
                    VALUES (4, 4)
                    """
                )
            )
            await session.execute(
                text(
                    """
                    INSERT INTO cloud_instances (
                        id, slot_id, local_device_id, cloud_name, runtime_ip, host_ip, api_port, adb_port, status, is_running
                    ) VALUES (
                        101, 4, 11, '95875154866', '', '192.168.2.125', 30301, 30300, 'exited', 0
                    )
                    """
                )
            )
            await session.commit()

        service, session = await self._new_service()
        async def fake_inventory():
            return {
                "95875154866": {
                    "name": "95875154866",
                    "status": "exited",
                    "indexNum": 4,
                    "ip": "",
                    "portBindings": {
                        "5555/tcp": [{"HostPort": "30300"}],
                        "9082/tcp": [{"HostPort": "30301"}],
                    },
                }
            }
        service._load_host_cloud_inventory = fake_inventory  # type: ignore[method-assign]
        try:
            fallback_map = await service._load_offline_cloud_fallbacks(
                {68},
                {
                    68: {
                        "id": 68,
                        "xhs_user_id": "95875154866",
                        "current_slot_index": None,
                        "runtime_history_preview": [],
                    }
                },
            )
        finally:
            await session.close()

        self.assertIn(68, fallback_map)
        self.assertEqual(fallback_map[68]["slot_index"], 4)
        self.assertEqual(fallback_map[68]["cloud_name"], "95875154866")
        self.assertEqual(fallback_map[68]["device_id"], 11)
        self.assertEqual(fallback_map[68]["source"], "host_slot_inventory")

    def test_reference_proxy_ip_override_keeps_history_ip_as_reference(self):
        targets = [
            {
                "account_id": 68,
                "current_ip": "58.209.33.212",
                "ip_history": ["49.84.145.158", "58.209.33.212", "49.84.145.158"],
                "ip_history_entries": [
                    {
                        "ip": "49.84.145.158",
                        "proxy_region": "江苏省",
                        "proxy_city": "苏州市",
                        "order_id": 3271066,
                        "source": "register_proxy_assignment",
                    }
                ],
            },
            {
                "account_id": 69,
                "current_ip": "36.212.11.11",
                "ip_history": ["36.212.22.22"],
            },
        ]

        updated = BatchNurtureService._apply_account_proxy_overrides(
            targets,
            {
                "overrides": [
                    {
                        "account_id": 68,
                        "reference_proxy_ip": "49.84.145.158",
                    }
                ]
            },
        )

        self.assertEqual(updated[0]["current_ip"], "58.209.33.212")
        self.assertEqual(updated[0]["reference_proxy_ip"], "49.84.145.158")
        self.assertEqual(updated[0]["reference_proxy_source"], "register_proxy_assignment")
        self.assertEqual(updated[0]["reference_proxy_region"], "江苏省")
        self.assertEqual(updated[0]["reference_proxy_city"], "苏州")
        self.assertEqual(updated[0]["reference_proxy_order_id"], 3271066)
        self.assertNotIn("order_id", updated[0])
        self.assertTrue(updated[0]["force_new_proxy_ip"])
        self.assertEqual(updated[0]["ip_history"], ["49.84.145.158", "58.209.33.212"])
        self.assertEqual(updated[1]["current_ip"], "36.212.11.11")
        self.assertEqual(updated[1]["ip_history"], ["36.212.22.22"])

    async def test_restore_account_target_uses_backup_manifest_proxy_reference(self):
        archive_path = Path(self._tmpdir.name) / "小十-95828950082-xhs-app-20260602_141907.tar.gz"
        manifest_path = archive_path.with_name("小十-95828950082-xhs-app-20260602_141907.manifest.json")
        manifest_path.write_text(
            json.dumps(
                {
                    "myt_device_profile": {
                        "index_num": 2,
                        "proxy": {
                            "ip": "s104796.ips5.vip",
                            "port": 9125,
                            "username": "3174300",
                            "password": "secret",
                            "area_name": "江苏省",
                            "provider_city": "苏州市",
                        },
                    },
                    "live_proxy_profile": {
                        "proxy": {
                            "ip": "s127295.ips5.vip",
                            "port": 9125,
                            "username": "3174300",
                            "password": "secret",
                            "area_name": "江苏省",
                            "provider_city": "苏州市",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        service, session = await self._new_service()
        try:
            with mock.patch.object(
                BatchNurtureService,
                "_display_account_name",
                return_value="小十",
            ):
                target = await service._build_restore_account_target(
                    {
                        "id": 88,
                        "nickname": "小十",
                        "xhs_user_id": "95828950082",
                        "phone": "",
                    },
                    {
                        "archive_path": str(archive_path),
                        "archive_name": archive_path.name,
                        "match_reason": "匹配小红书号 95828950082",
                    },
                )
        finally:
            await session.close()

        self.assertIsNotNone(target)
        assert target is not None
        self.assertTrue(target["restore_required"])
        self.assertEqual(target["reference_proxy_order_id"], 3174300)
        self.assertIsNone(target["order_id"])
        self.assertEqual(target["historical_proxy_order_id"], 3174300)
        self.assertEqual(target["reference_proxy_region"], "江苏省")
        self.assertEqual(target["reference_proxy_city"], "苏州")
        self.assertEqual(target["reference_proxy_endpoint"], "s127295.ips5.vip")
        self.assertEqual(target["reference_proxy_source"], "backup_manifest:live_proxy_profile")
        self.assertTrue(target["force_new_proxy_ip"])
