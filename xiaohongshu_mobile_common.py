#!/usr/bin/env python3
"""
小红书移动端公共助手
====================

把常用的启动、导航、选图、输入逻辑收敛到一处，方便脚本重复复用。
"""

import re
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

XHS_MAIN_ACTIVITY = "com.xingin.xhs/.index.v2.IndexActivityV2"
PROFILE_EDIT_DEFAULT_BUDGET_SECONDS = 120.0
PROFILE_EDIT_LOADING_RECOVERY_SECONDS = 2.5
PROFILE_EDIT_RETRY_LOADING_RECOVERY_SECONDS = 2.0
NETWORK_ISSUE_MARKERS = [
    "当前网络不佳",
    "网络异常",
    "网络不佳",
    "网络请求失败",
    "加载失败",
    "刷新重试",
    "无网络连接",
    "请检查网络",
]
ACCOUNT_RISK_PROMPT_MARKERS = [
    "安全保护已启动",
    "检测到账号风险",
    "需要验证身份",
    "去验证",
    "账号异常",
]

# 这组只用于“明确封禁/限制”判定；不能把普通资料保存失败、未进主页等宽泛失败算封禁。
ACCOUNT_BAN_PROMPT_MARKERS = [
    "修改权限已被封禁",
    "修改资料权限已被封禁",
    "资料修改权限已被封禁",
    "编辑资料权限已被封禁",
    "修改权限被封禁",
    "资料修改权限被封禁",
    "编辑资料权限被封禁",
    "修改权限已封禁",
    "账号已被封禁",
    "账号被封禁",
    "账号封禁",
    "该账号已封禁",
    "已被封禁",
    "封禁",
    "账号已被禁用",
    "账号被禁用",
    "账号禁用",
    "该账号已禁用",
    "禁用",
    "账号已被限制",
    "账号被限制",
    "限制使用",
    "账号限制",
    "违反社区规范",
    "违反社区规则",
    "违反相关规定",
    "违规",
    "账号已被处置",
    "账号被处置",
]

_U2_MODULE = None
_U2_IMPORT_ERROR = None
_RESOLVE_DEVICE_HOST_FN = None
_RESOLVE_DEVICE_HOST_IMPORT_ATTEMPTED = False


def _is_private_like_host(value):
    text = str(value or "").strip()
    if not text:
        return False
    if text == "localhost" or text.startswith(("10.", "127.", "192.168.")):
        return True
    if text.startswith("172."):
        parts = text.split(".")
        if len(parts) >= 2:
            try:
                second = int(parts[1])
            except ValueError:
                return False
            return 16 <= second <= 31
    return False


def _require_uiautomator2():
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


def _resolve_device_host_runtime(cloud_ip, adb_port):
    global _RESOLVE_DEVICE_HOST_FN, _RESOLVE_DEVICE_HOST_IMPORT_ATTEMPTED
    raw_host = str(cloud_ip or "").strip()
    try:
        port = int(adb_port)
    except Exception:
        port = 0
    if not raw_host or port <= 0:
        return raw_host
    if _is_private_like_host(raw_host):
        return raw_host

    if not _RESOLVE_DEVICE_HOST_IMPORT_ATTEMPTED:
        _RESOLVE_DEVICE_HOST_IMPORT_ATTEMPTED = True
        try:
            backend_dir = Path(__file__).resolve().parent / "backend"
            if backend_dir.exists():
                backend_dir_text = str(backend_dir)
                if backend_dir_text not in sys.path:
                    sys.path.insert(0, backend_dir_text)
            from app.services.moyunteng_endpoint_resolver import resolve_device_host as resolve_device_host_fn

            _RESOLVE_DEVICE_HOST_FN = resolve_device_host_fn
        except Exception:
            _RESOLVE_DEVICE_HOST_FN = None

    if _RESOLVE_DEVICE_HOST_FN is None:
        return raw_host

    try:
        resolved = _RESOLVE_DEVICE_HOST_FN(raw_host, port)
    except Exception:
        resolved = raw_host
    return str(resolved or raw_host or "").strip()


def resolve_adb_device_address(cloud_ip, adb_port):
    resolved_host = _resolve_device_host_runtime(cloud_ip, adb_port)
    return f"{resolved_host}:{adb_port}"


def log(message):
    """带时间戳的日志输出。"""
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def ui_exists(selector, retries=2, delay=0.8):
    for attempt in range(max(1, int(retries))):
        try:
            return bool(selector.exists)
        except Exception:
            if attempt + 1 >= max(1, int(retries)):
                return False
            time.sleep(delay)
    return False


def _hierarchy_matches_foreground(xml_text, current_package):
    xml_text = str(xml_text or "")
    current_package = str(current_package or "").strip()
    if not xml_text:
        return False
    if not current_package or current_package == "com.android.systemui":
        return "com.android.systemui" not in xml_text or "com.xingin.xhs" in xml_text
    return current_package in xml_text


def hierarchy_health_snapshot(d, expected_package=None, xml_text=None):
    """返回当前前台包名与层级是否一致的快照，便于决定是否需要重启云机。"""
    current = d.app_current() or {}
    current_package = str(current.get("package") or "").strip()
    active_package = str(expected_package or current_package or "").strip()
    if xml_text is None:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
    xml_text = str(xml_text or "")
    xml_matches = _hierarchy_matches_foreground(xml_text, active_package)
    return {
        "current_package": current_package,
        "expected_package": active_package,
        "xml_matches": bool(xml_matches),
        "xml_length": len(xml_text),
        "contains_expected_package": bool(active_package and active_package in xml_text),
        "contains_systemui": "com.android.systemui" in xml_text,
        "contains_keyguard": "keyguard" in xml_text.lower() or "lockscreen" in xml_text.lower(),
    }


def wake_and_unlock_device(d, *, retries=2):
    """唤醒云机并退出无密码锁屏，避免 systemui 层级遮挡 App。"""
    handled = False
    for _ in range(max(1, int(retries))):
        try:
            d.shell("input keyevent WAKEUP")
        except Exception:
            pass
        time.sleep(0.3)
        try:
            d.shell("wm dismiss-keyguard")
            handled = True
        except Exception:
            pass
        try:
            d.shell("cmd statusbar collapse")
        except Exception:
            pass
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        lower_xml = str(xml_text or "").lower()
        current = d.app_current() or {}
        current_package = str(current.get("package") or "").strip()
        if current_package == "com.android.systemui" or "keyguard" in lower_xml or "lockscreen" in lower_xml:
            for command in (
                "input swipe 540 2050 540 420 280",
                "input keyevent MENU",
                "input keyevent BACK",
            ):
                try:
                    d.shell(command)
                    handled = True
                except Exception:
                    pass
                time.sleep(0.35)
            continue
        return handled
    return handled


def _serial_from_device(d):
    try:
        serial = getattr(d, "serial", "")
    except Exception:
        serial = ""
    return str(serial or "").strip()


