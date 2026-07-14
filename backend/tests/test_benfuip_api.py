import os
import sys
import asyncio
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
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.cache_service import cache_service  # noqa: E402
from app.services import benfuip_api as benfuip_module  # noqa: E402
from app.services.benfuip_api import (  # noqa: E402
    BenFuIPClient,
    BenFuIPAuthConfig,
    benfuip_line_health_key,
    build_benfuip_client_from_settings,
    load_benfuip_line_health,
    resolve_benfu_cityid,
    resolve_benfu_cityids_by_region,
    _save_benfu_city_catalog,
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

    def test_line_to_proxy_candidate_infers_guangxi_region_from_nanning_label(self):
        client = BenFuIPClient(
            BenFuIPAuthConfig(
                api_base_url="https://api.benfuip.com",
                userid="suitian",
                apikey="secret",
            )
        )
        candidate = client.line_to_proxy_candidate(
            {
                "host": "171.111.199.201",
                "port": "9125",
                "ipid": "3352245",
                "pwd": "secret",
                "outip": "171.111.199.201",
                "cityid": "56",
                "cityname": "T南宁天翼云一区",
                "remark": "",
            }
        )
        self.assertEqual(candidate["provider_city_label"], "南宁")
        self.assertEqual(candidate["provider_region"], "广西壮族自治区")

    def test_line_to_proxy_candidate_infers_henan_region_from_zhengzhou_label(self):
        client = BenFuIPClient(
            BenFuIPAuthConfig(
                api_base_url="https://api.benfuip.com",
                userid="suitian",
                apikey="secret",
            )
        )
        candidate = client.line_to_proxy_candidate(
            {
                "host": "123.54.215.5",
                "port": "9125",
                "ipid": "3174300",
                "pwd": "secret",
                "outip": "123.54.215.5",
                "cityid": "1463",
                "cityname": "T郑州天翼云二区",
                "remark": "",
            }
        )
        self.assertEqual(candidate["provider_city_label"], "郑州")
        self.assertEqual(candidate["provider_region"], "河南省")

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

    def test_resolve_benfu_cityid_prefers_known_city_alias(self):
        cityid = resolve_benfu_cityid(
            target_cities=["苏州市", "杭州市"],
            target_regions=["江苏省"],
            candidates=[],
        )
        self.assertEqual(cityid, 1396)

    def test_resolve_benfu_cityid_falls_back_to_candidate_region(self):
        cityid = resolve_benfu_cityid(
            target_cities=[],
            target_regions=["河北省"],
            candidates=[
                {
                    "cityid": "1542",
                    "provider_region": "河北省",
                    "provider_city_label": "石家庄",
                }
            ],
        )
        self.assertEqual(cityid, 1542)

    def test_save_benfu_city_catalog_dedupes_city_ids(self):
        payload = _save_benfu_city_catalog(
            [
                {"cityid": 1396, "cityname": "P苏州电信拨号"},
                {"cityid": 1396, "cityname": "苏州"},
                {"cityid": 290, "cityname": "P舟山电信拨号"},
            ],
            source_count=3,
        )
        ids = [int(item.get("cityid") or 0) for item in payload.get("items") or []]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(1396, ids)
        self.assertIn(290, ids)

    def test_resolve_benfu_cityids_by_region_returns_all_known_cityids(self):
        _save_benfu_city_catalog(
            [
                {"cityid": 1396, "cityname": "P苏州电信拨号", "provider_region": "江苏省"},
                {"cityid": 1344, "cityname": "T镇江天翼云", "provider_region": "江苏省"},
                {"cityid": 290, "cityname": "P舟山电信拨号", "provider_region": "浙江省"},
            ],
            source_count=3,
        )
        result = resolve_benfu_cityids_by_region(["江苏省"])
        self.assertIn(1396, result)
        self.assertIn(1344, result)
        self.assertNotIn(290, result)

    def test_resolve_benfu_cityids_by_region_infers_henan_from_zhengzhou_catalog(self):
        _save_benfu_city_catalog(
            [
                {"cityid": 1463, "cityname": "T郑州天翼云二区"},
                {"cityid": 1542, "cityname": "T石家庄天翼云二区"},
            ],
            source_count=2,
        )
        result = resolve_benfu_cityids_by_region(["河南"])
        self.assertIn(1463, result)
        self.assertNotIn(1542, result)

    def test_resolve_benfu_cityids_by_region_falls_back_to_known_city_map(self):
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.object(
            benfuip_module,
            "BENFU_CITY_CATALOG_FILE",
            Path(tmpdir) / "missing-benfu-city-catalog.json",
        ):
            benfuip_module._BENFUIP_CITY_INDEX_CACHE.clear()
            result = resolve_benfu_cityids_by_region(["河南"])

        self.assertEqual(result, [1463])


if __name__ == "__main__":
    unittest.main()
