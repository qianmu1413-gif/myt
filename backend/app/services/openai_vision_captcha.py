from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xhs_captcha_jshook as solver  # noqa: E402


class OpenAIVisionCaptchaSolver:
    """轻量包装器：沿用 jshook 中的 AI 服务配置与解析逻辑。"""

    def __init__(self, timeout_seconds: float = 30):
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return solver.ai_service_is_configured(timeout_seconds=self.timeout_seconds)

    def solve(
        self,
        *,
        payload: Dict[str, Any],
        analysis: Optional[Dict[str, Any]] = None,
        local_solver_module: Any = None,
    ) -> Dict[str, Any]:
        result = solver.solve_payload(payload, prefer_ai=True)
        provider = str(result.get("provider") or "")
        if result.get("success") and provider.startswith("ai"):
            return {
                "success": True,
                "provider": provider,
                "payload": result,
            }
        return {
            "success": False,
            "error": result.get("error") or "AI 未返回可执行结果",
            "payload": result,
        }
