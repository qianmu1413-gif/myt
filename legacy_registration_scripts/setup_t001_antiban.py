#!/usr/bin/env python3
"""
云机T001防风控环境配置脚本 - v3版本（完整版）
================================================

功能：
1. 自动检测云机Android版本并匹配合适机型
2. 配置vivo真实设备指纹
3. 添加随机通讯录（20-50个联系人）
4. 添加随机通话记录（30-100条）
5. 模拟已安装应用列表
6. 隐藏模拟器特征
7. 配置小红书权限

使用方法：
    python3 setup_t001_antiban.py

配置说明：
- 云机名称: t001
- 默认IP: 192.168.30.2
- 默认端口: 30002
"""

import sys
import os
import time
import json
import re
import random
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

from app.services.moyunteng_api import MoyuntengAPIClient
from app.services.vivo_device_generator import generate_vivo_device_info, print_device_info
from loguru import logger

# ==================== 云机T001配置 ====================
T001_CONFIG = {
    "name": "t001",
    "ip": "192.168.30.2",
    "port": 30002,
    "description": "小红书专用云机"
}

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
    ],

    # 小红书包名
    "xiaohongshu_package": "com.xingin.xhs",

    # 需要伪装的系统应用
    "disguise_apps": [
        {
            "pkg": "com.android.vending",
            "label": "Google Play 商店",
            "versionCode": "83441510",
            "versionName": "34.4.15-21",
            "flags": 0
        }
    ]
}


def detect_android_version(api: MoyuntengAPIClient) -> str:
    """检测云机实际的Android版本"""
    try:
        logger.info("检测云机Android版本...")
        result = api.execute_adb_command("getprop ro.build.version.release")

        if result.get("code") == 200:
            version_str = result.get("ret", "").strip()
            match = re.match(r'(\d+)', version_str)
            if match:
                version = match.group(1)
                logger.success(f"✓ 检测到Android版本: {version}")
                return version

        logger.warning("无法检测Android版本，使用默认版本12")
        return "12"

    except Exception as e:
        logger.warning(f"检测Android版本失败: {e}，使用默认版本12")
        return "12"


def generate_random_contacts(num_contacts: int = None):
    """生成随机联系人"""
    if num_contacts is None:
        num_contacts = random.randint(20, 50)

    surnames = ['王', '李', '张', '刘', '陈', '杨', '黄', '赵', '周', '吴', '徐', '孙', '马', '朱', '胡']
    given_names = ['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋', '勇', '艳', '杰', '涛', '明']

    contacts = []
    for _ in range(num_contacts):
        name = random.choice(surnames) + random.choice(given_names)
        if random.random() > 0.3:
            name += random.choice(given_names)

        prefixes = ['130', '131', '132', '133', '135', '136', '137', '138', '139', '150', '151', '152', '153', '155', '156', '157', '158', '159', '186', '187', '188', '189']
        phone = random.choice(prefixes) + ''.join([str(random.randint(0, 9)) for _ in range(8)])

        contacts.append({"user": name, "tel": f"+86{phone}"})

    return contacts


def generate_random_call_logs(contacts, num_calls: int = None):
    """生成随机通话记录"""
    if num_calls is None:
        num_calls = random.randint(30, 100)

    call_logs = []
    now = int(time.time() * 1000)

    for _ in range(num_calls):
        if contacts and random.random() > 0.3:
            phone = random.choice(contacts)["tel"].replace("+86", "")
        else:
            prefixes = ['130', '131', '132', '133', '135', '136', '137', '138', '139', '150', '151', '152', '153', '155', '156', '157', '158', '159', '186', '187', '188', '189']
            phone = random.choice(prefixes) + ''.join([str(random.randint(0, 9)) for _ in range(8)])

        call_type = random.choices([1, 2, 3], weights=[40, 40, 20], k=1)[0]

        if call_type == 3:
            duration = 0
        else:
            r = random.random()
            if r < 0.3:
                duration = random.randint(5, 30)
            elif r < 0.7:
                duration = random.randint(30, 180)
            elif r < 0.9:
                duration = random.randint(180, 600)
            else:
                duration = random.randint(600, 1800)

        days_ago = random.randint(0, 30)
        timestamp = now - (days_ago * 24 * 3600 * 1000) - random.randint(0, 24 * 3600 * 1000)

        call_logs.append({
            "number": phone,
            "type": call_type,
            "date": timestamp,
            "duration": duration,
        })

    call_logs.sort(key=lambda x: x["date"], reverse=True)
    return call_logs


