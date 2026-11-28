from collections.abc import MutableMapping, Sequence
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from portfolio.domain import (
    ActiveRepository,
    ActiveRepositoryExpectation,
    ChatTurn,
    Citation,
    IndexStats,
    JDAnalysis,
    RetrievedChunk,
)
from portfolio.errors import WorkshopError
from portfolio.services.jd_analyzer import analyze_jd
from portfolio.services.rag import ChatModel, answer_with_context
from portfolio.services.repository_index import (
    RepositoryIndexResult,
    RepositoryIndexService,
    RepositoryInspection,
)
from portfolio.services.repository_url import parse_github_repository_url
from portfolio.services.vector_store import PortfolioVectorStore


class ConversationKind(StrEnum):
    MESSAGE = "message"
    CONFIRM_REPLACE = "confirm_replace"
    CONFIRM_PRIVATE = "confirm_private"
    INDEX_COMPLETE = "index_complete"
    CODE_ANSWER = "code_answer"
    REQUEST_JD = "request_jd"
    JD_RESULT = "jd_result"


ConversationActionValue = Literal["confirm_replace", "confirm_private", "cancel", "start_jd"]


class ConversationAction(BaseModel):
    value: ConversationActionValue
    label: str


class ConversationReply(BaseModel):
    kind: ConversationKind
    assistant_message: str
    actions: list[ConversationAction] = Field(default_factory=list)
    active_repository: ActiveRepository | None = None
    index_stats: IndexStats | None = None
    languages: dict[str, int] = Field(default_factory=dict)
    answer: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    retrieved: list[RetrievedChunk] = Field(default_factory=list)
    jd_analysis: JDAnalysis | None = None


_WAITING_FOR_REPOSITORY = "waiting_for_repository"
_READY = "ready"
_WAITING_FOR_REPLACE = "waiting_for_replace_confirmation"
_WAITING_FOR_PRIVATE = "waiting_for_private_confirmation"
_WAITING_FOR_JD = "waiting_for_jd"
_KNOWN_STATES = {
    _WAITING_FOR_REPOSITORY,
    _READY,
    _WAITING_FOR_REPLACE,
    _WAITING_FOR_PRIVATE,
    _WAITING_FOR_JD,
}
_PENDING_KEY = "pending_repository"


def _actions(*items: tuple[ConversationActionValue, str]) -> list[ConversationAction]:
    return [ConversationAction(value=value, label=label) for value, label in items]


def _state_for(active: ActiveRepository | None) -> str:
    return _READY if active is not None else _WAITING_FOR_REPOSITORY


def _is_url_like(message: str) -> bool:
    stripped = message.strip()
    if not stripped or any(character.isspace() for character in stripped):
        return False
    return "://" in stripped or stripped.startswith(("github.com/", "www.github.com/"))


def _active_identity(active: ActiveRepository | None) -> dict[str, str] | None:
    if active is None:
        return None
    return {
        "repository": active.repository,
        "commit_sha": active.commit_sha,
    }


def _active_expectation(
    active: ActiveRepository | None,
) -> ActiveRepositoryExpectation:
    return ActiveRepositoryExpectation(active=_active_identity(active))


def _pending_identity(
    inspection: RepositoryInspection,
    url: str,
    active: ActiveRepository | None,
) -> dict[str, Any]:
    return {
        "url": url,
        "repository": inspection.info.ref.full_name,
        "commit_sha": inspection.commit_sha,
        "private": inspection.info.private,
        "expected_active": _active_identity(active),
    }


def _valid_active_identity(value: object) -> bool:
    return value is None or (
        isinstance(value, dict)
        and set(value) == {"repository", "commit_sha"}
        and all(
            isinstance(value[field], str) and bool(value[field])
            for field in ("repository", "commit_sha")
        )
    )


def _valid_pending(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"url", "repository", "commit_sha", "private", "expected_active"}
        and all(
            isinstance(value[field], str) and bool(value[field])
            for field in ("url", "repository", "commit_sha")
        )
        and isinstance(value["private"], bool)
        and _valid_active_identity(value["expected_active"])
    )


def _pending_identity_matches(
    pending: dict[Any, Any],
    expected: dict[str, Any],
) -> bool:
    return _valid_pending(pending) and all(pending[field] == expected[field] for field in expected)


