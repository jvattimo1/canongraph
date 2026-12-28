"""Graph 2.0 K1 / G2 — SOURCE AUTHORITY: which kind of document wins when two disagree.

A per-memory ranked order of SOURCE CLASSES (audited accounts, management accounts, board pack …).
When two sources of DIFFERENT authority disagree about the same slot, and their period and basis
match, the higher one is current and the disagreement is "resolved by authority" — visible, one
click to undo — unless the gap is MATERIAL (financial figures more than `material_gap` apart):
then it is a genuine contradiction for the person.

  source_class(name, lead, doc_type)   the class a document belongs to (name / title cues first,
                                       then its document type), or None (no authority claim)
  setting(store)                       {order, material_gap, basis: default|user, kind,
                                        set_by?, set_at?} — the last `source_authority_set`
                                        event, else the default for the memory's kind
  set_event(order, gap, actor)         a person's change (an event; `reset` goes back to the
                                        default)
  DocInfo(store)                       per document: name, as-of, the period it covers, its
                                       class, its name's core and period words, its titled
                                       subject — read lazily, cached per log signature

Defaults (adjustable in Settings → Project → Source authority):
  data room   audited accounts > management accounts > board pack > due-diligence report >
              financial model > HR records > CRM export > deck / marketing > email > notes
  deal flow   IC memo / decision > email > meeting notes > CRM export > teaser / CIM

The setting is an EVENT (replay == incremental); the classification it drives is DERIVED from
the log on every read (conflicts/classify.py), so changing the order re-classifies everything.
"""
from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

KIND = "source_authority_set"

CLASSES: Tuple[Tuple[str, str], ...] = (
    ("audited_accounts", "Audited accounts / annual report"),
    ("management_accounts", "Management accounts"),
    ("board_pack", "Board pack"),
    ("dd_report", "Due-diligence report"),
    ("financial_model", "Financial model / forecast"),
    ("hr_records", "HR records / census / org chart"),
    ("contract", "Contract / legal agreement"),
    ("ic_memo", "IC memo / decision"),
    ("email", "Email"),
    ("meeting_notes", "Meeting notes / transcript"),
    ("crm_export", "CRM / pipeline export"),
    ("teaser", "Teaser / CIM"),
    ("deck", "Deck / marketing"),
    ("advisor_analysis", "Independent analysis (advisor)"),
)
CLASS_KEYS = tuple(k for k, _ in CLASSES)
LABELS = dict(CLASSES)

DEFAULTS: Dict[str, List[str]] = {
    "data_room": ["audited_accounts", "contract", "management_accounts", "board_pack", "dd_report",
                  "financial_model", "hr_records", "crm_export", "deck", "email",
                  "meeting_notes"],
    "deal_flow": ["ic_memo", "email", "meeting_notes", "crm_export", "teaser"],
}
MATERIAL_GAP = 0.05          # > 5 % apart on a financial figure: the person decides

# name / title-line cues, checked IN THIS ORDER (specific before generic)
_CUES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple((k, re.compile(p, re.IGNORECASE)) for k, p in (
    ("audited_accounts", r"\baudited\b|statutory (?:accounts|financial)|annual (?:report|accounts)|"
                         r"financial statements|\bannual return\b"),
    ("management_accounts", r"management accounts|monthly accounts|"
                            r"management information pack|\bmi pack\b"),
    ("ic_memo", r"\bic[ _-]?memo|investment committee|\bic paper\b|\bic approval\b|"
                r"\binvestment memo"),
    ("teaser", r"\bteaser\b|\bcim\b|information memorandum|confidential information memo|"
               r"\bone[- ]pager\b"),
    ("board_pack", r"\bboard (?:pack|papers?|meeting|minutes|report|deck|update)\b"),
    ("meeting_notes", r"\bmeeting\b|\bminutes\b|\bcall notes\b|\btranscript\b|\bnotes\b"),
    ("crm_export", r"\bcrm\b|pipeline export|\bexport\b"),
    ("financial_model", r"\bmodel\b|\bforecasts?\b|\bbudget\b|business plan|\bbus plan\b|"
                        r"\bprojections?\b"),
))
_EMAIL_EXT = {".eml", ".msg", ".emlx", ".mbox"}
_EMAIL_NAME = re.compile(r"^(?:\d{4}-\d\d-\d\d[ _-]+)?(?:re|fw|fwd)[ _:-]", re.IGNORECASE)
_SHEET_EXT = {".xlsx", ".xlsm", ".xls", ".xlsb", ".csv", ".tsv", ".ods", ".numbers"}
_BY_DOCTYPE = {"board_pack": "board_pack", "fdd": "dd_report", "cdd": "dd_report",
               "legal_dd": "dd_report", "dd_report": "dd_report", "financial_model":
               "financial_model", "census": "hr_records", "org_chart": "hr_records",
               "contract": "contract", "advisor_analysis": "advisor_analysis", "transcript": "meeting_notes", "expert_call":
               "meeting_notes", "investor_deck": "deck", "deck": "deck", "collateral": "deck"}


