from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import get_settings
from app.services.benfuip_api import (
    BenFuIPAPIError,
    BenFuIPClient,
    BenFuIPConfigError,
    build_benfuip_client_from_settings,
    load_benfuip_line_health,
    refresh_benfu_city_catalog,
)

router = APIRouter()
settings = get_settings()


class _BenFuBaseRequest(BaseModel):
    api_base_url: Optional[str] = Field(default=None, description="奔富上游 API base URL")
    userid: Optional[str] = Field(default=None, description="奔富 userid")
    apikey: Optional[str] = Field(default=None, description="奔富 apikey")
    timeout_seconds: Optional[float] = Field(default=None, description="上游超时秒数")
    proxy_type: Optional[str] = Field(default=None, description="代理类型 socks5/http/...")


class LinesListRequest(_BenFuBaseRequest):
    ipid: Optional[str] = Field(default=None, description="可选，指定线路 ipid")
    include_health: bool = Field(default=True, description="是否返回本地线路健康记录")


class LinesHealthRequest(BaseModel):
    ipids: List[str] = Field(default_factory=list, description="线路 ipid 列表")


class ChangeCityRequest(_BenFuBaseRequest):
    ipid: str = Field(..., description="线路 ipid")
    cityid: int = Field(default=0, description="目标 cityid，0 为随机")


class SetRemarkRequest(_BenFuBaseRequest):
    ipid: str = Field(..., description="线路 ipid")
    remark: str = Field(..., description="线路备注")


class UnbindRequest(_BenFuBaseRequest):
    ipid: str = Field(..., description="线路 ipid")


class CityCatalogRequest(_BenFuBaseRequest):
    proxy_type: Optional[str] = Field(default=None, description="代理类型")


def _build_client(request: _BenFuBaseRequest) -> BenFuIPClient:
    return build_benfuip_client_from_settings(
        settings,
        {
            "benfuip_api_base_url": request.api_base_url,
            "benfuip_userid": request.userid,
            "benfuip_apikey": request.apikey,
            "benfuip_timeout_seconds": request.timeout_seconds,
            "benfuip_proxy_type": request.proxy_type,
        },
    )


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, BenFuIPConfigError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, BenFuIPAPIError):
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/lines/list")
async def lines_list(request: LinesListRequest):
    client = _build_client(request)
    try:
        items = await asyncio.to_thread(client.list_lines, pt=request.proxy_type, ipid=request.ipid)
        candidates = [client.line_to_proxy_candidate(item, pt=request.proxy_type) for item in items]
        health_by_ipid: Dict[str, Dict[str, Any]] = {}
        if request.include_health:
            health_by_ipid = await load_benfuip_line_health(
                [str(item.get("ipid") or "").strip() for item in candidates]
            )
            for candidate in candidates:
                ipid = str(candidate.get("ipid") or "").strip()
                health = health_by_ipid.get(ipid)
                if health:
                    candidate["line_health"] = health
                    candidate["line_health_score"] = health.get("score", 0)
        return {
            "success": True,
            "data": {
                "count": len(items),
                "items": items,
                "candidates": candidates,
                "line_health": health_by_ipid,
            },
        }
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/lines/health")
async def lines_health(request: LinesHealthRequest):
    try:
        health_by_ipid = await load_benfuip_line_health(request.ipids)
        return {
            "success": True,
            "data": {
                "count": len(health_by_ipid),
                "items": health_by_ipid,
            },
        }
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)


@router.post("/lines/change-city")
def change_city(request: ChangeCityRequest):
    client = _build_client(request)
    try:
        data = client.change_city(request.ipid, cityid=request.cityid)
        refreshed = client.get_line(request.ipid, pt=request.proxy_type)
        candidate = client.line_to_proxy_candidate(refreshed, pt=request.proxy_type)
        return {
            "success": True,
            "data": {
                "change": data,
                "line": refreshed,
                "candidate": candidate,
            },
        }
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/lines/set-remark")
def set_remark(request: SetRemarkRequest):
    client = _build_client(request)
    try:
        data = client.set_remark(request.ipid, request.remark)
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/lines/unbind")
def unbind(request: UnbindRequest):
    client = _build_client(request)
    try:
        data = client.unbind(request.ipid)
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
    finally:
        client.close()


@router.post("/city-catalog/refresh")
def refresh_city_catalog(request: CityCatalogRequest):
    try:
        result = refresh_benfu_city_catalog(
            api_base_url=str(
                request.api_base_url
                or settings.BENFUIP_API_BASE_URL
                or "https://api.benfuip.com"
            ),
            userid=str(request.userid or settings.BENFUIP_USERID or ""),
            apikey=str(request.apikey or settings.BENFUIP_API_KEY or ""),
            proxy_type=str(request.proxy_type or settings.BENFUIP_PROXY_TYPE or "socks5"),
            timeout_seconds=float(request.timeout_seconds or settings.BENFUIP_TIMEOUT_SECONDS or 30.0),
        )
        return result
    except Exception as exc:  # noqa: BLE001
        _raise_http(exc)
