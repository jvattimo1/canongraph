"""Automated pruning — P0: read-only candidate selection (Fable #20).

See docs/roadmap-automated-pruning.md. This module is a PURE, read-only selector over a log
store. ``select_candidates`` folds the event log ONCE to compute staleness / orphan / confidence
signals per current entity and document, scores them against a resolved :class:`PrunePolicy`, and
returns a :class:`PrunePlan`. It performs NO writes and introduces NO event kind — it is the
foundation the later demote / undo / commit phases build on.

Policy decisions derive ONLY from metadata/log signals (age, confidence, connectivity), never
from retrieved passage text — so a prompt-injection string inside a document can never steer a
prune. The exact victim/cascade event counts for the (batch-capped) candidate set reuse the
existing ``_entity_retraction_targets`` so the dry-run reflects precisely what a hard commit would
purge.
"""
import os
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional

from .backends.log_base import LogStoreBase
from .events_view import lean_events
from .topology import Topology, PruningRule

DEFAULT_MAX_BATCH = 1000


# ── env helpers (env is a mapping; os.environ by default, injectable for tests) ───────────────
def _s(env, name):
    v = env.get(name)
    return v if (v is not None and str(v).strip() != "") else None


def _f(env, name):
    v = _s(env, name)
    if v is None:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _i(env, name, default):
    v = _s(env, name)
    if v is None:
        return default
    try:
        return max(0, int(v))
    except ValueError:
        return default


def _eff_floor(a, b):
    """The effective confidence floor from a per-rule value and a global env value: the STRICTER
    (higher) of the two, so a global CG_PRUNE_MIN_CONFIDENCE can only flag more, never fewer."""
    vals = [x for x in (a, b) if x is not None]
    return max(vals) if vals else None


@dataclass
class PrunePolicy:
    """Resolved pruning policy. Precedence (low -> high): topology ``PruningPolicyDef`` <
    profile.json ``"pruning"`` override < ``CG_PRUNE_*`` environment."""
    default_rule: PruningRule
    entity_rules: Dict[str, PruningRule]
    document_rule: PruningRule
    min_confidence: Optional[float]     # global floor (env), combined with per-rule min_confidence
    halflife_days: Optional[float]      # recency-decay corroboration (env); informational in P0
    max_batch: int
    confidence_only: bool = False       # True when the policy was synthesized purely from the
                                        # CG_PRUNE_MIN_CONFIDENCE env shortcut (no topology/ttl rule):
                                        # select on LOW CONFIDENCE ONLY, never on orphan status, so a
                                        # confident-but-isolated fact is not wrongly demoted.

    @classmethod
    def resolve(cls, topology: Topology, profile_meta: Optional[dict] = None, env=None) -> "PrunePolicy":
        env = os.environ if env is None else env
        base = topology.pruning
        default_rule = base.default if base else PruningRule()
        entity_rules = dict(base.entities) if base else {}
        document_rule = base.documents if base else PruningRule()

        # capture.demote_floor (P6 review fix -- promote/demote floor symmetry, restoring the P4
        # invariant): the SAME effective-floor precedence the promote side
        # (``server._demote_floor()`` / ``profile.effective_capture_config``) resolves -- defaults
        # (0.35) < profile.json ``capture.demote_floor`` < ``CG_PRUNE_MIN_CONFIDENCE`` / legacy
        # ``CANONGRAPH_DEMOTE_FLOOR`` env -- via the ONE shared resolver
        # ``profile.resolve_capture_config`` (no second profile.json read: this reuses the SAME
        # ``profile_meta`` already handed to this method). ``min_confidence`` below is ALWAYS this
        # effective number (defaulting to 0.35 even with no explicit override anywhere) so
        # ``_eff_floor(rule.min_confidence, policy.min_confidence)`` combines against the SAME
        # baseline the promote side's ``_promotion_floor_for``/``_demote_floor()`` combine against
        # -- `select_candidates`/`prune apply`/`prune_preview` now demote at the EXACT number
        # ``_demote_floor()`` promotes at.
        from .profile import resolve_capture_config, capture_demote_floor_override
        capture_override = (profile_meta or {}).get("capture")
        capture_floor = resolve_capture_config(capture_override, env=env)["demote_floor"]
        # The EXPLICIT half only (profile override or env; NOT the bare 0.35 fallback) -- this is
        # what engages the "confidence-only" shortcut below (lifting an EXEMPT default/document
        # tier to 'soft'), so a stock profile with NO pruning policy and NO capture override still
        # prunes NOTHING (today's behavior, unchanged -- see test_default_exempt_selects_nothing).
        capture_floor_explicit = capture_demote_floor_override(capture_override, env=env)

        # profile.json override (a plain dict), merged shallowly per rule key.
        pm = (profile_meta or {}).get("pruning") or {}
        if isinstance(pm.get("default"), dict):
            default_rule = PruningRule(**{**default_rule.model_dump(), **pm["default"]})
        if isinstance(pm.get("documents"), dict):
            document_rule = PruningRule(**{**document_rule.model_dump(), **pm["documents"]})
        for et, r in (pm.get("entities") or {}).items():
            if isinstance(r, dict):
                base_r = entity_rules.get(et, default_rule)
                entity_rules[et] = PruningRule(**{**base_r.model_dump(), **r})

        # env shortcut: CG_PRUNE_TTL_DAYS makes `prune preview` usable with no topology policy at
        # all — it sets a default (and document) TTL and lifts an otherwise-exempt tier to 'soft'.
        ttl_env = _f(env, "CG_PRUNE_TTL_DAYS")
        if ttl_env is not None:
            default_rule = PruningRule(**{
                **default_rule.model_dump(), "ttl_days": ttl_env,
                "tier": default_rule.tier if default_rule.tier != "exempt" else "soft"})
            document_rule = PruningRule(**{
                **document_rule.model_dump(), "ttl_days": ttl_env,
                "tier": document_rule.tier if document_rule.tier != "exempt" else "soft"})

        # EXPLICIT demote-floor shortcut (profile.json capture.demote_floor OR CG_PRUNE_MIN_CONFIDENCE
        # / legacy CANONGRAPH_DEMOTE_FLOOR env -- see capture_floor_explicit above) makes
        # confidence-only pruning usable with NO topology policy — the auto-capture "unsure =>
        # demoted" loop. It lifts an otherwise-exempt tier to 'soft' (so the type is considered at
        # all) and marks the policy confidence_only, so selection triggers on LOW CONFIDENCE ONLY
        # (never orphan) — a confident isolated fact stays. Only engages when the tier wasn't
        # already lifted by a topology rule or the TTL shortcut, and NEVER on the bare 0.35
        # DEFAULT_CAPTURE_CONFIG fallback alone (no explicit signal) — a stock profile with no
        # pruning policy and no capture override must still prune NOTHING (today's behavior).
        confidence_only = False
        if capture_floor_explicit is not None and ttl_env is None:
            if default_rule.tier == "exempt":
                default_rule = PruningRule(**{**default_rule.model_dump(), "tier": "soft"})
                confidence_only = True
            if document_rule.tier == "exempt":
                document_rule = PruningRule(**{**document_rule.model_dump(), "tier": "soft"})
                confidence_only = True

        return cls(
            default_rule=default_rule,
            entity_rules=entity_rules,
            document_rule=document_rule,
            # ALWAYS the full effective demote floor (defaults 0.35 < capture.demote_floor < env),
            # never None -- so `_eff_floor(rule.min_confidence, min_confidence)` (used by
            # select_candidates for entities/documents/relationships) combines against the SAME
            # baseline the promote side (`_promotion_floor_for`/`_demote_floor()`) uses. Safe even
            # when nothing is configured: an EXEMPT tier still `continue`s before this value is
            # ever read (see the entity/document/relationship scoring loops below), so a stock
            # profile with no pruning policy prunes NOTHING regardless of this number.
            min_confidence=capture_floor,
            halflife_days=_f(env, "CG_PRUNE_HALFLIFE_DAYS"),
            max_batch=_i(env, "CG_MAX_PRUNE_BATCH", DEFAULT_MAX_BATCH),
            confidence_only=confidence_only,
        )

    def rule_for_entity(self, entity_type: str) -> PruningRule:
        return self.entity_rules.get(entity_type, self.default_rule)