def _ext(name: str) -> str:
    return os.path.splitext(str(name or ""))[1].lower()


def source_class(name: Optional[str], lead: Optional[str] = None,
                 doc_type: Optional[str] = None) -> Optional[str]:
    """The authority class of one document: an email by its form, else the first cue its name
    (or its title line) carries, else its document type. None: it claims no authority."""
    if doc_type == "advisor_analysis":       # a person marked it "our analysis": that wins any cue
        return "advisor_analysis"
    name = str(name or "")
    base = os.path.basename(name)
    if _ext(base) in _EMAIL_EXT or _EMAIL_NAME.search(base):
        return "email"
    from ..doctypes.classify import stem
    st = stem(base)
    first = ""
    for ln in (lead or "").splitlines():
        if ln.strip():
            first = ln.strip()[:120]
            break
    for text in (st, first):
        if not text:
            continue
        for k, rx in _CUES:
            if rx.search(text):
                if k == "crm_export" and _ext(base) not in _SHEET_EXT and doc_type != \
                        "pipeline_export":
                    continue                  # "export" in a memo's name is not a CRM export
                return k
    if doc_type == "pipeline_export":
        return "crm_export" if _ext(base) in _SHEET_EXT else None
    if doc_type == "deal_note":
        return "ic_memo" if re.search(r"\bic\b|committee", st) else None
    return _BY_DOCTYPE.get(doc_type or "")


# ── the three tiers every source falls into (a rule that holds in every memory) ──────────────────
# 3 a RECORD: audited accounts, a contract, a data file / export, a census   — what was written down
# 2 a MANAGEMENT DOCUMENT: a deck, a pack, a model, a memo, a teaser         — what management says
# 1 a CALL, notes or an email: what somebody SAID                            — to be checked
# A figure said on a call NEVER replaces a figure in a document (calls/summary.py, the conflicts
# classifier, search ties, cg.figures, the ledger): it is shown as "said on <date> call by <speaker>"
# and, when it differs, becomes a question to check. This holds whatever order a person sets above.
TIER_OF_CLASS = {"audited_accounts": 3, "contract": 3, "management_accounts": 3, "crm_export": 3,
                 "hr_records": 3,
                 "board_pack": 2, "dd_report": 2, "financial_model": 2, "ic_memo": 2, "teaser": 2,
                 "deck": 2, "advisor_analysis": 2,
                 "email": 1, "meeting_notes": 1}
TIER_NAME = {3: "record (audited accounts, contract or data file)", 2: "management document",
             1: "call, note or email"}


def tier_of(cls: Optional[str], is_call: bool = False) -> int:
    """3 / 2 / 1 (see above). A call is always 1; a document of no known class is a management
    document (2): it claims no authority, but it is not somebody's recollection either."""
    if is_call:
        return 1
    return TIER_OF_CLASS.get(cls or "", 2)


def source_kind(name: Optional[str], lead: Optional[str] = None, doc_type: Optional[str] = None,
                is_call: bool = False) -> Dict[str, Any]:
    cls = "meeting_notes" if is_call else source_class(name, lead, doc_type)
    t = tier_of(cls, is_call)
    return {"class": cls, "tier": t, "kind": "call" if is_call else (LABELS.get(cls or "") or TIER_NAME[t]),
            "tier_name": TIER_NAME[t]}


_CALL_SQL = "(extraction_meta LIKE '%\"call\": {%' OR extraction_meta LIKE '%\"call\":{%')"


