from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import get_settings
from app.services.canghaiip_api import (
    CanghaiIPAPIError,
    CanghaiIPClient,
    CanghaiIPConfigError,
    CanghaiIPUnauthorized,
    ExchangeSelection,
    build_canghaiip_client_from_settings,
)
from app.services.proxy_order_lease_service import ProxyOrderLeaseBusyError, ProxyOrderLeaseService

router = APIRouter()
settings = get_settings()


class _CanghaiBaseRequest(BaseModel):
    api_base_url: Optional[str] = Field(default=None, description="沧海上游 API base URL")
    api_token: Optional[str] = Field(default=None, description="已登录 api_token")
    username: Optional[str] = Field(default=None, description="沧海用户名")
    password: Optional[str] = Field(default=None, description="沧海密码")
    timeout_seconds: Optional[float] = Field(default=None, description="上游超时秒数")
    default_cid: Optional[int] = Field(default=None, description="默认 cid")
    default_isrand: Optional[str] = Field(default=None, description="默认用户名策略")
    default_port: Optional[int] = Field(default=None, description="默认代理端口")


class LoginRequest(_CanghaiBaseRequest):
    username: str
    password: str


class ProjectsRequest(_CanghaiBaseRequest):
    cid: Optional[int] = None


class ProxyListRequest(_CanghaiBaseRequest):
    cid: Optional[int] = None
    search_all_cids: bool = False
    active_only: bool = False
    order_ids: List[int] = Field(default_factory=list)
    page_size: int = Field(default=200, ge=1, le=500)


class ExchangeCandidatesRequest(_CanghaiBaseRequest):
    order_ids: List[int] = Field(..., min_length=1)
    area_name: Optional[str] = None
    area_id: Optional[int] = None
    cid: Optional[int] = None
    pid: Optional[str] = ""
    ipsegment: Optional[str] = ""
    proxy_username: Optional[str] = ""
    isrand: Optional[str] = None
    isp_id: Optional[str] = ""


class ExchangeRequest(_CanghaiBaseRequest):
    order_ids: List[int] = Field(..., min_length=1)
    dry_run: bool = False
    proxy_username: Optional[str] = ""
    proxy_password: Optional[str] = ""
    port: Optional[int] = None
    isrand: Optional[str] = None
    isp: Optional[str] = None


class ExchangeCustomSelection(BaseModel):
    areaid: int
    cityid: int
    isp: int
    number: int = 1


class ExchangeCustomRequest(ExchangeRequest):
    selections: List[ExchangeCustomSelection] = Field(..., min_length=1)


class ExchangeByAreaRequest(ExchangeRequest):
    area_name: str
    prefer_keyword: Optional[str] = ""
    cid: Optional[int] = None
    pid: Optional[str] = ""
    isp_id: Optional[str] = ""
    bandwidth_priority: List[int] = Field(default_factory=lambda: [300, 200, 100])


class ActiveLeaseRequest(BaseModel):
    order_ids: List[int] = Field(default_factory=list)


def _build_client(request: _CanghaiBaseRequest) -> CanghaiIPClient:
    return build_canghaiip_client_from_settings(
        settings,
        {
            "canghaiip_api_base_url": request.api_base_url,
            "canghaiip_api_token": request.api_token,
            "canghaiip_username": request.username,
            "canghaiip_password": request.password,
            "canghaiip_timeout_seconds": request.timeout_seconds,
            "canghaiip_default_cid": request.default_cid,
            "canghaiip_default_isrand": request.default_isrand,
            "canghaiip_default_port": request.default_port,
        },
    )


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, ProxyOrderLeaseBusyError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, CanghaiIPUnauthorized):
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if isinstance(exc, CanghaiIPConfigError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, CanghaiIPAPIError):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    raise HTTPException(status_code=500, detail=str(exc)) from exc


def _assert_orders_not_used_by_running_clouds(
    client: CanghaiIPClient,
    order_ids: List[int],
    *,
    cid: Optional[int] = None,
) -> None:
    from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService

    usages = XHSSlotProxyBindingService.load_running_proxy_usages_sync()
    conflicts = []
    for order_id in order_ids:
        current_proxy = client.get_current_child_proxy(
            int(order_id),
            cid=cid if cid is not None else getattr(settings, "CANGHAIIP_DEFAULT_CID", 30),
        )
        if not current_proxy:
            continue
        current_proxy.setdefault("order_id", int(order_id))
        conflicts.extend(
            XHSSlotProxyBindingService.filter_foreign_running_proxy_usages(
                current_proxy,
                usages,
            )
        )
    if conflicts:
        raise CanghaiIPConfigError(
            "当前沧海 order 的代理仍被运行中的云机占用，已阻止手动换 IP: "
            + XHSSlotProxyBindingService.describe_running_proxy_usages(conflicts)
        )


