"""REST routes for the memory's subject (CanonGraph 2.6) — thin: parse, gate, hand to the modules.

    GET  /api/v1/subject                 the subject (confirmed or inferred), its candidate other
                                         names, the alternatives, the weak links         read
    POST /api/v1/subject                 {subject, forms: [...]} — a person confirms     ADMIN
    POST /api/v1/subject/undo            take the confirmation back                      ADMIN
    POST /api/v1/subject/links/remove    {entity_id} | {all: true} — weak links          writer

Confirming re-decides the whole memory's graph (forms fold into the subject, documents anchor on
it), so it is a memory-admin act like "Rebuild graph". Not an MCP tool: which company a folder is
about is a person's statement (like a spot-check answer), not an agent's.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
import threading
import time
from typing import Any, Dict, List, Optional

from . import subject as _subj, subject_links as _sl

logger = logging.getLogger(__name__)
_FLIGHT_LOCK = threading.Lock()


def _ranked(docs, orgs, by_doc, n: int = 5) -> List[Dict[str, Any]]:
    """Organizations ranked the way `subject.infer` scores them (3 per titled document, 1 per
    mentioning document) — the alternatives the prompt offers under "Not this company?"."""
    titled = _subj.titled_counts([_subj.title_region(d.get("source"), d.get("text") or "")
                                  for d in docs], orgs)
    mentioned = _subj.mentioned_counts(docs, orgs, by_doc)
    score = {}
    for eid in orgs:
        t, m = titled.get(eid, 0), mentioned.get(eid, 0)
        if t or m:
            score[eid] = (3 * t + m, t, m)
    top = sorted(score.items(), key=lambda kv: (-kv[1][0], kv[0]))[:n]
    return [{"entity_id": eid, "name": list(orgs[eid])[0], "score": sc[0],
             "titled_documents": sc[1], "mentioned_documents": sc[2]} for eid, sc in top]


# cg76 — GET /subject never waits behind a whole-memory computation. The status is cached per
# memory at the log head; while an import moves the head every few seconds the cache is always one
# head behind, and recomputing it (the linker scans every document) inside the request is what made
# the card time out. Now one background computation per memory runs at a time (single flight, at
# most one per MIN_GAP seconds); a request waits for it only briefly (FRESH_WAIT) and otherwise
# serves the last view with the cheap, always-current fields (the confirmation, `applying`)
# overlaid and `stale: true`.
FRESH_WAIT = 0.8        # seconds a request waits for a recomputation when it has a cached view
FIRST_WAIT = 1.5        # ... and when it has none (then it answers `computing`, the app asks again)
MIN_GAP = 5.0           # seconds between two recomputations of one memory


class _Flight:
    def __init__(self, head: int):
        self.head = head
        self.done = threading.Event()
        self.result: Optional[Dict[str, Any]] = None
        self.finished = 0.0


def _kick(S, s, head: int) -> Optional[_Flight]:
    """Start the (single) background computation for `head`, or return the one already running."""
    with _FLIGHT_LOCK:
        fl = getattr(s, "_cg_subject_flight", None)
        if fl is not None and not fl.done.is_set():
            return fl
        if fl is not None and fl.finished and time.monotonic() - fl.finished < MIN_GAP \
                and getattr(s, "_cg_subject_status", None) is not None:
            return None                  # computed a moment ago: serve it, look again soon
        fl = _Flight(head)
        try:
            s._cg_subject_flight = fl
        except AttributeError:  # pragma: no cover
            pass

    def run():
        from . import bgpriority
        bgpriority.never_create()       # cg277
        try:
            out = _status(S, s)
            fl.result = out
            try:
                s._cg_subject_status = (head, out)
            except AttributeError:  # pragma: no cover
                pass
        except Exception:  # noqa: BLE001
            logger.warning("subject status computation failed", exc_info=True)
        finally:
            fl.finished = time.monotonic()
            fl.done.set()
    ctx = contextvars.copy_context()          # the request's bound memory follows the computation
    threading.Thread(target=ctx.run, args=(run,), name="cg-subject-status", daemon=True).start()
    return fl


def _overlay(S, s, out: Dict[str, Any], stale: bool) -> Dict[str, Any]:
    """`out` with the fields that are cheap and must never lag: the confirmation (so a click shows
    at once), whether its projection is still being applied, and whether the view is stale."""
    o = dict(out)
    cur = _sl.confirmation(s)
    if stale:
        if cur is not None:
            o.update(state="confirmed", forms=list(cur.get("forms") or []),
                     confirmed_by=cur.get("actor"), confirmed_at=cur.get("at"))
            try:
                sid = s.find_endpoint_id(cur.get("entity_type") or "organization", cur["subject"])
            except Exception:  # noqa: BLE001
                sid = None
            o["subject"] = {"entity_id": sid or (o.get("subject") or {}).get("entity_id"),
                            "name": cur["subject"]}
        elif o.get("state") == "confirmed":
            o.update(state="inferred" if o.get("subject") else "none", forms=[])
            for k in ("confirmed_by", "confirmed_at"):
                o.pop(k, None)
    o["applying"] = bool(_sl.applying(S) or S._subject_refresh_pending())
    o["stale"] = bool(stale)
    return o


def status(S) -> Dict[str, Any]:
    """`{state: none|inferred|confirmed|computing, subject?, forms, candidates, alternatives,
    weak_links, applying, stale, confirmed_by?, confirmed_at?}` — cached per memory at the log
    head (the linker scan over every document is the cost; see the cg76 note above)."""
    s = S._store()
    head = s.head_event_id()
    cached = getattr(s, "_cg_subject_status", None)
    if cached is not None and cached[0] == head:
        return _overlay(S, s, cached[1], False)
    fl = _kick(S, s, head)
    if fl is not None:
        fl.done.wait(FRESH_WAIT if cached is not None else FIRST_WAIT)
    cached = getattr(s, "_cg_subject_status", None)
    if cached is None:
        return _overlay(S, s, {"state": "computing", "candidates": [], "alternatives": [],
                               "forms": [], "weak_links": 0}, False)
    return _overlay(S, s, cached[1], cached[0] != s.head_event_id())


def signature(S, s) -> Optional[str]:
    """cg261 - a cheap fingerprint of everything the status computation READS: the nodes (id, type,
    name, properties, demoted), the identifiers that name them (natural keys, aliases, merges),
    the documents (id, source, demoted flag, text length, every version's content hash and the
    newest `document` event, which is how a body replaced without a version shows) and
    the topology's entity types and resolution keys. It does NOT include the log head: an import
    that read a figure, made a proposal or recorded a call moves the head and changes none of
    these. `None` when the store cannot be read this way (then nothing is reused)."""
    try:
        h = hashlib.blake2b(digest_size=16)
        for sql in (
                "SELECT entity_id, entity_type, natural_key, properties, demoted FROM entity "
                "ORDER BY entity_id",
                "SELECT entity_type, source, source_id, entity_id FROM entity_identifier "
                "ORDER BY entity_type, source, source_id, entity_id",
                "SELECT doc_id, source, demoted, LENGTH(CAST(text AS BLOB)) AS n FROM document "
                "ORDER BY doc_id",
                "SELECT doc_id, ordinal, content_sha256 FROM document_version "
                "ORDER BY doc_id, ordinal",
                # cg264: a bare `document` event (a batched ingest, a team-sync import) replaces a
                # body with no version row, so length + version hashes cannot see a same-length
                # new body; the newest document event can (the (kind, ...) index answers it)
                "SELECT MAX(event_id) AS m FROM event_log WHERE kind = 'document'"):
            h.update(sql[:24].encode())
            for r in s.query(sql):
                h.update(repr(tuple(r.values())).encode("utf-8", "replace"))
        topo = S._topo()
        h.update(repr(sorted((str(getattr(e, "key", "")), bool(getattr(e, "retired", False)))
                             for e in getattr(topo, "entities", []) or [])).encode())
        h.update(repr(sorted((k, list(v)) for k, v in (getattr(s, "resolution", None) or {}).items()
                             )).encode())
        return h.hexdigest()
    except Exception:  # noqa: BLE001
        return None


def _status(S, s) -> Dict[str, Any]:
    """The status, reusing the last one when nothing it reads has changed (`signature`) and the
    confirmation is the same event; the weak-link count (the one field that also follows the
    relationships and link events) is always read fresh."""
    sig = signature(S, s)
    key = None
    if sig is not None:
        cur = _sl.confirmation(s)
        key = (sig, cur.get("event_id") if cur else None)
        prior = getattr(s, "_cg_subject_sig_cache", None)
        if prior is not None and prior[0] == key:
            out = dict(prior[1])
            if out.get("subject"):
                out["weak_links"] = len(_sl.weak_links(s))
            return out
    out = _compute(S, s)
    # cg264: the computation reads the store after the signature did. If anything changed in
    # between, `out` may describe a later state than `key` - and a later change back (a document
    # redacted again) would bring `key` back with `out` still counting it. Cache only when the
    # signature is the same after the computation as before it.
    if key is not None and signature(S, s) != sig:
        key = None
    if key is not None:
        try:
            s._cg_subject_sig_cache = (key, dict(out))
        except AttributeError:  # pragma: no cover
            pass
    return out


def _compute(S, s) -> Dict[str, Any]:
    cur = _sl.confirmation(s)
    inp = S._subject_inputs()
    if "skipped" in inp:
        return {"state": "none", "reason": inp["skipped"], "candidates": [], "alternatives": [],
                "forms": [], "weak_links": 0}
    orgs, docs, by_doc, ents = inp["orgs"], inp["docs"], inp["by_doc"], inp["ents"]
    subj = _sl.pass_subject(s, orgs) if cur else None
    state = "confirmed" if subj else "none"
    if subj is None:
        subj = _subj.infer(docs, orgs, by_doc, inp.get("family"))
        state = "inferred" if subj else "none"
    alternatives = _ranked(docs, orgs, by_doc)
    out: Dict[str, Any] = {"state": state, "alternatives": alternatives, "forms": [],
                           "candidates": [], "weak_links": 0, "documents": len(docs)}
    if subj is None:
        return out
    sid, name = subj["entity_id"], subj["name"]
    out["subject"] = {"entity_id": sid, "name": name}
    if cur:
        out.update(forms=list(cur.get("forms") or []), confirmed_by=cur.get("actor"),
                   confirmed_at=cur.get("at"))
    org_rows = {eid: {"name": forms[0], "forms": list(forms)} for eid, forms in orgs.items()}
    names = {eid: {"name": e["name"], "type": e["type"]} for eid, e in ents.items()
             if not e["demoted"]}
    cands = _sl.candidate_forms(name, org_rows, docs, names, by_doc, subject_id=sid)
    confirmed = {f.casefold() for f in out["forms"]}
    for c in cands:
        c["confirmed"] = c["form"].casefold() in confirmed
    # a confirmed form that is no longer offered (merged away, or typed by the person) stays listed
    offered = {c["form"].casefold() for c in cands}
    for f in out["forms"]:
        if f.casefold() not in offered:
            cands.append({"form": f, "kind": "added", "suggested": True, "confirmed": True,
                          "why": "confirmed"})
    out["candidates"] = cands
    out["weak_links"] = len(_sl.weak_links(s))
    return out


def _admin(verb: str) -> None:
    from .server import _memory_admin_gate
    _memory_admin_gate(verb)


def _writer() -> None:
    from .server import _RestError, _read_only, _require_write_role
    if _read_only():
        raise _RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    _require_write_role()


async def rest_subject(request):
    from starlette.responses import JSONResponse
    from . import server as S
    if request.method == "GET":
        return JSONResponse(await asyncio.to_thread(status, S))
    _admin("confirm the memory's subject")
    body = await S._rest_body(request)
    subject = body.get("subject")
    forms = body.get("forms") or []
    if not isinstance(subject, str) or not subject.strip():
        raise S._RestError(400, "subject (a non-empty string) is required")
    if not isinstance(forms, list) or not all(isinstance(f, str) for f in forms):
        raise S._RestError(400, "forms must be a list of strings")

    def run():
        # cg76: the log append only (the lock is held for a few statements); the projection catches
        # up in the background refresh, and the answer says `applying`
        out = _sl.record(S, subject, forms, S._actor())
        pending = None
        if out.pop("deferred", False):
            pending = {"subject": subject, "forms": forms, "actor": S._actor()}
        out["refresh"] = S._schedule_subject_refresh(pending)
        return out
    try:
        out = await asyncio.to_thread(run)
    except ValueError as exc:
        raise S._RestError(400, str(exc))
    return JSONResponse(out)


async def rest_subject_undo(request):
    from starlette.responses import JSONResponse
    from . import server as S
    _admin("undo the memory's subject")

    def run():
        out = _sl.unconfirm_record(S, S._actor())
        if out.get("undone"):
            out["refresh"] = S._schedule_subject_refresh()
        return out
    return JSONResponse(await asyncio.to_thread(run))


async def rest_links_remove(request):
    from starlette.responses import JSONResponse
    from . import server as S
    _writer()
    body = await S._rest_body(request)
    ids: Optional[List[str]]
    if body.get("all") is True:
        ids = None
    elif isinstance(body.get("entity_id"), str) and body["entity_id"]:
        ids = [body["entity_id"]]
    else:
        raise S._RestError(400, "entity_id (a string) or all: true is required")
    return JSONResponse(await asyncio.to_thread(_sl.remove_links, S, S._actor(), ids))


def routes():
    from starlette.routing import Route
    return [
        Route("/v1/subject", rest_subject, methods=["GET", "POST"]),
        Route("/v1/subject/undo", rest_subject_undo, methods=["POST"]),
        Route("/v1/subject/links/remove", rest_links_remove, methods=["POST"]),
    ]
