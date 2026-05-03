from __future__ import annotations

import json
import os
import sys
import uuid
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

STEP_EVENT_PREFIX = 'STEP_JSON:'
TRACE_ROOT = Path(__file__).resolve().parents[3] / 'run-logs' / 'registration-observability'


@dataclass(frozen=True)
class RegistrationFlowStep:
    key: str
    title: str
    progress: int
    description: str


REGISTRATION_FLOW_STEPS: List[RegistrationFlowStep] = [
    RegistrationFlowStep('connect_device', '连接云机设备', 5, '连接 ADB / uiautomator2，确认设备在线。'),
    RegistrationFlowStep('init_sms_client', '初始化接码平台', 10, '加载 GrizzlySMS / 5sim 客户端并校验 API Key。'),
    RegistrationFlowStep('purchase_number', '购买接码手机号', 18, '按国家优先级购买可用号码。'),
    RegistrationFlowStep('launch_app', '启动小红书并处理弹窗', 30, '冷启动小红书，处理同意/允许等弹窗。'),
    RegistrationFlowStep('navigate_login', '进入手机号登录', 42, '从首页或欢迎页进入“其他登录方式”，切换到手机号登录。'),
    RegistrationFlowStep('select_country', '切换国家与区号', 52, '打开国家选择页，搜索并选择目标国家区号。'),
    RegistrationFlowStep('input_phone', '输入手机号', 60, '清空输入框并填写接码手机号。'),
    RegistrationFlowStep('send_sms_request', '发送验证码请求', 72, '点击“获取验证码/验证并登录”，并处理安全验证。'),
    RegistrationFlowStep('wait_sms_code', '等待短信验证码', 82, '轮询接码平台，必要时触发重新发送。'),
    RegistrationFlowStep('submit_sms_code', '输入验证码并提交', 90, '填写短信验证码并完成登录提交。'),
    RegistrationFlowStep('collect_account_record', '采集账号资料', 96, '采集昵称、小红书号、手机号并写入报表。'),
    RegistrationFlowStep('auto_recovery', '自动恢复并重试', 97, '当流程卡住、超时或页面异常时，自动重置小红书并重启云机后继续重试。'),
    RegistrationFlowStep('post_register_profile', '设置昵称与头像', 98, '注册成功后自动进入资料页，设置名称与头像。'),
    RegistrationFlowStep('post_register_nurture', '执行首轮养号', 99, '注册成功后可直接进入首轮混合养号，按计划完成随机浏览与指定笔记阶段。'),
    RegistrationFlowStep('post_register_publish', '执行发笔记联动', 100, '如已配置，完成养号后自动发布笔记并校验链接。'),
    RegistrationFlowStep('completed', '完整流程完成', 100, '导入、注册、改资料、养号、发笔记等联动全部结束。'),
]

_STEP_META = {item.key: item for item in REGISTRATION_FLOW_STEPS}



def get_registration_flow_steps() -> List[Dict[str, Any]]:
    return [
        {
            'key': item.key,
            'title': item.title,
            'progress': item.progress,
            'description': item.description,
        }
        for item in REGISTRATION_FLOW_STEPS
    ]



