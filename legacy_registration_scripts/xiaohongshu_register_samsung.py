#!/usr/bin/env python3
"""
小红书智能注册脚本 - 三星设备专用版（防风控增强）
================================================

特性：
1. 适配三星S24/S25系列旗舰机型
2. 增强防风控措施
3. 智能重试机制
4. 自动购买 GrizzlySMS 澳大利亚号码
5. 完整的错误处理

使用方法：
    python3 xiaohongshu_register_samsung.py <云机IP> <ADB端口>

示例：
    python3 xiaohongshu_register_samsung.py 192.168.30.2 30002
    python3 xiaohongshu_register_samsung.py 192.168.2.125 30200
"""

import sys, os, time, subprocess, random
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))
import uiautomator2 as u2
from app.services.grizzly_sms_api import GrizzlySMSClient
from loguru import logger
from xiaohongshu_account_tracker import collect_and_store_account_record

def resolve_sms_api_key(cli_key=None):
    return (
        cli_key
        or os.environ.get('GRIZZLYSMS_API_KEY')
        or os.environ.get('SMS_API_KEY')
        or os.environ.get('FIVESIM_API_KEY')
    )

# ==================== 防风控配置 ====================
ANTIBAN_CONFIG = {
    # 操作延迟（秒）- 模拟真人操作
    "min_delay": 1.5,
    "max_delay": 3.5,

    # 输入延迟（秒）- 模拟真人打字速度
    "input_delay": 0.05,

    # 重试配置
    "max_phone_attempts": 3,  # 最多尝试3个号码
    "max_code_retries": 3,    # 每个号码最多重试3次验证码

    # 验证码等待时间
    "sms_timeout": 70,
    "sms_check_interval": 3,
}

# ==================== 全局变量 ====================
_DEVICE_ADDR = None

# ==================== 工具函数 ====================

def random_delay(min_sec=None, max_sec=None):
    """随机延迟，模拟真人操作"""
    min_sec = min_sec or ANTIBAN_CONFIG["min_delay"]
    max_sec = max_sec or ANTIBAN_CONFIG["max_delay"]
    delay = random.uniform(min_sec, max_sec)
    time.sleep(delay)

def clear_input(count=20):
    """清空输入框"""
    global _DEVICE_ADDR
    for _ in range(count):
        subprocess.run(
            f"adb -s {_DEVICE_ADDR} shell input keyevent KEYCODE_DEL",
            shell=True,
            capture_output=True
        )
        time.sleep(ANTIBAN_CONFIG["input_delay"])

def input_text_slowly(text):
    """慢速输入文本，模拟真人打字"""
    global _DEVICE_ADDR
    for char in text:
        subprocess.run(
            f"adb -s {_DEVICE_ADDR} shell input text {char}",
            shell=True,
            capture_output=True
        )
        time.sleep(ANTIBAN_CONFIG["input_delay"])

