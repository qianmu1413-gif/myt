#!/usr/bin/env python3
"""
小红书智能注册脚本 - 通用版本
=================================

验证信息：
- 验证日期：2026-03-22
- 验证设备：T003 (192.168.2.125:30200)
- 成功注册账号：+61xxxxxxxxx
- 验证码：102970
- 用时：约3分钟

核心特性：
1. 智能重试机制：每个号码重试3次验证码，最多尝试3个号码
2. 自动购买 GrizzlySMS 澳大利亚号码
3. 自动处理弹窗和协议
4. 支持图片验证码（需手动完成）
5. 自动检测登录状态
6. 支持任意云机（通过命令行参数指定）

使用方法：
    # 方式1: 命令行参数
    python3 xiaohongshu_register.py <云机IP> <ADB端口> [grizzlysms_api_key]

    # 方式2: 环境变量
    export GRIZZLYSMS_API_KEY="your_api_key"
    python3 xiaohongshu_register.py 192.168.2.125 30200

    # 示例
    python3 xiaohongshu_register.py 192.168.2.125 30200
    python3 xiaohongshu_register.py 192.168.2.125 30300 eyJhbGc...

注意事项：
- 确保云机已创建并运行
- 确保小红书APP已安装
- 确保 GrizzlySMS API 密钥有效且有余额
- 如遇图片验证码，需手动完成后按Enter继续
"""

import sys, os, time, subprocess
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))
import uiautomator2 as u2
from app.services.grizzly_sms_api import GrizzlySMSClient
from xiaohongshu_account_tracker import collect_and_store_account_record

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:
    RapidOCR = None

# ==================== 全局变量 ====================
_ADB_DEVICE = None  # 将在main函数中设置
API_KEY = None      # 将在main函数中设置
_OCR_ENGINE = RapidOCR() if RapidOCR else None
COUNTRY_CONFIG = {
    'australia': {
        'search_text': 'Australia',
        'dial_code': '+61',
        'display_texts': ['澳大利亚', 'Australia'],
        'index_letter': 'A',
    },
    'portugal': {
        'search_text': 'Portugal',
        'dial_code': '+351',
        'display_texts': ['葡萄牙', 'Portugal'],
        'index_letter': 'P',
    },
}

# ==================== 工具函数 ====================

def resolve_sms_api_key(cli_key=None):
    """解析接码平台 API Key。"""
    return (
        cli_key
        or os.environ.get('GRIZZLYSMS_API_KEY')
        or os.environ.get('SMS_API_KEY')
        or os.environ.get('FIVESIM_API_KEY')
    )

def resolve_sms_services():
    """允许通过环境变量覆盖默认的 service code。"""
    raw = os.environ.get('GRIZZLYSMS_SERVICES', '').strip()
    if not raw:
        return None
    services = [item.strip() for item in raw.split(',') if item.strip()]
    return services or None

def resolve_sms_country():
    raw = os.environ.get('GRIZZLYSMS_COUNTRY', 'portugal').strip().lower()
    return raw if raw in COUNTRY_CONFIG else 'portugal'

def phone_without_country(phone, dial_code):
    if phone.startswith(dial_code):
        return phone[len(dial_code):]
    if phone.startswith('+'):
        digits = phone[1:]
        code_digits = dial_code.lstrip('+')
        if digits.startswith(code_digits):
            return digits[len(code_digits):]
    return phone.lstrip('+')

def log(m):
    """带时间戳的日志输出"""
    print(f'[{time.strftime("%H:%M:%S")}] {m}', flush=True)

def format_inventory(result):
    """格式化接码库存信息，方便快速判断是否是平台无号。"""
    items = []
    for entry in result.get("checked_services", []):
        service = entry.get("service")
        inventory = entry.get("inventory") or {}
        count = inventory.get("count")
        cost = inventory.get("cost")
        if count is None and cost is None:
            items.append(f"{service}: unavailable")
        else:
            items.append(f"{service}: count={count or 0}, cost={cost}")
    return "; ".join(items) if items else "no inventory metadata"

def clear_input(c=20):
    """
    清空输入框
    通过发送退格键清除输入框内容

    Args:
        c: 退格次数，默认20次
    """
    global _ADB_DEVICE
    for _ in range(c):
        subprocess.run(f"adb -s {_ADB_DEVICE} shell input keyevent KEYCODE_DEL",
                      shell=True, capture_output=True)
        time.sleep(0.03)

