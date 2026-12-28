"""Row links (cg46): a table row's own thing linked to the SYSTEMS its name / description cells name.

WHY. A TSA schedule is a list of services ("Core applications access", "End-user services") whose
descriptions say which systems each one keeps running ("continued access to the ledger platform,
the warehouse system, ..."). The expansion files each service as a node and its provider as an
edge, but nothing linked a service to the systems it covers, so "which systems does the TSA cover?"
(a topology's `tsa_service -> system` query) had no rows.

WHAT. For a record table whose rows are things of type R (the row's own column,
`expand.own_column`), and a topology relation R -> system (the one the topology's named queries
use, else the first declared — `relation_for`):

  * the VOCABULARY is closed and comes from the memory's own text (`vocabulary`): names the
    memory's extractors already read as a system (or a software technology / application / platform
    — `VOCAB_TYPES`), as a node, a mention or a pending finding. A name is kept only when it reads as
    a proper name (every word capitalised: "Ledger Cloud", not "ERP system"), is not a bare acronym
    (unless it is already a live system), passes the lexical gate, is not a country or region, and
    is not a name the memory holds as another kind of thing (an organization — or the first words
    of one: "Acme" when "Acme plc" is an organization —, a product, a site). No model.
  * a row LINKS to a vocabulary name its own-name cell or a description / scope cell names
    (`text_columns`) — on word boundaries, written with a capital — in a sentence or bullet that
    says it is a system ("access", "application", "software", "platform", "licence", ...; `CUE`),
    does not exclude it ("excluding", "other than", "replacing", ...; `NEGATION`) and does not use it
    as a modifier ("the Ledger Cloud team", "the Ledger Cloud migration"; `MODIFIED`). A longer
    name wins over a name inside it ("Ledger Cloud Analytics" over "Ledger Cloud").
  * the SYSTEM DOOR: a name that is not yet a live system node is filed as a `system` finding (it is
    a system the schedule names, from a vocabulary the memory itself produced); the spine then
    admits it through its own doors (the relation to an admitted service).

Every link is a cited finding (`plan`): the table, the row, the cell and the column, with the cell
checked here to hold both names (the document text often does not hold a long table, so the cell
address is the citation — `names_checked`). Deterministic and pure: the same table, spec and
vocabulary always give the same findings; filing them is content-addressed (a re-run is a no-op).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

TARGET = "system"
# the types whose names count as system names (when the memory declares them)
VOCAB_TYPES = ("system", "technology", "application", "software", "platform", "tool")
_CUE = re.compile(r"\b(?:access(?:es|ed)?|systems?|applications?|apps?|software|softwares|"
                  r"platforms?|licen[cs]es?|licen[cs]ing|tools?|servers?|hosting|hosted|"
                  r"environments?|instances?|modules?|databases?|portals?|tenants?|suites?|"
                  r"erp|crm|hcm|cloud)\b", re.IGNORECASE)
CUE = _CUE
NEGATION = re.compile(r"\b(?:exclud\w*|not\s+includ\w*|except|other\s+than|replac\w*|"
                      r"decommission\w*|instead\s+of|outside|out\s+of\s+scope)\b", re.IGNORECASE)
# a name followed by one of these words is a modifier ("the Ledger Cloud team"), not the system
MODIFIED = re.compile(r"^\s*(?:teams?|project|programme|program|migration|implementation|rollout|"
                      r"roll-out|upgrade|workshops?|office|department|function|committee|"
                      r"steering|working\s+group)\b", re.IGNORECASE)
_TEXT_HEADS = re.compile(r"descr|scope|detail|summary|service|coverage|includ", re.IGNORECASE)
_NOT_TEXT_HEADS = re.compile(r"comment|note|assumption|id\b|type|direction|function|"
                             r"geograph|status|owner", re.IGNORECASE)
_SEG = re.compile(r"(?<=[.;!?])\s+|\s+[-–•]\s+|\n+")
_CONNECT = {"&", "and", "of", "for", "the", "de", "+", "/", "-"}
MIN_NAME = 3


# ── the relation and the vocabulary ──────────────────────────────────────────────────────────

def relation_for(topo, row_type: str, target: str = TARGET) -> Optional[str]:
    """The topology's relation from `row_type` to `target`: the one its named queries use, else the
    first declared. None when it declares none."""
    rels = [r for r in getattr(topo, "relationships", []) or []
            if not getattr(r, "retired", False) and getattr(r, "from_", None) == row_type
            and getattr(r, "to", None) == target]
    if not rels:
        return None
    used = set()
    for q in getattr(topo, "queries", []) or []:
        for step in (getattr(q, "match", None) or (q.get("match") if isinstance(q, dict) else None)
                     or []):
            rel = step.get("rel") if isinstance(step, dict) else getattr(step, "rel", None)
            if rel:
                used.add(rel)
    for r in rels:
        if r.key in used:
            return r.key
    return rels[0].key


def _declared_types(topo) -> set:
    return {e.key for e in getattr(topo, "entities", []) or [] if not getattr(e, "retired", False)}


def proper_name(name: str) -> bool:
    """Every word of the name is capitalised (or a number, or a connector inside it): "Ledger
    Cloud", "PDM Vault Server" — not "ERP system", "Azure hosting", "adjusted EBITDA"."""
    words = str(name or "").split()
    if not words or len(" ".join(words)) < MIN_NAME:
        return False
    for k, w in enumerate(words):
        core = w.strip("()[],.;:'\"")
        if not core:
            return False
        if core.casefold() in _CONNECT and 0 < k < len(words) - 1:
            continue
        if not (core[:1].isupper() or core[:1].isdigit()):
            return False
    return True


