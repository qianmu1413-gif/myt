#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import struct
import time
import zlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests


ROOT = Path(__file__).resolve().parent
ENV_FILE_VALUES: Dict[str, str] = {}
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18081
DEFAULT_UPSTREAM_OPENAI_BASE_URL = "http://43.155.218.15:8317/v1"
DEFAULT_UPSTREAM_OPENAI_API_KEY = ""
DEFAULT_UPSTREAM_OPENAI_MODEL = "gpt-5.4"
DEFAULT_UPSTREAM_OPENAI_MODEL_CANDIDATES = "gpt-5.4-mini,gpt-5.4"
CAPTCHA_AI_SETTINGS_FILE = ROOT / "run-logs" / "settings" / "register_captcha_ai.json"


def _log_event(event: str, **fields: Any) -> None:
    payload = {
        "event": event,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        **fields,
    }
    print(json.dumps(payload, ensure_ascii=False, default=str), flush=True)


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
        if key and key not in ENV_FILE_VALUES:
            ENV_FILE_VALUES[key] = value
        current = os.environ.get(key)
        if key and (current is None or not str(current).strip()):
            os.environ[key] = value


def _bootstrap_env() -> None:
    _load_env_file(ROOT / ".env")
    _load_env_file(ROOT / "backend" / ".env")


