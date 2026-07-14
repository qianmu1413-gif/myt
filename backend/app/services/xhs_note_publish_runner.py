from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional, Sequence, Union

from app.services.xhs_publish_defaults import (
    DEFAULT_PUBLISH_ALBUM_NAME,
    DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
)
from app.services.moyunteng_v3_client import MoyuntengV3Client


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "save_rednote_draft_slot7.py"
XHS_ANDROID_ENV_PREFLIGHT_SCRIPT = REPO_ROOT / "tools" / "xhs_android_env_preflight.py"
MYT_V3_RUNTIME_FIX_SCRIPT = (
    REPO_ROOT / "selfbuilt-myt-image" / "rootfs" / "usr" / "local" / "bin" / "myt-v3-runtime-fix.sh"
)
_RUNTIME_FIX_REMOTE_PATH = "/data/local/tmp/myt-v3-runtime-fix.sh"
_PHONE_BASELINE_REMOTE_PATH = "/dev/myt-v3-runtime/myt-phone-baseline.sh"
_RUNTIME_STATE_DIR = "/dev/myt-v3-runtime"
_ENV_REPAIR_TIMEOUT_SECONDS = 180
_XHS_PACKAGE_SETTLE_SECONDS = 8.0

try:
    from tools.xhs_android_env_preflight import (  # type: ignore
        XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT,
        XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT,
        XHS_CONTEXT_REQUIRED_APP_OPS,
        XHS_CONTEXT_REQUIRED_PERMISSIONS,
        XHS_MEDIA_REQUIRED_APP_OPS,
        XHS_MEDIA_REQUIRED_PERMISSIONS,
        XHS_PACKAGE,
        XHS_PUBLISH_MEDIA_RESIDUES,
        XHS_PUSH_COMPONENTS,
    )
except Exception:  # pragma: no cover - fallback only for unusual import contexts
    XHS_PACKAGE = "com.xingin.xhs"
    XHS_PUSH_COMPONENTS = {
        "com.xingin.xhs.appwidget.travelwidget.TravelWidgetProvider",
        "com.xingin.xhs.appwidget.cl.ClwProvider",
        "com.xingin.hera.vcl.receiver.GrottoEventReceiver",
        "cn.jpush.android.service.DaemonService",
        "cn.jpush.android.service.DownloadProvider",
        "com.igexin.sdk.GService",
        "com.xingin.pushproxy.v.DAct",
        "com.xingin.pushproxy.v.GAct",
        "com.xingin.pushproxy.v.KAct",
        "com.xingin.pushproxy.v.XAct",
        "com.xingin.pushproxy.v.YAct",
        "com.xingin.pushproxy.GTPushService",
        "com.xingin.pushproxy.VokActivity",
        "com.xingin.strategy.service.StrategyMediaService",
    }
    XHS_MEDIA_REQUIRED_APP_OPS = [
        "READ_EXTERNAL_STORAGE",
        "READ_MEDIA_IMAGES",
        "READ_MEDIA_VIDEO",
        "READ_MEDIA_AUDIO",
        "READ_MEDIA_VISUAL_USER_SELECTED",
        "ACCESS_MEDIA_LOCATION",
        "WRITE_MEDIA_IMAGES",
        "WRITE_MEDIA_VIDEO",
        "WRITE_MEDIA_AUDIO",
    ]
    XHS_MEDIA_REQUIRED_PERMISSIONS = [
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.READ_MEDIA_IMAGES",
        "android.permission.READ_MEDIA_VIDEO",
        "android.permission.READ_MEDIA_AUDIO",
        "android.permission.READ_MEDIA_VISUAL_USER_SELECTED",
        "android.permission.ACCESS_MEDIA_LOCATION",
    ]
    XHS_CONTEXT_REQUIRED_APP_OPS = [
        "FINE_LOCATION",
        "COARSE_LOCATION",
        "NEARBY_WIFI_DEVICES",
        "READ_CLIPBOARD",
        "WRITE_CLIPBOARD",
        "CAMERA",
        "RECORD_AUDIO",
    ]
    XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT = [
        "GPS",
        "MONITOR_LOCATION",
        "MONITOR_HIGH_POWER_LOCATION",
        "WIFI_SCAN",
    ]
    XHS_CONTEXT_REQUIRED_PERMISSIONS = [
        "android.permission.ACCESS_FINE_LOCATION",
        "android.permission.ACCESS_COARSE_LOCATION",
        "android.permission.CAMERA",
        "android.permission.RECORD_AUDIO",
    ]
    XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT = [
        "android.permission.NEARBY_WIFI_DEVICES",
    ]
    XHS_PUBLISH_MEDIA_RESIDUES = [
        "/storage/emulated/0/Download/ks.sr0",
        "/storage/emulated/0/Download/ks.sr0.tmp",
    ]


