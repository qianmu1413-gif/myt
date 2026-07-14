#!/usr/bin/env python3
"""
三星设备防风控环境配置脚本 - v3版本（完整版）
================================================

功能：
1. 自动检测云机Android版本并匹配合适机型
2. 配置三星真实设备指纹
3. 添加随机通讯录（20-50个联系人）
4. 添加随机通话记录（30-100条）
5. 模拟已安装应用列表
6. 隐藏模拟器特征
7. 配置小红书权限

使用方法：
    python3 setup_samsung_antiban.py <云机IP> <ADB端口>

示例：
    python3 setup_samsung_antiban.py 192.168.30.2 30002
"""

import sys
import os
import time
import json
import re
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

from app.services.moyunteng_api import MoyuntengAPIClient
from app.services.samsung_device_generator import (
    generate_samsung_device_info,
    print_device_info,
    generate_random_contacts,
    generate_random_call_logs,
    apply_contacts_and_calls,
    clear_app_data
)
from loguru import logger

# ==================== 防风控配置 ====================
ANTIBAN_CONFIG = {
    # 需要隐藏的应用（模拟器特征）
    "hide_apps": [
        "com.android.development",
        "com.android.development_settings",
        "com.android.emulator",
        "com.bluestacks",
        "com.bignox.app",
        "com.microvirt.launcher",
        "com.mumu.launcher",
        "com.vphone.launcher",
        "de.robv.android.xposed.installer",
        "com.topjohnwu.magisk",
        "com.android.nfc_extras",
    ],

    # 小红书包名
    "xiaohongshu_package": "com.xingin.xhs",

    # 需要伪装的系统应用
    "disguise_apps": [
        {
            "pkg": "com.android.vending",
            "label": "Google Play Store",
            "versionCode": "83441510",
            "versionName": "34.4.15-21",
            "flags": 0
        },
        {
            "pkg": "com.samsung.android.app.galaxyfinder",
            "label": "Finder",
            "versionCode": "140500000",
            "versionName": "14.5.00.0",
            "flags": 0
        }
    ],

    # 常见已安装应用（模拟真实设备）
    "common_apps": [
        "com.tencent.mm",  # 微信
        "com.tencent.mobileqq",  # QQ
        "com.taobao.taobao",  # 淘宝
        "com.jingdong.app.mall",  # 京东
        "com.sina.weibo",  # 微博
        "com.tencent.qqlive",  # 腾讯视频
        "com.ss.android.ugc.aweme",  # 抖音
        "com.smile.gifmaker",  # 快手
        "com.alibaba.android.rimet",  # 钉钉
        "com.tencent.wework",  # 企业微信
        "com.autonavi.minimap",  # 高德地图
        "com.baidu.BaiduMap",  # 百度地图
        "com.eg.android.AlipayGphone",  # 支付宝
        "com.netease.cloudmusic",  # 网易云音乐
        "com.tencent.qqmusic",  # QQ音乐
        "tv.danmaku.bili",  # 哔哩哔哩
        "com.xunmeng.pinduoduo",  # 拼多多
        "com.sankuai.meituan",  # 美团
        "com.sdu.didi.psnger",  # 滴滴出行
    ]
}


def detect_android_version(api: MoyuntengAPIClient) -> str:
    """
    检测云机实际的Android版本

    Returns:
        Android版本号（如 "14", "13", "12"）
    """
    try:
        logger.info("检测云机Android版本...")
        result = api.execute_adb_command("getprop ro.build.version.release")

        if result.get("code") == 200:
            version_str = result.get("ret", "").strip()
            # 提取主版本号
            match = re.match(r'(\d+)', version_str)
            if match:
                version = match.group(1)
                logger.success(f"✓ 检测到Android版本: {version}")
                return version

        logger.warning("无法检测Android版本，使用默认版本14")
        return "14"

    except Exception as e:
        logger.warning(f"检测Android版本失败: {e}，使用默认版本14")
        return "14"


def select_matching_model(android_version: str) -> dict:
    """
    根据Android版本选择合适的三星机型

    Args:
        android_version: Android版本号

    Returns:
        机型配置字典，用于传递给generate_samsung_device_info
    """
    version_int = int(android_version)

    if version_int >= 15:
        logger.info("匹配机型: 三星S25系列（Android 15）")
        return {"prefer_flagship": True, "android_version": "15"}
    elif version_int == 14:
        logger.info("匹配机型: 三星S24系列（Android 14）")
        return {"prefer_flagship": True, "android_version": "14"}
    elif version_int == 13:
        logger.info("匹配机型: 三星S23系列（Android 13）")
        return {"prefer_flagship": True, "android_version": "13"}
    else:
        logger.warning(f"Android {version_int}版本较旧，使用S24系列（Android 14）")
        return {"prefer_flagship": True, "android_version": "14"}


