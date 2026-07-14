from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Optional, Sequence

import requests

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover - optional runtime dependency
    cv2 = None

try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover - optional runtime dependency
    np = None

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover - optional runtime dependency
    Image = None
    ImageOps = None

from app.services.xhs_profile_history import XHSProfileHistory

logger = logging.getLogger(__name__)


@dataclass
class AvatarCandidate:
    image_url: str
    image_bytes: bytes
    filename: str
    source: str
    age: int
    gender: str
    tag: str
    avatar_key: str = ""


@dataclass(frozen=True)
class AvatarCandidateRef:
    image_url: str
    filename: str
    source: str
    age: int
    gender: str
    tag: str
    category: str
    style_key: str = ""
    avatar_key: str = ""


@dataclass(frozen=True)
class TagSource:
    tag: str
    category: str
    source: str = "duitang"
    path: str = ""


@dataclass
class AvatarKeyIndex:
    exact_keys: set[str]
    fuzzy_pairs: list[tuple[int, int]]


@dataclass
class StyleHistoryIndex:
    exact_keys: set[str]
    recent_keys: list[str]


def _build_tag_profile(gender: str, age_range: str) -> list[TagSource]:
    common_by_category: dict[str, list[str]] = {
        "back": [
            "背影头像",
            "氛围感背影",
            "侧影头像",
            "远景背影头像",
            "逆光背影头像",
            "海边背影头像",
            "路灯背影头像",
        ],
        "scenery": [
            "风景头像",
            "治愈系风景头像",
            "小众风景头像",
            "高级感风景头像",
            "落日头像",
            "海边头像",
            "天空头像",
            "城市夜景头像",
            "森林风景头像",
            "胶片风景头像",
            "日落头像",
        ],
        "pet": [
            "宠物头像",
            "猫咪头像",
            "狗狗头像",
            "可爱宠物头像",
            "治愈系宠物头像",
            "小狗头像",
            "小猫头像",
        ],
        "still": [
            "花草头像",
            "静物头像",
            "小众静物头像",
            "鲜花头像",
            "ins静物头像",
            "极简头像",
            "胶片静物头像",
        ],
    }
    person_tags: dict[tuple[str, str], list[str]] = {
        ("female", "22-25"): [
            "女生头像",
            "真人女生头像",
            "生活感女生头像",
            "自然女生头像",
            "真实感女生头像",
            "氛围感女生头像",
            "干净女生头像",
            "侧脸女生头像",
            "胶片女头",
        ],
        ("female", "25-28"): [
            "女生头像",
            "真人女生头像",
            "温柔女生头像",
            "高级感女生头像",
            "女生侧脸头像",
            "生活感女生头像",
            "通勤女生头像",
            "自然感女生头像",
            "胶片女头",
        ],
        ("female", "30-35"): [
            "女生头像",
            "成熟女生头像",
            "成熟头像女",
            "真实感女头像",
            "气质女头像",
            "女生侧脸头像",
            "知性女头像",
            "通勤女头像",
            "通勤女头",
        ],
        ("male", "22-25"): [
            "男生头像",
            "真人男生头像",
            "生活感男生头像",
            "自然男生头像",
            "少年感男生头像",
            "男生侧脸头像",
            "干净男生头像",
            "清爽男生头像",
            "胶片男头",
        ],
        ("male", "25-28"): [
            "男生头像",
            "真人男生头像",
            "高级感男生头像",
            "自然感男生头像",
            "通勤男生头像",
            "男生侧脸头像",
            "清爽男生头像",
            "胶片男头",
        ],
        ("male", "30-35"): [
            "男生头像",
            "成熟男头像",
            "商务男头像",
            "真实感男头像",
            "气质男头像",
            "男生侧脸头像",
            "稳重男头像",
            "通勤男头像",
            "商务头像男",
        ],
    }
    back_tags: dict[str, list[str]] = {
        "female": ["女生背影头像", "女生背影", "背影女头像", "侧身女生头像", "女生氛围背影", "女生侧背头像"],
        "male": ["男生背影头像", "男生背影", "背影男头像", "侧身男生头像", "男生氛围背影", "男生侧背头像"],
    }
    combined: list[TagSource] = []
    for tag in person_tags[(gender, age_range)]:
        combined.append(TagSource(tag, "person"))
    for tag in back_tags[gender]:
        combined.append(TagSource(tag, "back"))
    for category in ("back", "scenery", "pet", "still"):
        for tag in common_by_category[category]:
            combined.append(TagSource(tag, category))
    return combined


