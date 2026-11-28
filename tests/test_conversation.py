import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    ActiveRepositoryIdentity,
    ChatResult,
    Citation,
    IndexStats,
    JDAnalysis,
    RetrievedChunk,
)
from portfolio.errors import WorkshopError
from portfolio.forms import MessageForm
from portfolio.services.conversation import ConversationKind, ConversationService
from portfolio.services.repository_index import RepositoryIndexResult, RepositoryInspection


PUBLIC_URL = "https://github.com/owner/repo"
PRIVATE_URL = "https://github.com/owner/private-repo"


def active(
    repository: str = "owner/repo",
    *,
    commit_sha: str = "commit-a",
    private: bool = False,
) -> ActiveRepository:
    return ActiveRepository(
        repository=repository,
        commit_sha=commit_sha,
        default_branch="main",
        private=private,
        indexed_files=2,
        indexed_chunks=4,
    )


def inspection(
    repository: str = "owner/repo",
    *,
    commit_sha: str = "commit-a",
    private: bool = False,
) -> RepositoryInspection:
    owner, name = repository.split("/", maxsplit=1)
    return RepositoryInspection.model_validate(
        {
            "info": {
                "ref": {
                    "owner": owner,
                    "name": name,
                    "full_name": repository,
                    "html_url": f"https://github.com/{repository}",
                },
                "description": "example",
                "default_branch": "main",
                "private": private,
            },
            "commit_sha": commit_sha,
            "tree_sha": f"tree-{commit_sha}",
        }
    )


def index_result(value: ActiveRepository | None = None) -> RepositoryIndexResult:
    manifest = value or active()
    return RepositoryIndexResult(
        active=manifest,
        stats=IndexStats(
            discovered_files=3,
            selected_files=2,
            indexed_files=manifest.indexed_files,
            indexed_chunks=manifest.indexed_chunks,
            excluded_by_policy=1,
            excluded_by_limit=0,
        ),
        languages={"python": 2},
    )


def expectation(value: ActiveRepository | None) -> ActiveRepositoryExpectation:
    return ActiveRepositoryExpectation(
        active=(
            None
            if value is None
            else ActiveRepositoryIdentity(
                repository=value.repository,
                commit_sha=value.commit_sha,
            )
        )
    )


def service_with(
    *,
    current: ActiveRepository | None = None,
    inspected: RepositoryInspection | None = None,
    indexed: RepositoryIndexResult | None = None,
) -> tuple[ConversationService, Mock, Mock, Mock]:
    index_service = Mock()
    index_service.inspect.return_value = inspected or inspection()
    index_service.index.return_value = indexed or index_result()
    store = Mock()
    store.active_repository.return_value = current
    model = Mock()
    return ConversationService(index_service, store, model), index_service, store, model


def test_first_public_url_indexes_and_returns_ready_reply():
    service, index_service, _, _ = service_with()
    session = {}

    reply = service.handle(session, message=PUBLIC_URL, action=None, history=[])

    index_service.index.assert_called_once_with(
        inspection(),
        private_confirmed=False,
        expected_active=expectation(None),
    )
    assert reply.kind == ConversationKind.INDEX_COMPLETE
    assert reply.active_repository == active()
    assert reply.index_stats == index_result().stats
    assert reply.languages == {"python": 2}
    assert [item.value for item in reply.actions] == ["start_jd"]
    assert session == {"conversation_state": "ready"}


def test_private_url_requires_confirmation_before_index():
    private_inspection = inspection("owner/private-repo", private=True)
    private_active = active("owner/private-repo", private=True)
    service, index_service, _, _ = service_with(
        inspected=private_inspection,
        indexed=index_result(private_active),
    )
    session = {}

    reply = service.handle(session, message=PRIVATE_URL, action=None, history=[])

    assert reply.kind == ConversationKind.CONFIRM_PRIVATE
    assert [item.value for item in reply.actions] == ["confirm_private", "cancel"]
    index_service.index.assert_not_called()
    assert session["conversation_state"] == "waiting_for_private_confirmation"
    assert session["pending_repository"] == {
        "url": PRIVATE_URL,
        "repository": "owner/private-repo",
        "commit_sha": "commit-a",
        "private": True,
        "expected_active": None,
    }

    confirmed = service.handle(
        session,
        message="",
        action="confirm_private",
        history=[],
    )

    assert index_service.inspect.call_count == 2
    index_service.index.assert_called_once_with(
        private_inspection,
        private_confirmed=True,
        expected_active=expectation(None),
    )
    assert confirmed.kind == ConversationKind.INDEX_COMPLETE
    assert session == {"conversation_state": "ready"}


