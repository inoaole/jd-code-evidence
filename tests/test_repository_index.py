from unittest.mock import Mock, call, patch

import pytest

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    ActiveRepositoryIdentity,
    RepositoryInfo,
    RepositoryRef,
    SourceCandidate,
    SourceFile,
    SourceLimits,
)
from portfolio.errors import WorkshopError
from portfolio.services.github_client import GitHubClient
from portfolio.services.repository_index import (
    RepositoryIndexResult,
    RepositoryIndexService,
    RepositoryInspection,
)
from portfolio.services.vector_store import PortfolioVectorStore


def repository_info(*, private: bool = False, name: str = "repo") -> RepositoryInfo:
    return RepositoryInfo(
        ref=RepositoryRef(
            owner="owner",
            name=name,
            full_name=f"owner/{name}",
            html_url=f"https://github.com/owner/{name}",
        ),
        description="repository description",
        default_branch="main",
        private=private,
    )


def inspection(*, private: bool = False, name: str = "repo") -> RepositoryInspection:
    return RepositoryInspection(
        info=repository_info(private=private, name=name),
        commit_sha="commit123",
        tree_sha="tree123",
    )


def candidate(path: str, *, size: int = 1, sha: str | None = None) -> SourceCandidate:
    return SourceCandidate(path=path, sha=sha or path, size=size)


def source(path: str, content: str, *, sha: str | None = None) -> SourceFile:
    return SourceFile(path=path, sha=sha or path, content=content)


def dependencies() -> tuple[Mock, Mock]:
    return Mock(spec=GitHubClient), Mock(spec=PortfolioVectorStore)


def test_private_inspection_stops_after_metadata_and_revision():
    github, vector_store = dependencies()
    info = repository_info(private=True, name="private")
    github.inspect_repository.return_value = info
    github.resolve_default_revision.return_value = ("commit123", "tree123")
    service = RepositoryIndexService(github, vector_store, SourceLimits())

    result = service.inspect("https://github.com/owner/private")

    assert result == RepositoryInspection(
        info=info,
        commit_sha="commit123",
        tree_sha="tree123",
    )
    assert github.method_calls == [
        call.inspect_repository(info.ref),
        call.resolve_default_revision(info),
    ]
    github.list_tree.assert_not_called()
    github.fetch_source_files.assert_not_called()
    vector_store.reset_and_index.assert_not_called()


def test_private_index_requires_confirmation_before_tree_or_blob_access():
    github, vector_store = dependencies()
    service = RepositoryIndexService(github, vector_store, SourceLimits())

    with pytest.raises(WorkshopError) as caught:
        service.index(inspection(private=True, name="private"), private_confirmed=False)

    assert caught.value.code == "private_confirmation_required"
    assert caught.value.public_message == "비공개 코드의 외부 모델 전송 확인이 필요합니다."
    assert github.method_calls == []
    vector_store.reset_and_index.assert_not_called()


def test_index_reports_exact_statistics_and_commits_one_atomic_replacement():
    github, vector_store = dependencies()
    limits = SourceLimits(
        max_files=5,
        max_total_bytes=100,
        max_file_bytes=10,
        max_chunks=20,
        max_workers=3,
    )
    service = RepositoryIndexService(github, vector_store, limits)
    candidates = [
        candidate("README.md"),
        candidate("src/app.py"),
        candidate("src/unreadable.js"),
        candidate(".env"),
        candidate("src/too-large.py", size=11),
    ]
    selected = candidates[:3]
    github.list_tree.return_value = (candidates, True)
    github.fetch_source_files.return_value = (
        [
            source("README.md", "# Project\n"),
            source("src/app.py", "value = 1\n"),
        ],
        1,
    )
    vector_store.reset_and_index.return_value = 2

    result = service.index(inspection(), private_confirmed=False)

    assert result == RepositoryIndexResult(
        active=ActiveRepository(
            repository="owner/repo",
            commit_sha="commit123",
            default_branch="main",
            private=False,
            indexed_files=2,
            indexed_chunks=2,
        ),
        stats={
            "discovered_files": 5,
            "selected_files": 3,
            "indexed_files": 2,
            "indexed_chunks": 2,
            "excluded_by_policy": 1,
            "excluded_by_limit": 1,
            "excluded_by_chunk_limit": 0,
            "unreadable_files": 1,
            "tree_truncated": True,
        },
        languages={"markdown": 1, "python": 1},
    )
    github.list_tree.assert_called_once_with(repository_info().ref, "tree123")
    github.fetch_source_files.assert_called_once_with(
        repository_info().ref,
        selected,
        max_workers=3,
    )
    vector_store.reset_and_index.assert_called_once()
    documents, manifest = vector_store.reset_and_index.call_args.args
    assert [document.metadata["source_path"] for document in documents] == [
        "README.md",
        "src/app.py",
    ]
    assert manifest == result.active


