from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
import pytest

import config.secret_key as secret_key_module
from config.secret_key import LEGACY_SECRET_KEY, load_or_create_secret_key


STRONG_SECRET = "test-only-strong-secret-" + "aB3_-" * 12


def _write_key(base_dir, value: str, mode: int = 0o600):
    directory = base_dir / ".workshop"
    directory.mkdir()
    path = directory / "django-secret-key"
    path.write_text(value, encoding="utf-8")
    path.chmod(mode)
    return path


def test_explicit_environment_secret_takes_precedence_without_writing_a_file(tmp_path):
    loaded = load_or_create_secret_key(
        tmp_path,
        {"DJANGO_SECRET_KEY": STRONG_SECRET},
    )

    assert loaded == STRONG_SECRET
    assert not (tmp_path / ".workshop").exists()


@pytest.mark.parametrize(
    "value",
    ["", "too-short", "x" * 80, LEGACY_SECRET_KEY, f"{STRONG_SECRET}\n"],
)
def test_invalid_environment_secret_fails_without_echoing_its_value(tmp_path, value):
    with pytest.raises(ImproperlyConfigured) as error:
        load_or_create_secret_key(tmp_path, {"DJANGO_SECRET_KEY": value})

    if value:
        assert value not in str(error.value)
    assert not (tmp_path / ".workshop").exists()


@pytest.mark.parametrize("value", ["", "short", "z" * 80, LEGACY_SECRET_KEY])
def test_existing_invalid_secret_file_is_not_silently_regenerated(tmp_path, value):
    path = _write_key(tmp_path, value)

    with pytest.raises(ImproperlyConfigured) as error:
        load_or_create_secret_key(tmp_path, {})

    assert path.read_text(encoding="utf-8") == value
    if value:
        assert value not in str(error.value)


def test_existing_secret_file_with_public_permissions_is_rejected(tmp_path):
    path = _write_key(tmp_path, STRONG_SECRET, mode=0o644)

    with pytest.raises(ImproperlyConfigured, match="mode 0600"):
        load_or_create_secret_key(tmp_path, {})

    assert path.stat().st_mode & 0o777 == 0o644


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="POSIX ownership unavailable")
def test_existing_secret_file_owned_by_another_user_is_rejected(monkeypatch, tmp_path):
    _write_key(tmp_path, STRONG_SECRET)
    real_fstat = secret_key_module.os.fstat

    def other_owner(descriptor):
        metadata = real_fstat(descriptor)
        return SimpleNamespace(st_mode=metadata.st_mode, st_uid=os.getuid() + 1)

    monkeypatch.setattr(secret_key_module.os, "fstat", other_owner)

    with pytest.raises(ImproperlyConfigured, match="current user"):
        load_or_create_secret_key(tmp_path, {})


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks unavailable")
def test_secret_key_symlink_is_rejected(tmp_path):
    external = tmp_path / "external-secret"
    external.write_text(STRONG_SECRET, encoding="utf-8")
    external.chmod(0o600)
    directory = tmp_path / ".workshop"
    directory.mkdir()
    (directory / "django-secret-key").symlink_to(external)

    with pytest.raises(ImproperlyConfigured, match="safely read"):
        load_or_create_secret_key(tmp_path, {})


def test_concurrent_first_loads_publish_one_complete_secret(tmp_path):
    with ThreadPoolExecutor(max_workers=12) as executor:
        values = list(executor.map(lambda _: load_or_create_secret_key(tmp_path, {}), range(24)))

    assert len(set(values)) == 1
    assert len(values[0]) >= 50
    key_path = tmp_path / ".workshop" / "django-secret-key"
    assert key_path.read_text(encoding="utf-8") == values[0]
    assert key_path.stat().st_mode & 0o777 == 0o600


def test_generation_works_when_platform_does_not_expose_fchmod(monkeypatch, tmp_path):
    monkeypatch.delattr(secret_key_module.os, "fchmod")

    value = load_or_create_secret_key(tmp_path, {})

    assert len(value) >= 50


def test_generation_works_when_link_does_not_accept_follow_symlinks(
    monkeypatch, tmp_path
):
    real_link = secret_key_module.os.link

    def windows_style_link(source, destination):
        return real_link(source, destination)

    monkeypatch.setattr(secret_key_module.os, "link", windows_style_link)

    assert len(load_or_create_secret_key(tmp_path, {})) >= 50


def test_non_posix_mode_bits_are_not_mistaken_for_windows_acl_permissions(
    monkeypatch, tmp_path
):
    path = _write_key(tmp_path, STRONG_SECRET, mode=0o644)
    monkeypatch.setattr(secret_key_module, "STRICT_POSIX_FILE_MODE", False, raising=False)

    assert load_or_create_secret_key(tmp_path, {}) == STRONG_SECRET
    assert path.read_text(encoding="utf-8") == STRONG_SECRET
