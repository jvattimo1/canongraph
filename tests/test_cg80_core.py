"""cg80 — the fixed universal core (canongraph/core.py), tag less (canongraph/salience_gate.py) and
the quiet review queue (autonomy/volume.py `not_stated`, `schema_automatic`). Fictional names."""
import json
import os

import pytest

from canongraph import salience_gate as SG
from canongraph import spotter_schema as SS
from canongraph.topology import load_topology
from tests.autonomy_fixtures import mem  # noqa: F401 - the queue fixture's base
from tests.test_cg32_review_volume import queue  # noqa: F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(REPO, "topologies", "universal.yaml")
V1 = os.path.join(REPO, "tests", "fixtures", "universal_v1.yaml")


# ── the core ──────────────────────────────────────────────────────────────────────────────

def test_the_core_tags_only_salient_kinds():
    t = load_topology(CORE)
    assert sorted(SS.entity_descriptions(t)) == ["contract", "decision", "event", "metric",
                                                 "organization", "person", "project", "risk"]
    keys = {e.key for e in t.entities}
    # every brief core kind exists (figure = metric, date/event = event; call is a source)
    assert {"person", "organization", "document", "metric", "event", "contract", "risk",
            "decision", "project"} <= keys
    quiet = {e.key for e in t.entities if not e.extract}
    assert quiet == {"topic", "task", "place", "document", "dataset"}
    rels = SS.relationship_descriptions(t)
    assert "located_in" not in rels and "about" not in rels      # quiet ends are not asked for
    assert {"party_to", "threatens", "decision_on"} <= set(rels)
    assert {e.key: e.label for e in t.entities}["metric"] == "Figure"
    # the packaged copy is the same file
    with open(CORE) as a, open(os.path.join(REPO, "canongraph", "topologies",
                                           "universal.yaml")) as b:
        assert a.read() == b.read()


def test_the_extract_flag_is_not_part_of_the_fingerprint():
    from canongraph.schema_log import spec_of
    from canongraph.topology import Topology, schema_fingerprint
    t = load_topology(V1)
    spec = spec_of(t)
    for e in spec["entities"]:
        if e["key"] == "topic":
            e["extract"] = False
    t2 = Topology.model_validate(spec)
    assert schema_fingerprint(t) == schema_fingerprint(t2)
    assert "extract" not in json.dumps(spec_of(t))               # omitted while True


def test_target_spec_adds_core_types_and_quiets_generic_kinds_only():
    from canongraph import core
    t = load_topology(V1)
    spec, changes = core.target_spec(t)
    by = {e["key"]: e for e in spec["entities"]}
    assert {"contract", "risk"} <= set(by)
    assert all(by[k].get("extract") is False for k in ("topic", "task", "place", "document",
                                                      "dataset"))
    assert by["metric"].get("label") == t.entity("metric").label     # never relabelled
    assert not any(e.get("retired") for e in spec["entities"])       # nothing retired
    kinds = {(c.get("type") or c.get("relationship") or c.get("spine"), c["change"])
             for c in changes}
    assert ("contract", "added") in kinds and ("topic", "quiet") in kinds
    # another vertical is never touched
    other = load_topology(os.path.join(REPO, "topologies", "personal.yaml"))
    assert core.target_spec(other) == (None, [])
    # the core itself needs nothing
    assert core.target_spec(load_topology(CORE)) == (None, [])


