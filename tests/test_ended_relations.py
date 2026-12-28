"""CG 2.7: ended relationships are history — excluded from "current" statements in answers and
context packs, included as history when the question asks about the past."""
import pytest

from canongraph import context_pack as CP


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("e", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("e")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
                 "payload": {"properties": {"name": "Dana Reyes"}}},
                {"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
                 "payload": {"properties": {"name": "Harbor Analytics"}}}])
    yield Srv
    Srv._reset_backend()


OLD = ("Harbor Analytics — team\nJanuary 2025\n\nDana Reyes works at Harbor Analytics as the "
       "Chief Financial Officer.")
NEW = ("Harbor Analytics — people update\nMarch 2026\n\nDana Reyes, former CFO of Harbor "
       "Analytics, now advises other companies.")


def _edge(S, doc, text_hint):
    p = next(p for p in S.search("Dana Reyes Harbor Analytics " + text_hint, 5)["passages"]
             if p["doc_id"] == doc)
    pr = S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person",
        "from_key": "Dana Reyes", "to_type": "organization", "to_key": "Harbor Analytics"},
        evidence=[{"chunk_id": p["chunk_id"], "doc_id": doc, "char_start": p["char_start"],
                   "char_end": p["char_end"]}])
    S.accept_proposal(pr["proposal_id"], actor="joe")


def test_an_older_passage_stating_an_ended_relation_is_labelled(S):
    """DELIBERATE-BREAK (applied, failed, restored): `relations.annotate_passages` a no-op — the
    2025 passage carried no `ended` and the first assert failed."""
    S.ingest_document("old.md", OLD, source="old.md")
    S.ingest_document("new.md", NEW, source="new.md")
    _edge(S, "old.md", "Chief Financial Officer")
    _edge(S, "new.md", "former CFO")
    ps = {p["doc_id"]: p for p in S.search("Where does Dana Reyes work?", 5)["passages"]}
    assert ps["old.md"]["ended"][0]["to"] == "Harbor Analytics"
    assert ps["old.md"]["ended"][0]["text"] == "former"
    assert not ps["new.md"].get("ended")               # it says so itself
    from canongraph.conductor.answer import _dated
    assert "no longer current: Dana Reyes works at Harbor Analytics — ended (former · as of " \
        "Mar 2026)" in _dated(ps["old.md"])


def test_the_pack_never_lists_an_ended_relation_as_current(S):
    S.ingest_document("old.md", OLD, source="old.md")
    S.ingest_document("new.md", NEW, source="new.md")
    _edge(S, "old.md", "Chief Financial Officer")
    _edge(S, "new.md", "former CFO")
    pack = CP.build(S, "Dana Reyes", max_tokens=6000)
    f = next(f for f in pack["facts"] if f["name"] == "Dana Reyes")
    assert not f["related"] and f["former"][0]["name"] == "Harbor Analytics"
    md = CP.render_markdown(pack)
    assert "related: works at Harbor Analytics" not in md and "formerly" not in md
    assert "⚠ no longer current: Dana Reyes works at Harbor Analytics" in md
    # asked about the past: included, as history
    md = CP.render_markdown(CP.build(S, "Where did Dana Reyes previously work?", max_tokens=6000))
    assert "formerly (history, no longer current): works at Harbor Analytics (former" in md