@dataclass
class PruneCandidate:
    kind: str                          # "entity" | "document" | "relationship"
    tier: str                          # resolved rule tier ("soft" | "hard")
    reasons: List[str]
    age_days: Optional[float]
    victim_event_ids: List[int]        # events a hard commit would purge (entity + cascade rels / doc)
    cascade_relationships: int         # current relationships that would cascade (entities only)
    entity_type: Optional[str] = None
    key: Optional[str] = None
    doc_id: Optional[str] = None
    # Relationship identity (kind == "relationship"): the CANONICAL natural-key endpoints (already
    # run through store._natural_key, so dict/composite/case variants converge) that the demote
    # target needs — matching _apply_demotion's WHERE clause and _target_key's relationship tuple.
    rel_key: Optional[str] = None
    from_type: Optional[str] = None
    from_natural_key: Optional[str] = None
    to_type: Optional[str] = None
    to_natural_key: Optional[str] = None
    # The lookup value for _entity_retraction_targets, which RE-DERIVES its key argument: the raw
    # resolution-property dict for a resolution-policy type (so it derives back to `key`), else the
    # natural key. Internal — never serialized.
    lookup: object = None

    def label(self) -> str:
        if self.kind == "entity":
            return f"{self.entity_type}:{self.key}"
        if self.kind == "relationship":
            return (f"{self.from_type}:{self.from_natural_key} -{self.rel_key}-> "
                    f"{self.to_type}:{self.to_natural_key}")
        return f"document:{self.doc_id}"

    def to_dict(self) -> dict:
        d = {"kind": self.kind, "tier": self.tier, "reasons": self.reasons,
             "age_days": (round(self.age_days, 1) if self.age_days is not None else None),
             "victim_event_count": len(self.victim_event_ids),
             "cascade_relationships": self.cascade_relationships}
        if self.kind == "entity":
            d["entity_type"], d["key"] = self.entity_type, self.key
        elif self.kind == "relationship":
            d.update(rel_key=self.rel_key, from_type=self.from_type,
                     from_natural_key=self.from_natural_key, to_type=self.to_type,
                     to_natural_key=self.to_natural_key)
        else:
            d["doc_id"] = self.doc_id
        return d


@dataclass
class PrunePlan:
    candidates: List[PruneCandidate]
    entities_scanned: int
    documents_scanned: int
    capped: bool
    generated_at: str

    def to_dict(self) -> dict:
        return {
            "generated_at": self.generated_at,
            "entities_scanned": self.entities_scanned,
            "documents_scanned": self.documents_scanned,
            "candidate_count": len(self.candidates),
            "capped": self.capped,
            "by_tier": {t: sum(1 for c in self.candidates if c.tier == t)
                        for t in ("soft", "hard")},
            "candidates": [c.to_dict() for c in self.candidates],
        }


def entity_ident(store, resolution: Dict[str, List[str]], etype: str, payload: dict, entity_key):
    """The (entity_type, natural_key) identity ONE entity event derives to — the SAME derivation
    the materialized `entity.natural_key` column uses (see ``kinds._apply_entity`` / ``replay()``):
    ``derive_key`` from the event's OWN properties when the type has a resolution
    policy (falling back to ``entity_key`` if the event doesn't carry the identifying properties),
    else the raw, UNNORMALIZED ``entity_key`` unchanged.

    This is the SHARED identity primitive for entity targets — used both by ``select_candidates``'s
    log fold (to key confidence/verified/staleness per identity) and by P4's ``auto_promotions``
    (to derive a re-asserted event's target) — so a promotion's target can only ever match a
    demotion's target when they really are the same fact. Do not reimplement this derivation
    elsewhere; identity parity between demote and promote is the whole correctness point."""
    props = (payload or {}).get("properties", {})
    if resolution.get(etype):
        try:
            derived = store.derive_key(etype, props)
        except Exception:
            derived = None
        nk = derived if derived is not None else entity_key
    else:
        nk = entity_key
    return (etype, nk)


