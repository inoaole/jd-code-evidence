from collections import Counter

from pydantic import BaseModel, Field

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    IndexStats,
    RepositoryInfo,
    SourceLimits,
)
from portfolio.errors import WorkshopError
from portfolio.services.code_documents import build_code_documents
from portfolio.services.github_client import FixtureGitHubClient, GitHubClient
from portfolio.services.repository_url import parse_github_repository_url
from portfolio.services.source_policy import select_source_candidates
from portfolio.services.vector_store import PortfolioVectorStore


class RepositoryInspection(BaseModel):
    info: RepositoryInfo
    commit_sha: str
    tree_sha: str


class RepositoryIndexResult(BaseModel):
    active: ActiveRepository
    stats: IndexStats
    languages: dict[str, int] = Field(default_factory=dict)


class RepositoryIndexService:
    def __init__(
        self,
        github: GitHubClient | FixtureGitHubClient,
        vector_store: PortfolioVectorStore,
        limits: SourceLimits,
    ):
        self.github = github
        self.vector_store = vector_store
        self.limits = limits

    def inspect(self, url: str) -> RepositoryInspection:
        ref = parse_github_repository_url(url)
        info = self.github.inspect_repository(ref)
        commit_sha, tree_sha = self.github.resolve_default_revision(info)
        return RepositoryInspection(
            info=info,
            commit_sha=commit_sha,
            tree_sha=tree_sha,
        )

    def index(
        self,
        inspection: RepositoryInspection,
        *,
        private_confirmed: bool,
        expected_active: ActiveRepositoryExpectation | None = None,
    ) -> RepositoryIndexResult:
        if inspection.info.private and not private_confirmed:
            raise WorkshopError(
                "private_confirmation_required",
                "비공개 코드의 외부 모델 전송 확인이 필요합니다.",
            )

        candidates, tree_truncated = self.github.list_tree(
            inspection.info.ref,
            inspection.tree_sha,
        )
        selection = select_source_candidates(
            candidates,
            max_files=self.limits.max_files,
            max_total_bytes=self.limits.max_total_bytes,
            max_file_bytes=self.limits.max_file_bytes,
        )
        files, unreadable_files = self.github.fetch_source_files(
            inspection.info.ref,
            selection.selected,
            max_workers=self.limits.max_workers,
        )
        documents, chunk_excluded = build_code_documents(
            inspection.info,
            inspection.commit_sha,
            files,
            max_chunks=self.limits.max_chunks,
        )
        if not documents:
            raise WorkshopError(
                "empty_repository",
                "분석할 수 있는 코드 파일을 찾지 못했습니다.",
            )

        language_by_path: dict[str, str] = {}
        for document in documents:
            path = str(document.metadata["source_path"])
            language_by_path.setdefault(path, str(document.metadata["language"]))
        languages = dict(Counter(language_by_path.values()))
        indexed_files = len(language_by_path)
        indexed_chunks = len(documents)
        active = ActiveRepository(
            repository=inspection.info.ref.full_name,
            commit_sha=inspection.commit_sha,
            default_branch=inspection.info.default_branch,
            private=inspection.info.private,
            indexed_files=indexed_files,
            indexed_chunks=indexed_chunks,
        )
        stats = IndexStats(
            discovered_files=len(candidates),
            selected_files=len(selection.selected),
            indexed_files=indexed_files,
            indexed_chunks=indexed_chunks,
            excluded_by_policy=selection.excluded_by_policy,
            excluded_by_limit=selection.excluded_by_limit,
            excluded_by_chunk_limit=len(chunk_excluded),
            unreadable_files=unreadable_files,
            tree_truncated=tree_truncated,
        )
        if expected_active is None:
            self.vector_store.reset_and_index(documents, active)
        else:
            self.vector_store.reset_and_index(
                documents,
                active,
                expected_active=expected_active,
            )
        return RepositoryIndexResult(
            active=active,
            stats=stats,
            languages=languages,
        )
