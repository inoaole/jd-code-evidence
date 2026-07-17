from collections.abc import Callable
from pathlib import Path
import socket
import subprocess
import sys
import time
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from portfolio.services.tailscale import TailscaleClient, TailscaleError


BASE_DIR = Path(__file__).resolve().parents[3]
ProcessFactory = Callable[..., Any]
ReadinessProbe = Callable[[str, int, Any], None]


def ensure_port_available(
    port: int,
    *,
    socket_factory: Callable[..., Any] = socket.socket,
) -> None:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65_535:
        raise CommandError("포트는 1부터 65535 사이의 숫자여야 합니다.")
    try:
        with socket_factory(socket.AF_INET, socket.SOCK_STREAM) as candidate:
            candidate.bind(("127.0.0.1", port))
    except OSError as error:
        raise CommandError(
            f"포트 {port}을 이미 사용 중입니다. 기존 서버를 Ctrl+C로 종료해주세요."
        ) from error


def wait_until_port_ready(
    host: str,
    port: int,
    process: Any,
    *,
    connector: Callable[..., Any] = socket.create_connection,
    sleeper: Callable[[float], None] = time.sleep,
    timeout: float = 10,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise CommandError("Django 서버가 시작 중 종료되었습니다. 위 오류를 확인해주세요.")
        try:
            connection = connector((host, port), timeout=0.2)
        except OSError:
            sleeper(0.05)
            continue
        connection.close()
        return
    raise CommandError("Django 서버가 10초 안에 시작되지 않았습니다.")


def terminate_process(process: Any) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class MobileServer:
    def __init__(
        self,
        *,
        port: int,
        tailscale: TailscaleClient,
        process_factory: ProcessFactory = subprocess.Popen,
        readiness_probe: ReadinessProbe = wait_until_port_ready,
        port_check: Callable[[int], None] = ensure_port_available,
        output: Callable[[str], None] = print,
    ):
        self.port = port
        self.tailscale = tailscale
        self.process_factory = process_factory
        self.readiness_probe = readiness_probe
        self.port_check = port_check
        self.output = output

    def _start_django(self):
        return self.process_factory(
            [
                sys.executable,
                str(BASE_DIR / "manage.py"),
                "runserver",
                f"127.0.0.1:{self.port}",
                "--noreload",
            ],
            cwd=BASE_DIR,
        )

    def run(self) -> None:
        self.port_check(self.port)
        process = self._start_django()
        serve_started = False
        try:
            self.readiness_probe("127.0.0.1", self.port, process)
            url = self.tailscale.serve(self.port)
            serve_started = True
            self.output("")
            self.output("Tailscale 모바일 챗봇이 준비되었습니다.")
            self.output(f"휴대폰에서 열기: {url}")
            self.output("컴퓨터와 휴대폰의 Tailscale 계정이 같아야 합니다.")
            self.output("종료하려면 이 터미널에서 Ctrl+C를 누르세요.")
            returncode = process.wait()
            if returncode:
                raise CommandError(f"Django 서버가 오류 코드 {returncode}로 종료되었습니다.")
        except KeyboardInterrupt:
            self.output("\n모바일 서버를 종료합니다.")
        except TailscaleError as error:
            raise CommandError(str(error)) from error
        finally:
            if serve_started:
                try:
                    self.tailscale.reset()
                except TailscaleError as error:
                    self.output(f"Tailscale Serve 정리 실패: {error}")
            terminate_process(process)


class Command(BaseCommand):
    help = "Django 챗봇을 Tailscale HTTPS 주소로 열어 휴대폰에서 사용합니다."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--port", type=int, default=8000, help="Django 로컬 포트")

    def handle(self, *args, **options) -> None:
        port = options["port"]
        ensure_port_available(port)
        try:
            tailscale = TailscaleClient.discover()
        except TailscaleError as error:
            raise CommandError(str(error)) from error
        MobileServer(port=port, tailscale=tailscale, output=self.stdout.write).run()
