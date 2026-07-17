from collections.abc import Sequence

from pydantic import BaseModel

from portfolio.domain import SourceCandidate, SourceLimits


_ALLOWED_EXTENSIONS = frozenset(
    {
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".java",
        ".kt",
        ".go",
        ".rs",
        ".c",
        ".h",
        ".cpp",
        ".cs",
        ".php",
        ".rb",
        ".swift",
        ".html",
        ".css",
        ".scss",
        ".sql",
        ".md",
        ".rst",
        ".txt",
        ".yml",
        ".yaml",
        ".toml",
    }
)
_CORE_METADATA_FILENAMES = frozenset(
    {"dockerfile", "requirements.txt", "pyproject.toml", "package.json"}
)
_BLOCKED_SEGMENTS = frozenset(
    {
        "node_modules",
        "vendor",
        ".venv",
        "dist",
        "build",
        ".next",
        "coverage",
        "__pycache__",
        ".git",
    }
)
_BLOCKED_FILENAMES = frozenset({"package-lock.json", "yarn.lock", "pnpm-lock.yaml"})
_BLOCKED_SUFFIXES = (".pem", ".key", ".p12", ".min.js")
_SOURCE_SEGMENTS = frozenset({"src", "app", "server", "backend", "frontend"})
_TEST_SEGMENTS = frozenset({"tests", "test", "__tests__"})
_DOCUMENT_EXTENSIONS = frozenset({".md", ".rst", ".txt", ".yml", ".yaml", ".toml"})
_EVIDENCE_DOCUMENT_EXTENSIONS = frozenset({".md", ".rst", ".txt"})


class SourceSelection(BaseModel):
    selected: list[SourceCandidate]
    selected_bytes: int
    excluded_by_policy: int
    excluded_by_limit: int


def _normalized_parts(path: str) -> tuple[str, ...]:
    normalized = path.replace("\\", "/").casefold()
    return tuple(part for part in normalized.split("/") if part)


def _extension(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:] if dot >= 0 else ""


def is_documentation_path(path: str) -> bool:
    parts = _normalized_parts(path)
    if not parts:
        return True
    filename = parts[-1]
    return (
        filename.startswith("readme")
        or "docs" in parts
        or _extension(filename) in _EVIDENCE_DOCUMENT_EXTENSIONS
    )


def is_allowed_path(path: str) -> bool:
    parts = _normalized_parts(path)
    if not parts or _BLOCKED_SEGMENTS.intersection(parts):
        return False

    filename = parts[-1]
    if (
        filename.startswith((".env", "credentials.", "secrets."))
        or filename in _BLOCKED_FILENAMES
        or filename.endswith(_BLOCKED_SUFFIXES)
    ):
        return False

    return filename in _CORE_METADATA_FILENAMES or _extension(filename) in _ALLOWED_EXTENSIONS


def source_priority(path: str) -> int:
    parts = _normalized_parts(path)
    filename = parts[-1] if parts else ""
    if filename.startswith("readme") or filename in _CORE_METADATA_FILENAMES:
        return 0
    if _SOURCE_SEGMENTS.intersection(parts):
        return 1
    if _TEST_SEGMENTS.intersection(parts):
        return 3
    if "docs" in parts or _extension(filename) in _DOCUMENT_EXTENSIONS:
        return 4
    return 2


def select_source_candidates(
    candidates: Sequence[SourceCandidate],
    *,
    max_files: int = 300,
    max_total_bytes: int = 5_000_000,
    max_file_bytes: int = 300_000,
) -> SourceSelection:
    limits = SourceLimits(
        max_files=max_files,
        max_total_bytes=max_total_bytes,
        max_file_bytes=max_file_bytes,
    )
    allowed = [item for item in candidates if is_allowed_path(item.path)]
    selected = []
    selected_bytes = 0
    excluded_by_limit = 0
    for item in sorted(
        allowed,
        key=lambda value: (source_priority(value.path), value.path.casefold()),
    ):
        if (
            item.size > limits.max_file_bytes
            or len(selected) >= limits.max_files
            or selected_bytes + item.size > limits.max_total_bytes
        ):
            excluded_by_limit += 1
            continue
        selected.append(item)
        selected_bytes += item.size
    return SourceSelection(
        selected=selected,
        selected_bytes=selected_bytes,
        excluded_by_policy=len(candidates) - len(allowed),
        excluded_by_limit=excluded_by_limit,
    )
