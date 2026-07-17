import base64
import binascii
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from portfolio.domain import (
    RepositoryInfo,
    RepositoryRef,
    SourceCandidate,
    SourceFile,
)
from portfolio.errors import WorkshopError


def _require_mapping(value: Any) -> dict[str, Any]:
    if type(value) is not dict:
        raise TypeError
    return value


def _require_list(value: Any) -> list[Any]:
    if type(value) is not list:
        raise TypeError
    return value


def _require_non_empty_string(value: Any) -> str:
    if type(value) is not str or not value.strip():
        raise TypeError
    return value


def _required_string(payload: dict[str, Any], key: str) -> str:
    return _require_non_empty_string(payload[key])


def _required_bool(payload: dict[str, Any], key: str) -> bool:
    value = payload[key]
    if type(value) is not bool:
        raise TypeError
    return value


def _required_nonnegative_int(payload: dict[str, Any], key: str) -> int:
    value = payload[key]
    if type(value) is not int or value < 0:
        raise TypeError
    return value


def _optional_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if value is None:
        return ""
    if type(value) is not str:
        raise TypeError
    return value


def _repository_fields(
    payload: dict[str, Any],
) -> tuple[str, str, str, str, bool, str]:
    return (
        _required_string(payload, "name"),
        _required_string(payload, "full_name"),
        _required_string(payload, "html_url"),
        _required_string(payload, "default_branch"),
        _required_bool(payload, "private"),
        _optional_string(payload, "description"),
    )


def _fixture_repository_fields(
    repository: dict[str, Any],
) -> tuple[str, str, str, str, str, bool, str]:
    ref = _require_mapping(repository["ref"])
    owner = _required_string(ref, "owner")
    fields = _repository_fields(
        {
            "name": ref["name"],
            "full_name": ref["full_name"],
            "html_url": ref["html_url"],
            "default_branch": repository["default_branch"],
            "private": repository["private"],
            "description": repository.get("description"),
        }
    )
    return owner, *fields


def _fixture_source_files(repository: dict[str, Any]) -> list[SourceFile]:
    source_files = []
    for value in _require_list(repository["source_files"]):
        item = _require_mapping(value)
        content = item["content"]
        if type(content) is not str:
            raise TypeError
        source_files.append(
            SourceFile(
                path=_required_string(item, "path"),
                sha=_required_string(item, "sha"),
                content=content,
            )
        )
    return source_files


