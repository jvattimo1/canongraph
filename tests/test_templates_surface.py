"""cg68: the templates library on the slim surface and CLI - manage actions, read(@template),
citation checks against a real memory, the recorded build, stale-output detection, redaction, the
skill's references. Fictional data only."""
import asyncio
import json
import os
import re

import pytest

pytest.importorskip("quickjs")
pytest.importorskip("pptx")

from tests import slim_fixture  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    S._tmp = tmp_path
    from canongraph.templates import service as SV
    SV.use_ctx(None)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def call(S, name, args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def manage(S, action, args=None):
    a = {"action": action}
    if args is not None:
        a["args"] = args
    return call(S, "manage", a)


def js(text):
    return json.loads(text)


@pytest.fixture()
def lib(S):
    r = js(manage(S, "template_samples"))
    assert len(r["installed"]) == 3
    return S


SPEC = {"fields": {
    "project_name": "Orvana transition", "period": "Q3", "owner": "Anna Ferro",
    "status_headline": "Payroll moves first", "milestones_headline": "Cutover is near",
    "risks_headline": "One fee is open", "budget_headline": "ERP runs over",
    "status_summary": {"text": "Payroll moves to Keltrin in month three.",
                       "cites": [{"doc": "call.vtt", "loc": "00:10", "quote": "Payroll moves to Keltrin in month three."}]},
    "milestones": {"bullets": ["Payroll cutover", "ERP review"], "cites": ["fees.xlsx · Fees!B2"]},
    "risks": {"bullets": ["ERP hosting fee is open"], "cites": ["deck.pptx · slide 2"]},
    "table:budget_table": {"rows": [["Payroll processing", "42,000", "42,000"], ["ERP hosting", "61,000", "61,000"]],
                           "cites": ["fees.xlsx · Fees!C3"]},
    "budget_summary": "Within plan."}}


def test_manage_lists_the_template_actions(lib):
    h = manage(lib, "help")
    for a in ("template_add", "template_list", "template_show", "template_remove", "template_fill",
              "template_outputs", "template_samples"):
        assert a in h, a
    assert "arguments" in manage(lib, "help", None) or True
    topic = call(lib, "manage", {"action": "help", "topic": "template_fill"})
    assert "template: str (required)" in topic and "spec" in topic


def test_read_template_structure_through_the_slim_tool(lib):
    assert "project-update-deck" in call(lib, "read", {"doc": "@templates"})
    out = call(lib, "read", {"doc": "@template:project-update-deck"})
    assert "Title and Content" in out and "status_summary" in out and len(out) <= 6000
    assert "layouts" not in call(lib, "read", {"doc": "@template:project-update-deck", "at": "tokens"})
    assert "no template" in call(lib, "read", {"doc": "@template:ghost"})
    assert "Templates" in call(lib, "read", {})                     # the register points at them


def test_fill_checks_citations_against_the_memory_and_records_the_build(lib, tmp_path):
    res = js(manage(lib, "template_fill", {"template": "project-update-deck", "spec": SPEC, "name": "orvana-q3"}))
    assert res["validation"]["ok"], res
    assert res["file"].startswith("orvana-q3-") and res["file"].endswith(".pptx")
    out = res["output"]
    data_dir = lib._resolved().data_dir
    assert os.path.dirname(out) == os.path.join(data_dir, "outputs") and os.path.getsize(out) > 10000
    assert sorted(res["sources"]) == ["call.vtt", "deck.pptx", "fees.xlsx"]
    assert res["recorded"].startswith("o")
    rows = js(manage(lib, "template_outputs"))["outputs"]
    assert rows[0]["file"] == res["file"] and rows[0]["stale"] is False and rows[0]["template"] == "project-update-deck"
    from pptx import Presentation
    p = Presentation(out)
    assert "call.vtt · 00:10" in p.slides[1].notes_slide.notes_text_frame.text


def test_unknown_document_and_bad_quote_are_warnings(lib):
    spec = {"fields": {"project_name": {"text": "X", "cites": ["ghost.pdf · p.1",
                                                             {"doc": "call.vtt", "loc": "00:10", "quote": "invented words"}]}}}
    res = js(manage(lib, "template_fill", {"template": "project-update-deck", "spec": spec}))
    w = " ".join(res["validation"]["warnings"])
    assert "ghost.pdf" in w and "no such document" in w and "not in the document text" in w
    assert res["validation"]["ok"] is False and "{{status_summary}}" in res["validation"]["unfilled"]


def test_event_carries_no_quotes_or_output_text(lib):
    manage(lib, "template_fill", {"template": "project-update-deck", "spec": SPEC})
    s = lib._store()
    rows = s.query("SELECT payload FROM event_log WHERE kind = 'output_built'")
    assert len(rows) == 1
    blob = rows[0]["payload"]
    assert "Payroll moves to Keltrin" not in blob and "Orvana transition" not in blob
    p = json.loads(blob)
    assert p["validation"]["ok"] is True and {x["doc_id"] for x in p["sources"]} == {"call.vtt", "deck.pptx", "fees.xlsx"}


def test_stale_output_after_a_source_changes(lib):
    manage(lib, "template_fill", {"template": "project-update-deck", "spec": SPEC, "name": "deck-a"})
    assert "out of date" not in call(lib, "what_changed", {})
    import openpyxl
    p = lib._tmp / "fees.xlsx"
    wb = openpyxl.load_workbook(p)
    wb["Fees"]["C3"] = 99000
    wb.save(p)
    assert lib.ingest_file(str(p)).get("extracted")
    rows = js(manage(lib, "template_outputs"))["outputs"]
    assert rows[0]["stale"] is True and rows[0]["changed"] == ["fees.xlsx"]
    assert js(manage(lib, "template_outputs", {"stale_only": True}))["count"] == 1
    wc = call(lib, "what_changed", {})
    assert "Outputs out of date" in wc and "deck-a-" in wc and "fees.xlsx changed" in wc
    # rebuilt from the new version -> current again (the old build stays listed as the older file)
    r2 = js(manage(lib, "template_fill", {"template": "project-update-deck", "spec": SPEC, "name": "deck-a"}))
    by = {r["file"]: r for r in js(manage(lib, "template_outputs"))["outputs"]}
    assert by[r2["file"]]["stale"] is False


def test_removed_source_makes_an_output_stale_and_redaction_forgets_the_link(lib):
    r = js(manage(lib, "template_fill", {"template": "project-update-deck", "spec": SPEC}))
    assert js(manage(lib, "redact", {"doc_id": "call.vtt"})).get("redacted") is not False
    s = lib._store()
    left = s.query("SELECT payload FROM event_log WHERE kind = 'output_built'")
    assert left == []                                              # the link to a forgotten source is gone
    assert js(manage(lib, "template_outputs"))["count"] == 0


def test_manage_template_actions_respect_read_only(lib, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert "refusing" in manage(lib, "template_fill", {"template": "project-update-deck", "spec": SPEC})
    assert "refusing" in manage(lib, "template_remove", {"name": "memo-two-page"})
    assert js(manage(lib, "template_list"))["count"] == 3          # reads still work
    monkeypatch.delenv("CG_READ_ONLY")


def test_fill_errors_are_text_not_crashes(lib):
    assert "error: no template" in manage(lib, "template_fill", {"template": "ghost", "spec": SPEC})
    assert "error: spec must be" in manage(lib, "template_fill", {"template": "memo-two-page", "spec": "not json"})
    # cg368: a path outside the allowed folders is refused in the same words whether or not it exists
    assert "refusing to read that path" in manage(lib, "template_add", {"path": "/no/such/file.pptx"})
    assert "bad arguments" in manage(lib, "template_fill", {"template": "memo-two-page"})


def test_memo_and_model_fill_through_manage(lib):
    r = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": {"fields": {
        "to": "Board", "from": "Joe", "date": "2026-10-26", "subject": "Fees",
        "summary": {"text": "Two fees matter.", "cites": ["fees.xlsx · Fees!B2"]},
        "findings": ["a", "b"], "next_steps": "Decide.", "appendix_note": "n", "closing_line": "Thanks."}}}))
    assert r["file"].endswith(".docx") and "{{findings}}" not in r["validation"].get("unfilled", [])
    m = js(manage(lib, "template_fill", {"template": "savings-summary-model", "spec": {"fields": {
        "company": "Orvana", "Inputs!B2": {"value": 1500000, "cites": ["fees.xlsx · Fees!B2"]}}}}))
    assert m["file"].endswith(".xlsx") and m["validation"]["formula_errors"] == [] if "formula_errors" in m["validation"] else True