@pytest.fixture()
def oldmem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("old", topology_src=V1)
    P.set_active_profile("old")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_an_older_memory_moves_onto_the_core_once_and_keeps_its_data(oldmem):
    """DELIBERATE-BREAK (applied, failed, restored): `applied_once` returning False made the
    second call move the memory again and the `already` assert failed."""
    S = oldmem
    from canongraph import core, schema_ops
    S.ingest([{"kind": "entity", "entity_type": "topic", "entity_key": "Pricing strategy",
               "payload": {"properties": {"name": "Pricing strategy"}}},
              {"kind": "entity", "entity_type": "organization", "entity_key": "Brisolt",
               "payload": {"properties": {"name": "Brisolt"}}}])
    before = {r["entity_id"] for r in S._store().query("SELECT entity_id FROM entity")}
    out = core.ensure_core(S)
    assert out["applied"], out
    t = S._topo()
    assert t.entity("contract") is not None and not t.entity("topic").extract
    assert "topic" not in SS.entity_descriptions(t)
    after = {r["entity_id"] for r in S._store().query("SELECT entity_id FROM entity")}
    assert after == before                                   # no entity id moved, none dropped
    assert core.ensure_core(S)["skipped"].startswith("already")
    # a person takes it back from the schema history: it stays taken back
    r = S._resolved()
    S._reset_backend()
    res = schema_ops.undo(r, out["change_id"], actor="tester")
    assert not res.get("error"), res
    S._reset_backend()
    assert "topic" in SS.entity_descriptions(S._topo())
    assert not core.ensure_core(S)["applied"]


# ── tag less ──────────────────────────────────────────────────────────────────────────────

def test_junk_names():
    for n in ("Table 2", "Figure 3:", "Exhibit A", "Total", "Grand total", "n/a", "TBD",
              "INVESTMENT COMMITTEE MEMO", "Management presentation", "IC memo", "1,200"):
        assert SG.junk_name(n, "organization" if "MEMO" not in n else "document"), n
    for n in ("Kestrel Maritime Data", "Tablewise Foods", "Total Freight Systems", "Q3 Rollout",
              "Board of Quillfeather", "Figmaro", "Tablewick", "Graphcorp", "Sheetley", "Rowanby",
              "Sourcefield", "Pageant Labs", "Slidevale"):
        assert SG.junk_name(n, "organization") is None, n


def _e(text, name, etype, props=None):
    i = text.index(name)
    return {"text": name, "entity_type": etype, "start": i, "end": i + len(name),
            "properties": props or {}}


def test_the_gate_keeps_dated_events_and_stated_figures():
    t = ("The board meeting on 4 May 2026 approved the plan. A management meeting followed. "
         "Revenue reached $12.4m in FY25. Churn is a concern. The committee decided: Pass. "
         "Table 2 lists Kestrel Maritime Data.")
    found = {"entities": [_e(t, "board meeting", "event"), _e(t, "management meeting", "event"),
                          _e(t, "Revenue", "metric"), _e(t, "Churn", "metric"),
                          _e(t, "Pass", "decision"), _e(t, "Table 2", "organization"),
                          _e(t, "Kestrel Maritime Data", "organization")],
             "relations": [{"rel_key": "measures", "from_type": "metric", "to_type": "organization",
                            "head": {"text": "Churn", "start": t.index("Churn"),
                                     "end": t.index("Churn") + 5},
                            "tail": {"text": "Kestrel Maritime Data",
                                     "start": t.index("Kestrel"), "end": len(t) - 1}}]}
    counts = {}
    out = SG.filter_found(found, t, counts)
    kept = {e["text"] for e in out["entities"]}
    assert kept == {"board meeting", "Revenue", "Kestrel Maritime Data"}, kept
    assert out["relations"] == []                       # its "Churn" end was not salient
    assert counts["tag less: an event with no date"] == 1
    assert counts["tag less: a measure with no figure"] == 1


def test_the_gate_switch(monkeypatch):
    monkeypatch.setenv("CG_TAG_LESS", "off")
    found = {"entities": [{"text": "Table 2", "entity_type": "organization", "start": 0,
                           "end": 7}], "relations": []}
    assert SG.filter_found(found, "Table 2", {}) is found


# ── the quiet review queue ────────────────────────────────────────────────────────────────

