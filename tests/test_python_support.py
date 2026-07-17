from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def test_project_rejects_python_314_until_native_dependencies_support_it():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())

    assert project["project"]["requires-python"] == ">=3.11,<3.14"
