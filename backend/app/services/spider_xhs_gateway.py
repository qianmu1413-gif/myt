from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from app.config import get_settings
from app.services.xhs_browser_search_service import XHSBrowserSearchService

settings = get_settings()
PROJECT_ROOT = Path(__file__).resolve().parents[3]
WORKER_SCRIPT = (PROJECT_ROOT / 'backend' / 'app' / 'services' / 'spider_xhs_worker.py').resolve()
COOKIE_PROBE_SCRIPT = (PROJECT_ROOT / 'xiaohongshu-creator-main' / 'api' / 'xhsCookieProbe.py').resolve()


class SpiderXHSGatewayError(RuntimeError):
    pass


class SpiderXHSGateway:
    @staticmethod
    def _mask_cookie(value: str) -> str:
        text = str(value or '').strip()
        if len(text) <= 24:
            return f'{text[:4]}...{text[-4:]}' if text else ''
        return f'{text[:14]} ... {text[-10:]}'

    @classmethod
    def resolve_spider_root(cls) -> Path:
        candidates = [
            Path(str(settings.XHS_HOTSPOT_SPIDER_ROOT or '')).expanduser(),
            PROJECT_ROOT.parent / 'Spider_XHS',
            PROJECT_ROOT / 'Spider_XHS',
        ]
        for candidate in candidates:
            if candidate and candidate.exists():
                return candidate.resolve()
        raise SpiderXHSGatewayError('未找到 Spider_XHS 目录，请检查 XHS_HOTSPOT_SPIDER_ROOT 配置')

    @classmethod
    def _read_cookie_from_spider_env(cls, spider_root: Path) -> str:
        env_path = spider_root / '.env'
        if not env_path.exists():
            return ''
        for line in env_path.read_text(encoding='utf-8', errors='ignore').splitlines():
            if '=' not in line:
                continue
            key, value = line.split('=', 1)
            if key.strip().upper() not in {'COOKIE', 'COOKIES'}:
                continue
            cookie = value.strip().strip('"').strip("'")
            if cookie and cookie != "''":
                return cookie
        return ''

    @classmethod
    def _run_cookie_probe_sync(cls, spider_root: Path) -> dict[str, Any]:
        if not COOKIE_PROBE_SCRIPT.exists():
            return {'success': False, 'message': f'未找到 Cookie 探测脚本: {COOKIE_PROBE_SCRIPT}'}
        payload = {
            'chromeProfileName': str(settings.XHS_HOTSPOT_CHROME_PROFILE or '').strip(),
            'spiderRoot': str(spider_root),
        }
        process = subprocess.run(
            [sys.executable, str(COOKIE_PROBE_SCRIPT), json.dumps(payload, ensure_ascii=False)],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(PROJECT_ROOT),
        )
        stdout = str(process.stdout or '').strip()
        stderr = str(process.stderr or '').strip()
        parsed: dict[str, Any] = {}
        for line in reversed([item for item in stdout.splitlines() if item.strip()]):
            try:
                candidate = json.loads(line)
            except Exception:
                continue
            if isinstance(candidate, dict):
                parsed = candidate
                break
        if process.returncode != 0 and not parsed:
            return {'success': False, 'message': stderr or 'Cookie 探测失败'}
        return parsed or {'success': process.returncode == 0, 'message': stderr or 'Cookie 探测完成'}

    @classmethod
    async def resolve_auth(cls) -> dict[str, Any]:
        spider_root = cls.resolve_spider_root()
        cookie = str(settings.XHS_HOTSPOT_COOKIE or '').strip()
        cookie_source = ''
        probe_meta: dict[str, Any] = {}
        if cookie:
            cookie_source = 'settings'
        else:
            cookie = cls._read_cookie_from_spider_env(spider_root)
            if cookie:
                cookie_source = 'spider_env'
        if not cookie and settings.XHS_HOTSPOT_AUTO_PROBE_COOKIE:
            probe_meta = await asyncio.to_thread(cls._run_cookie_probe_sync, spider_root)
            if probe_meta.get('success') and probe_meta.get('cookie'):
                cookie = str(probe_meta.get('cookie') or '').strip()
                cookie_source = 'chrome_probe'
        if not cookie:
            message = str(probe_meta.get('message') or '未找到可用 Cookie').strip()
            raise SpiderXHSGatewayError(
                f'{message}。请先通过你提供的 jshook / Spider_XHS 登录链路拿到 Cookie，或在环境变量 XHS_HOTSPOT_COOKIE 中显式配置。'
            )
        return {
            'spider_root': str(spider_root),
            'cookie': cookie,
            'cookie_source': cookie_source or 'unknown',
            'cookie_preview': cls._mask_cookie(cookie),
            'probe': {k: v for k, v in probe_meta.items() if k != 'cookie'},
        }

    @classmethod
    def _run_worker_sync(cls, payload: dict[str, Any]) -> dict[str, Any]:
        if not WORKER_SCRIPT.exists():
            raise SpiderXHSGatewayError(f'未找到 Spider_XHS worker: {WORKER_SCRIPT}')
        spider_root = Path(str(payload.get('spider_root') or '')).expanduser().resolve()
        node_modules = spider_root / 'node_modules'
        env = os.environ.copy()
        if node_modules.exists():
            existing_node_path = str(env.get('NODE_PATH') or '').strip()
            env['NODE_PATH'] = (
                f'{node_modules}{os.pathsep}{existing_node_path}' if existing_node_path else str(node_modules)
            )
        process = subprocess.run(
            [sys.executable, str(WORKER_SCRIPT)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=max(30, int(settings.XHS_HOTSPOT_WORKER_TIMEOUT_SECONDS or 180)),
            cwd=str(spider_root if spider_root.exists() else PROJECT_ROOT),
            env=env,
        )
        stdout = str(process.stdout or '').strip()
        stderr = str(process.stderr or '').strip()
        parsed: dict[str, Any] = {}
        for line in reversed([item for item in stdout.splitlines() if item.strip()]):
            try:
                candidate = json.loads(line)
            except Exception:
                continue
            if isinstance(candidate, dict):
                parsed = candidate
                break
        if process.returncode != 0 and not parsed:
            raise SpiderXHSGatewayError(stderr or 'Spider_XHS worker 执行失败')
        if parsed.get('success') is False:
            raise SpiderXHSGatewayError(str(parsed.get('message') or stderr or 'Spider_XHS 抓取失败'))
        return parsed

    @classmethod
    def _resolve_strategy(cls, search_strategy: str | None) -> str:
        value = str(search_strategy or settings.XHS_HOTSPOT_SEARCH_STRATEGY or 'hybrid').strip().lower()
        if value not in {'api', 'browser', 'hybrid'}:
            return 'hybrid'
        return value

    @classmethod
    def _extract_keyword_capability(cls, auth: dict[str, Any]) -> tuple[Optional[bool], dict[str, Any], dict[str, Any]]:
        probe = auth.get('probe') or {}
        validation = probe.get('validation') if isinstance(probe, dict) and isinstance(probe.get('validation'), dict) else {}
        capabilities = {}
        if isinstance(validation, dict) and isinstance(validation.get('capabilities'), dict):
            capabilities = validation.get('capabilities') or {}
        elif isinstance(probe, dict) and isinstance(probe.get('capabilities'), dict):
            capabilities = probe.get('capabilities') or {}
        keyword_search = capabilities.get('keyword_search') if isinstance(capabilities, dict) else None
        return keyword_search if isinstance(keyword_search, bool) else None, probe, validation

    @classmethod
    def _keyword_capability_error(cls, probe: dict[str, Any], validation: dict[str, Any]) -> SpiderXHSGatewayError:
        auth_state = str(validation.get('authState') or probe.get('authState') or 'unknown').strip() or 'unknown'
        reason = str(
            validation.get('searchNoteMsg')
            or probe.get('searchNoteMsg')
            or validation.get('message')
            or probe.get('message')
            or '当前登录态无搜索权限'
        ).strip()
        return SpiderXHSGatewayError(
            '当前 Cookie 只能抓推荐流，不能做关键词搜索。'
            f'原因：{reason}（auth={auth_state}）。'
            '请在 Chrome 里重新登录一个普通小红书账号，并确认不是 guest 访客态；'
            '如果浏览器页还提示 300012 / IP 风险，再换一条更干净的住宅网络后重试。'
        )

    @classmethod
    async def _harvest_with_worker(
        cls,
        *,
        auth: dict[str, Any],
        channels: list[str],
        keywords: list[str],
        channel_limit: int,
        keyword_limit: int,
        sort_type_choice: int,
        note_time: int,
        force_detail: bool,
    ) -> dict[str, Any]:
        worker_payload = {
            'action': 'harvest',
            'spider_root': auth['spider_root'],
            'cookie': auth['cookie'],
            'channels': channels,
            'keywords': keywords,
            'channel_limit': channel_limit,
            'keyword_limit': keyword_limit,
            'sort_type_choice': sort_type_choice,
            'note_time': note_time,
            'force_detail': force_detail,
        }
        result = await asyncio.to_thread(cls._run_worker_sync, worker_payload)
        result['auth'] = {
            'spider_root': auth['spider_root'],
            'cookie_source': auth['cookie_source'],
            'cookie_preview': auth['cookie_preview'],
            'probe': auth.get('probe') or {},
        }
        return result

    @classmethod
    async def harvest_hotspots(
        cls,
        *,
        channels: list[str],
        keywords: list[str],
        channel_limit: int,
        keyword_limit: int,
        sort_type_choice: int,
        note_time: int,
        force_detail: bool,
        search_strategy: str | None = None,
    ) -> dict[str, Any]:
        strategy = cls._resolve_strategy(search_strategy)
        auth: dict[str, Any] = {}
        auth_error: Optional[Exception] = None
        keyword_capability: Optional[bool] = None
        probe: dict[str, Any] = {}
        validation: dict[str, Any] = {}

        if channels or strategy in {'api', 'hybrid'}:
            try:
                auth = await cls.resolve_auth()
                keyword_capability, probe, validation = cls._extract_keyword_capability(auth)
            except Exception as exc:
                auth_error = exc

        if not keywords:
            if auth_error is not None:
                raise SpiderXHSGatewayError(str(auth_error))
            result = await cls._harvest_with_worker(
                auth=auth,
                channels=channels,
                keywords=[],
                channel_limit=channel_limit,
                keyword_limit=keyword_limit,
                sort_type_choice=sort_type_choice,
                note_time=note_time,
                force_detail=force_detail,
            )
            result['summary'] = {
                **(result.get('summary') or {}),
                'search_strategy_requested': strategy,
                'keyword_route': 'none',
                'channel_route': 'api',
            }
            return result

        notes: list[dict[str, Any]] = []
        errors: list[str] = []
        available_channels: list[dict[str, Any]] = []
        keyword_route = 'api'
        channel_route = 'api' if channels else 'none'
        browser_auth: dict[str, Any] = {}

        if channels:
            if auth_error is not None:
                errors.append(str(auth_error))
            else:
                try:
                    channel_result = await cls._harvest_with_worker(
                        auth=auth,
                        channels=channels,
                        keywords=[],
                        channel_limit=channel_limit,
                        keyword_limit=keyword_limit,
                        sort_type_choice=sort_type_choice,
                        note_time=note_time,
                        force_detail=force_detail,
                    )
                    notes.extend(channel_result.get('notes') or [])
                    errors.extend([str(item).strip() for item in (channel_result.get('errors') or []) if str(item).strip()])
                    available_channels = channel_result.get('available_channels') or []
                except Exception as exc:
                    errors.append(str(exc))

        should_use_browser = strategy == 'browser' or (strategy == 'hybrid' and (auth_error is not None or keyword_capability is False))
        if strategy == 'api' and auth_error is not None:
            raise SpiderXHSGatewayError(str(auth_error))
        if strategy == 'api' and keyword_capability is False:
            raise cls._keyword_capability_error(probe, validation)

        if should_use_browser:
            keyword_route = 'browser'
            try:
                browser_result = await XHSBrowserSearchService.harvest_keywords(
                    keywords=keywords,
                    keyword_limit=keyword_limit,
                    sort_type_choice=sort_type_choice,
                    note_time=note_time,
                    force_detail=force_detail,
                )
                notes.extend(browser_result.get('notes') or [])
                errors.extend([str(item).strip() for item in (browser_result.get('errors') or []) if str(item).strip()])
                browser_auth = browser_result.get('auth') or {}
            except Exception as exc:
                errors.append(str(exc))
        else:
            if auth_error is not None:
                raise SpiderXHSGatewayError(str(auth_error))
            try:
                keyword_result = await cls._harvest_with_worker(
                    auth=auth,
                    channels=[],
                    keywords=keywords,
                    channel_limit=channel_limit,
                    keyword_limit=keyword_limit,
                    sort_type_choice=sort_type_choice,
                    note_time=note_time,
                    force_detail=force_detail,
                )
                notes.extend(keyword_result.get('notes') or [])
                errors.extend([str(item).strip() for item in (keyword_result.get('errors') or []) if str(item).strip()])
                if not available_channels:
                    available_channels = keyword_result.get('available_channels') or []
            except Exception as exc:
                errors.append(str(exc))

        deduped_by_key: dict[str, dict[str, Any]] = {}
        for note in notes:
            key = str(note.get('source_note_id') or note.get('source_url') or '').strip()
            if not key:
                continue
            if key in deduped_by_key:
                merged = dict(deduped_by_key[key])
                merged.update({k: v for k, v in note.items() if v not in (None, '', [], {})})
                merged['engagement'] = {
                    **(deduped_by_key[key].get('engagement') or {}),
                    **(note.get('engagement') or {}),
                }
                merged['source_meta'] = {
                    **(deduped_by_key[key].get('source_meta') or {}),
                    **(note.get('source_meta') or {}),
                }
                merged['tags'] = list(
                    dict.fromkeys(
                        [
                            *[str(item).strip() for item in (deduped_by_key[key].get('tags') or []) if str(item).strip()],
                            *[str(item).strip() for item in (note.get('tags') or []) if str(item).strip()],
                        ]
                    )
                )
                merged['image_urls'] = list(
                    dict.fromkeys(
                        [
                            *[str(item).strip() for item in (deduped_by_key[key].get('image_urls') or []) if str(item).strip()],
                            *[str(item).strip() for item in (note.get('image_urls') or []) if str(item).strip()],
                        ]
                    )
                )
                deduped_by_key[key] = merged
            else:
                deduped_by_key[key] = note
        deduped_notes = list(deduped_by_key.values())
        if not deduped_notes and errors:
            raise SpiderXHSGatewayError('；'.join(errors[:2]))

        result = {
            'success': True,
            'notes': deduped_notes,
            'available_channels': available_channels,
            'errors': errors,
            'summary': {
                'channel_query_count': len(channels or []),
                'keyword_query_count': len(keywords or []),
                'raw_note_count': len(notes),
                'deduped_note_count': len(deduped_notes),
                'search_strategy_requested': strategy,
                'keyword_route': keyword_route,
                'channel_route': channel_route,
            },
        }
        result['auth'] = {
            'spider_root': auth.get('spider_root'),
            'cookie_source': auth.get('cookie_source'),
            'cookie_preview': auth.get('cookie_preview'),
            'probe': auth.get('probe') or {},
            'browser': browser_auth,
        }
        return result

    @classmethod
    async def hydrate_hotspot_details(cls, *, notes: list[dict[str, Any]]) -> dict[str, Any]:
        auth = await cls.resolve_auth()
        worker_payload = {
            'action': 'hydrate',
            'spider_root': auth['spider_root'],
            'cookie': auth['cookie'],
            'notes': notes,
        }
        result = await asyncio.to_thread(cls._run_worker_sync, worker_payload)
        result['auth'] = {
            'spider_root': auth['spider_root'],
            'cookie_source': auth['cookie_source'],
            'cookie_preview': auth['cookie_preview'],
            'probe': auth.get('probe') or {},
        }
        return result
