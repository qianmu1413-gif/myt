from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from app.config import get_settings

_PRIVATE_IP_PREFIXES = ("10.", "127.", "192.168.")
_ENDPOINT_REACHABILITY_CACHE: dict[tuple[str, int], tuple[bool, float]] = {}


@dataclass(frozen=True)
class EndpointConfig:
    base_url: str
    host_ip: str
    timeout: int
    canonical_base_url: str
    canonical_host_ip: str


@dataclass(frozen=True)
class _EndpointCandidate:
    base_url: str
    host_ip: str
    probe_host: str
    probe_port: int


def _clean_text(value: Optional[str]) -> str:
    return str(value or "").strip()


def _normalize_url(value: Optional[str]) -> str:
    return _clean_text(value).rstrip("/")


def _is_private_like_ip(value: Optional[str]) -> bool:
    text = _clean_text(value)
    if not text:
        return True
    if text.startswith(_PRIVATE_IP_PREFIXES):
        return True
    if text.startswith("172."):
        parts = text.split(".")
        if len(parts) >= 2:
            try:
                second = int(parts[1])
            except ValueError:
                return False
            return 16 <= second <= 31
    return False


def _build_candidate(base_url: Optional[str], host_ip: Optional[str]) -> Optional[_EndpointCandidate]:
    normalized_url = _normalize_url(base_url)
    normalized_host_ip = _clean_text(host_ip)
    if not normalized_url:
        return None

    parsed = urlparse(normalized_url)
    probe_host = _clean_text(parsed.hostname) or normalized_host_ip
    if not probe_host:
        return None

    if not normalized_host_ip:
        normalized_host_ip = probe_host

    probe_port = parsed.port
    if probe_port is None:
        probe_port = 443 if str(parsed.scheme or "").lower() == "https" else 80

    return _EndpointCandidate(
        base_url=normalized_url,
        host_ip=normalized_host_ip,
        probe_host=probe_host,
        probe_port=int(probe_port),
    )


def _first_candidate(*candidates: Optional[_EndpointCandidate]) -> Optional[_EndpointCandidate]:
    for candidate in candidates:
        if candidate is not None:
            return candidate
    return None


def _is_candidate_reachable(candidate: _EndpointCandidate, *, timeout_seconds: float, ttl_seconds: int) -> bool:
    cache_key = (candidate.probe_host, int(candidate.probe_port))
    cached = _ENDPOINT_REACHABILITY_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and cached[1] > now:
        return bool(cached[0])

    reachable = False
    try:
        with socket.create_connection(cache_key, timeout=timeout_seconds):
            reachable = True
    except OSError:
        reachable = False

    _ENDPOINT_REACHABILITY_CACHE[cache_key] = (reachable, now + max(int(ttl_seconds), 1))
    return reachable


def _host_timeout(value: Optional[int], default_value: int) -> int:
    try:
        parsed = int(value or default_value)
    except (TypeError, ValueError):
        return int(default_value)
    return parsed if parsed > 0 else int(default_value)


