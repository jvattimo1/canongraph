"""E0 real-use evaluation scripts: grading, citation matching, sampling and helpers (no model calls)."""
import json
import os
import sqlite3
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import headless as H  # noqa: E402
import qa_eval as Q  # noqa: E402
import sample_judge as SJ  # noqa: E402


def test_wilson_and_rate():
    assert H.wilson(0, 0) is None
    lo, hi = H.wilson(7, 10)
    assert 0.39 < lo < 0.40 and 0.89 < hi < 0.90
    assert H.rate(3, 4)["rate"] == 0.75


def test_extract_json_takes_last_top_level_object():
    txt = 'notes {"a": 1}\n```json\n{"answer": "x", "citations": [{"document": "d"}]}\n```'
    assert H.extract_json(txt)["answer"] == "x"
    assert H.extract_json('first {"a": {"b": 2}} then {"c": 3}') == {"c": 3}
    assert H.extract_json("no json here") is None


def test_parse_numbers_and_units():
    nums = Q.parse_numbers("ARR was $12.5m, up 9% from $11,470k; 1,234 staff")
    assert 12.5e6 in nums and 9 in nums and 11.47e6 in nums and 1234 in nums
    assert Q.unit_scale("USD millions") == 1e6 and Q.unit_scale("$k") == 1e3 and Q.unit_scale("USD") == 1


def test_same_doc():
    assert Q.same_doc("3.1.2_Acme Board Pack - Q4.pdf", "3.1.2_Acme Board Pack - Q4.pdf")
    assert Q.same_doc("Acme Board Pack - Q4", "3.1.2_Acme Board Pack - Q4.pdf")
    assert Q.same_doc("3.1.2_board.pdf", "3.1.2_Acme Board Pack - Q4.pdf")      # section number
    assert not Q.same_doc("Other file.pdf", "3.1.2_Acme Board Pack - Q4.pdf")


def _rec(reply: dict, evidence: str = "", text_prefix: str = "") -> dict:
    return {"text": text_prefix + "```json\n" + json.dumps(reply) + "\n```",
            "tool_results": [evidence], "tool_calls": [{"name": "search"}], "seconds": 1.0}


def test_grade_numeric_correct_cited_and_hallucination():
    q = {"id": "arr", "kind": "numeric", "category": "arr", "question": "ARR?",
         "answer": {"value": 12500000, "tolerance": 0.01, "accept": [12400000]},
         "citations": [{"file": "3.1.2_Acme Board Pack - Q4.pdf"}]}
    ev = "[3.1.2_Acme Board Pack - Q4.pdf] ARR ended at $12.5m"
    ok = Q.grade(q, _rec({"answer": "ARR $12.5m", "value": 12.5, "unit": "USD m",
                          "citations": [{"document": "3.1.2_Acme Board Pack - Q4.pdf"}]}, ev), "opus", {})
    assert ok["correct"] and ok["cited"] and ok["cited_correct"] and not ok["hallucination"]
    misread = Q.grade(q, _rec({"answer": "x", "value": 9100000, "unit": "USD", "citations": []},
                              ev + " and pipeline $9.1m"), "opus", {})
    assert not misread["correct"] and misread["misread"] and not misread["hallucination"]
    made_up = Q.grade(q, _rec({"answer": "x", "value": 7700000, "unit": "USD",
                               "citations": [{"document": "Invented Memo.pdf"}]}, ev), "opus", {})
    assert not made_up["correct"] and made_up["hallucination"]
    none = Q.grade(q, _rec({"answer": "not in memory", "value": None, "not_found": True, "citations": []}),
                   "opus", {})
    assert none["abstained"] and not none["hallucination"]


def test_grade_entity_and_scorecard():
    q = {"id": "ceo", "kind": "entity", "category": "people", "question": "CEO?",
         "must_mention": [["Jane Roe", "J. Roe"], ["Acme"]], "min_mentions": 1,
         "citations": [{"file": "org.xlsx"}]}
    g = Q.grade(q, _rec({"answer": "The CEO is J. Roe.", "citations": [{"document": "org.xlsx"}]},
                        "[org.xlsx] J. Roe | CEO"), "opus", {})
    assert g["correct"] and g["cited"]
    sc = Q.scorecard([g], {"date": "x"})
    assert sc["overall"]["accuracy"]["k"] == 1 and "people" in sc["by_category"]
    assert "| ceo |" in Q.markdown(sc)


def test_check_flags_missing_fields():
    errs = Q.check([{"id": "a", "kind": "numeric", "question": "q?"},
                    {"id": "a", "kind": "qualitative", "question": "q?", "citations": [{"file": "f"}]}])
    assert any("no gold citation" in e for e in errs)
    assert any("duplicate" in e for e in errs)
    assert any("key_points" in e for e in errs)


