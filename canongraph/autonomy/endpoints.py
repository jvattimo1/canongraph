"""The import-time endpoint policy (cg34): a relationship whose endpoint is not a node never waits
for a person.

WHY. On a real memory after a full-folder import, Needs you held ~2,700 findings and the largest
single reason was "Needs its endpoint": an edge such as `widgets → open sky (ships_in)` or
`Office Manager → governance (advises_on)` whose second end was never filed as a node — most of them prose
noise, 685 of 831 missing ends with no entity finding at all. The cg32 set-aside pass would have
taken many of them out, but it runs only when a batch has fully drained, and on a memory that keeps
importing that can be hours: in the meantime the person sees the flood. This pass decides each such
edge when its document is extracted (and again at the end of every batch), deterministically and
without a model:

  FILE THE ENDPOINT — the missing end is a well-formed proper NAME of its type (admission's lexical
  and junk-shape gates, a capital, not a heading / category / ordinary word / unexplained acronym the
  memory itself shows, not a product filed as an organization, never a name a person rejected) AND
  it is corroborated: written the same way (case-sensitive, whole words) at least twice across the
  memory's text, or the edge is a table row (a cell its column types). The endpoint is then created
  TENTATIVELY — the extractor's own pending finding for it is accepted, or a new finding citing the
  name inside the edge's quote is filed and accepted — under the ordinary policy accept path (trust
  `tentative`, rule `endpoint_corroborated`, labelled unreviewed, undoable with its extraction's
  activity group). The edge itself is then decided by the ordinary autonomy policy (`sweep`) like
  any other finding: it lands tentative when it passes every gate, and otherwise stays a doubt
  with the policy's own reason.

  SET THE EDGE ASIDE — anything else (a common noun, a role, a label, a one-off mention): the edge
  gets cg32's `set_aside` status with the existing `endpoint_never_filed` reason (actor
  `policy:set-aside`, reversible, findable under Set aside). It comes back by itself when its
  endpoint lands (`volume.plan_set_aside` uses the SAME verdict, so the two passes never fight).

Switch: `CG_ENDPOINT_POLICY=off` (env) restores the old behaviour exactly — the edge waits in the
queue as "Needs its endpoint" and the batch-end set-aside treats a live pending finding as alive.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

RULE = "endpoint_corroborated"
EXTRACTOR = "endpoint"
MIN_MENTIONS = 2
MAX_WORDS = 6
MAX_CHARS = 64
# extractors whose edges this policy decides (an agent's or the local model's edge is a statement
# by someone, never set aside by the engine — volume.SET_ASIDE_EXTRACTORS minus "model")
EDGE_EXTRACTORS = ("gliner2", "pattern", "table")
# a first word that makes a capitalised phrase a description, not a name
_QUANT_HEAD = frozenset("""
every all any each some most many several other another various certain such no none both either
neither this that these those our their its his her my your third second first new old key main
one two three four five six seven eight nine ten defective replacement relevant applicable
""".split())
# The kinds of thing an edge's endpoint may be FILED as from a quote alone: named things. Every
# other kind (a project, module, document, task, deal, dataset, topic, repository …) is named by
# whatever a document calls it — measured on a real memory, the endpoints of those kinds that read
# as names were headings, role titles and section labels ("Account Manager" as a project, "Annex
# 2" as a repository, "STRICTLY PRIVATE" as a module) — so their edges are set aside unless
# a table row types them.
FILEABLE_TYPES = frozenset({"person", "organization", "place", "product", "service", "technology",
                            "fund", "company", "vendor", "customer"})
# the last word of an ORGANIZATION-typed span that makes it a programme, a product, a place or a
# unit rather than a company ("Harbor Program", "Lumen Finder"; "Kestrel House North" is caught by
# the type check below)
_ORG_NOT_TAILS = frozenset("""
program programme project initiative assistant house building office floor unit desk tool tools
edition finder tracker portal app apps suite platform module modules system systems solution
enterprise
service services api apis data dashboard report reports chat bot
""".split())
# words that make a person-typed span a job title, not a person ("Head of Pricing", "Chief
# Technical Officer", "UK Secretary of State", "Compliance Specialist")
_TITLE_WORDS = frozenset("""
head chief officer manager director lead specialist secretary engineer analyst president vice
partner principal associate consultant counsel advisor adviser coordinator administrator assistant
executive controller treasurer architect developer designer owner representative rep agent
underwriter accountant auditor clerk supervisor superintendent minister commissioner chair
chairman chairwoman founder cto ceo cfo coo cio cmo cro cpo ciso vp svp evp md
""".split())


def enabled() -> bool:
    return (os.getenv("CG_ENDPOINT_POLICY") or "on").strip().lower() not in ("0", "off", "false",
                                                                             "no")


def _norm(x) -> str:
    return " ".join(str(x or "").split()).casefold()


# ── the verdict on one missing endpoint ─────────────────────────────────────────────────────

def shape_reason(entity_type: str, name: str, table: bool = False) -> Optional[str]:
    """Why `name` cannot be FILED as a node of `entity_type` by its SHAPE alone — or None when it
    reads as a proper name of a named kind. Pure (no store). `table`: a table row typed it by its
    column (the column heading says what it is), so only admission's own gates apply."""
    from ..admission import acronym_letters, person_name_shape, reject_reason
    from ..spotter import looks_like_a_name
    raw = str(name or "")
    n = " ".join(raw.split())
    if not n:
        return "no name"
    why = reject_reason(entity_type or "", raw)
    if why:
        return why
    if not looks_like_a_name(n):
        return "a common noun, not a name"
    if table:
        return None
    words = n.split()
    if len(words) > MAX_WORDS or len(n) > MAX_CHARS:
        return "a phrase, not a name"
    if entity_type not in FILEABLE_TYPES:
        return f"a {entity_type or 'thing'} is named by whatever a document calls it — not filed " \
               "from a quote alone"
    head = words[0].casefold().strip("\"'(")
    if head in _QUANT_HEAD or head[:1].isdigit():
        return "a description (it starts with a number, quantifier or determiner), not a name"
    if words[0][:1].islower() and not any(c.isupper() for c in words[0][1:]):
        return "a description (it starts with a lowercase word), not a name"
    last = words[-1].strip("\"'()[]{}.,;:!?")
    if len(words) > 1 and last.isalpha() and last.islower():
        from ..admission import _LOWER_TAIL_OK
        if last.casefold() not in _LOWER_TAIL_OK:
            return "a phrase ending in a common noun, not a name"
    if any(c.isdigit() for c in n) and entity_type not in ("product", "technology", "service"):
        return "a code or a number, not a name"
    if "/" in n and not all(p[:1].isupper() for p in re.split(r"\s*/\s*", n) if p):
        return "a pair of terms joined by a slash, not one name"
    if "/" in n and entity_type not in ("product", "technology", "service"):
        return "two names joined by a slash, not one name"
    if acronym_letters(n) is not None or (len(words) == 1 and n.isupper()) or (
            len(words) == 1 and len(n) <= 4 and sum(c.isupper() for c in n) >= 2):
        return "an acronym — filed from a table or by a person, never from a quote alone"
    if len(words) == 1 and "-" in n:
        parts = [x for x in n.split("-") if x]
        if len(parts) > 1 and all(x.islower() for x in parts[1:]):
            return "a hyphenated term, not a name"
    if entity_type == "organization":
        from ..admission import _LOWER_TAIL_OK
        from ..gazetteer import is_place
        # "Tidecrest Enterprise (TCE)": the name's own acronym in parentheses is not its tail
        named = [w for w in words if not re.fullmatch(r"\([A-Z0-9&.\-]{2,8}\)", w)] or words
        tail = named[-1].strip("\"'()[]{}.,;:!?").casefold()
        last = named[-1]
        if len(named) > 1 and tail in _ORG_NOT_TAILS:
            return f"“{last}” names a programme, product or unit, not an organization"
        core = [w for w in words if w.casefold().strip(".,") not in _LOWER_TAIL_OK]
        if len(core) < len(words) and core and is_place(" ".join(core)):
            return "a place with a legal form, not a company's name"
    if entity_type == "person":
        why = person_name_shape(n)
        if why:
            return why
        if len(words) < 2:
            return "a single word is not a person's full name"
        if any(w.casefold().strip(".,") in _TITLE_WORDS for w in words):
            return "a job title, not a person"
        if any(w.isupper() and len(w) > 1 for w in words):
            return "capitals, not a personal name"
    return None