def _resolve_endpoint(
    *,
    public_url: Optional[str],
    public_host: Optional[str],
    lan_url: Optional[str],
    lan_host: Optional[str],
    legacy_url: Optional[str],
    legacy_host: Optional[str],
    timeout: Optional[int],
    default_timeout: int,
    prefer_lan: Optional[bool],
) -> EndpointConfig:
    settings = get_settings()
    timeout_value = _host_timeout(timeout, default_timeout)
    probe_timeout = float(getattr(settings, "MYT_ENDPOINT_PROBE_TIMEOUT_SECONDS", 0.35) or 0.35)
    cache_ttl = _host_timeout(getattr(settings, "MYT_ENDPOINT_CACHE_TTL_SECONDS", 15), 15)

    public_candidate = _build_candidate(public_url, public_host)
    lan_candidate = _build_candidate(lan_url, lan_host)
    legacy_candidate = _build_candidate(legacy_url, legacy_host)

    canonical_candidate = _first_candidate(public_candidate, legacy_candidate, lan_candidate)
    transport_candidate = canonical_candidate

    prefer_lan_value = bool(settings.MYT_ENDPOINT_PREFER_LAN) if prefer_lan is None else bool(prefer_lan)
    if prefer_lan_value and lan_candidate is not None:
        if _is_candidate_reachable(lan_candidate, timeout_seconds=probe_timeout, ttl_seconds=cache_ttl):
            transport_candidate = lan_candidate
        elif public_candidate is not None:
            transport_candidate = public_candidate
        elif canonical_candidate is not None:
            transport_candidate = canonical_candidate
        else:
            transport_candidate = lan_candidate
    elif transport_candidate is None:
        transport_candidate = _first_candidate(public_candidate, lan_candidate, legacy_candidate)

    if transport_candidate is None:
        raise RuntimeError("未配置魔云腾主机地址")

    if canonical_candidate is None:
        canonical_candidate = transport_candidate

    return EndpointConfig(
        base_url=transport_candidate.base_url,
        host_ip=transport_candidate.host_ip,
        timeout=timeout_value,
        canonical_base_url=canonical_candidate.base_url,
        canonical_host_ip=canonical_candidate.host_ip,
    )


def resolve_host_api_config(
    host_api_url: Optional[str] = None,
    host_ip: Optional[str] = None,
    timeout: Optional[int] = None,
    *,
    prefer_lan: Optional[bool] = None,
) -> EndpointConfig:
    settings = get_settings()
    if _clean_text(host_api_url) or _clean_text(host_ip):
        explicit = _build_candidate(host_api_url or settings.MYT_HOST_API_URL, host_ip or settings.MYT_HOST_IP)
        if explicit is None:
            raise RuntimeError("未配置 MYT_HOST_API_URL 或 MYT_HOST_IP")
        timeout_value = _host_timeout(timeout, getattr(settings, "MYT_HOST_API_TIMEOUT", 20) or 20)
        return EndpointConfig(
            base_url=explicit.base_url,
            host_ip=explicit.host_ip,
            timeout=timeout_value,
            canonical_base_url=explicit.base_url,
            canonical_host_ip=explicit.host_ip,
        )

    return _resolve_endpoint(
        public_url=getattr(settings, "MYT_PUBLIC_HOST_API_URL", "") or getattr(settings, "MYT_HOST_API_URL", ""),
        public_host=getattr(settings, "MYT_PUBLIC_HOST_IP", "") or getattr(settings, "MYT_HOST_IP", ""),
        lan_url=getattr(settings, "MYT_LAN_HOST_API_URL", ""),
        lan_host=getattr(settings, "MYT_LAN_HOST_IP", ""),
        legacy_url=getattr(settings, "MYT_HOST_API_URL", ""),
        legacy_host=getattr(settings, "MYT_HOST_IP", ""),
        timeout=timeout,
        default_timeout=getattr(settings, "MYT_HOST_API_TIMEOUT", 20) or 20,
        prefer_lan=prefer_lan,
    )