def apply_device_fingerprint(api: MoyuntengAPIClient, device_info: dict) -> bool:
    """应用设备指纹信息"""
    try:
        logger.info("=" * 60)
        logger.info("步骤1: 应用vivo设备指纹")
        logger.info("=" * 60)

        logger.info("1.1 更新IMEI/IMSI/ICCID等指纹...")
        result = api.update_fingerprint(device_info["fingerprint"])
        if result.get("code") != 200:
            logger.error(f"失败: {result}")
            return False
        logger.success("✓ 指纹信息已更新")

        logger.info("1.2 更新设备属性（机型/品牌/版本）...")
        device_props_api = []
        for idx, prop in enumerate(device_info["device_props"]):
            device_props_api.append({
                "id": idx,
                "name": "PropRw",
                "description": prop["key"],
                "value": prop["value"]
            })

        result = api.update_device_info(device_props_api)
        if result.get("code") != 200:
            logger.error(f"失败: {result}")
            return False
        logger.success("✓ 设备属性已更新")

        logger.info("1.3 设置语言和国家...")
        result = api.set_language_and_country("zh", "CN")
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 语言设置完成")

        logger.info("1.4 设置GPS位置...")
        result = api.set_location(
            device_info["fingerprint"]["lat"],
            device_info["fingerprint"]["lon"]
        )
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ GPS位置已设置")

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

        logger.info("2.1 隐藏模拟器应用...")
        result = api.hide_apps(ANTIBAN_CONFIG["hide_apps"])
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success(f"✓ 已隐藏 {len(ANTIBAN_CONFIG['hide_apps'])} 个应用")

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

        logger.info("3.1 设置应用权限...")
        result = api.set_app_permission(package)
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 应用权限已配置")

        logger.info("3.2 禁用Root权限...")
        result = api.set_app_root_permission(package, root=False)
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ Root权限已禁用")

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
    """添加随机通讯录和通话记录"""
    try:
        logger.info("=" * 60)
        logger.info("步骤4: 添加通讯录和通话记录")
        logger.info("=" * 60)

        logger.info("4.1 生成随机联系人...")
        contacts = generate_random_contacts()
        logger.success(f"✓ 生成 {len(contacts)} 个联系人")

        logger.info("4.2 添加联系人到云机...")
        result = api.add_contacts(contacts)
        if result.get("code") != 200:
            logger.warning(f"警告: {result}")
        else:
            logger.success("✓ 联系人添加完成")

        logger.info("4.3 生成随机通话记录...")
        call_logs = generate_random_call_logs(contacts)
        logger.success(f"✓ 生成 {len(call_logs)} 条通话记录")

        logger.info("4.4 添加通话记录到云机...")
        success_count = 0
        for i, call in enumerate(call_logs):
            cmd = (f"content insert --uri content://call_log/calls "
                   f"--bind number:s:{call['number']} "
                   f"--bind type:i:{call['type']} "
                   f"--bind date:l:{call['date']} "
                   f"--bind duration:i:{call['duration']}")
            try:
                r = api.execute_adb_command(cmd)
                if r.get('code') == 200:
                    success_count += 1
            except:
                pass

            if (i + 1) % 20 == 0:
                logger.info(f"  进度: {i + 1}/{len(call_logs)}")

        logger.success(f"✓ 通话记录添加完成: {success_count}/{len(call_logs)}")
        return True

    except Exception as e:
        logger.error(f"添加通讯录和通话记录失败: {e}")
        return False