@dataclass(frozen=True)
class XHSNotePublishRuntime:
    host: str
    adb_port: int
    api_port: int


@dataclass(frozen=True)
class XHSNotePublishOptions:
    mode: str = "publish"
    title: str = ""
    body: str = ""
    topics: Sequence[str] = ()
    image_paths: Sequence[Union[str, Path]] = ()
    cover_image: Optional[Union[str, Path]] = None
    remote_album_dir: str = ""
    album_name: str = ""
    timeout_seconds: int = 420
    environment_gate: bool = True
    environment_settle_seconds: float = 2.0


def _resolve_python() -> str:
    return (
        os.environ.get("XHS_PUBLISH_PYTHON")
        or shutil.which("python3")
        or sys.executable
    )


def _ensure_list(values: Any) -> list[Any]:
    if values is None:
        return []
    if isinstance(values, (list, tuple, set)):
        return list(values)
    return [values]


def normalize_topics(values: Iterable[Any]) -> list[str]:
    topics: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        text = re.sub(r"^(?:话题|topics?)\s*[:：]\s*", "", text, flags=re.IGNORECASE).strip()
        if not text:
            continue
        if "#" in text:
            parts = [
                item.strip().lstrip("#").strip()
                for segment in text.split("#")
                for item in re.split(r"[\n,，]+", segment)
                if item.strip()
            ]
        else:
            parts = [
                item.strip().lstrip("#").strip()
                for item in re.split(r"[\n,，]+", text)
                if item.strip()
            ]
        for item in parts:
            if item and item not in topics:
                topics.append(item)
    return topics


def _run_command_result(args: list[str], *, timeout: int) -> dict[str, Any]:
    try:
        result = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "args": args,
            "returncode": result.returncode,
            "stdout_tail": (result.stdout or "")[-2400:],
            "stderr_tail": (result.stderr or "")[-2400:],
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return {
            "args": args,
            "returncode": 124,
            "stdout_tail": stdout[-2400:],
            "stderr_tail": (stderr + f"\ntimeout after {timeout}s").strip()[-2400:],
            "timed_out": True,
        }


def _adb_shell_result(serial: str, command: str, *, timeout: int) -> dict[str, Any]:
    return _run_command_result(["adb", "-s", serial, "shell", command], timeout=timeout)


def _su_or_shell(command: str) -> str:
    return f"if command -v su >/dev/null 2>&1; then su -c {shlex.quote(command)}; else {command}; fi"


def _join_shell_words(values: Iterable[str]) -> str:
    return " ".join(shlex.quote(str(value)) for value in values)


def _xhs_component_targets_shell() -> str:
    return _join_shell_words(
        f"{XHS_PACKAGE}/{component}" for component in sorted(XHS_PUSH_COMPONENTS)
    )


def _stop_xhs_narrow_guard_sync(serial: str) -> dict[str, Any]:
    command = (
        "setprop persist.myt.xhs_narrow_guard 0; "
        f"dir={shlex.quote(_RUNTIME_STATE_DIR)}; "
        "pid_file=\"$dir/xhs-narrow-guard.pid\"; "
        "pid=$(cat \"$pid_file\" 2>/dev/null || true); "
        "case \"$pid\" in ''|*[!0-9]*) ;; "
        "*) kill \"$pid\" >/dev/null 2>&1 || true; "
        "kill -9 \"$pid\" >/dev/null 2>&1 || true;; "
        "esac; "
        "rm -f \"$pid_file\" >/dev/null 2>&1 || true"
    )
    return {"name": "stop_xhs_narrow_guard", **_adb_shell_result(serial, _su_or_shell(command), timeout=25)}


