import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.xhs_message_center import XHSMessageCenterService  # noqa: E402
from app.services.inbox_workbench_service import InboxWorkbenchService  # noqa: E402
from app.services.xhs_account_profile_sync import XHSAccountProfileSyncService  # noqa: E402
from app.services.xhs_readonly_scan import XHSReadonlyScanService  # noqa: E402


class MessageCenterUtilityTests(unittest.TestCase):
    def test_derive_conversation_keeps_latest_message_when_existing_time_is_missing(self):
        conversations = XHSMessageCenterService._derive_conversations_from_messages(
            [
                {
                    "source": "database",
                    "conversation_key": "conversation-1",
                    "sender_name": "客户A",
                    "is_incoming": True,
                    "content_text": "这条没有时间",
                    "sent_at": None,
                },
                {
                    "source": "database",
                    "conversation_key": "conversation-1",
                    "sender_name": "客户A",
                    "is_incoming": True,
                    "content_text": "这条有时间，应该成为最新消息",
                    "sent_at": "2026-04-24T10:00:00+00:00",
                },
            ],
            {"owner_name": "账号A", "owner_user_id": "owner-1"},
        )

        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0]["last_message_text"], "这条有时间，应该成为最新消息")
        self.assertEqual(conversations[0]["last_message_at"], "2026-04-24T10:00:00+00:00")
        self.assertEqual(conversations[0]["unread_count"], 0)

    def test_extract_notification_items_keeps_direct_message_notifications(self):
        raw_text = """
Notification List:
  NotificationRecord(pkg=com.xingin.xhs user=UserHandle{0} id=1 tag=null)
    category=msg
    android.title=小红书
    android.text=你收到一条新的私信
    postTime=1777045200000
"""

        conversations, messages = XHSMessageCenterService._extract_notification_items(raw_text)

        self.assertEqual(len(conversations), 1)
        self.assertEqual(len(messages), 1)
        self.assertEqual(conversations[0]["last_message_text"], "你收到一条新的私信")
        self.assertEqual(conversations[0]["metadata_json"]["notification_kind"], "direct_message")

    def test_extract_notification_items_filters_marketing_and_recommendations(self):
        raw_text = """
Notification List:
  NotificationRecord(pkg=com.xingin.xhs user=UserHandle{0} id=1 tag=null)
    android.title=热点｜苏州的紫藤秘境藏不住了
    android.text=苏州紫藤迎来最佳观赏期，快来捕捉江南春色
    postTime=1777045200000
  NotificationRecord(pkg=com.xingin.xhs user=UserHandle{0} id=2 tag=null)
    android.title=您有1份首单补贴
    android.text=小红书市集新人专区，券后低至0.1元，点击速抢>>
    postTime=1777045201000
  NotificationRecord(pkg=com.xingin.xhs user=UserHandle{0} id=3 tag=null)
    android.title=微博
    android.text=国投白银LOF又要停牌了
    postTime=1777045202000
  NotificationRecord(pkg=com.xingin.xhs user=UserHandle{0} id=4 tag=null)
    android.title=小红书通知
    android.text=小红书 有可用升级
    postTime=1777045203000
"""

        conversations, messages = XHSMessageCenterService._extract_notification_items(raw_text)

        self.assertEqual(conversations, [])
        self.assertEqual(messages, [])

    def test_extract_notification_items_filters_generic_xhs_private_wording(self):
        raw_text = """
Notification List:
  NotificationRecord(pkg=com.xingin.xhs user=UserHandle{0} id=1 tag=null)
    android.title=小红书
    android.text=帮看老师回复，放在评论区或者私信
    postTime=1777045200000
"""

        conversations, messages = XHSMessageCenterService._extract_notification_items(raw_text)

        self.assertEqual(conversations, [])
        self.assertEqual(messages, [])

    def test_account_matches_owner_profile_by_red_id(self):
        account = SimpleNamespace(xhs_user_id="27239564242")

        matched = XHSMessageCenterService._account_matches_owner_profile(
            account,
            {
                "owner_user_id": "69daa4160000000026039859",
                "owner_red_id": "27239564242",
                "owner_internal_user_id": "69daa4160000000026039859",
            },
        )

        self.assertTrue(matched)

    def test_account_matches_owner_profile_by_internal_uid(self):
        account = SimpleNamespace(xhs_user_id="69daa4160000000026039859")

        matched = XHSMessageCenterService._account_matches_owner_profile(
            account,
            {
                "owner_user_id": "69daa4160000000026039859",
                "owner_red_id": "27239564242",
                "owner_internal_user_id": "69daa4160000000026039859",
            },
        )

        self.assertTrue(matched)

    def test_filter_display_conversations_hides_system_database_events(self):
        conversations = XHSMessageCenterService._filter_display_conversations(
            [
                {
                    "id": 1,
                    "source": "database",
                    "conversation_key": "eventNotification@69daa4160000000026039859",
                    "title": "eventNotification@69daa4160000000026039859",
                    "last_message_text": "创作者周报送达04.13-04.19",
                    "last_message_at": "2026-04-20T08:00:05+00:00",
                },
                {
                    "id": 2,
                    "source": "database",
                    "conversation_key": "69eb0f4a000000000d035c00",
                    "peer_name": "徐予予",
                    "title": "徐予予",
                    "last_message_text": "有推荐吗",
                    "last_message_at": "2026-04-24T14:06:10+00:00",
                },
            ]
        )

        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0]["conversation_key"], "69eb0f4a000000000d035c00")

    def test_filter_display_conversations_hides_prdownloader_rows(self):
        conversations = XHSMessageCenterService._filter_display_conversations(
            [
                {
                    "id": 1,
                    "source": "database",
                    "conversation_key": "-2125843526",
                    "title": "-2125843526",
                    "metadata_json": {"table": "prdownloader", "database": "prdownloader.db"},
                },
                {
                    "id": 2,
                    "source": "database",
                    "conversation_key": "69eb0f4a000000000d035c00",
                    "peer_name": "徐予予",
                    "title": "徐予予",
                    "last_message_text": "有推荐吗",
                },
            ]
        )

        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0]["conversation_key"], "69eb0f4a000000000d035c00")

    def test_filter_display_conversations_hides_stranger_bucket(self):
        conversations = XHSMessageCenterService._filter_display_conversations(
            [
                {
                    "id": 1,
                    "source": "database",
                    "conversation_key": "stranger@6a021f4f000000000d034c01",
                    "title": "stranger@6a021f4f000000000d034c01",
                    "last_message_text": ": 什么价格",
                    "metadata_json": {"table": "chat_set", "database": "msgDB"},
                },
                {
                    "id": 2,
                    "source": "database",
                    "conversation_key": "5fb87573000000000101daba",
                    "peer_name": "小芋玉",
                    "title": "小芋玉",
                    "last_message_text": "什么价格",
                },
            ]
        )

        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0]["conversation_key"], "5fb87573000000000101daba")

    def test_parse_sqlite_database_skips_prdownloader_cache_rows(self):
        db_path = PROJECT_ROOT / "run-logs" / "message-center" / "cache" / "8" / "databases" / "prdownloader.db"
        if not db_path.exists():
            self.skipTest("本地没有 prdownloader 测试缓存")

        conversations, messages, _ = XHSMessageCenterService._parse_sqlite_database(
            db_path,
            {"owner_name": "账号A"},
        )

        self.assertEqual(conversations, [])
        self.assertEqual(messages, [])

    def test_extract_message_direction_uses_conversation_identity_for_outgoing_messages(self):
        is_incoming = XHSMessageCenterService._extract_message_direction(
            {
                "sender_user_id": "69daa4160000000026039859",
            },
            {
                "owner_user_id": "27239564242",
                "owner_red_id": "27239564242",
            },
            conversation_key="69eb0f4a000000000d035c00",
            sender_user_id="69daa4160000000026039859",
        )

        self.assertFalse(is_incoming)

    def test_extract_message_direction_keeps_peer_messages_incoming(self):
        is_incoming = XHSMessageCenterService._extract_message_direction(
            {
                "sender_user_id": "69eb0f4a000000000d035c00",
            },
            {
                "owner_user_id": "27239564242",
                "owner_red_id": "27239564242",
            },
            conversation_key="69eb0f4a000000000d035c00",
            sender_user_id="69eb0f4a000000000d035c00",
        )

        self.assertTrue(is_incoming)

    def test_resolve_outgoing_sender_name_keeps_actual_generated_alias(self):
        sender_name = XHSMessageCenterService._resolve_outgoing_sender_name(
            "小红薯69DC16E1",
            {"owner_name": "周予安子"},
            fallback_name="27239564242",
        )

        self.assertEqual(sender_name, "小红薯69DC16E1")

    def test_resolve_outgoing_sender_name_prefers_owner_name_over_internal_uid(self):
        sender_name = XHSMessageCenterService._resolve_outgoing_sender_name(
            "69daa4160000000026039859",
            {"owner_name": "周予安子"},
            fallback_name="27239564242",
        )

        self.assertEqual(sender_name, "周予安子")

    def test_resolve_identity_display_name_keeps_current_snapshot_name(self):
        sender_name = XHSMessageCenterService._resolve_identity_display_name(
            "69daa4160000000026039859",
            "小红薯69DC16E1",
            {"69daa4160000000026039859": "周予安子"},
            fallback_name="69daa4160000000026039859",
        )

        self.assertEqual(sender_name, "小红薯69DC16E1")

    def test_is_conversation_summary_table_skips_chat_digest_rows(self):
        self.assertTrue(
            XHSMessageCenterService._is_conversation_summary_table(
                "chat",
                ["chat_id", "nickname", "last_message_content", "unread_count", "last_activated_at"],
            )
        )
        self.assertFalse(
            XHSMessageCenterService._is_conversation_summary_table(
                "message",
                ["id", "chat_id", "sender", "receiver", "content", "content_type", "search_text", "create_time"],
            )
        )

    def test_extract_message_text_prefers_search_text_over_status_msg(self):
        content_text = XHSMessageCenterService._extract_message_text_from_row(
            {
                "chat_id": "69eb0f4a000000000d035c00",
                "content_type": 3,
                "search_text": "上海眼镜店求推荐！800度想配蔡司",
                "msg": "ok",
            }
        )

        self.assertEqual(content_text, "上海眼镜店求推荐！800度想配蔡司")

    def test_inbox_running_seat_prefers_live_owner_name_over_profile_alias(self):
        account_name = InboxWorkbenchService._resolve_seat_account_name(
            canonical={
                "display_name": "周予安子",
                "nickname": "周予安子",
                "xhs_user_id": "69daa4160000000026039859",
                "data_freshness": "realtime",
            },
            latest_real={
                "owner_name": "小红薯69DC16E1",
            },
            latest_any=None,
            runtime={
                "is_running": True,
                "cloud_name": "云机A",
            },
        )

        self.assertEqual(account_name, "小红薯69DC16E1")

    def test_inbox_online_state_requires_confirmed_account_binding(self):
        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 12,
                "display_name": "周予安子",
                "xhs_user_id": "27239564242",
                "current_cloud_instance_id": 8,
                "data_freshness": "offline",
            },
            runtime={"is_running": True},
            current_binding=SimpleNamespace(is_current=True),
            device=SimpleNamespace(current_account_id=12),
        )

        self.assertTrue(is_online)
        self.assertEqual(reason, "current_runtime_binding")

    def test_inbox_running_cloud_without_confirmed_xhs_account_stays_offline(self):
        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 12,
                "display_name": "周予安子",
                "xhs_user_id": "27239564242",
                "current_cloud_instance_id": 8,
                "data_freshness": "offline",
            },
            runtime={"is_running": True},
            current_binding=None,
            device=SimpleNamespace(current_account_id=99),
        )

        self.assertFalse(is_online)
        self.assertEqual(reason, "runtime_unverified")

    def test_inbox_online_state_rejects_unreachable_device_api(self):
        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 12,
                "display_name": "周予安子",
                "xhs_user_id": "27239564242",
                "current_cloud_instance_id": 8,
                "data_freshness": "realtime",
            },
            runtime={"is_running": True},
            current_binding=SimpleNamespace(is_current=True),
            device=SimpleNamespace(current_account_id=12),
            device_api_reachable=False,
        )

        self.assertFalse(is_online)
        self.assertEqual(reason, "device_api_unreachable")

    def test_inbox_online_state_uses_latest_device_observation_over_stale_binding(self):
        latest_observation = SimpleNamespace(account_id=150)
        latest_observation.observed_at = InboxWorkbenchService._now()

        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 150,
                "display_name": "苏州买房找老吴",
                "xhs_user_id": "49917865939",
                "current_cloud_instance_id": 1,
                "data_freshness": "realtime",
            },
            runtime={"is_running": True},
            current_binding=None,
            device=SimpleNamespace(current_account_id=16),
            latest_observation=latest_observation,
        )

        self.assertTrue(is_online)
        self.assertEqual(reason, "latest_device_observation")

        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 16,
                "display_name": "叶知意",
                "xhs_user_id": "95125181737",
                "current_cloud_instance_id": 1,
                "data_freshness": "realtime",
            },
            runtime={"is_running": True},
            current_binding=SimpleNamespace(is_current=True),
            device=SimpleNamespace(current_account_id=16),
            latest_observation=latest_observation,
        )

        self.assertFalse(is_online)
        self.assertEqual(reason, "latest_device_observation_mismatch")

    def test_inbox_online_state_rejects_old_device_observation(self):
        from datetime import timedelta

        old_observation = SimpleNamespace(
            account_id=150,
            observed_at=InboxWorkbenchService._now() - timedelta(seconds=3600),
        )

        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 150,
                "display_name": "苏州买房找老吴",
                "xhs_user_id": "49917865939",
                "current_cloud_instance_id": 1,
                "data_freshness": "realtime",
            },
            runtime={"is_running": True},
            current_binding=None,
            device=SimpleNamespace(current_account_id=150),
            latest_observation=old_observation,
        )

        self.assertTrue(is_online)
        self.assertEqual(reason, "device_current_account")

    def test_inbox_online_state_does_not_let_stale_observation_hide_current_binding(self):
        from datetime import timedelta

        old_observation = SimpleNamespace(
            account_id=150,
            observed_at=InboxWorkbenchService._now() - timedelta(seconds=3600),
        )

        is_online, reason = InboxWorkbenchService._resolve_online_state(
            account={
                "id": 151,
                "display_name": "苏州顶顶豪宅",
                "xhs_user_id": "49912957842",
                "current_cloud_instance_id": 2,
                "data_freshness": "realtime",
            },
            runtime={"is_running": True},
            current_binding=SimpleNamespace(is_current=True),
            device=SimpleNamespace(current_account_id=151),
            latest_observation=old_observation,
        )

        self.assertTrue(is_online)
        self.assertEqual(reason, "current_runtime_binding")

    def test_profile_refresh_required_for_generated_name_without_avatar(self):
        account = SimpleNamespace(
            profile_synced_at=None,
            display_name="小红薯6A036E28",
            nickname="小红薯6A036E28",
            xhs_user_id="95125758746",
            avatar_url=None,
            avatar_local_path=None,
        )

        needs_refresh = XHSAccountProfileSyncService._account_needs_profile_refresh(
            account,
            stale_before=InboxWorkbenchService._now(),
        )

        self.assertTrue(needs_refresh)

    def test_profile_refresh_skips_recent_real_name_with_avatar(self):
        account = SimpleNamespace(
            profile_synced_at=InboxWorkbenchService._now(),
            display_name="苏州买房专业户",
            nickname="苏州买房专业户",
            xhs_user_id="95125758746",
            avatar_url="https://sns-avatar-qc.xhscdn.com/avatar/a?imageView2/2/w/540/format/webp",
            avatar_local_path=None,
        )

        needs_refresh = XHSAccountProfileSyncService._account_needs_profile_refresh(
            account,
            stale_before=datetime.fromtimestamp(0, tz=timezone.utc),
        )

        self.assertFalse(needs_refresh)

    def test_auto_discovery_refreshes_stale_device_observation_even_when_profile_complete(self):
        from datetime import timedelta

        old_observation = SimpleNamespace(observed_at=InboxWorkbenchService._now() - timedelta(seconds=3600))

        self.assertTrue(
            XHSAccountProfileSyncService._observation_needs_refresh(
                old_observation,
                stale_before=InboxWorkbenchService._now() - timedelta(seconds=120),
            )
        )

    def test_readonly_sync_dedupe_window_stays_below_online_freshness_window(self):
        self.assertLessEqual(XHSAccountProfileSyncService._readonly_sync_dedupe_window_seconds(), 60)

    def test_local_cached_message_asset_avatar_is_displayable(self):
        avatar = XHSMessageCenterService._normalize_public_avatar_ref(
            "/message-assets/message-center/remote-avatars/a.jpg",
            None,
        )

        self.assertEqual(avatar[0], "/message-assets/message-center/remote-avatars/a.jpg")

    def test_web_read_marker_keeps_old_snapshot_from_restoring_unread_badge(self):
        metadata = {
            "web_read_last_message_at": "2026-05-21T10:00:00+00:00",
            "web_read_last_message_text": "已读到这里",
        }

        self.assertTrue(
            XHSMessageCenterService._web_read_covers_snapshot_unread(
                metadata,
                last_message_at="2026-05-21T10:00:00+00:00",
                last_message_text="已读到这里",
            )
        )

    def test_web_read_marker_allows_newer_snapshot_to_restore_unread_badge(self):
        metadata = {
            "web_read_last_message_at": "2026-05-21T10:00:00+00:00",
            "web_read_last_message_text": "已读到这里",
        }

        self.assertFalse(
            XHSMessageCenterService._web_read_covers_snapshot_unread(
                metadata,
                last_message_at="2026-05-21T10:01:00+00:00",
                last_message_text="新的客户消息",
            )
        )

    def test_named_database_discovery_only_checks_message_database_files(self):
        class FakeClient:
            def __init__(self):
                self.commands = []

            def execute_adb_command(self, command):
                self.commands.append(command)
                return {
                    "code": 200,
                    "ret": "\n".join(
                        [
                            "/data/data/com.xingin.xhs/databases/msgDB|100|10",
                            "/data/data/com.xingin.xhs/databases/msgDB-wal|200|11",
                            "/data/data/com.xingin.xhs/databases/msgDB-shm|50|12",
                        ]
                    ),
                }

        client = FakeClient()

        main_files, companions = XHSReadonlyScanService.discover_database_files(
            client,
            "/data/data/com.xingin.xhs",
            database_name_filter=("msgDB",),
        )

        self.assertEqual([item.name for item in main_files], ["msgDB"])
        self.assertEqual(set(Path(path).name for path in companions), {"msgDB-wal", "msgDB-shm"})
        self.assertEqual(len(client.commands), 1)
        self.assertIn("msgDB", client.commands[0])
        self.assertNotIn("find", client.commands[0])
        self.assertNotIn("hedwig.db", client.commands[0])

    def test_named_database_discovery_can_skip_shm_for_realtime_reads(self):
        class FakeClient:
            def __init__(self):
                self.commands = []

            def execute_adb_command(self, command):
                self.commands.append(command)
                return {
                    "code": 200,
                    "ret": "\n".join(
                        [
                            "/data/data/com.xingin.xhs/databases/msgDB|100|10",
                            "/data/data/com.xingin.xhs/databases/msgDB-wal|200|11",
                        ]
                    ),
                }

        client = FakeClient()

        main_files, companions = XHSReadonlyScanService.discover_database_files(
            client,
            "/data/data/com.xingin.xhs",
            database_name_filter=("msgDB",),
            database_companion_suffixes=("-wal",),
        )

        self.assertEqual([item.name for item in main_files], ["msgDB"])
        self.assertEqual(set(Path(path).name for path in companions), {"msgDB-wal"})
        self.assertIn("msgDB-wal", client.commands[0])
        self.assertNotIn("msgDB-shm", client.commands[0])
