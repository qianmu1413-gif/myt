from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests
from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = (PROJECT_ROOT / "configs").resolve()


def _coerce_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except Exception:
        return None


def _build_host_api_url(host_ip: Any) -> str:
    text_value = str(host_ip or "").strip()
    if not text_value:
        return ""
    if text_value.startswith(("http://", "https://")):
        return text_value.rstrip("/")
    return f"http://{text_value}:8000"


def _read_json_file(path: Path) -> Dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _discover_register_slot_config_paths() -> List[Path]:
    preferred_names = [
        "xhs_register_backup_standard.json",
        "xhs_register_backup_device2_slots8-12.json",
        "xhs_register_backup_device3_slots13-17.json",
    ]
    paths: List[Path] = []
    seen: set[Path] = set()

    def add_path(path: Path) -> None:
        resolved = path.resolve()
        if path.exists() and resolved not in seen:
            paths.append(path)
            seen.add(resolved)

    for name in preferred_names:
        add_path(CONFIG_DIR / name)

    device_config_pattern = re.compile(r"^xhs_register_backup_device\d+_slots\d+(?:-\d+)?\.json$")
    for path in sorted(CONFIG_DIR.glob("xhs_register_backup_device*_slots*.json")):
        if device_config_pattern.match(path.name):
            add_path(path)
    return paths


