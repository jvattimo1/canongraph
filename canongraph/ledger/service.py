"""Writing the ledger: one function per operation, each returning (ok, message, data). The MCP
`remember` (slim surface), the CLI (`canongraph ledger ...`) and the consolidation job all write
through here, so the gates are one set:

  * a line is cited: a conclusion by a document or the user; evidence and an outcome by a document
    or the user; a document citation must name a document this memory holds (no invented sources);
  * a hypothesis is marked supported / refuted only on recorded evidence in that direction;
  * a revision names a line that is still in force (else the message names the line that replaced it);
  * an exact restatement of a line in force is not written twice (idempotent);
  * nothing is deleted: a revision is a new version, a replacement keeps the old line (superseded),
    a drop is a reasoned retirement, an undo is an event that takes one op back (and can itself be
    undone).

`Ctx` carries what a write needs from its surface: the log store, who writes, the session, how to
resolve a document reference, and a callback run after the append (the server applies it to its
projection watermark; the CLI has none).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import events as EV
from .fold import Ledger, can_replace, current

LINE_KINDS = tuple(EV.TYPES)
OPS = ("for", "against", "verdict", "outcome", "drop", "undo", "redo")
_USER_WORDS = {"user", "the user", "user said", "the user said", "said by the user"}


@dataclass
class Ctx:
    store: Any
    actor: str = "assistant"
    session: str = ""
    origin: str = "agent"                       # agent | user | consolidation | model
    resolve_doc: Optional[Callable[[str], Tuple[Optional[str], List[str]]]] = None
    doc_version: Optional[Callable[[str], Optional[str]]] = None
    after_write: Optional[Callable[[], None]] = None
    now: Callable[[], str] = field(default=lambda: datetime.now(timezone.utc)
                                   .isoformat(timespec="seconds"))
    held: bool = False                          # this ctx already holds the store's write lock


Result = Tuple[bool, str, Dict[str, Any]]


# ── ids, text ───────────────────────────────────────────────────────────────────────────────

def _h(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _mint(letter: str, taken, *seed: Any) -> str:
    h = _h(letter, *seed)
    for n in range(5, 17):
        cand = letter + h[:n]
        if cand not in taken:
            return cand
    return letter + h[:16] + "0"


def _op(kind: str, seed: Dict[str, Any]) -> str:
    return "o" + _h(kind, seed, time.time_ns(), os.getpid())[:15]


def norm(text: str) -> str:
    return re.sub(r"[^\w%.$-]+", " ", str(text or "").casefold()).strip()


def project_key(project: Optional[str]) -> Optional[str]:
    if project is None:
        return None
    p = re.sub(r"\s+", " ", str(project)).strip()
    return p or None


def tags_of(text: str) -> List[str]:
    return sorted({t.casefold() for t in re.findall(r"(?<![\w#])#([A-Za-z][\w-]{1,40})", text or "")})


# ── citations ───────────────────────────────────────────────────────────────────────────────

def parse_cites(ctx: Ctx, cite: Any) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """`cite` as the agent / person gives it -> stored citations, or an error. Forms: "user" (what
    the user said, this session), "doc", "doc · locator", 'doc · locator · "quote"', a dict
    {doc, at|loc, quote}, or a list of these."""
    if cite is None or cite == "" or cite == []:
        return [], None
    items = cite if isinstance(cite, list) else [cite]
    out: List[Dict[str, Any]] = []
    for it in items:
        if isinstance(it, dict):
            ref = str(it.get("doc") or it.get("doc_id") or it.get("file") or "").strip()
            if not ref and (it.get("user") or str(it.get("type", "")).lower() == "user"):
                out.append({"user": True, "session": ctx.session or "unknown"})
                continue
            loc = it.get("at") or it.get("loc") or it.get("locator")
            quote = it.get("quote")
        else:
            raw = str(it).strip()
            said = re.match(r"^(the )?user\b(?![./-])", raw, re.I) and not (
                ctx.resolve_doc and ctx.resolve_doc(re.split(r"\s+[·|@]\s+", raw)[0].strip())[0])
            if raw.casefold().rstrip(".") in _USER_WORDS or said:
                out.append({"user": True, "session": ctx.session or "unknown"})
                continue
            quote = None
            m = re.search(r'\s*[·|@]\s*"([^"]+)"\s*$', raw)
            if m:
                quote, raw = m.group(1), raw[:m.start()]
            parts = re.split(r"\s+[·|@]\s+|\s+—\s+", raw, maxsplit=1)
            ref = parts[0].strip()
            loc = parts[1].strip() if len(parts) > 1 else None
        if not ref:
            return [], "a citation needs a document (or 'user')."
        did, cands = (ctx.resolve_doc(ref) if ctx.resolve_doc else (ref, []))
        if did is None and loc is None and " " in ref and ctx.resolve_doc:
            head, _, tail = ref.rpartition(" ")       # "register.pdf p.2"
            did2, _c = ctx.resolve_doc(head)
            if did2 is not None:
                did, loc = did2, tail
        if did is None:
            if cands:
                return [], f'"{ref}" matches several documents ({", ".join(cands[:5])}): cite one exactly.'
            return [], (f'no document "{ref}" in this memory: cite a document from search or read '
                        f'(name · locator), or "user" for what the user said.')
        c: Dict[str, Any] = {"doc_id": did}
        if loc:
            c["loc"] = str(loc)[:80]
        if quote:
            c["quote"] = str(quote)[:300]
        ver = ctx.doc_version(did) if ctx.doc_version else None
        if ver:
            c["version"] = ver
        out.append(c)
    return out, None


def _grounded(cites: List[Dict[str, Any]]) -> bool:
    return any(c.get("doc_id") or c.get("user") for c in cites)


# ── appending ───────────────────────────────────────────────────────────────────────────────

@contextmanager
def _locked(ctx: Ctx):
    """cg65 (Minor 1): one operation's check (read the ledger, apply the gates) and its write run
    under the store's write lock, so two writers in one process cannot both pass a dedupe, a
    supersession or an in-force check. (Across processes the log's own transaction is the only
    guard; the fold then ignores a second close of the same line.)"""
    lock = getattr(ctx.store, "write_lock", None)
    if ctx.held or lock is None:
        yield
        return
    with lock():
        ctx.held = True
        try:
            yield
        finally:
            ctx.held = False


def _serial(fn):
    """Run a public operation under `_locked` (its first argument is the Ctx)."""
    import functools

    @functools.wraps(fn)
    def run(ctx, *a, **kw):
        with _locked(ctx):
            return fn(ctx, *a, **kw)
    return run


def _append(ctx: Ctx, kind: str, payload: Dict[str, Any]) -> int:
    payload = {k: v for k, v in payload.items() if v is not None}
    payload.setdefault("actor", ctx.actor)
    payload.setdefault("at", ctx.now())
    payload["op_id"] = _op(kind, payload)
    s = ctx.store
    lock = None if ctx.held else getattr(s, "write_lock", None)
    if ctx.held:
        eid = s.append_events([{"kind": kind, "payload": payload, "actor": ctx.actor}])[0]
        if ctx.after_write:
            ctx.after_write()
    elif lock is not None:
        with lock():
            eid = s.append_events([{"kind": kind, "payload": payload, "actor": ctx.actor}])[0]
            if ctx.after_write:
                ctx.after_write()
    else:
        eid = s.append_events([{"kind": kind, "payload": payload, "actor": ctx.actor}])[0]
    return eid


def _line_ref(led: Ledger, about: Optional[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    a = str(about or "").strip().strip("[]")
    if not a:
        return None, "name the line with about=<id> (the [id] the ledger shows)."
    e = led.entries.get(a)
    if e is None:
        near = [i for i in led.entries if i.startswith(a[:3])][:4]
        return None, f"no ledger line {a}." + (f" Did you mean {', '.join(near)}?" if near else "")
    return e, None


def _in_force(led: Ledger, e: Dict[str, Any]) -> Optional[str]:
    if e["status"] == "active":
        return None
    if e["status"] == "superseded":
        head = led.chain_head(e["id"])
        return f"line {e['id']} was replaced by {head}; revise that one."
    return f"line {e['id']} is {e['status']}."


# ── operations ──────────────────────────────────────────────────────────────────────────────

def _cite_key(c: Dict[str, Any]) -> Tuple:
    if c.get("doc_id"):
        return ("doc", c["doc_id"], c.get("loc") or "", c.get("quote") or "")
    if c.get("user"):
        return ("user", c.get("session") or "")
    return ("session", c.get("session") or "")


def _union_cites(new: List[Dict[str, Any]], old: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg65 (I8): a revision keeps what the line rested on. The new citations first, then the
    previous version's document / user citations not restated (a bare {session} citation of the
    old version is dropped once the revision has a source of its own)."""
    out = list(new)
    keys = {_cite_key(c) for c in new}
    for c in old:
        if _cite_key(c) in keys or (not c.get("doc_id") and not c.get("user") and _grounded(new)):
            continue
        out.append(c)
        keys.add(_cite_key(c))
    return out


