"""The reading map: things, their other names and quotes, links, noise — only what is quoted holds."""
import itertools
import json
import time

from canongraph import reading as RD, readmap as RM
from tests.test_reading import ANSWER, S, on  # noqa: F401 - S is the shared memory fixture

MAP = {
    "things": [
        {"name": "Omega Mills", "type": "organization", "aliases": ["Omega Mills Ltd", "Omega Mills"],
         "from_list": ["omega mills ltd", "not a hint"],
         "in": [{"doc": "supply.txt", "quote": "Omega Mills Ltd"},
                {"doc": "playbook.txt", "quote": "Separation playbook for Omega Mills"}],
         "about": "The business being separated."},
        {"name": "Pell Foods", "type": "company", "aliases": [],
         "in": [{"doc": "supply.txt", "quote": "Pell Foods"},
                {"doc": "playbook.txt", "quote": "Pell Foods will keep supplying"}],
         "about": "The supplier."},
        {"name": "Ghost Co", "in": [{"doc": "office.txt", "quote": "a sentence that is not there"}]}],
    "links": [{"a": "Pell Foods", "b": "Omega Mills", "kind": "provides",
               "statement": "Pell Foods supplies Omega Mills.",
               "evidence": [{"doc": "supply.txt", "quote": "Supply agreement between Omega Mills Ltd and Pell Foods"}]},
              {"a": "Pell Foods", "b": "Ghost Co", "kind": "uses", "statement": "Unquoted.", "evidence": []}],
    "noise": ["canteen", "invented name"]}


def _read(S, monkeypatch, answers=None):
    calls = on(S, monkeypatch, answers or [ANSWER, ANSWER, MAP])
    rep = RD.run(S)
    assert rep["ran"]
    return rep, calls


def test_a_read_maps_what_the_documents_are_about_and_keeps_only_quoted_things(S, monkeypatch):
    rep, _ = _read(S, monkeypatch)
    m = RM.current_map(S)
    names = {t["name"] for t in m["things"]}
    assert names == {"Omega Mills", "Pell Foods"} and rep["things"] == 2     # Ghost Co quoted nothing real
    omega = next(t for t in m["things"] if t["name"] == "Omega Mills")
    assert {e["doc"] for e in omega["in"]} == {"supply.txt", "playbook.txt"}
    assert omega["aliases"] == ["Omega Mills Ltd"]                           # its own name is not an alias
    pell = next(t for t in m["things"] if t["name"] == "Pell Foods")
    assert pell["type"] == "other"                                           # an unknown type is not trusted
    assert [(x["a"], x["b"], x["kind"]) for x in m["links"]] == [("Pell Foods", "Omega Mills", "provides")]


def test_hints_and_noise_are_only_the_taggers_own_names(S):
    docs = [d for d in RD.documents(S) if d["doc_id"] in ("supply.txt", "playbook.txt", "office.txt")]
    hints = {"supply.txt": [("omega mills ltd", "organization", 3)], "office.txt": [("canteen", "product", 2)]}
    got, dropped = RM.check_map(MAP, docs, hints)
    omega = next(t for t in got["things"] if t["name"] == "Omega Mills")
    assert omega["from_list"] == ["omega mills ltd"]
    assert got["noise"] == ["canteen"]
    assert dropped == 2                                                       # Ghost Co and the unquoted link
    p = RM.map_prompt(docs, hints, [{"name": "Omega Mills", "aliases": ["Omega"]}])
    assert '<hints doc="supply.txt">' in p and "omega mills ltd (organization, 3x)" in p
    assert "Omega Mills (also Omega)" in p                                    # known names are reused


def test_search_names_the_thing_asked_about_with_the_documents_it_is_in(S, monkeypatch):
    _read(S, monkeypatch)
    from canongraph import slim
    out = slim.search("What do we know about Pell Foods?", fresh=True)
    assert "about Pell Foods: The supplier. — in 2 documents" in out
    assert RM.notes_for(S, "the canteen menu", []) == []                      # nothing named: no note


def test_other_names_join_the_glossary_only_where_a_document_writes_them(S, monkeypatch):
    _read(S, monkeypatch)
    pairs = {(a, b) for a, b, _d in RD.names(S)}
    assert ("Omega Mills", "Omega Mills Ltd") in pairs


def test_a_changed_document_drops_its_entries_until_it_is_mapped_again(S, monkeypatch, tmp_path):
    _read(S, monkeypatch)
    p = tmp_path / "playbook.txt"
    p.write_text("Separation playbook, rewritten. Nothing about suppliers now. " * 5)
    S.ingest_file(str(p))
    omega = next(t for t in RM.current_map(S)["things"] if t["name"] == "Omega Mills")
    assert {e["doc"] for e in omega["in"]} == {"supply.txt"}


def test_a_map_that_fails_leaves_the_links_recorded(S, monkeypatch):
    RD.save_settings(S, engine="claude")
    replies = itertools.chain([json.dumps(ANSWER)] * 3, itertools.repeat("not json at all"))
    monkeypatch.setattr(RD, "CALLER", lambda p, m, b: (next(replies), {"cost_usd": 0.1}))
    rep = RD.run(S)
    assert rep["ran"] and rep["relations"] == 1 and rep["things"] == 0
    last = RD.latest(S)
    assert "no usable answer" in last["map"]["skipped"]
    assert last["outcome"] == "incomplete" and last["progress"]["map_remaining"] == last["progress"]["documents"] > 0


