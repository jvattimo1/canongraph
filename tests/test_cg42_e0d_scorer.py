"""E0d graph-value scorer: set / values / trap grading, arm exposure, paired comparison, rules
(synthetic data only; no model calls)."""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import headless as H  # noqa: E402
import qa_eval_v2 as V  # noqa: E402


def _rec(reply, evidence="", calls=("search",), usage=None):
    return {"text": "```json\n" + json.dumps(reply) + "\n```", "tool_results": [evidence],
            "tool_calls": [{"name": c} for c in calls], "seconds": 2.0, "cost_usd": 0.1,
            "usage": usage or {"total_input": 1000, "output": 50}, "num_turns": 3}


POP = {"id": "pop", "kind": "population", "question": "Which bankers sent us healthcare deals and why did we pass?",
       "answer_type": "set", "citations": [{"file": "Pipeline export.xlsx"}],
       "set": {"items": [{"name": ["Ann Lee"], "attr": ["valuation", "price"]},
                         {"name": ["Bo Chen", "Bo C"], "attr": ["customer concentration"]},
                         {"name": ["Cy Diaz"], "attr": ["growth"]}],
               "ignore": ["n/a"], "min_recall": 1.0, "min_precision": 0.8}}


def test_set_full_recall_and_precision():
    rep = {"answer": "three", "items": ["Ann Lee — passed on valuation", "Bo Chen — customer concentration",
                                        "Cy Diaz — slowing growth"],
           "citations": [{"document": "Pipeline export.xlsx"}]}
    g = V.grade(POP, _rec(rep, "Pipeline export.xlsx rows"), "opus", {})
    assert g["correct"] and g["set_recall"] == 1.0 and g["set_precision"] == 1.0 and g["cited_correct"]


def test_set_attr_required_and_extras_hurt_precision():
    rep = {"answer": "x", "items": ["Ann Lee — size", "Bo Chen — customer concentration", "Cy Diaz — growth",
                                    "Dan Fox — valuation", "Eve Gu — price"]}
    g = V.grade(POP, _rec(rep), "opus", {})
    assert g["set_found"] == "2/3"            # Ann Lee named but with the wrong reason
    assert g["set_precision"] == 0.6 and not g["correct"]
    assert g["set_extras"] == ["Dan Fox — valuation", "Eve Gu — price"]


def test_set_count_required():
    q = dict(POP, set=dict(POP["set"], count=3, require_count=True))
    items = ["Ann Lee valuation", "Bo C customer concentration", "Cy Diaz growth"]
    assert not V.grade(q, _rec({"answer": "these", "items": items}), "opus", {})["correct"]
    assert V.grade(q, _rec({"answer": "3 bankers", "items": items}), "opus", {})["correct"]


def test_set_falls_back_to_text_for_recall_only():
    g = V.grade(POP, {"text": "Ann Lee (valuation), Bo Chen (customer concentration)", "tool_calls": []},
                "opus", {})
    assert g["set_recall"] == round(2 / 3, 3) and g["set_precision"] is None and not g["correct"]


def test_values_conflict():
    q = {"id": "c", "kind": "conflict", "question": "Do they agree?", "answer_type": "values",
         "citations": [{"file": "a.pdf"}], "values": {"values": [55600000, 55700000], "tolerance": 0.001}}
    both = V.grade(q, _rec({"answer": "$55.6m on p3 vs $55.7m on p9", "value": None}), "opus", {})
    one = V.grade(q, _rec({"answer": "$55.6m", "value": 55.6, "unit": "USD m"}), "opus", {})
    assert both["correct"] and both["values_found"] == "2/2"
    assert not one["correct"] and one["values_found"] == "1/2"