def _default_cites(ctx: Ctx, kind: str) -> List[Dict[str, Any]]:
    # what the user tells you is cited as the user; the agent's own hypotheses, forecasts,
    # decisions and questions are cited to the session they came from
    return ([{"user": True, "session": ctx.session or "unknown"}]
            if kind in ("preference", "correction", "lesson") or ctx.origin == "user"
            else [{"session": ctx.session or "unknown"}])


def _same_version(head: Dict[str, Any], payload: Dict[str, Any], given_only: bool = False) -> bool:
    """Nothing a new version would change: text, citations, p, by, confidence. `given_only`: a
    field the caller left out (None) is not a change."""
    if norm(head.get("text") or "") != norm(payload["text"]):
        return False
    for f in ("p", "by", "confidence"):
        if given_only and payload.get(f) is None:
            continue
        if head.get(f) != payload.get(f):
            return False
    return {_cite_key(c) for c in payload["cites"]} <= {_cite_key(c) for c in head.get("cites") or []}


def add_line(ctx: Ctx, kind: str, text: str, *, about: Optional[str] = None, cite: Any = None,
             project: Optional[str] = None, p: Optional[float] = None, by: Optional[str] = None) -> Result:
    with _locked(ctx):
        return _add_line(ctx, kind, text, about=about, cite=cite, project=project, p=p, by=by)


