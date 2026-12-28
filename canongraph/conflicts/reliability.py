"""Source reliability, from people's resolutions — event-sourced and transparent.

Every `conflict_resolved` names the documents on each side. A resolution that KEEPS one side
(`pick`) counts once FOR the kept side's documents and once AGAINST the other side's; a side
declared `source_outdated` counts once against its documents. `history`, `both_valid` and
`not_a_conflict` say nothing about who was wrong and count for nothing. Undone resolutions are
purged from the log, so they never count.

A `pick` is a verdict on ONE figure, not on the document: a two-hundred-page report that lost
three picks is not a less reliable source, and marking it so demoted every passage of it. The
picks are still counted and reported (`confirmed`, `contradicted`), but only a person saying the
SOURCE is outdated (`source_outdated`) lowers a document's weight.

reliability(doc) = (1 + for) / (2 + for + outdated)  (Beta(1,1) prior: 0.5 with no evidence)
weight(doc)      = min(1, reliability / 0.5)          (1.0 until the evidence says otherwise)

The weight never RAISES a source above neutral — a memory's documents are trusted by default —
it only LOWERS one people have repeatedly found wrong or outdated. Retrieval multiplies a
passage's fusion score by it (and demotes by rank after reranking); conflict materiality is
scaled by the weaker side's weight. Everything is reported with its counts.
"""
from __future__ import annotations

from typing import Dict, Optional


class Reliability:
    def __init__(self, events=()):
        self.good: Dict[str, int] = {}
        self.bad: Dict[str, int] = {}
        self.outdated: Dict[str, int] = {}      # the only count that lowers a weight
        for p in events:
            sides = p.get("sides") or []
            res = p.get("resolution")
            if res == "pick" and p.get("pick") in (0, 1):
                keep, drop = sides[p["pick"]], sides[1 - p["pick"]]
                self._add(self.good, keep)
                self._add(self.bad, drop)
            elif res == "source_outdated" and p.get("outdated") in (0, 1):
                self._add(self.bad, sides[p["outdated"]])
                self._add(self.outdated, sides[p["outdated"]])

    @staticmethod
    def _add(counter, side):
        for d in (side or {}).get("doc_ids") or ([side.get("doc_id")] if side.get("doc_id")
                                                 else []):
            counter[d] = counter.get(d, 0) + 1

    def of(self, doc_id: Optional[str]) -> Dict:
        g, b = self.good.get(doc_id, 0), self.bad.get(doc_id, 0)
        r = (1 + g) / (2 + g + self.outdated.get(doc_id, 0))
        return {"reliability": round(r, 3), "confirmed": g, "contradicted": b,
                "weight": round(min(1.0, r / 0.5), 3)}

    def weight(self, doc_id: Optional[str]) -> float:
        return self.of(doc_id)["weight"]


def from_store(store) -> Reliability:
    from ..autonomy import logfold
    # cg38: the resolutions only, by kind (indexed) — `read_events()` copies every row of the log
    # (37,000 dicts on a large memory, ~2 s under load) to find a few dozen.
    try:
        import json
        rows = store.query("SELECT payload FROM event_log WHERE kind = %s ORDER BY event_id",
                           ("conflict_resolved",))
        events = [json.loads(r["payload"]) if isinstance(r["payload"], (str, bytes, bytearray))
                  else r["payload"] for r in rows]
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        events = [e["payload"] for e in store.read_events() if e["kind"] == "conflict_resolved"]
    return Reliability(events)
