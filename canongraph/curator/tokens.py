"""Short-lived credentials for a curation run (cg34).

The desktop engine serves MCP and REST behind ONE bearer token the app holds (admin). A curation
run hands an agent CLI (Claude Code, Codex) an MCP endpoint; it must never get that admin token.
So each run mints its own token here:

  * role `writer` — data writes only, never a memory-admin verb (use_profile, delete …);
  * scope `curator` — `server._gate_data_write` refuses every write but `review_decide`, so the
    agent can record review decisions and nothing else, whatever tools it is offered;
  * pinned to ONE memory — a request arriving after the person switched memories is refused
    (409), so a run can never decide in a memory it was not started for;
  * expiring — at the run's deadline plus a minute, and revoked the moment the run ends.

Held in this process only (never on disk except inside the run's own 0600 MCP config file, which
deleted with the run's private directory).
"""
from __future__ import annotations

import contextvars
import hmac
import secrets
import threading
import time
from typing import Dict, NamedTuple, Optional

_LOCK = threading.Lock()


class Grant(NamedTuple):
    identity: str
    role: str
    scope: str
    profile: Optional[str]
    data_dir: Optional[str]
    expires: float
    run_id: str
    max_items: Optional[int] = None


_GRANTS: Dict[str, Grant] = {}
# the grant of the request being served (set by server.BearerAuthMiddleware), else None
CURRENT: "contextvars.ContextVar[Optional[Grant]]" = contextvars.ContextVar("cg_curator_grant",
                                                                           default=None)
# the only writes a curation run's credential may make
CURATOR_WRITES = frozenset({"review_decide"})


def mint(run_id: str, profile: Optional[str], data_dir: Optional[str], ttl_seconds: float,
         identity: str = "curator", max_items: Optional[int] = None) -> str:
    """`max_items`: the run's decision budget, enforced by review_decide / review_batch (the
    agent is told it is spent and stops, so it ends cleanly and reports its usage)."""
    tok = "cgc_" + secrets.token_urlsafe(32)
    with _LOCK:
        _purge()
        _GRANTS[tok] = Grant(identity, "writer", "curator", profile, data_dir,
                             time.time() + max(60.0, float(ttl_seconds)), run_id, max_items)
    return tok


def revoke(token: Optional[str] = None, run_id: Optional[str] = None) -> int:
    with _LOCK:
        gone = [t for t, g in _GRANTS.items() if t == token or (run_id and g.run_id == run_id)]
        for t in gone:
            _GRANTS.pop(t, None)
        return len(gone)


def _purge() -> None:
    now = time.time()
    for t in [t for t, g in _GRANTS.items() if g.expires < now]:
        _GRANTS.pop(t, None)


def match(provided: bytes) -> Optional[Grant]:
    """The grant whose `Bearer <token>` equals the Authorization header bytes, or None."""
    if not provided or not provided.startswith(b"Bearer cgc_"):
        return None
    with _LOCK:
        _purge()
        items = list(_GRANTS.items())
    for tok, g in items:
        if hmac.compare_digest(provided, ("Bearer " + tok).encode("latin-1", "ignore")):
            return g
    return None


def active_count() -> int:
    with _LOCK:
        _purge()
        return len(_GRANTS)
