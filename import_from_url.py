#!/usr/bin/env python3
"""
通过URL让魔云腾服务器下载并导入备份
"""
import requests
import time


def upload_from_url(supersdk_url: str, file_url: str, remote_name: str):
    """让服务器从URL下载备份文件"""
    url = f"{supersdk_url}/dc_api/v1/upload_import_file_fromUrl"

    data = {
        "url": file_url,
        "remote_path": remote_name
    }

    print(f"📥 让服务器从URL下载备份...")
    print(f"   URL: {file_url}")
    print(f"   保存为: {remote_name}")
    print()

    try:
        response = requests.post(url, json=data, timeout=600)
        response.raise_for_status()
        result = response.json()
        print(f"✅ 下载成功: {result}")
        return result
    except Exception as e:
        print(f"❌ 下载失败: {e}")
        if hasattr(e, 'response') and e.response:
            print(f"   响应: {e.response.text}")
        return None


def import_from_backup(supersdk_url: str, host_ip: str, new_name: str, index: int, backup_name: str):
    """从备份导入"""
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
        print(f"✅ 导入成功: {result}")
        return result
    except Exception as e:
        print(f"❌ 导入失败: {e}")
        if hasattr(e, 'response') and e.response:
            print(f"   响应: {e.response.text}")
        return None


if __name__ == "__main__":
    print("=" * 60)
    print("魔云腾v2 - 通过URL导入备份")
    print("=" * 60)
    print()

    SUPERSDK_URL = "http://192.168.2.125:83"
    HOST_IP = "192.168.2.125"
    FILE_URL = "http://192.168.2.144:8899/001.tar.gz"
    BACKUP_NAME = "001"
    NEW_NAME = "xiaohongshu-001"
    INDEX = 1

    print("📋 配置:")
    print(f"   服务器: {SUPERSDK_URL}")
    print(f"   文件URL: {FILE_URL}")
    print(f"   容器名: {NEW_NAME}")
    print(f"   索引: {INDEX}")
    print()

    # 步骤1: 让服务器下载文件
    print("步骤 1/2: 服务器下载备份文件")
    print("-" * 60)
    result = upload_from_url(SUPERSDK_URL, FILE_URL, BACKUP_NAME)

    if not result or result.get('code') != 200:
        print("\n❌ 下载失败")
        exit(1)

    print("\n⏳ 等待5秒...")
    time.sleep(5)
    print()

    # 步骤2: 导入
    print("步骤 2/2: 从备份导入云机")
    print("-" * 60)
    result = import_from_backup(SUPERSDK_URL, HOST_IP, NEW_NAME, INDEX, BACKUP_NAME)

    if result and result.get('code') in [0, 200]:
        print()
        print("=" * 60)
        print("🎉 导入完成!")
        print("=" * 60)
        print(f"📱 ADB连接: adb connect {HOST_IP}:500{INDEX}")
    else:
        print("\n❌ 导入失败")
