import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from portfolio.domain import (
    ActiveRepositoryExpectation,
    ActiveRepositoryIdentity,
    EvidenceLevel,
    RetrievedChunk,
)
from portfolio.errors import WorkshopError
from portfolio.services import jd_analyzer


ACTIONS = [
    "README에 배포 경험 추가",
    "프로젝트 성과를 수치로 보강",
    "부족한 역량을 보여줄 공개 프로젝트 추가",
]
INTERVIEW_QUESTIONS = [
    "Django 설계를 설명해주세요",
    "배포 구성을 설명해주세요",
    "어려운 문제를 해결한 과정을 설명해주세요",
]
DJANGO_URL = "https://github.com/inoaole/portfolio/blob/abc123/src/api.py#L1-L20"
DOCKER_URL = "https://github.com/inoaole/portfolio/blob/abc123/Dockerfile#L1-L12"


class SequenceModel:
    def __init__(self, outputs: list[str]):
        self.outputs = iter(outputs)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=next(self.outputs))


def sequenced_model(*outputs: str) -> SequenceModel:
    return SequenceModel(list(outputs))


def valid_jd() -> str:
    return "Django REST API 개발 경험이 필요하며 Docker 배포 경험을 우대합니다."


def django_chunk() -> RetrievedChunk:
    return RetrievedChunk(
        content="from django.urls import path\nurlpatterns = [path('api/', api_view)]",
        metadata={
            "repository": "inoaole/portfolio",
            "source_path": "src/api.py",
            "source_url": DJANGO_URL,
            "start_line": 1,
            "end_line": 20,
        },
        relevance=0.88,
    )


def docker_chunk() -> RetrievedChunk:
    return RetrievedChunk(
        content="FROM python:3.12-slim\nCOPY . /app",
        metadata={
            "repository": "inoaole/portfolio",
            "source_path": "Dockerfile",
            "source_url": DOCKER_URL,
            "start_line": 1,
            "end_line": 12,
        },
        relevance=0.81,
    )


def requirements_json(requirements: list[dict[str, str]]) -> str:
    return json.dumps({"requirements": requirements}, ensure_ascii=False)


def requirement_output(
    requirement: str,
    *,
    priority: str = "required",
    level: str = "strong",
    source_urls: list[str] | None = None,
    summary: str = "저장소 코드에서 근거를 확인했습니다.",
) -> dict:
    return {
        "requirement": requirement,
        "priority": priority,
        "evidence_level": level,
        "evidence_summary": summary,
        "source_urls": source_urls or [],
    }


def evidence_json(
    requirements: list[dict],
    *,
    actions: list[str] = ACTIONS,
    questions: list[str] = INTERVIEW_QUESTIONS,
    score: int | None = None,
) -> str:
    payload = {
        "requirements": requirements,
        "actions": actions,
        "interview_questions": questions,
    }
    if score is not None:
        payload["score"] = score
    return json.dumps(payload, ensure_ascii=False)


def test_extract_jd_requirements_returns_at_most_eight_fixed_items():
    extracted = [
        {"requirement": f"요구사항 {number}", "priority": "required"}
        for number in range(8)
    ]
    model = sequenced_model(requirements_json(extracted))

    result = jd_analyzer.extract_jd_requirements(model, valid_jd())

    assert [item.requirement for item in result] == [item["requirement"] for item in extracted]
    assert all(item.priority.value == "required" for item in result)


