import shlex
import subprocess
from dataclasses import dataclass
from typing import Any, Optional

from app.config import get_settings


class RedroidDirectError(RuntimeError):
    pass


@dataclass(frozen=True)
class RedroidDirectDevice:
    container_name: str
    host_ip: str
    image: str = ""
    status: str = "unknown"
    running: bool = False

    def to_payload(self, *, label: str, index: int) -> dict[str, Any]:
        display_name = label if index <= 1 else f"{label} {index}"
        return {
            "id": f"redroid:{self.container_name}",
            "name": display_name,
            "container_name": self.container_name,
            "host_ip": self.host_ip,
            "ip_address": self.host_ip,
            "image": self.image,
            "status": "running" if self.running else "empty",
            "slot_label": "redroid",
            "group_label": f"自建云机 {self.host_ip}",
            "account_label": "自建云机",
            "api_version": "redroid-direct",
            "redroid_direct": True,
            "raw_status": self.status,
        }


def _split_names(value: str) -> list[str]:
    names: list[str] = []
    for item in str(value or "").replace("\n", ",").split(","):
        name = item.strip()
        if name and name not in names:
            names.append(name)
    return names


class RedroidDirectControlService:
    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "MYT_REDROID_DIRECT_ENABLED", False))

    @property
    def host_ip(self) -> str:
        return str(getattr(self.settings, "MYT_REDROID_HOST_IP", "") or "").strip()

    def list_devices(self) -> list[dict[str, Any]]:
        if not self.enabled or not self.host_ip:
            return []

        configured_names = _split_names(getattr(self.settings, "MYT_REDROID_CONTAINER_NAMES", ""))
        devices = [self._inspect_container(name) for name in configured_names] if configured_names else self._discover_containers()
        label = str(getattr(self.settings, "MYT_REDROID_DEVICE_LABEL", "") or "自建 redroid 云机").strip()
        return [device.to_payload(label=label, index=index + 1) for index, device in enumerate(devices)]

    def screenshot(self, container_name: str) -> bytes:
        output = self._docker_exec(container_name, "screencap -p", timeout=self._command_timeout(10.0))
        signature = b"\x89PNG\r\n\x1a\n"
        offset = output.find(signature)
        if offset < 0:
            preview = output[:160].decode("utf-8", errors="replace")
            raise RedroidDirectError(f"redroid screenshot did not return PNG: {preview}")
        return output[offset:]

    def tap(self, container_name: str, x: int, y: int) -> None:
        self._docker_exec(container_name, f"input tap {int(x)} {int(y)}")

    def swipe(self, container_name: str, x1: int, y1: int, x2: int, y2: int, duration: int) -> None:
        self._docker_exec(
            container_name,
            f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {max(0, int(duration))}",
        )

    def keyevent(self, container_name: str, keycode: int) -> None:
        self._docker_exec(container_name, f"input keyevent {int(keycode)}")

    def input_text(self, container_name: str, text: str) -> None:
        normalized = str(text or "").replace(" ", "%s")
        self._docker_exec(container_name, f"input text {shlex.quote(normalized)}")

    def _inspect_container(self, container_name: str) -> RedroidDirectDevice:
        safe_name = self._validate_container_name(container_name)
        template = "{{.Name}}\t{{.Config.Image}}\t{{.State.Running}}\t{{.State.Status}}"
        command = f"docker inspect --format {shlex.quote(template)} {shlex.quote(safe_name)}"
        try:
            stdout = self._run_remote(self._sudo(command), timeout=self._command_timeout(6.0)).decode("utf-8", errors="replace")
        except RedroidDirectError as exc:
            return RedroidDirectDevice(container_name=safe_name, host_ip=self.host_ip, status=str(exc), running=False)

        line = stdout.strip().splitlines()[-1] if stdout.strip() else ""
        name, image, running, status = (line.split("\t") + ["", "", "", ""])[:4]
        return RedroidDirectDevice(
            container_name=(name.lstrip("/") or safe_name),
            host_ip=self.host_ip,
            image=image,
            status=status or "unknown",
            running=running.lower() == "true",
        )

    def _discover_containers(self) -> list[RedroidDirectDevice]:
        command = "docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}'"
        stdout = self._run_remote(self._sudo(command), timeout=self._command_timeout(6.0)).decode("utf-8", errors="replace")
        devices: list[RedroidDirectDevice] = []
        for line in stdout.splitlines():
            name, image, status = (line.split("\t") + ["", "", ""])[:3]
            if not name:
                continue
            if "redroid" not in name.lower() and "redroid" not in image.lower():
                continue
            devices.append(
                RedroidDirectDevice(
                    container_name=name,
                    host_ip=self.host_ip,
                    image=image,
                    status=status,
                    running=True,
                )
            )
        return devices

    def _docker_exec(self, container_name: str, android_command: str, *, timeout: Optional[float] = None) -> bytes:
        safe_name = self._validate_container_name(container_name)
        remote_command = (
            f"docker exec {shlex.quote(safe_name)} sh -lc {shlex.quote(str(android_command or '').strip())}"
        )
        return self._run_remote(self._sudo(remote_command), timeout=timeout or self._command_timeout(8.0))

    def _run_remote(self, remote_command: str, *, timeout: float) -> bytes:
        command = self._ssh_base() + [remote_command]
        try:
            result = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise RedroidDirectError("sshpass/ssh not found, cannot connect to redroid host") from exc
        except subprocess.TimeoutExpired as exc:
            raise RedroidDirectError("redroid host command timed out") from exc

        if result.returncode != 0:
            message = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
            raise RedroidDirectError(message or f"redroid host command failed: {result.returncode}")
        return result.stdout

    def _ssh_base(self) -> list[str]:
        password = str(getattr(self.settings, "MYT_REDROID_SSH_PASSWORD", "") or "")
        user = str(getattr(self.settings, "MYT_REDROID_SSH_USER", "") or "user").strip()
        port = int(getattr(self.settings, "MYT_REDROID_SSH_PORT", 22) or 22)
        timeout = float(getattr(self.settings, "MYT_REDROID_SSH_CONNECT_TIMEOUT_SECONDS", 5.0) or 5.0)
        command: list[str] = []
        if password:
            command.extend(["sshpass", "-p", password])
        command.extend(
            [
                "ssh",
                "-q",
                "-p",
                str(port),
                "-o",
                "PreferredAuthentications=password",
                "-o",
                "PubkeyAuthentication=no" if password else "PubkeyAuthentication=yes",
                "-o",
                "UserKnownHostsFile=/dev/null",
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                f"ConnectTimeout={max(1, int(timeout))}",
                f"{user}@{self.host_ip}",
            ]
        )
        return command

    def _sudo(self, command: str) -> str:
        sudo_password = str(getattr(self.settings, "MYT_REDROID_SUDO_PASSWORD", "") or "")
        if not sudo_password:
            return command
        return f"printf '%s\\n' {shlex.quote(sudo_password)} | sudo -S -p '' {command}"

    def _command_timeout(self, fallback: float) -> float:
        return float(getattr(self.settings, "MYT_REDROID_COMMAND_TIMEOUT_SECONDS", fallback) or fallback)

    @staticmethod
    def _validate_container_name(container_name: str) -> str:
        name = str(container_name or "").strip()
        if not name or any(char in name for char in " \t\r\n/"):
            raise RedroidDirectError("invalid redroid container name")
        return name
