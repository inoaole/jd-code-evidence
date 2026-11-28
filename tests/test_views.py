import json
from unittest.mock import Mock, patch

from django.conf import settings as django_settings
from django.http import JsonResponse
from django.test import Client
from django.urls import reverse

from portfolio import views
from portfolio.domain import ActiveRepository
from portfolio.errors import WorkshopError


def active_repository(*, private: bool = False) -> ActiveRepository:
    return ActiveRepository(
        repository="owner/repo",
        commit_sha="commit-a",
        default_branch="main",
        private=private,
        indexed_files=3,
        indexed_chunks=8,
    )


def public_settings():
    settings = Mock()
    settings.public_status.return_value = {
        "github": "configured",
        "upstage": "configured",
        "chroma": "indexed",
    }
    return settings


def save_client_session(client, values):
    session = client.session
    session.update(values)
    session.save()
    client.cookies[django_settings.SESSION_COOKIE_NAME] = session.session_key


def test_session_returns_active_repository_without_token_or_code(client):
    store = Mock()
    store.active_repository.return_value = active_repository(private=True)
    settings = public_settings()
    save_client_session(
        client,
        {
            "conversation_state": "ready",
            "pending_repository": {
                "url": "https://github.com/other/project",
                "repository": "other/project",
                "commit_sha": "next-commit",
                "private": True,
                "expected_active": {
                    "repository": "owner/repo",
                    "commit_sha": "commit-a",
                },
            },
        },
    )

    with (
        patch("portfolio.views.get_vector_store", return_value=store),
        patch("portfolio.views.get_settings", return_value=settings),
    ):
        response = client.get(reverse("portfolio:session"))

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["kind"] == "message"
    assert body["conversation_state"] == "ready"
    assert body["active_repository"]["repository"] == "owner/repo"
    assert body["services"] == settings.public_status.return_value
    serialized = json.dumps(body).lower()
    assert "token" not in serialized
    assert "pending_repository" not in serialized
    assert "next-commit" not in serialized
    assert "def private_function" not in serialized
    settings.public_status.assert_called_once_with(indexed=True)


def test_session_without_manifest_requests_repository_and_repairs_stale_state(client):
    store = Mock()
    store.active_repository.return_value = None
    settings = public_settings()
    save_client_session(client, {"conversation_state": "ready"})

    with (
        patch("portfolio.views.get_vector_store", return_value=store),
        patch("portfolio.views.get_settings", return_value=settings),
    ):
        response = client.get(reverse("portfolio:session"))

    assert response.status_code == 200
    assert response.json()["conversation_state"] == "waiting_for_repository"
    assert "GitHub 저장소" in response.json()["assistant_message"]
    assert client.session["conversation_state"] == "waiting_for_repository"


def test_session_discards_incomplete_pending_repository_identity(client):
    store = Mock()
    store.active_repository.return_value = None
    settings = public_settings()
    save_client_session(
        client,
        {
            "conversation_state": "waiting_for_private_confirmation",
            "pending_repository": {"repository": "owner/private-repo"},
        },
    )

    with (
        patch("portfolio.views.get_vector_store", return_value=store),
        patch("portfolio.views.get_settings", return_value=settings),
    ):
        response = client.get(reverse("portfolio:session"))

    assert response.status_code == 200
    assert response.json()["kind"] == "message"
    assert response.json()["conversation_state"] == "waiting_for_repository"
    assert "pending_repository" not in client.session


def test_session_restores_combined_private_replacement_confirmation(client):
    store = Mock()
    store.active_repository.return_value = active_repository()
    settings = public_settings()
    save_client_session(
        client,
        {
            "conversation_state": "waiting_for_private_confirmation",
            "pending_repository": {
                "url": "https://github.com/other/private-project",
                "repository": "other/private-project",
                "commit_sha": "next-commit",
                "private": True,
                "expected_active": {
                    "repository": "owner/repo",
                    "commit_sha": "commit-a",
                },
            },
        },
    )

    with (
        patch("portfolio.views.get_vector_store", return_value=store),
        patch("portfolio.views.get_settings", return_value=settings),
    ):
        response = client.get(reverse("portfolio:session"))

    body = response.json()
    assert body["kind"] == "confirm_private"
    assert [item["value"] for item in body["actions"]] == ["confirm_private", "cancel"]
    assert "owner/repo" in body["assistant_message"]
    assert "other/private-project" in body["assistant_message"]
    assert "교체" in body["assistant_message"]
    assert "Upstage" in body["assistant_message"]
    assert "Token은 전송되지" in body["assistant_message"]