class Evaluator:
    """Shared per pass: the memory's text evidence, mention counts (cached per name) and what a
    person rejected. Built lazily — a pass with nothing to decide reads nothing."""

    def __init__(self, S, fold=None):
        from .logfold import cached
        self.S = S
        self.s = S._store()
        self.fold = fold or cached(self.s)
        self._ev = None
        self._names = None
        self._occ: Dict[str, Tuple[int, Set[str]]] = {}
        self._rejected: Optional[Set[Tuple[str, str]]] = None
        self._has_tech = None
        self._types: Optional[Dict[str, Set[str]]] = None
        self._edge_types: Optional[Dict[str, Set[str]]] = None
        self._cache: Dict[Tuple[str, str, bool], Tuple[str, str]] = {}

    # the memory's own evidence about names (admission.MemoryEvidence) — read once per pass
    @property
    def ev(self):
        if self._ev is None:
            from ..admission import MemoryEvidence
            self._ev = MemoryEvidence(self.s)
        return self._ev

    @property
    def names(self) -> Set[str]:
        if self._names is None:
            out: Set[str] = set()
            try:
                for r in self.s.query("SELECT json_extract(properties, '$.name') AS n FROM entity "
                                      "WHERE demoted = 0"):
                    if r.get("n"):
                        out.add(_norm(r["n"]))
            except Exception:  # noqa: BLE001
                pass
            self._names = out
        return self._names

    def rejected(self) -> Set[Tuple[str, str]]:
        """(type, name) of entity findings a PERSON or an agent rejected — never re-created."""
        if self._rejected is None:
            out: Set[Tuple[str, str]] = set()
            for pid, res in self.fold.resolutions.items():
                if res.get("status") != "rejected":
                    continue
                ch = (self.fold.proposals.get(pid) or {}).get("change") or {}
                if ch.get("kind") == "entity":
                    out.add((ch.get("entity_type") or "", _norm(ch.get("entity_key"))))
            self._rejected = out
        return self._rejected

    def mentions(self, name: str) -> Tuple[int, Set[str]]:
        """(occurrences, documents) of `name` written exactly so (case-sensitive, whole words)
        anywhere in the memory's chunks. FTS narrows; the exact check decides."""
        key = " ".join(str(name or "").split())
        if key in self._occ:
            return self._occ[key]
        toks = re.findall(r"\w+", key)
        n, docs = 0, set()
        if toks:
            phrase = '"' + " ".join(toks).replace('"', '""') + '"'
            pat = re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in key.split()) + r"(?!\w)")
            try:
                if hasattr(self.s, "fts_phrase_rows"):     # flip-safe (cg71 review M2)
                    rows = self.s.fts_phrase_rows(phrase, 400)
                else:
                    tbl, mq = self.s.fts_match(phrase) if hasattr(self.s, "fts_match") else ("chunk_fts", phrase)
                    rows = self.s.query(f"SELECT doc_id, text FROM {tbl} WHERE {tbl} MATCH ? "
                                        "LIMIT 400", (mq,))
            except Exception:  # noqa: BLE001 - an FTS syntax the tokenizer refuses: count nothing
                rows = []
            for r in rows:
                k = len(pat.findall(r.get("text") or ""))
                if k:
                    n += k
                    docs.add(r.get("doc_id"))
        self._occ[key] = (n, docs)
        return self._occ[key]

    def edge_types(self) -> Dict[str, Set[str]]:
        """name -> the types undecided prose edges give it (a name read as a service by one edge
        and an organization by another is ambiguous: none of them files it)."""
        if self._edge_types is None:
            out: Dict[str, Set[str]] = {}
            for pid, p in self.fold.proposals.items():
                ch = p.get("change") or {}
                if ch.get("kind") != "relationship" or (p.get("signals") or {}).get("table"):
                    continue
                if (self.fold.resolutions.get(pid) or {}).get("status") in ("accepted",
                                                                            "rejected"):
                    continue
                for side in ("from", "to"):
                    out.setdefault(_norm(ch.get(side + "_key")), set()).add(
                        ch.get(side + "_type") or "")
            self._edge_types = out
        return self._edge_types

    def known_types(self, name: str) -> Set[str]:
        """The types the memory holds `name` under — a node, or an extractor's finding that is not
        rejected. An edge typing it as something else is typed wrong (the extraction-time rule
        `server._spotter_pass` applies within a document, here across the memory)."""
        if self._types is None:
            idx: Dict[str, Set[str]] = {}
            try:
                for r in self.s.query("SELECT entity_type, json_extract(properties, '$.name') AS n"
                                      " FROM entity WHERE demoted = 0"):
                    if r.get("n"):
                        idx.setdefault(_norm(r["n"]), set()).add(r["entity_type"])
            except Exception:  # noqa: BLE001
                pass
            for pid, p in self.fold.proposals.items():
                ch = p.get("change") or {}
                if ch.get("kind") != "entity" or (self.fold.resolutions.get(pid) or {}).get(
                        "status") == "rejected":
                    continue
                if (p.get("signals") or {}).get("extractor") == EXTRACTOR:
                    continue            # this policy's own filings never vote on a type
                idx.setdefault(_norm(ch.get("entity_key")), set()).add(ch.get("entity_type"))
            self._types = idx
        return self._types.get(_norm(name)) or set()

    def common_phrase(self, name: str) -> Optional[str]:
        """A capitalised phrase every word of which the memory's own documents write in lowercase
        (≥ 3 times each): a heading or a label in Title Case ("Mobile Client", "Field Sales",
        "Partner Updates"), not a name."""
        from ..admission import COMMON_MIN_LOWER, _CONNECTORS
        words = [w.strip("\"'()[]{}.,;:!?") for w in str(name or "").split()]
        words = [w for w in words if w and w.casefold() not in _CONNECTORS]
        if not words or not all(w.isalpha() for w in words):
            return None
        if all(self.ev.lowercase_uses(w.casefold()) >= COMMON_MIN_LOWER for w in words):
            return "ordinary words the documents also write in lowercase — a heading or a label"
        return None

    def has_technology_type(self) -> bool:
        if self._has_tech is None:
            try:
                self._has_tech = any(e.key == "technology" for e in
                                     getattr(self.S._topo(), "entities", []) or [])
            except Exception:  # noqa: BLE001
                self._has_tech = True
        return self._has_tech

    def verdict(self, entity_type: str, name: str, table: bool = False,
                finding_docs: Iterable[str] = ()) -> Tuple[str, str]:
        """("file", why) or ("aside", why) for an endpoint that is not a node."""
        k = (entity_type or "", _norm(name), bool(table))
        if k in self._cache:
            return self._cache[k]
        out = self._verdict(entity_type or "", str(name or ""), table, set(finding_docs or ()))
        self._cache[k] = out
        return out

    def _verdict(self, etype: str, name: str, table: bool, fdocs: Set[str]) -> Tuple[str, str]:
        from ..admission import quality_reason
        from .. import products as _products
        why = shape_reason(etype, name, table)
        if why:
            return "aside", why
        if not table:
            why = self.common_phrase(name)
            if why:
                return "aside", why
        if (etype, _norm(name)) in self.rejected():
            return "aside", "a person (or the reviewing agent) rejected this name before"
        if not table:
            seen = self.edge_types().get(_norm(name)) or set()
            if len(seen) > 1:
                return "aside", ("the waiting edges read it as " + " and as ".join(sorted(seen))
                                 + " — its type is not settled")
            other = self.known_types(name)
            if other and etype not in other:
                return "aside", ("the memory knows this name as a " + " / ".join(sorted(other))
                                 + f", not a {etype}")
        if etype == "organization" and _products.enabled():
            p = _products.name_signal(name, self.has_technology_type())
            if p:
                return "aside", f"reads as a product, not an organization ({p})"
        q = quality_reason(etype, name, {"table"} if table else {EXTRACTOR}, self.ev, self.names)
        if q:
            return "aside", q
        if table:
            return "file", "a table row names it in a column that types it"
        occ, docs = self.mentions(name)
        docs = set(docs) | fdocs
        if occ >= MIN_MENTIONS or len(docs) >= 2:
            return "file", (f"a proper name written {occ} times in {len(docs)} "
                            f"document{'s' * (len(docs) != 1)}")
        return "aside", "a name mentioned once — not corroborated"


