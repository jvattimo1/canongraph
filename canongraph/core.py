"""cg80 — the ONE fixed universal core, and moving an older memory onto it quietly.

WHY. A person should never think about a schema. Every memory starts from the same core
(topologies/universal.yaml): person, organization, document, figure (`metric`), date / event,
contract, risk / issue, decision, call (a source, like a document), project — and only GROWS from
there, automatically (packs, the product type, auto-schema; all undoable events, never a question).
Tagging less is part of the core: generic kinds (topic, task, place, document, dataset) are QUIET
types (`extract: false`): kept, writable and shown, never tagged from prose.

WHAT `ensure_core` DOES to a memory built on an EARLIER universal core (vertical `universal`):
ONE `topology_set` schema event (actor `policy:core`, through the job-safe schema apply):

  * a core type the memory lacks (contract, risk) is ADDED with the core's definition;
  * a core QUIET type it has is set `extract: false` — its rows, edges, mentions and history are
    untouched (nothing is retired, no entity id moves, no property is dropped);
  * every other type it has stays exactly as it is: an EXTENSION (a pack's, the product type,
    an auto-schema type, a person's);
  * core relationships whose two ends now exist are added; the core's spine types are added to a
    spine the memory declares.

It never touches another vertical (a personal / code-component memory, a Graph 2.0 diligence
room), never relabels or re-describes an existing type (labels are fingerprinted: a relabel would
force a rebuild for nothing), and runs at most ONCE per memory: after a `policy:core` change is in
the log — even undone — it is a person's to change again (undo it from the schema history; the
types come back exactly). `CG_CORE_MIGRATION=off` turns it off.
"""
from __future__ import annotations

import copy
import functools
import os
from typing import Any, Dict, List, Optional, Tuple

ACTOR = "policy:core"
REASON = "cg80: the fixed universal core — generic kinds quiet, contract and risk added"
CORE_VERTICAL = "universal"
QUIET = ("topic", "task", "place", "document", "dataset")
CORE_TYPES = ("person", "organization", "document", "metric", "event", "contract", "risk",
              "decision", "project")


def enabled() -> bool:
    return (os.getenv("CG_CORE_MIGRATION") or "on").strip().lower() not in (
        "0", "off", "false", "no")


@functools.lru_cache(maxsize=1)
def core_topology():
    import importlib.resources as ir
    from .topology import load_topology
    with ir.as_file(ir.files("canongraph").joinpath("topologies").joinpath("universal.yaml")) as p:
        return load_topology(str(p))


_PERSON_EXCLUDE = ("policy:", "model", "agent-review:", "auto", "system:", "engine",
                   "extractor", "pattern", "table", "resolver", "conductor")


def _by_person(who) -> bool:
    w = str(who or "").casefold()
    return bool(w) and not w.startswith(_PERSON_EXCLUDE)


def relied_on(store, keys) -> Dict[str, str]:
    """{type: why} for the QUIET-candidate types a person designed or relied on in this memory —
    review cg80 I7: such a type stays an extension that KEEPS extracting. Signals: a decision a
    person (not a policy / model / agent reviewer) made on a finding of the type, an alias of the
    type, or an entity of the type written directly (no source document, no pass)."""
    out: Dict[str, str] = {}
    keys = set(keys)
    if not keys:
        return out
    try:
        for st in ("accepted", "rejected"):
            for r in store.proposals(status=st, limit=10 ** 7):
                if not _by_person(r.get("resolved_by")):
                    continue
                ch = r.get("change") or {}
                for t in (ch.get("entity_type"), ch.get("from_type"), ch.get("to_type")):
                    if t in keys:
                        out.setdefault(t, "you decided on findings of this type")
    except Exception:  # noqa: BLE001
        pass
    marks = ",".join("?" * len(keys))
    try:
        for r in store.query(f"SELECT DISTINCT entity_type FROM event_log WHERE kind = 'alias' "
                             f"AND entity_type IN ({marks})", tuple(sorted(keys))):
            out.setdefault(r["entity_type"], "it has aliases you or an agent gave")
        direct = keys - {"dataset", "document"}      # tables / files mint these themselves
        if direct:
            m2 = ",".join("?" * len(direct))
            for r in store.query(
                    f"SELECT DISTINCT entity_type, json_extract(payload, '$._prov.actor') AS who "
                    f"FROM event_log WHERE kind = 'entity' AND source IS NULL AND "
                    f"json_extract(payload, '$._prov.source_doc_id') IS NULL AND "
                    f"entity_type IN ({m2})", tuple(sorted(direct))):
                who = str(r["who"] or "").casefold()
                if _by_person(who) and who not in ("assistant", "agent") and \
                        not who.startswith(("agent:", "assistant:")):
                    out.setdefault(r["entity_type"], "it holds records you wrote")
    except Exception:  # noqa: BLE001
        pass
    return out


def designed(current, keys) -> Dict[str, str]:
    """{type: why} for types whose definition differs from the packaged core's (a person or an
    interview described them) — kept extracting too."""
    from .schema_log import spec_of
    out: Dict[str, str] = {}
    if current is None:
        return out
    core = {e["key"]: e for e in spec_of(core_topology()).get("entities") or []}
    for e in spec_of(current).get("entities") or []:
        k = e["key"]
        c = core.get(k)
        if k not in keys or c is None:
            continue
        def norm(x):
            return " ".join(str(x or "").split())
        if norm(e.get("description")) != norm(c.get("description")) or \
                list(e.get("properties") or []) != list(c.get("properties") or []):
            out[k] = "its description or properties were set for this memory"
    return out


