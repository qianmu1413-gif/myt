import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.xhs_hotspot_runtime_config import XHSHotspotRuntimeConfig  # noqa: E402


class XHSHotspotRuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.settings_file = Path(self.tmpdir.name) / "xhs_hotspot_runtime.json"
        self.settings_patch = mock.patch(
            "app.services.xhs_hotspot_runtime_config.SETTINGS_FILE",
            self.settings_file,
        )
        self.settings_patch.start()
        XHSHotspotRuntimeConfig._cache = {}

    def tearDown(self):
        XHSHotspotRuntimeConfig._cache = {}
        self.settings_patch.stop()
        self.tmpdir.cleanup()

    def test_save_accepts_complete_socks5_proxy_url(self):
        saved = XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user:pass@example.com:10808",
                }
            }
        )

        hotspot = saved["hotspot"]
        self.assertEqual(hotspot["proxy_type"], "socks5h")
        self.assertEqual(hotspot["proxy_host"], "example.com")
        self.assertEqual(hotspot["proxy_port"], 10808)
        self.assertEqual(hotspot["proxy_username"], "user")
        self.assertEqual(hotspot["proxy_password"], "pass")
        self.assertEqual(hotspot["proxy_url"], "socks5h://user:pass@example.com:10808")

    def test_public_config_masks_complete_proxy_url_secret(self):
        XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user:pass@example.com:10808",
                }
            }
        )

        public = XHSHotspotRuntimeConfig.load(public=True)

        hotspot = public["hotspot"]
        self.assertEqual(hotspot["proxy_url"], "")
        self.assertTrue(hotspot["proxy_password_set"])
        self.assertIn("example.com:10808", hotspot["proxy_url_masked"])
        self.assertNotIn("pass", hotspot["proxy_url_masked"])

    def test_complete_proxy_url_overrides_stale_split_fields(self):
        saved = XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user:pass@example.com:10808",
                    "proxy_type": "http",
                    "proxy_host": "127.0.0.1",
                    "proxy_port": 7890,
                    "proxy_username": "old",
                    "proxy_password": "old-pass",
                }
            }
        )

        hotspot = saved["hotspot"]
        self.assertEqual(hotspot["proxy_type"], "socks5h")
        self.assertEqual(hotspot["proxy_host"], "example.com")
        self.assertEqual(hotspot["proxy_port"], 10808)
        self.assertEqual(hotspot["proxy_username"], "user")
        self.assertEqual(hotspot["proxy_password"], "pass")
        self.assertEqual(hotspot["proxy_url"], "socks5h://user:pass@example.com:10808")

    def test_complete_proxy_url_without_password_clears_stale_password(self):
        XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://old:old-pass@old.example.com:10808",
                }
            }
        )

        saved = XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user@example.com:10809",
                }
            }
        )

        hotspot = saved["hotspot"]
        self.assertEqual(hotspot["proxy_username"], "user")
        self.assertEqual(hotspot["proxy_password"], "")
        self.assertEqual(hotspot["proxy_url"], "socks5h://user@example.com:10809")

    def test_save_accepts_valid_external_spider_root(self):
        spider_root = Path(self.tmpdir.name) / "external_spider"
        apis_dir = spider_root / "apis"
        apis_dir.mkdir(parents=True)
        (apis_dir / "xhs_pc_apis.py").write_text("", encoding="utf-8")

        saved = XHSHotspotRuntimeConfig.save({"hotspot": {"spider_root": str(spider_root)}})

        self.assertEqual(saved["hotspot"]["spider_root"], str(spider_root))

    def test_proxy_test_allows_public_ip_probe_failure_when_rednote_works(self):
        XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user:pass@example.com:10808",
                }
            }
        )

        ip_get = mock.Mock(side_effect=TimeoutError("ip probe timeout"))
        rednote_response = mock.Mock(status_code=200, text="<html></html>")
        api_response = mock.Mock(status_code=404, text='{"msg":"ok"}')
        curl_get = mock.Mock(side_effect=[rednote_response, api_response])

        with mock.patch(
            "app.services.xhs_hotspot_runtime_config.requests.get",
            ip_get,
        ), mock.patch(
            "app.services.xhs_hotspot_runtime_config.curl_requests.get",
            curl_get,
        ):
            result = XHSHotspotRuntimeConfig.test_proxy(timeout=1)

        self.assertTrue(result["success"])
        self.assertIn("公网 IP 检测站暂时不可用", result["message"])
        self.assertIn("public_ip_error", result)

    def test_proxy_test_uses_rednote_api_as_required_signal(self):
        XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user:pass@example.com:10808",
                }
            }
        )

        ip_response = mock.Mock()
        ip_response.json.return_value = {"ip": "203.0.113.10"}
        ip_response.text = '{"ip":"203.0.113.10"}'
        ip_response.raise_for_status.return_value = None
        home_error = TimeoutError("home probe timeout")
        api_response = mock.Mock(status_code=404, text='{"msg":"ok"}')
        curl_get = mock.Mock(side_effect=[home_error, api_response])

        with mock.patch(
            "app.services.xhs_hotspot_runtime_config.requests.get",
            return_value=ip_response,
        ), mock.patch(
            "app.services.xhs_hotspot_runtime_config.curl_requests.get",
            curl_get,
        ):
            result = XHSHotspotRuntimeConfig.test_proxy(timeout=1)

        self.assertTrue(result["success"])
        self.assertEqual(result["rednote_api_status"], 404)
        self.assertIn("搜索接口采集", result["message"])

    def test_browser_search_stays_disabled_and_login_uses_hotspot_proxy_first(self):
        saved = XHSHotspotRuntimeConfig.save(
            {
                "hotspot": {
                    "proxy_enabled": True,
                    "proxy_url": "socks5://user:pass@example.com:10808",
                },
                "browser": {
                    "search_enabled": True,
                    "proxy_url": "http://127.0.0.1:7890",
                },
            }
        )

        self.assertFalse(saved["browser"]["search_enabled"])
        self.assertEqual(saved["browser"]["proxy_url"], "")

        settings = XHSHotspotRuntimeConfig.effective_settings()
        self.assertFalse(settings.XHS_BROWSER_SEARCH_ENABLED)
        self.assertEqual(settings.XHS_BROWSER_PROXY_URL, "socks5h://user:pass@example.com:10808")


if __name__ == "__main__":
    unittest.main()
