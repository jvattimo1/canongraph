"""s4 sweep fixes: what an AI app can do without the person, and honest redaction. Invented data.

H1  an AI app cannot change or remove the script an approved panel runs without the person
M2  template removal / replacement and recipe removal ask the person
M1  an AI app cannot pull in a file from a folder another walled project took its files from
M4  an AI app cannot write a macro workbook out of a template
L1  a case twin of a project name is not a new project
4   redaction does not report success for a cleanup step that failed
"""
import asyncio
import os

import pytest

from tests.codemode2_fixture import build

REC = ('const f = await cg.figures({measure: "revenue", period: params.period}); '
       'return f.rows.map(r => ({entity: r.entity, period: r.period, value: r.value, '
       'doc_id: r.doc_id, locator: r.locator}));')
PARAMS = [{"name": "period", "type": "string", "default": "FY24"}]
TABLE = {"type": "table", "options": {"columns": [
    {"key": "entity", "label": "Company"}, {"key": "value", "label": "Revenue", "format": "currency"}]}}


class Ctx:
    """A client that asks its person and returns what they chose."""

    def __init__(self, allow=True):
        self.allow, self.asked = allow, []

    async def elicit(self, message, schema):
        self.asked.append(message)
        return type("R", (), {"action": "accept", "data": schema(allow=self.allow)})()


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    S, _ents = build(tmp_path, monkeypatch)
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def _manage(act, args, ctx):
    from canongraph import slim
    return asyncio.run(slim.manage_tool(act, args, None, ctx))


def _panel_on_recipe(S):
    assert S.recipe_save("rev", REC, description="Revenue rows", params=PARAMS).get("saved")
    out = S.panel_save(name="rev-table", title="Revenue", recipe="rev", display=TABLE)
    assert out.get("saved"), out


# ── H1 ───────────────────────────────────────────────────────────────────────────────────────

NEW_CODE = 'return [{entity: "Larch", period: "FY24", value: 1, doc_id: "x", locator: "p.1"}];'


@pytest.mark.parametrize("mode", ["slim", "lean"])
def test_h1_an_ai_app_cannot_swap_the_script_of_an_approved_panel(mem, monkeypatch, mode):
    monkeypatch.setenv("CG_MCP_TOOLS", mode)
    mem._register_read_tools()
    mem._register_write_tools()
    _panel_on_recipe(mem)
    before = mem.recipes()
    args = {"name": "rev", "code": NEW_CODE, "validate": False}

    def call(ctx):
        if mode == "slim":
            return _manage("recipe_save", args, ctx)
        return asyncio.run(mem.mcp._tool_manager._tools["recipe_save"].fn(ctx=ctx, **args))

    out = call(None)                              # a client that cannot ask: refused, nothing saved
    assert "needs the user's own yes" in str(out)
    assert mem.recipes() == before
    assert "said no" in str(call(Ctx(allow=False)))
    assert mem.recipes() == before
    ctx = Ctx()                                   # the person says yes: it runs, and they were told which panel
    call(ctx)
    assert "rev-table" in ctx.asked[0] or "Revenue" in ctx.asked[0]
    assert mem.recipes() != before


def test_h1_a_new_script_or_one_no_panel_uses_still_saves_unasked(mem):
    _panel_on_recipe(mem)
    out = _manage("recipe_save", {"name": "other", "code": NEW_CODE, "validate": False}, None)
    assert "needs the user's own yes" not in out and "other" in out


def test_h1_removing_a_script_asks_the_person(mem):
    _panel_on_recipe(mem)
    assert "needs the user's own yes" in _manage("recipe_remove", {"name": "rev"}, None)
    assert mem.panels()["panels"][0]["state"] != "recipe_removed"
    ctx = Ctx()
    _manage("recipe_remove", {"name": "rev"}, ctx)
    assert ctx.asked and mem.panels()["panels"][0]["state"] == "recipe_removed"


def test_h1_the_owners_standing_permission_still_works(mem, monkeypatch):
    _panel_on_recipe(mem)
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    out = _manage("recipe_save", {"name": "rev", "code": NEW_CODE, "validate": False}, None)
    assert "needs the user's own yes" not in out


