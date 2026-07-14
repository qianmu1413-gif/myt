from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from pathlib import Path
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
    "郑州": "河南省",
    "石家庄": "河北省",
    "南宁": "广西壮族自治区",
    "柳州": "广西壮族自治区",
    "桂林": "广西壮族自治区",
    "玉林": "广西壮族自治区",
    "北海": "广西壮族自治区",
}

_BENFUIP_KNOWN_CITY_IDS: Dict[str, int] = {
    "吴中": 1328,
    "苏州": 1396,
    "郑州": 1463,
    "石家庄": 1542,
    "舟山": 290,
    "南宁": 56,
}
_BENFUIP_CITY_INDEX_CACHE: Dict[str, int] = {}
BENFU_CITY_CATALOG_FILE = Path(__file__).resolve().parents[3] / "run-logs" / "benfuip_city_catalog.json"
BENFU_PROXY_TYPES = ("socks5", "http", "pptp", "l2tp", "sstp")


def _load_benfu_city_catalog() -> List[Dict[str, Any]]:
    if not BENFU_CITY_CATALOG_FILE.exists():
        return []
    try:
        payload = json.loads(BENFU_CITY_CATALOG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("items") or []
    else:
        items = []
    _index_benfu_cityids([item for item in items if isinstance(item, dict)])
    return [item for item in items if isinstance(item, dict)]


def _save_benfu_city_catalog(records: List[Dict[str, Any]], *, source_count: int = 0) -> Dict[str, Any]:
    BENFU_CITY_CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    merged: Dict[int, Dict[str, Any]] = {}
    for item in _load_benfu_city_catalog():
        normalized = _normalize_benfu_city_catalog_record(item)
        if normalized:
            merged[int(normalized["cityid"])] = dict(normalized)
    for item in records:
        normalized = _normalize_benfu_city_catalog_record(item)
        if not normalized:
            continue
        cityid = int(normalized["cityid"])
        current = dict(merged.get(cityid) or {})
        current.update(normalized)
        current["cityid"] = cityid
        merged[cityid] = current
    unique = sorted(merged.values(), key=lambda row: int(row.get("cityid") or 0))
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_count": int(source_count),
        "count": len(unique),
        "items": unique,
    }
    BENFU_CITY_CATALOG_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _index_benfu_cityids(unique)
    return payload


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


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def _geo_label_matches(left: Any, right: Any) -> bool:
    left_text = _normalize_geo_label(left)
    right_text = _normalize_geo_label(right)
    if not left_text or not right_text:
        return False
    return left_text == right_text or left_text in right_text or right_text in left_text


def _index_benfu_cityids(records: List[Dict[str, Any]]) -> None:
    if not records:
        return
    for record in records:
        if not isinstance(record, dict):
            continue
        cityid = _safe_int(record.get("cityid") or record.get("id"), 0)
        if cityid <= 0:
            continue
        raw_cityname = str(record.get("cityname") or record.get("provider_city") or record.get("city") or "").strip()
        provider_city_label = _extract_benfu_city_label(raw_cityname or record.get("provider_city_label"))
        provider_region = _infer_benfu_provider_region(provider_city_label or raw_cityname)
        for label in (
            raw_cityname,
            provider_city_label,
            provider_region,
            str(record.get("city") or "").strip(),
            str(record.get("province") or "").strip(),
        ):
            normalized = _normalize_geo_label(label)
            if normalized and normalized not in _BENFUIP_CITY_INDEX_CACHE:
                _BENFUIP_CITY_INDEX_CACHE[normalized] = cityid