def test_numeric_traps_stale_and_confused():
    q = {"id": "l", "kind": "latest_version", "question": "Latest ARR?", "answer_type": "numeric",
         "answer": {"value": 55600000, "tolerance": 0.004}, "citations": [{"file": "q4.pdf"}],
         "older_values": [{"file": "q3.pdf", "quote": "ARR $51.2m", "value": 51200000}, 48000000],
         "distractor": {"file": "twin.pdf", "value": 60000000}}
    stale = V.grade(q, _rec({"answer": "$51.2m", "value": 51200000, "unit": "USD"}), "opus", {})
    conf = V.grade(q, _rec({"answer": "$60m", "value": 60, "unit": "USD m"}), "opus", {})
    ok = V.grade(q, _rec({"answer": "$55.6m", "value": 55.6, "unit": "USD m"}), "opus", {})
    assert stale["stale"] and not stale["correct"] and not stale.get("confused")
    assert conf["confused"] and not conf["stale"]
    assert ok["correct"] and not ok["stale"] and not ok["confused"]


def test_cost_fields_and_tool_split():
    g = V.grade(POP, _rec({"answer": "x", "items": []}, calls=("search", "neighbors", "neighbors", "tables"),
                          usage={"total_input": 5000, "output": 300}), "opus", {})
    assert g["tool_calls"] == 4 and g["graph_calls"] == 2 and g["doc_calls"] == 2
    assert g["tools_by_name"] == {"search": 1, "neighbors": 2, "tables": 1}
    assert g["tokens"] == 5300 and g["turns"] == 3


def test_arms_differ_only_in_tools_and_guidance():
    so, go, gf = (V.arm_tools(a) for a in ("search_only", "graph_optional", "graph_first"))
    assert not set(so) & set(V.GRAPH_TOOLS) and set(go) == set(gf) and set(so) < set(go)
    assert "answer" in V.arm_hidden("graph_optional") and "neighbors" in V.arm_hidden("search_only")
    assert not set(V.arm_hidden("search_only")) & set(so)
    s_so, s_go, s_gf = (V.arm_system(a, "SKILL") for a in ("search_only", "graph_optional", "graph_first"))
    assert s_so == s_go and s_gf.startswith(s_go) and "GRAPH-FIRST" in s_gf


def test_usage_tokens():
    u = H.usage_tokens({"input_tokens": 10, "cache_creation_input_tokens": 100,
                        "cache_read_input_tokens": 1000, "output_tokens": 7})
    assert u["total_input"] == 1110 and u["output"] == 7
    assert H.usage_tokens(None) is None


def test_compare_and_rules(tmp_path):
    def rows(arm, correct, calls):
        d = tmp_path / arm
        d.mkdir()
        with open(d / "results.jsonl", "w") as f:
            for i, (c, n) in enumerate(zip(correct, calls)):
                f.write(json.dumps({"id": f"q{i}", "kind": "conflict", "correct": c, "tool_calls": n,
                                    "tokens": n * 1000, "seconds": n}) + "\n")
    rows("search_only", [1, 0, 1, 0], [8, 8, 8, 8])
    rows("graph_optional", [1, 1, 1, 0], [4, 4, 6, 6])
    cmp = V.compare(str(tmp_path), ["search_only", "graph_optional"])
    c = cmp["arms"]["graph_optional"]["conflict"]
    assert c["accuracy"]["delta"] == 0.25 and c["tool_calls"]["delta"] == -0.375
    res = V.evaluate_rules(cmp, {"rules": [
        {"id": "eff", "arm": "graph_optional", "kind": "conflict", "metric": "tool_calls", "op": "<=",
         "threshold": -0.25},
        {"id": "acc", "arm": "graph_optional", "kind": "conflict", "metric": "accuracy", "op": ">=",
         "threshold": 0.0, "on": "ci_low"},
        {"id": "missing", "arm": "graph_first", "kind": "conflict", "metric": "accuracy", "op": ">=",
         "threshold": 0.0}]})
    assert res[0]["pass"] is True and res[1]["pass"] is True and res[2]["pass"] is None


