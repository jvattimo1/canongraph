"""Files CanonGraph keeps for the person alone (call audio, notes, session files, the transcription
queue, recording settings). Owner-only: folders 0700, files 0600, so another account on the Mac
cannot read them. The Rust shell does the same for what it writes (desktop/src-tauri/src/private_fs.rs);
this is the Python side of that rule."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Union

from . import osport

DIR_MODE = 0o700
FILE_MODE = 0o600


def private_dir(path: Union[str, Path]) -> Path:
    """Create `path` and any missing parents (each NEW folder 0700), then make sure `path` itself is
    0700 (a folder an older version made has the default mode). Folders above it that already
    existed are left as they are."""
    p = Path(path)
    missing = []
    q = p
    while not q.exists() and q != q.parent:
        missing.append(q)
        q = q.parent
    for d in reversed(missing):
        try:
            os.mkdir(d, DIR_MODE)
        except FileExistsError:
            pass
        os.chmod(d, DIR_MODE)          # mkdir's mode is masked by the umask
    if p.is_dir() and (p.stat().st_mode & 0o777) != DIR_MODE:
        os.chmod(p, DIR_MODE)
    return p


def private_file(path: Union[str, Path]) -> None:
    """Make an existing file 0600 (no-op if it is gone)."""
    try:
        os.chmod(path, FILE_MODE)
    except OSError:
        pass


def _sync_to_disk(fd: int) -> None:
    """Ask the drive itself to store the bytes. On macOS `fsync` only hands them to the drive, whose
    cache a power loss can still empty: `F_FULLFSYNC` is the call that reaches the platter or flash."""
    try:
        import fcntl
        full = getattr(fcntl, "F_FULLFSYNC", None)
        if full is not None:
            fcntl.fcntl(fd, full)
            return
    except (ImportError, OSError):
        pass                                # a disk that does not support it: the plain call below
    os.fsync(fd)


def write_private(path: Union[str, Path], data: Union[str, bytes], durable: bool = False) -> None:
    """Write `data` to `path` atomically (temp file in the same folder, then rename), the file 0600
    from the moment it exists. The folder is made 0700 if it had to be created. `durable`: the bytes
    are forced to the drive before the rename (`F_FULLFSYNC` where there is one, else `fsync`); for
    the files whose loss costs a recording (the transcription queue, a recording's record), not for
    every private write."""
    p = Path(path)
    private_dir(p.parent)
    # A name of its own per writer: two threads or two engines storing the same file at the same
    # moment must not share a temp file (one's rename would take the other's away mid-write).
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.{os.urandom(4).hex()}.tmp")
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            if durable:
                fh.flush()
                _sync_to_disk(fh.fileno())   # stored before the rename: a power loss leaves the old file or the new one
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.chmod(tmp, FILE_MODE)           # an existing temp file keeps its old mode through O_CREAT
    osport.replace(tmp, p)


def unique_tmp(path: Union[str, Path]) -> str:
    """A temp file name beside `path` that no other writer uses: process, thread and a random part.
    A name shared by two writers (a fixed `.tmp`, or one per process) lets the second open truncate
    the first's half-written file, and the first's rename then fails or installs both writes mixed
    together (s7/M2)."""
    return f"{path}.{os.getpid()}.{threading.get_ident()}.{os.urandom(4).hex()}.tmp"
