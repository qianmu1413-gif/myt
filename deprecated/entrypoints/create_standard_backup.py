#!/usr/bin/env python3
"""
从现有容器创建标准格式备份,然后用于批量创建
"""
import requests
import time


def copy_container(supersdk_url, host_ip, src_name, dst_name, index):
    """复制容器(临时)"""
    url = f"{supersdk_url}/dc_api/v1/copy/{host_ip}/{src_name}/{dst_name}/{index}"

    try:
        response = requests.get(url, timeout=180)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print(f"❌ 复制失败: {e}")
        return None


def export_container(supersdk_url, host_ip, name, backup_name):
    """导出容器为标准格式备份"""
    url = f"{supersdk_url}/dc_api/v1/export/{host_ip}/{name}"
    params = {"local": backup_name}

    try:
        response = requests.get(url, params=params, timeout=300)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print(f"❌ 导出失败: {e}")
        return None


def delete_container(supersdk_url, host_ip, name):
    """删除容器"""
    url = f"{supersdk_url}/dc_api/v1/remove/{host_ip}/{name}"

    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print(f"❌ 删除失败: {e}")
        return None


def import_from_backup(supersdk_url, host_ip, new_name, index, backup_name, adb_port):
    """从标准备份导入"""
    url = f"{supersdk_url}/dc_api/v1/import/{host_ip}/{new_name}/{index}"
    params = {
        "local": backup_name,
        "rpa_port": adb_port
    }

    try:
        response = requests.get(url, params=params, timeout=180)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print(f"❌ 导入失败: {e}")
        return None


def start_container(supersdk_url, host_ip, name):
    """启动容器"""
    url = f"{supersdk_url}/dc_api/v1/reboot/{host_ip}/{name}"

    try:
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print(f"❌ 启动失败: {e}")
        return None


if __name__ == "__main__":
    print("=== 魔云腾标准备份创建工具 ===\n")

    SUPERSDK_URL = "http://192.168.2.125:83"
    HOST_IP = "192.168.2.125"

    # 源容器(已存在的容器)
    SRC_NAME = "25f09985202cf3031e2e776e1bf7a60a_1_1-7"

    # 标准备份名称
    STANDARD_BACKUP_NAME = "xiaohongshu_standard_backup"

    # 使用已存在的容器直接导出
    print("步骤: 从现有容器导出标准格式备份")
    print("-" * 50)
    print(f"源容器: {SRC_NAME}")
    print(f"备份名称: {STANDARD_BACKUP_NAME}")
    print()

    result = export_container(SUPERSDK_URL, HOST_IP, SRC_NAME, STANDARD_BACKUP_NAME)
    if not result or result.get('code') != 200:
        print("❌ 导出失败")
        print(f"响应: {result}")
        exit(1)

    print(f"✅ 导出成功: {STANDARD_BACKUP_NAME}")
    print("\n" + "=" * 50)
    print(f"✅ 标准备份已创建: {STANDARD_BACKUP_NAME}")
    print("现在可以使用这个备份批量创建容器了")
    print("=" * 50)

    exit(0)

    # 以下是批量创建示例(已禁用)
    print("\n步骤: 使用标准备份批量创建容器")
    print("-" * 50)

    containers = [
        {"name": "xiaohongshu-prod-001", "index": 20, "port": 5020},
        {"name": "xiaohongshu-prod-002", "index": 21, "port": 5021},
        {"name": "xiaohongshu-prod-003", "index": 22, "port": 5022},
    ]

    for config in containers:
        print(f"\n创建: {config['name']}")

        # 导入
        result = import_from_backup(
            SUPERSDK_URL,
            HOST_IP,
            config['name'],
            config['index'],
            STANDARD_BACKUP_NAME,
            config['port']
        )

        if result and result.get('code') == 200:
            print(f"✅ 导入成功")
            time.sleep(2)

            # 启动
            start_result = start_container(SUPERSDK_URL, HOST_IP, config['name'])
            if start_result and start_result.get('code') == 200:
                print(f"✅ 启动成功")
                print(f"连接: adb connect {HOST_IP}:{config['port']}")
            else:
                print(f"⚠️ 启动失败")
        else:
            print(f"❌ 导入失败")

        time.sleep(5)

    print("\n\n=== 完成 ===")
