"""Where a document came from ON THIS MACHINE — the watched-folder bookkeeping (2.1 Track B).

The desktop shell watches folders and feeds files through the ordinary `ingest_file` route. This
module is the engine's half of that: it remembers, per memory, which file path a document was
last seen at, whether that file is still there, and it answers the watcher's one question —
"which document is this file?" — so that a MOVE is a move and not a delete plus a stranger.

WHY NOT THE EVENT LOG. A path is a fact about one laptop's disk, not about the world the memory
describes: the log replicates between machines (team sync) and a `/Users/alex/…` path is
meaningless — and a privacy leak — on anyone else's. It is also purely operational: nothing in
the graph, search, or a citation depends on it. So it lives in a machine-local SQLite file beside
the memory (`<data_dir>/document_sources.sqlite`), exactly like `extraction_jobs.sqlite`, and
losing it costs the "watched from …" badge, never a fact.

ARCHIVE, DON'T FORGET. A watched file that disappears is recorded as `state = "missing"`. The
document, its versions and every fact extracted from it are UNTOUCHED — a user cleaning out
Downloads must not lose a year of memory. Forgetting stays the explicit, separate verb it always
was (`/v1/documents/{doc_id}/forget`).

Routes (thin; mounted by `server.build_rest_app`):
    GET  /api/v1/sources            ?profile=                       read
    GET  /api/v1/sources/resolve    ?sha256=&path=&rel=&was_root=&root=&watch_id=&profile=  read
    POST /api/v1/sources/record     {doc_id, path, state, …}        WRITE (read-only + role gated)
    GET  /api/v1/sources/formats                                    read
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time
import unicodedata
from typing import Dict, List, Optional

STATES = ("present", "missing")


class SourceElsewhere(Exception):
    """A re-link found the document's source row somewhere it did not expect (or no row)."""