def doc_kinds(store, doc_ids=None) -> Dict[str, Dict[str, Any]]:
    """{doc_id: source_kind} for the memory's live documents (or just `doc_ids`). Cached per log
    signature when asked for all."""
    ids = list(doc_ids) if doc_ids is not None else None
    try:
        sig = store.log_signature() if (ids is None and hasattr(store, "log_signature")) else None
    except Exception:  # noqa: BLE001
        sig = None
    hit = getattr(store, "_tier_kinds", None) if ids is None else None
    if sig is not None and hit is not None and hit[0] == sig:
        return hit[1]
    if ids is None and sig is not None:
        # cg156: one compute at a time; callers that missed together share it
        from .. import lastgood
        return lastgood.flight(store, "doc_kinds", lambda: _doc_kinds_now(store, None, sig))
    return _doc_kinds_now(store, ids, sig)


def _doc_kinds_now(store, ids, sig) -> Dict[str, Dict[str, Any]]:
    if sig is not None:
        hit = getattr(store, "_tier_kinds", None)
        if hit is not None and hit[0] == store.log_signature():
            return hit[1]
        sig = store.log_signature()
    out: Dict[str, Dict[str, Any]] = {}
    try:
        types = {}
        try:
            from ..doctypes import fold as DT
            types = DT.types(store)
        except Exception:  # noqa: BLE001
            pass
        for i in range(0, len(ids) if ids is not None else 1, 400):
            if ids is None:
                rows = store.query(f"SELECT doc_id, source, substr(text, 1, 300) AS lead, {_CALL_SQL} AS is_call "
                                   "FROM document WHERE demoted = 0")
            else:
                part = ids[i:i + 400]
                rows = store.query(f"SELECT doc_id, source, substr(text, 1, 300) AS lead, {_CALL_SQL} AS is_call "
                                   f"FROM document WHERE doc_id IN ({','.join(['%s'] * len(part))})", tuple(part))
            for r in rows:
                out[r["doc_id"]] = source_kind(r.get("source") or r["doc_id"], r.get("lead") or "",
                                               (types.get(r["doc_id"]) or {}).get("type"),
                                               bool(r.get("is_call")))
    except Exception:  # noqa: BLE001 - a ranking hint must never break a read
        return out
    if sig is not None:
        try:
            store._tier_kinds = (sig, out)
        except Exception:  # noqa: BLE001
            pass
    return out


def cites_kind(store, cites) -> Optional[str]:
    """"call" when every document a set of citations rests on is a call; "mixed" when some are;
    None otherwise (including no document at all)."""
    ids = [c["doc_id"] for c in cites or [] if isinstance(c, dict) and c.get("doc_id")]
    if not ids:
        return None
    k = doc_kinds(store, ids)
    calls = [bool(k.get(i) and k[i]["kind"] == "call") for i in ids]
    if all(calls):
        return "call"
    return "mixed" if any(calls) else None


# ── the per-memory setting (an event) ─────────────────────────────────────────────────────────

_DEAL_ONLY = frozenset({"teaser", "ic_memo"})
_ROOM_ONLY = frozenset({"audited_accounts", "management_accounts", "board_pack", "dd_report",
                        "hr_records", "financial_model"})


def memory_kind(topo, store=None, stale_ok: bool = False) -> str:
    """`deal_flow` when the topology declares the deal-flow event schema, or — read from the
    documents — the memory holds more teasers / IC memos than accounts, packs, models, HR records
    and due-diligence reports; else `data_room`. Without a store: a pipeline schema (an
    `opportunity` type and no `business_unit`) reads as deal flow.

    cg156: computed at most once per log state (`lastgood`: callers that miss together share one
    compute, off the document types' per-document memo); `stale_ok` (a desktop screen, never a
    writer or the conflicts build) takes the last answer while one refresh runs behind it."""
    if str(getattr(topo, "event_schema", None) or "") == "deal_flow":
        return "deal_flow"
    if store is None:
        keys = {e.key for e in getattr(topo, "entities", []) or []
                if not getattr(e, "retired", False)}
        return "deal_flow" if "opportunity" in keys and "business_unit" not in keys \
            else "data_room"
    from .. import lastgood
    kind, _stale = lastgood.serve(store, "memory_kind", None, lambda: _memory_kind_now(store),
                                  stale_ok=bool(stale_ok) and lastgood.stale_allowed())
    return kind


