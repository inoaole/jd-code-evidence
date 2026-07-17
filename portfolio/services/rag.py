from collections.abc import Sequence
from typing import Protocol

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage  # noqa: F401

from portfolio.domain import ChatResult, ChatTurn, Citation, RetrievedChunk
from portfolio.errors import WorkshopStepIncomplete
from portfolio.prompts import RAG_SYSTEM_PROMPT  # noqa: F401
from portfolio.services.model_errors import invoke_upstage  # noqa: F401


class ChatModel(Protocol):
    def invoke(self, messages: list[BaseMessage]): ...


def _context_content(text: str) -> str:
    return text.replace("<portfolio_context>", "[portfolio_context]").replace(
        "</portfolio_context>", "[/portfolio_context]"
    )


def format_context(chunks: Sequence[RetrievedChunk]) -> str:
    raise WorkshopStepIncomplete("Step 3: 검색 결과를 LLM Context로 변환")


def _citations(chunks: Sequence[RetrievedChunk]) -> list[Citation]:
    raise WorkshopStepIncomplete("Step 5: 검색 Metadata에서 출처 생성")


def _no_context_answer() -> ChatResult:
    return ChatResult(
        answer="공개 GitHub 포트폴리오에서 답변할 근거를 찾지 못했습니다.",
        citations=[],
        retrieved=[],
    )


def _answer_prompt(
    question: str, chunks: Sequence[RetrievedChunk], history: Sequence[ChatTurn]
) -> str:
    raise WorkshopStepIncomplete("Step 4: 대화 기록과 질문을 Prompt로 조립")


def answer_with_context(
    model: ChatModel,
    question: str,
    chunks: Sequence[RetrievedChunk],
    history: Sequence[ChatTurn] = (),
) -> ChatResult:
    raise WorkshopStepIncomplete("Step 6: 근거로 LLM 답변과 출처 반환")