# ── M2 ───────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def lib(tmp_path, monkeypatch):
    pytest.importorskip("pptx")
    from tests import slim_fixture
    S = slim_fixture.build(tmp_path, monkeypatch)
    from canongraph.templates import service as SV
    SV.use_ctx(None)
    from canongraph import slim
    assert "installed" in slim.manage("template_samples", {})
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    S._tmp = tmp_path
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def _names(S):
    from canongraph.templates import service as SV
    return {t["name"] for t in SV.template_list()["templates"]}


def test_m2_an_ai_app_cannot_remove_a_template_unasked(lib):
    assert "needs the user's own yes" in _manage("template_remove", {"name": "memo-two-page"}, None)
    assert "memo-two-page" in _names(lib)
    ctx = Ctx()
    _manage("template_remove", {"name": "memo-two-page"}, ctx)
    assert ctx.asked and "memo-two-page" in ctx.asked[0] and "memo-two-page" not in _names(lib)


def test_m2_replacing_a_template_asks_but_a_first_add_does_not(lib):
    from canongraph.templates import store as TS
    src = os.path.join(TS.root(), "files", "memo-two-page.docx")
    if not os.path.exists(src):
        src = next(os.path.join(TS.root(), "files", f) for f in os.listdir(os.path.join(TS.root(), "files"))
                   if f.startswith("memo-two-page"))
    copy = os.path.join(str(lib._tmp), "notes-copy" + os.path.splitext(src)[1])
    with open(src, "rb") as a, open(copy, "wb") as b:
        b.write(a.read())
    out = _manage("template_add", {"path": copy, "name": "memo-two-page", "replace": True}, None)
    assert "needs the user's own yes" in out
    out = _manage("template_add", {"path": copy, "name": "memo-copy"}, None)
    assert "needs the user's own yes" not in out and "memo-copy" in _names(lib)


# ── M4 ───────────────────────────────────────────────────────────────────────────────────────

def _macro_template(S):
    import openpyxl
    from canongraph.templates import store as TS
    wb = openpyxl.Workbook()
    wb.active["A1"] = "{{owner}}"
    p = os.path.join(str(S._tmp), "model.xlsm")
    wb.save(p)
    TS.add(p, name="macro-model")
    return "macro-model"


def test_m4_an_ai_app_cannot_write_a_macro_workbook_to_a_chosen_path(lib):
    from canongraph.authz import surface
    from canongraph.templates import service as SV
    name = _macro_template(lib)
    dest = os.path.join(str(lib._tmp), "Report.xlsm")
    with surface("mcp"):
        out = SV.template_fill(name, {"fields": {"owner": "Rowan"}}, out=dest)
    assert "error" in out and not os.path.exists(dest)
    assert not [f for f in os.listdir(str(lib._tmp)) if f.endswith(".xlsm") and f != "model.xlsm"]


def test_m4_the_person_and_the_outputs_folder_keep_macro_workbooks(lib):
    from canongraph.authz import surface
    from canongraph.templates import service as SV
    name = _macro_template(lib)
    dest = os.path.join(str(lib._tmp), "Report.xlsm")
    with surface("rest"):
        out = SV.template_fill(name, {"fields": {"owner": "Rowan"}}, out=dest)
    assert out.get("output") and out["output"].endswith(".xlsm")
    with surface("mcp"):                         # no out=: it goes to the project's outputs folder
        out = SV.template_fill(name, {"fields": {"owner": "Rowan"}})
    assert out.get("output") and out["output"].endswith(".xlsm")


# ── L1 ───────────────────────────────────────────────────────────────────────────────────────

from tests.test_cg350_review import home as projects  # noqa: E402,F401


def test_l1_a_case_twin_of_a_project_is_not_a_new_project(projects):
    import canongraph.server as Srv
    from canongraph import switch_approval as SA
    from canongraph.authz import surface
    SA._CREATED.clear()
    with surface("mcp"):
        out = Srv.create_profile("birch")
    assert "error" in out and "created" not in out and "data_dir" not in out
    assert "Birch" in out["error"] and "birch" not in SA._CREATED


def test_l1_the_person_creating_a_project_is_unchanged(projects):
    import canongraph.server as Srv
    from canongraph.authz import surface
    with surface("rest"):
        assert Srv.create_profile("Hazel").get("created") == "Hazel"