def select_candidates(store, topology: Topology, policy: PrunePolicy,
                      now: Optional[datetime] = None) -> PrunePlan:
    """Fold the log once and return the pruning plan (read-only). ``now`` is injectable for tests;
    it defaults to the current UTC time.

    Scoring is O(entities + relationships + log_events): the per-entity/-document age, confidence,
    and orphan signals come from a single ``read_events`` pass plus the materialized entity/
    relationship tables. Exact victim/cascade event ids are computed ONLY for the final, batch-capped
    candidate set (via ``_entity_retraction_targets``) — never per scanned entity."""
    now = now or datetime.now(timezone.utc)
    resolution = topology.resolution_map()

    # --- one pass over the log: latest stamp/confidence/verified per entity identity + document ---
    ent_stamp: Dict[tuple, datetime] = {}
    ent_conf: Dict[tuple, Optional[float]] = {}
    ent_verified: Dict[tuple, bool] = {}
    doc_stamp: Dict[str, datetime] = {}
    doc_conf: Dict[str, Optional[float]] = {}
    doc_verified: Dict[str, bool] = {}
    doc_events: Dict[str, List[int]] = {}
    rel_stamp: Dict[tuple, datetime] = {}
    rel_conf: Dict[tuple, Optional[float]] = {}
    rel_verified: Dict[tuple, bool] = {}
    rel_meta: Dict[tuple, dict] = {}
    # Explicit human verification markers, keyed by `_target_key` and folded in this SAME pass
    # (latest wins). Kept separate from the per-kind `*_verified` dicts above — those record the
    # `verified` flag INLINE on a fact event, a weaker signal that a writer sets while asserting
    # content. A marker is a deliberate, standalone human act, so it takes precedence when present
    # (and can withdraw itself with `verified: false`, which an inline flag can never do).
    verif: Dict[tuple, bool] = {}

    def _fold_conf(d, key, c):
        # BEST (max) confidence per identity, so a single later low-confidence update to an entity
        # or relationship that was ONCE asserted confidently does NOT demote it (no blast radius).
        # None = no confidence recorded; it never lowers an existing max and never marks low-conf.
        if c is None:
            d.setdefault(key, None)
        else:
            prev = d.get(key)
            d[key] = c if prev is None else max(prev, c)

    def _ident(etype, payload, entity_key):
        return entity_ident(store, resolution, etype, payload, entity_key)

    for ev in lean_events(store):    # cg230: the fold reads no document text
        kind = ev["kind"]
        payload = ev["payload"] or {}
        stamp = LogStoreBase._parse_ts(
            (payload.get("_prov", {}) or {}).get("observed_at") or ev["ts"])
        if kind == "entity":
            ident = _ident(ev["entity_type"], payload, ev["entity_key"])
            ent_stamp[ident] = stamp                      # latest wins (read_events oldest-first)
            _fold_conf(ent_conf, ident, ev.get("confidence"))   # BEST confidence (no blast radius)
            ent_verified[ident] = bool(ev.get("verified"))
        elif kind == "relationship":
            rk, ft, fk = payload.get("rel_key"), payload.get("from_type"), payload.get("from_key")
            tt, tk = payload.get("to_type"), payload.get("to_key")
            if not (rk and ft and tt) or fk is None or tk is None:
                continue                                  # need full endpoint identity for a target
            # CANONICALIZE endpoints: from_key/to_key may be a dict (composite/resolution key), a
            # bare string, or vary in case/spacing. store._natural_key folds all of them to the same
            # hashable normalized string the entity table stores — so `rid` is always hashable and
            # equivalent shapes fold together (no crash, no split fold, reliable dedup).
            try:
                fnk = store._natural_key(ft, fk)
                tnk = store._natural_key(tt, tk)
            except Exception:
                continue                                  # unresolvable endpoint shape -> skip
            rid = (rk, ft, fnk, tt, tnk)
            rel_stamp[rid] = stamp
            _fold_conf(rel_conf, rid, ev.get("confidence"))
            rel_verified[rid] = bool(ev.get("verified"))
            rel_meta[rid] = {"rel_key": rk, "from_type": ft, "from_natural_key": fnk,
                             "to_type": tt, "to_natural_key": tnk}
        elif kind == "document":
            did = payload.get("doc_id")
            if not did:
                continue
            doc_stamp[did] = stamp
            _fold_conf(doc_conf, did, ev.get("confidence"))   # BEST confidence, like entities/edges
            doc_verified[did] = bool(ev.get("verified"))
            doc_events.setdefault(did, []).append(ev["event_id"])
        elif kind == "verification":
            tk = _target_key(payload.get("target") or {})
            if tk is not None:
                verif[tk] = bool(payload.get("verified", True))

    entities = store.current_entities()
    documents = store.current_documents()

    # degree from CURRENT relationships (post-merge/alias, accurate) keyed by entity identity.
    id_to_ident = {e["entity_id"]: (e["entity_type"], e["natural_key"]) for e in entities}
    degree: Dict[tuple, int] = {}
    for r in store.current_relationships():
        for eid in (r["from_entity_id"], r["to_entity_id"]):
            ident = id_to_ident.get(eid)
            if ident is not None:
                degree[ident] = degree.get(ident, 0) + 1

    def _age_days(stamp):
        if stamp is None:
            return None
        return max(0.0, (now - stamp).total_seconds() / 86400.0)   # future-date clamp

    pre: List[PruneCandidate] = []

    # --- score entities ---
    for e in entities:
        rule = policy.rule_for_entity(e["entity_type"])
        if rule.tier == "exempt":
            continue
        ident = (e["entity_type"], e["natural_key"])
        age = _age_days(ent_stamp.get(ident))
        conf = ent_conf.get(ident)
        # An explicit verification marker wins over the inline flag (see `verif` above).
        verified = verif.get(("entity",) + ident, ent_verified.get(ident, False))
        orphan = degree.get(ident, 0) == 0
        floor = _eff_floor(rule.min_confidence, policy.min_confidence)
        low_conf = floor is not None and conf is not None and conf < floor
        age_stale = rule.ttl_days is not None and age is not None and age >= rule.ttl_days

        reasons: List[str] = []
        if rule.ttl_days is not None:
            if not age_stale:
                continue                                  # age is the primary gate when set
            reasons.append(f"age {age:.0f}d >= ttl {rule.ttl_days:.0f}d")
        else:
            # confidence_only (the CG_PRUNE_MIN_CONFIDENCE env shortcut) never triggers on orphan —
            # a confident isolated fact must survive; only low confidence demotes it.
            trigger_orphan = orphan and not policy.confidence_only
            if not (trigger_orphan or low_conf):
                continue                                  # no TTL: qualify on orphan/low-confidence
        if orphan and not policy.confidence_only:
            reasons.append("orphan (0 relationships)")
        if low_conf:
            reasons.append(f"confidence {conf:.2f} < {floor:.2f}")
        if rule.protect_verified and verified:
            continue                                      # human-confirmed facts are shielded

        lookup = e["properties"] if resolution.get(e["entity_type"]) else e["natural_key"]
        pre.append(PruneCandidate(
            kind="entity", tier=rule.tier, reasons=reasons, age_days=age,
            victim_event_ids=[], cascade_relationships=degree.get(ident, 0),
            entity_type=e["entity_type"], key=e["natural_key"], lookup=lookup))

    # --- score documents ---
    drule = policy.document_rule
    if drule.tier != "exempt":
        floor_g = policy.min_confidence
        for d in documents:
            did = d["doc_id"]
            age = _age_days(doc_stamp.get(did))
            conf = doc_conf.get(did)
            verified = verif.get(("document", did), doc_verified.get(did, False))
            floor = _eff_floor(drule.min_confidence, floor_g)
            low_conf = floor is not None and conf is not None and conf < floor
            age_stale = drule.ttl_days is not None and age is not None and age >= drule.ttl_days

            reasons = []
            if drule.ttl_days is not None:
                if not age_stale:
                    continue
                reasons.append(f"age {age:.0f}d >= ttl {drule.ttl_days:.0f}d")
            else:
                if not low_conf:
                    continue
            if low_conf:
                reasons.append(f"confidence {conf:.2f} < {floor:.2f}")
            if drule.protect_verified and verified:
                continue
            pre.append(PruneCandidate(
                kind="document", tier=drule.tier, reasons=reasons, age_days=age,
                victim_event_ids=[], cascade_relationships=0, doc_id=did))

    # --- score relationships (confidence-only; a relationship has no orphan/degree concept) ---
    # Relationships use the default rule (there is no per-relationship rule). We fold each edge's
    # BEST confidence from the log and demote the ones that were never asserted confidently, so a
    # low-confidence captured edge stops showing as trusted structure (its materialized `demoted`
    # flag is what describe_entity surfaces to recall).
    rrule = policy.default_rule
    if rrule.tier != "exempt":
        floor = _eff_floor(rrule.min_confidence, policy.min_confidence)
        for rid, meta in rel_meta.items():
            conf = rel_conf.get(rid)
            # rid is (rel_key, from_type, from_nk, to_type, to_nk); `_target_key` for a
            # relationship keys on (rel_key, from_nk, to_nk) — mirror that exactly.
            verified = verif.get(("relationship", rid[0], rid[2], rid[4]),
                                 rel_verified.get(rid, False))
            age = _age_days(rel_stamp.get(rid))
            low_conf = floor is not None and conf is not None and conf < floor
            age_stale = rrule.ttl_days is not None and age is not None and age >= rrule.ttl_days

            reasons = []
            if rrule.ttl_days is not None:
                if not age_stale:
                    continue
                reasons.append(f"age {age:.0f}d >= ttl {rrule.ttl_days:.0f}d")
            else:
                if not low_conf:
                    continue                              # confidence-only for edges
            if low_conf:
                reasons.append(f"confidence {conf:.2f} < {floor:.2f}")
            if rrule.protect_verified and verified:
                continue
            pre.append(PruneCandidate(
                kind="relationship", tier=rrule.tier, reasons=reasons, age_days=age,
                victim_event_ids=[], cascade_relationships=0, **meta))

    # oldest-first (most stale ranks highest); unknown-age candidates sort last.
    pre.sort(key=lambda c: (c.age_days is not None, c.age_days if c.age_days is not None else 0.0),
             reverse=True)

    capped = len(pre) > policy.max_batch
    if capped:
        pre = pre[:policy.max_batch]

    # exact victim/cascade counts for the (small, capped) candidate set only.
    for c in pre:
        if c.kind == "entity":
            try:
                c.victim_event_ids = store._entity_retraction_targets(c.entity_type, c.lookup)
            except Exception:
                c.victim_event_ids = []
        elif c.kind == "document":
            c.victim_event_ids = list(doc_events.get(c.doc_id, []))
        else:
            c.victim_event_ids = []   # relationship: soft-demote only; no hard-purge victims computed

    return PrunePlan(candidates=pre, entities_scanned=len(entities),
                     documents_scanned=len(documents), capped=capped,
                     generated_at=now.astimezone(timezone.utc).isoformat())


