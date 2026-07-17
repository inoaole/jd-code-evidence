from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from typing import Any


Runner = Callable[..., subprocess.CompletedProcess[str]]


class TailscaleError(RuntimeError):
    """An actionable Tailscale setup or command failure safe to show to students."""


@dataclass(frozen=True)
class TailnetStatus:
    dns_name: str

    @property
    def url(self) -> str:
        return f"https://{self.dns_name.rstrip('.')}/"


def platform_candidates() -> tuple[Path, ...]:
    system = platform.system()
    if system == "Darwin":
        return (Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale"),)
    if system == "Windows":
        roots = [os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")]
        return tuple(Path(root) / "Tailscale" / "tailscale.exe" for root in roots if root)
    return ()


class TailscaleClient:
    def __init__(self, executable: Path, *, runner: Runner = subprocess.run):
        self.executable = Path(executable)
        self.runner = runner

    @classmethod
    def discover(cls) -> "TailscaleClient":
        executable = shutil.which("tailscale")
        if executable:
            return cls(Path(executable))
        for candidate in platform_candidates():
            if candidate.is_file():
                return cls(candidate)
        raise TailscaleError(
            "Tailscale을 설치하고 로그인한 뒤 다시 실행해주세요. "
            "설치 후 터미널을 새로 열어야 할 수 있습니다."
        )

    def _run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        try:
            completed = self.runner(
                [str(self.executable), *arguments],
                capture_output=True,
                check=False,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise TailscaleError("Tailscale 명령을 실행하지 못했습니다.") from error
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "알 수 없는 오류").strip()[:500]
            raise TailscaleError(f"Tailscale 명령을 실행하지 못했습니다: {detail}")
        return completed

    def status(self) -> TailnetStatus:
        completed = self._run("status", "--json")
        try:
            payload: Any = json.loads(completed.stdout)
        except (json.JSONDecodeError, TypeError) as error:
            raise TailscaleError("Tailscale 상태를 확인하지 못했습니다.") from error
        if not isinstance(payload, dict):
            raise TailscaleError("Tailscale 상태를 확인하지 못했습니다.")
        if payload.get("BackendState") != "Running":
            raise TailscaleError("Tailscale 앱을 열고 로그인해주세요.")
        device = payload.get("Self")
        if not isinstance(device, dict) or device.get("Online") is not True:
            raise TailscaleError("이 컴퓨터의 Tailscale 연결을 켜주세요.")
        dns_name = device.get("DNSName")
        if not isinstance(dns_name, str) or not dns_name.strip():
            raise TailscaleError("Tailscale DNS 이름을 확인하지 못했습니다.")
        return TailnetStatus(dns_name=dns_name.strip())

    def serve(self, port: int) -> str:
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65_535:
            raise TailscaleError("포트는 1부터 65535 사이의 숫자여야 합니다.")
        status = self.status()
        completed = self._run("serve", "status", "--json")
        try:
            serve_status: Any = json.loads(completed.stdout)
        except (json.JSONDecodeError, TypeError) as error:
            raise TailscaleError("Tailscale Serve 상태를 확인하지 못했습니다.") from error
        if not isinstance(serve_status, dict):
            raise TailscaleError("Tailscale Serve 상태를 확인하지 못했습니다.")
        if serve_status:
            raise TailscaleError(
                "기존 Tailscale Serve 설정이 있어 덮어쓰지 않았습니다. "
                "기존 서비스를 먼저 정리하거나 다른 컴퓨터에서 실습해주세요."
            )
        self._run("serve", "--bg", str(port))
        return status.url

    def reset(self) -> None:
        self._run("serve", "reset")
