"""Spine admission (Graph Build 2.0, D2): which entities are graph NODES, as a derived view.

WHY. On the real data room 90% of nodes had no edge and about half the sampled graph facts were
wrong: the graph mirrored every name a document mentioned. The graph should hold what documents do
not give cheaply — identity, structure, dated figures and pointers — the SPINE. Everything else
stays a MENTION: it keeps its entity row, its `mention` rows, its search hits and its citations, it
resolves by name and it can be promoted later; it is just not drawn, counted or traversed as a node.

ONE RULE (`door`). An entity is a node iff its type is a SPINE type of the memory's topology and
one of these holds (the first that holds is recorded as its door):

    person      a person accepted, confirmed (spot-check), verified, edited or merged it, or
                accepted a spine relation it is an end of
    explicit    (M2) an agent or a person wrote it directly (ingest / capture / edit) — not an
                engine's direct write (`policy:…`), which admits nothing by itself
    subject     it is the memory's confirmed subject
    anchor      it is a business unit (a segment the company reports)
    role        a person with a role / title AND a typed spine relation (a role at something; a
                bare "Nick, CFO" in one passage stays a mention)
    figures     it carries a live observation (a dated figure about it) — never a person (a payroll
                row; a person needs a role, recurrence or a person's word) nor a chart-of-accounts
                line typed as an organization ("Bank Charges")
    records     the tables of at least `records_min` (2) document FAMILIES link to it, through a
                column that is not a dataset column (one naming more than
                records.LINK_COLUMN_MAX things: a dump, a whitespace grid, a customer master);
                never a person, and the name must pass the lexical gate (L1 fix)
    recurs      an extractor read it in at least `recurs_min` (2) independent documents (a
                document family — the versions of one document — counts once), and it is not
                only a TENTATIVE prose finding (the policy has not accepted it yet)
    relation    a typed SPINE relation joins it to an entity admitted by one of the doors above
                (one hop only: a chain of weak names never admits itself)

The NAME gate — the lexical gate (admission.reject_reason: a title, a placeholder, a lowercase
phrase, a label) and "not an acronym no document of the memory spells out" — applies only where
there is no structural evidence (FIX ROUND 1, C1): `person`, `subject`, `anchor`, `figures` and
`records` are decided before it; `role` needs a name that is not a bare title; `recurs` needs the
lexical half only (an acronym read in two documents is a thing: KPMG, EY, HSBC); `relation` needs
both halves.

Types listed as `relation_only` (by default `place`) are admitted through `relation` alone.
Admission never deletes anything and writes no event: it is a pure function of the projection
(entities, relationships, mentions, observations, table records, families, the log fold), so a
change of evidence — a mapping change that retires a table's records, a person's confirmation, a
merge — withdraws or restores a node by itself. This is also B3's table admission: the table
expansion files candidates, and whether one is a node is decided here (`table_admits`).

WHERE THE SPINE COMES FROM. A topology may declare it (`spine: {types, relation_only,
relations, recurs_min, records_min}`); `universal` and `diligence` memories without a declaration
use `DEFAULT_SPINE`. Any other topology without a declaration has no spine: every entity is a node
(personal memories are not data rooms). `CG_SPINE_ADMISSION=off` turns the view off everywhere.

INCREMENTAL. `admission(store)` caches the result per store with the state it was built from. A
change re-derives only the entities it can affect: the ones named by the events appended since
(entity / relationship / marker events name them; document-level events name documents, whose
entities are re-read), the rows added to `mention` / `observation` / `table_record_link` since (a
rowid watermark), plus the relation neighbours of every entity whose base door moved. A merge, an
alias, a retraction, a redaction, a schema or subject change, a log rewrite or a projection rebuild
re-derives everything. `compute(store)` is the full derivation; tests compare the two.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import threading
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

log = logging.getLogger(__name__)

RULE_VERSION = 2          # 2: figures door closed to persons and to accounts lines
DOORS = ("person", "explicit", "subject", "anchor", "role", "figures", "records", "recurs", "relation")
STRUCTURAL_RELS = frozenset({"mentions", "mentions_person"})
ROLE_PROPS = ("role", "title", "position")
ANCHOR_TYPES = frozenset({"business_unit"})
# A document counts toward recurrence when an extractor READ the name there as this type (a
# quoted finding, a resolved reference, a caller's link) — not when the linker merely found the
# same string: on a real room the string match made "done" a 43-document organization.
RECUR_SOURCES = ("evidence", "coref", "link")
RECUR_MARKS = ",".join("%s" for _ in RECUR_SOURCES)

DEFAULT_SPINE = {
    "types": ["organization", "business_unit", "product", "project", "person", "deal", "contract", "fund"],
    "relation_only": ["place"],
}
DEFAULT_VERTICALS = frozenset({"universal", "diligence"})

# events that re-derive everything (identity or schema moved). FIX ROUND 1 (I3): a merge, an
# alias and a subject change are incremental (`_dirty` names what they touch); in the desktop
# engine a full rebuild runs in the background while reads get the last snapshot.
GLOBAL_KINDS = frozenset({"unmerge", "retraction", "redaction", "topology_set",
                          "names_folded", "activity_undone", "family_override",
                          "document_redacted"})
IDENTITY_KINDS = frozenset({"merge", "alias"})
SUBJECT_KINDS = frozenset({"subject_confirmed", "subject_unconfirmed", "subject_link"})
SNAPSHOT = "spine_admission"           # the persisted last admission (derived.py)
_LOCK = threading.Lock()
# `fold` (M1): log-fold items re-read per build — the fixed O(fold) floor of an incremental update
# (~45 ms on a 313-document room), counted so a test or a profile can see it grow
WORK = {"full": 0, "incremental": 0, "entities": 0, "fold": 0}


def enabled() -> bool:
    return (os.getenv("CG_SPINE_ADMISSION") or "on").strip().lower() not in ("0", "off", "false",
                                                                           "no")


def _async() -> bool:
    """Stale-while-revalidate (I3): reads never wait on a FULL build — they get the last snapshot
    while one background build refreshes it. On in the desktop engine (derived.stale_reads_ok,
    the cg29/cg38 rule), or with `CG_SPINE_ASYNC=on`; tests, the CLI and MCP build inline."""
    v = (os.getenv("CG_SPINE_ASYNC") or "").strip().lower()
    if v in ("1", "on", "true", "yes"):
        return True
    if v in ("0", "off", "false", "no"):
        return False
    try:
        from .derived import stale_reads_ok
        return stale_reads_ok()
    except Exception:  # noqa: BLE001
        return False


# ── the spec ────────────────────────────────────────────────────────────────────────────────

DEFAULT_ADMIT_CAP = 60    # == tabular.mapspec.ADMISSION_ALL_MAX == tabular.records.LINK_COLUMN_MAX


def _caps_of(declared) -> Dict[str, int]:
    out = {}
    for k, v in (declared or {}).items():
        try:
            if int(v) >= 1:
                out[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def admit_cap(topology, etype: Optional[str] = None) -> int:
    """G1: the most distinct names a table column of type `etype` may carry and still admit them
    (a longer one is a dataset column). The topology's `spine.admit_cap` per type, else 60. With
    no `etype`: the largest cap anything has (what a spec-wide decision must not undercut)."""
    caps = _caps_of(getattr(getattr(topology, "spine", None), "admit_cap", None))
    if etype is None:
        return max([DEFAULT_ADMIT_CAP, *caps.values()])
    return caps.get(etype, DEFAULT_ADMIT_CAP)


def admit_caps(topology) -> Dict[str, int]:
    """The per-type caps a topology raises (only those differing from the default)."""
    return {k: v for k, v in _caps_of(getattr(getattr(topology, "spine", None), "admit_cap",
                                              None)).items() if v != DEFAULT_ADMIT_CAP}


class Spec:
    def __init__(self, types: Iterable[str], relation_only: Iterable[str] = (),
                 relations: Optional[Iterable[str]] = None, recurs_min: int = 2,
                 records_min: int = 2, rel_ends: Optional[Dict[str, Tuple[str, str]]] = None,
                 caps: Optional[Dict[str, int]] = None):
        self.caps = _caps_of(caps)
        self.types = frozenset(types)
        self.relation_only = frozenset(relation_only) - self.types
        self.all_types = self.types | self.relation_only
        self.recurs_min = max(1, int(recurs_min))
        self.records_min = max(1, int(records_min))
        rel_ends = rel_ends or {}
        if relations is None:
            rels = {k for k, (a, b) in rel_ends.items()
                    if a in self.all_types and b in self.all_types and k not in STRUCTURAL_RELS}
        else:
            rels = set(relations) - STRUCTURAL_RELS
        self.relations = frozenset(rels)

    def cap(self, etype: str) -> int:
        return self.caps.get(etype, DEFAULT_ADMIT_CAP)

    def key(self) -> Tuple:
        return (RULE_VERSION, tuple(sorted(self.types)), tuple(sorted(self.relation_only)),
                tuple(sorted(self.relations)), self.recurs_min, self.records_min,
                tuple(sorted(self.caps.items())))


def spec_for(topology) -> Optional[Spec]:
    """The memory's spine, or None (no spine: every entity is a node)."""
    if topology is None:
        return None
    declared = getattr(topology, "spine", None)
    have = {e.key for e in topology.entities}
    ends = {r.key: (r.from_, r.to) for r in topology.relationships}
    if declared is not None:
        d = declared.model_dump() if hasattr(declared, "model_dump") else dict(declared)
        return Spec([t for t in d.get("types") or [] if t in have],
                    [t for t in d.get("relation_only") or [] if t in have],
                    d.get("relations"), d.get("recurs_min") or 2, d.get("records_min") or 2, ends,
                    d.get("admit_cap"))
    if getattr(topology, "vertical", None) not in DEFAULT_VERTICALS:
        return None
    return Spec([t for t in DEFAULT_SPINE["types"] if t in have],
                [t for t in DEFAULT_SPINE["relation_only"] if t in have], None, 2, 2, ends)


