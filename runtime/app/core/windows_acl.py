"""Windows DACL helpers for protecting local NEXUS secrets.

The data directory DACL is protected and grants full control only to the
current user, LocalSystem, and the local Administrators group. The same
policy is applied to an already-open key-file handle to avoid changing a
different file if the path is swapped after opening.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any


class WindowsACLUnavailable(RuntimeError):
    """Raised when Windows ACL protection cannot be applied or verified."""


def _win32() -> tuple[Any, Any, Any, Any, Any]:
    try:
        import msvcrt
        import win32con
        import win32security
    except ImportError as exc:  # pragma: no cover - exercised on Windows CI
        raise WindowsACLUnavailable(
            "Windows ACL support requires the pywin32 runtime dependency."
        ) from exc
    return msvcrt, win32con, win32security, __import__("win32api"), win32file


def is_reparse_point(path: Path) -> bool:
    """Reject symlinks, junctions, and other Windows reparse points."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(attributes & reparse_flag)


def _current_user_and_trusted_sids(win32security: Any, win32con: Any, win32api: Any):
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
    )
    try:
        user_sid = win32security.GetTokenInformation(
            token, win32security.TokenUser
        )[0]
    finally:
        token.Close()
    system_sid = win32security.CreateWellKnownSid(
        win32security.WinLocalSystemSid, None
    )
    admins_sid = win32security.CreateWellKnownSid(
        win32security.WinBuiltinAdministratorsSid, None
    )
    return user_sid, system_sid, admins_sid


def _build_dacl(win32security: Any, win32con: Any, sids: tuple[Any, ...], *, directory: bool):
    acl = win32security.ACL()
    inheritance = 0
    if directory:
        inheritance = (
            win32con.OBJECT_INHERIT_ACE | win32con.CONTAINER_INHERIT_ACE
        )
    for sid in sids:
        acl.AddAccessAllowedAceEx(
            win32security.ACL_REVISION,
            inheritance,
            win32con.FILE_ALL_ACCESS,
            sid,
        )
    return acl


def _verify_dacl(win32security: Any, handle: Any, expected_sids: tuple[Any, ...]) -> None:
    descriptor = win32security.GetSecurityInfo(
        handle,
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION,
    )
    dacl = descriptor.GetSecurityDescriptorDacl()
    if dacl is None:
        raise WindowsACLUnavailable("Windows security descriptor has a null DACL.")
    actual = set()
    for index in range(dacl.GetAceCount()):
        ace = dacl.GetAce(index)
        # Access-allowed ACE tuple: ((type, flags), mask, SID)
        header, _mask, sid = ace
        if header[0] == win32security.ACCESS_ALLOWED_ACE_TYPE:
            actual.add(sid)
    if actual != set(expected_sids):
        raise WindowsACLUnavailable(
            "Windows ACL verification failed: unexpected or missing access principals."
        )


def _open_object_handle(path: Path, *, directory: bool, win32con: Any, win32file: Any):
    access = win32con.READ_CONTROL | win32con.WRITE_DAC | win32con.WRITE_OWNER
    flags = win32con.FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= win32con.FILE_FLAG_BACKUP_SEMANTICS
    handle = win32file.CreateFile(
        str(path), access,
        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
        None, win32con.OPEN_EXISTING, flags, None
    )
    try:
        info = win32file.GetFileInformationByHandle(handle)
        attributes = info[0]
        if attributes & getattr(win32con, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise WindowsACLUnavailable("Windows vault paths must not be reparse points.")
        is_directory = bool(attributes & win32con.FILE_ATTRIBUTE_DIRECTORY)
        if is_directory != directory:
            raise WindowsACLUnavailable("Windows vault path has an unexpected file type.")
    except Exception:
        handle.Close()
        raise
    return handle


def _secure_handle(path: Path, *, directory: bool) -> None:
    _msvcrt, win32con, win32security, win32api, win32file = _win32()
    user_sid, system_sid, admins_sid = _current_user_and_trusted_sids(
        win32security, win32con, win32api
    )
    sids = (user_sid, system_sid, admins_sid)
    acl = _build_dacl(win32security, win32con, sids, directory=directory)
    flags = (
        win32security.DACL_SECURITY_INFORMATION
        | win32security.PROTECTED_DACL_SECURITY_INFORMATION
        | win32security.OWNER_SECURITY_INFORMATION
    )
    handle = None
    try:
        handle = _open_object_handle(
            path, directory=directory, win32con=win32con, win32file=win32file
        )
        win32security.SetSecurityInfo(
            handle, win32security.SE_FILE_OBJECT, flags,
            user_sid, None, acl, None
        )
        _verify_dacl(win32security, handle, sids)
    except WindowsACLUnavailable:
        raise
    except Exception as exc:
        kind = "directory" if directory else "key file"
        raise WindowsACLUnavailable(
            f"Could not apply or verify the protected Windows DACL on the vault {kind}."
        ) from exc
    finally:
        if handle is not None:
            handle.Close()


def secure_directory(path: Path) -> None:
    """Protect a directory before creating any secret files inside it."""
    if os.name == "nt":
        _secure_handle(path, directory=True)


def secure_file(path: Path) -> None:
    """Protect and verify an existing key file through its opened file handle."""
    if os.name == "nt":
        _secure_handle(path, directory=False)
