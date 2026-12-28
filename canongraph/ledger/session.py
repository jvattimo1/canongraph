"""Delivering the ledger: the session id, the "since the last session" anchor, lessons shared from
other memories, and the session-start payload.

THE SESSION. One server process is one session (Claude Code starts the stdio server per session):
`session_id()` is `CG_SESSION_ID` when the client sets one, else the process's start time
(s20261024-101500). It is what a "user said in session S" citation names.

THE ANCHOR. `<memory>/ledger-session.json` records the log head when the previous session started.
The first ledger read of a process takes that as "the last session" and records its own start, so
"what changed since the last session" is the change set after the previous session began. A start
recorded under two minutes earlier (whatever was appended since), or under the same CG_SESSION_ID,
is the same session (the SessionStart hook and the session's server start together, in either
order) and is reused, not overwritten. Under CG_READ_ONLY=1 nothing is recorded. A private,
machine-local file — not an event (a session starting is not a fact about the memory).

SHARED LESSONS (opt-in, both sides). A memory whose ledger setting `share_lessons` is on shows the
lessons of every OTHER memory that also has it on, read-only and labelled with their memory, read
straight from those memories' logs (SQLite, read-only connection). Off by default; never written into
this memory; a redaction there takes effect here at once.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from . import fold as F

_SESSION: Optional[str] = None
_ANCHORS: Dict[str, Optional[int]] = {}
_LOCK = threading.Lock()
SAME_SESSION_S = 120


def session_id() -> str:
    global _SESSION
    if _SESSION is None:
        env = os.getenv("CG_SESSION_ID", "").strip()
        _SESSION = env[:60] if env else "s" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return _SESSION


def _state_path(root: str) -> str:
    return os.path.join(root, "ledger-session.json")


def anchor(root: Optional[str], head_now: int) -> Optional[int]:
    """The log head when the previous session started (None on a memory's first session). Read
    once per process per memory; this session's start is recorded for the next one."""
    if not root:
        return None
    with _LOCK:
        if root in _ANCHORS:
            return _ANCHORS[root]
        prev = None
        path = _state_path(root)
        d: Dict[str, Any] = {}
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            v = d.get("start_head")
            prev = int(v) if isinstance(v, int) and not isinstance(v, bool) else None
        except (OSError, ValueError):
            prev = None
        # the SessionStart hook (a CLI process) and the session's MCP server both start a session
        # within seconds of each other. cg65 (I7): a start recorded under SAME_SESSION_S ago is this
        # session's own WHATEVER the log head did in between (the server's startup consolidation,
        # a watcher's ingest, transcript capture all append), and so is one recorded under the
        # same client-given CG_SESSION_ID: the anchor is what that start saw and the record is
        # kept. Two genuinely separate sessions inside the window only make the second one's
        # "since" reach one session further back: extra content, never lost content.
        try:
            age = time.time() - float(d.get("t") or 0)
        except (TypeError, ValueError):
            age = 1e9
        env_sid = os.getenv("CG_SESSION_ID", "").strip()[:60]
        same = (0 <= age < SAME_SESSION_S) or (bool(env_sid) and d.get("session") == env_sid)
        if same and "start_head" in d:
            pv = d.get("prev_head")
            _ANCHORS[root] = int(pv) if isinstance(pv, int) and not isinstance(pv, bool) else None
            return _ANCHORS[root]
        if os.getenv("CG_READ_ONLY") == "1":
            _ANCHORS[root] = prev              # cg65 (Minor 3): a read-only session writes nothing
            return prev
        try:
            from ..private_fs import unique_tmp as _utmp
            tmp = _utmp(path)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"start_head": int(head_now), "session": session_id(), "prev_head": prev,
                           "t": time.time(),
                           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f)
            os.replace(tmp, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except OSError:
            pass
        _ANCHORS[root] = prev
        return prev


def forget_anchors() -> None:
    """Tests: start a fresh 'process'."""
    global _SESSION
    with _LOCK:
        _ANCHORS.clear()
    _SESSION = None


def _fold_sqlite(path: str) -> Optional[F.Ledger]:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return None
    try:
        marks = ",".join("?" for _ in F.LEDGER_KINDS)
        rows = conn.execute(f"SELECT event_id, kind, payload FROM event_log WHERE kind IN ({marks}) "
                            "ORDER BY event_id", tuple(F.LEDGER_KINDS)).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    evs = []
    for eid, kind, payload in rows:
        try:
            evs.append((int(eid), kind, json.loads(payload)))
        except (TypeError, ValueError):
            continue
    return F.fold_events(evs)


def shared_lessons(this_profile: Optional[str], led: F.Ledger, limit: int = 10) -> List[Tuple[str, Dict[str, Any]]]:
    """Lessons from the other memories that share theirs — only when this memory shares too."""
    if not led.settings.get("share_lessons") or not this_profile:
        return []
    try:
        from ..profile import list_profiles, resolve_read_profile
        names = [n if isinstance(n, str) else (n.get("name") if isinstance(n, dict) else str(n))
                 for n in list_profiles()]
    except Exception:  # noqa: BLE001
        return []
    out: List[Tuple[str, Dict[str, Any]]] = []
    for name in sorted(n for n in names if n and n != this_profile):
        try:
            r = resolve_read_profile(name)
        except Exception:  # noqa: BLE001
            continue
        if not getattr(r, "data_dir", None):
            continue
        other = _fold_sqlite(os.path.join(r.data_dir, "log.sqlite"))
        if other is None or not other.settings.get("share_lessons"):
            continue
        for e in sorted(other.active(), key=lambda e: -e["last_event"]):
            if e["type"] == "lesson" and not e["versions"][-1].get("redacted"):
                out.append((name, e))
                if len(out) >= limit:
                    return out
    return out
