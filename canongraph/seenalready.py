"""'Seen already' for the slim `read` tool (cg111, plan step 5.8): OFF unless CG_SEEN_ALREADY=on.

The MCP process outlives a conversation and clients clear old tool results, so "you already have
this" can be false. Everything here is built so that a wrong stub is rare and cheap to undo:

  * a stub is only possible for an EXACT repeat (same project, document, locator, cursor, size cap)
    with the SAME content hash of the text that would be sent; a changed, redacted or re-ingested
    document hashes differently and is sent in full;
  * only within WINDOW_S seconds AND WINDOW_CALLS tool calls of the full send (a call = any logged
    tool call of this process; the window is NOT extended by a stub);
  * a stub is never bare: locator, size, the first line, and how to get the text again
    (`fresh=true`); the next identical request after a stub is always answered in full;
  * in memory only, keyed by the project's data dir, cleared on project switch / backend reset;
  * the slim `read` tool only (code mode `cg.read` and `search` never use it).
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import Dict, Optional, Tuple

WINDOW_S = 240.0         # 4 minutes: a model re-reads within a turn or two or not at all
WINDOW_CALLS = 10        # about 10 tool results (~15k tokens at read size) is well inside any clear
MAX_ENTRIES = 64
MIN_TEXT_CHARS = 500     # a stub is ~230 chars: below this, resending is as cheap and safer

_LOCK = threading.Lock()
_SCOPE: list = [None]
_CALLS = [0]
_SEEN: Dict[Tuple, Dict] = {}


def enabled() -> bool:
    return (os.getenv("CG_SEEN_ALREADY") or "off").strip().lower() in ("1", "on", "true", "yes")


def tick() -> None:
    """One tool call served (question_log.logged calls this)."""
    with _LOCK:
        _CALLS[0] += 1


def reset() -> None:
    with _LOCK:
        _SEEN.clear()
        _SCOPE[0] = None


def _first_line(text: str, width: int = 100) -> str:
    for ln in text.splitlines():
        s = ln.strip()
        if s and not (s.startswith("=== ") and s.endswith(" ===")):
            return s if len(s) <= width else s[:width - 1].rstrip() + "…"
    return ""


def stub_for(scope: str, doc_id: str, at: Optional[str], cursor: int, cap: int, text: str, preview: str = "",
             now: Optional[float] = None, fresh: bool = False) -> Optional[str]:
    """None = send `text` in full (and it is remembered); else the stub to send instead."""
    if not enabled():
        return None
    now = time.monotonic() if now is None else now
    h = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
    key = (doc_id, at or "", int(cursor or 0), int(cap))
    with _LOCK:
        if _SCOPE[0] != scope:                      # another project: nothing carries over
            _SEEN.clear()
            _SCOPE[0] = scope
        e = _SEEN.get(key)
        if (e and not fresh and not e["stubbed"] and len(preview or text) >= MIN_TEXT_CHARS and e["hash"] == h
                and now - e["t"] <= WINDOW_S and _CALLS[0] - e["calls"] <= WINDOW_CALLS):
            e["stubbed"] = True                     # the next repeat is always full
            ago = max(1, _CALLS[0] - e["calls"])
            where = f' at "{at}"' if at else ""
            return (f'already sent in full {ago} call(s) ago: {doc_id}{where}, {len(preview or text)} chars. '
                    f'Starts: "{_first_line(preview or text)}". Unchanged since. If it is no longer in your '
                    f'context, call read(doc="{doc_id}"' + (f', at="{at}"' if at else "")
                    + (f", cursor={int(cursor)}" if cursor else "") + ', fresh=true) for the text.')
        if len(_SEEN) >= MAX_ENTRIES and key not in _SEEN:
            _SEEN.pop(next(iter(_SEEN)))
        _SEEN[key] = {"hash": h, "t": now, "calls": _CALLS[0], "stubbed": False}
        return None
