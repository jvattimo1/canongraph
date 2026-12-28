"""cg268 - what the Overview already knows, read once per page build and with no model call: the systems and
the people its Technology and People tabs show, as Reading stored them (and the tables gave them). A page may
USE these (with their checked quotes, marked "read by a model"); it never asks a model anything.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

_log = logging.getLogger(__name__)


def read(S) -> Dict[str, Any]:
    """{tables: {t_systems, t_systems_closed ...}, people: [...], people_other: [...], advisers: [names]}.
    {} when the Overview cannot be read (a page build never fails for it)."""
    try:
        from ..overview import build as BO, factsheet as F
        store = F.store_of(S)
        sel = BO.select(S, store, None)
        on = F.enabled(S)
        kind, keys, recs = sel["kind"], sel["keys"], sel["recs"]
        facts = F.merge(kind, keys, recs) if on else {}
        tables = F.merge_tables(keys, recs) if on else {}
        people, other = BO._people(S, store, facts, sel["ctx"], sel["plan"])
        adv = (facts.get("advisers") or {})
        advisers = [str(x) for x in [adv.get("value")] + [it.get("value") or it.get("name") for it in adv.get("items") or []] if x]
        return {"tables": tables, "people": people, "people_other": other, "advisers": advisers}
    except Exception:  # noqa: BLE001
        _log.warning("could not read the Overview for the pages", exc_info=True)
        return {}