# ── P3: apply / undo / audit — write the reversible demotion markers ──────────────────────────────
def candidate_target(c: PruneCandidate) -> dict:
    """The marker `target` descriptor for a candidate — the resolved identity only (no fact
    content). Entities carry their already-normalized `natural_key` so _apply_demotion matches
    without re-deriving."""
    if c.kind == "entity":
        return {"type": "entity", "entity_type": c.entity_type, "natural_key": c.key}
    if c.kind == "relationship":
        # from/to_natural_key are already canonical, so _apply_demotion matches WITHOUT re-deriving.
        return {"type": "relationship", "rel_key": c.rel_key,
                "from_type": c.from_type, "from_natural_key": c.from_natural_key,
                "to_type": c.to_type, "to_natural_key": c.to_natural_key}
    return {"type": "document", "doc_id": c.doc_id}


def _target_key(target: dict):
    """A hashable identity for a marker target, so demotion/promotion markers fold last-wins."""
    t = (target or {}).get("type")
    if t == "entity":
        return ("entity", target.get("entity_type"), target.get("natural_key") or target.get("key"))
    if t == "document":
        return ("document", target.get("doc_id"))
    if t == "relationship":
        # Prefer the canonical natural-key endpoints (so dict/bare/case shape variants dedupe as
        # one); fall back to raw from_key/to_key for older markers written before canonicalization.
        return ("relationship", target.get("rel_key"),
                target.get("from_natural_key") or target.get("from_key"),
                target.get("to_natural_key") or target.get("to_key"))
    return None


def undo_deadline(now: datetime, undo_days) -> Optional[str]:
    """The ISO undo-window deadline `undo_days` from `now`, or None when no window is configured."""
    if not undo_days or undo_days <= 0:
        return None
    return (now + timedelta(days=float(undo_days))).astimezone(timezone.utc).isoformat()


def build_demotion_events(candidates, actor: str, now: datetime,
                          undo_days=None, policy_id=None) -> List[dict]:
    """Contentless `demotion` marker events for the candidates: {target, actor, tier} plus an
    optional `undo_deadline` / `policy_id`. Appended (not applied) by the caller under write_lock."""
    dl = undo_deadline(now, undo_days)
    out = []
    for c in candidates:
        payload = {"target": candidate_target(c), "actor": actor, "tier": c.tier}
        if dl:
            payload["undo_deadline"] = dl
        if policy_id:
            payload["policy_id"] = policy_id
        out.append({"kind": "demotion", "payload": payload})
    return out


def demotions_from_events(events) -> List[dict]:
    """The payloads of targets CURRENTLY demoted, folded from an ALREADY-READ event list
    (oldest-first) — the latest marker per target is a `demotion` (a later `promotion` clears it).

    Split out of ``current_demotions`` so a caller that has already paid for ``read_events()``
    (the diff-first ``canongraph digest``) reuses that ONE read instead of folding the log twice.
    Behaviour is identical — ``current_demotions`` is now literally this over ``store.read_events()``."""
    latest: Dict[tuple, tuple] = {}
    for ev in events:
        if ev["kind"] in ("demotion", "promotion"):
            p = ev["payload"] or {}
            tk = _target_key(p.get("target") or {})
            if tk is not None:
                latest[tk] = (ev["kind"], p)
    return [p for (kind, p) in latest.values() if kind == "demotion"]


def demoted_target_keys(events) -> set:
    """The hashable ``_target_key`` identities of everything CURRENTLY demoted, from an already-read
    event list. The digest uses this to keep demoted facts out of "here's what you know" — the
    guesses the demote loop exists to suppress must never be re-surfaced by the session digest."""
    return {_target_key(p.get("target") or {}) for p in demotions_from_events(events)}


def current_demotions(store) -> List[dict]:
    """The payloads of targets CURRENTLY demoted — the latest marker per target is a `demotion`
    (a later `promotion` clears it). Folded from the retained markers (read_events oldest-first)."""
    return demotions_from_events(_events_of(store, ("demotion", "promotion")))


def _events_of(store, kinds) -> List[dict]:
    """The events of `kinds`, oldest first. cg229: read by kind where the store can (opening a
    dossier folds these markers - `/v1/facts/impact`; `read_events()` decoded the whole log, every
    document's text and table, and the store kept it for the life of the process)."""
    of = getattr(store, "read_events_of", None)
    if of is not None:
        return of(kinds)
    return [e for e in store.read_events() if e["kind"] in kinds]


def undemoted_candidates(store, candidates):
    """Drop candidates whose target is ALREADY demoted. A repeated `prune apply` (notably the
    session-end auto-demote, which runs every session) would otherwise append a fresh `demotion`
    marker for a still-demoted fact each time — harmless to STATE (last-wins) but it bloats the log
    and keeps pushing the undo deadline forward, so a hard-tier fact could never age out. Idempotent."""
    already = {_target_key(p.get("target") or {}) for p in current_demotions(store)}
    return [c for c in candidates if _target_key(candidate_target(c)) not in already]


def build_undo_events(store, actor: str, now: datetime, within_window_only=True) -> List[dict]:
    """`promotion` events reverting currently-demoted targets. With `within_window_only`, a target
    whose undo_deadline has already elapsed is left demoted (its window closed — it awaits a hard
    commit in P4); a demotion with no deadline is always undoable."""
    out = []
    for p in current_demotions(store):
        dl = p.get("undo_deadline")
        if within_window_only and dl is not None:
            try:
                if LogStoreBase._parse_ts(dl) < now:
                    continue
            except Exception:
                pass
        out.append({"kind": "promotion", "payload": {"target": p["target"], "actor": actor}})
    return out


# ── The up-pole: human verification markers ──────────────────────────────────────────────────────
# Automated pruning is a one-way trust ratchet: `select_candidates` can only ever LOWER confidence
# in a fact (demote it out of trusted recall). `protect_verified` — the shield that exempts a
# vouched-for fact from demotion — has been read by all three scoring loops since P0 but had NO
# writer: nothing in the system could mark an EXISTING fact verified. These are that writer.
#
# Shape: a contentless marker (`{target, actor, verified, note?}`), deliberately the SAME shape as
# `demotion`/`promotion` (see LogStoreBase._validate_event). That choice is load-bearing:
#   * It applies UNIFORMLY to entities, relationships AND documents. The alternative — re-asserting
#     the fact with `verified=true` — cannot: entity properties MERGE on materialization but
#     document `text` REPLACES it (kinds._apply_document), so a contentless
#     re-assertion would silently blank the document it was meant to vouch for.
#   * It is privacy-safe and cheap: no fact content is duplicated into the log, and because
#     `verification` is not in `_compute_changed`'s marker-fallback tuple (and materializes no
#     row), it needs NO graph re-projection — exactly like demotion/promotion.
#   * It is reversible: `verified: false` withdraws a prior confirmation, latest marker wins.


