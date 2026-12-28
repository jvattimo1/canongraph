"""Contradiction radar (W3-11) — notice when two differently-sourced claims disagree about the
SAME thing, right now, and surface BOTH with their provenance so a human can resolve it.

This module is a PURE, read-only, DETERMINISTIC fold over the event log — the same shape as
``prune.select_candidates``: one ``read_events()`` pass builds a per-source current belief for
every watched (entity, property), then a small pairwise comparison decides which of those beliefs
genuinely disagree. There is NO model, NO embedding, and NO document text anywhere in the path —
the engine stays LLM-free, and selection is METADATA-ONLY (identity, source/actor, confidence,
observed_at), so a prompt-injection string inside a stored document can never manufacture or
suppress a contradiction.

WHAT IT DISTINGUISHES
  * SUPERSESSION — one source revising its own value over time ("was Boston, now New York"), or a
    stale cross-source value the newer assertion simply replaced. NOT a contradiction.
  * CONTRADICTION — two different sources whose CURRENT belief about one single-valued property
    disagrees, close enough in time that neither cleanly superseded the other.

PRECISION IS THE PRODUCT. A noisy list trains the user to ignore it, so every gate below fails
CLOSED (says nothing when unsure); see ``find_contradictions`` for the full list and the v1
boundaries.
"""
import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .backends.log_base import LogStoreBase
from .display import display_name
from .prune import entity_ident
from .topology import Topology

# Beyond this gap between two sources' latest assertions we treat the newer one as having cleanly
# SUPERSEDED the older (the older source simply has not been heard from since) rather than
# contradicting it. Callers can widen it to see everything.
DEFAULT_MAX_GAP_DAYS = 90.0
DEFAULT_LIMIT = 50
# Property values are structured facts, not passages — but a mis-annotated free-text property
# should still never blow the context, so each side's value is capped.
MAX_VALUE_CHARS = 300


def watched_properties(topology: Topology) -> Dict[str, List[str]]:
    """``{entity type key: [property, ...]}`` — the OPT-IN ``single_valued`` annotation from the
    topology, minus each type's ``resolution_keys``.

    Detection is opt-in BY DESIGN. Inferring "this property is single-valued current-state" from
    its name (status/owner/stage) or from its value distribution is a guess, and a wrong guess on
    a genuinely multi-valued property (tags, notes, aliases, contributors) produces a firehose of
    false contradictions — the exact failure mode that makes a radar useless. An explicit
    annotation the user controls has a false-positive rate of zero at the schema layer.

    Resolution keys are dropped even when annotated: a resolution key IS the identity, so two
    different values are two different entities, never two claims about one thing."""
    out: Dict[str, List[str]] = {}
    for e in topology.entities:
        rkeys = set(e.resolution_keys or [])
        props, seen = [], set()
        for p in (e.single_valued or []):
            if p in rkeys or p in seen:
                continue
            seen.add(p)
            props.append(p)
        if props:
            out[e.key] = props
    return out


_INITIALISM_SKIP = frozenset({"of", "and", "the", "for", "&", "to", "in"})


def _initialism(short: str, long: str) -> bool:
    """"CEO" is "Chief Executive Officer": `short` is one all-capital token of 2-6 letters and
    equals the first letters of `long`'s words (connectives skipped: "Chief of Staff" -> "CoS"
    reads as "CS"). Deliberately narrow — capitals required, whole-word initials only — because a
    false "these agree" silently hides a real disagreement, the failure a radar must not have."""
    t = short.strip().strip(".")
    if not (2 <= len(t) <= 6) or not t.isalpha() or not t.isupper() or " " in t:
        return False
    words = [w for w in long.replace("-", " ").split() if w.casefold() not in _INITIALISM_SKIP]
    return len(words) == len(t) and "".join(w[0] for w in words).upper() == t


def values_agree(a, b) -> bool:
    """THE one definition of "the same value" for contradictions AND reconcile: equal after
    normalization, or one string is the other's initialism (Phase 3a — measured on a real board
    pack, "CEO" in the minutes vs "Chief Executive Officer" in the overview was reported as a
    CONFLICT on every executive, drowning the one real disagreement, CFO vs COO)."""
    if _normalize_value(a) == _normalize_value(b):
        return True
    if isinstance(a, str) and isinstance(b, str):
        return _initialism(a, b) or _initialism(b, a) or _same_date(a, b)
    return False


