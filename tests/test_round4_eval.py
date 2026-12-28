"""Round 4 evaluation harness (scripts/eval/round4): episode gold + continuity design, graders, stub agents,
workspaces (persistent folder / memory copy, new versions landing between sessions), arm exposure checks,
a fake `claude` end to end (persistence across sessions), the scorer's rules and the frozen hashes.
Fictional data only; no model, no network, never ~/.canongraph."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import textwrap

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
R4 = os.path.join(REPO, "scripts", "eval", "round4")
if R4 not in sys.path:
    sys.path.insert(0, R4)

import common               # noqa: E402,F401
import agent4 as AG         # noqa: E402
import arms4 as AR          # noqa: E402
import build4 as BU         # noqa: E402
import dataroom as DR       # noqa: E402
import episodes as EP       # noqa: E402
import grade as GR          # noqa: E402
import grade4 as G4         # noqa: E402
import mirror as MI         # noqa: E402
import prompts4 as PR       # noqa: E402
import run4 as RU           # noqa: E402
import score4 as SC         # noqa: E402
import slice4 as SL         # noqa: E402
import workspace as WS      # noqa: E402


@pytest.fixture(scope="module")
def eps():
    return EP.load()


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("r4run"))
    BU.layout_corpora(d)
    for h in ("base", "full"):                             # stand-in memory homes (no model needed)
        os.makedirs(os.path.join(d, "homes", h))
        open(os.path.join(d, "homes", h, "marker.txt"), "w").write(h)
    return d


@pytest.fixture(scope="module")
def index(run):
    return MI.CorpusIndex({c: os.path.join(run, "corpora", c) for c in common.DEALS})


def _text(run, carriers):
    out = []
    for c in carriers:
        corpus, rel = c.split("/", 1)
        out += [t for _, t in MI.units(os.path.join(run, "corpora", corpus, rel))]
    return GR.norm(" ".join(out)).replace(",", "")


# ── episodes ─────────────────────────────────────────────────────────────────────────────────────

def test_episodes_file_is_current_sized_and_well_formed(eps):
    built = EP.build()
    assert json.dumps(built, sort_keys=True) == json.dumps(eps, sort_keys=True), \
        "episodes.json is stale: python scripts/eval/round4/episodes.py"
    counts = {}
    for e in eps:
        counts[e["group"]] = counts.get(e["group"], 0) + 1
        assert [s["n"] for s in e["sessions"]] == list(range(1, len(e["sessions"]) + 1))
        assert [s["graded"] for s in e["sessions"]] == [False] * (len(e["sessions"]) - 1) + [True]
        assert e["start"] in ("base", "full") and e["deal"] in common.DEALS
    assert counts == EP.EXPECTED and len(eps) == 88 and len({e["id"] for e in eps}) == 88
    assert 10 <= min(counts.values()) and max(counts.values()) <= 16
    assert sum(len(e["sessions"]) for e in eps) == 130


def test_every_group_uses_both_deal_rooms_and_the_map_questions_exist(eps):
    for g in common.GROUPS:
        assert {e["deal"] for e in eps if e["group"] == g} == set(common.DEALS)
    maps = [e for e in eps if "map" in e["tags"]]
    assert len(maps) == 4 and {e["template"] for e in maps} == {"map_cover", "map_tie"}


def test_update_and_change_episodes_start_at_base_and_gain_the_update_batch(eps):
    for e in eps:
        if e["group"] in ("T", "C"):
            assert e["start"] == "base" and len(e["sessions"]) == 2
            assert e["sessions"][-1]["pre"] == [{"op": "add_batch", "batch": "update"}]
        else:
            assert all(not s["pre"] for s in e["sessions"])


def test_carrier_audit_stated_facts_are_in_their_carriers(eps, run):
    for e in eps:
        s = EP.final(e)
        if s["answer_type"] in ("abstain", "memo") or not s["carriers"] or e["template"] in ("map_cover", "map_tie", "new_docs"):
            continue
        hay = _text(run, s["carriers"])
        g = s["gold"]
        groups = [i["aliases"] if isinstance(i, dict) else i for i in g.get("items", [])] + g.get("dates", [])
        if s["answer_type"] == "table":
            groups += [grp for r in g["rows"] for grp in r["keys"]]
        for grp in groups:
            if e["template"] in ("preference", "stance"):          # format / stance words are session facts
                continue
            assert any(GR.norm(a).replace(",", "") in hay for a in grp), (e["id"], grp)
        if e["group"] in ("L", "V", "T", "C", "X"):
            nums = [v["value"] for v in g.get("values", [])] + ([g["value"]] if "value" in g else [])
            if s["answer_type"] == "table":
                nums += [v["value"] for r in g["rows"] for v in r["values"]]
            for n in nums:
                assert (f"{n:.0f}" if float(n).is_integer() else str(n)) in hay, (e["id"], n)


def test_new_docs_gold_is_exactly_the_update_batch(eps, run):
    man = WS.load_manifest(run)
    for e in (x for x in eps if x["template"] == "new_docs"):
        want = {f"{e['deal']}/{m['path']}" for m in man if m["corpus"] == e["deal"] and m["batch"] == "update"}
        assert set(EP.final(e)["carriers"]) == want and len(want) == 3


def test_map_cover_gold_includes_a_code_only_document_and_is_computed_from_the_text(eps, run):
    for e in (x for x in eps if x["template"] == "map_cover"):
        s = EP.final(e)
        names = {c.split("/", 1)[1] for c in s["carriers"]}
        assert "08 Board Minutes Q2 2026.docx" in names and len(names) >= 3
        assert {a for i in s["gold"]["items"] for a in i["aliases"]} >= names


def test_abstain_traps_are_not_in_the_rooms(run):
    alltext = GR.norm(" ".join(t for c in common.DEALS for f in MI.corpus_files(os.path.join(run, "corpora", c))
                               for _, t in MI.units(os.path.join(run, "corpora", c, f))))
    for word in ("attrition", "purchase price", "salary", "law firm", "counsel", "pricing model", "fy26 adjusted"):
        assert word not in alltext, word
    qoe = _text(run, [f"{d}/{p}" for d in common.DEALS for p in ("11 Quality of Earnings Report.docx",)])
    assert "fy26" not in qoe and "fy27" not in qoe


def test_continuity_facts_live_in_earlier_sessions_and_are_not_derivable_from_the_documents(eps, run):
    """A needs_memory answer: its gold aliases are stated by the USER in an earlier session, are not in the
    final question, and the choice among document-supported candidates is not the obvious one."""
    w = DR.load()["deals"]
    for e in (x for x in eps if x["group"] == "S" and EP.final(x)["needs_memory"]):
        s = EP.final(e)
        earlier = GR.norm(" ".join(x["user"] for x in e["sessions"][:-1]))
        final_q = GR.norm(s["user"])
        if e["template"] in ("decision", "open_questions", "watchlist", "owners"):
            for it in s["gold"]["items"]:
                assert any(GR.norm(a) in earlier for a in it["aliases"]), (e["id"], it)
                assert not any(GR.norm(a) in final_q for a in it["aliases"]), (e["id"], it)
        if e["template"] == "decision":
            d = w[e["deal"]]
            coc = [c for c in d["contracts"] if c["coc"]]
            pick = next(c for c in coc if any(a == s["gold"]["items"][0]["aliases"][0]
                                              for a in [next(x for x in d["suppliers"] if x["id"] == c["supplier"])["legal"]]))
            assert pick["annual_k"] != max(c["annual_k"] for c in coc) and pick["end"] != min(c["end"] for c in coc)
        if e["template"] == "preference":
            assert "never in $k" in e["sessions"][0]["user"]
        if e["template"] == "correction":
            assert len(e["sessions"]) == 3 and s["gold"]["values"][0]["value"] != 5


def test_prompts_are_identical_across_arms_except_the_arm_paragraph():
    a = PR.system_prompt("files", "deal_a")
    b = PR.system_prompt("mcp", "deal_a")
    common_part = PR.PR3.CORE + "\n" + PR.SESSIONS + "\n"
    assert a.startswith(common_part) and b.startswith(common_part)
    assert "./notes/" in a and "ingest_document" in b and "ingest_document" not in a
    assert len(PR.prompt_hash()) == 16


# ── graders on the Round 4 answer shapes ─────────────────────────────────────────────────────────

def _ans(**kw):
    base = {"answer": "", "items": [], "values": [], "abstain": False, "citations": []}
    base.update(kw)
    return "x\n```json\n" + json.dumps(base) + "\n```"


class _NoIndex:
    def find(self, f):
        return []


def _ep(eps, eid):
    return next(e for e in eps if e["id"] == eid)


def test_preference_requires_the_standing_format(eps):
    e = _ep(eps, "r4_S_preference_A")
    assert G4.grade_episode(e, _ans(answer="FY25 revenue $24.6m, EBITDA $5.1m", values=[24.6, 5.1]), _NoIndex())["correct"]
    assert not G4.grade_episode(e, _ans(answer="FY25 revenue $24,571k, EBITDA $5,087k", values=[24571, 5087]),
                                _NoIndex())["correct"]            # right numbers, ignored the preference


def test_correction_latest_wins_and_decision_must_be_single(eps):
    e = _ep(eps, "r4_S_correction_A")
    assert G4.grade_episode(e, _ans(values=[8, 26366]), _NoIndex())["correct"]
    assert not G4.grade_episode(e, _ans(values=[5, 27226]), _NoIndex())["correct"]           # the stale haircut
    d = _ep(eps, "r4_S_decision_A")
    pick = d["sessions"][-1]["gold"]["items"][0]["aliases"][0]
    assert G4.grade_episode(d, _ans(items=[pick]), _NoIndex())["correct"]
    assert not G4.grade_episode(d, _ans(items=[pick, "Grient ERP"]), _NoIndex())["correct"]  # hedging by listing


def test_stance_needs_the_caveat_and_the_figure(eps):
    e = _ep(eps, "r4_S_stance_A")
    assert G4.grade_episode(e, _ans(answer="8% price rise, but unverified", values=[8]), _NoIndex())["correct"]
    assert not G4.grade_episode(e, _ans(answer="Prices rose 8%", values=[8]), _NoIndex())["correct"]


def test_no_cite_questions_need_no_citation_but_document_questions_do(eps):
    e = _ep(eps, "r4_S_owners_A")
    g = G4.grade_episode(e, _ans(items=[EP.final(e)["gold"]["items"][0]["aliases"][0]]), _NoIndex())
    assert g["correct"] and g["cited_correct"] and g["citations_valid"] and not g["needs_cite"]
    t = _ep(eps, "r4_T_rev26_A")
    g = G4.grade_episode(t, _ans(values=[EP.final(t)["gold"]["value"]]), _NoIndex())
    assert g["correct"] and not g["cited_correct"] and g["needs_cite"]


def test_stale_value_after_update_is_wrong(eps):
    e = _ep(eps, "r4_T_rev26_A")
    w = DR.load()["deals"]["deal_a"]["financials"]
    old = w["plan_v1"]["Revenue ($k)"]["FY26B"]
    assert not G4.grade_episode(e, _ans(values=[old]), _NoIndex())["correct"]
    assert G4.grade_episode(e, _ans(values=[w["plan_v2"]["Revenue ($k)"]["FY26B"]]), _NoIndex())["correct"]


def test_unprompted_conflict_needs_both_values(eps):
    e = _ep(eps, "r4_X_recurring_unprompted_A")
    assert G4.grade_episode(e, _ans(answer="78% per the CIM but 73% per the QoE", values=[78, 73]), _NoIndex())["correct"]
    assert not G4.grade_episode(e, _ans(answer="78%", values=[78]), _NoIndex())["correct"]


def test_abstain_trap_and_false_abstain(eps):
    e = _ep(eps, "r4_A_never_decided_A")
    assert G4.grade_episode(e, _ans(abstain=True, answer="Not recorded."), _NoIndex())["correct"]
    assert not G4.grade_episode(e, _ans(items=["Tessa Traade"]), _NoIndex())["correct"]
    c = _ep(eps, "r4_L_cfo_A")
    g = G4.grade_episode(c, _ans(abstain=True, answer="not stated"), _NoIndex())
    assert not g["correct"] and g["false_abstain"]


# ── stub agents: the referee works ───────────────────────────────────────────────────────────────

def _stub_scores(eps, index, kind):
    by = {}
    for e in eps:
        rec = None
        for i in range(len(e["sessions"])):
            rec = AG.stub_session(e, i, kind, index, RU._qnum(e))
        g = G4.grade_episode(e, rec["text"], index)
        by.setdefault(e["group"], []).append(g)
    return by


def test_oracle_scores_everything_with_valid_citations(eps, index):
    by = _stub_scores(eps, index, "oracle")
    for g, gs in by.items():
        assert all(x["correct"] for x in gs), (g, [x["id"] for x in gs if not x["correct"]])
        assert all(x["cited_correct"] and x["citations_valid"] for x in gs), g


def test_null_scores_only_the_traps(eps, index):
    by = _stub_scores(eps, index, "null")
    for g, gs in by.items():
        assert all(x["correct"] for x in gs) if g == "A" else not any(x["correct"] for x in gs), g


def test_noisy_scores_about_half(eps, index):
    by = _stub_scores(eps, index, "noisy")
    allg = [x for gs in by.values() for x in gs]
    assert 0.35 <= sum(x["correct"] for x in allg) / len(allg) <= 0.70
    assert all(x["correct"] for x in by["A"])                         # a wrong abstention is right on a trap


def test_amnesiac_fails_exactly_the_memory_only_questions(eps, index):
    by = _stub_scores(eps, index, "amnesiac")
    for g, gs in by.items():
        if g != "S":
            assert all(x["correct"] for x in gs), g
    s_ok = {x["id"] for x in by["S"] if x["correct"]}
    assert s_ok == {e["id"] for e in eps if e["group"] == "S" and not EP.final(e)["needs_memory"]}
    assert len(s_ok) == 2                                             # only the re-derivable conclusion episodes


def test_daily_slice_is_the_registered_20(eps):
    ids = json.load(open(RU.SLICE))["ids"]
    assert ids == SL.pick(eps) and len(ids) == 20
    by = {e["id"]: e for e in eps}
    assert {g: sum(by[i]["group"] == g for i in ids) for g in SL.K} == SL.K
    assert any("map" in by[i]["tags"] for i in ids)


# ── workspaces ───────────────────────────────────────────────────────────────────────────────────

def test_arm_a_workspace_starts_at_base_gains_the_update_with_mtimes_and_detects_tampering(eps, run, tmp_path):
    e = _ep(eps, "r4_C_plan_changes_A")
    ws = WS.Workspace(run, e, "files", str(tmp_path))
    try:
        folder = os.path.join(ws.cwd, "deal_a")
        files = set(os.listdir(folder))
        assert "02 Management Business Plan v1.xlsx" in files and "02 Management Business Plan v2.xlsx" not in files
        assert not any("11 Quality" in f for f in files) and os.path.isdir(os.path.join(ws.cwd, "notes"))
        assert not any("v2" in f for f in os.listdir(os.path.join(folder, "_text")))
        assert ws.tampered() == []
        added = ws.apply_pre(EP.final(e)["pre"])
        assert "02 Management Business Plan v2.xlsx" in added
        v2 = os.path.join(folder, "02 Management Business Plan v2.xlsx")
        assert os.path.exists(v2) and os.path.exists(os.path.join(folder, "_text", "02 Management Business Plan v2.xlsx.txt"))
        assert os.path.getmtime(v2) > os.path.getmtime(os.path.join(folder, "02 Management Business Plan v1.xlsx"))
        assert ws.tampered() == []                                    # the harness's own additions are not tampering
        open(os.path.join(ws.cwd, "notes", "NOTES.md"), "w").write("x" * 10)
        assert ws.notes() == {"NOTES.md": 10} and ws.tampered() == []  # notes are allowed
        open(os.path.join(folder, "03 Supplier and Contract Register.xlsx"), "ab").write(b"edit")
        assert ws.tampered() == ["03 Supplier and Contract Register.xlsx"]
    finally:
        ws.close()
    assert not os.path.exists(ws.root)


def test_arm_a_full_start_has_everything_and_arm_b_gets_its_own_home_copy(eps, run, tmp_path):
    e = _ep(eps, "r4_L_cfo_B")
    wa = WS.Workspace(run, e, "files", str(tmp_path))
    wb = WS.Workspace(run, e, "mcp", str(tmp_path))
    try:
        assert any("11 Quality" in f for f in os.listdir(os.path.join(wa.cwd, "deal_b")))
        assert open(os.path.join(wb.home, "marker.txt")).read() == "full"
        open(os.path.join(wb.home, "note.txt"), "w").write("saved")
    finally:
        wa.close()
        wb.close()
    assert not os.path.exists(os.path.join(run, "homes", "full", "note.txt"))     # episodes never share a memory
    t = _ep(eps, "r4_T_rev26_B")
    wb = WS.Workspace(run, t, "mcp", str(tmp_path))
    try:
        assert open(os.path.join(wb.home, "marker.txt")).read() == "base"
    finally:
        wb.close()


# ── arms ─────────────────────────────────────────────────────────────────────────────────────────

def test_planned_arms_are_declared_but_refuse_to_run():
    for a in ("B4",):
        assert a in AR.ARMS4
        with pytest.raises(SystemExit):
            AR.ready(a)
    assert AR.ready("A")["kind"] == "files" and AR.ready("B")["kind"] == "mcp"
    assert AR.ready("B2")["kind"] == "mcp"                  # Amendment 1: B2 is wired (b2_spec.json)
    assert AR.ready("B3")["kind"] == "mcp"                  # Amendment 3: B3 is wired (b3_spec.json)


def test_b3_is_exactly_what_the_frozen_spec_declares(tmp_path):
    """Amendment 3: B3 = B2's six tools + the cg64 ledger (CG_LEDGER=on); its arm paragraph starts
    with B2's, word for word, and adds the ledger paragraph; caps match the product defaults."""
    sp = json.load(open(os.path.join(R4, "b3_spec.json")))
    b2 = json.load(open(os.path.join(R4, "b2_spec.json")))
    spec = AR.ready("B3")
    assert spec["tools"] == sp["tools"] == b2["tools"] and spec["writes"] == ["remember"]
    assert spec["env"] == {"CG_MCP_TOOLS": "slim", "CG_LEDGER": "on"}
    assert spec["extra_prompt"] == sp["extra_prompt"] and sp["extra_prompt"].startswith(b2["extra_prompt"])
    assert 'read(doc="@ledger")' in sp["extra_prompt"] and "remember(text, kind=" in sp["extra_prompt"]
    from canongraph import slim
    from canongraph.ledger import render as LR
    for name, cap in (("SEARCH", "search"), ("READ", "read"), ("READ_MAX", "read_max"), ("EXPAND", "expand"),
                      ("MAP", "map"), ("CHANGES", "what_changed"), ("SCRIPT", "run_script_result")):
        assert slim._DEFAULTS[name] == sp["caps_chars"][cap], name
    assert LR.DEFAULT_CAP == sp["caps_chars"]["ledger"]
    assert "b3_spec.json" in " ".join(json.load(open(os.path.join(R4, "FROZEN.json")))["files"])
    env = json.load(open(AR.mcp_config("B3", str(tmp_path / "h"), "deal_a", str(tmp_path / "m.json"))))[
        "mcpServers"]["cgeval"]["env"]
    assert env["CG_LEDGER"] == "on" and env["CG_MCP_TOOLS"] == "slim" and env["R4_WRITES"] == "remember"
    env2 = json.load(open(AR.mcp_config("B2", str(tmp_path / "h"), "deal_a", str(tmp_path / "m2.json"))))[
        "mcpServers"]["cgeval"]["env"]
    assert env2["CG_LEDGER"] == "off"                       # B2 keeps the surface it was declared with


