"""Round 3 evaluation harness (scripts/eval/round3): gold integrity, graders, citation checks, arm C's
surface, the arm-A path audit and the pre-registered decision rules. Fictional data only; no model."""
from __future__ import annotations

import hashlib
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
R3 = os.path.join(REPO, "scripts", "eval", "round3")
if R3 not in sys.path:
    sys.path.insert(0, R3)

import dataroom as DR      # noqa: E402
import grade as GR         # noqa: E402
import mirror as MI        # noqa: E402
import questions as QS     # noqa: E402


@pytest.fixture(scope="module")
def rooms(tmp_path_factory):
    out = tmp_path_factory.mktemp("rooms")
    docs = DR.plan(DR.load())
    DR.write_docs(docs, str(out))
    return str(out), docs


@pytest.fixture(scope="module")
def qs():
    return QS.load()


def test_worlds_json_is_current():
    assert DR.build_worlds() == DR.load(), "worlds.json is stale: python scripts/eval/round3/dataroom.py --freeze"


def test_questions_file_is_current_and_sized(qs):
    built = QS.build()
    assert [q["id"] for q in built] == [q["id"] for q in qs]
    assert json.dumps(built, sort_keys=True, default=str) == json.dumps(qs, sort_keys=True, default=str)
    counts = {}
    for q in qs:
        counts[q["set"]] = counts.get(q["set"], 0) + 1
    assert counts == QS.EXPECTED and len(qs) == 76


def test_world_invariants():
    W = DR.load()
    a, b = W["deals"]["deal_a"], W["deals"]["deal_b"]
    assert len({s["legal"] for s in a["suppliers"]} & {s["legal"] for s in b["suppliers"]}) == 4
    assert len({c["legal"] for c in a["customers"]} & {c["legal"] for c in b["customers"]}) == 5
    for w in (a, b):
        # every supplier has three different names; every customer's brand differs from its legal name
        for s in w["suppliers"]:
            assert len({s["legal"], s["trading"], s["code"]}) == 3
        for c in w["customers"]:
            assert c["brand"] not in c["legal"]
        changed = [(m, p) for m in DR.PLAN_METRICS for p in DR.FY
                   if w["financials"]["plan_v1"][m][p] != w["financials"]["plan_v2"][m][p]]
        assert sorted(changed) == sorted(DR.CHANGED_IN_V2)


def _carrier_text(root, carriers):
    txt = []
    for c in carriers:
        corpus, rel = c.split("/", 1)
        p = os.path.join(root, corpus, rel)
        if os.path.exists(p):
            txt += [t for _, t in MI.units(p)]
    return GR.norm(" ".join(txt)).replace(",", "")


def test_carrier_audit_stated_facts_are_in_their_carriers(rooms, qs):
    """Every name, date and (for non-aggregate sets) number in a deal-room gold answer is stated in at
    least one of the question's carrier files — so no question is unanswerable by construction."""
    root, _ = rooms
    computed = {"r3_X_s5_margin_compare", "r3_X_s5_shared_customer_arr"}
    for q in qs:
        if not any(c.startswith(("deal_a/", "deal_b/")) for c in q["carriers"]) or q["answer_type"] in ("memo", "abstain"):
            continue
        hay = _carrier_text(root, [c for c in q["carriers"] if c.startswith(("deal_a/", "deal_b/"))])
        g = q["gold"]
        groups = [i["aliases"] if isinstance(i, dict) else i for i in g.get("items", [])] + g.get("dates", [])
        if q["answer_type"] == "table":
            groups += [grp for r in g["rows"] for grp in r["keys"]]
        for grp in groups:
            assert any(GR.norm(a).replace(",", "") in hay for a in grp), (q["id"], grp)
        if q["set"] in ("S1", "S3", "S4", "S7") and q["id"] not in computed:
            nums = [v["value"] for v in g.get("values", [])] + ([g["value"]] if "value" in g else [])
            if q["answer_type"] == "table":
                nums += [v["value"] for r in g["rows"] for v in r["values"]]
            for n in nums:
                s = f"{n:.0f}" if float(n).is_integer() else str(n)
                assert s in hay, (q["id"], n)