def keep_name(name: str, live_system: bool, other_kinds: Callable[[str], bool]) -> Optional[str]:
    """Why `name` is NOT a usable system name, or None to keep it."""
    from ..admission import acronym_letters, reject_reason
    from ..gazetteer import is_place
    n = " ".join(str(name or "").split())
    if not proper_name(n):
        return "not a proper name"
    if acronym_letters(n) and not live_system:
        return "a bare acronym"
    if reject_reason(TARGET, n):
        return "the lexical gate"
    if is_place(n):
        return "a place"
    if not live_system and other_kinds(n):
        return "the name of another kind of thing"
    return None


def vocabulary(store, topo) -> Dict[str, Dict[str, Any]]:
    """{casefolded name: {"name", "live"}} — the system names the memory's own extractors read
    (see the module docstring). `live`: a live (not demoted) `system` node holds the name."""
    declared = _declared_types(topo)
    if TARGET not in declared:
        return {}
    vtypes = set(VOCAB_TYPES)
    names: Dict[str, Dict[str, Any]] = {}
    other: set = set()              # names held as another kind of thing (any state)
    orgs: List[str] = []            # organization names: "Acme" is not a system when "Acme plc" is

    def _n(x: Any) -> str:
        return " ".join(str(x).split())
    with store._lock:
        conn = store._conn
        for et, nm, dem in conn.execute(
                "SELECT entity_type, json_extract(properties,'$.name'), demoted FROM entity"):
            if not nm:
                continue
            key = _n(nm).casefold()
            if et in vtypes:
                cur = names.setdefault(key, {"name": _n(nm), "live": False})
                if et == TARGET and not dem:
                    cur.update(name=_n(nm), live=True)
            else:
                other.add(key)
                if et == "organization":
                    orgs.append(key)
        try:
            rows = conn.execute(
                "SELECT json_extract(change,'$.entity_type'), json_extract(change,'$.entity_key') "
                "FROM proposal WHERE status != 'rejected' AND "
                "json_extract(change,'$.kind')='entity'").fetchall()
        except Exception:  # noqa: BLE001 - no proposal table: entities only
            rows = []
        for et, nm in rows:
            if not nm:
                continue
            key = _n(nm).casefold()
            if et in vtypes:
                names.setdefault(key, {"name": _n(nm), "live": False})
            else:
                other.add(key)
                if et == "organization":
                    orgs.append(key)
    org_heads = set(orgs)
    for o in orgs:
        w = o.split()
        for k in range(1, len(w)):
            org_heads.add(" ".join(w[:k]))
    subject = None
    try:
        from .. import subject_links as SL
        subject = ((SL.confirmation(store) or {}).get("subject") or "").casefold() or None
    except Exception:  # noqa: BLE001
        subject = None
    out = {}
    for key, v in sorted(names.items()):
        if subject and key == subject:
            continue
        if keep_name(v["name"], v["live"],
                     lambda n: n.casefold() in other or n.casefold() in org_heads) is None:
            out[key] = v
    return out


