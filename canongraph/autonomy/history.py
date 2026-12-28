"""Accept a finding AS HISTORY (`POST /v1/proposals/accept {proposal_id, mode: "record_history"}`).

A plain accept writes the finding's values into the entity, so accepting "Daniel Ferreira, CFO"
from the Q2 minutes after "COO since July" is in the graph would make CFO current again. Accepting
it as history instead records each disputed single-valued property as a DATED ENTRY of the
property's history, and changes which value is current only when the dates say the finding's
value is the later one:

  * the finding's value is EARLIER (or its order unknown) -> the property is left out of the
    fact that lands (the current value stays); the value is recorded on the decision
    (`history_record: {prop: {value, time_scope}}`) and `property_history` shows it, dated;
  * the finding's value is LATER -> it is applied like a normal accept (it IS the current value
    now), and the replaced value stays in the history as before.

Everything else in the finding (the entity, undisputed properties) lands normally. It is still
one person's acceptance: one `proposal_resolved` (trust confirmed) plus its fact event, replayed
exactly like any other.
"""
from __future__ import annotations

from typing import Any, Dict, Tuple


def plan(S, proposal_id: str) -> Tuple[list, Dict[str, Any]]:
    """(properties to leave out of the fact, {prop: {value, time_scope, order}}) for one pending
    entity finding. ValueError when it is not an entity finding that disputes a held value."""
    from .features import Context
    ctx = Context(S)
    p = ctx.fold.proposals.get(proposal_id)
    if p is None:
        raise ValueError(f"no proposal with id {proposal_id!r}")
    change = p.get("change") or {}
    if change.get("kind") != "entity":
        raise ValueError("record_history applies to entity findings only")
    f = ctx.features(proposal_id)
    conflicts = f.get("conflicts") or {}
    if not conflicts:
        raise ValueError("this finding disputes no value the graph holds — accept it normally")
    drop, record = [], {}
    for prop, c in conflicts.items():
        order = c.get("history")
        if order == "known_then_incoming":
            continue                           # the finding is LATER: it becomes current
        drop.append(prop)
        record[prop] = {"value": c["incoming"], "time_scope": c.get("incoming_scope"),
                        "order": "earlier" if order == "incoming_then_known" else "undated"}
    return drop, record
