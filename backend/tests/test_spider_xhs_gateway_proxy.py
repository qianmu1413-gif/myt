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

from app.services import spider_xhs_gateway  # noqa: E402
from app.services.spider_xhs_gateway import SpiderXHSGateway  # noqa: E402


class SpiderXHSGatewayProxyTests(unittest.TestCase):
    def test_global_proxy_overrides_stale_account_proxy(self):
        accounts_json = json.dumps(
            {
                "accounts": [
                    {
                        "key": "account-1",
                        "name": "账号 1",
                        "cookie": "a1=token",
                        "api_base_url": "https://webapi.rednote.com",
                        "proxy_url": "http://127.0.0.1:7890",
                    }
                ]
            }
        )
        settings = SimpleNamespace(
            XHS_HOTSPOT_ACCOUNTS_JSON=accounts_json,
            XHS_HOTSPOT_API_BASE_URL="https://webapi.rednote.com",
            XHS_HOTSPOT_PROXY_URL="socks5h://user:pass@example.com:10808",
            XHS_HOTSPOT_CHROME_PROFILE="",
            XHS_HOTSPOT_COOKIE="",
            XHS_HOTSPOT_AUTO_PROBE_COOKIE=False,
        )

        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.object(
            spider_xhs_gateway.XHSHotspotRuntimeConfig,
            "effective_settings",
            return_value=settings,
        ), mock.patch.object(
            spider_xhs_gateway,
            "LOCAL_LOGIN_PROFILES_DIR",
            Path(tmpdir) / "profiles",
        ), mock.patch.object(
            spider_xhs_gateway,
            "LOCAL_BROWSER_PROFILE_COOKIE_FILE",
            Path(tmpdir) / "browser" / "Default" / "Cookies",
        ):
            accounts = SpiderXHSGateway._configured_account_configs()

        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0]["key"], "account-1")
        self.assertEqual(accounts[0]["proxy_url"], "socks5h://user:pass@example.com:10808")


if __name__ == "__main__":
    unittest.main()
