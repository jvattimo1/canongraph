"""cg64 — the PROJECT LEDGER's event kinds: session continuity (conclusions, decisions, preferences,
corrections, open questions, cross-project lessons), hypotheses with cited evidence, and recorded
predictions with their resolutions.

Every kind is read straight off the log (materializes=False / apply=None, like `document_dated` or
`conflict_resolved`): `ledger.fold` folds them, so a full replay and an incremental apply agree by
construction and a `rebuild` never changes the ledger. None is a marker and none forces a full
replay. Every payload carries:

    op_id    a content hash minted at write time; an undo names the op it takes back (event ids
             are local to one machine's log, an op id travels with the payload through team sync)
    actor    who wrote it ("assistant", the person, "consolidation")
    at       ISO timestamp IN THE PAYLOAD (replay, export and sync carry the same bytes)

Kinds:

    ledger_entry         one version of a ledger line
        {op_id, entry_id, type, text, project?, cites[], actor, at, session?, origin,
         version_of?: entry_id   (a new version of that line: same id, the old text kept as history)
         supersedes?: entry_id   (a NEW line that replaces another, e.g. an answer to a question or a
                                   correction of a conclusion; the old line is kept, marked superseded)
         p?: 0..1, by?: str      (predictions: the probability and the resolution date)
         confidence?: 0..1, tags?: [str]}
    ledger_entry_closed  a line retired (with a reason) or merged into another by consolidation
        {op_id, entry_id, how: retired|merged, reason, into?, actor, at, origin}
    hypothesis_evidence  one cited piece of evidence for or against a hypothesis
        {op_id, hyp_id, evidence_id, direction: for|against, text, cites[>=1], actor, at}
    hypothesis_status    open / supported / refuted / retired; supported needs evidence FOR and refuted
                         evidence AGAINST already recorded (checked at the write AND in the fold)
        {op_id, hyp_id, status, reason, evidence_ids[], confidence?, actor, at}
    prediction_resolved  the outcome of a prediction, cited (outcome null = back to unresolved)
        {op_id, pred_id, outcome: 0|1|null, cites[], note?, actor, at}
    ledger_undone        takes back one earlier ledger op (an undo of an undo restores it)
        {op_id, target_op, actor, at}
    ledger_setting       per-memory settings: share_lessons (opt-in cross-memory "how we work")
        {op_id, share_lessons: bool, actor, at}

A citation is {doc_id, loc?, quote?, version?} (a document, a page / sheet cell / call minute),
{user: true, session} ("the user said it in session S") or {session} (the agent's own work in that
session — allowed for a hypothesis or a forecast, never enough for a conclusion). Lines written by consolidation or a model
must carry one (`origin` consolidation|model) — an uncited model line is refused here and ignored by
the fold.

PRIVACY: `redaction_plan` scrubs every ledger LINE a redacted document reached (any of its events
cites or names it; lines that replace such a line without a source of their own) — the text,
reason, note and quotes of every event on it go, the line's id and supersession links stay (so a forgotten source
does not resurrect the line it replaced) — wired into both backends' `redact_document`, which an
origin `purge` drives too.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..backends.kinds import KindHandler, register

ENTRY = "ledger_entry"
CLOSED = "ledger_entry_closed"
EVIDENCE = "hypothesis_evidence"
STATUS = "hypothesis_status"
RESOLVED = "prediction_resolved"
UNDONE = "ledger_undone"
SETTING = "ledger_setting"
LEDGER_KINDS = (ENTRY, CLOSED, EVIDENCE, STATUS, RESOLVED, UNDONE, SETTING)

# line types, with the id letter each gets
TYPES = {"conclusion": "c", "decision": "d", "preference": "u", "correction": "x",
         "question": "q", "lesson": "l", "hypothesis": "h", "prediction": "p"}
ORIGINS = ("agent", "user", "consolidation", "model")
STATUSES = ("open", "supported", "refuted", "retired")
ENTRY_ID = re.compile(r"^[a-z][0-9a-f]{4,16}$")
EVIDENCE_ID = re.compile(r"^e[0-9a-f]{4,16}$")


def _str(p: Dict, f: str, kind: str) -> None:
    v = p.get(f)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{kind} event requires payload.{f} (a non-empty string)")


def _common(p: Any, kind: str) -> Dict:
    if not isinstance(p, dict):
        raise ValueError(f"{kind} payload must be an object")
    for f in ("op_id", "actor", "at"):
        _str(p, f, kind)
    return p


def _prob(v: Any, what: str) -> None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= float(v) <= 1.0:
        raise ValueError(f"{what} must be a number between 0 and 1")


def validate_cite(c: Any) -> None:
    if not isinstance(c, dict):
        raise ValueError("a ledger citation must be an object")
    if c.get("user") or ("session" in c and "doc_id" not in c):
        # {user: true, session}: the user said it in that session; {session}: the agent's own
        # work in that session (a hypothesis, a forecast) — never enough for a conclusion
        if not isinstance(c.get("session"), str) or not c["session"]:
            raise ValueError("a session citation names the session")
        return
    if not isinstance(c.get("doc_id"), str) or not c["doc_id"].strip():
        raise ValueError("a ledger citation names a doc_id (or is {user: true, session})")
    for f in ("loc", "quote", "version"):
        if f in c and c[f] is not None and not isinstance(c[f], str):
            raise ValueError(f"citation.{f} must be a string")


def _cites(p: Dict, kind: str, need: bool) -> None:
    cs = p.get("cites", [])
    if not isinstance(cs, list):
        raise ValueError(f"{kind} payload.cites must be a list")
    for c in cs:
        validate_cite(c)
    if need and not cs and not p.get("redacted"):
        raise ValueError(f"{kind} needs at least one citation (a document locator or 'user')")


def _validate_entry(store, entity_type, entity_key, p) -> None:
    _common(p, ENTRY)
    if not isinstance(p.get("entry_id"), str) or not ENTRY_ID.match(p["entry_id"]):
        raise ValueError("ledger_entry payload.entry_id must look like 'c1a2b'")
    if p.get("type") not in TYPES:
        raise ValueError(f"ledger_entry payload.type must be one of {sorted(TYPES)}")
    if p["entry_id"][0] != TYPES[p["type"]]:
        raise ValueError("ledger_entry payload.entry_id's letter does not match its type")
    if not p.get("redacted"):
        _str(p, "text", ENTRY)
    origin = p.get("origin", "agent")
    if origin not in ORIGINS:
        raise ValueError(f"ledger_entry payload.origin must be one of {ORIGINS}")
    # model / consolidation lines must carry a citation; a conclusion is always cited
    _cites(p, ENTRY, need=origin in ("consolidation", "model") or p["type"] == "conclusion")
    if p["type"] == "conclusion" and not p.get("redacted") and not any(
            c.get("doc_id") or c.get("user") for c in p.get("cites") or []):
        raise ValueError("a conclusion cites a document or what the user said")
    for f in ("version_of", "supersedes"):
        if p.get(f) is not None and (not isinstance(p[f], str) or not ENTRY_ID.match(p[f])):
            raise ValueError(f"ledger_entry payload.{f} must be a ledger line id")
    if p.get("version_of") and p.get("supersedes"):
        raise ValueError("a ledger line is either a new version (version_of) or a replacement "
                         "(supersedes), not both")
    if p.get("version_of") and p["version_of"] != p["entry_id"]:
        raise ValueError("a new version keeps the line's id (version_of == entry_id)")
    if p["type"] == "prediction":
        if "p" not in p:
            raise ValueError("a prediction carries its probability p (0..1)")
        _prob(p["p"], "prediction p")
    elif p.get("p") is not None:
        raise ValueError("only a prediction carries p")
    if p.get("confidence") is not None:
        _prob(p["confidence"], "confidence")
    if p.get("by") is not None and not isinstance(p["by"], str):
        raise ValueError("ledger_entry payload.by must be a string (a date or a quarter)")
    if p.get("project") is not None and not isinstance(p["project"], str):
        raise ValueError("ledger_entry payload.project must be a string")
    if p.get("tags") is not None and (not isinstance(p["tags"], list)
                                      or not all(isinstance(t, str) for t in p["tags"])):
        raise ValueError("ledger_entry payload.tags must be a list of strings")


def _validate_closed(store, entity_type, entity_key, p) -> None:
    _common(p, CLOSED)
    if not isinstance(p.get("entry_id"), str) or not ENTRY_ID.match(p["entry_id"]):
        raise ValueError("ledger_entry_closed payload.entry_id must be a ledger line id")
    if p.get("how") not in ("retired", "merged"):
        raise ValueError("ledger_entry_closed payload.how must be retired|merged")
    if not p.get("redacted"):
        _str(p, "reason", CLOSED)
    if p["how"] == "merged" and (not isinstance(p.get("into"), str) or not ENTRY_ID.match(p["into"])):
        raise ValueError("a merge names the line it was merged into")
    if p.get("origin", "agent") not in ORIGINS:
        raise ValueError(f"ledger_entry_closed payload.origin must be one of {ORIGINS}")


def _validate_evidence(store, entity_type, entity_key, p) -> None:
    _common(p, EVIDENCE)
    if not isinstance(p.get("hyp_id"), str) or not re.match(r"^h[0-9a-f]{4,16}$", p["hyp_id"]):
        raise ValueError("hypothesis_evidence payload.hyp_id must be a hypothesis id (h...)")
    if not isinstance(p.get("evidence_id"), str) or not EVIDENCE_ID.match(p["evidence_id"]):
        raise ValueError("hypothesis_evidence payload.evidence_id must look like 'e1a2b'")
    if p.get("direction") not in ("for", "against"):
        raise ValueError("hypothesis_evidence payload.direction must be for|against")
    if not p.get("redacted"):
        _str(p, "text", EVIDENCE)
    _cites(p, EVIDENCE, need=True)


def _validate_status(store, entity_type, entity_key, p) -> None:
    _common(p, STATUS)
    if not isinstance(p.get("hyp_id"), str) or not re.match(r"^h[0-9a-f]{4,16}$", p["hyp_id"]):
        raise ValueError("hypothesis_status payload.hyp_id must be a hypothesis id (h...)")
    if p.get("status") not in STATUSES:
        raise ValueError(f"hypothesis_status payload.status must be one of {STATUSES}")
    if not p.get("redacted"):
        _str(p, "reason", STATUS)
    ev = p.get("evidence_ids", [])
    if not isinstance(ev, list) or not all(isinstance(x, str) for x in ev):
        raise ValueError("hypothesis_status payload.evidence_ids must be a list of evidence ids")
    if p["status"] in ("supported", "refuted") and not ev:
        raise ValueError(f"a hypothesis is marked {p['status']} only on recorded evidence "
                         "(evidence_ids)")
    if p.get("confidence") is not None:
        _prob(p["confidence"], "confidence")


def _validate_resolved(store, entity_type, entity_key, p) -> None:
    _common(p, RESOLVED)
    if not isinstance(p.get("pred_id"), str) or not re.match(r"^p[0-9a-f]{4,16}$", p["pred_id"]):
        raise ValueError("prediction_resolved payload.pred_id must be a prediction id (p...)")
    if "outcome" not in p or p["outcome"] not in (0, 1, None) or isinstance(p["outcome"], bool):
        raise ValueError("prediction_resolved payload.outcome must be 1 (happened), 0 (did not) "
                         "or null (unresolved again)")
    _cites(p, RESOLVED, need=p["outcome"] is not None)


def _validate_undone(store, entity_type, entity_key, p) -> None:
    _common(p, UNDONE)
    _str(p, "target_op", UNDONE)


def _validate_setting(store, entity_type, entity_key, p) -> None:
    _common(p, SETTING)
    if not isinstance(p.get("share_lessons"), bool):
        raise ValueError("ledger_setting payload.share_lessons must be true or false")


for _kind, _fn in ((ENTRY, _validate_entry), (CLOSED, _validate_closed),
                   (EVIDENCE, _validate_evidence), (STATUS, _validate_status),
                   (RESOLVED, _validate_resolved), (UNDONE, _validate_undone),
                   (SETTING, _validate_setting)):
    register(KindHandler(_kind, _fn, is_marker=False, forces_full_replay=False,
                         materializes=False))


# ── privacy: what a document's redaction does to the ledger ─────────────────────────────────

_CONTENT_FIELDS = ("text", "reason", "note")


def _names_doc(p: Dict, doc_id: str) -> bool:
    for c in p.get("cites") or []:
        if isinstance(c, dict) and c.get("doc_id") == doc_id:
            return True
    for f in _CONTENT_FIELDS:
        v = p.get(f)
        if isinstance(v, str) and doc_id and doc_id in v:
            return True
    return False


def scrub(p: Dict, doc_id: str) -> Dict:
    """The payload with everything a redacted document could have put in it removed: the text /
    reason / note (a paraphrase of a forgotten document is not kept), every citation of that
    document, and quotes. Ids, types, dates, probabilities, outcomes and links stay."""
    out = dict(p)
    for f in _CONTENT_FIELDS:
        if f in out:
            out[f] = ""
    out["cites"] = [c for c in (p.get("cites") or [])
                    if not (isinstance(c, dict) and c.get("doc_id") == doc_id)]
    out["cites"] = [{k: v for k, v in c.items() if k != "quote"} for c in out["cites"]]
    out.pop("tags", None)
    out["redacted"] = True
    return out


def _line_of(kind: str, p: Dict) -> Optional[str]:
    """The ledger line an event belongs to (an entry's versions and close, a hypothesis's evidence
    and verdicts, a prediction's outcomes)."""
    if kind in (ENTRY, CLOSED):
        return p.get("entry_id")
    if kind in (EVIDENCE, STATUS):
        return p.get("hyp_id")
    if kind == RESOLVED:
        return p.get("pred_id")
    return None


def _grounded_elsewhere(p: Dict, doc_id: str) -> bool:
    return any(isinstance(c, dict) and ((c.get("doc_id") and c.get("doc_id") != doc_id) or c.get("user"))
               for c in p.get("cites") or [])


def tainted_lines(doc_id: str, rows: List[Tuple[int, str, Dict]]) -> set:
    """cg65 (I2): the ledger LINES a document reached. A line is tainted when any of its events
    cites or names the document — then every event on it goes (its other versions, evidence,
    verdict reasons that carry no citation of their own, outcome notes, the close reason): a v2
    written from the deck without re-citing it is still the deck. Lineage: a line that REPLACES a
    tainted line is tainted too unless it stands on its own (it cites another document or the
    user) — an answer written from the forgotten document is a copy of it."""
    if not doc_id:
        return set()
    bad = {_line_of(k, p) for _e, k, p in rows
           if k in LEDGER_KINDS and isinstance(p, dict) and _names_doc(p, doc_id)} - {None}
    sup: Dict[str, List[Tuple[str, Dict]]] = {}
    for _e, k, p in rows:
        if k == ENTRY and isinstance(p, dict) and p.get("supersedes"):
            sup.setdefault(p["supersedes"], []).append((p["entry_id"], p))
    grew = True
    while grew:
        grew = False
        for old in list(bad):
            for new, p in sup.get(old, []):
                if new not in bad and not _grounded_elsewhere(p, doc_id):
                    bad.add(new)
                    grew = True
    return bad


def redaction_plan(doc_id: str, rows: Iterable[Tuple[int, str, Dict]]) -> Dict[int, Dict]:
    """{event_id: scrubbed payload} for every ledger event on a line the document reached
    (`tainted_lines`). `rows` are (event_id, kind, payload) of the ledger kinds; pure, shared by
    both backends."""
    rows = [(e, k, p) for e, k, p in rows if k in LEDGER_KINDS and isinstance(p, dict)]
    bad = tainted_lines(doc_id, rows)
    out: Dict[int, Dict] = {}
    for eid, kind, p in rows:
        if _names_doc(p, doc_id) or (_line_of(kind, p) in bad and _has_content(p)):
            out[eid] = scrub(p, doc_id)
    return out


def _has_content(p: Dict) -> bool:
    return any(p.get(f) for f in _CONTENT_FIELDS) or any(
        isinstance(c, dict) and c.get("quote") for c in p.get("cites") or []) or bool(p.get("tags"))


def purge_plan(filt: Dict[str, str], rows: Iterable[Tuple[int, str, Dict]]) -> Dict[int, Dict]:
    """{event_id: scrubbed payload} for an origin `purge` (server._purge_apply): the ledger events
    in that origin's footprint — their `_prov` carries every actor / schema_version field of the
    filter, and, when the filter names a source_doc_id, they are on a line that document reached
    (`tainted_lines`: ledger events have no source document of their own, a line citing it is what
    came from it). An already-redacted payload is scrubbed again when it still carries something
    (cg65 Minor 7: another document's citation after an actor purge)."""
    prov_f = {k: v for k, v in filt.items() if k != "source_doc_id"}
    doc = filt.get("source_doc_id")
    rows = [(e, k, p) for e, k, p in rows if k in LEDGER_KINDS and isinstance(p, dict)]
    bad = tainted_lines(doc, rows) if doc else set()
    out: Dict[int, Dict] = {}
    for eid, kind, p in rows:
        prov = p.get("_prov") or {}
        if prov_f and not all(prov.get(k) == v for k, v in prov_f.items()):
            continue
        if doc and not (_names_doc(p, doc) or _line_of(kind, p) in bad):
            continue
        if not _has_content(p) and not (p.get("cites") and (not doc or _names_doc(p, doc))):
            continue                         # nothing to scrub (an undo, a setting, done before)
        sc = scrub(p, doc or "")
        if not doc:
            sc["cites"] = []
        if sc == p:
            continue
        out[eid] = sc
    return out


def kinds_sql_list() -> str:
    return ", ".join(f"'{k}'" for k in LEDGER_KINDS)


def cite_docs(p: Dict) -> List[str]:
    return [c["doc_id"] for c in p.get("cites") or [] if isinstance(c, dict) and c.get("doc_id")]


def entry_letter(t: str) -> Optional[str]:
    return TYPES.get(t)