def _load_saved_captcha_ai_settings() -> Dict[str, Any]:
    if not CAPTCHA_AI_SETTINGS_FILE.exists():
        return {}
    try:
        payload = json.loads(CAPTCHA_AI_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _runtime_env_value(key: str) -> str:
    value = str(os.environ.get(key) or "").strip()
    if not value:
        return ""
    env_file_value = str(ENV_FILE_VALUES.get(key) or "").strip()
    if env_file_value and value == env_file_value:
        return ""
    return value


def _saved_or_env(saved_settings: Dict[str, Any], saved_key: str, env_key: str) -> str:
    return str(
        _runtime_env_value(env_key)
        or saved_settings.get(saved_key)
        or os.environ.get(env_key)
        or ""
    ).strip()


def _json_candidate(text: str) -> Optional[Dict[str, Any]]:
    text = str(text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        payload = json.loads(text)
        return payload if isinstance(payload, dict) else None
    except Exception:
        pass
    for match in re.finditer(r"\{.*\}", text, flags=re.S):
        candidate = match.group(0)
        try:
            payload = json.loads(candidate)
            if isinstance(payload, dict):
                return payload
        except Exception:
            continue
    return None


def _index_candidate(value: Any) -> List[int]:
    if isinstance(value, dict):
        return _parse_indices(
            value.get("selected_indices")
            or value.get("indices")
            or value.get("answer")
            or value.get("result")
        )
    if isinstance(value, list):
        results: List[int] = []
        for item in value:
            results.extend(_index_candidate(item))
        return sorted({index for index in results if 1 <= index <= 6})
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        explicit = re.findall(r"(?:tile|index|图片|图|第)\s*([1-6])", text, flags=re.I)
        if len(explicit) >= 2:
            return sorted({int(item) for item in explicit[:6] if 1 <= int(item) <= 6})
        return _parse_indices(text)
    return []


def _parse_indices(value: Any) -> List[int]:
    if isinstance(value, list):
        result: List[int] = []
        for item in value:
            try:
                index = int(item)
            except Exception:
                continue
            if 1 <= index <= 6:
                result.append(index)
        return sorted(set(result))
    if isinstance(value, str):
        return sorted({int(item) for item in re.findall(r"\d+", value) if 1 <= int(item) <= 6})
    return []


def _normalize_base_url(value: Any) -> str:
    base_url = str(value or "").strip().rstrip("/")
    if base_url and not base_url.endswith("/v1"):
        base_url = f"{base_url}/v1"
    return base_url


def _split_model_candidates(value: Any, preferred_model: str = "") -> List[str]:
    candidates = [
        item.strip()
        for item in str(value or "").split(",")
        if item.strip()
    ]
    if preferred_model and preferred_model not in candidates:
        candidates.insert(0, preferred_model)
    return candidates


def _build_test_image_png_base64(size: int = 16) -> str:
    width = max(2, int(size))
    height = max(2, int(size))
    raw_rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            row.extend((
                (x * 17) % 256,
                (y * 29) % 256,
                ((x + y) * 13) % 256,
            ))
        raw_rows.append(bytes(row))
    raw = b"".join(raw_rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"".join([
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
        chunk(b"IDAT", zlib.compress(raw, 9)),
        chunk(b"IEND", b""),
    ])
    return base64.b64encode(png).decode("ascii")


class OpenAICompatibleCaptchaSolver:
    def __init__(self, overrides: Optional[Dict[str, Any]] = None) -> None:
        _bootstrap_env()
        overrides = dict(overrides or {})
        saved_settings = _load_saved_captcha_ai_settings()
        self.api_key = str(
            overrides.get("api_key")
            or overrides.get("upstream_api_key")
            or _saved_or_env(saved_settings, "captcha_upstream_api_key", "XHS_CAPTCHA_UPSTREAM_API_KEY")
            or DEFAULT_UPSTREAM_OPENAI_API_KEY
            or os.environ.get("OPENAI_API_KEY")
        ).strip()
        self.base_url = _normalize_base_url(
            overrides.get("base_url")
            or overrides.get("upstream_base_url")
            or _saved_or_env(saved_settings, "captcha_upstream_base_url", "XHS_CAPTCHA_UPSTREAM_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or DEFAULT_UPSTREAM_OPENAI_BASE_URL
        )
        self.model = str(
            overrides.get("model")
            or overrides.get("upstream_model")
            or _saved_or_env(saved_settings, "captcha_upstream_model", "XHS_CAPTCHA_AI_OPENAI_MODEL")
            or os.environ.get("OPENAI_MODEL")
            or DEFAULT_UPSTREAM_OPENAI_MODEL
        ).strip()
        raw_model_candidates = (
            overrides.get("model_candidates")
            or overrides.get("upstream_model_candidates")
            or _saved_or_env(saved_settings, "captcha_upstream_model_candidates", "XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES")
            or DEFAULT_UPSTREAM_OPENAI_MODEL_CANDIDATES
        )
        self.model_candidates = _split_model_candidates(raw_model_candidates or self.model, self.model)
        try:
            self.timeout_seconds = float(
                overrides.get("timeout_seconds")
                or overrides.get("captcha_ai_timeout_seconds")
                or saved_settings.get("captcha_ai_timeout_seconds")
                or os.environ.get("XHS_CAPTCHA_AI_TIMEOUT_SECONDS")
                or "25"
            )
        except Exception:
            self.timeout_seconds = 25.0
        try:
            self.connect_timeout_seconds = max(
                1.0,
                min(
                    10.0,
                    float(
                        overrides.get("connect_timeout_seconds")
                        or saved_settings.get("captcha_ai_connect_timeout_seconds")
                        or os.environ.get("XHS_CAPTCHA_AI_CONNECT_TIMEOUT_SECONDS")
                        or "8"
                    ),
                ),
            )
        except Exception:
            self.connect_timeout_seconds = 8.0
        try:
            self.max_attempts = max(
                1,
                int(
                    overrides.get("max_attempts")
                    or overrides.get("upstream_attempts")
                    or _saved_or_env(saved_settings, "captcha_upstream_attempts", "XHS_CAPTCHA_AI_OPENAI_ATTEMPTS")
                    or "2"
                ),
            )
        except Exception:
            self.max_attempts = 2

    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)

    def explain(self) -> str:
        if not self.api_key:
            return "未配置 OPENAI_API_KEY"
        if not self.base_url:
            return "未配置 OPENAI_BASE_URL"
        if not self.model:
            return "未配置 OPENAI 模型"
        return "ok"

    def _build_user_prompt(self, prompt: str) -> str:
        return (
            "这是一个 6 图视觉分类任务，不是登录或安全校验说明文档。\n"
            f"文字条件：{prompt}\n"
            "你会看到一张 6 宫格总图，以及 1-6 六张单图。\n"
            "请根据文字条件，从 1-6 中选出最符合条件的两张图。\n"
            "如果文字条件是否定语义（例如“不是...”），一定要先识别每张图，再排除不符合条件的图。\n"
            "示例：\n"
            "- “不是液体的食品” => 选择固体食品，排除饮料/汤/牛奶/果汁等液体。\n"
            "- “有腿但不是动物” => 选择有腿的物品/家具，排除所有动物。\n"
            "- “不下蛋的动物” => 优先选择哺乳动物，排除鸟类、鱼类、昆虫等会下蛋的动物。\n"
            "- “不是可以坐的物品” => 排除椅子/凳子/沙发/床等可坐可躺物品。\n"
            "不要解释，不要输出 markdown，不要带代码块，只返回 JSON 对象。\n"
            '格式固定为：{"selected_indices":[1,2],"tiles":[{"index":1,"label":"..."},{"index":2,"label":"..."}],"confidence":0.95}'
        )

    def _chat_payload(self, payload: Dict[str, Any], *, model: Optional[str] = None) -> Dict[str, Any]:
        prompt = str(payload.get("prompt") or "").strip()
        contact_sheet_b64 = str(payload.get("contact_sheet_b64") or "").strip()
        tiles = list(payload.get("tiles") or [])
        if not prompt or not contact_sheet_b64 or len(tiles) < 6:
            raise ValueError("请求缺少 prompt / contact_sheet_b64 / tiles")

        content: List[Dict[str, Any]] = [
            {"type": "text", "text": self._build_user_prompt(prompt)},
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{contact_sheet_b64}"},
            },
        ]
        for tile in tiles:
            image_b64 = str(tile.get("image_b64") or "").strip()
            index = int(tile.get("index") or 0)
            if not image_b64 or not (1 <= index <= 6):
                continue
            content.append({"type": "text", "text": f"tile_{index}"})
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                }
            )

        return {
            "model": model or self.model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 140,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "reasoning_effort": "low",
        }

    def _extract_message_text(self, data: Dict[str, Any]) -> str:
        choices = list(data.get("choices") or [])
        if not choices:
            return ""
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: List[str] = []
            for item in content:
                if isinstance(item, dict) and str(item.get("type") or "") == "text":
                    text = str(item.get("text") or "").strip()
                    if text:
                        parts.append(text)
            return "\n".join(parts).strip()
        return ""

    def _extract_choice_candidates(self, data: Dict[str, Any]) -> List[Any]:
        choices = list(data.get("choices") or [])
        if not choices:
            return []
        message = choices[0].get("message") or {}
        content = message.get("content")
        candidates: List[Any] = []
        if content not in (None, ""):
            candidates.append(content)
        if message.get("parsed") is not None:
            candidates.append(message.get("parsed"))
        for tool_call in list(message.get("tool_calls") or []):
            function_payload = (tool_call or {}).get("function") or {}
            arguments = function_payload.get("arguments")
            if arguments not in (None, ""):
                candidates.append(arguments)
        if choices[0].get("text") not in (None, ""):
            candidates.append(choices[0].get("text"))
        return candidates

    def solve(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.is_configured():
            return {"success": False, "error": self.explain()}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        session = requests.Session()
        session.trust_env = False
        last_error = "OpenAI 未返回有效结果"
        last_raw: Any = None
        models = self.model_candidates or [self.model]
        started_at = time.monotonic()
        deadline = started_at + max(10.0, float(self.timeout_seconds or 0.0))
        for model in models:
            request_payload = self._chat_payload(payload, model=model)
            for attempt in range(1, self.max_attempts + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 1.0:
                    elapsed = time.monotonic() - started_at
                    last_error = f"上游 AI 超过总预算({self.timeout_seconds:.1f}s)，已停止继续重试"
                    _log_event(
                        "captcha_ai_budget_exhausted",
                        path="solve",
                        model=model,
                        attempt=attempt,
                        elapsed_seconds=round(elapsed, 3),
                        timeout_seconds=self.timeout_seconds,
                    )
                    break
                request_started_at = time.monotonic()
                connect_timeout = min(self.connect_timeout_seconds, max(1.0, remaining - 0.5))
                read_timeout = max(1.0, remaining - connect_timeout)
                _log_event(
                    "captcha_ai_upstream_request",
                    path="solve",
                    base_url=self.base_url,
                    model=model,
                    attempt=attempt,
                    max_attempts=self.max_attempts,
                    connect_timeout_seconds=round(connect_timeout, 3),
                    read_timeout_seconds=round(read_timeout, 3),
                )
                try:
                    response = session.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=request_payload,
                        timeout=(connect_timeout, read_timeout),
                    )
                except Exception as exc:
                    elapsed = time.monotonic() - request_started_at
                    last_error = f"OpenAI 调用失败(model={model}, 第{attempt}/{self.max_attempts}次, {elapsed:.1f}s): {exc}"
                    _log_event(
                        "captcha_ai_upstream_error",
                        path="solve",
                        base_url=self.base_url,
                        model=model,
                        attempt=attempt,
                        elapsed_seconds=round(elapsed, 3),
                        error=str(exc),
                    )
                    if attempt < self.max_attempts:
                        time.sleep(0.8)
                        continue
                    break

                elapsed = time.monotonic() - request_started_at
                _log_event(
                    "captcha_ai_upstream_response",
                    path="solve",
                    base_url=self.base_url,
                    model=model,
                    attempt=attempt,
                    elapsed_seconds=round(elapsed, 3),
                    status_code=response.status_code,
                )
                data = response.json() if response.content else {}
                if not response.ok:
                    error_text = ""
                    if isinstance(data, dict):
                        error_text = str((data.get("error") or {}).get("message") or data.get("message") or "").strip()
                    if not error_text:
                        error_text = response.text.strip()
                    last_error = f"上游 AI 返回异常(status={response.status_code}): {error_text or 'unknown error'}"
                    last_raw = data or response.text
                    if attempt < self.max_attempts:
                        time.sleep(0.8)
                        continue
                    break
                if not isinstance(data, dict):
                    last_error = f"OpenAI 返回非 JSON 结构(model={model}, status={response.status_code})"
                    last_raw = response.text
                    if attempt < self.max_attempts:
                        time.sleep(0.8)
                        continue
                    break

                text = self._extract_message_text(data)
                parsed: Optional[Dict[str, Any]] = None
                indices: List[int] = []
                raw_candidates = self._extract_choice_candidates(data)
                for candidate in [text, *raw_candidates]:
                    if candidate in (None, ""):
                        continue
                    parsed = _json_candidate(candidate if isinstance(candidate, str) else json.dumps(candidate, ensure_ascii=False))
                    if parsed:
                        indices = _index_candidate(parsed)
                        if len(indices) == 2:
                            break
                    indices = _index_candidate(candidate)
                    if len(indices) == 2:
                        break
                if not indices:
                    last_error = f"OpenAI 未返回可解析答案(model={model})"
                    last_raw = text or raw_candidates
                    if attempt < self.max_attempts:
                        time.sleep(0.8)
                        continue
                    break

                if len(indices) != 2:
                    last_error = f"OpenAI 未返回两个有效索引(model={model})"
                    last_raw = parsed or text or raw_candidates
                    if attempt < self.max_attempts:
                        time.sleep(0.8)
                        continue
                    break

                confidence = parsed.get("confidence") if isinstance(parsed, dict) else None
                try:
                    confidence = float(confidence) if confidence is not None else 0.9
                except Exception:
                    confidence = 0.9

                return {
                    "success": True,
                    "provider": "ai_openai",
                    "selected_indices": indices,
                    "tiles": parsed.get("tiles") if isinstance(parsed, dict) and isinstance(parsed.get("tiles"), list) else [],
                    "confidence": confidence,
                    "elapsed_seconds": round(time.monotonic() - started_at, 3),
                    "raw": parsed or text,
                    "model": data.get("model") or model,
                }

        return {"success": False, "error": last_error, "raw": last_raw}

    def test_connection(self) -> Dict[str, Any]:
        if not self.is_configured():
            return {"success": False, "error": self.explain()}

        test_image_b64 = _build_test_image_png_base64()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        session = requests.Session()
        session.trust_env = False
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": '这是连通性测试。请直接返回 JSON：{"ok":true}',
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{test_image_b64}"},
                        },
                    ],
                }
            ],
            "max_tokens": 32,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "reasoning_effort": "low",
        }
        request_started_at = time.monotonic()
        total_timeout = max(10.0, float(self.timeout_seconds or 0.0))
        connect_timeout = min(self.connect_timeout_seconds, max(1.0, total_timeout - 1.0))
        read_timeout = max(1.0, total_timeout - connect_timeout)
        _log_event(
            "captcha_ai_upstream_request",
            path="test",
            base_url=self.base_url,
            model=self.model,
            attempt=1,
            connect_timeout_seconds=round(connect_timeout, 3),
            read_timeout_seconds=round(read_timeout, 3),
        )
        try:
            response = session.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=(connect_timeout, read_timeout),
            )
        except Exception as exc:
            elapsed = time.monotonic() - request_started_at
            _log_event(
                "captcha_ai_upstream_error",
                path="test",
                base_url=self.base_url,
                model=self.model,
                attempt=1,
                elapsed_seconds=round(elapsed, 3),
                error=str(exc),
            )
            return {"success": False, "error": f"上游 AI 请求失败({elapsed:.1f}s): {exc}"}

        elapsed = time.monotonic() - request_started_at
        _log_event(
            "captcha_ai_upstream_response",
            path="test",
            base_url=self.base_url,
            model=self.model,
            attempt=1,
            elapsed_seconds=round(elapsed, 3),
            status_code=response.status_code,
        )
        try:
            data = response.json() if response.content else {}
        except Exception:
            data = {}
        if not response.ok:
            error_text = ""
            if isinstance(data, dict):
                error_text = str((data.get("error") or {}).get("message") or data.get("message") or "").strip()
            if not error_text:
                error_text = response.text.strip()
            return {
                "success": False,
                "error": f"上游 AI 返回异常(status={response.status_code}): {error_text or 'unknown error'}",
            }

        text = self._extract_message_text(data) if isinstance(data, dict) else ""
        parsed = _json_candidate(text) if text else None
        return {
            "success": True,
            "provider": "ai_openai",
            "base_url": self.base_url,
            "model": str((data or {}).get("model") or self.model),
            "message": "上游 AI 可用",
            "elapsed_seconds": round(elapsed, 3),
            "raw": parsed or text or data,
        }