def _add_line(ctx: Ctx, kind: str, text: str, *, about: Optional[str] = None, cite: Any = None,
              project: Optional[str] = None, p: Optional[float] = None, by: Optional[str] = None) -> Result:
    kind = str(kind or "").strip().lower()
    if kind not in EV.TYPES:
        return False, f"kind must be one of {', '.join(EV.TYPES)}.", {}
    text = re.sub(r"[ \t]+", " ", str(text or "")).strip()
    if not text:
        return False, "the line needs its text.", {}
    if len(text) > 600:
        return False, "a ledger line is one statement (600 characters at most); save detail as a note.", {}
    cites, err = parse_cites(ctx, cite)
    if err:
        return False, err, {}
    if kind == "prediction":
        if p is None:
            return False, "a prediction carries its probability: p=0..1 (and by=<date or quarter>).", {}
    elif kind != "hypothesis" and p is not None:
        return False, "p is for a prediction (or a hypothesis's confidence).", {}
    for v in (p,):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1):
            return False, "p must be a number between 0 and 1.", {}
    led = current(ctx.store)
    proj = project_key(project)
    payload: Dict[str, Any] = {"type": kind, "text": text, "cites": cites, "project": proj,
                               "session": ctx.session or None, "origin": ctx.origin,
                               "tags": tags_of(text) or None}
    if kind == "prediction":
        payload["p"] = float(p)
        payload["by"] = str(by)[:40] if by else None
    elif kind == "hypothesis" and p is not None:
        payload["confidence"] = float(p)
    old = None
    if about:
        old, err = _line_ref(led, about)
        if err:
            return False, err, {}
        err = _in_force(led, old)
        if err:
            return False, err, {}
        if old["type"] == kind:
            head = old["versions"][-1]
            payload["entry_id"] = old["id"]
            payload["version_of"] = old["id"]
            if proj is None:
                payload["project"] = old.get("project")
            if kind == "prediction" and old.get("resolution"):
                return False, f"prediction {old['id']} is already resolved; record a new one.", {}
            if kind == "prediction" and not by and head.get("by"):
                payload["by"] = head["by"]                 # a revision of p keeps its date
            if kind == "hypothesis" and p is None and head.get("confidence") is not None:
                payload["confidence"] = head["confidence"]
            # cg65 (I8): the revision keeps the sources the line rested on
            payload["cites"] = _union_cites(cites, head.get("cites") or [])
        elif can_replace(kind, old["type"]):
            payload["supersedes"] = old["id"]
            if proj is None:
                payload["project"] = old.get("project")
        else:
            return False, (f"a {kind} cannot replace a {old['type']} ({old['id']}); "
                           f"write a {old['type']} with about={old['id']} to revise it."), {}
    if kind == "conclusion" and not _grounded(payload["cites"]):
        return False, ("a conclusion cites what it rests on: cite='document · locator' (or 'user' "
                       "for what the user said)."), {}
    if not payload["cites"]:
        payload["cites"] = _default_cites(ctx, kind)
    try:    # source authority: a line resting only on a call is marked as call-derived
        from ..conflicts import authority as _au
        bk = _au.cites_kind(ctx.store, payload["cites"])
        if bk:
            payload["basis_kind"] = bk
    except Exception:  # noqa: BLE001
        pass
    if payload.get("version_of"):
        # cg65 (I5): a revision is compared with ITS line only, on everything a version carries
        if _same_version(old["versions"][-1], payload):
            return True, f"no change: [{old['id']}] already says this.", {"id": old["id"], "deduped": True}
    elif not payload.get("supersedes"):
        # a new line: an exact restatement of a line in force is not written twice — but only when
        # it would change nothing; same words with another p / by / source is said, not swallowed
        n = norm(text)
        for e in led.active():
            if e["type"] == kind and e.get("project") == payload["project"] and \
                    norm(e["versions"][-1]["text"]) == n:
                if _same_version(e["versions"][-1], {**payload, "cites": cites}, given_only=True):
                    return True, f"already in the ledger as [{e['id']}].", {"id": e["id"], "deduped": True}
                return False, (f"[{e['id']}] already says this with a different probability, date, "
                               f"confidence or source: revise it with about={e['id']}."), {"id": e["id"]}
    # a cross-type replacement (an answer, a correction) is always written: it closes its target
    n = norm(text)
    if "entry_id" not in payload:
        payload["entry_id"] = _mint(EV.TYPES[kind], led.entries, kind, proj, n, ctx.now(), time.time_ns())
    eid = _append(ctx, EV.ENTRY, payload)
    lid = payload["entry_id"]
    verb = ("revised" if payload.get("version_of") else
            f"recorded (replaces {payload['supersedes']})" if payload.get("supersedes") else "recorded")
    return True, f"{verb} [{lid}] {kind}" + (f" ({payload['project']})" if payload.get("project") else "") + ".", \
        {"id": lid, "event_id": eid}


