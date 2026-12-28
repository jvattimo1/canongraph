"""Domain packs: breadth earned per memory (CG 2.1 B1) — canongraph/packs.py.

GLiNER2 is replaced by the FakeSpotter from test_auto_schema (no weights in CI): it types nothing
under a schema lacking a type, and types the given instances as that type once it is present.
"""
import os
import re

import pytest

from canongraph import auto_schema as A
from canongraph import packs as P
from canongraph.topology import Topology, load_topology, validate_topology
from tests.test_auto_schema import FakeSpotter

SOFTWARE_DOCS = {
    "arch.md": ("# Architecture\n\nThe billing service exposes POST /v1/invoices. We deploy it with "
                "Kubernetes and store data in PostgreSQL. The repository payments-core holds the "
                "code; see pull request PR 1024 which fixed the retry bug. The API is versioned."),
    "ops.md": ("# Runbook\n\nIf the billing service fails, check the Kubernetes pods and the "
               "PostgreSQL replicas. Commits to payments-core deploy automatically via CI. The "
               "backend endpoint /v1/refunds is new; the repository ledger-sync is deprecated."),
    "notes.md": ("React on the frontend, PostgreSQL behind the API. The repository payments-core "
                 "and the repository ledger-sync share one CI pipeline; every commit deploys."),
}
TECH = ["PostgreSQL", "Kubernetes", "React"]
REPOS = ["payments-core", "ledger-sync"]


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES", "CG_AUTO_PACK_BUDGET"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph.profile import set_active_profile
    S._reset_backend()
    S.create_profile("m")
    set_active_profile("m")
    S._reset_backend()
    yield S
    S._reset_backend()


def _ingest(S, docs):
    for d, t in docs.items():
        S.ingest_document(d, t, source=d)


def _apply(S):
    from canongraph import schema_ops
    return lambda r, op, p, **kw: S._schema_apply_sync(schema_ops.apply, r, op, p, **kw)


# ── the pack files ────────────────────────────────────────────────────────────────────────────

def test_every_pack_is_valid_described_and_combinable_with_the_core_and_each_other():
    core = load_topology("topologies/universal.yaml")
    assert set(P.available()) == {"software", "research", "deals", "legal", "product", "personal",
                                  "sales"}
    from canongraph.schema_log import spec_of
    spec = spec_of(core)
    for n in P.available():
        pack = P.load(n)
        # A pack is detected from prose cues — or (CG 2.4, `sales`) activated by the table mapper
        # when a table needs its row type, in which case it has no cues on purpose.
        assert pack.get("label") and pack.get("summary") and (
            pack["detect"].get("cues") or pack["detect"].get("tables")), n
        for e in pack["entities"]:
            assert e.get("description"), (n, e["key"])
            assert e.get("resolution_keys") == ["name"], (n, e["key"])
            missing = [p for p in e["properties"] if p != "name"
                       and p not in (e.get("property_descriptions") or {})]
            assert not missing, (n, e["key"], missing)
        spec = P.enabled_spec(Topology.model_validate(spec), n)[0]
    everything = Topology.model_validate(spec)       # every pack at once, keys never collide
    assert validate_topology(everything) == []


def test_packaged_pack_copies_match_the_source():
    for n in P.available():
        a = open(f"topologies/packs/{n}.yaml").read()
        b = open(f"canongraph/topologies/packs/{n}.yaml").read()
        assert a == b, n


# ── detect -> ground -> activate ─────────────────────────────────────────────────────────────

def test_detection_needs_two_independent_signalling_documents():
    one = [{"doc_id": "a.md", "source": "a.md", "source_key": "h1", "text": SOFTWARE_DOCS["arch.md"]}]
    assert not P.detect(one)["software"]["candidate"]
    two = one + [{"doc_id": "b.py", "source": "b.py", "source_key": "h2", "text": "x = 1"}]
    det = P.detect(two)["software"]
    assert det["candidate"] and "file type .py" in det["why"]["b.py"]


def test_a_pack_is_activated_only_when_two_of_its_types_are_grounded(mem):
    S = mem
    _ingest(S, SOFTWARE_DOCS)
    only_tech = P.plan(S._store(), S._topo(), spotter=FakeSpotter({"technology": TECH}))
    assert only_tech["activate"] == []
    assert "grounded 1" in only_tech["packs"]["software"]["decision"]
    both = P.plan(S._store(), S._topo(),
                  spotter=FakeSpotter({"technology": TECH, "repository": REPOS}))
    assert both["activate"] == ["software"]
    assert not both["packs"]["legal"]["detected"]                  # no contract language here


