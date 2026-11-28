import json
from unittest.mock import Mock, patch

from django.urls import reverse

from portfolio.services.conversation import ConversationKind, ConversationReply


def test_messages_validates_input_delegates_and_serializes(client):
    service = Mock()
    service.handle.return_value = ConversationReply(
        kind=ConversationKind.MESSAGE,
        assistant_message="질문을 받았습니다.",
    )
    history = [{"role": "user", "content": "이전 질문"}]

    with patch("portfolio.views.get_conversation_service", return_value=service):
        response = client.post(
            reverse("portfolio:messages"),
            {
                "message": "로그인은 어디에 있어?",
                "action": "",
                "history": json.dumps(history),
            },
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["assistant_message"] == "질문을 받았습니다."
    call = service.handle.call_args
    assert call.args[0] is not None
    assert call.kwargs["message"] == "로그인은 어디에 있어?"
    assert call.kwargs["action"] is None
    assert [turn.model_dump() for turn in call.kwargs["history"]] == history


def test_messages_rejects_invalid_form_without_calling_service(client):
    service = Mock()

    with patch("portfolio.views.get_conversation_service", return_value=service):
        response = client.post(
            reverse("portfolio:messages"),
            {
                "message": "질문과 action을 동시에 보냄",
                "action": "confirm_replace",
                "history": "[]",
            },
        )

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_input"
    service.handle.assert_not_called()