# cg34: "31/03/2027" (a spreadsheet export) and "2027-03-31" (a table read as ISO) are one date.
# Measured on a real memory: ~370 pending findings "re-opened" values that were the same close
# dates written two ways — every one waited for a person. A day-first / month-first string is
# read both ways; two values agree only when EVERY reading of both is the same calendar date, so
# "05/06/2026" (May 6 or June 5) never agrees with anything but itself.
_ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]00:00(?::00(?:\.0+)?)?)?$")
_SLASH_DATE = re.compile(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{4}|\d{2})$")


def _date_readings(v: str) -> set:
    import datetime as _dt
    t = " ".join(str(v).split())
    out = set()
    m = _ISO_DATE.match(t)
    if m:
        cands = [(int(m.group(1)), int(m.group(2)), int(m.group(3)))]
    else:
        m = _SLASH_DATE.match(t)
        if not m:
            return out
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        cands = [(y, b, a), (y, a, b)]          # day-first, month-first
    for y, mo, d in cands:
        try:
            out.add(_dt.date(y, mo, d))
        except ValueError:
            continue
    return out


def _same_date(a: str, b: str) -> bool:
    ra, rb = _date_readings(a), _date_readings(b)
    return bool(ra) and bool(rb) and len(ra | rb) == 1


def _normalize_value(v):
    """A hashable, comparison-safe form of a property value. Strings fold case and collapse
    whitespace ("  boston " == "Boston" — a formatting difference is NOT a disagreement); numbers
    compare numerically (1 == 1.0); anything else compares by its canonical JSON."""
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, str):
        return ("s", " ".join(v.split()).casefold())
    if isinstance(v, (int, float)):
        return ("n", float(v))
    try:
        return ("j", json.dumps(v, sort_keys=True, default=str))
    except Exception:                                     # pragma: no cover - defensive
        return ("j", str(v))


def _is_empty(v) -> bool:
    """A cleared/absent value is not an assertion about anything."""
    return v is None or (isinstance(v, str) and not v.strip())


def _source_id(source, actor) -> Tuple:
    """The identity of the SOURCE behind one assertion: the event's `source` column (the origin
    channel the writer declared — "slack", "contract.pdf", a CRM export) paired with `_prov.actor`
    (who wrote it).

    Deliberately EXCLUDES `_prov.source_doc_id`: a document id is a per-ingest artifact, so two
    documents from the SAME channel (a weekly status note, say) would otherwise look like two
    independent sources every time the channel updated its own value — a systematic false positive
    on the most common capture pattern."""
    return (source, actor)


def _positively_different(a: Tuple, b: Tuple) -> bool:
    """Do these two source identities PROVABLY differ? True only when some component is known on
    BOTH sides and differs there. Absence is never evidence: an unattributed assertion is not
    "a different source", it is an unknown one, and unknown must never manufacture a contradiction.
    This is the single most important precision gate in the module."""
    return any(x is not None and y is not None and x != y for x, y in zip(a, b))


@dataclass
class _Belief:
    """One source's CURRENT belief about one (entity, property) — the latest assertion it made."""
    src: Tuple
    source: Optional[str]
    actor: Optional[str]
    value: object
    norm: Tuple
    confidence: Optional[float]
    verified: bool
    observed_at: str
    stamp: object                                          # parsed observed_at (aware datetime)
    event_id: int
    # CG 2.6: the "as of" date interval of the document(s) the fact was read from (docdates), when
    # the fact came through a proposal with evidence. Document time, not ingest time.
    doc_iv: Optional[Tuple[int, int]] = None

    def order(self):
        return (self.stamp, self.event_id)

    def to_dict(self) -> dict:
        return {"source": self.source, "actor": self.actor, "confidence": self.confidence,
                "verified": self.verified, "observed_at": self.observed_at,
                "event_id": self.event_id}