def _adb_resumed_activity(serial):
    if not serial:
        return {}
    try:
        result = subprocess.run(
            ["adb", "-s", serial, "shell", "dumpsys", "activity", "activities"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return {}
    if result.returncode != 0:
        return {}
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    patterns = [
        r"topResumedActivity=ActivityRecord\{[^}]*\s+([A-Za-z0-9_.]+)/(?:([A-Za-z0-9_.$]+)|([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+))",
        r"ResumedActivity:\s+ActivityRecord\{[^}]*\s+([A-Za-z0-9_.]+)/(?:([A-Za-z0-9_.$]+)|([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+))",
        r"Resumed:\s+ActivityRecord\{[^}]*\s+([A-Za-z0-9_.]+)/(?:([A-Za-z0-9_.$]+)|([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+))",
        r"mResumedActivity:\s+ActivityRecord\{[^}]*\s+([A-Za-z0-9_.]+)/(?:([A-Za-z0-9_.$]+)|([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+))",
        r"mFocusedApp=ActivityRecord\{[^}]*\s+([A-Za-z0-9_.]+)/(?:([A-Za-z0-9_.$]+)|([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+))",
    ]
    for pattern in patterns:
        match = re.search(pattern, output)
        if not match:
            continue
        package = match.group(1) or ""
        activity = match.group(2) or match.group(3) or ""
        if activity.startswith(package + "/"):
            activity = activity.split("/", 1)[1]
        return {"package": package, "activity": activity}
    return {}


def safe_app_current_snapshot(d):
    try:
        current = d.app_current() or {}
    except Exception:
        current = {}
    package = str(current.get("package") or "").strip()
    activity = str(current.get("activity") or "").strip()
    if package and activity and activity != "unknown":
        return current
    return _adb_resumed_activity(_serial_from_device(d)) or current


def repair_uiautomator_runtime_for_device(d):
    adb_device = _serial_from_device(d)
    if not adb_device:
        return False
    _repair_uiautomator_runtime(adb_device)
    return True


def ensure_hierarchy_ready(d, expected_package=None, retries=2, settle_seconds=1.0):
    """确保 uiautomator2 看到的是前台 App，而不是残留的 systemui 层级。"""
    xml_text = ""
    target_package = str(expected_package or "").strip()
    for attempt in range(max(0, int(retries)) + 1):
        current = d.app_current() or {}
        current_package = str(current.get("package") or "").strip()
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        active_package = target_package or current_package
        if _hierarchy_matches_foreground(xml_text, active_package):
            return xml_text
        if attempt >= max(0, int(retries)):
            break
        log(f"⚠ 检测到 UI 层级异常，尝试修复（{attempt + 1}/{max(1, int(retries))}）: package={active_package or '-'}")
        lower_xml = str(xml_text or "").lower()
        if current_package == "com.android.systemui" or "keyguard" in lower_xml or "lockscreen" in lower_xml:
            wake_and_unlock_device(d, retries=1)
        try:
            d.healthcheck()
        except Exception:
            pass
        if "com.android.systemui" in str(xml_text or ""):
            repair_uiautomator_runtime_for_device(d)
        time.sleep(max(0.2, float(settle_seconds)))
        restart_package = active_package or current_package
        if restart_package and restart_package != "com.android.systemui":
            try:
                d.app_start(restart_package, stop=False)
            except Exception:
                pass
            time.sleep(0.6)
    return xml_text


def _repair_uiautomator_runtime(adb_device):
    commands = [
        (["adb", "-s", adb_device, "wait-for-device"], 8),
        (["adb", "-s", adb_device, "shell", "sh", "-c", "pkill -f atx-agent || true"], 6),
        (["adb", "-s", adb_device, "shell", "sh", "-c", "pkill -f uiautomator || true"], 6),
        (["adb", "-s", adb_device, "shell", "sh", "-c", "/data/local/tmp/atx-agent server -d || true"], 8),
    ]
    for command, timeout_seconds in commands:
        try:
            subprocess.run(
                command,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            log(f"⚠ ADB 修复命令超时，跳过继续: {' '.join(command)}")
        except Exception:
            pass
    time.sleep(1.2)


def _device_connection_error_text(exc):
    text = str(exc or "").strip().lower()
    if not text:
        return False
    markers = (
        "device offline",
        "not online",
        "unable to connect to uiautomator2 server",
        "uiautomator",
        "atx-agent",
        "remote end closed connection without response",
        "connection aborted",
        "connection reset",
        "broken pipe",
        "read timed out",
        "transport is closing",
        "unknown rpc error",
        "closed",
        "timed out",
    )
    return any(marker in text for marker in markers)


def connect_device(cloud_ip, adb_port):
    """连接云机并返回设备对象。"""
    adb_device = resolve_adb_device_address(cloud_ip, adb_port)
    u2 = _require_uiautomator2()
    last_error = None
    for attempt in range(3):
        try:
            d = u2.connect(adb_device)
        except Exception as exc:
            last_error = exc
            log(f"⚠ 连接 UIAutomator2 失败，尝试修复（{attempt + 1}/3）: {adb_device} -> {exc}")
            if attempt + 1 < 3:
                _repair_uiautomator_runtime(adb_device)
            continue
        try:
            wake_and_unlock_device(d, retries=2)
            ensure_hierarchy_ready(d)
            return d, adb_device
        except Exception as exc:
            last_error = exc
            if not _device_connection_error_text(exc):
                raise
            log(f"⚠ 连接后健康检查失败，尝试修复（{attempt + 1}/3）: {adb_device} -> {exc}")
            if attempt + 1 < 3:
                _repair_uiautomator_runtime(adb_device)
    raise RuntimeError(f"连接云机失败，UIAutomator2 未恢复: {adb_device} -> {last_error}")


def parse_bounds(raw_bounds):
    """解析节点 bounds。"""
    left_top, right_bottom = raw_bounds.split("][")
    x1, y1 = left_top.lstrip("[").split(",")
    x2, y2 = right_bottom.rstrip("]").split(",")
    return int(x1), int(y1), int(x2), int(y2)


def bounds_center(bounds):
    x1, y1, x2, y2 = bounds
    return (x1 + x2) // 2, (y1 + y2) // 2


def iter_nodes(xml_text):
    root = ET.fromstring(xml_text)
    return root.iter("node")


def wait_until(predicate, timeout=10, interval=0.5):
    """轮询等待条件成立。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def wait_for_activity(d, fragments, timeout=10):
    """等待当前 activity 命中指定片段。"""
    if isinstance(fragments, str):
        fragments = [fragments]

    def _matched():
        activity = d.app_current().get("activity", "")
        return any(fragment in activity for fragment in fragments)

    return wait_until(_matched, timeout=timeout)


def extract_text_entries(xml_text):
    """提取当前页面的文本和描述节点。"""
    entries = []
    for node in iter_nodes(xml_text):
        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        for kind, raw_value in (
            ("text", node.attrib.get("text", "")),
            ("desc", node.attrib.get("content-desc", "")),
        ):
            value = raw_value.strip()
            if not value:
                continue
            entries.append(
                {
                    "kind": kind,
                    "value": value,
                    "bounds": bounds,
                    "clickable": node.attrib.get("clickable") == "true",
                }
            )
    return entries


def click_first_existing_text(d, texts, timeout=3):
    """按顺序点击第一个存在的文本。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for text in texts:
            selector = d(text=text)
            if selector.exists:
                try:
                    selector.click()
                    return text
                except Exception:
                    try:
                        info = selector.info or {}
                        bounds = info.get("bounds") or {}
                        left = int(bounds.get("left", 0))
                        top = int(bounds.get("top", 0))
                        right = int(bounds.get("right", 0))
                        bottom = int(bounds.get("bottom", 0))
                        if right > left and bottom > top:
                            d.click((left + right) // 2, (top + bottom) // 2)
                            return text
                    except Exception:
                        pass
        time.sleep(0.3)
    return None


def _bounds_center(raw):
    nums = [int(item) for item in re.findall(r"\d+", str(raw or ""))]
    if len(nums) != 4:
        return None
    x1, y1, x2, y2 = nums
    return ((x1 + x2) // 2, (y1 + y2) // 2)


def click_exact_text_from_xml(d, xml_text, texts):
    """Click exact text/desc from XML, respecting caller priority.

    Android photo permission dialogs list 「选择照片和视频」 before 「全部允许」 in
    XML order.  If we scan nodes first, the partial-permission button wins even
    when the caller put 「全部允许」 earlier in `texts`.  Scan labels first so
    full permission is selected whenever it is available, while still keeping
    exact matching so 「允许」 never accidentally matches 「不允许」.
    """
    try:
        root = ET.fromstring(xml_text or "")
    except Exception:
        return None
    labels = [str(item) for item in texts]
    nodes = list(root.iter("node"))
    for label in labels:
        for node in nodes:
            node_text = str(node.attrib.get("text") or "").strip()
            node_desc = str(node.attrib.get("content-desc") or "").strip()
            if node_text != label and node_desc != label:
                continue
            pick = _bounds_center(node.attrib.get("bounds") or "")
            if pick is None:
                continue
            try:
                d.click(*pick)
                return label
            except Exception:
                continue
    return None


def _xml_nodes(xml_text):
    try:
        root = ET.fromstring(xml_text or "")
    except Exception:
        return []
    return list(root.iter("node"))


def _node_label(node):
    return (
        str(node.attrib.get("text") or "").strip()
        or str(node.attrib.get("content-desc") or "").strip()
    )


def _node_resource_id(node):
    return str(node.attrib.get("resource-id") or "").strip()


def _node_center(node):
    return _bounds_center(node.attrib.get("bounds") or "")


def is_notification_permission_dialog_xml(xml_text):
    """判断是否为系统/ROM 的通知权限弹窗。

    只把明确带有通知语义、且同时出现正向/负向按钮的页面识别为通知权限。
    这样可以避免普通运营弹窗里出现「通知」二字时，被误当成系统权限处理。
    """
    text = xml_text or ""
    if not any(marker in text for marker in ("向您发送通知吗", "发送通知", "允许通知", "通知权限", "显示通知")):
        return False
    return any(marker in text for marker in ("不允许", "拒绝", "稍后", "暂不", "permission_deny_button")) or any(
        marker in text for marker in ("permission_allow_button", "允许", "允许通知")
    )


def click_notification_permission_allow_from_xml(d, xml_text):
    """只处理系统「发送通知」权限弹窗，并且只点明确的允许。

    这个弹窗同时有「允许」和「不允许」，历史上如果走宽泛文本/坐标兜底，
    很容易点到「不允许」。这里做三层保护：
    1. 必须识别到通知权限语义；
    2. 优先点系统 allow button 的 resource-id；
    3. 如果只能按文本找，只接受精确文本「允许/允许通知」，绝不按包含匹配。

    注意：不同 Android/ROM 的「允许」可能在右侧、下方或上方，不能写死“上方按钮”。
    只要节点文本/资源 id 明确为 allow，且不是 deny，就允许点击。
    """
    if not is_notification_permission_dialog_xml(xml_text):
        return None

    nodes = _xml_nodes(xml_text)
    if not nodes:
        return None

    allow_candidates = []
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
        return None

    def _safe_candidate(item):
        _node, center, resource_id, label = item
        if "permission_allow_button" in resource_id:
            return True
        if label not in {"允许", "允许通知", "开启", "去开启", "打开"}:
            return False
        return True

    safe_candidates = [item for item in allow_candidates if _safe_candidate(item)]
    if not safe_candidates:
        return None

    # 资源 ID 最可靠；其次选精确「允许/允许通知」按钮。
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
        return label or "允许"
    except Exception:
        return None


def ensure_xhs_permissions_pregranted(d):
    """进入小红书前预授权常用运行时权限，减少弹窗和误点。

    重点是通知权限：如果系统允许通过 pm/appops 直接打开，就不再等弹窗。
    不同 Android 版本支持的权限名不完全一致，所以这里全部 best-effort，
    失败不阻断主流程，后续仍由 XML 精确点击兜底。
    """
    permission_names = [
        "android.permission.POST_NOTIFICATIONS",
        "android.permission.READ_MEDIA_IMAGES",
        "android.permission.READ_MEDIA_VIDEO",
        "android.permission.READ_MEDIA_AUDIO",
        "android.permission.READ_MEDIA_VISUAL_USER_SELECTED",
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.ACCESS_MEDIA_LOCATION",
    ]
    appops_names = [
        "POST_NOTIFICATION",
        "READ_MEDIA_IMAGES",
        "READ_MEDIA_VIDEO",
        "READ_MEDIA_AUDIO",
        "READ_MEDIA_VISUAL_USER_SELECTED",
        "READ_EXTERNAL_STORAGE",
        "ACCESS_MEDIA_LOCATION",
        "WRITE_MEDIA_IMAGES",
        "WRITE_MEDIA_VIDEO",
        "WRITE_MEDIA_AUDIO",
    ]

    try:
        permission_dump = str(
            d.shell(
                "dumpsys package com.xingin.xhs 2>/dev/null "
                "| sed -n '/runtime permissions:/,/disabledComponents:/p'"
            )
            or ""
        )
    except Exception:
        permission_dump = ""
    try:
        appops_dump = str(d.shell("cmd appops get com.xingin.xhs 2>/dev/null") or "")
    except Exception:
        appops_dump = ""

    commands = []
    for permission in permission_names:
        marker = f"{permission}: granted=true"
        if marker not in permission_dump:
            commands.append(f"pm grant com.xingin.xhs {permission} >/dev/null 2>&1 || true")
    appops_modes = {}
    for line in appops_dump.splitlines():
        parts = line.strip().split(":", 1)
        if len(parts) != 2:
            continue
        appops_modes[parts[0].strip()] = parts[1].strip().split(";", 1)[0].strip().split(" ", 1)[0]
    for op in appops_names:
        if appops_modes.get(op) != "allow":
            commands.append(f"appops set com.xingin.xhs {op} allow >/dev/null 2>&1 || true")

    ok = False
    for command in commands:
        try:
            d.shell(command)
            ok = True
        except Exception:
            pass
    return ok


def is_photo_permission_dialog_xml(xml_text):
    """判断是否为系统照片/视频权限弹窗。

    这个弹窗里同时有「选择照片和视频 / 全部允许 / 不允许」。
    头像流程必须点「全部允许」，不能点部分选择；同时不能把这里的
    「全部允许」误当成相册页里的「全部」入口。
    """
    text = xml_text or ""
    return (
        any(marker in text for marker in ("照片和视频", "访问此设备上的照片", "访问此设备上的照片和视频"))
        and any(marker in text for marker in ("全部允许", "选择照片和视频", "不允许"))
    )


def click_photo_permission_allow_all(d, xml_text):
    """照片/视频权限弹窗只点「全部允许」。

    这是旧流程里已经验证过的正确策略；不能因为修通知权限而回退成
    「选择照片和视频」或其他部分授权。
    """
    if not is_photo_permission_dialog_xml(xml_text):
        return None

    # 先用 selector 精确点，恢复老流程稳定性。
    clicked = click_first_existing_text(d, ["全部允许", "允许全部访问"], timeout=0.8)
    if clicked:
        return clicked

    # 再用 XML 精确点，避免 UIAutomator selector 偶发拿不到。
    clicked = click_exact_text_from_xml(d, xml_text, ["全部允许", "允许全部访问"])
    if clicked:
        return clicked

    return None


SHARE_NEW_AVATAR_PROMPT_MARKERS = ("快来分享你的新头像", "让更多小伙伴关注你")


def is_share_new_avatar_prompt_xml(xml_text):
    """识别头像保存后的「快来分享你的新头像 / 去发布」引导弹窗。"""
    text = str(xml_text or "")
    return any(marker in text for marker in SHARE_NEW_AVATAR_PROMPT_MARKERS) and "去发布" in text


def _find_share_new_avatar_close_center(d, xml_text):
    """找到头像分享引导弹窗右上角关闭按钮，避免误点底部「去发布」。"""
    try:
        width, height = d.window_size()
    except Exception:
        width, height = 1080, 2340

    candidates = []
    for node in _xml_nodes(xml_text):
        center = _node_center(node)
        if center is None:
            continue
        try:
            x1, y1, x2, y2 = parse_bounds(node.attrib.get("bounds") or "")
        except Exception:
            continue
        node_width = x2 - x1
        node_height = y2 - y1
        label = _node_label(node)
        class_name = str(node.attrib.get("class") or "")
        clickable = str(node.attrib.get("clickable") or "").lower() == "true"

        # 有些 ROM 会给关闭按钮明确文案/描述，优先采用。
        if label in {"关闭", "取消"} and clickable:
            candidates.append((0, y1, -x1, center))
            continue

        # 失败现场里关闭按钮是右上角 96x96 的可点击 ImageView：
        # bounds 约为 [984,1269][1080,1365]。只认弹窗上沿右侧的小按钮，
        # 不碰底部「去发布」，也不碰整屏蒙层。
        is_small_icon = 32 <= node_width <= 180 and 32 <= node_height <= 180
        in_prompt_top_right = (
            x1 >= int(width * 0.72)
            and int(height * 0.48) <= y1 <= int(height * 0.68)
            and y2 <= int(height * 0.75)
        )
        if clickable and is_small_icon and in_prompt_top_right and ("ImageView" in class_name or not label):
            candidates.append((1, y1, -x1, center))

    if not candidates:
        return None
    candidates.sort()
    return candidates[0][3]


def _find_share_new_avatar_publish_button_center(d, xml_text):
    """找到头像分享引导里的「去发布」按钮，用来避让它。"""
    for node in _xml_nodes(xml_text):
        if _node_label(node) != "去发布":
            continue
        center = _node_center(node)
        if center is not None:
            return center
    return None


def close_share_new_avatar_prompt(d, timeout=2.5):
    """关闭头像分享引导弹窗。

    资料流程里头像已经保存成功后，小红书会偶发弹出「快来分享你的新头像」。
    这个弹窗如果不关，会挡住个人主页验收；但绝不能点「去发布」。
    """
    deadline = time.time() + max(float(timeout or 0), 0.2)
    handled = False
    while time.time() < deadline:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if not is_share_new_avatar_prompt_xml(xml_text):
            return handled

        center = _find_share_new_avatar_close_center(d, xml_text)
        try:
            if center is not None:
                d.click(*center)
            else:
                # 找不到关闭按钮时，先点弹窗外左上空白区域。部分机型的 back 会被
                # 这个弹窗吞掉，导致后续个人主页验收仍被遮挡；但绝不能点「去发布」。
                publish_center = _find_share_new_avatar_publish_button_center(d, xml_text)
                if publish_center is None or publish_center[1] > 700:
                    d.click(80, 360)
                else:
                    d.press("back")
            handled = True
            time.sleep(0.9)
        except Exception:
            try:
                d.press("back")
                handled = True
                time.sleep(0.9)
            except Exception:
                break
    return handled


def handle_system_dialogs(d, timeout=6):
    """
    处理系统权限或常见阻塞弹窗。
    """
    # 系统通知权限一定要正向精确点击。不能用 textContains("允许")，
    # 否则会命中「不允许」导致首次进入小红书后通知权限被拒绝。
    permission_allow_texts = [
        "允许",
        "允许通知",
        "全部允许",
        "允许全部访问",
        "仅在使用期间允许",
        "仅使用期间允许",
        "始终允许",
        "同意",
        "确定",
        "确认",
    ]
    xhs_notification_confirm_texts = [
        "确认",
        "去开启",
        "立即开启",
        "开启通知",
        "允许通知",
        "同意",
        "允许",
    ]
    # 如果之前误拒绝过通知，小红书偶尔会弹一个非系统权限遮罩；
    # 用户确认这个遮罩点空白处即可过去，所以只在明确通知遮罩时点页面上方空白。
    dismissible_notification_overlay_markers = [
        "未开启通知",
        "通知未开启",
        "通知权限未开启",
        "开启系统通知",
        "打开系统通知",
        "无法发送通知",
        "接收通知",
    ]

    def _tap_blank_to_dismiss() -> bool:
        try:
            d.click(540, 360)
            return True
        except Exception:
            return False

    # 通用兜底只保留相对安全的系统/权限类按钮；
    # 「知道了/跳过」必须放到明确上下文里点，不能在首页/信息流里全局扫描，
    # 否则笔记文案里出现“知道了”会被误点进笔记，导致后续点不到底部“我”。
    general_dialog_texts = [
        "允许",
        "允许通知",
        "全部允许",
        "允许全部访问",
        "仅在使用期间允许",
        "仅使用期间允许",
        "选择照片和视频",
        "始终允许",
        "同意",
        "确认",
        "确定",
    ]
    explicit_xhs_dismiss_texts = ["我知道了", "知道了", "跳过", "确定"]
    explicit_xhs_dismiss_markers = [
        "隐私和协议",
        "继续即表示您同意",
        "让首页更懂你",
        "你的性别是",
        "先选4个感兴趣的领域吧",
        "选择你的兴趣",
        "安全限制",
        "设备异常",
        "请稍后再试",
    ]
    permission_markers = [
        "通知",
        "通知权限",
        "允许通知",
        "访问通知",
        "发送通知",
    ]
    notification_permission_positive_texts = ["允许", "允许通知"]
    deadline = time.time() + timeout
    handled = False

    while time.time() < deadline:
        try:
            current = d.app_current() or {}
            package = str(current.get("package") or "").strip()
            activity = str(current.get("activity") or "").strip()
        except Exception:
            package = ""
            activity = ""

        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""

        permission_context = (
            package in {"com.android.permissioncontroller", "com.google.android.permissioncontroller"}
            or "permissioncontroller" in package.lower()
            or "GrantPermissionsActivity" in activity
        )
        photo_permission_context = is_photo_permission_dialog_xml(xml_text)

        if permission_context or photo_permission_context:
            if photo_permission_context:
                clicked = click_photo_permission_allow_all(d, xml_text)
                if clicked:
                    handled = True
                    time.sleep(1)
                    continue
                # 照片权限点不到「全部允许」就不要往下走，避免误点部分授权/拒绝。
                time.sleep(0.5)
                continue

            is_notification_dialog = any(marker in xml_text for marker in permission_markers)
            clicked = click_notification_permission_allow_from_xml(d, xml_text) if is_notification_dialog else None
            if not clicked:
                # 通知权限弹窗不能走「确定/确认」等宽泛兜底，更不能靠坐标；
                # 只能点明确正向的允许按钮，防止误点“不允许”。
                clicked = click_exact_text_from_xml(
                    d,
                    xml_text,
                    notification_permission_positive_texts if is_notification_dialog else permission_allow_texts,
                )
            if clicked:
                handled = True
                time.sleep(1)
                continue
            time.sleep(0.5)
            continue

        # 小红书内部「打开通知」说明弹窗：先点确认/开启，再等系统权限弹窗点允许。
        if package == "com.xingin.xhs" and any(marker in xml_text for marker in permission_markers):
            clicked = click_exact_text_from_xml(d, xml_text, xhs_notification_confirm_texts)
            if clicked:
                handled = True
                time.sleep(1)
                continue
            if any(marker in xml_text for marker in dismissible_notification_overlay_markers):
                if _tap_blank_to_dismiss():
                    handled = True
                    time.sleep(0.8)
                    continue
            # 这是通知相关弹窗。正向按钮没点到时，不能继续掉到通用逻辑，
            # 否则可能点到「暂不/以后再说」导致通知权限没有打开。
            break

        if is_share_new_avatar_prompt_xml(xml_text):
            # 头像保存后常弹“去发布”引导。这里必须关右上角 X/返回，
            # 不能点「去发布」，否则会打断资料校验。
            if close_share_new_avatar_prompt(d, timeout=1.5):
                handled = True
                continue

        if package == "com.xingin.xhs" and "个人信息保护提示" in xml_text:
            clicked = click_exact_text_from_xml(d, xml_text, ["同意"])
            if clicked:
                handled = True
                time.sleep(1)
                continue

        # 小红书首页/主导航页面可能包含大量笔记文本；如果笔记里写了“知道了”，
        # 不能把它当成弹窗按钮点击。只有明确命中引导/限制类弹窗 marker 时，
        # 才允许点击「知道了/跳过」这类高风险文案。
        if package == "com.xingin.xhs":
            if any(marker in xml_text for marker in explicit_xhs_dismiss_markers):
                clicked = click_exact_text_from_xml(d, xml_text, explicit_xhs_dismiss_texts)
                if clicked:
                    handled = True
                    time.sleep(1)
                    continue
            if is_home_xml(xml_text) or has_bottom_navigation_xml(xml_text):
                break

        clicked = click_exact_text_from_xml(d, xml_text, general_dialog_texts)
        if clicked:
            handled = True
            time.sleep(1)
            continue

        if package != "com.android.permissioncontroller":
            break
        time.sleep(0.5)

    return handled


def account_ban_prompt_texts(d) -> list[str]:
    """返回页面上命中的明确封禁/违规限制文本。"""
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ""
    if not xml_text:
        return []
    matched: list[str] = []
    for marker in ACCOUNT_BAN_PROMPT_MARKERS:
        if marker in xml_text and marker not in matched:
            matched.append(marker)
    return matched


def account_ban_prompt_visible(d) -> bool:
    """只识别页面明确写出的封禁/违规限制提示。

    注意：资料保存失败、未能进入个人主页、头像未验收都不能直接等同封禁。
    只有命中这些明确文案时，才允许上层把账号标记为 banned/invalid。
    """
    return bool(account_ban_prompt_texts(d))


def security_protection_prompt_visible(d) -> bool:
    """账号风控/安全保护弹窗识别；用于中断当前操作，但不等同于封禁。"""
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ""
    if any(marker in xml_text for marker in ACCOUNT_RISK_PROMPT_MARKERS):
        return True
    return ui_exists(d(text='去验证')) or ui_exists(d(textContains='去验证'))


def assert_no_security_protection_prompt(d) -> None:
    if account_ban_prompt_visible(d):
        raise RuntimeError("账号封禁：页面明确提示封禁/违规限制，需要重新完整流程")
    if security_protection_prompt_visible(d):
        raise RuntimeError("账号风控：安全保护已启动，需要验证/重新完整流程")


EDIT_PROFILE_CONTENT_MARKERS = [
    "名字",
    "昵称",
    "用户名",
    "背景图",
    "简介",
    "性别",
    "生日",
    "地区",
    "职业",
    "学校",
    "原创信息",
]


def is_edit_profile_shell_xml(xml_text):
    """判断是否进入了编辑资料页外壳。外壳可能因网络问题只显示标题/预览。"""
    text = str(xml_text or "")
    return "编辑资料" in text and "预览" in text


def is_edit_profile_loaded_xml(xml_text):
    """判断编辑资料页内容是否已完整加载。"""
    text = str(xml_text or "")
    if not is_edit_profile_shell_xml(text):
        return False
    matched = sum(1 for marker in EDIT_PROFILE_CONTENT_MARKERS if marker in text)
    return matched >= 2


def is_edit_profile_blank_xml(xml_text):
    """判断编辑资料页是否为空壳。常见于网络未加载，需退出重进。"""
    text = str(xml_text or "")
    return is_edit_profile_shell_xml(text) and not is_edit_profile_loaded_xml(text)


def is_xhs_loading_spinner_xml(xml_text):
    """判断小红书是否卡在白屏加载圈。"""
    text = str(xml_text or "")
    if not text or "com.xingin.xhs" not in text:
        return False
    if any(marker in text for marker in [
        "编辑资料",
        "编辑主页",
        "小红书号",
        "首页",
        "发现",
        "关注",
        "消息",
        "发布",
        "我",
    ]):
        return False
    try:
        root = ET.fromstring(text)
    except Exception:
        return False
    xhs_nodes = []
    for node in root.iter("node"):
        resource_id = str(node.attrib.get("resource-id") or "")
        bounds_raw = str(node.attrib.get("bounds") or "")
        if resource_id.startswith("com.xingin.xhs"):
            xhs_nodes.append(node)
        if "ImageView" in str(node.attrib.get("class") or "") and bounds_raw == "[492,1156][588,1252]":
            return True
    text_markers = 0
    for node in xhs_nodes:
        if str(node.attrib.get("text") or "").strip() or str(node.attrib.get("content-desc") or "").strip():
            text_markers += 1
    return bool(xhs_nodes) and text_markers == 0 and len(xhs_nodes) <= 8


def is_edit_profile_xml(xml_text):
    """判断当前 XML 是否为可操作的完整编辑资料页。"""
    return is_edit_profile_loaded_xml(xml_text)


def is_edit_name_xml(xml_text):
    """判断当前 XML 是否为编辑名字页。"""
    text = str(xml_text or "")
    return "编辑名字" in text and "保存" in text and ("text-input" in text or "EditText" in text)


def is_profile_xml(xml_text):
    """判断当前 XML 是否像个人主页。

    注意：别人主页也可能包含“小红书号/获赞/收藏”等字段；需要采集当前账号时，
    必须使用 is_own_profile_xml() 或 go_to_profile()，不能只靠这个宽泛判断。
    """
    if is_edit_profile_xml(xml_text):
        return False
    profile_markers = [
        "设置背景",
        "获赞与收藏",
        "浏览记录",
        "创作灵感",
        "点击这里，填写简介",
        "小红书号",
    ]
    return any(marker in xml_text for marker in profile_markers)


def is_own_profile_xml(xml_text):
    """判断当前 XML 是否为登录账号自己的“我”页面。

    关键区别：
    - 自己主页有“编辑资料/编辑主页/设置背景/浏览记录/创作灵感”等私有入口；
    - 别人的主页也会有头像、昵称、小红书号、笔记列表，但没有这些入口。
    采集账号、改资料、备份前台昵称时只允许认自己的主页，避免误点/误采别人主页。
    """
    text = str(xml_text or "")
    if is_edit_profile_xml(text):
        return False
    own_markers = [
        "编辑资料",
        "编辑主页",
        "设置背景",
        "浏览记录",
        "创作灵感",
        "点击这里，填写简介",
    ]
    if any(marker in text for marker in own_markers):
        return True
    # 部分版本自己的主页顶部可能只露出订单/钱包等私有入口。
    private_markers = ["我的订单", "钱包"]
    return any(marker in text for marker in private_markers) and "小红书号" in text


def find_bottom_profile_tab_bounds(xml_text):
    """返回底部导航栏“我”的 bounds；只匹配屏幕最右下的精确“我”节点。"""
    candidates = []
    try:
        for node in iter_nodes(str(xml_text or "")):
            text = node.attrib.get("text", "").strip()
            desc = node.attrib.get("content-desc", "").strip()
            if text != "我" and desc != "我":
                continue
            bounds_raw = node.attrib.get("bounds")
            if not bounds_raw:
                continue
            bounds = parse_bounds(bounds_raw)
            x1, y1, x2, y2 = bounds
            # 1080x2400 固定分辨率链路：底部导航“我”只会在右下区域。
            # 不匹配内容区/笔记文案里的“我”，避免采集账号时点进笔记。
            if y1 < 2050 or x1 < 760:
                continue
            clickable_rank = 0 if node.attrib.get("clickable") == "true" else 1
            area_rank = -((x2 - x1) * (y2 - y1))
            candidates.append((clickable_rank, area_rank, y1, x1, bounds))
    except Exception:
        return None
    if not candidates:
        return None
    return sorted(candidates)[0][-1]


def has_bottom_navigation_xml(xml_text):
    """判断当前 XML 是否明确存在底部导航。"""
    labels = set()
    try:
        for node in iter_nodes(str(xml_text or "")):
            value = (node.attrib.get("text") or node.attrib.get("content-desc") or "").strip()
            if value not in {"首页", "市集", "发布", "消息", "我"}:
                continue
            bounds_raw = node.attrib.get("bounds")
            if not bounds_raw:
                continue
            _, y1, _, _ = parse_bounds(bounds_raw)
            if y1 >= 2050:
                labels.add(value)
    except Exception:
        return False
    return len(labels) >= 3 and "我" in labels


def click_bottom_profile_tab(d, *, allow_coordinate_fallback=False):
    """只点击底部导航最右侧“我”。

    默认不做坐标兜底；采集账号路径必须传默认值，避免当前不是底部导航时误点笔记。
    """
    try:
        xml_text = d.dump_hierarchy()
        bounds = find_bottom_profile_tab_bounds(xml_text)
        if bounds:
            d.click(*bounds_center(bounds))
            return True
        if allow_coordinate_fallback and has_bottom_navigation_xml(xml_text):
            d.click(972, 2276)
            return True
    except Exception:
        pass
    return False


def ensure_own_profile_for_profile_edit(d, *, timeout=8):
    """资料修改专用：必须进入自己的“我”页。

    不接受作者主页/笔记详情/信息流里的坐标兜底。若当前不是自己的主页，只通过
    明确的底部导航“我”进入；只有已识别到底部导航时才允许右下角坐标兜底。
    """
    deadline = time.time() + max(float(timeout or 0), 3.0)
    while time.time() < deadline:
        handle_system_dialogs(d, timeout=1.0)
        try:
            current = d.app_current() or {}
            package = str(current.get("package") or "").strip()
            activity = str(current.get("activity") or "").strip()
        except Exception:
            package = ""
            activity = ""
        if package != "com.xingin.xhs":
            try:
                d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
            except Exception:
                pass
            time.sleep(1.2)
            continue
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if is_share_new_avatar_prompt_xml(xml_text):
            close_share_new_avatar_prompt(d, timeout=1.5)
            time.sleep(0.5)
            continue
        if is_own_profile_xml(xml_text):
            return True
        if is_edit_profile_shell_xml(xml_text):
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(0.8)
            continue
        if is_edit_profile_xml(xml_text):
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(0.8)
            continue
        if is_profile_xml(xml_text) and not is_own_profile_xml(xml_text):
            log("⚠️ 当前像作者主页/别人主页，先返回再进入自己的“我”页")
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(1.0)
            continue
        if "NoteDetail" in activity or "WebViewActivity" in activity or "GlobalSearchActivity" in activity:
            log(f"⚠️ 当前不在主导航页面({activity})，先返回，避免误点作者笔记")
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(1.0)
            continue
        if click_bottom_profile_tab(d, allow_coordinate_fallback=True):
            if wait_until(lambda: is_own_profile_xml(d.dump_hierarchy()), timeout=5, interval=0.4):
                return True
            continue
        recover_xhs_navigation_surface(d, timeout=3)
        time.sleep(0.8)
    return False


INVALID_PROFILE_NICKNAME_VALUES = {
    "点击这里，填写简介",
    "完善你的位置信息",
    "浏览记录",
    "创作灵感",
    "钱包",
    "设置背景",
    "我的订单",
    "友好市集",
    "查看详情",
    "看过的笔记",
    "笔记",
    "收藏",
    "赞过",
    "获赞与收藏",
    "编辑资料",
    "编辑主页",
}


def is_valid_profile_nickname_candidate(value):
    text = str(value or "").strip().strip("\"'").lstrip("@")
    if not text:
        return False
    if text in INVALID_PROFILE_NICKNAME_VALUES:
        return False
    if len(text) > 24 or re.fullmatch(r"\d+", text):
        return False
    if any(token in text for token in ["小红书号", "编辑资料", "点击这里", "关注", "粉丝", "获赞", "收藏"]):
        return False
    return True


def is_home_xml(xml_text):
    """判断当前 XML 是否为首页/发现页。"""
    if is_profile_xml(xml_text) or is_edit_profile_xml(xml_text):
        return False
    markers = [
        "首页",
        "发现",
        "关注",
        "购物",
        "消息",
        "发布",
    ]
    matched = sum(1 for marker in markers if marker in xml_text)
    return matched >= 2


def is_agreement_xml(xml_text):
    """判断当前 XML 是否停留在协议 WebView。"""
    markers = [
        "小红书用户服务协议",
        "用户服务协议",
        "English Version",
        "特别提示",
    ]
    return any(marker in xml_text for marker in markers)


def is_welcome_login_xml(xml_text):
    """判断当前 XML 是否为欢迎登录页。"""
    markers = [
        "微信登录",
        "其他登录方式",
        "手机号登录",
        "我已阅读并同意",
        "账号丢失了？找回账号",
    ]
    return sum(1 for marker in markers if marker in xml_text) >= 2


def has_network_issue_xml(xml_text):
    """判断当前 XML 是否出现网络异常提示。"""
    return any(marker in xml_text for marker in NETWORK_ISSUE_MARKERS)


def recover_xhs_navigation_surface(d, timeout=12):
    """
    尝试把小红书前台恢复到可导航状态：
    - 协议页：返回上一页
    - 新手引导/性别页：优先跳过
    - 已在首页/个人页/编辑资料页：直接成功
    """
    deadline = time.time() + timeout

    while time.time() < deadline:
        handle_system_dialogs(d, timeout=1.2)
        current = safe_app_current_snapshot(d)
        package = str(current.get("package") or "").strip()
        activity = str(current.get("activity") or "").strip()

        if package and package != "com.xingin.xhs":
            return False

        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if not package and "com.xingin.xhs" not in str(xml_text or ""):
            return False

        if is_share_new_avatar_prompt_xml(xml_text):
            close_share_new_avatar_prompt(d, timeout=1.5)
            time.sleep(0.5)
            continue

        if is_agreement_xml(xml_text) or (
            "WebViewActivityV2" in activity and ("服务协议" in xml_text or "特别提示" in xml_text)
        ):
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(1.2)
            continue

        if any(marker in xml_text for marker in ["隐私和协议", "我知道了", "继续即表示您同意"]):
            if click_first_existing_text(d, ["我知道了", "知道了", "确定"], timeout=1.2):
                time.sleep(1.2)
                continue

        if (
            any(marker in xml_text for marker in ["你的性别是", "让首页更懂你", "先选4个感兴趣的领域吧", "选择你的兴趣", "感兴趣"])
            and "跳过" in xml_text
        ):
            click_first_existing_text(d, ["跳过"], timeout=1.2)
            time.sleep(1.2)
            continue

        if "你的性别是" in xml_text and "跳过" in xml_text:
            click_first_existing_text(d, ["跳过"], timeout=1.2)
            time.sleep(1.2)
            continue

        if any(marker in xml_text for marker in ["选择你的兴趣", "感兴趣"]) and "跳过" in xml_text:
            click_first_existing_text(d, ["跳过"], timeout=1.2)
            time.sleep(1.2)
            continue

        if any(marker in xml_text for marker in ["安全限制", "设备异常", "请稍后再试"]):
            if click_first_existing_text(d, ["知道了", "确定", "我知道了"], timeout=1.2):
                time.sleep(1.2)
                continue
            return False

        if "WelcomeActivity" in activity or is_welcome_login_xml(xml_text):
            return False

        if is_profile_xml(xml_text) and not is_own_profile_xml(xml_text):
            # 作者主页/笔记作者页也像 profile，但资料流程不能把它当成“我”。
            # 先返回到主导航，避免后续点头像时点进作者/笔记。
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(1.0)
            continue

        if (
            is_own_profile_xml(xml_text)
            or is_edit_profile_xml(xml_text)
            or is_home_xml(xml_text)
            or has_bottom_navigation_xml(xml_text)
            or find_bottom_profile_tab_bounds(xml_text)
            or d(description="发布").exists
            or d(text="首页").exists
            or d(description="我").exists
        ):
            return True

        time.sleep(0.5)

    return False


def click_first_matching_node(d, keywords, clickable_only=True, min_y=0, max_y=None):
    """
    点击 text / content-desc 中包含关键词的第一个节点。
    """
    if isinstance(keywords, str):
        keywords = [keywords]

    xml_text = d.dump_hierarchy()
    candidates = []

    for node in iter_nodes(xml_text):
        text = node.attrib.get("text", "")
        desc = node.attrib.get("content-desc", "")
        haystack = f"{text} {desc}"
        if not any(keyword in haystack for keyword in keywords):
            continue
        if clickable_only and node.attrib.get("clickable") != "true":
            continue
        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        if y1 < min_y:
            continue
        if max_y is not None and y2 > max_y:
            continue
        candidates.append((y1, x1, bounds))

    if not candidates:
        return False

    _, _, bounds = sorted(candidates)[0]
    d.click(*bounds_center(bounds))
    return True


def click_first_large_clickable(d, min_y=200, min_width=180, min_height=180):
    """
    点击当前页面第一个明显像图片格子的可点击区域。
    """
    xml_text = d.dump_hierarchy()
    candidates = []

    for node in iter_nodes(xml_text):
        if node.attrib.get("clickable") != "true":
            continue
        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue

        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        width = x2 - x1
        height = y2 - y1

        if y1 < min_y or width < min_width or height < min_height:
            continue

        text = node.attrib.get("text", "")
        desc = node.attrib.get("content-desc", "")
        cls = node.attrib.get("class", "")
        if text or desc in {"关闭", "返回", "预览"}:
            continue
        if "ImageView" not in cls and "FrameLayout" not in cls and "RelativeLayout" not in cls:
            continue

        candidates.append((y1, x1, bounds))

    if not candidates:
        return False

    _, _, bounds = sorted(candidates)[0]
    d.click(*bounds_center(bounds))
    return True


def set_edit_text(d, index, value):
    """精确设置指定输入框内容。

    小红书昵称页偶发 clear_text/send_keys(clear=True) 没清干净，二次 set_text
    会把目标昵称追加到残留文本后面，出现「cindy景cindy景舒」这类重复。
    所以每次校验不一致后，必须重新取输入框并再次清空，再写目标值。
    """
    text_value = str(value)

    def _get_field():
        inputs = d(className="android.widget.EditText")
        if len(inputs) <= index:
            return None
        return inputs[index]

    def _clear_field(field) -> None:
        try:
            field.click()
        except Exception:
            pass
        time.sleep(0.15)
        try:
            field.clear_text()
        except Exception:
            try:
                field.set_text("")
            except Exception:
                pass
        time.sleep(0.15)

    def _write_once(field) -> bool:
        _clear_field(field)
        try:
            field.set_text(text_value)
            return True
        except Exception:
            pass
        try:
            send_keys = getattr(d, "send_keys", None)
            if callable(send_keys):
                send_keys(text_value, clear=True)
                return True
        except Exception:
            pass
        return False

    sent = False
    for attempt in range(3):
        field = _get_field()
        if field is None:
            return False
        if not _write_once(field):
            continue
        sent = True
        time.sleep(0.5)
        try:
            field = _get_field() or field
            actual = str(field.get_text() or "").strip()
        except Exception:
            actual = ""
        if actual == text_value.strip():
            return True
        log(f"⚠️ 输入框内容未达预期，重新清空写入（{attempt + 1}/3）: 当前={actual} 目标={text_value}")
    return sent


def start_xiaohongshu(d, force_restart=True, pregrant_permissions=False):
    """启动小红书主页面。

    默认保留 Android 的自然权限流程。只有明确要求时才在启动前预授权，
    避免刚安装的应用在首次启动前就呈现不自然的全权限状态。
    """
    wake_and_unlock_device(d, retries=2)
    current = d.app_current() or {}
    current_package = str(current.get("package") or "").strip()

    if force_restart and current_package == "com.xingin.xhs":
        d.shell("am force-stop com.xingin.xhs")
        time.sleep(1)

    if force_restart or current_package != "com.xingin.xhs":
        if pregrant_permissions:
            ensure_xhs_permissions_pregranted(d)
        d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
        time.sleep(1.5)

    handle_system_dialogs(d, timeout=8)
    if recover_xhs_navigation_surface(d, timeout=10):
        return True

    if not force_restart:
        if pregrant_permissions:
            ensure_xhs_permissions_pregranted(d)
        d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
        time.sleep(1.5)
        handle_system_dialogs(d, timeout=6)
        return recover_xhs_navigation_surface(d, timeout=8)

    if not wait_for_activity(d, "IndexActivityV2", timeout=6):
        time.sleep(2)
        handle_system_dialogs(d, timeout=3)
    wait_until(
        lambda: d(description="发布").exists
        or d(text="首页").exists
        or d(description="我").exists,
        timeout=6,
    )
    handle_system_dialogs(d, timeout=4)
    return recover_xhs_navigation_surface(d, timeout=4)


def go_to_home(d):
    """进入首页/发现页。"""
    current = d.app_current() or {}
    current_package = str(current.get("package") or "").strip()
    if current_package != "com.xingin.xhs":
        if not start_xiaohongshu(d, force_restart=False):
            return False
    else:
        if not recover_xhs_navigation_surface(d, timeout=6):
            if not start_xiaohongshu(d, force_restart=False):
                return False
        xml_text = d.dump_hierarchy()
        if is_home_xml(xml_text):
            return True
        if is_edit_profile_xml(xml_text) or is_profile_xml(xml_text):
            for _ in range(2):
                try:
                    d.press("back")
                except Exception:
                    pass
                time.sleep(0.8)
                handle_system_dialogs(d, timeout=2)
                xml_text = d.dump_hierarchy()
                if is_home_xml(xml_text):
                    return True
                if not (is_profile_xml(xml_text) or is_edit_profile_xml(xml_text)):
                    break

    handle_system_dialogs(d, timeout=3)
    if d(text="首页").exists:
        d(text="首页").click()
        handle_system_dialogs(d, timeout=2)
        return wait_until(lambda: is_home_xml(d.dump_hierarchy()), timeout=6)
    if d(description="首页").exists:
        d(description="首页").click()
        handle_system_dialogs(d, timeout=2)
        return wait_until(lambda: is_home_xml(d.dump_hierarchy()), timeout=6)
    if click_first_matching_node(d, ["首页"], clickable_only=True, min_y=1400):
        handle_system_dialogs(d, timeout=2)
        return wait_until(lambda: is_home_xml(d.dump_hierarchy()), timeout=6)

    for _ in range(3):
        try:
            d.press("back")
        except Exception:
            pass
        time.sleep(0.8)
        handle_system_dialogs(d, timeout=2)
        if is_home_xml(d.dump_hierarchy()):
            return True
        if d(text="首页").exists or d(description="首页").exists:
            break

    if d(text="首页").exists:
        d(text="首页").click()
        handle_system_dialogs(d, timeout=2)
        return wait_until(lambda: is_home_xml(d.dump_hierarchy()), timeout=6)
    if d(description="首页").exists:
        d(description="首页").click()
        handle_system_dialogs(d, timeout=2)
        return wait_until(lambda: is_home_xml(d.dump_hierarchy()), timeout=6)
    return is_home_xml(d.dump_hierarchy())


def ensure_home_ready(d, timeout=12):
    """进入首页并确认当前未出现明显网络异常文案。"""
    if not go_to_home(d):
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        handle_system_dialogs(d, timeout=1.0)
        xml_text = d.dump_hierarchy()
        if has_network_issue_xml(xml_text):
            return False
        if is_home_xml(xml_text):
            return True
        time.sleep(0.5)
    return False


def go_to_profile(d):
    """进入“我”页面。

    只点击底部导航栏最右侧的“我”。旧兜底会在首页/网页内容里误点包含“我”的节点，
    偶发进入 WebView；这里先恢复到主导航，再做精确点击。
    """

    def _click_bottom_profile_tab(xml_text=None):
        try:
            xml_text = xml_text or d.dump_hierarchy()
            bounds = find_bottom_profile_tab_bounds(xml_text)
            if bounds:
                d.click(*bounds_center(bounds))
                return True
            # 只有 XML 明确识别到底部导航，才允许坐标兜底点“我”。
            # 如果当前是推荐流/笔记详情/别人主页且底部栏没识别出来，盲点右下角容易点进笔记。
            if has_bottom_navigation_xml(xml_text):
                d.click(972, 2276)
                return True
        except Exception:
            pass
        return False

    def _ensure_navigation_surface():
        for idx in range(6):
            handle_system_dialogs(d, timeout=1.2)
            try:
                current = d.app_current() or {}
                package = str(current.get("package") or "").strip()
                activity = str(current.get("activity") or "").strip()
            except Exception:
                package = ""
                activity = ""
            if package != "com.xingin.xhs":
                try:
                    d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
                except Exception:
                    pass
                time.sleep(1.5)
                continue
            try:
                xml_text = d.dump_hierarchy()
            except Exception:
                xml_text = ""
            if is_share_new_avatar_prompt_xml(xml_text):
                close_share_new_avatar_prompt(d, timeout=1.5)
                time.sleep(0.5)
                continue
            if is_own_profile_xml(xml_text):
                return True
            if is_edit_profile_xml(xml_text):
                try:
                    d.press("back")
                except Exception:
                    pass
                time.sleep(0.8)
                continue
            if is_profile_xml(xml_text) and not is_own_profile_xml(xml_text):
                # 这是别人主页或笔记作者主页。采集账号时绝不能把它当成“我”，
                # 先返回到主导航，再只点底部最右侧“我”。
                try:
                    d.press("back")
                except Exception:
                    pass
                time.sleep(1.0)
                continue
            if has_bottom_navigation_xml(xml_text) or find_bottom_profile_tab_bounds(xml_text):
                return True
            if "GlobalSearchActivity" in activity:
                try:
                    d.press("back")
                except Exception:
                    pass
                time.sleep(1.0)
                continue
            if "WebViewActivity" in activity or "NoteDetail" in activity:
                try:
                    d.press("back")
                except Exception:
                    pass
                time.sleep(1.0)
                continue
            try:
                d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
            except Exception:
                pass
            time.sleep(1.2)
        return False

    assert_no_security_protection_prompt(d)
    if not _ensure_navigation_surface():
        return False

    for _ in range(3):
        handle_system_dialogs(d, timeout=1.2)
        xml_text = d.dump_hierarchy()
        if is_share_new_avatar_prompt_xml(xml_text):
            close_share_new_avatar_prompt(d, timeout=1.5)
            time.sleep(0.5)
            continue
        if is_own_profile_xml(xml_text):
            return True
        if is_profile_xml(xml_text) and not is_own_profile_xml(xml_text):
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(1.0)
            continue
        if not _click_bottom_profile_tab(xml_text):
            try:
                # 找不到明确底部“我”时，不做坐标兜底，先回退再恢复主导航。
                # 这能避免注册后采集账号时从推荐流/别人主页误点笔记。
                d.press("back")
            except Exception:
                pass
            time.sleep(1.2)
            recover_xhs_navigation_surface(d, timeout=3)
            continue
        if wait_until(lambda: is_own_profile_xml(d.dump_hierarchy()), timeout=6, interval=0.5):
            return True
    xml_text = d.dump_hierarchy()
    if is_share_new_avatar_prompt_xml(xml_text):
        close_share_new_avatar_prompt(d, timeout=1.5)
        time.sleep(0.5)
        xml_text = d.dump_hierarchy()
    return is_own_profile_xml(xml_text)


def extract_profile_summary_from_xml(xml_text):
    """从已确认的个人主页 XML 提取昵称、小红书号和公开笔记数，不触发页面跳转。"""
    entries = extract_text_entries(xml_text)

    nickname = None
    xhs_user_id = None
    public_notes_count = 0

    for entry in entries:
        value = entry["value"]
        if entry["kind"] == "desc" and value.startswith("头像,"):
            candidate = value.split(",", 1)[1].strip()
            if is_valid_profile_nickname_candidate(candidate):
                nickname = candidate
            avatar_desc = value
            break
    else:
        avatar_desc = ""

    if not nickname:
        candidates = []
        for entry in entries:
            value = entry["value"]
            x1, y1, x2, y2 = entry["bounds"]
            if entry["kind"] != "text":
                continue
            if not 220 <= y1 <= 520:
                continue
            if not is_valid_profile_nickname_candidate(value):
                continue
            candidates.append((y1, x1, value))
        if candidates:
            nickname = sorted(candidates)[0][2]

    for entry in entries:
        match = re.search(r"小红书号[:：]\s*([A-Za-z0-9_]+)", entry["value"])
        if match:
            xhs_user_id = match.group(1)
            break

    for entry in entries:
        match = re.search(r"公开\s*(\d+)", entry["value"])
        if match:
            public_notes_count = int(match.group(1))
            break

    return {
        "nickname": nickname,
        "xhs_user_id": xhs_user_id,
        "public_notes_count": public_notes_count,
        "avatar_desc": avatar_desc,
    }


def extract_profile_summary(d):
    """
    从“我”的主页提取昵称、小红书号和公开笔记数。
    """
    assert_no_security_protection_prompt(d)
    if not go_to_profile(d):
        raise RuntimeError("未能进入个人主页")

    xml_text = d.dump_hierarchy()
    return extract_profile_summary_from_xml(xml_text)


def _wait_edit_profile_loaded_or_shell(d, timeout=8):
    """等待编辑资料页加载；返回 loaded/shell/loading/none。"""
    deadline = time.time() + timeout
    saw_shell = False
    shell_seen_at = 0.0
    saw_loading = False
    loading_seen_at = 0.0
    while time.time() < deadline:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if is_edit_profile_loaded_xml(xml_text):
            return "loaded"
        if is_edit_profile_shell_xml(xml_text):
            saw_shell = True
            if not shell_seen_at:
                shell_seen_at = time.time()
            # 空壳页通常不会继续自然加载，等太久只会撞外层资料超时。
            if time.time() - shell_seen_at >= 3.0:
                return "shell"
        if is_xhs_loading_spinner_xml(xml_text):
            saw_loading = True
            if not loading_seen_at:
                loading_seen_at = time.time()
            if time.time() - loading_seen_at >= 10.0:
                return "loading"
        time.sleep(0.5)
    if saw_loading:
        return "loading"
    return "shell" if saw_shell else "none"


def _wait_loading_spinner_recover(d, timeout=PROFILE_EDIT_LOADING_RECOVERY_SECONDS):
    """白屏加载圈先等自然恢复；返回 loaded/loading/none。"""
    deadline = time.time() + max(2.0, float(timeout))
    saw_loading = False
    while time.time() < deadline:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if is_edit_profile_loaded_xml(xml_text):
            return "loaded"
        if is_xhs_loading_spinner_xml(xml_text):
            saw_loading = True
        elif saw_loading:
            return "none"
        time.sleep(0.5)
    return "loading" if saw_loading else "none"


def _leave_blank_edit_profile(d):
    """编辑资料空壳/加载页恢复：退出当前空白页，为下一次重进做准备。"""
    for _ in range(3):
        try:
            d.press("back")
        except Exception:
            pass
        time.sleep(0.5)
        handle_system_dialogs(d, timeout=1.2)
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if not is_edit_profile_shell_xml(xml_text) and not is_xhs_loading_spinner_xml(xml_text):
            break


def _recover_own_profile_after_blank_edit_profile(d, *, timeout=10):
    """空壳页退出后优先回到自己的主页，避免停在首页信息流耗完整体预算。"""
    if ensure_own_profile_for_profile_edit(d, timeout=timeout):
        return True
    recover_xhs_navigation_surface(d, timeout=5)
    return ensure_own_profile_for_profile_edit(d, timeout=max(6, timeout))


def _restart_xhs_after_blank_edit_profile(d):
    """空壳页连续出现时，快速重启小红书，减少无效等待。"""
    try:
        d.app_stop("com.xingin.xhs")
    except Exception:
        try:
            d.shell("am force-stop com.xingin.xhs")
        except Exception:
            pass
    time.sleep(0.8)
    try:
        wake_and_unlock_device(d, retries=1)
    except Exception:
        pass
    try:
        ensure_xhs_permissions_pregranted(d)
    except Exception:
        pass
    try:
        d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
    except Exception:
        try:
            start_xiaohongshu(d, force_restart=True)
            return
        except Exception:
            pass
    time.sleep(1.8)
    handle_system_dialogs(d, timeout=3)
    recover_xhs_navigation_surface(d, timeout=4)
    _recover_own_profile_after_blank_edit_profile(d, timeout=10)


def _soft_reopen_xhs_after_edit_profile_stall(d):
    """编辑资料入口无响应时，先退出小红书再重新进入，不清数据。"""
    _leave_blank_edit_profile(d)
    try:
        d.press("home")
    except Exception:
        pass
    time.sleep(0.8)
    try:
        wake_and_unlock_device(d, retries=1)
    except Exception:
        pass
    try:
        ensure_xhs_permissions_pregranted(d)
    except Exception:
        pass
    try:
        d.shell(f"am start -W -n {XHS_MAIN_ACTIVITY}")
    except Exception:
        try:
            start_xiaohongshu(d, force_restart=False)
            return
        except Exception:
            pass
    time.sleep(1.8)
    handle_system_dialogs(d, timeout=3)
    recover_xhs_navigation_surface(d, timeout=4)
    _recover_own_profile_after_blank_edit_profile(d, timeout=10)


def _click_edit_profile_entry(d, *, click_deadline=None):
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        xml_text = ""
    if not is_own_profile_xml(xml_text):
        return False
    if click_deadline is None:
        click_deadline = time.time() + 5.0

    def _remaining_click_seconds(default_timeout):
        return max(0.0, min(float(default_timeout), click_deadline - time.time()))

    def _edit_profile_entry_state():
        try:
            current_xml = d.dump_hierarchy()
        except Exception:
            current_xml = ""
        if is_edit_profile_loaded_xml(current_xml):
            return "loaded"
        if is_edit_profile_shell_xml(current_xml):
            return "shell"
        if is_xhs_loading_spinner_xml(current_xml):
            return "loading"
        return ""

    def _edit_profile_entry_opened():
        return bool(_edit_profile_entry_state())

    def _click_and_wait(clicker, *, timeout=2.8):
        timeout = _remaining_click_seconds(timeout)
        if timeout <= 0:
            return ""
        try:
            clicker()
        except Exception:
            return ""
        deadline = time.time() + timeout
        while time.time() < deadline:
            state = _edit_profile_entry_state()
            if state:
                return state
            time.sleep(0.25)
        return ""

    def _click_entry_from_xml(label):
        if time.time() >= click_deadline:
            return ""
        candidates = []
        try:
            root = ET.fromstring(xml_text)
            parent_by_id = {id(child): parent for parent in root.iter("node") for child in list(parent)}
            for node in root.iter("node"):
                node_text = str(node.attrib.get("text") or "").strip()
                node_desc = str(node.attrib.get("content-desc") or "").strip()
                if node_text != label and node_desc != label:
                    continue
                bounds_raw = node.attrib.get("bounds")
                if not bounds_raw:
                    continue
                x1, y1, x2, y2 = parse_bounds(bounds_raw)
                if y1 < 120 or y2 > 1000:
                    continue
                clickable_rank = 0 if node.attrib.get("clickable") == "true" else 1
                parent_bounds = None
                parent = parent_by_id.get(id(node))
                parent_raw = parent.attrib.get("bounds") if parent is not None else ""
                if parent_raw:
                    px1, py1, px2, py2 = parse_bounds(parent_raw)
                    if py1 >= 120 and py2 <= 1000 and px2 > px1 and py2 > py1:
                        parent_bounds = (px1, py1, px2, py2)
                candidates.append((clickable_rank, y1, x1, (x1, y1, x2, y2), parent_bounds))
        except Exception:
            return False
        if not candidates:
            return False
        _, _, _, bounds, parent_bounds = sorted(candidates)[0]
        x, y = bounds_center(bounds)
        log(f"点击{label}入口: ({x},{y})")
        state = _click_and_wait(lambda: d.click(x, y))
        if state:
            return state
        if parent_bounds is not None and parent_bounds != bounds:
            px, py = bounds_center(parent_bounds)
            log(f"点击{label}父区域入口: ({px},{py})")
            state = _click_and_wait(lambda: d.click(px, py))
            if state:
                return state
        return ""

    for label in ("编辑资料", "编辑主页"):
        state = _click_entry_from_xml(label)
        if state:
            return state
    for label in ("编辑资料", "编辑主页"):
        if time.time() >= click_deadline:
            return ""
        selector = d(text=label)
        if selector.exists:
            log(f"点击{label}入口(selector)")
            state = _click_and_wait(lambda selector=selector: selector.click(), timeout=3.5)
            if state:
                return state
    if time.time() < click_deadline and click_first_existing_text(
        d,
        ["编辑资料", "编辑主页"],
        timeout=_remaining_click_seconds(1),
    ):
        state = _click_and_wait(lambda: None, timeout=3.0)
        if state:
            log("点击编辑资料入口(selector-fallback)")
            return state
    if time.time() < click_deadline and click_first_matching_node(
        d,
        ["编辑资料", "编辑主页"],
        clickable_only=True,
        min_y=120,
        max_y=900,
    ):
        state = _click_and_wait(lambda: None, timeout=3.0)
        if state:
            log("点击编辑资料入口(node-fallback)")
            return state
    if time.time() < click_deadline and click_first_matching_node(
        d,
        ["编辑资料", "编辑主页"],
        clickable_only=False,
        min_y=120,
        max_y=900,
    ):
        state = _click_and_wait(lambda: None, timeout=3.0)
        if state:
            log("点击编辑资料入口(node-text-fallback)")
            return state
    if is_own_profile_xml(xml_text):
        log("⚠️ 编辑资料入口点击后未响应，准备重试")
    return ""


def _profile_edit_budget_seconds() -> float:
    try:
        value = float(os.environ.get("XHS_PROFILE_EDIT_BUDGET_SECONDS") or PROFILE_EDIT_DEFAULT_BUDGET_SECONDS)
    except Exception:
        value = PROFILE_EDIT_DEFAULT_BUDGET_SECONDS
    return min(120.0, max(45.0, value))


def open_edit_profile(d):
    """进入完整编辑资料页；若遇到网络空壳页，自动退出重进/重启重进。"""
    assert_no_security_protection_prompt(d)
    budget_seconds = _profile_edit_budget_seconds()
    started_at = time.time()
    deadline = time.time() + budget_seconds
    try:
        current_xml = d.dump_hierarchy()
    except Exception:
        current_xml = ""
    if is_edit_profile_loaded_xml(current_xml):
        return True
    if is_edit_profile_blank_xml(current_xml):
        if is_xhs_loading_spinner_xml(current_xml):
            log("⚠️ 编辑资料页白屏加载中，先等待页面自然恢复")
            if _wait_loading_spinner_recover(d) == "loaded":
                return True
        log("⚠️ 编辑资料页内容未加载，退出重进")
        _leave_blank_edit_profile(d)
        _recover_own_profile_after_blank_edit_profile(d, timeout=4)

    first_cycle_phases = [
        ("返回重试", 3, "back"),
        ("重进小红书后重试", 2, "soft_reopen"),
        ("清后台后重试", 1, "force_restart"),
    ]
    followup_cycle_phases = [
        ("重进小红书后继续重试", 2, "soft_reopen"),
        ("清后台后继续重试", 1, "force_restart"),
    ]
    attempt_index = 0
    cycle_index = 0
    consecutive_shell_stalls = 0

    while True:
        phases = first_cycle_phases if cycle_index == 0 else followup_cycle_phases
        for phase_label, phase_attempts, recovery_action in phases:
            remaining = deadline - time.time()
            if remaining <= 6:
                log(f"⚠️ 进入编辑资料页已用满 {budget_seconds:.0f}s，停止资料入口重试")
                return False

            if recovery_action == "soft_reopen":
                log("⚠️ 编辑资料入口多次无响应，退出小红书重新进入后继续测试")
                _soft_reopen_xhs_after_edit_profile_stall(d)
            elif recovery_action == "force_restart":
                log("⚠️ 编辑资料入口重进后仍无响应，清掉小红书后台后继续测试")
                _restart_xhs_after_blank_edit_profile(d)

            for _ in range(phase_attempts):
                attempt_index += 1
                remaining = deadline - time.time()
                if remaining <= 6:
                    log(f"⚠️ 进入编辑资料页已用满 {budget_seconds:.0f}s，停止资料入口重试")
                    return False

                profile_timeout = min(5.0, max(2.0, remaining - 6.0))
                if not ensure_own_profile_for_profile_edit(d, timeout=profile_timeout):
                    elapsed = max(0.0, time.time() - started_at)
                    log(
                        f"⚠️ 未能进入自己的主页，跳过本次编辑入口尝试"
                        f"（第{attempt_index}次，已用{elapsed:.0f}/{budget_seconds:.0f}s）"
                    )
                    _leave_blank_edit_profile(d)
                    if deadline - time.time() > 8:
                        _recover_own_profile_after_blank_edit_profile(d, timeout=min(4, max(2, deadline - time.time() - 4)))
                    time.sleep(0.4)
                    continue

                remaining = deadline - time.time()
                if remaining <= 4:
                    log(f"⚠️ 进入编辑资料页已用满 {budget_seconds:.0f}s，停止资料入口重试")
                    return False
                wait_timeout = min(5.0, max(2.0, remaining - 4.0))
                click_deadline = time.time() + wait_timeout
                entry_state = _click_edit_profile_entry(d, click_deadline=click_deadline)
                if entry_state == "loaded":
                    return True
                remaining_wait_timeout = max(0.0, click_deadline - time.time())
                followup_state = _wait_edit_profile_loaded_or_shell(d, timeout=remaining_wait_timeout)
                state = "loaded" if followup_state == "loaded" else (entry_state or followup_state)
                if state == "loaded":
                    return True
                while time.time() < click_deadline:
                    try:
                        current_xml = d.dump_hierarchy()
                    except Exception:
                        current_xml = ""
                    if is_edit_profile_loaded_xml(current_xml):
                        return True
                    if is_edit_profile_shell_xml(current_xml):
                        state = state or "shell"
                    elif is_xhs_loading_spinner_xml(current_xml):
                        state = state or "loading"
                    time.sleep(0.5)

                elapsed = max(0.0, time.time() - started_at)
                log(
                    f"⚠️ 点击编辑资料后5秒内未进入可编辑页面，返回后重试"
                    f"（第{attempt_index}次，{phase_label}，已用{elapsed:.0f}/{budget_seconds:.0f}s，"
                    f"state={state or entry_state or 'none'}）"
                )
                if (state or entry_state) == "shell":
                    consecutive_shell_stalls += 1
                else:
                    consecutive_shell_stalls = 0
                if consecutive_shell_stalls >= 2 and deadline - time.time() > 12:
                    log("⚠️ 编辑资料入口连续空壳无响应，提前清后台重启小红书后继续")
                    _restart_xhs_after_blank_edit_profile(d)
                    consecutive_shell_stalls = 0
                    continue
                _leave_blank_edit_profile(d)
                if deadline - time.time() > 8:
                    _recover_own_profile_after_blank_edit_profile(d, timeout=min(4, max(2, deadline - time.time() - 4)))
                time.sleep(0.4)

        cycle_index += 1

    return False


def change_nickname(d, new_nickname):
    """修改昵称。"""
    assert_no_security_protection_prompt(d)
    if not open_edit_profile(d):
        raise RuntimeError("未能进入编辑资料页")

    name_keywords = ["名字", "昵称", "用户名"]
    found_name_entry = False
    for attempt in range(5):
        if click_first_matching_node(d, name_keywords, clickable_only=True, min_y=0):
            found_name_entry = True
            break
        if click_first_matching_node(d, name_keywords, clickable_only=False, min_y=0):
            found_name_entry = True
            break
        if click_first_existing_text(d, name_keywords, timeout=1.5):
            found_name_entry = True
            break
        try:
            d.swipe(540, 1550, 540, 760, 0.22)
        except Exception:
            pass
        time.sleep(0.8)
    if not found_name_entry:
        raise RuntimeError("未找到名字入口")

    if not wait_until(lambda: d(text="保存").exists and len(d(className="android.widget.EditText")) > 0, timeout=6):
        raise RuntimeError("未进入昵称编辑页")

    inputs = d(className="android.widget.EditText")
    if len(inputs) > 0:
        current_value = (inputs[0].get_text() or "").strip()
        if current_value == str(new_nickname).strip():
            return True

    if not set_edit_text(d, 0, new_nickname):
        raise RuntimeError("昵称输入失败")

    # 先缓存“保存”按钮坐标。昵称编辑页里必须优先点“保存”，不能先按返回，
    # 否则容易直接退回上层页，后续再误点到“预览”。
    save_center = None
    try:
        save_selector = d(text="保存")
        if save_selector.exists:
            info = save_selector.info or {}
            bounds = info.get("bounds") or {}
            left = int(bounds.get("left", 0))
            top = int(bounds.get("top", 0))
            right = int(bounds.get("right", 0))
            bottom = int(bounds.get("bottom", 0))
            if right > left and bottom > top:
                save_center = ((left + right) // 2, (top + bottom) // 2)
    except Exception:
        save_center = None

    # 直接点击保存；不要先返回。
    if save_center is not None:
        try:
            d.click(*save_center)
        except Exception:
            save_center = None
    if save_center is None and not click_first_existing_text(d, ["保存"], timeout=2):
        try:
            save_selector = d(text="保存")
            if save_selector.exists:
                info = save_selector.info or {}
                bounds = info.get("bounds") or {}
                left = int(bounds.get("left", 0))
                top = int(bounds.get("top", 0))
                right = int(bounds.get("right", 0))
                bottom = int(bounds.get("bottom", 0))
                if right > left and bottom > top:
                    d.click((left + right) // 2, (top + bottom) // 2)
                else:
                    raise RuntimeError("未找到保存按钮")
            else:
                raise RuntimeError("未找到保存按钮")
        except Exception as exc:
            raise RuntimeError(f"未找到保存按钮: {exc}") from exc

    handle_system_dialogs(d, timeout=2)
    time.sleep(1.5)

    # 保存后先等页面稳定，再确认昵称是否已经生效。
    def _nickname_persisted() -> bool:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        # 必须确认是自己的主页；不能把作者页/别人主页上的同名昵称当成功。
        if is_own_profile_xml(xml_text):
            summary = extract_profile_summary_from_xml(xml_text)
            return str(summary.get("nickname") or "").strip() == str(new_nickname).strip()
        return False

    if wait_until(_nickname_persisted, timeout=10):
        return True

    # 如果仍停留在昵称编辑页，说明刚才大概率没有真正点中“保存”，再直接重试一次保存。
    if wait_until(lambda: d(text="保存").exists and len(d(className="android.widget.EditText")) > 0, timeout=3):
        retried = False
        if save_center is not None:
            try:
                d.click(*save_center)
                retried = True
            except Exception:
                retried = False
        if not retried:
            click_first_existing_text(d, ["保存"], timeout=1.5)
        handle_system_dialogs(d, timeout=1.5)
        if wait_until(_nickname_persisted, timeout=8):
            return True

    # 只有确认不是“保存未点中”，再尝试返回到上层页做一次状态确认。
    if wait_until(lambda: is_edit_profile_xml(d.dump_hierarchy()), timeout=3):
        try:
            d.press("back")
        except Exception:
            pass
        if wait_until(_nickname_persisted, timeout=6):
            return True

    # 兜底再验收一次：部分机型保存后已经回到自己的主页且昵称已生效，
    # 但前面的短等待/页面稳定判断可能没抓到，不能误判成资料失败。
    try:
        handle_system_dialogs(d, timeout=1.0)
    except Exception:
        pass
    if wait_until(_nickname_persisted, timeout=5, interval=0.5):
        log("✅ 昵称已在个人主页生效，按成功收口")
        return True

    raise RuntimeError("保存后未返回资料页（昵称未生效）")

    return True


def set_avatar_from_first_album_image(d):
    """把头像改成相册第一张图。"""
    assert_no_security_protection_prompt(d)
    width, height = d.window_size()

    def _safe_dump_xml():
        try:
            return d.dump_hierarchy()
        except Exception:
            return ""

    def _current_activity() -> str:
        try:
            return str((d.app_current() or {}).get("activity") or "")
        except Exception:
            return ""

    def _is_avatar_crop_page() -> bool:
        activity = _current_activity()
        xml_text = _safe_dump_xml()
        if "AlbumActivity" in activity or is_photo_permission_dialog_xml(xml_text):
            return False
        crop_activity_markers = ("ClipActivity", "Crop", "AvatarClip", "ImageClip")
        if any(marker in activity for marker in crop_activity_markers):
            return True
        crop_text_markers = ("保存", "完成", "使用", "裁剪", "移动和缩放", "拖动照片")
        return any(marker in xml_text for marker in crop_text_markers) and "上传新头像" not in xml_text

    def _click_avatar_crop_save() -> bool:
        for label in ("保存", "完成", "使用", "确定"):
            try:
                if click_first_existing_text(d, [label], timeout=0.6):
                    return True
            except Exception:
                pass
        try:
            clicked = click_exact_text_from_xml(d, _safe_dump_xml(), ["保存", "完成", "使用", "确定"])
            if clicked:
                return True
        except Exception:
            pass
        if _is_avatar_crop_page():
            try:
                d.click(width - 84, max(92, int(height * 0.055)))
                return True
            except Exception:
                return False
        return False

    def _wait_after_album_pick(timeout: float = 10.0) -> str:
        deadline = time.time() + max(float(timeout or 0), 1.0)
        while time.time() < deadline:
            handle_system_dialogs(d, timeout=1.0)
            if _is_avatar_crop_page():
                return "crop"
            if _avatar_save_landed():
                return "landed"
            time.sleep(0.4)
        return ""

    def _album_ready() -> bool:
        try:
            activity = str(d.app_current().get("activity", "") or "")
        except Exception:
            activity = ""
        xml_text = _safe_dump_xml()
        if is_photo_permission_dialog_xml(xml_text):
            return False
        return "AlbumActivity" in activity or ("全部" in xml_text and "上传新头像" not in xml_text)

    def _avatar_save_landed() -> bool:
        """头像裁剪点保存后，接受资料页/个人页/首页作为稳定落点。"""
        handle_system_dialogs(d, timeout=1.0)
        xml_text = _safe_dump_xml()
        if is_edit_profile_xml(xml_text) or is_profile_xml(xml_text) or is_home_xml(xml_text):
            return True
        activity = str((d.app_current() or {}).get("activity") or "")
        if "AvatarPreviewActivity" in activity or d(text="上传新头像").exists:
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(0.8)
            xml_text = _safe_dump_xml()
            return is_edit_profile_xml(xml_text) or is_profile_xml(xml_text) or is_home_xml(xml_text)
        if "XhsReactActivity" in activity:
            if any(marker in xml_text for marker in ("保存", "完成", "使用", "裁剪")):
                return False
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(0.8)
            xml_text = _safe_dump_xml()
            return is_edit_profile_xml(xml_text) or is_profile_xml(xml_text) or is_home_xml(xml_text)
        return False

    def _open_avatar_preview_from_profile():
        if not ensure_own_profile_for_profile_edit(d):
            return False
        xml_text = d.dump_hierarchy()
        if not is_own_profile_xml(xml_text):
            return False
        avatar_bounds = None
        for node in iter_nodes(xml_text):
            desc = str(node.attrib.get("content-desc") or "").strip()
            if not (desc.startswith("头像,") or desc == "头像"):
                continue
            bounds_raw = node.attrib.get("bounds")
            if not bounds_raw:
                continue
            avatar_bounds = parse_bounds(bounds_raw)
            break
        if avatar_bounds is not None:
            d.click(*bounds_center(avatar_bounds))
        else:
            return False
        return wait_until(
            lambda: "AvatarPreviewActivity" in d.app_current().get("activity", "") or d(text="上传新头像").exists,
            timeout=6,
        )

    if not _open_avatar_preview_from_profile():
        if not open_edit_profile(d):
            raise RuntimeError("未能进入编辑资料页")

        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        if not is_edit_profile_xml(xml_text):
            raise RuntimeError("未处于编辑资料页，禁止坐标点击头像入口")
        d.click(width // 2, int(height * 0.164))

        if not wait_until(
            lambda: "AvatarPreviewActivity" in d.app_current().get("activity", "") or d(text="上传新头像").exists,
            timeout=6,
        ):
            if not _open_avatar_preview_from_profile():
                raise RuntimeError("未进入头像预览页")

    upload_clicked = click_first_matching_node(d, ["上传新头像"], clickable_only=True, min_y=int(height * 0.45))
    if not upload_clicked:
        upload_clicked = click_first_matching_node(d, ["上传新头像"], clickable_only=False, min_y=int(height * 0.45))
    if not upload_clicked and d(text="上传新头像").exists:
        try:
            info = d(text="上传新头像").info or {}
            bounds = info.get("bounds") or {}
            left = int(bounds.get("left", 0))
            top = int(bounds.get("top", 0))
            right = int(bounds.get("right", 0))
            bottom = int(bounds.get("bottom", 0))
            if right > left and bottom > top:
                d.click((left + right) // 2, (top + bottom) // 2)
                upload_clicked = True
        except Exception:
            pass
    if not upload_clicked:
        d(text="上传新头像").click()

    if not wait_until(_album_ready, timeout=4):
        handle_system_dialogs(d, timeout=6)
    if not wait_until(_album_ready, timeout=8):
        handle_system_dialogs(d, timeout=6)
    if not wait_until(_album_ready, timeout=8):
        raise RuntimeError("未进入头像相册页")

    handle_system_dialogs(d, timeout=2)
    if is_photo_permission_dialog_xml(_safe_dump_xml()):
        raise RuntimeError("照片权限未授予全部允许")

    if not click_first_large_clickable(d, min_y=200):
        raise RuntimeError("未找到头像相册第一张图")

    pick_state = _wait_after_album_pick(timeout=10)
    if pick_state == "landed":
        return True
    if pick_state != "crop":
        raise RuntimeError("未进入头像裁剪页")

    save_clicks = 0
    while save_clicks < 3:
        try:
            _click_avatar_crop_save()
        except Exception:
            pass
        save_clicks += 1
        time.sleep(1.5)
        if not _is_avatar_crop_page():
            break

    if wait_until(_avatar_save_landed, timeout=8):
        return True

    if wait_until(
        lambda: "AvatarPreviewActivity" in d.app_current().get("activity", "") or d(text="上传新头像").exists,
        timeout=6,
    ):
        try:
            d.press("back")
        except Exception:
            pass
        if wait_until(_avatar_save_landed, timeout=8):
            return True

    if wait_until(_is_avatar_crop_page, timeout=3):
        try:
            _click_avatar_crop_save()
        except Exception:
            pass
        if wait_until(_avatar_save_landed, timeout=8):
            return True

    if wait_until(_avatar_save_landed, timeout=8):
        return True

    try:
        start_xiaohongshu(d, force_restart=False)
        time.sleep(1.2)
        if go_to_profile(d):
            return True
    except Exception:
        pass

    raise RuntimeError("头像保存后未回到资料页")

    return True


def open_note_editor_with_first_album_image(d):
    """用相册第一张图进入笔记编辑页。"""
    start_xiaohongshu(d)

    if not wait_until(lambda: d(description="发布").exists or d(text="首页").exists, timeout=6):
        raise RuntimeError("未进入可发布的首页状态")

    if d(description="发布").exists:
        d(description="发布").click()
    else:
        width, height = d.window_size()
        d.click(width // 2, int(height * 0.972))

    if not wait_until(lambda: d(text="从相册选择").exists, timeout=5):
        raise RuntimeError("未打开发布方式面板")

    d(text="从相册选择").click()

    if not wait_until(lambda: "AlbumActivity" in d.app_current().get("activity", ""), timeout=8):
        raise RuntimeError("未进入发布相册页")

    if not click_first_large_clickable(d, min_y=220):
        raise RuntimeError("未找到发布相册第一张图")

    if not wait_until(lambda: d(text="下一步").exists, timeout=8):
        raise RuntimeError("未进入素材预览页")

    d(text="下一步").click()

    if not wait_until(lambda: d(text="下一步").exists, timeout=8):
        raise RuntimeError("未进入图片编辑页")

    d(text="下一步").click()

    if wait_until(lambda: d(text="取消").exists and "位置信息" in d.dump_hierarchy(), timeout=4):
        d(text="取消").click()

    if not wait_until(lambda: d(text="添加标题").exists and d(text="添加正文").exists and d(text="发布笔记").exists, timeout=10):
        raise RuntimeError("未进入笔记发布编辑页")

    return True


def publish_note(d, title, body):
    """发布一篇图文笔记。"""
    if not open_note_editor_with_first_album_image(d):
        return False

    if not set_edit_text(d, 0, title):
        raise RuntimeError("标题输入失败")
    if not set_edit_text(d, 1, body):
        raise RuntimeError("正文输入失败")

    if not click_first_existing_text(d, ["发布笔记"], timeout=2):
        raise RuntimeError("未找到发布笔记按钮")

    if wait_until(
        lambda: "以下情况需声明" in d.dump_hierarchy() or d(text="添加声明").exists,
        timeout=5,
    ):
        if not click_first_existing_text(d, ["发布笔记"], timeout=2):
            raise RuntimeError("声明弹层出现后未找到发布笔记按钮")

    def _published():
        xml_text = d.dump_hierarchy()
        activity = d.app_current().get("activity", "")
        if "发布笔记" in xml_text:
            return False
        return (
            "IndexActivityV2" in activity
            or "XhsReactActivity" in activity
            or "笔记" in xml_text
            or "首页" in xml_text
            or "我" in xml_text
        )

    if not wait_until(_published, timeout=20, interval=1):
        raise RuntimeError("点击发布后未看到成功跳转")

    return True