def _freeze_xhs_package_state_for_publish_sync(serial: str) -> dict[str, Any]:
    component_targets = _xhs_component_targets_shell()
    command = (
        f"for component in {component_targets}; do "
        "cmd package default-state --user 0 \"$component\" >/dev/null 2>&1 "
        "|| pm default-state --user 0 \"$component\" >/dev/null 2>&1 "
        "|| true; "
        "done; "
        f"for pid in $(pidof {shlex.quote(XHS_PACKAGE + ':pushservice')} 2>/dev/null); do "
        "kill -9 \"$pid\" >/dev/null 2>&1 || true; "
        "done; "
        f"am force-stop {shlex.quote(XHS_PACKAGE)} >/dev/null 2>&1 || true"
    )
    steps = [
        _stop_xhs_narrow_guard_sync(serial),
        {"name": "freeze_xhs_package_state", **_adb_shell_result(serial, _su_or_shell(command), timeout=45)},
    ]
    return {
        "success": all(step.get("returncode") == 0 for step in steps),
        "steps": steps,
    }


def _bounded_xhs_environment_repair_sync(serial: str) -> dict[str, Any]:
    media_permissions = _join_shell_words(XHS_MEDIA_REQUIRED_PERMISSIONS)
    context_permissions = _join_shell_words(
        list(XHS_CONTEXT_REQUIRED_PERMISSIONS) + list(XHS_CONTEXT_OPTIONAL_PERMISSIONS_IF_PRESENT)
    )
    media_appops = _join_shell_words(XHS_MEDIA_REQUIRED_APP_OPS)
    context_appops = _join_shell_words(
        list(XHS_CONTEXT_REQUIRED_APP_OPS) + list(XHS_CONTEXT_OPTIONAL_APP_OPS_IF_PRESENT)
    )
    component_targets = _xhs_component_targets_shell()
    residues = _join_shell_words(XHS_PUBLISH_MEDIA_RESIDUES)

    steps: list[dict[str, Any]] = []
    steps.append(_stop_xhs_narrow_guard_sync(serial))
    core_command = (
        "settings put global private_dns_mode off; "
        "settings delete global private_dns_specifier >/dev/null 2>&1 || true; "
        "setprop persist.myt.cpufreq_profile 0; "
        "setprop persist.myt.cpufreq_whole_tree 0; "
        "setprop persist.myt.xhs_component_baseline 1; "
        "setprop persist.myt.xhs_media_access_baseline 1; "
        "setprop persist.myt.xhs_context_access_baseline 1; "
        "setprop persist.myt.xhs_media_residue_cleanup 1; "
        "setprop persist.myt.xhs_push_port_guard 1; "
        "setprop persist.myt.xhs_narrow_guard 0; "
        "cmd phone data enable >/dev/null 2>&1 || svc data enable >/dev/null 2>&1 || true; "
        "cmd network_time_update_service force_refresh >/dev/null 2>&1 || true"
    )
    steps.append({"name": "core_network_baseline", **_adb_shell_result(serial, _su_or_shell(core_command), timeout=35)})

    package_probe = _adb_shell_result(serial, f"pm path {shlex.quote(XHS_PACKAGE)} 2>&1", timeout=20)
    steps.append({"name": "package_probe", **package_probe})
    package_installed = str(package_probe.get("stdout_tail") or "").startswith("package:")
    if not package_installed:
        return {
            "success": steps[0]["returncode"] == 0,
            "xhs_skipped": True,
            "reason": "xhs_package_missing",
            "steps": steps,
        }

    repair_steps: list[tuple[str, str, int]] = [
        (
            "grant_runtime_permissions",
            (
                f"for permission in {media_permissions} {context_permissions}; do "
                f"pm grant {shlex.quote(XHS_PACKAGE)} \"$permission\" >/dev/null 2>&1 || true; "
                "done"
            ),
            50,
        ),
        (
            "allow_appops",
            (
                f"for op in {media_appops} {context_appops}; do "
                f"appops set {shlex.quote(XHS_PACKAGE)} \"$op\" allow >/dev/null 2>&1 || true; "
                "done"
            ),
            60,
        ),
        (
            "default_push_components",
            (
                f"for component in {component_targets}; do "
                "cmd package default-state --user 0 \"$component\" >/dev/null 2>&1 "
                "|| pm default-state --user 0 \"$component\" >/dev/null 2>&1 "
                "|| true; "
                "done"
            ),
            70,
        ),
        (
            "cleanup_publish_residue",
            (
                f"rm -f {residues} >/dev/null 2>&1 || true; "
                "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                "-d file:///storage/emulated/0/Download >/dev/null 2>&1 || true"
            ),
            25,
        ),
        (
            "guard_push_ports",
            (
                f"uid=$(cmd package list packages -U {shlex.quote(XHS_PACKAGE)} 2>/dev/null "
                "| sed -n 's/.*uid://p' | head -n 1); "
                "case \"$uid\" in ''|*[!0-9]*) exit 0;; esac; "
                "for ipt in /system/bin/iptables /system/bin/ip6tables; do "
                "[ -x \"$ipt\" ] || continue; "
                "$ipt -C OUTPUT -p tcp -m owner --uid-owner \"$uid\" "
                "-m multiport --dports 5226,7004 -j REJECT --reject-with tcp-reset >/dev/null 2>&1 "
                "|| $ipt -I OUTPUT 1 -p tcp -m owner --uid-owner \"$uid\" "
                "-m multiport --dports 5226,7004 -j REJECT --reject-with tcp-reset >/dev/null 2>&1 "
                "|| true; "
                "done; "
                f"for pid in $(pidof {shlex.quote(XHS_PACKAGE + ':pushservice')} 2>/dev/null); do "
                "kill -9 \"$pid\" >/dev/null 2>&1 || true; "
                "done"
            ),
            45,
        ),
    ]

    for name, command, timeout in repair_steps:
        steps.append({"name": name, **_adb_shell_result(serial, _su_or_shell(command), timeout=timeout)})

    return {
        "success": all(step.get("returncode") == 0 for step in steps),
        "xhs_skipped": False,
        "steps": steps,
    }


