from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, Optional, Union

from app.config import get_settings
from app.services.sms_provider import normalize_xhs_sms_country, resolve_sms_api_key, resolve_sms_provider
from app.services.xhs_registration_observability import STEP_EVENT_PREFIX, get_registration_flow_steps

ROOT_DIR = Path(__file__).resolve().parents[3]
RESULT_PREFIX = 'RESULT_JSON:'
OPTIMIZED_SCRIPT_PATH = ROOT_DIR / 'xiaohongshu_register_optimized.py'
DEFAULT_LOCAL_CAPTCHA_AI_URL = 'http://127.0.0.1:18081/solve'
COUNTRY_CODE_MAP = {
    '+1': 'unitedstates',
    '+61': 'australia',
    '+31': 'netherlands',
    '+44': 'england',
    '+351': 'portugal',
    '+212': 'morocco',
    '+33': 'france',
}
EventCallback = Optional[Callable[[Dict[str, Any]], Union[Awaitable[None], None]]]


def default_jshook_command() -> str:
    candidate = ROOT_DIR / 'jshook.py'
    if not candidate.exists():
        return ''
    return f'{sys.executable} {candidate}'


def _is_truthy(value: Any) -> bool:
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on', 'ai', 'openai', 'hybrid'}



def normalize_device(device: Any) -> Dict[str, Any]:
    if isinstance(device, dict):
        return dict(device)
    return {
        'id': getattr(device, 'id', None),
        'device_id': getattr(device, 'device_id', None),
        'device_name': getattr(device, 'device_name', None),
        'ip_address': getattr(device, 'ip_address', None),
        'port': getattr(device, 'port', None),
        'adb_port': getattr(device, 'adb_port', None),
        'api_version': getattr(device, 'api_version', None),
        'v3_bridged_mode': getattr(device, 'v3_bridged_mode', None),
    }


async def _emit_event(callback: EventCallback, event: Dict[str, Any]) -> None:
    if callback is None:
        return
    result = callback(event)
    if inspect.isawaitable(result):
        await result



def resolve_sms_country(config: Dict[str, Any]) -> str:
    provider = resolve_sms_provider(config.get('sms_platform') or config.get('sms_provider'))
    if config.get('sms_country'):
        return normalize_xhs_sms_country(config.get('sms_country'), provider)
    if config.get('country_code'):
        return COUNTRY_CODE_MAP.get(str(config.get('country_code')), normalize_xhs_sms_country(None, provider))
    return normalize_xhs_sms_country(config.get('country') or None, provider)


def _split_config_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = value
    else:
        raw_items = str(value or '').split(',')
    items: list[str] = []
    for raw in raw_items:
        text = str(raw or '').strip()
        if text and text not in items:
            items.append(text)
    return items


def resolve_grizzly_country_candidates(config: Dict[str, Any], settings: Any) -> list[str]:
    candidates = _split_config_list(
        config.get('grizzly_sms_country_candidates')
        or config.get('grizzlysms_country_candidates')
        or config.get('sms_country_candidates')
    )
    normalized: list[str] = []
    for item in candidates:
        country = normalize_xhs_sms_country(item, 'grizzly_sms')
        if country not in normalized:
            normalized.append(country)
    return normalized



def _candidate_adb_ports(device: Dict[str, Any]) -> list[int]:
    candidates: list[int] = []
    for value in (device.get('adb_port'), device.get('port')):
        try:
            port = int(value)
        except (TypeError, ValueError):
            continue
        for item in (port, port - 1, port + 1):
            if item > 0 and item not in candidates:
                candidates.append(item)
    return candidates



def _probe_adb_port(host: str, port: int) -> bool:
    serial = f'{host}:{port}'
    try:
        subprocess.run(['adb', 'connect', serial], check=False, capture_output=True, text=True, timeout=15)
        result = subprocess.run(['adb', '-s', serial, 'get-state'], check=False, capture_output=True, text=True, timeout=15)
    except Exception:
        return False
    stdout = str(result.stdout or '').strip().lower()
    stderr = str(result.stderr or '').strip().lower()
    if stdout == 'device':
        return True
    if stderr:
        return False
    return stdout.endswith('\ndevice') or stdout.splitlines()[-1:] == ['device']


