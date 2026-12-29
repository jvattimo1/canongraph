"""The living schema — the topology as a FOLD of the event log (Phase 4).

WHAT CHANGED, AND WHY. Until Phase 4 the topology was a mutable `topology.yaml` OUTSIDE the log:
replay folded the log through whatever the file said *today*, declared-type checks ran on append
only, and the only way to change the schema was the additive-only `extend` (plus two hand-rolled
non-additive verbs). "Edit the graph and its topology whenever" was impossible without giving up
`rebuild(log) == projection`, because the thing that decided how a log projected was not in the
log.

Now it is. The schema is a sequence of events:

    topology_set          full spec (bootstrap on first open, bulk edits, adopted hand edits)
    type_added / property_added / relationship_added            additive (what `extend` becomes)
    type_renamed / property_renamed / relationship_renamed      relabel ALL history
    type_retired / type_restored                                hide / unhide, data kept
    property_retyped      column type + a recorded coercion rule; failures QUARANTINED, not dropped
    relationship_retargeted   endpoint types
    type_described        the one-sentence meaning (feeds the extraction schema)

and the EFFECTIVE topology at any log position is the fold of those events. `topology.yaml` is a
CACHE written from the fold (so every existing reader keeps working); it is never the truth.

═══ LINEAGE IDS — how a name can change without history changing meaning ═══

A rename must relabel events written BEFORE it (older `technology` entities project as `system`),
but a later type may legitimately reuse the old name (`technology` renamed away, then a NEW
`technology` added). "Apply every later rename to an event" handles both, and the cleanest way to
express it is a stable LINEAGE ID per type / relationship / property:

    name at the event's log position  ->  lineage id  ->  name at the end of the log

A lineage id is the key a type had when it was first declared, salted `key~N` only if that exact
id was already used by another lineage (so a reused name can never alias an old lineage). For
every memory that has never renamed anything, lineage id == key, which is what keeps every
existing entity id, proposal id and replay byte-identical.

═══ DECISION: ENTITY IDS ACROSS A RENAME ═══

Deterministic ids are `"<type>:" + sha256(type NUL key)[:16]`. They are now derived from the TYPE
LINEAGE ID, not the display key. Chosen over "re-derive under the new name and keep the old id as an
alias" because:
  * a rename then touches ZERO ids — every materialized row, mention, citation, vector-store
    reference and id a client is holding stays valid, with no alias table to consult on every read;
  * rename-back is byte-identical to never having renamed (the alias approach would leave a trail
    of alias rows and a different id set);
  * two peers that synced the same events agree on ids without either having seen a rename;
  * the cost is cosmetic: the `<type>:` prefix of an id names the lineage, not the current label.
    Ids were always opaque (nothing parses the prefix — verified by grep), so this is the honest
    trade.

The fold is TOTAL: an event that cannot apply to the state it lands on (a hand-appended rename of
a type that does not exist, a team-sync segment out of order) is recorded in `history` as skipped
and changes nothing — replay must never raise on the source of truth.

This module is a LEAF (it imports only `topology`), so both backends and the kind registry can use
it without a cycle.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from bisect import bisect_left
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .topology import COERCION_RULES, Topology, validate_topology

# Every schema-changing kind. All force a full replay (the effective topology changes how the
# WHOLE log projects), none is a marker (they carry the change itself, not a target descriptor),
# and none materializes a row — replay consumes them through `ReplayPlan`.
SCHEMA_KINDS = (
    "topology_set",
    "type_added", "type_renamed", "type_retired", "type_restored", "type_described",
    "property_added", "property_renamed", "property_retyped",
    "relationship_added", "relationship_renamed", "relationship_retargeted",
)
RENAME_KINDS = ("type_renamed", "property_renamed", "relationship_renamed")
# The evented schema VERBS (canongraph/schema_ops.py) — also the ops a `schema_change` proposal
# may carry. Here, in the leaf, so proposals.py can validate one without importing the verbs.
SCHEMA_OPS = ("add_type", "add_property", "add_relationship",
              "rename_type", "rename_property", "rename_relationship",
              "retire_type", "restore_type", "retype_property", "retarget_relationship",
              "describe", "set_topology")

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*\Z")
_COL_TYPES = ("STRING", "DOUBLE", "INT64", "BOOL")
CACHE_HEADER_RE = re.compile(r"^# canongraph: topology cache .*\(sha=([0-9a-f]{16})\)\s*$")
BOOTSTRAP_ACTOR = "system:bootstrap"
ADOPT_ACTOR = "system:adopted-topology-yaml"


# ── spec helpers ────────────────────────────────────────────────────────────────────────────

def pascal_label(key: str) -> str:
    """snake_case key -> PascalCase label ("ip_address" -> "IpAddress")."""
    return "".join(part.capitalize() for part in key.split("_") if part) or "X"


def spec_of(topology: Topology) -> Dict[str, Any]:
    """The JSON-able spec of a topology, as stored in a `topology_set` payload and the yaml cache.
    `exclude_defaults` keeps it the size of what an author would write."""
    return json.loads(topology.model_dump_json(by_alias=True, exclude_defaults=True))


_LINEAGE_FIELDS_E = ("type_id", "property_ids")
_LINEAGE_FIELDS_R = ("rel_id", "property_ids")


def _semantic(spec: Dict[str, Any]) -> Dict[str, Any]:
    s = copy.deepcopy(spec)
    for e in s.get("entities") or []:
        for f in _LINEAGE_FIELDS_E:
            e.pop(f, None)
    for r in s.get("relationships") or []:
        for f in _LINEAGE_FIELDS_R:
            r.pop(f, None)
    return s


def spec_hash(topology_or_spec) -> str:
    """16-hex digest of a topology's MEANING — everything except lineage bookkeeping. Two specs
    with equal hashes describe the same schema; used to tell "the yaml is our cache" from "someone
    edited it", and in the preview fingerprint."""
    spec = spec_of(topology_or_spec) if isinstance(topology_or_spec, Topology) \
        else topology_or_spec
    blob = json.dumps(_semantic(spec), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


# ── the fold ────────────────────────────────────────────────────────────────────────────────

class SchemaState:
    """The effective schema after some prefix of the log, plus the lineage bookkeeping replay and
    proposal addressing need. Mutated only by `apply_event`."""

    def __init__(self):
        self.spec: Optional[Dict[str, Any]] = None
        self.type_ids: Dict[str, str] = {}             # current type key -> lineage id
        self.rel_ids: Dict[str, str] = {}              # current rel key -> lineage id
        self.prop_ids: Dict[Tuple[str, str], Dict[str, str]] = {}   # (e|r, lineage) -> {name: pid}
        self.used_type_ids: set = set()
        self.used_rel_ids: set = set()
        self.used_prop_ids: Dict[Tuple[str, str], set] = {}
        self.history: List[Dict[str, Any]] = []
        self.last_event_id: int = 0

    # -- id minting (deterministic from fold history alone) --------------------------------
    @staticmethod
    def _fresh(name: str, used: set) -> str:
        if name not in used:
            return name
        n = 2
        while f"{name}~{n}" in used:
            n += 1
        return f"{name}~{n}"

    def _new_type_id(self, key):
        tid = self._fresh(key, self.used_type_ids)
        self.used_type_ids.add(tid)
        return tid

    def _new_rel_id(self, key):
        rid = self._fresh(key, self.used_rel_ids)
        self.used_rel_ids.add(rid)
        return rid

    def _new_prop_id(self, lineage, name):
        used = self.used_prop_ids.setdefault(lineage, set())
        pid = self._fresh(name, used)
        used.add(pid)
        return pid

    def copy(self) -> "SchemaState":
        c = SchemaState()
        c.spec = copy.deepcopy(self.spec)
        c.type_ids = dict(self.type_ids)
        c.rel_ids = dict(self.rel_ids)
        c.prop_ids = {k: dict(v) for k, v in self.prop_ids.items()}
        c.used_type_ids = set(self.used_type_ids)
        c.used_rel_ids = set(self.used_rel_ids)
        c.used_prop_ids = {k: set(v) for k, v in self.used_prop_ids.items()}
        c.history = list(self.history)
        c.last_event_id = self.last_event_id
        return c

    # -- views -----------------------------------------------------------------------------
    def topology(self) -> Optional[Topology]:
        """The effective topology, with lineage fields filled in (only where they differ from the
        current name, so a never-renamed schema dumps byte-identically to its source)."""
        if self.spec is None:
            return None
        spec = copy.deepcopy(self.spec)
        for e in spec.get("entities") or []:
            tid = self.type_ids.get(e["key"], e["key"])
            if tid != e["key"]:
                e["type_id"] = tid
            else:
                e.pop("type_id", None)
            pids = self.prop_ids.get(("e", tid), {})
            renamed = {p: i for p, i in pids.items() if p != i}
            if renamed:
                e["property_ids"] = renamed
            else:
                e.pop("property_ids", None)
        for r in spec.get("relationships") or []:
            rid = self.rel_ids.get(r["key"], r["key"])
            if rid != r["key"]:
                r["rel_id"] = rid
            else:
                r.pop("rel_id", None)
            pids = self.prop_ids.get(("r", rid), {})
            renamed = {p: i for p, i in pids.items() if p != i}
            if renamed:
                r["property_ids"] = renamed
            else:
                r.pop("property_ids", None)
        return Topology.model_validate(spec)

    def entity(self, key) -> Optional[Dict[str, Any]]:
        return next((e for e in (self.spec or {}).get("entities") or [] if e.get("key") == key),
                    None)

    def relationship(self, key) -> Optional[Dict[str, Any]]:
        return next((r for r in (self.spec or {}).get("relationships") or []
                     if r.get("key") == key), None)

    def entity_lineage(self, key) -> Tuple[str, str]:
        return ("e", self.type_ids.get(key, key))

    def rel_lineage(self, key) -> Tuple[str, str]:
        return ("r", self.rel_ids.get(key, key))


def _assign_lineage_for_spec(state: SchemaState, new_spec: Dict[str, Any]) -> None:
    """After a wholesale `topology_set`: keep the lineage of every name that survives, mint fresh
    lineage for new names, forget the lineage of removed names (their ids stay USED, so a later
    re-add cannot resurrect an old lineage by accident)."""
    type_ids, rel_ids, prop_ids = {}, {}, {}
    for e in new_spec.get("entities") or []:
        k = e["key"]
        tid = state.type_ids.get(k) or state._new_type_id(k)
        type_ids[k] = tid
        lineage = ("e", tid)
        old = state.prop_ids.get(lineage, {})
        pmap = {}
        for p in _entity_prop_names(e):
            pmap[p] = old.get(p) or state._new_prop_id(lineage, p)
        prop_ids[lineage] = pmap
    for r in new_spec.get("relationships") or []:
        k = r["key"]
        rid = state.rel_ids.get(k) or state._new_rel_id(k)
        rel_ids[k] = rid
        lineage = ("r", rid)
        old = state.prop_ids.get(lineage, {})
        prop_ids[lineage] = {p: old.get(p) or state._new_prop_id(lineage, p)
                             for p in r.get("properties") or []}
    state.type_ids, state.rel_ids, state.prop_ids = type_ids, rel_ids, prop_ids


def _resolution_keys(e: Dict[str, Any]) -> List[str]:
    return list(e.get("resolution_keys", ["name"]) or [])


def _entity_prop_names(e: Dict[str, Any]) -> List[str]:
    names = list(e.get("properties") or [])
    for k in _resolution_keys(e):
        if k not in names:
            names.append(k)
    return names


def _valid(spec) -> Optional[str]:
    try:
        t = Topology.model_validate(spec)
    except Exception as exc:          # pydantic ValidationError
        return str(exc)
    issues = validate_topology(t)
    return "; ".join(issues) if issues else None


def _rename_in_list(lst, old, new):
    return [new if x == old else x for x in (lst or [])]


def _rename_key_in_dict(d, old, new):
    if not d or old not in d:
        return d
    return {(new if k == old else k): v for k, v in d.items()}


def _rewrite_queries_type(spec, old, new):
    for q in spec.get("queries") or []:
        for step in q.get("match") or []:
            if isinstance(step, dict) and step.get("type") == old:
                step["type"] = new


def _rewrite_queries_rel(spec, old, new):
    for q in spec.get("queries") or []:
        for step in q.get("match") or []:
            if not isinstance(step, dict) or "rel" not in step:
                continue
            rel = step["rel"]
            if rel == old:
                step["rel"] = new
            elif isinstance(rel, list):
                step["rel"] = _rename_in_list(rel, old, new)


def queries_referencing_property(spec, type_key, prop) -> List[str]:
    """Declarative query ids whose text names `prop` on a node bound to `type_key` (or a rel of
    that key). Conservative (a substring check on `var.prop` and `where` keys): a false positive
    refuses a rename the author can re-run after fixing the query; a false negative would install
    a topology that no longer validates."""
    hits = []
    for q in spec.get("queries") or []:
        vars_of_type = set()
        for step in q.get("match") or []:
            if isinstance(step, dict):
                if step.get("type") == type_key and step.get("node"):
                    vars_of_type.add(step["node"])
                rel = step.get("rel")
                rels = rel if isinstance(rel, list) else [rel]
                if type_key in rels and step.get("as"):
                    vars_of_type.add(step["as"])
                where = step.get("where")
                if (step.get("type") == type_key or type_key in rels) and isinstance(where, dict) \
                        and prop in where:
                    hits.append(q.get("id"))
        blob = json.dumps({k: q.get(k) for k in ("return", "order_by")})
        if any(f"{v}.{prop}" in blob for v in vars_of_type):
            hits.append(q.get("id"))
    return sorted({h for h in hits if h})


# Each op: (state, payload) -> Optional[str] error. Mutates state.spec + lineage on success.
def _op_topology_set(st: SchemaState, p) -> Optional[str]:
    spec = p.get("spec")
    if not isinstance(spec, dict):
        return "topology_set payload.spec must be an object"
    spec = copy.deepcopy(spec)
    for e in spec.get("entities") or []:      # lineage in a supplied spec is never trusted
        for f in _LINEAGE_FIELDS_E:
            e.pop(f, None)
    for r in spec.get("relationships") or []:
        for f in _LINEAGE_FIELDS_R:
            r.pop(f, None)
    err = _valid(spec)
    if err:
        return err
    _assign_lineage_for_spec(st, spec)
    st.spec = spec
    return None


def _op_type_added(st, p):
    d = copy.deepcopy(p.get("def") or {})
    key = d.get("key")
    if not key or st.entity(key):
        return f"type {key!r} already exists or has no key"
    d.setdefault("label", pascal_label(key))
    spec = copy.deepcopy(st.spec)
    spec.setdefault("entities", []).append(d)
    err = _valid(spec)
    if err:
        return err
    tid = st._new_type_id(key)
    st.type_ids[key] = tid
    st.prop_ids[("e", tid)] = {n: st._new_prop_id(("e", tid), n) for n in _entity_prop_names(d)}
    st.spec = spec
    return None


def _op_property_added(st, p):
    t, prop = p.get("type"), p.get("property")
    target = st.entity(t) if not p.get("on_relationship") else st.relationship(t)
    if target is None or not prop:
        return f"no such {'relationship' if p.get('on_relationship') else 'type'} {t!r}"
    if prop in (target.get("properties") or []):
        return f"{t}.{prop} already exists"
    spec = copy.deepcopy(st.spec)
    tgt = next(x for x in spec["relationships" if p.get("on_relationship") else "entities"]
               if x["key"] == t)
    tgt.setdefault("properties", []).append(prop)
    if p.get("property_type") and p["property_type"] != "STRING":
        tgt.setdefault("property_types", {})[prop] = p["property_type"]
    err = _valid(spec)
    if err:
        return err
    lineage = st.rel_lineage(t) if p.get("on_relationship") else st.entity_lineage(t)
    st.prop_ids.setdefault(lineage, {})[prop] = st._new_prop_id(lineage, prop)
    st.spec = spec
    return None


def _op_relationship_added(st, p):
    d = copy.deepcopy(p.get("def") or {})
    key = d.get("key")
    if not key or st.relationship(key):
        return f"relationship {key!r} already exists or has no key"
    d.setdefault("rel_type", key.upper())
    spec = copy.deepcopy(st.spec)
    spec.setdefault("relationships", []).append(d)
    err = _valid(spec)
    if err:
        return err
    rid = st._new_rel_id(key)
    st.rel_ids[key] = rid
    st.prop_ids[("r", rid)] = {n: st._new_prop_id(("r", rid), n)
                               for n in d.get("properties") or []}
    st.spec = spec
    return None


def _op_type_renamed(st, p):
    old, new = p.get("from"), p.get("to")
    if not st.entity(old):
        return f"no such type {old!r}"
    if not isinstance(new, str) or not _KEY_RE.match(new) or st.entity(new):
        return f"cannot rename {old!r} to {new!r} (invalid or taken)"
    spec = copy.deepcopy(st.spec)
    for e in spec["entities"]:
        if e["key"] == old:
            e["key"] = new
            e["label"] = p.get("label") or pascal_label(new)
        for ref in e.get("references") or []:
            if ref.get("to") == old:
                ref["to"] = new
    for r in spec.get("relationships") or []:
        if r.get("from") == old:
            r["from"] = new
        if r.get("to") == old:
            r["to"] = new
    pr = spec.get("pruning") or {}
    if isinstance(pr.get("entities"), dict):
        pr["entities"] = _rename_key_in_dict(pr["entities"], old, new)
    _rewrite_queries_type(spec, old, new)
    err = _valid(spec)
    if err:
        return err
    st.type_ids[new] = st.type_ids.pop(old, old)
    st.spec = spec
    return None


def _op_type_retired(st, p, flag=True):
    t = p.get("type")
    if not st.entity(t):
        return f"no such type {t!r}"
    spec = copy.deepcopy(st.spec)
    for e in spec["entities"]:
        if e["key"] == t:
            if flag:
                e["retired"] = True
            else:
                e.pop("retired", None)
    st.spec = spec
    return None


def _op_type_restored(st, p):
    return _op_type_retired(st, p, flag=False)


def _op_type_described(st, p):
    desc = p.get("description")
    if not isinstance(desc, str):
        return "description must be a string"
    spec = copy.deepcopy(st.spec)
    if p.get("type"):
        tgt = next((e for e in spec.get("entities") or [] if e["key"] == p["type"]), None)
    else:
        tgt = next((r for r in spec.get("relationships") or [] if r["key"] == p.get("rel")), None)
    if tgt is None:
        return f"no such type/relationship {p.get('type') or p.get('rel')!r}"
    if desc.strip():
        tgt["description"] = desc
    else:
        tgt.pop("description", None)
    st.spec = spec
    return None


def _op_property_renamed(st, p):
    t, old, new = p.get("type"), p.get("from"), p.get("to")
    on_rel = bool(p.get("on_relationship"))
    target = st.relationship(t) if on_rel else st.entity(t)
    if target is None:
        return f"no such {'relationship' if on_rel else 'type'} {t!r}"
    props = target.get("properties") or []
    if old not in props:
        return f"{t}.{old} is not a declared property"
    if not isinstance(new, str) or not _KEY_RE.match(new) or new in props:
        return f"cannot rename {t}.{old} to {new!r} (invalid or taken)"
    if not on_rel and old in _resolution_keys(target):
        return f"{t}.{old} is a resolution key — identity cannot be renamed"
    spec = copy.deepcopy(st.spec)
    coll = spec["relationships"] if on_rel else spec["entities"]
    tgt = next(x for x in coll if x["key"] == t)
    tgt["properties"] = _rename_in_list(tgt.get("properties"), old, new)
    for f in ("property_types", "enums", "coercions"):
        if tgt.get(f):
            tgt[f] = _rename_key_in_dict(tgt[f], old, new)
    if not on_rel:
        for f in ("single_valued", "expected", "indexes"):
            if tgt.get(f):
                tgt[f] = _rename_in_list(tgt[f], old, new)
        if tgt.get("synonyms"):
            tgt["synonyms"] = _rename_key_in_dict(tgt["synonyms"], old, new)
        if tgt.get("property_descriptions"):
            tgt["property_descriptions"] = _rename_key_in_dict(tgt["property_descriptions"], old, new)
        if tgt.get("display_property") == old:
            tgt["display_property"] = new
    if queries_referencing_property(spec, t, old):
        return f"named queries reference {t}.{old}"
    err = _valid(spec)
    if err:
        return err
    lineage = st.rel_lineage(t) if on_rel else st.entity_lineage(t)
    pmap = st.prop_ids.setdefault(lineage, {})
    pmap[new] = pmap.pop(old, old)
    st.spec = spec
    return None


def _op_property_retyped(st, p):
    t, prop, to_type = p.get("type"), p.get("property"), p.get("to_type")
    rule = p.get("coercion") or "strict"
    tgt0 = st.entity(t)
    if tgt0 is None or prop not in (tgt0.get("properties") or []):
        return f"{t}.{prop} is not a declared property"
    if to_type not in _COL_TYPES:
        return f"to_type must be one of {_COL_TYPES}"
    if rule not in COERCION_RULES:
        return f"coercion must be one of {sorted(COERCION_RULES)}"
    spec = copy.deepcopy(st.spec)
    tgt = next(x for x in spec["entities"] if x["key"] == t)
    pt = dict(tgt.get("property_types") or {})
    if to_type == "STRING":
        pt.pop(prop, None)
    else:
        pt[prop] = to_type
    if pt:
        tgt["property_types"] = pt
    else:
        tgt.pop("property_types", None)
    co = dict(tgt.get("coercions") or {})
    # `restore_coercion` is how an undo puts a property back EXACTLY as it was (including "no rule
    # at all"): an undo payload carries the previous rule, which may be None.
    if "restore_coercion" in p:
        if p["restore_coercion"]:
            co[prop] = p["restore_coercion"]
        else:
            co.pop(prop, None)
    else:
        co[prop] = rule
    if co:
        tgt["coercions"] = co
    else:
        tgt.pop("coercions", None)
    err = _valid(spec)
    if err:
        return err
    st.spec = spec
    return None


def _op_relationship_renamed(st, p):
    old, new = p.get("from"), p.get("to")
    if not st.relationship(old):
        return f"no such relationship {old!r}"
    if not isinstance(new, str) or not _KEY_RE.match(new) or st.relationship(new):
        return f"cannot rename relationship {old!r} to {new!r} (invalid or taken)"
    spec = copy.deepcopy(st.spec)
    for r in spec["relationships"]:
        if r["key"] == old:
            r["key"] = new
            r["rel_type"] = p.get("rel_type") or new.upper()
    for e in spec.get("entities") or []:
        for ref in e.get("references") or []:
            if ref.get("rel") == old:
                ref["rel"] = new
        if e.get("expected_relationships"):
            e["expected_relationships"] = _rename_in_list(e["expected_relationships"], old, new)
    _rewrite_queries_rel(spec, old, new)
    err = _valid(spec)
    if err:
        return err
    st.rel_ids[new] = st.rel_ids.pop(old, old)
    st.spec = spec
    return None


def _op_relationship_retargeted(st, p):
    key = p.get("key")
    if not st.relationship(key):
        return f"no such relationship {key!r}"
    ft, tt = p.get("from_type"), p.get("to_type")
    if not ft and not tt:
        return "retarget needs from_type and/or to_type"
    for t in (ft, tt):
        if t and not st.entity(t):
            return f"no such type {t!r}"
    spec = copy.deepcopy(st.spec)
    r = next(x for x in spec["relationships"] if x["key"] == key)
    if ft:
        r["from"] = ft
    if tt:
        r["to"] = tt
    err = _valid(spec)
    if err:
        return err
    st.spec = spec
    return None


_OPS = {
    "topology_set": _op_topology_set,
    "type_added": _op_type_added,
    "type_renamed": _op_type_renamed,
    "type_retired": _op_type_retired,
    "type_restored": _op_type_restored,
    "type_described": _op_type_described,
    "property_added": _op_property_added,
    "property_renamed": _op_property_renamed,
    "property_retyped": _op_property_retyped,
    "relationship_added": _op_relationship_added,
    "relationship_renamed": _op_relationship_renamed,
    "relationship_retargeted": _op_relationship_retargeted,
}


def apply_event(state: SchemaState, kind: str, payload: Dict[str, Any], event_id: int = 0,
                ts=None) -> Optional[str]:
    """Fold ONE schema event into `state`. Returns None when it applied, else the reason it was
    skipped. TOTAL: never raises for a malformed/inapplicable event (replay must never fail on the
    source of truth); a skip is recorded in `state.history` for the audit surface."""
    payload = payload if isinstance(payload, dict) else {}
    if state.spec is None and kind != "topology_set":
        err = "no topology_set precedes this change"
    else:
        try:
            err = _OPS[kind](state, payload)
        except Exception as exc:      # defensive: a total fold, whatever the payload holds
            err = f"{type(exc).__name__}: {exc}"
    state.history.append({
        "change_id": event_id, "kind": kind, "at": payload.get("at") or (str(ts) if ts else None),
        "actor": payload.get("actor"), "reason": payload.get("reason"),
        "undoes": payload.get("undoes"), "applied": err is None, "skipped_reason": err,
        "summary": describe_change(kind, payload)})
    state.last_event_id = max(state.last_event_id, int(event_id or 0))
    return err


def describe_change(kind: str, p: Dict[str, Any]) -> str:
    p = p or {}
    if kind == "topology_set":
        n = len((p.get("spec") or {}).get("entities") or [])
        return f"topology set ({n} types)"
    if kind == "type_added":
        return f"added type {((p.get('def') or {}).get('key'))!r}"
    if kind == "property_added":
        return f"added property {p.get('type')}.{p.get('property')}"
    if kind == "relationship_added":
        return f"added relationship {((p.get('def') or {}).get('key'))!r}"
    if kind in ("type_renamed", "relationship_renamed"):
        return f"renamed {'type' if kind == 'type_renamed' else 'relationship'} " \
               f"{p.get('from')!r} -> {p.get('to')!r}"
    if kind == "property_renamed":
        return f"renamed property {p.get('type')}.{p.get('from')} -> {p.get('to')}"
    if kind == "type_retired":
        return f"retired type {p.get('type')!r}"
    if kind == "type_restored":
        return f"restored type {p.get('type')!r}"
    if kind == "type_described":
        return f"described {p.get('type') or p.get('rel')!r}"
    if kind == "property_retyped":
        return f"retyped {p.get('type')}.{p.get('property')} -> {p.get('to_type')} " \
               f"({p.get('coercion') or 'strict'})"
    if kind == "relationship_retargeted":
        return f"retargeted {p.get('key')!r} -> {p.get('from_type') or '·'}->{p.get('to_type') or '·'}"
    return kind


def fold(schema_events: Iterable[Dict[str, Any]]) -> SchemaState:
    """Fold `[{event_id, kind, payload, ts?}, ...]` (event_id order) into a SchemaState."""
    st = SchemaState()
    for ev in schema_events:
        apply_event(st, ev["kind"], ev.get("payload") or {}, ev.get("event_id") or 0, ev.get("ts"))
    return st


def read_schema_events(store) -> List[Dict[str, Any]]:
    """The schema events of a store's log, payload decoded, in event_id order. Uses the store's own
    `query` helper, so it works on both backends."""
    marks = ",".join(["%s"] * len(SCHEMA_KINDS))
    rows = store.query(
        f"SELECT event_id, ts, kind, payload FROM event_log WHERE kind IN ({marks}) "
        "ORDER BY event_id", tuple(SCHEMA_KINDS))
    for r in rows:
        if isinstance(r.get("payload"), (str, bytes, bytearray)):
            try:
                r["payload"] = json.loads(r["payload"])
            except ValueError:
                r["payload"] = {}
    return rows


def state_of(store) -> SchemaState:
    return fold(read_schema_events(store))


# ── replay translation ──────────────────────────────────────────────────────────────────────

class ReplayPlan:
    """Translate a data event's type / relationship / property NAMES — as written at its log
    position — to the names they carry at the END of the log. See the module docstring.

    Built once per replay from the schema events alone (cheap: a handful of events), then
    `translate(ev)` per data event. `trivial` short-circuits the whole thing for a log that has
    never renamed anything, which is every memory until someone does."""

    def __init__(self, schema_events: List[Dict[str, Any]]):
        st = SchemaState()
        self._bounds: List[int] = []          # schema event ids, ascending
        self._segments: List[tuple] = []      # maps in force AFTER each schema event
        applied_rename = False
        for ev in schema_events:
            err = apply_event(st, ev["kind"], ev.get("payload") or {}, ev.get("event_id") or 0)
            if err is None and ev["kind"] in RENAME_KINDS:
                applied_rename = True
            self._bounds.append(int(ev.get("event_id") or 0))
            self._segments.append((dict(st.type_ids), dict(st.rel_ids),
                                   {k: dict(v) for k, v in st.prop_ids.items()}))
        self.state = st
        self.trivial = not applied_rename
        # final: lineage id -> current name
        self._final_type = {tid: name for name, tid in st.type_ids.items()}
        self._final_rel = {rid: name for name, rid in st.rel_ids.items()}
        self._final_prop = {lin: {pid: name for name, pid in m.items()}
                            for lin, m in st.prop_ids.items()}

    def _segment(self, event_id):
        # Maps in force for an event: those after the LAST schema event before it. Before the
        # first schema event, names are their own lineage ids (identity).
        i = bisect_left(self._bounds, int(event_id or 0)) - 1
        return self._segments[i] if i >= 0 else ({}, {}, {})

    def type_name(self, name, seg):
        if not name:
            return name
        tid = seg[0].get(name, name)
        return self._final_type.get(tid, name)

    def rel_name(self, key, seg):
        if not key:
            return key
        rid = seg[1].get(key, key)
        return self._final_rel.get(rid, key)

    def _props(self, props, lineage, seg):
        if not isinstance(props, dict) or not props:
            return props
        pmap = seg[2].get(lineage, {})
        final = self._final_prop.get(lineage, {})
        out, changed = {}, False
        for k, v in props.items():
            nk = final.get(pmap.get(k, k), k)
            if nk != k:
                changed = True
                if nk in props and nk not in out:
                    # both the old and the new name present: never let a rename destroy a value
                    out.setdefault(k, v)
                    continue
            out[nk] = v
        return out if changed else props

    def _entity_props(self, etype, props, seg):
        return self._props(props, ("e", seg[0].get(etype, etype)), seg)

    def _rel_props(self, rel_key, props, seg):
        return self._props(props, ("r", seg[1].get(rel_key, rel_key)), seg)

    def translate_change(self, change, seg):
        if not isinstance(change, dict):
            return change
        c = dict(change)
        kind = c.get("kind")
        if kind == "entity" or kind in ("merge", "alias", "extend"):
            et = c.get("entity_type")
            if kind == "entity" and "properties" in c:
                c["properties"] = self._entity_props(et, c.get("properties"), seg)
            if kind == "extend" and c.get("property"):
                pm = self._entity_props(et, {c["property"]: None}, seg)
                c["property"] = next(iter(pm))
            c["entity_type"] = self.type_name(et, seg)
        elif kind == "relationship":
            rk = c.get("rel_key")
            if "properties" in c:
                c["properties"] = self._rel_props(rk, c.get("properties"), seg)
            c["rel_key"] = self.rel_name(rk, seg)
            c["from_type"] = self.type_name(c.get("from_type"), seg)
            c["to_type"] = self.type_name(c.get("to_type"), seg)
        return c if c != change else change

    def translate(self, ev: Dict[str, Any]) -> Dict[str, Any]:
        """A copy of `ev` (payload already DECODED) with every historical name mapped to its
        current name. Returns `ev` itself when nothing changes."""
        if self.trivial:
            return ev
        kind = ev.get("kind")
        seg = self._segment(ev.get("event_id"))
        p = ev.get("payload")
        if not isinstance(p, dict):
            return ev
        out = None
        if kind == "entity":
            et = ev.get("entity_type")
            props = self._entity_props(et, p.get("properties"), seg)
            net = self.type_name(et, seg)
            if net != et or props is not p.get("properties"):
                out = {**ev, "entity_type": net,
                       "payload": {**p, "properties": props} if props is not p.get("properties")
                       else p}
        elif kind == "relationship":
            rk = p.get("rel_key")
            np_ = {**p, "rel_key": self.rel_name(rk, seg),
                   "from_type": self.type_name(p.get("from_type"), seg),
                   "to_type": self.type_name(p.get("to_type"), seg)}
            if "properties" in p:
                np_["properties"] = self._rel_props(rk, p.get("properties"), seg)
            if np_ != p:
                out = {**ev, "payload": np_}
        elif kind == "document":
            links = p.get("links") or []
            nl = [({**l, "entity_type": self.type_name(l.get("entity_type"), seg)}
                   if isinstance(l, dict) and l.get("entity_type") else l) for l in links]
            if nl != links:
                out = {**ev, "payload": {**p, "links": nl}}
        elif kind in ("alias", "merge"):
            net = self.type_name(p.get("entity_type"), seg)
            if net != p.get("entity_type"):
                out = {**ev, "payload": {**p, "entity_type": net}}
        elif kind == "proposal_created":
            nc = self.translate_change(p.get("change"), seg)
            if nc is not p.get("change"):
                out = {**ev, "payload": {**p, "change": nc}}
        elif kind == "proposal_resolved":
            if p.get("applied_change"):
                nc = self.translate_change(p.get("applied_change"), seg)
                if nc is not p.get("applied_change"):
                    out = {**ev, "payload": {**p, "applied_change": nc}}
        elif kind in ("demotion", "promotion", "verification", "retraction"):
            tgt = p.get("target")
            if isinstance(tgt, dict):
                nt = dict(tgt)
                for f in ("entity_type", "from_type", "to_type"):
                    if nt.get(f):
                        nt[f] = self.type_name(nt[f], seg)
                if nt.get("rel_key"):
                    nt["rel_key"] = self.rel_name(nt["rel_key"], seg)
                if nt != tgt:
                    out = {**ev, "payload": {**p, "target": nt}}
            elif kind == "retraction" and p.get("entity_type"):
                out = {**ev, "payload": {**p, "entity_type": self.type_name(p["entity_type"], seg)}}
        return out if out is not None else ev

    def historical_names(self, current_type: str) -> set:
        """Every name `current_type`'s lineage has carried — for log scans that filter by type."""
        tid = self.state.type_ids.get(current_type, current_type)
        names = {current_type}
        for seg in self._segments:
            names |= {n for n, t in seg[0].items() if t == tid}
        return names


def plan_for(store) -> ReplayPlan:
    return ReplayPlan(read_schema_events(store))


# ── lineage identity for proposal content addressing ────────────────────────────────────────

def identity_change(change: Dict[str, Any], topology: Optional[Topology]) -> Dict[str, Any]:
    """`change` with type / relationship / property NAMES replaced by their lineage ids, which is
    what a proposal id is content-addressed over. After `technology -> system`, a re-extraction
    proposing a `system` entity maps to lineage `technology` and COLLIDES with the original
    proposal instead of duplicating it. For a never-renamed topology this is the identity, so
    every existing proposal id is unchanged."""
    if topology is None or not isinstance(change, dict):
        return change
    tids = {e.key: e.lineage_id() for e in topology.entities}
    rids = {r.key: r.lineage_id() for r in topology.relationships}
    eprops = {e.key: dict(e.property_ids) for e in topology.entities if e.property_ids}
    rprops = {r.key: dict(r.property_ids) for r in topology.relationships if r.property_ids}
    if not (any(k != v for k, v in tids.items()) or any(k != v for k, v in rids.items())
            or eprops or rprops):
        return change
    c = dict(change)
    kind = c.get("kind")
    if kind in ("entity", "merge", "alias", "extend"):
        et = c.get("entity_type")
        if kind == "entity" and isinstance(c.get("properties"), dict):
            pm = eprops.get(et, {})
            c["properties"] = {pm.get(k, k): v for k, v in c["properties"].items()}
        if kind == "extend" and c.get("property"):
            c["property"] = eprops.get(et, {}).get(c["property"], c["property"])
        c["entity_type"] = tids.get(et, et)
    elif kind == "relationship":
        rk = c.get("rel_key")
        if isinstance(c.get("properties"), dict):
            pm = rprops.get(rk, {})
            c["properties"] = {pm.get(k, k): v for k, v in c["properties"].items()}
        c["rel_key"] = rids.get(rk, rk)
        c["from_type"] = tids.get(c.get("from_type"), c.get("from_type"))
        c["to_type"] = tids.get(c.get("to_type"), c.get("to_type"))
    elif kind == "schema_change":
        return change
    return c


# ── property coercion (property_retyped) ────────────────────────────────────────────────────

_LENIENT_STRIP = re.compile(r"[,\s$€£%_]")
_TRUE = {"true", "yes", "y", "1", "on"}
_FALSE = {"false", "no", "n", "0", "off"}


def coerce_value(value, to_type: str, rule: str = "strict"):
    """`(True, coerced)` or `(False, None)`. Deterministic and pure — it runs at materialization
    on both replay and incremental paths, which must agree byte for byte.

    strict : only values that ARE the type, or strings that parse exactly ("12", "1.5", "true").
    lenient: additionally strips thousands separators, currency and percent signs, underscores and
             inner whitespace ("$1,200" -> 1200.0), and accepts yes/no/on/off for BOOL.
    A value that fails is not guessed at — the caller quarantines it."""
    if value is None:
        return True, None
    if to_type == "STRING":
        if isinstance(value, (str, int, float, bool)):
            return True, value if isinstance(value, str) else json.dumps(value)
        return False, None
    if isinstance(value, bool):
        if to_type == "BOOL":
            return True, value
        return False, None
    if to_type == "BOOL":
        if isinstance(value, (int, float)) and value in (0, 1):
            return True, bool(value)
        if isinstance(value, str):
            v = value.strip().lower()
            if v in ("true", "false") or (rule == "lenient" and v in _TRUE | _FALSE):
                return True, v in _TRUE
        return False, None
    if isinstance(value, (int, float)):
        num = value
    elif isinstance(value, str):
        s = value.strip()
        if rule == "lenient":
            s = _LENIENT_STRIP.sub("", s)
        try:
            num = int(s) if re.fullmatch(r"[+-]?\d+", s) else float(s)
        except ValueError:
            return False, None
        if num != num or num in (float("inf"), float("-inf")):
            return False, None
    else:
        return False, None
    if to_type == "DOUBLE":
        return True, float(num)
    if to_type == "INT64":
        if isinstance(num, float):
            if not num.is_integer():
                return False, None
            num = int(num)
        return True, int(num)
    return False, None


# ── topology.yaml as a CACHE of the fold ────────────────────────────────────────────────────

def read_cache_header(path: str) -> Optional[str]:
    try:
        with open(path) as f:
            first = f.readline()
    except OSError:
        return None
    m = CACHE_HEADER_RE.match(first)
    return m.group(1) if m else None


def _read_cache(path: str, tries: int = 5) -> Optional[tuple]:
    """(header, topology) of ONE version of the file, or None when it cannot be read. The file is
    replaced whole, so a header that is the same before and after the load belongs to the content."""
    from .topology import load_topology
    for _ in range(tries):
        try:
            st, header = os.stat(path), read_cache_header(path)
            t = load_topology(path)
            again = os.stat(path)
        except Exception:  # noqa: BLE001 - missing or half-edited by hand: the caller has its own copy
            return None
        if (st.st_ino, st.st_mtime_ns, st.st_size) == (again.st_ino, again.st_mtime_ns, again.st_size):
            return header, t
    return None


def _header_line(topology: Topology) -> str:
    return (f"# canongraph: topology cache — the event log is the source of truth; edits here "
            f"are adopted as a topology_set on next open (sha={spec_hash(topology)})\n")


def write_topology_cache(path: str, topology: Topology) -> None:
    """Atomically write `topology` to `path` as the yaml cache (header + spec)."""
    import yaml
    body = yaml.safe_dump(spec_of(topology), sort_keys=False, allow_unicode=True)
    _atomic_write(path, _header_line(topology) + body)


def stamp_cache_header(path: str, topology: Topology) -> None:
    """Mark an installed topology file (e.g. a user's spec, installed by `extend`) as the current
    cache WITHOUT reformatting it — its comments and field order are the author's."""
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        return
    lines = text.splitlines(keepends=True)
    if lines and CACHE_HEADER_RE.match(lines[0]):
        lines = lines[1:]
    _atomic_write(path, _header_line(topology) + "".join(lines))


def _atomic_write(path: str, text: str) -> None:
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def topology_set_event(topology: Topology, actor: str, reason: str) -> Dict[str, Any]:
    """A `topology_set` event dict. A SYSTEM actor (bootstrap / adoption) is recorded in the
    payload only — not as event provenance, which names who asserted a fact."""
    from .topology import schema_fingerprint
    ev = {"kind": "topology_set",
          "payload": {"spec": spec_of(topology), "fingerprint": schema_fingerprint(topology),
                      "spec_hash": spec_hash(topology), "actor": actor, "at": _now(),
                      "reason": reason}}
    if not str(actor).startswith("system:"):
        ev["actor"] = actor
    return ev


def _advance_watermarks_if_current(log, head_before: int) -> None:
    """After appending a schema event that changes NOTHING that projects (the bootstrap baseline:
    the schema the projection was already built under), keep a projection that was current
    current — otherwise every pre-Phase-4 memory would read as "projection behind" on first open
    for an event with nothing to project."""
    try:
        rows = log.query("SELECT COALESCE(last_projected_event_id, 0) AS p, "
                         "COALESCE(last_materialized_event_id, 0) AS m FROM projection_state "
                         "WHERE id = 1")
        if not rows or rows[0]["p"] != head_before or rows[0]["m"] != head_before:
            return
        head = log.head_event_id()
        log.query("UPDATE projection_state SET last_projected_event_id = %s, "
                  "last_materialized_event_id = %s WHERE id = 1", (head, head))
    except Exception:
        pass


def sync_on_open(log, topology: Topology, topology_path: Optional[str] = None,
                 writable: Optional[bool] = None) -> Topology:
    """Reconcile a memory's log-held schema with its topology.yaml at open. Returns the EFFECTIVE
    topology the store must be bound to.

      * log has NO schema events (a memory created before Phase 4, or brand new): append a
        `topology_set` from the yaml — this is the one-time migration of the schema INTO the log.
      * yaml means the same as the fold: nothing to do.
      * yaml is our own cache (its header hash matches its content, or — headerless — it equals
        an EARLIER state of this log's schema) but the fold moved on (another process, a
        team-sync import): rewrite the cache from the fold; the log wins. Known boundary: a hand
        edit that reproduces an earlier state exactly is read as a stale cache — undo a change
        with `schema(op='undo')`, not by editing the file.
      * yaml was edited by hand (no header, or a header that no longer matches its content), or
        the caller passed no path to compare against: ADOPT it — append a `topology_set` so the
        edit is recorded in the log instead of being silently discarded — then stamp the header.

    `writable=False` (CG_READ_ONLY) never appends and never rewrites: the fold wins if present,
    else the yaml is used as-is. Never raises for a sync failure: a memory must still open."""
    if writable is None:
        writable = os.getenv("CG_READ_ONLY") != "1"
    try:
        events = read_schema_events(log)
    except Exception:
        return topology
    if not events:
        if writable:
            try:
                head_before = log.head_event_id()
                log.append_events([topology_set_event(
                    topology, BOOTSTRAP_ACTOR, "first open: schema moved into the event log")])
                _advance_watermarks_if_current(log, head_before)
            except Exception:
                pass
        return topology
    st = fold(events)
    eff = st.topology()
    if eff is None:
        return topology
    if spec_hash(topology) == spec_hash(eff):
        return eff          # in sync; the file is never touched just for being opened
    if not writable:
        return eff
    if topology_path:
        # The caller read the file a moment ago, and a schema change may have landed since: the old
        # content beside the NEW header looked like a hand edit and was adopted, which silently
        # reverted the change. So the file is read again, header and content as one, and then the log.
        fresh = _read_cache(topology_path)
        if fresh is not None:
            topology = fresh[1]
            events = read_schema_events(log)
            eff = fold(events).topology() or eff
            if spec_hash(topology) == spec_hash(eff):
                return eff
        header = fresh[0] if fresh is not None else read_cache_header(topology_path)
    else:
        header = None
    yaml_hash = spec_hash(topology)
    if header is None and yaml_hash in _historical_hashes(events):
        # A headerless file that equals an EARLIER state of this log's schema: it is a cache
        # written before the log moved on (a team-sync import of a peer's schema change, say),
        # not a hand edit — adopting it would silently revert the newer change.
        header = yaml_hash
    if topology_path and header == yaml_hash:
        # our own cache, and the log moved on (another process, a team-sync import): log wins
        try:
            write_topology_cache(topology_path, eff)
        except OSError:
            pass
        return eff
    # A hand edit of the file (or a caller handing us a topology with no file to compare against,
    # which is what every pre-Phase-4 caller did and meant): ADOPT it into the log, so the change
    # is recorded rather than silently discarded — and the next open sees them agree.
    try:
        with log.exclusive():
            now = read_schema_events(log)
            if [e.get("event_id") for e in now] != [e.get("event_id") for e in events]:
                # a schema change landed while this open was deciding: it wins, and an edit that is
                # still in the file is looked at again by the next open
                return fold(now).topology() or eff
            log.append_events([topology_set_event(topology, ADOPT_ACTOR,
                                                  "adopted a topology edit made outside the log")])
        new_eff = fold(read_schema_events(log)).topology() or topology
        if topology_path and spec_of(new_eff) != spec_of(topology):
            write_topology_cache(topology_path, new_eff)     # lineage fields to carry
        return new_eff
    except Exception:
        return eff


def _historical_hashes(events) -> set:
    st, out = SchemaState(), set()
    for ev in events:
        if apply_event(st, ev["kind"], ev.get("payload") or {}, ev.get("event_id") or 0) is None \
                and st.spec is not None:
            try:
                out.add(spec_hash(st.topology()))
            except Exception:
                continue
    return out


def validate_schema_payload(kind: str, payload: Dict[str, Any]) -> None:
    """STRUCTURAL validation at append (the kind registry calls this). Semantic checks — does the
    type exist, is the new name free — belong to the verbs (schema_ops), which run them against
    the fold under the write lock; the fold itself is total, so a semantically inapplicable event
    that slips in (a hand append, a team-sync segment) is recorded as skipped, never fatal."""
    if not isinstance(payload, dict):
        raise ValueError(f"{kind} payload must be an object")
    need = {
        "topology_set": ("spec",),
        "type_added": ("def",),
        "type_renamed": ("from", "to"),
        "type_retired": ("type",),
        "type_restored": ("type",),
        "property_added": ("type", "property"),
        "property_renamed": ("type", "from", "to"),
        "property_retyped": ("type", "property", "to_type"),
        "relationship_added": ("def",),
        "relationship_renamed": ("from", "to"),
        "relationship_retargeted": ("key",),
    }.get(kind, ())
    for f in need:
        if not payload.get(f):
            raise ValueError(f"{kind} event requires payload.{f}")
    if kind == "type_described":
        if not (payload.get("type") or payload.get("rel")):
            raise ValueError("type_described event requires payload.type or payload.rel")
        if not isinstance(payload.get("description"), str):
            raise ValueError("type_described payload.description must be a string")
    if kind == "topology_set":
        err = _valid(_semantic(payload["spec"]) if isinstance(payload["spec"], dict) else None)
        if err:
            raise ValueError(f"topology_set spec is not a valid topology: {err}")
    for f in ("to",):
        if kind in RENAME_KINDS and not _KEY_RE.match(str(payload.get(f) or "")):
            raise ValueError(f"{kind} payload.{f} must be snake_case")
    if kind == "property_retyped":
        if payload["to_type"] not in _COL_TYPES:
            raise ValueError(f"property_retyped to_type must be one of {_COL_TYPES}")
        if payload.get("coercion") and payload["coercion"] not in COERCION_RULES:
            raise ValueError(f"property_retyped coercion must be one of {sorted(COERCION_RULES)}")
    if kind in ("type_added", "relationship_added"):
        d = payload["def"]
        if not isinstance(d, dict) or not _KEY_RE.match(str(d.get("key") or "")):
            raise ValueError(f"{kind} payload.def.key must be snake_case")