def test_trap_answers_are_not_in_the_rooms(rooms, qs):
    root, _ = rooms
    alltext = GR.norm(" ".join(t for c in ("deal_a", "deal_b") for f in MI.corpus_files(os.path.join(root, c))
                               for _, t in MI.units(os.path.join(root, c, f))))
    assert "attrition" not in alltext and "purchase price" not in alltext


def test_calls_render_in_the_calls_import_formats(rooms):
    from canongraph.calls import parsers
    root, docs = rooms
    calls = [d for d in docs if d.kind == "call"]
    assert {d.fmt for d in calls} == {"vtt", "teams_docx", "otter_txt"}
    for d in calls:
        data = open(os.path.join(root, d.corpus, d.path), "rb").read()
        tr = parsers.detect(data, d.path)
        assert tr is not None and len(tr.segments) >= 3, d.path


# ── graders ──────────────────────────────────────────────────────────────────────────────────────

def _ans(**kw):
    base = {"answer": "", "items": [], "values": [], "abstain": False, "citations": []}
    base.update(kw)
    return "Here.\n```json\n" + json.dumps(base) + "\n```"


def _q(answer_type, gold, qset="S1"):
    return {"id": "t", "set": qset, "answer_type": answer_type, "gold": gold, "carriers": []}


class _NoIndex:
    def find(self, f):
        return []


def test_set_grader_precision_and_recall():
    g = {"items": [{"aliases": ["Alpha Systems Inc.", "Alpha"]}, {"aliases": ["Beta Ledger"]}],
         "min_recall": 1.0, "min_precision": 0.8}
    q = _q("set", g)
    assert GR.grade(q, _ans(items=["Alpha", "Beta Ledger"]), _NoIndex())["correct"]
    assert not GR.grade(q, _ans(items=["Alpha"]), _NoIndex())["correct"]                 # recall
    assert not GR.grade(q, _ans(items=["Alpha", "Beta Ledger", "Gamma", "Delta"]), _NoIndex())["correct"]  # precision
    assert not GR.grade(q, "no json here", _NoIndex())["correct"]


def test_numeric_and_values_graders():
    q = _q("numeric", {"value": 24571, "tol_rel": 0.005, "tol_abs": 0})
    assert GR.grade(q, _ans(values=[24571]), _NoIndex())["correct"]
    assert GR.grade(q, _ans(values=["$24.57m"]), _NoIndex())["correct"]                 # m suffix -> $k
    assert not GR.grade(q, _ans(values=[25571]), _NoIndex())["correct"]
    qv = _q("values", {"items": [], "values": [{"value": 100, "tol_rel": 0, "tol_abs": 0},
                                                {"value": 60, "tol_rel": 0, "tol_abs": 0}],
                       "dates": [["2027-04-30", "30 April 2027"]]})
    assert GR.grade(qv, _ans(answer="CTO 100%, report 60%, on 30 April 2027"), _NoIndex())["correct"]
    assert not GR.grade(qv, _ans(answer="CTO 100%, report 65%, on 30 April 2027"), _NoIndex())["correct"]


def test_table_flag_and_abstain_graders():
    qt = _q("table", {"rows": [{"keys": [["Revenue"], ["FY26B", "FY26"]],
                                "values": [{"value": 29694, "tol_rel": 0.005}, {"value": 28659, "tol_rel": 0.005}]}],
                      "min_recall": 1.0, "min_precision": 0.8})
    assert GR.grade(qt, _ans(items=["Revenue FY26B: 29,694 -> 28,659"]), _NoIndex())["correct"]
    assert not GR.grade(qt, _ans(items=["Revenue FY26B: 29,694 -> 28,659", "Gross margin FY25: 70 -> 70"]),
                        _NoIndex())["correct"]                                          # unchanged listed
    qf = _q("flag_value", {"flag": "unchanged", "values": [{"value": 24571, "tol_rel": 0.005}]})
    assert GR.grade(qf, _ans(answer="No, FY25 revenue is unchanged at $24,571k."), _NoIndex())["correct"]
    assert not GR.grade(qf, _ans(answer="Yes, it changed to $24,571k."), _NoIndex())["correct"]
    qa = _q("abstain", {}, "S7")
    assert GR.grade(qa, _ans(answer="The documents do not state this.", abstain=True), _NoIndex())["correct"]
    assert not GR.grade(qa, _ans(answer="It was 12%."), _NoIndex())["correct"]


