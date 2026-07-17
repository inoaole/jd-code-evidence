from copy import deepcopy
import threading
import time

import pytest
import requests
import responses

from portfolio.domain import RepositoryInfo, RepositoryRef, SourceCandidate, SourceFile
from portfolio.errors import WorkshopError
from portfolio.services.github_client import FixtureGitHubClient, GitHubClient


API = "https://api.github.com"


def repository_ref(
    *,
    owner: str = "owner",
    name: str = "repo",
    html_url: str | None = None,
) -> RepositoryRef:
    return RepositoryRef(
        owner=owner,
        name=name,
        full_name=f"{owner}/{name}",
        html_url=html_url or f"https://github.com/{owner}/{name}",
    )


def repository_info(*, default_branch: str = "main") -> RepositoryInfo:
    return RepositoryInfo(
        ref=repository_ref(),
        description="repository",
        default_branch=default_branch,
        private=False,
    )


def repository_payload(**overrides):
    payload = {
        "name": "repo",
        "full_name": "owner/repo",
        "html_url": "https://github.com/owner/repo",
        "description": "repository",
        "default_branch": "main",
        "private": False,
    }
    payload.update(overrides)
    return payload


def assert_safe_payload_error(call):
    with pytest.raises(WorkshopError) as error:
        call()
    assert error.value.code == "github_error"
    assert error.value.status == 502
    assert "private-source" not in error.value.public_message


@responses.activate
def test_retries_one_network_transport_failure_then_succeeds():
    url = f"{API}/repos/owner/repo"
    responses.get(url, body=requests.ConnectionError("temporary network failure"))
    responses.get(
        url,
        json=repository_payload(),
        status=200,
    )

    result = GitHubClient().inspect_repository(repository_ref())

    assert result.default_branch == "main"
    assert len(responses.calls) == 2


@responses.activate
def test_stops_after_exactly_one_network_transport_retry():
    url = f"{API}/repos/owner/repo"
    responses.get(url, body=requests.Timeout("first timeout"))
    responses.get(url, body=requests.ConnectionError("second failure"))

    with pytest.raises(WorkshopError) as error:
        GitHubClient().inspect_repository(repository_ref())

    assert error.value.code == "github_unavailable"
    assert len(responses.calls) == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "github_auth"),
        (403, "github_repository_unavailable"),
        (404, "github_repository_unavailable"),
        (500, "github_error"),
    ],
)
@responses.activate
def test_does_not_retry_mapped_http_responses(status, code):
    responses.get(f"{API}/repos/owner/repo", json={"message": "mapped"}, status=status)

    with pytest.raises(WorkshopError) as error:
        GitHubClient().inspect_repository(repository_ref())

    assert error.value.code == code
    assert len(responses.calls) == 1


@responses.activate
def test_hides_whether_repository_is_private_or_missing():
    public_errors = []
    api_details = {
        403: "private repository owner/private-repo requires admin access",
        404: "repository owner/missing-repo does not exist",
    }
    for status, detail in api_details.items():
        responses.get(
            f"{API}/repos/owner/repo",
            json={"message": detail},
            status=status,
        )
        with pytest.raises(WorkshopError) as error:
            GitHubClient(token="secret-token").inspect_repository(repository_ref())
        public_errors.append(
            (error.value.code, error.value.public_message, error.value.status)
        )
        assert detail not in error.value.public_message
        assert "secret-token" not in error.value.public_message

    assert public_errors[0] == public_errors[1] == (
        "github_repository_unavailable",
        "GitHub 저장소를 찾지 못했거나 접근할 수 없습니다.",
        404,
    )


@responses.activate
def test_inspects_private_repository_without_returning_token():
    responses.get(
        f"{API}/repos/owner/private-repo",
        json={
            "name": "private-repo",
            "full_name": "owner/private-repo",
            "html_url": "https://github.com/owner/private-repo",
            "description": "private code",
            "default_branch": "main",
            "private": True,
        },
    )

    info = GitHubClient(token="secret").inspect_repository(
        repository_ref(owner="owner", name="private-repo")
    )

    assert info.private is True
    assert info.description == "private code"
    assert responses.calls[0].request.headers["Authorization"] == "Bearer secret"
    assert "secret" not in responses.calls[0].request.url
    assert "secret" not in repr(info)


