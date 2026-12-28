"""G1: carve-out prose events (P1 pattern: closed fields, verbatim quotes, verifier). Synthetic
text and names only; no model is called (scripted callers)."""
import json
import os
import re

import pytest

from canongraph import prose_events as PE
from canongraph import querytool as Q
from canongraph.topology import Topology

MEMO = """Separation workstream notes - week 6

- The shared ledger service will be needed from the parent for 12 months under a TSA at 45k per month, provided by Parent Co.
- The order platform depends on the parent's identity directory.
- The Harbour licence needs consent from Vendor Z before it can transfer to the new owner.
- Day 1 we need a working payroll interface to the payroll system.
- Decision: replicate the data warehouse because the parent's instance cannot be split.
"""
NAME = "separation_notes.md"

SCRIPT = {NAME: [
    {"type": "tsa_requirement_identified",
     "service": {"v": "shared ledger service", "q": "The shared ledger service will be needed from the parent for 12 months under a TSA at 45k per month, provided by Parent Co."},
     "provider": {"v": "Parent Co", "q": "provided by Parent Co."},
     "duration": {"v": "12 months", "q": "for 12 months under a TSA"},
     "fee": {"v": "45k per month", "q": "at 45k per month"}},
    {"type": "dependency_identified",
     "system": {"v": "order platform", "q": "The order platform depends on the parent's identity directory."},
     "depends_on": {"v": "identity directory", "q": "depends on the parent's identity directory."}},
    {"type": "consent_required",
     "contract": {"v": "Harbour licence", "q": "The Harbour licence needs consent from Vendor Z"},
     "counterparty": {"v": "Vendor Z", "q": "needs consent from Vendor Z"}},
    {"type": "day1_requirement",
     "requirement": {"v": "payroll interface", "q": "Day 1 we need a working payroll interface to the payroll system."},
     "systems": {"v": "payroll system", "q": "to the payroll system."}},
    {"type": "separation_decision",
     "item": {"v": "data warehouse", "q": "Decision: replicate the data warehouse because the parent's instance cannot be split."},
     "decision": {"v": "replicate", "q": "Decision: replicate the data warehouse"},
     "reason": {"v": "the parent's instance cannot be split", "q": "because the parent's instance cannot be split."}},
]}


def _doc():
    return {"text": MEMO, "source": NAME, "date": None, "kind": "document", "doc_id": "d1"}


def _check(events):
    stats = {}
    return PE.check_events("carve_out", _doc(), events, stats), stats


def test_the_schema_is_closed_and_has_the_five_kinds():
    assert set(PE.SCHEMAS["carve_out"]["kinds"]) == {
        "tsa_requirement_identified", "dependency_identified", "consent_required",
        "day1_requirement", "separation_decision"}
    assert PE.SCHEMAS["deal_flow"]["kinds"].keys() >= {"deal_shown"}      # untouched


def test_valid_events_pass_the_deterministic_checks():
    ok, st = _check(SCRIPT[NAME])
    assert len(ok) == 5 and not st
    tsa = ok[0]["fields"]
    assert tsa["fee"]["v"] == "45k per month" and tsa["provider"]["v"] == "Parent Co"


def test_an_invented_quote_a_missing_subject_or_an_off_vocab_decision_is_dropped():
    good = SCRIPT[NAME][0]
    bad_q = dict(good, fee={"v": "50k", "q": "at 50k per month"})
    ok, st = _check([bad_q])
    assert "fee" not in ok[0]["fields"] and st["quote_not_verbatim"] == 1
    ghost = dict(good, service={"v": "payments hub", "q": "The shared ledger service will be needed from the parent for 12 months under a TSA at 45k per month, provided by Parent Co."})
    assert _check([ghost])[0] == [] and _check([ghost])[1]["subject_not_in_document"]
    dec = dict(SCRIPT[NAME][4], decision={"v": "ignore", "q": "Decision: replicate the data warehouse"})
    assert _check([dec])[0] == [] and _check([dec])[1]["off_vocab"]
    # a provider whose name the quote does not show is dropped (the person / org check)
    wrong = dict(good, provider={"v": "Other Co", "q": "provided by Parent Co."})
    assert "provider" not in _check([wrong])[0][0]["fields"]
    # an event of a deal-flow kind is off-schema here
    assert _check([{"type": "deal_shown"}])[1]["off_kind"] == 1


def test_the_prompt_names_every_kind_and_no_deal_vocabulary():
    rules = PE.extract_rules("carve_out", [])
    for k in PE.SCHEMAS["carve_out"]["kinds"]:
        assert k in rules
    assert "banker" not in rules.lower() and "pass" not in PE.SCHEMAS["carve_out"]["decisions"]


def test_claims_carry_the_subject_and_skip_it():
    ok, _ = _check(SCRIPT[NAME][:1])
    claims = PE.claims_of("carve_out", _doc(), ok)
    assert {c["field"] for c in claims} == {"provider", "duration", "fee"}
    assert all(c["deal"] == "shared ledger service" for c in claims)
    assert "fee" in next(c for c in claims if c["field"] == "fee")["claim"]


