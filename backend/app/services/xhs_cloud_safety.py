"""
已注册小红书云机保护。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional, Set
from urllib.parse import urlparse


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_DIR = PROJECT_ROOT / "run-logs"
REGISTRY_PATH = RUN_LOGS_DIR / "registered_xhs_clouds.json"
REGISTERED_NAME_RE = re.compile(r"^\d{8,}$")
GENERIC_SLOT_NAME_RE = re.compile(r"^xhs-reg(?:backup|-device\d+)?-slot\d+$", re.IGNORECASE)


def _load_registry() -> Dict[str, Dict[str, Any]]:
    if not REGISTRY_PATH.exists():
        return {}
    try:
        payload = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    normalized: Dict[str, Dict[str, Any]] = {}
    for key, value in payload.items():
        if isinstance(key, str) and isinstance(value, dict):
            normalized[key] = value
    return normalized


def _save_registry(data: Dict[str, Dict[str, Any]]) -> None:
    RUN_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    REGISTRY_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def looks_like_registered_cloud_name(name: Optional[str]) -> bool:
    return bool(name and REGISTERED_NAME_RE.fullmatch(str(name).strip()))


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_url(value: Any) -> str:
    text = _clean_text(value).rstrip("/")
    return text.lower()


def _host_from_url(value: Any) -> str:
    text = _clean_text(value)
    if not text:
        return ""
    try:
        return _clean_text(urlparse(text).hostname).lower()
    except Exception:
        return ""


def _host_identities(*, host_api_url: Any = None, host_ip: Any = None, runtime_ip: Any = None) -> Set[str]:
    values: Set[str] = set()
    api_url = _normalize_url(host_api_url)
    if api_url:
        values.add(api_url)
    api_host = _host_from_url(host_api_url)
    if api_host:
        values.add(api_host)
    for value in (host_ip, runtime_ip):
        text = _clean_text(value).lower()
        if text:
            values.add(text)
    return values


def _record_host_identities(value: Dict[str, Any]) -> Set[str]:
    return _host_identities(
        host_api_url=value.get("host_api_url") or value.get("moyunteng_host_api_url"),
        host_ip=value.get("host_ip") or value.get("source_host_ip"),
        runtime_ip=value.get("runtime_ip"),
    )


def _record_names(key: str, value: Dict[str, Any]) -> Set[str]:
    names: Set[str] = set()
    for candidate in (
        key,
        value.get("cloud_name"),
        value.get("source_cloud"),
        value.get("source_cloud_name"),
    ):
        text = _clean_text(candidate)
        if text and "::" not in text:
            names.add(text)
    return names


def _looks_like_generic_slot_name(name: str) -> bool:
    normalized = _clean_text(name)
    return bool(GENERIC_SLOT_NAME_RE.fullmatch(normalized))


def get_registered_cloud_names() -> set[str]:
    registry = _load_registry()
    protected: set[str] = set()
    for key, value in registry.items():
        for name in _record_names(key, value or {}):
            protected.add(name)
    return protected


def is_registered_cloud(
    name: Optional[str],
    *,
    host_api_url: Any = None,
    host_ip: Any = None,
    runtime_ip: Any = None,
    include_numeric_heuristic: bool = False,
) -> bool:
    if not name:
        return False
    normalized = str(name).strip()
    requested_hosts = _host_identities(host_api_url=host_api_url, host_ip=host_ip, runtime_ip=runtime_ip)
    for key, value in _load_registry().items():
        metadata = value or {}
        names = _record_names(key, metadata)
        if normalized not in names:
            continue
        if not requested_hosts:
            return True
        record_hosts = _record_host_identities(metadata)
        if record_hosts:
            if requested_hosts.intersection(record_hosts):
                return True
            continue
        # Legacy records did not store a host. Slot-style cloud names repeat on
        # every host, so a hostless legacy marker must not protect another IP.
        if any(_looks_like_generic_slot_name(item) for item in names):
            continue
        return True
    return bool(include_numeric_heuristic and looks_like_registered_cloud_name(normalized))


def mark_registered_cloud(name: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    registry = _load_registry()
    normalized_name = str(name).strip()
    payload = dict(metadata or {})
    payload.setdefault("cloud_name", normalized_name)
    host_values = _record_host_identities(payload)
    if host_values and _looks_like_generic_slot_name(normalized_name):
        host_key = sorted(host_values)[0]
        registry[f"{host_key}::{normalized_name}"] = payload
    else:
        registry[normalized_name] = payload
    _save_registry(registry)
    return registry


def unregister_cloud(name: str) -> Dict[str, Dict[str, Any]]:
    registry = _load_registry()
    registry.pop(str(name).strip(), None)
    _save_registry(registry)
    return registry


def assert_cloud_safe_for_registration(
    name: Optional[str],
    *,
    host_api_url: Any = None,
    host_ip: Any = None,
    runtime_ip: Any = None,
) -> None:
    if is_registered_cloud(name, host_api_url=host_api_url, host_ip=host_ip, runtime_ip=runtime_ip):
        raise RuntimeError(f"云机 {name} 已标记为注册成功账号，禁止复用注册/清理数据")
