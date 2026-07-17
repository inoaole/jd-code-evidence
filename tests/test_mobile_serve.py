from collections.abc import Callable
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
import pytest

from portfolio.management.commands.mobile_serve import (
    MobileServer,
    ensure_port_available,
    terminate_process,
    wait_until_port_ready,
)
from portfolio.services.tailscale import TailscaleError


ROOT = Path(__file__).resolve().parents[1]


class FakeProcess:
    def __init__(self, *, returncode=None, wait_returncode=0):
        self.returncode = returncode
        self.wait_returncode = wait_returncode
        self.terminate_count = 0
        self.kill_count = 0
        self.wait_calls: list[float | None] = []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        if timeout is None:
            return self.wait_returncode
        self.returncode = self.wait_returncode
        return self.wait_returncode

    def terminate(self):
        self.terminate_count += 1

    def kill(self):
        self.kill_count += 1


class FakeTailscale:
    def __init__(self, *, url="https://student-laptop.example-tailnet.ts.net/"):
        self.url = url
        self.served_ports: list[int] = []
        self.reset_count = 0
        self.serve_error: TailscaleError | None = None

    def serve(self, port: int) -> str:
        self.served_ports.append(port)
        if self.serve_error:
            raise self.serve_error
        return self.url

    def reset(self) -> None:
        self.reset_count += 1


class ProcessFactory:
    def __init__(self, process: FakeProcess):
        self.process = process
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, arguments, **kwargs):
        self.calls.append((arguments, kwargs))
        return self.process


def build_server(
    *,
    process: FakeProcess | None = None,
    tailscale: FakeTailscale | None = None,
    readiness_probe: Callable | None = None,
):
    process = process or FakeProcess()
    tailscale = tailscale or FakeTailscale()
    process_factory = ProcessFactory(process)
    output: list[str] = []
    server = MobileServer(
        port=8000,
        tailscale=tailscale,
        process_factory=process_factory,
        readiness_probe=readiness_probe or (lambda *_: None),
        port_check=lambda _: None,
        output=output.append,
    )
    return server, process, tailscale, process_factory, output


def test_mobile_server_starts_local_django_then_serve_and_cleans_up():
    server, process, tailscale, process_factory, output = build_server()

    server.run()

    arguments, options = process_factory.calls[0]
    assert arguments[-3:] == ["runserver", "127.0.0.1:8000", "--noreload"]
    assert options["cwd"] == ROOT
    assert tailscale.served_ports == [8000]
    assert tailscale.reset_count == 1
    assert process.terminate_count == 1
    assert any(tailscale.url in line for line in output)
    assert any("휴대폰" in line for line in output)


def test_mobile_server_turns_keyboard_interrupt_into_normal_cleanup():
    process = FakeProcess()

    def interrupted_wait(timeout=None):
        if timeout is None:
            raise KeyboardInterrupt
        process.returncode = 0
        return 0

    process.wait = interrupted_wait
    server, process, tailscale, _, output = build_server(process=process)

    server.run()

    assert tailscale.reset_count == 1
    assert process.terminate_count == 1
    assert any("종료" in line for line in output)


def test_mobile_server_does_not_reset_when_serve_never_started():
    tailscale = FakeTailscale()
    tailscale.serve_error = TailscaleError("HTTPS 기능 승인이 필요합니다")
    server, process, tailscale, _, _ = build_server(tailscale=tailscale)

    with pytest.raises(CommandError, match="승인"):
        server.run()

    assert tailscale.reset_count == 0
    assert process.terminate_count == 1


def test_mobile_server_reports_django_exit_before_opening_serve():
    process = FakeProcess(returncode=2)

    def probe(_, __, candidate):
        if candidate.poll() is not None:
            raise CommandError("Django 서버가 시작 중 종료되었습니다")

    server, process, tailscale, _, _ = build_server(
        process=process,
        readiness_probe=probe,
    )

    with pytest.raises(CommandError, match="시작 중 종료"):
        server.run()

    assert tailscale.served_ports == []
    assert tailscale.reset_count == 0


def test_ensure_port_available_rejects_port_that_cannot_bind():
    class OccupiedSocket:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def bind(self, _):
            raise OSError("address in use")

    with pytest.raises(CommandError, match="8000"):
        ensure_port_available(8000, socket_factory=OccupiedSocket)


def test_wait_until_port_ready_stops_when_socket_connects():
    attempts = []

    class Connection:
        def close(self):
            attempts.append("closed")

    def connector(address, timeout):
        attempts.append((address, timeout))
        return Connection()

    wait_until_port_ready(
        "127.0.0.1",
        8000,
        FakeProcess(),
        connector=connector,
        sleeper=lambda _: None,
    )

    assert attempts == [(('127.0.0.1', 8000), 0.2), "closed"]


def test_wait_until_port_ready_rejects_early_process_exit():
    with pytest.raises(CommandError, match="Django 서버"):
        wait_until_port_ready(
            "127.0.0.1",
            8000,
            FakeProcess(returncode=1),
            connector=lambda *_args, **_kwargs: None,
            sleeper=lambda _: None,
        )


def test_terminate_process_kills_only_after_graceful_timeout(monkeypatch):
    process = FakeProcess()

    def wait(timeout=None):
        if timeout == 5:
            raise TimeoutError
        process.returncode = 0
        return 0

    process.wait = wait
    monkeypatch.setattr(
        "portfolio.management.commands.mobile_serve.subprocess.TimeoutExpired",
        TimeoutError,
    )

    terminate_process(process)

    assert process.terminate_count == 1
    assert process.kill_count == 1


def test_management_command_rejects_out_of_range_port_before_discovery():
    with pytest.raises(CommandError, match="1부터 65535"):
        call_command("mobile_serve", port=70_000, stdout=StringIO())
