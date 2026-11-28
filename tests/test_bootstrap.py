import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import Mock, patch

from django.conf import settings as django_settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client, override_settings
from django.urls import reverse


ROOT = Path(__file__).resolve().parents[1]
LEGACY_SECRET_KEY = "local-workshop-only-not-for-deployment"


def test_index_page_boots(client):
    response = client.get(reverse("portfolio:index"))

    assert response.status_code == 200
    assert b'data-testid="portfolio-workspace"' in response.content


def test_local_settings_do_not_accept_wildcard_hosts(settings):
    assert "*" not in settings.ALLOWED_HOSTS
    assert settings.SESSION_ENGINE == "django.contrib.sessions.backends.signed_cookies"


def test_django_uses_a_strong_installation_secret_instead_of_the_public_legacy_key(settings):
    assert settings.SECRET_KEY != LEGACY_SECRET_KEY
    assert len(settings.SECRET_KEY) >= 50
    assert len(set(settings.SECRET_KEY)) >= 5


def test_public_legacy_key_cannot_forge_a_pending_repository_confirmation():
    pending = {
        "url": "https://github.com/other/project",
        "repository": "other/project",
        "commit_sha": "next-commit",
        "private": False,
        "expected_active": None,
    }
    with override_settings(SECRET_KEY=LEGACY_SECRET_KEY):
        legacy_session = SessionStore()
        legacy_session.update(
            {
                "conversation_state": "waiting_for_replace_confirmation",
                "pending_repository": pending,
            }
        )
        forged_cookie = legacy_session._get_session_key()

    client = Client()
    client.cookies[django_settings.SESSION_COOKIE_NAME] = forged_cookie
    store = Mock()
    store.active_repository.return_value = None
    public_settings = Mock()
    public_settings.public_status.return_value = {
        "github": "configured",
        "upstage": "configured",
        "chroma": "empty",
    }
    with (
        patch("portfolio.views.get_vector_store", return_value=store),
        patch("portfolio.views.get_settings", return_value=public_settings),
    ):
        response = client.get(reverse("portfolio:session"))

    assert response.status_code == 200
    assert response.json()["kind"] == "message"
    assert response.json()["conversation_state"] == "waiting_for_repository"
    assert "pending_repository" not in client.session


def test_only_local_hosts_are_allowed(client):
    assert client.get("/", HTTP_HOST="localhost").status_code == 200
    assert client.get("/", HTTP_HOST="student-laptop.example-tailnet.ts.net").status_code == 400
    assert client.get("/", HTTP_HOST="attacker.example.com").status_code == 400


def test_forwarded_proto_header_is_not_trusted(settings):
    assert settings.SECURE_PROXY_SSL_HEADER is None


def test_fresh_project_creates_sqlite_parent_before_connecting(tmp_path):
    project = tmp_path / "fresh-project"
    project.mkdir()
    shutil.copytree(ROOT / "config", project / "config")
    shutil.copytree(ROOT / "portfolio", project / "portfolio")
    database_parent = project / ".workshop"
    assert not database_parent.exists()

    script = """
import django
django.setup()
from django.db import connection
connection.ensure_connection()
print(connection.settings_dict["NAME"])
"""
    environment = os.environ.copy()
    environment["DJANGO_SETTINGS_MODULE"] = "config.settings"
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == str(database_parent / "django.sqlite3")
    assert database_parent.is_dir()


def test_fresh_project_persists_one_private_secret_across_process_restarts(tmp_path):
    project = tmp_path / "fresh-project"
    project.mkdir()
    shutil.copytree(ROOT / "config", project / "config")
    key_path = project / ".workshop" / "django-secret-key"
    environment = os.environ.copy()
    environment.pop("DJANGO_SECRET_KEY", None)
    environment["DJANGO_SETTINGS_MODULE"] = "config.settings"
    script = """
import hashlib
from django.conf import settings
print(hashlib.sha256(settings.SECRET_KEY.encode()).hexdigest())
"""

    first = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    second = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert first.stdout.strip() == second.stdout.strip()
    assert first.stdout.strip() != hashlib.sha256(LEGACY_SECRET_KEY.encode()).hexdigest()
    assert (
        hashlib.sha256(key_path.read_bytes()).hexdigest()
        == first.stdout.strip()
    )
    assert key_path.stat().st_mode & 0o777 == 0o600


def test_fresh_project_accepts_a_strong_dotenv_override_without_creating_a_key_file(
    tmp_path,
):
    project = tmp_path / "fresh-project"
    project.mkdir()
    shutil.copytree(ROOT / "config", project / "config")
    strong_secret = "dotenv-test-secret-" + "aB3_-" * 12
    (project / ".env").write_text(
        f"DJANGO_SECRET_KEY={strong_secret}\n",
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment.pop("DJANGO_SECRET_KEY", None)
    environment["DJANGO_SETTINGS_MODULE"] = "config.settings"

    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "from django.conf import settings; print(settings.SECRET_KEY)",
        ],
        cwd=project,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == strong_secret
    assert not (project / ".workshop" / "django-secret-key").exists()