def _memory_kind_now(store) -> str:
    try:
        from ..doctypes import fold as DT
        types = DT.types(store)
    except Exception:  # noqa: BLE001
        types = {}
    deal = room = 0
    try:
        rows = store.query("SELECT doc_id, source FROM document WHERE demoted = 0")
    except Exception:  # noqa: BLE001
        rows = []
    for r in rows:
        c = source_class(r.get("source") or r["doc_id"], "",
                         (types.get(r["doc_id"]) or {}).get("type"))
        deal += c in _DEAL_ONLY
        room += c in _ROOM_ONLY
    return "deal_flow" if deal > room else "data_room"


def _valid_order(order) -> bool:
    return isinstance(order, list) and all(isinstance(k, str) and k in CLASS_KEYS for k in order) \
        and len(set(order)) == len(order)


def validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{KIND} payload must be an object")
    a = payload.get("actor")
    if not isinstance(a, str) or not a.strip():
        raise ValueError(f"{KIND} requires payload.actor (a non-empty string)")
    if payload.get("reset"):
        return
    if not _valid_order(payload.get("order")):
        raise ValueError(f"{KIND} payload.order must list distinct source classes of {CLASS_KEYS}")
    g = payload.get("material_gap")
    if g is not None and (isinstance(g, bool) or not isinstance(g, (int, float))
                          or not 0 <= float(g) <= 1):
        raise ValueError(f"{KIND} payload.material_gap must be a fraction 0..1 or null")


def set_event(order: Optional[List[str]], material_gap: Optional[float], actor: str,
              reset: bool = False) -> Dict[str, Any]:
    p: Dict[str, Any] = {"actor": actor, "at": datetime.now(timezone.utc).isoformat()}
    if reset:
        p["reset"] = True
    else:
        p["order"] = list(order or [])
        p["material_gap"] = None if material_gap is None else float(material_gap)
    validate(None, None, None, p)
    return {"kind": KIND, "actor": actor, "payload": p}


def _events(store) -> List[Dict[str, Any]]:
    import json
    try:
        rows = store.query("SELECT payload FROM event_log WHERE kind = %s ORDER BY event_id",
                           (KIND,))
        return [json.loads(r["payload"]) if isinstance(r["payload"], (str, bytes, bytearray))
                else r["payload"] for r in rows]
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        return [e["payload"] for e in store.read_events() if e["kind"] == KIND]


def fold(events: List[Dict[str, Any]], kind: str) -> Dict[str, Any]:
    """The setting in force after `events` (oldest first) for a memory of `kind`."""
    out: Dict[str, Any] = {"order": list(DEFAULTS[kind]), "material_gap": MATERIAL_GAP,
                           "basis": "default", "kind": kind}
    for p in events:
        if p.get("reset"):
            out = {"order": list(DEFAULTS[kind]), "material_gap": MATERIAL_GAP,
                   "basis": "default", "kind": kind}
            continue
        out = {"order": list(p["order"]), "basis": "user", "kind": kind,
               "material_gap": MATERIAL_GAP if p.get("material_gap") is None
               else float(p["material_gap"]),
               "set_by": p.get("actor"), "set_at": p.get("at")}
    return out


def setting(store, topo=None, stale_ok: bool = False) -> Dict[str, Any]:
    """The ranking in force. `stale_ok`: see `memory_kind` (the Conflicts page passes it)."""
    if topo is None:
        try:
            from .. import server as S
            topo = S._topo()
        except Exception:  # noqa: BLE001
            topo = None
    return fold(_events(store), memory_kind(topo, store, stale_ok=stale_ok))


def describe(st: Dict[str, Any]) -> Dict[str, Any]:
    """The setting as the app shows it: the ranked classes with labels, and every class."""
    return {**st, "ranked": [{"key": k, "label": LABELS[k]} for k in st["order"]],
            "classes": [{"key": k, "label": v} for k, v in CLASSES],
            "defaults": DEFAULTS}


def rank(st: Dict[str, Any], cls: Optional[str]) -> Optional[int]:
    """0 = most authoritative; None = not ranked (claims no authority here)."""
    try:
        return st["order"].index(cls) if cls else None
    except ValueError:
        return None


