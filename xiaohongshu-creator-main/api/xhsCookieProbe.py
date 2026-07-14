#!/usr/bin/env python3
import json
import os
import sqlite3
import sys
import tempfile
import time
from typing import Optional
from urllib.parse import urlparse
from pathlib import Path


COOKIE_HOST_KEYWORDS = ("rednote.com", "xiaohongshu.com")
REDNOTE_API_HOST_SUFFIX = "rednote.com"
CURL_CFFI_IMPERSONATES = ("chrome131", "chrome124")
CURL_CFFI_RETRY_ROUNDS = 4


def resolve_system_chrome_dir():
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Google" / "Chrome"
    if os.name == "nt":
        return home / "AppData" / "Local" / "Google" / "Chrome" / "User Data"
    return home / ".config" / "google-chrome"


def load_local_state_profiles(user_data_dir: Path):
    local_state_path = user_data_dir / "Local State"
    profiles = []
    if local_state_path.exists():
        try:
            data = json.loads(local_state_path.read_text("utf-8"))
            cache = data.get("profile", {}).get("info_cache", {})
            for dir_name, info in cache.items():
                profiles.append({
                    "dir_name": dir_name,
                    "display_name": info.get("name") or dir_name
                })
        except Exception:
            pass

    for entry in user_data_dir.iterdir():
        if entry.is_dir() and (entry.name == "Default" or entry.name.startswith("Profile ")):
            if not any(item["dir_name"] == entry.name for item in profiles):
                profiles.append({"dir_name": entry.name, "display_name": entry.name})

    return profiles


