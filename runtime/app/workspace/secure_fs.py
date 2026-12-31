"""Descriptor-based workspace filesystem operations.

POSIX operations stay anchored to directory file descriptors and reject symlinks
at every component. Windows uses conservative path checks because Python does
not expose equivalent portable openat semantics there.
"""
from __future__ import annotations

import hashlib
import ctypes
import ctypes.util
import errno
import hmac
import os
import stat
import sys
import uuid
import threading
from functools import wraps
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

class UnsafeFilesystemPath(OSError):
    pass

class FileConflict(OSError):
    pass


_MUTATION_LOCK = threading.RLock()


def _serialize_mutation(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _MUTATION_LOCK:
            return function(*args, **kwargs)
    return wrapped


def _link_no_replace(src_name: str, dst_name: str, src_fd: int, dst_fd: int) -> None:
    """Create a hard link without replacing the destination, including on Android.

    Python builds for Android may omit os.link even though bionic exports
    linkat(). Keep both directory descriptors and relative names so this
    operation remains anchored to the already-validated workspace parents.
    """
    link = getattr(os, "link", None)
    if link is not None:
        try:
            link(src_name, dst_name, src_dir_fd=src_fd, dst_dir_fd=dst_fd, follow_symlinks=False)
            return
        except NotImplementedError:
            pass

    libc_name = ctypes.util.find_library("c")
    try:
        libc = ctypes.CDLL(libc_name or None, use_errno=True)
        linkat = libc.linkat
    except (OSError, AttributeError) as exc:
        raise OSError(errno.ENOTSUP, "Atomic no-overwrite rename is unsupported on this platform.") from exc

    linkat.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    linkat.restype = ctypes.c_int
    result = linkat(src_fd, os.fsencode(src_name), dst_fd, os.fsencode(dst_name), 0)
    if result != 0:
        error_number = ctypes.get_errno()
        if error_number == errno.EEXIST:
            raise FileExistsError(error_number, os.strerror(error_number), dst_name)
        raise OSError(error_number, os.strerror(error_number), dst_name)

def _renameat2_no_replace(src_name: str, dst_name: str, src_fd: int, dst_fd: int) -> bool:
    """Use Linux/Android renameat2(RENAME_NOREPLACE) when available.

    Returns False when the platform or filesystem does not support the flag so
    the caller can fall back to the hard-link based implementation.
    """
    if not sys.platform.startswith(("linux", "android")):
        return False
    libc_name = ctypes.util.find_library("c")
    try:
        libc = ctypes.CDLL(libc_name or None, use_errno=True)
        renameat2 = libc.renameat2
    except (OSError, AttributeError):
        return False
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    result = renameat2(
        src_fd,
        os.fsencode(src_name),
        dst_fd,
        os.fsencode(dst_name),
        1,  # RENAME_NOREPLACE
    )
    if result == 0:
        return True
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        raise FileExistsError(error_number, os.strerror(error_number), dst_name)
    unsupported = {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}
    if hasattr(errno, "ENOTSUP"):
        unsupported.add(errno.ENOTSUP)
    if error_number in unsupported:
        return False
    raise OSError(error_number, os.strerror(error_number), dst_name)


def _rename_no_replace(src_name: str, dst_name: str, src_fd: int, dst_fd: int) -> None:
    if _renameat2_no_replace(src_name, dst_name, src_fd, dst_fd):
        return
    _link_no_replace(src_name, dst_name, src_fd, dst_fd)
    try:
        os.unlink(src_name, dir_fd=src_fd)
    except OSError:
        try:
            os.unlink(dst_name, dir_fd=dst_fd)
        except OSError:
            pass
        raise


def _flags_directory() -> int:
    return os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def _raise_if_symlink_error(exc: OSError) -> None:
    if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
        raise UnsafeFilesystemPath("Symbolic links and non-directory path components are not allowed.") from exc

def _secure_windows_directory(path: Path) -> None:
    if os.name != "nt":
        return
    try:
        from app.core.windows_acl import secure_directory
        secure_directory(path)
    except Exception as exc:
        raise UnsafeFilesystemPath("Workspace directory ACL could not be secured.") from exc


def _secure_windows_file(path: Path) -> None:
    if os.name != "nt":
        return
    try:
        from app.core.windows_acl import secure_file
        secure_file(path)
    except Exception as exc:
        raise UnsafeFilesystemPath("Workspace file ACL could not be secured.") from exc

@contextmanager
def parent_handle(root: Path, parts: list[str], *, create: bool = False) -> Iterator[tuple[int | None, str, Path]]:
    if not parts:
        raise UnsafeFilesystemPath("A file path is required.")
    fallback = root
    if os.name == "nt" or not hasattr(os, "O_NOFOLLOW"):
        _secure_windows_directory(fallback)
        for part in parts[:-1]:
            fallback = fallback / part
            if fallback.is_symlink():
                raise UnsafeFilesystemPath("Symbolic links are not allowed.")
            if not fallback.exists() and create:
                fallback.mkdir(mode=0o700)
            if not fallback.is_dir():
                raise UnsafeFilesystemPath("A parent directory is unavailable.")
            _secure_windows_directory(fallback)
        yield None, parts[-1], fallback
        return
    try:
        fd = os.open(root, _flags_directory())
    except OSError as exc:
        _raise_if_symlink_error(exc)
        raise
    try:
        for part in parts[:-1]:
            try:
                next_fd = os.open(part, _flags_directory(), dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, _flags_directory(), dir_fd=fd)
            except OSError as exc:
                _raise_if_symlink_error(exc)
                raise
            os.close(fd)
            fd = next_fd
        yield fd, parts[-1], root.joinpath(*parts[:-1])
    finally:
        os.close(fd)

def read_file(root: Path, parts: list[str], limit: int) -> bytes:
    with parent_handle(root, parts) as (fd, name, parent):
        if fd is None:
            target = parent / name
            if target.is_symlink():
                raise UnsafeFilesystemPath("Symbolic links are not allowed.")
            _secure_windows_file(target)
            handle = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        else:
            try:
                handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as exc:
                _raise_if_symlink_error(exc)
                raise
        try:
            info = os.fstat(handle)
            if not stat.S_ISREG(info.st_mode):
                raise UnsafeFilesystemPath("Only regular files are allowed.")
            chunks = bytearray()
            while len(chunks) <= limit:
                chunk = os.read(handle, min(65536, limit + 1 - len(chunks)))
                if not chunk:
                    break
                chunks.extend(chunk)
            if len(chunks) > limit:
                raise ValueError("file_too_large")
            return bytes(chunks)
        finally:
            os.close(handle)

@_serialize_mutation
def atomic_write(root: Path, parts: list[str], data: bytes, expected_sha256: str | None, *, create_parents: bool = False) -> tuple[bool, str]:
    digest = hashlib.sha256(data).hexdigest()
    with parent_handle(root, parts, create=create_parents) as (fd, name, parent):
        target = parent / name
        if fd is None:
            exists = target.exists()
            if target.is_symlink():
                raise UnsafeFilesystemPath("Symbolic links are not allowed.")
            if exists:
                _secure_windows_file(target)
                current = read_file(root, parts, 1_048_576)
                if len(current) > 1_048_576:
                    raise ValueError("file_too_large")
                current_hash = hashlib.sha256(current).hexdigest()
                if expected_sha256 is None or not hmac.compare_digest(expected_sha256.lower(), current_hash):
                    raise FileConflict("File changed since it was loaded.")
            elif expected_sha256 is not None:
                raise FileConflict("File no longer exists.")
            temp = parent / (".nexus-write-" + uuid.uuid4().hex + ".tmp")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            out = os.open(temp, flags, 0o600)
            try:
                with os.fdopen(out, "wb") as stream:
                    stream.write(data); stream.flush(); os.fsync(stream.fileno())
                os.replace(temp, target)
                _secure_windows_file(target)
            except Exception:
                temp.unlink(missing_ok=True)
                raise
            return not exists, digest
        try:
            try:
                try:
                    existing_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
                except OSError as exc:
                    _raise_if_symlink_error(exc)
                    raise
                info = os.fstat(existing_fd)
                if not stat.S_ISREG(info.st_mode):
                    raise UnsafeFilesystemPath("Target is not a regular file.")
                current = bytearray()
                while len(current) <= 1_048_576:
                    chunk = os.read(existing_fd, min(65536, 1_048_577-len(current)))
                    if not chunk: break
                    current.extend(chunk)
                os.close(existing_fd)
                current_hash = hashlib.sha256(current).hexdigest()
                if expected_sha256 is None or not hmac.compare_digest(expected_sha256.lower(), current_hash):
                    raise FileConflict("File changed since it was loaded.")
                exists = True
                # Workspace files are private to the runtime owner. Preserve
                # owner execute/read/write bits, but never carry group/other
                # permissions forward when atomically replacing a file.
                mode = stat.S_IMODE(info.st_mode) & 0o700
            except FileNotFoundError:
                if expected_sha256 is not None:
                    raise FileConflict("File no longer exists.")
                exists = False
                mode = 0o600
            temp_name = ".nexus-write-" + uuid.uuid4().hex + ".tmp"
            out = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(out, "wb") as stream:
                    stream.write(data); stream.flush(); os.fsync(stream.fileno())
                if exists:
                    os.chmod(temp_name, mode, dir_fd=fd)
                os.replace(temp_name, name, src_dir_fd=fd, dst_dir_fd=fd)
                os.fsync(fd)
            except Exception:
                try: os.unlink(temp_name, dir_fd=fd)
                except OSError: pass
                raise
            return not exists, digest
        finally:
            pass

@_serialize_mutation
def delete_file(root: Path, parts: list[str], expected_sha256: str) -> str:
    with parent_handle(root, parts) as (fd, name, parent):
        if fd is None:
            target = parent / name
            if target.is_symlink() or not target.is_file():
                raise UnsafeFilesystemPath("Only regular files can be deleted.")
            _secure_windows_file(target)
            data = read_file(root, parts, 1_048_576)
            digest = hashlib.sha256(data).hexdigest()
            if not hmac.compare_digest(expected_sha256.lower(), digest):
                raise FileConflict("File changed since it was loaded.")
            target.unlink()
            return digest
        try:
            handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError as exc:
            _raise_if_symlink_error(exc)
            raise
        try:
            info = os.fstat(handle)
            if not stat.S_ISREG(info.st_mode):
                raise UnsafeFilesystemPath("Only regular files can be deleted.")
            data = bytearray()
            while len(data) <= 1_048_576:
                chunk = os.read(handle, min(65536, 1_048_577-len(data)))
                if not chunk: break
                data.extend(chunk)
            if len(data) > 1_048_576:
                raise ValueError("file_too_large")
            digest = hashlib.sha256(data).hexdigest()
            if not hmac.compare_digest(expected_sha256.lower(), digest):
                raise FileConflict("File changed since it was loaded.")
            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                raise FileConflict("File changed during deletion.")
            os.unlink(name, dir_fd=fd)
            return digest
        finally:
            os.close(handle)

@_serialize_mutation
def rename_file(root: Path, source_parts: list[str], destination_parts: list[str], expected_sha256: str) -> str:
    data = read_file(root, source_parts, 1_048_576)
    digest = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(expected_sha256.lower(), digest):
        raise FileConflict("File changed since it was loaded.")
    with parent_handle(root, source_parts) as (src_fd, src_name, src_parent):
        with parent_handle(root, destination_parts, create=False) as (dst_fd, dst_name, dst_parent):
            if src_fd is None or dst_fd is None:
                src = src_parent / src_name; dst = dst_parent / dst_name
                if src.is_symlink() or dst.is_symlink() or dst.exists():
                    raise FileConflict("Destination is unavailable.")
                _secure_windows_file(src)
                os.rename(src, dst)
                _secure_windows_file(dst)
            else:
                try:
                    os.stat(dst_name, dir_fd=dst_fd, follow_symlinks=False)
                    raise FileConflict("Destination already exists.")
                except FileNotFoundError:
                    pass
                # Both primitives are atomic and fail if the destination
                # appeared after the existence check; plain rename() could
                # overwrite it.
                try:
                    _rename_no_replace(src_name, dst_name, src_fd, dst_fd)
                except FileExistsError as exc:
                    raise FileConflict("Destination already exists.") from exc
                os.fsync(src_fd)
                if src_fd != dst_fd: os.fsync(dst_fd)
    return digest


@contextmanager
def directory_handle(root: Path, parts: list[str]) -> Iterator[tuple[int | None, Path]]:
    """Open a directory without following any component symlink."""
    fallback = root
    if os.name == "nt" or not hasattr(os, "O_NOFOLLOW"):
        _secure_windows_directory(fallback)
        for part in parts:
            fallback = fallback / part
            if fallback.is_symlink() or not fallback.is_dir():
                raise UnsafeFilesystemPath("Workspace directory is unavailable or symbolic.")
            _secure_windows_directory(fallback)
        yield None, fallback
        return
    try:
        fd = os.open(root, _flags_directory())
    except OSError as exc:
        _raise_if_symlink_error(exc)
        raise
    try:
        for part in parts:
            try:
                next_fd = os.open(part, _flags_directory(), dir_fd=fd)
            except OSError as exc:
                _raise_if_symlink_error(exc)
                raise
            os.close(fd)
            fd = next_fd
        yield fd, root.joinpath(*parts)
    finally:
        os.close(fd)
