#!/usr/bin/env python3
"""
创建全新的vivo云机并配置完整环境
使用最新vivo旗舰机型（X200系列）
"""
import sys
import os
import asyncio
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

from app.services.moyunteng_super_sdk import MoyuntengSuperSDK
from app.services.vivo_device_generator import generate_vivo_device_info, print_device_info
from app.services.moyunteng_api import MoyuntengAPIClient
from loguru import logger


def apply_vivo_device_info(host_ip: str, adb_port: int, device_info: dict) -> bool:
    """
    将vivo设备信息应用到云机

    Args:
        host_ip: 云机IP地址
        adb_port: ADB端口
        device_info: vivo设备信息字典

    Returns:
        是否成功
    """
    api = MoyuntengAPIClient(ip=host_ip, port=adb_port)

    try:
        logger.info(f"开始应用vivo设备信息到 {host_ip}:{adb_port}")

        # 1. 更新指纹信息（IMEI、IMSI、ICCID等）
        logger.info("步骤 1/4: 更新设备指纹信息...")
        fingerprint_result = api.update_fingerprint(device_info["fingerprint"])
        if fingerprint_result.get("code") != 200:
            logger.error(f"更新指纹失败: {fingerprint_result}")
            return False
        logger.success("✓ 指纹信息更新成功")

        # 2. 更新设备属性（机型、品牌、Android版本等）
        logger.info("步骤 2/4: 更新设备属性...")

        # 转换为API需要的格式
        device_props_api = []
        for idx, prop in enumerate(device_info["device_props"]):
            device_props_api.append({
                "id": idx,
                "name": "PropRw",
                "description": prop["key"],
                "value": prop["value"]
            })

        props_result = api.update_device_info(device_props_api)
        if props_result.get("code") != 200:
            logger.error(f"更新设备属性失败: {props_result}")
            return False
        logger.success("✓ 设备属性更新成功")

        # 3. 设置语言和国家
        logger.info("步骤 3/4: 设置语言和国家...")
        lang_result = api.set_language_and_country("zh", "CN")
        if lang_result.get("code") != 200:
            logger.warning(f"设置语言失败: {lang_result}")
        else:
            logger.success("✓ 语言和国家设置成功")

        # 4. 设置GPS位置
        logger.info("步骤 4/4: 设置GPS位置...")
        location_result = api.set_location(
            device_info["fingerprint"]["lat"],
            device_info["fingerprint"]["lon"]
        )
        if location_result.get("code") != 200:
            logger.warning(f"设置位置失败: {location_result}")
        else:
            logger.success("✓ GPS位置设置成功")

        logger.success(f"✅ vivo设备信息应用完成！")
        return True

    except Exception as e:
        logger.error(f"应用设备信息时出错: {str(e)}")
        import traceback
        traceback.print_exc()
        return False

    finally:
        api.close()


