import pytest
from pydantic import ValidationError

from portfolio.domain import SourceCandidate
from portfolio.services import source_policy
from portfolio.services.source_policy import select_source_candidates


def candidate(path, size=100, sha="a"):
    return SourceCandidate(path=path, size=size, sha=sha)


@pytest.mark.parametrize(
    "path",
    ["README.md", "readme", "docs/api.py", "guide.md", "guide.rst", "notes.txt", ""],
)
def test_identifies_documentation_paths(path):
    assert source_policy.is_documentation_path(path) is True


@pytest.mark.parametrize(
    "path",
    ["src/app.py", "package.json", "config/settings.yml", "pyproject.toml", "Dockerfile"],
)
def test_keeps_code_and_configuration_paths_for_jd_evidence(path):
    assert source_policy.is_documentation_path(path) is False


def test_source_policy_prioritizes_readme_and_source_then_tests_and_docs():
    result = select_source_candidates(
        [
            candidate("docs/guide.md"),
            candidate("tests/test_app.py"),
            candidate("src/app.py"),
            candidate("README.md"),
        ],
        max_files=3,
    )

    assert [item.path for item in result.selected] == [
        "README.md",
        "src/app.py",
        "tests/test_app.py",
    ]
    assert result.excluded_by_limit == 1


@pytest.mark.parametrize(
    "extension",
    [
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
    ],
)
def test_source_policy_allows_approved_extensions_case_insensitively(extension):
    path = f"project/example{extension.upper()}"

    result = select_source_candidates([candidate(path)])

    assert [item.path for item in result.selected] == [path]
    assert result.excluded_by_policy == 0


@pytest.mark.parametrize(
    "path",
    [
        "Dockerfile",
        "REQUIREMENTS.TXT",
        "config/PYPROJECT.TOML",
        "frontend/PACKAGE.JSON",
    ],
)
def test_source_policy_allows_approved_exact_filenames_case_insensitively(path):
    result = select_source_candidates([candidate(path)])

    assert [item.path for item in result.selected] == [path]


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".ENV.production",
        ".env-local.toml",
        ".envrc.toml",
        "config/credentials.json",
        "config/CREDENTIALS.YML",
        "config/secrets.yml",
        "config/SECRETS.TOML",
        "private/server.pem",
        "private/server.KEY",
        "private/server.p12",
        "static/app.min.js",
        "package-lock.json",
        "YARN.LOCK",
        "pnpm-lock.yaml",
        "image.png",
    ],
)
def test_source_policy_excludes_unsafe_or_generated_paths(path):
    result = select_source_candidates([candidate(path)])

    assert result.selected == []
    assert result.excluded_by_policy == 1


@pytest.mark.parametrize(
    "segment",
    [
        "node_modules",
        "vendor",
        ".venv",
        "dist",
        "build",
        ".next",
        "coverage",
        "__pycache__",
        ".git",
    ],
)
def test_source_policy_blocks_dependency_and_generated_path_segments(segment):
    result = select_source_candidates([candidate(f"src/{segment.upper()}/app.py")])

    assert result.selected == []
    assert result.excluded_by_policy == 1


def test_source_policy_normalizes_backslashes_for_security_checks():
    result = select_source_candidates([candidate("src\\NODE_MODULES\\index.js")])

    assert result.selected == []
    assert result.excluded_by_policy == 1


def test_source_policy_preserves_the_original_path():
    original_path = "SRC/Feature/App.PY"

    result = select_source_candidates([candidate(original_path)])

    assert [item.path for item in result.selected] == [original_path]


def test_source_policy_prioritizes_core_metadata_over_source_files():
    result = select_source_candidates(
        [candidate("src/app.py"), candidate("package.json")],
        max_files=1,
    )

    assert [item.path for item in result.selected] == ["package.json"]


def test_source_policy_sorts_equal_priority_paths_case_insensitively():
    result = select_source_candidates(
        [candidate("src/Zebra.py"), candidate("src/alpha.py")],
    )

    assert [item.path for item in result.selected] == ["src/alpha.py", "src/Zebra.py"]


def test_source_policy_applies_file_count_total_bytes_and_single_file_limits():
    result = select_source_candidates(
        [candidate("src/a.py", 6), candidate("src/b.py", 6), candidate("src/c.py", 301_000)],
        max_files=2,
        max_total_bytes=10,
        max_file_bytes=300_000,
    )

    assert [item.path for item in result.selected] == ["src/a.py"]
    assert result.selected_bytes == 6
    assert result.excluded_by_limit == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_files": 0},
        {"max_files": 301},
        {"max_total_bytes": 0},
        {"max_total_bytes": 5_000_001},
        {"max_file_bytes": 0},
        {"max_file_bytes": 300_001},
    ],
)
def test_source_policy_rejects_limits_outside_hard_bounds(overrides):
    with pytest.raises(ValidationError):
        select_source_candidates([], **overrides)


def test_source_policy_allows_smaller_positive_limit_overrides():
    result = select_source_candidates(
        [candidate("src/app.py", size=1)],
        max_files=1,
        max_total_bytes=1,
        max_file_bytes=1,
    )

    assert [item.path for item in result.selected] == ["src/app.py"]
