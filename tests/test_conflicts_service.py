"""Conflicts (2.3): detectors end to end, resolutions + reliability, consistency, `disputed`,
REST and the upgraded MCP `contradictions` tool."""
import pytest
from starlette.testclient import TestClient

from canongraph.conflicts import service


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("c", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("c")
    Srv._reset_backend()
    Srv.ingest([_org("Acme Corp"), _org("Globex"), _org("Initech"),
                {"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
                 "payload": {"properties": {"name": "Dana Reyes"}}}])
    yield Srv
    Srv._reset_backend()


def _org(name):
    return {"kind": "entity", "entity_type": "organization", "entity_key": name,
            "payload": {"properties": {"name": name}}}


A = ("# Acme Corp overview, March 2026\n\nAcme Corp reported ARR of $38.4M. Revenue in FY2025 "
     "was $30M. Acme Corp has 214 employees.")
# CG 2.7: B covers Q1 2026, which OVERLAPS A's March 2026 — the same period, so the two ARR figures
# stay a conflict under the recency rule (docdates/recency.py); two months apart they would be an
# update (tests/test_recency.py).
B = ("# Acme Corp board pack, Q1 2026\n\nARR is $41.0M. Revenue in FY2025 was $30.2M. Net "
     "revenue in FY2025 was $27M. The company employs about 220 people.")


def _verdicts(S):
    return {(c["aspect"], tuple(sorted(sd["value"] for sd in c["sides"]))): c["verdict"]
            for c in service.index(S)["conflicts"]}


def test_numbers_are_compared_with_tolerance_and_scope(S):
    """ARR 38.4M vs 41.0M, same scope, overlapping document dates -> conflict; FY2025 revenue $30M vs
    $30.2M -> rounding; net vs unqualified revenue -> different_scope; 214 vs about 220 ->
    rounding (the approximation)."""
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    v = _verdicts(S)
    assert v[("arr", ("$38.4M", "$41.0M"))] == "conflict"
    assert v[("revenue", ("$30.2M", "$30M"))] == "rounding"
    assert v[("revenue", ("$27M", "$30M"))] == "different_scope"
    assert v[("headcount", ("214", "about 220"))] == "rounding"


def test_exclusive_relationships_two_current_targets_conflict(S):
    """works_at is exclusive: two current employers conflict; one stated as past is a change.

    DELIBERATE-BREAK (applied, failed, restored): `relations` ignoring the past markers — the
    "joined from" pair read `conflict` and the change assert failed."""
    for d, t in (("x.md", "Dana Reyes works at Acme Corp as head of sales."),
                 ("y.md", "Dana Reyes works at Globex, leading its data team."),
                 ("z.md", "Dana Reyes joined Initech from Globex in 2024.")):
        S.ingest_document(d, t, source=d)
    for d, org in (("x.md", "Acme Corp"), ("y.md", "Globex"), ("z.md", "Globex")):
        p = next(p for p in S.search("Dana Reyes " + org, top_k=5)["passages"]
                 if p["doc_id"] == d)
        S.propose(origin="document_extraction", change={
            "kind": "relationship", "rel_key": "works_at", "from_type": "person",
            "from_key": "Dana Reyes", "to_type": "organization", "to_key": org},
            evidence=[{"chunk_id": p["chunk_id"], "doc_id": d, "char_start": p["char_start"],
                       "char_end": p["char_end"]}])
    rel = [c for c in service.index(S)["conflicts"] if c["detector"] == "relation"]
    by = {tuple(sorted((sd["value"], sd["doc_id"]) for sd in c["sides"])): c["verdict"]
          for c in rel}
    assert by[(("Acme Corp", "x.md"), ("Globex", "y.md"))] == "conflict"
    assert by[(("Acme Corp", "x.md"), ("Globex", "z.md"))] == "change_over_time"


def test_a_table_is_compared_with_prose(S, tmp_path):
    (tmp_path / "rev.csv").write_text("customer,arr_usd\nGlobex,1240000\nInitech,860000\n")
    S.ingest_file(str(tmp_path / "rev.csv"))
    S.ingest_document("p.md", "# Customer review, 2026\n\nGlobex ARR is $1.5M.", source="p.md")
    got = [c for c in service.index(S)["conflicts"] if c["detector"] == "table"]
    assert got and got[0]["verdict"] == "conflict", got
    cell = next(sd for sd in got[0]["sides"] if sd["source_kind"] == "table")
    assert cell["cell"]["column"] == "arr_usd"


def test_resolve_feeds_reliability_is_undoable_and_replays(S):
    """`source_outdated` lowers that document's reliability (and demotes its passages); undo
    restores exactly; a rebuild changes nothing.

    DELIBERATE-BREAK (applied, failed, restored): `Reliability` ignoring source_outdated — the
    a.md weight stayed 1.0 and the reliability assert failed."""
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    c = next(c for c in service.index(S)["conflicts"] if c["aspect"] == "arr")
    old_side = next(i for i, sd in enumerate(c["sides"]) if sd["doc_id"] == "a.md")
    client = TestClient(S.build_rest_app())
    r = client.post("/v1/conflicts/resolve", json={"id": c["id"], "resolution":
                                                   "source_outdated", "outdated": old_side})
    assert r.status_code == 200, r.text
    rel = client.get("/v1/reliability").json()["documents"]
    a = next(d for d in rel if d["doc_id"] == "a.md")
    assert a["contradicted"] == 1 and a["weight"] < 1.0
    assert service.index(S)["by_id"][c["id"]]["status"] == "resolved"
    assert client.get("/v1/conflicts").json()["total"] == 0          # resolved: out of the list
    S._projector().rebuild_from_log(floor=S._demote_floor())
    assert service.index(S)["by_id"][c["id"]]["status"] == "resolved"
    assert client.post("/v1/conflicts/undo", json={"id": c["id"]}).status_code == 200
    assert service.index(S)["by_id"][c["id"]]["status"] == "open"
    assert client.get("/v1/reliability").json()["documents"] == []


def test_pick_writes_the_kept_graph_value_and_undo_removes_it(S):
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
               "payload": {"properties": {"name": "Dana Reyes", "role": "CFO"}}}])
    S.ingest_document("r1.md", "Dana Reyes is the CFO.", source="r1.md")
    S.ingest_document("r2.md", "Dana Reyes is the COO.", source="r2.md")
    for d, role in (("r1.md", "CFO"), ("r2.md", "COO")):
        p = next(p for p in S.search("Dana Reyes " + role, top_k=5)["passages"]
                 if p["doc_id"] == d)
        S.propose(origin="document_extraction", change={
            "kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
            "properties": {"name": "Dana Reyes", "role": role}},
            evidence=[{"chunk_id": p["chunk_id"], "doc_id": d, "char_start": p["char_start"],
                       "char_end": p["char_end"]}])
    c = next(c for c in service.index(S)["conflicts"] if c["aspect"] == "role")
    coo = next(i for i, sd in enumerate(c["sides"]) if sd["value"] == "COO")
    out = service.resolve(S, c["id"], "pick", "joe", pick=coo)
    assert out["wrote_fact"] and S.describe_entity("Dana Reyes")["properties"]["role"] == "COO"
    service.undo(S, c["id"], "joe")
    assert S.describe_entity("Dana Reyes")["properties"]["role"] == "CFO"


