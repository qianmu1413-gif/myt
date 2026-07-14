#!/usr/bin/env python3
"""
使用标准备份批量创建容器
"""
import requests
import time


def import_from_backup(supersdk_url, host_ip, new_name, index, backup_name, adb_port=None):
    """从标准备份导入"""
    url = f"{supersdk_url}/dc_api/v1/import/{host_ip}/{new_name}/{index}"
    params = {
        "local": backup_name
    }

    # 只有指定了端口才添加rpa_port参数
    if adb_port:
        params["rpa_port"] = adb_port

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
    print("=== 批量创建云机(从标准备份) ===\n")

    SUPERSDK_URL = "http://192.168.2.125:83"
    HOST_IP = "192.168.2.125"

    # 使用标准备份
    BACKUP_NAME = "xiaohongshu_standard_backup"

    # 批量创建配置 (使用索引1-3,不指定port使用源镜像的默认端口)
    containers = [
        {"name": "xiaohongshu-prod-001", "index": 1, "port": None},
        {"name": "xiaohongshu-prod-002", "index": 2, "port": None},
        {"name": "xiaohongshu-prod-003", "index": 3, "port": None},
    ]

    print(f"备份文件: {BACKUP_NAME}")
    print(f"将创建 {len(containers)} 个容器\n")

    for i, config in enumerate(containers, 1):
        print(f"\n[{i}/{len(containers)}] 创建: {config['name']}")
        print("-" * 50)

        # 导入
        result = import_from_backup(
            SUPERSDK_URL,
            HOST_IP,
            config['name'],
            config['index'],
            BACKUP_NAME,
            config['port']
        )

        if result and result.get('code') == 200:
            print(f"✅ 导入成功")

            # 等待2秒
            time.sleep(2)

            # 启动
            print(f"正在启动...")
            start_result = start_container(SUPERSDK_URL, HOST_IP, config['name'])

            if start_result and start_result.get('code') == 200:
                print(f"✅ 启动成功")
                print(f"连接: adb connect {HOST_IP}:50{config['index']:02d}")
            else:
                print(f"⚠️ 启动失败,容器可能需要手动启动")
                print(f"提示: 导入后的容器默认为关机状态")
        else:
            print(f"❌ 导入失败")
            if result:
                print(f"错误信息: {result.get('message', '')}")

        # 间隔5秒再创建下一个
        if i < len(containers):
            time.sleep(5)

    print("\n\n=== 完成 ===")
