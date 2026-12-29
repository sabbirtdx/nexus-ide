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


def secure_directory(path: Path) -> None:
    """Protect a directory before creating any secret files inside it."""
    if os.name != "nt":
        return
    msvcrt, win32con, win32security, win32api, _win32file = _win32()
    del msvcrt
    if is_reparse_point(path):
        raise WindowsACLUnavailable("The Windows vault directory must not be a reparse point.")
    user_sid, system_sid, admins_sid = _current_user_and_trusted_sids(
        win32security, win32con, win32api
    )
    sids = (user_sid, system_sid, admins_sid)
    acl = _build_dacl(win32security, win32con, sids, directory=True)
    flags = (
        win32security.DACL_SECURITY_INFORMATION
        | win32security.PROTECTED_DACL_SECURITY_INFORMATION
        | win32security.OWNER_SECURITY_INFORMATION
    )
    try:
        win32security.SetNamedSecurityInfo(
            str(path), win32security.SE_FILE_OBJECT, flags,
            user_sid, None, acl, None
        )
        handle = win32security.OpenFileForWrite(str(path))
    except Exception as exc:
        raise WindowsACLUnavailable("Could not apply a protected Windows DACL to the vault directory.") from exc
    try:
        _verify_dacl(win32security, handle, sids)
    finally:
        handle.Close()


def secure_file_descriptor(fd: int) -> None:
    """Apply and verify the protected DACL on the already-open key file."""
    if os.name != "nt":
        return
    msvcrt, win32con, win32security, win32api = _win32()
    user_sid, system_sid, admins_sid = _current_user_and_trusted_sids(
        win32security, win32con, win32api
    )
    sids = (user_sid, system_sid, admins_sid)
    acl = _build_dacl(win32security, win32con, sids, directory=False)
    handle = msvcrt.get_osfhandle(fd)
    flags = (
        win32security.DACL_SECURITY_INFORMATION
        | win32security.PROTECTED_DACL_SECURITY_INFORMATION
        | win32security.OWNER_SECURITY_INFORMATION
    )
    try:
        win32security.SetSecurityInfo(
            handle, win32security.SE_FILE_OBJECT, flags,
            user_sid, None, acl, None
        )
        _verify_dacl(win32security, handle, sids)
    except Exception as exc:
        raise WindowsACLUnavailable("Could not apply or verify the Windows vault-key DACL.") from exc
