from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import requests

from app.services.xhs_hotspot_runtime_config import XHSHotspotRuntimeConfig

PROJECT_ROOT = Path(__file__).resolve().parents[3]
WORKER_SCRIPT = (PROJECT_ROOT / 'backend' / 'app' / 'services' / 'spider_xhs_worker.py').resolve()
COOKIE_PROBE_SCRIPT = (PROJECT_ROOT / 'xiaohongshu-creator-main' / 'api' / 'xhsCookieProbe.py').resolve()
LOCAL_LOGIN_PROFILES_DIR = (PROJECT_ROOT / 'backend' / 'tmp' / 'xhs-login-profiles').resolve()
LOCAL_BROWSER_PROFILE_COOKIE_FILE = (PROJECT_ROOT / 'backend' / 'tmp' / 'xhs-browser-profile' / 'Default' / 'Cookies').resolve()
AUTH_CACHE_TTL_SECONDS = 600
BLOGGER_PROFILE_CACHE_TTL_SECONDS = 900
TRANSPORT_ERROR_MARKERS = (
    'curl: (35)',
    'curl(35)',
    'tls connect',
    'invalid library',
    'connection reset',
    'connection was reset',
    'connection aborted',
    'recv failure',
    'ssleoferror',
    'ssl_error_syscall',
    'err_connection_closed',
    'err_proxy_connection_failed',
    'timed out',
    'connection timed out',
)


class SpiderXHSGatewayError(RuntimeError):
    pass