class XHSAvatarProvider:
    BASE_TAG_URL = "https://www.duitang.com/blogs/tag/?name={name}"
    WOYAOGEXING_BASE_URL = "https://www.woyaogexing.com"
    ROOT_DIR = Path(__file__).resolve().parents[3]
    JSHOOK_PATH = ROOT_DIR / "jshook"
    JSHOOK_PY_PATH = ROOT_DIR / "jshook.py"
    CACHE_ROOT = ROOT_DIR / "run-logs" / "profile-pools" / "avatar-cache"
    ANALYSIS_CACHE_ROOT = ROOT_DIR / "run-logs" / "profile-pools" / "avatar-analysis"
    _JSHOOK_PROBED = False
    _ANALYSIS_MEMORY_CACHE: dict[str, dict[str, str | bool]] = {}
    _OPTIONAL_DEP_WARNINGS_EMITTED: set[str] = set()
    _FACE_CASCADE_INIT_ATTEMPTED = False
    _FETCH_LOCK = threading.Lock()
    HTML_CACHE_TTL_SECONDS = 24 * 60 * 60
    IMAGE_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
    TAG_PROFILES: dict[tuple[str, str], list[TagSource]] = {
        ("female", "22-25"): _build_tag_profile("female", "22-25"),
        ("female", "25-28"): _build_tag_profile("female", "25-28"),
        ("female", "30-35"): _build_tag_profile("female", "30-35"),
        ("male", "22-25"): _build_tag_profile("male", "22-25"),
        ("male", "25-28"): _build_tag_profile("male", "25-28"),
        ("male", "30-35"): _build_tag_profile("male", "30-35"),
    }
    FACE_CASCADE = None
    PROFILE_FACE_CASCADE = None
    CATEGORY_WEIGHTS: dict[tuple[str, str], dict[str, int]] = {
        ("female", "22-25"): {"person": 3, "back": 2, "scenery": 3, "pet": 1, "still": 1},
        ("female", "25-28"): {"person": 3, "back": 2, "scenery": 3, "pet": 1, "still": 1},
        ("female", "30-35"): {"person": 2, "back": 2, "scenery": 3, "pet": 1, "still": 2},
        ("male", "22-25"): {"person": 3, "back": 2, "scenery": 3, "pet": 1, "still": 1},
        ("male", "25-28"): {"person": 3, "back": 2, "scenery": 3, "pet": 1, "still": 1},
        ("male", "30-35"): {"person": 2, "back": 2, "scenery": 3, "pet": 1, "still": 2},
    }
    _ANIME_LIKE_NEEDLES = (
        "动漫",
        "卡通",
        "二次元",
        "插画",
        "手绘",
        "q版",
        "漫画",
        "像素",
        "拟人",
        "乙女",
        "男头",
        "女头",
    )

    @staticmethod
    def _normalize_gender(value: Optional[str]) -> str:
        text = str(value or "").strip().lower()
        if text in {"male", "m", "男"}:
            return "male"
        return "female"

    @staticmethod
    def _normalize_age_range(value: Optional[str]) -> str:
        text = str(value or "").strip()
        mapping = {
            "22-25": "22-25",
            "25-28": "25-28",
            "30-35": "30-35",
        }
        return mapping.get(text, "25-28")

    @classmethod
    def _age_midpoint(cls, value: str) -> int:
        start, end = value.split("-")
        return (int(start) + int(end)) // 2

    @classmethod
    def _call_jshook_probe(cls, label: str) -> None:
        if cls._JSHOOK_PROBED:
            return
        command: list[str] | None = None
        if cls.JSHOOK_PATH.exists():
            command = [str(cls.JSHOOK_PATH)]
        elif cls.JSHOOK_PY_PATH.exists():
            command = ["python3", str(cls.JSHOOK_PY_PATH)]
        if not command:
            return
        if Image is None:
            cls._warn_optional_dependency_once("pillow", "Pillow 未安装，跳过 jshook 探测预热。")
            return
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                image = Image.new("RGB", (8, 8), color=(255, 255, 255))
                image.save(tmp.name, format="PNG")
                payload = {
                    "prompt": f"avatar-source-probe:{label}",
                    "screen": {"screenshot_path": tmp.name},
                }
                subprocess.run(command, input=json.dumps(payload).encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=20)
                cls._JSHOOK_PROBED = True
        except Exception:
            return

    @classmethod
    def _warn_optional_dependency_once(cls, key: str, message: str) -> None:
        if key in cls._OPTIONAL_DEP_WARNINGS_EMITTED:
            return
        cls._OPTIONAL_DEP_WARNINGS_EMITTED.add(key)
        logger.warning(message)

    @classmethod
    def _ensure_face_cascades(cls):
        if cls._FACE_CASCADE_INIT_ATTEMPTED:
            return cls.FACE_CASCADE, cls.PROFILE_FACE_CASCADE
        cls._FACE_CASCADE_INIT_ATTEMPTED = True
        if cv2 is None:
            cls._warn_optional_dependency_once("opencv", "OpenCV 未安装，头像人脸检测将退化为无检测模式。")
            return None, None
        try:
            cls.FACE_CASCADE = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))
            cls.PROFILE_FACE_CASCADE = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_profileface.xml"))
        except Exception as exc:
            cls._warn_optional_dependency_once("opencv-init", f"OpenCV 级联分类器初始化失败，头像检测将退化处理: {exc}")
            cls.FACE_CASCADE = None
            cls.PROFILE_FACE_CASCADE = None
        return cls.FACE_CASCADE, cls.PROFILE_FACE_CASCADE

    @classmethod
    def _build_tag_url(cls, tag_name: str, *, source: str = "duitang", path: str = "") -> str:
        if source == "woyaogexing":
            normalized_path = str(path or "").strip() or "/"
            return urllib.parse.urljoin(cls.WOYAOGEXING_BASE_URL, normalized_path)
        return cls.BASE_TAG_URL.format(name=urllib.parse.quote(tag_name))

    @staticmethod
    def _build_referer(url: str) -> str:
        host = urllib.parse.urlparse(url).netloc.lower()
        if "woyaogexing.com" in host:
            return "https://www.woyaogexing.com/"
        return "https://www.duitang.com/"

    @classmethod
    def _cache_path_for(cls, url: str, suffix: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        cls.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        return cls.CACHE_ROOT / f"{digest}{suffix}"

    @classmethod
    def _analysis_cache_key(cls, url: str, category: str) -> str:
        return hashlib.sha256(f"{category}:{url}".encode("utf-8")).hexdigest()

    @classmethod
    def _analysis_cache_path_for(cls, url: str, category: str) -> Path:
        cls.ANALYSIS_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        return cls.ANALYSIS_CACHE_ROOT / f"{cls._analysis_cache_key(url, category)}.json"

    @staticmethod
    def _cache_is_fresh(path: Path, ttl_seconds: int) -> bool:
        if not path.exists():
            return False
        if ttl_seconds <= 0:
            return True
        try:
            return (time.time() - path.stat().st_mtime) <= ttl_seconds
        except Exception:
            return False

    @classmethod
    def _load_candidate_analysis(cls, url: str, category: str) -> Optional[dict[str, str | bool]]:
        cache_key = cls._analysis_cache_key(url, category)
        cached = cls._ANALYSIS_MEMORY_CACHE.get(cache_key)
        if isinstance(cached, dict):
            return dict(cached)

        cache_path = cls._analysis_cache_path_for(url, category)
        if not cache_path.exists():
            return None
        try:
            payload = json.loads(cache_path.read_text("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None

        normalized = {
            "usable": bool(payload.get("usable")),
            "avatar_key": str(payload.get("avatar_key") or "").strip(),
            "suffix": str(payload.get("suffix") or "").strip() or ".jpg",
        }
        cls._ANALYSIS_MEMORY_CACHE[cache_key] = normalized
        return dict(normalized)

    @classmethod
    def _save_candidate_analysis(cls, url: str, category: str, payload: dict[str, str | bool]) -> None:
        cache_key = cls._analysis_cache_key(url, category)
        normalized = {
            "usable": bool(payload.get("usable")),
            "avatar_key": str(payload.get("avatar_key") or "").strip(),
            "suffix": str(payload.get("suffix") or "").strip() or ".jpg",
        }
        if len(cls._ANALYSIS_MEMORY_CACHE) >= 5000:
            cls._ANALYSIS_MEMORY_CACHE.clear()
        cls._ANALYSIS_MEMORY_CACHE[cache_key] = normalized
        try:
            cls._analysis_cache_path_for(url, category).write_text(
                json.dumps(normalized, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    @classmethod
    def _fetch_text(cls, url: str) -> str:
        cache_path = cls._cache_path_for(url, ".html")
        if cls._cache_is_fresh(cache_path, cls.HTML_CACHE_TTL_SECONDS):
            try:
                return cache_path.read_text("utf-8")
            except Exception:
                pass
        cls._call_jshook_probe(url)
        response = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 Moyunteng/1.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Referer": cls._build_referer(url),
            },
            timeout=(8, 12),
        )
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding or "utf-8"
        text = response.text
        try:
            cache_path.write_text(text, encoding="utf-8")
        except Exception:
            pass
        return text

    @classmethod
    def _fetch_bytes(cls, url: str) -> bytes:
        suffix = Path(urllib.parse.urlparse(url).path).suffix or ".img"
        cache_path = cls._cache_path_for(url, suffix)
        if cls._cache_is_fresh(cache_path, cls.IMAGE_CACHE_TTL_SECONDS):
            try:
                return cache_path.read_bytes()
            except Exception:
                pass
        cls._call_jshook_probe(url)
        response = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 Moyunteng/1.0",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Referer": cls._build_referer(url),
            },
            timeout=(8, 12),
        )
        response.raise_for_status()
        content = response.content
        try:
            cache_path.write_bytes(content)
        except Exception:
            pass
        return content

    @staticmethod
    def _extract_duitang_image_urls(html: str) -> list[str]:
        urls = re.findall(r"https://[^\s\"'<>]+?\.(?:jpg|jpeg|png|webp)", html, flags=re.I)
        cleaned = []
        seen = set()
        for url in urls:
            if "uploads/blog/" not in url:
                continue
            normalized = url.replace("&amp;", "&")
            if normalized not in seen:
                seen.add(normalized)
                cleaned.append(normalized)
        return cleaned

    @classmethod
    def _extract_woyaogexing_image_urls(cls, html: str) -> list[str]:
        urls = re.findall(r"<img[^>]+src=\"([^\"]+)\"", html, flags=re.I)
        cleaned = []
        seen = set()
        for url in urls:
            normalized = url.replace("&amp;", "&").strip()
            if normalized.startswith("//"):
                normalized = f"https:{normalized}"
            elif normalized.startswith("/"):
                normalized = urllib.parse.urljoin(cls.WOYAOGEXING_BASE_URL, normalized)
            if not re.search(r"\.(?:jpg|jpeg|png|webp)(?:\?|$)", normalized, flags=re.I):
                continue
            if "img2.woyaogexing.com/" not in normalized:
                continue
            if normalized not in seen:
                seen.add(normalized)
                cleaned.append(normalized)
        return cleaned

    @classmethod
    def _extract_image_urls(cls, html: str, *, source: str) -> list[str]:
        if source == "woyaogexing":
            return cls._extract_woyaogexing_image_urls(html)
        return cls._extract_duitang_image_urls(html)

    @staticmethod
    def _image_fingerprint(image_bytes: bytes) -> str:
        if Image is None or ImageOps is None:
            return hashlib.sha256(image_bytes).hexdigest()
        with Image.open(BytesIO(image_bytes)) as raw:
            image = ImageOps.exif_transpose(raw.convert("RGB"))
            average_image = ImageOps.fit(image.convert("L"), (8, 8))
            average_pixels = list(average_image.getdata())
            average_value = sum(average_pixels) / max(len(average_pixels), 1)
            average_bits = "".join("1" if px >= average_value else "0" for px in average_pixels)

            difference_image = ImageOps.fit(image.convert("L"), (9, 8))
            difference_pixels = list(difference_image.getdata())
            difference_bits = []
            for row in range(8):
                offset = row * 9
                for col in range(8):
                    left = difference_pixels[offset + col]
                    right = difference_pixels[offset + col + 1]
                    difference_bits.append("1" if left >= right else "0")

        average_hex = f"{int(average_bits, 2):016x}"
        difference_hex = f"{int(''.join(difference_bits), 2):016x}"
        return f"{difference_hex}{average_hex}"

    @staticmethod
    def _parse_fuzzy_avatar_key(value: str) -> Optional[tuple[int, int]]:
        text = str(value or "").strip().lower()
        if len(text) != 32 or not re.fullmatch(r"[0-9a-f]{32}", text):
            return None
        try:
            return int(text[:16], 16), int(text[16:], 16)
        except Exception:
            return None

    @classmethod
    def _build_avatar_key_index(cls, values: Sequence[str]) -> AvatarKeyIndex:
        exact_keys: set[str] = set()
        fuzzy_pairs: list[tuple[int, int]] = []
        for item in values:
            normalized = XHSProfileHistory.normalize_avatar_key(item)
            if not normalized or normalized in exact_keys:
                continue
            exact_keys.add(normalized)
            parsed = cls._parse_fuzzy_avatar_key(normalized)
            if parsed is not None:
                fuzzy_pairs.append(parsed)
        return AvatarKeyIndex(exact_keys=exact_keys, fuzzy_pairs=fuzzy_pairs)

    @staticmethod
    def _bit_count(value: int) -> int:
        return bin(value).count("1")

    @classmethod
    def _avatar_key_conflicts(cls, avatar_key: str, index: AvatarKeyIndex) -> bool:
        normalized = XHSProfileHistory.normalize_avatar_key(avatar_key)
        if not normalized:
            return False
        if normalized in index.exact_keys:
            return True

        parsed = cls._parse_fuzzy_avatar_key(normalized)
        if parsed is None:
            return False

        candidate_difference, candidate_average = parsed
        for existing_difference, existing_average in index.fuzzy_pairs:
            if (
                cls._bit_count(candidate_difference ^ existing_difference) <= 6
                and cls._bit_count(candidate_average ^ existing_average) <= 8
            ):
                return True
        return False

    @classmethod
    def _remember_avatar_key(cls, avatar_key: str, index: AvatarKeyIndex) -> None:
        normalized = XHSProfileHistory.normalize_avatar_key(avatar_key)
        if not normalized or normalized in index.exact_keys:
            return
        index.exact_keys.add(normalized)
        parsed = cls._parse_fuzzy_avatar_key(normalized)
        if parsed is not None:
            index.fuzzy_pairs.append(parsed)

    @staticmethod
    def _looks_usable(image_bytes: bytes, category: str) -> bool:
        try:
            if Image is None or ImageOps is None:
                return bool(image_bytes)
            with Image.open(BytesIO(image_bytes)) as raw:
                width, height = raw.size
                if min(width, height) < 180:
                    return False
                ratio = width / max(height, 1)
                if ratio < 0.68 or ratio > 1.45:
                    return False
                if raw.mode == "P":
                    raw = raw.convert("RGB")
                grayscale = ImageOps.fit(raw.convert("L"), (24, 24))
                extrema = grayscale.getextrema()
                contrast = (extrema[1] - extrema[0]) if extrema else 0
                if contrast < 24:
                    return False
                rgb = ImageOps.exif_transpose(raw.convert("RGB"))
                has_face = False
                face_cascade, profile_cascade = XHSAvatarProvider._ensure_face_cascades()
                if cv2 is not None and np is not None and face_cascade is not None and profile_cascade is not None:
                    face_input = np.array(rgb)
                    face_gray = cv2.cvtColor(face_input, cv2.COLOR_RGB2GRAY)
                    frontal = face_cascade.detectMultiScale(face_gray, scaleFactor=1.1, minNeighbors=4, minSize=(48, 48))
                    profile = profile_cascade.detectMultiScale(face_gray, scaleFactor=1.1, minNeighbors=4, minSize=(48, 48))
                    has_face = len(frontal) > 0 or len(profile) > 0
                if category == "person":
                    return has_face or contrast >= 36
                if category == "back":
                    return True
                if category in {"scenery", "pet", "still"}:
                    sample = ImageOps.fit(rgb, (18, 18)).convert("RGB")
                    colors = sample.getcolors(maxcolors=400)
                    if not colors or len(colors) < 20:
                        return False
                    return True
                return has_face or category in {"scenery", "pet", "still"}
        except Exception:
            return False

    @classmethod
    def _tag_looks_anime_like(cls, tag: str) -> bool:
        text = str(tag or "").strip().lower()
        if not text:
            return False
        return any(needle in text for needle in cls._ANIME_LIKE_NEEDLES)

    @staticmethod
    def _style_family(tag: str, category: str) -> str:
        text = str(tag or "").strip().lower()
        normalized_category = str(category or "").strip().lower() or "unknown"
        if normalized_category == "person":
            if any(needle in text for needle in ("侧脸", "侧颜")):
                return "person-side"
            if any(needle in text for needle in ("通勤", "商务", "职场")):
                return "person-commute"
            if any(needle in text for needle in ("胶片", "复古")):
                return "person-film"
            if any(needle in text for needle in ("温柔", "气质", "成熟", "知性", "高级")):
                return "person-soft"
            return "person-general"
        if normalized_category == "back":
            if any(needle in text for needle in ("海边", "海岸")):
                return "back-sea"
            if any(needle in text for needle in ("路灯", "夜景", "城市")):
                return "back-city-night"
            if any(needle in text for needle in ("逆光", "日落", "落日")):
                return "back-sunset"
            return "back-general"
        if normalized_category == "scenery":
            if any(needle in text for needle in ("海边", "海岸")):
                return "scenery-sea"
            if any(needle in text for needle in ("天空", "云", "日落", "落日")):
                return "scenery-sky"
            if any(needle in text for needle in ("森林", "草地", "山野")):
                return "scenery-green"
            if any(needle in text for needle in ("城市", "夜景")):
                return "scenery-city"
            if any(needle in text for needle in ("胶片", "复古")):
                return "scenery-film"
            return "scenery-general"
        if normalized_category == "pet":
            if any(needle in text for needle in ("猫", "猫咪", "小猫")):
                return "pet-cat"
            if any(needle in text for needle in ("狗", "狗狗", "小狗")):
                return "pet-dog"
            return "pet-general"
        if normalized_category == "still":
            if any(needle in text for needle in ("花", "鲜花", "花草")):
                return "still-flower"
            if any(needle in text for needle in ("极简", "ins", "静物")):
                return "still-minimal"
            if any(needle in text for needle in ("胶片", "复古")):
                return "still-film"
            return "still-general"
        return normalized_category

    @classmethod
    def _build_style_key(cls, *, category: str, tag: str, avatar_key: str) -> str:
        normalized_avatar_key = XHSProfileHistory.normalize_avatar_key(avatar_key)
        family = cls._style_family(tag, category)
        if not normalized_avatar_key:
            return family
        parsed = cls._parse_fuzzy_avatar_key(normalized_avatar_key)
        if parsed is None:
            return f"{family}:{normalized_avatar_key[:12]}"
        difference, average = parsed
        return f"{family}:{difference >> 48:04x}:{average >> 48:04x}"

    @staticmethod
    def _style_history_tail_size(count: int) -> int:
        return max(4, min(12, count * 2))

    @classmethod
    def _build_style_history_index(cls, values: Sequence[str], *, count: int) -> StyleHistoryIndex:
        recent: list[str] = []
        exact: set[str] = set()
        for item in values:
            text = str(item or "").strip()
            if not text:
                continue
            recent.append(text)
        tail = recent[-cls._style_history_tail_size(count):]
        for item in tail:
            exact.add(item)
        return StyleHistoryIndex(exact_keys=exact, recent_keys=tail)

    @staticmethod
    def _style_family_from_style_key(style_key: str) -> str:
        normalized = str(style_key or "").strip()
        if not normalized:
            return ""
        return normalized.split(":", 1)[0].strip()

    @classmethod
    def _style_key_recently_used(cls, style_key: str, index: StyleHistoryIndex) -> bool:
        normalized = str(style_key or "").strip()
        if not normalized:
            return False
        family = cls._style_family_from_style_key(normalized)
        for existing in index.recent_keys:
            if normalized == str(existing or "").strip():
                return True
            if family and family == cls._style_family_from_style_key(existing):
                return True
        return False

    @classmethod
    def _remember_style_key(cls, style_key: str, index: StyleHistoryIndex, *, count: int) -> None:
        normalized = str(style_key or "").strip()
        if not normalized:
            return
        index.recent_keys.append(normalized)
        max_size = cls._style_history_tail_size(count)
        if len(index.recent_keys) > max_size:
            index.recent_keys = index.recent_keys[-max_size:]
        index.exact_keys = set(index.recent_keys)

    @classmethod
    def _build_style_history(cls, candidates: Sequence[AvatarCandidate]) -> list[str]:
        keys: list[str] = []
        for item in candidates:
            style_key = str(getattr(item, "tag", "") or "").strip()
            avatar_key = str(getattr(item, "avatar_key", "") or "").strip()
            category = cls._infer_category_from_candidate(item)
            if not category:
                continue
            built = cls._build_style_key(category=category, tag=style_key, avatar_key=avatar_key)
            if built:
                keys.append(built)
        return keys

    @staticmethod
    def _infer_category_from_candidate(candidate: AvatarCandidate) -> str:
        source = str(getattr(candidate, "source", "") or "")
        tag = str(getattr(candidate, "tag", "") or "")
        filename = str(getattr(candidate, "filename", "") or "")
        probe = " ".join([source, tag, filename]).lower()
        if any(needle in probe for needle in ("背影", "侧背")):
            return "back"
        if any(needle in probe for needle in ("风景", "天空", "夜景", "森林", "海边", "日落")):
            return "scenery"
        if any(needle in probe for needle in ("宠物", "猫", "狗")):
            return "pet"
        if any(needle in probe for needle in ("静物", "花草", "鲜花", "极简", "ins")):
            return "still"
        return "person"

    @classmethod
    def _collect_urls_for_tags(cls, tags: list[TagSource], *, limit: int) -> list[tuple[str, str, str]]:
        collected: list[tuple[str, str, str]] = []
        seen = set()
        shuffled_tags = list(tags)
        random.Random().shuffle(shuffled_tags)
        buckets: list[tuple[TagSource, list[str]]] = []
        per_tag_cap = max(6, min(14, (limit // max(len(shuffled_tags), 1)) + 4))
        collected_url_count = 0
        for source in shuffled_tags:
            # 单个账号只需要少量头像候选，扫够就停，避免每次资料更新都抓几十个标签页。
            if collected_url_count >= limit and len(buckets) >= 3:
                break
            try:
                page_url = cls._build_tag_url(source.tag, source=source.source, path=source.path)
                html = cls._fetch_text(page_url)
            except Exception:
                continue
            image_urls = cls._extract_image_urls(html, source=source.source)
            random.Random().shuffle(image_urls)
            image_urls = image_urls[:per_tag_cap]
            if image_urls:
                buckets.append((source, image_urls))
                collected_url_count += len(image_urls)
        if not buckets:
            return collected
        index = 0
        while len(collected) < limit:
            progressed = False
            for source, image_urls in buckets:
                if index >= len(image_urls):
                    continue
                image_url = image_urls[index]
                if image_url in seen:
                    continue
                seen.add(image_url)
                collected.append((source.tag, source.category, image_url))
                progressed = True
                if len(collected) >= limit:
                    return collected
            if not progressed:
                break
            index += 1
        return collected

    @classmethod
    def _build_category_plan(cls, *, gender: str, age_range: str, count: int) -> list[str]:
        weights = cls.CATEGORY_WEIGHTS.get((gender, age_range)) or {"person": 4, "back": 2, "scenery": 2, "pet": 1, "still": 1}
        total_weight = sum(weights.values())
        plan: list[str] = []
        for category, weight in weights.items():
            quota = max(0, round(count * weight / total_weight))
            plan.extend([category] * quota)
        order = ["person", "back", "scenery", "pet", "still"]
        while len(plan) < count:
            plan.append(order[len(plan) % len(order)])
        if len(plan) > count:
            plan = plan[:count]
        pools: dict[str, int] = {category: plan.count(category) for category in order}
        shuffled: list[str] = []
        last_category = ""
        while len(shuffled) < count:
            ranked = [
                category
                for category in order
                if pools.get(category, 0) > 0
            ]
            if not ranked:
                break
            ranked.sort(key=lambda category: (-pools[category], order.index(category)))
            pick = ranked[0]
            if pick == last_category and len(ranked) > 1:
                pick = ranked[1]
            shuffled.append(pick)
            pools[pick] -= 1
            last_category = pick
        if len(shuffled) == count:
            return shuffled
        random.Random().shuffle(plan)
        return plan

    @classmethod
    def _inspect_candidate(cls, *, image_url: str, category: str) -> Optional[dict[str, str | bool]]:
        cached = cls._load_candidate_analysis(image_url, category)
        if cached is not None:
            return cached

        suffix = Path(urllib.parse.urlparse(image_url).path).suffix or ".jpg"
        try:
            image_bytes = cls._fetch_bytes(image_url)
        except Exception:
            return None

        usable = cls._looks_usable(image_bytes, category)
        payload: dict[str, str | bool] = {
            "usable": bool(usable),
            "avatar_key": cls._image_fingerprint(image_bytes) if usable else "",
            "suffix": suffix,
        }
        cls._save_candidate_analysis(image_url, category, payload)
        return payload

    @classmethod
    def _build_candidate_ref(
        cls,
        *,
        image_url: str,
        tag: str,
        category: str,
        index: int,
        source_lookup: dict[tuple[str, str], str],
        age_value: int,
        normalized_gender: str,
        normalized_age_range: str,
        used_avatar_keys: set[str],
        seen_hashes: set[str],
    ) -> Optional[AvatarCandidateRef]:
        if cls._tag_looks_anime_like(tag):
            return None
        analysis = cls._inspect_candidate(image_url=image_url, category=category)
        if not analysis or not bool(analysis.get("usable")):
            return None

        avatar_key = str(analysis.get("avatar_key") or "").strip()
        if not avatar_key or avatar_key in seen_hashes or avatar_key in used_avatar_keys:
            return None

        seen_hashes.add(avatar_key)
        suffix = str(analysis.get("suffix") or "").strip() or ".jpg"
        return AvatarCandidateRef(
            image_url=image_url,
            filename=f"{normalized_gender}-{normalized_age_range}-{index}{suffix}",
            source=source_lookup.get((tag, category), cls._build_tag_url(tag)),
            age=age_value,
            gender=normalized_gender,
            tag=tag,
            category=category,
            style_key=cls._build_style_key(category=category, tag=tag, avatar_key=avatar_key),
            avatar_key=avatar_key,
        )

    @staticmethod
    def _target_candidate_count(count: int) -> int:
        buffer = min(max(count, 8), 30)
        return count + buffer

    @classmethod
    def _should_stop_collecting(
        cls,
        *,
        candidate_count: int,
        count: int,
        category_buckets: dict[str, list[AvatarCandidateRef]],
        category_plan: list[str],
    ) -> bool:
        primary_target = cls._target_candidate_count(count)
        if candidate_count < primary_target:
            return False

        available_categories = {category for category, bucket in category_buckets.items() if bucket}
        required_categories = set(category_plan)
        if required_categories.issubset(available_categories):
            return True

        secondary_target = max(primary_target, min(count * 3, count + 40))
        return candidate_count >= secondary_target

    @classmethod
    def _materialize_candidate(cls, ref: AvatarCandidateRef) -> AvatarCandidate:
        return AvatarCandidate(
            image_url=ref.image_url,
            image_bytes=cls._fetch_bytes(ref.image_url),
            filename=ref.filename,
            source=ref.source,
            age=ref.age,
            gender=ref.gender,
            tag=ref.tag,
            avatar_key=ref.avatar_key,
        )

    @classmethod
    def _pop_next_candidate(
        cls,
        bucket: list[AvatarCandidateRef],
        *,
        blocked_keys: AvatarKeyIndex,
        style_history: StyleHistoryIndex,
        used_urls: set[str],
        count: int,
        allow_recent_style_reuse: bool = False,
    ) -> Optional[AvatarCandidate]:
        deferred: list[AvatarCandidateRef] = []
        while bucket:
            ref = bucket.pop(0)
            if ref.image_url in used_urls:
                continue
            if cls._avatar_key_conflicts(ref.avatar_key, blocked_keys):
                continue
            if not allow_recent_style_reuse and cls._style_key_recently_used(ref.style_key, style_history):
                deferred.append(ref)
                continue
            try:
                candidate = cls._materialize_candidate(ref)
            except Exception:
                continue
            used_urls.add(candidate.image_url)
            cls._remember_avatar_key(candidate.avatar_key, blocked_keys)
            cls._remember_style_key(ref.style_key, style_history, count=count)
            if deferred:
                bucket.extend(deferred)
            return candidate
        if deferred:
            bucket.extend(deferred)
        return None

    @classmethod
    def _build_blocked_key_index(
        cls,
        *,
        allow_history_reuse: bool,
        exclude_avatar_keys: Optional[Sequence[str]],
    ) -> AvatarKeyIndex:
        blocked: list[str] = []
        if not allow_history_reuse:
            blocked.extend(XHSProfileHistory.get_used_avatar_keys())
        blocked.extend(exclude_avatar_keys or [])
        return cls._build_avatar_key_index(blocked)

    @classmethod
    def _shuffle_candidate_buckets(
        cls,
        category_buckets: dict[str, list[AvatarCandidateRef]],
    ) -> dict[str, list[AvatarCandidateRef]]:
        working_buckets = {category: list(bucket) for category, bucket in category_buckets.items()}
        for bucket in working_buckets.values():
            random.Random().shuffle(bucket)
        return working_buckets

    @classmethod
    def fetch_batch(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]] = None,
        allow_history_reuse: bool = False,
        remember_history: bool = True,
    ) -> list[AvatarCandidate]:
        if count <= 0:
            return []

        normalized_gender = cls._normalize_gender(gender)
        normalized_age_range = cls._normalize_age_range(age_range)
        tags = cls.TAG_PROFILES[(normalized_gender, normalized_age_range)]
        category_plan = cls._build_category_plan(gender=normalized_gender, age_range=normalized_age_range, count=count)
        if count <= 3:
            scan_limit = max(48, count * 32)
        else:
            scan_limit = max(180, len(tags) * 18, count * 24)
        url_candidates = cls._collect_urls_for_tags(tags, limit=scan_limit)

        results: list[AvatarCandidate] = []
        seen_hashes: set[str] = set()
        category_buckets: dict[str, list[AvatarCandidateRef]] = {}
        age_value = cls._age_midpoint(normalized_age_range)
        source_lookup = {
            (item.tag, item.category): cls._build_tag_url(item.tag, source=item.source, path=item.path)
            for item in tags
        }
        used_avatar_keys = set()
        if not allow_history_reuse:
            used_avatar_keys.update(
                XHSProfileHistory.normalize_avatar_key(item)
                for item in XHSProfileHistory.get_used_avatar_keys()
                if XHSProfileHistory.normalize_avatar_key(item)
            )
        used_avatar_keys.update(
            XHSProfileHistory.normalize_avatar_key(item)
            for item in (exclude_avatar_keys or [])
            if XHSProfileHistory.normalize_avatar_key(item)
        )

        collected_candidate_count = 0
        for index, (tag, category, image_url) in enumerate(url_candidates, start=1):
            candidate_ref = cls._build_candidate_ref(
                image_url=image_url,
                tag=tag,
                category=category,
                index=index,
                source_lookup=source_lookup,
                age_value=age_value,
                normalized_gender=normalized_gender,
                normalized_age_range=normalized_age_range,
                used_avatar_keys=used_avatar_keys,
                seen_hashes=seen_hashes,
            )
            if candidate_ref is None:
                continue
            category_buckets.setdefault(category, []).append(candidate_ref)
            collected_candidate_count += 1
            if cls._should_stop_collecting(
                candidate_count=collected_candidate_count,
                count=count,
                category_buckets=category_buckets,
                category_plan=category_plan,
            ):
                break

        with cls._FETCH_LOCK:
            working_buckets = cls._shuffle_candidate_buckets(category_buckets)
            blocked_keys = cls._build_blocked_key_index(
                allow_history_reuse=allow_history_reuse,
                exclude_avatar_keys=exclude_avatar_keys,
            )
            style_history = cls._build_style_history_index([], count=count)
            used_urls: set[str] = set()

            for category in category_plan:
                bucket = working_buckets.get(category) or []
                picked = cls._pop_next_candidate(
                    bucket,
                    blocked_keys=blocked_keys,
                    style_history=style_history,
                    used_urls=used_urls,
                    count=count,
                )
                if picked is None:
                    continue
                results.append(picked)
                if len(results) >= count:
                    break

            if len(results) < count:
                for fallback_category in ["person", "back", "scenery", "pet", "still"]:
                    bucket = working_buckets.get(fallback_category) or []
                    while len(results) < count:
                        candidate = cls._pop_next_candidate(
                            bucket,
                            blocked_keys=blocked_keys,
                            style_history=style_history,
                            used_urls=used_urls,
                            count=count,
                            allow_recent_style_reuse=True,
                        )
                        if candidate is None:
                            break
                        results.append(candidate)

            if len(results) < count:
                raise ValueError(f"自动头像数量不足：需要 {count} 张，实际只找到 {len(results)} 张")

            if remember_history:
                XHSProfileHistory.remember_avatar_keys([getattr(item, "avatar_key", "") for item in results[:count]])

        return results[:count]
