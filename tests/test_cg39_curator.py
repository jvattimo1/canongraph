"""cg39 — the curator's review fixes: a budget that holds, a
`review_decide` that does not rebuild the world per decision, one doubts number, and a readable
name for the engine's own passes. Fictional names only.

Every guard names the mutation that was applied, seen to fail, and reverted (DELIBERATE-BREAK)."""
import json
import stat
import sys
import textwrap
import threading
import time

import pytest
from starlette.testclient import TestClient

from tests.autonomy_fixtures import mem  # noqa: F401
from tests.test_cg34_curator import cur, _settings  # noqa: F401


# ── 3. throughput: one projection per call, one Context per call ────────────────────────────

def test_review_decide_builds_its_context_and_writes_once_per_call(cur, monkeypatch):
    """Measured on a 100k-event memory: 15 `unsure` decisions took 31 s (2 s each) because every
    decision built a whole-memory Context and wrote + projected its own record. One call now builds
    one Context and writes its records in one append (0.4 s for the same 15).

    DELIBERATE-BREAK: `_record` appending immediately again — `writes` was 3, not 1."""
    S = cur
    from canongraph.autonomy import agent_review as ar, engine, features
    _settings(S, enabled=True)
    pids = [r["proposal_id"] for r in S._store().proposals(status="pending", limit=100)]
    assert len(pids) >= 2
    writes, built = [], []
    real_append = engine.append_log_only
    monkeypatch.setattr(engine, "append_log_only",
                        lambda S_, evs: (writes.append(len(evs)), real_append(S_, evs))[1])
    real_shared = features.Context.shared.__func__
    monkeypatch.setattr(features.Context, "shared", classmethod(
        lambda cls, S_, *a, **k: (built.append(1), real_shared(cls, S_, *a, **k))[1]))
    ds = [{"id": p, "decision": "unsure", "reason": "the passage says nothing about it"}
          for p in pids]
    out = S.review_decide(ds, run_id="ar:test")
    assert out["unsure"] == len(pids), out
    assert writes == [len(pids)], writes
    assert len(built) == 1, built
    # and the records are all there, under the run
    fold = __import__("canongraph.autonomy.logfold", fromlist=["cached"]).cached(S._store())
    assert sum(1 for p in fold.agent_review_events if p.get("activity") == "ar:test") == len(pids)


# ── 4. one doubts number; the tab counts its own queue ──────────────────────────────────────

def test_doubts_total_and_the_pending_tab_count_one_queue(cur):
    """DELIBERATE-BREAK: dropping the `status_counts["pending"] = …` line — the tab read the whole
    memory's pending count (1,175 while the person's queue held 12)."""
    S = cur
    from canongraph.curator import queues
    from canongraph import health
    _settings(S, enabled=True)
    pids = [r["proposal_id"] for r in S._store().proposals(status="pending", limit=100)]
    S.review_decide([{"id": pids[0], "decision": "unsure", "reason": "one mention, nothing more"}],
                    run_id="ar:test")
    q = queues.counts(S)
    assert q["person"] == 1 and q["doubts_total"] == q["doubts"] + (q["conflicts_doubts"] or 0)
    assert health.headline({"queues": q})["doubts"] == q["doubts_total"]
    c = TestClient(S.build_rest_app())
    body = c.get("/v1/proposals?status=pending&queue=person&facets=1&limit=50").json()
    assert body["facets"]["status"]["pending"] == 1 == body["matched"]
    body = c.get("/v1/proposals?status=pending&queue=doubts&facets=1&limit=50").json()
    assert body["facets"]["status"]["pending"] == body["matched"] == q["doubts"]


# ── 5. a pass is named for what it did ──────────────────────────────────────────────────────

def test_a_pass_group_is_named_in_words():
    from canongraph.autonomy import activity
    assert activity.pass_label("subject_links:organization:ecb5125aea4e0919") == \
        "linking to the subject company"
    assert activity.pass_label("report.pdf") == "report.pdf"
    assert activity.pass_label(None) is None


# ── 6. a connect really connects ────────────────────────────────────────────────────────────

def test_connect_joins_the_two_live_nodes_and_lowers_the_lone_share(cur):
    """The edge a `connect` filed pointed at two ids that were NOT in the graph (the ends were named
    by the stored natural key "name=…", which hashes to another entity id), so a connected node
    stayed lone and the edge count did not move.

    DELIBERATE-BREAK: `from_key`/`to_key` back to `natural_key` — the endpoint assert failed."""
    from canongraph import health
    from tests.test_cg34_curator import _lone, _chunk
    S = cur
    kid = _lone(S)
    hid = _lone(S, "Harbor Analytics")
    before = health.headline(health.report(S))
    out = S.review_decide([{"id": f"node:{kid}", "decision": "connect", "other": hid,
                            "rel_key": "advises", "direction": "out",
                            "quote": "Kestrel Growth Partners invested in Harbor Analytics.",
                            "doc_id": _chunk(S)["doc_id"],
                            "reason": "the sentence says Kestrel invested in Harbor Analytics"}],
                          run_id="ar:conn39")
    assert out["applied"] == 1, out
    e = [r for r in S._store().query(
        "SELECT from_entity_id a, to_entity_id b FROM relationship "
        "WHERE rel_key = 'advises' AND demoted = 0")]
    assert [(r["a"], r["b"]) for r in e] == [(kid, hid)], e
    after = health.headline(health.report(S))
    assert after["edges"] == before["edges"] + 1
    assert after["isolated_share"] < before["isolated_share"]


def test_the_connect_pass_serves_only_nodes_that_can_be_connected(cur):
    """The connect pass (`kind="nodes"`) offers lone nodes with a candidate in the SAME SENTENCE,
   ."""
    from tests.test_cg34_curator import _lone
    S = cur
    _lone(S)
    _lone(S, "Harbor Analytics")
    b = S.review_batch(item="doubts", size=10, kind="nodes")
    assert b["count"] >= 1, b
    for it in b["items"]:
        assert it["item"] == "node" and any(c["same_sentence"] for c in it["candidates"]), it
