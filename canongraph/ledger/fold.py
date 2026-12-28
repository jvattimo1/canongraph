"""The ledger, folded from the log: a pure, deterministic left fold over the ledger events in
event_id order.

    fold_events(events)              -> Ledger (the full fold)
    Ledger.apply(events)             continue a fold with later events (the incremental path)
    current(store)                   the ledger of a store, cached on the ledger kinds' signature
                                     and advanced incrementally when only appends happened

replay == incremental: `Ledger().apply(a + b)` equals `Ledger().apply(a).apply(b)` for any split —
except across an UNDO (an undo reaches back to an earlier op), which is why a batch holding one, a
redaction (the log's rewrite counter moves) or any deletion makes `current` refold from scratch.

Two gates are re-checked here, not only at the write (a raw append or a synced segment cannot get
round them): a hypothesis is marked supported only when evidence FOR it is recorded (refuted: evidence
AGAINST), and a model / consolidation line or a resolution without a citation is ignored. Ignored ops
are listed (`ignored`) so nothing disappears silently.
"""
from __future__ import annotations

import copy
import json
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .. import bgpriority as _bgp
from .events import (CLOSED, ENTRY, EVIDENCE, LEDGER_KINDS, RESOLVED, SETTING, STATUS, UNDONE)

Event = Tuple[int, str, Dict[str, Any]]           # (event_id, kind, payload)

# a replacement may cross types only this way (an answer replaces a question, a correction replaces
# what it corrects); hypotheses and predictions are revised by a new VERSION, never replaced
_CROSS = {"correction": {"conclusion", "decision", "preference", "question", "lesson", "correction"},
          "conclusion": {"question", "conclusion", "correction"},
          "decision": {"question", "decision", "correction"},
          "preference": {"preference", "correction"},
          "lesson": {"lesson", "preference", "correction"},
          "question": {"question"}}


def can_replace(new_type: str, old_type: str) -> bool:
    return old_type in _CROSS.get(new_type, set())