def _sanitize(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _sanitize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


class RegistrationObserver:
    def __init__(
        self,
        *,
        script_name: str,
        trace_file: Optional[str] = None,
        summary_file: Optional[str] = None,
        label: str = 'registration',
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.script_name = script_name
        self.label = label
        self.run_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
        base_dir = TRACE_ROOT / datetime.now().strftime('%Y%m%d') / self.run_id
        base_dir.mkdir(parents=True, exist_ok=True)

        self.trace_path = Path(trace_file) if trace_file else base_dir / 'trace.jsonl'
        self.summary_path = Path(summary_file) if summary_file else base_dir / 'summary.json'
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.summary_path.parent.mkdir(parents=True, exist_ok=True)
        self.artifact_dir = base_dir / 'artifacts'
        self.artifact_dir.mkdir(parents=True, exist_ok=True)

        self.metadata: Dict[str, Any] = _sanitize(metadata or {})
        self.events: List[Dict[str, Any]] = []
        self.stage_history: List[Dict[str, Any]] = []
        self.artifacts: List[Dict[str, Any]] = []
        self.errors: List[Dict[str, Any]] = []

    def update_metadata(self, **kwargs: Any) -> None:
        self.metadata.update(_sanitize(kwargs))

    def new_artifact_path(self, label: str, suffix: str) -> Path:
        safe_label = ''.join(ch if ch.isalnum() or ch in {'-', '_'} else '_' for ch in label).strip('_') or 'artifact'
        return self.artifact_dir / f'{safe_label}{suffix}'

    def _append_event(self, payload: Dict[str, Any], *, emit_step: bool = False) -> None:
        event = {
            'timestamp': datetime.now().isoformat(timespec='seconds'),
            'run_id': self.run_id,
            'script_name': self.script_name,
            **_sanitize(payload),
        }
        self.events.append(event)
        with self.trace_path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + '\n')
        if emit_step:
            print(f"{STEP_EVENT_PREFIX}{json.dumps(event, ensure_ascii=False)}", flush=True)

    def record_artifact(self, *, label: str, path: Path, **extra: Any) -> None:
        artifact = {'label': label, 'path': str(path), **_sanitize(extra)}
        self.artifacts.append(artifact)
        self._append_event({'type': 'artifact', **artifact})

    def record_error(self, message: str, *, stage: Optional[str] = None, exc: Optional[BaseException] = None, traceback: Optional[str] = None, **extra: Any) -> None:
        step_meta = _STEP_META.get(stage or '', RegistrationFlowStep(stage or 'runtime_error', stage or '运行异常', 0, ''))
        error = {
            'message': message,
            'stage': stage,
            'exception_type': type(exc).__name__ if exc else None,
            'traceback': traceback,
            **_sanitize(extra),
        }
        self.errors.append(error)
        self._append_event(
            {
                'type': 'stage',
                'phase': 'error',
                'status': 'failed',
                'stage': stage,
                'title': step_meta.title,
                'progress': step_meta.progress,
                'message': message,
                'payload': error,
            },
            emit_step=True,
        )

    def stage_start(self, stage: str, **extra: Any) -> None:
        step = _STEP_META.get(stage, RegistrationFlowStep(stage, stage, 0, ''))
        payload = {
            'type': 'stage',
            'phase': 'start',
            'status': 'running',
            'stage': stage,
            'title': step.title,
            'progress': step.progress,
            'message': step.title,
            'payload': _sanitize(extra),
        }
        self.stage_history.append(payload)
        self._append_event(payload, emit_step=True)

    def stage_end(self, stage: str, status: str = 'success', **extra: Any) -> None:
        step = _STEP_META.get(stage, RegistrationFlowStep(stage, stage, 0, ''))
        message = extra.get('message') or step.title
        payload = {
            'type': 'stage',
            'phase': 'end',
            'status': status,
            'stage': stage,
            'title': step.title,
            'progress': step.progress,
            'message': message,
            'payload': _sanitize(extra),
        }
        self.stage_history.append(payload)
        self._append_event(payload, emit_step=True)

    def record_sms_wait(self, *, order_id: Any, elapsed_seconds: int, received: bool, retry_index: int) -> None:
        payload = {
            'type': 'stage',
            'phase': 'progress',
            'status': 'success' if received else 'running',
            'stage': 'wait_sms_code',
            'title': _STEP_META['wait_sms_code'].title,
            'progress': _STEP_META['wait_sms_code'].progress,
            'message': (
                f"第{retry_index}次等待短信验证码成功，耗时 {elapsed_seconds} 秒"
                if received
                else f"第{retry_index}次等待短信验证码中，已耗时 {elapsed_seconds} 秒"
            ),
            'payload': {
                'order_id': str(order_id),
                'elapsed_seconds': elapsed_seconds,
                'received': received,
                'retry_index': retry_index,
            },
        }
        self._append_event(payload, emit_step=True)

    def record_phone_attempt(self, *, index: int, order_id: Optional[str], phone: Optional[str], country: Optional[str]) -> None:
        self._append_event(
            {
                'type': 'phone_attempt',
                'index': index,
                'order_id': order_id,
                'phone': phone,
                'country': country,
            }
        )

    def finalize(self, success: bool, *, result: Optional[Dict[str, Any]] = None, error: Optional[str] = None) -> None:
        if success:
            self.stage_end('completed', status='success', message='注册完成')
        summary = {
            'run_id': self.run_id,
            'script_name': self.script_name,
            'label': self.label,
            'success': success,
            'error': error,
            'metadata': deepcopy(self.metadata),
            'trace_path': str(self.trace_path),
            'summary_path': str(self.summary_path),
            'artifacts': deepcopy(self.artifacts),
            'errors': deepcopy(self.errors),
            'events': deepcopy(self.events),
            'result': _sanitize(result or {}),
            'flow_steps': get_registration_flow_steps(),
        }
        self.summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
