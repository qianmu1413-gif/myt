#!/usr/bin/env python3
"""
小红书注册脚本 - 恢复版 optimized 主流程。

目标：
1. 保持当前项目统一正式入口为 optimized。
2. 提供结构化 RESULT_JSON 输出，供流水线解析。
3. 在旧快照仓库里先恢复可运行主链路。
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import signal
import shlex
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))
DEFAULT_LOCAL_CAPTCHA_AI_URL = "http://127.0.0.1:18081/solve"

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(ROOT_DIR / ".env", override=False)


def default_jshook_command() -> str:
    candidate = ROOT_DIR / "jshook.py"
    if not candidate.exists():
        return ""
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(candidate))}"


@contextlib.contextmanager
def _time_limit(seconds: float, label: str):
    if seconds <= 0:
        yield
        return
    if not hasattr(signal, "setitimer") or not hasattr(signal, "SIGALRM"):
        yield
        return

    def _handler(signum, frame):  # pragma: no cover - signal path
        raise TimeoutError(f"{label} timeout after {seconds:.1f}s")

    old_handler = signal.signal(signal.SIGALRM, _handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)

from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.moyunteng_endpoint_resolver import resolve_device_host
from app.services.sms_provider import (
    SMS_PROVIDER_FIVESIM,
    SMS_PROVIDER_GRIZZLY,
    build_sms_client,
    build_xhs_purchase_kwargs,
    normalize_xhs_sms_country,
    resolve_sms_api_key,
    resolve_sms_provider,
    sms_country_label,
    sms_provider_label,
)
from xiaohongshu_account_tracker import collect_and_store_account_record
from xiaohongshu_mobile_common import (
    click_first_existing_text,
    click_bottom_profile_tab,
    ensure_xhs_permissions_pregranted as common_ensure_xhs_permissions_pregranted,
    handle_system_dialogs,
    is_notification_permission_dialog_xml,
    is_photo_permission_dialog_xml,
    is_edit_profile_xml,
    is_home_xml,
    is_own_profile_xml,
    is_profile_xml,
    recover_xhs_navigation_surface,
)

try:
    from rapidocr_onnxruntime import RapidOCR
except Exception:
    RapidOCR = None

try:
    from xhs_captcha_jshook import _extract_prompt as extract_prompt_from_xml, inspect_challenge_payload
except Exception:
    extract_prompt_from_xml = None
    inspect_challenge_payload = None

RESULT_PREFIX = "RESULT_JSON:"
OCR_ENGINE = RapidOCR() if RapidOCR else None
XHS_MAIN_ACTIVITY = "com.xingin.xhs/.index.v2.IndexActivityV2"
COUNTRY_CONFIG = {
    "australia": {
        "search_text": "澳大利亚",
        "dial_code": "+61",
        "display_texts": ["澳大利亚", "Australia"],
        "index_letter": "A",
    },
    "unitedstates": {
        "search_text": "美国",
        "dial_code": "+1",
        "display_texts": ["美国", "United States", "USA", "US"],
        "index_letter": "U",
    },
    "netherlands": {
        "search_text": "荷兰",
        "dial_code": "+31",
        "display_texts": ["荷兰", "Netherlands"],
        "index_letter": "N",
    },
    "england": {
        "search_text": "英国",
        "dial_code": "+44",
        "display_texts": ["英国", "England", "United Kingdom"],
        "index_letter": "U",
    },
    "portugal": {
        "search_text": "葡萄牙",
        "dial_code": "+351",
        "display_texts": ["葡萄牙", "Portugal"],
        "index_letter": "P",
    },
    "france": {
        "search_text": "法国",
        "dial_code": "+33",
        "display_texts": ["法国", "France"],
        "index_letter": "F",
    },
    "morocco": {
        "search_text": "摩洛哥",
        "dial_code": "+212",
        "display_texts": ["摩洛哥", "Morocco"],
        "index_letter": "M",
    },
}

_U2_MODULE = None
_U2_IMPORT_ERROR = None


def require_uiautomator2():
    global _U2_MODULE, _U2_IMPORT_ERROR
    if _U2_MODULE is not None:
        return _U2_MODULE
    if _U2_IMPORT_ERROR is None:
        try:
            import uiautomator2 as u2  # type: ignore
            _U2_MODULE = u2
        except Exception as exc:  # pragma: no cover - optional runtime dependency
            _U2_IMPORT_ERROR = exc
    if _U2_MODULE is None:
        raise RuntimeError(f"uiautomator2 未安装或不可用: {_U2_IMPORT_ERROR}")
    return _U2_MODULE

RATE_LIMIT_MARKERS = [
    '请勿频繁操作',
    '操作过于频繁',
    '发送验证码过多',
    '次数过多',
    '稍后重试',
    '数据异常',
    '行为异常',
    '当前网络异常，请重试看看',
    '安全限制',
    '设备异常',
]

POST_LOGIN_RISK_MARKERS = [
    '安全限制',
    '设备异常',
    '风险插件',
]

SEND_CODE_FAILURE_MARKERS = [
    '验证码发送失败',
    '发送验证码失败',
    '短信验证码发送失败',
    '短信发送失败',
    '获取验证码失败',
    '验证码获取失败',
]


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def emit_result(payload: Dict[str, Any]) -> None:
    print(f"{RESULT_PREFIX}{json.dumps(payload, ensure_ascii=False)}", flush=True)



def detect_screen_texts(d: Any, prefix: str = "xhs_screen") -> List[str]:
    texts: List[str] = []
    try:
        texts.extend(dump for dump in detect_login_error_texts(d, prefix=prefix) if dump)
    except Exception:
        pass
    try:
        xml = d.dump_hierarchy()
        for marker in RATE_LIMIT_MARKERS + ['短信验证码', '验证码', '重新发送']:
            if marker in xml:
                texts.append(marker)
    except Exception:
        pass
    return texts


def detect_rate_limit_error(d: Any) -> Optional[str]:
    texts = detect_screen_texts(d, prefix='xhs_rate_limit')
    for marker in RATE_LIMIT_MARKERS:
        if any(marker in text for text in texts):
            return marker
    return None


def detect_send_code_failure(d: Any) -> Optional[str]:
    """识别“验证码发送失败”这类明确发码失败。

    这类失败不是短信未收到，也不是当前号码要继续等 60 秒；当前号码直接
    取消/挂起，换新号码继续，避免在没有发码的号码上白等。
    """
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ''
    for marker in SEND_CODE_FAILURE_MARKERS:
        if marker in xml_text:
            return marker

    try:
        toast_obj = getattr(d, 'toast', None)
        if toast_obj is not None:
            toast_text = str(toast_obj.get_message(0.2, default='') or '')
            for marker in SEND_CODE_FAILURE_MARKERS:
                if marker in toast_text:
                    return marker
    except Exception:
        pass

    try:
        texts = detect_login_error_texts(d, prefix='xhs_send_code_failure')
    except Exception:
        texts = []
    for marker in SEND_CODE_FAILURE_MARKERS:
        if any(marker in str(text or '') for text in texts):
            return marker
    return None


def is_explicit_send_code_failure_error(error: Any) -> bool:
    text = str(error or '')
    return text.startswith('send_code_failed:') or any(marker in text for marker in SEND_CODE_FAILURE_MARKERS)


def adb_port_to_api_port(adb_port: str) -> int:
    try:
        return int(adb_port) + 1
    except Exception:
        return 0


def resolve_cloud_name_by_adb_port(host_api_url: str, adb_port: str) -> Optional[str]:
    async def _resolve() -> Optional[str]:
        api = MoyuntengHostAPI(host_api_url)
        try:
            payload = await api.list_android_clouds()
            items = api.extract_items(payload)
            for item in items:
                port = item.get('adbPort') or item.get('adb_port') or item.get('adb')
                if str(port or '') == str(adb_port):
                    return str(item.get('name') or '') or None
        finally:
            await api.close()
        return None
    return asyncio.run(_resolve())


def refresh_model_after_rate_limit(cloud_name: str, local_model: str, host_api_url: str) -> bool:
    if not cloud_name or not local_model:
        return False
    async def _refresh() -> bool:
        api = MoyuntengHostAPI(host_api_url)
        try:
            result = await api.switch_android_model(cloud_name, local_model=local_model)
            return bool(result and (result.get('code') in {0, 200} or result.get('success') or 'error' not in result))
        except Exception:
            return False
        finally:
            await api.close()
    return asyncio.run(_refresh())


def clear_xhs_data(d: Any) -> None:
    d.press('home')
    time.sleep(0.5)
    d.shell('am force-stop com.xingin.xhs')
    d.shell('pm clear com.xingin.xhs')
    clear_paths = [
        '/sdcard/Android/data/com.xingin.xhs',
        '/sdcard/Android/obb/com.xingin.xhs',
        '/sdcard/Android/media/com.xingin.xhs',
        '/sdcard/xhs',
        '/sdcard/xiaohongshu',
        '/sdcard/Download/moyunteng_account_profile',
        '/sdcard/upload/xiaohongshu (1).apk',
        '/storage/emulated/0/upload/xiaohongshu (1).apk',
    ]
    for path in clear_paths:
        d.shell(f"rm -rf {shlex.quote(path)}")
    d.shell(f"rm -f {shlex.quote('/data/local/tmp/xiaohongshu (1).apk')}")
    ensure_xhs_permissions_pregranted(d)
    d.press('home')
    time.sleep(1)

def connect_device(serial: str):
    resolved_serial = str(serial or "").strip()
    if ":" in resolved_serial:
        host, _, port_text = resolved_serial.rpartition(":")
        try:
            resolved_host = resolve_device_host(host, int(port_text))
        except Exception:
            resolved_host = host
        resolved_serial = f"{resolved_host}:{port_text}" if resolved_host else str(serial or "").strip()
    u2 = require_uiautomator2()
    last_error: Optional[Exception] = None
    subprocess.run(["adb", "disconnect", resolved_serial], check=False, capture_output=True, text=True)
    deadline = time.time() + 40
    while time.time() < deadline:
        subprocess.run(["adb", "connect", resolved_serial], check=False, capture_output=True, text=True)
        state = subprocess.run(
            ["adb", "-s", resolved_serial, "get-state"],
            check=False,
            capture_output=True,
            text=True,
        )
        output = "\n".join(
            part.strip() for part in (state.stdout, state.stderr) if part and part.strip()
        ).lower()
        if state.returncode == 0 and "device" in output and "offline" not in output:
            try:
                return u2.connect(resolved_serial)
            except Exception as exc:
                last_error = exc
        time.sleep(2)
    if last_error:
        raise last_error
    return u2.connect(resolved_serial)


def reconnect_device_with_recovery(serial: str, cloud_name: str = ''):
    """device offline 时，先尝试重连；如果仍失败，再对云机做一次重启恢复。"""
    try:
        return connect_device(serial)
    except Exception as first_exc:
        log(f"设备重连失败，尝试重启云机后再连: {first_exc}")
        cloud = str(cloud_name or '').strip()
        if cloud:
            try:
                async def _restart() -> None:
                    api = MoyuntengHostAPI(os.environ.get("MYT_HOST_API_URL", "http://127.0.0.1:8000"))
                    try:
                        await api.restart_android_cloud(cloud)
                        await api.wait_for_cloud(cloud, desired_status='running', timeout=180, interval=3.0)
                    finally:
                        await api.close()
                asyncio.run(_restart())
                time.sleep(8)
            except Exception as exc:
                log(f"云机重启恢复失败: {exc}")
        return connect_device(serial)


def device_serial(d: Any) -> str:
    for attr in ("serial", "_serial"):
        value = getattr(d, attr, None)
        if value:
            return str(value)
    return ""


def adb_device_online(serial: str) -> bool:
    if not serial:
        return False
    try:
        state = subprocess.run(
            ["adb", "-s", serial, "get-state"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return False
    output = "\n".join(
        part.strip() for part in (state.stdout, state.stderr) if part and part.strip()
    ).lower()
    return state.returncode == 0 and "device" in output and "offline" not in output


def is_focus_probe_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    markers = [
        "couldn't get focused app",
        "could not get focused app",
        "focused app",
        "mcurrentfocus",
    ]
    return any(marker in text for marker in markers)


def safe_app_current(d: Any, retries: int = 2, timeout_seconds: float = 2.0) -> Dict[str, Any]:
    serial = device_serial(d)
    if serial and not adb_device_online(serial):
        raise RuntimeError(f"device offline: {serial}")
    last_error: Optional[Exception] = None
    for attempt in range(max(1, retries)):
        try:
            with _time_limit(timeout_seconds, "app_current"):
                return d.app_current() or {}
        except Exception as exc:
            last_error = exc
            if not is_focus_probe_error(exc) and not is_device_offline_error(exc) and not isinstance(exc, TimeoutError):
                raise
            if is_device_offline_error(exc):
                raise
            if attempt + 1 >= retries:
                break
            log(f"⚠ 前台焦点暂时不可读，尝试恢复小红书窗口（{attempt + 1}/{retries}）")
            try:
                d.healthcheck()
            except Exception:
                pass
            try:
                d.press("home")
            except Exception:
                pass
            time.sleep(0.5)
            try:
                d.shell(f"am start -n {XHS_MAIN_ACTIVITY}")
            except Exception:
                pass
            time.sleep(1.0)
    return {"package": "", "activity": "unknown", "error": str(last_error or "")}


def is_device_offline_error(exc: Exception) -> bool:
    text = str(exc).lower()
    markers = [
        "device offline",
        "remote end closed connection without response",
        "remotedisconnected",
        "connection aborted",
        "uiautomator",
        "unable to connect",
        "connection reset",
        "timed out",
        "timeoutexpired",
    ]
    return any(marker in text for marker in markers)


def ui_exists(selector: Any, retries: int = 2, delay: float = 0.8) -> bool:
    for attempt in range(retries):
        try:
            with _time_limit(2.5, "selector.exists"):
                return bool(selector.exists)
        except Exception as exc:
            if attempt + 1 >= retries or (not is_device_offline_error(exc) and not isinstance(exc, TimeoutError)):
                return False
            time.sleep(delay)
    return False


def ui_click(selector: Any, retries: int = 2, delay: float = 0.8) -> bool:
    for attempt in range(retries):
        try:
            with _time_limit(2.5, "selector.click"):
                selector.click(timeout=0)
            return True
        except Exception as exc:
            if attempt + 1 >= retries or (not is_device_offline_error(exc) and not isinstance(exc, TimeoutError)):
                return False
            time.sleep(delay)
    return False


def _bounds_center(raw: str) -> Tuple[int, int] | None:
    nums = [int(item) for item in re.findall(r"\d+", str(raw or ""))]
    if len(nums) != 4:
        return None
    x1, y1, x2, y2 = nums
    return ((x1 + x2) // 2, (y1 + y2) // 2)


def click_exact_text_from_xml(d: Any, xml_text: str, labels: List[str]) -> str:
    """Click an exact text/desc match from XML.

    Important for the iOS-style notification permission dialog: `textContains("允许")`
    can match `不允许` and accidentally deny notifications.  Exact XML matching
    keeps the first-run permission path deterministic.

    Respect label priority rather than XML order.  Android photo permission
    dialogs expose 「选择照片和视频」 before 「全部允许」, but our desired default is
    full access, so label-first scanning prevents accidentally choosing partial
    access.
    """
    try:
        root = ET.fromstring(xml_text or "")
    except Exception:
        return ""
    nodes = list(root.iter("node"))
    for label in [str(item) for item in labels]:
        for node in nodes:
            node_text = str(node.attrib.get("text") or "").strip()
            node_desc = str(node.attrib.get("content-desc") or "").strip()
            if node_text != label and node_desc != label:
                continue
            pick = _bounds_center(str(node.attrib.get("bounds") or ""))
            if pick is None:
                continue
            try:
                d.click(*pick)
                time.sleep(1)
                return label
            except Exception:
                continue
    return ""


def _xml_nodes(xml_text: str) -> List[Any]:
    try:
        root = ET.fromstring(xml_text or "")
    except Exception:
        return []
    return list(root.iter("node"))


def _node_label(node: Any) -> str:
    return (
        str(node.attrib.get("text") or "").strip()
        or str(node.attrib.get("content-desc") or "").strip()
    )


def _node_resource_id(node: Any) -> str:
    return str(node.attrib.get("resource-id") or "").strip()


def _node_center(node: Any) -> Tuple[int, int] | None:
    return _bounds_center(str(node.attrib.get("bounds") or ""))


def click_notification_permission_allow_from_xml(d: Any, xml_text: str) -> str:
    """Click only an explicit Allow button on the system notification dialog.

    The first-run notification dialog exposes both 「允许」 and 「不允许」.
    Never use fuzzy matching or blind coordinates here; if XML is abnormal, do
    nothing rather than accidentally denying notifications.

    Some Android permission dialogs put Allow on the right/bottom rather than
    above Deny, so safety is based on exact label/resource-id, not Y position.
    """
    if not is_notification_permission_dialog_xml(xml_text):
        return ""

    nodes = _xml_nodes(xml_text)
    if not nodes:
        return ""

    allow_candidates: List[Tuple[Any, Tuple[int, int], str, str]] = []
    for node in nodes:
        label = _node_label(node)
        resource_id = _node_resource_id(node)
        center = _node_center(node)
        if center is None:
            continue
        if label in {"不允许", "拒绝", "暂不", "稍后"} or "permission_deny_button" in resource_id:
            continue
        if label in {"允许", "允许通知", "开启", "去开启", "打开"} or "permission_allow_button" in resource_id:
            if "permission_deny_button" not in resource_id:
                allow_candidates.append((node, center, resource_id, label))

    if not allow_candidates:
        return ""

    def safe_candidate(item: Tuple[Any, Tuple[int, int], str, str]) -> bool:
        _node, center, resource_id, label = item
        if "permission_allow_button" in resource_id:
            return True
        if label not in {"允许", "允许通知", "开启", "去开启", "打开"}:
            return False
        return True

    safe_candidates = [item for item in allow_candidates if safe_candidate(item)]
    if not safe_candidates:
        return ""

    safe_candidates.sort(
        key=lambda item: (
            0 if "permission_allow_button" in item[2] else 1,
            0 if item[3] in {"允许", "允许通知"} else 1,
            item[1][1],
        )
    )
    _node, center, _resource_id, label = safe_candidates[0]
    try:
        d.click(*center)
        time.sleep(1)
        return label or "允许"
    except Exception:
        return ""


def ensure_login_agreement_checked(d: Any) -> bool:
    selectors = [
        d(description='未选中，同意'),
        d(descriptionContains='未选中'),
    ]
    for selector in selectors:
        if ui_exists(selector):
            if ui_click(selector):
                time.sleep(1)
                log('已勾选登录页协议复选框')
                return True
    agreement_texts = [
        "我已阅读并同意《用户协议》《隐私政策》《未成年人个人信息保护规则》",
        "我已阅读并同意",
    ]
    for text in agreement_texts:
        selector = d(text=text)
        if not ui_exists(selector):
            selector = d(textContains=text)
        if not ui_exists(selector):
            continue
        try:
            info = selector.info or {}
            bounds = info.get("bounds") or {}
            left = int(bounds.get("left", 0))
            top = int(bounds.get("top", 0))
            bottom = int(bounds.get("bottom", 0))
            if left > 20 and bottom > top:
                tap_y = (top + bottom) // 2
                # 6 并发时页面渲染/缩放偶尔会让协议文本的 left 偏右；
                # 原先只点 left-35，容易点到文字空白处，导致验证码已收到但“登录”不生效。
                # 优先点更靠左的复选框区域，再用原偏移兜底。
                for offset in (70, 95, 35, 120):
                    tap_x = max(10, left - offset)
                    try:
                        d.click(tap_x, tap_y)
                        time.sleep(0.6)
                    except Exception:
                        continue
                    if not ui_exists(d(descriptionContains='未选中'), retries=1, delay=0.2):
                        log('已勾选登录页协议复选框')
                        return True
                log('已尝试点击登录页协议复选框')
                return True
        except Exception:
            continue
    return False


def handle_login_agreement_confirm_dialog(d: Any) -> bool:
    """Handle the second agreement confirmation dialog after tapping login."""
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ""
    if "请阅读并同意以下条款" not in xml_text and "同意并继续" not in xml_text:
        return False
    for selector in (d(text="同意并继续"), d(textContains="同意并继续")):
        if ui_exists(selector) and (click_selector_center(d, selector) or ui_click(selector)):
            time.sleep(2)
            log("已处理协议二次确认")
            return True
    try:
        width, height = d.window_size()
    except Exception:
        width, height = 1080, 2340
    for x, y in ((width // 2, int(height * 0.60)), (width // 2, int(height * 0.64))):
        try:
            d.click(x, y)
            time.sleep(2)
            log("已处理协议二次确认")
            return True
        except Exception:
            continue
    return False


def tap_login_submit_button(d: Any) -> bool:
    """Tap the login/submit button, including pages where text itself is not clickable."""
    dismiss_runtime_permissions(d, timeout_seconds=1.0)
    ensure_login_agreement_checked(d)
    selectors = [
        d(text="登录", className="android.widget.Button"),
        d(text="验证并登录", className="android.widget.Button"),
        d(text="登录"),
        d(text="验证并登录"),
    ]
    for selector in selectors:
        if not ui_exists(selector):
            continue
        try:
            info = selector.info or {}
        except Exception:
            info = {}
        text_value = str(info.get("text") or "")
        class_name = str(info.get("className") or "")
        clicked = False
        if text_value in ("登录", "验证并登录") and class_name == "android.widget.TextView":
            if _tap_send_button_container(d, info):
                clicked = True
        if not clicked and (click_selector_center(d, selector) or ui_click(selector)):
            clicked = True
        if clicked:
            time.sleep(1)
            handle_login_agreement_confirm_dialog(d)
            return True
    return False


def submit_login_and_wait_for_transition(d: Any, *, timeout_seconds: float = 16.0) -> Dict[str, Any]:
    """After an SMS code is filled, tap login and wait until the page truly changes."""
    clicked = tap_login_submit_button(d)
    deadline = time.time() + max(timeout_seconds, 4.0)
    saw_sms_stage = False
    last_activity = ""
    while time.time() < deadline:
        handle_system_dialogs(d, timeout=0.6)
        handle_login_agreement_confirm_dialog(d)
        dismiss_post_login_risk_prompt(d, timeout_seconds=1.0)
        handle_post_login_onboarding(d, timeout_seconds=1.0)
        current = safe_app_current(d)
        last_activity = str(current.get("activity") or "")
        if "Index" in last_activity or ui_exists(d(text="我")) or ui_exists(d(description="我")):
            return {"clicked": clicked, "state": "home", "activity": last_activity}
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if is_home_xml(xml_text) or is_profile_xml(xml_text) or is_edit_profile_xml(xml_text):
            return {"clicked": clicked, "state": "home", "activity": last_activity}
        if _post_login_onboarding_visible(xml_text, last_activity):
            continue
        if birthday_gate_visible(d):
            if complete_birthday_gate(d):
                return {"clicked": clicked, "state": "home", "activity": last_activity}
            return {"clicked": clicked, "state": "birthday_failed", "activity": last_activity}
        texts = detect_login_error_texts(d, prefix="xhs_sms_submit_state")
        if any(any(marker in text for marker in POST_LOGIN_RISK_MARKERS) for text in texts):
            if dismiss_post_login_risk_prompt(d, timeout_seconds=1.0):
                continue
        if texts_look_like_logged_in_home(texts):
            return {
                "clicked": clicked,
                "state": "login_likely",
                "activity": last_activity,
                "texts": texts,
            }
        if texts and any(
            marker in " | ".join(texts)
            for marker in ("验证码错误", "验证码已失效", "验证码已过期", "验证码不正确", "账号异常", "操作频繁", "请求频繁")
        ):
            return {
                "clicked": clicked,
                "state": "hard_error",
                "activity": last_activity,
                "texts": texts,
            }
        if is_sms_code_stage(d):
            saw_sms_stage = True
            if not clicked:
                clicked = tap_login_submit_button(d)
            time.sleep(1.0)
            continue
        if "LoginActivity" in last_activity and saw_sms_stage:
            if not clicked:
                clicked = tap_login_submit_button(d)
            time.sleep(1.0)
            continue
        time.sleep(0.8)
    return {
        "clicked": clicked,
        "state": "sms_page_still_active" if saw_sms_stage else "timeout",
        "activity": last_activity or "unknown",
    }


def click_selector_center(d: Any, selector: Any) -> bool:
    try:
        info = selector.info or {}
        bounds = info.get("bounds") or {}
        left = int(bounds.get("left", 0))
        top = int(bounds.get("top", 0))
        right = int(bounds.get("right", 0))
        bottom = int(bounds.get("bottom", 0))
        if right > left and bottom > top:
            d.click((left + right) // 2, (top + bottom) // 2)
            return True
    except Exception:
        return False
    return False


def safe_selector_len(selector: Any, default: int = 0, retries: int = 1, delay_seconds: float = 0.25) -> int:
    """uiautomator2 偶发返回空响应会让 len(selector) 抛 JSONDecodeError。

    这种通常是 atx/uiautomator 服务瞬断，不应该让注册主流程直接失败。
    """
    last_error: Optional[Exception] = None
    for attempt in range(max(1, retries)):
        try:
            with _time_limit(1.5, "selector.count"):
                return len(selector)
        except Exception as exc:
            last_error = exc
            if not is_device_offline_error(exc) and not isinstance(exc, TimeoutError):
                break
            time.sleep(delay_seconds)
    if last_error is not None:
        log(f"UI 元素计数失败，按 {default} 处理并继续恢复流程: {last_error}")
    return default


def edit_text_count(d: Any, default: int = 0, retries: int = 2) -> int:
    return safe_selector_len(d(className='android.widget.EditText'), default=default, retries=retries)


def tap_if_bounds(d: Any, bounds: Dict[str, Any], label: str = "") -> bool:
    try:
        left = int(bounds.get("left", 0))
        top = int(bounds.get("top", 0))
        right = int(bounds.get("right", 0))
        bottom = int(bounds.get("bottom", 0))
        if right > left and bottom > top:
            d.click((left + right) // 2, (top + bottom) // 2)
            if label:
                log(label)
            return True
    except Exception:
        return False
    return False


def tap_halfwelcome_phone_login(d: Any) -> bool:
    dismiss_runtime_permissions(d, timeout_seconds=1.0)
    selector = d(text='手机号登录')
    if ui_exists(selector):
        try:
            info = selector.info or {}
            bounds = info.get("bounds") or {}
            top = int(bounds.get("top", 0))
            bottom = int(bounds.get("bottom", 0))
            if bottom > top:
                center_y = (top + bottom) // 2
                # HalfWelcome 上真正可点击的是整行按钮容器，不是文本本身。
                # 固定点击行中部比点文字更稳。
                d.click(540, center_y)
                return True
        except Exception:
            pass
    # 固定分辨率 1080x2340 下，手机号登录按钮中心稳定落在这一带。
    try:
        d.click(540, 1590)
        return True
    except Exception:
        return False


def tap_other_login_entry(d: Any) -> bool:
    dismiss_runtime_permissions(d, timeout_seconds=1.0)
    selectors = [
        d(text='其他登录方式'),
        d(description='其他登录方式'),
        d(textContains='其他登录'),
        d(descriptionContains='其他登录'),
    ]
    for selector in selectors:
        if ui_exists(selector) and ui_click(selector):
            return True

    # 部分欢迎页把文字画在自定义控件里，uiautomator 看不到文本。
    # 1080x2340 机型上入口通常在底部按钮区，按高概率位置从下往上兜底。
    for x, y in ((540, 2050), (540, 1940), (540, 1810)):
        try:
            d.click(x, y)
            return True
        except Exception:
            continue
    return False


def recover_from_foreign_foreground(d: Any, current: Optional[Dict[str, Any]] = None) -> bool:
    """登录流程只允许在小红书/系统权限/魔云腾清理页内操作。

    微博 SSO 的 activity 也叫 SSOLoginActivity，不能只凭 LoginActivity
    判断为小红书登录页；一旦跑到第三方 App，先关掉再重新拉起小红书。
    """
    current = current or safe_app_current(d)
    package = str(current.get('package') or '').strip()
    activity = str(current.get('activity') or '').strip()
    allowed_packages = {
        'com.xingin.xhs',
        'com.android.permissioncontroller',
        'com.android.settings',
        'com.android.systemui',
        'com.android.ext',
    }
    if not package or package in allowed_packages:
        return False
    log(f'检测到前台跑到非小红书应用，关闭后重新拉起小红书: {package}/{activity}')
    safe_adb_shell(d, f'am force-stop {package}', retries=1, delay_seconds=0.2)
    safe_adb_shell(d, 'am force-stop com.xingin.xhs', retries=1, delay_seconds=0.2)
    ensure_xhs_permissions_pregranted(d)
    safe_adb_shell(d, f'am start -n {XHS_MAIN_ACTIVITY}', retries=3, delay_seconds=1.0)
    time.sleep(5)
    return True


def tap_index_go_login(d: Any) -> bool:
    dismiss_runtime_permissions(d, timeout_seconds=1.0)
    # 首页底部登录横幅里“去登录/登录发现更多精彩”文字本身不可点击，
    # 需要点整条横幅的中间区域。
    for text_label in ('登录发现更多精彩', '去登录'):
        selector = d(text=text_label)
        if not ui_exists(selector):
            continue
        try:
            info = selector.info or {}
            bounds = info.get("bounds") or {}
            top = int(bounds.get("top", 0))
            bottom = int(bounds.get("bottom", 0))
            if bottom > top:
                center_y = (top + bottom) // 2
                d.click(540, center_y)
                return True
        except Exception:
            continue
    for x, y in ((540, 2090), (540, 1980), (540, 1850)):
        try:
            d.click(x, y)
            return True
        except Exception:
            continue
    return False


def _click_profile_tab_or_login_banner(d: Any) -> bool:
    """Fast path from home/navigation surface to a login entry."""
    try:
        handle_system_dialogs(d, timeout=0.8)
    except Exception:
        pass
    try:
        if tap_index_go_login(d):
            log('去登录')
            time.sleep(1.2)
            return True
    except Exception:
        pass
    try:
        # Coordinate fallback is only enabled after bottom navigation is positively
        # identified, so this should not click into random feed notes.
        if click_bottom_profile_tab(d, allow_coordinate_fallback=True):
            log('底部导航: 我')
            time.sleep(1.0)
            return True
    except Exception:
        pass
    return False


def handle_popups(d: Any) -> List[str]:
    handled: List[str] = []
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ''
    notification_markers = [
        '打开通知',
        '要允许“小红书”向您发送通知吗',
        '向您发送通知吗',
        '发送通知',
        '允许通知',
    ]
    if any(marker in xml_text for marker in notification_markers):
        if '打开通知' in xml_text and '确认' in xml_text:
            clicked = click_exact_text_from_xml(d, xml_text, ['确认'])
            if clicked:
                handled.append('打开通知:确认')
                more = dismiss_runtime_permissions(d, timeout_seconds=4.0)
                handled.extend(more)
                return handled
        clicked = click_notification_permission_allow_from_xml(d, xml_text)
        if not clicked:
            # 通知权限只允许点击明确正向按钮，不能走“暂不/以后再说/不允许”兜底。
            clicked = click_exact_text_from_xml(d, xml_text, ['允许', '允许通知'])
        if clicked:
            handled.append(f'通知权限:{clicked}')
            return handled
        # 通知弹窗未点到正向按钮时直接返回，不继续执行通用弹窗逻辑，
        # 避免误点“暂不/不允许”。
        return handled
    if ui_exists(d(text='个人信息保护提示')) or ui_exists(d(textContains='个人信息保护提示')):
        if ui_exists(d(text='同意')) and ui_click(d(text='同意')):
            time.sleep(1)
            handled.append('个人信息保护提示:同意')
            return handled
    for text in ["确认", "同意并继续", "以后再说", "暂不", "好的"]:
        if ui_exists(d(text=text)) and ui_click(d(text=text)):
            time.sleep(1)
            handled.append(text)
    return handled


def dismiss_runtime_permissions(d: Any, timeout_seconds: float = 12.0) -> List[str]:
    handled: List[str] = []
    deadline = time.time() + timeout_seconds
    permission_texts = [
        "允许",
        "允许通知",
        "仅在使用中允许",
        "始终允许",
        "确定",
        "确认",
    ]
    notification_permission_positive_texts = ["允许", "允许通知"]
    while time.time() < deadline:
        current = safe_app_current(d)
        activity = str(current.get("activity") or "")
        package = str(current.get("package") or "")
        if "WebViewActivityV2" in activity:
            break
        permission_context = (
            "GrantPermissionsActivity" in activity
            or "permissioncontroller" in package.lower()
            or package in {"com.android.permissioncontroller", "com.google.android.permissioncontroller"}
        )
        if not permission_context:
            try:
                xml_text = d.dump_hierarchy()
            except Exception:
                xml_text = ""
            if "向您发送通知吗" not in xml_text and "允许通知" not in xml_text and "发送通知" not in xml_text:
                break
        else:
            xml_text = ""
        if not permission_context and xml_text:
            permission_context = True
        if not permission_context:
            break
        hit = False
        if not xml_text:
            try:
                xml_text = d.dump_hierarchy()
            except Exception:
                xml_text = ""
        is_notification_dialog = any(
            marker in xml_text for marker in ["向您发送通知吗", "允许通知", "发送通知", "通知权限"]
        )
        clicked = click_notification_permission_allow_from_xml(d, xml_text)
        if not clicked:
            clicked = click_exact_text_from_xml(
                d,
                xml_text,
                notification_permission_positive_texts if is_notification_dialog else permission_texts,
            )
        if clicked:
            handled.append(clicked)
            hit = True
        if hit:
            continue
        if "GrantPermissionsActivity" not in activity:
            break
        time.sleep(1)
    return handled


def enable_notification_permission_if_needed(d: Any, timeout_seconds: float = 10.0) -> bool:
    deadline = time.time() + timeout_seconds
    toggled = False
    keywords = ["允许通知", "通知", "显示通知", "接收通知", "开启通知"]
    while time.time() < deadline:
        current = safe_app_current(d)
        activity = str(current.get("activity") or "")
        package = str(current.get("package") or "")
        if "Settings$AppNotificationSettingsActivity" not in activity and package != "com.android.settings":
            break
        for text in keywords:
            if ui_exists(d(text=text)) and ui_click(d(text=text)):
                toggled = True
                time.sleep(1)
                break
            if ui_exists(d(textContains=text)) and ui_click(d(textContains=text)):
                toggled = True
                time.sleep(1)
                break
        switched = False
        for class_name in ("android.widget.Switch", "android.widget.CheckBox"):
            for index in range(3):
                selector = d(className=class_name, instance=index)
                if not ui_exists(selector, retries=1, delay=0.2):
                    continue
                try:
                    checked = bool(selector.info.get("checked"))
                except Exception:
                    checked = None
                if checked is False:
                    if ui_click(selector, retries=1, delay=0.2):
                        toggled = True
                        switched = True
                        time.sleep(1)
                        break
            if switched:
                break
        d.press('back')
        time.sleep(1.5)
        break
    return toggled


def recover_from_agreement_page(d: Any) -> bool:
    markers = [
        "小红书用户服务协议",
        "用户服务协议",
        "English Version",
        "特别提示",
    ]
    for _ in range(2):
        if any(ui_exists(d(text=text)) for text in markers) or any(ui_exists(d(textContains=text)) for text in markers):
            log("检测到进入服务协议页，返回上一页继续登录")
            d.press("back")
            time.sleep(2)
            continue
        return False
    return True


def recover_from_ext_cleanup_page(d: Any) -> bool:
    current = safe_app_current(d)
    activity = str(current.get('activity') or '')
    package = str(current.get('package') or '')
    markers = ['清理App缓存', '立即清理', '强效清理', '指定清理路径']
    on_ext_page = package == 'com.android.ext' or 'AppClearActivity' in activity or 'FunctionMenuActivity' in activity
    if not on_ext_page:
        on_ext_page = any(ui_exists(d(text=text)) for text in markers)
    if not on_ext_page:
        return False
    log('检测到魔云腾清缓存页，返回桌面并关闭 com.android.ext 后继续')
    try:
        d.press('back')
        time.sleep(1)
    except Exception:
        pass
    d.press('home')
    time.sleep(1)
    try:
        d.shell('am force-stop com.android.ext')
    except Exception:
        pass
    time.sleep(1)
    return True


def prepare_phone_login_page(
    d: Any,
    country_meta: Dict[str, Any],
    interactive: bool = False,
    captcha_solver: str = '',
    jshook_command: str = '',
) -> Tuple[bool, str]:
    ensure_device_awake_unlocked(d)
    if return_to_phone_input_page(d, country_meta):
        ensure_login_agreement_checked(d)
        return True, 'ok'

    ok, reason = navigate_to_phone_login(
        d,
        interactive=interactive,
        captcha_solver=captcha_solver,
        jshook_command=jshook_command,
    )
    if not ok:
        return False, reason
    if reason == 'sms_page' or is_sms_code_stage(d) or edit_text_count(d, retries=3) >= 2:
        return True, 'sms_page'

    if phone_login_has_country(d, country_meta):
        ensure_login_agreement_checked(d)
        return True, 'ok'

    log(f"切换国家: {country_meta['search_text']}")
    if not select_country(d, country_meta):
        return False, f"未找到国家: {country_meta['search_text']}"
    ensure_login_agreement_checked(d)
    return True, 'ok'


def clear_edit_text(d: Any, index: int) -> bool:
    inputs = d(className="android.widget.EditText")
    if safe_selector_len(inputs, default=0, retries=3) <= index:
        return False
    inputs[index].click()
    time.sleep(0.2)
    try:
        inputs[index].clear_text()
    except Exception:
        inputs[index].set_text("")
    time.sleep(0.2)
    return True


def set_edit_text(d: Any, index: int, value: str) -> bool:
    inputs = d(className="android.widget.EditText")
    if safe_selector_len(inputs, default=0, retries=3) <= index:
        return False
    clear_edit_text(d, index)
    inputs = d(className="android.widget.EditText")
    if safe_selector_len(inputs, default=0, retries=3) <= index:
        return False
    inputs[index].click()
    time.sleep(0.2)
    inputs[index].set_text(value)
    time.sleep(0.6)
    return True


def safe_adb_shell(d: Any, command: str, retries: int = 3, delay_seconds: float = 1.5) -> bool:
    """Run an adb shell command with short retries for transient `closed` errors."""
    last_error = ''
    for attempt in range(1, max(1, retries) + 1):
        try:
            d.shell(command)
            return True
        except Exception as exc:
            last_error = str(exc).strip() or exc.__class__.__name__
            if attempt < retries:
                time.sleep(delay_seconds)
                continue
    log(f"ADB 命令失败，已跳过本次命令: {command} ({last_error})")
    return False


def ensure_xhs_permissions_pregranted(d: Any) -> bool:
    """Best-effort pre-grant before first XHS launch to avoid permission popups."""
    try:
        return bool(common_ensure_xhs_permissions_pregranted(d))
    except Exception:
        return False


def ensure_device_awake_unlocked(d: Any) -> None:
    """Best-effort recovery when the cloud phone is on lock screen / notification shade."""
    for command in (
        "input keyevent KEYCODE_WAKEUP",
        "wm dismiss-keyguard",
        "cmd statusbar collapse",
    ):
        safe_adb_shell(d, command, retries=2, delay_seconds=0.5)
    time.sleep(0.3)


def stabilize_device_before_next_job(serial: str, cloud_name: str = ''):
    """单坑连续跑任务时，进入下一轮前先做一次稳定化，降低第二个/第五个任务直接 offline 的概率。"""
    log("开始执行下一任务前的设备稳定检查")
    device = reconnect_device_with_recovery(serial, cloud_name)
    ensure_device_awake_unlocked(device)
    try:
        device.healthcheck()
    except Exception:
        pass
    time.sleep(2.5)
    return device


def detect_login_error_texts(d: Any, prefix: str = "xhs_login_state") -> List[str]:
    if OCR_ENGINE is None:
        return []
    screenshot_path = f"/tmp/{prefix}.png"
    d.screenshot(screenshot_path)
    result, _ = OCR_ENGINE(screenshot_path)
    if not result:
        return []
    return [item[1] for item in result]


def texts_look_like_logged_in_home(texts: List[str]) -> bool:
    joined = " | ".join(str(text or "").strip() for text in texts if str(text or "").strip())
    if not joined:
        return False
    hard_error_markers = [
        "验证码错误",
        "验证码已失效",
        "验证码已过期",
        "验证码不正确",
        "账号异常",
        "登录失败",
        "操作频繁",
        "请求频繁",
        "手机号格式",
        "请输入验证码",
    ]
    if any(marker in joined for marker in hard_error_markers):
        return False
    tab_markers = ["首页", "消息", "我"]
    feed_markers = ["关注", "发现", "同城", "推荐", "视频", "直播"]
    tab_count = sum(1 for marker in tab_markers if marker in joined)
    feed_count = sum(1 for marker in feed_markers if marker in joined)
    return tab_count >= 2 and feed_count >= 1


def selector_enabled(selector: Any) -> bool:
    try:
        info = selector.info or {}
        return bool(info.get("enabled", True))
    except Exception:
        return False


def birthday_gate_visible(d: Any) -> bool:
    return (
        ui_exists(d(text='您的生日是哪天？'))
        or ui_exists(d(textContains='您的生日是哪天'))
        or ui_exists(d(text='加入社区需提供您的出生日期。'))
        or ui_exists(d(text='填写生日'))
    )


def dismiss_birthday_exit_confirm(d: Any) -> bool:
    if not (ui_exists(d(text='确认要退出吗？')) or ui_exists(d(textContains='确认要退出'))):
        return False
    if ui_exists(d(text='填写生日')) and ui_click(d(text='填写生日')):
        time.sleep(0.8)
        return True
    return False


def birthday_confirm_visible(d: Any) -> bool:
    return (
        ui_exists(d(text='确认'))
        and (ui_exists(d(textContains='您的生日是')) or ui_exists(d(textContains='出生日期')))
    )


def birthday_invalid_age_visible(d: Any) -> bool:
    return ui_exists(d(textContains='根据您填写的年龄')) or ui_exists(d(textContains='无法进行下一步'))


def set_adult_birthday(d: Any) -> None:
    # 默认值通常是当天日期，且会被判定为未成年人。
    # 向下滚动年份列约 7~8 次可稳定落到 1990s~2000s，满足成年校验。
    year_x = 284
    month_x = 534
    day_x = 789
    for _ in range(8):
        try:
            d.swipe(year_x, 1100, year_x, 1460, 0.10)
            time.sleep(0.12)
        except Exception:
            continue
    for x in (month_x, day_x):
        try:
            d.swipe(x, 1120, x, 1260, 0.08)
            time.sleep(0.12)
        except Exception:
            continue


def complete_birthday_gate(d: Any, timeout_seconds: float = 18.0) -> bool:
    deadline = time.time() + timeout_seconds
    adult_birthday_set = False
    while time.time() < deadline:
        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        if 'Index' in activity or ui_exists(d(text='我')) or ui_exists(d(description='我')):
            return True

        if dismiss_birthday_exit_confirm(d):
            continue

        if birthday_invalid_age_visible(d):
            return False

        if birthday_confirm_visible(d):
            if not click_selector_center(d, d(text='确认')):
                ui_click(d(text='确认'))
            time.sleep(2.5)
            continue

        if not birthday_gate_visible(d):
            # 已离开生日页，继续后续流程。
            return True

        next_selector = d(text='下一步')
        if not adult_birthday_set:
            set_adult_birthday(d)
            adult_birthday_set = True
            time.sleep(0.6)
            next_selector = d(text='下一步')
        elif not ui_exists(next_selector) or not selector_enabled(next_selector):
            set_adult_birthday(d)
            time.sleep(0.6)
            next_selector = d(text='下一步')

        if ui_exists(next_selector):
            if not click_selector_center(d, next_selector):
                ui_click(next_selector)
            time.sleep(2.5)
            continue

        time.sleep(0.8)
    return False


def dismiss_post_login_risk_prompt(d: Any, timeout_seconds: float = 6.0) -> bool:
    deadline = time.time() + timeout_seconds
    handled = False
    while time.time() < deadline:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ''
        if not any(marker in xml_text for marker in POST_LOGIN_RISK_MARKERS):
            return handled
        clicked = click_first_existing_text(d, ['知道了', '确定', '我知道了'], timeout=0.8)
        if not clicked:
            for text in ('知道了', '确定'):
                if ui_exists(d(textContains=text)) and ui_click(d(textContains=text)):
                    clicked = text
                    break
        if not clicked:
            try:
                d.press('back')
            except Exception:
                pass
        handled = True
        time.sleep(1.0)
    return handled


def _post_login_onboarding_visible(xml_text: str, activity: str) -> bool:
    markers = [
        "你的性别是",
        "让首页更懂你",
        "先选4个感兴趣的领域吧",
        "选择你的兴趣",
        "感兴趣",
        "隐私和协议",
        "我知道了",
        "完善资料",
    ]
    if any(marker in xml_text for marker in markers):
        return True
    onboarding_activities = ["Gender", "Interest", "Onboarding", "Guide", "Newcomer"]
    return any(marker in str(activity or "") for marker in onboarding_activities)


def handle_post_login_onboarding(d: Any, timeout_seconds: float = 8.0) -> bool:
    deadline = time.time() + timeout_seconds
    handled = False
    while time.time() < deadline:
        current = safe_app_current(d)
        activity = str(current.get("activity") or "").strip()
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""

        if not _post_login_onboarding_visible(xml_text, activity):
            return handled

        clicked = False
        if any(marker in xml_text for marker in ["隐私和协议", "我知道了", "继续即表示您同意"]):
            clicked = bool(click_first_existing_text(d, ["我知道了", "知道了", "确定"], timeout=0.8))
        if not clicked and "跳过" in xml_text and any(
            marker in xml_text for marker in ["你的性别是", "让首页更懂你", "先选4个感兴趣的领域吧", "选择你的兴趣", "感兴趣"]
        ):
            clicked = bool(click_first_existing_text(d, ["跳过"], timeout=0.8))
        if not clicked and any(marker in xml_text for marker in ["你的性别是", "让首页更懂你", "先选4个感兴趣的领域吧"]):
            try:
                d.press("back")
                clicked = True
            except Exception:
                clicked = False
        handled = handled or clicked
        time.sleep(1.0 if clicked else 0.6)
    return handled


def wait_for_xhs_ready_without_restart(d: Any, timeout_seconds: float = 8.0) -> bool:
    """小红书在前台但页面未稳定时，优先等待而不是立刻 force-stop 重启。"""
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            current = safe_app_current(d)
            package = str(current.get("package") or "").strip()
            activity = str(current.get("activity") or "").strip()
        except Exception:
            package = ""
            activity = ""
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if package == "com.xingin.xhs":
            if is_home_xml(xml_text) or is_profile_xml(xml_text) or is_edit_profile_xml(xml_text):
                return True
            if _post_login_onboarding_visible(xml_text, activity) or "加载中" in xml_text or "请稍候" in xml_text:
                handle_system_dialogs(d, timeout=1.0)
                handle_post_login_onboarding(d, timeout_seconds=2.0)
                time.sleep(1.0)
                continue
            if "IndexActivityV2" in activity or "LoginActivity" in activity or "WelcomeActivity" in activity:
                handle_system_dialogs(d, timeout=1.0)
                time.sleep(1.0)
                continue
        time.sleep(0.8)
    return False


def extract_captcha_prompt_from_ocr(screenshot_path: str) -> Optional[str]:
    if OCR_ENGINE is None:
        return None
    try:
        result, _ = OCR_ENGINE(screenshot_path)
    except Exception:
        return None
    texts = [str(item[1]).strip() for item in (result or []) if len(item) > 1 and str(item[1]).strip()]
    if not texts:
        return None
    ignore = {"安全验证", "反馈", "换一换", "验证", "题库加载中...", "手机号登录", "其他登录方式", "验证并登录", "获取验证码", "登录"}
    ignore_fragments = ("电池电量为百分之", "电池电量", "信号强度", "运营商", "时间", "上午", "下午", "未注册的手机号登录成功后将自动注册", "登录成功后将自动注册")

    def _bad_candidate(value: str) -> bool:
        candidate = value.strip()
        if not candidate:
            return True
        if candidate in ignore:
            return True
        if any(fragment in candidate for fragment in ignore_fragments):
            return True
        if re.fullmatch(r"\d{1,2}:\d{2}", candidate):
            return True
        if re.fullmatch(r"[\+\d\s\-]{5,}", candidate):
            return True
        if re.fullmatch(r"[A-Za-z]", candidate):
            return True
        if candidate in {"D", "P"}:
            return True
        if len(candidate) <= 2:
            return True
        return False

    for idx, text in enumerate(texts):
        if "选择最符合描述的2张图片" in text:
            for candidate in texts[idx + 1:]:
                value = candidate.strip()
                if _bad_candidate(value):
                    continue
                return value
    for candidate in texts:
        value = candidate.strip()
        if not _bad_candidate(value) and "图片" not in value:
            return value
    return None


def captcha_prompt_is_loading(prompt: str) -> bool:
    value = str(prompt or '').strip()
    return any(marker in value for marker in ['题库加载中', '题库更新中', '题库更新', '加载中', '正在加载', '请稍等'])


def captcha_payload_has_visible_challenge_marker(payload: Dict[str, Any]) -> bool:
    screen = payload.get('screen') or {}
    xml_text = str(screen.get('hierarchy_xml') or '').strip()
    markers = [
        '安全验证',
        '选择最符合描述的2张图片',
        'content-desc="图片1"',
        'content-desc="图片2"',
        'content-desc="验证"',
        'text="验证"',
        '换一换',
        '题库加载中',
        '题库更新中',
        '题库更新',
        '加载中',
        '正在加载',
        '请稍等',
    ]
    return any(marker in xml_text for marker in markers)


def detect_captcha_loading_markers(payload: Dict[str, Any]) -> List[str]:
    hits: List[str] = []
    prompt = str(payload.get('prompt') or '').strip()
    if captcha_prompt_is_loading(prompt):
        hits.append(prompt)

    screen = payload.get('screen') or {}
    xml_text = str(screen.get('hierarchy_xml') or '').strip()
    for marker in ['题库加载中', '题库更新中', '题库更新', '加载中', '正在加载', '请稍等']:
        if marker in xml_text and marker not in hits:
            hits.append(marker)

    screenshot_path = str(screen.get('screenshot_path') or '').strip()
    if OCR_ENGINE is not None and screenshot_path and Path(screenshot_path).exists():
        try:
            result, _ = OCR_ENGINE(screenshot_path)
        except Exception:
            result = []
        for item in result or []:
            if len(item) <= 1:
                continue
            text = str(item[1]).strip()
            if text and any(marker in text for marker in ['题库加载中', '题库更新中', '题库更新', '加载中', '正在加载', '请稍等']) and text not in hits:
                hits.append(text)
    return hits


def captcha_payload_is_ready(payload: Dict[str, Any]) -> Tuple[bool, str]:
    prompt = str(payload.get('prompt') or '').strip()

    loading_hits = detect_captcha_loading_markers(payload)
    screen = payload.get('screen') or {}
    xml_text = str(screen.get('hierarchy_xml') or '').strip()

    # 有些验证码实际已经显示出图片宫格和“验证”按钮，但页面/无障碍树里仍残留
    # “题库加载中”。旧逻辑会因此一直等待，导致明明出现图片验证码却不调用 AI。
    # 这里先看结构化分析：只要宫格、验证按钮、题目都齐，就直接进入求解。
    if inspect_challenge_payload is not None:
        try:
            analysis = inspect_challenge_payload(payload)
        except Exception:
            analysis = {}
        analysis_prompt = str(analysis.get('prompt') or '').strip()
        visible_grid_ready = (
            bool(analysis.get('challenge_detected'))
            and int(analysis.get('tile_bounds_count') or 0) >= 4
            and bool(analysis.get('verify_bounds_detected'))
        )
        if (
            visible_grid_ready
            and analysis_prompt
            and not captcha_prompt_is_loading(analysis_prompt)
        ):
            return True, analysis_prompt or 'ready'
        if captcha_prompt_is_loading(analysis_prompt):
            return False, analysis_prompt or '题库加载中...'
        if analysis.get('ready'):
            return True, analysis_prompt or 'ready'
        if (
            analysis.get('challenge_detected')
            and not analysis.get('loading_texts')
            and (
                int(analysis.get('tile_bounds_count') or 0) >= 4
                or bool(analysis.get('verify_bounds_detected'))
                or bool(analysis_prompt)
            )
        ):
            return True, analysis_prompt or 'ready'

    if captcha_prompt_is_loading(prompt):
        # 如果只是残留 loading 字样，但结构上已经是完整图片题，上面会提前返回 ready。
        return False, prompt or '题库加载中...'

    if loading_hits:
        return False, loading_hits[0]

    if (
        'content-desc="图片1"' in xml_text
        and ('content-desc="验证"' in xml_text or 'text="验证"' in xml_text)
    ):
        return True, prompt or 'ready'
    if '选择最符合描述的2张图片' in xml_text and '安全验证' in xml_text and not loading_hits:
        return True, prompt or 'ready'
    return False, prompt or '当前验证码页面尚未渲染完成'


def wait_for_captcha_payload_ready(
    d: Any,
    timeout_seconds: float = 45.0,
    poll_interval_seconds: float = 2.5,
) -> Tuple[bool, str]:
    deadline = time.time() + max(timeout_seconds, poll_interval_seconds)
    last_reason = '当前验证码页面尚未渲染完成'
    blank_polls = 0
    blank_recovery_polls = max(3, int(os.environ.get('XHS_CAPTCHA_BLANK_RECOVERY_POLLS', '5') or '5'))
    while time.time() < deadline:
        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        if 'WalifyReactActivity' not in activity and not ui_exists(d(text='安全验证')) and not ui_exists(d(textContains='安全验证')):
            return False, '已离开安全验证页'

        try:
            payload = build_captcha_payload(d, prefix='xhs_captcha_wait')
        except Exception as exc:
            last_reason = f'验证码截图失败: {exc}'
            log(last_reason)
            time.sleep(poll_interval_seconds)
            continue
        ready, reason = captcha_payload_is_ready(payload)
        if ready:
            return True, reason
        last_reason = reason or last_reason
        visible_challenge = captcha_payload_has_visible_challenge_marker(payload)
        if (
            'WalifyReactActivity' in activity
            and not visible_challenge
        ):
            blank_polls += 1
            if blank_polls >= blank_recovery_polls:
                return False, '验证码空白加载超时'
        else:
            blank_polls = 0
        if captcha_prompt_is_loading(last_reason):
            time.sleep(poll_interval_seconds)
            continue
        time.sleep(poll_interval_seconds)
    return False, last_reason


def build_captcha_payload(d: Any, prefix: str = "xhs_captcha") -> Dict[str, Any]:
    screenshot_file = Path(tempfile.gettempdir()) / f"{prefix}_{int(time.time() * 1000)}.png"
    xml_text = d.dump_hierarchy()
    d.screenshot(str(screenshot_file))
    payload = {
        "screen": {
            "screenshot_path": str(screenshot_file),
            "hierarchy_xml": xml_text,
        }
    }
    prompt = None
    if extract_prompt_from_xml is not None:
        try:
            prompt = str(extract_prompt_from_xml(xml_text) or '').strip() or None
        except Exception:
            prompt = None
    if not prompt:
        prompt = extract_captcha_prompt_from_ocr(str(screenshot_file))
    # OCR 有时会把已显示图片验证码上的残留“题库加载中”当成题目；
    # 不把这种 loading 文案作为 prompt 传给 jshook，避免后续被误判未就绪。
    if prompt and captcha_prompt_is_loading(prompt):
        prompt = None
    if prompt:
        payload["prompt"] = prompt
    return payload


def run_jshook_solver(command: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if not command.strip():
        return {"success": False, "error": "未配置 jshook command"}
    command_args = shlex.split(command)
    if not command_args:
        return {"success": False, "error": "未配置 jshook command"}
    timeout_seconds = max(8.0, float(os.environ.get("XHS_JSHOOK_TIMEOUT_SECONDS", "90") or "90"))
    env = os.environ.copy()
    solver = str(env.get("XHS_CAPTCHA_SOLVER") or "").strip().lower()
    ai_prefer = str(env.get("XHS_CAPTCHA_AI_PREFER") or "").strip().lower() in {"1", "true", "yes", "on", "ai", "openai", "hybrid"}
    if (solver in {"openai", "hybrid"} or ai_prefer) and not str(env.get("XHS_CAPTCHA_AI_URL") or "").strip():
        # 双保险：流水线会传 XHS_CAPTCHA_AI_URL，但并发/历史进程里偶发丢失时，
        # jshook 会误报“AI 服务未配置”。这里直接回落到本地 AI 服务，避免验证码继续走慢模板。
        env["XHS_CAPTCHA_AI_URL"] = DEFAULT_LOCAL_CAPTCHA_AI_URL
        env["XHS_CAPTCHA_AI_PREFER"] = "1"
    if not str(env.get("XHS_CAPTCHA_AI_URL") or "").strip():
        env["XHS_CAPTCHA_AI_URL"] = DEFAULT_LOCAL_CAPTCHA_AI_URL
    try:
        result = subprocess.run(
            command_args,
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"jshook timeout after {timeout_seconds:.0f}s"}
    stdout = (result.stdout or "").strip()
    if not stdout:
        return {"success": False, "error": result.stderr.strip() or "jshook 无输出"}
    try:
        data = json.loads(stdout.splitlines()[-1])
    except Exception as exc:
        return {"success": False, "error": f"jshook 输出解析失败: {exc}; raw={stdout[-400:]}"}
    return data


def apply_captcha_actions(d: Any, actions: List[Dict[str, Any]]) -> None:
    for action in actions or []:
        if str(action.get("type") or "").lower() != "tap":
            continue
        x = int(action.get("x") or 0)
        y = int(action.get("y") or 0)
        if x <= 0 or y <= 0:
            continue
        d.click(x, y)
        delay_ms = int(action.get("delay_ms") or 0)
        time.sleep(max(delay_ms, 200) / 1000.0)


def maybe_solve_captcha_with_jshook(d: Any, jshook_command: str) -> Tuple[bool, str]:
    payload = build_captcha_payload(d)
    prompt = str(payload.get("prompt") or "").strip()
    analysis: Dict[str, Any] = {}
    if inspect_challenge_payload is not None:
        try:
            analysis = inspect_challenge_payload(payload)
        except Exception:
            analysis = {}
    analysis_prompt = str(analysis.get("prompt") or "").strip()
    visible_grid_ready = (
        bool(analysis.get("challenge_detected"))
        and int(analysis.get("tile_bounds_count") or 0) >= 4
        and bool(analysis.get("verify_bounds_detected"))
        and analysis_prompt
        and not captcha_prompt_is_loading(analysis_prompt)
    )
    if analysis_prompt and not captcha_prompt_is_loading(analysis_prompt):
        payload["prompt"] = analysis_prompt
        prompt = analysis_prompt
    if captcha_prompt_is_loading(prompt) and not visible_grid_ready:
        return False, prompt or "题库加载中"
    loading_hits = detect_captcha_loading_markers(payload)
    if loading_hits and not visible_grid_ready:
        return False, loading_hits[0]
    result = run_jshook_solver(jshook_command, payload)
    if not result.get("success"):
        return False, result.get("error") or "jshook 求解失败"
    actions = result.get("actions") or []
    if not actions:
        return False, "jshook 未返回动作"
    apply_captcha_actions(d, actions)
    time.sleep(2)
    return True, "jshook"


def recover_from_captcha_error_page(d: Any) -> bool:
    markers = ['服务器出错', '工程薯正在努力抢修', '刷新试试', '返回上一页']
    refresh_buttons = ['刷新', '确定', '刷新试试']
    security_refresh_page = (
        (ui_exists(d(text='安全验证'), retries=1) or ui_exists(d(textContains='安全验证'), retries=1))
        and any(ui_exists(d(text=text), retries=1) for text in refresh_buttons)
    )
    if not any(ui_exists(d(text=text), retries=1) for text in markers) and not any(ui_exists(d(textContains=text), retries=1) for text in markers):
        if not security_refresh_page:
            return False
    log('检测到验证码错误/刷新页，优先点击“刷新/确定”恢复')
    for text in refresh_buttons:
        if ui_exists(d(text=text), retries=1):
            ui_click(d(text=text))
            time.sleep(3)
            return True
    if ui_exists(d(text='返回上一页'), retries=1):
        ui_click(d(text='返回上一页'))
        time.sleep(3)
        return True
    d.press('back')
    time.sleep(2)
    return True


def phone_without_country(phone: str, dial_code: str) -> str:
    if phone.startswith(dial_code):
        return phone[len(dial_code):]
    if phone.startswith("+"):
        digits = phone[1:]
        code_digits = dial_code.lstrip("+")
        if digits.startswith(code_digits):
            return digits[len(code_digits):]
    return phone.lstrip("+")


def phone_matches_country(phone: str, dial_code: str) -> bool:
    normalized_phone = str(phone or "").strip()
    normalized_code = str(dial_code or "").strip()
    if not normalized_phone or not normalized_code:
        return False
    return normalized_phone.startswith(normalized_code)


def selected_country_matches(d: Any, country_meta: Dict[str, Any]) -> bool:
    dial_code = str(country_meta.get('dial_code') or '').strip()
    return bool(dial_code) and (ui_exists(d(text=dial_code)) or ui_exists(d(textContains=dial_code)))


def country_picker_is_open(d: Any) -> bool:
    try:
        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        if 'SelectCountryActivity' in activity:
            return True
    except Exception:
        pass
    if (
        ui_exists(d(text='当前网络异常，请重试看看'), retries=1)
        or ui_exists(d(textContains='网络异常'), retries=1)
        or ui_exists(d(textContains='请重试看看'), retries=1)
    ):
        return True
    if ui_exists(d(text='手机号登录')) or ui_exists(d(textContains='手机号登录')):
        return False
    if ui_exists(d(text='密码登录')) or ui_exists(d(textContains='密码登录')):
        return False
    if ui_exists(d(text='帮助')) and (ui_exists(d(textContains='搜索')) or ui_exists(d(descriptionContains='搜索'))):
        return True
    if ui_exists(d(textContains='搜索')) or ui_exists(d(descriptionContains='搜索')):
        return True
    try:
        edits = d(className='android.widget.EditText')
        return safe_selector_len(edits, default=0, retries=2) > 0 and not ui_exists(d(text='密码登录'))
    except Exception:
        return False


def country_picker_content_ready(d: Any, country_meta: Optional[Dict[str, Any]] = None) -> bool:
    """国家选择页有时先显示空白 + loading 圈。

    只判断 Activity 打开是不够的；必须等搜索框/热门国家/字母索引/目标区号至少一个渲染出来，
    否则马上搜索会失败并误报“未找到国家”。
    """
    if not country_picker_is_open(d):
        return False
    dial_code = str((country_meta or {}).get('dial_code') or '').strip()
    markers = ['搜索', '热门', '中国大陆', '+86', '美国', '帮助', 'P']
    if dial_code:
        markers.append(dial_code)
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ''
    if any(marker in xml_text for marker in markers):
        return True
    try:
        if edit_text_count(d, retries=2) > 0:
            return True
    except Exception:
        pass
    return False


def wait_country_picker_content_ready(
    d: Any,
    country_meta: Dict[str, Any],
    timeout_seconds: float = 12.0,
) -> bool:
    deadline = time.time() + max(timeout_seconds, 1.0)
    while time.time() < deadline:
        if selected_country_matches(d, country_meta):
            return True
        if country_picker_content_ready(d, country_meta):
            return True
        dismiss_country_picker_network_error(d)
        time.sleep(1.0)
    return country_picker_content_ready(d, country_meta)


def open_country_picker_from_login(d: Any) -> bool:
    dismiss_runtime_permissions(d, timeout_seconds=1.0)
    candidates = [
        d(text='+86'),
        d(textContains='+86'),
        d(textStartsWith='+'),
        d(textContains='+'),
        d(descriptionContains='+'),
    ]
    for candidate in candidates:
        if ui_exists(candidate):
            if click_selector_center(d, candidate) or ui_click(candidate):
                time.sleep(1.5)
                if dismiss_country_picker_network_error(d):
                    time.sleep(1.5)
                if country_picker_is_open(d):
                    return True
                try:
                    info = candidate.info or {}
                    bounds = info.get("bounds") or {}
                    left = int(bounds.get("left", 0))
                    right = int(bounds.get("right", 0))
                    top = int(bounds.get("top", 0))
                    bottom = int(bounds.get("bottom", 0))
                    if right > left and bottom > top:
                        tap_x = min(320, max(right + 24, (left + right) // 2))
                        tap_y = (top + bottom) // 2
                        d.click(tap_x, tap_y)
                        time.sleep(1.5)
                        if dismiss_country_picker_network_error(d):
                            time.sleep(1.5)
                        if country_picker_is_open(d):
                            return True
                except Exception:
                    pass
    try:
        edits = d(className='android.widget.EditText')
        if safe_selector_len(edits, default=0, retries=2) > 0:
            info = edits[0].info or {}
            bounds = info.get("bounds") or {}
            left = int(bounds.get("left", 0))
            top = int(bounds.get("top", 0))
            bottom = int(bounds.get("bottom", 0))
            if left > 0 and bottom > top:
                d.click(max(90, left - 120), (top + bottom) // 2)
                time.sleep(1.0)
                if dismiss_country_picker_network_error(d):
                    time.sleep(1.0)
                if country_picker_is_open(d):
                    return True
    except Exception:
        pass
    # 并发时 +86 文本偶尔抓不到，直接点国家区号热区，避免第一次国家选择空跑。
    for x, y in ((130, 690), (155, 720), (185, 660), (115, 760)):
        try:
            d.click(x, y)
            time.sleep(1.0)
            if dismiss_country_picker_network_error(d):
                time.sleep(1.0)
            if country_picker_is_open(d):
                return True
        except Exception:
            continue
    return False


def close_country_picker_to_login(d: Any, country_meta: Dict[str, Any]) -> bool:
    if phone_login_has_country(d, country_meta):
        return True

    close_selectors = [
        d(description='返回'),
        d(descriptionContains='返回'),
        d(description='关闭'),
        d(descriptionContains='关闭'),
        d(text='取消'),
        d(textContains='取消'),
    ]
    for selector in close_selectors:
        if not ui_exists(selector, retries=1):
            continue
        if click_selector_center(d, selector) or ui_click(selector, retries=1):
            time.sleep(1.5)
            if phone_login_has_country(d, country_meta) or login_activity_ready(d):
                return True

    tap_points = [
        (56, 90),
        (88, 96),
        (104, 128),
        (48, 150),
    ]
    try:
        width, _ = d.window_size()
    except Exception:
        width = 1080
    tap_points.append((max(40, int(width) - 64), 90))
    for x, y in tap_points:
        try:
            d.click(int(x), int(y))
            time.sleep(1.5)
            if phone_login_has_country(d, country_meta) or login_activity_ready(d):
                return True
        except Exception:
            pass

    for _ in range(2):
        try:
            d.press('back')
        except Exception:
            try:
                d.shell('input keyevent 4')
            except Exception:
                pass
        time.sleep(1.5)
        if phone_login_has_country(d, country_meta) or login_activity_ready(d):
            return True
    return False


def dismiss_country_picker_network_error(d: Any) -> bool:
    markers = ['当前网络异常，请重试看看', '网络异常', '请重试看看']
    if not any(ui_exists(d(text=text)) for text in markers) and not any(ui_exists(d(textContains=text)) for text in markers):
        return False
    log('国家选择页提示网络异常，快速点击“不了/取消”继续')
    time.sleep(0.6)
    for text in ['不了', '暂不', '取消']:
        if ui_exists(d(text=text)) and ui_click(d(text=text)):
            time.sleep(1.2)
            return True
        if ui_exists(d(textContains=text)) and ui_click(d(textContains=text)):
            time.sleep(1.2)
            return True
    if ui_exists(d(text='重试')):
        time.sleep(0.8)
    return True


def get_country_picker_search_input(d: Any) -> Optional[Any]:
    if not country_picker_is_open(d):
        return None
    # 优先拿真正的输入框。部分机型上“搜索”只是可点击占位容器，
    # 若先拿到它并 set_text，会看似成功但实际没有搜索结果。
    selectors = [
        d(className='android.widget.EditText'),
        d(descriptionContains='搜索'),
        d(textContains='搜索'),
    ]
    for selector in selectors:
        try:
            if safe_selector_len(selector, default=0, retries=1) > 0:
                return selector[0]
        except Exception:
            pass
        if ui_exists(selector):
            return selector
    return None


def set_country_picker_query(d: Any, query: str) -> bool:
    if not country_picker_is_open(d):
        return False
    if not country_picker_content_ready(d):
        # 在单元测试/mock 或少数真机层级未及时刷新时，只要能找到搜索输入框就继续尝试输入。
        try:
            if get_country_picker_search_input(d) is None:
                return False
        except Exception:
            return False
    search_input = get_country_picker_search_input(d)
    if search_input is None:
        # 空白国家页顶部有时只渲染搜索图标但 uiautomator 抓不到文案，直接点搜索图标热区。
        try:
            d.click(970, 132)
            time.sleep(0.8)
            search_input = get_country_picker_search_input(d)
        except Exception:
            search_input = None
        if search_input is None:
            return False
    try:
        search_input.click()
        time.sleep(0.2)
    except Exception:
        pass
    # 点击占位搜索框后再取一次 EditText，避免向容器 set_text。
    try:
        edits = d(className='android.widget.EditText')
        if safe_selector_len(edits, default=0, retries=2) > 0:
            search_input = edits[0]
            try:
                search_input.click()
                time.sleep(0.2)
            except Exception:
                pass
    except Exception:
        pass
    try:
        search_input.clear_text()
    except Exception:
        try:
            search_input.set_text('')
        except Exception:
            pass
    time.sleep(0.2)
    query_text = str(query)
    # 优先用 uiautomator2 的 send_keys，避免 mock/真机环境里 adb shell 输入失败时直接误判。
    try:
        d.send_keys(query_text, clear=True)
    except Exception:
        if query_text.isascii():
            safe_text = query_text.replace(' ', '%s')
            if not safe_adb_shell(d, f'input text {safe_text}', retries=2, delay_seconds=0.5):
                try:
                    search_input.set_text(query_text)
                except Exception:
                    return False
        else:
            try:
                search_input.set_text(query_text)
            except Exception:
                return False
    time.sleep(1)
    return True


def click_country_candidate(d: Any, country_meta: Dict[str, Any]) -> bool:
    exact_labels = [label for label in country_meta.get('display_texts') or [] if str(label or '').strip()]
    prioritized = [
        *(d(text=label) for label in exact_labels),
        *(d(textContains=label) for label in exact_labels),
        d(text=country_meta['dial_code']),
        d(textContains=country_meta['dial_code']),
    ]
    for selector in prioritized:
        if not ui_exists(selector):
            continue
        if _tap_country_candidate_row(d, selector, country_meta):
            return True
        if not country_picker_is_open(d):
            open_country_picker_from_login(d)
        log(f"国家候选点击后未生效，继续尝试其它候选/整行点击，期望 {country_meta['dial_code']}")
    return False


def click_country_by_index_fallback(d: Any, country_meta: Dict[str, Any]) -> bool:
    """Fallback for country picker when search input does not accept text."""
    index_letter = str(country_meta.get('index_letter') or '').strip()
    if not index_letter or not country_picker_is_open(d):
        return False
    for selector in (d(text=index_letter), d(description=index_letter), d(textContains=index_letter)):
        if not ui_exists(selector, retries=1):
            continue
        try:
            # 右侧字母索引的 TextView/容器偶尔不可点击，直接点其 bounds 的中心更稳定。
            try:
                info = selector.info or {}
                bounds = info.get('bounds') or {}
                left = int(bounds.get('left', 0))
                right = int(bounds.get('right', 0))
                top = int(bounds.get('top', 0))
                bottom = int(bounds.get('bottom', 0))
            except Exception:
                left = right = top = bottom = 0
            try:
                width, _ = d.window_size()
            except Exception:
                width = 1080
            tap_points = []
            if right > left and bottom > top:
                center_y = (top + bottom) // 2
                tap_points.extend([
                    ((left + right) // 2, center_y),
                    (min(width - 24, max(width - 52, right - 8)), center_y),
                    (min(width - 24, max(width - 52, (left + right) // 2)), center_y),
                ])
            tap_points.append((1030, 1448 if index_letter.upper() == 'P' else 1620))
            for x, y in tap_points:
                d.click(int(x), int(y))
                time.sleep(1.2)
                if click_country_candidate(d, country_meta) or selected_country_matches(d, country_meta):
                    return True
            if click_selector_center(d, selector) or ui_click(selector):
                time.sleep(1.2)
                if click_country_candidate(d, country_meta) or selected_country_matches(d, country_meta):
                    return True
        except Exception:
            continue
    # 1080x2340 上右侧字母索引可见时，P 大致在这个高度；仅做最后兜底。
    try:
        hardcoded_points = [(1030, 1448), (1028, 1448), (1030, 1460), (1030, 1428)]
        if index_letter.upper() != 'P':
            hardcoded_points.append((1030, 1620))
        for x, y in hardcoded_points:
            d.click(x, y)
            time.sleep(1.2)
            if click_country_candidate(d, country_meta) or selected_country_matches(d, country_meta):
                return True
        return selected_country_matches(d, country_meta)
    except Exception:
        return False


def _tap_country_candidate_row(d: Any, selector: Any, country_meta: Dict[str, Any]) -> bool:
    """Tap a country candidate robustly.

    On recent XHS builds the visible TextView itself may not be clickable; tapping
    the middle/right side of the same row is more reliable than tapping the text
    bounds only.
    """
    try:
        info = selector.info or {}
    except Exception:
        info = {}
    bounds = info.get('bounds') or {}
    try:
        left = int(bounds.get('left', 0))
        right = int(bounds.get('right', 0))
        top = int(bounds.get('top', 0))
        bottom = int(bounds.get('bottom', 0))
    except Exception:
        left = right = top = bottom = 0
    try:
        width, height = d.window_size()
    except Exception:
        width, height = 1080, 2340

    center_x = (left + right) // 2 if right > left else width // 2
    center_y = (top + bottom) // 2 if bottom > top else int(height * 0.16)
    row_y_candidates = []
    for candidate in (
        center_y,
        max(80, center_y + 24),
        max(80, center_y + 42),
        max(80, bottom + 8 if bottom > top else center_y),
    ):
        if candidate not in row_y_candidates:
            row_y_candidates.append(candidate)
    row_x_candidates = []
    for candidate in (
        width // 2,
        min(width - 120, max(120, width - 180)),
        center_x,
        max(120, left + 60 if right > left else 120),
    ):
        if candidate not in row_x_candidates:
            row_x_candidates.append(candidate)

    for y in row_y_candidates:
        for x in row_x_candidates:
            try:
                d.click(int(x), int(y))
                time.sleep(1.0)
            except Exception:
                continue
            if selected_country_matches(d, country_meta):
                return True
            if not country_picker_is_open(d) and selected_country_matches(d, country_meta):
                return True

    try:
        ui_click(selector)
        time.sleep(1.0)
    except Exception:
        pass
    return selected_country_matches(d, country_meta)


def select_country(d: Any, country_meta: Dict[str, Any]) -> bool:
    if selected_country_matches(d, country_meta):
        return True

    if not open_country_picker_from_login(d):
        return False
    if not wait_country_picker_content_ready(d, country_meta, timeout_seconds=12.0):
        log('国家选择页仍为空白/加载中，返回重开一次国家选择器')
        return_to_phone_input_page(d, country_meta)
        time.sleep(1.0)
        if not open_country_picker_from_login(d):
            return False
        if not wait_country_picker_content_ready(d, country_meta, timeout_seconds=15.0):
            log('国家选择页重开后仍未加载出列表/搜索框')
            return False

    # 稳定优先：国家页已打开后，优先直接点击可见候选/字母索引，
    # 避免首轮就卡在搜索框不可用。
    if click_country_candidate(d, country_meta):
        return True
    if click_country_by_index_fallback(d, country_meta):
        return True

    search_queries = []
    dial_code_query = str(country_meta.get('dial_code', '') or '').lstrip('+').strip()
    display_texts = [str(item or '').strip() for item in (country_meta.get('display_texts') or []) if str(item or '').strip()]
    chinese_display_texts = [item for item in display_texts if any(ord(ch) > 127 for ch in item)]
    # 小红书国家页搜索不支持英文国家名，英文会导致搜索框有值但列表不命中。
    # 固定流程只允许“数字区号 + 中文国家名”进入搜索框；含英文字母的 label 只用于可见列表识别。
    for candidate in [dial_code_query, *chinese_display_texts, country_meta.get('search_text')]:
        value = str(candidate or '').strip()
        if not value:
            continue
        if any(('a' <= ch.lower() <= 'z') for ch in value):
            continue
        if value not in search_queries:
            search_queries.append(value)
    log(f"国家搜索顺序: {' -> '.join(search_queries)}")
    for query_index, query in enumerate(search_queries, start=1):
        dismiss_country_picker_network_error(d)
        popup_actions = handle_popups(d)
        permission_actions = dismiss_runtime_permissions(d, timeout_seconds=2.0)
        if permission_actions:
            popup_actions.extend(permission_actions)
        if popup_actions:
            log(f"国家选择前弹窗处理: {', '.join(popup_actions)}")
        if recover_from_agreement_page(d):
            time.sleep(1)
        if not country_picker_is_open(d):
            return_to_phone_input_page(d, country_meta)
            if selected_country_matches(d, country_meta):
                return True
            if not open_country_picker_from_login(d):
                continue
        if not wait_country_picker_content_ready(d, country_meta, timeout_seconds=8.0):
            log(f"国家选择页内容未加载，重开后再试: {query}")
            return_to_phone_input_page(d, country_meta)
            if selected_country_matches(d, country_meta):
                return True
            if not open_country_picker_from_login(d):
                continue
            if not wait_country_picker_content_ready(d, country_meta, timeout_seconds=10.0):
                continue
        if not set_country_picker_query(d, query):
            # 最耗时的问题之一：第一次国家页常常只是搜索框没就绪，
            # 没必要退回登录页再重开。优先直接走字母索引/列表行点击兜底。
            log(f"国家搜索框不可用，直接走国家列表兜底: {query}")
            if click_country_by_index_fallback(d, country_meta):
                return True
            if click_country_candidate(d, country_meta):
                return True
            log('国家列表兜底未命中，再重开国家选择器')
            return_to_phone_input_page(d, country_meta)
            open_country_picker_from_login(d)
            if not wait_country_picker_content_ready(d, country_meta, timeout_seconds=10.0):
                continue
            if not set_country_picker_query(d, query):
                if click_country_by_index_fallback(d, country_meta):
                    return True
                if click_country_candidate(d, country_meta):
                    return True
                continue

        for _ in range(10):
            if dismiss_country_picker_network_error(d):
                continue
            popup_actions = handle_popups(d)
            permission_actions = dismiss_runtime_permissions(d, timeout_seconds=1.5)
            if permission_actions:
                popup_actions.extend(permission_actions)
            if popup_actions:
                log(f"国家选择中弹窗处理: {', '.join(popup_actions)}")
                return_to_phone_input_page(d, country_meta)
                if selected_country_matches(d, country_meta):
                    return True
                if not open_country_picker_from_login(d):
                    break
                if not set_country_picker_query(d, query):
                    break
                continue
            if click_country_candidate(d, country_meta):
                return True
            if selected_country_matches(d, country_meta):
                return True
            if not country_picker_is_open(d):
                return_to_phone_input_page(d, country_meta)
                if selected_country_matches(d, country_meta):
                    return True
                if not open_country_picker_from_login(d):
                    break
                if not set_country_picker_query(d, query):
                    break
            time.sleep(0.6)

    if click_country_by_index_fallback(d, country_meta):
        return True
    return selected_country_matches(d, country_meta)


def login_activity_ready(d: Any) -> bool:
    current = safe_app_current(d)
    activity = str(current.get('activity') or '')
    return 'LoginActivity' in activity and (ui_exists(d(text='验证并登录')) or edit_text_count(d, retries=3) >= 1)


def switch_country_if_needed(d: Any, country_meta: Dict[str, Any]) -> Tuple[bool, str]:
    """兼容旧恢复分支的国家切换入口。

    主流程已统一使用 prepare_phone_login_page/select_country；补验证码恢复分支
    仍会调用旧函数名。这里只做薄封装，避免少见恢复路径 NameError。
    """
    if phone_login_has_country(d, country_meta):
        ensure_login_agreement_checked(d)
        return True, 'ok'
    if select_country(d, country_meta):
        ensure_login_agreement_checked(d)
        return True, 'ok'
    return False, f"未找到国家: {country_meta.get('search_text') or country_meta.get('dial_code') or ''}"


def is_password_login_mode(d: Any) -> bool:
    current = safe_app_current(d)
    activity = str(current.get('activity') or '')
    if 'LoginActivity' not in activity:
        return False
    # 登录页上出现“密码登录”通常表示“当前是验证码登录，可切换到密码登录”，
    # 不能把它误判成已经在密码登录模式。
    if ui_exists(d(text='输入密码')) or ui_exists(d(textContains='输入密码')):
        return True
    if ui_exists(d(text='验证码登录')) or ui_exists(d(textContains='验证码登录')):
        return True
    inputs = d(className='android.widget.EditText')
    if safe_selector_len(inputs, default=0, retries=3) >= 2:
        try:
            second_info = inputs[1].info or {}
        except Exception:
            second_info = {}
        second_text = str(second_info.get('text') or '')
        second_hint = str(second_info.get('hint') or '')
        second_desc = str(second_info.get('contentDescription') or '')
        second_password = bool(second_info.get('password'))
        if second_password:
            return True
        if any('密码' in value for value in (second_text, second_hint, second_desc)):
            return True
    return False


def is_sms_code_stage(d: Any) -> bool:
    current = safe_app_current(d)
    activity = str(current.get('activity') or '')
    if 'LoginActivity' not in activity:
        return False
    try:
        inputs = d(className='android.widget.EditText')
        if safe_selector_len(inputs, default=0, retries=3) >= 2 and not is_password_login_mode(d):
            return True
    except Exception:
        pass
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ''
    if not xml_text:
        return False
    sms_markers = (
        '重新发送(',
        '重新发送',
        '短信验证码',
        '输入验证码',
    )
    if any(marker in xml_text for marker in sms_markers) and '手机号登录' in xml_text:
        return True
    return False


def ensure_sms_login_mode(d: Any) -> bool:
    if not is_password_login_mode(d):
        return True
    for _ in range(3):
        if not is_password_login_mode(d):
            return True
        if ui_exists(d(text='验证码登录')) and ui_click(d(text='验证码登录')):
            log('检测到密码登录页，切回验证码登录')
            time.sleep(2)
            continue
        if ui_exists(d(textContains='验证码登录')) and ui_click(d(textContains='验证码登录')):
            log('检测到密码登录页，切回验证码登录')
            time.sleep(2)
            continue
        d.press('back')
        time.sleep(2)
    return not is_password_login_mode(d)


def phone_login_has_country(d: Any, country_meta: Dict[str, Any]) -> bool:
    if not login_activity_ready(d):
        return False
    if not ensure_sms_login_mode(d):
        return False
    dial_code = str(country_meta.get('dial_code') or '').strip()
    if not dial_code:
        return False
    return ui_exists(d(text=dial_code)) or ui_exists(d(textContains=dial_code))


def return_to_phone_input_page(d: Any, country_meta: Dict[str, Any]) -> bool:
    ensure_device_awake_unlocked(d)
    for _ in range(4):
        edit_count = safe_selector_len(d(className='android.widget.EditText'), default=0, retries=3)
        if phone_login_has_country(d, country_meta) and edit_count == 1:
            return True

        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        package = str(current.get('package') or '')

        if 'Settings$AppNotificationSettingsActivity' in activity or package == 'com.android.settings':
            log('位于系统通知设置页，先尝试打开通知权限')
            enable_notification_permission_if_needed(d)
            continue

        if recover_from_ext_cleanup_page(d):
            time.sleep(2)
            continue

        if 'WebViewActivityV2' in activity or recover_from_agreement_page(d):
            time.sleep(2)
            continue

        if is_sms_code_stage(d):
            log('从短信页返回到手机号登录页，保留已选国家')
            d.press('back')
            time.sleep(2)
            continue

        if 'SelectCountryActivity' in activity or country_picker_is_open(d):
            log('位于国家选择页，尝试点击页面返回/关闭回到手机号登录页')
            if close_country_picker_to_login(d, country_meta):
                continue
            break

        if phone_login_has_country(d, country_meta):
            return True
        break
    return phone_login_has_country(d, country_meta) and safe_selector_len(d(className='android.widget.EditText'), default=0, retries=3) == 1


def navigate_to_phone_login(
    d: Any,
    interactive: bool = False,
    captcha_solver: str = '',
    jshook_command: str = '',
) -> Tuple[bool, str]:
    for attempt in range(4):
        ensure_device_awake_unlocked(d)
        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        current_package = str(current.get('package') or '').strip()
        if recover_from_foreign_foreground(d, current):
            continue
        if current_package == 'com.xingin.xhs' and 'IndexActivityV2' in activity:
            try:
                if _click_profile_tab_or_login_banner(d):
                    continue
            except Exception:
                pass
        keep_inside_xhs = any(
            marker in activity
            for marker in (
                'LoginActivity',
                'WelcomeActivity',
                'HalfWelcomeActivity',
                'SelectCountryActivity',
                'WalifyReactActivity',
            )
        ) and current_package == 'com.xingin.xhs'
        if attempt > 0 or not login_activity_ready(d):
            if keep_inside_xhs:
                log('保持在小红书内恢复登录流程，不重新启动小红书')
            else:
                recovered_to_navigation_surface = False
                if current_package == "com.xingin.xhs":
                    log("小红书仍在加载/页面未稳定，先等待，不立即退出重启")
                    handle_system_dialogs(d, timeout=1.5)
                    if recover_from_agreement_page(d):
                        time.sleep(1.5)
                    if recover_from_captcha_error_page(d):
                        time.sleep(1.5)
                    if recover_xhs_navigation_surface(d, timeout=5):
                        # recover_xhs_navigation_surface() 在首页/发现页也会返回 True。
                        # 这里不能继续外层 attempt，否则会一直把“首页”误当成加载中，
                        # 最终错过下面的“去登录/我/手机号登录”入口兜底。
                        current_after_recover = safe_app_current(d)
                        activity_after_recover = str(current_after_recover.get('activity') or '')
                        try:
                            xml_after_recover = d.dump_hierarchy()
                        except Exception:
                            xml_after_recover = ''
                        if (
                            'IndexActivityV2' in activity_after_recover
                            or is_home_xml(xml_after_recover)
                            or ui_exists(d(text='去登录'))
                            or ui_exists(d(text='登录发现更多精彩'))
                            or ui_exists(d(text='我'))
                            or ui_exists(d(description='我'))
                        ):
                            log('小红书已恢复到首页/导航页，继续查找登录入口')
                            recovered_to_navigation_surface = True
                        else:
                            time.sleep(1.5)
                            continue
                    if not recovered_to_navigation_surface and attempt < 1:
                        time.sleep(1.2)
                        continue
                if not recovered_to_navigation_surface:
                    log("启动小红书")
                    d.press('home')
                    time.sleep(1)
                    safe_adb_shell(d, f'am force-stop com.xingin.xhs')
                    time.sleep(1)
                    ensure_xhs_permissions_pregranted(d)
                    if not safe_adb_shell(d, f'am start -n {XHS_MAIN_ACTIVITY}', retries=4, delay_seconds=2.0):
                        time.sleep(4)
                        continue
                    time.sleep(3)

        if recover_from_ext_cleanup_page(d):
            time.sleep(2)
            continue

        popups = handle_popups(d)
        permission_popups = dismiss_runtime_permissions(d)
        if permission_popups:
            popups.extend(permission_popups)
        if popups:
            log(f"弹窗: {', '.join(popups)}")

        for _ in range(6):
            permission_popups = dismiss_runtime_permissions(d)
            if permission_popups:
                log(f"权限弹窗: {', '.join(permission_popups)}")
                time.sleep(2)

            if recover_from_agreement_page(d):
                time.sleep(2)

            current = safe_app_current(d)
            activity = current.get('activity') or 'unknown'
            package = current.get('package') or ''

            if recover_from_foreign_foreground(d, current):
                continue

            if 'Settings$AppNotificationSettingsActivity' in activity or package == 'com.android.settings':
                log('进入系统通知设置页，先尝试打开通知权限再返回登录流程')
                enable_notification_permission_if_needed(d)
                continue

            if 'WalifyReactActivity' in activity:
                solver = str(captcha_solver or '').strip().lower()
                if solver in {'jshook', 'openai', 'hybrid'} and str(jshook_command or '').strip():
                    log('位于图片验证码页，先尝试自动处理，保留当前号码')
                    ok, phase = wait_for_sms_page_or_manual_captcha(
                        d,
                        interactive,
                        captcha_solver=captcha_solver,
                        jshook_command=jshook_command,
                    )
                    if ok:
                        return True, phase
                    log(f'图片验证码自动处理未完成: {phase}，返回手机号登录页，保留已选国家')
                else:
                    log('位于图片验证码页，先返回手机号登录页，保留已选国家')
                d.press('back')
                time.sleep(2)
                continue

            if 'SelectCountryActivity' in activity:
                log('位于国家选择页，尝试点击页面返回/关闭回到手机号登录页')
                if not close_country_picker_to_login(d, {}):
                    d.press('home')
                    time.sleep(1)
                    safe_adb_shell(d, f'am force-stop com.xingin.xhs')
                    time.sleep(1)
                    ensure_xhs_permissions_pregranted(d)
                    if not safe_adb_shell(d, f'am start -n {XHS_MAIN_ACTIVITY}', retries=4, delay_seconds=2.0):
                        time.sleep(4)
                        continue
                    time.sleep(5)
                continue

            # 有些时候 app_current 仍显示首页，但登录浮层里的“手机号登录”已经真正可见。
            # 这里必须优先直接点“手机号登录”，不能再继续点“去登录”。
            if 'LoginActivity' not in activity:
                if ui_exists(d(description='手机号登录')) and ui_click(d(description='手机号登录')):
                    log("手机号登录")
                    time.sleep(3)
                    continue
                if ui_exists(d(text='手机号登录')) and tap_halfwelcome_phone_login(d):
                    log("手机号登录")
                    time.sleep(3)
                    continue
                if ui_exists(d(text='手机号登录', className='android.widget.Button')):
                    log("手机号登录")
                    ui_click(d(text='手机号登录', className='android.widget.Button'))
                    time.sleep(3)
                    continue

            # WelcomeActivity 上如果只有“其他登录方式”，先点它展开，再进入手机号登录。
            if 'LoginActivity' not in activity and not ui_exists(d(text='手机号登录')):
                if not (
                    ui_exists(d(text='其他登录方式'))
                    or ui_exists(d(description='其他登录方式'))
                    or ui_exists(d(textContains='其他登录'))
                    or ui_exists(d(descriptionContains='其他登录'))
                ):
                    pass
                elif tap_other_login_entry(d):
                    log("其他登录方式")
                    time.sleep(3)
                    continue

            if 'LoginActivity' not in activity and ui_exists(d(text='其他登录方式')) and not ui_exists(d(text='手机号登录')):
                tap_other_login_entry(d)
                log("其他登录方式")
                time.sleep(3)
                continue

            if 'LoginActivity' in activity:
                ensure_sms_login_mode(d)
                ensure_login_agreement_checked(d)
                if not is_password_login_mode(d) and (edit_text_count(d, retries=3) >= 1 or ui_exists(d(text='验证并登录'))):
                    return True, 'ok'
                # 有时已经进入 LoginActivity，但仍停在“选择登录方式/其他登录方式”
                # 的中间态，手机号输入框尚未渲染。旧逻辑只等待，最终会报
                # “未找到手机号登录: .activity.LoginActivity”。这里补一层主动点击，
                # 不影响已进入手机号输入页的成功路径。
                if ui_exists(d(description='手机号登录')) and ui_click(d(description='手机号登录')):
                    log("手机号登录")
                    time.sleep(2)
                    continue
                if ui_exists(d(text='手机号登录')) and tap_halfwelcome_phone_login(d):
                    log("手机号登录")
                    time.sleep(2)
                    continue
                if ui_exists(d(text='其他登录方式')) or ui_exists(d(description='其他登录方式')) or ui_exists(d(textContains='其他登录')) or ui_exists(d(descriptionContains='其他登录')):
                    if tap_other_login_entry(d):
                        log("其他登录方式")
                        time.sleep(2)
                        continue

            if 'IndexActivityV2' in activity or ui_exists(d(text='登录发现更多精彩')):
                if (
                    ui_exists(d(text='去登录'))
                    or ui_exists(d(text='登录发现更多精彩'))
                    or ui_exists(d(textContains='登录'))
                ) and tap_index_go_login(d):
                    log('去登录')
                    time.sleep(3)
                    continue
                if click_bottom_profile_tab(d, allow_coordinate_fallback=False):
                    log("底部导航: 我")
                    time.sleep(2)
                    continue
                log('首页未见有效登录入口，优先点“我/登录横幅”兜底，不立即重启')
                if _click_profile_tab_or_login_banner(d):
                    continue
                if attempt < 2:
                    time.sleep(1.2)
                    continue
                log('首页登录入口兜底仍未命中，最后再重启小红书')
                d.press('home')
                time.sleep(0.6)
                safe_adb_shell(d, f'am force-stop com.xingin.xhs')
                time.sleep(0.8)
                ensure_xhs_permissions_pregranted(d)
                if not safe_adb_shell(d, f'am start -n {XHS_MAIN_ACTIVITY}', retries=4, delay_seconds=1.5):
                    time.sleep(3)
                    continue
                time.sleep(3)
                continue

            if 'WelcomeActivity' in activity:
                ensure_login_agreement_checked(d)
                if tap_other_login_entry(d):
                    log("其他登录方式")
                    time.sleep(3)
                    continue
                time.sleep(2)
                continue

            if 'HalfWelcomeActivity' in activity:
                ensure_login_agreement_checked(d)
                if ui_exists(d(text='选择登录方式')):
                    if ui_exists(d(description='手机号登录')) and ui_click(d(description='手机号登录')):
                        log("手机号登录")
                        time.sleep(3)
                        continue
                if ui_exists(d(description='手机号登录')) and ui_click(d(description='手机号登录')):
                    log("手机号登录")
                    time.sleep(3)
                    continue
                if ui_exists(d(text='手机号登录')) and tap_halfwelcome_phone_login(d):
                    log("手机号登录")
                    time.sleep(3)
                    continue
                if ui_exists(d(text='手机号登录', className='android.widget.Button')):
                    log("手机号登录")
                    ui_click(d(text='手机号登录', className='android.widget.Button'))
                    time.sleep(3)
                    continue
                return False, f"未找到手机号登录: {activity}"

            if 'QuickstepLauncher' in activity:
                log('未进入小红书首页，当前停在桌面，重新拉起小红书再试一次')
                safe_adb_shell(d, f'am force-stop com.xingin.xhs')
                time.sleep(1)
                ensure_xhs_permissions_pregranted(d)
                if not safe_adb_shell(d, f'am start -n {XHS_MAIN_ACTIVITY}', retries=4, delay_seconds=2.0):
                    time.sleep(4)
                    continue
                time.sleep(5)
                continue

            time.sleep(1)

        current = safe_app_current(d)
        activity = current.get('activity') or 'unknown'
        if attempt == 0:
            continue
        return False, f"未找到手机号登录: {activity}"

    current = safe_app_current(d)
    return False, f"未找到手机号登录: {current.get('activity') or 'unknown'}"


def _describe_send_button_states(d: Any) -> str:
    details = []
    for label in ('获取验证码', '验证并登录'):
        selector = d(text=label)
        if not ui_exists(selector):
            continue
        try:
            info = selector.info or {}
        except Exception:
            info = {}
        details.append(
            f"{label}(enabled={info.get('enabled')},clickable={info.get('clickable')},class={info.get('className')})"
        )
    return ' | '.join(details)


def _tap_send_button_container(d: Any, info: Dict[str, Any]) -> bool:
    bounds = info.get('bounds') or {}
    try:
        left = int(bounds.get('left', 0))
        right = int(bounds.get('right', 0))
        top = int(bounds.get('top', 0))
        bottom = int(bounds.get('bottom', 0))
    except Exception:
        left = right = top = bottom = 0
    try:
        width, _ = d.window_size()
    except Exception:
        width = 1080
    center_x = (left + right) // 2 if right > left else width // 2
    center_y = (top + bottom) // 2 if bottom > top else 705
    wide_left = max(96, center_x - 320)
    wide_right = min(max(width - 96, 96), center_x + 320)
    x_candidates = []
    for candidate in (center_x, width // 2, (wide_left + wide_right) // 2, max(120, wide_left + 40), min(width - 120, wide_right - 40)):
        if candidate not in x_candidates:
            x_candidates.append(candidate)
    y_candidates = []
    for candidate in (center_y, center_y + 18, max(650, center_y - 18), center_y + 36):
        if candidate not in y_candidates:
            y_candidates.append(candidate)
    for x in x_candidates:
        for y in y_candidates:
            try:
                d.click(int(x), int(y))
                return True
            except Exception:
                continue
    return False


def _wait_after_send_click(d: Any, timeout_seconds: float = 8.0) -> Tuple[bool, str]:
    deadline = time.time() + max(timeout_seconds, 3.0)
    captcha_markers = ['安全验证', '选择最符合描述的2张图片', '换一换', '题库加载中', '反馈']
    while time.time() < deadline:
        send_failure = detect_send_code_failure(d)
        if send_failure:
            return False, f'send_code_failed:{send_failure}'
        time.sleep(1.0)
        send_failure = detect_send_code_failure(d)
        if send_failure:
            return False, f'send_code_failed:{send_failure}'
        if is_sms_code_stage(d):
            return True, 'sms_page'
        if handle_login_agreement_confirm_dialog(d):
            # 有时“请阅读并同意以下条款”在点击后 1~3 秒才弹出；
            # 及时点掉后继续等短信页/验证码页，避免误判为“仍停留登录页”。
            continue
        if recover_from_captcha_error_page(d):
            continue
        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        if is_password_login_mode(d):
            ensure_sms_login_mode(d)
            return False, '误切到密码登录页'
        if 'WalifyReactActivity' in activity:
            return True, 'captcha_page'
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ''
        if any(marker in xml_text for marker in captcha_markers):
            return True, 'captcha_page'
        send_failure = detect_send_code_failure(d)
        if send_failure:
            return False, f'send_code_failed:{send_failure}'
        rate_limit = detect_rate_limit_error(d)
        if rate_limit:
            return False, f'rate_limit:{rate_limit}'
        if activity.endswith('LoginActivity'):
            continue
        return True, 'left_login_page'
    return False, 'still_login_page'


def trigger_send_code(d: Any) -> Tuple[bool, str]:
    if not ensure_sms_login_mode(d):
        return False, '未切回验证码登录模式'
    ensure_login_agreement_checked(d)
    button_clicked = False
    primary_selectors = [
        d(text='获取验证码', className='android.widget.Button'),
        d(text='验证并登录', className='android.widget.Button'),
        d(text='获取验证码'),
        d(text='验证并登录'),
    ]
    for selector in primary_selectors:
        if not ui_exists(selector):
            continue
        try:
            info = selector.info or {}
        except Exception:
            info = {}
        # 某些登录页“验证并登录”只是 TextView，真正可点击的是整块红色按钮容器。
        text_value = str(info.get('text') or '')
        class_name = str(info.get('className') or '')
        clickable = info.get('clickable')
        enabled = info.get('enabled')
        if enabled and text_value in ('验证并登录', '获取验证码') and class_name == 'android.widget.TextView' and clickable is False:
            button_clicked = _tap_send_button_container(d, info)
        if not button_clicked and (click_selector_center(d, selector) or ui_click(selector)):
            button_clicked = True
        if button_clicked:
            break
    if not button_clicked:
        return False, '未找到获取验证码/登录按钮'
    ok, wait_reason = _wait_after_send_click(d, timeout_seconds=12.0)
    if not ok:
        if wait_reason in {'still_login_page', 'left_login_page'}:
            return False, f'device_risk_send_code_failed:{wait_reason}'
        return False, wait_reason
    handle_popups(d)
    return True, wait_reason or 'ok'


def wait_for_sms_page_or_manual_captcha(
    d: Any,
    interactive: bool,
    captcha_solver: str = '',
    jshook_command: str = '',
) -> Tuple[bool, str]:
    solver = str(captcha_solver or '').strip().lower()
    use_jshook_solver = solver in {'jshook', 'openai', 'hybrid'}
    if solver:
        os.environ['XHS_CAPTCHA_SOLVER'] = solver
    if solver in {'openai', 'hybrid'}:
        os.environ['XHS_CAPTCHA_AI_PREFER'] = '1'
        if not str(os.environ.get('XHS_CAPTCHA_AI_URL') or '').strip():
            os.environ['XHS_CAPTCHA_AI_URL'] = 'http://127.0.0.1:18081/solve'
    max_check_loops = max(1, int(os.environ.get('XHS_SMS_PAGE_CHECK_LOOPS', '5') or '5'))
    max_solve_attempts = max(1, int(os.environ.get('XHS_CAPTCHA_SOLVE_ATTEMPTS', '3') or '3'))
    captcha_markers = [
        '安全验证',
        '选择最符合描述的2张图片',
        '换一换',
        '题库加载中',
        '题库更新中',
        '请稍等',
        '反馈',
    ]
    retrigger_attempts = 0
    last_captcha_reason = ''
    for _ in range(max_check_loops):
        time.sleep(1.5)
        sms_stage = is_sms_code_stage(d)
        edit_count = edit_text_count(d, retries=3)
        log(f"输入框: {edit_count}")
        if sms_stage or edit_count >= 2:
            return True, 'sms_page'

        if recover_from_captcha_error_page(d):
            continue

        current = safe_app_current(d)
        activity = str(current.get('activity') or '')
        on_captcha = (
            'WalifyReactActivity' in activity
            or any(ui_exists(d(text=text)) for text in captcha_markers)
            or any(ui_exists(d(textContains=text)) for text in captcha_markers)
        )
        if not on_captcha and activity.endswith('LoginActivity'):
            try:
                xml_text = d.dump_hierarchy()
            except Exception:
                xml_text = ''
            if 'content-desc="图片1"' in xml_text and 'content-desc="验证"' in xml_text:
                on_captcha = True
        if not on_captcha:
            rate_limit = detect_rate_limit_error(d)
            if rate_limit:
                return False, f'rate_limit:{rate_limit}'
            if activity.endswith('LoginActivity'):
                state_desc = _describe_send_button_states(d)
                if state_desc:
                    log(f'仍停留在登录页，按钮状态: {state_desc}')
                if retrigger_attempts < 2 and state_desc:
                    ensure_login_agreement_checked(d)
                    log('仍停留在登录页，重新点击获取验证码/验证并登录')
                    retrigger_attempts += 1
                    ok, reason = trigger_send_code(d)
                    if not ok:
                        log(f'重新点击发码按钮失败: {reason}')
                    continue
            continue

        if use_jshook_solver and jshook_command.strip():
            solve_attempt = 0
            render_recoveries = 0
            loading_wait_rounds = 0
            max_loading_wait_rounds = max(
                2,
                int(os.environ.get('XHS_CAPTCHA_LOADING_WAIT_ROUNDS', '3') or '3'),
            )
            render_timeout_seconds = max(12.0, float(os.environ.get('XHS_CAPTCHA_RENDER_TIMEOUT_SECONDS', '45')))
            while solve_attempt < max_solve_attempts:
                ready, ready_reason = wait_for_captcha_payload_ready(
                    d,
                    timeout_seconds=render_timeout_seconds,
                    poll_interval_seconds=2.5,
                )
                if not ready:
                    if recover_from_captcha_error_page(d):
                        log('验证码页面为刷新/错误状态，已点击刷新后继续等待')
                        continue
                    if captcha_prompt_is_loading(ready_reason):
                        loading_wait_rounds += 1
                        log(
                            f'验证码仍在加载中（{loading_wait_rounds}/{max_loading_wait_rounds}），'
                            '继续等待，不计入识别失败次数'
                        )
                        if loading_wait_rounds < max_loading_wait_rounds:
                            continue
                        loading_wait_rounds = 0
                        if ui_exists(d(text='换一换'), retries=1):
                            log('验证码长时间加载，点击“换一换”后继续等待')
                            ui_click(d(text='换一换'))
                            time.sleep(2)
                            continue
                        log('验证码长时间停留在加载态，返回登录页重新触发发码，不消耗 AI 识别次数')
                        try:
                            d.press('back')
                        except Exception:
                            pass
                        time.sleep(1.5)
                        ensure_login_agreement_checked(d)
                        ok, reason = trigger_send_code(d)
                        if ok:
                            log('已重新触发验证码发送，继续等待新验证码页')
                            continue
                        log(f'重新触发验证码发送失败: {reason}')
                        break
                    else:
                        log(f'验证码页面仍未就绪: {ready_reason}')
                    if (
                        ready_reason in {'验证码空白加载超时', '当前验证码页面尚未渲染完成'}
                        and render_recoveries < 2
                    ):
                        render_recoveries += 1
                        if ui_exists(d(text='换一换'), retries=1):
                            log('验证码加载过久，点击“换一换”快速刷新后继续等待')
                            ui_click(d(text='换一换'))
                            time.sleep(2)
                            continue
                        log('验证码空白/加载过久，返回登录页重新触发发码，不消耗 AI 识别次数')
                        try:
                            d.press('back')
                        except Exception:
                            pass
                        time.sleep(1.5)
                        ensure_login_agreement_checked(d)
                        ok, reason = trigger_send_code(d)
                        if ok:
                            log('已重新触发验证码发送，继续等待新验证码页')
                            continue
                        log(f'重新触发验证码发送失败: {reason}')
                    break
                loading_wait_rounds = 0
                time.sleep(2)
                if recover_from_captcha_error_page(d):
                    continue
                solve_attempt += 1
                solver_label = 'AI 优先 jshook' if solver in {'openai', 'hybrid'} else 'jshook'
                log(f'检测到安全验证，尝试使用 {solver_label} 自动处理（{solve_attempt}/{max_solve_attempts}）')
                solved, reason = maybe_solve_captcha_with_jshook(d, jshook_command)
                if captcha_prompt_is_loading(reason):
                    log('验证码题库仍在加载，继续等待后再试')
                    time.sleep(3)
                    continue
                if solved:
                    time.sleep(3)
                    edit_count = edit_text_count(d, retries=3)
                    if is_sms_code_stage(d) or edit_count >= 2:
                        return True, reason
                    if recover_from_captcha_error_page(d):
                        continue
                    log('验证码动作执行后仍未进入短信页，继续检查当前页面')
                    last_captcha_reason = '验证码动作执行后仍未进入短信页'
                    continue
                log(f'jshook 未能完成验证码: {reason}')
                last_captcha_reason = reason
                should_refresh = (
                    solve_attempt >= 2
                    and (
                        '未识别' in reason
                        or '未能为题目' in reason
                        or '未返回动作' in reason
                        or '求解失败' in reason
                        or 'timeout' in reason.lower()
                    )
                )
                if should_refresh and solve_attempt < max_solve_attempts and ui_exists(d(text='换一换')):
                    log('验证码未解出，点击“换一换”后重试')
                    ui_click(d(text='换一换'))
                    time.sleep(2)
            if recover_from_captcha_error_page(d):
                continue

        if not interactive:
            if use_jshook_solver and jshook_command.strip():
                return False, f'captcha_failed_after_{max_solve_attempts}_attempts:{last_captcha_reason or "未进入短信页"}'
            return False, '触发安全验证，当前为非交互模式'
        log('⚠️ 触发安全验证，请手动完成后按 Enter 继续')
        input()
        time.sleep(2)
        edit_count = edit_text_count(d, retries=3)
        if is_sms_code_stage(d) or edit_count >= 2:
            return True, 'manual_captcha'
        return False, '人工处理后仍未进入验证码页面'

    rate_limit = detect_rate_limit_error(d)
    if rate_limit:
        return False, f'rate_limit:{rate_limit}'
    current = safe_app_current(d)
    if str(current.get('activity') or '').endswith('LoginActivity'):
        state_desc = _describe_send_button_states(d)
        if state_desc:
            return False, f'仍停留在登录页:{state_desc}'
    return False, '未进入验证码页面'


def buy_number(client: Any, provider: str, country: str, operator: str = 'any') -> Dict[str, Any]:
    kwargs = build_xhs_purchase_kwargs(provider, country, operator=operator)
    if provider == SMS_PROVIDER_FIVESIM:
        try:
            result = client.buy_number(**kwargs)
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        if result.get('id') and result.get('phone'):
            return {
                "success": True,
                "id": result.get('id'),
                "phone": result.get('phone'),
                "service": kwargs.get('operator'),
                "product": kwargs.get('product'),
                "provider": provider,
                "raw": result,
            }
        return {"success": False, "error": str(result)}

    result = client.buy_number(**kwargs)
    result["provider"] = provider
    return result


def is_no_number_error(result: Dict[str, Any]) -> bool:
    text = " ".join(
        str(result.get(key) or "")
        for key in ("error", "error_code", "message", "msg")
    ).lower()
    markers = [
        "no_numbers",
        "no numbers",
        "no number",
        "no free phones",
        "sold out",
        "无号",
        "没号",
        "暂无可用号码",
    ]
    return any(marker in text for marker in markers)


def is_sms_auth_error(result: Dict[str, Any]) -> bool:
    text = " ".join(
        str(result.get(key) or "")
        for key in ("error", "error_code", "message", "msg")
    ).lower()
    markers = [
        "401",
        "unauthorized",
        "forbidden",
        "invalid api key",
        "invalid token",
        "access denied",
    ]
    return any(marker in text for marker in markers)


def is_sms_rate_limit_error(result: Dict[str, Any]) -> bool:
    text = " ".join(
        str(result.get(key) or "")
        for key in ("error", "error_code", "message", "msg")
    ).lower()
    markers = [
        "429",
        "too many requests",
        "rate limit",
        "ratelimit",
        "请求过于频繁",
        "限流",
    ]
    return any(marker in text for marker in markers)


def is_sms_balance_error(result: Dict[str, Any]) -> bool:
    text = " ".join(
        str(result.get(key) or "")
        for key in ("error", "error_code", "message", "msg")
    ).lower()
    markers = [
        "not enough user balance",
        "not enough balance",
        "insufficient balance",
        "insufficient funds",
        "余额不足",
    ]
    return any(marker in text for marker in markers)


def resolve_provider_sequence(primary_provider: str, requested_country: str) -> List[Tuple[str, str]]:
    sequence: List[Tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    seen_providers: set[str] = set()

    normalized_primary = resolve_sms_provider(primary_provider)
    explicit_requested_country = bool(str(requested_country or '').strip())
    primary_country = normalize_xhs_sms_country(requested_country, normalized_primary)

    def add_pair(provider: str, country: str) -> None:
        pair = (provider, normalize_xhs_sms_country(country, provider))
        if pair in seen_pairs:
            return
        sequence.append(pair)
        seen_pairs.add(pair)
        seen_providers.add(provider)

    add_pair(normalized_primary, primary_country)

    if normalized_primary == SMS_PROVIDER_GRIZZLY and not explicit_requested_country:
        raw_candidates = str(os.environ.get("GRIZZLYSMS_COUNTRY_CANDIDATES") or "").split(",")
        for raw in raw_candidates:
            raw = str(raw or '').strip()
            if not raw:
                continue
            add_pair(normalized_primary, raw)

    for raw in str(os.environ.get("XHS_SMS_PROVIDER_FALLBACKS") or "").split(","):
        normalized = resolve_sms_provider(raw)
        if not normalized or normalized in seen_providers:
            continue
        add_pair(normalized, normalize_xhs_sms_country(requested_country, normalized))

    return sequence


def wait_for_sms_code(client: Any, order_id: Any, timeout_seconds: int) -> Optional[str]:
    try:
        return client.wait_for_sms(order_id, timeout=timeout_seconds, interval=3)
    except Exception:
        return None


def final_check_sms_code(client: Any, order_id: Any) -> Optional[str]:
    if not hasattr(client, "get_status"):
        return None
    try:
        status = client.get_status(order_id)
    except Exception:
        return None
    if status.get("success") and status.get("status") == "ok":
        return str(status.get("code") or "").strip() or None
    return None


def request_resend(client: Any, provider: str, order_id: Any) -> bool:
    if provider == SMS_PROVIDER_GRIZZLY:
        try:
            return bool(client.request_resend(order_id))
        except Exception:
            return False
    return False


def tap_resend_sms_code(d: Any) -> bool:
    """Tap the in-app resend control, including non-clickable text inside a button."""
    selectors = [
        d(text='重新发送'),
        d(textContains='重新发送'),
    ]
    for selector in selectors:
        if not ui_exists(selector):
            continue
        if click_selector_center(d, selector) or ui_click(selector):
            log('已点击页面“重新发送”')
            time.sleep(2)
            return True
    # 固定 1080x2340 登录页下，重发按钮通常在验证码输入框右侧；只在短信页兜底点击。
    if is_sms_code_stage(d):
        try:
            d.click(860, 640)
            log('已兜底点击页面“重新发送”')
            time.sleep(2)
            return True
        except Exception:
            return False
    return False


def finish_order(client: Any, provider: str, order_id: Any) -> None:
    try:
        if provider == SMS_PROVIDER_FIVESIM:
            client.finish_order(int(order_id))
        else:
            client.finish_order(order_id)
    except Exception:
        pass


def cancel_order(client: Any, provider: str, order_id: Any) -> bool:
    attempts = 3 if provider == SMS_PROVIDER_GRIZZLY else 1
    for attempt in range(1, attempts + 1):
        try:
            if provider == SMS_PROVIDER_GRIZZLY and hasattr(client, "get_status"):
                status = client.get_status(order_id)
                if status.get("success") and status.get("status") == "cancelled":
                    log(f"订单已是取消状态: {order_id}")
                    return True
            if provider == SMS_PROVIDER_FIVESIM:
                ok = client.cancel_order(int(order_id))
            else:
                ok = client.cancel_order(order_id)
            if ok is False:
                if provider == SMS_PROVIDER_GRIZZLY and hasattr(client, "get_status"):
                    status = client.get_status(order_id)
                    if status.get("success") and status.get("status") == "cancelled":
                        log(f"订单已是取消状态: {order_id}")
                        return True
                log(f"⚠️ 取消订单失败: {order_id} (第{attempt}/{attempts}次)")
                time.sleep(1)
                continue
            log(f"已取消订单: {order_id}")
            return True
        except Exception as exc:
            log(f"⚠️ 取消订单异常: {order_id} {exc} (第{attempt}/{attempts}次)")
            time.sleep(1)
    return False


def cancel_or_defer_order(
    client: Any,
    provider: str,
    order_id: Any,
    created_at: float,
    pending_cancellations: List[Dict[str, Any]],
) -> bool:
    min_age_seconds = 300 if provider == SMS_PROVIDER_GRIZZLY else 0
    elapsed = max(0.0, time.time() - float(created_at or 0))
    if min_age_seconds and elapsed < min_age_seconds:
        remaining = int(max(0, min_age_seconds - elapsed))
        if not any(str(item.get('order_id')) == str(order_id) for item in pending_cancellations):
            pending_cancellations.append({
                'provider': provider,
                'order_id': order_id,
                'created_at': float(created_at or time.time()),
            })
        log(f"Grizzly 订单需满5分钟后再取消，先挂起补偿取消: {order_id}（约剩余 {remaining}s）")
        return True
    return cancel_order(client, provider, order_id)


def flush_pending_cancellations(clients: Dict[str, Any], pending_cancellations: List[Dict[str, Any]], force: bool = False) -> None:
    if not pending_cancellations:
        return
    remaining: List[Dict[str, Any]] = []
    now = time.time()
    for item in pending_cancellations:
        provider = str(item.get('provider') or '')
        order_id = item.get('order_id')
        created_at = float(item.get('created_at') or now)
        if provider == SMS_PROVIDER_GRIZZLY and not force and now - created_at < 300:
            remaining.append(item)
            continue
        client = clients.get(provider)
        if client is None:
            remaining.append(item)
            continue
        if not cancel_order(client, provider, order_id):
            remaining.append(item)
    pending_cancellations[:] = remaining



def submit_sms_code_and_finalize(d: Any, code: str) -> Dict[str, Any]:
    log(f"收到验证码: {code}")
    if not set_edit_text(d, 1, str(code)):
        return {"success": False, "error": '未找到验证码输入框', "entered_sms_page": True, "sms_code": str(code)}
    transition = submit_login_and_wait_for_transition(d, timeout_seconds=18.0)
    transition_state = str(transition.get("state") or "")
    if transition_state == "birthday_failed":
        return {
            "success": False,
            "error": "生日补充页处理失败",
            "entered_sms_page": True,
            "sms_code": str(code),
            "sms_submit_state": transition,
        }
    if transition_state == "hard_error":
        texts = [str(item).strip() for item in transition.get("texts") or [] if str(item).strip()]
        return {
            "success": False,
            "error": " | ".join(texts) or "验证码提交后出现明确错误",
            "entered_sms_page": True,
            "sms_code": str(code),
            "sms_submit_state": transition,
        }
    dismiss_post_login_risk_prompt(d)
    handle_post_login_onboarding(d, timeout_seconds=8.0)
    current = safe_app_current(d)
    activity = current.get('activity', '')
    if 'Index' in activity or ui_exists(d(text='我')) or ui_exists(d(description='我')):
        return {
            "success": True,
            "sms_code": str(code),
            "entered_sms_page": True,
        }
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ""
    if _post_login_onboarding_visible(xml_text, activity):
        handle_post_login_onboarding(d, timeout_seconds=6.0)
        return {
            "success": True,
            "sms_code": str(code),
            "entered_sms_page": True,
        }
    if birthday_gate_visible(d):
        log('检测到生日补充页，自动填写后继续')
        if complete_birthday_gate(d):
            dismiss_post_login_risk_prompt(d)
            handle_post_login_onboarding(d, timeout_seconds=6.0)
            current = safe_app_current(d)
            activity = current.get('activity', '')
            if 'Index' in activity or ui_exists(d(text='我')) or ui_exists(d(description='我')) or not birthday_gate_visible(d):
                return {
                    "success": True,
                    "sms_code": str(code),
                    "entered_sms_page": True,
                }
        return {
            "success": False,
            "error": '生日补充页处理失败',
            "entered_sms_page": True,
            "sms_code": str(code),
        }
    texts = detect_login_error_texts(d)
    if any('生日' in text for text in texts):
        log('OCR 命中生日补充页，自动填写后继续')
        if complete_birthday_gate(d):
            dismiss_post_login_risk_prompt(d)
            handle_post_login_onboarding(d, timeout_seconds=6.0)
            return {
                "success": True,
                "sms_code": str(code),
                "entered_sms_page": True,
            }
    if any(any(marker in text for marker in POST_LOGIN_RISK_MARKERS) for text in texts):
        if dismiss_post_login_risk_prompt(d):
            current = safe_app_current(d)
            activity = current.get('activity', '')
            if 'Index' in activity or ui_exists(d(text='我')) or ui_exists(d(description='我')):
                return {
                    "success": True,
                    "sms_code": str(code),
                    "entered_sms_page": True,
                }
    if texts_look_like_logged_in_home(texts):
        log("OCR 已显示首页/信息流，但暂未采集到小红书号，先按待核实处理，不计有效成功")
        return {
            "success": True,
            "error": "login_likely_but_account_not_collected",
            "sms_code": str(code),
            "entered_sms_page": True,
            "login_likely_success": True,
            "account_collect_error": "登录疑似成功但暂未抓到个人主页资料，未计入有效成功",
        }
    if transition_state in {"sms_page_still_active", "timeout"}:
        error_prefix = "验证码已提交但仍停留短信登录页" if transition_state == "sms_page_still_active" else "验证码已提交但登录页未完成跳转"
        return {
            "success": False,
            "error": f"{error_prefix}: {activity or transition.get('activity') or 'unknown'}",
            "entered_sms_page": True,
            "sms_code": str(code),
            "sms_submit_state": transition,
        }
    if texts:
        return {
            "success": False,
            "error": ' | '.join(texts),
            "entered_sms_page": True,
            "sms_code": str(code),
        }
    return {
        "success": False,
        "error": f"登录失败: {activity or 'unknown'}",
        "entered_sms_page": True,
        "sms_code": str(code),
    }


def recover_and_submit_existing_sms_code(
    d: Any,
    client: Any,
    order_id: Any,
    country_meta: Dict[str, Any],
    phone_no_country: str,
) -> Optional[Dict[str, Any]]:
    code = final_check_sms_code(client, order_id)
    if not code:
        return None
    log(f"后台已返回验证码，尝试恢复验证码页并填入: {code}")
    for _ in range(3):
        if edit_text_count(d, retries=3) >= 2:
            fresh_code = final_check_sms_code(client, order_id) or code
            return submit_sms_code_and_finalize(d, fresh_code)
        ok, _ = navigate_to_phone_login(d)
        if not ok:
            time.sleep(2)
            continue
        if not phone_login_has_country(d, country_meta):
            ok_country, _ = switch_country_if_needed(d, country_meta)
            if not ok_country:
                time.sleep(2)
                continue
        ensure_login_agreement_checked(d)
        if not set_edit_text(d, 0, phone_no_country):
            time.sleep(2)
            continue
        ok, _ = trigger_send_code(d)
        if not ok:
            time.sleep(2)
            continue
        time.sleep(3)
    if edit_text_count(d, retries=3) >= 2:
        fresh_code = final_check_sms_code(client, order_id) or code
        return submit_sms_code_and_finalize(d, fresh_code)
    return {
        "success": False,
        "error": '后台已有验证码，但未恢复到验证码页',
        "entered_sms_page": False,
        "sms_code": str(code),
    }


def register_with_single_number(
    d: Any,
    client: Any,
    provider: str,
    phone: str,
    phone_no_country: str,
    order_id: Any,
    country_meta: Dict[str, Any],
    interactive: bool,
    sms_wait_retries: int,
    sms_wait_timeout_seconds: int,
    captcha_solver: str = '',
    jshook_command: str = '',
    already_prepared: bool = False,
) -> Dict[str, Any]:
    prepared_phase = 'ok'
    if not already_prepared:
        ok, reason = prepare_phone_login_page(
            d,
            country_meta,
            interactive=interactive,
            captcha_solver=captcha_solver,
            jshook_command=jshook_command,
        )
        if not ok:
            return {"success": False, "error": reason, "entered_sms_page": False}
        prepared_phase = reason

    if prepared_phase == 'sms_page' or is_sms_code_stage(d) or edit_text_count(d, retries=3) >= 2:
        log('已在短信验证码页，直接等待短信')
        ok, phase = True, 'sms_page'
    else:
        log(f"输入手机号: {phone_no_country}")
        if not set_edit_text(d, 0, phone_no_country):
            return {"success": False, "error": '未找到手机号输入框', "entered_sms_page": False}

        log('获取验证码')
        ok, reason = trigger_send_code(d)
        if not ok:
            if is_explicit_send_code_failure_error(reason):
                log(f"发码明确失败，当前号码不等待，直接换号: {reason}")
                return {"success": False, "error": reason, "entered_sms_page": False, "send_code_failed": True}
            if reason in {"still_login_page", "left_login_page"}:
                log(f"发码后暂未进入目标页（{reason}），继续检查验证码/短信页")
            else:
                return {"success": False, "error": reason, "entered_sms_page": False}

        ok, phase = wait_for_sms_page_or_manual_captcha(
            d,
            interactive,
            captcha_solver=captcha_solver,
            jshook_command=jshook_command,
        )
    if not ok and phase in {"still_login_page", "left_login_page"}:
        return {"success": False, "error": f"device_risk_send_code_failed:{phase}", "entered_sms_page": False}
    if not ok:
        recovered = recover_and_submit_existing_sms_code(
            d=d,
            client=client,
            order_id=order_id,
            country_meta=country_meta,
            phone_no_country=phone_no_country,
        )
        if recovered is not None:
            return recovered
        return {"success": False, "error": phase, "entered_sms_page": False}

    # 每次等短信的时长严格跟随配置；不要在最后一轮偷偷拉长等待，
    # 否则“60 秒后重发 / 换号”的节奏会被拖慢。
    final_retry_timeout_seconds = sms_wait_timeout_seconds
    final_retry_timeout_override = str(os.environ.get('XHS_SMS_FINAL_WAIT_TIMEOUT_SECONDS') or '').strip()
    if final_retry_timeout_override:
        try:
            final_retry_timeout_seconds = max(1, int(float(final_retry_timeout_override)))
        except Exception:
            final_retry_timeout_seconds = max(sms_wait_timeout_seconds, 70)

    for retry_index in range(1, sms_wait_retries + 1):
        current_timeout = sms_wait_timeout_seconds
        if retry_index == sms_wait_retries:
            current_timeout = final_retry_timeout_seconds
        log(f"等待验证码(第{retry_index}次，最多{current_timeout}秒)")
        code = wait_for_sms_code(client, order_id, current_timeout)
        if code:
            return submit_sms_code_and_finalize(d, code)

        if retry_index < sms_wait_retries:
            log('未收到验证码，尝试重新发送')
            tapped_resend = tap_resend_sms_code(d)
            provider_resend = request_resend(client, provider, order_id)
            if provider_resend:
                log('接码平台已请求重新发送')
            elif not tapped_resend:
                log('页面和接码平台均未确认重发，继续等待当前订单')

    log('换号前最后检查一次验证码状态')
    final_code = final_check_sms_code(client, order_id)
    if final_code:
        return submit_sms_code_and_finalize(d, final_code)

    return {"success": False, "error": 'sms_not_received_after_send', "entered_sms_page": True}


def try_collect_success_after_failed_submit(
    d: Any,
    *,
    cloud_ip: str,
    adb_port: str,
    phone: str,
    order_id: Any,
    sms_code: Optional[str],
    country: str,
    service: Optional[str],
    product: Optional[str],
    script_name: str,
) -> Optional[Dict[str, Any]]:
    try:
        stats_result = collect_and_store_account_record(
            d=d,
            cloud_ip=cloud_ip,
            adb_port=adb_port,
            registration_phone=phone,
            order_id=order_id,
            sms_code=sms_code,
            country=country,
            service=service,
            product=product,
            script_name=script_name,
        )
    except Exception as exc:
        log(f"⚠️ 提交验证码后即时采集账号失败: {exc}")
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if is_home_xml(xml_text):
            log("已进入首页但暂未采集到个人主页资料，先不计有效成功，避免封控/掉线误判")
        return None

    record = dict(stats_result.get('record') or {})
    xhs_user_id = str(record.get('xhs_user_id') or '').strip()
    if not xhs_user_id:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if is_home_xml(xml_text):
            log("已进入首页但账号资料不完整，先不计有效成功，避免封控/掉线误判")
        return None
    log(f"✅ 提交验证码后即时采集到小红书号: {xhs_user_id}")
    return {
        'record': record,
        'stats_result': stats_result,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='小红书注册脚本（恢复版 optimized）')
    parser.add_argument('cloud_ip')
    parser.add_argument('adb_port')
    parser.add_argument('sms_api_key', nargs='?')
    parser.add_argument('--sms-provider', default=os.environ.get('XHS_SMS_PROVIDER', 'grizzly_sms'))
    parser.add_argument('--sms-country', default='')
    parser.add_argument('--sms-operator', default=os.environ.get('XHS_SMS_OPERATOR') or os.environ.get('FIVESIM_OPERATOR') or 'any')
    parser.add_argument('--sms-api-key', dest='sms_api_key_flag', default='')
    parser.add_argument('--sms-wait-retries', type=int, default=int(os.environ.get('XHS_SMS_WAIT_RETRIES', '2')))
    parser.add_argument('--sms-wait-timeout-seconds', type=int, default=int(os.environ.get('XHS_SMS_WAIT_TIMEOUT_SECONDS', '60')))
    parser.add_argument('--max-used-phones', type=int, default=int(os.environ.get('XHS_MAX_USED_PHONES', '4')))
    parser.add_argument('--max-acquired-phones', type=int, default=int(os.environ.get('XHS_MAX_ACQUIRED_PHONES', '4')))
    parser.add_argument('--interactive', action='store_true')
    parser.add_argument('--non-interactive', action='store_true')
    parser.add_argument('--captcha-solver', default=os.environ.get('XHS_CAPTCHA_SOLVER', 'jshook'))
    parser.add_argument('--jshook-command', default=os.environ.get('XHS_JSHOOK_COMMAND') or default_jshook_command())
    parser.add_argument('--jshook-url', default=os.environ.get('XHS_JSHOOK_URL', ''))
    parser.add_argument('--trace-file', default='')
    parser.add_argument('--summary-file', default='')
    parser.add_argument('--cloud-name', default=os.environ.get('XHS_CURRENT_CLOUD_NAME', ''))
    parser.add_argument('--local-model', default=os.environ.get('MYT_XHS_TARGET_MODEL', 'SM-S9260_v9'))
    parser.add_argument('--host-api-url', default=os.environ.get('MYT_HOST_API_URL', 'http://127.0.0.1:8000'))
    return parser


def main() -> int:
    ensure_adb_path()
    args = build_parser().parse_args()
    primary_provider = resolve_sms_provider(args.sms_provider)
    sms_operator = str(args.sms_operator or 'any').strip() or 'any'
    provider_label = sms_provider_label(primary_provider)
    explicit_key = args.sms_api_key_flag or args.sms_api_key
    provider_sequence = resolve_provider_sequence(primary_provider, args.sms_country)
    serial = f"{args.cloud_ip}:{args.adb_port}"
    current_cloud_name = str(args.cloud_name or '').strip() or resolve_cloud_name_by_adb_port(args.host_api_url, args.adb_port) or ''

    log('=== 小红书注册（恢复版 optimized） ===')
    log(f'云机: {serial}')
    log(f'接码平台: {provider_label}')
    log(f'接码顺序: {" -> ".join(f"{sms_provider_label(p)}:{c}" for p, c in provider_sequence)}')
    if sms_operator.lower() != 'any':
        log(f'接码运营商: {sms_operator}')
    clients: Dict[str, Any] = {}
    provider_index = 0

    acquired_count = 0
    used_count = 0
    no_number_attempts = 0
    rate_limit_attempts = 0
    primary_country_no_number_attempts = 0
    stale_sms_page_recovery_failures = 0
    primary_country_no_number_retry_limit = max(1, int(os.environ.get('XHS_PRIMARY_COUNTRY_NO_NUMBER_RETRIES', '3')))
    max_no_number_attempts = max(6, int(os.environ.get('XHS_MAX_NO_NUMBER_POLLS', '20')))
    max_rate_limit_attempts = max(1, int(os.environ.get('XHS_MAX_RATE_LIMIT_POLLS', '3')))
    phone_attempts: List[Dict[str, Any]] = []
    pending_cancellations: List[Dict[str, Any]] = []
    current_provider = primary_provider
    current_country = provider_sequence[0][1] if provider_sequence else "australia"
    primary_country = current_country

    try:
        d = reconnect_device_with_recovery(serial, current_cloud_name)
        while acquired_count < args.max_acquired_phones and used_count < args.max_used_phones:
            flush_pending_cancellations(clients, pending_cancellations)
            if acquired_count > 0 or used_count > 0:
                try:
                    d = stabilize_device_before_next_job(serial, current_cloud_name)
                except Exception as exc:
                    log(f"下一任务前设备稳定检查失败，走重连恢复后继续: {exc}")
                    d = reconnect_device_with_recovery(serial, current_cloud_name)
            current_provider, current_country = provider_sequence[min(provider_index, len(provider_sequence) - 1)]
            country_meta = COUNTRY_CONFIG.get(current_country)
            if not country_meta:
                emit_result({
                    "success": False,
                    "error": f"注册脚本暂不支持在小红书登录页选择该接码国家: {current_country}",
                    "sms_provider": current_provider,
                    "sms_country": current_country,
                })
                return 1
            if current_provider not in clients:
                provider_api_key = resolve_sms_api_key(
                    current_provider,
                    explicit_key=explicit_key if current_provider == primary_provider else None,
                )
                if not provider_api_key:
                    emit_result({
                        "success": False,
                        "error": f"未提供 {sms_provider_label(current_provider)} API Key",
                        "sms_provider": current_provider,
                    })
                    return 1
                clients[current_provider] = build_sms_client(current_provider, provider_api_key)
            client = clients[current_provider]

            current_device = d
            pre_sms_flow_retries = max(1, int(os.environ.get('XHS_PRE_SMS_FLOW_RETRIES', '3')))
            page_ready = False
            page_ready_error = '未进入手机号登录页'
            page_ready_phase = ''
            for preflight_attempt in range(pre_sms_flow_retries):
                try:
                    page_ready, page_ready_error = prepare_phone_login_page(
                        current_device,
                        country_meta,
                        interactive=args.interactive,
                        captcha_solver=args.captcha_solver,
                        jshook_command=args.jshook_command,
                    )
                except Exception as exc:
                    if preflight_attempt + 1 < pre_sms_flow_retries and is_device_offline_error(exc):
                        log("登录页预检时检测到 device offline，重连设备后重试")
                        current_device = reconnect_device_with_recovery(serial, current_cloud_name)
                        d = current_device
                        time.sleep(3)
                        continue
                    raise
                if page_ready:
                    page_ready_phase = str(page_ready_error or 'ok')
                    d = current_device
                    break
                if preflight_attempt + 1 < pre_sms_flow_retries:
                    log(f"登录页预检失败，继续重试（{preflight_attempt + 2}/{pre_sms_flow_retries}）: {page_ready_error}")
                    time.sleep(3)
            if not page_ready:
                emit_result({
                    "success": False,
                    "error": page_ready_error,
                    "sms_provider": current_provider,
                    "sms_country": current_country,
                    "used_phone_count": used_count,
                    "purchased_phone_count": acquired_count,
                    "phone_attempts": phone_attempts,
                })
                return 1

            # 换号前必须回到手机号输入页。
            # 之前这里如果停留在上一个号码的“短信验证码页”，新买的号码还没输入，
            # 后面却会直接等待短信，导致 65s+65s 的纯无效等待，甚至连续买号空耗。
            if page_ready_phase == 'sms_page' or is_sms_code_stage(d) or edit_text_count(d, retries=2) >= 2:
                log('换新号码前检测到仍在短信验证码页，先返回手机号输入页，避免用旧验证码页等待新号码')
                if not return_to_phone_input_page(d, country_meta):
                    stale_sms_page_recovery_failures += 1
                    log(
                        '旧短信页返回后暂未验收到手机号输入页，继续在同一轮注册里恢复登录页；'
                        '不交给调度器重跑完整环境'
                    )
                    try:
                        recovered_ready, recovered_phase = prepare_phone_login_page(
                            d,
                            country_meta,
                            interactive=args.interactive,
                            captcha_solver=args.captcha_solver,
                            jshook_command=args.jshook_command,
                        )
                    except Exception as exc:
                        log(f'同轮恢复手机号登录页异常，稍后继续恢复: {exc}')
                        recovered_ready, recovered_phase = False, ''
                    if recovered_ready and recovered_phase != 'sms_page' and not is_sms_code_stage(d):
                        stale_sms_page_recovery_failures = 0
                        ensure_login_agreement_checked(d)
                    else:
                        if stale_sms_page_recovery_failures >= max(3, pre_sms_flow_retries + 1):
                            emit_result({
                                "success": False,
                                "error": 'stale_sms_page_recovery_failed',
                                "sms_provider": current_provider,
                                "sms_country": current_country,
                                "used_phone_count": used_count,
                                "purchased_phone_count": acquired_count,
                                "phone_attempts": phone_attempts,
                            })
                            return 1
                        time.sleep(2)
                        continue
                else:
                    stale_sms_page_recovery_failures = 0
                ensure_login_agreement_checked(d)
            else:
                stale_sms_page_recovery_failures = 0

            next_phone_index = acquired_count + 1
            log("\n" + "=" * 60)
            log(f"第{next_phone_index}个号码")
            log("=" * 60)
            log(f"当前平台: {sms_provider_label(current_provider)} / {current_country}")
            result = buy_number(client, current_provider, current_country, operator=sms_operator)
            if not result.get('success'):
                error_text = result.get('error') or result.get('error_code') or 'buy_failed'
                phone_attempts.append({
                    "order_id": result.get('id'),
                    "phone": result.get('phone'),
                    "success": False,
                    "error": error_text,
                    "provider": current_provider,
                    "country": current_country,
                })
                log(f"❌ 购买失败: {error_text}")
                if is_sms_auth_error(result):
                    emit_result({
                        "success": False,
                        "error": f"接码平台鉴权失败，请检查 {sms_provider_label(current_provider)} API Key 是否正确且已持久化配置",
                        "detail": error_text,
                        "sms_provider": current_provider,
                        "sms_country": current_country,
                        "used_phone_count": used_count,
                        "purchased_phone_count": acquired_count,
                        "phone_attempts": phone_attempts,
                    })
                    return 1
                if is_sms_rate_limit_error(result):
                    rate_limit_attempts += 1
                    if rate_limit_attempts >= max_rate_limit_attempts:
                        emit_result({
                            "success": False,
                            "error": f"{sms_provider_label(current_provider)} 接码请求被限流，请稍后重试或切换国家/运营商",
                            "detail": error_text,
                            "sms_provider": current_provider,
                            "sms_country": current_country,
                            "used_phone_count": used_count,
                            "purchased_phone_count": acquired_count,
                            "phone_attempts": phone_attempts,
                        })
                        return 1
                    log(f"⚠️ 检测到接码平台限流，等待 10 秒后重试（{rate_limit_attempts}/{max_rate_limit_attempts}）")
                    time.sleep(10)
                    continue
                rate_limit_attempts = 0
                if is_sms_balance_error(result):
                    if provider_index + 1 < len(provider_sequence):
                        provider_index += 1
                        next_provider, next_country = provider_sequence[provider_index]
                        log(
                            f"⚠️ {sms_provider_label(current_provider)} 余额不足，切到后备平台: "
                            f"{sms_provider_label(next_provider)} / {next_country}"
                        )
                        time.sleep(2)
                        continue
                    emit_result({
                        "success": False,
                        "error": f"{sms_provider_label(current_provider)} 余额不足，请充值后重试",
                        "detail": error_text,
                        "sms_provider": current_provider,
                        "sms_country": current_country,
                        "used_phone_count": used_count,
                        "purchased_phone_count": acquired_count,
                        "phone_attempts": phone_attempts,
                    })
                    return 1
                if is_no_number_error(result):
                    no_number_attempts += 1
                    if current_provider == primary_provider and current_country == primary_country:
                        primary_country_no_number_attempts += 1
                    else:
                        primary_country_no_number_attempts = 0
                    if (
                        current_provider == primary_provider
                        and current_country == primary_country
                        and provider_index + 1 < len(provider_sequence)
                        and primary_country_no_number_attempts < primary_country_no_number_retry_limit
                    ):
                        log(
                            f"{sms_country_label(primary_country)} 暂时无号，"
                            f"先继续轮询主国家（{primary_country_no_number_attempts}/{primary_country_no_number_retry_limit}）"
                        )
                    elif (
                        current_provider == primary_provider
                        and provider_index + 1 < len(provider_sequence)
                    ):
                        provider_index += 1
                        primary_country_no_number_attempts = 0
                        next_provider, next_country = provider_sequence[provider_index]
                        log(f"主平台暂时无号，切到后备平台: {sms_provider_label(next_provider)} / {next_country}")
                    else:
                        log(f"当前平台暂时无号，等待 5 秒后继续轮询（{no_number_attempts}/{max_no_number_attempts}）")
                    if no_number_attempts >= max_no_number_attempts:
                        emit_result({
                            "success": False,
                            "error": 'no_numbers_exhausted',
                            "sms_provider": current_provider,
                            "sms_country": current_country,
                            "used_phone_count": used_count,
                            "purchased_phone_count": acquired_count,
                            "phone_attempts": phone_attempts,
                        })
                        return 1
                    time.sleep(5)
                    continue
                time.sleep(3)
                continue

            acquired_count += 1
            no_number_attempts = 0
            rate_limit_attempts = 0
            order_id = result.get('id')
            order_created_at = time.time()
            phone = str(result.get('phone') or '').strip()
            phone_no_country = phone_without_country(phone, country_meta['dial_code'])
            if not phone_matches_country(phone, country_meta['dial_code']):
                log(f"❌ 号码国家不匹配，期望 {country_meta['dial_code']}，实际 {phone}，取消当前订单")
                phone_attempts.append({
                    "order_id": order_id,
                    "phone": phone,
                    "success": False,
                    "error": f"号码国家不匹配: expected {country_meta['dial_code']}, got {phone}",
                    "entered_sms_page": False,
                    "provider": current_provider,
                    "country": current_country,
                })
                cancel_or_defer_order(client, current_provider, order_id, order_created_at, pending_cancellations)
                time.sleep(2)
                continue
            log(f"✓ {phone} (订单{order_id})")

            if current_provider == SMS_PROVIDER_GRIZZLY:
                try:
                    client.mark_ready(order_id)
                except Exception:
                    pass

            # 双保险：买到新号码后、真正输入前，再确认没有卡在旧短信验证码页。
            if is_sms_code_stage(d) or edit_text_count(d, retries=2) >= 2:
                log('输入新号码前仍检测到旧短信验证码页，返回手机号输入页后再继续')
                if not return_to_phone_input_page(d, country_meta):
                    log('输入新号码前返回校验未通过，先尝试同轮恢复手机号登录页，不重启完整流程')
                    try:
                        recovered_ready, recovered_phase = prepare_phone_login_page(
                            d,
                            country_meta,
                            interactive=args.interactive,
                            captcha_solver=args.captcha_solver,
                            jshook_command=args.jshook_command,
                        )
                    except Exception as exc:
                        log(f'输入新号码前恢复手机号登录页异常: {exc}')
                        recovered_ready, recovered_phase = False, ''
                    if not recovered_ready or recovered_phase == 'sms_page' or is_sms_code_stage(d):
                        phone_attempts.append({
                            "order_id": order_id,
                            "phone": phone,
                            "success": False,
                            "error": 'stale_sms_page_before_input_new_phone',
                            "entered_sms_page": False,
                            "provider": current_provider,
                            "country": current_country,
                        })
                        cancel_or_defer_order(client, current_provider, order_id, order_created_at, pending_cancellations)
                        log('本次新号码尚未输入，已取消/挂起订单，继续同一轮恢复后再买下一个号码')
                        time.sleep(2)
                        continue
                ensure_login_agreement_checked(d)

            attempt_result = None
            for register_attempt in range(pre_sms_flow_retries):
                try:
                    attempt_result = register_with_single_number(
                        d=current_device,
                        client=client,
                        provider=current_provider,
                        phone=phone,
                        phone_no_country=phone_no_country,
                        order_id=order_id,
                        country_meta=country_meta,
                        interactive=args.interactive,
                        sms_wait_retries=args.sms_wait_retries,
                        sms_wait_timeout_seconds=args.sms_wait_timeout_seconds,
                        captcha_solver=args.captcha_solver,
                        jshook_command=args.jshook_command,
                        already_prepared=(register_attempt == 0),
                    )
                except Exception as exc:
                    if register_attempt == 0 and is_device_offline_error(exc):
                        log("检测到 device offline，重连设备后重试当前号码")
                        current_device = reconnect_device_with_recovery(serial, current_cloud_name)
                        d = current_device
                        time.sleep(3)
                        continue
                    raise
                if register_attempt == 0 and str(attempt_result.get("error") or "").lower() == "device offline":
                    log("检测到 device offline，重连设备后重试当前号码")
                    current_device = reconnect_device_with_recovery(serial, current_cloud_name)
                    d = current_device
                    time.sleep(3)
                    continue
                if not attempt_result.get("success") and not attempt_result.get("entered_sms_page"):
                    error_text = str(attempt_result.get('error') or '')
                    if error_text.startswith('captcha_failed_after_'):
                        log(f"验证码已达到本轮最大尝试次数，结束当前流程并交给调度器重跑完整流程: {error_text}")
                        break
                    if attempt_result.get('send_code_failed') or is_explicit_send_code_failure_error(error_text):
                        log(f"当前号码验证码发送失败，取消/挂起后直接换新手机号: {error_text}")
                        break
                    if error_text.startswith('rate_limit:') and register_attempt + 1 < pre_sms_flow_retries:
                        marker = error_text.split(':', 1)[1]
                        log(f"检测到发送验证码受限：{marker}，重新设置机型后继续")
                        if refresh_model_after_rate_limit(current_cloud_name, args.local_model, args.host_api_url):
                            time.sleep(8)
                            current_device = reconnect_device_with_recovery(serial, current_cloud_name)
                            d = current_device
                            clear_xhs_data(current_device)
                            continue
                        log('重新设置机型失败，继续按原流程重试')
                    if register_attempt + 1 < pre_sms_flow_retries:
                        log(f"尚未进入短信页，先恢复登录页并继续复用当前号码重试（{register_attempt + 2}/{pre_sms_flow_retries}）")
                        try:
                            return_to_phone_input_page(d, country_meta)
                        except Exception:
                            pass
                        time.sleep(3)
                        continue
                d = current_device
                break
            if attempt_result is None:
                attempt_result = {"success": False, "error": "device offline", "entered_sms_page": False}
            if (
                not attempt_result.get('success')
                and attempt_result.get('entered_sms_page')
                and (
                    attempt_result.get('sms_code')
                    or attempt_result.get('login_likely_success')
                    or texts_look_like_logged_in_home([str(attempt_result.get('error') or '')])
                )
            ):
                instant_collect = try_collect_success_after_failed_submit(
                    d=d,
                    cloud_ip=args.cloud_ip,
                    adb_port=args.adb_port,
                    phone=phone,
                    order_id=order_id,
                    sms_code=attempt_result.get('sms_code'),
                    country=current_country,
                    service=result.get('service'),
                    product=result.get('product'),
                    script_name=os.path.basename(__file__),
                )
                if instant_collect:
                    attempt_result = dict(attempt_result)
                    attempt_result['success'] = True
                    attempt_result['instant_collect_success'] = True
                    attempt_result['stats_result'] = instant_collect.get('stats_result')
                    attempt_result['collected_record'] = instant_collect.get('record')
                elif texts_look_like_logged_in_home([str(attempt_result.get('error') or '')]):
                    log("验证码提交后疑似看到首页/信息流，但未抓到账号资料，不计有效成功")
                    attempt_result = dict(attempt_result)
                    attempt_result['success'] = False
                    attempt_result['login_likely_success'] = True
                    attempt_result['account_collect_error'] = "登录疑似成功但暂未抓到个人主页资料，未计入有效成功"
            if attempt_result.get('success') or attempt_result.get('entered_sms_page'):
                used_count += 1
            phone_attempts.append({
                "order_id": order_id,
                "phone": phone,
                "success": bool(attempt_result.get('success')),
                "error": attempt_result.get('error'),
                "entered_sms_page": bool(attempt_result.get('entered_sms_page')),
                "provider": current_provider,
                "country": current_country,
                "send_code_failed": bool(attempt_result.get('send_code_failed')),
                "sms_code_received": bool(attempt_result.get('sms_code')),
                "sms_submit_state": attempt_result.get('sms_submit_state'),
                "login_likely_success": bool(attempt_result.get('login_likely_success')),
            })

            if attempt_result.get('success'):
                finish_order(client, current_provider, order_id)
                final_result: Dict[str, Any] = {
                    "success": True,
                    "registration_phone": phone,
                    "sms_phone": phone,
                    "sms_order_id": str(order_id),
                    "sms_provider": current_provider,
                    "sms_country": current_country,
                    "sms_code": attempt_result.get('sms_code'),
                    "used_phone_count": used_count,
                    "purchased_phone_count": acquired_count,
                    "phone_attempts": phone_attempts,
                }
                try:
                    stats_result = attempt_result.get('stats_result')
                    if attempt_result.get('skip_account_collection'):
                        final_result['login_likely_success'] = True
                        final_result['account_collect_error'] = attempt_result.get('account_collect_error')
                        emit_result(final_result)
                        return 0
                    if not stats_result:
                        stats_result = collect_and_store_account_record(
                            d=d,
                            cloud_ip=args.cloud_ip,
                            adb_port=args.adb_port,
                            registration_phone=phone,
                            order_id=order_id,
                            sms_code=attempt_result.get('sms_code'),
                            country=current_country,
                            service=result.get('service'),
                            product=result.get('product'),
                            script_name=os.path.basename(__file__),
                        )
                    record = stats_result.get('record', {})
                    final_result['nickname'] = record.get('nickname')
                    final_result['xhs_user_id'] = record.get('xhs_user_id')
                    final_result['account_report'] = {
                        'csv_path': stats_result.get('csv_path'),
                        'jsonl_path': stats_result.get('jsonl_path'),
                        'summary_path': stats_result.get('summary_path'),
                    }
                except Exception as exc:
                    final_result['account_collect_error'] = str(exc)
                    log(f"⚠️ 账号统计写入失败: {exc}")
                if not str(final_result.get('xhs_user_id') or '').strip():
                    final_result['success'] = True
                    final_result['error'] = 'account_not_collected_after_login'
                    final_result['login_likely_success'] = True
                    final_result.setdefault(
                        'account_collect_error',
                        '登录疑似成功但未采集到小红书号，未计入有效成功',
                    )
                    log("⚠️ 登录疑似成功但未采集到小红书号，本次先按注册成功处理，后续可补采集/补资料")
                    emit_result(final_result)
                    return 0
                emit_result(final_result)
                return 0

            log(f"❌ 失败: {attempt_result.get('error') or '未知错误'}")
            if not attempt_result.get('entered_sms_page'):
                cancel_or_defer_order(client, current_provider, order_id, order_created_at, pending_cancellations)
                if attempt_result.get('send_code_failed') or is_explicit_send_code_failure_error(attempt_result.get('error')):
                    time.sleep(2)
                    continue
                emit_result({
                    "success": False,
                    "error": attempt_result.get('error') or '未进入短信页',
                    "sms_provider": current_provider,
                    "sms_country": current_country,
                    "used_phone_count": used_count,
                    "purchased_phone_count": acquired_count,
                    "phone_attempts": phone_attempts,
                })
                return 1
            cancel_or_defer_order(client, current_provider, order_id, order_created_at, pending_cancellations)
            time.sleep(2)

        last_attempt_error = str((phone_attempts[-1] if phone_attempts else {}).get('error') or '').strip()
        if not last_attempt_error:
            last_attempt_error = 'sms_not_received_after_phone_limit'
        if any(bool(item.get('sms_code_received')) for item in phone_attempts):
            final_error = f"sms_code_received_but_login_not_confirmed:{last_attempt_error}"
        else:
            final_error = 'sms_not_received_after_phone_limit'
        emit_result({
            "success": False,
            "error": final_error,
            "sms_provider": current_provider,
            "sms_country": current_country,
            "used_phone_count": used_count,
            "purchased_phone_count": acquired_count,
            "phone_attempts": phone_attempts,
            "pending_cancel_orders": [str(item.get('order_id')) for item in pending_cancellations],
        })
        return 1
    except Exception as exc:
        log(f"❌ {exc}")
        traceback.print_exc()
        emit_result({
            "success": False,
            "error": str(exc),
            "sms_provider": current_provider,
            "sms_country": current_country,
            "used_phone_count": used_count,
            "purchased_phone_count": acquired_count,
            "phone_attempts": phone_attempts,
            "pending_cancel_orders": [str(item.get('order_id')) for item in pending_cancellations],
        })
        return 1
    finally:
        try:
            flush_pending_cancellations(clients, pending_cancellations, force=True)
        except Exception:
            pass
        for client in clients.values():
            try:
                client.close()
            except Exception:
                pass


if __name__ == '__main__':
    raise SystemExit(main())