def test_the_topology_selects_the_schema(tmp_path, monkeypatch):
    class S:
        def __init__(self, t):
            self.t = t

        def _topo(self):
            return self.t
    t = Topology.model_validate({"vertical": "x", "prose_events": "carve_out", "entities": []})
    assert PE.schema_name(S(t)) == "carve_out"
    t2 = Topology.model_validate({"vertical": "x", "event_schema": "deal_flow", "entities": []})
    assert PE.schema_name(S(t2)) == "deal_flow"
    t3 = Topology.model_validate({"vertical": "x", "prose_events": "nonsense", "entities": []})
    assert PE.schema_name(S(t3)) is None


def test_a_generic_document_is_prose_only_for_carve_out():
    assert PE.prose_kind("separation_notes.docx", "Plain text") is None
    assert PE.prose_kind("separation_notes.docx", "Plain text", generic=True) == "document"
    assert PE.prose_kind("model.xlsx", "x", generic=True) is None


# ── the whole pass, end to end ────────────────────────────────────────────────────────────────

class Fake:
    def __init__(self, no=None):
        self.no = no or (lambda claim, quote: False)
        self.extract_calls = 0
        self.verify_calls = 0

    def __call__(self, prompt, model):
        usage = {"cost_usd": 0.01, "input_tokens": 10, "output_tokens": 10}
        if PE.VERIFY_RULES_CARVE[:40] in prompt[:200]:
            self.verify_calls += 1
            out = []
            for m in re.finditer(r"\[V(\d+)\]\nDOCUMENT: (.*?)\nABOUT: (.*?)\nQUOTE: <<<(.*?)>>>\nCLAIM: (.*?)\n",
                                 prompt, re.S):
                out.append({"id": f"V{m.group(1)}", "verdict": "no" if self.no(m.group(5), m.group(4)) else "yes",
                            "why": "scripted"})
            return json.dumps({"verdicts": out}), usage
        self.extract_calls += 1
        docs = []
        for m in re.finditer(r"=== D(\d+) ===\nfile: (.*?)\n", prompt):
            docs.append({"id": f"D{m.group(1)}", "events": SCRIPT.get(m.group(2), [])})
        return json.dumps({"docs": docs}), usage


@pytest.fixture()
def room(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_CONDUCTOR", "CG_PROSE_EVENTS", "CG_EVENTS_MODEL",
              "CG_EVENTS_VERIFY_MODEL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    topo = tmp_path / "carve.yaml"
    topo.write_text(open("canongraph/topologies/universal.yaml").read().replace(
        "vertical: universal", "vertical: universal\nprose_events: carve_out", 1))
    from canongraph import profile as P
    from canongraph import server as S_
    P.create_profile("room", topology_src=str(topo))
    P.set_active_profile("room")
    S_._reset_backend()
    yield S_
    S_._reset_backend()


def _go(S, fake):
    return PE.run(S, caller=fake, verifier=fake, check_consent=False, max_usd=5, max_items=50,
                  max_minutes=10)


def test_a_pass_files_cited_records_and_is_idempotent(room):
    S = room
    S.ingest_document(NAME, MEMO, source=NAME)
    fake = Fake()
    out = _go(S, fake)
    assert out["schema"] == "carve_out" and out["write"]["events"] == 5, out
    rows = Q.run(S._store(), {"source": "records", "table": "ev_tsa_requirement_identified", "limit": 10})["rows"]
    assert len(rows) == 1
    r = rows[0]
    assert r["Service"] == "shared ledger service" and r["Provider"] == "Parent Co"
    assert r["Duration"] == "12 months" and r["Fee"] == "45k per month"
    assert r["Source Kind"] == "prose" and "TSA" in r["Evidence"]
    dec = Q.run(S._store(), {"source": "records", "table": "ev_separation_decision", "limit": 10})["rows"][0]
    assert dec["Item"] == "data warehouse" and dec["Decision"] == "replicate"
    assert Q.run(S._store(), {"source": "records", "table": "ev_consent_required", "limit": 10})["rows"][0]["Counterparty"] == "Vendor Z"
    # second run asks nothing
    calls = (fake.extract_calls, fake.verify_calls)
    out2 = _go(S, fake)
    assert (fake.extract_calls, fake.verify_calls) == calls
    assert out2["write"]["docs_unchanged"] == 1 or out2["write"]["docs_written"] == 0


def test_a_refuted_field_drops_and_a_refuted_key_field_would_drop_the_event(room):
    S = room
    S.ingest_document(NAME, MEMO, source=NAME)
    out = _go(S, Fake(no=lambda claim, quote: "45k" in quote))
    assert out["write"]["events"] == 5
    r = Q.run(S._store(), {"source": "records", "table": "ev_tsa_requirement_identified", "limit": 10})["rows"][0]
    assert "Fee" not in r or not r["Fee"]
    assert r["Duration"] == "12 months"