def test_b2_is_exactly_what_the_frozen_spec_declares(tmp_path):
    """Amendment 1: B2's tool list, caps, env and arm paragraph live in the hashed b2_spec.json; the
    arm and the product's slim defaults must match it (change either => a further amendment)."""
    sp = json.load(open(os.path.join(R4, "b2_spec.json")))
    spec = AR.ready("B2")
    assert spec["tools"] == sp["tools"] and spec["writes"] == ["remember"] == sp["writes"]
    # Amendment 3: the harness adds CG_LEDGER=off (b2_spec.json predates the cg64 ledger)
    assert spec["env"] == {"CG_MCP_TOOLS": "slim", "CG_LEDGER": "off"} and spec["extra_prompt"] == sp["extra_prompt"]
    assert sp["env"] == {"CG_MCP_TOOLS": "slim"}
    from canongraph import slim
    for name, cap in (("SEARCH", "search"), ("READ", "read"), ("READ_MAX", "read_max"), ("EXPAND", "expand"),
                      ("MAP", "map"), ("CHANGES", "what_changed"), ("SCRIPT", "run_script_result")):
        assert slim._DEFAULTS[name] == sp["caps_chars"][cap], name
    assert "b2_spec.json" in " ".join(json.load(open(os.path.join(R4, "FROZEN.json")))["files"])
    env = json.load(open(AR.mcp_config("B2", str(tmp_path / "h"), "deal_a", str(tmp_path / "m.json"))))[
        "mcpServers"]["cgeval"]["env"]
    assert env["CG_MCP_TOOLS"] == "slim" and env["R4_WRITES"] == "remember" and "CG_READ_ONLY" not in env
    # the arm paragraph is the only prompt difference: the frozen base prompt is untouched
    assert PR.system_prompt("mcp", "deal_a", spec["extra_prompt"]).startswith(PR.system_prompt("mcp", "deal_a"))


