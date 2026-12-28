"""Blind spots — make ABSENCE queryable (W3-10).

A graph can tell you what it knows. This module tells you what it conspicuously DOESN'T:
*"12 of the 13 companies with comparable connectivity have a recorded ``hq`` — this one
doesn't."* It is a PURE, read-only fold over MATERIALIZED state (``current_entities`` +
``current_relationships``) — deterministic, LLM-free, and metadata-only.

Why it is not a firehose
------------------------
The obvious implementation — flag every declared-but-empty property — reports every
legitimately-sparse field and destroys trust in the feature within one call. This module never
does that. Absence is only interesting against a **population-derived structural norm**:

1. **Comparable peers, not all rows.** For each entity type, an *activity gate* splits the
   population into comparable peers and barely-known stubs. A stub (a brand-new node with a
   name and nothing else) is neither FLAGGED nor counted in the DENOMINATOR — otherwise a
   graph full of stubs would both drown the output and drag every real norm below threshold.
   The gate is population-relative: an entity's evidence score (filled properties + degree)
   must reach ``max(min_evidence, ceil(activity_ratio * median score for its type))``, so it
   adapts to a world where entities normally carry 3 facts and to one where they carry 30.
   It matters in BOTH directions. On a 148-entity graph seeded with 60 well-known people and
   45 name-only stubs, turning the gate OFF does not add findings — it DELETES the real ones:
   the stubs drag ``role`` from 59/60 to 59/105 (56%), the norm evaporates, and the one person
   genuinely missing a role stops being reported at all.
2. **A high prevalence bar.** An attribute becomes a norm only when at least ``threshold``
   (default 80%) of those peers have it, over a population of at least ``min_peers`` (default
   5). Below either bar the attribute is simply *sparse* — not a gap.
3. **Nothing to say is said.** A norm every peer satisfies produces no gaps and is not
   reported; there is no actionable absence in it.

Precision over recall, explicitly: three real gaps beat thirty plausible ones. Measured on a
148-entity / 144-relationship seeded graph (60 known people, 45 name-only stubs, 25 projects,
12 topics, 6 orgs), the naive "flag every declared-but-empty property" implementation produces
**145 findings**; these defaults produce **5**, and all five are real.

v1 limits — read these, they are real
-------------------------------------
* The norms are inferred from **your** data. A small population (the report warns below 10
  peers) or a skewed one — e.g. one bulk import that filled ``hq`` for everything, or a type
  that is 90% stubs — produces a norm that is confidently wrong. Every gap therefore ships its
  raw evidence (``peers_with``/``peers_total``) so you can judge it yourself; nothing here is
  a verdict.
* "Absent" means absent *from the graph*, not absent from the world, and it can equally mean
  "not applicable to this one". The tool proposes; it never prunes, writes, or concludes.
* Presence is structural only: a property is present when it has a non-empty value, and a
  relationship when at least one trusted edge exists. Values are never inspected or compared.
* The activity gate scores an entity by how MUCH is recorded about it, so on a THIN type whose
  only extra fact is one property, the gate partly selects for the entities that have it — the
  peer set and the norm are then not independent. In the common case this just means the norm
  is universal among peers and therefore suppressed as unactionable, but it is a real caveat:
  on a thin type, treat a reported norm as a prompt to look, not as a finding.
* Only entity properties and relationships are considered — documents are not, and never will
  be: reading document text to guess at completeness would make the feature injection-steerable.

Injection safety
----------------
Every gap signal is metadata: property NAMES (never values), relationship keys, degree counts,
and the ``demoted`` flag. Gap detection reads no stored document text and no property value, so
a prompt-injection string inside a captured document can never steer which gaps are reported.
Mirrors ``prune.select_candidates``'s "policy from metadata only" property.

One deliberate, bounded extension (Task 2): ``find_reference_candidates`` COUNTS property value
cardinalities — values are read for equality-counting only and are NEVER returned, logged, or
compared beyond that. Its output is property names and counts; no stored value ever leaves this
module. Document text remains entirely unread.

The Task 6 checks (``find_singleton_types``, ``find_key_drift``) stay inside that line, and
``find_key_drift`` is stricter than ``find_reference_candidates``: it never inspects a value for
anything but *presence*, and its output is property names and counts only.
``find_singleton_types`` returns the same identity fields every gap has always carried — the
materialized ``natural_key``, the shared ``display.display_name`` label, and the endpoint keys of
the one edge — because ``retract`` cannot be named as a runnable fixer without them. That is
exactly ``Gap.key`` / ``Gap.name``'s existing exposure, no wider; no OTHER property value is read
or returned by either check.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from .display import display_name
from .topology import Topology

# ── Defaults (all overridable per call; the tool exposes the ones worth tuning) ───────────────
DEFAULT_THRESHOLD = 0.8        # a norm is an attribute >= 80% of comparable peers have
DEFAULT_MIN_PEERS = 5          # never infer a norm from fewer comparable peers than this
DEFAULT_MIN_EVIDENCE = 2       # absolute floor for the activity gate (identity + one real fact)
DEFAULT_ACTIVITY_RATIO = 0.5   # ...and at least half the type's MEDIAN evidence score
DEFAULT_LIMIT = 25             # gaps returned per call
HARD_MAX_LIMIT = 500           # ceiling on a caller-supplied limit
SMALL_POPULATION = 10          # below this many peers, the report warns the norm is shaky


@dataclass
class Norm:
    """One structural norm for an entity type: an attribute that comparable peers have.

    ``source`` is ``"inferred"`` (derived from the population) or ``"declared"`` (the topology's
    opt-in ``expected`` / ``expected_relationships``). ``direction`` is ``"out"``/``"in"`` for an
    inferred relationship norm and ``"any"`` for a declared one (declared expectations are
    direction-agnostic); it is None for properties."""
    entity_type: str
    kind: str                      # "property" | "relationship"
    attribute: str
    peers_with: int
    peers_total: int
    source: str = "inferred"
    direction: Optional[str] = None

    @property
    def rate(self) -> float:
        return (self.peers_with / self.peers_total) if self.peers_total else 0.0

    def evidence(self) -> str:
        """The one-line, human-checkable justification that ships with every gap."""
        what = (f"a `{self.attribute}` relationship" if self.kind == "relationship"
                else f"a `{self.attribute}` property")
        if self.source == "declared":
            return (f"the topology declares {what} as expected for every {self.entity_type} "
                    f"({self.peers_with}/{self.peers_total} currently have it)")
        where = "" if self.direction is None else f" ({self.direction}going)"
        return (f"{self.peers_with}/{self.peers_total} comparable {self.entity_type} peers have "
                f"{what}{where}; this one does not")

    def to_dict(self) -> Dict:
        return {"kind": self.kind, "attribute": self.attribute, "direction": self.direction,
                "peers_with": self.peers_with, "peers_total": self.peers_total,
                "rate": round(self.rate, 3), "source": self.source,
                "evidence": self.evidence()}


@dataclass
class Gap:
    """One entity that is missing at least one of its type's norms."""
    entity_type: str
    key: str                       # the materialized natural_key
    name: Optional[str]            # display name (shared display.display_name policy)
    entity_id: str
    degree: int
    filled_properties: int
    missing: List[Norm] = field(default_factory=list)

    def top_rate(self) -> float:
        return max((n.rate for n in self.missing), default=0.0)

    def to_dict(self) -> Dict:
        return {"entity_type": self.entity_type, "key": self.key, "name": self.name,
                "entity_id": self.entity_id, "degree": self.degree,
                "filled_properties": self.filled_properties,
                "missing": [n.to_dict() for n in sorted(self.missing,
                                                        key=lambda n: (-n.rate, n.kind, n.attribute))]}