async def create_vivo_cloud_machine(
    supersdk_url: str,
    image_name: str,
    container_name: str,
    host_ip: str,
    cpu: int = 2,
    memory: int = 4096,
    disk: int = 20,
    port: int = 10001,
    vnc_port: int = 5901,
    auto_apply_device_info: bool = True
):
    """
    创建vivo云机并配置完整环境

    Args:
        supersdk_url: 超级SDK服务器地址
        image_name: 镜像名称
        container_name: 容器名称
        host_ip: 主机IP
        cpu: CPU核心数
        memory: 内存大小(MB)
        disk: 磁盘大小(GB)
        port: ADB端口
        vnc_port: VNC端口
        auto_apply_device_info: 是否自动应用设备信息
    """
    # 生成vivo设备信息
    logger.info("生成vivo设备信息...")
    device_info = generate_vivo_device_info(prefer_flagship=True)
    print_device_info(device_info)

    # 创建云机
    sdk = MoyuntengSuperSDK(base_url=supersdk_url)

    try:
        container_config = {
            "name": container_name,
            "image": image_name,
            "cpu": cpu,
            "memory": memory,
            "disk": disk,
            "port": port,
            "vnc_port": vnc_port,
        }

        logger.info("=" * 60)
        logger.info("开始创建vivo云机")
        logger.info("=" * 60)
        logger.info(f"镜像: {image_name}")
        logger.info(f"名称: {container_name}")
        logger.info(f"机型: {device_info['summary']['机型']}")
        logger.info(f"配置: CPU={cpu}核, 内存={memory}MB, 磁盘={disk}GB")
        logger.info(f"端口: ADB={port}, VNC={vnc_port}")
        logger.info("=" * 60)

        result = await sdk.create_container(container_config)

        logger.success("✅ 云机创建成功！")
        logger.info(f"容器ID: {result.get('container_id', 'N/A')}")
        logger.info(f"连接地址: {result.get('ip', host_ip)}:{result.get('port', port)}")
        logger.info(f"VNC地址: {result.get('ip', host_ip)}:{result.get('vnc_port', vnc_port)}")

        # 应用vivo设备信息
        if auto_apply_device_info:
            logger.info("\n等待云机启动完成...")
            time.sleep(30)

            logger.info("\n开始应用vivo设备信息...")
            actual_ip = result.get('ip', host_ip)
            actual_port = result.get('port', port)

            success = apply_vivo_device_info(actual_ip, actual_port, device_info)

            if success:
                logger.success("\n" + "=" * 60)
                logger.success("🎉 vivo云机创建并配置完成！")
                logger.success("=" * 60)
                logger.success(f"机型: {device_info['summary']['机型']}")
                logger.success(f"IMEI: {device_info['summary']['IMEI']}")
                logger.success(f"序列号: {device_info['summary']['序列号']}")
                logger.success(f"运营商: {device_info['summary']['运营商']}")
                logger.success(f"城市: {device_info['summary']['城市']}")
                logger.success(f"连接: adb connect {actual_ip}:{actual_port}")
                logger.success("=" * 60)
            else:
                logger.error("设备信息应用失败，请手动配置")

        return result

    except Exception as e:
        logger.error(f"❌ 创建失败: {e}")
        import traceback
        traceback.print_exc()
        return None

    finally:
        await sdk.close()


async def main():
    """主函数"""
    logger.info("=" * 60)
    logger.info("🚀 vivo云机创建工具")
    logger.info("=" * 60)

    # ==================== 配置参数 ====================
    # 请根据实际情况修改以下参数

    SUPERSDK_URL = "http://192.168.1.100:8080"  # 超级SDK服务器地址
    IMAGE_NAME = "android_base_image"  # 基础镜像名称
    CONTAINER_NAME = f"vivo-x200-{int(time.time())}"  # 容器名称（自动添加时间戳）
    HOST_IP = "192.168.1.100"  # 主机IP
    ADB_PORT = 10001  # ADB端口（确保不冲突）
    VNC_PORT = 5901  # VNC端口

    # 资源配置
    CPU = 2  # CPU核心数
    MEMORY = 4096  # 内存(MB)
    DISK = 20  # 磁盘(GB)

    # 是否自动应用设备信息
    AUTO_APPLY_DEVICE_INFO = True

    # ==================== 执行创建 ====================

    logger.info("\n配置信息:")
    logger.info(f"  超级SDK: {SUPERSDK_URL}")
    logger.info(f"  镜像: {IMAGE_NAME}")
    logger.info(f"  容器名: {CONTAINER_NAME}")
    logger.info(f"  主机IP: {HOST_IP}")
    logger.info(f"  ADB端口: {ADB_PORT}")
    logger.info(f"  VNC端口: {VNC_PORT}")
    logger.info(f"  自动配置: {'是' if AUTO_APPLY_DEVICE_INFO else '否'}")
    logger.info("")

    result = await create_vivo_cloud_machine(
        supersdk_url=SUPERSDK_URL,
        image_name=IMAGE_NAME,
        container_name=CONTAINER_NAME,
        host_ip=HOST_IP,
        cpu=CPU,
        memory=MEMORY,
        disk=DISK,
        port=ADB_PORT,
        vnc_port=VNC_PORT,
        auto_apply_device_info=AUTO_APPLY_DEVICE_INFO
    )

    if result:
        logger.success("\n✅ 全部完成！")
    else:
        logger.error("\n❌ 创建失败，请检查日志")


if __name__ == "__main__":
    logger.info("\n⚠️  使用前请注意:")
    logger.info("1. 确保超级SDK服务器正在运行")
    logger.info("2. 修改脚本中的 SUPERSDK_URL 为实际地址")
    logger.info("3. 修改 IMAGE_NAME 为实际的镜像名称")
    logger.info("4. 确保端口号不与现有容器冲突")
    logger.info("5. 创建完成后会自动应用vivo X200系列设备信息")
    logger.info("")

    response = input("是否继续创建? (y/n): ")
    if response.lower() != 'y':
        logger.info("已取消")
        sys.exit(0)

    asyncio.run(main())
