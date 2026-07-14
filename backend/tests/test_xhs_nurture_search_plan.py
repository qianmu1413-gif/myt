import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import xiaohongshu_interact_note as interact_note  # noqa: E402
import xhs_nurture_flow as nurture_flow  # noqa: E402
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.api.v1 import account_ops  # noqa: E402
from app.services import xhs_nurture_runner as xhs_nurture_runner_module  # noqa: E402
from app.services.xhs_nurture_runner import (  # noqa: E402
    XHSNurtureOptions,
    XHSNurtureRuntime,
    XHSNurtureSearchTask,
    _build_random_search_tasks,
    _target_note_package_slice_seconds,
    _target_note_spec_key,
)
from xhs_nurture_flow import _build_interaction_target_key, _random_result_scroll  # noqa: E402
from xiaohongshu_interact_note import (  # noqa: E402
    SearchKeywordPlan,
    SearchResultCard,
    XiaohongshuInteractionFlow,
    _build_target_search_plans,
    _dump_search_hierarchy,
    _match_target_note_spec,
    _match_target_note_spec_with_card_fallback,
    _normalize_target_note_specs,
    _ensure_search_results_note_tab_ready,
    _search_results_match_keyword,
    _search_plan_state_key,
    _short_search_result_scroll,
    _open_specific_search_result_card,
    _submit_search,
    _tap_search_result_card_open_attempt,
    _wait_for_initial_search_cards_settled,
)


