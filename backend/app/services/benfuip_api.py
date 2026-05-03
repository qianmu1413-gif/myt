from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Dict, List, Optional

import requests

from app.config import Settings, get_settings
from app.services.cache_service import cache_service


class BenFuIPConfigError(RuntimeError):
    """配置错误。"""


class BenFuIPAPIError(RuntimeError):
    """奔富 IP API 返回错误。"""


_BENFUIP_CITY_TO_PROVINCE: Dict[str, str] = {
    "北京": "北京市",
    "上海": "上海市",
    "天津": "天津市",
    "重庆": "重庆市",
    "南京": "江苏省",
    "苏州": "江苏省",
    "无锡": "江苏省",
    "常州": "江苏省",
    "南通": "江苏省",
    "扬州": "江苏省",
    "镇江": "江苏省",
    "泰州": "江苏省",
    "盐城": "江苏省",
    "徐州": "江苏省",
    "连云港": "江苏省",
    "淮安": "江苏省",
    "宿迁": "江苏省",
    "昆山": "江苏省",
    "常熟": "江苏省",
    "张家港": "江苏省",
    "太仓": "江苏省",
    "吴中": "江苏省",
    "吴江": "江苏省",
    "虎丘": "江苏省",
    "杭州": "浙江省",
    "宁波": "浙江省",
    "温州": "浙江省",
    "嘉兴": "浙江省",
    "绍兴": "浙江省",
    "湖州": "浙江省",
    "金华": "浙江省",
    "台州": "浙江省",
    "舟山": "浙江省",
    "义乌": "浙江省",
    "石家庄": "河北省",
}


def _normalize_geo_label(value: Any) -> str:
    text = str(value or "").strip()
    for suffix in ("省", "市", "自治区", "特别行政区", "壮族", "回族", "维吾尔"):
        text = text.replace(suffix, "")
    return re.sub(r"\s+", "", text)


def _extract_benfu_city_label(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"^[A-Za-z]+", "", text)
    text = re.sub(r"(电信拨号|联通拨号|移动拨号|天翼云.*|BGP.*|机房.*)$", "", text)
    text = re.sub(r"[一二三四五六七八九十]+区$", "", text)
    return text.strip(" -_()（）[]【】")


def _infer_benfu_provider_region(city_label: Any) -> str:
    normalized = _normalize_geo_label(city_label)
    if not normalized:
        return ""
    for city, province in _BENFUIP_CITY_TO_PROVINCE.items():
        city_norm = _normalize_geo_label(city)
        if normalized == city_norm or normalized in city_norm or city_norm in normalized:
            return province
    return ""


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def benfuip_line_health_key(ipid: str) -> str:
    return f"proxy:benfuip-line-health:{str(ipid or '').strip()}"


