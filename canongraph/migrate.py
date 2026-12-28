"""Topology-diff logic for the `extend` migration protocol.

One responsibility: decide whether a new topology only ADDS to an old one. `extend` is
additive-only — new entity types, relationship types, and properties are safe (they have no
prior events in the immutable log, so a fresh rebuild simply projects existing data under the
grown schema). Any removal, rename, retype, or resolution-key change would orphan or
misinterpret historical data and is refused (destructive schema change is a separate, deliberate
path — out of scope here).
"""
from typing import List

from .topology import Topology


def _effective_type(property_types: dict, prop: str) -> str:
    """The Kùzu column type an existing property resolves to. Absent => STRING (the default),
    so declaring STRING explicitly is NOT a retype, but STRING->DOUBLE (or vice-versa) is."""
    return property_types.get(prop, "STRING")


def additive_diff(old: Topology, new: Topology) -> List[str]:
    """Return a list of NON-additive violations (empty list = `new` only adds to `old`).

    For every entity in `old`, `new` must keep an entity with the SAME ``key`` whose ``label`` and
    ``resolution_keys`` are unchanged, whose ``properties`` are a superset (nothing removed), and
    whose existing ``property_types`` are unchanged. Likewise for relationships: same ``key``,
    unchanged ``rel_type``/``from``/``to``, superset ``properties``, unchanged existing
    ``property_types``. New entities/relationships/properties are allowed and never reported."""
    violations: List[str] = []

    new_entities = {e.key: e for e in new.entities}
    for oe in old.entities:
        ne = new_entities.get(oe.key)
        if ne is None:
            violations.append(f"entity {oe.key!r} removed (removals are not additive)")
            continue
        if ne.label != oe.label:
            violations.append(
                f"entity {oe.key!r} label changed {oe.label!r} -> {ne.label!r} "
                "(rename is not additive)")
        if set(ne.resolution_keys) != set(oe.resolution_keys):
            violations.append(
                f"entity {oe.key!r} resolution_keys changed {list(oe.resolution_keys)} -> "
                f"{list(ne.resolution_keys)} (identity change is not additive)")
        removed = [p for p in oe.properties if p not in ne.properties]
        for p in removed:
            violations.append(
                f"entity {oe.key!r} property {p!r} removed (removals are not additive)")
        for p in oe.properties:
            if p in ne.properties:
                ot, nt = _effective_type(oe.property_types, p), _effective_type(ne.property_types, p)
                if ot != nt:
                    violations.append(
                        f"entity {oe.key!r} property {p!r} type changed {ot} -> {nt} "
                        "(retype is not additive)")

    new_rels = {r.key: r for r in new.relationships}
    for orl in old.relationships:
        nrl = new_rels.get(orl.key)
        if nrl is None:
            violations.append(
                f"relationship {orl.key!r} removed (removals are not additive)")
            continue
        if nrl.rel_type != orl.rel_type:
            violations.append(
                f"relationship {orl.key!r} rel_type changed {orl.rel_type!r} -> "
                f"{nrl.rel_type!r} (rename is not additive)")
        if nrl.from_ != orl.from_:
            violations.append(
                f"relationship {orl.key!r} 'from' changed {orl.from_!r} -> {nrl.from_!r} "
                "(endpoint change is not additive)")
        if nrl.to != orl.to:
            violations.append(
                f"relationship {orl.key!r} 'to' changed {orl.to!r} -> {nrl.to!r} "
                "(endpoint change is not additive)")
        removed = [p for p in orl.properties if p not in nrl.properties]
        for p in removed:
            violations.append(
                f"relationship {orl.key!r} property {p!r} removed (removals are not additive)")
        for p in orl.properties:
            if p in nrl.properties:
                ot = _effective_type(orl.property_types, p)
                nt = _effective_type(nrl.property_types, p)
                if ot != nt:
                    violations.append(
                        f"relationship {orl.key!r} property {p!r} type changed {ot} -> {nt} "
                        "(retype is not additive)")

    return violations


def added_summary(old: Topology, new: Topology) -> List[str]:
    """Human-readable lines describing what `new` ADDS over `old` (for `--dry-run` / the commit
    summary). Assumes `new` is additive over `old` (call `additive_diff` first)."""
    lines: List[str] = []
    old_entities = {e.key: e for e in old.entities}
    for ne in new.entities:
        oe = old_entities.get(ne.key)
        if oe is None:
            lines.append(f"entity {ne.key!r} ({ne.label})")
        else:
            for p in ne.properties:
                if p not in oe.properties:
                    lines.append(f"property {ne.key!r}.{p}")
    old_rels = {r.key: r for r in old.relationships}
    for nrl in new.relationships:
        orl = old_rels.get(nrl.key)
        if orl is None:
            lines.append(
                f"relationship {nrl.key!r} ({nrl.from_} -{nrl.rel_type}-> {nrl.to})")
        else:
            for p in nrl.properties:
                if p not in orl.properties:
                    lines.append(f"property {nrl.key!r}.{p}")
    return lines
