from portfolio.domain import ChatTurn
from portfolio.services.rag import _answer_prompt
from tests.rag_cases import chunk


def test_prompt_orders_recent_history_context_and_current_question():
    history = [ChatTurn(role="user", content="이전 질문")]

    prompt = _answer_prompt("현재 질문", [chunk()], history)

    assert prompt.index("최근 대화:") < prompt.index("<portfolio_context>")
    assert prompt.index("<portfolio_context>") < prompt.index("사용자 질문: 현재 질문")
    assert "user: 이전 질문" in prompt


def test_prompt_keeps_only_six_most_recent_history_turns():
    history = [
        ChatTurn(
            role="user" if index % 2 == 0 else "assistant",
            content=f"turn-{index}",
        )
        for index in range(8)
    ]

    prompt = _answer_prompt("질문", [chunk()], history)

    assert "turn-0" not in prompt
    assert "turn-1" not in prompt
    for index in range(2, 8):
        assert f"turn-{index}" in prompt
