from collections.abc import Callable
from functools import wraps
import logging

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from portfolio.errors import WorkshopError
from portfolio.forms import MessageForm
from portfolio.services.conversation import (
    ConversationAction,
    ConversationKind,
    ConversationReply,
)
from portfolio.services.factory import (
    get_conversation_service,
    get_settings,
    get_vector_store,
)

logger = logging.getLogger(__name__)


def _invalid(form) -> JsonResponse:
    return JsonResponse(
        {"ok": False, "code": "invalid_input", "errors": form.errors.get_json_data()}, status=400
    )


def _error(error: WorkshopError) -> JsonResponse:
    return JsonResponse(
        {"ok": False, "code": error.code, "message": error.public_message}, status=error.status
    )


def safe_endpoint(view: Callable[..., JsonResponse]):
    @wraps(view)
    def wrapped(request: HttpRequest, *args, **kwargs) -> JsonResponse:
        try:
            return view(request, *args, **kwargs)
        except WorkshopError as error:
            return _error(error)
        except Exception:
            logger.exception("Unhandled error in %s", view.__name__)
            return JsonResponse(
                {"ok": False, "code": "unexpected", "message": "요청을 처리하지 못했습니다."},
                status=500,
            )

    return wrapped


@ensure_csrf_cookie
def index(request: HttpRequest) -> HttpResponse:
    return render(request, "portfolio/index.html")


@require_GET
def health(request: HttpRequest) -> JsonResponse:
    settings = get_settings()
    marker = settings.chroma_path / ".indexed"
    return JsonResponse({"ok": True, "services": settings.public_status(indexed=marker.exists())})


def _pending_repository_is_valid(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != {
        "url",
        "repository",
        "commit_sha",
        "private",
        "expected_active",
    }:
        return False
    return (
        all(
            isinstance(value[field], str) and bool(value[field])
            for field in ("url", "repository", "commit_sha")
        )
        and isinstance(value["private"], bool)
        and (
            value["expected_active"] is None
            or (
                isinstance(value["expected_active"], dict)
                and set(value["expected_active"]) == {"repository", "commit_sha"}
                and all(
                    isinstance(value["expected_active"][field], str)
                    and bool(value["expected_active"][field])
                    for field in ("repository", "commit_sha")
                )
            )
        )
    )


def _active_repository_identity(active) -> dict[str, str] | None:
    if active is None:
        return None
    return {"repository": active.repository, "commit_sha": active.commit_sha}


def _session_reply(request: HttpRequest) -> tuple[ConversationReply, str]:
    active = get_vector_store().active_repository()
    state = request.session.get("conversation_state")
    pending = request.session.get("pending_repository")
    pending_is_valid = _pending_repository_is_valid(pending) and pending[
        "expected_active"
    ] == _active_repository_identity(active)

    if (
        state == "waiting_for_replace_confirmation"
        and pending_is_valid
        and pending["private"] is False
    ):
        replacement_message = (
            f"현재 {active.repository} 저장소를 {pending['repository']} 저장소로 교체할지 "
            if active
            else f"{pending['repository']} 저장소로 교체할지 "
        )
        reply = ConversationReply(
            kind=ConversationKind.CONFIRM_REPLACE,
            assistant_message=f"{replacement_message}선택해주세요.",
            actions=[
                ConversationAction(value="confirm_replace", label="교체하기"),
                ConversationAction(value="cancel", label="취소"),
            ],
            active_repository=active,
        )
    elif (
        state == "waiting_for_private_confirmation"
        and pending_is_valid
        and pending["private"] is True
    ):
        if active and active.repository == pending["repository"]:
            replacement_message = f"{active.repository} 저장소의 최신 코드로 갱신합니다. "
        elif active:
            replacement_message = (
                f"현재 {active.repository} 저장소를 {pending['repository']} 저장소로 교체합니다. "
            )
        else:
            replacement_message = ""
        reply = ConversationReply(
            kind=ConversationKind.CONFIRM_PRIVATE,
            assistant_message=(
                f"{replacement_message}{pending['repository']} 저장소는 비공개 저장소입니다. "
                "코드 Chunk가 Upstage API로 전송됩니다. GitHub Token은 전송되지 않습니다. "
                "계속할지 선택해주세요."
            ),
            actions=[
                ConversationAction(value="confirm_private", label="계속하기"),
                ConversationAction(value="cancel", label="취소"),
            ],
            active_repository=active,
        )
    elif state == "waiting_for_jd" and active is not None:
        reply = ConversationReply(
            kind=ConversationKind.REQUEST_JD,
            assistant_message="채용 공고 내용을 붙여넣어 주세요.",
            active_repository=active,
        )
    elif active is not None:
        state = "ready"
        request.session.pop("pending_repository", None)
        reply = ConversationReply(
            kind=ConversationKind.MESSAGE,
            assistant_message=(
                f"{active.repository} 저장소가 준비되어 있어요. "
                "코드에 관해 질문하거나 JD 코드 근거 적합도를 분석할 수 있습니다."
            ),
            actions=[ConversationAction(value="start_jd", label="JD 적합도 분석")],
            active_repository=active,
        )
    else:
        state = "waiting_for_repository"
        request.session.pop("pending_repository", None)
        reply = ConversationReply(
            kind=ConversationKind.MESSAGE,
            assistant_message=(
                "안녕하세요! 분석하고 싶은 GitHub 저장소 URL을 보내주세요. "
                "형식: https://github.com/owner/repository"
            ),
        )

    request.session["conversation_state"] = state
    return reply, state


@require_GET
@safe_endpoint
def session_view(request: HttpRequest) -> JsonResponse:
    reply, state = _session_reply(request)
    settings = get_settings()
    body = reply.model_dump(mode="json")
    return JsonResponse(
        {
            "ok": True,
            **body,
            "conversation_state": state,
            "services": settings.public_status(indexed=reply.active_repository is not None),
        }
    )


@require_POST
@safe_endpoint
def messages(request: HttpRequest) -> JsonResponse:
    form = MessageForm(request.POST)
    if not form.is_valid():
        return _invalid(form)
    reply = get_conversation_service().handle(
        request.session,
        message=form.cleaned_data["message"],
        action=form.cleaned_data["action"],
        history=form.cleaned_data["history"],
    )
    return JsonResponse({"ok": True, **reply.model_dump(mode="json")})
