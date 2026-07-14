import base64
import importlib.util
import json
import mimetypes
import re
import sys
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.config import Settings, get_settings
from app.models.cover import CoverAnalysisMode, CoverPlatform
from app.services.ai_gateway_settings import AI_GATEWAY_SETTINGS_FILE, load_ai_gateway_settings, redact_ai_secret_text

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_IMAGE_MODEL = "gpt-image-2"


class CoverAIProviderError(RuntimeError):
    def __init__(self, message: str, *, status_code: Optional[int] = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class CoverAIGateway:
    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.jshook_path = Path(str(self.settings.COVER_JSHOOK_PATH or (PROJECT_ROOT / "jshook.py"))).resolve()
        self._validated_jshook = False
        self._settings_mtime_ns: Optional[int] = None
        self._apply_runtime_settings(force=True)

    def _apply_runtime_settings(self, *, force: bool = False) -> None:
        try:
            mtime_ns = AI_GATEWAY_SETTINGS_FILE.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        if not force and mtime_ns == self._settings_mtime_ns:
            return
        config = load_ai_gateway_settings(self.settings)
        self._settings_mtime_ns = mtime_ns
        self.text_base_url = str(config.get("base_url") or "").rstrip("/")
        self.text_api_key = str(config.get("api_key") or "").strip()
        self.image_base_url = str(config.get("image_base_url") or self.text_base_url or "").rstrip("/")
        self.image_api_key = str(config.get("image_api_key") or self.text_api_key or "").strip()
        self.text_model = str(config.get("text_model") or "gpt-5.4").strip()
        self.image_model = str(config.get("image_model") or DEFAULT_IMAGE_MODEL).strip()
        self.image_strict_model_match = bool(config.get("image_strict_model_match"))
        self.timeout = float(config.get("timeout_seconds") or self.settings.COVER_AI_TIMEOUT_SECONDS or 60.0)

    def is_text_configured(self) -> bool:
        self._apply_runtime_settings()
        return bool(self.text_base_url and self.text_api_key and self.text_model and self.jshook_path)

    def is_image_configured(self) -> bool:
        self._apply_runtime_settings()
        return bool(self.image_base_url and self.image_api_key and self.image_model and self.jshook_path)

    def _ensure_jshook(self) -> None:
        if self._validated_jshook:
            return
        if not self.jshook_path.exists():
            raise CoverAIProviderError(f"jshook 不存在: {self.jshook_path}")

        spec = importlib.util.spec_from_file_location("cover_ai_jshook", str(self.jshook_path))
        if spec is None or spec.loader is None:
            raise CoverAIProviderError(f"无法加载 jshook: {self.jshook_path}")
        project_root = str(PROJECT_ROOT)
        if project_root not in sys.path:
            sys.path.insert(0, project_root)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not hasattr(module, "solve_payload"):
            raise CoverAIProviderError("jshook 缺少 solve_payload 导出")
        self._validated_jshook = True

    def _headers(self, api_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _diagnose_error_hint(detail: str) -> str:
        text = str(detail or "").lower()
        if "auth_unavailable" in text or "no auth available" in text:
            return "Gemini 上游认证不可用：当前网关没有可用的 Google/Gem 认证。"
        if "verify your account to continue" in text or "validation_required" in text:
            return "Gemini 上游账号需要先完成 Google 账号验证。"
        if "404 page not found" in text:
            return "当前网关未开放这个端点。"
        if "额度已用尽" in text or "remainquota" in text:
            return "当前图片网关的 API Key 额度已用尽，需要更换 Key 或充值。"
        if "model_not_found" in text or "no available channel for model" in text:
            return "当前网关不提供这个模型，需切换到网关实际支持的模型名。"
        if "only imagen models are supported" in text:
            return "这个网关的 /images/generations 仅支持 Imagen 系列，不支持 Gemini image preview。"
        if "not implemented" in text:
            return "这个网关声明支持该模型，但当前请求协议尚未实现。"
        if "content_filter" in text:
            return "模型请求已到达上游，但当前返回被内容过滤拦截，且没有产出图片。"
        return ""

    def _gemini_native_generate_content_url(self, base_url: str, model: str) -> str:
        parts = urlsplit(base_url)
        path = (parts.path or "").rstrip("/")
        if path.endswith("/v1"):
            path = f"{path[:-3]}/v1beta"
        elif path.endswith("/v1beta"):
            path = path
        else:
            path = f"{path}/v1beta"
        final_path = f"{path}/models/{model}:generateContent"
        return urlunsplit((parts.scheme, parts.netloc, final_path, "", ""))

    async def _post_json(
        self,
        endpoint: str,
        payload: dict[str, Any],
        *,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> dict[str, Any]:
        self._apply_runtime_settings()
        self._ensure_jshook()
        chosen_api_key = str(api_key or "").strip()
        chosen_base_url = str(base_url or "").rstrip("/")
        if not chosen_api_key:
            raise CoverAIProviderError("AI 网关未配置")

        if endpoint.startswith(("http://", "https://")):
            url = endpoint
        else:
            if not chosen_base_url:
                raise CoverAIProviderError("AI 网关未配置")
            url = f"{chosen_base_url}{endpoint}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(url, headers=self._headers(chosen_api_key), json=payload)

        text = response.text
        if response.status_code >= 400:
            detail = redact_ai_secret_text(text[:1200], chosen_api_key, self.text_api_key, self.image_api_key)
            hint = self._diagnose_error_hint(detail)
            message = f"AI 网关调用失败 {response.status_code}: {detail}"
            if hint:
                message = f"{message} | {hint}"
            raise CoverAIProviderError(
                message,
                status_code=response.status_code,
                payload=detail,
            )

        try:
            return response.json()
        except Exception as exc:
            detail = redact_ai_secret_text(text[:500], chosen_api_key, self.text_api_key, self.image_api_key)
            raise CoverAIProviderError(f"AI 网关返回非 JSON: {detail}") from exc

    async def _download_binary(self, url: str, *, api_key: str) -> tuple[bytes, str]:
        self._ensure_jshook()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        if response.status_code >= 400:
            detail = redact_ai_secret_text(response.text[:300], api_key, self.text_api_key, self.image_api_key)
            raise CoverAIProviderError(
                f"下载生成图片失败 {response.status_code}: {detail}",
                status_code=response.status_code,
                payload=detail,
            )
        mime_type = response.headers.get("content-type", "image/png").split(";")[0].strip() or "image/png"
        return response.content, mime_type

    @staticmethod
    def _strip_json_wrapper(text: str) -> str:
        raw = str(text or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?", "", raw).strip()
            raw = re.sub(r"```$", "", raw).strip()
        return raw

    @classmethod
    def _parse_json_text(cls, text: str) -> dict[str, Any]:
        raw = cls._strip_json_wrapper(text)
        try:
            return json.loads(raw)
        except Exception as exc:
            raise CoverAIProviderError(f"模型未返回有效 JSON: {raw[:400]}") from exc

    @staticmethod
    def _extract_chat_text(payload: dict[str, Any]) -> str:
        choices = payload.get("choices") or []
        if not choices:
            raise CoverAIProviderError(f"chat/completions 返回缺少 choices: {payload}")
        message = (choices[0] or {}).get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") in {"text", "output_text"} and item.get("text"):
                        parts.append(str(item.get("text")))
                    elif item.get("content"):
                        parts.append(str(item.get("content")))
            return "\n".join(parts)
        return str(content or "")

    @staticmethod
    def _make_data_url(image_bytes: bytes, mime_type: Optional[str]) -> str:
        content_type = str(mime_type or "image/png").strip() or "image/png"
        encoded = base64.b64encode(image_bytes).decode("ascii")
        return f"data:{content_type};base64,{encoded}"

    @staticmethod
    def _normalize_aspect_ratio(value: str) -> str:
        allowed = {"1:1", "3:4", "4:5", "9:16"}
        text = str(value or "3:4").strip()
        return text if text in allowed else "3:4"

    async def generate_strategy(self, brief: dict[str, Any]) -> dict[str, Any]:
        if not self.is_text_configured():
            raise CoverAIProviderError("GPT 文本模型未配置")

        topic = brief.get("topic") or "未命名主题"
        audience = brief.get("audience") or "泛人群"
        benefit = brief.get("benefit") or "提升点击率"
        content_type = brief.get("content_type") or "干货"
        track = brief.get("track") or "内容运营"
        mood = brief.get("mood") or "高点击、可信、干净"
        headline_style = brief.get("headline_style") or "混合爆款"
        visual_style = brief.get("visual_style") or "小红书封面"
        whitespace = brief.get("whitespace_preference") or "left_top"

        system_prompt = (
            "你是一个小红书封面策划助手。"
            "请严格输出 JSON，不要输出 Markdown，不要输出多余解释。"
            "标题需要适合小红书封面，中文，短促有点击感。"
            "recommended_aspect_ratio 必须是 3:4、4:5、9:16、1:1 之一，默认优先 3:4 或 4:5。"
            "score 必须是 0 到 100 的整数。"
        )
        user_prompt = {
            "task": "根据 brief 输出标题策略和视觉策略",
            "platform": "xiaohongshu",
            "brief": {
                "topic": topic,
                "audience": audience,
                "benefit": benefit,
                "content_type": content_type,
                "track": track,
                "mood": mood,
                "headline_style": headline_style,
                "visual_style": visual_style,
                "whitespace_preference": whitespace,
            },
            "output_schema": {
                "title_suggestions": [
                    {
                        "text": "标题文案",
                        "title_type": "数字型/避坑型/对比型/清单型/情绪型/收益型",
                        "reason": "一句话说明为什么适合",
                        "score": 92,
                    }
                ],
                "visual_strategy": {
                    "headline_style": "",
                    "visual_style": "",
                    "subject": "",
                    "scene": "",
                    "composition": "",
                    "hooks": [""],
                    "whitespace": "left_top/right_top/center/top",
                    "colors": ["#F8F4EE", "#FF4D6D", "#171717"],
                    "mood": "",
                    "negative_prompt": [""],
                    "recommended_template_names": [""],
                    "brief_summary": ""
                },
                "recommended_aspect_ratio": "3:4",
                "model_suggestion": DEFAULT_IMAGE_MODEL
            }
        }

        payload = {
            "model": self.text_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
            ],
            "temperature": 0.3,
            "max_tokens": 1400,
            "response_format": {"type": "json_object"},
        }
        response = await self._post_json(
            "/chat/completions",
            payload,
            base_url=self.text_base_url,
            api_key=self.text_api_key,
        )
        parsed = self._parse_json_text(self._extract_chat_text(response))
        return parsed

    async def analyze_reference_image(
        self,
        image_bytes: bytes,
        mime_type: Optional[str],
        *,
        mode: CoverAnalysisMode,
        focus: list[str],
        platform: CoverPlatform,
        user_notes: Optional[str],
    ) -> dict[str, Any]:
        if not self.is_text_configured():
            raise CoverAIProviderError("GPT 拆图模型未配置")

        data_url = self._make_data_url(image_bytes, mime_type)
        system_prompt = (
            "你是一个小红书封面参考图拆解助手。"
            "你要从图片中提炼可复用的视觉结构，而不是简单复刻原图。"
            "请严格输出 JSON 对象，不要输出 Markdown。"
            "所有坐标都用 0 到 1 的归一化比例。"
            "dominant 颜色请输出十六进制颜色数组。"
            "prompt_variants 必须写成适合生图模型使用的英文 prompt。"
            "negative_prompt 输出数组。"
            "如果不确定，给最合理的近似判断。"
        )
        schema_prompt = {
            "task": "分析参考图并输出可复用 prompt",
            "platform": platform.value,
            "mode": mode.value,
            "focus": focus,
            "user_notes": user_notes or "",
            "output_schema": {
                "summary": "一句中文总结",
                "subject": {
                    "type": "person/product/scene/collage/illustration",
                    "count": 1,
                    "pose": "",
                    "expression": ""
                },
                "composition": {
                    "layout": "",
                    "camera_angle": "",
                    "shot_size": "",
                    "white_space": {
                        "position": "left_top/right_top/top/center/bottom",
                        "coverage_ratio": 0.34
                    }
                },
                "style": {
                    "genre": "xiaohongshu_cover",
                    "visual_mood": [""],
                    "render_style": [""],
                    "texture": ""
                },
                "colors": {
                    "dominant": ["#F8F4EE", "#FF4D6D", "#171717"],
                    "temperature": "warm/cool/neutral"
                },
                "text_layers": {
                    "headline_zone": "",
                    "headline_density": "low/medium/high",
                    "sticker_elements": [""],
                    "cta_style": ""
                },
                "hooks": [""],
                "prompt_variants": {
                    "recreate": "",
                    "inspired": "",
                    "transfer": ""
                },
                "negative_prompt": [""],
                "layout_blueprint": {
                    "headline_box": [0.06, 0.08, 0.44, 0.28],
                    "subheadline_box": [0.08, 0.31, 0.34, 0.12],
                    "badge_box": [0.08, 0.46, 0.22, 0.1],
                    "subject_zone": [0.5, 0.12, 0.38, 0.7]
                },
                "risk_flags": [""],
                "reusability": {
                    "recommended_reuse": [""],
                    "avoid_copying": [""],
                    "focus": []
                }
            }
        }

        payload = {
            "model": self.text_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": json.dumps(schema_prompt, ensure_ascii=False)},
                        {"type": "image_url", "image_url": {"url": data_url, "detail": "high"}},
                    ],
                },
            ],
            "temperature": 0.2,
            "max_tokens": 2200,
            "response_format": {"type": "json_object"},
        }
        response = await self._post_json(
            "/chat/completions",
            payload,
            base_url=self.text_base_url,
            api_key=self.text_api_key,
        )
        parsed = self._parse_json_text(self._extract_chat_text(response))
        return parsed

    def _size_for_aspect_ratio(self, aspect_ratio: str) -> str:
        normalized = self._normalize_aspect_ratio(aspect_ratio)
        return {
            "1:1": "1024x1024",
            "3:4": "1024x1536",
            "4:5": "1024x1536",
            "9:16": "1024x1536",
        }.get(normalized, "1024x1536")

    @staticmethod
    def _is_direct_image_model(model: Optional[str]) -> bool:
        normalized = str(model or "").strip().lower()
        return normalized.startswith("gpt-image-") or normalized.startswith("dall-e-")

    def requires_direct_model_match(self, model: Optional[str] = None) -> bool:
        self._apply_runtime_settings()
        selected_model = str(model or self.image_model or DEFAULT_IMAGE_MODEL).strip()
        return bool(self.image_strict_model_match and self._is_direct_image_model(selected_model))

    @staticmethod
    def _iter_image_nodes(value: Any):
        if isinstance(value, dict):
            inline_data = value.get("inlineData") or value.get("inline_data")
            if isinstance(inline_data, dict) and inline_data.get("data"):
                yield {
                    "kind": "b64",
                    "data": inline_data.get("data"),
                    "mime_type": inline_data.get("mimeType") or inline_data.get("mime_type") or "image/png",
                    "revised_prompt": value.get("revised_prompt"),
                }
            if value.get("b64_json"):
                yield {
                    "kind": "b64",
                    "data": value.get("b64_json"),
                    "mime_type": value.get("mime_type") or "image/png",
                    "revised_prompt": value.get("revised_prompt"),
                }
            if value.get("image_base64"):
                yield {
                    "kind": "b64",
                    "data": value.get("image_base64"),
                    "mime_type": value.get("mime_type") or "image/png",
                    "revised_prompt": value.get("revised_prompt"),
                }
            if value.get("type") == "image_generation_call" and value.get("result"):
                yield {
                    "kind": "b64",
                    "data": value.get("result"),
                    "mime_type": value.get("mime_type") or "image/png",
                    "revised_prompt": value.get("revised_prompt"),
                }
            if value.get("url") and isinstance(value.get("url"), str) and value.get("url", "").startswith(("http://", "https://")):
                yield {
                    "kind": "url",
                    "data": value.get("url"),
                    "mime_type": value.get("mime_type") or mimetypes.guess_type(value.get("url"))[0] or "image/png",
                    "revised_prompt": value.get("revised_prompt"),
                }
            for item in value.values():
                for child in CoverAIGateway._iter_image_nodes(item):
                    yield child
        elif isinstance(value, list):
            for item in value:
                for child in CoverAIGateway._iter_image_nodes(item):
                    yield child

    async def _extract_generated_images(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        items = []
        for node in self._iter_image_nodes(payload):
            if node["kind"] == "b64":
                try:
                    image_bytes = base64.b64decode(node["data"])
                except Exception:
                    continue
                items.append(
                    {
                        "bytes": image_bytes,
                        "mime_type": node.get("mime_type") or "image/png",
                        "revised_prompt": node.get("revised_prompt"),
                    }
                )
            elif node["kind"] == "url":
                image_bytes, mime_type = await self._download_binary(node["data"], api_key=self.image_api_key)
                items.append(
                    {
                        "bytes": image_bytes,
                        "mime_type": mime_type,
                        "revised_prompt": node.get("revised_prompt"),
                        "source_url": node["data"],
                    }
                )
        return items

    async def generate_images(
        self,
        *,
        prompt: str,
        negative_prompt: Optional[str],
        aspect_ratio: str,
        image_count: int,
        style_strength: str,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        if not self.is_image_configured():
            raise CoverAIProviderError("GPT 生图模型未配置")

        selected_model = str(model or self.image_model or DEFAULT_IMAGE_MODEL).strip()
        composed_prompt = (
            f"{prompt.strip()}\n"
            f"Aspect ratio: {self._normalize_aspect_ratio(aspect_ratio)}.\n"
            f"Style strength: {style_strength}.\n"
            "This is a Xiaohongshu cover base image. Leave clean whitespace for later programmatic headline overlay."
        ).strip()
        if negative_prompt:
            composed_prompt += f"\nAvoid: {negative_prompt.strip()}"

        requires_direct_match = self.requires_direct_model_match(selected_model)
        openai_image_payload = {
            "model": selected_model,
            "prompt": composed_prompt,
            "n": image_count,
            "size": self._size_for_aspect_ratio(aspect_ratio),
        }
        request_specs = [
            (
                "openai_images_generations",
                "/images/generations",
                openai_image_payload,
            ),
            (
                "openai_images_generations_legacy_b64",
                "/images/generations",
                {
                    **openai_image_payload,
                    "response_format": "b64_json",
                },
            ),
        ]
        direct_success_endpoints = {"openai_images_generations", "openai_images_generations_legacy_b64", "gemini_native_generate_content"}
        if not requires_direct_match:
            request_specs.append(
                (
                    "openai_responses_image_tool",
                    "/responses",
                    {
                        "model": self.text_model,
                        "input": (
                            f"Use the image generation tool to create exactly {max(1, int(image_count))} image(s). "
                            "Return the generated image result, not a text-only description.\n\n"
                            f"{composed_prompt}"
                        ),
                        "tools": [
                            {
                                "type": "image_generation",
                                "size": self._size_for_aspect_ratio(aspect_ratio),
                            }
                        ],
                    },
                )
            )
        if "gemini" in selected_model.lower():
            native_gemini_url = self._gemini_native_generate_content_url(self.image_base_url, selected_model)
            request_specs.append(
                (
                    "gemini_native_generate_content",
                    native_gemini_url,
                    {
                        "contents": [
                            {
                                "parts": [
                                    {
                                        "text": composed_prompt,
                                    }
                                ]
                            }
                        ],
                        "generationConfig": {
                            "responseModalities": ["IMAGE", "TEXT"],
                            "candidateCount": max(1, int(image_count)),
                        },
                    },
                )
            )
        if not requires_direct_match:
            request_specs.extend(
                [
                    (
                        "openai_responses",
                        "/responses",
                        {
                            "model": selected_model,
                            "input": composed_prompt,
                        },
                    ),
                    (
                        "openai_chat_completions",
                        "/chat/completions",
                        {
                            "model": selected_model,
                            "messages": [
                                {"role": "user", "content": composed_prompt},
                            ],
                            "max_tokens": 800,
                        },
                    ),
                ]
            )

        attempts = []
        for label, endpoint, payload in request_specs:
            try:
                response = await self._post_json(
                    endpoint,
                    payload,
                    base_url=self.image_base_url,
                    api_key=self.image_api_key,
                )
                images = await self._extract_generated_images(response)
                if images:
                    return {
                        "provider": "gateway_gpt_image",
                        "provider_status": "live",
                        "source": f"gateway:{label}",
                        "requested_model": selected_model,
                        "transport_model": payload.get("model") if isinstance(payload, dict) else None,
                        "model_match_guaranteed": label in direct_success_endpoints,
                        "images": images,
                        "raw": response,
                    }
                attempts.append({"endpoint": label, "status": "no_images", "response_keys": list(response.keys())[:20]})
            except CoverAIProviderError as exc:
                attempts.append({
                    "endpoint": label,
                    "status": "error",
                    "message": str(exc),
                    "status_code": exc.status_code,
                })

        if requires_direct_match:
            raise CoverAIProviderError(
                f"当前网关未真正支持 {selected_model} 的直连图片接口。"
                " /models 列出模型不代表 /images/generations 可用。"
                " 要真实使用这个模型，请把 COVER_IMAGE_BASE_URL / COVER_IMAGE_API_KEY 切到官方 OpenAI 图片接口，"
                " 或让网关提供商升级并绑定该模型的图片通道。"
                f" 失败详情: {json.dumps(attempts, ensure_ascii=False)[:1000]}",
                payload=attempts,
            )

        raise CoverAIProviderError(
            f"GPT 生图接口不可用: {json.dumps(attempts, ensure_ascii=False)[:1200]}",
            payload=attempts,
        )
