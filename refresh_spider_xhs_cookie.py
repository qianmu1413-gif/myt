#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
SPIDER_ROOT = (PROJECT_ROOT.parent / "Spider_XHS").resolve()
RUN_LOGS = (PROJECT_ROOT / "run-logs").resolve()
QR_PATH = RUN_LOGS / "xhs-login-qr.png"
COOKIE_PATH = RUN_LOGS / "xhs-login-cookie.txt"


def _write_qr_png(verify_url: str) -> None:
    try:
        import qrcode
    except Exception:
        return
    RUN_LOGS.mkdir(parents=True, exist_ok=True)
    img = qrcode.make(verify_url)
    img.save(QR_PATH)


def _write_cookie(cookie: str) -> None:
    RUN_LOGS.mkdir(parents=True, exist_ok=True)
    COOKIE_PATH.write_text(cookie, encoding="utf-8")


async def _run(timeout_seconds: int) -> dict[str, object]:
    os.chdir(SPIDER_ROOT)
    sys.path.insert(0, str(SPIDER_ROOT))

    from apis.xhs_pc_apis import XHS_Apis
    from apis.xhs_pc_login_apis import XHSLoginApi

    login_api = XHSLoginApi()
    xhs_api = XHS_Apis()

    init_cookies = await login_api.xhsGenerateInitCookies(headless=False)
    success, msg, qr_data = await login_api.xhsGenerateQRcode(init_cookies)
    if not success:
        raise RuntimeError(f"生成二维码失败: {msg}")

    verify_url = str(qr_data.get("verify_url") or "").strip()
    qr_id = str(qr_data.get("qr_id") or "").strip()
    code = str(qr_data.get("code") or "").strip()
    cookies = qr_data.get("cookies") or {}
    if not verify_url or not qr_id or not code or not isinstance(cookies, dict):
        raise RuntimeError("二维码登录参数不完整")

    _write_qr_png(verify_url)
    print(json.dumps({
        "stage": "qr_ready",
        "verify_url": verify_url,
        "qr_png": str(QR_PATH),
        "timeout_seconds": timeout_seconds,
    }, ensure_ascii=False), flush=True)

    loops = max(1, timeout_seconds)
    cookies_str = None
    last_msg = "等待扫码"
    for _ in range(loops):
        ok, current_msg, payload = await login_api.xhsCheckQRCodeLogin(qr_id, code, cookies)
        last_msg = str(current_msg or last_msg)
        candidate = None
        if isinstance(payload, dict):
            candidate = payload.get("cookies_str")
        if ok and candidate:
            cookies_str = str(candidate).strip()
            break
        await asyncio.sleep(1)

    if not cookies_str:
        raise RuntimeError(f"二维码登录未完成: {last_msg}")

    _write_cookie(cookies_str)

    search_success, search_msg, search_json = xhs_api.search_note("朗云", cookies_str, page=1)
    search_code = search_json.get("code") if isinstance(search_json, dict) else None
    search_items = (((search_json.get("data") or {}).get("items")) if isinstance(search_json, dict) and isinstance(search_json.get("data"), dict) else []) or []

    return {
        "stage": "done",
        "cookie_file": str(COOKIE_PATH),
        "search_success": bool(search_success),
        "search_msg": str(search_msg),
        "search_code": search_code,
        "search_item_count": len(search_items),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="刷新 Spider_XHS 的网页登录 Cookie 并校验搜索权限")
    parser.add_argument("--timeout", type=int, default=180, help="等待扫码秒数，默认 180")
    args = parser.parse_args()

    result = asyncio.run(_run(max(30, int(args.timeout or 180))))
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
