#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.request import urlopen

from adb_shell.adb_device import AdbDeviceTcp
from adb_shell.exceptions import AdbTimeoutError, TcpTimeoutException
import uiautomator2 as u2

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.moyunteng_v3_client import MoyuntengV3Client
from xiaohongshu_mobile_common import (
    click_notification_permission_allow_from_xml,
    click_photo_permission_allow_all,
    ensure_xhs_permissions_pregranted,
    extract_profile_summary,
    go_to_home as common_go_to_home,
    has_network_issue_xml,
    is_notification_permission_dialog_xml,
    is_photo_permission_dialog_xml,
    start_xiaohongshu,
)


DEFAULT_HOST = "192.168.2.125"
DEFAULT_ADB_PORT = 30600
DEFAULT_API_PORT = 30601

DEFAULT_TITLE = "太多业主表示“收房之后，惊喜还在续费”"
DEFAULT_BODY_MAIN = """收房两年，我以为该给的都给了：约4万方山水园林、约600㎡水景、近10大名木。
结果今天出门，发现路边突然多了一排花艺小景，地上也贴了可爱的花贴。
管家说这叫“微更新”，以后每年都会有。
别人家交付即巅峰，我家交付是起点。
这种“惊喜续费”的小区，真的很难不爱。"""
DEFAULT_TOPICS = [
    "建发朗云",
    "马年建骐骥",
    "建发房产",
    "苏州买房",
    "大平层",
    "朗云",
    "狮山买房",
    "豪宅",
    "马上好状态",
]
DEFAULT_TOPIC_PASTE_TEXT = "建发朗云 #马年建骐骥 #建发房产 #苏州买房 #大平层 #朗云 #狮山买房 #豪宅 #马上好状态"

DEFAULT_IMAGE_PATHS = [
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/69b1e9ddec5dea54e5afe6e1ffb56ddf/91fe3dff16df6ccef126ac0ed83d1752.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/69b1e9ddec5dea54e5afe6e1ffb56ddf/27ee3e24edffca700a342fcf8ddde38d.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/69b1e9ddec5dea54e5afe6e1ffb56ddf/f5c73548a0593fb2e917bb45007a9019.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/69b1e9ddec5dea54e5afe6e1ffb56ddf/e8f7d7d8aa9a8dbef543cd2cc6ca3398.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/69b1e9ddec5dea54e5afe6e1ffb56ddf/c0760c9133407d666c27a43ad009fcd2.jpg"),
]

DEFAULT_REMOTE_ALBUM_DIR = "/sdcard/DCIM/Camera"
DEFAULT_ALBUM_NAME = "Camera"
PUBLISH_IMAGE_PREFIX = "00_codexpub_"
IMAGE_PICK_FALLBACK_POINTS = [
    (283, 387),
    (645, 387),
    (1008, 387),
    (283, 749),
    (645, 749),
    (1008, 749),
    (283, 1111),
    (645, 1111),
    (1008, 1111),
]

TOPIC_BUTTON = (136, 1540)
SAVE_DRAFT_BOTTOM = (193, 2207)
SAVE_CONFIRM = (730, 1280)
PUBLISH_BOTTOM = (704, 2207)
PROFILE_TAB_FALLBACK = (972, 2276)
NOTE_CARD_FALLBACK = (806, 1780)
MORE_BUTTON_FALLBACK = (998, 146)
COPY_LINK_FALLBACK = (126, 2181)


@dataclass(frozen=True)
class PublishSpec:
    title: str
    body_main: str
    topics: list[str]
    topic_paste_text: str
    image_paths: list[Path]
    remote_album_dir: str = DEFAULT_REMOTE_ALBUM_DIR
    album_name: str = DEFAULT_ALBUM_NAME


