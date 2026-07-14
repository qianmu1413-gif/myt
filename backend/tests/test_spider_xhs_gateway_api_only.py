import os
import sys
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

from app.services import spider_xhs_gateway  # noqa: E402
from app.services.spider_xhs_gateway import SpiderXHSGateway  # noqa: E402


class SpiderXHSGatewayApiOnlyTests(unittest.IsolatedAsyncioTestCase):
    def test_resolve_strategy_forces_api(self):
        settings = SimpleNamespace(XHS_HOTSPOT_SEARCH_STRATEGY="browser")
        with mock.patch.object(
            spider_xhs_gateway.XHSHotspotRuntimeConfig,
            "effective_settings",
            return_value=settings,
        ):
            self.assertEqual(SpiderXHSGateway._resolve_strategy("browser"), "api")
            self.assertEqual(SpiderXHSGateway._resolve_strategy("hybrid"), "api")
            self.assertEqual(SpiderXHSGateway._resolve_strategy(None), "api")

    async def test_harvest_does_not_use_browser_fallback(self):
        auth = {
            "spider_root": str(PROJECT_ROOT / "Spider_XHS"),
            "cookie": "a1=token",
            "cookie_source": "account",
            "cookie_preview": "a1=...",
            "api_base_url": "https://webapi.rednote.com",
            "proxy_url": "socks5h://user:pass@example.com:10808",
            "account_key": "account-1",
            "account_name": "账号 1",
            "probe": {},
        }
        worker_result = {
            "success": True,
            "notes": [],
            "errors": ["关键词 买房: curl: (35) Recv failure: Connection reset by peer"],
            "available_channels": [],
            "summary": {},
        }

        with mock.patch.object(
            SpiderXHSGateway,
            "resolve_auth",
            return_value=auth,
        ), mock.patch.object(
            SpiderXHSGateway,
            "_harvest_with_worker",
            return_value=worker_result,
        ) as worker_mock:
            with self.assertRaises(spider_xhs_gateway.SpiderXHSGatewayError) as raised:
                await SpiderXHSGateway.harvest_hotspots(
                    channels=[],
                    keywords=["买房"],
                    channel_limit=1,
                    keyword_limit=1,
                    sort_type_choice=2,
                    note_time=0,
                    force_detail=False,
                    search_strategy="browser",
                )

        self.assertIn("Rednote 搜索接口", str(raised.exception))
        self.assertEqual(worker_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
