import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import create_engine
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

from app.database import _ensure_proxy_order_lease_tables  # noqa: E402
from app.services.proxy_order_lease_service import (  # noqa: E402
    ProxyOrderLeaseBusyError,
    ProxyOrderLeaseService,
)
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402
from xhs_batch_scheduler import XHSBatchScheduler, _drop_or_raise_conflicted_order_slots  # noqa: E402


class ProxyOrderCoordinationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._previous_async_factory = ProxyOrderLeaseService._async_session_factory
        self._previous_sync_engine_override = ProxyOrderLeaseService._sync_engine_override
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "lease-test.db"
        self.sync_engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        with self.sync_engine.begin() as connection:
            _ensure_proxy_order_lease_tables(connection)
        self.async_engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}")
        self.async_session_factory = sessionmaker(
            self.async_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
            autocommit=False,
        )
        ProxyOrderLeaseService._async_session_factory = self.async_session_factory
        ProxyOrderLeaseService._sync_engine_override = self.sync_engine

    async def asyncTearDown(self):
        ProxyOrderLeaseService._async_session_factory = self._previous_async_factory
        ProxyOrderLeaseService._sync_engine_override = self._previous_sync_engine_override
        await self.async_engine.dispose()
        self.sync_engine.dispose()
        self._tmpdir.cleanup()

    async def test_proxy_order_lease_blocks_second_owner(self):
        lease = ProxyOrderLeaseService.acquire_sync(
            9001,
            owner_type="unit_test",
            owner_key="owner-a",
            holder_label="测试持有者A",
            lease_reason="unit_test",
        )
        self.assertEqual(lease["order_id"], 9001)
        self.assertTrue(lease["is_active"])

        with self.assertRaises(ProxyOrderLeaseBusyError):
            ProxyOrderLeaseService.acquire_sync(
                9001,
                owner_type="unit_test",
                owner_key="owner-b",
                holder_label="测试持有者B",
                lease_reason="unit_test",
            )

        released = ProxyOrderLeaseService.release_sync(
            9001,
            owner_type="unit_test",
            owner_key="owner-a",
        )
        self.assertTrue(released)

        reacquired = await ProxyOrderLeaseService.acquire(
            9001,
            owner_type="unit_test",
            owner_key="owner-b",
            holder_label="测试持有者B",
            lease_reason="unit_test",
        )
        self.assertEqual(reacquired["owner_key"], "owner-b")

    async def test_registration_pipeline_resolves_lease_order_from_checkpoint(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._checkpoint_state = {
            "version": 1,
            "stages": {
                "proxy_assignment": {
                    "status": "success",
                    "data": {"order_id": 3210},
                }
            },
        }
        self.assertEqual(pipeline._resolve_canghai_order_ids_for_lease({}), [3210])

    async def test_list_active_leases_sync_without_filter(self):
        ProxyOrderLeaseService.acquire_sync(
            2001,
            owner_type="unit_test",
            owner_key="owner-all-1",
            holder_label="A",
            lease_reason="unit_test",
        )
        ProxyOrderLeaseService.acquire_sync(
            2002,
            owner_type="unit_test",
            owner_key="owner-all-2",
            holder_label="B",
            lease_reason="unit_test",
        )
        leases = ProxyOrderLeaseService.list_active_leases_sync()
        self.assertEqual(sorted(leases), [2001, 2002])

    async def test_scheduler_skips_externally_leased_order(self):
        scheduler = XHSBatchScheduler(
            {
                "name": "lease-scheduler-test",
                "slot_bindings": [{"slot": 1, "order_id": 1001, "device_name": "slot-1"}],
                "total_jobs": 1,
                "pipeline": {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "canghaiip",
                },
            },
            config_path=PROJECT_ROOT / "tmp" / "lease-scheduler-test.json",
        )
        binding = scheduler.slot_bindings[0]
        job = scheduler.jobs[0]
        with mock.patch.object(
            ProxyOrderLeaseService,
            "get_active_lease_sync",
            return_value={
                "order_id": 1001,
                "holder_label": "其他计划",
                "expires_at": "2099-01-01 00:00:00.000000",
                "is_active": True,
            },
        ):
            order_id, snapshot = scheduler._acquire_order_for_job_locked(binding, job)
        self.assertIsNone(order_id)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.state, "leased")
        self.assertIn("其他计划", snapshot.last_error)

    async def test_scheduler_preflight_drops_duplicate_order_slots_for_auto_run(self):
        config = {
            "slot_bindings": [
                {"slot": 1, "order_id": 1001, "device_name": "slot-1"},
                {"slot": 2, "order_id": 1002, "device_name": "slot-2"},
                {"slot": 3, "order_id": 1002, "device_name": "slot-3"},
            ]
        }
        with mock.patch("xhs_batch_scheduler.collect_register_slot_bindings", return_value=[]):
            _drop_or_raise_conflicted_order_slots(config, explicit_slots=False)
        self.assertEqual([item["slot"] for item in config["slot_bindings"]], [1])

    async def test_scheduler_preflight_blocks_explicit_duplicate_order_slots(self):
        config = {
            "slot_bindings": [
                {"slot": 2, "order_id": 1002, "device_name": "slot-2"},
                {"slot": 3, "order_id": 1002, "device_name": "slot-3"},
            ]
        }
        with mock.patch("xhs_batch_scheduler.collect_register_slot_bindings", return_value=[]):
            with self.assertRaisesRegex(ValueError, "IP订单 1002"):
                _drop_or_raise_conflicted_order_slots(config, explicit_slots=True)
