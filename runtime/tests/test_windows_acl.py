from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.core.windows_acl import (
    WindowsACLUnavailable,
    is_reparse_point,
    secure_directory,
    secure_file,
)


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows DACL tests run on Windows CI.")


def test_vault_directory_and_key_file_receive_verified_protected_dacls(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "nexus-vault"
    data_dir.mkdir()
    secure_directory(data_dir)

    key_path = data_dir / "vault.key"
    key_path.write_bytes(os.urandom(32))
    secure_file(key_path)

    # Re-applying the policy must be safe and idempotent.
    secure_directory(data_dir)
    secure_file(key_path)


def test_windows_vault_rejects_reparse_point_directory(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "junction-link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Creating a Windows directory symlink requires additional privileges.")

    assert is_reparse_point(link)
    with pytest.raises(WindowsACLUnavailable, match="reparse point"):
        secure_directory(link)


def test_windows_vault_rejects_reparse_point_key_file(tmp_path: Path) -> None:
    target = tmp_path / "real-key"
    target.write_bytes(os.urandom(32))
    link = tmp_path / "vault.key"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Creating a Windows file symlink requires additional privileges.")

    assert is_reparse_point(link)
    with pytest.raises(WindowsACLUnavailable, match="reparse point"):
        secure_file(link)
