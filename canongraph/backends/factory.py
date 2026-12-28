import os
from typing import Optional, Tuple
from ..topology import Topology
from .interfaces import LogStore, GraphStore


def _secure_file(path: str) -> None:
    """chmod a single data file to owner-only (0o600) if it exists. Best-effort/POSIX."""
    from ..profile import _chmod
    if os.path.exists(path):
        _chmod(path, 0o600)


def _secure_tree(path: str, chmod) -> None:
    """Lock down a store path that may be a plain file OR a directory tree (Kùzu): dirs → 0o700,
    files → 0o600. No-op if the path doesn't exist. Best-effort/POSIX."""
    if not os.path.exists(path):
        return
    if os.path.isfile(path):
        chmod(path, 0o600)
        return
    chmod(path, 0o700)
    for root, dirs, files in os.walk(path):
        for d in dirs:
            chmod(os.path.join(root, d), 0o700)
        for f in files:
            chmod(os.path.join(root, f), 0o600)

_NOTED_KUZU: set = set()


def _note_unused_kuzu(data_dir: str) -> None:
    """A memory created before Phase 1 still has `graph.kuzu` beside its log. It is no longer
    opened or written; the projections it held are rebuilt from the event log on first open (see
    server._catch_up_projection). It is deliberately LEFT ON DISK — it is the user's file, and
    deleting data is never a side effect of an upgrade — and this says so once per process."""
    path = os.path.join(data_dir, "graph.kuzu")
    if os.path.exists(path) and path not in _NOTED_KUZU:
        _NOTED_KUZU.add(path)
        import logging
        logging.getLogger("canongraph").info(
            "%s is no longer used (the embedded graph is served from log.sqlite); it has been "
            "left untouched and can be deleted once you are satisfied", path)


def make_backend(topology: Topology, backend: Optional[str] = None,
                 data_dir: Optional[str] = None,
                 topology_path: Optional[str] = None) -> Tuple[LogStore, GraphStore]:
    """Open a memory's (log, graph) pair. `topology_path` (the profile's topology.yaml) lets the
    embedded open keep that file in sync as a CACHE of the log's schema (schema_log.sync_on_open);
    without it the log still wins, the file is just not rewritten."""
    from .. import writegate
    writegate.check()                    # cg290: a worker never reopens a project inside the delete window
    backend = backend or os.getenv("CG_BACKEND", "embedded")
    if backend == "server":
        raise ValueError("the server backend was removed; CanonGraph runs on the embedded SQLite store")
    if backend == "embedded":
        from .sqlite_log_store import SqliteLogStore
        from .sqlite_graph_store import SqliteGraphStore, vec_store_path
        from ..profile import _secure_dir
        data_dir = os.path.expanduser(
            data_dir or os.getenv("CG_DATA_DIR", "~/.canongraph/default"))
        # Data-at-rest hardening: keep the data dir owner-only (0o700).
        _secure_dir(data_dir)
        log = SqliteLogStore(os.path.join(data_dir, "log.sqlite"), **topology.store_kwargs())
        log.init_schema()
        # Phase 4 — the living schema. The log's schema events are the truth; topology.yaml is a
        # cache of their fold. First open of a pre-Phase-4 memory moves its schema INTO the log
        # (one `topology_set`); a stale cache is rewritten; a hand edit is adopted as a
        # `topology_set`. The store is then bound to the EFFECTIVE topology.
        from ..schema_log import sync_on_open
        effective = sync_on_open(log, topology, topology_path)
        if effective is not topology:
            log.bind_topology(effective)
            topology = effective
        # ONE FILE OF TRUTH (Phase 1). The graph is served from the log store's own relational
        # projection; only chunk vectors live beside it (chunk_vec.sqlite). No graph engine is
        # opened — so nothing here can crash on a damaged file, and no second copy can drift.
        graph = SqliteGraphStore(topology, log, vec_store_path(data_dir))
        _note_unused_kuzu(data_dir)
        # Lock down the on-disk stores to owner-only (0o600) so a co-user can't read the private
        # memory. The chunk vector store holds chunk TEXT and its embeddings, so it needs the same
        # owner-only treatment as the log.
        for _f in ("log.sqlite", "log.sqlite-wal", "log.sqlite-shm",
                   "chunk_vec.sqlite", "chunk_vec.sqlite-wal", "chunk_vec.sqlite-shm"):
            _secure_file(os.path.join(data_dir, _f))
        return log, graph
    raise ValueError(f"unknown CG_BACKEND {backend!r} (expected 'embedded')")