def target_spec(current, keep=()) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, str]]]:
    """(the spec `current` becomes, the changes) — or (None, []) when there is nothing to do or
    `current` is not a universal-core memory. `keep`: quiet-candidate types left extracting (a
    person designed or relied on them). Pure."""
    from .schema_log import spec_of
    if current is None or getattr(current, "vertical", None) != CORE_VERTICAL:
        return None, []
    spec = spec_of(current)
    core = spec_of(core_topology())
    ents = spec.setdefault("entities", [])
    by_key = {e["key"]: e for e in ents}
    changes: List[Dict[str, str]] = []
    for ce in core.get("entities") or []:
        k = ce["key"]
        cur = by_key.get(k)
        if cur is None:
            ne = copy.deepcopy(ce)
            ne.pop("type_id", None)
            ne.pop("property_ids", None)
            ents.append(ne)
            by_key[k] = ne
            changes.append({"type": k, "change": "added"})
        elif ce.get("extract") is False and cur.get("extract", True) and \
                not cur.get("retired") and k not in keep:
            cur["extract"] = False
            changes.append({"type": k, "change": "quiet"})
    have = {e["key"] for e in ents if not e.get("retired")}
    rels = spec.setdefault("relationships", [])
    rkeys = {r["key"] for r in rels}
    for cr in core.get("relationships") or []:
        if cr["key"] in rkeys or cr.get("from") not in have or cr.get("to") not in have:
            continue
        nr = copy.deepcopy(cr)
        nr.pop("rel_id", None)
        nr.pop("property_ids", None)
        rels.append(nr)
        changes.append({"relationship": cr["key"], "change": "added"})
    if spec.get("spine") and core.get("spine"):
        st = spec["spine"].setdefault("types", [])
        for t in core["spine"].get("types") or []:
            if t in have and t not in st:
                st.append(t)
                changes.append({"spine": t, "change": "added"})
    if not changes:
        return None, []
    return spec, changes


def applied_once(store) -> bool:
    """Has `policy:core` ever changed this memory's schema (undone or not)?"""
    import json
    from .schema_log import read_schema_events
    for e in read_schema_events(store):
        p = e.get("payload") or {}
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if p.get("actor") == ACTOR:
            return True
    return False


def ensure_core(S, apply_fn=None) -> Dict[str, Any]:
    """Move the ACTIVE memory onto the core when it needs it (see the module doc). Returns
    `{applied, changes?, change_id?, skipped?}`."""
    if not enabled():
        return {"applied": False, "skipped": "CG_CORE_MIGRATION=off"}
    if os.getenv("CG_READ_ONLY") == "1":
        return {"applied": False, "skipped": "read-only"}
    s = S._store()
    try:
        if applied_once(s):
            return {"applied": False, "skipped": "already moved onto the core once"}
    except Exception:  # noqa: BLE001 - a backend without schema events: nothing to move
        return {"applied": False, "skipped": "no schema log"}
    topo = S._topo()
    keep = {**designed(topo, QUIET), **relied_on(s, QUIET)}
    spec, changes = target_spec(topo, keep=set(keep))
    if spec is None:
        return {"applied": False, "skipped": "nothing to do", "kept": keep}
    quiet = [c["type"] for c in changes if c.get("change") == "quiet"]
    added = [c["type"] for c in changes if c.get("change") == "added" and "type" in c]
    # the reason names what changed: the Activity entry and its one-click restore read it
    reason = REASON + f" (quiet:{','.join(quiet)}; added:{','.join(added)})"
    apply_fn = apply_fn or S._apply_schema_job_safe
    out = apply_fn(S._resolved(), "set_topology", {"spec": spec}, actor=ACTOR, reason=reason)
    if out.get("error"):
        return {"applied": False, "error": out["error"], "code": out.get("code")}
    return {"applied": True, "changes": changes, "kept": keep,
            "change_id": (out.get("change_ids") or [None])[-1]}


def quieted_by(reason: str) -> List[str]:
    import re
    m = re.search(r"quiet:([a-z_,]*)", reason or "")
    return [t for t in (m.group(1).split(",") if m else []) if t]


def restore(r, change_id: int, reason: str, topo, apply_fn, embedder=None) -> Dict[str, Any]:
    """The one-click restore of a `policy:core` change (review cg80 I7): every type it made quiet
    is tagged from documents again (types it added stay — they hold nothing a person lost). It
    is never applied again (`applied_once`)."""
    from .schema_log import spec_of
    h_reason = reason
    want = set(quieted_by(h_reason or "")) or set(QUIET)
    spec = spec_of(topo)
    hit = []
    for e in spec.get("entities") or []:
        if e["key"] in want and e.get("extract") is False and not e.get("retired"):
            e.pop("extract", None)
            hit.append(e["key"])
    if not hit:
        return {"error": "nothing to restore", "code": "no_change"}
    return apply_fn(r, "set_topology", {"spec": spec}, actor="user",
                    reason=f"undo of change {int(change_id)} (core: {', '.join(sorted(hit))} "
                           "tagged from documents again)", embedder=embedder)
