"""
5sim接码平台API客户端
官方文档: https://5sim.net/docs
"""
import requests
import time
from typing import Optional, Dict, Any, List
from loguru import logger


class FiveSimClient:
    """5sim接码平台客户端"""

    @staticmethod
    def _normalize_product(product: str) -> str:
        raw = str(product or "").strip().lower()
        if raw in {"", "xiaohongshu", "rednote", "xhs"}:
            return "redbook"
        return raw

    @staticmethod
    def _normalize_country(country: str) -> str:
        raw = str(country or "").strip().lower()
        if raw in {"unitedstates", "us", "united_states"}:
            return "usa"
        if raw in {"unitedkingdom", "uk", "greatbritain", "great_britain"}:
            return "england"
        return raw

    def __init__(self, api_key: str = ""):
        """
        初始化客户端

        Args:
            api_key: API密钥
        """
        self.api_key = api_key
        self.base_url = "https://5sim.net/v1"
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json"
        })
        if api_key:
            self.session.headers.update({
                "Authorization": f"Bearer {api_key}",
            })

    def _request(self, method: str, endpoint: str, **kwargs) -> Dict[str, Any]:
        """
        发送API请求

        Args:
            method: HTTP方法
            endpoint: API端点
            **kwargs: 其他请求参数

        Returns:
            响应数据
        """
        try:
            url = f"{self.base_url}{endpoint}"
            response = self.session.request(method, url, timeout=30, **kwargs)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            detail = ""
            response = getattr(e, "response", None)
            if response is not None:
                try:
                    detail = (response.text or "").strip()
                except Exception:
                    detail = ""
            message = str(e)
            if detail and detail.lower() not in message.lower():
                message = f"{message}: {detail}"
            try:
                e.args = (message,)
            except Exception:
                pass
            logger.error(f"5sim API请求失败: {message}")
            raise

    def get_balance(self) -> Dict[str, Any]:
        """获取账户余额"""
        return self._request("GET", "/user/profile")

    def get_prices(self, country: str = "unitedkingdom", product: str = "xiaohongshu") -> Dict[str, Any]:
        """
        获取价格和接码率信息

        Args:
            country: 国家代码（如 "unitedkingdom", "russia", "china"）
            product: 产品名称

        Returns:
            价格信息，包含接码率
        """
        normalized_country = self._normalize_country(country)
        normalized_product = self._normalize_product(product)
        return self._request("GET", f"/guest/prices?country={normalized_country}&product={normalized_product}")

    def get_product_catalog(self, product: str = "xiaohongshu") -> Dict[str, Any]:
        """
        获取某个产品在所有国家/运营商下的可用性目录。

        Returns:
            {country_slug: {operator_slug: {cost, count, rate, ...}}}
        """
        normalized_product = self._normalize_product(product)
        return self._request("GET", f"/guest/products/{normalized_product}/any")

    def buy_number(self, country: str, operator: str = "any", product: str = "xiaohongshu") -> Dict[str, Any]:
        """
        购买号码

        Args:
            country: 国家代码（如 "unitedkingdom"）
            operator: 运营商（如 "any", "o2", "vodafone"）
            product: 产品名称

        Returns:
            订单信息 {id, phone, ...}
        """
        normalized_country = self._normalize_country(country)
        normalized_operator = str(operator or "any").strip().lower() or "any"
        normalized_product = self._normalize_product(product)
        return self._request(
            "GET",
            f"/user/buy/activation/{normalized_country}/{normalized_operator}/{normalized_product}",
        )

    def check_order(self, order_id: int) -> Dict[str, Any]:
        """
        检查订单状态

        Args:
            order_id: 订单ID

        Returns:
            订单状态信息
        """
        return self._request("GET", f"/user/check/{order_id}")

    def finish_order(self, order_id: int) -> Dict[str, Any]:
        """
        完成订单

        Args:
            order_id: 订单ID

        Returns:
            操作结果
        """
        return self._request("GET", f"/user/finish/{order_id}")

    def cancel_order(self, order_id: int) -> Dict[str, Any]:
        """
        取消订单

        Args:
            order_id: 订单ID

        Returns:
            操作结果
        """
        return self._request("GET", f"/user/cancel/{order_id}")

    def wait_for_sms(self, order_id: int, timeout: int = 300, interval: int = 5) -> Optional[str]:
        """
        等待接收短信验证码

        Args:
            order_id: 订单ID
            timeout: 超时时间（秒）
            interval: 检查间隔（秒）

        Returns:
            验证码，如果超时返回None
        """
        start_time = time.time()

        while time.time() - start_time < timeout:
            try:
                result = self.check_order(order_id)

                # 检查是否收到短信
                if result.get("sms"):
                    sms_list = result["sms"]
                    if sms_list and len(sms_list) > 0:
                        sms_text = sms_list[0].get("text", "")
                        # 提取验证码（通常是4-6位数字）
                        import re
                        code_match = re.search(r'\b(\d{4,6})\b', sms_text)
                        if code_match:
                            code = code_match.group(1)
                            logger.info(f"收到验证码: {code}")
                            return code
                        else:
                            logger.warning(f"短信中未找到验证码: {sms_text}")
                            return sms_text

                # 检查订单状态
                status = result.get("status")
                if status == "CANCELED":
                    logger.warning("订单已取消")
                    return None
                elif status == "FINISHED":
                    logger.warning("订单已完成但未收到验证码")
                    return None

            except Exception as e:
                logger.error(f"检查订单状态失败: {str(e)}")

            time.sleep(interval)

        logger.warning(f"等待验证码超时 ({timeout}秒)")
        return None

    def get_best_country_for_product(self, product: str = "xiaohongshu") -> Dict[str, Any]:
        """
        获取指定产品接码率最高的国家

        Args:
            product: 产品名称

        Returns:
            最佳国家信息
        """
        try:
            # 获取所有国家的价格信息
            normalized_product = self._normalize_product(product)
            all_prices = self._request("GET", f"/guest/products/{normalized_product}/any")

            # 找出接码率最高的国家
            best_country = None
            best_rate = 0

            for country, operators in all_prices.items():
                for operator, info in operators.items():
                    rate = info.get("rate", 0)
                    if rate > best_rate:
                        best_rate = rate
                        best_country = {
                            "country": country,
                            "operator": operator,
                            "rate": rate,
                            "price": info.get("cost", 0),
                            "count": info.get("count", 0)
                        }

            return best_country
        except Exception as e:
            logger.error(f"获取最佳国家失败: {str(e)}")
            return None

    def close(self):
        """关闭会话"""
        self.session.close()
