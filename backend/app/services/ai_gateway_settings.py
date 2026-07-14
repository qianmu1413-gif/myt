from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import httpx

from app.config import Settings, get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_DIR = PROJECT_ROOT / "run-logs"
AI_GATEWAY_SETTINGS_FILE = RUN_LOGS_DIR / "settings" / "ai_gateway.json"
CAPTCHA_AI_SETTINGS_FILE = RUN_LOGS_DIR / "settings" / "register_captcha_ai.json"

DEFAULT_AI_BASE_URL = "https://366678.xyz/v1"
DEFAULT_TEXT_MODEL = "gpt-5.4-mini"
DEFAULT_IMAGE_MODEL = "gpt-image-2"
SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I),
    re.compile(r"(Authorization\s*[:=]\s*)([^\s,;}{\"']+)", re.I),
    re.compile(r"(api[_-]?key\s*[:=]\s*)([^\s,;}{\"']+)", re.I),
    re.compile(r"sk-[A-Za-z0-9._-]{8,}"),
)


def _normalize_base_url(value: Any) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    if parts.scheme and parts.netloc and (parts.path in {"", "/"}):
        text = f"{text}/v1"
    return text.rstrip("/")


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes", "on", "y"}:
        return True
    if text in {"0", "false", "no", "off", "n"}:
        return False
    return default


def _as_timeout(value: Any, default: float = 60.0) -> float:
    try:
        return max(3.0, min(120.0, float(value)))
    except Exception:
        return default


def redact_ai_secret_text(text: Any, *secrets: Any) -> str:
    redacted = str(text or "")
    for secret in secrets:
        value = str(secret or "").strip()
        if value:
            redacted = redacted.replace(value, "[redacted]")
    redacted = SECRET_PATTERNS[0].sub("Bearer [redacted]", redacted)
    redacted = SECRET_PATTERNS[1].sub(r"\1[redacted]", redacted)
    redacted = SECRET_PATTERNS[2].sub(r"\1[redacted]", redacted)
    redacted = SECRET_PATTERNS[3].sub("sk-[redacted]", redacted)
    return redacted


def _settings_defaults(settings: Optional[Settings] = None) -> Dict[str, Any]:
    source = settings or get_settings()
    shared_base_url = str(source.COVER_AI_BASE_URL or source.COVER_TEXT_BASE_URL or DEFAULT_AI_BASE_URL).strip()
    shared_api_key = str(source.COVER_AI_API_KEY or source.COVER_TEXT_API_KEY or "").strip()
    text_base_url = str(source.COVER_TEXT_BASE_URL or shared_base_url or DEFAULT_AI_BASE_URL).strip()
    text_api_key = str(source.COVER_TEXT_API_KEY or shared_api_key or "").strip()
    image_base_url = str(source.COVER_IMAGE_BASE_URL or shared_base_url or text_base_url).strip()
    image_api_key = str(source.COVER_IMAGE_API_KEY or shared_api_key or text_api_key).strip()
    return {
        "enabled": True,
        "base_url": _normalize_base_url(text_base_url),
        "api_key": text_api_key,
        "text_model": str(source.COVER_TEXT_MODEL or DEFAULT_TEXT_MODEL).strip(),
        "image_base_url": _normalize_base_url(image_base_url),
        "image_api_key": image_api_key,
        "image_model": str(source.COVER_IMAGE_MODEL or DEFAULT_IMAGE_MODEL).strip(),
        "image_strict_model_match": bool(source.COVER_IMAGE_STRICT_MODEL_MATCH),
        "timeout_seconds": float(source.COVER_AI_TIMEOUT_SECONDS or 60.0),
        "apply_to_captcha": True,
    }


def sanitize_ai_gateway_settings(payload: Optional[Dict[str, Any]] = None, settings: Optional[Settings] = None) -> Dict[str, Any]:
    defaults = _settings_defaults(settings)
    data = {**defaults, **dict(payload or {})}
    data["enabled"] = _as_bool(data.get("enabled"), True)
    data["base_url"] = _normalize_base_url(data.get("base_url") or defaults["base_url"])
    data["api_key"] = str(data.get("api_key") or "").strip()
    data["text_model"] = str(data.get("text_model") or defaults["text_model"] or DEFAULT_TEXT_MODEL).strip()
    data["image_base_url"] = _normalize_base_url(data.get("image_base_url") or data["base_url"])
    data["image_api_key"] = str(data.get("image_api_key") or data.get("api_key") or "").strip()
    data["image_model"] = str(data.get("image_model") or defaults["image_model"] or DEFAULT_IMAGE_MODEL).strip()
    data["image_strict_model_match"] = _as_bool(data.get("image_strict_model_match"), bool(defaults["image_strict_model_match"]))
    data["timeout_seconds"] = _as_timeout(data.get("timeout_seconds"), float(defaults["timeout_seconds"] or 60.0))
    data["apply_to_captcha"] = _as_bool(data.get("apply_to_captcha"), True)
    return data