class GitHubClient:
    API = "https://api.github.com"

    def __init__(self, token: str | None = None, *, session: requests.Session | None = None):
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "piro-portfolio-rag-workshop",
            }
        )
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

    def _get(self, path: str, *, params: dict[str, Any] | None = None) -> requests.Response:
        for attempt in range(2):
            try:
                response = self.session.get(f"{self.API}{path}", params=params, timeout=10)
                break
            except requests.RequestException as exc:
                if attempt == 1:
                    raise WorkshopError(
                        "github_unavailable",
                        "GitHub에 연결하지 못했습니다. 네트워크를 확인해주세요.",
                        status=502,
                    ) from exc
        if response.status_code == 401:
            raise WorkshopError("github_auth", "GitHub Token이 유효하지 않습니다.", status=401)
        if response.status_code == 403:
            if response.headers.get("X-RateLimit-Remaining") == "0":
                reset = response.headers.get("X-RateLimit-Reset", "알 수 없음")
                raise WorkshopError(
                    "github_rate_limit",
                    f"GitHub 요청 한도를 초과했습니다. 재시도 시각: {reset}",
                    status=429,
                )
        if response.status_code in {403, 404}:
            raise WorkshopError(
                "github_repository_unavailable",
                "GitHub 저장소를 찾지 못했거나 접근할 수 없습니다.",
                status=404,
            )
        if response.status_code >= 400:
            raise WorkshopError("github_error", "GitHub 데이터를 읽지 못했습니다.", status=502)
        return response

    @staticmethod
    def _malformed_payload() -> WorkshopError:
        return WorkshopError("github_error", "GitHub 데이터를 읽지 못했습니다.", status=502)

    def inspect_repository(self, ref: RepositoryRef) -> RepositoryInfo:
        try:
            item = _require_mapping(self._get(f"/repos/{ref.owner}/{ref.name}").json())
            _, _, _, default_branch, private, description = _repository_fields(item)
            return RepositoryInfo(
                ref=ref,
                description=description,
                default_branch=default_branch,
                private=private,
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            raise self._malformed_payload() from None

    def resolve_default_revision(self, info: RepositoryInfo) -> tuple[str, str]:
        try:
            item = _require_mapping(
                self._get(
                    f"/repos/{info.ref.owner}/{info.ref.name}/commits/"
                    f"{quote(info.default_branch, safe='')}"
                ).json()
            )
            commit = _require_mapping(item["commit"])
            tree = _require_mapping(commit["tree"])
            return _required_string(item, "sha"), _required_string(tree, "sha")
        except (AttributeError, KeyError, TypeError, ValueError):
            raise self._malformed_payload() from None

    def list_tree(
        self, ref: RepositoryRef, tree_sha: str
    ) -> tuple[list[SourceCandidate], bool]:
        try:
            payload = _require_mapping(
                self._get(
                    f"/repos/{ref.owner}/{ref.name}/git/trees/{tree_sha}",
                    params={"recursive": "1"},
                ).json()
            )
            truncated = _required_bool(payload, "truncated")
            candidates = []
            for value in _require_list(payload["tree"]):
                item = _require_mapping(value)
                if _required_string(item, "type") != "blob":
                    continue
                candidates.append(
                    SourceCandidate(
                        path=_required_string(item, "path"),
                        sha=_required_string(item, "sha"),
                        size=_required_nonnegative_int(item, "size"),
                    )
                )
            return candidates, truncated
        except (AttributeError, KeyError, TypeError, ValueError):
            raise self._malformed_payload() from None

    def _decode_blob(self, ref: RepositoryRef, item: SourceCandidate) -> SourceFile | None:
        try:
            payload = _require_mapping(
                self._get(f"/repos/{ref.owner}/{ref.name}/git/blobs/{item.sha}").json()
            )
            encoding = _required_string(payload, "encoding")
            encoded_content = payload["content"]
            if type(encoded_content) is not str:
                raise TypeError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise self._malformed_payload() from None

        if encoding != "base64":
            return None
        encoded_content = encoded_content.replace("\n", "")
        try:
            raw = base64.b64decode(encoded_content, validate=True)
        except (binascii.Error, ValueError):
            return None
        if b"\x00" in raw:
            return None
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None
        return SourceFile(path=item.path, sha=item.sha, content=content)

    def fetch_source_files(
        self,
        ref: RepositoryRef,
        candidates: list[SourceCandidate],
        *,
        max_workers: int = 8,
    ) -> tuple[list[SourceFile], int]:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        if not candidates:
            return [], 0

        with ThreadPoolExecutor(max_workers=min(max_workers, 8)) as executor:
            futures = [executor.submit(self._decode_blob, ref, item) for item in candidates]
            results = [future.result() for future in futures]
        return [item for item in results if item is not None], results.count(None)

    def check_rate_limit(self) -> tuple[int, int]:
        payload = self._get("/rate_limit").json()["rate"]
        return int(payload["remaining"]), int(payload["limit"])


class FixtureGitHubClient:
    def __init__(self, repositories: list[dict[str, Any]]):
        self.repositories = repositories

    @classmethod
    def from_default_fixture(cls) -> "FixtureGitHubClient":
        path = Path(__file__).resolve().parents[2] / "fixtures" / "sample_github_data.json"
        values = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(values, list):
            raise WorkshopError("github_error", "샘플 저장소를 읽지 못했습니다.", status=502)
        return cls(values)

    def _repository(self, ref: RepositoryRef) -> dict[str, Any]:
        try:
            for repository in self.repositories:
                item = _require_mapping(repository)
                fixture_ref = _require_mapping(item["ref"])
                if _required_string(fixture_ref, "full_name") == ref.full_name:
                    return repository
        except (KeyError, TypeError):
            raise WorkshopError(
                "github_error", "샘플 저장소를 읽지 못했습니다.", status=502
            ) from None
        raise WorkshopError("github_not_found", "샘플 저장소를 찾지 못했습니다.", status=404)

    def inspect_repository(self, ref: RepositoryRef) -> RepositoryInfo:
        repository = self._repository(ref)
        try:
            _, _, _, _, default_branch, private, description = (
                _fixture_repository_fields(repository)
            )
            return RepositoryInfo(
                ref=ref,
                description=description,
                default_branch=default_branch,
                private=private,
            )
        except (KeyError, TypeError, ValueError):
            raise WorkshopError(
                "github_error", "샘플 저장소를 읽지 못했습니다.", status=502
            ) from None

    def resolve_default_revision(self, info: RepositoryInfo) -> tuple[str, str]:
        repository = self._repository(info.ref)
        try:
            _fixture_repository_fields(repository)
            return (
                _required_string(repository, "commit_sha"),
                _required_string(repository, "tree_sha"),
            )
        except (KeyError, TypeError, ValueError):
            raise WorkshopError(
                "github_error", "샘플 저장소를 읽지 못했습니다.", status=502
            ) from None

    def list_tree(
        self, ref: RepositoryRef, tree_sha: str
    ) -> tuple[list[SourceCandidate], bool]:
        repository = self._repository(ref)
        try:
            _fixture_repository_fields(repository)
            fixture_tree_sha = _required_string(repository, "tree_sha")
            truncated = _required_bool(repository, "truncated")
            source_files = _fixture_source_files(repository)
        except (KeyError, TypeError, ValueError):
            raise WorkshopError(
                "github_error", "샘플 저장소를 읽지 못했습니다.", status=502
            ) from None
        if fixture_tree_sha != tree_sha:
            raise WorkshopError("github_not_found", "샘플 리비전을 찾지 못했습니다.", status=404)
        candidates = [
            SourceCandidate(
                path=item.path,
                sha=item.sha,
                size=len(item.content.encode("utf-8")),
            )
            for item in source_files
        ]
        return candidates, truncated

    def fetch_source_files(
        self,
        ref: RepositoryRef,
        candidates: list[SourceCandidate],
        *,
        max_workers: int = 8,
    ) -> tuple[list[SourceFile], int]:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        repository = self._repository(ref)
        try:
            _fixture_repository_fields(repository)
            fixture_files = _fixture_source_files(repository)
        except (KeyError, TypeError, ValueError):
            raise WorkshopError(
                "github_error", "샘플 저장소를 읽지 못했습니다.", status=502
            ) from None
        by_blob = {(item.path, item.sha): item for item in fixture_files}
        results = [by_blob.get((item.path, item.sha)) for item in candidates]
        return [item for item in results if item is not None], results.count(None)

    def check_rate_limit(self) -> tuple[int, int]:
        return (5_000, 5_000)
