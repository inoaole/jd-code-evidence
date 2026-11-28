from collections.abc import Callable
from functools import wraps
import logging

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from portfolio.errors import WorkshopError
from portfolio.forms import MessageForm
from portfolio.services.conversation import ConversationService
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


@require_GET
@safe_endpoint
def session_view(request: HttpRequest) -> JsonResponse:
    active = get_vector_store().active_repository()
    reply = ConversationService.session_reply(request.session, active)
    settings = get_settings()
    return JsonResponse(
        {
            "ok": True,
            **reply.model_dump(mode="json"),
            "conversation_state": request.session["conversation_state"],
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