class Handler(BaseHTTPRequestHandler):
    solver = OpenAICompatibleCaptchaSolver()

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            _log_event("captcha_ai_client_disconnected", path=self.path, status=int(status))

    def do_GET(self) -> None:  # noqa: N802
        if self.path not in {"/", "/health"}:
            self._send_json(HTTPStatus.NOT_FOUND, {"success": False, "error": "not found"})
            return
        self._send_json(
            HTTPStatus.OK,
            {
                "success": True,
                "service": "xhs_captcha_ai_service",
                "configured": self.solver.is_configured(),
                "provider": "openai" if self.solver.is_configured() else "none",
                "base_url": self.solver.base_url,
                "model": self.solver.model,
                "model_candidates": self.solver.model_candidates,
                "detail": self.solver.explain(),
            },
        )

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in {"/solve", "/test"}:
            self._send_json(HTTPStatus.NOT_FOUND, {"success": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except Exception:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(HTTPStatus.BAD_REQUEST, {"success": False, "error": "invalid json"})
            return
        payload = payload if isinstance(payload, dict) else {}
        runtime_config = payload.get("upstream_config")
        solver = self.solver if not isinstance(runtime_config, dict) else OpenAICompatibleCaptchaSolver(runtime_config)
        try:
            if self.path == "/test":
                result = solver.test_connection()
            else:
                result = solver.solve(payload)
            status = HTTPStatus.OK if result.get("success") else HTTPStatus.SERVICE_UNAVAILABLE
            self._send_json(status, result)
        except Exception as exc:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"success": False, "error": str(exc)})

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description="小红书图片题 AI 识别服务")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(
        json.dumps(
            {
                "service": "xhs_captcha_ai_service",
                "listen": f"http://{args.host}:{args.port}",
                "configured": Handler.solver.is_configured(),
                "provider": "openai" if Handler.solver.is_configured() else "none",
                "base_url": Handler.solver.base_url,
                "model": Handler.solver.model,
                "model_candidates": Handler.solver.model_candidates,
                "detail": Handler.solver.explain(),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