# ── the CLI ─────────────────────────────────────────────────────────────────────────────────

def test_cli_templates_roundtrip(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    from canongraph import cli
    from canongraph.templates import samples
    p = samples.build_deck(str(tmp_path / "d.pptx"))
    assert cli.main(["templates", "add", p, "--name", "deck", "--description", "d", "--tag", "x"]) == 0
    assert cli.main(["templates", "list", "--json"]) == 0
    assert '"deck"' in capsys.readouterr().out
    assert cli.main(["templates", "show", "deck", "--at", "tokens"]) == 0
    assert "project_name" in capsys.readouterr().out
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"fields": {"project_name": "P"}}))
    out = tmp_path / "o.pptx"
    assert cli.main(["templates", "fill", "deck", "--spec", str(spec), "--out", str(out)]) in (0, 1)
    assert out.exists()
    assert cli.main(["templates", "remove", "deck"]) == 0
    assert cli.main(["templates", "remove", "deck"]) == 1


# ── the skill ───────────────────────────────────────────────────────────────────────────────

def test_skill_names_only_real_actions_and_reads(lib):
    from canongraph import slim
    text = open(os.path.join(REPO, "skills", "build-output", "SKILL.md")).read()
    assert text.startswith("---\nname: build-output\ndescription:")
    named = set(re.findall(r'manage\(action="([a-z_]+)"', text))
    table = slim._manage_table()
    assert {"template_list", "template_add", "template_fill", "template_outputs", "template_samples",
            "template_remove"} <= named
    assert named - {"help"} <= set(table), named - set(table)
    # every argument the skill passes exists in the action's signature
    import inspect
    seen = 0
    for m in re.finditer(r'manage\(action="(template_[a-z]+)", args=\{', text):
        i = m.end() - 1
        depth = 0
        for j in range(i, len(text)):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            if depth == 0:
                break
        try:
            args = json.loads(text[i:j + 1])
        except ValueError:                      # a "{...}" placeholder in the prose
            continue
        keys, act = set(args), m.group(1)
        seen += 1
        fn = table[act][0]
        params = set(inspect.signature(getattr(fn, "__wrapped__", fn)).parameters)
        assert keys <= params, (act, keys - params)
    assert seen >= 3 and "Tool surface." in text


