#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

try:
    from dotenv import load_dotenv  # type: ignore
except Exception:  # pragma: no cover
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(ROOT_DIR / "backend" / ".env", override=False)

from app.services.xhs_jshook_captcha import JSHookCaptchaSolver
from app.services.xhs_registration_observability import RegistrationObserver

RESULT_PREFIX = "RESULT_JSON:"
RUN_LOG_ROOT = ROOT_DIR / "run-logs" / "registrations"
XHS_PACKAGE = "com.xingin.xhs"


def log(message: str) -> None:
    print(message, flush=True)


@dataclass
class FixtureCase:
    name: str
    screenshot_path: Path
    hierarchy_path: Path


@dataclass
class FixtureProbe:
    ready: bool
    success: bool
    action_count: int
    error: Optional[str] = None
    response_payload: Optional[dict[str, Any]] = None


def _sorted_artifact_dirs() -> list[Path]:
    if not RUN_LOG_ROOT.exists():
        return []
    dirs = [path for path in RUN_LOG_ROOT.iterdir() if path.is_dir() and path.name.endswith("_artifacts")]
    return sorted(dirs, key=lambda item: item.stat().st_mtime, reverse=True)


def _default_fixture_dirs() -> list[Path]:
    defaults: list[Path] = []
    preferred_names = [
        "20260401_115416_xhs-reg.registration.trace_artifacts",
        "20260401_104809_xhs-reg.registration.trace_artifacts",
        "20260401_025520_xhs-reg.registration.trace_artifacts",
    ]
    for name in preferred_names:
        path = RUN_LOG_ROOT / name
        if path.exists():
            defaults.append(path)
    for path in _sorted_artifact_dirs():
        if path not in defaults:
            defaults.append(path)
    return defaults[:8]


def _discover_fixture_dirs(cli_values: Optional[Iterable[str]]) -> list[Path]:
    paths: list[Path] = []
    seen: set[str] = set()
    raw_values = [str(item).strip() for item in (cli_values or []) if str(item).strip()]
    if not raw_values:
        raw_values = [str(path) for path in _default_fixture_dirs()]
    for raw in raw_values:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = (ROOT_DIR / path).resolve()
        if not path.exists() or not path.is_dir():
            continue
        marker = str(path)
        if marker in seen:
            continue
        seen.add(marker)
        paths.append(path)
    return paths


def _collect_fixture_cases(fixture_dirs: Iterable[Path], limit: int) -> list[FixtureCase]:
    cases: list[FixtureCase] = []
    seen: set[str] = set()
    for directory in fixture_dirs:
        png_files = sorted(directory.glob("*.png"), key=lambda item: item.stat().st_mtime)
        for screenshot_path in png_files:
            hierarchy_path = screenshot_path.with_suffix(".xml")
            if not hierarchy_path.exists():
                continue
            marker = str(screenshot_path.resolve())
            if marker in seen:
                continue
            seen.add(marker)
            cases.append(
                FixtureCase(
                    name=screenshot_path.stem,
                    screenshot_path=screenshot_path.resolve(),
                    hierarchy_path=hierarchy_path.resolve(),
                )
            )
            if len(cases) >= max(1, int(limit)):
                return cases
    return cases


def _read_dimensions_from_payload(hierarchy_xml: str) -> tuple[int, int]:
    try:
        import re

        match = re.search(r'bounds="\\[0,0\\]\\[(\\d+),(\\d+)\\]"', hierarchy_xml)
        if match:
            return int(match.group(1)), int(match.group(2))
    except Exception:
        pass
    return 1080, 2340


def _build_payload(case: FixtureCase, *, stage: str, attempt: int, cloud_ip: str, adb_port: str) -> dict[str, Any]:
    hierarchy_xml = case.hierarchy_path.read_text(encoding="utf-8")
    width, height = _read_dimensions_from_payload(hierarchy_xml)
    screenshot_b64 = base64.b64encode(case.screenshot_path.read_bytes()).decode("ascii")
    return {
        "stage": stage,
        "attempt": attempt,
        "screen": {
            "width": width,
            "height": height,
            "screenshot_base64": screenshot_b64,
            "hierarchy_xml": hierarchy_xml,
            "screenshot_path": str(case.screenshot_path),
            "hierarchy_path": str(case.hierarchy_path),
        },
        "app": {
            "package": XHS_PACKAGE,
            "activity": "com.xingin.login.activity.LoginActivity",
        },
        "context": {
            "ctf_local": True,
            "target_host": "192.168.2.1",
            "mock_fixture_name": case.name,
            "cloud_ip": cloud_ip,
            "adb_port": adb_port,
        },
    }