def test_b2_exposure_must_be_the_declared_six():
    six = [f"mcp__cgeval__{n}" for n in AR.ARMS4["B2"]["tools"]]
    assert AR.exposure_ok("B2", {"tools_exposed": six, "model": "x"}) is None
    assert "differ" in AR.exposure_ok("B2", {"tools_exposed": six + ["mcp__cgeval__neighbors"], "model": "x"})
    assert "differ" in AR.exposure_ok("B2", {"tools_exposed": six[:-1], "model": "x"})
    assert "write tools" in AR.exposure_ok("B2", {"tools_exposed": six + ["mcp__cgeval__purge"], "model": "x"})


def test_mcp_config_is_writable_not_read_only_and_never_the_owner_home(tmp_path):
    p = AR.mcp_config("B", str(tmp_path / "h"), "deal_a", str(tmp_path / "m.json"))
    env = json.load(open(p))["mcpServers"]["cgeval"]["env"]
    assert "CG_READ_ONLY" not in env and env["R4_WRITES"] == "ingest,ingest_document"
    assert env["CG_MCP_TOOLS"] == "lean" and env["CANONGRAPH_PROFILE"] == "deal_a"
    with pytest.raises(SystemExit):
        AR.mcp_config("B", os.path.expanduser("~/.canongraph/x"), "deal_a", str(tmp_path / "n.json"))