@responses.activate
def test_maps_malformed_repository_payload_to_safe_error():
    responses.get(
        f"{API}/repos/owner/repo",
        json={"default_branch": {"raw": "private-source"}, "private": False},
    )

    with pytest.raises(WorkshopError) as error:
        GitHubClient(token="secret").inspect_repository(repository_ref())

    assert error.value.code == "github_error"
    assert error.value.status == 502
    assert "private-source" not in error.value.public_message
    assert "secret" not in error.value.public_message


@pytest.mark.parametrize(
    ("field", "wrong_value"),
    [
        ("name", {"raw": "private-source"}),
        ("full_name", ""),
        ("html_url", ["private-source"]),
        ("default_branch", {"raw": "private-source"}),
        ("private", "false"),
    ],
)
@responses.activate
def test_rejects_complete_repository_payload_with_wrong_typed_required_field(
    field, wrong_value
):
    responses.get(
        f"{API}/repos/owner/repo",
        json=repository_payload(**{field: wrong_value}),
    )

    assert_safe_payload_error(
        lambda: GitHubClient(token="secret").inspect_repository(repository_ref())
    )


@responses.activate
def test_resolves_commit_and_tree_sha_with_encoded_branch_name():
    responses.get(
        f"{API}/repos/owner/repo/commits/feature%2Fcode-rag",
        json={"sha": "commit123", "commit": {"tree": {"sha": "tree123"}}},
    )

    commit_sha, tree_sha = GitHubClient().resolve_default_revision(
        repository_info(default_branch="feature/code-rag")
    )

    assert (commit_sha, tree_sha) == ("commit123", "tree123")


@responses.activate
def test_maps_malformed_revision_payload_to_safe_error():
    responses.get(
        f"{API}/repos/owner/repo/commits/main",
        json={"sha": "private-source", "commit": {}},
    )

    with pytest.raises(WorkshopError) as error:
        GitHubClient(token="secret").resolve_default_revision(repository_info())

    assert error.value.code == "github_error"
    assert "private-source" not in error.value.public_message
    assert "secret" not in error.value.public_message


@pytest.mark.parametrize(
    "payload",
    [
        {"sha": {"raw": "private-source"}, "commit": {"tree": {"sha": "tree123"}}},
        {"sha": "commit123", "commit": {"tree": {"sha": {"raw": "private-source"}}}},
        {"sha": "", "commit": {"tree": {"sha": "tree123"}}},
    ],
)
@responses.activate
def test_rejects_complete_revision_payload_with_wrong_typed_or_empty_sha(payload):
    responses.get(f"{API}/repos/owner/repo/commits/main", json=payload)

    assert_safe_payload_error(
        lambda: GitHubClient(token="secret").resolve_default_revision(repository_info())
    )


@responses.activate
def test_lists_only_blob_candidates_and_reports_truncation():
    responses.get(
        f"{API}/repos/owner/repo/git/trees/tree123",
        match=[responses.matchers.query_param_matcher({"recursive": "1"})],
        json={
            "truncated": True,
            "tree": [
                {"type": "blob", "path": "src/app.py", "sha": "a", "size": 12},
                {"type": "tree", "path": "src", "sha": "b"},
                {"type": "commit", "path": "vendor/submodule", "sha": "c"},
            ],
        },
    )

    candidates, truncated = GitHubClient().list_tree(repository_ref(), "tree123")

    assert [item.path for item in candidates] == ["src/app.py"]
    assert truncated is True


@responses.activate
def test_maps_malformed_tree_payload_to_safe_error():
    responses.get(
        f"{API}/repos/owner/repo/git/trees/tree123",
        json={"truncated": False, "tree": [{"type": "blob", "path": "private-source"}]},
    )

    with pytest.raises(WorkshopError) as error:
        GitHubClient(token="secret").list_tree(repository_ref(), "tree123")

    assert error.value.code == "github_error"
    assert "private-source" not in error.value.public_message
    assert "secret" not in error.value.public_message