def input_text(t):
    """
    通过ADB输入文本
    用于输入手机号和验证码

    Args:
        t: 要输入的文本
    """
    global _ADB_DEVICE
    subprocess.run(f"adb -s {_ADB_DEVICE} shell input text {t}",
                  shell=True, capture_output=True)

def set_edit_text(d, index, value):
    """
    精确设置指定输入框内容，避免ADB追加输入导致号码残留。
    """
    eds = d(className='android.widget.EditText')
    if len(eds) <= index:
        return False
    eds[index].click()
    time.sleep(0.3)
    eds[index].set_text(value)
    time.sleep(0.5)
    return True

def detect_login_error_texts(d, prefix="xhs_login_state"):
    """
    通过OCR识别短暂错误提示，优先捕获验证码错误等文案。
    """
    if _OCR_ENGINE is None:
        return []

    shot_path = f"/tmp/{prefix}.png"
    d.screenshot(shot_path)
    result, _ = _OCR_ENGINE(shot_path)
    if not result:
        return []
    return [item[1] for item in result]

def wait_code(sms, oid, max_s=70, interval=3):
    """
    等待短信验证码

    Args:
        sms: GrizzlySMSClient实例
        oid: 订单ID
        max_s: 最大等待时间（秒）
        interval: 检查间隔（秒）

    Returns:
        (验证码, 实际用时) 或 (None, 已用时)
    """
    start = time.time()
    for i in range(max_s // interval):
        elapsed = int(time.time() - start)
        log(f"  {elapsed}/{max_s}秒...")
        code = sms.wait_for_sms(oid, timeout=interval, interval=1)
        if code:
            return code, int(time.time() - start)
    return None, max_s

def handle_popups(d):
    """
    处理小红书的各种弹窗
    包括：隐私协议、通知权限、用户协议等

    Args:
        d: uiautomator2设备对象

    Returns:
        处理的弹窗列表
    """
    handled = []
    if d(text="同意").exists:
        d(text="同意").click()
        time.sleep(1)
        handled.append("同意")
    if d(text="确认").exists:
        d(text="确认").click()
        time.sleep(1)
        handled.append("确认")
    if d(text="允许").exists:
        d(text="允许").click()
        time.sleep(1)
        handled.append("允许")
    if d(text="同意并继续").exists:
        d(text="同意并继续").click()
        time.sleep(2)
        handled.append("同意并继续")
    return handled

def select_country(d, country_meta):
    """在区号选择页选择目标国家。"""
    if d(text=country_meta['dial_code']).exists:
        return True

    if d(text='+86').exists:
        d(text='+86').click()
        time.sleep(2)

    # 旧版本国家页可能带搜索框；新版本直接是国家列表。
    eds = d(className='android.widget.EditText')
    if len(eds) > 0:
        eds[0].set_text(country_meta['search_text'])
        time.sleep(1)

    index_letter = country_meta.get('index_letter')
    if index_letter and d(text=index_letter).exists:
        d(text=index_letter).click()
        time.sleep(1)

    for _ in range(8):
        for label in country_meta['display_texts']:
            if d(text=label).exists:
                d(text=label).click()
                time.sleep(2)
                return True
            if d(textContains=label).exists:
                d(textContains=label).click()
                time.sleep(2)
                return True
        d.swipe(540, 1900, 540, 700, 0.2)
        time.sleep(1)

    return d(text=country_meta['dial_code']).exists

# ==================== 核心注册函数 ====================

def try_register(d, sms_client, phone, phone_no_country, order_id, country_meta):
    """
    尝试注册一次

    完整流程：
    1. 启动小红书
    2. 处理欢迎页和弹窗
    3. 进入手机号登录页面
    4. 切换到目标国家区号
    5. 输入手机号
    6. 点击获取验证码/验证并登录
    7. 处理图片验证码（如有）
    8. 等待并输入短信验证码（最多重试3次）
    9. 验证登录状态

    Args:
        d: uiautomator2设备对象
        sms_client: GrizzlySMSClient实例
        phone: 完整手机号（含国家码）
        phone_no_country: 不含国家码的手机号
        order_id: 接码订单ID

    Returns:
        成功: (True, 验证码, 用时)
        失败: (False, 失败原因)
    """

    # 步骤1: 启动小红书
    log("启动小红书")
    d.press('home')
    time.sleep(1)
    d.shell('am force-stop com.xingin.xhs')
    time.sleep(1)
    d.shell('am start -n com.xingin.xhs/.index.v2.IndexActivityV2')
    time.sleep(5)

    # 步骤2: 处理启动弹窗
    popups = handle_popups(d)
    if popups:
        log(f"弹窗: {', '.join(popups)}")

    # 步骤3: 从首页进入登录流程
    log("欢迎页")
    if d(text='', description='未选中，同意').exists:
        d(text='', description='未选中，同意').click()
        time.sleep(1)

    if d(text='去登录').exists:
        d(text='去登录').click()
        time.sleep(3)
    elif d(text='登录发现更多精彩').exists and d(text='我').exists:
        d(text='我').click()
        time.sleep(2)
    elif d(text='其他登录方式').exists:
        d(text='其他登录方式').click()
        time.sleep(3)

    # 步骤4: 点击手机号登录
    log("手机号登录")
    if d(description='手机号登录').exists:
        d(description='手机号登录').click()
        time.sleep(3)
    elif d(text='手机号登录').exists:
        d(text='手机号登录').click()
        time.sleep(3)
    else:
        return False, f"未找到手机号登录: {d.app_current()['activity']}"

    # 步骤5: 切换国家区号
    log(f"切换国家: {country_meta['search_text']}")
    if not select_country(d, country_meta):
        return False, f"未找到国家: {country_meta['search_text']}"

    # 步骤6: 输入手机号
    log(f"输入: {phone_no_country}")
    if not set_edit_text(d, 0, phone_no_country):
        return False, "未找到输入框"

    # 步骤7: 点击获取验证码/验证并登录
    log("获取验证码")
    if d(text='获取验证码').exists:
        d(text='获取验证码').click()
    elif d(text='验证并登录').exists:
        d(text='验证并登录').click()
    elif d(textContains='登录').exists:
        d(textContains='登录').click()
    else:
        return False, "未找到获取验证码/登录按钮"
    time.sleep(3)

    # 步骤8: 处理协议弹窗
    popups = handle_popups(d)
    if popups:
        log(f"弹窗: {', '.join(popups)}")

    # 步骤9: 检查是否进入验证码页面
    time.sleep(1)
    edit_count = len(d(className='android.widget.EditText'))
    log(f"输入框: {edit_count}")

    # 处理图片验证码（如果出现）
    if edit_count < 2:
        if d(text='安全验证').exists:
            log("⚠️ 图片验证！手动完成后按Enter")
            input()  # 等待用户手动完成
            time.sleep(2)
            edit_count = len(d(className='android.widget.EditText'))

    if edit_count < 2:
        return False, "未进入验证码页面"

    log("✓ 验证码页面")

    # 步骤10: 等待验证码（最多重试3次）
    # 第一次验证码可能收不到，需要重试
    for retry in range(1, 4):
        log(f"等待验证码(第{retry}次)")
        code, actual_time = wait_code(sms_client, order_id, 70, 3)

        if code:
            log(f"✓ 验证码: {code} ({actual_time}秒)")

            # 步骤11: 输入验证码
            log("输入验证码")
            if not set_edit_text(d, 1, code):
                return False, "未找到验证码输入框"

            # 步骤12: 点击登录（或等待自动登录）
            if d(text='登录').exists:
                log("点击登录")
                d(text='登录').click()
                time.sleep(2)
                popups = handle_popups(d)
                if popups:
                    log(f"弹窗: {', '.join(popups)}")
                time.sleep(3)
            else:
                log("等待自动登录")
                time.sleep(3)

            # 步骤13: 验证登录状态
            current = d.app_current()
            if 'Index' in current['activity']:
                log("✓ 注册成功！")
                sms_client.finish_order(order_id)
                return True, code, actual_time
            else:
                texts = detect_login_error_texts(d)
                if texts:
                    joined = " | ".join(texts)
                    if "手机验证码错误" in joined:
                        return False, "手机验证码错误"
                return False, f"登录失败: {current['activity']}"

        # 如果没收到验证码，点击重新发送
        if retry < 3:
            log("重新发送")
            if d(text='重新发送').exists:
                d(text='重新发送').click()
                time.sleep(2)
            if not sms_client.request_resend(order_id):
                log("⚠️ 接码平台未接受重发请求")

    return False, "3次未收到验证码"

# ==================== 主流程 ====================

def main():
    """主函数：处理命令行参数并执行注册"""
    global _ADB_DEVICE, API_KEY

    # 解析命令行参数
    if len(sys.argv) < 3:
        print("使用方法:")
        print("  python3 xiaohongshu_register.py <云机IP> <ADB端口> [grizzlysms_api_key]")
        print("")
        print("示例:")
        print("  python3 xiaohongshu_register.py 192.168.2.125 30200")
        print("  python3 xiaohongshu_register.py 192.168.2.125 30300 eyJhbGc...")
        print("")
        print("说明:")
        print("  - 云机IP: 云机的IP地址")
        print("  - ADB端口: 云机的ADB端口（通常是30000 + (index-1)×100）")
        print("  - grizzlysms_api_key: 可选，如不提供则从环境变量GRIZZLYSMS_API_KEY读取")
        sys.exit(1)

    cloud_ip = sys.argv[1]
    adb_port = sys.argv[2]
    _ADB_DEVICE = f"{cloud_ip}:{adb_port}"

    # 获取API密钥
    if len(sys.argv) >= 4:
        API_KEY = resolve_sms_api_key(sys.argv[3])
    else:
        API_KEY = resolve_sms_api_key()

    if not API_KEY:
        log("❌ 未提供 GrizzlySMS API 密钥，请通过命令行参数或环境变量 GRIZZLYSMS_API_KEY 设置")
        sys.exit(1)

    log("=== 小红书智能注册 ===")
    log(f"云机: {_ADB_DEVICE}")
    log(f"API密钥: {API_KEY[:20]}...")
    sms_services = resolve_sms_services()
    sms_country = resolve_sms_country()
    country_meta = COUNTRY_CONFIG[sms_country]
    if sms_services:
        log(f"灰熊服务覆盖: {', '.join(sms_services)}")
    log(f"灰熊国家: {country_meta['search_text']}")

    # 连接设备
    d = u2.connect(_ADB_DEVICE)
    sms_client = GrizzlySMSClient(API_KEY)

    try:
        # 最多尝试3个号码
        # 策略：每个号码重试3次验证码，如果都失败则换下一个号码
        for num_attempt in range(1, 4):
            log(f"\n{'='*60}")
            log(f"第{num_attempt}个号码")
            log(f"{'='*60}")

            # 购买新的号码，并在发码前告诉平台进入收码状态
            log(f"购买{country_meta['search_text']}号码")
            result = sms_client.buy_number(
                country=sms_country,
                operator="any",
                product="redbook",      # 小红书
                service=sms_services,
            )

            if not result or not result.get("success"):
                if result:
                    inventory = format_inventory(result)
                    log(f"❌ 购买失败: {result.get('error', '未知错误')} | {inventory}")
                else:
                    log("❌ 购买失败: 未知错误")
                if num_attempt < 3:
                    time.sleep(5)
                    continue
                else:
                    break

            order_id = result.get("id")
            phone = result.get("phone")
            phone_no_country = phone_without_country(phone, country_meta['dial_code'])
            log(f"✓ {phone} (订单{order_id})")
            if not sms_client.mark_ready(order_id):
                log("⚠️ 接码平台未确认ready状态，继续尝试发码")

            # 尝试注册
            success, *data = try_register(
                d,
                sms_client,
                phone,
                phone_no_country,
                order_id,
                country_meta,
            )

            if success:
                # 注册成功
                code, actual_time = data
                log(f"\n{'='*60}")
                log("🎉 注册成功！")
                log(f"账号: {phone}")
                log(f"验证码: {code}")
                log(f"用时: {actual_time}秒")
                log(f"尝试号码数: {num_attempt}")
                try:
                    stats_result = collect_and_store_account_record(
                        d=d,
                        cloud_ip=cloud_ip,
                        adb_port=adb_port,
                        registration_phone=phone,
                        order_id=order_id,
                        sms_code=code,
                        country=sms_country,
                        service=result.get("service"),
                        product=result.get("product"),
                        script_name=os.path.basename(__file__),
                    )
                    log(f"昵称: {stats_result['record'].get('nickname') or '--'}")
                    log(f"小红书号: {stats_result['record'].get('xhs_user_id') or '--'}")
                    log(f"统计CSV: {stats_result['csv_path']}")
                    if stats_result.get("backend_synced"):
                        log(f"后端账号ID: {stats_result.get('backend_account_id')}")
                    elif stats_result.get("backend_error"):
                        log(f"⚠️ 后端同步失败: {stats_result['backend_error']}")
                except Exception as stats_error:
                    log(f"⚠️ 账号统计写入失败: {stats_error}")
                log(f"{'='*60}")
                break
            else:
                # 注册失败，取消订单，尝试下一个号码
                reason = data[0]
                log(f"❌ 失败: {reason}")
                sms_client.cancel_order(order_id)
                if num_attempt < 3:
                    log("准备下一个号码...")
                    time.sleep(3)

    except Exception as e:
        log(f"❌ {e}")
        import traceback
        traceback.print_exc()
    finally:
        sms_client.close()


if __name__ == "__main__":
    main()
