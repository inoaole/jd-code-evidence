from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def test_public_snapshot_contains_only_public_workshop_materials():
    assert (ROOT / "README.md").is_file()
    assert (ROOT / "WORKSHOP.ko.md").is_file()
    assert not (ROOT / "README_WORKSHOP.md").exists()
    docs = [path.name for path in (ROOT / "docs").iterdir() if not path.name.startswith(".")]
    assert sorted(docs) == ["demo", "img"]


def test_readme_has_no_local_paths_or_tokens():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for text in ["/Users/", "/private/", "ghp_", "gho_", "github_pat_"]:
        assert text not in readme


def test_workshop_guide_describes_the_six_chatbot_steps_without_answers():
    readme = (ROOT / "WORKSHOP.ko.md").read_text(encoding="utf-8")

    required = [
        "# 피로그래밍 GitHub Code RAG 챗봇 실습",
        "v1.0.0",
        "## RAG가 무엇인가요?",
        "## 직접 작성하는 여섯 함수",
        "messages",
        "_answer_code_question",
        "format_context",
        "_answer_prompt",
        "_citations",
        "answer_with_context",
        "parse_github_repository_url",
        "select_source_candidates",
        "chunk_source_file",
        "build_code_documents",
        "reset_and_index",
        "search",
        "analyze_jd",
        "Contents: Read-only",
        "Python `3.11` 이상 `3.14` 미만",
        "macOS/Linux",
        "Windows PowerShell",
        "GITHUB_TOKEN",
        "UPSTAGE_API_KEY",
        "python -m pytest tests/test_messages_view.py -q",
        "python -m pytest tests/test_code_question.py -q",
        "python -m pytest tests/test_rag_context.py -q",
        "python -m pytest tests/test_rag_prompt.py -q",
        "python -m pytest tests/test_rag_citations.py -q",
        "python -m pytest tests/test_rag_answer.py -q",
        "`main` 브랜치에서는 같은 테스트가 `tests/test_step1_messages.py`",
        "python manage.py workshop_check",
        "python manage.py runserver 127.0.0.1:8000",
        "WorkshopStepIncomplete",
        "## 보안과 한계",
    ]
    for text in required:
        assert text in readme

    forbidden = [
        "학생",
        "workshop/portfolio-rag-solution",
        "pirogramming-portfolio-rag-workshop-instructor",
        "RECOVERY_GUIDE",
        "docs/superpowers",
        "def messages",
        "def _answer_code_question",
        "def format_context",
        "def _answer_prompt",
        "def _citations",
        "def answer_with_context",
        "/Users/",
    ]
    for text in forbidden:
        assert text not in readme


def test_public_snapshot_version_is_v1_0_0():
    assert (ROOT / "VERSION").read_text(encoding="utf-8") == "v1.0.0\n"
    with (ROOT / "pyproject.toml").open("rb") as project_file:
        project = tomllib.load(project_file)
    assert project["project"]["version"] == "1.0.0"
    assert project["project"]["requires-python"] == ">=3.11,<3.14"
