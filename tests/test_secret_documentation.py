from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_environment_example_documents_only_an_optional_strong_secret_override():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")

    assert "# DJANGO_SECRET_KEY=" in example
    assert "local-workshop-only-not-for-deployment" not in example