class Ledger:
    """The folded state. Plain dicts throughout so `snapshot()` is JSON and comparable."""

    def __init__(self) -> None:
        self.entries: Dict[str, Dict[str, Any]] = {}
        self.settings: Dict[str, Any] = {"share_lessons": False}
        self.ignored: List[Dict[str, Any]] = []
        self.ops: Dict[str, int] = {}              # op_id -> event_id (every op seen, applied or not)
        self.last_event_id = 0
        self.undone: set = set()                   # ops an effective undo took back
        # cg65 (I3): pairs whose consolidation merge a person took back (an effective undo of the
        # merge op). Consolidation never proposes them again — sticky until that undo is redone.
        self.no_merge: set = set()

    # ── the fold ────────────────────────────────────────────────────────────────────────────
    def apply(self, events: Iterable[Event], undone: Optional[set] = None) -> "Ledger":
        if undone:
            self.undone |= set(undone)
        undone = self.undone
        for eid, kind, p in events:
            if not isinstance(p, dict) or kind not in LEDGER_KINDS:
                continue
            self.last_event_id = max(self.last_event_id, int(eid))
            op = p.get("op_id")
            if op:
                self.ops.setdefault(op, int(eid))
            if kind == UNDONE:
                continue
            if op in undone:
                if kind == CLOSED and p.get("how") == "merged" and p.get("entry_id") and p.get("into"):
                    self.no_merge.add(tuple(sorted((p["entry_id"], p["into"]))))
                continue
            getattr(self, "_" + kind)(int(eid), p)
        return self

    def _skip(self, eid: int, p: Dict, why: str) -> None:
        self.ignored.append({"event_id": eid, "op_id": p.get("op_id"), "why": why})

    def _ledger_entry(self, eid: int, p: Dict) -> None:
        if p.get("origin") in ("consolidation", "model") and not p.get("cites") \
                and not p.get("redacted"):
            return self._skip(eid, p, "a model-written line without a citation")
        lid = p["entry_id"]
        ver = {"v": 1, "text": p.get("text") or "", "cites": list(p.get("cites") or []),
               "at": p.get("at"), "actor": p.get("actor"), "origin": p.get("origin", "agent"),
               "session": p.get("session"), "event_id": eid, "op_id": p.get("op_id"),
               "redacted": bool(p.get("redacted"))}
        for f in ("p", "by", "confidence", "tags", "basis_kind"):
            if p.get(f) is not None:
                ver[f] = p[f]
        cur = self.entries.get(lid)
        if p.get("version_of"):
            if cur is None:
                pass                                    # the first version was undone or never synced
            elif cur["type"] != p["type"]:
                return self._skip(eid, p, "a new version must keep the line's type")
            else:
                ver["v"] = len(cur["versions"]) + 1
                cur["versions"].append(ver)
                cur["updated_at"] = p.get("at")
                cur["last_event"] = eid
                if cur["status"] in ("retired", "merged"):   # revising a closed line reopens it
                    if cur["status"] == "merged":           # cg65 (M4): no longer part of the survivor
                        into = self.entries.get((cur.get("closed") or {}).get("into") or "")
                        if into is not None and cur["id"] in into["merged_from"]:
                            into["merged_from"].remove(cur["id"])
                    cur["status"] = "active"
                    cur["closed"] = None
                return None
        elif cur is not None:
            return self._skip(eid, p, f"line {lid} already exists")
        ent = {"id": lid, "type": p["type"], "project": p.get("project"), "versions": [ver],
               "status": "active", "superseded_by": None, "supersedes": p.get("supersedes"),
               "closed": None, "created_at": p.get("at"), "updated_at": p.get("at"),
               "first_event": eid, "last_event": eid, "merged_from": []}
        if p["type"] == "hypothesis":
            ent.update({"evidence": [], "hyp_status": "open", "status_history": []})
        if p["type"] == "prediction":
            ent.update({"resolution": None, "resolution_history": []})
        self.entries[lid] = ent
        old = self.entries.get(p.get("supersedes") or "")
        if old is not None:
            if not can_replace(p["type"], old["type"]):
                self._skip(eid, p, f"a {p['type']} cannot replace a {old['type']}; kept both")
                ent["supersedes"] = None
            elif old["status"] == "active":
                old["status"] = "superseded"
                old["superseded_by"] = lid
                old["updated_at"] = p.get("at")
        return None

    def _ledger_entry_closed(self, eid: int, p: Dict) -> None:
        e = self.entries.get(p["entry_id"])
        if e is None:
            return self._skip(eid, p, f"no line {p['entry_id']}")
        if e["status"] != "active":
            # cg65 (Minor 1): two writers closing the same line (the CLI and the server both
            # consolidating) — the second close changes nothing, so an undo of either is exact
            return self._skip(eid, p, f"line {e['id']} is already {e['status']}")
        if p["how"] == "merged":
            into = self.entries.get(p.get("into") or "")
            if into is None or into["id"] == e["id"]:
                return self._skip(eid, p, "merged into a line that does not exist")
            into["merged_from"].append(e["id"])
        e["status"] = p["how"]
        e["closed"] = {"how": p["how"], "reason": p.get("reason") or "", "at": p.get("at"),
                       "actor": p.get("actor"), "into": p.get("into"),
                       "origin": p.get("origin", "agent"), "redacted": bool(p.get("redacted"))}
        e["updated_at"] = p.get("at")
        e["last_event"] = eid
        if e["type"] == "hypothesis" and p["how"] == "retired":
            e["hyp_status"] = "retired"
        return None

    def _hypothesis_evidence(self, eid: int, p: Dict) -> None:
        h = self.entries.get(p["hyp_id"])
        if h is None or h["type"] != "hypothesis":
            return self._skip(eid, p, f"no hypothesis {p['hyp_id']}")
        if any(x["id"] == p["evidence_id"] for x in h["evidence"]):
            return self._skip(eid, p, f"evidence {p['evidence_id']} already recorded")
        if not p.get("cites") and not p.get("redacted"):
            return self._skip(eid, p, "evidence without a citation")
        h["evidence"].append({"id": p["evidence_id"], "direction": p["direction"],
                              "text": p.get("text") or "", "cites": list(p.get("cites") or []),
                              "at": p.get("at"), "actor": p.get("actor"), "event_id": eid,
                              "redacted": bool(p.get("redacted"))})
        h["updated_at"] = p.get("at")
        h["last_event"] = eid
        return None

    def _hypothesis_status(self, eid: int, p: Dict) -> None:
        h = self.entries.get(p["hyp_id"])
        if h is None or h["type"] != "hypothesis":
            return self._skip(eid, p, f"no hypothesis {p['hyp_id']}")
        st = p["status"]
        if st in ("supported", "refuted"):
            want = "for" if st == "supported" else "against"
            have = {x["id"] for x in h["evidence"] if x["direction"] == want}
            if not have & set(p.get("evidence_ids") or []):
                return self._skip(eid, p, f"marked {st} without recorded evidence {want} it")
        rec = {"status": st, "reason": p.get("reason") or "", "at": p.get("at"),
               "actor": p.get("actor"), "evidence_ids": list(p.get("evidence_ids") or []),
               "event_id": eid, "redacted": bool(p.get("redacted"))}
        if p.get("confidence") is not None:
            rec["confidence"] = p["confidence"]
        h["status_history"].append(rec)
        h["hyp_status"] = st
        h["updated_at"] = p.get("at")
        h["last_event"] = eid
        return None

    def _prediction_resolved(self, eid: int, p: Dict) -> None:
        e = self.entries.get(p["pred_id"])
        if e is None or e["type"] != "prediction":
            return self._skip(eid, p, f"no prediction {p['pred_id']}")
        if p.get("outcome") is not None and not p.get("cites") and not p.get("redacted"):
            return self._skip(eid, p, "an outcome without a citation")
        rec = None if p.get("outcome") is None else {
            "outcome": int(p["outcome"]), "cites": list(p.get("cites") or []),
            "note": p.get("note") or "", "at": p.get("at"), "actor": p.get("actor"),
            "event_id": eid, "redacted": bool(p.get("redacted")),
            # the forecast in force when it resolved (what calibration scores)
            "p": e["versions"][-1].get("p"), "version": e["versions"][-1]["v"]}
        e["resolution"] = rec
        e["resolution_history"].append({"outcome": p.get("outcome"), "at": p.get("at"),
                                        "event_id": eid})
        e["updated_at"] = p.get("at")
        e["last_event"] = eid
        return None

    def _ledger_setting(self, eid: int, p: Dict) -> None:
        self.settings["share_lessons"] = bool(p["share_lessons"])
        self.settings["share_set_at"] = p.get("at")

    # ── reading ─────────────────────────────────────────────────────────────────────────────
    def snapshot(self) -> Dict[str, Any]:
        return copy.deepcopy({"entries": self.entries, "settings": self.settings,
                              "ignored": self.ignored, "last_event_id": self.last_event_id,
                              "no_merge": sorted(self.no_merge)})

    def head(self, lid: str) -> Optional[Dict[str, Any]]:
        e = self.entries.get(lid)
        return e["versions"][-1] if e else None

    def active(self) -> List[Dict[str, Any]]:
        return [e for e in self.entries.values() if e["status"] == "active"]

    def chain_head(self, lid: str) -> Optional[str]:
        """The line that replaced `lid`, followed to the end of the chain."""
        seen = set()
        cur = lid
        while cur in self.entries and self.entries[cur].get("superseded_by") and cur not in seen:
            seen.add(cur)
            cur = self.entries[cur]["superseded_by"]
        return cur if cur in self.entries else None


