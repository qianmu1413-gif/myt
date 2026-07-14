#!/usr/bin/env python3
"""
CTF 槽位预热脚本：
对指定槽位的 running 云机，按顺序执行：
1. 强制切到指定机型
2. 等待 API/ADB 就绪
3. 执行一键新机（V3 官方随机设备信息：同步 modifydev?cmd=2，异步 modifydev?cmd=2&isasync=true）
4. 再次等待 API/ADB 就绪

用途：
- 避免 7 槽位并发时同时触发切机型/一键新机导致宿主机和 ADB 抖动
- 让后续批量注册只做“注册”，不再重复做设备指纹切换
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402


def _extract_host_port(item: Dict[str, Any], container_port: str) -> int | None:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def _summarize(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "status": item.get("status"),
        "slot_index": item.get("indexNum"),
        "modelPath": item.get("modelPath"),
        "runtimeIp": item.get("ip"),
        "apiPort": _extract_host_port(item, "3001/tcp") or _extract_host_port(item, "9082/tcp"),
        "adbPort": _extract_host_port(item, "5555/tcp"),
    }


def _pick_slot_item(items: List[Dict[str, Any]], slot: int, template_name: str | None = None) -> Dict[str, Any]:
    slot_items = [item for item in items if int(item.get("indexNum") or 0) == slot]
    if not slot_items:
        raise RuntimeError(f"槽位 {slot} 没有任何云机")
    template_name = str(template_name or "").strip()

    slot_items.sort(
        key=lambda item: (
            1 if str(item.get("status") or "").lower() == "running" else 0,
            1 if str(item.get("name") or "").strip() != template_name else 0,
            str(item.get("name") or ""),
        ),
        reverse=True,
    )
    return slot_items[0]


async def _wait_ready(pipeline: XHSRegistrationPipeline, target: Dict[str, Any], *, timeout_seconds: int) -> Dict[str, Any]:
    return await pipeline._wait_for_device_ready(  # noqa: SLF001
        target,
        {
            "device_ready_timeout_seconds": timeout_seconds,
            "device_ready_check_interval_seconds": 5,
            "device_restart_attempts": 1,
        },
        allow_restart=True,
        require_host_adb=True,
    )


async def _run_one_click_with_retries(
    pipeline: XHSRegistrationPipeline,
    target: Dict[str, Any],
    *,
    attempts: int,
    wait_after_failure: int,
    baseline_snapshot: Dict[str, Any] | None = None,
    verify_timeout: int = 45,
    verify_poll: float = 3.0,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    for attempt in range(1, attempts + 1):
        before_snapshot = dict(baseline_snapshot or {})
        if not before_snapshot:
            before_result = await asyncio.to_thread(pipeline._capture_one_click_identity_snapshot_sync, target)  # noqa: SLF001
            if not before_result.get("success"):
                errors.append({"attempt": attempt, "stage": "before_snapshot", "result": before_result})
                await asyncio.sleep(wait_after_failure)
                continue
            before_snapshot = dict(before_result.get("snapshot") or {})
        result = await asyncio.to_thread(pipeline._perform_one_click_new_device_sync, target)  # noqa: SLF001
        if result.get("success"):
            deadline = time.monotonic() + max(5, verify_timeout)
            last_after: Dict[str, Any] = {}
            last_diff: Dict[str, Any] = {}
            while time.monotonic() < deadline:
                after_result = await asyncio.to_thread(pipeline._capture_one_click_identity_snapshot_sync, target)  # noqa: SLF001
                if after_result.get("success"):
                    last_after = dict(after_result.get("snapshot") or {})
                    last_diff = pipeline._diff_one_click_identity(before_snapshot, last_after)  # noqa: SLF001
                    if last_diff.get("success"):
                        return {
                            "success": True,
                            "attempt": attempt,
                            "result": result,
                            "before_snapshot": before_snapshot,
                            "after_snapshot": last_after,
                            "identity_diff": last_diff,
                            "errors": errors,
                        }
                await asyncio.sleep(max(1.0, verify_poll))
            errors.append({
                "attempt": attempt,
                "stage": "identity_verify",
                "result": result,
                "before_snapshot": before_snapshot,
                "after_snapshot": last_after,
                "identity_diff": last_diff,
            })
            await asyncio.sleep(wait_after_failure)
            continue
        errors.append({"attempt": attempt, "result": result})
        await asyncio.sleep(wait_after_failure)
    return {"success": False, "errors": errors}


async def main() -> None:
    parser = argparse.ArgumentParser(description="对 CTF 槽位顺序执行指定机型+一键新机预热")
    parser.add_argument("--host-api-url", default=os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000"))
    parser.add_argument("--host-ip", default=os.environ.get("MYT_HOST_IP", "192.168.2.125"))
    parser.add_argument("--slots", default="1,2,3,4,5,6,7")
    parser.add_argument("--target-model", default="SM-S9260_v9")
    parser.add_argument("--template-cloud-name", default="1774959462102_1_xhs")
    parser.add_argument("--ready-timeout", type=int, default=240)
    parser.add_argument("--one-click-attempts", type=int, default=4)
    parser.add_argument("--one-click-failure-wait", type=int, default=12)
    parser.add_argument("--one-click-verify-timeout", type=int, default=45)
    parser.add_argument("--one-click-verify-poll", type=float, default=3.0)
    parser.add_argument("--skip-one-click", action="store_true")
    args = parser.parse_args()

    # 先统一拉起 adb server，避免并发探针时重复启动抢占 5037。
    subprocess.run(["adb", "start-server"], capture_output=True, text=True)

    slots = []
    for raw in str(args.slots or "").split(","):
        raw = raw.strip()
        if not raw:
            continue
        value = int(raw)
        if not 1 <= value <= 7:
            raise ValueError(f"槽位 {value} 不在允许范围内（仅支持 1-7）")
        if value not in slots:
            slots.append(value)

    host_api = MoyuntengHostAPI(args.host_api_url, timeout=max(args.ready_timeout, 120))
    pipeline = XHSRegistrationPipeline(db=None, event_callback=None)
    results = []
    try:
        payload = await host_api.list_android_clouds()
        items = host_api.extract_items(payload)
        for slot in slots:
            item = _pick_slot_item(items, slot, template_name=args.template_cloud_name)
            summary = _summarize(item)
            if str(summary.get("status") or "").lower() != "running":
                start_result = await host_api.start_android_cloud(summary["name"])
                if not host_api.is_success(start_result):
                    raise RuntimeError(start_result.get("message") or start_result.get("error") or f"槽位 {slot} 启动失败")
                started = await host_api.wait_for_cloud(summary["name"], desired_status="running", timeout=args.ready_timeout)
                if not started:
                    raise RuntimeError(f"槽位 {slot} 启动后未进入 running")
                item = started
                summary = _summarize(item)
            target = {
                "device_name": summary["name"],
                "host_ip": args.host_ip,
                "runtime_ip": summary.get("runtimeIp"),
                "api_port": summary["apiPort"],
                "adb_port": summary["adbPort"],
                "api_version": "v3",
                "v3_bridged_mode": False,
                "cloud": summary,
            }
            print(f"[preflight] 槽位 {slot} -> {summary['name']}", flush=True)

            baseline_snapshot_result = await asyncio.to_thread(  # noqa: SLF001
                pipeline._capture_one_click_identity_snapshot_sync,
                target,
            )
            baseline_snapshot = dict(baseline_snapshot_result.get("snapshot") or {}) if baseline_snapshot_result.get("success") else {}

            switch_result = await host_api.switch_android_model(summary["name"], local_model=args.target_model)
            if not host_api.is_success(switch_result):
                raise RuntimeError(switch_result.get("message") or switch_result.get("error") or f"槽位 {slot} 切机型失败")

            ready_after_switch = await _wait_ready(pipeline, target, timeout_seconds=args.ready_timeout)
            if not ready_after_switch.get("success"):
                raise RuntimeError(ready_after_switch.get("error") or f"槽位 {slot} 切机型后未就绪")

            transition_snapshot: Dict[str, Any] = {}
            transition_diff: Dict[str, Any] = {}
            if baseline_snapshot:
                verify_deadline = time.monotonic() + max(5, args.one_click_verify_timeout)
                while time.monotonic() < verify_deadline:
                    transition_snapshot_result = await asyncio.to_thread(  # noqa: SLF001
                        pipeline._capture_one_click_identity_snapshot_sync,
                        target,
                    )
                    if transition_snapshot_result.get("success"):
                        transition_snapshot = dict(transition_snapshot_result.get("snapshot") or {})
                        transition_diff = pipeline._diff_one_click_identity(baseline_snapshot, transition_snapshot)  # noqa: SLF001
                        if transition_diff.get("success"):
                            break
                    await asyncio.sleep(max(1.0, args.one_click_verify_poll))

            if args.skip_one_click:
                one_click_result = {
                    "success": bool(transition_diff.get("success")),
                    "skipped": True,
                    "reason": "manual_skip",
                    "message": (
                        "按参数跳过设备侧一键新机；切机型身份校验已通过"
                        if transition_diff.get("success")
                        else "按参数跳过设备侧一键新机；但切机型身份校验未通过"
                    ),
                    "before_snapshot": baseline_snapshot,
                    "after_snapshot": transition_snapshot,
                    "identity_diff": transition_diff,
                }
                if not one_click_result["success"]:
                    raise RuntimeError(f"槽位 {slot} 切机型后身份变化不足: {json.dumps(one_click_result, ensure_ascii=False)}")
                ready_after_one_click = ready_after_switch
            elif transition_diff.get("success"):
                one_click_result = {
                    "success": True,
                    "skipped": True,
                    "reason": "switch_model_identity_refresh",
                    "message": "切机型已完成核心身份刷新，跳过额外随机设备接口",
                    "before_snapshot": baseline_snapshot,
                    "after_snapshot": transition_snapshot,
                    "identity_diff": transition_diff,
                }
                ready_after_one_click = ready_after_switch
            else:
                one_click_result = await _run_one_click_with_retries(
                    pipeline,
                    target,
                    attempts=args.one_click_attempts,
                    wait_after_failure=args.one_click_failure_wait,
                    baseline_snapshot=baseline_snapshot,
                    verify_timeout=args.one_click_verify_timeout,
                    verify_poll=args.one_click_verify_poll,
                )
                if not one_click_result.get("success"):
                    raise RuntimeError(f"槽位 {slot} 一键新机失败: {json.dumps(one_click_result, ensure_ascii=False)}")
                if one_click_result.get("result", {}).get("skipped"):
                    print(
                        json.dumps(
                            {
                                "slot": slot,
                                "name": summary["name"],
                                "status": "skip_one_click",
                                "reason": one_click_result["result"].get("reason"),
                                "message": one_click_result["result"].get("message"),
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )

                ready_after_one_click = await _wait_ready(pipeline, target, timeout_seconds=args.ready_timeout)
                if not ready_after_one_click.get("success"):
                    raise RuntimeError(ready_after_one_click.get("error") or f"槽位 {slot} 一键新机后未就绪")

            record = {
                "slot": slot,
                "cloud": summary,
                "switch_result": switch_result,
                "ready_after_switch": ready_after_switch,
                "one_click_result": one_click_result,
                "ready_after_one_click": ready_after_one_click,
            }
            results.append(record)
            print(json.dumps({"slot": slot, "name": summary["name"], "status": "ok"}, ensure_ascii=False), flush=True)
    finally:
        await host_api.close()

    print(json.dumps({"success": True, "count": len(results), "results": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
