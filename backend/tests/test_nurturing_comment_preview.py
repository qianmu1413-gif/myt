import sys
import unittest
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1 import batch as batch_api  # noqa: E402
from app.api.v1 import account_ops  # noqa: E402
from app.api.v1 import nurturing  # noqa: E402
from app.api.v1.nurturing import NurtureCommentPreviewRequest  # noqa: E402


class NurtureCommentPreviewTests(unittest.IsolatedAsyncioTestCase):
    def test_ai_batch_requires_confirmed_per_note_comments(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            nurturing._ensure_ai_comments_confirmed(
                {
                    "comment_generation_mode": "ai_from_note",
                    "max_comments": 1,
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                            "title": "第一篇",
                            "comment_pool": [],
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)

    def test_ai_batch_requires_confirmed_comments_inside_overrides(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            nurturing._ensure_ai_comments_confirmed(
                {
                    "comment_generation_mode": "off",
                    "overrides": [
                        {
                            "account_id": 1,
                            "nurture": {
                                "comment_generation_mode": "ai_from_note",
                                "max_comments": 1,
                                "comment_preview_confirmed": True,
                                "search_tasks": [
                                    {
                                        "keyword": "中铁咏月台",
                                        "target_note_specs": [
                                            {
                                                "source_url": "https://www.xiaohongshu.com/discovery/item/222",
                                                "keyword": "中铁咏月台",
                                                "title": "第二篇",
                                                "comment_pool": [],
                                            }
                                        ],
                                    }
                                ],
                            },
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("确认", str(ctx.exception.detail))

    def test_ai_batch_accepts_confirmed_per_note_comments(self):
        nurturing._ensure_ai_comments_confirmed(
            {
                "comment_generation_mode": "ai_from_note",
                "comment_preview_confirmed": True,
                "max_comments": 1,
                "target_note_specs": [
                    {
                        "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                        "title": "第一篇",
                        "comment_pool": ["现在单价多少"],
                        "comment_source": {"source": "gateway:test", "provider_status": "gpt_live"},
                    }
                ],
            }
        )

    def test_ai_batch_rejects_historical_fallback_comments(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            nurturing._ensure_ai_comments_confirmed(
                {
                    "comment_generation_mode": "ai_from_note",
                    "comment_preview_confirmed": True,
                    "max_comments": 1,
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                            "title": "第一篇",
                            "comment_pool": ["现在单价多少"],
                            "comment_source": {"source": "fallback:rule_based"},
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("来源异常", str(ctx.exception.detail))

    def test_ai_batch_rejects_unknown_comment_source(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            nurturing._ensure_ai_comments_confirmed(
                {
                    "comment_generation_mode": "ai_from_note",
                    "comment_preview_confirmed": True,
                    "max_comments": 1,
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                            "title": "第一篇",
                            "comment_pool": ["现在单价多少"],
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("来源异常", str(ctx.exception.detail))

    def test_ai_batch_requires_comments_for_every_target_url(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            nurturing._ensure_ai_comments_confirmed(
                {
                    "comment_generation_mode": "ai_from_note",
                    "comment_preview_confirmed": True,
                    "max_comments": 1,
                    "target_note_urls": [
                        "https://www.xiaohongshu.com/discovery/item/111?xsec_token=a",
                        "https://www.xiaohongshu.com/discovery/item/222?xsec_token=b",
                    ],
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/111?xsec_token=c",
                            "comment_pool": ["现在单价多少"],
                            "comment_source": {"source": "gateway:test"},
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("1 条目标笔记未生成评论", str(ctx.exception.detail))

    def test_target_links_require_primary_search_keyword(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            nurturing._ensure_target_links_have_keywords(
                {
                    "target_note_urls": ["https://www.xiaohongshu.com/discovery/item/111"],
                    "target_note_specs": [
                        {
                            "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                            "comment_pool": ["现在单价多少"],
                            "comment_source": {"source": "gateway:test"},
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("主搜索词", str(ctx.exception.detail))

    def test_account_ops_nurture_payload_preserves_target_comment_fields(self):
        request = account_ops.AccountOpsNurtureBatchRequest(
            account_ids=[1],
            defaults=account_ops.AccountOpsDefaults(
                nurture=account_ops.AccountOpsNurtureDefaults(
                    comment_generation_mode="ai_from_note",
                    comment_preview_confirmed=True,
                    target_note_urls=["https://www.xiaohongshu.com/discovery/item/111"],
                    search_tasks=[
                        account_ops.AccountOpsNurtureSearchTask(
                            keyword="中铁咏月台",
                            target_note_specs=[
                                {
                                    "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                                    "comment_pool": ["现在单价多少"],
                                    "comment_source": {"source": "gateway:test"},
                                }
                            ],
                        )
                    ],
                    preserve_search_tasks=True,
                    merge_same_keyword_targets=False,
                )
            ),
        )

        payload = account_ops._flatten_nurture_config(request)

        self.assertTrue(payload["comment_preview_confirmed"])
        self.assertEqual(payload["comment_generation_mode"], "ai_from_note")
        self.assertFalse(payload["merge_same_keyword_targets"])
        self.assertEqual(payload["search_tasks"][0]["target_note_specs"][0]["comment_source"]["source"], "gateway:test")

    def test_post_register_nurture_uses_same_ai_comment_gate(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            batch_api._ensure_post_register_nurture_ai_comments_confirmed(
                {
                    "defaults": {
                        "post_register_nurture": {
                            "enabled": True,
                            "comment_generation_mode": "ai_from_note",
                            "max_comments": 1,
                            "target_note_specs": [
                                {
                                    "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                                    "keyword": "建发璟园",
                                    "title": "第一篇",
                                    "comment_pool": [],
                                }
                            ],
                        }
                    }
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("确认", str(ctx.exception.detail))

        plan = batch_api.BatchNurturePlan(
            enabled=True,
            comment_generation_mode="ai_from_note",
            comment_preview_confirmed=True,
            max_comments=1,
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                    "keyword": "建发璟园",
                    "title": "第一篇",
                    "comment_pool": ["现在单价多少"],
                    "comment_source": {"source": "gateway:test", "provider_status": "gpt_live"},
                }
            ],
        ).model_dump()
        self.assertTrue(plan["comment_preview_confirmed"])
        batch_api._ensure_post_register_nurture_ai_comments_confirmed(
            {"defaults": {"post_register_nurture": plan}}
        )

    async def test_post_register_nurture_hydrates_target_note_packages(self):
        calls = []

        async def fake_hydrate(plan):
            calls.append(plan)
            return {**plan, "hydrated": True}

        config = {
            "defaults": {
                "post_register_nurture": {
                    "enabled": True,
                    "comment_generation_mode": "off",
                    "search_tasks": [
                        {
                            "keyword": "中铁咏月台",
                            "target_note_specs": [
                                {
                                    "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                                    "keyword": "中铁咏月台",
                                    "package_id": "pkg-a",
                                }
                            ],
                        }
                    ],
                }
            },
            "accounts": [
                {
                    "nurture": {
                        "enabled": True,
                        "comment_generation_mode": "off",
                        "target_note_specs": [
                            {
                                "source_url": "https://www.xiaohongshu.com/discovery/item/222",
                                "keyword": "太仓朗月",
                            }
                        ],
                        "search_tasks": [
                            {
                                "keyword": "太仓朗月",
                                "target_note_specs": [
                                    {"source_url": "https://www.xiaohongshu.com/discovery/item/222"}
                                ],
                            }
                        ],
                    }
                }
            ],
        }

        with mock.patch(
            "app.services.batch_nurture_service.BatchNurtureService._hydrate_target_note_config",
            new=fake_hydrate,
        ):
            result = await batch_api._hydrate_post_register_nurture_targets(config)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["target_note_urls"], ["https://www.xiaohongshu.com/discovery/item/111"])
        self.assertEqual(calls[1]["target_note_urls"], ["https://www.xiaohongshu.com/discovery/item/222"])
        self.assertTrue(calls[0]["preserve_search_tasks"])
        self.assertFalse(calls[0]["merge_same_keyword_targets"])
        self.assertTrue(result["defaults"]["post_register_nurture"]["hydrated"])
        self.assertTrue(result["accounts"][0]["nurture"]["hydrated"])

    def test_post_register_nurture_uses_same_target_keyword_gate(self):
        with self.assertRaises(nurturing.HTTPException) as ctx:
            batch_api._ensure_post_register_nurture_ai_comments_confirmed(
                {
                    "defaults": {
                        "post_register_nurture": {
                            "enabled": True,
                            "comment_generation_mode": "off",
                            "target_note_specs": [
                                {"source_url": "https://www.xiaohongshu.com/discovery/item/111"}
                            ],
                        }
                    }
                }
            )

        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("主搜索词", str(ctx.exception.detail))

    async def test_preview_prefers_unique_candidate_before_duplicate_fallback(self):
        async def fake_generate(note, *, style, count):
            self.assertGreaterEqual(count, 5)
            if note["title"] == "第一篇":
                return {
                    "comments": ["总价多少", "第一篇独有"],
                    "provider_status": "gpt_live",
                    "source": "gateway:test",
                }
            return {
                "comments": ["总价多少", "第二篇独有"],
                "provider_status": "gpt_live",
                "source": "gateway:test",
            }

        request = NurtureCommentPreviewRequest(
            target_note_urls=[
                "https://www.xiaohongshu.com/discovery/item/111",
                "https://www.xiaohongshu.com/discovery/item/222",
            ],
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/111",
                    "title": "第一篇",
                    "body_text": "约292平方米大平层",
                },
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/222",
                    "title": "第二篇",
                    "body_text": "14m阳台改善户型",
                },
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch.object(nurturing.ContentAIService, "generate_note_comments", side_effect=fake_generate):
            response = await nurturing.preview_nurturing_comments(request)

        items = response["data"]["items"]
        self.assertEqual(items[0]["comments"], ["总价多少"])
        self.assertEqual(items[1]["comments"], ["第二篇独有"])

    async def test_preview_keeps_provider_status_when_ai_returns_no_comments(self):
        async def fake_generate(note, *, style, count):
            return {
                "comments": [],
                "provider_status": "gpt_error:test-provider-down",
                "source": "gateway_error",
            }

        request = NurtureCommentPreviewRequest(
            target_note_urls=["https://www.xiaohongshu.com/discovery/item/333"],
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/333",
                    "title": "第三篇",
                    "body_text": "小户型价格咨询",
                }
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch.object(nurturing.ContentAIService, "generate_note_comments", side_effect=fake_generate):
            response = await nurturing.preview_nurturing_comments(request)

        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], [])
        self.assertEqual(item["provider_status"], "gpt_error:test-provider-down")
        self.assertEqual(response["data"]["message"], "AI 网关连接失败，暂未生成评论：gpt_error:test-provider-down")

    async def test_ai_preview_regenerates_instead_of_reusing_provided_comments(self):
        async def fake_generate(note, *, style, count):
            return {
                "comments": ["现在单价多少"],
                "provider_status": "gpt_live",
                "source": "gateway:test",
            }

        request = NurtureCommentPreviewRequest(
            target_note_urls=["https://www.xiaohongshu.com/discovery/item/444"],
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/444",
                    "title": "吴中主城|得房率高达116%的花园平墅",
                    "body_text": "中铁咏月台改善户型",
                    "ai_comments": ["116%得房率怎么做到的"],
                }
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch.object(nurturing.ContentAIService, "generate_note_comments", side_effect=fake_generate) as mocked:
            response = await nurturing.preview_nurturing_comments(request)

        mocked.assert_awaited_once()
        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], ["现在单价多少"])
        self.assertEqual(item["provider_status"], "gpt_live")
        self.assertEqual(item["source"], "gateway:test")

    async def test_ai_preview_does_not_generate_from_placeholder_snapshot(self):
        async def fake_load_reference_payload(url):
            return {
                "source_url": url,
                "source_note_id": "6a44e19b000000001003ff4b",
                "title": "待补全对标笔记 1003ff4b",
                "body_text": "当前未配置小红书解析服务，已先保存链接。配置解析服务后可重新导入获取正文和图片。",
                "fetch_status": "placeholder",
                "fetch_error": "未配置解析服务",
            }

        request = NurtureCommentPreviewRequest(
            target_note_urls=["https://www.xiaohongshu.com/discovery/item/6a44e19b000000001003ff4b"],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch.object(nurturing.ContentReferenceService, "load_reference_payload", side_effect=fake_load_reference_payload), mock.patch(
            "app.services.content_ai_service.AI_GATEWAY.is_text_configured",
            return_value=True,
        ), mock.patch.object(nurturing.ContentAIService, "_chat_json", new=mock.AsyncMock()) as mocked_chat:
            response = await nurturing.preview_nurturing_comments(request)

        mocked_chat.assert_not_awaited()
        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], [])
        self.assertEqual(item["provider_status"], "gpt_missing_note_content")
        self.assertEqual(item["source"], "note_content_missing")
        self.assertEqual(response["data"]["message"], "笔记内容未提取到，暂未生成评论：gpt_missing_note_content")

    async def test_ai_preview_does_not_generate_from_timeout_title_only_snapshot(self):
        request = NurtureCommentPreviewRequest(
            target_note_urls=["https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4"],
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4",
                    "title": "吴中主城|得房率高达116%的花园平墅",
                    "body_text": "",
                    "fetch_status": "timeout",
                    "fetch_error": "笔记提取耗时较长，暂未生成 AI 评论，保存后后台继续补全快照",
                }
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            nurturing.ContentAIService,
            "_chat_json",
            new=mock.AsyncMock(),
        ) as mocked_chat:
            response = await nurturing.preview_nurturing_comments(request)

        mocked_chat.assert_not_awaited()
        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], [])
        self.assertEqual(item["provider_status"], "gpt_missing_note_content")
        self.assertEqual(item["fetch_status"], "timeout")

    async def test_ai_preview_does_not_generate_from_provided_title_only_snapshot(self):
        request = NurtureCommentPreviewRequest(
            target_note_urls=["https://www.xiaohongshu.com/discovery/item/6a487bae000000001503d930"],
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a487bae000000001503d930",
                    "title": "苏州改善必看！半年去化神速的顶流红盘",
                    "body_text": "",
                    "fetch_status": "provided",
                }
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            nurturing.ContentAIService,
            "_chat_json",
            new=mock.AsyncMock(),
        ) as mocked_chat:
            response = await nurturing.preview_nurturing_comments(request)

        mocked_chat.assert_not_awaited()
        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], [])
        self.assertEqual(item["provider_status"], "gpt_missing_note_content")
        self.assertEqual(item["fetch_status"], "provided")

    async def test_ai_preview_does_not_generate_from_pasted_share_title_when_snapshot_times_out(self):
        url = "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4?source=webshare"
        share_text = (
            "94 【吴中主城|得房率高达116%的花园平墅 - 中铁咏月台|孙巧楠 | 小红书 - 你的生活兴趣社区】 "
            f"😆 D0fs9fDyQavh2Av 😆 {url}"
        )

        request = NurtureCommentPreviewRequest(
            target_note_urls=[url],
            target_notes_text=share_text,
            target_note_specs=[
                {
                    "source_url": url,
                    "title": "吴中主城|得房率高达116%的花园平墅",
                    "body_text": "",
                    "fetch_status": "timeout",
                    "fetch_error": "笔记提取耗时较长，暂未生成 AI 评论，保存后后台继续补全快照",
                }
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch.object(nurturing.ContentAIService, "generate_note_comments", new=mock.AsyncMock()) as mocked:
            response = await nurturing.preview_nurturing_comments(request)

        mocked.assert_not_awaited()
        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], [])
        self.assertEqual(item["provider_status"], "gpt_missing_note_content")
        self.assertEqual(response["data"]["message"], "笔记内容未提取到，暂未生成评论：gpt_missing_note_content")

    async def test_ai_preview_does_not_generate_from_error_title_only_snapshot(self):
        request = NurtureCommentPreviewRequest(
            target_note_urls=["https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4"],
            target_note_specs=[
                {
                    "source_url": "https://www.xiaohongshu.com/discovery/item/6a44d597000000001c0267d4",
                    "title": "吴中主城|得房率高达116%的花园平墅",
                    "body_text": "已先保存链接，后台可继续补全正文、图片和互动数据。",
                    "fetch_error": "笔记提取耗时较长，已先返回可编辑标题和评论语，保存后后台继续补全",
                }
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch("app.services.content_ai_service.AI_GATEWAY.is_text_configured", return_value=True), mock.patch.object(
            nurturing.ContentAIService,
            "_chat_json",
            new=mock.AsyncMock(),
        ) as mocked_chat:
            response = await nurturing.preview_nurturing_comments(request)

        mocked_chat.assert_not_awaited()
        item = response["data"]["items"][0]
        self.assertEqual(item["comments"], [])
        self.assertEqual(item["provider_status"], "gpt_missing_note_content")

    async def test_preview_handles_more_than_ten_target_notes(self):
        async def fake_generate(note, *, style, count):
            return {
                "comments": [f"{note['title']}怎么了解"],
                "provider_status": "gpt_live",
                "source": "gateway:test",
            }

        urls = [
            f"https://www.xiaohongshu.com/discovery/item/6a44e{i:014d}"
            for i in range(18)
        ]
        request = NurtureCommentPreviewRequest(
            target_note_urls=urls,
            target_note_specs=[
                {
                    "source_url": url,
                    "title": f"第{i + 1}篇",
                    "body_text": "改善户型咨询",
                }
                for i, url in enumerate(urls)
            ],
            comment_generation_mode="ai_from_note",
            max_comments=1,
        )

        with mock.patch.object(nurturing.ContentAIService, "generate_note_comments", side_effect=fake_generate):
            response = await nurturing.preview_nurturing_comments(request)

        items = response["data"]["items"]
        self.assertEqual(len(items), 18)
        self.assertEqual(items[-1]["comments"], ["第18篇怎么了解"])


if __name__ == "__main__":
    unittest.main()