@dataclass
class Contradiction:
    entity_type: str
    natural_key: str
    name: Optional[str]
    property: str
    values: List[dict] = field(default_factory=list)
    source_count: int = 0
    gap_days: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {"entity_type": self.entity_type, "natural_key": self.natural_key,
                "name": self.name, "property": self.property, "values": self.values,
                "source_count": self.source_count, "gap_days": self.gap_days,
                "reason": self.reason}


def _truncate(v):
    """Render one side's value, capped. Non-scalars are rendered as canonical JSON so the caller
    always gets something displayable."""
    s = v if isinstance(v, str) else (v if isinstance(v, (int, float, bool)) else None)
    if s is None:
        try:
            s = json.dumps(v, sort_keys=True, default=str)
        except Exception:                                  # pragma: no cover - defensive
            s = str(v)
    if isinstance(s, str) and len(s) > MAX_VALUE_CHARS:
        return s[:MAX_VALUE_CHARS], True
    return s, False


def find_contradictions(store, topology: Topology, min_confidence: Optional[float] = None,
                        max_gap_days: float = DEFAULT_MAX_GAP_DAYS,
                        entity_type: Optional[str] = None, property_name: Optional[str] = None,
                        limit: int = DEFAULT_LIMIT) -> dict:
    """Find (entity, property) pairs where two or more DIFFERENT sources currently disagree.

    Algorithm — one ``read_events()`` pass, then a bounded pairwise check:
      1. Watch only the topology's opt-in ``single_valued`` properties (``watched_properties``).
      2. For each (entity identity, property, SOURCE), keep that source's LATEST assertion by
         ``observed_at`` (valid time; event_id breaks ties). One source therefore contributes
         exactly ONE belief — which is why a source revising itself can never self-contradict.
      3. Emit a contradiction when two of those beliefs (a) hold different values, (b) come from
         PROVABLY different sources, and (c) were asserted within ``max_gap_days`` of each other.

    Precision gates, each failing CLOSED:
      * only opt-in single-valued properties are considered at all;
      * a source identity must be provably different (`_positively_different`);
      * values differing only by case/whitespace/number-formatting are the same value;
      * an assertion whose recorded confidence is BELOW `min_confidence` is ignored (an absent
        confidence is unknown, not low — the same convention ``prune._fold_conf`` uses);
      * demoted entities (automated pruning already distrusts them) and entities that no longer
        materialize (retracted, merged away) are skipped entirely;
      * beyond `max_gap_days` the newer assertion is treated as a clean supersession.

    `min_confidence` defaults to the SAME effective demote floor the pruning side uses
    (``prune._demote_floor``), so "confident enough to keep" and "confident enough to argue with"
    are one number. Results are sorted deterministically and capped at `limit` (`total` reports
    the full count, `truncated` flags the cap). Read-only: appends nothing, materializes nothing.

    V1 BOUNDARIES (stated plainly):
      * Entity properties only — relationships and documents are not compared.
      * A contradiction is per (entity, property); cross-property or cross-entity inconsistency
        ("headcount 5 but employees list 9 people") is NOT detected.
      * Values are compared by normalized equality, not meaning: "NYC" vs "New York" reads as a
        contradiction, "not a customer" vs "churned" reads as one too. Resolving synonymy needs a
        model; the engine has none by design.
      * A source is `(source, actor)` as recorded at write time. Facts captured with neither are
        invisible to the radar.
      * `max_gap_days` is a heuristic for "did this supersede or contradict?", not a proof.
    """
    from .prune import _demote_floor
    floor = _demote_floor() if min_confidence is None else float(min_confidence)
    watched = watched_properties(topology)
    if entity_type:
        watched = {k: v for k, v in watched.items() if k == entity_type}
    if property_name:
        watched = {k: [p for p in v if p == property_name] for k, v in watched.items()}
        watched = {k: v for k, v in watched.items() if v}
    report = {"contradictions": [], "contradiction_count": 0, "total": 0, "truncated": False,
              "watched": watched, "entities_scanned": 0,
              "min_confidence": floor, "max_gap_days": float(max_gap_days)}
    if not watched:
        return report

    # Live, trusted entities only: a demoted fact is one automated pruning already distrusts, and
    # a retracted/merged-away identity has no materialized row at all. Keyed the SAME way the log
    # fold keys identity (entity_ident <-> the materialized `natural_key` column).
    live: Dict[Tuple, dict] = {}
    for e in store.current_entities():
        if e["entity_type"] not in watched or e.get("demoted"):
            continue
        live[(e["entity_type"], e["natural_key"])] = e
    report["entities_scanned"] = len(live)
    if not live:
        return report

    resolution = topology.resolution_map()
    beliefs: Dict[Tuple, _Belief] = {}                     # (ident, prop, src) -> latest belief
    doc_ivs = _fact_document_dates(store)

    for ev in (store.read_events_of(("entity",)) if hasattr(store, "read_events_of")
               else store.read_events()):
        if ev["kind"] != "entity":
            continue
        etype = ev["entity_type"]
        props_watched = watched.get(etype)
        if not props_watched:
            continue
        payload = ev["payload"] or {}
        properties = payload.get("properties") or {}
        if not any(p in properties for p in props_watched):
            continue
        ident = entity_ident(store, resolution, etype, payload, ev["entity_key"])
        if ident not in live:
            continue
        prov = payload.get("_prov") or {}
        src = _source_id(ev.get("source"), prov.get("actor"))
        observed_at = prov.get("observed_at") or ev["ts"]
        try:
            stamp = LogStoreBase._parse_ts(observed_at)
        except Exception:
            continue                                       # unparseable time -> cannot compare
        observed_at = observed_at if isinstance(observed_at, str) else str(observed_at)
        conf = ev.get("confidence")
        for p in props_watched:
            if p not in properties:
                continue
            value = properties[p]
            if _is_empty(value):
                continue
            b = _Belief(src=src, source=ev.get("source"), actor=prov.get("actor"), value=value,
                        norm=_normalize_value(value), confidence=conf,
                        verified=bool(ev.get("verified")), observed_at=observed_at, stamp=stamp,
                        event_id=ev["event_id"], doc_iv=doc_ivs.get(ev["event_id"]))
            key = (ident, p, src)
            prev = beliefs.get(key)
            if prev is None or b.order() >= prev.order():   # LATEST assertion per source wins
                beliefs[key] = b

    # group the per-source beliefs by (entity identity, property)
    groups: Dict[Tuple, List[_Belief]] = {}
    for (ident, prop, _src), b in beliefs.items():
        if b.confidence is not None and b.confidence < floor:
            continue                                       # recorded as low-confidence -> ignore
        groups.setdefault((ident, prop), []).append(b)

    found: List[Contradiction] = []
    for (ident, prop), bs in groups.items():
        if len(bs) < 2 or len({b.norm for b in bs}) < 2:
            continue                                       # one source, or unanimous -> no conflict
        gap = _closest_disagreement(bs, max_gap_days, prop=prop,
                                    description=_describe(topology, ident[0], prop))
        if gap is None:
            continue
        found.append(_build(ident, prop, bs, gap, live))

    found.sort(key=lambda c: (c.entity_type, c.natural_key, c.property))
    total = len(found)
    limit = max(0, int(limit))
    report["total"] = total
    report["truncated"] = total > limit
    kept = found[:limit]
    report["contradictions"] = [c.to_dict() for c in kept]
    report["contradiction_count"] = len(kept)
    return report