def apply_device_fingerprint(api: MoyuntengAPIClient, device_info: dict) -> bool:
    """应用设备指纹信息"""
    try:
        logger.info("=" * 60)
        logger.info("步骤1: 应用三星设备指纹")
        logger.info("=" * 60)

        # 1. 更新指纹信息
        logger.info("1.1 更新IMEI/IMSI/ICCID等指纹...")
        result = api.update_fingerprint(device_info["fingerprint"])
        if result.get("code") != 200:
            logger.error(f"失败: {result}")
            return False
        logger.success("✓ 指纹信息已更新")

        # 2. 更新设备属性
        logger.info("1.2 更新设备属性（机型/品牌/版本）...")
        device_props_api = []
        for idx, prop in enumerate(device_info["device_props"]):
            device_props_api.append({
                "id": idx,
                "name": "PropRw",
                "description": prop["description"],
                "value": prop["value"]
            })

        result = api.update_device_info(device_props_api)
        if result.get("code") != 200:
            logger.error(f"失败: {result}")
            return False
        logger.success("✓ 设备属性已更新")

        # 3. 设置语言和国家
        logger.info("1.3 设置语言和国家...")
        result = api.set_language_and_country("zh", "CN")
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 语言设置完成")

        # 4. 设置GPS位置
        logger.info("1.4 设置GPS位置...")
        result = api.set_location(
            device_info["fingerprint"]["lat"],
            device_info["fingerprint"]["lon"]
        )
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ GPS位置已设置")

        # 5. 更新Google信息
        logger.info("1.5 更新Google信息...")
        result = api.update_google_info()
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ Google信息已更新")

        return True

    except Exception as e:
        logger.error(f"应用设备指纹失败: {e}")
        import traceback
        traceback.print_exc()
        return False


def hide_emulator_features(api: MoyuntengAPIClient) -> bool:
    """隐藏模拟器特征"""
    try:
        logger.info("=" * 60)
        logger.info("步骤2: 隐藏模拟器特征")
        logger.info("=" * 60)

        # 隐藏模拟器相关应用
        logger.info("2.1 隐藏模拟器应用...")
        result = api.hide_apps(ANTIBAN_CONFIG["hide_apps"])
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success(f"✓ 已隐藏 {len(ANTIBAN_CONFIG['hide_apps'])} 个应用")

        # 伪装系统应用
        logger.info("2.2 伪装系统应用...")
        result = api.disguise_app(ANTIBAN_CONFIG["disguise_apps"])
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 系统应用已伪装")

        return True

    except Exception as e:
        logger.error(f"隐藏模拟器特征失败: {e}")
        return False


def configure_xiaohongshu_permissions(api: MoyuntengAPIClient) -> bool:
    """配置小红书应用权限"""
    try:
        logger.info("=" * 60)
        logger.info("步骤3: 配置小红书权限")
        logger.info("=" * 60)

        package = ANTIBAN_CONFIG["xiaohongshu_package"]

        # 1. 设置应用权限
        logger.info("3.1 设置应用权限...")
        result = api.set_app_permission(package)
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 应用权限已配置")

        # 2. 禁用Root权限（防检测）
        logger.info("3.2 禁用Root权限...")
        result = api.set_app_root_permission(package, root=False)
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ Root权限已禁用")

        # 3. 设置分辨率感知（防检测）
        logger.info("3.3 设置分辨率感知...")
        result = api.set_resolution_filter(package, enable=True)
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 分辨率感知已启用")

        return True

    except Exception as e:
        logger.error(f"配置小红书权限失败: {e}")
        return False


def add_contacts_and_calls(api: MoyuntengAPIClient) -> bool:
    """
    添加随机通讯录和通话记录

    Returns:
        是否成功
    """
    try:
        logger.info("=" * 60)
        logger.info("步骤4: 添加通讯录和通话记录")
        logger.info("=" * 60)

        # 生成随机联系人（20-50个）
        logger.info("4.1 生成随机联系人...")
        contacts = generate_random_contacts()
        logger.success(f"✓ 生成 {len(contacts)} 个联系人")

        # 生成随机通话记录（30-100条）
        logger.info("4.2 生成随机通话记录...")
        call_logs = generate_random_call_logs(contacts)
        logger.success(f"✓ 生成 {len(call_logs)} 条通话记录")

        # 应用到云机
        logger.info("4.3 应用到云机...")
        success = apply_contacts_and_calls(api, contacts, call_logs, verbose=False)

        if success:
            logger.success("✓ 通讯录和通话记录添加完成")
        else:
            logger.warning("⚠️ 部分通讯录/通话记录添加失败")

        return success

    except Exception as e:
        logger.error(f"添加通讯录和通话记录失败: {e}")
        import traceback
        traceback.print_exc()
        return False


