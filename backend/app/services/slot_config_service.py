from __future__ import annotations

import json
import re
import requests
import tarfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = (PROJECT_ROOT / "configs").resolve()
BACKUP_ROOT = (PROJECT_ROOT / "backups" / "slot-configs").resolve()


def _coerce_int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except Exception:
        return default


def _expected_ports(local_index: int) -> tuple[int, int]:
    base = 30000 + ((int(local_index) - 1) * 100)
    return base, base + 1


def _host_ip_from_url(value: Any) -> str:
    try:
        return str(urlparse(str(value or "").strip()).hostname or "").strip()
    except Exception:
        return ""


def _extract_host_port(item: dict[str, Any], container_port: str) -> int | None:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def _host_api_extract_items(payload: Any) -> list[dict[str, Any]]:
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


def _extract_order_id(item: dict[str, Any]) -> int:
    for key in ("s5User", "socks5User", "proxy_user", "proxyUsername", "order_id", "ipid"):
        value = str(item.get(key) or "").strip()
        if value.isdigit():
            return int(value)
    return 0


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} 必须是 JSON 对象")
    return payload


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _binding_enabled(binding: dict[str, Any]) -> bool:
    return binding.get("enabled") is not False and binding.get("disabled") is not True


def _disabled_reason_for_rebind(order_id: int, target_slot: int) -> str:
    return f"订单 {int(order_id)} 已改绑给坑位 {int(target_slot)}，原坑位已自动解绑以避免抢订单"


def _historical_config_path(path: Path) -> bool:
    lowered = path.name.lower()
    return (
        ".before_" in lowered
        or lowered.startswith("_tmp")
        or lowered.startswith("tmp_")
        or "_tmp_" in lowered
        or "_test" in lowered
        or "actual_" in lowered
    )


def _config_has_enabled_bindings(path: Path) -> bool:
    try:
        payload = _load_json(path)
    except Exception:
        return False
    if payload.get("disabled") is True or payload.get("enabled") is False:
        return False
    bindings = payload.get("slot_bindings") if isinstance(payload.get("slot_bindings"), list) else []
    return any(isinstance(item, dict) and _binding_enabled(item) for item in bindings)


def discover_slot_config_paths() -> list[Path]:
    pattern = re.compile(
        r"^xhs_register_backup(?:_standard|_device\d+(?:_slots\d+(?:-\d+)?|_slot\d+.*)?)\.json$"
    )
    if not CONFIG_DIR.exists():
        return []
    preferred_names = [
        "xhs_register_backup_standard.json",
        "xhs_register_backup_device2_slots8-12.json",
        "xhs_register_backup_device3_slots13-17.json",
    ]
    paths: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        resolved = path.resolve()
        if (
            path.exists()
            and resolved not in seen
            and pattern.match(path.name)
            and not _historical_config_path(path)
            and _config_has_enabled_bindings(path)
        ):
            paths.append(path)
            seen.add(resolved)

    for name in preferred_names:
        add(CONFIG_DIR / name)
    for path in sorted(CONFIG_DIR.glob("xhs_register_backup*.json")):
        add(path)
    return paths


def load_slot_configs() -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for path in discover_slot_config_paths():
        payload = _load_json(path)
        pipeline = payload.get("pipeline") if isinstance(payload.get("pipeline"), dict) else {}
        default_host_api_url = str(pipeline.get("host_api_url") or "").strip()
        bindings = payload.get("slot_bindings") if isinstance(payload.get("slot_bindings"), list) else []
        normalized_bindings = [
            _with_config_defaults(item, default_host_api_url=default_host_api_url)
            for item in bindings
            if isinstance(item, dict)
        ]
        configs.append(
            {
                "file_name": path.name,
                "path": str(path),
                "extends": payload.get("extends"),
                "host_api_url": default_host_api_url,
                "slot_count": len(normalized_bindings),
                "slot_bindings": normalized_bindings,
            }
        )
    return configs


def backup_slot_configs(reason: str = "slot-config-change") -> str:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_reason = re.sub(r"[^0-9A-Za-z_-]+", "-", reason).strip("-") or "slot-config-change"
    archive_path = BACKUP_ROOT / f"{safe_reason}_{timestamp}.tar.gz"
    paths = discover_slot_config_paths()
    with tarfile.open(archive_path, "w:gz") as archive:
        for path in paths:
            archive.add(path, arcname=f"configs/{path.name}")
    return str(archive_path)