def _fact_document_dates(store) -> Dict[int, Tuple[int, int]]:
    """{fact event_id: the latest "as of" interval of the documents its proposal cites} — so the
    radar compares DOCUMENT time, not the time the documents happened to be ingested."""
    try:
        from .autonomy import logfold
        from .docdates import fold as _dfold
        fold = logfold.cached(store)
        dates = _dfold.dates(store)
    except Exception:                                      # pragma: no cover - defensive
        return {}
    out: Dict[int, Tuple[int, int]] = {}
    for pid, fact in fold.fact_for.items():
        p = fold.proposals.get(pid) or {}
        docs = {e.get("doc_id") for e in list(p.get("evidence") or []) +
                list(p.get("sightings") or []) if isinstance(e, dict)}
        ivs = [(int(dates[d]["from_month"]), int(dates[d]["to_month"])) for d in docs
               if dates.get(d)]
        if ivs and fact.get("event_id") is not None:
            out[fact["event_id"]] = max(ivs, key=lambda iv: (iv[1], iv[0]))
    return out


def _describe(topology, entity_type, prop) -> Optional[str]:
    from .docdates.recency import description_of
    try:
        return description_of(topology, entity_type, prop)
    except Exception:  # noqa: BLE001
        return None


def _closest_disagreement(beliefs: List[_Belief], max_gap_days: float,
                          prop: Optional[str] = None,
                          description: Optional[str] = None) -> Optional[float]:
    """The TIGHTEST gap (in days) between two beliefs that disagree AND come from provably
    different sources AND fall within `max_gap_days` — or None when no such pair exists. The
    tightest pair is the strongest evidence: the two sources were speaking about the same period.

    When BOTH beliefs were read from dated documents, document time decides instead of ingest
    time (a 2021 report dropped in today is not "new"): THE RECENCY RULE (docdates/recency.py —
    the same rule as the conflicts engine) — when the two documents' intervals do not overlap and
    the property can change, the newer one SUPERSEDES the older (no contradiction); overlapping
    intervals speak about the same period and disagree, however far apart they were ingested, and
    a fixed fact (founded, a legal name, an identifier) never "changes"."""
    from .docdates.recency import decide
    best = None
    for i, a in enumerate(beliefs):
        for b in beliefs[i + 1:]:
            if values_agree(a.value, b.value) or not _positively_different(a.src, b.src):
                continue
            if a.doc_iv is not None and b.doc_iv is not None:
                d = decide(a.doc_iv, b.doc_iv, prop=prop, description=description,
                           values=(a.value, b.value),
                           trusts=(_belief_trust(a), _belief_trust(b)))
                if d["update"]:
                    continue                               # the newer document supersedes
                gap = abs((a.doc_iv[0] + a.doc_iv[1]) - (b.doc_iv[0] + b.doc_iv[1])) / 2 * 30.44
                if best is None or gap < best:
                    best = gap
                continue
            gap = abs((a.stamp - b.stamp).total_seconds()) / 86400.0
            if gap > max_gap_days:
                continue                                   # cleanly superseded, not contradicted
            if best is None or gap < best:
                best = gap
    return best