def test_new_url_requires_replace_confirmation_and_cancel_keeps_active():
    current = active("owner/a")
    target_inspection = inspection("owner/b", commit_sha="commit-b")
    service, index_service, store, _ = service_with(
        current=current,
        inspected=target_inspection,
    )
    session = {"conversation_state": "ready"}

    reply = service.handle(
        session,
        message="https://github.com/owner/b",
        action=None,
        history=[],
    )

    assert reply.kind == ConversationKind.CONFIRM_REPLACE
    assert reply.active_repository == current
    assert [item.value for item in reply.actions] == ["confirm_replace", "cancel"]
    index_service.index.assert_not_called()

    cancelled = service.handle(session, message="", action="cancel", history=[])

    assert cancelled.kind == ConversationKind.MESSAGE
    assert cancelled.active_repository == current
    assert session == {"conversation_state": "ready"}
    store.active_repository.assert_called()


def test_private_replacement_uses_one_private_confirmation():
    current = active("owner/a")
    target_inspection = inspection("owner/b", commit_sha="commit-b", private=True)
    target = active("owner/b", commit_sha="commit-b", private=True)
    service, index_service, _, _ = service_with(
        current=current,
        inspected=target_inspection,
        indexed=index_result(target),
    )
    session = {"conversation_state": "ready"}

    reply = service.handle(
        session,
        message="https://github.com/owner/b",
        action=None,
        history=[],
    )

    assert reply.kind == ConversationKind.CONFIRM_PRIVATE
    assert "교체" in reply.assistant_message
    assert "Upstage" in reply.assistant_message
    service.handle(session, message="", action="confirm_private", history=[])
    index_service.index.assert_called_once_with(
        target_inspection,
        private_confirmed=True,
        expected_active=expectation(current),
    )


def test_same_repository_same_commit_is_a_no_op():
    current = active()
    service, index_service, _, _ = service_with(current=current)
    session = {"conversation_state": "ready"}

    reply = service.handle(session, message=PUBLIC_URL, action=None, history=[])

    assert reply.kind == ConversationKind.MESSAGE
    assert reply.active_repository == current
    assert "이미" in reply.assistant_message
    index_service.index.assert_not_called()
    assert session == {"conversation_state": "ready"}


def test_same_repository_new_commit_requires_refresh_confirmation():
    current = active(commit_sha="old-commit")
    latest = inspection(commit_sha="new-commit")
    service, index_service, _, _ = service_with(current=current, inspected=latest)
    session = {"conversation_state": "ready"}

    reply = service.handle(session, message=PUBLIC_URL, action=None, history=[])

    assert reply.kind == ConversationKind.CONFIRM_REPLACE
    assert "최신" in reply.assistant_message
    index_service.index.assert_not_called()
    assert session["pending_repository"]["commit_sha"] == "new-commit"


def test_same_private_repository_new_commit_uses_refresh_and_transfer_warning():
    current = active(private=True, commit_sha="old-commit")
    latest = inspection(private=True, commit_sha="new-commit")
    service, index_service, _, _ = service_with(current=current, inspected=latest)
    session = {"conversation_state": "ready"}

    reply = service.handle(session, message=PUBLIC_URL, action=None, history=[])

    assert reply.kind == ConversationKind.CONFIRM_PRIVATE
    assert "최신 코드로 갱신" in reply.assistant_message
    assert "Upstage" in reply.assistant_message
    assert "교체" not in reply.assistant_message
    index_service.index.assert_not_called()
    assert session["pending_repository"]["expected_active"] == {
        "repository": "owner/repo",
        "commit_sha": "old-commit",
    }