def undone_ops(events: List[Event]) -> set:
    """The ops an EFFECTIVE undo takes back. Walked newest first: an undo is effective unless a
    later effective undo took IT back (so undoing an undo restores the op)."""
    killed: set = set()
    for _eid, kind, p in reversed(events):
        if kind != UNDONE or not isinstance(p, dict):
            continue
        if p.get("op_id") in killed:
            continue
        killed.add(p.get("target_op"))
    return killed


def fold_events(events: Iterable[Event]) -> Ledger:
    evs = sorted(((int(e), k, p) for e, k, p in events), key=lambda x: x[0])
    return Ledger().apply(evs, undone_ops(evs))


# ── reading the store ───────────────────────────────────────────────────────────────────────

_MARKS = ",".join("%s" for _ in LEDGER_KINDS)
_LOCK = _bgp.Turn()                  # a background job inside never makes way for the call waiting for it


def _decode(rows) -> List[Event]:
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        out.append((int(r["event_id"]), r["kind"], p))
    return out


def read_events(store, after: int = 0, upto: Optional[int] = None) -> List[Event]:
    """The ledger events with `after < event_id [<= upto]`, in event_id order. `upto` bounds a read
    to a signature's head (cg65 I1), so what is folded is exactly what the signature describes."""
    sql = (f"SELECT event_id, kind, payload FROM event_log WHERE kind IN ({_MARKS}) "
           f"AND event_id > %s")
    params: Tuple[Any, ...] = tuple(LEDGER_KINDS) + (int(after),)
    if upto is not None:
        sql += " AND event_id <= %s"
        params += (int(upto),)
    return _decode(store.query(sql + " ORDER BY event_id", params))


