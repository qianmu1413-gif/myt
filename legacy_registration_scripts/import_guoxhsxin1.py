#!/usr/bin/env python3
"""
从 guoxhsxin1 导出并导入一台新云机，小红书数据深度清理，自动切换较新三星机型，分辨率继承母机。

使用方法:
    python3 import_guoxhsxin1.py [目标坑位] [目标名称]

示例:
    python3 import_guoxhsxin1.py 4 guoxhsxin2
    python3 import_guoxhsxin1.py            # 使用默认配置

步骤：
1. 导出 guoxhsxin1 并导入到指定坑位
2. 对新云机执行小红书深度数据清理
3. 自动切换到当前主机较新的三星机型
4. 启动云机
"""

import asyncio
import json
import os
import sys
import time

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from moyunteng_v3_cloud_manager import (  # noqa: E402
    format_resolution_profile,
    get_fixed_resolution_profile,
    import_clone_cloud,
)
from app.services.moyunteng_api import MoyuntengAPIClient  # noqa: E402
from app.services.samsung_device_generator import clear_app_data  # noqa: F401,E402
from loguru import logger  # noqa: E402


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")

# ==================== 默认配置 ====================
DEFAULT_SOURCE_NAME = "1774433113389_2_guoxhsxin1"  # 母机名称
DEFAULT_TARGET_NAME = "guoxhsxin2"  # 新云机名称
DEFAULT_TARGET_INDEX = 4  # 目标坑位
XHS_PACKAGE = "com.xingin.xhs"


def pretty_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def deep_clean_xhs(cloud_ip: str, adb_port: int) -> None:
    """
    小红书深度数据清理：
    1. pm clear（清除所有应用数据、缓存、账号）
    2. 删除小红书私有存储目录（sd卡残留文件）
    3. 强制停止应用
    """
    api = MoyuntengAPIClient(ip=cloud_ip, port=adb_port)
    try:
        logger.info("[深度清理] 强制停止小红书...")
        api.execute_adb_command(f"am force-stop {XHS_PACKAGE}")
        time.sleep(1)

        logger.info("[深度清理] pm clear 清除所有数据...")
        result = api.execute_adb_command(f"pm clear {XHS_PACKAGE}")
        ok = result.get("code") == 200 and "Success" in str(result.get("ret", ""))
        logger.info(f"  pm clear 结果: {'成功' if ok else '失败'} {result}")

        logger.info("[深度清理] 删除SD卡残留目录...")
        sd_paths = [
            f"/sdcard/Android/data/{XHS_PACKAGE}",
            f"/sdcard/Android/obb/{XHS_PACKAGE}",
            f"/sdcard/xhs",
            f"/sdcard/xiaohongshu",
        ]
        for path in sd_paths:
            r = api.execute_adb_command(f"rm -rf {path}")
            logger.info(f"  rm -rf {path}: {r.get('ret', '').strip() or 'ok'}")

        logger.info("[深度清理] 清除应用缓存目录（/data/data）...")
        r = api.execute_adb_command(
            f"run-as {XHS_PACKAGE} sh -c 'rm -rf /data/data/{XHS_PACKAGE}/cache/*'"
        )
        logger.info(f"  清除 cache: {r.get('ret', '').strip() or 'ok'}")

        logger.info("[深度清理] 完成")
    finally:
        api.close()


async def main() -> None:
    host_api_url = DEFAULT_HOST_API_URL

    # 支持命令行参数: python3 import_guoxhsxin1.py [坑位] [目标名称]
    args = sys.argv[1:]
    target_index = int(args[0]) if len(args) >= 1 else DEFAULT_TARGET_INDEX
    target_name = args[1] if len(args) >= 2 else DEFAULT_TARGET_NAME
    source_name = DEFAULT_SOURCE_NAME

    logger.info("=" * 60)
    logger.info(f"母机: {source_name}")
    logger.info(f"目标: {target_name}  坑位: {target_index}")
    logger.info("机型策略: 自动选择当前主机较新三星机型")
    logger.info(
        f"分辨率: 继承母机 / 固定策略 {format_resolution_profile(get_fixed_resolution_profile())}"
    )
    logger.info("=" * 60)

    # 1. 导出并导入云机（导入后自动切换三星机型并启动）
    logger.info("\n[1/3] 导出并导入云机...")
    result = await import_clone_cloud(
        host_api_url=host_api_url,
        source_name=source_name,
        index_num=target_index,
        count=1,
        target_name=target_name,
        auto_samsung=True,  # 自动选较新三星机型
        start_after_import=True,  # 导入后自动启动
        inherit_resolution=False,  # 母机为 exited，无分辨率元数据，直接用固定策略
        dobox_fps="24",
        dobox_width="1080",
        dobox_height="2340",
        dobox_dpi="450",
    )
    logger.info(pretty_json(result))

    new_clouds = result.get("new_clouds", [])
    if not new_clouds:
        logger.error("导入式克隆失败，未找到新云机")
        return

    cloud = new_clouds[0]
    cloud_ip = cloud.get("runtimeIp")
    adb_port = cloud.get("adbPort")
    model_used = result.get("selected_model", "未知")

    logger.info(f"\n新云机: {cloud.get('name')}")
    logger.info(f"  坑位: {target_index}")
    logger.info(f"  IP: {cloud_ip}  ADB端口: {adb_port}")
    logger.info(f"  机型: {model_used}")
    logger.info(f"  状态: {cloud.get('status')}")

    if not cloud_ip or not adb_port:
        logger.error("未获取到新云机 IP/ADB 端口，跳过深度清理")
        return

    # 2. 等待云机完全启动后再清理
    logger.info("\n[2/3] 等待云机就绪（15秒）...")
    time.sleep(15)

    # 3. 小红书深度数据清理
    logger.info("\n[3/3] 小红书深度数据清理...")
    try:
        deep_clean_xhs(cloud_ip, adb_port)
    except Exception as e:
        logger.warning(f"深度清理出现异常（不影响云机可用性）: {e}")

    logger.info("\n" + "=" * 60)
    logger.success("完成！")
    logger.info(f"  新云机名称 : {cloud.get('name')}")
    logger.info(f"  机型       : {model_used}")
    logger.info(f"  ADB地址    : {cloud_ip}:{adb_port}")
    logger.info("下一步: 运行 setup_samsung_antiban.py 配置设备指纹，再运行注册脚本")
    logger.info(f"  python3 setup_samsung_antiban.py {cloud_ip} {adb_port}")
    logger.info(f"  python3 xiaohongshu_register_samsung.py {cloud_ip} {adb_port}")
    logger.info("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
