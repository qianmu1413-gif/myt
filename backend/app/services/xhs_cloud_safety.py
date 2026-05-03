"""
已注册小红书云机保护。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_DIR = PROJECT_ROOT / "run-logs"
REGISTRY_PATH = RUN_LOGS_DIR / "registered_xhs_clouds.json"
REGISTERED_NAME_RE = re.compile(r"^\d{8,}$")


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


def get_registered_cloud_names() -> set[str]:
    registry = _load_registry()
    protected: set[str] = set()
    for key, value in registry.items():
        normalized_key = str(key or "").strip()
        if normalized_key:
            protected.add(normalized_key)
        source_cloud = str((value or {}).get("source_cloud") or "").strip()
        if source_cloud:
            protected.add(source_cloud)
    return protected


def is_registered_cloud(name: Optional[str], *, include_numeric_heuristic: bool = False) -> bool:
    if not name:
        return False
    normalized = str(name).strip()
    if normalized in get_registered_cloud_names():
        return True
    return bool(include_numeric_heuristic and looks_like_registered_cloud_name(normalized))


def mark_registered_cloud(name: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    registry = _load_registry()
    registry[str(name).strip()] = metadata or {}
    _save_registry(registry)
    return registry


def unregister_cloud(name: str) -> Dict[str, Dict[str, Any]]:
    registry = _load_registry()
    registry.pop(str(name).strip(), None)
    _save_registry(registry)
    return registry


def assert_cloud_safe_for_registration(name: Optional[str]) -> None:
    if is_registered_cloud(name):
        raise RuntimeError(f"云机 {name} 已标记为注册成功账号，禁止复用注册/清理数据")
