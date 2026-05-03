from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional, Sequence, Union


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "save_rednote_draft_slot7.py"


@dataclass(frozen=True)
class XHSNotePublishRuntime:
    host: str
    adb_port: int
    api_port: int


@dataclass(frozen=True)
class XHSNotePublishOptions:
    mode: str = "publish"
    title: str = ""
    body: str = ""
    topics: Sequence[str] = ()
    image_paths: Sequence[Union[str, Path]] = ()
    cover_image: Optional[Union[str, Path]] = None
    remote_album_dir: str = ""
    album_name: str = ""
    timeout_seconds: int = 420


def _resolve_python() -> str:
    return (
        os.environ.get("XHS_PUBLISH_PYTHON")
        or shutil.which("python3")
        or sys.executable
    )


def _ensure_list(values: Any) -> list[Any]:
    if values is None:
        return []
    if isinstance(values, (list, tuple, set)):
        return list(values)
    return [values]


def normalize_topics(values: Iterable[Any]) -> list[str]:
    topics: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        text = re.sub(r"^(?:话题|topics?)\s*[:：]\s*", "", text, flags=re.IGNORECASE).strip()
        if not text:
            continue
        if "#" in text:
            parts = [
                item.strip().lstrip("#").strip()
                for segment in text.split("#")
                for item in re.split(r"[\n,，]+", segment)
                if item.strip()
            ]
        else:
            parts = [
                item.strip().lstrip("#").strip()
                for item in re.split(r"[\n,，]+", text)
                if item.strip()
            ]
        for item in parts:
            if item and item not in topics:
                topics.append(item)
    return topics


def resolve_image_paths(
    *,
    cover_image: Optional[Union[str, Path]] = None,
    image_paths: Optional[Sequence[Union[str, Path]]] = None,
) -> list[Path]:
    ordered: list[Path] = []
    seen: set[str] = set()
    for raw in [cover_image, *(_ensure_list(image_paths) if image_paths is not None else [])]:
        if raw in (None, ""):
            continue
        path = Path(str(raw)).expanduser().resolve()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(path)
    return ordered


def extract_json_result(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        text = str(line or "").strip()
        if not (text.startswith("{") and text.endswith("}")):
            continue
        try:
            parsed = json.loads(text)
        except Exception:
            continue
        if isinstance(parsed, dict) and "success" in parsed:
            return parsed
    raise RuntimeError("脚本执行完成，但未解析到结果 JSON")


def build_command(
    runtime: XHSNotePublishRuntime,
    *,
    options: XHSNotePublishOptions,
) -> list[str]:
    if not SCRIPT_PATH.exists():
        raise FileNotFoundError(f"发布脚本不存在: {SCRIPT_PATH}")

    command = [
        _resolve_python(),
        str(SCRIPT_PATH),
        "--mode",
        str(options.mode or "publish"),
        "--host",
        str(runtime.host),
        "--adb-port",
        str(int(runtime.adb_port)),
        "--api-port",
        str(int(runtime.api_port)),
    ]

    title = str(options.title or "").strip()
    body = str(options.body or "").strip()
    if title:
        command.extend(["--title", title])
    if body:
        command.extend(["--body", body])

    for topic in normalize_topics(options.topics):
        command.extend(["--topic", f"#{topic}"])

    image_paths = resolve_image_paths(
        cover_image=options.cover_image,
        image_paths=options.image_paths,
    )
    if image_paths and options.cover_image not in (None, ""):
        command.extend(["--cover-image", str(image_paths[0])])
        image_paths = image_paths[1:]

    for image_path in image_paths:
        command.extend(["--image", str(image_path)])

    remote_album_dir = str(options.remote_album_dir or "").strip()
    album_name = str(options.album_name or "").strip()
    if remote_album_dir:
        command.extend(["--remote-album-dir", remote_album_dir])
    if album_name:
        command.extend(["--album-name", album_name])
    return command


async def run_note_publish(
    runtime: XHSNotePublishRuntime,
    *,
    options: XHSNotePublishOptions,
    line_callback: Optional[Callable[[str], Union[None, Awaitable[None]]]] = None,
) -> dict[str, Any]:
    command = build_command(runtime, options=options)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(REPO_ROOT),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    timeout_seconds = max(int(options.timeout_seconds or 420), 30)
    stdout_lines: list[str] = []

    async def _emit_line(text: str) -> None:
        if line_callback is None:
            return
        try:
            maybe_awaitable = line_callback(text)
            if inspect.isawaitable(maybe_awaitable):
                await maybe_awaitable
        except Exception:
            return

    async def _pump_stdout() -> None:
        while True:
            raw = await process.stdout.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").rstrip()
            stdout_lines.append(text)
            await _emit_line(text)

    try:
        await asyncio.wait_for(
            asyncio.gather(_pump_stdout(), process.wait()),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        process.kill()
        await asyncio.gather(_pump_stdout(), process.wait(), return_exceptions=True)
        stdout_excerpt = "\n".join(stdout_lines[-24:])
        detail = f"\n最近输出:\n{stdout_excerpt}" if stdout_excerpt else ""
        raise TimeoutError(f"笔记发布超时（>{timeout_seconds} 秒）{detail}") from exc

    stdout_text = "\n".join(stdout_lines)
    if process.returncode != 0:
        raise RuntimeError(stdout_text.strip() or f"发布脚本退出码异常: {process.returncode}")

    result = extract_json_result(stdout_text)
    result["device_runtime"] = {
        "host": runtime.host,
        "adb_port": int(runtime.adb_port),
        "api_port": int(runtime.api_port),
    }
    result["command"] = command
    result["stdout_excerpt"] = "\n".join(stdout_text.splitlines()[-24:])
    return result
