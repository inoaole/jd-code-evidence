from collections.abc import Sequence
from typing import Protocol

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from portfolio.domain import ChatResult, ChatTurn, Citation, RetrievedChunk
from portfolio.prompts import RAG_SYSTEM_PROMPT
from portfolio.services.model_errors import invoke_upstage


class ChatModel(Protocol):
    def invoke(self, messages: list[BaseMessage]): ...


def _context_content(text: str) -> str:
    return text.replace("<portfolio_context>", "[portfolio_context]").replace(
        "</portfolio_context>", "[/portfolio_context]"
    )


def format_context(chunks: Sequence[RetrievedChunk]) -> str:
    blocks = []
    for number, chunk in enumerate(chunks, start=1):
        blocks.append(
            "\n".join(
                [
                    f"[SOURCE {number}]",
                    f"repository: {chunk.metadata.get('repository', '')}",
                    f"path: {chunk.metadata.get('source_path', '')}",
                    f"lines: {chunk.metadata.get('start_line', '')}-{chunk.metadata.get('end_line', '')}",
                    f"url: {chunk.metadata.get('source_url', '')}",
                    f"content: {_context_content(chunk.content)}",
                ]
            )
        )
    return "<portfolio_context>\n" + "\n\n".join(blocks) + "\n</portfolio_context>"


def _citations(chunks: Sequence[RetrievedChunk]) -> list[Citation]:
    seen: set[str] = set()
    citations: list[Citation] = []
    for chunk in chunks:
        source_url = str(chunk.metadata.get("source_url", ""))
        if not source_url or source_url in seen:
            continue
        seen.add(source_url)
        citations.append(
            Citation(
                repository=str(chunk.metadata.get("repository", "")),
                source_url=source_url,
                source_path=str(chunk.metadata.get("source_path", "")),
                relevance=chunk.relevance,
            )
        )
    return citations


def _no_context_answer() -> ChatResult:
    return ChatResult(
        answer="공개 GitHub 포트폴리오에서 답변할 근거를 찾지 못했습니다.",
        citations=[],
        retrieved=[],
    )


def _answer_prompt(
    question: str, chunks: Sequence[RetrievedChunk], history: Sequence[ChatTurn]
) -> str:
    recent = list(history)[-6:]
    history_text = "\n".join(f"{turn.role}: {turn.content}" for turn in recent)
    return "\n\n".join(
        part
        for part in [
            f"최근 대화:\n{history_text}" if history_text else "",
            format_context(chunks),
            f"사용자 질문: {question}",
        ]
        if part
    )


def answer_with_context(
    model: ChatModel,
    question: str,
    chunks: Sequence[RetrievedChunk],
    history: Sequence[ChatTurn] = (),
) -> ChatResult:
    if not chunks:
        return _no_context_answer()
    prompt = _answer_prompt(question, chunks, history)
    response = invoke_upstage(
        model,
        [SystemMessage(content=RAG_SYSTEM_PROMPT), HumanMessage(content=prompt)]
    )
    return ChatResult(
        answer=str(response.content),
        citations=_citations(chunks),
        retrieved=list(chunks),
    )
