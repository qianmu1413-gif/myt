#!/usr/bin/env python3
"""
采集当前已登录小红书账号的关键信息并写入报表。

用法:
    python3 xiaohongshu_collect_account_info.py <云机IP> <ADB端口> [注册手机号]

示例:
    python3 xiaohongshu_collect_account_info.py 192.168.2.125 30301
    python3 xiaohongshu_collect_account_info.py 192.168.2.125 30301 +351912345678 --country portugal --service qf
"""

import argparse
import os

from xiaohongshu_account_tracker import collect_and_store_account_record
from xiaohongshu_mobile_common import connect_device, log


def build_parser():
    parser = argparse.ArgumentParser(description="采集当前已登录小红书账号信息")
    parser.add_argument("cloud_ip", help="云机 IP")
    parser.add_argument("adb_port", help="ADB 端口")
    parser.add_argument("registration_phone", nargs="?", default=None, help="注册手机号，可留空")
    parser.add_argument("--order-id", dest="order_id", default=None, help="灰熊订单号")
    parser.add_argument("--sms-code", dest="sms_code", default=None, help="本次注册使用的短信验证码")
    parser.add_argument("--country", default=None, help="接码国家，如 portugal / australia")
    parser.add_argument("--service", default=None, help="接码服务代码，如 qf / xgu")
    parser.add_argument("--product", default="redbook", help="产品名，默认 redbook")
    parser.add_argument("--expected-xhs-user-id", default=None, help="已知小红书号，当前页没展示时可用于补齐")
    parser.add_argument("--allow-partial-profile", action="store_true", help="允许仅凭昵称+已知手机号/小红书号回写")
    parser.add_argument("--no-backend-sync", action="store_true", help="只写本地报表，不同步后端数据库")
    return parser


def main():
    args = build_parser().parse_args()
    d, device_addr = connect_device(args.cloud_ip, args.adb_port)
    log(f"已连接云机: {device_addr}")

    should_sync_backend = not args.no_backend_sync and bool((args.registration_phone or "").strip())
    result = collect_and_store_account_record(
        d=d,
        cloud_ip=args.cloud_ip,
        adb_port=args.adb_port,
        registration_phone=args.registration_phone,
        order_id=args.order_id,
        sms_code=args.sms_code,
        country=args.country,
        service=args.service,
        product=args.product,
        script_name=os.path.basename(__file__),
        sync_backend=should_sync_backend,
        expected_xhs_user_id=args.expected_xhs_user_id,
        allow_partial_profile=args.allow_partial_profile,
    )

    record = result["record"]
    log("采集完成")
    log(f"昵称: {record.get('nickname') or '--'}")
    log(f"小红书号: {record.get('xhs_user_id') or '--'}")
    log(f"接码手机号: {record.get('registration_phone') or '--'}")
    log(f"云机地址: {record.get('device_addr')}")
    log(f"CSV: {result['csv_path']}")
    log(f"JSONL: {result['jsonl_path']}")
    if result.get("backend_synced"):
        log(f"后端账号ID: {result.get('backend_account_id')}")
    elif result.get("backend_error"):
        log(f"后端同步说明: {result['backend_error']}")


if __name__ == "__main__":
    main()