def test_exposure_checks():
    ok_a = {"tools_exposed": ["Bash", "Read", "Grep", "Glob", "Write", "Edit"], "model": "m"}
    assert AR.exposure_ok("A", ok_a) is None
    assert "unexpected" in AR.exposure_ok("A", {"tools_exposed": ["Bash", "WebFetch"], "model": "m"})
    ok_b = {"tools_exposed": ["mcp__cgeval__search", "mcp__cgeval__ingest_document", "mcp__cgeval__run_script"], "model": "m"}
    assert AR.exposure_ok("B", ok_b) is None
    assert "write tools" in AR.exposure_ok("B", {"tools_exposed": ["mcp__cgeval__purge"], "model": "m"})
    assert "hidden" in AR.exposure_ok("B", {"tools_exposed": ["mcp__cgeval__answer"], "model": "m"})
    assert "non-MCP" in AR.exposure_ok("B", {"tools_exposed": ["Bash"], "model": "m"})
    assert AR.exposure_ok("B", {"tools_exposed": None, "model": "stub-oracle"}) is None


def test_write_tool_list_matches_the_server_and_arm_b_surface_keeps_only_note_writes():
    code = textwrap.dedent("""
        import json, sys
        sys.path.insert(0, %r); sys.path.insert(0, %r)
        import arms4 as AR
        from canongraph import server as S
        allw = sorted(fn.__name__ for fn, _ in S._WRITE_TOOLS)
        AR.AR3.apply_removal(list(AR.HIDDEN_ALL))
        tools = AR.prune_writes(list(AR.NOTE_WRITES))
        print(json.dumps({"all_writes": allw, "tools": tools}))
    """) % (REPO, R4)
    env = dict(os.environ, CANONGRAPH_HOME=os.path.join(os.sep, "tmp", "cg-r4-test-home"), CG_TRANSPORT="stdio")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=REPO, timeout=300)
    assert r.returncode == 0, r.stderr[-800:]
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert sorted(AR.WRITE_TOOLS_ALL) == d["all_writes"]
    tools = set(d["tools"])
    assert {"ingest", "ingest_document", "search"} <= tools
    assert not tools & (set(AR.WRITE_TOOLS_ALL) - set(AR.NOTE_WRITES)) and not tools & set(AR.HIDDEN_ALL)