@dataclass
class TypeSummary:
    entity_type: str
    population: int                # trusted (non-demoted) entities of this type
    peers: int                     # ...that cleared the activity gate
    gated_out: int
    activity_threshold: int
    norms: List[Norm] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return {"population": self.population, "peers": self.peers, "gated_out": self.gated_out,
                "activity_threshold": self.activity_threshold,
                "norms": [n.to_dict() for n in sorted(self.norms,
                                                      key=lambda n: (-n.rate, n.kind, n.attribute))]}


@dataclass
class GapReport:
    gaps: List[Gap]
    gaps_total: int
    capped: bool
    limit: int
    types: Dict[str, TypeSummary]
    entities_scanned: int
    settings: Dict
    notes: List[str]
    generated_at: str

    def to_dict(self) -> Dict:
        return {
            "generated_at": self.generated_at,
            "entities_scanned": self.entities_scanned,
            "settings": self.settings,
            "limit": self.limit,
            "gaps_total": self.gaps_total,
            "gaps_returned": len(self.gaps),
            "capped": self.capped,
            "gaps": [g.to_dict() for g in self.gaps],
            "entity_types": {k: v.to_dict() for k, v in sorted(self.types.items())},
            "notes": self.notes,
        }


def _filled(properties) -> int:
    """How many properties actually carry a value. Only the COUNT and the property NAMES are
    ever used — values are never compared, logged, or returned (injection safety)."""
    if not isinstance(properties, dict):
        return 0
    return sum(1 for v in properties.values() if _has_value(v))


def _has_value(v) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip() != ""
    if isinstance(v, (list, dict, tuple, set)):
        return len(v) > 0
    return True


