from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from app.core import vault


def _use_data_dir(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(vault, "get_data_dir", lambda: path)


def test_missing_vault_key_is_not_created_by_read_only_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _use_data_dir(monkeypatch, data_dir)

    assert vault._load_master_key(create=False) is None
    assert not (data_dir / "vault.key").exists()


def test_vault_key_is_created_with_owner_only_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _use_data_dir(monkeypatch, data_dir)

    key = vault._load_master_key()
    key_path = data_dir / "vault.key"

    assert key is not None and len(key) == 32
    assert vault._load_master_key(create=False) == key
    if os.name != "nt":
        assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics are required")
def test_vault_rejects_symbolic_link_key_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    target = tmp_path / "outside-key"
    target.write_bytes(b"x" * 32)
    (data_dir / "vault.key").symlink_to(target)
    _use_data_dir(monkeypatch, data_dir)

    with pytest.raises(vault.VaultError, match="symbolic link|opened safely"):
        vault._load_master_key()


def test_vault_rejects_non_regular_key_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "vault.key").mkdir()
    _use_data_dir(monkeypatch, data_dir)

    with pytest.raises(vault.VaultError, match="regular file|opened safely"):
        vault._load_master_key()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits are not portable to Windows")
def test_existing_vault_key_permissions_are_tightened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    key_path = data_dir / "vault.key"
    key_path.write_bytes(os.urandom(32))
    key_path.chmod(0o644)
    _use_data_dir(monkeypatch, data_dir)

    assert vault._load_master_key(create=False) == key_path.read_bytes()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
