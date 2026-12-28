"""Nice-names P2 — ADVISORY name warnings on the write path.

`ingest` succeeds unchanged (append-only log; a shaky name must never block a fact) but its
response carries `name_warnings` when an entity event leaves its entity DISPLAYING an id-like
name (UUID / hex run / session-id-style slug). `resolve` misses carry the same nudge BEFORE
the agent creates the entity. The capture skill (P3) reacts by re-ingesting with a human name.

Runs on the EMBEDDED backend (profile wiring, zero external services) — the warning is
computed in the server layer on top of backend-agnostic reads, so one backend suffices.
"""
import pytest


@pytest.fixture()
def emb_server(tmp_path, monkeypatch):
    """An isolated embedded profile (buyout-pe topology) served by canongraph.server."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("me", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("me")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_idlike_name_warns_but_ingest_succeeds(emb_server):
    S = emb_server
    out = S.ingest([{"kind": "entity", "entity_type": "company",
                     "entity_key": "asd0fds-40yadshu",
                     "payload": {"properties": {"name": "asd0fds-40yadshu"}}}])
    assert out["appended"] == 1 and out["entities"] == 1     # the write NEVER blocks
    (w,) = out["name_warnings"]
    assert w["entity_type"] == "company"
    assert w["display_name"] == "asd0fds-40yadshu"
    assert "plain-language" in w["warning"] or "machine id" in w["warning"]


def test_human_names_do_not_warn(emb_server):
    S = emb_server
    out = S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "deal", "entity_key": "Neptune",
         "payload": {"properties": {"codename": "Neptune"}}},
    ])
    assert "name_warnings" not in out


def test_warning_checks_post_ingest_state_not_the_event(emb_server):
    """A nameless update event on an entity that ALREADY has a nice name must not warn —
    the check runs on the materialized (merged) state, not the single event's payload."""
    S = emb_server
    S.ingest([{"kind": "entity", "entity_type": "deal", "entity_key": "Neptune",
               "payload": {"properties": {"codename": "Neptune", "name": "Project Neptune"}}}])
    out = S.ingest([{"kind": "entity", "entity_type": "deal", "entity_key": "Neptune",
                     "payload": {"properties": {"codename": "Neptune", "stage": "LOI"}}}])
    assert "name_warnings" not in out


def test_same_entity_warned_once_per_batch(emb_server):
    S = emb_server
    ev = {"kind": "entity", "entity_type": "company", "entity_key": "a1b2c3d4e5f6",
          "payload": {"properties": {"name": "a1b2c3d4e5f6"}}}
    out = S.ingest([dict(ev), {**dict(ev), "payload": {"properties":
                    {"name": "a1b2c3d4e5f6", "hq": "Denver"}}}])
    assert len(out["name_warnings"]) == 1


def test_fixing_the_name_clears_the_warning(emb_server):
    """The P3 remediation: a deal keyed by an id-like codename warns (it DISPLAYS by that
    codename) until a human `name` property is ingested on the same identity."""
    S = emb_server
    bad = S.ingest([{"kind": "entity", "entity_type": "deal", "entity_key": "x9k2mq7p",
                     "payload": {"properties": {"codename": "x9k2mq7p"}}}])
    assert bad["name_warnings"]
    fixed = S.ingest([{"kind": "entity", "entity_type": "deal", "entity_key": "x9k2mq7p",
                       "payload": {"properties": {"codename": "x9k2mq7p",
                                                  "name": "Project Falcon"}}}])
    assert "name_warnings" not in fixed


def test_resolve_miss_carries_name_warning_for_idlike_query(emb_server):
    S = emb_server
    r = S.resolve("asd0fds-40yadshu", "company")
    assert r["is_new"] is True
    assert "machine id" in r["name_warning"] or "plain-language" in r["name_warning"]


def test_resolve_miss_human_query_has_no_warning(emb_server):
    S = emb_server
    r = S.resolve("Zephyr Quantum Dynamics", "company")
    assert r["is_new"] is True
    assert "name_warning" not in r