def test_consistency_report_and_activity(S):
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    rep = TestClient(S.build_rest_app()).get("/v1/documents/b.md/consistency").json()
    assert rep["disagrees"] == 1 and "disagrees with 1 thing" in rep["summary"]
    service.report_consistency(S, "b.md")
    top = TestClient(S.build_rest_app()).get("/v1/activity").json()["entries"][0]
    assert top["kind"] == "consistency" and "disagrees with 1 thing you already know" in \
        top["title"]


def test_passages_and_packs_carry_disputed(S):
    """DELIBERATE-BREAK (applied, failed, restored): `search` without `annotate_passages` — no
    passage carried `disputed` and the first assert failed."""
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    ps = S.search("Acme Corp ARR", top_k=5)["passages"]
    d = [p for p in ps if p.get("disputed")]
    assert d and d[0]["disputed"][0]["other_side"]["value"] in ("$38.4M", "$41.0M")
    md = S.context_pack("Acme Corp ARR")["markdown"]
    assert "⚠ disputed" in md


def test_the_mcp_contradictions_tool_keeps_its_shape_and_adds_conflicts(S):
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    out = S.contradictions()
    assert {"contradictions", "watched", "notice"} <= set(out)
    assert any(c["aspect"] == "arr" for c in out["conflicts"])


def test_conflicts_route_filters_and_validates(S):
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    c = TestClient(S.build_rest_app())
    body = c.get("/v1/conflicts").json()
    assert body["total"] == 1 and body["groups"][0]["entity"] == "Acme Corp"
    assert c.get("/v1/conflicts?verdict=rounding").json()["total"] == 2
    assert c.get("/v1/conflicts?verdict=nope").status_code == 400
    assert c.get("/v1/conflicts?min_materiality=0.99").json()["total"] == 0
    assert c.post("/v1/conflicts/resolve", json={"id": "cf:none", "resolution": "pick",
                                                 "pick": 0}).status_code == 400


