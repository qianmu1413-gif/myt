from __future__ import annotations

from dataclasses import dataclass
from time import time
from typing import Any, Iterable, Optional

import requests
from loguru import logger


class KuaiDaiLiConfigError(RuntimeError):
    """Raised when the local KuaiDaiLi configuration is incomplete."""


class KuaiDaiLiAPIError(RuntimeError):
    """Raised when KuaiDaiLi returns an application-level error."""


@dataclass(frozen=True)
class KuaiDaiLiCredentials:
    secret_id: str
    secret_key: str


class KuaiDaiLiClient:
    """Small wrapper around the official KuaiDaiLi DPS/order APIs."""

    AUTH_BASE_URL = "https://auth.kdlapi.com/api"
    DEV_BASE_URL = "https://dev.kdlapi.com/api"
    DPS_BASE_URL = "https://dps.kdlapi.com/api"

    def __init__(
        self,
        order_credentials: KuaiDaiLiCredentials,
        *,
        order_id: Optional[str] = None,
        account_credentials: Optional[KuaiDaiLiCredentials] = None,
        plaintext_signature: bool = False,
        timeout: int = 15,
        session: Optional[requests.Session] = None,
    ):
        self.order_credentials = order_credentials
        self.order_id = (order_id or "").strip() or None
        self.account_credentials = account_credentials
        self.plaintext_signature = plaintext_signature
        self.timeout = timeout
        self.session = session or requests.Session()
        self._token_cache: dict[str, tuple[str, float]] = {}

    @property
    def has_account_credentials(self) -> bool:
        return self.account_credentials is not None

    def close(self):
        self.session.close()

    def _mask_secret_id(self, secret_id: str) -> str:
        if len(secret_id) <= 6:
            return "***"
        return f"{secret_id[:3]}***{secret_id[-3:]}"

    def _request_token(self, credentials: KuaiDaiLiCredentials) -> str:
        cache_key = credentials.secret_id
        cached = self._token_cache.get(cache_key)
        now = time()
        if cached and cached[1] > now + 60:
            return cached[0]

        response = self.session.post(
            f"{self.AUTH_BASE_URL}/get_secret_token",
            data={
                "secret_id": credentials.secret_id,
                "secret_key": credentials.secret_key,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()

        if payload.get("code") != 0:
            message = payload.get("msg") or payload.get("message") or "unknown error"
            raise KuaiDaiLiAPIError(f"get_secret_token failed: {message}")

        data = payload.get("data") or {}
        token = str(data.get("secret_token") or "").strip()
        expire_time = int(data.get("expired_at") or 0)
        if not token:
            raise KuaiDaiLiAPIError("get_secret_token returned an empty token")

        self._token_cache[cache_key] = (token, float(expire_time or int(now + 3600)))
        return token

    def _build_auth_params(self, credentials: KuaiDaiLiCredentials) -> dict[str, str]:
        if self.plaintext_signature:
            return {
                "secret_id": credentials.secret_id,
                "signature": credentials.secret_key,
            }

        return {
            "secret_id": credentials.secret_id,
            "signature": self._request_token(credentials),
        }

    def _request_json(
        self,
        *,
        base_url: str,
        path: str,
        credentials: KuaiDaiLiCredentials,
        params: Optional[dict[str, Any]] = None,
        method: str = "GET",
    ) -> dict[str, Any]:
        payload = self._build_auth_params(credentials)
        for key, value in (params or {}).items():
            if value is not None:
                payload[key] = value

        url = f"{base_url}{path}"
        response = self.session.request(
            method.upper(),
            url,
            params=payload if method.upper() == "GET" else None,
            data=payload if method.upper() != "GET" else None,
            timeout=self.timeout,
        )
        response.raise_for_status()
        result = response.json()

        if result.get("code") != 0:
            message = result.get("msg") or result.get("message") or "unknown error"
            logger.warning(
                "KuaiDaiLi API failed: path={}, secret_id={}, code={}, message={}",
                path,
                self._mask_secret_id(credentials.secret_id),
                result.get("code"),
                message,
            )
            raise KuaiDaiLiAPIError(f"{path} failed: {message}")

        return result

    def _require_account_credentials(self) -> KuaiDaiLiCredentials:
        if not self.account_credentials:
            raise KuaiDaiLiConfigError("KDL account credentials are not configured")
        return self.account_credentials

    @staticmethod
    def _normalize_protocol(protocol: str | int) -> str:
        value = str(protocol).strip().lower()
        if value in {"1", "http"}:
            return "1"
        if value in {"2", "https"}:
            return "2"
        if value in {"3", "socks5", "socks"}:
            return "3"
        raise ValueError(f"Unsupported KuaiDaiLi protocol: {protocol}")

    def get_proxy(
        self,
        *,
        num: int = 1,
        protocol: str | int = "http",
        include_auth: bool = False,
        include_expire_time: bool = False,
        separator: int = 1,
    ) -> dict[str, Any]:
        result = self._request_json(
            base_url=self.DPS_BASE_URL,
            path="/getdps",
            credentials=self.order_credentials,
            params={
                "num": str(max(1, min(int(num), 100))),
                "pt": self._normalize_protocol(protocol),
                "format": "json",
                "sep": str(separator),
                "f_auth": 1 if include_auth else None,
                "f_et": 1 if include_expire_time else None,
            },
        )
        return result.get("data") or {}

    def get_proxy_text(
        self,
        *,
        num: int = 1,
        protocol: str | int = "http",
        separator: int = 1,
    ) -> str:
        payload = self._build_auth_params(self.order_credentials)
        payload.update(
            {
                "num": str(max(1, min(int(num), 100))),
                "pt": self._normalize_protocol(protocol),
                "format": "text",
                "sep": str(separator),
            }
        )
        response = self.session.get(
            f"{self.DPS_BASE_URL}/getdps",
            params=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.text.strip()

    def get_ip_balance(self) -> dict[str, Any]:
        result = self._request_json(
            base_url=self.DEV_BASE_URL,
            path="/getipbalance",
            credentials=self.order_credentials,
        )
        return result.get("data") or {}

    def get_account_balance(self) -> dict[str, Any]:
        result = self._request_json(
            base_url=self.DEV_BASE_URL,
            path="/getaccountbalance",
            credentials=self._require_account_credentials(),
        )
        return result.get("data") or {}

    def get_proxy_authorization(self, *, plaintext: bool = True) -> dict[str, Any]:
        result = self._request_json(
            base_url=self.DEV_BASE_URL,
            path="/getproxyauthorization",
            credentials=self.order_credentials,
            params={"plaintext": 1 if plaintext else None},
        )
        return result.get("data") or {}

    def get_my_ip(self, *, use_account_credentials: bool = False) -> str:
        credentials = self.order_credentials
        if use_account_credentials:
            credentials = self._require_account_credentials()

        result = self._request_json(
            base_url=self.DEV_BASE_URL,
            path="/getmyip",
            credentials=credentials,
        )
        data = result.get("data") or {}
        current_ip = str(data.get("ip") or "").strip()
        if not current_ip:
            raise KuaiDaiLiAPIError("getmyip returned an empty ip")
        return current_ip

    def get_ip_whitelist(self) -> dict[str, Any]:
        result = self._request_json(
            base_url=self.DEV_BASE_URL,
            path="/getipwhitelist",
            credentials=self.order_credentials,
        )
        data = result.get("data") or {}
        data["ipwhitelist"] = data.get("ipwhitelist") or []
        if data.get("whitelist_quantity") is None and data.get("limit") is not None:
            data["whitelist_quantity"] = data.get("limit")
        return data

    def add_white_ip(self, ips: Iterable[str]) -> dict[str, Any]:
        cleaned_ips = [str(ip).strip() for ip in ips if str(ip).strip()]
        if not cleaned_ips:
            raise ValueError("No whitelist IPs provided")

        result = self._request_json(
            base_url=self.DEV_BASE_URL,
            path="/addwhiteip",
            credentials=self.order_credentials,
            params={"iplist": ",".join(cleaned_ips)},
        )
        return result.get("data") or {}

    def ensure_white_ip(self, ip: Optional[str] = None) -> dict[str, Any]:
        current_ip = (ip or "").strip() or self.get_my_ip()
        whitelist_data = self.get_ip_whitelist()
        whitelist = [str(item).strip() for item in whitelist_data.get("ipwhitelist") or [] if str(item).strip()]
        limit = int(
            whitelist_data.get("whitelist_quantity")
            or whitelist_data.get("limit")
            or 0
        )

        if current_ip in whitelist:
            return {
                "ip": current_ip,
                "added": False,
                "whitelist": whitelist,
                "whitelist_quantity": limit,
            }

        if limit and len(whitelist) >= limit:
            raise KuaiDaiLiAPIError(
                f"IP whitelist is full ({len(whitelist)}/{limit}), cannot add {current_ip}"
            )

        self.add_white_ip([current_ip])
        whitelist.append(current_ip)
        return {
            "ip": current_ip,
            "added": True,
            "whitelist": whitelist,
            "whitelist_quantity": limit,
        }

    def build_playwright_proxy(self, proxy_endpoint: str) -> dict[str, str]:
        authorization = self.get_proxy_authorization(plaintext=True)
        username = str(authorization.get("username") or "").strip()
        password = str(authorization.get("password") or "").strip()

        proxy_config = {"server": f"http://{proxy_endpoint}"}
        if username and password:
            proxy_config["username"] = username
            proxy_config["password"] = password
        return proxy_config


def build_kuaidaili_client_from_settings():
    from app.config import get_settings

    settings = get_settings()
    order_secret_id = (settings.KDL_ORDER_SECRET_ID or "").strip()
    order_secret_key = (settings.KDL_ORDER_SECRET_KEY or "").strip()
    if not order_secret_id or not order_secret_key:
        raise KuaiDaiLiConfigError("KDL order credentials are not configured")

    account_secret_id = (settings.KDL_ACCOUNT_SECRET_ID or "").strip()
    account_secret_key = (settings.KDL_ACCOUNT_SECRET_KEY or "").strip()
    account_credentials = None
    if account_secret_id and account_secret_key:
        account_credentials = KuaiDaiLiCredentials(
            secret_id=account_secret_id,
            secret_key=account_secret_key,
        )

    return KuaiDaiLiClient(
        order_credentials=KuaiDaiLiCredentials(
            secret_id=order_secret_id,
            secret_key=order_secret_key,
        ),
        order_id=(settings.KDL_ORDER_ID or "").strip() or None,
        account_credentials=account_credentials,
        plaintext_signature=bool(settings.KDL_PLAINTEXT_SIGNATURE),
        timeout=int(settings.KDL_TIMEOUT_SECONDS),
    )
