#!/usr/bin/env python3
"""
本地 jshook 命令版验证码处理器。

特点：
- 兼容 stdin JSON 和环境变量 `XHS_CAPTCHA_CONTEXT_JSON` 两种调用方式
- 更严格地判断是否真的处于图片验证码页，避免把登录页/桌面误判为验证码
- 支持题目语义约束解析（不仅限于硬编码的几条 selector）
- 支持本地模板库 + 动态模板学习
- 支持对接外部 AI 识别服务（HTTP JSON），在本地置信度不足时自动兜底
- 保持输出格式兼容：stdout JSON，包含 success/actions
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import pickle
import re
import sys
import time
import warnings
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover - optional runtime dependency
    cv2 = None

try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover - optional runtime dependency
    np = None

warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL 1.1.1+")

import requests

try:
    from rapidocr_onnxruntime import RapidOCR
except Exception:  # pragma: no cover
    RapidOCR = None


ROOT = Path(__file__).resolve().parent
ENV_FILE_VALUES: Dict[str, str] = {}


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key and key not in ENV_FILE_VALUES:
            ENV_FILE_VALUES[key] = value
        current = os.environ.get(key)
        if key and (current is None or not str(current).strip()):
            os.environ[key] = value


def _bootstrap_env() -> None:
    _load_env_file(ROOT / ".env")
    _load_env_file(ROOT / "backend" / ".env")


_bootstrap_env()

REFERENCE_SCREEN_SIZE = (1080, 2340)
SELECTOR_MEMORY_PATH = ROOT / ".cache" / "xhs_captcha_selector_memory_v1.pkl"
DYNAMIC_TEMPLATE_BANK_PATH = ROOT / ".cache" / "xhs_captcha_template_bank_v2.pkl"
AI_RESULT_CACHE_PATH = ROOT / ".cache" / "xhs_captcha_ai_result_cache_v1.pkl"
STATIC_TEMPLATE_CACHE_PATH = ROOT / ".cache" / "xhs_captcha_static_template_cache_v1.pkl"
CAPTCHA_AI_SETTINGS_FILE = ROOT / "run-logs" / "settings" / "register_captcha_ai.json"
DEFAULT_LOCAL_CAPTCHA_AI_URL = "http://127.0.0.1:18081/solve"

LOCAL_MIN_SELECTOR_SCORE = float(os.environ.get("XHS_CAPTCHA_LOCAL_MIN_SELECTOR_SCORE", "0.58"))
LOCAL_MIN_MARGIN = float(os.environ.get("XHS_CAPTCHA_LOCAL_MIN_MARGIN", "0.03"))
AI_TIMEOUT_SECONDS = float(os.environ.get("XHS_CAPTCHA_AI_TIMEOUT_SECONDS", "30"))
AI_REQUEST_ATTEMPTS = max(1, int(os.environ.get("XHS_CAPTCHA_AI_REQUEST_ATTEMPTS", "2") or "2"))
AI_REQUEST_RETRY_DELAY_SECONDS = float(os.environ.get("XHS_CAPTCHA_AI_REQUEST_RETRY_DELAY_SECONDS", "0.8"))


def _load_saved_captcha_ai_settings() -> Dict[str, Any]:
    if not CAPTCHA_AI_SETTINGS_FILE.exists():
        return {}
    try:
        payload = json.loads(CAPTCHA_AI_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _runtime_env_value(key: str) -> str:
    value = str(os.environ.get(key) or "").strip()
    if not value:
        return ""
    env_file_value = str(ENV_FILE_VALUES.get(key) or "").strip()
    if env_file_value and value == env_file_value:
        return ""
    return value


def _saved_or_env(saved_settings: Dict[str, Any], saved_key: str, env_key: str) -> str:
    return str(
        _runtime_env_value(env_key)
        or saved_settings.get(saved_key)
        or os.environ.get(env_key)
        or ""
    ).strip()


def _require_cv_runtime() -> None:
    if cv2 is None or np is None:
        missing = []
        if cv2 is None:
            missing.append("opencv-python-headless")
        if np is None:
            missing.append("numpy")
        raise RuntimeError(f"验证码本地图片识别依赖缺失: {', '.join(missing)}")


def _simple_png_b64_from_array(image: Any) -> Optional[str]:
    # 测试/轻量环境可能没有 OpenCV；此时 AI 识别只需要一张可传输图片，
    # 优先用 Pillow 编码；如果 Pillow 也缺失，则退化为原始数组 base64，
    # 避免 AI 路径和上游配置转发因本地视觉依赖缺失而整体中断。
    if np is None:
        return None
    try:
        from PIL import Image  # type: ignore
        array = np.asarray(image)
        if array.ndim == 2:
            pil_image = Image.fromarray(array.astype("uint8"), mode="L")
        else:
            array = array[:, :, :3].astype("uint8")
            # OpenCV 图像通常是 BGR；AI 验证只看内容，转 RGB 更符合常规图片编码。
            pil_image = Image.fromarray(array[:, :, ::-1], mode="RGB")
        with BytesIO() as buffer:
            pil_image.save(buffer, format="PNG")
            return base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:
        # Pillow 也不可用时，退化为原始数组 base64。字段名仍叫 *_b64，
        # 目的是让 AI 请求路径和上游配置转发不因本地视觉依赖缺失而中断。
        try:
            array = np.asarray(image).astype("uint8", copy=False)
            return base64.b64encode(array.tobytes()).decode("ascii")
        except Exception:
            return None


def _is_truthy_env_value(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on", "ai", "openai", "hybrid"}


def should_prefer_ai() -> bool:
    if _is_truthy_env_value(os.environ.get("XHS_CAPTCHA_AI_PREFER")):
        return True
    solver = str(os.environ.get("XHS_CAPTCHA_SOLVER") or "").strip().lower()
    return solver in {"openai", "hybrid"}


@dataclass(frozen=True)
class Bounds:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self) -> Tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)


@dataclass(frozen=True)
class TextNode:
    value: str
    bounds: Optional[Bounds]
    source: str
    package: str = ""


@dataclass
class PromptConstraints:
    raw_prompt: str
    required: set[str] = field(default_factory=set)
    forbidden: set[str] = field(default_factory=set)

    def to_selector(self) -> str:
        req = "+".join(sorted(self.required)) if self.required else "any"
        forbid = "+".join(sorted(self.forbidden)) if self.forbidden else "none"
        return f"req:{req}|not:{forbid}"


IGNORE_TEXTS = {
    "返回",
    "帮助",
    "安全验证",
    "反馈",
    "换一换",
    "验证",
    "选择最符合描述的2张图片",
    "题库加载中...",
}

PROMPT_HINTS = (
    "不是",
    "不能",
    "不在",
    "不用",
    "不需要",
    "能飞",
    "有腿",
    "动物",
    "物品",
    "食物",
    "用品",
    "容器",
    "鸟类",
    "黑白",
    "辛辣",
    "自然形成",
    "生命",
    "水里游",
    "水生",
    "烹饪",
    "可以坐",
)

TAG_ALIASES: Dict[str, str] = {
    "animal": "animal",
    "动物": "animal",
    "living": "living",
    "有生命": "living",
    "non_living": "non_living",
    "无生命": "non_living",
    "没有生命": "non_living",
    "bird": "bird",
    "鸟": "bird",
    "bird_like": "bird",
    "food": "food",
    "食物": "food",
    "object": "object",
    "物品": "object",
    "用品": "object",
    "daily_item": "daily_item",
    "日常用品": "daily_item",
    "container": "container",
    "容器": "container",
    "non_container": "non_container",
    "non_edible": "non_edible",
    "不能吃": "non_edible",
    "edible": "edible",
    "可食用": "edible",
    "aquatic": "aquatic",
    "水生": "aquatic",
    "non_aquatic": "non_aquatic",
    "can_fly": "can_fly",
    "会飞": "can_fly",
    "能飞": "can_fly",
    "non_walking": "non_walking",
    "不用走路": "non_walking",
    "has_legs": "has_legs",
    "有腿": "has_legs",
    "blackwhite": "blackwhite",
    "黑白": "blackwhite",
    "natural": "natural",
    "自然形成": "natural",
    "manmade": "manmade",
    "人工": "manmade",
    "ready_to_eat": "ready_to_eat",
    "即食": "ready_to_eat",
    "不需要烹饪": "ready_to_eat",
    "liquid": "liquid",
    "液体": "liquid",
    "sit_able": "sit_able",
    "可以坐": "sit_able",
    "spicy": "spicy",
    "辛辣": "spicy",
    "egg_laying": "egg_laying",
    "下蛋": "egg_laying",
    "会下蛋": "egg_laying",
    "mammal": "mammal",
    "哺乳动物": "mammal",
    "vehicle": "vehicle",
    "交通工具": "vehicle",
    "orange": "orange",
    "橙色": "orange",
    "fruit_veg": "fruit_veg",
    "蔬果": "fruit_veg",
    "水果": "fruit_veg",
    "蔬菜": "fruit_veg",
    "furniture": "furniture",
    "家具": "furniture",
    "home_item": "home_item",
    "家居用品": "home_item",
    "glass_material": "glass_material",
    "玻璃": "glass_material",
    "glowing": "glowing",
    "发光": "glowing",
}

LABEL_ALIASES: Dict[str, str] = {
    "aircraft": "airplane",
    "plane": "airplane",
    "airplane": "airplane",
    "飞机": "airplane",
    "战斗机": "airplane",
    "战机": "airplane",
    "客机": "airplane",
    "喷气式飞机": "airplane",
    "bee": "bee",
    "蜜蜂": "bee",
    "bumblebee": "bee",
    "basket": "basket",
    "篮子": "basket",
    "bed": "bed",
    "床": "bed",
    "bottle": "bottle",
    "瓶子": "bottle",
    "water bottle": "bottle",
    "juice": "juice",
    "果汁": "juice",
    "orange juice": "juice",
    "milk": "milk",
    "牛奶": "milk",
    "water": "water",
    "水": "water",
    "coffee": "coffee",
    "咖啡": "coffee",
    "tea": "tea",
    "茶": "tea",
    "soup": "soup",
    "汤": "soup",
    "drink": "drink",
    "饮料": "drink",
    "beverage": "drink",
    "汽水": "drink",
    "可乐": "drink",
    "burger": "burger",
    "汉堡": "burger",
    "camel": "camel",
    "骆驼": "camel",
    "candle": "candle",
    "蜡烛": "candle",
    "chair": "chair",
    "椅子": "chair",
    "clownfish": "clownfish",
    "小丑鱼": "clownfish",
    "cup": "cup",
    "杯子": "cup",
    "dessert": "dessert",
    "甜点": "dessert",
    "elephant": "elephant",
    "大象": "elephant",
    "fish": "fish",
    "鱼": "fish",
    "goldfish": "goldfish",
    "金鱼": "goldfish",
    "glasses": "glasses",
    "眼镜": "glasses",
    "guitar": "guitar",
    "吉他": "guitar",
    "jar": "jar",
    "罐子": "jar",
    "mushroom": "mushroom",
    "蘑菇": "mushroom",
    "owl": "owl",
    "猫头鹰": "owl",
    "panda": "panda",
    "熊猫": "panda",
    "peacock": "peacock",
    "孔雀": "peacock",
    "pear": "pear",
    "梨": "pear",
    "penguin": "penguin",
    "企鹅": "penguin",
    "pig": "pig",
    "猪": "pig",
    "pineapple": "pineapple",
    "菠萝": "pineapple",
    "rabbit": "rabbit",
    "兔子": "rabbit",
    "rooster": "rooster",
    "公鸡": "rooster",
    "strawberry": "strawberry",
    "草莓": "strawberry",
    "tomato": "tomato",
    "番茄": "tomato",
    "carrot": "carrot",
    "胡萝卜": "carrot",
    "萝卜": "carrot",
    "辣椒": "pepper",
    "红辣椒": "pepper",
    "青椒": "pepper",
    "椒": "pepper",
    "pepper": "pepper",
    "chili": "pepper",
    "chili pepper": "pepper",
}

LABEL_TAGS: Dict[str, set[str]] = {
    "airplane": {"object", "manmade", "vehicle", "non_container", "non_edible", "can_fly", "non_living", "non_aquatic", "non_walking", "non_sittable"},
    "basket": {"object", "manmade", "container", "non_edible", "non_sittable"},
    "bed": {"object", "manmade", "non_container", "non_edible", "has_legs", "sit_able"},
    "bee": {"animal", "living", "non_aquatic", "can_fly", "non_walking", "insect", "egg_laying"},
    "bottle": {"object", "manmade", "container", "non_edible", "daily_item", "non_sittable"},
    "juice": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "milk": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "water": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "coffee": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "tea": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "soup": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "drink": {"food", "edible", "ready_to_eat", "liquid", "drink", "non_animal"},
    "burger": {"food", "edible", "manmade", "non_animal"},
    "camel": {"animal", "living", "non_aquatic", "has_legs", "mammal"},
    "candle": {"object", "manmade", "non_container", "non_edible", "daily_item", "non_sittable"},
    "chair": {"object", "manmade", "non_container", "non_edible", "has_legs", "daily_item", "sit_able", "furniture", "home_item"},
    "clownfish": {"animal", "living", "aquatic", "non_walking", "egg_laying"},
    "cup": {"object", "manmade", "container", "non_edible", "daily_item", "non_sittable"},
    "carrot": {"food", "edible", "natural", "ready_to_eat", "non_animal", "plant"},
    "dessert": {"food", "edible", "manmade", "ready_to_eat", "non_animal"},
    "elephant": {"animal", "living", "non_aquatic", "has_legs", "mammal"},
    "fish": {"animal", "living", "aquatic", "non_walking", "egg_laying"},
    "glasses": {"object", "manmade", "non_container", "non_edible", "daily_item", "non_sittable", "glass_material"},
    "goldfish": {"animal", "living", "aquatic", "non_walking", "egg_laying"},
    "guitar": {"object", "manmade", "non_container", "non_edible", "non_sittable"},
    "jar": {"object", "manmade", "container", "non_edible", "daily_item", "non_sittable"},
    "mushroom": {"food", "edible", "natural", "non_animal"},
    "owl": {"animal", "living", "non_aquatic", "can_fly", "bird", "egg_laying"},
    "panda": {"animal", "living", "non_aquatic", "has_legs", "blackwhite", "mammal"},
    "peacock": {"animal", "living", "non_aquatic", "has_legs", "bird", "egg_laying"},
    "pear": {"food", "edible", "natural", "ready_to_eat", "non_animal"},
    "penguin": {"animal", "living", "non_aquatic", "has_legs", "blackwhite", "bird", "egg_laying"},
    "pig": {"animal", "living", "non_aquatic", "has_legs", "mammal"},
    "pineapple": {"food", "edible", "natural", "ready_to_eat", "non_animal"},
    "rabbit": {"animal", "living", "non_aquatic", "has_legs", "mammal"},
    "rooster": {"animal", "living", "non_aquatic", "has_legs", "bird", "egg_laying"},
    "strawberry": {"food", "edible", "natural", "ready_to_eat", "non_animal", "plant"},
    "tomato": {"food", "edible", "natural", "ready_to_eat", "non_animal", "fruit_veg", "plant"},
    "pepper": {"food", "edible", "natural", "ready_to_eat", "non_animal", "spicy", "plant", "fruit_veg"},
}


STATIC_TEMPLATE_TILE_SPECS = [
    ("bee", ROOT / "run-logs" / "tmp-inspect" / "current_manual_captcha.png", 1),
    ("bee", ROOT / "run-logs" / "tmp-inspect" / "current_manual_captcha.png", 2),
    ("owl", ROOT / "run-logs" / "tmp-inspect" / "current_manual_captcha.png", 3),
    ("bee", ROOT / "run-logs" / "tmp-inspect" / "current_manual_captcha.png", 4),
    ("airplane", ROOT / "run-logs" / "tmp-inspect" / "current_manual_captcha.png", 5),
    ("airplane", ROOT / "run-logs" / "tmp-inspect" / "current_manual_captcha.png", 6),
    ("chair", ROOT / "run-logs" / "tmp-inspect" / "ocr_probe_captcha.png", 1),
    ("chair", ROOT / "run-logs" / "tmp-inspect" / "ocr_probe_captcha.png", 2),
    ("strawberry", ROOT / "run-logs" / "tmp-inspect" / "ocr_probe_captcha.png", 3),
    ("bottle", ROOT / "run-logs" / "tmp-inspect" / "ocr_probe_captcha.png", 4),
    ("chair", ROOT / "run-logs" / "tmp-inspect" / "ocr_probe_captcha.png", 5),
    ("chair", ROOT / "run-logs" / "tmp-inspect" / "ocr_probe_captcha.png", 6),
]


def _normalize_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(payload or {})
    screen = dict(normalized.get("screen") or {})

    if not screen.get("screenshot_path"):
        screen["screenshot_path"] = (
            normalized.get("screenshot_path")
            or os.environ.get("XHS_CAPTCHA_SCREENSHOT")
            or ""
        )

    hierarchy_xml = screen.get("hierarchy_xml") or normalized.get("hierarchy_xml") or ""
    if not hierarchy_xml:
        hierarchy_path = (
            normalized.get("hierarchy_path")
            or screen.get("hierarchy_path")
            or os.environ.get("XHS_CAPTCHA_HIERARCHY")
            or ""
        )
        if hierarchy_path:
            hierarchy_candidate = Path(str(hierarchy_path)).expanduser()
            if hierarchy_candidate.exists():
                hierarchy_xml = hierarchy_candidate.read_text(encoding="utf-8", errors="ignore")
            elif "<hierarchy" in str(hierarchy_path):
                hierarchy_xml = str(hierarchy_path)
    screen["hierarchy_xml"] = hierarchy_xml
    normalized["screen"] = screen

    env_context = os.environ.get("XHS_CAPTCHA_CONTEXT_JSON")
    if not payload and env_context:
        try:
            env_payload = json.loads(env_context)
            return _normalize_payload(env_payload)
        except Exception:
            pass
    return normalized


def _read_payload() -> Dict[str, Any]:
    raw = sys.stdin.read()
    if raw.strip():
        return _normalize_payload(json.loads(raw))
    env_context = os.environ.get("XHS_CAPTCHA_CONTEXT_JSON")
    if env_context:
        try:
            return _normalize_payload(json.loads(env_context))
        except Exception:
            pass
    return _normalize_payload({})


def _parse_bounds(text: str) -> Optional[Bounds]:
    match = re.search(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", str(text or ""))
    if not match:
        return None
    return Bounds(*(int(item) for item in match.groups()))


def _iter_node_dicts_from_xml(xml_text: str) -> Iterable[Dict[str, str]]:
    for node in re.finditer(r"<node([^>]+)/?>", xml_text or ""):
        attrs = node.group(1)
        item: Dict[str, str] = {}
        for key in ("text", "content-desc", "bounds", "class", "package", "resource-id"):
            match = re.search(rf'{re.escape(key)}="([^"]*)"', attrs)
            if match:
                item[key] = match.group(1)
        yield item


def _extract_text_nodes(xml_text: str) -> List[TextNode]:
    nodes: List[TextNode] = []
    for item in _iter_node_dicts_from_xml(xml_text):
        bounds = _parse_bounds(item.get("bounds") or "")
        package = str(item.get("package") or "").strip()
        for key in ("text", "content-desc"):
            value = str(item.get(key) or "").strip()
            if value:
                nodes.append(TextNode(value=value, bounds=bounds, source=key, package=package))
    return nodes


def _normalize_prompt_text(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]", "", str(text or "").strip().lower())


def _looks_like_noise_text(value: str, package: str = "") -> bool:
    text = str(value or "").strip()
    if not text:
        return True
    if package.startswith("com.android.systemui") or package.startswith("com.android.launcher"):
        return True
    if text in IGNORE_TEXTS:
        return True
    if text in {"手机号登录", "其他登录方式", "验证并登录", "获取验证码", "登录", "小红书", "PP助手", "图库"}:
        return True
    if len(text) <= 1:
        return True
    if "图片" in text:
        return True
    if re.fullmatch(r"\d{1,2}:\d{2}", text):
        return True
    if re.fullmatch(r"[\+\d\s\-]{5,}", text):
        return True
    if any(marker in text for marker in ("通知", "信号", "充电", "电池电量", "百分之", "运营商", "时间", "未注册的手机号登录成功后将自动注册", "登录成功后将自动注册")):
        return True
    return False


def _looks_like_prompt_text(value: str) -> bool:
    text = str(value or "").strip()
    if len(text) < 3 or len(text) > 20:
        return False
    return any(marker in text for marker in PROMPT_HINTS)


def _extract_tile_bounds(xml_text: str) -> Dict[int, Bounds]:
    result: Dict[int, Bounds] = {}
    for item in _iter_node_dicts_from_xml(xml_text):
        desc = str(item.get("content-desc") or "")
        match = re.fullmatch(r"图片(\d+)", desc)
        if not match:
            continue
        bounds = _parse_bounds(item.get("bounds") or "")
        if bounds:
            result[int(match.group(1))] = bounds
    return result


def _extract_verify_bounds(xml_text: str) -> Optional[Bounds]:
    for item in _iter_node_dicts_from_xml(xml_text):
        desc = str(item.get("content-desc") or "").strip()
        text = str(item.get("text") or "").strip()
        if desc == "验证" or text == "验证":
            return _parse_bounds(item.get("bounds") or "")
    return None


def _looks_like_challenge_screen(xml_text: str) -> bool:
    if not xml_text or "<hierarchy" not in xml_text:
        return False
    tile_bounds = _extract_tile_bounds(xml_text)
    verify_bounds = _extract_verify_bounds(xml_text)
    marker_hits = 0
    if len(tile_bounds) >= 6:
        marker_hits += 1
    if verify_bounds:
        marker_hits += 1
    if "选择最符合描述的2张图片" in xml_text:
        marker_hits += 1
    if "安全验证" in xml_text:
        marker_hits += 1
    if "反馈" in xml_text:
        marker_hits += 1
    if "换一换" in xml_text:
        marker_hits += 1
    return marker_hits >= 2


@lru_cache(maxsize=1)
def _rapid_ocr() -> Any:
    if RapidOCR is None:
        return None
    try:
        return RapidOCR()
    except Exception:
        return None


def _load_image(path: str) -> np.ndarray:
    _require_cv_runtime()
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f"无法读取截图: {path}")
    return image


def _default_reference_bounds() -> Tuple[Dict[int, Bounds], Bounds]:
    tile_bounds = {
        1: Bounds(45, 564, 356, 875),
        2: Bounds(384, 564, 696, 875),
        3: Bounds(724, 564, 1035, 875),
        4: Bounds(45, 920, 356, 1231),
        5: Bounds(384, 920, 696, 1231),
        6: Bounds(724, 920, 1035, 1231),
    }
    verify_bounds = Bounds(90, 2115, 990, 2250)
    return tile_bounds, verify_bounds


def _scale_bounds(bounds: Bounds, image_shape: Tuple[int, int]) -> Bounds:
    height, width = image_shape[:2]
    x_scale = width / REFERENCE_SCREEN_SIZE[0]
    y_scale = height / REFERENCE_SCREEN_SIZE[1]
    return Bounds(
        int(round(bounds.left * x_scale)),
        int(round(bounds.top * y_scale)),
        int(round(bounds.right * x_scale)),
        int(round(bounds.bottom * y_scale)),
    )


def _crop(image: np.ndarray, bounds: Bounds) -> np.ndarray:
    h, w = image.shape[:2]
    left = max(0, min(bounds.left, w - 1))
    top = max(0, min(bounds.top, h - 1))
    right = max(left + 1, min(bounds.right, w))
    bottom = max(top + 1, min(bounds.bottom, h))
    return image[top:bottom, left:right].copy()


def _extract_prompt(xml_text: str) -> Optional[str]:
    if not _looks_like_challenge_screen(xml_text):
        return None
    text_nodes = _extract_text_nodes(xml_text)
    tile_bounds = _extract_tile_bounds(xml_text)
    first_tile_top = min((bounds.top for bounds in tile_bounds.values()), default=900)

    instruction_bounds = None
    for node in text_nodes:
        if "选择最符合描述的2张图片" in node.value and node.bounds:
            instruction_bounds = node.bounds
            break

    seen: set[str] = set()
    candidates: List[TextNode] = []
    for node in text_nodes:
        value = node.value.strip()
        normalized = _normalize_prompt_text(value)
        if not normalized or normalized in seen:
            continue
        if _looks_like_noise_text(value, node.package):
            continue
        bounds = node.bounds
        if bounds:
            if bounds.top < 80:
                continue
            if instruction_bounds and bounds.top < instruction_bounds.bottom - 10:
                continue
            if bounds.bottom > first_tile_top + 30:
                continue
        seen.add(normalized)
        candidates.append(node)

    def sort_key(node: TextNode) -> Tuple[int, int, int, int]:
        bounds = node.bounds or Bounds(0, 0, 0, 0)
        priority = 3
        if _looks_like_prompt_text(node.value):
            priority = 0
        if _parse_prompt_constraints(node.value):
            priority = -1
        if instruction_bounds and bounds.top >= instruction_bounds.bottom - 10:
            priority -= 1
        height = max(0, bounds.bottom - bounds.top)
        return (priority, bounds.top, -height, -len(node.value))

    ordered = sorted(candidates, key=sort_key)
    for node in ordered:
        if _parse_prompt_constraints(node.value) or _looks_like_prompt_text(node.value):
            return node.value
    return None


def _extract_prompt_from_ocr(screenshot_path: str, tile_bounds: Dict[int, Bounds]) -> Optional[str]:
    texts = _ocr_top_region_texts(screenshot_path, tile_bounds)
    for candidate in texts:
        if _looks_like_noise_text(candidate):
            continue
        if _parse_prompt_constraints(candidate) or _looks_like_prompt_text(candidate):
            return candidate
    return None


def _extract_loading_markers(xml_text: str = "", texts: Optional[Sequence[str]] = None) -> List[str]:
    hits: List[str] = []
    xml_value = str(xml_text or "").strip()
    for marker in ("题库加载中", "题库更新中", "题库更新", "加载中", "正在加载", "请稍等"):
        if marker in xml_value and marker not in hits:
            hits.append(marker)
    for item in texts or []:
        text = str(item or "").strip()
        if not text:
            continue
        if any(marker in text for marker in ("题库加载中", "题库更新中", "题库更新", "加载中", "正在加载", "请稍等")) and text not in hits:
            hits.append(text)
    return hits


def _text_has_loading_marker(value: Any) -> bool:
    text = str(value or "").strip()
    return any(marker in text for marker in ("题库加载中", "题库更新中", "题库更新", "加载中", "正在加载", "请稍等"))


def _visible_grid_ready(
    *,
    challenge_detected: bool,
    tile_bounds: Dict[int, Bounds],
    verify_bounds: Optional[Bounds],
    prompt: Optional[str] = None,
) -> bool:
    """图片宫格已经可见时，不要被残留的 loading 文案卡死。"""
    if not (challenge_detected and len(tile_bounds) >= 4 and bool(verify_bounds)):
        return False
    if prompt is None:
        return True
    return bool(str(prompt or "").strip()) and not _text_has_loading_marker(prompt)


@lru_cache(maxsize=16)
def _ocr_top_region_texts_cached(screenshot_path: str, mtime_ns: int, first_tile_top_hint: int) -> Tuple[str, ...]:
    engine = _rapid_ocr()
    screenshot_file = Path(str(screenshot_path or "")).expanduser()
    if engine is None or not screenshot_file.exists():
        return ()
    try:
        image = _load_image(str(screenshot_file))
    except Exception:
        return ()

    height = int(image.shape[0] or 0)
    if height <= 0:
        return ()
    crop_bottom = first_tile_top_hint if 120 < int(first_tile_top_hint or 0) < height else int(height * 0.48)
    crop_bottom = max(120, min(crop_bottom, height))
    top_crop = image[60:crop_bottom, :].copy()
    if top_crop.size == 0:
        return ()
    try:
        result, _ = engine(top_crop)
    except Exception:
        return ()
    texts = [str(item[1]).strip() for item in (result or []) if len(item) > 1 and str(item[1]).strip()]
    return tuple(texts)


def _ocr_top_region_texts(screenshot_path: str, tile_bounds: Dict[int, Bounds]) -> List[str]:
    screenshot_file = Path(str(screenshot_path or "")).expanduser()
    if not screenshot_file.exists():
        return []
    first_tile_top_hint = min((bounds.top for bounds in tile_bounds.values()), default=0)
    return list(
        _ocr_top_region_texts_cached(
            str(screenshot_file),
            screenshot_file.stat().st_mtime_ns,
            int(first_tile_top_hint or 0),
        )
    )


def _detect_loading_texts(
    screenshot_path: str,
    xml_text: str = "",
    *,
    tile_bounds: Optional[Dict[int, Bounds]] = None,
    allow_ocr: bool = False,
) -> List[str]:
    hits = _extract_loading_markers(xml_text)
    if hits or not allow_ocr:
        return hits
    texts = _ocr_top_region_texts(screenshot_path, tile_bounds or {})
    return _extract_loading_markers(xml_text, texts)


def _normalize_crop(image: np.ndarray) -> np.ndarray:
    _require_cv_runtime()
    return cv2.resize(image, (96, 96), interpolation=cv2.INTER_AREA)


def _gray_vec(image: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)
    vec = gray.astype(np.float32).reshape(-1)
    norm = np.linalg.norm(vec)
    return vec / norm if norm > 0 else vec


def _edge_vec(image: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(gray, 60, 140)
    edges = cv2.resize(edges, (32, 32), interpolation=cv2.INTER_AREA)
    vec = edges.astype(np.float32).reshape(-1)
    norm = np.linalg.norm(vec)
    return vec / norm if norm > 0 else vec


def _color_hist(image: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [8, 8, 8], [0, 180, 0, 256, 0, 256])
    hist = cv2.normalize(hist, hist).flatten().astype(np.float32)
    return hist


def _avg_hash_bits(image: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
    mean = gray.mean()
    return (gray > mean).astype(np.uint8).reshape(-1)


def _feature_pack(image: np.ndarray) -> Dict[str, Any]:
    normalized = _normalize_crop(image)
    return {
        "gray": _gray_vec(normalized),
        "edge": _edge_vec(normalized),
        "hist": _color_hist(normalized),
        "hash": _avg_hash_bits(normalized),
    }


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    if a.size == 0 or b.size == 0:
        return 0.0
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def _hist_score(a: np.ndarray, b: np.ndarray) -> float:
    score = cv2.compareHist(a.astype(np.float32), b.astype(np.float32), cv2.HISTCMP_CORREL)
    return float((score + 1.0) / 2.0)


def _hash_score(a: np.ndarray, b: np.ndarray) -> float:
    if a.size == 0 or b.size == 0:
        return 0.0
    distance = np.count_nonzero(a != b)
    return 1.0 - (distance / float(len(a)))


def _feature_similarity(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    return (
        0.30 * _cosine(a["gray"], b["gray"])
        + 0.25 * _cosine(a["edge"], b["edge"])
        + 0.25 * _hist_score(a["hist"], b["hist"])
        + 0.20 * _hash_score(a["hash"], b["hash"])
    )


def _static_template_library() -> List[Dict[str, Any]]:
    signature: List[Tuple[str, str, int, int, int]] = []
    for label, image_path, tile_index in STATIC_TEMPLATE_TILE_SPECS:
        if image_path.exists():
            stat = image_path.stat()
            signature.append((label, str(image_path), tile_index, int(stat.st_mtime_ns), int(stat.st_size)))
        else:
            signature.append((label, str(image_path), tile_index, 0, 0))
    try:
        if STATIC_TEMPLATE_CACHE_PATH.exists():
            cached = pickle.loads(STATIC_TEMPLATE_CACHE_PATH.read_bytes())
            if (
                isinstance(cached, dict)
                and cached.get("signature") == signature
                and isinstance(cached.get("entries"), list)
            ):
                return list(cached.get("entries") or [])
    except Exception:
        pass

    tile_bounds_ref, _ = _default_reference_bounds()
    templates: List[Dict[str, Any]] = []
    for label, image_path, tile_index in STATIC_TEMPLATE_TILE_SPECS:
        if not image_path.exists():
            continue
        image = _load_image(str(image_path))
        bounds = _scale_bounds(tile_bounds_ref[tile_index], image.shape)
        crop = _crop(image, bounds)
        templates.append(
            {
                "label": label,
                "image_path": str(image_path),
                "tile_index": tile_index,
                "tags": sorted(LABEL_TAGS.get(label, set())),
                "features": _feature_pack(crop),
            }
        )
    try:
        STATIC_TEMPLATE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATIC_TEMPLATE_CACHE_PATH.write_bytes(pickle.dumps({"signature": signature, "entries": templates}))
    except Exception:
        pass
    return templates


@lru_cache(maxsize=4)
def _load_template_bank_cached(mtime_ns: int) -> Dict[str, Any]:
    if not DYNAMIC_TEMPLATE_BANK_PATH.exists():
        return {"entries": [], "label_tags": {}}
    try:
        payload = pickle.loads(DYNAMIC_TEMPLATE_BANK_PATH.read_bytes())
        if not isinstance(payload, dict):
            return {"entries": [], "label_tags": {}}
        payload.setdefault("entries", [])
        payload.setdefault("label_tags", {})
        return payload
    except Exception:
        return {"entries": [], "label_tags": {}}


def _template_bank() -> Dict[str, Any]:
    mtime = DYNAMIC_TEMPLATE_BANK_PATH.stat().st_mtime_ns if DYNAMIC_TEMPLATE_BANK_PATH.exists() else 0
    payload = _load_template_bank_cached(mtime)
    normalized, changed = _normalize_template_bank_payload(payload)
    if changed:
        try:
            _write_template_bank(normalized)
        except Exception:
            pass
    return normalized


def _write_template_bank(bank: Dict[str, Any]) -> None:
    DYNAMIC_TEMPLATE_BANK_PATH.parent.mkdir(parents=True, exist_ok=True)
    DYNAMIC_TEMPLATE_BANK_PATH.write_bytes(pickle.dumps(bank))
    _load_template_bank_cached.cache_clear()


def _all_label_tags() -> Dict[str, set[str]]:
    merged = {label: set(tags) for label, tags in LABEL_TAGS.items()}
    bank = _template_bank()
    for raw_label, raw_tags in (bank.get("label_tags") or {}).items():
        label = _canonicalize_label(raw_label)
        if not label:
            continue
        merged.setdefault(label, set()).update(_normalize_tags(raw_tags) | _infer_label_tags(raw_label))
    for entry in bank.get("entries") or []:
        label = _canonicalize_label((entry or {}).get("label"))
        if not label:
            continue
        merged.setdefault(label, set()).update(
            _normalize_tags((entry or {}).get("tags") or []) | _infer_label_tags((entry or {}).get("label"))
        )
    return merged


def _template_library() -> List[Dict[str, Any]]:
    bank = _template_bank()
    entries: List[Dict[str, Any]] = list(_static_template_library())
    for item in bank.get("entries") or []:
        entry = dict(item)
        raw_label = entry.get("label")
        label = _canonicalize_label(raw_label)
        if not label:
            continue
        entry["label"] = label
        entry["tags"] = sorted(_normalize_tags(entry.get("tags") or []) | _infer_label_tags(raw_label))
        entries.append(entry)
    return entries


def _canonicalize_label(label: Any) -> Optional[str]:
    raw = str(label or "").strip().lower()
    if not raw:
        return None
    cleaned = re.sub(r"\s+", " ", raw)
    direct = LABEL_ALIASES.get(cleaned, LABEL_ALIASES.get(cleaned.replace(" ", "_")))
    if direct:
        return direct
    for alias, canonical in sorted(LABEL_ALIASES.items(), key=lambda item: len(item[0]), reverse=True):
        if alias and (alias in cleaned or cleaned in alias):
            return canonical
    fallback = cleaned.replace(" ", "_")
    return fallback if fallback else None


def _normalize_tags(tags: Any) -> set[str]:
    values: List[str] = []
    if isinstance(tags, str):
        values = [item for item in re.split(r"[,;/|、\s]+", tags) if item]
    elif isinstance(tags, (list, tuple, set)):
        for item in tags:
            if item is None:
                continue
            values.extend(re.split(r"[,;/|、\s]+", str(item)))
    normalized: set[str] = set()
    for item in values:
        key = str(item).strip().lower()
        if not key:
            continue
        normalized.add(TAG_ALIASES.get(key, key))
    return normalized


def _infer_label_tags(label: Any) -> set[str]:
    canonical = _canonicalize_label(label)
    if canonical in LABEL_TAGS:
        return set(LABEL_TAGS[canonical])
    raw = str(label or "").strip().lower()
    if any(marker in raw for marker in ("飞机", "战斗机", "战机", "客机")):
        return set(LABEL_TAGS.get("airplane", set()))
    if any(marker in raw for marker in ("辣椒", "椒")):
        return set(LABEL_TAGS.get("pepper", set()))
    if any(marker in raw for marker in ("胡萝卜", "萝卜")):
        return set(LABEL_TAGS.get("carrot", set()))
    if any(marker in raw for marker in ("南瓜", "pumpkin")):
        return {"food", "edible", "natural", "ready_to_eat", "non_animal", "plant", "fruit_veg", "orange"}
    if any(marker in raw for marker in ("洋葱", "onion")):
        return {"food", "edible", "natural", "ready_to_eat", "non_animal", "plant", "fruit_veg"}
    if any(marker in raw for marker in ("办公椅", "扶手椅", "椅")):
        return set(LABEL_TAGS.get("chair", set()))
    if any(marker in raw for marker in ("床", "bed")):
        return set(LABEL_TAGS.get("bed", set()))
    if any(marker in raw for marker in ("台灯", "路灯", "灯")):
        return {"object", "manmade", "daily_item", "non_edible", "non_sittable", "glowing", "home_item"}
    if any(marker in raw for marker in ("蜡烛", "candle")):
        return set(LABEL_TAGS.get("candle", set())) | {"glowing", "home_item"}
    if any(marker in raw for marker in ("奖杯", "杯", "玻璃")):
        return {"object", "manmade", "container", "non_edible", "daily_item", "non_sittable", "glass_material"}
    return set()


def _normalize_template_bank_payload(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    bank = dict(payload or {})
    changed = False

    normalized_label_tags: Dict[str, List[str]] = {}
    for raw_label, raw_tags in (bank.get("label_tags") or {}).items():
        label = _canonicalize_label(raw_label)
        if not label:
            changed = True
            continue
        merged_tags = _normalize_tags(raw_tags) | _infer_label_tags(raw_label)
        if not merged_tags and label in LABEL_TAGS:
            merged_tags = set(LABEL_TAGS[label])
        existing = set(normalized_label_tags.get(label) or [])
        merged = sorted(existing | merged_tags)
        normalized_label_tags[label] = merged
        if label != raw_label or merged != sorted(_normalize_tags(raw_tags)):
            changed = True

    normalized_entries: List[Dict[str, Any]] = []
    for raw_entry in bank.get("entries") or []:
        if not isinstance(raw_entry, dict):
            changed = True
            continue
        entry = dict(raw_entry)
        raw_label = entry.get("label")
        label = _canonicalize_label(raw_label)
        if not label:
            changed = True
            continue
        tags = _normalize_tags(entry.get("tags") or []) | _infer_label_tags(raw_label)
        if not tags and label in LABEL_TAGS:
            tags = set(LABEL_TAGS[label])
        if entry.get("label") != label or sorted(tags) != list(entry.get("tags") or []):
            changed = True
        entry["label"] = label
        entry["tags"] = sorted(tags)
        normalized_entries.append(entry)

    bank["entries"] = normalized_entries
    bank["label_tags"] = normalized_label_tags
    return bank, changed


def _record_dynamic_templates(image: np.ndarray, tile_bounds: Dict[int, Bounds], tiles: Sequence[Dict[str, Any]]) -> int:
    if not tiles:
        return 0
    bank = _template_bank()
    entries: List[Dict[str, Any]] = list(bank.get("entries") or [])
    label_tags: Dict[str, List[str]] = dict(bank.get("label_tags") or {})
    added = 0

    for tile in tiles:
        tile_index = int(tile.get("index") or tile.get("tile_index") or 0)
        if tile_index not in tile_bounds:
            continue
        label = _canonicalize_label(tile.get("label"))
        if not label:
            continue
        tags = _normalize_tags(tile.get("tags") or tile.get("attributes") or [])
        if not tags:
            tags = set(LABEL_TAGS.get(label, set()))
        crop = _crop(image, tile_bounds[tile_index])
        features = _feature_pack(crop)
        duplicate = False
        for existing in entries:
            if str(existing.get("label") or "") != label:
                continue
            try:
                if _feature_similarity(features, existing.get("features") or {}) >= 0.995:
                    duplicate = True
                    break
            except Exception:
                continue
        if not duplicate:
            entries.append(
                {
                    "label": label,
                    "tile_index": tile_index,
                    "tags": sorted(tags),
                    "features": features,
                    "image_path": "[dynamic]",
                }
            )
            added += 1
        if tags:
            existing_tags = set(label_tags.get(label) or [])
            merged_tags = sorted(existing_tags | tags)
            label_tags[label] = merged_tags

    if added or label_tags != bank.get("label_tags"):
        _write_template_bank({"entries": entries, "label_tags": label_tags})
    return added


SPECIAL_PROMPT_RULES: List[Tuple[Tuple[str, ...], Tuple[set[str], set[str]]]] = [
    (("橙色的蔬果", "橙色蔬果", "橙色的水果", "橙色水果", "橙色的蔬菜", "橙色蔬菜"), ({"fruit_veg", "orange"}, set())),
    (("家具或家居用品", "家具和家居用品", "家具", "家居用品"), ({"object"}, set())),
    (("玻璃做的东西", "玻璃制品", "玻璃材质"), ({"glass_material"}, set())),
    (("能发光的东西", "会发光的东西", "发光的东西"), ({"glowing"}, set())),
    (("不是动物的物品",), ({"object"}, {"animal"})),
    (("不是自然形成的物品",), ({"object"}, {"natural"})),
    (("不能吃的日常用品",), ({"daily_item", "non_edible"}, set())),
    (("不在水里游的动物", "非水生动物"), ({"animal"}, {"aquatic"})),
    (("不用走路的动物",), ({"animal", "non_walking"}, set())),
    (("不下蛋的动物",), ({"animal"}, {"egg_laying"})),
    (("不是容器的物品",), ({"object"}, {"container"})),
    (("不需要烹饪的食物",), ({"food", "ready_to_eat"}, set())),
    (("不是液体的食品", "不是液体的食物"), ({"food"}, {"liquid"})),
    (("有腿但不是动物",), ({"has_legs"}, {"animal"})),
    (("能飞但没有生命",), ({"can_fly"}, {"living"})),
    (("不是黑白色的动物",), ({"animal"}, {"blackwhite"})),
    (("不是可以坐的物品",), (set(), {"sit_able"})),
    (("不是鸟类的动物",), ({"animal"}, {"bird"})),
    (("不是辛辣的食物",), ({"food"}, {"spicy"})),
]


def _parse_prompt_constraints(prompt: str) -> Optional[PromptConstraints]:
    raw = str(prompt or "").strip()
    normalized = _normalize_prompt_text(raw)
    if not normalized:
        return None

    for keywords, (required, forbidden) in SPECIAL_PROMPT_RULES:
        if any(_normalize_prompt_text(keyword) in normalized for keyword in keywords):
            return PromptConstraints(raw_prompt=raw, required=set(required), forbidden=set(forbidden))

    required: set[str] = set()
    forbidden: set[str] = set()

    if "日常用品" in raw:
        required.add("daily_item")
        required.add("object")
    elif "物品" in raw or "用品" in raw:
        required.add("object")

    if "食物" in raw:
        required.add("food")
    if "动物" in raw:
        required.add("animal")
    if "蔬果" in raw or "水果" in raw or "蔬菜" in raw:
        required.add("fruit_veg")
    if "橙色" in raw:
        required.add("orange")
    if "家具" in raw:
        required.add("object")
        required.add("furniture")
    if "家居用品" in raw:
        required.add("object")
        required.add("home_item")
    if "玻璃" in raw:
        required.add("glass_material")
    if "发光" in raw:
        required.add("glowing")

    phrase_rules: List[Tuple[Tuple[str, ...], str, str]] = [
        (("鸟类",), "bird", "normal"),
        (("黑白", "黑白色"), "blackwhite", "normal"),
        (("容器",), "container", "normal"),
        (("有腿",), "has_legs", "normal"),
        (("能飞",), "can_fly", "normal"),
        (("液体",), "liquid", "normal"),
        (("下蛋", "会下蛋"), "egg_laying", "normal"),
        (("水生", "水里游"), "aquatic", "normal"),
        (("有生命",), "living", "normal"),
        (("自然形成",), "natural", "normal"),
        (("辛辣",), "spicy", "normal"),
        (("可以坐",), "sit_able", "normal"),
    ]

    for keywords, tag, _mode in phrase_rules:
        if not any(keyword in raw for keyword in keywords):
            continue
        negative = any(pattern in raw for pattern in (f"不是{keywords[0]}", f"没有{keywords[0]}", f"非{keywords[0]}"))
        if tag == "aquatic" and ("不在水里游" in raw or "非水生" in raw):
            negative = True
        if tag == "living" and ("没有生命" in raw or "无生命" in raw):
            negative = True
        if tag == "liquid" and ("不是液体" in raw or "非液体" in raw):
            negative = True
        if tag == "egg_laying" and ("不下蛋" in raw or "不是下蛋" in raw):
            negative = True
        if tag == "sit_able" and "不是可以坐" in raw:
            negative = True
        if tag == "spicy" and "不是辛辣" in raw:
            negative = True
        if negative:
            forbidden.add(tag)
        else:
            required.add(tag)

    if "不能吃" in raw or "不可吃" in raw:
        required.add("non_edible")
    if "不需要烹饪" in raw:
        required.add("ready_to_eat")
    if "不用走路" in raw:
        required.add("non_walking")

    if not required and not forbidden:
        return None
    return PromptConstraints(raw_prompt=raw, required=required, forbidden=forbidden)


def _constraints_match(label: str, constraints: PromptConstraints) -> bool:
    all_tags = _all_label_tags()
    tags = all_tags.get(label, set())
    if not constraints.required.issubset(tags):
        return False
    if constraints.forbidden & tags:
        return False
    return True


def _score_tiles(image: np.ndarray, tile_bounds: Dict[int, Bounds]) -> List[Dict[str, Any]]:
    templates = _template_library()
    scored_tiles: List[Dict[str, Any]] = []
    for tile_index in range(1, 7):
        bounds = tile_bounds.get(tile_index)
        if not bounds:
            continue
        crop = _crop(image, bounds)
        features = _feature_pack(crop)
        label_scores: Dict[str, float] = {}
        best_template = None
        best_score = -1.0
        for template in templates:
            score = _feature_similarity(features, template["features"])
            label = str(template["label"])
            if score > label_scores.get(label, -1.0):
                label_scores[label] = score
            if score > best_score:
                best_score = score
                best_template = template
        top_labels = sorted(label_scores.items(), key=lambda item: item[1], reverse=True)[:5]
        scored_tiles.append(
            {
                "tile_index": tile_index,
                "bounds": bounds,
                "label_scores": label_scores,
                "best_label": best_template["label"] if best_template else None,
                "best_score": best_score,
                "top_labels": top_labels,
                "template_source": (
                    {
                        "image_path": best_template["image_path"],
                        "tile_index": best_template["tile_index"],
                    }
                    if best_template
                    else None
                ),
            }
        )
    return scored_tiles


def _pick_tiles(prompt: str, scored_tiles: List[Dict[str, Any]]) -> Tuple[Optional[PromptConstraints], List[Dict[str, Any]], float, List[Dict[str, Any]]]:
    constraints = _parse_prompt_constraints(prompt)
    if not constraints:
        return None, [], 0.0, []

    enriched: List[Dict[str, Any]] = []
    for item in scored_tiles:
        selector_candidates = [
            (label, score)
            for label, score in item["label_scores"].items()
            if _constraints_match(label, constraints)
        ]
        selector_candidates.sort(key=lambda pair: pair[1], reverse=True)
        best_selector_label = selector_candidates[0][0] if selector_candidates else None
        best_selector_score = selector_candidates[0][1] if selector_candidates else 0.0
        enriched.append(
            {
                **item,
                "selector": constraints.to_selector(),
                "selector_label": best_selector_label,
                "selector_score": best_selector_score,
                "selector_candidates": selector_candidates[:3],
            }
        )

    ranked = sorted(
        enriched,
        key=lambda item: (item.get("selector_score", 0.0), item.get("best_score", 0.0)),
        reverse=True,
    )
    selected = [item for item in ranked if item.get("selector_score", 0.0) > 0.0][:2]
    if len(selected) != 2:
        return constraints, [], 0.0, ranked

    third_score = ranked[2].get("selector_score", 0.0) if len(ranked) >= 3 else 0.0
    min_selected = min(item.get("selector_score", 0.0) for item in selected)
    margin = max(0.0, min_selected - third_score)
    confidence = max(0.0, min(1.0, 0.70 * min_selected + 3.0 * margin))
    return constraints, selected, confidence, ranked


def _build_actions(selected_tiles: List[Dict[str, Any]], verify_bounds: Bounds) -> List[Dict[str, Any]]:
    actions: List[Dict[str, Any]] = []
    for index, item in enumerate(selected_tiles):
        x, y = item["bounds"].center
        actions.append(
            {
                "type": "tap",
                "x": int(x),
                "y": int(y),
                "delay_ms": 180 if index == 0 else 220,
            }
        )
    verify_x, verify_y = verify_bounds.center
    actions.append(
        {
            "type": "tap",
            "x": int(verify_x),
            "y": int(verify_y),
            "delay_ms": 450,
        }
    )
    return actions


def _encode_png_b64(image: np.ndarray) -> str:
    if cv2 is None:
        fallback = _simple_png_b64_from_array(image)
        if fallback:
            return fallback
        _require_cv_runtime()
    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError("图片编码失败")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _build_tile_views(image: np.ndarray, tile_bounds: Dict[int, Bounds]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for tile_index in range(1, 7):
        bounds = tile_bounds.get(tile_index)
        if not bounds:
            continue
        items.append({"index": tile_index, "bounds": bounds, "image": _crop(image, bounds)})
    return items


def _build_contact_sheet(tile_views: Sequence[Dict[str, Any]]) -> np.ndarray:
    if cv2 is None:
        # 没有 OpenCV 时返回第一张 tile 的图像作为 AI contact_sheet 兜底；
        # 请求里仍包含完整 tiles，AI 服务可以正常识别。
        for tile in tile_views:
            image = tile.get("image")
            if image is not None:
                return image
        _require_cv_runtime()
    tile_w = 220
    tile_h = 220
    margin = 18
    header = 20
    sheet = np.full((header + margin * 3 + tile_h * 2, margin * 4 + tile_w * 3, 3), 255, dtype=np.uint8)
    for idx, tile in enumerate(tile_views):
        row = idx // 3
        col = idx % 3
        x = margin + col * (tile_w + margin)
        y = header + margin + row * (tile_h + margin)
        resized = cv2.resize(tile["image"], (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        sheet[y:y + tile_h, x:x + tile_w] = resized
        cv2.rectangle(sheet, (x, y), (x + tile_w, y + tile_h), (80, 80, 80), 2)
        cv2.putText(sheet, str(tile["index"]), (x + 10, y + 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2, cv2.LINE_AA)
    return sheet


@lru_cache(maxsize=4)
def _load_ai_cache_cached(mtime_ns: int) -> Dict[str, Any]:
    if not AI_RESULT_CACHE_PATH.exists():
        return {}
    try:
        payload = pickle.loads(AI_RESULT_CACHE_PATH.read_bytes())
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _ai_cache() -> Dict[str, Any]:
    mtime = AI_RESULT_CACHE_PATH.stat().st_mtime_ns if AI_RESULT_CACHE_PATH.exists() else 0
    return _load_ai_cache_cached(mtime)


def _write_ai_cache(cache: Dict[str, Any]) -> None:
    AI_RESULT_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    AI_RESULT_CACHE_PATH.write_bytes(pickle.dumps(cache))
    _load_ai_cache_cached.cache_clear()


class AICaptchaService:
    def __init__(self, *, timeout_seconds: float = AI_TIMEOUT_SECONDS):
        saved_settings = _load_saved_captcha_ai_settings()
        prefer_ai = should_prefer_ai()
        raw_url = _saved_or_env(saved_settings, "captcha_ai_url", "XHS_CAPTCHA_AI_URL")
        self.api_key = _saved_or_env(saved_settings, "captcha_ai_api_key", "XHS_CAPTCHA_AI_API_KEY")
        try:
            saved_timeout = saved_settings.get("captcha_ai_timeout_seconds")
            self.timeout_seconds = float(timeout_seconds or saved_timeout or AI_TIMEOUT_SECONDS)
        except Exception:
            self.timeout_seconds = timeout_seconds
        self.max_attempts = AI_REQUEST_ATTEMPTS
        self.retry_delay_seconds = AI_REQUEST_RETRY_DELAY_SECONDS
        self.upstream_base_url = _saved_or_env(saved_settings, "captcha_upstream_base_url", "XHS_CAPTCHA_UPSTREAM_BASE_URL")
        self.upstream_api_key = _saved_or_env(saved_settings, "captcha_upstream_api_key", "XHS_CAPTCHA_UPSTREAM_API_KEY")
        self.upstream_model = _saved_or_env(saved_settings, "captcha_upstream_model", "XHS_CAPTCHA_AI_OPENAI_MODEL")
        self.upstream_model_candidates = _saved_or_env(
            saved_settings,
            "captcha_upstream_model_candidates",
            "XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES",
        )
        self.upstream_attempts = _saved_or_env(saved_settings, "captcha_upstream_attempts", "XHS_CAPTCHA_AI_OPENAI_ATTEMPTS")
        if not raw_url and (
            prefer_ai
            or self.upstream_base_url
            or self.upstream_api_key
            or self.upstream_model
            or self.upstream_model_candidates
        ):
            raw_url = DEFAULT_LOCAL_CAPTCHA_AI_URL
        self.url = raw_url

    def is_configured(self) -> bool:
        return bool(self.url)

    def _cache_key(self, prompt: str, tile_views: Sequence[Dict[str, Any]]) -> str:
        digest = hashlib.sha1(_normalize_prompt_text(prompt).encode("utf-8"))
        for tile in tile_views:
            if cv2 is not None:
                ok, buf = cv2.imencode(".png", tile["image"])
                if ok:
                    digest.update(buf.tobytes())
                    continue
            fallback = _simple_png_b64_from_array(tile.get("image"))
            if fallback:
                digest.update(fallback.encode("ascii"))
        return digest.hexdigest()

    def _parse_indices(self, value: Any) -> List[int]:
        if isinstance(value, list):
            result = []
            for item in value:
                try:
                    result.append(int(item))
                except Exception:
                    continue
            return result
        if isinstance(value, str):
            return [int(item) for item in re.findall(r"\d+", value)]
        return []

    def _extract_json_candidate(self, text: str) -> Optional[Dict[str, Any]]:
        text = str(text or "").strip()
        if not text:
            return None
        try:
            payload = json.loads(text)
            return payload if isinstance(payload, dict) else None
        except Exception:
            pass
        for match in re.finditer(r"\{.*\}", text, flags=re.S):
            candidate = match.group(0)
            try:
                payload = json.loads(candidate)
                if isinstance(payload, dict):
                    return payload
            except Exception:
                continue
        return None

    def _normalize_response(self, data: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(data or {})
        if isinstance(payload.get("data"), dict):
            merged = dict(payload.get("data") or {})
            for key, value in payload.items():
                if key != "data":
                    merged.setdefault(key, value)
            payload = merged
        selected_indices = self._parse_indices(
            payload.get("selected_indices")
            or payload.get("indices")
            or payload.get("answer")
            or payload.get("result")
        )
        tiles = payload.get("tiles") or payload.get("tile_labels") or []
        confidence = payload.get("confidence")
        try:
            confidence = float(confidence) if confidence is not None else None
        except Exception:
            confidence = None
        return {
            "success": len(set(selected_indices)) == 2,
            "selected_indices": sorted({index for index in selected_indices if 1 <= index <= 6}),
            "tiles": tiles if isinstance(tiles, list) else [],
            "confidence": confidence,
            "raw": payload,
        }

    def solve(self, *, prompt: str, image: np.ndarray, tile_bounds: Dict[int, Bounds]) -> Dict[str, Any]:
        tile_views = _build_tile_views(image, tile_bounds)
        if len(tile_views) < 6:
            return {"success": False, "error": "验证码图片宫格未就绪"}

        use_cache = not any(
            str(value or "").strip()
            for value in (
                self.upstream_base_url,
                self.upstream_api_key,
                self.upstream_model,
                self.upstream_model_candidates,
                self.upstream_attempts,
            )
        )
        cache_key = self._cache_key(prompt, tile_views)
        cache = _ai_cache() if use_cache else {}
        cached = cache.get(cache_key)
        if use_cache and isinstance(cached, dict) and len(set(self._parse_indices(cached.get("selected_indices")))) == 2:
            cached_payload = dict(cached)
            cached_payload["provider"] = "ai_cache"
            cached_payload["success"] = True
            return cached_payload

        request_payload = {
            "task": "xhs_select_two_tiles",
            "prompt": prompt,
            "selected_count": 2,
            "tile_order": [tile["index"] for tile in tile_views],
            "known_labels": sorted(_all_label_tags().keys()),
            "allowed_tags": sorted(set(TAG_ALIASES.values()) | {tag for tags in _all_label_tags().values() for tag in tags}),
            "contact_sheet_b64": _encode_png_b64(_build_contact_sheet(tile_views)),
            "tiles": [
                {
                    "index": tile["index"],
                    "image_b64": _encode_png_b64(tile["image"]),
                }
                for tile in tile_views
            ],
            "output_contract": {
                "selected_indices": [1, 2],
                "tiles": [
                    {"index": 1, "label": "airplane", "tags": ["object", "can_fly", "non_living"]},
                ],
            },
            "notes": "只返回 JSON；selected_indices 必须是 1-6 中的两个不同数字；如果能识别每张图，请同时返回 tiles 数组。",
        }
        upstream_config = {
            "upstream_base_url": self.upstream_base_url,
            "upstream_api_key": self.upstream_api_key,
            "upstream_model": self.upstream_model,
            "upstream_model_candidates": self.upstream_model_candidates,
            "upstream_attempts": self.upstream_attempts,
            "captcha_ai_timeout_seconds": self.timeout_seconds,
        }
        upstream_config = {key: value for key, value in upstream_config.items() if str(value or "").strip()}
        if upstream_config:
            request_payload["upstream_config"] = upstream_config

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        last_error = "AI 服务未返回有效结果"
        for attempt in range(1, self.max_attempts + 1):
            # 这里请求的是本地 AI 服务；服务内部还会再请求上游模型。
            # 外层 HTTP 超时必须比“上游模型超时”略长，否则会出现：
            # 上游还在算图，jshook 先把本地服务判成 read timeout。
            request_timeout = self.timeout_seconds
            if "127.0.0.1" in self.url or "localhost" in self.url:
                request_timeout = self.timeout_seconds + 12.0
            try:
                response = requests.post(self.url, json=request_payload, headers=headers, timeout=request_timeout)
            except Exception as exc:
                last_error = f"AI 服务调用失败(第{attempt}/{self.max_attempts}次): {exc}"
                if attempt < self.max_attempts:
                    time.sleep(self.retry_delay_seconds)
                    continue
                return {"success": False, "error": last_error}

            try:
                data = response.json() if response.content else {}
            except Exception as exc:
                parsed = self._extract_json_candidate(response.text)
                if parsed:
                    data = parsed
                else:
                    body_preview = str(response.text or "").strip().replace("\n", " ")[:160]
                    last_error = (
                        f"AI 返回非 JSON(status={response.status_code}): {body_preview or exc}"
                    )
                    if attempt < self.max_attempts:
                        time.sleep(self.retry_delay_seconds)
                        continue
                    return {"success": False, "error": last_error}
            if not isinstance(data, dict):
                parsed = self._extract_json_candidate(response.text)
                if not parsed:
                    last_error = f"AI 返回非 JSON 结构(status={response.status_code})"
                    if attempt < self.max_attempts:
                        time.sleep(self.retry_delay_seconds)
                        continue
                    return {"success": False, "error": last_error}
                data = parsed

            normalized = self._normalize_response(data)
            if normalized.get("success"):
                if use_cache:
                    cache[cache_key] = {
                        "selected_indices": normalized.get("selected_indices") or [],
                        "tiles": normalized.get("tiles") or [],
                        "confidence": normalized.get("confidence"),
                    }
                    _write_ai_cache(cache)

                normalized["provider"] = "ai"
                return normalized

            service_error = str(data.get("error") or "").strip()
            last_error = service_error or f"AI 未返回两个有效宫格索引(status={response.status_code})"
            if attempt < self.max_attempts:
                time.sleep(self.retry_delay_seconds)
                continue
            return {"success": False, "error": last_error, "payload": normalized}
        return {"success": False, "error": last_error}


def ai_service_is_configured(timeout_seconds: float = AI_TIMEOUT_SECONDS) -> bool:
    return AICaptchaService(timeout_seconds=timeout_seconds).is_configured()


def _selector_memory_key(payload: Dict[str, Any], analysis: Optional[Dict[str, Any]]) -> str:
    prompt = str((analysis or {}).get("prompt") or "")
    screen = payload.get("screen") or {}
    screenshot_path = str(screen.get("screenshot_path") or "").strip()
    return f"{prompt}::{screenshot_path}"


def save_selector_memory(
    payload: Dict[str, Any],
    analysis: Optional[Dict[str, Any]] = None,
    solution: Optional[Dict[str, Any]] = None,
    memory_path: Optional[str | Path] = None,
) -> int:
    memory_file = Path(memory_path) if memory_path else SELECTOR_MEMORY_PATH
    memory_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if memory_file.exists():
            memory = pickle.loads(memory_file.read_bytes())
            if not isinstance(memory, dict):
                memory = {}
        else:
            memory = {}
    except Exception:
        memory = {}

    key = _selector_memory_key(payload, analysis)
    entry = {
        "analysis": analysis or {},
        "solution": solution or {},
        "selected_tiles": (solution or {}).get("selected_tiles") or [],
    }
    is_new = key not in memory
    memory[key] = entry
    memory_file.write_bytes(pickle.dumps(memory))
    return 1 if is_new else 0


def _build_analysis(
    *,
    screenshot_path: str,
    challenge_detected: bool,
    tile_bounds: Dict[int, Bounds],
    verify_bounds: Optional[Bounds],
    prompt: Optional[str],
    loading_texts: Sequence[str],
    constraints: Optional[PromptConstraints],
) -> Dict[str, Any]:
    ai_ready = ai_service_is_configured()
    local_templates = len(_template_library())
    local_ready = bool(prompt and constraints and local_templates > 0)
    return {
        "ready": bool(
            screenshot_path
            and Path(screenshot_path).exists()
            and not loading_texts
            and (challenge_detected or len(tile_bounds) >= 4 or bool(verify_bounds))
            and prompt
            and (local_ready or ai_ready)
        ),
        "challenge_detected": challenge_detected,
        "loading_texts": list(loading_texts),
        "prompt": prompt,
        "selector": constraints.to_selector() if constraints else None,
        "screenshot_path": screenshot_path,
        "tile_bounds_count": len(tile_bounds),
        "verify_bounds_detected": bool(verify_bounds),
        "local_template_count": local_templates,
        "local_ready": local_ready,
        "ai_ready": ai_ready,
    }


def inspect_challenge_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    payload = _normalize_payload(payload)
    screen = payload.get("screen") or {}
    screenshot_path = str(screen.get("screenshot_path") or "").strip()
    hierarchy_xml = str(screen.get("hierarchy_xml") or "").strip()
    challenge_detected = _looks_like_challenge_screen(hierarchy_xml)
    tile_bounds = _extract_tile_bounds(hierarchy_xml) if hierarchy_xml else {}
    verify_bounds = _extract_verify_bounds(hierarchy_xml) if hierarchy_xml else None
    prompt = str(payload.get("prompt") or "").strip() or (_extract_prompt(hierarchy_xml) if hierarchy_xml else None)
    if _text_has_loading_marker(prompt):
        prompt = None
    loading_texts = _detect_loading_texts(
        screenshot_path,
        hierarchy_xml,
        tile_bounds=tile_bounds,
        allow_ocr=not prompt,
    ) if screenshot_path else []
    # 旧逻辑：只要检测到“题库加载中”就不 OCR 题目，导致图片宫格已出现时仍一直等。
    # 新逻辑：如果宫格和验证按钮已经出现，继续 OCR/提取题目；题目拿到了就清掉残留 loading。
    visible_grid = _visible_grid_ready(
        challenge_detected=challenge_detected,
        tile_bounds=tile_bounds,
        verify_bounds=verify_bounds,
        prompt=None,
    )
    if not prompt and screenshot_path and Path(screenshot_path).exists() and (not loading_texts or visible_grid):
        prompt = _extract_prompt_from_ocr(screenshot_path, tile_bounds)
        if _text_has_loading_marker(prompt):
            prompt = None
    if visible_grid and prompt and not _text_has_loading_marker(prompt):
        loading_texts = []
    constraints = _parse_prompt_constraints(prompt or "") if prompt else None
    return _build_analysis(
        screenshot_path=screenshot_path,
        challenge_detected=challenge_detected,
        tile_bounds=tile_bounds,
        verify_bounds=verify_bounds,
        prompt=prompt,
        loading_texts=loading_texts,
        constraints=constraints,
    )


def _serialize_ranked_tiles(ranked_tiles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "tile_index": item["tile_index"],
            "best_label": item.get("best_label"),
            "best_score": round(float(item.get("best_score", 0.0)), 4),
            "top_labels": [
                {"label": label, "score": round(float(score), 4)}
                for label, score in item.get("top_labels", [])
            ],
            "selector_label": item.get("selector_label"),
            "selector_score": round(float(item.get("selector_score", 0.0)), 4),
            "selector_candidates": [
                {"label": label, "score": round(float(score), 4)}
                for label, score in item.get("selector_candidates", [])
            ],
        }
        for item in ranked_tiles
    ]


def solve_payload(payload: Dict[str, Any], *, prefer_ai: bool = False) -> Dict[str, Any]:
    payload = _normalize_payload(payload)
    screen = payload.get("screen") or {}
    screenshot_path = str(screen.get("screenshot_path") or "").strip()
    hierarchy_xml = str(screen.get("hierarchy_xml") or "").strip()

    if not screenshot_path:
        return {"success": False, "error": "payload 缺少 screenshot_path"}
    screenshot_file = Path(screenshot_path)
    if not screenshot_file.exists():
        return {"success": False, "error": f"截图不存在: {screenshot_path}"}

    raw_tile_bounds = _extract_tile_bounds(hierarchy_xml)
    raw_verify_bounds = _extract_verify_bounds(hierarchy_xml)
    challenge_detected = _looks_like_challenge_screen(hierarchy_xml)
    prompt = str(payload.get("prompt") or "").strip() or _extract_prompt(hierarchy_xml)
    if _text_has_loading_marker(prompt):
        prompt = None
    loading_texts = _detect_loading_texts(
        screenshot_path,
        hierarchy_xml,
        tile_bounds=raw_tile_bounds,
        allow_ocr=not prompt,
    )
    visible_grid = _visible_grid_ready(
        challenge_detected=challenge_detected,
        tile_bounds=raw_tile_bounds,
        verify_bounds=raw_verify_bounds,
        prompt=None,
    )
    if loading_texts and not visible_grid:
        return {"success": False, "error": loading_texts[0]}

    image = _load_image(screenshot_path)
    tile_bounds = dict(raw_tile_bounds)
    verify_bounds = raw_verify_bounds
    if not challenge_detected and len(tile_bounds) < 4 and not verify_bounds and not prompt:
        prompt_probe = _extract_prompt_from_ocr(screenshot_path, tile_bounds)
        if not prompt_probe:
            return {"success": False, "error": "当前 payload 不是图片验证码页"}
        prompt = prompt_probe
    tile_bounds_ref, verify_bounds_ref = _default_reference_bounds()
    if len(tile_bounds) < 6:
        tile_bounds = {idx: _scale_bounds(bounds, image.shape) for idx, bounds in tile_bounds_ref.items()}
    else:
        tile_bounds = {idx: _scale_bounds(bounds, image.shape) for idx, bounds in tile_bounds.items()}
    if not verify_bounds:
        verify_bounds = _scale_bounds(verify_bounds_ref, image.shape)
    else:
        verify_bounds = _scale_bounds(verify_bounds, image.shape)

    if not prompt:
        prompt = _extract_prompt_from_ocr(screenshot_path, tile_bounds)
        if _text_has_loading_marker(prompt):
            prompt = None
    if loading_texts and not _visible_grid_ready(
        challenge_detected=challenge_detected,
        tile_bounds=raw_tile_bounds,
        verify_bounds=raw_verify_bounds,
        prompt=prompt,
    ):
        return {"success": False, "error": loading_texts[0]}
    if not prompt:
        return {"success": False, "error": "验证码题目尚未渲染完成"}

    ai_service = AICaptchaService()
    ai_attempt_error: Optional[str] = None
    ai_already_tried = False
    if prefer_ai and ai_service.is_configured():
        ai_constraints = _parse_prompt_constraints(prompt)
        ai_analysis = _build_analysis(
            screenshot_path=screenshot_path,
            challenge_detected=challenge_detected,
            tile_bounds=tile_bounds,
            verify_bounds=verify_bounds,
            prompt=prompt,
            loading_texts=loading_texts,
            constraints=ai_constraints,
        )
        try:
            ai_result = ai_service.solve(prompt=prompt, image=image, tile_bounds=tile_bounds)
        except Exception as exc:
            ai_result = {"success": False, "error": f"AI 服务调用失败: {exc}"}
        ai_already_tried = True
        if ai_result.get("success"):
            selected_indices = [int(item) for item in ai_result.get("selected_indices") or [] if 1 <= int(item) <= 6]
            selected_tiles = [
                {
                    "tile_index": index,
                    "bounds": tile_bounds[index],
                    "best_label": None,
                    "best_score": 0.0,
                    "selector_label": None,
                    "selector_score": float(ai_result.get("confidence") or 1.0),
                }
                for index in selected_indices
                if index in tile_bounds
            ]
            if len(selected_tiles) == 2:
                _record_dynamic_templates(image, tile_bounds, ai_result.get("tiles") or [])
                actions = _build_actions(selected_tiles, verify_bounds)
                result = {
                    "success": True,
                    "provider": ai_result.get("provider") or "ai",
                    "prompt": prompt,
                    "selector": ai_constraints.to_selector() if ai_constraints else None,
                    "confidence": round(float(ai_result.get("confidence") or 0.9), 4),
                    "selected_tiles": [
                        {
                            "tile_index": tile["tile_index"],
                            "best_label": next((item.get("label") for item in (ai_result.get("tiles") or []) if int(item.get("index") or item.get("tile_index") or 0) == tile["tile_index"]), None),
                            "best_score": round(float(ai_result.get("confidence") or 0.9), 4),
                            "selector_label": None,
                            "selector_score": round(float(ai_result.get("confidence") or 0.9), 4),
                        }
                        for tile in selected_tiles
                    ],
                    "actions": actions,
                    "ai_tiles": ai_result.get("tiles") or [],
                }
                save_selector_memory(payload=payload, analysis=ai_analysis, solution=result)
                return result
        ai_attempt_error = str(ai_result.get("error") or "").strip() or "AI 未返回两个有效宫格索引"

    scored_tiles = _score_tiles(image, tile_bounds)
    constraints, local_selected, local_confidence, ranked_tiles = _pick_tiles(prompt, scored_tiles)
    analysis = _build_analysis(
        screenshot_path=screenshot_path,
        challenge_detected=challenge_detected,
        tile_bounds=tile_bounds,
        verify_bounds=verify_bounds,
        prompt=prompt,
        loading_texts=loading_texts,
        constraints=constraints,
    )
    local_result: Optional[Dict[str, Any]] = None
    if constraints and local_selected:
        third_score = ranked_tiles[2].get("selector_score", 0.0) if len(ranked_tiles) >= 3 else 0.0
        min_selected = min(item.get("selector_score", 0.0) for item in local_selected)
        if min_selected >= LOCAL_MIN_SELECTOR_SCORE and (min_selected - third_score) >= LOCAL_MIN_MARGIN:
            actions = _build_actions(local_selected, verify_bounds)
            local_result = {
                "success": True,
                "provider": "local",
                "prompt": prompt,
                "selector": constraints.to_selector(),
                "confidence": round(float(local_confidence), 4),
                "selected_tiles": [
                    {
                        "tile_index": item["tile_index"],
                        "best_label": item.get("best_label"),
                        "best_score": round(float(item.get("best_score", 0.0)), 4),
                        "selector_label": item.get("selector_label"),
                        "selector_score": round(float(item.get("selector_score", 0.0)), 4),
                    }
                    for item in local_selected
                ],
                "actions": actions,
            }
            if not prefer_ai or not ai_service.is_configured():
                save_selector_memory(payload=payload, analysis=analysis, solution=local_result)
                return local_result

    if ai_service.is_configured() and not ai_already_tried:
        try:
            ai_result = ai_service.solve(prompt=prompt, image=image, tile_bounds=tile_bounds)
        except Exception as exc:
            ai_result = {"success": False, "error": f"AI 服务调用失败: {exc}"}
        if not ai_result.get("success"):
            ai_attempt_error = str(ai_result.get("error") or "").strip() or None
        if ai_result.get("success"):
            selected_indices = [int(item) for item in ai_result.get("selected_indices") or [] if 1 <= int(item) <= 6]
            selected_tiles = [
                {
                    "tile_index": index,
                    "bounds": tile_bounds[index],
                    "best_label": None,
                    "best_score": 0.0,
                    "selector_label": None,
                    "selector_score": float(ai_result.get("confidence") or 1.0),
                }
                for index in selected_indices
                if index in tile_bounds
            ]
            if len(selected_tiles) == 2:
                _record_dynamic_templates(image, tile_bounds, ai_result.get("tiles") or [])
                actions = _build_actions(selected_tiles, verify_bounds)
                result = {
                    "success": True,
                    "provider": ai_result.get("provider") or "ai",
                    "prompt": prompt,
                    "selector": constraints.to_selector() if constraints else None,
                    "confidence": round(float(ai_result.get("confidence") or 0.9), 4),
                    "selected_tiles": [
                        {
                            "tile_index": tile["tile_index"],
                            "best_label": next((item.get("label") for item in (ai_result.get("tiles") or []) if int(item.get("index") or item.get("tile_index") or 0) == tile["tile_index"]), None),
                            "best_score": round(float(ai_result.get("confidence") or 0.9), 4),
                            "selector_label": None,
                            "selector_score": round(float(ai_result.get("confidence") or 0.9), 4),
                        }
                        for tile in selected_tiles
                    ],
                    "actions": actions,
                    "ai_tiles": ai_result.get("tiles") or [],
                }
                save_selector_memory(payload=payload, analysis=analysis, solution=result)
                return result
    elif prefer_ai and not ai_already_tried and not ai_service.is_configured():
        ai_attempt_error = "AI 服务未就绪"

    if local_result:
        if ai_attempt_error:
            local_result = dict(local_result)
            local_result["provider"] = "local_fallback"
            local_result["ai_error"] = ai_attempt_error
        save_selector_memory(payload=payload, analysis=analysis, solution=local_result)
        return local_result

    if constraints is None:
        return {
            "success": False,
            "error": (
                (f"AI 主处理失败：{ai_attempt_error}；" if ai_attempt_error else "")
                + f"本地兜底不支持题目语义：{prompt}"
                + ("，且未配置 AI 服务" if not ai_service.is_configured() else "")
            ),
            "prompt": prompt,
            "selector": None,
            "tiles": _serialize_ranked_tiles(ranked_tiles),
        }

    local_template_count = len(_template_library())
    if local_template_count == 0 and not ai_service.is_configured():
        return {
            "success": False,
            "error": "本地模板库为空，且未配置 AI 服务",
            "prompt": prompt,
            "selector": constraints.to_selector(),
            "tiles": _serialize_ranked_tiles(ranked_tiles),
        }

    return {
        "success": False,
        "error": (
            (f"AI 主处理失败：{ai_attempt_error}；" if ai_attempt_error else "")
            + f"本地兜底未能为题目 {prompt} 选出 2 张图片"
            if ranked_tiles
            else (f"AI 主处理失败：{ai_attempt_error}；" if ai_attempt_error else "")
            + f"本地兜底匹配置信度不足：{prompt}"
        ),
        "prompt": prompt,
        "selector": constraints.to_selector(),
        "tiles": _serialize_ranked_tiles(ranked_tiles),
        "local_template_count": local_template_count,
        "ai_configured": ai_service.is_configured(),
    }


def main() -> int:
    try:
        payload = _read_payload()
        result = solve_payload(payload, prefer_ai=should_prefer_ai())
    except Exception as exc:  # pragma: no cover
        result = {"success": False, "error": str(exc)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