def test_a_finding_the_quote_does_not_state_leaves_needs_you_and_comes_back(queue, monkeypatch):
    """The supplier edge's quote names neither end: below the gate, so it is set aside
    (`not_stated`, findable, decidable) instead of asking a person; with the rule off the same
    pass brings it back. DELIBERATE-BREAK (applied, failed, restored): `_unclear` returning {}
    left the edge pending and the first status assert failed."""
    from canongraph.autonomy import volume
    from tests.test_cg32_review_volume import _pid, _status
    S = queue
    monkeypatch.delenv("CG_SET_ASIDE_UNCLEAR", raising=False)
    volume.review_volume_pass(S)
    pid = _pid(S, rel=("Cortland Freight", "Harbor Analytics"))
    assert _status(S, pid) == "set_aside"
    from canongraph.autonomy.logfold import cached
    assert cached(S._store()).set_aside[pid]["reason"] == "not_stated"
    monkeypatch.setenv("CG_SET_ASIDE_UNCLEAR", "off")
    volume.review_volume_pass(S)
    assert _status(S, pid) == "pending"


def test_not_stated_keys_on_the_quote_never_on_the_whole_gate(queue, monkeypatch):
    """Review #5: a finding below the precision bar, with an endpoint still a finding, or a common
    noun is NOT 'not stated' — it keeps waiting where it was."""
    from canongraph.autonomy import features, volume
    from canongraph.autonomy.logfold import cached
    S = queue
    monkeypatch.delenv("CG_SET_ASIDE_UNCLEAR", raising=False)
    fake = {"change_kind": "relationship", "verified_quote": True, "name_like": False,
            "below_bar": {"reason": "below the bar"}, "ends_exist": False}
    monkeypatch.setattr(features.Context, "features", lambda self, pid: dict(fake))
    st = {r["proposal_id"]: r["status"] for r in S._store().query(
        "SELECT proposal_id, status FROM proposal WHERE status = 'pending'")}
    assert volume._unclear(S, cached(S._store()), st) == {}
    fake["verified_quote"] = False
    assert set(volume._unclear(S, cached(S._store()), st).values()) == {"not_stated"}


def test_an_agents_schema_argument_is_never_set_aside(queue):
    """Review #6: `drift` is how an agent argues for an extension; only the auto-schema pass's own
    property questions are set aside as `schema_automatic`."""
    from canongraph import schema_ops
    from canongraph.autonomy import volume
    S = queue
    agent = S.propose(origin="drift", change=schema_ops.proposal_change(
        "add_property", {"type": "organization", "property": "fleet_size"}),
        rationale="three documents give a fleet size")
    engine = S.propose(origin="topology_induction", change=schema_ops.proposal_change(
        "add_property", {"type": "organization", "property": "hub_port"}),
        rationale="auto-schema: 4 statements across 2 documents give organizations a hub_port")
    volume.review_volume_pass(S)
    st = {p: S._store().proposal(p)["status"] for p in (agent["proposal_id"],
                                                        engine["proposal_id"])}
    assert st[agent["proposal_id"]] == "pending" and st[engine["proposal_id"]] == "set_aside"


def test_a_generic_phrase_is_not_a_named_project(queue, monkeypatch):
    """Tag less: "cloud migration" is a phrase, not a named project — dropped at extraction, and a
    finding filed before (or by a pattern) is set aside as `not_a_name`. DELIBERATE-BREAK
    (applied, failed, restored): UNNAMED_TYPES = () kept both."""
    from canongraph.autonomy import volume
    from tests.test_cg32_review_volume import DOC, _ent, _pid, _status
    t = "The cloud migration starts in May. Project Atlas follows."
    assert SG.finding_reason(_e(t, "cloud migration", "project"), t)
    assert SG.finding_reason(_e(t, "Project Atlas", "project"), t) is None
    S = queue
    monkeypatch.delenv("CG_SET_ASIDE_UNCLEAR", raising=False)
    for d in ("p.md", "q.md"):                     # two passages: not a one-off
        S.ingest_document(d, f"The cloud rollout ({d}) and the widget team.", source=d)
        r = S._propose_batch("document_extraction",
                             [_ent(S, d, f"The cloud rollout ({d}) and the widget team.",
                                   "cloud rollout", etype="project", score=0.99)])
        assert r["first_error"] is None, r
    volume.review_volume_pass(S)
    pid = _pid(S, "cloud rollout")
    from canongraph.autonomy.logfold import cached
    assert _status(S, pid) == "set_aside"
    assert cached(S._store()).set_aside[pid]["reason"] == "not_a_name"