def parse_bounds(raw: str) -> tuple[int, int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", raw or "")]
    if len(nums) != 4:
        raise ValueError(f"invalid bounds: {raw!r}")
    return tuple(nums)  # type: ignore[return-value]


def center(bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    x1, y1, x2, y2 = bounds
    return ((x1 + x2) // 2, (y1 + y2) // 2)


def ensure_adb_path() -> None:
    current = os.environ.get("PATH", "")
    candidates = [
        "/opt/homebrew/bin",
        str(Path.home() / "Library/Android/sdk/platform-tools"),
        str(Path.home() / "Android/Sdk/platform-tools"),
        "/usr/local/bin",
    ]
    for candidate in candidates:
        if candidate and candidate not in current:
            current = f"{candidate}:{current}" if current else candidate
    os.environ["PATH"] = current


class Runner:
    def __init__(self, host: str, adb_port: int, api_port: int, spec: PublishSpec) -> None:
        self.host = host
        self.adb_port = int(adb_port)
        self.api_port = int(api_port)
        self.spec = spec
        self._u2_device = None
        ensure_adb_path()
        self.d = AdbDeviceTcp(self.host, self.adb_port, default_transport_timeout_s=180.0)
        self.d.connect(rsa_keys=None, auth_timeout_s=0.1)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.outdir = ROOT_DIR / "tmp" / f"user_draft_run_{stamp}"
        self.outdir.mkdir(parents=True, exist_ok=True)

    def reconnect_adb(self) -> None:
        self.log(f"[adb] reconnect {self.host}:{self.adb_port}")
        try:
            self.d.close()
        except Exception:
            pass
        self._u2_device = None
        self.d = AdbDeviceTcp(self.host, self.adb_port, default_transport_timeout_s=180.0)
        self.d.connect(rsa_keys=None, auth_timeout_s=0.1)

    def sh(self, cmd: str, *, decode: bool = True, read_timeout_s: float = 45.0, attempts: int = 1):
        last_exc: Exception | None = None
        for attempt in range(max(1, int(attempts))):
            try:
                return self.d.shell(cmd, read_timeout_s=read_timeout_s, decode=decode)
            except (TcpTimeoutException, AdbTimeoutError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt >= max(1, int(attempts)) - 1:
                    break
                self.log(f"[adb] shell timeout/unstable, reconnect and retry ({attempt + 1}/{attempts}): {exc}")
                self.reconnect_adb()
                time.sleep(1.2)
        if last_exc is not None:
            raise last_exc
        return self.d.shell(cmd, read_timeout_s=read_timeout_s, decode=decode)

    def log(self, *parts):
        print(*parts, flush=True)

    @staticmethod
    def is_probably_xml(text: str) -> bool:
        stripped = str(text or "").lstrip()
        return stripped.startswith("<?xml") or stripped.startswith("<hierarchy")

    def dump_xml(self, *, attempts: int = 4, delay_seconds: float = 0.6) -> str:
        last_output = ""
        remote_candidates = [
            "/sdcard/codex_now.xml",
            "/data/local/tmp/codex_now.xml",
        ]
        for _ in range(max(1, attempts)):
            try:
                xml_text = self.u2d.dump_hierarchy()
                if self.is_probably_xml(xml_text):
                    return xml_text
                last_output = str(xml_text or "")
            except Exception as exc:
                last_output = f"{type(exc).__name__}: {exc}"
                self.log(f"[xml] uiautomator2 dump failed, retry fallback: {exc}")
                self._u2_device = None
            for remote_path in remote_candidates:
                try:
                    output = self.sh(
                        f"uiautomator dump {remote_path} >/dev/null 2>&1 && cat {remote_path}",
                        read_timeout_s=25.0,
                        attempts=2,
                    )
                except (TcpTimeoutException, AdbTimeoutError, TimeoutError, OSError) as exc:
                    last_output = f"{type(exc).__name__}: {exc}"
                    self.log(f"[xml] dump timeout via {remote_path}, retry fallback: {exc}")
                    self.reconnect_adb()
                    continue
                except Exception as exc:
                    last_output = f"{type(exc).__name__}: {exc}"
                    self.log(f"[xml] dump failed via {remote_path}, retry fallback: {exc}")
                    continue
                if self.is_probably_xml(output):
                    return output
                last_output = str(output or "")
            time.sleep(max(delay_seconds, 0.1))
        preview = last_output[:160].replace("\n", "\\n")
        raise RuntimeError(f"uiautomator dump 未返回有效 XML: {preview}")

    def capture(self, name: str) -> tuple[str, Path]:
        xml = self.dump_xml()
        png = self.sh(f"screencap -p /data/local/tmp/{name}.png && cat /data/local/tmp/{name}.png", decode=False)
        xml_path = self.outdir / f"{name}.xml"
        png_path = self.outdir / f"{name}.png"
        xml_path.write_text(xml, encoding="utf-8")
        png_path.write_bytes(png)
        self.log(f"[capture] {name}: xml={len(xml)} png={len(png)}")
        return xml, png_path

    def capture_xml(self, name: str) -> str:
        """Fast checkpoint for polling/interaction loops.

        Pulling PNG screenshots over ADB is the slow part.  Keep full screenshots
        for image/album/text critical gates, but use XML-only checks for publish
        polling, like/favorite, and link-copy loops.
        """
        xml = self.dump_xml()
        (self.outdir / f"{name}.xml").write_text(xml, encoding="utf-8")
        self.log(f"[xml] {name}: xml={len(xml)}")
        return xml

    def current_focus(self) -> str:
        try:
            return self.sh(
                'dumpsys window | grep -E "mCurrentFocus|mFocusedApp"',
                read_timeout_s=12.0,
                attempts=2,
            ).strip()
        except Exception as exc:
            self.log(f"[focus] dumpsys focus failed, continue with empty focus: {exc}")
            return ""

    def tap(self, x: int, y: int, *, wait: float = 0.8):
        self.sh(f"input tap {x} {y}")
        time.sleep(wait)

    def pregrant_xhs_permissions(self) -> None:
        try:
            ensure_xhs_permissions_pregranted(self.u2d)
        except Exception as exc:
            self.log(f"[permission] pregrant skipped: {exc}")

    def back(self, *, wait: float = 0.8):
        self.sh("input keyevent 4")
        time.sleep(wait)

    def keyevent(self, keycode: int, *, wait: float = 0.15):
        self.sh(f"input keyevent {keycode}")
        time.sleep(wait)

    def set_ime(self):
        self.sh("ime enable com.android.adbkeyboard/.AdbIME")
        self.sh("ime set com.android.adbkeyboard/.AdbIME")
        try:
            self.u2d.set_input_ime(True)
        except Exception:
            pass

    @property
    def adb_serial(self) -> str:
        return f"{self.host}:{self.adb_port}"

    @property
    def u2d(self):
        if self._u2_device is None:
            self._u2_device = u2.connect(self.adb_serial)
        return self._u2_device

    def proxy_client(self) -> MoyuntengV3Client:
        return MoyuntengV3Client(self.host, self.api_port, timeout=15)

    def query_proxy_status(self) -> dict:
        client = self.proxy_client()
        try:
            return client.query_proxy_status()
        finally:
            client.close()

    def stop_proxy(self) -> dict:
        client = self.proxy_client()
        try:
            return client.stop_proxy()
        finally:
            client.close()

    @staticmethod
    def proxy_is_enabled(status_payload: dict) -> bool:
        data = status_payload.get("data") or {}
        for candidate in (data.get("status"), status_payload.get("status")):
            try:
                if int(candidate) in {1, 2}:
                    return True
            except Exception:
                continue
        return any(
            str(data.get(field) or "").strip()
            for field in ("ip", "proxy", "proxyUrl", "endpoint")
        )

    def adb_push(self, local_path: Path, remote_path: str, *, timeout: int = 180) -> None:
        subprocess.run(
            ["adb", "connect", self.adb_serial],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        result = subprocess.run(
            ["adb", "-s", self.adb_serial, "push", str(local_path), remote_path],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f"adb push 失败: {local_path} -> {remote_path}")

    @staticmethod
    def iter_nodes(xml_text: str):
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            preview = str(xml_text or "")[:160].replace("\n", "\\n")
            raise RuntimeError(f"UI XML 解析失败: {exc}; preview={preview}") from exc
        return root.iter("node")

    def find_text_center(
        self,
        xml_text: str,
        text: str,
        *,
        exact: bool = True,
        min_y: int = 0,
        max_y: int | None = None,
        clickable_only: bool = False,
    ) -> tuple[int, int] | None:
        for node in self.iter_nodes(xml_text):
            node_text = node.attrib.get("text", "").strip()
            node_desc = node.attrib.get("content-desc", "").strip()
            haystack = node_text if exact else f"{node_text} {node_desc}"
            matched = (node_text == text or node_desc == text) if exact else (text in haystack)
            if not matched:
                continue
            if clickable_only and node.attrib.get("clickable") != "true":
                continue
            try:
                bounds = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            x1, y1, x2, y2 = bounds
            if y1 < min_y:
                continue
            if max_y is not None and y2 > max_y:
                continue
            return center(bounds)
        return None

    def find_resource_center(
        self,
        xml_text: str,
        resource_id: str,
        *,
        min_y: int = 0,
        max_y: int | None = None,
        clickable_only: bool = False,
    ) -> tuple[int, int] | None:
        for node in self.iter_nodes(xml_text):
            if node.attrib.get("resource-id") != resource_id:
                continue
            if clickable_only and node.attrib.get("clickable") != "true":
                continue
            try:
                bounds = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            x1, y1, x2, y2 = bounds
            if y1 < min_y:
                continue
            if max_y is not None and y2 > max_y:
                continue
            return center(bounds)
        return None

    def find_bottom_action_center(self, xml_text: str, label: str) -> tuple[int, int] | None:
        candidates: list[tuple[int, int, int, int]] = []
        active_label = f"已{label}"
        for node in self.iter_nodes(xml_text):
            node_text = node.attrib.get("text", "").strip()
            node_desc = node.attrib.get("content-desc", "").strip()
            if label not in node_text and label not in node_desc and active_label not in node_desc:
                continue
            try:
                bounds = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            x1, y1, x2, y2 = bounds
            if y1 < 2100:
                continue
            node_class = node.attrib.get("class") or ""
            rank = 0 if node_class == "android.widget.Button" else 1
            cx, cy = center(bounds)
            candidates.append((rank, y1, cx, cy))
        if not candidates:
            return None
        _, _, cx, cy = min(candidates)
        return (cx, cy)

    @staticmethod
    def bottom_action_is_active(xml_text: str, label: str) -> bool:
        return f"已{label}" in str(xml_text or "")

    def wait_note_detail_actions_ready(
        self,
        *,
        prefix: str = "link_11_actions_ready",
        attempts: int = 6,
        delay_seconds: float = 0.8,
    ) -> str:
        """Wait until the note detail bottom actions are actually rendered.

        A just-opened note can briefly leave us in the album/fullscreen surface
        (CapaAlbumActivity) or a blank shell.  If we immediately try to like or
        favorite from that state, the run is marked failed even though the note
        was published.  This gate is deliberately narrow: it only succeeds when
        the XML exposes both 点赞 and 收藏 actions.
        """
        last_xml = ""
        for attempt in range(1, max(1, int(attempts)) + 1):
            last_xml = self.capture_xml(f"{prefix}_{attempt:02d}")
            if self.find_bottom_action_center(last_xml, "点赞") and self.find_bottom_action_center(last_xml, "收藏"):
                return last_xml
            focus = self.current_focus()
            self.log(f"[link] note actions not ready yet ({attempt}/{attempts}): {focus}")
            if "NoteDetailActivity" not in focus and "CapaAlbumActivity" in focus:
                self.back(wait=0.8)
                if not self.go_to_profile():
                    time.sleep(delay_seconds)
                self.open_published_note_from_profile()
            elif attempt < max(1, int(attempts)):
                time.sleep(delay_seconds)
        raise RuntimeError("笔记详情页动作区未加载，无法确认点赞/收藏")

    def ensure_bottom_action_active(
        self,
        label: str,
        *,
        capture_prefix: str,
        initial_xml: str | None = None,
    ) -> tuple[bool, str]:
        active_label = f"已{label}"
        xml_text = initial_xml if initial_xml is not None else self.capture_xml(f"{capture_prefix}_before")
        if self.bottom_action_is_active(xml_text, label):
            self.log(f"[link] {active_label} already active")
            return True, xml_text
        for attempt in range(1, 3):
            pick = self.find_bottom_action_center(xml_text, label)
            if pick is None:
                pick = self.find_text_center(xml_text, label, exact=False, min_y=2100)
            if pick is None:
                self.log(f"[link] cannot find {label} button on attempt {attempt}")
                return False, xml_text
            self.tap(*pick, wait=0.6)
            xml_text = self.capture_xml(f"{capture_prefix}_after_{attempt}")
            if self.bottom_action_is_active(xml_text, label):
                self.log(f"[link] confirmed {active_label}")
                return True, xml_text
        return False, xml_text

    def find_note_card_center(self, xml_text: str, title: str) -> tuple[int, int] | None:
        candidates: list[tuple[int, int, int, int, int, int]] = []
        title_norm = self.normalize_note_title_for_match(title)
        for node in self.iter_nodes(xml_text):
            node_text = node.attrib.get("text", "").strip()
            node_desc = node.attrib.get("content-desc", "").strip()
            haystack_norm = self.normalize_note_title_for_match(f"{node_text} {node_desc}")
            exact_rank = None
            if title and (title == node_text or title == node_desc):
                exact_rank = 0
            elif title and (title in node_text or title in node_desc):
                exact_rank = 1
            elif title_norm and title_norm in haystack_norm:
                # 个人页卡片标题常被截断成 “..”，或 emoji 被省略；用清洗后的
                # 前缀匹配做兜底，但仍要求命中标题核心，避免误点“去发布”入口。
                exact_rank = 2
            elif title_norm and len(title_norm) >= 8 and haystack_norm and (
                title_norm[: min(len(title_norm), 14)] in haystack_norm
                or haystack_norm[: min(len(haystack_norm), 14)] in title_norm
            ):
                exact_rank = 3
            if exact_rank is None:
                continue
            try:
                bounds = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            x1, y1, x2, y2 = bounds
            # 个人页头部折叠后，新发布卡片可能出现在 600~800 区域；
            # 旧阈值 1050 会把已出现的笔记误判为“没找到”。
            # 仍保留 430 下限，避免点到顶部资料/标签区。
            if y1 < 430:
                continue
            rank = 0 if node.attrib.get("clickable") == "true" else 1
            cx, cy = center(bounds)
            candidates.append((exact_rank, rank, y1, x1, cx, cy))
        if not candidates:
            return None
        _, _, _, _, cx, cy = min(candidates)
        return (cx, cy)

    @staticmethod
    def normalize_note_title_for_match(value: str) -> str:
        text = str(value or "").casefold()
        text = text.replace("..", "")
        return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text)

    def find_first_note_card_center(self, xml_text: str) -> tuple[int, int] | None:
        candidates: list[tuple[int, int, int, int]] = []
        for node in self.iter_nodes(xml_text):
            if node.attrib.get("clickable") != "true":
                continue
            node_class = node.attrib.get("class") or ""
            if node_class not in {"android.view.ViewGroup", "android.widget.FrameLayout", "android.widget.LinearLayout"}:
                continue
            try:
                bounds = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            x1, y1, x2, y2 = bounds
            width = x2 - x1
            height = y2 - y1
            if y1 < 430:
                continue
            desc = str(node.attrib.get("content-desc") or "").strip()
            if desc.startswith("笔记,"):
                if width < 450 or height < 250:
                    continue
                cx, cy = center(bounds)
                candidates.append((y1, x1, cx, cy))
                continue
            if desc and ("笔记" in desc or "阅读" in desc or "赞" in desc):
                if width < 450 or height < 250:
                    continue
                cx, cy = center(bounds)
                candidates.append((y1, x1, cx, cy))
                continue
            # 没有明确“笔记”语义的宽卡片仍只作为低风险兜底，
            # 避免误点个人页上半部分的工具/推荐入口。
            if y1 < 1200 or width < 900 or height < 120:
                continue
            cx, cy = center(bounds)
            candidates.append((y1, x1, cx, cy))
        if not candidates:
            return None
        _, _, cx, cy = min(candidates)
        return (cx, cy)

    def should_prefer_first_note_card(self) -> bool:
        title = str(self.spec.title or "").strip()
        if not title:
            return True
        normalized = title.replace(" ", "")
        return len(normalized) <= 2 or normalized.isdigit()

    def get_body_edit_text(self, xml_text: str) -> str:
        best = ""
        best_area = -1
        for node in self.iter_nodes(xml_text):
            if node.attrib.get("class") != "android.widget.EditText":
                continue
            text = node.attrib.get("text", "")
            if not text.strip():
                continue
            try:
                x1, y1, x2, y2 = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            if y1 < 550:
                continue
            area = (x2 - x1) * (y2 - y1)
            if area > best_area:
                best = text
                best_area = area
        return best

    def get_image_pick_points(self, xml_text: str, limit: int | None = None) -> list[tuple[int, int]]:
        points: list[tuple[int, int, int, int]] = []
        for node in self.iter_nodes(xml_text):
            if node.attrib.get("class") != "android.widget.FrameLayout":
                continue
            if node.attrib.get("clickable") != "true":
                continue
            try:
                x1, y1, x2, y2 = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            w = x2 - x1
            h = y2 - y1
            if not (120 <= w <= 170 and 120 <= h <= 170):
                continue
            if not (300 <= y1 <= 1250):
                continue
            cx, cy = center((x1, y1, x2, y2))
            points.append((y1, x1, cx, cy))
        points.sort()
        centers = [(cx, cy) for _, _, cx, cy in points]
        return centers[:limit] if limit is not None else centers

    def find_topic_suggestion(self, xml_text: str, topic: str) -> tuple[int, int] | None:
        candidates: list[tuple[int, int, int, int, int]] = []
        for node in self.iter_nodes(xml_text):
            text = node.attrib.get("text", "").strip()
            if not text or text in {"完成", "发布", "存草稿"}:
                continue
            try:
                x1, y1, x2, y2 = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            if y1 < 1500 or y2 > 2145:
                continue
            rank = None
            if text == topic:
                rank = 0
            elif topic in text:
                rank = 1
            if rank is None:
                continue
            candidates.append((rank, len(text), y1, x1, *center((x1, y1, x2, y2))))
        if not candidates:
            return None
        _, _, _, _, cx, cy = min(candidates)
        return (cx, cy)

    def stage_images(self):
        remote_album_dir = self.spec.remote_album_dir.rstrip("/")
        self.log(f"[stage] upload images to device album {self.spec.album_name}: {remote_album_dir}")
        try:
            self.sh(f"mkdir -p {remote_album_dir}")
        except Exception:
            pass

        # 小红书在部分新环境里不会把新建 CodexPub 目录展示成相册，
        # 但 Camera 稳定可见。发布素材统一放到 Camera 顶部，并只删除
        # 我们自己的 00_codexpub_* 文件，避免误删用户/头像素材。
        try:
            self.sh(f"rm -f {remote_album_dir}/{PUBLISH_IMAGE_PREFIX}* 2>/dev/null || true")
        except Exception:
            pass

        staged_paths: list[str] = []
        ordered_uploads = list(enumerate(self.spec.image_paths, start=1))
        total = len(ordered_uploads)
        now_ts = int(time.time())
        for publish_index, image_path in ordered_uploads:
            image_suffix = image_path.suffix.lower() or ".jpg"
            remote_path = f"{remote_album_dir}/{PUBLISH_IMAGE_PREFIX}{publish_index:02d}{image_suffix}"
            self.log(f"[stage] push {image_path.name} -> {remote_path}")
            self.adb_push(image_path, remote_path)
            # adb push 会保留源文件 mtime，导致图片沉到旧时间位置。
            # 让 01 的 mtime 最新、02 次之……这样相册顶部从左到右就是
            # 文件夹素材顺序，第一张图既显示在第一格，也会被第一个点击成为封面。
            try:
                mtime_rank = total - publish_index + 1
                self.sh(f"touch -t {time.strftime('%Y%m%d%H%M.%S', time.localtime(now_ts + mtime_rank))} {remote_path}")
            except Exception:
                pass
            staged_paths.append(remote_path)
            for cmd in (
                f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote_path}",
                f"cmd media scan-file {remote_path} >/dev/null 2>&1 || true",
            ):
                try:
                    self.sh(cmd)
                except Exception:
                    pass
            time.sleep(0.12)
        try:
            self.sh("am broadcast -a android.intent.action.MEDIA_MOUNTED -d file:///sdcard")
        except Exception:
            pass
        self.rescan_publish_album()
        try:
            listing = self.sh(f"ls -lt {remote_album_dir}")
            media_rows = self.sh(
                "content query --uri content://media/external/images/media "
                "--projection _id:_data:bucket_display_name:date_added:date_modified "
                f"--where \"_data LIKE '%{PUBLISH_IMAGE_PREFIX}%'\" 2>/dev/null | tail -20",
                read_timeout_s=20.0,
            )
            (self.outdir / "device_album_listing.txt").write_text(
                str(listing) + "\n--- media rows ---\n" + str(media_rows),
                encoding="utf-8",
            )
        except Exception:
            pass

    def go_to_home(self) -> bool:
        try:
            return common_go_to_home(self.u2d)
        except Exception:
            self.sh("am start -W -n com.xingin.xhs/com.xingin.xhs.index.v2.IndexActivityV2")
            time.sleep(2.5)
            return False

    def ensure_profile_summary_ready(self, *, attempts: int = 2) -> dict:
        last_exc: Exception | None = None
        for attempt in range(max(1, int(attempts))):
            try:
                if attempt > 0:
                    self.log(f"[preflight] profile summary retry via force restart ({attempt + 1}/{attempts})")
                    start_xiaohongshu(self.u2d, force_restart=True)
                    time.sleep(1.0)
                    self.go_to_home()
                return self.capture_profile_summary()
            except Exception as exc:
                last_exc = exc
                if attempt >= max(1, int(attempts)) - 1:
                    break
                self.log(f"[preflight] profile summary not ready, retry: {exc}")
                try:
                    self.back(wait=0.6)
                except Exception:
                    pass
        if last_exc is not None:
            raise last_exc
        return self.capture_profile_summary()

    def capture_profile_summary(self) -> dict:
        return extract_profile_summary(self.u2d)

    def ensure_publish_preflight(self) -> dict:
        self.log("[preflight] ensure xhs home/network ready")
        start_xiaohongshu(self.u2d, force_restart=False)
        time.sleep(0.8)
        self.go_to_home()
        xml_text = self.capture_xml("preflight_home")
        proxy_status = {}
        if not has_network_issue_xml(xml_text):
            profile = self.ensure_profile_summary_ready(attempts=2)
            return {
                "network_ready": True,
                "proxy_status": proxy_status,
                "profile_before_publish": profile,
            }

        self.log("[preflight] detected network issue banner, inspect proxy state")
        try:
            proxy_status = self.query_proxy_status()
        except Exception as exc:
            proxy_status = {"query_error": str(exc)}

        proxy_stopped = False
        if self.proxy_is_enabled(proxy_status):
            self.log("[preflight] active proxy detected, stop proxy and retry once")
            try:
                stop_result = self.stop_proxy()
                proxy_stopped = True
                proxy_status = {
                    **proxy_status,
                    "stop_result": stop_result,
                }
            except Exception as exc:
                proxy_status = {
                    **proxy_status,
                    "stop_error": str(exc),
                }
        start_xiaohongshu(self.u2d, force_restart=False)
        time.sleep(1.0)
        self.go_to_home()
        xml_text = self.capture_xml("preflight_home_retry")
        if has_network_issue_xml(xml_text):
            raise RuntimeError("发布前首页仍存在网络异常提示")
        profile = self.ensure_profile_summary_ready(attempts=2)
        return {
            "network_ready": True,
            "proxy_status": proxy_status,
            "proxy_stopped": proxy_stopped,
            "profile_before_publish": profile,
        }

    def launch_post(self):
        self.log("[flow] launch xhs native post")
        self.sh("am force-stop com.xingin.xhs")
        time.sleep(0.5)
        self.pregrant_xhs_permissions()
        self.sh('am start -W -a android.intent.action.VIEW -d "xhsdiscover://post"')
        time.sleep(1.8)
        self.log(self.current_focus())

    def handle_publish_permission_dialog(self, xml_text: str | None = None, *, wait: float = 0.8) -> bool:
        focus_text = self.current_focus().lower()
        if xml_text is None:
            xml_text = self.dump_xml()
        looks_like_permission = (
            "permissioncontroller" in focus_text
            or "grantpermissionsactivity" in focus_text
            or "申请获取" in xml_text
            or ("权限" in xml_text and any(token in xml_text for token in ("允许", "同意", "仅在使用中允许", "始终允许")))
        )
        if not looks_like_permission:
            return False
        # 照片权限必须优先点「全部允许」；通知权限只点明确正向按钮。
        # 这里禁止坐标兜底，避免把「不允许/部分选择」当成允许。
        if is_photo_permission_dialog_xml(xml_text):
            clicked = click_photo_permission_allow_all(self.u2d, xml_text)
            if clicked:
                self.log(f"[publish] photo permission -> {clicked}")
                time.sleep(wait)
                return True
            self.log("[publish] photo permission detected but 全部允许 not clickable; wait")
            return True
        if is_notification_permission_dialog_xml(xml_text):
            clicked = click_notification_permission_allow_from_xml(self.u2d, xml_text)
            if clicked:
                self.log(f"[publish] notification permission -> {clicked}")
                time.sleep(wait)
                return True
            self.log("[publish] notification permission detected but allow not clickable; wait")
            return True
        labels = (
            "允许",
            "仅在使用中允许",
            "始终允许",
            "同意",
            "我知道了",
            "知道了",
        )
        for label in labels:
            pick = self.find_text_center(xml_text, label, exact=True, min_y=900)
            if pick is not None:
                self.log(f"[publish] handle permission/dialog -> {label}")
                self.tap(*pick, wait=wait)
                return True
        self.log("[publish] permission/dialog detected but no safe button; wait")
        return True

    def ensure_album_surface_ready(self, *, retries: int = 8) -> None:
        for _ in range(retries):
            xml_text = self.dump_xml()
            if self.handle_publish_permission_dialog(xml_text, wait=0.8):
                continue
            focus_text = self.current_focus().lower()
            if "capaalbumactivity" in focus_text:
                return
            time.sleep(0.6)

    def rescan_publish_album(self) -> None:
        """强制刷新发布素材相册。

        当前固定方案把本篇素材写入 Camera 顶部的 00_codexpub_* 文件；
        这里只扫描这些发布素材所在目录，确保小红书相册页能尽快刷新出来。
        """
        remote_album_dir = self.spec.remote_album_dir.rstrip("/")
        try:
            files = str(self.sh(f"find {remote_album_dir} -maxdepth 1 -type f 2>/dev/null | sort") or "")
        except Exception:
            files = ""
        for remote_path in [line.strip() for line in files.splitlines() if line.strip()]:
            for cmd in (
                f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote_path}",
                f"cmd media scan-file {remote_path} >/dev/null 2>&1 || true",
            ):
                try:
                    self.sh(cmd)
                except Exception:
                    pass
        try:
            self.sh("am broadcast -a android.intent.action.MEDIA_MOUNTED -d file:///sdcard")
        except Exception:
            pass
        time.sleep(0.6)

    def verify_staged_images_media_access(self, expected_count: int) -> dict:
        remote_album_dir = self.spec.remote_album_dir.rstrip("/")
        file_output = str(
            self.sh(
                f"find {remote_album_dir} -maxdepth 1 -type f -name '{PUBLISH_IMAGE_PREFIX}*' 2>/dev/null | sort",
                read_timeout_s=12.0,
            )
            or ""
        )
        staged_files = [line.strip() for line in file_output.splitlines() if line.strip()]
        media_output = str(
            self.sh(
                "content query --uri content://media/external/images/media "
                "--projection _id:_data:bucket_display_name "
                f"--where \"_data LIKE '%{PUBLISH_IMAGE_PREFIX}%'\" 2>/dev/null",
                read_timeout_s=20.0,
            )
            or ""
        )
        media_rows = [line.strip() for line in media_output.splitlines() if line.strip()]
        payload = {
            "expected_count": int(expected_count),
            "staged_files": staged_files,
            "media_rows": media_rows,
        }
        (self.outdir / "publish_media_access.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if len(staged_files) < int(expected_count):
            raise RuntimeError(f"发布素材写入设备不足: {len(staged_files)}/{expected_count}")
        if len(media_rows) < int(expected_count):
            raise RuntimeError(f"发布素材未进入系统媒体库: {len(media_rows)}/{expected_count}")
        return payload

    def _xml_has_album_title(self, xml_text: str, title: str) -> bool:
        expected = str(title or "").strip()
        if not expected:
            return False
        for node in self.iter_nodes(xml_text):
            node_text = node.attrib.get("text", "").strip()
            node_desc = node.attrib.get("content-desc", "").strip()
            if expected not in {node_text, node_desc}:
                continue
            try:
                x1, y1, x2, y2 = parse_bounds(node.attrib.get("bounds", ""))
            except ValueError:
                continue
            # 顶部相册标题区域；避免把下拉列表里的同名相册当作已切换成功。
            if 60 <= y1 <= 180 and 120 <= x1 <= 520:
                return True
        return False

    def _xml_has_publish_album_grid(self, xml_text: str) -> bool:
        if "com.xingin.xhs" not in xml_text:
            return False
        if "草稿箱" not in xml_text or not any(tab in xml_text for tab in ("照片", "视频", "全屏图")):
            return False
        return len(self.get_image_pick_points(xml_text, limit=3)) > 0

    def _has_staged_publish_images(self, expected_count: int) -> bool:
        remote_album_dir = self.spec.remote_album_dir.rstrip("/")
        try:
            output = str(self.sh(f"ls -1 {remote_album_dir}/{PUBLISH_IMAGE_PREFIX}* 2>/dev/null") or "")
        except Exception:
            return False
        staged = [line.strip() for line in output.splitlines() if line.strip()]
        return len(staged) >= max(1, int(expected_count))

    def _can_use_current_album_grid(self, xml_text: str, expected_count: int) -> bool:
        if self._xml_has_album_title(xml_text, self.spec.album_name):
            return True
        if not self._xml_has_publish_album_grid(xml_text):
            return False
        picks = self.get_image_pick_points(xml_text, limit=expected_count)
        if len(picks) < expected_count:
            return False
        if not self._has_staged_publish_images(expected_count):
            return False
        self.log("[album] target title not confirmed, but staged images are visible in current publish grid; continue")
        return True

    def switch_to_publish_album(self):
        self.ensure_album_surface_ready()
        self.log(f"[album] switch to {self.spec.album_name}")
        last_xml = ""
        expected_count = len(self.spec.image_paths)
        # 如果默认已经在目标相册，直接进选图，省掉一次下拉。
        current_xml = self.dump_xml()
        if self._can_use_current_album_grid(current_xml, expected_count):
            self.capture_xml("02_publish_album_already")
            return

        for attempt in range(1, 3):
            self.tap(250, 120, wait=0.35)
            xml_text = self.capture_xml("01_album_dropdown" if attempt == 1 else f"01_album_dropdown_retry_{attempt}")
            last_xml = xml_text
            if self.handle_publish_permission_dialog(xml_text, wait=0.6):
                xml_text = self.capture_xml(f"01_album_dropdown_after_dialog_{attempt}")
                last_xml = xml_text
            pick = self.find_text_center(xml_text, self.spec.album_name, exact=True)
            if pick is None:
                self.log(f"[album] {self.spec.album_name} not visible, rescan and retry ({attempt}/2)")
                self.rescan_publish_album()
                try:
                    self.back(wait=0.35)
                except Exception:
                    pass
                continue

            self.tap(*pick, wait=0.8)
            xml_text = self.capture_xml("02_publish_album" if attempt == 1 else f"02_publish_album_retry_{attempt}")
            last_xml = xml_text
            if self.handle_publish_permission_dialog(xml_text, wait=0.6):
                xml_text = self.capture_xml(f"02_publish_album_after_dialog_{attempt}")
                last_xml = xml_text
            if self._can_use_current_album_grid(xml_text, expected_count):
                return
            self.log(f"[album] tapped {self.spec.album_name} but current album title not confirmed, retry ({attempt}/2)")
            self.rescan_publish_album()

        preview = self.spec.album_name if self.spec.album_name in last_xml else "missing"
        raise RuntimeError(
            f"未确认切换到发布相册 {self.spec.album_name}（{preview}），停止避免误选图片"
        )

    # 兼容旧调用名
    def switch_to_codexpub_album(self):
        self.switch_to_publish_album()

    def advance_album_flow(self):
        for idx in range(1, 7):
            xml_text = self.capture_xml(f"album_next_{idx:02d}")
            if self.handle_publish_permission_dialog(xml_text, wait=0.8):
                continue
            focus_text = self.current_focus().lower()
            if "capapostnoteplatformactivity" in focus_text or "imageeditactivity3" in focus_text:
                return
            next_btn = self.find_text_center(xml_text, "下一步", exact=True, clickable_only=True)
            if next_btn is None:
                next_btn = self.find_text_center(xml_text, "下一步", exact=False)
            if next_btn is not None:
                self.tap(*next_btn, wait=1.0 if idx == 1 else 1.2)
                continue
            if "capaalbumactivity" in focus_text:
                self.tap(930, 2260, wait=1.0)
                continue
            time.sleep(0.6)

    def select_images_in_order(self):
        self.switch_to_publish_album()
        xml_text = self.dump_xml()
        expected_count = len(self.spec.image_paths)
        if not self._can_use_current_album_grid(xml_text, expected_count):
            self.capture("album_not_target_abort")
            raise RuntimeError(f"当前相册不是 {self.spec.album_name}，停止避免误选图片")
        picks = self.get_image_pick_points(xml_text, limit=expected_count)
        if len(picks) < expected_count:
            self.capture("album_not_enough_images_abort")
            raise RuntimeError(
                f"{self.spec.album_name} 相册可选图片不足: expected={expected_count} actual={len(picks)}，停止避免误选图片"
            )
        ordered_picks = picks[:expected_count]
        self.log(f"[album] select {expected_count} latest staged images in folder order; first image is cover")
        for idx, (x, y) in enumerate(ordered_picks, 1):
            self.log(f"  select tap#{idx} -> {(x, y)}")
            self.tap(x, y, wait=0.12)
        self.capture_xml("03_after_select")
        self.advance_album_flow()
        self.capture_xml("05_post_page")
        self.log(self.current_focus())

    def fill_title_and_body(self):
        self.log("[post] fill title/body")
        for _ in range(6):
            xml_text = self.dump_xml()
            focus_text = self.current_focus()
            if (
                "permissioncontroller" in focus_text.lower()
                or "grantpermissionsactivity" in focus_text.lower()
                or "权限" in xml_text
            ):
                if self.handle_publish_permission_dialog(xml_text, wait=0.8):
                    continue
                time.sleep(0.5)
                continue
            if "申请获取您的相册内容位置信息" in xml_text and "同意" in xml_text:
                allow_btn = self.find_text_center(xml_text, "同意", exact=True, min_y=1800)
                self.tap(*(allow_btn or (804, 2176)), wait=0.8)
                continue
            if "知道了" in xml_text:
                ok_btn = self.find_text_center(xml_text, "知道了", exact=True, min_y=1600)
                self.tap(*(ok_btn or (808, 1880)), wait=0.6)
                continue
            break

        def _wait_for_text_edits(timeout: float = 18.0):
            deadline = time.time() + timeout
            last_edits = self.u2d(className="android.widget.EditText")
            last_next_tap = 0.0
            while time.time() < deadline:
                last_edits = self.u2d(className="android.widget.EditText")
                if len(last_edits) >= 2:
                    return last_edits
                xml_text = self.dump_xml()
                if self.handle_publish_permission_dialog(xml_text, wait=0.6):
                    continue
                focus_text = self.current_focus().lower()
                next_btn = self.find_text_center(xml_text, "下一步", exact=True, clickable_only=True)
                if next_btn is None:
                    next_btn = self.find_text_center(xml_text, "下一步", exact=False)
                if (
                    next_btn is not None
                    and ("imageeditactivity3" in focus_text or "选择音乐" in xml_text)
                    and time.time() - last_next_tap >= 2.0
                ):
                    self.log("[post] wait text page: still on image edit page, tap 下一步")
                    self.tap(*next_btn, wait=1.0)
                    last_next_tap = time.time()
                    continue
                title_pick = self.find_text_center(xml_text, "添加标题", exact=False)
                body_pick = self.find_text_center(xml_text, "添加正文", exact=False)
                if title_pick is not None or body_pick is not None:
                    return self.u2d(className="android.widget.EditText")
                time.sleep(0.35)
            return last_edits

        edits = self.u2d(className="android.widget.EditText")
        if len(edits) < 2:
            for _ in range(3):
                xml_text = self.dump_xml()
                focus_text = self.current_focus().lower()
                if self.handle_publish_permission_dialog(xml_text, wait=0.8):
                    edits = _wait_for_text_edits(timeout=20.0)
                    if len(edits) >= 2:
                        break
                    continue
                if "imageeditactivity3" in focus_text or ("选择音乐" in xml_text and "下一步" in xml_text):
                    next_btn = self.find_text_center(xml_text, "下一步", exact=True, clickable_only=True, min_y=1800)
                    if next_btn is None:
                        next_btn = (938, 2208)
                    self.log("[post] still on image edit page, tap 下一步")
                    self.tap(*next_btn, wait=1.2)
                    edits = _wait_for_text_edits()
                    if len(edits) >= 2:
                        break
                    continue
                if "capaalbumactivity" in focus_text:
                    self.log("[post] still on album page, continue advancing to editor")
                    self.advance_album_flow()
                    edits = self.u2d(className="android.widget.EditText")
                    if len(edits) >= 2:
                        break
                    continue
                title_pick = self.find_text_center(xml_text, "添加标题", exact=False)
                body_pick = self.find_text_center(xml_text, "添加正文", exact=False)
                if title_pick is not None:
                    self.tap(*title_pick, wait=0.4)
                if body_pick is not None:
                    self.tap(*body_pick, wait=0.4)
                edits = self.u2d(className="android.widget.EditText")
                if len(edits) >= 2:
                    break
                time.sleep(0.4)
        if len(edits) < 2:
            raise RuntimeError(f"未找到标题/正文输入框，当前仅识别到 {len(edits)} 个 EditText")

        edits = _wait_for_text_edits(timeout=3.0)
        if len(edits) < 2:
            raise RuntimeError(f"未找到标题/正文输入框，当前仅识别到 {len(edits)} 个 EditText")
        title_edit = edits[0]
        body_edit = edits[1]

        title_edit.click()
        time.sleep(0.08)
        try:
            title_edit.set_text("")
        except Exception:
            pass
        title_edit.set_text(self.spec.title)
        time.sleep(0.1)

        body_edit.click()
        time.sleep(0.08)
        try:
            body_edit.set_text("")
        except Exception:
            pass
        body_edit.set_text(self.spec.body_main)
        time.sleep(0.1)
        self.capture_xml("06_base_text")

    def add_topics(self):
        topic_paste_text = str(self.spec.topic_paste_text or "").strip()
        if not topic_paste_text:
            normalized = normalize_topics(self.spec.topics or [])
            topic_paste_text = build_topic_paste_text(normalized)
        if not topic_paste_text:
            self.log("[topic] skip (no topics)")
            return
        self.log("[topic] keep tail cursor and paste hashtag line once")
        edits = self.u2d(className="android.widget.EditText")
        if len(edits) < 2:
            raise RuntimeError("未找到正文输入框，无法补充话题")
        body_edit = edits[1]
        self.capture_xml("topic_00_before_newline")
        self.u2d.set_input_ime(True)
        try:
            info = getattr(body_edit, "info", {}) or {}
            if not bool(info.get("focused")):
                bounds = info.get("bounds") or {}
                tap_x = int(bounds.get("right", 1040)) - 30
                tap_y = int(bounds.get("bottom", 1300)) - 40
                self.tap(tap_x, tap_y, wait=0.1)
        except Exception:
            pass
        self.u2d.send_keys("\n", clear=False)
        time.sleep(0.1)
        self.u2d.send_keys("#", clear=False)
        time.sleep(0.08)
        self.u2d.send_keys(topic_paste_text, clear=False)
        time.sleep(0.12)
        self.capture_xml("topic_02_after_hash")
        xml_text = self.dump_xml()
        done_btn = self.find_text_center(xml_text, "完成", exact=True, clickable_only=True)
        if done_btn is not None:
            self.tap(*done_btn, wait=0.2)

    def save_draft(self):
        self.log("[draft] save draft")
        self.tap(*SAVE_DRAFT_BOTTOM, wait=0.8)
        xml_text, _ = self.capture("99_after_save")
        if "确认保存笔记至草稿箱吗" in xml_text:
            self.tap(*SAVE_CONFIRM, wait=0.8)
        self.capture("100_after_save_confirm")
        self.log(self.current_focus())

    def open_draft_list_and_verify(self):
        self.log("[draft] open local drafts for verification")
        self.sh("am start -W -n com.xingin.xhs/com.xingin.capa.lib.post.draft.v2.DraftListPlatformActivity")
        time.sleep(2.4)
        xml_text, _ = self.capture("101_draft_list")
        verified = self.spec.title in xml_text
        return {
            "verified_in_list": verified,
            "focus": self.current_focus(),
        }

    def publish_note(self):
        self.log("[publish] tap 发布")
        xml_text = self.capture_xml("publish_00_before_tap")
        done_btn = self.find_text_center(xml_text, "完成", exact=True, clickable_only=True, min_y=1800)
        if done_btn is not None:
            self.log("[publish] close keyboard via 完成 before publishing")
            self.tap(*done_btn, wait=0.45)
            xml_text = self.capture_xml("publish_00_after_keyboard_done")
        publish_btn = self.find_text_center(xml_text, "发布", exact=True, clickable_only=True, min_y=80, max_y=260)
        publish_reason = "tap_publish_top"
        if publish_btn is None:
            publish_btn = self.find_text_center(xml_text, "发布笔记", exact=True, clickable_only=True, min_y=1900)
            publish_reason = "tap_publish_bottom"
        self.mark_publish_submission_possible(publish_reason)
        self.tap(*(publish_btn or PUBLISH_BOTTOM), wait=0.8)
        states: list[dict] = []
        upload_seen = False
        for idx in range(1, 61):
            time.sleep(0.45 if idx <= 12 else 0.8)
            focus = self.current_focus()
            if "IndexActivityV2" in focus and idx >= 2:
                self.log(f"[publish] poll#{idx}: already back to home, skip extra XML poll")
                break
            xml_text = self.capture_xml(f"publish_{idx:02d}")
            declaration_modal = "以下情况需声明" in xml_text and "发布笔记" in xml_text
            if declaration_modal:
                confirm_btn = self.find_text_center(
                    xml_text,
                    "发布笔记",
                    exact=True,
                    min_y=2050,
                    clickable_only=True,
                )
                self.log("[publish] detect declaration modal, confirm publish directly")
                self.mark_publish_submission_possible("confirm_declaration_modal")
                self.tap(*(confirm_btn or PUBLISH_BOTTOM), wait=0.8)
                states.append(
                    {
                        "idx": idx,
                        "focus": focus,
                        "has_share": False,
                        "has_publish": True,
                        "has_title": (self.spec.title in xml_text),
                        "uploading": False,
                        "failed_text": "",
                        "declaration_modal": True,
                    }
                )
                continue
            uploading = ("上传中" in xml_text) or ("请勿离开小红书" in xml_text)
            has_share = ("分享" in xml_text) or ("复制链接" in xml_text)
            failed_markers = [
                "发布失败",
                "已保存至草稿",
                "当前网络不佳",
                "网络异常",
            ]
            failed_text = next((marker for marker in failed_markers if marker in xml_text), "")
            states.append(
                {
                    "idx": idx,
                    "focus": focus,
                    "has_share": has_share,
                    "has_publish": ("发布笔记" in xml_text or "发布" in xml_text),
                    "has_title": (self.spec.title in xml_text),
                    "uploading": uploading,
                    "failed_text": failed_text,
                    "declaration_modal": False,
                }
            )
            self.log(f"[publish] poll#{idx}: {focus}")
            if failed_text:
                raise RuntimeError(f"发布流程出现失败提示: {failed_text}")
            if has_share:
                break
            if uploading:
                upload_seen = True
                continue
            if "CapaPostNotePlatformActivity" in focus:
                continue
            if upload_seen and "IndexActivityV2" in focus and idx >= 5:
                break
            if "com.xingin.xhs" in focus and idx >= 3:
                break
            if idx >= 5 and "com.xingin.xhs" not in focus:
                break
        return {
            "focus": self.current_focus(),
            "states": states,
            "publish_submission_possible": True,
        }

    def mark_publish_submission_possible(self, reason: str) -> None:
        payload = {
            "publish_submission_possible": True,
            "reason": str(reason or ""),
            "marked_at": datetime.now().isoformat(timespec="seconds"),
            "title": self.spec.title,
        }
        marker_path = self.outdir / "publish_submission_possible.json"
        marker_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log(f"[publish] anti-duplicate marker written: {reason}")

    def fetch_clipboard_text(self) -> str:
        url = f"http://{self.host}:{self.api_port}/clipboard"
        with urlopen(url, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return str(payload.get("data", {}).get("text", "") or "")

    @staticmethod
    def is_profile_page_xml(xml_text: str) -> bool:
        text = str(xml_text or "")
        if "编辑资料" in text or "本地草稿" in text:
            return True
        # 个人页头部折叠时可能没有“编辑资料”，但会保留公开/私密/合集和底部“我”。
        return (
            ("公开 0" in text or "已选定,公开" in text or "公开 " in text)
            and "私密" in text
            and "合集" in text
            and "赞过" in text
            and "我" in text
        )

    @staticmethod
    def is_xhs_page_xml(xml_text: str) -> bool:
        return 'package="com.xingin.xhs"' in str(xml_text or "")

    def go_to_profile(self):
        self.log("[link] go to profile tab")
        focus = self.current_focus()
        if "com.xingin.xhs" not in focus or "com.android.launcher3" in focus:
            self.sh("am start -W -n com.xingin.xhs/com.xingin.xhs.index.v2.IndexActivityV2")
            time.sleep(2.5)
        for idx in range(1, 6):
            xml_text = self.capture_xml(f"link_{idx:02d}_before_profile")
            if not self.is_xhs_page_xml(xml_text):
                self.log("[link] foreground is not xhs, relaunch xhs before profile retry")
                self.sh("am start -W -n com.xingin.xhs/com.xingin.xhs.index.v2.IndexActivityV2")
                time.sleep(2.5)
                continue
            if self.is_profile_page_xml(xml_text):
                return True
            pick = self.find_text_center(xml_text, "我", exact=True, min_y=2100)
            if pick is None:
                self.back(wait=1.0)
                continue
            self.tap(*(pick or PROFILE_TAB_FALLBACK), wait=1.2)
            xml_text = self.capture_xml(f"link_{idx:02d}_profile")
            if self.is_profile_page_xml(xml_text):
                return True
        return False

    def ensure_note_card_visible(self, max_scrolls: int = 4) -> tuple[int, int] | None:
        for idx in range(max_scrolls + 1):
            xml_text = self.capture_xml(f"link_note_card_{idx:02d}")
            pick = (
                self.find_first_note_card_center(xml_text)
                if self.should_prefer_first_note_card()
                else self.find_note_card_center(xml_text, self.spec.title)
            )
            if pick is not None:
                return pick
            if idx >= max_scrolls:
                break
            self.sh("input swipe 540 1820 540 920")
            time.sleep(1.0)
        return None

    def open_published_note_from_profile(self, initial_profile_xml: str | None = None):
        self.log("[link] open published note from profile")
        # 小红书发布后个人页经常需要 5~20 秒才刷新出刚发的卡片。
        # 这里只做个人页刷新/短等待/找卡片，不会再次点击发布，避免同篇二发。
        prefer_first_card = self.should_prefer_first_note_card()
        last_focus = ""
        for round_idx in range(1, 9):
            pick: tuple[int, int] | None = None
            if round_idx == 1 and initial_profile_xml:
                xml_text = initial_profile_xml
            else:
                if not self.go_to_profile():
                    self.log(f"[link] profile not ready before opening note, retry #{round_idx}")
                    time.sleep(1.0)
                    continue
                xml_text = self.capture_xml("link_10_profile_ready" if round_idx == 1 else f"link_10_profile_ready_retry_{round_idx}")
            pick = self.find_note_card_center(xml_text, self.spec.title)
            # 有明确标题时，不再随便点第一个卡片；否则容易把“去发布”入口/相册入口当笔记点进去。
            if pick is None and prefer_first_card:
                pick = self.find_first_note_card_center(xml_text)
            if pick is not None:
                self.tap(*(pick or NOTE_CARD_FALLBACK), wait=1.6)
                self.capture_xml("link_11_note_open" if round_idx == 1 else f"link_11_note_open_retry_{round_idx}")
                focus = self.current_focus()
                last_focus = focus
                self.log(focus)
                if "NoteDetailActivity" in focus:
                    return True
                self.log(f"[link] opened non-detail page, back to profile and retry #{round_idx}: {focus}")
                self.back(wait=1.0)
                if "CapaAlbumActivity" in focus:
                    # 从“相册/草稿箱”退回后，个人页有时不会立刻恢复，补一次回到“我”页。
                    time.sleep(0.8)
                continue
            self.log(f"[link] title card not visible yet, refresh profile and retry #{round_idx}")
            try:
                self.sh("input swipe 540 820 540 1600")
                time.sleep(2.0 if round_idx <= 3 else 3.0)
            except Exception:
                time.sleep(1.5)
            pick = self.ensure_note_card_visible(max_scrolls=2)
            if pick is not None:
                self.tap(*(pick or NOTE_CARD_FALLBACK), wait=1.6)
                self.capture_xml(f"link_11_note_open_scroll_retry_{round_idx}")
                focus = self.current_focus()
                last_focus = focus
                self.log(focus)
                if "NoteDetailActivity" in focus:
                    return True
                self.log(f"[link] scrolled card opened non-detail page, back and retry #{round_idx}: {focus}")
                self.back(wait=1.0)
        raise RuntimeError(f"个人页未能打开刚发布的笔记详情页，停止避免误点: {last_focus or 'unknown'}")

    def open_note_more_menu(self) -> str:
        self.log("[link] open top-right menu")
        xml_text = self.capture_xml("link_12_note_for_menu")
        pick = self.find_resource_center(xml_text, "com.xingin.xhs:id/moreOperateIV", min_y=80, max_y=260)
        self.tap(*(pick or MORE_BUTTON_FALLBACK), wait=0.8)
        xml_text = self.capture_xml("link_13_share_menu")
        return xml_text

    def engage_own_note(self):
        self.log("[link] like + favorite own note before copy link")
        xml_text = self.wait_note_detail_actions_ready(prefix="link_11_note_actions_ready")
        like_ok, xml_text = self.ensure_bottom_action_active(
            "点赞",
            capture_prefix="link_11_like",
            initial_xml=xml_text,
        )
        fav_ok, final_xml = self.ensure_bottom_action_active(
            "收藏",
            capture_prefix="link_11_favorite",
            initial_xml=xml_text,
        )
        if not (like_ok and fav_ok):
            missing = []
            if not like_ok or not self.bottom_action_is_active(final_xml, "点赞"):
                missing.append("点赞")
            if not fav_ok or not self.bottom_action_is_active(final_xml, "收藏"):
                missing.append("收藏")
            raise RuntimeError(f"笔记互动未确认成功: {','.join(missing)}")
        return {
            "liked": True,
            "favorited": True,
        }

    def copy_note_link(self, menu_xml: str) -> str:
        self.log("[link] tap 复制链接")
        try:
            previous_clipboard = self.fetch_clipboard_text()
        except Exception:
            previous_clipboard = ""
        link_pattern = re.compile(r"https?://(?:www\.)?(?:xhslink\.com|xiaohongshu\.com)/\S+", re.I)
        link = ""
        for attempt in range(1, 4):
            pick = None
            # 自己笔记的分享面板有时会停在第二行右侧，只显示“建群分享/保存图片/编辑…”，
            # 这时不能用固定坐标兜底，否则会误点“建群分享”并返回旧剪贴板链接。
            for slide_idx in range(4):
                pick = self.find_text_center(menu_xml, "复制链接", exact=False, min_y=1700)
                if pick is not None:
                    break
                self.log(f"[link] 复制链接 not visible, slide share panel left/right #{slide_idx + 1}")
                # 先向右拖内容，把左侧更早的分享项拖出来；不同面板方向不一致，再反向补一次。
                if slide_idx < 2:
                    self.sh("input swipe 260 2185 930 2185 450")
                else:
                    self.sh("input swipe 930 2185 260 2185 450")
                time.sleep(0.6)
                menu_xml = self.capture_xml(f"link_13_share_menu_slide_{attempt}_{slide_idx + 1}")
            pick = self.find_text_center(menu_xml, "复制链接", exact=False, min_y=1800)
            if pick is None:
                raise RuntimeError("分享面板未找到“复制链接”，停止避免误点其它按钮")
            self.tap(*pick, wait=0.8)
            self.capture_xml("link_14_after_copy" if attempt == 1 else f"link_14_after_copy_retry_{attempt}")
            for _ in range(2):
                xml_text = self.dump_xml()
                upgrade_btn = self.find_text_center(xml_text, "我知道了", exact=True, min_y=1200)
                if upgrade_btn is not None:
                    self.log("[link] dismiss upgrade modal -> 我知道了")
                    self.tap(*upgrade_btn, wait=0.6)
                    self.capture_xml("link_14_after_upgrade_dismiss")
                    menu_xml = self.open_note_more_menu()
                    pick = self.find_text_center(menu_xml, "复制链接", exact=False, min_y=1800)
                    self.tap(*(pick or COPY_LINK_FALLBACK), wait=0.8)
                    self.capture_xml(f"link_14_after_copy_post_upgrade_{attempt}")
                    continue
                break
            for _ in range(12):
                link = self.fetch_clipboard_text()
                if link and link_pattern.search(link) and link != previous_clipboard:
                    break
                if link and link_pattern.search(link) and not previous_clipboard:
                    break
                time.sleep(0.4)
            if link and link_pattern.search(link) and (link != previous_clipboard or not previous_clipboard):
                break
            self.log(f"[link] clipboard unchanged/empty after copy attempt {attempt}, reopen menu and retry")
            time.sleep(1.0)
            menu_xml = self.open_note_more_menu()
        if not link or not link_pattern.search(link):
            raise RuntimeError("已点击复制链接，但剪贴板未读取到有效链接")
        if previous_clipboard and link == previous_clipboard:
            # 同一篇笔记补链/二次 get-link 时，系统剪贴板可能本来就是
            # 当前笔记链接；这时复制成功也不会产生文本变化。前面已经确认
            # 当前处于 NoteDetailActivity 且点过“复制链接”，因此不要把它
            # 误判成失败，避免已发布笔记被重复补跑。
            self.log("[link] clipboard unchanged but already a valid link; accept current detail link")
        (self.outdir / "published_link.txt").write_text(link, encoding="utf-8")
        return link

    def collect_published_link(self):
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                if "NoteDetailActivity" not in self.current_focus():
                    if not self.go_to_profile():
                        raise RuntimeError("未能切回小红书个人页以提取发布链接")
                    # 发布后需要先刷新个人页，再去抓刚发出的笔记卡片和链接。
                    try:
                        self.sh("input swipe 540 820 540 1600")
                        time.sleep(1.5 if attempt == 1 else 2.5)
                    except Exception:
                        pass
                    profile_xml = self.capture_xml("link_09_profile_refreshed" if attempt == 1 else f"link_09_profile_refreshed_retry_{attempt}")
                    self.open_published_note_from_profile(initial_profile_xml=profile_xml)
                if "NoteDetailActivity" not in self.current_focus():
                    raise RuntimeError(f"当前不是笔记详情页，不能点赞收藏/复制链接: {self.current_focus()}")
                engagement = self.engage_own_note()
                menu_xml = self.open_note_more_menu()
                link = self.copy_note_link(menu_xml)
                return {
                    "focus": self.current_focus(),
                    "note_link": link,
                    "engagement": engagement,
                }
            except Exception as exc:
                last_error = exc
                self.log(f"[link] collect attempt {attempt} failed: {exc}")
                if attempt >= 3:
                    break
                try:
                    self.back(wait=0.8)
                except Exception:
                    pass
                time.sleep(1.2)
        raise RuntimeError(f"补取发布链接失败: {last_error}")

    def verify_publish_outcome(self, *, before_profile: dict | None, note_link: str) -> dict:
        if not note_link:
            raise RuntimeError("发布后未获取到笔记链接")
        self.log("[verify] 已获取有效链接，按固定流程跳过个人页公开数/标题二次校验")
        return {
            "before_profile": before_profile or {},
            "after_profile": {},
            "title_visible_on_profile": None,
            "public_notes_increment": None,
            "verify_warning": "已获取有效链接且点赞/收藏确认成功，跳过个人页公开数/标题二次校验",
        }


def ensure_inputs_exist(paths: Iterable[Path]):
    for p in paths:
        if not p.exists():
            raise FileNotFoundError(f"图片不存在: {p}")


def normalize_topics(values: Iterable[str]) -> list[str]:
    topics: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        text = re.sub(r"^(?:话题|topics?)\s*[:：]\s*", "", text, flags=re.IGNORECASE).strip()
        if not text:
            continue
        if "#" in text:
            parts = [
                item.strip().lstrip("#").strip()
                for segment in text.split("#")
                for item in re.split(r"[\n,，]+", segment)
                if item.strip()
            ]
        else:
            parts = [
                item.strip().lstrip("#").strip()
                for item in re.split(r"[\n,，]+", text)
                if item.strip()
            ]
        for item in parts:
            if item and item not in topics:
                topics.append(item)
    return topics


def build_topic_paste_text(topics: list[str]) -> str:
    if not topics:
        return ""
    first, *rest = topics
    return first + "".join(f" #{item}" for item in rest)


def split_body_topic_suffix(body: str) -> tuple[str, str]:
    text = str(body or "").replace("\r\n", "\n").strip()
    if not text:
        return "", ""
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].lstrip().startswith("#"):
        topic_line = lines.pop().strip()
        while lines and not lines[-1].strip():
            lines.pop()
        return "\n".join(lines).rstrip(), topic_line.lstrip("#").strip()
    return text, ""


def strip_repeated_title_from_body(body: str, title: str) -> str:
    text = str(body or "").replace("\r\n", "\n").strip()
    title_text = str(title or "").strip()
    if not text or not title_text:
        return text
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].strip() == title_text:
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    return "\n".join(lines).strip()


def build_publish_spec(args: argparse.Namespace) -> PublishSpec:
    body_main, inferred_topic_text = split_body_topic_suffix(str(args.body or DEFAULT_BODY_MAIN))
    title = str(args.title or DEFAULT_TITLE).strip()
    body_main = strip_repeated_title_from_body(body_main, title)
    topics = normalize_topics((args.topic or []) + ([inferred_topic_text] if inferred_topic_text else []))
    image_inputs = []
    if getattr(args, "cover_image", None):
        image_inputs.append(args.cover_image)
    image_inputs.extend(list(args.image or []))
    if not image_inputs:
        image_inputs = list(DEFAULT_IMAGE_PATHS)
    image_paths = [Path(item).expanduser().resolve() for item in image_inputs]
    if len(image_paths) > 9:
        raise ValueError("最多支持 9 张图片")
    topic_paste_text = str(args.topic_paste_text or "").strip().lstrip("#").strip() or build_topic_paste_text(topics)
    return PublishSpec(
        title=title,
        body_main=body_main,
        topics=topics,
        topic_paste_text=topic_paste_text,
        image_paths=image_paths,
        remote_album_dir=str(args.remote_album_dir or DEFAULT_REMOTE_ALBUM_DIR).strip(),
        album_name=str(args.album_name or DEFAULT_ALBUM_NAME).strip(),
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["draft", "publish", "get-link"], default="publish")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--adb-port", type=int, default=DEFAULT_ADB_PORT)
    parser.add_argument("--api-port", type=int, default=DEFAULT_API_PORT)
    parser.add_argument("--title", default=DEFAULT_TITLE)
    parser.add_argument("--body", default=DEFAULT_BODY_MAIN)
    parser.add_argument("--topic", action="append", help="单个话题，可重复传入；支持带 #")
    parser.add_argument("--topic-paste-text", default="")
    parser.add_argument("--cover-image", help="封面图片路径，会排在第一张")
    parser.add_argument("--image", action="append", help="图片路径，可重复传入；第一张为封面")
    parser.add_argument("--remote-album-dir", default=DEFAULT_REMOTE_ALBUM_DIR)
    parser.add_argument("--album-name", default=DEFAULT_ALBUM_NAME)
    args = parser.parse_args()
    spec = build_publish_spec(args)
    runner = Runner(host=args.host, adb_port=args.adb_port, api_port=args.api_port, spec=spec)
    if args.mode == "get-link":
        verify = runner.collect_published_link()
    else:
        ensure_inputs_exist(spec.image_paths)
        runner.set_ime()
        preflight_result = runner.ensure_publish_preflight()
        before_profile = dict(preflight_result.get("profile_before_publish") or {})
        runner.stage_images()
        media_access = runner.verify_staged_images_media_access(len(spec.image_paths))
        runner.launch_post()
        runner.select_images_in_order()
        runner.fill_title_and_body()
        runner.add_topics()
        if args.mode == "draft":
            runner.save_draft()
            verify = {
                **preflight_result,
                "media_access": media_access,
                **runner.open_draft_list_and_verify(),
            }
        else:
            publish_result = runner.publish_note()
            link_result = runner.collect_published_link()
            outcome_result = {
                "before_profile": before_profile,
                "after_profile": {},
                "title_visible_on_profile": None,
                "public_notes_increment": None,
                "verify_warning": "已获取有效链接且点赞/收藏确认成功，跳过个人页二次校验以提升效率",
            }
            verify = {
                **preflight_result,
                "media_access": media_access,
                **publish_result,
                **link_result,
                **outcome_result,
                "success": True,
                "before_profile": before_profile,
                "publish_link": str(link_result.get("note_link") or ""),
            }
    print(
        json.dumps(
            {
            "success": True,
            "mode": args.mode,
            "outdir": str(runner.outdir),
            "publish_spec": {
                "title": spec.title,
                "body": spec.body_main,
                "topics": spec.topics,
                "cover_image_path": str(spec.image_paths[0]) if spec.image_paths else "",
                "image_paths": [str(path) for path in spec.image_paths],
                "album_name": spec.album_name,
                "remote_album_dir": spec.remote_album_dir,
            },
            **verify,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
