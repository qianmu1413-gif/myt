#!/usr/bin/env python3
"""
导入 001.tar.gz 备份到魔云腾v2
"""
import requests
import os


def upload_backup_file(supersdk_url: str, local_file: str):
    """上传备份文件到魔云腾服务器"""
    if not os.path.exists(local_file):
        print(f"❌ 文件不存在: {local_file}")
        return None

    file_size = os.path.getsize(local_file)
    print(f"📦 准备上传备份文件:")
    print(f"   文件: {local_file}")
    print(f"   大小: {file_size / 1024 / 1024 / 1024:.2f} GB")
    print()

    # 备份文件名（去掉.tar.gz后缀）
    backup_name = "001"

    url = f"{supersdk_url}/dc_api/v1/upload_import_file"

    try:
        with open(local_file, 'rb') as f:
            files = {'file': (backup_name, f, 'application/x-tar')}

            print("⏳ 正在上传... (文件较大，请耐心等待)")
            response = requests.post(url, files=files, timeout=600)
            response.raise_for_status()

            result = response.json()
            print("✅ 上传成功!")
            print(f"   响应: {result}")
            return backup_name

    except Exception as e:
        print(f"❌ 上传失败: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"   响应内容: {e.response.text}")
        return None


def import_from_backup(supersdk_url: str, host_ip: str, new_name: str, index: int, backup_name: str):
    """从备份文件导入创建云机"""
    url = f"{supersdk_url}/dc_api/v1/import/{host_ip}/{new_name}/{index}"

    params = {"local": backup_name}

    print(f"📱 正在导入云机...")
    print(f"   备份: {backup_name}")
    print(f"   容器名: {new_name}")
    print(f"   索引: {index}")
    print()

    try:
        response = requests.get(url, params=params, timeout=300)
        response.raise_for_status()

        result = response.json()
        print("✅ 导入成功!")
        print(f"   响应: {result}")
        return result

    except Exception as e:
        print(f"❌ 导入失败: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"   响应内容: {e.response.text}")
        return None


if __name__ == "__main__":
    print("=" * 60)
    print("魔云腾v2 - 导入 001.tar.gz 备份")
    print("=" * 60)
    print()

    # ========== 配置参数（请根据实际情况修改） ==========
    SUPERSDK_URL = "http://192.168.2.125:83"  # 魔云腾服务器地址
    HOST_IP = "192.168.2.125"                  # 主机IP
    LOCAL_FILE = "/Users/qian/Downloads/001.tar.gz"  # 备份文件路径
    NEW_NAME = "xiaohongshu-001"               # 新容器名称
    INDEX = 1                                   # 容器索引（1-99）
    # ================================================

    print("📋 配置信息:")
    print(f"   服务器: {SUPERSDK_URL}")
    print(f"   主机IP: {HOST_IP}")
    print(f"   备份文件: {LOCAL_FILE}")
    print(f"   容器名: {NEW_NAME}")
    print(f"   索引: {INDEX}")
    print(f"   ADB端口: 500{INDEX}")
    print()

    # 步骤1: 上传备份文件
    print("步骤 1/2: 上传备份文件到服务器")
    print("-" * 60)
    backup_name = upload_backup_file(SUPERSDK_URL, LOCAL_FILE)

    if not backup_name:
        print("\n💡 提示: 如果上传失败，可以:")
        print("   1. 检查服务器地址是否正确")
        print("   2. 检查网络连接")
        print("   3. 手动使用SCP上传到服务器 /usr/local/myt_sdk/backup/ 目录")
        exit(1)

    print()

    # 步骤2: 从备份导入
    print("步骤 2/2: 从备份导入创建云机")
    print("-" * 60)
    result = import_from_backup(SUPERSDK_URL, HOST_IP, NEW_NAME, INDEX, backup_name)

    if result and result.get('code') in [0, 200]:
        print()
        print("=" * 60)
        print("🎉 导入完成!")
        print("=" * 60)
        print(f"📱 ADB连接命令: adb connect {HOST_IP}:500{INDEX}")
        print(f"🔧 UIAutomator2: u2.connect('{HOST_IP}:500{INDEX}')")
    else:
        print()
        print("❌ 导入失败，请检查:")
        print("   1. 目标坑位是否已有在线云机在运行（已关机资源可保留）")
        print("   2. 容器名称是否已存在")
        print("   3. 服务器磁盘空间是否充足")