async def load_benfuip_line_health(ipids: List[str]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    seen: set[str] = set()
    for item in ipids:
        ipid = str(item or "").strip()
        if not ipid or ipid in seen:
            continue
        seen.add(ipid)
        payload = await cache_service.get(benfuip_line_health_key(ipid))
        if isinstance(payload, dict):
            result[ipid] = payload
    return result


@dataclass
class BenFuIPAuthConfig:
    api_base_url: str
    userid: str = ""
    apikey: str = ""
    timeout_seconds: float = 30.0
    proxy_type: str = "socks5"


class BenFuIPClient:
    def __init__(self, auth: BenFuIPAuthConfig):
        self.auth = auth
        self.session = requests.Session()
        self.session.trust_env = False

    def close(self) -> None:
        self.session.close()

    def _normalize_proxy_type(self, value: Optional[str] = None) -> str:
        proxy_type = str(value or self.auth.proxy_type or "socks5").strip().lower()
        if proxy_type not in {"socks5", "http", "pptp", "l2tp", "sstp"}:
            raise BenFuIPConfigError(f"不支持的奔富代理类型: {proxy_type}")
        return proxy_type

    def _auth_params(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        params = dict(payload or {})
        userid = str(params.pop("userid", None) or self.auth.userid or "").strip()
        apikey = str(params.pop("apikey", None) or self.auth.apikey or "").strip()
        if not userid or not apikey:
            raise BenFuIPConfigError("缺少奔富代理 userid/apikey")
        params["userid"] = userid
        params["apikey"] = apikey
        return params

    def _request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
        accept_response: Optional[Callable[[Dict[str, Any]], bool]] = None,
    ) -> Dict[str, Any]:
        params = self._auth_params(payload)
        url = f"{self.auth.api_base_url.rstrip('/')}{path}"
        request_kwargs: Dict[str, Any] = {
            "timeout": self.auth.timeout_seconds,
        }
        normalized_method = method.upper()
        if normalized_method == "GET":
            request_kwargs["params"] = params
        else:
            request_kwargs["data"] = params
        response = self.session.request(normalized_method, url, **request_kwargs)
        response.raise_for_status()
        data = response.json()
        raw_errcode = data.get("errcode")
        errcode = "" if raw_errcode is None else str(raw_errcode)
        if errcode == "0" or (accept_response is not None and accept_response(data)):
            return data
        else:
            raise BenFuIPAPIError(str(data.get("msg") or f"奔富接口失败 errcode={errcode or '-'}"))

    def list_lines(
        self,
        *,
        pt: Optional[str] = None,
        ipid: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {
            "pt": self._normalize_proxy_type(pt),
        }
        if str(ipid or "").strip():
            payload["ipid"] = str(ipid).strip()
        data = self._request("/v1/ipuserList", method="GET", payload=payload)
        items = data.get("data") or []
        return list(items) if isinstance(items, list) else []

    def get_line(
        self,
        ipid: str,
        *,
        pt: Optional[str] = None,
    ) -> Dict[str, Any]:
        items = self.list_lines(pt=pt, ipid=ipid)
        if not items:
            raise BenFuIPAPIError(f"未找到奔富线路: ipid={ipid}")
        return dict(items[0])

    def change_city(self, ipid: str, *, cityid: int = 0) -> Dict[str, Any]:
        data = self._request(
            "/v1/ipuserChangeCity",
            method="POST",
            payload={
                "ipid": str(ipid).strip(),
                "cityid": int(cityid),
            },
        )
        return dict(data.get("data") or {})

    def set_remark(self, ipid: str, remark: str) -> Dict[str, Any]:
        data = self._request(
            "/v1/ipuserSetRemark",
            method="POST",
            payload={
                "ipid": str(ipid).strip(),
                "remark": str(remark or ""),
            },
            accept_response=lambda payload: (
                isinstance(payload.get("data"), dict)
                and payload["data"].get("remark") is not None
                and "成功" in str(payload.get("msg") or "")
            ),
        )
        return dict(data.get("data") or {})

    def unbind(self, ipid: str) -> Dict[str, Any]:
        return self._request(
            "/v1/ipuserUnbind",
            method="POST",
            payload={
                "ipid": str(ipid).strip(),
            },
        )

    def line_to_proxy_candidate(
        self,
        line: Dict[str, Any],
        *,
        pt: Optional[str] = None,
    ) -> Dict[str, Any]:
        host = str(line.get("host") or "").strip()
        outip = str(line.get("outip") or "").strip()
        ipid = str(line.get("ipid") or "").strip()
        password = str(line.get("pwd") or "").strip()
        raw_cityname = str(line.get("cityname") or "").strip()
        provider_city_label = _extract_benfu_city_label(raw_cityname)
        provider_region = _infer_benfu_provider_region(provider_city_label or raw_cityname)
        port_raw = line.get("port")
        try:
            port = int(port_raw)
        except Exception as exc:
            raise BenFuIPAPIError(f"奔富线路端口非法: {port_raw}") from exc
        if not host or not ipid or not password:
            raise BenFuIPAPIError(f"奔富线路信息不完整: {line}")
        candidate: Dict[str, Any] = {
            "ip": outip or host,
            "endpoint_host": host,
            "port": port,
            "username": ipid,
            "password": password,
            "protocol": self._normalize_proxy_type(pt),
            "provider_country": "中国",
            "provider_region": provider_region,
            "provider_city": raw_cityname,
            "provider_city_label": provider_city_label,
            "cityid": str(line.get("cityid") or "").strip(),
            "remark": str(line.get("remark") or "").strip(),
            "enddate": str(line.get("enddate") or "").strip(),
            "ipid": ipid,
            "source": "benfuip_list",
            "raw_line": dict(line),
        }
        try:
            candidate["order_id"] = int(ipid)
        except Exception:
            candidate["order_id"] = ipid
        return candidate


def build_benfuip_client_from_settings(
    settings: Optional[Settings] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> BenFuIPClient:
    resolved_settings = settings or get_settings()
    config = dict(overrides or {})
    auth = BenFuIPAuthConfig(
        api_base_url=str(
            config.get("benfuip_api_base_url")
            or getattr(resolved_settings, "BENFUIP_API_BASE_URL", "https://api.benfuip.com")
            or "https://api.benfuip.com"
        ).strip(),
        userid=str(config.get("benfuip_userid") or getattr(resolved_settings, "BENFUIP_USERID", "") or "").strip(),
        apikey=str(config.get("benfuip_apikey") or getattr(resolved_settings, "BENFUIP_API_KEY", "") or "").strip(),
        timeout_seconds=_safe_float(
            config.get("benfuip_timeout_seconds") or getattr(resolved_settings, "BENFUIP_TIMEOUT_SECONDS", 30.0),
            30.0,
        ),
        proxy_type=str(
            config.get("benfuip_proxy_type")
            or getattr(resolved_settings, "BENFUIP_PROXY_TYPE", "socks5")
            or "socks5"
        ).strip(),
    )
    return BenFuIPClient(auth)