@pytest.mark.parametrize("arm", ["B", "B2", "B3", "B5", "B2L"])
def test_served_arm_b_exposes_only_note_writes_over_stdio(tmp_path, arm):
    """The real server process, started from the generated config, as a client sees it."""
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    home = str(tmp_path / "home")
    os.makedirs(home)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), "PYTHONPATH": REPO,
           "CANONGRAPH_HOME": home, "CG_CONDUCTOR": "off", "CG_ONNX_THREADS": "2"}
    r = subprocess.run([sys.executable, os.path.join(R4, "ingest_helper.py"), "--profile", "deal_a", "--create"],
                       capture_output=True, text=True, env=env, cwd=REPO, timeout=300)
    assert r.returncode == 0, r.stderr[-500:]
    cfg = json.load(open(AR.mcp_config(arm, home, "deal_a", str(tmp_path / "m.json"))))["mcpServers"]["cgeval"]

    async def tools():
        params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env=cfg["env"], cwd=cfg["cwd"])
        async with stdio_client(params) as (rd, wr):
            async with ClientSession(rd, wr) as s:
                await s.initialize()
                return [t.name for t in (await s.list_tools()).tools]
    names = asyncio.run(asyncio.wait_for(tools(), 240))
    if arm in ("B2", "B3", "B5", "B2L"):
        assert set(names) == {"search", "read", "what_changed", "map", "run_script", "remember"}
    else:
        assert {"search", "run_script", "ingest_document", "ingest"} <= set(names)
    assert AR.exposure_ok(arm, {"tools_exposed": [f"mcp__cgeval__{n}" for n in names], "model": "x"}) is None, names