@router.post("/login")
def login(request: LoginRequest):
    client = _build_client(request)
    try:
        data = client.login(request.username, request.password)
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/user/info")
def user_info(request: _CanghaiBaseRequest):
    client = _build_client(request)
    try:
        return {"success": True, "data": client.user_info()}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/projects")
def projects(request: ProjectsRequest):
    client = _build_client(request)
    try:
        return {"success": True, "data": client.get_projects(cid=request.cid)}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/areas")
def areas(request: _CanghaiBaseRequest):
    client = _build_client(request)
    try:
        return {"success": True, "data": client.get_areas()}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/proxies/list")
def proxies_list(request: ProxyListRequest):
    client = _build_client(request)
    try:
        data = client.list_proxies(
            cid=request.cid,
            search_all_cids=request.search_all_cids,
            active_only=request.active_only,
            order_ids=request.order_ids,
            page_size=request.page_size,
        )
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/leases/active")
async def active_leases(request: ActiveLeaseRequest):
    try:
        leases = await asyncio.to_thread(ProxyOrderLeaseService.list_active_leases_sync, request.order_ids or None)
        items = []
        for order_id in sorted(leases):
            lease = dict(leases[order_id] or {})
            lease["holder_text"] = ProxyOrderLeaseService.describe_active_lease(lease)
            items.append(lease)
        return {
            "success": True,
            "data": {
                "count": len(items),
                "items": items,
            },
        }
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)


@router.post("/exchange/candidates")
def exchange_candidates(request: ExchangeCandidatesRequest):
    client = _build_client(request)
    try:
        area_id = request.area_id
        area = None
        if area_id in {None, 0}:
            if not request.area_name:
                raise CanghaiIPConfigError("exchange/candidates 需要 area_name 或 area_id")
            area = client.resolve_area(request.area_name)
            area_id = int(area.get("id") or area.get("value") or 0)
        payload = client.get_exchange_candidates(
            order_ids=request.order_ids,
            area_id=int(area_id),
            cid=request.cid,
            pid=request.pid or "",
            ipsegment=request.ipsegment or "",
            proxy_username=request.proxy_username or "",
            isrand=request.isrand,
            isp_id=request.isp_id or "",
        )
        return {"success": True, "data": payload, "area": area}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/exchange/random")
async def exchange_random(request: ExchangeRequest):
    client = _build_client(request)
    try:
        if request.dry_run:
            return {
                "success": True,
                "data": {
                    "payload": {
                        "ids": request.order_ids,
                        "isrand": request.isrand or getattr(settings, "CANGHAIIP_DEFAULT_ISRAND", "3"),
                        "p_user": request.proxy_username or "",
                        "p_pass": request.proxy_password or "",
                        "port": request.port if request.port is not None else getattr(settings, "CANGHAIIP_DEFAULT_PORT", 0),
                        **({"isp": request.isp} if request.isp not in {None, ""} else {}),
                    }
                },
            }
        async with ProxyOrderLeaseService.hold_orders(
            request.order_ids,
            owner_type="manual_canghai_exchange",
            owner_key=f"exchange_random:{uuid4().hex[:8]}",
            holder_label="手动换IP/random",
            lease_reason="manual_exchange_random",
            lease_meta={"route": "/exchange/random"},
        ):
            await asyncio.to_thread(
                _assert_orders_not_used_by_running_clouds,
                client,
                request.order_ids,
                cid=request.default_cid,
            )
            data = await asyncio.to_thread(
                client.exchange_random,
                order_ids=request.order_ids,
                isrand=request.isrand,
                proxy_username=request.proxy_username or "",
                proxy_password=request.proxy_password or "",
                port=request.port,
                isp=request.isp,
            )
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        await asyncio.to_thread(client.close)