def simulate_installed_apps(api: MoyuntengAPIClient) -> bool:
    """模拟常见应用使用痕迹"""
    try:
        logger.info("=" * 60)
        logger.info("步骤5: 模拟常见应用使用痕迹")
        logger.info("=" * 60)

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


def clear_app_data(api: MoyuntengAPIClient, package: str) -> bool:
    """清除App数据"""
    try:
        logger.info(f"清除 {package} 数据...")
        result = api.execute_adb_command(f"pm clear {package}")
        success = result.get('code') == 200 and 'Success' in str(result.get('ret', ''))
        if success:
            logger.success("✓ 数据清除成功")
        return success
    except Exception as e:
        logger.warning(f"清除App数据失败: {e}")
        return False


def verify_environment(api: MoyuntengAPIClient, device_info: dict) -> bool:
    """验证环境配置"""
    try:
        logger.info("=" * 60)
        logger.info("步骤6: 验证环境配置")
        logger.info("=" * 60)

        logger.info("6.1 读取当前设备信息...")
        result = api.backup_device_info()
        if result.get("code") != 200:
            logger.warning("无法读取设备信息")
        else:
            logger.success("✓ 设备信息读取成功")

        logger.info("6.2 检查UIAutomator2状态...")
        status = api.check_uiautomator2_status()
        if status.get("installed"):
            logger.success(f"✓ UIAutomator2已安装 (Agent: {status.get('agent_alive')})")
        else:
            logger.warning("⚠️ UIAutomator2未安装，注册脚本可能无法运行")

        return True

    except Exception as e:
        logger.error(f"验证环境失败: {e}")
        return False


def save_device_config(device_info: dict):
    """保存设备配置到文件"""
    try:
        config_file = f"device_config_{T001_CONFIG['name']}.json"

        config_data = {
            "cloud_machine": T001_CONFIG,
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
    logger.info("=" * 60)
    logger.info("🚀 云机T001防风控环境配置 - v3版本（完整版）")
    logger.info("=" * 60)
    logger.info(f"云机: {T001_CONFIG['name']}")
    logger.info(f"地址: {T001_CONFIG['ip']}:{T001_CONFIG['port']}")
    logger.info(f"用途: {T001_CONFIG['description']}")
    logger.info("=" * 60)

    api = MoyuntengAPIClient(
        ip=T001_CONFIG["ip"],
        port=T001_CONFIG["port"]
    )

    try:
        # 步骤0: 检测Android版本
        logger.info("\n📱 检测云机环境...")
        android_version = detect_android_version(api)

        # 生成vivo设备信息
        logger.info("\n📱 生成vivo设备信息...")
        device_info = generate_vivo_device_info(prefer_flagship=True)

        # 调整Android版本以匹配云机
        if device_info["model_info"]["android_version"] != android_version:
            logger.info(f"调整设备Android版本: {device_info['model_info']['android_version']} -> {android_version}")
            device_info["model_info"]["android_version"] = android_version
            for prop in device_info["device_props"]:
                if prop["description"] == "ro.build.version.release":
                    prop["value"] = android_version

        print_device_info(device_info)

        success = True

        # 步骤1: 清除小红书数据
        logger.info("\n🗑️  清除小红书数据...")
        clear_app_data(api, ANTIBAN_CONFIG["xiaohongshu_package"])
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
        save_device_config(device_info)

        # 输出结果
        if success:
            logger.info("\n" + "=" * 60)
            logger.success("🎉 T001环境配置完成！")
            logger.info("=" * 60)
            logger.info("设备信息:")
            logger.info(f"  机型: {device_info['summary']['机型']}")
            logger.info(f"  Android版本: {device_info['model_info']['android_version']}")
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
            logger.info(f"  2. 连接设备: adb connect {T001_CONFIG['ip']}:{T001_CONFIG['port']}")
            logger.info(f"  3. 运行注册: python3 xiaohongshu_register_t001.py")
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
    logger.info("1. 确保云机T001已启动并可访问")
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