def test_index_forwards_expected_active_to_atomic_replacement():
    github, vector_store = dependencies()
    service = RepositoryIndexService(github, vector_store, SourceLimits())
    github.list_tree.return_value = ([candidate("src/app.py")], False)
    github.fetch_source_files.return_value = (
        [source("src/app.py", "value = 1\n")],
        0,
    )
    expectation = ActiveRepositoryExpectation(
        active=ActiveRepositoryIdentity(
            repository="owner/previous",
            commit_sha="previous-commit",
        )
    )

    result = service.index(
        inspection(),
        private_confirmed=False,
        expected_active=expectation,
    )

    vector_store.reset_and_index.assert_called_once_with(
        vector_store.reset_and_index.call_args.args[0],
        result.active,
        expected_active=expectation,
    )


def test_index_counts_each_accepted_language_once_even_for_multi_chunk_files():
    github, vector_store = dependencies()
    service = RepositoryIndexService(
        github,
        vector_store,
        SourceLimits(max_chunks=20),
    )
    python_content = "\n\n".join(
        f"def function_{index}():\n    return '{'x' * 100}'" for index in range(30)
    )
    github.list_tree.return_value = (
        [candidate("src/app.py"), candidate("config/settings.toml")],
        False,
    )
    github.fetch_source_files.return_value = (
        [
            source("src/app.py", python_content),
            source("config/settings.toml", "feature = true\n"),
        ],
        0,
    )

    result = service.index(inspection(), private_confirmed=False)

    documents = vector_store.reset_and_index.call_args.args[0]
    assert len(documents) > 2
    assert result.active.indexed_files == 2
    assert result.active.indexed_chunks == len(documents)
    assert result.languages == {"python": 1, "text": 1}


def test_index_applies_whole_file_chunk_cap_and_counts_all_remaining_files():
    github, vector_store = dependencies()
    service = RepositoryIndexService(
        github,
        vector_store,
        SourceLimits(max_chunks=1),
    )
    github.list_tree.return_value = (
        [
            candidate("README.md"),
            candidate("src/app.py"),
            candidate("tests/test_app.py"),
        ],
        False,
    )
    github.fetch_source_files.return_value = (
        [
            source("README.md", "# Project\n"),
            source("src/app.py", "value = 1\n"),
            source("tests/test_app.py", "def test_value():\n    assert True\n"),
        ],
        0,
    )

    result = service.index(inspection(), private_confirmed=False)

    documents, manifest = vector_store.reset_and_index.call_args.args
    assert [document.metadata["source_path"] for document in documents] == ["README.md"]
    assert manifest.indexed_files == 1
    assert manifest.indexed_chunks == 1
    assert result.stats.excluded_by_chunk_limit == 2
    assert result.languages == {"markdown": 1}


def test_readable_empty_files_are_not_reported_as_indexed():
    github, vector_store = dependencies()
    service = RepositoryIndexService(github, vector_store, SourceLimits())
    github.list_tree.return_value = (
        [candidate("src/empty.py"), candidate("src/app.py")],
        False,
    )
    github.fetch_source_files.return_value = (
        [source("src/empty.py", ""), source("src/app.py", "value = 1\n")],
        0,
    )

    result = service.index(inspection(), private_confirmed=False)

    assert result.stats.selected_files == 2
    assert result.stats.indexed_files == 1
    assert result.languages == {"python": 1}


def test_empty_repository_does_not_replace_the_active_index():
    github, vector_store = dependencies()
    service = RepositoryIndexService(github, vector_store, SourceLimits())
    github.list_tree.return_value = ([candidate("src/empty.py")], False)
    github.fetch_source_files.return_value = ([source("src/empty.py", "")], 0)

    with pytest.raises(WorkshopError) as caught:
        service.index(inspection(), private_confirmed=False)

    assert caught.value.code == "empty_repository"
    vector_store.reset_and_index.assert_not_called()
    vector_store.reset.assert_not_called()


def test_atomic_replacement_failure_is_propagated_without_preemptive_reset():
    github, vector_store = dependencies()
    service = RepositoryIndexService(github, vector_store, SourceLimits())
    github.list_tree.return_value = ([candidate("src/app.py")], False)
    github.fetch_source_files.return_value = (
        [source("src/app.py", "value = 1\n")],
        0,
    )
    vector_store.reset_and_index.side_effect = RuntimeError("embedding failed")

    with pytest.raises(RuntimeError, match="embedding failed"):
        service.index(inspection(), private_confirmed=False)

    vector_store.reset_and_index.assert_called_once()
    vector_store.reset.assert_not_called()


def test_factory_returns_one_cached_service_with_injected_dependencies():
    from portfolio.services.factory import get_repository_index_service

    github, vector_store = dependencies()
    get_repository_index_service.cache_clear()
    try:
        with (
            patch(
                "portfolio.services.factory.get_github_client",
                return_value=github,
            ) as get_github,
            patch(
                "portfolio.services.factory.get_vector_store",
                return_value=vector_store,
            ) as get_store,
        ):
            first = get_repository_index_service()
            second = get_repository_index_service()

        assert first is second
        assert first.github is github
        assert first.vector_store is vector_store
        assert first.limits == SourceLimits()
        get_github.assert_called_once_with()
        get_store.assert_called_once_with()
    finally:
        get_repository_index_service.cache_clear()