def build_verification_events(targets: List[dict], actor: str, verified: bool = True,
                              note: Optional[str] = None) -> List[dict]:
    """Contentless `verification` markers for `targets` (marker `target` descriptors, as produced by
    ``candidate_target``). `verified=False` WITHDRAWS a previous confirmation. Appended (not
    applied) by the caller under write_lock, exactly like ``build_demotion_events``."""
    out = []
    for t in targets:
        payload = {"target": t, "actor": actor, "verified": bool(verified)}
        if note:
            payload["note"] = note
        out.append({"kind": "verification", "payload": payload})
    return out


def current_verifications(store) -> Dict[tuple, bool]:
    """``{_target_key(target): verified}`` for every target carrying a verification marker — the
    LATEST marker per target wins (read_events is oldest-first), so a later `verified: false`
    withdraws an earlier confirmation. Mirrors ``current_demotions``'s fold."""
    latest: Dict[tuple, bool] = {}
    for ev in _events_of(store, ("verification",)):
        if ev["kind"] == "verification":
            p = ev["payload"] or {}
            tk = _target_key(p.get("target") or {})
            if tk is not None:
                latest[tk] = bool(p.get("verified", True))
    return latest


def target_spec(target: dict) -> Optional[str]:
    """The string form of a marker `target` — the INVERSE of ``parse_target``, so anything this
    emits can be handed straight back to `confirm` / `prune undo --target`. This is what closes the
    loop between "here are your shakiest facts" and "confirm this one"."""
    t = (target or {}).get("type")
    if t == "entity":
        nk = target.get("natural_key") or target.get("key")
        return f"{target.get('entity_type')}:{nk}" if nk is not None else None
    if t == "document":
        return f"document:{target.get('doc_id')}"
    if t == "relationship":
        return ("relationship:{rel_key}:{ft}:{fnk}:{tt}:{tnk}".format(
            rel_key=target.get("rel_key"), ft=target.get("from_type"),
            fnk=target.get("from_natural_key") or target.get("from_key"),
            tt=target.get("to_type"),
            tnk=target.get("to_natural_key") or target.get("to_key")))
    return None


def target_exists(store, target: dict) -> bool:
    """Whether a marker target names a fact that CURRENTLY exists in the materialized state.

    Confirming is a statement about a real fact, so the caller must be able to refuse a target that
    resolves to nothing rather than silently appending a marker for a phantom (which would then sit
    in the log forever, matching nothing). Matches on the SAME canonical identity the demotion
    machinery uses, so "confirmable" and "demotable" can never disagree."""
    t = (target or {}).get("type")
    if t == "entity":
        nk = target.get("natural_key") or target.get("key")
        return any(e["entity_type"] == target.get("entity_type") and e["natural_key"] == nk
                   for e in store.current_entities())
    if t == "document":
        return any(d["doc_id"] == target.get("doc_id") for d in store.current_documents())
    if t == "relationship":
        ident = {e["entity_id"]: (e["entity_type"], e["natural_key"])
                 for e in store.current_entities()}
        want = (target.get("rel_key"),
                target.get("from_type"), target.get("from_natural_key") or target.get("from_key"),
                target.get("to_type"), target.get("to_natural_key") or target.get("to_key"))
        for r in store.current_relationships():
            frm, to = ident.get(r["from_entity_id"]), ident.get(r["to_entity_id"])
            if frm and to and (r["rel_key"], frm[0], frm[1], to[0], to[1]) == want:
                return True
        return False
    return False


def _flap_counts(store) -> Dict[tuple, int]:
    """How many times each target has CHANGED trust direction (demote -> promote -> demote ...).
    A fact that keeps flapping is contested — the system and its sources disagree about it — which
    is a far better "needs a human" signal than raw marker count. A monotonic history (demoted once
    and left there) scores 0: that is the ratchet working, not a dispute."""
    seq: Dict[tuple, List[str]] = {}
    for m in audit_markers(store):
        tk = _target_key(m.get("target") or {})
        if tk is not None:
            seq.setdefault(tk, []).append(m["kind"])
    return {tk: sum(1 for a, b in zip(ks, ks[1:]) if a != b) for tk, ks in seq.items()}


def shaky_facts(store, topology: Topology, policy: PrunePolicy, limit: int = 20,
                now: Optional[datetime] = None) -> List[dict]:
    """The facts most in need of a HUMAN verdict, worst-first — the read half of the up-pole.

    Ranked by how much trust the system has already lost in a fact, and how unstable that judgment
    has been:
      * `demoted`  — currently demoted, i.e. actively excluded from trusted recall right now;
      * `at_risk`  — a live pruning candidate: the next `prune` would demote it;
      * flapping   — it has oscillated between demoted and promoted (see ``_flap_counts``).

    Already-confirmed facts are EXCLUDED: they have had their human verdict, and re-surfacing them
    would make the queue impossible to ever finish. Each row carries a `target` spec string that can
    be passed straight to `confirm` (or `prune undo --target`) — see ``target_spec``.

    Read-only: this is a fold over the log and the pruning plan, and writes nothing."""
    verified = {tk for tk, v in current_verifications(store).items() if v}
    flaps = _flap_counts(store)
    demoted = {}
    for p in current_demotions(store):
        tk = _target_key(p.get("target") or {})
        if tk is not None:
            demoted[tk] = p

    rows: Dict[tuple, dict] = {}

    def _row(target, status, reasons, tier=None):
        tk = _target_key(target or {})
        if tk is None or tk in verified:
            return
        # A demoted fact outranks an at-risk one; never let the weaker status overwrite it.
        if tk in rows and rows[tk]["status"] == "demoted":
            return
        flap = flaps.get(tk, 0)
        rows[tk] = {
            "target": target_spec(target),
            "kind": target.get("type"),
            "status": status,
            "tier": tier,
            "reasons": reasons,
            "flap_count": flap,
            "score": (100 if status == "demoted" else 50) + 10 * flap,
        }

    for tk, p in demoted.items():
        _row(p.get("target"), "demoted",
             ["demoted out of trusted recall"], tier=p.get("tier"))
    for c in select_candidates(store, topology, policy, now=now).candidates:
        _row(candidate_target(c), "at_risk", list(c.reasons), tier=c.tier)

    ordered = sorted(rows.values(), key=lambda r: (-r["score"], r["target"] or ""))
    return ordered[: max(0, int(limit))]


# ── P4: close the ratchet — auto-promotion on confident re-assertion (Fable F2) ────────────────
# The demote machinery above is a one-way ratchet unless something appends `promotion` markers for
# a demoted target that's later re-asserted with real confidence. This is that "something": a PURE
# function over a batch of just-appended events, called from inside the SAME write_lock as the
# ingest that appended them (see server.ingest / server._ingest_document_impl). It never resurrects
# a fact on its own — only a NEW confident assertion (or an explicit verified=True) promotes it.

DEFAULT_AUTO_PROMOTE_CAP = 50


