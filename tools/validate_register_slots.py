#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return payload


def _load_config(path: Path, seen: set[Path] | None = None) -> dict[str, Any]:
    seen = seen or set()
    resolved = path.expanduser().resolve()
    if resolved in seen:
        raise ValueError(f"circular extends detected: {resolved}")
    seen.add(resolved)

    payload = _load_json(resolved)
    extends = payload.pop("extends", None)
    if not extends:
        return payload

    merged: dict[str, Any] = {}
    for item in (extends if isinstance(extends, list) else [extends]):
        parent = Path(str(item)).expanduser()
        if not parent.is_absolute():
            parent = (resolved.parent / parent).resolve()
        merged = _deep_merge(merged, _load_config(parent, seen))
    return _deep_merge(merged, payload)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _to_int(value: Any, *, field: str, slot: Any) -> int:
    try:
        parsed = int(value)
    except Exception as exc:
        raise ValueError(f"slot {slot}: {field} must be an integer") from exc
    if parsed <= 0:
        raise ValueError(f"slot {slot}: {field} must be > 0")
    return parsed


def _expected_ports(local_index: int) -> tuple[int, int]:
    base = 30000 + ((local_index - 1) * 100)
    return base, base + 1


def _local_index(binding: dict[str, Any]) -> int:
    raw = binding.get("local_index") or binding.get("index_num")
    if raw not in (None, ""):
        return _to_int(raw, field="local_index", slot=binding.get("slot"))
    api_port = binding.get("api_port")
    if api_port not in (None, ""):
        parsed_api = _to_int(api_port, field="api_port", slot=binding.get("slot"))
        if parsed_api >= 30001:
            return ((parsed_api - 30001) // 100) + 1
    slot = _to_int(binding.get("slot"), field="slot", slot=binding.get("slot"))
    return ((slot - 1) % 7) + 1


def _validate_binding(binding: dict[str, Any], *, path: Path, warnings: list[str]) -> dict[str, Any]:
    slot = _to_int(binding.get("slot"), field="slot", slot=binding.get("slot"))
    raw_order_id = binding.get("order_id")
    if raw_order_id in (None, ""):
        order_id = 0
    else:
        try:
            order_id = int(raw_order_id)
        except Exception as exc:
            raise ValueError(f"slot {slot}: order_id must be an integer") from exc
        if order_id < 0:
            raise ValueError(f"slot {slot}: order_id must be >= 0")
    device_ip = str(binding.get("device_ip") or binding.get("host_ip") or "").strip()
    api_port = _to_int(binding.get("api_port"), field="api_port", slot=slot)
    adb_port = _to_int(binding.get("adb_port"), field="adb_port", slot=slot)
    device_name = str(binding.get("device_name") or "").strip()
    host_api_url = str(binding.get("host_api_url") or "").strip()
    local_index = _local_index(binding)
    expected_adb, expected_api = _expected_ports(local_index)

    if not device_ip:
        raise ValueError(f"slot {slot}: device_ip is required")
    if not device_name:
        raise ValueError(f"slot {slot}: device_name is required")
    if api_port != expected_api or adb_port != expected_adb:
        raise ValueError(
            f"slot {slot}: ports do not match local_index {local_index}; "
            f"expected adb/api {expected_adb}/{expected_api}, got {adb_port}/{api_port}"
        )
    if slot > 7 and not host_api_url:
        raise ValueError(f"slot {slot}: host_api_url is required for non-primary hosts")
    if host_api_url and device_ip not in host_api_url:
        warnings.append(f"{path.name} slot {slot}: host_api_url does not contain device_ip {device_ip}")
    if order_id <= 0:
        warnings.append(f"{path.name} slot {slot}: IP order is not bound")

    return {
        "slot": slot,
        "order_id": order_id,
        "device_ip": device_ip,
        "device_name": device_name,
        "host_api_url": host_api_url,
        "local_index": local_index,
        "api_port": api_port,
        "adb_port": adb_port,
        "source": str(path),
    }


def validate(paths: list[Path]) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_slots: dict[int, dict[str, Any]] = {}
    seen_orders: dict[int, dict[str, Any]] = {}
    seen_runtime_keys: dict[tuple[str, str], dict[str, Any]] = {}

    for path in paths:
        payload = _load_config(path)
        bindings = payload.get("slot_bindings") or []
        if not isinstance(bindings, list) or not bindings:
            raise ValueError(f"{path}: slot_bindings must be a non-empty list")
        for binding in bindings:
            if not isinstance(binding, dict):
                raise ValueError(f"{path}: each slot binding must be an object")
            if binding.get("enabled") is False or binding.get("disabled") is True:
                continue
            row = _validate_binding(binding, path=path, warnings=warnings)
            slot = int(row["slot"])
            order_id = int(row["order_id"])
            runtime_key = (str(row["device_ip"]), str(row["device_name"]))
            if slot in seen_slots:
                raise ValueError(f"slot {slot} is duplicated in {path} and {seen_slots[slot]['source']}")
            if order_id and order_id in seen_orders:
                raise ValueError(f"order_id {order_id} is duplicated in {path} and {seen_orders[order_id]['source']}")
            if order_id:
                seen_orders[order_id] = row
            if runtime_key in seen_runtime_keys:
                raise ValueError(
                    f"runtime {runtime_key[0]} {runtime_key[1]} is duplicated in "
                    f"{path} and {seen_runtime_keys[runtime_key]['source']}"
                )
            seen_slots[slot] = row
            seen_runtime_keys[runtime_key] = row
            rows.append(row)
    return sorted(rows, key=lambda item: int(item["slot"])), warnings


def default_paths() -> list[Path]:
    config_dir = ROOT_DIR / "configs"
    pattern = re.compile(r"^xhs_register_backup(?:_standard|_device\d+(?:_slots\d+(?:-\d+)?|_slot\d+.*)?)\.json$")
    return [path for path in sorted(config_dir.glob("xhs_register_backup*.json")) if pattern.match(path.name)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate XHS register slot/device/order bindings")
    parser.add_argument("configs", nargs="*", type=Path, help="Config files to validate; defaults to standard + device slot configs")
    parser.add_argument("--json", action="store_true", help="Print machine-readable validation result")
    args = parser.parse_args()

    paths = [path.expanduser().resolve() for path in args.configs] or default_paths()
    try:
        rows, warnings = validate(paths)
    except Exception as exc:
        print(f"register slot validation failed: {exc}", file=sys.stderr)
        return 1

    result = {
        "ok": True,
        "config_count": len(paths),
        "slot_count": len(rows),
        "slots": rows,
        "warnings": warnings,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"OK: {len(rows)} slots across {len(paths)} config files")
        for row in rows:
            print(
                f"slot {row['slot']:02d}: {row['device_ip']} {row['device_name']} "
                f"adb/api={row['adb_port']}/{row['api_port']} order={row['order_id']}"
            )
        for warning in warnings:
            print(f"WARNING: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