@_serial
def add_evidence(ctx: Ctx, direction: str, about: str, text: str, cite: Any) -> Result:
    led = current(ctx.store)
    h, err = _line_ref(led, about)
    if err:
        return False, err, {}
    if h["type"] != "hypothesis":
        return False, f"{h['id']} is a {h['type']}, not a hypothesis.", {}
    err = _in_force(led, h)
    if err:
        return False, err, {}
    text = re.sub(r"[ \t]+", " ", str(text or "")).strip()
    if not text:
        return False, "say what the evidence shows.", {}
    cites, err = parse_cites(ctx, cite)
    if err:
        return False, err, {}
    if not _grounded(cites):
        return False, "evidence cites its source: cite='document · locator' (or 'user').", {}
    n = norm(text)
    for x in h["evidence"]:
        if x["direction"] == direction and norm(x["text"]) == n:
            return True, f"already recorded as {x['id']} on [{h['id']}].", {"id": x["id"], "deduped": True}
    evid = _mint("e", {x["id"] for x in h["evidence"]}, h["id"], direction, n, ctx.now(), time.time_ns())
    eid = _append(ctx, EV.EVIDENCE, {"hyp_id": h["id"], "evidence_id": evid, "direction": direction,
                                     "text": text, "cites": cites})
    nf = sum(1 for x in h["evidence"] if x["direction"] == "for") + (direction == "for")
    na = sum(1 for x in h["evidence"] if x["direction"] == "against") + (direction == "against")
    return True, (f"evidence {direction} [{h['id']}] recorded as {evid} ({nf} for, {na} against; "
                  f"status stays {h['hyp_status']} until a verdict)."), {"id": evid, "event_id": eid}


_STATUS_WORDS = {"supported": "supported", "support": "supported", "confirmed": "supported",
                 "refuted": "refuted", "refute": "refuted", "rejected": "refuted",
                 "open": "open", "reopen": "open", "retired": "retired", "retire": "retired"}