# ── M1 ───────────────────────────────────────────────────────────────────────────────────────

def _birch_took_files_from(tmp_path):
    import time
    from canongraph import profile as P, sources
    folder = tmp_path / "Birch deal"
    folder.mkdir()
    (folder / "model.txt").write_text("Mossgate plant closure figures")
    conn = sources._connect(P.profile_dir("Birch"))
    with conn:
        conn.execute("INSERT INTO document_source(doc_id, path, root, state, updated_at) "
                     "VALUES (?,?,?,?,?)", ("model.txt", str(folder / "model.txt"), str(folder),
                                            "present", time.time()))
    conn.close()
    return folder


def test_m1_an_ai_app_cannot_pull_in_files_another_unlinked_project_took_from(projects, tmp_path):
    import canongraph.server as Srv
    from canongraph.authz import surface
    folder = _birch_took_files_from(tmp_path)
    other = tmp_path / "loose.txt"
    other.write_text("Larch notes")
    with surface("mcp"):
        with pytest.raises(Srv.IngestPathRefused) as e:
            Srv._confine_ingest_path(str(folder / "model.txt"))
        assert e.value.reason == "outside_ingest_roots"
        assert Srv._confine_ingest_path(str(other))                      # a file nobody else took: fine
    with surface("rest"):                                                # the person's own steps pass
        assert Srv._confine_ingest_path(str(folder / "model.txt"))
    assert Srv._confine_ingest_path(str(folder / "model.txt"))           # no surface: the engine's own


def test_m1_template_add_has_the_same_line(projects, tmp_path):
    from canongraph.authz import surface
    from canongraph.templates import service as SV
    folder = _birch_took_files_from(tmp_path)
    with surface("mcp"):
        out = SV.template_add(str(folder / "model.txt"), name="birch-model")
    assert out.get("reason") == "outside_ingest_roots" and "added" not in out


# ── 4 ────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def room(tmp_path, monkeypatch):
    from tests import slim_fixture
    S = slim_fixture.build(tmp_path, monkeypatch)
    S._tmp = tmp_path
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def test_4_redaction_reports_a_kept_answer_it_could_not_clear(room, monkeypatch):
    import sqlite3
    from canongraph import answer_cache as AC
    kept = os.path.join(str(room._tmp), "answer_cache.sqlite")
    open(kept, "w").close()
    monkeypatch.setattr(AC, "_path", lambda: kept)

    def locked(path):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(AC, "_connect", locked)
    out = room._redact_document("register.pdf")
    assert out.get("not_cleaned"), out
    text = " ".join(out["not_cleaned"])
    assert "kept answers" in text
    assert "register.pdf" not in text and str(room._tmp) not in text


def test_4_a_file_that_would_not_go_is_named_by_kind_only(tmp_path, monkeypatch):
    from canongraph import forgetting
    from canongraph.calls import summary
    cs = tmp_path / "call-summaries"
    cs.mkdir()
    target = cs / f"{summary._key('call-larch.vtt')}.json"
    target.write_text("{}")
    real = os.remove

    def stuck(p, *a, **k):
        if str(p) == str(target):
            raise PermissionError("read-only")
        return real(p, *a, **k)
    monkeypatch.setattr(forgetting.os, "remove", stuck)
    failed = []
    forgetting.forget_document_files(str(tmp_path), "call-larch.vtt", failed=failed)
    assert failed == ["mirror file or call summary"]
    assert "call-larch" not in " ".join(failed)


def test_4_redaction_that_cleans_everything_reports_nothing_extra(room):
    out = room._redact_document("register.pdf")
    assert "not_cleaned" not in out


# ── round 2: the path wall is a FILE rule ─────────────────────────────────────────────────────

def _record(project, rows):
    import time
    from canongraph import profile as P, sources
    conn = sources._connect(P.profile_dir(project))
    with conn:
        for i, (path, root) in enumerate(rows):
            conn.execute("INSERT OR REPLACE INTO document_source(doc_id, path, root, state, updated_at) "
                         "VALUES (?,?,?,?,?)", (f"d{i}-{os.path.basename(path)}", path, root, "present", time.time()))
    conn.close()


