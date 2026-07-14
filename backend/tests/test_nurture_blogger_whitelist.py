import json
import os
import sys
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

import app.api.v1.nurturing as nurturing_api_module  # noqa: E402
import app.services.xhs_nurture_runner as nurture_runner_module  # noqa: E402
import app.services.xhs_nurture_settings as nurture_settings_module  # noqa: E402
import app.services.spider_xhs_worker as spider_worker_module  # noqa: E402
import xhs_nurture_flow as nurture_flow_module  # noqa: E402
import xiaohongshu_interact_note as interact_note_module  # noqa: E402
from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402


class NurtureBloggerSettingsTests(unittest.TestCase):
    def test_normalize_trims_splits_and_deduplicates_without_touching_identity(self):
        normalized = nurture_settings_module.normalize_priority_blogger_whitelist(
            ["  @博主甲  ", "博主甲", "Creator One\ncreator one", "博主乙，博主丙"]
        )

        self.assertEqual(normalized, ["博主甲", "Creator One", "博主乙", "博主丙"])

    def test_normalize_rejects_excessive_item_length_and_count(self):
        with self.assertRaisesRegex(ValueError, "64"):
            nurture_settings_module.normalize_priority_blogger_whitelist(["x" * 65])
        with self.assertRaisesRegex(ValueError, "100"):
            nurture_settings_module.normalize_priority_blogger_whitelist(
                [f"博主{index}" for index in range(101)]
            )

    def test_corrupt_persisted_whitelist_degrades_to_empty_in_non_strict_mode(self):
        self.assertEqual(
            nurture_settings_module.normalize_priority_blogger_whitelist(
                {"unexpected": "shape"},
                strict=False,
            ),
            [],
        )

    def test_settings_save_load_is_atomic_and_preserves_unknown_fields(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "nested" / "xhs_nurture_runtime.json"
            settings_path.parent.mkdir(parents=True)
            settings_path.write_text(
                json.dumps({"future_setting": True}, ensure_ascii=False),
                encoding="utf-8",
            )

            saved = nurture_settings_module.save_priority_blogger_whitelist(
                ["博主甲", "@博主甲", "博主乙"],
                settings_path,
            )

            self.assertEqual(saved, ["博主甲", "博主乙"])
            self.assertEqual(
                nurture_settings_module.get_priority_blogger_whitelist(settings_path),
                ["博主甲", "博主乙"],
            )
            payload = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertTrue(payload["future_setting"])
            self.assertEqual(payload["priority_blogger_whitelist"], ["博主甲", "博主乙"])
            self.assertEqual(list(settings_path.parent.glob("*.tmp")), [])

    def test_old_settings_file_synthesizes_profile_without_migration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "xhs_nurture_runtime.json"
            settings_path.write_text(
                json.dumps({"priority_blogger_whitelist": ["博主甲 | red001"]}, ensure_ascii=False),
                encoding="utf-8",
            )

            settings = nurture_settings_module.load_xhs_nurture_settings(settings_path)

            self.assertEqual(settings["priority_blogger_whitelist"], ["博主甲 | red001"])
            self.assertEqual(settings["priority_blogger_profiles"][0]["nickname"], "博主甲")
            self.assertEqual(settings["priority_blogger_profiles"][0]["red_id"], "red001")
            self.assertEqual(settings["priority_blogger_profiles"][0]["identity_key"], "red:red001")

    def test_profile_merge_is_idempotent_and_does_not_overwrite_with_empty_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "xhs_nurture_runtime.json"
            first = nurture_settings_module.merge_priority_blogger_profiles(
                [{
                    "user_id": "uid-1",
                    "nickname": "博主甲",
                    "red_id": "red001",
                    "avatar_url": "https://img/one.jpg",
                    "source_note_ids": ["note-1"],
                }],
                settings_path,
            )
            second = nurture_settings_module.merge_priority_blogger_profiles(
                [{
                    "user_id": "uid-1",
                    "nickname": "",
                    "red_id": "",
                    "avatar_url": "",
                    "source_note_ids": ["note-1", "note-2"],
                }],
                settings_path,
            )
            third = nurture_settings_module.merge_priority_blogger_profiles(
                [{
                    "user_id": "uid-1",
                    "source_note_ids": ["note-1", "note-2"],
                }],
                settings_path,
            )

            self.assertEqual((first["added"], first["updated"], first["unchanged"]), (1, 0, 0))
            self.assertEqual((second["added"], second["updated"], second["unchanged"]), (0, 1, 0))
            self.assertEqual((third["added"], third["updated"], third["unchanged"]), (0, 0, 1))
            profile = third["priority_blogger_profiles"][0]
            self.assertEqual(profile["nickname"], "博主甲")
            self.assertEqual(profile["red_id"], "red001")
            self.assertEqual(profile["avatar_url"], "https://img/one.jpg")
            self.assertEqual(profile["source_note_ids"], ["note-1", "note-2"])
            self.assertEqual(profile["source_note_count"], 2)

    def test_same_nickname_with_different_user_ids_remains_separate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "xhs_nurture_runtime.json"
            result = nurture_settings_module.merge_priority_blogger_profiles(
                [
                    {"user_id": "uid-1", "nickname": "同名博主", "red_id": "red001"},
                    {"user_id": "uid-2", "nickname": "同名博主", "red_id": "red002"},
                ],
                settings_path,
            )

            self.assertEqual(result["added"], 2)
            self.assertEqual(len(result["priority_blogger_profiles"]), 2)
            self.assertEqual(
                {item["identity_key"] for item in result["priority_blogger_profiles"]},
                {"user:uid-1", "user:uid-2"},
            )
            self.assertEqual(
                result["priority_blogger_whitelist"],
                ["同名博主 | red001", "同名博主 | red002"],
            )

    def test_nickname_fallback_does_not_cross_merge_unrelated_stable_ids(self):
        profiles = nurture_settings_module.normalize_priority_blogger_profiles(
            [
                {"user_id": "uid-1", "nickname": "同名博主"},
                {"red_id": "red002", "nickname": "同名博主"},
            ]
        )

        self.assertEqual(len(profiles), 2)
        self.assertEqual({item["identity_key"] for item in profiles}, {"user:uid-1", "red:red002"})

    def test_ambiguous_same_name_without_red_id_is_rejected_atomically(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "xhs_nurture_runtime.json"
            nurture_settings_module.merge_priority_blogger_profiles(
                [{"user_id": "uid-1", "nickname": "同名博主"}],
                settings_path,
            )
            before = settings_path.read_text(encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "同名博主需补齐小红书号"):
                nurture_settings_module.merge_priority_blogger_profiles(
                    [{"user_id": "uid-2", "nickname": "同名博主", "red_id": "red002"}],
                    settings_path,
                )

            self.assertEqual(settings_path.read_text(encoding="utf-8"), before)

    def test_profile_normalize_enforces_unique_count_only_in_strict_mode(self):
        values = [{"user_id": f"uid-{index}", "nickname": f"博主{index}"} for index in range(101)]

        with self.assertRaisesRegex(ValueError, "100"):
            nurture_settings_module.normalize_priority_blogger_profiles(values)
        self.assertEqual(
            len(nurture_settings_module.normalize_priority_blogger_profiles(values, strict=False)),
            100,
        )

    def test_note_payload_extracts_existing_red_id_without_network_lookup(self):
        payload = nurturing_api_module.ContentReferenceService._normalize_note_payload(
            "https://www.xiaohongshu.com/explore/note1",
            {
                "noteId": "note1",
                "user": {
                    "userId": "uid-1",
                    "nickname": "博主甲",
                    "red_id": "red001",
                },
            },
        )

        self.assertEqual(payload["author_id"], "uid-1")
        self.assertEqual(payload["author_red_id"], "red001")

    def test_worker_normalizes_basic_info_profile(self):
        profile = spider_worker_module._normalize_user_profile(
            {"user_id": "uid-1", "source_note_ids": ["note-1"]},
            {
                "data": {
                    "basic_info": {
                        "nickname": "博主甲",
                        "red_id": "red001",
                        "imageb": "http://img/one.jpg",
                    }
                }
            },
        )

        self.assertEqual(profile["nickname"], "博主甲")
        self.assertEqual(profile["red_id"], "red001")
        self.assertEqual(profile["avatar_url"], "https://img/one.jpg")

    def test_worker_resolve_keeps_per_author_failures_isolated(self):
        class FakeApi:
            base_url = "https://edith.xiaohongshu.com"

            @staticmethod
            def get_user_info(user_id, _cookie, _proxies):
                if user_id == "uid-fail":
                    return False, "risk limited", None
                return True, "", {
                    "data": {
                        "basic_info": {
                            "nickname": "博主甲",
                            "red_id": "red001",
                            "imageb": "https://img/one.jpg",
                        }
                    }
                }

        with tempfile.TemporaryDirectory() as temp_dir, mock.patch.object(
            spider_worker_module,
            "_load_api",
            return_value=FakeApi(),
        ):
            result = spider_worker_module._run_resolve_bloggers(
                {
                    "spider_root": temp_dir,
                    "cookie": "secret-cookie",
                    "bloggers": [
                        {"user_id": "uid-ok"},
                        {"user_id": "uid-ok"},
                        {"user_id": "uid-fail", "nickname": "失败博主"},
                    ],
                }
            )

        self.assertEqual(result["summary"]["unique_user_count"], 2)
        self.assertEqual(result["summary"]["resolved_count"], 1)
        self.assertEqual(result["summary"]["failed_count"], 1)
        self.assertEqual([item["resolve_status"] for item in result["profiles"]], ["resolved", "failed"])
        self.assertNotIn("secret-cookie", json.dumps(result, ensure_ascii=False))

    def test_batch_request_keeps_whitelist_separate_from_target_users(self):
        request = nurturing_api_module.NurtureBatchRequest(
            account_ids=[1],
            keyword="主搜索词",
            target_users=["目标作者"],
            priority_blogger_whitelist=["优先博主"],
        )

        payload = request.model_dump()
        self.assertEqual(payload["target_users"], ["目标作者"])
        self.assertEqual(payload["priority_blogger_whitelist"], ["优先博主"])

    def test_build_options_passes_independent_whitelist_even_for_browse_only(self):
        options = BatchNurtureService._build_nurture_options(
            {
                "keyword": "主搜索词",
                "target_users": ["目标作者"],
                "priority_blogger_whitelist": [" @优先博主 ", "优先博主"],
                "browse_only": True,
                "like": False,
                "collect": False,
            }
        )

        self.assertEqual(tuple(options.target_users), ("目标作者",))
        self.assertEqual(tuple(options.priority_blogger_whitelist), ("优先博主",))
        self.assertTrue(options.browse_only)
        self.assertFalse(options.like)
        self.assertFalse(options.collect)

    def test_priority_blogger_match_is_exact_and_independent_of_target_users(self):
        whitelist = ["中铁咏月台|孙巧楠", "优先博主 | red001"]

        self.assertEqual(
            interact_note_module._match_priority_blogger("中铁咏月台 | 孙巧楠", whitelist),
            "中铁咏月台|孙巧楠",
        )
        self.assertIsNone(interact_note_module._match_priority_blogger("孙巧楠", whitelist))
        self.assertEqual(
            interact_note_module._match_priority_blogger("优先博主", whitelist),
            "优先博主 | red001",
        )
        self.assertEqual(
            interact_note_module._match_priority_blogger("red001", whitelist),
            "优先博主 | red001",
        )
        self.assertIsNone(interact_note_module._match_priority_blogger("普通博主", whitelist))
        self.assertIsNone(interact_note_module._match_priority_blogger("优先博主的粉丝", whitelist))

    def test_empty_or_mismatched_detail_author_rejects_priority_card(self):
        card = interact_note_module.SearchResultCard(
            bounds=(10, 10, 200, 300),
            title="白名单笔记",
            author="优先博主",
            matched_priority_blogger="优先博主",
        )
        for detail_author in ("", "其他博主"):
            device = mock.Mock()
            with (
                mock.patch.object(interact_note_module, "_tap_search_result_card_open_attempt", return_value=(50, 80)),
                mock.patch.object(interact_note_module, "_wait_for_search_result_destination", return_value=True),
                mock.patch.object(interact_note_module, "_is_live_room_context", return_value=False),
                mock.patch.object(interact_note_module, "_is_any_profile_page", return_value=False),
                mock.patch.object(interact_note_module, "_is_author_homepage", return_value=False),
                mock.patch.object(interact_note_module, "_extract_detail_author", return_value=detail_author),
                mock.patch.object(interact_note_module, "_is_own_identity", return_value=False),
            ):
                result = interact_note_module._open_specific_search_result_card(
                    device,
                    card,
                    priority_blogger_whitelist=["优先博主"],
                )

            self.assertFalse(result)
            device.press.assert_called_with("back")

    def test_non_whitelist_does_not_force_actions_in_browse_only_mode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            flow = self._build_browse_only_flow(Path(temp_dir), priority_blogger_whitelist=[])

        self.assertEqual(flow._like_note_step(), {"action_state": "disabled"})
        self.assertEqual(flow._collect_note_step(), {"action_state": "disabled"})

    def test_whitelist_keeps_like_and_collect_active_in_browse_only_mode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            flow = self._build_browse_only_flow(
                Path(temp_dir),
                priority_blogger_whitelist=["优先博主"],
            )
            flow.d = object()
            flow.current_priority_blogger = "优先博主"
            flow.current_content_type = "note"
            flow.current_detail_author = "优先博主"
            with mock.patch.object(
                interact_note_module,
                "_ensure_note_action_active",
                return_value={"action_state": "activated"},
            ) as action:
                self.assertEqual(flow._like_note_step()["action_state"], "activated")
                self.assertEqual(flow._collect_note_step()["action_state"], "activated")

        self.assertEqual(action.call_count, 2)
        self.assertEqual(action.call_args_list[0].kwargs["action_name"], "like_note")
        self.assertEqual(action.call_args_list[1].kwargs["action_name"], "collect_note")

    def test_priority_blogger_does_not_override_non_note_action_protection(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            flow = self._build_browse_only_flow(
                Path(temp_dir),
                priority_blogger_whitelist=["优先博主"],
            )
            flow.current_priority_blogger = "优先博主"
            flow.current_content_type = "video"

            self.assertEqual(flow._like_note_step()["action_state"], "skipped")
            self.assertEqual(flow._collect_note_step()["action_state"], "skipped")

    def test_priority_action_outcomes_are_counted_separately(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            flow = self._build_browse_only_flow(
                Path(temp_dir),
                priority_blogger_whitelist=["优先博主"],
            )
            flow.recorder.emit_priority_blogger_action(
                "like",
                action_state="activated",
                priority_blogger="优先博主",
            )
            flow.recorder.emit_priority_blogger_action(
                "like",
                action_state="failed",
                priority_blogger="优先博主",
            )

        self.assertEqual(flow.recorder.action_counts["priority_blogger_like"], 2)
        self.assertEqual(flow.recorder.action_counts["priority_blogger_like_satisfied"], 1)
        self.assertEqual(flow.recorder.action_counts["priority_blogger_like_failed"], 1)

        summary = nurture_runner_module._build_priority_blogger_summary(
            flow.recorder.action_counts,
            ["优先博主"],
        )
        self.assertEqual(summary["like_event_count"], 2)
        self.assertEqual(summary["like_satisfied_count"], 1)
        self.assertEqual(summary["like_failed_count"], 1)

    def test_priority_blogger_forces_actions_without_changing_normal_action_flags(self):
        self.assertEqual(
            nurture_flow_module._resolve_note_action_flags(
                like=False,
                collect=False,
                priority_blogger="优先博主",
            ),
            (True, True),
        )
        self.assertEqual(
            nurture_flow_module._resolve_note_action_flags(
                like=False,
                collect=False,
                priority_blogger="",
            ),
            (False, False),
        )

    def test_priority_blogger_note_event_is_separate_from_target_progress(self):
        self.assertEqual(
            interact_note_module._processed_note_event_name(
                matched_required_note=False,
            ),
            "priority_blogger_note_processed",
        )
        self.assertEqual(
            interact_note_module._processed_note_event_name(
                matched_required_note=True,
            ),
            "target_note_processed",
        )

    def test_standalone_whitelist_run_emits_processed_event_without_target_progress(self):
        flow = interact_note_module.XiaohongshuInteractionFlow(
            interact_note_module.InteractionFlowConfig(
                keyword="主搜索词",
                priority_blogger_whitelist=["优先博主"],
                image_swipes=0,
            )
        )
        recorder = SimpleNamespace(
            emit_action=mock.Mock(),
            emit_priority_blogger_action=mock.Mock(),
            skip_step=mock.Mock(),
            finish_run=mock.Mock(
                return_value={
                    "success": True,
                    "log_file_path": "/tmp/standalone-whitelist.jsonl",
                    "summary_file_path": "/tmp/standalone-whitelist.summary.json",
                }
            ),
        )
        flow.recorder = recorder
        flow._connect_device_step = mock.Mock(return_value={"connected": True})
        flow._start_app_step = mock.Mock(return_value={"started": True})
        flow._submit_search_step = mock.Mock(return_value={"keyword": "主搜索词"})
        flow._switch_note_tab_step = mock.Mock(return_value={"tab": "笔记"})

        def open_whitelist_note():
            flow.current_priority_blogger = "优先博主"
            flow.current_detail_author = "优先博主"
            flow.current_content_type = "note"
            return {"priority_blogger": "优先博主"}

        flow._open_note_step = mock.Mock(side_effect=open_whitelist_note)
        flow._browse_note_step = mock.Mock(return_value={"browse_seconds": 8.0})
        flow._like_note_step = mock.Mock(return_value={"action_state": "activated"})
        flow._collect_note_step = mock.Mock(return_value={"action_state": "activated"})

        def run_step(_step, action, **_kwargs):
            return action()

        flow._run_step = run_step
        result = flow.run()

        self.assertTrue(result["success"])
        processed_events = [
            call
            for call in recorder.emit_action.call_args_list
            if call.args and call.args[0] == "priority_blogger_note_processed"
        ]
        self.assertEqual(len(processed_events), 1)
        self.assertEqual(flow.target_processed_counts, {})
        self.assertEqual(flow.target_spec_processed_counts, {})
    def test_visible_priority_blogger_bypasses_only_the_home_feed_random_gate(self):
        self.assertTrue(
            nurture_flow_module._should_open_home_feed_detail(
                visible_priority_blogger="优先博主",
                has_normal_open_budget=False,
                normal_open_selected=False,
            )
        )
        self.assertFalse(
            nurture_flow_module._should_open_home_feed_detail(
                visible_priority_blogger=None,
                has_normal_open_budget=True,
                normal_open_selected=False,
            )
        )
        self.assertTrue(
            nurture_flow_module._should_open_home_feed_detail(
                visible_priority_blogger=None,
                has_normal_open_budget=True,
                normal_open_selected=True,
            )
        )

    @staticmethod
    def _build_browse_only_flow(
        run_dir: Path,
        *,
        priority_blogger_whitelist: list[str],
    ):
        return nurture_flow_module.build_interaction_flow(
            cloud_ip="127.0.0.1",
            adb_port=5555,
            cloud_name="unit-test",
            keyword="主搜索词",
            target_users=["其他目标作者"],
            target_note_title_keywords=[],
            target_notes_per_user=1,
            search_max_scrolls=3,
            search_scroll_speed_factor=1.0,
            min_dwell_seconds=1.0,
            max_dwell_seconds=2.0,
            min_note_swipes=0,
            max_note_swipes=0,
            like=False,
            collect=False,
            browse_only=True,
            priority_blogger_whitelist=priority_blogger_whitelist,
            run_dir=run_dir,
        )


class NurtureBloggerSettingsApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_get_and_post_persist_normalized_whitelist(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "xhs_nurture_runtime.json"
            with mock.patch.object(nurture_settings_module, "DEFAULT_SETTINGS_PATH", settings_path):
                updated = await nurturing_api_module.update_nurturing_settings(
                    nurturing_api_module.NurtureSettingsRequest(
                        priority_blogger_whitelist=[" @博主甲 ", "博主甲", "博主乙"]
                    )
                )
                loaded = await nurturing_api_module.get_nurturing_settings()

            self.assertEqual(updated["data"]["priority_blogger_whitelist"], ["博主甲", "博主乙"])
            self.assertEqual(loaded["data"]["priority_blogger_whitelist"], ["博主甲", "博主乙"])
            self.assertEqual(len(loaded["data"]["priority_blogger_profiles"]), 2)

    async def test_merge_api_returns_counts_and_full_profiles(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            settings_path = Path(temp_dir) / "xhs_nurture_runtime.json"
            with mock.patch.object(nurture_settings_module, "DEFAULT_SETTINGS_PATH", settings_path):
                result = await nurturing_api_module.merge_nurturing_priority_bloggers(
                    nurturing_api_module.NurturePriorityBloggerMergeRequest(
                        bloggers=[{"user_id": "uid-1", "nickname": "博主甲", "red_id": "red001"}]
                    )
                )

            self.assertEqual(result["data"]["added"], 1)
            self.assertEqual(result["data"]["updated"], 0)
            self.assertEqual(result["data"]["unchanged"], 0)
            self.assertEqual(result["data"]["priority_blogger_profiles"][0]["identity_key"], "user:uid-1")

    async def test_resolve_api_deduplicates_user_ids_and_uses_cache(self):
        gateway = nurturing_api_module.SpiderXHSGateway
        gateway._blogger_profile_cache = {}
        worker_result = {
            "success": True,
            "profiles": [{
                "user_id": "uid-1",
                "nickname": "博主甲",
                "red_id": "red001",
                "avatar_url": "https://img/one.jpg",
                "resolve_status": "resolved",
                "resolve_error": "",
            }],
        }
        with (
            mock.patch.object(gateway, "_selected_account_configs", return_value=[{"key": "test"}]),
            mock.patch.object(
                gateway,
                "resolve_auth",
                new=mock.AsyncMock(return_value={
                    "spider_root": "/tmp/spider",
                    "cookie": "secret-cookie-not-returned",
                    "api_base_url": "https://edith.xiaohongshu.com",
                    "proxy_url": "socks5://proxy",
                }),
            ),
            mock.patch.object(gateway, "_run_worker_sync", return_value=worker_result) as worker,
        ):
            request = nurturing_api_module.NurturePriorityBloggerResolveRequest(
                bloggers=[
                    {"user_id": "uid-1", "nickname": "旧名"},
                    {"user_id": "uid-1", "nickname": "重复"},
                ]
            )
            first = await nurturing_api_module.resolve_nurturing_priority_bloggers(request)
            second = await nurturing_api_module.resolve_nurturing_priority_bloggers(request)

        self.assertEqual(worker.call_count, 1)
        self.assertEqual(len(first["data"]["profiles"]), 1)
        self.assertEqual(second["data"]["profiles"][0]["resolve_status"], "cached")
        self.assertNotIn("cookie", json.dumps(first, ensure_ascii=False).lower())

    async def test_resolve_cache_does_not_reuse_previous_request_source_notes(self):
        gateway = nurturing_api_module.SpiderXHSGateway
        gateway._blogger_profile_cache = {}
        worker_result = {
            "success": True,
            "profiles": [{
                "user_id": "uid-1",
                "nickname": "博主甲",
                "red_id": "red001",
                "avatar_url": "https://img/one.jpg",
                "source_note_ids": ["note-1"],
                "source_note_count": 1,
                "resolve_status": "resolved",
                "resolve_error": "",
            }],
        }
        with (
            mock.patch.object(gateway, "_selected_account_configs", return_value=[{"key": "test"}]),
            mock.patch.object(
                gateway,
                "resolve_auth",
                new=mock.AsyncMock(return_value={
                    "spider_root": "/tmp/spider",
                    "cookie": "secret",
                    "api_base_url": "https://edith.xiaohongshu.com",
                    "proxy_url": "",
                }),
            ),
            mock.patch.object(gateway, "_run_worker_sync", return_value=worker_result),
        ):
            await gateway.resolve_blogger_profiles(
                bloggers=[{"user_id": "uid-1", "source_note_ids": ["note-1"]}]
            )
            second = await gateway.resolve_blogger_profiles(
                bloggers=[{"user_id": "uid-1", "source_note_ids": ["note-2"]}]
            )

        cached_core = gateway._blogger_profile_cache["uid-1"]["profile"]
        self.assertNotIn("source_note_ids", cached_core)
        self.assertNotIn("source_note_count", cached_core)
        self.assertEqual(second["profiles"][0]["source_note_ids"], ["note-2"])
        self.assertEqual(second["profiles"][0]["source_note_count"], 1)

    async def test_bootstrap_defaults_include_global_whitelist(self):
        class FakeService:
            def __init__(self, _db):
                pass

            @staticmethod
            def get_flow_steps():
                return []

            async def close(self):
                return None

        class FakeDB:
            async def rollback(self):
                return None

        async def fake_section(*_args, **_kwargs):
            return {"items": [], "total": 0}, ""

        with (
            mock.patch.object(nurturing_api_module, "BatchNurtureService", FakeService),
            mock.patch.object(nurturing_api_module, "_run_bootstrap_service_section", side_effect=fake_section),
            mock.patch.object(nurturing_api_module, "get_priority_blogger_whitelist", return_value=["全局博主"]),
        ):
            result = await nurturing_api_module.get_nurturing_bootstrap(
                db=FakeDB(),
                include_accounts=False,
                include_restore_slots=False,
                include_account_targets=False,
                account_limit=1,
            )

        self.assertEqual(
            result["data"]["defaults"]["priority_blogger_whitelist"],
            ["全局博主"],
        )

    async def test_create_batch_api_passes_whitelist_as_its_own_field(self):
        captured: dict = {}

        class FakeService:
            def __init__(self, _db):
                pass

            async def create_batch_task(self, account_ids, config, *, created_by):
                captured["account_ids"] = list(account_ids)
                captured["config"] = dict(config)
                captured["created_by"] = created_by
                return {"batch_id": "nurture_test", "run_config": dict(config)}

            @staticmethod
            def schedule_batch_runner(batch_id, config):
                captured["scheduled"] = (batch_id, dict(config))

            async def close(self):
                return None

        request = nurturing_api_module.NurtureBatchRequest(
            account_ids=[7],
            keyword="主搜索词",
            target_users=["目标作者"],
            priority_blogger_whitelist=["优先博主"],
            comment_generation_mode="off",
        )
        with (
            mock.patch.object(nurturing_api_module, "BatchNurtureService", FakeService),
            mock.patch.object(
                nurturing_api_module,
                "ensure_target_note_links_tracked",
                new=mock.AsyncMock(return_value={}),
            ),
        ):
            result = await nurturing_api_module.create_nurturing_batch(request, db=object())

        self.assertTrue(result["success"])
        self.assertEqual(captured["config"]["target_users"], ["目标作者"])
        self.assertEqual(captured["config"]["priority_blogger_whitelist"], ["优先博主"])
        self.assertEqual(captured["scheduled"][1]["priority_blogger_whitelist"], ["优先博主"])


if __name__ == "__main__":
    unittest.main()
