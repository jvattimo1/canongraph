"""CG 2.4 — the graph-quality pipeline end to end: a spreadsheet becomes connected, cited nodes; a
row is never also read as prose; prose patterns connect what the extractor found; "Rebuild graph"
re-reads a memory and is undoable. A fake extractor and synthetic files only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `_table_pass_plan` returning None -> test_a_pipeline_sheet_becomes_a_connected_graph fails.
  * the spotter loop not masking owned text -> test_table_rows_are_not_read_as_prose fails
    (the fake extractor types the account in the row line as a second, prose finding).
  * `engine.EXTRACTORS` without "table" -> test_a_pipeline_sheet_becomes_a_connected_graph fails
    (every row finding waits in review; nothing reaches the graph).
  * `regraph.plan` treating confirmed facts as stale -> test_rebuild_keeps_what_a_person_confirmed
    fails.
"""
import json
import os

import pytest

from canongraph import server as S
from canongraph import spotter as SP

PEOPLE = ["Dana Reyes", "Marcus Hale", "Maya Okonkwo"]
ORGS = ["Harborline Freight", "Bluewater Labs", "Northwind Analytics"]
SEEN = []


def _span(text, s, conf=0.99):
    i = text.index(s)
    return {"text": s, "start": i, "end": i + len(s), "confidence": conf}


class Fake:
    # cg250: the extraction cache keys a read by the schema's signature, which json-dumps the
    # schema with `default=str`; this fake IS its own schema, so the key held the fake's memory
    # address. A rebuild's new fake that landed at a freed fake's address got the OLD answers from
    # the cache (found nothing new, "re-found" everything) and `set_aside_entities` was 0 instead
    # of 1, only on some heap layouts (a full run under load). The address is now fixed, so the
    # collision is certain, and the `uni` fixture switches the cache off: a changed extractor
    # stands in for a changed engine, whose answers the old ones must not replace.
    def __repr__(self):
        return "<Fake>"

    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        SEEN.append(text)
        return {"entities": {"person": [_span(text, p) for p in PEOPLE if p in text],
                             "organization": [_span(text, o) for o in ORGS if o in text]},
                "relation_extraction": {}}


@pytest.fixture()
def uni(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_AUTONOMY", "CG_CONDUCTOR",
              "CG_TABLE_GRAPH", "CG_REL_PATTERNS", "CG_ADMISSION", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACT_CACHE", "off")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    SP._reset_for_tests()
    SEEN.clear()
    monkeypatch.setattr(SP, "model", lambda: Fake())
    from canongraph import profile as P
    P.create_profile("uni", topology_src="topologies/universal.yaml")
    P.set_active_profile("uni")
    S._reset_backend()
    yield tmp_path
    S._reset_backend()
    SP._reset_for_tests()


PIPE = ("Segment,Account,Opportunity Name,Stage,ARR ($),Owner\n"
        "Enterprise,Harborline Freight,Harborline renewal,Proposal,120000,Dana Reyes\n"
        "SMB,Bluewater Labs,Bluewater expansion,Qualified,45000,Marcus Hale\n")


def _write(dir_, name, text):
    p = os.path.join(str(dir_), name)
    with open(p, "w") as fh:
        fh.write(text)
    return p


def _graph():
    s = S._store()
    ents = {r["entity_id"]: (r["entity_type"], json.loads(r["properties"]), bool(r["demoted"]))
            for r in s.query("SELECT entity_id, entity_type, properties, demoted FROM entity")}
    rels = {(r["rel_key"], ents[r["from_entity_id"]][1].get("name"),
             ents[r["to_entity_id"]][1].get("name"))
            for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted "
                             "FROM relationship") if not r["demoted"]}
    return ents, rels


def test_a_pipeline_sheet_becomes_a_connected_graph(uni):
    out = S.ingest_file(_write(uni, "Pipeline.csv", PIPE))
    rep = out["spotted"]["tables"]
    assert rep["packs"][0]["pack"] == "sales" and rep["packs"][0]["applied"]
    ents, rels = _graph()
    assert ("for_account", "Harborline renewal", "Harborline Freight") in rels
    assert ("owned_by", "Bluewater expansion", "Marcus Hale") in rels
    opp = next(p for t, p, _d in ents.values() if p.get("name") == "Harborline renewal")
    assert opp["stage"] == "Proposal" and opp["arr"] == "120000"
    # every table finding is tentative (unreviewed), cited to its row, and names its cells
    from canongraph.autonomy import logfold, trust
    fold = logfold.cached(S._store())
    tab = [pid for pid, p in fold.proposals.items()
           if (p.get("signals") or {}).get("extractor") == "table"]
    assert tab and all(trust.resolution_trust(fold, pid) == "tentative" for pid in tab)
    assert all((fold.proposals[pid].get("signals") or {}).get("table", {}).get("row")
               for pid in tab)
    # the sales pack was one undoable schema event
    from canongraph import packs
    assert packs.status(S._topo())["sales"] == "active"