def _generate_mock_xhs_id() -> str:
    base = str(int(time.time() * 1000))
    return f"9{base[-10:]}"


def _state_rank(state: str) -> int:
    mapping = {
        "ready": 0,
        "unknown_prompt": 1,
        "waiting": 2,
        "error": 3,
        "loading": 4,
        "blank": 5,
    }
    return mapping.get(str(state or "").strip().lower(), 9)


def _select_cases_for_profile(
    cases: list[FixtureCase],
    analyses: dict[str, dict[str, Any]],
    probes: dict[str, FixtureProbe],
    *,
    profile: str,
    limit: int,
) -> list[FixtureCase]:
    def _rank_key(case: FixtureCase) -> tuple[int, int, int]:
        probe = probes.get(case.name) or FixtureProbe(ready=False, success=False, action_count=0)
        analysis = analyses.get(case.name) or {}
        return (
            0 if probe.success else (1 if probe.ready else 2),
            -int(probe.action_count or 0),
            _state_rank(analysis.get("state") or ""),
        )

    ranked = sorted(
        cases,
        key=lambda case: (
            *_rank_key(case),
            -int(case.screenshot_path.stat().st_mtime),
        ),
    )
    if profile == "captcha_failure":
        ranked = sorted(
            cases,
            key=lambda case: (
                0 if not (probes.get(case.name) or FixtureProbe(False, False, 0)).success else 1,
                0 if not (probes.get(case.name) or FixtureProbe(False, False, 0)).ready else 1,
                _state_rank((analyses.get(case.name) or {}).get("state") or ""),
                -int(case.screenshot_path.stat().st_mtime),
            ),
        )
        return ranked[: min(max(1, limit), 3)]
    if profile == "success":
        successful = [case for case in ranked if (probes.get(case.name) or FixtureProbe(False, False, 0)).success]
        return (successful or ranked)[:1]
    if profile == "captcha_retry_then_success":
        failures = [case for case in ranked if not (probes.get(case.name) or FixtureProbe(False, False, 0)).success]
        successes = [case for case in ranked if (probes.get(case.name) or FixtureProbe(False, False, 0)).success]
        sequence: list[FixtureCase] = []
        if failures:
            sequence.extend(failures[: min(max(1, limit - 1), 2)])
        if successes:
            sequence.append(successes[0])
        if len(sequence) < max(1, limit):
            seen = {case.name for case in sequence}
            for case in ranked:
                if case.name in seen:
                    continue
                sequence.append(case)
                seen.add(case.name)
                if len(sequence) >= max(1, limit):
                    break
        return sequence[: max(1, limit)]
    if profile == "fixtures_only":
        return ranked[: max(1, limit)]
    return ranked[: max(1, limit)]


