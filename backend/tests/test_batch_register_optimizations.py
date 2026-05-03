import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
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
from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.api.v1.account_ops import AccountOpsNurtureDefaults  # noqa: E402
from app.api.v1.batch import BatchRegisterRequest  # noqa: E402
from app.api.v1.nurturing import NurtureBatchRequest  # noqa: E402
from app.services.cache_service import cache_service  # noqa: E402
import app.api.v1.batch as batch_api_module  # noqa: E402
from app.services.canghaiip_api import CanghaiAuthConfig, CanghaiIPClient  # noqa: E402
from app.services.fivesim_api import FiveSimClient  # noqa: E402
from app.services.xhs_message_center import XHSMessageCenterService  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_nickname_generator import XHSNicknameGenerator  # noqa: E402
from app.services.xhs_profile_history import XHSProfileHistory  # noqa: E402
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard  # noqa: E402
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402
from app.services.xhs_readonly_scan import XHSReadonlyScanService  # noqa: E402
from app.services.sms_provider import FiveSimAdapter, build_xhs_purchase_kwargs, get_default_sms_catalog, normalize_xhs_sms_country  # noqa: E402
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
from xhs_batch_scheduler import XHSBatchScheduler, now_ts  # noqa: E402
from xiaohongshu_interact_note import (  # noqa: E402
    InteractionFlowConfig,
    SearchResultCard,
    XiaohongshuInteractionFlow,
    _build_card_signature,
    _collect_note_cards,
    _detect_detail_content_type,
    _ensure_search_results_note_tab_ready,
    _ensure_note_action_active,
    _is_note_detail_context,
    _match_target_user,
    _open_specific_search_result_card,
    _switch_to_note_tab,
)


class BatchRegisterOptimizationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = BatchRegisterService(db=None)

    def test_batch_register_request_defaults_to_grizzly_portugal(self):
        request = BatchRegisterRequest()
        self.assertEqual(request.sms_platform, "grizzly_sms")
        self.assertEqual(request.sms_country, "portugal")
        self.assertEqual(request.captcha_solver, "jshook")
        self.assertTrue(request.captcha_ai_prefer)

    def test_grizzly_sms_country_defaults_to_portugal(self):
        with mock.patch.dict(os.environ, {"GRIZZLYSMS_COUNTRY": ""}, clear=False):
            self.assertEqual(normalize_xhs_sms_country(None, "grizzly_sms"), "portugal")

    def test_grizzly_default_catalog_prioritizes_portugal(self):
        catalog = get_default_sms_catalog("grizzly_sms")
        self.assertEqual(catalog["items"][0]["country"], "portugal")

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
        self.assertFalse(self.service._should_refresh_watchdog_from_event({"type": "log", "message": "普通调试输出"}))

    def test_validate_batch_preflight_fills_default_jshook(self):
        config = {"workflow_mode": "existing_devices"}
        self.service._validate_batch_preflight_config(config)
        self.assertTrue(str(config.get("jshook_command") or "").strip())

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

    def test_resolve_provider_sequence_keeps_explicit_grizzly_country_strict(self):
        with mock.patch.dict(
            os.environ,
            {"GRIZZLYSMS_COUNTRY_CANDIDATES": "portugal,australia,netherlands", "XHS_SMS_PROVIDER_FALLBACKS": "fivesim"},
            clear=False,
        ):
            sequence = xhs_register_module.resolve_provider_sequence("grizzly_sms", "portugal")
        self.assertEqual(sequence[0], ("grizzly_sms", "portugal"))
        self.assertNotIn(("grizzly_sms", "australia"), sequence)
        self.assertNotIn(("grizzly_sms", "netherlands"), sequence)
        self.assertIn(("fivesim", "portugal"), sequence)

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
                "proxy_speedtest_settle_seconds": 0,
                "proxy_same_ip_retest_attempts": 0,
            },
        )
        self.assertEqual(result.get("ip"), "36.212.23.203")
        self.assertEqual(result.get("source"), "live_exchange")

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

    def test_resolve_device_host_keeps_private_host_when_public_endpoint_only_appears_reachable(self):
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
        self.assertEqual(resolved, "192.168.2.125")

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

    async def test_scheduler_build_pipeline_config_disables_proxy_fallback_on_fresh_cloud(self):
        config = await self.scheduler._build_pipeline_config(self.scheduler.slot_bindings[0], self.scheduler.jobs[0])
        self.assertFalse(config.get("allow_proxy_fallback_without_speedtest", True))

    def test_scheduler_should_not_retry_external_resource_exhaustion(self):
        self.assertFalse(self.scheduler._should_retry(self.scheduler.jobs[0], "no_numbers_exhausted"))
        self.assertFalse(self.scheduler._should_retry(self.scheduler.jobs[0], "接码平台当前没有可用手机号"))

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


class NurtureOptimizationTests(unittest.IsolatedAsyncioTestCase):
    def test_nurture_request_defaults_use_single_exchange_attempt(self):
        request = NurtureBatchRequest()
        self.assertEqual(request.proxy_provider, "benfuip")
        self.assertEqual(request.benfuip_proxy_type, "socks5")
        self.assertEqual(request.benfuip_ipids, [])
        self.assertFalse(request.benfuip_live_exchange)
        self.assertEqual(request.canghaiip_exchange_attempts, 1)
        self.assertEqual(request.proxy_selection_attempts, 1)
        self.assertEqual(request.proxy_speedtest_retry_limit, 1)
        self.assertTrue(request.proxy_retry_only_on_speedtest)
        self.assertEqual(request.device_ready_timeout_seconds, 240)
        self.assertEqual(request.device_ready_stable_checks, 1)

    def test_account_ops_nurture_defaults_use_single_exchange_attempt(self):
        defaults = AccountOpsNurtureDefaults()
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
        self.assertFalse(
            BatchNurtureService._should_retry_ui_preflight_locally(
                "订单代理租约占用"
            )
        )

    async def test_request_cancel_can_exclude_current_worker(self):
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
            self.assertTrue(worker.cancelled())
        finally:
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
            ["3172200", "3174297", "3174298", "3174299", "3174300", "3174301", "3174302"],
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
            "xiaohongshu_interact_note.handle_system_dialogs",
            return_value=None,
        ), mock.patch(
            "xiaohongshu_interact_note._clear_transient_overlays",
            return_value=None,
        ):
            self.assertTrue(_ensure_search_results_note_tab_ready(fake_device, "苏州朗云"))
        return_to_results.assert_called_once_with(fake_device, "苏州朗云")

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
        ensure_ready.assert_called_once_with(flow.d, "苏州朗云")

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
                return False

            def _all_search_expansion_targets_completed(self):
                return False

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
                    target_notes_per_user=2,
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
                    target_notes_per_user=1,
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
        self.assertLessEqual(captured_deadline_windows[0], 180.0)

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
                    target_notes_per_user=1,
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

        def fake_configure_interaction_flow_task(flow, *, keyword, target_users, target_note_title_keywords=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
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
        self.assertTrue(random_calls)
        self.assertTrue(all(item["keyword"] in {"建发璟园", "朗云会所"} for item in random_calls))
        self.assertTrue(all((not item["like"]) and (not item["collect"]) for item in random_calls))
        self.assertTrue(result["success"])
        self.assertEqual(result["nurture"]["execution_strategy"], "mixed_first_session")
        self.assertTrue(result["nurture"]["stage_plan"])


if __name__ == "__main__":
    unittest.main()