def test_start_jd_action_consumes_next_message_as_jd(monkeypatch):
    current = active()
    service, _, store, model = service_with(current=current)
    analysis = JDAnalysis(
        score=50,
        requirements=[],
        strengths=[],
        gaps=[],
        actions=["a", "b", "c"],
        interview_questions=["q1", "q2", "q3"],
        disclaimer="코드 근거만 분석합니다.",
        retrieved=[],
    )
    analyze = Mock(return_value=analysis)
    monkeypatch.setattr("portfolio.services.conversation.analyze_jd", analyze)
    session = {"conversation_state": "ready"}

    prompt = service.handle(session, message="", action="start_jd", history=[])

    assert prompt.kind == ConversationKind.REQUEST_JD
    assert session == {"conversation_state": "waiting_for_jd"}

    result = service.handle(
        session,
        message="Django와 Python 기반 서비스 개발 경험이 필요합니다.",
        action=None,
        history=[],
    )

    analyze.assert_called_once_with(
        model,
        store,
        "Django와 Python 기반 서비스 개발 경험이 필요합니다.",
        expected_active=expectation(current),
    )
    assert result.kind == ConversationKind.JD_RESULT
    assert result.jd_analysis == analysis
    assert result.retrieved == []
    assert session == {"conversation_state": "ready"}


def test_short_jd_is_rejected_and_waiting_state_is_retained():
    service, _, _, _ = service_with(current=active())
    session = {"conversation_state": "waiting_for_jd"}

    with pytest.raises(WorkshopError) as error:
        service.handle(session, message="짧은 JD", action=None, history=[])

    assert error.value.code == "invalid_jd"
    assert session == {"conversation_state": "waiting_for_jd"}


def test_question_without_active_repository_requests_url_without_model_call():
    service, _, store, model = service_with(current=None)
    session = {}

    reply = service.handle(session, message="로그인은 어떻게 구현했어?", action=None, history=[])

    assert reply.kind == ConversationKind.MESSAGE
    assert "GitHub 저장소" in reply.assistant_message
    store.search.assert_not_called()
    model.invoke.assert_not_called()
    assert session == {"conversation_state": "waiting_for_repository"}


@pytest.mark.parametrize(
    "value",
    [
        "http://github.com/owner/repo",
        "github.com/owner/repo",
        "https://github.com/owner/repo/issues",
        "https://gitlab.com/owner/repo",
    ],
)
def test_malformed_url_like_input_is_rejected(value):
    service, index_service, _, _ = service_with()

    with pytest.raises(WorkshopError) as error:
        service.handle({}, message=value, action=None, history=[])

    assert error.value.code == "invalid_repository_url"
    index_service.inspect.assert_not_called()


def test_github_url_inside_a_question_is_not_repository_routing(monkeypatch):
    current = active()
    service, index_service, store, model = service_with(current=current)
    store.search.return_value = []
    answer = Mock(return_value=ChatResult(answer="근거 없음", citations=[], retrieved=[]))
    monkeypatch.setattr("portfolio.services.conversation.answer_with_context", answer)
    question = "https://github.com/owner/other 링크와 현재 구현의 차이는?"

    reply = service.handle({}, message=question, action=None, history=[])

    index_service.inspect.assert_not_called()
    store.search.assert_called_once_with(
        question,
        k=6,
        min_relevance=0.35,
        expected_active=expectation(current),
    )
    answer.assert_called_once_with(model, question, [], history=[])
    assert reply.kind == ConversationKind.CODE_ANSWER


@pytest.mark.parametrize(
    ("state", "action"),
    [
        ("ready", "confirm_replace"),
        ("waiting_for_repository", "confirm_private"),
        ("ready", "cancel"),
        ("waiting_for_jd", "start_jd"),
    ],
)
def test_invalid_action_state_pair_is_rejected(state, action):
    service, _, _, _ = service_with(current=active())

    with pytest.raises(WorkshopError) as error:
        service.handle(
            {"conversation_state": state},
            message="",
            action=action,
            history=[],
        )

    assert error.value.code == "invalid_conversation_action"


def test_confirmation_reinspects_and_rejects_changed_identity():
    initial = inspection("owner/b", commit_sha="commit-b")
    changed = inspection("owner/b", commit_sha="commit-c")
    service, index_service, _, _ = service_with(current=active("owner/a"), inspected=initial)
    session = {"conversation_state": "ready"}
    service.handle(
        session,
        message="https://github.com/owner/b",
        action=None,
        history=[],
    )
    index_service.inspect.return_value = changed

    with pytest.raises(WorkshopError) as error:
        service.handle(session, message="", action="confirm_replace", history=[])

    assert error.value.code == "repository_changed"
    index_service.index.assert_not_called()
    assert session == {"conversation_state": "ready"}


