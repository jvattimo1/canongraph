"""cg259 — archive a project that is not open, and bring it back with one click.

An ARCHIVE is the WHOLE project folder (the log, indexes, assets, session log, settings: nothing
is left out, unlike an export) packed into one compressed zip under ``<home>/_archive/``:

    <id>.cgarchive      the zip (``id`` = ``<project name>@<YYYYMMDDTHHMMSS>``)
        project/<path>          every file of the folder, deflated (stored when it does not shrink)
        __cgarchive__/manifest.json   format, name, every file's size, sha256, mode and mtime
    <id>.json           the sidecar: name, archived on, size before / after, documents, calls, files,
                        the manifest's sha256 and the folder's tree signature. The Archived list is
                        read from sidecars ONLY (an archive is never opened to list it).

Only ``*-shm`` files (SQLite's wal-index, rebuilt on open) are not packed. ``*.lock`` files are packed
but not compared against the folder (they change when probed).

ORDER OF OPERATIONS (archive). The folder is the only copy until step 7; at every point either the
complete folder or a verified archive exists:

  1. refuse (not the open project, no running/queued import, no live recording, nothing else
     running); take the job lock; hold the project's workers off (``bgworker.hold_project``), stop
     them (``bgworker.stop``), reset the engine; refuse if a worker or another server still has it.
  2. scan the folder (tree signature S0); refuse a link or special file.
  3. pack to ``.<id>.partial`` (sha256 of every file taken while it is read; a file whose size or
     mtime moved while it was read is a refusal). A failure or a cancel here deletes the partial.
  4. verify the partial: reopen, list == manifest, every member decompressed (size, sha256, CRC),
     every member compared with a fresh read of the folder's file; the folder re-scanned (== S0).
  5. write the sidecar (state ``pending``), then rename the partial to ``<id>.cgarchive`` (atomic).
  6. under the project-creation lock: re-check the signature (== S0) and that the project is not
     open, then ONE atomic rename of the folder to ``_archive/<id>.removing`` (the project is gone
     from the list at this instant); re-check the renamed tree; if it moved, rename it back and
     delete the archive.
  7. sidecar state ``archived`` (atomic), then delete ``<id>.removing``; reset the engine.

A crash is repaired by ``recover()`` at the next start of the desktop engine (it does nothing while
another process holds the job flock): a partial is deleted; a ``pending`` sidecar with the folder
still in place deletes the archive (the folder is complete); a ``pending`` sidecar with the folder in
``.removing`` rolls forward if the tree still matches the verified one, else rolls back; an
``archived`` sidecar with a ``.removing`` leftover finishes the delete.

RESTORE: unpack to ``_archive/<id>.restoring`` (same filesystem as the projects), checking every
member's size and sha256 against the manifest (whose own sha256 is in the sidecar); under the
project-creation lock rename into place under the old name, or the first free ``name-2`` (never over
an existing project); check the restored log reads and its document count matches; ONLY THEN delete
the archive and its sidecar. Any failure leaves the archive untouched and removes the unpacked copy.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
import zlib
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import osport

ARCHIVE_DIR = "_archive"
SUFFIX = ".cgarchive"
FORMAT = "canongraph-project-archive"
FORMAT_VERSION = 1
MANIFEST_MEMBER = "__cgarchive__/manifest.json"
PREFIX = "project/"
CHUNK = 1024 * 1024
SKIP_SUFFIXES = ("-shm",)               # SQLite's wal-index: rebuilt on open
_ID_RX = re.compile(r"^[A-Za-z0-9._-]+@\d{8}T\d{6}(-\d+)?\Z")

# Test seam: called with the name of each point where a crash is worth testing. A test raises a
# BaseException here to simulate the process dying (no except-Exception cleanup runs).
_fault: Callable[[str], None] = lambda point: None


class ArchiveError(Exception):
    """A refusal or failure a person can act on. `reason` is structural."""

    def __init__(self, message: str, reason: str = "failed"):
        super().__init__(message)
        self.reason = reason


class _Cancelled(Exception):
    pass


# ── paths ───────────────────────────────────────────────────────────────────────────────────

def _home() -> str:
    from .profile import canongraph_home
    return canongraph_home()


def archive_dir() -> str:
    return os.path.join(_home(), ARCHIVE_DIR)


def _ensure_dir() -> str:
    from .profile import _secure_dir
    d = archive_dir()
    _secure_dir(_home())
    _secure_dir(d)
    return d


def _fsync_dir(path: str) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_json_atomic(path: str, obj: Dict) -> None:
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        _unlink(tmp)                  # cg265: a failed write (a full disk) leaves no temp file
        raise
    osport.replace(tmp, path)
    _fsync_dir(os.path.dirname(path))


def _side_path(aid: str) -> str:
    return os.path.join(archive_dir(), aid + ".json")


def _file_path(aid: str) -> str:
    return os.path.join(archive_dir(), aid + SUFFIX)


def _valid_id(aid: Any) -> str:
    if not isinstance(aid, str) or not _ID_RX.match(aid):
        raise ArchiveError("that is not an archive of this Mac", "not_found")
    return aid


def _read_sidecar(aid: str) -> Optional[Dict]:
    try:
        with open(_side_path(aid), encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) and obj.get("format") == FORMAT else None
    except (OSError, ValueError):
        return None


# ── the job (one at a time: in this process by a lock, across processes by a flock) ───────────────

_JOB_LOCK = threading.Lock()      # one archive / restore job at a time in this process. It is taken
#                                   by no other code path and nothing is awaited under it but the job.
_STATE = threading.Lock()         # guards _JOB (a dict copy is handed out)
_JOB: Optional[Dict] = None
_CANCEL = threading.Event()
_FLOCK_FD: Optional[int] = None


def _take_flock() -> bool:
    """The cross-process half of the job lock (another engine, a stale start-up recovery)."""
    global _FLOCK_FD
    try:
        from canongraph import osport as fcntl
    except ImportError:  # pragma: no cover
        return True
    fd = os.open(os.path.join(_ensure_dir(), ".job.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _FLOCK_FD = fd
    return True


def _drop_flock() -> None:
    global _FLOCK_FD
    if _FLOCK_FD is not None:
        try:
            os.close(_FLOCK_FD)
        except OSError:
            pass
        _FLOCK_FD = None


def status() -> Dict:
    with _STATE:
        return dict(_JOB) if _JOB else {}


def _set(**kw) -> None:
    with _STATE:
        if _JOB is not None:
            _JOB.update(kw)


class _Progress:
    """Bytes processed across the phases of one job; cancel is checked at every chunk."""

    def __init__(self, total: int):
        self.done = 0
        _set(bytes_total=total, bytes_done=0)

    def add(self, n: int) -> None:
        if _CANCEL.is_set():
            raise _Cancelled()
        self.done += n
        _set(bytes_done=self.done)


def busy_with(name: str) -> bool:
    """Is a job running on this project name (delete / rename refuse meanwhile)?"""
    with _STATE:
        return bool(_JOB and _JOB.get("state") == "running" and _JOB.get("name") == name
                    and _JOB.get("kind") == "archive")


def cancel() -> Dict:
    with _STATE:
        job = _JOB
        if not job or job.get("state") != "running":
            return {"cancelled": False, "reason": "nothing is running"}
        if not job.get("cancellable", True):
            return {"cancelled": False, "reason": "it is finishing; it cannot be stopped now"}
    _CANCEL.set()
    return {"cancelled": True}


# ── scanning a folder ───────────────────────────────────────────────────────────────────────

def _volatile(rel: str) -> bool:
    return rel.endswith(".lock")


def _scan(root: str) -> Tuple[List[Dict], List[Dict]]:
    """(files, dirs) of a project folder, sorted. A link or a special file is a refusal."""
    files: List[Dict] = []
    dirs: List[Dict] = []

    def walk(abs_dir: str, rel_dir: str) -> None:
        with os.scandir(abs_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for e in entries:
            rel = f"{rel_dir}{e.name}"
            if e.is_symlink():
                raise ArchiveError(f"the folder holds a link ({rel}); an archive keeps real files "
                                   "only", "has_link")
            st = e.stat(follow_symlinks=False)
            if e.is_dir(follow_symlinks=False):
                dirs.append({"path": rel, "mode": st.st_mode & 0o7777})
                walk(e.path, rel + "/")
            elif e.is_file(follow_symlinks=False):
                if rel.endswith(SKIP_SUFFIXES):
                    continue
                files.append({"path": rel, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                              "mode": st.st_mode & 0o7777, "volatile": _volatile(rel)})
            else:
                raise ArchiveError(f"the folder holds a special file ({rel})", "has_link")

    walk(root, "")
    return files, dirs


def _tree_sig(files: List[Dict], dirs: List[Dict]) -> str:
    h = hashlib.sha256()
    for f in files:
        if not f["volatile"]:
            h.update(f"F\0{f['path']}\0{f['size']}\0{f['mtime_ns']}\n".encode())
    for d in dirs:
        h.update(f"D\0{d['path']}\n".encode())
    return h.hexdigest()


def _sig_of(root: str) -> str:
    return _tree_sig(*_scan(root))


def _sha_file(path: str, progress: Optional[_Progress] = None) -> Tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
            n += len(b)
            if progress:
                progress.add(len(b))
    return h.hexdigest(), n


def _compressible(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(128 * 1024)
    except OSError:
        return True
    if len(head) < 4096:
        return True
    return len(zlib.compress(head, 1)) < 0.95 * len(head)


def _emit(w, chunk: bytes) -> None:
    """The one place packed bytes are written (a test makes it run out of disk)."""
    w.write(chunk)


# ── facts recorded at archive time (never by opening the archive) ───────────────────────────────

def _facts(name: str, dd: str) -> Dict:
    documents, calls = None, 0
    path = os.path.join(dd, "log.sqlite")
    if os.path.exists(path):
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
            try:
                documents = int(con.execute("SELECT COUNT(*) FROM document").fetchone()[0])
            finally:
                con.close()
        except sqlite3.Error:
            documents = None
        try:
            from .calls import calllist
            calls = len(calllist._read_project(name, dd))
        except Exception:  # noqa: BLE001
            calls = 0
    return {"documents": documents, "calls": calls}


# ── refusals ────────────────────────────────────────────────────────────────────────────────

def _imports_pending(dd: str) -> int:
    path = os.path.join(dd, "extraction_jobs.sqlite")
    if not os.path.exists(path):
        return 0
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        try:
            return int(con.execute("SELECT COUNT(*) FROM import_item WHERE state IN "
                                   "('queued','reading')").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def _open_names(S) -> set:
    from .profile import read_active_profile
    out = set()
    try:
        a = read_active_profile()
        if a:
            out.add(a)
    except Exception:  # noqa: BLE001
        pass
    try:
        n = S._active_name()
        if n:
            out.add(n)
    except Exception:  # noqa: BLE001
        pass
    return out


def check_archivable(S, name: str) -> str:
    """The project's folder, or an ArchiveError that says why not."""
    from .profile import _validate_profile_name, list_profiles, profile_dir, ProfileError
    try:
        _validate_profile_name(name)
    except ProfileError as e:
        raise ArchiveError(str(e), "bad_name")
    if name == "default":
        raise ArchiveError("the 'default' project cannot be archived (it is made again when "
                           "missing)", "reserved")
    if name not in list_profiles():
        raise ArchiveError(f"there is no project {name!r}", "not_found")
    if name in _open_names(S):
        raise ArchiveError("open another project first: the open project cannot be archived",
                           "open_project")
    dd = profile_dir(name)
    n = _imports_pending(dd)
    if n:
        raise ArchiveError(f"{n} file{'s are' if n != 1 else ' is'} still being imported into this "
                           "project; wait for the import to finish or cancel it", "import_running")
    try:
        from .calls import recording
        if recording.call_in_progress():
            raise ArchiveError("a call is being recorded; archive when it has finished",
                               "recording")
    except ArchiveError:
        raise
    except Exception:  # noqa: BLE001
        pass
    with _STATE:
        if _JOB and _JOB.get("state") == "running":
            raise ArchiveError("another archive or restore is running; wait for it", "job_running")
    return dd