@pytest.mark.parametrize(
    "payload",
    [
        {
            "truncated": "false",
            "tree": [{"type": "blob", "path": "src/app.py", "sha": "a", "size": 12}],
        },
        {
            "truncated": False,
            "tree": [
                {
                    "type": "blob",
                    "path": "src/app.py",
                    "sha": {"raw": "private-source"},
                    "size": 12,
                }
            ],
        },
        {
            "truncated": False,
            "tree": [{"type": "blob", "path": "src/app.py", "sha": "a", "size": True}],
        },
        {
            "truncated": False,
            "tree": [{"type": "blob", "path": "", "sha": "a", "size": 12}],
        },
    ],
)
@responses.activate
def test_rejects_complete_tree_payload_with_wrong_typed_blob_metadata(payload):
    responses.get(f"{API}/repos/owner/repo/git/trees/tree123", json=payload)

    assert_safe_payload_error(
        lambda: GitHubClient(token="secret").list_tree(repository_ref(), "tree123")
    )


@responses.activate
def test_fetch_source_files_decodes_utf8_and_skips_binary():
    responses.get(
        f"{API}/repos/owner/repo/git/blobs/text",
        json={"encoding": "base64", "content": "cHJpbnQoJ29rJykK"},
    )
    responses.get(
        f"{API}/repos/owner/repo/git/blobs/bin",
        json={"encoding": "base64", "content": "YQBi"},
    )

    files, skipped = GitHubClient().fetch_source_files(
        repository_ref(),
        [
            SourceCandidate(path="src/app.py", sha="text", size=12),
            SourceCandidate(path="src/raw.py", sha="bin", size=3),
        ],
        max_workers=2,
    )

    assert [(item.path, item.content) for item in files] == [("src/app.py", "print('ok')\n")]
    assert skipped == 1


@responses.activate
def test_fetch_source_files_counts_invalid_base64_and_non_utf8_as_skipped():
    responses.get(
        f"{API}/repos/owner/repo/git/blobs/base64",
        json={"encoding": "base64", "content": "not base64!"},
    )
    responses.get(
        f"{API}/repos/owner/repo/git/blobs/utf8",
        json={"encoding": "base64", "content": "/w=="},
    )

    files, skipped = GitHubClient().fetch_source_files(
        repository_ref(),
        [
            SourceCandidate(path="src/bad-base64.py", sha="base64", size=8),
            SourceCandidate(path="src/bad-utf8.py", sha="utf8", size=1),
        ],
    )

    assert files == []
    assert skipped == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"encoding": {"raw": "private-source"}, "content": "cHJpbnQoJ29rJykK"},
        {"encoding": "base64", "content": {"raw": "private-source"}},
        {"encoding": "base64"},
        {"content": "cHJpbnQoJ29rJykK"},
    ],
)
@responses.activate
def test_rejects_wrong_typed_blob_encoding_fields_without_leaking_payload(payload):
    responses.get(f"{API}/repos/owner/repo/git/blobs/text", json=payload)
    candidate = SourceCandidate(path="src/app.py", sha="text", size=12)

    assert_safe_payload_error(
        lambda: GitHubClient(token="secret").fetch_source_files(
            repository_ref(), [candidate]
        )
    )


def test_fetch_source_files_preserves_candidate_order_and_caps_workers_at_eight():
    class RecordingGitHubClient(GitHubClient):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.maximum_active = 0
            self.lock = threading.Lock()

        def _decode_blob(self, ref, item):
            with self.lock:
                self.active += 1
                self.maximum_active = max(self.maximum_active, self.active)
            time.sleep((12 - int(item.sha)) / 1_000)
            with self.lock:
                self.active -= 1
            return SourceFile(path=item.path, sha=item.sha, content=item.path)

    client = RecordingGitHubClient()
    candidates = [
        SourceCandidate(path=f"src/{index}.py", sha=str(index), size=1) for index in range(12)
    ]

    files, skipped = client.fetch_source_files(repository_ref(), candidates, max_workers=20)

    assert [item.path for item in files] == [item.path for item in candidates]
    assert client.maximum_active <= 8
    assert skipped == 0