def test_the_graph_shows_mapped_things_and_reuses_the_taggers_node(S, monkeypatch):
    _read(S, monkeypatch)
    from canongraph import viewer, edge_inspect
    store = S._store()
    g = viewer.graph_base(store, annotate_store=store)
    read = {(e["from"], e["to"], e["rel"]) for e in g["edges"] if e["kind"] == "read"}
    assert ("doc::supply.txt", "read::pell foods", "discusses") in read
    assert ("read::pell foods", "read::omega mills", "provides") in read
    assert g["nodes"]["read::omega mills"]["props"]["also called (reading)"] == "Omega Mills Ltd"
    # a refresh strips and re-lays the map: nothing doubles, nothing is left behind
    nodes = dict(g["nodes"])
    again = viewer.strip_doc_layer(nodes, list(g["edges"]))
    assert not any(i.startswith("read::") for i in nodes)
    viewer.apply_doc_layer(store, nodes, again)
    assert sum(e["kind"] == "read" for e in again) == sum(e["kind"] == "read" for e in g["edges"])
    # the inspector quotes the document; the panel lists where the thing is discussed
    q = lambda s, spans, cap=0: [dict(x) for x in spans]   # noqa: E731
    body = edge_inspect.edge(store, "read", "doc::playbook.txt", "read::pell foods", "discusses", q)
    assert body["found"] and body["note"] == "The supplier."
    assert [x["quote"] for x in body["sources"]] == ["Pell Foods will keep supplying"]
    link = edge_inspect.edge(store, "read", "read::pell foods", "read::omega mills", "provides", q)
    assert link["found"] and "supplies" in link["note"] and link["from"]["name"] == "Pell Foods"
    d = RM.dossier(S, "read::omega mills")
    assert d["found"] and {e["doc_id"] for e in d["evidence"]} == {"supply.txt", "playbook.txt"}
    assert d["neighbors"][0]["name"] == "Pell Foods"


def test_a_thing_takes_over_the_taggers_best_node_and_marks_the_rest(S, monkeypatch):
    _read(S, monkeypatch)
    nodes = {"e1": {"id": "e1", "type": "organization", "label": "Omega Mills Ltd", "props": {}, "degree": 0},
             "e2": {"id": "e2", "type": "product", "label": "omega mills", "props": {}, "degree": 0},
             "e3": {"id": "e3", "type": "product", "label": "Canteen", "props": {}, "degree": 0},
             "doc::supply.txt": {"id": "doc::supply.txt", "type": "document", "label": "supply.txt", "props": {}, "degree": 0}}
    edges = [{"from": "doc::supply.txt", "to": "e1", "kind": "mention", "rel": "mentions"}]
    m = RM.current_map(S)
    monkeypatch.setattr(RM, "_cached", lambda S_: {**m, "noise": ["canteen"]})   # only tagger names are noise
    RM.overlay(S, nodes, edges, "doc::")
    assert nodes["e1"]["props"]["about (reading)"] == "The business being separated."
    assert nodes["e2"]["props"]["same as (reading)"] == "Omega Mills"
    assert nodes["e3"]["props"]["noise (reading)"] is True
    assert "read::omega mills" not in nodes                                   # reused, not duplicated
    assert ("doc::supply.txt", "e1", "discusses") in {(e["from"], e["to"], e["rel"]) for e in edges if e["kind"] == "read"}
    RM.strip_overlay(nodes)
    assert all(not n["props"] for n in nodes.values())


def test_the_side_panel_opens_a_thing_only_reading_knows(S, monkeypatch):
    _read(S, monkeypatch)
    from urllib.parse import quote
    from starlette.testclient import TestClient
    c = TestClient(S.build_rest_app())
    r = c.get("/v1/entity/" + quote("read::pell foods", safe=""))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["name"] == "Pell Foods" and d["properties"]["about (reading)"] == "The supplier."
    assert {e["doc_id"] for e in d["evidence"]} == {"supply.txt", "playbook.txt"}
    e = c.get("/v1/graph/edge", params={"kind": "read", "from": "doc::supply.txt", "to": "read::pell foods",
                                         "rel": "discusses"})
    assert e.status_code == 200 and e.json()["sources"][0]["quote"] == "Pell Foods"


def test_documents_read_before_the_map_are_mapped_on_their_own_without_touching_links(S, monkeypatch):
    RD.save_settings(S, engine="claude")
    replies = itertools.chain([json.dumps(ANSWER), json.dumps(ANSWER)], itertools.repeat("not json at all"))
    monkeypatch.setattr(RD, "CALLER", lambda p, m, b: (next(replies), {"cost_usd": 0.1}))
    RD.run(S)                                                    # read, but the map failed
    before = RD.current(S)
    calls = on(S, monkeypatch, [MAP])
    RD._WATCH.clear()
    t = time.time() + RD.BACKOFF_S + 10          # a run that skipped a piece waits an hour before the next
    assert RD.due(S, now=t) is False and RD.due(S, now=t + RD.QUIET_S + 1) is True   # unmapped: due
    rep = RD.run(S)
    assert rep["ran"] and rep["route"] == "map" and rep["things"] == 2 and len(calls) == 2
    assert "mapping what these documents are about" in calls[0]["prompt"]
    assert RD.current(S) == before                               # the links are as they were
    assert RD.run(S)["reason"] == "nothing changed since the last read"
