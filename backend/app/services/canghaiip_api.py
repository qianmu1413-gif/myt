from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import requests

from app.config import Settings, get_settings


class CanghaiIPConfigError(RuntimeError):
    """配置错误。"""


class CanghaiIPAPIError(RuntimeError):
    """上游沧海 API 返回错误。"""


class CanghaiIPUnauthorized(CanghaiIPAPIError):
    """沧海鉴权失败。"""


@dataclass
class CanghaiAuthConfig:
    api_base_url: str
    api_token: str = ""
    username: str = ""
    password: str = ""
    timeout_seconds: float = 30.0
    default_cid: int = 30
    default_isrand: str = "3"
    default_port: int = 0


@dataclass
class ExchangeSelection:
    areaid: int
    cityid: int
    isp: int
    nid: int = 0
    number: int = 1
    title: str = ""
    node_title: str = ""
    bandwidth_rank: int = 0
    source: Dict[str, Any] | None = None

    def to_payload(self) -> Dict[str, Any]:
        if int(self.nid or 0) > 0:
            return {
                "nid": int(self.nid),
                "number": int(self.number),
            }
        return {
            "areaid": int(self.areaid),
            "cityid": int(self.cityid),
            "isp": int(self.isp),
            "number": int(self.number),
        }


def _normalize_text(value: Any) -> str:
    text = str(value or "").strip()
    for suffix in ("省", "市", "自治区", "特别行政区"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return text.strip()


def _contains_normalized_text(haystack: Any, needle: Any) -> bool:
    normalized_haystack = _normalize_text(haystack).lower()
    normalized_needle = _normalize_text(needle).lower()
    if not normalized_haystack or not normalized_needle:
        return False
    return normalized_needle in normalized_haystack or normalized_haystack in normalized_needle


def _candidate_looks_like_generic_area_group(item: Dict[str, Any]) -> bool:
    if _safe_int(item.get("nid"), 0) > 0:
        return False
    title = str(item.get("title") or item.get("name") or "").strip()
    node_title = str(item.get("node_title") or item.get("ntitle") or "").strip()
    area_name = str(item.get("areaname") or item.get("area_name") or "").strip()
    city_id = _safe_int(item.get("id") or item.get("cityid"), 0)
    parent_id = _safe_int(item.get("parent_id") or item.get("areaid"), 0)
    if not title or not area_name or city_id <= 0 or parent_id <= 0:
        return False
    if node_title and node_title != title:
        return False
    if _detect_bandwidth_value(title, node_title, item.get("remark")) > 0:
        return False
    # 沧海返回的通用“省/市/运营商”分组通常是 12 位行政区编码，
    # 例如 320100000000；这类数据直接喂给 exchangeCustomJ 会命中
    # “不存在的替换数据1”，因为它不是可直接调换的节点明细。
    return city_id >= 1_000_000 and (city_id % 1_000_000 == 0)


def _normalize_bandwidth_priority(value: Any) -> List[int]:
    if value is None:
        return [300, 200, 100]
    if isinstance(value, str):
        raw_items = [part.strip() for part in value.split(",") if part.strip()]
    else:
        raw_items = list(value)
    result: List[int] = []
    for item in raw_items:
        try:
            number = int(str(item).lower().replace("m", "").strip())
        except Exception:
            continue
        if number not in result:
            result.append(number)
    return result or [300, 200, 100]


def _bandwidth_rank(*texts: Any, priority: Sequence[int] | None = None) -> int:
    haystack = " ".join(str(item or "") for item in texts).lower()
    detected = _detect_bandwidth_value(haystack)
    if detected <= 0:
        return 0
    ordered = list(priority or [300, 200, 100])
    for index, tier in enumerate(ordered):
        if _bandwidth_matches_tier(detected, tier):
            # Higher-priority bandwidth gets larger score.
            return len(ordered) - index
    return 1


def _detect_bandwidth_value(*texts: Any) -> int:
    haystack = " ".join(str(item or "") for item in texts).lower()
    detected = 0
    current = ""
    for char in haystack:
        if char.isdigit():
            current += char
            continue
        if char.lower() == "m" and current:
            try:
                detected = max(detected, int(current))
            except Exception:
                pass
        current = ""
    return detected


def _bandwidth_matches_tier(value: int, tier: int) -> bool:
    if tier >= 300:
        return value >= 300
    if tier >= 200:
        return 200 <= value < 300
    if tier >= 100:
        return 100 <= value < 200
    return value > 0


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


class CanghaiIPClient:
    def __init__(self, auth: CanghaiAuthConfig):
        self.auth = auth
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({"Content-Type": "application/json"})
        self._api_token = str(auth.api_token or "").strip()
        self._active_parent_orders_cache: Dict[int, Dict[str, Any]] | None = None
        self._child_order_snapshot_cache: Dict[int, Dict[str, Any]] = {}

    def close(self) -> None:
        self.session.close()

    def reset_runtime_cache(self) -> None:
        self._active_parent_orders_cache = None
        self._child_order_snapshot_cache = {}

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.auth.api_base_url.rstrip('/')}{path}"
        response = self.session.post(url, json=payload, timeout=self.auth.timeout_seconds)
        response.raise_for_status()
        data = response.json()
        code = _safe_int(data.get("code"), 0)
        if code == 401:
            raise CanghaiIPUnauthorized(data.get("msg") or data.get("text") or "Unauthorized")
        if code not in {0, 200}:
            message = data.get("msg") or data.get("text") or f"沧海接口失败 code={code}"
            raise CanghaiIPAPIError(str(message))
        return data

    def _ensure_api_token(self) -> str:
        if self._api_token:
            return self._api_token
        username = str(self.auth.username or "").strip()
        password = str(self.auth.password or "").strip()
        if not username or not password:
            raise CanghaiIPConfigError("缺少沧海 api_token 或 username/password")
        data = self._post("/user/login", {"username": username, "password": password})
        token = str((data.get("data") or {}).get("api_token") or "").strip()
        if not token:
            raise CanghaiIPAPIError("登录成功但未返回 api_token")
        self._api_token = token
        return token

    def _authed_payload(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        body = dict(payload or {})
        body.setdefault("api_token", self._ensure_api_token())
        return body

    def login(self, username: Optional[str] = None, password: Optional[str] = None) -> Dict[str, Any]:
        body = {
            "username": str(username or self.auth.username or "").strip(),
            "password": str(password or self.auth.password or "").strip(),
        }
        if not body["username"] or not body["password"]:
            raise CanghaiIPConfigError("登录需要 username/password")
        data = self._post("/user/login", body)
        token = str((data.get("data") or {}).get("api_token") or "").strip()
        if token:
            self._api_token = token
        return data

    def user_info(self) -> Dict[str, Any]:
        return self._post("/user/info", self._authed_payload())

    def get_projects(self, cid: Optional[int] = None) -> Dict[str, Any]:
        body = self._authed_payload()
        if cid is not None:
            body["cid"] = int(cid)
        return self._post("/node/getUserProject", body)

    def get_areas(self) -> Dict[str, Any]:
        return self._post("/node/getArea", self._authed_payload())

    def get_categories(self) -> Dict[str, Any]:
        return self._post("/node/getCategory", self._authed_payload())

    def order_detail(
        self,
        *,
        order_id: int,
        page_index: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        body = self._authed_payload(
            {
                "pageIndex": int(page_index),
                "pageSize": int(page_size),
                "order_id": int(order_id),
            }
        )
        return self._post("/node/orderDetail", body)

    def order_list(
        self,
        *,
        cid: Optional[int] = None,
        page_index: int = 1,
        page_size: int = 100,
        expiry_status: Optional[int | str] = None,
        order_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        body = self._authed_payload(
            {
                "pageIndex": int(page_index),
                "pageSize": int(page_size),
                "cid": int(cid if cid is not None else self.auth.default_cid),
            }
        )
        if expiry_status not in {None, ""}:
            body["expiryStatus"] = str(expiry_status)
        if order_id not in {None, ""}:
            body["order_id"] = int(order_id)
        return self._post("/node/orderList", body)

    def get_active_parent_orders(self, *, cid: Optional[int] = None) -> Dict[int, Dict[str, Any]]:
        if self._active_parent_orders_cache is not None:
            return dict(self._active_parent_orders_cache)
        payload = self.order_list(
            cid=cid if cid is not None else self.auth.default_cid,
            page_index=1,
            page_size=200,
            expiry_status=3,
        )
        rows = list(payload.get("data") or [])
        result: Dict[int, Dict[str, Any]] = {}
        for row in rows:
            parent_id = _safe_int(row.get("id"), 0)
            if parent_id <= 0:
                continue
            result[parent_id] = dict(row)
        self._active_parent_orders_cache = dict(result)
        return result

    def get_current_child_proxy(self, order_id: int, *, cid: Optional[int] = None) -> Optional[Dict[str, Any]]:
        order_id_int = _safe_int(order_id, 0)
        if order_id_int <= 0:
            return None
        cached = self._child_order_snapshot_cache.get(order_id_int)
        if cached is not None:
            return dict(cached)
        parents = self.get_active_parent_orders(cid=cid)
        for parent_id, parent_row in parents.items():
            page_size = max(20, _safe_int(parent_row.get("number"), 1) * 5)
            try:
                detail = self.order_detail(order_id=parent_id, page_index=1, page_size=page_size)
            except Exception:
                continue
            for row in list(detail.get("data") or []):
                child_id = _safe_int(row.get("id"), 0)
                if child_id <= 0:
                    continue
                normalized = self.normalize_order_proxy(row)
                normalized["area_name"] = row.get("area_name") or row.get("areaname") or ""
                normalized["nid"] = _safe_int(row.get("nid"), 0)
                self._child_order_snapshot_cache[child_id] = dict(normalized)
                if child_id == order_id_int:
                    return dict(normalized)
        return None

    def list_proxies(
        self,
        *,
        cid: Optional[int] = None,
        search_all_cids: bool = False,
        active_only: bool = False,
        order_ids: Optional[Sequence[int]] = None,
        page_size: int = 200,
    ) -> Dict[str, Any]:
        cid_candidates: List[int] = []
        if search_all_cids:
            try:
                project_data = self.get_projects(cid=cid if cid is not None else self.auth.default_cid)
                for item in list((project_data.get("data") or [])):
                    for key in ("cid", "id", "mid"):
                        value = item.get(key)
                        if value in {None, ""}:
                            continue
                        try:
                            cid_value = int(value)
                        except Exception:
                            continue
                        if cid_value not in cid_candidates:
                            cid_candidates.append(cid_value)
            except Exception:
                pass
        if not cid_candidates:
            cid_candidates = [int(cid if cid is not None else self.auth.default_cid)]

        normalized_order_ids = {int(item) for item in list(order_ids or []) if str(item).strip()}
        proxies: List[Dict[str, Any]] = []
        raw_rows: List[Dict[str, Any]] = []
        seen_order_ids: set[int] = set()
        expiry_status = 3 if active_only else None
        for cid_value in cid_candidates:
            payload = self.order_list(
                cid=cid_value,
                page_index=1,
                page_size=page_size,
                expiry_status=expiry_status,
            )
            rows = list(payload.get("data") or [])
            for row in rows:
                try:
                    current_order_id = int(row.get("id"))
                except Exception:
                    continue
                if normalized_order_ids and current_order_id not in normalized_order_ids:
                    continue
                if current_order_id in seen_order_ids:
                    continue
                seen_order_ids.add(current_order_id)
                raw_rows.append(row)
                proxies.append(self.normalize_order_proxy(row))
        return {
            "code": 0,
            "msg": "success",
            "data": proxies,
            "raw_rows": raw_rows,
        }

    def get_exchange_candidates(
        self,
        *,
        order_ids: Sequence[int],
        area_id: int,
        cid: Optional[int] = None,
        pid: Any = "",
        ipsegment: str = "",
        proxy_username: str = "",
        isrand: Any = None,
        isp_id: Any = "",
    ) -> Dict[str, Any]:
        body = self._authed_payload(
            {
                "ids": [int(item) for item in order_ids],
                "cid": int(cid if cid is not None else self.auth.default_cid),
                "area_id": int(area_id),
                "pid": pid or "",
                "ipsegment": str(ipsegment or ""),
                "p_user": str(proxy_username or ""),
                "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
                "isp_id": isp_id if isp_id not in {None, ""} else "",
            }
        )
        return self._post("/node/getAreaNodeDataCustomJ", body)

    def get_area_node_data(
        self,
        *,
        order_ids: Sequence[int],
        area_id: int,
        cid: Optional[int] = None,
        pid: Any = "",
        ipsegment: str = "",
        proxy_username: str = "",
        isrand: Any = None,
        isp_id: Any = "",
    ) -> Dict[str, Any]:
        body = self._authed_payload(
            {
                "ids": [int(item) for item in order_ids],
                "cid": int(cid if cid is not None else self.auth.default_cid),
                "area_id": int(area_id),
                "pid": pid or "",
                "ipsegment": str(ipsegment or ""),
                "p_user": str(proxy_username or ""),
                "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
                "isp_id": isp_id if isp_id not in {None, ""} else "",
            }
        )
        return self._post("/node/getAreaNodeData", body)

    def exchange_same(
        self,
        *,
        order_ids: Sequence[int],
        isrand: Any = None,
        proxy_username: str = "",
        proxy_password: str = "",
        port: Optional[int] = None,
    ) -> Dict[str, Any]:
        body = self._authed_payload(
            {
                "ids": [int(item) for item in order_ids],
                "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
                "p_user": str(proxy_username or ""),
                "p_pass": str(proxy_password or ""),
                "port": int(port if port is not None else self.auth.default_port),
            }
        )
        return self._post("/node/exchangeSame", body)

    def exchange_random(
        self,
        *,
        order_ids: Sequence[int],
        isrand: Any = None,
        proxy_username: str = "",
        proxy_password: str = "",
        port: Optional[int] = None,
        isp: Optional[int | str] = None,
    ) -> Dict[str, Any]:
        body = self._authed_payload(
            {
                "ids": [int(item) for item in order_ids],
                "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
                "p_user": str(proxy_username or ""),
                "p_pass": str(proxy_password or ""),
                "port": int(port if port is not None else self.auth.default_port),
            }
        )
        if isp not in {None, ""}:
            body["isp"] = str(isp)
        endpoint = "/node/exchangeRandomISP" if isp not in {None, ""} else "/node/exchangeRandom"
        return self._post(endpoint, body)

    def exchange_custom(
        self,
        *,
        order_ids: Sequence[int],
        selections: Sequence[ExchangeSelection | Dict[str, Any]],
        isrand: Any = None,
        proxy_username: str = "",
        proxy_password: str = "",
        port: Optional[int] = None,
    ) -> Dict[str, Any]:
        normalized_list: List[Dict[str, Any]] = []
        for item in selections:
            if isinstance(item, ExchangeSelection):
                normalized_list.append(item.to_payload())
            else:
                nid = _safe_int(item.get("nid"), 0)
                if nid > 0:
                    normalized_list.append(
                        {
                            "nid": nid,
                            "number": _safe_int(item.get("number"), 1),
                        }
                    )
                    continue
                normalized_list.append(
                    {
                        "areaid": _safe_int(item.get("areaid") or item.get("parent_id")),
                        "cityid": _safe_int(item.get("cityid") or item.get("id")),
                        "isp": _safe_int(item.get("isp"), 0),
                        "number": _safe_int(item.get("number"), 1),
                    }
                )
        body = self._authed_payload(
            {
                "ids": [int(item) for item in order_ids],
                "list": normalized_list,
                "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
                "p_user": str(proxy_username or ""),
                "p_pass": str(proxy_password or ""),
                "port": int(port if port is not None else self.auth.default_port),
            }
        )
        return self._post("/node/exchangeCustomJ", body)

    def exchange_nodes(
        self,
        *,
        order_ids: Sequence[int],
        selections: Sequence[ExchangeSelection | Dict[str, Any]],
        isrand: Any = None,
        proxy_username: str = "",
        proxy_password: str = "",
        port: Optional[int] = None,
    ) -> Dict[str, Any]:
        normalized_list: List[Dict[str, Any]] = []
        for item in selections:
            if isinstance(item, ExchangeSelection):
                nid = _safe_int(item.nid, 0)
                number = _safe_int(item.number, 1)
            else:
                nid = _safe_int(item.get("nid") or item.get("id"), 0)
                number = _safe_int(item.get("number"), 1)
            if nid <= 0:
                continue
            normalized_list.append({"nid": nid, "number": max(1, number)})
        if not normalized_list:
            raise CanghaiIPConfigError("exchange_nodes 缺少有效 nid 选择")
        body = self._authed_payload(
            {
                "ids": [int(item) for item in order_ids],
                "list": normalized_list,
                "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
                "p_user": str(proxy_username or ""),
                "p_pass": str(proxy_password or ""),
                "port": int(port if port is not None else self.auth.default_port),
            }
        )
        return self._post("/node/exchange", body)

    def resolve_area(self, area_name: str) -> Dict[str, Any]:
        normalized_target = _normalize_text(area_name)
        if not normalized_target:
            raise CanghaiIPConfigError("area_name 不能为空")
        areas = list((self.get_areas().get("data") or []))
        stack = list(areas)
        while stack:
            current = stack.pop(0)
            names = [
                current.get("name"),
                current.get("label"),
                current.get("title"),
                current.get("text"),
            ]
            normalized_names = [_normalize_text(item) for item in names if str(item or "").strip()]
            if any(name == normalized_target or normalized_target in name for name in normalized_names):
                return current
            for key in ("children", "list", "items", "citys", "cities"):
                values = current.get(key)
                if isinstance(values, list):
                    stack.extend(values)
        raise CanghaiIPAPIError(f"未找到地区: {area_name}")

    def select_best_exchange_candidate(
        self,
        candidates: Sequence[Dict[str, Any]],
        *,
        prefer_keyword: str = "",
        bandwidth_priority: Sequence[int] | None = None,
    ) -> ExchangeSelection:
        ranked = self.rank_exchange_candidates(
            candidates,
            prefer_keyword=prefer_keyword,
            bandwidth_priority=bandwidth_priority,
        )
        if not ranked:
            raise CanghaiIPAPIError("当前地区没有可选调换节点")
        return ranked[0]

    def rank_exchange_candidates(
        self,
        candidates: Sequence[Dict[str, Any]],
        *,
        prefer_keyword: str = "",
        bandwidth_priority: Sequence[int] | None = None,
    ) -> List[ExchangeSelection]:
        if not candidates:
            return []
        keyword = _normalize_text(prefer_keyword).lower()
        priority = _normalize_bandwidth_priority(bandwidth_priority)

        def _candidate_text(item: Dict[str, Any]) -> str:
            return " ".join(
                str(item.get(key) or "")
                for key in (
                    "title",
                    "name",
                    "label",
                    "node_title",
                    "ntitle",
                    "city_name",
                    "city",
                    "area_name",
                    "province_name",
                    "remark",
                )
            )

        ranked: List[tuple[tuple[Any, ...], Dict[str, Any], int]] = []
        for item in candidates:
            text = _candidate_text(item)
            bandwidth_score = _bandwidth_rank(text, priority=priority)
            detected_bandwidth = _detect_bandwidth_value(text)
            max_capacity = _safe_int(item.get("max") or item.get("number") or item.get("count"), 0)
            keyword_score = 1 if keyword and _contains_normalized_text(text, keyword) else 0
            ranked.append(
                (
                    (
                        keyword_score,
                        bandwidth_score,
                        max_capacity,
                        _safe_int(item.get("isp"), 0),
                    ),
                    item,
                    detected_bandwidth,
                )
            )
        ranked.sort(key=lambda item: item[0], reverse=True)
        selections: List[ExchangeSelection] = []
        seen_keys: set[tuple[int, int, int, int]] = set()
        for _, selected, selected_bandwidth in ranked:
            selection = ExchangeSelection(
                areaid=_safe_int(selected.get("parent_id") or selected.get("areaid")),
                cityid=_safe_int(selected.get("id") or selected.get("cityid")),
                isp=_safe_int(selected.get("isp"), 0),
                nid=_safe_int(selected.get("nid"), 0),
                number=1,
                title=str(selected.get("title") or selected.get("name") or ""),
                node_title=str(selected.get("node_title") or selected.get("ntitle") or selected.get("title") or ""),
                bandwidth_rank=selected_bandwidth,
                source=dict(selected),
            )
            dedupe_key = (selection.nid, selection.areaid, selection.cityid, selection.isp)
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            selections.append(selection)
        return selections

    def exchange_by_area(
        self,
        *,
        order_ids: Sequence[int],
        area_name: str,
        prefer_keyword: str = "",
        cid: Optional[int] = None,
        pid: Any = "",
        proxy_username: str = "",
        proxy_password: str = "",
        port: Optional[int] = None,
        isrand: Any = None,
        isp_id: Any = "",
        bandwidth_priority: Sequence[int] | None = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        area = self.resolve_area(area_name)
        area_id = _safe_int(area.get("id") or area.get("value"))
        if area_id <= 0:
            raise CanghaiIPAPIError(f"地区 {area_name} 缺少有效 id")
        node_candidates_resp = self.get_area_node_data(
            order_ids=order_ids,
            area_id=area_id,
            cid=cid,
            pid=pid,
            proxy_username=proxy_username,
            isrand=isrand,
            isp_id=isp_id,
        )
        node_candidates = list(node_candidates_resp.get("list") or node_candidates_resp.get("data") or [])
        node_candidates = [
            item
            for item in node_candidates
            if (
                _contains_normalized_text(item.get("areaname") or item.get("area_name"), area_name)
                or _safe_int(item.get("parent_id") or item.get("areaid"), 0) == area_id
            )
            and _safe_int(item.get("max") or item.get("number") or item.get("count"), 0) > 0
        ]
        if node_candidates:
            ranked_node_selections = self.rank_exchange_candidates(
                node_candidates,
                prefer_keyword=prefer_keyword,
                bandwidth_priority=bandwidth_priority,
            )
            if not ranked_node_selections:
                raise CanghaiIPAPIError(f"地区 {area_name} 没有可用节点卡片")
            for selection in ranked_node_selections:
                selection.nid = _safe_int(selection.nid or (selection.source or {}).get("nid") or (selection.source or {}).get("id"), 0)
                selection.number = 1
            primary_node_selection = next((item for item in ranked_node_selections if int(item.nid or 0) > 0), None)
            if primary_node_selection is None:
                raise CanghaiIPAPIError(f"地区 {area_name} 的节点卡片缺少 nid")
            if dry_run:
                return {
                    "code": 0,
                    "msg": "dry_run",
                    "data": {
                        "selection": primary_node_selection.to_payload(),
                        "selection_meta": {
                            "title": primary_node_selection.title,
                            "node_title": primary_node_selection.node_title,
                            "bandwidth_rank": primary_node_selection.bandwidth_rank,
                        },
                        "area": area,
                        "candidates": node_candidates,
                        "strategy": "getAreaNodeData_exchange",
                    },
                }
            tried_node_errors: List[str] = []
            for selection in ranked_node_selections:
                if int(selection.nid or 0) <= 0:
                    continue
                try:
                    result = self.exchange_nodes(
                        order_ids=order_ids,
                        selections=[selection],
                        isrand=isrand,
                        proxy_username=proxy_username,
                        proxy_password=proxy_password,
                        port=port,
                    )
                    result.setdefault("selection", selection.to_payload())
                    result.setdefault("selection_meta", {
                        "title": selection.title,
                        "node_title": selection.node_title,
                        "bandwidth_rank": selection.bandwidth_rank,
                    })
                    result.setdefault("area", area)
                    result.setdefault("strategy", "getAreaNodeData_exchange")
                    result.setdefault(
                        "selection_attempts",
                        [
                            {
                                "title": item.title,
                                "node_title": item.node_title,
                                "bandwidth_rank": item.bandwidth_rank,
                            }
                            for item in ranked_node_selections
                        ],
                    )
                    return result
                except CanghaiIPAPIError as exc:
                    tried_node_errors.append(
                        f"{selection.node_title or selection.title or selection.to_payload()} => {exc}"
                    )
                    continue
            raise CanghaiIPAPIError(
                f"地区 {area_name} 的节点卡片均调换失败: {' | '.join(tried_node_errors[:5])}"
            )
        candidates_resp = self.get_exchange_candidates(
            order_ids=order_ids,
            area_id=area_id,
            cid=cid,
            pid=pid,
            proxy_username=proxy_username,
            isrand=isrand,
            isp_id=isp_id,
        )
        candidates = list(candidates_resp.get("data") or [])
        candidates = [
            item for item in candidates
            if _contains_normalized_text(item.get("areaname") or item.get("area_name"), area_name)
            or _safe_int(item.get("parent_id"), 0) == area_id
        ]
        if not candidates:
            raise CanghaiIPAPIError(f"地区 {area_name} 没有可用候选节点")
        if candidates and all(_candidate_looks_like_generic_area_group(item) for item in candidates):
            raise CanghaiIPAPIError(
                f"地区 {area_name} 实时候选仅返回通用城市/运营商分组，未返回可直接调换的节点明细；"
                f"继续调用 exchangeCustomJ 会命中“不存在的替换数据1”"
            )
        ranked_selections = self.rank_exchange_candidates(
            candidates,
            prefer_keyword=prefer_keyword,
            bandwidth_priority=bandwidth_priority,
        )
        if not ranked_selections:
            raise CanghaiIPAPIError(f"地区 {area_name} 没有可用候选节点")
        for selection in ranked_selections:
            selection.number = max(1, len(list(order_ids)))
        primary_selection = ranked_selections[0]
        payload = {
            "ids": [int(item) for item in order_ids],
            "list": [primary_selection.to_payload()],
            "isrand": str(isrand if isrand not in {None, ""} else self.auth.default_isrand),
            "p_user": str(proxy_username or ""),
            "p_pass": str(proxy_password or ""),
            "port": int(port if port is not None else self.auth.default_port),
        }
        if dry_run:
            return {
                "code": 0,
                "msg": "dry_run",
                "data": {
                    "payload": self._authed_payload(payload),
                    "selection": primary_selection.to_payload(),
                    "selection_meta": {
                        "title": primary_selection.title,
                        "node_title": primary_selection.node_title,
                        "bandwidth_rank": primary_selection.bandwidth_rank,
                    },
                    "area": area,
                    "candidates": candidates,
                },
            }
        tried_errors: List[str] = []
        for selection in ranked_selections:
            try:
                result = self.exchange_custom(
                    order_ids=order_ids,
                    selections=[selection],
                    isrand=isrand,
                    proxy_username=proxy_username,
                    proxy_password=proxy_password,
                    port=port,
                )
                result.setdefault("selection", selection.to_payload())
                result.setdefault("selection_meta", {
                    "title": selection.title,
                    "node_title": selection.node_title,
                    "bandwidth_rank": selection.bandwidth_rank,
                })
                result.setdefault("area", area)
                result.setdefault(
                    "selection_attempts",
                    [
                        {
                            "title": item.title,
                            "node_title": item.node_title,
                            "bandwidth_rank": item.bandwidth_rank,
                        }
                        for item in ranked_selections
                    ],
                )
                return result
            except CanghaiIPAPIError as exc:
                tried_errors.append(
                    f"{selection.node_title or selection.title or selection.to_payload()} => {exc}"
                )
                continue
        raise CanghaiIPAPIError(
            f"地区 {area_name} 候选节点均调换失败: {' | '.join(tried_errors[:5])}"
        )

    @staticmethod
    def normalize_order_proxy(row: Dict[str, Any]) -> Dict[str, Any]:
        ip = str(row.get("ip") or "").strip()
        port = _safe_int(row.get("port"), 0)
        username = str(row.get("p_user") or row.get("username") or "").strip()
        password = str(row.get("p_pass") or row.get("password") or "").strip()
        stop_time = str(row.get("stoptime") or row.get("stop_time") or "").strip()
        status = str(row.get("status") or "").strip().lower()
        if not status:
            status = "active" if CanghaiIPClient._is_active_stop_time(stop_time) else "expired"
        return {
            "id": _safe_int(row.get("id"), 0),
            "order_id": _safe_int(row.get("id"), 0),
            "ip": ip,
            "port": port,
            "username": username,
            "password": password,
            "protocol": "socks5",
            "project_title": row.get("project_title") or row.get("projectTitle") or row.get("title"),
            "node_title": row.get("node_title") or row.get("ntitle") or row.get("nodeTitle"),
            "area_name": row.get("area_name") or row.get("areaname") or "",
            "nid": _safe_int(row.get("nid"), 0),
            "pid": _safe_int(row.get("pid"), 0),
            "cid": _safe_int(row.get("cid"), 0),
            "exchange_number": _safe_int(row.get("exchange_number"), 0),
            "remark": row.get("remark") or "",
            "status": status,
            "stoptime": stop_time,
            "raw": row,
        }

    @staticmethod
    def normalize_exchange_proxies(payload: Dict[str, Any], fallback_order_id: Optional[int] = None) -> List[Dict[str, Any]]:
        rows = list((payload.get("data") or {}).get("list") or payload.get("data") or [])
        normalized: List[Dict[str, Any]] = []
        for row in rows:
            ip = str(row.get("ip") or "").strip()
            port = _safe_int(row.get("port"), 0)
            username = str(row.get("p_user") or row.get("username") or "").strip()
            password = str(row.get("p_pass") or row.get("password") or "").strip()
            if not ip or not port or not username or not password:
                continue
            normalized.append(
                {
                    "id": _safe_int(row.get("id"), fallback_order_id or 0),
                    "order_id": _safe_int(row.get("id"), fallback_order_id or 0),
                    "ip": ip,
                    "port": port,
                    "username": username,
                    "password": password,
                    "protocol": "socks5",
                    "project_title": row.get("project_title") or row.get("projectTitle"),
                    "node_title": row.get("ntitle") or row.get("node_title") or row.get("nodeTitle"),
                    "area_name": row.get("area_name") or row.get("areaname") or row.get("area") or "",
                    "nid": _safe_int(row.get("nid"), 0),
                    "pid": _safe_int(row.get("pid"), 0),
                    "cid": _safe_int(row.get("cid"), 0),
                    "exchange_number": _safe_int(row.get("exchange_number"), 0),
                    "remark": row.get("remark") or "",
                    "status": "active",
                    "raw": row,
                }
            )
        return normalized

    def exchange_for_registration(
        self,
        *,
        order_id: int,
        mode: str = "by_area",
        target_area_name: str = "",
        prefer_keyword: str = "",
        exclude_proxy_ips: Optional[Sequence[str]] = None,
        bandwidth_priority: Sequence[int] | None = None,
        max_attempts: int = 5,
        cid: Optional[int] = None,
        pid: Any = "",
        proxy_username: str = "",
        proxy_password: str = "",
        port: Optional[int] = None,
        isrand: Any = None,
        isp_id: Any = "",
        random_isp: Optional[int | str] = None,
        dry_run: bool = False,
        force_fresh_ip: bool = False,
        reuse_current_proxy_ignore_bandwidth: bool = False,
        city_fallback_to_region: bool = True,
    ) -> Dict[str, Any]:
        excluded = {str(item).strip() for item in list(exclude_proxy_ips or []) if str(item).strip()}
        normalized_mode = str(mode or "by_area").strip().lower()
        last_error: Optional[str] = None
        priority = _normalize_bandwidth_priority(bandwidth_priority)
        current_proxy = self.get_current_child_proxy(order_id, cid=cid)
        current_proxy_ip = str((current_proxy or {}).get("ip") or "").strip()
        if force_fresh_ip and current_proxy and str(current_proxy.get("ip") or "").strip():
            excluded.add(str(current_proxy.get("ip") or "").strip())

        def _proxy_matches_target(
            proxy: Dict[str, Any],
            *,
            required_tier: int = 0,
            require_prefer_keyword: bool = True,
        ) -> bool:
            if target_area_name and not (
                _contains_normalized_text(proxy.get("area_name"), target_area_name)
                or _contains_normalized_text(proxy.get("node_title") or proxy.get("project_title"), target_area_name)
            ):
                return False
            if require_prefer_keyword and prefer_keyword and not _contains_normalized_text(
                " ".join(
                    str(proxy.get(key) or "")
                    for key in (
                        "node_title",
                        "project_title",
                        "remark",
                        "area_name",
                        "regionName",
                        "city",
                        "provider_city",
                    )
                ),
                prefer_keyword,
            ):
                return False
            if required_tier > 0:
                detected = _detect_bandwidth_value(
                    proxy.get("node_title"),
                    proxy.get("project_title"),
                    proxy.get("remark"),
                )
                if not _bandwidth_matches_tier(detected, required_tier):
                    return False
            return True

        def _fresh(proxies: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
            return [item for item in proxies if str(item.get("ip") or "").strip() not in excluded]

        def _select_matched_proxies(proxies: Sequence[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], int, str]:
            if not proxies:
                return [], 0, ""
            if normalized_mode != "by_area" or not target_area_name:
                return list(proxies), 0, ""

            if prefer_keyword:
                for required_tier in priority:
                    matched = [
                        item
                        for item in proxies
                        if _proxy_matches_target(
                            item,
                            required_tier=required_tier,
                            require_prefer_keyword=True,
                        )
                    ]
                    if matched:
                        return matched, required_tier, "city"
                relaxed_city = [
                    item
                    for item in proxies
                    if _proxy_matches_target(
                        item,
                        required_tier=0,
                        require_prefer_keyword=True,
                    )
                ]
                if relaxed_city:
                    return relaxed_city, 0, "city"

            if not prefer_keyword or city_fallback_to_region:
                for required_tier in priority:
                    matched = [
                        item
                        for item in proxies
                        if _proxy_matches_target(
                            item,
                            required_tier=required_tier,
                            require_prefer_keyword=False,
                        )
                    ]
                    if matched:
                        return matched, required_tier, "region"
                relaxed_region = [
                    item
                    for item in proxies
                    if _proxy_matches_target(
                        item,
                        required_tier=0,
                        require_prefer_keyword=False,
                    )
                ]
                if relaxed_region:
                    return relaxed_region, 0, "region"

            return [], 0, ""

        def _current_proxy_fast_path() -> Optional[Dict[str, Any]]:
            if force_fresh_ip:
                return None
            if not current_proxy:
                return None
            if str(current_proxy.get("ip") or "").strip() in excluded:
                return None
            if normalized_mode == "by_area" and target_area_name:
                matched, matched_tier, match_scope = _select_matched_proxies([current_proxy])
                if matched:
                    return {
                        "attempt": 0,
                        "response": {"code": 0, "msg": "reuse_current_proxy"},
                        "proxies": matched,
                        "strategy": "current_proxy_fast_path",
                        "matched_bandwidth_tier": matched_tier,
                        "match_scope": match_scope,
                        "previous_proxy": current_proxy,
                        "previous_proxy_ip": current_proxy_ip,
                    }
                if reuse_current_proxy_ignore_bandwidth and _proxy_matches_target(
                    current_proxy,
                    required_tier=0,
                    require_prefer_keyword=bool(prefer_keyword),
                ):
                    return {
                        "attempt": 0,
                        "response": {"code": 0, "msg": "reuse_current_proxy_relaxed_bandwidth"},
                        "proxies": [current_proxy],
                        "strategy": "current_proxy_fast_path_relaxed",
                        "matched_bandwidth_tier": 0,
                        "previous_proxy": current_proxy,
                        "previous_proxy_ip": current_proxy_ip,
                    }
                return None
            return {
                "attempt": 0,
                "response": {"code": 0, "msg": "reuse_current_proxy"},
                "proxies": [current_proxy],
                "strategy": "current_proxy_fast_path",
                "previous_proxy": current_proxy,
                "previous_proxy_ip": current_proxy_ip,
            }

        def _same_region_exchange_path() -> Optional[Dict[str, Any]]:
            if normalized_mode != "by_area" or not target_area_name or not current_proxy:
                return None
            if not _proxy_matches_target(current_proxy, required_tier=0, require_prefer_keyword=False):
                return None
            local_error: Optional[str] = None
            for attempt in range(1, max(1, int(max_attempts)) + 1):
                response = self.exchange_same(
                    order_ids=[order_id],
                    isrand=isrand,
                    proxy_username=proxy_username,
                    proxy_password=proxy_password,
                    port=port,
                )
                proxies = self.normalize_exchange_proxies(response, fallback_order_id=order_id)
                fresh_proxies = _fresh(proxies)
                if not fresh_proxies:
                    if proxies:
                        local_error = f"同地区调换后仍返回旧 IP: {[item.get('ip') for item in proxies]}"
                    else:
                        local_error = "同地区调换未返回可用代理"
                    time.sleep(1.0)
                    continue
                matched, matched_tier, match_scope = _select_matched_proxies(fresh_proxies)
                if matched:
                    return {
                        "attempt": attempt,
                        "response": response,
                        "proxies": matched,
                        "strategy": "exchange_same_from_current_region",
                        "matched_bandwidth_tier": matched_tier,
                        "match_scope": match_scope,
                        "previous_proxy": current_proxy,
                        "previous_proxy_ip": current_proxy_ip,
                    }
                local_error = (
                    f"同地区调换返回的代理不满足目标地区/城市 {target_area_name}/{prefer_keyword or '-'}: "
                    f"{[item.get('ip') for item in fresh_proxies]}"
                )
                time.sleep(1.0)
            raise CanghaiIPAPIError(local_error or "同地区换 IP 失败")

        current_fast_path = _current_proxy_fast_path()
        if current_fast_path:
            return current_fast_path
        try:
            same_region_path = _same_region_exchange_path()
            if same_region_path:
                return same_region_path
        except CanghaiIPAPIError as exc:
            last_error = str(exc)
        for attempt in range(1, max(1, int(max_attempts)) + 1):
            if normalized_mode == "same":
                response = self.exchange_same(
                    order_ids=[order_id],
                    isrand=isrand,
                    proxy_username=proxy_username,
                    proxy_password=proxy_password,
                    port=port,
                )
            elif normalized_mode == "random":
                response = self.exchange_random(
                    order_ids=[order_id],
                    isrand=isrand,
                    proxy_username=proxy_username,
                    proxy_password=proxy_password,
                    port=port,
                    isp=random_isp,
                )
            else:
                if not target_area_name:
                    raise CanghaiIPConfigError("by_area 模式需要 target_area_name")
                try:
                    response = self.exchange_by_area(
                        order_ids=[order_id],
                        area_name=target_area_name,
                        prefer_keyword=prefer_keyword,
                        cid=cid,
                        pid=pid,
                        proxy_username=proxy_username,
                        proxy_password=proxy_password,
                        port=port,
                        isrand=isrand,
                        isp_id=isp_id,
                        bandwidth_priority=bandwidth_priority,
                        dry_run=dry_run,
                    )
                    if dry_run:
                        return {
                            "attempt": attempt,
                            "response": response,
                            "proxies": [],
                            "previous_proxy": current_proxy,
                            "previous_proxy_ip": current_proxy_ip,
                        }
                except CanghaiIPAPIError as exc:
                    last_error = str(exc)
                    break
            proxies = self.normalize_exchange_proxies(response, fallback_order_id=order_id)
            fresh_proxies = _fresh(proxies)
            if fresh_proxies:
                matched, matched_tier, match_scope = _select_matched_proxies(fresh_proxies)
                if not matched and reuse_current_proxy_ignore_bandwidth:
                    matched = [
                        item for item in fresh_proxies if _proxy_matches_target(
                            item,
                            required_tier=0,
                            require_prefer_keyword=bool(prefer_keyword and not city_fallback_to_region),
                        )
                    ]
                    matched_tier = 0
                    match_scope = "region" if matched else ""
                if not matched and normalized_mode == "by_area" and target_area_name:
                    last_error = (
                        f"调换返回的代理不满足目标地区/城市 {target_area_name}/{prefer_keyword or '-'}: "
                        f"{[item.get('ip') for item in fresh_proxies]}"
                    )
                    time.sleep(1.0)
                    continue
                payload = {
                    "attempt": attempt,
                    "response": response,
                    "proxies": matched or fresh_proxies,
                    "previous_proxy": current_proxy,
                    "previous_proxy_ip": current_proxy_ip,
                }
                if matched:
                    payload["matched_bandwidth_tier"] = matched_tier
                if match_scope:
                    payload["match_scope"] = match_scope
                if response.get("strategy"):
                    payload["strategy"] = response.get("strategy")
                if response.get("selection_meta"):
                    payload["selection_meta"] = response.get("selection_meta")
                return payload
            if proxies:
                last_error = f"调换后仍返回旧 IP: {[item.get('ip') for item in proxies]}"
            else:
                last_error = "调换接口未返回可用代理"
            time.sleep(1.0)
        raise CanghaiIPAPIError(last_error or "沧海换 IP 失败")

    @staticmethod
    def _is_active_stop_time(stop_time: str) -> bool:
        value = str(stop_time or "").strip()
        if not value:
            return False
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                dt = datetime.strptime(value, fmt)
                return dt.timestamp() > time.time()
            except Exception:
                continue
        return False


def build_canghaiip_client_from_settings(
    settings: Optional[Settings] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> CanghaiIPClient:
    resolved_settings = settings or get_settings()
    config = dict(overrides or {})
    auth = CanghaiAuthConfig(
        api_base_url=str(config.get("canghaiip_api_base_url") or getattr(resolved_settings, "CANGHAIIP_API_BASE_URL", "http://api.canghaiip.com") or "http://api.canghaiip.com").strip(),
        api_token=str(config.get("canghaiip_api_token") or getattr(resolved_settings, "CANGHAIIP_API_TOKEN", "") or "").strip(),
        username=str(config.get("canghaiip_username") or getattr(resolved_settings, "CANGHAIIP_USERNAME", "") or "").strip(),
        password=str(config.get("canghaiip_password") or getattr(resolved_settings, "CANGHAIIP_PASSWORD", "") or "").strip(),
        timeout_seconds=_safe_float(config.get("canghaiip_timeout_seconds") or getattr(resolved_settings, "CANGHAIIP_TIMEOUT_SECONDS", 30.0), 30.0),
        default_cid=_safe_int(config.get("canghaiip_default_cid") or getattr(resolved_settings, "CANGHAIIP_DEFAULT_CID", 30), 30),
        default_isrand=str(config.get("canghaiip_default_isrand") or getattr(resolved_settings, "CANGHAIIP_DEFAULT_ISRAND", "3") or "3"),
        default_port=_safe_int(config.get("canghaiip_default_port") or getattr(resolved_settings, "CANGHAIIP_DEFAULT_PORT", 0), 0),
    )
    return CanghaiIPClient(auth)