def test_a_table_rows_differing_figures_are_not_a_question(queue, monkeypatch):
    """A monthly sheet's figures after last month's (only the engine vouched for either) are a
    series, kept in the tables — set aside as `table_figure`; a role, a value a person confirmed
    (no `reopens`) or a prose finding is never. DELIBERATE-BREAK (applied, failed, restored):
    `_table_figures_only` returning False left the row in Needs you (first assert)."""
    from canongraph.autonomy import features, volume
    from canongraph.autonomy.logfold import cached
    from tests.test_cg32_review_volume import DOC, _ent
    S = queue
    monkeypatch.delenv("CG_SET_ASIDE_UNCLEAR", raising=False)
    r = S._propose_batch("document_extraction", [
        _ent(S, "a.md", DOC, "Cortland Freight", score=0.99, extractor="table",
             props={"sign_ups": "255"})])
    assert r["first_error"] is None, r
    rows = [p for p in S._store().proposals(status="pending", limit=100)
            if (p["change"].get("properties") or {}).get("sign_ups")]
    pid = rows[0]["proposal_id"]
    fig = {"change_kind": "entity", "conflicts": {"sign_ups": {"known": "304", "incoming": "255",
                                                             "reopens": ["p0"]}}}
    monkeypatch.setattr(features.Context, "features", lambda self, p: dict(fig))
    st = {pid: "pending"}
    assert volume._unclear(S, cached(S._store()), st) == {pid: "table_figure"}
    fig["conflicts"] = {"role": {"known": "CFO", "incoming": "Analyst", "reopens": ["p0"]}}
    assert volume._unclear(S, cached(S._store()), st) == {}
    fig["conflicts"] = {"sign_ups": {"known": "304", "incoming": "255"}}     # a person's value
    assert volume._unclear(S, cached(S._store()), st) == {}
    # review M5: one period, two figures — a conflict a person must see
    fig["conflict"] = True
    fig["conflicts"] = {"revenue": {"known": "41.2", "incoming": "38.9", "reopens": ["p0"],
                                    "known_scope": {"period": "FY24"},
                                    "incoming_scope": {"period": "FY24"}}}
    assert volume._unclear(S, cached(S._store()), st) == {}


def test_a_type_a_person_relied_on_keeps_extracting_and_the_move_is_restorable(oldmem,
                                                                              monkeypatch):
    """Review cg80 I7: tasks a person wrote keep being tagged; the move is shown once in
    Activity (auto-schema feed, kind core_moved) with a one-click restore."""
    S = oldmem
    from canongraph import auto_schema, core
    monkeypatch.setenv("CG_ACTOR", "user")
    S.ingest([{"kind": "entity", "entity_type": "task", "entity_key": "Send the term sheet",
               "payload": {"properties": {"name": "Send the term sheet"}}}])
    monkeypatch.delenv("CG_ACTOR")
    out = core.ensure_core(S)
    assert out["applied"] and "task" in out["kept"], out
    t = S._topo()
    assert t.entity("task").extract and not t.entity("topic").extract
    acts = [a for a in auto_schema.activity(S._store()) if a["kind"] == "core_moved"]
    assert len(acts) == 1 and acts[0]["undoable"] and "task" not in acts[0]["quieted"]
    assert "topic" in acts[0]["summary"]
    r = S._resolved()
    S._reset_backend()
    res = auto_schema.undo(r, acts[0]["change_id"])
    assert not res.get("error"), res
    S._reset_backend()
    assert S._topo().entity("topic").extract
    acts = [a for a in auto_schema.activity(S._store()) if a["kind"] == "core_moved"]
    assert not acts[0]["undoable"]                       # restored once; never re-applied
    assert not core.ensure_core(S)["applied"]