def test_enable_is_one_undoable_event_and_disable_keeps_the_data(mem):
    """DELIBERATE-BREAK (applied, failed, restored): making `disabled_spec` DROP the pack's types
    (and their relationships) instead of retiring them left the pack `inactive` rather than
    `disabled` after the undo — the types were gone from the schema, not hidden — and this test
    failed there."""
    S = mem
    before = len(S._store().read_events())
    out = S._schema_apply_sync(P.set_pack, S._resolved(), "software", True)
    assert not out.get("error"), out
    evs = S._store().read_events()[before:]
    assert [e["kind"] for e in evs] == ["topology_set"]            # ONE event
    S._reset_backend()
    assert P.status(S._topo())["software"] == "active"
    tid = S._topo().entity("technology").lineage_id()
    S.ingest([{"kind": "entity", "entity_type": "technology", "entity_key": "PostgreSQL",
               "payload": {"properties": {"name": "PostgreSQL"}}}])
    act = A.activity(S._store())
    assert act[0]["kind"] == "pack_enable" and act[0]["undoable"]
    # the activity feed's undo: precise, one event
    res = S._schema_apply_sync(A.undo, S._resolved(), act[0]["change_id"])
    assert not res.get("error"), res
    S._reset_backend()
    assert P.status(S._topo())["software"] == "disabled"
    assert S._topo().entity("technology").retired
    assert any(e["entity_type"] == "technology" for e in S._store().current_entities())
    # turning it back on restores the SAME lineage (entity ids unchanged)
    S._schema_apply_sync(P.set_pack, S._resolved(), "software", True)
    S._reset_backend()
    assert S._topo().entity("technology").lineage_id() == tid
    assert P.status(S._topo())["software"] == "active"


def test_the_pack_budget_caps_automatic_activation(mem, monkeypatch):
    S = mem
    _ingest(S, SOFTWARE_DOCS)
    monkeypatch.setenv("CG_AUTO_PACK_BUDGET", "0")
    rep = P.plan(S._store(), S._topo(),
                 spotter=FakeSpotter({"technology": TECH, "repository": REPOS}))
    assert rep["activate"] == [] and "over budget" in rep["packs"]["software"]["decision"]


def test_a_long_tail_kind_a_pack_covers_waits_for_the_pack():
    core = load_topology("topologies/universal.yaml")
    assert A.pack_claims("contract", core) == "legal"
    assert A.pack_claims("vessel", core) is None


# ── open properties ─────────────────────────────────────────────────────────────────────────

def _people(S, specs):
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": n, "source": src,
               "payload": {"properties": {"name": n, "shoe_size": sz}}} for n, sz, src in specs])


def test_an_undeclared_property_is_kept_and_marked(mem):
    S = mem
    _people(S, [("Ada Lovelace", "38", "a.md")])
    d = S.describe_entity("Ada Lovelace")
    assert d["properties"]["shoe_size"] == "38"
    assert d["undeclared_properties"] == ["shoe_size"]


def test_a_recurring_undeclared_property_is_promoted_and_the_undo_is_lossless(mem):
    """DELIBERATE-BREAK (applied, failed, restored): dropping the `len(rec["docs"]) >= min_docs()`
    condition promoted the single-document case below."""
    S = mem
    _people(S, [("Ada Lovelace", "38", "a.md"), ("Grace Hopper", "37", "a.md"),
                ("Alan Turing", "44", "a.md")])
    assert A.plan_property_promotions(S._store(), S._topo()) == []     # one document only
    _people(S, [("Edsger Dijkstra", "43", "b.md")])
    (p,) = A.plan_property_promotions(S._store(), S._topo())
    assert (p["type"], p["property"], p["entities"], p["documents"]) == ("person", "shoe_size", 4, 2)
    out = S._schema_apply_sync(A.promote_properties, S._resolved(), [p])
    assert out.get("promoted") == ["person.shoe_size"], out
    S._reset_backend()
    assert "shoe_size" in S._topo().entity("person").properties
    assert S.describe_entity("Ada Lovelace")["undeclared_properties"] == []
    assert A.auto_properties(S._store()) == ["person.shoe_size"]
    cid = A.activity(S._store())[0]["change_id"]
    res = S._schema_apply_sync(A.undo, S._resolved(), cid)
    assert not res.get("error"), res
    S._reset_backend()
    assert "shoe_size" not in S._topo().entity("person").properties
    d = S.describe_entity("Ada Lovelace")
    assert d["properties"]["shoe_size"] == "38" and d["undeclared_properties"] == ["shoe_size"]


def test_rest_packs_list_and_toggle(mem, monkeypatch):
    from starlette.testclient import TestClient
    S = mem
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    c = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer secret"}
    listing = {p["pack"]: p for p in c.get("/api/v1/schema/packs", headers=h).json()["packs"]}
    assert listing["legal"]["status"] == "inactive" and "contract" in listing["legal"]["types"]
    r = c.post("/api/v1/schema/packs", headers=h, json={"pack": "legal", "enabled": True})
    assert r.status_code == 200, r.text
    listing = {p["pack"]: p for p in c.get("/api/v1/schema/packs", headers=h).json()["packs"]}
    assert listing["legal"]["status"] == "active"
    assert c.post("/api/v1/schema/packs", headers=h, json={"pack": "nope", "enabled": True}
                  ).status_code == 400