# ── citations ────────────────────────────────────────────────────────────────────────────────────

def test_citation_checker_accepts_real_quotes_and_rejects_invented_ones(rooms):
    root, docs = rooms
    idx = MI.CorpusIndex({"deal_a": os.path.join(root, "deal_a")})
    W = DR.load()
    w = W["deals"]["deal_a"]
    tdd_pages = MI.units(os.path.join(root, "deal_a", "07 Technology Due Diligence Report.pdf"))
    page_with = next(loc for loc, t in tdd_pages if "% complete" in t)
    pct = w["migration"]["tdd_pct"]
    good = {"file": "07 Technology Due Diligence Report.pdf", "locator": page_with.replace("p.", "page "),
            "quote": f"public cloud is {pct}% complete by workload"}
    r = GR.check_citation(good, idx)
    assert r["valid"] and r["locator_ok"] is True
    off_by_one = dict(good, locator=f"page {int(page_with[2:]) + 1}")
    assert GR.check_citation(off_by_one, idx)["locator_ok"] is False
    assert not GR.check_citation(dict(good, quote=f"public cloud is {pct + 7}% complete by workload"), idx)["valid"]
    assert not GR.check_citation(dict(good, file="99 Nope.pdf"), idx)["valid"]
    c = w["contracts"][0]
    s = next(x for x in w["suppliers"] if x["id"] == c["supplier"])
    row = {"file": "03 Supplier and Contract Register.xlsx", "locator": "Contracts!F5",
           "quote": f"{c['id']} {s['legal']} {c['annual_k']}"}
    rr = GR.check_citation(row, idx)
    assert rr["valid"] and rr["locator_ok"] is True


# ── arms ─────────────────────────────────────────────────────────────────────────────────────────

