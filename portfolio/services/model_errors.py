from typing import Any

from portfolio.errors import WorkshopError


def public_upstage_error(error: Exception) -> WorkshopError:
    status = getattr(error, "status_code", None)
    name = type(error).__name__.lower()
    if status in {401, 403} or "authentication" in name or "permissiondenied" in name:
        return WorkshopError(
            "upstage_auth",
            ".env의 Upstage API key(UPSTAGE_API_KEY)가 유효한지 확인해주세요.",
            status=503,
        )
    if status == 429 or "ratelimit" in name:
        return WorkshopError(
            "upstage_credit",
            "Upstage 크레딧 또는 요청 한도를 확인해주세요.",
            status=503,
        )
    if (
        isinstance(error, (ConnectionError, TimeoutError))
        or status in {408, 502, 503, 504}
        or any(word in name for word in ("connection", "timeout", "transport"))
    ):
        return WorkshopError(
            "upstage_network",
            "Upstage에 연결하지 못했습니다. 네트워크를 확인해주세요.",
            status=502,
        )
    return WorkshopError(
        "upstage_unavailable",
        "Upstage 호출에 실패했습니다. API key, 크레딧, 서비스 상태를 확인해주세요.",
        status=502,
    )


def invoke_upstage(model: Any, payload: Any) -> Any:
    try:
        return model.invoke(payload)
    except WorkshopError:
        raise
    except Exception as error:
        raise public_upstage_error(error) from error