_PG_CONTENT_KEY = (f"SELECT md5(COALESCE(string_agg(md5(payload::text), ',' ORDER BY event_id), '')) "
                   f"AS k FROM event_log WHERE kind IN ({_MARKS})")


def _content_key(store) -> Optional[Any]:
    """What changes when a ledger payload is rewritten IN PLACE (a redaction, a purge's scrub) —
    such a rewrite moves neither the ledger count nor its head (cg65 C2):

      * SQLite: the log's rewrite counter (its UPDATE / DELETE triggers bump it, in any process);
      * the server store (store.Store, no rewrite counter): a checksum over the ledger payloads (the ledger is small);
      * neither available: None — the cache is then never reused (every read refolds: slower,
        never stale).

    The head of the contentless `redaction` markers rides along on both backends (a redaction in
    another process is seen even where the counter is missing)."""
    try:
        rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS r FROM event_log WHERE kind = %s",
                           ("redaction",))
        red = int(rows[0]["r"])
    except Exception:  # noqa: BLE001
        return None
    sigf = getattr(store, "log_signature", None)
    if callable(sigf):
        try:
            sig = sigf()
            if isinstance(sig, (tuple, list)) and len(sig) > 2:
                return ("gen", int(sig[2]), red)
        except Exception:  # noqa: BLE001
            return None
        return None
    try:
        rows = store.query(_PG_CONTENT_KEY, tuple(LEDGER_KINDS))
        return ("sum", str(rows[0]["k"]), red)
    except Exception:  # noqa: BLE001 - a dialect without md5/string_agg: no cache
        return None


def _sig(store) -> Tuple[int, int, Optional[Any]]:
    # the content key FIRST: a rewrite landing between it and the count is then seen next call
    key = _content_key(store)
    rows = store.query(f"SELECT COUNT(*) AS n, COALESCE(MAX(event_id), 0) AS h FROM event_log "
                       f"WHERE kind IN ({_MARKS})", tuple(LEDGER_KINDS))
    return int(rows[0]["n"]), int(rows[0]["h"]), key


def invalidate(store) -> None:
    """Drop a store's cached ledger (its payloads were rewritten in place: a redaction, a purge)."""
    with _LOCK:
        try:
            store._cg_ledger_cache = None
        except Exception:  # noqa: BLE001
            pass


def current(store) -> Ledger:
    """The store's ledger. Cached per store on (count, head, content key); appends are applied
    incrementally, anything else (an undo, an in-place rewrite, a deletion) refolds from the log.

    Every read is BOUNDED by the signature's head (cg65 I1): an append landing after the signature
    was taken is not folded under it, so the cache never holds an event its signature does not
    cover (which made the next incremental step apply that event twice)."""
    sig = _sig(store)
    n1, h1, k1 = sig
    with _LOCK:
        hit = getattr(store, "_cg_ledger_cache", None)
        if k1 is not None and hit is not None and hit[0] == sig:
            return copy.deepcopy(hit[1])
        led: Optional[Ledger] = None
        if k1 is not None and hit is not None:
            (n0, h0, k0), old = hit
            if k1 == k0 and n1 > n0 and h1 > h0:
                new = read_events(store, after=h0, upto=h1)
                if len(new) == n1 - n0 and not any(k == UNDONE for _e, k, _p in new):
                    led = copy.deepcopy(old).apply(new)
        if led is None:
            evs = read_events(store, upto=h1)
            led = fold_events(evs)
            if len(evs) != n1:
                k1 = None                      # the log moved under the read: do not cache it
        try:
            store._cg_ledger_cache = (sig, led) if k1 is not None else None
        except Exception:  # noqa: BLE001
            pass
        return copy.deepcopy(led)
