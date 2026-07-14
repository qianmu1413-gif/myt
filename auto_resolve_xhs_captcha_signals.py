#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional


ROOT = Path(__file__).resolve().parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.openai_vision_captcha import OpenAIVisionCaptchaSolver  # noqa: E402
import xhs_captcha_jshook as local_solver  # noqa: E402


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key and key not in os.environ:
            os.environ[key] = value


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _iter_instruction_files(roots: Iterable[Path]) -> Iterable[Path]:
    for root in roots:
        if not root.exists():
            continue
        yield from root.rglob("*_manual_instructions.json")


def _build_payload(instruction: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    screenshot_path = str(instruction.get("screenshot_path") or "").strip()
    hierarchy_path = str(instruction.get("hierarchy_path") or "").strip()
    if not screenshot_path or not hierarchy_path:
        return None
    hierarchy_file = Path(hierarchy_path)
    if not hierarchy_file.exists():
        return None
    return {
        "screen": {
            "screenshot_path": screenshot_path,
            "hierarchy_xml": hierarchy_file.read_text(encoding="utf-8", errors="ignore"),
        }
    }


def _analysis_from_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    xml = str((payload.get("screen") or {}).get("hierarchy_xml") or "")
    prompt = ""
    try:
        prompt = str(local_solver._extract_prompt(xml) or "").strip()
    except Exception:
        prompt = ""
    return {
        "prompt": prompt,
        "state": "ready" if prompt else "unknown",
        "blank_tile_count": 0,
    }


def _solve(payload: Dict[str, Any], ai_solver: OpenAIVisionCaptchaSolver) -> Dict[str, Any]:
    local_response = local_solver.solve_payload(payload)
    if local_response.get("success"):
        return {
            "success": True,
            "provider": "local",
            "payload": local_response,
        }

    analysis = _analysis_from_payload(payload)
    if not analysis.get("prompt"):
        return {
            "success": False,
            "error": local_response.get("error") or "无法识别验证码题目",
            "payload": local_response,
        }

    if ai_solver.is_configured():
        ai_response = ai_solver.solve(payload=payload, analysis=analysis, local_solver_module=local_solver)
        if ai_response.get("success"):
            return {
                "success": True,
                "provider": "openai",
                "payload": ai_response.get("payload") or {},
            }
        return {
            "success": False,
            "error": ai_response.get("error") or local_response.get("error") or "AI 未返回可执行结果",
            "payload": ai_response.get("payload") or local_response,
        }

    return {
        "success": False,
        "error": local_response.get("error") or "本地求解失败，且未配置 AI",
        "payload": local_response,
    }


def _tap_actions(adb_device: str, actions: Iterable[Dict[str, Any]]) -> None:
    subprocess.run(
        ["adb", "connect", adb_device],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for action in actions:
        if action.get("type") != "tap":
            continue
        x = int(action.get("x"))
        y = int(action.get("y"))
        subprocess.run(
            ["adb", "-s", adb_device, "shell", "input", "tap", str(x), str(y)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        delay_ms = int(action.get("delay_ms") or 0)
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)


def _resolve_instruction(path: Path, ai_solver: OpenAIVisionCaptchaSolver) -> Optional[str]:
    instruction = _read_json(path)
    signal_path = Path(str(instruction.get("signal_path") or "")).expanduser()
    if not signal_path.exists():
        return None
    signal = _read_json(signal_path)
    if str(signal.get("status") or "").strip().lower() != "pending":
        return None

    payload = _build_payload(instruction)
    if not payload:
        return f"{path.name}: 缺少截图或层级文件"

    context = instruction.get("context") or {}
    adb_device = str(context.get("adb_device") or "").strip()
    if not adb_device:
        return f"{path.name}: 缺少 adb_device"

    result = _solve(payload, ai_solver)
    if not result.get("success"):
        note = str(result.get("error") or "未求解成功")
        _write_json(
            signal_path,
            {
                "status": "failed",
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "stage": instruction.get("stage"),
                "note": note,
            },
        )
        return f"{path.name}: 求解失败 -> {note}"

    actions = list((result.get("payload") or {}).get("actions") or [])
    if len(actions) < 3:
        _write_json(
            signal_path,
            {
                "status": "failed",
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "stage": instruction.get("stage"),
                "note": "缺少可执行点击动作",
            },
        )
        return f"{path.name}: 缺少动作"

    try:
        _tap_actions(adb_device, actions)
    except subprocess.CalledProcessError as exc:
        _write_json(
            signal_path,
            {
                "status": "failed",
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "stage": instruction.get("stage"),
                "note": f"adb action failed: {exc}",
            },
        )
        return f"{path.name}: adb 执行失败 -> {exc}"
    _write_json(
        signal_path,
        {
            "status": "done",
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stage": instruction.get("stage"),
            "note": f"auto-resolved by {result.get('provider')}",
        },
    )
    return f"{path.name}: 已处理 ({result.get('provider')})"


def main() -> int:
    _load_env_file(BACKEND_DIR / ".env")
    ai_solver = OpenAIVisionCaptchaSolver(timeout_seconds=30)
    roots = [
        ROOT / "run-logs" / "ctf-scenarios",
        ROOT / "run-logs" / "registrations",
        ROOT / "run-logs" / "fast-batch",
    ]
    seen_mtime: Dict[Path, float] = {}
    print("watching manual captcha signals...")
    while True:
        for instruction_path in _iter_instruction_files(roots):
            try:
                mtime = instruction_path.stat().st_mtime
            except FileNotFoundError:
                continue
            if seen_mtime.get(instruction_path) == mtime:
                continue
            seen_mtime[instruction_path] = mtime
            try:
                message = _resolve_instruction(instruction_path, ai_solver)
            except Exception as exc:
                message = f"{instruction_path.name}: watcher error -> {exc}"
            if message:
                print(message, flush=True)
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