def test_analyze_jd_searches_each_requirement_independently():
    store = Mock()
    store.search.side_effect = [[django_chunk()], [docker_chunk()]]
    model = sequenced_model(
        requirements_json(
            [
                {"requirement": "Django REST API", "priority": "required"},
                {"requirement": "Docker deployment", "priority": "preferred"},
            ]
        ),
        evidence_json(
            [
                requirement_output("Django REST API", source_urls=[DJANGO_URL]),
                requirement_output(
                    "Docker deployment", priority="preferred", source_urls=[DOCKER_URL]
                ),
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert store.search.call_args_list == [
        call("Django REST API", k=3, min_relevance=0.18, code_only=True),
        call("Docker deployment", k=3, min_relevance=0.18, code_only=True),
    ]
    assert len(result.requirements) == 2
    assert len(model.calls) == 2


def test_analyze_jd_stops_when_repository_changes_between_requirement_searches():
    expected_active = ActiveRepositoryExpectation(
        active=ActiveRepositoryIdentity(
            repository="inoaole/portfolio",
            commit_sha="abc123",
        )
    )
    store = Mock()
    store.search.side_effect = [
        [django_chunk()],
        WorkshopError("repository_changed", "활성 저장소가 바뀌었습니다."),
    ]
    model = sequenced_model(
        requirements_json(
            [
                {"requirement": "Django REST API", "priority": "required"},
                {"requirement": "Docker deployment", "priority": "preferred"},
            ]
        )
    )

    with pytest.raises(WorkshopError) as error:
        jd_analyzer.analyze_jd(
            model,
            store,
            valid_jd(),
            expected_active=expected_active,
        )

    assert error.value.code == "repository_changed"
    assert store.search.call_args_list == [
        call(
            "Django REST API",
            k=3,
            min_relevance=0.18,
            expected_active=expected_active,
            code_only=True,
        ),
        call(
            "Docker deployment",
            k=3,
            min_relevance=0.18,
            expected_active=expected_active,
            code_only=True,
        ),
    ]
    assert len(model.calls) == 1


def test_source_from_another_requirement_does_not_support_a_claim():
    store = Mock()
    store.search.side_effect = [[django_chunk()], [docker_chunk()]]
    model = sequenced_model(
        requirements_json(
            [
                {"requirement": "Django REST API", "priority": "required"},
                {"requirement": "Docker deployment", "priority": "preferred"},
            ]
        ),
        evidence_json(
            [
                requirement_output("Django REST API", source_urls=[DOCKER_URL]),
                requirement_output(
                    "Docker deployment", priority="preferred", source_urls=[DOCKER_URL]
                ),
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.NONE
    assert result.requirements[0].source_urls == []
    assert result.requirements[1].evidence_level == EvidenceLevel.STRONG


def test_forged_source_downgrades_strong_to_none():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": "Django", "priority": "required"}]),
        evidence_json(
            [
                requirement_output(
                    "Django", source_urls=["https://github.com/attacker/fake"]
                )
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.NONE
    assert result.requirements[0].source_urls == []


def test_allowlisted_sources_remove_only_forged_urls():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": "Django", "priority": "required"}]),
        evidence_json(
            [
                requirement_output(
                    "Django",
                    source_urls=[DJANGO_URL, "https://github.com/attacker/fake"],
                )
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.STRONG
    assert result.requirements[0].source_urls == [DJANGO_URL]


def test_years_of_experience_without_code_evidence_is_none():
    store = Mock()
    store.search.return_value = []
    model = sequenced_model(
        requirements_json(
            [{"requirement": "3년 이상의 실무 경험", "priority": "required"}]
        ),
        evidence_json(
            [
                requirement_output(
                    "3년 이상의 실무 경험",
                    source_urls=["https://github.com/attacker/fake"],
                )
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.NONE
    assert result.requirements[0].source_urls == []
    assert "코드만으로 확인" in result.requirements[0].evidence_summary


def test_years_of_experience_stays_none_when_code_is_retrieved():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json(
            [{"requirement": "3년 이상의 실무 경험", "priority": "required"}]
        ),
        evidence_json(
            [
                requirement_output(
                    "3년 이상의 실무 경험",
                    source_urls=[DJANGO_URL],
                )
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.NONE
    assert result.requirements[0].source_urls == []
    assert "코드만으로 확인" in result.requirements[0].evidence_summary


@pytest.mark.parametrize(
    "requirement",
    [
        "원활한 협업 능력",
        "excellent communication",
        "5 yrs experience",
    ],
)
def test_non_code_requirement_ignores_allowlisted_model_evidence(requirement):
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": requirement, "priority": "required"}]),
        evidence_json([requirement_output(requirement, source_urls=[DJANGO_URL])]),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.NONE
    assert result.requirements[0].source_urls == []
    assert "코드만으로 확인" in result.requirements[0].evidence_summary
    assert result.score == 0


def test_non_code_guard_normalizes_case_and_whitespace():
    assert jd_analyzer._is_code_unverifiable("  EXCELLENT\n\tCOMMUNICATION  ") is True
    assert jd_analyzer._is_code_unverifiable("  5 +   YEARS experience  ") is True


def test_technology_experience_without_years_can_use_code_evidence():
    requirement = "Django experience"
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": requirement, "priority": "required"}]),
        evidence_json([requirement_output(requirement, source_urls=[DJANGO_URL])]),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.STRONG
    assert result.requirements[0].source_urls == [DJANGO_URL]
    assert result.score == 100


@pytest.mark.parametrize(
    "requirement",
    [
        "React state management experience",
        "inter-process communication",
        "collaborative filtering",
        "Django 실무 경력",
    ],
)
def test_technical_phrase_uses_allowlisted_model_evidence(requirement):
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": requirement, "priority": "required"}]),
        evidence_json([requirement_output(requirement, source_urls=[DJANGO_URL])]),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.STRONG
    assert result.requirements[0].source_urls == [DJANGO_URL]
    assert result.score == 100


def test_server_recomputes_score_from_validated_requirement_levels():
    store = Mock()
    store.search.side_effect = [[django_chunk()], [docker_chunk()]]
    model = sequenced_model(
        requirements_json(
            [
                {"requirement": "Django", "priority": "required"},
                {"requirement": "Docker", "priority": "preferred"},
            ]
        ),
        evidence_json(
            [
                requirement_output("Django", source_urls=[DJANGO_URL]),
                requirement_output(
                    "Docker",
                    priority="preferred",
                    level="none",
                    source_urls=[],
                    summary="근거 없음",
                ),
            ],
            score=100,
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.score == 67
    assert result.disclaimer == jd_analyzer.DISCLAIMER
    assert "JD 코드 근거 적합도" in result.disclaimer
    assert "채용 결과를 예측하지 않습니다" in result.disclaimer


def test_server_preserves_extracted_priorities_for_scoring():
    store = Mock()
    store.search.side_effect = [[django_chunk()], [docker_chunk()]]
    model = sequenced_model(
        requirements_json(
            [
                {"requirement": "Django", "priority": "required"},
                {"requirement": "Docker", "priority": "preferred"},
            ]
        ),
        evidence_json(
            [
                requirement_output(
                    "Django", priority="preferred", source_urls=[DJANGO_URL]
                ),
                requirement_output(
                    "Docker",
                    priority="required",
                    level="none",
                    source_urls=[],
                    summary="근거 없음",
                ),
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].priority.value == "required"
    assert result.requirements[1].priority.value == "preferred"
    assert result.score == 67


def test_retrieved_union_removes_duplicate_chunks():
    shared = django_chunk()
    store = Mock()
    store.search.side_effect = [[shared], [shared]]
    model = sequenced_model(
        requirements_json(
            [
                {"requirement": "Django", "priority": "required"},
                {"requirement": "REST API", "priority": "preferred"},
            ]
        ),
        evidence_json(
            [
                requirement_output("Django", source_urls=[DJANGO_URL]),
                requirement_output(
                    "REST API", priority="preferred", source_urls=[DJANGO_URL]
                ),
            ]
        ),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.retrieved == [shared]


def test_evidence_phase_retries_malformed_json_once():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": "Django", "priority": "required"}]),
        "not json",
        evidence_json([requirement_output("Django", source_urls=[DJANGO_URL])]),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.score == 100
    assert len(model.calls) == 3


def test_evidence_phase_falls_back_safely_after_two_malformed_responses():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": "Django", "priority": "required"}]),
        "bad",
        "still bad",
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.requirements[0].evidence_level == EvidenceLevel.PARTIAL
    assert result.requirements[0].source_urls == [DJANGO_URL]
    assert result.score == 50
    assert len(result.actions) == 3
    assert len(result.interview_questions) == 3
    assert len(model.calls) == 3


def test_analysis_returns_exactly_three_actions_and_questions():
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": "Django", "priority": "required"}]),
        evidence_json([requirement_output("Django", source_urls=[DJANGO_URL])]),
    )

    result = jd_analyzer.analyze_jd(model, store, valid_jd())

    assert result.actions == ACTIONS
    assert result.interview_questions == INTERVIEW_QUESTIONS


def test_evidence_prompt_names_every_requirement_item_field():
    requirement = "Django experience"
    store = Mock()
    store.search.return_value = [django_chunk()]
    model = sequenced_model(
        requirements_json([{"requirement": requirement, "priority": "required"}]),
        evidence_json([requirement_output(requirement, source_urls=[DJANGO_URL])]),
    )

    jd_analyzer.analyze_jd(model, store, valid_jd())

    evidence_prompt = model.calls[1][1].content
    for field in ("evidence_level", "evidence_summary", "source_urls"):
        assert field in evidence_prompt


def test_led_a_team_is_not_code_verifiable():
    assert jd_analyzer._is_code_unverifiable("Has led a team of 3+ engineers") is True