def wait_for_sms(sms_client, order_id):
    """等待短信验证码"""
    start = time.time()
    timeout = ANTIBAN_CONFIG["sms_timeout"]
    interval = ANTIBAN_CONFIG["sms_check_interval"]

    for i in range(timeout // interval):
        elapsed = int(time.time() - start)
        logger.info(f"  等待验证码... {elapsed}/{timeout}秒")

        code = sms_client.wait_for_sms(order_id, timeout=interval, interval=1)
        if code:
            return code, int(time.time() - start)

    return None, timeout

def handle_popups(d):
    """处理各种弹窗"""
    handled = []
    popup_texts = ["同意", "允许", "同意并继续", "确定", "我知道了"]

    for text in popup_texts:
        if d(text=text).exists:
            d(text=text).click()
            random_delay(0.5, 1.0)
            handled.append(text)

    return handled

def check_app_installed(d):
    """检查小红书是否已安装"""
    try:
        result = d.app_info("com.xingin.xhs")
        return result is not None
    except:
        return False

# ==================== 核心注册流程 ====================

def start_xiaohongshu(d):
    """启动小红书APP"""
    logger.info("启动小红书...")
    d.press('home')
    random_delay(1, 2)
    d.shell('am start -n com.xingin.xhs/.index.v2.IndexActivityV2')
    random_delay(4, 6)

    popups = handle_popups(d)
    if popups:
        logger.info(f"处理弹窗: {', '.join(popups)}")

def navigate_to_phone_login(d):
    """导航到手机号登录页面"""
    logger.info("导航到登录页面...")

    if d(text='', description='未选中，同意').exists:
        d(text='', description='未选中，同意').click()
        random_delay()

    if d(text='其他登录方式').exists:
        d(text='其他登录方式').click()
        random_delay(2, 3)

    if d(description='手机号登录').exists:
        d(description='手机号登录').click()
        random_delay(2, 3)
        return True

    logger.error("未找到手机号登录按钮")
    return False

def switch_to_au_country_code(d):
    """切换到澳大利亚(+61)"""
    logger.info("切换到澳大利亚(+61)...")

    if d(text='+86').exists:
        d(text='+86').click()
        random_delay(1, 2)

        eds = d(className='android.widget.EditText')
        if len(eds) > 0:
            eds[0].set_text('Australia')
            random_delay(0.5, 1)

        if d(textContains='Australia').exists:
            d(textContains='Australia').click()
            random_delay(1, 2)
            return True

    return True

def input_phone_number(d, phone_no_country):
    """输入手机号"""
    logger.info(f"输入手机号: {phone_no_country}")

    eds = d(className='android.widget.EditText')
    if len(eds) > 0:
        eds[0].click()
        random_delay(0.3, 0.6)
        clear_input(30)
        random_delay(0.3, 0.6)
        input_text_slowly(phone_no_country)
        random_delay(1, 2)
        return True

    logger.error("未找到输入框")
    return False

def click_login_button(d):
    """点击登录按钮"""
    logger.info("点击登录按钮...")

    if d(text='验证并登录').exists:
        d(text='验证并登录').click()
    elif d(textContains='登录').exists:
        d(textContains='登录').click()
    else:
        logger.error("未找到登录按钮")
        return False

    random_delay(2, 3)

    popups = handle_popups(d)
    if popups:
        logger.info(f"处理弹窗: {', '.join(popups)}")

    return True

def handle_image_captcha(d):
    """处理图片验证码"""
    random_delay(1, 2)

    if d(text='安全验证').exists:
        logger.warning("⚠️ 检测到图片验证码！")
        logger.warning("请手动完成图片验证，然后按Enter继续...")
        input()
        random_delay(1, 2)
        return True

    return False

def check_sms_page(d):
    """检查是否进入验证码页面"""
    edit_count = len(d(className='android.widget.EditText'))
    logger.info(f"检测到 {edit_count} 个输入框")
    return edit_count >= 2

def input_sms_code(d, code):
    """输入短信验证码"""
    logger.info(f"输入验证码: {code}")

    eds = d(className='android.widget.EditText')
    if len(eds) >= 2:
        eds[1].click()
        random_delay(0.3, 0.6)
        clear_input(10)
        input_text_slowly(code)
        random_delay(1, 2)
        return True

    return False

def wait_for_login(d):
    """等待登录完成"""
    if d(text='登录').exists:
        logger.info("点击登录按钮...")
        d(text='登录').click()
        random_delay(4, 6)
    else:
        logger.info("等待自动登录...")
        random_delay(2, 3)

    current = d.app_current()
    if 'Index' in current['activity']:
        return True

    logger.error(f"登录失败，当前页面: {current['activity']}")
    return False

def resend_sms_code(d):
    """重新发送验证码"""
    if d(text='重新发送').exists:
        logger.info("点击重新发送...")
        d(text='重新发送').click()
        random_delay(1, 2)
        return True
    return False

# ==================== 主注册流程 ====================

def try_register_once(d, sms_client, phone, phone_no_country, order_id):
    """尝试注册一次（包含验证码重试）"""

    start_xiaohongshu(d)

    if not navigate_to_phone_login(d):
        return False, "无法进入登录页"

    if not switch_to_au_country_code(d):
        return False, "切换国家码失败"

    if not input_phone_number(d, phone_no_country):
        return False, "输入手机号失败"

    if not click_login_button(d):
        return False, "点击登录失败"

    handle_image_captcha(d)

    if not check_sms_page(d):
        return False, "未进入验证码页面"

    logger.success("✓ 已进入验证码页面")

    # 验证码重试循环
    for retry in range(1, ANTIBAN_CONFIG["max_code_retries"] + 1):
        logger.info(f"等待验证码 (第{retry}次尝试)")

        code, elapsed = wait_for_sms(sms_client, order_id)

        if code:
            logger.success(f"✓ 收到验证码: {code} (用时{elapsed}秒)")

            if not input_sms_code(d, code):
                return False, "输入验证码失败"

            if wait_for_login(d):
                logger.success("✓ 登录成功！")
                sms_client.finish_order(order_id)
                return True, code, elapsed
            else:
                return False, "登录验证失败"

        if retry < ANTIBAN_CONFIG["max_code_retries"]:
            logger.warning(f"未收到验证码，准备重试...")
            resend_sms_code(d)
            sms_client.request_resend(order_id)

    return False, f"{ANTIBAN_CONFIG['max_code_retries']}次均未收到验证码"

def main():
    """主函数"""
    global _DEVICE_ADDR

    # 解析命令行参数
    args = [arg for arg in sys.argv[1:] if arg not in {'--yes', '-y'}]
    if len(args) < 2:
        print("使用方法:")
        print("  python3 xiaohongshu_register_samsung.py <云机IP> <ADB端口> [grizzlysms_api_key]")
        print("")
        print("示例:")
        print("  python3 xiaohongshu_register_samsung.py 192.168.30.2 30002")
        print("  python3 xiaohongshu_register_samsung.py 192.168.2.125 30200")
        sys.exit(1)

    cloud_ip = args[0]
    adb_port = args[1]
    _DEVICE_ADDR = f"{cloud_ip}:{adb_port}"
    api_key = resolve_sms_api_key(args[2] if len(args) >= 3 else None)
    if not api_key:
        logger.error("❌ 未提供 GrizzlySMS API 密钥，请通过第三个参数或环境变量 GRIZZLYSMS_API_KEY 设置")
        return

    logger.info("=" * 60)
    logger.info("🚀 小红书智能注册 - 三星设备专用版（防风控增强）")
    logger.info("=" * 60)
    logger.info(f"云机: {_DEVICE_ADDR}")
    logger.info(f"机型: 三星S24/S25系列")
    logger.info(f"防风控: 已启用")
    logger.info("=" * 60)

    # 连接设备
    logger.info("连接设备...")
    d = u2.connect(_DEVICE_ADDR)

    # 检查小红书是否安装
    if not check_app_installed(d):
        logger.error("❌ 小红书APP未安装！")
        logger.info("请先安装小红书APP")
        return

    logger.success("✓ 小红书APP已安装")

    # 创建 GrizzlySMS 客户端
    sms_client = GrizzlySMSClient(api_key)

    try:
        # 尝试最多3个号码
        for attempt in range(1, ANTIBAN_CONFIG["max_phone_attempts"] + 1):
            logger.info("\n" + "=" * 60)
            logger.info(f"第 {attempt} 个号码")
            logger.info("=" * 60)

            # 购买号码
            logger.info("购买澳大利亚号码...")
            result = sms_client.buy_number(
                country="australia",
                operator="any",
                product="redbook"
            )

            if not result or not result.get("success"):
                logger.error(f"❌ 购买号码失败: {result.get('error', '未知错误') if result else '未知错误'}")
                if attempt < ANTIBAN_CONFIG["max_phone_attempts"]:
                    random_delay(3, 5)
                    continue
                else:
                    break

            order_id = result.get("id")
            phone = result.get("phone")
            phone_no_country = phone[3:] if phone.startswith("+61") else phone

            logger.success(f"✓ 号码: {phone} (订单: {order_id})")

            # 尝试注册
            success, *data = try_register_once(
                d, sms_client, phone, phone_no_country, order_id
            )

            if success:
                code, elapsed = data
                logger.info("\n" + "=" * 60)
                logger.success("🎉 注册成功！")
                logger.info("=" * 60)
                logger.info(f"账号: {phone}")
                logger.info(f"验证码: {code}")
                logger.info(f"用时: {elapsed}秒")
                logger.info(f"尝试号码数: {attempt}")
                try:
                    stats_result = collect_and_store_account_record(
                        d=d,
                        cloud_ip=cloud_ip,
                        adb_port=adb_port,
                        registration_phone=phone,
                        order_id=order_id,
                        sms_code=code,
                        country="australia",
                        service=result.get("service"),
                        product=result.get("product"),
                        script_name=os.path.basename(__file__),
                    )
                    logger.info(f"昵称: {stats_result['record'].get('nickname') or '--'}")
                    logger.info(f"小红书号: {stats_result['record'].get('xhs_user_id') or '--'}")
                    logger.info(f"统计CSV: {stats_result['csv_path']}")
                except Exception as stats_error:
                    logger.warning(f"账号统计写入失败: {stats_error}")
                logger.info("=" * 60)
                break
            else:
                reason = data[0]
                logger.error(f"❌ 注册失败: {reason}")
                sms_client.cancel_order(order_id)

                if attempt < ANTIBAN_CONFIG["max_phone_attempts"]:
                    logger.info("准备尝试下一个号码...")
                    random_delay(3, 5)

    except KeyboardInterrupt:
        logger.warning("\n⚠️ 用户中断")
    except Exception as e:
        logger.error(f"❌ 错误: {e}")
        import traceback
        traceback.print_exc()
    finally:
        sms_client.close()
        logger.info("\n程序结束")


if __name__ == "__main__":
    # 检查是否有 --yes 或 -y 参数
    auto_confirm = '--yes' in sys.argv or '-y' in sys.argv

    logger.info("\n⚠️  使用前确认:")
    logger.info("1. 云机已启动并可访问")
    logger.info("2. 已运行 setup_samsung_antiban.py 配置环境")
    logger.info("3. 小红书APP已安装")
    logger.info("4. GrizzlySMS API密钥有效且有余额")
    logger.info("")

    if not auto_confirm:
        response = input("是否继续? (y/n): ")
        if response.lower() != 'y':
            logger.info("已取消")
            sys.exit(0)
    else:
        logger.info("自动确认模式，开始注册...")

    main()
