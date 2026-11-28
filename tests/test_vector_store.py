from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import monotonic

from langchain_chroma import Chroma
from langchain_core.documents import Document
import pytest

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    ActiveRepositoryIdentity,
)
from portfolio.errors import WorkshopError
from portfolio.services.vector_store import PortfolioVectorStore
from tests.fakes import KeywordEmbeddings


class FailingDocumentEmbeddings(KeywordEmbeddings):
    def __init__(self):
        self.fail_documents = False

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.fail_documents:
            raise RuntimeError("controlled embedding failure")
        return super().embed_documents(texts)


def document(
    repository: str,
    text: str,
    index: int,
    *,
    commit_sha: str = "commit-a",
    source_path: str = "README.md",
    start_line: int | None = None,
    end_line: int | None = None,
) -> Document:
    start_line = index + 1 if start_line is None else start_line
    end_line = start_line if end_line is None else end_line
    return Document(
        page_content=text,
        metadata={
            "github_owner": "inoaole",
            "repository": repository,
            "repository_url": f"https://github.com/inoaole/{repository}",
            "commit_sha": commit_sha,
            "source_type": "readme",
            "source_path": source_path,
            "source_url": f"https://github.com/inoaole/{repository}/blob/main/README.md",
            "updated_at": "2026-07-01T00:00:00Z",
            "chunk_index": index,
            "start_line": start_line,
            "end_line": end_line,
        },
    )


def active_repository(
    repository: str = "inoaole/urabi",
    *,
    commit_sha: str = "commit-a",
    indexed_files: int = 1,
    indexed_chunks: int = 1,
) -> ActiveRepository:
    return ActiveRepository(
        repository=repository,
        commit_sha=commit_sha,
        default_branch="main",
        private=False,
        indexed_files=indexed_files,
        indexed_chunks=indexed_chunks,
    )


def expected_active(
    repository: ActiveRepository | None,
) -> ActiveRepositoryExpectation:
    return ActiveRepositoryExpectation(
        active=(
            None
            if repository is None
            else ActiveRepositoryIdentity(
                repository=repository.repository,
                commit_sha=repository.commit_sha,
            )
        )
    )


