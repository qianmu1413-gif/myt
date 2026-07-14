import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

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

from app.services.batch_register_service import BatchRegisterService  # noqa: E402
import app.services.batch_register_service as batch_register_service_module  # noqa: E402
from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.services.batch_publish_service import BatchPublishService  # noqa: E402
from app.services.content_ai_service import ContentAIService  # noqa: E402
import app.services.batch_publish_service as batch_publish_service_module  # noqa: E402
from app.api.v1.account_ops import AccountOpsNurtureDefaults, AccountOpsPublishDefaults, AccountOpsPublishBatchRequest  # noqa: E402
import app.api.v1.account_ops as account_ops_module  # noqa: E402
from app.api.v1.batch import BatchPublishPlan, BatchRegisterRequest  # noqa: E402
from app.api.v1.nurturing import NurtureBatchRequest  # noqa: E402
from app.services.cache_service import cache_service  # noqa: E402
import app.api.v1.batch as batch_api_module  # noqa: E402
from app.services.canghaiip_api import CanghaiAuthConfig, CanghaiIPClient  # noqa: E402
from app.services.fivesim_api import FiveSimClient  # noqa: E402
from app.services.xhs_message_center import XHSMessageCenterService  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_nickname_generator import XHSNicknameGenerator  # noqa: E402
from app.services.xhs_profile_history import XHSProfileHistory  # noqa: E402
import app.services.xhs_profile_history as xhs_profile_history_module  # noqa: E402
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard  # noqa: E402
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402
from app.services.xhs_publish_defaults import DEFAULT_PUBLISH_ALBUM_NAME, DEFAULT_PUBLISH_REMOTE_ALBUM_DIR  # noqa: E402
from app.services.xhs_readonly_scan import XHSReadonlyScanService  # noqa: E402
from app.services.sms_provider import FiveSimAdapter, GrizzlySMSAdapter, build_xhs_purchase_kwargs, get_default_sms_catalog, normalize_xhs_sms_country  # noqa: E402
import app.services.moyunteng_endpoint_resolver as endpoint_resolver_module  # noqa: E402
import app.services.batch_nurture_service as batch_nurture_service_module  # noqa: E402
import app.services.xhs_registration_pipeline as xhs_registration_pipeline_module  # noqa: E402
import app.services.xhs_registration_runner as xhs_registration_runner_module  # noqa: E402
import app.services.xhs_nurture_runner as xhs_nurture_runner_module  # noqa: E402
import xhs_captcha_ai_service as captcha_ai_service_module  # noqa: E402
import xhs_captcha_jshook as captcha_jshook_module  # noqa: E402
import requests  # noqa: E402
import xiaohongshu_register_optimized as xhs_register_module  # noqa: E402
import xhs_nurture_flow as post_register_nurture_module  # noqa: E402
import xhs_nurture_scheduler as batch_nurture_cli_module  # noqa: E402
from xhs_batch_scheduler import SlotBinding, XHSBatchScheduler, now_ts  # noqa: E402
from xiaohongshu_interact_note import (  # noqa: E402
    InteractionFlowConfig,
    SearchResultCard,
    XiaohongshuInteractionFlow,
    _build_card_signature,
    _collect_note_cards,
    _collect_target_hint_cards,
    _detect_detail_content_type,
    _ensure_search_results_note_tab_ready,
    _ensure_note_action_active,
    _is_search_results_page,
    _is_note_detail_context,
    _match_target_note_title,
    _match_target_user,
    _match_target_note_spec,
    _open_specific_search_result_card,
    _normalize_identity_text,
    _switch_to_note_tab,
)


class BatchRegisterOptimizationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = BatchRegisterService(db=None)

    async def test_sync_registered_device_name_preserves_fixed_backup_slot_display_name(self):
        update_calls = []

        class FakeSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        async def fake_update_device(db, device_id, payload):
            update_calls.append((device_id, payload))

        result = {
            "registration": {"xhs_user_id": "26469113770"},
            "device": {
                "device_name": "xhs-regbackup-slot1",
                "cloud": {"name": "xhs-regbackup-slot1"},
            },
        }

        with mock.patch.object(batch_register_service_module, "AsyncSessionLocal", return_value=FakeSession()), \
             mock.patch.object(batch_register_service_module.DeviceManager, "update_device", new=fake_update_device):
            device_name = await self.service._sync_registered_device_name(
                122,
                result=result,
                fallback_name="26469113770",
            )

        self.assertEqual(device_name, "xhs-regbackup-slot1")
        self.assertEqual(update_calls, [(122, {"device_name": "xhs-regbackup-slot1"})])

    async def test_sync_registered_device_name_keeps_account_name_for_non_fixed_cloud(self):
        update_calls = []

        class FakeSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        async def fake_update_device(db, device_id, payload):
            update_calls.append((device_id, payload))

        result = {
            "registration": {"xhs_user_id": "27765484108"},
            "device": {
                "device_name": "27715038211",
                "cloud": {"name": "27715038211"},
            },
        }

        with mock.patch.object(batch_register_service_module, "AsyncSessionLocal", return_value=FakeSession()), \
             mock.patch.object(batch_register_service_module.DeviceManager, "update_device", new=fake_update_device):
            device_name = await self.service._sync_registered_device_name(
                15,
                result=result,
                fallback_name="27715038211",
            )

        self.assertEqual(device_name, "27765484108")
        self.assertEqual(update_calls, [(15, {"device_name": "27765484108"})])

    @staticmethod
    def _nickname_bucket_for_test(item: str) -> str:
        if XHSNicknameGenerator.is_platform_default_nickname(item):
            return "default_number"
        if item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CN_POOL:
            return "random_cn"
        if item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_NUMERIC_POOL:
            return "random_numeric"
        if item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_LATIN_POOL or item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CASE_POOL:
            return "random_latin"
        if re.fullmatch(r"[A-Za-z]{1,12}\d{1,4}", item):
            latin = re.sub(r"\d+$", "", item)
            if latin in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_DIGIT_BASE_POOL:
                return "random_latin_digit"
        if re.search(r"[A-Za-z]", item) and re.search(r"\d", item):
            return "latin_digit"
        if re.search(r"[A-Za-z]", item) and re.search(r"[\u4e00-\u9fff]", item):
            return "mixed_latin_cn"
        if re.search(r"[A-Za-z]", item):
            return "latin_plain"
        if re.search(r"\d", item):
            return "cn_digit"
        if item in XHSNicknameGenerator.XHS_PLATFORM_ASYMMETRIC_POOL:
            return "asymmetric"
        if item in XHSNicknameGenerator.XHS_PLATFORM_PHRASE_POOL or item in XHSNicknameGenerator.XHS_PLATFORM_ROUGH_POOL:
            return "casual_phrase"
        if item.startswith("小") and len(item) == 2:
            return "xiao_surname"
        if item.startswith("阿") and len(item) == 2:
            return "a_prefix"
        if re.fullmatch(r"[\u4e00-\u9fff]{2}", item) and item[0] == item[1]:
            return "doubled"
        if re.fullmatch(r"[\u4e00-\u9fff]{2,4}", item) and item[:1] in XHSNicknameGenerator.XHS_PLATFORM_SURNAME_POOL:
            return "full_cn_name"
        if re.fullmatch(r"[\u4e00-\u9fff]{2,4}", item):
            return "plain_cn"
        return "other"

    def test_batch_register_request_defaults_to_grizzly_netherlands(self):
        request = BatchRegisterRequest()
        self.assertEqual(request.sms_platform, "grizzly_sms")
        self.assertEqual(request.sms_country, "netherlands")
        self.assertEqual(request.captcha_solver, "jshook")
        self.assertTrue(request.captcha_ai_prefer)

    def test_register_request_sms_defaults_come_from_standard_config(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / "xhs_register_backup_standard.json"
            config_path.write_text(
                json.dumps(
                    {
                        "pipeline": {
                            "sms_provider": "grizzly_sms",
                            "sms_country": "netherlands",
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with mock.patch.object(batch_api_module, "REGISTER_STANDARD_CONFIG_FILE", config_path):
                resolved = batch_api_module._resolve_register_request_sms(BatchRegisterRequest())

        self.assertEqual(resolved["sms_provider"], "grizzly_sms")
        self.assertEqual(resolved["sms_country"], "netherlands")

    def test_register_request_sms_keeps_backend_selected_country(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / "xhs_register_backup_standard.json"
            config_path.write_text(
                json.dumps(
                    {
                        "pipeline": {
                            "sms_provider": "grizzly_sms",
                            "sms_country": "portugal",
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with mock.patch.object(batch_api_module, "REGISTER_STANDARD_CONFIG_FILE", config_path):
                resolved = batch_api_module._resolve_register_request_sms(
                    BatchRegisterRequest(sms_country="australia")
                )

        self.assertEqual(resolved["sms_provider"], "grizzly_sms")
        self.assertEqual(resolved["sms_country"], "australia")

    def test_website_register_defaults_wait_for_post_login_account_collect(self):
        config = {}

        batch_api_module._apply_website_backup_register_defaults(config)

        self.assertGreaterEqual(config["profile_collect_attempts"], 6)
        self.assertGreaterEqual(config["profile_collect_retry_delay_seconds"], 10)
        self.assertGreaterEqual(config["post_login_profile_collect_attempts"], 6)
        self.assertGreaterEqual(config["post_login_profile_collect_retry_delay_seconds"], 10)

    def test_post_login_account_collect_failure_does_not_reregister(self):
        classification = self.service._classify_failure(
            error="account_not_collected_after_login",
            stage="completed",
        )

        self.assertEqual(classification["category"], "post_login_account_collect")
        self.assertFalse(classification["retryable"])
        self.assertFalse(classification["reset_app"])
        self.assertFalse(classification["restart_cloud"])

    def test_birthday_gate_failure_retries_with_environment_recovery(self):
        classification = self.service._classify_failure(
            error="sms_code_received_but_login_not_confirmed:生日补充页处理失败",
            stage="log",
        )

        self.assertEqual(classification["category"], "environment")
        self.assertTrue(classification["retryable"])
        self.assertTrue(classification["reset_app"])
        self.assertTrue(classification["restart_cloud"])

    def test_send_code_still_login_page_retries_without_cloud_restart(self):
        classification = self.service._classify_failure(
            error="device_risk_send_code_failed:still_login_page",
            stage="log",
        )

        self.assertEqual(classification["category"], "send_code_blocked")
        self.assertTrue(classification["retryable"])
        self.assertFalse(classification["reset_app"])
        self.assertFalse(classification["restart_cloud"])

    def test_grizzly_sms_country_defaults_to_netherlands(self):
        with mock.patch.dict(os.environ, {"GRIZZLYSMS_COUNTRY": ""}, clear=False):
            self.assertEqual(normalize_xhs_sms_country(None, "grizzly_sms"), "netherlands")

    def test_grizzly_default_catalog_includes_standard_netherlands(self):
        catalog = get_default_sms_catalog("grizzly_sms")
        self.assertIn("netherlands", [item["country"] for item in catalog["items"]])

    def test_registration_pipeline_prefers_resolved_host_api_endpoint(self):
        fake_endpoint = SimpleNamespace(base_url="http://192.168.2.125:8000", timeout=45)
        fake_host_api = mock.MagicMock()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "resolve_host_api_config",
            return_value=fake_endpoint,
        ) as resolve_config, mock.patch.object(
            xhs_registration_pipeline_module,
            "MoyuntengHostAPI",
            return_value=fake_host_api,
        ) as host_api_cls:
            pipeline = XHSRegistrationPipeline(db=None)
        resolve_config.assert_called_once()
        host_api_cls.assert_called_once_with("http://192.168.2.125:8000", timeout=45)
        self.assertIs(pipeline.host_api, fake_host_api)

    def test_batch_nurture_service_prefers_resolved_host_api_endpoint(self):
        fake_endpoint = SimpleNamespace(base_url="http://192.168.2.125:8000", timeout=20)
        fake_host_api = mock.MagicMock()
        with mock.patch.object(
            batch_nurture_service_module,
            "resolve_host_api_config",
            return_value=fake_endpoint,
        ) as resolve_config, mock.patch.object(
            batch_nurture_service_module,
            "MoyuntengHostAPI",
            return_value=fake_host_api,
        ) as host_api_cls:
            service = BatchNurtureService(db=None)
        resolve_config.assert_called_once()
        host_api_cls.assert_called_once_with("http://192.168.2.125:8000", timeout=20)
        self.assertIs(service.host_api, fake_host_api)

    def test_watchdog_heartbeat_filter(self):
        self.assertTrue(self.service._should_refresh_watchdog_from_event({"type": "stage", "message": "开始注册"}))
        self.assertTrue(self.service._should_refresh_watchdog_from_event({"type": "log", "message": "等待验证码"}))
        self.assertTrue(self.service._should_refresh_watchdog_from_event({"type": "log", "message": "生成人设资料: gender=female"}))
        self.assertTrue(self.service._should_refresh_watchdog_from_event({"type": "log", "message": "资料阶段跳过预检，直接执行资料更新脚本"}))
        self.assertFalse(self.service._should_refresh_watchdog_from_event({"type": "log", "message": "普通调试输出"}))

    def test_same_local_slot_on_different_hosts_gets_distinct_worker_locks(self):
        first = {
            "id": 1,
            "host_ip": "192.168.2.125",
            "ip_address": "192.168.2.125",
            "local_target_index": 1,
            "target_index": 1,
        }
        second = {
            "id": 2,
            "host_ip": "192.168.2.106",
            "ip_address": "192.168.2.106",
            "local_target_index": 1,
            "target_index": 11,
        }
        self.assertNotEqual(
            self.service._device_slot_group_key(first),
            self.service._device_slot_group_key(second),
        )

    async def test_task_progress_can_decrease_during_recovery_resume(self):
        progress_updates = []
        batch_progress_updates = []

        async def fake_execute(statement, params=None):
            sql = str(statement)
            if "SELECT status, progress" in sql:
                return SimpleNamespace(fetchone=lambda: ("running", 100))
            if "COUNT(*) AS total_count" in sql:
                return SimpleNamespace(fetchone=lambda: (1, 0, 0, 1, 15))
            if "SELECT progress_percentage" in sql:
                return SimpleNamespace(fetchone=lambda: (100,))
            if "UPDATE batch_tasks" in sql and params and "progress_percentage" in params:
                batch_progress_updates.append(params["progress_percentage"])
            if "UPDATE task_progress" in sql and params and "progress" in params:
                progress_updates.append(params["progress"])
            return SimpleNamespace(fetchone=lambda: None)

        fake_db = mock.AsyncMock()
        fake_db.execute.side_effect = fake_execute
        fake_db.commit = mock.AsyncMock()
        with mock.patch.object(batch_register_service_module, "AsyncSessionLocal") as session_factory, mock.patch.object(
            cache_service,
            "delete",
            new=mock.AsyncMock(),
        ):
            session_factory.return_value.__aenter__.return_value = fake_db
            await self.service._update_task_progress(
                "batch",
                1,
                "running",
                15,
                "等待设备 ready",
                allow_progress_decrease=True,
            )

        self.assertEqual(progress_updates[-1], 15)
        self.assertEqual(batch_progress_updates[-1], 15)

    def test_validate_batch_preflight_fills_default_jshook(self):
        config = {"workflow_mode": "existing_devices"}
        self.service._validate_batch_preflight_config(config)
        self.assertTrue(str(config.get("jshook_command") or "").strip())

    def test_post_register_backup_defaults_to_dedicated_archive_and_required(self):
        payload = XHSRegistrationPipeline._resolve_post_register_backup_payload({})
        self.assertTrue(payload.get("enabled"))
        self.assertTrue(payload.get("fail_pipeline_on_error"))
        self.assertEqual(
            payload.get("output_dir"),
            str(xhs_registration_pipeline_module.REGISTER_BACKUP_ARCHIVE_DIR),
        )
        forced_payload = XHSRegistrationPipeline._resolve_post_register_backup_payload(
            {"post_register_backup": {"enabled": False, "fail_pipeline_on_error": False}}
        )
        self.assertTrue(forced_payload.get("enabled"))
        self.assertTrue(forced_payload.get("fail_pipeline_on_error"))

    def test_post_register_backup_checkpoint_requires_existing_artifacts_in_expected_dir(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "backup-out"
            output_dir.mkdir(parents=True, exist_ok=True)
            archive_path = output_dir / "demo.tar.gz"
            manifest_path = output_dir / "demo.manifest.json"
            archive_path.write_bytes(b"demo")
            manifest_path.write_text("{}", encoding="utf-8")

            payload = {"output_dir": str(output_dir)}
            stage_data = {
                "success": True,
                "archive_local_path": str(archive_path),
                "manifest_local_path": str(manifest_path),
            }
            self.assertTrue(
                XHSRegistrationPipeline._post_register_backup_checkpoint_matches(stage_data, payload)
            )

            self.assertFalse(
                XHSRegistrationPipeline._post_register_backup_checkpoint_matches(
                    stage_data,
                    {"output_dir": str(Path(temp_dir) / "other-dir")},
                )
            )

            archive_path.unlink()
            self.assertFalse(
                XHSRegistrationPipeline._post_register_backup_checkpoint_matches(stage_data, payload)
            )

    def test_validate_batch_preflight_rejects_missing_template(self):
        config = {
            "workflow_mode": "fresh_cloud",
            "jshook_command": f"python3 {PROJECT_ROOT / 'jshook.py'}",
            "template_backup_file": str(PROJECT_ROOT / "tmp-backups" / "missing-template.tar.gz"),
        }
        with self.assertRaisesRegex(ValueError, "导入备份文件不存在"):
            self.service._validate_batch_preflight_config(config)

    def test_validate_batch_preflight_accepts_benfuip_env_credentials(self):
        config = {
            "workflow_mode": "existing_devices",
            "jshook_command": str((PROJECT_ROOT / "jshook").resolve()),
            "assign_proxy_before_register": True,
            "proxy_provider": "benfuip",
        }
        with mock.patch(
            "app.services.batch_register_service.get_settings",
            return_value=SimpleNamespace(BENFUIP_USERID="suitian", BENFUIP_API_KEY="secret-key"),
        ):
            self.service._validate_batch_preflight_config(config)

    def test_validate_batch_preflight_accepts_multiple_benfuip_live_exchange_ipids(self):
        config = {
            "workflow_mode": "existing_devices",
            "jshook_command": str((PROJECT_ROOT / "jshook").resolve()),
            "assign_proxy_before_register": True,
            "proxy_provider": "benfuip",
            "benfuip_live_exchange": True,
            "benfuip_ipids": ["3174298", "3174299"],
        }
        with mock.patch(
            "app.services.batch_register_service.get_settings",
            return_value=SimpleNamespace(BENFUIP_USERID="suitian", BENFUIP_API_KEY="secret-key"),
        ):
            self.service._validate_batch_preflight_config(config)

    async def test_assign_proxy_if_needed_supports_benfuip(self):
        pipeline = XHSRegistrationPipeline(db=None)
        candidate = {
            "ip": "114.216.204.75",
            "endpoint_host": "s55217.ips5.vip",
            "port": 9125,
            "username": "3172200",
            "password": "adfc265ba",
            "protocol": "socks5",
            "source": "benfuip_list",
        }
        with mock.patch.object(
            pipeline,
            "_collect_benfuip_proxy_candidates",
            new=mock.AsyncMock(return_value=[candidate]),
        ) as collect_mock, mock.patch.object(
            pipeline,
            "_select_best_proxy_candidate",
            new=mock.AsyncMock(return_value=candidate),
        ) as select_mock, mock.patch.object(
            pipeline,
            "_apply_proxy_to_device",
            new=mock.AsyncMock(),
        ) as apply_mock:
            selected = await pipeline._assign_proxy_if_needed(
                {"api_port": 30100},
                {"assign_proxy_before_register": True, "proxy_provider": "benfuip"},
            )
        collect_mock.assert_awaited_once()
        select_mock.assert_awaited_once()
        apply_mock.assert_awaited_once()
        self.assertEqual(selected["ip"], "114.216.204.75")

    async def test_assign_proxy_overrides_benfu_ipids_with_current_slot_order(self):
        pipeline = XHSRegistrationPipeline(db=None)
        candidate = {
            "ip": "222.93.163.123",
            "endpoint_host": "s127255.ips5.vip",
            "port": 9125,
            "username": "3789503",
            "password": "demo",
            "protocol": "socks5",
            "source": "benfuip_list",
        }
        seen_config = {}

        async def fake_collect(config):
            seen_config.update(config)
            return [candidate]

        with mock.patch.object(
            pipeline,
            "_collect_benfuip_proxy_candidates",
            new=mock.AsyncMock(side_effect=fake_collect),
        ), mock.patch.object(
            pipeline,
            "_select_best_proxy_candidate",
            new=mock.AsyncMock(return_value=candidate),
        ), mock.patch.object(
            pipeline,
            "_apply_proxy_to_device",
            new=mock.AsyncMock(),
        ), mock.patch.object(
            pipeline,
            "_log",
            new=mock.AsyncMock(),
        ):
            await pipeline._assign_proxy_if_needed(
                {"slot": 2, "api_port": 30101},
                {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "benfuip",
                    "benfuip_ipids": ["3174302"],
                },
            )

        self.assertEqual(seen_config["benfuip_ipids"], ["3789503"])

    def test_build_xhs_purchase_kwargs_prefers_best_fivesim_operator(self):
        with mock.patch(
            "app.services.sms_provider.get_xhs_sms_catalog",
            return_value={
                "items": [
                    {
                        "country": "unitedstates",
                        "best_operator": "virtual51",
                    }
                ]
            },
        ):
            kwargs = build_xhs_purchase_kwargs("fivesim", "unitedstates", operator="any")
        self.assertEqual(kwargs["operator"], "virtual51")
        self.assertEqual(kwargs["product"], "redbook")

    def test_build_registration_command_injects_grizzly_fallback_for_fivesim(self):
        device = {"ip_address": "192.168.2.125", "adb_port": 30400}
        config = {"sms_provider": "fivesim", "sms_country": "unitedstates"}

        def fake_resolve_sms_api_key(provider, explicit_key=None):
            if explicit_key:
                return explicit_key
            if provider == "fivesim":
                return "fivesim-key"
            if provider == "grizzly_sms":
                return "grizzly-key"
            return ""

        with mock.patch.object(
            xhs_registration_runner_module,
            "resolve_sms_api_key",
            side_effect=fake_resolve_sms_api_key,
        ):
            _, env, _ = xhs_registration_runner_module.build_registration_command(device, config)

        self.assertEqual(env.get("SMS_PROVIDER"), "fivesim")
        self.assertIn("grizzly_sms", env.get("XHS_SMS_PROVIDER_FALLBACKS", ""))

    def test_is_sms_balance_error_detects_not_enough_balance(self):
        self.assertTrue(
            xhs_register_module.is_sms_balance_error(
                {"error": "400 Client Error: Bad Request: not enough user balance"}
            )
        )
        self.assertFalse(xhs_register_module.is_sms_balance_error({"error": "no_numbers_exhausted"}))

    def test_resolve_provider_sequence_uses_requested_country_for_fallback_provider(self):
        with mock.patch.dict(os.environ, {"XHS_SMS_PROVIDER_FALLBACKS": "grizzly_sms"}, clear=False):
            sequence = xhs_register_module.resolve_provider_sequence("fivesim", "unitedstates")
        self.assertEqual(sequence[0], ("fivesim", "unitedstates"))
        self.assertIn(("grizzly_sms", "unitedstates"), sequence)

    def test_resolve_provider_sequence_grizzly_defaults_to_requested_country_only(self):
        with mock.patch.dict(
            os.environ,
            {"GRIZZLYSMS_COUNTRY_CANDIDATES": "", "XHS_SMS_PROVIDER_FALLBACKS": ""},
            clear=False,
        ):
            sequence = xhs_register_module.resolve_provider_sequence("grizzly_sms", "netherlands")

        self.assertEqual(sequence, [("grizzly_sms", "netherlands")])

    def test_resolve_provider_sequence_tries_grizzly_country_candidates_after_explicit_country(self):
        with mock.patch.dict(
            os.environ,
            {"GRIZZLYSMS_COUNTRY_CANDIDATES": "portugal,australia,netherlands", "XHS_SMS_PROVIDER_FALLBACKS": "fivesim"},
            clear=False,
        ):
            sequence = xhs_register_module.resolve_provider_sequence("grizzly_sms", "portugal")
        self.assertEqual(sequence[0], ("grizzly_sms", "portugal"))
        self.assertIn(("grizzly_sms", "australia"), sequence)
        self.assertIn(("grizzly_sms", "netherlands"), sequence)
        self.assertIn(("fivesim", "portugal"), sequence)

    def test_grizzly_adapter_does_not_add_implicit_country_candidates(self):
        adapter = GrizzlySMSAdapter("key")
        with mock.patch.object(adapter.client, "buy_number", return_value={"success": False, "error": "NO_NUMBERS"}) as buy:
            result = adapter.buy_best_number(preferred_country="netherlands")

        self.assertEqual(result.get("checked_countries"), ["netherlands"])
        buy.assert_called_once()

    def test_nickname_generator_respects_excluded_nicknames(self):
        candidates = iter(["阿宁", "小乔", "小乔", "momo"])

        with mock.patch.object(
            XHSNicknameGenerator,
            "_build_fragmented_candidate",
            side_effect=lambda *args, **kwargs: next(candidates, "晚晚"),
        ), mock.patch.object(
            XHSProfileHistory,
            "nickname_seen",
            return_value=False,
        ):
            nicknames = XHSNicknameGenerator.generate_batch(
                count=2,
                mode="fragmented",
                gender="female",
                age_range="25-28",
                keyword_text="",
                exclude_nicknames=["阿宁"],
                remember_history=False,
            )

        self.assertEqual(len(nicknames), 2)
        self.assertEqual(len(set(nicknames)), 2)
        self.assertNotIn("阿宁", nicknames)

    def test_nickname_generator_outputs_plain_xhs_user_handles(self):
        nicknames = XHSNicknameGenerator.generate_batch(
            count=30,
            mode="fragmented",
            gender="female",
            age_range="25-28",
            keyword_text="家居,园林,苏州,豪宅",
            remember_history=False,
        )
        self.assertEqual(len(nicknames), 30)
        self.assertEqual(len(set(nicknames)), 30)
        disallowed = [
            "先这样吧",
            "还没睡",
            "不想开会",
            "碎碎念",
            "漫记",
            "周记",
            "观察",
            "生活录",
            "普通网友",
            "小透明",
            "没想好名字",
            "不知道叫啥",
            "不会起名",
            "暂时用用",
            "早睡失败",
            "小饼干",
            "快乐",
            "存档",
            "第一名",
            "星野",
            "晚舟",
            "晴川",
            "北岛",
            "青栀",
            "半夏",
            "糯米",
        ]
        for item in nicknames:
            self.assertRegex(item, r"^[A-Za-z0-9\u4e00-\u9fff]{2,18}$")
            self.assertFalse(any(flag in item for flag in disallowed), item)
            self.assertNotRegex(item, r"[_/\\·\-\s]", item)

    def test_nickname_generator_random_low_effort_pools_are_valid(self):
        pools = [
            XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CN_POOL,
            XHSNicknameGenerator.XHS_PLATFORM_RANDOM_LATIN_POOL,
            XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CASE_POOL,
            XHSNicknameGenerator.XHS_PLATFORM_RANDOM_NUMERIC_POOL,
        ]
        for pool in pools:
            for item in pool:
                self.assertTrue(XHSNicknameGenerator._looks_like_real_person_name(item), item)
                self.assertFalse(any(city in item for city in XHSNicknameGenerator.REGION_NAME_BLOCKLIST), item)
                self.assertFalse(any(fragment in item for fragment in XHSNicknameGenerator.DISALLOWED_NAME_FRAGMENTS), item)

        digit_samples = [
            f"{base}{suffix}"
            for base in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_DIGIT_BASE_POOL
            for suffix in ("7", "88", "123")
        ]
        for item in digit_samples:
            self.assertTrue(XHSNicknameGenerator._looks_like_real_person_name(item), item)

        self.assertTrue(any(re.fullmatch(r"[A-Za-z]{3,6}", item) for item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_LATIN_POOL))
        self.assertTrue(any(re.search(r"[A-Z]", item[1:]) for item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CASE_POOL))
        self.assertTrue(any(re.fullmatch(r"[\u4e00-\u9fff]{2,3}", item) for item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CN_POOL))
        self.assertTrue(any(re.fullmatch(r"\d{2,4}", item) for item in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_NUMERIC_POOL))

    def test_nickname_generator_limits_batch_relationship_patterns(self):
        nicknames = XHSNicknameGenerator.generate_batch(
            count=240,
            mode="fragmented",
            gender="female",
            age_range="25-28",
            keyword_text="生活日常,家居,苏州,美食,通勤,周末",
            remember_history=False,
        )

        self.assertEqual(len(nicknames), 240)
        self.assertEqual(len(set(nicknames)), 240)

        relation_counts = {}
        suspicious_terms = (
            "今日份", "周五", "周三", "南方", "北方", "楼下", "江边", "海边",
            "周末里", "通勤路上", "咖啡时间", "的日常", "的生活", "的记录",
            "日常里", "生活里", "记录中", "普通网友", "小透明", "早睡失败",
            "不知道叫啥", "不会起名", "暂时用用", "先不改了",
            "快乐", "存档", "第一名", "星野", "晚舟", "晴川", "北岛", "青栀",
            "半夏", "糯米", "咖啡", "美式", "拿铁",
        )
        city_terms = XHSNicknameGenerator.REGION_NAME_BLOCKLIST
        latin_or_numeric = [item for item in nicknames if re.search(r"[A-Za-z0-9]", item)]
        bucket_counts = Counter(self._nickname_bucket_for_test(item) for item in nicknames)
        mixed_latin_cn = [
            item for item in nicknames
            if re.search(r"[A-Za-z]", item) and re.search(r"[\u4e00-\u9fff]", item)
        ]
        digit_suffix = [item for item in nicknames if re.search(r"\d", item)]
        default_like = [
            item for item in nicknames
            if re.fullmatch(r"(小红薯|红薯|用户|新用户)\d{1,5}", item)
        ]
        asymmetric = [
            item for item in nicknames
            if item in XHSNicknameGenerator.XHS_PLATFORM_ASYMMETRIC_POOL
        ]
        casual_phrases = [
            item for item in nicknames
            if item in XHSNicknameGenerator.XHS_PLATFORM_PHRASE_POOL
            or item in XHSNicknameGenerator.XHS_PLATFORM_ROUGH_POOL
        ]
        low_effort_random = sum(
            bucket_counts[key]
            for key in (
                "random_cn",
                "random_numeric",
                "random_latin",
                "random_latin_digit",
                "default_number",
            )
        )
        rule_like_cn = bucket_counts["xiao_surname"] + bucket_counts["a_prefix"] + bucket_counts["doubled"]
        for nickname in nicknames:
            self.assertFalse(any(term in nickname for term in suspicious_terms), nickname)
            self.assertFalse(any(city in nickname for city in city_terms), nickname)
            if nickname not in XHSNicknameGenerator.XHS_PLATFORM_RANDOM_CASE_POOL:
                self.assertNotRegex(nickname, r"^[A-Za-z]{2,12}[A-Z]$")
            for key in XHSNicknameGenerator._nickname_relation_keys(nickname):
                relation_counts[key] = relation_counts.get(key, 0) + 1

        for key, value in relation_counts.items():
            self.assertFalse(key.startswith("city:"), key)
            self.assertFalse(key.startswith("scene:"), key)
            self.assertFalse(key.startswith("descriptor:"), key)
            self.assertFalse(key.startswith("suffix:"), key)
            if key.startswith(("root:", "latin:")):
                self.assertLessEqual(value, XHSNicknameGenerator._relation_cap(key, len(nicknames)), key)

        self.assertGreaterEqual(sum(1 for value in bucket_counts.values() if value), 10)
        self.assertLessEqual(max(bucket_counts.values()), 70)
        self.assertGreaterEqual(low_effort_random, 20)
        self.assertLessEqual(low_effort_random, 80)
        self.assertGreaterEqual(len(latin_or_numeric), 55)
        self.assertLessEqual(len(latin_or_numeric), 120)
        self.assertLessEqual(bucket_counts["plain_cn"], 70)
        self.assertLessEqual(rule_like_cn, 55)
        self.assertGreaterEqual(len(mixed_latin_cn), 1)
        self.assertLessEqual(len(mixed_latin_cn), 18)
        self.assertGreaterEqual(len(digit_suffix), 35)
        self.assertLessEqual(len(digit_suffix), 95)
        self.assertEqual(len(default_like), 0)
        self.assertLessEqual(len(asymmetric), 12)
        self.assertLessEqual(len(casual_phrases), 30)

    def test_nickname_generator_prefers_plain_low_effort_user_mix(self):
        batches = [
            XHSNicknameGenerator.generate_batch(
                count=40,
                mode="fragmented",
                gender="female",
                age_range="25-28",
                keyword_text="家居,园林,苏州,豪宅",
                remember_history=False,
            )
            for _ in range(3)
        ]
        nicknames = batches[0]

        self.assertEqual(len(nicknames), 40)
        self.assertEqual(len(set(nicknames)), 40)
        bucket_counts = Counter(self._nickname_bucket_for_test(item) for item in nicknames)
        all_bucket_counts = Counter(
            self._nickname_bucket_for_test(item)
            for batch in batches
            for item in batch
        )
        latin_or_numeric = [item for item in nicknames if re.search(r"[A-Za-z0-9]", item)]
        likely_full_names = [
            item for item in nicknames
            if re.fullmatch(r"[\u4e00-\u9fff]{2,4}", item)
            and item[:1] in XHSNicknameGenerator.EXTRA_SURNAME_POOL
            and not item.startswith(("小", "阿"))
        ]
        designed_count = sum(
            1
            for item in nicknames
            if re.search(r"(快乐|存档|第一名|星野|晚舟|晴川|北岛|青栀|半夏|糯米|咖啡|美式|拿铁)", item)
        )

        digit_suffix = [item for item in nicknames if re.search(r"\d", item)]
        low_effort_random = sum(
            bucket_counts[key]
            for key in (
                "random_cn",
                "random_numeric",
                "random_latin",
                "random_latin_digit",
                "default_number",
            )
        )
        all_low_effort_random = sum(
            all_bucket_counts[key]
            for key in (
                "random_cn",
                "random_numeric",
                "random_latin",
                "random_latin_digit",
                "default_number",
            )
        )
        rule_like_cn = bucket_counts["xiao_surname"] + bucket_counts["a_prefix"] + bucket_counts["doubled"]
        default_like = [item for item in nicknames if XHSNicknameGenerator.is_platform_default_nickname(item)]
        mixed_latin_cn = [
            item for item in nicknames
            if re.search(r"[A-Za-z]", item) and re.search(r"[\u4e00-\u9fff]", item)
        ]

        for batch in batches:
            self.assertEqual(len(batch), 40)
            self.assertEqual(len(set(batch)), 40)
            self.assertGreaterEqual(
                sum(1 for value in Counter(self._nickname_bucket_for_test(item) for item in batch).values() if value),
                7,
            )

        self.assertGreaterEqual(len(latin_or_numeric), 10)
        self.assertLessEqual(len(latin_or_numeric), 28)
        self.assertGreaterEqual(len(digit_suffix), 4)
        self.assertLessEqual(len(digit_suffix), 22)
        self.assertGreaterEqual(low_effort_random, 3)
        self.assertGreaterEqual(all_low_effort_random, 15)
        self.assertLessEqual(max(bucket_counts.values()), 16)
        self.assertLessEqual(len(likely_full_names), 12)
        self.assertLessEqual(bucket_counts["casual_phrase"], 6)
        self.assertLessEqual(rule_like_cn, 10)
        self.assertEqual(default_like, [])
        self.assertLessEqual(len(mixed_latin_cn), 5)
        self.assertEqual(designed_count, 0)

    def test_nickname_generator_rejects_platform_default_names(self):
        self.assertTrue(XHSNicknameGenerator.is_platform_default_nickname("小红薯6A1EFFF1"))
        self.assertTrue(XHSNicknameGenerator.is_platform_default_nickname("用户7635"))
        self.assertFalse(XHSNicknameGenerator._looks_like_real_person_name("小红薯6A1EFFF1"))
        self.assertFalse(XHSNicknameGenerator._looks_like_real_person_name("用户7635"))

        nicknames = XHSNicknameGenerator.generate_batch(
            count=80,
            mode="fragmented",
            gender="female",
            age_range="25-28",
            keyword_text="家居,园林,苏州,豪宅",
            remember_history=False,
        )

        self.assertFalse(any(XHSNicknameGenerator.is_platform_default_nickname(item) for item in nicknames))

    def test_profile_history_merges_database_checkpoint_and_scheduler_nicknames(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            history_root = root / "profile-pools"
            history_root.mkdir(parents=True)
            nickname_path = history_root / "used_nicknames.json"
            avatar_path = history_root / "used_avatars.json"
            nickname_path.write_text(json.dumps(["已记录名"], ensure_ascii=False), encoding="utf-8")

            backup_root = root / "backups"
            backup_root.mkdir()
            (backup_root / "备份昵称-xhs-app-demo.manifest.json").write_text(
                json.dumps({"owner_name": "备份昵称"}, ensure_ascii=False),
                encoding="utf-8",
            )

            account_db = root / "moyunteng.db"
            conn = sqlite3.connect(account_db)
            conn.execute("CREATE TABLE accounts (nickname TEXT, display_name TEXT)")
            conn.execute("CREATE TABLE account_profile_observations (observed_name TEXT, observed_display_name TEXT, observed_nickname TEXT)")
            conn.execute("INSERT INTO accounts VALUES ('数据库昵称', '数据库展示名')")
            conn.execute("INSERT INTO accounts VALUES ('小红薯6A1EFFF1', '用户7635')")
            conn.execute("INSERT INTO account_profile_observations VALUES ('观测名', '观测展示名', '观测昵称')")
            conn.execute("INSERT INTO account_profile_observations VALUES ('小红薯6A1E91EA', '小红薯6A1DF00B', '用户3253')")
            conn.commit()
            conn.close()

            checkpoint_root = root / "checkpoints"
            checkpoint_root.mkdir()
            (checkpoint_root / "demo.json").write_text(
                json.dumps(
                    {
                        "profile": {"nickname": "checkpoint昵称"},
                        "step_results": {"nickname": {"target_value": "目标昵称"}},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            scheduler_root = root / "scheduler"
            run_dir = scheduler_root / "run"
            run_dir.mkdir(parents=True)
            scheduler_db = run_dir / "scheduler_state.db"
            conn = sqlite3.connect(scheduler_db)
            conn.execute("CREATE TABLE jobs (nickname TEXT, result_json TEXT)")
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?)",
                ("调度昵称", json.dumps({"profile": {"nickname": "调度结果名"}}, ensure_ascii=False)),
            )
            conn.commit()
            conn.close()

            with mock.patch.object(xhs_profile_history_module, "HISTORY_ROOT", history_root), mock.patch.object(
                xhs_profile_history_module,
                "NICKNAME_HISTORY_PATH",
                nickname_path,
            ), mock.patch.object(
                xhs_profile_history_module,
                "AVATAR_HISTORY_PATH",
                avatar_path,
            ), mock.patch.object(
                xhs_profile_history_module,
                "BACKUP_NICKNAME_ROOT",
                backup_root,
            ), mock.patch.object(
                xhs_profile_history_module,
                "ACCOUNT_DB_PATH",
                account_db,
            ), mock.patch.object(
                xhs_profile_history_module,
                "CHECKPOINT_ROOT",
                checkpoint_root,
            ), mock.patch.object(
                xhs_profile_history_module,
                "SCHEDULER_ROOT",
                scheduler_root,
            ):
                XHSProfileHistory._BACKUP_NICKNAME_CACHE = None
                XHSProfileHistory._BACKUP_NICKNAME_CACHE_SIGNATURE = None
                XHSProfileHistory._EXTERNAL_NICKNAME_CACHE = None
                XHSProfileHistory._EXTERNAL_NICKNAME_CACHE_SIGNATURE = None

                XHSProfileHistory.remember_nicknames(["小红薯6A1EC419", "手动昵称", "用户7635"])
                names = set(XHSProfileHistory.get_used_nicknames())

            self.assertTrue(
                {
                    "已记录名",
                    "备份昵称",
                    "数据库昵称",
                    "数据库展示名",
                    "观测名",
                    "观测展示名",
                    "观测昵称",
                    "checkpoint昵称",
                    "目标昵称",
                    "调度昵称",
                    "调度结果名",
                    "手动昵称",
                }.issubset(names)
            )
            self.assertFalse(
                {
                    "小红薯6A1EFFF1",
                    "用户7635",
                    "小红薯6A1E91EA",
                    "小红薯6A1DF00B",
                    "用户3253",
                    "小红薯6A1EC419",
                }
                & names
            )

    def test_profile_history_keeps_large_nickname_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            history_root = Path(temp_dir) / "profile-pools"
            nickname_path = history_root / "used_nicknames.json"
            avatar_path = history_root / "used_avatars.json"
            with mock.patch.object(xhs_profile_history_module, "HISTORY_ROOT", history_root), mock.patch.object(
                xhs_profile_history_module,
                "NICKNAME_HISTORY_PATH",
                nickname_path,
            ), mock.patch.object(
                xhs_profile_history_module,
                "AVATAR_HISTORY_PATH",
                avatar_path,
            ), mock.patch.object(
                xhs_profile_history_module,
                "BACKUP_NICKNAME_ROOT",
                Path(temp_dir) / "missing-backups",
            ), mock.patch.object(
                xhs_profile_history_module,
                "ACCOUNT_DB_PATH",
                Path(temp_dir) / "missing.db",
            ), mock.patch.object(
                xhs_profile_history_module,
                "CHECKPOINT_ROOT",
                Path(temp_dir) / "missing-checkpoints",
            ), mock.patch.object(
                xhs_profile_history_module,
                "SCHEDULER_ROOT",
                Path(temp_dir) / "missing-scheduler",
            ):
                XHSProfileHistory._BACKUP_NICKNAME_CACHE = None
                XHSProfileHistory._BACKUP_NICKNAME_CACHE_SIGNATURE = None
                XHSProfileHistory._EXTERNAL_NICKNAME_CACHE = None
                XHSProfileHistory._EXTERNAL_NICKNAME_CACHE_SIGNATURE = None

                XHSProfileHistory.remember_nicknames([f"历史名{index}" for index in range(6000)])
                stored = json.loads(nickname_path.read_text(encoding="utf-8"))

            self.assertEqual(len(stored), 6000)

    def test_set_country_picker_query_prefers_send_keys(self):
        device = mock.MagicMock()
        search_input = mock.MagicMock()
        with mock.patch.object(xhs_register_module, "country_picker_is_open", return_value=True), mock.patch.object(
            xhs_register_module,
            "get_country_picker_search_input",
            return_value=search_input,
        ):
            self.assertTrue(xhs_register_module.set_country_picker_query(device, "351"))
        device.send_keys.assert_called_once_with("351", clear=True)
        search_input.set_text.assert_not_called()

    def test_country_picker_is_not_open_on_login_activity(self):
        device = mock.MagicMock()
        with mock.patch.object(
            xhs_register_module,
            "safe_app_current",
            return_value={"package": "com.xingin.xhs", "activity": "com.xingin.login.activity.LoginActivity"},
        ):
            self.assertFalse(xhs_register_module.country_picker_is_open(device))

    def test_country_picker_content_ready_falls_back_when_hierarchy_times_out(self):
        device = mock.MagicMock()

        class FakeTimeout:
            def __enter__(self):
                raise TimeoutError("dump blocked")

            def __exit__(self, exc_type, exc, tb):
                return False

        with mock.patch.object(xhs_register_module, "country_picker_is_open", return_value=True), \
             mock.patch.object(xhs_register_module, "_time_limit", return_value=FakeTimeout()), \
             mock.patch.object(xhs_register_module, "edit_text_count", return_value=1):
            self.assertTrue(xhs_register_module.country_picker_content_ready(device, {"dial_code": "+31"}))

    def test_safe_app_current_focus_recovery_does_not_press_home(self):
        device = mock.MagicMock()
        device.app_current.side_effect = [RuntimeError("app_current timeout"), {"package": "com.xingin.xhs", "activity": ".LoginActivity"}]
        device_serial = "192.168.2.106:30000"
        device.serial = device_serial

        with mock.patch.object(xhs_register_module, "adb_device_online", return_value=True), \
             mock.patch.object(xhs_register_module, "is_focus_probe_error", return_value=True), \
             mock.patch.object(xhs_register_module.time, "sleep", return_value=None):
            current = xhs_register_module.safe_app_current(device)

        self.assertEqual(current["package"], "com.xingin.xhs")
        device.press.assert_not_called()
        device.shell.assert_called_with(f"am start -n {xhs_register_module.XHS_MAIN_ACTIVITY}")

    def test_prepare_phone_login_page_retries_country_selection_once(self):
        device = mock.MagicMock()
        country_meta = {"search_text": "葡萄牙", "dial_code": "+351"}

        with mock.patch.object(xhs_register_module, "ensure_device_awake_unlocked"), \
             mock.patch.object(xhs_register_module, "return_to_phone_input_page", return_value=False) as return_to_page, \
             mock.patch.object(xhs_register_module, "navigate_to_phone_login", return_value=(True, "ok")), \
             mock.patch.object(xhs_register_module, "is_sms_code_stage", return_value=False), \
             mock.patch.object(xhs_register_module, "edit_text_count", return_value=1), \
             mock.patch.object(xhs_register_module, "phone_login_has_country", return_value=False), \
             mock.patch.object(xhs_register_module, "select_country", side_effect=[False, True]) as select_country, \
             mock.patch.object(xhs_register_module, "ensure_login_agreement_checked"), \
             mock.patch.object(xhs_register_module.time, "sleep", return_value=None):
            ok, reason = xhs_register_module.prepare_phone_login_page(device, country_meta)

        self.assertTrue(ok)
        self.assertEqual(reason, "ok")
        self.assertEqual(select_country.call_count, 2)
        self.assertGreaterEqual(return_to_page.call_count, 2)

    def test_trigger_send_code_final_probe_keeps_current_phone_on_sms_page(self):
        device = mock.MagicMock()
        send_button = mock.MagicMock()
        send_button.info = {
            "text": "验证并登录",
            "className": "android.widget.Button",
            "enabled": True,
            "clickable": True,
            "bounds": {"left": 240, "top": 900, "right": 840, "bottom": 990},
        }

        def fake_text_selector(*args, **kwargs):
            if kwargs.get("text") == "验证并登录":
                return send_button
            return mock.MagicMock()

        device.side_effect = fake_text_selector

        with mock.patch.object(xhs_register_module, "ensure_sms_login_mode", return_value=True), \
             mock.patch.object(xhs_register_module, "ensure_login_agreement_checked"), \
             mock.patch.object(xhs_register_module, "ui_exists", side_effect=lambda selector, *args, **kwargs: selector is send_button), \
             mock.patch.object(xhs_register_module, "click_selector_center", return_value=True), \
             mock.patch.object(xhs_register_module, "_wait_after_send_click", return_value=(False, "still_login_page")), \
             mock.patch.object(xhs_register_module, "_final_probe_after_send_code", return_value=(True, "sms_page")):
            ok, reason = xhs_register_module.trigger_send_code(device)

        self.assertTrue(ok)
        self.assertEqual(reason, "sms_page")

    def test_captcha_ai_solver_tries_faster_model_before_full_model(self):
        payload = {
            "prompt": "黑白色的动物",
            "contact_sheet_b64": "ZmFrZQ==",
            "tiles": [{"index": idx, "image_b64": "ZmFrZQ=="} for idx in range(1, 7)],
        }
        first = mock.MagicMock()
        first.content = b"{}"
        first.json.return_value = {"choices": [{"message": {"content": "无法判断"}}], "model": "gpt-5.4-mini"}
        second = mock.MagicMock()
        second.content = b"{}"
        second.json.return_value = {
            "choices": [{"message": {"content": "{\"selected_indices\":[2,5],\"confidence\":0.9}"}}],
            "model": "gpt-5.4",
        }
        fake_session = mock.MagicMock()
        fake_session.post.side_effect = [first, second]
        with mock.patch.dict(
            os.environ,
            {
                "XHS_CAPTCHA_UPSTREAM_API_KEY": "demo",
                "XHS_CAPTCHA_UPSTREAM_BASE_URL": "https://example.test/v1",
                "XHS_CAPTCHA_AI_OPENAI_MODEL": "gpt-5.4-mini",
                "XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES": "gpt-5.4-mini,gpt-5.4",
                "XHS_CAPTCHA_AI_OPENAI_ATTEMPTS": "1",
            },
            clear=False,
        ), mock.patch.object(captcha_ai_service_module.requests, "Session", return_value=fake_session):
            solver = captcha_ai_service_module.OpenAICompatibleCaptchaSolver()
            result = solver.solve(payload)
        self.assertTrue(result["success"])
        self.assertEqual(result["selected_indices"], [2, 5])
        used_models = [call.kwargs["json"]["model"] for call in fake_session.post.call_args_list]
        self.assertEqual(used_models, ["gpt-5.4-mini", "gpt-5.4"])

    def test_captcha_ai_solver_runtime_override_uses_given_model(self):
        response = mock.MagicMock()
        response.ok = True
        response.content = b"{}"
        response.json.return_value = {
            "choices": [{"message": {"content": "{\"ok\":true}"}}],
            "model": "gpt-5.4",
        }
        fake_session = mock.MagicMock()
        fake_session.post.return_value = response
        with mock.patch.object(captcha_ai_service_module.requests, "Session", return_value=fake_session):
            solver = captcha_ai_service_module.OpenAICompatibleCaptchaSolver(
                {
                    "upstream_base_url": "https://987xyz.com",
                    "upstream_api_key": "demo-key",
                    "upstream_model": "gpt-5.4",
                    "upstream_model_candidates": "gpt-5.4,gpt-5.4-mini",
                    "upstream_attempts": 1,
                }
            )
            result = solver.test_connection()
        self.assertTrue(result["success"])
        self.assertEqual(fake_session.post.call_args.kwargs["json"]["model"], "gpt-5.4")
        self.assertEqual(result["model"], "gpt-5.4")

    def test_jshook_ai_request_forwards_upstream_runtime_config(self):
        service = captcha_jshook_module.AICaptchaService(timeout_seconds=8)
        bounds = {
            1: captcha_jshook_module.Bounds(0, 0, 10, 10),
            2: captcha_jshook_module.Bounds(10, 0, 20, 10),
            3: captcha_jshook_module.Bounds(20, 0, 30, 10),
            4: captcha_jshook_module.Bounds(0, 10, 10, 20),
            5: captcha_jshook_module.Bounds(10, 10, 20, 20),
            6: captcha_jshook_module.Bounds(20, 10, 30, 20),
        }
        image = np.zeros((20, 30, 3), dtype=np.uint8)
        response = mock.MagicMock()
        response.content = b"{}"
        response.json.return_value = {"selected_indices": [1, 2]}
        with mock.patch.dict(
            os.environ,
            {
                "XHS_CAPTCHA_AI_URL": "http://127.0.0.1:18081/solve",
                "XHS_CAPTCHA_UPSTREAM_BASE_URL": "https://987xyz.com/v1",
                "XHS_CAPTCHA_UPSTREAM_API_KEY": "demo-key",
                "XHS_CAPTCHA_AI_OPENAI_MODEL": "gpt-5.4",
                "XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES": "gpt-5.4,gpt-5.4-mini",
                "XHS_CAPTCHA_AI_OPENAI_ATTEMPTS": "2",
            },
            clear=False,
        ), mock.patch.object(captcha_jshook_module.requests, "post", return_value=response) as mocked_post:
            service = captcha_jshook_module.AICaptchaService(timeout_seconds=8)
            result = service.solve(prompt="黑白色的动物", image=image, tile_bounds=bounds)
        self.assertTrue(result["success"])
        request_payload = mocked_post.call_args.kwargs["json"]
        self.assertEqual(request_payload["upstream_config"]["upstream_base_url"], "https://987xyz.com/v1")
        self.assertEqual(request_payload["upstream_config"]["upstream_model"], "gpt-5.4")

    def test_captcha_ai_settings_store_round_trip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_file = Path(tmpdir) / "captcha_ai.json"
            with mock.patch.object(batch_api_module, "CAPTCHA_AI_SETTINGS_FILE", settings_file):
                saved = batch_api_module._save_captcha_ai_settings(
                    {
                        "captcha_upstream_base_url": "https://987xyz.com",
                        "captcha_upstream_api_key": "demo-key",
                        "captcha_upstream_model": "gpt-5.4",
                        "captcha_upstream_model_candidates": "gpt-5.4,gpt-5.4-mini",
                        "captcha_upstream_attempts": 3,
                    }
                )
                loaded = batch_api_module._load_captcha_ai_settings()
        self.assertEqual(saved["captcha_upstream_base_url"], "https://987xyz.com")
        self.assertEqual(loaded["captcha_upstream_model"], "gpt-5.4")
        self.assertEqual(loaded["captcha_upstream_attempts"], 3)

    def test_captcha_ai_public_settings_never_returns_plain_keys(self):
        public = batch_api_module._public_captcha_ai_settings(
            {
                "captcha_ai_api_key": "local-secret-key",
                "captcha_upstream_api_key": "upstream-secret-key",
            }
        )

        self.assertEqual(public["captcha_ai_api_key"], "")
        self.assertEqual(public["captcha_upstream_api_key"], "")
        self.assertTrue(public["captcha_ai_api_key_set"])
        self.assertTrue(public["captcha_upstream_api_key_set"])
        self.assertNotIn("secret", public["captcha_ai_api_key_preview"])

    def test_captcha_ai_save_blank_key_preserves_existing_secret(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_file = Path(tmpdir) / "captcha_ai.json"
            with mock.patch.object(batch_api_module, "CAPTCHA_AI_SETTINGS_FILE", settings_file):
                batch_api_module._save_captcha_ai_settings(
                    {
                        "captcha_ai_api_key": "existing-local-key",
                        "captcha_upstream_api_key": "existing-upstream-key",
                    }
                )
                saved = batch_api_module._save_captcha_ai_settings(
                    {
                        "captcha_ai_api_key": "",
                        "captcha_upstream_api_key": "",
                        "captcha_upstream_model": "gpt-5.4-mini",
                    }
                )

        self.assertEqual(saved["captcha_ai_api_key"], "existing-local-key")
        self.assertEqual(saved["captcha_upstream_api_key"], "existing-upstream-key")

    def test_fivesim_adapter_returns_balance_error_immediately(self):
        adapter = FiveSimAdapter("demo")
        adapter.client = mock.MagicMock()
        adapter.client.buy_number.side_effect = RuntimeError("not enough user balance")
        result = adapter.buy_best_number(preferred_country="unitedstates", operator="virtual51")
        self.assertFalse(result["success"])
        self.assertIn("not enough user balance", result["error"])
        self.assertEqual(result.get("checked_countries"), ["unitedstates:usa"])

    def test_fivesim_request_preserves_response_detail_in_exception(self):
        client = FiveSimClient("demo")
        response = mock.MagicMock()
        response.text = "not enough user balance"
        error = requests.HTTPError("400 Client Error: Bad Request for url: https://5sim.net/v1/user/buy/activation/usa/virtual51/redbook")
        error.response = response
        client.session = mock.MagicMock()
        client.session.request.side_effect = error
        with self.assertRaises(requests.HTTPError) as ctx:
            client.buy_number("usa", operator="virtual51", product="redbook")
        self.assertIn("not enough user balance", str(ctx.exception).lower())

    def test_captcha_ai_solver_accepts_plain_text_indices(self):
        solver = captcha_ai_service_module.OpenAICompatibleCaptchaSolver()
        solver.api_key = "demo"
        solver.base_url = "http://example.test/v1"
        solver.model = "gpt-5.4"
        payload = {
            "prompt": "不是自然形成的物品",
            "contact_sheet_b64": "ZmFrZQ==",
            "tiles": [{"index": idx, "image_b64": "ZmFrZQ=="} for idx in range(1, 7)],
        }
        response = mock.MagicMock()
        response.content = b"{}"
        response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "我选择第2张和第5张图片。",
                    }
                }
            ],
            "model": "gpt-5.4",
        }
        fake_session = mock.MagicMock()
        fake_session.post.return_value = response
        with mock.patch.object(captcha_ai_service_module.requests, "Session", return_value=fake_session):
            result = solver.solve(payload)
        self.assertTrue(result["success"])
        self.assertEqual(result["selected_indices"], [2, 5])

    def test_captcha_ai_solver_uses_short_connect_timeout_tuple(self):
        solver = captcha_ai_service_module.OpenAICompatibleCaptchaSolver(
            {
                "upstream_base_url": "https://example.test/v1",
                "upstream_api_key": "demo",
                "upstream_model": "gpt-5.4-mini",
                "upstream_model_candidates": "gpt-5.4-mini",
                "upstream_attempts": 1,
                "captcha_ai_timeout_seconds": 25,
            }
        )
        payload = {
            "prompt": "不是自然形成的物品",
            "contact_sheet_b64": "ZmFrZQ==",
            "tiles": [{"index": idx, "image_b64": "ZmFrZQ=="} for idx in range(1, 7)],
        }
        fake_session = mock.MagicMock()
        fake_session.post.side_effect = requests.ConnectTimeout("connect timed out")

        with mock.patch.object(captcha_ai_service_module.requests, "Session", return_value=fake_session):
            result = solver.solve(payload)

        self.assertFalse(result["success"])
        timeout_arg = fake_session.post.call_args.kwargs["timeout"]
        self.assertIsInstance(timeout_arg, tuple)
        self.assertLessEqual(timeout_arg[0], 10.0)
        self.assertLess(timeout_arg[0], 25.0)

    def test_pipeline_loads_saved_captcha_ai_settings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_file = Path(tmpdir) / "register_captcha_ai.json"
            settings_file.write_text(
                json.dumps(
                    {
                        "captcha_ai_url": "http://127.0.0.1:18081/solve",
                        "captcha_upstream_base_url": "http://366678.xyz",
                        "captcha_upstream_api_key": "saved-key",
                        "captcha_upstream_model": "gpt-5.4-mini",
                        "captcha_upstream_model_candidates": "gpt-5.4-mini",
                        "captcha_upstream_attempts": 1,
                        "captcha_ai_timeout_seconds": 25,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            with mock.patch.object(xhs_registration_pipeline_module, "CAPTCHA_AI_SETTINGS_FILE", settings_file):
                saved = XHSRegistrationPipeline._load_register_captcha_ai_settings_sync()

        self.assertEqual(saved["captcha_upstream_base_url"], "http://366678.xyz")
        self.assertEqual(
            XHSRegistrationPipeline._config_or_saved_value({}, saved, "captcha_upstream_model"),
            "gpt-5.4-mini",
        )

    async def test_run_device_payloads_serializes_same_slot(self):
        active_same_slot = 0
        max_active_same_slot = 0

        async def fake_register_single_device(batch_id, device_payload, config, *, account_plan=None):
            nonlocal active_same_slot, max_active_same_slot
            active_same_slot += 1
            max_active_same_slot = max(max_active_same_slot, active_same_slot)
            await asyncio.sleep(0.05)
            active_same_slot -= 1
            return {
                "success": True,
                "device_id": device_payload["id"],
                "device_name": device_payload["device_name"],
            }

        self.service._register_single_device = fake_register_single_device  # type: ignore[method-assign]
        results = await self.service._run_device_payloads(
            "batch_test",
            [
                {"id": 1, "device_name": "slot6-wave1", "target_index": 6},
                {"id": 2, "device_name": "slot6-wave2", "target_index": 6},
            ],
            {"concurrent": 2},
            {},
        )
        self.assertEqual(max_active_same_slot, 1)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(item.get("success") for item in results))

    async def test_run_device_payloads_keeps_distinct_slots_parallel(self):
        active = 0
        max_active = 0

        async def fake_register_single_device(batch_id, device_payload, config, *, account_plan=None):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.05)
            active -= 1
            return {
                "success": True,
                "device_id": device_payload["id"],
                "device_name": device_payload["device_name"],
            }

        self.service._register_single_device = fake_register_single_device  # type: ignore[method-assign]
        devices = [
            {
                "id": index,
                "device_name": f"slot{index}",
                "host_ip": "192.168.2.106",
                "local_target_index": index,
                "target_index": index,
            }
            for index in range(1, 6)
        ]

        results = await self.service._run_device_payloads(
            "batch_test",
            devices,
            {"concurrent": 5},
            {},
        )

        self.assertEqual(max_active, 5)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(item.get("success") for item in results))

    async def test_watchdog_cancels_inner_pipeline_on_outer_cancel(self):
        pipeline_started = asyncio.Event()
        pipeline_cancelled = asyncio.Event()

        class FakePipeline:
            async def run(self, *, config, device):
                pipeline_started.set()
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    pipeline_cancelled.set()
                    raise

        task = asyncio.create_task(
            self.service._run_pipeline_with_watchdog(
                batch_id="register_outer_cancel_test",
                device_id=1,
                pipeline=FakePipeline(),
                pipeline_config={
                    "device_attempt_timeout_seconds": 600,
                    "device_no_feedback_timeout_seconds": 180,
                    "device_watchdog_poll_seconds": 5,
                },
                workflow_mode="existing_devices",
                device={"id": 1},
                feedback_state={"last_feedback_at": time.monotonic(), "last_message": "running"},
            )
        )
        await pipeline_started.wait()
        task.cancel()

        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(pipeline_cancelled.is_set())

    def test_website_backup_slot_register_forces_parallel_to_selected_slots(self):
        config = {
            "website_backup_slot_register": True,
            "workflow_mode": "existing_devices",
            "concurrent": 2,
            "fresh_cloud": {"target_indexes": [1, 2, 3, 4, 5, 6, 7]},
            "accounts": [
                {"account_index": index, "target_index": index}
                for index in range(1, 8)
            ],
        }
        device_payloads = [
            {"id": index, "device_name": f"xhs-regbackup-slot{index}", "target_index": index}
            for index in range(1, 8)
        ]

        BatchRegisterService._ensure_website_backup_slot_parallel(config, device_payloads)

        self.assertEqual(config["concurrent"], 7)
        self.assertEqual(config["fresh_cloud"]["fresh_cloud_prepare_concurrency"], 7)
        self.assertEqual(config["fresh_cloud"]["fresh_cloud_import_concurrency"], 7)

    def test_website_backup_defaults_preserve_fixed_profile_backup_flow(self):
        config = {
            "defaults": {
                "post_register_profile": {
                    "enabled": True,
                    "keyword_text": "家居,园林,苏州,豪宅",
                    "timeout_seconds": 210,
                    "avatar_retry_attempts": 1,
                    "full_retry_attempts": 1,
                    "fail_pipeline_on_error": False,
                },
                "post_register_nurture": {"enabled": False},
                "post_register_publish": {"enabled": False},
            }
        }

        batch_api_module._apply_website_backup_register_defaults(config)

        profile = config["defaults"]["post_register_profile"]
        backup = config["defaults"]["post_register_backup"]
        self.assertEqual(profile["keyword_text"], batch_api_module.STANDARD_PROFILE_KEYWORD_TEXT)
        self.assertTrue(profile["fail_pipeline_on_error"])
        self.assertEqual(profile["timeout_seconds"], 200)
        self.assertEqual(profile["avatar_retry_attempts"], 2)
        self.assertEqual(profile["full_retry_attempts"], 1)
        self.assertTrue(backup["enabled"])
        self.assertTrue(backup["fail_pipeline_on_error"])
        self.assertEqual(backup["output_dir"], "run-logs/xhs-app-backups/auto")

    def test_website_register_defaults_match_standard_config_proxy_and_model(self):
        config = {
            "proxy_min_download_kbps": 999.0,
            "proxy_selection_attempts": 1,
            "proxy_speedtest_retry_limit": 1,
            "proxy_relax_after_speedtest_failures": 9,
            "same_resolution_samsung_models": ["OLD-MODEL"],
        }

        batch_api_module._apply_website_backup_register_defaults(config)

        self.assertEqual(config["proxy_min_download_kbps"], 90.0)
        self.assertEqual(config["proxy_selection_attempts"], 8)
        self.assertEqual(config["proxy_speedtest_retry_limit"], 6)
        self.assertEqual(config["proxy_relax_after_speedtest_failures"], 1)
        self.assertEqual(config["proxy_api_ready_stable_checks"], 2)
        self.assertEqual(config["proxy_api_settle_seconds"], 1.5)
        self.assertIn("SM-S721B_v9", config["same_resolution_samsung_models"])
        self.assertIn("SM-S711B_v10", config["single_switch_alternate_local_models"])
        self.assertNotIn("OLD-MODEL", config["same_resolution_samsung_models"])

    def test_website_register_defaults_preserve_explicit_proxy_quality_overrides(self):
        config = {
            "_request_proxy_quality_overrides": {
                "proxy_min_download_kbps": 320.0,
                "proxy_preferred_min_download_kbps": 600.0,
                "proxy_max_latency_seconds": 4.0,
                "proxy_relaxed_min_download_kbps": 320.0,
                "proxy_relax_after_speedtest_failures": 99,
            },
            "same_resolution_samsung_models": ["OLD-MODEL"],
        }

        batch_api_module._apply_website_backup_register_defaults(config)

        self.assertNotIn("_request_proxy_quality_overrides", config)
        self.assertEqual(config["proxy_min_download_kbps"], 320.0)
        self.assertEqual(config["proxy_preferred_min_download_kbps"], 600.0)
        self.assertEqual(config["proxy_max_latency_seconds"], 4.0)
        self.assertEqual(config["proxy_relaxed_min_download_kbps"], 320.0)
        self.assertEqual(config["proxy_relax_after_speedtest_failures"], 99)
        self.assertNotIn("OLD-MODEL", config["same_resolution_samsung_models"])

    def test_website_register_defaults_keep_relaxed_download_at_requested_floor(self):
        config = {
            "_request_proxy_quality_overrides": {
                "proxy_min_download_kbps": 300.0,
                "proxy_max_latency_seconds": 3.0,
            },
        }

        batch_api_module._apply_website_backup_register_defaults(config)

        self.assertEqual(config["proxy_min_download_kbps"], 300.0)
        self.assertEqual(config["proxy_relaxed_min_download_kbps"], 300.0)
        self.assertEqual(config["proxy_max_latency_seconds"], 3.0)
        self.assertEqual(config["proxy_relaxed_max_latency_seconds"], 3.0)

    def test_batch_register_request_accepts_standard_proxy_retry_limits(self):
        request = BatchRegisterRequest(proxy_selection_attempts=8, proxy_speedtest_retry_limit=6)

        self.assertEqual(request.proxy_selection_attempts, 8)
        self.assertEqual(request.proxy_speedtest_retry_limit, 6)

    def test_batch_register_request_accepts_proxy_quality_overrides(self):
        request = BatchRegisterRequest(
            proxy_max_latency_seconds=4.0,
            proxy_min_download_kbps=320.0,
            proxy_preferred_min_download_kbps=600.0,
            proxy_relax_after_speedtest_failures=99,
        )

        self.assertEqual(request.proxy_max_latency_seconds, 4.0)
        self.assertEqual(request.proxy_min_download_kbps, 320.0)
        self.assertEqual(request.proxy_preferred_min_download_kbps, 600.0)
        self.assertEqual(request.proxy_relax_after_speedtest_failures, 99)

    def test_register_config_target_indexes_are_unique(self):
        config = {
            "fresh_cloud": {"target_indexes": [1, "1", 2, 2, 3]},
            "accounts": [
                {"account_index": 1, "target_index": 2},
                {"account_index": 2, "target_index": 4},
                {"account_index": 3, "target_index": "4"},
            ],
        }

        self.assertEqual(batch_api_module._target_indexes_from_register_config(config), [1, 2, 3, 4])

    async def test_runtime_register_bindings_avoid_duplicate_runtime_target_indexes(self):
        class FakeDB:
            pass

        rows = [
            {
                "host_ip": "192.168.2.106",
                "local_index": 1,
                "target_index": 1,
                "last_sync_status": "running",
                "active_cloud": {"cloud_name": "slot-1", "api_port": 30001, "adb_port": 30000},
            },
            {
                "host_ip": "192.168.2.106",
                "local_index": 2,
                "target_index": 1,
                "last_sync_status": "running",
                "active_cloud": {"cloud_name": "slot-2", "api_port": 30101, "adb_port": 30100},
            },
            {
                "host_ip": "192.168.2.106",
                "local_index": 3,
                "last_sync_status": "running",
                "active_cloud": {"cloud_name": "slot-3", "api_port": 30201, "adb_port": 30200},
            },
        ]

        with mock.patch.object(batch_api_module.SlotRuntimeService, "list_slots", new=mock.AsyncMock(return_value=rows)):
            bindings = await batch_api_module._runtime_register_bindings_by_slot(
                FakeDB(),
                configured_bindings=[],
                sync_before=True,
            )

        self.assertEqual(sorted(bindings), [1, 2, 3])
        self.assertEqual(bindings[1]["local_index"], 1)
        self.assertEqual(bindings[2]["local_index"], 2)
        self.assertEqual(bindings[3]["local_index"], 3)

    async def test_website_backup_target_normalization_fills_missing_account_plans(self):
        class FakeResult:
            def fetchall(self):
                return []

        class FakeDB:
            async def execute(self, *args, **kwargs):
                return FakeResult()

        slot_bindings = [
            {
                "slot": index,
                "local_index": index,
                "device_name": f"xhs-regbackup-slot{index}",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30000 + ((index - 1) * 100) + 1,
                "order_id": 900000 + index,
            }
            for index in range(1, 8)
        ]
        config = {
            "workflow_mode": "fresh_cloud",
            "fresh_cloud": {"target_indexes": [1, 2, 3, 4, 5, 6, 7]},
            "accounts": [
                {"plan_key": "account-1", "account_index": 1, "target_index": 1},
                {"plan_key": "account-2", "account_index": 2, "target_index": 2},
            ],
        }

        with mock.patch.object(batch_api_module, "collect_register_slot_bindings", return_value=slot_bindings), \
             mock.patch.object(batch_api_module, "_runtime_register_bindings_by_slot", new=mock.AsyncMock(return_value={
                 int(item["slot"]): dict(item, register_available=True, needs_order_id=False)
                 for item in slot_bindings
             })):
            result = await batch_api_module._normalize_website_backup_register_targets(config, FakeDB())

        self.assertEqual(result["target_indexes"], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(config["concurrent"], 7)
        self.assertEqual(config["fresh_cloud"]["fresh_cloud_prepare_concurrency"], 7)
        self.assertEqual(config["fresh_cloud"]["fresh_cloud_import_concurrency"], 7)
        self.assertEqual(len(config["accounts"]), 7)
        self.assertEqual([item["target_index"] for item in config["accounts"]], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(config["accounts"][6]["device_name"], "备份坑位 7 · 第 1 波 · 账号 7")

    async def test_website_backup_target_normalization_dedupes_corrected_slots(self):
        class FakeResult:
            def fetchall(self):
                return []

        class FakeDB:
            async def execute(self, *args, **kwargs):
                return FakeResult()

        request_bindings = [
            {
                "slot": 8,
                "local_index": 1,
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "order_id": 900001,
            },
            {
                "slot": 1,
                "local_index": 1,
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "order_id": 900001,
            },
        ]
        runtime_bindings = {
            1: {
                "slot": 1,
                "local_index": 1,
                "device_name": "xhs-regbackup-slot1",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30001,
                "order_id": 900001,
                "register_available": True,
                "needs_order_id": False,
            }
        }
        config = {
            "workflow_mode": "fresh_cloud",
            "fresh_cloud": {
                "target_indexes": [8, 1, 1],
                "slot_bindings": request_bindings,
            },
            "accounts": [
                {"plan_key": "account-1", "account_index": 1, "target_index": 8},
                {"plan_key": "account-2", "account_index": 2, "target_index": 1},
            ],
        }

        with mock.patch.object(batch_api_module, "collect_register_slot_bindings", return_value=request_bindings), \
             mock.patch.object(batch_api_module, "_runtime_register_bindings_by_slot", new=mock.AsyncMock(return_value=runtime_bindings)):
            result = await batch_api_module._normalize_website_backup_register_targets(config, FakeDB())

        self.assertEqual(result["target_indexes"], [1])
        self.assertEqual(config["fresh_cloud"]["target_indexes"], [1])
        self.assertEqual(config["concurrent"], 1)
        self.assertEqual(config["fresh_cloud"]["fresh_cloud_prepare_concurrency"], 1)
        self.assertEqual(config["fresh_cloud"]["fresh_cloud_import_concurrency"], 1)
        self.assertEqual([item["target_index"] for item in config["accounts"]], [1, 1])
        self.assertEqual([item["wave_index"] for item in config["accounts"]], [1, 2])

    async def test_website_backup_auto_selects_one_idle_bound_slot_by_default(self):
        class FakeResult:
            def fetchall(self):
                return []

        class FakeDB:
            async def execute(self, *args, **kwargs):
                return FakeResult()

        runtime_bindings = {
            11: {
                "slot": 11,
                "local_index": 1,
                "device_name": "xhs-reg-device3-slot1",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30001,
                "adb_port": 30000,
                "order_id": 3280001,
                "register_available": True,
                "needs_order_id": False,
            },
            12: {
                "slot": 12,
                "local_index": 2,
                "device_name": "xhs-reg-device3-slot2",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30101,
                "adb_port": 30100,
                "order_id": 0,
                "register_available": False,
                "needs_order_id": True,
            },
        }
        config = {
            "workflow_mode": "fresh_cloud",
            "fresh_cloud": {"target_indexes": []},
            "accounts": [],
        }

        with mock.patch.object(batch_api_module, "collect_register_slot_bindings", return_value=list(runtime_bindings.values())), \
             mock.patch.object(batch_api_module, "_runtime_register_bindings_by_slot", new=mock.AsyncMock(return_value=runtime_bindings)), \
             mock.patch.object(batch_api_module.random, "sample", return_value=[11]):
            result = await batch_api_module._normalize_website_backup_register_targets(config, FakeDB())

        self.assertEqual(result["target_indexes"], [11])
        self.assertEqual(config["concurrent"], 1)
        self.assertEqual(len(config["accounts"]), 1)
        self.assertEqual(config["accounts"][0]["target_index"], 11)

    async def test_website_backup_auto_select_excludes_order_conflict_slots(self):
        class FakeResult:
            def fetchall(self):
                return []

        class FakeDB:
            async def execute(self, *args, **kwargs):
                return FakeResult()

        runtime_bindings = {
            11: {
                "slot": 11,
                "local_index": 1,
                "device_name": "xhs-reg-device3-slot1",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30001,
                "adb_port": 30000,
                "order_id": 3280001,
                "register_available": True,
                "needs_order_id": False,
                "order_conflict": {
                    "order_id": 3280001,
                    "conflict_slots": [11, 12],
                    "message": "IP订单 3280001 同时绑定坑位 11,12",
                },
            },
            12: {
                "slot": 12,
                "local_index": 2,
                "device_name": "xhs-reg-device3-slot2",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30101,
                "adb_port": 30100,
                "order_id": 3280002,
                "register_available": True,
                "needs_order_id": False,
            },
        }
        config = {
            "workflow_mode": "fresh_cloud",
            "fresh_cloud": {"target_indexes": []},
            "accounts": [],
        }

        with mock.patch.object(batch_api_module, "collect_register_slot_bindings", return_value=list(runtime_bindings.values())), \
             mock.patch.object(batch_api_module, "_runtime_register_bindings_by_slot", new=mock.AsyncMock(return_value=runtime_bindings)), \
             mock.patch.object(batch_api_module.random, "sample", return_value=[12]):
            result = await batch_api_module._normalize_website_backup_register_targets(config, FakeDB())

        self.assertEqual(result["target_indexes"], [12])
        self.assertEqual(config["accounts"][0]["target_index"], 12)

    async def test_website_backup_allows_explicit_missing_order_slot(self):
        class FakeResult:
            def fetchall(self):
                return []

        class FakeDB:
            async def execute(self, *args, **kwargs):
                return FakeResult()

        runtime_bindings = {
            12: {
                "slot": 12,
                "local_index": 2,
                "device_name": "xhs-reg-device3-slot2",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30101,
                "adb_port": 30100,
                "order_id": 0,
                "register_available": False,
                "needs_order_id": True,
            },
        }
        config = {
            "workflow_mode": "fresh_cloud",
            "fresh_cloud": {"target_indexes": [12]},
            "accounts": [{"account_index": 1, "target_index": 12}],
        }

        with mock.patch.object(batch_api_module, "collect_register_slot_bindings", return_value=list(runtime_bindings.values())), \
             mock.patch.object(batch_api_module, "_runtime_register_bindings_by_slot", new=mock.AsyncMock(return_value=runtime_bindings)):
            result = await batch_api_module._normalize_website_backup_register_targets(config, FakeDB())

        self.assertEqual(result["target_indexes"], [12])
        self.assertEqual(config["accounts"][0]["target_index"], 12)
        self.assertEqual(config["fresh_cloud"]["target_indexes"], [12])

    def test_missing_order_slot_does_not_fallback_to_legacy_benfu_ipid(self):
        ipid = BatchRegisterService._configured_benfu_ipid_for_slot(
            7,
            config={
                "slot_bindings": [
                    {
                        "slot": 7,
                        "enabled": True,
                        "order_id": 0,
                    }
                ]
            },
        )

        self.assertIsNone(ipid)

    def test_legacy_benfu_fallback_uses_current_order_map(self):
        self.assertEqual(
            BatchRegisterService._configured_benfu_ipid_for_slot(
                2,
                config={"allow_legacy_slot_benfu_ipid_fallback": True},
            ),
            "3789503",
        )
        self.assertIsNone(
            BatchRegisterService._configured_benfu_ipid_for_slot(
                7,
                config={"allow_legacy_slot_benfu_ipid_fallback": True},
            )
        )

    async def test_website_backup_rejects_explicit_order_conflict_slot(self):
        class FakeResult:
            def fetchall(self):
                return []

        class FakeDB:
            async def execute(self, *args, **kwargs):
                return FakeResult()

        runtime_bindings = {
            11: {
                "slot": 11,
                "local_index": 1,
                "device_name": "xhs-reg-device3-slot1",
                "host_ip": "192.168.2.106",
                "host_api_url": "http://192.168.2.106:8000",
                "api_port": 30001,
                "adb_port": 30000,
                "order_id": 3280001,
                "register_available": False,
                "needs_order_id": False,
                "order_conflict": {
                    "order_id": 3280001,
                    "conflict_slots": [11, 12],
                    "message": "IP订单 3280001 同时绑定坑位 11,12",
                },
            },
        }
        config = {
            "workflow_mode": "fresh_cloud",
            "fresh_cloud": {"target_indexes": [11]},
            "accounts": [{"account_index": 1, "target_index": 11}],
        }

        with mock.patch.object(batch_api_module, "collect_register_slot_bindings", return_value=list(runtime_bindings.values())), \
             mock.patch.object(batch_api_module, "_runtime_register_bindings_by_slot", new=mock.AsyncMock(return_value=runtime_bindings)):
            with self.assertRaisesRegex(Exception, "3280001"):
                await batch_api_module._normalize_website_backup_register_targets(config, FakeDB())

    async def test_website_backup_recovery_resets_registered_slot_app_data(self):
        preclear_calls = []
        reset_noise_calls = []

        class FakeHostAPI:
            base_url = "http://192.168.2.106:8000"

        class FakePipeline:
            host_api = FakeHostAPI()
            _active_host_ip = "192.168.2.106"

            async def _log(self, *args, **kwargs):
                return None

            async def _wait_for_device_ready(self, *args, **kwargs):
                return {"success": True}

            def _preclear_xhs_data_sync(self, target):
                preclear_calls.append(target)

            def _reset_foreground_noise_sync(self, target):
                reset_noise_calls.append(target)

            def _checkpoint_get_success(self, stage_name):
                return None

        self.service._append_task_step_log = mock.AsyncMock()  # type: ignore[method-assign]
        self.service._update_task_progress = mock.AsyncMock()  # type: ignore[method-assign]

        with mock.patch.object(batch_register_service_module, "push_task_progress_update", new=mock.AsyncMock()), \
             mock.patch.object(batch_register_service_module, "is_registered_cloud", return_value=True):
            result = await self.service._perform_auto_recovery(
                batch_id="batch",
                device_id=1,
                device_name="xhs-regbackup-slot1",
                pipeline=FakePipeline(),
                target={
                    "device_name": "xhs-regbackup-slot1",
                    "runtime_ip": "10.0.0.2",
                },
                pipeline_config={"website_backup_slot_register": True},
                progress=80,
                attempt_index=1,
                max_attempts=2,
                classification={"reset_app": True},
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["actions"], ["reset_xhs_app"])
        self.assertEqual(len(preclear_calls), 1)
        self.assertEqual(len(reset_noise_calls), 1)

    async def test_recovery_preserves_account_after_registration_checkpoint(self):
        preclear_calls = []
        reset_noise_calls = []

        class FakeHostAPI:
            base_url = "http://192.168.2.106:8000"

        class FakePipeline:
            host_api = FakeHostAPI()
            _active_host_ip = "192.168.2.106"

            async def _log(self, *args, **kwargs):
                return None

            async def _wait_for_device_ready(self, *args, **kwargs):
                return {"success": True}

            def _preclear_xhs_data_sync(self, target):
                preclear_calls.append(target)

            def _reset_foreground_noise_sync(self, target):
                reset_noise_calls.append(target)

            def _checkpoint_get_success(self, stage_name):
                if stage_name == "registration":
                    return {"status": "success", "data": {"xhs_user_id": "49912967650"}}
                return None

        self.service._append_task_step_log = mock.AsyncMock()  # type: ignore[method-assign]
        self.service._update_task_progress = mock.AsyncMock()  # type: ignore[method-assign]

        with mock.patch.object(batch_register_service_module, "push_task_progress_update", new=mock.AsyncMock()), \
             mock.patch.object(batch_register_service_module, "is_registered_cloud", return_value=True):
            result = await self.service._perform_auto_recovery(
                batch_id="batch",
                device_id=1,
                device_name="xhs-regbackup-slot1",
                pipeline=FakePipeline(),
                target={
                    "device_name": "xhs-regbackup-slot1",
                    "runtime_ip": "10.0.0.2",
                },
                pipeline_config={"website_backup_slot_register": True},
                progress=80,
                attempt_index=1,
                max_attempts=2,
                classification={"reset_app": True},
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["actions"], ["preserve_registered_account"])
        self.assertEqual(preclear_calls, [])
        self.assertEqual(len(reset_noise_calls), 1)

    async def test_regular_recovery_preserves_registered_cloud_app_data(self):
        preclear_calls = []

        class FakeHostAPI:
            base_url = "http://192.168.2.106:8000"

        class FakePipeline:
            host_api = FakeHostAPI()
            _active_host_ip = "192.168.2.106"

            async def _log(self, *args, **kwargs):
                return None

            async def _wait_for_device_ready(self, *args, **kwargs):
                return {"success": True}

            def _preclear_xhs_data_sync(self, target):
                preclear_calls.append(target)

            def _reset_foreground_noise_sync(self, target):
                return None

            def _checkpoint_get_success(self, stage_name):
                return None

        self.service._append_task_step_log = mock.AsyncMock()  # type: ignore[method-assign]
        self.service._update_task_progress = mock.AsyncMock()  # type: ignore[method-assign]

        with mock.patch.object(batch_register_service_module, "push_task_progress_update", new=mock.AsyncMock()), \
             mock.patch.object(batch_register_service_module, "is_registered_cloud", return_value=True):
            result = await self.service._perform_auto_recovery(
                batch_id="batch",
                device_id=1,
                device_name="registered-account",
                pipeline=FakePipeline(),
                target={
                    "device_name": "registered-account",
                    "runtime_ip": "10.0.0.2",
                },
                pipeline_config={},
                progress=80,
                attempt_index=1,
                max_attempts=2,
                classification={"reset_app": True},
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["actions"], ["preserve_registered_account"])
        self.assertEqual(preclear_calls, [])

    def test_profile_partial_output_can_recover_success_before_timeout(self):
        pipeline = XHSRegistrationPipeline(db=None)

        recovered = pipeline._profile_script_success_from_partial_result(
            None,
            [
                "普通日志",
                "✅ 昵称修改成功",
                "头像已上传到: /sdcard/DCIM/CodexProfile/a.jpg",
                "✅ 头像修改成功",
            ],
        )

        self.assertIsNotNone(recovered)
        self.assertTrue(recovered["success"])
        self.assertTrue(recovered["profile_steps_confirmed"])

    def test_collect_profile_snapshot_after_timeout_uses_generated_nickname_context(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._last_profile_update_context = {
            "nickname": "晚晚",
            "skip_avatar": False,
            "skip_nickname": False,
            "result_payload": {
                "success": True,
                "nickname_applied": "晚晚",
                "persisted_profile": {
                    "nickname": "晚晚",
                    "xhs_user_id": "49912967650",
                    "avatar_desc": "头像, 已设置",
                },
            },
        }

        class FakeDevice:
            pass

        def fake_connect_device(host_ip, adb_port):
            return FakeDevice(), None

        def fake_start_xiaohongshu(device, force_restart=False):
            return True

        def fake_extract_profile_summary(device):
            return {
                "nickname": "晚晚",
                "xhs_user_id": "49912967650",
                "avatar_desc": "头像, 已设置",
            }

        with mock.patch.dict(sys.modules, {
            "xiaohongshu_mobile_common": SimpleNamespace(
                close_share_new_avatar_prompt=lambda *args, **kwargs: None,
                connect_device=fake_connect_device,
                extract_profile_summary=fake_extract_profile_summary,
                start_xiaohongshu=fake_start_xiaohongshu,
            )
        }):
            result = pipeline._collect_profile_snapshot_after_timeout(
                {
                    "host_ip": "192.168.2.106",
                    "adb_port": 30000,
                },
                {
                    "enabled": True,
                    "skip_avatar": False,
                    "skip_nickname": False,
                },
                {
                    "xhs_user_id": "49912967650",
                },
            )

        self.assertIsNotNone(result)
        self.assertTrue(result["success"])
        self.assertEqual(result["nickname"], "晚晚")
        self.assertTrue(result["recovered_after_timeout"])

    def test_collect_profile_snapshot_after_timeout_accepts_success_result_json(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._last_profile_update_context = {
            "nickname": "阿宁",
            "result_payload": {
                "success": True,
                "nickname_applied": "阿宁",
                "persisted_profile": {
                    "nickname": "阿宁",
                    "xhs_user_id": "49912967651",
                    "avatar_desc": "头像, 已设置",
                },
            },
        }

        result = pipeline._collect_profile_snapshot_after_timeout(
            {
                "host_ip": "192.168.2.106",
                "adb_port": 30000,
            },
            {},
            {
                "xhs_user_id": "49912967651",
            },
        )

        self.assertIsNotNone(result)
        self.assertTrue(result["success"])
        self.assertEqual(result["nickname"], "阿宁")
        self.assertTrue(result["recovered_from_script_result"])

    def test_collect_profile_snapshot_after_timeout_verifies_cancelled_partial_steps(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._last_profile_update_context = {
            "nickname": "阿倩",
            "skip_avatar": False,
            "skip_nickname": False,
            "result_payload": {
                "success": False,
                "returncode": -2,
                "error": "资料更新脚本被外层超时取消",
            },
            "output_tail": [
                "✅ 昵称修改成功",
                "头像已上传到: /sdcard/DCIM/CodexProfile/a.jpg",
                "✅ 头像修改成功",
            ],
        }

        class FakeDevice:
            pass

        with mock.patch.dict(sys.modules, {
            "xiaohongshu_mobile_common": SimpleNamespace(
                close_share_new_avatar_prompt=lambda *args, **kwargs: None,
                connect_device=lambda *args, **kwargs: (FakeDevice(), None),
                extract_profile_summary=lambda *args, **kwargs: {
                    "nickname": "阿倩",
                    "xhs_user_id": "49347498219",
                    "avatar_desc": "头像,阿倩",
                },
                start_xiaohongshu=lambda *args, **kwargs: True,
            )
        }):
            result = pipeline._collect_profile_snapshot_after_timeout(
                {
                    "host_ip": "192.168.2.125",
                    "adb_port": 30100,
                },
                {
                    "enabled": True,
                    "skip_avatar": False,
                    "skip_nickname": False,
                },
                {
                    "xhs_user_id": "49347498219",
                },
            )

        self.assertIsNotNone(result)
        self.assertTrue(result["success"])
        self.assertTrue(result["profile_steps_confirmed"])
        self.assertTrue(result["profile_snapshot_verified"])

    async def test_update_profile_script_records_result_context(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._log = mock.AsyncMock()  # type: ignore[method-assign]

        class FakeStream:
            def __init__(self, lines):
                self._lines = [
                    (line + "\n").encode("utf-8")
                    for line in lines
                ]

            async def readline(self):
                if self._lines:
                    return self._lines.pop(0)
                return b""

        class FakeProcess:
            returncode = 0

            def __init__(self):
                self.stdout = FakeStream([
                    "✅ 昵称修改成功",
                    "头像已上传到: /sdcard/DCIM/CodexProfile/a.jpg",
                    "✅ 头像修改成功",
                    'RESULT_JSON:{"success":true,"persisted_profile":{"nickname":"阿倩","xhs_user_id":"49347498219","avatar_desc":"头像,阿倩"}}',
                ])
                self.stderr = FakeStream([])

            async def wait(self):
                return self.returncode

        with tempfile.TemporaryDirectory() as tmpdir:
            avatar_path = Path(tmpdir) / "avatar.jpg"
            avatar_path.write_bytes(b"fake-image")
            with mock.patch.object(
                xhs_registration_pipeline_module.asyncio,
                "create_subprocess_exec",
                new=mock.AsyncMock(return_value=FakeProcess()),
            ) as create_process:
                result = await pipeline._run_update_profile_script(
                    cloud_ip="192.168.2.125",
                    adb_port="30100",
                    nickname="阿倩",
                    avatar_path=avatar_path,
                    remote_album_dir="/sdcard/DCIM/CodexProfile",
                    skip_avatar=False,
                    skip_nickname=False,
                    profile_timeout_seconds=200,
                )

        self.assertTrue(result["success"])
        self.assertEqual(
            create_process.await_args.kwargs["env"]["XHS_PROFILE_EDIT_BUDGET_SECONDS"],
            "200",
        )
        context = pipeline._last_profile_update_context
        self.assertEqual(context["nickname"], "阿倩")
        self.assertTrue(context["profile_steps"]["nickname_saved"])
        self.assertTrue(context["profile_steps"]["avatar_uploaded"])
        self.assertTrue(context["profile_steps"]["avatar_saved"])
        self.assertTrue(context["result_payload"]["success"])

    def test_website_profile_timeout_is_capped_at_two_hundred_seconds(self):
        timeout = XHSRegistrationPipeline._resolve_post_register_profile_timeout_seconds(
            {"timeout_seconds": 210},
            {"website_backup_slot_register": True},
        )

        self.assertEqual(timeout, 200.0)

    def test_post_register_persona_timeout_defaults_to_fast_local_fallback(self):
        timeout = XHSRegistrationPipeline._resolve_post_register_persona_timeout_seconds(
            {},
            200.0,
        )
        overridden = XHSRegistrationPipeline._resolve_post_register_persona_timeout_seconds(
            {"persona_timeout_seconds": 12},
            200.0,
        )
        invalid = XHSRegistrationPipeline._resolve_post_register_persona_timeout_seconds(
            {"persona_timeout_seconds": "bad"},
            200.0,
        )

        self.assertEqual(timeout, 8.0)
        self.assertEqual(overridden, 12.0)
        self.assertEqual(invalid, 8.0)

    async def test_post_register_profile_passes_fast_retry_and_budget_to_script(self):
        pipeline = XHSRegistrationPipeline(db=None)

        async def fake_update_profile_script(**kwargs):
            return {
                "success": True,
                "nickname_applied": kwargs["nickname"],
                "persisted_profile": {
                    "nickname": kwargs["nickname"],
                    "xhs_user_id": "49912967650",
                    "avatar_desc": "头像, 已设置",
                },
                "kwargs": kwargs,
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            avatar_path = Path(tmpdir) / "avatar.jpg"
            avatar_path.write_bytes(b"fake-image")
            pipeline._wait_for_device_ready = mock.AsyncMock(return_value={"success": True})  # type: ignore[method-assign]
            with mock.patch.object(
                pipeline,
                "_run_update_profile_script",
                new=fake_update_profile_script,
            ):
                result = await pipeline._run_post_register_profile_if_enabled(
                    {
                        "host_ip": "192.168.2.106",
                        "adb_port": 30000,
                    },
                    {
                        "post_register_profile": {
                            "enabled": True,
                            "nickname": "阿宁",
                            "avatar_path": str(avatar_path),
                            "skip_avatar": False,
                            "skip_nickname": False,
                            "timeout_seconds": 200,
                        }
                    },
                )

        kwargs = result["update_profile_run"]["kwargs"]
        self.assertEqual(kwargs["full_retry_attempts"], 1)
        self.assertEqual(kwargs["profile_timeout_seconds"], 200.0)

    def test_profile_checkpoint_recovered_timeout_can_be_reused_when_verified(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._checkpoint_state = {
            "stages": {
                "post_register_profile": {
                    "status": "success",
                    "data": {
                        "success": True,
                        "nickname": "小黄",
                        "skip_avatar": False,
                        "skip_nickname": False,
                        "recovered_after_timeout": True,
                        "profile_snapshot_verified": True,
                    },
                }
            }
        }

        stage = pipeline._checkpoint_get_success("post_register_profile")
        self.assertIsNotNone(stage)
        data = dict(stage.get("data") or {})
        recovered_timeout_verified = bool(data.get("recovered_after_timeout")) and (
            bool(data.get("profile_snapshot_verified"))
            or bool(data.get("recovered_from_script_result"))
            or bool(data.get("profile_steps_confirmed"))
        )

        self.assertTrue(recovered_timeout_verified)
        self.assertTrue(pipeline._profile_checkpoint_matches(data, {"nickname": "小黄"}))

    async def test_profile_retry_restores_failed_profile_backup_first(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._log = mock.AsyncMock()  # type: ignore[method-assign]
        pipeline._stage = mock.AsyncMock()  # type: ignore[method-assign]

        with tempfile.TemporaryDirectory() as tmpdir:
            archive_path = Path(tmpdir) / "保号备份.tar.gz"
            manifest_path = Path(tmpdir) / "保号备份.manifest.json"
            archive_path.write_bytes(b"backup")
            manifest_path.write_text("{}", encoding="utf-8")
            pipeline._checkpoint_state = {
                "stages": {
                    "post_register_backup": {
                        "status": "success",
                        "data": {
                            "success": True,
                            "after_profile_update": True,
                            "profile_success_before_backup": False,
                            "archive_local_path": str(archive_path),
                            "manifest_local_path": str(manifest_path),
                            "strict_clone": True,
                        },
                    }
                }
            }

            runtime = SimpleNamespace(cloud_name="xhs-regbackup-slot2")
            with mock.patch.object(
                xhs_registration_pipeline_module.XHSAppBackupRestoreService,
                "resolve_cloud_runtime",
                return_value=runtime,
            ) as resolve_runtime, mock.patch.object(
                xhs_registration_pipeline_module.XHSAppBackupRestoreService,
                "restore_xhs_app_data",
                return_value={"success": True},
            ) as restore_data:
                result = await pipeline._restore_failed_profile_backup_before_profile_retry(
                    {
                        "device_name": "xhs-regbackup-slot2",
                        "cloud": {"name": "xhs-regbackup-slot2"},
                    },
                    {},
                )

        self.assertTrue(result["success"])
        resolve_runtime.assert_called_once()
        restore_data.assert_called_once()
        restore_kwargs = restore_data.call_args.kwargs
        self.assertTrue(restore_kwargs["clear_existing"])
        self.assertTrue(restore_kwargs["restart_app"])
        self.assertEqual(restore_kwargs["restore_mode"], "fast-safe")

    async def test_profile_retry_skips_restore_when_backup_is_final_profile_state(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._checkpoint_state = {
            "stages": {
                "post_register_backup": {
                    "status": "success",
                    "data": {
                        "success": True,
                        "after_profile_update": True,
                        "profile_success_before_backup": True,
                        "archive_local_path": "/tmp/final.tar.gz",
                        "manifest_local_path": "/tmp/final.manifest.json",
                    },
                }
            }
        }

        with mock.patch.object(
            xhs_registration_pipeline_module.XHSAppBackupRestoreService,
            "restore_xhs_app_data",
            side_effect=AssertionError("final profile backup should not be restored before retry"),
        ):
            result = await pipeline._restore_failed_profile_backup_before_profile_retry(
                {
                    "device_name": "xhs-regbackup-slot2",
                    "cloud": {"name": "xhs-regbackup-slot2"},
                },
                {},
            )

        self.assertIsNone(result)

    async def test_post_register_profile_skips_preflight_by_default(self):
        events = []

        async def capture_event(event):
            events.append(dict(event))

        pipeline = XHSRegistrationPipeline(db=None, event_callback=capture_event)

        def fail_connect_device(*args, **kwargs):
            raise AssertionError("preflight should not connect before update script by default")

        async def fake_update_profile_script(**kwargs):
            return {
                "success": True,
                "nickname_applied": kwargs["nickname"],
                "persisted_profile": {
                    "nickname": kwargs["nickname"],
                    "xhs_user_id": "49912967650",
                    "avatar_desc": "头像, 已设置",
                },
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            avatar_path = Path(tmpdir) / "avatar.jpg"
            avatar_path.write_bytes(b"fake-image")
            with mock.patch.dict(sys.modules, {
                "xiaohongshu_mobile_common": SimpleNamespace(
                    close_share_new_avatar_prompt=lambda *args, **kwargs: None,
                    connect_device=fail_connect_device,
                    extract_profile_summary=lambda *args, **kwargs: {},
                    start_xiaohongshu=lambda *args, **kwargs: True,
                )
            }), mock.patch.object(
                pipeline,
                "_run_update_profile_script",
                new=fake_update_profile_script,
            ):
                result = await pipeline._run_post_register_profile_if_enabled(
                    {
                        "host_ip": "192.168.2.106",
                        "adb_port": 30000,
                    },
                    {
                        "post_register_profile": {
                            "enabled": True,
                            "nickname": "阿宁",
                            "avatar_path": str(avatar_path),
                            "skip_avatar": False,
                            "skip_nickname": False,
                        }
                    },
                )

        self.assertTrue(result["success"])
        self.assertEqual(result["initial_profile"]["reason"], "precheck_disabled")
        self.assertEqual(result["preflight"]["reason"], "precheck_disabled")
        messages = [item.get("message") for item in events]
        self.assertIn("昵称和头像更新完成", messages)

    def test_register_unlock_guard_uses_common_wake_and_swipe_fallback(self):
        class FakeDevice:
            def __init__(self):
                self.commands = []

            def shell(self, command):
                self.commands.append(command)

        device = FakeDevice()

        with mock.patch.object(xhs_register_module, "common_wake_and_unlock_device", return_value=True) as wake, \
             mock.patch.object(xhs_register_module.time, "sleep", return_value=None):
            xhs_register_module.ensure_device_awake_unlocked(device)

        wake.assert_called_once_with(device, retries=2)
        self.assertIn("wm dismiss-keyguard", device.commands)
        self.assertIn("input swipe 540 2050 540 420 280", device.commands)
        self.assertIn("input keyevent MENU", device.commands)

    def test_register_unlock_guard_no_swipe_keeps_sms_page_stable(self):
        class FakeDevice:
            def __init__(self):
                self.commands = []

            def shell(self, command):
                self.commands.append(command)

        device = FakeDevice()

        with mock.patch.object(xhs_register_module, "common_wake_and_unlock_device", return_value=True) as wake, \
             mock.patch.object(xhs_register_module.time, "sleep", return_value=None):
            xhs_register_module.ensure_device_awake_unlocked(device, no_swipe=True)

        wake.assert_called_once_with(device, retries=2)
        self.assertIn("wm dismiss-keyguard", device.commands)
        self.assertIn("cmd statusbar collapse", device.commands)
        self.assertNotIn("input swipe 540 2050 540 420 280", device.commands)
        self.assertNotIn("input keyevent MENU", device.commands)

    def test_register_unlock_guard_skips_swipe_when_common_unlock_did_nothing(self):
        class FakeDevice:
            def __init__(self):
                self.commands = []

            def shell(self, command):
                self.commands.append(command)

        device = FakeDevice()

        with mock.patch.object(xhs_register_module, "common_wake_and_unlock_device", return_value=False), \
             mock.patch.object(xhs_register_module.time, "sleep", return_value=None):
            xhs_register_module.ensure_device_awake_unlocked(device)

        self.assertIn("wm dismiss-keyguard", device.commands)
        self.assertNotIn("input swipe 540 2050 540 420 280", device.commands)
        self.assertNotIn("input keyevent MENU", device.commands)

    def test_adb_resumed_activity_parses_activity_variants(self):
        samples = [
            (
                "topResumedActivity=ActivityRecord{2d89632 u0 com.xingin.xhs/.index.v2.IndexActivityV2 t240}",
                {"package": "com.xingin.xhs", "activity": ".index.v2.IndexActivityV2"},
            ),
            (
                "ResumedActivity: ActivityRecord{3ebe06f u0 com.xingin.xhs/com.xingin.login.activity.LoginActivity t240}",
                {"package": "com.xingin.xhs", "activity": "com.xingin.login.activity.LoginActivity"},
            ),
            (
                "Resumed: ActivityRecord{a22529d u0 com.android.settings/.FallbackHome t5}",
                {"package": "com.android.settings", "activity": ".FallbackHome"},
            ),
        ]

        for output, expected in samples:
            completed = SimpleNamespace(returncode=0, stdout=output, stderr="")
            with mock.patch.object(xhs_register_module.subprocess, "run", return_value=completed):
                self.assertEqual(xhs_register_module.adb_resumed_activity("serial"), expected)

    def test_safe_app_current_uses_adb_resumed_activity_before_home_recovery(self):
        class FakeDevice:
            serial = "192.168.2.106:30000"

            def __init__(self):
                self.pressed = []

            def app_current(self):
                raise RuntimeError("Couldn't get focused app")

            def press(self, key):
                self.pressed.append(key)

        device = FakeDevice()

        with mock.patch.object(xhs_register_module, "adb_device_online", return_value=True), \
             mock.patch.object(
                 xhs_register_module,
                 "adb_resumed_activity",
                 return_value={"package": "com.xingin.xhs", "activity": ".index.v2.IndexActivityV2"},
             ):
            current = xhs_register_module.safe_app_current(device)

        self.assertEqual(current["package"], "com.xingin.xhs")
        self.assertEqual(device.pressed, [])

    def test_safe_app_current_prefers_adb_when_app_current_returns_launcher(self):
        class FakeDevice:
            serial = "192.168.2.106:30000"

            def app_current(self):
                return {"package": "com.android.launcher3", "activity": ".uioverrides.QuickstepLauncher"}

        with mock.patch.object(xhs_register_module, "adb_device_online", return_value=True), \
             mock.patch.object(
                 xhs_register_module,
                 "adb_resumed_activity",
                 return_value={"package": "com.xingin.xhs", "activity": ".index.v2.IndexActivityV2"},
             ):
            current = xhs_register_module.safe_app_current(FakeDevice())

        self.assertEqual(current["package"], "com.xingin.xhs")
        self.assertEqual(current["activity"], ".index.v2.IndexActivityV2")

    def test_submit_sms_code_wakes_before_entering_code(self):
        events = []

        with mock.patch.object(
            xhs_register_module,
            "ensure_device_awake_unlocked",
            side_effect=lambda _device, **kwargs: events.append(("wake", kwargs)),
        ), mock.patch.object(
            xhs_register_module,
            "set_edit_text",
            side_effect=lambda *_args, **_kwargs: events.append("set_code") or False,
        ):
            result = xhs_register_module.submit_sms_code_and_finalize(object(), "123456")

        self.assertFalse(result["success"])
        self.assertEqual(events, [("wake", {"no_swipe": True}), "set_code"])

    async def test_refresh_pipeline_proxy_excludes_uses_async_reuse_guard(self):
        config = {
            "assign_proxy_before_register": True,
            "exclude_proxy_ips": ["36.212.23.2"],
        }
        with mock.patch(
            "app.services.batch_register_service.XHSProxyReuseGuard.build_excluded_ips",
            new=mock.AsyncMock(return_value=["36.212.23.2", "36.212.23.205"]),
        ) as mocked:
            await self.service._refresh_pipeline_proxy_excludes(
                config,
                device={"id": 6, "cloud_name": "slot-6-cloud"},
            )
        mocked.assert_awaited_once()
        self.assertTrue(config.get("proxy_exclude_historical_used_ips"))
        self.assertEqual(config.get("exclude_proxy_ips"), ["36.212.23.2", "36.212.23.205"])

    def test_external_avatar_discovery_command_is_bounded(self):
        message_command = XHSMessageCenterService._build_external_avatar_discovery_command("/tmp/cache")
        readonly_command = XHSReadonlyScanService.build_external_avatar_discovery_command("/tmp/cache")
        self.assertIn("-maxdepth 4", message_command)
        self.assertIn("head -n 120", message_command)
        self.assertIn("-maxdepth 4", readonly_command)
        self.assertIn("head -n 120", readonly_command)

    async def test_import_android_cloud_disables_expect_continue(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            backup_path = Path(temp_dir) / "demo.tar.gz"
            backup_path.write_bytes(b"demo")
            api = MoyuntengHostAPI("http://192.168.2.125:8000", timeout=20)
            completed = SimpleNamespace(returncode=0, stdout='{"code":0}', stderr="")
            with mock.patch("subprocess.run", return_value=completed) as run_mock:
                await api.import_android_cloud(backup_path, name="demo-cloud", index_num=5, timeout=120)
        command = run_mock.call_args.args[0]
        self.assertIn("--http1.1", command)
        self.assertIn("Expect:", command)
        expect_index = command.index("Expect:")
        self.assertEqual(command[expect_index - 1], "-H")

    def test_registration_proxy_speedtest_follows_redirects(self):
        pipeline = XHSRegistrationPipeline(db=None)
        completed = SimpleNamespace(
            returncode=0,
            stdout="200 0.550000 869413",
            stderr="",
        )
        candidate = {
            "ip": "106.227.81.143",
            "port": 9125,
            "protocol": "socks5",
            "username": "3172200",
            "password": "secret",
        }

        with mock.patch("app.services.xhs_registration_pipeline.subprocess.run", return_value=completed) as run_mock:
            result = pipeline._speedtest_proxy_sync(candidate, 8.0)

        command = run_mock.call_args.args[0]
        self.assertIn("-L", command)
        self.assertTrue(result["speedtest_ok"])
        self.assertAlmostEqual(result["best_download_kbps"], 849.0361328125)

    async def test_benfu_proxy_uses_public_ip_when_hostname_node_is_stale(self):
        pipeline = XHSRegistrationPipeline(db=None)
        candidate = {
            "ip": "58.208.171.160",
            "endpoint_host": "stale.proxy.example",
            "port": 9125,
            "protocol": "socks5",
            "username": "3352246",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "苏州",
            "source": "live_exchange",
        }
        tested_endpoints = []

        def fake_speedtest(item, _timeout):
            endpoint = item.get("endpoint_host") or item.get("ip")
            tested_endpoints.append(endpoint)
            if endpoint == "stale.proxy.example":
                return {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.4,
                    "best_download_kbps": 0.357,
                    "speedtest_error": None,
                }
            return {
                "speedtest_ok": True,
                "best_latency_seconds": 1.09,
                "best_download_kbps": 644.0,
                "speedtest_error": None,
            }

        with (
            mock.patch.object(pipeline, "_lookup_ip_location_sync", return_value={}),
            mock.patch.object(pipeline, "_speedtest_proxy_sync", side_effect=fake_speedtest),
            mock.patch.object(pipeline, "_get_proxy_quality_cooldown", new=mock.AsyncMock(return_value={})),
            mock.patch.object(pipeline, "_record_benfuip_line_quality", new=mock.AsyncMock(return_value={})),
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [candidate],
                {
                    "proxy_provider": "benfuip",
                    "proxy_min_download_kbps": 100.0,
                    "proxy_max_latency_seconds": 6.0,
                    "proxy_preferred_min_download_kbps": 500.0,
                    "proxy_speedtest_settle_seconds": 0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_slow_ip_cooldown_seconds": 0,
                },
            )

        self.assertEqual(tested_endpoints, ["stale.proxy.example", "58.208.171.160"])
        self.assertEqual(selected["provider_endpoint_host"], "stale.proxy.example")
        self.assertEqual(selected["endpoint_host"], "58.208.171.160")
        self.assertEqual(selected["best_download_kbps"], 644.0)

    def test_batch_nurture_cli_extracts_flat_config(self):
        name, payload = batch_nurture_cli_module._extract_batch_nurture_payload(
            {
                "name": "batch-demo",
                "account_ids": [67, 68],
                "search_tasks": [{"keyword": "苏州朗云", "target_users": ["苏州朗云"]}],
            }
        )

        self.assertEqual(name, "batch-demo")
        self.assertEqual(payload["account_ids"], [67, 68])
        self.assertEqual(payload["search_tasks"][0]["keyword"], "苏州朗云")

    def test_batch_nurture_cli_extracts_nested_config(self):
        name, payload = batch_nurture_cli_module._extract_batch_nurture_payload(
            {
                "name": "outer-name",
                "batch_nurture": {
                    "name": "inner-name",
                    "account_ids": [67],
                    "search_tasks": [{"keyword": "建发朗云", "target_users": ["建发朗云置业顾问姜雪萍"]}],
                },
            }
        )

        self.assertEqual(name, "inner-name")
        self.assertEqual(payload["account_ids"], [67])
        self.assertEqual(payload["search_tasks"][0]["keyword"], "建发朗云")

    def test_batch_nurture_cli_rejects_legacy_scheduler_shape(self):
        with self.assertRaisesRegex(ValueError, "account_ids \\+ search_tasks"):
            batch_nurture_cli_module._extract_batch_nurture_payload(
                {
                    "slot_bindings": [{"slot": 4, "order_id": 1134193}],
                    "nurture_rules": [{"name": "legacy"}],
                }
            )

    def test_build_pipeline_config_disables_proxy_speedtest_fallback_on_fresh_cloud(self):
        config = self.service._build_pipeline_config(
            batch_id="register_demo",
            device={"id": 1, "target_index": 6},
            base_config={
                "workflow_mode": "fresh_cloud",
                "assign_proxy_before_register": True,
                "proxy_provider": "canghaiip",
                "fresh_cloud": {"target_indexes": [6], "fresh_cloud_mode": "import"},
            },
            account_plan={"target_index": 6, "account_index": 1, "wave_index": 1},
        )
        self.assertFalse(config.get("allow_proxy_fallback_without_speedtest", True))

    def test_build_pipeline_config_disables_proxy_speedtest_fallback_on_existing_devices(self):
        config = self.service._build_pipeline_config(
            batch_id="register_demo",
            device={"id": 1, "target_index": 6},
            base_config={
                "workflow_mode": "existing_devices",
                "assign_proxy_before_register": True,
                "proxy_provider": "canghaiip",
            },
            account_plan={"account_index": 1},
        )
        self.assertFalse(config.get("allow_proxy_fallback_without_speedtest", True))
        self.assertFalse(config.get("resume_enabled", True))

    def test_build_pipeline_config_disables_proxy_speedtest_fallback_without_slot_binding(self):
        config = self.service._build_pipeline_config(
            batch_id="register_demo",
            device={"id": 1},
            base_config={
                "workflow_mode": "existing_devices",
                "assign_proxy_before_register": True,
                "proxy_provider": "canghaiip",
            },
            account_plan={"account_index": 1},
        )
        self.assertFalse(config.get("allow_proxy_fallback_without_speedtest", True))

    def test_extract_target_index_from_device_name_patterns(self):
        self.assertEqual(self.service._extract_target_index({"device_name": "xhs-slot2-20260423-01"}), 2)
        self.assertEqual(self.service._extract_target_index({"device_name": "导入坑位 5 · 第 1 波 · 账号 1"}), 5)
        self.assertEqual(self.service._extract_target_index({"device_name": "xhs-reg-1776994701-5"}), 5)

    def test_apply_proxy_region_strategy_selects_region_and_city(self):
        config = {
            "proxy_target_region": ["江苏省", "浙江省"],
            "proxy_target_city": ["苏州市", "杭州市"],
        }
        with mock.patch("app.services.batch_register_service.random.choice", side_effect=lambda seq: seq[-1]):
            self.service._apply_proxy_region_strategy(config)
        self.assertEqual(config.get("proxy_target_region"), ["浙江省"])
        self.assertEqual(config.get("selected_proxy_region"), "浙江省")
        self.assertEqual(config.get("canghaiip_exchange_area_name"), "浙江省")
        self.assertEqual(config.get("proxy_target_city"), ["杭州市"])
        self.assertEqual(config.get("selected_proxy_city"), "杭州市")
        self.assertTrue(config.get("selected_proxy_city_is_explicit"))
        self.assertEqual(config.get("canghaiip_exchange_prefer_keyword"), "杭州市")
        self.assertFalse(config.get("proxy_city_fallback_to_region", True))

    def test_apply_proxy_region_strategy_auto_picks_city_from_selected_region(self):
        config = {
            "proxy_target_region": ["江苏省", "浙江省", "上海市"],
            "proxy_target_city": [],
        }
        with mock.patch("app.services.batch_register_service.random.choice", side_effect=lambda seq: seq[0]):
            self.service._apply_proxy_region_strategy(config)
        self.assertEqual(config.get("proxy_target_region"), ["江苏省"])
        self.assertEqual(config.get("selected_proxy_region"), "江苏省")
        self.assertEqual(config.get("proxy_target_city"), ["南京市"])
        self.assertEqual(config.get("selected_proxy_city"), "南京市")
        self.assertFalse(config.get("selected_proxy_city_is_explicit"))
        self.assertEqual(config.get("canghaiip_exchange_prefer_keyword"), "南京市")
        self.assertTrue(config.get("proxy_city_fallback_to_region", False))

    def test_apply_proxy_region_strategy_keeps_benfu_region_only_for_city_rotation(self):
        config = {
            "proxy_provider": "benfuip",
            "proxy_target_region": ["江苏省"],
            "proxy_target_city": [],
        }
        choices = []

        def fake_choice(seq):
            choices.append(list(seq))
            return seq[-1]

        with mock.patch("app.services.batch_register_service.random.choice", side_effect=fake_choice):
            self.service._apply_proxy_region_strategy(config)

        self.assertEqual(config.get("proxy_target_region"), ["江苏省"])
        self.assertEqual(config.get("proxy_target_city"), [])
        self.assertNotIn("selected_proxy_city", config)
        self.assertFalse(config.get("selected_proxy_city_is_explicit"))
        self.assertNotIn("benfuip_change_cityid", config)
        self.assertEqual(choices, [])

    def test_apply_proxy_region_strategy_resolves_cityid_for_region_only_legacy_zero(self):
        config = {
            "proxy_provider": "benfuip",
            "proxy_target_region": ["江苏省"],
            "proxy_target_city": [],
            "benfuip_change_cityid": 0,
        }
        with mock.patch(
            "app.services.batch_register_service.random.choice",
            side_effect=lambda seq: "苏州市" if "苏州市" in seq else seq[0],
        ):
            self.service._apply_proxy_region_strategy(config)
        self.assertEqual(config.get("proxy_target_region"), ["江苏省"])
        self.assertFalse(config.get("selected_proxy_city_is_explicit"))
        self.assertEqual(config.get("benfuip_change_cityid"), 0)

    def test_apply_proxy_region_strategy_defaults_to_benfuip_for_region_cityid(self):
        config = {
            "proxy_target_region": ["江苏省"],
            "proxy_target_city": [],
            "benfuip_change_cityid": 0,
        }
        with mock.patch(
            "app.services.batch_register_service.random.choice",
            side_effect=lambda seq: "苏州市" if "苏州市" in seq else seq[0],
        ):
            self.service._apply_proxy_region_strategy(config)
        self.assertEqual(config.get("proxy_target_region"), ["江苏省"])
        self.assertFalse(config.get("selected_proxy_city_is_explicit"))
        self.assertEqual(config.get("benfuip_change_cityid"), 0)

    def test_apply_proxy_region_strategy_overrides_stale_exchange_target(self):
        config = {
            "proxy_target_region": ["江苏省", "浙江省"],
            "proxy_target_city": ["苏州市", "杭州市"],
            "canghaiip_exchange_area_name": "旧地区",
            "canghaiip_exchange_prefer_keyword": "旧城市",
        }
        with mock.patch("app.services.batch_register_service.random.choice", side_effect=lambda seq: seq[-1]):
            self.service._apply_proxy_region_strategy(config)
        self.assertEqual(config.get("canghaiip_exchange_area_name"), "浙江省")
        self.assertEqual(config.get("canghaiip_exchange_prefer_keyword"), "杭州市")

    def test_rank_exchange_candidates_prefers_normalized_city_keyword(self):
        client = CanghaiIPClient(CanghaiAuthConfig(api_base_url="http://127.0.0.1"))
        try:
            ranked = client.rank_exchange_candidates(
                [
                    {"title": "苏州--300M(峰值)", "max": 30, "isp": 1, "nid": 11, "id": 101, "parent_id": 1},
                    {"title": "南京-真实100M", "max": 60, "isp": 1, "nid": 12, "id": 102, "parent_id": 1},
                ],
                prefer_keyword="南京市",
                bandwidth_priority=[300, 200, 100],
            )
        finally:
            client.close()
        self.assertGreaterEqual(len(ranked), 2)
        self.assertEqual(ranked[0].title, "南京-真实100M")

    async def test_select_best_proxy_candidate_without_region_config_does_not_default_to_jiangsu(self):
        pipeline = XHSRegistrationPipeline(db=None)
        candidate = {
            "ip": "36.212.23.205",
            "port": 1080,
            "source": "live_exchange",
            "area_name": "上海市",
            "node_title": "上海--300M(峰值)",
            "provider_region": "上海市",
            "provider_city": "上海市",
        }
        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            return_value={"country": "中国", "regionName": "上海市", "city": "上海市"},
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.6,
                "best_download_kbps": 20.0,
            },
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [candidate],
                {
                    "require_proxy_region_match": True,
                    "proxy_speedtest_settle_seconds": 0,
                    "proxy_same_ip_retest_attempts": 0,
                },
            )
        self.assertEqual(selected.get("ip"), "36.212.23.205")

    async def test_select_best_proxy_candidate_forces_geo_only_for_canghai_strict_region_match(self):
        pipeline = XHSRegistrationPipeline(db=None)
        provider_conflict_fast = {
            "ip": "3.3.3.3",
            "port": 9125,
            "protocol": "socks5",
            "username": "demo",
            "password": "demo",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "青岛",
            "provider_city_label": "青岛",
            "source": "live_exchange",
        }
        geo_ok_slow = {
            "ip": "4.4.4.4",
            "port": 9125,
            "protocol": "socks5",
            "username": "demo",
            "password": "demo",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "苏州",
            "provider_city_label": "苏州",
            "source": "live_exchange",
        }
        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            side_effect=lambda ip: (
                {"country": "中国", "regionName": "山东省", "city": "青岛市"} if ip == "3.3.3.3"
                else {"country": "中国", "regionName": "江苏省", "city": "苏州市"}
            ),
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            side_effect=lambda candidate, timeout: (
                {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.20,
                    "best_download_kbps": 420.0,
                    "speedtest_error": None,
                }
                if candidate["ip"] == "3.3.3.3"
                else {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.45,
                    "best_download_kbps": 180.0,
                    "speedtest_error": None,
                }
            ),
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [provider_conflict_fast, geo_ok_slow],
                {
                    "proxy_provider": "canghaiip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": True,
                    "proxy_city_fallback_to_region": True,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "allow_proxy_fallback_without_speedtest": False,
                    "canghaiip_require_current_region_match": True,
                },
            )
        self.assertEqual(selected["ip"], "4.4.4.4")

    async def test_select_best_proxy_candidate_falls_back_to_region_for_auto_city(self):
        pipeline = XHSRegistrationPipeline(db=None)
        candidate = {
            "ip": "5.5.5.5",
            "port": 9125,
            "protocol": "socks5",
            "username": "demo",
            "password": "demo",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "P南京电信拨号",
            "provider_city_label": "南京",
            "source": "benfuip_list",
        }
        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            return_value={"country": "中国", "regionName": "江苏省", "city": "南京市"},
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.32,
                "best_download_kbps": 260.0,
                "speedtest_error": None,
            },
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [candidate],
                {
                    "proxy_provider": "benfuip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州市"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": False,
                    "proxy_city_fallback_to_region": True,
                    "selected_proxy_city_is_explicit": False,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_slow_ip_cooldown_seconds": 0,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "allow_proxy_fallback_without_speedtest": False,
                },
            )
        self.assertEqual(selected["ip"], "5.5.5.5")

    async def test_select_best_proxy_candidate_keeps_explicit_city_strict(self):
        pipeline = XHSRegistrationPipeline(db=None)
        candidate = {
            "ip": "6.6.6.6",
            "port": 9125,
            "protocol": "socks5",
            "username": "demo",
            "password": "demo",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "P南京电信拨号",
            "provider_city_label": "南京",
            "source": "benfuip_list",
        }
        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            return_value={"country": "中国", "regionName": "江苏省", "city": "南京市"},
        ):
            with self.assertRaisesRegex(RuntimeError, "未找到满足指定地区要求"):
                await pipeline._select_best_proxy_candidate(
                    [candidate],
                    {
                        "proxy_provider": "benfuip",
                        "proxy_target_country": ["中国"],
                        "proxy_target_region": ["江苏省"],
                        "proxy_target_city": ["苏州市"],
                        "require_proxy_region_match": True,
                        "proxy_prefer_city_match": True,
                        "proxy_city_fallback_to_region": True,
                        "selected_proxy_city_is_explicit": True,
                        "proxy_region_match_source": "provider_preferred",
                        "proxy_slow_ip_cooldown_seconds": 0,
                        "proxy_same_ip_retest_attempts": 0,
                        "proxy_speedtest_settle_seconds": 0.0,
                        "allow_proxy_fallback_without_speedtest": False,
                    },
                )

    def test_build_pipeline_config_excludes_only_foreign_historical_proxy_ips(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            checkpoint_dir = Path(tmpdir)
            payloads = [
                {
                    "name": "register_demo-slot-6-device-1-a.json",
                    "data": {
                        "target": {
                            "cloud": {"name": "cloud-a"},
                        },
                        "stages": {
                            "proxy_assignment": {
                                "data": {"ip": "36.212.23.2"},
                            }
                        }
                    },
                },
                {
                    "name": "register_demo-slot-7-device-2-b.json",
                    "data": {
                        "target": {
                            "cloud": {"name": "cloud-b"},
                        },
                        "stages": {
                            "final_result": {
                                "data": {"proxy": {"ip": "36.212.23.97"}},
                            }
                        }
                    },
                },
            ]
            for item in payloads:
                (checkpoint_dir / item["name"]).write_text(json.dumps(item["data"], ensure_ascii=False), encoding="utf-8")
            original_guard_dir = XHSProxyReuseGuard._CHECKPOINT_DIR
            XHSProxyReuseGuard._CHECKPOINT_DIR = checkpoint_dir
            XHSProxyReuseGuard._checkpoint_cache_signature = None
            XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
            try:
                config = self.service._build_pipeline_config(
                    batch_id="register_demo",
                    device={"id": 1, "target_index": 6},
                    base_config={
                        "workflow_mode": "fresh_cloud",
                        "assign_proxy_before_register": True,
                        "proxy_provider": "canghaiip",
                        "proxy_exclude_historical_used_ips": True,
                        "fresh_cloud": {"target_indexes": [6], "fresh_cloud_mode": "import"},
                    },
                    account_plan={"target_index": 6, "account_index": 1, "wave_index": 1},
                )
            finally:
                XHSProxyReuseGuard._CHECKPOINT_DIR = original_guard_dir
                XHSProxyReuseGuard._checkpoint_cache_signature = None
                XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
        self.assertNotIn("36.212.23.2", config.get("exclude_proxy_ips") or [])
        self.assertIn("36.212.23.97", config.get("exclude_proxy_ips") or [])

    async def test_proxy_reuse_guard_allows_same_cloud_but_blocks_foreign_cloud(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            checkpoint_dir = Path(tmpdir)
            payloads = [
                (
                    "register_demo-slot-6-device-11.json",
                    {
                        "target": {"cloud": {"name": "same-cloud"}},
                        "stages": {"proxy_assignment": {"data": {"ip": "36.212.21.11"}}},
                    },
                ),
                (
                    "register_demo-slot-7-device-22.json",
                    {
                        "target": {"cloud": {"name": "other-cloud"}},
                        "stages": {"proxy_assignment": {"data": {"ip": "36.212.22.22"}}},
                    },
                ),
            ]
            for filename, data in payloads:
                (checkpoint_dir / filename).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            original_dir = XHSProxyReuseGuard._CHECKPOINT_DIR
            XHSProxyReuseGuard._CHECKPOINT_DIR = checkpoint_dir
            XHSProxyReuseGuard._checkpoint_cache_signature = None
            XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
            try:
                excluded = await XHSProxyReuseGuard.build_excluded_ips(
                    current_device_id=11,
                    current_cloud_name="same-cloud",
                )
            finally:
                XHSProxyReuseGuard._CHECKPOINT_DIR = original_dir
                XHSProxyReuseGuard._checkpoint_cache_signature = None
                XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
        self.assertNotIn("36.212.21.11", excluded)
        self.assertIn("36.212.22.22", excluded)

    async def test_proxy_reuse_guard_does_not_exclude_previous_proxy_ip_from_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            checkpoint_dir = Path(tmpdir)
            payload = {
                "target": {"cloud": {"name": "other-cloud"}},
                "stages": {
                    "proxy_assignment": {
                        "data": {
                            "ip": "36.212.22.22",
                            "previous_proxy_ip": "220.154.134.223",
                        }
                    }
                },
            }
            (checkpoint_dir / "register_demo-slot-7-device-22.json").write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            original_dir = XHSProxyReuseGuard._CHECKPOINT_DIR
            XHSProxyReuseGuard._CHECKPOINT_DIR = checkpoint_dir
            XHSProxyReuseGuard._checkpoint_cache_signature = None
            XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
            try:
                excluded = await XHSProxyReuseGuard.build_excluded_ips(
                    current_device_id=11,
                    current_cloud_name="target-cloud",
                )
            finally:
                XHSProxyReuseGuard._CHECKPOINT_DIR = original_dir
                XHSProxyReuseGuard._checkpoint_cache_signature = None
                XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
        self.assertIn("36.212.22.22", excluded)
        self.assertNotIn("220.154.134.223", excluded)

    def test_nurture_runtime_host_normalization_keeps_private_host_on_retry(self):
        service = BatchNurtureService(db=None)
        target = {
            "host_ip": "192.168.2.125",
            "source_host_ip": "43.155.218.15",
            "adb_port": 30400,
        }
        with mock.patch.object(
            batch_nurture_service_module,
            "resolve_device_host",
            return_value="43.155.218.15",
        ):
            normalized = service._normalize_runtime_target_host(target, preferred_port=30400)
        self.assertEqual(normalized["host_ip"], "192.168.2.125")
        self.assertEqual(normalized["source_host_ip"], "43.155.218.15")

    def test_proxy_reuse_guard_accepts_private_proxy_fields(self):
        payload = {
            "proxy_ip": "172.16.8.8",
            "previous_proxy_ip": "10.0.0.7",
            "selected_proxy": {
                "ip": "192.168.10.9",
                "previous_proxy_ip": "172.20.1.5",
            },
            "device_ip_address": "192.168.2.125",
            "cloud_runtime_ip": "10.6.157.7",
        }
        proxy_ips = XHSProxyReuseGuard._extract_proxy_ips_from_payload(payload)
        self.assertIn("172.16.8.8", proxy_ips)
        self.assertIn("10.0.0.7", proxy_ips)
        self.assertIn("192.168.10.9", proxy_ips)
        self.assertIn("172.20.1.5", proxy_ips)
        self.assertNotIn("192.168.2.125", proxy_ips)
        self.assertNotIn("10.6.157.7", proxy_ips)

    def test_build_pipeline_config_excludes_private_foreign_proxy_ips(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            checkpoint_dir = Path(tmpdir)
            payloads = [
                {
                    "name": "register_demo-slot-6-device-1-a.json",
                    "data": {
                        "target": {"cloud": {"name": "cloud-a"}},
                        "stages": {
                            "proxy_assignment": {
                                "data": {"ip": "172.16.10.10"},
                            }
                        },
                    },
                },
                {
                    "name": "register_demo-slot-7-device-2-b.json",
                    "data": {
                        "target": {"cloud": {"name": "cloud-b"}},
                        "stages": {
                            "proxy_assignment": {
                                "data": {"ip": "10.8.8.8"},
                            }
                        },
                    },
                },
            ]
            for item in payloads:
                (checkpoint_dir / item["name"]).write_text(json.dumps(item["data"], ensure_ascii=False), encoding="utf-8")
            original_guard_dir = XHSProxyReuseGuard._CHECKPOINT_DIR
            XHSProxyReuseGuard._CHECKPOINT_DIR = checkpoint_dir
            XHSProxyReuseGuard._checkpoint_cache_signature = None
            XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
            try:
                config = self.service._build_pipeline_config(
                    batch_id="register_demo",
                    device={"id": 1, "target_index": 6},
                    base_config={
                        "workflow_mode": "fresh_cloud",
                        "assign_proxy_before_register": True,
                        "proxy_provider": "canghaiip",
                        "fresh_cloud": {"target_indexes": [6], "fresh_cloud_mode": "import"},
                    },
                    account_plan={"target_index": 6, "account_index": 1, "wave_index": 1},
                )
            finally:
                XHSProxyReuseGuard._CHECKPOINT_DIR = original_guard_dir
                XHSProxyReuseGuard._checkpoint_cache_signature = None
                XHSProxyReuseGuard._checkpoint_cache_owner_map = {}
        self.assertNotIn("172.16.10.10", config.get("exclude_proxy_ips") or [])
        self.assertIn("10.8.8.8", config.get("exclude_proxy_ips") or [])

    def test_classify_proxy_speedtest_failure_stops_auto_retry(self):
        classification = self.service._classify_failure(
            error="代理连续尝试失败，已停止继续注册: 代理测速全部失败: 36.212.23.203:1040 测速失败",
            stage="设置代理",
        )
        self.assertEqual(classification.get("category"), "proxy_validation")
        self.assertFalse(classification.get("retryable"))
        self.assertFalse(classification.get("restart_cloud"))

    def test_device_offline_recovery_reconnects_without_repreparing_slot(self):
        classification = self.service._classify_failure(
            error="device offline",
            stage="开始执行注册脚本",
        )
        self.assertEqual(classification.get("category"), "device_offline")
        self.assertTrue(classification.get("retryable"))
        self.assertTrue(classification.get("reconnect_only"))
        self.assertFalse(classification.get("reset_app"))
        self.assertFalse(classification.get("restart_cloud"))

        pipeline_config = {
            "resume_enabled": True,
            "assign_proxy_before_register": True,
            "reset_app_before_register": True,
            "preclear_existing_device_before_prepare": True,
            "reset_app_without_switch": True,
            "reset_app_after_switch_model": True,
            "one_click_new_device_before_register": True,
            "single_switch_model_on_existing_device": True,
            "switch_model_after_prepare": True,
            "switch_model_before_one_click_on_existing_device": True,
            "switch_model_after_one_click_on_existing_device": True,
        }
        disabled = self.service._apply_reconnect_only_retry_config(pipeline_config)

        self.assertIn("one_click_new_device", disabled)
        self.assertIn("proxy_assignment", disabled)
        self.assertTrue(pipeline_config.get("resume_enabled"))
        self.assertTrue(pipeline_config.get("_resume_after_device_reconnect"))
        self.assertTrue(pipeline_config.get("skip_switch_model_on_existing_device"))
        self.assertFalse(pipeline_config.get("assign_proxy_before_register"))
        self.assertFalse(pipeline_config.get("one_click_new_device_before_register"))
        self.assertFalse(pipeline_config.get("reset_app_without_switch"))
        self.assertFalse(pipeline_config.get("switch_model_before_one_click_on_existing_device"))

    async def test_device_offline_auto_recovery_only_waits_for_reconnect(self):
        calls = []

        class FakeHostAPI:
            base_url = "http://192.168.2.106:8000"

            async def restart_android_cloud(self, cloud_name):
                calls.append(("restart", cloud_name))

        class FakePipeline:
            host_api = FakeHostAPI()
            _active_host_ip = "192.168.2.106"

            async def _log(self, *args, **kwargs):
                calls.append(("log", args[0] if args else ""))

            async def _wait_for_device_ready(self, *args, **kwargs):
                calls.append(("wait_ready", kwargs))
                return {"success": True}

            def _preclear_xhs_data_sync(self, target):
                calls.append(("preclear", target))

            def _reset_foreground_noise_sync(self, target):
                calls.append(("reset_noise", target))

        self.service._append_task_step_log = mock.AsyncMock()  # type: ignore[method-assign]
        self.service._update_task_progress = mock.AsyncMock()  # type: ignore[method-assign]

        with mock.patch.object(batch_register_service_module, "push_task_progress_update", new=mock.AsyncMock()), \
             mock.patch.object(batch_register_service_module, "is_registered_cloud", return_value=False):
            result = await self.service._perform_auto_recovery(
                batch_id="batch",
                device_id=1,
                device_name="xhs-regbackup-slot3",
                pipeline=FakePipeline(),
                target={
                    "device_name": "xhs-regbackup-slot3",
                    "runtime_ip": "10.0.0.3",
                },
                pipeline_config={"website_backup_slot_register": True},
                progress=60,
                attempt_index=1,
                max_attempts=2,
                classification={
                    "category": "device_offline",
                    "reconnect_only": True,
                    "reset_app": False,
                    "restart_cloud": False,
                },
            )

        self.assertTrue(result["success"])
        self.assertTrue(result.get("reconnect_only"))
        self.assertIn("reconnect_device", result.get("actions") or [])
        self.assertFalse(any(item[0] == "restart" for item in calls))
        self.assertFalse(any(item[0] == "preclear" for item in calls))
        wait_ready_calls = [item for item in calls if item[0] == "wait_ready"]
        self.assertTrue(wait_ready_calls)
        self.assertTrue(all(call[1].get("allow_restart") is False for call in wait_ready_calls))

    async def test_new_device_environment_gate_runs_runtime_fix_and_preflight(self):
        pipeline = XHSRegistrationPipeline(db=None)
        calls = []

        def fake_runtime_fix(target):
            calls.append(("fix", target))
            return {"success": True, "serial": "192.168.2.125:30400"}

        def fake_preflight(target, *, require_xhs=True):
            calls.append(("preflight", require_xhs))
            return {"success": True, "ok": True, "checks": []}

        pipeline._run_v3_runtime_fix_once_sync = fake_runtime_fix  # type: ignore[method-assign]
        pipeline._run_android_env_preflight_sync = fake_preflight  # type: ignore[method-assign]

        result = await pipeline._run_new_device_environment_gate(
            {"host_ip": "192.168.2.125", "adb_port": 30400},
            {"new_device_environment_settle_seconds": 0},
            reason="一键新机",
            require_xhs=False,
        )

        self.assertTrue(result["success"])
        self.assertEqual(calls[0][0], "fix")
        self.assertEqual(calls[1], ("preflight", False))

    async def test_new_device_environment_gate_can_defer_strict_preflight(self):
        pipeline = XHSRegistrationPipeline(db=None)
        calls = []

        def fake_runtime_fix(target):
            calls.append(("fix", target))
            return {"success": True, "serial": "192.168.2.125:30400"}

        def fake_preflight(*args, **kwargs):
            raise AssertionError("strict preflight should be deferred")

        pipeline._run_v3_runtime_fix_once_sync = fake_runtime_fix  # type: ignore[method-assign]
        pipeline._run_android_env_preflight_sync = fake_preflight  # type: ignore[method-assign]

        result = await pipeline._run_new_device_environment_gate(
            {"host_ip": "192.168.2.125", "adb_port": 30400},
            {"new_device_environment_settle_seconds": 0},
            reason="一键新机",
            require_xhs=False,
            run_preflight=False,
        )

        self.assertTrue(result["success"])
        self.assertTrue(result["preflight_skipped"])
        self.assertEqual(calls[0][0], "fix")

    async def test_new_device_self_healing_gate_does_not_run_manual_runtime_fix(self):
        pipeline = XHSRegistrationPipeline(db=None)
        calls = []

        def fake_runtime_fix(target):
            raise AssertionError("self-healing image gate must not run manual runtime fix")

        def fake_preflight(target, *, require_xhs=True, require_runtime_fix_embedded=False):
            calls.append(("preflight", require_xhs, require_runtime_fix_embedded))
            return {"success": True, "ok": True, "checks": []}

        pipeline._run_v3_runtime_fix_once_sync = fake_runtime_fix  # type: ignore[method-assign]
        pipeline._run_android_env_preflight_sync = fake_preflight  # type: ignore[method-assign]

        result = await pipeline._run_new_device_environment_gate(
            {"host_ip": "192.168.2.125", "adb_port": 30400},
            {
                "new_device_environment_settle_seconds": 0,
                "require_new_device_self_healing_image": True,
            },
            reason="一键新机",
            require_xhs=False,
        )

        self.assertTrue(result["success"])
        self.assertTrue(result["self_healing_image"])
        self.assertEqual(calls, [("preflight", False, True)])

    async def test_new_device_environment_gate_blocks_required_preflight_failure(self):
        pipeline = XHSRegistrationPipeline(db=None)

        pipeline._run_v3_runtime_fix_once_sync = lambda target: {"success": True}  # type: ignore[method-assign]
        pipeline._run_android_env_preflight_sync = lambda target, require_xhs=True: {  # type: ignore[method-assign]
            "success": False,
            "ok": False,
            "checks": [
                {
                    "name": "critical_xhs_domains_resolve",
                    "ok": False,
                    "required": True,
                    "detail": "modelportrait.xiaohongshu.com unresolved",
                },
                {
                    "name": "xt_qtaguid_stats_available",
                    "ok": False,
                    "required": False,
                    "detail": "missing",
                },
            ],
        }

        with self.assertRaisesRegex(RuntimeError, "critical_xhs_domains_resolve"):
            await pipeline._run_new_device_environment_gate(
                {"host_ip": "192.168.2.125", "adb_port": 30400},
                {"new_device_environment_settle_seconds": 0},
                reason="注册脚本启动前",
            )

    async def test_xhs_post_stage_preflight_stops_runtime_proxy(self):
        pipeline = XHSRegistrationPipeline(db=None)
        fake_client = mock.MagicMock()
        fake_client.query_proxy_status.side_effect = [
            {"status": 1, "data": {"status": 1, "addr": "socks5://10.8.0.1:1080"}},
            {"status": 0, "data": {"status": 0, "addr": ""}},
        ]
        fake_client.stop_proxy.return_value = {"status": 0, "msg": "ok"}

        async def fake_sleep(*args, **kwargs):
            return None

        with mock.patch.object(
            xhs_registration_pipeline_module,
            "MoyuntengV3Client",
            return_value=fake_client,
        ) as client_cls, mock.patch.object(
            xhs_registration_pipeline_module.asyncio,
            "sleep",
            new=fake_sleep,
        ):
            result = await pipeline._stop_runtime_proxy_for_xhs_stage(
                {"host_ip": "192.168.2.125", "api_port": 30001},
                stage_name="publish",
            )

        self.assertTrue(result["success"])
        self.assertTrue(result["stopped"])
        client_cls.assert_called_once_with("192.168.2.125", 30001, timeout=20)
        fake_client.stop_proxy.assert_called_once()
        self.assertEqual(fake_client.query_proxy_status.call_count, 2)
        fake_client.close.assert_called_once()

    async def test_final_model_guard_switches_back_to_configured_model(self):
        pipeline = XHSRegistrationPipeline(db=None)
        calls = []

        pipeline._capture_one_click_identity_snapshot_sync = lambda target: {  # type: ignore[method-assign]
            "success": True,
            "snapshot": {"model": "25113PN0EC"},
        }

        async def fake_switch(target, config, **kwargs):
            calls.append(("switch", kwargs, dict(config)))

        async def fake_gate(target, config, **kwargs):
            calls.append(("gate", kwargs))
            return {"success": True}

        pipeline._switch_model_and_wait = fake_switch  # type: ignore[method-assign]
        pipeline._run_new_device_environment_gate = fake_gate  # type: ignore[method-assign]

        await pipeline._ensure_final_model_after_new_device(
            {"device_name": "xhs-regbackup-slot4"},
            {
                "ensure_final_model_after_new_device": True,
                "final_local_model_after_new_device": "25019PNF3C_16_v24",
            },
        )

        self.assertEqual(calls[0][0], "switch")
        self.assertEqual(calls[0][1]["local_model_override"], "25019PNF3C_16_v24")
        self.assertFalse(calls[0][2]["dynamic_single_switch_model_selection"])
        self.assertEqual(calls[1][0], "gate")

    async def test_final_model_guard_can_preflight_after_identity_refresh(self):
        pipeline = XHSRegistrationPipeline(db=None)
        calls = []

        pipeline._capture_one_click_identity_snapshot_sync = lambda target: {  # type: ignore[method-assign]
            "success": True,
            "snapshot": {"model": "25113PN0EC"},
        }

        async def fake_switch(*args, **kwargs):
            return None

        async def fake_gate(target, config, **kwargs):
            calls.append(kwargs)
            return {"success": True}

        pipeline._switch_model_and_wait = fake_switch  # type: ignore[method-assign]
        pipeline._run_new_device_environment_gate = fake_gate  # type: ignore[method-assign]

        await pipeline._ensure_final_model_after_new_device(
            {"device_name": "xhs-regbackup-slot4"},
            {
                "ensure_final_model_after_new_device": True,
                "final_local_model_after_new_device": "25019PNF3C_16_v24",
                "preflight_after_new_device_identity_refresh": True,
            },
        )

        self.assertTrue(calls[-1]["run_preflight"])

    async def test_final_model_guard_skips_when_already_on_configured_model(self):
        pipeline = XHSRegistrationPipeline(db=None)
        calls = []

        pipeline._capture_one_click_identity_snapshot_sync = lambda target: {  # type: ignore[method-assign]
            "success": True,
            "snapshot": {"model": "25019PNF3C"},
        }
        pipeline._switch_model_and_wait = mock.AsyncMock(side_effect=AssertionError("should not switch"))  # type: ignore[method-assign]
        pipeline._log = mock.AsyncMock(side_effect=lambda message, *args, **kwargs: calls.append(message))  # type: ignore[method-assign]

        await pipeline._ensure_final_model_after_new_device(
            {"device_name": "xhs-regbackup-slot4"},
            {
                "ensure_final_model_after_new_device": True,
                "final_local_model_after_new_device": "25019PNF3C_16_v24",
            },
        )

        self.assertTrue(any("最终机型已符合要求" in message for message in calls))

    def test_one_click_identity_requires_core_fields_but_not_iccid(self):
        pipeline = XHSRegistrationPipeline(db=None)
        before = {
            "imei": "866353019346283",
            "imsi": "460209988440540",
            "iccid": "",
            "android_id": "f081507145cd60a5",
            "serial_number": "XoaXYxdCpgQ4",
        }

        only_imsi = {
            **before,
            "imsi": "460118377005914",
        }
        only_imsi_diff = pipeline._diff_one_click_identity(before, only_imsi)
        self.assertFalse(only_imsi_diff["success"])
        self.assertEqual(only_imsi_diff["required_changed_fields"], ["imsi"])
        self.assertIn("imei", only_imsi_diff["missing_required_fields"])
        self.assertIn("android_id", only_imsi_diff["missing_required_fields"])
        self.assertIn("serial_number", only_imsi_diff["missing_required_fields"])

        core_changed = {
            "imei": "869906073418863",
            "imsi": "460069789888604",
            "iccid": "",
            "android_id": "4cf500e8089c200b",
            "serial_number": "9f7XGnGoguro",
        }
        core_diff = pipeline._diff_one_click_identity(before, core_changed)
        self.assertTrue(core_diff["success"])
        self.assertEqual(
            core_diff["required_changed_fields"],
            ["imei", "android_id", "serial_number", "imsi"],
        )
        self.assertEqual(core_diff["optional_missing_fields"], ["iccid"])

    async def test_live_exchange_speedtest_failure_reuses_same_ip(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)

        async def fake_log(message, level="info"):
            return None

        pipeline._log = fake_log  # type: ignore[method-assign]
        pipeline._lookup_ip_location_sync = lambda ip: {"country": "中国", "regionName": "江苏省", "city": "苏州"}  # type: ignore[method-assign]
        pipeline._speedtest_proxy_sync = lambda candidate, timeout: {  # type: ignore[method-assign]
            "speedtest_ok": False,
            "speedtest_error": "curl rc=28",
        }

        result = await pipeline._select_best_proxy_candidate(
            [
                {
                    "ip": "36.212.23.203",
                    "port": 1040,
                    "username": "demo",
                    "password": "demo",
                    "protocol": "socks5",
                    "source": "live_exchange",
                    "area_name": "江苏省",
                }
            ],
            {
                "proxy_target_region": ["江苏省"],
                "allow_proxy_fallback_without_speedtest": False,
                "proxy_reuse_live_exchange_on_speedtest_failure": True,
                "proxy_speedtest_settle_seconds": 0,
                "proxy_same_ip_retest_attempts": 0,
            },
        )
        self.assertEqual(result.get("ip"), "36.212.23.203")
        self.assertEqual(result.get("source"), "live_exchange")

    async def test_proxy_speedtest_failure_does_not_fallback_by_default(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)

        async def fake_log(message, level="info"):
            return None

        pipeline._log = fake_log  # type: ignore[method-assign]
        pipeline._lookup_ip_location_sync = lambda ip: {"country": "中国", "regionName": "江苏省", "city": "苏州"}  # type: ignore[method-assign]
        pipeline._speedtest_proxy_sync = lambda candidate, timeout: {  # type: ignore[method-assign]
            "speedtest_ok": False,
            "speedtest_error": "curl rc=28",
        }

        with self.assertRaisesRegex(RuntimeError, "代理测速全部失败"):
            await pipeline._select_best_proxy_candidate(
                [
                    {
                        "ip": "36.212.23.203",
                        "port": 1040,
                        "username": "demo",
                        "password": "demo",
                        "protocol": "socks5",
                        "source": "live_exchange",
                        "area_name": "江苏省",
                    }
                ],
                {
                    "proxy_target_region": ["江苏省"],
                    "proxy_speedtest_settle_seconds": 0,
                    "proxy_same_ip_retest_attempts": 0,
                },
            )

    async def test_wait_for_proxy_api_ready_uses_proxy_probe(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)

        with mock.patch.object(
            pipeline,
            "_proxy_api_ready_sync",
            return_value=True,
        ) as proxy_ready, mock.patch.object(
            pipeline,
            "_device_api_ready_sync",
            side_effect=AssertionError("should not use adb readiness for proxy probe"),
        ):
            await pipeline._wait_for_proxy_api_ready(
                {"api_port": 30001, "host_ip": "127.0.0.1"},
                {
                    "proxy_api_ready_timeout_seconds": 1,
                    "proxy_api_ready_check_interval_seconds": 0,
                    "proxy_api_ready_stable_checks": 1,
                    "proxy_api_settle_seconds": 0,
                },
            )
        proxy_ready.assert_called()

    def test_device_api_ready_sync_prefers_resolved_lan_host(self):
        pipeline = XHSRegistrationPipeline(db=None)
        fake_client = mock.MagicMock()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "resolve_device_host",
            return_value="192.168.2.125",
        ) as resolve_host, mock.patch.object(
            xhs_registration_pipeline_module,
            "MoyuntengV3Client",
            return_value=fake_client,
        ) as client_cls:
            ready = pipeline._device_api_ready_sync(
                {"host_ip": "43.155.218.15", "api_port": 30101}
            )
        self.assertTrue(ready)
        resolve_host.assert_called_once_with("43.155.218.15", 30101)
        client_cls.assert_called_once_with("192.168.2.125", 30101, timeout=10)
        fake_client.execute_adb_command.assert_called_once_with("echo ready")

    def test_resolve_device_host_prefers_reachable_lan_over_unreachable_public_default(self):
        with mock.patch.object(endpoint_resolver_module, "get_configured_lan_host_ip", return_value="192.168.2.125"), mock.patch.object(
            endpoint_resolver_module,
            "get_configured_public_host_ip",
            return_value="43.155.218.15",
        ), mock.patch.object(
            endpoint_resolver_module,
            "_is_candidate_reachable",
            side_effect=lambda candidate, **kwargs: candidate.host_ip == "192.168.2.125",
        ):
            resolved = endpoint_resolver_module.resolve_device_host("43.155.218.15", 30601)
        self.assertEqual(resolved, "192.168.2.125")

    def test_resolve_device_host_falls_back_to_reachable_public_when_private_is_unreachable(self):
        with mock.patch.object(endpoint_resolver_module, "get_configured_lan_host_ip", return_value="192.168.2.125"), mock.patch.object(
            endpoint_resolver_module,
            "get_configured_public_host_ip",
            return_value="43.155.218.15",
        ), mock.patch.object(
            endpoint_resolver_module,
            "_is_candidate_reachable",
            side_effect=lambda candidate, **kwargs: candidate.host_ip == "43.155.218.15",
        ):
            resolved = endpoint_resolver_module.resolve_device_host("192.168.2.125", 30601)
        self.assertEqual(resolved, "43.155.218.15")

    def test_resolve_device_host_keeps_explicit_nonconfigured_private_host(self):
        with mock.patch.object(endpoint_resolver_module, "get_configured_lan_host_ip", return_value="192.168.2.125"), mock.patch.object(
            endpoint_resolver_module,
            "get_configured_public_host_ip",
            return_value="43.155.218.15",
        ), mock.patch.object(
            endpoint_resolver_module,
            "get_settings",
        ) as get_settings, mock.patch.object(
            endpoint_resolver_module,
            "_is_candidate_reachable",
        ) as reachable:
            settings = mock.MagicMock()
            settings.MYT_ENDPOINT_PROBE_TIMEOUT_SECONDS = 0.35
            settings.MYT_ENDPOINT_CACHE_TTL_SECONDS = 15
            settings.MYT_ENDPOINT_PREFER_LAN = True
            settings.MYT_HOST_IP = "192.168.2.125"
            get_settings.return_value = settings
            resolved = endpoint_resolver_module.resolve_device_host("192.168.2.156", 30001)
        self.assertEqual(resolved, "192.168.2.156")
        reachable.assert_not_called()

    async def test_apply_proxy_to_device_retries_same_proxy_when_proxy_api_unstable(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        target = {"api_port": 30001, "host_ip": "127.0.0.1"}
        proxy = {
            "ip": "36.212.23.205",
            "port": 1080,
            "username": "demo",
            "password": "demo",
            "protocol": "socks5",
        }
        fake_client = mock.MagicMock()
        fake_client.query_proxy_status.return_value = {"status": 1, "data": {"status": 1}}
        fake_client.set_proxy.return_value = {"status": 1}
        with mock.patch.object(
            pipeline,
            "_wait_for_proxy_api_ready",
            side_effect=[RuntimeError("代理下发前 API 未稳定就绪: api_port=30001 timeout=35.0s"), None],
        ) as wait_ready, mock.patch.object(
            xhs_registration_pipeline_module,
            "MoyuntengV3Client",
            return_value=fake_client,
        ):
            await pipeline._apply_proxy_to_device(
                target,
                proxy,
                {
                    "proxy_apply_attempts": 2,
                    "proxy_apply_retry_delay_seconds": 0,
                    "proxy_warmup_seconds": 0,
                },
            )
        self.assertEqual(wait_ready.await_count, 2)
        self.assertEqual(fake_client.set_proxy.call_count, 1)
        self.assertEqual(fake_client.query_proxy_status.call_count, 1)

    async def test_assign_proxy_retries_when_live_exchange_returns_old_ip(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        selected_proxy = {
            "ip": "36.212.23.205",
            "port": 1080,
            "username": "demo",
            "password": "demo",
        }
        with mock.patch.object(
            pipeline,
            "_collect_canghai_proxy_candidates",
            side_effect=[
                RuntimeError("沧海实时换 IP 失败: 调换后仍返回旧 IP: ['36.212.23.40']"),
                [selected_proxy],
            ],
        ) as collect_candidates, mock.patch.object(
            pipeline,
            "_select_best_proxy_candidate",
            new=mock.AsyncMock(return_value=selected_proxy),
        ) as select_best, mock.patch.object(
            pipeline,
            "_apply_proxy_to_device",
            new=mock.AsyncMock(return_value=None),
        ) as apply_proxy, mock.patch.object(
            pipeline,
            "_log",
            new=mock.AsyncMock(return_value=None),
        ):
            result = await pipeline._assign_proxy_if_needed(
                {"api_port": 30001, "host_ip": "127.0.0.1"},
                {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "canghaiip",
                    "proxy_selection_attempts": 2,
                    "proxy_speedtest_retry_limit": 0,
                    "proxy_retry_only_on_speedtest": True,
                    "proxy_selection_retry_delay_seconds": 0,
                },
            )
        self.assertEqual(result, selected_proxy)
        self.assertEqual(collect_candidates.await_count, 2)
        select_best.assert_awaited_once()
        apply_proxy.assert_awaited_once()

    async def test_assign_proxy_retries_when_candidates_are_not_new_ip(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        selected_proxy = {
            "ip": "36.212.23.205",
            "port": 1080,
            "username": "demo",
            "password": "demo",
        }
        with mock.patch.object(
            pipeline,
            "_collect_canghai_proxy_candidates",
            side_effect=[
                RuntimeError("当前 order 的候选代理都不是新 IP: order_ids=[1134191] exclude=['36.212.23.40']"),
                [selected_proxy],
            ],
        ) as collect_candidates, mock.patch.object(
            pipeline,
            "_select_best_proxy_candidate",
            new=mock.AsyncMock(return_value=selected_proxy),
        ) as select_best, mock.patch.object(
            pipeline,
            "_apply_proxy_to_device",
            new=mock.AsyncMock(return_value=None),
        ) as apply_proxy, mock.patch.object(
            pipeline,
            "_log",
            new=mock.AsyncMock(return_value=None),
        ):
            result = await pipeline._assign_proxy_if_needed(
                {"api_port": 30001, "host_ip": "127.0.0.1"},
                {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "canghaiip",
                    "proxy_selection_attempts": 2,
                    "proxy_speedtest_retry_limit": 0,
                    "proxy_retry_only_on_speedtest": True,
                    "proxy_selection_retry_delay_seconds": 0,
                },
            )
        self.assertEqual(result, selected_proxy)
        self.assertEqual(collect_candidates.await_count, 2)
        select_best.assert_awaited_once()
        apply_proxy.assert_awaited_once()

    async def test_assign_proxy_retries_when_proxy_api_not_ready(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        selected_proxy = {
            "ip": "36.212.23.205",
            "port": 1080,
            "username": "demo",
            "password": "demo",
        }
        with mock.patch.object(
            pipeline,
            "_collect_canghai_proxy_candidates",
            new=mock.AsyncMock(return_value=[selected_proxy]),
        ) as collect_candidates, mock.patch.object(
            pipeline,
            "_select_best_proxy_candidate",
            new=mock.AsyncMock(return_value=selected_proxy),
        ) as select_best, mock.patch.object(
            pipeline,
            "_apply_proxy_to_device",
            new=mock.AsyncMock(
                side_effect=[
                    RuntimeError("代理下发前 API 未稳定就绪: api_port=30001 timeout=35.0s"),
                    None,
                ]
            ),
        ) as apply_proxy, mock.patch.object(
            pipeline,
            "_log",
            new=mock.AsyncMock(return_value=None),
        ):
            result = await pipeline._assign_proxy_if_needed(
                {"api_port": 30001, "host_ip": "127.0.0.1"},
                {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "canghaiip",
                    "proxy_selection_attempts": 2,
                    "proxy_speedtest_retry_limit": 0,
                    "proxy_retry_only_on_speedtest": True,
                    "proxy_selection_retry_delay_seconds": 0,
                },
            )
        self.assertEqual(result, selected_proxy)
        self.assertEqual(collect_candidates.await_count, 2)
        self.assertEqual(select_best.await_count, 2)
        self.assertEqual(apply_proxy.await_count, 2)

    async def test_live_exchange_blocks_order_used_by_other_running_cloud(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)

        class FakeCanghaiClient:
            exchange_called = False

            def get_current_child_proxy(self, order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.40",
                    "port": 1080,
                    "username": "demo",
                    "password": "demo",
                }

            def exchange_for_registration(self, **kwargs):
                self.exchange_called = True
                raise AssertionError("exchange should be blocked before upstream call")

            def close(self):
                return None

        fake_client = FakeCanghaiClient()
        pipeline.host_api.list_android_clouds = mock.AsyncMock(  # type: ignore[method-assign]
            return_value={
                "data": {
                    "list": [
                        {
                            "name": "other-running-cloud",
                            "status": "running",
                            "indexNum": 7,
                            "s5IP": "36.212.23.40",
                            "s5Port": "1080",
                            "s5User": "demo",
                            "s5Password": "demo",
                        }
                    ]
                }
            }
        )
        with mock.patch(
            "app.services.xhs_registration_pipeline.build_canghaiip_client_from_settings",
            return_value=fake_client,
        ), mock.patch.object(pipeline, "_log", new=mock.AsyncMock(return_value=None)):
            with self.assertRaisesRegex(RuntimeError, "仍被运行中的云机占用"):
                await pipeline._collect_live_canghai_proxy_candidates(
                    {
                        "canghaiip_order_ids": [1134191],
                        "canghaiip_exchange_mode": "by_area",
                        "canghaiip_exchange_area_name": "江苏省",
                        "proxy_target_region": ["江苏省"],
                        "_current_cloud_name": "target-cloud",
                        "_current_slot_index": 6,
                        "canghaiip_live_exchange_fallback_to_cache": False,
                    }
                )
        self.assertFalse(fake_client.exchange_called)

    async def test_collect_canghai_candidates_excludes_foreign_running_cloud_ips(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        captured = {}

        class FakeCanghaiClient:
            def get_current_child_proxy(self, order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.40",
                    "port": 1080,
                    "username": "demo",
                    "password": "demo",
                }

            def exchange_for_registration(self, **kwargs):
                captured["exclude_proxy_ips"] = list(kwargs.get("exclude_proxy_ips") or [])
                return {
                    "attempt": 1,
                    "previous_proxy_ip": "36.212.23.40",
                    "proxies": [
                        {
                            "ip": "36.212.88.88",
                            "port": 1080,
                            "username": "demo",
                            "password": "demo",
                            "area_name": "江苏省",
                        }
                    ],
                }

            def close(self):
                return None

        pipeline.host_api.list_android_clouds = mock.AsyncMock(  # type: ignore[method-assign]
            return_value={
                "data": {
                    "list": [
                        {
                            "name": "target-cloud",
                            "status": "running",
                            "indexNum": 6,
                            "s5IP": "36.212.23.40",
                            "s5Port": "1080",
                            "s5User": "demo",
                            "s5Password": "demo",
                        },
                        {
                            "name": "other-running-cloud",
                            "status": "running",
                            "indexNum": 7,
                            "s5IP": "36.212.66.66",
                            "s5Port": "1081",
                            "s5User": "other",
                            "s5Password": "other",
                        },
                    ]
                }
            }
        )
        with mock.patch(
            "app.services.xhs_registration_pipeline.build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            return_value={"country": "中国", "regionName": "江苏省", "city": "苏州市"},
        ), mock.patch.object(pipeline, "_log", new=mock.AsyncMock(return_value=None)):
            candidates = await pipeline._collect_canghai_proxy_candidates(
                {
                    "canghaiip_live_exchange": True,
                    "canghaiip_order_ids": [1134191],
                    "canghaiip_exchange_mode": "by_area",
                    "canghaiip_exchange_area_name": "江苏省",
                    "proxy_target_region": ["江苏省"],
                    "_current_cloud_name": "target-cloud",
                    "_current_slot_index": 6,
                    "require_new_proxy_ip": True,
                }
            )
        self.assertEqual(candidates[0].get("ip"), "36.212.88.88")
        self.assertIn("36.212.66.66", captured.get("exclude_proxy_ips") or [])
        self.assertNotIn("36.212.23.40", captured.get("exclude_proxy_ips") or [])

    async def test_collect_live_canghai_candidates_rejects_geo_mismatch(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)

        class FakeCanghaiClient:
            def get_current_child_proxy(self, order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.40",
                    "port": 1080,
                    "username": "demo",
                    "password": "demo",
                }

            def exchange_for_registration(self, **kwargs):
                return {
                    "attempt": 1,
                    "previous_proxy_ip": "36.212.23.40",
                    "proxies": [
                        {
                            "ip": "36.212.88.88",
                            "port": 1080,
                            "username": "demo",
                            "password": "demo",
                            "area_name": "江苏省",
                            "city": "青岛",
                        }
                    ],
                }

            def close(self):
                return None

        with mock.patch(
            "app.services.xhs_registration_pipeline.build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            return_value={"country": "中国", "regionName": "山东省", "city": "青岛市"},
        ), mock.patch.object(
            pipeline,
            "_log",
            new=mock.AsyncMock(return_value=None),
        ):
            with self.assertRaisesRegex(RuntimeError, "未命中指定地区"):
                await pipeline._collect_live_canghai_proxy_candidates(
                    {
                        "canghaiip_live_exchange": True,
                        "canghaiip_order_ids": [1134191],
                        "canghaiip_exchange_mode": "by_area",
                        "canghaiip_exchange_area_name": "江苏省",
                        "proxy_target_country": ["中国"],
                        "proxy_target_region": ["江苏省"],
                        "proxy_target_city": ["苏州市"],
                        "require_proxy_region_match": True,
                        "proxy_region_match_source": "provider_preferred",
                        "canghaiip_require_current_region_match": True,
                    }
                )

    def test_registration_pipeline_infers_traceback_error_from_script_output(self):
        pipeline = XHSRegistrationPipeline(db=None)
        error = pipeline._infer_script_error_from_output(
            [
                "[15:38:09] === 小红书注册（恢复版 optimized） ===",
                "Traceback (most recent call last):",
                "RuntimeError: uiautomator2 未安装或不可用: No module named 'uiautomator2'",
            ],
            1,
        )
        self.assertIn("uiautomator2", error)

    def test_publish_checkpoint_get_link_can_resume_publish_submission(self):
        pipeline = XHSRegistrationPipeline(db=None)
        payload = {
            "mode": "publish",
            "title": "测试标题",
            "body": "正文",
            "topics": ["江苏"],
            "images": ["/tmp/1.jpg"],
        }
        pipeline._checkpoint_state = {
            "version": 1,
            "stages": {
                "post_register_publish": {
                    "status": "submitted",
                    "data": {
                        "requested_payload": {
                            "mode": "publish",
                            "title": "测试标题",
                            "body": "正文",
                            "topics": ["江苏"],
                            "images": ["/tmp/1.jpg"],
                        }
                    },
                }
            },
        }
        self.assertIsNotNone(pipeline._checkpoint_get_incomplete_publish_attempt(payload))


    def test_publish_defaults_use_camera_staged_album(self):
        defaults = AccountOpsPublishDefaults()
        self.assertEqual(defaults.remote_album_dir, DEFAULT_PUBLISH_REMOTE_ALBUM_DIR)
        self.assertEqual(defaults.album_name, DEFAULT_PUBLISH_ALBUM_NAME)

        batch_defaults = BatchPublishPlan()
        self.assertEqual(batch_defaults.remote_album_dir, DEFAULT_PUBLISH_REMOTE_ALBUM_DIR)
        self.assertEqual(batch_defaults.album_name, DEFAULT_PUBLISH_ALBUM_NAME)

        payload = XHSRegistrationPipeline._resolve_post_register_publish_payload({
            "post_register_publish": {"enabled": True, "title": "标题"}
        })
        self.assertEqual(payload["remote_album_dir"], DEFAULT_PUBLISH_REMOTE_ALBUM_DIR)
        self.assertEqual(payload["album_name"], DEFAULT_PUBLISH_ALBUM_NAME)

    def test_publish_body_strips_repeated_title_before_runner(self):
        resolved = BatchPublishService._resolve_effective_publish_plan({
            "defaults": {
                "publish": {
                    "enabled": True,
                    "combined_text": "标题: 周末楼下喝咖啡\n周末楼下喝咖啡\n正文第一句\n#苏州朗云",
                    "body": "周末楼下喝咖啡\n正文第一句",
                }
            }
        }, account_id=1)
        self.assertEqual(resolved["title"], "周末楼下喝咖啡")
        self.assertEqual(resolved["body"], "正文第一句")

        payload = XHSRegistrationPipeline._resolve_post_register_publish_payload({
            "post_register_publish": {
                "enabled": True,
                "title": "周末楼下喝咖啡",
                "body": "周末楼下喝咖啡\n正文第一句",
            }
        })
        self.assertEqual(payload["body"], "正文第一句")

    async def test_account_ops_batch_publish_materializes_message_asset_urls(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            run_logs = Path(temp_dir) / "run-logs"
            asset = run_logs / "account-ops-assets" / "note-image" / "unit.jpg"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"image")

            request = AccountOpsPublishBatchRequest(
                account_ids=[1],
                defaults={
                    "publish": {
                        "enabled": True,
                        "title": "默认标题",
                        "cover_image": "http://127.0.0.1:8000/message-assets/account-ops-assets/note-image/unit.jpg",
                        "images": ["/message-assets/account-ops-assets/note-image/unit.jpg"],
                    },
                    "nurture": {"enabled": False},
                },
                overrides=[
                    {
                        "account_id": 1,
                        "publish": {
                            "enabled": True,
                            "title": "账号标题",
                            "images": ["/message-assets/account-ops-assets/note-image/unit.jpg"],
                        },
                    }
                ],
            )
            config = account_ops_module._flatten_publish_config(request)
            with mock.patch.object(account_ops_module, "RUN_LOGS_DIR", run_logs):
                materialized = await account_ops_module._materialize_publish_batch_assets(config)

        publish_defaults = materialized["defaults"]["publish"]
        publish_override = materialized["overrides"][0]["publish"]
        self.assertEqual(publish_defaults["cover_image"], str(asset.resolve()))
        self.assertEqual(publish_defaults["images"], [])
        self.assertEqual(publish_override["cover_image"], str(asset.resolve()))
        self.assertEqual(publish_override["images"], [])

    def test_account_ops_publish_blocks_localhost_remote_image_urls(self):
        with self.assertRaisesRegex(RuntimeError, "本机或内网"):
            account_ops_module._materialize_publish_asset_sync(
                "http://127.0.0.1:8000/internal.jpg",
                kind="account-ops-batch-publish",
                fallback_name="unit",
            )

    def test_account_ops_publish_blocks_non_asset_run_logs_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            run_logs = Path(temp_dir) / "run-logs"
            secret = run_logs / "settings" / "register_captcha_ai.json"
            secret.parent.mkdir(parents=True)
            secret.write_text("{}", encoding="utf-8")
            with mock.patch.object(account_ops_module, "RUN_LOGS_DIR", run_logs):
                with self.assertRaisesRegex(RuntimeError, "允许的上传目录"):
                    account_ops_module._materialize_publish_asset_sync(
                        "/message-assets/settings/register_captcha_ai.json",
                        kind="account-ops-batch-publish",
                        fallback_name="unit",
                    )

    def test_batch_publish_requires_image_for_publish_mode(self):
        plan = BatchPublishService._resolve_effective_publish_plan({
            "defaults": {
                "publish": {
                    "enabled": True,
                    "mode": "publish",
                    "title": "测试标题",
                    "body": "正文",
                }
            }
        }, account_id=1)

        self.assertIn("至少提供一张图片", BatchPublishService._validate_publish_plan_ready(plan))

    def test_batch_publish_requires_existing_image_path(self):
        plan = BatchPublishService._resolve_effective_publish_plan({
            "defaults": {
                "publish": {
                    "enabled": True,
                    "mode": "publish",
                    "title": "测试标题",
                    "body": "正文",
                    "images": ["/tmp/codex-not-existing-publish-image.jpg"],
                }
            }
        }, account_id=1)

        self.assertIn("图片不存在", BatchPublishService._validate_publish_plan_ready(plan))

    async def test_batch_publish_requires_note_link_for_publish_success(self):
        class FakeDB:
            async def commit(self):
                return None

            async def rollback(self):
                return None

        service = BatchPublishService(db=FakeDB())
        seen_updates = []

        async def fake_noop(*args, **kwargs):
            return None

        async def fake_update_progress(batch_id, account_id, status, progress, message):
            seen_updates.append((status, progress, message))
            service._account_progress_cache[(batch_id, int(account_id))] = int(progress)

        async def fake_run_note_publish(runtime, *, options, line_callback=None):
            return {"success": True}

        target = {
            "account_id": 1,
            "account_name": "测试账号",
            "device_id": 11,
            "slot_index": 1,
            "cloud_name": "xhs-regbackup-slot1",
            "host_ip": "192.168.2.125",
            "adb_port": 30000,
            "api_port": 30001,
        }
        config = {
            "defaults": {
                "publish": {
                    "enabled": True,
                    "mode": "publish",
                    "title": "测试标题",
                    "images": [__file__],
                }
            }
        }

        with mock.patch.object(service, "_update_task_progress", new=fake_update_progress), \
             mock.patch.object(service, "_append_task_log", new=fake_noop), \
             mock.patch.object(service, "_ensure_target_cloud_running", new=mock.AsyncMock(return_value=target)), \
             mock.patch.object(service, "_touch_account_after_success", new=fake_noop), \
             mock.patch.object(service, "_upsert_publish_dispatch_record", new=fake_noop), \
             mock.patch.object(batch_publish_service_module, "push_task_progress_update", new=fake_noop), \
             mock.patch.object(batch_publish_service_module, "run_note_publish", new=fake_run_note_publish):
            await service._execute_single_publish("publish_unit", target, config)

        self.assertEqual(seen_updates[-1][0], "failed")
        self.assertIn("未返回笔记链接", seen_updates[-1][2])

    async def test_post_register_publish_resume_uses_get_link_only(self):
        pipeline = XHSRegistrationPipeline(db=None)
        pipeline._checkpoint_path = Path(tempfile.mkdtemp()) / "checkpoint.json"
        pipeline._checkpoint_state = {
            "version": 1,
            "stages": {
                "post_register_publish": {
                    "status": "submitted",
                    "data": {
                        "requested_payload": {
                            "mode": "publish",
                            "title": "测试标题",
                            "body": "正文",
                            "topics": [],
                            "images": [],
                        }
                    },
                }
            },
        }
        seen = {}

        async def fake_preflight(*args, **kwargs):
            return {"surface_ready": True}

        async def fake_run_note_publish(runtime, *, options, line_callback=None):
            seen["mode"] = options.mode
            seen["environment_gate"] = options.environment_gate
            return {"success": True, "note_link": "http://xhslink.com/o/unit"}

        target = {"host_ip": "192.168.2.125", "adb_port": 30000, "api_port": 30001}
        with mock.patch.object(pipeline, "_run_xhs_post_stage_preflight", new=fake_preflight), \
             mock.patch.object(xhs_registration_pipeline_module.xhs_note_publish_runner, "run_note_publish", new=fake_run_note_publish):
            result = await pipeline._run_post_register_publish_if_enabled(
                target,
                {
                    "post_register_publish": {
                        "enabled": True,
                        "mode": "publish",
                        "title": "测试标题",
                        "body": "正文",
                        "wait_after_register_seconds": 0,
                    }
                },
            )
        self.assertTrue(result["success"])
        self.assertEqual(seen["mode"], "get-link")
        self.assertTrue(seen["environment_gate"])
        self.assertTrue(result.get("recovered_after_publish_submit"))

    async def test_post_register_publish_keeps_runner_environment_gate_enabled(self):
        pipeline = XHSRegistrationPipeline(db=None)
        seen = {}

        async def fake_preflight(*args, **kwargs):
            return {"surface_ready": True}

        async def fake_run_note_publish(runtime, *, options, line_callback=None):
            seen["environment_gate"] = options.environment_gate
            seen["environment_settle_seconds"] = options.environment_settle_seconds
            return {"success": True, "note_link": "http://xhslink.com/o/unit"}

        target = {"host_ip": "192.168.2.125", "adb_port": 30000, "api_port": 30001}
        with mock.patch.object(pipeline, "_run_xhs_post_stage_preflight", new=fake_preflight), \
             mock.patch.object(xhs_registration_pipeline_module.xhs_note_publish_runner, "run_note_publish", new=fake_run_note_publish):
            result = await pipeline._run_post_register_publish_if_enabled(
                target,
                {
                    "post_register_publish": {
                        "enabled": True,
                        "mode": "publish",
                        "title": "测试标题",
                        "body": "正文",
                        "images": [__file__],
                        "wait_after_register_seconds": 0,
                        "environment_settle_seconds": 0,
                    }
                },
            )

        self.assertTrue(result["success"])
        self.assertTrue(seen["environment_gate"])
        self.assertEqual(seen["environment_settle_seconds"], 0.0)

    async def test_post_register_publish_requires_note_link_for_success(self):
        pipeline = XHSRegistrationPipeline(db=None)

        async def fake_preflight(*args, **kwargs):
            return {"surface_ready": True}

        async def fake_run_note_publish(runtime, *, options, line_callback=None):
            return {"success": True}

        target = {"host_ip": "192.168.2.125", "adb_port": 30000, "api_port": 30001}
        with mock.patch.object(pipeline, "_run_xhs_post_stage_preflight", new=fake_preflight), \
             mock.patch.object(xhs_registration_pipeline_module.xhs_note_publish_runner, "run_note_publish", new=fake_run_note_publish):
            result = await pipeline._run_post_register_publish_if_enabled(
                target,
                {
                    "post_register_publish": {
                        "enabled": True,
                        "mode": "publish",
                        "title": "测试标题",
                        "body": "正文",
                        "images": [__file__],
                        "wait_after_register_seconds": 0,
                    }
                },
            )

        self.assertFalse(result["success"])
        self.assertIn("未返回笔记链接", result["error"])

    async def test_post_register_publish_requires_image_for_publish_mode(self):
        pipeline = XHSRegistrationPipeline(db=None)

        async def fake_preflight(*args, **kwargs):
            raise AssertionError("asset validation should happen before publish preflight")

        target = {"host_ip": "192.168.2.125", "adb_port": 30000, "api_port": 30001}
        with mock.patch.object(pipeline, "_run_xhs_post_stage_preflight", new=fake_preflight):
            result = await pipeline._run_post_register_publish_if_enabled(
                target,
                {
                    "post_register_publish": {
                        "enabled": True,
                        "mode": "publish",
                        "title": "测试标题",
                        "body": "正文",
                        "wait_after_register_seconds": 0,
                    }
                },
            )

        self.assertFalse(result["success"])
        self.assertIn("至少提供一张图片", result["error"])

    async def test_post_register_publish_requires_existing_image_path(self):
        pipeline = XHSRegistrationPipeline(db=None)

        async def fake_preflight(*args, **kwargs):
            raise AssertionError("asset validation should happen before publish preflight")

        target = {"host_ip": "192.168.2.125", "adb_port": 30000, "api_port": 30001}
        with mock.patch.object(pipeline, "_run_xhs_post_stage_preflight", new=fake_preflight):
            result = await pipeline._run_post_register_publish_if_enabled(
                target,
                {
                    "post_register_publish": {
                        "enabled": True,
                        "mode": "publish",
                        "title": "测试标题",
                        "body": "正文",
                        "images": ["/tmp/codex-not-existing-register-publish-image.jpg"],
                        "wait_after_register_seconds": 0,
                    }
                },
            )

        self.assertFalse(result["success"])
        self.assertIn("图片不存在", result["error"])


class SchedulerOptimizationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scheduler = XHSBatchScheduler(
            {
                "name": "unit-test",
                "total_jobs": 1,
                "slot_bindings": [{"slot": 6, "order_id": 1134195, "name": "slot6"}],
                "pipeline": {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "canghaiip",
                    "use_fresh_cloud": True,
                    "jshook_command": f"python3 {PROJECT_ROOT / 'jshook.py'}",
                    "template_backup_file": str(PROJECT_ROOT / "tmp-backups" / "xhsBEIFEN1.5-2026040716-Cb09a3.tar.gz"),
                },
                "scheduler": {
                    "max_job_attempts": 2,
                    "order_cooldown_failure_threshold": 1,
                    "order_cooldown_seconds": 60,
                },
            },
            config_path=PROJECT_ROOT / "configs" / "xhs_batch_scheduler_jiangsu_slots12_batch2.json",
        )

    async def asyncTearDown(self):
        await self.scheduler.host_api.close()

    def test_slot_binding_treats_non_positive_order_as_unbound(self):
        binding = SlotBinding.from_dict({"slot": 6, "order_id": 0, "name": "slot6"})
        self.assertIsNone(binding.order_id)

        binding = SlotBinding.from_dict({"slot": 7, "order_id": -1, "name": "slot7"})
        self.assertIsNone(binding.order_id)

    async def test_scheduler_blocks_unbound_slot_when_fixed_proxy_order_is_required(self):
        scheduler = XHSBatchScheduler(
            {
                "name": "unit-unbound-order-test",
                "total_jobs": 1,
                "slot_bindings": [{"slot": 6, "order_id": 0, "name": "slot6"}],
                "pipeline": {
                    "assign_proxy_before_register": True,
                    "proxy_provider": "benfuip",
                    "jshook_command": f"python3 {PROJECT_ROOT / 'jshook.py'}",
                },
            },
            config_path=PROJECT_ROOT / "tmp" / "unit-unbound-order-test.json",
        )
        try:
            binding = scheduler.slot_bindings[0]
            self.assertIsNone(binding.order_id)
            self.assertTrue(scheduler._binding_missing_required_order(binding))
            self.assertEqual(scheduler.order_runtime, {})

            preflight = await scheduler._build_preflight_checks()
            self.assertEqual(preflight["proxy_slots"]["missing_required_order_slots"], [6])
        finally:
            await scheduler.host_api.close()

    async def test_scheduler_build_pipeline_config_disables_proxy_fallback_on_fresh_cloud(self):
        config = await self.scheduler._build_pipeline_config(self.scheduler.slot_bindings[0], self.scheduler.jobs[0])
        self.assertFalse(config.get("allow_proxy_fallback_without_speedtest", True))

    def test_scheduler_should_not_retry_external_resource_exhaustion(self):
        self.assertFalse(self.scheduler._should_retry(self.scheduler.jobs[0], "no_numbers_exhausted"))
        self.assertFalse(self.scheduler._should_retry(self.scheduler.jobs[0], "接码平台当前没有可用手机号"))

    def test_scheduler_should_not_retry_after_publish_submission(self):
        job = self.scheduler.jobs[0]
        job.result = {
            "post_register_publish": {
                "success": False,
                "publish_submission_possible": True,
                "retry_policy": "recover_link_only_no_republish",
                "error": "取链失败",
            }
        }
        self.assertFalse(self.scheduler._should_retry(job, "自动发布失败: 取链失败"))

    def test_scheduler_should_not_retry_submitted_publish_checkpoint(self):
        job = self.scheduler.jobs[0]
        checkpoint = self.scheduler.run_dir / "unit-publish-submitted.json"
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        checkpoint.write_text(
            json.dumps(
                {
                    "stages": {
                        "post_register_publish": {
                            "status": "submitted",
                            "data": {"publish_submission_possible": True},
                        }
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        job.result = {"checkpoint_path": str(checkpoint)}
        self.assertFalse(self.scheduler._should_retry(job, "自动发布失败: 脚本超时"))

    def test_scheduler_order_cooldown_blocks_next_lease(self):
        runtime = self.scheduler.order_runtime[1134195]
        runtime.cooldown_until = now_ts() + 30
        runtime.state = "idle"
        order_id, snapshot = self.scheduler._acquire_order_for_job_locked(
            self.scheduler.slot_bindings[0],
            self.scheduler.jobs[0],
        )
        self.assertIsNone(order_id)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.state, "cooldown")

    def test_scheduler_slot_cooldown_only_for_hard_failures(self):
        self.assertFalse(self.scheduler._should_cooldown_slot_error("captcha_failed_after_3_attempts"))
        self.assertFalse(self.scheduler._should_cooldown_slot_error("account_not_collected_after_login"))
        self.assertTrue(self.scheduler._should_cooldown_slot_error("device offline: 192.168.2.125:30600"))


class NurtureOptimizationTests(unittest.IsolatedAsyncioTestCase):
    def test_nurture_request_defaults_use_single_exchange_attempt(self):
        request = NurtureBatchRequest()
        self.assertTrue(request.follow_author)
        self.assertEqual(request.proxy_provider, "benfuip")
        self.assertEqual(request.benfuip_proxy_type, "socks5")
        self.assertEqual(request.benfuip_ipids, [])
        self.assertFalse(request.benfuip_live_exchange)
        self.assertEqual(request.canghaiip_exchange_attempts, 1)
        self.assertEqual(request.proxy_selection_attempts, 1)
        self.assertEqual(request.proxy_speedtest_retry_limit, 1)
        self.assertTrue(request.proxy_retry_only_on_speedtest)
        self.assertTrue(request.prefer_online_runtime)
        self.assertTrue(request.preserve_online_proxy)
        self.assertEqual(request.device_ready_timeout_seconds, 240)
        self.assertEqual(request.device_ready_stable_checks, 1)
        self.assertFalse(request.prefer_reference_proxy_city_for_restore)
        self.assertFalse(request.allow_proxy_fallback_without_speedtest)
        self.assertEqual(NurtureBatchRequest(duration_minutes=300).duration_minutes, 300)

    def test_target_completion_options_default_to_long_run_safety_cap(self):
        options = BatchNurtureService._build_nurture_options(
            {
                "execution_strategy": "single",
                "search_tasks": [
                    {
                        "keyword": "建发檀府",
                        "target_note_specs": [{"note_id": "note-a"}],
                    }
                ],
                "like": True,
                "collect": True,
            }
        )

        self.assertEqual(options.duration_minutes, 300.0)

    def test_nurture_request_preserves_account_overrides(self):
        request = NurtureBatchRequest(
            account_ids=[1, 2],
            overrides=[
                {
                    "account_id": 2,
                    "nurture": {
                        "enabled": True,
                        "search_tasks": [{"keyword": "建发朗月"}],
                        "browse_entry_mode": "search",
                    },
                }
            ],
        )

        payload = request.model_dump()
        self.assertEqual(payload["overrides"][0]["account_id"], 2)
        self.assertEqual(payload["overrides"][0]["nurture"]["search_tasks"][0]["keyword"], "建发朗月")

    def test_nurture_request_accepts_reference_city_restore_preference(self):
        request = NurtureBatchRequest(prefer_reference_proxy_city_for_restore=True)
        self.assertTrue(request.model_dump()["prefer_reference_proxy_city_for_restore"])

    def test_current_ip_reference_does_not_force_online_account_to_change_proxy(self):
        targets = [
            {
                "account_id": 646,
                "restore_required": False,
                "current_ip": "49.75.57.114",
                "ip_history": [],
            }
        ]
        result = BatchNurtureService._apply_account_proxy_overrides(
            targets,
            {
                "allow_reuse_current_proxy": True,
                "force_new_proxy_ip": False,
                "overrides": [
                    {
                        "account_id": 646,
                        "reference_proxy_ip": "49.75.57.114",
                    }
                ],
            },
        )

        self.assertFalse(result[0]["force_new_proxy_ip"])

    def test_different_reference_ip_keeps_existing_change_proxy_behavior(self):
        targets = [
            {
                "account_id": 646,
                "restore_required": False,
                "current_ip": "49.75.57.114",
                "ip_history": [],
            }
        ]
        result = BatchNurtureService._apply_account_proxy_overrides(
            targets,
            {
                "overrides": [
                    {
                        "account_id": 646,
                        "reference_proxy_ip": "114.218.202.38",
                    }
                ],
            },
        )

        self.assertTrue(result[0]["force_new_proxy_ip"])

    async def test_online_runtime_strictly_preserves_current_proxy_without_reassignment(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        assign_proxy = mock.AsyncMock()
        sync_fingerprint = mock.AsyncMock()
        with mock.patch.object(
            service,
            "_query_runtime_active_proxy",
            new=mock.AsyncMock(return_value={}),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=assign_proxy,
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=sync_fingerprint,
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 646,
                    "device_id": 403,
                    "cloud_name": "xhs-regbackup-slot3",
                    "restore_required": False,
                    "current_ip": "58.208.158.194",
                    "reference_proxy_ip": "58.208.158.194",
                    "proxy_region": "江苏",
                    "proxy_city": "南京",
                    "order_id": 3352246,
                },
                {
                    "cloud_name": "xhs-regbackup-slot3",
                    "host_ip": "192.168.2.125",
                    "api_port": 30201,
                    "adb_port": 30200,
                },
                {
                    "proxy_provider": "benfuip",
                    "prefer_online_runtime": True,
                    "preserve_online_proxy": True,
                    "allow_reuse_current_proxy": True,
                    "force_new_proxy_ip": False,
                },
                batch_id="nurture_online_test",
                account_id=646,
            )

        self.assertEqual(result["ip"], "58.208.158.194")
        self.assertTrue(result["preserved_online_proxy"])
        self.assertEqual(result["source"], "preserved_online_runtime_proxy")
        assign_proxy.assert_not_awaited()
        sync_fingerprint.assert_not_awaited()

    async def test_create_nurture_batch_serializes_duplicate_check_window(self):
        service = BatchNurtureService.__new__(BatchNurtureService)
        active = 0
        max_active = 0

        async def fake_create(_self, account_ids, config, *, created_by="web_ui"):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return {"batch_id": f"batch-{account_ids[0]}", "config": config, "created_by": created_by}

        BatchNurtureService._RESOURCE_LOCKS.pop("batch-create:nurture", None)
        try:
            with mock.patch.object(BatchNurtureService, "_create_batch_task_locked", fake_create):
                results = await asyncio.gather(
                    service.create_batch_task([1], {"x": 1}),
                    service.create_batch_task([2], {"x": 2}),
                )
        finally:
            BatchNurtureService._RESOURCE_LOCKS.pop("batch-create:nurture", None)

        self.assertEqual([item["batch_id"] for item in results], ["batch-1", "batch-2"])
        self.assertEqual(max_active, 1)

    async def test_restore_proxy_falls_back_to_restore_slot_order_when_benfu_reference_order_is_gone(self):
        service = BatchNurtureService.__new__(BatchNurtureService)
        service._append_task_log = mock.AsyncMock()
        service._resolve_benfuip_ipids = mock.AsyncMock(return_value=["3789503", "3352245"])
        target = {
            "account_id": 721,
            "device_id": 400,
            "slot_index": 2,
            "reference_proxy_region": "浙江省",
            "reference_proxy_order_id": 3174302,
            "restore_slot_order_id": 3789503,
            "reference_proxy_ip": "125.122.34.71",
        }

        with mock.patch.object(
            batch_nurture_service_module.XHSAppBackupRestoreService,
            "_assign_restore_proxy_with_registration_flow",
            return_value={
                "status": "success",
                "selected_proxy": {"public_ip": "222.93.163.123"},
            },
        ) as assign_proxy:
            result = await service._prepare_restore_reference_proxy(
                batch_id="nurture_test",
                account_id=721,
                target=target,
                runtime_target={"slot": 2, "cloud_name": "xhs-regbackup-slot2"},
                restore_runtime=object(),
                config={"proxy_provider": "benfuip"},
            )

        binding = assign_proxy.call_args.args[1]
        self.assertEqual(binding["order_id"], 3789503)
        self.assertEqual(binding["source"], "restore_slot_proxy_order")
        self.assertEqual(target["order_id"], 3789503)
        self.assertEqual(result["selected_proxy"]["order_id"], 3789503)

    def test_account_ops_nurture_defaults_use_single_exchange_attempt(self):
        defaults = AccountOpsNurtureDefaults()
        self.assertTrue(defaults.follow_author)
        self.assertEqual(defaults.proxy_provider, "benfuip")
        self.assertEqual(defaults.benfuip_proxy_type, "socks5")
        self.assertEqual(defaults.benfuip_ipids, [])
        self.assertFalse(defaults.benfuip_live_exchange)
        self.assertEqual(defaults.canghaiip_exchange_attempts, 1)
        self.assertEqual(defaults.proxy_selection_attempts, 1)
        self.assertEqual(defaults.proxy_speedtest_retry_limit, 1)
        self.assertTrue(defaults.proxy_retry_only_on_speedtest)
        self.assertEqual(defaults.device_ready_timeout_seconds, 240)
        self.assertEqual(defaults.device_ready_stable_checks, 1)

    def test_batch_summary_prefers_scheduled_region_over_runtime_region(self):
        summary = BatchNurtureService._build_batch_summary(
            {
                "proxy_provider": "benfuip",
                "like": True,
                "collect": True,
                "browse_only": False,
                "search_tasks": [{"keyword": "建发朗云", "target_users": ["顾问A"]}],
            },
            [
                {
                    "slot_index": 2,
                    "proxy_region": "江苏省",
                    "scheduled_region": "浙江省",
                }
            ],
        )
        self.assertIn("省份 浙江省", summary)
        self.assertNotIn("省份 江苏省", summary)

    def test_batch_summary_respects_comment_off_even_with_target_comment_pool(self):
        summary = BatchNurtureService._build_batch_summary(
            {
                "proxy_provider": "benfuip",
                "like": True,
                "collect": True,
                "follow_author": False,
                "comment_generation_mode": "off",
                "max_comments": 0,
                "search_tasks": [
                    {
                        "keyword": "建发璟园",
                        "target_note_specs": [
                            {
                                "note_url": "https://www.xiaohongshu.com/discovery/item/abc",
                                "comment_pool": ["单价多少"],
                            }
                        ],
                    }
                ],
            },
            [{"slot_index": 1, "scheduled_region": "江苏省", "restore_required": True}],
        )
        self.assertIn("点赞/收藏/不关注/不评论", summary)
        self.assertNotIn("不关注/评论", summary)

    async def test_restore_slot_inventory_merge_updates_runtime_cloud_name(self):
        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = object()
        original_list_slots = batch_nurture_service_module.SlotRuntimeService.list_slots
        try:
            async def fake_list_slots(cls, db, sync_before=False):
                return [
                    {
                        "host_ip": "192.168.2.106",
                        "index_num": 13,
                        "local_index": 1,
                        "target_index": 13,
                        "active_cloud": {
                            "cloud_name": "xhs-regbackup-slot1-qiqi-9173-20260624",
                            "api_port": 30001,
                            "adb_port": 30000,
                            "runtime_ip": "10.6.157.2",
                            "status": "running",
                            "is_running": True,
                        },
                    }
                ]

            batch_nurture_service_module.SlotRuntimeService.list_slots = classmethod(fake_list_slots)
            merged = await service._merge_restore_slot_inventory(
                [
                    {
                        "host_ip": "192.168.2.106",
                        "index_num": 13,
                        "local_index": 1,
                        "target_index": 13,
                        "active_cloud": {
                            "cloud_name": "xhs-regbackup-slot1",
                            "api_port": 30001,
                            "runtime_ip": "10.6.157.2",
                            "status": "running",
                            "is_running": True,
                        },
                        "binding": {
                            "slot": 13,
                            "local_index": 1,
                            "device_name": "xhs-regbackup-slot1",
                            "host_ip": "192.168.2.106",
                        },
                    }
                ]
            )
        finally:
            batch_nurture_service_module.SlotRuntimeService.list_slots = original_list_slots

        self.assertEqual(
            merged[0]["active_cloud"]["cloud_name"],
            "xhs-regbackup-slot1-qiqi-9173-20260624",
        )

    async def test_restore_slot_reconcile_clears_finished_nurture_task_flag(self):
        service = BatchNurtureService.__new__(BatchNurtureService)

        class FakeResult:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

        class FakeSession:
            def __init__(self):
                self.committed = False
                self.updated_device_id = None

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def execute(self, statement, params=None):
                sql = str(statement)
                if "SELECT status" in sql:
                    return FakeResult(("failed",))
                if "UPDATE devices" in sql:
                    self.updated_device_id = params["device_id"]
                    return FakeResult(None)
                return FakeResult(None)

            async def commit(self):
                self.committed = True

        fake_session = FakeSession()
        slot = {
            "active_device": {
                "id": 277,
                "current_task_name": "养号 nurture_280c36b037a0",
                "current_task_status": "running",
            }
        }

        with mock.patch.object(batch_nurture_service_module, "AsyncSessionLocal", return_value=fake_session):
            cleared = await service._reconcile_restore_slot_task_flags([slot])

        self.assertEqual(cleared, 1)
        self.assertTrue(fake_session.committed)
        self.assertEqual(fake_session.updated_device_id, 277)
        self.assertIsNone(slot["active_device"]["current_task_name"])
        self.assertIsNone(slot["active_device"]["current_task_status"])

    async def test_restore_slot_reconcile_keeps_running_nurture_task_flag(self):
        service = BatchNurtureService.__new__(BatchNurtureService)

        class FakeResult:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

        class FakeSession:
            def __init__(self):
                self.updated = False

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def execute(self, statement, params=None):
                if "SELECT status" in str(statement):
                    return FakeResult(("running",))
                if "UPDATE devices" in str(statement):
                    self.updated = True
                return FakeResult(None)

            async def commit(self):
                raise AssertionError("running task should not be cleared")

        fake_session = FakeSession()
        slot = {
            "active_device": {
                "id": 277,
                "current_task_name": "养号 nurture_280c36b037a0",
                "current_task_status": "running",
            }
        }

        with mock.patch.object(batch_nurture_service_module, "AsyncSessionLocal", return_value=fake_session):
            cleared = await service._reconcile_restore_slot_task_flags([slot])

        self.assertEqual(cleared, 0)
        self.assertFalse(fake_session.updated)
        self.assertEqual(slot["active_device"]["current_task_status"], "running")

    def test_build_nurture_options_enables_follow_only_for_targeted_interactions(self):
        options = BatchNurtureService._build_nurture_options(
            {
                "search_tasks": [{"keyword": "建发璟园", "target_users": ["苏州璟园"]}],
                "follow_author": True,
            }
        )
        self.assertTrue(options.follow_author)

        browse_options = BatchNurtureService._build_nurture_options(
            {
                "search_tasks": [{"keyword": "建发璟园", "target_users": ["苏州璟园"]}],
                "browse_only": True,
                "follow_author": True,
            }
        )
        self.assertFalse(browse_options.follow_author)

        home_feed_options = BatchNurtureService._build_nurture_options(
            {
                "browse_only": True,
                "browse_entry_mode": "home_feed",
                "follow_author": True,
            }
        )
        self.assertFalse(home_feed_options.follow_author)

    def test_build_nurture_options_caps_exact_target_note_hits_to_once(self):
        options = BatchNurtureService._build_nurture_options(
            {
                "search_tasks": [
                    {
                        "keyword": "中铁咏月台",
                        "target_users": ["中铁咏月台"],
                        "target_note_specs": [
                            {
                                "keyword": "中铁咏月台",
                                "target_users": ["中铁咏月台"],
                                "note_title_keywords": ["得房率高达116%的花园平墅"],
                            }
                        ],
                    }
                ],
                "target_notes_per_user": 9,
            }
        )

        self.assertEqual(options.target_notes_per_user, 1)

    def test_interaction_randomization_uses_defaults_when_probabilities_missing(self):
        with mock.patch.object(batch_nurture_service_module.random, "random", side_effect=[0.1, 0.4, 0.2, 0.5]):
            effective = BatchNurtureService._apply_interaction_randomization(
                {
                    "interaction_randomized": True,
                    "like": True,
                    "collect": True,
                    "follow_author": True,
                    "comment_pool": ["不错"],
                    "max_comments": 1,
                }
            )

        self.assertTrue(effective["like"])
        self.assertFalse(effective["collect"])
        self.assertFalse(effective["follow_author"])
        self.assertEqual(effective["comment_pool"], [])
        self.assertEqual(effective["max_comments"], 0)

    def test_daily_comment_limit_clamps_account_config(self):
        effective, quota = BatchNurtureService._apply_daily_comment_limit_to_config(
            {
                "comment_generation_mode": "ai_from_note",
                "comment_pool": ["想了解一下"],
                "max_comments": 5,
                "like": True,
                "collect": True,
                "follow_author": True,
            },
            comments_sent_today=8,
        )

        self.assertEqual(effective["max_comments"], 2)
        self.assertEqual(quota["effective_max_comments"], 2)
        self.assertTrue(quota["limited"])
        self.assertTrue(effective["like"])
        self.assertTrue(effective["collect"])
        self.assertTrue(effective["follow_author"])

        capped, capped_quota = BatchNurtureService._apply_daily_comment_limit_to_config(
            {
                "comment_generation_mode": "manual_pool",
                "comment_pool": ["想了解一下"],
                "max_comments": 3,
            },
            comments_sent_today=10,
        )

        self.assertEqual(capped["max_comments"], 0)
        self.assertEqual(capped["comment_pool"], [])
        self.assertEqual(capped["comment_generation_mode"], "off")
        self.assertTrue(capped_quota["commenting_disabled_for_today"])

    async def test_execute_single_account_accepts_completed_with_unfound(self):
        service = BatchNurtureService.__new__(BatchNurtureService)
        progress_updates = []
        task_logs = []
        service._account_progress_cache = {}
        service._read_account_comments_sent_today = mock.AsyncMock(return_value=0)
        service._update_task_progress = mock.AsyncMock(
            side_effect=lambda batch_id, account_id, status, progress, message: progress_updates.append(
                (status, progress, message)
            )
        )
        service._append_task_log = mock.AsyncMock(
            side_effect=lambda **kwargs: task_logs.append(kwargs)
        )
        service._ensure_target_cloud_running = mock.AsyncMock(
            return_value={
                "cloud_name": "slot-test",
                "host_ip": "192.168.2.1",
                "adb_port": 30001,
                "api_port": 30002,
                "started_by_task": False,
            }
        )
        service._wait_for_runtime_device_ready = mock.AsyncMock()
        service._ensure_runtime_ui_ready = mock.AsyncMock(
            side_effect=lambda _batch_id, _account_id, _device_id, runtime_target, **_kwargs: runtime_target
        )
        service._prepare_proxy_and_location = mock.AsyncMock(return_value={"ip": "1.2.3.4"})
        service._persist_proxy_observation = mock.AsyncMock()
        service._repair_default_profile_after_nurture = mock.AsyncMock()
        service._record_nurture_profile_audit = mock.AsyncMock(
            return_value={"stage_status": "success", "summary": "资料核对已完成"}
        )
        service._touch_account_after_success = mock.AsyncMock()
        service._is_cancel_requested = mock.Mock(return_value=False)
        service._release_proxy_ip = mock.Mock()
        service._release_restore_slot = mock.Mock()

        async def fake_run_nurture(_runtime, *, options, **_kwargs):
            return {
                "success": False,
                "error": "目标笔记已按任务包尝试完成，仍有 1 条未找到",
                "nurture": {
                    "completed_with_unfound": True,
                    "iterations": [
                        {
                            "iteration": 1,
                            "entry_mode": "targeted_search",
                            "keyword": "中铁咏月台",
                            "success": False,
                            "error": "仍有未完成标题关键词",
                        }
                    ],
                    "iterations_success": 0,
                    "iterations_total": 1,
                    "comments_sent_count": 0,
                    "target_note_package_summary": {
                        "completed_with_unfound": True,
                        "target_note_total": 2,
                        "target_note_found": 1,
                        "target_note_unfound": 1,
                    },
                },
            }

        with (
            mock.patch.object(batch_nurture_service_module, "run_nurture", new=fake_run_nurture),
            mock.patch.object(batch_nurture_service_module, "push_task_progress_update", new=mock.AsyncMock()),
        ):
            await service._execute_single_account(
                "nurture_test",
                {
                    "account_id": 101,
                    "account_name": "测试号",
                    "device_id": None,
                    "slot_index": 1,
                    "order_id": 0,
                    "restore_required": False,
                },
                {
                    "stop_cloud_after_run": False,
                    "search_tasks": [
                        {
                            "keyword": "中铁咏月台",
                            "target_note_specs": [
                                {
                                    "note_id": "note-a",
                                    "source_url": "https://www.xiaohongshu.com/discovery/item/note-a",
                                }
                            ],
                        }
                    ],
                    "comment_generation_mode": "off",
                    "like": True,
                    "collect": True,
                    "follow_author": False,
                },
            )

        self.assertEqual(progress_updates[-1][0], "success")
        self.assertIn("成功 1/2 条，正常未找到 1 条", progress_updates[-1][2])
        self.assertTrue(any(log.get("stage") == "nurture_iterations" and log.get("status") == "warning" for log in task_logs))
        iteration_logs = [log for log in task_logs if log.get("stage") == "nurture_iteration"]
        self.assertEqual(len(iteration_logs), 1)
        self.assertEqual(iteration_logs[0].get("status"), "warning")
        self.assertIn("完成，有正常未找到", iteration_logs[0].get("message") or "")
        self.assertFalse(any(log.get("stage") == "nurture_iteration" and log.get("status") == "failed" for log in task_logs))
        self.assertFalse(any(log.get("stage") == "finalize" and log.get("status") == "failed" for log in task_logs))

    def test_nurture_task_log_redaction_keeps_proxy_route_but_hides_credentials(self):
        payload = {
            "selected_proxy": {
                "endpoint_host": "proxy.example.test",
                "username": "order-123",
                "password": "super-secret",
                "raw_endpoint": "socks5://order-123:super-secret@proxy.example.test:9125",
            },
            "nested": {"s5Password": "another-secret", "token": "token-secret"},
        }

        redacted = BatchNurtureService._redact_sensitive_log_value(payload)
        rendered = BatchNurtureService._dump_json_for_log(payload)
        described = BatchNurtureService._describe_exception(
            RuntimeError('proxy failed: socks5://order-123:super-secret@proxy.example.test:9125')
        )

        self.assertEqual(redacted["selected_proxy"]["password"], "[redacted]")
        self.assertEqual(redacted["nested"]["s5Password"], "[redacted]")
        self.assertEqual(redacted["nested"]["token"], "[redacted]")
        self.assertEqual(redacted["selected_proxy"]["endpoint_host"], "proxy.example.test")
        self.assertIn("socks5://order-123:[redacted]@proxy.example.test:9125", rendered)
        self.assertNotIn("super-secret", rendered)
        self.assertNotIn("another-secret", rendered)
        self.assertNotIn("token-secret", rendered)
        self.assertNotIn("super-secret", described)

    def test_daily_comment_count_prefers_real_action_timestamps(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "interaction.jsonl"
            log_path.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "action", "action": "comment_note", "timestamp": "2026-07-04T23:59:59"}),
                        json.dumps({"type": "action", "action": "comment_note", "timestamp": "2026-07-05T00:00:01"}),
                    ]
                ),
                encoding="utf-8",
            )

            count = BatchNurtureService._comments_sent_since_from_payload_logs(
                {
                    "nurture": {
                        "interaction_log_file": str(log_path),
                        "comments_sent_count": 2,
                    }
                },
                datetime(2026, 7, 5),
            )

        self.assertEqual(count, 1)

    def test_search_task_text_parses_author_title_pairs_as_specs(self):
        tasks = BatchNurtureService._merge_search_tasks(
            {
                "search_task_text": "\n".join(
                    [
                        "搜索词：建发璟园",
                        "苏州豪宅：这应该是苏州在售独栋的天花板了，看完想住！",
                        "苏州买房找老吴：45岁全款拿下姑苏1000平独栋",
                    ]
                )
            }
        )

        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.keyword, "建发璟园")
        self.assertEqual(list(task.target_users), ["苏州豪宅", "苏州买房找老吴"])
        self.assertIn("45岁全款拿下姑苏1000平独栋", list(task.note_title_keywords))
        specs = list(getattr(task, "target_note_specs", ()) or ())
        self.assertEqual(len(specs), 2)
        self.assertEqual(specs[0]["target_users"], ["苏州豪宅"])
        self.assertEqual(specs[0]["note_title_keywords"], ["这应该是苏州在售独栋的天花板了，看完想住！"])

    def test_search_task_text_parses_inline_keyword_and_note_list(self):
        tasks = BatchNurtureService._merge_search_tasks(
            {
                "search_task_text": "\n".join(
                    [
                        "好的，需要测试一下，用之前的备份账号恢复到云机，搜索词是建发璟园，：之前的是用户名称，：之后的事笔记标题，以下是笔记苏州豪宅：这应该是苏州在售独栋的天花板了，看完想住！",
                        "苏州别墅专业户：今晚做梦素材！姑苏1000多平独栋长这样",
                        "苏州买房专业户：离谱…姑苏老城里居然藏了1000㎡独栋？",
                        "小叶带你看好房：姑苏1000多平的独栋豪宅？很难想苏州老钱的生活",
                        "苏州顶顶豪宅：姑苏惊现1000平独栋！还是双会所？",
                        "苏州买房找老吴：45岁全款拿下姑苏1000平独栋",
                    ]
                )
            }
        )

        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.keyword, "建发璟园")
        self.assertEqual(
            list(task.target_users),
            ["苏州豪宅", "苏州别墅专业户", "苏州买房专业户", "小叶带你看好房", "苏州顶顶豪宅", "苏州买房找老吴"],
        )
        specs = list(getattr(task, "target_note_specs", ()) or ())
        self.assertEqual(len(specs), 6)
        self.assertEqual(specs[0]["target_users"], ["苏州豪宅"])
        self.assertEqual(specs[0]["note_title_keywords"], ["这应该是苏州在售独栋的天花板了，看完想住！"])
        self.assertEqual(specs[-1]["target_users"], ["苏州买房找老吴"])
        self.assertEqual(specs[-1]["note_title_keywords"], ["45岁全款拿下姑苏1000平独栋"])

    def test_placeholder_target_note_does_not_become_search_keyword_or_title(self):
        tasks = BatchNurtureService._merge_search_tasks(
            {
                "keyword": "建发朗月",
                "target_note_specs": [
                    {
                        "keyword": "建发朗月",
                        "source_url": "http://xhslink.com/o/62iSzAOFYg8",
                        "note_id": "6a0e8c70000000003502779e",
                        "title": "待补全对标笔记 3502779e",
                        "display_label": "目标笔记 1",
                        "target_users": ["3502779e"],
                        "note_title_keywords": ["目标笔记 1", "3502779e"],
                        "fetch_status": "placeholder",
                    }
                ],
            }
        )

        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.keyword, "建发朗月")
        self.assertNotIn("目标笔记 1", list(task.note_title_keywords))
        self.assertNotIn("3502779e", list(task.note_title_keywords))
        self.assertNotIn("3502779e", list(task.target_users))
        specs = list(getattr(task, "target_note_specs", ()) or ())
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0]["keyword"], "建发朗月")
        self.assertEqual(specs[0]["note_title_keywords"], [])
        self.assertEqual(specs[0]["target_users"], [])

    def test_task_package_display_label_does_not_become_title_fallback(self):
        tasks = BatchNurtureService._merge_search_tasks(
            {
                "keyword": "万科黄埔新城",
                "target_note_specs": [
                    {
                        "keyword": "万科黄埔新城",
                        "source_url": "https://www.xiaohongshu.com/discovery/item/6759a70a000000000700b1a4",
                        "note_id": "6759a70a000000000700b1a4",
                        "title": "任务包 1 · 笔记 1",
                        "display_label": "任务包 1 · 笔记 1",
                        "note_title_keywords": ["任务包 1 · 笔记 1"],
                        "fetch_status": "placeholder",
                    }
                ],
            }
        )

        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.keyword, "万科黄埔新城")
        self.assertEqual(list(task.note_title_keywords), [])
        specs = list(getattr(task, "target_note_specs", ()) or ())
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0]["note_title_keywords"], [])

    def test_arbitrary_display_label_never_becomes_title_fallback(self):
        tasks = BatchNurtureService._merge_search_tasks(
            {
                "keyword": "万科黄埔新城",
                "target_note_specs": [
                    {
                        "keyword": "万科黄埔新城",
                        "source_url": "https://www.xiaohongshu.com/discovery/item/6759a70a000000000700b1a4",
                        "note_id": "6759a70a000000000700b1a4",
                        "title": "",
                        "display_label": "万科黄埔新城 · 笔记 1",
                        "note_title_keywords": [],
                        "fetch_status": "placeholder",
                    }
                ],
            }
        )

        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task.keyword, "万科黄埔新城")
        self.assertEqual(list(task.note_title_keywords), [])
        specs = list(getattr(task, "target_note_specs", ()) or ())
        self.assertEqual(specs[0]["note_title_keywords"], [])

    def test_target_note_specs_do_not_use_random_keywords_as_main_keyword(self):
        config = {
            "target_note_specs": [
                {
                    "note_id": "note-a",
                    "target_users": ["作者A"],
                    "note_title_keywords": ["标题A"],
                }
            ],
            "random_search_keywords": ["榴莲蜜"],
        }

        self.assertEqual(BatchNurtureService._merge_search_tasks(config), [])
        with self.assertRaisesRegex(RuntimeError, "目标笔记必须配置主搜索词"):
            BatchNurtureService._build_nurture_options(config)

    async def test_hydrate_target_note_links_do_not_infer_main_keyword_from_random_or_title(self):
        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(
                return_value={
                    "source_url": "https://www.xiaohongshu.com/discovery/item/note-a",
                    "source_note_id": "note-a",
                    "title": "太仓朗月大平层现在什么价格",
                    "author_name": "太仓朗月顾问",
                    "author_id": "author-a",
                    "body_text": "太仓朗月 292 平大平层",
                    "fetch_status": "success",
                }
            ),
        ), mock.patch(
            "app.services.batch_nurture_service.ContentAIService.generate_note_comments",
            new=mock.AsyncMock(return_value={"comments": []}),
        ):
            result = await BatchNurtureService._hydrate_target_note_config(
                {
                    "target_note_urls": ["https://www.xiaohongshu.com/discovery/item/note-a"],
                    "random_search_keywords": ["榴莲蜜"],
                    "comment_generation_mode": "off",
                    "max_comments": 0,
                }
            )

        self.assertEqual(result["target_note_specs"][0]["keyword"], "")
        self.assertEqual(result["search_tasks"], [])
        with self.assertRaisesRegex(RuntimeError, "目标笔记必须配置主搜索词"):
            BatchNurtureService._build_nurture_options(result)

    async def test_hydrate_target_note_uses_manual_note_content_for_ai_comments(self):
        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(
                return_value={
                    "source_url": "http://xhslink.com/o/62iSzAOFYg8",
                    "source_note_id": "6a0e8c70000000003502779e",
                    "title": "",
                    "author_name": "",
                    "author_id": "",
                    "body_text": "",
                    "fetch_status": "placeholder",
                    "fetch_error": "解析失败",
                }
            ),
        ), mock.patch(
            "app.services.batch_nurture_service.ContentAIService.generate_note_comments",
            new=mock.AsyncMock(
                return_value={
                    "comments": ["太仓这个面积段挺少见的", "上海塔尖圈层这个点有意思"],
                    "provider_status": "gpt_live",
                    "source": "unit",
                }
            ),
        ) as generate_comments:
            result = await BatchNurtureService._hydrate_target_note_config(
                {
                    "keyword": "建发朗月",
                    "comment_generation_mode": "ai_from_note",
                    "target_note_urls": ["http://xhslink.com/o/62iSzAOFYg8"],
                    "target_note_specs": [
                        {
                            "source_url": "http://xhslink.com/o/62iSzAOFYg8",
                            "title": "太仓292㎡天花板⁉️上海塔尖圈层都在看",
                            "author_name": "太仓朗月｜黄春平",
                            "target_users": ["太仓朗月｜黄春平", "太仓朗月"],
                            "note_title_keywords": ["太仓292㎡天花板", "上海塔尖圈层都在看", "太仓罕见"],
                            "body_text": "太仓罕见建发朗月大平层，292㎡，面向上海改善客群。",
                            "comment_pool": ["太仓这个面积段挺少见的", "上海塔尖圈层这个点有意思"],
                        }
                    ],
                }
            )

        generate_comments.assert_not_awaited()
        self.assertEqual(result["search_tasks"][0]["keyword"], "建发朗月")
        spec = result["target_note_specs"][0]
        self.assertEqual(spec["author_name"], "太仓朗月｜黄春平")
        self.assertIn("太仓292㎡天花板", spec["note_title_keywords"])
        self.assertIn("太仓这个面积段挺少见的", spec["comment_pool"])
        self.assertEqual(result["search_task_text"], "")

    async def test_generate_note_comments_prompt_uses_real_buyer_tone(self):
        captured: dict[str, object] = {}

        async def fake_chat_json(*args):
            system_prompt, payload = args[-2], args[-1]
            captured["system_prompt"] = system_prompt
            captured["payload"] = payload
            return {"comments": ["线上怎么买", "我自己有单子可以找你吗"]}

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "终于找到一家靠谱的网购本草铺子🌿",
                    "body_text": "中药材、本草铺子，支持按方配药材。",
                },
                count=2,
            )

        self.assertEqual(result["comments"], ["线上怎么买", "我自己有单子可以找你吗"])
        prompt_text = f"{captured['system_prompt']}\n" + "\n".join(captured["payload"]["rules"])
        self.assertIn("潜在买家", prompt_text)
        self.assertIn("具体信息", prompt_text)
        self.assertIn("半句短问", prompt_text)
        self.assertIn("84总价多少", prompt_text)
        self.assertIn("房产默认只混合极短询价", prompt_text)
        self.assertIn("avoid_comments", prompt_text)
        self.assertIn("不要给多篇笔记都套用同一句", prompt_text)
        self.assertIn("真实客户反馈素材", prompt_text)
        self.assertIn("购买方式", prompt_text)
        self.assertIn("可以按方子抓吗", prompt_text)
        self.assertIn("包装会标清楚吗", prompt_text)
        self.assertIn("老板终于来小红书了哈哈哈", prompt_text)
        self.assertIn("只有 note.verified_customer_feedback 非空", prompt_text)
        self.assertIn("不要假装自己买过", prompt_text)
        self.assertIn("不写治疗效果", prompt_text)
        self.assertIn("不要写关注、收藏、点赞", prompt_text)
        self.assertIn("本草", prompt_text)
        self.assertEqual(captured["payload"]["note"]["verified_customer_feedback"], [])
        self.assertEqual(captured["payload"]["note"]["avoid_comments"], [])

    async def test_generate_note_comments_uses_current_real_estate_anchors(self):
        captured: dict[str, object] = {}

        async def fake_chat_json(*args):
            system_prompt, payload = args[-2], args[-1]
            captured["system_prompt"] = system_prompt
            captured["payload"] = payload
            return {
                "comments": [
                    "292总价多少",
                    "292单价多少",
                    "现在还有特价房吗",
                    "朗月现在什么价格",
                    "南洲站走路几分钟",
                ]
            }

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "果然，太仓朗月只会超越它自己！",
                    "body_text": "太仓朗月建面约292㎡大平层，跑道式阳台，社区实景呈现。",
                },
                count=4,
            )

        self.assertEqual(result["comments"], ["292总价多少", "292单价多少", "现在还有特价房吗", "朗月现在什么价格"])
        prompt_text = f"{captured['system_prompt']}\n" + "\n".join(captured["payload"]["rules"])
        self.assertIn("真实评论通常不是夸赞总结", prompt_text)
        self.assertIn("极短询价", prompt_text)
        self.assertIn("不要为了凑满 count 硬编细节", prompt_text)
        self.assertIn("房源状态咨询", prompt_text)
        self.assertIn("标题或正文已经说清楚的信息", prompt_text)
        self.assertIn("现在还有特价房吗", prompt_text)
        self.assertIn("不要写“这套单价到哪了”", prompt_text)
        self.assertIn("不要写“这边”“那边”“这种”“这类”“还能约看吗”“能看吗”“对外开放吗”“现在到什么价位了”", prompt_text)
        self.assertIn("不要为了显得具体而硬塞地名或板块名", prompt_text)
        self.assertIn("不要凭空写 142、162、180、292", prompt_text)
        self.assertIn("房产评论宁可短一点", prompt_text)
        self.assertIn("不要围绕园林、会所、架空层、综合体、学府、学区、几房、几卫、几梯几户发问", prompt_text)
        self.assertIn("不要用“到哪儿了/到哪里了/到什么位置了”来问价格", prompt_text)
        self.assertIn("不要再问“多大面积”“有阳台吗”“阳台多长”“得房率怎么做到的”", prompt_text)
        self.assertIn("也可以写“还有292吗”这种真实短问", prompt_text)
        self.assertIn("不要写“292做几房”“292是几房几卫”“292户型几房”", prompt_text)
        self.assertIn("标题是 162㎡ 就不要写 164 平", prompt_text)
        self.assertIn("评论里不要出现“现房”两个字", prompt_text)
        self.assertNotIn("南洲站", prompt_text)

    async def test_generate_note_comments_filters_hallucinated_station_name(self):
        async def fake_chat_json(*args):
            return {
                "comments": [
                    "南洲站走路几分钟",
                    "朗月现在什么价格",
                ]
            }

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "果然，太仓朗月只会超越它自己！",
                    "body_text": "太仓朗月建面约292㎡大平层，跑道式阳台，社区实景呈现。",
                },
                count=2,
            )

        self.assertEqual(result["comments"], ["朗月现在什么价格"])

    async def test_generate_note_comments_filters_aiish_real_estate_comments(self):
        async def fake_chat_json(*args):
            return {
                "comments": [
                    "沙洲湖这边还有吗",
                    "沙洲湖那边还有吗",
                    "苏州园区还有房吗",
                    "还有这种洋房吗",
                    "这类洋房还有小面积吗",
                    "还有142的吗",
                    "现在到什么价位了",
                    "还有小高层吗",
                    "架空层是全龄的吗",
                    "园林什么时候好",
                    "六大综合体离得近吗",
                    "五大学府是哪些学区",
                    "双套房是几卫呀",
                    "这是几梯几户",
                    "这个会所能看吗",
                    "会所是交付就有？",
                    "园林是对外开放吗",
                    "292总价多少",
                ]
            }

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "窗窗是风景！沙洲湖天幕洋房 颜值实力在线",
                    "body_text": "建发云湖上约292㎡湖居洋房，沙洲湖园林和会所配套。",
                },
                count=3,
            )

        self.assertEqual(result["comments"], ["292总价多少"])

    async def test_generate_note_comments_filters_cross_industry_drift(self):
        async def fake_chat_json(*args):
            return {
                "comments": [
                    "度数怎么确认",
                    "镜片可以选吗",
                    "线上怎么买",
                    "可以按方子抓吗",
                ]
            }

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "终于找到一家靠谱的网购本草铺子🌿",
                    "body_text": "中药材、本草铺子，支持按方抓配药材，顺丰发出。",
                },
                count=4,
            )

        self.assertEqual(result["comments"], ["线上怎么买", "可以按方子抓吗"])

    async def test_generate_note_comments_filters_repeated_batch_comments(self):
        async def fake_chat_json(*args):
            return {"comments": ["总价多少？", "292单价多少"]}

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "太仓292㎡的标准答案|14m跑道阳台",
                    "body_text": "太仓朗月292㎡大平层，14m跑道阳台。",
                    "avoid_comments": ["总价多少？"],
                },
                count=1,
            )

        self.assertEqual(result["comments"], ["292单价多少"])

    async def test_generate_note_comments_does_not_rule_fallback_on_ai_error(self):
        async def fake_chat_json(*args):
            raise RuntimeError("unit ai down")

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "太仓292㎡的标准答案|14m跑道阳台",
                    "body_text": "太仓朗月292㎡大平层，14m跑道阳台。",
                },
                count=1,
            )

        self.assertEqual(result["comments"], [])
        self.assertTrue(result["provider_status"].startswith("gpt_error:"))
        self.assertNotEqual(result["source"], "fallback:rule_based")

    async def test_generate_note_comments_does_not_generate_from_placeholder_content(self):
        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=mock.AsyncMock(),
        ) as mocked_chat:
            result = await ContentAIService.generate_note_comments(
                {
                    "source_note_id": "6a44e19b000000001003ff4b",
                    "title": "待补全对标笔记 1003ff4b",
                    "body_text": "当前未配置小红书解析服务，已先保存链接。配置解析服务后可重新导入获取正文和图片。",
                },
                count=1,
            )

        mocked_chat.assert_not_awaited()
        self.assertEqual(result["comments"], [])
        self.assertEqual(result["provider_status"], "gpt_missing_note_content")
        self.assertEqual(result["source"], "note_content_missing")

    async def test_generate_note_comments_does_not_generate_from_title_only_content(self):
        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=mock.AsyncMock(),
        ) as mocked_chat:
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "苏州改善必看！半年去化神速的顶流红盘",
                    "body_text": "",
                    "fetch_status": "provided",
                },
                count=1,
            )

        mocked_chat.assert_not_awaited()
        self.assertEqual(result["comments"], [])
        self.assertEqual(result["provider_status"], "gpt_missing_note_content")
        self.assertEqual(result["source"], "note_content_missing")

    async def test_generate_note_comments_uses_comment_preview_as_style_context(self):
        captured: dict[str, object] = {}

        async def fake_chat_json(*args):
            system_prompt, payload = args[-2], args[-1]
            captured["system_prompt"] = system_prompt
            captured["payload"] = payload
            return {"comments": ["这个实景吗", "恭喜恭喜"]}

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "建发朗云2期交付！提前收房太香了",
                    "body_text": "",
                    "comment_preview": [
                        {"content": "恭喜恭喜[哇R]"},
                        {"content": "羡慕[抓狂R]我最近也想买"},
                    ],
                },
                count=2,
            )

        self.assertEqual(result["comments"], ["这个实景吗", "恭喜恭喜"])
        prompt_text = f"{captured['system_prompt']}\n" + "\n".join(captured["payload"]["rules"])
        self.assertIn("note.comment_preview 有真实热评", prompt_text)
        self.assertIn("不要把所有评论都写成销售询盘", prompt_text)
        self.assertEqual(captured["payload"]["note"]["comment_preview"], ["恭喜恭喜[哇R]", "羡慕[抓狂R]我最近也想买"])

    async def test_generate_note_comments_passes_verified_customer_feedback(self):
        captured: dict[str, object] = {}

        async def fake_chat_json(*args):
            system_prompt, payload = args[-2], args[-1]
            captured["system_prompt"] = system_prompt
            captured["payload"] = payload
            return {"comments": ["之前买过你家的，药材挺干净"]}

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            ContentAIService,
            "_chat_json",
            new=fake_chat_json,
        ):
            result = await ContentAIService.generate_note_comments(
                {
                    "title": "柒掌柜正式入驻小红书！！",
                    "body_text": "安徽亳州本草铺子，药材支持按方配齐，顺丰发出。",
                    "verified_customer_feedback": ["之前买过你家的，药材挺干净"],
                },
                count=1,
            )

        self.assertEqual(result["comments"], ["之前买过你家的，药材挺干净"])
        self.assertEqual(
            captured["payload"]["note"]["verified_customer_feedback"],
            ["之前买过你家的，药材挺干净"],
        )

    def test_nurture_comment_filter_drops_cross_industry_drift(self):
        comments = BatchNurtureService._filter_comments_for_note_content(
            {
                "title": "终于找到一家靠谱的网购本草铺子🌿",
                "body_text": "中药材、本草铺子，支持按方抓配药材，顺丰发出。",
            },
            ["度数怎么确认", "镜片可以选吗", "线上可以配吗", "线上怎么买", "可以按方子抓吗"],
        )

        self.assertEqual(comments, ["线上怎么买", "可以按方子抓吗"])

    async def test_hydrate_target_note_uses_share_text_when_link_parser_placeholder(self):
        share_text = (
            "太仓292㎡天花板⁉️上海塔尖圈层都在看 ✅太仓罕见「... "
            "http://xhslink.com/o/62iSzAOFYg8 "
            "这篇笔记在【小红书】等你发现~ "
            "7 【太仓292㎡天花板⁉️上海塔尖圈层都在看 - 太仓朗月｜黄春平 | 小红书 - 你的生活兴趣社区】 "
            "http://xhslink.com/o/62iSzAOFYg8"
        )
        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(
                return_value={
                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a0e8c70000000003502779e?xsec_token=unit",
                    "source_note_id": "6a0e8c70000000003502779e",
                    "title": "待补全对标笔记 3502779e",
                    "author_name": "",
                    "author_id": "",
                    "body_text": "当前未配置小红书解析服务，已先保存链接。配置解析服务后可重新导入获取正文和图片。",
                    "fetch_status": "placeholder",
                    "fetch_error": "解析失败",
                }
            ),
        ), mock.patch(
            "app.services.batch_nurture_service.ContentAIService.generate_note_comments",
            new=mock.AsyncMock(
                return_value={
                    "comments": ["太仓这个292平尺度挺少见"],
                    "provider_status": "gpt_live",
                    "source": "unit",
                }
            ),
        ) as generate_comments:
            result = await BatchNurtureService._hydrate_target_note_config(
                {
                    "keyword": "建发朗月",
                    "comment_generation_mode": "ai_from_note",
                    "target_note_urls": ["http://xhslink.com/o/62iSzAOFYg8"],
                    "target_notes_text": share_text,
                }
            )

        generate_comments.assert_not_awaited()
        spec = result["target_note_specs"][0]
        self.assertEqual(spec["title"], "太仓292㎡天花板⁉️上海塔尖圈层都在看")
        self.assertEqual(spec["author_name"], "太仓朗月｜黄春平")
        self.assertEqual(spec["target_users"], [])
        self.assertEqual(spec["note_title_keywords"], ["太仓292㎡天花板"])
        self.assertNotIn("comment_pool", spec)
        self.assertEqual(result["search_tasks"][0]["keyword"], "建发朗月")
        self.assertEqual(result.get("comment_pool", []), [])
        self.assertNotIn("待补全对标笔记", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("先存着", json.dumps(result, ensure_ascii=False))

    async def test_hydrate_target_note_filters_placeholder_comments_and_dedupes_search_specs(self):
        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(
                return_value={
                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a0e8c70000000003502779e",
                    "source_note_id": "6a0e8c70000000003502779e",
                    "title": "待补全对标笔记 3502779e",
                    "author_name": "",
                    "author_id": "",
                    "body_text": "当前未配置小红书解析服务，已先保存链接。配置解析服务后可重新导入获取正文和图片。",
                    "fetch_status": "placeholder",
                    "fetch_error": "解析失败",
                }
            ),
        ), mock.patch(
            "app.services.batch_nurture_service.ContentAIService.generate_note_comments",
            new=mock.AsyncMock(
                return_value={
                    "comments": ["先存着，等正文补全后再看", "292平这个尺度挺少见"],
                    "provider_status": "gpt_live",
                    "source": "unit",
                }
            ),
        ) as generate_comments:
            result = await BatchNurtureService._hydrate_target_note_config(
                {
                    "comment_generation_mode": "ai_from_note",
                    "target_note_urls": ["http://xhslink.com/o/62iSzAOFYg8"],
                    "search_tasks": [
                        {
                            "keyword": "建发朗月",
                            "target_users": ["太仓朗月｜黄春平", "太仓朗月"],
                            "note_title_keywords": ["太仓292㎡天花板"],
                            "target_note_specs": [
                                {
                                    "keyword": "建发朗月",
                                    "source_url": "http://xhslink.com/o/62iSzAOFYg8",
                                    "title": "太仓292㎡天花板⁉️上海塔尖圈层都在看",
                                    "author_name": "太仓朗月｜黄春平",
                                    "target_users": ["太仓朗月｜黄春平", "太仓朗月"],
                                    "note_title_keywords": ["太仓292㎡天花板", "上海塔尖圈层都在看", "太仓罕见"],
                                    "body_text": "太仓罕见建发朗月292㎡大平层，面向上海改善客群。",
                                    "comment_pool": ["先存着，等正文补全后再看", "292平这个尺度挺少见"],
                                }
                            ],
                        }
                    ],
                    "comment_pool": ["先存着，等正文补全后再看"],
                }
            )

        generate_comments.assert_not_awaited()
        spec = result["target_note_specs"][0]
        self.assertEqual(spec["title"], "太仓292㎡天花板⁉️上海塔尖圈层都在看")
        self.assertEqual(spec["author_name"], "太仓朗月｜黄春平")
        self.assertEqual(spec["body_text"], "太仓罕见建发朗月292㎡大平层，面向上海改善客群。")
        self.assertEqual(spec["comment_pool"], ["292平这个尺度挺少见"])
        self.assertEqual(result["comment_pool"], ["292平这个尺度挺少见"])
        self.assertEqual(len(result["search_tasks"]), 2)
        self.assertEqual(result["search_tasks"][0]["target_note_specs"], [])
        self.assertEqual(result["search_tasks"][1]["target_note_specs"], [spec])

    async def test_hydrate_target_note_preserves_per_note_search_keywords(self):
        payloads = {
            "http://xhslink.com/o/note-one": {
                "source_url": "https://www.xiaohongshu.com/explore/note-one",
                "source_note_id": "note-one",
                "title": "朗月一号笔记",
                "author_name": "作者一",
                "author_id": "",
                "body_text": "一号笔记正文",
                "fetch_status": "fetched",
            },
            "http://xhslink.com/o/note-two": {
                "source_url": "https://www.xiaohongshu.com/explore/note-two",
                "source_note_id": "note-two",
                "title": "璟园二号笔记",
                "author_name": "作者二",
                "author_id": "",
                "body_text": "二号笔记正文",
                "fetch_status": "fetched",
            },
        }

        async def load_reference_payload(url):
            return payloads[url]

        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(side_effect=load_reference_payload),
        ):
            result = await BatchNurtureService._hydrate_target_note_config(
                {
                    "comment_generation_mode": "off",
                    "target_note_urls": ["http://xhslink.com/o/note-one", "http://xhslink.com/o/note-two"],
                    "target_note_specs": [
                        {
                            "source_url": "http://xhslink.com/o/note-one",
                            "note_id": "note-one",
                            "keyword": "建发朗月",
                        },
                        {
                            "source_url": "http://xhslink.com/o/note-two",
                            "note_id": "note-two",
                            "keyword": "建发璟园",
                        },
                    ],
                }
            )

        self.assertEqual([item["keyword"] for item in result["target_note_specs"]], ["建发朗月", "建发璟园"])
        tasks = BatchNurtureService._merge_search_tasks(result)
        self.assertEqual([task.keyword for task in tasks], ["建发朗月", "建发璟园"])
        self.assertEqual([list(task.target_note_specs)[0]["note_id"] for task in tasks], ["note-one", "note-two"])

    async def test_hydrate_config_with_overrides_hydrates_account_targets(self):
        async def load_reference_payload(url):
            note_id = "note-two" if "note-two" in url else "note-one"
            return {
                "source_url": f"https://www.xiaohongshu.com/explore/{note_id}",
                "source_note_id": note_id,
                "title": f"{note_id} 标题",
                "author_name": f"{note_id} 作者",
                "body_text": f"{note_id} 正文",
                "fetch_status": "fetched",
            }

        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(side_effect=load_reference_payload),
        ):
            result = await BatchNurtureService._hydrate_config_with_overrides(
                {
                    "comment_generation_mode": "off",
                    "target_note_urls": ["http://xhslink.com/o/note-one"],
                    "target_note_specs": [{"source_url": "http://xhslink.com/o/note-one", "keyword": "建发朗月"}],
                    "overrides": [
                        {
                            "account_id": 2,
                            "nurture": {
                                "comment_generation_mode": "off",
                                "target_note_urls": ["http://xhslink.com/o/note-two"],
                                "target_note_specs": [{"source_url": "http://xhslink.com/o/note-two", "keyword": "建发璟园"}],
                            },
                        }
                    ],
                }
            )

        root_tasks = BatchNurtureService._merge_search_tasks(result)
        override_tasks = BatchNurtureService._merge_search_tasks(result["overrides"][0]["nurture"])
        self.assertEqual(root_tasks[0].keyword, "建发朗月")
        self.assertEqual(override_tasks[0].keyword, "建发璟园")
        self.assertEqual(list(root_tasks[0].target_note_specs)[0]["note_id"], "note-one")
        self.assertEqual(list(override_tasks[0].target_note_specs)[0]["note_id"], "note-two")

    async def test_hydrate_target_note_filters_area_comment_not_present_in_note_content(self):
        with mock.patch(
            "app.services.batch_nurture_service.ContentReferenceService.load_reference_payload",
            new=mock.AsyncMock(
                return_value={
                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a0ee43100000000080001ff",
                    "source_note_id": "6a0ee43100000000080001ff",
                    "title": "拆解狮山三冠王：套数面积金额三项第一背后",
                    "author_name": "建发朗云置业顾问陈剑",
                    "body_text": "现房销售+约85%交付率+官方美好交付小区认证，产品分是约4万方实景园林和会所。",
                    "fetch_status": "fetched",
                }
            ),
        ), mock.patch(
            "app.services.batch_nurture_service.ContentAIService.generate_note_comments",
            new=mock.AsyncMock(),
        ) as generate_comments:
            result = await BatchNurtureService._hydrate_target_note_config(
                {
                    "keyword": "建发朗云苏州",
                    "comment_generation_mode": "ai_from_note",
                    "target_note_urls": ["https://www.xiaohongshu.com/discovery/item/6a0ee43100000000080001ff"],
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a0ee43100000000080001ff",
                            "comment_pool": ["85平有吗", "总价预算多少", "交付到几期了"],
                        }
                    ],
                }
            )

        generate_comments.assert_not_awaited()
        spec = result["target_note_specs"][0]
        self.assertEqual(spec["comment_pool"], ["总价预算多少", "交付到几期了"])
        self.assertNotIn("85平有吗", result["comment_pool"])

    def test_target_note_spec_comment_pool_sanitized_in_preserve_search_tasks(self):
        tasks = BatchNurtureService._merge_search_tasks(
            {
                "preserve_search_tasks": True,
                "merge_same_keyword_targets": False,
                "search_tasks": [
                    {
                        "keyword": "建发朗月",
                        "target_users": ["太仓朗月｜黄春平"],
                        "note_title_keywords": ["太仓292㎡天花板"],
                        "target_note_specs": [
                            {
                                "keyword": "建发朗月",
                                "target_users": ["太仓朗月｜黄春平"],
                                "note_title_keywords": ["太仓292㎡天花板"],
                                "comment_pool": ["先存着，等正文补全后再看", "这个292平挺少见"],
                            }
                        ],
                    }
                ],
            }
        )

        self.assertEqual(len(tasks), 1)
        spec = list(tasks[0].target_note_specs)[0]
        self.assertEqual(spec["comment_pool"], ["这个292平挺少见"])

    def test_execution_plan_orders_history_region_before_fallback_region(self):
        planner = BatchNurtureService._build_execution_plan(
            {"concurrent": 2},
            [
                {
                    "account_id": 2,
                    "account_name": "fallback-account",
                    "slot_index": 2,
                    "proxy_region": "",
                    "proxy_city": "",
                    "history_region": "",
                },
                {
                    "account_id": 1,
                    "account_name": "history-account",
                    "slot_index": 1,
                    "proxy_region": "江苏省",
                    "proxy_city": "苏州",
                    "history_region": "江苏省",
                },
            ],
        )
        ordered_ids = planner["ordered_account_ids"]
        self.assertEqual(ordered_ids[0], 1)
        self.assertEqual(ordered_ids[1], 2)

    def test_should_prefer_runtime_device_binding_when_current_device_is_stale(self):
        self.assertTrue(
            BatchNurtureService._should_prefer_runtime_device_binding(
                {
                    "xhs_user_id": "49985406835",
                    "current_cloud_name": None,
                    "current_device_name": "xhs-reg-1776405364-7",
                    "bound_device_name": "xhs-reg-1776405364-7",
                },
                {
                    "cloud_name": "49985406835",
                    "device_name": "49985406835",
                },
                {},
            )
        )
        self.assertFalse(
            BatchNurtureService._should_prefer_runtime_device_binding(
                {
                    "xhs_user_id": "49985406835",
                    "current_cloud_name": "49985406835",
                    "current_device_name": "49985406835",
                    "bound_device_name": "49985406835",
                },
                {
                    "cloud_name": "49985406835",
                    "device_name": "49985406835",
                },
                {},
            )
        )

    def test_resolve_account_specific_config_can_explicitly_clear_inherited_search_fields(self):
        resolved = BatchNurtureService._resolve_account_specific_config(
            {
                "search_tasks": [{"keyword": "默认搜索词"}],
                "random_search_keywords": ["默认随机词"],
                "comment_pool": ["默认评论"],
                "max_comments": 2,
                "overrides": [
                    {
                        "account_id": 7,
                        "nurture": {
                            "enabled": True,
                            "clear_inherited_fields": ["search_tasks", "random_search_keywords", "comment_pool"],
                            "search_tasks": [],
                            "random_search_keywords": [],
                            "comment_pool": [],
                            "max_comments": None,
                        },
                    }
                ],
            },
            7,
        )
        self.assertEqual(resolved["search_tasks"], [])
        self.assertEqual(resolved["random_search_keywords"], [])
        self.assertEqual(resolved["comment_pool"], [])
        self.assertIsNone(resolved["max_comments"])

    async def test_filter_repeated_target_material_accounts_keeps_partial_repeats(self):
        class FakeResult:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class FakeDB:
            def __init__(self, rows):
                self.rows = rows

            async def execute(self, *_args, **_kwargs):
                return FakeResult(self.rows)

        historical_config = {
            "account_ids": [1],
            "search_tasks": [
                {
                    "keyword": "中铁咏月台",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?xsec_token=old",
                            "title": "吴中主城|得房率高达116%的花园平墅",
                        }
                    ],
                }
            ],
        }
        current_config = {
            "search_tasks": [
                {
                    "keyword": "中铁咏月台",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?xsec_token=new",
                            "title": "吴中主城|得房率高达116%的花园平墅",
                        },
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a424b0800000000170082eb?xsec_token=new",
                            "title": "400万级改善天花板",
                        }
                    ],
                }
            ],
        }
        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB(
            [
                (
                    "nurture_old",
                    "completed",
                    "2026-07-04 10:00:00",
                    BatchNurtureService._dump_json(historical_config),
                )
            ]
        )

        selected, skipped = await service._filter_repeated_target_material_accounts(
            [
                {"account_id": 1, "account_name": "已跑账号", "slot_index": 1},
                {"account_id": 2, "account_name": "新账号", "slot_index": 2},
            ],
            current_config,
        )

        self.assertEqual([item["account_id"] for item in selected], [1, 2])
        self.assertEqual(skipped, [])
        self.assertEqual(selected[0]["_repeated_target_material_keys"], ["note:6a44d597000000001c0267d4"])

        filtered_config = {
            **current_config,
            "account_excluded_target_material_keys": {
                "1": selected[0]["_repeated_target_material_keys"],
            },
        }
        resolved = BatchNurtureService._resolve_account_specific_config(filtered_config, 1)
        remaining_keys = BatchNurtureService._target_material_keys(resolved)
        self.assertEqual(remaining_keys, ["note:6a424b0800000000170082eb"])

        with self.assertRaisesRegex(RuntimeError, "都已跑过同一组目标素材"):
            await service._filter_repeated_target_material_accounts(
                [{"account_id": 1, "account_name": "已跑账号", "slot_index": 1}],
                {
                    "search_tasks": [
                        {
                            "keyword": "中铁咏月台",
                            "target_note_specs": [
                                {
                                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?xsec_token=new",
                                    "title": "吴中主城|得房率高达116%的花园平墅",
                                }
                            ],
                        }
                    ],
                },
            )

        service.db = FakeDB(
            [
                (
                    "nurture_old_a",
                    "completed",
                    "2026-07-04 10:00:00",
                    BatchNurtureService._dump_json(historical_config),
                ),
                (
                    "nurture_old_b",
                    "completed",
                    "2026-07-04 11:00:00",
                    BatchNurtureService._dump_json(
                        {
                            "account_ids": [1],
                            "search_tasks": [
                                {
                                    "keyword": "中铁咏月台",
                                    "target_note_specs": [
                                        {
                                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a424b0800000000170082eb?xsec_token=old",
                                            "title": "400万级改善天花板",
                                        }
                                    ],
                                }
                            ],
                        }
                    ),
                ),
            ]
        )
        with self.assertRaisesRegex(RuntimeError, "都已跑过同一组目标素材"):
            await service._filter_repeated_target_material_accounts(
                [{"account_id": 1, "account_name": "已跑账号", "slot_index": 1}],
                current_config,
            )

    async def test_filter_repeated_target_material_accounts_allows_failed_or_cancelled_runs(self):
        class FakeResult:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class FakeDB:
            def __init__(self, rows):
                self.rows = rows

            async def execute(self, *_args, **_kwargs):
                return FakeResult(self.rows)

        target_config = {
            "account_ids": [1],
            "search_tasks": [
                {
                    "keyword": "建发璟园",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=old",
                            "title": "苏州千万级别墅",
                        }
                    ],
                }
            ],
        }
        current_config = {
            "search_tasks": [
                {
                    "keyword": "建发璟园",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=new",
                            "title": "苏州千万级别墅",
                        }
                    ],
                }
            ],
        }
        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB(
            [
                (
                    "nurture_cancelled",
                    "cancelled",
                    "2026-07-04 11:00:00",
                    BatchNurtureService._dump_json(target_config),
                ),
                (
                    "nurture_failed",
                    "failed",
                    "2026-07-04 10:00:00",
                    BatchNurtureService._dump_json(target_config),
                ),
            ]
        )

        selected, skipped = await service._filter_repeated_target_material_accounts(
            [{"account_id": 1, "account_name": "可重测账号", "slot_index": 1}],
            current_config,
        )

        self.assertEqual([item["account_id"] for item in selected], [1])
        self.assertEqual(skipped, [])

    async def test_filter_repeated_target_material_accounts_allows_cancelled_run_after_launch_without_actions(self):
        class FakeResult:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        target_config = {
            "account_ids": [1],
            "search_tasks": [
                {
                    "keyword": "建发璟园",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=old",
                            "title": "苏州千万级别墅",
                        }
                    ],
                }
            ],
        }

        class FakeDB:
            async def execute(self, statement, *_args, **_kwargs):
                sql = str(statement)
                if "FROM task_progress tp" in sql:
                    return FakeResult(
                        [
                            (
                                "cancelled",
                                "launch_nurture",
                                BatchNurtureService._dump_json({"search_tasks": target_config["search_tasks"]}),
                            )
                        ]
                    )
                return FakeResult(
                    [
                        (
                            "nurture_started_then_cancelled",
                            "cancelled",
                            "2026-07-04 10:00:00",
                            BatchNurtureService._dump_json(target_config),
                        )
                    ]
                )

        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB()

        selected, skipped = await service._filter_repeated_target_material_accounts(
            [{"account_id": 1, "account_name": "已启动账号", "slot_index": 1}],
            target_config,
        )

        self.assertEqual([item["account_id"] for item in selected], [1])
        self.assertEqual(skipped, [])

    async def test_filter_repeated_target_material_accounts_blocks_active_runs(self):
        class FakeResult:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class FakeDB:
            async def execute(self, *_args, **_kwargs):
                return FakeResult(
                    [
                        (
                            "nurture_running",
                            "running",
                            "2026-07-04 11:00:00",
                            BatchNurtureService._dump_json(
                                {
                                    "account_ids": [1],
                                    "search_tasks": [
                                        {
                                            "keyword": "建发璟园",
                                            "target_note_specs": [
                                                {
                                                    "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=old",
                                                    "title": "苏州千万级别墅",
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ),
                        )
                    ]
                )

        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB()

        with self.assertRaisesRegex(RuntimeError, "都已跑过同一组目标素材"):
            await service._filter_repeated_target_material_accounts(
                [{"account_id": 1, "account_name": "运行中账号", "slot_index": 1}],
                {
                    "search_tasks": [
                        {
                            "keyword": "建发璟园",
                            "target_note_specs": [
                                {
                                    "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=new",
                                    "title": "苏州千万级别墅",
                                }
                            ],
                        }
                    ],
                },
            )

    async def test_filter_repeated_target_material_failed_run_uses_attempted_progress_only(self):
        class FakeResult:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class FakeDB:
            async def execute(self, statement, *_args, **_kwargs):
                sql = str(statement)
                if "SELECT tpl.payload" in sql:
                    return FakeResult(
                        [
                            (
                                BatchNurtureService._dump_json(
                                    {
                                        "nurture": {
                                            "search_task_progress": [
                                                {
                                                    "keyword": "中铁咏月台",
                                                    "exhausted": True,
                                                    "target_note_specs": [
                                                        {
                                                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?xsec_token=old",
                                                            "processed_count": 0,
                                                        }
                                                    ],
                                                }
                                            ]
                                        }
                                    }
                                ),
                            )
                        ]
                    )
                return FakeResult(
                    [
                        (
                            "nurture_failed_partial",
                            "failed",
                            "2026-07-04 10:00:00",
                            BatchNurtureService._dump_json(
                                {
                                    "account_ids": [1],
                                    "search_tasks": [
                                        {
                                            "keyword": "中铁咏月台",
                                            "target_note_specs": [
                                                {
                                                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?xsec_token=old",
                                                },
                                                {
                                                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a424b0800000000170082eb?xsec_token=old",
                                                },
                                            ],
                                        }
                                    ],
                                }
                            ),
                        )
                    ]
                )

        current_config = {
            "search_tasks": [
                {
                    "keyword": "中铁咏月台",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?xsec_token=new",
                        },
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a424b0800000000170082eb?xsec_token=new",
                        },
                    ],
                }
            ],
        }
        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB()

        selected, skipped = await service._filter_repeated_target_material_accounts(
            [{"account_id": 1, "account_name": "部分失败账号", "slot_index": 1}],
            current_config,
        )

        self.assertEqual(skipped, [])
        self.assertEqual(selected[0]["_repeated_target_material_keys"], ["note:6a44d597000000001c0267d4"])
        resolved = BatchNurtureService._resolve_account_specific_config(
            {
                **current_config,
                "account_excluded_target_material_keys": {
                    "1": selected[0]["_repeated_target_material_keys"],
                },
            },
            1,
        )
        self.assertEqual(BatchNurtureService._target_material_keys(resolved), ["note:6a424b0800000000170082eb"])

    async def test_filter_repeated_target_material_accounts_ignores_cancelled_action_without_progress(self):
        class FakeResult:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class FakeDB:
            async def execute(self, statement, *_args, **_kwargs):
                sql = str(statement)
                if "FROM task_progress tp" in sql:
                    return FakeResult(
                        [
                            (
                                "cancelled",
                                BatchNurtureService._dump_json(
                                    {
                                        "nurture": {
                                            "action_counts": {
                                                "like_note": 1,
                                                "collect_note": 1,
                                            }
                                        }
                                    }
                                ),
                            )
                        ]
                    )
                return FakeResult(
                    [
                        (
                            "nurture_cancelled_with_action",
                            "cancelled",
                            "2026-07-04 10:00:00",
                            BatchNurtureService._dump_json(
                                {
                                    "account_ids": [1],
                                    "search_tasks": [
                                        {
                                            "keyword": "建发璟园",
                                            "target_note_specs": [
                                                {
                                                    "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=old",
                                                    "title": "苏州千万级别墅",
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ),
                        )
                    ]
                )

        current_config = {
            "search_tasks": [
                {
                    "keyword": "建发璟园",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/68b9357a000000001c035d75?xsec_token=new",
                            "title": "苏州千万级别墅",
                        }
                    ],
                }
            ],
        }
        service = BatchNurtureService.__new__(BatchNurtureService)
        service.db = FakeDB()

        selected, skipped = await service._filter_repeated_target_material_accounts(
            [
                {"account_id": 1, "account_name": "已动作账号", "slot_index": 1},
                {"account_id": 2, "account_name": "新账号", "slot_index": 2},
            ],
            current_config,
        )

        self.assertEqual([item["account_id"] for item in selected], [1, 2])
        self.assertEqual(skipped, [])

    def test_determine_final_batch_status_marks_partial_failures(self):
        self.assertEqual(
            BatchNurtureService._determine_final_batch_status(
                3,
                1,
                0,
                cancel_requested=False,
            ),
            "completed_with_failures",
        )
        self.assertEqual(
            BatchNurtureService._determine_final_batch_status(
                3,
                0,
                0,
                cancel_requested=False,
            ),
            "completed",
        )

    def test_nurture_recovery_log_runtime_disables_repeat_restore(self):
        logs = [
            {
                "account_id": 170,
                "stage": "launch_nurture",
                "status": "running",
                "payload": {
                    "search_tasks": [{"keyword": "建发朗月"}],
                },
            },
            {
                "account_id": 170,
                "stage": "prepare_target",
                "status": "running",
                "payload": {
                    "target": {
                        "account_id": 170,
                        "slot_index": 3,
                        "local_index": 3,
                        "cloud_name": "xhs-regbackup-slot3",
                        "host_ip": "192.168.2.156",
                        "source_host_ip": "192.168.2.156",
                        "api_port": 30201,
                        "adb_port": 30200,
                        "runtime_ip": "10.6.157.4",
                        "order_id": 3352244,
                        "restore_required": True,
                    },
                    "runtime_target": {
                        "cloud_name": "xhs-regbackup-slot3",
                        "slot": 3,
                        "local_index": 3,
                        "host_ip": "192.168.2.156",
                        "source_host_ip": "192.168.2.156",
                        "runtime_ip": "10.6.157.4",
                        "api_port": 30201,
                        "adb_port": 30200,
                        "device_id": 135,
                    },
                },
            },
        ]

        runtime_by_account = BatchNurtureService._latest_runtime_target_from_logs(logs)

        self.assertEqual(runtime_by_account[170]["cloud_name"], "xhs-regbackup-slot3")
        self.assertEqual(runtime_by_account[170]["slot_index"], 3)
        self.assertEqual(runtime_by_account[170]["adb_port"], 30200)
        self.assertFalse(runtime_by_account[170]["restore_required"])

        merged = BatchNurtureService._merge_planned_target_data(
            [
                {
                    "account_id": 170,
                    "account_name": "周雅慧",
                    "restore_required": True,
                    "backup_archive_path": "/tmp/backup.tar.gz",
                    "proxy_region": "江苏省",
                }
            ],
            [
                {
                    "account_id": 170,
                    "restore_required": False,
                    "slot_index": 3,
                    "local_index": 3,
                    "cloud_name": "xhs-regbackup-slot3",
                    "device_id": 135,
                    "order_id": 3352244,
                    "host_ip": "192.168.2.156",
                    "source_host_ip": "192.168.2.156",
                    "api_port": 30201,
                    "adb_port": 30200,
                    "runtime_ip": "10.6.157.4",
                }
            ],
        )

        self.assertFalse(merged[0]["restore_required"])
        self.assertEqual(merged[0]["cloud_name"], "xhs-regbackup-slot3")
        self.assertEqual(merged[0]["device_id"], 135)
        self.assertEqual(merged[0]["order_id"], 3352244)

    def test_nurture_recovery_does_not_skip_unfinished_restore(self):
        logs = [
            {
                "account_id": 170,
                "stage": "prepare_target",
                "status": "running",
                "payload": {
                    "target": {
                        "account_id": 170,
                        "slot_index": 3,
                        "cloud_name": "xhs-regbackup-slot3",
                        "host_ip": "192.168.2.156",
                        "api_port": 30201,
                        "adb_port": 30200,
                    }
                },
            }
        ]

        self.assertEqual(BatchNurtureService._latest_runtime_target_from_logs(logs), {})

    def test_nurture_resume_config_overrides_stored_restore_plan(self):
        effective = BatchNurtureService._resolve_effective_run_config(
            {
                "account_ids": [170],
                "planned_targets": [
                    {
                        "account_id": 170,
                        "restore_required": True,
                        "backup_archive_path": "/tmp/backup.tar.gz",
                    }
                ],
                "search_tasks": [{"keyword": "建发朗月"}],
            },
            {
                "_resume_after_restart": True,
                "planned_targets": [
                    {
                        "account_id": 170,
                        "restore_required": False,
                        "slot_index": 3,
                        "cloud_name": "xhs-regbackup-slot3",
                        "host_ip": "192.168.2.156",
                        "api_port": 30201,
                        "adb_port": 30200,
                    }
                ],
            },
        )

        self.assertEqual(effective["search_tasks"], [{"keyword": "建发朗月"}])
        self.assertFalse(effective["planned_targets"][0]["restore_required"])
        self.assertEqual(effective["planned_targets"][0]["cloud_name"], "xhs-regbackup-slot3")

    async def test_update_batch_status_progress_counts_cancelled_tasks(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)

        class FakeSession:
            def __init__(self):
                self.executed = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def execute(self, _statement, params):
                self.executed.append(params)

            async def commit(self):
                return None

        fake_session = FakeSession()

        with mock.patch.object(
            batch_nurture_service_module,
            "AsyncSessionLocal",
            return_value=fake_session,
        ), mock.patch.object(
            cache_service,
            "delete",
            new=mock.AsyncMock(return_value=None),
        ):
            await service._update_batch_status(
                "nurture_progress_test",
                "cancelled",
                success_count=2,
                failed_count=1,
                cancelled_count=3,
            )

        self.assertEqual(fake_session.executed[-1]["progress_percentage"], 100)

    async def test_update_batch_status_treats_partial_failures_as_terminal(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)

        class FakeSession:
            def __init__(self):
                self.statements = []
                self.executed = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def execute(self, statement, params):
                self.statements.append(str(statement))
                self.executed.append(params)

            async def commit(self):
                return None

        fake_session = FakeSession()

        with mock.patch.object(
            batch_nurture_service_module,
            "AsyncSessionLocal",
            return_value=fake_session,
        ), mock.patch.object(
            cache_service,
            "delete",
            new=mock.AsyncMock(return_value=None),
        ):
            await service._update_batch_status(
                "nurture_partial_failure_test",
                "completed_with_failures",
                success_count=2,
                failed_count=1,
            )

        self.assertEqual(fake_session.executed[-1]["progress_percentage"], 100)
        self.assertIn("completed_at = CURRENT_TIMESTAMP", fake_session.statements[-1])

    async def test_register_running_progress_does_not_regress_or_keep_completed_at(self):
        service = BatchRegisterService(db=None)
        self.addAsyncCleanup(service.close)

        class FakeSession:
            def __init__(self):
                self.calls = 0
                self.statements = []
                self.executed = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def execute(self, statement, params):
                self.calls += 1
                self.statements.append(str(statement))
                self.executed.append(params)
                if self.calls == 1:
                    return SimpleNamespace(fetchone=lambda: ("running", 78))
                if self.calls == 3:
                    return SimpleNamespace(fetchone=lambda: (79.0,))
                if self.calls == 2:
                    return SimpleNamespace(fetchone=lambda: (3, 1, 0, 2, 66.0))
                return SimpleNamespace(fetchone=lambda: None)

            async def commit(self):
                return None

        fake_session = FakeSession()

        with mock.patch.object(
            batch_register_service_module,
            "AsyncSessionLocal",
            return_value=fake_session,
        ), mock.patch.object(
            cache_service,
            "delete",
            new=mock.AsyncMock(return_value=None),
        ):
            await service._update_task_progress(
                "register_progress_regression_test",
                12,
                "running",
                33,
                "一键新机前切换机型",
            )

        progress_update_params = next(
            params
            for statement, params in zip(fake_session.statements, fake_session.executed)
            if "UPDATE task_progress" in statement
        )
        batch_update_params = fake_session.executed[-1]
        self.assertEqual(progress_update_params["progress"], 78)
        self.assertIn("completed_at = NULL", "".join(fake_session.statements))
        self.assertEqual(batch_update_params["progress_percentage"], 79.0)

    def test_proxy_assignment_error_monthly_quota_exhausted_is_not_retryable(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        self.assertFalse(
            pipeline._is_retryable_proxy_assignment_error(
                "沧海实时换 IP 失败: 杭州22-300M(峰值) => 月卡调换额度已用完，次月重置"
            )
        )

    def test_proxy_assignment_error_old_ip_is_not_retryable(self):
        pipeline = XHSRegistrationPipeline(db=None)
        self.addAsyncCleanup(pipeline.host_api.close)
        self.assertFalse(
            pipeline._is_retryable_proxy_assignment_error(
                "沧海实时换 IP 失败: 调换后仍返回旧 IP: ['36.212.23.40']"
            )
        )

    def test_proxy_quota_exhausted_error_detection(self):
        self.assertTrue(
            BatchNurtureService._is_proxy_quota_exhausted_error(
                "沧海实时换 IP 失败: 杭州22-300M(峰值) => 月卡调换额度已用完，次月重置"
            )
        )
        self.assertFalse(
            BatchNurtureService._is_proxy_quota_exhausted_error(
                "沧海实时换 IP 失败: 调换后仍返回旧 IP: ['36.212.23.40']"
            )
        )

    def test_ui_preflight_local_retry_error_detection(self):
        self.assertTrue(
            BatchNurtureService._should_retry_ui_preflight_locally(
                "云机 UI 异常：Couldn't get focused app"
            )
        )
        self.assertTrue(
            BatchNurtureService._should_retry_ui_preflight_locally(
                "调用超时: connect_device > 45.0s"
            )
        )
        self.assertTrue(
            BatchNurtureService._should_retry_ui_preflight_locally(
                "云机 UI 异常：device offline"
            )
        )
        self.assertTrue(
            BatchNurtureService._should_restart_cloud_for_ui_error(
                "device offline <- device offline"
            )
        )
        self.assertFalse(
            BatchNurtureService._should_retry_ui_preflight_locally(
                "订单代理租约占用"
            )
        )

    async def test_request_cancel_is_cooperative_for_active_workers(self):
        batch_id = "nurture_cancel_test"
        current_task = asyncio.current_task()
        self.assertIsNotNone(current_task)

        async def _dummy_worker():
            await asyncio.sleep(10)

        worker = asyncio.create_task(_dummy_worker())
        BatchNurtureService._register_active_tasks(batch_id, [current_task, worker])
        self.addAsyncCleanup(BatchNurtureService._unregister_active_tasks, batch_id)
        self.addAsyncCleanup(BatchNurtureService._clear_cancel_request, batch_id)
        try:
            self.assertTrue(BatchNurtureService.request_cancel(batch_id, exclude_current=True))
            await asyncio.sleep(0)
            self.assertFalse(current_task.cancelled())
            self.assertFalse(worker.cancelled())
            self.assertTrue(BatchNurtureService._is_cancel_requested(batch_id))
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            BatchNurtureService._unregister_active_tasks(batch_id)
            BatchNurtureService._clear_cancel_request(batch_id)

    async def test_prepare_proxy_defaults_to_single_ip_exchange_attempt_for_nurture(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        captured_config = {}

        class FakeCanghaiClient:
            def get_current_child_proxy(self, order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "area_name": "江苏省",
                    "node_title": "苏州-100M",
                }

            def close(self):
                return None

        async def fake_assign_proxy(_self, _target, config):
            captured_config.update(config)
            return {
                "ip": "36.212.23.69",
                "port": 9555,
                "username": "demo",
                "password": "demo",
                "previous_proxy_ip": "36.212.23.69",
            }

        with mock.patch.object(
            batch_nurture_service_module,
            "build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=fake_assign_proxy,
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=[]),
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=mock.AsyncMock(return_value={"success": True, "attempts_used": 1, "error": None}),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 1,
                    "device_id": 1,
                    "cloud_instance_id": 1,
                    "cloud_name": "slot-1-cloud",
                    "current_ip": "36.212.23.69",
                    "ip_history": [],
                    "order_id": 1134191,
                    "proxy_region": "江苏省",
                    "proxy_city": "",
                },
                {
                    "cloud_name": "slot-1-cloud",
                    "slot": 1,
                    "host_ip": "192.168.2.125",
                    "api_port": 30001,
                    "adb_port": 30000,
                },
                {"proxy_provider": "canghaiip", "allow_reuse_current_proxy": False},
                batch_id="nurture_test",
                account_id=1,
            )

        self.assertEqual(result["ip"], "36.212.23.69")
        self.assertEqual(captured_config["proxy_selection_attempts"], 1)
        self.assertEqual(captured_config["canghaiip_exchange_attempts"], 1)
        self.assertTrue(captured_config["proxy_retry_only_on_speedtest"])

    async def test_prepare_proxy_blocks_recent_old_ip_cooldown_before_retrying(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        order_id = 1134191

        class FakeCanghaiClient:
            def get_current_child_proxy(self, _order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "area_name": "江苏省",
                    "node_title": "苏州-100M",
                }

            def close(self):
                return None

        assign_proxy = mock.AsyncMock()
        await service._set_proxy_old_ip_cooldown(
            order_id,
            batch_id="nurture_prev",
            account_id=219,
            previous_proxy_ip="36.212.23.99",
            current_ip="36.212.23.99",
            reason="调换后仍返回旧 IP",
            ttl_seconds=300,
        )
        self.addAsyncCleanup(service._clear_proxy_old_ip_cooldown, order_id)

        with mock.patch.object(
            batch_nurture_service_module,
            "build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.12,
                "best_download_kbps": 420.0,
                "speedtest_error": None,
            },
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=assign_proxy,
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=["36.212.23.69"]),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            with self.assertRaisesRegex(RuntimeError, "已进入冷却"):
                await service._prepare_proxy_and_location(
                    {
                        "account_id": 1,
                        "device_id": 1,
                        "cloud_instance_id": 1,
                        "cloud_name": "slot-1-cloud",
                        "current_ip": "36.212.23.69",
                        "ip_history": [],
                        "order_id": order_id,
                        "proxy_region": "江苏省",
                        "proxy_city": "",
                    },
                    {
                        "cloud_name": "slot-1-cloud",
                        "host_ip": "192.168.2.125",
                        "api_port": 30001,
                        "adb_port": 30000,
                    },
                    {"proxy_provider": "canghaiip", "allow_reuse_current_proxy": False},
                    batch_id="nurture_test",
                    account_id=1,
                )

        assign_proxy.assert_not_awaited()

    async def test_prepare_proxy_reuses_runtime_active_proxy_when_same_cloud_ip_is_still_healthy(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        order_id = 1134191

        class FakeCanghaiClient:
            def get_current_child_proxy(self, _order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "area_name": "江苏省",
                    "node_title": "苏州-100M",
                }

            def close(self):
                return None

        assign_proxy = mock.AsyncMock()
        sync_fingerprint = mock.AsyncMock(
            return_value={
                "success": True,
                "attempts_used": 1,
                "message": "定位与指纹同步完成",
            }
        )
        await service._set_proxy_old_ip_cooldown(
            order_id,
            batch_id="nurture_prev",
            account_id=219,
            previous_proxy_ip="36.212.23.99",
            current_ip="36.212.23.99",
            reason="调换后仍返回旧 IP",
            ttl_seconds=300,
        )
        self.addAsyncCleanup(service._clear_proxy_old_ip_cooldown, order_id)

        with mock.patch.object(
            batch_nurture_service_module,
            "build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.16,
                "best_download_kbps": 380.0,
                "speedtest_error": None,
            },
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=assign_proxy,
        ), mock.patch.object(
            service,
            "_query_runtime_active_proxy",
            new=mock.AsyncMock(
                return_value={
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "addr": "socks5://demo:demo@36.212.23.69:9555",
                    "status_result": {"status": 1},
                }
            ),
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=sync_fingerprint,
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=[]),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 1,
                    "device_id": 1,
                    "cloud_instance_id": 1,
                    "cloud_name": "slot-1-cloud",
                    "current_ip": "36.212.23.69",
                    "ip_history": ["36.212.23.69"],
                    "order_id": order_id,
                    "proxy_region": "江苏省",
                    "proxy_city": "",
                },
                {
                    "cloud_name": "slot-1-cloud",
                    "host_ip": "192.168.2.125",
                    "api_port": 30001,
                    "adb_port": 30000,
                },
                {"proxy_provider": "canghaiip"},
                batch_id="nurture_test",
                account_id=1,
            )

        self.assertEqual(result["ip"], "36.212.23.69")
        self.assertEqual(result["source"], "runtime_active_proxy_fast_path")
        self.assertTrue(result["reused_runtime_active_proxy"])
        assign_proxy.assert_not_awaited()
        sync_fingerprint.assert_awaited_once()

    async def test_prepare_proxy_reuses_benfu_runtime_proxy_after_restore(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        assign_proxy = mock.AsyncMock()
        sync_fingerprint = mock.AsyncMock(
            return_value={
                "success": False,
                "attempts_used": 1,
                "message": "定位/指纹同步异常，已继续养号",
                "error": "代理缺少经纬度",
            }
        )

        with mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.18,
                "best_download_kbps": 420.0,
                "speedtest_error": None,
            },
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=assign_proxy,
        ), mock.patch.object(
            service,
            "_query_runtime_active_proxy",
            new=mock.AsyncMock(
                return_value={
                    "ip": "171.111.197.113",
                    "port": 9125,
                    "username": "3352245",
                    "password": "demo",
                    "addr": "socks5://3352245:demo@171.111.197.113:9125",
                    "status_result": {"status": 1},
                }
            ),
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=sync_fingerprint,
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=[]),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 339,
                    "device_id": 10,
                    "cloud_instance_id": 3283372,
                    "cloud_name": "xhs-regbackup-slot4",
                    "restore_required": True,
                    "current_ip": "171.111.197.113",
                    "ip_history": ["171.111.197.113"],
                    "order_id": None,
                    "proxy_region": "广西",
                    "proxy_city": "柳州",
                },
                {
                    "cloud_name": "xhs-regbackup-slot4",
                    "host_ip": "192.168.2.156",
                    "api_port": 30010,
                    "adb_port": 30009,
                },
                {"proxy_provider": "benfuip", "allow_reuse_current_proxy": True},
                batch_id="nurture_test",
                account_id=339,
            )

        self.assertEqual(result["ip"], "171.111.197.113")
        self.assertEqual(result["source"], "runtime_active_proxy_fast_path")
        self.assertEqual(result["proxy_provider"], "benfuip")
        self.assertTrue(result["reused_runtime_active_proxy"])
        self.assertFalse(result["_fingerprint_sync_ok"])
        assign_proxy.assert_not_awaited()
        sync_fingerprint.assert_awaited_once()

    async def test_prepare_proxy_does_not_reuse_runtime_active_proxy_when_speedtest_fails(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        order_id = 1134191

        class FakeCanghaiClient:
            def get_current_child_proxy(self, _order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "area_name": "江苏省",
                    "node_title": "苏州-100M",
                }

            def close(self):
                return None

        sync_fingerprint = mock.AsyncMock(
            return_value={
                "success": True,
                "attempts_used": 1,
                "message": "定位与指纹同步完成",
            }
        )
        assign_proxy = mock.AsyncMock(
            return_value={
                "ip": "36.212.23.88",
                "port": 9555,
                "username": "demo",
                "password": "demo",
                "previous_proxy_ip": "36.212.23.69",
            }
        )

        with mock.patch.object(
            batch_nurture_service_module,
            "build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": False,
                "speedtest_error": "curl rc=97",
            },
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=assign_proxy,
        ), mock.patch.object(
            service,
            "_query_runtime_active_proxy",
            new=mock.AsyncMock(
                return_value={
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "addr": "socks5://demo:demo@36.212.23.69:9555",
                    "status_result": {"status": 1},
                }
            ),
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=sync_fingerprint,
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=[]),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 1,
                    "device_id": 1,
                    "cloud_instance_id": 1,
                    "cloud_name": "slot-1-cloud",
                    "current_ip": "36.212.23.69",
                    "ip_history": [],
                    "order_id": order_id,
                    "proxy_region": "江苏省",
                    "proxy_city": "",
                },
                {
                    "cloud_name": "slot-1-cloud",
                    "host_ip": "192.168.2.125",
                    "api_port": 30001,
                    "adb_port": 30000,
                },
                {"proxy_provider": "canghaiip"},
                batch_id="nurture_test",
                account_id=1,
            )

        self.assertEqual(result["ip"], "36.212.23.88")
        self.assertFalse(result.get("reused_runtime_active_proxy", False))
        assign_proxy.assert_awaited_once()
        sync_fingerprint.assert_awaited_once()

    async def test_prepare_proxy_reuses_target_current_ip_when_runtime_proxy_status_is_unavailable(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        order_id = 1134191

        class FakeCanghaiClient:
            def get_current_child_proxy(self, _order_id, *, cid=None):
                return {
                    "id": order_id,
                    "order_id": order_id,
                    "ip": "36.212.23.69",
                    "port": 9555,
                    "username": "demo",
                    "password": "demo",
                    "area_name": "江苏省",
                    "node_title": "苏州-100M",
                }

            def close(self):
                return None

        assign_proxy = mock.AsyncMock()
        sync_fingerprint = mock.AsyncMock(
            return_value={
                "success": True,
                "attempts_used": 1,
                "message": "定位与指纹同步完成",
            }
        )
        await service._set_proxy_old_ip_cooldown(
            order_id,
            batch_id="nurture_prev",
            account_id=219,
            previous_proxy_ip="36.212.23.99",
            current_ip="36.212.23.99",
            reason="调换后仍返回旧 IP",
            ttl_seconds=300,
        )
        self.addAsyncCleanup(service._clear_proxy_old_ip_cooldown, order_id)

        with mock.patch.object(
            batch_nurture_service_module,
            "build_canghaiip_client_from_settings",
            return_value=FakeCanghaiClient(),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.16,
                "best_download_kbps": 380.0,
                "speedtest_error": None,
            },
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=assign_proxy,
        ), mock.patch.object(
            service,
            "_query_runtime_active_proxy",
            new=mock.AsyncMock(return_value={}),
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=sync_fingerprint,
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=[]),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 1,
                    "device_id": 1,
                    "cloud_instance_id": 1,
                    "cloud_name": "slot-1-cloud",
                    "current_ip": "36.212.23.69",
                    "ip_history": [],
                    "order_id": order_id,
                    "proxy_region": "江苏省",
                    "proxy_city": "",
                },
                {
                    "cloud_name": "slot-1-cloud",
                    "host_ip": "192.168.2.125",
                    "api_port": 30001,
                    "adb_port": 30000,
                },
                {"proxy_provider": "canghaiip"},
                batch_id="nurture_test",
                account_id=1,
            )

        self.assertEqual(result["ip"], "36.212.23.69")
        self.assertEqual(result["source"], "target_current_ip_fast_path")
        self.assertTrue(result["reused_target_current_ip"])
        assign_proxy.assert_not_awaited()
        sync_fingerprint.assert_awaited_once()

    async def test_resolve_benfuip_ipids_discovers_all_live_lines_when_not_explicitly_configured(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)

        class FakeBenFuClient:
            def list_lines(self, pt='socks5'):
                return [
                    {"ipid": "3172200"},
                    {"ipid": "3174297"},
                    {"ipid": "3174298"},
                    {"ipid": "3174299"},
                    {"ipid": "3174300"},
                    {"ipid": "3174301"},
                    {"ipid": "3174302"},
                ]

            def close(self):
                return None

        with mock.patch.object(
            batch_nurture_service_module,
            "build_benfuip_client_from_settings",
            return_value=FakeBenFuClient(),
        ):
            ipids = await service._resolve_benfuip_ipids({})

        self.assertEqual(
            ipids,
            ["3172200", "3174297", "3174298", "3174299", "3174300", "3174301", "3174302"],
        )

    async def test_collect_benfuip_candidates_marks_live_exchange_source(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed = False

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or line.get("host") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "苏州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                if self.changed:
                    return {
                        "host": "s55217.ips5.vip",
                        "port": "9125",
                        "ipid": ipid,
                        "pwd": "secret",
                        "outip": "114.216.204.99",
                        "cityid": "1396",
                        "cityname": "P苏州电信拨号",
                    }
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.75",
                    "cityid": "1396",
                    "cityname": "P苏州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed = True
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=FakeBenFuClient(),
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "benfuip_live_exchange": True,
                    "benfuip_change_cityid": 1396,
                }
            )

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["source"], "live_exchange")
        self.assertEqual(candidates[0]["previous_proxy_ip"], "114.216.204.75")
        self.assertEqual(candidates[0]["ip"], "114.216.204.99")
        self.assertEqual(candidates[0]["exchange_cityid"], "1396")

    async def test_collect_benfuip_candidates_waits_for_new_ip_after_live_exchange(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed = False
                self.post_change_reads = 0

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or line.get("host") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "苏州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                if not self.changed:
                    outip = "114.216.204.75"
                else:
                    self.post_change_reads += 1
                    outip = "114.216.204.75" if self.post_change_reads == 1 else "114.216.204.99"
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": outip,
                    "cityid": "1396",
                    "cityname": "P苏州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed = True
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "benfuip_live_exchange": True,
                    "benfuip_change_cityid": 1396,
                    "require_new_proxy_ip": True,
                    "benfuip_exchange_verify_attempts": 2,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(candidates[0]["previous_proxy_ip"], "114.216.204.75")
        self.assertEqual(candidates[0]["ip"], "114.216.204.99")
        self.assertEqual(client.post_change_reads, 2)

    async def test_collect_benfuip_candidates_auto_enables_exchange_when_current_region_mismatches(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed = False
                self.changed_cityids = []

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or line.get("host") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "浙江省" if not self.changed else "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "杭州" if not self.changed else "苏州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.99" if self.changed else "114.216.204.75",
                    "cityid": "290" if not self.changed else "1396",
                    "cityname": "P杭州电信拨号" if not self.changed else "P苏州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed = True
                self.changed_cityids.append(cityid)
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州市"],
                    "require_proxy_region_match": True,
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(client.changed_cityids, [1396])
        self.assertEqual(candidates[0]["ip"], "114.216.204.99")
        self.assertEqual(candidates[0]["exchange_cityid"], "1396")

    async def test_collect_benfuip_candidates_auto_enables_exchange_when_old_ip_is_excluded(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed = False

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "苏州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.99" if self.changed else "114.216.204.75",
                    "cityid": "1396",
                    "cityname": "P苏州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed = True
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=FakeBenFuClient(),
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州市"],
                    "require_proxy_region_match": True,
                    "require_new_proxy_ip": True,
                    "exclude_proxy_ips": ["114.216.204.75"],
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(candidates[0]["previous_proxy_ip"], "114.216.204.75")
        self.assertEqual(candidates[0]["ip"], "114.216.204.99")

    async def test_collect_benfuip_candidates_reuses_fresh_current_target_region_ip(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed_cityids = []

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "苏州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.75",
                    "cityid": "1396",
                    "cityname": "P苏州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed_cityids.append(cityid)
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州市"],
                    "require_proxy_region_match": True,
                    "benfuip_live_exchange": True,
                    "require_new_proxy_ip": True,
                    "exclude_proxy_ips": ["114.216.204.60"],
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(client.changed_cityids, [])
        self.assertEqual(candidates[0]["source"], "current_fresh_target_region")
        self.assertEqual(candidates[0]["previous_proxy_ip"], "114.216.204.75")
        self.assertEqual(candidates[0]["ip"], "114.216.204.75")

    async def test_collect_benfuip_candidates_reuses_current_region_when_city_is_auto_selected(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed_cityids = []

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "南京",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "117.62.232.169",
                    "cityid": "934",
                    "cityname": "P南京电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed_cityids.append(cityid)
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3172200"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州"],
                    "selected_proxy_city_is_explicit": False,
                    "require_proxy_region_match": True,
                    "benfuip_live_exchange": True,
                    "require_new_proxy_ip": True,
                    "exclude_proxy_ips": ["114.216.204.60"],
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(client.changed_cityids, [])
        self.assertEqual(candidates[0]["source"], "current_fresh_target_region")
        self.assertEqual(candidates[0]["ip"], "117.62.232.169")

    async def test_collect_benfuip_candidates_rotates_region_cityid_when_city_is_auto_selected(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed_cityids = []

            def line_to_proxy_candidate(self, line, *, pt=None):
                cityid = str(line.get("cityid") or "").strip()
                provider_city_label = "南京" if cityid == "1167" else "苏州"
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": provider_city_label,
                    "cityid": cityid,
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                if not self.changed_cityids:
                    outip = "114.216.204.75"
                    cityid = "1396"
                    cityname = "P苏州电信拨号"
                else:
                    cityid = str(self.changed_cityids[-1])
                    outip = "117.62.238.131" if cityid == "1167" else "114.216.204.99"
                    cityname = "T南京天翼云一区" if cityid == "1167" else "P苏州电信拨号"
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": outip,
                    "cityid": cityid,
                    "cityname": cityname,
                }

            def change_city(self, ipid, cityid=0):
                self.changed_cityids.append(cityid)
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ), mock.patch.object(
            xhs_registration_pipeline_module,
            "resolve_benfu_cityids_by_region",
            return_value=[1167, 1396],
        ), mock.patch.object(
            xhs_registration_pipeline_module.random,
            "choice",
            return_value=1167,
        ):
            candidates = await pipeline._collect_benfuip_proxy_candidates(
                {
                    "proxy_provider": "benfuip",
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174302"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州市"],
                    "selected_proxy_city_is_explicit": False,
                    "require_proxy_region_match": True,
                    "benfuip_live_exchange": True,
                    "require_new_proxy_ip": True,
                    "exclude_proxy_ips": ["114.216.204.75"],
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(client.changed_cityids, [1167])
        self.assertEqual(candidates[0]["ip"], "117.62.238.131")
        self.assertEqual(candidates[0]["exchange_cityid"], "1167")
        self.assertEqual(candidates[0]["provider_region"], "江苏省")

    async def test_collect_benfuip_candidates_keeps_cityid_zero_inside_target_region(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed_cityids = []

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "浙江省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "杭州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.75",
                    "cityid": "290",
                    "cityname": "P杭州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed_cityids.append(cityid)
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ):
            await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州市"],
                    "require_proxy_region_match": True,
                    "benfuip_live_exchange": True,
                    "benfuip_change_cityid": 0,
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(len(client.changed_cityids), 1)
        self.assertIn(client.changed_cityids[0], xhs_registration_pipeline_module.resolve_benfu_cityids_by_region(["江苏省"]))
        self.assertNotEqual(client.changed_cityids[0], 0)

    async def test_collect_benfuip_candidates_respects_global_random_cityid_zero_without_region(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def __init__(self):
                self.changed_cityids = []

            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "provider_country": "中国",
                    "provider_region": "浙江省",
                    "provider_city": str(line.get("cityname") or "").strip(),
                    "provider_city_label": "杭州",
                    "cityid": str(line.get("cityid") or "").strip(),
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                    "raw_line": dict(line),
                    "order_id": int(line.get("ipid") or 0),
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.75",
                    "cityid": "290",
                    "cityname": "P杭州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                self.changed_cityids.append(cityid)
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        client = FakeBenFuClient()
        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=client,
        ):
            await pipeline._collect_benfuip_proxy_candidates(
                {
                    "benfuip_proxy_type": "socks5",
                    "benfuip_ipids": ["3174298"],
                    "benfuip_live_exchange": True,
                    "benfuip_change_cityid": 0,
                    "benfuip_exchange_verify_attempts": 1,
                    "benfuip_exchange_verify_delay_seconds": 0,
                }
            )

        self.assertEqual(client.changed_cityids, [0])

    async def test_collect_benfuip_candidates_rejects_unchanged_ip_when_new_required(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        class FakeBenFuClient:
            def line_to_proxy_candidate(self, line, *, pt=None):
                return {
                    "ip": str(line.get("outip") or "").strip(),
                    "endpoint_host": str(line.get("host") or "").strip(),
                    "port": int(line.get("port") or 0),
                    "username": str(line.get("ipid") or "").strip(),
                    "password": str(line.get("pwd") or "").strip(),
                    "protocol": pt or "socks5",
                    "ipid": str(line.get("ipid") or "").strip(),
                    "source": "benfuip_list",
                }

            def get_line(self, ipid, pt='socks5'):
                return {
                    "host": "s55217.ips5.vip",
                    "port": "9125",
                    "ipid": ipid,
                    "pwd": "secret",
                    "outip": "114.216.204.75",
                    "cityid": "1396",
                    "cityname": "P苏州电信拨号",
                }

            def change_city(self, ipid, cityid=0):
                return {"ipid": ipid, "cityid": cityid}

            def close(self):
                return None

        with mock.patch.object(
            xhs_registration_pipeline_module,
            "build_benfuip_client_from_settings",
            return_value=FakeBenFuClient(),
        ):
            with self.assertRaisesRegex(RuntimeError, "换线后仍是旧 IP"):
                await pipeline._collect_benfuip_proxy_candidates(
                    {
                        "benfuip_proxy_type": "socks5",
                        "benfuip_ipids": ["3174298"],
                        "benfuip_live_exchange": True,
                        "require_new_proxy_ip": True,
                        "benfuip_exchange_verify_attempts": 2,
                        "benfuip_exchange_verify_delay_seconds": 0,
                    }
                )

    async def test_select_best_proxy_candidate_prefers_fast_benfu_line_and_cools_slow_one(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()
        logs = []

        async def fake_log(message, level="info"):
            logs.append((level, message))

        pipeline._log = fake_log  # type: ignore[method-assign]

        fast = {
            "ip": "1.1.1.1",
            "port": 9125,
            "protocol": "socks5",
            "username": "3174298",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "P苏州电信拨号",
            "provider_city_label": "苏州",
            "ipid": "3174298",
        }
        slow = {
            "ip": "2.2.2.2",
            "port": 9125,
            "protocol": "socks5",
            "username": "3174301",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "P苏州电信拨号",
            "provider_city_label": "苏州",
            "ipid": "3174301",
        }
        await cache_service.delete(pipeline._proxy_quality_cooldown_key("benfuip", "1.1.1.1"))
        await cache_service.delete(pipeline._proxy_quality_cooldown_key("benfuip", "2.2.2.2"))

        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            side_effect=lambda ip: {"regionName": "江苏", "city": "苏州"},
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            side_effect=lambda candidate, timeout: (
                {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.25,
                    "best_download_kbps": 360.0,
                    "speedtest_error": None,
                }
                if candidate["ip"] == "1.1.1.1"
                else {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.45,
                    "best_download_kbps": 44.0,
                    "speedtest_error": None,
                }
            ),
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [slow, fast],
                {
                    "proxy_provider": "benfuip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": True,
                    "proxy_city_fallback_to_region": True,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_preferred_max_latency_seconds": 1.2,
                    "proxy_preferred_min_download_kbps": 150.0,
                    "proxy_slow_ip_cooldown_seconds": 60,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "allow_proxy_fallback_without_speedtest": False,
                },
            )

        self.assertEqual(selected["ip"], "1.1.1.1")
        cooldown = await cache_service.get(pipeline._proxy_quality_cooldown_key("benfuip", "2.2.2.2"))
        self.assertIsInstance(cooldown, dict)
        self.assertIn("低于优选阈值", cooldown["reason"])

    async def test_select_best_proxy_candidate_uses_benfu_line_health_for_ties(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        async def fake_log(message, level="info"):
            return None

        pipeline._log = fake_log  # type: ignore[method-assign]

        healthy = {
            "ip": "5.5.5.5",
            "port": 9125,
            "protocol": "socks5",
            "username": "3174298",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "P苏州电信拨号",
            "provider_city_label": "苏州",
            "ipid": "3174298",
        }
        tired = {
            "ip": "6.6.6.6",
            "port": 9125,
            "protocol": "socks5",
            "username": "3174299",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "江苏省",
            "provider_city": "P苏州电信拨号",
            "provider_city_label": "苏州",
            "ipid": "3174299",
        }
        await cache_service.delete(pipeline._proxy_quality_cooldown_key("benfuip", "5.5.5.5"))
        await cache_service.delete(pipeline._proxy_quality_cooldown_key("benfuip", "6.6.6.6"))
        await cache_service.set(
            pipeline._benfuip_line_health_key("3174298"),
            {"ipid": "3174298", "score": 24, "success_count": 4, "preferred_success_count": 4},
            ttl=60,
        )
        await cache_service.set(
            pipeline._benfuip_line_health_key("3174299"),
            {"ipid": "3174299", "score": -20, "failure_count": 4, "consecutive_failures": 2},
            ttl=60,
        )
        self.addAsyncCleanup(cache_service.delete, pipeline._benfuip_line_health_key("3174298"))
        self.addAsyncCleanup(cache_service.delete, pipeline._benfuip_line_health_key("3174299"))

        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            side_effect=lambda ip: {"regionName": "江苏", "city": "苏州"},
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.30,
                "best_download_kbps": 260.0,
                "speedtest_error": None,
            },
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [tired, healthy],
                {
                    "proxy_provider": "benfuip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": True,
                    "proxy_city_fallback_to_region": True,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_preferred_max_latency_seconds": 1.2,
                    "proxy_preferred_min_download_kbps": 150.0,
                    "proxy_slow_ip_cooldown_seconds": 0,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "allow_proxy_fallback_without_speedtest": False,
                },
            )

        self.assertEqual(selected["ipid"], "3174298")
        health = await cache_service.get(pipeline._benfuip_line_health_key("3174298"))
        self.assertGreaterEqual(health["success_count"], 5)

    async def test_select_best_proxy_candidate_limits_benfu_speedtests_by_line_health(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        async def fake_log(message, level="info"):
            return None

        pipeline._log = fake_log  # type: ignore[method-assign]

        candidates = []
        for index, score in enumerate([40, 30, -10, -20], start=1):
            ipid = f"31743{index:02d}"
            candidates.append(
                {
                    "ip": f"7.7.7.{index}",
                    "port": 9125,
                    "protocol": "socks5",
                    "username": ipid,
                    "password": "secret",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": "P苏州电信拨号",
                    "provider_city_label": "苏州",
                    "ipid": ipid,
                }
            )
            await cache_service.set(
                pipeline._benfuip_line_health_key(ipid),
                {"ipid": ipid, "score": score, "success_count": max(score, 0)},
                ttl=60,
            )
            self.addAsyncCleanup(cache_service.delete, pipeline._benfuip_line_health_key(ipid))
            self.addAsyncCleanup(cache_service.delete, pipeline._proxy_quality_cooldown_key("benfuip", f"7.7.7.{index}"))

        tested_ips = []

        def fake_speedtest(candidate, timeout):
            tested_ips.append(candidate["ip"])
            return {
                "speedtest_ok": True,
                "best_latency_seconds": 0.30,
                "best_download_kbps": 260.0,
                "speedtest_error": None,
            }

        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            side_effect=lambda ip: {"regionName": "江苏", "city": "苏州"},
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            side_effect=fake_speedtest,
        ):
            selected = await pipeline._select_best_proxy_candidate(
                candidates,
                {
                    "proxy_provider": "benfuip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": True,
                    "proxy_city_fallback_to_region": True,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_preferred_max_latency_seconds": 1.2,
                    "proxy_preferred_min_download_kbps": 150.0,
                    "proxy_slow_ip_cooldown_seconds": 0,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "benfuip_max_speedtest_candidates": 2,
                    "allow_proxy_fallback_without_speedtest": False,
                },
            )

        self.assertEqual(tested_ips, ["7.7.7.1", "7.7.7.2"])
        self.assertEqual(selected["ip"], "7.7.7.1")

    async def test_select_best_proxy_candidate_falls_back_when_top_benfu_lines_fail(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        async def fake_log(message, level="info"):
            return None

        pipeline._log = fake_log  # type: ignore[method-assign]

        candidates = []
        for index, score in enumerate([40, 30, -10], start=1):
            ipid = f"31744{index:02d}"
            ip = f"8.8.8.{index}"
            candidates.append(
                {
                    "ip": ip,
                    "port": 9125,
                    "protocol": "socks5",
                    "username": ipid,
                    "password": "secret",
                    "provider_country": "中国",
                    "provider_region": "江苏省",
                    "provider_city": "P苏州电信拨号",
                    "provider_city_label": "苏州",
                    "ipid": ipid,
                }
            )
            await cache_service.set(
                pipeline._benfuip_line_health_key(ipid),
                {"ipid": ipid, "score": score, "success_count": max(score, 0)},
                ttl=60,
            )
            self.addAsyncCleanup(cache_service.delete, pipeline._benfuip_line_health_key(ipid))
            self.addAsyncCleanup(cache_service.delete, pipeline._proxy_quality_cooldown_key("benfuip", ip))

        tested_ips = []

        def fake_speedtest(candidate, timeout):
            tested_ips.append(candidate["ip"])
            if candidate["ip"] in {"8.8.8.1", "8.8.8.2"}:
                return {
                    "speedtest_ok": False,
                    "best_latency_seconds": None,
                    "best_download_kbps": None,
                    "speedtest_error": "timeout",
                }
            return {
                "speedtest_ok": True,
                "best_latency_seconds": 0.35,
                "best_download_kbps": 240.0,
                "speedtest_error": None,
            }

        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            side_effect=lambda ip: {"regionName": "江苏", "city": "苏州"},
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            side_effect=fake_speedtest,
        ):
            selected = await pipeline._select_best_proxy_candidate(
                candidates,
                {
                    "proxy_provider": "benfuip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["江苏省"],
                    "proxy_target_city": ["苏州"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": True,
                    "proxy_city_fallback_to_region": True,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_preferred_max_latency_seconds": 1.2,
                    "proxy_preferred_min_download_kbps": 150.0,
                    "proxy_slow_ip_cooldown_seconds": 0,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "benfuip_max_speedtest_candidates": 2,
                    "allow_proxy_fallback_without_speedtest": False,
                },
            )

        self.assertEqual(tested_ips, ["8.8.8.1", "8.8.8.2", "8.8.8.3"])
        self.assertEqual(selected["ip"], "8.8.8.3")

    async def test_select_best_proxy_candidate_prefers_provider_label_when_benfu_geo_conflicts(self):
        pipeline = xhs_registration_pipeline_module.XHSRegistrationPipeline()

        async def fake_log(message, level="info"):
            return None

        pipeline._log = fake_log  # type: ignore[method-assign]

        provider_conflict_fast = {
            "ip": "3.3.3.3",
            "port": 9125,
            "protocol": "socks5",
            "username": "3174299",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "河北省",
            "provider_city": "T石家庄天翼云二区",
            "provider_city_label": "石家庄",
            "ipid": "3174299",
        }
        geo_ok_slow = {
            "ip": "4.4.4.4",
            "port": 9125,
            "protocol": "socks5",
            "username": "3174309",
            "password": "secret",
            "provider_country": "中国",
            "provider_region": "河北省",
            "provider_city": "T石家庄天翼云二区",
            "provider_city_label": "石家庄",
            "ipid": "3174309",
        }

        with mock.patch.object(
            pipeline,
            "_lookup_ip_location_sync",
            side_effect=lambda ip: (
                {"regionName": "浙江", "city": "杭州"} if ip == "3.3.3.3"
                else {"regionName": "河北", "city": "石家庄"}
            ),
        ), mock.patch.object(
            pipeline,
            "_speedtest_proxy_sync",
            side_effect=lambda candidate, timeout: (
                {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.20,
                    "best_download_kbps": 420.0,
                    "speedtest_error": None,
                }
                if candidate["ip"] == "3.3.3.3"
                else {
                    "speedtest_ok": True,
                    "best_latency_seconds": 0.45,
                    "best_download_kbps": 180.0,
                    "speedtest_error": None,
                }
            ),
        ):
            selected = await pipeline._select_best_proxy_candidate(
                [geo_ok_slow, provider_conflict_fast],
                {
                    "proxy_provider": "benfuip",
                    "proxy_target_country": ["中国"],
                    "proxy_target_region": ["河北省"],
                    "proxy_target_city": ["石家庄"],
                    "require_proxy_region_match": True,
                    "proxy_prefer_city_match": True,
                    "proxy_city_fallback_to_region": True,
                    "proxy_region_match_source": "provider_preferred",
                    "proxy_max_latency_seconds": 3.5,
                    "proxy_min_download_kbps": 12.0,
                    "proxy_preferred_max_latency_seconds": 1.2,
                    "proxy_preferred_min_download_kbps": 150.0,
                    "proxy_slow_ip_cooldown_seconds": 0,
                    "proxy_test_timeout_seconds": 12.0,
                    "proxy_same_ip_retest_attempts": 0,
                    "proxy_speedtest_settle_seconds": 0.0,
                    "allow_proxy_fallback_without_speedtest": False,
                },
            )

        self.assertEqual(selected["ip"], "3.3.3.3")

    async def test_prepare_proxy_uses_benfu_provider_and_auto_discovers_ipids(self):
        service = BatchNurtureService(db=None)
        self.addAsyncCleanup(service.close)
        captured_config = {}

        class FakeBenFuClient:
            def list_lines(self, pt='socks5'):
                return [
                    {"ipid": "3172200"},
                    {"ipid": "3174297"},
                    {"ipid": "3174298"},
                    {"ipid": "3174299"},
                    {"ipid": "3174300"},
                    {"ipid": "3174301"},
                    {"ipid": "3174302"},
                ]

            def close(self):
                return None

        async def fake_assign_proxy(_runtime_target, proxy_config):
            captured_config.update(proxy_config)
            return {
                "ip": "58.208.201.124",
                "port": 9125,
                "username": "3174297",
                "password": "secret",
                "area_name": "江苏省",
                "regionName": "江苏省",
                "city": "苏州",
                "match_scope": "region",
                "source": "benfuip_list",
                "lat": 31.299,
                "lon": 120.585,
                "timezone": "Asia/Shanghai",
                "countryCode": "CN",
            }

        with mock.patch.object(
            batch_nurture_service_module,
            "build_benfuip_client_from_settings",
            return_value=FakeBenFuClient(),
        ), mock.patch.object(
            xhs_registration_pipeline_module.XHSRegistrationPipeline,
            "_assign_proxy_if_needed",
            new=mock.AsyncMock(side_effect=fake_assign_proxy),
        ), mock.patch.object(
            service,
            "_sync_fingerprint_with_retries",
            new=mock.AsyncMock(return_value={"success": True, "attempts_used": 1, "message": "ok"}),
        ), mock.patch.object(
            service,
            "_load_running_public_proxy_ips",
            new=mock.AsyncMock(return_value=[]),
        ), mock.patch.object(
            XHSProxyReuseGuard,
            "build_excluded_ips",
            new=mock.AsyncMock(side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])),
        ):
            result = await service._prepare_proxy_and_location(
                {
                    "account_id": 1,
                    "device_id": 1,
                    "cloud_instance_id": 1,
                    "cloud_name": "slot-1-cloud",
                    "current_ip": "36.212.23.69",
                    "ip_history": [],
                    "order_id": 1134191,
                    "proxy_region": "江苏省",
                    "proxy_city": "",
                },
                {
                    "cloud_name": "slot-1-cloud",
                    "host_ip": "192.168.2.125",
                    "api_port": 30001,
                    "adb_port": 30000,
                },
                {"proxy_provider": "benfuip"},
                batch_id="nurture_test",
                account_id=1,
            )

        self.assertEqual(result["ip"], "58.208.201.124")
        self.assertEqual(captured_config["proxy_provider"], "benfuip")
        self.assertEqual(
            captured_config["benfuip_ipids"],
            ["3789502"],
        )
        self.assertFalse(captured_config["benfuip_live_exchange"])

    async def test_release_inactive_proxy_order_lease_releases_cancelled_batch_lease(self):
        service = BatchNurtureService(db=mock.AsyncMock())
        self.addAsyncCleanup(service.close)
        fake_result = mock.MagicMock()
        fake_result.fetchone.return_value = ("cancelled",)
        service.db.execute = mock.AsyncMock(return_value=fake_result)

        with mock.patch.object(
            batch_nurture_service_module.ProxyOrderLeaseService,
            "_fetch_lease_async",
            new=mock.AsyncMock(
                return_value={
                    "order_id": 1134191,
                    "owner_type": "batch_nurture",
                    "owner_key": "nurture:nurture_oldbatch:151:abcd1234",
                    "is_active": True,
                }
            ),
        ), mock.patch.object(
            batch_nurture_service_module.ProxyOrderLeaseService,
            "release",
            new=mock.AsyncMock(return_value=True),
        ) as release_mock:
            released = await service._release_inactive_proxy_order_lease(1134191)

        self.assertTrue(released)
        release_mock.assert_awaited_once()

    def test_profile_audit_payload_marks_matching_profile_as_ok(self):
        payload = BatchNurtureService._build_profile_audit_payload(
            account_snapshot={
                "display_name": "徐予予",
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
                "avatar_url": "https://example.com/avatar.jpg",
                "avatar_local_path": "/tmp/avatar.jpg",
            },
            target={
                "account_name": "徐予予",
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
            },
            final_profile={
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
                "avatar_desc": "头像,徐予予",
            },
        )

        self.assertEqual(payload["overall_status"], "ok")
        self.assertEqual(payload["nickname_status"], "match")
        self.assertEqual(payload["xhs_user_id_status"], "match")
        self.assertEqual(payload["avatar_status"], "visible")

    def test_profile_audit_payload_marks_nickname_mismatch_as_failed(self):
        payload = BatchNurtureService._build_profile_audit_payload(
            account_snapshot={
                "display_name": "徐予予",
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
                "avatar_url": "https://example.com/avatar.jpg",
                "avatar_local_path": "/tmp/avatar.jpg",
            },
            target={
                "account_name": "徐予予",
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
            },
            final_profile={
                "nickname": "云测新号0416",
                "xhs_user_id": "26482765400",
                "avatar_desc": "头像,云测新号0416",
            },
        )

        self.assertEqual(payload["overall_status"], "failed")
        self.assertEqual(payload["nickname_status"], "mismatch")
        self.assertTrue(payload["issues"])

    def test_profile_audit_payload_marks_missing_avatar_as_warning(self):
        payload = BatchNurtureService._build_profile_audit_payload(
            account_snapshot={
                "display_name": "徐予予",
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
                "avatar_url": "https://example.com/avatar.jpg",
                "avatar_local_path": "/tmp/avatar.jpg",
            },
            target={
                "account_name": "徐予予",
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
            },
            final_profile={
                "nickname": "徐予予",
                "xhs_user_id": "26482765400",
                "avatar_desc": "",
            },
        )

        self.assertEqual(payload["overall_status"], "warning")
        self.assertEqual(payload["avatar_status"], "not_detected")
        self.assertTrue(payload["warnings"])

    def test_profile_audit_payload_marks_collection_timeout_as_warning(self):
        payload = BatchNurtureService._build_profile_audit_payload(
            account_snapshot={
                "display_name": "ovo",
                "nickname": "ovo",
                "xhs_user_id": "27714272489",
                "avatar_url": "https://example.com/avatar.jpg",
                "avatar_local_path": "/tmp/avatar.jpg",
            },
            target={
                "account_name": "ovo",
                "nickname": "ovo",
                "xhs_user_id": "27714272489",
            },
            final_profile={
                "_collect_warning": "调用超时: collect_profile_with_retry > 12.0s",
            },
        )

        self.assertEqual(payload["overall_status"], "warning")
        self.assertEqual(payload["stage_status"], "warning")
        self.assertEqual(payload["issues"], [])
        self.assertEqual(payload["nickname_status"], "not_collected")
        self.assertEqual(payload["xhs_user_id_status"], "not_collected")
        self.assertEqual(payload["avatar_status"], "not_collected")
        self.assertIn("资料采集告警", payload["summary"])

    def test_interaction_flow_completion_prefers_target_users_over_title_coverage(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州璟园|张志国", "苏州璟园|罗旭望"],
                target_note_title_keywords=["标题A", "标题B", "标题C"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-test.summary.json"),
            )
        )
        flow.target_processed_counts = {
            "苏州璟园|张志国": 1,
            "苏州璟园|罗旭望": 1,
        }
        flow.target_title_processed_counts = {
            "标题A": 1,
            "标题B": 0,
            "标题C": 0,
        }

        self.assertTrue(flow._all_search_requirements_completed())

    def test_interaction_flow_completion_requires_target_notes_per_user_quota(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["建发朗云-邵春娥", "苏州朗云｜谢灯月"],
                target_notes_per_user=2,
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-quota-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-quota-test.summary.json"),
            )
        )
        flow.target_processed_counts = {
            "建发朗云-邵春娥": 2,
            "苏州朗云｜谢灯月": 1,
        }

        self.assertFalse(flow._all_search_requirements_completed())
        self.assertEqual(flow._remaining_target_users(), ["苏州朗云｜谢灯月"])

        flow.target_processed_counts["苏州朗云｜谢灯月"] = 2
        self.assertTrue(flow._all_search_requirements_completed())

    def test_find_next_target_card_prioritizes_remaining_users_before_title_expansion(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["苏州朗云", "苏州朗云｜谢灯月"],
                target_note_title_keywords=["看朗云，把时间写进一座会生长的社区"],
                target_notes_per_user=1,
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-priority-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-priority-test.summary.json"),
            )
        )
        flow.target_processed_counts = {
            "苏州朗云": 0,
            "苏州朗云｜谢灯月": 1,
        }
        flow.target_title_processed_counts = {
            "看朗云，把时间写进一座会生长的社区": 0,
        }

        remaining_user_card = SearchResultCard(
            bounds=(0, 400, 1000, 800),
            author="苏州朗云",
            title="春日微更新，幸福在朗云慢慢花生",
            matched_target_user="苏州朗云",
        )
        expansion_title_card = SearchResultCard(
            bounds=(0, 100, 1000, 380),
            author="苏州朗云｜谢灯月",
            title="看朗云，把时间写进一座会生长的社区",
            matched_target_user="苏州朗云｜谢灯月",
            matched_title_keyword="看朗云，把时间写进一座会生长的社区",
        )

        with mock.patch("xiaohongshu_interact_note._collect_note_cards", return_value=[expansion_title_card, remaining_user_card]):
            selected = flow._find_next_target_card(search_attempt=0)

        self.assertIsNotNone(selected)
        self.assertEqual(selected.author, "苏州朗云")

    def test_target_note_specs_match_author_and_own_title_pair(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州顶顶豪宅", "苏州买房专业户"],
                target_note_title_keywords=["双会所", "姑苏老城里居然藏了1000"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州顶顶豪宅"],
                        "note_title_keywords": ["双会所"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州买房专业户"],
                        "note_title_keywords": ["姑苏老城里居然藏了1000"],
                    },
                ],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-test.summary.json"),
            )
        )
        wrong_title_card = SearchResultCard(
            bounds=(0, 100, 1000, 360),
            author="苏州顶顶豪宅",
            title="建发璟园北园实景开放",
            matched_target_user="苏州顶顶豪宅",
        )
        target_card = SearchResultCard(
            bounds=(0, 380, 1000, 760),
            author="苏州顶顶豪宅",
            title="姑苏惊现1000平独栋！还是双会所？",
            matched_target_user="苏州顶顶豪宅",
        )

        with mock.patch("xiaohongshu_interact_note._collect_note_cards", return_value=[wrong_title_card, target_card]):
            selected = flow._find_next_target_card(search_attempt=0)

        self.assertIsNotNone(selected)
        self.assertEqual(selected.title, "姑苏惊现1000平独栋！还是双会所？")
        self.assertEqual(selected.matched_target_user, "苏州顶顶豪宅")
        self.assertEqual(selected.matched_title_keyword, "双会所")
        self.assertTrue(selected.matched_target_spec_key)

    def test_target_note_title_matches_truncated_result_title(self):
        matched = _match_target_note_title(
            "这应该是苏州在售独栋的天花板了，看完",
            ["这应该是苏州在售独栋的天花板了，看完想住！"],
        )

        self.assertEqual(matched, "这应该是苏州在售独栋的天花板了，看完想住！")

    def test_target_note_specs_match_truncated_result_title(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州豪宅"],
                target_note_title_keywords=["这应该是苏州在售独栋的天花板了，看完想住！"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州豪宅"],
                        "note_title_keywords": ["这应该是苏州在售独栋的天花板了，看完想住！"],
                    },
                ],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-truncated-title-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-truncated-title-test.summary.json"),
            )
        )
        target_card = SearchResultCard(
            bounds=(0, 120, 1000, 520),
            author="苏州豪宅",
            title="这应该是苏州在售独栋的天花板了，看完 看完建发·璟园这个独栋",
            matched_target_user="苏州豪宅",
        )

        with mock.patch("xiaohongshu_interact_note._collect_note_cards", return_value=[target_card]), \
             mock.patch("xiaohongshu_interact_note._collect_target_hint_cards", return_value=[]):
            selected = flow._find_next_target_card(search_attempt=0)

        self.assertIsNotNone(selected)
        self.assertEqual(selected.author, "苏州豪宅")
        self.assertEqual(selected.matched_title_keyword, "这应该是苏州在售独栋的天花板了，看完想住！")
        self.assertTrue(selected.matched_target_spec_key)

    def test_current_title_query_prioritizes_matching_source_title_card(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州买房专业户", "小叶带你看好房"],
                target_note_title_keywords=["姑苏老城里居然藏了1000㎡独栋", "姑苏1000多平的独栋豪宅"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州买房专业户"],
                        "note_title_keywords": ["姑苏老城里居然藏了1000㎡独栋"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["小叶带你看好房"],
                        "note_title_keywords": ["姑苏1000多平的独栋豪宅"],
                    },
                ],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-source-title-priority-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-source-title-priority-test.summary.json"),
            )
        )
        flow.current_search_plan_source_titles = ("姑苏老城里居然藏了1000㎡独栋",)
        other_title_card = SearchResultCard(
            bounds=(0, 120, 1000, 520),
            author="小叶带你看好房",
            title="姑苏1000多平的独栋豪宅？很难想！",
            matched_target_user="小叶带你看好房",
        )
        current_title_card = SearchResultCard(
            bounds=(0, 560, 1000, 960),
            author="苏州买房专业户",
            title="离谱…姑苏老城里居然藏了1000㎡独栋？",
            matched_target_user="苏州买房专业户",
        )

        with mock.patch("xiaohongshu_interact_note._dump_search_hierarchy", return_value=("<hierarchy />", False)), \
             mock.patch("xiaohongshu_interact_note._collect_note_cards", return_value=[other_title_card, current_title_card]), \
             mock.patch("xiaohongshu_interact_note._collect_target_hint_cards", return_value=[]):
            selected = flow._find_next_target_card(search_attempt=0)

        self.assertIsNotNone(selected)
        self.assertEqual(selected.author, "苏州买房专业户")
        self.assertEqual(selected.matched_title_keyword, "姑苏老城里居然藏了1000㎡独栋")

    def test_target_note_specs_complete_per_author_title_pair(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州顶顶豪宅", "苏州买房专业户"],
                target_note_title_keywords=["双会所", "姑苏老城里居然藏了1000"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州顶顶豪宅"],
                        "note_title_keywords": ["双会所"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州买房专业户"],
                        "note_title_keywords": ["姑苏老城里居然藏了1000"],
                    },
                ],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-complete-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-complete-test.summary.json"),
            )
        )
        spec_keys = flow._remaining_target_spec_keys()
        self.assertEqual(len(spec_keys), 2)

        flow.target_spec_processed_counts[spec_keys[0]] = 1
        self.assertFalse(flow._all_search_requirements_completed())

        flow.target_spec_processed_counts[spec_keys[1]] = 1
        self.assertTrue(flow._all_search_requirements_completed())

    def test_target_note_specs_ignore_target_notes_per_user_quota(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="中铁咏月台",
                target_users=["中铁咏月台|孙巧楠", "66388e9e0000000003033d92"],
                target_note_title_keywords=["得房率高达116%的花园平墅", "400万级改善天花板"],
                target_notes_per_user=9,
                target_note_specs=[
                    {
                        "keyword": "中铁咏月台",
                        "target_users": ["中铁咏月台|孙巧楠", "66388e9e0000000003033d92"],
                        "note_title_keywords": ["得房率高达116%的花园平墅"],
                    },
                    {
                        "keyword": "中铁咏月台",
                        "target_users": ["中铁咏月台|孙巧楠"],
                        "note_title_keywords": ["400万级改善天花板"],
                    },
                ],
                comment_pool=["总价多少"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-high-quota-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-high-quota-test.summary.json"),
            )
        )
        spec_keys = flow._remaining_target_spec_keys()
        self.assertEqual(len(spec_keys), 2)
        self.assertEqual(flow.max_comments, 2)

        flow.target_spec_processed_counts[spec_keys[0]] = 1
        flow.target_spec_processed_counts[spec_keys[1]] = 1

        self.assertEqual(flow._remaining_target_spec_keys(), [])
        self.assertTrue(flow._all_search_requirements_completed())

    def test_target_note_specs_do_not_reopen_processed_duplicate_card(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州买房找老吴", "苏州顶顶豪宅"],
                target_note_title_keywords=["45岁全款拿下姑苏1000平独栋", "双会所"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州买房找老吴"],
                        "note_title_keywords": ["45岁全款拿下姑苏1000平独栋"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州顶顶豪宅"],
                        "note_title_keywords": ["双会所"],
                    },
                ],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-duplicate-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-duplicate-test.summary.json"),
            )
        )
        completed_key = next(
            key
            for key in flow._remaining_target_spec_keys()
            if "苏州买房找老吴" in key
        )
        flow.target_spec_processed_counts[completed_key] = 1
        self.assertIn(
            "苏州顶顶豪宅",
            "".join(flow._remaining_target_spec_keys()),
        )

        duplicate_card = SearchResultCard(
            bounds=(0, 120, 1000, 520),
            author="苏州买房找老吴",
            title="45岁全款拿下姑苏1000平独栋 45岁在苏州全款拿下这种房子",
            matched_target_user="苏州买房找老吴",
        )
        flow.processed_card_signatures.add(_build_card_signature(duplicate_card))

        with mock.patch("xiaohongshu_interact_note._collect_note_cards", return_value=[duplicate_card]), \
             mock.patch("xiaohongshu_interact_note._collect_target_hint_cards", return_value=[]):
            selected = flow._find_next_target_card(search_attempt=1)

        self.assertIsNone(selected)

    def test_single_comment_text_reuses_for_each_target_spec_note(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州买房找老吴", "苏州顶顶豪宅"],
                target_note_title_keywords=["45岁全款拿下姑苏1000平独栋", "双会所"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州买房找老吴"],
                        "note_title_keywords": ["45岁全款拿下姑苏1000平独栋"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州顶顶豪宅"],
                        "note_title_keywords": ["双会所"],
                    },
                ],
                comment_pool=["什么价格"],
                follow_author=True,
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-comment-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-comment-test.summary.json"),
            )
        )
        self.assertEqual(flow.max_comments, 2)

        class FakeDevice:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        flow.d = FakeDevice()
        opened_titles = []
        comments = []
        cards = [
            SearchResultCard(
                bounds=(0, 120, 1000, 520),
                author="苏州买房找老吴",
                title="45岁全款拿下姑苏1000平独栋 45岁在苏州全款拿下这种房子",
                matched_target_user="苏州买房找老吴",
            ),
            SearchResultCard(
                bounds=(0, 560, 1000, 960),
                author="苏州顶顶豪宅",
                title="姑苏惊现1000平独栋！还是双会所？",
                matched_target_user="苏州顶顶豪宅",
            ),
        ]

        def fake_open(card, candidate_index):
            opened_titles.append(card.title)
            flow.current_detail_author = card.author
            flow.current_content_type = "note"
            flow.current_target_user = card.matched_target_user or card.author
            flow.current_matched_title_keyword = card.matched_title_keyword or ""
            flow.current_matched_target_spec_key = card.matched_target_spec_key or ""
            flow.current_card_signature = _build_card_signature(card)
            return {
                "detail_author": flow.current_detail_author,
                "content_type": flow.current_content_type,
                "matched_target_user": flow.current_target_user,
                "matched_title_keyword": flow.current_matched_title_keyword,
                "matched_target_spec_key": flow.current_matched_target_spec_key,
                "card_signature": flow.current_card_signature,
            }

        def fake_comment():
            comments.append(flow.current_comment_text)
            return {"comment": flow.current_comment_text}

        flow._open_specific_target_card_step = fake_open
        flow._follow_author_step = lambda: {"follow_state": "followed"}
        flow._like_note_step = lambda: {"action_state": "activated"}
        flow._collect_note_step = lambda: {"action_state": "activated"}
        flow._comment_note_step = fake_comment
        flow._return_to_search_results_step = lambda: {"recovery_method": "back"}

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "note",
                 },
             ), \
             mock.patch("xiaohongshu_interact_note._collect_note_cards", return_value=cards), \
             mock.patch("xiaohongshu_interact_note._collect_target_hint_cards", return_value=[]), \
             mock.patch("xiaohongshu_interact_note._is_security_restriction_page", return_value=False):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=True,
                collect=True,
            )

        self.assertTrue(result.get("completed_all_targets"))
        self.assertEqual(len(opened_titles), 2)
        self.assertEqual(comments, ["什么价格", "什么价格"])
        self.assertEqual(flow.comments_sent_count, 2)

    def test_target_spec_comment_pool_prefers_contextual_comment(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州买房找老吴", "苏州顶顶豪宅"],
                target_note_title_keywords=["45岁全款拿下姑苏1000平独栋", "双会所"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州买房找老吴"],
                        "note_title_keywords": ["45岁全款拿下姑苏1000平独栋"],
                        "comment_pool": ["这套总价多少", "现在还能看吗"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州顶顶豪宅"],
                        "note_title_keywords": ["双会所"],
                        "comment_pool": ["双会所怎么用", "面积多大"],
                    },
                ],
                comment_pool=["什么价格"],
                max_comments=2,
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-context-comment-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-context-comment-test.summary.json"),
            )
        )

        first_key = next(
            key
            for key in flow.target_spec_processed_counts
            if "苏州买房找老吴" in key
        )
        second_key = next(
            key
            for key in flow.target_spec_processed_counts
            if "苏州顶顶豪宅" in key
        )
        flow.current_matched_target_spec_key = first_key
        self.assertEqual(flow._pick_next_comment_text(), "这套总价多少")
        flow.comments_sent_count += 1
        flow.current_matched_target_spec_key = second_key
        self.assertEqual(flow._pick_next_comment_text(), "双会所怎么用")

    def test_target_spec_comment_pool_avoids_duplicate_comments_when_possible(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["作者A", "作者B"],
                target_note_title_keywords=["标题A", "标题B"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["作者A"],
                        "note_title_keywords": ["标题A"],
                        "comment_pool": ["这套总价多少", "有户型图吗"],
                    },
                    {
                        "keyword": "建发璟园",
                        "target_users": ["作者B"],
                        "note_title_keywords": ["标题B"],
                        "comment_pool": ["这套总价多少", "现在还能看吗"],
                    },
                ],
                comment_pool=["什么价格"],
                max_comments=2,
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-unique-comment-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-unique-comment-test.summary.json"),
            )
        )
        keys = list(flow.target_spec_processed_counts)
        flow.current_matched_target_spec_key = keys[0]
        self.assertEqual(flow._pick_next_comment_text(), "这套总价多少")
        flow.comments_sent_count += 1
        flow.current_matched_target_spec_key = keys[1]
        self.assertEqual(flow._pick_next_comment_text(), "现在还能看吗")

    def test_target_hint_cards_pair_visible_author_and_title_text(self):
        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="姑苏1000多平的独栋豪宅？很难想苏州老钱的生活" bounds="[96,520][920,590]" clickable="false" />
                  <node text="小叶带你看好房" bounds="[112,736][420,790]" clickable="false" />
                </hierarchy>
                """

        cards = _collect_target_hint_cards(
            FakeDevice(),
            target_users=["小叶带你看好房"],
            target_note_title_keywords=["姑苏1000多平的独栋豪宅"],
            target_note_specs=[
                {
                    "keyword": "建发璟园",
                    "target_users": ["小叶带你看好房"],
                    "note_title_keywords": ["姑苏1000多平的独栋豪宅"],
                }
            ],
            search_keyword="建发璟园",
        )

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].matched_target_user, "小叶带你看好房")
        self.assertEqual(cards[0].matched_title_keyword, "姑苏1000多平的独栋豪宅")
        self.assertTrue(cards[0].matched_target_spec_key)

    def test_target_hint_cards_match_author_inside_desc_text(self):
        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="45岁全款拿下姑苏1000平独栋" bounds="[96,520][920,590]" clickable="false" />
                  <node text="" content-desc="头像, 苏州买房找老吴" bounds="[112,736][520,790]" clickable="false" />
                </hierarchy>
                """

        cards = _collect_target_hint_cards(
            FakeDevice(),
            target_users=["苏州买房找老吴"],
            target_note_title_keywords=["45岁全款拿下"],
            target_note_specs=[
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州买房找老吴"],
                    "note_title_keywords": ["45岁全款拿下"],
                }
            ],
            search_keyword="建发璟园",
        )

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].matched_target_user, "苏州买房找老吴")
        self.assertEqual(cards[0].matched_title_keyword, "45岁全款拿下")

    def test_target_video_card_with_author_title_spec_is_collected(self):
        class FakeDevice:
            def dump_hierarchy(self):
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' package='com.xingin.xhs' clickable='false' bounds='[0,0][1080,2340]'>"
                    "<node index='1' text='' resource-id='' class='android.view.ViewGroup' package='com.xingin.xhs' clickable='true' bounds='[20,420][520,1030]'>"
                    "<node index='0' text='视频' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[48,470][132,520]' />"
                    "<node index='1' text='姑苏1000多平的独栋豪宅？很难想苏州老钱的生活' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[48,640][468,720]' />"
                    "<node index='2' text='' content-desc='头像, 小叶带你看好房' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='true' bounds='[48,860][390,908]' />"
                    "</node>"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

        cards = _collect_note_cards(
            FakeDevice(),
            target_users=["小叶带你看好房"],
            search_keyword="建发璟园",
            target_note_title_keywords=["姑苏1000多平的独栋豪宅"],
            target_note_specs=[
                {
                    "keyword": "建发璟园",
                    "target_users": ["小叶带你看好房"],
                    "note_title_keywords": ["姑苏1000多平的独栋豪宅"],
                }
            ],
        )

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].matched_target_user, "小叶带你看好房")
        self.assertEqual(cards[0].content_type_hint, "video")
        self.assertTrue(
            _match_target_note_spec(
                author=cards[0].author,
                title=cards[0].title,
                specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["小叶带你看好房"],
                        "note_title_keywords": ["姑苏1000多平的独栋豪宅"],
                    }
                ],
                search_keyword="建发璟园",
            )
        )

    def test_target_spec_matches_author_with_truncated_variant_title(self):
        result = _match_target_note_spec(
            author="苏州别墅专业户",
            title="今晚做梦素材！姑苏1000多平独栋别墅…#独栋别墅 #建发璟园 #苏州璟园 #苏州买房 #豪宅 #别墅 #马上好状态",
            specs=[
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州别墅专业户"],
                    "note_title_keywords": ["今晚做梦素材！姑苏1000多平独栋长这样"],
                }
            ],
            search_keyword="建发璟园",
        )

        self.assertTrue(result)
        self.assertEqual(result["target_user"], "苏州别墅专业户")
        self.assertEqual(result["title_keyword"], "今晚做梦素材！姑苏1000多平独栋长这样")

    def test_target_spec_does_not_overlap_match_without_author(self):
        result = _match_target_note_spec(
            author="其他博主",
            title="今晚做梦素材！姑苏1000多平独栋别墅…#独栋别墅 #建发璟园",
            specs=[
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州别墅专业户"],
                    "note_title_keywords": ["今晚做梦素材！姑苏1000多平独栋长这样"],
                }
            ],
            search_keyword="建发璟园",
        )

        self.assertIsNone(result)

    def test_target_search_plans_include_title_queries_after_base_keyword(self):
        plans = post_register_nurture_module._build_target_search_plans(
            "建发璟园",
            ["苏州买房专业户"],
            ["离谱…姑苏老城里居然藏了1000㎡独栋？"],
        )

        self.assertEqual(plans[0].query, "建发璟园")
        self.assertEqual(plans[0].mode, "keyword")
        self.assertTrue(any(plan.mode == "title_long" for plan in plans))
        self.assertTrue(all(plan.source_titles for plan in plans[1:]))

    def test_target_search_plans_skip_overly_broad_short_title_queries(self):
        plans = post_register_nurture_module._build_target_search_plans(
            "建发璟园",
            ["苏州买房专业户"],
            [],
            [
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州买房专业户"],
                    "note_title_keywords": ["离谱", "姑苏老城里居然藏了1000㎡独栋"],
                }
            ],
        )

        queries = [plan.query for plan in plans]
        self.assertIn("建发璟园", queries)
        self.assertIn("姑苏老城里居然藏了1000㎡独栋", queries)
        self.assertNotIn("苏州买房专业户 姑苏老城里居然藏了1000㎡独栋", queries)
        self.assertNotIn("离谱", queries)

    def test_full_title_with_broad_prefix_is_kept_as_title_fallback(self):
        plans = post_register_nurture_module._build_target_search_plans(
            "建发璟园",
            ["苏州买房专业户"],
            [],
            [
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州买房专业户"],
                    "note_title_keywords": ["离谱…姑苏老城里居然藏了1000㎡独栋？"],
                }
            ],
        )

        queries = [plan.query for plan in plans]
        self.assertIn("离谱姑苏老城里居然藏了1000㎡独栋", queries)
        self.assertNotIn("离谱", queries)
        self.assertFalse(any(query.startswith("苏州买房专业户") for query in queries[1:]))

    def test_target_search_plans_use_fetched_full_title_when_keyword_hint_too_short(self):
        plans = post_register_nurture_module._build_target_search_plans(
            "建发璟园",
            ["苏州璟园｜张志国", "689bf2ba000000001901ecbc"],
            ["姑苏市府旁"],
            [
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州璟园｜张志国", "689bf2ba000000001901ecbc"],
                    "note_title_keywords": ["姑苏市府旁"],
                    "title": "姑苏市府旁，千平宋韵院墅敬献企业领袖",
                    "display_label": "姑苏市府旁，千平宋韵院墅敬献企业领袖",
                }
            ],
        )

        queries = [plan.query for plan in plans]
        self.assertEqual(plans[0].query, "建发璟园")
        self.assertIn("姑苏市府旁千平宋韵院墅敬献企业领袖", queries)
        self.assertNotIn("千平宋韵院墅敬献企业领袖", queries)
        self.assertTrue(any(plan.mode == "title_long" for plan in plans))

    def test_search_query_pacing_keeps_main_keyword_longer_for_many_targets(self):
        single_target = post_register_nurture_module._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=120,
            has_title_fallback=True,
            remaining_target_count=1,
        )
        many_targets = post_register_nurture_module._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=120,
            has_title_fallback=True,
            remaining_target_count=6,
        )

        self.assertLess(single_target.main_search_min_scrolls, many_targets.main_search_min_scrolls)
        self.assertLess(single_target.title_switch_no_hit_seconds, many_targets.title_switch_no_hit_seconds)
        self.assertEqual(single_target.profile, "single_target_quick_fallback")
        self.assertEqual(many_targets.profile, "multi_target_main_keyword_first")

    def test_title_search_query_pacing_has_bounded_precise_budget(self):
        pacing = post_register_nurture_module._build_search_query_pacing(
            search_query_mode="title_long",
            search_max_scrolls=120,
            has_title_fallback=True,
            remaining_target_count=1,
        )

        self.assertEqual(pacing.profile, "single_target_precise_title")
        self.assertGreaterEqual(pacing.max_scroll_budget, 5)
        self.assertLessEqual(pacing.max_scroll_budget, 6)
        self.assertLessEqual(pacing.title_switch_no_hit_seconds, 10.0)

    def test_target_search_plans_include_spec_title_queries_after_base_keyword(self):
        target_specs = [
            {
                "keyword": "建发璟园",
                "target_users": ["苏州豪宅"],
                "note_title_keywords": ["这应该是苏州在售独栋的天花板了，看完想住！"],
            }
        ]
        plans = post_register_nurture_module._build_target_search_plans(
            "建发璟园",
            [],
            [],
            target_specs,
        )

        self.assertEqual(plans[0].query, "建发璟园")
        self.assertEqual(plans[0].mode, "keyword")
        self.assertTrue(any(plan.mode == "title_long" for plan in plans))
        self.assertTrue(any("苏州在售独栋" in plan.query for plan in plans[1:]))

    def test_target_search_plans_can_disable_title_fallback(self):
        target_specs = [
            {
                "keyword": "建发朗云苏州",
                "target_users": ["建发朗云置业顾问姜雪萍"],
                "note_title_keywords": ["双牌加冕，朗云“生长社区”获官方价值认证"],
            }
        ]
        plans = post_register_nurture_module._build_target_search_plans(
            "建发朗云苏州",
            [],
            [],
            target_specs,
            allow_title_search_fallback=False,
        )

        self.assertEqual([(plan.query, plan.mode) for plan in plans], [("建发朗云苏州", "keyword")])

    def test_configure_interaction_flow_task_keeps_spec_title_fallback_plans(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州豪宅"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州豪宅"],
                        "note_title_keywords": ["这应该是苏州在售独栋的天花板了，看完想住！"],
                    }
                ],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-plan-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-spec-plan-test.summary.json"),
            )
        )

        post_register_nurture_module.configure_interaction_flow_task(
            flow,
            keyword="建发璟园",
            target_users=["苏州豪宅"],
            target_note_title_keywords=[],
            target_note_specs=[
                {
                    "keyword": "建发璟园",
                    "target_users": ["苏州豪宅"],
                    "note_title_keywords": ["这应该是苏州在售独栋的天花板了，看完想住！"],
                }
            ],
        )

        self.assertEqual(flow.target_search_plans[0].query, "建发璟园")
        self.assertTrue(any(plan.mode == "title_long" for plan in flow.target_search_plans))

    def test_match_target_user_does_not_confuse_project_account_with_specific_person(self):
        matched = _match_target_user(
            "苏州朗云",
            ["苏州朗云｜段为"],
            search_keyword="朗云",
        )
        self.assertIsNone(matched)

    def test_collect_note_step_skips_video_for_efficiency(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["苏州朗云｜段为"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-video-collect-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-video-collect-test.summary.json"),
            )
        )
        flow.current_content_type = "video"
        flow.current_detail_author = "苏州朗云｜段为"

        with mock.patch("xiaohongshu_interact_note._ensure_note_action_active") as mocked:
            result = flow._collect_note_step()

        mocked.assert_not_called()
        self.assertEqual(result.get("action_state"), "skipped")
        self.assertEqual(result.get("reason"), "视频内容跳过收藏")

    def test_like_note_step_skips_video_for_efficiency(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["苏州朗云｜段为"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-video-like-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-video-like-test.summary.json"),
            )
        )
        flow.current_content_type = "video"
        flow.current_detail_author = "苏州朗云｜段为"

        with mock.patch("xiaohongshu_interact_note._ensure_note_action_active") as mocked:
            result = flow._like_note_step()

        mocked.assert_not_called()
        self.assertEqual(result.get("action_state"), "skipped")
        self.assertEqual(result.get("reason"), "视频内容跳过点赞")

    def test_collect_note_step_skips_live_for_efficiency(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["苏州朗云｜段为"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-live-collect-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-live-collect-test.summary.json"),
            )
        )
        flow.current_content_type = "live"
        flow.current_detail_author = "苏州朗云｜段为"

        with mock.patch("xiaohongshu_interact_note._ensure_note_action_active") as mocked:
            result = flow._collect_note_step()

        mocked.assert_not_called()
        self.assertEqual(result.get("action_state"), "skipped")
        self.assertEqual(result.get("reason"), "直播内容跳过收藏")

    def test_switch_to_note_tab_rejects_profile_page_context(self):
        fake_device = mock.MagicMock()
        with mock.patch("xiaohongshu_interact_note._is_global_note_search_results_context", return_value=False):
            self.assertFalse(_switch_to_note_tab(fake_device))
        fake_device.text.assert_not_called()

    def test_ensure_search_results_note_tab_ready_recovers_profile_drift(self):
        fake_device = mock.MagicMock()
        with mock.patch(
            "xiaohongshu_interact_note._is_global_note_search_results_context",
            side_effect=[False, True],
        ), mock.patch(
            "xiaohongshu_interact_note._is_any_profile_page",
            side_effect=[True, False],
        ), mock.patch(
            "xiaohongshu_interact_note._is_author_homepage",
            side_effect=[False, False],
        ), mock.patch(
            "xiaohongshu_interact_note._is_note_detail_context",
            return_value=False,
        ), mock.patch(
            "xiaohongshu_interact_note._return_to_search_results",
            return_value={"recovery_method": "back"},
        ) as return_to_results, mock.patch(
            "xiaohongshu_interact_note._is_global_search_activity_context",
            return_value=False,
        ), mock.patch(
            "xiaohongshu_interact_note._is_search_results_page",
            return_value=True,
        ), mock.patch(
            "xiaohongshu_interact_note._search_results_match_keyword",
            return_value=True,
        ), mock.patch(
            "xiaohongshu_interact_note.handle_system_dialogs",
            return_value=None,
        ), mock.patch(
            "xiaohongshu_interact_note._clear_transient_overlays",
            return_value=None,
        ):
            self.assertTrue(_ensure_search_results_note_tab_ready(fake_device, "苏州朗云"))
        return_to_results.assert_called_once_with(fake_device, "苏州朗云", deadline_timestamp=None)

    def test_ensure_search_results_ready_keeps_results_when_note_tab_click_fails(self):
        fake_device = mock.MagicMock()
        with mock.patch(
            "xiaohongshu_interact_note._is_global_note_search_results_context",
            return_value=True,
        ), mock.patch(
            "xiaohongshu_interact_note._is_global_search_activity_context",
            return_value=True,
        ), mock.patch(
            "xiaohongshu_interact_note._switch_to_note_tab",
            return_value=False,
        ) as switch_tab, mock.patch(
            "xiaohongshu_interact_note._is_search_results_page",
            return_value=True,
        ), mock.patch(
            "xiaohongshu_interact_note._search_results_match_keyword",
            return_value=True,
        ), mock.patch(
            "xiaohongshu_interact_note._is_any_profile_page",
            return_value=False,
        ), mock.patch(
            "xiaohongshu_interact_note._is_author_homepage",
            return_value=False,
        ), mock.patch(
            "xiaohongshu_interact_note.handle_system_dialogs",
            return_value=None,
        ), mock.patch(
            "xiaohongshu_interact_note._clear_transient_overlays",
            return_value=None,
        ):
            self.assertTrue(_ensure_search_results_note_tab_ready(fake_device, "这应该是苏州在售独栋的天花板了"))
        switch_tab.assert_called_once_with(fake_device)

    def test_ensure_search_results_ready_respects_deadline(self):
        fake_device = mock.MagicMock()
        with mock.patch("xiaohongshu_interact_note.handle_system_dialogs") as dialogs:
            self.assertFalse(
                _ensure_search_results_note_tab_ready(
                    fake_device,
                    "苏州朗云",
                    deadline_timestamp=time.time() - 1,
                )
            )
        dialogs.assert_not_called()

    def test_resubmit_search_step_requires_verified_search_results_context(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["苏州朗云｜段为"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-search-resubmit-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-search-resubmit-test.summary.json"),
            )
        )
        flow.d = mock.MagicMock()

        with mock.patch("xiaohongshu_interact_note._submit_search", return_value=True), mock.patch(
            "xiaohongshu_interact_note._ensure_search_results_note_tab_ready",
            return_value=True,
        ) as ensure_ready:
            result = flow._resubmit_search_step("苏州朗云")

        self.assertEqual(result.get("search_keyword"), "苏州朗云")
        ensure_ready.assert_called_once_with(
            flow.d,
            "苏州朗云",
            allow_home_recovery=False,
            deadline_timestamp=mock.ANY,
        )

    def test_submit_search_step_uses_deadline_for_initial_submit(self):
        flow = XiaohongshuInteractionFlow(
            InteractionFlowConfig(
                keyword="苏州朗云",
                target_users=["苏州朗云｜段为"],
                log_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-submit-deadline-test.jsonl"),
                summary_file_path=str(PROJECT_ROOT / "tmp" / "interaction-flow-submit-deadline-test.summary.json"),
            )
        )
        flow.d = mock.MagicMock()

        with mock.patch("xiaohongshu_interact_note._submit_search", side_effect=[False, False]) as submit, \
             mock.patch("xiaohongshu_interact_note._restore_xhs_from_external_context") as restore, \
             mock.patch("xiaohongshu_interact_note.handle_system_dialogs", return_value=None), \
             mock.patch("xiaohongshu_interact_note._clear_transient_overlays", return_value=None):
            self.assertFalse(flow._submit_search_step())

        first_deadline = submit.call_args_list[0].kwargs.get("deadline_timestamp")
        self.assertIsNotNone(first_deadline)
        self.assertIs(submit.call_args_list[0].kwargs.get("allow_home_recovery"), False)
        self.assertIs(submit.call_args_list[0].kwargs.get("allow_home_entry"), True)
        self.assertEqual(submit.call_args_list[1].kwargs.get("deadline_timestamp"), first_deadline)
        self.assertIs(submit.call_args_list[1].kwargs.get("allow_home_recovery"), False)
        self.assertIs(submit.call_args_list[1].kwargs.get("allow_home_entry"), False)
        restore.assert_called_once_with(
            flow.d,
            "苏州朗云",
            allow_home_recovery=False,
            deadline_timestamp=first_deadline,
        )

    def test_network_error_page_is_not_treated_as_search_results(self):
        class FakeDevice:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="网络好像断了，请检查手机是否联网" bounds="[135,1019][945,1077]" />
                  <node text="重新加载" clickable="true" bounds="[462,1156][618,1214]" />
                  <node text="搜索" clickable="true" bounds="[878,79][1035,203]" />
                </hierarchy>
                """

        self.assertFalse(_is_search_results_page(FakeDevice()))

    def test_activate_search_task_retries_from_home_when_keyword_switch_fails(self):
        class FakeRecorder:
            def __init__(self):
                self.steps = []

            def start_step(self, step, **data):
                self.steps.append(("start", step, dict(data)))
                return {"step": step, "data": dict(data)}

            def finish_step(self, token, *, status, error=None, **data):
                self.steps.append(("finish", token["step"], {"status": status, **data}))
                return {"status": status, **data}

            def emit_action(self, action, **data):
                self.steps.append(("action", action, dict(data)))

        class FakeDevice:
            class Selector:
                def __init__(self, device, text):
                    self.device = device
                    self.text = text

                @property
                def exists(self):
                    return self.text == "首页"

                def click(self):
                    self.device.home = True

            def __init__(self):
                self.home = False

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                return "首页 市集 消息 我 关注 发现 同城 推荐 视频" if self.home else "搜索 全部 用户"

            def press(self, key):
                self.home = True

            def __call__(self, **kwargs):
                return self.Selector(self, kwargs.get("text") or kwargs.get("description") or "")

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(keyword="这应该是苏州在售独栋的天花板了", browse_only=False)
                self.current_search_keyword = "建发璟园"
                self.calls = 0

            def _return_to_search_results_step(self):
                return {"recovery_method": "already_in_results"}

            def _resubmit_search_step(self, keyword, *, deadline_timestamp=None):
                self.calls += 1
                if self.calls == 1:
                    return False
                return {"search_keyword": keyword}

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                token = self.recorder.start_step(step, **context)
                result = action()
                status = false_status if result is False else "success"
                self.recorder.finish_step(token, status=status)
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()
        with mock.patch.object(post_register_nurture_module, "ensure_search_results_ready", return_value="return_to_search_results"), \
             mock.patch.object(post_register_nurture_module, "handle_system_dialogs", return_value=None):
            mode = post_register_nurture_module.activate_interaction_search_task(
                flow,
                keyword="这应该是苏州在售独栋的天花板了",
                iteration_index=1,
                previous_search_keyword="建发璟园",
            )

        self.assertEqual(mode, "resubmit_search_after_home_retry")
        self.assertEqual(flow.calls, 2)
        self.assertEqual(flow.current_search_keyword, "这应该是苏州在售独栋的天花板了")

    def test_video_detail_context_detected_without_note_markers(self):
        class FakeDevice:
            def dump_hierarchy(self):
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
                    "package='com.xingin.xhs' clickable='false' bounds='[0,0][1080,2340]'>"
                    "<node index='1' text='' resource-id='com.xingin.xhs:id/video_surface' class='android.view.SurfaceView' "
                    "package='com.xingin.xhs' clickable='false' bounds='[0,240][1080,1680]' />"
                    "<node index='2' text='苏州朗云' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' clickable='true' bounds='[96,118][420,170]' />"
                    "<node index='3' text='' resource-id='com.xingin.xhs:id/video_like' class='android.widget.ImageView' "
                    "package='com.xingin.xhs' content-desc='点赞 12' clickable='true' bounds='[916,1260][1036,1370]' />"
                    "<node index='4' text='' resource-id='com.xingin.xhs:id/video_comment' class='android.widget.ImageView' "
                    "package='com.xingin.xhs' content-desc='评论 3' clickable='true' bounds='[916,1420][1036,1530]' />"
                    "<node index='5' text='' resource-id='com.xingin.xhs:id/video_share' class='android.widget.ImageView' "
                    "package='com.xingin.xhs' content-desc='分享' clickable='true' bounds='[916,1580][1036,1690]' />"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.matrix.profile.view.VideoFeedDetailActivity"}

        self.assertTrue(_is_note_detail_context(FakeDevice()))

    def test_live_room_context_not_treated_as_note_detail(self):
        class FakeDevice:
            def dump_hierarchy(self):
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
                    "package='com.xingin.xhs' clickable='false' bounds='[0,0][1080,2340]'>"
                    "<node index='1' text='直播中' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' clickable='false' bounds='[84,128][260,180]' />"
                    "<node index='2' text='进入直播间' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' clickable='true' bounds='[780,128][1010,182]' />"
                    "<node index='3' text='主播正在直播' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' clickable='false' bounds='[84,196][340,244]' />"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"activity": "com.xingin.live.LiveRoomActivity"}

        fake_device = FakeDevice()
        self.assertFalse(_is_note_detail_context(fake_device))
        self.assertEqual(_detect_detail_content_type(fake_device), "live")

    def test_collect_note_cards_skips_live_and_video_cards(self):
        class FakeDevice:
            def dump_hierarchy(self):
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' package='com.xingin.xhs' clickable='false' bounds='[0,0][1080,2340]'>"
                    "<node index='1' text='' resource-id='' class='android.view.ViewGroup' package='com.xingin.xhs' clickable='true' bounds='[20,420][520,1030]'>"
                    "<node index='0' text='直播中' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[48,470][180,520]' />"
                    "<node index='1' text='中铁咏月台直播带看' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[48,640][420,720]' />"
                    "<node index='2' text='中铁咏月台' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='true' bounds='[48,860][260,908]' />"
                    "</node>"
                    "<node index='2' text='' resource-id='' class='android.view.ViewGroup' package='com.xingin.xhs' clickable='true' bounds='[560,420][1060,1030]'>"
                    "<node index='0' text='视频' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[588,470][660,520]' />"
                    "<node index='1' text='中铁咏月台视频讲解' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[588,640][980,720]' />"
                    "<node index='2' text='中铁咏月台' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='true' bounds='[588,860][800,908]' />"
                    "</node>"
                    "<node index='3' text='' resource-id='' class='android.view.ViewGroup' package='com.xingin.xhs' clickable='true' bounds='[20,1080][520,1690]'>"
                    "<node index='0' text='中铁咏月台户型解读' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='false' bounds='[48,1420][430,1500]' />"
                    "<node index='1' text='中铁咏月台' resource-id='' class='android.widget.TextView' package='com.xingin.xhs' clickable='true' bounds='[48,1510][260,1558]' />"
                    "</node>"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

        cards = _collect_note_cards(FakeDevice(), target_users=["中铁咏月台"], search_keyword="中铁咏月台")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].title, "中铁咏月台户型解读")

    def test_open_home_feed_note_skips_live_room_destination(self):
        fake_flow = mock.MagicMock()
        fake_flow.d = mock.MagicMock()
        fake_flow.d.window_size.return_value = (1080, 2340)
        fake_flow.recorder = mock.MagicMock()

        with mock.patch.object(
            post_register_nurture_module,
            "_collect_home_feed_cards",
            return_value=[SearchResultCard(bounds=(20, 420, 1020, 1500), title="中铁咏月台户型解读", author="中铁咏月台")],
        ), mock.patch.object(
            post_register_nurture_module,
            "_tap_search_result_card_body",
            return_value=(360, 960),
        ), mock.patch.object(
            post_register_nurture_module,
            "_wait_for_search_result_destination",
            return_value=True,
        ), mock.patch.object(
            post_register_nurture_module,
            "_is_live_room_context",
            return_value=True,
        ):
            result = post_register_nurture_module._open_home_feed_note(fake_flow, iteration_index=1, card_index=1)

        self.assertFalse(result)
        fake_flow.recorder.emit_action.assert_any_call(
            "home_feed_opened_live_room",
            iteration=1,
            card_index=1,
        )
        fake_flow.d.press.assert_called_with("back")

    def test_open_specific_target_card_recognizes_video_destination(self):
        search_xml = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
            "<hierarchy rotation='0'>"
            "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
            "package='com.xingin.xhs' clickable='false' bounds='[0,0][1080,2340]'>"
            "<node index='1' text='示例视频笔记' resource-id='' class='android.widget.TextView' clickable='false' bounds='[120,620][720,720]' />"
            "</node>"
            "</hierarchy>"
        )
        detail_xml = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
            "<hierarchy rotation='0'>"
            "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
            "package='com.xingin.xhs' clickable='false' bounds='[0,0][1080,2340]'>"
            "<node index='1' text='' resource-id='com.xingin.xhs:id/video_surface' class='android.view.SurfaceView' "
            "package='com.xingin.xhs' clickable='false' bounds='[0,240][1080,1680]' />"
            "<node index='2' text='苏州朗云' resource-id='' class='android.widget.TextView' "
            "package='com.xingin.xhs' clickable='true' bounds='[96,118][420,170]' />"
            "<node index='3' text='' resource-id='com.xingin.xhs:id/video_like' class='android.widget.ImageView' "
            "package='com.xingin.xhs' content-desc='点赞 12' clickable='true' bounds='[916,1260][1036,1370]' />"
            "<node index='4' text='' resource-id='com.xingin.xhs:id/video_comment' class='android.widget.ImageView' "
            "package='com.xingin.xhs' content-desc='评论 3' clickable='true' bounds='[916,1420][1036,1530]' />"
            "<node index='5' text='' resource-id='com.xingin.xhs:id/video_share' class='android.widget.ImageView' "
            "package='com.xingin.xhs' content-desc='分享' clickable='true' bounds='[916,1580][1036,1690]' />"
            "</node>"
            "</hierarchy>"
        )

        class FakeDevice:
            def __init__(self):
                self.state = "search"

            def dump_hierarchy(self):
                return detail_xml if self.state == "detail" else search_xml

            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                activity = (
                    "com.xingin.matrix.profile.view.VideoFeedDetailActivity"
                    if self.state == "detail"
                    else "com.xingin.matrix.search.GlobalSearchActivity"
                )
                return {"package": "com.xingin.xhs", "activity": activity}

            def click(self, x, y):
                self.state = "detail"

            def press(self, key):
                self.state = "search"

        card = SearchResultCard(
            bounds=(100, 300, 980, 980),
            title="示例视频笔记",
            author="苏州朗云",
            content_type_hint="video",
        )
        with mock.patch("time.sleep", return_value=None):
            result = _open_specific_search_result_card(
                FakeDevice(),
                card,
                target_users=["苏州朗云"],
                search_keyword="苏州朗云",
            )

        self.assertFalse(result)

    async def test_post_register_nurture_emits_watchdog_heartbeat_logs(self):
        captured_events = []

        async def event_callback(event):
            captured_events.append(dict(event))

        pipeline = XHSRegistrationPipeline(db=None, event_callback=event_callback)

        async def fake_preflight(*args, **kwargs):
            return {"success": True}

        async def fake_run_nurture(*args, **kwargs):
            await asyncio.sleep(0.05)
            return {
                "success": True,
                "nurture": {
                    "iterations_success": 1,
                    "iterations_total": 1,
                },
            }

        pipeline._run_xhs_post_stage_preflight = fake_preflight  # type: ignore[method-assign]
        config = {
            "post_register_nurture": {
                "enabled": True,
                "wait_after_profile_seconds": 0,
                "duration_minutes": 20,
                "search_tasks": [
                    {
                        "keyword": "建发璟园",
                        "target_users": ["苏州璟园|张志国"],
                    }
                ],
            }
        }

        with mock.patch.object(xhs_registration_pipeline_module, "POST_REGISTER_NURTURE_HEARTBEAT_SECONDS", 0.01), \
             mock.patch.object(xhs_registration_pipeline_module, "run_nurture", new=fake_run_nurture):
            result = await pipeline._run_post_register_nurture_if_enabled(
                {"host_ip": "192.168.2.1", "adb_port": 30001, "device_name": "slot-1"},
                config,
            )

        self.assertTrue(result.get("success"))
        self.assertTrue(
            any("养号进行中" in str(event.get("message") or "") for event in captured_events),
            msg=f"captured_events={captured_events}",
        )

    def test_video_detail_actions_use_side_action_panel(self):
        class FakeDevice:
            def __init__(self):
                self.clicked = []
                self.shell_calls = []
                self.swipes = []
                self.state = "inactive"

            def dump_hierarchy(self):
                label = "点赞 12" if self.state == "inactive" else "已点赞 12"
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
                    "package='com.xingin.xhs' content-desc='' clickable='false' bounds='[0,0][1080,2340]'>"
                    f"<node index='1' text='' resource-id='com.xingin.xhs:id/video_like' class='android.widget.ImageView' "
                    f"package='com.xingin.xhs' content-desc='{label}' clickable='true' "
                    "bounds='[904,1320][1036,1452]' />"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

            def click(self, x, y):
                self.clicked.append((x, y))
                self.state = "active"

            def swipe(self, *args):
                self.swipes.append(args)

            def shell(self, command):
                self.shell_calls.append(command)

        fake_device = FakeDevice()
        with mock.patch("time.sleep", return_value=None), \
             mock.patch("xiaohongshu_interact_note.handle_system_dialogs", return_value=None):
            result = _ensure_note_action_active(
                fake_device,
                action_name="like_note",
                inactive_prefixes=["点赞"],
                active_prefixes=["已点赞"],
                content_type="video",
            )

        self.assertEqual(result.get("action_state"), "activated")
        self.assertEqual(result.get("content_type"), "video")
        self.assertEqual(len(fake_device.clicked), 1)

    def test_note_like_action_falls_back_to_bottom_toolbar_when_label_missing(self):
        class FakeDevice:
            def __init__(self):
                self.clicked = []
                self.shell_calls = []
                self.swipes = []
                self.state = "inactive"

            def dump_hierarchy(self):
                like_node = ""
                if self.state == "active":
                    like_node = (
                        "<node index='5' text='' resource-id='' class='android.widget.TextView' "
                        "package='com.xingin.xhs' content-desc='已点赞 9' clickable='true' "
                        "bounds='[650,2190][730,2260]' />"
                    )
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
                    "package='com.xingin.xhs' content-desc='' clickable='false' bounds='[0,0][1080,2340]'>"
                    "<node index='1' text='说点什么' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' content-desc='' clickable='true' bounds='[60,2190][330,2260]' />"
                    f"{like_node}"
                    "<node index='2' text='' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' content-desc='收藏 12' clickable='true' "
                    "bounds='[780,2190][880,2260]' />"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.xhs.detail.NoteActivity"}

            def click(self, x, y):
                self.clicked.append((x, y))
                self.state = "active"

            def swipe(self, *args):
                self.swipes.append(args)

            def shell(self, command):
                self.shell_calls.append(command)

        fake_device = FakeDevice()
        with mock.patch("time.sleep", return_value=None), \
             mock.patch("xiaohongshu_interact_note.handle_system_dialogs", return_value=None):
            result = _ensure_note_action_active(
                fake_device,
                action_name="like_note",
                inactive_prefixes=["点赞", "赞", "喜欢"],
                active_prefixes=["已点赞", "已赞", "取消点赞", "赞过", "已喜欢", "取消喜欢"],
                content_type="note",
            )

        self.assertEqual(result.get("action_state"), "activated")
        self.assertTrue(result.get("used_fallback"))
        self.assertEqual(len(fake_device.clicked), 1)

    def test_fast_action_confirm_uses_short_overlay_clear_and_single_recovery(self):
        class FakeDevice:
            def __init__(self):
                self.clicked = []
                self.shell_calls = []
                self.swipes = []
                self.state = "inactive"

            def dump_hierarchy(self):
                like_node = ""
                if self.state == "active":
                    like_node = (
                        "<node index='5' text='' resource-id='' class='android.widget.TextView' "
                        "package='com.xingin.xhs' content-desc='已点赞 9' clickable='true' "
                        "bounds='[650,2190][730,2260]' />"
                    )
                return (
                    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
                    "<hierarchy rotation='0'>"
                    "<node index='0' text='' resource-id='' class='android.widget.FrameLayout' "
                    "package='com.xingin.xhs' content-desc='' clickable='false' bounds='[0,0][1080,2340]'>"
                    "<node index='1' text='说点什么' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' content-desc='' clickable='true' bounds='[60,2190][330,2260]' />"
                    f"{like_node}"
                    "<node index='2' text='' resource-id='' class='android.widget.TextView' "
                    "package='com.xingin.xhs' content-desc='收藏 12' clickable='true' "
                    "bounds='[780,2190][880,2260]' />"
                    "</node>"
                    "</hierarchy>"
                )

            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.xhs.detail.NoteActivity"}

            def click(self, x, y):
                self.clicked.append((x, y))
                self.state = "active"

            def swipe(self, *args):
                self.swipes.append(args)

            def shell(self, command):
                self.shell_calls.append(command)

        fake_device = FakeDevice()
        with mock.patch("time.sleep", return_value=None) as sleep_mock, \
             mock.patch("xiaohongshu_interact_note.handle_system_dialogs", return_value=None):
            result = _ensure_note_action_active(
                fake_device,
                action_name="like_note",
                inactive_prefixes=["点赞", "赞", "喜欢"],
                active_prefixes=["已点赞", "已赞", "取消点赞", "赞过", "已喜欢", "取消喜欢"],
                content_type="note",
                fast_confirm=True,
            )

        self.assertEqual(result.get("action_state"), "activated")
        self.assertTrue(result.get("fast_confirm"))
        self.assertEqual(len(fake_device.clicked), 1)
        self.assertEqual(len(fake_device.shell_calls), 2)
        self.assertTrue(all(call.args[0] <= 0.12 for call in sleep_mock.call_args_list if call.args))

    def test_probe_style_iteration_skips_noop_flip_and_comment_logs(self):
        class FakeRecorder:
            def __init__(self):
                self.skip_steps = []
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                self.skip_steps.append((step, reason, dict(data)))

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["苏州璟园|张志国"],
                    target_note_title_keywords=None,
                    image_swipes=3,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="建发璟园", mode="keyword")]
                self.current_search_keyword = ""
                self.current_search_plan_source_titles = ("姑苏老城里居然藏了1000㎡独栋",)
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"苏州璟园|张志国": 0}
                self.target_title_processed_counts = {}

            def _all_search_requirements_completed(self):
                return self.target_processed_counts.get("苏州璟园|张志国", 0) > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [user for user, count in self.target_processed_counts.items() if count <= 0]

            def _remaining_target_titles(self):
                return []

            def _find_next_target_card(self, search_attempt):
                if self.processed_card_signatures:
                    return None
                return SearchResultCard(
                    bounds=(100, 300, 980, 900),
                    title="示例视频笔记",
                    author="苏州璟园|张志国",
                    matched_target_user="苏州璟园|张志国",
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "video"
                self.current_target_user = card.matched_target_user or card.author
                self.current_card_signature = "card-1"
                return {
                    "detail_author": card.author,
                    "content_type": "video",
                    "matched_target_user": self.current_target_user,
                    "card_signature": self.current_card_signature,
                }

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _like_note_step(self):
                return {"action_state": "activated"}

            def _collect_note_step(self):
                return {"action_state": "activated"}

            def _flip_images_step(self):
                raise AssertionError("video target flow should not flip images")

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "video",
                     "detail_author": "苏州璟园|张志国",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=1,
                max_note_swipes=2,
                like=False,
                collect=False,
            )

        self.assertTrue(result.get("completed_all_targets"))
        skipped_step_names = [item[0] for item in flow.recorder.skip_steps]
        self.assertNotIn("flip_images", skipped_step_names)
        self.assertNotIn("comment_note", skipped_step_names)
        self.assertNotIn("like_note", skipped_step_names)
        self.assertNotIn("collect_note", skipped_step_names)

    def test_probe_style_iteration_skips_video_like_and_collect_actions(self):
        class FakeRecorder:
            def __init__(self):
                self.skip_steps = []
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                self.skip_steps.append((step, reason, dict(data)))

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["苏州璟园|张志国"],
                    target_note_title_keywords=None,
                    image_swipes=2,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="建发璟园", mode="keyword")]
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"苏州璟园|张志国": 0}
                self.target_title_processed_counts = {}

            def _all_search_requirements_completed(self):
                return self.target_processed_counts.get("苏州璟园|张志国", 0) > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [user for user, count in self.target_processed_counts.items() if count <= 0]

            def _remaining_target_titles(self):
                return []

            def _find_next_target_card(self, search_attempt):
                if self.processed_card_signatures:
                    return None
                return SearchResultCard(
                    bounds=(100, 300, 980, 900),
                    title="示例视频笔记",
                    author="苏州璟园|张志国",
                    matched_target_user="苏州璟园|张志国",
                    content_type_hint="video",
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "video"
                self.current_target_user = card.matched_target_user or card.author
                self.current_card_signature = "card-video-1"
                return {
                    "detail_author": card.author,
                    "content_type": "video",
                    "matched_target_user": self.current_target_user,
                    "card_signature": self.current_card_signature,
                }

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _like_note_step(self):
                raise AssertionError("video target flow should not like")

            def _collect_note_step(self):
                raise AssertionError("video target flow should not collect")

            def _flip_images_step(self):
                raise AssertionError("video target flow should not flip images")

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "video",
                     "detail_author": "苏州璟园|张志国",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=1,
                max_note_swipes=2,
                like=True,
                collect=True,
            )

        self.assertTrue(result.get("completed_all_targets"))
        action_names = [item[0] for item in flow.recorder.actions]
        self.assertIn("skip_video_like", action_names)
        self.assertIn("skip_video_collect", action_names)

    def test_probe_style_iteration_follows_author_after_target_note_hit(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []
                self.skip_steps = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                self.skip_steps.append((step, reason, dict(data)))

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["苏州璟园|张志国"],
                    target_note_title_keywords=None,
                    image_swipes=0,
                    follow_author=True,
                    browse_only=False,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="建发璟园", mode="keyword")]
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"苏州璟园|张志国": 0}
                self.target_title_processed_counts = {}
                self.follow_called = False

            def _all_search_requirements_completed(self):
                return self.target_processed_counts.get("苏州璟园|张志国", 0) > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [user for user, count in self.target_processed_counts.items() if count <= 0]

            def _remaining_target_titles(self):
                return []

            def _find_next_target_card(self, search_attempt):
                if self.processed_card_signatures:
                    return None
                return SearchResultCard(
                    bounds=(100, 300, 980, 900),
                    title="示例图文笔记",
                    author="苏州璟园|张志国",
                    matched_target_user="苏州璟园|张志国",
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_target_user = card.matched_target_user or card.author
                self.current_card_signature = "card-note-1"
                return {
                    "detail_author": card.author,
                    "content_type": "note",
                    "matched_target_user": self.current_target_user,
                    "card_signature": self.current_card_signature,
                }

            def _follow_author_step(self):
                self.follow_called = True
                return {"action": "follow_author", "follow_state": "followed"}

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _like_note_step(self):
                return {"action_state": "activated"}

            def _collect_note_step(self):
                return {"action_state": "activated"}

            def _flip_images_step(self):
                raise AssertionError("image_swipes is 0")

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "note",
                     "detail_author": "苏州璟园|张志国",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
            )

        self.assertTrue(result.get("completed_all_targets"))
        self.assertTrue(flow.follow_called)

    def test_probe_style_iteration_continues_to_expand_titles_after_first_user_hit(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                return None

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="苏州朗云",
                    target_users=["苏州朗云｜谢灯月"],
                    target_note_title_keywords=["标题A", "标题B"],
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="苏州朗云", mode="keyword")]
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"苏州朗云｜谢灯月": 0}
                self.target_title_processed_counts = {"标题A": 0, "标题B": 0}
                self._cards = [
                    SearchResultCard(
                        bounds=(100, 300, 980, 900),
                        title="标题A",
                        author="苏州朗云｜谢灯月",
                        matched_target_user="苏州朗云｜谢灯月",
                        matched_title_keyword="标题A",
                    ),
                    SearchResultCard(
                        bounds=(100, 950, 980, 1550),
                        title="标题B",
                        author="苏州朗云｜谢灯月",
                        matched_target_user="苏州朗云｜谢灯月",
                        matched_title_keyword="标题B",
                    ),
                ]

            def _all_search_requirements_completed(self):
                return self.target_processed_counts.get("苏州朗云｜谢灯月", 0) >= 1

            def _all_search_expansion_targets_completed(self):
                return (
                    self._all_search_requirements_completed()
                    and all(count > 0 for count in self.target_title_processed_counts.values())
                )

            def _remaining_target_users(self):
                if self.target_processed_counts.get("苏州朗云｜谢灯月", 0) >= 1:
                    return []
                return ["苏州朗云｜谢灯月"]

            def _remaining_target_titles(self):
                return [title for title, count in self.target_title_processed_counts.items() if count <= 0]

            def _find_next_target_card(self, search_attempt):
                for card in self._cards:
                    signature = _build_card_signature(card)
                    if signature in self.processed_card_signatures:
                        continue
                    return card
                return None

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_card_signature = _build_card_signature(card)
                return {
                    "detail_author": card.author,
                    "content_type": "note",
                    "matched_target_user": self.current_target_user,
                    "matched_title_keyword": self.current_matched_title_keyword,
                    "card_signature": self.current_card_signature,
                }

            def _pick_next_comment_text(self):
                return None

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "note",
                     "detail_author": "苏州朗云｜谢灯月",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
            )

        self.assertTrue(result.get("completed_all_targets"))
        self.assertEqual(result.get("processed_notes"), 2)
        self.assertEqual(flow.target_processed_counts.get("苏州朗云｜谢灯月"), 2)
        self.assertEqual(flow.target_title_processed_counts.get("标题A"), 1)
        self.assertEqual(flow.target_title_processed_counts.get("标题B"), 1)

    def test_probe_style_iteration_continues_link_specs_without_target_users(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                return None

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=[],
                    target_note_title_keywords=[],
                    image_swipes=0,
                    follow_author=False,
                    browse_only=False,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="建发璟园", mode="keyword")]
                self.target_note_specs = [{"key": "spec-a"}, {"key": "spec-b"}]
                self.target_spec_processed_counts = {"spec-a": 0, "spec-b": 0}
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self._cards = [
                    SearchResultCard(
                        bounds=(100, 300, 980, 900),
                        title="笔记A",
                        author="作者A",
                        matched_target_spec_key="spec-a",
                    ),
                    SearchResultCard(
                        bounds=(100, 950, 980, 1550),
                        title="笔记B",
                        author="作者B",
                        matched_target_spec_key="spec-b",
                    ),
                ]

            def _all_search_requirements_completed(self):
                return self._all_target_specs_completed()

            def _all_search_expansion_targets_completed(self):
                return self._all_target_specs_completed()

            def _all_target_specs_completed(self):
                return not self._remaining_target_spec_keys()

            def _remaining_target_users(self):
                return []

            def _remaining_target_titles(self):
                return []

            def _remaining_target_spec_keys(self):
                return [
                    key
                    for key, count in self.target_spec_processed_counts.items()
                    if count <= 0
                ]

            def _find_next_target_card(self, search_attempt):
                for card in self._cards:
                    signature = _build_card_signature(card)
                    if signature in self.processed_card_signatures:
                        continue
                    return card
                return None

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_target_user = card.author
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_card_signature = _build_card_signature(card)
                return {
                    "detail_author": card.author,
                    "content_type": "note",
                    "matched_target_user": self.current_target_user,
                    "matched_target_spec_key": self.current_matched_target_spec_key,
                    "card_signature": self.current_card_signature,
                }

            def _pick_next_comment_text(self):
                return None

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "note",
                     "detail_author": "作者",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
            )

        self.assertTrue(result.get("completed_all_targets"))
        self.assertEqual(result.get("processed_notes"), 2)
        self.assertEqual(flow.target_spec_processed_counts, {"spec-a": 1, "spec-b": 1})

    def test_title_query_continues_after_other_title_hit(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                return None

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["苏州买房专业户", "小叶带你看好房"],
                    target_note_title_keywords=["姑苏老城里居然藏了1000㎡独栋", "姑苏1000多平的独栋豪宅"],
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_search_plans = [
                    post_register_nurture_module.SearchKeywordPlan(
                        query="姑苏老城里居然藏了1000㎡独栋",
                        mode="title_short",
                        source_titles=("姑苏老城里居然藏了1000㎡独栋",),
                    )
                ]
                self.current_search_keyword = ""
                self.current_search_plan_source_titles = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"苏州买房专业户": 0, "小叶带你看好房": 0}
                self.target_title_processed_counts = {
                    "姑苏老城里居然藏了1000㎡独栋": 0,
                    "姑苏1000多平的独栋豪宅": 0,
                }
                self._cards = [
                    SearchResultCard(
                        bounds=(100, 300, 980, 900),
                        title="姑苏1000多平的独栋豪宅",
                        author="小叶带你看好房",
                        matched_target_user="小叶带你看好房",
                        matched_title_keyword="姑苏1000多平的独栋豪宅",
                    ),
                    SearchResultCard(
                        bounds=(100, 950, 980, 1550),
                        title="姑苏老城里居然藏了1000㎡独栋",
                        author="苏州买房专业户",
                        matched_target_user="苏州买房专业户",
                        matched_title_keyword="姑苏老城里居然藏了1000㎡独栋",
                    ),
                ]

            def _all_search_requirements_completed(self):
                return all(count > 0 for count in self.target_processed_counts.values())

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [user for user, count in self.target_processed_counts.items() if count <= 0]

            def _remaining_target_titles(self):
                return [title for title, count in self.target_title_processed_counts.items() if count <= 0]

            def _find_next_target_card(self, search_attempt):
                for card in self._cards:
                    signature = _build_card_signature(card)
                    if signature not in self.processed_card_signatures:
                        return card
                return None

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_card_signature = _build_card_signature(card)
                return {
                    "detail_author": card.author,
                    "content_type": "note",
                    "matched_target_user": self.current_target_user,
                    "matched_title_keyword": self.current_matched_title_keyword,
                    "card_signature": self.current_card_signature,
                }

            def _pick_next_comment_text(self):
                return None

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="resubmit_search"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "note",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
            )

        self.assertTrue(result.get("completed_all_targets"))
        self.assertEqual(result.get("processed_notes"), 2)
        self.assertEqual(flow.target_processed_counts.get("小叶带你看好房"), 1)
        self.assertEqual(flow.target_processed_counts.get("苏州买房专业户"), 1)

    def test_title_search_skips_completed_spec_and_uses_remaining_note_title(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["作者A", "作者B"],
                    target_note_title_keywords=["标题A", "标题B"],
                    image_swipes=0,
                    target_notes_per_user=1,
                    follow_author=False,
                    browse_only=False,
                    search_scroll_speed_factor=1.0,
                )
                self.target_search_plans = [
                    post_register_nurture_module.SearchKeywordPlan(
                        query="标题A",
                        mode="title_short",
                        source_titles=("标题A",),
                        source_spec_keys=("spec-a",),
                    ),
                    post_register_nurture_module.SearchKeywordPlan(
                        query="标题B",
                        mode="title_short",
                        source_titles=("标题B",),
                        source_spec_keys=("spec-b",),
                    ),
                ]
                self.current_search_keyword = ""
                self.current_search_plan_source_titles = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"作者A": 1, "作者B": 0}
                self.target_title_processed_counts = {"标题A": 1, "标题B": 0}
                self.target_spec_processed_counts = {"spec-a": 1, "spec-b": 0}

            def _all_search_requirements_completed(self):
                return not self._remaining_target_spec_keys()

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [user for user, count in self.target_processed_counts.items() if count <= 0]

            def _remaining_target_titles(self):
                return ["标题B"] if self.target_spec_processed_counts.get("spec-b", 0) <= 0 else []

            def _remaining_target_spec_keys(self):
                return [key for key, count in self.target_spec_processed_counts.items() if count <= 0]

            def _find_next_target_card(self, search_attempt):
                if self.current_search_plan_source_titles != ("标题B",):
                    raise AssertionError("completed title search plan should be skipped before scanning")
                return SearchResultCard(
                    bounds=(100, 300, 980, 900),
                    title="标题B",
                    author="作者B",
                    matched_target_user="作者B",
                    matched_title_keyword="标题B",
                    matched_target_spec_key="spec-b",
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_card_signature = _build_card_signature(card)
                return {
                    "detail_author": card.author,
                    "content_type": "note",
                    "matched_target_user": self.current_target_user,
                    "matched_title_keyword": self.current_matched_title_keyword,
                    "matched_target_spec_key": self.current_matched_target_spec_key,
                    "card_signature": self.current_card_signature,
                }

            def _pick_next_comment_text(self):
                return None

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()
        activated_keywords = []

        def fake_activate(flow, *, keyword, **kwargs):
            activated_keywords.append(keyword)
            flow.current_search_keyword = keyword
            return {"keyword": keyword}

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", new=fake_activate), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={
                     "browse_seconds": 1.0,
                     "scroll_count": 0,
                     "planned_swipes": 0,
                     "content_type": "note",
                 },
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
            )

        self.assertEqual(activated_keywords, ["标题B"])
        self.assertTrue(result.get("completed_all_targets"))
        self.assertEqual(flow.target_spec_processed_counts.get("spec-b"), 1)
        self.assertIn("skip_completed_title_search_query", [action for action, _ in flow.recorder.actions])
        self.assertNotIn("return_to_search_results", getattr(flow, "run_steps", []))

    def test_probe_style_iteration_skips_return_after_last_target_completed(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                self.actions.append((step, {"reason": reason, **dict(data)}))

        class FakeDevice:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["作者A"],
                    target_note_title_keywords=["标题A"],
                    image_swipes=0,
                    follow_author=False,
                    browse_only=False,
                    search_scroll_speed_factor=1.0,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="建发璟园", mode="keyword")]
                self.current_search_keyword = ""
                self.current_search_plan_source_titles = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"作者A": 0}
                self.target_title_processed_counts = {"标题A": 0}
                self.target_spec_processed_counts = {"spec-a": 0}
                self.run_steps = []

            def _all_search_requirements_completed(self):
                return self.target_spec_processed_counts.get("spec-a", 0) > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [] if self._all_search_requirements_completed() else ["作者A"]

            def _remaining_target_titles(self):
                return [] if self._all_search_requirements_completed() else ["标题A"]

            def _remaining_target_spec_keys(self):
                return [] if self._all_search_requirements_completed() else ["spec-a"]

            def _find_next_target_card(self, search_attempt):
                return SearchResultCard(
                    bounds=(100, 300, 980, 900),
                    title="标题A",
                    author="作者A",
                    matched_target_user="作者A",
                    matched_title_keyword="标题A",
                    matched_target_spec_key="spec-a",
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_card_signature = _build_card_signature(card)
                return {"detail_author": card.author, "content_type": "note"}

            def _pick_next_comment_text(self):
                return None

            def _return_to_search_results_step(self):
                raise AssertionError("last completed target should not return to search results")

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                self.run_steps.append(step)
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()
        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(
                 post_register_nurture_module,
                 "_random_browse_note",
                 return_value={"browse_seconds": 1.0, "scroll_count": 0, "planned_swipes": 0, "content_type": "note"},
             ):
            result = post_register_nurture_module.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
            )

        self.assertTrue(result.get("completed_all_targets"))
        self.assertNotIn("return_to_search_results", flow.run_steps)
        action_payloads = dict(flow.recorder.actions)
        self.assertTrue(action_payloads["all_targets_completed_after_note"]["skipped_return_to_search_results"])

    def test_probe_style_iteration_does_not_exhaust_only_keyword_plan_before_scroll_budget(self):
        class FakeRecorder:
            def __init__(self):
                self.actions = []
                self.skip_steps = []

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

            def skip_step(self, step, reason, **data):
                self.skip_steps.append((step, reason, dict(data)))

        class FakeDevice:
            def window_size(self):
                return (1080, 2340)

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["小叶带你看好房"],
                    target_note_title_keywords=["姑苏1000多平的独栋豪宅"],
                    image_swipes=0,
                    follow_author=True,
                    browse_only=False,
                    search_scroll_speed_factor=1.0,
                )
                self.target_search_plans = [post_register_nurture_module.SearchKeywordPlan(query="建发璟园", mode="keyword")]
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.target_processed_counts = {"小叶带你看好房": 0}
                self.target_title_processed_counts = {"姑苏1000多平的独栋豪宅": 0}
                self.recovered = False

            def _all_search_requirements_completed(self):
                return bool(self.target_spec_processed_counts) and all(
                    count >= 1 for count in self.target_spec_processed_counts.values()
                )

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return ["小叶带你看好房"]

            def _remaining_target_titles(self):
                return ["姑苏1000多平的独栋豪宅"]

            def _find_next_target_card(self, search_attempt):
                return None

            def _switch_search_results_to_all_latest_step(self, search_keyword):
                return {"search_keyword": search_keyword, "latest_mode_enabled": True}

            def _recover_empty_search_results_step(self, *args, **kwargs):
                self.recovered = True
                return False

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()
        monotonic_values = iter([0.0, 61.0, 62.0, 63.0, 64.0, 65.0, 66.0, 67.0, 68.0, 129.0, 130.0, 131.0, 132.0, 133.0])

        def fake_result_scroll(flow, *, index, search_keyword):
            flow.recorder.emit_action("search_results_scroll", index=index, search_keyword=search_keyword)

        with mock.patch.object(post_register_nurture_module, "activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_random_pause", return_value=0.1), \
             mock.patch.object(post_register_nurture_module, "_random_result_scroll", new=fake_result_scroll), \
             mock.patch.object(post_register_nurture_module.time, "monotonic", side_effect=lambda: next(monotonic_values, 130.0)):
            with self.assertRaisesRegex(RuntimeError, "未在搜索结果笔记流中命中目标作者笔记"):
                post_register_nurture_module.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=10,
                    min_dwell_seconds=1.0,
                    max_dwell_seconds=1.0,
                    min_note_swipes=0,
                    max_note_swipes=0,
                    like=False,
                    collect=False,
                )

        action_names = [item[0] for item in flow.recorder.actions]
        self.assertIn("search_results_scroll", action_names)
        self.assertNotIn("search_query_exhausted", action_names)
        self.assertTrue(flow.recovered)

    def test_prepare_interaction_session_reuses_matching_target_search_results(self):
        class FakeRecorder:
            def __init__(self):
                self.skips = []
                self.actions = []

            def skip_step(self, step, reason, **data):
                self.skips.append((step, reason, dict(data)))

            def emit_action(self, action, **data):
                self.actions.append((action, dict(data)))

        class FakeDevice:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.matrix.search.GlobalSearchActivity"}

        class FakeFlow:
            def __init__(self):
                self.d = FakeDevice()
                self.recorder = FakeRecorder()
                self.config = SimpleNamespace(
                    adb_device="192.168.2.125:30600",
                    cloud_name="slot7",
                    keyword="建发璟园",
                    target_users=["小叶带你看好房"],
                    target_note_title_keywords=["姑苏1000多平的独栋豪宅"],
                )
                self.current_search_keyword = ""
                self.submit_called = False
                self.switch_called = False

            def _connect_device_step(self):
                return {"adb_device": "192.168.2.125:30600"}

            def _start_app_step(self):
                raise AssertionError("matching search results should not restart app")

            def _submit_search_step(self):
                self.submit_called = True
                return {"keyword": self.config.keyword}

            def _switch_note_tab_step(self):
                self.switch_called = True
                return {"tab": "笔记"}

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return result

        flow = FakeFlow()
        with mock.patch.object(post_register_nurture_module, "_is_search_results_page", return_value=True), \
             mock.patch.object(post_register_nurture_module, "_search_results_match_keyword", return_value=True), \
             mock.patch.object(post_register_nurture_module, "handle_system_dialogs", return_value=None):
            post_register_nurture_module.prepare_interaction_session(flow)

        self.assertFalse(flow.submit_called)
        self.assertFalse(flow.switch_called)
        self.assertEqual(flow.current_search_keyword, "建发璟园")
        self.assertTrue(
            any(step == "return_to_home_before_search" and "直接复用当前结果" in reason for step, reason, _ in flow.recorder.skips)
        )

    async def test_prepare_proxy_and_location_enforces_cross_cloud_ip_guard(self):
        service = BatchNurtureService(db=None)
        await service.host_api.close()

        captured = {}

        def fake_pipeline_init(self, db=None, event_callback=None):
            self.db = db
            self.event_callback = event_callback

        async def fake_assign(self, runtime_target, proxy_config):
            captured["exclude_proxy_ips"] = list(proxy_config.get("exclude_proxy_ips") or [])
            return {
                "ip": "36.212.88.88",
                "previous_proxy_ip": "36.212.11.11",
                "area_name": "江苏省",
                "city": "苏州市",
                "lat": 31.2989,
                "lon": 120.5853,
                "countryCode": "CN",
            }

        async def fake_sync(*args, **kwargs):
            return {"success": True, "attempts_used": 1, "error": None}

        async def fake_running_ips(*args, **kwargs):
            return []

        async def fake_guard(*args, **kwargs):
            return list(kwargs.get("base_excludes") or []) + ["36.212.66.66"]

        async def fake_append_log(*args, **kwargs):
            return None

        service._load_running_public_proxy_ips = fake_running_ips  # type: ignore[method-assign]
        service._sync_fingerprint_with_retries = fake_sync  # type: ignore[method-assign]
        service._append_task_log = fake_append_log  # type: ignore[method-assign]

        with mock.patch.object(XHSRegistrationPipeline, "__init__", new=fake_pipeline_init), \
             mock.patch.object(XHSRegistrationPipeline, "_assign_proxy_if_needed", new=fake_assign), \
             mock.patch("app.services.batch_nurture_service.XHSProxyReuseGuard.build_excluded_ips", new=fake_guard):
            selected = await service._prepare_proxy_and_location(
                {
                    "device_id": 91,
                    "cloud_instance_id": 301,
                    "cloud_name": "same-cloud",
                    "current_ip": "36.212.11.11",
                    "ip_history": ["36.212.22.22"],
                    "proxy_region": "江苏省",
                    "proxy_city": "苏州市",
                    "order_id": 1134195,
                },
                {
                    "cloud_name": "same-cloud",
                    "host_ip": "192.168.2.1",
                    "api_port": 30001,
                },
                {
                    "force_new_proxy_ip": True,
                    "allow_reuse_current_proxy": False,
                    "proxy_provider": "canghaiip",
                    "continue_on_fingerprint_sync_error": True,
                },
                batch_id="nurture_demo",
                account_id=1001,
            )

        self.assertEqual(selected.get("ip"), "36.212.88.88")
        self.assertIn("36.212.11.11", captured.get("exclude_proxy_ips") or [])
        self.assertIn("36.212.22.22", captured.get("exclude_proxy_ips") or [])
        self.assertIn("36.212.66.66", captured.get("exclude_proxy_ips") or [])

    def test_nurture_runner_propagates_top_level_error(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=10)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-1",
                    keyword="建发璟园",
                    target_users=["苏州璟园|张志国"],
                    target_note_title_keywords=[],
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"苏州璟园|张志国": 0}
                self.target_title_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()

            def _all_search_requirements_completed(self):
                return bool(self.target_spec_processed_counts) and all(
                    count >= 1 for count in self.target_spec_processed_counts.values()
                )

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()

        def fake_collect_profile_with_retry(*args, **kwargs):
            return {}

        def fake_build_own_identities(profile):
            return []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_prepare_interaction_session(flow):
            return None

        def fake_configure_interaction_flow_task(*args, **kwargs):
            return None

        def fake_activate_interaction_search_task(*args, **kwargs):
            return "reuse_search_results"

        def fake_run_probe_style_iteration(*args, **kwargs):
            return {
                "processed_notes": 0,
                "processed_target_counts": {"苏州璟园|张志国": 0},
                "processed_target_title_counts": {},
                "completed_all_targets": False,
                "remaining_target_users": ["苏州璟园|张志国"],
                "remaining_target_title_keywords": [],
            }

        def fake_recover_interaction_session(*args, **kwargs):
            return "return_to_search"

        def fake_write_json(*args, **kwargs):
            return None

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", new=fake_collect_profile_with_retry), \
             mock.patch("xhs_nurture_flow.build_own_identities", new=fake_build_own_identities), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", new=fake_prepare_interaction_session), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", new=fake_recover_interaction_session), \
             mock.patch("xhs_nurture_flow.write_json", new=fake_write_json), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-1",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发璟园",
                    target_users=("苏州璟园|张志国",),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=("苏州璟园|张志国",),
                        ),
                    ),
                    duration_minutes=0.1,
                    max_iterations=1,
                ),
            )

        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), "仍有未完成搜索任务: 1 组")

    def test_nurture_runner_preserves_progress_across_multiple_search_tasks(self):
        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-multi-task-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-multi-task-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="关键词A",
                    target_users=["用户A"],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=2,
                    allow_title_search_fallback=True,
                    comment_pool=[],
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"用户A": 0}
                self.target_title_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                required_hits = max(1, int(getattr(self.config, "target_notes_per_user", 1) or 1))
                users = list(getattr(self.config, "target_users", []) or [])
                if users:
                    return all(self.target_processed_counts.get(user, 0) >= required_hits for user in users)
                return False

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()

        def fake_collect_profile_with_retry(*args, **kwargs):
            return {}

        def fake_build_own_identities(profile):
            return []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_prepare_interaction_session(flow):
            return None

        def fake_activate_interaction_search_task(*args, **kwargs):
            return "reuse_search_results"

        def fake_recover_interaction_session(*args, **kwargs):
            return "return_to_search"

        def fake_write_json(*args, **kwargs):
            return None

        def fake_run_probe_style_iteration(flow, *, iteration_index, **kwargs):
            user = list(flow.config.target_users or [None])[0]
            if user:
                flow.target_processed_counts[user] = flow.target_processed_counts.get(user, 0) + 1
                flow.processed_card_signatures.add(f"{flow.config.keyword}:{user}:{flow.target_processed_counts[user]}")
            completed = flow._all_search_requirements_completed()
            return {
                "processed_notes": 1,
                "processed_target_counts": dict(flow.target_processed_counts),
                "processed_target_title_counts": dict(flow.target_title_processed_counts),
                "completed_all_targets": completed,
                "remaining_target_users": [] if completed else [user],
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", new=fake_collect_profile_with_retry), \
             mock.patch("xhs_nurture_flow.build_own_identities", new=fake_build_own_identities), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", new=fake_prepare_interaction_session), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", new=fake_recover_interaction_session), \
             mock.patch("xhs_nurture_flow.write_json", new=fake_write_json), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="关键词A",
                    target_users=("用户A",),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="关键词A",
                            target_users=("用户A",),
                        ),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="关键词B",
                            target_users=("用户B",),
                        ),
                    ),
                    target_notes_per_user=2,
                    duration_minutes=0.2,
                    max_iterations=4,
                    iteration_gap_seconds=0,
                ),
            )

        self.assertTrue(result.get("success"))
        search_task_progress = result.get("nurture", {}).get("search_task_progress") or []
        task_map = {item.get("keyword"): item for item in search_task_progress}
        self.assertEqual(task_map["关键词A"]["processed_target_counts"].get("用户A"), 2)
        self.assertEqual(task_map["关键词B"]["processed_target_counts"].get("用户B"), 2)
        self.assertTrue(task_map["关键词A"]["completed_all_targets"])
        self.assertTrue(task_map["关键词B"]["completed_all_targets"])

    def test_nurture_runner_does_not_preactivate_same_keyword_target_switch(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-same-keyword-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-same-keyword-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="建发璟园",
                    target_users=["苏州豪宅"],
                    target_note_title_keywords=["标题A"],
                    target_notes_per_user=1,
                    follow_author=True,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"苏州豪宅": 0}
                self.target_title_processed_counts = {"标题A": 0}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "note"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return all(count >= 1 for count in self.target_processed_counts.values())

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()
        activation_calls = []

        def fake_collect_profile_with_retry(*args, **kwargs):
            return {}

        def fake_build_own_identities(profile):
            return []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_prepare_interaction_session(flow):
            return None

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_processed_counts = {str(user): 0 for user in target_users or []}
            flow.target_title_processed_counts = {str(title): 0 for title in target_note_title_keywords or []}
            flow.target_spec_processed_counts = {
                "|".join([
                    str(item.get("keyword") or keyword),
                    ",".join(item.get("target_users") or []),
                    ",".join(item.get("note_title_keywords") or []),
                ]): 0
                for item in target_note_specs or []
            }

        def fake_restore_interaction_flow_task_state(flow, state):
            state = state or {}
            flow.target_processed_counts = dict(state.get("target_processed_counts") or flow.target_processed_counts)
            flow.target_title_processed_counts = dict(state.get("target_title_processed_counts") or flow.target_title_processed_counts)
            flow.processed_card_signatures = set(state.get("processed_card_signatures") or [])
            flow.rejected_card_signatures = set(state.get("rejected_card_signatures") or [])

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": dict(flow.target_processed_counts or {}),
                "target_title_processed_counts": dict(flow.target_title_processed_counts or {}),
                "target_spec_processed_counts": dict(getattr(flow, "target_spec_processed_counts", {}) or {}),
                "processed_card_signatures": sorted(flow.processed_card_signatures or set()),
                "rejected_card_signatures": sorted(flow.rejected_card_signatures or set()),
            }

        def fake_activate_interaction_search_task(*args, **kwargs):
            activation_calls.append(kwargs)
            fake_flow.current_search_keyword = str(kwargs.get("keyword") or "")
            return "resubmit_search"

        def fake_run_probe_style_iteration(flow, **kwargs):
            for user in flow.config.target_users or []:
                flow.target_processed_counts[user] = 1
            for title in flow.config.target_note_title_keywords or []:
                flow.target_title_processed_counts[title] = 1
            for key in getattr(flow, "target_spec_processed_counts", {}) or {}:
                flow.target_spec_processed_counts[key] = 1
            return {
                "processed_notes": 1,
                "processed_target_counts": dict(flow.target_processed_counts),
                "processed_target_title_counts": dict(flow.target_title_processed_counts),
                "completed_all_targets": True,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        def fake_recover_interaction_session(*args, **kwargs):
            return "return_to_search"

        def fake_write_json(*args, **kwargs):
            return None

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", new=fake_collect_profile_with_retry), \
             mock.patch("xhs_nurture_flow.build_own_identities", new=fake_build_own_identities), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", new=fake_prepare_interaction_session), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", new=fake_restore_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", new=fake_recover_interaction_session), \
             mock.patch("xhs_nurture_flow.write_json", new=fake_write_json), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发璟园",
                    target_users=(),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=("苏州豪宅",),
                            note_title_keywords=("标题A",),
                        ),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=("苏州买房专业户",),
                            note_title_keywords=("标题B",),
                        ),
                    ),
                    duration_minutes=0.5,
                    max_iterations=2,
                    iteration_gap_seconds=0,
                    follow_author=True,
                ),
            )

        self.assertTrue(result.get("success"))
        self.assertEqual(activation_calls, [])
        progress = (result.get("nurture") or {}).get("search_task_progress") or []
        self.assertEqual(len(progress), 1)
        self.assertEqual(len(progress[0].get("target_note_specs") or []), 2)

    def test_nurture_runner_mixed_first_session_collapses_same_keyword_targets(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-mixed-collapsed-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-mixed-collapsed-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="建发璟园",
                    target_users=["苏州豪宅"],
                    target_note_title_keywords=["标题A"],
                    target_notes_per_user=1,
                    follow_author=True,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "note"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return all(count >= 1 for count in (self.target_spec_processed_counts or {}).values())

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()
        configured_tasks = []

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_processed_counts = {str(user): 0 for user in flow.config.target_users}
            flow.target_title_processed_counts = {str(title): 0 for title in flow.config.target_note_title_keywords}
            flow.target_spec_processed_counts = {
                "|".join([
                    str(item.get("keyword") or keyword),
                    ",".join(item.get("target_users") or []),
                    ",".join(item.get("note_title_keywords") or []),
                ]): 0
                for item in target_note_specs or []
            }
            configured_tasks.append(
                {
                    "keyword": keyword,
                    "target_users": list(target_users or []),
                    "note_title_keywords": list(target_note_title_keywords or []),
                    "target_note_specs": list(target_note_specs or []),
                }
            )

        def fake_restore_interaction_flow_task_state(flow, state):
            return None

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": dict(flow.target_processed_counts or {}),
                "target_title_processed_counts": dict(flow.target_title_processed_counts or {}),
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts or {}),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        def fake_run_probe_style_iteration(flow, **kwargs):
            for key in flow.target_spec_processed_counts:
                flow.target_spec_processed_counts[key] = 1
            return {
                "processed_notes": 1,
                "processed_target_counts": dict(flow.target_processed_counts),
                "processed_target_title_counts": dict(flow.target_title_processed_counts),
                "completed_all_targets": True,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}), \
             mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow), \
             mock.patch("xhs_nurture_flow.prepare_home_feed_session", return_value=None), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", new=fake_restore_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", return_value="resubmit_search"), \
             mock.patch("xhs_nurture_flow.run_home_feed_browse_iteration", return_value={"processed_notes": 1}), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_home_feed_session", return_value="return_to_home_feed"), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", return_value="return_to_search_results"), \
             mock.patch("xhs_nurture_flow.write_json", return_value=None), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发璟园",
                    target_users=(),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=("苏州豪宅",),
                            note_title_keywords=("标题A",),
                            target_note_specs=(
                                {"keyword": "建发璟园", "target_users": ["苏州豪宅"], "note_title_keywords": ["标题A"]},
                            ),
                        ),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=("苏州买房找老吴",),
                            note_title_keywords=("标题B",),
                            target_note_specs=(
                                {"keyword": "建发璟园", "target_users": ["苏州买房找老吴"], "note_title_keywords": ["标题B"]},
                            ),
                        ),
                    ),
                    random_search_keywords=("朗云会所",),
                    execution_strategy="mixed_first_session",
                    duration_minutes=5,
                    target_notes_per_user=1,
                    max_iterations=3,
                    follow_author=True,
                ),
            )

        self.assertTrue(result.get("success"))
        targeted_configurations = [item for item in configured_tasks if item["target_users"]]
        self.assertTrue(targeted_configurations)
        self.assertEqual(targeted_configurations[0]["keyword"], "建发璟园")
        self.assertEqual(targeted_configurations[0]["target_users"], ["苏州豪宅", "苏州买房找老吴"])
        self.assertEqual(len(targeted_configurations[0]["target_note_specs"]), 2)
        self.assertEqual(len((result.get("nurture") or {}).get("search_task_progress") or []), 1)

    def test_nurture_runner_caps_multi_keyword_task_time_slice(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-slice-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-slice-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="关键词A",
                    target_users=["用户A"],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                    allow_title_search_fallback=True,
                    comment_pool=[],
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"用户A": 0}
                self.target_title_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return False

            def _all_search_expansion_targets_completed(self):
                return False

        fake_flow = FakeFlow()
        captured_deadline_windows = []

        def fake_collect_profile_with_retry(*args, **kwargs):
            return {}

        def fake_build_own_identities(profile):
            return []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_prepare_interaction_session(flow):
            return None

        def fake_activate_interaction_search_task(*args, **kwargs):
            return "reuse_search_results"

        def fake_recover_interaction_session(*args, **kwargs):
            return "return_to_search"

        def fake_write_json(*args, **kwargs):
            return None

        def fake_run_probe_style_iteration(flow, *, deadline_timestamp=None, **kwargs):
            captured_deadline_windows.append(deadline_timestamp - FakeDateTime.current.timestamp())
            return {
                "processed_notes": 0,
                "processed_target_counts": dict(flow.target_processed_counts),
                "processed_target_title_counts": dict(flow.target_title_processed_counts),
                "completed_all_targets": False,
                "remaining_target_users": list(flow.config.target_users or []),
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", new=fake_collect_profile_with_retry), \
             mock.patch("xhs_nurture_flow.build_own_identities", new=fake_build_own_identities), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", new=fake_prepare_interaction_session), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", new=fake_recover_interaction_session), \
             mock.patch("xhs_nurture_flow.write_json", new=fake_write_json), \
             mock.patch("time.sleep", return_value=None):
            xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="关键词A",
                    target_users=("用户A",),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(keyword="关键词A", target_users=("用户A",)),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(keyword="关键词B", target_users=("用户B",)),
                    ),
                    duration_minutes=20,
                    search_task_time_slice_seconds=180,
                    max_iterations=1,
                ),
            )

        self.assertEqual(len(captured_deadline_windows), 1)
        self.assertTrue(captured_deadline_windows)
        self.assertTrue(all(window <= 180.0 for window in captured_deadline_windows))

    def test_nurture_runner_stops_on_fatal_search_submit_error(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-fatal-search-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-fatal-search-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="关键词A",
                    target_users=["用户A"],
                    target_note_title_keywords=[],
                    target_notes_per_user=1,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"用户A": 0}
                self.target_title_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return False

            def _all_search_expansion_targets_completed(self):
                return False

        fake_flow = FakeFlow()
        fatal_message = "任务切换搜索词失败，已禁止重启小红书后重试: 标题A"
        activate_calls = []
        probe_calls = []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])

        def fake_activate_interaction_search_task(*args, **kwargs):
            activate_calls.append(kwargs.get("keyword"))
            raise RuntimeError(fatal_message)

        def fake_run_probe_style_iteration(*args, **kwargs):
            probe_calls.append(kwargs)
            raise RuntimeError(fatal_message)

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": dict(flow.target_processed_counts),
                "target_title_processed_counts": dict(flow.target_title_processed_counts),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}), \
             mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", return_value="return_to_search"), \
             mock.patch("xhs_nurture_flow.write_json", return_value=None), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="关键词A",
                    target_users=("用户A",),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(keyword="关键词A", target_users=("用户A",)),
                    ),
                    duration_minutes=20,
                    max_consecutive_failures=0,
                    max_iterations=5,
                    iteration_gap_seconds=0,
                ),
            )

        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), fatal_message)
        self.assertEqual(activate_calls, [])
        self.assertEqual(len(probe_calls), 1)
        self.assertEqual(len(result["nurture"]["iterations"]), 1)

    def test_nurture_runner_target_note_packages_advance_after_finite_plan(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="建发璟园",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return bool(self.target_spec_processed_counts) and all(
                    count >= 1 for count in self.target_spec_processed_counts.values()
                )

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()
        captured_keywords = []
        captured_deadline_windows = []
        captured_title_fallback_flags = []

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_processed_counts = {}
            flow.target_title_processed_counts = {}
            flow.target_spec_processed_counts = {
                xhs_nurture_runner_module._target_note_spec_key(item, default_keyword=keyword): 0
                for index, item in enumerate(target_note_specs or [], start=1)
            }

        def fake_restore_interaction_flow_task_state(flow, state):
            state = state or {}
            flow.target_spec_processed_counts.update(state.get("target_spec_processed_counts") or {})

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": {},
                "target_title_processed_counts": {},
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        probe_calls = {"count": 0}

        def fake_activate_interaction_search_task(*args, deadline_timestamp=None, **kwargs):
            raise AssertionError("runner must not preactivate search before run_probe_style_iteration")

        def fake_run_probe_style_iteration(flow, *, deadline_timestamp=None, **kwargs):
            probe_calls["count"] += 1
            captured_keywords.append(flow.config.keyword)
            captured_deadline_windows.append(deadline_timestamp - FakeDateTime.current.timestamp())
            captured_title_fallback_flags.append(bool(getattr(flow.config, "allow_title_search_fallback", False)))
            if probe_calls["count"] == 1:
                first_key = next(iter(flow.target_spec_processed_counts))
                flow.target_spec_processed_counts[first_key] = 1
                return {
                    "processed_notes": 1,
                    "processed_target_counts": {},
                    "processed_target_title_counts": {},
                    "completed_all_targets": False,
                    "remaining_target_users": [],
                    "remaining_target_title_keywords": ["标题B"],
                    "deadline_reached": False,
                }
            return {
                "processed_notes": 0,
                "processed_target_counts": {},
                "processed_target_title_counts": {},
                "completed_all_targets": False,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}), \
             mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", new=fake_restore_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", return_value="return_to_search"), \
             mock.patch("xhs_nurture_flow.write_json", return_value=None), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发璟园",
                    target_users=(),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=(),
                            target_note_specs=(
                                {"note_id": "note-a", "target_users": ["作者A"], "note_title_keywords": ["标题A"]},
                                {"note_id": "note-b", "target_users": ["作者B"], "note_title_keywords": ["标题B"]},
                            ),
                        ),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发云湖上",
                            target_users=(),
                            target_note_specs=(
                                {"note_id": "note-c", "target_users": ["作者C"], "note_title_keywords": ["标题C"]},
                            ),
                        ),
                    ),
                    duration_minutes=20,
                    search_task_time_slice_seconds=180,
                    max_iterations=3,
                    iteration_gap_seconds=0,
                ),
            )

        self.assertEqual(captured_keywords, ["建发璟园", "建发云湖上"])
        self.assertFalse(any(captured_title_fallback_flags))
        self.assertGreaterEqual(captured_deadline_windows[0], (20 * 60.0) - 12.0)
        self.assertLessEqual(captured_deadline_windows[0], 20 * 60.0)
        self.assertTrue(result.get("success"))
        self.assertFalse(result["nurture"]["completed_all_targets"])
        self.assertFalse(result["nurture"]["completed_all_required_targets"])
        self.assertTrue(result["nurture"]["all_search_tasks_attempted"])
        self.assertTrue(result["nurture"]["completed_with_unfound"])
        self.assertEqual(result["nurture"]["remaining_search_tasks"], [])
        self.assertEqual(len(result["nurture"]["unfound_search_tasks"]), 2)
        self.assertEqual(
            result["nurture"]["unfound_search_tasks"][0]["exhausted_reason"],
            "not_found_after_all_searches",
        )
        summary = result["nurture"]["target_note_package_summary"]
        self.assertEqual(summary["target_note_total"], 3)
        self.assertEqual(summary["target_note_found"], 1)
        self.assertEqual(summary["target_note_unfound"], 2)
        first_task_specs = result["nurture"]["search_task_progress"][0]["target_note_specs"]
        self.assertEqual(first_task_specs[0]["processed_count"], 1)
        self.assertEqual(first_task_specs[0]["note_id"], "note-a")

    def test_nurture_runner_target_note_packages_switch_after_no_hit_error(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-error-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-error-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="建发璟园",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return bool(self.target_spec_processed_counts) and all(
                    count >= 1 for count in self.target_spec_processed_counts.values()
                )

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()
        captured_keywords = []

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_spec_processed_counts = {
                xhs_nurture_runner_module._target_note_spec_key(item, default_keyword=keyword): 0
                for item in target_note_specs or []
            }

        def fake_restore_interaction_flow_task_state(flow, state):
            flow.target_spec_processed_counts.update((state or {}).get("target_spec_processed_counts") or {})

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": {},
                "target_title_processed_counts": {},
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        def fake_run_probe_style_iteration(flow, **kwargs):
            captured_keywords.append(flow.config.keyword)
            if len(captured_keywords) == 1:
                raise RuntimeError("未在搜索结果笔记流中命中目标作者笔记")
            first_key = next(iter(flow.target_spec_processed_counts))
            flow.target_spec_processed_counts[first_key] = 1
            return {
                "processed_notes": 1,
                "processed_target_counts": {},
                "processed_target_title_counts": {},
                "completed_all_targets": True,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}), \
             mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", new=fake_restore_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", return_value="return_to_search") as recover_mock, \
             mock.patch("xhs_nurture_flow.write_json", return_value=None), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发璟园",
                    target_users=(),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=(),
                            target_note_specs=({"note_id": "note-a", "target_users": ["作者A"]},),
                        ),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发云湖上",
                            target_users=(),
                            target_note_specs=({"note_id": "note-b", "target_users": ["作者B"]},),
                        ),
                    ),
                    duration_minutes=20,
                    search_task_time_slice_seconds=90,
                    max_iterations=2,
                    iteration_gap_seconds=0,
                ),
            )

        self.assertEqual(captured_keywords[:2], ["建发璟园", "建发云湖上"])
        recover_mock.assert_not_called()
        self.assertTrue(result.get("success"))
        self.assertTrue(result["nurture"]["completed_with_unfound"])
        self.assertFalse(result["nurture"]["completed_with_runtime_failed"])
        self.assertEqual(result["nurture"]["remaining_search_tasks"], [])
        self.assertEqual(len(result["nurture"]["unfound_search_tasks"]), 1)
        self.assertEqual(result["nurture"]["runtime_failed_search_tasks"], [])
        summary = result["nurture"]["target_note_package_summary"]
        self.assertEqual(summary["target_note_found"], 1)
        self.assertEqual(summary["target_note_unfound"], 1)
        self.assertEqual(summary["target_note_runtime_failed"], 0)

    def test_nurture_runner_partial_package_marks_remaining_specs_unfound(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-partial-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-partial-interaction.summary.json"
            action_counts = {}

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="建发太仓朗月",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return bool(self.target_spec_processed_counts) and all(
                    count >= 1 for count in self.target_spec_processed_counts.values()
                )

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_spec_processed_counts = {
                xhs_nurture_runner_module._target_note_spec_key(item, default_keyword=keyword): 0
                for item in target_note_specs or []
            }

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": {},
                "target_title_processed_counts": {},
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        def fake_run_probe_style_iteration(flow, **kwargs):
            first_key = next(iter(flow.target_spec_processed_counts))
            flow.target_spec_processed_counts[first_key] = 1
            return {
                "processed_notes": 1,
                "processed_target_counts": {},
                "processed_target_title_counts": {"标题A": 1, "标题B": 0},
                "completed_all_targets": False,
                "remaining_target_users": [],
                "remaining_target_title_keywords": ["标题B"],
                "deadline_reached": False,
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}), \
             mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", return_value=None), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", return_value="return_to_search"), \
             mock.patch("xhs_nurture_flow.write_json", return_value=None), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发太仓朗月",
                    target_users=(),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发太仓朗月",
                            target_users=(),
                            note_title_keywords=("标题A", "标题B"),
                            target_note_specs=(
                                {"note_id": "note-a", "target_users": ["作者A"], "note_title_keywords": ["标题A"]},
                                {"note_id": "note-b", "target_users": ["作者B"], "note_title_keywords": ["标题B"]},
                            ),
                        ),
                    ),
                    duration_minutes=20,
                    search_task_time_slice_seconds=180,
                    max_iterations=1,
                    iteration_gap_seconds=0,
                ),
            )

        self.assertTrue(result.get("success"))
        self.assertTrue(result["nurture"]["completed_with_unfound"])
        self.assertEqual(result["nurture"]["remaining_search_tasks"], [])
        summary = result["nurture"]["target_note_package_summary"]
        self.assertEqual(summary["target_note_found"], 1)
        self.assertEqual(summary["target_note_unfound"], 1)
        specs = result["nurture"]["search_task_progress"][0]["target_note_specs"]
        self.assertEqual(specs[1]["status"], "not_found_after_all_searches")

    def test_nurture_runner_package_mode_requires_real_note_links(self):
        ordinary_task = xhs_nurture_runner_module.XHSNurtureSearchTask(
            keyword="关键词A",
            target_users=("用户A",),
            target_note_specs=(
                {"keyword": "关键词A", "target_users": ["用户A"], "note_title_keywords": ["标题A"]},
            ),
        )
        linked_task = xhs_nurture_runner_module.XHSNurtureSearchTask(
            keyword="建发璟园",
            target_users=(),
            target_note_specs=(
                {"keyword": "建发璟园", "note_id": "note-a", "target_users": ["作者A"]},
            ),
        )

        self.assertFalse(xhs_nurture_runner_module._task_has_link_target_note_specs(ordinary_task))
        self.assertTrue(xhs_nurture_runner_module._task_has_link_target_note_specs(linked_task))

    def test_nurture_runner_package_mode_stops_after_fatal_search_submit_error(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-fatal-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-target-note-package-fatal-interaction.summary.json"

            def __init__(self):
                self.action_counts = {}

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="建发璟园",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return bool(self.target_spec_processed_counts) and all(
                    count >= 1 for count in self.target_spec_processed_counts.values()
                )

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()
        captured_keywords = []
        fatal_message = "重进小红书后搜索失败，已禁止自动重启后重试: 建发璟园"

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_spec_processed_counts = {
                xhs_nurture_runner_module._target_note_spec_key(item, default_keyword=keyword): 0
                for item in target_note_specs or []
            }

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": {},
                "target_title_processed_counts": {},
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        def fake_run_probe_style_iteration(flow, **kwargs):
            captured_keywords.append(flow.config.keyword)
            if flow.config.keyword == "建发璟园":
                raise RuntimeError(fatal_message)
            first_key = next(iter(flow.target_spec_processed_counts))
            flow.target_spec_processed_counts[first_key] = 1
            return {
                "processed_notes": 1,
                "processed_target_counts": {},
                "processed_target_title_counts": {},
                "completed_all_targets": True,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}), \
             mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", return_value=None), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", return_value="reuse_search_results"), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", return_value="return_to_search"), \
             mock.patch("xhs_nurture_flow.write_json", return_value=None), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="建发璟园",
                    target_users=(),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发璟园",
                            target_users=(),
                            target_note_specs=({"note_id": "note-a", "target_users": ["作者A"]},),
                        ),
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="建发云湖上",
                            target_users=(),
                            target_note_specs=({"note_id": "note-b", "target_users": ["作者B"]},),
                        ),
                    ),
                    duration_minutes=20,
                    search_task_time_slice_seconds=90,
                    max_iterations=2,
                    iteration_gap_seconds=0,
                ),
            )

        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), fatal_message)
        self.assertEqual(captured_keywords, ["建发璟园"])
        self.assertFalse(result["nurture"]["all_search_tasks_attempted"])
        self.assertFalse(result["nurture"]["completed_with_unfound"])
        self.assertTrue(result["nurture"]["completed_with_runtime_failed"])
        self.assertEqual(len(result["nurture"]["remaining_search_tasks"]), 1)
        self.assertEqual(result["nurture"]["remaining_search_tasks"][0]["keyword"], "建发云湖上")
        self.assertFalse(result["nurture"]["remaining_search_tasks"][0]["attempted"])
        self.assertEqual(result["nurture"]["unfound_search_tasks"], [])
        self.assertEqual(len(result["nurture"]["runtime_failed_search_tasks"]), 1)
        self.assertIn(fatal_message, result["nurture"]["runtime_failed_search_tasks"][0]["exhausted_reason"])
        summary = result["nurture"]["target_note_package_summary"]
        self.assertEqual(summary["attempted_search_task_count"], 1)
        self.assertEqual(summary["target_note_found"], 0)
        self.assertEqual(summary["target_note_unfound"], 0)
        self.assertEqual(summary["target_note_runtime_failed"], 1)
        progress = result["nurture"]["search_task_progress"]
        self.assertTrue(progress[0]["runtime_failed"])
        self.assertEqual(progress[0]["target_note_specs"][0]["status"], "runtime_failed")
        self.assertFalse(progress[1]["attempted"])
        self.assertEqual(progress[1]["target_note_specs"][0]["status"], "pending")

    def test_nurture_runner_caps_expansion_phase_to_short_slice(self):
        class FakeDateTime:
            current = datetime(2026, 4, 17, 12, 0, 0)

            @classmethod
            def now(cls):
                value = cls.current
                cls.current = value + timedelta(seconds=1)
                return value

            @classmethod
            def fromtimestamp(cls, timestamp):
                return datetime.fromtimestamp(timestamp)

        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-expansion-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-expansion-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-4",
                    keyword="关键词A",
                    target_users=["用户A"],
                    target_note_title_keywords=["标题A"],
                    target_note_specs=[],
                    target_notes_per_user=1,
                    allow_title_search_fallback=True,
                    comment_pool=[],
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"用户A": 0}
                self.target_title_processed_counts = {"标题A": 0}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return self.target_processed_counts.get("用户A", 0) >= 1

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed() and self.target_title_processed_counts.get("标题A", 0) > 0

        fake_flow = FakeFlow()
        captured = []
        call_count = {"count": 0}

        def fake_collect_profile_with_retry(*args, **kwargs):
            return {}

        def fake_build_own_identities(profile):
            return []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_prepare_interaction_session(flow):
            return None

        def fake_activate_interaction_search_task(*args, **kwargs):
            return "reuse_search_results"

        def fake_recover_interaction_session(*args, **kwargs):
            return "return_to_search"

        def fake_write_json(*args, **kwargs):
            return None

        def fake_run_probe_style_iteration(flow, *, deadline_timestamp=None, **kwargs):
            call_count["count"] += 1
            captured.append(deadline_timestamp - FakeDateTime.current.timestamp())
            if call_count["count"] == 1:
                flow.target_processed_counts["用户A"] = 1
                return {
                    "processed_notes": 1,
                    "processed_target_counts": dict(flow.target_processed_counts),
                    "processed_target_title_counts": dict(flow.target_title_processed_counts),
                    "completed_all_targets": True,
                    "remaining_target_users": [],
                    "remaining_target_title_keywords": ["标题A"],
                }
            flow.target_title_processed_counts["标题A"] = 1
            return {
                "processed_notes": 1,
                "processed_target_counts": dict(flow.target_processed_counts),
                "processed_target_title_counts": dict(flow.target_title_processed_counts),
                "completed_all_targets": True,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch.object(xhs_nurture_runner_module, "datetime", FakeDateTime), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", new=fake_collect_profile_with_retry), \
             mock.patch("xhs_nurture_flow.build_own_identities", new=fake_build_own_identities), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", new=fake_prepare_interaction_session), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", new=fake_recover_interaction_session), \
             mock.patch("xhs_nurture_flow.write_json", new=fake_write_json), \
             mock.patch("time.sleep", return_value=None):
            xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-4",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="关键词A",
                    target_users=("用户A",),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="关键词A",
                            target_users=("用户A",),
                            note_title_keywords=("标题A",),
                        ),
                    ),
                    duration_minutes=20,
                    search_task_time_slice_seconds=180,
                    max_iterations=2,
                ),
            )

        self.assertEqual(len(captured), 2)
        self.assertLessEqual(captured[1], 60.0)

    def test_post_register_nurture_mixed_plan_keeps_single_internal_stage(self):
        stages = XHSRegistrationPipeline._build_post_register_nurture_stage_payloads(
            {
                "execution_strategy": "mixed_first_session",
                "duration_minutes": 10,
                "search_tasks": [
                    {
                        "keyword": "中铁咏月台",
                        "target_users": ["中铁咏月台"],
                    }
                ],
            }
        )
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0]["stage_key"], "mixed_first_session")
        self.assertEqual(stages[0]["stage_label"], "首轮混合养号")

    def test_post_register_nurture_stage_options_pass_mixed_execution_fields(self):
        options, meta = XHSRegistrationPipeline._build_post_register_nurture_stage_options(
            {
                "execution_strategy": "mixed_first_session",
                "targeted_task_limit": 3,
                "duration_minutes": 10,
                "random_search_keywords": ["建发璟园", "朗云会所"],
                "mixed_targeted_ratio_percent": 45,
                "mixed_home_feed_ratio_percent": 55,
                "random_search_switch_probability_percent": 80,
                "search_tasks": [
                    {
                        "keyword": "中铁咏月台",
                        "target_users": ["中铁咏月台"],
                    }
                ],
            }
        )
        self.assertEqual(options.execution_strategy, "mixed_first_session")
        self.assertEqual(options.targeted_task_limit, 3)
        self.assertEqual(list(options.random_search_keywords), ["建发璟园", "朗云会所"])
        self.assertAlmostEqual(options.mixed_targeted_ratio or 0.0, 0.45, places=6)
        self.assertAlmostEqual(options.mixed_home_feed_ratio or 0.0, 0.55, places=6)
        self.assertAlmostEqual(options.random_search_switch_probability, 0.8, places=6)
        self.assertEqual(meta["browse_entry_mode"], "search")

    def test_post_register_nurture_aggregate_keeps_target_note_progress(self):
        result = XHSRegistrationPipeline._aggregate_post_register_nurture_stage_results(
            {
                "execution_strategy": "single",
                "duration_minutes": 20,
                "search_tasks": [{"keyword": "建发璟园", "target_note_specs": [{"note_id": "note-a"}]}],
            },
            [
                {
                    "success": False,
                    "error": "目标笔记已按任务包尝试完成，仍有 1 条未找到",
                    "stage_key": "single",
                    "stage_label": "单段养号",
                    "nurture": {
                        "iterations_total": 1,
                        "iterations_success": 0,
                        "iterations_failed": 1,
                        "comments_sent_count": 1,
                        "follow_author_count": 0,
                        "action_counts": {"like_note": 2, "collect_note": 2, "comment_note": 1},
                        "completed_all_targets": False,
                        "completed_all_required_targets": False,
                        "all_search_tasks_attempted": True,
                        "completed_with_unfound": True,
                        "remaining_search_tasks": [],
                        "unfound_search_tasks": [{"keyword": "建发璟园", "attempt_count": 1}],
                        "search_task_progress": [{"keyword": "建发璟园", "target_note_found": 1}],
                        "target_note_package_summary": {
                            "target_note_package_mode": True,
                            "search_task_count": 1,
                            "attempted_search_task_count": 1,
                            "target_note_total": 2,
                            "target_note_found": 1,
                            "target_note_unfound": 1,
                            "completed_with_unfound": True,
                            "unfound_target_note_specs": [{"note_id": "note-b"}],
                        },
                        "iterations": [{"iteration": 1, "keyword": "建发璟园"}],
                    },
                }
            ],
        )

        nurture = result["nurture"]
        self.assertTrue(result["success"])
        self.assertEqual(result["error"], "")
        self.assertTrue(nurture["completed_with_unfound"])
        self.assertTrue(nurture["all_search_tasks_attempted"])
        self.assertEqual(nurture["action_counts"]["like_note"], 2)
        self.assertEqual(nurture["comments_sent_count"], 1)
        self.assertEqual(len(nurture["iterations"]), 1)
        self.assertEqual(nurture["search_task_progress"][0]["target_note_found"], 1)
        self.assertEqual(nurture["unfound_search_tasks"][0]["keyword"], "建发璟园")
        self.assertEqual(nurture["target_note_package_summary"]["target_note_unfound"], 1)
        self.assertEqual(
            nurture["target_note_package_summary"]["unfound_target_note_specs"][0]["note_id"],
            "note-b",
        )

    def test_post_register_nurture_aggregate_rejects_zero_target_note_processed(self):
        result = XHSRegistrationPipeline._aggregate_post_register_nurture_stage_results(
            {
                "execution_strategy": "single",
                "duration_minutes": 20,
                "search_tasks": [{"keyword": "建发璟园", "target_note_specs": [{"note_id": "note-a"}]}],
            },
            [
                {
                    "success": False,
                    "error": "目标笔记已按任务包尝试完成，但没有处理到任何目标笔记",
                    "stage_key": "single",
                    "stage_label": "单段养号",
                    "nurture": {
                        "completed_with_unfound": True,
                        "completed_with_runtime_failed": False,
                        "runtime_failed_search_tasks": [],
                        "target_note_processed": 0,
                        "target_note_package_summary": {
                            "target_note_package_mode": True,
                            "target_note_total": 1,
                            "target_note_found": 0,
                            "target_note_unfound": 1,
                            "completed_with_unfound": True,
                        },
                    },
                }
            ],
        )

        self.assertFalse(result["success"])
        self.assertIn("没有处理到任何目标笔记", result["error"])

    def test_nurture_runner_random_search_pool_skips_targeted_keywords(self):
        tasks = (
            xhs_nurture_runner_module.XHSNurtureSearchTask(
                keyword="中铁咏月台",
                target_users=("中铁咏月台",),
            ),
            xhs_nurture_runner_module.XHSNurtureSearchTask(
                keyword="建发璟园",
                target_users=(),
            ),
        )
        options = xhs_nurture_runner_module.XHSNurtureOptions(
            keyword="中铁咏月台",
            target_users=("中铁咏月台",),
            search_tasks=tasks,
            random_search_keywords=("龙湖天街", "中铁咏月台", "龙湖天街"),
        )

        random_tasks = xhs_nurture_runner_module._build_random_search_tasks(options, tasks)

        self.assertEqual([item.keyword for item in random_tasks], ["龙湖天街", "建发璟园"])

    def test_nurture_runner_mixed_stage_slices_respect_configured_ratios(self):
        options = xhs_nurture_runner_module.XHSNurtureOptions(
            keyword="中铁咏月台",
            target_users=("中铁咏月台",),
            duration_minutes=10,
            target_notes_per_user=1,
            mixed_targeted_ratio=0.5,
            mixed_home_feed_ratio=0.4,
        )
        targeted_tasks = (
            xhs_nurture_runner_module.XHSNurtureSearchTask(
                keyword="中铁咏月台",
                target_users=("中铁咏月台",),
            ),
        )
        random_search_tasks = (
            xhs_nurture_runner_module.XHSNurtureSearchTask(
                keyword="龙湖天街",
                target_users=(),
            ),
        )

        stages = xhs_nurture_runner_module._build_mixed_stage_slices(
            options=options,
            targeted_tasks=targeted_tasks,
            random_search_tasks=random_search_tasks,
        )

        targeted_seconds = sum(item.allocated_seconds for item in stages if item.stage_key.startswith("targeted_search_"))
        home_feed_seconds = sum(item.allocated_seconds for item in stages if item.stage_key.startswith("home_feed_random_"))
        search_random_seconds = sum(item.allocated_seconds for item in stages if item.stage_key.startswith("search_random_"))
        self.assertAlmostEqual(targeted_seconds, 300.0, places=3)
        self.assertAlmostEqual(home_feed_seconds, 120.0, places=3)
        self.assertAlmostEqual(search_random_seconds, 180.0, places=3)

    def test_nurture_runner_mixed_first_session_interleaves_random_and_targeted_segments(self):
        class FakeRecorder:
            log_file_path = PROJECT_ROOT / "tmp" / "fake-mixed-interaction.jsonl"
            summary_file_path = PROJECT_ROOT / "tmp" / "fake-mixed-interaction.summary.json"

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    "log_file_path": str(self.log_file_path),
                    "summary_file_path": str(self.summary_file_path),
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-2",
                    keyword="中铁咏月台",
                    target_users=["中铁咏月台"],
                    target_note_title_keywords=[],
                    target_notes_per_user=3,
                    follow_author=False,
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {"中铁咏月台": 0}
                self.target_title_processed_counts = {}
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "image"
                self.current_card_signature = ""
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.target_search_plans = []
                self.target_search_keywords = []

            def _all_search_requirements_completed(self):
                return self.target_processed_counts.get("中铁咏月台", 0) >= 3

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

        fake_flow = FakeFlow()
        captured_search_calls = []

        def fake_collect_profile_with_retry(*args, **kwargs):
            return {}

        def fake_build_own_identities(profile):
            return []

        def fake_build_interaction_flow(**kwargs):
            return fake_flow

        def fake_prepare_home_feed_session(flow):
            return None

        def fake_prepare_interaction_session(flow):
            return None

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            if target_users:
                flow.target_processed_counts = {str(user): flow.target_processed_counts.get(str(user), 0) for user in target_users}
            else:
                flow.target_processed_counts = {}

        def fake_restore_interaction_flow_task_state(flow, state):
            state = state or {}
            flow.target_processed_counts = dict(state.get("target_processed_counts") or {})
            flow.target_title_processed_counts = dict(state.get("target_title_processed_counts") or {})
            flow.processed_card_signatures = set(state.get("processed_card_signatures") or [])
            flow.rejected_card_signatures = set(state.get("rejected_card_signatures") or [])

        def fake_export_interaction_flow_task_state(flow):
            return {
                "target_processed_counts": dict(flow.target_processed_counts or {}),
                "target_title_processed_counts": dict(flow.target_title_processed_counts or {}),
                "processed_card_signatures": sorted(flow.processed_card_signatures or set()),
                "rejected_card_signatures": sorted(flow.rejected_card_signatures or set()),
            }

        def fake_activate_interaction_search_task(*args, **kwargs):
            return "reuse_search_results"

        def fake_run_home_feed_browse_iteration(*args, **kwargs):
            return {
                "processed_notes": 1,
                "feed_swipes": 3,
                "opened_notes": 1,
                "detail_scrolls_total": 2,
                "browse_seconds_total": 30.0,
                "skipped_profile_entries": 0,
                "skipped_open_failures": 0,
            }

        def fake_run_probe_style_iteration(flow, **kwargs):
            captured_search_calls.append(
                {
                    "keyword": flow.config.keyword,
                    "target_users": list(flow.config.target_users or []),
                    "like": kwargs.get("like"),
                    "collect": kwargs.get("collect"),
                    "allow_comment": kwargs.get("allow_comment"),
                    "allow_follow_author": kwargs.get("allow_follow_author"),
                }
            )
            if flow.config.target_users:
                current = int(flow.target_processed_counts.get("中铁咏月台", 0) or 0) + 1
                flow.target_processed_counts["中铁咏月台"] = current
                flow.processed_card_signatures.add(f"target-{current}")
                return {
                    "processed_notes": 1,
                    "processed_target_counts": dict(flow.target_processed_counts),
                    "processed_target_title_counts": {},
                    "completed_all_targets": current >= 3,
                    "remaining_target_users": [] if current >= 3 else ["中铁咏月台"],
                    "remaining_target_title_keywords": [],
                }
            return {
                "processed_notes": 1,
                "processed_target_counts": {},
                "processed_target_title_counts": {},
                "completed_all_targets": True,
                "remaining_target_users": [],
                "remaining_target_title_keywords": [],
            }

        def fake_recover_home_feed_session(*args, **kwargs):
            return "return_to_home_feed"

        def fake_recover_interaction_session(*args, **kwargs):
            return "return_to_search_results"

        def fake_write_json(*args, **kwargs):
            return None

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)), \
             mock.patch("xhs_nurture_flow.collect_profile_with_retry", new=fake_collect_profile_with_retry), \
             mock.patch("xhs_nurture_flow.build_own_identities", new=fake_build_own_identities), \
             mock.patch("xhs_nurture_flow.build_interaction_flow", new=fake_build_interaction_flow), \
             mock.patch("xhs_nurture_flow.prepare_home_feed_session", new=fake_prepare_home_feed_session), \
             mock.patch("xhs_nurture_flow.prepare_interaction_session", new=fake_prepare_interaction_session), \
             mock.patch("xhs_nurture_flow.configure_interaction_flow_task", new=fake_configure_interaction_flow_task), \
             mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", new=fake_restore_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", new=fake_export_interaction_flow_task_state), \
             mock.patch("xhs_nurture_flow.activate_interaction_search_task", new=fake_activate_interaction_search_task), \
             mock.patch("xhs_nurture_flow.run_home_feed_browse_iteration", new=fake_run_home_feed_browse_iteration), \
             mock.patch("xhs_nurture_flow.run_probe_style_iteration", new=fake_run_probe_style_iteration), \
             mock.patch("xhs_nurture_flow.recover_home_feed_session", new=fake_recover_home_feed_session), \
             mock.patch("xhs_nurture_flow.recover_interaction_session", new=fake_recover_interaction_session), \
             mock.patch("xhs_nurture_flow.write_json", new=fake_write_json), \
             mock.patch("time.sleep", return_value=None):
            result = xhs_nurture_runner_module._run_nurture_sync(
                xhs_nurture_runner_module.XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-2",
                ),
                options=xhs_nurture_runner_module.XHSNurtureOptions(
                    keyword="中铁咏月台",
                    target_users=("中铁咏月台",),
                    search_tasks=(
                        xhs_nurture_runner_module.XHSNurtureSearchTask(
                            keyword="中铁咏月台",
                            target_users=("中铁咏月台",),
                        ),
                    ),
                    random_search_keywords=("建发璟园", "朗云会所"),
                    execution_strategy="mixed_first_session",
                    duration_minutes=10,
                    target_notes_per_user=3,
                    like=True,
                    collect=True,
                    max_iterations=3,
                ),
            )

        stage_keys = [item.get("stage_key") for item in result["nurture"]["iterations"]]
        self.assertIn("home_feed_random_1", stage_keys)
        self.assertIn("search_random_1", stage_keys)
        self.assertIn("targeted_search_1", stage_keys)
        targeted_calls = [item for item in captured_search_calls if item["target_users"]]
        random_calls = [item for item in captured_search_calls if not item["target_users"]]
        self.assertGreaterEqual(len(targeted_calls), 3)
        self.assertTrue(all(item["like"] and item["collect"] for item in targeted_calls))
        self.assertTrue(all(item["allow_follow_author"] for item in targeted_calls))
        self.assertTrue(random_calls)
        self.assertTrue(all(item["keyword"] in {"建发璟园", "朗云会所"} for item in random_calls))
        self.assertTrue(all((not item["like"]) and (not item["collect"]) for item in random_calls))
        self.assertTrue(all(not item["allow_follow_author"] for item in random_calls))
        self.assertTrue(result["success"])
        self.assertEqual(result["nurture"]["execution_strategy"], "mixed_first_session")
        self.assertTrue(result["nurture"]["stage_plan"])


if __name__ == "__main__":
    unittest.main()
