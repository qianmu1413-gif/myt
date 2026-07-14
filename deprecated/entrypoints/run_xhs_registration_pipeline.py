#!/usr/bin/env python3
"""
复用已验证的小红书注册流水线。

支持两种模式：
1. 直接对现有已纳管设备执行注册（默认会在原云机上做设备侧一键新机）
2. 如明确需要，再先新建/复制/导入云机后执行注册
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.database import AsyncSessionLocal  # noqa: E402
from app.services.device_manager import DeviceManager  # noqa: E402
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402


def default_jshook_command() -> str:
    shell_candidate = ROOT_DIR / "jshook"
    if shell_candidate.exists():
        return str(shell_candidate)
    py_candidate = ROOT_DIR / "jshook.py"
    if py_candidate.exists():
        return f"{sys.executable} {py_candidate}"
    return ""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="小红书注册流水线（实时监控版）")

    parser.add_argument("--fresh-cloud", action="store_true", help="先准备 fresh cloud（新建云机/导入/复制）再注册")
    parser.add_argument("--device-id", type=int, default=None, help="直接使用后台 devices 表里的设备 ID")
    parser.add_argument("--device-ip", default=None, help="直接指定设备主机 IP")
    parser.add_argument("--api-port", type=int, default=None, help="直接指定设备 API 端口")
    parser.add_argument("--adb-port", type=int, default=None, help="直接指定设备 ADB 端口")
    parser.add_argument("--device-name", default=None, help="直接指定设备名称")
    parser.add_argument("--api-version", default="v3", choices=["v2", "v3"], help="设备 API 版本")

    parser.add_argument("--template-cloud-name", default=None, help="母本云机名称，默认优先使用已验证成功的小红书母本")
    parser.add_argument("--template-backup-file", default=None, help="固定完整备份文件路径")
    parser.add_argument("--fresh-cloud-mode", default="create", choices=["create", "copy", "import"], help="fresh cloud 创建方式")
    parser.add_argument("--target-index", type=int, default=None, help="新云机坑位")
    parser.add_argument("--cloud-name", default=None, help="新云机固定名称")
    parser.add_argument("--cloud-name-prefix", default="xhs-reg", help="新云机命名前缀")
    parser.add_argument("--index-scan-start", type=int, default=1, help="自动找空坑位的起始编号")
    parser.add_argument("--index-scan-end", type=int, default=4, help="自动找空坑位的结束编号")
    parser.add_argument("--local-model", default=None, help="导入后强制切换的本地机型，如 SM-S9260_v9")
    parser.add_argument("--fresh-create-image", default=None, help="新建云机时使用的镜像名")
    parser.add_argument("--fresh-create-dns", default=None, help="新建云机时使用的 DNS")
    parser.add_argument("--xhs-install-apk-path", default=None, help="如小红书安装层未就绪，可使用该本地 APK 自动补装")

    parser.add_argument("--registration-script", default="optimized", help="正式注册固定使用 optimized；传其他值也会自动收口到 optimized")
    parser.add_argument("--sms-provider", default=None, choices=["grizzly_sms", "fivesim"], help="接码平台")
    parser.add_argument("--sms-country", default=None, help="接码国家，如 australia / england")
    parser.add_argument("--proxy-protocol", default="http", choices=["http", "https", "socks5"], help="快代理协议")
    parser.add_argument("--proxy-type", type=int, default=2, help="魔云腾代理类型参数")
    parser.add_argument("--proxy-endpoint", default=None, help="手动指定代理 endpoint，格式支持 host:port 或 http://user:pass@host:port")
    parser.add_argument("--proxy-username", default=None, help="手动代理用户名")
    parser.add_argument("--proxy-password", default=None, help="手动代理密码")
    parser.add_argument("--proxy-provider", default="benfuip", help="代理提供商，支持 benfuip / canghaiip")
    parser.add_argument("--proxy-target-country", action="append", default=None, help="代理目标国家，可重复传参")
    parser.add_argument("--proxy-target-region", action="append", default=None, help="代理目标省份/地区，可重复传参")
    parser.add_argument("--proxy-target-city", action="append", default=None, help="代理目标城市，可重复传参")
    parser.add_argument("--canghaiip-order-ids", default=None, help="沧海 order ids，逗号分隔，仅做配置透传")
    parser.add_argument("--skip-proxy", action="store_true", help="跳过注册前切换 IP")
    parser.add_argument("--max-proxy-switches", type=int, default=3, help="代理测速不达标时，最多再切换几次")
    parser.add_argument("--proxy-max-latency-seconds", type=float, default=3.5, help="代理首包最大延迟阈值（秒）")
    parser.add_argument("--proxy-min-download-kbps", type=float, default=12.0, help="代理最小下载速度阈值（KB/s）")
    parser.add_argument("--proxy-test-timeout-seconds", type=float, default=12.0, help="代理测速超时时间（秒）")
    parser.add_argument("--device-ready-timeout-seconds", type=int, default=180, help="等待新云机 API/ADB 就绪的超时时间（秒）")
    parser.add_argument("--device-ready-check-interval-seconds", type=float, default=5.0, help="轮询云机健康状态的间隔（秒）")
    parser.add_argument("--device-restart-attempts", type=int, default=None, help="云机未就绪时自动重启恢复次数，默认 fresh cloud 为 1 次")
    parser.add_argument("--skip-reset-app", action="store_true", help="跳过注册前清理小红书数据")
    parser.add_argument("--allow-reuse-registered-cloud", action="store_true", help="确认该云机已完成备份+清数据后，允许在原云机上继续注册新号")
    parser.add_argument("--skip-one-click-new-device", action="store_true", help="跳过原云机上的设备侧一键新机（默认开启）")
    parser.add_argument("--one-click-new-device-attempts", type=int, default=4, help="设备侧一键新机的最大重试次数")
    parser.add_argument("--one-click-new-device-failure-wait-seconds", type=int, default=12, help="设备侧一键新机失败后的等待秒数")
    parser.add_argument("--prepare-only", action="store_true", help="只准备云机，不执行真实注册")
    parser.add_argument("--interactive", action="store_true", help="允许脚本遇到图片验证码后等待人工处理")
    parser.add_argument("--sms-api-key", default=None, help="本次运行临时使用的接码 API Key")
    parser.add_argument("--grizzlysms-api-key", default=None, help="本次运行临时使用的接码 API Key")
    parser.add_argument("--captcha-solver", default=None, choices=["jshook", "manual", "openai", "hybrid"], help="验证码处理方式")
    parser.add_argument("--jshook-command", default=None, help="jshook 本地命令")
    parser.add_argument("--captcha-ai-url", default=None, help="验证码 AI 识别服务 URL（供 jshook 低置信度时兜底）")
    parser.add_argument("--captcha-ai-api-key", default=None, help="验证码 AI 识别服务 API Key")
    parser.add_argument("--captcha-ai-timeout-seconds", type=float, default=None, help="验证码 AI 识别服务超时秒数")
    parser.add_argument("--captcha-ai-prefer", action="store_true", help="验证码图片识别优先走 AI，失败再回退本地模板")
    parser.add_argument("--post-register-profile", action="store_true", help="注册成功后自动修改昵称和头像")
    parser.add_argument("--profile-nickname", default=None, help="注册后要设置的昵称")
    parser.add_argument("--profile-avatar", default=None, help="注册后要设置的头像本地路径")
    parser.add_argument("--profile-gender", default=None, help="自动生成人设时的性别，如 female")
    parser.add_argument("--profile-age-range", default=None, help="自动生成人设时的年龄段，如 25-28")
    parser.add_argument("--profile-keyword-text", default=None, help="自动生成人设时的关键词")
    parser.add_argument("--profile-remote-album-dir", default=None, help="头像上传到设备的相册目录")
    parser.add_argument("--profile-skip-avatar", action="store_true", help="注册后只改昵称，不改头像")
    parser.add_argument("--profile-skip-nickname", action="store_true", help="注册后只改头像，不改昵称")
    parser.add_argument("--profile-fail-pipeline", action="store_true", help="资料更新失败时让整个流水线返回失败")
    parser.add_argument("--post-register-nurture", action="store_true", help="注册成功后自动开始养号")
    parser.add_argument("--nurture-keyword", default=None, help="养号搜索关键词")
    parser.add_argument("--nurture-target-user", action="append", default=None, help="养号目标用户，可重复传参")
    parser.add_argument("--nurture-duration-minutes", type=float, default=20.0, help="养号总时长（分钟）")
    parser.add_argument("--nurture-target-notes-per-user", type=int, default=1, help="每轮每个目标用户处理的笔记数")
    parser.add_argument("--nurture-search-max-scrolls", type=int, default=18, help="每轮最大搜索滚动次数")
    parser.add_argument("--nurture-min-dwell-seconds", type=float, default=5.0, help="单笔记最短停留时长")
    parser.add_argument("--nurture-max-dwell-seconds", type=float, default=12.0, help="单笔记最长停留时长")
    parser.add_argument("--nurture-min-note-swipes", type=int, default=1, help="单笔记最少滑动次数")
    parser.add_argument("--nurture-max-note-swipes", type=int, default=4, help="单笔记最多滑动次数")
    parser.add_argument("--nurture-max-iterations", type=int, default=5, help="养号最大循环轮次")
    parser.add_argument("--nurture-iteration-gap-seconds", type=float, default=8.0, help="养号轮次间隔秒数")
    parser.add_argument("--nurture-max-consecutive-failures", type=int, default=0, help="养号连续失败上限")
    parser.add_argument("--nurture-no-like", action="store_true", help="养号时不点赞")
    parser.add_argument("--nurture-no-collect", action="store_true", help="养号时不收藏")
    parser.add_argument("--nurture-browse-only", action="store_true", help="随机养号模式：只浏览不点赞/收藏/评论")
    parser.add_argument("--nurture-browse-entry-mode", default="search", help="随机养号入口：search=搜索流，home_feed=主页信息流")
    parser.add_argument("--nurture-comment", action="append", default=None, help="养号评论文案，可重复传参")
    parser.add_argument("--nurture-max-comments", type=int, default=None, help="养号最多评论条数")
    parser.add_argument("--nurture-fail-pipeline", action="store_true", help="养号失败时让整个流水线返回失败")
    parser.add_argument("--post-register-publish", action="store_true", help="注册成功后自动发布笔记")
    parser.add_argument("--publish-title", default=None, help="自动发布标题")
    parser.add_argument("--publish-body", default=None, help="自动发布正文")
    parser.add_argument("--publish-topic", action="append", default=None, help="自动发布话题，可重复传参")
    parser.add_argument("--publish-image", action="append", default=None, help="自动发布配图，可重复传参")
    parser.add_argument("--publish-cover-image", default=None, help="自动发布封面图，会排在第一张")
    parser.add_argument("--publish-timeout-seconds", type=int, default=420, help="自动发布时间上限（秒）")
    parser.add_argument("--publish-remote-album-dir", default=None, help="自动发布上传到设备相册的目录")
    parser.add_argument("--publish-album-name", default=None, help="自动发布选择的相册名")
    parser.add_argument("--publish-fail-pipeline", action="store_true", help="自动发布失败时让整个流水线返回失败")
    parser.add_argument("--concurrent", type=int, default=1, help="预留参数，和批量服务配置保持一致")
    parser.add_argument("--retry-times", type=int, default=1, help="预留参数，和批量服务配置保持一致")
    parser.add_argument("--log-file", default=None, help="自定义 JSONL 日志路径")
    parser.add_argument("--disable-resume", action="store_true", help="禁用断点续跑 checkpoint")
    parser.add_argument("--checkpoint-key", default=None, help="自定义断点续跑 key")
    parser.add_argument("--checkpoint-dir", default=None, help="自定义 checkpoint 目录")

    antiban_group = parser.add_mutually_exclusive_group()
    antiban_group.add_argument("--run-antiban", action="store_true", help="强制执行完整三星环境初始化（会修改非小红书数据）")
    antiban_group.add_argument("--skip-antiban", action="store_true", help="强制只做小红书初始化，不执行完整三星环境初始化")

    return parser


def build_config(args: argparse.Namespace) -> dict:
    config = {
        "use_fresh_cloud": args.fresh_cloud or (not args.device_id and not args.device_ip),
        "template_cloud_name": args.template_cloud_name,
        "template_backup_file": args.template_backup_file,
        "fresh_cloud_mode": args.fresh_cloud_mode,
        "fresh_create_image": args.fresh_create_image,
        "fresh_create_dns": args.fresh_create_dns,
        "xhs_install_apk_path": args.xhs_install_apk_path,
        "target_index": args.target_index,
        "cloud_name": args.cloud_name,
        "cloud_name_prefix": args.cloud_name_prefix,
        "index_scan_start": args.index_scan_start,
        "index_scan_end": args.index_scan_end,
        "local_model": args.local_model,
        "registration_script": args.registration_script,
        "sms_provider": args.sms_provider,
        "sms_country": args.sms_country,
        "assign_proxy_before_register": not args.skip_proxy,
        "max_proxy_switches": args.max_proxy_switches,
        "proxy_max_latency_seconds": args.proxy_max_latency_seconds,
        "proxy_min_download_kbps": args.proxy_min_download_kbps,
        "proxy_test_timeout_seconds": args.proxy_test_timeout_seconds,
        "device_ready_timeout_seconds": args.device_ready_timeout_seconds,
        "device_ready_check_interval_seconds": args.device_ready_check_interval_seconds,
        "reset_app_before_register": not args.skip_reset_app,
        "allow_reuse_registered_cloud": args.allow_reuse_registered_cloud,
        "one_click_new_device_before_register": not args.skip_one_click_new_device,
        "one_click_new_device_attempts": args.one_click_new_device_attempts,
        "one_click_new_device_failure_wait_seconds": args.one_click_new_device_failure_wait_seconds,
        "prepare_only": args.prepare_only,
        "non_interactive": not args.interactive,
        "proxy_protocol": args.proxy_protocol,
        "proxy_type": args.proxy_type,
        "proxy_endpoint": args.proxy_endpoint,
        "proxy_username": args.proxy_username,
        "proxy_password": args.proxy_password,
        "proxy_provider": args.proxy_provider,
        "proxy_target_country": args.proxy_target_country,
        "proxy_target_region": args.proxy_target_region,
        "proxy_target_city": args.proxy_target_city,
        "concurrent": args.concurrent,
        "retry_times": args.retry_times,
        "resume_enabled": not args.disable_resume,
    }
    if args.checkpoint_key:
        config["checkpoint_key"] = args.checkpoint_key
    if args.checkpoint_dir:
        config["checkpoint_dir"] = args.checkpoint_dir
    if args.canghaiip_order_ids:
        config["canghaiip_order_ids"] = [
            int(part.strip()) for part in str(args.canghaiip_order_ids).split(",") if part.strip()
        ]
    if args.sms_api_key:
        config["sms_api_key"] = args.sms_api_key
    if args.device_restart_attempts is not None:
        config["device_restart_attempts"] = args.device_restart_attempts
    if args.grizzlysms_api_key:
        config["grizzlysms_api_key"] = args.grizzlysms_api_key
    if args.captcha_solver:
        config["captcha_solver"] = args.captcha_solver
    if args.jshook_command:
        config["jshook_command"] = args.jshook_command
    else:
        default_command = default_jshook_command()
        if default_command:
            config["jshook_command"] = default_command
    if args.captcha_ai_url:
        config["captcha_ai_url"] = args.captcha_ai_url
    if args.captcha_ai_api_key:
        config["captcha_ai_api_key"] = args.captcha_ai_api_key
    if args.captcha_ai_timeout_seconds is not None:
        config["captcha_ai_timeout_seconds"] = args.captcha_ai_timeout_seconds
    if args.captcha_ai_prefer or (args.captcha_ai_url and (args.captcha_solver or "jshook") != "manual"):
        config["captcha_ai_prefer"] = True
    profile_enabled = bool(
        args.post_register_profile
        or args.profile_nickname
        or args.profile_avatar
        or args.profile_gender
        or args.profile_age_range
        or args.profile_keyword_text
        or args.profile_skip_avatar
        or args.profile_skip_nickname
    )
    if profile_enabled:
        profile_config = {
            "enabled": True,
            "fail_pipeline_on_error": bool(args.profile_fail_pipeline),
            "skip_avatar": bool(args.profile_skip_avatar),
            "skip_nickname": bool(args.profile_skip_nickname),
        }
        if args.profile_nickname:
            profile_config["nickname"] = args.profile_nickname
        if args.profile_avatar:
            profile_config["avatar_path"] = args.profile_avatar
        if args.profile_gender:
            profile_config["gender"] = args.profile_gender
        if args.profile_age_range:
            profile_config["age_range"] = args.profile_age_range
        if args.profile_keyword_text:
            profile_config["keyword_text"] = args.profile_keyword_text
        if args.profile_remote_album_dir:
            profile_config["remote_album_dir"] = args.profile_remote_album_dir
        config["post_register_profile"] = profile_config
    nurture_enabled = bool(
        args.post_register_nurture
        or args.nurture_keyword
        or args.nurture_target_user
    )
    if nurture_enabled:
        nurture_config = {
            "enabled": True,
            "duration_minutes": max(float(args.nurture_duration_minutes or 20.0), 0.1),
            "target_notes_per_user": max(int(args.nurture_target_notes_per_user or 1), 1),
            "search_max_scrolls": max(int(args.nurture_search_max_scrolls or 18), 0),
            "min_dwell_seconds": max(float(args.nurture_min_dwell_seconds or 5.0), 1.0),
            "max_dwell_seconds": max(float(args.nurture_max_dwell_seconds or 12.0), max(float(args.nurture_min_dwell_seconds or 5.0), 1.0)),
            "min_note_swipes": max(int(args.nurture_min_note_swipes or 1), 0),
            "max_note_swipes": max(int(args.nurture_max_note_swipes or 4), max(int(args.nurture_min_note_swipes or 1), 0)),
            "max_iterations": max(int(args.nurture_max_iterations or 5), 1),
            "iteration_gap_seconds": max(float(args.nurture_iteration_gap_seconds or 8.0), 1.0),
            "max_consecutive_failures": max(int(args.nurture_max_consecutive_failures or 0), 0),
            "like": not bool(args.nurture_no_like),
            "collect": not bool(args.nurture_no_collect),
            "browse_only": bool(args.nurture_browse_only),
            "browse_entry_mode": str(args.nurture_browse_entry_mode or "search").strip() or "search",
            "fail_pipeline_on_error": bool(args.nurture_fail_pipeline),
        }
        if args.nurture_comment:
            nurture_config["comment_pool"] = list(dict.fromkeys([str(item).strip() for item in args.nurture_comment if str(item).strip()]))
        if args.nurture_max_comments is not None:
            nurture_config["max_comments"] = max(int(args.nurture_max_comments or 0), 0)
        if args.nurture_keyword:
            nurture_config["keyword"] = args.nurture_keyword
        if args.nurture_target_user:
            nurture_config["target_users"] = list(dict.fromkeys([str(item).strip() for item in args.nurture_target_user if str(item).strip()]))
        config["post_register_nurture"] = nurture_config
    publish_enabled = bool(
        args.post_register_publish
        or args.publish_title
        or args.publish_body
        or args.publish_topic
        or args.publish_image
        or args.publish_cover_image
    )
    if publish_enabled:
        publish_config = {
            "enabled": True,
            "timeout_seconds": max(int(args.publish_timeout_seconds or 420), 30),
            "fail_pipeline_on_error": bool(args.publish_fail_pipeline),
        }
        if args.publish_title:
            publish_config["title"] = args.publish_title
        if args.publish_body:
            publish_config["body"] = args.publish_body
        if args.publish_topic:
            publish_config["topics"] = list(args.publish_topic)
        if args.publish_image:
            publish_config["images"] = list(args.publish_image)
        if args.publish_cover_image:
            publish_config["cover_image"] = args.publish_cover_image
        if args.publish_remote_album_dir:
            publish_config["remote_album_dir"] = args.publish_remote_album_dir
        if args.publish_album_name:
            publish_config["album_name"] = args.publish_album_name
        config["post_register_publish"] = publish_config
    if args.log_file:
        config["log_file_path"] = args.log_file
    if args.run_antiban:
        config["run_antiban"] = True
    elif args.skip_antiban:
        config["run_antiban"] = False
    return config


async def print_event(event: dict) -> None:
    timestamp = datetime.now().strftime("%H:%M:%S")
    event_type = event.get("type")
    level = str(event.get("level") or "info").upper()
    message = str(event.get("message") or "").strip()

    if event_type == "stage":
        progress = int(event.get("progress") or 0)
        print(f"[{timestamp}] [STAGE {progress:>3}%] {message}", flush=True)
    elif event_type == "log":
        print(f"[{timestamp}] [{level:<7}] {message}", flush=True)


async def run_with_managed_device(args: argparse.Namespace, config: dict) -> dict:
    async with AsyncSessionLocal() as db:
        device = await DeviceManager.get_device(db, args.device_id)
        if not device:
            raise RuntimeError(f"未找到设备 ID: {args.device_id}")

        pipeline = XHSRegistrationPipeline(db=db, event_callback=print_event)
        return await pipeline.run(config=config, device=device)


async def run_with_direct_target(args: argparse.Namespace, config: dict) -> dict:
    direct_device = None
    if args.device_ip and args.api_port:
        direct_device = {
            "device_name": args.device_name or f"direct-{args.device_ip}-{args.api_port}",
            "ip_address": args.device_ip,
            "port": args.api_port,
            "adb_port": args.adb_port,
            "api_version": args.api_version,
            "v3_bridged_mode": args.api_version == "v3" and args.api_port == 9082,
        }

    pipeline = XHSRegistrationPipeline(event_callback=print_event)
    return await pipeline.run(config=config, device=direct_device)


async def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    config = build_config(args)

    if args.device_id and args.fresh_cloud:
        print("提示: 同时传了 --device-id 和 --fresh-cloud，本次会优先走 fresh cloud 流程。", flush=True)

    if not config["use_fresh_cloud"] and not args.device_id and not (args.device_ip and args.api_port):
        parser.error("现有设备模式下需要提供 --device-id 或 --device-ip + --api-port")

    if args.device_id and not config["use_fresh_cloud"]:
        result = await run_with_managed_device(args, config)
    else:
        result = await run_with_direct_target(args, config)

    print("\n=== 最终结果 ===", flush=True)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
