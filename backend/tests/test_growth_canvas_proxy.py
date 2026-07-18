import os
import unittest
from unittest.mock import patch

from app.services.growth_canvas_proxy import build_growth_canvas_url, growth_canvas_base_url


class GrowthCanvasProxyTest(unittest.TestCase):
    def test_default_url(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(growth_canvas_base_url(), "http://127.0.0.1:8899")
            self.assertEqual(
                build_growth_canvas_url("api/health", "fresh=1"),
                "http://127.0.0.1:8899/api/health?fresh=1",
            )

    def test_configured_url_is_normalized(self):
        with patch.dict(os.environ, {"GROWTH_CANVAS_URL": "http://growth-canvas:8899/"}, clear=True):
            self.assertEqual(
                build_growth_canvas_url("/cowart/api/canvas"),
                "http://growth-canvas:8899/cowart/api/canvas",
            )


if __name__ == "__main__":
    unittest.main()