def _memory(tmp_path) -> str:
    p = tmp_path / "log.sqlite"
    c = sqlite3.connect(p)
    c.executescript("""
    CREATE TABLE proposal (proposal_id TEXT, status TEXT);
    CREATE TABLE event_log (kind TEXT, payload TEXT);
    CREATE TABLE document (doc_id TEXT, text TEXT);
    CREATE TABLE entity (entity_id TEXT, natural_key TEXT, properties TEXT);
    CREATE TABLE observation (obs_id TEXT, subject_id TEXT, measure TEXT, period TEXT, basis TEXT,
      value REAL, unit TEXT, scale TEXT, currency TEXT, doc_id TEXT, cell TEXT, char_start INT,
      char_end INT, quote TEXT, trust TEXT, superseded_by TEXT, measure_label TEXT, period_label TEXT);
    """)
    text = "Acme Ltd appointed Jane Roe as CEO. Revenue was $5.0m in FY25. Beta GmbH supplies Acme Ltd."
    c.execute("INSERT INTO document VALUES ('memo.pdf', ?)", (text,))
    c.execute("INSERT INTO entity VALUES ('e1', 'name=acme ltd', '{\"name\": \"Acme Ltd\"}')")
    rows = []
    for i in range(6):
        rows.append((f"p{i}", "accepted", {"kind": "entity", "entity_type": "organization", "entity_key": f"Org {i}"}, "document_extraction"))
    for i, rel in enumerate(["supplier_of", "supplier_of", "works_at", "competitor_of"]):
        rows.append((f"r{i}", "pending", {"kind": "relationship", "rel_key": rel, "from_key": f"A{i}", "from_type": "organization",
                                          "to_key": "Acme Ltd", "to_type": "organization"}, "document_extraction"))
    rows.append(("t0", "accepted", {"kind": "entity", "entity_type": "product", "entity_key": "Widget"}, "table"))
    rows.append(("x0", "set_aside", {"kind": "entity", "entity_type": "person", "entity_key": "Nobody"}, "document_extraction"))
    for pid, st, ch, ex in rows:
        c.execute("INSERT INTO proposal VALUES (?, ?)", (pid, st))
        payload = {"proposal_id": pid, "change": ch, "origin": "document_extraction", "signals": {"extractor": ex},
                   "evidence": [{"doc_id": "memo.pdf", "char_start": 0, "char_end": 8}]}
        c.execute("INSERT INTO event_log VALUES ('proposal_created', ?)", (json.dumps(payload),))
    c.execute("INSERT INTO observation VALUES ('o1','e1','revenue','FY25',NULL,5.0,'USD','m',NULL,'memo.pdf',NULL,"
              "36,61,'Revenue was $5.0m in FY25','accepted',NULL,'Revenue','FY25')")
    c.commit()
    c.close()
    return str(p)


def test_sample_judge_facts_strata_and_evidence(tmp_path):
    m = SJ.Memory(_memory(tmp_path), window=10)
    facts = m.facts(("accepted", "pending"))
    kinds = sorted({f["kind"] for f in facts})
    assert kinds == ["entity", "observation", "relation", "table"]
    assert not any("Nobody" in f["fact"] for f in facts)          # set-aside findings are not sampled
    picked = SJ.sample(facts, 8, seed=1)
    assert len(picked) == 8
    assert {f["kind"] for f in picked} == set(kinds)
    rel_types = {f["sub"] for f in picked if f["kind"] == "relation"}
    assert len(rel_types) >= 2                                      # rare relation types get a look
    ev = m.evidence(next(f for f in facts if f["kind"] == "observation"))
    assert "«Revenue was $5.0m in FY25»" in ev


def test_sample_judge_report_weights_by_population():
    judged = ([{"kind": "entity", "sub": "organization", "status": "accepted", "verdict": "right"}] * 9 +
              [{"kind": "entity", "sub": "organization", "status": "accepted", "verdict": "wrong"}] +
              [{"kind": "relation", "sub": "works_at", "status": "pending", "verdict": "wrong"}] * 5 +
              [{"kind": "relation", "sub": "works_at", "status": "pending", "verdict": "right"}] * 5)
    import collections
    rep = SJ.report(judged, collections.Counter({"entity": 900, "relation": 100}), {})
    assert rep["by_kind"]["entity"]["precision"] == 0.9
    assert rep["overall"]["precision"] == 0.7                       # raw sample mean
    assert abs(rep["overall_weighted"]["precision"] - 0.86) < 1e-9  # 0.9*0.9 + 0.1*0.5
    assert "weighted by population" in SJ.markdown(rep)


def test_mcp_config_refuses_owner_home(tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        H.canongraph_mcp_config(os.path.expanduser("~/.canongraph"), str(tmp_path / "m.json"))
    p = H.canongraph_mcp_config(str(tmp_path / "home"), str(tmp_path / "m.json"), profile="gq")
    cfg = json.load(open(p))["mcpServers"][H.MCP_NAME]
    assert cfg["env"]["CANONGRAPH_HOME"].endswith("home") and "--profile" in cfg["args"]


def test_supported_by_filters_grader_false_positives():
    ev = "Lanternfish: staging API keys (MailRelay, SMSGate) left in 12+ notebooks; rotation under way"
    assert Q.supported_by("Lanternfish's exposed keys include MailRelay and SMSGate keys", ev)
    assert not Q.supported_by("Lanternfish keys exposed in 40 notebooks", ev)      # number not in evidence
    assert not Q.supported_by("Revenue came from Atlantis Shipping", ev)