async def detect_adb_port(device: Dict[str, Any]) -> Optional[int]:
    host = str(device.get('ip_address') or '').strip()
    if not host:
        return None
    candidates = _candidate_adb_ports(device)
    if not candidates:
        return None
    loop = asyncio.get_running_loop()
    for port in candidates:
        ok = await loop.run_in_executor(None, _probe_adb_port, host, port)
        if ok:
            return port
    return candidates[0]



def build_registration_command(device: Dict[str, Any], config: Dict[str, Any]) -> tuple[list[str], dict[str, str], Path]:
    script_path = OPTIMIZED_SCRIPT_PATH
    sms_provider = resolve_sms_provider(config.get('sms_platform') or config.get('sms_provider'))
    sms_country = resolve_sms_country(config)
    sms_operator = str(config.get('sms_operator') or config.get('operator') or 'any').strip() or 'any'
    settings = get_settings()
    grizzly_country = normalize_xhs_sms_country(config.get('sms_country') or config.get('country'), 'grizzly_sms')
    fivesim_country = normalize_xhs_sms_country(config.get('fivesim_country') or config.get('sms_country') or None, 'fivesim')
    grizzly_candidates = resolve_grizzly_country_candidates(config, settings)
    provider_specific_key = (
        config.get('grizzlysms_api_key')
        if sms_provider == 'grizzly_sms'
        else config.get('fivesim_api_key')
    )
    sms_api_key = resolve_sms_api_key(sms_provider, explicit_key=provider_specific_key or config.get('sms_api_key'))

    adb_port = config.get('_resolved_adb_port') or device.get('adb_port') or device.get('port')
    command = [sys.executable, str(script_path), str(device.get('ip_address')), str(adb_port)]
    if sms_api_key:
        command.append(str(sms_api_key))

    env = os.environ.copy()
    env['SMS_PROVIDER'] = sms_provider
    env['XHS_SMS_PROVIDER'] = sms_provider
    env['GRIZZLYSMS_COUNTRY'] = grizzly_country
    if grizzly_candidates:
        env['GRIZZLYSMS_COUNTRY_CANDIDATES'] = ",".join(grizzly_candidates)
    else:
        env.pop('GRIZZLYSMS_COUNTRY_CANDIDATES', None)
    env['FIVESIM_COUNTRY'] = fivesim_country
    env['XHS_SMS_OPERATOR'] = sms_operator
    if sms_provider == 'fivesim':
        env['FIVESIM_OPERATOR'] = sms_operator
        existing_fallbacks = str(
            config.get('sms_provider_fallbacks')
            or os.environ.get('XHS_SMS_PROVIDER_FALLBACKS')
            or env.get('XHS_SMS_PROVIDER_FALLBACKS')
            or ''
        ).strip()
        fallback_items = [resolve_sms_provider(item) for item in existing_fallbacks.split(',') if str(item or '').strip()]
        grizzly_key = resolve_sms_api_key('grizzly_sms', explicit_key=config.get('grizzlysms_api_key') or config.get('grizzly_api_key'))
        if grizzly_key and 'grizzly_sms' not in fallback_items:
            fallback_items.append('grizzly_sms')
        if fallback_items:
            env['XHS_SMS_PROVIDER_FALLBACKS'] = ",".join(dict.fromkeys(fallback_items))
    else:
        env.pop('XHS_SMS_PROVIDER_FALLBACKS', None)
    captcha_solver = str(config.get('captcha_solver') or settings.XHS_CAPTCHA_SOLVER or 'jshook').strip().lower()
    captcha_solver_uses_jshook = captcha_solver in {'jshook', 'openai', 'hybrid'}
    jshook_command = str(
        config.get('jshook_command')
        or os.environ.get('XHS_JSHOOK_COMMAND')
        or settings.XHS_JSHOOK_COMMAND
        or default_jshook_command()
        or ''
    ).strip()
    jshook_url = str(config.get('jshook_url') or settings.XHS_JSHOOK_URL or '').strip()
    captcha_ai_url = str(config.get('captcha_ai_url') or os.environ.get('XHS_CAPTCHA_AI_URL') or settings.XHS_CAPTCHA_AI_URL or '').strip()
    captcha_ai_api_key = str(config.get('captcha_ai_api_key') or os.environ.get('XHS_CAPTCHA_AI_API_KEY') or settings.XHS_CAPTCHA_AI_API_KEY or '').strip()
    captcha_ai_timeout_seconds = (
        config.get('captcha_ai_timeout_seconds')
        or os.environ.get('XHS_CAPTCHA_AI_TIMEOUT_SECONDS')
        or settings.XHS_CAPTCHA_AI_TIMEOUT_SECONDS
    )
    captcha_upstream_base_url = str(
        config.get('captcha_upstream_base_url')
        or os.environ.get('XHS_CAPTCHA_UPSTREAM_BASE_URL')
        or settings.XHS_CAPTCHA_UPSTREAM_BASE_URL
        or ''
    ).strip()
    captcha_upstream_api_key = str(
        config.get('captcha_upstream_api_key')
        or os.environ.get('XHS_CAPTCHA_UPSTREAM_API_KEY')
        or settings.XHS_CAPTCHA_UPSTREAM_API_KEY
        or ''
    ).strip()
    captcha_upstream_model = str(
        config.get('captcha_upstream_model')
        or os.environ.get('XHS_CAPTCHA_AI_OPENAI_MODEL')
        or settings.XHS_CAPTCHA_AI_OPENAI_MODEL
        or ''
    ).strip()
    captcha_upstream_model_candidates = str(
        config.get('captcha_upstream_model_candidates')
        or os.environ.get('XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES')
        or settings.XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES
        or ''
    ).strip()
    captcha_upstream_attempts = (
        config.get('captcha_upstream_attempts')
        or os.environ.get('XHS_CAPTCHA_AI_OPENAI_ATTEMPTS')
        or settings.XHS_CAPTCHA_AI_OPENAI_ATTEMPTS
    )
    captcha_ai_prefer = (
        bool(config.get('captcha_ai_prefer'))
        or _is_truthy(os.environ.get('XHS_CAPTCHA_AI_PREFER'))
        or _is_truthy(getattr(settings, 'XHS_CAPTCHA_AI_PREFER', False))
        or captcha_solver in {'openai', 'hybrid'}
        or (bool(captcha_ai_url) and captcha_solver == 'jshook' and config.get('captcha_ai_prefer') is True)
    )
    if captcha_ai_prefer and not captcha_ai_url:
        captcha_ai_url = DEFAULT_LOCAL_CAPTCHA_AI_URL
    # 稳定优先：只要启用了 AI 优先，就显式把本地 AI 服务地址注入环境，
    # 避免并发/历史进程丢失 XHS_CAPTCHA_AI_URL 后回退成“未配置 AI 服务”。
    if captcha_ai_prefer and not captcha_ai_url:
        captcha_ai_url = DEFAULT_LOCAL_CAPTCHA_AI_URL
    env['XHS_CAPTCHA_SOLVER'] = captcha_solver or 'jshook'
    if captcha_solver_uses_jshook and not jshook_command:
        raise RuntimeError('验证码自动处理必须提供 jshook_command')
    if jshook_command:
        env['XHS_JSHOOK_COMMAND'] = jshook_command
    if jshook_url:
        env['XHS_JSHOOK_URL'] = jshook_url
    if captcha_ai_prefer:
        env['XHS_CAPTCHA_AI_PREFER'] = '1'
        env['XHS_CAPTCHA_AI_URL'] = captcha_ai_url or DEFAULT_LOCAL_CAPTCHA_AI_URL
    elif captcha_ai_url:
        env['XHS_CAPTCHA_AI_URL'] = captcha_ai_url
    if captcha_ai_api_key:
        env['XHS_CAPTCHA_AI_API_KEY'] = captcha_ai_api_key
    if captcha_ai_timeout_seconds not in (None, ''):
        env['XHS_CAPTCHA_AI_TIMEOUT_SECONDS'] = str(captcha_ai_timeout_seconds)
    if captcha_upstream_base_url:
        env['XHS_CAPTCHA_UPSTREAM_BASE_URL'] = captcha_upstream_base_url
    if captcha_upstream_api_key:
        env['XHS_CAPTCHA_UPSTREAM_API_KEY'] = captcha_upstream_api_key
    if captcha_upstream_model:
        env['XHS_CAPTCHA_AI_OPENAI_MODEL'] = captcha_upstream_model
    if captcha_upstream_model_candidates:
        env['XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES'] = captcha_upstream_model_candidates
    if captcha_upstream_attempts not in (None, ''):
        env['XHS_CAPTCHA_AI_OPENAI_ATTEMPTS'] = str(captcha_upstream_attempts)
    if sms_api_key:
        env['SMS_API_KEY'] = sms_api_key
        if sms_provider == 'grizzly_sms':
            env['GRIZZLYSMS_API_KEY'] = sms_api_key
        elif sms_provider == 'fivesim':
            env['FIVESIM_API_KEY'] = sms_api_key

    if script_path.name == 'xiaohongshu_register_optimized.py':
        command.extend(['--sms-provider', sms_provider])
        command.extend(['--sms-country', sms_country])
        command.extend(['--sms-operator', sms_operator])
        command.extend([
            '--sms-wait-retries',
            str(config.get('sms_wait_retries') or os.environ.get('XHS_SMS_WAIT_RETRIES') or 2),
        ])
        command.extend([
            '--sms-wait-timeout-seconds',
            str(config.get('sms_wait_timeout_seconds') or os.environ.get('XHS_SMS_WAIT_TIMEOUT_SECONDS') or 65),
        ])
        command.extend([
            '--max-used-phones',
            str(config.get('max_used_phones') or config.get('max_phone_attempts') or os.environ.get('XHS_MAX_USED_PHONES') or 4),
        ])
        command.extend([
            '--max-acquired-phones',
            str(config.get('max_acquired_phones') or config.get('max_phone_attempts') or os.environ.get('XHS_MAX_ACQUIRED_PHONES') or 4),
        ])
        if not config.get('non_interactive', True):
            command.append('--interactive')

    return command, env, script_path


