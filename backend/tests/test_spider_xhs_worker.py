import os
import sys
import types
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

from app.services import spider_xhs_worker  # noqa: E402


class SpiderXHSWorkerRednoteAdapterTests(unittest.TestCase):
    def setUp(self):
        self.original_modules = {
            name: sys.modules.get(name)
            for name in [
                "curl_cffi",
                "curl_cffi.requests",
                "apis",
                "apis.xhs_pc_apis",
            ]
        }

    def tearDown(self):
        for name, module in self.original_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def _install_fake_modules(self, chrome_post, fallback_post):
        chrome_requests = types.SimpleNamespace(post=chrome_post, get=mock.Mock())
        curl_cffi_module = types.ModuleType("curl_cffi")
        curl_cffi_module.requests = chrome_requests
        xhs_module = types.ModuleType("apis.xhs_pc_apis")
        apis_module = types.ModuleType("apis")
        apis_module.xhs_pc_apis = xhs_module

        sys.modules["curl_cffi"] = curl_cffi_module
        sys.modules["curl_cffi.requests"] = chrome_requests
        sys.modules["apis"] = apis_module
        sys.modules["apis.xhs_pc_apis"] = xhs_module
        fallback_patch = mock.patch.object(spider_xhs_worker.requests, "post", side_effect=fallback_post)
        return xhs_module, fallback_patch

    def test_rednote_adapter_falls_back_to_requests_on_tls_connect_error(self):
        expected_response = object()

        def chrome_post(url, **kwargs):
            raise RuntimeError("curl: (35) TLS connect error: invalid library")

        def fallback_post(url, **kwargs):
            return expected_response

        xhs_module, fallback_patch = self._install_fake_modules(chrome_post, fallback_post)
        with fallback_patch as fallback_mock:
            adapter_name = spider_xhs_worker._install_rednote_request_adapter("https://webapi.rednote.com")
            response = xhs_module.requests.post(
                "https://webapi.rednote.com/api/sns/web/v1/search/notes",
                headers={"x-test": "1"},
                data=b"{}",
                cookies={"a": "b"},
                proxies={"https": "http://127.0.0.1:8080"},
            )

        self.assertEqual(adapter_name, "curl_cffi_chrome")
        self.assertIs(response, expected_response)
        self.assertEqual(fallback_mock.call_count, 1)
        _, kwargs = fallback_mock.call_args
        self.assertNotIn("impersonate", kwargs)
        self.assertEqual(kwargs["headers"]["origin"], "https://www.rednote.com")
        self.assertEqual(kwargs["headers"]["referer"], "https://www.rednote.com/explore")
        self.assertEqual(kwargs["cookies"], {"a": "b"})
        self.assertEqual(kwargs["proxies"], {"https": "http://127.0.0.1:8080"})

    def test_rednote_adapter_keeps_non_network_errors_on_curl_path(self):
        class ChromeError(RuntimeError):
            pass

        def chrome_post(url, **kwargs):
            raise ChromeError("rednote returned malformed json")

        xhs_module, fallback_patch = self._install_fake_modules(chrome_post, mock.Mock())
        with fallback_patch as fallback_mock:
            spider_xhs_worker._install_rednote_request_adapter("https://webapi.rednote.com")
            with self.assertRaises(ChromeError):
                xhs_module.requests.post("https://webapi.rednote.com/api/sns/web/v1/search/notes")

        fallback_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
