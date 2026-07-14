import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import BackgroundTasks
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1 import account_ops  # noqa: E402
from app.api.v1.account_ops import (  # noqa: E402
    AccountOpsManualTrackPreviewRequest,
    AccountOpsManualTrackRequest,
)


class ManualTrackingReuseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "manual-tracking-reuse.db"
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
                        id INTEGER PRIMARY KEY,
                        avatar_url VARCHAR(1000),
                        avatar_local_path VARCHAR(1000)
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE note_publish_dispatches (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        client_note_id VARCHAR(191) NOT NULL UNIQUE,
                        source_project_id VARCHAR(191),
                        source_project_name VARCHAR(255),
                        account_id INTEGER NOT NULL,
                        account_name VARCHAR(255),
                        title VARCHAR(255),
                        batch_id VARCHAR(100),
                        status VARCHAR(32) DEFAULT 'queued',
                        attempt_count INTEGER DEFAULT 1,
                        note_link VARCHAR(1000),
                        error_message VARCHAR(1000),
                        payload TEXT,
                        published_at DATETIME,
                        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )

    async def asyncTearDown(self):
        await self.engine.dispose()
        self._tmpdir.cleanup()

    async def _seed_existing_record(self, session: AsyncSession) -> None:
        url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=old"
        payload = {
            "channel": "manual_tracking",
            "tracking_type": "note",
            "tracking_target": url,
            "tracking_category": "常规追踪",
            "operator_note": "",
            "ai_comments": ["还有房源吗"],
            "note_snapshot": {
                "source_url": url,
                "source_note_id": "6a4261ac000000001700897b",
                "author_name": "太仓朗月|路玉",
                "title": "已入库标题",
                "body_text": "已入库正文",
                "cover_image_url": "https://img.example/cover.jpg",
                "image_urls": ["https://img.example/cover.jpg"],
                "fetch_status": "fetched",
                "fetched_at": "2026-07-03T10:00:00",
            },
        }
        await session.execute(
            text(
                """
                INSERT INTO note_publish_dispatches (
                    client_note_id, source_project_id, source_project_name, account_id,
                    account_name, title, status, note_link, payload, published_at, updated_at
                ) VALUES (
                    'manual-track-note-existing', 'manual-track', '手动追踪 · 常规追踪', 1,
                    '太仓朗月|路玉', '已入库标题', 'published', :url, :payload,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                """
            ),
            {"url": url, "payload": json.dumps(payload, ensure_ascii=False)},
        )
        await session.commit()

    async def _seed_placeholder_record(self, session: AsyncSession) -> None:
        url = "https://www.xiaohongshu.com/discovery/item/1003ff4b0000000000000000?source=old"
        payload = {
            "channel": "manual_tracking",
            "tracking_type": "note",
            "tracking_target": url,
            "tracking_category": "常规追踪",
            "operator_note": "",
            "ai_comments": ["被你刷到了"],
            "note_snapshot": {
                "source_url": url,
                "source_note_id": "1003ff4b0000000000000000",
                "title": "待补全对标笔记 1003ff4b",
                "body_text": "已先保存链接，后台可继续补全正文、图片和互动数据。",
                "cover_image_url": "",
                "image_urls": [],
                "fetch_status": "provided",
                "fetched_at": "2026-07-03T10:00:00",
            },
        }
        await session.execute(
            text(
                """
                INSERT INTO note_publish_dispatches (
                    client_note_id, source_project_id, source_project_name, account_id,
                    account_name, title, status, note_link, payload, published_at, updated_at
                ) VALUES (
                    'manual-track-note-placeholder', 'manual-track', '手动追踪 · 常规追踪', 1,
                    '手动追踪', '待补全对标笔记 1003ff4b', 'published', :url, :payload,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                """
            ),
            {"url": url, "payload": json.dumps(payload, ensure_ascii=False)},
        )
        await session.commit()

    async def test_preview_reuses_existing_record_without_extracting_again(self):
        variant_url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=new_share"
        async with self.session_factory() as session:
            await self._seed_existing_record(session)
            original_preview = account_ops._preview_manual_track_target

            async def fail_if_called(*args, **kwargs):
                raise AssertionError("should not extract an already tracked note")

            account_ops._preview_manual_track_target = fail_if_called
            try:
                result = await account_ops.preview_manual_tracking_record(
                    AccountOpsManualTrackPreviewRequest(
                        target_type="note",
                        target=variant_url,
                        category="常规追踪",
                    ),
                    db=session,
                )
            finally:
                account_ops._preview_manual_track_target = original_preview

        self.assertTrue(result["success"])
        self.assertEqual(result["message"], "笔记已在发布追踪中，直接复用已有记录")
        self.assertTrue(result["data"]["reused_existing"])
        self.assertEqual(result["data"]["client_note_id"], "manual-track-note-existing")
        self.assertEqual(result["data"]["snapshot"]["cover_image_url"], "https://img.example/cover.jpg")
        self.assertEqual(result["data"]["ai_comments"], ["还有房源吗"])

    async def test_preview_generates_missing_comments_for_reused_record(self):
        variant_url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=new_share"
        async with self.session_factory() as session:
            await self._seed_existing_record(session)
            row = (
                await session.execute(
                    text("SELECT payload FROM note_publish_dispatches WHERE client_note_id = 'manual-track-note-existing'")
                )
            ).mappings().one()
            payload = json.loads(row["payload"])
            payload.pop("ai_comments", None)
            payload.pop("comment_source", None)
            await session.execute(
                text(
                    "UPDATE note_publish_dispatches SET payload = :payload WHERE client_note_id = 'manual-track-note-existing'"
                ),
                {"payload": json.dumps(payload, ensure_ascii=False)},
            )
            await session.commit()

            original_generate = account_ops._generate_track_comments

            async def fake_generate(snapshot, *, style, count):
                self.assertEqual(snapshot["title"], "已入库标题")
                return {
                    "comments": ["现在单价多少"],
                    "provider_status": "gpt_live",
                    "source": "unit",
                }

            account_ops._generate_track_comments = fake_generate
            try:
                result = await account_ops.preview_manual_tracking_record(
                    AccountOpsManualTrackPreviewRequest(
                        target_type="note",
                        target=variant_url,
                        category="常规追踪",
                        generate_comments=True,
                    ),
                    db=session,
                )
            finally:
                account_ops._generate_track_comments = original_generate

        self.assertTrue(result["success"])
        self.assertTrue(result["data"]["reused_existing"])
        self.assertEqual(result["data"]["ai_comments"], ["现在单价多少"])
        self.assertEqual(result["data"]["comment_source"]["provider_status"], "gpt_live")

    async def test_preview_refreshes_existing_comments_when_requested(self):
        variant_url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=new_share"
        async with self.session_factory() as session:
            await self._seed_existing_record(session)
            original_preview = account_ops._preview_manual_track_target
            original_generate = account_ops._generate_track_comments

            async def fail_if_called(*args, **kwargs):
                raise AssertionError("should not extract an already tracked note")

            async def fake_generate(snapshot, *, style, count):
                self.assertEqual(snapshot["title"], "已入库标题")
                return {
                    "comments": ["现在单价多少", "总价多少"],
                    "provider_status": "gpt_live",
                    "source": "unit",
                }

            account_ops._preview_manual_track_target = fail_if_called
            account_ops._generate_track_comments = fake_generate
            try:
                result = await account_ops.preview_manual_tracking_record(
                    AccountOpsManualTrackPreviewRequest(
                        target_type="note",
                        target=variant_url,
                        category="常规追踪",
                        generate_comments=True,
                        refresh_comments=True,
                    ),
                    db=session,
                )
            finally:
                account_ops._preview_manual_track_target = original_preview
                account_ops._generate_track_comments = original_generate

        self.assertTrue(result["success"])
        self.assertTrue(result["data"]["reused_existing"])
        self.assertEqual(result["data"]["ai_comments"], ["现在单价多少", "总价多少"])
        self.assertEqual(result["data"]["comment_source"]["provider_status"], "gpt_live")

    async def test_create_updates_existing_record_without_duplicate_extract(self):
        variant_url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=new_share"
        async with self.session_factory() as session:
            await self._seed_existing_record(session)
            original_preview = account_ops._preview_manual_track_target

            async def fail_if_called(*args, **kwargs):
                raise AssertionError("should not extract an already tracked note")

            account_ops._preview_manual_track_target = fail_if_called
            try:
                result = await account_ops.create_manual_tracking_record(
                    AccountOpsManualTrackRequest(
                        target_type="note",
                        target=variant_url,
                        category="常规追踪",
                        title="用户改过的标题",
                        ai_comments=["现在还有优惠吗"],
                    ),
                    BackgroundTasks(),
                    db=session,
                )
            finally:
                account_ops._preview_manual_track_target = original_preview

            count = (await session.execute(text("SELECT COUNT(*) FROM note_publish_dispatches"))).scalar_one()
            row = (
                await session.execute(
                    text("SELECT title, payload FROM note_publish_dispatches WHERE client_note_id = 'manual-track-note-existing'")
                )
            ).mappings().one()

        payload = json.loads(row["payload"])
        self.assertTrue(result["success"])
        self.assertEqual(result["message"], "已在发布追踪中，未重复提取")
        self.assertEqual(count, 1)
        self.assertEqual(row["title"], "用户改过的标题")
        self.assertEqual(payload["ai_comments"], ["现在还有优惠吗"])
        self.assertEqual(payload["note_snapshot"]["title"], "用户改过的标题")

    async def test_preview_refreshes_placeholder_record(self):
        variant_url = "https://www.xiaohongshu.com/discovery/item/1003ff4b0000000000000000?source=new_share"
        async with self.session_factory() as session:
            await self._seed_placeholder_record(session)
            original_preview = account_ops._preview_manual_track_target
            calls = 0

            async def fake_preview(*args, **kwargs):
                nonlocal calls
                calls += 1
                return {
                    "title": "真实标题",
                    "account_name": "真实作者",
                    "note_link": variant_url,
                    "status": "published",
                    "snapshot": {
                        "source_url": variant_url,
                        "source_note_id": "1003ff4b0000000000000000",
                        "author_name": "真实作者",
                        "title": "真实标题",
                        "body_text": "真实正文",
                        "cover_image_url": "https://img.example/real.jpg",
                        "image_urls": ["https://img.example/real.jpg"],
                        "fetch_status": "fetched",
                    },
                    "ai_comments": ["真实评论"],
                    "comment_source": {"source": "test"},
                }

            account_ops._preview_manual_track_target = fake_preview
            try:
                result = await account_ops.preview_manual_tracking_record(
                    AccountOpsManualTrackPreviewRequest(
                        target_type="note",
                        target=variant_url,
                        category="常规追踪",
                    ),
                    db=session,
                )
            finally:
                account_ops._preview_manual_track_target = original_preview

        self.assertEqual(calls, 1)
        self.assertEqual(result["message"], "笔记已提取")
        self.assertEqual(result["data"]["snapshot"]["cover_image_url"], "https://img.example/real.jpg")

    async def test_create_fills_placeholder_record_without_duplicate(self):
        variant_url = "https://www.xiaohongshu.com/discovery/item/1003ff4b0000000000000000?source=new_share"
        async with self.session_factory() as session:
            await self._seed_placeholder_record(session)
            original_preview = account_ops._preview_manual_track_target

            async def fake_preview(*args, **kwargs):
                return {
                    "title": "真实标题",
                    "account_name": "真实作者",
                    "note_link": variant_url,
                    "status": "published",
                    "snapshot": {
                        "source_url": variant_url,
                        "source_note_id": "1003ff4b0000000000000000",
                        "author_name": "真实作者",
                        "title": "真实标题",
                        "body_text": "真实正文",
                        "cover_image_url": "https://img.example/real.jpg",
                        "image_urls": ["https://img.example/real.jpg"],
                        "fetch_status": "fetched",
                    },
                    "ai_comments": ["真实评论"],
                    "comment_source": {"source": "test"},
                }

            account_ops._preview_manual_track_target = fake_preview
            try:
                result = await account_ops.create_manual_tracking_record(
                    AccountOpsManualTrackRequest(
                        target_type="note",
                        target=variant_url,
                        category="常规追踪",
                        generate_comments=False,
                    ),
                    BackgroundTasks(),
                    db=session,
                )
            finally:
                account_ops._preview_manual_track_target = original_preview

            count = (await session.execute(text("SELECT COUNT(*) FROM note_publish_dispatches"))).scalar_one()
            row = (
                await session.execute(
                    text("SELECT title, payload FROM note_publish_dispatches WHERE client_note_id = 'manual-track-note-placeholder'")
                )
            ).mappings().one()

        payload = json.loads(row["payload"])
        self.assertTrue(result["success"])
        self.assertEqual(result["message"], "已补全发布追踪里的笔记快照")
        self.assertEqual(count, 1)
        self.assertEqual(row["title"], "真实标题")
        self.assertEqual(payload["note_snapshot"]["cover_image_url"], "https://img.example/real.jpg")
        self.assertEqual(payload["note_snapshot"]["fetch_status"], "fetched")

    async def test_preview_prefers_fetched_duplicate_over_exact_placeholder(self):
        placeholder_url = "https://www.xiaohongshu.com/discovery/item/1003ff4b0000000000000000"
        fetched_url = "https://www.xiaohongshu.com/discovery/item/1003ff4b0000000000000000?source=webshare"
        async with self.session_factory() as session:
            await self._seed_placeholder_record(session)
            await session.execute(
                text(
                    """
                    INSERT INTO note_publish_dispatches (
                        client_note_id, source_project_id, source_project_name, account_id,
                        account_name, title, status, note_link, payload, published_at, updated_at
                    ) VALUES (
                        'manual-track-note-fetched-duplicate', 'manual-track', '手动追踪 · 常规追踪', 1,
                        '真实作者', '真实标题', 'published', :url, :payload,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                    )
                    """
                ),
                {
                    "url": fetched_url,
                    "payload": json.dumps(
                        {
                            "channel": "manual_tracking",
                            "tracking_type": "note",
                            "tracking_target": fetched_url,
                            "tracking_category": "常规追踪",
                            "note_snapshot": {
                                "source_url": fetched_url,
                                "source_note_id": "1003ff4b0000000000000000",
                                "author_name": "真实作者",
                                "title": "真实标题",
                                "body_text": "真实正文",
                                "cover_image_url": "https://img.example/real.jpg",
                                "image_urls": ["https://img.example/real.jpg"],
                                "fetch_status": "fetched",
                            },
                        },
                        ensure_ascii=False,
                    ),
                },
            )
            await session.commit()
            original_preview = account_ops._preview_manual_track_target

            async def fail_if_called(*args, **kwargs):
                raise AssertionError("should reuse the fetched duplicate")

            account_ops._preview_manual_track_target = fail_if_called
            try:
                result = await account_ops.preview_manual_tracking_record(
                    AccountOpsManualTrackPreviewRequest(
                        target_type="note",
                        target=placeholder_url,
                        category="常规追踪",
                    ),
                    db=session,
                )
            finally:
                account_ops._preview_manual_track_target = original_preview

        self.assertEqual(result["data"]["client_note_id"], "manual-track-note-fetched-duplicate")
        self.assertEqual(result["data"]["snapshot"]["cover_image_url"], "https://img.example/real.jpg")


if __name__ == "__main__":
    unittest.main()