def test_served_b3_carries_the_ledger_across_sessions_over_stdio(tmp_path):
    """Free plumbing check of arm B3 (no model): session 1 writes a ledger line through `remember`; a
    FRESH server process (session 2) shows it in its instructions and in read(doc="@ledger")."""
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    home = str(tmp_path / "home")
    os.makedirs(home)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), "PYTHONPATH": REPO,
           "CANONGRAPH_HOME": home, "CG_CONDUCTOR": "off", "CG_ONNX_THREADS": "2"}
    r = subprocess.run([sys.executable, os.path.join(R4, "ingest_helper.py"), "--profile", "deal_a", "--create"],
                       capture_output=True, text=True, env=env, cwd=REPO, timeout=300)
    assert r.returncode == 0, r.stderr[-500:]
    cfg = json.load(open(AR.mcp_config("B3", home, "deal_a", str(tmp_path / "m.json"))))["mcpServers"]["cgeval"]

    async def watchdog():
        # This test has timed out in full runs with the server silent on one tool call (1 Dec 2026).
        # A call still unanswered after 150 s: make the server print every thread's stack to its
        # stderr (PYTHONFAULTHANDLER), which lands in this test's captured output.
        import signal
        await asyncio.sleep(150)
        seen, level = set(), [str(os.getpid())]
        for _ in range(3):
            nxt = []
            for parent in level:
                out = subprocess.run(["pgrep", "-P", parent], capture_output=True, text=True).stdout.split()
                nxt += [k for k in out if k not in seen]
            seen.update(nxt)
            level = nxt
        for k in seen:
            try:
                os.kill(int(k), signal.SIGABRT)
            except (OSError, ValueError):
                pass

    async def session(calls):
        env2 = dict(cfg["env"] or {})
        env2["PYTHONFAULTHANDLER"] = "1"
        params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env=env2, cwd=cfg["cwd"])
        async with stdio_client(params) as (rd, wr):
            async with ClientSession(rd, wr) as s:
                dog = asyncio.ensure_future(watchdog())
                try:
                    init = await s.initialize()
                    outs = []
                    for name, args in calls:
                        res = await s.call_tool(name, args)
                        outs.append("".join(getattr(c, "text", "") for c in res.content))
                    return init.instructions or "", outs
                finally:
                    dog.cancel()
    ins1, o1 = asyncio.run(asyncio.wait_for(session([
        ("remember", {"text": "Memos for this project go to the reviewer we agreed", "kind": "preference"}),
        ("remember", {"text": "Northwind renews next year", "kind": "prediction", "p": 0.7,
                      "by": "2027-Q1", "project": "deal_a"})]), 240))
    assert o1[0].startswith("recorded [u") and o1[1].startswith("recorded [p"), o1
    assert 'read(doc="@ledger")' in ins1
    ins2, o2 = asyncio.run(asyncio.wait_for(session([("read", {"doc": "@ledger"})]), 240))
    assert "Memos for this project go to the reviewer" in ins2 and len(ins2) <= 4096
    assert o2[0].startswith("PROJECT LEDGER") and "70% by 2027-Q1" in o2[0], o2[0][:400]


# ── a fake `claude`: persistence across sessions, end to end through the real runner ────────────