def _demote_floor(env=None) -> float:
    """The GLOBAL confidence floor a re-assertion must meet (or exceed) to auto-promote a
    currently-demoted target. Reads the SAME ``CG_PRUNE_MIN_CONFIDENCE`` env var the confidence-
    only demote shortcut uses (``PrunePolicy.resolve``), defaulting to 0.35 so 'demoted below X,
    promoted at or above X' is one consistent number in the common (no per-type override) case.

    This is only the env/global HALF of the effective floor. A per-entity-type or per-document-
    rule ``min_confidence`` (topology ``PruningPolicyDef`` / profile.json ``"pruning"`` override —
    the SAME ``PrunePolicy`` the demote side resolves) takes precedence via ``_eff_floor`` the
    SAME way it does for demotion, so a fact demoted at a stricter per-type floor is only promoted
    at that SAME stricter floor. Per-type support is not a future (P6) feature — the schema
    supports it today; see ``_promotion_floor_for`` and ``auto_promotions``'s ``policy`` handling."""
    v = _f(os.environ if env is None else env, "CG_PRUNE_MIN_CONFIDENCE")
    return v if v is not None else 0.35


def _promotion_floor_for(policy: Optional["PrunePolicy"], target: dict, global_floor: float) -> float:
    """The effective confidence floor for a specific promotion TARGET (entity/relationship/
    document) — the SAME ``_eff_floor(rule.min_confidence, policy.min_confidence)`` lookup
    ``select_candidates`` uses on the demote side (per entity type via ``rule_for_entity``, per
    document via ``document_rule``, per relationship via ``default_rule`` — there is no per-
    relationship rule, mirroring ``select_candidates``'s relationship scoring). So a fact demoted
    at a per-type/per-rule floor is only promoted at confidence >= that SAME floor, never the bare
    global default.

    Falls back to the plain ``global_floor`` when no ``policy`` is supplied (legacy callers that
    pass only ``floor=``) — and is BYTE-IDENTICAL to ``global_floor`` whenever the target's type
    carries no override, since ``_eff_floor(None, global_floor) == global_floor``. So existing
    tests/shipped topologies with no per-type ``min_confidence`` override see no behavior change."""
    if policy is None:
        return global_floor
    ttype = target.get("type")
    if ttype == "entity":
        rule = policy.rule_for_entity(target.get("entity_type"))
    elif ttype == "document":
        rule = policy.document_rule
    else:   # relationship -- no per-relationship rule; mirrors select_candidates's default_rule use
        rule = policy.default_rule
    return _eff_floor(rule.min_confidence, global_floor)


def _promotion_target_for_event(store, resolution, ev: dict) -> Optional[dict]:
    """The demotion-target-SHAPED dict a re-asserted event maps to, derived with the EXACT same
    identity logic the demotion side used for that kind — entities via ``entity_ident`` (the
    resolution-policy-aware natural key), relationships via the canonical ``store._natural_key``
    endpoints (mirroring ``select_candidates``'s relationship fold and ``candidate_target``),
    documents via their ``doc_id``. Returns None when the event's shape can't be safely identified
    (missing fields, unresolvable endpoint) — FAIL SAFE: no promotion target is emitted rather than
    a mismatched one, so the caller simply skips the event."""
    if not isinstance(ev, dict):
        return None
    kind = ev.get("kind")
    payload = ev.get("payload") or {}
    if kind == "entity":
        etype = ev.get("entity_type")
        if not etype:
            return None
        _, nk = entity_ident(store, resolution, etype, payload, ev.get("entity_key"))
        if nk is None:
            return None
        return {"type": "entity", "entity_type": etype, "natural_key": nk}
    if kind == "relationship":
        rk, ft, fk = payload.get("rel_key"), payload.get("from_type"), payload.get("from_key")
        tt, tk = payload.get("to_type"), payload.get("to_key")
        if not (rk and ft and tt) or fk is None or tk is None:
            return None
        try:
            fnk = store._natural_key(ft, fk)
            tnk = store._natural_key(tt, tk)
        except Exception:
            return None
        return {"type": "relationship", "rel_key": rk, "from_type": ft, "from_natural_key": fnk,
                "to_type": tt, "to_natural_key": tnk}
    if kind == "document":
        did = payload.get("doc_id")
        if not did:
            return None
        return {"type": "document", "doc_id": did}
    if kind == "verification":
        # A verification marker already CARRIES the demotion-shaped target it vouches for (it is
        # built from `candidate_target`), so identity parity is exact by construction — there is
        # nothing to re-derive. Whether it actually promotes is decided by the caller (a
        # `verified: false` withdrawal must not).
        t = payload.get("target")
        return t if isinstance(t, dict) and t.get("type") else None
    return None


def _undo_window_open(payload: dict, now: datetime) -> bool:
    """True unless the demoted target's undo window has ALREADY elapsed. Mirrors
    ``build_undo_events(within_window_only=True)``'s gate EXACTLY (same field, same parse, same
    fail-open-on-unparseable behavior) so an auto-promotion can never resurrect a target a manual
    `prune undo` would also refuse — most importantly a hard-tier demotion past its undo window,
    which awaits a hard commit (P4 purge), not a resurrection."""
    dl = payload.get("undo_deadline")
    if dl is None:
        return True
    try:
        return not (LogStoreBase._parse_ts(dl) < now)
    except Exception:
        return True   # unparseable deadline -> fail OPEN, matching build_undo_events's `pass`


