"""An observation's SLOT, derived (A5 fix 1): (measure, period, period_rel) from the raw text the
event carries and the settings in force.

The `observation` event keeps what the source said (`measure`, `period` as given; `basis`
already one of `events.BASES`, since reading cue words needs no setting). The projection
derives the canonical slot here, from:

  * the measure dictionary (`measures.normalise_measure`; the basis decides which cue words are
    part of the name, an "adjusted" basis label qualifies the measure);
  * the period reader (`periods.normalise_period`) under the memory's fiscal-year start IN FORCE
    and the source document's CURRENT date (A2 docdates, so a person's re-dating moves it; the
    event's `doc_as_of` only when docdates has no date for the document) as the anchor of
    relative phrases;
  * a relative period with no anchor ("LTM" in an undated document) and a projection year
    ("year 1") are scoped to their DOCUMENT: `LTM@<doc_id>`. Two documents' "LTM" never share
    a slot, so they can neither supersede nor conflict with each other; versions of one document
    still do.

`signature(fy)` names everything the derivation depends on besides the event: the fiscal start
and VERSION (bump it with any dictionary or reader change). The store keeps the signature its
rows were derived under and re-derives every row when it moves (a `fiscal_year_set`, an
inferred start, a new dictionary), at the end of the batch: replay == incremental.
"""
from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

from . import measures as MS
from . import periods as PD

VERSION = "a5.2"  # cg49: carve-out phrasings added to the dictionary


def signature(fy: int) -> str:
    return f"fy={int(fy or 1)};v={VERSION}"


def _slug(text: str) -> str:
    return "_".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def adjusted_by(basis_label: Optional[str]) -> bool:
    return bool(basis_label) and "adjusted" in PD.normalise_basis(basis_label).qualifiers


def measure(raw: str, basis: Optional[str], basis_label: Optional[str] = None) -> str:
    m = MS.normalise_measure(raw or "", basis=basis or None, adjusted=adjusted_by(basis_label))
    return m.measure or _slug(raw) or (raw or "")


def is_unanchored(period_value: str, rel: Optional[str]) -> bool:
    return bool(rel) and "@" in (period_value or "")


def as_of_text(date) -> Optional[str]:
    """A docdates date -> the as-of the period reader takes: its day, else its last month."""
    if not isinstance(date, dict):
        return None
    if date.get("precision") == "day" and date.get("day"):
        return str(date["day"])
    try:
        from ..docdates import parse as DP
        y, m = DP.ym(int(date["to_month"]))
        return f"{y:04d}-{m:02d}"
    except Exception:  # noqa: BLE001
        return None


class Deriver:
    """Memoised derivation for one pass (a batch end or a replay). `dates`: {doc_id: as-of}
    for the documents docdates dates now (it wins over the event's `doc_as_of`)."""

    def __init__(self, fy: int, dates: Optional[Dict[str, str]] = None):
        self.fy = int(fy or 1)
        self.dates = dates or {}
        self._m: Dict[tuple, str] = {}
        self._p: Dict[tuple, Tuple[str, Optional[str]]] = {}

    def __call__(self, measure_raw, period_raw, basis, basis_label, as_of, doc_id):
        km = (measure_raw, basis, basis_label)
        if km not in self._m:
            self._m[km] = measure(measure_raw, basis, basis_label)
        as_of = self.dates.get(doc_id) or as_of
        kp = (period_raw, as_of)
        if kp not in self._p:
            self._p[kp] = PD.normalise_period(period_raw or "", self.fy, as_of)
        p = self._p[kp]
        per = p.period or (period_raw or "")
        if p.kind in ("unanchored", "relative"):
            per = f"{per}@{doc_id}"
        return self._m[km], per, p.relative