def normalize_binding(binding: dict[str, Any]) -> dict[str, Any]:
    slot = _coerce_int(binding.get("slot"), 0) or 0
    local_index = _coerce_int(binding.get("local_index") or binding.get("index_num"), None)
    if not local_index:
        api_port = _coerce_int(binding.get("api_port"), None)
        if api_port and api_port >= 30001:
            local_index = ((api_port - 30001) // 100) + 1
    if not local_index and slot > 0:
        local_index = ((slot - 1) % 7) + 1
    local_index = int(local_index or 1)
    adb_port, api_port = _expected_ports(local_index)
    host_ip = str(binding.get("device_ip") or binding.get("host_ip") or "").strip()
    host_api_url = str(binding.get("host_api_url") or "").strip()
    return {
        "slot": slot,
        "local_index": local_index,
        "name": str(binding.get("name") or f"slot-{slot:02d}-live").strip(),
        "device_name": str(binding.get("device_name") or f"xhs-regbackup-slot{slot}").strip(),
        "device_ip": host_ip,
        "host_ip": host_ip,
        "host_api_url": host_api_url,
        "api_port": _coerce_int(binding.get("api_port"), api_port),
        "adb_port": _coerce_int(binding.get("adb_port"), adb_port),
        "order_id": _coerce_int(binding.get("order_id"), 0),
        "api_version": str(binding.get("api_version") or "v3").strip() or "v3",
        "ensure_running": binding.get("ensure_running") is not False,
        "enabled": _binding_enabled(binding),
        "disabled_reason": str(binding.get("disabled_reason") or "").strip(),
        "source": str(binding.get("source") or "").strip(),
    }


def _with_config_defaults(binding: dict[str, Any], *, default_host_api_url: str = "") -> dict[str, Any]:
    row = dict(binding)
    host_api_url = str(row.get("host_api_url") or default_host_api_url or "").strip()
    host_ip = str(row.get("device_ip") or row.get("host_ip") or "").strip()
    if not host_ip and host_api_url:
        host_ip = _host_ip_from_url(host_api_url)
    if host_ip and not host_api_url:
        host_api_url = f"http://{host_ip}:8000"
    if host_ip:
        row.setdefault("device_ip", host_ip)
        row.setdefault("host_ip", host_ip)
    if host_api_url:
        row["host_api_url"] = host_api_url
    return row


def flatten_config_bindings() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen_slots: set[int] = set()
    for config in load_slot_configs():
        for item in config["slot_bindings"]:
            if isinstance(item, dict):
                if not _binding_enabled(item):
                    continue
                row = normalize_binding(item)
                slot = int(row.get("slot") or 0)
                if slot in seen_slots:
                    continue
                seen_slots.add(slot)
                row["source"] = config["file_name"]
                rows.append(row)
    return sorted(rows, key=lambda item: int(item.get("slot") or 0))


def _serialize_binding(normalized: dict[str, Any]) -> dict[str, Any]:
    stored = {
        key: value
        for key, value in normalized.items()
        if key not in {"host_ip", "source", "disabled_reason"}
    }
    if normalized.get("disabled_reason"):
        stored["disabled_reason"] = normalized["disabled_reason"]
    return stored


def _active_rows_from_configs(config_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen_slots: set[int] = set()
    for entry in config_entries:
        path = entry["path"]
        payload = entry["payload"]
        pipeline = payload.get("pipeline") if isinstance(payload.get("pipeline"), dict) else {}
        default_host_api_url = str(pipeline.get("host_api_url") or "").strip()
        bindings = payload.get("slot_bindings") if isinstance(payload.get("slot_bindings"), list) else []
        for item in bindings:
            if not isinstance(item, dict) or not _binding_enabled(item):
                continue
            row = normalize_binding(_with_config_defaults(item, default_host_api_url=default_host_api_url))
            slot = int(row.get("slot") or 0)
            if slot in seen_slots:
                continue
            seen_slots.add(slot)
            row["source"] = path.name
            rows.append(row)
    return sorted(rows, key=lambda item: int(item.get("slot") or 0))


def _same_subnet_probe_hosts(host_ips: list[str]) -> list[str]:
    suggestions: list[str] = []
    for host_ip in host_ips:
        try:
            address = ip_address(host_ip)
        except ValueError:
            continue
        if not address.is_private:
            continue
        network = ip_network(f"{address}/24", strict=False)
        current = int(str(address).split(".")[-1])
        for offset in range(-8, 9):
            if offset == 0:
                continue
            candidate_last = current + offset
            if candidate_last <= 0 or candidate_last >= 255:
                continue
            candidate = str(network.network_address + candidate_last)
            if candidate not in suggestions:
                suggestions.append(candidate)
    return suggestions


def discover_host_api_targets(extra_hosts: list[str] | None = None, *, include_neighbor_scan: bool = True) -> list[dict[str, str]]:
    targets: list[dict[str, str]] = []

    def add(host_ip: Any = "", host_api_url: Any = "") -> None:
        ip = str(host_ip or "").strip()
        api_url = str(host_api_url or "").strip().rstrip("/")
        if not ip and api_url:
            ip = _host_ip_from_url(api_url)
        if ip and not api_url:
            api_url = f"http://{ip}:8000"
        if not ip or not api_url:
            return
        key = (ip, api_url)
        if any((item["host_ip"], item["host_api_url"]) == key for item in targets):
            return
        targets.append({"host_ip": ip, "host_api_url": api_url})

    for row in flatten_config_bindings():
        add(row.get("host_ip") or row.get("device_ip"), row.get("host_api_url"))
    for host in extra_hosts or []:
        add(host)
    if include_neighbor_scan:
        existing_hosts = [item["host_ip"] for item in targets]
        for host in _same_subnet_probe_hosts(existing_hosts):
            add(host)
    return targets


def scan_host_runtime_slots(extra_hosts: list[str] | None = None, timeout: float = 1.5) -> dict[str, Any]:
    scanned_hosts: list[dict[str, Any]] = []
    runtime_slots: list[dict[str, Any]] = []

    def scan_one(target: dict[str, str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        host_ip = target["host_ip"]
        host_api_url = target["host_api_url"].rstrip("/")
        try:
            response = requests.get(f"{host_api_url}/android", timeout=timeout)
            response.raise_for_status()
            items = _host_api_extract_items(response.json())
            host_result = {"host_ip": host_ip, "host_api_url": host_api_url, "ok": True, "count": len(items)}
        except Exception as exc:
            return {"host_ip": host_ip, "host_api_url": host_api_url, "ok": False, "error": str(exc), "count": 0}, []

        host_slots: list[dict[str, Any]] = []
        for item in items:
            local_index = _coerce_int(item.get("indexNum") or item.get("index"), None)
            if not local_index:
                continue
            api_port = _extract_host_port(item, "9082/tcp") or _extract_host_port(item, "3001/tcp")
            adb_port = _extract_host_port(item, "5555/tcp")
            expected_adb, expected_api = _expected_ports(local_index)
            host_slots.append(
                {
                    "host_ip": host_ip,
                    "host_api_url": host_api_url,
                    "local_index": local_index,
                    "cloud_name": str(item.get("name") or "").strip(),
                    "status": str(item.get("status") or "").strip().lower(),
                    "is_running": str(item.get("status") or "").strip().lower() in {"running", "online", "started", "booted", "up"},
                    "runtime_ip": str(item.get("ip") or "").strip(),
                    "api_port": _coerce_int(api_port, expected_api),
                    "adb_port": _coerce_int(adb_port, expected_adb),
                    "order_id": _extract_order_id(item),
                    "raw": item,
                }
            )
        return host_result, host_slots

    targets = discover_host_api_targets(extra_hosts)
    max_workers = min(16, max(1, len(targets)))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(scan_one, target) for target in targets]
        for future in as_completed(futures):
            host_result, host_slots = future.result()
            scanned_hosts.append(host_result)
            runtime_slots.extend(host_slots)
    scanned_hosts.sort(key=lambda item: item["host_ip"])
    return {"hosts": scanned_hosts, "runtime_slots": runtime_slots}


def discover_unconfigured_device_slots(extra_hosts: list[str] | None = None) -> dict[str, Any]:
    existing = flatten_config_bindings()
    existing_by_host_local = {
        (
            str(row.get("host_ip") or row.get("device_ip") or "").strip(),
            int(row.get("local_index") or 0),
        )
        for row in existing
    }
    existing_slots = [int(row.get("slot") or 0) for row in existing]
    next_slot = max(existing_slots or [0]) + 1
    device_number = _next_device_number()
    scanned = scan_host_runtime_slots(extra_hosts=extra_hosts)
    suggestions: list[dict[str, Any]] = []
    for runtime in sorted(scanned["runtime_slots"], key=lambda item: (item["host_ip"], int(item["local_index"]))):
        key = (str(runtime.get("host_ip") or "").strip(), int(runtime.get("local_index") or 0))
        if key in existing_by_host_local:
            continue
        local_index = int(runtime["local_index"])
        adb_port, api_port = _expected_ports(local_index)
        suggestion = {
            "slot": next_slot,
            "local_index": local_index,
            "name": f"device{device_number}-slot-{next_slot:02d}-live",
            "device_name": str(runtime.get("cloud_name") or "").strip() or f"xhs-reg-device{device_number}-slot{local_index}",
            "device_ip": runtime["host_ip"],
            "host_ip": runtime["host_ip"],
            "host_api_url": runtime["host_api_url"],
            "api_port": _coerce_int(runtime.get("api_port"), api_port),
            "adb_port": _coerce_int(runtime.get("adb_port"), adb_port),
            "order_id": _coerce_int(runtime.get("order_id"), 0),
            "api_version": "v3",
            "ensure_running": True,
            "status": runtime.get("status"),
            "runtime_ip": runtime.get("runtime_ip"),
            "needs_order_id": not bool(_coerce_int(runtime.get("order_id"), 0)),
        }
        suggestions.append(suggestion)
        next_slot += 1
    validation_candidates = [
        {**item, "order_id": item.get("order_id") or (900000000 + index)}
        for index, item in enumerate(suggestions, start=1)
    ]
    validation = validate_slot_bindings(existing + validation_candidates)
    return {
        "hosts": scanned["hosts"],
        "runtime_slot_count": len(scanned["runtime_slots"]),
        "suggestions": suggestions,
        "validation": validation,
    }


def validate_slot_bindings(bindings: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [normalize_binding(item) for item in bindings if isinstance(item, dict)]
    errors: list[str] = []
    warnings: list[str] = []
    seen_slots: dict[int, dict[str, Any]] = {}
    seen_orders: dict[int, dict[str, Any]] = {}
    seen_runtime: dict[tuple[str, str], dict[str, Any]] = {}
    seen_host_ports: dict[tuple[str, int], dict[str, Any]] = {}

    for row in rows:
        slot = int(row.get("slot") or 0)
        local_index = int(row.get("local_index") or 0)
        order_id = int(row.get("order_id") or 0)
        host_ip = str(row.get("device_ip") or row.get("host_ip") or "").strip()
        host_api_url = str(row.get("host_api_url") or "").strip()
        device_name = str(row.get("device_name") or "").strip()
        api_port = int(row.get("api_port") or 0)
        adb_port = int(row.get("adb_port") or 0)
        expected_adb, expected_api = _expected_ports(local_index or 1)

        if slot <= 0:
            errors.append("坑位号必须大于 0")
            continue
        if local_index <= 0:
            errors.append(f"坑位 {slot}: 本机坑位号必须大于 0")
        if order_id <= 0:
            warnings.append(f"坑位 {slot}: 暂未绑定 IP 订单")
        if order_id > 0 and XHSSlotProxyBindingService.is_retired_benfu_order_id(order_id):
            errors.append(f"坑位 {slot}: IP 订单 {order_id} 已退役，不能再作为当前坑位订单")
        if not host_ip:
            errors.append(f"坑位 {slot}: 主机 IP 不能为空")
        if not device_name:
            errors.append(f"坑位 {slot}: 备份坑位名称不能为空")
        if slot > 7 and not host_api_url:
            errors.append(f"坑位 {slot}: 新设备必须填写 host API")
        if host_api_url and host_ip and host_ip not in host_api_url:
            warnings.append(f"坑位 {slot}: host API 与主机 IP 不一致")
        if adb_port != expected_adb or api_port != expected_api:
            errors.append(f"坑位 {slot}: 端口应为 ADB {expected_adb} / API {expected_api}")

        runtime_key = (host_ip, device_name)
        for key, seen, label in (
            (slot, seen_slots, "坑位号"),
            (order_id, seen_orders, "IP 订单号"),
        ):
            if key and key in seen:
                errors.append(f"{label} {key} 重复：{seen[key].get('source') or '当前表单'} 与 {row.get('source') or '当前表单'}")
            elif key:
                seen[key] = row

        if host_ip and device_name:
            if runtime_key in seen_runtime:
                errors.append(f"云机名称重复：{host_ip} / {device_name}")
            else:
                seen_runtime[runtime_key] = row

        for port in (api_port, adb_port):
            host_port_key = (host_ip, int(port or 0))
            if host_ip and port:
                if host_port_key in seen_host_ports:
                    errors.append(f"端口重复：{host_ip}:{port}")
                else:
                    seen_host_ports[host_port_key] = row

    return {
        "ok": not errors,
        "slot_count": len(rows),
        "errors": errors,
        "warnings": warnings,
        "slots": sorted(rows, key=lambda item: int(item.get("slot") or 0)),
    }


def build_new_device_bindings(payload: dict[str, Any]) -> list[dict[str, Any]]:
    host_ip = str(payload.get("host_ip") or "").strip()
    start_slot = int(payload.get("start_slot") or 0)
    end_slot = int(payload.get("end_slot") or start_slot or 0)
    if end_slot < start_slot:
        start_slot, end_slot = end_slot, start_slot
    host_api_url = str(payload.get("host_api_url") or "").strip() or (f"http://{host_ip}:8000" if host_ip else "")
    order_ids = list(payload.get("order_ids") or [])
    device_names = list(payload.get("device_names") or [])
    local_indexes = list(payload.get("local_indexes") or [])
    rows: list[dict[str, Any]] = []
    device_number = _next_device_number()
    for offset, slot in enumerate(range(start_slot, end_slot + 1)):
        local_index = _coerce_int(local_indexes[offset] if offset < len(local_indexes) else None, offset + 1) or offset + 1
        adb_port, api_port = _expected_ports(local_index)
        device_name = str(device_names[offset] if offset < len(device_names) else "").strip() or f"xhs-reg-device{device_number}-slot{local_index}"
        rows.append(
            {
                "slot": slot,
                "local_index": local_index,
                "name": f"device{device_number}-slot-{slot:02d}-live",
                "device_name": device_name,
                "device_ip": host_ip,
                "host_ip": host_ip,
                "host_api_url": host_api_url,
                "api_port": api_port,
                "adb_port": adb_port,
                "order_id": _coerce_int(order_ids[offset] if offset < len(order_ids) else None, 0),
                "api_version": str(payload.get("api_version") or "v3").strip() or "v3",
                "ensure_running": payload.get("ensure_running") is not False,
            }
        )
    return rows


def _next_device_number() -> int:
    max_number = 1
    for path in discover_slot_config_paths():
        match = re.search(r"_device(\d+)_slots", path.name)
        if match:
            max_number = max(max_number, int(match.group(1)))
    return max_number + 1


def preview_new_device_config(payload: dict[str, Any]) -> dict[str, Any]:
    auto_bindings = payload.get("slot_bindings")
    bindings = [normalize_binding(item) for item in auto_bindings] if isinstance(auto_bindings, list) and auto_bindings else build_new_device_bindings(payload)
    existing = flatten_config_bindings()
    validation = validate_slot_bindings(existing + bindings)
    device_number = _next_device_number()
    slots = [int(item["slot"]) for item in bindings]
    file_name = f"xhs_register_backup_device{device_number}_slots{min(slots)}-{max(slots)}.json" if slots else ""
    first_binding = bindings[0] if bindings else {}
    host_api_url = (
        str(payload.get("host_api_url") or "").strip()
        or str(first_binding.get("host_api_url") or "").strip()
    )
    host_ip = str(payload.get("host_ip") or first_binding.get("host_ip") or first_binding.get("device_ip") or "").strip()
    if not host_api_url and host_ip:
        host_api_url = f"http://{host_ip}:8000"
    config = {
        "extends": "./xhs_register_backup_standard.json",
        "pipeline": {
            "host_api_url": host_api_url,
        },
        "slot_bindings": [
            {key: value for key, value in item.items() if key != "host_ip"}
            for item in bindings
        ],
    }
    return {
        "file_name": file_name,
        "config": config,
        "bindings": bindings,
        "validation": validation,
    }


def _load_config_entries() -> list[dict[str, Any]]:
    return [{"path": path, "payload": _load_json(path)} for path in discover_slot_config_paths()]


def _find_binding_entry(
    config_entries: list[dict[str, Any]],
    target_slot: int,
) -> tuple[Path, dict[str, Any], list[Any], int]:
    fallback: tuple[Path, dict[str, Any], list[Any], int] | None = None
    for entry in config_entries:
        path = entry["path"]
        payload = entry["payload"]
        bindings = payload.get("slot_bindings") if isinstance(payload.get("slot_bindings"), list) else []
        for index, item in enumerate(bindings):
            if not isinstance(item, dict) or int(item.get("slot") or 0) != int(target_slot):
                continue
            candidate = (path, payload, bindings, index)
            if _binding_enabled(item):
                return candidate
            fallback = fallback or candidate
    if fallback is not None:
        return fallback
    raise ValueError(f"坑位 {target_slot} 不存在")


def _disable_other_active_bindings_for_order(
    *,
    config_entries: list[dict[str, Any]],
    order_id: int,
    target_slot: int,
) -> list[dict[str, Any]]:
    if int(order_id or 0) <= 0:
        return []
    released: list[dict[str, Any]] = []
    for entry in config_entries:
        path = entry["path"]
        payload = entry["payload"]
        bindings = payload.get("slot_bindings") if isinstance(payload.get("slot_bindings"), list) else []
        for item in bindings:
            if not isinstance(item, dict) or not _binding_enabled(item):
                continue
            slot = int(item.get("slot") or 0)
            if slot == int(target_slot):
                continue
            if _coerce_int(item.get("order_id"), 0) != int(order_id):
                continue
            item["enabled"] = False
            item["disabled_reason"] = _disabled_reason_for_rebind(int(order_id), int(target_slot))
            released.append(
                {
                    "slot": slot,
                    "order_id": int(order_id),
                    "file_name": path.name,
                    "device_ip": str(item.get("device_ip") or item.get("host_ip") or "").strip(),
                    "device_name": str(item.get("device_name") or "").strip(),
                    "reason": item["disabled_reason"],
                }
            )
        payload["slot_bindings"] = bindings
    return released


def _write_changed_config_entries(
    config_entries: list[dict[str, Any]],
    *,
    changed_paths: set[Path],
) -> None:
    for entry in config_entries:
        path = entry["path"]
        if path in changed_paths:
            _write_json(path, entry["payload"])


def create_device_slot_config(payload: dict[str, Any]) -> dict[str, Any]:
    preview = preview_new_device_config(payload)
    validation = preview["validation"]
    if not validation["ok"]:
        raise ValueError("；".join(validation["errors"]))
    target_path = CONFIG_DIR / preview["file_name"]
    if target_path.exists():
        raise ValueError(f"配置文件已存在：{target_path.name}")
    backup_path = backup_slot_configs("before-add-device")
    _write_json(target_path, preview["config"])
    return {
        "success": True,
        "file_name": target_path.name,
        "path": str(target_path),
        "backup_path": backup_path,
        "bindings": preview["bindings"],
        "validation": validate_slot_bindings(flatten_config_bindings()),
    }


def update_slot_binding(slot: int, patch: dict[str, Any]) -> dict[str, Any]:
    target_slot = int(slot)
    config_entries = _load_config_entries()
    config_path, config_payload, bindings, binding_index = _find_binding_entry(config_entries, target_slot)
    current = dict(bindings[binding_index])
    allowed_fields = {
        "local_index",
        "name",
        "device_name",
        "device_ip",
        "host_ip",
        "host_api_url",
        "api_port",
        "adb_port",
        "order_id",
        "api_version",
        "ensure_running",
        "enabled",
        "disabled",
        "disabled_reason",
    }
    for key, value in patch.items():
        if key in allowed_fields:
            current[key] = value
    current["slot"] = target_slot
    if current.get("enabled") is not False and current.get("disabled") is not True:
        current.pop("disabled", None)
        if "enabled" in patch or "disabled" in patch:
            current.pop("disabled_reason", None)
    normalized = normalize_binding(current)
    bindings[binding_index] = _serialize_binding(normalized)
    config_payload["slot_bindings"] = bindings

    released_bindings: list[dict[str, Any]] = []
    if normalized["enabled"] and int(normalized.get("order_id") or 0) > 0:
        released_bindings = _disable_other_active_bindings_for_order(
            config_entries=config_entries,
            order_id=int(normalized["order_id"]),
            target_slot=target_slot,
        )

    candidate_rows = _active_rows_from_configs(config_entries)
    validation = validate_slot_bindings(candidate_rows)
    if not validation["ok"]:
        raise ValueError("；".join(validation["errors"]))

    backup_path = backup_slot_configs(f"before-update-slot-{target_slot}")
    changed_paths = {config_path}
    changed_paths.update(CONFIG_DIR / item["file_name"] for item in released_bindings if item.get("file_name"))
    _write_changed_config_entries(config_entries, changed_paths=changed_paths)
    return {
        "success": True,
        "file_name": config_path.name,
        "backup_path": backup_path,
        "binding": normalized,
        "released_bindings": released_bindings,
        "validation": validate_slot_bindings(flatten_config_bindings()),
    }
