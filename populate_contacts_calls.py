#!/usr/bin/env python3
"""
向云机添加联系人和通话记录
"""
import subprocess
import random
import time
from datetime import datetime, timedelta


def adb_shell(device, command):
    """执行ADB shell命令"""
    try:
        result = subprocess.run(
            ['adb', '-s', device, 'shell', command],
            capture_output=True,
            text=True,
            timeout=10
        )
        return result.returncode == 0
    except Exception as e:
        print(f"❌ 命令执行失败: {e}")
        return False


def add_contact(device, name, phone):
    """添加联系人"""
    # 使用content provider添加联系人
    commands = [
        # 插入联系人
        f"content insert --uri content://com.android.contacts/raw_contacts --bind account_type:s:null",
        # 获取最后插入的ID并添加姓名
        f"content insert --uri content://com.android.contacts/data --bind raw_contact_id:i:$(content query --uri content://com.android.contacts/raw_contacts | tail -1 | grep -o '_id=[0-9]*' | cut -d= -f2) --bind mimetype:s:vnd.android.cursor.item/name --bind data1:s:{name}",
        # 添加电话号码
        f"content insert --uri content://com.android.contacts/data --bind raw_contact_id:i:$(content query --uri content://com.android.contacts/raw_contacts | tail -1 | grep -o '_id=[0-9]*' | cut -d= -f2) --bind mimetype:s:vnd.android.cursor.item/phone_v2 --bind data1:s:{phone} --bind data2:i:2"
    ]

    for cmd in commands:
        if not adb_shell(device, cmd):
            return False

    return True


def add_call_log(device, phone, call_type, duration, timestamp):
    """
    添加通话记录
    call_type: 1=来电, 2=去电, 3=未接
    """
    command = f"content insert --uri content://call_log/calls --bind number:s:{phone} --bind type:i:{call_type} --bind date:i:{timestamp} --bind duration:i:{duration}"
    return adb_shell(device, command)


def generate_phone_number():
    """生成随机手机号"""
    prefixes = ['130', '131', '132', '133', '135', '136', '137', '138', '139',
                '150', '151', '152', '153', '155', '156', '157', '158', '159',
                '180', '181', '182', '183', '185', '186', '187', '188', '189']
    prefix = random.choice(prefixes)
    suffix = ''.join([str(random.randint(0, 9)) for _ in range(8)])
    return prefix + suffix


def generate_chinese_name():
    """生成随机中文姓名"""
    surnames = ['王', '李', '张', '刘', '陈', '杨', '黄', '赵', '周', '吴',
                '徐', '孙', '马', '朱', '胡', '郭', '何', '林', '罗', '高']

    names = ['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
             '勇', '艳', '杰', '涛', '明', '超', '秀英', '桂英', '建华', '志强']

    return random.choice(surnames) + random.choice(names)


def populate_contacts_and_calls(device, num_contacts=20, num_calls=50):
    """
    批量添加联系人和通话记录

    Args:
        device: ADB设备地址 (如: 192.168.2.125:5001)
        num_contacts: 联系人数量
        num_calls: 通话记录数量
    """
    print(f"=== 向设备 {device} 添加数据 ===\n")

    # 检查设备连接
    print("检查设备连接...")
    result = subprocess.run(['adb', 'connect', device], capture_output=True, text=True)
    if 'connected' not in result.stdout.lower() and 'already connected' not in result.stdout.lower():
        print(f"❌ 无法连接到设备: {device}")
        return False

    print("✅ 设备已连接\n")

    # 生成联系人数据
    contacts = []
    for i in range(num_contacts):
        name = generate_chinese_name()
        phone = generate_phone_number()
        contacts.append({'name': name, 'phone': phone})

    # 添加联系人
    print(f"添加 {num_contacts} 个联系人...")
    success_count = 0
    for i, contact in enumerate(contacts, 1):
        print(f"  [{i}/{num_contacts}] {contact['name']}: {contact['phone']}", end='')

        if add_contact(device, contact['name'], contact['phone']):
            print(" ✅")
            success_count += 1
        else:
            print(" ❌")

        time.sleep(0.5)  # 避免操作过快

    print(f"\n联系人添加完成: {success_count}/{num_contacts}\n")

    # 添加通话记录
    print(f"添加 {num_calls} 条通话记录...")
    success_count = 0

    for i in range(num_calls):
        # 随机选择联系人或生成新号码
        if contacts and random.random() > 0.3:
            phone = random.choice(contacts)['phone']
        else:
            phone = generate_phone_number()

        # 随机通话类型: 1=来电, 2=去电, 3=未接
        call_type = random.choice([1, 1, 2, 2, 3])  # 来电和去电概率更高

        # 随机通话时长(0-600秒)
        duration = random.randint(0, 600) if call_type != 3 else 0  # 未接电话时长为0

        # 随机时间(最近30天内)
        days_ago = random.randint(0, 30)
        hours_ago = random.randint(0, 23)
        minutes_ago = random.randint(0, 59)
        call_time = datetime.now() - timedelta(days=days_ago, hours=hours_ago, minutes=minutes_ago)
        timestamp = int(call_time.timestamp() * 1000)  # 毫秒时间戳

        call_type_name = {1: '来电', 2: '去电', 3: '未接'}[call_type]
        print(f"  [{i+1}/{num_calls}] {phone} - {call_type_name} ({duration}秒)", end='')

        if add_call_log(device, phone, call_type, duration, timestamp):
            print(" ✅")
            success_count += 1
        else:
            print(" ❌")

        time.sleep(0.3)

    print(f"\n通话记录添加完成: {success_count}/{num_calls}\n")
    print("=" * 50)
    print("✅ 数据添加完成!")

    return True


if __name__ == "__main__":
    print("=== 云机数据填充工具 ===\n")

    # 配置
    devices = [
        "192.168.2.125:5001",
    ]

    # 随机数量配置
    NUM_CONTACTS = random.randint(20, 50)  # 随机20-50个联系人
    NUM_CALLS = random.randint(50, 150)    # 随机50-150条通话记录

    print(f"本次将添加: {NUM_CONTACTS} 个联系人, {NUM_CALLS} 条通话记录\n")

    for device in devices:
        print(f"\n处理设备: {device}")
        print("-" * 50)

        populate_contacts_and_calls(device, NUM_CONTACTS, NUM_CALLS)

        print("\n等待5秒后处理下一个设备...\n")
        time.sleep(5)

    print("\n\n=== 所有设备处理完成 ===")