# ── per-document facts the classification reads ──────────────────────────────────────────────

_FYQ = re.compile(r"\bfy\s?q[1-4]\s?(?:20)?\d\d\b|\bq[1-4]\s?fy\s?(?:20)?\d\d\b|"
                  r"\bfy\s?(?:20)?\d\d(?:\s?[-/]\s?\d\d)?\b|\bq[1-4]\s?(?:20)?\d\d\b|"
                  r"\bh[12]\s?(?:20)?\d\d\b|\b(?:19|20)\d\d\s?[-/]\s?\d\d\b|"
                  r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s?(?:20)?\d\d\b",
                  re.IGNORECASE)
_CODENAME = re.compile(r"\b(?:project|operation|codename)[\s_-]+([a-z][a-z0-9]+)", re.IGNORECASE)
_DEAL_DOC_WORDS = re.compile(r"\b(?:teaser|cim|ic|memo|im|information|memorandum|confidential|"
                             r"one|pager|deck|summary|overview|investment|opportunity)\b",
                             re.IGNORECASE)


def name_periods(name: Optional[str]) -> Tuple[str, ...]:
    """The period words a document's NAME carries ("FYQ1 2026", "2024-25", "Q3 FY26"),
    normalised (lower case, no spaces) — what tells two editions of one document apart."""
    from ..families import names as N
    p = N.parse(name or "")
    words = set(str(x).casefold() for x in p.get("periods") or ())
    from ..doctypes.classify import stem
    for m in _FYQ.finditer(stem(name)):
        words.add(re.sub(r"[\s_]", "", m.group(0).casefold()))
    return tuple(sorted(words))


def name_core(name: Optional[str]) -> str:
    """The name without its period words, dates, versions and index prefix."""
    from ..families import names as N
    core = N.parse(name or "").get("core") or ""
    core = _FYQ.sub(" ", core)
    core = re.sub(r"\b(?:fyq[1-4](?:20)?\d\d|(?:19|20)\d\d)\b", " ", core)
    return " ".join(core.split())


def titled_subject(name: Optional[str], lead: Optional[str], cls: Optional[str]) -> Optional[str]:
    """What a deal document is ABOUT by its own title: a codename ("Project Fulel") in its name
    or first line, else — for a teaser / IC memo — its name without the document words
    ("Truldora Infrastructure"). None: the title names no subject."""
    from ..doctypes.classify import stem
    st = stem(name)
    first = next((ln.strip() for ln in (lead or "").splitlines() if ln.strip()), "")[:120]
    for text in (st, first):
        m = _CODENAME.search(text.replace("_", " "))
        if m:
            return "project " + m.group(1).casefold()
    if cls in ("teaser", "ic_memo"):
        core = name_core(name)
        core = " ".join(_DEAL_DOC_WORDS.sub(" ", core).split())
        return core or None
    return None


_CACHE_LOCK = threading.Lock()


