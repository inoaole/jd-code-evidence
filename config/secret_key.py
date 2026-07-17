from collections.abc import Mapping
import os
from pathlib import Path
import secrets
import stat
import tempfile

from django.core.exceptions import ImproperlyConfigured


SECRET_KEY_ENV = "DJANGO_SECRET_KEY"
SECRET_KEY_FILENAME = "django-secret-key"
LEGACY_SECRET_KEY = "local-workshop-only-not-for-deployment"
MIN_SECRET_KEY_LENGTH = 50
STRICT_POSIX_FILE_MODE = os.name == "posix"


def _invalid_secret(source: str) -> ImproperlyConfigured:
    return ImproperlyConfigured(
        f"{source} is not a safe Django secret key. "
        f"Use at least {MIN_SECRET_KEY_LENGTH} characters with 5 unique characters."
    )


def validate_secret_key(value: str, source: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) < MIN_SECRET_KEY_LENGTH
        or len(set(value)) < 5
        or value != value.strip()
        or "\x00" in value
        or value == LEGACY_SECRET_KEY
    ):
        raise _invalid_secret(source)
    return value


def _read_secret_file(path: Path) -> str:
    if path.is_symlink():
        raise ImproperlyConfigured(f"Cannot safely read Django secret key file: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise ImproperlyConfigured(
            f"Cannot safely read Django secret key file: {path}"
        ) from error

    try:
        metadata = os.fstat(descriptor)
        unsafe_mode = (
            STRICT_POSIX_FILE_MODE and stat.S_IMODE(metadata.st_mode) != 0o600
        )
        unsafe_owner = (
            STRICT_POSIX_FILE_MODE
            and hasattr(os, "getuid")
            and metadata.st_uid != os.getuid()
        )
        if not stat.S_ISREG(metadata.st_mode) or unsafe_mode or unsafe_owner:
            raise ImproperlyConfigured(
                "Django secret key file must be a regular mode 0600 file owned by "
                f"the current user: {path}"
            )
        encoded = os.read(descriptor, 4_097)
        if len(encoded) > 4_096:
            raise _invalid_secret("Django secret key file")
        try:
            value = encoded.decode("utf-8")
        except UnicodeDecodeError as error:
            raise _invalid_secret("Django secret key file") from error
    finally:
        os.close(descriptor)

    return validate_secret_key(value, "Django secret key file")


def _publish_new_secret(path: Path) -> None:
    candidate = secrets.token_urlsafe(64)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".django-secret-key-",
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        if fchmod := getattr(os, "fchmod", None):
            fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", closefd=True) as temporary:
            temporary.write(candidate)
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            os.link(temporary_path, path)
        except FileExistsError:
            pass
    finally:
        temporary_path.unlink(missing_ok=True)


def load_or_create_secret_key(
    base_dir: Path,
    environ: Mapping[str, str | None] | None = None,
) -> str:
    environment = os.environ if environ is None else environ
    if SECRET_KEY_ENV in environment:
        return validate_secret_key(environment[SECRET_KEY_ENV], SECRET_KEY_ENV)

    key_directory = base_dir / ".workshop"
    key_directory.mkdir(parents=True, exist_ok=True)
    key_path = key_directory / SECRET_KEY_FILENAME
    try:
        key_path.lstat()
    except FileNotFoundError:
        _publish_new_secret(key_path)
    return _read_secret_file(key_path)