def auto_promotions(store, events: List[dict], floor: float, now: Optional[datetime] = None,
                    cap: int = DEFAULT_AUTO_PROMOTE_CAP,
                    topology: Optional[Topology] = None,
                    profile_meta: Optional[dict] = None, env=None) -> List[dict]:
    """`promotion` marker events for currently-demoted targets that `events` re-assert at
    confidence >= the EFFECTIVE floor for that target's type, OR with `verified=True` (a human
    confirmation restores trust regardless of confidence). This is the P4 fix for the demote
    ratchet (Fable F2): the ONLY way a fact comes back is a NEW confident assertion in THIS batch —
    a demoted fact never resurrects itself, and ingesting a brand-new (never-demoted) fact never
    emits a marker.

    The effective floor mirrors the demote side EXACTLY (P4 review floor-asymmetry fix): `floor`
    is the GLOBAL default (``_demote_floor()``, 0.35 unless ``CG_PRUNE_MIN_CONFIDENCE`` is set);
    when `topology` is also passed, the SAME ``PrunePolicy`` the demote path (`select_candidates`)
    resolves is used to look up a per-entity-type / per-document-rule ``min_confidence`` override
    for each event's target and combine it with `floor` via ``_eff_floor`` (the STRICTER of the
    two) — see ``_promotion_floor_for``. So a fact demoted at a stricter per-type floor can only be
    promoted at that SAME stricter floor, never the bare global default. Omitting `topology`
    (legacy callers) falls back to the plain global `floor` everywhere, unchanged from before.

    Identity parity is the correctness crux: each event's target is derived via
    ``_promotion_target_for_event`` — the EXACT identity logic the demotion side used (see that
    function's docstring) — so ``_target_key(promotion_target) == _target_key(demotion_target)``
    for the same fact. An event whose target can't be derived safely is skipped (fail-safe: leave
    it demoted rather than risk a mismatched marker).

    Guardrails: at most `cap` promotions per call (a batch with more re-asserted demoted targets
    than the cap simply promotes the first `cap` in event order; the rest stay demoted for a later
    batch — nothing is lost, nothing is force-processed); a target whose undo window has already
    elapsed is never resurrected (``_undo_window_open``); a target not CURRENTLY demoted never gets
    a marker (no spurious promotions).

    Perf gate (P4 review): before touching the log at all, ``store.has_active_demotions()`` — a
    cheap indexed existence check against the materialized `demoted` flag, NOT a full scan — short-
    circuits to `[]` when nothing anywhere is currently demoted, which is the overwhelmingly common
    ingest. Only when something IS demoted does this fall through to ``current_demotions()``'s
    O(log-history) fold. See ``LogStoreBase.has_active_demotions`` for the equivalence argument.

    Callers append the returned events under the SAME write_lock as the batch that triggered them
    (see server.ingest / server._ingest_document_impl) and re-run ``apply_incremental()`` — the
    existing demotion/promotion materialization (log_base / *_log_store) already flips the
    `demoted` flag back; this function only decides WHICH targets qualify."""
    if not store.has_active_demotions():   # cheap indexed check -- avoid read_events() entirely
        return []
    now = now or datetime.now(timezone.utc)
    demoted: Dict[tuple, dict] = {}
    for p in current_demotions(store):
        tk = _target_key(p.get("target") or {})
        if tk is not None:
            demoted[tk] = p
    if not demoted:
        return []
    policy = (PrunePolicy.resolve(topology, profile_meta=profile_meta, env=env)
             if topology is not None else None)
    resolution = store.resolution
    out: List[dict] = []
    for ev in events:
        if len(out) >= cap:
            break
        conf, verified = ev.get("confidence"), bool(ev.get("verified"))
        if ev.get("kind") == "verification":
            # A marker carries its verdict in the payload, not as a top-level flag, and asserts no
            # content — so it has no confidence to weigh. `verified: false` (a withdrawal) falls
            # through the floor check below and correctly promotes NOTHING: it only removes the
            # protect_verified shield, leaving the fact to the pruner's normal judgment.
            conf = None
            verified = bool((ev.get("payload") or {}).get("verified", True))
        target = _promotion_target_for_event(store, resolution, ev)
        if target is None:
            continue
        eff_floor = _promotion_floor_for(policy, target, floor)
        if not verified and (conf is None or conf < eff_floor):
            continue
        tk = _target_key(target)
        payload = demoted.get(tk)
        if payload is None:
            continue
        if not _undo_window_open(payload, now):
            continue
        reason = "verified by user" if verified else f"re-asserted at confidence {conf}"
        out.append({"kind": "promotion",
                    "payload": {"target": target, "actor": "auto-promote", "reason": reason}})
        del demoted[tk]   # one promotion per target per batch
    return out


def parse_target(spec: str, store) -> Optional[dict]:
    """Parse a target spec into a marker `target` DESCRIPTOR (the shape ``candidate_target``
    produces and ``build_demotion_events`` / ``build_verification_events`` embed). This is the
    primitive; ``parse_target_key`` derives its hashable identity from this, so the two can never
    disagree about what a spec means.

    Grammar is shared with `prune undo --target` and `confirm` — see ``parse_target_key`` for the
    supported forms and the resolution/normalization rules. Returns None for an unrecognized or
    malformed spec (never guesses)."""
    if not spec or ":" not in spec:
        return None
    parts = spec.split(":")
    head = parts[0]
    if head == "document" and len(parts) >= 2:
        return {"type": "document", "doc_id": ":".join(parts[1:])}
    if head == "relationship" and len(parts) == 6:
        _, rel_key, from_type, from_key, to_type, to_key = parts
        try:
            fnk = store._natural_key(from_type, from_key)
            tnk = store._natural_key(to_type, to_key)
        except Exception:
            return None
        return {"type": "relationship", "rel_key": rel_key,
                "from_type": from_type, "from_natural_key": fnk,
                "to_type": to_type, "to_natural_key": tnk}
    entity_type, key = head, ":".join(parts[1:])
    if not key:
        return None
    if store.resolution.get(entity_type):
        try:
            nk = store._natural_key(entity_type, key)
        except Exception:
            return None
        # `_natural_key` is NOT idempotent for a resolution-policy type: "Acme" derives to
        # "name=acme", and feeding THAT back in derives "name=name=acme". Specs arrive in both
        # shapes — a human types the raw name, while `target_spec` (and `prune_preview`'s `key`)
        # emit the already-derived natural key — so deriving unconditionally turns a
        # copy-pasted key into a phantom that silently matches nothing. Prefer the derived form
        # (the documented, human-typed case), and fall back to the key exactly as given when
        # THAT is the one naming a real entity. Strictly more permissive: a spec that resolved
        # before still resolves to the same identity.
        if not _entity_exists(store, entity_type, nk) and _entity_exists(store, entity_type, key):
            nk = key
    else:
        nk = key   # no resolution policy -> the natural_key column is the raw, unnormalized key
    return {"type": "entity", "entity_type": entity_type, "natural_key": nk}


def _entity_exists(store, entity_type, natural_key) -> bool:
    """Cheap indexed check that (entity_type, natural_key) names a materialized entity."""
    try:
        return store.find_entity_id(entity_type, natural_key) is not None
    except Exception:
        return False


def parse_target_key(spec: str, store) -> Optional[tuple]:
    """Parse a `prune undo --target` spec into the SAME hashable identity `_target_key` derives
    from a demotion marker's target — so per-target undo (Fable F6) matches by IDENTITY, not raw
    string tokens. Supported forms:

      "<entity_type>:<key>"                                                 -- an entity, e.g.
                                                                                "person:sam rivera"
      "document:<doc_id>"                                                   -- a document
      "relationship:<rel_key>:<from_type>:<from_key>:<to_type>:<to_key>"    -- a relationship

    For an entity type WITH a resolution policy, `<key>` is run through the SAME single-property
    derivation `store._natural_key` uses for aliasing (works only for a SINGLE resolution
    property — a composite-identity type can't be targeted by one string; that's a documented v1
    limitation, not a crash: it falls through to the unparseable-target return below). For an
    entity type with NO resolution policy, `<key>` is matched EXACTLY as stored (raw, case-
    sensitive) — mirroring how such an entity's `natural_key` column is materialized unnormalized.

    Returns None for an unrecognized/malformed spec (caller reports a clean "no matching demoted
    target" rather than raising) — never guesses; an ambiguous spec fails safe to no-match.

    Derived from ``parse_target`` so the spec grammar has exactly ONE implementation: a spec's
    identity is, by construction, the identity of the target descriptor it parses to."""
    return _target_key(parse_target(spec, store) or {})


ARCHIVE_FORMAT = "canongraph-prune-archive/1"


def hard_commit_targets(store, now: datetime) -> List[dict]:
    """Currently-demoted targets ELIGIBLE for a hard purge. This is the THIRD of the three real
    gates that make a hard purge TRIPLE-gated — a target qualifies only when ALL hold:

      1. tier == 'hard'                       (topology assignment, reflected in the marker);
      2. a present, PARSEABLE ``undo_deadline`` (an undo window was actually configured);
      3. that deadline has already ELAPSED   (undo_deadline < now).

    (Gate 0 — the CG_PRUNE_HARD_TIER_ENABLED process gate — is checked by the caller.)

    Fail-SAFE by construction: a hard marker with NO undo_deadline (no window was configured) or an
    UNPARSEABLE one is NOT purge-eligible — it stays demoted/recoverable until a real window is set
    AND has elapsed. A hard purge must never fire off a missing or malformed deadline."""
    out = []
    for p in current_demotions(store):
        if p.get("tier") != "hard":
            continue
        dl = p.get("undo_deadline")
        if dl is None:
            continue                           # no undo window configured -> third gate unmet
        try:
            deadline = LogStoreBase._parse_ts(dl)
        except Exception:
            continue                           # unparseable deadline -> fail SAFE, never purge
        if deadline >= now:
            continue                           # window not yet elapsed -> not eligible
        out.append(p)
    return out


