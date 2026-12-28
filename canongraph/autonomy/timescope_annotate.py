"""Time scopes on the contradiction radar's findings — an annotation, never a filter.

`contradictions.find_contradictions` SELECTS on metadata only (by design: no document text can
manufacture or suppress a contradiction). This runs AFTER selection and only adds fields: each
side's `time_scope`, read from the quote its accepted proposal cites, and `history: true` with an
ordering when the sides are dated and do not overlap. Nothing is removed from the result.
"""
from __future__ import annotations

from typing import Dict

from . import logfold, timescope, trust as _trust


def annotate_contradictions(store, report: Dict) -> None:
    fold = logfold.cached(store)
    by_fact = {fe.get("event_id"): pid for pid, fe in fold.fact_for.items()}
    for c in report.get("contradictions") or []:
        scopes, bound = [], []
        for side in c.get("values") or []:
            scope, evidence = None, []
            for src in side.get("sources") or []:
                pid = by_fact.get(src.get("event_id"))
                if not pid:
                    continue
                p = fold.proposals.get(pid) or {}
                evidence += list(p.get("evidence") or [])
                scope = scope or (((p.get("signals") or {}).get("time_scope") or {}).get(
                    c.get("property")) or _trust._scope_for(
                        store, {"evidence": p.get("evidence") or []}, side.get("value")))
            bound.append(bool(scope))
            # An UNBOUND side is dated by its (latest) document — labelled "document date".
            scope = scope or _trust._doc_date_scope(store, {"evidence": evidence})
            if scope:
                side["time_scope"] = {k: scope[k] for k in ("valid_from", "as_of", "text")
                                      if k in scope}
            scopes.append(scope)
        # A history needs at least one side whose QUOTE binds a date; two document dates alone
        # are supersession-by-guess and stay a disagreement.
        if not any(bound):
            continue
        if len(scopes) == 2 and all(scopes):
            order = timescope.order_as_history(scopes[0], scopes[1])
            if order:
                vals = c["values"]
                prev, cur = (vals[0], vals[1]) if order == ("a", "b") else (vals[1], vals[0])
                c["history"] = True
                c["history_note"] = (f"dated and ordered: {prev.get('value')} "
                                     f"({(prev.get('time_scope') or {}).get('text')}) then "
                                     f"{cur.get('value')} "
                                     f"({(cur.get('time_scope') or {}).get('text')}) — a change "
                                     "over time, not a disagreement")
