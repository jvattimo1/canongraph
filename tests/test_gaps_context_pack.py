"""2.1 gap 8: the context pack — a cited brief assembled deterministically by the engine, the same
over REST (`POST /v1/context_pack`) and MCP (`context_pack`), with trust on every fact and a
token budget."""
import asyncio

from starlette.testclient import TestClient

from canongraph.autonomy import engine
from tests.autonomy_fixtures import mem  # noqa: F401

DOCS = {
    "overview.md": "Maya Okonkwo is the Chief Executive Officer of Harbor Analytics. Daniel "
                   "Ferreira is the Chief Financial Officer. Kestrel Growth Partners is the buyer.",
    "minutes.md": "Maya Okonkwo presented the plan. Rachel Kim asked about Kestrel Growth "
                  "Partners and the timetable for diligence.",
}


def _load(S):
    engine.set_override(S, "entity", "person", "trust", "tester")
    for d, t in DOCS.items():
        S.ingest_document(d, t, source=d)


def test_the_pack_cites_every_fact_with_its_trust(mem):
    """DELIBERATE-BREAK (applied, failed, restored): `build` not copying the mention trust into
    `sources[].mentions` — the Names lines read "no graph fact" and the trust assert failed."""
    S = mem
    _load(S)
    out = TestClient(S.build_rest_app()).post(
        "/v1/context_pack", json={"question": "Who leads Harbor Analytics?"}).json()
    p, md = out["pack"], out["markdown"]
    assert p["sources"] and md.startswith("# Context pack — Who leads Harbor Analytics?")
    names = {m["name"]: m["trust"] for s in p["sources"] for m in s["mentions"]}
    assert names.get("Maya Okonkwo") in ("auto", "tentative", "confirmed"), names
    maya = next(f for f in p["facts"] if f["name"] == "Maya Okonkwo")
    assert maya["trust"] and maya["sources"]
    assert all(n in {s["n"] for s in p["sources"]} for f in p["facts"] for n in f["sources"])
    role = next(x for x in maya["properties"] if x["key"] == "role")
    assert role["value"] == "Chief Executive Officer" and role["trust"]
    assert "added automatically" in md or "tentative" in md
    assert p["answer"] is None and p["answer_reason"] == "local model off"   # no model: no answer


def test_the_budget_cuts_in_order_and_says_so(mem):
    S = mem
    _load(S)
    small = TestClient(S.build_rest_app()).post(
        "/v1/context_pack", json={"topic": "Kestrel Growth Partners", "max_tokens": 200,
                                  "format": "json"}).json()
    assert "markdown" not in small and small["format"] == "json"
    p = small["pack"]
    assert len(p["sources"]) >= 1 and p["cut"] and p["tokens"] <= 200 + 200   # one source always
    big = S.context_pack("Kestrel Growth Partners", max_tokens=8000)["pack"]
    assert len(big["sources"]) >= len(p["sources"]) and not big["cut"]


def test_rest_and_mcp_give_the_same_brief_and_it_is_deterministic(mem):
    S = mem
    _load(S)
    a = S.context_pack("Maya Okonkwo")["pack"]
    b = TestClient(S.build_rest_app()).post("/v1/context_pack",
                                            json={"topic": "Maya Okonkwo"}).json()["pack"]
    a.pop("generated_at"), b.pop("generated_at")
    assert a == b
    from tests.mcp_surface import assert_read_verb
    assert_read_verb("context_pack")


def test_a_model_answer_is_flagged_and_loses_sentences_whose_citations_were_cut(mem, monkeypatch):
    """With a local model the answer is included, labelled model-written, grounded sentences
    counted; a sentence citing a source the budget dropped is removed, never left dangling."""
    S = mem
    _load(S)
    real = S.answer

    def fake_answer(q, k=None):
        out = real(q, k)
        out["answer"] = {"model_id": "qwen", "insufficient": False, "sentences": [
            {"text": "Maya Okonkwo is the CEO.", "citations": [1], "grounded": True},
            {"text": "Rachel Kim asked about diligence.", "citations": [99], "grounded": True},
            {"text": "It is a good deal.", "citations": [1], "grounded": False}]}
        return out
    monkeypatch.setattr(S, "answer", fake_answer)
    p = S.context_pack("Maya Okonkwo", max_tokens=4000)
    a = p["pack"]["answer"]
    assert a["written_by"] == "local model" and a["dropped_for_budget"] == 1
    assert [s["text"] for s in a["sentences"]] == ["Maya Okonkwo is the CEO.", "It is a good deal."]
    assert "*(not backed by a cited passage)*" in p["markdown"]
    assert "written by the local model" in p["markdown"]


def test_bad_requests_are_400(mem):
    c = TestClient(mem.build_rest_app())
    assert c.post("/v1/context_pack", json={}).status_code == 400
    assert c.post("/v1/context_pack", json={"topic": "x", "format": "pdf"}).status_code == 400
    assert c.post("/v1/context_pack", json={"topic": "x", "max_tokens": -1}).status_code == 400
