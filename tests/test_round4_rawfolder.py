"""Round 4 Amendment 4: the raw-folder arm (A0) and the messy pair (A0m / B2m). Fictional data only; no model,
no network, never ~/.canongraph."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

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
import episodes as EP       # noqa: E402
import grade4 as G4         # noqa: E402
import mirror as MI         # noqa: E402
import prompts4 as PR       # noqa: E402
import prompts_a0 as PA     # noqa: E402
import rawfolder as RF      # noqa: E402
import run4 as RU           # noqa: E402
import score4 as SC         # noqa: E402
import workspace as WS      # noqa: E402


@pytest.fixture(scope="module")
def eps():
    return EP.load()


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("a0run"))
    BU.layout_corpora(d)
    RF.make_messy(d)
    for h in ("homes", "homes_messy"):                     # stand-in memory homes (no model needed)
        for k in ("base", "full"):
            os.makedirs(os.path.join(d, h, k))
            open(os.path.join(d, h, k, "marker.txt"), "w").write(h + k)
    return d


def _ep(eps, eid):
    return next(e for e in eps if e["id"] == eid)


# ── prompt ───────────────────────────────────────────────────────────────────────────────────────

def test_a0_prompt_is_a_with_only_the_tool_paragraph_swapped_and_names_no_mirror():
    a = PR.system_prompt("files", "deal_a")
    a0 = PA.system_prompt("deal_a")
    assert a0.startswith(PR.PR3.CORE + "\n" + PR.SESSIONS + "\n")
    assert a0.endswith("\n" + PR.NOTES_FILES)
    assert a.startswith(a0[:a0.index("Your tools")]) and a.endswith(PR.NOTES_FILES)
    low = a0.lower()
    for h in RF.MIRROR_HINTS + ("pdftotext", "openpyxl", "python-docx", "installed"):
        assert h not in low, h
    assert "original files exactly as received" in a0 and "./deal_a" in a0
    assert "_text" in a                                    # arm A keeps its mirror paragraph (control)


def test_prompt_hash_of_the_frozen_arms_is_untouched_and_a0_has_its_own():
    fz = json.load(open(os.path.join(R4, "FROZEN.json")))
    assert fz["prompt_hash"] == PR.prompt_hash() and PA.prompt_hash() != PR.prompt_hash()
    assert AG.system_prompt_for(AR.ARMS4["A"], "deal_a") == PR.system_prompt("files", "deal_a")
    assert AG.system_prompt_for(AR.ARMS4["A0"], "deal_a") == PA.system_prompt("deal_a")
    assert AG.system_prompt_for(AR.ARMS4["B2"], "deal_a") == PR.system_prompt("mcp", "deal_a", AR.ARMS4["B2"]["extra_prompt"])


# ── arms ─────────────────────────────────────────────────────────────────────────────────────────

def test_arm_specs_a0_has_a_tools_and_no_mirror_and_messy_pair_is_b2_on_messy_homes():
    a, a0, a0m = AR.ARMS4["A"], AR.ARMS4["A0"], AR.ARMS4["A0m"]
    assert a0["builtin_tools"] == a["builtin_tools"] == ["Bash", "Read", "Grep", "Glob", "Write", "Edit"]
    assert a0["kind"] == a0m["kind"] == "files" and a0["text_mirror"] is False and a0m["variant"] == "messy"
    assert a.get("text_mirror", True) is True
    b2, b2m = AR.ARMS4["B2"], AR.ARMS4["B2m"]
    for k in ("tools", "writes", "env", "extra_prompt", "remove", "kind"):
        assert b2m[k] == b2[k], k
    assert b2m["variant"] == "messy" and b2.get("variant") is None
    assert AR.exposure_ok("A0", {"tools_exposed": a0["builtin_tools"]}) is None
    assert "unexpected" in AR.exposure_ok("A0", {"tools_exposed": a0["builtin_tools"] + ["WebFetch"]})
    assert AR.exposure_ok("B2m", {"tools_exposed": [f"mcp__{AR.MCP_NAME}__{t}" for t in b2m["tools"]]}) is None


# ── workspaces: the original files only ──────────────────────────────────────────────────────────

def test_a0_workspace_holds_only_the_originals_with_mtimes_and_gains_the_update(eps, run, tmp_path):
    e = _ep(eps, "r4_C_plan_changes_A")
    ws = WS.Workspace(run, e, "files", str(tmp_path), arm_spec=AR.ARMS4["A0"])
    try:
        folder = os.path.join(ws.cwd, "deal_a")
        assert "02 Management Business Plan v1.xlsx" in os.listdir(folder) and not os.path.exists(os.path.join(folder, "_text"))
        assert RF.exposure(ws.cwd, PA.system_prompt("deal_a"), [os.path.join("deal_a", r) for r in ws.files]) == []
        ws.apply_pre(EP.final(e)["pre"])
        assert os.path.exists(os.path.join(folder, "02 Management Business Plan v2.xlsx"))
        assert not any(RF.MIRROR_HINTS[0] in n for _, _, fns in os.walk(ws.cwd) for n in fns)
        assert os.path.getmtime(os.path.join(folder, "02 Management Business Plan v2.xlsx")) > \
            os.path.getmtime(os.path.join(folder, "02 Management Business Plan v1.xlsx"))
        assert ws.tampered() == []
        open(os.path.join(folder, "03 Supplier and Contract Register.xlsx"), "ab").write(b"x")
        assert ws.tampered() == ["03 Supplier and Contract Register.xlsx"]
    finally:
        ws.close()


def test_arm_a_still_gets_its_mirror_so_a0_is_the_only_change(eps, run, tmp_path):
    e = _ep(eps, "r4_C_plan_changes_A")
    ws = WS.Workspace(run, e, "files", str(tmp_path), arm_spec=AR.ARMS4["A"])
    try:
        assert os.path.isdir(os.path.join(ws.cwd, "deal_a", "_text"))
    finally:
        ws.close()


def test_exposure_probe_catches_a_mirror_a_mentioning_prompt_and_stray_files(tmp_path):
    (tmp_path / "deal_a" / "_text").mkdir(parents=True)
    (tmp_path / "deal_a" / "x.pdf").write_text("x")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "n.md").write_text("n")
    bad = RF.exposure(str(tmp_path), "see the text mirror", ["deal_a/x.pdf"])
    assert any("_text" in b for b in bad) and any("mirror" in b for b in bad)
    (tmp_path / "deal_a" / "stray.txt").write_text("x")
    assert any("unexpected" in b for b in RF.exposure(str(tmp_path), "", ["deal_a/x.pdf"]))


def test_probe_over_every_episode_finds_no_exposure_clean_and_messy(run):
    res = RF.probe(run)
    assert res["problems"] == {} and res["checked"] == 2 * len(EP.load())


def test_b2m_workspace_clones_the_messy_home_and_a0m_reads_the_messy_files(eps, run, tmp_path):
    e = _ep(eps, "r4_C_plan_changes_A")
    ws = WS.Workspace(run, e, "mcp", str(tmp_path), arm_spec=AR.ARMS4["B2m"])
    try:
        assert open(os.path.join(ws.home, "marker.txt")).read() == "homes_messybase"
    finally:
        ws.close()
    ws = WS.Workspace(run, e, "files", str(tmp_path), arm_spec=AR.ARMS4["A0m"])
    try:
        pdf = os.path.join(ws.cwd, "deal_a", "07 Technology Due Diligence Report.pdf")
        assert os.path.exists(pdf) and all(not t.strip() for _, t in MI._pdf(pdf))
    finally:
        ws.close()


# ── the messy rooms ──────────────────────────────────────────────────────────────────────────────

def test_messy_rooms_keep_names_mtimes_and_every_untouched_file_byte_identical(run):
    for deal in common.DEALS:
        clean, messy = os.path.join(run, "corpora", deal), os.path.join(run, "corpora_messy", deal)
        assert MI.corpus_files(clean) == MI.corpus_files(messy) and not os.path.exists(os.path.join(messy, "_text"))
        for rel in MI.corpus_files(clean):
            assert int(os.path.getmtime(os.path.join(clean, rel))) == int(os.path.getmtime(os.path.join(messy, rel))), rel
            if os.path.basename(rel) not in RF.MESSY_FILES:
                assert open(os.path.join(clean, rel), "rb").read() == open(os.path.join(messy, rel), "rb").read(), rel


def test_scanned_pdf_has_no_text_layer_but_the_same_pages(run):
    for deal in common.DEALS:
        c = os.path.join(run, "corpora", deal, RF.SCAN_FILE)
        m = os.path.join(run, "corpora_messy", deal, RF.SCAN_FILE)
        assert len(MI._pdf(c)) == len(MI._pdf(m)) >= 2
        assert all(not t.strip() for _, t in MI._pdf(m)) and any(t.strip() for _, t in MI._pdf(c))
        assert b"/Subtype /Image" in open(m, "rb").read()


def test_figure_pdf_keeps_prose_as_text_and_moves_the_figures_into_images(run):
    for deal in common.DEALS:
        c = " ".join(t for _, t in MI._pdf(os.path.join(run, "corpora", deal, RF.FIGURES_FILE)))
        m = " ".join(t for _, t in MI._pdf(os.path.join(run, "corpora_messy", deal, RF.FIGURES_FILE)))
        assert "Confidential Information Memorandum" in m and "Top ten customers" in m
        import re
        assert re.search(r"\$\d", c) and not re.search(r"\$\d", m) and "ARR" not in m.replace("Top ten customers by FY25 ARR", "")
        assert "Revenue" in c and "Revenue" not in m
        assert len(MI._pdf(os.path.join(run, "corpora", deal, RF.FIGURES_FILE))) == \
            len(MI._pdf(os.path.join(run, "corpora_messy", deal, RF.FIGURES_FILE)))


def test_workbook_has_merged_headers_a_hidden_sheet_and_every_clean_row_unchanged(run):
    import openpyxl
    for deal in common.DEALS:
        c = os.path.join(run, "corpora", deal, RF.WORKBOOK_FILE)
        m = os.path.join(run, "corpora_messy", deal, RF.WORKBOOK_FILE)
        wb = openpyxl.load_workbook(m)
        assert [w.sheet_state for w in wb.worksheets] == ["visible", "hidden"]
        assert len(wb.worksheets[0].merged_cells.ranges) >= 3
        clean_units, messy_units = MI._xlsx(c), set(MI._xlsx(m))
        assert set(clean_units) <= messy_units                # gold quotes and locators still exist
        assert {u[0].split("!")[0] for u in messy_units} == {"Contracts", "Lists"}


def test_messy_generation_is_deterministic(run, tmp_path):
    d = str(tmp_path / "again")
    os.makedirs(d)
    os.symlink(os.path.join(run, "corpora"), os.path.join(d, "corpora"))
    meta = RF.make_messy(d)
    first = json.load(open(os.path.join(run, "messy_meta.json")))
    assert {k: v["sha256"] for k, v in meta["files"].items()} == {k: v["sha256"] for k, v in first["files"].items()}
    assert len(meta["files"]) == 2 * len(RF.MESSY_FILES)


def test_gold_and_the_clean_index_are_unchanged_by_the_messy_rooms(run, eps):
    """Citations are checked against the CLEAN rooms; an oracle quote from a messy-room file still validates."""
    idx = MI.CorpusIndex({c: os.path.join(run, "corpora", c) for c in common.DEALS})
    e = next(x for x in eps if x["group"] == "L")
    rec = AG.stub_session(e, len(e["sessions"]) - 1, "oracle", idx, 0)
    assert G4.grade_episode(e, rec["text"], idx)["correct"]


# ── environment record ───────────────────────────────────────────────────────────────────────────

def test_environment_records_present_and_absent_libraries_without_installing_any():
    env = RF.environment()
    assert "python_libs_present" in env and "python_libs_absent" in env and "tools" in env
    assert set(env["python_libs_present"]) | set(env["python_libs_absent"]) == set(RF.MODULES)
    fake = RF.environment({"PATH": "/nonexistent"})
    assert fake["path_python3"] is None and fake["python_libs_present"] == [] and "python3" in fake["tools_absent"]


# ── stub dry run through the runner ──────────────────────────────────────────────────────────────

def test_stub_dry_run_all_arms_scores_oracle_and_a0_workspaces_are_probed(run, eps, tmp_path):
    idx = MI.CorpusIndex({c: os.path.join(run, "corpora", c) for c in common.DEALS})
    r = RU.Runner(run, "dry-a0", "stub-oracle", ["A", "A0", "A0m", "B2", "B2m"], dict(AG.DEFAULTS), 10.0, idx)
    sel = [e for e in eps if e["id"] in ("r4_C_plan_changes_A", "r4_S_conclusion_A")]
    assert r.go(sel, workers=2)["records"] == 10
    rows = SC.load(run, ["dry-a0"], {e["id"]: e for e in eps}, idx)
    assert {x["arm"] for x in rows} == {"A", "A0", "A0m", "B2", "B2m"}
    assert not any(x["void"] for x in rows) and all(x["grade"]["correct"] for x in rows)
    ev = SC.evaluate(rows, ["dry-a0"], json.load(open(os.path.join(R4, "rules_a0.json"))), "B2", "A0")
    assert ev["rules"]["H_acc"]["vs"] == "A0" and "hypothesis_holds" in ev["decisions"]


def test_a0_rules_are_the_registered_hypothesis_and_slices_match_rules4():
    r0 = json.load(open(os.path.join(R4, "rules_a0.json")))
    r4 = json.load(open(os.path.join(R4, "rules4.json")))
    assert r0["slices"] == r4["slices"] and r0["bootstrap"] == r4["bootstrap"]
    ids = {r["id"]: r for r in r0["rules"]}
    assert ids["H_acc"]["tests"] == {"point_ge": 0, "ci_low_ge": -10}
    assert ids["H_tokens"]["tests"] == {"point_le": 0, "ci_high_lt": 0} and ids["H_time"]["metric"] == "seconds"
    assert r0["decisions"]["hypothesis_holds"] == "H_acc and H_tokens and H_time"
    assert all(r["a"] == "X" and r["b"] == "A" for r in r0["rules"])


def test_a0_files_are_in_the_freeze():
    fz = json.load(open(os.path.join(R4, "FROZEN.json")))
    for rel in ("scripts/eval/round4/prompts_a0.py", "scripts/eval/round4/rules_a0.json",
                "scripts/eval/round4/rawfolder.py"):
        assert rel in fz["files"], rel
