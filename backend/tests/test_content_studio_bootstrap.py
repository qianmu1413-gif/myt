import asyncio
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / 'backend'

os.environ.setdefault('SLOT_RUNTIME_SYNC_ENABLED', 'false')
os.environ.setdefault('XHS_MESSAGE_AUTO_SYNC_ENABLED', 'false')
os.environ.setdefault('XHS_MESSAGE_REALTIME_ENABLED', 'false')
os.environ.setdefault('XHS_ACCOUNT_PROFILE_SYNC_ENABLED', 'false')

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.content_studio_service import ContentStudioService  # noqa: E402


class ContentStudioBootstrapTests(unittest.TestCase):
    def test_bootstrap_creates_default_project(self):
        async def run() -> None:
            class FakeScalarResult:
                def __init__(self, items):
                    self._items = items

                def all(self):
                    return list(self._items)

                def first(self):
                    return self._items[0] if self._items else None

            class FakeResult:
                def __init__(self, items):
                    self._items = items

                def scalars(self):
                    return FakeScalarResult(self._items)

            class FakeDb:
                async def execute(self, *args, **kwargs):
                    return FakeResult([])

                async def scalar(self, *args, **kwargs):
                    return 0

            db = FakeDb()
            default_project = SimpleNamespace(
                id=1,
                name=ContentStudioService.DEFAULT_PROJECT_NAME,
                platform='xiaohongshu',
                status='active',
                track=ContentStudioService.DEFAULT_PROJECT_TRACK,
                target_audience=ContentStudioService.DEFAULT_PROJECT_AUDIENCE,
                goal=ContentStudioService.DEFAULT_PROJECT_GOAL,
                brand_config_json={},
                strategy_config_json=ContentStudioService._default_project_payload().strategy_config,
                created_at=None,
                updated_at=None,
            )
            with mock.patch.object(ContentStudioService, '_ensure_default_project', new=mock.AsyncMock(return_value=default_project)), mock.patch.object(
                ContentStudioService,
                '_ensure_default_reference_seed',
                new=mock.AsyncMock(return_value=[]),
            ), mock.patch.object(
                ContentStudioService,
                '_project_stats',
                new=mock.AsyncMock(return_value={'hotspot_count': 0, 'reference_count': 0, 'draft_count': 0, 'published_count': 0}),
            ):
                payload = await ContentStudioService.bootstrap(db)

            self.assertEqual(len(payload['projects']), 1)
            self.assertEqual(payload['projects'][0]['name'], ContentStudioService.DEFAULT_PROJECT_NAME)

        asyncio.run(run())

    def test_default_project_payload(self):
        payload = ContentStudioService._default_project_payload()
        self.assertEqual(payload.name, ContentStudioService.DEFAULT_PROJECT_NAME)
        self.assertEqual(payload.track, ContentStudioService.DEFAULT_PROJECT_TRACK)
        self.assertTrue(payload.strategy_config['auto_hotspot']['enabled'])

    def test_industry_reference_project_does_not_get_default_seed(self):
        async def run() -> None:
            class FakeDb:
                added = False
                committed = False

                async def scalar(self, *args, **kwargs):
                    return 0

                async def get(self, *args, **kwargs):
                    return SimpleNamespace(id=6, name='国学', track='国学')

                def add(self, item):
                    self.added = True

                async def commit(self):
                    self.committed = True

            db = FakeDb()
            with mock.patch.object(ContentStudioService, '_collect_local_reference_seeds', return_value=[{'title': 'seed'}]) as collect:
                created = await ContentStudioService._ensure_default_reference_seed(db, 6)

            self.assertEqual(created, [])
            self.assertFalse(db.added)
            self.assertFalse(db.committed)
            collect.assert_not_called()

        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
