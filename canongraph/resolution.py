"""Entity resolution at the proposal boundary — one path, whoever is proposing.

WHY THIS EXISTS. `propose()` performed NO entity resolution. The discipline that made agent
proposals land on existing entities lived in a PROMPT — `handoff.py` rule 1, "RESOLVE BEFORE YOU
PROPOSE" — and was enforced nowhere. That worked while agents were the only caller. It stops
working the moment a bundled model proposes too: GLiNER has no prompt, so it would emit whatever
span it read, and the same document through two paths would disagree about ENTITY IDENTITY rather
than merely about wording.

Resolution already existed in the engine, but it fired at FACT WRITE, which is too late to matter
here — by then the proposal has already been stored and shown to a human under whatever name the
caller invented.

═══ THE PART THAT IS BETTER THAN PARITY ═══

A proposal's id is content-addressed over (origin, change). Resolving the change BEFORE that id is
computed means "VELCO GmbH" and "VELCO" produce the SAME id — so the spotter's proposal and the
agent's proposal COLLIDE INTO ONE instead of becoming two near-identical review rows. That is the
D12 duplicate risk (two extraction paths into one memory) largely dissolved by construction rather
than mitigated by a prompt asking one path to be aware of the other.

═══ WHAT IS SAFE TO REWRITE, AND WHAT IS NOT ═══

EXACT matches are rewritten unconditionally. "Smith, John" resolving to "John Smith" is
identity-level derivation from declared resolution keys — deterministic, already what the write
path does, and not a judgement call.

NEAR matches are NOT rewritten by default, and this is deliberate. The engine's confident fold is
gated behind CG_AUTO_RESOLVE and ships OFF because its measured precision was 0.833 — one in six
folds was wrong. Silently folding here would override a decision the project already made on
evidence, and would do it at the exact point where a wrong fold is least visible. Instead the
proposal keeps the caller's key and carries a `resolution_warning`, so it surfaces in review as
"this may be the same as X" — a human decision, which is what an identity question with 83%
precision deserves.

⚠️ MERGE, ALIAS AND EXTEND ARE NEVER TOUCHED. A merge proposal deliberately names a loser and a
winner; canonicalising the loser to the winner would turn it into a no-op that silently does
nothing while looking like it worked. An alias proposal is the same shape of statement. These are
identity DECISIONS about the graph, not facts that happen to name entities, which is also why they
never auto-accept at any confidence (proposals.NEVER_AUTO_ACCEPT_KINDS).
"""
from __future__ import annotations

import copy
import os
from typing import Callable, Dict, List, Optional, Tuple

# Change kinds whose keys name entities that should be canonicalised.
_ENTITY_KIND = "entity"
_RELATIONSHIP_KIND = "relationship"

# ⚠️ Never resolved — see the module docstring. Kept as an explicit constant so the carve-out is
# greppable rather than implied by the absence of a branch.
UNRESOLVED_KINDS = ("merge", "alias", "extend", "drift")


def auto_fold_enabled(env=None) -> bool:
    """Whether a CONFIDENT-but-inexact match may be rewritten silently.

    Reads the same `CG_AUTO_RESOLVE` variable the write path uses rather than introducing a second
    switch — cli.py:77 documents what happens in this codebase when two resolvers disagree, and the
    answer is never good."""
    env = os.environ if env is None else env
    return (env.get("CG_AUTO_RESOLVE") or "").strip().lower() in ("1", "on", "true", "yes")


def _resolve_key(name: str, entity_type: str, resolve_fn: Callable, auto_fold: bool,
                 warnings: List[Dict], field: str) -> str:
    """Canonical name for one key. Returns the input unchanged when nothing is confident."""
    if not name or not entity_type:
        return name
    try:
        res = resolve_fn(name, entity_type) or {}
    except Exception:
        # Resolution is an improvement to a proposal that is already valid without it. A resolver
        # failure must not turn a working `propose` into an error.
        return name

    exact = res.get("exact") or None
    if exact:
        canonical = exact.get("name") or name
        if canonical != name:
            warnings.append({"field": field, "from": name, "to": canonical,
                             "entity_type": entity_type, "basis": "exact"})
        return canonical

    candidates = res.get("candidates") or []
    if candidates and not res.get("is_new_suggested", True):
        top = candidates[0]
        if auto_fold:
            warnings.append({"field": field, "from": name, "to": top.get("name"),
                             "entity_type": entity_type, "basis": "confident_fold",
                             "score": top.get("score")})
            return top.get("name") or name
        # NOT folded. Surfaced instead, so a person decides — the fold's measured precision is
        # 0.833 and this is the least visible place in the system to be wrong one time in six.
        warnings.append({"field": field, "from": name, "candidate": top.get("name"),
                         "entity_type": entity_type, "basis": "near_match",
                         "score": top.get("score"), "applied": False})
    return name


def resolve_change(change: Dict, resolve_fn: Callable,
                   auto_fold: Optional[bool] = None) -> Tuple[Dict, List[Dict]]:
    """Canonicalise the entity keys inside a proposed change.

    Returns `(change, warnings)`. The change is returned UNCHANGED — the same object — when nothing
    was rewritten, so an already-resolved caller (an agent that followed the prompt) pays nothing
    and produces a byte-identical proposal id. That idempotence is the property that lets this be
    added to a working path without changing its behaviour, and it is tested."""
    if not isinstance(change, dict):
        return change, []
    kind = change.get("kind")
    if kind in UNRESOLVED_KINDS:
        return change, []
    if auto_fold is None:
        auto_fold = auto_fold_enabled()

    warnings: List[Dict] = []
    out = copy.deepcopy(change)

    if kind == _ENTITY_KIND:
        etype = out.get("entity_type")
        key = out.get("entity_key") or (out.get("properties") or {}).get("name")
        if key:
            canonical = _resolve_key(key, etype, resolve_fn, auto_fold, warnings, "entity_key")
            if canonical != key:
                if out.get("entity_key"):
                    out["entity_key"] = canonical
                # The name property is what the graph displays; leaving it at the caller's spelling
                # while the key is canonical produces an entity whose own name disagrees with its
                # identity.
                if (out.get("properties") or {}).get("name") == key:
                    out["properties"]["name"] = canonical

    elif kind == _RELATIONSHIP_KIND:
        for key_field, type_field in (("from_key", "from_type"), ("to_key", "to_type")):
            key, etype = out.get(key_field), out.get(type_field)
            if key:
                canonical = _resolve_key(key, etype, resolve_fn, auto_fold, warnings, key_field)
                if canonical != key:
                    out[key_field] = canonical

    if not warnings or not any(w.get("basis") in ("exact", "confident_fold") for w in warnings):
        # Nothing was actually rewritten. Return the ORIGINAL object so the caller's proposal id is
        # byte-identical to what it would have been — near-match warnings are information, not a
        # change to the proposal.
        return change, warnings
    return out, warnings