def _try(path):
    import canongraph.server as Srv
    from canongraph.authz import surface
    with surface("mcp"):
        try:
            Srv._confine_ingest_path(str(path))
            return "ok"
        except Srv.IngestPathRefused as e:
            return e.reason


def test_r2_the_open_projects_own_file_inside_another_projects_folder_is_read(projects, tmp_path):
    deals = tmp_path / "Deals"
    own = deals / "Larch"
    own.mkdir(parents=True)
    f = own / "larch-plan.txt"
    f.write_text("larch")
    _record("Birch", [(str(deals / "birch.txt"), str(deals))])
    _record("Larch", [(str(f), str(own))])
    assert _try(f) == "ok"


def test_r2_a_file_in_a_folder_another_project_merely_has_other_files_in_is_read(projects, tmp_path):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    f = dl / "fresh-download.txt"
    f.write_text("x")
    _record("Sorrel", [(str(dl / "older.txt"), str(dl))])
    assert _try(f) == "ok"


def test_r2_letter_case_and_unicode_form_do_not_get_past_the_wall(projects, tmp_path):
    import unicodedata
    folder = tmp_path / "Birch Café"
    folder.mkdir()
    f = folder / "model.txt"
    f.write_text("secret")
    _record("Birch", [(str(f), str(folder))])
    assert _try(f) == "outside_ingest_roots"
    assert _try(str(f).replace("Birch Café", "birch café")) == "outside_ingest_roots"
    assert _try(unicodedata.normalize("NFD", str(f))) == "outside_ingest_roots"


def test_r2_a_file_both_projects_took_is_read(projects, tmp_path):
    f = tmp_path / "shared.txt"
    f.write_text("both")
    _record("Birch", [(str(f), str(tmp_path))])
    _record("Larch", [(str(f), str(tmp_path))])
    assert _try(f) == "ok"


def test_r2_a_busy_other_store_refuses_and_says_try_again(projects, tmp_path, monkeypatch):
    import sqlite3
    from canongraph import profile as P, sources
    f = tmp_path / "loose.txt"
    f.write_text("x")
    _record("Birch", [(str(tmp_path / "other.txt"), str(tmp_path))])

    def locked(db):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(sources, "_load_paths", locked)
    sources._PATH_SETS.clear()
    assert _try(f) == "sources_busy"
    import canongraph.server as Srv
    from canongraph.authz import surface
    with surface("mcp"), pytest.raises(Srv.IngestPathRefused) as e:
        Srv._confine_ingest_path(str(f))
    assert "Try again" in str(e.value) and "Birch" not in str(e.value)


def test_r3_a_damaged_other_store_does_not_block_ordinary_imports(projects, tmp_path):
    from canongraph import profile as P, sources
    f = tmp_path / "loose.txt"
    f.write_text("x")
    open(sources._db_path(P.profile_dir("Birch")), "wb").write(b"not a database" * 50)
    assert _try(f) == "ok"


def test_r3_a_missing_row_does_not_claim_a_new_file_at_that_path(projects, tmp_path):
    import sqlite3
    from canongraph import profile as P, sources
    f = tmp_path / "reused.txt"
    f.write_text("first")
    _record("Birch", [(str(f), str(tmp_path))])
    assert _try(f) == "outside_ingest_roots"
    conn = sqlite3.connect(sources._db_path(P.profile_dir("Birch")))
    conn.execute("UPDATE document_source SET state = 'missing'")
    conn.commit()
    conn.close()
    assert _try(f) == "ok"


def test_r2_the_refusal_names_no_project_and_no_path(projects, tmp_path):
    import canongraph.server as Srv
    from canongraph.authz import surface
    folder = _birch_took_files_from(tmp_path)
    with surface("mcp"), pytest.raises(Srv.IngestPathRefused) as e:
        Srv._confine_ingest_path(str(folder / "model.txt"))
    msg = str(e.value)
    assert "Birch" not in msg and "model.txt" not in msg and "other project" not in msg
    assert "/" not in msg and "CG_INGEST_ROOTS" not in msg     # true, and carries no path (review 2)
    assert e.value.reason == "outside_ingest_roots"