def simulate_installed_apps(api: MoyuntengAPIClient) -> bool:
    """
    模拟已安装应用（通过添加短信记录模拟应用通知）

    Returns:
        是否成功
    """
    try:
        logger.info("=" * 60)
        logger.info("步骤5: 模拟常见应用使用痕迹")
        logger.info("=" * 60)

        # 添加一些应用通知短信（模拟真实使用）
        app_sms = [
            {"address": "10086", "body": "【中国移动】您的话费余额为58.32元，流量剩余3.2GB。"},
            {"address": "95555", "body": "【招商银行】您尾号1234的储蓄卡收入1000.00元，余额5234.56元。"},
            {"address": "taobao", "body": "【淘宝】您的订单已发货，预计明天送达，请注意查收。"},
            {"address": "jd", "body": "【京东】您购买的商品已签收，如有问题请联系客服。"},
            {"address": "meituan", "body": "【美团】您的外卖订单已送达，祝您用餐愉快！"},
        ]

        logger.info(f"5.1 添加 {len(app_sms)} 条应用通知短信...")
        success_count = 0
        for sms in app_sms:
            try:
                result = api.send_sms(sms["address"], sms["body"])
                if result.get("code") == 200:
                    success_count += 1
            except:
                pass

        logger.success(f"✓ 成功添加 {success_count}/{len(app_sms)} 条应用通知")

        return True

    except Exception as e:
        logger.error(f"模拟应用使用痕迹失败: {e}")
        return False


def verify_environment(api: MoyuntengAPIClient, device_info: dict) -> bool:
    """验证环境配置"""
    try:
        logger.info("=" * 60)
        logger.info("步骤6: 验证环境配置")
        logger.info("=" * 60)

        # 1. 备份当前设备信息
        logger.info("6.1 读取当前设备信息...")
        result = api.backup_device_info()
        if result.get("code") != 200:
            logger.warning("无法读取设备信息")
        else:
            logger.success("✓ 设备信息读取成功")

        # 2. 检查UIAutomator2状态
        logger.info("6.2 检查UIAutomator2状态...")
        status = api.check_uiautomator2_status()
        if status.get("installed"):
            logger.success(f"✓ UIAutomator2已安装 (Agent: {status.get('agent_alive')})")
        else:
            logger.warning("⚠️ UIAutomator2未安装，注册脚本可能无法运行")
            logger.info("提示: 运行 xiaohongshu_register.py 时会自动安装")

        return True

    except Exception as e:
        logger.error(f"验证环境失败: {e}")
        return False


def save_device_config(cloud_ip: str, adb_port: int, device_info: dict):
    """保存设备配置到文件"""
    try:
        config_file = f"device_config_samsung_{cloud_ip.replace('.', '_')}_{adb_port}.json"

        config_data = {
            "cloud_machine": {
                "ip": cloud_ip,
                "port": adb_port,
                "device": f"{cloud_ip}:{adb_port}"
            },
            "device_info": device_info,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "summary": device_info["summary"]
        }

        with open(config_file, 'w', encoding='utf-8') as f:
            json.dump(config_data, f, ensure_ascii=False, indent=2)

        logger.success(f"✓ 配置已保存到: {config_file}")

    except Exception as e:
        logger.error(f"保存配置失败: {e}")


