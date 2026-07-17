from portfolio.runtime import WorkshopSettings


def test_settings_keep_secrets_out_of_public_status(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "github-secret-value")
    monkeypatch.setenv("UPSTAGE_API_KEY", "upstage-secret-value")

    settings = WorkshopSettings(_env_file=None)

    assert settings.github_token.get_secret_value() == "github-secret-value"
    assert settings.upstage_api_key.get_secret_value() == "upstage-secret-value"
    assert settings.public_status() == {
        "github": "configured",
        "upstage": "configured",
        "chroma": "not_indexed",
    }
    assert "github-secret-value" not in repr(settings)
    assert "upstage-secret-value" not in repr(settings)


def test_blank_tokens_become_none(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.setenv("UPSTAGE_API_KEY", "")

    settings = WorkshopSettings(_env_file=None)

    assert settings.github_token is None
    assert settings.upstage_api_key is None