class XhsNurtureSearchPlanTests(unittest.TestCase):
    def test_restore_slot_selection_uses_exact_key_or_global_index_only(self):
        slot_three = {
            "host_ip": "192.168.2.125",
            "local_index": 3,
            "target_index": 3,
            "active_cloud": {"cloud_name": "slot-three"},
        }
        other_host_local_three = {
            "host_ip": "192.168.2.126",
            "local_index": 3,
            "target_index": 10,
            "active_cloud": {"cloud_name": "slot-ten"},
        }
        exact_key = BatchNurtureService._restore_slot_key(slot_three)

        self.assertTrue(
            BatchNurtureService._restore_slot_selection_matches(
                slot_three,
                selected_keys=[exact_key],
                selected_indexes=[10],
            )
        )
        self.assertFalse(
            BatchNurtureService._restore_slot_selection_matches(
                other_host_local_three,
                selected_keys=[exact_key],
                selected_indexes=[10],
            )
        )

        with mock.patch.object(
            BatchNurtureService,
            "_slot_global_index",
            side_effect=lambda slot: slot["target_index"],
        ):
            self.assertTrue(
                BatchNurtureService._restore_slot_selection_matches(
                    slot_three,
                    selected_keys=[],
                    selected_indexes=[3],
                )
            )
            self.assertFalse(
                BatchNurtureService._restore_slot_selection_matches(
                    other_host_local_three,
                    selected_keys=[],
                    selected_indexes=[3],
                )
            )

    def test_account_ops_nurture_restore_slot_selection_round_trips(self):
        request = account_ops.AccountOpsNurtureBatchRequest(
            account_ids=[646],
            defaults=account_ops.AccountOpsDefaults(
                nurture=account_ops.AccountOpsNurtureDefaults(
                    restore_slot_keys=["192.168.2.125:3:xhs-regbackup-slot3"],
                    restore_slot_indexes=[3],
                )
            ),
        )

        payload = account_ops._flatten_nurture_config(request)

        self.assertEqual(
            payload["restore_slot_keys"],
            ["192.168.2.125:3:xhs-regbackup-slot3"],
        )
        self.assertEqual(payload["restore_slot_indexes"], [3])

    def test_note_detail_title_containing_fans_is_not_profile(self):
        xml_text = """
        <hierarchy>
          <node text="张家港洋房粉丝必看！比150㎡都狠" bounds="[30,280][980,420]" />
          <node text="说点什么" bounds="[30,2140][540,2280]" />
          <node content-desc="点赞 12" bounds="[700,2140][820,2280]" />
          <node content-desc="收藏" bounds="[830,2140][950,2280]" />
        </hierarchy>
        """

        class Device:
            def app_current(self):
                return {"activity": "com.xingin.xhs.note.detail.NoteDetailActivity"}

            def window_size(self):
                return (1080, 2340)

        self.assertTrue(
            interact_note._is_note_detail_context(
                Device(),
                xml_text=xml_text,
                current_activity="com.xingin.xhs.note.detail.NoteDetailActivity",
            )
        )

    def test_profile_search_input_reuses_provided_snapshot_for_home_check(self):
        device = object()
        xml_text = '<hierarchy><node text="取消" /></hierarchy>'

        with (
            mock.patch.object(interact_note, "_is_profile_context_xml", return_value=False),
            mock.patch.object(interact_note, "_has_main_tab_bar", return_value=True),
            mock.patch.object(interact_note, "_is_home_feed_page", return_value=True) as home_mock,
        ):
            self.assertFalse(
                interact_note._is_profile_search_input_page(
                    device,
                    xml_text=xml_text,
                    edit_text_count=1,
                )
            )

        home_mock.assert_called_once_with(device, xml_text=xml_text)

    def test_run_step_rechecks_security_before_device_recovery_retry(self):
        flow = object.__new__(XiaohongshuInteractionFlow)
        flow.recorder = SimpleNamespace(
            start_step=mock.Mock(return_value="step-token"),
            finish_step=mock.Mock(),
        )
        flow.config = SimpleNamespace(
            adb_device="192.168.2.1:30001",
            cloud_ip="192.168.2.1",
            adb_port=30001,
            keyword="建发璟园",
        )
        flow.d = object()
        action = mock.Mock(side_effect=RuntimeError("device offline"))
        fatal_message = "检测到小红书安全限制页面，需立即停止当前账号并更换IP"

        with (
            mock.patch.object(
                flow,
                "_raise_if_security_restricted",
                side_effect=[None, RuntimeError(fatal_message)],
            ) as security_mock,
            mock.patch.object(flow, "_recover_device_session", return_value=True) as recover_mock,
        ):
            with self.assertRaisesRegex(RuntimeError, "安全限制"):
                flow._run_step("submit_search", action)

        self.assertEqual(security_mock.call_count, 2)
        recover_mock.assert_called_once()
        action.assert_called_once()

    def test_target_specs_scope_config_author_title_lists(self):
        config = interact_note.InteractionFlowConfig(
            keyword="建发璟园",
            target_users=["作者A", "作者B"],
            target_note_title_keywords=["建发璟园目标标题A", "建发璟园目标标题B"],
            target_note_specs=[
                {
                    "keyword": "建发璟园",
                    "note_id": "note-a",
                    "target_users": ["作者A"],
                    "note_title_keywords": ["建发璟园目标标题A"],
                }
            ],
        )

        flow = interact_note.XiaohongshuInteractionFlow(config)

        self.assertEqual(flow.config.target_users, ["作者A"])
        self.assertEqual(flow.config.target_note_title_keywords, ["建发璟园目标标题A"])
        self.assertEqual(flow.target_processed_counts, {"作者A": 0})
        self.assertEqual(flow.target_title_processed_counts, {"建发璟园目标标题A": 0})

    def test_configure_task_scopes_author_title_lists_to_specs(self):
        flow = interact_note.XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["作者A"],
                target_note_title_keywords=["建发璟园目标标题A"],
                target_note_specs=[
                    {
                        "keyword": "建发璟园",
                        "note_id": "note-a",
                        "target_users": ["作者A"],
                        "note_title_keywords": ["建发璟园目标标题A"],
                    }
                ],
            )
        )

        nurture_flow.configure_interaction_flow_task(
            flow,
            keyword="建发璟园",
            target_users=["作者A", "作者B"],
            target_note_title_keywords=["建发璟园目标标题A", "建发璟园目标标题B"],
            target_note_specs=[
                {
                    "keyword": "建发璟园",
                    "note_id": "note-b",
                    "target_users": ["作者B"],
                    "note_title_keywords": ["建发璟园目标标题B"],
                }
            ],
        )

        self.assertEqual(flow.config.target_users, ["作者B"])
        self.assertEqual(flow.config.target_note_title_keywords, ["建发璟园目标标题B"])
        self.assertEqual(flow.target_processed_counts, {"作者B": 0})
        self.assertEqual(flow.target_title_processed_counts, {"建发璟园目标标题B": 0})

    def test_search_hierarchy_uses_full_dump(self):
        class Device:
            def __init__(self):
                self.calls = []

            def dump_hierarchy(self, compressed=False):
                self.calls.append(compressed)
                return "<hierarchy />"

        device = Device()
        xml_text, used_compressed = _dump_search_hierarchy(device)

        self.assertEqual(xml_text, "<hierarchy />")
        self.assertFalse(used_compressed)
        self.assertEqual(device.calls, [False])

    def test_search_hierarchy_falls_back_for_old_dump_signature(self):
        class Device:
            def __init__(self):
                self.calls = 0

            def dump_hierarchy(self):
                self.calls += 1
                return "<hierarchy />"

        device = Device()
        xml_text, used_compressed = _dump_search_hierarchy(device)

        self.assertEqual(xml_text, "<hierarchy />")
        self.assertFalse(used_compressed)
        self.assertEqual(device.calls, 1)

    def test_submit_poll_reuses_one_page_snapshot_and_handles_dialog_once(self):
        class Device:
            def __init__(self):
                self.app_calls = 0
                self.dump_calls = 0
                self.presses = []
                self.shells = []

            def app_current(self):
                self.app_calls += 1
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def dump_hierarchy(self):
                self.dump_calls += 1
                return "<hierarchy />"

            def press(self, key):
                self.presses.append(key)

            def shell(self, command):
                self.shells.append(command)

        device = Device()
        with (
            mock.patch.object(interact_note, "_open_search_page", return_value=True) as open_search_mock,
            mock.patch.object(interact_note, "_set_first_edit_text", return_value=True),
            mock.patch.object(
                interact_note,
                "_click_top_right_keyword",
                return_value=True,
            ) as click_search_mock,
            mock.patch.object(
                interact_note,
                "_extract_search_results_header_keyword",
                return_value="建发云湖上",
            ),
            mock.patch.object(interact_note, "_safe_edit_text_count", return_value=0) as edit_count_mock,
            mock.patch.object(interact_note, "_is_network_error_page_xml", return_value=False),
            mock.patch.object(interact_note, "_is_search_input_page", return_value=False),
            mock.patch.object(interact_note, "_is_profile_search_input_page", return_value=False),
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=False),
            mock.patch.object(interact_note, "_is_search_results_page", return_value=True),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=True),
            mock.patch.object(interact_note, "handle_system_dialogs") as dialog_mock,
            mock.patch.object(interact_note.time, "sleep"),
        ):
            result = _submit_search(
                device,
                "建发云湖上",
                allow_home_recovery=False,
            )

        self.assertTrue(result)
        self.assertEqual(device.app_calls, 1)
        self.assertEqual(device.dump_calls, 1)
        self.assertEqual(edit_count_mock.call_count, 1)
        self.assertEqual(dialog_mock.call_count, 1)
        self.assertEqual(device.shells, [])
        self.assertEqual(device.presses, ["back"])
        click_search_mock.assert_called_once_with(device, "搜索")
        self.assertIs(open_search_mock.call_args.kwargs.get("allow_home_recovery"), False)

    def test_fast_back_success_skips_dialog_overlay_recovery_and_only_backs_once(self):
        device = SimpleNamespace(press=mock.Mock())

        with (
            mock.patch.object(interact_note, "_is_search_results_page", side_effect=[False, True]),
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword",
                side_effect=[False, True],
            ),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=False),
            mock.patch.object(interact_note, "_is_note_detail_context", return_value=True),
            mock.patch.object(interact_note, "_wait_for_stable_ui", return_value=True),
            mock.patch.object(interact_note, "handle_system_dialogs") as dialog_mock,
            mock.patch.object(interact_note, "_clear_transient_overlays") as overlay_mock,
            mock.patch.object(interact_note, "_restore_xhs_from_external_context") as restore_mock,
        ):
            result = interact_note._return_to_search_results(device, "建发云湖上")

        self.assertEqual(result, {"recovery_method": "fast_back", "back_attempts": 1})
        device.press.assert_called_once_with("back")
        dialog_mock.assert_not_called()
        overlay_mock.assert_not_called()
        restore_mock.assert_not_called()

    def test_fast_back_rejects_stale_results_header_even_when_page_shape_matches(self):
        device = SimpleNamespace(press=mock.Mock())

        with (
            mock.patch.object(interact_note, "_is_search_results_page", return_value=True),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=False),
            mock.patch.object(interact_note, "_is_note_detail_context", return_value=True),
            mock.patch.object(interact_note, "_wait_for_stable_ui", return_value=True),
            mock.patch.object(interact_note, "_is_home_feed_page", return_value=False),
            mock.patch.object(interact_note, "handle_system_dialogs"),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(
                interact_note,
                "_restore_xhs_from_external_context",
                return_value=False,
            ),
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发云湖上",
                max_back_attempts=1,
                allow_home_recovery=False,
            )

        self.assertFalse(result)
        self.assertGreaterEqual(device.press.call_count, 1)

    def test_global_search_header_miss_aligns_once_without_resubmit(self):
        device = SimpleNamespace(press=mock.Mock())

        with (
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword",
                side_effect=[False, True],
            ),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=True),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(interact_note, "_switch_to_note_tab", return_value=True) as align_mock,
            mock.patch.object(interact_note, "_human_pause"),
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发璟园",
                allow_home_recovery=False,
                allow_submit_recovery=False,
            )

        self.assertEqual(result, {"recovery_method": "align_search_results_tab"})
        align_mock.assert_called_once_with(device)
        submit_mock.assert_not_called()
        device.press.assert_not_called()

    def test_global_search_header_miss_stops_after_alignment_when_still_wrong(self):
        device = SimpleNamespace(press=mock.Mock())

        with (
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=True),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(interact_note, "_switch_to_note_tab", return_value=True) as align_mock,
            mock.patch.object(interact_note, "_human_pause"),
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发璟园",
                allow_home_recovery=False,
                allow_submit_recovery=False,
            )

        self.assertFalse(result)
        align_mock.assert_called_once_with(device)
        submit_mock.assert_not_called()
        device.press.assert_not_called()

    def test_first_back_into_global_search_waits_for_exact_header_without_second_back(self):
        device = SimpleNamespace(
            press=mock.Mock(),
            app_current=lambda: {
                "package": "com.xingin.xhs",
                "activity": "com.xingin.alioth.search.GlobalSearchActivity",
            },
        )

        with (
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword",
                side_effect=[False, False],
            ),
            mock.patch.object(
                interact_note,
                "_is_global_search_activity_context",
                side_effect=[False, True],
            ),
            mock.patch.object(interact_note, "_is_note_detail_context", return_value=True),
            mock.patch.object(
                interact_note,
                "_wait_for_stable_ui",
                side_effect=[True, True],
            ),
            mock.patch.object(interact_note, "_switch_to_note_tab", return_value=True),
            mock.patch.object(interact_note, "_human_pause"),
            mock.patch.object(interact_note, "handle_system_dialogs") as dialog_mock,
            mock.patch.object(interact_note, "_clear_transient_overlays") as overlay_mock,
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发璟园",
                allow_home_recovery=False,
                allow_submit_recovery=False,
            )

        self.assertEqual(
            result,
            {"recovery_method": "fast_back_to_search_activity", "back_attempts": 1},
        )
        device.press.assert_called_once_with("back")
        dialog_mock.assert_not_called()
        overlay_mock.assert_not_called()

    def test_first_back_into_global_search_with_wrong_header_fails_without_overback(self):
        device = SimpleNamespace(
            press=mock.Mock(),
            app_current=lambda: {
                "package": "com.xingin.xhs",
                "activity": "com.xingin.alioth.search.GlobalSearchActivity",
            },
        )

        with (
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(
                interact_note,
                "_is_global_search_activity_context",
                side_effect=[False, True],
            ),
            mock.patch.object(interact_note, "_is_note_detail_context", return_value=True),
            mock.patch.object(
                interact_note,
                "_wait_for_stable_ui",
                side_effect=[True, False],
            ),
            mock.patch.object(interact_note, "_switch_to_note_tab", return_value=True),
            mock.patch.object(interact_note, "_human_pause"),
            mock.patch.object(interact_note, "handle_system_dialogs") as dialog_mock,
            mock.patch.object(interact_note, "_clear_transient_overlays") as overlay_mock,
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发璟园",
                allow_home_recovery=False,
                allow_submit_recovery=False,
            )

        self.assertFalse(result)
        device.press.assert_called_once_with("back")
        dialog_mock.assert_not_called()
        overlay_mock.assert_not_called()

    def test_target_search_header_miss_never_resubmits_or_backs(self):
        device = SimpleNamespace(
            press=mock.Mock(),
            app_current=lambda: {
                "package": "com.xingin.xhs",
                "activity": "com.xingin.alioth.search.GlobalSearchActivity",
            },
        )

        with (
            mock.patch.object(interact_note, "_is_search_results_page", return_value=True),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=True),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(interact_note, "_switch_to_note_tab", return_value=True) as align_mock,
            mock.patch.object(interact_note, "_human_pause"),
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发璟园",
                allow_home_recovery=False,
                allow_submit_recovery=False,
            )

        self.assertFalse(result)
        align_mock.assert_called_once_with(device)
        submit_mock.assert_not_called()
        device.press.assert_not_called()

    def test_focused_exact_search_results_are_reused_without_back_or_resubmit(self):
        device = SimpleNamespace(press=mock.Mock())

        with (
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=True),
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            result = interact_note._return_to_search_results(
                device,
                "建发璟园",
                allow_home_recovery=False,
                allow_submit_recovery=False,
            )

        self.assertEqual(result, {"recovery_method": "already_in_results"})
        device.press.assert_not_called()
        submit_mock.assert_not_called()

    def test_search_destination_predicates_share_one_snapshot(self):
        xml_text = "<hierarchy><node text=\"仍在搜索页\" /></hierarchy>"

        class Device:
            def __init__(self):
                self.dump_count = 0

            def app_current(self):
                return {"activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                self.dump_count += 1
                return xml_text

        device = Device()
        with (
            mock.patch.object(interact_note, "_is_note_detail_context", return_value=False) as detail_mock,
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=False) as profile_mock,
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False) as author_mock,
            mock.patch.object(interact_note, "_is_live_room_context", return_value=False) as live_mock,
        ):
            self.assertFalse(interact_note._search_result_destination_matches_snapshot(device))

        self.assertEqual(device.dump_count, 1)
        for predicate in (detail_mock, profile_mock, author_mock, live_mock):
            self.assertEqual(predicate.call_args.kwargs.get("xml_text"), xml_text)
            self.assertEqual(
                predicate.call_args.kwargs.get("current_activity"),
                "com.xingin.alioth.search.GlobalSearchActivity",
            )

    def test_note_action_initial_state_shares_dump_but_post_click_confirmation_is_fresh(self):
        inactive_xml = """
        <hierarchy>
          <node content-desc="点赞 3" class="android.view.View" bounds="[850,2780][1030,2980]" />
        </hierarchy>
        """
        active_xml = """
        <hierarchy>
          <node content-desc="已点赞 4" class="android.view.View" bounds="[850,2780][1030,2980]" />
        </hierarchy>
        """

        class Device:
            def __init__(self):
                self.hierarchies = [inactive_xml, active_xml, active_xml]
                self.dumped = []
                self.clicks = []

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "NoteDetailActivity"}

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                xml_text = self.hierarchies.pop(0)
                self.dumped.append(xml_text)
                return xml_text

            def click(self, x, y):
                self.clicks.append((x, y))

        device = Device()

        def wait_once(predicate, **_kwargs):
            return bool(predicate())

        with (
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(interact_note, "handle_system_dialogs"),
            mock.patch.object(interact_note, "_wait_for_stable_ui", side_effect=wait_once),
        ):
            result = interact_note._ensure_note_action_active(
                device,
                action_name="like_note",
                inactive_prefixes=["点赞", "赞", "喜欢"],
                active_prefixes=["已点赞", "已赞", "取消点赞"],
                content_type="note",
                fast_confirm=True,
            )

        self.assertEqual(result.get("action_state"), "activated")
        self.assertEqual(len(device.clicks), 1)
        self.assertEqual(device.dumped, [inactive_xml, active_xml, active_xml])

    def test_cancel_action_labels_are_already_active_and_never_clicked(self):
        class Device:
            def __init__(self, label):
                self.label = label
                self.click = mock.Mock()

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return f"""
                <hierarchy>
                  <node content-desc="{self.label}" class="android.view.View"
                        bounds="[850,2780][1030,2980]" />
                </hierarchy>
                """

        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(keyword="建发璟园")
        )
        flow.recorder = Recorder()
        flow.current_content_type = "note"

        with mock.patch.object(interact_note, "_clear_transient_overlays"):
            like_device = Device("取消点赞 4")
            flow.d = like_device
            like_result = flow._like_note_step()
            self.assertEqual(like_result.get("action_state"), "already_active")
            like_device.click.assert_not_called()

            collect_device = Device("取消收藏")
            flow.d = collect_device
            collect_result = flow._collect_note_step()
            self.assertEqual(collect_result.get("action_state"), "already_active")
            collect_device.click.assert_not_called()

    def test_target_note_specs_keep_user_keyword_before_title_fallbacks(self):
        plans = _build_target_search_plans(
            "张家港云湖上",
            ["张家港·云湖上"],
            ["港城改善天花板"],
            [
                {
                    "keyword": "张家港云湖上",
                    "title": "港城改善天花板！143㎡超级洋房幸福感拉满",
                    "author_name": "张家港·云湖上",
                    "target_users": ["张家港·云湖上"],
                    "note_title_keywords": ["港城改善天花板"],
                }
            ],
            allow_title_search_fallback=True,
        )

        queries = [plan.query for plan in plans]
        modes = [plan.mode for plan in plans]

        self.assertEqual(
            queries,
            [
                "张家港云湖上",
                "143㎡超级洋房幸福感拉满",
                "港城改善天花板143㎡超级洋房幸福感拉满",
            ],
        )
        self.assertEqual(modes, ["keyword", "title_short", "title_long"])
        self.assertEqual(modes.count("keyword"), 1)

    def test_target_note_specs_use_display_label_as_full_title_fallback(self):
        plans = _build_target_search_plans(
            "建发璟园",
            [],
            [],
            [
                {
                    "note_id": "6a487c1a000000001702f81b",
                    "display_label": "姑苏顶流！建发璟园2026上半年数据太炸",
                    "target_users": ["苏州璟园｜罗旭望"],
                }
            ],
            allow_title_search_fallback=True,
        )

        self.assertEqual(
            [plan.query for plan in plans],
            [
                "建发璟园",
                "建发璟园2026上半年数据太炸",
                "姑苏顶流建发璟园2026上半年数据太炸",
            ],
        )
        self.assertEqual(
            [plan.mode for plan in plans],
            ["keyword", "title_short", "title_long"],
        )

    def test_unresolved_target_note_ignores_synthetic_display_label_fallback(self):
        plans = _build_target_search_plans(
            "万科黄埔新城",
            ["暴走村民姗姗"],
            ["任务包 1 · 笔记 1"],
            [
                {
                    "note_id": "6759a70a000000000700b1a4",
                    "title": "6759a70a000000000700b1a4",
                    "display_label": "任务包 1 · 笔记 1",
                    "target_users": ["暴走村民姗姗"],
                    "note_title_keywords": ["任务包 1 · 笔记 1"],
                    "fetch_status": "placeholder",
                }
            ],
            allow_title_search_fallback=True,
        )

        self.assertEqual([plan.query for plan in plans], ["万科黄埔新城"])
        self.assertEqual([plan.mode for plan in plans], ["keyword"])

    def test_target_note_uses_specific_short_title_before_full_title(self):
        plans = _build_target_search_plans(
            "建发云湖上",
            ["云湖上薛万梅（洋房加推）"],
            ["沙洲湖园林洋房"],
            [
                {
                    "note_id": "6a4897400000000007010b8e",
                    "keyword": "建发云湖上",
                    "target_users": ["云湖上薛万梅（洋房加推）"],
                    "note_title_keywords": ["沙洲湖园林洋房"],
                    "search_titles": ["惊叹！沙洲湖园林洋房，地段产品双在线"],
                }
            ],
            allow_title_search_fallback=True,
        )

        queries = [plan.query for plan in plans]
        self.assertEqual(
            queries,
            [
                "建发云湖上",
                "沙洲湖园林洋房",
                "惊叹沙洲湖园林洋房地段产品双在线",
            ],
        )
        self.assertEqual(
            [plan.mode for plan in plans],
            ["keyword", "title_short", "title_long"],
        )
        self.assertNotIn("地段产品双在线", queries)

    def test_target_note_uses_derived_short_title_before_full_title(self):
        plans = _build_target_search_plans(
            "建发云湖上",
            ["云湖上吕海南"],
            ["窗窗是风景"],
            [
                {
                    "note_id": "6a487a37000000001700bf7d",
                    "keyword": "建发云湖上",
                    "target_users": ["云湖上吕海南"],
                    "note_title_keywords": ["窗窗是风景"],
                    "title": "窗窗是风景！沙洲湖天幕洋房 颜值实力在线",
                }
            ],
            allow_title_search_fallback=True,
        )

        queries = [plan.query for plan in plans]
        self.assertEqual(
            queries,
            [
                "建发云湖上",
                "沙洲湖天幕洋房",
                "窗窗是风景沙洲湖天幕洋房颜值实力在线",
            ],
        )
        self.assertNotIn("窗窗是风景", queries)

    def test_target_note_skips_generic_or_duplicate_short_but_keeps_full_title(self):
        raw_spec = {
            "note_id": "note-a",
            "keyword": "建发云湖上",
            "target_users": ["云湖上顾阳"],
            "title": "建发云湖上改善地段产品双在线143㎡洋房",
        }
        full_title = "建发云湖上改善地段产品双在线143㎡洋房"

        for short_query in ("改善地段产品双在线", "建发云湖上"):
            with self.subTest(short_query=short_query):
                with mock.patch.object(
                    interact_note,
                    "_derive_short_title_search_query",
                    return_value=short_query,
                ):
                    plans = _build_target_search_plans(
                        "建发云湖上",
                        ["云湖上顾阳"],
                        [],
                        [raw_spec],
                        allow_title_search_fallback=True,
                    )

                self.assertEqual(
                    [(plan.mode, plan.query) for plan in plans],
                    [("keyword", "建发云湖上"), ("title_long", full_title)],
                )

    def test_target_note_disabling_title_fallback_keeps_only_one_main_keyword(self):
        plans = _build_target_search_plans(
            "建发云湖上",
            ["云湖上顾阳"],
            ["一湖三校两商圈"],
            [
                {
                    "note_id": "note-a",
                    "keyword": "建发云湖上",
                    "target_users": ["云湖上顾阳"],
                    "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                }
            ],
            allow_title_search_fallback=False,
        )

        self.assertEqual(
            [(plan.mode, plan.query) for plan in plans],
            [("keyword", "建发云湖上")],
        )

    def test_multiple_targets_group_all_short_plans_before_all_full_plans(self):
        plans = _build_target_search_plans(
            "建发云湖上",
            [],
            [],
            [
                {
                    "note_id": "note-a",
                    "keyword": "建发云湖上",
                    "target_users": ["云湖上顾阳"],
                    "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                },
                {
                    "note_id": "note-b",
                    "keyword": "建发云湖上",
                    "target_users": ["建发云湖上邱阳"],
                    "title": "谁不爱！自带高阶会所的湖居洋房",
                },
            ],
            allow_title_search_fallback=True,
        )

        modes = [plan.mode for plan in plans]
        self.assertEqual(modes, ["keyword", "title_short", "title_short", "title_long", "title_long"])
        self.assertEqual(modes.count("keyword"), 1)
        self.assertTrue(all(plan.source_spec_keys for plan in plans[1:]))

    def test_main_search_uses_real_scroll_and_continuous_no_progress_without_latest(self):
        pacing = interact_note._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=8,
            has_title_fallback=True,
            remaining_target_count=12,
        )
        transition = interact_note._search_query_progress_transition

        self.assertGreater(pacing.main_search_min_scrolls, 0)
        self.assertGreater(pacing.main_search_no_progress_scans, 0)
        self.assertGreater(pacing.main_search_max_scrolls, pacing.main_search_min_scrolls)

        self.assertEqual(
            transition(
                search_query_mode="keyword",
                search_scrolls=pacing.main_search_min_scrolls - 1,
                consecutive_no_progress_scans=pacing.main_search_no_progress_scans + 5,
                pacing=pacing,
            ),
            "",
        )
        self.assertEqual(
            transition(
                search_query_mode="keyword",
                search_scrolls=pacing.main_search_min_scrolls,
                consecutive_no_progress_scans=pacing.main_search_no_progress_scans - 1,
                pacing=pacing,
            ),
            "",
        )
        self.assertEqual(
            transition(
                search_query_mode="keyword",
                search_scrolls=pacing.main_search_min_scrolls,
                consecutive_no_progress_scans=pacing.main_search_no_progress_scans,
                pacing=pacing,
            ),
            "advance",
        )

    def test_multi_target_main_search_restores_successful_coverage_budget(self):
        pacing = interact_note._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=8,
            has_title_fallback=True,
            remaining_target_count=12,
        )

        self.assertGreaterEqual(pacing.main_search_min_scrolls, 14)
        self.assertLessEqual(pacing.main_search_min_scrolls, 24)
        self.assertGreaterEqual(pacing.main_search_max_scrolls, 34)
        self.assertLessEqual(pacing.max_scroll_budget, 42)
        self.assertGreaterEqual(pacing.main_search_min_seconds, 42.0)

    def test_title_search_submit_has_bounded_18_second_budget(self):
        self.assertEqual(interact_note.TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS, 18.0)

    def test_main_short_and_long_all_have_finite_progress_exits(self):
        transition = interact_note._search_query_progress_transition
        main_pacing = interact_note._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=8,
            has_title_fallback=True,
            remaining_target_count=12,
        )

        self.assertEqual(
            transition(
                search_query_mode="keyword",
                search_scrolls=main_pacing.main_search_max_scrolls,
                consecutive_no_progress_scans=0,
                pacing=main_pacing,
            ),
            "advance",
        )

        for mode in ("title_short", "title_long"):
            with self.subTest(mode=mode):
                pacing = interact_note._build_search_query_pacing(
                    search_query_mode=mode,
                    search_max_scrolls=8,
                    has_title_fallback=True,
                    remaining_target_count=1,
                )
                self.assertEqual(pacing.profile, "single_target_precise_title")
                self.assertEqual(pacing.max_scroll_budget, 6)
                self.assertEqual(
                    transition(
                        search_query_mode=mode,
                        search_scrolls=pacing.max_scroll_budget,
                        consecutive_no_progress_scans=0,
                        pacing=pacing,
                    ),
                    "advance",
                )

    def test_target_flow_never_switches_to_latest(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州璟园｜顾敏文"],
                target_note_specs=[
                    {
                        "note_id": "note-a",
                        "keyword": "建发璟园",
                        "target_users": ["苏州璟园｜顾敏文"],
                        "title": "姑苏传世院墅",
                    }
                ],
            )
        )
        flow.d = object()

        with mock.patch.object(
            interact_note,
            "_switch_search_results_to_all_latest",
            return_value=False,
        ) as switch_mock:
            self.assertFalse(
                flow._switch_search_results_to_all_latest_step("建发璟园")
            )

        switch_mock.assert_not_called()

    def test_partial_rejection_is_query_scoped_until_query_changes(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_note_specs=[
                    {
                        "note_id": "note-query-scope",
                        "keyword": "建发云湖上",
                        "target_users": ["云湖上顾阳"],
                        "title": "一湖三校两商圈",
                    }
                ],
            )
        )
        flow.d = object()
        flow.current_search_keyword = "建发云湖上"
        flow._mark_target_search_query_active("建发云湖上")
        flow.rejected_card_signatures.add("partial-card")
        flow.recorder = SimpleNamespace(emit_action=mock.Mock())

        with (
            mock.patch.object(interact_note, "_submit_search", return_value=True),
            mock.patch.object(interact_note, "_ensure_search_results_note_tab_ready", return_value=True),
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            self.assertFalse(
                flow._resubmit_search_step(
                    "建发云湖上",
                    allow_home_recovery=False,
                    allow_home_entry=False,
                )
            )
            self.assertEqual(flow.rejected_card_signatures, {"partial-card"})
            self.assertTrue(
                flow._resubmit_search_step(
                    "一湖三校两商圈",
                    allow_home_recovery=False,
                    allow_home_entry=False,
                )
            )

        self.assertEqual(flow.rejected_card_signatures, set())

    def test_keyword_only_run_keeps_no_latest_pacing_and_skips_target_transition_helper(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        pacing = interact_note._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=8,
            has_title_fallback=False,
            remaining_target_count=1,
            target_search_mode=False,
        )
        self.assertEqual(pacing.profile, "keyword_only")
        self.assertEqual(pacing.latest_switch_no_hit_seconds, 0.0)

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=[],
                target_note_title_keywords=[],
                target_note_specs=[],
                browse_only=True,
                search_max_scrolls=8,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._switch_search_results_to_all_latest_step = mock.Mock(
            return_value={"latest_mode_enabled": True}
        )
        flow._recover_empty_search_results_step = mock.Mock(return_value=False)

        def run_step(_step, action, raise_on_false=True, **_kwargs):
            result = action()
            if result is False and raise_on_false:
                raise RuntimeError(_step)
            return result

        flow._run_step = run_step
        monotonic_clock = [0.0]

        def next_monotonic():
            monotonic_clock[0] += 100.0
            return monotonic_clock[0]

        def activate(_flow, *, keyword, **_kwargs):
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                side_effect=activate,
            ),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(
                nurture_flow,
                "_wait_for_initial_search_cards_settled",
                return_value=1,
            ),
            mock.patch.object(
                nurture_flow,
                "_reveal_top_clipped_target_card",
                return_value=False,
            ),
            mock.patch.object(nurture_flow, "_random_result_scroll"),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=next_monotonic),
            mock.patch.object(
                nurture_flow,
                "_build_search_query_pacing",
                wraps=interact_note._build_search_query_pacing,
            ) as build_pacing_mock,
            mock.patch.object(
                nurture_flow,
                "_search_query_progress_transition",
                side_effect=AssertionError("ordinary keyword search must not use target transition helper"),
            ) as transition_mock,
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=8,
                min_dwell_seconds=4.0,
                max_dwell_seconds=5.0,
                min_note_swipes=0,
                max_note_swipes=1,
                like=False,
                collect=False,
                allow_comment=False,
            )

        self.assertTrue(result["browse_only_search_scan"])
        self.assertFalse(build_pacing_mock.call_args.kwargs["target_search_mode"])
        transition_mock.assert_not_called()
        flow._switch_search_results_to_all_latest_step.assert_not_called()
        flow._recover_empty_search_results_step.assert_not_called()

    def test_keyword_only_deadline_after_scan_keeps_browse_only_success_semantics(self):
        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

            def skip_step(self, *_args, **_kwargs):
                return None

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=[],
                target_note_title_keywords=[],
                target_note_specs=[],
                browse_only=True,
                search_max_scrolls=8,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._run_step = lambda _step, action, **_kwargs: action()

        def activate(_flow, *, keyword, **_kwargs):
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        wall_clock = [0.0]

        def advance_past_deadline(*_args, **_kwargs):
            wall_clock[0] = 2.0

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                side_effect=activate,
            ),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(
                nurture_flow,
                "_wait_for_initial_search_cards_settled",
                return_value=1,
            ),
            mock.patch.object(
                nurture_flow,
                "_reveal_top_clipped_target_card",
                return_value=False,
            ),
            mock.patch.object(
                nurture_flow,
                "_random_result_scroll",
                side_effect=advance_past_deadline,
            ),
            mock.patch.object(
                nurture_flow.time,
                "time",
                side_effect=lambda: wall_clock[0],
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=8,
                min_dwell_seconds=4.0,
                max_dwell_seconds=5.0,
                min_note_swipes=0,
                max_note_swipes=1,
                like=False,
                collect=False,
                allow_comment=False,
                deadline_timestamp=1.0,
            )

        self.assertTrue(result["browse_only_search_scan"])
        self.assertEqual(result["processed_notes"], 1)
        self.assertTrue(result["completed_all_targets"])
        self.assertTrue(result["deadline_reached"])

    def test_short_title_hit_filters_out_full_title_for_same_spec(self):
        raw_specs = [
            {
                "keyword": "建发云湖上",
                "note_id": "note-a",
                "target_users": ["云湖上顾阳"],
                "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
            }
        ]
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=raw_specs,
            )
        )
        short_plan = next(plan for plan in flow.target_search_plans if plan.mode == "title_short")
        long_plan = next(plan for plan in flow.target_search_plans if plan.mode == "title_long")
        spec_key = _normalize_target_note_specs(raw_specs)[0]["key"]

        self.assertEqual(short_plan.source_spec_keys, (spec_key,))
        self.assertEqual(long_plan.source_spec_keys, (spec_key,))
        flow.target_spec_processed_counts[spec_key] = 1

        self.assertFalse(
            flow._search_plan_targets_remaining(
                long_plan,
                remaining_titles=set(flow._remaining_target_titles()),
                remaining_spec_keys=set(flow._remaining_target_spec_keys()),
            )
        )

    def test_target_not_found_exhausts_all_search_phases_once_without_recovery_loop(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        raw_specs = [
            {
                "keyword": "建发云湖上",
                "note_id": "note-a",
                "target_users": ["云湖上顾阳"],
                "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
            }
        ]
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=raw_specs,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._switch_search_results_to_all_latest_step = mock.Mock(
            return_value={"latest_mode_enabled": True}
        )
        flow._recover_empty_search_results_step = mock.Mock(return_value=False)

        def run_step(_step, action, raise_on_false=True, **_kwargs):
            result = action()
            if result is False and raise_on_false:
                raise RuntimeError(_step)
            return result

        flow._run_step = run_step
        activated_queries = []
        scroll_queries = []
        monotonic_clock = [0.0]

        def activate(_flow, *, keyword, **_kwargs):
            activated_queries.append(keyword)
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        def next_monotonic():
            monotonic_clock[0] += 100.0
            return monotonic_clock[0]

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                side_effect=activate,
            ),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(
                nurture_flow,
                "_wait_for_initial_search_cards_settled",
                return_value=1,
            ),
            mock.patch.object(
                nurture_flow,
                "_reveal_top_clipped_target_card",
                return_value=False,
            ),
            mock.patch.object(
                nurture_flow,
                "_random_result_scroll",
                side_effect=lambda _flow, *, search_keyword, **_kwargs: scroll_queries.append(search_keyword),
            ),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=next_monotonic),
        ):
            with self.assertRaisesRegex(RuntimeError, "未在搜索结果笔记流中命中"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=8,
                    min_dwell_seconds=4.0,
                    max_dwell_seconds=5.0,
                    min_note_swipes=0,
                    max_note_swipes=1,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        plans = flow.target_search_plans
        self.assertEqual(activated_queries, [plan.query for plan in plans])
        self.assertEqual([plan.mode for plan in plans], ["keyword", "title_short", "title_long"])
        flow._switch_search_results_to_all_latest_step.assert_not_called()
        flow._recover_empty_search_results_step.assert_not_called()

        exhausted = [
            data
            for action, data in flow.recorder.actions
            if action == "search_query_exhausted"
        ]
        self.assertEqual(
            [data.get("search_query_mode") for data in exhausted],
            ["keyword", "title_short", "title_long"],
        )
        title_pacing_actions = [
            data
            for action, data in flow.recorder.actions
            if action == "search_query_pacing"
            and data.get("search_query_mode") in {"title_short", "title_long"}
        ]
        self.assertEqual(
            [data.get("remaining_target_count") for data in title_pacing_actions],
            [1, 1],
        )
        self.assertEqual(
            [data.get("profile") for data in title_pacing_actions],
            ["single_target_precise_title", "single_target_precise_title"],
        )
        self.assertEqual(
            [data.get("max_scroll_budget") for data in title_pacing_actions],
            [6, 6],
        )
        for plan in plans:
            pacing = interact_note._build_search_query_pacing(
                search_query_mode=plan.mode,
                search_max_scrolls=8,
                has_title_fallback=True,
                remaining_target_count=1,
            )
            hard_limit = (
                pacing.main_search_max_scrolls
                if plan.mode == "keyword"
                else pacing.max_scroll_budget
            )
            self.assertLessEqual(scroll_queries.count(plan.query), hard_limit)

    def test_same_query_context_alignment_preserves_finite_scroll_budget(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        raw_specs = [{
            "keyword": "建发云湖上",
            "note_id": "note-a",
            "target_users": ["云湖上顾阳"],
            "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
        }]
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=raw_specs,
                search_max_scrolls=1,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._switch_search_results_to_all_latest_step = mock.Mock(
            return_value={"latest_mode_enabled": True}
        )
        flow._return_to_search_results_step = mock.Mock(
            return_value={"recovery_method": "align_search_results_tab"}
        )
        flow._recover_empty_search_results_step = mock.Mock(return_value=False)

        def run_step(_step, action, raise_on_false=True, **_kwargs):
            result = action()
            if result is False and raise_on_false:
                raise RuntimeError(_step)
            return result

        flow._run_step = run_step
        activated_queries = []
        scroll_queries = []
        monotonic_clock = [0.0]
        active_checks = [True, True, True, False]

        def activate(_flow, *, keyword, **_kwargs):
            activated_queries.append(keyword)
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        def next_monotonic():
            monotonic_clock[0] += 100.0
            return monotonic_clock[0]

        def active_results(*_args, **_kwargs):
            return active_checks.pop(0) if active_checks else True

        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", side_effect=activate),
            mock.patch.object(nurture_flow, "_is_active_search_query_results_page", side_effect=active_results),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_wait_for_initial_search_cards_settled", return_value=1),
            mock.patch.object(nurture_flow, "_reveal_top_clipped_target_card", return_value=False),
            mock.patch.object(
                nurture_flow,
                "_random_result_scroll",
                side_effect=lambda _flow, *, search_keyword, **_kwargs: scroll_queries.append(search_keyword),
            ),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=next_monotonic),
        ):
            with self.assertRaisesRegex(RuntimeError, "未在搜索结果笔记流中命中"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=1,
                    min_dwell_seconds=4.0,
                    max_dwell_seconds=5.0,
                    min_note_swipes=0,
                    max_note_swipes=1,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        self.assertEqual(flow._return_to_search_results_step.call_count, 1)
        pacing = interact_note._build_search_query_pacing(
            search_query_mode="keyword",
            search_max_scrolls=1,
            has_title_fallback=True,
            remaining_target_count=1,
            target_search_mode=True,
        )
        main_scroll_count = scroll_queries.count("建发云湖上")
        self.assertGreaterEqual(main_scroll_count, pacing.main_search_min_scrolls)
        self.assertLessEqual(main_scroll_count, pacing.main_search_max_scrolls)
        flow._switch_search_results_to_all_latest_step.assert_not_called()
        self.assertEqual(activated_queries, [plan.query for plan in flow.target_search_plans])

    def test_multi_target_main_search_never_resubmits_before_title_fallback(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        raw_specs = [
            {
                "keyword": "建发云湖上",
                "note_id": f"note-{index}",
                "target_users": ["云湖上顾阳"],
                "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
            }
            for index in range(11)
        ]
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=raw_specs,
                search_max_scrolls=8,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._switch_search_results_to_all_latest_step = mock.Mock(
            return_value={"latest_mode_enabled": True}
        )
        flow._recover_empty_search_results_step = mock.Mock(return_value=False)

        def run_step(_step, action, raise_on_false=True, **_kwargs):
            result = action()
            if result is False and raise_on_false:
                raise RuntimeError(_step)
            return result

        flow._run_step = run_step
        activated_queries = []
        monotonic_clock = [0.0]

        def activate(_flow, *, keyword, **_kwargs):
            activated_queries.append(keyword)
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        def next_monotonic():
            monotonic_clock[0] += 10.0
            return monotonic_clock[0]

        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", side_effect=activate),
            mock.patch.object(nurture_flow, "_is_active_search_query_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_wait_for_initial_search_cards_settled", return_value=1),
            mock.patch.object(nurture_flow, "_reveal_top_clipped_target_card", return_value=False),
            mock.patch.object(nurture_flow, "_random_result_scroll"),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=next_monotonic),
        ):
            with self.assertRaisesRegex(RuntimeError, "未在搜索结果笔记流中命中"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=8,
                    min_dwell_seconds=4.0,
                    max_dwell_seconds=5.0,
                    min_note_swipes=0,
                    max_note_swipes=1,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        flow._recover_empty_search_results_step.assert_not_called()
        self.assertEqual(activated_queries, [plan.query for plan in flow.target_search_plans])
        self.assertEqual(activated_queries.count("建发云湖上"), 1)

    def test_direct_target_not_found_uses_same_finite_search_phase_order(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def window_size(self):
                return (1440, 3120)

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=[
                    {
                        "keyword": "建发云湖上",
                        "note_id": "note-a",
                        "target_users": ["云湖上顾阳"],
                        "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                    }
                ],
                search_max_scrolls=8,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        activated_queries = []
        scroll_queries = []
        monotonic_clock = [0.0]

        def resubmit(search_keyword, **_kwargs):
            activated_queries.append(search_keyword)
            return {"search_keyword": search_keyword}

        def run_step(_step, action, raise_on_false=True, **_kwargs):
            result = action()
            if result is False and raise_on_false:
                raise RuntimeError(_step)
            return result

        def next_monotonic():
            monotonic_clock[0] += 100.0
            return monotonic_clock[0]

        flow._resubmit_search_step = mock.Mock(side_effect=resubmit)
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._switch_search_results_to_all_latest_step = mock.Mock(
            return_value={"latest_mode_enabled": True}
        )
        flow._recover_empty_search_results_step = mock.Mock(return_value=False)
        flow._run_step = run_step

        with (
            mock.patch.object(
                interact_note,
                "_wait_for_initial_search_cards_settled",
                return_value=1,
            ),
            mock.patch.object(
                interact_note,
                "_reveal_top_clipped_target_card",
                return_value=False,
            ),
            mock.patch.object(
                interact_note,
                "_short_search_result_scroll",
                side_effect=lambda _device, *, search_keyword, **_kwargs: scroll_queries.append(search_keyword),
            ),
            mock.patch.object(interact_note.time, "monotonic", side_effect=next_monotonic),
        ):
            self.assertFalse(flow._process_targeted_search_notes())

        plans = flow.target_search_plans
        self.assertEqual([plan.mode for plan in plans], ["keyword", "title_short", "title_long"])
        self.assertEqual(activated_queries, [plan.query for plan in plans])
        flow._switch_search_results_to_all_latest_step.assert_not_called()
        flow._recover_empty_search_results_step.assert_not_called()
        exhausted_modes = [
            data.get("search_query_mode")
            for action, data in flow.recorder.actions
            if action == "search_query_exhausted"
        ]
        self.assertEqual(exhausted_modes, ["keyword", "title_short", "title_long"])
        title_pacing_actions = [
            data
            for action, data in flow.recorder.actions
            if action == "search_query_pacing"
            and data.get("search_query_mode") in {"title_short", "title_long"}
        ]
        self.assertEqual(
            [data.get("remaining_target_count") for data in title_pacing_actions],
            [1, 1],
        )
        self.assertEqual(
            [data.get("profile") for data in title_pacing_actions],
            ["single_target_precise_title", "single_target_precise_title"],
        )
        self.assertEqual(
            [data.get("max_scroll_budget") for data in title_pacing_actions],
            [6, 6],
        )

        for plan in plans:
            pacing = interact_note._build_search_query_pacing(
                search_query_mode=plan.mode,
                search_max_scrolls=8,
                has_title_fallback=True,
                remaining_target_count=1,
            )
            hard_limit = (
                pacing.main_search_max_scrolls
                if plan.mode == "keyword"
                else pacing.max_scroll_budget
            )
            self.assertLessEqual(scroll_queries.count(plan.query), hard_limit)

    def test_target_deadline_before_all_fallbacks_stays_pending_instead_of_not_found(self):
        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

            def skip_step(self, *_args, **_kwargs):
                return None

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=[
                    {
                        "keyword": "建发云湖上",
                        "note_id": "note-a",
                        "target_users": ["云湖上顾阳"],
                        "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                    }
                ],
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._find_next_target_card = mock.Mock(return_value=None)
        flow._run_step = lambda _step, action, **_kwargs: action()
        activated_queries = []
        wall_clock = iter([100.0, 100.0, 501.0, 501.0, 501.0])

        def activate(_flow, *, keyword, **_kwargs):
            activated_queries.append(keyword)
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                side_effect=activate,
            ),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(
                nurture_flow,
                "_wait_for_initial_search_cards_settled",
                return_value=1,
            ),
            mock.patch.object(nurture_flow, "_random_result_scroll", return_value=None),
            mock.patch.object(nurture_flow.time, "time", side_effect=lambda: next(wall_clock, 501.0)),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=[0.0, 1.0, 2.0, 3.0]),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=8,
                min_dwell_seconds=4.0,
                max_dwell_seconds=5.0,
                min_note_swipes=0,
                max_note_swipes=1,
                like=False,
                collect=False,
                allow_comment=False,
                deadline_timestamp=500.0,
            )

        self.assertTrue(result.get("deadline_reached"))
        self.assertEqual(result.get("processed_notes"), 0)
        self.assertFalse(result.get("completed_all_targets"))
        self.assertEqual(activated_queries, ["建发云湖上"])
        self.assertGreater(len(flow._remaining_target_spec_keys()), 0)

    def test_detail_author_variant_accepts_high_confidence_search_card(self):
        specs = [
            {
                "keyword": "张家港云湖上",
                "target_users": ["张家港·云湖上"],
                "note_title_keywords": ["港城改善天花板"],
            }
        ]
        spec_key = _normalize_target_note_specs(specs)[0]["key"]
        card = SearchResultCard(
            bounds=(0, 250, 310, 750),
            title="港城改善天花板！143㎡超级洋房幸福感拉满",
            author="张家港·云湖上",
            matched_target_user="张家港·云湖上",
            matched_title_keyword="港城改善天花板",
            matched_target_spec_key=spec_key,
        )

        self.assertIsNone(
            _match_target_note_spec(
                author="云湖上 曹小磊",
                title=card.title,
                specs=specs,
                search_keyword="张家港云湖上",
                remaining_keys={spec_key},
            )
        )

        matched = _match_target_note_spec_with_card_fallback(
            detail_author="云湖上 曹小磊",
            card=card,
            specs=specs,
            search_keyword="张家港云湖上",
        )

        self.assertIsNotNone(matched)
        self.assertEqual(matched["key"], spec_key)

    def test_initial_search_cards_settle_rescans_before_scroll(self):
        cards = [
            SearchResultCard(bounds=(0, 220, 330, 610), title="第一张", author="作者A"),
            SearchResultCard(bounds=(340, 220, 670, 610), title="第二张", author="作者B"),
        ]

        with (
            mock.patch.object(interact_note, "_collect_note_cards", side_effect=[[], cards]) as collect_mock,
            mock.patch.object(interact_note.time, "sleep"),
        ):
            visible_count = _wait_for_initial_search_cards_settled(object(), timeout=1.0, interval=0.01)

        self.assertEqual(visible_count, 2)
        self.assertEqual(collect_mock.call_count, 2)

    def test_initial_search_cards_settle_waits_for_target_probe(self):
        cards = [
            SearchResultCard(bounds=(0, 220, 330, 610), title="普通卡", author="作者A"),
            SearchResultCard(bounds=(340, 220, 670, 610), title="普通卡2", author="作者B"),
        ]
        probe_results = iter([False, True])

        with (
            mock.patch.object(interact_note, "_collect_note_cards", side_effect=[cards, cards]) as collect_mock,
            mock.patch.object(interact_note.time, "sleep"),
        ):
            visible_count = _wait_for_initial_search_cards_settled(
                object(),
                timeout=1.0,
                interval=0.01,
                target_probe=lambda: next(probe_results),
            )

        self.assertEqual(visible_count, 2)
        self.assertEqual(collect_mock.call_count, 2)

    def test_initial_search_cards_settle_does_not_return_on_stable_non_target_cards(self):
        cards = [
            SearchResultCard(bounds=(0, 220, 330, 610), title="普通卡", author="作者A"),
            SearchResultCard(bounds=(340, 220, 670, 610), title="普通卡2", author="作者B"),
        ]

        with (
            mock.patch.object(interact_note, "_collect_note_cards", return_value=cards) as collect_mock,
            mock.patch.object(interact_note.time, "monotonic", side_effect=[0.0, 0.0, 0.05, 0.10, 0.15, 0.21]),
            mock.patch.object(interact_note.time, "sleep"),
        ):
            visible_count = _wait_for_initial_search_cards_settled(
                object(),
                timeout=0.2,
                interval=0.01,
                target_probe=lambda: False,
            )

        self.assertEqual(visible_count, 2)
        self.assertGreater(collect_mock.call_count, 2)

    def test_header_verified_title_settle_keeps_visible_nonmatching_cards_for_scroll(self):
        cards = [
            SearchResultCard(bounds=(0, 220, 330, 610), title="普通结果A", author="作者A"),
            SearchResultCard(bounds=(340, 220, 670, 610), title="普通结果B", author="作者B"),
        ]

        with (
            mock.patch.object(interact_note, "_collect_note_cards", return_value=cards),
            mock.patch.object(interact_note.time, "sleep"),
        ):
            visible_count = _wait_for_initial_search_cards_settled(
                object(),
                timeout=1.0,
                interval=0.01,
                previous_signature="old-main-results",
                require_new_signature=True,
                expected_texts=["拍了套湿地公园旁边的房子"],
                require_expected_match=False,
            )

        self.assertEqual(visible_count, 2)

    def test_set_search_edit_text_accepts_accessibility_label_prefix(self):
        class Field:
            def __init__(self):
                self.info = {"text": "搜索, "}

            def click(self):
                return True

            def clear_text(self):
                self.info["text"] = "搜索, "

            def set_text(self, value):
                self.info["text"] = f"搜索, {value}"

        class Inputs:
            def __init__(self, field):
                self.field = field

            def __len__(self):
                return 1

            def __getitem__(self, index):
                if index != 0:
                    raise IndexError(index)
                return self.field

        class Device:
            def __init__(self):
                self.field = Field()

            def __call__(self, **kwargs):
                self.last_query = kwargs
                return Inputs(self.field)

        with mock.patch.object(interact_note.time, "sleep"):
            self.assertTrue(interact_note._set_first_edit_text(Device(), "建发云湖上"))

    def test_search_input_readback_strips_only_placeholder_prefix(self):
        self.assertEqual(interact_note._extract_search_input_user_text("搜索, 建发璟园"), "建发璟园")
        self.assertEqual(interact_note._extract_search_input_user_text("搜索, "), "")
        self.assertEqual(interact_note._extract_search_input_user_text("建发璟园"), "建发璟园")

    def test_search_results_header_ignores_status_bar_accessibility_text(self):
        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def window_size(self):
                return (1080, 2340)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="12:19" bounds="[23,11][141,57]" />
                  <node text="手机信号强度为三格。" bounds="[921,3][963,65]" />
                  <node text="电池电量为百分之 71。" bounds="[980,15][1002,52]" />
                  <node text="迷你仙" clickable="true" bounds="[673,72][781,82]" />
                  <node text="13" bounds="[995,72][1035,102]" />
                  <node text="返回" clickable="true" bounds="[0,68][107,214]" />
                  <node text="建发璟园" clickable="true" bounds="[169,80][781,203]" />
                  <node text="全部删除" clickable="true" bounds="[798,116][849,167]" />
                  <node text="搜索" clickable="true" bounds="[878,79][1035,203]" />
                  <node text="全部" bounds="[44,250][134,301]" />
                  <node text="用户" bounds="[256,250][346,301]" />
                  <node text="商品" bounds="[412,250][502,301]" />
                  <node text="图片" bounds="[568,250][658,301]" />
                  <node text="综合" bounds="[67,371][145,428]" />
                  <node text="最新" bounds="[211,371][289,428]" />
                  <node text="苏州改善必看！半年去化神速的顶流红盘" bounds="[42,1195][505,1301]" />
                </hierarchy>
                """

        device = Device()

        self.assertEqual(interact_note._extract_search_results_header_keyword(device), "建发璟园")
        self.assertTrue(_search_results_match_keyword(device, "建发璟园"))

    def test_search_results_header_prefers_edit_text_over_loaded_top_content(self):
        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def window_size(self):
                return (1080, 2340)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="苏州新区保利琅悦" bounds="[150,72][640,112]" />
                  <node class="android.widget.EditText" text="建发璟园"
                        focused="false" bounds="[169,80][781,203]" />
                  <node text="搜索" bounds="[878,79][1035,203]" />
                  <node text="全部" bounds="[44,250][134,301]" />
                  <node text="用户" bounds="[256,250][346,301]" />
                </hierarchy>
                """

        self.assertEqual(
            interact_note._extract_search_results_header_keyword(Device()),
            "建发璟园",
        )

    def test_search_submit_button_click_uses_node_center(self):
        class Device:
            def __init__(self):
                self.clicks = []

            def window_size(self):
                return (1080, 2340)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="搜索" clickable="true" bounds="[878,79][1035,203]" />
                </hierarchy>
                """

            def click(self, x, y):
                self.clicks.append((x, y))

        device = Device()
        self.assertTrue(interact_note._click_top_right_keyword(device, "搜索"))
        self.assertEqual(device.clicks, [((878 + 1035) // 2, (79 + 203) // 2)])

    def test_open_search_input_from_results_accepts_wide_top_query_node(self):
        class Device:
            def __init__(self):
                self.clicks = []

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="中铁咏月台" clickable="true" bounds="[214,85][1187,175]" />
                  <node text="搜索" clickable="true" bounds="[1277,68][1440,191]" />
                  <node text="全部" bounds="[44,227][134,278]" />
                  <node text="用户" bounds="[256,227][346,278]" />
                </hierarchy>
                """

            def click(self, x, y):
                self.clicks.append((x, y))

        device = Device()
        with (
            mock.patch.object(interact_note, "_is_search_input_page", return_value=True),
            mock.patch.object(interact_note, "wait_until", side_effect=lambda predicate, timeout: predicate()),
        ):
            self.assertTrue(interact_note._open_search_input_from_results(device))

        self.assertEqual(device.clicks, [(700, 163)])

    def test_exhausted_main_search_query_is_restored_and_skipped(self):
        plan = interact_note.SearchKeywordPlan(query="建发璟园", mode="keyword")
        title_plan = interact_note.SearchKeywordPlan(
            query="什么样的产品能掀起塔尖抢藏热潮",
            mode="title_short",
            source_titles=("什么样的产品能掀起塔尖抢藏热潮",),
            source_spec_keys=("spec-a",),
        )
        plan_key = _search_plan_state_key(plan)
        flow = SimpleNamespace(
            target_processed_counts={},
            target_title_processed_counts={},
            target_spec_processed_counts={},
            processed_card_signatures=set(),
            rejected_card_signatures=set(),
            exhausted_search_query_keys={plan_key},
            config=SimpleNamespace(target_users=[], target_note_title_keywords=[]),
        )

        state = nurture_flow.export_interaction_flow_task_state(flow)
        restored = SimpleNamespace(
            config=SimpleNamespace(target_users=[], target_note_title_keywords=[]),
            target_processed_counts={},
            target_title_processed_counts={},
            target_spec_processed_counts={},
            processed_card_signatures=set(),
            rejected_card_signatures=set(),
        )
        nurture_flow.restore_interaction_flow_task_state(restored, state)

        self.assertIn(plan_key, restored.exhausted_search_query_keys)
        self.assertFalse(
            nurture_flow._search_plan_targets_remaining(
                restored,
                plan,
                remaining_titles={"什么样的产品能掀起塔尖抢藏热潮"},
                remaining_spec_keys={"spec-a"},
            )
        )
        self.assertTrue(
            nurture_flow._search_plan_targets_remaining(
                restored,
                title_plan,
                remaining_titles={"什么样的产品能掀起塔尖抢藏热潮"},
                remaining_spec_keys={"spec-a"},
            )
        )
        self.assertEqual(
            [
                item.mode
                for item in (plan, title_plan)
                if nurture_flow._search_plan_targets_remaining(
                    restored,
                    item,
                    remaining_titles={"什么样的产品能掀起塔尖抢藏热潮"},
                    remaining_spec_keys={"spec-a"},
                )
            ],
            ["title_short"],
        )

    def test_high_confidence_card_final_attempt_clicks_card_body(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="约292㎡户型天花板✨这才是理想生活",
            author="太仓大平层朱海燕",
            title_bounds=(20, 520, 300, 590),
            matched_target_user="太仓大平层朱海燕",
            matched_title_keyword="约292㎡户型天花板✨这才是理想生活",
            matched_target_spec_key="note-6a44e81a",
        )
        device = SimpleNamespace(click=mock.Mock(), window_size=lambda: (720, 2400))

        with (
            mock.patch.object(interact_note, "click_first_matching_node") as click_mock,
            mock.patch.object(interact_note.time, "sleep"),
            mock.patch.object(interact_note.random, "uniform", return_value=0.5),
            mock.patch.object(interact_note.random, "randint", return_value=0),
        ):
            tap = _tap_search_result_card_open_attempt(device, card, attempt=2)

        self.assertEqual(tap, (167, 525))
        device.click.assert_called_once_with(167, 525)
        click_mock.assert_not_called()

    def test_high_confidence_card_open_attempts_use_distinct_visual_title_and_body_regions(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="谁不爱！自带高阶会所的湖居洋房",
            author="建发云湖上邱阳",
            title_bounds=(20, 520, 300, 590),
            matched_target_user="建发云湖上邱阳",
            matched_title_keyword="自带高阶会所的湖居洋房",
            matched_target_spec_key="note-6a487a7e",
        )
        device = SimpleNamespace(click=mock.Mock(), window_size=lambda: (720, 1200))

        def midpoint(low, high):
            return int((low + high) / 2)

        with (
            mock.patch.object(interact_note, "click_first_matching_node") as click_mock,
            mock.patch.object(interact_note.time, "sleep"),
            mock.patch.object(interact_note.random, "uniform", return_value=0.5),
            mock.patch.object(interact_note.random, "randint", side_effect=midpoint),
        ):
            visual_tap = _tap_search_result_card_open_attempt(device, card, attempt=0)
            title_tap = _tap_search_result_card_open_attempt(device, card, attempt=1)
            body_tap = _tap_search_result_card_open_attempt(device, card, attempt=2)

        self.assertEqual(visual_tap, (165, 332))
        self.assertEqual(title_tap, (160, 555))
        self.assertEqual(body_tap, (167, 417))
        self.assertEqual(len({visual_tap, title_tap, body_tap}), 3)
        self.assertEqual(device.click.call_count, 3)
        click_mock.assert_not_called()

    def test_high_confidence_card_click_is_clamped_to_visible_card_area(self):
        card = SearchResultCard(
            bounds=(0, 100, 330, 610),
            title="狮山一线改善",
            author="建发朗云置业顾问陈剑",
            title_bounds=(20, 120, 300, 180),
            matched_target_user="建发朗云置业顾问陈剑",
            matched_title_keyword="狮山一线改善",
            matched_target_spec_key="note-6a44c61a",
        )
        device = SimpleNamespace(click=mock.Mock(), window_size=lambda: (720, 2400))

        with (
            mock.patch.object(interact_note.time, "sleep"),
            mock.patch.object(interact_note.random, "uniform", return_value=0.5),
            mock.patch.object(interact_note.random, "randint", return_value=0),
        ):
            tap = _tap_search_result_card_open_attempt(device, card, attempt=0)

        self.assertGreaterEqual(tap[1], int(2400 * 0.18))
        device.click.assert_called_once()

    def test_high_confidence_card_retries_after_profile_misclick(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="谁不爱！自带高阶会所的湖居洋房",
            author="建发云湖上邱阳",
            matched_target_user="建发云湖上邱阳",
            matched_title_keyword="自带高阶会所的湖居洋房",
            matched_target_spec_key="note-6a487a7e",
        )

        class Device:
            def __init__(self):
                self.presses = []

            def press(self, key):
                self.presses.append(key)

        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        device = Device()
        recorder = Recorder()
        attempts = []

        def tap_attempt(_device, _card, *, attempt, settle_range):
            attempts.append(attempt)
            return (120, 320)

        with (
            mock.patch.object(interact_note, "_tap_search_result_card_open_attempt", side_effect=tap_attempt),
            mock.patch.object(interact_note, "_wait_for_search_result_destination", side_effect=[True, True]),
            mock.patch.object(interact_note, "_is_any_profile_page", side_effect=[True, False, False]),
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False),
            mock.patch.object(interact_note, "_is_live_room_context", return_value=False),
            mock.patch.object(interact_note, "_extract_detail_author", return_value="建发云湖上邱阳"),
            mock.patch.object(interact_note, "_detect_detail_content_type", return_value="note"),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            result = _open_specific_search_result_card(
                device,
                card,
                target_users=["建发云湖上邱阳"],
                search_keyword="建发云湖上",
                recorder=recorder,
                rejected_card_signatures=set(),
            )

        self.assertTrue(result)
        self.assertEqual(attempts, [0, 1])
        self.assertEqual(device.presses, ["back"])
        self.assertIn("search_result_opened_profile_page", [action for action, _ in recorder.actions])

    def test_high_confidence_card_rejected_after_repeated_profile_misclicks(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="狮山一线改善",
            author="建发朗云置业顾问陈剑",
            matched_target_user="建发朗云置业顾问陈剑",
            matched_title_keyword="狮山一线改善",
            matched_target_spec_key="note-6a44c61a",
        )

        class Device:
            def __init__(self):
                self.presses = []

            def press(self, key):
                self.presses.append(key)

        device = Device()
        rejected = set()
        attempts = []

        def tap_attempt(_device, _card, *, attempt, settle_range):
            attempts.append(attempt)
            return (120, 320)

        with (
            mock.patch.object(interact_note, "_tap_search_result_card_open_attempt", side_effect=tap_attempt),
            mock.patch.object(interact_note, "_wait_for_search_result_destination", return_value=True),
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=True),
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            result = _open_specific_search_result_card(
                device,
                card,
                target_users=["建发朗云置业顾问陈剑"],
                search_keyword="建发朗云",
                rejected_card_signatures=rejected,
            )

        self.assertFalse(result)
        self.assertEqual(attempts, [0, 1, 2])
        self.assertEqual(device.presses, ["back", "back", "back"])
        self.assertIn(interact_note._build_card_signature(card), rejected)

    def test_priority_blogger_card_retries_after_profile_misclick(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="白名单笔记",
            author="白名单博主",
            matched_priority_blogger="白名单博主",
        )

        class Device:
            def __init__(self):
                self.presses = []

            def press(self, key):
                self.presses.append(key)

        device = Device()
        attempts = []

        def tap_attempt(_device, _card, *, attempt, settle_range):
            attempts.append(attempt)
            return (120, 320)

        with (
            mock.patch.object(interact_note, "_tap_search_result_card_open_attempt", side_effect=tap_attempt),
            mock.patch.object(interact_note, "_wait_for_search_result_destination", side_effect=[True, True]),
            mock.patch.object(interact_note, "_is_any_profile_page", side_effect=[True, False, False]),
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False),
            mock.patch.object(interact_note, "_is_live_room_context", return_value=False),
            mock.patch.object(interact_note, "_extract_detail_author", return_value="白名单博主"),
            mock.patch.object(interact_note, "_detect_detail_content_type", return_value="note"),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            result = _open_specific_search_result_card(
                device,
                card,
                priority_blogger_whitelist=["白名单博主"],
                rejected_card_signatures=set(),
            )

        self.assertTrue(result)
        self.assertEqual(result["priority_blogger"], "白名单博主")
        self.assertEqual(attempts, [0, 1])
        self.assertEqual(device.presses, ["back"])

    def test_priority_blogger_card_rejected_after_repeated_profile_misclicks(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="白名单笔记",
            author="白名单博主",
            matched_priority_blogger="白名单博主",
        )
        device = SimpleNamespace(press=mock.Mock())
        rejected = set()
        attempts = []

        def tap_attempt(_device, _card, *, attempt, settle_range):
            attempts.append(attempt)
            return (120, 320)

        with (
            mock.patch.object(interact_note, "_tap_search_result_card_open_attempt", side_effect=tap_attempt),
            mock.patch.object(interact_note, "_wait_for_search_result_destination", return_value=True),
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=True),
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            result = _open_specific_search_result_card(
                device,
                card,
                priority_blogger_whitelist=["白名单博主"],
                rejected_card_signatures=rejected,
            )

        self.assertFalse(result)
        self.assertEqual(attempts, [0, 1, 2])
        self.assertEqual(device.press.call_count, 3)
        self.assertIn(interact_note._build_card_signature(card), rejected)

    def test_high_confidence_card_without_destination_stays_retryable_for_outer_refresh(self):
        card = SearchResultCard(
            bounds=(0, 220, 330, 610),
            title="一湖三校两商圈！沙洲湖改善住区醇熟配套",
            author="云湖上顾阳",
            matched_target_user="云湖上顾阳",
            matched_title_keyword="一湖三校两商圈",
            matched_target_spec_key="note-a",
        )
        device = SimpleNamespace(press=mock.Mock())
        rejected = set()
        attempts = []

        def tap_attempt(_device, _card, *, attempt, settle_range):
            attempts.append(attempt)
            return (120, 320)

        with (
            mock.patch.object(
                interact_note,
                "_tap_search_result_card_open_attempt",
                side_effect=tap_attempt,
            ),
            mock.patch.object(
                interact_note,
                "_wait_for_search_result_destination",
                return_value=False,
            ),
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=False),
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False),
            mock.patch.object(interact_note.time, "sleep"),
        ):
            result = _open_specific_search_result_card(
                device,
                card,
                target_users=["云湖上顾阳"],
                search_keyword="建发云湖上",
                rejected_card_signatures=rejected,
            )

        self.assertFalse(result)
        self.assertEqual(attempts, [0, 1, 2])
        self.assertNotIn(interact_note._build_card_signature(card), rejected)

    def test_high_confidence_outer_open_failure_retries_once_then_rejects(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, *_args, **_kwargs):
                return None

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=[
                    {
                        "note_id": "note-a",
                        "keyword": "建发云湖上",
                        "target_users": ["云湖上顾阳"],
                        "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                    }
                ],
                search_max_scrolls=1,
            )
        )
        spec_key = flow.target_note_specs[0]["key"]
        flow.target_search_plans = [
            SearchKeywordPlan(
                query="一湖三校两商圈",
                mode="title_short",
                source_spec_keys=(spec_key,),
            )
        ]
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = "一湖三校两商圈"
        card = SearchResultCard(
            bounds=(80, 300, 680, 980),
            title="一湖三校两商圈！沙洲湖改善住区醇熟配套",
            author="云湖上顾阳",
            matched_target_user="云湖上顾阳",
            matched_title_keyword=flow.config.target_note_title_keywords[0],
            matched_target_spec_key=spec_key,
        )
        card_signature = interact_note._build_card_signature(card)

        def find_card(_search_attempt):
            return None if card_signature in flow.rejected_card_signatures else card

        flow._find_next_target_card = mock.Mock(side_effect=find_card)
        flow._open_specific_target_card_step = mock.Mock(return_value=False)
        flow._run_step = lambda _step, action, **_kwargs: action()
        monotonic_clock = [0.0]

        def next_monotonic():
            monotonic_clock[0] += 100.0
            return monotonic_clock[0]

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                return_value="reuse_search_results",
            ),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(
                nurture_flow,
                "_wait_for_initial_search_cards_settled",
                return_value=1,
            ),
            mock.patch.object(
                nurture_flow,
                "_reveal_top_clipped_target_card",
                return_value=False,
            ),
            mock.patch.object(nurture_flow, "_random_result_scroll"),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=next_monotonic),
        ):
            with self.assertRaisesRegex(RuntimeError, "未在搜索结果笔记流中命中"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=1,
                    min_dwell_seconds=4.0,
                    max_dwell_seconds=5.0,
                    min_note_swipes=0,
                    max_note_swipes=1,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        self.assertEqual(flow._open_specific_target_card_step.call_count, 2)
        self.assertEqual(flow.target_card_open_failure_counts[spec_key], 2)
        self.assertIn(card_signature, flow.rejected_card_signatures)
        failure_actions = [
            data
            for action, data in flow.recorder.actions
            if action == "target_card_open_failed"
        ]
        self.assertEqual(
            [data.get("retryable_target_card") for data in failure_actions],
            [True, False],
        )

    def test_unrecovered_search_context_stops_before_home_scan_or_title_fallback(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": ".index.v2.IndexActivityV2",
                }

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发璟园",
                target_users=["苏州璟园｜顾敏文"],
                target_note_specs=[
                    {
                        "note_id": "note-a",
                        "keyword": "建发璟园",
                        "target_users": ["苏州璟园｜顾敏文"],
                        "title": "姑苏传世院墅",
                    }
                ],
                search_max_scrolls=1,
            )
        )
        flow.target_search_plans = [
            SearchKeywordPlan(query="建发璟园", mode="keyword"),
            SearchKeywordPlan(
                query="姑苏传世院墅",
                mode="title_short",
                source_titles=("姑苏传世院墅",),
                source_spec_keys=(flow.target_note_specs[0]["key"],),
            ),
        ]
        flow.d = Device()
        flow.recorder = Recorder()
        flow.current_search_keyword = "建发璟园"
        flow._run_step = mock.Mock(return_value=False)
        flow._find_next_target_card = mock.Mock()

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                return_value="reuse_search_results",
            ) as activate_mock,
            mock.patch.object(
                nurture_flow,
                "_is_active_search_query_results_page",
                return_value=False,
            ),
            mock.patch.object(nurture_flow, "_is_any_profile_page", return_value=False),
            mock.patch.object(nurture_flow, "_is_note_detail_context", return_value=False),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=False),
        ):
            with self.assertRaisesRegex(RuntimeError, "搜索上下文恢复失败"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=1,
                    min_dwell_seconds=4.0,
                    max_dwell_seconds=5.0,
                    min_note_swipes=0,
                    max_note_swipes=1,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        activate_mock.assert_called_once()
        flow._find_next_target_card.assert_not_called()
        self.assertIn(
            "search_context_drift_unrecovered",
            [action for action, _data in flow.recorder.actions],
        )

    def test_return_to_search_results_disables_home_resubmit_for_target_flow(self):
        device = SimpleNamespace(press=mock.Mock())

        with (
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=False),
            mock.patch.object(interact_note, "_is_note_detail_context", return_value=False),
            mock.patch.object(interact_note, "_restore_xhs_from_external_context", return_value=False),
            mock.patch.object(interact_note, "_wait_for_stable_ui", return_value=True),
            mock.patch.object(interact_note, "handle_system_dialogs", return_value=None),
            mock.patch.object(interact_note, "_clear_transient_overlays", return_value=None),
            mock.patch.object(interact_note, "_is_home_feed_page", return_value=True),
            mock.patch.object(interact_note, "_submit_search") as submit_search,
        ):
            result = interact_note._return_to_search_results(
                device,
                "狮山一线改善",
                allow_home_recovery=False,
            )

        self.assertFalse(result)
        submit_search.assert_not_called()

    def test_target_note_interaction_key_prefers_note_spec_over_author(self):
        flow = SimpleNamespace(
            current_matched_target_spec_key="note-6a44e863",
            current_card_signature="same-author-card",
            current_target_user="太仓大平层朱海燕",
            current_detail_author="太仓大平层朱海燕",
        )

        self.assertEqual(
            _build_interaction_target_key(
                flow,
                target_user="太仓大平层朱海燕",
                card_signature="fallback-card",
                iteration_index=1,
            ),
            "note-6a44e863",
        )

    def test_opened_target_note_finishes_actions_after_deadline(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["苏州璟园｜张志国"],
                    target_note_title_keywords=[],
                    target_note_specs=None,
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                )
                self.d = Device()
                self.recorder = Recorder()
                self.target_search_plans = None
                self.target_processed_counts = {"苏州璟园｜张志国": 0}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = ""
                self.current_card_signature = ""
                self.stale_retry_count = 0
                self.steps = []

            def _all_search_requirements_completed(self):
                return self.target_processed_counts["苏州璟园｜张志国"] > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [
                    user
                    for user, count in self.target_processed_counts.items()
                    if count <= 0
                ]

            def _remaining_target_titles(self):
                return []

            def _remaining_target_spec_keys(self):
                return []

            def _find_next_target_card(self, search_attempt):
                if self.processed_card_signatures:
                    return None
                return SearchResultCard(
                    bounds=(80, 300, 680, 980),
                    title="塔尖挚爱的姑苏红盘，凭什么全网刷屏？",
                    author="苏州璟园｜张志国",
                    matched_target_user="苏州璟园｜张志国",
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_target_user = card.matched_target_user or card.author
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_card_signature = "card-zhang"
                return {
                    "detail_author": self.current_detail_author,
                    "content_type": self.current_content_type,
                    "matched_target_user": self.current_target_user,
                    "card_signature": self.current_card_signature,
                }

            def _like_note_step(self):
                return {"action_state": "activated"}

            def _collect_note_step(self):
                return {"action_state": "activated"}

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                self.steps.append(step)
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(step)
                return result

        flow = Flow()
        wall_clock = [100.0]
        open_target_card = flow._open_specific_target_card_step

        def open_then_reach_deadline(card, candidate_index):
            result = open_target_card(card, candidate_index)
            wall_clock[0] = 501.0
            return result

        flow._open_specific_target_card_step = open_then_reach_deadline
        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", return_value="reuse_search_results"),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_random_pause", return_value=0.05),
            mock.patch.object(
                nurture_flow,
                "_random_browse_note",
                return_value={"browse_seconds": 1.0, "scroll_count": 0, "planned_swipes": 0},
            ),
            mock.patch.object(
                nurture_flow.time,
                "time",
                side_effect=lambda: wall_clock[0],
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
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
                deadline_timestamp=500.0,
                stop_requested=lambda: wall_clock[0] >= 501.0,
            )

        self.assertTrue(result["completed_all_targets"])
        self.assertTrue(result["stop_requested"])
        self.assertIn("browse_note", flow.steps)
        self.assertIn("like_note", flow.steps)
        self.assertIn("collect_note", flow.steps)
        self.assertIn("return_to_search_results", flow.steps)
        self.assertIn(
            "deadline_reached_after_target_open_continue_actions",
            [action for action, _ in flow.recorder.actions],
        )

    def test_partial_action_failure_does_not_mark_target_note_processed(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        target_user = "云湖上顾阳"
        target_title = "一湖三校两商圈沙洲湖改善住区醇熟配套"
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=[target_user],
                target_note_title_keywords=[target_title],
                target_note_specs=[
                    {
                        "note_id": "note-partial",
                        "keyword": "建发云湖上",
                        "target_users": [target_user],
                        "title": target_title,
                    }
                ],
                allow_title_search_fallback=False,
                follow_author=False,
                browse_only=False,
                image_swipes=0,
            )
        )
        flow.d = Device()
        flow.recorder = Recorder()
        spec_key = flow.target_note_specs[0]["key"]
        card = SearchResultCard(
            bounds=(80, 300, 680, 980),
            title=target_title,
            author=target_user,
            matched_target_user=target_user,
            matched_title_keyword=target_title,
            matched_target_spec_key=spec_key,
        )
        flow._find_next_target_card = mock.Mock(return_value=card)

        def open_card(selected_card, _candidate_index):
            flow.current_target_user = selected_card.matched_target_user or selected_card.author
            flow.current_matched_title_keyword = selected_card.matched_title_keyword or ""
            flow.current_matched_target_spec_key = selected_card.matched_target_spec_key or ""
            flow.current_detail_author = selected_card.author
            flow.current_content_type = "note"
            flow.current_card_signature = "card-partial"
            return {
                "detail_author": flow.current_detail_author,
                "content_type": flow.current_content_type,
                "matched_target_user": flow.current_target_user,
                "matched_title_keyword": flow.current_matched_title_keyword,
                "matched_target_spec_key": flow.current_matched_target_spec_key,
                "card_signature": flow.current_card_signature,
            }

        flow._open_specific_target_card_step = open_card
        flow._like_note_step = mock.Mock(return_value={"action_state": "clicked_unverified"})
        flow._collect_note_step = mock.Mock(return_value={"action_state": "activated"})
        flow._return_to_search_results_step = mock.Mock(return_value={"recovery_method": "back"})
        flow._pick_next_comment_text = mock.Mock(return_value=None)
        flow._run_step = lambda _step, action, **_kwargs: action()

        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", return_value="reuse_search_results"),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_random_pause", return_value=0.05),
            mock.patch.object(
                nurture_flow,
                "_random_browse_note",
                return_value={"browse_seconds": 4.0, "scroll_count": 0, "planned_swipes": 0},
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=4.0,
                max_dwell_seconds=4.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=True,
                collect=True,
                allow_comment=False,
            )

        actions = [action for action, _ in flow.recorder.actions]
        self.assertIn("target_note_partial_action_failed", actions)
        self.assertNotIn("target_note_processed", actions)
        self.assertEqual(result["processed_notes"], 0)
        self.assertEqual(flow.target_processed_counts[target_user], 0)
        self.assertEqual(flow.target_title_processed_counts[target_title], 0)
        self.assertEqual(flow.target_spec_processed_counts[spec_key], 0)
        self.assertEqual(result["partial_action_failed_target_spec_keys"], [spec_key])
        self.assertNotIn("card-partial", flow.processed_card_signatures)
        self.assertIn("card-partial", flow.rejected_card_signatures)

    def test_action_confirmation_only_requires_enabled_supported_actions(self):
        failed = {"action_state": "clicked_unverified"}
        skipped = {"action_state": "skipped"}
        confirmed = {"action_state": "activated"}

        self.assertTrue(
            nurture_flow._required_note_actions_confirmed(
                should_like=False,
                should_collect=False,
                action_supported_content=True,
                like_result=skipped,
                collect_result=skipped,
            )
        )
        self.assertTrue(
            nurture_flow._required_note_actions_confirmed(
                should_like=True,
                should_collect=False,
                action_supported_content=True,
                like_result=confirmed,
                collect_result=failed,
            )
        )
        self.assertFalse(
            nurture_flow._required_note_actions_confirmed(
                should_like=True,
                should_collect=False,
                action_supported_content=True,
                like_result=failed,
                collect_result=confirmed,
            )
        )
        self.assertTrue(
            nurture_flow._required_note_actions_confirmed(
                should_like=True,
                should_collect=True,
                action_supported_content=False,
                like_result=skipped,
                collect_result=skipped,
            )
        )

    def test_partial_spec_remains_eligible_for_full_title_query(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发璟园",
                target_note_specs=[
                    {
                        "note_id": "note-partial-title",
                        "keyword": "建发璟园",
                        "target_users": ["苏州璟园吴月妍"],
                        "title": "姑苏院墅生活留给理想的从容尺度",
                    }
                ],
            )
        )
        spec_key = flow.target_note_specs[0]["key"]
        flow.partial_action_failed_target_spec_keys.add(spec_key)
        plan = SearchKeywordPlan(
            query="姑苏院墅生活留给理想的从容尺度",
            mode="title_long",
            source_titles=("姑苏院墅生活",),
            source_spec_keys=(spec_key,),
        )
        remaining_spec_keys = set(flow._remaining_target_spec_keys())

        self.assertTrue(
            nurture_flow._search_plan_targets_remaining(
                flow,
                plan,
                remaining_titles={"姑苏院墅生活"},
                remaining_spec_keys=remaining_spec_keys,
            )
        )
        self.assertTrue(
            flow._search_plan_targets_remaining(
                plan,
                remaining_titles={"姑苏院墅生活"},
                remaining_spec_keys=remaining_spec_keys,
            )
        )

        flow.exhausted_search_query_keys = {_search_plan_state_key(plan)}
        self.assertFalse(
            nurture_flow._search_plan_targets_remaining(
                flow,
                plan,
                remaining_titles={"姑苏院墅生活"},
                remaining_spec_keys=remaining_spec_keys,
            )
        )

    def test_title_search_advances_after_one_target_hit(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发云湖上",
                    target_users=["云湖上薛万梅（洋房加推）", "建发云湖上邱阳"],
                    target_note_title_keywords=["沙洲湖园林洋房", "自带高阶会所的湖居洋房"],
                    target_note_specs=(
                        {"key": "spec-xue"},
                        {"key": "spec-qiu"},
                    ),
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_note_specs = self.config.target_note_specs
                self.d = Device()
                self.recorder = Recorder()
                self.target_search_plans = [
                    SearchKeywordPlan(
                        query="沙洲湖园林洋房",
                        mode="title_short",
                        source_titles=("沙洲湖园林洋房",),
                        source_spec_keys=("spec-xue",),
                    ),
                    SearchKeywordPlan(
                        query="自带高阶会所的湖居洋房",
                        mode="title_short",
                        source_titles=("自带高阶会所的湖居洋房",),
                        source_spec_keys=("spec-qiu",),
                    ),
                ]
                self.target_processed_counts = {
                    "云湖上薛万梅（洋房加推）": 0,
                    "建发云湖上邱阳": 0,
                }
                self.target_title_processed_counts = {
                    "沙洲湖园林洋房": 0,
                    "自带高阶会所的湖居洋房": 0,
                }
                self.target_spec_processed_counts = {
                    "spec-xue": 0,
                    "spec-qiu": 0,
                }
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.current_search_plan_source_titles = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = ""
                self.current_card_signature = ""

            def _all_search_requirements_completed(self):
                return self._all_search_expansion_targets_completed()

            def _all_search_expansion_targets_completed(self):
                return all(count > 0 for count in self.target_spec_processed_counts.values())

            def _remaining_target_users(self):
                return [
                    user
                    for user, count in self.target_processed_counts.items()
                    if count <= 0
                ]

            def _remaining_target_titles(self):
                return [
                    title
                    for title, count in self.target_title_processed_counts.items()
                    if count <= 0
                ]

            def _remaining_target_spec_keys(self):
                return [
                    key
                    for key, count in self.target_spec_processed_counts.items()
                    if count <= 0
                ]

            def _find_next_target_card(self, search_attempt):
                if "card-xue" not in self.processed_card_signatures:
                    return SearchResultCard(
                        bounds=(80, 300, 680, 980),
                        title="惊叹！沙洲湖园林洋房，地段产品双在线",
                        author="云湖上薛万梅（洋房加推）",
                        matched_target_user="云湖上薛万梅（洋房加推）",
                        matched_title_keyword="沙洲湖园林洋房",
                        matched_target_spec_key="spec-xue",
                    )
                if "card-qiu" not in self.processed_card_signatures:
                    return SearchResultCard(
                        bounds=(80, 1000, 680, 1680),
                        title="谁不爱！自带高阶会所的湖居洋房",
                        author="建发云湖上邱阳",
                        matched_target_user="建发云湖上邱阳",
                        matched_title_keyword="自带高阶会所的湖居洋房",
                        matched_target_spec_key="spec-qiu",
                    )
                return None

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_card_signature = (
                    "card-xue"
                    if self.current_matched_target_spec_key == "spec-xue"
                    else "card-qiu"
                )
                return {
                    "detail_author": self.current_detail_author,
                    "content_type": self.current_content_type,
                    "matched_target_user": self.current_target_user,
                    "matched_title_keyword": self.current_matched_title_keyword,
                    "matched_target_spec_key": self.current_matched_target_spec_key,
                    "card_signature": self.current_card_signature,
                }

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(step)
                return result

        flow = Flow()
        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", return_value="reuse_search_results"),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_random_pause", return_value=0.05),
            mock.patch.object(
                nurture_flow,
                "_random_browse_note",
                return_value={"browse_seconds": 1.0, "scroll_count": 0, "planned_swipes": 0},
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=2,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
                allow_comment=False,
            )

        actions = [action for action, _ in flow.recorder.actions]
        self.assertTrue(result["completed_all_targets"])
        self.assertEqual(flow.target_spec_processed_counts["spec-xue"], 1)
        self.assertEqual(flow.target_spec_processed_counts["spec-qiu"], 1)
        self.assertIn("advance_to_next_search_query_after_title_hit", actions)
        self.assertNotIn("continue_current_search_query_after_title_hit", actions)

    def test_short_title_submit_failure_is_scoped_and_long_title_success_clears_it(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, *_args, **_kwargs):
                return None

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

        title_a = "一湖三校两商圈！沙洲湖改善住区醇熟配套"
        title_b = "谁不爱！自带高阶会所的湖居洋房"

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发云湖上",
                    target_users=["云湖上顾阳", "建发云湖上邱阳"],
                    target_note_title_keywords=[title_a, title_b],
                    target_note_specs=[{"key": "spec-a"}, {"key": "spec-b"}],
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    comment_pool=[],
                )
                self.target_note_specs = self.config.target_note_specs
                self.target_search_plans = [
                    SearchKeywordPlan(
                        query="沙洲湖改善住区",
                        mode="title_short",
                        source_titles=(title_a,),
                        source_spec_keys=("spec-a",),
                    ),
                    SearchKeywordPlan(
                        query="自带高阶会所的湖居洋房",
                        mode="title_short",
                        source_titles=(title_b,),
                        source_spec_keys=("spec-b",),
                    ),
                    SearchKeywordPlan(
                        query=title_a,
                        mode="title_long",
                        source_titles=(title_a,),
                        source_spec_keys=("spec-a",),
                    ),
                ]
                self.d = Device()
                self.recorder = Recorder()
                self.target_processed_counts = {
                    "云湖上顾阳": 0,
                    "建发云湖上邱阳": 0,
                }
                self.target_title_processed_counts = {title_a: 0, title_b: 0}
                self.target_spec_processed_counts = {"spec-a": 0, "spec-b": 0}
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.exhausted_search_query_keys = set()
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_search_plan_source_titles = ()
                self.current_search_plan_source_spec_keys = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""

            def _all_search_requirements_completed(self):
                return all(value > 0 for value in self.target_spec_processed_counts.values())

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return [
                    user
                    for user, count in self.target_processed_counts.items()
                    if count <= 0
                ]

            def _remaining_target_titles(self):
                return [
                    title
                    for title, count in self.target_title_processed_counts.items()
                    if count <= 0
                ]

            def _remaining_target_spec_keys(self):
                return [
                    key
                    for key, count in self.target_spec_processed_counts.items()
                    if count <= 0
                ]

            def _find_next_target_card(self, _search_attempt):
                if (
                    self.current_search_keyword == "自带高阶会所的湖居洋房"
                    and self.target_spec_processed_counts["spec-b"] <= 0
                ):
                    return SearchResultCard(
                        bounds=(80, 300, 680, 980),
                        title=title_b,
                        author="建发云湖上邱阳",
                        matched_target_user="建发云湖上邱阳",
                        matched_title_keyword=title_b,
                        matched_target_spec_key="spec-b",
                    )
                if (
                    self.current_search_keyword == title_a
                    and self.target_spec_processed_counts["spec-a"] <= 0
                ):
                    return SearchResultCard(
                        bounds=(80, 300, 680, 980),
                        title=title_a,
                        author="云湖上顾阳",
                        matched_target_user="云湖上顾阳",
                        matched_title_keyword=title_a,
                        matched_target_spec_key="spec-a",
                    )
                return None

            def _open_specific_target_card_step(self, card, _candidate_index):
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_card_signature = f"card-{self.current_matched_target_spec_key}"
                return {
                    "detail_author": self.current_detail_author,
                    "content_type": self.current_content_type,
                }

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, _step, action, raise_on_false=True, **_context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(_step)
                return result

        flow = Flow()
        activated_queries = []

        def activate(_flow, *, keyword, **_kwargs):
            activated_queries.append(keyword)
            if keyword == "沙洲湖改善住区":
                return "search_submit_failed"
            _flow.current_search_keyword = keyword
            return "reuse_search_results"

        with (
            mock.patch.object(
                nurture_flow,
                "activate_interaction_search_task",
                side_effect=activate,
            ),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_random_pause", return_value=0.05),
            mock.patch.object(
                nurture_flow,
                "_random_browse_note",
                return_value={"browse_seconds": 4.0, "scroll_count": 0, "planned_swipes": 0},
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=1,
                min_dwell_seconds=4.0,
                max_dwell_seconds=5.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
                allow_comment=False,
            )

        self.assertTrue(result["completed_all_targets"])
        self.assertEqual(
            activated_queries,
            ["沙洲湖改善住区", "自带高阶会所的湖居洋房", title_a],
        )
        failure_actions = [
            data
            for action, data in flow.recorder.actions
            if action == "target_search_plan_runtime_failed"
        ]
        self.assertEqual(len(failure_actions), 1)
        self.assertEqual(failure_actions[0]["source_spec_keys"], ["spec-a"])
        self.assertEqual(failure_actions[0]["source_titles"], [title_a])
        self.assertEqual(flow.target_spec_processed_counts, {"spec-a": 1, "spec-b": 1})
        self.assertEqual(flow.runtime_failed_target_spec_keys, set())
        self.assertEqual(flow.runtime_failed_target_titles, set())

    def test_last_title_search_exhausts_instead_of_retrying_same_query(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def __init__(self):
                self.swipes = []

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

            def swipe(self, start_x, start_y, end_x, end_y, duration):
                self.swipes.append((start_x, start_y, end_x, end_y, duration))

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发璟园",
                    target_users=["建发璟园-龚巍巍"],
                    target_note_title_keywords=["万象天地旁这才是顶级豪宅配置"],
                    target_note_specs=({"key": "spec-wxy"},),
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_note_specs = self.config.target_note_specs
                self.d = Device()
                self.recorder = Recorder()
                self.target_search_plans = [
                    SearchKeywordPlan(
                        query="万象天地旁这才是顶级豪宅配置",
                        mode="title_long",
                        source_spec_keys=("spec-wxy",),
                    )
                ]
                self.target_processed_counts = {"建发璟园-龚巍巍": 0}
                self.target_title_processed_counts = {"万象天地旁这才是顶级豪宅配置": 0}
                self.target_spec_processed_counts = {"spec-wxy": 0}
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.current_search_plan_source_titles = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = ""
                self.current_card_signature = ""
                self.stale_retry_count = 0

            def _all_search_requirements_completed(self):
                return False

            def _all_search_expansion_targets_completed(self):
                return False

            def _remaining_target_users(self):
                return ["建发璟园-龚巍巍"]

            def _remaining_target_titles(self):
                return ["万象天地旁这才是顶级豪宅配置"]

            def _remaining_target_spec_keys(self):
                return ["spec-wxy"]

            def _find_next_target_card(self, search_attempt):
                return None

            def _resubmit_search_step(self, search_keyword, **kwargs):
                self.stale_retry_count += 1
                return False

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(step)
                return result

        flow = Flow()
        monotonic_values = iter([0.0, 1.0, 11.0])
        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", return_value="reuse_search_results"),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_wait_for_initial_search_cards_settled", return_value=0) as wait_mock,
            mock.patch.object(nurture_flow, "_visible_search_cards_signature", return_value="old-results"),
            mock.patch.object(nurture_flow, "_reveal_top_clipped_target_card", return_value=False),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=lambda: next(monotonic_values, 19.0)),
        ):
            with self.assertRaisesRegex(RuntimeError, "未在搜索结果笔记流中命中目标作者笔记"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=60,
                    min_dwell_seconds=1.0,
                    max_dwell_seconds=1.0,
                    min_note_swipes=0,
                    max_note_swipes=0,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        actions = [action for action, _ in flow.recorder.actions]
        self.assertIn("search_query_exhausted", actions)
        self.assertIn("search_results_scroll", actions)
        self.assertEqual(len(flow.d.swipes), 3)
        self.assertEqual(flow.stale_retry_count, 0)
        wait_kwargs = wait_mock.call_args.kwargs
        self.assertFalse(wait_kwargs["require_expected_match"])
        self.assertIn("万象天地旁这才是顶级豪宅配置", wait_kwargs["expected_texts"])
        exhausted_payload = dict(flow.recorder.actions[actions.index("search_query_exhausted")][1])
        self.assertEqual(exhausted_payload.get("search_scrolls"), 3)
        self.assertEqual(
            exhausted_payload.get("reason"),
            "finite_scan_progress_exhausted",
        )

    def test_stale_title_first_screen_scrolls_instead_of_resubmitting_before_opening_target(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((f"skip:{step}", {"reason": reason, **data}))

        class Device:
            def __init__(self):
                self.swipe_count = 0

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

            def swipe(self, *_args):
                self.swipe_count += 1

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发太仓朗月",
                    target_users=["太仓建发·朗月名筑"],
                    target_note_title_keywords=["今年买今年住太仓实景现房来了"],
                    target_note_specs=({"key": "spec-live"},),
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_note_specs = self.config.target_note_specs
                self.d = Device()
                self.recorder = Recorder()
                self.target_search_plans = [
                    SearchKeywordPlan(
                        query="今年买今年住太仓实景现房来了",
                        mode="title_long",
                        source_spec_keys=("spec-live",),
                    )
                ]
                self.target_processed_counts = {"太仓建发·朗月名筑": 0}
                self.target_title_processed_counts = {"今年买今年住太仓实景现房来了": 0}
                self.target_spec_processed_counts = {"spec-live": 0}
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.current_search_plan_source_titles = ()
                self.current_search_plan_source_spec_keys = ()
                self.current_search_keyword = "今年买今年住太仓实景现房来了"
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = ""
                self.current_card_signature = ""
                self.resubmit_count = 0
                self.steps = []

            def _all_search_requirements_completed(self):
                return self.target_spec_processed_counts["spec-live"] > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return ["太仓建发·朗月名筑"] if self.target_processed_counts["太仓建发·朗月名筑"] <= 0 else []

            def _remaining_target_titles(self):
                return (
                    ["今年买今年住太仓实景现房来了"]
                    if self.target_title_processed_counts["今年买今年住太仓实景现房来了"] <= 0
                    else []
                )

            def _remaining_target_spec_keys(self):
                return ["spec-live"] if self.target_spec_processed_counts["spec-live"] <= 0 else []

            def _find_next_target_card(self, search_attempt):
                if self.d.swipe_count <= 0:
                    return None
                return SearchResultCard(
                    bounds=(80, 300, 680, 980),
                    title="今年买今年住，太仓实景现房来了",
                    author="太仓建发·朗月名筑",
                    matched_target_user="太仓建发·朗月名筑",
                    matched_title_keyword="今年买今年住太仓实景现房来了",
                    matched_target_spec_key="spec-live",
                )

            def _resubmit_search_step(self, search_keyword, **kwargs):
                self.resubmit_count += 1
                return {"search_keyword": search_keyword}

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_card_signature = "card-live"
                return {
                    "detail_author": self.current_detail_author,
                    "content_type": self.current_content_type,
                    "matched_target_user": self.current_target_user,
                    "matched_title_keyword": self.current_matched_title_keyword,
                    "matched_target_spec_key": self.current_matched_target_spec_key,
                    "card_signature": self.current_card_signature,
                }

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                self.steps.append(step)
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(step)
                return result

        flow = Flow()
        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", return_value="reuse_search_results"),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_wait_for_initial_search_cards_settled", return_value=0),
            mock.patch.object(nurture_flow, "_visible_search_cards_signature", return_value="old-results"),
            mock.patch.object(nurture_flow, "_reveal_top_clipped_target_card", return_value=False),
            mock.patch.object(nurture_flow, "_random_pause", return_value=0.05),
            mock.patch.object(
                nurture_flow,
                "_random_browse_note",
                return_value={"browse_seconds": 1.0, "scroll_count": 0, "planned_swipes": 0},
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=60,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
                allow_comment=False,
            )

        actions = [action for action, _ in flow.recorder.actions]
        self.assertTrue(result["completed_all_targets"])
        self.assertNotIn("search_initial_stale_results_resubmitted", actions)
        self.assertEqual(flow.resubmit_count, 0)
        self.assertIn("open_search_result_note", flow.steps)
        self.assertIn("search_results_scroll", actions)
        self.assertEqual(flow.d.swipe_count, 1)

    def test_search_result_scroll_uses_stable_subscreen_distance_without_pause(self):
        swipes = []

        class Device:
            def window_size(self):
                return (1440, 3120)

            def swipe(self, start_x, start_y, end_x, end_y, duration):
                swipes.append((start_x, start_y, end_x, end_y, duration))

        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        flow = SimpleNamespace(
            config=SimpleNamespace(search_scroll_speed_factor=2.2),
            d=Device(),
            recorder=Recorder(),
        )

        with mock.patch.object(nurture_flow.time, "sleep", side_effect=AssertionError("scroll should not add pause")):
            for index in range(8):
                _random_result_scroll(flow, index=index + 1, search_keyword="建发璟园")

        distances = [start_y - end_y for _, start_y, _, end_y, _ in swipes]
        self.assertTrue(all(620 <= distance <= 720 for distance in distances))
        self.assertNotIn("search_results_scroll_pause", [action for action, _ in flow.recorder.actions])

    def test_current_title_first_screen_top_clipped_reveals_before_scroll(self):
        specs = _normalize_target_note_specs([
            {
                "keyword": "建发云湖上",
                "note_id": "note-a",
                "target_users": ["云湖上顾阳"],
                "note_title_keywords": ["一湖三校两商圈，沙洲湖改善住区醇熟配套"],
            }
        ])
        spec_key = specs[0]["key"]
        title = "一湖三校两商圈，沙洲湖改善住区醇熟配套"

        class Device:
            def window_size(self):
                return (1440, 3120)

        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def skip_step(self, step, reason, **data):
                self.actions.append((step, {"reason": reason, **data}))

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发云湖上",
                    target_users=["云湖上顾阳"],
                    target_note_title_keywords=[title],
                    target_note_specs=specs,
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    comment_pool=[],
                )
                self.target_note_specs = specs
                self.d = Device()
                self.recorder = Recorder()
                self.target_search_plans = [
                    SearchKeywordPlan(query=title, mode="title_long", source_spec_keys=(spec_key,))
                ]
                self.target_processed_counts = {"云湖上顾阳": 0}
                self.target_title_processed_counts = {title: 0}
                self.target_spec_processed_counts = {spec_key: 0}
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.exhausted_search_query_keys = set()
                self.comments_sent_count = 0
                self.current_search_keyword = title
                self.current_search_plan_source_titles = ()
                self.current_search_plan_source_spec_keys = ()
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.current_detail_author = ""
                self.current_content_type = ""
                self.current_card_signature = ""
                self.revealed = False

            def _all_search_requirements_completed(self):
                return self.target_spec_processed_counts[spec_key] > 0

            def _all_search_expansion_targets_completed(self):
                return self._all_search_requirements_completed()

            def _remaining_target_users(self):
                return ["云湖上顾阳"] if self.target_processed_counts["云湖上顾阳"] <= 0 else []

            def _remaining_target_titles(self):
                return [title] if self.target_title_processed_counts[title] <= 0 else []

            def _remaining_target_spec_keys(self):
                return [spec_key] if self.target_spec_processed_counts[spec_key] <= 0 else []

            def _find_next_target_card(self, search_attempt):
                if not self.revealed:
                    return None
                return SearchResultCard(
                    bounds=(80, 300, 680, 980),
                    title=title,
                    author="云湖上顾阳",
                    matched_target_user="云湖上顾阳",
                    matched_title_keyword=title,
                    matched_target_spec_key=spec_key,
                )

            def _open_specific_target_card_step(self, card, candidate_index):
                self.current_target_user = card.matched_target_user or card.author
                self.current_matched_title_keyword = card.matched_title_keyword or ""
                self.current_matched_target_spec_key = card.matched_target_spec_key or ""
                self.current_detail_author = card.author
                self.current_content_type = "note"
                self.current_card_signature = "card-a"
                return {
                    "detail_author": self.current_detail_author,
                    "content_type": self.current_content_type,
                    "matched_target_user": self.current_target_user,
                    "matched_title_keyword": self.current_matched_title_keyword,
                    "matched_target_spec_key": self.current_matched_target_spec_key,
                    "card_signature": self.current_card_signature,
                }

            def _return_to_search_results_step(self):
                return {"recovery_method": "back"}

            def _pick_next_comment_text(self):
                return None

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(step)
                return result

        flow = Flow()

        def reveal_top_card(*_args, **_kwargs):
            flow.revealed = True
            return True

        with (
            mock.patch.object(nurture_flow, "activate_interaction_search_task", return_value="reuse_search_results"),
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=True),
            mock.patch.object(nurture_flow, "_wait_for_initial_search_cards_settled", return_value=2),
            mock.patch.object(nurture_flow, "_reveal_top_clipped_target_card", side_effect=reveal_top_card),
            mock.patch.object(nurture_flow, "_random_result_scroll", side_effect=AssertionError("should reveal before scrolling")),
            mock.patch.object(nurture_flow, "_random_pause", return_value=0.05),
            mock.patch.object(
                nurture_flow,
                "_random_browse_note",
                return_value={"browse_seconds": 1.0, "scroll_count": 0, "planned_swipes": 0},
            ),
        ):
            result = nurture_flow.run_probe_style_iteration(
                flow,
                iteration_index=1,
                target_notes_per_user=1,
                search_max_scrolls=60,
                min_dwell_seconds=1.0,
                max_dwell_seconds=1.0,
                min_note_swipes=0,
                max_note_swipes=0,
                like=False,
                collect=False,
                allow_comment=False,
            )

        actions = [action for action, _ in flow.recorder.actions]
        reveal_actions = [data for action, data in flow.recorder.actions if action == "search_top_clipped_target_revealed"]
        self.assertTrue(result["completed_all_targets"])
        self.assertIn("search_top_clipped_target_revealed", actions)
        self.assertEqual(reveal_actions[0]["reason"], "title_first_screen_no_card")

    def test_direct_target_search_scroll_uses_same_short_distance_without_pause(self):
        swipes = []

        class Device:
            def window_size(self):
                return (1440, 3120)

            def swipe(self, start_x, start_y, end_x, end_y, duration):
                swipes.append((start_x, start_y, end_x, end_y, duration))

        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        recorder = Recorder()
        with mock.patch.object(interact_note.time, "sleep", side_effect=AssertionError("scroll should not add pause")):
            for index in range(8):
                _short_search_result_scroll(
                    Device(),
                    index=index + 1,
                    search_keyword="建发璟园",
                    recorder=recorder,
                    speed_factor=2.2,
                )

        distances = [start_y - end_y for _, start_y, _, end_y, _ in swipes]
        self.assertTrue(all(620 <= distance <= 720 for distance in distances))
        self.assertEqual([action for action, _ in recorder.actions], ["search_results_scroll"] * 8)

    def test_search_results_match_keyword_requires_header_keyword(self):
        class Device:
            def __init__(self, header_keyword):
                self.header_keyword = header_keyword

            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

            def __call__(self, **_kwargs):
                return []

            def dump_hierarchy(self):
                return f"""
                <hierarchy>
                  <node text="" content-desc="微博通知：" bounds="[141,11][203,57]" />
                  <node text="返回" bounds="[0,60][100,150]" clickable="true" />
                  <node text="{self.header_keyword}" bounds="[130,60][820,150]" clickable="true" />
                  <node text="搜索" bounds="[1260,60][1420,150]" clickable="true" />
                  <node text="全部" bounds="[0,170][140,250]" />
                  <node text="用户" bounds="[180,170][320,250]" />
                  <node text="建发云湖上邱阳 自带高阶会所的湖居洋房" bounds="[30,520][690,700]" />
                </hierarchy>
                """

        self.assertFalse(_search_results_match_keyword(Device("建发璟院小区"), "建发云湖上"))
        self.assertFalse(_search_results_match_keyword(Device("建发云湖上新房"), "建发云湖上"))
        self.assertTrue(_search_results_match_keyword(Device("搜索, 建发云湖上"), "建发云湖上"))
        self.assertTrue(_search_results_match_keyword(Device("建发云湖上"), "建发云湖上"))
        self.assertTrue(_search_results_match_keyword(Device("搜索, 建发璟园示范区开放倒计时.."), "建发璟园示范区开放倒计时🫵"))

    def test_focused_edittext_with_latest_tabs_is_input_not_results(self):
        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node class="android.widget.EditText" text="檀府163㎡庭院露台双享"
                        focused="true" visible-to-user="true" bounds="[160,70][1180,180]" />
                  <node text="搜索" bounds="[1260,60][1420,180]" />
                  <node text="全部" bounds="[0,210][140,280]" />
                  <node text="用户" bounds="[180,210][320,280]" />
                  <node text="最新" bounds="[360,210][500,280]" />
                  <node text="建发檀府旧结果" bounds="[30,520][690,700]" />
                </hierarchy>
                """

        device = Device()
        xml_text = device.dump_hierarchy()
        self.assertTrue(
            interact_note._is_search_input_page(
                device,
                xml_text=xml_text,
                edit_text_count=1,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )
        self.assertFalse(
            interact_note._is_search_results_page(
                device,
                xml_text=xml_text,
                edit_text_count=1,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )
        self.assertFalse(
            _search_results_match_keyword(
                device,
                "檀府163㎡庭院露台双享",
                xml_text=xml_text,
                edit_text_count=1,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )
        self.assertTrue(
            interact_note._search_results_match_keyword_after_submit(
                device,
                "檀府163㎡庭院露台双享",
                xml_text=xml_text,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )

    def test_post_submit_focused_result_rejects_suggestions_and_wrong_header(self):
        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return "<hierarchy />"

        device = Device()
        suggestion_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="檀府163㎡庭院露台双享"
                focused="true" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="猜你想搜" bounds="[20,210][300,280]" />
          <node text="综合" bounds="[0,310][140,380]" />
          <node text="笔记" bounds="[180,310][320,380]" />
        </hierarchy>
        """
        wrong_header_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="建发檀府"
                focused="true" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="综合" bounds="[0,210][140,280]" />
          <node text="笔记" bounds="[180,210][320,280]" />
        </hierarchy>
        """

        self.assertFalse(
            interact_note._search_results_match_keyword_after_submit(
                device,
                "檀府163㎡庭院露台双享",
                xml_text=suggestion_xml,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )
        self.assertFalse(
            interact_note._search_results_match_keyword_after_submit(
                device,
                "檀府163㎡庭院露台双享",
                xml_text=wrong_header_xml,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )

    def test_active_focused_exact_result_requires_context_stabilization(self):
        class Device:
            def app_current(self):
                return {"activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                return "<hierarchy />"

        device = Device()
        with (
            mock.patch.object(nurture_flow, "_is_search_results_page", return_value=False),
            mock.patch.object(nurture_flow, "_safe_edit_text_count", return_value=1),
            mock.patch.object(
                nurture_flow,
                "_search_results_match_keyword_after_submit",
                return_value=True,
            ) as focused_match_mock,
        ):
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    device,
                    search_keyword="檀府163㎡庭院露台双享",
                    search_query_mode="title_short",
                )
            )
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    device,
                    search_keyword="建发檀府",
                    search_query_mode="keyword",
                )
            )

        focused_match_mock.assert_not_called()

    def test_active_search_query_check_uses_one_success_snapshot_and_one_failed_debounce(self):
        exact_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="建发檀府"
                focused="false" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="全部" bounds="[0,210][140,280]" />
          <node text="用户" bounds="[180,210][320,280]" />
          <node text="最新" bounds="[360,210][500,280]" />
        </hierarchy>
        """

        class Device:
            def __init__(self, xml_text):
                self.xml_text = xml_text
                self.dump_count = 0

            def app_current(self):
                return {"activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                self.dump_count += 1
                return self.xml_text

            def window_size(self):
                return (1440, 3120)

        exact = Device(exact_xml)
        wrong = Device(exact_xml.replace("建发檀府", "建发云湖上"))
        with mock.patch.object(nurture_flow, "_safe_edit_text_count", return_value=0):
            self.assertTrue(
                nurture_flow._is_active_search_query_results_page(
                    exact,
                    search_keyword="建发檀府",
                    search_query_mode="keyword",
                )
            )
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    wrong,
                    search_keyword="建发檀府",
                    search_query_mode="keyword",
                )
            )

        self.assertEqual(exact.dump_count, 1)
        self.assertEqual(wrong.dump_count, 2)

    def test_active_search_query_check_accepts_second_stable_snapshot(self):
        transient_xml = "<hierarchy><node text=\"加载中\" /></hierarchy>"
        exact_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="建发璟园"
                focused="false" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="全部" bounds="[0,210][140,280]" />
          <node text="用户" bounds="[180,210][320,280]" />
          <node text="最新" bounds="[360,210][500,280]" />
        </hierarchy>
        """

        class Device:
            def __init__(self):
                self.hierarchies = [transient_xml, exact_xml]
                self.dump_count = 0

            def app_current(self):
                return {"activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                value = self.hierarchies[min(self.dump_count, len(self.hierarchies) - 1)]
                self.dump_count += 1
                return value

            def window_size(self):
                return (1440, 3120)

        device = Device()
        with (
            mock.patch.object(nurture_flow, "_safe_edit_text_count", return_value=0),
            mock.patch.object(nurture_flow.time, "sleep"),
        ):
            self.assertTrue(
                nurture_flow._is_active_search_query_results_page(
                    device,
                    search_keyword="建发璟园",
                    search_query_mode="keyword",
                )
            )

        self.assertEqual(device.dump_count, 2)

    def test_active_query_accepts_only_empty_collapsed_header_in_verified_epoch(self):
        collapsed_xml = """
        <hierarchy>
          <node text="笔记" bounds="[0,210][140,280]" />
          <node text="最新" bounds="[180,210][320,280]" />
          <node text="云湖上薛万梅 沙洲湖园林洋房" bounds="[30,520][690,760]" />
        </hierarchy>
        """

        class Device:
            def __init__(self, xml_text):
                self.xml_text = xml_text

            def app_current(self):
                return {"activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                return self.xml_text

            def window_size(self):
                return (1440, 3120)

        collapsed = Device(collapsed_xml)
        with mock.patch.object(nurture_flow, "_safe_edit_text_count", return_value=0):
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    collapsed,
                    search_keyword="建发云湖上",
                    search_query_mode="keyword",
                )
            )
            self.assertTrue(
                nurture_flow._is_active_search_query_results_page(
                    collapsed,
                    search_keyword="建发云湖上",
                    search_query_mode="keyword",
                    allow_collapsed_header=True,
                )
            )

            deep_collapsed = Device(
                """
                <hierarchy>
                  <node text="云湖上薛万梅 沙洲湖园林洋房"
                        bounds="[30,520][690,760]" />
                </hierarchy>
                """
            )
            with mock.patch.object(
                nurture_flow,
                "_has_visible_search_result_cards",
                return_value=True,
            ) as visible_cards_mock:
                self.assertTrue(
                    nurture_flow._is_active_search_query_results_page(
                        deep_collapsed,
                        search_keyword="建发云湖上",
                        search_query_mode="keyword",
                        allow_collapsed_header=True,
                    )
                )
            visible_cards_mock.assert_called_once_with(
                deep_collapsed,
                xml_text=deep_collapsed.xml_text,
            )

            with mock.patch.object(
                nurture_flow,
                "_has_visible_search_result_cards",
                return_value=False,
            ):
                self.assertFalse(
                    nurture_flow._is_active_search_query_results_page(
                        deep_collapsed,
                        search_keyword="建发云湖上",
                        search_query_mode="keyword",
                        allow_collapsed_header=True,
                    )
                )
                self.assertTrue(
                    nurture_flow._is_active_search_query_results_page(
                        deep_collapsed,
                        search_keyword="建发云湖上",
                        search_query_mode="keyword",
                        allow_collapsed_header=True,
                        allow_transient_blank=True,
                    )
                )

            with (
                mock.patch.object(nurture_flow, "_is_search_results_page", return_value=False),
                mock.patch.object(
                    nurture_flow,
                    "_has_visible_search_result_cards",
                    return_value=False,
                ),
            ):
                self.assertFalse(
                    nurture_flow._is_active_search_query_results_page(
                        deep_collapsed,
                        search_keyword="建发云湖上",
                        search_query_mode="keyword",
                        allow_collapsed_header=True,
                    )
                )
                self.assertTrue(
                    nurture_flow._is_active_search_query_results_page(
                        deep_collapsed,
                        search_keyword="建发云湖上",
                        search_query_mode="keyword",
                        allow_collapsed_header=True,
                        allow_transient_blank=True,
                    )
                )

            wrong_header = Device(
                collapsed_xml.replace(
                    "<node text=\"笔记\"",
                    '<node text="建发璟园" bounds="[160,70][1180,180]" />\n'
                    '<node text="笔记"',
                )
            )
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    wrong_header,
                    search_keyword="建发云湖上",
                    search_query_mode="keyword",
                    allow_collapsed_header=True,
                    allow_transient_blank=True,
                )
            )

            focused = Device(
                collapsed_xml.replace(
                    "<node text=\"笔记\"",
                    '<node class="android.widget.EditText" text="建发云湖上" '
                    'focused="true" visible-to-user="true" bounds="[160,70][1180,180]" />\n'
                    '<node text="笔记"',
                )
            )
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    focused,
                    search_keyword="建发云湖上",
                    search_query_mode="keyword",
                    allow_collapsed_header=True,
                    allow_transient_blank=True,
                )
            )

            restricted = Device(
                "<hierarchy><node text=\"当前账号环境异常\" /></hierarchy>"
            )
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    restricted,
                    search_keyword="建发云湖上",
                    search_query_mode="keyword",
                    allow_collapsed_header=True,
                    allow_transient_blank=True,
                )
            )

            restricted_exact = Device(
                collapsed_xml.replace(
                    "<node text=\"笔记\"",
                    '<node text="建发云湖上" bounds="[160,70][1180,180]" />\n'
                    '<node text="当前账号环境异常" bounds="[30,400][800,520]" />\n'
                    '<node text="笔记"',
                )
            )
            self.assertFalse(
                nurture_flow._is_active_search_query_results_page(
                    restricted_exact,
                    search_keyword="建发云湖上",
                    search_query_mode="keyword",
                    allow_collapsed_header=True,
                    allow_transient_blank=True,
                )
            )

    def test_ensure_ready_accepts_focused_exact_result_without_resubmit(self):
        device = object()
        with (
            mock.patch.object(interact_note, "handle_system_dialogs") as dialogs_mock,
            mock.patch.object(interact_note, "_clear_transient_overlays") as overlays_mock,
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword_after_submit",
                return_value=True,
            ) as exact_mock,
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            self.assertTrue(
                _ensure_search_results_note_tab_ready(
                    device,
                    "建发檀府",
                    allow_home_recovery=False,
                )
            )

        exact_mock.assert_called_once_with(device, "建发檀府")
        dialogs_mock.assert_called_once()
        overlays_mock.assert_called_once()
        submit_mock.assert_not_called()

    def test_ensure_ready_accepts_exact_normal_result_without_resubmit(self):
        device = object()
        with (
            mock.patch.object(interact_note, "handle_system_dialogs"),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword_after_submit",
                return_value=False,
            ),
            mock.patch.object(interact_note, "_is_global_note_search_results_context", return_value=True),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=True),
            mock.patch.object(interact_note, "_is_global_search_activity_context", return_value=False),
            mock.patch.object(interact_note, "_is_search_results_page", return_value=True),
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=False),
            mock.patch.object(interact_note, "_is_author_homepage", return_value=False),
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            self.assertTrue(
                _ensure_search_results_note_tab_ready(
                    device,
                    "建发檀府",
                    allow_home_recovery=False,
                )
            )

        submit_mock.assert_not_called()

    def test_focused_exact_result_is_accepted_without_extra_click(self):
        focused_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="建发檀府"
                focused="true" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="全部" clickable="true" bounds="[0,210][140,280]" />
          <node text="用户" clickable="true" bounds="[180,210][320,280]" />
          <node text="笔记" clickable="true" bounds="[360,210][500,280]" />
        </hierarchy>
        """

        class Device:
            def app_current(self):
                return {"activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return focused_xml

        device = Device()
        with mock.patch.object(interact_note, "_safe_edit_text_count", return_value=1):
            self.assertTrue(
                interact_note._search_results_match_keyword_after_submit(
                    device,
                    "建发檀府",
                )
            )

    def test_unfocused_edittext_with_result_tabs_remains_results(self):
        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node class="android.widget.EditText" text="建发檀府"
                        focused="false" visible-to-user="true" bounds="[160,70][1180,180]" />
                  <node text="搜索" bounds="[1260,60][1420,180]" />
                  <node text="全部" bounds="[0,210][140,280]" />
                  <node text="用户" bounds="[180,210][320,280]" />
                  <node text="最新" bounds="[360,210][500,280]" />
                </hierarchy>
                """

        device = Device()
        xml_text = device.dump_hierarchy()
        self.assertTrue(interact_note._has_search_results_tab_markers_xml(xml_text))
        self.assertFalse(
            interact_note._is_search_input_page(
                device,
                xml_text=xml_text,
                edit_text_count=1,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )
        self.assertTrue(
            interact_note._is_search_results_page(
                device,
                xml_text=xml_text,
                edit_text_count=1,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )
        self.assertFalse(
            interact_note._search_results_match_keyword_after_submit(
                device,
                "建发檀府",
                xml_text=xml_text,
                current_activity="com.xingin.alioth.search.GlobalSearchActivity",
            )
        )

    def test_title_no_home_recovery_never_calls_home_back_or_external_restore(self):
        class Device:
            def __init__(self):
                self.press = mock.Mock()

            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.index.v2.IndexActivityV2",
                }

            def window_size(self):
                return (1440, 3120)

        device = Device()
        with (
            mock.patch.object(interact_note, "_restore_xhs_from_external_context") as restore_mock,
            mock.patch.object(interact_note, "_back_out_of_search_camera_or_album") as media_back_mock,
            mock.patch.object(interact_note, "_return_to_home_for_search_recovery") as home_mock,
        ):
            result = interact_note._open_search_page(
                device,
                allow_home_recovery=False,
                deadline_timestamp=interact_note.time.time() + 2.0,
            )

        self.assertFalse(result)
        restore_mock.assert_not_called()
        media_back_mock.assert_not_called()
        home_mock.assert_not_called()
        device.press.assert_not_called()

    def test_main_search_open_page_recovery_behavior_is_unchanged(self):
        class Device:
            def window_size(self):
                return (1440, 3120)

        device = Device()
        with (
            mock.patch.object(
                interact_note,
                "_restore_xhs_from_external_context",
                return_value=False,
            ) as restore_mock,
            mock.patch.object(
                interact_note,
                "_back_out_of_search_camera_or_album",
                return_value=False,
            ) as media_back_mock,
            mock.patch.object(interact_note, "_is_profile_search_input_page", return_value=False),
            mock.patch.object(interact_note, "_is_search_input_page", return_value=True),
        ):
            result = interact_note._open_search_page(device, allow_home_recovery=True)

        self.assertTrue(result)
        restore_mock.assert_called_once_with(device, deadline_timestamp=None)
        media_back_mock.assert_called_once_with(device)

    def test_initial_target_main_allows_home_entry_but_disables_home_retry(self):
        device = object()
        with (
            mock.patch.object(interact_note, "_open_search_page", return_value=False) as open_mock,
            mock.patch.object(interact_note, "_recover_network_error_page", return_value=False),
            mock.patch.object(interact_note, "_return_to_home_for_search_recovery") as home_retry_mock,
        ):
            result = _submit_search(
                device,
                "建发檀府",
                allow_home_entry=True,
                allow_home_recovery=False,
                deadline_timestamp=interact_note.time.time() + 5.0,
            )

        self.assertFalse(result)
        self.assertIs(open_mock.call_args.kwargs.get("allow_home_recovery"), True)
        home_retry_mock.assert_not_called()

    def test_initial_target_main_activation_separates_home_entry_from_failure_recovery(self):
        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

        class Flow:
            def __init__(self):
                self.d = SimpleNamespace(app_current=lambda: {})
                self.recorder = Recorder()
                self.config = SimpleNamespace(
                    target_users=["檀府顾问"],
                    target_note_title_keywords=["檀府163㎡庭院露台双享"],
                    target_note_specs=[{"note_id": "note-a"}],
                    browse_only=False,
                )
                self.target_note_specs = self.config.target_note_specs
                self.resubmit_kwargs = []

            def _resubmit_search_step(self, _keyword, **kwargs):
                self.resubmit_kwargs.append(kwargs)
                return False

            def _run_step(self, _step, action, raise_on_false=True, **_kwargs):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(_step)
                return result

        flow = Flow()
        with mock.patch.object(
            nurture_flow,
            "ensure_search_results_ready",
            side_effect=AssertionError("initial target main must enter search directly"),
        ) as ensure_mock:
            result = nurture_flow.activate_interaction_search_task(
                flow,
                keyword="建发檀府",
                iteration_index=1,
                search_query_mode="keyword",
                is_first_task=True,
                previous_search_keyword="",
            )

        self.assertEqual(result, "search_submit_failed")
        self.assertEqual(len(flow.resubmit_kwargs), 1)
        self.assertIs(flow.resubmit_kwargs[0]["allow_home_entry"], True)
        self.assertIs(flow.resubmit_kwargs[0]["allow_home_recovery"], False)
        ensure_mock.assert_not_called()

    def test_prepare_session_target_main_allows_one_home_entry_without_recovery_retry(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发檀府",
                target_users=["檀府顾问"],
                target_note_specs=[{"note_id": "note-a"}],
            )
        )
        flow.d = mock.Mock()
        flow.d.app_current.return_value = {
            "package": "com.xingin.xhs",
            "activity": "com.xingin.alioth.search.GlobalSearchActivity",
        }

        with (
            mock.patch.object(interact_note.time, "time", return_value=100.0),
            mock.patch.object(interact_note, "_submit_search", return_value=False) as submit_mock,
            mock.patch.object(interact_note, "_restore_xhs_from_external_context") as restore_mock,
            mock.patch.object(interact_note, "_search_results_match_keyword_after_submit", return_value=False),
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_is_search_input_page", return_value=True),
            mock.patch.object(interact_note, "_is_security_restriction_page", return_value=False),
        ):
            result = flow._submit_search_step()

        self.assertFalse(result)
        submit_mock.assert_called_once_with(
            flow.d,
            "建发檀府",
            allow_home_recovery=False,
            allow_home_entry=True,
            deadline_timestamp=165.0,
        )
        restore_mock.assert_not_called()

    def test_home_search_auto_result_opens_header_input_in_place(self):
        class Selector:
            def __init__(self, exists):
                self.exists = exists
                self.click = mock.Mock()

        class Device:
            def __init__(self):
                self.search_selector = Selector(True)
                self.empty_selector = Selector(False)
                self.press = mock.Mock()

            def window_size(self):
                return (1440, 3120)

            def __call__(self, **kwargs):
                if kwargs.get("description") == "搜索":
                    return self.search_selector
                return self.empty_selector

        device = Device()
        with (
            mock.patch.object(interact_note, "_restore_xhs_from_external_context", return_value=False),
            mock.patch.object(
                interact_note,
                "_back_out_of_search_camera_or_album",
                side_effect=[False, False],
            ),
            mock.patch.object(interact_note, "_is_profile_search_input_page", return_value=False),
            mock.patch.object(interact_note, "_is_search_input_page", side_effect=[False, False, False]),
            mock.patch.object(interact_note, "_is_search_results_page", side_effect=[False, False, True]),
            mock.patch.object(interact_note, "_is_home_feed_page", return_value=True),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(interact_note, "wait_until", return_value=True),
            mock.patch.object(
                interact_note,
                "_open_search_input_from_results",
                return_value=True,
            ) as open_input_mock,
        ):
            result = interact_note._open_search_page(device, allow_home_recovery=True)

        self.assertTrue(result)
        device.search_selector.click.assert_called_once_with()
        open_input_mock.assert_called_once_with(
            device,
            allow_back_recovery=False,
            deadline_timestamp=None,
        )
        device.press.assert_not_called()

    def test_home_recovery_stops_before_deadline_without_back(self):
        device = SimpleNamespace(press=mock.Mock())
        with mock.patch.object(interact_note, "handle_system_dialogs") as dialog_mock:
            result = interact_note._return_to_home_for_search_recovery(
                device,
                deadline_timestamp=interact_note.time.time() - 1.0,
            )

        self.assertFalse(result)
        dialog_mock.assert_not_called()
        device.press.assert_not_called()

    def test_title_open_input_waits_are_capped_by_remaining_deadline(self):
        class Device:
            def __init__(self):
                self.clicks = []
                self.press = mock.Mock()

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="建发檀府" clickable="true" bounds="[214,85][1187,175]" />
                  <node text="搜索" clickable="true" bounds="[1277,68][1440,191]" />
                  <node text="全部" bounds="[44,227][134,278]" />
                  <node text="用户" bounds="[256,227][346,278]" />
                </hierarchy>
                """

            def click(self, x, y):
                self.clicks.append((x, y))

        wait_timeouts = []

        def record_wait(predicate, timeout):
            wait_timeouts.append(timeout)
            predicate()
            return False

        device = Device()
        with (
            mock.patch.object(interact_note.time, "time", return_value=100.0),
            mock.patch.object(interact_note, "wait_until", side_effect=record_wait),
            mock.patch.object(interact_note, "_is_search_input_page", return_value=False),
            mock.patch.object(
                interact_note,
                "_is_any_profile_page",
                side_effect=AssertionError("strict title switch must only poll search input"),
            ),
            mock.patch.object(
                interact_note,
                "_is_author_homepage",
                side_effect=AssertionError("strict title switch must only poll search input"),
            ),
            mock.patch.object(
                interact_note,
                "_is_note_detail_context",
                side_effect=AssertionError("strict title switch must only poll search input"),
            ),
        ):
            result = interact_note._open_search_input_from_results(
                device,
                allow_back_recovery=False,
                deadline_timestamp=100.35,
            )

        self.assertFalse(result)
        self.assertTrue(wait_timeouts)
        self.assertTrue(all(0.0 <= timeout <= 0.35 for timeout in wait_timeouts))
        device.press.assert_not_called()

    def test_submit_search_rejects_mismatched_result_header(self):
        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "com.xingin.alioth.search.GlobalSearchActivity"}

            def dump_hierarchy(self):
                return "<hierarchy />"

        with (
            mock.patch.object(interact_note, "_open_search_page", return_value=True) as open_search_mock,
            mock.patch.object(interact_note, "_set_first_edit_text", return_value=True),
            mock.patch.object(interact_note, "_click_top_right_keyword", return_value=True),
            mock.patch.object(interact_note, "_is_network_error_page_xml", return_value=False),
            mock.patch.object(interact_note, "_is_search_input_page", return_value=False),
            mock.patch.object(interact_note, "_is_profile_search_input_page", return_value=False),
            mock.patch.object(interact_note, "_is_any_profile_page", return_value=False),
            mock.patch.object(interact_note, "_is_search_results_page", return_value=True),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_open_search_input_from_results", return_value=False),
            mock.patch.object(interact_note, "handle_system_dialogs"),
            mock.patch.object(interact_note.time, "sleep"),
        ):
            self.assertFalse(_submit_search(Device(), "建发云湖上", allow_home_recovery=False))

        self.assertIs(open_search_mock.call_args.kwargs.get("allow_home_recovery"), False)

    def test_title_submit_waits_for_focus_clear_and_exact_result_header(self):
        focused_input_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="檀府163㎡庭院露台双享"
                focused="true" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="搜索" bounds="[1260,60][1420,180]" />
          <node text="全部" bounds="[0,210][140,280]" />
          <node text="用户" bounds="[180,210][320,280]" />
          <node text="建发檀府旧结果" bounds="[30,520][690,700]" />
        </hierarchy>
        """
        exact_results_xml = """
        <hierarchy>
          <node class="android.widget.EditText" text="檀府163㎡庭院露台双享"
                focused="false" visible-to-user="true" bounds="[160,70][1180,180]" />
          <node text="搜索" bounds="[1260,60][1420,180]" />
          <node text="全部" bounds="[0,210][140,280]" />
          <node text="用户" bounds="[180,210][320,280]" />
          <node text="檀府163㎡庭院露台双享" bounds="[30,520][690,700]" />
        </hierarchy>
        """

        class Device:
            def __init__(self):
                self.snapshots = [focused_input_xml, exact_results_xml]
                self.dump_count = 0

            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                snapshot = self.snapshots[min(self.dump_count, len(self.snapshots) - 1)]
                self.dump_count += 1
                return snapshot

        device = Device()
        with (
            mock.patch.object(interact_note, "_open_search_page", return_value=True),
            mock.patch.object(interact_note, "_set_first_edit_text", return_value=True),
            mock.patch.object(interact_note, "_click_top_right_keyword", return_value=True),
            mock.patch.object(interact_note, "_safe_edit_text_count", return_value=1),
            mock.patch.object(interact_note, "handle_system_dialogs"),
            mock.patch.object(interact_note.time, "sleep"),
        ):
            result = _submit_search(
                device,
                "檀府163㎡庭院露台双享",
                allow_home_recovery=False,
                deadline_timestamp=interact_note.time.time() + 2.0,
            )

        self.assertTrue(result)
        self.assertEqual(device.dump_count, 2)

    def test_ensure_search_results_ready_rejects_mismatched_keyword_page(self):
        device = object()
        with (
            mock.patch.object(interact_note, "handle_system_dialogs"),
            mock.patch.object(interact_note, "_clear_transient_overlays"),
            mock.patch.object(interact_note, "_is_global_note_search_results_context", return_value=True),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_submit_search", return_value=False) as submit_mock,
        ):
            self.assertFalse(_ensure_search_results_note_tab_ready(device, "建发云湖上"))

        submit_mock.assert_called_once_with(device, "建发云湖上")

    def test_target_search_switch_failure_does_not_retry_from_home(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class Flow:
            def __init__(self):
                self.d = Device()
                self.recorder = Recorder()
                self.config = SimpleNamespace(
                    browse_only=False,
                    target_users=["苏州璟园｜顾敏文"],
                    target_note_title_keywords=["什么样的产品能掀起塔尖抢藏热潮"],
                    target_note_specs=[{"note_id": "note-a"}],
                )
                self.target_note_specs = [{"note_id": "note-a"}]
                self.current_search_keyword = "建发璟园"
                self.calls = 0
                self.resubmit_kwargs = []

            def _resubmit_search_step(self, keyword, **kwargs):
                self.calls += 1
                self.resubmit_kwargs.append(kwargs)
                return False

            def _run_step(self, step, action, raise_on_false=True, false_status="failed", **context):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(step)
                return result

        flow = Flow()
        with (
            mock.patch.object(nurture_flow, "ensure_search_results_ready", return_value="return_to_search_results"),
            mock.patch.object(nurture_flow, "return_to_home_without_restart") as home_mock,
        ):
            result = nurture_flow.activate_interaction_search_task(
                flow,
                keyword="什么样的产品能掀起塔尖抢藏热潮",
                iteration_index=2,
                previous_search_keyword="建发璟园",
            )

        self.assertEqual(result, "search_submit_failed")
        self.assertEqual(flow.calls, 1)
        self.assertEqual(len(flow.resubmit_kwargs), 1)
        self.assertIs(flow.resubmit_kwargs[0].get("allow_home_recovery"), False)
        home_mock.assert_not_called()
        self.assertIn(
            "iteration_2_skip_home_retry_for_target_search",
            [action for action, _ in flow.recorder.actions],
        )

    def test_title_fallback_with_empty_previous_keyword_still_disables_home_recovery(self):
        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

        class Device:
            def app_current(self):
                return {"package": "com.xingin.xhs", "activity": "GlobalSearchActivity"}

        class Flow:
            def __init__(self):
                self.d = Device()
                self.recorder = Recorder()
                self.config = SimpleNamespace(
                    browse_only=False,
                    target_users=["云湖上顾阳"],
                    target_note_title_keywords=["一湖三校两商圈"],
                    target_note_specs=[{"note_id": "note-a"}],
                )
                self.target_note_specs = self.config.target_note_specs
                self.resubmit_kwargs = []

            def _resubmit_search_step(self, _keyword, **kwargs):
                self.resubmit_kwargs.append(kwargs)
                return False

            def _run_step(self, _step, action, raise_on_false=True, **_kwargs):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(_step)
                return result

        flow = Flow()
        with (
            mock.patch.object(nurture_flow, "ensure_search_results_ready", return_value="return_to_search_results"),
            mock.patch.object(nurture_flow, "return_to_home_without_restart") as home_mock,
            mock.patch.object(nurture_flow.time, "time", return_value=100.0),
        ):
            result = nurture_flow.activate_interaction_search_task(
                flow,
                keyword="一湖三校两商圈",
                iteration_index=2,
                search_query_mode="title_short",
                previous_search_keyword="",
            )

        self.assertEqual(result, "search_submit_failed")
        self.assertEqual(len(flow.resubmit_kwargs), 1)
        self.assertIs(flow.resubmit_kwargs[0].get("allow_home_recovery"), False)
        self.assertEqual(
            flow.resubmit_kwargs[0].get("deadline_timestamp"),
            100.0 + interact_note.TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS,
        )
        home_mock.assert_not_called()

    def test_title_deadline_starts_at_direct_switch_and_skips_main_result_recovery(self):
        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

        class Device:
            def app_current(self):
                return {
                    "package": "com.xingin.xhs",
                    "activity": "com.xingin.alioth.search.GlobalSearchActivity",
                }

        class Flow:
            def __init__(self):
                self.d = Device()
                self.recorder = Recorder()
                self.config = SimpleNamespace(
                    browse_only=False,
                    target_users=["檀府顾问"],
                    target_note_title_keywords=["檀府163㎡庭院露台双享"],
                    target_note_specs=[{"note_id": "note-a"}],
                )
                self.target_note_specs = self.config.target_note_specs
                self.current_search_keyword = "建发檀府"
                self.resubmit_kwargs = []

            def _resubmit_search_step(self, _keyword, **kwargs):
                self.resubmit_kwargs.append(kwargs)
                return False

            def _run_step(self, _step, action, raise_on_false=True, **_kwargs):
                result = action()
                if result is False and raise_on_false:
                    raise RuntimeError(_step)
                return result

        flow = Flow()
        with (
            mock.patch.object(
                nurture_flow,
                "ensure_search_results_ready",
                side_effect=AssertionError("title switch must not recover the main keyword first"),
            ) as ensure_mock,
            mock.patch.object(nurture_flow.time, "time", return_value=116.0),
        ):
            result = nurture_flow.activate_interaction_search_task(
                flow,
                keyword="檀府163㎡庭院露台双享",
                iteration_index=2,
                search_query_mode="title_short",
                previous_search_keyword="建发檀府",
            )

        self.assertEqual(result, "search_submit_failed")
        ensure_mock.assert_not_called()
        self.assertEqual(
            flow.resubmit_kwargs[0]["deadline_timestamp"],
            116.0 + interact_note.TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS,
        )
        self.assertIs(flow.resubmit_kwargs[0]["allow_home_recovery"], False)

    def test_late_exact_title_result_is_scanned_instead_of_marked_submit_failed(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        flow = object.__new__(XiaohongshuInteractionFlow)
        flow.d = object()
        flow.recorder = Recorder()
        flow.config = interact_note.InteractionFlowConfig(
            keyword="建发檀府",
            target_note_specs=[{"note_id": "note-late", "title": "檀府163㎡庭院露台双享"}],
        )
        flow.target_note_specs = flow.config.target_note_specs
        flow.submitted_search_query_keys = set()
        flow.current_search_keyword = "建发檀府"
        flow.previous_search_results_signature = ""
        flow.rejected_card_signatures = set()

        with (
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_submit_search", return_value=False),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword_after_submit",
                return_value=True,
            ),
            mock.patch.object(interact_note, "_visible_search_cards_signature", return_value=""),
            mock.patch.object(interact_note, "_ensure_search_results_note_tab_ready", return_value=True),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            result = flow._resubmit_search_step(
                "檀府163㎡庭院露台双享",
                allow_home_recovery=False,
                allow_home_entry=False,
            )

        self.assertTrue(result)
        self.assertEqual(flow.current_search_keyword, "檀府163㎡庭院露台双享")
        self.assertIn(
            "search_keyword_submit_late_confirmed",
            [action for action, _ in flow.recorder.actions],
        )
        self.assertIn(
            "search_keyword_resubmitted",
            [action for action, _ in flow.recorder.actions],
        )

    def test_late_exact_title_result_fails_when_exact_page_is_not_ready(self):
        flow = object.__new__(XiaohongshuInteractionFlow)
        flow.d = object()
        flow.recorder = SimpleNamespace(emit_action=mock.Mock())
        flow.config = interact_note.InteractionFlowConfig(
            keyword="建发檀府",
            target_note_specs=[{"note_id": "note-late-fail", "title": "檀府163㎡庭院露台双享"}],
        )
        flow.target_note_specs = flow.config.target_note_specs
        flow.submitted_search_query_keys = set()
        flow.current_search_keyword = "建发檀府"
        flow.previous_search_results_signature = ""
        flow.rejected_card_signatures = {"partial-card"}

        with (
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_submit_search", return_value=False),
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword_after_submit",
                return_value=True,
            ),
            mock.patch.object(interact_note, "_ensure_search_results_note_tab_ready", return_value=False),
        ):
            result = flow._resubmit_search_step(
                "檀府163㎡庭院露台双享",
                allow_home_recovery=False,
                allow_home_entry=False,
            )

        self.assertFalse(result)
        self.assertEqual(flow.current_search_keyword, "建发檀府")
        self.assertEqual(flow.rejected_card_signatures, {"partial-card"})
        flow.recorder.emit_action.assert_called_once_with(
            "search_keyword_submit_late_confirmed",
            search_keyword="檀府163㎡庭院露台双享",
        )

    def test_main_search_submit_failure_stops_before_title_fallbacks(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        class Flow:
            def __init__(self):
                self.config = SimpleNamespace(
                    keyword="建发云湖上",
                    target_users=["云湖上顾阳"],
                    target_note_title_keywords=["一湖三校两商圈"],
                    target_note_specs=[{"key": "spec-a"}],
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_note_specs = self.config.target_note_specs
                self.target_search_plans = [
                    SearchKeywordPlan(query="建发云湖上", mode="keyword"),
                    SearchKeywordPlan(
                        query="一湖三校两商圈",
                        mode="title_short",
                        source_spec_keys=("spec-a",),
                    ),
                ]
                self.target_processed_counts = {"云湖上顾阳": 0}
                self.target_title_processed_counts = {"一湖三校两商圈": 0}
                self.target_spec_processed_counts = {"spec-a": 0}
                self.exhausted_search_query_keys = set()
                self.current_search_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.current_note_index = 0
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.recorder = Recorder()

            def _all_search_expansion_targets_completed(self):
                return False

            def _remaining_target_users(self):
                return ["云湖上顾阳"]

            def _remaining_target_titles(self):
                return ["一湖三校两商圈"]

            def _remaining_target_spec_keys(self):
                return ["spec-a"]

        flow = Flow()
        activated_queries = []

        def fail_activation(_flow, *, keyword, **_kwargs):
            activated_queries.append(keyword)
            return "search_submit_failed"

        with mock.patch.object(
            nurture_flow,
            "activate_interaction_search_task",
            side_effect=fail_activation,
        ):
            with self.assertRaisesRegex(RuntimeError, "主搜索词提交失败"):
                nurture_flow.run_probe_style_iteration(
                    flow,
                    iteration_index=1,
                    target_notes_per_user=1,
                    search_max_scrolls=8,
                    min_dwell_seconds=4.0,
                    max_dwell_seconds=5.0,
                    min_note_swipes=0,
                    max_note_swipes=1,
                    like=False,
                    collect=False,
                    allow_comment=False,
                )

        self.assertEqual(activated_queries, ["建发云湖上"])
        self.assertEqual(
            [data.get("search_query_mode") for action, data in flow.recorder.actions if action == "search_query_exhausted"],
            ["keyword"],
        )

    def test_search_submit_failure_at_global_deadline_stays_pending_for_main_and_title(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

        class Flow:
            def __init__(self, mode):
                self.config = SimpleNamespace(
                    keyword="建发云湖上",
                    target_users=["云湖上顾阳"],
                    target_note_title_keywords=["一湖三校两商圈"],
                    target_note_specs=[{"key": "spec-a"}],
                    allow_title_search_fallback=True,
                    follow_author=False,
                    browse_only=False,
                    image_swipes=0,
                    target_notes_per_user=1,
                )
                self.target_note_specs = self.config.target_note_specs
                self.target_search_plans = [
                    SearchKeywordPlan(
                        query=("建发云湖上" if mode == "keyword" else "一湖三校两商圈"),
                        mode=mode,
                        source_titles=("一湖三校两商圈",) if mode != "keyword" else (),
                        source_spec_keys=("spec-a",) if mode != "keyword" else (),
                    )
                ]
                self.target_processed_counts = {"云湖上顾阳": 0}
                self.target_title_processed_counts = {"一湖三校两商圈": 0}
                self.target_spec_processed_counts = {"spec-a": 0}
                self.runtime_failed_target_spec_keys = set()
                self.runtime_failed_target_titles = set()
                self.exhausted_search_query_keys = set()
                self.processed_card_signatures = set()
                self.rejected_card_signatures = set()
                self.comments_sent_count = 0
                self.current_search_keyword = ""
                self.current_detail_author = ""
                self.current_content_type = "unknown"
                self.current_card_signature = ""
                self.current_note_index = 0
                self.current_target_user = ""
                self.current_matched_title_keyword = ""
                self.current_matched_target_spec_key = ""
                self.recorder = Recorder()

            def _all_search_expansion_targets_completed(self):
                return False

            def _remaining_target_users(self):
                return ["云湖上顾阳"]

            def _remaining_target_titles(self):
                return ["一湖三校两商圈"]

            def _remaining_target_spec_keys(self):
                return ["spec-a"]

        for mode in ("keyword", "title_short"):
            with self.subTest(mode=mode):
                flow = Flow(mode)
                with (
                    mock.patch.object(
                        nurture_flow,
                        "activate_interaction_search_task",
                        return_value="search_submit_failed",
                    ),
                    mock.patch.object(
                        nurture_flow.time,
                        "time",
                        side_effect=[99.0, 100.0, 100.0],
                    ),
                ):
                    result = nurture_flow.run_probe_style_iteration(
                        flow,
                        iteration_index=1,
                        target_notes_per_user=1,
                        search_max_scrolls=8,
                        min_dwell_seconds=4.0,
                        max_dwell_seconds=5.0,
                        min_note_swipes=0,
                        max_note_swipes=1,
                        like=False,
                        collect=False,
                        allow_comment=False,
                        deadline_timestamp=100.0,
                    )

                self.assertTrue(result["deadline_reached"])
                self.assertFalse(result["completed_all_targets"])
                self.assertEqual(flow.exhausted_search_query_keys, set())
                self.assertEqual(flow.runtime_failed_target_spec_keys, set())
                self.assertEqual(flow.runtime_failed_target_titles, set())
                self.assertIn(
                    "search_submit_deadline_reached",
                    [action for action, _ in flow.recorder.actions],
                )
                self.assertNotIn(
                    "search_query_exhausted",
                    [action for action, _ in flow.recorder.actions],
                )

    def test_direct_main_search_failure_returns_before_title_fallbacks(self):
        class Recorder:
            def __init__(self):
                self.actions = []

            def emit_action(self, action, **data):
                self.actions.append((action, data))

            def start_step(self, step, **data):
                return {"step": step, "data": data}

            def finish_step(self, _token, **_data):
                return None

        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_specs=[
                    {
                        "note_id": "note-a",
                        "keyword": "建发云湖上",
                        "target_users": ["云湖上顾阳"],
                        "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                    }
                ],
            )
        )
        flow.recorder = Recorder()
        flow.current_search_keyword = ""
        flow._resubmit_search_step = mock.Mock(return_value=False)

        def run_step(_step, action, raise_on_false=True, **_kwargs):
            result = action()
            if result is False and raise_on_false:
                raise RuntimeError(_step)
            return result

        flow._run_step = run_step

        self.assertFalse(flow._process_targeted_search_notes())
        self.assertEqual(flow._resubmit_search_step.call_count, 1)
        self.assertEqual(flow._resubmit_search_step.call_args.args, ("建发云湖上",))
        self.assertIs(flow._resubmit_search_step.call_args.kwargs.get("allow_home_entry"), True)
        self.assertIs(flow._resubmit_search_step.call_args.kwargs.get("allow_home_recovery"), False)
        self.assertIn(
            "main_search_submit_failed",
            [action for action, _ in flow.recorder.actions],
        )

    def test_direct_title_fallback_failure_never_uses_external_restore(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳"],
                target_note_title_keywords=["一湖三校两商圈"],
            )
        )
        flow.d = object()

        with (
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_submit_search", return_value=False) as submit_mock,
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword",
                return_value=False,
            ),
            mock.patch.object(
                interact_note,
                "_search_results_match_keyword_after_submit",
                return_value=False,
            ),
            mock.patch.object(interact_note, "_restore_xhs_from_external_context") as restore_mock,
            mock.patch.object(interact_note, "_ensure_search_results_note_tab_ready") as ensure_mock,
        ):
            result = flow._resubmit_search_step(
                "一湖三校两商圈",
                allow_home_recovery=False,
                deadline_timestamp=123.0,
            )

        self.assertFalse(result)
        submit_mock.assert_called_once_with(
            flow.d,
            "一湖三校两商圈",
            allow_home_recovery=False,
            allow_home_entry=False,
            deadline_timestamp=123.0,
        )
        restore_mock.assert_not_called()
        ensure_mock.assert_not_called()

    def _run_target_package_error_scenario(self, probe_error, *, recovery_error=None):
        class FakeRecorder:
            log_file_path = Path("/tmp/fake-target-package-interaction.jsonl")
            summary_file_path = Path("/tmp/fake-target-package-interaction.summary.json")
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
                    cloud_name="slot-test",
                    keyword="关键词A",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                    follow_author=False,
                    allow_title_search_fallback=True,
                    comment_pool=[],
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
        probed_keywords = []
        recovery_calls = []

        def configure(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_processed_counts = {
                str(user): 0 for user in (target_users or [])
            }
            flow.target_title_processed_counts = {
                str(title): 0 for title in (target_note_title_keywords or [])
            }
            flow.target_spec_processed_counts = {
                _target_note_spec_key(item, default_keyword=keyword): 0
                for item in (target_note_specs or [])
            }

        def restore(flow, state):
            state = state or {}
            flow.target_processed_counts.update(state.get("target_processed_counts") or {})
            flow.target_title_processed_counts.update(state.get("target_title_processed_counts") or {})
            flow.target_spec_processed_counts.update(state.get("target_spec_processed_counts") or {})
            flow.processed_card_signatures = set(state.get("processed_card_signatures") or [])
            flow.rejected_card_signatures = set(state.get("rejected_card_signatures") or [])

        def export(flow):
            return {
                "target_processed_counts": dict(flow.target_processed_counts),
                "target_title_processed_counts": dict(flow.target_title_processed_counts),
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "processed_card_signatures": sorted(flow.processed_card_signatures),
                "rejected_card_signatures": sorted(flow.rejected_card_signatures),
            }

        def run_probe(flow, **_kwargs):
            probed_keywords.append(flow.config.keyword)
            raise RuntimeError(probe_error(flow.config.keyword))

        def recover(*_args, **_kwargs):
            recovery_calls.append(True)
            if recovery_error:
                raise RuntimeError(recovery_error)
            return "return_to_search"

        tasks = (
            XHSNurtureSearchTask(
                keyword="关键词A",
                target_users=(),
                target_note_specs=(
                    {
                        "note_id": "note-a",
                        "target_users": ["作者A"],
                        "note_title_keywords": ["标题A"],
                    },
                ),
            ),
            XHSNurtureSearchTask(
                keyword="关键词B",
                target_users=(),
                target_note_specs=(
                    {
                        "note_id": "note-b",
                        "target_users": ["作者B"],
                        "note_title_keywords": ["标题B"],
                    },
                ),
            ),
        )

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)),
            mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}),
            mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]),
            mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow),
            mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None),
            mock.patch("xhs_nurture_flow.configure_interaction_flow_task", side_effect=configure),
            mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", side_effect=restore),
            mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", side_effect=export),
            mock.patch("xhs_nurture_flow.run_probe_style_iteration", side_effect=run_probe),
            mock.patch("xhs_nurture_flow.recover_interaction_session", side_effect=recover),
            mock.patch("xhs_nurture_flow.write_json", return_value=None),
            mock.patch("time.sleep", return_value=None),
        ):
            result = xhs_nurture_runner_module._run_nurture_sync(
                XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-test",
                ),
                options=XHSNurtureOptions(
                    keyword="关键词A",
                    target_users=(),
                    search_tasks=tasks,
                    duration_minutes=0.1,
                    search_task_time_slice_seconds=180,
                    max_iterations=5,
                    iteration_gap_seconds=0,
                ),
            )

        return result, probed_keywords, recovery_calls

    def test_runner_main_search_submit_failure_stops_before_next_package(self):
        fatal_message = "主搜索词提交失败，已停止当前任务包: 关键词A"
        result, probed_keywords, recovery_calls = self._run_target_package_error_scenario(
            lambda keyword: f"主搜索词提交失败，已停止当前任务包: {keyword}"
        )

        self.assertEqual(probed_keywords, ["关键词A"])
        self.assertEqual(recovery_calls, [])
        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), fatal_message)
        progress = result.get("nurture", {}).get("search_task_progress") or []
        self.assertTrue(progress[0].get("runtime_failed"))
        self.assertFalse(progress[1].get("attempted"))

    def test_runner_search_context_recovery_failure_stops_before_next_package(self):
        fatal_message = "搜索上下文恢复失败，已停止当前任务包: 关键词A"
        result, probed_keywords, recovery_calls = self._run_target_package_error_scenario(
            lambda keyword: f"搜索上下文恢复失败，已停止当前任务包: {keyword}"
        )

        self.assertEqual(probed_keywords, ["关键词A"])
        self.assertEqual(recovery_calls, [])
        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), fatal_message)
        progress = result.get("nurture", {}).get("search_task_progress") or []
        self.assertTrue(progress[0].get("runtime_failed"))
        self.assertFalse(progress[1].get("attempted"))

    def test_runner_outer_recovery_failure_is_reclassified_fatal(self):
        recovery_error = "搜索结果恢复失败，已禁止重启小红书后重试: 关键词A"
        result, probed_keywords, recovery_calls = self._run_target_package_error_scenario(
            lambda _keyword: "临时设备异常",
            recovery_error=recovery_error,
        )

        self.assertEqual(probed_keywords, ["关键词A"])
        self.assertEqual(recovery_calls, [True])
        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), recovery_error)
        progress = result.get("nurture", {}).get("search_task_progress") or []
        self.assertTrue(progress[0].get("runtime_failed"))
        self.assertFalse(progress[1].get("attempted"))

    def test_runner_security_restriction_stops_before_next_package(self):
        fatal_message = "检测到小红书安全限制页面，需立即停止当前账号并更换IP"
        result, probed_keywords, recovery_calls = self._run_target_package_error_scenario(
            lambda _keyword: fatal_message
        )

        self.assertEqual(probed_keywords, ["关键词A"])
        self.assertEqual(recovery_calls, [])
        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), fatal_message)
        progress = result.get("nurture", {}).get("search_task_progress") or []
        self.assertTrue(progress[0].get("runtime_failed"))
        self.assertFalse(progress[1].get("attempted"))

    def test_runner_home_security_restriction_is_global_fatal_without_recovery(self):
        fatal_message = "检测到小红书安全限制页面，需立即停止当前账号并更换IP"

        class FakeRecorder:
            action_counts = {}

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-test",
                    keyword="",
                )
                self.recorder = FakeRecorder()
                self.comments_sent_count = 0

        fake_flow = FakeFlow()
        recover_calls = []

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)),
            mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}),
            mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]),
            mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow),
            mock.patch("xhs_nurture_flow.prepare_home_feed_session", return_value=None),
            mock.patch(
                "xhs_nurture_flow.run_home_feed_browse_iteration",
                side_effect=RuntimeError(fatal_message),
            ) as home_run_mock,
            mock.patch(
                "xhs_nurture_flow.recover_home_feed_session",
                side_effect=lambda *_args, **_kwargs: recover_calls.append(True),
            ),
            mock.patch("xhs_nurture_flow.write_json", return_value=None),
        ):
            result = xhs_nurture_runner_module._run_nurture_sync(
                XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-test",
                ),
                options=XHSNurtureOptions(
                    keyword="",
                    target_users=(),
                    execution_strategy="single",
                    browse_entry_mode="home_feed",
                    browse_only=True,
                    duration_minutes=0.1,
                    max_iterations=3,
                ),
            )

        home_run_mock.assert_called_once()
        self.assertEqual(recover_calls, [])
        self.assertFalse(result.get("success"))
        self.assertEqual(result.get("error"), fatal_message)
        self.assertEqual(
            (result.get("nurture", {}).get("iterations") or [])[0].get("recovery_mode"),
            "fatal_account_safety_restriction",
        )

    def test_runner_not_found_marks_normal_and_advances_to_next_package(self):
        result, probed_keywords, recovery_calls = self._run_target_package_error_scenario(
            lambda _keyword: "未在搜索结果笔记流中命中目标笔记"
        )

        self.assertEqual(probed_keywords, ["关键词A", "关键词B"])
        self.assertEqual(recovery_calls, [])
        progress = result.get("nurture", {}).get("search_task_progress") or []
        self.assertEqual(len(progress), 2)
        self.assertTrue(all(item.get("attempted") for item in progress))
        self.assertTrue(all(item.get("exhausted") for item in progress))
        self.assertTrue(all(not item.get("runtime_failed") for item in progress))
        statuses = [
            spec.get("status")
            for item in progress
            for spec in (item.get("target_note_specs") or [])
        ]
        self.assertEqual(statuses, ["not_found_after_all_searches", "not_found_after_all_searches"])

    def test_runner_keeps_title_submit_failure_scoped_from_other_spec_not_found(self):
        class FakeRecorder:
            log_file_path = Path("/tmp/fake-scoped-runtime-failure.jsonl")
            summary_file_path = Path("/tmp/fake-scoped-runtime-failure.summary.json")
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
                    cloud_name="slot-test",
                    keyword="建发云湖上",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                    follow_author=False,
                    allow_title_search_fallback=True,
                    comment_pool=[],
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.runtime_failed_target_spec_keys = set()
                self.runtime_failed_target_titles = set()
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
        task = XHSNurtureSearchTask(
            keyword="建发云湖上",
            target_users=(),
            target_note_specs=(
                {
                    "note_id": "note-a",
                    "target_users": ["作者A"],
                    "note_title_keywords": ["标题A"],
                },
                {
                    "note_id": "note-b",
                    "target_users": ["作者B"],
                    "note_title_keywords": ["标题B"],
                },
            ),
        )
        spec_keys = [
            _target_note_spec_key(spec, default_keyword=task.keyword)
            for spec in task.target_note_specs
        ]

        def configure(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_spec_processed_counts = {
                _target_note_spec_key(spec, default_keyword=keyword): 0
                for spec in (target_note_specs or [])
            }
            flow.runtime_failed_target_spec_keys = set()
            flow.runtime_failed_target_titles = set()

        def export(flow):
            return {
                "target_processed_counts": dict(flow.target_processed_counts),
                "target_title_processed_counts": dict(flow.target_title_processed_counts),
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "runtime_failed_target_spec_keys": sorted(flow.runtime_failed_target_spec_keys),
                "runtime_failed_target_titles": sorted(flow.runtime_failed_target_titles),
                "processed_card_signatures": [],
                "rejected_card_signatures": [],
            }

        def run_probe(flow, **_kwargs):
            flow.runtime_failed_target_spec_keys.add(spec_keys[0])
            raise RuntimeError("未在搜索结果笔记流中命中目标笔记")

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)),
            mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}),
            mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]),
            mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow),
            mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None),
            mock.patch("xhs_nurture_flow.configure_interaction_flow_task", side_effect=configure),
            mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", return_value=None),
            mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", side_effect=export),
            mock.patch("xhs_nurture_flow.run_probe_style_iteration", side_effect=run_probe),
            mock.patch("xhs_nurture_flow.recover_interaction_session") as recover_mock,
            mock.patch("xhs_nurture_flow.write_json", return_value=None),
            mock.patch("time.sleep", return_value=None),
        ):
            result = xhs_nurture_runner_module._run_nurture_sync(
                XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-test",
                ),
                options=XHSNurtureOptions(
                    keyword=task.keyword,
                    target_users=(),
                    search_tasks=(task,),
                    duration_minutes=0.1,
                    search_task_time_slice_seconds=180,
                    max_iterations=1,
                    iteration_gap_seconds=0,
                ),
            )

        recover_mock.assert_not_called()
        progress_specs = result["nurture"]["search_task_progress"][0]["target_note_specs"]
        self.assertEqual(
            [spec["status"] for spec in progress_specs],
            ["runtime_failed", "not_found_after_all_searches"],
        )
        self.assertEqual(
            progress_specs[0]["exhausted_reason"],
            "标题兜底搜索切换失败",
        )
        self.assertEqual(
            progress_specs[1]["exhausted_reason"],
            "未在搜索结果笔记流中命中目标笔记",
        )
        summary = result["nurture"]["target_note_package_summary"]
        self.assertEqual(summary["target_note_runtime_failed"], 1)
        self.assertEqual(summary["target_note_unfound"], 1)
        self.assertEqual(summary["target_note_found"], 0)

    def test_runner_reports_partial_action_failure_without_mislabeling_not_found(self):
        class FakeRecorder:
            log_file_path = Path("/tmp/fake-partial-action.jsonl")
            summary_file_path = Path("/tmp/fake-partial-action.summary.json")
            action_counts = {"target_note_partial_action_failed": 1}

            def finish_run(self, *, success, error=None, extra=None, traceback_text=None):
                return {
                    "success": success,
                    "error": error,
                    **(extra or {}),
                }

        class FakeFlow:
            def __init__(self):
                self.config = SimpleNamespace(
                    adb_device="192.168.2.1:30001",
                    cloud_name="slot-test",
                    keyword="建发璟园",
                    target_users=[],
                    target_note_title_keywords=[],
                    target_note_specs=[],
                    target_notes_per_user=1,
                    follow_author=False,
                    allow_title_search_fallback=True,
                    comment_pool=[],
                )
                self.recorder = FakeRecorder()
                self.target_processed_counts = {}
                self.target_title_processed_counts = {}
                self.target_spec_processed_counts = {}
                self.runtime_failed_target_spec_keys = set()
                self.runtime_failed_target_titles = set()
                self.partial_action_failed_target_spec_keys = set()
                self.comments_sent_count = 0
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

        task = XHSNurtureSearchTask(
            keyword="建发璟园",
            target_users=(),
            target_note_specs=(
                {
                    "note_id": "note-partial",
                    "target_users": ["苏州璟园吴月妍"],
                    "note_title_keywords": ["姑苏院墅生活"],
                },
            ),
        )
        spec_key = _target_note_spec_key(task.target_note_specs[0], default_keyword=task.keyword)
        fake_flow = FakeFlow()

        def configure(flow, *, keyword, target_users, target_note_title_keywords=None, target_note_specs=None):
            flow.config.keyword = keyword
            flow.config.target_users = list(target_users or [])
            flow.config.target_note_title_keywords = list(target_note_title_keywords or [])
            flow.config.target_note_specs = list(target_note_specs or [])
            flow.target_processed_counts = {}
            flow.target_title_processed_counts = {}
            flow.target_spec_processed_counts = {
                _target_note_spec_key(spec, default_keyword=keyword): 0
                for spec in (target_note_specs or [])
            }
            flow.runtime_failed_target_spec_keys = set()
            flow.runtime_failed_target_titles = set()
            flow.partial_action_failed_target_spec_keys = set()

        def restore(flow, state):
            state = state or {}
            flow.target_spec_processed_counts.update(
                state.get("target_spec_processed_counts") or {}
            )
            flow.partial_action_failed_target_spec_keys = set(
                state.get("partial_action_failed_target_spec_keys") or []
            )

        def export(flow):
            return {
                "target_processed_counts": {},
                "target_title_processed_counts": {},
                "target_spec_processed_counts": dict(flow.target_spec_processed_counts),
                "runtime_failed_target_spec_keys": [],
                "runtime_failed_target_titles": [],
                "partial_action_failed_target_spec_keys": sorted(
                    flow.partial_action_failed_target_spec_keys
                ),
                "processed_card_signatures": [],
                "rejected_card_signatures": ["card-partial"],
            }

        def run_probe(flow, **_kwargs):
            flow.partial_action_failed_target_spec_keys.add(spec_key)
            return {
                "processed_notes": 0,
                "processed_target_counts": {},
                "processed_target_title_counts": {},
                "completed_all_targets": False,
                "remaining_target_users": [],
                "remaining_target_title_keywords": ["姑苏院墅生活"],
                "partial_action_failed_target_spec_keys": [spec_key],
            }

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            mock.patch.object(xhs_nurture_runner_module, "RUN_ROOT", Path(tmpdir)),
            mock.patch("xhs_nurture_flow.collect_profile_with_retry", return_value={}),
            mock.patch("xhs_nurture_flow.build_own_identities", return_value=[]),
            mock.patch("xhs_nurture_flow.build_interaction_flow", return_value=fake_flow),
            mock.patch("xhs_nurture_flow.prepare_interaction_session", return_value=None),
            mock.patch("xhs_nurture_flow.configure_interaction_flow_task", side_effect=configure),
            mock.patch("xhs_nurture_flow.restore_interaction_flow_task_state", side_effect=restore),
            mock.patch("xhs_nurture_flow.export_interaction_flow_task_state", side_effect=export),
            mock.patch("xhs_nurture_flow.run_probe_style_iteration", side_effect=run_probe),
            mock.patch("xhs_nurture_flow.write_json", return_value=None),
        ):
            result = xhs_nurture_runner_module._run_nurture_sync(
                XHSNurtureRuntime(
                    host="192.168.2.1",
                    adb_port=30001,
                    cloud_name="slot-test",
                ),
                options=XHSNurtureOptions(
                    keyword=task.keyword,
                    target_users=(),
                    search_tasks=(task,),
                    duration_minutes=0.1,
                    max_iterations=1,
                    iteration_gap_seconds=0,
                ),
            )

        progress = result["nurture"]["search_task_progress"][0]
        self.assertFalse(progress["exhausted"])
        self.assertTrue(progress["partial_action_failed"])
        self.assertEqual(
            progress["target_note_specs"][0]["status"],
            "partial_action_failed",
        )
        summary = result["nurture"]["target_note_package_summary"]
        self.assertEqual(summary["target_note_partial_action_failed"], 1)
        self.assertEqual(summary["target_note_unfound"], 0)
        self.assertEqual(summary["target_note_runtime_failed"], 0)

    def test_target_note_package_uses_global_remaining_time_not_normal_slice(self):
        task = XHSNurtureSearchTask(
            keyword="建发璟园",
            target_users=(),
            target_note_specs=tuple({"note_id": f"note-{index}"} for index in range(5)),
        )

        self.assertEqual(
            _target_note_package_slice_seconds(
                task,
                configured_slice_seconds=60.0,
                remaining_time_seconds=3600.0,
            ),
            3600.0,
        )
        self.assertEqual(
            _target_note_package_slice_seconds(
                task,
                configured_slice_seconds=60.0,
                remaining_time_seconds=120.0,
            ),
            120.0,
        )

    def test_target_note_options_never_shorten_browse_below_four_seconds(self):
        options = BatchNurtureService._build_nurture_options(
            {
                "execution_strategy": "single",
                "search_tasks": [
                    {
                        "keyword": "建发云湖上",
                        "target_note_specs": [
                            {
                                "note_id": "note-a",
                                "keyword": "建发云湖上",
                                "target_users": ["云湖上顾阳"],
                                "title": "一湖三校两商圈！沙洲湖改善住区醇熟配套",
                            }
                        ],
                    }
                ],
                "min_dwell_seconds": 1.0,
                "max_dwell_seconds": 2.0,
            }
        )

        self.assertGreaterEqual(options.min_dwell_seconds, 4.0)
        self.assertGreaterEqual(options.max_dwell_seconds, options.min_dwell_seconds)

    def test_actual_note_browse_elapsed_time_is_not_shorter_than_planned_dwell(self):
        class Recorder:
            def emit_action(self, *_args, **_kwargs):
                return None

        class Device:
            def window_size(self):
                return (1440, 3120)

            def swipe(self, *_args, **_kwargs):
                return None

        flow = SimpleNamespace(
            current_content_type="note",
            current_detail_author="云湖上顾阳",
            d=Device(),
            recorder=Recorder(),
        )
        clock = [0.0]

        def fake_pause(_flow, _action, *, min_seconds, **_kwargs):
            clock[0] += float(min_seconds)
            return float(min_seconds)

        def fake_sleep(seconds):
            clock[0] += max(0.0, float(seconds or 0.0))

        with (
            mock.patch.object(nurture_flow.random, "uniform", return_value=4.0),
            mock.patch.object(nurture_flow.random, "randint", return_value=0),
            mock.patch.object(nurture_flow.time, "monotonic", side_effect=lambda: clock[0]),
            mock.patch.object(nurture_flow.time, "sleep", side_effect=fake_sleep),
            mock.patch.object(nurture_flow, "_random_pause", side_effect=fake_pause),
        ):
            started_at = clock[0]
            result = nurture_flow._random_browse_note(
                flow,
                note_index=1,
                target_user="云湖上顾阳",
                search_keyword="建发云湖上",
                min_dwell_seconds=4.0,
                max_dwell_seconds=4.0,
                min_swipes=0,
                max_swipes=0,
            )
            elapsed = clock[0] - started_at

        self.assertEqual(result["browse_seconds"], 4.0)
        self.assertGreaterEqual(result["actual_browse_seconds"], result["browse_seconds"])
        self.assertGreaterEqual(elapsed, result["browse_seconds"])

    def test_target_note_spec_key_keeps_link_only_notes_distinct(self):
        specs = _normalize_target_note_specs(
            [
                {"keyword": "建发璟园", "note_id": "note-a"},
                {"keyword": "建发璟园", "note_id": "note-b"},
            ]
        )

        self.assertEqual(len(specs), 2)
        self.assertNotEqual(specs[0]["key"], specs[1]["key"])
        self.assertEqual([item["note_id"] for item in specs], ["note-a", "note-b"])

    def test_screenshot_first_card_title_matches_target_spec(self):
        specs = _normalize_target_note_specs(
            [
                {
                    "keyword": "建发云湖上",
                    "note_id": "6a487ba0000000001003e894",
                    "target_users": ["云湖上顾阳"],
                    "note_title_keywords": ["一湖三校两商圈，沙洲湖改善住区醇熟配"],
                }
            ]
        )

        matched = _match_target_note_spec(
            author="云湖上顾阳",
            title="一湖三校两商圈，沙洲湖改善住区醇熟配套 买房先看地段，建发云湖上",
            specs=specs,
            search_keyword="建发云湖上",
        )

        self.assertIsNotNone(matched)
        self.assertEqual(matched["key"], specs[0]["key"])

    def test_initial_search_wait_ignores_stale_pre_switch_cards(self):
        class Device:
            def window_size(self):
                return (1440, 3120)

        old_cards = [
            SearchResultCard(bounds=(80, 260, 680, 980), title="旧结果A", author="旧作者A"),
            SearchResultCard(bounds=(730, 260, 1330, 980), title="旧结果B", author="旧作者B"),
        ]
        new_cards = [
            SearchResultCard(bounds=(80, 260, 680, 980), title="一湖三校两商圈", author="云湖上顾阳"),
            SearchResultCard(bounds=(730, 260, 1330, 980), title="其它新结果", author="新作者B"),
        ]
        previous_signature = "|".join(
            interact_note._build_card_signature(card) for card in old_cards
        )

        with (
            mock.patch.object(
                interact_note,
                "_collect_note_cards",
                side_effect=[old_cards, old_cards, new_cards],
            ) as collect_mock,
            mock.patch.object(interact_note.time, "monotonic", side_effect=[0.0, 0.1, 0.2, 0.3]),
            mock.patch.object(interact_note.time, "sleep", return_value=None),
        ):
            visible_count = _wait_for_initial_search_cards_settled(
                Device(),
                timeout=5.5,
                previous_signature=previous_signature,
                require_new_signature=True,
            )

        self.assertEqual(visible_count, 2)
        self.assertEqual(collect_mock.call_count, 3)

    def test_initial_title_wait_rejects_different_stale_cards_until_query_matches(self):
        class Device:
            def window_size(self):
                return (1440, 3120)

        previous_cards = [
            SearchResultCard(bounds=(80, 260, 680, 980), title="旧结果底部A", author="旧作者A"),
            SearchResultCard(bounds=(730, 260, 1330, 980), title="旧结果底部B", author="旧作者B"),
        ]
        stale_top_cards = [
            SearchResultCard(bounds=(80, 260, 680, 980), title="爆火的建发云湖上，究竟有什么魅力", author="张家港建发云湖上-乔禹"),
            SearchResultCard(bounds=(730, 260, 1330, 980), title="谁不爱！自带高阶会所的湖居洋房", author="建发云湖上邱阳"),
        ]
        current_title_cards = [
            SearchResultCard(bounds=(80, 260, 680, 980), title="一湖三校两商圈，沙洲湖改善住区醇熟配套 买房先看地段", author="云湖上顾阳"),
            SearchResultCard(bounds=(730, 260, 1330, 980), title="其它新结果", author="新作者B"),
        ]
        previous_signature = "|".join(
            interact_note._build_card_signature(card) for card in previous_cards
        )

        with (
            mock.patch.object(
                interact_note,
                "_collect_note_cards",
                side_effect=[stale_top_cards, stale_top_cards, current_title_cards],
            ) as collect_mock,
            mock.patch.object(interact_note.time, "monotonic", side_effect=[0.0, 0.1, 0.2, 0.3]),
            mock.patch.object(interact_note.time, "sleep", return_value=None),
        ):
            visible_count = _wait_for_initial_search_cards_settled(
                Device(),
                timeout=5.5,
                previous_signature=previous_signature,
                require_new_signature=True,
                expected_texts=["一湖三校两商圈沙洲湖改善住区醇熟配套"],
                require_expected_match=True,
            )

        self.assertEqual(visible_count, 2)
        self.assertEqual(collect_mock.call_count, 3)

    def test_top_clipped_title_target_author_is_detected_by_source_spec(self):
        specs = _normalize_target_note_specs([
            {
                "keyword": "建发云湖上",
                "note_id": "note-a",
                "target_users": ["云湖上顾阳"],
                "note_title_keywords": ["一湖三校两商圈，沙洲湖改善住区醇熟配套"],
            }
        ])

        class Device:
            def window_size(self):
                return (1440, 3120)

            def dump_hierarchy(self):
                return """
                <hierarchy>
                  <node text="云湖上顾阳" bounds="[60,410][250,455]" />
                  <node text="3天前" bounds="[60,460][170,500]" />
                </hierarchy>
                """

        self.assertTrue(
            interact_note._top_clipped_target_author_visible(
                Device(),
                target_note_specs=specs,
                source_spec_keys=(specs[0]["key"],),
                search_keyword="建发云湖上",
            )
        )
        self.assertFalse(
            interact_note._top_clipped_target_author_visible(
                Device(),
                target_note_specs=specs,
                source_spec_keys=("other",),
                search_keyword="建发云湖上",
            )
        )

    def test_title_plan_limits_matches_to_source_spec_key(self):
        raw_specs = [
            {
                "keyword": "建发云湖上",
                "note_id": "note-a",
                "target_users": ["云湖上顾阳"],
                "note_title_keywords": ["一湖三校两商圈"],
            },
            {
                "keyword": "建发云湖上",
                "note_id": "note-b",
                "target_users": ["张家港·云湖上"],
                "note_title_keywords": ["张家港｜这届年轻人婚房怎么选？"],
            },
        ]
        normalized_specs = _normalize_target_note_specs(raw_specs)
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_users=["云湖上顾阳", "张家港·云湖上"],
                target_note_specs=raw_specs,
            )
        )
        flow.d = object()
        visible_other_spec_card = SearchResultCard(
            bounds=(80, 300, 680, 980),
            title="张家港｜这届年轻人婚房怎么选？ 遇一人白首，择一城终好",
            author="张家港·云湖上",
            matched_target_user="张家港·云湖上",
        )

        with (
            mock.patch.object(interact_note, "_dump_search_hierarchy", return_value=("", False)),
            mock.patch.object(interact_note, "extract_text_entries", return_value=[]),
            mock.patch.object(interact_note, "_collect_note_cards", return_value=[visible_other_spec_card]),
            mock.patch.object(interact_note, "_collect_target_hint_cards", return_value=[]),
        ):
            flow.current_search_plan_source_spec_keys = (normalized_specs[0]["key"],)
            self.assertIsNone(flow._find_next_target_card(0))

            flow.current_search_plan_source_spec_keys = (normalized_specs[1]["key"],)
            matched = flow._find_next_target_card(0)

        self.assertIsNotNone(matched)
        self.assertEqual(matched.matched_target_spec_key, normalized_specs[1]["key"])

    def test_runner_target_note_spec_key_matches_interaction_normalization(self):
        raw_spec = {
            "keyword": "建发云湖上",
            "note_id": "6a4897400000000007010b8e",
            "target_users": ["云湖上薛万梅（洋房加推）"],
            "note_title_keywords": ["沙洲湖园林洋房"],
        }
        interaction_key = _normalize_target_note_specs([raw_spec])[0]["key"]

        self.assertEqual(
            _target_note_spec_key(raw_spec, default_keyword="建发云湖上"),
            interaction_key,
        )

    def test_random_search_tasks_skip_link_only_target_specs(self):
        options = XHSNurtureOptions(
            keyword="",
            target_users=(),
            random_search_keywords=("随便看看",),
        )
        tasks = [
            XHSNurtureSearchTask(
                keyword="建发云湖上",
                target_users=(),
                target_note_specs=({"note_id": "note-a"},),
            )
        ]

        random_tasks = _build_random_search_tasks(options, tasks)

        self.assertEqual([task.keyword for task in random_tasks], ["随便看看"])

    def test_target_note_comments_do_not_fallback_to_other_note_pool(self):
        flow = object.__new__(XiaohongshuInteractionFlow)
        flow.target_note_specs = [{"key": "assigned"}, {"key": "unassigned"}]
        flow.comment_pool_by_target_spec_key = {"assigned": ["单价多少？"]}
        flow.comment_pool_cursors_by_target_spec_key = {}
        flow.used_comment_texts = set()
        flow.comment_pool = ["不该兜底"]
        flow.comment_cursor = 0
        flow.comments_sent_count = 0
        flow.max_comments = 1

        flow.current_matched_target_spec_key = "unassigned"
        self.assertIsNone(flow._pick_next_comment_text())

        flow.current_matched_target_spec_key = "assigned"
        self.assertEqual(flow._pick_next_comment_text(), "单价多少？")

    def test_target_note_spec_comment_can_repeat_after_used_once(self):
        flow = object.__new__(XiaohongshuInteractionFlow)
        flow.target_note_specs = [{"key": "assigned"}]
        flow.comment_pool_by_target_spec_key = {"assigned": ["单价多少？"]}
        flow.comment_pool_cursors_by_target_spec_key = {}
        flow.used_comment_texts = {"单价多少？"}
        flow.comment_pool = []
        flow.comment_cursor = 0
        flow.comments_sent_count = 1
        flow.max_comments = 2
        flow.current_matched_target_spec_key = "assigned"

        self.assertEqual(flow._pick_next_comment_text(), "单价多少？")

    def test_target_note_assignment_splits_specs_across_accounts(self):
        root_specs = [
            {
                "note_id": f"note-{index}",
                "keyword": "建发太仓朗月",
                "target_users": [f"作者{index}"],
                "note_title_keywords": [f"标题{index}"],
                "comment_pool": [f"这套多少钱{index}？"],
            }
            for index in range(1, 10)
        ]
        config = {
            "comment_pool": ["这套多少钱？", "单价多少？"],
            "target_note_specs": root_specs,
            "search_task_text": "建发太仓朗月\n作者X:不应继承的标题",
        }
        search_tasks = [
            {
                "keyword": "建发太仓朗月",
                "target_note_specs": root_specs,
            }
        ]

        updated, plan = BatchNurtureService._append_target_note_assignment_overrides(
            config,
            account_ids=[101, 102, 103],
            search_tasks=search_tasks,
        )

        self.assertEqual(len(plan), 3)
        self.assertEqual(sum(item["target_count"] for item in plan), 9)
        assigned_keys = [key for item in plan for key in item["target_keys"]]
        self.assertEqual(len(assigned_keys), len(set(assigned_keys)))
        overrides = {item["account_id"]: item["nurture"] for item in updated["overrides"]}
        self.assertEqual(overrides[101]["max_comments"], 3)
        self.assertEqual(len(overrides[101]["search_tasks"][0]["target_note_specs"]), 9)
        self.assertEqual(
            sum(1 for spec in overrides[101]["search_tasks"][0]["target_note_specs"] if spec.get("comment_pool")),
            3,
        )
        effective = BatchNurtureService._resolve_account_specific_config(updated, 101)
        effective_tasks = BatchNurtureService._merge_search_tasks(effective)
        effective_specs = [
            spec
            for task in effective_tasks
            for spec in getattr(task, "target_note_specs", ())
        ]
        self.assertEqual(len(effective_specs), 9)
        self.assertEqual(sum(1 for spec in effective_specs if spec.get("comment_pool")), 3)
        self.assertEqual(BatchNurtureService._normalize_comment_pool(effective), ["单价多少？"])
        with self.assertRaises(RuntimeError):
            BatchNurtureService._append_target_note_assignment_overrides(
                config,
                account_ids=[101, 102, 103],
                search_tasks=search_tasks,
                account_comment_capacity={101: 0, 102: 0, 103: 0},
            )

    def test_target_note_assignment_skips_when_comments_disabled(self):
        config = {
            "comment_generation_mode": "off",
            "max_comments": 0,
            "search_tasks": [
                {
                    "keyword": "建发璟园",
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/6a487bae000000001503d930",
                            "title": "苏州改善必看",
                        }
                    ],
                }
            ],
        }

        updated, plan = BatchNurtureService._append_target_note_assignment_overrides(
            config,
            account_ids=[101],
            search_tasks=config["search_tasks"],
            account_comment_capacity={101: 0},
        )

        self.assertEqual(updated, config)
        self.assertEqual(plan, [])

    def test_hydrate_target_notes_preserves_search_task_packages(self):
        def make_spec(keyword, note_id, title, author):
            url = f"https://www.xiaohongshu.com/discovery/item/{note_id}?source=webshare"
            return {
                "keyword": keyword,
                "source_url": url,
                "note_id": note_id,
                "title": title,
                "author_name": author,
                "body_text": f"{title} 正文",
            }

        groups = [
            (
                "建发璟园",
                [
                    make_spec("建发璟园", "6a4800010000000011111111", "建发璟园改善户型", "璟园顾问A"),
                    make_spec("建发璟园", "6a4800020000000011111111", "姑苏建发璟园来了", "璟园顾问B"),
                ],
            ),
            (
                "建发云湖上",
                [
                    make_spec("建发云湖上", "6a4800030000000011111111", "云湖上洋房实景", "云湖上顾问"),
                ],
            ),
            (
                "建发朗云",
                [
                    make_spec("建发朗云", "6a4800040000000011111111", "朗云总价怎么选", "朗云顾问A"),
                    make_spec("建发朗云", "6a4800050000000011111111", "朗云户型解析", "朗云顾问B"),
                    make_spec("建发朗云", "6a4800060000000011111111", "朗云改善盘", "朗云顾问C"),
                ],
            ),
            (
                "建发太仓朗月",
                [
                    make_spec("建发太仓朗月", "6a4800070000000011111111", "太仓朗月大平层", "朗月顾问"),
                ],
            ),
        ]
        all_specs = [spec for _, specs in groups for spec in specs]
        config = {
            "preserve_search_tasks": True,
            "merge_same_keyword_targets": False,
            "comment_generation_mode": "off",
            "max_comments": 0,
            "target_note_urls": [spec["source_url"] for spec in all_specs],
            "target_note_specs": all_specs,
            "search_tasks": [
                {"keyword": keyword, "target_note_specs": specs}
                for keyword, specs in groups
            ],
        }

        hydrated = asyncio.run(BatchNurtureService._hydrate_target_note_config(config))

        self.assertEqual([task["keyword"] for task in hydrated["search_tasks"]], [keyword for keyword, _ in groups])
        self.assertEqual(
            [len(task["target_note_specs"]) for task in hydrated["search_tasks"]],
            [len(specs) for _, specs in groups],
        )
        self.assertEqual(sum(len(task["target_note_specs"]) for task in hydrated["search_tasks"]), len(all_specs))
        self.assertEqual(len(hydrated["target_note_specs"]), len(all_specs))

    def test_target_note_randomization_keeps_required_interactions_and_comments(self):
        config = {
            "interaction_randomized": True,
            "like": False,
            "collect": False,
            "follow_author": True,
            "like_probability_percent": 0,
            "collect_probability_percent": 0,
            "follow_probability_percent": 0,
            "comment_probability_percent": 0,
            "search_tasks": [
                {
                    "keyword": "建发太仓朗月",
                    "target_note_specs": [
                        {
                            "note_id": "6a44e186000000001603db85",
                            "keyword": "建发太仓朗月",
                            "target_users": ["太仓朗月｜吴小丫"],
                            "note_title_keywords": ["太仓292㎡的标准答案|14m跑道阳台"],
                            "comment_pool": ["292㎡还有吗？"],
                        }
                    ],
                }
            ],
            "max_comments": 1,
        }

        randomized = BatchNurtureService._apply_interaction_randomization(config)
        options = BatchNurtureService._build_nurture_options(config)

        self.assertEqual(BatchNurtureService._normalize_comment_pool(randomized), ["292㎡还有吗？"])
        self.assertEqual(randomized["max_comments"], 1)
        self.assertFalse(randomized["follow_author"])
        self.assertTrue(options.like)
        self.assertTrue(options.collect)
        self.assertEqual(options.comment_pool, ("292㎡还有吗？",))
        self.assertEqual(options.max_comments, 1)

    def test_comment_submission_gate_waits_for_global_interval(self):
        events = []

        class Recorder:
            def emit_action(self, action, **data):
                events.append((action, data))

        with (
            mock.patch.object(interact_note, "COMMENT_GATE_STATE_PATH") as state_path,
            mock.patch.object(interact_note, "COMMENT_GATE_LOCK_PATH") as lock_path,
            mock.patch.object(interact_note, "fcntl", None),
            mock.patch.object(interact_note.time, "time", side_effect=[100.0, 110.0, 130.0]),
            mock.patch.object(interact_note.time, "sleep") as sleep_mock,
        ):
            state_path.parent.mkdir.return_value = None
            state_path.read_text.return_value = '{"last_comment_wall_time": 80.0}'
            lock_path.open.return_value.__enter__.return_value = mock.Mock()
            lock_path.open.return_value.__exit__.return_value = None

            with interact_note._comment_submission_gate(Recorder()):
                pass

        sleep_mock.assert_called_once_with(10.0)
        self.assertEqual(events[0][0], "comment_interval_wait")

    def test_target_query_submission_ledger_blocks_duplicate_submit_and_ensure_retry(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_note_specs=[
                    {
                        "note_id": "note-ledger",
                        "keyword": "建发云湖上",
                        "title": "一湖三校两商圈",
                    }
                ],
            )
        )
        flow.d = object()
        flow.recorder = SimpleNamespace(emit_action=mock.Mock())

        with (
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_submit_search", return_value=True) as submit_mock,
            mock.patch.object(
                interact_note,
                "_ensure_search_results_note_tab_ready",
                return_value=True,
            ) as ensure_mock,
            mock.patch.object(interact_note, "_human_pause"),
        ):
            self.assertTrue(
                flow._resubmit_search_step(
                    "一湖三校两商圈",
                    allow_home_recovery=False,
                )
            )
            self.assertFalse(
                flow._resubmit_search_step(
                    "一湖三校两商圈",
                    allow_home_recovery=False,
                )
            )

        submit_mock.assert_called_once()
        self.assertIs(submit_mock.call_args.kwargs["allow_home_entry"], False)
        self.assertIs(ensure_mock.call_args.kwargs["allow_submit_recovery"], False)
        self.assertIs(ensure_mock.call_args.kwargs["switch_note_tab"], False)

    def test_target_query_reuses_current_results_after_verified_submission(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_note_specs=[
                    {
                        "note_id": "note-verified-results",
                        "keyword": "建发云湖上",
                        "title": "一湖三校两商圈",
                    }
                ],
            )
        )
        flow.d = object()
        flow.recorder = SimpleNamespace(emit_action=mock.Mock())
        flow.current_search_keyword = "建发云湖上"
        flow._mark_target_search_query_active("建发云湖上")

        with (
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=True),
            mock.patch.object(interact_note, "_submit_search") as submit_mock,
        ):
            result = flow._resubmit_search_step(
                "建发云湖上",
                allow_home_recovery=False,
            )

        self.assertTrue(result)
        self.assertTrue(result["reused"])
        submit_mock.assert_not_called()

    def test_empty_next_package_state_preserves_run_level_submitted_query_ledger(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="A包主词",
                target_note_specs=[
                    {
                        "note_id": "note-a",
                        "keyword": "A包主词",
                        "title": "两包共同标题",
                    }
                ],
            )
        )
        flow.recorder = SimpleNamespace(emit_action=mock.Mock())

        flow._mark_target_search_query_active("两包共同标题")

        # B package has no saved state. Restoring it must not erase the
        # account-run ledger created while A was active.
        nurture_flow.restore_interaction_flow_task_state(flow, {})

        self.assertFalse(flow._claim_target_search_submission("两包共同标题"))
        self.assertIn(
            interact_note._normalize_search_query_text("两包共同标题"),
            flow.submitted_search_query_keys,
        )

    def test_failed_target_submit_is_not_recorded_as_successful_query(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_note_specs=[
                    {
                        "note_id": "note-submit-retry",
                        "keyword": "建发云湖上",
                        "title": "一湖三校两商圈",
                    }
                ],
            )
        )
        flow.d = mock.Mock()
        flow.d.app_current.return_value = {
            "package": "com.xingin.xhs",
            "activity": "GlobalSearchActivity",
        }
        flow.recorder = SimpleNamespace(emit_action=mock.Mock())

        with (
            mock.patch.object(interact_note, "_search_results_match_keyword", return_value=False),
            mock.patch.object(interact_note, "_search_results_match_keyword_after_submit", return_value=False),
            mock.patch.object(interact_note, "_submit_search", side_effect=[False, True]) as submit_mock,
            mock.patch.object(interact_note, "_ensure_search_results_note_tab_ready", return_value=True),
            mock.patch.object(interact_note, "_is_search_results_page", return_value=False),
            mock.patch.object(interact_note, "_is_search_input_page", return_value=True),
            mock.patch.object(interact_note, "_is_security_restriction_page", return_value=False),
            mock.patch.object(interact_note, "_human_pause"),
        ):
            self.assertFalse(
                flow._resubmit_search_step("一湖三校两商圈", allow_home_recovery=False)
            )
            self.assertTrue(
                flow._resubmit_search_step("一湖三校两商圈", allow_home_recovery=False)
            )

        self.assertEqual(submit_mock.call_count, 2)
        self.assertIn(
            interact_note._normalize_search_query_text("一湖三校两商圈"),
            flow.submitted_search_query_keys,
        )

    def test_stop_before_open_does_not_touch_search_ui(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(
                keyword="建发云湖上",
                target_note_specs=[
                    {
                        "note_id": "note-stop",
                        "keyword": "建发云湖上",
                        "title": "一湖三校两商圈",
                    }
                ],
            )
        )
        flow.d = object()
        flow._find_next_target_card = mock.Mock()

        result = nurture_flow.run_probe_style_iteration(
            flow,
            iteration_index=1,
            target_notes_per_user=1,
            search_max_scrolls=8,
            min_dwell_seconds=5.0,
            max_dwell_seconds=12.0,
            min_note_swipes=1,
            max_note_swipes=4,
            like=True,
            collect=True,
            stop_requested=lambda: True,
        )

        self.assertTrue(result["stop_requested"])
        self.assertEqual(result["processed_notes"], 0)
        flow._find_next_target_card.assert_not_called()

    def test_home_feed_stop_before_iteration_does_not_touch_ui(self):
        flow = XiaohongshuInteractionFlow(
            interact_note.InteractionFlowConfig(keyword="主搜索词")
        )
        flow.d = object()
        with (
            mock.patch.object(nurture_flow, "is_home_page") as home_mock,
            mock.patch.object(nurture_flow, "return_to_home_without_restart") as return_mock,
        ):
            result = nurture_flow.run_home_feed_browse_iteration(
                flow,
                iteration_index=1,
                max_feed_swipes=3,
                min_dwell_seconds=5.0,
                max_dwell_seconds=12.0,
                min_note_swipes=1,
                max_note_swipes=4,
                stop_requested=lambda: True,
            )

        self.assertTrue(result["stop_requested"])
        home_mock.assert_not_called()
        return_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