def main():
    """主函数"""
    # 解析命令行参数
    if len(sys.argv) < 3:
        print("使用方法:")
        print("  python3 setup_samsung_antiban.py <云机IP> <ADB端口>")
        print("")
        print("示例:")
        print("  python3 setup_samsung_antiban.py 192.168.30.2 30002")
        print("  python3 setup_samsung_antiban.py 192.168.2.125 30200")
        sys.exit(1)

    cloud_ip = sys.argv[1]
    adb_port = int(sys.argv[2])

    logger.info("=" * 60)
    logger.info("🚀 三星设备防风控环境配置 - v3版本（完整版）")
    logger.info("=" * 60)
    logger.info(f"云机: {cloud_ip}:{adb_port}")
    logger.info("=" * 60)

    # 创建API客户端
    api = MoyuntengAPIClient(ip=cloud_ip, port=adb_port)

    try:
        # 步骤0: 检测Android版本并选择匹配机型
        logger.info("\n📱 检测云机环境...")
        android_version = detect_android_version(api)
        model_config = select_matching_model(android_version)

        # 生成三星设备信息（根据检测到的Android版本）
        logger.info("\n📱 生成三星设备信息...")
        device_info = generate_samsung_device_info(
            prefer_flagship=model_config["prefer_flagship"]
        )

        # 如果需要，调整Android版本以匹配云机
        if device_info["device_model"]["android_version"] != android_version:
            logger.info(f"调整设备Android版本: {device_info['device_model']['android_version']} -> {android_version}")
            device_info["device_model"]["android_version"] = android_version
            # 更新相关属性
            for prop in device_info["device_props"]:
                if prop["description"] == "ro.build.version.release":
                    prop["value"] = android_version

        print_device_info(device_info)

        # 执行配置步骤
        success = True

        # 步骤1: 清除小红书数据（清除旧登录状态）
        logger.info("\n🗑️  清除小红书数据...")
        clear_app_data(api, ANTIBAN_CONFIG["xiaohongshu_package"], verbose=False)
        time.sleep(2)

        # 步骤2: 应用设备指纹
        if not apply_device_fingerprint(api, device_info):
            logger.error("❌ 设备指纹配置失败")
            success = False
        time.sleep(2)

        # 步骤3: 隐藏模拟器特征
        if not hide_emulator_features(api):
            logger.warning("⚠️ 模拟器特征隐藏部分失败")
        time.sleep(2)

        # 步骤4: 配置小红书权限
        if not configure_xiaohongshu_permissions(api):
            logger.warning("⚠️ 小红书权限配置部分失败")
        time.sleep(2)

        # 步骤5: 添加通讯录和通话记录
        if not add_contacts_and_calls(api):
            logger.warning("⚠️ 通讯录和通话记录添加部分失败")
        time.sleep(2)

        # 步骤6: 模拟应用使用痕迹
        if not simulate_installed_apps(api):
            logger.warning("⚠️ 应用使用痕迹模拟部分失败")
        time.sleep(2)

        # 步骤7: 验证环境
        verify_environment(api, device_info)

        # 保存配置
        save_device_config(cloud_ip, adb_port, device_info)

        # 输出结果
        if success:
            logger.info("\n" + "=" * 60)
            logger.success("🎉 三星环境配置完成！")
            logger.info("=" * 60)
            logger.info("设备信息:")
            logger.info(f"  机型: {device_info['summary']['机型']}")
            logger.info(f"  Android版本: {device_info['device_model']['android_version']}")
            logger.info(f"  IMEI: {device_info['summary']['IMEI']}")
            logger.info(f"  运营商: {device_info['summary']['运营商']}")
            logger.info(f"  城市: {device_info['summary']['城市']}")
            logger.info("")
            logger.info("已配置:")
            logger.info("  ✓ 设备指纹（IMEI/IMSI/序列号等）")
            logger.info("  ✓ 隐藏模拟器特征")
            logger.info("  ✓ 通讯录和通话记录")
            logger.info("  ✓ 应用使用痕迹")
            logger.info("")
            logger.info("下一步操作:")
            logger.info(f"  1. 等待5-10分钟让环境稳定")
            logger.info(f"  2. 连接设备: adb connect {cloud_ip}:{adb_port}")
            logger.info(f"  3. 运行注册: python3 xiaohongshu_register_samsung.py {cloud_ip} {adb_port}")
            logger.info("=" * 60)
        else:
            logger.error("\n❌ 配置过程中出现错误，请检查日志")

    except Exception as e:
        logger.error(f"❌ 配置失败: {e}")
        import traceback
        traceback.print_exc()

    finally:
        api.close()


if __name__ == "__main__":
    # 检查是否有 --yes 或 -y 参数
    auto_confirm = '--yes' in sys.argv or '-y' in sys.argv

    logger.info("\n⚠️  注意事项:")
    logger.info("1. 确保云机已启动并可访问")
    logger.info("2. 确保小红书APP已安装")
    logger.info("3. 脚本会自动检测Android版本并匹配合适机型")
    logger.info("4. 会自动添加通讯录、通话记录和应用使用痕迹")
    logger.info("5. 配置完成后建议等待5-10分钟再进行注册操作")
    logger.info("")

    if not auto_confirm:
        response = input("是否继续配置? (y/n): ")
        if response.lower() != 'y':
            logger.info("已取消")
            sys.exit(0)
    else:
        logger.info("自动确认模式，开始配置...")

    main()
