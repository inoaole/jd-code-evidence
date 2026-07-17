from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from threading import Lock, RLock
from uuid import uuid4

from chromadb.config import Settings as ChromaSettings
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    ActiveRepositoryIdentity,
    RetrievedChunk,
    json_metadata,
)
from portfolio.errors import WorkshopError
from portfolio.services.source_policy import is_documentation_path


_LOCKS_GUARD = Lock()
_PATH_LOCKS: dict[Path, RLock] = {}


def _lock_for_path(path: Path) -> RLock:
    with _LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(path, RLock())


class PortfolioVectorStore:
    _LIVE_COLLECTION = "portfolio"

    def __init__(self, persist_directory: Path, embeddings: Embeddings):
        self.persist_directory = persist_directory.expanduser().resolve()
        self.persist_directory.mkdir(parents=True, exist_ok=True)
        self.marker_path = self.persist_directory / ".indexed"
        self.manifest_path = self.persist_directory / ".active-repository.json"
        self._embeddings = embeddings
        self._lock = _lock_for_path(self.persist_directory)
        with self._lock:
            self.store = Chroma(
                collection_name=self._LIVE_COLLECTION,
                embedding_function=self._embeddings,
                persist_directory=str(self.persist_directory),
                collection_metadata={"hnsw:space": "cosine"},
                client_settings=ChromaSettings(anonymized_telemetry=False),
            )
            self._client = self.store._client

    def _open_collection(self, name: str, *, create: bool = True) -> Chroma:
        return Chroma(
            collection_name=name,
            embedding_function=self._embeddings,
            client=self._client,
            collection_metadata={"hnsw:space": "cosine"},
            create_collection_if_not_exists=create,
        )

    def _refresh_live_store(self) -> Chroma:
        self.store = self._open_collection(self._LIVE_COLLECTION)
        return self.store

    def _collection_names(self) -> set[str]:
        return {collection.name for collection in self._client.list_collections()}

    def _delete_collection(self, name: str) -> None:
        if name in self._collection_names():
            self._client.delete_collection(name)

    def _rename_collection(self, old_name: str, new_name: str) -> None:
        self._client.get_collection(old_name).modify(name=new_name)

    @staticmethod
    def _document_id(document: Document) -> str:
        identity = "|".join(
            [
                str(document.metadata.get("repository", "")),
                str(document.metadata.get("commit_sha", "")),
                str(document.metadata.get("source_path", "")),
                str(document.metadata.get("start_line", "")),
                str(document.metadata.get("end_line", "")),
                document.page_content,
            ]
        )
        return sha256(identity.encode("utf-8")).hexdigest()

    @staticmethod
    def _restore_file(path: Path, previous: bytes | None) -> None:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(previous)

    def _active_identity(self) -> ActiveRepositoryIdentity | None:
        if not self.manifest_path.exists():
            return None
        active = ActiveRepository.model_validate_json(self.manifest_path.read_bytes())
        return ActiveRepositoryIdentity(
            repository=active.repository,
            commit_sha=active.commit_sha,
        )

    def _replace_index(
        self,
        materialized: list[Document],
        manifest: ActiveRepository,
        expected_active: ActiveRepositoryExpectation | None = None,
    ) -> int:
        token = uuid4().hex
        replacement_name = f"portfolio-replacement-{token}"
        backup_name = f"portfolio-backup-{token}"
        marker_temp = self.persist_directory / f".indexed-{token}.tmp"
        manifest_temp = self.persist_directory / f".active-repository-{token}.tmp"

        previous_marker = self.marker_path.read_bytes() if self.marker_path.exists() else None
        previous_manifest = self.manifest_path.read_bytes() if self.manifest_path.exists() else None
        marker_committed = False
        manifest_committed = False
        try:
            replacement = self._open_collection(replacement_name)
            replacement.add_documents(
                documents=materialized,
                ids=[self._document_id(document) for document in materialized],
            )
            indexed_count = len(replacement.get()["ids"])
            marker_temp.write_text(str(indexed_count), encoding="utf-8")
            manifest_temp.write_text(manifest.model_dump_json(), encoding="utf-8")

            if (
                expected_active is not None
                and self._active_identity() != expected_active.active
            ):
                raise WorkshopError(
                    "repository_changed",
                    "확인하는 동안 활성 저장소가 바뀌었습니다. URL을 다시 보내주세요.",
                )
            self._rename_collection(self._LIVE_COLLECTION, backup_name)
            self._rename_collection(replacement_name, self._LIVE_COLLECTION)
            self.store = self._open_collection(self._LIVE_COLLECTION, create=False)
            marker_temp.replace(self.marker_path)
            marker_committed = True
            manifest_temp.replace(self.manifest_path)
            manifest_committed = True
            self._delete_collection(backup_name)
            self._delete_collection(replacement_name)
        except Exception:
            names = self._collection_names()
            if backup_name in names:
                if self._LIVE_COLLECTION in names:
                    self._delete_collection(replacement_name)
                    self._rename_collection(self._LIVE_COLLECTION, replacement_name)
                self._rename_collection(backup_name, self._LIVE_COLLECTION)
                self.store = self._open_collection(self._LIVE_COLLECTION, create=False)
                self._restore_file(self.marker_path, previous_marker)
                self._restore_file(self.manifest_path, previous_manifest)
                self._delete_collection(replacement_name)
                raise
            if marker_committed and manifest_committed and self._LIVE_COLLECTION in names:
                self.store = self._open_collection(self._LIVE_COLLECTION, create=False)
                self._delete_collection(replacement_name)
                return indexed_count
            if self._LIVE_COLLECTION in names:
                self.store = self._open_collection(self._LIVE_COLLECTION, create=False)
            self._delete_collection(replacement_name)
            raise
        finally:
            marker_temp.unlink(missing_ok=True)
            manifest_temp.unlink(missing_ok=True)

        return indexed_count

    def _search_pairs(
        self, query: str, k: int, *, code_only: bool = False
    ) -> list[tuple[Document, float]]:
        store = self._refresh_live_store()
        count = len(store.get()["ids"])
        if count == 0:
            raise WorkshopError("empty_index", "먼저 GitHub 저장소를 동기화해주세요.")
        pairs = store.similarity_search_with_relevance_scores(
            query,
            k=count if code_only else k,
        )
        if not code_only:
            return pairs
        return [
            (document, score)
            for document, score in pairs
            if isinstance(document.metadata.get("source_path"), str)
            and not is_documentation_path(str(document.metadata["source_path"]))
        ][:k]

    @staticmethod
    def _search_results(
        pairs: Sequence[tuple[Document, float]], min_relevance: float
    ) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                content=document.page_content,
                metadata=json_metadata(document.metadata),
                relevance=max(0.0, min(1.0, float(score))),
            )
            for document, score in pairs
            if score >= min_relevance
        ]

    def reset_and_index(
        self,
        documents: Sequence[Document],
        manifest: ActiveRepository,
        *,
        expected_active: ActiveRepositoryExpectation | None = None,
    ) -> int:
        materialized = list(documents)
        if not materialized:
            raise WorkshopError("empty_documents", "저장할 포트폴리오 문서가 없습니다.")
        with self._lock:
            return self._replace_index(materialized, manifest, expected_active)

    def active_repository(self) -> ActiveRepository | None:
        with self._lock:
            if not self.manifest_path.exists():
                return None
            return ActiveRepository.model_validate_json(self.manifest_path.read_bytes())

    def search(
        self,
        query: str,
        *,
        k: int,
        min_relevance: float = 0.35,
        expected_active: ActiveRepositoryExpectation | None = None,
        code_only: bool = False,
    ) -> list[RetrievedChunk]:
        with self._lock:
            if (
                expected_active is not None
                and self._active_identity() != expected_active.active
            ):
                raise WorkshopError(
                    "repository_changed",
                    "검색하는 동안 활성 저장소가 바뀌었습니다. 질문을 다시 보내주세요.",
                )
            pairs = self._search_pairs(query, k, code_only=code_only)
        return self._search_results(pairs, min_relevance)

    def count(self) -> int:
        with self._lock:
            return len(self._refresh_live_store().get()["ids"])

    def reset(self) -> None:
        with self._lock:
            self._delete_collection(self._LIVE_COLLECTION)
            self.marker_path.unlink(missing_ok=True)
            self.manifest_path.unlink(missing_ok=True)
