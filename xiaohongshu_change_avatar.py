#!/usr/bin/env python3
"""
小红书修改头像脚本
==================

功能：修改小红书账号的头像（从相册选择第一张图片）

使用方法：
    python3 xiaohongshu_change_avatar.py <云机IP> <ADB端口>
"""

import sys
import traceback

from xiaohongshu_mobile_common import connect_device, log, resolve_adb_device_address, set_avatar_from_first_album_image


def run(cloud_ip, adb_port):
    adb_device = resolve_adb_device_address(cloud_ip, adb_port)
    log("=== 修改小红书头像 ===")
    log(f"云机: {adb_device}")

    try:
        d, _ = connect_device(cloud_ip, adb_port)
        log("✓ 设备已连接")
        set_avatar_from_first_album_image(d)
        log("✅ 头像修改完成")
        return True
    except Exception as exc:
        log(f"❌ 错误: {exc}")
        traceback.print_exc()
        return False

def main():
    """主函数"""
    if len(sys.argv) < 3:
        print("使用方法:")
        print("  python3 xiaohongshu_change_avatar.py <云机IP> <ADB端口>")
        print("")
        print("示例:")
        print("  python3 xiaohongshu_change_avatar.py 192.168.2.125 30200")
        print("  python3 xiaohongshu_change_avatar.py 192.168.2.125 30300")
        sys.exit(1)

    cloud_ip = sys.argv[1]
    adb_port = sys.argv[2]

    success = run(cloud_ip, adb_port)

    if not success:
        sys.exit(1)

if __name__ == "__main__":
    main()
