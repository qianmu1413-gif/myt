import os
import sys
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

from app.services.xhs_avatar_provider import AvatarCandidate, AvatarCandidateRef, TagSource, XHSAvatarProvider  # noqa: E402
from app.services.xhs_profile_history import XHSProfileHistory  # noqa: E402


class AvatarProviderOptimizationTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