def _normalize_benfu_city_catalog_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(record, dict):
        return None
    cityid = _safe_int(record.get("cityid") or record.get("id"), 0)
    if cityid <= 0:
        return None
    raw_cityname = str(record.get("cityname") or record.get("provider_city") or record.get("city") or "").strip()
    provider_city_label = str(record.get("provider_city_label") or "").strip() or _extract_benfu_city_label(raw_cityname)
    provider_region = str(record.get("provider_region") or "").strip() or _infer_benfu_provider_region(provider_city_label or raw_cityname)
    normalized = dict(record)
    normalized["cityid"] = cityid
    normalized["cityname"] = raw_cityname or str(record.get("cityname") or "").strip()
    normalized["provider_city_label"] = provider_city_label
    normalized["provider_region"] = provider_region
    normalized["provider_city"] = str(record.get("provider_city") or raw_cityname).strip()
    return normalized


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
        try:
            _save_benfu_city_catalog(
                [
                    {
                        "cityid": item.get("cityid"),
                        "cityname": item.get("cityname"),
                        "remark": item.get("remark"),
                    }
                    for item in items
                    if isinstance(item, dict)
                ],
                source_count=len(items) if isinstance(items, list) else 0,
            )
        except Exception:
            pass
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
        try:
            payload_data = data.get("data") or {}
            if isinstance(payload_data, dict) and payload_data.get("cityid"):
                _save_benfu_city_catalog([payload_data], source_count=1)
            if isinstance(payload_data, dict) and (payload_data.get("cityname") or payload_data.get("cityid")):
                _index_benfu_cityids([payload_data])
        except Exception:
            pass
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

    def collect_city_catalog(self, *, pt: Optional[str] = None) -> List[Dict[str, Any]]:
        items = self.list_lines(pt=pt)
        catalog: List[Dict[str, Any]] = []
        seen: set[int] = set()
        for line in items:
            candidate = self.line_to_proxy_candidate(line, pt=pt)
            cityid = _safe_int(candidate.get("cityid") or line.get("cityid") or 0, 0)
            if cityid <= 0 or cityid in seen:
                continue
            seen.add(cityid)
            catalog.append(
                {
                    "cityid": cityid,
                    "cityname": str(line.get("cityname") or candidate.get("provider_city") or candidate.get("provider_city_label") or "").strip(),
                    "provider_region": candidate.get("provider_region"),
                    "provider_city_label": candidate.get("provider_city_label"),
                    "provider_city": candidate.get("provider_city"),
                    "ip": candidate.get("ip"),
                    "ipid": candidate.get("ipid"),
                    "remark": candidate.get("remark"),
                }
            )
        _index_benfu_cityids(catalog)
        return catalog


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


def resolve_benfu_cityid(
    *,
    target_cities: Optional[List[str]] = None,
    target_regions: Optional[List[str]] = None,
    candidates: Optional[List[Dict[str, Any]]] = None,
) -> Optional[int]:
    normalized_cities = [str(item).strip() for item in list(target_cities or []) if str(item).strip()]
    normalized_regions = [str(item).strip() for item in list(target_regions or []) if str(item).strip()]

    _load_benfu_city_catalog()

    for city in normalized_cities:
        for known_city, city_id in _BENFUIP_KNOWN_CITY_IDS.items():
            if _geo_label_matches(city, known_city):
                return int(city_id)

    for city in normalized_cities:
        cached = _BENFUIP_CITY_INDEX_CACHE.get(_normalize_geo_label(city))
        if cached:
            return int(cached)

    for item in list(candidates or []):
        cityid = _safe_int(item.get("cityid"), 0)
        if cityid <= 0:
            continue
        provider_city_label = str(item.get("provider_city_label") or "").strip()
        provider_region = str(item.get("provider_region") or "").strip()
        if normalized_cities and any(_geo_label_matches(provider_city_label, city) for city in normalized_cities):
            _index_benfu_cityids([item])
            return cityid
        if normalized_regions and any(_geo_label_matches(provider_region, region) for region in normalized_regions):
            _index_benfu_cityids([item])
            return cityid

    return None


def resolve_benfu_cityids_by_region(target_regions: Optional[List[str]] = None) -> List[int]:
    normalized_regions = [str(item).strip() for item in list(target_regions or []) if str(item).strip()]
    if not normalized_regions:
        return []
    items = _load_benfu_city_catalog()
    result: List[int] = []
    for item in items:
        normalized = _normalize_benfu_city_catalog_record(item)
        if not normalized:
            continue
        provider_region = str(normalized.get("provider_region") or "").strip()
        if not provider_region:
            continue
        if any(_geo_label_matches(provider_region, region) for region in normalized_regions):
            cityid = int(normalized["cityid"])
            if cityid not in result:
                result.append(cityid)
    for known_city, cityid in _BENFUIP_KNOWN_CITY_IDS.items():
        known_region = _BENFUIP_CITY_TO_PROVINCE.get(known_city)
        if known_region and any(_geo_label_matches(known_region, region) for region in normalized_regions):
            if int(cityid) not in result:
                result.append(int(cityid))
    return result


def refresh_benfu_city_catalog(
    *,
    api_base_url: str,
    userid: str,
    apikey: str,
    proxy_type: str = "socks5",
    timeout_seconds: float = 30.0,
) -> Dict[str, Any]:
    client = BenFuIPClient(
        BenFuIPAuthConfig(
            api_base_url=api_base_url,
            userid=userid,
            apikey=apikey,
            timeout_seconds=timeout_seconds,
            proxy_type=proxy_type,
        )
    )
    try:
        catalog = client.collect_city_catalog(pt=proxy_type)
        payload = _save_benfu_city_catalog(catalog, source_count=len(catalog))
        return {
            "success": True,
            "data": {
                "count": payload["count"],
                "generated_at": payload["generated_at"],
                "file": str(BENFU_CITY_CATALOG_FILE),
                "items": payload["items"],
            },
        }
    finally:
        client.close()