# ── the plan ────────────────────────────────────────────────────────────────────────────────

def _endpoint_exists(s, etype: str, key: str) -> bool:
    from . import trust as _trust
    try:
        eid = _trust._endpoint_id(s, etype, key)
    except Exception:  # noqa: BLE001
        return False
    return bool(eid and s.entities_by_ids([eid]))


def plan(S, fold=None, only: Optional[Iterable[str]] = None,
         ev: Optional[Evaluator] = None) -> Dict[str, Any]:
    """{file: {(type, norm): {...}}, aside: {pid: detail}, edges_to_sweep: [pid], considered}.

    Considers pending relationship findings by an extractor (and ones the policy set aside as
    `endpoint_never_filed`, whose endpoint may since have earned a place), restricted to `only`."""
    from .features import extractor_of
    from .logfold import cached
    s = S._store()
    fold = fold or cached(s)
    ev = ev or Evaluator(S, fold)
    only_set = set(only) if only is not None else None
    status: Dict[str, str] = {}
    try:
        for r in s.query("SELECT proposal_id, status FROM proposal WHERE status IN "
                         "('pending', 'set_aside')"):
            status[r["proposal_id"]] = r["status"]
    except Exception:  # noqa: BLE001
        return {"file": {}, "aside": {}, "edges_to_sweep": [], "considered": 0}
    # live entity findings per (type, name): which may be accepted to create the endpoint
    ent_findings: Dict[Tuple[str, str], List[str]] = {}
    ent_docs: Dict[Tuple[str, str], Set[str]] = {}
    for pid, p in fold.proposals.items():
        ch = p.get("change") or {}
        if ch.get("kind") != "entity":
            continue
        k = (ch.get("entity_type") or "", _norm(ch.get("entity_key")))
        for e in list(p.get("evidence") or []) + list(p.get("sightings") or []):
            if isinstance(e, dict) and e.get("doc_id"):
                ent_docs.setdefault(k, set()).add(e["doc_id"])
        if status.get(pid) in ("pending", "set_aside") and pid not in fold.undone:
            ent_findings.setdefault(k, []).append(pid)
    files: Dict[Tuple[str, str], Dict[str, Any]] = {}
    aside: Dict[str, str] = {}
    sweep: List[str] = []
    considered = 0
    exists: Dict[Tuple[str, str], bool] = {}
    for pid, st in status.items():
        if only_set is not None and pid not in only_set:
            continue
        p = fold.proposals.get(pid)
        if p is None or pid in fold.pinned or pid in fold.undone:
            continue
        ch = p.get("change") or {}
        if ch.get("kind") != "relationship" or extractor_of(p) not in EDGE_EXTRACTORS:
            continue
        if st == "set_aside" and (fold.set_aside.get(pid) or {}).get("reason") != \
                "endpoint_never_filed":
            continue
        considered += 1
        table = bool((p.get("signals") or {}).get("table"))
        missing, bad = [], None
        for side in ("from", "to"):
            et, key = ch.get(side + "_type") or "", ch.get(side + "_key") or ""
            ek = (et, _norm(key))
            if ek not in exists:
                exists[ek] = _endpoint_exists(s, et, key)
            if exists[ek]:
                continue
            v, why = ev.verdict(et, key, table, ent_docs.get(ek, ()))
            if v == "aside":
                bad = f"its {'source' if side == 'from' else 'target'} “{key}” — {why}"
                break
            missing.append((ek, et, key, why))
        if bad:
            if st == "pending":
                aside[pid] = bad
            continue
        if not missing:
            if st == "pending":
                sweep.append(pid)          # both ends are nodes now: the policy decides it
            continue
        for ek, et, key, why in missing:
            row = files.setdefault(ek, {"entity_type": et, "name": key, "why": why,
                                        "findings": list(ent_findings.get(ek) or []),
                                        "edges": [], "evidence": [], "table": table})
            row["edges"].append(pid)
            if len(row["evidence"]) < 3:
                for e in p.get("evidence") or []:
                    if isinstance(e, dict) and e.get("doc_id") and e.get("chunk_id"):
                        row["evidence"].append(e)
                        break
        sweep.append(pid)
    return {"file": files, "aside": aside, "edges_to_sweep": sorted(set(sweep)),
            "considered": considered}


