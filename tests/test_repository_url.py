import pytest

from portfolio.errors import WorkshopError
from portfolio.services.repository_url import parse_github_repository_url


@pytest.mark.parametrize(
    ("value", "full_name"),
    [
        ("https://github.com/owner/repository", "owner/repository"),
        ("https://github.com/owner/repository/", "owner/repository"),
        ("https://github.com/owner/repository.git", "owner/repository"),
    ],
)
def test_parse_github_repository_url(value, full_name):
    assert parse_github_repository_url(value).full_name == full_name


@pytest.mark.parametrize(
    "value",
    [
        "http://github.com/owner/repository",
        "https://example.com/owner/repository",
        "https://user:pass@github.com/owner/repository",
        "https://@github.com/owner/repository",
        "https://github.com:443/owner/repository",
        "https://github.com:8443/owner/repository",
        "https://github.com:evil/owner/repository",
        "https://GITHUB.com/owner/repository",
        "https://github.com/owner//repository",
        "https://github.com/owner/repository//",
        "https://github.com/owner/repository.git/",
        "https://github.com/owner/repository/tree/main",
        "https://github.com/owner/repository?tab=readme",
        "https://github.com/owner/repository#readme",
    ],
)
def test_parse_rejects_non_repository_urls(value):
    with pytest.raises(WorkshopError) as error:
        parse_github_repository_url(value)
    assert error.value.code == "invalid_repository_url"