def run_xhs_environment_repair_sync(serial: str) -> dict[str, Any]:
    if not MYT_V3_RUNTIME_FIX_SCRIPT.exists():
        return {
            "success": False,
            "skipped": True,
            "reason": f"runtime_fix_missing:{MYT_V3_RUNTIME_FIX_SCRIPT}",
            "serial": serial,
        }

    connect_result = _run_command_result(["adb", "connect", serial], timeout=15)
    push_result = _run_command_result(
        [
            "adb",
            "-s",
            serial,
            "push",
            str(MYT_V3_RUNTIME_FIX_SCRIPT),
            _RUNTIME_FIX_REMOTE_PATH,
        ],
        timeout=30,
    )
    push_success = push_result["returncode"] == 0

    prepare_result = _adb_shell_result(
        serial,
        _su_or_shell(
            f"mkdir -p {shlex.quote(_RUNTIME_STATE_DIR)} >/dev/null 2>&1 || true; "
            f"chmod 0755 {shlex.quote(_RUNTIME_FIX_REMOTE_PATH)} >/dev/null 2>&1 || true; "
            "setprop persist.myt.cpufreq_profile 0; "
            "setprop persist.myt.cpufreq_whole_tree 0; "
            "setprop persist.myt.xhs_narrow_guard 0"
        ),
        timeout=20,
    )

    bounded_repair = _bounded_xhs_environment_repair_sync(serial)

    if push_success:
        runtime_inner = (
            "settings put global private_dns_mode off; "
            "settings delete global private_dns_specifier >/dev/null 2>&1 || true; "
            f"chmod 0755 {shlex.quote(_RUNTIME_FIX_REMOTE_PATH)}; "
            "setprop persist.myt.cpufreq_profile 0; "
            "setprop persist.myt.cpufreq_whole_tree 0; "
            "setprop persist.myt.xhs_narrow_guard 0; "
            "export MYT_DISABLE_CPUFREQ_WHOLE_TREE=1; "
            f"export MYT_AGENT_STATE_DIR={shlex.quote(_RUNTIME_STATE_DIR)}; "
            f"export MYT_PHONE_BASELINE_SCRIPT={shlex.quote(_PHONE_BASELINE_REMOTE_PATH)}; "
            "export MYT_PHONE_BASELINE_SCRIPT_CANDIDATES="
            + shlex.quote(f"{_PHONE_BASELINE_REMOTE_PATH} /data/local/tmp/myt-phone-baseline.sh /system/bin/myt-phone-baseline.sh")
            + "; "
            f"/system/bin/sh {shlex.quote(_RUNTIME_FIX_REMOTE_PATH)} once"
        )
        runtime_result = _adb_shell_result(
            serial,
            _su_or_shell(runtime_inner),
            timeout=_ENV_REPAIR_TIMEOUT_SECONDS,
        )
    else:
        runtime_result = {
            "args": [],
            "returncode": push_result["returncode"],
            "stdout_tail": "",
            "stderr_tail": "runtime script push failed; full runtime repair skipped",
            "timed_out": False,
            "skipped": True,
            "reason": "runtime_push_failed",
        }
    post_runtime_connect = None
    if runtime_result["returncode"] != 0:
        post_runtime_connect = _run_command_result(["adb", "connect", serial], timeout=15)

    runtime_ok = runtime_result["returncode"] == 0
    runtime_timed_out = bool(runtime_result.get("timed_out"))
    bounded_success = bool(bounded_repair.get("success"))
    runtime_failed_after_bounded = bounded_success and push_success and not runtime_ok and not runtime_timed_out
    runtime_degraded = not runtime_ok
    success = bounded_success
    return {
        "success": success,
        "serial": serial,
        "connect": connect_result,
        "push": push_result,
        "push_success": push_success,
        "push_output": "\n".join(
            part
            for part in (push_result.get("stdout_tail"), push_result.get("stderr_tail"))
            if part
        )[-1200:],
        "run_output": "\n".join(
            part
            for part in (runtime_result.get("stdout_tail"), runtime_result.get("stderr_tail"))
            if part
        )[-2400:],
        "returncode": 0 if success else (runtime_result["returncode"] or 1),
        "prepare": prepare_result,
        "runtime": runtime_result,
        "runtime_success": runtime_ok,
        "runtime_timed_out": runtime_timed_out,
        "runtime_degraded": runtime_degraded,
        "runtime_failed_after_bounded": runtime_failed_after_bounded,
        "post_runtime_connect": post_runtime_connect,
        "bounded_repair": bounded_repair,
    }


