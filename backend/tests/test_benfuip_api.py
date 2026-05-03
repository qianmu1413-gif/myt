import os
import sys
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"


os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.cache_service import cache_service  # noqa: E402
from app.services.benfuip_api import (  # noqa: E402
    BenFuIPClient,
    BenFuIPAuthConfig,
    benfuip_line_health_key,
    build_benfuip_client_from_settings,
    load_benfuip_line_health,
)


class BenFuIPClientTests(unittest.TestCase):
    def test_line_to_proxy_candidate_prefers_outip_for_public_ip(self):
        client = BenFuIPClient(
            BenFuIPAuthConfig(
                api_base_url="https://api.benfuip.com",
                userid="suitian",
                apikey="secret",
            )
        )
        candidate = client.line_to_proxy_candidate(
            {
                "host": "s55217.ips5.vip",
                "port": "9125",
                "ipid": "3172200",
                "pwd": "adfc265ba",
                "outip": "114.216.204.75",
                "cityid": "1328",
                "cityname": "P吴中电信拨号",
                "remark": "",
            }
        )
        self.assertEqual(candidate["ip"], "114.216.204.75")
        self.assertEqual(candidate["endpoint_host"], "s55217.ips5.vip")
        self.assertEqual(candidate["username"], "3172200")
        self.assertEqual(candidate["order_id"], 3172200)
        self.assertEqual(candidate["provider_city_label"], "吴中")
        self.assertEqual(candidate["provider_region"], "江苏省")

    def test_line_to_proxy_candidate_infers_provider_region_from_city_label(self):
        client = BenFuIPClient(
            BenFuIPAuthConfig(
                api_base_url="https://api.benfuip.com",
                userid="suitian",
                apikey="secret",
            )
        )
        candidate = client.line_to_proxy_candidate(
            {
                "host": "124.236.73.6",
                "port": "9125",
                "ipid": "3174299",
                "pwd": "secret",
                "outip": "124.236.73.6",
                "cityid": "1542",
                "cityname": "T石家庄天翼云二区",
                "remark": "",
            }
        )
        self.assertEqual(candidate["provider_city_label"], "石家庄")
        self.assertEqual(candidate["provider_region"], "河北省")

    def test_build_client_reads_settings_and_overrides(self):
        settings = SimpleNamespace(
            BENFUIP_API_BASE_URL="https://api.benfuip.com",
            BENFUIP_USERID="suitian",
            BENFUIP_API_KEY="secret-a",
            BENFUIP_TIMEOUT_SECONDS=18.0,
            BENFUIP_PROXY_TYPE="socks5",
        )
        client = build_benfuip_client_from_settings(
            settings,
            {
                "benfuip_apikey": "secret-b",
                "benfuip_proxy_type": "http",
            },
        )
        self.assertEqual(client.auth.userid, "suitian")
        self.assertEqual(client.auth.apikey, "secret-b")
        self.assertEqual(client.auth.timeout_seconds, 18.0)
        self.assertEqual(client.auth.proxy_type, "http")
        client.close()

    def test_line_health_cache_helpers_use_ipid_key(self):
        async def _run():
            key = benfuip_line_health_key("3174298")
            await cache_service.delete(key)
            await cache_service.set(
                key,
                {"ipid": "3174298", "score": 18, "success_count": 3},
                ttl=60,
            )
            try:
                health = await load_benfuip_line_health(["3174298", "3174298", ""])
            finally:
                await cache_service.delete(key)
            self.assertEqual(sorted(health), ["3174298"])
            self.assertEqual(health["3174298"]["score"], 18)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
