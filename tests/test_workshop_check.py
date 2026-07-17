from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlparse
from uuid import UUID

import chromadb
import pytest
from chromadb.config import Settings as ChromaSettings
from django.core.management import call_command
from django.core.management.base import CommandError

from portfolio.domain import RepositoryRef
from portfolio.services.factory import get_github_client, get_settings
from portfolio.services.github_client import FixtureGitHubClient


class UpstageFailure(RuntimeError):
    def __init__(self, status_code: int | None, detail: str):
        super().__init__(detail)
        self.status_code = status_code


def _live_environment(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("# test-only placeholder\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CHROMA_PATH", str(tmp_path / "chroma"))
    monkeypatch.setenv("GITHUB_TOKEN", "configured-github-token")
    monkeypatch.setenv("UPSTAGE_API_KEY", "configured-upstage-key")


def _fixture_repository_ref() -> RepositoryRef:
    return RepositoryRef(
        owner="synthetic",
        name="portfolio-sample",
        full_name="synthetic/portfolio-sample",
        html_url="https://example.invalid/synthetic/portfolio-sample",
    )


def test_fixture_client_inspects_and_fetches_sample_repository_code():
    client = FixtureGitHubClient.from_default_fixture()
    ref = _fixture_repository_ref()

    info = client.inspect_repository(ref)
    _, tree_sha = client.resolve_default_revision(info)
    candidates, truncated = client.list_tree(ref, tree_sha)
    files, skipped = client.fetch_source_files(ref, candidates)

    assert info.ref.name == "portfolio-sample"
    assert truncated is False
    assert skipped == 0
    assert any("Django" in source.content for source in files)


def test_synthetic_fixture_code_has_no_fake_github_provenance():
    client = FixtureGitHubClient.from_default_fixture()
    ref = _fixture_repository_ref()

    info = client.inspect_repository(ref)
    _, tree_sha = client.resolve_default_revision(info)
    candidates, _ = client.list_tree(ref, tree_sha)
    files, _ = client.fetch_source_files(ref, candidates)

    assert info.ref.full_name.startswith("synthetic/")
    assert "합성" in info.description
    assert urlparse(info.ref.html_url).hostname != "github.com"
    assert any(source.path == "src/reviews.py" for source in files)


def test_factory_uses_fixture_when_sample_mode_is_enabled(monkeypatch):
    monkeypatch.setenv("USE_SAMPLE_GITHUB", "true")
    get_github_client.cache_clear()
    get_settings.cache_clear()

    try:
        assert isinstance(get_github_client(), FixtureGitHubClient)
    finally:
        get_github_client.cache_clear()
        get_settings.cache_clear()


def test_offline_workshop_check_never_requires_credentials(monkeypatch, tmp_path):
    output = StringIO()
    monkeypatch.setenv("CHROMA_PATH", str(tmp_path / "chroma"))
    get_settings.cache_clear()

    try:
        with (
            patch("portfolio.management.commands.workshop_check.get_github_client") as github,
            patch("portfolio.management.commands.workshop_check.get_embeddings") as embeddings,
            patch("portfolio.management.commands.workshop_check.get_chat_model") as chat,
        ):
            call_command("workshop_check", "--offline", stdout=output)

        github.assert_not_called()
        embeddings.assert_not_called()
        chat.assert_not_called()
    finally:
        get_settings.cache_clear()

    text = output.getvalue()
    assert "✓ Django secret key" in text
    assert "django-secret-key" not in text
    assert "✓ Chroma writable" in text
    assert "Ready for workshop (offline)" in text


def test_offline_workshop_check_preserves_existing_collection_and_cleans_unique_probe(
    monkeypatch, tmp_path
):
    output = StringIO()
    chroma_path = tmp_path / "chroma"
    monkeypatch.setenv("CHROMA_PATH", str(chroma_path))
    get_settings.cache_clear()
    chroma = chromadb.PersistentClient(
        path=str(chroma_path),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    sentinel = chroma.create_collection("workshop-check")
    sentinel.upsert(
        ids=["sentinel"],
        documents=["keep this document"],
        embeddings=[[1.0, 0.0]],
        metadatas=[{"kind": "sentinel"}],
    )

    try:
        with (
            patch(
                "portfolio.management.commands.workshop_check.chromadb.PersistentClient",
                return_value=chroma,
            ),
            patch.object(chroma, "create_collection", wraps=chroma.create_collection) as create,
            patch.object(
                chroma,
                "get_or_create_collection",
                wraps=chroma.get_or_create_collection,
            ) as get_or_create,
            patch.object(chroma, "delete_collection", wraps=chroma.delete_collection) as delete,
        ):
            call_command("workshop_check", "--offline", stdout=output)
    finally:
        get_settings.cache_clear()

    assert {collection.name for collection in chroma.list_collections()} == {"workshop-check"}
    preserved = chroma.get_collection("workshop-check").get(
        ids=["sentinel"], include=["documents", "metadatas"]
    )
    assert preserved["ids"] == ["sentinel"]
    assert preserved["documents"] == ["keep this document"]
    assert preserved["metadatas"] == [{"kind": "sentinel"}]

    create.assert_called_once()
    get_or_create.assert_not_called()
    delete.assert_called_once()
    created_name = create.call_args.args[0]
    deleted_name = delete.call_args.args[0]
    assert created_name == deleted_name
    assert created_name.startswith("workshop-check-")
    UUID(created_name.removeprefix("workshop-check-"))


def test_live_workshop_check_calls_all_services_and_prints_status(monkeypatch, tmp_path):
    output = StringIO()
    _live_environment(monkeypatch, tmp_path)
    get_settings.cache_clear()
    github = Mock()
    github.check_rate_limit.return_value = (4_999, 5_000)
    embeddings = Mock()
    chat = Mock()
    chat.invoke.return_value = SimpleNamespace(content="준비 완료")

    try:
        with (
            patch(
                "portfolio.management.commands.workshop_check.get_github_client",
                return_value=github,
            ),
            patch(
                "portfolio.management.commands.workshop_check.get_embeddings",
                return_value=embeddings,
            ),
            patch(
                "portfolio.management.commands.workshop_check.get_chat_model", return_value=chat
            ),
        ):
            call_command("workshop_check", stdout=output)
    finally:
        get_settings.cache_clear()

    github.check_rate_limit.assert_called_once_with()
    embeddings.embed_query.assert_called_once_with("workshop check")
    chat.invoke.assert_called_once_with("한 단어로 준비 완료라고 답하세요.")
    text = output.getvalue()
    assert "✓ GitHub API (4999/5000)" in text
    assert "✓ Upstage Embedding" in text
    assert "✓ Upstage Chat" in text
    assert "Ready for workshop" in text


def test_live_workshop_check_distinguishes_missing_env_file(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CHROMA_PATH", str(tmp_path / "chroma"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("UPSTAGE_API_KEY", raising=False)
    get_settings.cache_clear()
    github = Mock()
    github.check_rate_limit.return_value = (5_000, 5_000)
    chat = Mock()
    chat.invoke.return_value = SimpleNamespace(content="ready")

    try:
        with (
            patch(
                "portfolio.management.commands.workshop_check.get_github_client",
                return_value=github,
            ),
            patch("portfolio.management.commands.workshop_check.get_embeddings", return_value=Mock()),
            patch("portfolio.management.commands.workshop_check.get_chat_model", return_value=chat),
        ):
            with pytest.raises(CommandError) as error:
                call_command("workshop_check", stdout=StringIO())
    finally:
        get_settings.cache_clear()

    assert ".env 파일이 없습니다" in str(error.value)
    assert "cp .env.example .env" in str(error.value)


def test_live_workshop_check_distinguishes_missing_keys_in_existing_env(
    monkeypatch, tmp_path
):
    (tmp_path / ".env").write_text("# keys intentionally blank\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CHROMA_PATH", str(tmp_path / "chroma"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("UPSTAGE_API_KEY", raising=False)
    get_settings.cache_clear()

    try:
        with pytest.raises(CommandError) as error:
            call_command("workshop_check", stdout=StringIO())
    finally:
        get_settings.cache_clear()

    message = str(error.value)
    assert "필수 key가 비어 있습니다" in message
    assert "GITHUB_TOKEN" in message
    assert "UPSTAGE_API_KEY" in message


@pytest.mark.parametrize(
    ("failure", "guidance"),
    [
        (UpstageFailure(401, "UPSTAGE_API_KEY=preflight-secret"), "API key"),
        (UpstageFailure(429, "credit-preflight-secret"), "크레딧"),
        (ConnectionError("network-preflight-secret"), "네트워크"),
    ],
)
def test_live_workshop_check_reports_actionable_upstage_stage_without_secret(
    monkeypatch, tmp_path, failure, guidance
):
    _live_environment(monkeypatch, tmp_path)
    get_settings.cache_clear()
    github = Mock()
    github.check_rate_limit.return_value = (4_999, 5_000)
    embeddings = Mock()
    embeddings.embed_query.side_effect = failure

    try:
        with (
            patch(
                "portfolio.management.commands.workshop_check.get_github_client",
                return_value=github,
            ),
            patch(
                "portfolio.management.commands.workshop_check.get_embeddings",
                return_value=embeddings,
            ),
        ):
            with pytest.raises(CommandError) as error:
                call_command("workshop_check", stdout=StringIO())
    finally:
        get_settings.cache_clear()

    message = str(error.value)
    assert "Upstage Embedding 점검 실패" in message
    assert guidance in message
    assert "preflight-secret" not in message


def test_live_workshop_check_hides_underlying_secret_on_failure(monkeypatch, tmp_path):
    output = StringIO()
    _live_environment(monkeypatch, tmp_path)
    get_settings.cache_clear()
    secret = "GITHUB_TOKEN=review-secret-value"
    github = Mock()
    github.check_rate_limit.side_effect = RuntimeError(secret)

    try:
        with patch(
            "portfolio.management.commands.workshop_check.get_github_client",
            return_value=github,
        ):
            with pytest.raises(CommandError) as error:
                call_command("workshop_check", stdout=output)
    finally:
        get_settings.cache_clear()

    assert str(error.value) == (
        "GitHub API 점검 실패: Token 인증 또는 네트워크를 확인해주세요."
    )
    assert secret not in str(error.value)
    assert secret not in output.getvalue()


def test_plain_llm_command_makes_the_pre_rag_comparison_explicit():
    output = StringIO()
    model = Mock()
    model.invoke.return_value = SimpleNamespace(content="저는 현재 GitHub를 직접 볼 수 없습니다.")

    with patch("portfolio.management.commands.ask_llm.get_chat_model", return_value=model):
        call_command("ask_llm", "내 GitHub 역할을 알려줘", stdout=output)

    model.invoke.assert_called_once_with("내 GitHub 역할을 알려줘")
    assert "GitHub를 직접 볼 수 없습니다" in output.getvalue()
