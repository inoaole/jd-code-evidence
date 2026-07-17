import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEACHING_FUNCTIONS = {
    "portfolio/views.py": ["messages"],
    "portfolio/services/conversation.py": ["_answer_code_question"],
    "portfolio/services/rag.py": [
        "format_context",
        "_answer_prompt",
        "_citations",
        "answer_with_context",
    ],
}
PROVIDED_FUNCTIONS = {
    "portfolio/services/repository_url.py": ["parse_github_repository_url"],
    "portfolio/services/source_policy.py": ["select_source_candidates"],
    "portfolio/services/code_documents.py": [
        "chunk_source_file",
        "build_code_documents",
    ],
    "portfolio/services/vector_store.py": ["reset_and_index", "search"],
    "portfolio/services/jd_analyzer.py": ["analyze_jd"],
}


def _function_nodes(mapping):
    for relative_path, names in mapping.items():
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for name in names:
            matches = [
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == name
            ]
            assert len(matches) == 1, f"expected one {name} in {relative_path}"
            yield relative_path, matches[0]


def _is_checkpoint(node: ast.FunctionDef) -> bool:
    if len(node.body) != 1 or not isinstance(node.body[0], ast.Raise):
        return False
    raised = node.body[0].exc
    return (
        isinstance(raised, ast.Call)
        and isinstance(raised.func, ast.Name)
        and raised.func.id == "WorkshopStepIncomplete"
    )


def test_six_chatbot_teaching_bodies_are_starter_checkpoints():
    teaching = list(_function_nodes(TEACHING_FUNCTIONS))
    provided = list(_function_nodes(PROVIDED_FUNCTIONS))

    assert len(teaching) == 6
    assert all(_is_checkpoint(node) for _, node in teaching)
    assert all(not _is_checkpoint(node) for _, node in provided)
