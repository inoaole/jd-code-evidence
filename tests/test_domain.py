import pytest
from pydantic import ValidationError

from portfolio.domain import (
    ActiveRepository,
    IndexStats,
    JDAnalysis,
    RepositoryInfo,
    RepositoryRef,
    RequirementEvidence,
    SourceCandidate,
    SourceFile,
    SourceLimits,
    calculate_evidence_score,
)


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (RepositoryRef, {"owner", "name", "full_name", "html_url"}),
        (RepositoryInfo, {"ref", "description", "default_branch", "private"}),
        (SourceCandidate, {"path", "sha", "size"}),
        (SourceFile, {"path", "sha", "content"}),
        (
            ActiveRepository,
            {
                "repository",
                "commit_sha",
                "default_branch",
                "private",
                "indexed_files",
                "indexed_chunks",
            },
        ),
        (
            IndexStats,
            {
                "discovered_files",
                "selected_files",
                "indexed_files",
                "indexed_chunks",
                "excluded_by_policy",
                "excluded_by_limit",
                "excluded_by_chunk_limit",
                "unreadable_files",
                "tree_truncated",
            },
        ),
        (
            SourceLimits,
            {
                "max_files",
                "max_total_bytes",
                "max_file_bytes",
                "max_chunks",
                "max_workers",
            },
        ),
    ],
)
def test_repository_domain_models_expose_exact_fields(model, fields):
    assert set(model.model_fields) == fields


def test_source_limits_use_bounded_defaults():
    limits = SourceLimits()

    assert limits.model_dump() == {
        "max_files": 300,
        "max_total_bytes": 5_000_000,
        "max_file_bytes": 300_000,
        "max_chunks": 3_000,
        "max_workers": 8,
    }
    with pytest.raises(ValidationError):
        SourceLimits(max_files=301)


def test_repository_counts_and_candidate_size_must_be_nonnegative():
    with pytest.raises(ValidationError):
        SourceCandidate(path="src/app.py", sha="abc", size=-1)

    with pytest.raises(ValidationError):
        ActiveRepository(
            repository="owner/repository",
            commit_sha="abc",
            default_branch="main",
            private=False,
            indexed_files=-1,
            indexed_chunks=0,
        )


def test_evidence_score_weights_required_requirements_twice():
    requirements = [
        RequirementEvidence(
            requirement="Django",
            priority="required",
            evidence_level="strong",
            evidence_summary="Django project",
            source_urls=["https://github.com/inoaole/example"],
        ),
        RequirementEvidence(
            requirement="AWS",
            priority="preferred",
            evidence_level="none",
            evidence_summary="No public evidence",
            source_urls=[],
        ),
    ]

    assert calculate_evidence_score(requirements) == 67


def test_jd_analysis_contract_requires_exactly_three_actions_and_questions():
    with pytest.raises(ValidationError):
        JDAnalysis(
            score=0,
            requirements=[],
            strengths=[],
            gaps=[],
            actions=["한 개뿐인 행동"],
            interview_questions=["질문 1", "질문 2", "질문 3"],
            disclaimer="참고용 분석",
            retrieved=[],
        )