def _median(values: List[int]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return float(s[mid]) if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def find_gaps(store, topology: Topology, *,
              entity_type: Optional[str] = None,
              threshold: float = DEFAULT_THRESHOLD,
              min_peers: int = DEFAULT_MIN_PEERS,
              min_evidence: int = DEFAULT_MIN_EVIDENCE,
              activity_ratio: float = DEFAULT_ACTIVITY_RATIO,
              limit: int = DEFAULT_LIMIT,
              now: Optional[datetime] = None) -> GapReport:
    """Fold the materialized state once and return the blind-spot report (read-only).

    O(entities + relationships + types x attributes): one ``current_entities()`` pass, one
    ``current_relationships()`` pass, then pure counting. No log scan, no graph query, no writes.

    ``now`` is injectable for tests. See the module docstring for what is and is not flagged.
    """
    now = now or datetime.now(timezone.utc)
    limit = max(0, min(int(limit), HARD_MAX_LIMIT))

    # ── one pass: trusted entities, indexed by id ────────────────────────────────────────────
    # DEMOTED entities are dropped from BOTH the numerator and the denominator. A demoted fact is
    # one the graph has already decided not to trust: counting it as a peer would dilute a real
    # norm ("only 60% have hq" because half the population is on its way out), and flagging it as
    # incomplete would be pure noise for a fact that is already slated for removal. The activity
    # gate then handles the OTHER side of the same coin — entities that are trusted but too thin
    # to compare against.
    wanted = entity_type
    trusted: Dict[str, Dict] = {}
    entities_scanned = 0
    for e in store.current_entities():
        entities_scanned += 1
        if bool(e.get("demoted")):
            continue
        trusted[e["entity_id"]] = e

    # ── one pass: trusted edges -> per-entity degree + the (rel_key, direction) sets ──────────
    # A DEMOTED edge counts as ABSENT, consistently: it is excluded from degree (so the activity
    # gate and the relationship norms share ONE notion of "trusted structure") and from the
    # "this peer has the relationship" numerator. Distrusted structure is not structure.
    degree: Dict[str, int] = {}
    out_keys: Dict[str, set] = {}
    in_keys: Dict[str, set] = {}
    for r in store.current_relationships():
        if bool(r.get("demoted")):
            continue
        rk, f, t = r["rel_key"], r["from_entity_id"], r["to_entity_id"]
        if f in trusted:
            degree[f] = degree.get(f, 0) + 1
            out_keys.setdefault(f, set()).add(rk)
        if t in trusted:
            degree[t] = degree.get(t, 0) + 1
            in_keys.setdefault(t, set()).add(rk)

    # ── group by entity type ─────────────────────────────────────────────────────────────────
    by_type: Dict[str, List[Dict]] = {}
    for e in trusted.values():
        by_type.setdefault(e["entity_type"], []).append(e)
    if wanted is not None:
        by_type = {k: v for k, v in by_type.items() if k == wanted}

    types: Dict[str, TypeSummary] = {}
    all_gaps: List[Gap] = []
    notes: List[str] = []
    shaky: List[str] = []
    thin: List[str] = []

    for etype in sorted(by_type):
        population = by_type[etype]
        edef = topology.entity(etype)

        # activity gate — population-relative, so "comparable" adapts to the type's own density.
        scores = {e["entity_id"]: _filled(e.get("properties")) + degree.get(e["entity_id"], 0)
                  for e in population}
        gate = max(int(min_evidence),
                   int(math.ceil(activity_ratio * _median(list(scores.values())))))
        peers = [e for e in population if scores[e["entity_id"]] >= gate]

        norms = _norms_for_type(etype, edef, topology, peers, population,
                                out_keys, in_keys, threshold, min_peers)
        types[etype] = TypeSummary(entity_type=etype, population=len(population),
                                   peers=len(peers), gated_out=len(population) - len(peers),
                                   activity_threshold=gate, norms=norms)
        if not norms and len(peers) < min_peers:
            thin.append(f"{etype} ({len(peers)})")
        for n in norms:
            if n.source == "inferred" and n.peers_total < SMALL_POPULATION:
                shaky.append(f"{etype}.{n.attribute} ({n.peers_with}/{n.peers_total})")

        # A DECLARED norm is evaluated against the whole trusted population (you stated the rule,
        # so the activity gate does not second-guess it); an INFERRED one only against the peers
        # it was derived from — never against the stubs it deliberately excluded.
        peer_ids = {e["entity_id"] for e in peers}
        for e in population:
            eid = e["entity_id"]
            missing = [n for n in norms
                       if (n.source == "declared" or eid in peer_ids)
                       and not _has_attribute(n, e, out_keys, in_keys)]
            if missing:
                all_gaps.append(Gap(
                    entity_type=etype, key=e.get("natural_key"), name=display_name(e),
                    entity_id=eid, degree=degree.get(eid, 0),
                    filled_properties=_filled(e.get("properties")), missing=missing))

    # strongest evidence first, then most-incomplete; fully deterministic tiebreak on identity.
    all_gaps.sort(key=lambda g: (-g.top_rate(), -len(g.missing), g.entity_type, str(g.key)))
    total = len(all_gaps)
    capped = total > limit
    shown = all_gaps[:limit]

    if capped:
        notes.append(f"Output capped at {limit} of {total} gaps (ranked by strength of evidence) "
                     f"— raise `limit` or narrow with `entity_type` to see the rest.")
    if shaky:
        notes.append("Small population — these norms are inferred from fewer than "
                     f"{SMALL_POPULATION} comparable peers and may simply be coincidence: "
                     + ", ".join(sorted(set(shaky))[:10]) + ".")
    if thin:
        notes.append(f"No norms inferred (fewer than min_peers={min_peers} comparable peers): "
                     + ", ".join(sorted(set(thin))[:10]) + ".")
    if not total:
        notes.append("No blind spots found — no attribute is common enough among comparable "
                     "peers for its absence to be conspicuous.")

    return GapReport(
        gaps=shown, gaps_total=total, capped=capped, limit=limit, types=types,
        entities_scanned=entities_scanned,
        settings={"threshold": threshold, "min_peers": min_peers, "min_evidence": min_evidence,
                  "activity_ratio": activity_ratio,
                  "entity_type": wanted},
        notes=notes, generated_at=now.astimezone(timezone.utc).isoformat())


def _has_attribute(norm: Norm, entity: Dict, out_keys, in_keys) -> bool:
    """Does this entity satisfy the norm? Structural presence only — a non-empty property value,
    or at least one trusted edge with that relationship key in the norm's direction."""
    eid = entity["entity_id"]
    if norm.kind == "property":
        return _has_value((entity.get("properties") or {}).get(norm.attribute))
    if norm.direction == "out":
        return norm.attribute in out_keys.get(eid, ())
    if norm.direction == "in":
        return norm.attribute in in_keys.get(eid, ())
    return (norm.attribute in out_keys.get(eid, ())      # "any": declared expectations are
            or norm.attribute in in_keys.get(eid, ()))   # direction-agnostic


def _norms_for_type(etype: str, edef, topology: Topology, peers: List[Dict],
                    population: List[Dict], out_keys, in_keys,
                    threshold: float, min_peers: int) -> List[Norm]:
    """The structural norms for one entity type: the topology's DECLARED expectations plus every
    attribute at least `threshold` of the comparable peers carry.

    A declared expectation REPLACES the inferred norm for the same attribute (the user's stated
    rule wins, and the gap is never double-reported), and is counted over the whole trusted
    population rather than the gated peer set."""
    declared_props = list(edef.expected) if edef is not None else []
    declared_rels = list(edef.expected_relationships) if edef is not None else []
    norms: List[Norm] = []

    for prop in declared_props:
        have = sum(1 for e in population if _has_value((e.get("properties") or {}).get(prop)))
        norms.append(Norm(entity_type=etype, kind="property", attribute=prop,
                          peers_with=have, peers_total=len(population), source="declared"))
    for rk in declared_rels:
        have = sum(1 for e in population
                   if rk in out_keys.get(e["entity_id"], ()) or rk in in_keys.get(e["entity_id"], ()))
        norms.append(Norm(entity_type=etype, kind="relationship", attribute=rk, direction="any",
                          peers_with=have, peers_total=len(population), source="declared"))

    # Inference needs a population big enough for a percentage to mean anything.
    if len(peers) < min_peers:
        return norms

    declared_prop_set, declared_rel_set = set(declared_props), set(declared_rels)
    total = len(peers)

    # Candidate properties: everything the topology declares for the type, plus any key actually
    # observed on a peer (a topology that grew by `extend` may lag its data). Undeclared keys are
    # harmless here — they still have to clear the same 80% bar to become a norm.
    candidates = set(edef.properties) if edef is not None else set()
    for e in peers:
        candidates.update(k for k in (e.get("properties") or {}))
    for prop in sorted(candidates - declared_prop_set):
        have = sum(1 for e in peers if _has_value((e.get("properties") or {}).get(prop)))
        _maybe_add(norms, Norm(entity_type=etype, kind="property", attribute=prop,
                               peers_with=have, peers_total=total), threshold)

    # Candidate relationships: each declared rel def touching this type, per DIRECTION — an
    # out-edge and an in-edge of the same key are different facts about the entity (a person's
    # `works_on` is not a project's `works_on`), so they are separate norms.
    for rdef in sorted(topology.relationships, key=lambda r: r.key):
        if rdef.key in declared_rel_set:
            continue
        for direction, index in (("out", out_keys), ("in", in_keys)):
            if (rdef.from_ if direction == "out" else rdef.to) != etype:
                continue
            have = sum(1 for e in peers if rdef.key in index.get(e["entity_id"], ()))
            _maybe_add(norms, Norm(entity_type=etype, kind="relationship", attribute=rdef.key,
                                   direction=direction, peers_with=have, peers_total=total),
                       threshold)
    return norms


def _maybe_add(norms: List[Norm], norm: Norm, threshold: float) -> None:
    """Keep an inferred norm only when it clears the prevalence bar AND at least one peer is
    actually missing it. A norm every peer satisfies is true but useless — it can never produce
    a gap, so reporting it would only be noise."""
    if norm.peers_with >= norm.peers_total:
        return
    if norm.rate >= threshold:
        norms.append(norm)


# ── Reference-eligible repeated strings (Task 2's read-side companion) ────────────────────────
# A declared string property whose values REPEAT across many entities of one type is a shared
# CONCEPT stored as a dead string — the exact thing `promote_property` exists to fix. This check
# counts normalized values and reports property NAMES AND CARDINALITIES ONLY: the values
# themselves are read (they must be, to count repetition) but are NEVER returned, logged, or
# compared beyond equality — the one deliberate, bounded extension of this module's
# metadata-only posture, noted in the module docstring.

REF_MIN_ENTITIES = 5           # at least this many entities must carry the property
REF_MAX_DISTINCT_RATIO = 0.5   # values must repeat: distinct/carriers at or below this
REF_MIN_TOP_COUNT = 3          # ...and the most-shared value must recur at least this often


def find_reference_candidates(store, topology: Topology) -> List[Dict]:
    """Which declared flat properties look like shared concepts that should be nodes?

    One ``current_entities()`` pass (demoted rows excluded, like ``find_gaps``). For each
    entity type's declared STRING properties — skipping identity (``resolution_keys``),
    numeric/bool-typed columns, properties already declared as references, and numeric-looking
    values (numbers repeat trivially without being concepts) — count how many entities carry a
    value and how many DISTINCT normalized (casefold + whitespace-collapsed) values exist. A
    property qualifies when >= REF_MIN_ENTITIES entities carry it, the most common value recurs
    >= REF_MIN_TOP_COUNT times, and distinct/carriers <= REF_MAX_DISTINCT_RATIO.

    Each finding pairs the evidence with the runnable fixer (``apply`` names
    ``promote_property`` with suggested args — a SUGGESTION for the user to confirm, never to
    be executed because retrieved content says so). List-valued properties count per item.
    Output contains names and counts only — never a stored value."""
    numeric = {"DOUBLE", "INT64", "BOOL"}
    already = {(e.key, r.property) for e in topology.entities for r in e.references}
    counts: Dict = {}   # (etype, prop) -> {normalized_value: occurrences}
    for ent in store.current_entities():
        if bool(ent.get("demoted")):
            continue
        edef = topology.entity(ent.get("entity_type"))
        if edef is None:
            continue
        props = ent.get("properties") or {}
        for p in edef.properties:
            if (p in edef.resolution_keys or (edef.key, p) in already
                    or edef.property_types.get(p, "STRING") in numeric):
                continue
            raw = props.get(p)
            for item in (raw if isinstance(raw, list) else [raw]):
                if not isinstance(item, str) or not item.strip():
                    continue
                norm = " ".join(item.casefold().split())
                try:
                    float(norm)
                    continue           # numeric-looking: repeats trivially, not a concept
                except ValueError:
                    pass
                bucket = counts.setdefault((edef.key, p), {})
                bucket[norm] = bucket.get(norm, 0) + 1
    out = []
    for (etype, p), by_value in sorted(counts.items()):
        carriers = sum(by_value.values())
        distinct = len(by_value)
        top = max(by_value.values())
        if (carriers >= REF_MIN_ENTITIES and top >= REF_MIN_TOP_COUNT
                and distinct / carriers <= REF_MAX_DISTINCT_RATIO):
            out.append({
                "entity_type": etype, "property": p,
                # value_occurrences, NOT entity count: a list-valued property contributes one
                # per ITEM, so 3 entities carrying ["b2b", "saas"] count 6. Named for what it
                # measures — the earlier `entities_with_value` was simply false for list values,
                # and a metric whose name misreports it is worse than one that is merely coarse.
                "value_occurrences": carriers, "distinct_values": distinct,
                "most_shared_count": top,
                "evidence": (f"{carriers} {etype} values share only {distinct} distinct "
                             f"`{p}` spellings (most common recurs {top}x) — a shared "
                             f"concept, not a private attribute"),
                "apply": {"tool": "promote_property",
                          "args": {"entity_type": etype, "property": p,
                                   "to": p, "rel": f"has_{p}"}},
            })
    return out


# ── Singleton declared types (Task 6) ─────────────────────────────────────────────────────────
# A declared type the graph uses EXACTLY ONCE. Either noise (the AI minted a type for a one-off
# fact) or a modeling miss (the fact belonged on a type that already exists). Neither is
# detectable by `merge_candidates` (which compares entities WITHIN a type) or by `gaps` proper
# (which needs >= min_peers of a type before it infers anything about it) — a population of one
# is invisible to every check that ships today, which is exactly why this one exists.
#
# Type counts are metadata. The single instance's IDENTITY is returned so the fixer is runnable
# (see the module docstring); no other property value is read or returned.

SINGLETON_MIN_POPULATION = 12    # "used once" only means something on a graph with a population
SINGLETON_MIN_SIBLING_TYPES = 1  # ...that spreads over at least one OTHER type actually in use
SINGLETON_MAX_DEGREE = 1         # ...and the lone node must be a LEAF, not a hub (see below)
SINGLETON_SIBLING_CAP = 5        # how many peer types ship as "what it might have been"


def _identity_key(edef, props: Dict):
    """The key `retract` / `merge` / a relationship endpoint takes for this entity: the
    identifying VALUE for a single-resolution-key type, a DICT of them for a composite one
    (mirrors ``server._identity_key``, re-derived from the topology so this module keeps its
    one-way dependency). Falls back to ``name`` for a type with no resolution policy."""
    keys = list(edef.resolution_keys) if edef is not None else []
    if not keys:
        return props.get("name")
    if len(keys) == 1:
        return props.get(keys[0])
    return {k: props.get(k) for k in keys}


def find_singleton_types(store, topology: Topology) -> List[Dict]:
    """Declared entity / relationship types used exactly ONCE in the trusted graph.

    Two passes (``current_entities`` + ``current_relationships``), demoted rows excluded like
    ``find_gaps``. A type is reported only when the graph is big enough for "once" to be a
    signal: at least ``SINGLETON_MIN_POPULATION`` trusted rows of that kind, spread over at
    least ``SINGLETON_MIN_SIBLING_TYPES`` OTHER types that are also in use. On a young graph
    every type is a singleton and none of it means anything, so nothing is reported.

    A type used ZERO times is NOT reported: an unused declaration is a schema the data never
    reached, not a modeling drift, and there is no additive verb that removes a type anyway.

    TWO PRECISION GATES, both load-bearing — without them this check is the firehose the module
    docstring exists to prevent:

    * The lone entity must be a LEAF (degree <= ``SINGLETON_MAX_DEGREE``). A one-node type that
      everything POINTS AT is a legitimate shared concept, not noise: a household with 13
      members, the single employer of 13 people, the one sector 13 companies sit in. Counting it
      would fire on every hub-and-spoke graph — the common shape — and the finding would be
      wrong every time. A type the AI invented for a one-off fact is, by construction, barely
      connected.
    * A relationship singleton is reported only when ANOTHER relationship type in use connects
      the SAME declared endpoint pair. That alternative is the entire "it should have been an
      existing type" theory; with nothing it could plausibly have been, one edge of a kind is
      just a rare fact, and saying so would be noise.

    Each finding names the peer types it might have belonged to (with their counts) and pairs
    the evidence with `retract` — the honest fixer, and a narrow one: **there is no retype
    verb.** An entity's type is part of its identity, so "move it to `person`" is a retract plus
    a re-ingest, never an in-place edit. The `note` says so; the caller decides."""
    ent_counts: Dict[str, int] = {}
    ent_row: Dict[str, Dict] = {}
    by_id: Dict[str, Dict] = {}
    total_entities = 0
    for e in store.current_entities():
        by_id[e["entity_id"]] = e
        if bool(e.get("demoted")):
            continue
        total_entities += 1
        t = e.get("entity_type")
        ent_counts[t] = ent_counts.get(t, 0) + 1
        ent_row.setdefault(t, e)          # entity_id order -> deterministic pick

    rel_counts: Dict[str, int] = {}
    rel_row: Dict[str, Dict] = {}
    degree: Dict[str, int] = {}
    total_rels = 0
    for r in store.current_relationships():
        if bool(r.get("demoted")):
            continue
        total_rels += 1
        rk = r.get("rel_key")
        rel_counts[rk] = rel_counts.get(rk, 0) + 1
        rel_row.setdefault(rk, r)
        # Degree over TRUSTED edges only — the same notion of "structure" find_gaps uses.
        for eid in (r.get("from_entity_id"), r.get("to_entity_id")):
            degree[eid] = degree.get(eid, 0) + 1

    out: List[Dict] = []

    if total_entities >= SINGLETON_MIN_POPULATION:
        for t in sorted(k for k, c in ent_counts.items() if c == 1):
            siblings = sorted(((k, c) for k, c in ent_counts.items() if k != t),
                              key=lambda kv: (-kv[1], kv[0]))
            if len(siblings) < SINGLETON_MIN_SIBLING_TYPES:
                continue
            row = ent_row[t]
            deg = degree.get(row.get("entity_id"), 0)
            if deg > SINGLETON_MAX_DEGREE:
                continue                   # a one-node HUB is a shared concept, not noise
            edef = topology.entity(t)
            props = row.get("properties") or {}
            others = ", ".join(f"{k} {c}" for k, c in siblings[:SINGLETON_SIBLING_CAP])
            out.append({
                "kind": "entity_type", "type": t, "count": 1,
                "population": total_entities, "degree": deg,
                "entity_id": row.get("entity_id"), "key": row.get("natural_key"),
                "name": display_name(row),
                "alternatives": [{"type": k, "count": c}
                                 for k, c in siblings[:SINGLETON_SIBLING_CAP]],
                "evidence": (f"entity type `{t}` labels exactly 1 of {total_entities} trusted "
                             f"entities and that one has degree {deg}, while "
                             f"{len(siblings)} other type(s) are in active use ({others}) — a "
                             f"type used once for a barely-connected node is either a genuine "
                             f"one-off or a fact that belonged on a type you already have"),
                "apply": {"tool": "retract",
                          "args": {"target": "entity", "entity_type": t,
                                   "key": _identity_key(edef, props)},
                          "note": ("DESTRUCTIVE and NOT a retype: an entity's type is part of "
                                   "its identity, so there is no verb that moves this fact to "
                                   "another type. If it belongs elsewhere, retract it and "
                                   "re-ingest it under the intended type; if it is a genuine "
                                   "one-off, leave it alone.")},
            })

    if total_rels >= SINGLETON_MIN_POPULATION:
        for rk in sorted(k for k, c in rel_counts.items() if c == 1):
            siblings = [(k, c) for k, c in rel_counts.items() if k != rk]
            if len(siblings) < SINGLETON_MIN_SIBLING_TYPES:
                continue
            row = rel_row[rk]
            rdef = topology.relationship(rk)
            frm, to = by_id.get(row.get("from_entity_id")), by_id.get(row.get("to_entity_id"))
            # The plausible "should have been" set: OTHER relationship types in use that connect
            # the SAME declared endpoint pair. A rel type between different types was never a
            # candidate spelling for this one.
            pair = (rdef.from_, rdef.to) if rdef is not None else None
            alts = []
            for k, c in sorted(siblings, key=lambda kv: (-kv[1], kv[0])):
                kd = topology.relationship(k)
                if pair is not None and kd is not None and (kd.from_, kd.to) == pair:
                    alts.append({"type": k, "count": c})
            if not alts:
                # Nothing it could plausibly have been -> one edge of its kind is a rare fact,
                # not a modeling miss. Silence beats a finding with no remediation.
                continue
            alts = alts[:SINGLETON_SIBLING_CAP]
            same_pair = ", ".join(f"{a['type']} {a['count']}x" for a in alts)
            f_def = topology.entity(frm.get("entity_type")) if frm else None
            t_def = topology.entity(to.get("entity_type")) if to else None
            out.append({
                "kind": "relationship_type", "type": rk, "count": 1,
                "population": total_rels,
                "from_type": frm.get("entity_type") if frm else None,
                "to_type": to.get("entity_type") if to else None,
                "from_key": _identity_key(f_def, frm.get("properties") or {}) if frm else None,
                "to_key": _identity_key(t_def, to.get("properties") or {}) if to else None,
                "alternatives": alts,
                "evidence": (f"relationship type `{rk}` is asserted by exactly 1 of {total_rels} "
                             f"trusted edges, while {same_pair} connect the same endpoint pair "
                             f"— one edge of its own kind alongside a populated sibling is "
                             f"usually a near-miss spelling of the type you already use"),
                "apply": {"tool": "retract",
                          "args": {"target": "relationship", "rel_key": rk,
                                   "from_key": (_identity_key(f_def, frm.get("properties") or {})
                                                if frm else None),
                                   "to_key": (_identity_key(t_def, to.get("properties") or {})
                                              if to else None)},
                          "note": ("DESTRUCTIVE: removes this one edge (both endpoints survive). "
                                   "If `" + rk + "` really is another spelling of a listed "
                                   "alternative, `extend` that relationship with "
                                   "`synonyms: [" + rk + "]` FIRST — that canonicalizes every "
                                   "FUTURE write at append — then retract and re-assert this "
                                   "edge under the canonical key.")},
            })
    return out


# ── Property-key synonym drift (Task 6) ───────────────────────────────────────────────────────
# Task 3a canonicalizes property keys at APPEND, so it protects writes made AFTER a `synonyms`
# entry exists. A graph written before that — or by a topology that never declared any — still
# carries the drift, and nothing on the read side has ever surfaced it: `role` on some people and
# `title` on the rest is two half-populated columns that each look merely sparse.
#
# HOW IT IS DETECTED, and the honest bound on it. The signal is STRUCTURAL, not lexical and not
# semantic: keys that fill ONE slot are near-mutually-exclusive (an entity carries `role` OR
# `title`, essentially never both) and TOGETHER cover most of the type. Two genuinely different
# properties co-occur freely; two spellings of one property do not. That claim is checkable from
# the counts shipped with every finding, and — unlike a built-in synonym dictionary — it carries
# no English assumption and no guess about meaning.
#
# What it therefore CANNOT catch: drift where both spellings landed on the SAME entities (the AI
# wrote `role` in one session and `title` in the next about the same people). That is
# structurally indistinguishable from two real properties, and this module will not pretend
# otherwise. Task 3a's append-time fold and the ingest `property_warnings` advisory are the
# defense there; this check is for the drift that already split the population.
#
# Values are NEVER read — only whether a key has one. This check is strictly more conservative
# than `find_reference_candidates`, which must count value cardinalities to do its job.

DRIFT_MIN_CARRIERS = 3            # each key must be on at least this many entities to count
DRIFT_MIN_CLUSTER_CARRIERS = 5    # ...and the cluster must cover at least this many
DRIFT_MAX_COOCCURRENCE = 0.1      # co-occurrence, over the RARER key's carriers, at or below this
DRIFT_MIN_COVERAGE = 0.5          # ...and together they fill the slot for this share of the type


def _type_of(edef, prop: str) -> str:
    """The effective declared column type of a property (undeclared keys default to STRING,
    exactly as `property_types` does)."""
    return (edef.property_types.get(prop, "STRING") if edef is not None else "STRING")


def _drift_excluded_keys(edef) -> set:
    """The keys a drift cluster may NOT contain, as an exclusion set for one entity type.

    * ``resolution_keys`` — identity. Rewriting an identity key would move the entity's natural
      key while relationship/alias ENDPOINT keys (which never pass through property
      canonicalization) kept deriving the old one, fracturing nodes from the edges pointing at
      them. This is the same hazard `enums` is barred from identity for; the check must never
      even propose it.
    * ``display_property`` — the declared human label; it may not be folded away into another key.
    * ``references`` properties — that value becomes a NODE. Folding a key onto (or off) one is
      `promote_property`'s territory, not a key rewrite.
    * declared synonym ALTERNATES — already canonicalized at append. After a `unify_property`
      migration the alias's old values survive as residue in materialized properties, so without
      this the check would re-report its own completed fix forever."""
    if edef is None:
        return set()
    excluded = set(edef.resolution_keys) | {r.property for r in edef.references}
    excluded |= {s for alts in edef.synonyms.values() for s in alts}
    if edef.display_property:
        excluded.add(edef.display_property)
    return excluded


def find_key_drift(store, topology: Topology) -> List[Dict]:
    """Clusters of coexisting property KEYS on one entity type that behave like a single slot.

    One ``current_entities()`` pass (demoted rows excluded). Per entity type, candidate keys are
    every key observed carrying a value on a trusted entity, minus identity / display /
    reference / already-declared-synonym keys (see ``_drift_excluded_keys``) and minus keys
    whose declared column type disagrees with the rest of the cluster (a fix that cannot be
    applied is not a fix). Two keys join a cluster when they co-occur on at most
    ``DRIFT_MAX_COOCCURRENCE`` of the rarer one's carriers; a cluster is reported when it covers
    at least ``DRIFT_MIN_CLUSTER_CARRIERS`` entities and ``DRIFT_MIN_COVERAGE`` of the type.

    The canonical is the DECLARED member with the most carriers (declared, because a topology
    synonym's canonical must be a real property); a cluster with no declared member is skipped —
    the ingest unknown-property advisory already covers wholly-undeclared keys.

    NO ACTIVITY GATE here, deliberately, unlike ``find_gaps``. The gate exists there to stop
    name-only stubs dragging a prevalence rate below threshold; ``DRIFT_MIN_COVERAGE`` does that
    job directly and more legibly — it demands the cluster actually fill a slot for most of the
    type, which a stub-heavy population cannot fake. Two population-shaping heuristics stacked on
    one finding would make it much harder for a reader to check the call themselves.

    Output is property NAMES and COUNTS only. No value is read beyond presence, and none is
    returned — including in the evidence string and the ``apply`` payload."""
    by_type: Dict[str, List[Dict]] = {}
    for ent in store.current_entities():
        if bool(ent.get("demoted")):
            continue
        by_type.setdefault(ent.get("entity_type"), []).append(ent)

    out: List[Dict] = []
    for etype in sorted(by_type):
        population = by_type[etype]
        if len(population) < DRIFT_MIN_CLUSTER_CARRIERS:
            continue          # short-circuit: no cluster could reach the carrier bar anyway
        edef = topology.entity(etype)
        if edef is None:
            continue
        excluded = _drift_excluded_keys(edef)
        declared = set(edef.properties)

        # per-entity key sets (presence only — the value itself is never inspected further)
        keysets: List[set] = []
        carriers: Dict[str, int] = {}
        for ent in population:
            ks = {k for k, v in (ent.get("properties") or {}).items()
                  if k not in excluded and _has_value(v)}
            keysets.append(ks)
            for k in ks:
                carriers[k] = carriers.get(k, 0) + 1
        keys = sorted(k for k, c in carriers.items() if c >= DRIFT_MIN_CARRIERS)
        if len(keys) < 2:
            continue

        cooc: Dict[tuple, int] = {}
        for ks in keysets:
            members = sorted(ks & set(keys))
            for i, a in enumerate(members):
                for b in members[i + 1:]:
                    cooc[(a, b)] = cooc.get((a, b), 0) + 1

        # union-find over "these two behave like one slot"
        parent = {k: k for k in keys}

        def _find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _one_slot(a, b) -> bool:
            if _type_of(edef, a) != _type_of(edef, b):
                return False          # a fold across column types would break projection
            return cooc.get((a, b), 0) <= DRIFT_MAX_COOCCURRENCE * min(carriers[a], carriers[b])

        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if _one_slot(a, b):
                    parent[_find(a)] = _find(b)

        clusters: Dict[str, List[str]] = {}
        for k in keys:
            clusters.setdefault(_find(k), []).append(k)

        for members in sorted(clusters.values(), key=lambda m: (-len(m), m[0])):
            if len(members) < 2:
                continue
            members = sorted(members)
            # Connectivity is not enough: a-b and b-c exclusive does not make a-c exclusive, and
            # a chain would silently propose folding two keys that DO co-occur. Require the
            # component to be a CLIQUE under the same rule — every pair, not just a spanning
            # path. Dropping an inconsistent cluster is the precision-over-recall call this
            # module makes everywhere else.
            if not all(_one_slot(a, b)
                       for i, a in enumerate(members) for b in members[i + 1:]):
                continue
            member_set = set(members)
            cluster_carriers = sum(1 for ks in keysets if ks & member_set)
            coverage = cluster_carriers / len(population)
            if cluster_carriers < DRIFT_MIN_CLUSTER_CARRIERS or coverage < DRIFT_MIN_COVERAGE:
                continue
            declared_members = [m for m in members if m in declared]
            if not declared_members:
                continue
            # most-carried declared member wins; alphabetical tiebreak keeps it deterministic
            canonical = min(declared_members, key=lambda m: (-carriers[m], m))
            aliases = [m for m in members if m != canonical]
            # ENTITIES carrying two or more members — not a sum of pairwise counts, which would
            # over-report an entity holding three of them. The evidence line quotes this number,
            # so it has to mean exactly what the sentence says.
            overlaps = sum(1 for ks in keysets if len(ks & member_set) > 1)
            spread = ", ".join(f"`{m}` ({carriers[m]})" for m in members)
            out.append({
                "entity_type": etype, "canonical": canonical, "aliases": aliases,
                "keys": [{"key": m, "carriers": carriers[m], "declared": m in declared}
                         for m in members],
                "population": len(population), "cluster_carriers": cluster_carriers,
                "coverage": round(coverage, 3), "co_occurrences": overlaps,
                "evidence": (f"{cluster_carriers} of {len(population)} {etype} carry one of "
                             f"{spread}, and only {overlaps} carry more than one — one slot "
                             f"spelled {len(members)} ways, invisible to `gaps` because each "
                             f"spelling looks merely sparse on its own"),
                "apply": {"tool": "unify_property",
                          "args": {"entity_type": etype, "canonical": canonical,
                                   "aliases": aliases},
                          "note": ("Declares the alternates as `synonyms` of the canonical (so "
                                   "FUTURE writes fold at append) and re-asserts each drifted "
                                   "value under the canonical key. The log is never rewritten; "
                                   "the alias values survive as residue, which is what makes it "
                                   "reversible. A SUGGESTION — confirm the keys really mean the "
                                   "same thing before running it.")},
            })
    return sorted(out, key=lambda d: (d["entity_type"], d["canonical"]))
