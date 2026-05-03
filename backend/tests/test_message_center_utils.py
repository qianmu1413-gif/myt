import os
import sys
import unittest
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