_LOCK = threading.Lock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS document_source (
    doc_id      TEXT PRIMARY KEY,
    path        TEXT NOT NULL,
    root        TEXT,
    state       TEXT NOT NULL CHECK (state IN ('present', 'missing')),
    sha256      TEXT,
    watch_id    TEXT,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS document_source_path ON document_source(path);
"""


def _db_path(data_dir: str) -> str:
    return os.path.join(data_dir, "document_sources.sqlite")


def _slashes(p: str) -> str:
    """`p` with forward slashes: Windows writes `b\\x.md`, and document names must be the same everywhere."""
    return p.replace("\\", "/") if os.sep == "\\" else p


def _connect(data_dir: str) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(data_dir), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _data_dir(S) -> str:
    d = S._resolved().data_dir
    if not d:
        raise ValueError("this memory has no local data directory, so it cannot track sources")
    return d


def _row(r: sqlite3.Row) -> Dict:
    return {k: r[k] for k in r.keys()}


def _latest_versions(S) -> Dict[str, Dict]:
    """doc_id -> its CURRENT version row (versions come oldest-first, so the last one wins)."""
    latest: Dict[str, Dict] = {}
    for v in S._store().document_versions_all():
        latest[v["doc_id"]] = v
    return latest


# ── verbs (called under a profile binding by the routes, or directly by tests) ────────────────


def list_sources(S, doc_id: Optional[str] = None) -> Dict[str, Dict]:
    with _LOCK, _connect(_data_dir(S)) as conn:
        if doc_id:
            rows = conn.execute("SELECT * FROM document_source WHERE doc_id=?", (doc_id,))
        else:
            rows = conn.execute("SELECT * FROM document_source ORDER BY doc_id")
        return {r["doc_id"]: _row(r) for r in rows}


def resolve(S, sha256: str, path: str, rel: Optional[str] = None,
            was_root: Optional[List[str]] = None, root: Optional[str] = None,
            watch_id: Optional[str] = None) -> Dict:
    """Which document should the file at `path` (content `sha256`) be ingested as?

    In order:
      1. `same_path`    — this path already feeds a document: an edit is a new version of it.
                          (Before 2: `moved` by `was` — see below.)
      2. `moved`        — a document whose current bytes ARE these bytes, and whose recorded
                          source is missing (or gone from disk): the file moved or was renamed.
      3. `same_content` — the bytes are already a document dropped by hand (no recorded source):
                          adopt it rather than making a twin.
      4. `duplicate`    — the bytes are a document whose source file still exists elsewhere: a
                          copy. The same document; the watcher must NOT move its recorded path.
      5. `new`          — the file's name, unless a DIFFERENT live file already owns that name
                          (`a/README.md` vs `b/README.md`), in which case its path relative to the
                          watched folder (`name_taken`) — never silently a new version of a
                          stranger.
    `was_root` (ABSOLUTE folders, newest first), with `rel` and `root`/`watch_id`: the folders the
    watch used to be in before it was reconnected somewhere else. If a live document is recorded at
    `<was_root>/<rel>` (by this watch, or by none), and nothing is on disk there any more, this
    file IS that document (`moved`) whatever its bytes now are, so a file edited while its folder
    was disconnected comes back as a new version of ITS document, never as a new document or a
    version of a same-named stranger. A relative `was_root` is ignored; no `rel`, no lookup.
    A recorded file under a `was_root` still counts as LIVE (so it keeps its name) when the same
    relative path exists under `root` and is not this file: after a reconnect every recorded path
    is still under the old folder, which no longer exists, so "is it on disk" alone would let any
    new or edited file take over a name that belongs to a file not yet re-recorded.
    A read: nothing is written. The engine's own content dedupe still decides whether the ingest
    that follows is a no-op."""
    from .vault.ids import asset_id as _asset_id_for
    aid = _asset_id_for(sha256)
    latest = _latest_versions(S)
    with _LOCK, _connect(_data_dir(S)) as conn:
        rows = {r["doc_id"]: _row(r) for r in conn.execute("SELECT * FROM document_source")}
    by_path = [r for r in rows.values() if r["path"] == path and r["doc_id"] in latest]
    if by_path:
        return {"doc_id": by_path[0]["doc_id"], "why": "same_path"}

    olds = [_slashes(w).rstrip("/") for w in (was_root or []) if w and os.path.isabs(w) and w.rstrip("/")]
    rel_c = _slashes((rel or "").strip()).lstrip("/")
    here = _slashes(path)
    if olds and rel_c:
        for w in olds:
            was = w + "/" + rel_c
            if was == here or os.path.lexists(was):
                continue
            hit = [r for r in rows.values()
                   if _slashes(r["path"]) == was and r["doc_id"] in latest
                   and r.get("watch_id") in (None, watch_id)]
            if hit:
                return {"doc_id": hit[0]["doc_id"], "why": "moved", "previous_path": hit[0]["path"]}

    def _live(row_path: str) -> bool:
        """Is the file recorded at `row_path` still around (here, or at its place under `root`)?"""
        if os.path.exists(row_path):
            return True
        if not (olds and root and os.path.isabs(root)):
            return False
        for w in olds:
            if _slashes(row_path).startswith(w + "/"):
                moved_to = _slashes(root).rstrip("/") + "/" + row_path[len(w) + 1:]
                return _slashes(moved_to) != here and os.path.lexists(moved_to)
        return False

    same_bytes = sorted(d for d, v in latest.items() if v.get("asset_id") == aid)
    for d in same_bytes:
        src = rows.get(d)
        if src and (src["state"] == "missing" or not os.path.exists(src["path"])) \
                and not _live(src["path"]):
            return {"doc_id": d, "why": "moved", "previous_path": src["path"]}
    for d in same_bytes:
        if d not in rows:
            return {"doc_id": d, "why": "same_content"}
    if same_bytes:
        d = same_bytes[0]
        return {"doc_id": d, "why": "duplicate", "source_path": rows[d]["path"]}

    name = os.path.basename(path)
    owner = rows.get(name)
    if name in latest and owner and owner["path"] != path and _live(owner["path"]):
        alt = rel_c or path
        if alt in latest and (rows.get(alt) or {}).get("path") not in (None, path):
            alt = path
        return {"doc_id": alt, "why": "name_taken", "taken_by": owner["path"]}
    return {"doc_id": name, "why": "new"}


def record(S, doc_id: str, path: str, state: str, root: Optional[str] = None,
           sha256: Optional[str] = None, watch_id: Optional[str] = None,
           expect_paths: Optional[List[str]] = None) -> Dict:
    """Remember where `doc_id` was last seen, and whether it is still there. Never touches the
    document itself — `missing` is a badge, not a deletion.

    `expect_paths` (a re-link after a reconnect): only move the row when it is at `path` already
    or at one of these; otherwise change nothing and raise SourceElsewhere. No row at all is
    also refused — a re-link has nothing to re-link."""
    # Gated where it RUNS, not only at the route (the codebase's recurring defect class).
    refusal = S._data_write_refusal("record_source")
    if refusal is not None:
        raise PermissionError(refusal["error"])
    if state not in STATES:
        raise ValueError(f"state must be one of {', '.join(STATES)}")
    if not os.path.isabs(path):
        raise ValueError("path must be absolute")
    if not S._store().document_versions(doc_id):
        raise KeyError(doc_id)
    now = time.time()
    with _LOCK, _connect(_data_dir(S)) as conn:
        prev = conn.execute("SELECT * FROM document_source WHERE doc_id=?", (doc_id,)).fetchone()
        if expect_paths is not None:
            if prev is None or (prev["path"] != path and prev["path"] not in expect_paths):
                raise SourceElsewhere(doc_id)
        conn.execute(
            "INSERT INTO document_source(doc_id, path, root, state, sha256, watch_id, updated_at) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET path=excluded.path, "
            "root=COALESCE(excluded.root, document_source.root), state=excluded.state, "
            "sha256=COALESCE(excluded.sha256, document_source.sha256), "
            "watch_id=COALESCE(excluded.watch_id, document_source.watch_id), "
            "updated_at=excluded.updated_at",
            (doc_id, path, root, state, sha256, watch_id, now))
        row = conn.execute("SELECT * FROM document_source WHERE doc_id=?", (doc_id,)).fetchone()
    out = _row(row)
    if prev is not None and prev["path"] != path:
        out["previous_path"] = prev["path"]
    return out


def formats() -> Dict:
    from .extract import supported_extensions
    from .extract import ocr
    exts = set(supported_extensions())
    # cg52: recordings are readable only once the person turned call transcription on and the
    # models are installed — until then a watched folder must not queue hours of audio, and a drop
    # of an .m4a gets the "turn it on in Settings" answer instead of a silent skip
    audio_on = False
    try:
        from .calls import audio as _audio, sttmodels as _stt
        audio_on = bool(_stt.settings()["enabled"]) and _stt.is_installed()
        if audio_on:
            exts |= {e for e in _audio.AUDIO_EXTS}
    except Exception:  # noqa: BLE001
        audio_on = False
    return {"extensions": sorted(exts), "ocr": ocr.status(), "audio": audio_on}


# ── REST (thin) ──────────────────────────────────────────────────────────────────────────────


def _profile_arg(value) -> Optional[str]:
    from .server import _RestError
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise _RestError(400, "'profile' must be a string")
    return value


def _bound(S, profile, fn):
    """Run `fn()` against `profile` (None = the active memory), mapping an unknown memory to a
    404 the watcher can act on (it pauses that watch) instead of a scrubbed 500."""
    from .profile import ProfileError
    try:
        with S._bind_profile(profile):
            return fn()
    except ProfileError as e:
        raise S._RestError(404, str(e), reason="unknown_memory")


async def rest_list(request):
    from starlette.responses import JSONResponse
    from . import server as S
    q = request.query_params
    profile = _profile_arg(q.get("profile"))
    doc_id = q.get("doc_id") or None
    out = await asyncio.to_thread(_bound, S, profile, lambda: list_sources(S, doc_id))
    return JSONResponse({"sources": out})


async def rest_resolve(request):
    from starlette.responses import JSONResponse
    from . import server as S
    q = request.query_params
    sha = (q.get("sha256") or "").lower()
    path = q.get("path") or ""
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise S._RestError(400, "'sha256' must be a 64-character hex digest")
    if not path or not os.path.isabs(path):
        raise S._RestError(400, "'path' (absolute) is required")
    profile = _profile_arg(q.get("profile"))
    out = await asyncio.to_thread(_bound, S, profile,
                                  lambda: resolve(S, sha, path, q.get("rel") or None,
                                                 q.getlist("was_root"), q.get("root") or None,
                                                 q.get("watch_id") or None))
    return JSONResponse(out)


async def rest_record(request):
    from starlette.responses import JSONResponse
    from . import server as S
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    doc_id = S._require_str(body, "doc_id")
    path = S._require_str(body, "path")
    state = S._require_str(body, "state")
    opt = {}
    for k in ("root", "sha256", "watch_id"):
        v = body.get(k)
        if v is not None and not isinstance(v, str):
            raise S._RestError(400, f"'{k}' must be a string")
        opt[k] = v
    ep = body.get("expect_paths")
    if ep is not None:
        if (not isinstance(ep, list) or any(not isinstance(p, str) or not os.path.isabs(p) for p in ep)):
            raise S._RestError(400, "'expect_paths' must be a list of absolute paths")
        opt["expect_paths"] = ep
    profile = _profile_arg(body.get("profile"))
    try:
        out = await asyncio.to_thread(_bound, S, profile,
                                      lambda: record(S, doc_id, path, state, **opt))
    except KeyError:
        raise S._RestError(404, "no such document", reason="unknown_document")
    except SourceElsewhere:
        raise S._RestError(409, "the document's source is somewhere else", reason="source_elsewhere")
    except PermissionError as e:
        raise S._RestError(403, str(e))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_formats(request):
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(formats))


def routes() -> List:
    from starlette.routing import Route
    return [
        Route("/v1/sources", rest_list, methods=["GET"]),
        Route("/v1/sources/resolve", rest_resolve, methods=["GET"]),
        Route("/v1/sources/record", rest_record, methods=["POST"]),
        Route("/v1/sources/formats", rest_formats, methods=["GET"]),
    ]


class SourcesUnreadable(Exception):
    """s4: a project's recorded sources could not be read (busy, damaged). Callers that guard something
    refuse, they do not carry on as if the project had none. Carries nothing about the project."""


def same_path_key(p: str) -> str:
    """One spelling of a path for comparing: the disk folds Unicode form and letter case, Python does not."""
    return unicodedata.normalize("NFC", p).casefold()


_PATH_SETS: Dict[str, tuple] = {}          # db path -> (signature, set of same_path_key(realpath))
_PATH_SETS_LOCK = threading.Lock()


def _signature(db: str) -> tuple:
    sig = []
    for suffix in ("", "-wal", "-journal"):
        try:
            st = os.stat(db + suffix)
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


def _load_paths(db: str) -> List[str]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
    try:
        # a `missing` row is a file that is gone: a new file at that path is not that project's document
        return [r[0] for r in conn.execute("SELECT path FROM document_source WHERE state = 'present'")]
    finally:
        conn.close()                       # closed before any path is resolved: no lock held meanwhile


def _is_busy(exc: Exception) -> bool:
    msg = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in msg or "busy" in msg)


_WARNED: set = set()


def _warn_unreadable_once(db: str, exc: Exception) -> None:
    with _PATH_SETS_LOCK:
        if db in _WARNED:
            return
        _WARNED.add(db)
    import logging
    logging.getLogger(__name__).warning(
        "a project's recorded sources could not be read (%s); its files are not checked", type(exc).__name__)


def is_recorded_source(data_dir: str, resolved_path: str, tries: int = 3) -> bool:
    """s4 M1: is this exact (already resolved) file a recorded document source of that project?
    The project's normalised paths are cached under its sources file's change signature, so a call
    normalises ONE incoming path and looks it up. No file: False. Busy after a short retry: raises
    SourcesUnreadable (the caller refuses). Damaged or without its table: False, with one warning."""
    db = _db_path(data_dir)
    if not os.path.exists(db):
        return False
    key = same_path_key(resolved_path)
    last: Optional[Exception] = None
    for attempt in range(max(1, tries)):
        sig = _signature(db)
        with _PATH_SETS_LOCK:
            hit = _PATH_SETS.get(db)
        if hit and hit[0] == sig:
            return key in hit[1]
        try:
            raw = _load_paths(db)
        except (sqlite3.Error, OSError) as exc:
            if not _is_busy(exc):
                # damaged, half-written or without its table: nothing can be read from it now or on a
                # retry, and refusing would block every AI-app import in every other project until
                # that project is next opened. Treated as "no recorded sources"; said once in the log.
                _warn_unreadable_once(db, exc)
                return False
            last = exc
            time.sleep(0.05 * (attempt + 1))
            continue
        paths = {same_path_key(os.path.realpath(p)) for p in raw if isinstance(p, str) and os.path.isabs(p)}
        with _PATH_SETS_LOCK:
            _PATH_SETS[db] = (sig, paths)
        return key in paths
    raise SourcesUnreadable(type(last).__name__ if last else "unreadable")


def in_known_folder(data_dir: str, resolved_path: str) -> bool:
    """Is this (already resolved) path inside a folder the project at `data_dir` already imports
    from or watches: under a recorded watch root, or in the very folder of a file it recorded as a
    source (not below it, and never the home folder, Desktop, Documents or Downloads: one file
    taken from there says nothing about the rest)? A busy or damaged file list answers False (the caller asks the
    person)."""
    db = _db_path(data_dir)
    if not os.path.exists(db):
        return False
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            rows = conn.execute("SELECT path, root FROM document_source "
                                "WHERE state = 'present'").fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return False
    want = same_path_key(resolved_path)
    home = os.path.expanduser("~")
    broad = {same_path_key(os.path.realpath(os.path.join(home, d)))
             for d in ("", "Desktop", "Documents", "Downloads")} | {os.sep}
    for path, root in rows:
        if isinstance(root, str) and os.path.isabs(root):
            b = same_path_key(os.path.realpath(root))
            if want == b or want.startswith(b.rstrip(os.sep) + os.sep):
                return True
        if isinstance(path, str) and os.path.isabs(path):
            b = same_path_key(os.path.realpath(os.path.dirname(path)))
            if b not in broad and os.path.dirname(want) == b:
                return True
    return False