class ConversationService:
    def __init__(
        self,
        repository_index: RepositoryIndexService,
        vector_store: PortfolioVectorStore,
        chat_model: ChatModel,
    ):
        self.repository_index = repository_index
        self.vector_store = vector_store
        self.chat_model = chat_model

    def handle(
        self,
        session: MutableMapping[str, Any],
        *,
        message: str,
        action: str | None,
        history: Sequence[ChatTurn],
    ) -> ConversationReply:
        active = self.vector_store.active_repository()
        state = session.get("conversation_state")
        if state not in _KNOWN_STATES:
            state = _state_for(active)
            session["conversation_state"] = state

        normalized_action = action or None
        self._validate_action(state, normalized_action, active)

        if normalized_action == "cancel":
            self._clear_pending(session, active)
            return ConversationReply(
                kind=ConversationKind.MESSAGE,
                assistant_message=(
                    f"교체를 취소했어요. {active.repository} 저장소를 계속 사용합니다."
                    if active
                    else "취소했어요. 분석할 GitHub 저장소 URL을 보내주세요."
                ),
                active_repository=active,
            )

        if normalized_action in {"confirm_replace", "confirm_private"}:
            return self._confirm_repository(session, normalized_action, active)

        if normalized_action == "start_jd":
            session.pop(_PENDING_KEY, None)
            session["conversation_state"] = _WAITING_FOR_JD
            return ConversationReply(
                kind=ConversationKind.REQUEST_JD,
                assistant_message="채용 공고 내용을 붙여넣어 주세요.",
                active_repository=active,
            )

        if state in {_WAITING_FOR_REPLACE, _WAITING_FOR_PRIVATE}:
            raise WorkshopError(
                "invalid_conversation_action",
                "계속하거나 취소할지 확인 버튼을 선택해주세요.",
            )

        normalized_message = message.strip()
        if state == _WAITING_FOR_JD:
            if len(normalized_message) < 20:
                raise WorkshopError(
                    "invalid_jd",
                    "분석할 채용 공고 내용을 20자 이상 입력해주세요.",
                )
            analysis = analyze_jd(
                self.chat_model,
                self.vector_store,
                normalized_message,
                expected_active=_active_expectation(active),
            )
            session["conversation_state"] = _READY
            return ConversationReply(
                kind=ConversationKind.JD_RESULT,
                assistant_message=f"JD 코드 근거 적합도는 {analysis.score}점입니다.",
                actions=_actions(("start_jd", "다른 JD 분석")),
                active_repository=active,
                retrieved=analysis.retrieved,
                jd_analysis=analysis,
            )

        repository_url = self._repository_url(normalized_message)
        if repository_url is not None:
            inspection = self.repository_index.inspect(repository_url)
            return self._route_repository(session, repository_url, inspection, active)

        if active is None:
            session.pop(_PENDING_KEY, None)
            session["conversation_state"] = _WAITING_FOR_REPOSITORY
            return ConversationReply(
                kind=ConversationKind.MESSAGE,
                assistant_message=(
                    "먼저 분석할 GitHub 저장소 URL을 보내주세요. "
                    "형식: https://github.com/owner/repository"
                ),
            )

        reply = self._answer_code_question(active, normalized_message, history)
        session["conversation_state"] = _READY
        return reply

    @staticmethod
    def session_reply(
        session: MutableMapping[str, Any],
        active: ActiveRepository | None,
    ) -> ConversationReply:
        """Rebuild the reply for a page reload from the saved session state."""
        state = session.get("conversation_state")
        pending = session.get(_PENDING_KEY)
        expected_active = _active_identity(active)
        pending_is_valid = _valid_pending(pending) and pending["expected_active"] == expected_active

        if state == _WAITING_FOR_REPLACE and pending_is_valid and pending["private"] is False:
            replacement = (
                f"현재 {active.repository} 저장소를 {pending['repository']} 저장소로 교체할지 "
                if active
                else f"{pending['repository']} 저장소로 교체할지 "
            )
            reply = ConversationReply(
                kind=ConversationKind.CONFIRM_REPLACE,
                assistant_message=f"{replacement}선택해주세요.",
                actions=_actions(("confirm_replace", "교체하기"), ("cancel", "취소")),
                active_repository=active,
            )
        elif state == _WAITING_FOR_PRIVATE and pending_is_valid and pending["private"] is True:
            if active and active.repository == pending["repository"]:
                replacement = f"{active.repository} 저장소의 최신 코드로 갱신합니다. "
            elif active:
                replacement = f"현재 {active.repository} 저장소를 {pending['repository']} 저장소로 교체합니다. "
            else:
                replacement = ""
            reply = ConversationReply(
                kind=ConversationKind.CONFIRM_PRIVATE,
                assistant_message=(
                    f"{replacement}{pending['repository']} 저장소는 비공개 저장소입니다. "
                    "코드 Chunk가 Upstage API로 전송됩니다. GitHub Token은 전송되지 않습니다. "
                    "계속할지 선택해주세요."
                ),
                actions=_actions(("confirm_private", "계속하기"), ("cancel", "취소")),
                active_repository=active,
            )
        elif state == _WAITING_FOR_JD and active is not None:
            reply = ConversationReply(
                kind=ConversationKind.REQUEST_JD,
                assistant_message="채용 공고 내용을 붙여넣어 주세요.",
                active_repository=active,
            )
        elif active is not None:
            state = _READY
            session.pop(_PENDING_KEY, None)
            reply = ConversationReply(
                kind=ConversationKind.MESSAGE,
                assistant_message=(
                    f"{active.repository} 저장소가 준비되어 있어요. "
                    "코드에 관해 질문하거나 JD 코드 근거 적합도를 분석할 수 있습니다."
                ),
                actions=_actions(("start_jd", "JD 적합도 분석")),
                active_repository=active,
            )
        else:
            state = _WAITING_FOR_REPOSITORY
            session.pop(_PENDING_KEY, None)
            reply = ConversationReply(
                kind=ConversationKind.MESSAGE,
                assistant_message=(
                    "안녕하세요! 분석하고 싶은 GitHub 저장소 URL을 보내주세요. "
                    "형식: https://github.com/owner/repository"
                ),
            )

        session["conversation_state"] = state
        return reply

    def _answer_code_question(
        self,
        active: ActiveRepository,
        message: str,
        history: Sequence[ChatTurn],
    ) -> ConversationReply:
        chunks = self.vector_store.search(
            message,
            k=6,
            min_relevance=0.35,
            expected_active=_active_expectation(active),
        )
        result = answer_with_context(self.chat_model, message, chunks, history=history)
        return ConversationReply(
            kind=ConversationKind.CODE_ANSWER,
            assistant_message=result.answer,
            actions=_actions(("start_jd", "JD 적합도 분석")),
            active_repository=active,
            answer=result.answer,
            citations=result.citations,
            retrieved=result.retrieved,
        )

    @staticmethod
    def _validate_action(
        state: str,
        action: str | None,
        active: ActiveRepository | None,
    ) -> None:
        if action is None:
            return
        allowed_by_state = {
            _WAITING_FOR_REPLACE: {"confirm_replace", "cancel"},
            _WAITING_FOR_PRIVATE: {"confirm_private", "cancel"},
            _READY: {"start_jd"} if active is not None else set(),
        }
        if action not in allowed_by_state.get(state, set()):
            raise WorkshopError(
                "invalid_conversation_action",
                "현재 대화 상태에서 사용할 수 없는 동작입니다.",
            )

    @staticmethod
    def _repository_url(message: str) -> str | None:
        if not _is_url_like(message):
            return None
        ref = parse_github_repository_url(message)
        return ref.html_url

    def _route_repository(
        self,
        session: MutableMapping[str, Any],
        url: str,
        inspection: RepositoryInspection,
        active: ActiveRepository | None,
    ) -> ConversationReply:
        if (
            active is not None
            and active.repository == inspection.info.ref.full_name
            and active.commit_sha == inspection.commit_sha
        ):
            self._clear_pending(session, active)
            return ConversationReply(
                kind=ConversationKind.MESSAGE,
                assistant_message=f"{active.repository} 저장소는 이미 최신 코드로 준비되어 있어요.",
                actions=_actions(("start_jd", "JD 적합도 분석")),
                active_repository=active,
            )

        if inspection.info.private:
            self._set_pending(session, url, inspection, active, _WAITING_FOR_PRIVATE)
            if active and active.repository == inspection.info.ref.full_name:
                replacement = f"{active.repository} 저장소의 최신 코드로 갱신합니다. "
            elif active:
                replacement = (
                    f"현재 {active.repository} 저장소를 "
                    f"{inspection.info.ref.full_name} 저장소로 교체합니다. "
                )
            else:
                replacement = ""
            return ConversationReply(
                kind=ConversationKind.CONFIRM_PRIVATE,
                assistant_message=(
                    f"{replacement}이 저장소는 비공개 저장소입니다. "
                    "코드 Chunk가 임베딩과 답변 생성을 위해 Upstage API로 전송됩니다. "
                    "GitHub Token은 전송되지 않습니다. 계속할까요?"
                ),
                actions=_actions(
                    ("confirm_private", "계속하기"),
                    ("cancel", "취소"),
                ),
                active_repository=active,
            )

        if active is not None:
            self._set_pending(session, url, inspection, active, _WAITING_FOR_REPLACE)
            same_repository = active.repository == inspection.info.ref.full_name
            message = (
                f"{active.repository} 저장소의 최신 코드로 갱신할까요?"
                if same_repository
                else (
                    f"현재 {active.repository} 저장소를 분석하고 있어요. "
                    f"{inspection.info.ref.full_name} 저장소로 교체할까요?"
                )
            )
            return ConversationReply(
                kind=ConversationKind.CONFIRM_REPLACE,
                assistant_message=message,
                actions=_actions(
                    ("confirm_replace", "교체하기" if not same_repository else "갱신하기"),
                    ("cancel", "취소"),
                ),
                active_repository=active,
            )

        return self._index_repository(
            session,
            inspection,
            private_confirmed=False,
            expected_active=ActiveRepositoryExpectation(active=None),
        )

    def _confirm_repository(
        self,
        session: MutableMapping[str, Any],
        action: str,
        active: ActiveRepository | None,
    ) -> ConversationReply:
        pending = session.get(_PENDING_KEY)
        self._clear_pending(session, active)
        if not isinstance(pending, dict):
            raise WorkshopError(
                "invalid_conversation_action",
                "확인할 저장소 정보가 없습니다. URL을 다시 보내주세요.",
            )
        url = pending.get("url")
        if not isinstance(url, str):
            raise WorkshopError(
                "invalid_conversation_action",
                "확인할 저장소 정보가 없습니다. URL을 다시 보내주세요.",
            )
        pending_active = pending.get("expected_active")
        if not _valid_active_identity(pending_active) or pending_active != _active_identity(active):
            raise WorkshopError(
                "repository_changed",
                "확인하는 동안 활성 저장소가 바뀌었습니다. URL을 다시 보내주세요.",
            )
        latest = self.repository_index.inspect(url)
        expected = _pending_identity(latest, url, active)
        if not _pending_identity_matches(pending, expected):
            raise WorkshopError(
                "repository_changed",
                "확인하는 동안 저장소 상태가 바뀌었습니다. URL을 다시 보내주세요.",
            )
        return self._index_repository(
            session,
            latest,
            private_confirmed=action == "confirm_private",
            expected_active=ActiveRepositoryExpectation(active=pending["expected_active"]),
        )

    def _index_repository(
        self,
        session: MutableMapping[str, Any],
        inspection: RepositoryInspection,
        *,
        private_confirmed: bool,
        expected_active: ActiveRepositoryExpectation,
    ) -> ConversationReply:
        try:
            result = self.repository_index.index(
                inspection,
                private_confirmed=private_confirmed,
                expected_active=expected_active,
            )
        except Exception:
            self._clear_pending(session, self.vector_store.active_repository())
            raise
        self._clear_pending(session, result.active)
        return self._index_reply(result)

    @staticmethod
    def _index_reply(result: RepositoryIndexResult) -> ConversationReply:
        return ConversationReply(
            kind=ConversationKind.INDEX_COMPLETE,
            assistant_message=(
                f"{result.active.repository} 저장소 분석이 끝났어요. "
                f"코드 파일 {result.active.indexed_files}개를 "
                f"{result.active.indexed_chunks}개 Chunk로 준비했습니다."
            ),
            actions=_actions(("start_jd", "JD 적합도 분석")),
            active_repository=result.active,
            index_stats=result.stats,
            languages=result.languages,
        )

    @staticmethod
    def _set_pending(
        session: MutableMapping[str, Any],
        url: str,
        inspection: RepositoryInspection,
        active: ActiveRepository | None,
        state: str,
    ) -> None:
        session["conversation_state"] = state
        session[_PENDING_KEY] = _pending_identity(inspection, url, active)

    @staticmethod
    def _clear_pending(
        session: MutableMapping[str, Any],
        active: ActiveRepository | None,
    ) -> None:
        session.pop(_PENDING_KEY, None)
        session["conversation_state"] = _state_for(active)