@_serial
def set_verdict(ctx: Ctx, about: str, text: str, confidence: Optional[float] = None) -> Result:
    led = current(ctx.store)
    h, err = _line_ref(led, about)
    if err:
        return False, err, {}
    if h["type"] != "hypothesis":
        return False, f"{h['id']} is a {h['type']}, not a hypothesis.", {}
    err = _in_force(led, h)                    # cg65 (Minor 9)
    if err:
        return False, err, {}
    m = re.match(r"\s*([A-Za-z]+)\s*[:,.—-]?\s*(.*)$", str(text or ""), re.S)
    status = _STATUS_WORDS.get((m.group(1) if m else "").lower())
    reason = (m.group(2) if m else "").strip()
    if status is None:
        return False, 'start the verdict with supported, refuted, open or retired: "supported: why".', {}
    if not reason:
        return False, "give the reason after the status.", {}
    ev_ids: List[str] = []
    if status in ("supported", "refuted"):
        want = "for" if status == "supported" else "against"
        ev_ids = [x["id"] for x in h["evidence"] if x["direction"] == want]
        if not ev_ids:
            return False, (f"[{h['id']}] has no recorded evidence {want} it: add it first "
                           f"(kind='{want}', about={h['id']}, cite=...). A hypothesis is never "
                           f"marked {status} without evidence."), {}
    if confidence is not None and (isinstance(confidence, bool) or not 0 <= float(confidence) <= 1):
        return False, "p (the confidence) must be between 0 and 1.", {}
    eid = _append(ctx, EV.STATUS, {"hyp_id": h["id"], "status": status, "reason": reason[:600],
                                   "evidence_ids": ev_ids,
                                   "confidence": float(confidence) if confidence is not None else None})
    return True, f"[{h['id']}] is now {status}.", {"id": h["id"], "event_id": eid}


_YES = re.compile(r"^\s*(yes|true|happened|it happened|occurred|did happen)\b", re.I)
_NO = re.compile(r"^\s*(no|false|did not|didn't|not happened|did not happen|failed)\b", re.I)


@_serial
def resolve_prediction(ctx: Ctx, about: str, text: str, cite: Any, outcome: Optional[float] = None) -> Result:
    led = current(ctx.store)
    e, err = _line_ref(led, about)
    if err:
        return False, err, {}
    if e["type"] != "prediction":
        return False, f"{e['id']} is a {e['type']}, not a prediction.", {}
    if e["status"] not in ("active",):
        return False, _in_force(led, e) or f"{e['id']} is not in force.", {}
    out: Optional[int]
    if outcome is not None:
        if outcome not in (0, 1, 0.0, 1.0) or isinstance(outcome, bool):
            return False, "the outcome is p=1 (it happened) or p=0 (it did not).", {}
        out = int(outcome)
    elif _YES.match(text or ""):
        out = 1
    elif _NO.match(text or ""):
        out = 0
    else:
        return False, 'say whether it happened: p=1 or p=0 (or start the text with "yes" / "no").', {}
    cites, err = parse_cites(ctx, cite)
    if err:
        return False, err, {}
    if not _grounded(cites):
        return False, "an outcome cites where it is shown: cite='document · locator' (or 'user').", {}
    eid = _append(ctx, EV.RESOLVED, {"pred_id": e["id"], "outcome": out, "cites": cites,
                                     "note": re.sub(r"\s+", " ", str(text or "")).strip()[:400] or None})
    p = e["versions"][-1].get("p")
    return True, (f"[{e['id']}] resolved: {'happened' if out else 'did not happen'} "
                  f"(forecast {p:.0%}; Brier {(p - out) ** 2:.3f})."), {"id": e["id"], "event_id": eid}


@_serial
def unresolve_prediction(ctx: Ctx, about: str, why: str) -> Result:
    led = current(ctx.store)
    e, err = _line_ref(led, about)
    if err:
        return False, err, {}
    if e["type"] != "prediction" or not e.get("resolution"):
        return False, f"{e['id']} is not a resolved prediction.", {}
    eid = _append(ctx, EV.RESOLVED, {"pred_id": e["id"], "outcome": None, "cites": [],
                                     "note": str(why or "")[:400] or None})
    return True, f"[{e['id']}] is unresolved again.", {"id": e["id"], "event_id": eid}


@_serial
def drop_line(ctx: Ctx, about: str, reason: str) -> Result:
    led = current(ctx.store)
    e, err = _line_ref(led, about)
    if err:
        return False, err, {}
    err = _in_force(led, e)
    if err:
        return False, err, {}
    reason = re.sub(r"\s+", " ", str(reason or "")).strip()
    if not reason:
        return False, "say why the line no longer holds (it is kept in the history).", {}
    eid = _append(ctx, EV.CLOSED, {"entry_id": e["id"], "how": "retired", "reason": reason[:400],
                                   "origin": ctx.origin})
    return True, f"[{e['id']}] retired (kept in the history).", {"id": e["id"], "event_id": eid}


