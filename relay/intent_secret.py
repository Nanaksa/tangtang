"""Windows current-user DPAPI store for the private-chat helper only."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager, ExitStack, nullcontext
import os
from pathlib import Path
import re
import stat
import time

_ROOT = Path(__file__).resolve().parents[1] / 'secrets' / 'intent'
_KEY_FILE = 'openai.dpapi'
_FLAG_FILE = 'enabled.flag'
_ON = b'enabled\n'
_PATTERN = re.compile(rb'sk-proj-[A-Za-z0-9_-]{40,320}')
_MAX = 8192
_off_until = 0.0


class _Blob(c.Structure):
    _fields_ = [('size', w.DWORD), ('data', w.LPVOID)]


class _FileInfo(c.Structure):
    _fields_ = [('attributes', w.DWORD), ('times', w.FILETIME * 3),
                ('volume', w.DWORD), ('size_hi', w.DWORD), ('size_lo', w.DWORD),
                ('links', w.DWORD), ('index', w.DWORD * 2)]


if os.name == 'nt':
    _kernel = c.WinDLL('kernel32', use_last_error=True)
    _crypt = c.WinDLL('crypt32', use_last_error=True, winmode=0x800)  # System32
    _kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    _kernel.CreateFileW.restype = w.HANDLE
    _kernel.CloseHandle.argtypes = [w.HANDLE]
    _kernel.ReadFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID]
    _kernel.WriteFile.argtypes = [w.HANDLE, w.LPCVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID]
    _kernel.LocalFree.argtypes = [w.HLOCAL]
    _kernel.LocalFree.restype = w.HLOCAL
    _kernel.GetDriveTypeW.argtypes = [w.LPCWSTR]
    _kernel.GetFileInformationByHandle.argtypes = [w.HANDLE, c.POINTER(_FileInfo)]
    _kernel.GetFinalPathNameByHandleW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]
    _kernel.FlushFileBuffers.argtypes = [w.HANDLE]
    _kernel.SetFileInformationByHandle.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
    for _func, _desc in ((_crypt.CryptProtectData, w.LPCWSTR),
                         (_crypt.CryptUnprotectData, c.POINTER(w.LPWSTR))):
        _func.argtypes = [c.POINTER(_Blob), _desc, c.POINTER(_Blob), w.LPVOID,
                          w.LPVOID, w.DWORD, c.POINTER(_Blob)]
        _func.restype = w.BOOL


def _dpapi(data, *, protect):
    # Fixed purpose binding. Never request LOCAL_MACHINE scope or allow a UI prompt.
    buf = c.create_string_buffer(data)
    purpose = c.create_string_buffer(b'Tang/private-chat/OpenAI/v1')
    src = _Blob(len(data), c.addressof(buf))
    entropy = _Blob(len(purpose) - 1, c.addressof(purpose))
    dst = _Blob()
    func = _crypt.CryptProtectData if protect else _crypt.CryptUnprotectData
    try:
        if not func(c.byref(src), None, c.byref(entropy), None, None, 1, c.byref(dst)):
            raise OSError('DPAPI failed')
        if not dst.data or not 0 < dst.size <= _MAX:
            raise ValueError('Invalid data size')
        return c.string_at(dst.data, dst.size)
    finally:
        c.memset(src.data, 0, src.size)
        if dst.data:
            c.memset(dst.data, 0, dst.size)
            _kernel.LocalFree(dst.data)


@contextmanager
def _handle(path, *, folder=False, create=False, remove=False):
    # Pin each parent without FILE_SHARE_DELETE. Open a reparse point itself, never its target.
    flags = 0x00200000 | (0x02000000 if folder else 0)  # OPEN_REPARSE_POINT, BACKUP_SEMANTICS
    access = 0x80 if folder else 0x80000000  # FILE_READ_ATTRIBUTES or GENERIC_READ
    if create:
        access = 0x40000000  # GENERIC_WRITE
    if remove:
        access |= 0x10000  # DELETE
    h = _kernel.CreateFileW(str(path), access, 3 if folder else (0 if create or remove else 1),
                            None, 1 if create else 3, flags, None)  # CREATE_NEW or OPEN_EXISTING
    if h == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        info = _FileInfo()
        actual = c.create_unicode_buffer(1024)
        if (not _kernel.GetFileInformationByHandle(h, c.byref(info))
                or info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY) != folder
                or not folder and (info.links != 1 or info.size_hi or info.size_lo > _MAX)
                or not 0 < _kernel.GetFinalPathNameByHandleW(h, actual, len(actual), 0) < len(actual)
                or actual.value.casefold() != ('\\\\?\\' + str(path)).casefold()):
            raise OSError('Unsafe or unexpected path')
        yield h
    finally:
        _kernel.CloseHandle(h)


@contextmanager
def _directory(*, create=False):
    if not _ROOT.is_absolute() or _kernel.GetDriveTypeW(_ROOT.anchor) != 3:  # DRIVE_FIXED
        raise OSError('Expected a local drive')
    with ExitStack() as stack:
        for folder in (*reversed(_ROOT.parents), _ROOT):
            try:
                stack.enter_context(_handle(folder, folder=True))
            except FileNotFoundError:
                if not create or folder not in (_ROOT.parent, _ROOT):
                    raise
                folder.mkdir()
                stack.enter_context(_handle(folder, folder=True))
        yield


def _read(h):
    buf = c.create_string_buffer(_MAX + 1)
    size = w.DWORD()
    if (not _kernel.ReadFile(h, buf, len(buf), c.byref(size), None)
            or not 0 < size.value <= _MAX):
        raise ValueError('Invalid file')
    return buf.raw[:size.value]


def _write_new(name, data):
    with _handle(_ROOT / name, create=True) as h:
        size = w.DWORD()
        if (not _kernel.WriteFile(h, data, len(data), c.byref(size), None)
                or size.value != len(data) or not _kernel.FlushFileBuffers(h)):
            raise OSError('Write failed')


def _decrypt():
    with _handle(_ROOT / _KEY_FILE) as h:
        key = _dpapi(_read(h), protect=False)
    if not _PATTERN.fullmatch(key):
        raise ValueError('Unexpected key format')
    return key


def load(require_enabled=True):
    """Return an enabled project key, or ''. Only an explicit False bypasses the flag for a probe."""
    global _off_until
    normal = require_enabled is not False
    if os.name != 'nt' or (normal and time.monotonic() < _off_until):
        return ''
    try:
        with _directory(), (_handle(_ROOT / _FLAG_FILE) if normal else nullcontext()) as flag:
            if normal and _read(flag) != _ON:
                return ''
            return _decrypt().decode('ascii')
    except FileNotFoundError:
        if normal:
            _off_until = time.monotonic() + 1
    except Exception:
        pass  # A missing, unreadable or invalid credential always disables the helper.
    return ''


def _check_empty():
    for name in (_KEY_FILE, _FLAG_FILE):
        try:
            (_ROOT / name).lstat()
        except FileNotFoundError:
            continue
        raise FileExistsError('Refusing to replace existing data')


def _store(key, *, enable):
    global _off_until
    if not _PATTERN.fullmatch(key):
        raise ValueError('Invalid project key')
    with _directory(create=True):
        _check_empty()
        _write_new(_KEY_FILE, _dpapi(key, protect=True))
        if _decrypt() != key:
            raise OSError('Readback failed')
        if enable:
            _write_new(_FLAG_FILE, _ON)
        _off_until = 0.0


def _set_enabled(enabled):
    global _off_until
    with _directory():
        if enabled:
            _decrypt()
            _write_new(_FLAG_FILE, _ON)
        else:
            # Verify and remove the same handle, even if a different process races us.
            with _handle(_ROOT / _FLAG_FILE, remove=True) as h:
                if _read(h) != _ON:
                    raise ValueError('Unexpected flag')
                delete = w.BOOLEAN(1)
                if not _kernel.SetFileInformationByHandle(h, 4, c.byref(delete), c.sizeof(delete)):
                    raise OSError('Cannot remove flag')
        _off_until = 0.0