@router.post("/exchange/same")
async def exchange_same(request: ExchangeRequest):
    client = _build_client(request)
    try:
        if request.dry_run:
            return {
                "success": True,
                "data": {
                    "payload": {
                        "ids": request.order_ids,
                        "isrand": request.isrand or getattr(settings, "CANGHAIIP_DEFAULT_ISRAND", "3"),
                        "p_user": request.proxy_username or "",
                        "p_pass": request.proxy_password or "",
                        "port": request.port if request.port is not None else getattr(settings, "CANGHAIIP_DEFAULT_PORT", 0),
                    }
                },
            }
        async with ProxyOrderLeaseService.hold_orders(
            request.order_ids,
            owner_type="manual_canghai_exchange",
            owner_key=f"exchange_same:{uuid4().hex[:8]}",
            holder_label="手动换IP/same",
            lease_reason="manual_exchange_same",
            lease_meta={"route": "/exchange/same"},
        ):
            await asyncio.to_thread(
                _assert_orders_not_used_by_running_clouds,
                client,
                request.order_ids,
                cid=request.default_cid,
            )
            data = await asyncio.to_thread(
                client.exchange_same,
                order_ids=request.order_ids,
                isrand=request.isrand,
                proxy_username=request.proxy_username or "",
                proxy_password=request.proxy_password or "",
                port=request.port,
            )
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        await asyncio.to_thread(client.close)


@router.post("/exchange/custom")
async def exchange_custom(request: ExchangeCustomRequest):
    client = _build_client(request)
    try:
        if request.dry_run:
            return {
                "success": True,
                "data": {
                    "payload": {
                        "ids": request.order_ids,
                        "list": [item.model_dump() for item in request.selections],
                        "isrand": request.isrand or getattr(settings, "CANGHAIIP_DEFAULT_ISRAND", "3"),
                        "p_user": request.proxy_username or "",
                        "p_pass": request.proxy_password or "",
                        "port": request.port if request.port is not None else getattr(settings, "CANGHAIIP_DEFAULT_PORT", 0),
                    }
                },
            }
        async with ProxyOrderLeaseService.hold_orders(
            request.order_ids,
            owner_type="manual_canghai_exchange",
            owner_key=f"exchange_custom:{uuid4().hex[:8]}",
            holder_label="手动换IP/custom",
            lease_reason="manual_exchange_custom",
            lease_meta={"route": "/exchange/custom"},
        ):
            await asyncio.to_thread(
                _assert_orders_not_used_by_running_clouds,
                client,
                request.order_ids,
                cid=request.default_cid,
            )
            data = await asyncio.to_thread(
                client.exchange_custom,
                order_ids=request.order_ids,
                selections=[ExchangeSelection(**item.model_dump()) for item in request.selections],
                isrand=request.isrand,
                proxy_username=request.proxy_username or "",
                proxy_password=request.proxy_password or "",
                port=request.port,
            )
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        await asyncio.to_thread(client.close)


@router.post("/exchange/by-area")
async def exchange_by_area(request: ExchangeByAreaRequest):
    client = _build_client(request)
    try:
        if request.dry_run:
            data = await asyncio.to_thread(
                client.exchange_by_area,
                order_ids=request.order_ids,
                area_name=request.area_name,
                prefer_keyword=request.prefer_keyword or "",
                cid=request.cid,
                pid=request.pid or "",
                proxy_username=request.proxy_username or "",
                proxy_password=request.proxy_password or "",
                port=request.port,
                isrand=request.isrand,
                isp_id=request.isp_id or "",
                bandwidth_priority=request.bandwidth_priority,
                dry_run=request.dry_run,
            )
        else:
            async with ProxyOrderLeaseService.hold_orders(
                request.order_ids,
                owner_type="manual_canghai_exchange",
                owner_key=f"exchange_by_area:{uuid4().hex[:8]}",
                holder_label="手动换IP/by-area",
                lease_reason="manual_exchange_by_area",
                lease_meta={"route": "/exchange/by-area", "area_name": request.area_name},
            ):
                await asyncio.to_thread(
                    _assert_orders_not_used_by_running_clouds,
                    client,
                    request.order_ids,
                    cid=request.cid or request.default_cid,
                )
                data = await asyncio.to_thread(
                    client.exchange_by_area,
                    order_ids=request.order_ids,
                    area_name=request.area_name,
                    prefer_keyword=request.prefer_keyword or "",
                    cid=request.cid,
                    pid=request.pid or "",
                    proxy_username=request.proxy_username or "",
                    proxy_password=request.proxy_password or "",
                    port=request.port,
                    isrand=request.isrand,
                    isp_id=request.isp_id or "",
                    bandwidth_priority=request.bandwidth_priority,
                    dry_run=request.dry_run,
                )
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        await asyncio.to_thread(client.close)
