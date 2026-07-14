import argparse
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import run_restore_nurture_5notes_test as restore_entrypoint  # noqa: E402
import run_restore_nurture_fixed_flow as fixed_flow  # noqa: E402


class RestoreNurtureEntrypointTests(unittest.TestCase):
    def _args(self, **overrides):
        defaults = {
            "keyword": "建发璟园",
            "note_link": [],
            "note_links_file": "",
            "target_specs_json": [],
            "replace_targets": False,
            "resolve_only": False,
            "preflight_only": False,
            "resume_from_log": "",
            "allow_rerun_account": False,
            "cloud_ip": restore_entrypoint.DEFAULT_CLOUD_IP,
            "adb_port": restore_entrypoint.DEFAULT_ADB_PORT,
            "api_port": restore_entrypoint.DEFAULT_API_PORT,
            "cloud_name": restore_entrypoint.DEFAULT_CLOUD_NAME,
            "host_api_url": "",
            "slot": 0,
            "proxy_order_id": "",
            "proxy_target_region": restore_entrypoint.DEFAULT_PROXY_TARGET_REGION,
            "proxy_target_city": restore_entrypoint.DEFAULT_PROXY_TARGET_CITY,
            "proxy_min_download_kbps": 100.0,
            "allow_title_search_fallback": False,
        }
        defaults.update(overrides)
        return argparse.Namespace(**defaults)

    def _fake_comment_plan(self, specs):
        return restore_entrypoint._fallback_comment_plan(specs)

    def test_link_resolution_appends_specs_to_default_targets(self):
        async def fake_resolver(url):
            return {
                "source_url": url,
                "source_note_id": "note123",
                "author_name": "新作者",
                "title": "新增笔记标题",
                "fetch_status": "fetched",
                "fetch_error": None,
            }

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "app.services.content_reference_service.ContentReferenceService.load_reference_payload",
            side_effect=fake_resolver,
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            payload = restore_entrypoint.build_target_configuration(
                self._args(note_link=["https://www.xiaohongshu.com/explore/note123"]),
                Path(tmp),
            )
            self.assertTrue(Path(payload["resolved_specs_file"]).exists())

        self.assertEqual(payload["target_count"], len(restore_entrypoint.TARGET_NOTE_SPECS) + 1)
        self.assertIn("新作者", payload["target_authors"])
        self.assertIn("新增笔记标题", payload["target_note_title_keywords"])
        self.assertEqual(payload["resolved_note_links"]["summary"]["usable_count"], 1)
        self.assertEqual(payload["target_count"], 10)
        self.assertIn("comment_generation", payload)
        self.assertTrue(all(item.get("comment_pool") for item in payload["target_note_specs"]))

    def test_replace_targets_uses_only_link_resolved_specs(self):
        async def fake_resolver(url):
            return {
                "source_url": url,
                "source_note_id": "note456",
                "author_name": "替换作者",
                "title": "替换标题",
                "fetch_status": "fetched",
            }

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "app.services.content_reference_service.ContentReferenceService.load_reference_payload",
            side_effect=fake_resolver,
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            payload = restore_entrypoint.build_target_configuration(
                self._args(
                    note_link=["https://www.xiaohongshu.com/explore/note456"],
                    replace_targets=True,
                ),
                Path(tmp),
            )

        self.assertEqual(payload["target_count"], 1)
        self.assertEqual(payload["target_authors"], ["替换作者"])
        self.assertEqual(payload["target_note_title_keywords"], ["替换标题"])

    def test_placeholder_resolution_is_not_used_as_target(self):
        async def fake_resolver(url):
            return {
                "source_url": url,
                "source_note_id": "note789",
                "author_name": "",
                "title": "待补全对标笔记 note789",
                "fetch_status": "placeholder",
                "fetch_error": "未配置解析服务",
            }

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "app.services.content_reference_service.ContentReferenceService.load_reference_payload",
            side_effect=fake_resolver,
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            payload = restore_entrypoint.build_target_configuration(
                self._args(note_link=["https://www.xiaohongshu.com/explore/note789"]),
                Path(tmp),
            )

        self.assertEqual(payload["target_count"], len(restore_entrypoint.TARGET_NOTE_SPECS))
        self.assertEqual(payload["resolved_note_links"]["summary"]["usable_count"], 0)
        self.assertFalse(payload["resolved_note_links"]["items"][0]["usable_for_target_spec"])

    def test_share_text_fallback_adds_target_when_spider_cookie_expired(self):
        async def fake_resolver(url):
            return {
                "source_url": url,
                "source_note_id": "6a07ef810000000008030524",
                "author_name": "",
                "title": "待补全对标笔记 08030524",
                "fetch_status": "placeholder",
                "fetch_error": "Cookie 自检失败：登录已过期",
            }

        share_text = (
            "8 【姑苏·市府旁｜得房率高达105%墅质洋房 - 苏州璟园｜蒋宜环 | 小红书 - 你的生活兴趣社区】 "
            "https://www.xiaohongshu.com/discovery/item/6a07ef810000000008030524"
        )

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "app.services.content_reference_service.ContentReferenceService.load_reference_payload",
            side_effect=fake_resolver,
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            payload = restore_entrypoint.build_target_configuration(
                self._args(note_link=[share_text], replace_targets=True),
                Path(tmp),
            )

        self.assertEqual(payload["target_count"], 1)
        self.assertEqual(payload["target_authors"], ["苏州璟园｜蒋宜环"])
        self.assertEqual(payload["target_note_title_keywords"], ["姑苏·市府旁｜得房率高达105%墅质洋房"])
        self.assertTrue(payload["resolved_note_links"]["items"][0]["used_share_fallback"])

    def test_json_specs_accept_string_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            specs_path = Path(tmp) / "targets.json"
            specs_path.write_text(
                '{"target_note_specs":[{"keyword":"建发璟园","target_users":"作者A","note_title_keywords":"标题A"}]}',
                encoding="utf-8",
            )
            with mock.patch.object(
                restore_entrypoint,
                "generate_contextual_comment_plan",
                side_effect=self._fake_comment_plan,
            ):
                payload = restore_entrypoint.build_target_configuration(
                    self._args(target_specs_json=[str(specs_path)], replace_targets=True),
                    Path(tmp),
                )

        self.assertEqual(payload["target_count"], 1)
        self.assertEqual(payload["target_authors"], ["作者A"])
        self.assertEqual(payload["target_note_title_keywords"], ["标题A"])

    def test_preflight_only_checks_profile_and_proxy_without_interaction(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            sys,
            "argv",
            ["run_restore_nurture_5notes_test.py", tmp, "--preflight-only"],
        ), mock.patch.object(
            restore_entrypoint,
            "collect_profile_with_retry",
            return_value={"nickname": "非目标账号", "xhs_user_id": "12345678900"},
        ), mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            return_value={"code": 200, "data": {"addr": "socks5://user:pwd@117.62.232.64:9125"}},
        ), mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.7,
                "best_download_kbps": 181.2,
                "threshold_download_kbps": 100.0,
                "passes_threshold": True,
            },
        ), mock.patch.object(
            restore_entrypoint,
            "build_interaction_flow",
        ) as build_flow_mock, mock.patch.object(
            restore_entrypoint,
            "prepare_interaction_session",
        ) as prepare_mock, mock.patch.object(
            restore_entrypoint,
            "run_probe_style_iteration",
        ) as iteration_mock, mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            code = restore_entrypoint.main()
            summary = restore_entrypoint.read_json_file(Path(tmp) / "five_notes_test.summary.json")

        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "preflight_success")
        self.assertEqual(summary["target_count"], 9)
        self.assertEqual(summary["execution_profile"]["nickname"], "非目标账号")
        self.assertEqual(summary["proxy_status"]["code"], 200)
        self.assertTrue(summary["proxy_speedtest"]["passes_threshold"])
        build_flow_mock.assert_not_called()
        prepare_mock.assert_not_called()
        iteration_mock.assert_not_called()

    def test_used_account_is_blocked_before_interaction(self):
        previous_summary = {
            "status": "success",
            "success": True,
            "started_at": "2026-05-16T16:05:43+08:00",
            "finished_at": "2026-05-16T16:15:51+08:00",
            "execution_profile": {"nickname": "沈云宜", "xhs_user_id": "49330426518"},
            "comments_sent_count": 9,
            "processed_target_counts": {"苏州豪宅": 1},
        }

        with tempfile.TemporaryDirectory() as tmp:
            history_root = Path(tmp) / "history"
            previous_dir = history_root / "previous_run"
            previous_dir.mkdir(parents=True)
            (previous_dir / "five_notes_test.summary.json").write_text(
                restore_entrypoint.json.dumps(previous_summary, ensure_ascii=False),
                encoding="utf-8",
            )
            current_dir = Path(tmp) / "current"
            with mock.patch.object(
                sys,
                "argv",
                ["run_restore_nurture_5notes_test.py", str(current_dir)],
            ), mock.patch.object(
                restore_entrypoint,
                "RUN_HISTORY_ROOT",
                history_root,
            ), mock.patch.object(
                restore_entrypoint,
                "collect_profile_with_retry",
                return_value={"nickname": "沈云宜", "xhs_user_id": "49330426518"},
            ), mock.patch.object(
                restore_entrypoint,
                "build_interaction_flow",
            ) as build_flow_mock, mock.patch.object(
                restore_entrypoint,
                "query_slot_proxy_status",
            ) as proxy_mock, mock.patch.object(
                restore_entrypoint,
                "generate_contextual_comment_plan",
                side_effect=self._fake_comment_plan,
            ):
                code = restore_entrypoint.main()
                summary = restore_entrypoint.read_json_file(current_dir / "five_notes_test.summary.json")

        self.assertEqual(code, 3)
        self.assertEqual(summary["status"], "blocked_used_account")
        self.assertEqual(summary["execution_profile"]["xhs_user_id"], "49330426518")
        self.assertEqual(summary["previous_restore_nurture_runs"][0]["execution_profile"]["nickname"], "沈云宜")
        build_flow_mock.assert_not_called()
        proxy_mock.assert_not_called()

    def test_fixed_flow_uses_varied_real_estate_comment_pool(self):
        class FakeFlow:
            class Config:
                adb_device = "192.168.2.125:30100"
                cloud_name = "slot2-非目标账号"
                keyword = "建发璟园"

            config = Config()
            target_processed_counts = {}
            target_title_processed_counts = {}
            target_spec_processed_counts = {}
            comments_sent_count = 0

            def _all_search_requirements_completed(self):
                return True

            def _remaining_target_spec_keys(self):
                return []

            def _remaining_target_titles(self):
                return []

            def _remaining_target_users(self):
                return []

            class Recorder:
                def finish_run(self, **kwargs):
                    return {"success": kwargs.get("success", False)}

            recorder = Recorder()

        fake_flow = FakeFlow()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            sys,
            "argv",
            ["run_restore_nurture_5notes_test.py", tmp, "--no-reuse-current-proxy-if-fast"],
        ), mock.patch.object(
            restore_entrypoint,
            "collect_profile_with_retry",
            return_value={"nickname": "非目标账号", "xhs_user_id": "12345678900"},
        ), mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            return_value={"code": 200, "data": {"addr": "socks5://user:pwd@117.62.232.64:9125"}},
        ), mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 0.7,
                "best_download_kbps": 181.2,
                "threshold_download_kbps": 100.0,
                "passes_threshold": True,
            },
        ), mock.patch.object(
            restore_entrypoint,
            "build_interaction_flow",
            return_value=fake_flow,
        ) as build_flow_mock, mock.patch.object(
            restore_entrypoint,
            "prepare_interaction_session",
        ), mock.patch.object(
            restore_entrypoint,
            "run_probe_style_iteration",
            return_value={"completed_all_targets": True, "comments_sent_count": 0},
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            code = restore_entrypoint.main()

        self.assertEqual(code, 0)
        kwargs = build_flow_mock.call_args.kwargs
        self.assertNotEqual(kwargs["comment_pool"], ["什么价格"])
        self.assertGreaterEqual(len(set(kwargs["comment_pool"])), 8)
        self.assertIn("现在单价多少", kwargs["comment_pool"])
        self.assertIn("有没有户型图", kwargs["comment_pool"])
        self.assertIn("这套总价多少", kwargs["comment_pool"])
        self.assertTrue(all(item.get("comment_pool") for item in kwargs["target_note_specs"]))
        self.assertEqual(kwargs["max_comments"], len(restore_entrypoint.TARGET_NOTE_SPECS))
        self.assertTrue(kwargs["fast_action_confirm"])

    def test_slow_proxy_is_blocked_before_search_when_registration_assign_fails(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            sys,
            "argv",
            ["run_restore_nurture_5notes_test.py", tmp, "--no-reuse-current-proxy-if-fast"],
        ), mock.patch.object(
            restore_entrypoint,
            "collect_profile_with_retry",
            return_value={"nickname": "非目标账号", "xhs_user_id": "12345678900"},
        ), mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            return_value={"code": 200, "data": {"addr": "socks5://user:pwd@s104736.ips5.vip:9125"}},
        ), mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value={
                "speedtest_ok": True,
                "best_latency_seconds": 4.1,
                "best_download_kbps": 20.79,
                "threshold_download_kbps": 100.0,
                "passes_threshold": False,
            },
        ), mock.patch.object(
            restore_entrypoint,
            "refresh_proxy_with_registration_flow",
            return_value={
                "requested": True,
                "success": False,
                "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
                "error": "缺少奔富订单/ipid，无法按固定注册流程切换目标地区 IP",
            },
        ) as assign_proxy_mock, mock.patch.object(
            restore_entrypoint,
            "build_interaction_flow",
        ) as build_flow_mock, mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            code = restore_entrypoint.main()
            summary = restore_entrypoint.read_json_file(Path(tmp) / "five_notes_test.summary.json")

        self.assertEqual(code, 4)
        self.assertEqual(summary["status"], "blocked_slow_proxy")
        self.assertEqual(summary["proxy_speedtest"]["best_download_kbps"], 20.79)
        self.assertFalse(summary["proxy_assignment"]["success"])
        assign_proxy_mock.assert_called_once()
        build_flow_mock.assert_not_called()

    def test_resume_with_prior_interaction_locks_proxy_and_pauses_when_slow(self):
        interaction_log = (
            '{"type":"step","step":"open_search_result_note","status":"success","data":{'
            '"note_index":1,"target_user":"苏州买房找老吴","matched_title_keyword":"45岁全款拿下姑苏1000平独栋",'
            '"matched_target_spec_key":"建发璟园|苏州买房找老吴|45岁全款拿下姑苏1000平独栋","card_signature":"card-1"}}\n'
            '{"type":"step","step":"comment_note","status":"success","data":{'
            '"note_index":1,"comment":"还有这种户型吗"}}\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "resume"
            resume_log = Path(tmp) / "interaction.jsonl"
            resume_log.write_text(interaction_log, encoding="utf-8")
            with mock.patch.object(
                sys,
                "argv",
                [
                    "run_restore_nurture_5notes_test.py",
                    str(run_dir),
                    "--resume-from-log",
                    str(resume_log),
                    "--allow-rerun-account",
                    "--proxy-order-id",
                    "3271066",
                    "--reuse-current-proxy-if-fast",
                ],
            ), mock.patch.object(
                restore_entrypoint,
                "collect_profile_with_retry",
                return_value={"nickname": "青提君", "xhs_user_id": "26463204777"},
            ), mock.patch.object(
                restore_entrypoint,
                "query_slot_proxy_status",
                return_value={"code": 200, "data": {"addr": "socks5://3271066:pwd@s104770.ips5.vip:9125"}},
            ), mock.patch.object(
                restore_entrypoint,
                "speedtest_runtime_proxy_status",
                return_value={
                    "speedtest_ok": False,
                    "best_latency_seconds": None,
                    "best_download_kbps": None,
                    "threshold_download_kbps": 100.0,
                    "passes_threshold": False,
                    "proxy": {"endpoint_host": "s104770.ips5.vip", "username": "3271066"},
                },
            ), mock.patch.object(
                restore_entrypoint,
                "refresh_proxy_with_registration_flow",
            ) as assign_proxy_mock, mock.patch.object(
                restore_entrypoint,
                "build_interaction_flow",
            ) as build_flow_mock, mock.patch.object(
                restore_entrypoint,
                "generate_contextual_comment_plan",
                side_effect=self._fake_comment_plan,
            ):
                code = restore_entrypoint.main()
                summary = restore_entrypoint.read_json_file(run_dir / "five_notes_test.summary.json")

        self.assertEqual(code, 4)
        self.assertEqual(summary["status"], "paused_existing_ip_slow")
        self.assertTrue(summary["optimization_profile"]["proxy_locked_after_interaction"])
        self.assertEqual(summary["comments_sent_count"], 1)
        self.assertIn("苏州豪宅", summary["remaining_target_users"])
        self.assertIn("苏州买房找老吴", summary["processed_target_counts"])
        self.assertIn("禁止中途换 IP", summary["error"])
        assign_proxy_mock.assert_not_called()
        build_flow_mock.assert_not_called()

    def test_resume_with_prior_interaction_pauses_if_public_ip_changed(self):
        interaction_log = (
            '{"type":"step","step":"open_search_result_note","status":"success","data":{'
            '"note_index":1,"target_user":"苏州买房找老吴","matched_title_keyword":"45岁全款拿下姑苏1000平独栋",'
            '"matched_target_spec_key":"建发璟园|苏州买房找老吴|45岁全款拿下姑苏1000平独栋","card_signature":"card-1"}}\n'
            '{"type":"step","step":"comment_note","status":"success","data":{'
            '"note_index":1,"comment":"还有这种户型吗"}}\n'
        )
        prior_summary = {
            "status": "incomplete",
            "started_at": "2026-05-18T10:09:43+08:00",
            "finished_at": "2026-05-18T10:13:40+08:00",
            "proxy_speedtest": {
                "proxy": {"endpoint_host": "s104770.ips5.vip", "port": 9125, "username": "3271066"},
                "results": [{"remote_ip": "121.224.217.73"}],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            prior_dir = Path(tmp) / "prior"
            prior_dir.mkdir()
            resume_log = prior_dir / "interaction.jsonl"
            resume_log.write_text(interaction_log, encoding="utf-8")
            (prior_dir / "five_notes_test.summary.json").write_text(
                restore_entrypoint.json.dumps(prior_summary, ensure_ascii=False),
                encoding="utf-8",
            )
            run_dir = Path(tmp) / "resume"
            with mock.patch.object(
                sys,
                "argv",
                [
                    "run_restore_nurture_5notes_test.py",
                    str(run_dir),
                    "--resume-from-log",
                    str(resume_log),
                    "--allow-rerun-account",
                    "--proxy-order-id",
                    "3271066",
                    "--reuse-current-proxy-if-fast",
                ],
            ), mock.patch.object(
                restore_entrypoint,
                "collect_profile_with_retry",
                return_value={"nickname": "青提君", "xhs_user_id": "26463204777"},
            ), mock.patch.object(
                restore_entrypoint,
                "query_slot_proxy_status",
                return_value={"code": 200, "data": {"addr": "socks5://3271066:pwd@s104770.ips5.vip:9125"}},
            ), mock.patch.object(
                restore_entrypoint,
                "speedtest_runtime_proxy_status",
                return_value={
                    "speedtest_ok": True,
                    "best_download_kbps": 181.2,
                    "threshold_download_kbps": 100.0,
                    "passes_threshold": True,
                    "proxy": {"endpoint_host": "s104770.ips5.vip", "port": 9125, "username": "3271066"},
                    "results": [{"remote_ip": "49.72.1.65"}],
                },
            ), mock.patch.object(
                restore_entrypoint,
                "refresh_proxy_with_registration_flow",
            ) as assign_proxy_mock, mock.patch.object(
                restore_entrypoint,
                "build_interaction_flow",
            ) as build_flow_mock, mock.patch.object(
                restore_entrypoint,
                "generate_contextual_comment_plan",
                side_effect=self._fake_comment_plan,
            ):
                code = restore_entrypoint.main()
                summary = restore_entrypoint.read_json_file(run_dir / "five_notes_test.summary.json")

        self.assertEqual(code, 4)
        self.assertEqual(summary["status"], "paused_existing_ip_changed")
        self.assertTrue(summary["proxy_lock_check"]["public_ip_mismatch"])
        self.assertEqual(summary["proxy_lock_check"]["locked_public_ips"], ["121.224.217.73"])
        self.assertEqual(summary["proxy_lock_check"]["current_public_ips"], ["49.72.1.65"])
        assign_proxy_mock.assert_not_called()
        build_flow_mock.assert_not_called()

    def test_registration_proxy_assign_runs_before_speedtest_with_bound_order(self):
        class FakeFlow:
            class Config:
                adb_device = "192.168.2.106:30200"
                cloud_name = "xhs-reg-device3-slot3-非目标账号"
                keyword = "建发璟园"

            config = Config()
            target_processed_counts = {}
            target_title_processed_counts = {}
            target_spec_processed_counts = {}
            comments_sent_count = 0

            def _all_search_requirements_completed(self):
                return True

            def _remaining_target_spec_keys(self):
                return []

            def _remaining_target_titles(self):
                return []

            def _remaining_target_users(self):
                return []

            class Recorder:
                def finish_run(self, **kwargs):
                    return {"success": kwargs.get("success", False)}

            recorder = Recorder()

        fake_flow = FakeFlow()
        speedtest = {
            "speedtest_ok": True,
            "best_latency_seconds": 0.7,
            "best_download_kbps": 181.2,
            "threshold_download_kbps": 100.0,
            "passes_threshold": True,
        }
        proxy_statuses = [
            {"code": 200, "data": {"addr": "socks5://3285143:pwd@s104736.ips5.vip:9125"}},
            {"code": 200, "data": {"addr": "socks5://3285143:pwd@s104789.ips5.vip:9125"}},
        ]

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            sys,
            "argv",
            [
                "run_restore_nurture_5notes_test.py",
                tmp,
                "--cloud-ip",
                "192.168.2.106",
                "--adb-port",
                "30200",
                "--api-port",
                "30201",
                "--cloud-name",
                "xhs-reg-device3-slot3",
                "--slot",
                "13",
                "--proxy-order-id",
                "3285143",
                "--no-reuse-current-proxy-if-fast",
                "--host-api-url",
                "http://192.168.2.106:8000",
            ],
        ), mock.patch.object(
            restore_entrypoint,
            "collect_profile_with_retry",
            return_value={"nickname": "非目标账号", "xhs_user_id": "12345678900"},
        ) as profile_mock, mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            side_effect=proxy_statuses,
        ) as proxy_status_mock, mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value=speedtest,
        ), mock.patch.object(
            restore_entrypoint,
            "refresh_proxy_with_registration_flow",
            return_value={
                "requested": True,
                "success": True,
                "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
                "selected_proxy": {"ip": "122.230.47.86", "username": "3285143"},
            },
        ) as assign_proxy_mock, mock.patch.object(
            restore_entrypoint,
            "build_interaction_flow",
            return_value=fake_flow,
        ) as build_flow_mock, mock.patch.object(
            restore_entrypoint,
            "prepare_interaction_session",
        ), mock.patch.object(
            restore_entrypoint,
            "run_probe_style_iteration",
            return_value={"completed_all_targets": True, "comments_sent_count": 0},
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            code = restore_entrypoint.main()
            summary = restore_entrypoint.read_json_file(Path(tmp) / "five_notes_test.summary.json")

        self.assertEqual(code, 0)
        profile_mock.assert_called_once_with("192.168.2.106", 30200, attempts=6, delay_seconds=5.0)
        self.assertEqual(proxy_status_mock.call_count, 2)
        assign_proxy_mock.assert_called_once()
        assign_args, assign_kwargs = assign_proxy_mock.call_args
        self.assertEqual(assign_args[0]["host_ip"], "192.168.2.106")
        self.assertEqual(assign_args[0]["api_port"], 30201)
        self.assertEqual(assign_args[0]["slot"], 13)
        self.assertEqual(assign_kwargs["proxy_status"]["data"]["addr"], "socks5://3285143:pwd@s104736.ips5.vip:9125")
        kwargs = build_flow_mock.call_args.kwargs
        self.assertEqual(kwargs["cloud_ip"], "192.168.2.106")
        self.assertEqual(kwargs["adb_port"], 30200)
        self.assertEqual(summary["device_context"]["proxy_order_id"], "3285143")
        self.assertTrue(summary["proxy_speedtest"]["passes_threshold"])
        self.assertEqual(summary["proxy_assignment"]["selected_proxy"]["username"], "3285143")

    def test_restore_locked_proxy_allows_reachable_xhs_even_when_download_slow(self):
        class FakeFlow:
            class Config:
                adb_device = "192.168.2.125:30100"
                cloud_name = "slot2-非目标账号"
                keyword = "建发璟园"

            config = Config()
            target_processed_counts = {}
            target_title_processed_counts = {}
            target_spec_processed_counts = {}
            comments_sent_count = 0

            def _all_search_requirements_completed(self):
                return True

            def _remaining_target_spec_keys(self):
                return []

            def _remaining_target_titles(self):
                return []

            def _remaining_target_users(self):
                return []

            class Recorder:
                def finish_run(self, **kwargs):
                    return {"success": kwargs.get("success", False)}

            recorder = Recorder()

        fake_flow = FakeFlow()
        slow_but_reachable_speedtest = {
            "speedtest_ok": True,
            "best_latency_seconds": 0.912,
            "best_download_kbps": 29.887,
            "threshold_download_kbps": 100.0,
            "passes_threshold": False,
            "proxy": {"endpoint_host": "s23631.ips5.vip", "port": 9125, "username": "3174300"},
            "results": [
                {
                    "url": "https://www.xiaohongshu.com/",
                    "returncode": 0,
                    "http_code": 302,
                    "remote_ip": "183.143.168.182",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            sys,
            "argv",
            [
                "run_restore_nurture_5notes_test.py",
                tmp,
                "--proxy-order-id",
                "3174300",
                "--reuse-current-proxy-if-fast",
            ],
        ), mock.patch.object(
            restore_entrypoint,
            "collect_profile_with_retry",
            return_value={"nickname": "非目标账号", "xhs_user_id": "12345678900"},
        ), mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            return_value={"code": 200, "data": {"addr": "socks5://3174300:pwd@s23631.ips5.vip:9125"}},
        ), mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value=slow_but_reachable_speedtest,
        ), mock.patch.object(
            restore_entrypoint,
            "refresh_proxy_with_registration_flow",
        ) as assign_proxy_mock, mock.patch.object(
            restore_entrypoint,
            "build_interaction_flow",
            return_value=fake_flow,
        ) as build_flow_mock, mock.patch.object(
            restore_entrypoint,
            "prepare_interaction_session",
        ), mock.patch.object(
            restore_entrypoint,
            "run_probe_style_iteration",
            return_value={"completed_all_targets": True, "comments_sent_count": 0},
        ), mock.patch.object(
            restore_entrypoint,
            "generate_contextual_comment_plan",
            side_effect=self._fake_comment_plan,
        ):
            code = restore_entrypoint.main()
            summary = restore_entrypoint.read_json_file(Path(tmp) / "five_notes_test.summary.json")

        self.assertEqual(code, 0)
        self.assertEqual(summary["status"], "success")
        self.assertFalse(summary["proxy_speedtest"]["passes_threshold"])
        self.assertTrue(summary["proxy_assignment"]["speed_gate_passed"])
        self.assertEqual(summary["proxy_assignment"]["speed_gate"], "reachable")
        assign_proxy_mock.assert_not_called()
        build_flow_mock.assert_called_once()

    def test_ai_comment_plan_is_sanitized_and_attached_to_specs(self):
        specs = [
            {
                "keyword": "建发璟园",
                "target_users": ["苏州豪宅"],
                "note_title_keywords": ["姑苏1000平独栋别墅"],
            },
            {
                "keyword": "苏州装修",
                "target_users": ["装修作者"],
                "note_title_keywords": ["小户型厨房装修"],
            },
        ]
        plan = {
            "provider_status": "gpt_live",
            "source": "gateway:test",
            "items": [
                {
                    "index": 1,
                    "industry": "real_estate",
                    "comments": ["这套总价多少？", "有没有户型图", "私信我链接", "这句话真的太太太太太太太太太太太太太太长了"],
                },
                {
                    "index": 2,
                    "industry": "home_improvement",
                    "comments": ["预算大概多少", "适合小户型吗"],
                },
            ],
        }

        enriched = restore_entrypoint.apply_comment_plan_to_specs(specs, plan)

        self.assertEqual(enriched[0]["comment_pool"][:2], ["这套总价多少", "有没有户型图"])
        self.assertEqual(enriched[1]["comment_pool"][:2], ["预算大概多少", "适合小户型吗"])
        self.assertGreaterEqual(len(enriched[0]["comment_pool"]), 4)
        self.assertNotIn("私信我链接", enriched[0]["comment_pool"])
        self.assertIn("这套总价多少", restore_entrypoint.flatten_spec_comment_pool(enriched))

    def test_location_ignorance_comments_are_sanitized(self):
        forbidden_comments = [
            "滨水具体是哪边",
            "主城具体哪个板块",
            "离市区远吗",
            "宋韵园林咋设计的",
            "园林怎么设计的",
            "双会所都有啥",
        ]

        sanitized = [
            restore_entrypoint._sanitize_generated_comment(comment)
            for comment in forbidden_comments
        ]

        self.assertEqual(sanitized, [""] * len(forbidden_comments))

    def test_ai_comment_plan_filters_area_not_present_in_note_content(self):
        specs = [
            {
                "keyword": "建发朗云苏州",
                "target_users": ["建发朗云置业顾问陈剑"],
                "note_title_keywords": ["拆解狮山三冠王：套数面积金额三项第一背后"],
                "body_text": "现房销售+约85%交付率+官方认证，约4万方园林和封闭式会所。",
            }
        ]
        plan = {
            "provider_status": "gpt_live",
            "source": "gateway:test",
            "items": [
                {
                    "index": 1,
                    "industry": "real_estate",
                    "comments": ["85平有吗", "总价预算多少", "交付到几期了"],
                }
            ],
        }

        enriched = restore_entrypoint.apply_comment_plan_to_specs(specs, plan)

        self.assertNotIn("85平有吗", enriched[0]["comment_pool"])
        self.assertEqual(enriched[0]["comment_pool"][:2], ["总价预算多少", "交付到几期了"])

    def test_city_center_real_estate_fallback_avoids_location_questions(self):
        spec = {
            "keyword": "建发璟园",
            "target_users": ["苏州璟园｜吴月妍"],
            "note_title_keywords": ["姑苏芯建发璟园，市府旁双会所滨水叠墅"],
        }

        comments = restore_entrypoint._fallback_comments_for_spec(spec, limit=12)
        forbidden = [
            "滨水具体是哪边",
            "主城具体哪个板块",
            "离市区远吗",
            "位置具体在哪",
            "位置具体在哪里",
            "具体在哪个位置",
            "这个项目在哪",
        ]

        self.assertTrue(comments)
        for comment in comments:
            self.assertTrue(all(pattern not in comment for pattern in forbidden), comment)
        self.assertIn("周边配套怎么样", comments)
        self.assertIn("现在还有房源吗", comments)

    def test_langyun_flat_fallback_does_not_use_villa_comments(self):
        spec = {
            "keyword": "建发朗云苏州",
            "target_users": ["建发朗云置业顾问姜雪萍"],
            "note_title_keywords": ["从二人到三代，三冠王的户型可以住的更久"],
            "body_text": (
                "约125㎡全能四房，约143㎡网红大横厅，约180㎡奢阔平层，"
                "双套房+巨厅，三代同堂各有天地。#豪宅 #大平层 #朗云"
            ),
        }

        comments = restore_entrypoint._fallback_comments_for_spec(spec, limit=12)

        self.assertIn("有哪些面积段", comments)
        for comment in comments:
            self.assertNotIn("别墅", comment)
            self.assertNotIn("院子", comment)
            self.assertNotIn("独栋", comment)
            self.assertNotIn("叠墅", comment)

    def test_fixed_flow_commands_preserve_target_proxy_context(self):
        args = argparse.Namespace(
            archive="run-logs/xhs-app-backups/auto/顾晚在武汉-49919094253-xhs-app-20260506_004449.tar.gz",
            cloud_ip="192.168.2.156",
            adb_port=30000,
            api_port=30001,
            cloud_name="xhs-reg-device2-slot1",
            host_api_url="http://192.168.2.156:8000",
            slot=8,
            proxy_order_id="3271066",
            proxy_target_region="江苏",
            proxy_target_city="苏州",
            proxy_min_download_kbps=100.0,
            proxy_selection_attempts=2,
            proxy_speedtest_retry_limit=0,
            proxy_selection_retry_delay_seconds=1.5,
            enforce_time_budget=False,
            restore_restart_app=False,
            note_link=[],
            note_links_file="",
            target_specs_json=[],
            replace_targets=False,
        )

        proxy_override = {
            "ip": "121.238.245.112",
            "port": 9125,
            "username": "3271066",
            "password": "pw",
            "type": 2,
        }
        restore_command = fixed_flow.build_restore_command(args, proxy_override)
        preflight_command = fixed_flow.build_nurture_command(args, Path("/tmp/preflight"), preflight_only=True)
        full_command = fixed_flow.build_nurture_command(args, Path("/tmp/full"))

        self.assertNotIn("--proxy-target-region", restore_command)
        self.assertNotIn("--proxy-target-city", restore_command)
        self.assertIn("--no-restart-app", restore_command)
        self.assertIn("--proxy-ip", restore_command)
        self.assertIn("121.238.245.112", restore_command)
        self.assertIn("--proxy-username", restore_command)
        self.assertIn("3271066", restore_command)
        self.assertIn("--allow-identity-mismatch", restore_command)
        self.assertIn("--clear-existing", restore_command)
        self.assertIn("--preflight-only", preflight_command)
        self.assertNotIn("--preflight-only", full_command)
        for command in (preflight_command, full_command):
            self.assertIn("--proxy-order-id", command)
            self.assertIn("3271066", command)
            self.assertIn("--host-api-url", command)
            self.assertIn("http://192.168.2.156:8000", command)
            self.assertIn("--reuse-current-proxy-if-fast", command)
            self.assertIn("--proxy-speedtest-timeout-seconds", command)
            self.assertIn(str(fixed_flow.DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS), command)
            self.assertIn("--proxy-selection-attempts", command)
            self.assertIn("2", command)
            self.assertIn("--proxy-speedtest-retry-limit", command)
            self.assertIn("0", command)
            self.assertIn("--proxy-selection-retry-delay-seconds", command)
            self.assertIn("1.5", command)
            self.assertIn("--search-max-scrolls", command)
            self.assertIn(str(fixed_flow.DEFAULT_SEARCH_MAX_SCROLLS), command)
            self.assertIn("--fast-action-confirm", command)
            self.assertNotIn("--time-budget-seconds", command)

        args.enforce_time_budget = True
        enforced_command = fixed_flow.build_nurture_command(
            args,
            Path("/tmp/full"),
            time_budget_seconds=123.456,
        )
        self.assertIn("--time-budget-seconds", enforced_command)
        self.assertIn("123.456", enforced_command)

    def test_fixed_flow_resolves_proxy_target_from_archive_manifest_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "湖州账号-123-xhs-app-20260517_120000.tar.gz"
            archive.write_bytes(b"backup")
            manifest = fixed_flow.archive_manifest_path(archive)
            manifest.write_text(
                fixed_flow.json.dumps(
                    {
                        "live_proxy_profile": {
                            "proxy": {
                                "ip": "proxy.example",
                                "port": 9125,
                                "username": "3283372",
                                "password": "pw",
                                "type": 2,
                            }
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            args = argparse.Namespace(proxy_target_region="", proxy_target_city="")

            with mock.patch(
                "app.services.xhs_app_backup_restore.XHSAppBackupRestoreService._resolve_source_proxy_location",
                return_value={
                    "source": "ip_geo_lookup",
                    "effective_region_raw": "浙江",
                    "effective_city_raw": "湖州",
                },
            ):
                plan = fixed_flow.resolve_pre_restore_proxy_target(args, archive)

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["source"], "archive_source_proxy_location")
        self.assertEqual(args.proxy_target_region, "浙江")
        self.assertEqual(args.proxy_target_city, "")
        self.assertEqual(plan["source_city"], "湖州")
        self.assertEqual(plan["advisory_city"], "湖州")
        self.assertEqual(plan["resolved_city"], "")
        self.assertEqual(plan["city_policy"], "explicit_city_only")

    def test_fixed_flow_requires_backup_before_today_by_default(self):
        today_name = fixed_flow.datetime.now().strftime("%Y%m%d_%H%M%S")
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / f"今天账号-123-xhs-app-{today_name}.tar.gz"
            archive.write_bytes(b"backup")

            result = fixed_flow.validate_archive_is_before_today(archive)
            allowed = fixed_flow.validate_archive_is_before_today(archive, allow_today_backup=True)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "backup_not_before_today")
        self.assertEqual(allowed["status"], "success")

    def test_inner_entrypoint_has_no_default_proxy_city(self):
        self.assertEqual(restore_entrypoint.DEFAULT_PROXY_TARGET_REGION, "")
        self.assertEqual(restore_entrypoint.DEFAULT_PROXY_TARGET_CITY, "")

    def test_inner_entrypoint_locks_current_proxy_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = restore_entrypoint.parse_args([tmp])
        self.assertTrue(args.reuse_current_proxy_if_fast)

    def test_fixed_flow_location_check_allows_same_region_city_mismatch(self):
        speedtest = {"results": [{"remote_ip": "1.2.3.4"}]}

        with mock.patch(
            "app.services.xhs_app_backup_restore.XHSAppBackupRestoreService._lookup_ip_location_sync",
            return_value={"region": "江苏省", "city": "南京市"},
        ), mock.patch(
            "app.services.xhs_app_backup_restore.XHSAppBackupRestoreService._resolve_proxy_location_labels",
            return_value={
                "display_region": "江苏省",
                "display_city": "南京市",
                "geo_region": "江苏省",
                "geo_city": "南京市",
            },
        ):
            result = fixed_flow.proxy_speedtest_location_check(speedtest, "江苏", "苏州")

        self.assertTrue(result["matched"])
        self.assertTrue(result["region_matched"])
        self.assertFalse(result["city_matched"])
        self.assertEqual(result["match_scope"], "region")

    def test_fixed_flow_reuses_current_target_order_proxy_when_fast(self):
        args = argparse.Namespace(
            cloud_ip="192.168.2.125",
            adb_port=30100,
            api_port=30101,
            cloud_name="xhs-regbackup-slot2",
            host_api_url="http://192.168.2.125:8000",
            slot=2,
            proxy_order_id="3174300",
            proxy_target_region="浙江",
            proxy_target_city="湖州",
            proxy_min_download_kbps=100.0,
            proxy_speedtest_timeout_seconds=8.0,
        )
        proxy_status = {
            "code": 200,
            "data": {
                "addr": "socks5://3174300:pw@s23653.ips5.vip:9125",
            },
        }
        speedtest = {
            "passes_threshold": True,
            "best_download_kbps": 644.2,
            "results": [{"remote_ip": "183.143.95.103"}],
        }

        with mock.patch.object(
            fixed_flow,
            "proxy_speedtest_location_check",
            return_value={"matched": True, "checked": True, "city_norm": "湖州"},
        ), mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            return_value=proxy_status,
        ), mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value=speedtest,
        ), mock.patch.object(
            restore_entrypoint,
            "refresh_proxy_with_registration_flow",
        ) as refresh_mock:
            result = fixed_flow.prepare_pre_restore_proxy(args)

        self.assertTrue(result["success"])
        self.assertEqual(result["assignment"]["reason"], "current_target_order_proxy_reused")
        self.assertEqual(result["proxy_override"]["username"], "3174300")
        refresh_mock.assert_not_called()

    def test_fixed_flow_pre_restore_allows_reachable_proxy_when_download_slow(self):
        args = argparse.Namespace(
            cloud_ip="192.168.2.125",
            adb_port=30100,
            api_port=30101,
            cloud_name="xhs-regbackup-slot2",
            host_api_url="http://192.168.2.125:8000",
            slot=2,
            proxy_order_id="3174300",
            proxy_target_region="浙江",
            proxy_target_city="湖州",
            proxy_min_download_kbps=100.0,
            proxy_speedtest_timeout_seconds=8.0,
            restore_locked_proxy_speed_gate="reachable",
        )
        proxy_status = {
            "code": 200,
            "data": {
                "addr": "socks5://3174300:pw@s23653.ips5.vip:9125",
            },
        }
        slow_but_reachable_speedtest = {
            "speedtest_ok": True,
            "best_download_kbps": 0.445,
            "passes_threshold": False,
            "results": [
                {
                    "url": "https://www.xiaohongshu.com/",
                    "returncode": 0,
                    "http_code": 302,
                    "remote_ip": "183.143.95.103",
                }
            ],
        }

        with mock.patch.object(
            fixed_flow,
            "proxy_speedtest_location_check",
            return_value={"matched": True, "checked": True, "city_norm": "南京"},
        ), mock.patch.object(
            restore_entrypoint,
            "query_slot_proxy_status",
            return_value=proxy_status,
        ), mock.patch.object(
            restore_entrypoint,
            "speedtest_runtime_proxy_status",
            return_value=slow_but_reachable_speedtest,
        ), mock.patch.object(
            restore_entrypoint,
            "refresh_proxy_with_registration_flow",
        ) as refresh_mock:
            result = fixed_flow.prepare_pre_restore_proxy(args)

        self.assertTrue(result["success"])
        self.assertFalse(result["speedtest"]["passes_threshold"])
        self.assertTrue(result["assignment"]["speed_gate_passed"])
        self.assertEqual(result["assignment"]["speed_gate"], "reachable")
        refresh_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
