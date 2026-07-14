#!/usr/bin/env python3
"""
上传备份文件到魔云腾服务器并导入
"""
import requests
import os


def upload_backup_file(supersdk_url: str, local_file: str, remote_name: str = None):
    """
    上传备份文件到服务器

    Args:
        supersdk_url: 超级SDK地址
        local_file: 本地文件路径
        remote_name: 远程文件名(可选,默认使用本地文件名)

    Returns:
        上传结果
    """
    if not os.path.exists(local_file):
        print(f"❌ 文件不存在: {local_file}")
        return None

    if remote_name is None:
        remote_name = os.path.basename(local_file)

    # 去掉.tar后缀
    if remote_name.endswith('.tar'):
        remote_name = remote_name[:-4]

    file_size = os.path.getsize(local_file)
    print(f"准备上传文件:")
    print(f"  本地路径: {local_file}")
    print(f"  文件大小: {file_size / 1024 / 1024:.2f} MB")
    print(f"  远程名称: {remote_name}")
    print()

    # 注意: 魔云腾的上传API可能需要特定的格式
    # 这里尝试直接上传文件
    url = f"{supersdk_url}/dc_api/v1/upload_import_file"

    try:
        with open(local_file, 'rb') as f:
            files = {'file': (remote_name, f, 'application/x-tar')}

            print("正在上传...")
            response = requests.post(url, files=files, timeout=300)
            response.raise_for_status()

            result = response.json()
            print("✅ 上传成功!")
            print(f"响应: {result}")

            return result

    except Exception as e:
        print(f"❌ 上传失败: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"响应内容: {e.response.text}")
        return None


def import_from_uploaded_backup(
    supersdk_url: str,
    host_ip: str,
    new_name: str,
    index: int,
    backup_name: str
):
    """
    从已上传的备份文件导入

    Args:
        supersdk_url: 超级SDK地址
        host_ip: 主机IP
        new_name: 新容器名称
        index: 容器索引
        backup_name: 备份文件名

    Returns:
        导入结果
    """
    url = f"{supersdk_url}/dc_api/v1/import/{host_ip}/{new_name}/{index}"

    params = {
        "local": backup_name
    }

    print(f"正在从备份导入...")
    print(f"  备份文件: {backup_name}")
    print(f"  容器名称: {new_name}")
    print(f"  容器索引: {index}")
    print()

    try:
        response = requests.get(url, params=params, timeout=180)
        response.raise_for_status()

        result = response.json()
        print("✅ 导入成功!")
        print(f"响应: {result}")

        return result

    except Exception as e:
        print(f"❌ 导入失败: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"响应内容: {e.response.text}")
        return None


if __name__ == "__main__":
    print("=== 魔云腾备份上传导入工具 ===\n")

    # 配置参数
    SUPERSDK_URL = "http://192.168.2.125:83"
    HOST_IP = "192.168.2.125"
    LOCAL_FILE = "/Users/qian/Downloads/25f09985202cf3031e2e776e1bf7a60a_1_1-8_backup.tar"
    BACKUP_NAME = "25f09985202cf3031e2e776e1bf7a60a_1_1-8_backup"
    NEW_NAME = "xiaohongshu-from-upload-001"
    INDEX = 10

    print("配置信息:")
    print(f"  本地文件: {LOCAL_FILE}")
    print(f"  备份名称: {BACKUP_NAME}")
    print(f"  新容器名: {NEW_NAME}")
    print(f"  容器索引: {INDEX}")
    print()

    # 步骤1: 上传备份文件
    print("步骤1: 上传备份文件")
    print("-" * 50)
    upload_result = upload_backup_file(SUPERSDK_URL, LOCAL_FILE, BACKUP_NAME)

    if not upload_result:
        print("\n提示: 如果上传失败,可能需要:")
        print("  1. 使用SCP/SFTP手动上传到服务器的 /usr/local/myt_sdk/backup/ 目录")
        print("  2. 或者使用复制容器的方式(copy_container.py)")
        exit(1)

    print()

    # 步骤2: 从备份导入
    print("步骤2: 从备份导入创建容器")
    print("-" * 50)
    import_result = import_from_uploaded_backup(
        SUPERSDK_URL,
        HOST_IP,
        NEW_NAME,
        INDEX,
        BACKUP_NAME
    )

    if import_result and import_result.get('code') in [0, 200]:
        print("\n✅ 导入成功!")
        print(f"连接命令: adb connect {HOST_IP}:500{INDEX}")
    else:
        print("\n❌ 导入失败")