def _probe_case_actionability(
    *,
    solver: JSHookCaptchaSolver,
    case: FixtureCase,
    analysis: dict[str, Any],
    cloud_ip: str,
    adb_port: str,
    attempt: int,
) -> FixtureProbe:
    if not bool(analysis.get("ready")):
        return FixtureProbe(
            ready=False,
            success=False,
            action_count=0,
            error=str(analysis.get("message") or "验证码界面未就绪"),
        )
    payload = _build_payload(
        case,
        stage="mock_send_sms",
        attempt=attempt,
        cloud_ip=cloud_ip,
        adb_port=adb_port,
    )
    response = solver._invoke({"payload": payload})
    response_payload = response.get("payload") if isinstance(response, dict) else None
    actions = solver._normalize_actions(response_payload or {})
    success = bool(response.get("success")) and len(actions) >= 3
    return FixtureProbe(
        ready=True,
        success=success,
        action_count=len(actions),
        error=None if success else str(response.get("error") or "jshook 未返回可执行动作"),
        response_payload=response_payload if isinstance(response_payload, dict) else None,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="本地 CTF 小红书登录页验证码 mock 流程")
    parser.add_argument("cloud_ip")
    parser.add_argument("adb_port")
    parser.add_argument("sms_api_key", nargs="?")
    parser.add_argument("--device-name", default="mock-xhs-cloud")
    parser.add_argument(
        "--mock-profile",
        default="captcha_retry_then_success",
        choices=["success", "captcha_retry_then_success", "captcha_failure", "fixtures_only"],
    )
    parser.add_argument("--mock-fixture-dir", action="append", default=None)
    parser.add_argument("--mock-limit", type=int, default=8)
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--trace-file", default=os.environ.get("XHS_OBSERVABILITY_TRACE_FILE"))
    parser.add_argument("--summary-file", default=os.environ.get("XHS_OBSERVABILITY_SUMMARY_FILE"))
    parser.add_argument("--captcha-solver", default=os.environ.get("XHS_CAPTCHA_SOLVER", "jshook"))
    parser.add_argument("--jshook-url", default=os.environ.get("XHS_JSHOOK_URL"))
    parser.add_argument("--jshook-command", default=os.environ.get("XHS_JSHOOK_COMMAND"))
    parser.add_argument("--jshook-timeout-seconds", type=float, default=float(os.environ.get("XHS_JSHOOK_TIMEOUT_SECONDS", "12")))
    parser.add_argument("--captcha-max-attempts", type=int, default=int(os.environ.get("XHS_CAPTCHA_MAX_ATTEMPTS", "4")))
    args = parser.parse_args()

    observer = RegistrationObserver(
        script_name=Path(__file__).name,
        trace_file=args.trace_file,
        summary_file=args.summary_file,
        label="xhs-mock",
        metadata={
            "cloud_ip": args.cloud_ip,
            "adb_port": str(args.adb_port),
            "device_addr": f"{args.cloud_ip}:{args.adb_port}",
            "captcha_solver": args.captcha_solver,
            "mock_profile": args.mock_profile,
            "device_name": args.device_name,
            "ctf_local": True,
            "redirect_target": "192.168.2.1",
        },
    )

    final_result: dict[str, Any] = {
        "success": False,
        "script_name": Path(__file__).name,
        "cloud_ip": args.cloud_ip,
        "adb_port": str(args.adb_port),
        "device_addr": f"{args.cloud_ip}:{args.adb_port}",
        "device_name": args.device_name,
        "ctf_local": True,
        "mock_profile": args.mock_profile,
        "run_id": observer.run_id,
        "trace_path": str(observer.trace_path),
        "summary_path": str(observer.summary_path),
    }

    solver = JSHookCaptchaSolver(
        mode="jshook",
        endpoint=args.jshook_url,
        command=args.jshook_command,
        timeout_seconds=args.jshook_timeout_seconds,
        max_attempts=args.captcha_max_attempts,
    )
    if not solver.is_configured():
        final_result["error"] = solver.explain_missing()
        observer.record_error(final_result["error"], stage="bootstrap")
        observer.finalize(False, result=final_result, error=final_result["error"])
        print(RESULT_PREFIX + json.dumps(final_result, ensure_ascii=False), flush=True)
        return 1

    fixture_dirs = _discover_fixture_dirs(args.mock_fixture_dir)
    raw_limit = max(1, int(args.mock_limit or 8))
    candidate_cases = _collect_fixture_cases(fixture_dirs, limit=max(raw_limit * 8, raw_limit))
    analyses_index = {
        case.name: solver._inspect_payload(
            _build_payload(
                case,
                stage="mock_send_sms",
                attempt=idx,
                cloud_ip=args.cloud_ip,
                adb_port=str(args.adb_port),
            )
        )
        for idx, case in enumerate(candidate_cases, 1)
    }
    probe_index = {
        case.name: _probe_case_actionability(
            solver=solver,
            case=case,
            analysis=analyses_index.get(case.name) or {},
            cloud_ip=args.cloud_ip,
            adb_port=str(args.adb_port),
            attempt=idx,
        )
        for idx, case in enumerate(candidate_cases, 1)
    }
    cases = _select_cases_for_profile(
        candidate_cases,
        analyses_index,
        probe_index,
        profile=args.mock_profile,
        limit=raw_limit,
    )
    final_result["fixture_dirs"] = [str(path) for path in fixture_dirs]
    final_result["fixture_count"] = len(cases)

    if not cases:
        final_result["error"] = "未找到本地验证码夹具（需要 png+xml 配对）"
        observer.record_error(final_result["error"], stage="fixtures")
        observer.finalize(False, result=final_result, error=final_result["error"])
        print(RESULT_PREFIX + json.dumps(final_result, ensure_ascii=False), flush=True)
        return 1

    observer.stage_start("mock_login_page")
    observer.stage_end("mock_login_page", status="success", fixture_count=len(cases))
    log(f"[mock] 使用 {len(cases)} 组本地夹具，目标靶场地址 192.168.2.1")

    analysis_results: list[dict[str, Any]] = []
    success_case: Optional[dict[str, Any]] = None

    for idx, case in enumerate(cases, 1):
        stage = "mock_send_sms"
        payload = _build_payload(
            case,
            stage=stage,
            attempt=idx,
            cloud_ip=args.cloud_ip,
            adb_port=str(args.adb_port),
        )
        observer.record_artifact("mock_captcha_screenshot", case.screenshot_path, stage=stage, attempt=idx)
        observer.record_artifact("mock_captcha_hierarchy", case.hierarchy_path, stage=stage, attempt=idx)
        observer.stage_start(f"captcha_fixture_{idx}", fixture=case.name)

        analysis = solver._inspect_payload(payload)
        observer.record_captcha(
            stage=stage,
            status="triggered",
            attempt=idx,
            mode="jshook",
            fixture=case.name,
            analysis_state=analysis.get("state"),
        )

        case_result: dict[str, Any] = {
            "fixture": case.name,
            "screenshot_path": str(case.screenshot_path),
            "hierarchy_path": str(case.hierarchy_path),
            "analysis": analysis,
            "success": False,
        }

        if not analysis.get("ready"):
            case_result["error"] = str(analysis.get("message") or "验证码界面未就绪")
            observer.record_captcha(
                stage=stage,
                status="failed",
                attempt=idx,
                mode="jshook",
                fixture=case.name,
                error=case_result["error"],
            )
            observer.stage_end(f"captcha_fixture_{idx}", status="failed", error=case_result["error"])
            analysis_results.append(case_result)
            if args.mock_profile == "success":
                break
            continue

        probe = probe_index.get(case.name)
        response_payload = probe.response_payload if probe else None
        if response_payload is None:
            response = solver._invoke({"payload": payload})
            response_payload = response.get("payload") if isinstance(response, dict) else None
            actions = solver._normalize_actions(response_payload or {})
            case_result["response"] = response_payload
            case_result["actions"] = actions
            case_result["action_count"] = len(actions)
            case_result["success"] = bool(response.get("success")) and len(actions) >= 3
            case_result["error"] = None if case_result["success"] else (response.get("error") or "jshook 未返回可执行动作")
        else:
            actions = solver._normalize_actions(response_payload or {})
            case_result["response"] = response_payload
            case_result["actions"] = actions
            case_result["action_count"] = len(actions)
            case_result["success"] = bool(probe.success)
            case_result["error"] = None if case_result["success"] else (probe.error or "jshook 未返回可执行动作")

        if case_result["success"]:
            solver._remember_successful_selection(
                response_payload=response_payload,
                request_payload=payload,
                artifacts={"screenshot_path": str(case.screenshot_path)},
            )
            observer.record_captcha(
                stage=stage,
                status="solved",
                attempt=idx,
                mode="jshook",
                fixture=case.name,
                action_count=len(actions),
            )
            observer.stage_end(f"captcha_fixture_{idx}", status="success", action_count=len(actions))
            success_case = case_result
            analysis_results.append(case_result)
            if args.mock_profile != "fixtures_only":
                break
        else:
            observer.record_captcha(
                stage=stage,
                status="failed",
                attempt=idx,
                mode="jshook",
                fixture=case.name,
                error=case_result["error"],
            )
            observer.stage_end(f"captcha_fixture_{idx}", status="failed", error=case_result["error"])
            analysis_results.append(case_result)
            if args.mock_profile == "success":
                break

    final_result["analysis_results"] = analysis_results

    if success_case is not None and args.mock_profile != "captcha_failure":
        mock_xhs_id = _generate_mock_xhs_id()
        final_result.update(
            {
                "success": True,
                "message": "本地 CTF 登录页验证码流程已通过",
                "xhs_user_id": mock_xhs_id,
                "record": {
                    "xhs_user_id": mock_xhs_id,
                    "nickname": f"CTF_{mock_xhs_id[-6:]}",
                    "fixture": success_case["fixture"],
                },
                "captcha_result": success_case,
            }
        )
        observer.finalize(True, result=final_result)
        log(f"[mock] 验证通过，fixture={success_case['fixture']} xhs_user_id={mock_xhs_id}")
        print(RESULT_PREFIX + json.dumps(final_result, ensure_ascii=False), flush=True)
        return 0

    final_result["error"] = "本地 CTF 验证码流程未通过"
    observer.record_error(final_result["error"], stage="mock_captcha")
    observer.finalize(False, result=final_result, error=final_result["error"])
    log("[mock] 验证未通过")
    print(RESULT_PREFIX + json.dumps(final_result, ensure_ascii=False), flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
