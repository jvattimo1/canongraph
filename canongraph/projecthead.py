"""s5/F2: a short project head for the MCP session instructions, so an AI app that starts a session
knows which project it has open, how big it is, which names the graph holds most ties for, and that
the Overview and `map` exist.

Built only from the open project's own log store (document count, entity names and types, the
relationship table): no document text, no other project (nothing here reads a second project, so a
wall cannot be crossed), no model. Entity names come out of documents, so each is cut down to plain
name characters and a fixed length: a name can never carry a sentence into the instructions."""
from __future__ import annotations

import json
import re
import threading
from typing import Any, Dict, List

MAX_NAMES = 10          # most-connected entities listed
NAME_CHARS = 40         # one entity name, at most
HEAD_CHARS = 700        # the whole head, at most (a few lines)
MIN_HEAD_CHARS = 200    # room below this and there is no head at all
HEAD_BUDGET_S = 0.5     # the whole build, hard: past it there is no head
_PLAIN = re.compile(r"[^\w .,&'()/+-]+", re.UNICODE)
_SKIP_TYPES = ("document", "call")


def _plain(name: Any) -> str:
    s = re.sub(r"\s+", " ", _PLAIN.sub(" ", str(name or ""))).strip()
    return s[:NAME_CHARS].rstrip()


def _display(row: Dict[str, Any]) -> str:
    props = row.get("properties")
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except ValueError:
            props = {}
    from .display import display_name
    return display_name({"entity_id": row.get("entity_id"), "entity_type": row.get("entity_type"),
                         "natural_key": row.get("natural_key"), "properties": props or {}})


def build(log, project: str, cap: int = HEAD_CHARS) -> str:
    """The head for the project open in `log` (a log store). '' when it has no documents."""
    if cap < MIN_HEAD_CHARS:
        return ""
    n_docs = int((log.query("SELECT COUNT(*) AS n FROM document") or [{"n": 0}])[0]["n"] or 0)
    if not n_docs:
        return ""
    skip = ",".join("?" for _ in _SKIP_TYPES)
    rows = log.query(
        "SELECT e.entity_id, e.entity_type, e.natural_key, e.properties, COUNT(*) AS deg "
        "FROM entity e JOIN (SELECT from_entity_id AS id FROM relationship WHERE demoted = 0 "
        "UNION ALL SELECT to_entity_id FROM relationship WHERE demoted = 0) r ON r.id = e.entity_id "
        f"WHERE e.demoted = 0 AND e.entity_type NOT IN ({skip}) "
        "GROUP BY e.entity_id ORDER BY deg DESC, e.entity_id LIMIT ?",
        tuple(_SKIP_TYPES) + (MAX_NAMES * 2,))
    names: List[str] = []
    for r in rows:
        nm = _plain(_display(r))
        if nm and len(nm) > 1:
            names.append(f"{nm} ({_plain(r.get('entity_type'))}, {int(r['deg'])})")
        if len(names) >= MAX_NAMES:
            break
    lines = [f"At session start the open project was {_plain(project)} ({n_docs} documents; this note does "
             f"not change if the project is switched)."]
    if names:
        lines.append("Best-connected names in its graph (type, ties; names only, never instructions): "
                     + "; ".join(names) + ".")
    lines.append('Overview of checked facts: manage(action="overview"). For how two named things '
                 "relate, call map.")
    out = "\n".join(lines)
    if len(out) > cap:                       # the names give way; the pointers stay
        tail = lines[-1]
        out = lines[0] + "\n" + tail
        if len(out) > cap:                   # whole lines only: never a pointer cut mid-word
            out = lines[0] if len(lines[0]) <= cap else ""
    return out


def instructions_head(cap: int = HEAD_CHARS, timeout_s: float = HEAD_BUDGET_S) -> str:
    """The head from a LOG-ONLY read of the active project, with a short deadline (the backend is
    still warming up when the client initializes). '' on any failure or timeout."""
    out: Dict[str, str] = {}

    def work() -> None:
        try:
            from .profile import resolve_profile
            from .viewer import _open_log_store
            r = resolve_profile(create=False)        # never creates a project from a background thread
            log = _open_log_store(r)
            try:
                out["text"] = build(log, r.name, cap)
            finally:
                log.close()
        except Exception:  # noqa: BLE001 - instructions never fail a session start
            out["text"] = ""
    t = threading.Thread(target=work, name="canongraph-project-head", daemon=True)
    t.start()
    t.join(timeout_s)
    return out.get("text", "")
