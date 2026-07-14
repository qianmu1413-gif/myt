"""
魔云腾 V3 主机 SDK API 客户端
官方文档: https://dev.moyunteng.com/docs/NewMYTOS/heziSDKAPI
"""
import asyncio
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from loguru import logger
import requests

from app.config import get_settings
from app.services.moyunteng_endpoint_resolver import resolve_super_sdk_config


class MoyuntengHostAPI:
    """魔云腾 V3 主机侧 API 客户端。"""

    def __init__(self, base_url: str, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.trust_env = False

    async def close(self):
        await asyncio.to_thread(self.session.close)

    def _request_any_sync(self, method: str, endpoint: str, **kwargs) -> Any:
        url = f"{self.base_url}{endpoint}"
        timeout = kwargs.pop("timeout", self.timeout)
        try:
            response = self.session.request(method, url, timeout=timeout, **kwargs)
            response.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"V3 主机 API 请求失败: {url}, 错误: {e}")
            raise

        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            return response.json()

        text = response.text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}

    def _request_any_with_base_sync(self, base_url: str, method: str, endpoint: str, **kwargs) -> Any:
        url = f"{str(base_url).rstrip('/')}{endpoint}"
        timeout = kwargs.pop("timeout", self.timeout)
        try:
            response = self.session.request(method, url, timeout=timeout, **kwargs)
            response.raise_for_status()
        except requests.RequestException as e:
            logger.error(f"MYT 扩展接口请求失败: {url}, 错误: {e}")
            raise

        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            return response.json()

        text = response.text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}

    async def _request_any(self, method: str, endpoint: str, **kwargs) -> Any:
        return await asyncio.to_thread(self._request_any_sync, method, endpoint, **kwargs)

    async def _request_any_with_base(self, base_url: str, method: str, endpoint: str, **kwargs) -> Any:
        return await asyncio.to_thread(self._request_any_with_base_sync, base_url, method, endpoint, **kwargs)

    @staticmethod
    def extract_items(payload: Any) -> List[Dict[str, Any]]:
        """兼容不同返回结构，提取安卓云机列表。"""
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]

        if not isinstance(payload, dict):
            return []

        data = payload.get("data")
        if isinstance(data, dict):
            for key in ("list", "items", "results"):
                value = data.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]

        for key in ("list", "items", "results", "msg"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]

        return []

    @staticmethod
    def extract_data(payload: Any) -> Any:
        if isinstance(payload, dict) and "data" in payload:
            return payload.get("data")
        return payload

    @staticmethod
    def _strip_backup_suffix(value: str) -> str:
        text = str(value or "").strip()
        lowered = text.lower()
        for suffix in (".tar.gz", ".tgz", ".tar"):
            if lowered.endswith(suffix):
                return text[: -len(suffix)]
        return text

    @classmethod
    def derive_backup_name_candidates(
        cls,
        backup_file: Union[Path, str],
        *,
        explicit_name: Optional[str] = None,
    ) -> List[str]:
        candidates: List[str] = []
        seen: set[str] = set()

        def _add(value: Any) -> None:
            text = str(value or "").strip()
            if not text:
                return
            normalized = Path(text).name.strip()
            if normalized and normalized not in seen:
                seen.add(normalized)
                candidates.append(normalized)
            stripped = cls._strip_backup_suffix(normalized)
            if stripped and stripped not in seen:
                seen.add(stripped)
                candidates.append(stripped)

        _add(explicit_name)
        _add(backup_file)
        _add(Path(str(backup_file)).expanduser().name)
        return candidates

    @classmethod
    def extract_backup_names(cls, payload: Any) -> List[str]:
        raw_items: List[Any] = []
        if isinstance(payload, dict):
            data = cls.extract_data(payload)
            if isinstance(data, list):
                raw_items = list(data)
            elif isinstance(data, dict):
                for key in ("list", "items", "results", "msg"):
                    value = data.get(key)
                    if isinstance(value, list):
                        raw_items = list(value)
                        break
            else:
                for key in ("list", "items", "results", "msg"):
                    value = payload.get(key)
                    if isinstance(value, list):
                        raw_items = list(value)
                        break
        elif isinstance(payload, list):
            raw_items = list(payload)

        names: List[str] = []
        seen: set[str] = set()

        def _add(value: Any) -> None:
            text = Path(str(value or "").strip()).name
            if text and text not in seen:
                seen.add(text)
                names.append(text)

        for item in raw_items:
            if isinstance(item, str):
                _add(item)
                continue
            if not isinstance(item, dict):
                continue
            for key in ("name", "file", "fileName", "filename", "local", "path"):
                value = item.get(key)
                if value:
                    _add(value)
                    break
        return names

    @staticmethod
    def is_success(payload: Any) -> bool:
        if not isinstance(payload, dict):
            return False

        success = payload.get("success")
        if success is False:
            return False
        if success is True:
            return True

        code = payload.get("code")
        if code in {0, 200}:
            return True

        if code is None and any(key in payload for key in ("count", "list", "items", "results")):
            return True

        return False

    @staticmethod
    def _parse_local_model_name(model_name: str) -> tuple[int, int, int, int, str]:
        upper_name = (model_name or "").upper()
        base_name = upper_name.split("_", 1)[0]

        family_rank = 0
        numeric_rank = 0
        variant_rank = 0
        version_rank = 0

        match = re.match(r"SM-([A-Z])(\d+)", base_name)
        if match:
            family = match.group(1)
            family_rank = {
                "S": 5,
                "F": 4,
                "A": 3,
                "G": 2,
                "M": 1,
            }.get(family, 0)
            numeric_rank = int(match.group(2))

        version_match = re.search(r"_V(\d+)$", upper_name)
        if version_match:
            version_rank = int(version_match.group(1))

        if base_name.endswith("ULTRA"):
            variant_rank = 3
        elif base_name.endswith("+"):
            variant_rank = 2
        elif base_name.endswith("FE"):
            variant_rank = 1

        return family_rank, numeric_rank, variant_rank, version_rank, upper_name

    @classmethod
    def select_preferred_local_model(
        cls,
        items: List[Dict[str, Any]],
        brand: str = "samsung",
    ) -> Optional[Dict[str, Any]]:
        if not items:
            return None

        normalized_brand = (brand or "").strip().lower()
        candidates = items

        if normalized_brand == "samsung":
            candidates = [
                item for item in items
                if str(item.get("name") or "").upper().startswith("SM-")
            ]

        if not candidates:
            return None

        return sorted(
            candidates,
            key=lambda item: (
                *cls._parse_local_model_name(str(item.get("name") or "")),
                int(item.get("mtimestamp") or 0),
            ),
            reverse=True,
        )[0]

    async def list_android_clouds(
        self,
        name: Optional[str] = None,
        running: Optional[bool] = None,
        index_num: Optional[int] = None,
    ) -> Dict[str, Any]:
        """获取安卓云机列表。"""
        params: Dict[str, Any] = {}
        if name:
            params["name"] = name
        if running is not None:
            params["running"] = running
        if index_num is not None:
            params["indexNum"] = index_num
        return await self._request_any("GET", "/android", params=params)

    async def create_android_cloud(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """创建安卓云机。"""
        return await self._request_any("POST", "/android", json=config)

    async def pull_android_image(
        self,
        image_url: str,
        *,
        timeout: int = 1800,
    ) -> Dict[str, Any]:
        """让 V3 宿主拉取 Docker 镜像。"""
        image_url = str(image_url or "").strip()
        if not image_url:
            raise ValueError("image_url 不能为空")
        return await self._request_any(
            "POST",
            "/android/pullImage",
            json={"imageUrl": image_url},
            timeout=float(timeout),
        )

    async def list_android_images(self, image_name: Optional[str] = None) -> Dict[str, Any]:
        """查询 V3 宿主可见的安卓镜像。"""
        params: Dict[str, Any] = {}
        if image_name:
            params["imageName"] = image_name
        return await self._request_any("GET", "/android/image", params=params)

    async def list_import_backup_files(
        self,
        *,
        timeout: Optional[int] = None,
    ) -> Any:
        sdk_config = resolve_super_sdk_config(timeout=timeout)
        return await self._request_any_with_base(
            sdk_config.base_url,
            "GET",
            "/dc_api/v1/mgr_export_filelist/list",
            timeout=float(sdk_config.timeout),
        )

    async def resolve_server_backup_name(
        self,
        backup_file: Union[Path, str],
        *,
        explicit_name: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> Optional[str]:
        payload = await self.list_import_backup_files(timeout=timeout)
        available_names = self.extract_backup_names(payload)
        if not available_names:
            return None

        available_by_key: Dict[str, str] = {}
        for available in available_names:
            for key in {available.lower(), self._strip_backup_suffix(available).lower()}:
                if key:
                    available_by_key.setdefault(key, available)

        for candidate in self.derive_backup_name_candidates(backup_file, explicit_name=explicit_name):
            for key in {candidate.lower(), self._strip_backup_suffix(candidate).lower()}:
                matched = available_by_key.get(key)
                if matched:
                    return matched
        return None

    async def import_android_cloud_from_server_backup(
        self,
        local_backup_name: str,
        *,
        name: str,
        index_num: int,
        timeout: int = 300,
        adb_port: Optional[int] = None,
    ) -> Any:
        backup_name = str(local_backup_name or "").strip()
        if not backup_name:
            raise ValueError("服务器本地备份名不能为空")

        sdk_config = resolve_super_sdk_config(timeout=timeout)
        settings = get_settings()
        host_ip = str(
            settings.MYT_LAN_SUPER_SDK_HOST_IP
            or settings.MYT_LAN_HOST_IP
            or settings.MYT_SUPER_SDK_HOST_IP
            or sdk_config.canonical_host_ip
            or sdk_config.host_ip
        ).strip()
        if not host_ip:
            raise RuntimeError("未配置可用的 MYT_SUPER_SDK_HOST_IP")

        params: Dict[str, Any] = {"local": backup_name}
        if adb_port is not None:
            params["rpa_port"] = int(adb_port)

        return await self._request_any_with_base(
            sdk_config.base_url,
            "GET",
            f"/dc_api/v1/import/{host_ip}/{name}/{int(index_num)}",
            params=params,
            timeout=float(max(int(timeout or 0), 60)),
        )

    async def import_android_cloud(
        self,
        backup_file: Path,
        *,
        name: str,
        index_num: int,
        timeout: int = 1800,
    ) -> Dict[str, Any]:
        """导入安卓云机。"""
        file_path = Path(backup_file).expanduser().resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"导入备份文件不存在: {file_path}")

        url = f"{self.base_url}/android/import"

        def _do_import() -> Any:
            cmd = [
                "curl",
                "-sS",
                "--http1.1",
                "--retry",
                "2",
                "--retry-delay",
                "3",
                "--retry-all-errors",
                "--max-time",
                str(timeout),
                "-X",
                "POST",
                "-H",
                "Expect:",
                "-F",
                f"name={name}",
                "-F",
                f"indexNum={index_num}",
                "-F",
                f"file=@{str(file_path)};type=application/gzip",
                url,
            ]
            completed = subprocess.run(cmd, capture_output=True, text=True)
            if completed.returncode != 0:
                raise RuntimeError(
                    f"curl 导入失败(code={completed.returncode}): {completed.stderr.strip() or completed.stdout.strip()}"
                )
            text = (completed.stdout or "").strip()
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"raw": text}

        return await asyncio.to_thread(_do_import)

    async def import_android_cloud_auto(
        self,
        backup_file: Path,
        *,
        name: str,
        index_num: int,
        timeout: int = 1800,
        prefer_local: Optional[bool] = None,
        explicit_server_backup_name: Optional[str] = None,
    ) -> Any:
        settings = get_settings()
        # V3 默认应走主机 API `/android/import`。
        # 只有显式开启兼容模式时，才尝试旧版 V2 Super SDK 的服务器本地备份导入。
        should_prefer_local = bool(settings.MYT_PREFER_LOCAL_IMPORT) if prefer_local is None else bool(prefer_local)
        local_failure: Optional[str] = None

        if should_prefer_local:
            candidate_server_names = self.derive_backup_name_candidates(
                backup_file,
                explicit_name=explicit_server_backup_name,
            )
            try:
                matched_backup_name = await self.resolve_server_backup_name(
                    backup_file,
                    explicit_name=explicit_server_backup_name,
                    timeout=min(max(int(timeout or 0), 60), 120),
                )
            except Exception as exc:  # noqa: BLE001
                matched_backup_name = None
                local_failure = str(exc)
                logger.warning(f"查询服务器本地备份池失败，准备回退上传导入: {exc}")

            if matched_backup_name:
                candidate_server_names = [matched_backup_name, *candidate_server_names]

            attempted_local_names: set[str] = set()
            for candidate_name in candidate_server_names:
                normalized_candidate = str(candidate_name or "").strip()
                if not normalized_candidate or normalized_candidate in attempted_local_names:
                    continue
                attempted_local_names.add(normalized_candidate)
                try:
                    result = await self.import_android_cloud_from_server_backup(
                        normalized_candidate,
                        name=name,
                        index_num=index_num,
                        timeout=min(max(int(timeout or 0), 60), 300),
                    )
                    if self.is_success(result):
                        if isinstance(result, dict):
                            result.setdefault("_import_meta", {})
                            result["_import_meta"].update(
                                {
                                    "mode": "server_local",
                                    "server_backup_name": normalized_candidate,
                                }
                            )
                        return result
                    local_failure = str(result.get("message") or result.get("error") or result) if isinstance(result, dict) else str(result)
                except Exception as exc:  # noqa: BLE001
                    local_failure = str(exc)
                    logger.warning(f"服务器本地导入失败({normalized_candidate})，准备尝试其他候选或回退上传导入: {exc}")

        try:
            result = await self.import_android_cloud(
                backup_file,
                name=name,
                index_num=index_num,
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001
            result = {
                "code": 500,
                "success": False,
                "message": str(exc),
                "error": str(exc),
            }
        if isinstance(result, dict):
            result.setdefault("_import_meta", {})
            result["_import_meta"].update(
                {
                    "mode": "upload",
                    "server_backup_name": None,
                    "local_fallback_reason": local_failure,
                }
            )
        return result

    async def export_android_cloud(
        self,
        name: str,
        *,
        timeout: int = 1800,
    ) -> Dict[str, Any]:
        """导出安卓云机。"""
        return await self._request_any(
            "POST",
            "/android/export",
            json={"name": name},
            timeout=float(timeout),
        )

    async def export_android_image(
        self,
        image_name: str,
        *,
        timeout: int = 1800,
    ) -> Dict[str, Any]:
        """导出宿主本地镜像为可下载文件。"""
        image_name = str(image_name or "").strip()
        if not image_name:
            raise ValueError("image_name 不能为空")
        return await self._request_any(
            "POST",
            "/android/image/export",
            json={"imageName": image_name},
            timeout=float(timeout),
        )

    async def download_android_image(
        self,
        filename: str,
        destination: Path,
        *,
        timeout: tuple[int, int] = (30, 3600),
    ) -> Dict[str, Any]:
        """下载已导出的宿主镜像文件。"""
        filename = str(filename or "").strip()
        if not filename:
            raise ValueError("filename 不能为空")

        dest_path = Path(destination).expanduser().resolve()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = dest_path.with_suffix(dest_path.suffix + ".partial")
        if temp_path.exists():
            temp_path.unlink()

        url = f"{self.base_url}/android/image/download"

        def _download() -> Any:
            downloaded = 0
            with self.session.get(url, params={"filename": filename}, stream=True, timeout=timeout) as response:
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                expected_size = int(content_length) if content_length and content_length.isdigit() else None
                with temp_path.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        downloaded += len(chunk)
            temp_path.replace(dest_path)
            return {
                "success": True,
                "path": str(dest_path),
                "expected_size": expected_size,
                "downloaded_size": downloaded,
            }

        return await asyncio.to_thread(_download)

    async def download_backup(
        self,
        export_name: str,
        destination: Path,
        *,
        timeout: tuple[int, int] = (30, 3600),
    ) -> Dict[str, Any]:
        """下载导出的备份包。"""
        dest_path = Path(destination).expanduser().resolve()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = dest_path.with_suffix(dest_path.suffix + ".partial")
        if temp_path.exists():
            temp_path.unlink()

        url = f"{self.base_url}/backup/download"

        def _download() -> Any:
            downloaded = 0
            with self.session.get(url, params={"name": export_name}, stream=True, timeout=timeout) as response:
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                expected_size = int(content_length) if content_length and content_length.isdigit() else None
                with temp_path.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        downloaded += len(chunk)
            temp_path.replace(dest_path)
            return {
                "success": True,
                "path": str(dest_path),
                "expected_size": expected_size,
                "downloaded_size": downloaded,
            }

        return await asyncio.to_thread(_download)

    async def copy_android_cloud(
        self,
        name: str,
        index_num: Optional[int] = None,
        count: int = 1,
    ) -> Dict[str, Any]:
        """复制安卓云机。"""
        params: Dict[str, Any] = {"name": name, "count": count}
        if index_num is not None:
            params["indexNum"] = index_num

        url = f"{self.base_url}/android/copy"

        def _do_copy() -> Any:
            response = self.session.get(url, params=params, timeout=max(self.timeout, 300))
            response.raise_for_status()
            text = response.text.strip()
            success = '"status":"done"' in text or '"status": "done"' in text or '"success":[' in text
            return {
                "code": 0 if success else 200,
                "success": success,
                "raw": text,
            }

        return await asyncio.to_thread(_do_copy)

    async def delete_android_cloud(self, name: str, *, timeout: int = 120) -> Dict[str, Any]:
        """删除安卓云机。"""
        return await self._request_any("DELETE", "/android", params={"name": name}, timeout=float(timeout))

    async def start_android_cloud(self, name: str) -> Dict[str, Any]:
        """启动安卓云机。"""
        return await self._request_any("POST", "/android/start", json={"name": name})

    async def stop_android_cloud(self, name: str) -> Dict[str, Any]:
        """关闭安卓云机。"""
        return await self._request_any("POST", "/android/stop", json={"name": name})

    async def restart_android_cloud(self, name: str) -> Dict[str, Any]:
        """重启安卓云机。"""
        return await self._request_any("POST", "/android/restart", json={"name": name})

    async def rename_android_cloud(self, name: str, new_name: str) -> Dict[str, Any]:
        """修改云机名称。"""
        return await self._request_any(
            "POST",
            "/android/rename",
            json={"name": name, "newName": new_name},
        )

    async def switch_android_model(
        self,
        name: str,
        local_model: Optional[str] = None,
        model_id: Optional[str] = None,
        model_name: Optional[str] = None,
        model_static: Optional[str] = None,
        country_code: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> Dict[str, Any]:
        """切换云机机型。"""
        payload: Dict[str, Any] = {"name": name}
        if model_id:
            payload["modelId"] = str(model_id)
        if model_name:
            payload["modelName"] = str(model_name)
        if local_model:
            payload["localModel"] = local_model
        if model_static:
            payload["modelStatic"] = model_static
        if country_code:
            payload["countryCode"] = country_code
        if latitude is not None:
            payload["latitude"] = latitude
        if longitude is not None:
            payload["longitude"] = longitude
        return await self._request_any("POST", "/android/switchModel", json=payload)

    async def list_local_phone_models(self) -> Dict[str, Any]:
        """获取本地机型列表。"""
        return await self._request_any("GET", "/phoneModel")

    async def list_online_phone_models(self) -> Dict[str, Any]:
        """获取线上机型列表。

        v3 主机的 `/android/phoneModel` 返回线上机型（含 modelId / 安卓大版本）。
        当新宿主本地机型库缺少固定流程机型时，可用 modelId 直接切换；
        主机会自动拉取/缓存该机型，后续 `/phoneModel` 也会出现对应本地包。
        """
        return await self._request_any("GET", "/android/phoneModel")

    async def get_recommended_local_model(self, brand: str = "samsung") -> Optional[Dict[str, Any]]:
        """按品牌推荐本地主机里可用的最新机型。"""
        payload = await self.list_local_phone_models()
        items = self.extract_items(payload)
        return self.select_preferred_local_model(items, brand=brand)

    async def ensure_index_reusable(self, index_num: int) -> Dict[str, Any]:
        """
        判断坑位是否可复用。
        规则：只要该坑位没有 running 云机，就视为可复用；不删除历史 exited 资源。
        """
        payload = await self.list_android_clouds(index_num=index_num)
        items = self.extract_items(payload)
        running_items = [
            item for item in items
            if str(item.get("status") or "").lower() == "running"
        ]
        return {
            "reusable": not running_items,
            "index_num": index_num,
            "all_items": items,
            "running_items": running_items,
        }

    async def wait_for_cloud(
        self,
        name: str,
        desired_status: Optional[str] = None,
        timeout: int = 120,
        interval: float = 2.0,
    ) -> Optional[Dict[str, Any]]:
        """轮询等待云机出现或达到目标状态。"""
        deadline = time.time() + timeout
        normalized_status = (desired_status or "").lower().strip() or None

        while time.time() < deadline:
            payload = await self.list_android_clouds(name=name)
            items = self.extract_items(payload)
            for item in items:
                if item.get("name") != name:
                    continue
                if normalized_status is None:
                    return item
                if str(item.get("status") or "").lower() == normalized_status:
                    return item
            await asyncio.sleep(interval)

        return None
