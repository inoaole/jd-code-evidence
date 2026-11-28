import json
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Annotated, TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, StringConstraints, field_validator

from portfolio.domain import (
    ActiveRepositoryExpectation,
    EvidenceLevel,
    JDAnalysis,
    JDRequirement,
    RequirementEvidence,
    RetrievedChunk,
    calculate_evidence_score,
)
from portfolio.errors import WorkshopError
from portfolio.prompts import JD_EVIDENCE_PROMPT, JD_REQUIREMENTS_PROMPT
from portfolio.services.model_errors import invoke_upstage
from portfolio.services.rag import ChatModel, format_context

if TYPE_CHECKING:
    from portfolio.services.vector_store import PortfolioVectorStore


DISCLAIMER = (
    "저장소 코드에서 확인 가능한 근거를 기준으로 한 JD 코드 근거 적합도이며 "
    "경력 기간, 협업 방식 또는 채용 결과를 예측하지 않습니다."
)
NO_CODE_EVIDENCE_SUMMARY = "저장소 코드만으로 확인할 수 없습니다."
NO_SUPPORTED_SOURCE_SUMMARY = "저장소 코드 근거를 확인하지 못했습니다."


class _ExtractedRequirements(BaseModel):
    requirements: list[JDRequirement] = Field(min_length=1, max_length=8)

    @field_validator("requirements", mode="before")
    @classmethod
    def cap_requirements(cls, value: object) -> object:
        return value[:8] if isinstance(value, list) else value


MeaningfulText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _ModelJDOutput(BaseModel):
    requirements: list[RequirementEvidence] = Field(min_length=1, max_length=8)
    actions: list[MeaningfulText] = Field(min_length=3, max_length=3)
    interview_questions: list[MeaningfulText] = Field(min_length=3, max_length=3)

    @field_validator("actions", "interview_questions", mode="before")
    @classmethod
    def cap_suggestions(cls, value: object) -> object:
        return value[:3] if isinstance(value, list) else value


_ModelOutput = TypeVar("_ModelOutput", bound=BaseModel)


def _json_object(text: str) -> dict:
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    value = json.loads(stripped)
    if not isinstance(value, dict):
        raise ValueError("JD response must be an object")
    return value


def _invoke_json(
    model: ChatModel,
    *,
    system_prompt: str,
    human_prompt: str,
    output_type: type[_ModelOutput],
) -> _ModelOutput:
    for attempt in range(2):
        suffix = "\n이전 응답은 형식 오류였습니다. JSON 객체만 다시 출력하세요." if attempt else ""
        response = invoke_upstage(
            model,
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=human_prompt + suffix),
            ],
        )
        try:
            return output_type.model_validate(_json_object(str(response.content)))
        except ValueError:
            continue
    raise WorkshopError("jd_format", "JD 분석 형식을 만들지 못했습니다. 다시 시도해주세요.", status=502)


