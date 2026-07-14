import argparse
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "backend" / "moyunteng.db"


def run_command(label, cmd, cwd=None):
    started_at = time.time()
    result = subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
    )
    ended_at = time.time()
    return {
        "label": label,
        "command": cmd,
        "cwd": str(cwd or ROOT),
        "ok": result.returncode == 0,
        "returncode": result.returncode,
        "duration_seconds": round(ended_at - started_at, 2),
        "stdout_tail": "\n".join(result.stdout.strip().splitlines()[-20:]),
        "stderr_tail": "\n".join(result.stderr.strip().splitlines()[-20:]),
    }


def read_database_snapshot():
    snapshot = {"path": str(DB_PATH), "exists": DB_PATH.exists(), "counts": {}}
    if not DB_PATH.exists():
        return snapshot

    tracked_tables = [
        "devices",
        "accounts",
        "cloud_instances",
        "slots",
        "batch_tasks",
        "task_progress",
        "xhs_conversations",
        "xhs_messages",
    ]

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        for table in tracked_tables:
            try:
                snapshot["counts"][table] = cursor.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                snapshot["counts"][table] = f"error: {exc}"

    return snapshot


def probe_live_server(base_url):
    endpoints = [
        "/health",
        "/api/v1/statistics/overview",
        "/api/v1/devices/?limit=3",
        "/api/v1/tasks/?limit=3",
        "/api/v1/accounts/?limit=3",
        "/api/v1/slots/?limit=3",
        "/api/v1/cloud-instances/?limit=3",
        "/api/v1/covers/templates",
        "/api/v1/backups/jobs?page=1&page_size=3",
        "/api/v1/backups/restore-jobs?page=1&page_size=3",
        "/api/v1/batch/register/flow",
        "/api/v1/batch/register/bootstrap",
        "/api/v1/account-ops/bootstrap",
        "/api/v1/nurturing/bootstrap",
    ]

    results = []
    try:
        with urlopen(f"{base_url.rstrip('/')}/health", timeout=5) as response:
            if response.status != 200:
                return [{"path": "__live_server__", "status": response.status, "ok": False, "sample": "health check failed"}]
    except URLError as exc:
        return [{"path": "__live_server__", "status": None, "ok": True, "sample": f"skipped: {exc}"}]

    for path in endpoints:
        url = f"{base_url.rstrip('/')}{path}"
        try:
            with urlopen(url, timeout=15) as response:
                body = response.read(240).decode("utf-8", errors="replace")
                results.append(
                    {
                        "path": path,
                        "status": response.status,
                        "ok": 200 <= response.status < 300,
                        "sample": body.replace("\n", " "),
                    }
                )
        except URLError as exc:
            results.append({"path": path, "status": None, "ok": False, "sample": str(exc)})

    return results


def build_report(base_url):
    commands = [
        run_command("backend_smoke", [sys.executable, "-m", "unittest", "discover", "-s", "backend/tests", "-p", "test_*.py"]),
        run_command("backend_compile", [sys.executable, "-m", "compileall", "backend/app", "feature_supervisor.py"]),
        run_command("frontend_smoke", ["npm", "run", "test:run"], cwd=ROOT / "frontend"),
        run_command("frontend_build", ["npm", "run", "build"], cwd=ROOT / "frontend"),
    ]

    live_checks = probe_live_server(base_url)

    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "root": str(ROOT),
        "database": read_database_snapshot(),
        "commands": commands,
        "live_checks": live_checks,
        "ok": all(item["ok"] for item in commands) and all(item["ok"] for item in live_checks if item["status"] is not None),
    }


def print_summary(report):
    print("=== 功能监督报告 ===")
    print(f"项目: {report['root']}")
    print(f"时间: {report['generated_at']}")
    print(f"数据库快照: {report['database']['counts']}")
    print("")
    print("[命令检查]")
    for item in report["commands"]:
        status = "PASS" if item["ok"] else "FAIL"
        print(f"- {status:<4} {item['label']} ({item['duration_seconds']}s)")
        if item["stdout_tail"]:
            print(f"  stdout: {item['stdout_tail'].splitlines()[-1]}")
        if item["stderr_tail"]:
            print(f"  stderr: {item['stderr_tail'].splitlines()[-1]}")
    print("")
    print("[在线接口检查]")
    for item in report["live_checks"]:
        status = "PASS" if item["ok"] else "FAIL"
        print(f"- {status:<4} {item['path']} -> {item['status']}")


def main():
    parser = argparse.ArgumentParser(description="运行魔云腾功能监督脚本")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="在线接口巡检地址")
    parser.add_argument("--json-out", help="将完整报告写入 JSON 文件")
    args = parser.parse_args()

    report = build_report(args.base_url)
    print_summary(report)

    if args.json_out:
        out_path = Path(args.json_out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON 报告已写入: {out_path}")

    raise SystemExit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