def test_table_rows_are_not_read_as_prose(uni):
    S.ingest_file(_write(uni, "Pipeline.csv", PIPE))
    assert not any("Harborline Freight" in t for t in SEEN), \
        "the prose extractor was shown a table row the mapper owns"
    from canongraph.autonomy import logfold
    fold = logfold.cached(S._store())
    orgs = [p for p in fold.proposals.values()
            if (p["change"].get("entity_type") == "organization"
                and p["change"].get("entity_key") == "Harborline Freight")]
    assert {(p.get("signals") or {}).get("extractor") for p in orgs} == {"table"}


def test_prose_patterns_connect_what_the_extractor_found(uni):
    S.ingest_document("n.md", "# Review\n\nMaya Okonkwo, CEO of Northwind Analytics, met "
                              "Bluewater Labs. Northwind Analytics competes with Bluewater Labs.",
                      source="n.md")
    ents, rels = _graph()
    assert ("works_at", "Maya Okonkwo", "Northwind Analytics") in rels
    assert ("competitor_of", "Northwind Analytics", "Bluewater Labs") in rels
    maya = next(p for t, p, _d in ents.values() if p.get("name") == "Maya Okonkwo")
    assert maya.get("role") == "CEO"


def test_rebuild_sets_aside_what_the_current_engine_no_longer_finds(uni, monkeypatch):
    # an OLD engine: no table mapper, so the rows were read as prose
    monkeypatch.setenv("CG_TABLE_GRAPH", "off")
    S.ingest_file(_write(uni, "Pipeline.csv", PIPE))
    ents, rels = _graph()
    assert not rels
    monkeypatch.delenv("CG_TABLE_GRAPH")
    res = S.rebuild_graph()
    assert res["status"] == "done" and res["documents"] == 1
    ents, rels = _graph()
    assert ("for_account", "Harborline renewal", "Harborline Freight") in rels
    # the rebuild's reconcile is ONE undoable activity entry when it set anything aside, and
    # re-found facts are never set aside
    assert res["report"]["refound"] > 0
    assert S.rebuild_status()["status"] == "done"


def test_rebuild_keeps_what_a_person_confirmed(uni, monkeypatch):
    monkeypatch.setenv("CG_TABLE_GRAPH", "off")
    monkeypatch.setenv("CG_REL_PATTERNS", "off")
    monkeypatch.setenv("CG_ADMISSION", "off")
    S.ingest_document("n.md", "Northwind Analytics hired Bluewater Labs staff.", source="n.md")
    live = lambda: {p.get("name") for _t, p, d in _graph()[0].values() if not d}  # noqa: E731
    assert {"Northwind Analytics", "Bluewater Labs"} <= live()
    # a person vouches for one of them
    assert S.confirm("organization:Northwind Analytics").get("error") is None
    # the NEW engine no longer finds either (the fake stops typing organizations)
    monkeypatch.setattr(__import__(__name__, fromlist=["ORGS"]), "ORGS", [])
    res = S.rebuild_graph()
    assert res["report"]["set_aside_entities"] == 1
    assert "Northwind Analytics" in live() and "Bluewater Labs" not in live()
    # one activity entry; undo brings the set-aside node back
    from canongraph.autonomy import activity
    g = next(e for e in activity.feed(S)["entries"] if e["kind"] == "rebuild")
    assert g["undo"]["available"] and "set aside 1 node" in g["title"]
    activity.undo(S, g["group_id"], "tester")
    assert "Bluewater Labs" in live()


def test_the_rebuild_route_is_admin_only(uni, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_TOKENS", "rob:tokR:reader,wendy:tokW:writer,ada:tokA:admin")
    client = TestClient(S.build_http_app())
    assert client.get("/api/v1/graph/rebuild",
                      headers={"Authorization": "Bearer tokR"}).json()["status"] == "never"
    for tok in ("tokR", "tokW"):
        r = client.post("/api/v1/graph/rebuild", headers={"Authorization": f"Bearer {tok}"},
                        json={})
        assert r.status_code == 403, tok
    r = client.post("/api/v1/graph/rebuild", headers={"Authorization": "Bearer tokA"}, json={})
    assert r.status_code == 200 and r.json()["documents"] == 0


def test_the_cli_rebuilds_inline(uni, capsys):
    from canongraph import cli
    S.ingest_file(_write(uni, "Pipeline.csv", PIPE))
    assert cli.main(["rebuild-graph", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "done" and out["documents"] == 1