def test_confirmation_rejects_when_another_session_replaced_active_repository():
    current = active("owner/a", commit_sha="commit-a")
    target = inspection("owner/b", commit_sha="commit-b")
    service, index_service, store, _ = service_with(current=current, inspected=target)
    session = {"conversation_state": "ready"}
    service.handle(
        session,
        message="https://github.com/owner/b",
        action=None,
        history=[],
    )
    store.active_repository.return_value = active("owner/c", commit_sha="commit-c")

    with pytest.raises(WorkshopError) as error:
        service.handle(session, message="", action="confirm_replace", history=[])

    assert error.value.code == "repository_changed"
    index_service.index.assert_not_called()
    index_service.inspect.assert_called_once_with("https://github.com/owner/b")
    assert session == {"conversation_state": "ready"}


def test_private_confirmation_rejects_no_active_to_active_race():
    target = inspection("owner/private-repo", private=True)
    service, index_service, store, _ = service_with(current=None, inspected=target)
    session = {}
    service.handle(session, message=PRIVATE_URL, action=None, history=[])
    store.active_repository.return_value = active("owner/other")

    with pytest.raises(WorkshopError) as error:
        service.handle(session, message="", action="confirm_private", history=[])

    assert error.value.code == "repository_changed"
    index_service.index.assert_not_called()
    index_service.inspect.assert_called_once_with(PRIVATE_URL)
    assert session == {"conversation_state": "ready"}


def test_confirmation_rejects_non_boolean_pending_private_identity():
    private_inspection = inspection("owner/private-repo", private=True)
    service, index_service, _, _ = service_with(inspected=private_inspection)
    session = {}
    service.handle(session, message=PRIVATE_URL, action=None, history=[])
    session["pending_repository"]["private"] = 1

    with pytest.raises(WorkshopError) as error:
        service.handle(session, message="", action="confirm_private", history=[])

    assert error.value.code == "repository_changed"
    index_service.index.assert_not_called()
    assert session == {"conversation_state": "waiting_for_repository"}


def test_confirmation_failure_clears_pending_and_keeps_active_repository():
    current = active("owner/a")
    target_inspection = inspection("owner/b", commit_sha="commit-b")
    service, index_service, store, _ = service_with(
        current=current,
        inspected=target_inspection,
    )
    session = {"conversation_state": "ready"}
    service.handle(
        session,
        message="https://github.com/owner/b",
        action=None,
        history=[],
    )
    saved_pending = deepcopy(session["pending_repository"])
    index_service.index.side_effect = WorkshopError("embedding_failed", "다시 시도해주세요.")

    with pytest.raises(WorkshopError):
        service.handle(session, message="", action="confirm_replace", history=[])

    assert saved_pending["repository"] == "owner/b"
    assert session == {"conversation_state": "ready"}
    assert store.active_repository.return_value == current


def test_code_question_uses_top_six_and_returns_server_citations(monkeypatch):
    current = active()
    chunk = RetrievedChunk(
        content="def login(): pass",
        metadata={
            "repository": "owner/repo",
            "source_path": "accounts/views.py",
            "source_url": "https://github.com/owner/repo/blob/commit-a/accounts/views.py#L1-L1",
        },
        relevance=0.9,
    )
    citation = Citation(
        repository="owner/repo",
        source_path="accounts/views.py",
        source_url="https://github.com/owner/repo/blob/commit-a/accounts/views.py#L1-L1",
        relevance=0.9,
    )
    service, _, store, model = service_with(current=current)
    store.search.return_value = [chunk]
    result = ChatResult(answer="login 함수입니다.", citations=[citation], retrieved=[chunk])
    answer = Mock(return_value=result)
    monkeypatch.setattr("portfolio.services.conversation.answer_with_context", answer)

    reply = service.handle(
        {"conversation_state": "ready"},
        message="로그인은 어디에 있어?",
        action=None,
        history=[],
    )

    store.search.assert_called_once_with(
        "로그인은 어디에 있어?",
        k=6,
        min_relevance=0.35,
        expected_active=expectation(current),
    )
    answer.assert_called_once_with(model, "로그인은 어디에 있어?", [chunk], history=[])
    assert reply.kind == ConversationKind.CODE_ANSWER
    assert reply.answer == "login 함수입니다."
    assert reply.citations == [citation]
    assert reply.retrieved == [chunk]