def resolve_super_sdk_config(
    sdk_url: Optional[str] = None,
    host_ip: Optional[str] = None,
    timeout: Optional[int] = None,
    *,
    prefer_lan: Optional[bool] = None,
) -> EndpointConfig:
    settings = get_settings()
    if _clean_text(sdk_url) or _clean_text(host_ip):
        explicit = _build_candidate(sdk_url or settings.MYT_SUPER_SDK_URL, host_ip or settings.MYT_SUPER_SDK_HOST_IP)
        if explicit is None:
            raise RuntimeError("未配置 MYT_SUPER_SDK_URL 或 MYT_SUPER_SDK_HOST_IP")
        timeout_value = _host_timeout(timeout, getattr(settings, "MYT_SUPER_SDK_TIMEOUT", 20) or 20)
        return EndpointConfig(
            base_url=explicit.base_url,
            host_ip=explicit.host_ip,
            timeout=timeout_value,
            canonical_base_url=explicit.base_url,
            canonical_host_ip=explicit.host_ip,
        )

    return _resolve_endpoint(
        public_url=getattr(settings, "MYT_PUBLIC_SUPER_SDK_URL", "") or getattr(settings, "MYT_SUPER_SDK_URL", ""),
        public_host=getattr(settings, "MYT_PUBLIC_SUPER_SDK_HOST_IP", "") or getattr(settings, "MYT_SUPER_SDK_HOST_IP", ""),
        lan_url=getattr(settings, "MYT_LAN_SUPER_SDK_URL", ""),
        lan_host=getattr(settings, "MYT_LAN_SUPER_SDK_HOST_IP", ""),
        legacy_url=getattr(settings, "MYT_SUPER_SDK_URL", ""),
        legacy_host=getattr(settings, "MYT_SUPER_SDK_HOST_IP", ""),
        timeout=timeout,
        default_timeout=getattr(settings, "MYT_SUPER_SDK_TIMEOUT", 20) or 20,
        prefer_lan=prefer_lan,
    )


def get_configured_lan_host_ip() -> str:
    settings = get_settings()
    return _clean_text(getattr(settings, "MYT_LAN_HOST_IP", ""))


def get_configured_public_host_ip() -> str:
    settings = get_settings()
    public_host = _clean_text(getattr(settings, "MYT_PUBLIC_HOST_IP", ""))
    if public_host:
        return public_host
    legacy_host = _clean_text(getattr(settings, "MYT_HOST_IP", ""))
    if legacy_host and not _is_private_like_ip(legacy_host):
        return legacy_host
    return legacy_host


def resolve_device_host(default_host: Optional[str], port: Optional[int]) -> str:
    normalized_host = _clean_text(default_host)
    try:
        normalized_port = int(port or 0)
    except (TypeError, ValueError):
        normalized_port = 0
    if not normalized_host or normalized_port <= 0:
        return normalized_host

    settings = get_settings()
    probe_timeout = float(getattr(settings, "MYT_ENDPOINT_PROBE_TIMEOUT_SECONDS", 0.35) or 0.35)
    cache_ttl = _host_timeout(getattr(settings, "MYT_ENDPOINT_CACHE_TTL_SECONDS", 15), 15)

    candidate_hosts: list[str] = []
    seen_hosts: set[str] = set()
    preferred_private_host = ""

    def _add_candidate(host: Optional[str]) -> None:
        candidate = _clean_text(host)
        if not candidate or candidate in seen_hosts:
            return
        seen_hosts.add(candidate)
        candidate_hosts.append(candidate)

    lan_host = get_configured_lan_host_ip()
    public_host = get_configured_public_host_ip()
    prefer_lan_value = bool(getattr(settings, "MYT_ENDPOINT_PREFER_LAN", False))

    explicit_private_host = normalized_host if _is_private_like_ip(normalized_host) else ""

    if explicit_private_host:
        configured_hosts = {
            item
            for item in (lan_host, public_host, _clean_text(getattr(settings, "MYT_HOST_IP", "")))
            if item
        }
        if normalized_host not in configured_hosts:
            return normalized_host
        preferred_private_host = normalized_host
        _add_candidate(normalized_host)
    else:
        if prefer_lan_value and _is_private_like_ip(lan_host):
            preferred_private_host = lan_host
        _add_candidate(lan_host)

    if normalized_host and normalized_host != public_host:
        _add_candidate(normalized_host)
    _add_candidate(public_host)

    first_public_host = ""
    for host in candidate_hosts:
        if not first_public_host and not _is_private_like_ip(host):
            first_public_host = host
        candidate = _build_candidate(f"http://{host}:{normalized_port}", host)
        if candidate is not None and _is_candidate_reachable(
            candidate,
            timeout_seconds=probe_timeout,
            ttl_seconds=cache_ttl,
        ):
            return host

    if first_public_host:
        return first_public_host
    if preferred_private_host:
        return preferred_private_host
    return normalized_host