def preview(S, name: str) -> Dict:
    """What archiving would do, from the engine: name, size, documents (the page shows these)."""
    dd = check_archivable(S, name)
    files, _dirs = _scan(dd)
    f = _facts(name, dd)
    return {"name": name, "bytes": sum(x["size"] for x in files), "files": len(files),
            "documents": f["documents"], "calls": f["calls"], "confirm_required": True}


# ── packing and verifying ───────────────────────────────────────────────────────────────────

def _pack(dd: str, partial: str, name: str, files: List[Dict], dirs: List[Dict],
          prog: _Progress) -> Dict:
    entries = []
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=6,
                         allowZip64=True) as zf:
        for d in dirs:
            zi = zipfile.ZipInfo(PREFIX + d["path"] + "/")
            zi.external_attr = (0o40000 | d["mode"]) << 16
            zf.writestr(zi, b"")
        for f in files:
            src = os.path.join(dd, f["path"])
            zi = zipfile.ZipInfo(PREFIX + f["path"], time.gmtime(max(0, f["mtime_ns"] // 10**9))[:6]
                                 if f["mtime_ns"] // 10**9 >= 315532800 else (1980, 1, 1, 0, 0, 0))
            zi.external_attr = (0o100000 | f["mode"]) << 16
            zi.compress_type = (zipfile.ZIP_DEFLATED if f["size"] and _compressible(src)
                                else zipfile.ZIP_STORED)
            h, n = hashlib.sha256(), 0
            with open(src, "rb") as fh:
                st1 = os.fstat(fh.fileno())
                with zf.open(zi, "w", force_zip64=True) as w:
                    while True:
                        b = fh.read(CHUNK)
                        if not b:
                            break
                        h.update(b)
                        n += len(b)
                        _emit(w, b)
                        prog.add(len(b))
                        _fault("packing")
                st2 = os.fstat(fh.fileno())
            st3 = os.stat(src)
            if (n != f["size"] or (st1.st_size, st1.st_mtime_ns) != (st2.st_size, st2.st_mtime_ns)
                    or (st3.st_size, st3.st_mtime_ns, st3.st_ino) != (st1.st_size, st1.st_mtime_ns,
                                                                      st1.st_ino)
                    or st3.st_mtime_ns != f["mtime_ns"]):
                raise ArchiveError(f"{f['path']} changed while it was being packed; nothing was "
                                   "removed. Try again when the project is quiet", "changed")
            entries.append({**f, "sha256": h.hexdigest()})
        manifest = {"format": FORMAT, "format_version": FORMAT_VERSION, "name": name,
                    "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "files": entries, "dirs": dirs}
        raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        zf.writestr(MANIFEST_MEMBER, raw)
    manifest["_sha256"] = hashlib.sha256(raw).hexdigest()
    return manifest


def _verify(dd: str, partial: str, manifest: Dict, sig0: str, prog: _Progress) -> None:
    """The archive reopened and listed; every member's size and sha256 against the manifest AND
    against a fresh read of the folder; the folder unchanged since the scan."""
    try:
        zf = zipfile.ZipFile(partial)
    except (zipfile.BadZipFile, OSError) as e:
        raise ArchiveError(f"the archive could not be reopened ({type(e).__name__})", "verify")
    with zf:
        want = {PREFIX + f["path"] for f in manifest["files"]}
        want |= {PREFIX + d["path"] + "/" for d in manifest["dirs"]}
        want.add(MANIFEST_MEMBER)
        got = set(zf.namelist())
        if got != want:
            raise ArchiveError("the archive's listing does not match the folder", "verify")
        try:
            mraw = zf.read(MANIFEST_MEMBER)
        except (zipfile.BadZipFile, zlib.error, OSError) as e:
            raise ArchiveError(f"the archive's manifest cannot be read ({type(e).__name__})",
                               "verify")
        if hashlib.sha256(mraw).hexdigest() != manifest["_sha256"]:
            raise ArchiveError("the archive's manifest does not read back as written", "verify")
        for f in manifest["files"]:
            h, n = hashlib.sha256(), 0
            try:
                with zf.open(PREFIX + f["path"]) as r:        # CRC is checked at EOF
                    while True:
                        b = r.read(CHUNK)
                        if not b:
                            break
                        h.update(b)
                        n += len(b)
                        prog.add(len(b))
            except (zipfile.BadZipFile, zlib.error, OSError) as e:
                raise ArchiveError(f"{f['path']} does not read back from the archive "
                                   f"({type(e).__name__})", "verify")
            if n != f["size"] or h.hexdigest() != f["sha256"]:
                raise ArchiveError(f"{f['path']} does not match in the archive", "verify")
            if not f["volatile"]:
                try:
                    fh, fn = _sha_file(os.path.join(dd, f["path"]), prog)
                except OSError as e:
                    raise ArchiveError(f"{f['path']} cannot be read from the folder ({e})",
                                       "changed")
                if fn != f["size"] or fh != f["sha256"]:
                    raise ArchiveError(f"{f['path']} changed while the archive was being "
                                       "checked; nothing was removed", "changed")
    if _sig_of(dd) != sig0:
        raise ArchiveError("the project changed while its archive was being made; nothing was "
                           "removed. Try again when the project is quiet", "changed")


# ── archive ─────────────────────────────────────────────────────────────────────────────────

def _restore_name(name: str) -> str:
    """cg296: the name a restore gives the project. A project from before cg290 whose name starts with
    a dot comes back without it (as an import of such an archive does): never refused, never hidden."""
    return name.lstrip(".") or name          # nothing left: the rule refuses it as before


def _new_id(name: str) -> str:
    # cg296: never a leading dot: `list_archived` skips dot files, so such an archive was invisible
    base = f"{_restore_name(name)}@{datetime.now().strftime('%Y%m%dT%H%M%S')}"
    aid, n = base, 2
    while os.path.exists(_side_path(aid)) or os.path.exists(_file_path(aid)):
        aid, n = f"{base}-{n}", n + 1
    return aid


def _engine_open(path: str, original: str) -> bool:
    """cg260: does any engine hold the project open: another process (an exclusive probe of
    `<path>/engine.lock`, which follows the folder when it is renamed) or this one (its own handles
    are keyed by the folder's original path)?"""
    from . import engine_lock
    if engine_lock.in_use(path):
        return True
    with engine_lock._MUTEX:
        return engine_lock._HELD.get(engine_lock._key(original), 0) > 0


def _rmtree(path: str) -> None:
    osport.rmtree(path)


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _start(kind: str, name: str, aid: Optional[str], fn: Callable[[], Dict], total: int = 0) -> Dict:
    global _JOB
    if not _JOB_LOCK.acquire(blocking=False):
        raise ArchiveError("another archive or restore is running; wait for it", "job_running")
    if not _take_flock():
        _JOB_LOCK.release()
        raise ArchiveError("another CanonGraph is archiving or restoring; wait for it",
                           "job_running")
    _CANCEL.clear()
    with _STATE:
        _JOB = {"kind": kind, "name": name, "id": aid, "state": "running", "phase": "starting",
                "bytes_done": 0, "bytes_total": total, "cancellable": True, "error": None,
                "reason": None, "started_at": time.time()}

    def run() -> None:
        try:
            out = fn()
            _set(state="done", phase="done", result=out)
        except _Cancelled:
            _set(state="cancelled", phase="cancelled")
        except ArchiveError as e:
            _set(state="failed", phase="failed", error=str(e), reason=e.reason)
        except Exception as e:  # noqa: BLE001 — the real reason, never "internal error"
            _set(state="failed", phase="failed", error=f"{type(e).__name__}: {e}", reason="failed")
        finally:
            _set(cancellable=False, finished_at=time.time())
            _drop_flock()
            _JOB_LOCK.release()

    threading.Thread(target=run, name="cg-archive-job", daemon=True).start()
    return status()


def start_archive(S, name: str) -> Dict:
    dd = check_archivable(S, name)
    _ensure_dir()
    return _start("archive", name, None, lambda: _run_archive(S, name, dd))


def _unmarked_warning(e: OSError) -> str:
    """cg277: what to tell the person when the last small write of an archive failed. Plain words: what failed
    and what happens next; never the system's error text, which carries a path."""
    full = getattr(e, "errno", None) == errno.ENOSPC or "disk is full" in str(e).lower()
    what = "the disk is full" if full else "the disk would not take the last small write"
    return (f"the project is archived and checked, but {what}, so the archive could not be marked finished; "
            "it is completed and the old folder removed at the next start. "
            + ("Free some disk space and restart CanonGraph." if full else "Restart CanonGraph."))


def _run_archive(S, name: str, dd: str) -> Dict:
    from . import bgworker
    from .profile import _creation_lock, profile_dir, graph_in_use, resolve_read_profile
    adir = _ensure_dir()
    aid = _new_id(name)
    _set(id=aid, phase="stopping")
    partial = os.path.join(adir, f".{aid}.partial")
    removing = os.path.join(adir, aid + ".removing")
    moved = False
    try:
        bgworker.hold_project(dd)
    except bgworker.MarkUnwritable as e:    # cg278: never archived unmarked
        raise ArchiveError(str(e), "disk_full" if e.errno == errno.ENOSPC else "failed") from e
    try:
        S._reset_backend()
        S._stop_workers_for(name)
        if bgworker.running(dd):
            raise ArchiveError("a worker of this project will not stop; try again in a minute",
                               "worker")
        if graph_in_use(resolve_read_profile(name)):
            raise ArchiveError("this project is in use by another running CanonGraph; close it "
                               "there first", "in_use")
        files, dirs = _scan(dd)
        sig0 = _tree_sig(files, dirs)
        total = sum(f["size"] for f in files)
        facts = _facts(name, dd)
        prog = _Progress(total * 3)       # pack, read back the archive, re-read the folder
        _set(phase="packing", project_bytes=total)
        try:
            manifest = _pack(dd, partial, name, files, dirs, prog)
            _fault("after_pack")
            _set(phase="checking")
            _verify(dd, partial, manifest, sig0, prog)
            _fault("after_verify")
            bytes_after = os.path.getsize(partial)
            side = {"format": FORMAT, "format_version": FORMAT_VERSION, "id": aid, "name": name,
                    "state": "pending", "archived_at": datetime.now(timezone.utc).isoformat(
                        timespec="seconds"), "bytes_before": total, "bytes_after": bytes_after,
                    "files": len(files), "documents": facts["documents"], "calls": facts["calls"],
                    "manifest_sha256": manifest["_sha256"], "tree_sig": sig0}
            with open(partial, "r+b") as pf:       # Windows can only flush a file open for writing
                os.fsync(pf.fileno())
            _write_json_atomic(_side_path(aid), side)
            _fault("after_sidecar")
            osport.replace(partial, _file_path(aid))
            _fsync_dir(adir)
            _fault("after_rename_archive")
        except BaseException as e:
            if isinstance(e, Exception):             # a crash (BaseException) cleans nothing
                _unlink(partial)
                _unlink(_side_path(aid))
                _unlink(_file_path(aid))
            raise
        # Past this line the archive is verified. From here the job can no longer be cancelled.
        _set(phase="removing", cancellable=False)
        try:
            with _creation_lock(_home()):
                if name in _open_names(S):
                    raise ArchiveError("the project was opened while it was being archived; "
                                       "nothing was removed", "changed")
                if _sig_of(dd) != sig0:
                    raise ArchiveError("the project changed while its archive was being made; "
                                       "nothing was removed", "changed")
                if _engine_open(dd, dd):
                    raise ArchiveError("this project was opened by a running CanonGraph while it "
                                       "was being archived; nothing was removed", "in_use")
                osport.rename(dd, removing)             # ONE atomic step: the project leaves the list
                moved = True
                _fault("after_move_folder")
                # cg260: an engine that opened the project after the first probe (an AI app's, or a
                # request of this one) still has its files open: what it writes from now on would go
                # into the folder about to be deleted and be lost. Its engine.lock follows the moved
                # folder, so probing it there catches every holder; such a folder goes back.
                if _sig_of(removing) != sig0 or _engine_open(removing, dd):
                    osport.rename(removing, profile_dir(name))
                    moved = False
                    raise ArchiveError("the project changed or was opened while it was being "
                                       "archived; nothing was removed", "changed")
        except Exception:
            if not moved:
                _unlink(_side_path(aid))
                _unlink(_file_path(aid))
            raise
        side["state"] = "archived"
        try:
            _write_json_atomic(_side_path(aid), side)
        except OSError as e:
            # cg265: the folder has moved aside and the archive is verified; only the mark is
            # missing (a full disk). That is not a failure: the next start finishes it (`recover`
            # rolls a pending sidecar whose moved folder is unchanged forward). Saying "failed"
            # while the project had gone from the list was untrue.
            _fault("after_mark_archived")
            return {"archived": name, "id": aid, "bytes_before": total, "bytes_after": bytes_after,
                    "warning": _unmarked_warning(e)}
        try:                                     # cg348: no card keeps the archived project's name in a link
            from . import cards as _cards
            _cards.drop_project(name)
        except Exception:  # noqa: BLE001
            pass
        _fault("after_mark_archived")
        warning = None
        try:
            _rmtree(removing)
        except OSError as e:
            warning = "the old folder could not be cleared away completely; it is finished at the next " \
                      "start"
        _fault("after_rmtree")
        return {"archived": name, "id": aid, "bytes_before": total, "bytes_after": bytes_after,
                "warning": warning}
    finally:
        bgworker.release_project(dd)
        if moved:
            S._reset_backend()            # as delete does: after the change on disk


# ── restore ─────────────────────────────────────────────────────────────────────────────────

def _free_bytes(path: str) -> int:
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize
    except OSError:
        return 1 << 62


def _safe_rel(rel: str) -> bool:
    n = rel.replace("\\", "/")
    return bool(n) and not n.startswith("/") and ".." not in n.split("/") and "\0" not in n


def _free_name(want: str) -> str:
    from .profile import profile_dir, TUTORIAL_PROFILES
    cand, n = want, 2
    while os.path.lexists(profile_dir(cand)) or cand in TUTORIAL_PROFILES:
        cand, n = f"{want}-{n}", n + 1
    return cand


def _clear_empty_leftover(name: str) -> None:
    """cg265: an EMPTY folder of the project's own name (a stale process once re-made it with
    `makedirs`) is not a project; it must not push a restore to `name-2`. Removed only when it is a
    real directory with nothing in it (`os.rmdir` itself refuses a non-empty one). Caller holds the
    creation lock."""
    from .profile import profile_dir, TUTORIAL_PROFILES
    if name in TUTORIAL_PROFILES:
        return
    p = profile_dir(name)
    try:
        if os.path.isdir(p) and not os.path.islink(p) and not os.listdir(p):
            os.rmdir(p)
    except OSError:
        pass


def start_restore(S, aid: str) -> Dict:
    _valid_id(aid)
    side = _read_sidecar(aid)
    if not side or side.get("state") != "archived" or not os.path.exists(_file_path(aid)):
        raise ArchiveError("that archive is not there", "not_found")
    from .profile import validate_new_profile_name, ProfileError
    try:
        validate_new_profile_name(_restore_name(str(side.get("name") or "")))   # cg290/cg296
    except ProfileError as e:
        raise ArchiveError(str(e), "bad_name")
    need = int(side.get("bytes_before") or 0)
    if _free_bytes(_ensure_dir()) < int(need * 1.02) + 64 * 1024 * 1024:
        raise ArchiveError(f"restoring needs about {need // (1024 * 1024):,} MB of free disk space",
                           "disk_full")
    return _start("restore", side["name"], aid, lambda: _run_restore(S, aid, side), need)


def _run_restore(S, aid: str, side: Dict) -> Dict:
    from .profile import _creation_lock, profile_dir
    adir = archive_dir()
    unpack = os.path.join(adir, aid + ".restoring")
    placed: Optional[str] = None
    if os.path.exists(unpack):
        _rmtree(unpack)
    prog = _Progress(int(side.get("bytes_before") or 0))
    _set(phase="unpacking")
    try:
        os.makedirs(unpack)
        try:
            zf = zipfile.ZipFile(_file_path(aid))
        except (zipfile.BadZipFile, OSError) as e:
            raise ArchiveError(f"the archive cannot be opened ({type(e).__name__}); it is left as "
                               "it is", "damaged")
        with zf:
            try:
                mraw = zf.read(MANIFEST_MEMBER)
            except (KeyError, zipfile.BadZipFile, zlib.error, OSError):
                raise ArchiveError("the archive has no readable manifest; it is left as it is",
                                   "damaged")
            if hashlib.sha256(mraw).hexdigest() != side.get("manifest_sha256"):
                raise ArchiveError("the archive's manifest is not the one recorded; it is left "
                                   "as it is", "damaged")
            m = json.loads(mraw)
            if m.get("format") != FORMAT or int(m.get("format_version", 0)) > FORMAT_VERSION:
                raise ArchiveError("this archive was made by a newer CanonGraph; update to "
                                   "restore it", "newer")
            for d in m["dirs"]:
                if not _safe_rel(d["path"]):
                    raise ArchiveError("the archive names a path outside the project", "damaged")
                os.makedirs(os.path.join(unpack, d["path"]), exist_ok=True)
            for f in m["files"]:
                if not _safe_rel(f["path"]):
                    raise ArchiveError("the archive names a path outside the project", "damaged")
                dst = os.path.join(unpack, f["path"])
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                h, n = hashlib.sha256(), 0
                try:
                    with zf.open(PREFIX + f["path"]) as r, open(dst, "wb") as out:
                        while True:
                            b = r.read(CHUNK)
                            if not b:
                                break
                            h.update(b)
                            n += len(b)
                            out.write(b)
                            prog.add(len(b))
                        out.flush()
                        os.fsync(out.fileno())
                except (KeyError, zipfile.BadZipFile, zlib.error) as e:
                    raise ArchiveError(f"{f['path']} cannot be read from the archive "
                                       f"({type(e).__name__}); it is left as it is", "damaged")
                if n != f["size"] or h.hexdigest() != f["sha256"]:
                    raise ArchiveError(f"{f['path']} does not match what was archived; the "
                                       "archive is left as it is", "damaged")
                os.chmod(dst, f["mode"] or 0o600)
                os.utime(dst, ns=(f["mtime_ns"], f["mtime_ns"]))
            for d in sorted(m["dirs"], key=lambda x: -len(x["path"])):
                os.chmod(os.path.join(unpack, d["path"]), d["mode"] or 0o700)
        if not os.path.exists(os.path.join(unpack, "topology.yaml")):
            raise ArchiveError("the archive holds no project (no topology); it is left as it is",
                               "damaged")
        os.chmod(unpack, 0o700)
        _fault("after_unpack")
        _set(phase="placing", cancellable=False)
        with _creation_lock(_home()):
            _clear_empty_leftover(_restore_name(side["name"]))
            from . import cards as _cards       # cg350: its own link lists go BEFORE it is placed, so
            _cards.strip_own_links(unpack)      # there is no moment it holds a link (fails closed)
            final = _free_name(_restore_name(side["name"]))
            target = profile_dir(final)
            osport.rename(unpack, target)           # a name that exists is never a target (checked above)
            placed = target
            try:                                 # cg348: a restored project starts with no links to others
                from . import cards as _cards
                _cards.drop_project(final, renamed_to=final, restored=True)
            except Exception:  # noqa: BLE001
                pass
        _fault("after_place")
        _set(phase="checking")
        _check_restored(placed, side)
        _fault("after_check")
        _unlink(_file_path(aid))                 # the archive goes ONLY now, file before sidecar
        _unlink(_side_path(aid))
        _fsync_dir(adir)
        return {"restored": side["name"], "as": final, "renamed": final != side["name"]}
    except BaseException as e:
        if isinstance(e, Exception):
            if placed and os.path.isdir(placed):
                try:
                    osport.rename(placed, unpack)    # take it back out: the archive is the only copy again
                except OSError:
                    pass
            if os.path.isdir(unpack):
                shutil.rmtree(unpack, ignore_errors=True)
        raise


def _check_restored(path: str, side: Dict) -> None:
    log = os.path.join(path, "log.sqlite")
    want = side.get("documents")
    if not os.path.exists(log) or want is None:
        return
    try:
        con = sqlite3.connect(f"file:{log}?mode=ro", uri=True, timeout=5.0)
        try:
            got = int(con.execute("SELECT COUNT(*) FROM document").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error as e:
        raise ArchiveError(f"the restored project's log does not read ({e}); the archive is "
                           "left as it is", "damaged")
    if got != want:
        raise ArchiveError(f"the restored project has {got} documents, not {want}; the archive "
                           "is left as it is", "damaged")


# ── the Archived list, delete, recover ──────────────────────────────────────────────────────

def list_archived() -> List[Dict]:
    d = archive_dir()
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json") or n.startswith("."):
            continue
        aid = n[:-5]
        if not _ID_RX.match(aid):
            continue
        s = _read_sidecar(aid)
        if not s or s.get("state") != "archived" or not os.path.exists(_file_path(aid)):
            continue
        out.append({k: s.get(k) for k in ("id", "name", "archived_at", "bytes_before",
                                          "bytes_after", "documents", "calls", "files")})
    out.sort(key=lambda r: r.get("archived_at") or "", reverse=True)
    return out


def archived_call_count() -> int:
    return sum(int(r.get("calls") or 0) for r in list_archived())


def delete_archive(aid: str) -> Dict:
    _valid_id(aid)
    with _STATE:
        if _JOB and _JOB.get("state") == "running" and _JOB.get("id") == aid:
            raise ArchiveError("that archive is in use by a running job", "job_running")
    # cg260: an archive whose job is not finished (state "pending": in this or ANOTHER process the
    # job may be about to remove the folder, or a crash left it for the start-up repair) is not
    # deleted, and nothing is deleted while any process runs a job or a repair (the job flock).
    if not _JOB_LOCK.acquire(blocking=False):
        raise ArchiveError("an archive or restore is running; wait for it", "job_running")
    try:
        if not _take_flock():
            raise ArchiveError("another CanonGraph is archiving or restoring; wait for it",
                               "job_running")
        try:
            side = _read_sidecar(aid)
            if not side or side.get("state") != "archived" or not os.path.exists(_file_path(aid)):
                raise ArchiveError("that archive is not there", "not_found")
            _unlink(_file_path(aid))
            _unlink(_side_path(aid))
            _fsync_dir(archive_dir())
        finally:
            _drop_flock()
    finally:
        _JOB_LOCK.release()
    return {"deleted": aid, "name": side.get("name")}


def recover() -> Dict:
    """Start-up repair (see the module docstring). Does nothing while a job holds the flock."""
    d = archive_dir()
    out = {"partials": 0, "unpacked": 0, "rolled_forward": 0, "rolled_back": 0, "abandoned": 0}
    if not os.path.isdir(d) or not _JOB_LOCK.acquire(blocking=False):
        return out
    try:
        if not _take_flock():
            return out
        try:
            _recover_locked(d, out)
        finally:
            _drop_flock()
    finally:
        _JOB_LOCK.release()
    return out


def _recover_locked(d: str, out: Dict) -> None:
    from .profile import profile_dir, _creation_lock
    for n in sorted(os.listdir(d)):
        p = os.path.join(d, n)
        if n.endswith(".partial"):
            _unlink(p)
            out["partials"] += 1
        elif n.endswith(".restoring") and os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
            out["unpacked"] += 1
    for n in sorted(os.listdir(d)):
        if not n.endswith(".json") or n.startswith(".") or not _ID_RX.match(n[:-5]):
            continue
        aid = n[:-5]
        side = _read_sidecar(aid)
        removing = os.path.join(d, aid + ".removing")
        if side is None:
            continue
        name = side["name"]
        if side.get("state") == "archived":
            if os.path.isdir(removing):
                shutil.rmtree(removing, ignore_errors=True)
                out["rolled_forward"] += 1
            if not os.path.exists(_file_path(aid)):
                _unlink(_side_path(aid))             # nothing to restore: drop the dead entry
            continue
        # state "pending": the archive was verified; the folder may or may not have moved
        if os.path.isdir(removing):
            try:
                same = _sig_of(removing) == side.get("tree_sig")
            except (OSError, ArchiveError):
                same = False
            with _creation_lock(_home()):
                free = not os.path.lexists(profile_dir(name))
                if same and os.path.exists(_file_path(aid)):
                    side["state"] = "archived"
                    _write_json_atomic(_side_path(aid), side)
                    shutil.rmtree(removing, ignore_errors=True)
                    out["rolled_forward"] += 1
                    continue
                dest = profile_dir(name) if free else profile_dir(_free_name(f"{name}-recovered"))
                osport.rename(removing, dest)
            _unlink(_file_path(aid))
            _unlink(_side_path(aid))
            out["rolled_back"] += 1
        elif os.path.isdir(profile_dir(name)):
            _unlink(_file_path(aid))                  # the folder never moved: it is complete
            _unlink(_side_path(aid))
            out["abandoned"] += 1
        elif os.path.exists(_file_path(aid)):
            side["state"] = "archived"                # folder gone, archive verified: keep it
            _write_json_atomic(_side_path(aid), side)
            out["rolled_forward"] += 1
        else:
            _unlink(_side_path(aid))


# ── REST ────────────────────────────────────────────────────────────────────────────────────

def routes():
    import asyncio
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def _S():
        from . import server as S
        return S

    def _wrap(e: ArchiveError):
        S = _S()
        code = 409 if e.reason in ("open_project", "import_running", "recording", "job_running",
                                   "in_use", "worker", "changed") else 400
        if e.reason == "not_found":
            code = 404
        return S._RestError(code, str(e), reason=e.reason)

    async def rest_list(request):
        """GET /v1/archive — the Archived group and the running job (read from sidecars only)."""
        S = _S()
        return JSONResponse({"archived": await asyncio.to_thread(list_archived),
                             "job": status() or None, "archived_calls": archived_call_count()})

    async def rest_archive(request):
        """POST /v1/archive `{name, confirm}` — without `confirm` it archives nothing and says what
        WOULD happen (name, size, documents: from the engine); with it the job starts."""
        S = _S()
        S._memory_admin_gate("archive a project")
        body = await S._rest_body(request)
        name = S._require_str(body, "name")
        try:
            if body.get("confirm") is not True:
                return JSONResponse(await asyncio.to_thread(preview, S, name))
            return JSONResponse(await asyncio.to_thread(start_archive, S, name))
        except ArchiveError as e:
            raise _wrap(e)

    async def rest_restore(request):
        S = _S()
        S._memory_admin_gate("restore a project")
        body = await S._rest_body(request)
        try:
            return JSONResponse(await asyncio.to_thread(start_restore, S, S._require_str(body, "id")))
        except ArchiveError as e:
            raise _wrap(e)

    async def rest_delete(request):
        """POST /v1/archive/delete `{id, confirm}` — erase an archive for good (two steps)."""
        S = _S()
        S._memory_admin_gate("delete an archive")
        body = await S._rest_body(request)
        aid = S._require_str(body, "id")
        try:
            _valid_id(aid)
            side = _read_sidecar(aid)
            if not side:
                raise ArchiveError("that archive is not there", "not_found")
            if body.get("confirm") is not True:
                return JSONResponse({"would_delete": aid, "name": side.get("name"),
                                     "confirm_required": True})
            return JSONResponse(await asyncio.to_thread(delete_archive, aid))
        except ArchiveError as e:
            raise _wrap(e)

    async def rest_cancel(request):
        S = _S()
        S._memory_admin_gate("cancel an archive")
        return JSONResponse(cancel())

    return [
        Route("/v1/archive", rest_list, methods=["GET"]),
        Route("/v1/archive", rest_archive, methods=["POST"]),
        Route("/v1/archive/restore", rest_restore, methods=["POST"]),
        Route("/v1/archive/delete", rest_delete, methods=["POST"]),
        Route("/v1/archive/cancel", rest_cancel, methods=["POST"]),
    ]