def cached_vocabulary(store, topo) -> Dict[str, Dict[str, Any]]:
    """`vocabulary`, read once per projection head and schema (the subject pass plans every
    document; the names do not change between two of them unless the log moved)."""
    from .figures import _head
    key = (_head(store), tuple(sorted(_declared_types(topo))))
    hit = getattr(store, "_cg_rowlink_vocab", None)
    if hit is not None and key[0] is not None and hit[0] == key:
        return hit[1]
    voc = vocabulary(store, topo)
    try:
        store._cg_rowlink_vocab = (key, voc)
    except Exception:  # noqa: BLE001
        pass
    return voc


def signature(vocab: Dict[str, Dict[str, Any]]) -> Tuple:
    """What a plan depends on (the memo key of a document's table plan)."""
    return tuple(sorted((k, bool(v.get("live"))) for k, v in (vocab or {}).items()))


# ── matching one row ─────────────────────────────────────────────────────────────────────────

def text_columns(labels: Sequence[str], own: int) -> List[int]:
    """The row's own-name column and its description / scope columns (never comments, notes, ids
    or category columns)."""
    out = [own]
    for j, lab in enumerate(labels):
        if j == own or not lab:
            continue
        if _TEXT_HEADS.search(lab) and not _NOT_TEXT_HEADS.search(lab):
            out.append(j)
    return out


def _pattern(name: str) -> "re.Pattern[str]":
    return re.compile(r"(?<![\w])" + r"\s+".join(re.escape(w) for w in name.split()) + r"(?![\w])",
                      re.IGNORECASE)


def _segments(text: str) -> List[Tuple[int, int]]:
    out, a = [], 0
    for m in _SEG.finditer(text):
        out.append((a, m.start()))
        a = m.end()
    out.append((a, len(text)))
    return [(x, y) for x, y in out if y > x]


def find_names(text: str, vocab: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The vocabulary names `text` names as systems: [{key, name, live, start, end}] — written
    with a capital, in a segment with a system cue and no exclusion before it, and not as a
    modifier of another noun ("the Ledger Cloud team"); the longest name wins where two overlap."""
    if not text or not vocab:
        return []
    hits = []
    for key, v in vocab.items():
        for m in _pattern(v["name"]).finditer(text):
            if not text[m.start()].isupper() and not text[m.start()].isdigit():
                continue
            hits.append((m.start(), m.end(), key, v))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    kept: List[Tuple[int, int, str, Dict[str, Any]]] = []
    for h in hits:
        if any(h[0] < k[1] and k[0] < h[1] for k in kept):
            continue
        kept.append(h)
    segs = _segments(text)
    out, seen = [], set()
    for a, b, key, v in kept:
        lo, hi = next(((x, y) for x, y in segs if x <= a < y), (0, len(text)))
        seg = text[lo:hi]
        rest = seg[:a - lo] + " " + seg[b - lo:]
        if not _CUE.search(rest) or NEGATION.search(seg[:a - lo]) or MODIFIED.match(text[b:]):
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append({"key": key, "name": v["name"], "live": bool(v.get("live")), "start": a,
                    "end": b})
    return out


def plan(tab, own: int, etype: str, rel_key: str, vocab: Dict[str, Dict[str, Any]],
         ent_of: Dict[Tuple[int, int], Tuple[str, str]], admitted: Iterable[str]
         ) -> List[Dict[str, Any]]:
    """[{row, name (the row's entity), system, live, column, start, end}] for one expanded table:
    the links of every row whose own entity is admitted."""
    if not vocab or not rel_key:
        return []
    adm = set(admitted)
    cols = text_columns(tab.labels, own)
    out = []
    seen = set()
    for i in range(len(tab.rows)):
        ent = ent_of.get((i, own))
        if not ent or ent[0] != etype or ent[1].casefold() not in adm:
            continue
        for j in cols:
            v = tab.val(i, j)
            if not isinstance(v, str) or not v.strip():
                continue
            for h in find_names(v, vocab):
                k = (ent[1].casefold(), h["key"])
                if k in seen or h["key"] == ent[1].casefold():
                    continue
                seen.add(k)
                out.append({"row": i, "own": own, "type": etype, "name": ent[1],
                            "system": h["name"], "live": h["live"], "column": j,
                            "start": h["start"], "end": h["end"], "rel": rel_key})
    return out