def load_ai_gateway_settings(settings: Optional[Settings] = None) -> Dict[str, Any]:
    defaults = _settings_defaults(settings)
    if not AI_GATEWAY_SETTINGS_FILE.exists():
        return sanitize_ai_gateway_settings(defaults, settings)
    try:
        payload = json.loads(AI_GATEWAY_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return sanitize_ai_gateway_settings(defaults, settings)
    if not isinstance(payload, dict):
        return sanitize_ai_gateway_settings(defaults, settings)
    return sanitize_ai_gateway_settings({**defaults, **payload}, settings)


def save_ai_gateway_settings(payload: Dict[str, Any], settings: Optional[Settings] = None) -> Dict[str, Any]:
    current = load_ai_gateway_settings(settings)
    merged = {**current, **dict(payload or {})}
    incoming_api_key = str((payload or {}).get("api_key") or "").strip()
    incoming_image_key = str((payload or {}).get("image_api_key") or "").strip()
    current_api_key = str(current.get("api_key") or "").strip()
    current_image_key = str(current.get("image_api_key") or "").strip()
    if incoming_api_key and not incoming_image_key and (not current_image_key or current_image_key == current_api_key):
        merged["image_api_key"] = incoming_api_key
    for key in ("api_key", "image_api_key"):
        if key in payload and not str(payload.get(key) or "").strip():
            merged[key] = current.get(key) or ""
    normalized = sanitize_ai_gateway_settings(merged, settings)
    normalized["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    AI_GATEWAY_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    AI_GATEWAY_SETTINGS_FILE.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    if normalized.get("apply_to_captcha"):
        sync_captcha_ai_upstream(normalized)
    return normalized


def _mask_secret_preview(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return f"{text[:3]}***{text[-2:]}"


def public_ai_gateway_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    public = dict(payload or {})
    for key in ("api_key", "image_api_key"):
        value = str(public.get(key) or "").strip()
        public[f"{key}_set"] = bool(value)
        public[f"{key}_preview"] = _mask_secret_preview(value)
        public[key] = ""
    public["configured"] = bool(public.get("enabled") and public.get("base_url") and public.get("api_key_set") and public.get("text_model"))
    return public


def _load_json_file(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def sync_captcha_ai_upstream(ai_settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    config = sanitize_ai_gateway_settings(ai_settings or load_ai_gateway_settings())
    if not (config.get("base_url") and config.get("api_key") and config.get("text_model")):
        return _load_json_file(CAPTCHA_AI_SETTINGS_FILE)
    current = _load_json_file(CAPTCHA_AI_SETTINGS_FILE)
    model = str(config.get("text_model") or DEFAULT_TEXT_MODEL).strip()
    existing_candidates = [
        item.strip()
        for item in str(current.get("captcha_upstream_model_candidates") or "").split(",")
        if item.strip()
    ]
    candidates = []
    for item in [model, *existing_candidates, "gpt-5.4"]:
        if item and item not in candidates:
            candidates.append(item)
    merged = {
        **current,
        "captcha_solver": current.get("captcha_solver") or "jshook",
        "captcha_ai_prefer": True if current.get("captcha_ai_prefer") is not False else False,
        "captcha_upstream_base_url": config["base_url"],
        "captcha_upstream_api_key": config["api_key"],
        "captcha_upstream_model": model,
        "captcha_upstream_model_candidates": ",".join(candidates),
        "captcha_upstream_attempts": int(current.get("captcha_upstream_attempts") or 2),
    }
    CAPTCHA_AI_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CAPTCHA_AI_SETTINGS_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


async def test_ai_gateway_settings(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    current = load_ai_gateway_settings()
    incoming = dict(payload or {})
    merged = {**current, **incoming}
    if "api_key" in incoming and not str(incoming.get("api_key") or "").strip():
        merged["api_key"] = current.get("api_key") or ""
    config = sanitize_ai_gateway_settings(merged)
    if not config.get("base_url") or not config.get("api_key") or not config.get("text_model"):
        return {
            "success": False,
            "message": "AI 接口缺少 Base URL、API Key 或文本模型",
            "data": public_ai_gateway_settings(config),
        }

    url = f"{config['base_url']}/chat/completions"
    request_payload = {
        "model": config["text_model"],
        "messages": [
            {"role": "system", "content": "只回复 JSON。"},
            {"role": "user", "content": '{"ping":"ok"}'},
        ],
        "temperature": 0,
        "max_tokens": 32,
        "response_format": {"type": "json_object"},
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=min(float(config.get("timeout_seconds") or 60.0), 15.0)) as client:
            response = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {config['api_key']}",
                    "Content-Type": "application/json",
                },
                json=request_payload,
            )
    except Exception as exc:
        detail = redact_ai_secret_text(str(exc)[:160], config.get("api_key"), config.get("image_api_key"))
        return {
            "success": False,
            "message": f"AI 接口不可用：{detail}",
            "data": {
                **public_ai_gateway_settings(config),
                "endpoint": url,
                "latency_ms": int((time.perf_counter() - started) * 1000),
            },
        }

    latency_ms = int((time.perf_counter() - started) * 1000)
    if response.status_code >= 400:
        detail = redact_ai_secret_text(response.text[:220], config.get("api_key"), config.get("image_api_key"))
        return {
            "success": False,
            "message": f"AI 接口不可用：HTTP {response.status_code} {detail}",
            "data": {
                **public_ai_gateway_settings(config),
                "endpoint": url,
                "status_code": response.status_code,
                "latency_ms": latency_ms,
            },
        }
    try:
        body = response.json()
    except Exception:
        return {
            "success": False,
            "message": "AI 接口返回非 JSON",
            "data": {
                **public_ai_gateway_settings(config),
                "endpoint": url,
                "status_code": response.status_code,
                "latency_ms": latency_ms,
            },
        }

    choices = body.get("choices") or []
    content = ""
    if choices:
        content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
    if not content:
        return {
            "success": False,
            "message": "AI 接口连通但没有返回文本",
            "data": {
                **public_ai_gateway_settings(config),
                "endpoint": url,
                "status_code": response.status_code,
                "latency_ms": latency_ms,
            },
        }
    return {
        "success": True,
        "message": f"AI 接口可用，响应 {latency_ms}ms",
        "data": {
            **public_ai_gateway_settings(config),
            "endpoint": url,
            "status_code": response.status_code,
            "latency_ms": latency_ms,
            "content_preview": content[:80],
        },
    }
