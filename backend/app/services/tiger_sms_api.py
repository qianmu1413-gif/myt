"""
Tiger SMS接码平台API客户端
官方文档: https://tiger-sms.com/cn/api
"""
import requests
import time
from typing import Optional, Dict, Any
from loguru import logger


class TigerSMSClient:
    """Tiger SMS接码平台客户端"""

    def __init__(self, api_key: str):
        """
        初始化客户端

        Args:
            api_key: API密钥
        """
        self.api_key = api_key
        self.base_url = "https://tiger-sms.com"
        self.session = requests.Session()

    def _request(self, endpoint: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        发送API请求

        Args:
            endpoint: API端点
            params: 请求参数

        Returns:
            响应数据
        """
        if params is None:
            params = {}

        params['api_key'] = self.api_key

        try:
            url = f"{self.base_url}{endpoint}"
            response = self.session.get(url, params=params, timeout=30)
            response.raise_for_status()

            # Tiger SMS返回格式: status:data 或 直接返回数据
            result = response.text.strip()
            logger.debug(f"API响应: {result}")

            return {"success": True, "data": result}

        except requests.RequestException as e:
            logger.error(f"API请求失败: {str(e)}")
            return {"success": False, "error": str(e)}

    def get_balance(self) -> Dict[str, Any]:
        """
        获取账户余额

        Returns:
            余额信息
        """
        result = self._request("/stubs/handler_api.php", {
            "action": "getBalance"
        })

        if result["success"]:
            # 返回格式: ACCESS_BALANCE:余额
            data = result["data"]
            if "ACCESS_BALANCE" in data:
                balance = data.split(":")[1]
                return {"success": True, "balance": float(balance)}

        return result

    def get_number(self, service: str = "xhs", country: int = 0) -> Dict[str, Any]:
        """
        获取手机号码

        Args:
            service: 服务代码 (xhs=小红书)
            country: 国家代码 (0=俄罗斯, 1=乌克兰, 2=哈萨克斯坦, 中国等)

        Returns:
            手机号信息 {id, phone}
        """
        result = self._request("/stubs/handler_api.php", {
            "action": "getNumber",
            "service": service,
            "country": country
        })

        if result["success"]:
            data = result["data"]
            # 返回格式: ACCESS_NUMBER:id:phone
            if "ACCESS_NUMBER" in data:
                parts = data.split(":")
                return {
                    "success": True,
                    "id": parts[1],
                    "phone": parts[2]
                }
            elif "NO_NUMBERS" in data:
                return {"success": False, "error": "暂无可用号码"}
            elif "NO_BALANCE" in data:
                return {"success": False, "error": "余额不足"}

        return result

    def get_status(self, order_id: str) -> Dict[str, Any]:
        """
        获取验证码状态

        Args:
            order_id: 订单ID

        Returns:
            状态信息
        """
        result = self._request("/stubs/handler_api.php", {
            "action": "getStatus",
            "id": order_id
        })

        if result["success"]:
            data = result["data"]
            # 返回格式:
            # STATUS_WAIT_CODE - 等待验证码
            # STATUS_OK:code - 已收到验证码
            # STATUS_CANCEL - 已取消

            if "STATUS_OK" in data:
                code = data.split(":")[1]
                return {"success": True, "status": "ok", "code": code}
            elif "STATUS_WAIT_CODE" in data:
                return {"success": True, "status": "waiting"}
            elif "STATUS_CANCEL" in data:
                return {"success": True, "status": "cancelled"}

        return result

    def set_status(self, order_id: str, status: int) -> Dict[str, Any]:
        """
        设置订单状态

        Args:
            order_id: 订单ID
            status: 状态码
                1 - 通知已发送短信
                3 - 请求重新发送
                6 - 完成订单
                8 - 取消订单

        Returns:
            操作结果
        """
        result = self._request("/stubs/handler_api.php", {
            "action": "setStatus",
            "id": order_id,
            "status": status
        })

        if result["success"]:
            data = result["data"]
            if "ACCESS_ACTIVATION" in data or "ACCESS_READY" in data:
                return {"success": True}

        return result

    def wait_for_code(self, order_id: str, timeout: int = 300, interval: int = 5) -> Optional[str]:
        """
        等待接收验证码

        Args:
            order_id: 订单ID
            timeout: 超时时间（秒）
            interval: 检查间隔（秒）

        Returns:
            验证码，如果超时返回None
        """
        start_time = time.time()

        while time.time() - start_time < timeout:
            result = self.get_status(order_id)

            if result.get("success"):
                status = result.get("status")

                if status == "ok":
                    code = result.get("code")
                    logger.info(f"收到验证码: {code}")
                    return code
                elif status == "cancelled":
                    logger.warning("订单已取消")
                    return None

            time.sleep(interval)

        logger.warning(f"等待验证码超时 ({timeout}秒)")
        return None

    def cancel_order(self, order_id: str) -> bool:
        """
        取消订单

        Args:
            order_id: 订单ID

        Returns:
            是否成功
        """
        result = self.set_status(order_id, 8)
        return result.get("success", False)

    def complete_order(self, order_id: str) -> bool:
        """
        完成订单

        Args:
            order_id: 订单ID

        Returns:
            是否成功
        """
        result = self.set_status(order_id, 6)
        return result.get("success", False)

    def close(self):
        """关闭会话"""
        self.session.close()