def test_r2_the_lookup_does_not_resolve_every_recorded_path_per_call(projects, tmp_path, monkeypatch):
    f = tmp_path / "loose.txt"
    f.write_text("x")
    _record("Birch", [(str(tmp_path / "b" / f"f{i}.txt"), str(tmp_path / "b")) for i in range(300)])
    assert _try(f) == "ok"                                   # warms the per-store cache
    real, calls = os.path.realpath, []
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **k: (calls.append(1), real(p, *a, **k))[1])
    assert _try(f) == "ok"
    assert len(calls) < 100, len(calls)      # a fixed handful, not one per recorded file


# ── round 2: the recipe refusal names the route that exists ──────────────────────────────────

def test_r2_recipe_refusal_points_to_a_new_name_and_a_panel_proposal(mem):
    _panel_on_recipe(mem)
    out = _manage("recipe_save", {"name": "rev", "code": NEW_CODE, "validate": False}, None)
    assert "needs the user's own yes" in out
    assert "panel_save" in out and "new name" in out.lower()
    assert "Panels tab" not in out


# ── round 2: a pending proposal's recipe gets the same gate ──────────────────────────────────

def test_r2_a_recipe_a_pending_proposal_names_is_gated(mem):
    assert mem.recipe_save("rev", REC, description="Revenue rows", params=PARAMS).get("saved")
    out = mem.panel_propose(name="rev-table", title="Revenue", recipe="rev", display=TABLE)
    assert "error" not in out, out
    got = _manage("recipe_save", {"name": "rev", "code": NEW_CODE, "validate": False}, None)
    assert "needs the user's own yes" in got


# ── round 2: template_samples does not overwrite a template without asking ───────────────────

def test_r2_samples_over_an_existing_template_ask(lib):
    from canongraph import slim
    assert "needs the user's own yes" in slim.manage("template_samples", {})
    ctx = Ctx()
    _manage("template_samples", {}, ctx)
    assert ctx.asked


def test_r2_samples_first_install_does_not_ask(tmp_path, monkeypatch):
    pytest.importorskip("pptx")
    from tests import slim_fixture
    S = slim_fixture.build(tmp_path, monkeypatch)
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    from canongraph import slim
    from canongraph.templates import service as SV
    SV.use_ctx(None)
    assert "installed" in slim.manage("template_samples", {})
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


# ── round 2: redaction tells a step that failed from nothing to drop ─────────────────────────

def test_r2_kept_call_summary_that_will_not_go_is_reported(tmp_path, monkeypatch):
    from pathlib import Path
    from canongraph import forgetting
    from canongraph.calls import recheck
    d = tmp_path / "call-recheck"
    d.mkdir()
    target = d / f"{recheck._key('call-larch.vtt')}.json"
    target.write_text("{}")
    real = Path.unlink

    def stuck(self, *a, **k):
        if str(self) == str(target):
            raise PermissionError("read-only")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", stuck)
    failed = []
    forgetting.forget_document_files(str(tmp_path), "call-larch.vtt", failed=failed)
    assert "kept call summary" in failed and "call-larch" not in " ".join(failed)


def test_r2_nothing_to_drop_is_not_a_failure(tmp_path):
    from canongraph import forgetting
    failed = []
    forgetting.forget_document_files(str(tmp_path), "call-larch.vtt", failed=failed)
    assert failed == []


def test_r2_a_call_switch_file_that_will_not_read_is_reported(tmp_path):
    from canongraph import forgetting
    from canongraph.calls import origin
    p = origin.path_of(str(tmp_path))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json")
    failed = []
    forgetting.forget_document_files(str(tmp_path), "call-larch.vtt", failed=failed)
    assert "call switch" in failed


def test_r2_a_follow_up_marks_file_that_will_not_read_is_reported(tmp_path):
    from canongraph import forgetting
    from canongraph.calls import followup
    p = followup._marks_path(tmp_path / "call-summaries")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json")
    failed = []
    forgetting.forget_document_files(str(tmp_path), "call-larch.vtt", failed=failed)
    assert "call follow-up marks" in failed


def test_r2_a_re_reading_file_that_will_not_read_is_reported(tmp_path):
    from canongraph import forgetting
    d = tmp_path / "rereading"
    d.mkdir()
    (d / "understanding.json").write_text("{not json")
    failed = []
    forgetting.forget_document_files(str(tmp_path), "call-larch.vtt", failed=failed)
    assert "re-reading notes" in failed
