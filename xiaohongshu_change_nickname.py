#!/usr/bin/env python3
"""
小红书修改昵称脚本
==================

功能：修改小红书账号的昵称

使用方法：
    python3 xiaohongshu_change_nickname.py <云机IP> <ADB端口> <新昵称>
"""

import sys
import traceback

from xiaohongshu_mobile_common import change_nickname, connect_device, log, resolve_adb_device_address


def run(cloud_ip, adb_port, new_nickname):
    adb_device = resolve_adb_device_address(cloud_ip, adb_port)
    log("=== 修改小红书昵称 ===")
    log(f"云机: {adb_device}")
    log(f"新昵称: {new_nickname}")

    try:
        d, _ = connect_device(cloud_ip, adb_port)
        log("✓ 设备已连接")
        change_nickname(d, new_nickname)
        log("✅ 昵称修改成功")
        return True
    except Exception as exc:
        log(f"❌ 错误: {exc}")
        traceback.print_exc()
        return False

def main():
    """主函数"""
    if len(sys.argv) < 4:
        print("使用方法:")
        print("  python3 xiaohongshu_change_nickname.py <云机IP> <ADB端口> <新昵称>")
        print("")
        print("示例:")
        print("  python3 xiaohongshu_change_nickname.py 192.168.2.125 30200 王小美")
        print("  python3 xiaohongshu_change_nickname.py 192.168.2.125 30300 李小红")
        sys.exit(1)

    cloud_ip = sys.argv[1]
    adb_port = sys.argv[2]
    new_nickname = sys.argv[3]

    success = run(cloud_ip, adb_port, new_nickname)

    if not success:
        sys.exit(1)

if __name__ == "__main__":
    main()
