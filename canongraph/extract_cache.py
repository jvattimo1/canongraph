"""cg31 — the extraction model's answers, remembered by content.

WHY. A real diligence folder holds the same text many times: "- Copy" files, v1/v2/final versions,
the same boilerplate in every contract, the same slide in three decks. The bundled model (GLiNER2)
is a PURE FUNCTION of (model, schema, threshold, text): the same chunk text asked the same question
gets the same spans. Running it again is ~1 s of CPU per chunk for an answer we already have.

WHAT IS CACHED: the model's RAW output for one text (`spotter._raw`): spans with offsets RELATIVE
TO THAT TEXT, confidences, structures. Nothing document-specific — no doc id, no chunk id, no
document offsets. Everything document-specific is added afterwards by the unchanged code
(`spotter.to_proposals` shifts by the NEW chunk's `char_start` and cites the NEW chunk and
document), so a reused answer cites the document being extracted, never the one it was first
computed for.

THE KEY: sha256 over the model identity, the schema's full content (types, descriptions,
thresholds, relation names, structure fields — `schema_signature`), the threshold the pass ran at,
and the exact text. A topology change, a different checkpoint, a different bar: a different key.
Nothing is ever invalidated, only missed.

WHERE: `extract_cache.sqlite` beside `extraction_jobs.sqlite` in the memory's data dir —
machine-local, disposable (delete it and the next pass recomputes), never in the event log, so
replay and sync never see it. Bounded: at most `CG_EXTRACT_CACHE_MAX` rows (default 200,000,
~1-2 KB each), least recently used dropped first.

PRIVACY: the answers hold document words (an entity's name, a role). So every privacy compaction
— redact, purge, prune commit, from the server or the CLI — WIPES the whole cache
(`server._scrub_graph` -> `wipe`), with `secure_delete` and a truncated WAL like the other derived
stores; the next extraction simply recomputes. It never leaves the machine: not in an export
(`portable._DERIVED`), not in the log, not in sync.

SWITCH: `CG_EXTRACT_CACHE=off` (default on).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

_log = logging.getLogger(__name__)

FILE = "extract_cache.sqlite"
_DEFAULT_MAX = 200_000


def enabled() -> bool:
    return (os.getenv("CG_EXTRACT_CACHE") or "on").strip().lower() not in (
        "0", "off", "false", "no")


def max_rows() -> int:
    try:
        return max(1000, int(os.getenv("CG_EXTRACT_CACHE_MAX") or _DEFAULT_MAX))
    except ValueError:
        return _DEFAULT_MAX


def schema_signature(schema) -> str:
    """A stable digest of everything about a gliner2/gliner_onnx Schema that reaches the model or
    the decoding: the built schema dict (types, descriptions, relations, structure fields) and
    the per-type/field/relation metadata (dtypes, thresholds, orders). Memoized on the object —
    a Schema is built once per document pass and not mutated after `build()`."""
    sig = getattr(schema, "__dict__", {}).get("_cg31_sig")
    if isinstance(sig, str):
        return sig
    built = schema.build() if callable(getattr(schema, "build", None)) else schema
    parts = {"schema": built}
    for attr in ("_entity_metadata", "_relation_metadata", "_field_metadata", "_field_orders",
                 "_entity_order", "_relation_order"):
        parts[attr] = getattr(schema, "__dict__", {}).get(attr)
    sig = hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
                         ).hexdigest()
    try:
        schema._cg31_sig = sig
    except Exception:  # noqa: BLE001 — an object that refuses attributes just isn't memoized
        pass
    return sig


def model_identity() -> str:
    """Which model produced an answer: the checkpoint name and the runtime that ran it."""
    from . import spotter
    st = spotter.status()
    backend = st.get('backend')
    if backend == "onnx":
        # cg36: the structure fields' prompt order changed (sorted, not a set's hash order) — an
        # answer computed under the old order must miss, never be reused
        from .gliner_onnx import FIELD_ORDER
        return f"{spotter.MODEL_NAME}|{backend}|fields:{FIELD_ORDER}"
    return f"{spotter.MODEL_NAME}|{backend}"


def key(model_id: str, schema_sig: str, threshold: float, text: str) -> str:
    h = hashlib.sha256()
    for part in (model_id, schema_sig, repr(float(threshold)), text):
        b = part.encode("utf-8")
        h.update(len(b).to_bytes(8, "big"))
        h.update(b)
    return h.hexdigest()


class Cache:
    """One memory's cache file. Thread-safe (one connection, one lock); every failure degrades to
    a miss (get) or a no-op (put) — a cache is never the reason extraction fails."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA secure_delete=ON")
        self._conn.execute("CREATE TABLE IF NOT EXISTS raw (k TEXT PRIMARY KEY, v TEXT NOT NULL,"
                           " used REAL NOT NULL)")
        # the wipe generation: lives in the file, so a wipe in one process is seen by a writer in
        # another (the API process redacts; the extract worker writes)
        self._conn.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL)")
        self._conn.commit()
        self.hits = 0
        self.misses = 0
        self._puts = 0

    def get_many(self, keys: List[str]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if not keys:
            return out
        try:
            with self._lock:
                for i in range(0, len(keys), 500):
                    part = keys[i:i + 500]
                    q = ",".join("?" * len(part))
                    for k, v in self._conn.execute(f"SELECT k, v FROM raw WHERE k IN ({q})", part):
                        out[k] = json.loads(v)
                if out:
                    now = time.time()
                    self._conn.executemany("UPDATE raw SET used=? WHERE k=?",
                                           [(now, k) for k in out])
                    self._conn.commit()
        except Exception:  # noqa: BLE001
            _log.debug("extract cache read failed", exc_info=True)
            return {}
        self.hits += len(out)
        self.misses += len(keys) - len(out)
        return out

    def _generation_locked(self) -> int:
        row = self._conn.execute("SELECT v FROM meta WHERE k='gen'").fetchone()
        return int(row[0]) if row else 0

    def generation(self) -> int:
        """How many times this cache file was wiped. A reader pins it when a document's pass
        starts (`pinned`); a write under an older generation is dropped."""
        try:
            with self._lock:
                return self._generation_locked()
        except Exception:  # noqa: BLE001
            return -1

    def pinned(self) -> "Pinned":
        """This cache as one document pass sees it: its answers are written only while no wipe (a
        redaction, a purge) has happened since the pass began. Without it a pass that was reading
        when a document was redacted put that document's words back after the wipe."""
        return Pinned(self, self.generation())

    def put_many(self, items: Dict[str, Any], gen: Optional[int] = None) -> None:
        if not items:
            return
        try:
            now = time.time()
            rows = [(k, json.dumps(v, separators=(",", ":")), now) for k, v in items.items()
                    if v is not None]
            with self._lock:
                # the generation check and the insert are one write transaction, so a wipe in
                # another process is either wholly before (the check fails) or wholly after (it
                # deletes these rows too)
                from . import writegate
                writegate.check()        # cg290
                self._conn.execute("BEGIN IMMEDIATE")
                if gen is not None and self._generation_locked() != gen:
                    self._conn.rollback()
                    return
                self._conn.executemany("INSERT OR REPLACE INTO raw (k, v, used) VALUES (?,?,?)",
                                       rows)
                self._conn.commit()
                self._puts += len(rows)
                if self._puts >= 1000:
                    self._puts = 0
                    self._prune_locked()
        except Exception:  # noqa: BLE001
            _log.debug("extract cache write failed", exc_info=True)

    def _prune_locked(self) -> None:
        cap = max_rows()
        n = self._conn.execute("SELECT COUNT(*) FROM raw").fetchone()[0]
        if n > cap:
            self._conn.execute("DELETE FROM raw WHERE k IN (SELECT k FROM raw ORDER BY used "
                               "LIMIT ?)", (n - cap,))
            self._conn.commit()

    def wipe(self) -> None:
        """Forget every answer and scrub the freed pages and the WAL (see PRIVACY above)."""
        from . import writegate
        writegate.check()                # cg290
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute("DELETE FROM raw")
            self._conn.execute("INSERT INTO meta (k, v) VALUES ('gen', 1) "
                               "ON CONFLICT(k) DO UPDATE SET v = v + 1")
            self._conn.commit()
            self._conn.execute("VACUUM")
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass


class Pinned:
    """A `Cache` bound to the wipe generation it was opened at (see `Cache.pinned`)."""

    def __init__(self, cache: Cache, gen: int):
        self._cache = cache
        self.gen = gen

    def get_many(self, keys: List[str]) -> Dict[str, Any]:
        return self._cache.get_many(keys)

    def put_many(self, items: Dict[str, Any]) -> None:
        self._cache.put_many(items, gen=self.gen)

    def __getattr__(self, name: str) -> Any:        # hits, misses, path ...
        return getattr(self._cache, name)


_CACHES: Dict[str, Cache] = {}
_CLOCK = threading.Lock()


def for_data_dir(data_dir: Optional[str]) -> Optional[Cache]:
    """The cache of the memory at `data_dir`, or None (off, no data dir, or unopenable)."""
    if not enabled() or not data_dir or not os.path.isdir(data_dir):
        return None
    path = os.path.join(os.path.realpath(data_dir), FILE)
    with _CLOCK:
        c = _CACHES.get(path)
        if c is None:
            try:
                c = _CACHES[path] = Cache(path)
            except Exception:  # noqa: BLE001
                _log.warning("extract cache unavailable at %s", path, exc_info=True)
                return None
        return c


def wipe(data_dir: Optional[str]) -> bool:
    """Wipe the cache file of the memory at `data_dir`, if there is one — whether or not the cache
    is switched on now (it may have been on when the answers were written). Never raises."""
    if not data_dir:
        return False
    path = os.path.join(os.path.realpath(data_dir), FILE)
    if not os.path.exists(path):
        return False
    try:
        with _CLOCK:
            c = _CACHES.get(path)
        if c is None:
            c = Cache(path)
            try:
                c.wipe()
            finally:
                c.close()
        else:
            c.wipe()
        return True
    except Exception:  # noqa: BLE001 — a scrub is best-effort hardening, like its siblings
        _log.warning("extract cache wipe failed at %s", path, exc_info=True)
        return False


def for_store(store) -> Optional[Cache]:
    """The cache of the memory a log store belongs to (its `log.sqlite`'s directory), or None."""
    path = getattr(store, "db_path", None)
    if not path or not isinstance(path, str) or path == ":memory:":
        return None
    return for_data_dir(os.path.dirname(os.path.abspath(path)))


def _reset_for_tests() -> None:
    with _CLOCK:
        for c in _CACHES.values():
            c.close()
        _CACHES.clear()
