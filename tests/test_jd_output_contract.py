import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from portfolio.domain import RetrievedChunk
from portfolio.errors import WorkshopError
from portfolio.services import jd_analyzer


ACTIONS = ["행동 1", "행동 2", "행동 3"]
INTERVIEW_QUESTIONS = ["질문 1", "질문 2", "질문 3"]
DJANGO_URL = "https://github.com/inoaole/portfolio/blob/abc123/src/api.py#L1-L20"


class SequenceModel:
    def __init__(self, outputs: list[str]):
        self.outputs = iter(outputs)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=next(self.outputs))


class FailingModel:
    def invoke(self, messages):
        error = RuntimeError("UPSTAGE_API_KEY=jd-secret")
        error.status_code = 401
        raise error


def valid_jd() -> str:
    return "Django REST API 개발 경험이 필요합니다."


def django_chunk() -> RetrievedChunk:
    return RetrievedChunk(
        content="from django.urls import path",
        metadata={
            "repository": "inoaole/portfolio",
            "source_path": "src/api.py",
            "source_url": DJANGO_URL,
            "start_line": 1,
            "end_line": 20,
        },
        relevance=0.88,
    )


def requirements_json(requirements: list[dict[str, str]]) -> str:
    return json.dumps({"requirements": requirements}, ensure_ascii=False)


def requirement_output(requirement: str, *, source_urls: list[str]) -> dict:
    return {
        "requirement": requirement,
        "priority": "required",
        "evidence_level": "strong",
        "evidence_summary": "저장소 코드에서 근거를 확인했습니다.",
        "source_urls": source_urls,
    }


def evidence_json(
    requirements: list[dict],
    *,
    actions: list[str] = ACTIONS,
    questions: list[str] = INTERVIEW_QUESTIONS,
) -> str:
    return json.dumps(
        {
            "requirements": requirements,
            "actions": actions,
            "interview_questions": questions,
        },
        ensure_ascii=False,
    )


def test_extraction_prompt_requests_only_requirements_and_priorities():
    model = SequenceModel(
        [requirements_json([{"requirement": "Django", "priority": "required"}])]
    )

    jd_analyzer.extract_jd_requirements(model, valid_jd())

    sent = "\n".join(message.content for message in model.calls[0])
    assert "최대 8개" in sent
    assert "모든 요구사항" in sent
    assert "코드 역량에 한정하지" in sent
    for category in ["경력 기간", "팀 규모", "리더십", "협업", "커뮤니케이션", "의사소통"]:
        assert category in sent
    assert "requirement" in sent
    assert "priority" in sent
    assert "evidence_level" not in sent
    assert "개선 행동" not in sent
    assert "면접 질문" not in sent


def test_evidence_prompt_fixes_requirements_and_requests_exact_cardinality():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = SequenceModel(
        [
            requirements_json([{"requirement": "Django", "priority": "required"}]),
            evidence_json([requirement_output("Django", source_urls=[DJANGO_URL])]),
        ]
    )

    jd_analyzer.analyze_jd(model, store, valid_jd())

    sent = "\n".join(message.content for message in model.calls[1])
    assert "추출된 요구사항을 추가, 삭제, 수정하지 마세요" in sent
    assert "개선 행동을 정확히 3개" in sent
    assert "면접 질문을 정확히 3개" in sent
    assert "Django" in sent
    assert DJANGO_URL in sent


def test_extraction_retries_malformed_json_once():
    model = SequenceModel(
        [
            "not json",
            requirements_json([{"requirement": "Django", "priority": "required"}]),
        ]
    )

    result = jd_analyzer.extract_jd_requirements(model, valid_jd())

    assert result[0].requirement == "Django"
    assert len(model.calls) == 2


def test_extraction_caps_valid_model_requirements_at_eight():
    too_many = requirements_json(
        [
            {"requirement": f"요구사항 {number}", "priority": "required"}
            for number in range(9)
        ]
    )
    model = SequenceModel([too_many, too_many])

    result = jd_analyzer.extract_jd_requirements(model, valid_jd())

    assert [item.requirement for item in result] == [
        f"요구사항 {number}" for number in range(8)
    ]
    assert len(model.calls) == 1


def test_evidence_output_falls_back_after_wrong_cardinality_retry():
    malformed = evidence_json(
        [requirement_output("Django", source_urls=[DJANGO_URL])],
        actions=["한 개뿐인 행동"],
        questions=["한 개뿐인 질문"],
    )
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = SequenceModel(
        [
            requirements_json([{"requirement": "Django", "priority": "required"}]),
            malformed,
            malformed,
        ]
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level.value == "partial"
    assert result.requirements[0].source_urls == [DJANGO_URL]
    assert len(result.actions) == 3
    assert len(result.interview_questions) == 3
    assert len(model.calls) == 3


def test_evidence_output_caps_valid_suggestions_at_three():
    requirement = requirement_output("Django", source_urls=[DJANGO_URL])
    extra_actions = [f"행동 {number}" for number in range(5)]
    extra_questions = [f"질문 {number}" for number in range(4)]
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = SequenceModel(
        [
            requirements_json([{"requirement": "Django", "priority": "required"}]),
            evidence_json(
                [requirement],
                actions=extra_actions,
                questions=extra_questions,
            ),
        ]
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.actions == extra_actions[:3]
    assert result.interview_questions == extra_questions[:3]
    assert len(model.calls) == 2


def test_evidence_output_retries_blank_items_and_strips_valid_items():
    requirement = requirement_output("Django", source_urls=[DJANGO_URL])
    blank_items = evidence_json(
        [requirement],
        actions=["행동 1", "   ", "행동 3"],
        questions=["질문 1", "\n\t", "질문 3"],
    )
    padded_valid_items = evidence_json(
        [requirement],
        actions=[f"  {item}\n" for item in ACTIONS],
        questions=[f"\t{item}  " for item in INTERVIEW_QUESTIONS],
    )
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = SequenceModel(
        [
            requirements_json([{"requirement": "Django", "priority": "required"}]),
            blank_items,
            padded_valid_items,
        ]
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.actions == ACTIONS
    assert result.interview_questions == INTERVIEW_QUESTIONS
    assert len(model.calls) == 3


def test_jd_model_failure_maps_to_safe_public_error():
    with pytest.raises(WorkshopError) as error:
        jd_analyzer.extract_jd_requirements(FailingModel(), valid_jd())

    assert error.value.code == "upstage_auth"
    assert "API key" in error.value.public_message
    assert "jd-secret" not in error.value.public_message


def test_evidence_json_fixture_has_exactly_three_actions_and_questions():
    payload = json.loads(
        evidence_json([requirement_output("Django", source_urls=[DJANGO_URL])])
    )

    assert payload["actions"] == ACTIONS
    assert payload["interview_questions"] == INTERVIEW_QUESTIONS