def test_text_level_contradictions_need_the_model_and_are_recorded(S, monkeypatch):
    """Two passages about the same entity that never became comparable facts: with no model,
    nothing; with the model (fake: p(A) = 0.9), one recorded `text_conflict_scored` event and one
    `text` conflict — replayed from the event, the model never asked twice.

    DELIBERATE-BREAK (applied, failed, restored): `score_pairs` not skipping pairs already
    judged — the second pass asked the model again and the request-count assert failed."""
    import math
    from canongraph import llm
    from canongraph.conflicts import text as TX
    from tests.test_llm_score import FakeLogprobs
    S.ingest_document("m1.md", "The Acme Corp platform migration to the new cloud finished in "
                      "March and every customer now runs on it.", source="m1.md")
    S.ingest_document("m2.md", "The Acme Corp platform migration to the new cloud is still "
                      "underway and most customers remain on the old stack.", source="m2.md")
    assert TX.score_pairs(S)["ran"] is False
    assert not [c for c in service.index(S)["conflicts"] if c["detector"] == "text"]
    llm._reset_for_tests()
    fake = FakeLogprobs()
    fake.top = [{"id": 32, "token": "A", "logprob": math.log(0.9)},
                {"id": 33, "token": "B", "logprob": math.log(0.05)},
                {"id": 34, "token": "C", "logprob": math.log(0.05)}]
    try:
        llm.set_endpoint(fake.url, "k", "qwen3.5-4b-q4km", "a" * 64)
        assert TX.score_pairs(S)["scored"] == 1
        n = len([r for r in fake.requests if r[0] == "/v1/chat/completions"])
        assert TX.score_pairs(S)["scored"] == 0
        assert len([r for r in fake.requests if r[0] == "/v1/chat/completions"]) == n
    finally:
        fake.close()
        llm._reset_for_tests()
    (c,) = [c for c in service.index(S)["conflicts"] if c["detector"] == "text"]
    assert c["verdict"] == "conflict" and "local model" in c["reason"]
    assert {sd["doc_id"] for sd in c["sides"]} == {"m1.md", "m2.md"}


def test_an_entity_in_thousands_of_sentences_gives_a_bounded_number_of_pairs():
    """cg92: the pair builder took every pair of sentences per entity (247 million on a
    500-document memory). Each entity now gives at most PER_ENTITY sentences, every document
    still represented."""
    from canongraph.conflicts import text as TX
    ss = [{"doc_id": f"d{i % 7}", "start": i, "end": i + 1, "text": f"s{i}"} for i in range(5000)]
    got = TX._spread(ss, TX.PER_ENTITY)
    assert len(got) == TX.PER_ENTITY
    assert {x["doc_id"] for x in got} == {f"d{i}" for i in range(7)}
    assert TX._spread(ss[:10], TX.PER_ENTITY) == ss[:10]          # a small entity is untouched
    assert TX._spread(ss, TX.PER_ENTITY) == got                   # the same pick every time


def test_a_documents_own_defined_term_is_not_one_thing_across_documents():
    """cg92: two contracts each call themselves "this Agreement"; their dates do not disagree."""
    from canongraph.conflicts import classify as K
    for name in ("this Agreement", "This Agreement", "the Company", "Customer", "Services",
                 "such Party", "The Statement of Work", "the Effective Date"):
        assert K.relative_name(name), name
    for name in ("Acme Corp", "The Home Depot", "Harbor Foods", "Agreement Analytics Ltd",
                 "Company Nurse", "Service Corporation International", ""):
        assert not K.relative_name(name), name
    found = [
        {"verdict": "conflict", "entity": "this Agreement", "detector": "property",
         "sides": [{"doc_id": "a.pdf"}, {"doc_id": "b.pdf"}]},
        {"verdict": "conflict", "entity": "Acme Corp", "detector": "property",
         "sides": [{"doc_id": "a.pdf"}, {"doc_id": "b.pdf"}]},
        {"verdict": "conflict", "entity": "this Agreement", "detector": "property",
         "sides": [{"doc_id": "a.pdf"}, {"doc_id": "a.pdf"}]},          # one document: its own term
        {"verdict": "conflict", "entity": "the Company", "detector": "reading",
         "sides": [{"doc_id": "a.pdf"}, {"doc_id": "b.pdf"}]}]          # a model read both sides
    assert K.relative_name_pass(found) == 1
    assert found[0]["auto"] and found[0]["klass"] == "different_basis" \
        and found[0]["klass_code"] == "relative_name"
    assert not any(c.get("auto") for c in found[1:])
