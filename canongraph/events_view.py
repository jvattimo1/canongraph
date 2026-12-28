"""cg230 - reading the event log without keeping (or even decoding) what a caller does not look at.

`lean_events(store)`: every event in order, the whole-table payloads, document text and chunk text
left out (the store's light read; the store keeps that one copy). `FullById`: `{event_id: row}`
over lean rows whose `get` / `[]` hands back the FULL row (read from SQL, for this caller only) for
the four heavy kinds, so an undo that copies a purged event's payload into its marker restores
exactly what it purged, text included. Any other row is the lean row, which is the full one.
"""
from __future__ import annotations

from typing import Any, Dict, List

HEAVY = ("document", "chunk_set_created", "table_records", "table_extracted")


def lean_events(store) -> List[Dict[str, Any]]:
    """The lean log for a caller that only READS it (cg263: the store's own rows, not a private
    copy of every row; a caller that must change a row or the list copies it first)."""
    shared = getattr(store, "events_light_shared", None)
    if shared is not None:
        return shared()
    try:
        return store.read_events(light=True)
    except TypeError:                 # a store without the light read: the full one
        return store.read_events()


class FullById(dict):
    def __init__(self, store, events):
        super().__init__((e["event_id"], e) for e in events)
        self._store = store
        self._full: set = set()

    def _hydrate(self, key):
        row = dict.get(self, key)
        if row is None or key in self._full or row.get("kind") not in HEAVY:
            return row
        by = getattr(self._store, "events_by_ids", None)
        if by is not None:
            full = by([key]).get(key)
            if full is not None:
                dict.__setitem__(self, key, full)
                row = full
        self._full.add(key)
        return row

    def __getitem__(self, key):
        if not dict.__contains__(self, key):
            raise KeyError(key)
        return self._hydrate(key)

    def get(self, key, default=None):
        return self._hydrate(key) if dict.__contains__(self, key) else default
