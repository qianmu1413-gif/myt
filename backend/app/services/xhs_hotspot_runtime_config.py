from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, unquote, urlparse

import requests
from curl_cffi import requests as curl_requests

from app.config import PROJECT_DIR, get_settings


SETTINGS_FILE = PROJECT_DIR / "run-logs" / "settings" / "xhs_hotspot_runtime.json"
ALLOWED_PROXY_SCHEMES = {"http", "https", "socks4", "socks5", "socks5h"}
ALLOWED_SEARCH_STRATEGIES = {"api"}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _mask_secret(value: Any) -> str:
    text = _clean(value)
    if not text:
        return ""
    if len(text) <= 8:
        return f"{text[:2]}***{text[-2:]}"
    return f"{text[:4]}***{text[-4:]}"


def _mask_proxy_url(value: Any) -> str:
    text = _clean(value)
    if not text:
        return ""
    parsed = urlparse(text)
    if not parsed.hostname:
        return _mask_secret(text)
    auth = ""
    if parsed.username:
        auth = _mask_secret(unquote(parsed.username))
        if parsed.password:
            auth = f"{auth}:{_mask_secret(unquote(parsed.password))}"
        auth = f"{auth}@"
    host = parsed.hostname
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{auth}{host}{port}"


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    text = _clean(value).lower()
    if text in {"1", "true", "yes", "on", "y"}:
        return True
    if text in {"0", "false", "no", "off", "n"}:
        return False
    return default


def _coerce_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        number = int(float(str(value).strip()))
    except Exception:
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _preserve_secret_field(raw: dict[str, Any], field: str, current: Any, *, clear_field: str | None = None) -> str:
    if clear_field and _coerce_bool(raw.get(clear_field), False):
        return ""
    if field not in raw:
        return _clean(current)
    value = _clean(raw.get(field))
    return value or _clean(current)


def _normalize_proxy_url(value: Any) -> str:
    text = _clean(value)
    if not text:
        return ""
    parsed = urlparse(text if "://" in text else f"socks5h://{text}")
    if parsed.scheme not in ALLOWED_PROXY_SCHEMES or not parsed.netloc:
        return ""
    scheme = "socks5h" if parsed.scheme == "socks5" else parsed.scheme
    return parsed._replace(scheme=scheme).geturl()