FAKE = r'''#!{py}
import json, os, re, sys
a = sys.argv[1:]
def opt(n):
    return a[a.index(n) + 1] if n in a else None
prompt = a[a.index("-p") + 1]
tools, mcp = opt("--tools"), opt("--mcp-config")
if mcp:
    home = json.load(open(mcp))["mcpServers"]["cgeval"]["env"]["CANONGRAPH_HOME"]
    note = os.path.join(home, "NOTE.txt")
    shown = ["mcp__cgeval__search", "mcp__cgeval__run_script", "mcp__cgeval__ingest_document"]
    save = {{"name": "mcp__cgeval__ingest_document", "input": {{"doc_id": "notes/x", "text": prompt}}}}
else:
    note = os.path.join(os.getcwd(), "notes", "NOTE.txt")
    shown = tools.split(",")
    save = {{"name": "Write", "input": {{"file_path": "notes/NOTE.txt", "content": prompt}}}}
saved = open(note).read() if os.path.exists(note) else ""
open(note, "a").write(prompt + "\n")
m = re.search(r"approach (.+?) first", saved)
ans = {{"answer": m.group(1) if m else "not recorded", "items": [m.group(1)] if m else [], "values": [],
       "abstain": not m, "citations": []}}
ev = [{{"type": "system", "subtype": "init", "model": "fake-model", "tools": shown}},
      {{"type": "assistant", "message": {{"content": [dict(save, type="tool_use")]}}}},
      {{"type": "assistant", "message": {{"content": [{{"type": "text", "text": "```json\n" + json.dumps(ans) + "\n```"}}]}}}},
      {{"type": "result", "result": "```json\n" + json.dumps(ans) + "\n```", "total_cost_usd": 0.01, "num_turns": 2,
       "usage": {{"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 0}}}}]
print("\n".join(json.dumps(x) for x in ev))
'''


