import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"


os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.xhs_avatar_pool_service import XHSAvatarPoolService  # noqa: E402
from app.services.xhs_avatar_provider import AvatarCandidate, AvatarCandidateRef, TagSource, XHSAvatarProvider  # noqa: E402
from app.services.xhs_persona_service import XHSPersonaService  # noqa: E402
from app.services.xhs_profile_history import XHSProfileHistory  # noqa: E402


class AvatarProviderOptimizationTests(unittest.TestCase):
    def test_persona_avatar_generation_uses_local_cache_when_pool_exhausted(self):
        original_cache_root = XHSAvatarProvider.CACHE_ROOT
        original_select_batch = XHSAvatarPoolService.select_batch_sync
        original_load_index = XHSAvatarPoolService._load_index_sync
        original_fetch_batch = XHSAvatarProvider.fetch_batch
        original_get_used = XHSProfileHistory.get_used_avatar_keys
        original_remember = XHSProfileHistory.remember_avatar_keys

        try:
            from PIL import Image

            with tempfile.TemporaryDirectory() as temp_dir:
                cache_root = Path(temp_dir)
                for index in range(1, 3):
                    image_path = cache_root / f"cache-{index}.jpg"
                    image = Image.new("RGB", (240, 240))
                    pixels = []
                    for y in range(240):
                        for x in range(240):
                            if index == 1:
                                pixels.append((x % 256, y % 256, (x + y) % 256))
                            else:
                                pixels.append(((x * y) % 256, (255 - x) % 256, (x * 3 + y * 5) % 256))
                    image.putdata(pixels)
                    image.save(image_path, format="JPEG")

                XHSAvatarProvider.CACHE_ROOT = cache_root
                XHSAvatarPoolService.select_batch_sync = classmethod(lambda cls, **kwargs: [])
                XHSAvatarPoolService._load_index_sync = classmethod(lambda cls: {"version": 1, "items": []})
                XHSAvatarProvider.fetch_batch = classmethod(
                    lambda cls, **kwargs: (_ for _ in ()).throw(ValueError("自动头像数量不足"))
                )
                XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: [])
                XHSProfileHistory.remember_avatar_keys = classmethod(lambda cls, avatar_keys: None)

                avatars = XHSPersonaService.generate_avatar_batch(
                    count=2,
                    gender="female",
                    age_range="25-28",
                    remember_history=False,
                )

            self.assertEqual(len(avatars), 2)
            self.assertTrue(all(item.source == "avatar_cache_fallback" for item in avatars))
        finally:
            XHSAvatarProvider.CACHE_ROOT = original_cache_root
            XHSAvatarPoolService.select_batch_sync = original_select_batch
            XHSAvatarPoolService._load_index_sync = original_load_index
            XHSAvatarProvider.fetch_batch = original_fetch_batch
            XHSProfileHistory.get_used_avatar_keys = original_get_used
            XHSProfileHistory.remember_avatar_keys = original_remember

    def test_persona_avatar_generation_can_skip_remote_and_reuse_local_pool(self):
        original_select_batch = XHSAvatarPoolService.select_batch_sync
        original_load_index = XHSAvatarPoolService._load_index_sync
        original_fetch_batch = XHSAvatarProvider.fetch_batch
        original_get_used = XHSProfileHistory.get_used_avatar_keys
        original_remember = XHSProfileHistory.remember_avatar_keys

        try:
            from PIL import Image

            with tempfile.TemporaryDirectory() as temp_dir:
                avatar_path = Path(temp_dir) / "female.jpg"
                image = Image.new("RGB", (240, 240), color=(120, 80, 180))
                image.save(avatar_path, format="JPEG")
                image_bytes = avatar_path.read_bytes()
                avatar_key = XHSAvatarProvider._image_fingerprint(image_bytes)
                pool_item = {
                    "avatar_key": avatar_key,
                    "path": str(avatar_path),
                    "filename": avatar_path.name,
                    "source": "test_pool",
                    "gender": "female",
                    "age_range": "25-28",
                    "tag": "test",
                }

                XHSAvatarPoolService.select_batch_sync = classmethod(lambda cls, **kwargs: [])
                XHSAvatarPoolService._load_index_sync = classmethod(lambda cls: {"version": 1, "items": [pool_item]})
                XHSAvatarProvider.fetch_batch = classmethod(
                    lambda cls, **kwargs: (_ for _ in ()).throw(AssertionError("remote fetch should not run"))
                )
                XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: [avatar_key])
                XHSProfileHistory.remember_avatar_keys = classmethod(lambda cls, avatar_keys: None)

                avatars = XHSPersonaService.generate_avatar_batch(
                    count=1,
                    gender="female",
                    age_range="25-28",
                    remember_history=False,
                    allow_history_reuse=True,
                    allow_remote_fetch=False,
                )

            self.assertEqual(len(avatars), 1)
            self.assertEqual(avatars[0].avatar_key, avatar_key)
            self.assertEqual(avatars[0].gender, "female")
        finally:
            XHSAvatarPoolService.select_batch_sync = original_select_batch
            XHSAvatarPoolService._load_index_sync = original_load_index
            XHSAvatarProvider.fetch_batch = original_fetch_batch
            XHSProfileHistory.get_used_avatar_keys = original_get_used
            XHSProfileHistory.remember_avatar_keys = original_remember

    def test_tag_profile_excludes_cartoon_source_entries(self):
        tags = XHSAvatarProvider.TAG_PROFILES[("female", "25-28")]
        serialized = [f"{item.source}:{item.path}:{item.tag}" for item in tags]
        self.assertFalse(any("katong" in item for item in serialized))
        self.assertFalse(any("卡通" in item for item in serialized))

    def test_build_candidate_ref_rejects_anime_like_tag(self):
        result = XHSAvatarProvider._build_candidate_ref(
            image_url="https://example.com/avatar.jpg",
            tag="卡通头像",
            category="still",
            index=1,
            source_lookup={("卡通头像", "still"): "https://example.com/tag"},
            age_value=25,
            normalized_gender="female",
            normalized_age_range="25-28",
            used_avatar_keys=set(),
            seen_hashes=set(),
        )
        self.assertIsNone(result)

    def test_fetch_batch_stops_after_buffered_candidate_pool_ready(self):
        original_tag_profiles = XHSAvatarProvider.TAG_PROFILES
        original_collect_urls = XHSAvatarProvider._collect_urls_for_tags
        original_build_plan = XHSAvatarProvider._build_category_plan
        original_build_ref = XHSAvatarProvider._build_candidate_ref
        original_materialize = XHSAvatarProvider._materialize_candidate

        build_ref_calls = {"count": 0}
        categories = ["person", "back", "scenery", "pet", "still"]

        try:
            XHSAvatarProvider.TAG_PROFILES = {
                **original_tag_profiles,
                ("female", "25-28"): [TagSource(f"tag-{category}", category) for category in categories],
            }

            def fake_collect_urls(_tags, *, limit):
                urls = []
                for index in range(limit):
                    category = categories[index % len(categories)]
                    urls.append((f"tag-{category}", category, f"https://example.com/{category}-{index}.jpg"))
                return urls

            def fake_build_plan(*, gender, age_range, count):
                return ["person"] * 8 + ["back"] * 4 + ["scenery"] * 4 + ["pet"] * 2 + ["still"] * 2

            def fake_build_ref(
                *,
                image_url,
                tag,
                category,
                index,
                source_lookup,
                age_value,
                normalized_gender,
                normalized_age_range,
                used_avatar_keys,
                seen_hashes,
            ):
                build_ref_calls["count"] += 1
                avatar_key = f"key-{index}"
                seen_hashes.add(avatar_key)
                return AvatarCandidateRef(
                    image_url=image_url,
                    filename=f"{normalized_gender}-{normalized_age_range}-{index}.jpg",
                    source=source_lookup.get((tag, category), f"https://example.com/source/{category}"),
                    age=age_value,
                    gender=normalized_gender,
                    tag=tag,
                    category=category,
                    avatar_key=avatar_key,
                )

            def fake_materialize(ref):
                return AvatarCandidate(
                    image_url=ref.image_url,
                    image_bytes=b"ok",
                    filename=ref.filename,
                    source=ref.source,
                    age=ref.age,
                    gender=ref.gender,
                    tag=ref.tag,
                    avatar_key=ref.avatar_key,
                )

            XHSAvatarProvider._collect_urls_for_tags = classmethod(lambda cls, tags, *, limit: fake_collect_urls(tags, limit=limit))
            XHSAvatarProvider._build_category_plan = classmethod(lambda cls, *, gender, age_range, count: fake_build_plan(gender=gender, age_range=age_range, count=count))
            XHSAvatarProvider._build_candidate_ref = classmethod(lambda cls, **kwargs: fake_build_ref(**kwargs))
            XHSAvatarProvider._materialize_candidate = classmethod(lambda cls, ref: fake_materialize(ref))

            results = XHSAvatarProvider.fetch_batch(
                count=20,
                gender="female",
                age_range="25-28",
                remember_history=False,
            )

            self.assertEqual(len(results), 20)
            self.assertLessEqual(build_ref_calls["count"], 45)
        finally:
            XHSAvatarProvider.TAG_PROFILES = original_tag_profiles
            XHSAvatarProvider._collect_urls_for_tags = original_collect_urls
            XHSAvatarProvider._build_category_plan = original_build_plan
            XHSAvatarProvider._build_candidate_ref = original_build_ref
            XHSAvatarProvider._materialize_candidate = original_materialize

    def test_fetch_batch_rechecks_latest_history_before_returning(self):
        original_tag_profiles = XHSAvatarProvider.TAG_PROFILES
        original_collect_urls = XHSAvatarProvider._collect_urls_for_tags
        original_build_plan = XHSAvatarProvider._build_category_plan
        original_build_ref = XHSAvatarProvider._build_candidate_ref
        original_materialize = XHSAvatarProvider._materialize_candidate
        original_shuffle = XHSAvatarProvider._shuffle_candidate_buckets
        original_get_used = XHSProfileHistory.get_used_avatar_keys
        original_remember = XHSProfileHistory.remember_avatar_keys

        history: list[str] = []
        history_lock = threading.Lock()
        barrier = threading.Barrier(2)

        try:
            XHSAvatarProvider.TAG_PROFILES = {
                **original_tag_profiles,
                ("female", "25-28"): [TagSource("tag-person", "person")],
            }

            def fake_collect_urls(_tags, *, limit):
                return [
                    ("tag-person", "person", "https://example.com/first.jpg"),
                    ("tag-person", "person", "https://example.com/second.jpg"),
                ]

            def fake_build_plan(*, gender, age_range, count):
                return ["person"]

            def fake_build_ref(
                *,
                image_url,
                tag,
                category,
                index,
                source_lookup,
                age_value,
                normalized_gender,
                normalized_age_range,
                used_avatar_keys,
                seen_hashes,
            ):
                if index == 2:
                    barrier.wait(timeout=5)
                avatar_key = f"key-{index}"
                seen_hashes.add(avatar_key)
                return AvatarCandidateRef(
                    image_url=image_url,
                    filename=f"{normalized_gender}-{normalized_age_range}-{index}.jpg",
                    source=source_lookup.get((tag, category), "https://example.com/source"),
                    age=age_value,
                    gender=normalized_gender,
                    tag=tag,
                    category=category,
                    avatar_key=avatar_key,
                )

            def fake_materialize(ref):
                return AvatarCandidate(
                    image_url=ref.image_url,
                    image_bytes=b"ok",
                    filename=ref.filename,
                    source=ref.source,
                    age=ref.age,
                    gender=ref.gender,
                    tag=ref.tag,
                    avatar_key=ref.avatar_key,
                )

            def fake_get_used_avatar_keys():
                with history_lock:
                    return list(history)

            def fake_remember_avatar_keys(avatar_keys):
                with history_lock:
                    for item in avatar_keys:
                        normalized = XHSProfileHistory.normalize_avatar_key(item)
                        if normalized and normalized not in history:
                            history.append(normalized)

            XHSAvatarProvider._collect_urls_for_tags = classmethod(lambda cls, tags, *, limit: fake_collect_urls(tags, limit=limit))
            XHSAvatarProvider._build_category_plan = classmethod(lambda cls, *, gender, age_range, count: fake_build_plan(gender=gender, age_range=age_range, count=count))
            XHSAvatarProvider._build_candidate_ref = classmethod(lambda cls, **kwargs: fake_build_ref(**kwargs))
            XHSAvatarProvider._materialize_candidate = classmethod(lambda cls, ref: fake_materialize(ref))
            XHSAvatarProvider._shuffle_candidate_buckets = classmethod(lambda cls, category_buckets: {key: list(value) for key, value in category_buckets.items()})
            XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: fake_get_used_avatar_keys())
            XHSProfileHistory.remember_avatar_keys = classmethod(lambda cls, avatar_keys: fake_remember_avatar_keys(avatar_keys))

            results: list[str] = []
            errors: list[Exception] = []

            def worker():
                try:
                    candidate = XHSAvatarProvider.fetch_batch(
                        count=1,
                        gender="female",
                        age_range="25-28",
                    )[0]
                    results.append(candidate.avatar_key)
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            first = threading.Thread(target=worker)
            second = threading.Thread(target=worker)
            first.start()
            second.start()
            first.join(timeout=10)
            second.join(timeout=10)

            self.assertFalse(errors)
            self.assertEqual(sorted(results), ["key-1", "key-2"])
        finally:
            XHSAvatarProvider.TAG_PROFILES = original_tag_profiles
            XHSAvatarProvider._collect_urls_for_tags = original_collect_urls
            XHSAvatarProvider._build_category_plan = original_build_plan
            XHSAvatarProvider._build_candidate_ref = original_build_ref
            XHSAvatarProvider._materialize_candidate = original_materialize
            XHSAvatarProvider._shuffle_candidate_buckets = original_shuffle
            XHSProfileHistory.get_used_avatar_keys = original_get_used
            XHSProfileHistory.remember_avatar_keys = original_remember

    def test_fetch_batch_filters_near_duplicate_avatar_keys(self):
        original_tag_profiles = XHSAvatarProvider.TAG_PROFILES
        original_collect_urls = XHSAvatarProvider._collect_urls_for_tags
        original_build_plan = XHSAvatarProvider._build_category_plan
        original_build_ref = XHSAvatarProvider._build_candidate_ref
        original_materialize = XHSAvatarProvider._materialize_candidate
        original_shuffle = XHSAvatarProvider._shuffle_candidate_buckets
        original_get_used = XHSProfileHistory.get_used_avatar_keys

        base_key = f"{0:016x}{0:016x}"
        near_key = f"{1:016x}{1:016x}"
        far_key = f"{0xFFFFFFFFFFFFFFFF:016x}{0xFFFFFFFFFFFFFFFF:016x}"

        try:
            XHSAvatarProvider.TAG_PROFILES = {
                **original_tag_profiles,
                ("female", "25-28"): [TagSource("tag-person", "person")],
            }

            def fake_collect_urls(_tags, *, limit):
                return [
                    ("tag-person", "person", "https://example.com/near.jpg"),
                    ("tag-person", "person", "https://example.com/far.jpg"),
                ]

            def fake_build_plan(*, gender, age_range, count):
                return ["person"]

            def fake_build_ref(
                *,
                image_url,
                tag,
                category,
                index,
                source_lookup,
                age_value,
                normalized_gender,
                normalized_age_range,
                used_avatar_keys,
                seen_hashes,
            ):
                avatar_key = near_key if "near" in image_url else far_key
                seen_hashes.add(avatar_key)
                return AvatarCandidateRef(
                    image_url=image_url,
                    filename=f"{normalized_gender}-{normalized_age_range}-{index}.jpg",
                    source=source_lookup.get((tag, category), "https://example.com/source"),
                    age=age_value,
                    gender=normalized_gender,
                    tag=tag,
                    category=category,
                    avatar_key=avatar_key,
                )

            def fake_materialize(ref):
                return AvatarCandidate(
                    image_url=ref.image_url,
                    image_bytes=b"ok",
                    filename=ref.filename,
                    source=ref.source,
                    age=ref.age,
                    gender=ref.gender,
                    tag=ref.tag,
                    avatar_key=ref.avatar_key,
                )

            XHSAvatarProvider._collect_urls_for_tags = classmethod(lambda cls, tags, *, limit: fake_collect_urls(tags, limit=limit))
            XHSAvatarProvider._build_category_plan = classmethod(lambda cls, *, gender, age_range, count: fake_build_plan(gender=gender, age_range=age_range, count=count))
            XHSAvatarProvider._build_candidate_ref = classmethod(lambda cls, **kwargs: fake_build_ref(**kwargs))
            XHSAvatarProvider._materialize_candidate = classmethod(lambda cls, ref: fake_materialize(ref))
            XHSAvatarProvider._shuffle_candidate_buckets = classmethod(lambda cls, category_buckets: {key: list(value) for key, value in category_buckets.items()})
            XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: [base_key])

            result = XHSAvatarProvider.fetch_batch(
                count=1,
                gender="female",
                age_range="25-28",
                remember_history=False,
            )[0]

            self.assertEqual(result.avatar_key, far_key)
        finally:
            XHSAvatarProvider.TAG_PROFILES = original_tag_profiles
            XHSAvatarProvider._collect_urls_for_tags = original_collect_urls
            XHSAvatarProvider._build_category_plan = original_build_plan
            XHSAvatarProvider._build_candidate_ref = original_build_ref
            XHSAvatarProvider._materialize_candidate = original_materialize
            XHSAvatarProvider._shuffle_candidate_buckets = original_shuffle
            XHSProfileHistory.get_used_avatar_keys = original_get_used


    def test_avatar_pool_selection_falls_back_to_adjacent_age_ranges(self):
        original_get_used = XHSProfileHistory.get_used_avatar_keys

        try:
            XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: [])
            with tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                items = []
                for filename, avatar_key, gender, age_range in [
                    ("female-younger.jpg", f"{0x0000000000000000:016x}{0x0000000000000000:016x}", "female", "22-25"),
                    ("female-older.jpg", f"{0xFFFFFFFFFFFFFFFF:016x}{0xFFFFFFFFFFFFFFFF:016x}", "female", "30-35"),
                    ("male-exact.jpg", f"{0x0123456789ABCDEF:016x}{0xFEDCBA9876543210:016x}", "male", "25-28"),
                ]:
                    path = root / filename
                    path.write_bytes(b"ok")
                    items.append(
                        {
                            "avatar_key": avatar_key,
                            "path": str(path),
                            "filename": filename,
                            "source": "test",
                            "gender": gender,
                            "age_range": age_range,
                            "tag": "test",
                        }
                    )

                result = XHSAvatarPoolService._select_candidates_from_items_sync(
                    items=items,
                    count=2,
                    gender="female",
                    age_range="25-28",
                    remember_history=False,
                )

                self.assertEqual(len(result), 2)
                self.assertEqual(
                    {str(item.get("avatar_key") or "") for item in result},
                    {f"{0x0000000000000000:016x}{0x0000000000000000:016x}", f"{0xFFFFFFFFFFFFFFFF:016x}{0xFFFFFFFFFFFFFFFF:016x}"},
                )
                self.assertTrue(all(str(item.get("gender") or "") == "female" for item in result))
        finally:
            XHSProfileHistory.get_used_avatar_keys = original_get_used

    def test_avatar_pool_selection_filters_near_duplicate_history_keys(self):
        original_get_used = XHSProfileHistory.get_used_avatar_keys

        base_key = f"{0:016x}{0:016x}"
        near_key = f"{1:016x}{1:016x}"
        far_key = f"{0xFFFFFFFFFFFFFFFF:016x}{0xFFFFFFFFFFFFFFFF:016x}"

        try:
            XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: [base_key])
            with tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                near_path = root / "near.jpg"
                far_path = root / "far.jpg"
                near_path.write_bytes(b"near")
                far_path.write_bytes(b"far")

                result = XHSAvatarPoolService._select_candidates_from_items_sync(
                    items=[
                        {
                            "avatar_key": near_key,
                            "path": str(near_path),
                            "filename": near_path.name,
                            "source": "test",
                            "gender": "female",
                            "age_range": "25-28",
                            "tag": "test",
                        },
                        {
                            "avatar_key": far_key,
                            "path": str(far_path),
                            "filename": far_path.name,
                            "source": "test",
                            "gender": "female",
                            "age_range": "25-28",
                            "tag": "test",
                        },
                    ],
                    count=1,
                    gender="female",
                    age_range="25-28",
                    remember_history=False,
                )

                self.assertEqual(len(result), 1)
                self.assertEqual(str(result[0].get("avatar_key") or ""), far_key)
        finally:
            XHSProfileHistory.get_used_avatar_keys = original_get_used


    def test_fetch_batch_spreads_styles_before_reusing_same_style(self):
        original_tag_profiles = XHSAvatarProvider.TAG_PROFILES
        original_collect_urls = XHSAvatarProvider._collect_urls_for_tags
        original_build_plan = XHSAvatarProvider._build_category_plan
        original_build_ref = XHSAvatarProvider._build_candidate_ref
        original_materialize = XHSAvatarProvider._materialize_candidate
        original_shuffle = XHSAvatarProvider._shuffle_candidate_buckets
        original_get_used = XHSProfileHistory.get_used_avatar_keys

        try:
            XHSAvatarProvider.TAG_PROFILES = {
                **original_tag_profiles,
                ("female", "25-28"): [TagSource("温柔女生头像", "person"), TagSource("高级感女生头像", "person"), TagSource("海边头像", "scenery")],
            }

            def fake_collect_urls(_tags, *, limit):
                return [
                    ("温柔女生头像", "person", "https://example.com/person-soft-a.jpg"),
                    ("温柔女生头像", "person", "https://example.com/person-soft-b.jpg"),
                    ("海边头像", "scenery", "https://example.com/scenery-sea.jpg"),
                ]

            def fake_build_plan(*, gender, age_range, count):
                return ["person", "person", "scenery"]

            def fake_build_ref(
                *,
                image_url,
                tag,
                category,
                index,
                source_lookup,
                age_value,
                normalized_gender,
                normalized_age_range,
                used_avatar_keys,
                seen_hashes,
            ):
                if image_url.endswith('person-soft-a.jpg'):
                    avatar_key = f"{0x0000000000000000:016x}{0x0000000000000000:016x}"
                elif image_url.endswith('person-soft-b.jpg'):
                    avatar_key = f"{0x1111111111111111:016x}{0x2222222222222222:016x}"
                else:
                    avatar_key = f"{0xFFFFFFFFFFFFFFFF:016x}{0xFFFFFFFFFFFFFFFF:016x}"
                seen_hashes.add(avatar_key)
                return AvatarCandidateRef(
                    image_url=image_url,
                    filename=f"{normalized_gender}-{normalized_age_range}-{index}.jpg",
                    source=source_lookup.get((tag, category), "https://example.com/source"),
                    age=age_value,
                    gender=normalized_gender,
                    tag=tag,
                    category=category,
                    style_key=XHSAvatarProvider._build_style_key(category=category, tag=tag, avatar_key=avatar_key),
                    avatar_key=avatar_key,
                )

            def fake_materialize(ref):
                return AvatarCandidate(
                    image_url=ref.image_url,
                    image_bytes=b"ok",
                    filename=ref.filename,
                    source=ref.source,
                    age=ref.age,
                    gender=ref.gender,
                    tag=ref.tag,
                    avatar_key=ref.avatar_key,
                )

            XHSAvatarProvider._collect_urls_for_tags = classmethod(lambda cls, tags, *, limit: fake_collect_urls(tags, limit=limit))
            XHSAvatarProvider._build_category_plan = classmethod(lambda cls, *, gender, age_range, count: fake_build_plan(gender=gender, age_range=age_range, count=count))
            XHSAvatarProvider._build_candidate_ref = classmethod(lambda cls, **kwargs: fake_build_ref(**kwargs))
            XHSAvatarProvider._materialize_candidate = classmethod(lambda cls, ref: fake_materialize(ref))
            XHSAvatarProvider._shuffle_candidate_buckets = classmethod(lambda cls, category_buckets: {key: list(value) for key, value in category_buckets.items()})
            XHSProfileHistory.get_used_avatar_keys = classmethod(lambda cls: [])

            result = XHSAvatarProvider.fetch_batch(
                count=3,
                gender="female",
                age_range="25-28",
                remember_history=False,
            )

            self.assertEqual(len(result), 3)
            self.assertEqual(result[0].tag, "温柔女生头像")
            self.assertEqual(result[1].tag, "海边头像")
            self.assertEqual(result[2].tag, "温柔女生头像")
        finally:
            XHSAvatarProvider.TAG_PROFILES = original_tag_profiles
            XHSAvatarProvider._collect_urls_for_tags = original_collect_urls
            XHSAvatarProvider._build_category_plan = original_build_plan
            XHSAvatarProvider._build_candidate_ref = original_build_ref
            XHSAvatarProvider._materialize_candidate = original_materialize
            XHSAvatarProvider._shuffle_candidate_buckets = original_shuffle
            XHSProfileHistory.get_used_avatar_keys = original_get_used


if __name__ == "__main__":
    unittest.main()