def test_code_question_rejects_repository_replaced_after_active_read(monkeypatch):
    current = active("owner/a", commit_sha="commit-a")
    service, _, store, _ = service_with(current=current)
    store.search.side_effect = WorkshopError(
        "repository_changed",
        "활성 저장소가 바뀌었습니다.",
    )
    answer = Mock()
    monkeypatch.setattr("portfolio.services.conversation.answer_with_context", answer)

    with pytest.raises(WorkshopError) as error:
        service.handle(
            {"conversation_state": "ready"},
            message="인증 코드는 어디에 있어?",
            action=None,
            history=[],
        )

    assert error.value.code == "repository_changed"
    store.search.assert_called_once_with(
        "인증 코드는 어디에 있어?",
        k=6,
        min_relevance=0.35,
        expected_active=expectation(current),
    )
    answer.assert_not_called()


def test_message_form_normalizes_action_and_recent_history():
    history = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"turn {index}"}
        for index in range(8)
    ]
    form = MessageForm(
        {
            "message": "  질문입니다  ",
            "action": "",
            "history": json.dumps(history),
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["message"] == "질문입니다"
    assert form.cleaned_data["action"] is None
    assert [turn.content for turn in form.cleaned_data["history"]] == [
        "turn 2",
        "turn 3",
        "turn 4",
        "turn 5",
        "turn 6",
        "turn 7",
    ]


@pytest.mark.parametrize("payload", [{}, {"message": "   ", "action": ""}])
def test_message_form_requires_message_or_action(payload):
    form = MessageForm(payload)

    assert not form.is_valid()
    assert "__all__" in form.errors


@pytest.mark.parametrize(
    "action",
    ["confirm_replace", "confirm_private", "cancel", "start_jd"],
)
def test_message_form_rejects_message_combined_with_action(action):
    form = MessageForm({"message": "함께 보내면 안 됩니다", "action": action})

    assert not form.is_valid()
    assert "__all__" in form.errors


def test_message_form_rejects_unknown_action_and_non_list_history():
    unknown = MessageForm({"message": "", "action": "delete_repository"})
    bad_history = MessageForm({"message": "질문", "action": "", "history": '{"role":"user"}'})

    assert not unknown.is_valid()
    assert "action" in unknown.errors
    assert not bad_history.is_valid()
    assert "history" in bad_history.errors


def pending(repository: str, *, private: bool, expected_active: dict | None) -> dict:
    return {
        "url": f"https://github.com/{repository}",
        "repository": repository,
        "commit_sha": "commit-b",
        "private": private,
        "expected_active": expected_active,
    }


def test_session_reply_restores_pending_replace_confirmation():
    saved = pending(
        "owner/next",
        private=False,
        expected_active={"repository": "owner/repo", "commit_sha": "commit-a"},
    )
    session = {
        "conversation_state": "waiting_for_replace_confirmation",
        "pending_repository": saved,
    }

    reply = ConversationService.session_reply(session, active())

    assert reply.kind == ConversationKind.CONFIRM_REPLACE
    assert (
        reply.assistant_message
        == "현재 owner/repo 저장소를 owner/next 저장소로 교체할지 선택해주세요."
    )
    assert [action.value for action in reply.actions] == ["confirm_replace", "cancel"]
    assert session == {
        "conversation_state": "waiting_for_replace_confirmation",
        "pending_repository": saved,
    }


def test_session_reply_drops_pending_saved_against_another_active_repository():
    session = {
        "conversation_state": "waiting_for_private_confirmation",
        "pending_repository": pending(
            "owner/private-repo",
            private=True,
            expected_active={"repository": "owner/repo", "commit_sha": "old-commit"},
        ),
    }

    reply = ConversationService.session_reply(session, active())

    assert reply.kind == ConversationKind.MESSAGE
    assert [action.value for action in reply.actions] == ["start_jd"]
    assert session == {"conversation_state": "ready"}