@_serial
def undo(ctx: Ctx, about: Optional[str] = None) -> Result:
    """Take back the newest ledger op on line `about` (or this actor's newest op)."""
    from .fold import read_events, undone_ops
    evs = read_events(ctx.store)
    killed = undone_ops(evs)
    a = str(about or "").strip().strip("[]")

    def touches(p: Dict[str, Any]) -> bool:
        # cg65 (Minor 8): not `into` — undo on a survivor takes back its own last change, not a
        # consolidation merge of another line into it (name the merged line to undo a merge)
        return a in (p.get("entry_id"), p.get("hyp_id"), p.get("pred_id"), p.get("supersedes"))
    for eid, kind, p in reversed(evs):
        if kind == EV.UNDONE or p.get("op_id") in killed:
            continue
        if a and not touches(p):
            continue
        if not a and p.get("actor") != ctx.actor:
            continue
        uid = _append(ctx, EV.UNDONE, {"target_op": p["op_id"]})
        what = p.get("entry_id") or p.get("hyp_id") or p.get("pred_id") or "setting"
        return True, f"undid the last change to {what} ({kind}, {(p.get('at') or '')[:16]}).", \
            {"undone_op": p["op_id"], "event_id": uid}
    return False, "nothing to undo" + (f" on {a}" if a else "") + ".", {}


@_serial
def redo(ctx: Ctx, about: Optional[str] = None) -> Result:
    """cg65 (I4): take back the newest EFFECTIVE undo (on line `about`, or this actor's newest) —
    the change it undid is back. An undo is itself an op, so a redo is an undo of that undo."""
    from .fold import read_events, undone_ops
    evs = read_events(ctx.store)
    killed = undone_ops(evs)
    by_op = {p.get("op_id"): (k, p) for _e, k, p in evs if isinstance(p, dict)}
    a = str(about or "").strip().strip("[]")
    for _eid, kind, p in reversed(evs):
        if kind != EV.UNDONE or p.get("op_id") in killed:
            continue
        tk, tp = by_op.get(p.get("target_op"), (None, {}))
        if tk is None:
            continue
        if a and a not in (tp.get("entry_id"), tp.get("hyp_id"), tp.get("pred_id"), tp.get("supersedes")):
            continue
        if not a and p.get("actor") != ctx.actor:
            continue
        uid = _append(ctx, EV.UNDONE, {"target_op": p["op_id"]})
        what = tp.get("entry_id") or tp.get("hyp_id") or tp.get("pred_id") or "setting"
        return True, f"redid the change to {what} ({tk}, {(tp.get('at') or '')[:16]}).", \
            {"redone_op": tp.get("op_id"), "event_id": uid}
    return False, "nothing to redo" + (f" on {a}" if a else "") + ".", {}


@_serial
def set_share(ctx: Ctx, on: bool) -> Result:
    eid = _append(ctx, EV.SETTING, {"share_lessons": bool(on)})
    return True, ("lessons from this memory are now shared with your other memories that share "
                  "theirs" if on else "lessons from this memory are no longer shared"), {"event_id": eid}


def record(ctx: Ctx, kind: str, text: str, *, about: Optional[str] = None, cite: Any = None,
           project: Optional[str] = None, p: Optional[float] = None, by: Optional[str] = None) -> Result:
    """The one dispatcher behind `remember(kind=...)`."""
    with _locked(ctx):
        return _record(ctx, kind, text, about=about, cite=cite, project=project, p=p, by=by)


def _record(ctx: Ctx, kind: str, text: str, *, about: Optional[str] = None, cite: Any = None,
            project: Optional[str] = None, p: Optional[float] = None, by: Optional[str] = None) -> Result:
    k = str(kind or "").strip().lower()
    if k in ("answer", "answered"):
        return add_line(ctx, "conclusion", text, about=about, cite=cite, project=project)
    if k in EV.TYPES:
        return add_line(ctx, k, text, about=about, cite=cite, project=project, p=p, by=by)
    if k in ("for", "against", "support", "supports", "refutes"):
        d = "for" if k in ("for", "support", "supports") else "against"
        return add_evidence(ctx, d, about, text, cite)
    if k in ("verdict", "status"):
        return set_verdict(ctx, about, text, p)
    if k in ("outcome", "resolve", "resolved"):
        return resolve_prediction(ctx, about, text, cite, p)
    if k in ("drop", "retire"):
        return drop_line(ctx, about, text)
    if k == "undo":
        return undo(ctx, about)
    if k == "redo":
        return redo(ctx, about)
    return False, (f"unknown kind {kind!r}: note, {', '.join(EV.TYPES)}, answer, for, against, "
                   f"verdict, outcome, drop, undo or redo."), {}