class SpiderXHSGateway:
    _auth_cache: dict[str, Any] = {}
    _local_cookie_cache: dict[str, Any] = {}
    _blogger_profile_cache: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _mask_cookie(value: str) -> str:
        text = str(value or '').strip()
        if len(text) <= 24:
            return f'{text[:4]}...{text[-4:]}' if text else ''
        return f'{text[:14]} ... {text[-10:]}'

    @staticmethod
    def _cookie_domain_priority(domain: str, api_base_url: str) -> int:
        normalized = str(domain or '').lstrip('.').lower()
        prefer_rednote = 'rednote.com' in str(api_base_url or '').lower()
        if prefer_rednote:
            if normalized == 'webapi.rednote.com':
                return 0
            if normalized == 'www.rednote.com':
                return 1
            if normalized.endswith('rednote.com'):
                return 2
            if normalized == 'edith.xiaohongshu.com':
                return 3
            if normalized == 'www.xiaohongshu.com':
                return 4
            if normalized.endswith('xiaohongshu.com'):
                return 5
            return 9
        if normalized == 'edith.xiaohongshu.com':
            return 0
        if normalized == 'www.xiaohongshu.com':
            return 1
        if normalized.endswith('xiaohongshu.com'):
            return 2
        if normalized.endswith('rednote.com'):
            return 3
        return 9

    @classmethod
    def _read_cookie_from_chrome_cookie_file(cls, cookie_file: Path, api_base_url: str) -> tuple[str, list[str]]:
        if not cookie_file.exists():
            return '', []
        cache_key = f'{cookie_file}:{cookie_file.stat().st_mtime_ns}:{api_base_url}'
        cached = cls._local_cookie_cache.get(cache_key)
        if isinstance(cached, tuple):
            return cached
        try:
            import browser_cookie3
        except Exception:
            return '', []
        try:
            jar = browser_cookie3.chrome(cookie_file=str(cookie_file))
        except Exception:
            return '', []

        ranked: dict[str, dict[str, Any]] = {}
        for cookie in jar:
            domain = str(getattr(cookie, 'domain', '') or '')
            if 'rednote.com' not in domain and 'xiaohongshu.com' not in domain:
                continue
            name = str(getattr(cookie, 'name', '') or '').strip()
            value = str(getattr(cookie, 'value', '') or '').strip()
            if not name or not value:
                continue
            record = {
                'name': name,
                'value': value,
                'priority': cls._cookie_domain_priority(domain, api_base_url),
            }
            existing = ranked.get(name)
            if existing is None or int(record['priority']) < int(existing.get('priority') or 99):
                ranked[name] = record

        ordered = sorted(ranked.values(), key=lambda item: (int(item.get('priority') or 99), str(item.get('name') or '')))
        cookie = '; '.join(f"{item['name']}={item['value']}" for item in ordered)
        names = sorted({str(item.get('name') or '') for item in ordered if item.get('name')})
        result = (cookie, names)
        if cookie:
            cls._local_cookie_cache = {cache_key: result}
        return result

    @classmethod
    def _discover_local_profile_accounts(cls, settings: Any) -> list[dict[str, Any]]:
        api_base_url = str(settings.XHS_HOTSPOT_API_BASE_URL or '').strip()
        proxy_url = str(settings.XHS_HOTSPOT_PROXY_URL or '').strip()
        candidates: list[tuple[str, str, Path]] = []
        if LOCAL_LOGIN_PROFILES_DIR.exists():
            for profile_dir in sorted(LOCAL_LOGIN_PROFILES_DIR.glob('account-*')):
                cookie_file = profile_dir / 'Default' / 'Cookies'
                if profile_dir.is_dir() and cookie_file.exists():
                    number = profile_dir.name.rsplit('-', 1)[-1]
                    candidates.append((f'local-{profile_dir.name}', f'扫码账号 {number}', cookie_file))
        if LOCAL_BROWSER_PROFILE_COOKIE_FILE.exists():
            candidates.append(('local-browser', '专用浏览器登录态', LOCAL_BROWSER_PROFILE_COOKIE_FILE))

        accounts: list[dict[str, Any]] = []
        seen_fingerprints: set[str] = set()
        for key, name, cookie_file in candidates:
            cookie, cookie_names = cls._read_cookie_from_chrome_cookie_file(cookie_file, api_base_url)
            if not cookie:
                continue
            fingerprint = hashlib.sha1(cookie.encode('utf-8', errors='ignore')).hexdigest()
            if fingerprint in seen_fingerprints:
                continue
            seen_fingerprints.add(fingerprint)
            accounts.append({
                'key': key,
                'name': name,
                'cookie': cookie,
                'cookie_name_count': len(cookie_names),
                'api_base_url': api_base_url,
                'proxy_url': proxy_url,
                'chrome_profile': '',
                'local_cookie_file': str(cookie_file),
            })
        return accounts

    @classmethod
    def _configured_account_configs(cls) -> list[dict[str, Any]]:
        settings = XHSHotspotRuntimeConfig.effective_settings()
        global_proxy_url = str(settings.XHS_HOTSPOT_PROXY_URL or '').strip()
        raw = str(getattr(settings, 'XHS_HOTSPOT_ACCOUNTS_JSON', '') or '').strip()
        accounts: list[dict[str, Any]] = []
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = []
            if isinstance(parsed, dict):
                parsed = parsed.get('accounts') or []
            if isinstance(parsed, list):
                for index, item in enumerate(parsed, start=1):
                    if not isinstance(item, dict):
                        continue
                    key = str(item.get('key') or item.get('id') or item.get('name') or f'account-{index}').strip()
                    cookie = str(item.get('cookie') or '').strip()
                    if not key or not cookie:
                        continue
                    accounts.append({
                        'key': key,
                        'name': str(item.get('name') or key).strip() or key,
                        'cookie': cookie,
                        'api_base_url': str(item.get('api_base_url') or item.get('apiBaseUrl') or settings.XHS_HOTSPOT_API_BASE_URL or '').strip(),
                        'proxy_url': global_proxy_url or str(item.get('proxy_url') or item.get('proxyUrl') or '').strip(),
                        'chrome_profile': str(item.get('chrome_profile') or item.get('chromeProfile') or settings.XHS_HOTSPOT_CHROME_PROFILE or '').strip(),
                    })
        if not accounts:
            default_cookie = str(settings.XHS_HOTSPOT_COOKIE or '').strip()
            if default_cookie:
                accounts.append({
                    'key': 'default',
                    'name': '默认账号',
                    'cookie': default_cookie,
                    'api_base_url': str(settings.XHS_HOTSPOT_API_BASE_URL or '').strip(),
                    'proxy_url': str(settings.XHS_HOTSPOT_PROXY_URL or '').strip(),
                    'chrome_profile': str(settings.XHS_HOTSPOT_CHROME_PROFILE or '').strip(),
                })
        local_accounts = cls._discover_local_profile_accounts(settings)
        seen_keys = {str(item.get('key') or '').strip() for item in accounts if str(item.get('key') or '').strip()}
        seen_fingerprints = {
            hashlib.sha1(str(item.get('cookie') or '').strip().encode('utf-8', errors='ignore')).hexdigest()
            for item in accounts
            if str(item.get('cookie') or '').strip()
        }
        for account in local_accounts:
            key = str(account.get('key') or '').strip()
            cookie = str(account.get('cookie') or '').strip()
            fingerprint = hashlib.sha1(cookie.encode('utf-8', errors='ignore')).hexdigest() if cookie else ''
            if key in seen_keys or (fingerprint and fingerprint in seen_fingerprints):
                continue
            accounts.append(account)
            if key:
                seen_keys.add(key)
            if fingerprint:
                seen_fingerprints.add(fingerprint)
        if not accounts and settings.XHS_HOTSPOT_AUTO_PROBE_COOKIE:
            accounts.append({
                'key': 'auto',
                'name': '当前浏览器登录态',
                'cookie': 'auto-probe',
                'api_base_url': str(settings.XHS_HOTSPOT_API_BASE_URL or '').strip(),
                'proxy_url': str(settings.XHS_HOTSPOT_PROXY_URL or '').strip(),
                'chrome_profile': str(settings.XHS_HOTSPOT_CHROME_PROFILE or '').strip(),
            })
        return accounts

    @staticmethod
    def _resolve_chrome_app() -> str:
        candidates: list[str] = []
        if sys.platform == 'darwin':
            candidates.extend(
                [
                    '/Applications/Google Chrome.app',
                    str(Path.home() / 'Applications/Google Chrome.app'),
                ]
            )
        candidates.extend(
            [
                shutil.which('google-chrome') or '',
                shutil.which('google-chrome-stable') or '',
                shutil.which('chromium') or '',
                shutil.which('chromium-browser') or '',
            ]
        )
        for candidate in candidates:
            text = str(candidate or '').strip()
            if text and Path(text).exists():
                return text
        raise SpiderXHSGatewayError('未找到 Google Chrome 或 Chromium，无法打开扫码登录窗口')

    @staticmethod
    def _chrome_proxy_arg(proxy_url: str) -> tuple[str, bool, str]:
        text = str(proxy_url or '').strip()
        if not text:
            return '', False, ''
        parsed = urlparse(text if '://' in text else f'http://{text}')
        if not parsed.scheme or not parsed.hostname:
            return '', False, ''
        if parsed.username or parsed.password:
            return 'http://127.0.0.1:17890', True, text
        scheme = 'socks5' if parsed.scheme == 'socks5h' else parsed.scheme
        return f'{scheme}://{parsed.hostname}:{parsed.port}' if parsed.port else f'{scheme}://{parsed.hostname}', False, text

    @classmethod
    def _ensure_browser_proxy_bridge(cls, upstream_proxy_url: str, *, local_port: int = 17890) -> dict[str, Any]:
        script = PROJECT_ROOT / 'start-rednote-proxy-bridge.sh'
        if not script.exists():
            raise SpiderXHSGatewayError(f'未找到代理桥脚本: {script}')
        env = os.environ.copy()
        env['LOCAL_PORT'] = str(local_port)
        env['XHS_BROWSER_UPSTREAM_PROXY'] = upstream_proxy_url
        env.setdefault('UPSTREAM_CONNECT_CONCURRENCY', '8')
        process = subprocess.run(
            [str(script)],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(PROJECT_ROOT),
            env=env,
        )
        if process.returncode != 0:
            raise SpiderXHSGatewayError((process.stderr or process.stdout or '代理桥启动失败').strip())
        local_proxy_url = f'http://127.0.0.1:{local_port}'
        try:
            probe = requests.get(
                'https://api.ipify.org?format=json',
                timeout=(5, 15),
                proxies={'http': local_proxy_url, 'https': local_proxy_url},
                headers={'User-Agent': 'Mozilla/5.0'},
            )
            probe.raise_for_status()
        except Exception as exc:
            raise SpiderXHSGatewayError(f'浏览器代理桥已启动，但上游代理不可用：{exc}') from exc
        return {
            'local_proxy_url': local_proxy_url,
            'log_file': str(PROJECT_ROOT / 'run-logs' / f'rednote-proxy-bridge-{local_port}.log'),
            'message': (process.stdout or '').strip(),
        }

    @classmethod
    def open_login_browser(cls, *, account_index: int | None = None, target_url: str | None = None) -> dict[str, Any]:
        settings = XHSHotspotRuntimeConfig.effective_settings()
        existing_numbers: list[int] = []
        if LOCAL_LOGIN_PROFILES_DIR.exists():
            for profile_dir in LOCAL_LOGIN_PROFILES_DIR.glob('account-*'):
                try:
                    existing_numbers.append(int(profile_dir.name.rsplit('-', 1)[-1]))
                except Exception:
                    continue
        if account_index is None or account_index <= 0:
            account_index = (max(existing_numbers) + 1) if existing_numbers else 1
        account_index = max(1, min(int(account_index), 50))
        profile_dir = LOCAL_LOGIN_PROFILES_DIR / f'account-{account_index}'
        profile_dir.mkdir(parents=True, exist_ok=True)

        proxy_url = str(settings.XHS_BROWSER_PROXY_URL or settings.XHS_HOTSPOT_PROXY_URL or '').strip()
        chrome_proxy, bridge_required, upstream_proxy = cls._chrome_proxy_arg(proxy_url)
        bridge: dict[str, Any] = {}
        if bridge_required:
            bridge = cls._ensure_browser_proxy_bridge(upstream_proxy)
            chrome_proxy = bridge['local_proxy_url']

        url = str(target_url or settings.XHS_BROWSER_BASE_URL or 'https://www.rednote.com').strip() or 'https://www.rednote.com'
        if not url.startswith(('http://', 'https://')):
            url = 'https://www.rednote.com'

        chrome_app = cls._resolve_chrome_app()
        args = [
            '--user-data-dir=' + str(profile_dir),
            '--no-first-run',
            '--disable-background-networking',
            '--disable-component-update',
            '--disable-sync',
            '--disable-features=OptimizationHints,OptimizationGuideModelDownloading,OptimizationGuideOnDeviceModel',
            '--disable-blink-features=AutomationControlled',
        ]
        if chrome_proxy:
            args.append('--proxy-server=' + chrome_proxy)
        args.append(url)

        if sys.platform == 'darwin' and chrome_app.endswith('.app'):
            subprocess.Popen(['open', '-na', chrome_app, '--args', *args], cwd=str(PROJECT_ROOT))
        else:
            subprocess.Popen([chrome_app, *args], cwd=str(PROJECT_ROOT))

        return {
            'success': True,
            'account_key': f'local-account-{account_index}',
            'account_name': f'扫码账号 {account_index}',
            'profile_dir': str(profile_dir),
            'target_url': url,
            'proxy_configured': bool(chrome_proxy),
            'chrome_proxy_url': chrome_proxy,
            'bridge_started': bool(bridge_required),
            'bridge': bridge,
        }

    @classmethod
    def configured_accounts(cls) -> list[dict[str, Any]]:
        return [
            {
                'key': item['key'],
                'name': item['name'],
                'cookie_preview': '自动探测' if item.get('cookie') == 'auto-probe' else cls._mask_cookie(item.get('cookie') or ''),
                'api_base_url': item.get('api_base_url') or 'https://edith.xiaohongshu.com',
                'proxy_configured': bool(item.get('proxy_url')),
                'cookie_name_count': item.get('cookie_name_count'),
            }
            for item in cls._configured_account_configs()
        ]

    @classmethod
    def _selected_account_configs(cls, account_keys: list[str] | None = None) -> list[dict[str, Any]]:
        accounts = cls._configured_account_configs()
        if not accounts:
            return []
        clean_keys = []
        for raw in account_keys or []:
            key = str(raw or '').strip()
            if key and key not in clean_keys:
                clean_keys.append(key)
        if not clean_keys:
            return accounts[:1]
        if any(key.lower() == 'all' for key in clean_keys):
            return accounts
        by_key = {str(item.get('key')): item for item in accounts}
        selected = [by_key[key] for key in clean_keys if key in by_key]
        return selected or accounts[:1]

    @classmethod
    def resolve_spider_root(cls) -> Path:
        settings = XHSHotspotRuntimeConfig.effective_settings()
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
    def _run_cookie_probe_sync(
        cls,
        spider_root: Path,
        *,
        api_base_url: str | None = None,
        proxy_url: str | None = None,
        chrome_profile: str | None = None,
    ) -> dict[str, Any]:
        settings = XHSHotspotRuntimeConfig.effective_settings()
        if not COOKIE_PROBE_SCRIPT.exists():
            return {'success': False, 'message': f'未找到 Cookie 探测脚本: {COOKIE_PROBE_SCRIPT}'}
        payload = {
            'chromeProfileName': str(chrome_profile or settings.XHS_HOTSPOT_CHROME_PROFILE or '').strip(),
            'spiderRoot': str(spider_root),
            'apiBaseUrl': str(api_base_url or settings.XHS_HOTSPOT_API_BASE_URL or '').strip(),
            'proxyUrl': str(proxy_url or settings.XHS_HOTSPOT_PROXY_URL or '').strip(),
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
    async def resolve_auth(cls, account: dict[str, Any] | None = None) -> dict[str, Any]:
        settings = XHSHotspotRuntimeConfig.effective_settings()
        spider_root = cls.resolve_spider_root()
        account = account or {}
        account_key = str(account.get('key') or '').strip()
        account_name = str(account.get('name') or account_key or '').strip()
        configured_cookie = str(account.get('cookie') or '').strip()
        api_base_url = str(account.get('api_base_url') or settings.XHS_HOTSPOT_API_BASE_URL or '').strip()
        proxy_url = str(account.get('proxy_url') or settings.XHS_HOTSPOT_PROXY_URL or '').strip()
        chrome_profile = str(account.get('chrome_profile') or settings.XHS_HOTSPOT_CHROME_PROFILE or '').strip()
        cache_key = '|'.join(
            [
                str(spider_root),
                account_key or 'default',
                api_base_url,
                proxy_url,
                chrome_profile,
            ]
        )
        force_auto_probe = configured_cookie == 'auto-probe'
        cookie = configured_cookie if not force_auto_probe else ''
        cookie_source = ''
        probe_meta: dict[str, Any] = {}
        if cookie:
            cookie_source = 'account' if account_key else 'settings'
        elif not force_auto_probe:
            cookie = cls._read_cookie_from_spider_env(spider_root)
            if cookie:
                cookie_source = 'spider_env'
        if not cookie and settings.XHS_HOTSPOT_AUTO_PROBE_COOKIE:
            cached = cls._auth_cache.get(cache_key) or {}
            if cached and time.time() - float(cached.get('cached_at') or 0) < AUTH_CACHE_TTL_SECONDS:
                return dict(cached.get('auth') or {})
            probe_meta = await asyncio.to_thread(
                cls._run_cookie_probe_sync,
                spider_root,
                api_base_url=api_base_url,
                proxy_url=proxy_url,
                chrome_profile=chrome_profile,
            )
            if probe_meta.get('success') and probe_meta.get('cookie'):
                cookie = str(probe_meta.get('cookie') or '').strip()
                cookie_source = 'chrome_probe'
        if not cookie:
            message = str(probe_meta.get('message') or '未找到可用 Cookie').strip()
            raise SpiderXHSGatewayError(
                f'{message}。请先通过你提供的 jshook / Spider_XHS 登录链路拿到 Cookie，或在环境变量 XHS_HOTSPOT_COOKIE 中显式配置。'
            )
        auth = {
            'spider_root': str(spider_root),
            'cookie': cookie,
            'cookie_source': cookie_source or 'unknown',
            'cookie_preview': cls._mask_cookie(cookie),
            'probe': {k: v for k, v in probe_meta.items() if k != 'cookie'},
            'api_base_url': api_base_url or 'https://edith.xiaohongshu.com',
            'proxy_url': proxy_url,
            'account_key': account_key or ('auto' if cookie_source == 'chrome_probe' else 'default'),
            'account_name': account_name or ('当前浏览器登录态' if cookie_source == 'chrome_probe' else '默认账号'),
        }
        if cookie_source == 'chrome_probe':
            cls._auth_cache[cache_key] = {'auth': dict(auth), 'cached_at': time.time()}
        return auth

    @classmethod
    def _run_worker_sync(cls, payload: dict[str, Any]) -> dict[str, Any]:
        settings = XHSHotspotRuntimeConfig.effective_settings()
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
        settings = XHSHotspotRuntimeConfig.effective_settings()
        value = str(search_strategy or settings.XHS_HOTSPOT_SEARCH_STRATEGY or 'api').strip().lower()
        if value != 'api':
            return 'api'
        return 'api'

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
    def _is_transport_error(cls, value: Any) -> bool:
        text = str(value or '').strip().lower()
        return bool(text and any(marker in text for marker in TRANSPORT_ERROR_MARKERS))

    @classmethod
    def _friendly_transport_error(cls, value: Any) -> str:
        raw = str(value or '').strip()
        if not cls._is_transport_error(raw):
            return raw
        return (
            '当前采集代理无法稳定连接 Rednote 搜索接口（webapi.rednote.com）。'
            'IP 出口能通不等于爆款采集可用；请在后台采集设置里换一条能同时打开 '
            'www.rednote.com 和 webapi.rednote.com 的国外代理后重试。'
            f'原始错误：{raw[:220]}'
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
            'api_base_url': auth.get('api_base_url'),
            'proxy_url': auth.get('proxy_url'),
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
            'api_base_url': auth.get('api_base_url'),
            'proxy_configured': bool(auth.get('proxy_url')),
            'probe': auth.get('probe') or {},
            'account_key': auth.get('account_key'),
            'account_name': auth.get('account_name'),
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
        account_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        strategy = cls._resolve_strategy(search_strategy)
        selected_accounts = cls._selected_account_configs(account_keys)
        if len(selected_accounts) > 1:
            return await cls.harvest_hotspots_multi_account(
                channels=channels,
                keywords=keywords,
                channel_limit=channel_limit,
                keyword_limit=keyword_limit,
                sort_type_choice=sort_type_choice,
                note_time=note_time,
                force_detail=force_detail,
                search_strategy=search_strategy,
                account_keys=account_keys,
            )
        auth: dict[str, Any] = {}
        auth_error: Optional[Exception] = None
        keyword_capability: Optional[bool] = None
        probe: dict[str, Any] = {}
        validation: dict[str, Any] = {}

        if channels or strategy == 'api':
            try:
                auth = await cls.resolve_auth(selected_accounts[0] if selected_accounts else None)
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

        if strategy == 'api' and auth_error is not None:
            raise SpiderXHSGatewayError(str(auth_error))
        if strategy == 'api' and keyword_capability is False:
            raise cls._keyword_capability_error(probe, validation)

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
            keyword_errors = [str(item).strip() for item in (keyword_result.get('errors') or []) if str(item).strip()]
            errors.extend(keyword_errors)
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
                existing_url = str(deduped_by_key[key].get('source_url') or '').strip()
                incoming_url = str(note.get('source_url') or '').strip()
                if existing_url and (not incoming_url or 'xsec_token=' in existing_url or 'xsec_token=' not in incoming_url):
                    merged['source_url'] = existing_url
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
            raise SpiderXHSGatewayError(cls._friendly_transport_error('；'.join(errors[:2])))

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
            'api_base_url': auth.get('api_base_url'),
            'proxy_configured': bool(auth.get('proxy_url')),
            'probe': auth.get('probe') or {},
            'browser': browser_auth,
            'account_key': auth.get('account_key'),
            'account_name': auth.get('account_name'),
        }
        return result

    @classmethod
    def _merge_duplicate_note(cls, existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
        merged = dict(existing)
        merged.update({k: v for k, v in incoming.items() if v not in (None, '', [], {})})
        existing_url = str(existing.get('source_url') or '').strip()
        incoming_url = str(incoming.get('source_url') or '').strip()
        if existing_url and (not incoming_url or 'xsec_token=' in existing_url or 'xsec_token=' not in incoming_url):
            merged['source_url'] = existing_url
        merged['engagement'] = {
            **(existing.get('engagement') or {}),
            **(incoming.get('engagement') or {}),
        }
        existing_meta = existing.get('source_meta') if isinstance(existing.get('source_meta'), dict) else {}
        incoming_meta = incoming.get('source_meta') if isinstance(incoming.get('source_meta'), dict) else {}
        account_sources = []
        for item in [*(existing_meta.get('account_sources') or []), *(incoming_meta.get('account_sources') or [])]:
            if isinstance(item, dict) and item.get('key') and not any(existing_item.get('key') == item.get('key') for existing_item in account_sources):
                account_sources.append(item)
        labels = list(
            dict.fromkeys(
                [
                    *[str(item).strip() for item in (existing_meta.get('labels') or []) if str(item).strip()],
                    *[str(item).strip() for item in (incoming_meta.get('labels') or []) if str(item).strip()],
                    str(incoming.get('source_label') or '').strip(),
                ]
            )
        )
        merged['source_meta'] = {
            **existing_meta,
            **incoming_meta,
            'labels': labels,
            'account_sources': account_sources,
        }
        if not existing.get('body_text') and incoming.get('body_text'):
            merged['body_text'] = incoming.get('body_text')
        if not existing.get('comment_preview') and incoming.get('comment_preview'):
            merged['comment_preview'] = incoming.get('comment_preview')
        merged['tags'] = list(
            dict.fromkeys(
                [
                    *[str(item).strip() for item in (existing.get('tags') or []) if str(item).strip()],
                    *[str(item).strip() for item in (incoming.get('tags') or []) if str(item).strip()],
                ]
            )
        )
        merged['image_urls'] = list(
            dict.fromkeys(
                [
                    *[str(item).strip() for item in (existing.get('image_urls') or []) if str(item).strip()],
                    *[str(item).strip() for item in (incoming.get('image_urls') or []) if str(item).strip()],
                ]
            )
        )
        if not merged.get('cover_image_url') and merged.get('image_urls'):
            merged['cover_image_url'] = merged['image_urls'][0]
        return merged

    @classmethod
    async def harvest_hotspots_multi_account(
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
        account_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        strategy = cls._resolve_strategy(search_strategy)
        accounts = cls._selected_account_configs(account_keys)
        notes: list[dict[str, Any]] = []
        errors: list[str] = []
        auth_items: list[dict[str, Any]] = []
        available_channels: list[dict[str, Any]] = []
        for account in accounts:
            account_key = str(account.get('key') or '').strip()
            account_name = str(account.get('name') or account_key or '采集账号').strip()
            try:
                auth = await cls.resolve_auth(account)
                keyword_capability, probe, validation = cls._extract_keyword_capability(auth)
                if strategy == 'api' and keyword_capability is False:
                    raise cls._keyword_capability_error(probe, validation)
                result = await cls._harvest_with_worker(
                    auth=auth,
                    channels=channels,
                    keywords=keywords,
                    channel_limit=channel_limit,
                    keyword_limit=keyword_limit,
                    sort_type_choice=sort_type_choice,
                    note_time=note_time,
                    force_detail=force_detail,
                )
                for note in result.get('notes') or []:
                    if not isinstance(note, dict):
                        continue
                    source_meta = note.get('source_meta') if isinstance(note.get('source_meta'), dict) else {}
                    note['source_meta'] = {
                        **source_meta,
                        'account_key': account_key,
                        'account_name': account_name,
                        'account_sources': [
                            {
                                'key': account_key,
                                'name': account_name,
                            }
                        ],
                    }
                    notes.append(note)
                errors.extend(
                    f'{account_name}: {str(item).strip()}'
                    for item in (result.get('errors') or [])
                    if str(item).strip()
                )
                if not available_channels:
                    available_channels = result.get('available_channels') or []
                auth_items.append({
                    **(result.get('auth') or {}),
                    'account_key': account_key,
                    'account_name': account_name,
                })
            except Exception as exc:
                errors.append(f'{account_name}: {cls._friendly_transport_error(exc)}')

        deduped_by_key: dict[str, dict[str, Any]] = {}
        for note in notes:
            key = str(note.get('source_note_id') or note.get('source_url') or '').strip()
            if not key:
                continue
            deduped_by_key[key] = cls._merge_duplicate_note(deduped_by_key[key], note) if key in deduped_by_key else note
        deduped_notes = list(deduped_by_key.values())
        if not deduped_notes and errors:
            raise SpiderXHSGatewayError(cls._friendly_transport_error('；'.join(errors[:3])))

        return {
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
                'keyword_route': 'api',
                'channel_route': 'api' if channels else 'none',
                'account_count': len(accounts),
                'account_keys': [str(item.get('key') or '').strip() for item in accounts if str(item.get('key') or '').strip()],
            },
            'auth': {
                'accounts': auth_items,
                'account_count': len(auth_items),
                'proxy_configured': any(bool(item.get('proxy_configured')) for item in auth_items),
            },
        }

    @classmethod
    async def hydrate_hotspot_details(cls, *, notes: list[dict[str, Any]]) -> dict[str, Any]:
        selected_accounts = cls._selected_account_configs()
        auth = await cls.resolve_auth(selected_accounts[0] if selected_accounts else None)
        worker_payload = {
            'action': 'hydrate',
            'spider_root': auth['spider_root'],
            'cookie': auth['cookie'],
            'api_base_url': auth.get('api_base_url'),
            'proxy_url': auth.get('proxy_url'),
            'notes': notes,
        }
        result = await asyncio.to_thread(cls._run_worker_sync, worker_payload)
        result['auth'] = {
            'spider_root': auth['spider_root'],
            'cookie_source': auth['cookie_source'],
            'cookie_preview': auth['cookie_preview'],
            'api_base_url': auth.get('api_base_url'),
            'proxy_configured': bool(auth.get('proxy_url')),
            'probe': auth.get('probe') or {},
            'account_key': auth.get('account_key'),
            'account_name': auth.get('account_name'),
        }
        return result

    @classmethod
    async def resolve_blogger_profiles(cls, *, bloggers: list[dict[str, Any]]) -> dict[str, Any]:
        unique: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in bloggers or []:
            if not isinstance(raw, dict):
                continue
            user_id = str(raw.get('user_id') or raw.get('author_id') or '').strip()
            nickname = str(raw.get('nickname') or raw.get('author_name') or '').strip()
            if not user_id and not nickname:
                continue
            identity = f'user:{user_id.casefold()}' if user_id else f'name:{nickname.casefold()}'
            if identity in seen:
                existing = next(
                    (
                        item for item in unique
                        if str(item.get('user_id') or '').casefold() == user_id.casefold()
                        and user_id
                    ),
                    None,
                )
                if existing is not None:
                    source_note_ids = list(dict.fromkeys([
                        *[str(value).strip() for value in (existing.get('source_note_ids') or []) if str(value).strip()],
                        *[str(value).strip() for value in (raw.get('source_note_ids') or []) if str(value).strip()],
                    ]))
                    existing['source_note_ids'] = source_note_ids
                    existing['source_note_count'] = max(
                        int(existing.get('source_note_count') or 0),
                        int(raw.get('source_note_count') or 0),
                        len(source_note_ids),
                    )
                continue
            seen.add(identity)
            item = dict(raw)
            item['user_id'] = user_id
            item['nickname'] = nickname
            unique.append(item)

        now = time.time()

        def combine_profile(requested: dict[str, Any], resolved: dict[str, Any]) -> dict[str, Any]:
            source_note_ids = list(dict.fromkeys([
                *[str(value).strip() for value in (requested.get('source_note_ids') or []) if str(value).strip()],
                *[str(value).strip() for value in (resolved.get('source_note_ids') or []) if str(value).strip()],
            ]))
            return {
                **requested,
                **resolved,
                'source_note_ids': source_note_ids,
                'source_note_count': max(
                    int(requested.get('source_note_count') or 0),
                    int(resolved.get('source_note_count') or 0),
                    len(source_note_ids),
                ),
            }

        profiles_by_user_id: dict[str, dict[str, Any]] = {}
        misses: list[dict[str, Any]] = []
        passthrough: list[dict[str, Any]] = []
        for item in unique:
            user_id = str(item.get('user_id') or '').strip()
            if not user_id:
                passthrough.append({
                    **item,
                    'resolve_status': 'skipped',
                    'resolve_error': '缺少作者 ID，未请求主页资料',
                })
                continue
            cache_key = user_id.casefold()
            cached = cls._blogger_profile_cache.get(cache_key) or {}
            if cached and now - float(cached.get('cached_at') or 0) < BLOGGER_PROFILE_CACHE_TTL_SECONDS:
                profiles_by_user_id[cache_key] = {
                    **combine_profile(item, dict(cached.get('profile') or {})),
                    'resolve_status': 'cached',
                    'resolve_error': '',
                }
            else:
                misses.append(item)

        worker_error = ''
        if misses:
            try:
                selected_accounts = cls._selected_account_configs()
                auth = await cls.resolve_auth(selected_accounts[0] if selected_accounts else None)
                worker_payload = {
                    'action': 'resolve_bloggers',
                    'spider_root': auth['spider_root'],
                    'cookie': auth['cookie'],
                    'api_base_url': auth.get('api_base_url'),
                    'proxy_url': auth.get('proxy_url'),
                    'bloggers': misses,
                }
                result = await asyncio.to_thread(cls._run_worker_sync, worker_payload)
                for profile in result.get('profiles') or []:
                    if not isinstance(profile, dict):
                        continue
                    user_id = str(profile.get('user_id') or '').strip()
                    if not user_id:
                        continue
                    cache_key = user_id.casefold()
                    profiles_by_user_id[cache_key] = dict(profile)
                    if profile.get('resolve_status') == 'resolved':
                        cls._blogger_profile_cache[cache_key] = {
                            'profile': {
                                key: profile.get(key)
                                for key in ('user_id', 'nickname', 'red_id', 'avatar_url')
                                if profile.get(key) not in (None, '')
                            },
                            'cached_at': now,
                        }
            except Exception as exc:
                worker_error = cls._friendly_transport_error(exc)

        profiles: list[dict[str, Any]] = []
        for item in unique:
            user_id = str(item.get('user_id') or '').strip()
            if not user_id:
                match = next(
                    (profile for profile in passthrough if str(profile.get('nickname') or '').casefold() == str(item.get('nickname') or '').casefold()),
                    None,
                )
                if match:
                    profiles.append(match)
                continue
            profile = profiles_by_user_id.get(user_id.casefold())
            if profile is None:
                profile = {
                    **item,
                    'resolve_status': 'failed',
                    'resolve_error': worker_error or '博主资料接口未返回该作者',
                }
            profiles.append(profile)
        return {
            'success': True,
            'profiles': profiles,
            'summary': {
                'requested_count': len(bloggers or []),
                'unique_count': len(unique),
                'network_requested_count': len(misses),
                'resolved_count': sum(1 for item in profiles if item.get('resolve_status') in {'resolved', 'cached'}),
                'failed_count': sum(1 for item in profiles if item.get('resolve_status') == 'failed'),
                'skipped_count': sum(1 for item in profiles if item.get('resolve_status') == 'skipped'),
            },
        }