async def run_registration_script(
    device: Any,
    config: Dict[str, Any],
    *,
    event_callback: EventCallback = None,
) -> Dict[str, Any]:
    device_info = normalize_device(device)
    if not device_info.get('ip_address'):
        return {'success': False, 'error': '设备缺少 ip_address'}

    resolved_adb_port = await detect_adb_port(device_info)
    if resolved_adb_port is None:
        return {'success': False, 'error': '无法解析设备 ADB 端口'}
    config = dict(config)
    config['_resolved_adb_port'] = resolved_adb_port

    await _emit_event(event_callback, {
        'type': 'log',
        'level': 'info',
        'message': f"设备 {device_info.get('device_name') or device_info.get('id')} 已解析 ADB 端口 {resolved_adb_port}",
    })

    command, env, script_path = build_registration_command(device_info, config)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(ROOT_DIR),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    result_payload: Optional[Dict[str, Any]] = None
    output_lines: list[str] = []

    assert process.stdout is not None
    async for raw_line in process.stdout:
        line = raw_line.decode(errors='replace').rstrip()
        if not line:
            continue
        output_lines.append(line)
        if line.startswith(STEP_EVENT_PREFIX):
            try:
                payload = json.loads(line[len(STEP_EVENT_PREFIX):])
            except json.JSONDecodeError:
                payload = {'type': 'log', 'level': 'warning', 'message': line}
            await _emit_event(event_callback, payload)
            continue
        if line.startswith(RESULT_PREFIX):
            try:
                result_payload = json.loads(line[len(RESULT_PREFIX):])
            except json.JSONDecodeError:
                result_payload = {'success': False, 'error': 'RESULT_JSON 解析失败', 'raw': line}
            continue
        await _emit_event(event_callback, {'type': 'log', 'level': 'info', 'message': line})

    return_code = await process.wait()
    if result_payload is None:
        result_payload = {
            'success': return_code == 0,
            'error': None if return_code == 0 else f'注册脚本退出码 {return_code}',
            'output_tail': output_lines[-50:],
        }

    result_payload.update(
        {
            'return_code': return_code,
            'script_name': script_path.name,
            'script_path': str(script_path),
            'adb_port': resolved_adb_port,
            'flow_steps': get_registration_flow_steps(),
        }
    )
    return result_payload