def _prompt_data(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")


def extract_jd_requirements(model: ChatModel, jd_text: str) -> list[JDRequirement]:
    prompt = "\n".join(
        [
            f"<job_description>\n{_prompt_data(jd_text)}\n</job_description>",
            "JSON fields: requirements; item fields: requirement, priority",
        ]
    )
    output = _invoke_json(
        model,
        system_prompt=JD_REQUIREMENTS_PROMPT,
        human_prompt=prompt,
        output_type=_ExtractedRequirements,
    )
    return output.requirements


def _requirement_context(
    requirement: JDRequirement, chunks: Sequence[RetrievedChunk]
) -> str:
    fixed = _prompt_data(requirement.model_dump(mode="json"))
    return "\n".join(
        [
            "<requirement_context>",
            f"fixed_requirement: {fixed}",
            format_context(chunks),
            "</requirement_context>",
        ]
    )


def _invoke_evidence(
    model: ChatModel,
    requirements: Sequence[JDRequirement],
    retrievals: Sequence[Sequence[RetrievedChunk]],
) -> _ModelJDOutput:
    fixed_requirements = [item.model_dump(mode="json") for item in requirements]
    contexts = [
        _requirement_context(requirement, chunks)
        for requirement, chunks in zip(requirements, retrievals, strict=True)
    ]
    prompt = "\n\n".join(
        [
            f"fixed_requirements: {_prompt_data(fixed_requirements)}",
            *contexts,
            "JSON fields: requirements, actions, interview_questions; "
            "requirement item fields: requirement, priority, "
            "evidence_level (strong|partial|none), evidence_summary, source_urls",
        ]
    )
    return _invoke_json(
        model,
        system_prompt=JD_EVIDENCE_PROMPT,
        human_prompt=prompt,
        output_type=_ModelJDOutput,
    )


def _fallback_evidence_output(
    requirements: Sequence[JDRequirement],
    retrievals: Sequence[Sequence[RetrievedChunk]],
) -> _ModelJDOutput:
    evidence: list[RequirementEvidence] = []
    for requirement, chunks in zip(requirements, retrievals, strict=True):
        source_urls = list(dict.fromkeys(_allowed_source_urls(chunks)))
        if not chunks or _is_code_unverifiable(requirement.requirement) or not source_urls:
            evidence.append(_none_evidence(requirement, NO_CODE_EVIDENCE_SUMMARY))
            continue
        source_path = str(chunks[0].metadata.get("source_path", "저장소 코드"))
        evidence.append(
            RequirementEvidence(
                requirement=requirement.requirement,
                priority=requirement.priority,
                evidence_level=EvidenceLevel.PARTIAL,
                evidence_summary=(
                    f"{source_path} 등에서 관련 코드가 검색되었습니다. "
                    "세부 적합성은 근거 링크를 확인해주세요."
                ),
                source_urls=source_urls,
            )
        )

    focus = requirements[0].requirement
    gap = next(
        (
            requirement.requirement
            for requirement, chunks in zip(requirements, retrievals, strict=True)
            if not chunks or _is_code_unverifiable(requirement.requirement)
        ),
        focus,
    )
    return _ModelJDOutput(
        requirements=evidence,
        actions=[
            f"README에 '{focus}' 관련 구현과 코드 경로를 정리하세요.",
            "관련 기능의 실행 방법과 테스트 결과를 문서화하세요.",
            f"근거가 부족한 '{gap}' 요구사항을 보여줄 구현을 보완하세요.",
        ],
        interview_questions=[
            f"'{focus}' 요구사항과 연결되는 코드의 설계 의도를 설명해주세요.",
            "관련 구현에서 선택한 기술과 고려한 대안을 설명해주세요.",
            "현재 저장소의 한계와 다음 개선 계획을 설명해주세요.",
        ],
    )


_KOREAN_UNVERIFIABLE_PHRASES = (
    "원활한 협업",
    "협업 능력",
    "커뮤니케이션 능력",
    "의사소통 능력",
    "소통 능력",
    "리더십",
    "팀 리딩",
)
_ENGLISH_UNVERIFIABLE_PATTERNS = (
    r"\bcommunication\s+skills?\b",
    r"\b(?:excellent|strong|good|written|verbal)\s+communication\b",
    r"\bcollaboration\s+skills?\b",
    r"\bability\s+to\s+collaborate\b",
    r"\bteam\s+collaboration\b",
    r"\bcross(?:-|\s+)functional\s+collaboration\b",
    r"\bteamwork\b",
    r"\bteam\s+player\b",
    r"\bleadership\b",
    r"\bteam\s+lead\b",
    r"\bpeople\s+management\b",
    r"\bmanag(?:e|ed|ing)\s+(?:a|the)\s+team\b",
    r"\b(?:lead|led|leading)\s+(?:a|the)\s+team\b",
)
_TEAM_SIZE_PATTERNS = (
    r"팀\s*규모",
    r"\bteam\s+size\b",
    r"\bsize\s+of\s+(?:the\s+)?team\b",
)
_EXPERIENCE_DURATION_PATTERNS = (
    r"\d+(?:\.\d+)?\s*\+?\s*년",
    r"\b\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?)\b",
)


def _is_code_unverifiable(requirement: str) -> bool:
    normalized = " ".join(requirement.casefold().split())
    return (
        any(phrase in normalized for phrase in _KOREAN_UNVERIFIABLE_PHRASES)
        or any(
            re.search(pattern, normalized)
            for pattern in _ENGLISH_UNVERIFIABLE_PATTERNS
        )
        or any(re.search(pattern, normalized) for pattern in _TEAM_SIZE_PATTERNS)
        or any(
            re.search(pattern, normalized) for pattern in _EXPERIENCE_DURATION_PATTERNS
        )
    )


def _none_evidence(requirement: JDRequirement, summary: str) -> RequirementEvidence:
    return RequirementEvidence(
        requirement=requirement.requirement,
        priority=requirement.priority,
        evidence_level=EvidenceLevel.NONE,
        evidence_summary=summary,
        source_urls=[],
    )


def _allowed_source_urls(chunks: Sequence[RetrievedChunk]) -> set[str]:
    return {
        str(chunk.metadata["source_url"])
        for chunk in chunks
        if chunk.metadata.get("source_url")
    }


def _validated_requirements(
    extracted: Sequence[JDRequirement],
    output: _ModelJDOutput,
    retrievals: Sequence[Sequence[RetrievedChunk]],
) -> list[RequirementEvidence]:
    returned: dict[str, list[RequirementEvidence]] = {}
    for item in output.requirements:
        returned.setdefault(item.requirement, []).append(item)

    validated: list[RequirementEvidence] = []
    for requirement, chunks in zip(extracted, retrievals, strict=True):
        if not chunks or _is_code_unverifiable(requirement.requirement):
            validated.append(_none_evidence(requirement, NO_CODE_EVIDENCE_SUMMARY))
            continue

        candidates = returned.get(requirement.requirement, [])
        if not candidates:
            validated.append(_none_evidence(requirement, NO_SUPPORTED_SOURCE_SUMMARY))
            continue
        item = candidates.pop(0)
        allowed_urls = _allowed_source_urls(chunks)
        source_urls = list(dict.fromkeys(url for url in item.source_urls if url in allowed_urls))
        if item.evidence_level == EvidenceLevel.NONE:
            validated.append(_none_evidence(requirement, item.evidence_summary))
        elif not source_urls:
            validated.append(_none_evidence(requirement, NO_SUPPORTED_SOURCE_SUMMARY))
        else:
            validated.append(
                RequirementEvidence(
                    requirement=requirement.requirement,
                    priority=requirement.priority,
                    evidence_level=item.evidence_level,
                    evidence_summary=item.evidence_summary,
                    source_urls=source_urls,
                )
            )
    return validated


def _chunk_identity(chunk: RetrievedChunk) -> str:
    return json.dumps(
        {"content": chunk.content, "metadata": chunk.metadata},
        ensure_ascii=False,
        sort_keys=True,
    )


def _retrieved_union(
    retrievals: Sequence[Sequence[RetrievedChunk]],
) -> list[RetrievedChunk]:
    seen: set[str] = set()
    union: list[RetrievedChunk] = []
    for chunks in retrievals:
        for chunk in chunks:
            identity = _chunk_identity(chunk)
            if identity in seen:
                continue
            seen.add(identity)
            union.append(chunk)
    return union


def _evidence_summaries(
    requirements: Sequence[RequirementEvidence], levels: set[EvidenceLevel]
) -> list[str]:
    return [
        f"{item.requirement}: {item.evidence_summary}"
        for item in requirements
        if item.evidence_level in levels
    ][:5]


def analyze_jd(
    model: ChatModel,
    vector_store: "PortfolioVectorStore",
    jd_text: str,
    *,
    expected_active: ActiveRepositoryExpectation | None = None,
) -> JDAnalysis:
    extracted = extract_jd_requirements(model, jd_text)
    if expected_active is None:
        retrievals = [
            vector_store.search(
                item.requirement,
                k=3,
                min_relevance=0.18,
                code_only=True,
            )
            for item in extracted
        ]
    else:
        retrievals = [
            vector_store.search(
                item.requirement,
                k=3,
                min_relevance=0.18,
                expected_active=expected_active,
                code_only=True,
            )
            for item in extracted
        ]
    try:
        output = _invoke_evidence(model, extracted, retrievals)
    except WorkshopError as error:
        if error.code != "jd_format":
            raise
        output = _fallback_evidence_output(extracted, retrievals)
    requirements = _validated_requirements(extracted, output, retrievals)
    return JDAnalysis(
        score=calculate_evidence_score(requirements),
        requirements=requirements,
        strengths=_evidence_summaries(
            requirements, {EvidenceLevel.STRONG, EvidenceLevel.PARTIAL}
        ),
        gaps=_evidence_summaries(requirements, {EvidenceLevel.PARTIAL, EvidenceLevel.NONE}),
        actions=output.actions,
        interview_questions=output.interview_questions,
        disclaimer=DISCLAIMER,
        retrieved=_retrieved_union(retrievals),
    )