class DocInfo:
    """Lazy per-document facts: {name, as_of: (first, last) months | None, as_of_display,
    covers: {start, end, label} | None, cls, core, periods, subject, ordinal}. One instance per
    classification pass; `for_store` reuses one per log signature."""

    def __init__(self, store, docs: Optional[Dict[str, Dict[str, Any]]] = None):
        self.s = store
        self._docs = docs              # {doc_id: {"source", "text", "date", ...}} (a Corpus)
        self._out: Dict[str, Dict[str, Any]] = {}
        self._types = None
        self._dates = None
        self._fy = None
        self._layer = None

    def _load(self):
        if self._types is None:
            try:
                from ..doctypes import fold as DT
                self._types = DT.types(self.s)
            except Exception:  # noqa: BLE001
                self._types = {}
        if self._dates is None:
            try:
                from ..docdates import fold as DD
                self._dates = DD.dates(self.s)
                self._fy = int(DD.fiscal_setting(self.s).get("start_month") or 1)
            except Exception:  # noqa: BLE001
                self._dates, self._fy = {}, 1
        if self._layer is None:
            try:
                from ..doclayer import fold as DL
                self._layer = DL.layer(self.s).get("nodes") or {}
            except Exception:  # noqa: BLE001
                self._layer = {}

    def _doc(self, doc_id: str) -> Dict[str, Any]:
        if self._docs is not None and doc_id in self._docs:
            d = self._docs[doc_id]
            return {"source": d.get("source") or doc_id, "lead": (d.get("text") or "")[:400],
                    "is_call": bool(d.get("is_call"))}
        try:
            rows = self.s.query(f"SELECT source, substr(text, 1, 400) AS lead, {_CALL_SQL} AS is_call "
                                "FROM document WHERE doc_id = %s", (doc_id,))
        except Exception:  # noqa: BLE001
            rows = []
        r = rows[0] if rows else {}
        return {"source": r.get("source") or doc_id, "lead": r.get("lead") or "",
                "is_call": bool(r.get("is_call"))}

    def get(self, doc_id: Optional[str]) -> Dict[str, Any]:
        if not doc_id:
            return {}
        got = self._out.get(doc_id)
        if got is not None:
            return got
        self._load()
        d = self._doc(doc_id)
        date = self._dates.get(doc_id) if self._dates else None
        dtype = (self._types.get(doc_id) or {}).get("type")
        cls = "meeting_notes" if d.get("is_call") else source_class(d["source"], d["lead"], dtype)
        covers = None
        try:
            from ..doclayer import period as DP
            p = DP.derive(date, d["source"], d["lead"], self._fy or 1)
            if p:
                covers = {"start": int(p["start"]), "end": int(p["end"]), "label": p["label"]}
        except Exception:  # noqa: BLE001
            covers = None
        out = {"doc_id": doc_id, "name": d["source"], "cls": cls, "doc_type": dtype,
               "is_call": bool(d.get("is_call")),
               "as_of": ((int(date["from_month"]), int(date["to_month"]))
                         if date and date.get("from_month") is not None else None),
               "as_of_display": (date or {}).get("display"), "covers": covers,
               "core": name_core(d["source"]), "periods": name_periods(d["source"]),
               "subject": titled_subject(d["source"], d["lead"], cls),
               "series_id": (self._layer.get(doc_id) or {}).get("series_id"),
               "series_rank": (self._layer.get(doc_id) or {}).get("series_rank")}
        self._out[doc_id] = out
        return out


# ── REST ────────────────────────────────────────────────────────────────────────────────────

def apply_setting(S, order: Optional[List[str]], material_gap: Optional[float], actor: str,
                  reset: bool = False) -> Dict[str, Any]:
    """A person's change: one event, then the CRM-vs-prose rows re-classified (prose_events
    `refold`, from its cache — no model call). The conflicts index re-classifies itself on the
    next read (the event moved the log)."""
    from ..autonomy.engine import append_log_only
    ev = set_event(order, material_gap, actor, reset=reset)
    append_log_only(S, [ev])
    try:
        from .. import prose_events as PE
        s = S._store()
        has = s.query("SELECT 1 AS x FROM table_record WHERE sql_name = %s LIMIT 1",
                      (PE.CONFLICT_TABLE,))
        if has:
            PE.refold(S)
    except Exception:  # noqa: BLE001 - the rows re-classify at the next prose pass anyway
        pass
    return describe(setting(S._store()))


async def rest_source_authority(request):
    """GET /api/v1/settings/source-authority -> {order, ranked, classes, material_gap, basis,
    kind, defaults}. POST {order: [class keys], material_gap?: 0..1} or {reset: true}. ADMIN,
    like the fiscal year: it re-classifies every disagreement."""
    import asyncio
    from starlette.responses import JSONResponse
    from .. import server as S
    if request.method == "POST":
        S._memory_admin_gate("change the source authority order")
        body = await S._rest_body(request)
        reset = bool(body.get("reset"))
        if not reset and not isinstance(body.get("order"), list):
            raise S._RestError(400, "'order' (a list of source classes) or 'reset' is required")
        try:
            out = await asyncio.to_thread(apply_setting, S, body.get("order"),
                                          body.get("material_gap"), S._actor() or "user", reset)
        except ValueError as exc:
            raise S._RestError(400, str(exc))
        return JSONResponse(out)
    return JSONResponse(await asyncio.to_thread(lambda: describe(setting(S._store()))))


def routes():
    from starlette.routing import Route
    return [Route("/v1/settings/source-authority", rest_source_authority,
                  methods=["GET", "POST"])]