def annotate_duplicate_order_conflicts(bindings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = [dict(item) for item in bindings if isinstance(item, dict)]
    rows_by_order: Dict[int, List[Dict[str, Any]]] = {}
    for row in rows:
        order_id = _coerce_int(row.get("order_id"))
        if not order_id:
            continue
        rows_by_order.setdefault(order_id, []).append(row)

    for order_id, conflict_rows in rows_by_order.items():
        if len(conflict_rows) <= 1:
            continue
        conflict_slots: List[int] = []
        conflict_sources: List[str] = []
        for conflict_row in conflict_rows:
            slot = _coerce_int(conflict_row.get("slot"))
            if slot and slot not in conflict_slots:
                conflict_slots.append(slot)
            source = str(conflict_row.get("source") or "").strip()
            host_ip = str(conflict_row.get("host_ip") or conflict_row.get("device_ip") or "").strip()
            device_name = str(conflict_row.get("device_name") or "").strip()
            label_parts = [part for part in (source, f"slot={slot}" if slot else "", host_ip, device_name) if part]
            label = " ".join(label_parts)
            if label and label not in conflict_sources:
                conflict_sources.append(label)
        conflict_slots.sort()
        message = (
            f"IP订单 {order_id} 同时绑定坑位 "
            f"{','.join(str(slot) for slot in conflict_slots)}，已禁止用于注册以避免互相换 IP"
        )
        for row in conflict_rows:
            row["order_conflict"] = {
                "order_id": order_id,
                "conflict_slots": conflict_slots,
                "conflict_sources": conflict_sources,
                "message": message,
            }
    return rows


def collect_register_slot_bindings() -> List[Dict[str, Any]]:
    bindings_by_slot: Dict[int, Dict[str, Any]] = {}
    runtime_keys: set[tuple[str, str]] = set()
    if not CONFIG_DIR.exists():
        return []

    for path in _discover_register_slot_config_paths():
        payload = _read_json_file(path)
        slot_bindings = payload.get("slot_bindings") if isinstance(payload, dict) else []
        pipeline = payload.get("pipeline") if isinstance(payload.get("pipeline"), dict) else {}
        default_host_api_url = str(pipeline.get("host_api_url") or "").strip()
        for item in slot_bindings or []:
            if not isinstance(item, dict):
                continue
            if item.get("enabled") is False or item.get("disabled") is True:
                continue
            slot = _coerce_int(item.get("slot"))
            if not slot or slot in bindings_by_slot:
                continue
            host_api_url = str(item.get("host_api_url") or default_host_api_url or "").strip()
            host_ip = str(item.get("device_ip") or item.get("host_ip") or "").strip()
            if not host_ip and host_api_url:
                host_ip = str(urlparse(host_api_url).hostname or "").strip()
            if not host_api_url and host_ip:
                host_api_url = _build_host_api_url(host_ip)
            local_index = _coerce_int(item.get("local_index") or item.get("index_num"))
            if not local_index:
                api_port = _coerce_int(item.get("api_port"))
                if api_port and api_port >= 30001:
                    local_index = ((api_port - 30001) // 100) + 1
            if not local_index:
                local_index = ((slot - 1) % 7) + 1
            cloud_name = str(item.get("device_name") or item.get("name") or "").strip()
            runtime_key = (host_api_url or host_ip, cloud_name)
            if cloud_name and runtime_key in runtime_keys:
                continue
            if cloud_name:
                runtime_keys.add(runtime_key)
            bindings_by_slot[slot] = {
                "slot": slot,
                "local_index": local_index,
                "order_id": _coerce_int(item.get("order_id")),
                "name": str(item.get("name") or "").strip(),
                "device_name": cloud_name,
                "device_ip": host_ip,
                "host_ip": host_ip,
                "host_api_url": host_api_url,
                "api_port": _coerce_int(item.get("api_port")),
                "adb_port": _coerce_int(item.get("adb_port")),
                "api_version": str(item.get("api_version") or "v3").strip(),
                "ensure_running": bool(item.get("ensure_running", True)),
                "source": path.name,
            }

    return annotate_duplicate_order_conflicts([bindings_by_slot[slot] for slot in sorted(bindings_by_slot)])


def _host_api_extract_items(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("list", "items", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    for key in ("list", "items", "results", "msg"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def _runtime_slot_from_binding(
    binding: Dict[str, Any],
    *,
    status: str = "configured",
    runtime_reachable: bool = False,
    host_api_error: str = "",
) -> Dict[str, Any]:
    slot = int(binding.get("slot") or binding.get("local_index") or 0)
    local_index = int(binding.get("local_index") or slot or 0)
    host_ip = str(binding.get("host_ip") or binding.get("device_ip") or "").strip()
    cloud_name = str(binding.get("device_name") or binding.get("name") or f"坑位{slot}").strip()
    is_running = False if status in {"cloud_missing", "unreachable"} else bool(binding.get("ensure_running", True))
    enabled = status not in {"cloud_missing", "unreachable"}
    return {
        "id": abs(hash(f"{host_ip}:{slot}:configured")) % 2147483647,
        "slot_code": f"{host_ip}-slot-{slot}",
        "slot_name": f"坑位{slot}",
        "host_ip": host_ip,
        "index_num": slot,
        "local_index": local_index,
        "target_index": slot,
        "enabled": enabled,
        "last_sync_status": status,
        "runtime_reachable": runtime_reachable,
        "host_api_error": host_api_error,
        "active_cloud": {
            "id": abs(hash(f"{host_ip}:{cloud_name}:configured")) % 2147483647,
            "cloud_name": cloud_name,
            "api_port": _coerce_int(binding.get("api_port")),
            "runtime_ip": None,
            "status": status,
            "is_running": is_running,
            "local_device_id": None,
        },
        "active_device": {
            "id": abs(hash(f"{host_ip}:{binding.get('api_port') or slot}:configured")) % 2147483647,
            "device_name": cloud_name,
            "status": status,
            "ip_address": host_ip,
            "proxy_ip": None,
            "proxy_region": None,
            "port": _coerce_int(binding.get("api_port")),
            "current_task_name": None,
            "current_task_status": None,
        },
        "current_account": None,
        "binding": {**binding, "runtime_reachable": runtime_reachable, "host_api_error": host_api_error},
    }


def _runtime_slot_from_host_item(item: Dict[str, Any], binding: Dict[str, Any]) -> Dict[str, Any]:
    slot = int(binding.get("slot") or item.get("indexNum") or item.get("index") or 0)
    local_index = int(item.get("indexNum") or item.get("index") or binding.get("local_index") or slot)
    host_ip = str(binding.get("host_ip") or binding.get("device_ip") or "").strip()
    status = str(item.get("status") or "").strip().lower()
    running = status in {"running", "online", "started", "booted", "up"}
    api_port = _extract_host_port(item, "9082/tcp") or _extract_host_port(item, "3001/tcp") or _coerce_int(binding.get("api_port"))
    adb_port = _extract_host_port(item, "5555/tcp") or _coerce_int(binding.get("adb_port"))
    cloud_name = str(item.get("name") or binding.get("device_name") or binding.get("name") or f"坑位{slot}").strip()
    runtime_ip = str(item.get("ip") or "").strip()
    return {
        "id": abs(hash(f"{host_ip}:{slot}:{cloud_name}")) % 2147483647,
        "slot_code": f"{host_ip}-slot-{slot}",
        "slot_name": f"坑位{slot}",
        "host_ip": host_ip,
        "index_num": slot,
        "local_index": local_index,
        "target_index": slot,
        "enabled": True,
        "last_sync_status": "running" if running else (status or "idle"),
        "runtime_reachable": True,
        "host_api_error": "",
        "active_cloud": {
            "id": abs(hash(str(item.get("id") or cloud_name))) % 2147483647,
            "cloud_name": cloud_name,
            "api_port": api_port,
            "runtime_ip": runtime_ip,
            "status": status or None,
            "is_running": running,
            "local_device_id": None,
        },
        "active_device": {
            "id": abs(hash(f"{host_ip}:{api_port or slot}")) % 2147483647,
            "device_name": cloud_name,
            "status": "online" if running else "offline",
            "ip_address": host_ip,
            "proxy_ip": str(item.get("s5IP") or "").strip() or None,
            "proxy_region": None,
            "port": api_port,
            "current_task_name": None,
            "current_task_status": None,
        },
        "current_account": None,
        "binding": {
            **binding,
            "local_index": local_index,
            "api_port": api_port,
            "adb_port": adb_port,
            "runtime_reachable": True,
            "host_api_error": "",
        },
    }


def sync_extra_runtime_slots(
    slot_bindings: List[Dict[str, Any]],
    *,
    include_unreachable: bool = True,
) -> List[Dict[str, Any]]:
    by_api_url: Dict[str, List[Dict[str, Any]]] = {}
    for binding in slot_bindings:
        host_api_url = str(
            binding.get("host_api_url")
            or _build_host_api_url(binding.get("host_ip") or binding.get("device_ip"))
        ).strip().rstrip("/")
        if not host_api_url:
            continue
        binding["host_api_url"] = host_api_url
        by_api_url.setdefault(host_api_url, []).append(binding)

    rows: List[Dict[str, Any]] = []
    emitted_slots: set[int] = set()
    for host_api_url, bindings in by_api_url.items():
        items: List[Dict[str, Any]] = []
        host_api_error = ""
        host_reachable = False
        try:
            response = requests.get(f"{host_api_url}/android", timeout=1.5)
            response.raise_for_status()
            items = _host_api_extract_items(response.json())
            host_reachable = True
        except Exception as exc:
            host_api_error = str(exc)
            logger.warning("注册页附加坑位同步失败: host_api_url={} error={}", host_api_url, exc)

        for binding in bindings:
            slot = _coerce_int(binding.get("slot"))
            local_index = _coerce_int(binding.get("local_index")) or slot
            if not slot or not local_index:
                continue
            matches: List[Dict[str, Any]] = []
            if host_reachable:
                expected_name = str(binding.get("device_name") or binding.get("name") or "").strip()
                indexed_items = [
                    item for item in items
                    if _coerce_int(item.get("indexNum") or item.get("index")) == local_index
                ]
                exact_matches = [
                    item for item in indexed_items
                    if expected_name and str(item.get("name") or "").strip() == expected_name
                ]
                matches = exact_matches or indexed_items
                matches.sort(
                    key=lambda item: (
                        0 if str(item.get("status") or "").lower() == "running" else 1,
                        0 if expected_name and str(item.get("name") or "").strip() == expected_name else 1,
                    )
                )
            if matches:
                rows.append(_runtime_slot_from_host_item(matches[0], binding))
                emitted_slots.add(slot)
            elif include_unreachable:
                status = "cloud_missing" if host_reachable else "unreachable"
                rows.append(
                    _runtime_slot_from_binding(
                        binding,
                        status=status,
                        runtime_reachable=host_reachable,
                        host_api_error=host_api_error,
                    )
                )
                emitted_slots.add(slot)

    if include_unreachable:
        for binding in slot_bindings:
            slot = _coerce_int(binding.get("slot"))
            if slot and slot not in emitted_slots:
                rows.append(_runtime_slot_from_binding(binding))
                emitted_slots.add(slot)

    return rows
