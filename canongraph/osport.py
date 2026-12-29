"""What differs between macOS and Windows in the engine's process plumbing, in one place.

Everything else calls these instead of `fcntl` or `os.kill(pid, 0)` (tests/test_osport.py keeps it so).

`flock(fd, flags)` with the LOCK_* flags is `fcntl.flock` where there is one. On Windows it is LockFileEx
on one byte far past any real content, because a Windows lock also blocks reading and writing the bytes
it covers and flock does not. As with flock: shared or exclusive, the system drops it when the process
ends or the descriptor closes, a second lock on the same descriptor replaces the first, and a lock that
is taken raises BlockingIOError when LOCK_NB is given.

`probe(pid)` asks whether a process exists: it returns when it does, raises ProcessLookupError when it
does not and PermissionError when it does but is not ours. On Windows `os.kill(pid, 0)` is NOT a
question: signal 0 is CTRL_C_EVENT there, so it interrupts programs.

`PipeWait(pipe).select(timeout)` is true once a child's output can be read without blocking (its end
counts), false after `timeout` seconds. Windows can only wait on sockets this way, so there it looks
at the pipe every few milliseconds.

`replace`, `rename` and `rmtree` are os.replace, os.rename and shutil.rmtree. Windows refuses them while
any program has the file open, or when it is read-only, where macOS does not: there they clear the
read-only mark and try again for a few seconds, then raise as usual.

`kill_tree(pid)` (Windows only) ends a running program and what it started. What an already finished
program left running is not found: Windows has no process groups to ask.
"""
from __future__ import annotations

import os
import selectors
import shutil
import time

try:
    import fcntl as _fcntl
except ImportError:                          # Windows
    _fcntl = None

if _fcntl is not None:
    LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = _fcntl.LOCK_SH, _fcntl.LOCK_EX, _fcntl.LOCK_NB, _fcntl.LOCK_UN

    def flock(fd, flags: int) -> None:
        _fcntl.flock(fd, flags)

    def probe(pid: int) -> None:
        os.kill(pid, 0)

    class PipeWait:
        def __init__(self, pipe):
            self._sel = selectors.DefaultSelector()
            self._sel.register(pipe, selectors.EVENT_READ)

        def select(self, timeout: float) -> bool:
            return bool(self._sel.select(timeout=timeout))

        def close(self) -> None:
            self._sel.close()

    def replace(src, dst) -> None:
        os.replace(src, dst)

    def rename(src, dst) -> None:
        os.rename(src, dst)

    def rmtree(path) -> None:
        shutil.rmtree(path)

else:  # pragma: no cover - runs on Windows only
    import ctypes
    import gc
    import msvcrt
    import subprocess
    from ctypes import wintypes

    LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8

    class _Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _P = ctypes.POINTER(_Overlapped)
    _D = wintypes.DWORD
    _k32.LockFileEx.argtypes = [wintypes.HANDLE, _D, _D, _D, _D, _P]
    _k32.LockFileEx.restype = wintypes.BOOL
    _k32.UnlockFileEx.argtypes = [wintypes.HANDLE, _D, _D, _D, _P]
    _k32.UnlockFileEx.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [_D, wintypes.BOOL, _D]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, _D]
    _k32.WaitForSingleObject.restype = _D
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, _D, ctypes.c_void_p,
                                   ctypes.POINTER(_D), ctypes.c_void_p]
    _k32.PeekNamedPipe.restype = wintypes.BOOL

    _FAIL_NOW, _EXCLUSIVE = 1, 2             # LOCKFILE_FAIL_IMMEDIATELY, LOCKFILE_EXCLUSIVE_LOCK
    _LOCK_VIOLATION, _IO_PENDING, _NOT_LOCKED = 33, 997, 158
    _ACCESS_DENIED = 5
    _SYNCHRONIZE, _QUERY_LIMITED, _WAIT_TIMEOUT = 0x00100000, 0x1000, 0x102

    def _where() -> "_Overlapped":
        o = _Overlapped()
        o.Offset, o.OffsetHigh = 0, 0x7FFFFFFF
        return o

    def flock(fd, flags: int) -> None:
        fd = fd if isinstance(fd, int) else fd.fileno()
        handle = msvcrt.get_osfhandle(fd)
        # Windows stacks locks where flock replaces them: always drop what this descriptor holds first
        if not _k32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(_where())):
            err = ctypes.get_last_error()
            if err != _NOT_LOCKED:
                raise ctypes.WinError(err)
        if flags & LOCK_UN:
            return
        how = (_EXCLUSIVE if flags & LOCK_EX else 0) | (_FAIL_NOW if flags & LOCK_NB else 0)
        if not _k32.LockFileEx(handle, how, 0, 1, 0, ctypes.byref(_where())):
            err = ctypes.get_last_error()
            if err in (_LOCK_VIOLATION, _IO_PENDING):
                raise BlockingIOError(11, "the file is locked by another process")
            raise ctypes.WinError(err)

    def probe(pid: int) -> None:
        handle = _k32.OpenProcess(_SYNCHRONIZE | _QUERY_LIMITED, False, int(pid))
        if not handle:
            if ctypes.get_last_error() == _ACCESS_DENIED:
                raise PermissionError(13, "the process exists but belongs to someone else")
            raise ProcessLookupError(3, "no such process")
        try:
            if _k32.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
                raise ProcessLookupError(3, "no such process")
        finally:
            _k32.CloseHandle(handle)

    class PipeWait:
        def __init__(self, pipe):
            self._pipe = pipe

        def select(self, timeout: float) -> bool:
            handle = msvcrt.get_osfhandle(self._pipe.fileno())
            end = time.monotonic() + timeout
            waiting = _D(0)
            while True:
                if not _k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(waiting), None):
                    return True                      # the other end is gone: a read says so at once
                if waiting.value:
                    return True
                left = end - time.monotonic()
                if left <= 0:
                    return False
                time.sleep(min(0.005, left))

        def close(self) -> None:
            pass

    BUSY_S = 5.0                             # how long a file in use is waited for

    def _writable(path) -> None:
        try:
            os.chmod(path, 0o600)            # on Windows this only clears the read-only mark
        except OSError:
            pass

    def _patiently(act):
        end = time.monotonic() + BUSY_S
        while True:
            try:
                return act()
            except PermissionError:
                if time.monotonic() >= end:
                    raise
                gc.collect()                 # a database handle nobody uses any more still holds its file
                time.sleep(0.05)

    def replace(src, dst) -> None:
        if os.path.isfile(dst):
            _writable(dst)
        _patiently(lambda: os.replace(src, dst))

    def rename(src, dst) -> None:
        _patiently(lambda: os.rename(src, dst))

    def rmtree(path) -> None:
        def again(fn, p, exc):
            if not isinstance(exc, PermissionError):
                raise exc
            _writable(p)
            _patiently(lambda: fn(p))
        shutil.rmtree(path, onexc=again)

    def kill_tree(pid: int) -> None:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                       creationflags=subprocess.CREATE_NO_WINDOW)
