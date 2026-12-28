"""cg33 — why an import failed, whether trying again can help, and what "the same file" means.

THE BUG THIS EXISTS FOR. One corrupt deck in a watched folder was imported 32,282 times in five
days. Its parse raised; the engine answered 500; the folder watcher took a 500 for "the engine is
busy" and retried three seconds later; every retry created a new import row and re-read the file.
The ingest lane never went idle, and when the owner re-imported his folder the app's rows sat
behind (and, past the snapshot's first 2,000 rows, outside) that storm: the import "froze".

THE RULES.
  * A failure is recorded ONCE per file, against the file's FINGERPRINT — `(size, mtime_ns)` from a
    stat, plus its sha256 when the bytes were read anyway. Re-importing the folder, a rescan or a
    watcher event for an unchanged, known-failed file does not queue it again: it is reported as
    known-failed at once. A changed file (a new fingerprint) is tried again. A person can always
    press Retry.
  * A failure is PERMANENT or TRANSIENT. The same bytes always fail a permanent check the same way
    (a damaged archive, an unsupported type, a file with no text): never retried automatically.
    A transient one (the file locked by another app, a cloud placeholder still downloading, the
    memory busy, a permission prompt pending) is retried by the engine itself with back-off — 30 s,
    2 min, 8 min, 32 min, 2 h — and after `MAX_TRANSIENT_ATTEMPTS` it is treated as permanent until
    the file changes or a person retries.
"""
from __future__ import annotations

import errno
import os
import time
from typing import Any, Dict, Optional, Tuple

PERMANENT, TRANSIENT = "permanent", "transient"
MAX_TRANSIENT_ATTEMPTS = 5
_BACKOFF_BASE_S = 30.0
_BACKOFF_MAX_S = 7200.0

# reason_code -> class. Codes not listed are PERMANENT when the engine answered "not added" (a
# verdict about the file) and TRANSIENT when something raised (a condition of the machine).
_CLASS = {
    # the file itself: the same bytes fail the same way
    "damaged": PERMANENT, "unreadable_content": PERMANENT, "unsupported_type": PERMANENT,
    "no_text": PERMANENT, "ocr_unavailable": PERMANENT, "ocr_failed": PERMANENT,
    "extractor_missing": PERMANENT, "is_directory": PERMANENT, "not_found": PERMANENT,
    "outside_ingest_roots": PERMANENT, "hidden_path": PERMANENT, "unknown_memory": PERMANENT,
    "too_large": PERMANENT, "not_added": PERMANENT, "call_refused": PERMANENT, "refused": PERMANENT,
    "memory_ceiling": PERMANENT,      # cg197: the importer hit its memory ceiling on this file
    # cg33 file types: a password, an empty file, a zip-bomb limit, an unsafe archive path
    "encrypted": PERMANENT, "empty_file": PERMANENT, "archive_limit": PERMANENT,
    "unsafe_path": PERMANENT,
    # the machine: may pass
    "file_busy": TRANSIENT, "unreadable": TRANSIENT, "io_error": TRANSIENT,
    "engine_busy": TRANSIENT, "disk_full": TRANSIENT, "engine_error": TRANSIENT,
}

_BUSY_ERRNOS = {getattr(errno, n) for n in ("EDEADLK", "EBUSY", "EAGAIN", "ETIMEDOUT", "EINTR",
                                            "EWOULDBLOCK", "ETXTBSY") if hasattr(errno, n)}

# macOS SF_DATALESS: a File Provider / iCloud / OneDrive placeholder whose bytes are not local.
SF_DATALESS = 0x40000000
# Hash a file to compare it with a known failure only when this cheap.
HASH_MAX_BYTES = 64 * 1024 * 1024


def classify(reason_code: Optional[str], raised: bool = False) -> str:
    if reason_code in _CLASS:
        return _CLASS[reason_code]
    return TRANSIENT if raised else PERMANENT


def code_for_exception(exc: BaseException) -> str:
    """A reason code for an exception raised while reading a file (never for a verdict)."""
    name = type(exc).__name__
    if name in ("WriteLockTimeout", "MemoryInUse"):
        return "engine_busy"
    if name == "OperationalError" and "locked" in str(exc).lower():
        return "engine_busy"
    if isinstance(exc, PermissionError):
        return "unreadable"
    if isinstance(exc, MemoryError):
        return "engine_busy"
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "disk_full"
        if exc.errno in _BUSY_ERRNOS:
            return "file_busy"
        return "io_error"
    return "engine_error"


def backoff_seconds(failures: int) -> float:
    """Seconds before transient failure number `failures` (1-based) is tried again."""
    return min(_BACKOFF_MAX_S, _BACKOFF_BASE_S * (4 ** max(0, failures - 1)))


def fingerprint(path: str) -> Optional[Tuple[int, int, bool]]:
    """`(size, mtime_ns, dataless)` from one stat — never reads the file (so it never makes a cloud
    provider download it). None when the file cannot be stat'ed."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    dataless = bool(getattr(st, "st_flags", 0) & SF_DATALESS)
    return int(st.st_size), int(st.st_mtime_ns), dataless


def sha256_if_cheap(path: str, fp: Optional[Tuple[int, int, bool]]) -> Optional[str]:
    """The file's sha256 when it is local and small enough to hash in passing, else None."""
    if fp is None or fp[2] or fp[0] > HASH_MAX_BYTES:
        return None
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def blocks_requeue(row: Dict[str, Any], now: Optional[float] = None) -> bool:
    """Should this FAILED row stop an unchanged file from being queued again?"""
    if row.get("failure") == PERMANENT:
        return True
    if int(row.get("fail_count") or 0) >= MAX_TRANSIENT_ATTEMPTS:
        return True
    nxt = row.get("next_attempt_at")
    return nxt is not None and float(nxt) > (now if now is not None else time.time())
