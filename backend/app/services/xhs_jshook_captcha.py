from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import requests

from app.services.xhs_registration_observability import RegistrationObserver


class JSHookCaptchaSolver:
    def __init__(
        self,
        *,
        mode: str = 'jshook',
        endpoint: Optional[str] = None,
        command: Optional[str] = None,
        timeout_seconds: float = 25,
        max_attempts: int = 3,
    ):
        self.mode = str(mode or 'jshook').strip().lower()
        self.endpoint = endpoint
        self.command = command
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max(1, int(max_attempts or 1))

    def is_configured(self) -> bool:
        if self.mode in {'manual', 'off', 'none'}:
            return False
        return bool(self.command or self.endpoint)

    def explain_missing(self) -> str:
        return '验证码自动处理需要提供 jshook（--jshook-command 或 --jshook-url）'

    def _collect_artifacts(self, d, observer: RegistrationObserver, stage: str, attempt: int) -> Dict[str, str]:
        screenshot_path = observer.new_artifact_path(f'{stage}_captcha_attempt_{attempt}', '.png')
        hierarchy_path = observer.new_artifact_path(f'{stage}_captcha_attempt_{attempt}', '.xml')
        d.screenshot(str(screenshot_path))
        hierarchy_path.write_text(d.dump_hierarchy(), encoding='utf-8')
        observer.record_artifact(label=f'{stage}_captcha_screenshot', path=screenshot_path, attempt=attempt)
        observer.record_artifact(label=f'{stage}_captcha_hierarchy', path=hierarchy_path, attempt=attempt)
        return {
            'screenshot_path': str(screenshot_path),
            'hierarchy_path': str(hierarchy_path),
        }

    def _run_command(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        command_args = shlex.split(str(self.command or ''))
        if not command_args:
            return {'success': False, 'error': self.explain_missing()}
        env = os.environ.copy()
        env['XHS_CAPTCHA_CONTEXT_JSON'] = json.dumps(payload, ensure_ascii=False)
        env['XHS_CAPTCHA_STAGE'] = str(payload.get('stage') or '')
        env['XHS_CAPTCHA_SCREENSHOT'] = str(payload.get('screenshot_path') or '')
        env['XHS_CAPTCHA_HIERARCHY'] = str(payload.get('hierarchy_path') or '')
        process = subprocess.run(
            command_args,
            capture_output=True,
            text=True,
            timeout=self.timeout_seconds,
            env=env,
        )
        stdout = process.stdout.strip()
        stderr = process.stderr.strip()
        result: Dict[str, Any] = {
            'success': process.returncode == 0,
            'return_code': process.returncode,
            'stdout': stdout,
            'stderr': stderr,
        }
        for candidate in reversed([line for line in stdout.splitlines() if line.strip()]):
            try:
                parsed = json.loads(candidate)
            except Exception:
                continue
            if isinstance(parsed, dict):
                result.update(parsed)
                break
        return result

    def _post_endpoint(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        response = requests.post(self.endpoint, json=payload, timeout=self.timeout_seconds)
        response.raise_for_status()
        data = response.json() if response.content else {}
        if isinstance(data, dict):
            return data
        return {'success': False, 'response': data}

    def solve(
        self,
        d,
        *,
        stage: str,
        observer: RegistrationObserver,
        is_challenge_active: Callable[[], bool],
        is_success: Callable[[], bool],
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.is_configured():
            return {'success': False, 'error': self.explain_missing(), 'solver_mode': self.mode}

        last_result: Dict[str, Any] = {'success': False, 'error': '验证码处理未成功'}
        for attempt in range(1, self.max_attempts + 1):
            artifacts = self._collect_artifacts(d, observer, stage, attempt)
            payload: Dict[str, Any] = {
                'stage': stage,
                'attempt': attempt,
                'solver_mode': self.mode,
                **artifacts,
                **(extra_context or {}),
            }
            try:
                result = self._run_command(payload) if self.command else self._post_endpoint(payload)
            except Exception as exc:
                result = {'success': False, 'error': str(exc), 'attempt': attempt}

            if is_success() or not is_challenge_active():
                result.setdefault('success', True)
                result['attempt'] = attempt
                return result

            last_result = result

        return last_result
