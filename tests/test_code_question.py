from unittest.mock import Mock

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    ActiveRepositoryIdentity,
    ChatResult,
    ChatTurn,
    Citation,
    RetrievedChunk,
)
from portfolio.services.conversation import ConversationKind, ConversationService


def active_repository() -> ActiveRepository:
    return ActiveRepository(
        repository="owner/repo",
        commit_sha="commit-a",
        default_branch="main",
        private=False,
        indexed_files=2,
        indexed_chunks=4,
    )


def test_code_question_searches_top_six_and_builds_a_code_answer(monkeypatch):
    active = active_repository()
    chunk = RetrievedChunk(
        content="def login(): pass",
        metadata={
            "repository": "owner/repo",
            "source_path": "accounts/views.py",
            "source_url": (
                "https://github.com/owner/repo/blob/commit-a/"
                "accounts/views.py#L1-L1"
            ),
        },
        relevance=0.9,
    )
    citation = Citation(
        repository="owner/repo",
        source_path="accounts/views.py",
        source_url=str(chunk.metadata["source_url"]),
        relevance=0.9,
    )
    history = [ChatTurn(role="user", content="로그인 코드를 찾아줘")]
    store = Mock()
    store.search.return_value = [chunk]
    model = Mock()
    service = ConversationService(Mock(), store, model)
    answer = Mock(
        return_value=ChatResult(
            answer="login 함수입니다.",
            citations=[citation],
            retrieved=[chunk],
        )
    )
    monkeypatch.setattr("portfolio.services.conversation.answer_with_context", answer)

    reply = service._answer_code_question(active, "로그인은 어디에 있어?", history)

    store.search.assert_called_once_with(
        "로그인은 어디에 있어?",
        k=6,
        min_relevance=0.35,
        expected_active=ActiveRepositoryExpectation(
            active=ActiveRepositoryIdentity(
                repository="owner/repo",
                commit_sha="commit-a",
            )
        ),
    )
    answer.assert_called_once_with(
        model,
        "로그인은 어디에 있어?",
        [chunk],
        history=history,
    )
    assert reply.kind == ConversationKind.CODE_ANSWER
    assert reply.answer == "login 함수입니다."
    assert reply.citations == [citation]
    assert reply.retrieved == [chunk]
