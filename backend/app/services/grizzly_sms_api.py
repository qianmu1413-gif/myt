"""
GrizzlySMS 接码平台客户端
官方文档: https://grizzlysms.com/docs
"""
import time
from typing import Any, Dict, List, Optional, Sequence, Union

import requests
from loguru import logger


class GrizzlySMSClient:
    """GrizzlySMS 客户端，兼容当前项目里的接码调用方式。"""

    COUNTRY_ALIASES = {
        "australia": "175",
        "au": "175",
        "netherlands": "48",
        "nl": "48",
        "portugal": "117",
        "pt": "117",
        "france": "78",
        "fr": "78",
        "morocco": "37",
        "ma": "37",
        "england": "16",
        "unitedkingdom": "16",
        "uk": "16",
        "hongkong": "14",
        "hong_kong": "14",
        "china": "3",
        "usa": "187",
        "unitedstates": "187",
        "any": "999999",
        "anycountry": "999999",
    }

    PRODUCT_SERVICE_CODES = {
        "redbook": ["qf", "xgu"],
        "rednote": ["qf", "xgu"],
        "xiaohongshu": ["qf", "xgu"],
        "xhs": ["qf", "xgu"],
    }

    def __init__(self, api_key: str, base_url: str = "https://api.grizzlysms.com/stubs/handler_api.php"):
        self.api_key = api_key
        self.base_url = base_url
        self.session = requests.Session()
        # 接码平台请求必须直连；避免继承电脑侧 HTTP(S)_PROXY，导致查询/取消订单被代理干扰。
        self.session.trust_env = False
        self._ready_orders = set()

    def _reset_session(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass
        self.session = requests.Session()
        self.session.trust_env = False

    def _request_text(self, params: Dict[str, Any]) -> Optional[str]:
        payload = dict(params)
        payload["api_key"] = self.api_key

        last_exc: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                response = self.session.get(self.base_url, params=payload, timeout=30)
                response.raise_for_status()
                return response.text.strip()
            except requests.RequestException as exc:
                last_exc = exc
                logger.warning(f"GrizzlySMS 请求失败，准备重试({attempt}/3): {exc}")
                self._reset_session()
                time.sleep(min(attempt, 3))
        logger.error(f"GrizzlySMS 请求失败: {last_exc}")
        return None

    def _request_json(self, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        payload = dict(params)
        payload["api_key"] = self.api_key

        last_error: Optional[Exception] = None
        for attempt in range(1, 4):
            try:
                response = self.session.get(self.base_url, params=payload, timeout=30)
                response.raise_for_status()
                return response.json()
            except requests.RequestException as exc:
                last_error = exc
                logger.warning(f"GrizzlySMS JSON 请求失败，准备重试({attempt}/3): {exc}")
                self._reset_session()
                time.sleep(min(attempt, 3))
            except ValueError as exc:
                last_error = exc
                logger.warning(f"GrizzlySMS JSON 解析失败，准备重试({attempt}/3): {exc}")
                self._reset_session()
                time.sleep(min(attempt, 3))
        logger.error(f"GrizzlySMS JSON 请求失败: {last_error}")
        return None

    def _normalize_country(self, country: Union[str, int]) -> str:
        if isinstance(country, int):
            return str(country)

        value = str(country).strip()
        if value.isdigit():
            return value

        key = value.lower().replace(" ", "").replace("_", "").replace("-", "")
        return self.COUNTRY_ALIASES.get(key, value)

    def _normalize_services(
        self,
        service: Optional[Union[str, Sequence[str]]] = None,
        product: str = "redbook",
    ) -> List[str]:
        if service:
            if isinstance(service, str):
                return [service]
            return [item for item in service if item]

        key = product.lower().replace(" ", "").replace("_", "").replace("-", "")
        return self.PRODUCT_SERVICE_CODES.get(key, ["qf", "xgu"])

    def get_balance(self) -> Dict[str, Any]:
        raw = self._request_text({"action": "getBalance"})
        if not raw:
            return {"success": False, "error": "获取余额失败"}
        if raw.startswith("ACCESS_BALANCE:"):
            return {"success": True, "balance": float(raw.split(":", 1)[1]), "raw": raw}
        return {"success": False, "error": raw, "raw": raw}

    def get_services_list(self) -> Dict[str, Any]:
        data = self._request_json({"action": "getServicesList"})
        if not data:
            return {"success": False, "error": "获取服务列表失败"}
        return data

    def get_prices(
        self,
        country: Optional[Union[str, int]] = None,
        service: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"action": "getPrices"}
        normalized_country: Optional[str] = None
        if country is not None:
            normalized_country = self._normalize_country(country)
            params["country"] = normalized_country
        if service:
            params["service"] = service

        data = self._request_json(params)
        if data is None:
            return {"success": False, "error": "获取价格/库存失败"}

        if normalized_country and isinstance(data, dict):
            country_data = data.get(normalized_country, {})
            if service:
                service_data = country_data.get(service)
                return {
                    "success": True,
                    "country": normalized_country,
                    "service": service,
                    "data": service_data or {},
                }
            return {
                "success": True,
                "country": normalized_country,
                "data": country_data,
            }

        return {"success": True, "data": data}

    def get_countries(self) -> Dict[str, Any]:
        data = self._request_json({"action": "getCountries"})
        if not data:
            return {"success": False, "error": "获取国家列表失败"}
        return data

    def get_number(
        self,
        service: str = "xgu",
        country: Union[str, int] = "175",
        max_price: Optional[Union[str, int, float]] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "action": "getNumber",
            "service": service,
            "country": self._normalize_country(country),
        }
        if max_price is not None:
            params["maxPrice"] = max_price

        raw = self._request_text(params)
        if not raw:
            return {"success": False, "error": "取号失败"}

        if raw.startswith("ACCESS_NUMBER:"):
            _, order_id, phone = raw.split(":", 2)
            phone = phone.strip()
            if phone and not phone.startswith("+"):
                phone = f"+{phone}"
            return {
                "success": True,
                "id": order_id,
                "phone": phone,
                "service": service,
                "country": str(params["country"]),
                "raw": raw,
            }

        return {
            "success": False,
            "error": raw,
            "error_code": raw,
            "service": service,
            "country": str(params["country"]),
            "raw": raw,
        }

    def buy_number(
        self,
        country: Union[str, int] = "portugal",
        operator: str = "any",
        product: str = "redbook",
        service: Optional[Union[str, Sequence[str]]] = None,
    ) -> Dict[str, Any]:
        services = self._normalize_services(service=service, product=product)
        normalized_country = self._normalize_country(country)
        prices_result = self.get_prices(country=normalized_country)
        country_prices = prices_result.get("data", {}) if prices_result.get("success") else {}
        last_result: Dict[str, Any] = {"success": False, "error": "暂无可用号码"}
        checked_services: List[Dict[str, Any]] = []

        for service_code in services:
            service_inventory = country_prices.get(service_code) if isinstance(country_prices, dict) else None
            checked_services.append(
                {
                    "service": service_code,
                    "inventory": service_inventory or {},
                }
            )

            if isinstance(service_inventory, dict) and int(service_inventory.get("count") or 0) <= 0:
                last_result = {
                    "success": False,
                    "error": "NO_NUMBERS",
                    "error_code": "NO_NUMBERS",
                    "service": service_code,
                    "country": str(normalized_country),
                    "checked_services": checked_services,
                }
                continue

            result = self.get_number(service=service_code, country=country)
            if result.get("success"):
                result["operator"] = operator
                result["product"] = product
                result["checked_services"] = checked_services
                return result
            last_result = result
            if result.get("error_code") not in {"NO_NUMBERS", "NO_NUMBER", "NO_NUMBERS_FOR_YOU"}:
                break

        last_result["checked_services"] = checked_services
        return last_result

    def get_status(self, order_id: Union[str, int]) -> Dict[str, Any]:
        raw = self._request_text({"action": "getStatus", "id": str(order_id)})
        if not raw:
            return {"success": False, "error": "查询状态失败"}

        if raw.startswith("STATUS_OK:"):
            return {"success": True, "status": "ok", "code": raw.split(":", 1)[1], "raw": raw}
        if raw == "STATUS_WAIT_CODE":
            return {"success": True, "status": "waiting", "raw": raw}
        if raw == "STATUS_WAIT_RETRY":
            return {"success": True, "status": "wait_retry", "raw": raw}
        if raw == "STATUS_WAIT_RESEND":
            return {"success": True, "status": "wait_resend", "raw": raw}
        if raw == "STATUS_CANCEL":
            return {"success": True, "status": "cancelled", "raw": raw}

        return {"success": False, "error": raw, "raw": raw}

    def set_status(self, order_id: Union[str, int], status: int) -> Dict[str, Any]:
        raw = self._request_text({"action": "setStatus", "id": str(order_id), "status": status})
        if not raw:
            return {"success": False, "error": "设置状态失败"}

        return {
            "success": raw.startswith(("ACCESS_", "STATUS_")),
            "response": raw,
        }

    def mark_ready(self, order_id: Union[str, int]) -> bool:
        key = str(order_id)
        if key in self._ready_orders:
            return True
        result = self.set_status(order_id, 1)
        if result.get("success"):
            self._ready_orders.add(key)
            return True
        return False

    def request_resend(self, order_id: Union[str, int]) -> bool:
        return self.set_status(order_id, 3).get("success", False)

    def finish_order(self, order_id: Union[str, int]) -> bool:
        return self.set_status(order_id, 6).get("success", False)

    def complete_order(self, order_id: Union[str, int]) -> bool:
        return self.finish_order(order_id)

    def cancel_order(self, order_id: Union[str, int]) -> bool:
        status = self.get_status(order_id)
        if status.get("success") and status.get("status") == "cancelled":
            return True
        result = self.set_status(order_id, 8).get("success", False)
        if result:
            return True
        status = self.get_status(order_id)
        return bool(status.get("success") and status.get("status") == "cancelled")

    def wait_for_code(
        self,
        order_id: Union[str, int],
        timeout: int = 300,
        interval: int = 5,
    ) -> Optional[str]:
        self.mark_ready(order_id)
        start_time = time.time()

        while time.time() - start_time < timeout:
            result = self.get_status(order_id)
            if result.get("success"):
                status = result.get("status")
                if status == "ok":
                    code = result.get("code")
                    logger.info(f"收到验证码: {code}")
                    return code
                if status == "cancelled":
                    logger.warning("订单已取消")
                    return None
            time.sleep(interval)

        logger.warning(f"等待验证码超时 ({timeout}秒)")
        return None

    def wait_for_sms(
        self,
        order_id: Union[str, int],
        timeout: int = 300,
        interval: int = 5,
    ) -> Optional[str]:
        return self.wait_for_code(order_id, timeout=timeout, interval=interval)

    def close(self):
        self.session.close()
