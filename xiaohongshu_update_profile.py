#!/usr/bin/env python3
"""
小红书资料更新脚本
==================

复用现有的昵称修改/头像修改逻辑，支持：
1. 直接传 device_ip + adb_port
2. 传 slot，从配置文件里解析设备

功能：
- 修改昵称
- 把本地图片推送到云机相册
- 用相册第一张图片更新头像

示例：
  python3 xiaohongshu_update_profile.py --slot 7 --nickname ide --avatar /path/to/avatar.jpg
  python3 xiaohongshu_update_profile.py --device-ip 192.168.2.125 --adb-port 30600 --nickname ide --avatar ./tmp/a.jpg
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from xiaohongshu_mobile_common import (
    change_nickname,
    account_ban_prompt_texts,
    account_ban_prompt_visible,
    close_share_new_avatar_prompt,
    connect_device,
    extract_profile_summary,
    handle_system_dialogs,
    ensure_own_profile_for_profile_edit,
    is_edit_profile_xml,
    is_own_profile_xml,
    log,
    open_edit_profile,
    resolve_adb_device_address,
    security_protection_prompt_visible,
    set_avatar_from_first_album_image,
    start_xiaohongshu,
    extract_profile_summary_from_xml,
)
from app.services.xhs_nickname_generator import XHSNicknameGenerator


DEFAULT_SLOT_CONFIG = PROJECT_ROOT / "configs" / "xhs_register_backup_standard.json"
DEFAULT_REMOTE_ALBUM_DIR = "/sdcard/DCIM/CodexProfile"
RESULT_PREFIX = "RESULT_JSON:"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="修改小红书昵称和头像")

    target = parser.add_mutually_exclusive_group()
    target.add_argument("--slot", type=int, help="坑位编号，例如 7")
    target.add_argument("--device", help="设备地址，例如 192.168.2.125:30600")

    parser.add_argument("--device-ip", help="设备 IP，可与 --adb-port 配合使用")
    parser.add_argument("--adb-port", type=int, help="ADB 端口，可与 --device-ip 配合使用")
    parser.add_argument("--config", default=str(DEFAULT_SLOT_CONFIG), help=f"slot 配置文件，默认 {DEFAULT_SLOT_CONFIG}")

    parser.add_argument("--nickname", default="", help="新昵称")
    parser.add_argument("--avatar", default="", help="本地头像图片路径")
    parser.add_argument("--avatar-artifact-path", default="", help="调度器人设池中的头像落盘路径，优先用于兜底")
    parser.add_argument("--remote-album-dir", default=DEFAULT_REMOTE_ALBUM_DIR, help="云机相册目录")
    parser.add_argument("--avatar-retry-attempts", type=int, default=2, help="头像流程内部重试次数，默认2")
    parser.add_argument("--full-retry-attempts", type=int, default=1, help="资料全流程重试次数，默认1")
    parser.add_argument("--skip-avatar", action="store_true", help="只改昵称，不改头像")
    parser.add_argument("--skip-nickname", action="store_true", help="只改头像，不改昵称")
    args = parser.parse_args()
    if not (
        args.slot is not None
        or args.device
        or (args.device_ip and args.adb_port is not None)
    ):
        parser.error("请提供 --slot、--device，或 --device-ip + --adb-port")
    if not args.skip_nickname and not str(args.nickname or "").strip():
        parser.error("未跳过昵称时必须提供 --nickname")
    if not args.skip_avatar and not str(args.avatar or "").strip():
        parser.error("未跳过头像时必须提供 --avatar")
    return args


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_device_from_slot(slot: int, config_path: Path) -> Tuple[str, str, dict[str, Any]]:
    config_path = Path(config_path).expanduser()
    if not config_path.is_absolute():
        config_path = (PROJECT_ROOT / config_path).resolve()
    else:
        config_path = config_path.resolve()
    if not config_path.exists():
        raise FileNotFoundError(f"配置文件不存在: {config_path}")

    data = load_json(config_path)
    bindings = data.get("slot_bindings") or data.get("devices") or []
    for item in bindings:
        if int(item.get("slot", -1)) != int(slot):
            continue
        device_ip = str(item.get("device_ip") or "").strip()
        adb_port = str(item.get("adb_port") or "").strip()
        if not device_ip or not adb_port:
            raise RuntimeError(f"坑位 {slot} 缺少 device_ip/adb_port: {item}")
        return device_ip, adb_port, item
    raise RuntimeError(f"配置文件 {config_path} 中未找到坑位 {slot}")


def resolve_device(args: argparse.Namespace) -> Tuple[str, str, Optional[dict[str, Any]]]:
    if args.device_ip and args.adb_port:
        return str(args.device_ip), str(args.adb_port), None

    if args.device:
        if ":" not in args.device:
            raise ValueError("--device 格式必须是 ip:port")
        device_ip, adb_port = args.device.split(":", 1)
        return device_ip.strip(), adb_port.strip(), None

    if args.slot is not None:
        return resolve_device_from_slot(args.slot, Path(args.config))

    raise ValueError("请提供 --slot、--device，或 --device-ip + --adb-port")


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
            current = f"{candidate}:{current}"
    os.environ["PATH"] = current


def push_avatar_to_album(d: Any, local_avatar: Path, remote_album_dir: str) -> str:
    if not local_avatar.exists():
        raise FileNotFoundError(f"头像文件不存在: {local_avatar}")

    suffix = local_avatar.suffix.lower() or ".jpg"
    remote_path = f"{remote_album_dir.rstrip('/')}/IMG_{int(time.time())}_codex_profile{suffix}"

    log("推送头像图片到云机相册")
    try:
        d.shell(f"mkdir -p {remote_album_dir}")
    except Exception:
        pass

    d.push(str(local_avatar), remote_path)

    scan_cmds = [
        f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote_path}",
        "am broadcast -a android.intent.action.MEDIA_MOUNTED -d file:///sdcard",
    ]
    for cmd in scan_cmds:
        try:
            result = d.shell(cmd)
            output = getattr(result, "output", "") or ""
            log(f"刷新媒体库: {cmd} -> {output.strip()[:100]}")
        except Exception as exc:
            log(f"刷新媒体库失败: {cmd} -> {exc}")

    try:
        listing = d.shell(f"ls -lt {remote_album_dir} | head").output
        log(f"相册目录预览:\n{listing}")
    except Exception:
        pass

    return remote_path


def emit_result(payload: dict[str, Any]) -> None:
    print(f"{RESULT_PREFIX}{json.dumps(payload, ensure_ascii=False)}", flush=True)


def _is_retryable_profile_update_error(error: Any) -> bool:
    text = str(error or "").strip().lower()
    if not text:
        return False
    needles = [
        "未能进入编辑资料页",
        # 昵称保存后如果 UIA/页面空壳导致没有采集到主页，不要直接判资料失败；
        # 先重连补跑一次，只有明确封禁提示才按封禁收口。
        "保存后未返回资料页",
        "昵称未生效",
        "remote end closed connection without response",
        "device offline",
        "not online",
        "connection aborted",
        "connection reset",
        "broken pipe",
        "read timed out",
        "uiautomator",
        "transport is closing",
        "unknown rpc error",
        "nullpointerexception",
        "screenshot",
    ]
    return any(needle in text for needle in needles)


def _capture_failure_artifacts(d: Any, adb_port: str, result: dict[str, Any]) -> None:
    """资料失败时留页面证据，便于区分封禁提示和普通流程失败。"""
    artifact_dir = PROJECT_ROOT / "tmp" / "profile-failures"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())
    try:
        xml_text = d.dump_hierarchy()
        xml_path = artifact_dir / f"profile_failure_{adb_port}_{stamp}.xml"
        xml_path.write_text(xml_text, encoding="utf-8")
        result["failure_xml_path"] = str(xml_path)
    except Exception as exc:
        result["failure_xml_error"] = str(exc)
    try:
        screenshot_path = artifact_dir / f"profile_failure_{adb_port}_{stamp}.png"
        d.screenshot(str(screenshot_path))
        result["failure_screenshot_path"] = str(screenshot_path)
    except Exception as exc:
        result["failure_screenshot_error"] = str(exc)


def _close_avatar_share_prompt_if_present(d: Any, result: dict[str, Any], stage: str) -> bool:
    """关闭头像保存后的分享引导，避免误判资料验收失败。"""
    try:
        closed = bool(close_share_new_avatar_prompt(d, timeout=2.2))
    except Exception as exc:
        result.setdefault("avatar_share_prompt_close_errors", []).append(f"{stage}: {exc}")
        return False
    if closed:
        result["avatar_share_prompt_closed"] = True
        result.setdefault("avatar_share_prompt_closed_stages", []).append(stage)
        log(f"✅ 已关闭头像分享引导弹窗（{stage}）")
    return closed


def _nickname_variants(nickname: str) -> list[str]:
    base = str(nickname or "").strip()
    variants = [base]
    sanitized = XHSNicknameGenerator.sanitize_for_xhs_profile(base, keep_digits=True)
    if sanitized and sanitized not in variants:
        variants.append(sanitized)
    candidates = [
        base.replace("·", ""),
        base.replace("·", "-"),
        base.replace("·", ""),
        base.replace("·", "").replace(" ", ""),
        base.replace("·", "-").replace(" ", ""),
    ]
    for item in candidates:
        item = XHSNicknameGenerator.sanitize_for_xhs_profile(str(item or "").strip(), keep_digits=True)
        if item and item not in variants:
            variants.append(item)
    return variants


def _profile_matches_applied_target(
    profile: dict[str, Any],
    applied_nickname: str,
    *,
    skip_nickname: bool,
    skip_avatar: bool,
) -> bool:
    nickname_ok = True if skip_nickname else (
        str(profile.get("nickname") or "").strip() == str(applied_nickname).strip()
    )
    xhs_user_id_ok = bool(str(profile.get("xhs_user_id") or "").strip())
    avatar_ok = True
    if not skip_avatar:
        avatar_desc = str(profile.get("avatar_desc") or "").strip()
        avatar_ok = bool(avatar_desc.startswith("头像,"))
    return nickname_ok and xhs_user_id_ok and avatar_ok


def _collect_current_profile_if_ready(d: Any) -> dict[str, Any]:
    """从当前页面直接验收自己的主页，避免成功后又导航导致误判。"""
    xml_text = d.dump_hierarchy()
    if not is_own_profile_xml(xml_text):
        raise RuntimeError("当前页不是自己的个人主页")
    return extract_profile_summary_from_xml(xml_text)


def _quick_collect_profile_for_precheck(d: Any, *, timeout_seconds: float = 3.0) -> dict[str, Any]:
    """快速确认当前账号主页，不触发慢采集或深度导航。"""
    deadline = time.time() + max(float(timeout_seconds or 0), 0.5)
    last_error = "未能进入个人主页"
    while time.time() < deadline:
        _close_avatar_share_prompt_if_present(d, {}, "quick_precheck")
        if ensure_own_profile_for_profile_edit(d, timeout=1.0):
            try:
                return _collect_current_profile_if_ready(d)
            except Exception as exc:
                last_error = str(exc) or last_error
        time.sleep(0.2)
    raise RuntimeError(last_error)


def run(
    cloud_ip: str,
    adb_port: str,
    nickname: str,
    avatar_path: Path,
    *,
    remote_album_dir: str,
    skip_avatar: bool,
    skip_nickname: bool,
    avatar_retry_attempts: int = 2,
    full_retry_attempts: int = 1,
    avatar_artifact_path: str = "",
) -> dict[str, Any]:
    adb_device = resolve_adb_device_address(cloud_ip, adb_port)
    log("=== 更新小红书资料 ===")
    log(f"云机: {adb_device}")
    log(f"昵称: {nickname}")
    log(f"头像: {avatar_path}")
    if avatar_artifact_path:
        log(f"头像兜底: {avatar_artifact_path}")

    ensure_adb_path()
    max_flow_attempts = max(int(full_retry_attempts), 1)
    last_result: dict[str, Any] = {
        "success": False,
        "device": adb_device,
        "nickname_target": nickname,
        "avatar_path": str(avatar_path),
        "remote_album_dir": remote_album_dir,
        "flow_attempts": max_flow_attempts,
        "step_results": {},
    }

    for flow_attempt in range(1, max_flow_attempts + 1):
        result: dict[str, Any] = {
            "success": False,
            "device": adb_device,
            "nickname_target": nickname,
            "avatar_path": str(avatar_path),
            "remote_album_dir": remote_album_dir,
            "flow_attempt": flow_attempt,
            "flow_attempts": max_flow_attempts,
            "step_results": {},
        }
        try:
            d = None
            if flow_attempt > 1:
                log(f"🔁 资料更新全流程重试（{flow_attempt}/{max_flow_attempts}）")
            d, _ = connect_device(cloud_ip, adb_port)
            log("✓ 设备已连接")
            start_xiaohongshu(d, force_restart=False)
            time.sleep(1.5)
            handle_system_dialogs(d, timeout=3)
            ban_texts = account_ban_prompt_texts(d)
            if ban_texts:
                result["account_banned"] = True
                result["account_ban_prompt_texts"] = ban_texts
                raise RuntimeError("账号封禁：页面明确提示封禁/违规限制，需要重新完整流程")
            if security_protection_prompt_visible(d):
                raise RuntimeError("账号风控：安全保护已启动，需要验证/重新完整流程")

            nickname_candidates = _nickname_variants(nickname) if not skip_nickname else []
            applied_nickname = nickname
            nickname_already_set = False
            initial_profile = {"status": "skipped"}
            try:
                _close_avatar_share_prompt_if_present(d, result, f"precheck_{flow_attempt}")
                collected_profile = _quick_collect_profile_for_precheck(d, timeout_seconds=3.0)
                initial_profile = dict(collected_profile)
                current_nickname = str(collected_profile.get("nickname") or "").strip()
                current_xhs_user_id = str(collected_profile.get("xhs_user_id") or "").strip()
                result["profile_precheck"] = {
                    "success": True,
                    "nickname": current_nickname,
                    "xhs_user_id": current_xhs_user_id,
                }
                if (
                    not skip_nickname
                    and current_xhs_user_id
                    and current_nickname
                    and current_nickname in nickname_candidates
                ):
                    nickname_already_set = True
                    applied_nickname = current_nickname
                    result["step_results"]["nickname"] = {
                        "success": True,
                        "skipped": True,
                        "reason": "already_target_on_profile_entry",
                        "current_value": current_nickname,
                        "target_value": applied_nickname,
                        "requested_value": nickname,
                    }
                    log(f"⚡ 进入资料阶段时昵称已是目标值（{current_nickname}），跳过昵称编辑")
                    if _profile_matches_applied_target(
                        initial_profile,
                        applied_nickname,
                        skip_nickname=skip_nickname,
                        skip_avatar=skip_avatar,
                    ):
                        result["final_profile"] = dict(initial_profile)
                        result["persisted_profile"] = dict(initial_profile)
                        result["success"] = True
                        result["nickname_applied"] = applied_nickname
                        result["profile_fast_path"] = "already_ready_on_entry"
                        log("⚡ 进入资料阶段时昵称/头像已满足验收，直接按资料成功收口")
                        return result
            except Exception as exc:
                result["profile_precheck"] = {
                    "success": False,
                    "error": str(exc),
                }
                initial_profile = {"status": "skipped", "reason": "precheck_failed"}
                log(f"⚠️ 资料预检未取到完整主页，继续按固定流程修改: {exc}")
            result["initial_profile"] = initial_profile
            remote_path = ""

            if not skip_nickname and not nickname_already_set:
                nickname_attempt_errors: list[str] = []
                for nickname_candidate in nickname_candidates:
                    try:
                        if nickname_candidate != nickname:
                            log(f"⚠️ 昵称格式 fallback: {nickname} -> {nickname_candidate}")
                        change_nickname(d, nickname_candidate)
                        applied_nickname = nickname_candidate
                        break
                    except Exception as exc:
                        error_text = str(exc)
                        nickname_attempt_errors.append(error_text)
                        if _is_retryable_profile_update_error(exc):
                            try:
                                current_profile = _collect_current_profile_if_ready(d)
                            except Exception:
                                current_profile = {}
                            if _profile_matches_applied_target(
                                current_profile,
                                nickname_candidate,
                                skip_nickname=skip_nickname,
                                skip_avatar=True,
                            ):
                                applied_nickname = nickname_candidate
                                result["final_profile"] = dict(current_profile)
                                result["persisted_profile"] = dict(current_profile)
                                result["nickname_save_warning"] = error_text
                                log("✅ 昵称已在当前个人主页生效，忽略保存后页面回跳误判")
                                break
                        if "未找到名字入口" in error_text:
                            log("⚠️ 未找到名字入口，先回到资料页重试一次")
                            try:
                                d.press("back")
                                time.sleep(1.0)
                            except Exception:
                                pass
                            if not open_edit_profile(d):
                                raise
                        if len(nickname_candidates) > 1 and _is_retryable_profile_update_error(exc):
                            continue
                        raise
                ban_texts = account_ban_prompt_texts(d)
                if ban_texts:
                    result["account_banned"] = True
                    result["account_ban_prompt_texts"] = ban_texts
                    raise RuntimeError("账号封禁：页面明确提示封禁/违规限制，需要重新完整流程")
                if security_protection_prompt_visible(d):
                    raise RuntimeError("账号风控：安全保护已启动，需要验证/重新完整流程")
                result["step_results"]["nickname"] = {
                    "success": True,
                    "skipped": False,
                    "current_value": "",
                    "target_value": applied_nickname,
                    "requested_value": nickname,
                }
                if applied_nickname != nickname:
                    result["nickname_applied"] = applied_nickname
                log("✅ 昵称修改成功")

            if not skip_avatar:
                remote_path = push_avatar_to_album(d, avatar_path, remote_album_dir)
                log(f"头像已上传到: {remote_path}")
                result["remote_avatar_path"] = remote_path
                last_avatar_error: Optional[Exception] = None
                for attempt in range(1, max(int(avatar_retry_attempts), 1) + 1):
                    try:
                        set_avatar_from_first_album_image(d)
                        _close_avatar_share_prompt_if_present(d, result, f"avatar_attempt_{attempt}")
                        ban_texts = account_ban_prompt_texts(d)
                        if ban_texts:
                            result["account_banned"] = True
                            result["account_ban_prompt_texts"] = ban_texts
                            raise RuntimeError("账号封禁：页面明确提示封禁/违规限制，需要重新完整流程")
                        if security_protection_prompt_visible(d):
                            raise RuntimeError("账号风控：安全保护已启动，需要验证/重新完整流程")
                        result["step_results"]["avatar"] = {
                            "success": True,
                            "skipped": False,
                            "attempt": attempt,
                            "remote_avatar_path": remote_path,
                        }
                        log("✅ 头像修改成功")
                        break
                    except Exception as exc:
                        last_avatar_error = exc
                        log(f"⚠️ 头像修改失败（{attempt}/{max(int(avatar_retry_attempts), 1)}）: {exc}")
                        if attempt >= max(int(avatar_retry_attempts), 1):
                            raise
                        start_xiaohongshu(d, force_restart=False)
                        time.sleep(2.0)
                if "avatar" not in result["step_results"] and last_avatar_error is not None:
                    raise last_avatar_error

            _close_avatar_share_prompt_if_present(d, result, "before_leave_edit_profile")
            for _ in range(2):
                try:
                    xml_text = d.dump_hierarchy()
                except Exception:
                    xml_text = ""
                if not is_edit_profile_xml(xml_text):
                    break
                try:
                    d.press("back")
                except Exception:
                    break
                time.sleep(1.0)

            _close_avatar_share_prompt_if_present(d, result, "before_final_profile_check")
            final_profile = extract_profile_summary(d)
            result["final_profile"] = final_profile
            log(f"资料页校验: {final_profile}")

            def _profile_matches_target(profile: dict[str, Any]) -> bool:
                return _profile_matches_applied_target(
                    profile,
                    applied_nickname,
                    skip_nickname=skip_nickname,
                    skip_avatar=skip_avatar,
                )

            def relaunch_and_collect() -> dict[str, Any]:
                last_error: Optional[Exception] = None
                for attempt in range(1, 4):
                    log(f"🔄 开始重启后校验（{attempt}/3）")
                    try:
                        d.app_stop("com.xingin.xhs")
                    except Exception:
                        try:
                            d.shell("am force-stop com.xingin.xhs")
                        except Exception:
                            pass
                    time.sleep(2.5)
                    started = start_xiaohongshu(d, force_restart=True)
                    if not started:
                        last_error = RuntimeError("小红书未成功拉起")
                        log(f"⚠️ 重启后未成功拉起小红书（{attempt}/3）")
                        time.sleep(2.0)
                        continue
                    time.sleep(3.0)
                    _close_avatar_share_prompt_if_present(d, result, f"relaunch_check_{attempt}")
                    try:
                        return extract_profile_summary(d)
                    except Exception as exc:
                        last_error = exc
                        log(f"⚠️ 重启后资料校验失败（{attempt}/3）: {exc}")
                        time.sleep(2.0)
                if last_error is not None:
                    raise last_error
                raise RuntimeError("重启后资料校验失败")

            if _profile_matches_target(final_profile):
                persisted_profile = dict(final_profile)
                result["persisted_profile_warning"] = "fast_path_skip_relaunch"
                log("⚡ 当前资料页已满足验收条件，跳过重启后深度校验以提升效率")
            else:
                try:
                    persisted_profile = relaunch_and_collect()
                except Exception as exc:
                    if _profile_matches_target(final_profile):
                        log(f"⚠️ 重启后未能再次进入个人主页，沿用当前资料页验收结果: {exc}")
                        persisted_profile = dict(final_profile)
                        result["persisted_profile_warning"] = str(exc)
                    else:
                        raise
            result["persisted_profile"] = persisted_profile
            log(f"重启后校验: {persisted_profile}")

            if not skip_nickname and str(persisted_profile.get("nickname") or "").strip() != str(applied_nickname).strip():
                log("⚠️ 重启后昵称未生效，尝试再次保存昵称")
                start_xiaohongshu(d, force_restart=False)
                time.sleep(1.5)
                change_nickname(d, applied_nickname)
                _close_avatar_share_prompt_if_present(d, result, "nickname_retry_after_save")
                for _ in range(2):
                    try:
                        xml_text = d.dump_hierarchy()
                    except Exception:
                        xml_text = ""
                    if not is_edit_profile_xml(xml_text):
                        break
                    try:
                        d.press("back")
                    except Exception:
                        break
                    time.sleep(1.0)
                persisted_profile = relaunch_and_collect()
                result["persisted_profile"] = persisted_profile
                log(f"二次重启后校验: {persisted_profile}")
                nickname_step = dict(result["step_results"].get("nickname") or {})
                nickname_step["retried_after_relaunch"] = True
                result["step_results"]["nickname"] = nickname_step
                if str(persisted_profile.get("nickname") or "").strip() != str(applied_nickname).strip():
                    raise RuntimeError(
                        f"昵称持久化失败，预期={applied_nickname} 实际={str(persisted_profile.get('nickname') or '').strip()}"
                    )

            screenshot_path = PROJECT_ROOT / "tmp" / f"profile_update_{adb_port}_{int(time.time())}.png"
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                d.screenshot(str(screenshot_path))
                log(f"截图已保存: {screenshot_path}")
                result["screenshot_path"] = str(screenshot_path)
            except Exception as exc:
                log(f"截图失败: {exc}")
                result["screenshot_error"] = str(exc)

            result["success"] = True
            return result
        except Exception as exc:
            error_text = str(exc)
            result["error"] = error_text
            if "账号封禁" in error_text:
                result["account_banned"] = True
                result["error_type"] = "account_banned_prompt"
            elif "账号风控" in error_text or "安全保护已启动" in error_text:
                result["account_risk_prompt"] = True
                result["error_type"] = "account_risk_prompt"
            elif "昵称未生效" in error_text or "昵称持久化失败" in error_text or "保存后未返回资料页" in error_text:
                result["profile_write_blocked"] = True
                result["error_type"] = "profile_write_blocked"
            try:
                _capture_failure_artifacts(d, adb_port, result)
            except Exception:
                pass
            last_result = result
            if flow_attempt < max_flow_attempts and _is_retryable_profile_update_error(exc):
                log(f"⚠️ 资料更新全流程失败（{flow_attempt}/{max_flow_attempts}）: {exc}，等待 3 秒后重连重试")
                time.sleep(3.0)
                continue
            return result

    return last_result


def main() -> None:
    args = parse_args()

    if args.skip_avatar and args.skip_nickname:
        raise SystemExit("不能同时 --skip-avatar 和 --skip-nickname")

    avatar_path = Path(args.avatar).expanduser().resolve() if str(args.avatar or "").strip() else Path("")

    try:
        cloud_ip, adb_port, slot_meta = resolve_device(args)
        if slot_meta:
            log(f"已解析坑位 {args.slot}: {slot_meta}")

        outcome = run(
            cloud_ip=cloud_ip,
            adb_port=adb_port,
            nickname=args.nickname,
            avatar_path=avatar_path,
            remote_album_dir=args.remote_album_dir,
            skip_avatar=args.skip_avatar,
            skip_nickname=args.skip_nickname,
            avatar_artifact_path=str(args.avatar_artifact_path or "").strip(),
            avatar_retry_attempts=max(1, int(args.avatar_retry_attempts or 2)),
            full_retry_attempts=max(1, int(args.full_retry_attempts or 1)),
        )
        if not outcome.get("success"):
            log(json.dumps(outcome, ensure_ascii=False, indent=2))
            emit_result(outcome)
            raise SystemExit(1)
        log(json.dumps(outcome, ensure_ascii=False, indent=2))
        emit_result(outcome)
    except Exception as exc:
        failure = {
            "success": False,
            "error": str(exc),
        }
        log(f"❌ 执行失败: {exc}")
        emit_result(failure)
        traceback.print_exc()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
