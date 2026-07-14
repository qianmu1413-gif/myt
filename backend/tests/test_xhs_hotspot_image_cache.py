import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services.xhs_hotspot_image_cache import is_allowed_image_url, materialize_note_image_fields


class XHSHotspotImageCacheTests(unittest.TestCase):
    def test_allowed_image_url_accepts_xhs_cdn_only(self):
        self.assertTrue(is_allowed_image_url('https://sns-webpic-qc.xhscdn.com/a.webp'))
        self.assertTrue(is_allowed_image_url('https://sns-web-i10.rednotecdn.com/b.jpg'))
        self.assertFalse(is_allowed_image_url('/message-assets/local.jpg'))
        self.assertFalse(is_allowed_image_url('https://example.com/nope.jpg'))

    def test_materialize_note_image_fields_writes_local_urls_and_drops_failures(self):
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch(
            'app.services.xhs_hotspot_image_cache.IMAGE_ASSET_ROOT',
            Path(tmpdir),
        ), mock.patch(
            'app.services.xhs_hotspot_image_cache.fetch_image',
            side_effect=[(b'webp', 'image/webp'), RuntimeError('expired')],
        ):
            payload = asyncio.run(materialize_note_image_fields({
                'cover_image_url': 'https://sns-webpic-qc.xhscdn.com/a.webp',
                'image_urls': [
                    'https://sns-web-i10.rednotecdn.com/b.jpg',
                    '/message-assets/content-studio-seeds/local.jpg',
                ],
            }))

        self.assertTrue(payload['cover_image_url'].startswith('/message-assets/xhs-hotspot-assets/images/'))
        self.assertEqual(payload['image_urls'][0], payload['cover_image_url'])
        self.assertEqual(payload['image_urls'][1], '/message-assets/content-studio-seeds/local.jpg')
        self.assertEqual(len(payload['image_urls']), 2)


if __name__ == '__main__':
    unittest.main()