class XHSHotspotRuntimeConfig:
    _cache: dict[str, Any] = {}

    @classmethod
    def _read_raw(cls) -> dict[str, Any]:
        try:
            stat = SETTINGS_FILE.stat()
        except FileNotFoundError:
            cls._cache = {}
            return {}
        cached = cls._cache
        if cached.get("mtime") == stat.st_mtime:
            return dict(cached.get("payload") or {})
        try:
            payload = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        cls._cache = {"mtime": stat.st_mtime, "payload": payload}
        return dict(payload)

    @staticmethod
    def _is_project_local_path(value: Any) -> bool:
        text = _clean(value)
        if not text:
            return False
        try:
            path = Path(text).expanduser().resolve()
            root = PROJECT_DIR.resolve()
            return path == root or root in path.parents
        except Exception:
            return False

    @staticmethod
    def _is_valid_spider_root(value: Any) -> bool:
        text = _clean(value)
        if not text:
            return False
        try:
            root = Path(text).expanduser().resolve()
            return root.is_dir() and (root / "apis" / "xhs_pc_apis.py").is_file()
        except Exception:
            return False

    @staticmethod
    def _proxy_parts_from_url(proxy_url: str) -> dict[str, Any]:
        parsed = urlparse(_normalize_proxy_url(proxy_url))
        if parsed.scheme not in ALLOWED_PROXY_SCHEMES or not parsed.hostname:
            return {}
        return {
            "proxy_enabled": True,
            "proxy_type": parsed.scheme,
            "proxy_host": parsed.hostname,
            "proxy_port": parsed.port or "",
            "proxy_username": unquote(parsed.username or ""),
            "proxy_password": unquote(parsed.password or ""),
        }

    @staticmethod
    def _build_proxy_url(config: dict[str, Any], fallback: str = "", *, preserve_raw_url: bool = True) -> str:
        raw_url = _normalize_proxy_url(config.get("proxy_url"))
        if preserve_raw_url and raw_url:
            return raw_url

        enabled = _coerce_bool(config.get("proxy_enabled"), bool(fallback))
        host = _clean(config.get("proxy_host"))
        port = _coerce_int(config.get("proxy_port"), 0, minimum=0, maximum=65535)
        if not enabled or not host or not port:
            return "" if not enabled else _clean(fallback)

        scheme = _clean(config.get("proxy_type") or "socks5h").lower()
        if scheme == "socks5":
            scheme = "socks5h"
        if scheme not in ALLOWED_PROXY_SCHEMES:
            scheme = "socks5h"

        username = _clean(config.get("proxy_username"))
        password = _clean(config.get("proxy_password"))
        auth = ""
        if username:
            auth = quote(username, safe="")
            if password:
                auth = f"{auth}:{quote(password, safe='')}"
            auth = f"{auth}@"
        return f"{scheme}://{auth}{host}:{port}"

    @classmethod
    def defaults(cls) -> dict[str, Any]:
        settings = get_settings()
        proxy_parts = cls._proxy_parts_from_url(settings.XHS_HOTSPOT_PROXY_URL)
        return {
            "hotspot": {
                "spider_root": settings.XHS_HOTSPOT_SPIDER_ROOT,
                "cookie": settings.XHS_HOTSPOT_COOKIE,
                "chrome_profile": settings.XHS_HOTSPOT_CHROME_PROFILE,
                "auto_probe_cookie": bool(settings.XHS_HOTSPOT_AUTO_PROBE_COOKIE),
                "worker_timeout_seconds": int(settings.XHS_HOTSPOT_WORKER_TIMEOUT_SECONDS or 180),
                "search_strategy": "api",
                "api_base_url": settings.XHS_HOTSPOT_API_BASE_URL,
                "accounts_json": settings.XHS_HOTSPOT_ACCOUNTS_JSON,
                "proxy_url": settings.XHS_HOTSPOT_PROXY_URL,
                "proxy_enabled": bool(settings.XHS_HOTSPOT_PROXY_URL),
                "proxy_type": proxy_parts.get("proxy_type") or "socks5h",
                "proxy_host": proxy_parts.get("proxy_host") or "",
                "proxy_port": proxy_parts.get("proxy_port") or "",
                "proxy_username": proxy_parts.get("proxy_username") or "",
                "proxy_password": proxy_parts.get("proxy_password") or "",
            },
            "browser": {
                "search_enabled": bool(settings.XHS_BROWSER_SEARCH_ENABLED),
                "base_url": settings.XHS_BROWSER_BASE_URL,
                "profile_dir": settings.XHS_BROWSER_PROFILE_DIR,
                "headless": bool(settings.XHS_BROWSER_HEADLESS),
                "proxy_url": settings.XHS_BROWSER_PROXY_URL,
                "nav_timeout_ms": int(settings.XHS_BROWSER_NAV_TIMEOUT_MS or 45000),
                "result_limit": int(settings.XHS_BROWSER_RESULT_LIMIT or 24),
                "detail_limit": int(settings.XHS_BROWSER_DETAIL_LIMIT or 8),
                "scroll_rounds": int(settings.XHS_BROWSER_SCROLL_ROUNDS or 2),
                "slow_mo_ms": int(settings.XHS_BROWSER_SLOW_MO_MS or 0),
            },
            "remote_parser": {
                "api_url": settings.CONTENT_STUDIO_XHS_API_URL,
                "api_key": settings.CONTENT_STUDIO_XHS_API_KEY,
            },
        }

    @classmethod
    def _sanitize(cls, payload: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
        defaults = cls.defaults()
        previous = previous or {}
        old_hotspot = previous.get("hotspot") if isinstance(previous.get("hotspot"), dict) else {}
        raw_hotspot = payload.get("hotspot") if isinstance(payload.get("hotspot"), dict) else payload
        hotspot = {**defaults["hotspot"], **old_hotspot}
        raw_proxy_url = _normalize_proxy_url(raw_hotspot.get("proxy_url", ""))
        proxy_url_parts = cls._proxy_parts_from_url(raw_proxy_url)

        proxy_password = raw_hotspot.get("proxy_password")
        if raw_proxy_url:
            resolved_proxy_password = _clean(proxy_url_parts.get("proxy_password"))
        elif proxy_password not in (None, ""):
            resolved_proxy_password = _clean(proxy_password)
        else:
            resolved_proxy_password = _clean(hotspot.get("proxy_password"))
        hotspot.update(
            {
                "spider_root": _clean(raw_hotspot.get("spider_root", hotspot.get("spider_root"))),
                "cookie": _preserve_secret_field(raw_hotspot, "cookie", hotspot.get("cookie"), clear_field="clear_cookie"),
                "chrome_profile": _clean(raw_hotspot.get("chrome_profile", hotspot.get("chrome_profile"))),
                "auto_probe_cookie": _coerce_bool(raw_hotspot.get("auto_probe_cookie", hotspot.get("auto_probe_cookie")), True),
                "worker_timeout_seconds": _coerce_int(raw_hotspot.get("worker_timeout_seconds", hotspot.get("worker_timeout_seconds")), 180, minimum=30, maximum=1800),
                "search_strategy": "api",
                "api_base_url": _clean(raw_hotspot.get("api_base_url", hotspot.get("api_base_url"))) or "https://webapi.rednote.com",
                "accounts_json": _preserve_secret_field(raw_hotspot, "accounts_json", hotspot.get("accounts_json"), clear_field="clear_accounts_json"),
                "proxy_enabled": _coerce_bool(raw_hotspot.get("proxy_enabled", hotspot.get("proxy_enabled")), bool(proxy_url_parts or hotspot.get("proxy_url"))),
                "proxy_url": raw_proxy_url or _clean(hotspot.get("proxy_url")),
                "proxy_type": _clean(proxy_url_parts.get("proxy_type") or raw_hotspot.get("proxy_type") or hotspot.get("proxy_type")).lower() or "socks5h",
                "proxy_host": _clean(proxy_url_parts.get("proxy_host") or raw_hotspot.get("proxy_host") or hotspot.get("proxy_host")),
                "proxy_port": _coerce_int(proxy_url_parts.get("proxy_port") or raw_hotspot.get("proxy_port") or hotspot.get("proxy_port"), 0, minimum=0, maximum=65535),
                "proxy_username": _clean(proxy_url_parts.get("proxy_username") or raw_hotspot.get("proxy_username") or hotspot.get("proxy_username")),
                "proxy_password": resolved_proxy_password,
            }
        )
        if hotspot["search_strategy"] not in ALLOWED_SEARCH_STRATEGIES:
            hotspot["search_strategy"] = "api"
        if hotspot["proxy_type"] == "socks5":
            hotspot["proxy_type"] = "socks5h"
        if hotspot["proxy_type"] not in ALLOWED_PROXY_SCHEMES:
            hotspot["proxy_type"] = "socks5h"
        if not cls._is_valid_spider_root(hotspot.get("spider_root")):
            hotspot["spider_root"] = defaults["hotspot"]["spider_root"]
        if not hotspot["proxy_enabled"]:
            hotspot["proxy_url"] = ""
        else:
            hotspot["proxy_url"] = cls._build_proxy_url(
                hotspot,
                defaults["hotspot"].get("proxy_url") or "",
                preserve_raw_url=bool(raw_proxy_url) or not any(
                    key in raw_hotspot
                    for key in ("proxy_type", "proxy_host", "proxy_port", "proxy_username", "proxy_password")
                ),
            )

        old_browser = previous.get("browser") if isinstance(previous.get("browser"), dict) else {}
        raw_browser = payload.get("browser") if isinstance(payload.get("browser"), dict) else {}
        browser = {**defaults["browser"], **old_browser}
        browser.update(
            {
                "search_enabled": False,
                "base_url": _clean(raw_browser.get("base_url", browser.get("base_url"))) or "https://www.rednote.com",
                "profile_dir": _clean(raw_browser.get("profile_dir", browser.get("profile_dir"))),
                "headless": _coerce_bool(raw_browser.get("headless", browser.get("headless")), False),
                "proxy_url": "",
                "nav_timeout_ms": _coerce_int(raw_browser.get("nav_timeout_ms", browser.get("nav_timeout_ms")), 45000, minimum=10000, maximum=180000),
                "result_limit": _coerce_int(raw_browser.get("result_limit", browser.get("result_limit")), 24, minimum=1, maximum=100),
                "detail_limit": _coerce_int(raw_browser.get("detail_limit", browser.get("detail_limit")), 8, minimum=0, maximum=30),
                "scroll_rounds": _coerce_int(raw_browser.get("scroll_rounds", browser.get("scroll_rounds")), 2, minimum=0, maximum=10),
                "slow_mo_ms": _coerce_int(raw_browser.get("slow_mo_ms", browser.get("slow_mo_ms")), 0, minimum=0, maximum=3000),
            }
        )
        if not cls._is_project_local_path(browser.get("profile_dir")):
            browser["profile_dir"] = defaults["browser"]["profile_dir"]

        old_parser = previous.get("remote_parser") if isinstance(previous.get("remote_parser"), dict) else {}
        raw_parser = payload.get("remote_parser") if isinstance(payload.get("remote_parser"), dict) else {}
        remote_parser = {**defaults["remote_parser"], **old_parser}
        remote_parser.update(
            {
                "api_url": _clean(raw_parser.get("api_url", remote_parser.get("api_url"))),
                "api_key": _clean(raw_parser.get("api_key", remote_parser.get("api_key"))),
            }
        )
        return {"hotspot": hotspot, "browser": browser, "remote_parser": remote_parser, "updated_at": time.time()}

    @classmethod
    def load(cls, *, public: bool = False) -> dict[str, Any]:
        payload = cls._sanitize(cls._read_raw())
        return cls._public(payload) if public else payload

    @classmethod
    def save(cls, payload: dict[str, Any]) -> dict[str, Any]:
        previous = cls.load(public=False)
        normalized = cls._sanitize(payload, previous=previous)
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
        cls._cache = {}
        return normalized

    @staticmethod
    def _public(payload: dict[str, Any]) -> dict[str, Any]:
        data = json.loads(json.dumps(payload, ensure_ascii=False))
        hotspot = data.get("hotspot") or {}
        hotspot["cookie"] = ""
        hotspot["cookie_set"] = bool(payload.get("hotspot", {}).get("cookie"))
        hotspot["proxy_password"] = ""
        hotspot["proxy_password_set"] = bool(payload.get("hotspot", {}).get("proxy_password"))
        hotspot["proxy_url"] = ""
        hotspot["proxy_url_masked"] = _mask_proxy_url(payload.get("hotspot", {}).get("proxy_url"))
        hotspot["accounts_json"] = ""
        hotspot["accounts_configured"] = bool(payload.get("hotspot", {}).get("accounts_json"))
        browser = data.get("browser") or {}
        browser["proxy_url_masked"] = _mask_proxy_url(payload.get("browser", {}).get("proxy_url"))
        browser["proxy_url"] = ""
        parser = data.get("remote_parser") or {}
        parser["api_key"] = ""
        parser["api_key_set"] = bool(payload.get("remote_parser", {}).get("api_key"))
        return data

    @classmethod
    def effective_settings(cls) -> SimpleNamespace:
        settings = get_settings()
        config = cls.load(public=False)
        hotspot = config["hotspot"]
        browser = config["browser"]
        remote_parser = config["remote_parser"]
        return SimpleNamespace(
            XHS_HOTSPOT_SPIDER_ROOT=hotspot["spider_root"],
            XHS_HOTSPOT_COOKIE=hotspot["cookie"],
            XHS_HOTSPOT_CHROME_PROFILE=hotspot["chrome_profile"],
            XHS_HOTSPOT_AUTO_PROBE_COOKIE=bool(hotspot["auto_probe_cookie"]),
            XHS_HOTSPOT_WORKER_TIMEOUT_SECONDS=int(hotspot["worker_timeout_seconds"]),
            XHS_HOTSPOT_SEARCH_STRATEGY=hotspot["search_strategy"],
            XHS_HOTSPOT_API_BASE_URL=hotspot["api_base_url"],
            XHS_HOTSPOT_PROXY_URL=hotspot["proxy_url"],
            XHS_HOTSPOT_ACCOUNTS_JSON=hotspot["accounts_json"],
            XHS_BROWSER_SEARCH_ENABLED=bool(browser["search_enabled"]),
            XHS_BROWSER_BASE_URL=browser["base_url"],
            XHS_BROWSER_PROFILE_DIR=browser["profile_dir"],
            XHS_BROWSER_HEADLESS=bool(browser["headless"]),
            XHS_BROWSER_PROXY_URL=hotspot["proxy_url"] or browser["proxy_url"],
            XHS_BROWSER_NAV_TIMEOUT_MS=int(browser["nav_timeout_ms"]),
            XHS_BROWSER_RESULT_LIMIT=int(browser["result_limit"]),
            XHS_BROWSER_DETAIL_LIMIT=int(browser["detail_limit"]),
            XHS_BROWSER_SCROLL_ROUNDS=int(browser["scroll_rounds"]),
            XHS_BROWSER_SLOW_MO_MS=int(browser["slow_mo_ms"]),
            CONTENT_STUDIO_XHS_API_URL=remote_parser["api_url"],
            CONTENT_STUDIO_XHS_API_KEY=remote_parser["api_key"],
            DEBUG=getattr(settings, "DEBUG", True),
        )

    @classmethod
    def proxy_url(cls) -> str:
        return _clean(cls.effective_settings().XHS_HOTSPOT_PROXY_URL)

    @classmethod
    def requests_proxies(cls) -> dict[str, str] | None:
        proxy_url = cls.proxy_url()
        parsed = urlparse(proxy_url)
        if parsed.scheme not in ALLOWED_PROXY_SCHEMES or not parsed.netloc:
            return None
        return {"http": proxy_url, "https": proxy_url}

    @classmethod
    def test_proxy(cls, *, timeout: float = 12.0) -> dict[str, Any]:
        proxy_url = cls.proxy_url()
        proxies = cls.requests_proxies()
        result: dict[str, Any] = {
            "proxy_configured": bool(proxy_url),
            "proxy_url_masked": _mask_proxy_url(proxy_url),
            "public_ip": "",
            "rednote_status": None,
            "rednote_api_status": None,
            "success": False,
        }
        if not proxies:
            result["message"] = "未配置采集代理"
            return result
        try:
            ip_response = requests.get(
                "https://api.ipify.org?format=json",
                timeout=timeout,
                proxies=proxies,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            ip_response.raise_for_status()
            result["public_ip"] = _clean((ip_response.json() or {}).get("ip") or ip_response.text)
        except Exception as exc:
            result["public_ip_error"] = str(exc)
        try:
            rednote_response = curl_requests.get(
                "https://www.rednote.com/explore",
                timeout=timeout,
                proxies=proxies,
                impersonate="chrome131",
            )
            result["rednote_status"] = int(rednote_response.status_code)
            result["rednote_ok"] = rednote_response.status_code < 500 and bool(rednote_response.text)
        except Exception as exc:
            result["rednote_ok"] = False
            result["rednote_error"] = str(exc)
        try:
            rednote_api_response = curl_requests.get(
                "https://webapi.rednote.com/api/sns/web/v1/search/notes",
                timeout=timeout,
                proxies=proxies,
                impersonate="chrome131",
            )
            result["rednote_api_status"] = int(rednote_api_response.status_code)
            result["rednote_api_ok"] = rednote_api_response.status_code < 500 and bool(rednote_api_response.text)
        except Exception as exc:
            result["rednote_api_ok"] = False
            result["rednote_api_error"] = str(exc)
        result["success"] = bool(result.get("rednote_api_ok"))
        if result["success"] and result.get("public_ip_error"):
            result["message"] = "代理可用；公网 IP 检测站暂时不可用，不影响 Rednote 采集"
        elif result["success"] and not result.get("rednote_ok"):
            result["message"] = "代理可用；Rednote 首页探测暂时不可用，不影响搜索接口采集"
        elif result.get("rednote_ok") and not result["success"]:
            result["message"] = "代理能出网，但 Rednote 搜索接口不可用；爆款采集需要更换代理出口"
        else:
            result["message"] = "代理可用" if result["success"] else "代理不可用"
        return result