def _topology(store):
    """The memory's effective topology (the log's schema fold), cached on the log signature."""
    sig = _logsig(store)
    hit = getattr(store, "_spine_topo", None)
    if hit is not None and hit[0] == sig and sig[0] != -1:
        return hit[1]
    topo = None
    try:
        from .schema_log import state_of
        topo = state_of(store).topology()
    except Exception:  # noqa: BLE001
        topo = None
    if topo is None:
        topo = getattr(store, "_spine_topology_hint", None)
    try:
        store._spine_topo = (sig, topo)
    except Exception:  # noqa: BLE001
        pass
    return topo


def table_admits(records: int, carries_figure: bool, records_min: int = 2) -> bool:
    """B3's expansion files a name a short list gives as a CANDIDATE when it recurs in at least
    `records_min` records or carries a figure; whether it is a node is decided here, from the
    figures, the cited relations and the document families that stand (`_base_door`)."""
    return bool(carries_figure) or int(records or 0) >= int(records_min)


# ── the result ──────────────────────────────────────────────────────────────────────────────

class Admission:
    """`is_node(eid)`, `door(eid)`, `admitted` (set), `mentions` (spine-off entity ids)."""

    def __init__(self, active: bool, admitted: Set[str], doors: Dict[str, str],
                 mentions: Set[str], stats: Dict[str, Any], spec: Optional[Spec],
                 weak_edges: Set[Tuple[str, str, str]] = frozenset()):
        self.weak_edges = weak_edges
        self.active = active
        self.admitted = admitted
        self.doors = doors
        self.mentions = mentions
        self.stats = stats
        self.spec = spec

    def is_node(self, eid: Optional[str]) -> bool:
        return (not self.active) or eid in self.admitted

    def door(self, eid: str) -> Optional[str]:
        return self.doors.get(eid)

    def edge_ok(self, rel_key: str, a: str, b: str) -> bool:
        """Is this live relationship a graph EDGE: both ends nodes and not a weak (tentative
        prose) edge?"""
        if not self.active:
            return True
        return a in self.admitted and b in self.admitted and (rel_key, a, b) not in self.weak_edges


INACTIVE = Admission(False, set(), {}, set(), {"active": False}, None)


# ── inputs ──────────────────────────────────────────────────────────────────────────────────