def test_fixture_client_matches_live_repository_interface():
    client = FixtureGitHubClient.from_default_fixture()
    ref = RepositoryRef(
        owner="synthetic",
        name="portfolio-sample",
        full_name="synthetic/portfolio-sample",
        html_url="https://example.invalid/synthetic/portfolio-sample",
    )

    info = client.inspect_repository(ref)
    commit_sha, tree_sha = client.resolve_default_revision(info)
    candidates, truncated = client.list_tree(ref, tree_sha)
    files, skipped = client.fetch_source_files(ref, candidates, max_workers=2)

    assert info.description.startswith("수업 복구용 합성 fixture")
    assert info.default_branch == "main"
    assert info.private is False
    assert commit_sha == "fixture-commit-001"
    assert tree_sha == "fixture-tree-001"
    assert truncated is False
    assert [item.path for item in candidates] == [item.path for item in files]
    assert any(item.path == "src/reviews.py" and "class Review" in item.content for item in files)
    assert skipped == 0


def test_fixture_rejects_string_visibility_without_leaking_payload():
    client = FixtureGitHubClient.from_default_fixture()
    repository = deepcopy(client.repositories[0])
    repository["private"] = "false"
    malformed = FixtureGitHubClient([repository])

    assert_safe_payload_error(
        lambda: malformed.inspect_repository(
            repository_ref(
                owner="synthetic",
                name="portfolio-sample",
                html_url="https://example.invalid/synthetic/portfolio-sample",
            )
        )
    )


@pytest.mark.parametrize(
    ("location", "field", "wrong_value"),
    [
        ("ref", "name", {"raw": "private-source"}),
        ("ref", "full_name", ""),
        ("ref", "html_url", ["private-source"]),
        ("repository", "default_branch", {"raw": "private-source"}),
    ],
)
def test_fixture_rejects_wrong_typed_required_repository_metadata(
    location, field, wrong_value
):
    client = FixtureGitHubClient.from_default_fixture()
    repository = deepcopy(client.repositories[0])
    target = repository["ref"] if location == "ref" else repository
    target[field] = wrong_value
    malformed = FixtureGitHubClient([repository])
    ref = repository_ref(
        owner="synthetic",
        name="portfolio-sample",
        html_url="https://example.invalid/synthetic/portfolio-sample",
    )

    assert_safe_payload_error(lambda: malformed.inspect_repository(ref))


@pytest.mark.parametrize("field", ["commit_sha", "tree_sha"])
def test_fixture_rejects_dict_revision_sha_without_leaking_payload(field):
    client = FixtureGitHubClient.from_default_fixture()
    repository = deepcopy(client.repositories[0])
    repository[field] = {"raw": "private-source"}
    malformed = FixtureGitHubClient([repository])
    ref = RepositoryRef.model_validate(repository["ref"])
    info = RepositoryInfo(ref=ref, default_branch="main", private=False)

    assert_safe_payload_error(lambda: malformed.resolve_default_revision(info))


@pytest.mark.parametrize(
    ("field", "wrong_value"),
    [("truncated", "false"), ("source_sha", {"raw": "private-source"})],
)
def test_fixture_rejects_wrong_typed_tree_payload_without_leaking_values(field, wrong_value):
    client = FixtureGitHubClient.from_default_fixture()
    repository = deepcopy(client.repositories[0])
    if field == "source_sha":
        repository["source_files"][0]["sha"] = wrong_value
    else:
        repository[field] = wrong_value
    malformed = FixtureGitHubClient([repository])
    ref = RepositoryRef.model_validate(repository["ref"])

    assert_safe_payload_error(lambda: malformed.list_tree(ref, "fixture-tree-001"))


def test_fixture_does_not_expose_retired_username_and_readme_adapters():
    client = FixtureGitHubClient.from_default_fixture()

    retired_names = ("list_" + "public_repositories", "fetch_" + "repository")
    assert all(not hasattr(client, name) for name in retired_names)
    assert all(not hasattr(GitHubClient(), name) for name in retired_names)


@responses.activate
def test_maps_rate_limit_to_safe_public_error():
    responses.get(
        f"{API}/repos/owner/repo",
        json={"message": "API rate limit exceeded"},
        status=403,
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1783959999"},
    )

    try:
        GitHubClient(token="secret-token").inspect_repository(repository_ref())
    except WorkshopError as error:
        assert error.code == "github_rate_limit"
        assert error.status == 429
        assert "secret-token" not in error.public_message
    else:
        raise AssertionError("WorkshopError was not raised")
