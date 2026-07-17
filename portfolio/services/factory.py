from functools import lru_cache

from langchain_upstage import ChatUpstage, UpstageEmbeddings

from portfolio.domain import SourceLimits
from portfolio.errors import WorkshopError
from portfolio.runtime import WorkshopSettings
from portfolio.services.github_client import FixtureGitHubClient, GitHubClient
from portfolio.services.conversation import ConversationService
from portfolio.services.repository_index import RepositoryIndexService
from portfolio.services.vector_store import PortfolioVectorStore


@lru_cache(maxsize=1)
def get_settings() -> WorkshopSettings:
    return WorkshopSettings()


def _upstage_key(settings: WorkshopSettings) -> str:
    if settings.upstage_api_key is None:
        raise WorkshopError("upstage_missing", "UPSTAGE_API_KEY를 .env에 설정해주세요.", status=503)
    return settings.upstage_api_key.get_secret_value()


@lru_cache(maxsize=1)
def get_github_client() -> GitHubClient | FixtureGitHubClient:
    settings = get_settings()
    if settings.use_sample_github:
        return FixtureGitHubClient.from_default_fixture()
    token = settings.github_token.get_secret_value() if settings.github_token else None
    return GitHubClient(token=token)


@lru_cache(maxsize=1)
def get_embeddings() -> UpstageEmbeddings:
    settings = get_settings()
    return UpstageEmbeddings(
        api_key=_upstage_key(settings),
        model=settings.upstage_embedding_model,
    )


@lru_cache(maxsize=1)
def get_vector_store() -> PortfolioVectorStore:
    settings = get_settings()
    return PortfolioVectorStore(settings.chroma_path, get_embeddings())


@lru_cache(maxsize=1)
def get_repository_index_service() -> RepositoryIndexService:
    return RepositoryIndexService(
        github=get_github_client(),
        vector_store=get_vector_store(),
        limits=SourceLimits(),
    )


@lru_cache(maxsize=1)
def get_chat_model() -> ChatUpstage:
    settings = get_settings()
    return ChatUpstage(
        api_key=_upstage_key(settings),
        model=settings.upstage_chat_model,
        temperature=0.1,
        max_tokens=1_600,
    )


@lru_cache(maxsize=1)
def get_conversation_service() -> ConversationService:
    return ConversationService(
        get_repository_index_service(),
        get_vector_store(),
        get_chat_model(),
    )