def _belief_trust(b: "_Belief") -> Optional[str]:
    """'confirmed' for a verified (a person's) belief, else None. Only document-derived beliefs
    reach the recency rule here (both need a document date), so an agent's direct write — which
    has no document — never does."""
    return "confirmed" if b.verified else None


def _build(ident, prop: str, beliefs: List[_Belief], gap: float, live: Dict) -> Contradiction:
    """Assemble the finding: EVERY surviving side with its own sources — never silently drop one."""
    by_value: Dict[Tuple, List[_Belief]] = {}
    for b in beliefs:
        by_value.setdefault(b.norm, []).append(b)
    ranked = []
    for _norm, bs in by_value.items():
        bs = sorted(bs, key=lambda b: b.order(), reverse=True)
        shown, truncated = _truncate(bs[0].value)
        ranked.append((bs[0].order(), str(shown),
                       {"value": shown, "value_truncated": truncated,
                        "latest_observed_at": bs[0].observed_at,
                        "sources": [b.to_dict() for b in bs]}))
    # Newest-first on the PARSED timestamp (never the raw string, whose format differs by backend),
    # with the rendered value as a stable tiebreak: two runs over one log return identical results.
    ranked.sort(key=lambda r: (r[0], r[1]), reverse=True)
    values = [r[2] for r in ranked]
    etype, nk = ident
    return Contradiction(
        entity_type=etype, natural_key=nk, name=display_name(live.get(ident)), property=prop,
        values=values, source_count=len({b.src for b in beliefs}), gap_days=round(gap, 2),
        reason=(f"{len({b.src for b in beliefs})} sources disagree about {etype}.{prop}; their "
                f"latest assertions are {round(gap, 2)} days apart, so neither cleanly "
                f"supersedes the other"))
