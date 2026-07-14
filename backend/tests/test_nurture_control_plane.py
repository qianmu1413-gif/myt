import asyncio
import os
import sys
import threading
import time
import tempfile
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

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import app.services.batch_nurture_service as batch_nurture_service_module  # noqa: E402
import app.services.xhs_nurture_runner as xhs_nurture_runner_module  # noqa: E402
import app.api.v1.nurturing as nurturing_api_module  # noqa: E402
import xhs_nurture_flow as xhs_nurture_flow_module  # noqa: E402
from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.services.xhs_nurture_runner import (  # noqa: E402
    XHSNurtureOptions,
    XHSNurtureRuntime,
)


class NurtureControlPlaneTests(unittest.IsolatedAsyncioTestCase):
    def test_build_flow_stop_race_returns_cancelled_without_entering_ui(self):
        runtime = XHSNurtureRuntime(host="127.0.0.1", adb_port=5555)
        options = XHSNurtureOptions(keyword="主搜索词", target_users=("作者",))

        for build_outcome in ("raise", "success"):
            with self.subTest(build_outcome=build_outcome):
                stop_event = threading.Event()

                def fake_build_flow(**_kwargs):
                    stop_event.set()
                    if build_outcome == "raise":
                        raise RuntimeError("build interrupted by stop")
                    return SimpleNamespace()

                with tempfile.TemporaryDirectory() as temp_dir:
                    with (
                        mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(temp_dir)),
                        mock.patch.object(
                            xhs_nurture_flow_module,
                            "collect_profile_with_retry",
                            return_value={},
                        ),
                        mock.patch.object(
                            xhs_nurture_flow_module,
                            "build_interaction_flow",
                            side_effect=fake_build_flow,
                        ),
                        mock.patch.object(
                            xhs_nurture_flow_module,
                            "prepare_interaction_session",
                        ) as prepare_search,
                        mock.patch.object(
                            xhs_nurture_flow_module,
                            "prepare_home_feed_session",
                        ) as prepare_home,
                    ):
                        result = xhs_nurture_runner_module._run_nurture_sync(
                            runtime,
                            options=options,
                            stop_event=stop_event,
                        )

                self.assertTrue(result["cancelled"])
                self.assertTrue(result["nurture"]["cancelled"])
                prepare_search.assert_not_called()
                prepare_home.assert_not_called()

    def test_stop_race_skips_iteration_recovery_ui(self):
        recover_session = mock.Mock(return_value="unexpected_recovery")

        recovery_mode, recovery_error, stopped = (
            xhs_nurture_runner_module._recover_iteration_after_error(
                stop_requested=lambda: True,
                recover_session=recover_session,
            )
        )

        self.assertTrue(stopped)
        self.assertEqual(recovery_mode, "stop_requested")
        self.assertEqual(recovery_error, "")
        recover_session.assert_not_called()

    def test_search_session_prepares_current_task_before_any_query_submission(self):
        old_keyword = "上一包旧搜索词"
        current_keyword = "当前包主搜索词"
        flow = SimpleNamespace(
            config=SimpleNamespace(keyword=old_keyword),
            submitted_search_query_keys=set(),
            restored=False,
        )
        task = xhs_nurture_runner_module.XHSNurtureSearchTask(
            keyword=current_keyword,
            target_users=("当前作者",),
            note_title_keywords=("当前标题",),
            target_note_specs=({"note_id": "current-note"},),
        )
        call_order: list[str] = []
        submitted_queries: list[str] = []

        def configure_task(target_flow, *, keyword, **_kwargs):
            call_order.append("configure")
            target_flow.config.keyword = keyword

        def restore_task_state(target_flow, state):
            call_order.append("restore")
            target_flow.restored = True
            target_flow.submitted_search_query_keys = set(
                (state or {}).get("submitted_search_query_keys") or ()
            )

        def claim_and_submit_current_query() -> bool:
            query = flow.config.keyword
            if query in flow.submitted_search_query_keys:
                return False
            flow.submitted_search_query_keys.add(query)
            submitted_queries.append(query)
            return True

        def ensure_session_mode(mode):
            self.assertEqual(mode, "search")
            call_order.append("prepare")
            self.assertTrue(flow.restored)
            self.assertEqual(flow.config.keyword, current_keyword)
            self.assertTrue(claim_and_submit_current_query())

        xhs_nurture_runner_module._configure_search_task_before_session(
            flow,
            task,
            task_state={"submitted_search_query_keys": []},
            should_restore_state=True,
            configure_task=configure_task,
            restore_task_state=restore_task_state,
            ensure_session_mode=ensure_session_mode,
        )

        # run_probe 后续再次 claim 同一 query 时必须被拦截，不重复提交。
        self.assertFalse(claim_and_submit_current_query())
        self.assertEqual(call_order, ["configure", "restore", "prepare"])
        self.assertEqual(submitted_queries, [current_keyword])
        self.assertNotIn(old_keyword, submitted_queries)

    def test_priority_blogger_summary_separates_processed_whitelist_notes(self):
        summary = xhs_nurture_runner_module._build_priority_blogger_summary(
            {
                "priority_blogger_whitelist_hit": 3,
                "priority_blogger_note_processed": 2,
                "priority_blogger_like_satisfied": 2,
                "priority_blogger_collect_satisfied": 2,
            },
            ("白名博主",),
        )

        self.assertEqual(summary["hit_count"], 3)
        self.assertEqual(summary["note_processed_count"], 2)

    async def test_request_cancel_is_cooperative_and_does_not_cancel_active_worker(self):
        batch_id = "nurture_cooperative_cancel"
        worker_started = asyncio.Event()

        async def fake_worker():
            worker_started.set()
            await asyncio.Event().wait()

        worker = asyncio.create_task(fake_worker())
        await worker_started.wait()
        BatchNurtureService._clear_cancel_request(batch_id)
        BatchNurtureService._register_active_tasks(batch_id, [worker])
        try:
            self.assertTrue(BatchNurtureService.request_cancel(batch_id))
            await asyncio.sleep(0)
            self.assertTrue(BatchNurtureService._is_cancel_requested(batch_id))
            self.assertFalse(worker.cancelled())
            self.assertFalse(worker.done())
        finally:
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker
            BatchNurtureService._unregister_active_tasks(batch_id)
            BatchNurtureService._clear_cancel_request(batch_id)

    async def test_registering_account_workers_preserves_early_cancel_request(self):
        batch_id = "nurture_early_cancel"
        worker = asyncio.create_task(asyncio.sleep(10))
        BatchNurtureService._clear_cancel_request(batch_id)
        BatchNurtureService.request_cancel(batch_id)
        try:
            BatchNurtureService._register_active_tasks(batch_id, [worker])
            self.assertTrue(BatchNurtureService._is_cancel_requested(batch_id))
        finally:
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker
            BatchNurtureService._unregister_active_tasks(batch_id)
            BatchNurtureService._clear_cancel_request(batch_id)

    def test_single_target_package_uses_remaining_global_deadline(self):
        task = xhs_nurture_runner_module.XHSNurtureSearchTask(
            keyword="主搜索词",
            target_users=("作者",),
            note_title_keywords=("短标题",),
            target_note_specs=({"note_id": "note-one"},),
        )

        self.assertEqual(
            xhs_nurture_runner_module._target_note_package_slice_seconds(
                task,
                configured_slice_seconds=180.0,
                remaining_time_seconds=10_800.0,
            ),
            10_800.0,
        )
        self.assertEqual(
            xhs_nurture_runner_module._target_note_package_slice_seconds(
                task,
                configured_slice_seconds=180.0,
                remaining_time_seconds=240.0,
            ),
            240.0,
        )
        self.assertEqual(
            xhs_nurture_runner_module._target_note_package_slice_seconds(
                task,
                configured_slice_seconds=360.0,
                remaining_time_seconds=10_800.0,
            ),
            10_800.0,
        )

    async def test_run_nurture_cancel_waits_for_thread_exit_and_does_not_start_next_round(self):
        started = threading.Event()
        exited = threading.Event()
        actions: list[str] = []

        def fake_run_sync(_runtime, *, options, stop_event=None):
            self.assertIsNotNone(options)
            self.assertIsNotNone(stop_event)
            actions.append("round-1")
            started.set()
            while not stop_event.wait(0.005):
                pass
            # 模拟当前同步轮次收尾；外层不能在这之前报 cancelled。
            time.sleep(0.05)
            if not stop_event.is_set():
                actions.append("round-2")
            actions.append("thread-exited")
            exited.set()
            return {
                "success": False,
                "nurture": {
                    "search_task_progress": [
                        {
                            "keyword": "主搜索词",
                            "target_note_specs": [
                                {"note_id": "note-finished", "status": "completed", "processed_count": 1}
                            ],
                        }
                    ]
                },
            }

        with mock.patch.object(xhs_nurture_runner_module, "_run_nurture_sync", side_effect=fake_run_sync):
            task = asyncio.create_task(
                xhs_nurture_runner_module.run_nurture(
                    XHSNurtureRuntime(host="127.0.0.1", adb_port=5555),
                    options=XHSNurtureOptions(keyword="主搜索词", target_users=("作者",)),
                    return_cancelled_result=True,
                )
            )
            self.assertTrue(await asyncio.to_thread(started.wait, 1.0))
            cancel_started = time.monotonic()
            task.cancel()
            result = await task

        self.assertTrue(exited.is_set())
        self.assertGreaterEqual(time.monotonic() - cancel_started, 0.04)
        self.assertEqual(actions, ["round-1", "thread-exited"])
        self.assertTrue(result["cancelled"])
        self.assertTrue(result["nurture"]["cancelled"])
        self.assertEqual(
            result["nurture"]["search_task_progress"][0]["target_note_specs"][0]["note_id"],
            "note-finished",
        )

    async def test_run_nurture_default_cancel_still_propagates_to_other_callers(self):
        started = threading.Event()
        exited = threading.Event()

        def fake_run_sync(_runtime, *, options, stop_event=None):
            self.assertIsNotNone(options)
            self.assertIsNotNone(stop_event)
            started.set()
            stop_event.wait(1.0)
            exited.set()
            return {"success": False, "nurture": {"cancelled": True}}

        with mock.patch.object(xhs_nurture_runner_module, "_run_nurture_sync", side_effect=fake_run_sync):
            task = asyncio.create_task(
                xhs_nurture_runner_module.run_nurture(
                    XHSNurtureRuntime(host="127.0.0.1", adb_port=5555),
                    options=XHSNurtureOptions(keyword="主搜索词", target_users=("作者",)),
                )
            )
            self.assertTrue(await asyncio.to_thread(started.wait, 1.0))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        self.assertTrue(exited.is_set())

    def test_sync_runner_honors_stop_before_any_profile_or_flow_ui(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(temp_dir)):
                result = xhs_nurture_runner_module._run_nurture_sync(
                    XHSNurtureRuntime(host="127.0.0.1", adb_port=5555),
                    options=XHSNurtureOptions(keyword="主搜索词", target_users=("作者",)),
                    stop_requested=lambda: True,
                )

        self.assertFalse(result["success"])
        self.assertTrue(result["cancelled"])
        self.assertTrue(result["nurture"]["cancelled"])
        self.assertEqual(result["nurture"]["iterations_total"], 0)

    def test_home_feed_stop_before_open_does_not_touch_device(self):
        emitted_actions: list[str] = []

        class FakeRecorder:
            def emit_action(self, action, **_payload):
                emitted_actions.append(action)

        flow = SimpleNamespace(recorder=FakeRecorder())
        result = xhs_nurture_flow_module.run_home_feed_browse_iteration(
            flow,
            iteration_index=1,
            max_feed_swipes=8,
            min_dwell_seconds=4,
            max_dwell_seconds=5,
            min_note_swipes=1,
            max_note_swipes=2,
            stop_requested=lambda: True,
        )

        self.assertTrue(result["stop_requested"])
        self.assertEqual(result["opened_notes"], 0)
        self.assertEqual(emitted_actions, ["nurture_stop_requested"])

    async def test_cancel_api_keeps_active_batch_non_terminal_until_worker_exits(self):
        executed_sql: list[str] = []
        executed_params: list[dict] = []

        class FakeDB:
            async def execute(self, statement, params):
                executed_sql.append(str(statement))
                executed_params.append(dict(params))
                return SimpleNamespace(rowcount=1)

            async def commit(self):
                return None

        with (
            mock.patch.object(BatchNurtureService, "request_cancel", return_value=True),
            mock.patch.object(BatchNurtureService, "_has_active_worker", return_value=True),
        ):
            result = await nurturing_api_module.cancel_nurturing_batch(
                "nurture_running",
                db=FakeDB(),
            )

        self.assertEqual(result["data"]["status"], "cancelling")
        self.assertTrue(result["data"]["stop_requested"])
        self.assertEqual(len(executed_sql), 1)
        self.assertIn("SET summary", executed_sql[0])
        self.assertNotIn("SET status = 'cancelled'", executed_sql[0])
        self.assertEqual(executed_params[0]["batch_id"], "nurture_running")

    async def test_cancel_api_can_finalize_batch_without_active_worker(self):
        executed_sql: list[str] = []

        class FakeDB:
            async def execute(self, statement, _params):
                executed_sql.append(str(statement))
                return SimpleNamespace(rowcount=1)

            async def commit(self):
                return None

        with (
            mock.patch.object(BatchNurtureService, "request_cancel", return_value=False),
            mock.patch.object(BatchNurtureService, "_has_active_worker", return_value=False),
        ):
            result = await nurturing_api_module.cancel_nurturing_batch(
                "nurture_idle",
                db=FakeDB(),
            )

        self.assertEqual(result["data"]["status"], "cancelled")
        self.assertIn("SET status = 'cancelled'", executed_sql[0])

    async def test_proxy_quota_pause_uses_cooperative_non_terminal_status(self):
        executed_sql: list[str] = []
        pushed_payloads: list[dict] = []

        class FakeSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def execute(self, statement, _params):
                executed_sql.append(str(statement))
                return SimpleNamespace(rowcount=1)

            async def commit(self):
                return None

        service = BatchNurtureService.__new__(BatchNurtureService)
        service._account_progress_cache = {}
        service.request_cancel = mock.Mock(return_value=True)
        service._append_task_log = mock.AsyncMock()

        async def fake_push(_batch_id, payload):
            pushed_payloads.append(dict(payload))

        with (
            mock.patch.object(batch_nurture_service_module, "AsyncSessionLocal", side_effect=FakeSession),
            mock.patch.object(batch_nurture_service_module.cache_service, "delete", new=mock.AsyncMock()),
            mock.patch.object(batch_nurture_service_module, "push_task_progress_update", side_effect=fake_push),
        ):
            await service._pause_batch_for_proxy_quota(
                batch_id="nurture_proxy_quota",
                account_id=646,
                device_id=403,
                error_text="月卡调换额度已用完",
            )

        service.request_cancel.assert_called_once_with(
            "nurture_proxy_quota",
            exclude_current=True,
        )
        self.assertEqual(len(executed_sql), 1)
        self.assertIn("SET summary", executed_sql[0])
        self.assertNotIn("SET status = 'cancelled'", executed_sql[0])
        self.assertEqual(pushed_payloads[-1]["status"], "cancelling")

    async def test_single_search_iteration_stops_before_starting_another_note(self):
        emitted_actions: list[str] = []

        class FakeRecorder:
            def emit_action(self, action, **_payload):
                emitted_actions.append(action)

        flow = SimpleNamespace(
            config=SimpleNamespace(
                keyword="主搜索词",
                target_users=[],
                target_note_title_keywords=[],
                target_note_specs=[],
                allow_title_search_fallback=True,
                browse_only=False,
            ),
            target_search_plans=[
                SimpleNamespace(
                    query="主搜索词",
                    mode="keyword",
                    source_titles=(),
                    source_spec_keys=(),
                )
            ],
            target_processed_counts={},
            target_title_processed_counts={},
            target_spec_processed_counts={},
            comments_sent_count=0,
            recorder=FakeRecorder(),
            _all_search_expansion_targets_completed=lambda: False,
            _remaining_target_titles=lambda: [],
            _remaining_target_spec_keys=lambda: [],
        )

        result = xhs_nurture_flow_module.run_probe_style_iteration(
            flow,
            iteration_index=1,
            target_notes_per_user=1,
            search_max_scrolls=8,
            min_dwell_seconds=4,
            max_dwell_seconds=5,
            min_note_swipes=0,
            max_note_swipes=1,
            like=True,
            collect=True,
            stop_requested=lambda: True,
        )

        self.assertTrue(result["stop_requested"])
        self.assertEqual(result["processed_notes"], 0)
        self.assertEqual(emitted_actions, ["nurture_stop_requested"])

    async def test_failed_or_cancelled_progress_excludes_only_completed_and_normal_not_found(self):
        note_ids = {
            "completed": "note-completed",
            "not_found": "note-not-found",
            "partial": "note-partial",
            "runtime_failed": "note-runtime-failed",
        }
        historical_config = {
            "account_ids": [1],
            "search_tasks": [
                {
                    "keyword": "主搜索词",
                    "target_note_specs": [
                        {"note_id": note_id} for note_id in note_ids.values()
                    ],
                }
            ],
        }
        progress_payload = {
            "nurture": {
                "search_task_progress": [
                    {
                        "keyword": "主搜索词",
                        "exhausted": True,
                        "target_note_specs": [
                            {
                                "note_id": note_ids["completed"],
                                "status": "completed",
                                "processed_count": 1,
                            },
                            {
                                "note_id": note_ids["not_found"],
                                "status": "not_found_after_all_searches",
                                "processed_count": 0,
                            },
                            {
                                "note_id": note_ids["partial"],
                                "status": "partial_action_failed",
                                "processed_count": 0,
                            },
                            {
                                "note_id": note_ids["runtime_failed"],
                                "status": "runtime_failed",
                                "processed_count": 0,
                            },
                        ],
                    }
                ]
            }
        }

        class FakeResult:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return self._rows

        class FakeDB:
            async def execute(self, statement, *_args, **_kwargs):
                if "SELECT tpl.payload" in str(statement):
                    return FakeResult([(BatchNurtureService._dump_json(progress_payload),)])
                return FakeResult(
                    [
                        (
                            "nurture_failed_partial",
                            "failed",
                            "2026-07-10 17:00:00",
                            BatchNurtureService._dump_json(historical_config),
                        )
                    ]
                )

        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB()
        selected, skipped = await service._filter_repeated_target_material_accounts(
            [{"account_id": 1, "account_name": "原账号", "slot_index": 3}],
            historical_config,
        )

        self.assertEqual(skipped, [])
        self.assertEqual(
            selected[0]["_repeated_target_material_keys"],
            [f'note:{note_ids["completed"]}', f'note:{note_ids["not_found"]}'],
        )
        resolved = BatchNurtureService._resolve_account_specific_config(
            {
                **historical_config,
                "account_excluded_target_material_keys": {
                    "1": selected[0]["_repeated_target_material_keys"],
                },
            },
            1,
        )
        self.assertEqual(
            BatchNurtureService._target_material_keys(resolved),
            [f'note:{note_ids["partial"]}', f'note:{note_ids["runtime_failed"]}'],
        )

    async def test_device_task_cleanup_is_conditional_and_retries_transient_failure(self):
        self.assertTrue(
            BatchNurtureService._device_task_marker_matches_batch(
                "养号 nurture_current",
                "nurture_current",
            )
        )
        self.assertFalse(
            BatchNurtureService._device_task_marker_matches_batch(
                "养号 nurture_newer",
                "nurture_current",
            )
        )

        attempts = 0
        executed_params = []

        class FakeResult:
            rowcount = 1

        class FakeSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def execute(self, _statement, params):
                nonlocal attempts
                attempts += 1
                executed_params.append(dict(params))
                if attempts < 3:
                    raise RuntimeError("database is locked")
                return FakeResult()

            async def commit(self):
                return None

        service = BatchNurtureService.__new__(BatchNurtureService)
        with mock.patch.object(batch_nurture_service_module, "AsyncSessionLocal", side_effect=FakeSession):
            cleared = await service._clear_device_task_status(
                403,
                batch_id="nurture_current",
                attempts=3,
            )

        self.assertTrue(cleared)
        self.assertEqual(attempts, 3)
        self.assertEqual(
            executed_params[-1]["expected_task_name"],
            "养号 nurture_current",
        )

    async def test_restored_account_uses_runtime_device_id_for_cancel_cleanup(self):
        service = BatchNurtureService.__new__(BatchNurtureService)
        service._account_progress_cache = {}
        service._read_account_comments_sent_today = mock.AsyncMock(return_value=0)
        service._update_task_progress = mock.AsyncMock()
        service._append_task_log = mock.AsyncMock()
        service._prepare_restored_account_runtime = mock.AsyncMock(
            return_value={
                "cloud_name": "xhs-regbackup-slot3",
                "host_ip": "192.168.2.125",
                "adb_port": 30200,
                "api_port": 30201,
                "device_id": 403,
                "started_by_task": False,
            }
        )
        service._wait_for_runtime_device_ready = mock.AsyncMock()
        service._ensure_runtime_ui_ready = mock.AsyncMock(
            side_effect=lambda _batch, _account, _device, runtime, **_kwargs: runtime
        )
        service._prepare_proxy_and_location = mock.AsyncMock(return_value={"ip": "49.73.78.131"})
        service._persist_proxy_observation = mock.AsyncMock()
        service._mark_account_cancelled = mock.AsyncMock()
        service._clear_device_task_status = mock.AsyncMock(return_value=True)
        service._is_cancel_requested = mock.Mock(return_value=False)
        service._release_proxy_ip = mock.Mock()
        service._release_restore_slot = mock.Mock()

        async def fake_run_nurture(
            _runtime,
            *,
            options,
            stop_requested=None,
            return_cancelled_result=False,
        ):
            self.assertTrue(return_cancelled_result)
            self.assertIsNotNone(options)
            self.assertIsNotNone(stop_requested)
            return {
                "success": False,
                "cancelled": True,
                "nurture": {
                    "cancelled": True,
                    "comments_sent_count": 0,
                    "search_task_progress": [],
                },
            }

        target = {
            "account_id": 701,
            "account_name": "小红薯69D701B1",
            "device_id": None,
            "slot_index": 3,
            "order_id": 0,
            "restore_required": True,
            "allocated_restore_slot_key": "192.168.2.125:3:xhs-regbackup-slot3",
        }
        config = {
            "search_tasks": [
                {
                    "keyword": "建发檀府",
                    "target_users": ["苏州檀府 | 张海峰"],
                    "note_title_keywords": ["虎丘湿地旁"],
                    "target_note_specs": [{"note_id": "6a2bd7b500000000070246f3"}],
                }
            ],
            "comment_generation_mode": "off",
            "like": True,
            "collect": True,
            "follow_author": False,
            "stop_cloud_after_run": False,
        }

        with (
            mock.patch.object(batch_nurture_service_module, "run_nurture", new=fake_run_nurture),
            mock.patch.object(batch_nurture_service_module, "push_task_progress_update", new=mock.AsyncMock()),
        ):
            await service._execute_single_account("nurture_restored", target, config)

        self.assertEqual(target["device_id"], 403)
        service._mark_account_cancelled.assert_awaited_once_with(
            "nurture_restored",
            target,
            "批次暂停，当前养号已安全停止",
        )
        service._clear_device_task_status.assert_awaited_once_with(
            403,
            batch_id="nurture_restored",
        )

    async def test_restored_account_prepare_failure_cleans_bound_device_marker(self):
        service = BatchNurtureService.__new__(BatchNurtureService)
        service._account_progress_cache = {}
        service._read_account_comments_sent_today = mock.AsyncMock(return_value=0)
        service._update_task_progress = mock.AsyncMock()
        service._append_task_log = mock.AsyncMock()

        async def fail_after_runtime_binding(_batch_id, target, _config):
            target["device_id"] = 403
            raise RuntimeError("restore proxy unavailable")

        service._prepare_restored_account_runtime = mock.AsyncMock(side_effect=fail_after_runtime_binding)
        service._clear_device_task_status = mock.AsyncMock(return_value=True)
        service._is_cancel_requested = mock.Mock(return_value=False)
        service._release_proxy_ip = mock.Mock()
        service._release_restore_slot = mock.Mock()

        target = {
            "account_id": 646,
            "account_name": "小蔡",
            "device_id": None,
            "restore_required": True,
        }
        config = {
            "search_tasks": [{"keyword": "建发檀府"}],
            "comment_generation_mode": "off",
            "stop_cloud_after_run": False,
        }

        with mock.patch.object(
            batch_nurture_service_module,
            "push_task_progress_update",
            new=mock.AsyncMock(),
        ):
            await service._execute_single_account("nurture_prepare_failed", target, config)

        service._clear_device_task_status.assert_awaited_once_with(
            403,
            batch_id="nurture_prepare_failed",
        )


if __name__ == "__main__":
    unittest.main()
