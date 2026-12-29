"""Windows DACL enforcement for NEXUS local data files and directories."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
from typing import Any


# Values are from the Windows SDK headers. Keeping these local avoids depending
# on optional win32con symbol exports that vary across pywin32 releases.
_TOKEN_QUERY = 0x0008
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_FILE_SHARE_DELETE = 0x00000004
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_READ_CONTROL = 0x00020000
_WRITE_DAC = 0x00040000
_WRITE_OWNER = 0x00080000
_FILE_ALL_ACCESS = 0x001F01FF
_OBJECT_INHERIT_ACE = 0x01
_CONTAINER_INHERIT_ACE = 0x02


class WindowsACLUnavailable(RuntimeError):
    """Raised when Windows ACL protection cannot be applied or verified."""


def _win32() -> tuple[Any, Any, Any]:
    try:
        return tuple(importlib.import_module(name) for name in (
            "win32api", "win32file", "win32security"
        ))
    except ImportError as exc:  # pragma: no cover - Windows CI
        raise WindowsACLUnavailable(
            "Windows ACL support requires the pywin32 runtime dependency."
        ) from exc


def is_reparse_point(path: Path) -> bool:
    """Reject symlinks, junctions, and other Windows reparse points."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return path.is_symlink() or bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _trusted_sids(win32api: Any, win32security: Any) -> tuple[Any, ...]:
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), _TOKEN_QUERY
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


def _make_dacl(win32security: Any, sids: tuple[Any, ...], directory: bool):
    acl = win32security.ACL()
    inheritance = (
        _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE if directory else 0
    )
    for sid in sids:
        acl.AddAccessAllowedAceEx(
            win32security.ACL_REVISION, inheritance, _FILE_ALL_ACCESS, sid
        )
    return acl


def _open_handle(path: Path, directory: bool, win32file: Any):
    flags = _FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= _FILE_FLAG_BACKUP_SEMANTICS
    handle = win32file.CreateFile(
        str(path),
        _READ_CONTROL | _WRITE_DAC | _WRITE_OWNER,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE,
        None,
        _OPEN_EXISTING,
        flags,
        None,
    )
    try:
        info = win32file.GetFileInformationByHandle(handle)
        attributes = info[0]
        if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise WindowsACLUnavailable("NEXUS local data paths must not be reparse points.")
        if bool(attributes & _FILE_ATTRIBUTE_DIRECTORY) != directory:
            raise WindowsACLUnavailable("Windows vault path has an unexpected file type.")
    except Exception:
        handle.Close()
        raise
    return handle


def _secure(path: Path, directory: bool) -> None:
    if os.name != "nt":
        return
    if is_reparse_point(path):
        raise WindowsACLUnavailable("NEXUS local data paths must not be reparse points.")
    win32api, win32file, win32security = _win32()
    sids = _trusted_sids(win32api, win32security)
    acl = _make_dacl(win32security, sids, directory)
    security_flags = (
        win32security.DACL_SECURITY_INFORMATION
        | win32security.PROTECTED_DACL_SECURITY_INFORMATION
        | win32security.OWNER_SECURITY_INFORMATION
    )
    handle = None
    try:
        handle = _open_handle(path, directory, win32file)
        win32security.SetSecurityInfo(
            handle, win32security.SE_FILE_OBJECT, security_flags,
            sids[0], None, acl, None
        )
        descriptor = win32security.GetSecurityInfo(
            handle, win32security.SE_FILE_OBJECT,
            win32security.DACL_SECURITY_INFORMATION
        )
        actual_acl = descriptor.GetSecurityDescriptorDacl()
        if actual_acl is None or actual_acl.GetAceCount() != len(sids):
            raise WindowsACLUnavailable("Windows local-data DACL verification failed.")
        actual_sids = set()
        for index in range(actual_acl.GetAceCount()):
            header, mask, sid = actual_acl.GetAce(index)
            if header[0] != win32security.ACCESS_ALLOWED_ACE_TYPE:
                raise WindowsACLUnavailable("Windows local-data DACL contains an unexpected ACE.")
            if mask != _FILE_ALL_ACCESS:
                raise WindowsACLUnavailable("Windows local-data DACL has an unexpected access mask.")
            actual_sids.add(win32security.ConvertSidToStringSid(sid))
        expected_sids = {
            win32security.ConvertSidToStringSid(sid) for sid in sids
        }
        if actual_sids != expected_sids:
            raise WindowsACLUnavailable("Windows local-data DACL principals could not be verified.")
    except WindowsACLUnavailable:
        raise
    except Exception as exc:
        kind = "directory" if directory else "file"
        raise WindowsACLUnavailable(
            f"Could not apply or verify the protected Windows DACL on the local-data {kind}."
        ) from exc
    finally:
        if handle is not None:
            handle.Close()


def secure_directory(path: Path) -> None:
    """Protect a directory before creating private local data inside it."""
    _secure(path, directory=True)


def secure_file(path: Path) -> None:
    """Protect and verify an existing local data file through its opened handle."""
    _secure(path, directory=False)
