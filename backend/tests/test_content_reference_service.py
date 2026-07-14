import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.content_reference_service import ContentReferenceService  # noqa: E402


class ContentReferenceServiceTest(unittest.TestCase):
    def test_reference_raw_payload_keeps_comment_preview_and_source_meta(self):
        payload = {
            "raw_payload": {"note": {"id": "abc"}},
            "source_meta": {"author_avatar_url": "https://example.com/avatar.jpg"},
            "comment_preview": [{"content": "价格多少", "like_count": 3}],
        }

        raw_payload = ContentReferenceService._reference_raw_payload(payload)

        self.assertEqual(raw_payload["source_meta"]["author_avatar_url"], "https://example.com/avatar.jpg")
        self.assertEqual(raw_payload["comment_preview"][0]["content"], "价格多少")

    def test_load_reference_payload_keeps_html_engagement(self):
        note_url = "https://www.xiaohongshu.com/discovery/item/abc123"

        def fake_html_fetch(url, cookie, source_kind, source_label, proxies):
            self.assertEqual(url, note_url)
            return {
                "source_url": url,
                "source_note_id": "abc123",
                "author_name": "楼盘账号",
                "title": "楼盘封面标题",
                "body_text": "正文摘要",
                "cover_image_url": "https://sns-webpic-qc.xhscdn.com/a.jpg",
                "image_urls": ["https://sns-webpic-qc.xhscdn.com/a.jpg"],
                "engagement": {
                    "liked_count": 67,
                    "collected_count": 12,
                    "comment_count": 5,
                },
                "tags": ["付费流", "房地产"],
                "source_meta": {"detail_source": "html_fallback"},
                "raw_payload": {},
            }

        with mock.patch.object(ContentReferenceService, "_resolve_short_link", return_value=note_url), mock.patch(
            "app.services.xhs_hotspot_runtime_config.XHSHotspotRuntimeConfig.requests_proxies",
            return_value=None,
        ), mock.patch("app.services.spider_xhs_worker._fetch_html_note_fallback", side_effect=fake_html_fetch):
            payload = asyncio.run(ContentReferenceService.load_reference_payload(note_url))

        self.assertEqual(payload["title"], "楼盘封面标题")
        self.assertEqual(payload["cover_image_url"], "https://sns-webpic-qc.xhscdn.com/a.jpg")
        self.assertEqual(payload["engagement"]["liked_count"], 67)
        self.assertEqual(payload["engagement"]["collected_count"], 12)
        self.assertEqual(payload["engagement"]["comment_count"], 5)


if __name__ == "__main__":
    unittest.main()