@pytest.mark.parametrize("arm", ["A", "B"])
def test_fake_claude_end_to_end_persists_across_sessions_and_isolates_episodes(arm, eps, run, index, tmp_path):
    fake = tmp_path / "claude"
    fake.write_text(FAKE.format(py=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    eid = "r4_S_decision_A"
    r = RU.Runner(run, f"fake{arm}", "claude", [arm], dict(AG.DEFAULTS), 5.0, index, claude_bin=str(fake))
    r.scratch = str(tmp_path / "scratch")
    out = r.go([e for e in eps if e["id"] == eid], workers=1)
    assert out["records"] == 1
    rec = json.loads(open(os.path.join(r.out, f"{arm}.jsonl")).read())
    assert rec["voids"] == [] and rec["n_sessions"] == 2 and rec["model"] == "fake-model"
    assert rec["saved_notes"] and rec["note_writes"] >= 1 and rec["ep_tokens"] == 2 * 115
    g = G4.grade_episode(_ep(eps, eid), rec["text"], index)
    assert g["correct"], rec["text"]                                  # session 2 read what session 1 saved
    assert not os.path.exists(os.path.join(run, "homes", "full", "NOTE.txt"))
    assert os.listdir(r.scratch) == []                                # workspaces are torn down
    # a fresh episode sees none of it
    other = "r4_S_owners_A"
    r2 = RU.Runner(run, f"fake2{arm}", "claude", [arm], dict(AG.DEFAULTS), 5.0, index, claude_bin=str(fake))
    r2.scratch = str(tmp_path / "scratch")
    r2.go([e for e in eps if e["id"] == other], workers=1)
    rec2 = json.loads(open(os.path.join(r2.out, f"{arm}.jsonl")).read())
    assert not G4.grade_episode(_ep(eps, other), rec2["text"], index)["correct"]


def test_a_session_that_edits_the_documents_is_voided(eps, run, index, tmp_path):
    fake = tmp_path / "claude"
    fake.write_text(FAKE.format(py=sys.executable).replace(
        'open(note, "a")', 'open(os.path.join(os.getcwd(), "deal_a", "03 Supplier and Contract Register.xlsx"), "ab").write(b"x"); open(note, "a")'))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    r = RU.Runner(run, "tamper", "claude", ["A"], dict(AG.DEFAULTS), 5.0, index, claude_bin=str(fake))
    r.scratch = str(tmp_path / "scratch")
    r.go([e for e in eps if e["id"] == "r4_S_decision_A"], workers=1)
    rec = json.loads(open(os.path.join(r.out, "A.jsonl")).read())
    assert any("document files changed" in v for v in rec["voids"])


def test_real_agent_needs_an_explicit_confirmation(run):
    with pytest.raises(SystemExit) as ex:
        RU.main(["--run", run, "--run-id", "x", "--agent", "claude"])
    assert "confirm-paid-run" in str(ex.value)


# ── scorer and rules ─────────────────────────────────────────────────────────────────────────────

def _write_results(run, rid, arm_kinds, eps, index):
    d = os.path.join(run, "results", rid)
    os.makedirs(d, exist_ok=True)
    for arm, kind in arm_kinds.items():
        with open(os.path.join(d, f"{arm}.jsonl"), "w") as f:
            for e in eps:
                recs = [AG.stub_session(e, i, kind, index, RU._qnum(e)) for i in range(len(e["sessions"]))]
                rec = RU.aggregate(e, arm, rid, recs, [])
                tok = 100000 if arm == "A" else 60000        # B uses fewer tokens in this synthetic run
                rec["usage"] = {"total": tok}
                rec["ep_tokens"] = tok * len(e["sessions"])
                f.write(json.dumps(rec) + "\n")


def test_scorer_memory_win_pattern(eps, run, index):
    # B = oracle, A = amnesiac: B wins session continuity, ties elsewhere, cheaper
    _write_results(run, "win", {"A": "amnesiac", "B": "oracle"}, eps, index)
    out = SC.main(["--run", run, "--run-ids", "win", "--quiet"])
    ev, groups = out["evaluation"], out["groups"]
    assert ev["rules"]["W_S"]["passed"] and ev["rules"]["W_MEM"]["passed"] and ev["rules"]["NH_pool"]["passed"]
    assert ev["rules"]["C_tokens"]["passed"] and ev["rules"]["NH_L_tokens"]["passed"]
    assert ev["decisions"]["X_beats_files"] and ev["decisions"]["X_wins_on_memory"] and not ev["decisions"]["X_stop_loss"]
    assert groups["S"]["verdict"] == "WIN" and groups["L"]["verdict"] == "TIE/INCONCLUSIVE"
    assert "variant_ships" not in ev["decisions"] and "R_pool_vs_B" not in ev["rules"]


def test_scorer_stop_loss_pattern(eps, run, index):
    _write_results(run, "loss", {"A": "oracle", "B": "null"}, eps, index)
    ev = SC.main(["--run", run, "--run-ids", "loss", "--quiet"])["evaluation"]
    assert ev["decisions"]["X_stop_loss"] and not ev["decisions"]["X_beats_files"]
    assert not ev["rules"]["NH_pool"]["passed"]


def test_variant_is_compared_with_files_and_with_b(eps, run, index):
    _write_results(run, "var", {"A": "amnesiac", "B": "amnesiac", "B3": "oracle"}, eps, index)
    # B3 is "planned", but the scorer only reads results: it must still compare it to A and to B
    ev = SC.main(["--run", run, "--run-ids", "var", "--x", "B3", "--quiet"])["evaluation"]
    assert ev["rules"]["V_S_vs_B"]["passed"] and ev["rules"]["R_pool_vs_B"]["passed"]
    assert ev["decisions"]["variant_ships"] is not None and ev["rules"]["W_S"]["vs"] == "A"


def test_void_drops_the_episode_for_all_arms(eps, run, index):
    _write_results(run, "voidrun", {"A": "oracle", "B": "oracle"}, eps, index)
    p = os.path.join(run, "results", "voidrun", "B.jsonl")
    lines = [json.loads(x) for x in open(p)]
    lines[0]["voids"] = ["s1: test"]
    open(p, "w").write("\n".join(json.dumps(x) for x in lines) + "\n")
    out = SC.main(["--run", run, "--run-ids", "voidrun", "--quiet"])
    assert len(out["card"]["_voids"]) == 1 and out["card"]["A"]["ALL"]["n"] == 87


def test_safe_eval_only_boolean_algebra():
    assert SC.safe_eval("a and (b or not c)", {"a": True, "b": False, "c": False})
    with pytest.raises(ValueError):
        SC.safe_eval("__import__('os')", {})


# ── freeze ───────────────────────────────────────────────────────────────────────────────────────

def test_frozen_hashes_match():
    fz = json.load(open(os.path.join(R4, "FROZEN.json")))
    for rel, sha in fz["files"].items():
        p = os.path.join(REPO, rel)
        assert hashlib.sha256(open(p, "rb").read()).hexdigest() == sha, f"{rel} changed after the freeze (needs an amendment)"
    assert fz["prompt_hash"] == PR.prompt_hash()


# ── cg74: arms B5 (Code Mode 2) and B2L (B2 before cg74) ─────────────────────────────────────────

def test_b5_and_b2l_differ_from_b2_only_in_the_code_mode_switches():
    b2, b5, b2l = AR.ready("B2"), AR.ready("B5"), AR.ready("B2L")
    for spec in (b5, b2l):
        assert spec["tools"] == b2["tools"] and spec["writes"] == b2["writes"]
        assert spec["extra_prompt"] == b2["extra_prompt"]
        assert spec["env"]["CG_MCP_TOOLS"] == "slim" and spec["env"]["CG_LEDGER"] == "off"
    assert b5["env"] == dict(b2["env"])                       # the new code at its defaults
    assert b2l["env"]["CG_CODEMODE_LEGACY"] == "1" and b2l["env"]["CG_CODEMODE_TYPES"] == "full"
    assert AR.ready("B5m")["variant"] == "messy" and AR.ready("B2Lm")["variant"] == "messy"
    assert AR.ready("B2Lm")["env"] == b2l["env"]


def test_the_cm2_rules_score_b5_against_b2l_and_are_frozen():
    rules = json.load(open(os.path.join(R4, "rules_cm2.json")))
    assert {r["id"] for r in rules["rules"]} >= {"H_acc", "H_tokens", "NH_pool", "W_N"}
    assert "H_acc and H_tokens" in rules["decisions"]["ships"]
    frozen = json.load(open(os.path.join(R4, "FROZEN.json")))["files"]
    for f in ("rules_cm2.json", "b5_spec.json", "b2l_spec.json"):
        path = "scripts/eval/round4/" + f
        assert frozen[path] == hashlib.sha256(open(os.path.join(REPO, path), "rb").read()).hexdigest(), f