def test_check_and_multi_file_load(tmp_path):
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_text("- {id: a1, kind: population, question: q, answer_type: set, citations: [{file: f}],"
                 " set: {items: [[x]]}}\n")
    b.write_text("- {id: b1, kind: conflict, question: q, answer_type: values, citations: [{file: f}],"
                 " values: {values: [1]}}\n- {id: b2, kind: weird, question: q, citations: [{file: f}],"
                 " answer: {value: 3}}\n")
    qs = V.load_questions(f"{a},{b}")
    errs = V.check(qs)
    assert [q["id"] for q in qs] == ["a1", "b1", "b2"]
    assert any("b1: values needs" in e for e in errs) and any("b2: kind" in e for e in errs)
    assert not any(e.startswith("a1") for e in errs)


def test_legacy_qa_eval_file_loads_with_kind_mapping(tmp_path):
    p = tmp_path / "legacy.yaml"
    p.write_text("- {id: n1, kind: numeric, question: q, citations: [{file: f}], answer: {value: 5}}\n"
                 "- {id: e1, kind: entity, graph_kind: population, subkind: ranking, split: dev, question: q,"
                 " citations: [{file: f}], must_mention: [[Ann]]}\n")
    qs = V.load_questions(str(p))
    assert [(q["kind"], V.answer_type(q)) for q in qs] == [("other", "numeric"), ("population", "entity")]
    assert V.check(qs) == []
    g = V.grade(qs[1], _rec({"answer": "Ann Lee"}), "opus", {})
    assert g["correct"] and g["subkind"] == "ranking" and g["split"] == "dev"
    sc = V.scorecard([g], {})
    assert "population/ranking" in sc["by_subkind"] and "population/ranking" in V.markdown(sc)


def test_compare_pooled_group(tmp_path):
    for arm, corr in (("search_only", [0, 0, 1]), ("graph_optional", [1, 1, 1])):
        d = tmp_path / arm
        d.mkdir()
        with open(d / "results.jsonl", "w") as f:
            for i, (k, c) in enumerate(zip(("conflict", "population", "cross_doc"), corr)):
                f.write(json.dumps({"id": f"q{i}", "kind": k, "correct": c, "tool_calls": 4,
                                    "tokens": 1, "seconds": 1}) + "\n")
    cmp = V.compare(str(tmp_path), ["search_only", "graph_optional"])
    assert cmp["arms"]["graph_optional"]["graph_target"]["accuracy"]["delta"] == 1.0
    assert cmp["arms"]["graph_optional"]["control"]["accuracy"]["delta"] == 0.0


def test_stop_fired_and_shipped_rules_parse():
    assert V.stop_fired([{"stop_signal": True, "pass": False}, {"stop_signal": True, "pass": None}]) is True
    assert V.stop_fired([{"stop_signal": True, "pass": False}, {"stop_signal": True, "pass": True}]) is False
    assert V.stop_fired([{"pass": True}]) is None
    rules = json.load(open(os.path.join(REPO, "scripts", "eval", "graph_value_rules.json")))
    res = V.evaluate_rules({"arms": {}}, rules)
    assert len(res) == len(rules["rules"]) and all(r["pass"] is None for r in res)
    assert {r["kind"] for r in rules["rules"]} <= set(V.KINDS) | set(V.GROUPS) | {"all"}


def test_usage_limit_reply_is_an_error_and_ungraded_is_excluded(monkeypatch):
    class P:
        returncode = 0
        stdout = json.dumps({"type": "result", "result": "You've hit your session limit · resets 12pm"}) + "\n"
        stderr = ""
    monkeypatch.setattr(H.subprocess, "run", lambda *a, **k: P())
    assert H.run_claude("q")["error"] == "usage_limit"
    q = {"id": "k", "kind": "global", "question": "q", "answer_type": "keypoints", "key_points": ["a", "b"],
         "citations": [{"file": "f"}]}
    g = V.grade(q, _rec({"answer": "a and b"}), "opus", {})      # grader call also hits the limit
    assert g["ungraded"] and not g["correct"]
    ok = dict(V.grade(POP, _rec({"answer": "x", "items": ["Ann Lee valuation", "Bo Chen customer concentration",
                                                          "Cy Diaz growth"]}), "opus", {}))
    b = V.block([g, ok])
    assert b["n"] == 1 and b["ungraded"] == 1 and b["accuracy"]["k"] == 1
