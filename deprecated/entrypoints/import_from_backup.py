#!/usr/bin/env python3
"""
从备份文件导入创建魔云腾云机
"""
import requests
import json


def import_from_backup(
    supersdk_url: str,
    host_ip: str,
    new_name: str,
    index: int,
    backup_file: str,
    adb_port: int = None
):
    """
    从备份文件导入创建云机

    Args:
        supersdk_url: 超级SDK地址
        host_ip: 主机IP
        new_name: 新容器名称
        index: 容器索引
        backup_file: 备份文件路径(本地完整路径)
        adb_port: ADB端口(可选)

    Returns:
        导入结果
    """
    url = f"{supersdk_url}/dc_api/v1/import/{host_ip}/{new_name}/{index}"

    params = {
        "local": backup_file
    }

    if adb_port:
        params["rpa_port"] = adb_port

    print(f"正在从备份导入云机...")
    print(f"  主机IP: {host_ip}")
    print(f"  容器名称: {new_name}")
    print(f"  容器索引: {index}")
    print(f"  备份文件: {backup_file}")
    if adb_port:
        print(f"  ADB端口: {adb_port}")
    print()

    try:
        response = requests.get(url, params=params, timeout=120)
        response.raise_for_status()

        result = response.json()
        print("✅ 导入成功!")
        print(f"响应: {json.dumps(result, indent=2, ensure_ascii=False)}")

        return result

    except Exception as e:
        print(f"❌ 导入失败: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"响应内容: {e.response.text}")
        return None


def list_backup_files(supersdk_url: str):
    """
    列出可用的备份文件

    Args:
        supersdk_url: 超级SDK地址

    Returns:
        备份文件列表
    """
    url = f"{supersdk_url}/dc_api/v1/mgr_export_filelist/list"

    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        result = response.json()

        print("可用的备份文件:")
        for file in result.get('data', []):
            print(f"  - {file}")

        return result

    except Exception as e:
        print(f"获取备份文件列表失败: {e}")
        return None


if __name__ == "__main__":
    print("=== 魔云腾云机导入工具 ===\n")

    # 配置参数
    SUPERSDK_URL = "http://192.168.2.125:83"
    HOST_IP = "192.168.2.125"
    INDEX = 9  # 容器索引
    NEW_NAME = "xiaohongshu-from-backup-001"  # 新容器名称
    BACKUP_FILE = "25f09985202cf3031e2e776e1bf7a60a_1_1-8_backup"  # 备份文件名
    ADB_PORT = 5009  # ADB端口(可选)

    print("配置信息:")
    print(f"  超级SDK: {SUPERSDK_URL}")
    print(f"  主机IP: {HOST_IP}")
    print(f"  容器索引: {INDEX}")
    print(f"  容器名称: {NEW_NAME}")
    print(f"  备份文件: {BACKUP_FILE}")
    print(f"  ADB端口: {ADB_PORT}")
    print()

    # 选项1: 列出可用的备份文件
    print("选项1: 列出可用的备份文件")
    print("-" * 50)
    list_backup_files(SUPERSDK_URL)
    print()

    # 选项2: 从备份导入
    print("选项2: 从备份导入创建云机")
    print("-" * 50)

    result = import_from_backup(
        supersdk_url=SUPERSDK_URL,
        host_ip=HOST_IP,
        new_name=NEW_NAME,
        index=INDEX,
        backup_file=BACKUP_FILE,
        adb_port=ADB_PORT
    )

    if result and result.get('code') == 0:
        print("\n✅ 导入成功!")
        print(f"连接命令: adb connect {HOST_IP}:{ADB_PORT}")
        print(f"UIAutomator2: u2.connect('{HOST_IP}:{ADB_PORT}')")
    else:
        print("\n❌ 导入失败,请检查:")
        print("  1. 备份文件名是否正确")
        print("  2. 目标坑位是否已有在线云机在运行（已关机资源可保留）")
        print("  3. 当前端口是否与正在运行实例冲突")
