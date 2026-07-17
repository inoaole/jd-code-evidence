import re
from urllib.parse import unquote, urlsplit

from portfolio.domain import RepositoryRef
from portfolio.errors import WorkshopError


_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")


def _invalid_url() -> WorkshopError:
    return WorkshopError(
        "invalid_repository_url",
        "올바른 GitHub 저장소 URL을 입력해주세요.",
    )


def parse_github_repository_url(value: str) -> RepositoryRef:
    raw = value.strip()
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or "?" in raw
        or "#" in raw
    ):
        raise _invalid_url()
    has_trailing_slash = parsed.path.endswith("/")
    path = parsed.path[:-1] if has_trailing_slash else parsed.path
    parts = path.split("/")
    if len(parts) != 3 or parts[0]:
        raise _invalid_url()
    owner, name = (unquote(part) for part in parts[1:])
    if name.endswith(".git"):
        if has_trailing_slash:
            raise _invalid_url()
        name = name[:-4]
    if not owner or not name or not _SEGMENT.fullmatch(owner) or not _SEGMENT.fullmatch(name):
        raise _invalid_url()
    return RepositoryRef(
        owner=owner,
        name=name,
        full_name=f"{owner}/{name}",
        html_url=f"https://github.com/{owner}/{name}",
    )
