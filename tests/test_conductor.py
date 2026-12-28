"""Phase 5b — the model in the box: the local model doing real work (canongraph/conductor/).

Every test talks to a REAL fake OpenAI-compatible server on a socket (the tests/test_llm.py
pattern) that answers by the JSON schema's NAME — `extract_fill`, `schema_design`,
`adjudicate_property_conflict`, `answer_synthesize` — so what is under test is the whole path:
the grammar we send, what we do with the answer, and what lands in the log. GLiNER2 is faked the
way tests/test_extraction_jobs.py fakes it.

The invariants pinned here (HANDOFF.md, "The Model in the Box"):
  * every model output becomes an EVENT (a proposal, or `proposal_advice`) and replay never calls
    the model;
  * the fast path never waits on it, and a model that dies mid-job files NOTHING;
  * with no endpoint everything degrades to today's behaviour;
  * the checker checks grounding, not quality — and flags rather than drops.
"""
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from starlette.testclient import TestClient

from canongraph import llm
from canongraph import server as S
from canongraph import spotter as SP
from canongraph.conductor import common, fill, jobs as CJ
from canongraph.conductor.answer import check_sentence

SHA = "b" * 64


# ── the fake llama-server ────────────────────────────────────────────────────────────────────

class FakeLLM:
    """Routes by `response_format.json_schema.name`. `handlers[name](body) -> dict` builds the
    answer; `die_after` = N shuts the socket after N answered requests (the model going away)."""

    def __init__(self):
        self.requests = []
        self.handlers = {}
        self.die_after = None
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"status": "ok"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                if fake.die_after is not None and len(fake.requests) >= fake.die_after:
                    # The model is gone: drop the connection without an answer.
                    self.close_connection = True
                    self.connection.close()
                    return
                fake.requests.append(body)
                name = body.get("response_format", {}).get("json_schema", {}).get("name")
                h = fake.handlers.get(name)
                out = h(body) if h else {}
                self._send(200, {"model": body.get("model"), "usage": {
                    "prompt_tokens": 10, "completion_tokens": 7},
                    "choices": [{"message": {"role": "assistant",
                                             "content": json.dumps(out)}}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def names(self):
        return [b.get("response_format", {}).get("json_schema", {}).get("name")
                for b in self.requests]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _passage(body) -> str:
    return body["messages"][-1]["content"].split("INPUTS:", 1)[-1]


def _prompt(body) -> str:
    return body["messages"][-1]["content"].split("INPUTS:", 1)[0]


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def fill_handler(body):
    """A well-behaved reader: for the entity asked about, the first sentence naming it and a
    `Chief ... Officer` phrase becomes a `role`; an allowed organization in the same sentence
    becomes `works_at`."""
    m = re.search(r"EXPLICITLY about (.+?) \((\w+)\)", _prompt(body))
    name = m.group(1)
    schema = body["response_format"]["json_schema"]["schema"]["properties"]
    out = {k: [] for k in schema}
    text = _passage(body)
    for s in _sentences(text):
        if name not in s:
            continue
        role = re.search(r"Chief \w+ Officer", s)
        if role and "properties" in out:
            out["properties"].append({"quote": s, "property": "role", "value": role.group(0)})
        if "relations" in out:
            items = schema["relations"]["items"]
            for alt in items.get("anyOf", [items]):
                for org in alt["properties"].get("to", {}).get("enum", []):
                    if org in s and alt["properties"].get("from", {}).get("enum") == [name]:
                        out["relations"].append({"quote": s, "from": name,
                                                 "rel": alt["properties"]["rel"]["enum"][0],
                                                 "to": org})
        break
    return out


# ── the fake GLiNER2 (tests/test_extraction_jobs.py's) ────────────────────────────────────────

def _span(text, surface, conf=0.99):
    i = text.index(surface)
    return {"text": surface, "start": i, "end": i + len(surface), "confidence": conf}


PEOPLE = ("Daniel Ferreira", "Samuel Ortega", "Maya Okonkwo")
ORGS = ("Harbor Analytics", "Cortland Freight", "Meridian Freight")


class FakeSpotter:
    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        return {"entities": {"person": [_span(text, p) for p in PEOPLE if p in text],
                             "organization": [_span(text, o) for o in ORGS if o in text]},
                "relation_extraction": {}}


# ── fixtures ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def fake():
    llm._reset_for_tests()
    f = FakeLLM()
    f.handlers["extract_fill"] = fill_handler
    yield f
    f.close()
    llm._reset_for_tests()


def _on(fake):
    llm.set_endpoint(fake.url, "k", "qwen3.5-4b-q4km", SHA)


def _client():
    os.environ["CG_AUTH_TOKEN"] = "t0k"
    return TestClient(S.build_http_app(), headers={"Authorization": "Bearer t0k"})


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_EXTRACTION_MODE", "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS",
              "CG_CONDUCTOR", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    SP._reset_for_tests()
    from canongraph import profile as P
    P.create_profile("cd", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("cd")
    S._reset_backend()
    monkeypatch.setenv("CG_AUTH_TOKEN", "t0k")
    yield S
    # RELEASE any pass the test left paused (tests/test_tier_schedule.py puts the model on
    # battery / running hot) and let it finish HERE, inside this test's memory home. Otherwise it
    # waited out these idle waits, was released by a later teardown, and ran while the process's
    # memory home was being restored — resolving its memory there and creating a `default` (the
    # sentinel home in tests/conftest.py caught it in 3 of 9 release-gate runs).
    from canongraph.conductor import schedule as _schedule
    _schedule._reset_for_tests()
    S.wait_for_extraction(30)
    CJ.wait_idle(30)
    S._reset_backend()
    SP._reset_for_tests()


@pytest.fixture()
def spotting(mem, monkeypatch):
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setattr(SP, "model", lambda: FakeSpotter())
    return mem


BOARD = ("Board minutes. Daniel Ferreira is the Chief Financial Officer of Harbor Analytics. "
         "Maya Okonkwo is the Chief Executive Officer of Harbor Analytics.")
CALL = ("Customer call. Samuel Ortega works at Meridian Freight. Samuel Ortega said invoices are "
        "handled by Daniel Ferreira, now the Chief Operating Officer of Harbor Analytics since "
        "the reorganisation in July.")


def _model_rows(S_, status="pending"):
    return [r for r in S_.list_proposals(status=status, limit=500)["proposals"]
            if r.get("basis") == common.BASIS_MODEL_EXTRACTED]


# ══ 0. llm.py additions ═════════════════════════════════════════════════════════════════════

def test_strict_decide_raises_when_the_model_is_gone_and_is_none_when_it_answers_badly(fake):
    """The distinction a job needs: gone -> fail the job; off-schema -> skip one question.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `if strict: raise` in `chat`'s
    transport branch made the dead-socket case return None, and a job would have filed the half
    of a document it had already read."""
    _on(fake)
    schema = {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"],
              "additionalProperties": False}
    fake.handlers["t_x"] = lambda b: {"y": 1}
    assert llm.decide("t.x", schema, "p", [], strict=True) is None      # answered, off-schema
    fake.die_after = 0
    with pytest.raises(llm.ModelUnavailable):
        llm.decide("t.x", schema, "p", [], strict=True, timeout=2)
    assert llm.decide("t.x", schema, "p", [], timeout=2) is None         # non-strict unchanged


def test_conforms_understands_anyof_and_const():
    alt = {"anyOf": [{"type": "object", "properties": {"rel": {"const": "a"}}},
                     {"type": "object", "properties": {"rel": {"enum": ["b"]}}}]}
    assert llm.conforms({"rel": "a"}, alt) and llm.conforms({"rel": "b"}, alt)
    assert not llm.conforms({"rel": "c"}, alt)


# ══ 1. locating a quote ════════════════════════════════════════════════════════════════════════

def test_a_quote_is_located_in_the_source_or_refused():
    """The model's quote is a CLAIM; the span is FOUND, and must slice the source.

    DELIBERATE-BREAK (applied, failed, restored): case-folding both sides of the exact `find` in
    `locate_quote` accepted `daniel ferreira is the` for `Daniel Ferreira is the` — a citation
    that does not match the source character for character."""
    text = "Intro.\nDaniel Ferreira is the\nChief Financial Officer.  Next line."
    a, b = common.locate_quote(text, "Daniel Ferreira is the Chief Financial Officer.")
    assert text[a:b] == "Daniel Ferreira is the\nChief Financial Officer."     # whitespace-only
    assert common.locate_quote(text, "Daniel Ferreira is the Chief Financial Officer") \
        is not None
    assert common.locate_quote(text, "daniel ferreira is the chief financial officer") is None
    assert common.locate_quote(text, "daniel ferreira is the") is None           # case altered
    assert common.locate_quote(text, "Daniel Ferreira is the CFO.") is None     # paraphrase
    assert common.locate_quote(text, "the") is None                              # too short
    sp = common.verified_span(text, "Chief Financial Officer")
    assert text[sp["start"]:sp["end"]] == "Chief Financial Officer"


# ══ 2. the grounding check ═══════════════════════════════════════════════════════════════════

PASSAGES = ["Harbor Analytics' ARR was $38.4M at the end of June 2026, growing 29% a year.",
            "Daniel Ferreira is the Chief Financial Officer and joined from Cortland Freight."]


def test_a_supported_sentence_is_grounded():
    r = check_sentence("Harbor's ARR was $38.4M, growing 29% a year.", [1], PASSAGES)
    assert r["grounded"] and r["issues"] == []


@pytest.mark.parametrize("sentence,cites,issue", [
    ("ARR was $41.0M at the end of June 2026.", [1], "unsupported_number:41"),
    ("ARR was $38.4M according to Kestrel.", [1], "unsupported_name:Kestrel"),
    ("Daniel Ferreira joined from Cortland Freight.", [], "no_citation"),
    ("Daniel Ferreira joined from Cortland Freight.", [7], "bad_citation:7"),
    ("Daniel Ferreira joined from Cortland Freight.", [1], "unsupported_name:Daniel"),
    ("The company expanded aggressively into European telematics distribution markets.", [1],
     "low_overlap"),
])
def test_an_unsupported_sentence_is_flagged_with_its_reason(sentence, cites, issue):
    """Numbers and names are checked EXACTLY against the cited passages only — citing the wrong
    passage for a true sentence is flagged too (row 5).

    DELIBERATE-BREAK (applied, failed, restored): checking against EVERY passage instead of the
    cited ones (`support = "\\n".join(passages)`) let row 5 through — a true sentence citing a
    passage that does not say it."""
    r = check_sentence(sentence, cites, PASSAGES)
    assert not r["grounded"]
    assert issue in r["issues"], r


def test_answer_with_no_model_returns_passages_and_says_why(mem):
    mem.ingest_document("b.md", BOARD, source="b.md")
    c = _client()
    r = c.post("/api/v1/answer", json={"query": "Who is the CFO?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] is None and body["reason"] == "local model off"
    assert body["passages"] and "Daniel Ferreira" in body["passages"][0]["text"]
    assert "search_ms" in body["timings"]


def test_answer_cites_passages_and_flags_the_ungrounded_sentence(mem, fake):
    """Flag, never drop: the fabricated sentence comes back WITH `grounded: false`."""
    mem.ingest_document("b.md", BOARD, source="b.md")
    _on(fake)
    fake.handlers["answer_synthesize"] = lambda b: {"insufficient": False, "sentences": [
        {"text": "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.",
         "citations": [1]},
        {"text": "He earns $900,000 a year.", "citations": [1]}]}
    body = _client().post(
        "/api/v1/answer", json={"query": "Who is the CFO?", "top_k": 3}).json()
    sents = body["answer"]["sentences"]
    assert [s["grounded"] for s in sents] == [True, False]
    assert "unsupported_number:900000" in sents[1]["issues"]
    assert body["answer"]["grounded_sentences"] == 1
    assert body["answer"]["model_id"] == "qwen3.5-4b-q4km"
    assert {"search_ms", "model_ms", "check_ms", "total_ms"} <= set(body["timings"])
    req = fake.requests[-1]
    # The citation grammar only offers passages that exist.
    items = req["response_format"]["json_schema"]["schema"]["properties"]["sentences"]["items"]
    assert items["properties"]["citations"]["items"]["enum"] == \
        list(range(1, len(body["passages"]) + 1))


# ══ 3. relation + property filling ═══════════════════════════════════════════════════════════

def _per_chunk(text, cid="c1", base=0, people=PEOPLE, orgs=ORGS):
    ents = [{**_span(text, p), "entity_type": "person", "basis": "extracted"}
            for p in people if p in text]
    ents += [{**_span(text, o), "entity_type": "organization", "basis": "extracted"}
             for o in orgs if o in text]
    return [({"chunk_id": cid, "text": text, "char_start": base}, {"entities": ents})]


def _topo():
    from canongraph.topology import load_topology
    return load_topology("topologies/tech-diligence.yaml")


def test_fill_keeps_only_quoted_findings_that_slice_the_source(fake):
    """What survives: a quote located in the chunk that CONTAINS what it proves. What does not:
    a paraphrased quote, a quote about something else, an endpoint of the wrong type, a value not
    in its quote.

    DELIBERATE-BREAK (applied, failed, restored): removing the `names_in(...) < 2` check let the
    `works_at Cortland Freight` relation through on a quote that never names Cortland Freight."""
    _on(fake)
    text = "Intro. Daniel Ferreira is the Chief Financial Officer of Harbor Analytics. " \
           "He joined from Cortland Freight."
    answers = {
        "Daniel Ferreira": {"properties": [
            {"quote": "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.",
             "property": "role", "value": "Chief Financial Officer"},
            {"quote": "Daniel Ferreira is the CFO of Harbor.", "property": "role",   # paraphrase
             "value": "CFO"},
            {"quote": "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.",
             "property": "role", "value": "Chief Operating Officer"}],             # not in quote
            "relations": [
            {"quote": "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.",
             "from": "Daniel Ferreira", "rel": "works_at", "to": "Harbor Analytics"},
            {"quote": "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.",
             "from": "Daniel Ferreira", "rel": "works_at", "to": "Cortland Freight"}]},
    }

    def handler(body):
        name = re.search(r"EXPLICITLY about (.+?) \(", _prompt(body)).group(1)
        want = body["response_format"]["json_schema"]["schema"]["properties"]
        return {k: (answers.get(name) or {}).get(k, []) for k in want}
    fake.handlers["extract_fill"] = handler
    items, rep = fill.plan_document("d.md", _per_chunk(text, base=100), _topo(), common.ask)
    kinds = sorted((i["change"]["kind"], json.dumps(i["change"], sort_keys=True)) for i in items)
    assert len(items) == 2, kinds
    rel = next(i for i in items if i["change"]["kind"] == "relationship")
    assert rel["change"]["to_key"] == "Harbor Analytics"
    prop = next(i for i in items if i["change"]["kind"] == "entity")
    assert prop["change"]["properties"] == {"role": "Chief Financial Officer",
                                            "name": "Daniel Ferreira"}
    ev = prop["evidence"][0]
    # Document-relative offsets (chunk base 100) that slice exactly the quoted sentence.
    assert ev["char_start"] == 100 + text.index("Daniel Ferreira is")
    assert (ev["char_end"] - ev["char_start"]) == len(
        "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.")
    for it in items:
        assert it["confidence"] is None
        assert it["extra"]["basis"] == "model_extracted"
        assert it["extra"]["model"]["model_id"] == "qwen3.5-4b-q4km"
        assert it["extra"]["model"]["model_sha256"] == SHA
        assert it["extra"]["model"]["input_ids"] == ["c1"]
    assert rep["dropped"] == {"quote_not_found": 1, "value_not_in_quote": 1,
                              "quote_missing_endpoint": 1}


def test_fill_grammar_offers_only_the_topologys_endpoint_types(fake):
    """The schema we send: one alternative per allowed relationship direction, the entity asked
    about at one end, entities of the declared type at the other; quote decoded first."""
    _on(fake)
    fill.plan_document("d.md", _per_chunk(BOARD), _topo(), common.ask)
    body = next(b for b in fake.requests if "about Daniel Ferreira" in _prompt(b))
    props = body["response_format"]["json_schema"]["schema"]["properties"]
    rel = props["relations"]["items"]
    alts = rel.get("anyOf", [rel])
    works = [a for a in alts if a["properties"]["rel"]["enum"] == ["works_at"]]
    assert works and works[0]["properties"]["from"]["enum"] == ["Daniel Ferreira"]
    assert works[0]["properties"]["to"]["enum"] == ["Harbor Analytics"]
    assert list(works[0]["properties"])[0] == "quote"
    assert props["properties"]["items"]["properties"]["property"]["enum"] == \
        ["role", "employer", "email"]


def test_fill_is_bounded_per_document(fake, monkeypatch):
    _on(fake)
    monkeypatch.setenv("CG_CONDUCTOR_MAX_QUESTIONS", "2")
    _items, rep = fill.plan_document("d.md", _per_chunk(BOARD + " " + CALL), _topo(), common.ask)
    assert rep["asked"] == 2 and rep["truncated"] == "max_questions"


def test_after_extraction_the_model_files_quoted_proposals_that_never_auto_accept(
        spotting, fake, monkeypatch):
    """The whole hook: ingest -> spotter proposals -> model pass -> proposals with basis
    `model_extracted`, pending even with the auto-accept bar at ZERO.

    DELIBERATE-BREAK (applied, failed, restored): passing the model's items with
    `confidence=1.0` instead of None auto-accepted the `works_at` edge into the graph under
    CG_AUTO_ACCEPT_MIN=0 — a 4B model's reading became a fact no human looked at."""
    monkeypatch.setenv("CG_AUTO_ACCEPT_MIN", "0")
    # CG 2.4: the engine's own prose patterns (canongraph/relpatterns.py) now read "Daniel
    # Ferreira, CFO of Harbor Analytics" deterministically, so the model's identical edge would
    # dedupe onto THAT proposal. This test is about the model pass's own filing — patterns off.
    monkeypatch.setenv("CG_REL_PATTERNS", "off")
    # CG 2.5: likewise the subject pass (canongraph/subject.py) files "X works_at <the subject>"
    # from the roles in the subject's own document — off, for the same reason.
    monkeypatch.setenv("CG_SUBJECT", "off")
    _on(fake)
    out = spotting.ingest_document("b.md", BOARD, source="b.md")
    assert out["extraction"] == {"status": "queued"}
    assert spotting.wait_for_extraction(30)
    doc = spotting.extraction_status("b.md")["documents"][0]
    assert doc["state"] == "done" and doc["conductor"]["state"] == "done", doc
    rows = _model_rows(spotting)
    assert rows, spotting.list_proposals(status=None)["proposals"]
    assert all(r["origin"] == "document_extraction" for r in rows)
    assert all(r["model_id"] == "qwen3.5-4b-q4km" for r in rows)
    assert all("local model qwen3.5-4b-q4km" in r["rationale"] for r in rows)
    edges = [r for r in rows if r["change"]["kind"] == "relationship"]
    assert {(e["change"]["from_key"], e["change"]["to_key"]) for e in edges} >= {
        ("Daniel Ferreira", "Harbor Analytics"), ("Maya Okonkwo", "Harbor Analytics")}
    assert not _model_rows(spotting, status="accepted")
    # The REST queue shows it too, with the quote.
    body = _client().get("/api/v1/proposals?limit=200").json()
    rrow = next(r for r in body["proposals"] if r["proposal_id"] == edges[0]["proposal_id"])
    assert rrow["basis"] == "model_extracted" and rrow["evidence"][0]["quote"]


def test_with_no_model_extraction_is_exactly_what_it_was(spotting, fake):
    out = spotting.ingest_document("b.md", BOARD, source="b.md")
    assert spotting.wait_for_extraction(30)
    doc = spotting.extraction_status("b.md")["documents"][0]
    assert doc["state"] == "done" and doc["conductor"]["state"] == "skipped"
    assert doc["conductor"]["reason"] == "local model off"
    assert not _model_rows(spotting, status=None) and fake.requests == []
    assert out["extraction"]["status"] == "queued"


def test_killing_the_model_mid_document_files_nothing_and_says_why(spotting, fake):
    """THE PHASE 5 GATE. The model answers one question and then the socket goes dead: the
    document's extraction (the spotter's proposals) is intact, the conductor pass is `failed`
    with the reason, and NOT ONE model proposal reached the log — the half it had read is
    discarded whole.

    DELIBERATE-BREAK (applied, failed, restored): planning with a NON-strict ask (`llm.decide`
    without `strict=True`, so a dead socket reads as "answered off-schema") let the pass finish
    and file the first answer's proposals after the model died — the partial events this gate
    forbids, under a conductor state of `done`."""
    _on(fake)
    fake.die_after = 1
    before = len(spotting._store().read_events()) if hasattr(spotting._store(), "read_events") \
        else None
    spotting.ingest_document("b.md", BOARD, source="b.md")
    assert spotting.wait_for_extraction(30)
    doc = spotting.extraction_status("b.md")["documents"][0]
    assert doc["state"] == "done" and doc["proposals"] >= 2           # the spotter's, intact
    assert doc["conductor"]["state"] == "failed"
    assert "local model off" in doc["conductor"]["reason"]
    assert len(fake.requests) == 1
    assert not _model_rows(spotting, status=None)
    kinds = [r["kind"] for r in spotting._store().query("SELECT kind FROM event_log")]
    assert "proposal_advice" not in kinds
    assert spotting.search("Chief Financial Officer", top_k=1)["passages"]
    del before


# ══ 4. adjudication (advisory) ═══════════════════════════════════════════════════════════════

def _advice_handler(body):
    a, b = _passage(body).split("[B]", 1)
    qa = next(s for s in _sentences(a) if "Officer" in s)
    qb = next(s for s in _sentences(b) if "Officer" in s)
    return {"verdict": "changed_over_time", "quote_a": qa, "quote_b": qb,
            "explanation": "B says the role changed after the reorganisation in July."}


def test_a_role_disagreement_gets_advice_that_decides_nothing(spotting, fake):
    """CFO in one document, COO in another: the model characterises it, the advice rides on both
    proposals as `advice`, and neither proposal's status moves.

    DELIBERATE-BREAK (applied, failed, restored): appending the advice as `proposal_resolved`
    (status accepted) instead of `proposal_advice` flipped the row to `accepted` and wrote the
    COO role into the graph — the 4B model deciding a disagreement."""
    _on(fake)
    fake.handlers["adjudicate_property_conflict"] = _advice_handler
    spotting.ingest_document("b.md", BOARD, source="b.md")
    spotting.ingest_document("c.md", CALL, source="c.md")
    assert spotting.wait_for_extraction(30)
    rows = [r for r in spotting.list_proposals(status="pending", limit=500)["proposals"]
            if r.get("advice") and r["change"].get("entity_key") == "Daniel Ferreira"]
    assert rows, "no advice attached"
    adv = rows[0]["advice"]
    assert adv["verdict"] == "changed_over_time" and adv["advisory"] is True
    assert adv["property"] == "role"
    assert {q["side"]: q["verified"] for q in adv["quotes"]} == {"a": True, "b": True}
    assert any("Chief Operating Officer" in (q["quote"] or "") for q in adv["quotes"])
    assert all(r["status"] == "pending" for r in rows)
    kinds = [r["kind"] for r in spotting._store().query("SELECT kind FROM event_log")]
    assert "proposal_advice" in kinds
    ent = spotting.describe_entity("Daniel Ferreira")
    assert (ent.get("properties") or {}).get("role") != "Chief Operating Officer"


def _cfo_accepted_coo_pending(spotting, fake):
    """The COO finding (c.md) is read FIRST and waits; the CFO value (b.md) reaches the graph
    AFTER it — the contest is formed by the later document, against the earlier pending finding.
    The model fills the roles but gives no advice (no adjudication handler: off-schema), so the
    contest is still unadvised when the documents' passes are over."""
    _on(fake)
    spotting.ingest_document("c.md", CALL, source="c.md")
    assert spotting.wait_for_extraction(30)
    spotting.ingest_document("b.md", BOARD, source="b.md")
    assert spotting.wait_for_extraction(30)
    pend = spotting.list_proposals(status="pending", limit=500)["proposals"]
    cfo = next(r for r in pend if r["change"].get("entity_key") == "Daniel Ferreira"
               and (r["change"].get("properties") or {}).get("role") == "Chief Financial Officer")
    CJ.wait_idle(30)
    spotting.accept_proposal(cfo["proposal_id"])
    coo = next(r for r in pend if r["change"].get("entity_key") == "Daniel Ferreira"
               and (r["change"].get("properties") or {}).get("role") == "Chief Operating Officer")
    return coo


def test_a_contest_formed_by_a_later_document_is_found_from_either_side(spotting, fake):
    """The per-document hook asks about contests "touching" that document. A contest whose
    PENDING side cites an earlier document and whose GRAPH side came from this one is such a
    contest — it used to be invisible to both documents' passes (the e2e corpus's CFO → COO
    conflict carried no advice in 4 of 4 --llm release-gate runs).

    DELIBERATE-BREAK (applied, failed, restored): reverting find_cases to check only the pending
    proposal's own evidence — b.md's pass found no case."""
    from canongraph.conductor import adjudicate as ADJ
    coo = _cfo_accepted_coo_pending(spotting, fake)
    by_b = ADJ.find_cases(spotting, doc_id="b.md")
    assert any(coo["proposal_id"] in c["proposal_ids"] for c in by_b), by_b
    assert any(coo["proposal_id"] in c["proposal_ids"] for c in ADJ.find_cases(spotting))


def test_the_batch_sweep_advises_every_open_contest(spotting, fake):
    """End of a batch: batch_adjudication characterises what no document's pass asked about."""
    coo = _cfo_accepted_coo_pending(spotting, fake)
    fake.handlers["adjudicate_property_conflict"] = _advice_handler
    rep = CJ.batch_adjudication(spotting)
    assert rep.get("advised", 0) >= 1, rep
    row = next(r for r in spotting.list_proposals(status="pending", limit=500)["proposals"]
               if r["proposal_id"] == coo["proposal_id"])
    assert (row.get("advice") or {}).get("verdict") == "changed_over_time"
    assert row["status"] == "pending"


def test_replay_reproduces_advice_and_model_proposals_without_asking_the_model(spotting, fake):
    """The log remembers; replay obeys it. Rebuild from the log: every model proposal and every
    advice is back, and the fake model received ZERO new requests.

    DELIBERATE-BREAK (applied, failed, restored): making the read side ASK for advice
    (`adjudicate.attach` calling `advise` over the open cases) instead of reading the recorded
    `proposal_advice` events sent new model requests after the rebuild."""
    _on(fake)
    fake.handlers["adjudicate_property_conflict"] = _advice_handler
    spotting.ingest_document("b.md", BOARD, source="b.md")
    spotting.ingest_document("c.md", CALL, source="c.md")
    assert spotting.wait_for_extraction(30)

    def snapshot():
        rows = spotting.list_proposals(status=None, limit=500)["proposals"]
        return sorted((r["proposal_id"], r["status"], r.get("basis"),
                       (r.get("advice") or {}).get("verdict")) for r in rows)
    before, asked = snapshot(), len(fake.requests)
    assert any(x[3] for x in before) and any(x[2] == "model_extracted" for x in before)
    llm.clear_endpoint()
    s = spotting._store()
    with s.write_lock():
        s.replay(floor=spotting._demote_floor())
    _on(fake)
    assert snapshot() == before
    assert len(fake.requests) == asked


def test_redacting_a_document_deletes_the_advice_that_quoted_it(spotting, fake):
    _on(fake)
    fake.handlers["adjudicate_property_conflict"] = _advice_handler
    spotting.ingest_document("b.md", BOARD, source="b.md")
    spotting.ingest_document("c.md", CALL, source="c.md")
    assert spotting.wait_for_extraction(30)
    q = "SELECT COUNT(*) AS n FROM event_log WHERE kind='proposal_advice'"
    assert spotting._store().query(q)[0]["n"] > 0
    spotting.redact("c.md")
    assert spotting._store().query(q)[0]["n"] == 0


# ══ 5. schema design ═════════════════════════════════════════════════════════════════════════

class GroundingSpotter(FakeSpotter):
    """Grounds `product` (Harbor Route) and nothing for `unicorn`."""

    def extract(self, text, schema, **kw):
        out = super().extract(text, schema, **kw)
        out["entities"]["product"] = [_span(text, "Harbor Route")] if "Harbor Route" in text \
            else []
        return out


DESIGN = {"types": [
    {"key": "Product", "label": "Product", "description": "A software product sold.",
     "identity_key": "name", "properties": ["name", "category"]},
    {"key": "unicorn", "label": "Unicorn", "description": "A mythical beast.",
     "identity_key": "name", "properties": ["name"]},
    {"key": "person", "label": "Person", "description": "A human.", "identity_key": "name",
     "properties": ["name", "role"]}],
    "relationships": [
        {"key": "sells", "from": "organization", "to": "product", "description": "Sells it."},
        {"key": "rides", "from": "person", "to": "unicorn", "description": "Rides it."}]}


def test_schema_design_files_grounded_schema_change_proposals_never_applied(
        mem, fake, monkeypatch):
    """Sample -> ask -> GROUND -> diff -> propose. `product` (attested) is proposed with its
    grounding and preview; `unicorn` (nothing in the documents) is dropped and reported; `person`
    (already declared) is not re-proposed; `rides` (an unattested endpoint) is not proposed; the
    topology is unchanged until a human accepts.

    DELIBERATE-BREAK (applied, failed, restored): skipping the `not c["attested"]` check filed
    `add_type unicorn` — a type nothing in the memory's documents contains."""
    monkeypatch.setattr(SP, "model", lambda: GroundingSpotter())
    monkeypatch.setattr(SP, "find_threshold", lambda: 0.5)
    mem.ingest_document("o.md", "Harbor Analytics sells Harbor Route to Meridian Freight. " * 8,
                        source="o.md")
    _on(fake)
    fake.handlers["schema_design"] = lambda b: DESIGN
    c = _client()
    r = c.post("/api/v1/conductor/schema", json={"mode": "design", "max_types": 5})
    assert r.status_code == 202, r.text
    jid = r.json()["job_id"]
    assert CJ.wait_idle(30)
    job = c.get(f"/api/v1/conductor/jobs?job_id={jid}").json()["job"]
    assert job["state"] == "done", job
    rep = job["report"]
    assert rep["unattested"] == ["unicorn"] and "person" in rep["already_declared"]
    rows = mem.list_proposals(origin="model", limit=50)["proposals"]
    ops = {(r["change"]["op"], r["change"]["params"].get("type") or r["change"]["params"].get(
        "key")) for r in rows}
    assert ops == {("add_type", "product"), ("add_relationship", "sells")}, ops
    prod = next(r for r in rows if r["change"]["op"] == "add_type")
    assert prod["change"]["grounding"]["attested"] and prod["change"]["grounding"]["support"] > 0
    assert "preview" in prod["change"]
    assert prod["basis"] == "model_proposed" and prod["status"] == "pending"
    assert prod["evidence"] and prod["evidence"][0]["doc_id"] == "o.md"
    assert "product" not in {e.key for e in S._topo().entities}
    listed = c.get("/api/v1/conductor/jobs").json()
    assert listed["jobs"][0]["job_id"] == jid and listed["model"]["configured"] is True


def test_schema_job_refuses_with_no_model_and_fails_cleanly_when_it_dies(mem, fake,
                                                                           monkeypatch):
    mem.ingest_document("o.md", "Harbor Analytics sells Harbor Route. " * 10, source="o.md")
    c = _client()
    r = c.post("/api/v1/conductor/schema", json={"mode": "design"})
    assert r.status_code == 409 and r.json()["reason"] == "local_model_off"
    _on(fake)
    fake.die_after = 0
    r = c.post("/api/v1/conductor/schema", json={"mode": "refine"})
    assert r.status_code == 202
    assert CJ.wait_idle(30)
    job = c.get(f"/api/v1/conductor/jobs?job_id={r.json()['job_id']}").json()["job"]
    assert job["state"] == "failed" and "local model off" in job["reason"]
    assert not mem.list_proposals(origin="model", status=None)["proposals"]
    assert c.post("/api/v1/conductor/schema", json={"mode": "bogus"}).status_code == 400


def test_conductor_is_off_the_mcp_surface_but_still_works(mem, fake):
    """Phase 2 retired `conductor` from MCP (the app drives it over REST /v1/conductor/*); the verb
    itself is unchanged and still gated at the call."""
    from tests.mcp_surface import assert_read_verb, full_surface, tool_map
    assert_read_verb("answer")         # cg54: a run_script binding on the lean surface
    with full_surface() as tools:
        assert "conductor" not in tools
    assert "conductor" not in tool_map()
    assert S.conductor("schema")["state"] == "skipped"          # no model: nothing queued
    _on(fake)
    st = S.conductor("status")
    assert st["model"]["configured"] is True and st["jobs"] == []

# ══ 6. the opt-in real model ═════════════════════════════════════════════════════════════════

@pytest.mark.skipif(os.getenv("CG_TEST_REAL_LLM") != "1" or not os.getenv("CG_TEST_LLM_URL"),
                    reason="opt-in: CG_TEST_REAL_LLM=1 CG_TEST_LLM_URL=http://127.0.0.1:<port> "
                           "CG_TEST_LLM_KEY=<key> with a real llama-server running Qwen3.5-4B")
def test_real_model_answers_with_grounded_citations_and_fills_a_quoted_role(mem):
    llm._reset_for_tests()
    llm.set_endpoint(os.environ["CG_TEST_LLM_URL"], os.getenv("CG_TEST_LLM_KEY", "k"),
                     "qwen3.5-4b-q4km", None)
    try:
        mem.ingest_document("b.md", BOARD, source="b.md")
        from canongraph.conductor.answer import answer
        a = answer("Who is the Chief Financial Officer?", 3,
                   search_fn=lambda q, k: S.search(q, k))
        assert a["answer"] is not None, a.get("reason")
        assert a["answer"]["grounded_sentences"] >= 1
        assert any("Daniel Ferreira" in s["text"] for s in a["answer"]["sentences"])
        items, rep = fill.plan_document("b.md", _per_chunk(BOARD), _topo(), common.ask)
        roles = [i["change"]["properties"].get("role") for i in items
                 if i["change"]["kind"] == "entity"]
        assert "Chief Financial Officer" in roles, (items, rep)
    finally:
        llm._reset_for_tests()
