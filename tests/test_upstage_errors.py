import json

import pytest

from portfolio import views
from portfolio.errors import WorkshopError
from portfolio.services.model_errors import invoke_upstage


class UpstageAPIError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code


class FailingModel:
    def __init__(self, failure: Exception):
        self.failure = failure

    def invoke(self, payload):
        raise self.failure


@pytest.mark.parametrize(
    ("failure", "code", "guidance"),
    [
        (UpstageAPIError(401, "UPSTAGE_API_KEY=auth-secret"), "upstage_auth", "API key"),
        (UpstageAPIError(429, "credit-secret"), "upstage_credit", "크레딧"),
        (ConnectionError("network-secret"), "upstage_network", "네트워크"),
    ],
)
def test_model_failures_map_to_actionable_secret_safe_errors(failure, code, guidance):
    with pytest.raises(WorkshopError) as error:
        invoke_upstage(FailingModel(failure), [])

    assert error.value.code == code
    assert guidance in error.value.public_message
    assert "secret" not in error.value.public_message


def test_safe_endpoint_returns_public_upstage_error_without_secret():
    failure = UpstageAPIError(401, "UPSTAGE_API_KEY=public-secret")

    def endpoint(request):
        invoke_upstage(FailingModel(failure), [])

    response = views.safe_endpoint(endpoint)(object())
    payload = json.loads(response.content)

    assert response.status_code == 503
    assert payload["code"] == "upstage_auth"
    assert "API key" in payload["message"]
    assert "public-secret" not in json.dumps(payload)