def count_matching_cookies(cookie_db: Path) -> int:
    if not cookie_db.exists():
        return -1
    fd, temp_path = tempfile.mkstemp(prefix="xhs-cookie-probe-", suffix=".sqlite")
    os.close(fd)
    try:
        Path(temp_path).write_bytes(cookie_db.read_bytes())
        conn = sqlite3.connect(temp_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            select count(*)
            from cookies
            where host_key like '%rednote.com%'
               or host_key like '%xiaohongshu.com%'
            """
        )
        row = cursor.fetchone()
        conn.close()
        return int(row[0] if row else 0)
    except Exception:
        return -1
    finally:
        try:
            os.remove(temp_path)
        except Exception:
            pass


def detect_best_profile(user_data_dir: Path, preferred_profile: str = ""):
    profiles = load_local_state_profiles(user_data_dir)
    if not profiles:
        return None

    if preferred_profile:
        for profile in profiles:
            if preferred_profile in (profile["dir_name"], profile["display_name"]):
                profile["cookie_count"] = count_matching_cookies(user_data_dir / profile["dir_name"] / "Cookies")
                return profile

    ranked = []
    for profile in profiles:
        profile["cookie_count"] = count_matching_cookies(user_data_dir / profile["dir_name"] / "Cookies")
        ranked.append(profile)

    ranked.sort(key=lambda item: item.get("cookie_count", -1), reverse=True)
    return ranked[0] if ranked else None


def build_cookie_string(cookie_file: Path, api_base_url: str = ""):
    try:
        import browser_cookie3
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"缺少 browser-cookie3 依赖：{exc}")

    jar = browser_cookie3.chrome(cookie_file=str(cookie_file))
    ranked: dict[str, dict] = {}
    names = []

    prefer_rednote = "rednote.com" in str(api_base_url or "").lower()

    def cookie_priority(domain: str) -> int:
        normalized = str(domain or "").lstrip(".").lower()
        if prefer_rednote:
            if normalized == "webapi.rednote.com":
                return 0
            if normalized == "www.rednote.com":
                return 1
            if normalized.endswith("rednote.com"):
                return 2
            if normalized == "edith.xiaohongshu.com":
                return 3
            if normalized == "www.xiaohongshu.com":
                return 4
            if normalized.endswith("xiaohongshu.com"):
                return 5
            return 9
        if normalized == "edith.xiaohongshu.com":
            return 0
        if normalized == "www.xiaohongshu.com":
            return 1
        if normalized.endswith("xiaohongshu.com"):
            return 2
        if normalized.endswith("rednote.com"):
            return 3
        return 9

    for item in jar:
        if not any(keyword in item.domain for keyword in COOKIE_HOST_KEYWORDS):
            continue
        record = {
            "name": item.name,
            "value": item.value,
            "domain": item.domain,
            "priority": cookie_priority(item.domain),
        }
        existing = ranked.get(item.name)
        if existing is None or record["priority"] < existing["priority"]:
            ranked[item.name] = record

    ordered = sorted(ranked.values(), key=lambda row: (row["priority"], row["name"]))
    parts = []
    for item in ordered:
        parts.append(f'{item["name"]}={item["value"]}')
        names.append(item["name"])

    return "; ".join(parts), sorted(set(names))


def mask_cookie(cookie: str) -> str:
    if not cookie:
        return ""
    cookie = cookie.strip()
    if len(cookie) <= 28:
        return f"{cookie[:4]}...{cookie[-4:]}"
    return f"{cookie[:16]} ... {cookie[-10:]}"


def _normalize_api_base_url(value: str) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return "https://edith.xiaohongshu.com"
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return "https://edith.xiaohongshu.com"
    return text


def _build_proxies(proxy_url: str):
    text = str(proxy_url or "").strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https", "socks4", "socks5", "socks5h"} or not parsed.netloc:
        return None
    return {"http": text, "https": text}


def _is_rednote_url(url: str) -> bool:
    try:
        host = str(urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return False
    return host == REDNOTE_API_HOST_SUFFIX or host.endswith(f".{REDNOTE_API_HOST_SUFFIX}")


def _rednote_headers(url: str, headers: Optional[dict]) -> dict:
    patched = dict(headers or {})
    try:
        host = str(urlparse(str(url or "")).netloc or "").lower()
    except Exception:
        host = ""
    if host:
        patched["authority"] = host
    patched["origin"] = "https://www.rednote.com"
    patched["referer"] = "https://www.rednote.com/explore"
    patched["sec-fetch-site"] = "same-site"
    return patched


def _install_rednote_request_adapter(api_base_url: str) -> str:
    if not _is_rednote_url(api_base_url):
        return ""
    try:
        from curl_cffi import requests as chrome_requests
        import requests as plain_requests
    except Exception:
        return ""

    class RednoteRequests:
        @staticmethod
        def get(url: str, **kwargs):
            return request_with_fingerprint("get", url, **kwargs)

        @staticmethod
        def post(url: str, **kwargs):
            return request_with_fingerprint("post", url, **kwargs)

    def request_with_fingerprint(method: str, url: str, **kwargs):
        if not _is_rednote_url(url):
            return getattr(plain_requests, method)(url, **kwargs)
        last_error = None
        for round_index in range(CURL_CFFI_RETRY_ROUNDS):
            for impersonate in CURL_CFFI_IMPERSONATES:
                try:
                    request_kwargs = dict(kwargs)
                    request_kwargs["headers"] = _rednote_headers(url, request_kwargs.get("headers"))
                    request_kwargs.setdefault("timeout", 30)
                    request_kwargs.setdefault("impersonate", impersonate)
                    return getattr(chrome_requests, method)(url, **request_kwargs)
                except Exception as exc:
                    last_error = exc
            if round_index < CURL_CFFI_RETRY_ROUNDS - 1:
                time.sleep(0.4)
        if last_error is not None:
            raise last_error
        raise RuntimeError("Rednote 请求适配器执行失败")

    try:
        import apis.xhs_pc_apis as xhs_module  # type: ignore

        xhs_module.requests = RednoteRequests()
    except Exception:
        return ""
    return "curl_cffi_chrome"


def _extract_note_id_and_token(item: dict):
    if not isinstance(item, dict):
        return "", ""
    note_card = item.get("note_card") or item.get("noteCard")
    if not isinstance(note_card, dict):
        note_card = item
    note_id = (
        item.get("id")
        or item.get("note_id")
        or item.get("noteId")
        or note_card.get("note_id")
        or note_card.get("noteId")
        or ""
    )
    xsec_token = (
        item.get("xsec_token")
        or item.get("xsecToken")
        or note_card.get("xsec_token")
        or note_card.get("xsecToken")
        or ""
    )
    return str(note_id or "").strip(), str(xsec_token or "").strip()


def run_spider_validation(spider_root: Path, cookie: str, api_base_url: str = "", proxy_url: str = ""):
    if not spider_root or not spider_root.exists():
        return {
            "ok": False,
            "message": "未找到 Spider_XHS 目录，跳过笔记抓取校验。"
        }

    sys.path.insert(0, str(spider_root))
    previous_cwd = Path.cwd()
    os.chdir(spider_root)
    try:
        try:
            from apis.xhs_pc_apis import XHS_Apis  # type: ignore
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Spider_XHS 导入失败：{exc}"
            }

        api = XHS_Apis()
        api.base_url = _normalize_api_base_url(api_base_url)
        request_adapter = _install_rednote_request_adapter(api.base_url)
        proxies = _build_proxies(proxy_url)

        self_success, self_msg, self_data = api.get_user_self_info2(cookie, proxies)
        if not self_success:
            return {
                "ok": False,
                "message": f"Cookie 自检失败：{self_msg}",
                "selfinfo_ok": False,
                "selfinfo_msg": self_msg
            }
        self_payload = self_data.get("data") or {} if isinstance(self_data, dict) else {}
        guest_mode = bool(self_payload.get("guest"))

        full_self_success, full_self_msg, full_self_data = api.get_user_self_info(cookie, proxies)

        search_probe_success, search_probe_msg, search_probe_data = api.search_note("测试", cookie, page=1, proxies=proxies)
        search_probe_code = search_probe_data.get("code") if isinstance(search_probe_data, dict) else None
        search_capable = bool(search_probe_success)
        search_items = []
        if isinstance(search_probe_data, dict):
            search_data = search_probe_data.get("data") or {}
            if isinstance(search_data, dict) and isinstance(search_data.get("items"), list):
                search_items = search_data.get("items") or []

        if search_capable and search_items:
            first = next((item for item in search_items if isinstance(item, dict)), {})
            note_id, xsec_token = _extract_note_id_and_token(first)
            detail_success = False
            detail_msg = ""
            title = ""
            note_url = ""
            if note_id and xsec_token:
                note_url = f"https://www.xiaohongshu.com/explore/{note_id}?xsec_token={xsec_token}&xsec_source=pc_feed"
                detail_success, detail_msg, detail_data = api.get_note_info(note_url, cookie, proxies)
                if isinstance(detail_data, dict):
                    data = detail_data.get("data") or {}
                    items = data.get("items") if isinstance(data, dict) else []
                    if isinstance(items, list) and items:
                        note_card = items[0].get("note_card") or {}
                        if isinstance(note_card, dict):
                            title = note_card.get("title") or ""
            capabilities = {
                "recommend_feed": False,
                "note_detail": bool(detail_success),
                "full_profile": bool(full_self_success),
                "keyword_search": True,
            }
            return {
                "ok": True,
                "message": "已通过当前 Chrome 登录态成功抓取 Rednote 关键词搜索。",
                "selfinfo_ok": True,
                "selfinfo_msg": self_msg,
                "full_selfinfo_ok": bool(full_self_success),
                "full_selfinfo_msg": full_self_msg,
                "guest": guest_mode,
                "authState": "guest" if guest_mode else ("limited" if not full_self_success and str(full_self_msg or "").strip() else "logged_in"),
                "capabilities": capabilities,
                "searchNoteOk": True,
                "searchNoteMsg": search_probe_msg,
                "searchNoteCode": search_probe_code,
                "note_fetch_ok": bool(detail_success),
                "note_fetch_msg": detail_msg,
                "note_url": note_url,
                "note_title": title,
                "user_id": self_payload.get("user_id"),
                "selfinfoDataKeys": sorted(self_payload.keys()),
                "fullSelfinfoDataKeys": sorted((full_self_data.get("data") or {}).keys()) if isinstance(full_self_data, dict) and isinstance(full_self_data.get("data"), dict) else [],
                "api_base_url": api.base_url,
                "proxy_configured": bool(proxies),
                "request_adapter": request_adapter or "requests",
            }

        channels_success, channels_msg, channels_data = api.get_homefeed_all_channel(cookie, proxies)
        if not channels_success:
            return {
                "ok": False,
                "message": f"首页推荐分类获取失败：{channels_msg}",
                "selfinfo_ok": True,
                "selfinfo_msg": self_msg,
                "authState": "guest" if guest_mode else "logged_in",
            }

        categories = []
        if isinstance(channels_data, dict):
            data = channels_data.get("data") or {}
            if isinstance(data, dict):
                categories = data.get("categories") or data.get("category_list") or data.get("items") or []

        category = "homefeed_recommend"
        if categories and isinstance(categories[0], dict):
            category = categories[0].get("id") or categories[0].get("category") or categories[0].get("name") or category

        recommend_success, recommend_msg, notes = api.get_homefeed_recommend_by_num(category, 1, cookie, proxies)
        if not recommend_success or not notes:
            return {
                "ok": False,
                "message": f"推荐流获取失败：{recommend_msg}",
                "selfinfo_ok": True,
                "selfinfo_msg": self_msg
            }

        first = notes[0]
        note_id = first.get("id") or first.get("note_id") or (first.get("note_card") or {}).get("note_id")
        xsec_token = first.get("xsec_token") or (first.get("note_card") or {}).get("xsec_token")
        if not note_id or not xsec_token:
            return {
                "ok": False,
                "message": "推荐流里没有拿到可用的 note_id / xsec_token",
                "selfinfo_ok": True,
                "selfinfo_msg": self_msg
            }

        note_url = f"https://www.xiaohongshu.com/explore/{note_id}?xsec_token={xsec_token}&xsec_source=pc_feed"
        detail_success, detail_msg, detail_data = api.get_note_info(note_url, cookie, proxies)
        if not detail_success:
            return {
                "ok": False,
                "message": f"笔记详情抓取失败：{detail_msg}",
                "selfinfo_ok": True,
                "selfinfo_msg": self_msg,
                "authState": "guest" if guest_mode else "logged_in",
                "note_url": note_url
            }

        items = []
        if isinstance(detail_data, dict):
            data = detail_data.get("data") or {}
            if isinstance(data, dict):
                items = data.get("items") or []

        title = ""
        if items:
            note_card = items[0].get("note_card") or {}
            if isinstance(note_card, dict):
                title = note_card.get("title") or ""

        capabilities = {
            "recommend_feed": True,
            "note_detail": True,
            "full_profile": bool(full_self_success),
            "keyword_search": search_capable,
        }
        auth_state = "guest" if guest_mode else "logged_in"
        if not full_self_success and not guest_mode and str(full_self_msg or "").strip():
            auth_state = "limited"

        message = "已通过当前 Chrome 登录态成功抓取 1 条笔记。"
        if guest_mode:
            message = "当前 Chrome 会话是访客态，可抓推荐流和详情，但无法走关键词搜索。"
        elif not search_capable:
            message = f"当前 Chrome 会话可抓推荐流和详情，但关键词搜索受限：{search_probe_msg}"

        return {
            "ok": True,
            "message": message,
            "selfinfo_ok": True,
            "selfinfo_msg": self_msg,
            "full_selfinfo_ok": bool(full_self_success),
            "full_selfinfo_msg": full_self_msg,
            "guest": guest_mode,
            "authState": auth_state,
            "capabilities": capabilities,
            "searchNoteOk": search_capable,
            "searchNoteMsg": search_probe_msg,
            "searchNoteCode": search_probe_code,
            "note_fetch_ok": True,
            "note_url": note_url,
            "note_title": title,
            "user_id": self_payload.get("user_id"),
            "selfinfoDataKeys": sorted(self_payload.keys()),
            "fullSelfinfoDataKeys": sorted((full_self_data.get("data") or {}).keys()) if isinstance(full_self_data, dict) and isinstance(full_self_data.get("data"), dict) else [],
            "api_base_url": api.base_url,
            "proxy_configured": bool(proxies),
            "request_adapter": request_adapter or "requests",
        }
    finally:
        os.chdir(previous_cwd)


def main():
    raw = sys.argv[1] if len(sys.argv) > 1 else "{}"
    payload = json.loads(raw)

    preferred_profile = str(payload.get("chromeProfileName") or "").strip()
    api_base_url = str(payload.get("apiBaseUrl") or "").strip()
    proxy_url = str(payload.get("proxyUrl") or "").strip()
    raw_spider_root = str(payload.get("spiderRoot") or "").strip()
    spider_root = Path(raw_spider_root).expanduser() if raw_spider_root else None
    if not spider_root or not spider_root.exists():
        guessed = Path.home() / "Downloads" / "Spider_XHS"
        spider_root = guessed if guessed.exists() else spider_root

    user_data_dir = resolve_system_chrome_dir()
    if not user_data_dir.exists():
        raise RuntimeError(f"未找到 Google Chrome 用户数据目录：{user_data_dir}")

    profile = detect_best_profile(user_data_dir, preferred_profile)
    if not profile:
        raise RuntimeError("未找到包含 rednote / xiaohongshu Cookie 的 Chrome Profile")

    cookie_file = user_data_dir / profile["dir_name"] / "Cookies"
    cookie, cookie_names = build_cookie_string(cookie_file, api_base_url=api_base_url)
    if not cookie:
        raise RuntimeError(f"未能从 {profile['dir_name']} 里解出可用 Cookie")

    validation = run_spider_validation(spider_root, cookie, api_base_url=api_base_url, proxy_url=proxy_url)

    result = {
        "success": bool(validation.get("ok")),
        "message": validation.get("message") or "Cookie 提取完成。",
        "cookie": cookie,
        "cookiePreview": mask_cookie(cookie),
        "profileDirName": profile["dir_name"],
        "profileDisplayName": profile.get("display_name") or profile["dir_name"],
        "cookieNames": cookie_names,
        "cookieNameCount": len(cookie_names),
        "validation": validation
    }
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({
            "success": False,
            "message": str(exc)
        }, ensure_ascii=False))
        sys.exit(1)
