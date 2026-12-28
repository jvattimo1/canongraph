"""cg161 — a person's Briefing actions, stored with the project.

Every action is one `briefing_action` event (canongraph/briefing/events.py), appended through the
store's normal write path like a conflict check (`append_log_only`: log, then the watermarks), and
read back by kind with one indexed query. Nothing is materialized, so:

  * the caught-up MARKER is the newest `caught_up` whose token no `caught_up_undo` names. Undo is
    an appended event (not a purge: a purge forces a full replay), allowed for the newest marker
    within UNDO_S seconds;
  * LATER is the newest `later` per line: hidden until `back_at` (now + 3 days), then shown once
    as "back from Later" until the next caught-up;
  * a CLIENT QUESTION click is recorded only (part 2 builds the list).

A briefing event changes no view any other screen reads, so the write keeps every view that was
readable "as of another process's writes" readable (`derived.keep_external`) and carries the
conflicts index forward to the new log position (`conflicts.service._carry_forward`). Without
that, one "I'm caught up" would make the next Conflicts read recompute the whole index exactly.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .events import KIND

UNDO_S = 300.0          # the page offers Undo for 8 s; the engine accepts it for five minutes
LATER_DAYS = 3
MAX_ID = 200


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse(s: Any) -> Optional[datetime]:
    """An ISO time (a trailing Z, an offset, or none = UTC), else None."""
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        t = datetime.fromisoformat(s.strip().replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _rows(store) -> List[Dict[str, Any]]:
    try:
        rows = store.query("SELECT event_id, payload FROM event_log WHERE kind = ? "
                           "ORDER BY event_id", (KIND,))
    except Exception:  # noqa: BLE001 — a store without SQL reads the events
        rows = [{"event_id": e["event_id"], "payload": e["payload"]}
                for e in store.read_events() if e["kind"] == KIND]
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if isinstance(p, dict):
            out.append({**p, "event_id": r["event_id"]})
    return out


def fold(store) -> Dict[str, Any]:
    """{marker, marker_at, token, batch, later: {line_id: back_at}, client_questions: [ids]}."""
    rows = _rows(store)
    undone = {p.get("token") for p in rows if p.get("action") == "caught_up_undo"}
    cur = None
    latest = None            # cg161c: the newest caught_up ever pressed, undone or not
    later: Dict[str, str] = {}
    later_meta: Dict[str, Dict[str, Any]] = {}
    cq: List[str] = []
    cq_seen = set()
    for p in rows:
        a = p.get("action")
        if a == "caught_up":
            latest = p.get("token")
        if a == "caught_up" and p.get("token") not in undone:
            cur = p
        elif a == "later":
            later[p["line_id"]] = p["back_at"]
            later_meta[p["line_id"]] = {"at": p.get("at"), "evidence": p.get("evidence")}
        elif a == "client_question" and p["line_id"] not in cq_seen:
            cq_seen.add(p["line_id"])
            cq.append(p["line_id"])
    return {"marker": cur["as_of"] if cur else None, "marker_at": cur["at"] if cur else None,
            "token": cur["token"] if cur else None, "latest_token": latest,
            "batch": (cur or {}).get("batch") or {"arrived": [], "disagrees": []},
            "later": later, "later_meta": later_meta, "client_questions": cq}


def _write(S, payload: Dict[str, Any]) -> None:
    write_events(S, [{"kind": KIND, "actor": S._actor(), "payload": payload}])


def write_events(S, events: List[Dict[str, Any]], store=None) -> None:
    """Append briefing events (a person's action, the judge's verdicts) in one append, keeping
    every other view readable and the conflicts index carried forward (see the module doc).
    cg181: `store`, the project a background job started on, is written to (never `S._store()`)."""
    from .. import derived
    from ..autonomy.engine import append_log_only
    from ..conflicts import service as CS
    if not events:
        return
    s = store if store is not None else S._store()
    try:
        names = list((s.__dict__.get("_derived_marks") or {}).keys())
    except Exception:  # noqa: BLE001
        names = []
    keep = derived.externals(s, names)
    pre = CS._sig(s)
    if store is None:
        append_log_only(S, events)
    else:
        append_log_only(S, events, store=s)
    derived.keep_external(s, keep)
    try:
        CS._carry_forward(S, s, pre, appended_kinds=tuple({e["kind"] for e in events}),
                          count=len(events))
    except Exception:  # noqa: BLE001 — the next read rebuilds as before
        pass


def _line_id(line_id: Any) -> str:
    if not isinstance(line_id, str) or not line_id.strip() or len(line_id) > MAX_ID:
        raise ValueError("'line_id' names a briefing line")
    return line_id.strip()


def known_line(S, line_id: str) -> Optional[Dict[str, Any]]:
    """cg161c: the line `line_id` names in the current saved view (only what live documents say),
    or `{}` for a line folded into Earlier; LookupError when neither has it (the route: 404), so a
    click can only act on a line the page could have shown and the log does not grow with ids."""
    from . import build as B, view as V
    s = S._store()
    v = V.saved(S)
    if v is not None:
        v = B.only_live(v, set(V.last_live(s, v)))
        for ln in v.get("lines") or []:
            if ln.get("id") == line_id:
                return ln
    if line_id in ((fold(s).get("batch") or {}).get("disagrees") or []):
        return {}
    raise LookupError("no briefing line has that id")


def caught_up(S, as_of: Any, batch: Dict[str, List[str]], now: Optional[datetime] = None
              ) -> Dict[str, Any]:
    """The marker moves to `as_of` (the saved view the person read; never later than now).
    `batch` is what was new on the page, kept as the Earlier fold."""
    now = now or now_utc()
    t = parse(as_of) or now
    t = min(t, now)
    token = "cu:" + secrets.token_hex(8)
    _write(S, {"action": "caught_up", "as_of": iso(t), "token": token, "at": iso(now),
               "batch": {"arrived": list(batch.get("arrived") or []),
                         "disagrees": list(batch.get("disagrees") or [])}})
    return {"marker": iso(t), "undo_token": token}


def undo(S, token: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or now_utc()
    if not isinstance(token, str) or not token:
        raise ValueError("'undo_token' is required")
    m = fold(S._store())
    at = parse(m.get("marker_at"))
    # cg161c: only the newest press, once: undoing it must not expose the one before to an undo
    if m.get("token") != token or m.get("latest_token") != token or at is None or (now - at).total_seconds() > UNDO_S:
        raise ValueError("that caught-up can no longer be undone")
    _write(S, {"action": "caught_up_undo", "token": token, "at": iso(now)})
    return {"marker": fold(S._store())["marker"]}


def later(S, line_id: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or now_utc()
    lid = _line_id(line_id)
    ln = known_line(S, lid)
    back = iso(now + timedelta(days=LATER_DAYS))
    payload = {"action": "later", "line_id": lid, "back_at": back, "at": iso(now)}
    if ln:                                  # cg161c: what it was put away with (see build.present)
        from .build import evidence
        payload["evidence"] = evidence(ln)
    _write(S, payload)
    return {"line_id": lid, "back_at": back}


def client_question(S, line_id: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or now_utc()
    lid = _line_id(line_id)
    known_line(S, lid)
    if lid not in fold(S._store())["client_questions"]:
        _write(S, {"action": "client_question", "line_id": lid, "at": iso(now)})
    return {"line_id": lid, "count": len(fold(S._store())["client_questions"])}
