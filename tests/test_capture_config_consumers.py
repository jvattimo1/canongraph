"""Fable F4/P6: the REAL consumers honor the profile's `capture` block (env still overrides) —
the substance gate (server.ingest_transcript / transcript.build_session_document) and the
demote/promote floor (server._demote_floor(), which feeds server._auto_promotions()). Driven
against the embedded backend with a NAMED profile (so profile.json actually exists on disk).
"""
import json

import pytest

import canongraph.server as S
from canongraph import profile as P


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def _write_transcript(path, records):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in records) + "\n")


FOUR_TURNS = [
    {"type": "user", "sessionId": "sess-4t", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user", "content":
                 "Please help me design a resilient retry strategy for our payments "
                 "reconciliation job that talks to three flaky upstream vendors and needs "
                 "careful handling of partial failures across retries."}},
    {"type": "assistant", "sessionId": "sess-4t", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text":
          "I'd use exponential backoff with jitter, a circuit breaker per vendor, and an "
          "idempotency key on every reconciliation write so a retried call never double-posts "
          "against any of the three vendors even under partial outages."}]}},
    {"type": "user", "sessionId": "sess-4t", "timestamp": "2026-07-16T09:00:10.000Z",
     "message": {"role": "user", "content":
                 "That sounds good — let's also log every retry attempt with vendor and "
                 "attempt count so we can build a dashboard on top of it later for the ops team."}},
    {"type": "assistant", "sessionId": "sess-4t", "timestamp": "2026-07-16T09:00:15.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text":
          "Agreed — I'll add a structured log line per attempt with vendor, attempt_count, "
          "and outcome, and we can wire that into the existing metrics pipeline."}]}},
]


# ── substance gate: profile capture.min_turns ────────────────────────────────────────────────

def test_default_min_turns_allows_a_4_turn_session(embedded_profile, tmp_path):
    """Regression guard: with no profile capture block and no env, the default (3) still allows
    a 4-turn session -- unchanged from pre-P6 behavior."""
    tp = str(tmp_path / "sess-4t.jsonl")
    _write_transcript(tp, FOUR_TURNS)
    out = S.ingest_transcript(tp)
    assert out.get("skipped") is not True
    assert out["doc_id"] == "session-sess-4t"


def test_profile_min_turns_gates_a_4_turn_session_no_env(embedded_profile, tmp_path):
    """A profile capture.min_turns=5 (no env) gates a 4-turn session that the default (3) would
    have allowed."""
    S.configure_capture(min_turns=5)
    tp = str(tmp_path / "sess-4t.jsonl")
    _write_transcript(tp, FOUR_TURNS)
    out = S.ingest_transcript(tp)
    assert out.get("skipped") is True
    assert out["turns"] == 4


def test_env_still_overrides_profile_min_turns(embedded_profile, tmp_path, monkeypatch):
    S.configure_capture(min_turns=5)          # profile says gate at 5
    monkeypatch.setenv("CAPTURE_MIN_TURNS", "2")   # env says gate at 2 -- env wins
    tp = str(tmp_path / "sess-4t.jsonl")
    _write_transcript(tp, FOUR_TURNS)
    out = S.ingest_transcript(tp)
    assert out.get("skipped") is not True
    assert out["doc_id"] == "session-sess-4t"


# ── demote floor: profile capture.demote_floor feeds auto-promotion ──────────────────────────

def test_demote_floor_default_promotes_at_035(embedded_profile):
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "FloorCo",
              "payload": {"properties": {"name": "FloorCo"}}, "confidence": 0.3}])
    assert S.prune(min_confidence=0.35)["demoted"] >= 1
    assert S.describe_entity("FloorCo")["demoted"] is True
    # 0.4 clears the DEFAULT floor (0.35) -> auto-promotes
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "FloorCo",
              "payload": {"properties": {"name": "FloorCo"}}, "confidence": 0.4}])
    assert S.describe_entity("FloorCo")["demoted"] is False


def test_profile_demote_floor_raises_the_promotion_bar_no_env(embedded_profile):
    S.configure_capture(demote_floor=0.6)
    assert S._demote_floor() == 0.6
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "FloorCo2",
              "payload": {"properties": {"name": "FloorCo2"}}, "confidence": 0.3}])
    assert S.prune(min_confidence=0.35)["demoted"] >= 1
    assert S.describe_entity("FloorCo2")["demoted"] is True
    # 0.4 would have cleared the DEFAULT floor (0.35) but NOT the profile's 0.6 -> stays demoted
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "FloorCo2",
              "payload": {"properties": {"name": "FloorCo2"}}, "confidence": 0.4}])
    assert S.describe_entity("FloorCo2")["demoted"] is True
    # 0.65 clears the profile's 0.6 floor -> promotes
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "FloorCo2",
              "payload": {"properties": {"name": "FloorCo2"}}, "confidence": 0.65}])
    assert S.describe_entity("FloorCo2")["demoted"] is False


def test_env_still_overrides_profile_demote_floor(embedded_profile, monkeypatch):
    S.configure_capture(demote_floor=0.6)
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.2")   # env wins over the profile's 0.6
    assert S._demote_floor() == 0.2
