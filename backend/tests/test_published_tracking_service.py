import os
import json
import sys
import tempfile
import unittest
from pathlib import Path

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

from app.services.published_tracking_service import (  # noqa: E402
    collect_target_note_tracking_candidates,
    ensure_target_note_links_tracked,
)


class PublishedTrackingServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "published-tracking-test.db"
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

    async def test_collects_target_note_links_from_nested_nurture_config(self):
        url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=webshare"
        config = {
            "target_notes_text": f"98 【果然，太仓朗月只会超越它自己！】 {url}",
            "search_tasks": [
                {
                    "keyword": "太仓朗月",
                    "target_note_specs": [
                        {
                            "source_url": url,
                            "note_id": "6a4261ac000000001700897b",
                            "title": "果然，太仓朗月只会超越它自己！",
                            "comment_pool": ["位置在哪里", "还有房源吗"],
                        }
                    ],
                }
            ],
            "defaults": {
                "post_register_nurture": {
                    "target_note_urls": [url],
                }
            },
        }

        candidates = collect_target_note_tracking_candidates(config)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["url"], url)
        self.assertEqual(candidates[0]["spec"]["title"], "果然，太仓朗月只会超越它自己！")

    async def test_ensure_target_note_links_tracked_upserts_without_duplicates(self):
        url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=webshare"
        config = {
            "target_note_urls": [url],
            "target_note_specs": [
                {
                    "source_url": url,
                    "note_id": "6a4261ac000000001700897b",
                    "title": "果然，太仓朗月只会超越它自己！",
                    "author_name": "太仓朗月|路玉",
                }
            ],
        }

        async with self.session_factory() as session:
            first = await ensure_target_note_links_tracked(session, config, source_label="测试养号目标笔记")
            await session.commit()
            second = await ensure_target_note_links_tracked(session, config, source_label="测试养号目标笔记")
            await session.commit()
            count = (
                await session.execute(text("SELECT COUNT(*) FROM note_publish_dispatches"))
            ).scalar_one()
            row = (
                await session.execute(
                    text(
                        """
                        SELECT source_project_id, title, note_link, status
                        FROM note_publish_dispatches
                        LIMIT 1
                        """
                    )
                )
            ).mappings().one()

        self.assertEqual(first["imported_count"], 1)
        self.assertEqual(second["existing_count"], 1)
        self.assertEqual(count, 1)
        self.assertEqual(row["source_project_id"], "manual-track")
        self.assertEqual(row["title"], "果然，太仓朗月只会超越它自己！")
        self.assertIn("6a4261ac", row["note_link"])
        self.assertEqual(row["status"], "published")

    async def test_placeholder_tracking_record_is_completed_by_new_snapshot(self):
        url = "https://www.xiaohongshu.com/discovery/item/6a4261ac000000001700897b?source=webshare"
        placeholder_config = {
            "target_note_urls": [url],
            "target_note_specs": [
                {
                    "source_url": url,
                    "note_id": "6a4261ac000000001700897b",
                }
            ],
        }
        complete_config = {
            "target_note_urls": [url],
            "target_note_specs": [
                {
                    "source_url": url,
                    "note_id": "6a4261ac000000001700897b",
                    "title": "果然，太仓朗月只会超越它自己！",
                    "body_text": "太仓朗月 292㎡ 大平层",
                    "cover_image_url": "https://img.example/cover.webp",
                    "comment_pool": ["292单价多少"],
                }
            ],
        }

        async with self.session_factory() as session:
            await ensure_target_note_links_tracked(session, placeholder_config, source_label="测试养号目标笔记")
            await session.commit()
            await ensure_target_note_links_tracked(session, complete_config, source_label="测试养号目标笔记")
            await session.commit()
            payload_text = (
                await session.execute(text("SELECT payload FROM note_publish_dispatches LIMIT 1"))
            ).scalar_one()

        payload = json.loads(payload_text)
        snapshot = payload["note_snapshot"]
        self.assertEqual(snapshot["title"], "果然，太仓朗月只会超越它自己！")
        self.assertEqual(snapshot["fetch_status"], "provided")
        self.assertEqual(snapshot["cover_image_url"], "https://img.example/cover.webp")
        self.assertEqual(payload["ai_comments"], ["292单价多少"])


if __name__ == "__main__":
    unittest.main()