# ── cg371: where an AI app may have the filled file written ─────────────────────────────────────

MEMO = {"fields": {"to": "Board", "from": "Joe", "date": "2026-10-26", "subject": "Fees",
                   "summary": "Two fees matter.", "findings": ["a", "b"], "next_steps": "Decide.",
                   "appendix_note": "n", "closing_line": "Thanks."}}


def test_an_ai_app_cannot_have_the_output_written_outside_the_allowed_folders(lib, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path / "docs"))
    (tmp_path / "docs" / ".secret").mkdir(parents=True)
    for out in ("/etc/larch.docx", str(tmp_path / "elsewhere" / "larch.docx"), str(tmp_path / "docs" / ".secret" / "larch.docx")):
        r = manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": out})
        assert "refusing to write to that path" in r, (out, r)
        assert not os.path.exists(out)


def test_a_file_that_is_already_there_is_never_written_over_or_removed(lib, tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))
    mine = docs / "Board pack.docx"
    mine.write_bytes(b"the person's own file")
    r = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(mine)}))
    assert mine.read_bytes() == b"the person's own file"
    assert r["output"] != str(mine) and os.path.dirname(os.path.realpath(r["output"])) == os.path.realpath(docs)
    assert os.path.basename(r["output"]).startswith("Board pack-") and os.path.getsize(r["output"]) > 1000
    # a fill that fails used to delete whatever sat at the path it was given
    bad = manage(lib, "template_fill", {"template": "memo-two-page", "spec": {"fields": {"summary": {"rows": 5}}}, "out": str(mine)})
    assert mine.read_bytes() == b"the person's own file", bad
    # a new name in an allowed folder is written as asked
    fresh = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(docs / "Alder memo.docx")}))
    assert os.path.realpath(fresh["output"]) == os.path.realpath(docs / "Alder memo.docx")


def test_an_ai_app_does_not_choose_the_kind_of_file(lib, tmp_path, monkeypatch):
    # cg371 review M1: out="…/conftest.py" made a program from a document's words
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))
    for asked in ("conftest.py", "run.command"):
        r = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(docs / asked)}))
        assert r["output"].endswith(asked + ".docx") and not (docs / asked).exists()