def commit_doc_ids(targets: List[dict]) -> List[str]:
    """The doc_ids a hard `prune commit` of `targets` is about to physically forget.

    Every commit orchestrator needs this exact list more than once — the stored files to delete,
    and the embedding vectors to purge — and each of those is a privacy obligation that was
    already missed once by being open-coded. Naming the list here means "the documents this purge
    destroys" has ONE definition rather than one per obligation per orchestrator.
    """
    return [t["target"]["doc_id"] for t in targets if t["target"]["type"] == "document"]


def _entity_props_for(store, entity_type, natural_key):
    """The current resolution properties for an entity, so retract_entity re-derives its key back to
    `natural_key` (it re-derives its argument). None if the entity is already gone."""
    for e in store.current_entities():
        if e["entity_type"] == entity_type and e["natural_key"] == natural_key:
            return e["properties"]
    return None


def victim_event_ids(store, target: dict) -> List[int]:
    """The log event_ids a hard purge of `target` would physically remove (entity + its cascade, or
    a document's events) — computed BEFORE the purge so they can be archived."""
    t = target.get("type")
    if t == "entity":
        nk = target.get("natural_key") or target.get("key")
        props = _entity_props_for(store, target["entity_type"], nk)
        if props is None:
            return []
        try:
            return store._entity_retraction_targets(target["entity_type"], props)
        except Exception:
            return []
    if t == "document":
        return [ev["event_id"] for ev in lean_events(store)
                if ev["kind"] == "document" and (ev["payload"] or {}).get("doc_id") == target["doc_id"]]
    return []


def build_archive(store, targets: List[dict], actor: str, now: datetime, sync_key=None) -> dict:
    """A recoverable (optionally signed) archive of the events a hard purge is about to delete —
    the segment format reuses sync's _export_event/_sign so `prune restore` can re-append them.
    Signed with the team key when one is available (TAMPER-EVIDENT: `restore_events_from_archive`
    verifies the HMAC fail-closed before re-appending anything); unsigned local file otherwise."""
    from .sync import _export_event, _sign
    ids = set()
    for p in targets:
        ids.update(victim_event_ids(store, p["target"]))
    by = getattr(store, "events_by_ids", None)    # cg230: only the victims, whole
    full = by(ids) if by is not None else {ev["event_id"]: ev for ev in store.read_events()
                                         if ev["event_id"] in ids}
    events = [_export_event(full[i]) for i in sorted(full)]
    manifest = {"format": ARCHIVE_FORMAT, "actor": actor, "event_count": len(events),
                "created_at": now.astimezone(timezone.utc).isoformat(),
                "targets": [p["target"] for p in targets]}
    body = {"manifest": manifest, "events": events}
    if sync_key:
        body["signature"] = _sign(body, sync_key)
    return body


def verify_archive(archive: dict, key) -> None:
    """Fail-CLOSED verification of a prune archive's format + HMAC signature, mirroring
    ``sync.verify_segment`` but for ``ARCHIVE_FORMAT`` (it can't reuse verify_segment, which hard-
    rejects any non-log-segment format). Raises ValueError — restoring NOTHING — on:

      * a malformed archive (not ``{manifest, events}``, or wrong shapes/format);
      * a SIGNED archive whose body was tampered with, whose signature was signed with a different
        key, or which cannot be verified because no ``key`` is configured;
      * an UNSIGNED archive while a ``key`` IS configured (a signed archive was expected).

    An unsigned archive is accepted ONLY when no ``key`` is configured now — consistent with how
    ``build_archive`` signs iff a key exists. A SIGNED archive is ALWAYS verified. Uses
    ``hmac.compare_digest`` (constant-time)."""
    import hmac
    from .sync import _sign
    if not isinstance(archive, dict) or "manifest" not in archive or "events" not in archive:
        raise ValueError("malformed prune archive: expected {manifest, events, [signature]}")
    if not isinstance(archive["manifest"], dict):
        raise ValueError("malformed prune archive: manifest must be a dict")
    if not isinstance(archive["events"], list):
        raise ValueError("malformed prune archive: events must be a list")
    fmt = (archive.get("manifest") or {}).get("format")
    if fmt != ARCHIVE_FORMAT:
        raise ValueError(f"unsupported prune archive format {fmt!r} (expected {ARCHIVE_FORMAT!r})")
    got = archive.get("signature")
    if got is None:
        if key:
            raise ValueError(
                "refusing to restore an UNSIGNED prune archive while a sync key (CG_SYNC_KEY) is "
                "configured — a signed archive was expected; restoring nothing")
        return                                   # no key configured -> unsigned archive is restorable
    if not isinstance(got, str):
        raise ValueError("malformed prune archive: signature must be a string")
    if not key:
        raise ValueError(
            "prune archive is signed but no sync key (CG_SYNC_KEY) is set to verify it — "
            "restoring nothing")
    expected = _sign({"manifest": archive["manifest"], "events": archive["events"]}, key)
    if not hmac.compare_digest(got, expected):
        raise ValueError(
            "prune archive signature verification failed: the archive was tampered with or signed "
            "with a different key — restoring nothing")


def restore_events_from_archive(archive: dict, sync_key=None) -> List[dict]:
    """Re-appendable event dicts reconstructed from an archive's exported events. These are appended
    DIRECTLY to the local log (bypassing the retraction tombstone that would otherwise block a
    re-import), then the caller rebuilds — a bespoke LOCAL recovery, not the sync import path.

    FAIL-CLOSED: the archive's HMAC signature is verified (``verify_archive``) BEFORE any event is
    reconstructed, so a tampered, wrong-key, or unexpectedly-unsigned archive restores NOTHING. The
    verifying key is ``sync_key`` when passed, else it is resolved from ``CG_SYNC_KEY`` /
    profile.json (``profile.sync_key``) — so every caller (CLI, server recovery) is covered even
    if it forgets to pass one."""
    from .profile import sync_key as _resolve_sync_key
    key = sync_key if sync_key is not None else _resolve_sync_key()
    verify_archive(archive, key)                 # raises before any event is reconstructed/appended
    out = []
    for e in archive.get("events", []):
        ev = {"kind": e["kind"], "payload": e.get("payload")}
        for f in ("entity_type", "entity_key", "source", "confidence", "verified"):
            if e.get(f) is not None:
                ev[f] = e[f]
        out.append(ev)
    return out


def audit_markers(store) -> List[dict]:
    """Every demotion/promotion marker (oldest-first) for `prune audit`: the retained markers ARE
    the audit trail — actor, tier, undo_deadline, policy_id, reason, and the target identity.
    `reason` (P4) is populated on auto-promotion markers (e.g. "re-asserted at confidence 0.95" /
    "verified by user"); None for demotions and manual (`prune undo`) promotions, which carry none."""
    out = []
    for ev in _events_of(store, ("demotion", "promotion")):
        if ev["kind"] in ("demotion", "promotion"):
            p = ev["payload"] or {}
            out.append({"event_id": ev["event_id"], "ts": ev["ts"], "kind": ev["kind"],
                        "actor": p.get("actor"), "tier": p.get("tier"),
                        "undo_deadline": p.get("undo_deadline"), "policy_id": p.get("policy_id"),
                        "reason": p.get("reason"), "target": p.get("target")})
    return out