def _rows(store, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    try:
        return store.query(sql, params)
    except Exception:  # noqa: BLE001 - an older memory without the table
        return []


def _props(raw) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        p = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return p if isinstance(p, dict) else {}


def _key_of(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _name(row: Dict[str, Any], props: Dict[str, Any]) -> str:
    nk = str(row.get("natural_key") or "")
    if props.get("name"):
        return str(props["name"])
    return nk.split("=", 1)[1] if "=" in nk and "|" not in nk else nk


# the function a title names ("Chief GROWTH Officer", "VP of SALES"): with the role words, a
# person-typed span made only of these is a title
_FUNCTION_WORDS = frozenset("""
product products technology operating operations financial finance revenue information commercial
marketing sales people security data digital strategy legal customer customers growth risk
compliance engineering research development business corporate human resources investor relations
""".split())


def _line_item(etype: str, name: str) -> bool:
    """A chart-of-accounts / statement line ("Bank Charges", "Deferred Income") typed as an
    organization or fund — the subject's line item, never a node (L1 fix round 1)."""
    if etype not in ("organization", "fund"):
        return False
    try:
        from .tabular.expand import is_line_item
        return is_line_item(name)
    except Exception:  # noqa: BLE001
        return False


def _name_junk(etype: str, name: str) -> Optional[str]:
    """The lexical gate's reason this NAME is not a thing (a role or title, a lowercase phrase, a
    placeholder, a label) — admission.reject_reason, which also runs at extraction; findings
    written before it (or by a path it does not cover) are kept out of the spine here."""
    try:
        from .admission import ROLE_WORDS, reject_reason
        why = reject_reason(etype, name)
        if not why and _line_item(etype, name):
            return "a line of the accounts, not an organization"
        if why or etype != "person":
            return why
        words = [w.casefold().strip(".,()") for w in str(name or "").split()]
        if words and all(w in ROLE_WORDS or w in _FUNCTION_WORDS for w in words):
            return "a title, not a personal name"        # "Chief Growth Officer"
        return None
    except Exception:  # noqa: BLE001
        return None


def _acronym(name: str) -> Optional[str]:
    try:
        from .admission import acronym_letters
        return acronym_letters(name)
    except Exception:  # noqa: BLE001
        return None


def _full_name(name: str) -> bool:
    """A person named by more than a first name ("Rachel Kim", not "Nick")."""
    words = [w for w in str(name or "").replace(".", " ").split() if w[:1].isalpha()]
    return len(words) >= 2


def _chunks(ids: List[str], n: int = 400):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def _in(store, sql: str, ids: Iterable[str]) -> List[Dict[str, Any]]:
    """`sql` with one `{marks}` placeholder run over `ids` in chunks."""
    ids = list(dict.fromkeys(ids))
    out: List[Dict[str, Any]] = []
    for part in _chunks(ids):
        out += _rows(store, sql.format(marks=",".join("%s" for _ in part)), tuple(part))
    return out


def _person_entities(store, spec: Optional["Spec"] = None) -> Set[str]:
    """Entity ids a person (or an explicit direct write) stands behind: a person's accept, a
    spot-check `right`, a verification, a direct ingest/edit, a person's merge — and both ends of a
    relationship a person accepted. Read from the log fold; only those facts are resolved."""
    out: Set[str] = set()
    try:
        from .autonomy import logfold, trust as T
        fold = logfold.cached(store)
    except Exception:  # noqa: BLE001
        return out
    tr = _translator(store)

    def ent(fact):
        fact = tr(fact)
        p = fact.get("payload") or {}
        if fact.get("kind") == "entity":
            eid = T._entity_id(store, fact.get("entity_type"), fact.get("entity_key"),
                               p.get("properties") or {})
            if eid:
                out.add(eid)
        elif fact.get("kind") == "relationship":
            # a structural link (a table's `mentions` of the names in its cells) states nothing
            # about either end; only a spine relation someone stood behind admits its ends
            rk = p.get("rel_key")
            if rk in STRUCTURAL_RELS or (spec is not None and rk not in spec.relations):
                return
            for t, k in ((p.get("from_type"), p.get("from_key")), (p.get("to_type"), p.get("to_key"))):
                eid = T._endpoint_id(store, t, k)
                if eid:
                    out.add(eid)
    for pid, fact in fold.fact_for.items():
        try:
            if T.resolution_trust(fold, pid) == T.CONFIRMED:
                ent(fact)
        except Exception:  # noqa: BLE001
            continue
    stood = set(out)
    for fact in fold.direct_facts:
        # an explicit write (an agent's ingest / capture, a person's edit) is the caller's word.
        # The earlier table writer wrote that way too — datasets and their `mentions` links
        # (measured: 6,260 of 6,262 direct facts of a real memory) — which the type / relation
        # filters above leave out: a dataset is no spine type, `mentions` no spine relation.
        # M2: an ENGINE's direct write (actor `policy:…`) is nobody's word and admits nothing
        # here, so a later change of its evidence can withdraw the node.
        actor = str(fact.get("actor") or ((fact.get("payload") or {}).get("_prov") or {})
                    .get("actor") or "")
        if actor.startswith(("policy:", "engine")):
            continue
        ent(fact)
    explicit = set(out) - stood
    for v in fold.verifications:
        tgt = v.get("target") or {}
        if tgt.get("type") != "entity" or v.get("verified") is False:
            continue
        try:
            eid = (store.find_entity_id(tgt.get("entity_type"), tgt["natural_key"])
                   if tgt.get("natural_key") is not None else
                   T._entity_id(store, tgt.get("entity_type"), tgt.get("key"), None))
        except Exception:  # noqa: BLE001
            eid = None
        if eid:
            out.add(eid)
            stood.add(eid)
    for r in _rows(store, "SELECT payload FROM event_log WHERE kind = 'merge'"):
        p = _props(r.get("payload"))
        actor = str(p.get("actor") or (p.get("_prov") or {}).get("actor") or "")
        if actor.startswith("policy:") or not p.get("winner_key"):
            continue
        try:
            eid = store.find_endpoint_id(p.get("entity_type"), p["winner_key"])
        except Exception:  # noqa: BLE001
            eid = None
        if eid:
            out.add(eid)
            stood.add(eid)
    # M2: the entities ONLY an explicit write stands behind are labelled `explicit`, not `person`
    try:
        store._spine_explicit = explicit - stood
    except Exception:  # noqa: BLE001
        pass
    return out


def _translator(store):
    try:
        from .schema_log import plan_for
        rp = plan_for(store)
        return (lambda ev: ev) if rp.trivial else rp.translate
    except Exception:  # noqa: BLE001
        return lambda ev: ev


PROSE_WEAK = "tentative"


def _fold_index(store, spec: "Spec", memo: Dict[Tuple[str, str], Optional[str]]
                ) -> Tuple[Dict[str, Set[str]], Set[str], Set[Tuple[str, str, str]]]:
    """From the log fold, three things about ACCEPTED findings (one pass, no model):

    read   {eid: {doc ids}} — the documents an extractor READ each spine entity in: its finding's
           evidence plus every later sighting (a re-read of the same finding in another document
           is a `finding_sighted` event, not a new mention row);
    weak   entity ids whose only acceptance is TENTATIVE from a prose extractor (no table, no
           agent or person, never upgraded) — measured on a real room: 70% right as nodes, vs 96%
           for policy-accepted ones;
    weak_edges  (rel_key, from, to) whose only acceptance is tentative from a prose extractor —
           measured 50% right, vs 92% for every other edge. Such an edge stays in the memory
           (cited, searchable, reviewable) but is not a spine edge: it admits nothing and is not
           drawn or counted until it is corroborated, upgraded or confirmed.

    `memo` caches the (type, key) -> entity id resolution across refreshes (a merge re-derives
    everything)."""
    read: Dict[str, Set[str]] = collections.defaultdict(set)
    ent_rank: Dict[str, int] = {}
    edge_rank: Dict[Tuple[str, str, str], int] = {}
    try:
        from .autonomy import logfold, trust as T
        fold = logfold.cached(store)
    except Exception:  # noqa: BLE001
        return read, set(), set()
    rp = None
    try:
        from .schema_log import plan_for
        rp = plan_for(store)
        rp = None if rp.trivial else rp
    except Exception:  # noqa: BLE001
        rp = None

    try:                       # cg43: one snapshot of the identifier table, not 3-4 queries a finding
        lookup = store.endpoint_resolver()
    except Exception:  # noqa: BLE001 - a store without it resolves one at a time, as before
        lookup = store.find_endpoint_id

    def eid_of(et, key):
        k = (et, str(key))
        eid = memo.get(k)
        if eid is None:
            try:
                eid = lookup(et, key)
            except Exception:  # noqa: BLE001
                eid = None
            if eid:
                memo[k] = eid
        return eid

    def rank(pid, p) -> int:
        t = T.resolution_trust(fold, pid)
        ext = str((p.get("signals") or {}).get("extractor") or "")
        if t == T.TENTATIVE and "table" not in ext:
            return 1
        return 2
    WORK["fold"] += len(fold.proposals) + len(fold.direct_facts)
    for pid, p in fold.proposals.items():
        ch = p.get("change") or {}
        kind = ch.get("kind")
        if kind not in ("entity", "relationship"):
            continue
        res = fold.resolutions.get(pid) or {}
        if res.get("status") != "accepted":
            continue
        seg = rp._segment(p.get("event_id")) if rp is not None else None
        if kind == "entity":
            et = ch.get("entity_type")
            if rp is not None:                   # the type it was filed under, renamed since
                et = rp.type_name(et, seg)
            if et not in spec.all_types:
                continue
            eid = eid_of(et, ch.get("entity_key"))
            if not eid:
                continue
            ent_rank[eid] = max(ent_rank.get(eid, 0), rank(pid, p))
            for e in list(p.get("evidence") or []) + list(p.get("sightings") or []):
                if isinstance(e, dict) and isinstance(e.get("doc_id"), str):
                    read[eid].add(e["doc_id"])
            continue
        ft, tt = ch.get("from_type"), ch.get("to_type")
        rk = ch.get("rel_key")
        if rp is not None:
            ft, tt = rp.type_name(ft, seg), rp.type_name(tt, seg)
            try:
                rk = rp.rel_name(rk, seg)
            except Exception:  # noqa: BLE001
                pass
        if rk not in spec.relations:
            continue
        a, b = eid_of(ft, ch.get("from_key")), eid_of(tt, ch.get("to_key"))
        if a and b:
            edge_rank[(rk, a, b)] = max(edge_rank.get((rk, a, b), 0), rank(pid, p))
    # an explicit write (an agent's ingest, a person's edit) of the same fact is not weak
    tr = _translator(store)
    for fact in fold.direct_facts:
        fact = tr(fact)
        p = fact.get("payload") or {}
        if fact.get("kind") == "entity" and fact.get("entity_type") in spec.all_types:
            eid = eid_of(fact.get("entity_type"), fact.get("entity_key"))
            if eid:
                ent_rank[eid] = 2
        elif fact.get("kind") == "relationship" and p.get("rel_key") in spec.relations:
            a, b = eid_of(p.get("from_type"), p.get("from_key")), eid_of(p.get("to_type"),
                                                                           p.get("to_key"))
            if a and b:
                edge_rank[(p["rel_key"], a, b)] = 2
    weak = {e for e, r in ent_rank.items() if r == 1}
    weak_edges = {k for k, r in edge_rank.items() if r == 1}
    return read, weak, weak_edges


def _subject_id(store) -> Optional[str]:
    try:
        from .subject_links import confirmation
        conf = confirmation(store)
        if not conf:
            return None
        return store.find_endpoint_id(conf.get("entity_type") or "organization", conf["subject"])
    except Exception:  # noqa: BLE001
        return None


def _evidence(store):
    """admission.MemoryEvidence (which initialisms the documents spell out), cached on the store
    by the document set — its per-document parts are cached by admission itself."""
    try:
        sig = tuple(_rows(store, "SELECT COUNT(*) AS n, COALESCE(MAX(rowid), 0) AS m FROM "
                                 "document")[0].values())
    except Exception:  # noqa: BLE001
        sig = None
    hit = getattr(store, "_spine_evidence", None)
    if hit is not None and hit[0] == sig and sig is not None:
        return hit[1]
    try:
        from .admission import MemoryEvidence
        ev = MemoryEvidence(store)
    except Exception:  # noqa: BLE001
        return None
    try:
        store._spine_evidence = (sig, ev)
    except Exception:  # noqa: BLE001
        pass
    return ev


def _families(store) -> Dict[str, str]:
    try:
        from .families import fold as FF
        return dict(FF.families(store).get("of") or {})
    except Exception:  # noqa: BLE001
        return {}


# ── per-entity basis ────────────────────────────────────────────────────────────────────────

def _basis(store, ids: Optional[List[str]], spec: Spec, fam: Dict[str, str],
           read: Optional[Dict[str, Set[str]]] = None) -> Dict[str, Dict[str, Any]]:
    """{eid: {type, demoted, role, docs: {doc ids}, figures, records}} for `ids` (None: all)."""
    if ids is None:
        ents = _rows(store, "SELECT entity_id, entity_type, natural_key, properties, demoted "
                            "FROM entity")
    else:
        ents = _in(store, "SELECT entity_id, entity_type, natural_key, properties, demoted FROM "
                          "entity WHERE entity_id IN ({marks})", ids)
    out: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[Tuple[str, str], List[str]] = {}
    for e in ents:
        if e["entity_type"] not in spec.all_types:
            out[e["entity_id"]] = {"type": e["entity_type"], "spine": False}
            continue
        p = _props(e.get("properties"))
        name = _name(e, p)
        out[e["entity_id"]] = {"type": e["entity_type"], "spine": True,
                               "demoted": bool(e.get("demoted")),
                               "role": any(str(p.get(k) or "").strip() for k in ROLE_PROPS),
                               "full_name": _full_name(name),
                               "junk": _name_junk(e["entity_type"], name),
                               "line_item": _line_item(e["entity_type"], name),
                               "acronym": _acronym(name),
                               "docs": set(), "figures": False, "records": 0}
        by_name.setdefault((e["entity_type"], _key_of(name)), []).append(e["entity_id"])
    spine_ids = [k for k, v in out.items() if v["spine"]]
    if not spine_ids:
        return out
    acr = [v for v in out.values() if v.get("spine") and v.get("acronym")]
    if acr:
        ev = _evidence(store)
        for v in acr:
            v["expanded"] = ev is not None and ev.expanded(v["acronym"])
    full = ids is None
    if full:
        mrows = _rows(store, "SELECT DISTINCT entity_id, doc_id FROM mention WHERE source IN "
                             f"({RECUR_MARKS})", RECUR_SOURCES)
        orows = _rows(store, "SELECT DISTINCT subject_id FROM observation WHERE superseded_by IS NULL")
    else:
        mrows = [r for r in _in(store, "SELECT DISTINCT entity_id, doc_id, source FROM mention "
                                       "WHERE entity_id IN ({marks})", spine_ids)
                 if r["source"] in RECUR_SOURCES]
        orows = _in(store, "SELECT DISTINCT subject_id FROM observation WHERE superseded_by IS NULL "
                           "AND subject_id IN ({marks})", spine_ids)
    for r in mrows:
        b = out.get(r["entity_id"])
        if b is not None and b["spine"]:
            b["docs"].add(fam.get(r["doc_id"]) or r["doc_id"])
    for eid, docs in (read or {}).items():
        b = out.get(eid)
        if b is not None and b["spine"]:
            b["docs"] |= {fam.get(d) or d for d in docs}
    for r in orows:
        b = out.get(r["subject_id"])
        if b is not None and b["spine"]:
            b["figures"] = True
    # table records name their entities by (type, case-folded name). The table door counts the
    # DOCUMENT FAMILIES whose tables name it through a column that is not a dataset column
    # (records.linked_names): in a 222k-row workbook nearly every cell value recurs, so a count of
    # records says nothing (L1 fix)
    linked = _linked(store)
    if linked:
        for (t, k), eids in by_name.items():
            docs = linked.get((t, k))
            if docs:
                n = len({fam.get(d) or d for d in docs})
                for eid in eids:
                    out[eid]["records"] = max(out[eid]["records"], n)
    return out


def _linked(store) -> Dict[Tuple[str, str], Set[str]]:
    """records.linked_names (cached on the store per state of the records), or {}."""
    try:
        from .tabular import records as _rec
        if not _rec.supported(store):
            return {}
        return _rec.linked_names(store, caps=admit_caps(_topology(store)))
    except Exception:  # noqa: BLE001 - no table projection
        return {}


def _name_ok(b: Dict[str, Any]) -> bool:
    """Every door but a person's needs a name that reads as a thing: not junk by the lexical gate,
    and not an acronym no document of the memory spells out ("an unexplained acronym" was the
    commonest wrong node of the hand reviews)."""
    return not b.get("junk") and (not b.get("acronym") or b.get("expanded", False))


def _base_door(eid: str, b: Dict[str, Any], spec: Spec, person: Set[str],
               subject: Optional[str], explicit: Set[str] = frozenset()) -> Optional[str]:
    if not b.get("spine") or b.get("demoted"):
        return None
    if eid in person:
        return "explicit" if eid in explicit else "person"
    # FIX ROUND 1 (C1): the STRUCTURAL doors are evidence that the name is a thing — they are
    # decided before the name gate ("HARBCO" the confirmed subject, "EMEA" the segment with
    # figures and table records)
    if eid == subject:
        return "subject"
    if b["type"] in spec.relation_only:
        return None
    if b["type"] in ANCHOR_TYPES:
        return "anchor"
    # a figure admits a THING: not a person (a payroll / commission row — a person is a node by
    # role, recurrence or a person's word) and not a line of the accounts typed as an organization
    # (L1 fix round 1, scope addition (a)/(c))
    if b["figures"] and b["type"] != "person" and not b.get("line_item"):
        return "figures"
    # the table door: the tables of `records_min` document families name it (not a person — a
    # sales owner is in every export; a person is a node by role or by a person's word), and the
    # name reads as a thing (the lexical half of the gate, like recurrence)
    if b["records"] >= spec.records_min and b["type"] != "person" and not b.get("junk"):
        return "records"
    # recurrence: the lexical gate, but not the acronym half — an acronym an extractor read as
    # this type in two independent documents (KPMG, EY, HSBC; measured on a real room: the 8 it
    # kept out were all real organizations) is a thing; a one-off unexplained acronym never
    # recurs, and the policy's tentative-only findings are already out (`weak`)
    if b.get("junk"):
        return None
    if len(b["docs"]) >= spec.recurs_min and (b["type"] != "person" or b["full_name"]) \
            and not b.get("weak"):
        return "recurs"
    return None


def _edges(store, spec: Spec, ids: Optional[List[str]],
           weak_edges: Set[Tuple[str, str, str]] = frozenset()) -> List[Tuple[str, str]]:
    """(a, b) live spine edges (either touching `ids`, or all): a spine relation, not demoted, not
    a weak (tentative prose) edge."""
    if not spec.relations:
        return []
    rels = sorted(spec.relations)
    rm = ",".join("%s" for _ in rels)
    if ids is None:
        rows = _rows(store, f"SELECT rel_key k, from_entity_id a, to_entity_id b FROM relationship "
                            f"WHERE demoted = 0 AND rel_key IN ({rm})", tuple(rels))
    else:
        rows = []
        for part in _chunks(list(dict.fromkeys(ids)), 300):
            m = ",".join("%s" for _ in part)
            rows += _rows(store, f"SELECT rel_key k, from_entity_id a, to_entity_id b FROM relationship "
                                 f"WHERE demoted = 0 AND rel_key IN ({rm}) AND (from_entity_id IN "
                                 f"({m}) OR to_entity_id IN ({m}))", tuple(rels) + tuple(part) * 2)
    return [(r["a"], r["b"]) for r in rows
            if r["a"] != r["b"] and (r["k"], r["a"], r["b"]) not in weak_edges]


# ── full and incremental derivation ─────────────────────────────────────────────────────────

def _finish(state: Dict[str, Any]) -> Admission:
    doors: Dict[str, str] = {}
    base, adj, info = state["base"], state["adj"], state["info"]
    for eid, d in base.items():
        if d:
            doors[eid] = d
    for eid, b in info.items():
        if eid in doors or not b.get("spine") or b.get("demoted"):
            continue
        nb = adj.get(eid, ())
        if nb and b["type"] == "person" and b.get("role") and not b.get("junk"):
            # a person with a role AT something: a titled person with a typed relation — a
            # structural door (C1), before the acronym gate; a title-only "name" is no person
            doors[eid] = "role"
            continue
        if not _name_ok(b):
            continue
        if any(base.get(n) for n in nb):
            doors[eid] = "relation"
    mentions = {eid for eid, b in info.items() if eid not in doors}
    stats = collections.Counter(doors.values())
    st = {"active": True, "nodes": len(doors), "mentions": len(mentions),
          "by_door": dict(sorted(stats.items())),
          "spine_types": sorted(state["spec"].all_types)}
    st["weak_edges"] = len(state.get("weak_edges") or ())
    return Admission(True, set(doors), doors, mentions, st, state["spec"],
                     state.get("weak_edges") or set())


def _new_state(store, spec: Spec) -> Dict[str, Any]:
    WORK["full"] += 1
    fam = _families(store)
    memo: Dict[Tuple[str, str], Optional[str]] = {}
    read, weak, weak_edges = _fold_index(store, spec, memo)
    info = _basis(store, None, spec, fam, read)
    for eid in weak:
        if eid in info:
            info[eid]["weak"] = True
    store._spine_explicit = set()
    person = _person_entities(store, spec)
    explicit = set(getattr(store, "_spine_explicit", None) or ()) & person
    subject = _subject_id(store)
    base = {eid: _base_door(eid, b, spec, person, subject, explicit) for eid, b in info.items()}
    adj: Dict[str, Set[str]] = collections.defaultdict(set)
    for a, b in _edges(store, spec, None, weak_edges):
        if a in info and b in info:
            adj[a].add(b)
            adj[b].add(a)
    doc_ents: Dict[str, Set[str]] = collections.defaultdict(set)
    for r in _rows(store, "SELECT DISTINCT doc_id, entity_id FROM mention"):
        doc_ents[r["doc_id"]].add(r["entity_id"])
    WORK["entities"] += len(info)
    dsig = tuple(_rows(store, "SELECT COUNT(*) AS n, COALESCE(MAX(rowid), 0) AS m FROM "
                              "document")[0].values()) if _rows(store, "SELECT 1 FROM document "
                                                                      "LIMIT 1") else ()
    return {"dsig": dsig, "linked": _linked(store), "spec": spec, "info": info, "base": base, "adj": adj, "person": person, "explicit": explicit,
            "subject": subject, "fam": fam, "doc_ents": doc_ents, "read": read, "memo": memo, "weak": weak,
            "weak_edges": weak_edges}


_MARKED = (("mention", "entity_id"), ("observation", "subject_id"),
           ("table_record_link", None))


def _marks(store) -> Tuple[int, ...]:
    out = []
    for t, _c in _MARKED:
        try:
            out.append(int(store.query(f"SELECT COALESCE(MAX(rowid), 0) AS n FROM {t}")[0]["n"]))
        except Exception:  # noqa: BLE001
            out.append(-1)
    return tuple(out)


def _logsig(store) -> Tuple:
    try:
        fast = getattr(store, "log_signature", None)
        return tuple(fast()) if fast is not None else (-1,)
    except Exception:  # noqa: BLE001
        return (-1,)


def _counts(store) -> Tuple[int, int]:
    """(entity rows, relationship rows) — a projection rebuild or a delete moves these."""
    try:
        r = store.query("SELECT (SELECT COUNT(*) FROM entity) AS e, "
                        "(SELECT COUNT(*) FROM relationship WHERE demoted = 0) AS r")[0]
        return int(r["e"]), int(r["r"])
    except Exception:  # noqa: BLE001
        return (-1, -1)


def _sig(store) -> Tuple:
    return (_logsig(store), _marks(store), _counts(store))


def _doc_ids_of(p: Any) -> Set[str]:
    out: Set[str] = set()
    if not isinstance(p, dict):
        return out
    for k in ("doc_id", "document_id"):
        if isinstance(p.get(k), str):
            out.add(p[k])
    for v in p.get("doc_ids") or ():
        if isinstance(v, str):
            out.add(v)
    src = p.get("source")
    if isinstance(src, dict) and isinstance(src.get("doc_id"), str):
        out.add(src["doc_id"])
    for ev in p.get("evidence") or ():
        if isinstance(ev, dict) and isinstance(ev.get("doc_id"), str):
            out.add(ev["doc_id"])
    return out


def _dirty(store, prev: Dict[str, Any], sig: Tuple) -> Optional[Set[str]]:
    """Entity ids the changes since `prev` can affect, or None (re-derive everything)."""
    (plog, pmarks, _pc), (nlog_, nmarks, _nc) = prev["sig"], sig
    if len(plog) < 3 or len(nlog_) < 3 or plog[0] == -1 or nlog_[0] < plog[0] \
            or nlog_[2] != plog[2]:
        return None                                   # a log rewrite (redaction), or unknown
    if any(n < o for n, o in zip(nmarks, pmarks)):
        return None                                   # a projection was rebuilt
    ids: Set[str] = set()
    docs: Set[str] = set()
    rows = _rows(store, "SELECT kind, entity_type, entity_key, payload FROM event_log WHERE "
                        "event_id > %s ORDER BY event_id", (int(plog[0]),))
    identity = False
    for r in rows:
        k = r["kind"]
        if k in GLOBAL_KINDS or k.startswith(("type_", "rel_", "property_", "schema")) \
                or ("subject" in k and k not in SUBJECT_KINDS) or k.startswith("redact"):
            return None
        p = _props(r.get("payload"))
        if k in IDENTITY_KINDS or k in SUBJECT_KINDS:
            # I3: a merge / alias re-derives the surviving entity (and every entity that is gone,
            # below); a subject change, the old and new subject (`_update` re-reads it) and
            # the entity a subject link names
            identity = identity or k in IDENTITY_KINDS
            et = p.get("entity_type") or "organization"
            for key in (p.get("winner_key"), p.get("canonical_key"), p.get("entity_key"),
                        p.get("subject")):
                if key is None:
                    continue
                try:
                    eid = store.find_endpoint_id(et if key != p.get("subject") else "organization",
                                                 key)
                except Exception:  # noqa: BLE001
                    eid = None
                if eid:
                    ids.add(eid)
            continue
        if k == "entity":
            try:
                eid = store.find_endpoint_id(r["entity_type"], r["entity_key"])
            except Exception:  # noqa: BLE001
                eid = None
            if eid:
                ids.add(eid)
            continue
        if k == "relationship":
            for t, kk in ((p.get("from_type"), p.get("from_key")),
                          (p.get("to_type"), p.get("to_key"))):
                try:
                    eid = store.find_endpoint_id(t, kk)
                except Exception:  # noqa: BLE001
                    eid = None
                if eid:
                    ids.add(eid)
            continue
        if k in ("demotion", "promotion"):
            tg = p.get("target") or {}
            for t, kk, nk in ((tg.get("entity_type"), tg.get("key"), tg.get("natural_key")),
                              (tg.get("from_type"), tg.get("from_key"), tg.get("from_natural_key")),
                              (tg.get("to_type"), tg.get("to_key"), tg.get("to_natural_key"))):
                if not t:
                    continue
                try:
                    eid = (store.find_entity_id(t, nk) if nk is not None
                           else store.find_endpoint_id(t, kk))
                except Exception:  # noqa: BLE001
                    eid = None
                if eid:
                    ids.add(eid)
            docs |= _doc_ids_of(tg)
            continue
        docs |= _doc_ids_of(p)
    for (t, col), mark in zip(_MARKED, pmarks):
        if col is None:
            for r in _rows(store, "SELECT DISTINCT target_type t, target_key k FROM "
                                  "table_record_link WHERE rowid > %s", (int(mark),)):
                prev.setdefault("_keys", set()).add((r["t"], r["k"]))
            continue
        ids |= {r["e"] for r in _rows(store, f"SELECT DISTINCT {col} AS e FROM {t} WHERE rowid > %s",
                                      (int(mark),))}
    if docs:
        ids |= {r["entity_id"] for r in _in(store, "SELECT DISTINCT entity_id FROM mention WHERE "
                                                    "doc_id IN ({marks})", docs)}
        ids |= {r["subject_id"] for r in _in(store, "SELECT DISTINCT subject_id FROM observation "
                                                     "WHERE doc_id IN ({marks})", docs)}
        for d in docs:
            ids |= prev["doc_ents"].get(d, set())
        keys = {(r["t"], r["k"]) for r in _in(store, "SELECT DISTINCT l.target_type t, "
                                                      "l.target_key k FROM table_record_link l JOIN "
                                                      "table_record r ON r.record_id = l.record_id "
                                                      "WHERE r.doc_id IN ({marks})", docs)}
        prev.setdefault("_keys", set()).update(keys)
    if identity:
        # the losers of a merge are gone: re-derived (dropped), and every resolution the memo
        # cached to them forgotten (their keys now resolve to the winner)
        live = {r["entity_id"] for r in _rows(store, "SELECT entity_id FROM entity")}
        gone = set(prev["info"]) - live
        ids |= gone
        memo = prev.get("memo")
        if memo is not None:
            for k_, v_ in list(memo.items()):
                if v_ in gone:
                    memo.pop(k_, None)
    # table records: entities named by changed records, and by every record of a changed
    # document (a re-expansion deletes rows, which a rowid watermark cannot see)
    keys = prev.pop("_keys", set())
    if keys:
        names = prev.get("names")
        if names is None:
            names = _name_index(store, prev["spec"])
            prev["names"] = names
        for tk in keys:
            ids |= names.get(tk, set())
    return ids


def _name_index(store, spec: Spec) -> Dict[Tuple[str, str], Set[str]]:
    types = sorted(spec.all_types)
    out: Dict[Tuple[str, str], Set[str]] = collections.defaultdict(set)
    if not types:
        return out
    m = ",".join("%s" for _ in types)
    for e in _rows(store, f"SELECT entity_id, entity_type, natural_key, properties FROM entity "
                          f"WHERE entity_type IN ({m})", tuple(types)):
        out[(e["entity_type"], _key_of(_name(e, _props(e.get("properties")))))].add(e["entity_id"])
    return out


def _update(store, state: Dict[str, Any], dirty: Set[str]) -> None:
    """Re-derive `dirty` (and the relation neighbours of every entity whose base door moved)."""
    WORK["incremental"] += 1
    spec = state["spec"]
    fam = _families(store)
    if fam != state["fam"]:
        moved = {d for d in set(fam) | set(state["fam"]) if fam.get(d) != state["fam"].get(d)}
        for d in moved:
            dirty |= state["doc_ents"].get(d, set())
        state["fam"] = fam
    dsig = tuple(_rows(store, "SELECT COUNT(*) AS n, COALESCE(MAX(rowid), 0) AS m FROM "
                              "document")[0].values()) if _rows(store, "SELECT 1 FROM document "
                                                                      "LIMIT 1") else ()
    if dsig != state.get("dsig"):
        # a new document can spell out an acronym: its holders are re-read
        dirty |= {e for e, b in state["info"].items() if b.get("acronym")}
        state["dsig"] = dsig
    # the table door's evidence: names whose set of documents moved (a document's records were
    # replaced — rows a rowid watermark cannot see were deleted — or a column became a dataset)
    linked = _linked(store)
    old_linked = state.get("linked") or {}
    if linked is not old_linked:
        moved_keys = {k for k in set(linked) | set(old_linked) if linked.get(k) != old_linked.get(k)}
        if moved_keys:
            names = state.get("names")
            if names is None:
                names = state["names"] = _name_index(store, spec)
            for k in moved_keys:
                dirty |= names.get(k, set())
        state["linked"] = linked
    read, weak, weak_edges = _fold_index(store, spec, state["memo"])
    old_read = state["read"]
    dirty |= {e for e in set(read) | set(old_read) if read.get(e) != old_read.get(e)}
    dirty |= weak ^ state["weak"]
    for (_k, a, b) in weak_edges ^ state["weak_edges"]:
        dirty |= {a, b}
    state.update(read=read, weak=weak, weak_edges=weak_edges)
    store._spine_explicit = set()
    person = _person_entities(store, spec)
    explicit = set(getattr(store, "_spine_explicit", None) or ()) & person
    dirty |= person ^ state["person"]
    dirty |= explicit ^ state.get("explicit", set())
    state["person"] = person
    state["explicit"] = explicit
    subject = _subject_id(store)
    if subject != state["subject"]:
        dirty |= {x for x in (subject, state["subject"]) if x}
        state["subject"] = subject
    ids = sorted(dirty)
    WORK["entities"] += len(ids)
    fresh = _basis(store, ids, spec, fam, {e: read[e] for e in ids if e in read})
    for eid in ids:
        if eid not in fresh:                      # the entity is gone (deleted / merged away)
            state["info"].pop(eid, None)
            state["base"].pop(eid, None)
            continue
        if eid in weak:
            fresh[eid]["weak"] = True
        state["info"][eid] = fresh[eid]
        state["base"][eid] = _base_door(eid, fresh[eid], spec, person, subject, explicit)
    # adjacency of the dirty entities, re-read
    adj = state["adj"]
    for eid in ids:
        for n in adj.pop(eid, set()):
            adj.get(n, set()).discard(eid)
    for a, b in _edges(store, spec, ids, weak_edges):
        if a in state["info"] and b in state["info"]:
            adj[a].add(b)
            adj[b].add(a)
    # mention index of the dirty entities
    if ids:
        for r in _in(store, "SELECT DISTINCT doc_id, entity_id FROM mention WHERE entity_id IN "
                            "({marks})", ids):
            state["doc_ents"][r["doc_id"]].add(r["entity_id"])
    state.pop("names", None)


def admission(store, wait: Optional[bool] = None) -> Admission:
    """The current admission for `store` (cached; incremental after the first build).

    `wait=None`: inline unless stale-while-revalidate is on (`_async`). Async: an incremental
    change is applied at once (it is proportional to the change); a full build — the first one,
    or after a global event — runs ONCE in the background and the read gets the last snapshot
    (in memory, else the persisted one, else the inactive view marked `building`)."""
    if not enabled():
        return INACTIVE
    spec = spec_for(_topology(store))
    if spec is None or not spec.types:
        return INACTIVE
    sig = _sig(store)
    hit = getattr(store, "_spine_cache", None)
    if hit is not None and hit[0] == sig and hit[1] == spec.key() and sig[0][0] != -1:
        return hit[2]
    if wait is None:
        wait = not _async()
    if wait:
        bg = getattr(store, "_spine_bg", None)
        if bg is not None and bg.is_alive() and bg is not threading.current_thread():
            bg.join()
        return _admission_now(store, spec, sig, full_ok=True)
    if hit is not None and hit[1] == spec.key() and _same_rewrites(hit[0], sig) and _async() \
            and _external_only(store):
        # cg159: an "incremental" update re-reads the whole fold index, the identifier table,
        # the families and the people (`_update`): 100+ s per read during an 800-document import,
        # on the graph request. While only another process (the import workers) wrote since, a
        # read takes the last admission at once and ONE thread brings it level behind, at most
        # every CG_LASTGOOD_MIN_INTERVAL_S. Never across a rewrite (the log's rewrite counter), and
        # never to this process's own write (then the update runs here, as before).
        _refresh_behind(store)
        return hit[2]
    fl = _flight(store)
    if not fl.acquire(blocking=False):
        return _last(store, spec)                     # another reader is updating: no waiting
    try:
        bg = getattr(store, "_spine_bg", None)
        if bg is not None and bg.is_alive():
            return _last(store, spec)
        got = _admission_now(store, spec, sig, full_ok=False)
        if got is not None:
            return got
        _start_background(store, spec)
        return _last(store, spec)
    finally:
        fl.release()


def admission_for_display(store) -> Admission:
    """cg163: the admission for a screen that only FILTERS by it (the Conflicts page drops
    conflicts about mentions). On the desktop (`_async`) the cached admission is returned at once
    whenever one of the same spec exists with no log rewrite since - also after a write of this
    process - and one thread brings it level behind (cg159's refresher). `admission` instead ran
    the whole-fold `_update` on the request after any own write: 100+ s during an import. Off the
    desktop, or with no cached admission: `admission(store)`, unchanged."""
    if not enabled() or not _async():
        return admission(store)
    try:
        spec = spec_for(_topology(store))
    except Exception:  # noqa: BLE001
        return admission(store)
    if spec is None or not spec.types:
        return admission(store)
    sig = _sig(store)
    hit = getattr(store, "_spine_cache", None)
    if hit is not None and hit[1] == spec.key() and _same_rewrites(hit[0], sig):
        if hit[0] != sig:
            _refresh_behind(store)
        return hit[2]
    return admission(store)


def _same_rewrites(a, b) -> bool:
    """Both signatures were taken with no log rewrite between them (redaction, purge, retract)."""
    try:
        la, lb = a[0], b[0]
        return len(la) >= 3 and len(lb) >= 3 and la[0] != -1 and la[2] == lb[2] and lb[0] >= la[0]
    except Exception:  # noqa: BLE001
        return False


def _own_count(store) -> Optional[int]:
    try:
        from .derived import _own_changes
        return _own_changes(store)
    except Exception:  # noqa: BLE001
        return None


def _mark_level(store, own0: Optional[int]) -> None:
    """The cached admission includes this process's writes up to `own0` (taken before it read)."""
    try:
        store.__dict__.setdefault("_derived_marks", {})["spine_admission"] = own0
    except Exception:  # noqa: BLE001
        pass


def _external_only(store) -> bool:
    """Only another process wrote since this process last brought the admission level."""
    try:
        from .derived import external_only
        return external_only(store, "spine_admission")
    except Exception:  # noqa: BLE001
        return False


def _refresh_behind(store) -> None:
    """One background thread per store brings the cached admission to the newest log, at most every
    min interval, until it is level (cg159)."""
    def refresh():
        spec = spec_for(_topology(store))
        if spec is None or not spec.types:
            return
        if not _flight(store).acquire(timeout=1.0):
            return                                  # a full build or another update: next round
        try:
            got = _admission_now(store, spec, _sig(store), full_ok=False)
            if got is None:
                _start_background(store, spec)
        finally:
            _flight(store).release()
        WORK["behind"] = WORK.get("behind", 0) + 1

    def still_stale() -> bool:
        hit = getattr(store, "_spine_cache", None)
        return hit is not None and hit[0] != _sig(store)
    try:
        from . import lastgood
        lastgood.refresh_behind(store, "spine_admission", refresh, still_stale)
    except Exception:  # noqa: BLE001
        log.debug("spine refresh behind failed", exc_info=True)


def _admission_now(store, spec: Spec, sig, full_ok: bool) -> Optional[Admission]:
    """Bring the cached state to `sig` here and now; with `full_ok=False` return None when that
    needs a full build (the caller schedules it)."""
    with _flight(store):
        own0 = _own_count(store)
        hit = getattr(store, "_spine_cache", None)
        if hit is not None and hit[0] == sig and hit[1] == spec.key() and sig[0][0] != -1:
            return hit[2]
        state = getattr(store, "_spine_state", None)
        try:
            if state is None or state["spec"].key() != spec.key():
                if not full_ok:
                    return None
                state = _new_state(store, spec)
            else:
                dirty = _dirty(store, state, sig)
                if dirty is None:
                    if not full_ok:
                        return None
                    state = _new_state(store, spec)
                else:
                    _update(store, state, dirty)
            state["sig"] = sig
            got = _finish(state)
        except Exception:  # noqa: BLE001 - admission decorates; a failure shows every node
            log.warning("spine admission failed", exc_info=True)
            return INACTIVE
        try:
            store._spine_state = state
            store._spine_cache = (sig, spec.key(), got)
        except Exception:  # noqa: BLE001
            pass
        _mark_level(store, own0)
        _persist(store, sig, spec, got)
        return got


def _start_background(store, spec: Spec) -> None:
    """ONE background full build per store (single-flight); swaps in when done."""
    with _LOCK:
        bg = getattr(store, "_spine_bg", None)
        if bg is not None and bg.is_alive():
            return

        def run():
            try:
                from . import bgpriority
                bgpriority.mark()
            except Exception:  # noqa: BLE001
                pass
            try:
                own0 = _own_count(store)
                sig = _sig(store)                 # taken BEFORE the build: later changes re-apply
                state = _new_state(store, spec)
                state["sig"] = sig
                got = _finish(state)
                with _flight(store):
                    store._spine_state = state
                    store._spine_cache = (sig, spec.key(), got)
                    _mark_level(store, own0)
                _persist(store, sig, spec, got, force=True)
            except Exception:  # noqa: BLE001 - the next read tries again
                log.warning("background spine admission failed", exc_info=True)
        th = threading.Thread(target=run, name="cg-spine-admission", daemon=True)
        try:
            store._spine_bg = th
        except Exception:  # noqa: BLE001
            pass
        th.start()


def warm(store, throttle: bool = False) -> None:
    """Build the admission now (the engine's memory-open warm-up thread calls this).

    cg150: with `throttle` (the graph snapshot's background build), a spine that already stands is
    not rebuilt again within `CG_LASTGOOD_MIN_INTERVAL_S` while the log keeps moving: the snapshot
    is drawn from the last admission (the same stale-while-revalidate the reads already use), and
    the next build, at least that far on, brings it level - so an import's every event does not
    start a whole-project "deciding which entities belong" pass."""
    import time as _time
    if throttle and getattr(store, "_spine_state", None) is not None and _async():
        from . import lastgood
        last = getattr(store, "_spine_warm_at", 0.0) or 0.0
        rw = lastgood._rewrites(lastgood._sig(store))
        if _time.monotonic() - last < lastgood.min_interval() and \
                rw == getattr(store, "_spine_warm_rw", None):     # never across a redaction
            return
    t0 = _time.monotonic()
    try:
        admission(store, wait=True)
    except Exception:  # noqa: BLE001
        log.debug("warming the spine admission failed", exc_info=True)
    try:
        store._spine_warm_at = _time.monotonic()
        from . import lastgood as _lg
        store._spine_warm_rw = _lg._rewrites(_lg._sig(store))
        from . import enginelog
        enginelog.recompute("spine_warm", _time.monotonic() - t0, "snapshot_build")
    except Exception:  # noqa: BLE001
        pass


def _spec_json(spec: Spec):
    return json.loads(json.dumps(spec.key()))


def _persist(store, sig, spec: Spec, got: Admission, force: bool = False) -> None:
    """Save the snapshot beside the memory (derived.py) so a fresh process serves it at once —
    only where stale reads are served (`_async`), at most every 60 s unless `force`."""
    if not got.active or not _async():
        return
    import time as _time
    now = _time.monotonic()
    last = getattr(store, "_spine_saved", 0.0) or 0.0
    if not force and now - last < 60.0:
        return
    try:
        store._spine_saved = now
        from .derived import save_async
        save_async(store, SNAPSHOT, json.loads(json.dumps(sig)), {
            "spec": _spec_json(spec), "doors": dict(got.doors),
            "mentions": sorted(got.mentions), "stats": got.stats,
            "weak_edges": sorted([list(e) for e in got.weak_edges])})
    except Exception:  # noqa: BLE001
        log.debug("could not persist the spine admission", exc_info=True)


def _last(store, spec: Spec) -> Admission:
    """The last admission there is: in memory, else persisted, else inactive (`building`)."""
    hit = getattr(store, "_spine_cache", None)
    if hit is not None and hit[1] == spec.key():
        return hit[2]
    try:
        from .derived import load
        obj = load(store, SNAPSHOT, None)
    except Exception:  # noqa: BLE001
        obj = None
    if isinstance(obj, dict) and obj.get("spec") == _spec_json(spec):
        doors = dict(obj.get("doors") or {})
        st = dict(obj.get("stats") or {})
        st["stale"] = True
        return Admission(True, set(doors), doors, set(obj.get("mentions") or ()), st, spec,
                         {tuple(e) for e in obj.get("weak_edges") or ()})
    return Admission(False, set(), {}, set(), {"active": False, "building": True}, None)


def compute(store) -> Admission:
    """The full derivation, no cache (tests compare it with `admission`)."""
    if not enabled():
        return INACTIVE
    spec = spec_for(_topology(store))
    if spec is None or not spec.types:
        return INACTIVE
    state = _new_state(store, spec)
    return _finish(state)


def reset(store) -> None:
    for a in ("_spine_state", "_spine_cache", "_spine_topo", "_spine_saved"):
        try:
            setattr(store, a, None)
        except Exception:  # noqa: BLE001
            pass


def _flight(store):
    with _LOCK:
        fl = getattr(store, "_spine_flight", None)
        if fl is None:
            fl = threading.RLock()
            try:
                store._spine_flight = fl
            except Exception:  # noqa: BLE001
                pass
        return fl


# ── reads for the surfaces ──────────────────────────────────────────────────────────────────

def node_ids(store) -> Optional[Set[str]]:
    """The admitted entity ids, or None when admission is not active (every entity is a node)."""
    a = admission(store)
    return a.admitted if a.active else None


def also_mentioned(store, entity_ids: Iterable[str], limit: int = 20) -> List[Dict[str, Any]]:
    """Of `entity_ids`, the ones that are mentions (not nodes), named, in the order given — for a
    document or entity page's "also mentioned" line."""
    a = admission(store)
    if not a.active:
        return []
    ids = [e for e in dict.fromkeys(entity_ids) if e not in a.admitted]
    if not ids:
        return []
    from .display import display_name
    out = []
    for r in _in(store, "SELECT entity_id, entity_type, natural_key, properties FROM entity "
                        "WHERE entity_id IN ({marks})", ids[:400]):
        out.append({"entity_id": r["entity_id"], "type": r["entity_type"],
                    "name": display_name({**r, "properties": _props(r.get("properties"))})})
    # M7: the caller's order (get_document: most mentioned in the document first)
    rank = {e: i for i, e in enumerate(ids)}
    out.sort(key=lambda x: (rank.get(x["entity_id"], len(rank)), str(x["name"]).casefold()))
    return out[:limit]


def spec_of(store) -> Optional[Spec]:
    """The active spine of `store`'s memory, or None (admission off / no spine declared)."""
    if not enabled():
        return None
    spec = spec_for(_topology(store))
    return spec if spec is not None and spec.types else None


def finding_reaches_graph(spec: Optional[Spec], change: Any) -> bool:
    """Can this finding ever become part of the graph? An entity finding of a non-spine type and
    a relationship that is not a spine relation (an end that is not a spine type) only ever add
    to mentions — they are not a question for the curator or a person (Graph 2.0 D2: the queues
    count the spine only). Identity and schema decisions on spine types always reach it."""
    if spec is None or not isinstance(change, dict):
        return True
    kind = change.get("kind")
    if kind == "relationship":
        return change.get("rel_key") in spec.relations
    et = change.get("entity_type")
    if kind in ("entity", "merge", "alias") and et:
        return et in spec.all_types
    return True