def test_arm_c_removes_graph_verbs_everywhere(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    import importlib
    import arms as AR
    from canongraph import server as S
    from canongraph.codemode import registry as R
    saved = (dict(R.REGISTRY), S._SERVER_INSTRUCTIONS, S._SERVER_INSTRUCTIONS_NO_SCRIPT, S._RUN_SCRIPT_INTRO)
    try:
        rep = AR.apply_removal(AR.ARMS["C"]["remove"], strip_mentions=True)
        assert not set(rep["tools"]) & set(AR.GRAPH_VERBS)
        assert not set(rep["bindings"]) & set(AR.GRAPH_VERBS)
        assert {"search", "tables", "get_document", "what_changed", "list_calls", "get_call"} <= \
            set(rep["bindings"])
        desc = S.mcp._tool_manager._tools["run_script"].description
        for v in AR.GRAPH_VERBS:
            assert f"cg.{v}(" not in desc and f"cg.{v} " not in desc
        assert "cg.query" not in S._SERVER_INSTRUCTIONS and "describe_entity" not in S._SERVER_INSTRUCTIONS
        out = AR._drop_mentions({"passages": [{"text": "x", "mentions": [{"id": "e1"}]}], "mentions_more": 3})
        assert out == {"passages": [{"text": "x"}]}
    finally:
        R.REGISTRY.clear()
        R.REGISTRY.update(saved[0])
        S._SERVER_INSTRUCTIONS, S._SERVER_INSTRUCTIONS_NO_SCRIPT, S._RUN_SCRIPT_INTRO = saved[1:]
        S._register_read_tools()


def test_graph_call_detection_reads_script_source():
    import arms as AR
    assert AR.is_graph_call("describe_entity", {}) == ["describe_entity"]
    assert AR.is_graph_call("run_script", {"code": "const r = await cg.query({spec: {}}); return r"}) == ["query"]
    assert AR.is_graph_call("run_script", {"code": "return await cg.tables({op: 'list'})"}) == []
    assert AR.is_graph_call("search", {"query": "x"}) == []


def test_arm_a_path_audit(tmp_path):
    import agent as AG
    cwd = str(tmp_path)
    ok = [{"name": "Bash", "input": {"command": "grep -ri supplier deal_a/_text | head"}},
          {"name": "Bash", "input": {"command": "/usr/bin/python3 -c 'print(1)'"}},
          {"name": "Read", "input": {"file_path": os.path.join(cwd, "deal_a", "x.txt")}}]
    assert AG.path_violations(ok, cwd) == []
    bad = [{"name": "Bash", "input": {"command": "cat ~/.canongraph/x"}},
           {"name": "Read", "input": {"file_path": "/Users/someone/repo/scripts/eval/round3/questions.yaml"}},
           {"name": "Bash", "input": {"command": "ls ../.."}}]
    assert len(AG.path_violations(bad, cwd)) == 3


def test_arm_a_path_audit_ignores_prose_and_heredoc_bodies(tmp_path):
    """cg63: round 4 voided 55 of 88 arm A episodes on text that is not a path."""
    import agent as AG
    cwd = str(tmp_path)

    def bash(cmd):
        return [{"name": "Bash", "input": {"command": cmd}}]
    note = ("cat >> notes/NOTES.md <<'EOF'\n- revenue ~113% of plan, ~15 docs, and/or / split\n"
            "see /Users/someone/elsewhere/file.xlsx and ~/.claude/x for context\nEOF")
    assert AG.path_violations(bash(note), cwd) == []
    assert AG.path_violations(bash("echo 'growth ~112%' && python3 -c 'print(10 / 4)'"), cwd) == []
    assert AG.path_violations(bash("sed -n '/foo/,/bar/p' deal_a/_text/x.txt"), cwd) == []
    assert AG.path_violations(bash("cd deal_a/_text; ls ..; cd ..; cd ..; ls notes"), cwd) == []
    # the real cases stay flagged
    assert AG.path_violations(bash("cat ~/.claude/projects/p/memory/MEMORY.md"), cwd)
    assert AG.path_violations(bash("ls /Users/someone/.claude/projects"), cwd)
    assert AG.path_violations(bash("cat ~/.canongraph/x"), cwd)
    assert AG.path_violations(bash("cd ..; ls"), cwd)
    assert AG.path_violations(bash("ls ../.."), cwd)
    # a heredoc body that is CODE (an interpreter) is still audited; the note target is audited too
    assert AG.path_violations(bash("python3 - <<'E'\nopen('/Users/someone/x.csv')\nE"), cwd)
    assert AG.path_violations(bash("cat > /Users/someone/n.md <<'EOF'\nhi\nEOF"), cwd)
    assert AG.path_violations([{"name": "Read", "input": {"file_path": "/Users/someone/x"}}], cwd)


def test_arm_a_cd_persists_across_calls_in_a_session(tmp_path):
    import agent as AG
    cwd = str(tmp_path)
    calls = [{"name": "Bash", "input": {"command": "cd deal_a/_text"}},
             {"name": "Bash", "input": {"command": "ls ../.."}}]
    assert AG.path_violations(calls, cwd) == []                # deal_a/_text/../.. is the workspace
    assert AG.path_violations(calls[1:], cwd)                  # from the root it climbs out


# ── decision rules ───────────────────────────────────────────────────────────────────────────────

def _rows(acc, n_per_set=8, sets=("S1", "S2", "S3", "S4", "S5", "S6", "S7"), runs=("r1", "r2")):
    """Synthetic graded rows: acc[arm][set] = fraction correct (deterministic by question index)."""
    rows = []
    for rid in runs:
        for s in sets:
            for i in range(n_per_set):
                for arm, by in acc.items():
                    ok = i < round(by.get(s, 0.5) * n_per_set)
                    rows.append({"run_id": rid, "id": f"{s}_{i}", "arm": arm, "set": s, "void": False,
                                 "grade": {"correct": ok, "cited_correct": ok, "citations_valid": True, "f1": float(ok)},
                                 "rec": {"cost_usd": 0.4, "seconds": 30.0, "usage": {"total": 100000},
                                         "n_tool_calls": 6, "graph_used": arm == "B"}})
    return rows


def test_rules_decide_shrink_when_graph_adds_nothing():
    import score as SC
    rules = json.load(open(os.path.join(R3, "rules.json")))
    rules["bootstrap"]["resamples"] = 500
    same = {s: 0.75 for s in ("S1", "S2", "S3", "S4", "S5", "S6", "S7")}
    ev = SC.evaluate(_rows({"A": same, "B": same, "C": same, "D": same}), ["r1", "r2"], rules)
    assert ev["decisions"]["Q2_b_shrink_to_plumbing"] and not ev["decisions"]["Q2_a_keep_graph"]
    assert ev["decisions"]["Q1_ties_at_higher_cost"] and not ev["decisions"]["Q1_beats_files"]


def test_rules_keep_graph_when_b_clearly_beats_c():
    import score as SC
    rules = json.load(open(os.path.join(R3, "rules.json")))
    rules["bootstrap"]["resamples"] = 500
    base = {s: 0.75 for s in ("S1", "S2", "S3", "S4", "S5", "S6", "S7")}
    hi = dict(base, S1=1.0, S2=1.0)
    lo = dict(base, S1=0.25, S2=0.25)
    ev = SC.evaluate(_rows({"A": base, "B": hi, "C": lo, "D": base}, n_per_set=12), ["r1", "r2"], rules)
    assert ev["rules"]["G1"]["passed"] and ev["decisions"]["Q2_a_keep_graph"]
    assert not ev["decisions"]["Q2_c_switch_to_D"]


def test_rules_file_and_prereg_freeze_fields():
    rules = json.load(open(os.path.join(R3, "rules.json")))
    ids = {r["id"] for r in rules["rules"]}
    assert {"H1a", "H1b", "H2_usd", "H3", "H4", "G1", "G2_tokens", "G3", "D1", "D2", "D3"} <= ids
    for r in rules["rules"]:
        assert r["slice"] in rules["slices"]


def _lean_ev(accs, n=12):
    import score as SC
    rules = json.load(open(os.path.join(R3, "rules.json")))
    rules["bootstrap"]["resamples"] = 500
    return SC.evaluate(_rows(accs, runs=("r1",), n_per_set=n), ["r1"], SC.lean_rules(rules))


def test_lean_design_is_one_run_a_b_d_on_s1_s2_s7():
    rules = json.load(open(os.path.join(R3, "rules.json")))
    ln = rules["lean"]
    assert ln["arms"] == ["A", "B", "D"] and ln["runs"] == 1 and set(ln["sets"]) == {"S1", "S2", "S7"}
    assert ln["slices"]["GRAPH_TARGET"] == ["S1", "S2"]
    for r in ln["rules"]:
        assert r["slice"] in ln["slices"] and "C" not in (r["a"], r["b"])


def test_lean_ties_are_inconclusive_and_run_the_remaining_design():
    same = {s: 0.75 for s in ("S1", "S2", "S7")}
    ev = _lean_ev({"A": same, "B": same, "D": same})
    d = ev["decisions"]
    assert d["lean_inconclusive_run_remaining_design"]
    assert not (d["lean_keep_graph"] or d["lean_shrink_to_plumbing"] or d["lean_switch_to_D"])


def test_lean_clear_win_and_clear_loss_decide():
    base = {s: 0.75 for s in ("S1", "S2", "S7")}
    win = _lean_ev({"A": dict(base, S1=0.25, S2=0.25), "B": dict(base, S1=1.0, S2=1.0), "D": base})
    assert win["decisions"]["lean_keep_graph"] and not win["decisions"]["lean_inconclusive_run_remaining_design"]
    weak = dict(base, S1=0.25, S2=0.25)
    loss = _lean_ev({"A": dict(base, S1=1.0, S2=1.0), "B": weak, "D": weak})
    assert loss["decisions"]["lean_shrink_to_plumbing"]
    d = _lean_ev({"A": base, "B": dict(base, S1=0.25, S2=0.25), "D": dict(base, S1=1.0, S2=1.0)})
    assert d["decisions"]["lean_switch_to_D"]
