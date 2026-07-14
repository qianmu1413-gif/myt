import secrets
from typing import Optional

from fastapi import WebSocket
from starlette.requests import Request

from app.config import get_settings


PROTECTED_HTTP_PREFIXES = ("/api/",)
PROTECTED_HTTP_EXACT_PATHS = ("/api", "/docs", "/redoc", "/openapi.json")


def console_api_token() -> str:
    return str(getattr(get_settings(), "CONSOLE_API_TOKEN", "") or "").strip()


def console_api_auth_enabled() -> bool:
    return bool(console_api_token())


def _token_header_name() -> str:
    return str(getattr(get_settings(), "CONSOLE_API_TOKEN_HEADER", "X-Console-Token") or "X-Console-Token")


def _token_query_name() -> str:
    return str(getattr(get_settings(), "CONSOLE_API_TOKEN_QUERY", "access_token") or "access_token")


def _matches_configured_token(value: Optional[str]) -> bool:
    expected = console_api_token()
    candidate = str(value or "").strip()
    if not expected or not candidate:
        return False
    return secrets.compare_digest(candidate, expected)


def _bearer_token(value: Optional[str]) -> str:
    text = str(value or "").strip()
    prefix = "Bearer "
    if text.startswith(prefix):
        return text[len(prefix):].strip()
    return ""


def http_request_requires_console_token(request: Request) -> bool:
    if not console_api_auth_enabled():
        return False
    if request.method.upper() == "OPTIONS":
        return False

    path = request.url.path
    if path in PROTECTED_HTTP_EXACT_PATHS:
        return True
    return any(path.startswith(prefix) for prefix in PROTECTED_HTTP_PREFIXES)


def http_request_has_console_token(request: Request) -> bool:
    header_token = request.headers.get(_token_header_name())
    if _matches_configured_token(header_token):
        return True
    return _matches_configured_token(_bearer_token(request.headers.get("authorization")))


async def websocket_has_console_token(websocket: WebSocket) -> bool:
    if not console_api_auth_enabled():
        return True

    query_token = websocket.query_params.get(_token_query_name()) or websocket.query_params.get("token")
    if _matches_configured_token(query_token):
        return True

    await websocket.close(code=1008)
    return False
