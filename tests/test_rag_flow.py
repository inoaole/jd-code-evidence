from portfolio.domain import ChatTurn
from portfolio.services.rag import answer_with_context
from tests.rag_cases import RecordingModel, chunk


def test_answer_with_context_returns_answer_citations_and_retrieved_chunks():
    model = RecordingModel("login 함수에서 인증합니다.")
    retrieved = chunk()

    result = answer_with_context(
        model,
        "로그인은 어디에 있어?",
        [retrieved],
        [ChatTurn(role="user", content="인증 코드를 찾아줘")],
    )

    assert result.answer == "login 함수에서 인증합니다."
    assert result.citations[0].source_url == retrieved.metadata["source_url"]
    assert result.retrieved == [retrieved]
