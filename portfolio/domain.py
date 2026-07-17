from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


MetadataValue = str | int | float | bool


class RepositoryRef(BaseModel):
    owner: str
    name: str
    full_name: str
    html_url: str


class RepositoryInfo(BaseModel):
    ref: RepositoryRef
    description: str = ""
    default_branch: str
    private: bool


class SourceCandidate(BaseModel):
    path: str
    sha: str
    size: int = Field(ge=0)


class SourceFile(BaseModel):
    path: str
    sha: str
    content: str


class ActiveRepository(BaseModel):
    repository: str
    commit_sha: str
    default_branch: str
    private: bool
    indexed_files: int = Field(ge=0)
    indexed_chunks: int = Field(ge=0)


class ActiveRepositoryIdentity(BaseModel):
    repository: str
    commit_sha: str


class ActiveRepositoryExpectation(BaseModel):
    active: ActiveRepositoryIdentity | None


class IndexStats(BaseModel):
    discovered_files: int
    selected_files: int
    indexed_files: int
    indexed_chunks: int
    excluded_by_policy: int
    excluded_by_limit: int
    excluded_by_chunk_limit: int = 0
    unreadable_files: int = 0
    tree_truncated: bool = False


class SourceLimits(BaseModel):
    max_files: int = Field(default=300, ge=1, le=300)
    max_total_bytes: int = Field(default=5_000_000, ge=1, le=5_000_000)
    max_file_bytes: int = Field(default=300_000, ge=1, le=300_000)
    max_chunks: int = Field(default=3_000, ge=1, le=3_000)
    max_workers: int = Field(default=8, ge=1, le=8)


class RetrievedChunk(BaseModel):
    content: str
    metadata: dict[str, MetadataValue]
    relevance: float = Field(ge=0.0, le=1.0)


class Citation(BaseModel):
    repository: str
    source_url: str
    source_path: str
    relevance: float = Field(ge=0.0, le=1.0)


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class ChatResult(BaseModel):
    answer: str
    citations: list[Citation]
    retrieved: list[RetrievedChunk]


class RequirementPriority(StrEnum):
    REQUIRED = "required"
    PREFERRED = "preferred"


class EvidenceLevel(StrEnum):
    STRONG = "strong"
    PARTIAL = "partial"
    NONE = "none"


class JDRequirement(BaseModel):
    requirement: str = Field(min_length=1, max_length=500)
    priority: RequirementPriority


class RequirementEvidence(BaseModel):
    requirement: str
    priority: RequirementPriority
    evidence_level: EvidenceLevel
    evidence_summary: str
    source_urls: list[str] = Field(default_factory=list)


class JDAnalysis(BaseModel):
    score: int = Field(ge=0, le=100)
    requirements: list[RequirementEvidence]
    strengths: list[str]
    gaps: list[str]
    actions: list[str] = Field(min_length=3, max_length=3)
    interview_questions: list[str] = Field(min_length=3, max_length=3)
    disclaimer: str
    retrieved: list[RetrievedChunk]


_PRIORITY_WEIGHT = {RequirementPriority.REQUIRED: 2.0, RequirementPriority.PREFERRED: 1.0}
_MATCH_VALUE = {EvidenceLevel.STRONG: 1.0, EvidenceLevel.PARTIAL: 0.5, EvidenceLevel.NONE: 0.0}


def calculate_evidence_score(requirements: list[RequirementEvidence]) -> int:
    if not requirements:
        return 0
    numerator = sum(
        _PRIORITY_WEIGHT[item.priority] * _MATCH_VALUE[item.evidence_level]
        for item in requirements
    )
    denominator = sum(_PRIORITY_WEIGHT[item.priority] for item in requirements)
    return round(100 * numerator / denominator)


def json_metadata(metadata: dict[str, Any]) -> dict[str, MetadataValue]:
    return {
        str(key): value
        for key, value in metadata.items()
        if isinstance(value, (str, int, float, bool))
    }
