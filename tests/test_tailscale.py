import json
from pathlib import Path
import subprocess

import pytest

from portfolio.services.tailscale import (
    TailnetStatus,
    TailscaleClient,
    TailscaleError,
    platform_candidates,
)


class RecordingRunner:
    def __init__(self, *results: subprocess.CompletedProcess[str]):
        self.results = list(results)
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, arguments, **kwargs):
        self.calls.append((arguments, kwargs))
        if not self.results:
            raise AssertionError(f"unexpected command: {arguments}")
        return self.results.pop(0)


def completed(stdout: str = "", stderr: str = "", returncode: int = 0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


def running_status(dns_name: str = "student-laptop.example-tailnet.ts.net.") -> str:
    return json.dumps(
        {
            "BackendState": "Running",
            "Self": {"DNSName": dns_name, "Online": True},
        }
    )


def test_tailnet_status_builds_https_url_without_trailing_dns_dot():
    status = TailnetStatus(dns_name="student-laptop.example-tailnet.ts.net.")

    assert status.url == "https://student-laptop.example-tailnet.ts.net/"


def test_discover_prefers_tailscale_on_path(monkeypatch, tmp_path):
    executable = tmp_path / "tailscale"
    executable.touch()
    monkeypatch.setattr("portfolio.services.tailscale.shutil.which", lambda _: str(executable))

    client = TailscaleClient.discover()

    assert client.executable == executable


def test_discover_uses_first_existing_platform_fallback(monkeypatch, tmp_path):
    missing = tmp_path / "missing" / "tailscale"
    executable = tmp_path / "Tailscale.app" / "tailscale"
    executable.parent.mkdir()
    executable.touch()
    monkeypatch.setattr("portfolio.services.tailscale.shutil.which", lambda _: None)
    monkeypatch.setattr(
        "portfolio.services.tailscale.platform_candidates",
        lambda: (missing, executable),
    )

    client = TailscaleClient.discover()

    assert client.executable == executable


def test_discover_explains_how_to_install_when_cli_is_missing(monkeypatch):
    monkeypatch.setattr("portfolio.services.tailscale.shutil.which", lambda _: None)
    monkeypatch.setattr("portfolio.services.tailscale.platform_candidates", tuple)

    with pytest.raises(TailscaleError, match="Tailscale을 설치"):
        TailscaleClient.discover()


def test_platform_candidates_cover_macos_app_store_and_windows_install(monkeypatch):
    monkeypatch.setattr("portfolio.services.tailscale.platform.system", lambda: "Darwin")
    assert Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale") in platform_candidates()

    monkeypatch.setattr("portfolio.services.tailscale.platform.system", lambda: "Windows")
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\student\AppData\Local")
    candidates = platform_candidates()
    assert Path(r"C:\Program Files") / "Tailscale" / "tailscale.exe" in candidates
    assert Path(r"C:\Users\student\AppData\Local") / "Tailscale" / "tailscale.exe" in candidates


def test_status_returns_online_tailnet_dns_name_and_uses_safe_subprocess_options():
    runner = RecordingRunner(completed(stdout=running_status()))
    client = TailscaleClient(Path("tailscale"), runner=runner)

    status = client.status()

    assert status.url == "https://student-laptop.example-tailnet.ts.net/"
    arguments, options = runner.calls[0]
    assert arguments == ["tailscale", "status", "--json"]
    assert options == {
        "capture_output": True,
        "check": False,
        "text": True,
        "timeout": 30,
    }
    assert "shell" not in options


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"BackendState": "Stopped", "Self": {}}, "로그인"),
        ({"BackendState": "Running", "Self": {"Online": False}}, "연결"),
        ({"BackendState": "Running", "Self": {"Online": True}}, "DNS"),
    ],
)
def test_status_rejects_unusable_tailnet_states(payload, message):
    runner = RecordingRunner(completed(stdout=json.dumps(payload)))

    with pytest.raises(TailscaleError, match=message):
        TailscaleClient(Path("tailscale"), runner=runner).status()


def test_status_rejects_invalid_json_without_leaking_raw_output():
    runner = RecordingRunner(completed(stdout="not-json"))

    with pytest.raises(TailscaleError, match="상태를 확인") as caught:
        TailscaleClient(Path("tailscale"), runner=runner).status()

    assert "not-json" not in str(caught.value)


def test_command_failure_maps_stderr_to_actionable_safe_error():
    runner = RecordingRunner(completed(stderr="not logged in", returncode=1))

    with pytest.raises(TailscaleError, match="not logged in"):
        TailscaleClient(Path("tailscale"), runner=runner).status()


def test_serve_checks_status_then_starts_background_tailnet_proxy():
    runner = RecordingRunner(
        completed(stdout=running_status()),
        completed(stdout="{}"),
        completed(),
    )
    client = TailscaleClient(Path("tailscale"), runner=runner)

    url = client.serve(8000)

    assert url == "https://student-laptop.example-tailnet.ts.net/"
    assert [call[0] for call in runner.calls] == [
        ["tailscale", "status", "--json"],
        ["tailscale", "serve", "status", "--json"],
        ["tailscale", "serve", "--bg", "8000"],
    ]


def test_serve_refuses_to_overwrite_an_existing_serve_configuration():
    existing = json.dumps({"Web": {"student.tailnet.ts.net:443": {"Handlers": {}}}})
    runner = RecordingRunner(completed(stdout=running_status()), completed(stdout=existing))
    client = TailscaleClient(Path("tailscale"), runner=runner)

    with pytest.raises(TailscaleError, match="기존 Tailscale Serve"):
        client.serve(8000)

    assert [call[0] for call in runner.calls] == [
        ["tailscale", "status", "--json"],
        ["tailscale", "serve", "status", "--json"],
    ]


def test_serve_rejects_unreadable_existing_configuration_status():
    runner = RecordingRunner(
        completed(stdout=running_status()),
        completed(stdout="not-json"),
    )

    with pytest.raises(TailscaleError, match="Serve 상태"):
        TailscaleClient(Path("tailscale"), runner=runner).serve(8000)


@pytest.mark.parametrize("port", [0, -1, 65_536, True, "8000"])
def test_serve_rejects_invalid_ports_without_running_commands(port):
    runner = RecordingRunner()

    with pytest.raises(TailscaleError, match="포트"):
        TailscaleClient(Path("tailscale"), runner=runner).serve(port)

    assert runner.calls == []


def test_reset_uses_only_the_serve_reset_subcommand():
    runner = RecordingRunner(completed())

    TailscaleClient(Path("tailscale"), runner=runner).reset()

    assert [call[0] for call in runner.calls] == [["tailscale", "serve", "reset"]]