# ── applying it ─────────────────────────────────────────────────────────────────────────────

def _finding_name(fold, pid: str) -> str:
    return str(((fold.proposals.get(pid) or {}).get("change") or {}).get("entity_key") or "")


def _name_span(ctx_text: str, span: Dict, name: str) -> Optional[Dict]:
    """The endpoint's own span inside the edge's cited span (exact case first), as evidence."""
    a, b = span.get("char_start"), span.get("char_end")
    if not isinstance(a, int) or not isinstance(b, int) or b > len(ctx_text):
        return None
    seg = ctx_text[a:b]
    for flags in (0, re.IGNORECASE):
        m = re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", seg, flags)
        if m:
            return {"doc_id": span["doc_id"], "chunk_id": span.get("chunk_id"),
                    "char_start": a + m.start(), "char_end": a + m.end()}
    return None


def endpoint_pass(S, only: Optional[Iterable[str]] = None, group: Optional[str] = None
                  ) -> Dict[str, Any]:
    """Run the policy over pending edges (all, or `only`): file corroborated endpoints
    tentatively, set the rest aside, then let the autonomy policy decide the edges whose ends are
    now nodes. One activity group (`group`, else the one in scope, else `endpoints:<head>`)."""
    from . import activity as _activity
    from .engine import sweep as _sweep
    from .logfold import cached
    from .volume import SET_ASIDE_ACTOR, set_aside_mode
    rep: Dict[str, Any] = {"filed": 0, "set_aside": 0, "edges_decided": 0, "considered": 0}
    if not enabled():
        rep["skipped"] = "CG_ENDPOINT_POLICY=off"
        return rep
    if os.getenv("CG_READ_ONLY") == "1":
        rep["skipped"] = "read-only"
        return rep
    s = S._store()
    fold = cached(s)
    pl = plan(S, fold, only)
    rep["considered"] = pl["considered"]
    if not pl["file"] and not pl["aside"] and not pl["edges_to_sweep"]:
        return rep
    gid = group or _activity.current() or f"endpoints:{s.head_event_id()}"
    at = datetime.now(timezone.utc).isoformat()
    with _activity.scope(gid):
        # 1. the endpoints, tentatively: accept a pending finding, or file one and accept it
        to_accept, new_items, new_keys = [], [], []
        docs_text: Dict[str, str] = {}
        for ek, row in sorted(pl["file"].items()):
            # an existing finding of that name is accepted only when it is spelled as a name
            # ("maritime intelligence" is not; the edge's "Maritime Intelligence" may be)
            pid = next((f for f in sorted(row["findings"])
                        if shape_reason(row["entity_type"], _finding_name(fold, f),
                                        bool(row.get("table"))) is None), None)
            if pid is None:
                ev = []
                for span in row["evidence"]:
                    d = span.get("doc_id")
                    if d not in docs_text:
                        try:
                            docs_text[d] = (s.get_document(d) or {}).get("text") or ""
                        except Exception:  # noqa: BLE001
                            docs_text[d] = ""
                    got = _name_span(docs_text[d], span, row["name"])
                    if got:
                        ev.append(got)
                        break
                if not ev:
                    continue
                new_items.append({
                    "change": {"kind": "entity", "entity_type": row["entity_type"],
                               "entity_key": row["name"], "properties": {"name": row["name"]}},
                    "evidence": ev, "confidence": None, "score": None,
                    "rationale": ("The endpoint of " + str(len(row["edges"])) + " relationship "
                                  "finding(s), filed because " + row["why"]),
                    "extra": {"signals": {"extractor": EXTRACTOR, "basis": "endpoint",
                                          "name_like": True, "endpoint_of": row["edges"][:20]}}})
                new_keys.append(ek)
            else:
                to_accept.append((pid, row))
        if new_items:
            S._propose_batch("document_extraction", new_items)
            # content-addressed ids: find what landed by its (type, name) rather than by position
            # (a refused item is skipped in the batch's results)
            want = set(new_keys)
            for pid, p in cached(s).proposals.items():
                ch = p.get("change") or {}
                k = (ch.get("entity_type") or "", _norm(ch.get("entity_key")))
                if ch.get("kind") == "entity" and k in want and \
                        (p.get("signals") or {}).get("extractor") == EXTRACTOR:
                    want.discard(k)
                    to_accept.append((pid, pl["file"][k]))
        batch = []
        for pid, row in to_accept:
            why = f"the endpoint of a relationship finding: {row['why']}"
            res = {"proposal_id": pid, "deduped": False, "auto_accepted": False,
                   "auto_accept_reason": why, "trust": "tentative"}
            block = {"mode": None, "rule": RULE, "reason": why, "override": None,
                     "edges": len(row["edges"])}
            batch.append((res, {"confidence": None}, why, None,
                          {"trust": "tentative", "activity": gid, "policy": block}))
        if batch:
            out = {"auto_accepted": 0}
            S._accept_batch(batch, out)
            rep["filed"] = out["auto_accepted"]
        # 2. the rest of the edges, aside — the same marker the batch-end pass writes
        if pl["aside"] and set_aside_mode(cached(s))["enabled"]:
            ids = sorted(pl["aside"])
            with s.write_lock():
                s.append_events([{"kind": "proposal_set_aside", "actor": SET_ASIDE_ACTOR,
                                  "payload": {"proposal_ids": ids,
                                              "reasons": {i: "endpoint_never_filed" for i in ids},
                                              "details": {i: pl["aside"][i] for i in ids},
                                              "actor": SET_ASIDE_ACTOR,
                                              "activity": "setaside:" + gid,
                                              "at": at, "policy": "endpoints"}}])
                s.apply_incremental(floor=S._demote_floor())
                S._projector().project()
            rep["set_aside"] = len(ids)
        # 3. the edges whose ends are now nodes: the ordinary policy decides each
        if pl["edges_to_sweep"]:
            sw = _sweep(S, pl["edges_to_sweep"])
            rep["edges_decided"] = sw.get("auto_accepted", 0) + sw.get("tentative", 0)
    rep["group_id"] = gid
    if rep["set_aside"]:
        rep["set_aside_group_id"] = "setaside:" + gid
    return rep


def edge_alive(ev: Evaluator, etype: str, key: str, table: bool,
               finding_docs: Iterable[str] = ()) -> bool:
    """For `volume.plan_set_aside`: may an edge wait on this not-yet-a-node end?"""
    return ev.verdict(etype, key, table, finding_docs)[0] == "file"