def resolve_image_paths(
    *,
    cover_image: Optional[Union[str, Path]] = None,
    image_paths: Optional[Sequence[Union[str, Path]]] = None,
) -> list[Path]:
    ordered: list[Path] = []
    seen: set[str] = set()
    for raw in [cover_image, *(_ensure_list(image_paths) if image_paths is not None else [])]:
        if raw in (None, ""):
            continue
        path = Path(str(raw)).expanduser().resolve()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(path)
    return ordered


def extract_json_result(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        text = str(line or "").strip()
        if not (text.startswith("{") and text.endswith("}")):
            continue
        try:
            parsed = json.loads(text)
        except Exception:
            continue
        if isinstance(parsed, dict) and "success" in parsed:
            return parsed
    for match in reversed(list(re.finditer(r"\{[^\n]*\"success\"\s*:\s*(?:true|false)[^\n]*\}", stdout, flags=re.S))):
        text = match.group(0).strip()
        try:
            parsed = json.loads(text)
        except Exception:
            continue
        if isinstance(parsed, dict) and "success" in parsed:
            return parsed
    raise RuntimeError("脚本执行完成，但未解析到结果 JSON")


def _summarize_required_preflight_failures(preflight: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for item in preflight.get("checks") or []:
        if item.get("ok") or not item.get("required", True):
            continue
        name = str(item.get("name") or "unknown")
        detail = str(item.get("detail") or "").strip()
        failures.append(f"{name}: {detail}" if detail else name)
    return failures


def _runtime_proxy_is_enabled(status_payload: dict[str, Any]) -> bool:
    data = status_payload.get("data") if isinstance(status_payload, dict) else {}
    if not isinstance(data, dict):
        data = {}
    for candidate in (data.get("status"), status_payload.get("status")):
        try:
            if int(candidate) in {1, 2}:
                return True
        except Exception:
            continue
    return any(str(data.get(field) or "").strip() for field in ("addr", "ip", "proxy", "proxyUrl", "endpoint"))


def _stop_runtime_proxy_before_publish(runtime: XHSNotePublishRuntime) -> dict[str, Any]:
    client = MoyuntengV3Client(runtime.host, int(runtime.api_port), timeout=15)
    try:
        before = client.query_proxy_status()
        result: dict[str, Any] = {
            "success": True,
            "before": before,
            "stopped": False,
        }
        if _runtime_proxy_is_enabled(before):
            result["stop_result"] = client.stop_proxy()
            result["stopped"] = True
            time.sleep(1.5)
        after = client.query_proxy_status()
        result["after"] = after
        result["success"] = not _runtime_proxy_is_enabled(after)
        if not result["success"]:
            result["reason"] = "runtime_proxy_still_enabled"
        return result
    finally:
        client.close()


def _run_publish_environment_gate_sync(
    runtime: XHSNotePublishRuntime,
    *,
    settle_seconds: float = 2.0,
) -> dict[str, Any]:
    serial = f"{runtime.host}:{int(runtime.adb_port)}"
    if not XHS_ANDROID_ENV_PREFLIGHT_SCRIPT.exists():
        raise RuntimeError(f"发布前环境预检脚本不存在: {XHS_ANDROID_ENV_PREFLIGHT_SCRIPT}")

    repair_result = run_xhs_environment_repair_sync(serial)
    if not repair_result.get("success"):
        raise RuntimeError(
            "发布前运行态修复失败: "
            + str(
                repair_result.get("reason")
                or repair_result.get("run_output")
                or repair_result.get("push_output")
                or repair_result
            )[-1200:]
        )

    runtime_proxy_result = _stop_runtime_proxy_before_publish(runtime)
    if not runtime_proxy_result.get("success"):
        raise RuntimeError(
            "发布前 runtime proxy 未能关闭，停止发布: "
            + str(runtime_proxy_result)[-1200:]
        )

    freeze_result = _freeze_xhs_package_state_for_publish_sync(serial)
    if not freeze_result.get("success"):
        raise RuntimeError(
            "发布前小红书包状态冻结失败，停止发布: "
            + str(freeze_result)[-1200:]
        )

    if settle_seconds > 0:
        time.sleep(max(settle_seconds, _XHS_PACKAGE_SETTLE_SECONDS))

    preflight_result = subprocess.run(
        [
            sys.executable,
            str(XHS_ANDROID_ENV_PREFLIGHT_SCRIPT),
            "--serial",
            serial,
            "--json",
            "--require-xhs",
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=90,
    )
    stdout = preflight_result.stdout or ""
    stderr = preflight_result.stderr or ""
    try:
        preflight = json.loads(stdout)
    except Exception:
        preflight = {
            "serial": serial,
            "ok": False,
            "checks": [],
            "parse_error": True,
            "stdout_tail": stdout[-3000:],
            "stderr_tail": stderr[-2000:],
        }
    preflight["success"] = bool(preflight.get("ok")) and preflight_result.returncode == 0
    preflight["returncode"] = preflight_result.returncode
    if stderr.strip():
        preflight["stderr_tail"] = stderr[-2000:]
    if not preflight["success"]:
        failures = _summarize_required_preflight_failures(preflight)
        raise RuntimeError(
            "发布前环境预检未通过，停止发布: "
            + ("; ".join(failures[:6]) if failures else str(preflight)[-1200:])
        )
    return {
        "success": True,
        "serial": serial,
        "runtime_fix": repair_result,
        "runtime_proxy": runtime_proxy_result,
        "xhs_package_freeze": freeze_result,
        "preflight": preflight,
    }


def build_command(
    runtime: XHSNotePublishRuntime,
    *,
    options: XHSNotePublishOptions,
) -> list[str]:
    if not SCRIPT_PATH.exists():
        raise FileNotFoundError(f"发布脚本不存在: {SCRIPT_PATH}")

    command = [
        _resolve_python(),
        str(SCRIPT_PATH),
        "--mode",
        str(options.mode or "publish"),
        "--host",
        str(runtime.host),
        "--adb-port",
        str(int(runtime.adb_port)),
        "--api-port",
        str(int(runtime.api_port)),
    ]

    title = str(options.title or "").strip()
    body = str(options.body or "").strip()
    if title:
        command.extend(["--title", title])
    if body:
        command.extend(["--body", body])

    for topic in normalize_topics(options.topics):
        command.extend(["--topic", f"#{topic}"])

    image_paths = resolve_image_paths(
        cover_image=options.cover_image,
        image_paths=options.image_paths,
    )
    if image_paths and options.cover_image not in (None, ""):
        command.extend(["--cover-image", str(image_paths[0])])
        image_paths = image_paths[1:]

    for image_path in image_paths:
        command.extend(["--image", str(image_path)])

    remote_album_dir = str(options.remote_album_dir or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR).strip()
    album_name = str(options.album_name or DEFAULT_PUBLISH_ALBUM_NAME).strip()
    if remote_album_dir:
        command.extend(["--remote-album-dir", remote_album_dir])
    if album_name:
        command.extend(["--album-name", album_name])
    return command


async def run_note_publish(
    runtime: XHSNotePublishRuntime,
    *,
    options: XHSNotePublishOptions,
    line_callback: Optional[Callable[[str], Union[None, Awaitable[None]]]] = None,
) -> dict[str, Any]:
    environment_result: Optional[dict[str, Any]] = None
    if bool(options.environment_gate):
        await _emit_publish_line(line_callback, "preflight_publish_environment_gate")
        environment_result = await asyncio.to_thread(
            _run_publish_environment_gate_sync,
            runtime,
            settle_seconds=max(float(options.environment_settle_seconds or 0), 0.0),
        )

    command = build_command(runtime, options=options)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(REPO_ROOT),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    timeout_seconds = max(int(options.timeout_seconds or 420), 30)
    stdout_lines: list[str] = []

    async def _pump_stdout() -> None:
        while True:
            raw = await process.stdout.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").rstrip()
            stdout_lines.append(text)
            await _emit_publish_line(line_callback, text)

    try:
        await asyncio.wait_for(
            asyncio.gather(_pump_stdout(), process.wait()),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        process.kill()
        await asyncio.gather(_pump_stdout(), process.wait(), return_exceptions=True)
        stdout_excerpt = "\n".join(stdout_lines[-24:])
        detail = f"\n最近输出:\n{stdout_excerpt}" if stdout_excerpt else ""
        raise TimeoutError(f"笔记发布超时（>{timeout_seconds} 秒）{detail}") from exc

    stdout_text = "\n".join(stdout_lines)
    if process.returncode != 0:
        raise RuntimeError(stdout_text.strip() or f"发布脚本退出码异常: {process.returncode}")

    result = extract_json_result(stdout_text)
    result["device_runtime"] = {
        "host": runtime.host,
        "adb_port": int(runtime.adb_port),
        "api_port": int(runtime.api_port),
    }
    if environment_result is not None:
        result["environment_gate"] = environment_result
    result["command"] = command
    result["stdout_excerpt"] = "\n".join(stdout_text.splitlines()[-24:])
    return result


async def _emit_publish_line(
    line_callback: Optional[Callable[[str], Union[None, Awaitable[None]]]],
    text: str,
) -> None:
    if line_callback is None:
        return
    try:
        maybe_awaitable = line_callback(text)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable
    except Exception:
        return