def test_indexes_and_retrieves_semantically_matching_chunk(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    count = store.reset_and_index(
        [
            document("urabi", "Django 협업 프로젝트", 0),
            document("infra", "AWS 배포 자동화", 0),
        ],
        active_repository(indexed_files=2, indexed_chunks=2),
    )

    results = store.search("Django 프로젝트", k=1, min_relevance=0.0)

    assert count == 2
    assert store.marker_path.read_text(encoding="utf-8") == "2"
    assert results[0].metadata["repository"] == "urabi"
    assert 0.0 <= results[0].relevance <= 1.0


def test_code_only_search_filters_docs_before_taking_top_k(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    store.reset_and_index(
        [
            document("urabi", "Django", 0, source_path="README.md"),
            document("urabi", "Django Python", 1, source_path="src/app.py"),
        ],
        active_repository(indexed_files=2, indexed_chunks=2),
    )

    default = store.search("Django", k=1, min_relevance=0.0)
    code_only = store.search("Django", k=1, min_relevance=0.0, code_only=True)

    assert default[0].metadata["source_path"] == "README.md"
    assert code_only[0].metadata["source_path"] == "src/app.py"


def test_new_index_replaces_old_documents(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    store.reset_and_index(
        [
            document("old", "Python", 0),
            document("old", "AWS", 1),
        ],
        active_repository("inoaole/old", indexed_chunks=2),
    )
    store.reset_and_index([document("new", "Django", 0)], active_repository("inoaole/new"))

    assert store.count() == 1
    assert store.search("Django", k=4, min_relevance=0.0)[0].metadata["repository"] == "new"


def test_search_rejects_stale_active_repository_before_reading_live_collection(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_a = active_repository("inoaole/a", commit_sha="commit-a")
    repository_b = active_repository("inoaole/b", commit_sha="commit-b")
    store.reset_and_index(
        [document("a", "Python old", 0, commit_sha="commit-a")],
        repository_a,
    )
    observed_active = expected_active(store.active_repository())
    store.reset_and_index(
        [document("b", "Python new", 0, commit_sha="commit-b")],
        repository_b,
    )

    with pytest.raises(WorkshopError) as error:
        store.search(
            "Python",
            k=1,
            min_relevance=0.0,
            expected_active=observed_active,
        )

    assert error.value.code == "repository_changed"


def test_expected_active_rejects_a_to_c_race_after_embedding_before_swap(
    tmp_path, monkeypatch
):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_a = active_repository("inoaole/a", commit_sha="commit-a")
    repository_b = active_repository("inoaole/b", commit_sha="commit-b")
    repository_c = active_repository("inoaole/c", commit_sha="commit-c")
    store.reset_and_index(
        [document("a", "Python A", 0, commit_sha="commit-a")],
        repository_a,
    )
    original_write_text = Path.write_text
    competitor_committed = False

    def commit_c_after_b_embedding(path: Path, data: str, **kwargs):
        nonlocal competitor_committed
        result = original_write_text(path, data, **kwargs)
        if path.name.startswith(".active-repository-") and not competitor_committed:
            competitor_committed = True
            store.reset_and_index(
                [document("c", "Django C", 0, commit_sha="commit-c")],
                repository_c,
            )
        return result

    monkeypatch.setattr(Path, "write_text", commit_c_after_b_embedding)

    with pytest.raises(WorkshopError) as caught:
        store.reset_and_index(
            [document("b", "AWS B", 0, commit_sha="commit-b")],
            repository_b,
            expected_active=expected_active(repository_a),
        )

    assert caught.value.code == "repository_changed"
    assert competitor_committed is True
    assert store.active_repository() == repository_c
    assert store.marker_path.read_text(encoding="utf-8") == "1"
    assert store.search("Django", k=1, min_relevance=0.0)[0].metadata["repository"] == "c"
    assert {collection.name for collection in store.store._client.list_collections()} == {
        "portfolio"
    }


def test_expected_no_active_rejects_none_to_c_race_after_embedding_before_swap(
    tmp_path, monkeypatch
):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_b = active_repository("inoaole/b", commit_sha="commit-b")
    repository_c = active_repository("inoaole/c", commit_sha="commit-c")
    original_write_text = Path.write_text
    competitor_committed = False

    def commit_c_after_b_embedding(path: Path, data: str, **kwargs):
        nonlocal competitor_committed
        result = original_write_text(path, data, **kwargs)
        if path.name.startswith(".active-repository-") and not competitor_committed:
            competitor_committed = True
            store.reset_and_index(
                [document("c", "Django C", 0, commit_sha="commit-c")],
                repository_c,
            )
        return result

    monkeypatch.setattr(Path, "write_text", commit_c_after_b_embedding)

    with pytest.raises(WorkshopError) as caught:
        store.reset_and_index(
            [document("b", "AWS B", 0, commit_sha="commit-b")],
            repository_b,
            expected_active=expected_active(None),
        )

    assert caught.value.code == "repository_changed"
    assert competitor_committed is True
    assert store.active_repository() == repository_c
    assert store.marker_path.read_text(encoding="utf-8") == "1"
    assert store.search("Django", k=1, min_relevance=0.0)[0].metadata["repository"] == "c"
    assert {collection.name for collection in store.store._client.list_collections()} == {
        "portfolio"
    }


def test_failed_replacement_preserves_completed_live_index_and_marker(tmp_path):
    embeddings = FailingDocumentEmbeddings()
    store = PortfolioVectorStore(tmp_path / "chroma", embeddings)
    repository_a = active_repository("inoaole/old", indexed_chunks=2)
    store.reset_and_index(
        [
            document("old", "Python", 0),
            document("old", "AWS", 1),
        ],
        repository_a,
    )
    original_marker = store.marker_path.read_text(encoding="utf-8")
    embeddings.fail_documents = True

    with pytest.raises(RuntimeError, match="controlled embedding failure"):
        store.reset_and_index(
            [document("new", "Django", 0)], active_repository("inoaole/new")
        )

    assert original_marker == "2"
    assert store.marker_path.read_text(encoding="utf-8") == original_marker
    assert store.active_repository() == repository_a
    assert store.count() == 2
    result = store.search("Python", k=4, min_relevance=0.0)
    assert [chunk.metadata["repository"] for chunk in result] == ["old", "old"]
    assert {collection.name for collection in store.store._client.list_collections()} == {
        "portfolio"
    }


def test_failed_promotion_rolls_back_live_collection_and_cleans_staging(tmp_path, monkeypatch):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_a = active_repository("inoaole/old", indexed_chunks=2)
    store.reset_and_index(
        [
            document("old", "Python", 0),
            document("old", "AWS", 1),
        ],
        repository_a,
    )
    original_rename = store._rename_collection
    promotion_failed = False

    def fail_after_promotion_write(old_name: str, new_name: str):
        nonlocal promotion_failed
        original_rename(old_name, new_name)
        if old_name.startswith("portfolio-replacement-") and not promotion_failed:
            promotion_failed = True
            raise RuntimeError("controlled Chroma promotion failure")

    monkeypatch.setattr(store, "_rename_collection", fail_after_promotion_write)

    with pytest.raises(RuntimeError, match="controlled Chroma promotion failure"):
        store.reset_and_index(
            [document("new", "Django", 0)], active_repository("inoaole/new")
        )

    assert store.marker_path.read_text(encoding="utf-8") == "2"
    assert store.active_repository() == repository_a
    assert store.count() == 2
    assert store.search("Python", k=4, min_relevance=0.0)[0].metadata["repository"] == "old"
    assert {collection.name for collection in store.store._client.list_collections()} == {
        "portfolio"
    }


def test_backup_delete_failure_before_effect_restores_old_live_and_marker(tmp_path, monkeypatch):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_a = active_repository("inoaole/old", indexed_chunks=2)
    store.reset_and_index(
        [
            document("old", "Python", 0),
            document("old", "AWS", 1),
        ],
        repository_a,
    )
    original_delete = store._client.delete_collection

    def fail_before_backup_delete(name: str):
        if name.startswith("portfolio-backup-"):
            raise RuntimeError("controlled failure before backup delete")
        return original_delete(name)

    monkeypatch.setattr(store._client, "delete_collection", fail_before_backup_delete)

    with pytest.raises(RuntimeError, match="controlled failure before backup delete"):
        store.reset_and_index(
            [document("new", "Django", 0)], active_repository("inoaole/new")
        )

    assert store.marker_path.read_text(encoding="utf-8") == "2"
    assert store.active_repository() == repository_a
    assert store.count() == 2
    assert store.search("Python", k=4, min_relevance=0.0)[0].metadata["repository"] == "old"
    assert {collection.name for collection in store.store._client.list_collections()} == {
        "portfolio"
    }


def test_backup_delete_exception_after_effect_commits_new_live(tmp_path, monkeypatch):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    store.reset_and_index(
        [
            document("old", "Python", 0),
            document("old", "AWS", 1),
        ],
        active_repository("inoaole/old", indexed_chunks=2),
    )
    original_delete = store._client.delete_collection

    def fail_after_backup_delete(name: str):
        original_delete(name)
        if name.startswith("portfolio-backup-"):
            raise RuntimeError("controlled exception after backup delete")

    monkeypatch.setattr(store._client, "delete_collection", fail_after_backup_delete)

    repository_b = active_repository("inoaole/new")
    count = store.reset_and_index([document("new", "Django", 0)], repository_b)

    assert count == 1
    assert store.marker_path.read_text(encoding="utf-8") == "1"
    assert store.active_repository() == repository_b
    assert store.count() == 1
    assert store.search("Django", k=4, min_relevance=0.0)[0].metadata["repository"] == "new"
    assert {collection.name for collection in store.store._client.list_collections()} == {
        "portfolio"
    }


def test_overlapping_replacements_commit_one_complete_last_batch(tmp_path, monkeypatch):
    first_add_started = Event()
    second_call_started = Event()
    second_live_add_done = Event()
    original_add_documents = Chroma.add_documents

    def coordinated_add_documents(self, documents, **kwargs):
        repositories = {item.metadata["repository"] for item in documents}
        if repositories == {"first"}:
            first_add_started.set()
            assert second_call_started.wait(timeout=10)
            if self._collection_name == "portfolio":
                assert second_live_add_done.wait(timeout=10)
        result = original_add_documents(self, documents, **kwargs)
        if repositories == {"second"} and self._collection_name == "portfolio":
            second_live_add_done.set()
        return result

    monkeypatch.setattr(Chroma, "add_documents", coordinated_add_documents)
    path = tmp_path / "chroma"
    first_store = PortfolioVectorStore(path, KeywordEmbeddings())
    second_store = PortfolioVectorStore(path, KeywordEmbeddings())

    def replace_second():
        second_call_started.set()
        return second_store.reset_and_index(
            [document("second", "Django second replacement", index) for index in range(2)],
            active_repository("inoaole/second", indexed_chunks=2),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(
            first_store.reset_and_index,
            [document("first", "Python first replacement", 0)],
            active_repository("inoaole/first"),
        )
        deadline = monotonic() + 10
        while not first_add_started.wait(timeout=0.05):
            if first.done():
                first.result()
            if monotonic() >= deadline:
                raise AssertionError("first replacement did not start adding documents")
        second = executor.submit(replace_second)
        assert first.result(timeout=20) == 1
        assert second.result(timeout=20) == 2

    assert second_store.count() == 2
    live_documents = second_store.store.get()["metadatas"]
    assert {metadata["repository"] for metadata in live_documents} == {"second"}
    assert second_store.marker_path.read_text(encoding="utf-8") == "2"
    assert second_store.active_repository() == active_repository(
        "inoaole/second", indexed_chunks=2
    )
    assert {collection.name for collection in second_store.store._client.list_collections()} == {
        "portfolio"
    }


def test_search_filters_results_below_threshold(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    store.reset_and_index([document("urabi", "Django", 0)], active_repository())

    assert store.search("AWS", k=4, min_relevance=0.99) == []


def test_reset_removes_all_documents(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    store.reset_and_index([document("urabi", "Django", 0)], active_repository())

    store.reset()

    assert "portfolio" not in {
        collection.name for collection in store.store._client.list_collections()
    }
    assert store.count() == 0
    assert not store.marker_path.exists()


def test_index_persists_active_repository_manifest_across_reload_and_reset(tmp_path):
    path = tmp_path / "chroma"
    store = PortfolioVectorStore(path, KeywordEmbeddings())
    manifest = active_repository()

    assert store.reset_and_index([document("urabi", "Django", 0)], manifest) == 1
    assert store.active_repository() == manifest

    reopened = PortfolioVectorStore(path, KeywordEmbeddings())
    assert reopened.active_repository() == manifest

    reopened.reset()
    assert reopened.active_repository() is None
    assert not (path / ".active-repository.json").exists()


def test_manifest_replace_failure_restores_old_manifest_and_searchable_index(tmp_path, monkeypatch):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_a = active_repository("inoaole/old")
    store.reset_and_index([document("old", "Python old", 0)], repository_a)
    original_marker = store.marker_path.read_bytes()
    original_manifest = store.manifest_path.read_bytes()
    original_replace = Path.replace

    def fail_manifest_replace(path: Path, target: Path):
        if path.name.startswith(".active-repository-"):
            raise OSError("manifest replace failed")
        return original_replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_manifest_replace)

    with pytest.raises(OSError, match="manifest replace failed"):
        store.reset_and_index(
            [document("new", "Django new", 0)], active_repository("inoaole/new")
        )

    assert store.active_repository() == repository_a
    assert store.marker_path.read_bytes() == original_marker
    assert store.manifest_path.read_bytes() == original_manifest
    assert store.search("Python", k=1, min_relevance=0)[0].content == "Python old"
    assert list(store.persist_directory.glob(".active-repository-*.tmp")) == []


def test_low_level_replacement_without_manifest_cannot_commit_over_old_manifest(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    repository_a = active_repository("inoaole/old")
    store.reset_and_index([document("old", "Python old", 0)], repository_a)

    with pytest.raises(TypeError):
        store._replace_index([document("new", "Django new", 0)])

    assert store.active_repository() == repository_a
    assert store.marker_path.read_text(encoding="utf-8") == "1"
    assert store.search("Python", k=1, min_relevance=0)[0].content == "Python old"


def test_document_ids_include_commit_path_and_line_fields(tmp_path):
    store = PortfolioVectorStore(tmp_path / "chroma", KeywordEmbeddings())
    documents = [
        document("urabi", "same content", 0, start_line=2, end_line=4),
        document("urabi", "same content", 0, commit_sha="commit-b", start_line=2, end_line=4),
        document("urabi", "same content", 0, source_path="src/app.py", start_line=2, end_line=4),
        document("urabi", "same content", 0, start_line=3, end_line=4),
        document("urabi", "same content", 0, start_line=2, end_line=5),
    ]

    assert store.reset_and_index(
        documents,
        active_repository(indexed_chunks=5),
    ) == 5
