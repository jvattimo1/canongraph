"""cg161c — the first-seen sidecar has more than one writer (the API process's build, the CLI's
`build`, another engine). Each write merges with what is on disk under a file lock, so no entry
is ever lost; the replace is atomic. Two store objects on one data dir stand in for two
processes (each has its own in-process lock, so only the file lock keeps them apart)."""
import json
import os
import threading
from datetime import datetime, timezone

from canongraph.briefing import build as B
from canongraph import derived


class _Store:
    def __init__(self, d):
        self.db_path = os.path.join(d, "log.sqlite")

    def log_signature(self):
        return (0, 0)


def test_two_writers_never_lose_a_first_seen_entry(tmp_path):
    at = datetime(2026, 11, 20, 9, tzinfo=timezone.utc)
    stores = [_Store(str(tmp_path)) for _ in range(6)]
    errors = []

    def write(k, st):
        try:
            for i in range(40):
                B._stamp_found(st, [{"id": f"cq:{k}:{i}", "back": False, "doc_ids": []}], at, {})
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=write, args=(k, st)) for k, st in enumerate(stores)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert not errors and not any(t.is_alive() for t in ts)
    with open(derived._path(stores[0], B.SEEN)) as fh:
        seen = json.load(fh)["view"]
    assert set(seen) == {f"cq:{k}:{i}" for k in range(6) for i in range(40)}
    # each writer's earlier lines are kept as "gone" (not current for it), never dropped
    assert all(e.get("first") for e in seen.values())
    assert not [p for p in os.listdir(os.path.dirname(derived._path(stores[0], B.SEEN)))
                if p.endswith(".tmp")]