def test_session_restores_private_same_repository_refresh_wording(client):
    store = Mock()
    store.active_repository.return_value = active_repository(private=True)
    settings = public_settings()
    save_client_session(
        client,
        {
            "conversation_state": "waiting_for_private_confirmation",
            "pending_repository": {
                "url": "https://github.com/owner/repo",
                "repository": "owner/repo",
                "commit_sha": "next-commit",
                "private": True,
                "expected_active": {
                    "repository": "owner/repo",
                    "commit_sha": "commit-a",
                },
            },
        },
    )

    with (
        patch("portfolio.views.get_vector_store", return_value=store),
        patch("portfolio.views.get_settings", return_value=settings),
    ):
        response = client.get(reverse("portfolio:session"))

    message = response.json()["assistant_message"]
    assert response.json()["kind"] == "confirm_private"
    assert "최신 코드로 갱신" in message
    assert "Upstage" in message
    assert "교체" not in message


def test_message_endpoint_requires_csrf():
    csrf_client = Client(enforce_csrf_checks=True)

    response = csrf_client.post(
        reverse("portfolio:messages"),
        {"message": "hello", "action": "", "history": "[]"},
    )

    assert response.status_code == 403


def test_safe_endpoint_preserves_view_metadata():
    def endpoint(request):
        return JsonResponse({"ok": True})

    wrapped = views.safe_endpoint(endpoint)

    assert wrapped.__name__ == "endpoint"


def test_safe_endpoint_forwards_route_arguments():
    request = Mock()

    def endpoint(received_request, repository, *, refresh):
        return JsonResponse(
            {
                "same_request": received_request is request,
                "repository": repository,
                "refresh": refresh,
            }
        )

    response = views.safe_endpoint(endpoint)(request, "urabi", refresh=True)

    assert json.loads(response.content) == {
        "same_request": True,
        "repository": "urabi",
        "refresh": True,
    }


def test_safe_endpoint_maps_workshop_error_without_internal_data():
    def endpoint(_request):
        raise WorkshopError("github_auth", "GitHub Token을 확인해주세요.", status=401)

    response = views.safe_endpoint(endpoint)(Mock())

    assert response.status_code == 401
    assert json.loads(response.content) == {
        "ok": False,
        "code": "github_auth",
        "message": "GitHub Token을 확인해주세요.",
    }


def test_safe_endpoint_hides_unexpected_exception_message():
    def endpoint(_request):
        raise RuntimeError("secret-token and def private_function(): pass")

    response = views.safe_endpoint(endpoint)(Mock())

    assert response.status_code == 500
    serialized = response.content.decode().lower()
    assert "secret-token" not in serialized
    assert "private_function" not in serialized


def test_safe_endpoint_logs_unexpected_exception_with_traceback(caplog):
    def endpoint(_request):
        raise RuntimeError("index exploded")

    with caplog.at_level("ERROR", logger="portfolio.views"):
        views.safe_endpoint(endpoint)(Mock())

    [record] = caplog.records
    assert record.name == "portfolio.views"
    assert record.exc_info[0] is RuntimeError


def test_health_uses_manifest_marker_for_public_status(client, tmp_path):
    settings = public_settings()
    settings.chroma_path = tmp_path / "chroma"
    settings.chroma_path.mkdir()
    (settings.chroma_path / ".indexed").write_text("8", encoding="utf-8")

    with patch("portfolio.views.get_settings", return_value=settings):
        response = client.get(reverse("portfolio:health"))

    assert response.status_code == 200
    settings.public_status.assert_called_once_with(indexed=True)


def test_session_and_messages_enforce_http_methods(client):
    assert client.post(reverse("portfolio:session")).status_code == 405
    assert client.get(reverse("portfolio:messages")).status_code == 405


def test_retired_repository_and_mode_endpoints_are_not_routed(client):
    for path in [
        "/api/github/repositories",
        "/api/index",
        "/api/chat",
        "/api/analyze-jd",
        "/api/index/reset",
    ]:
        assert client.post(path).status_code == 404