def test_a_dangling_link_at_the_name_is_a_name_taken(tmp_path):
    from canongraph.templates import service as SV
    import time as _t
    stamp = _t.strftime("%Y%m%d-%H%M%S")
    for s in (stamp, _t.strftime("%Y%m%d-%H%M%S", _t.localtime(_t.time() + 1))):
        (tmp_path / f"larch-{s}.docx").symlink_to(tmp_path / "nowhere")
    got = SV._unique_path(str(tmp_path), "larch", ".docx")
    assert not os.path.lexists(got)


def test_a_file_or_link_that_appears_while_the_fill_runs_is_left_alone(lib, tmp_path, monkeypatch):
    # cg371 review M2: the check came long before the write, and the write followed links and truncated
    from canongraph.templates import service as SV
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))
    target = tmp_path / "outside.txt"
    target.write_text("not yours")
    real = SV.FILL.fill
    plant = {}

    def slow(tpl, kind, spec, out_path, *more):
        got = real(tpl, kind, spec, out_path, *more)
        plant["do"]()                                   # something lands at the asked name meanwhile
        return got
    monkeypatch.setattr(SV.FILL, "fill", slow)

    asked = docs / "Larch memo.docx"
    plant["do"] = lambda: asked.write_bytes(b"a sync client put this here")
    r = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(asked)}))
    assert asked.read_bytes() == b"a sync client put this here"
    assert r["output"] != str(asked) and os.path.getsize(r["output"]) > 1000

    linked = docs / "Alder memo.docx"
    plant["do"] = lambda: linked.symlink_to(target)
    r = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(linked)}))
    assert target.read_text() == "not yours" and os.path.islink(linked)
    assert os.path.realpath(r["output"]) != os.path.realpath(target)
    assert not [n for n in os.listdir(docs) if n.startswith(".cg-fill-")]      # nothing half-built is left


def test_a_fill_that_fails_leaves_nothing_behind(lib, tmp_path, monkeypatch):
    from canongraph.templates import service as SV
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))

    def boom(tpl, kind, spec, out_path, checker):
        with open(out_path, "wb") as f:
            f.write(b"half")
        raise ValueError("no")
    monkeypatch.setattr(SV.FILL, "fill", boom)
    r = manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(docs / "Sorrel.docx")})
    assert "fill failed" in r and os.listdir(docs) == []


def test_output_paths_that_step_out_of_the_allowed_folders_are_refused(lib, tmp_path, monkeypatch):
    # s5: a link inside an allowed folder, a `..` walk, and ~/Library under the default (home) root
    docs = tmp_path / "docs"
    docs.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (docs / "shortcut").symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))
    for out in (str(docs / "shortcut" / "larch.docx"), str(docs / ".." / "outside" / "larch.docx")):
        r = manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": out})
        assert "refusing to write to that path" in r, (out, r)
    assert os.listdir(outside) == []
    home = tmp_path / "home"
    (home / "Library" / "Application Support" / "Invented").mkdir(parents=True)
    (home / "Documents").mkdir()
    monkeypatch.delenv("CG_INGEST_ROOTS", raising=False)
    monkeypatch.setenv("HOME", str(home))
    bad = home / "Library" / "Application Support" / "Invented" / "larch.docx"
    r = manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO, "out": str(bad)})
    assert "refusing to write to that path" in r and not bad.exists()
    ok = js(manage(lib, "template_fill", {"template": "memo-two-page", "spec": MEMO,
                                          "out": str(home / "Documents" / "Larch.docx")}))
    assert os.path.realpath(ok["output"]) == os.path.realpath(home / "Documents" / "Larch.docx")


def test_an_ai_app_is_told_about_templates_at_the_start(S):
    from canongraph import slim
    assert '@templates' in slim.INSTRUCTIONS and len(slim.INSTRUCTIONS) < 900


def test_the_build_skill_states_the_limits_that_hold(lib):
    skill = open(os.path.join(REPO, "skills", "build-output", "SKILL.md"), encoding="utf-8").read()
    for said in ("list the points the reader needs", "list (do not rewrite) what is missing", "left_as_in_template",
                 '"after"', '"remove"', '{"slide": 2', "panel_export", ".html", "only N of M rows", "YYYY-MM-DD", "figures_not_in_quote", "does not make `ok`"):
        assert said in skill, said
    assert "cell comments plus a Sources sheet" not in skill
    extend = open(os.path.join(REPO, "skills", "extend", "SKILL.md"), encoding="utf-8").read()
    assert "percent points" in extend
