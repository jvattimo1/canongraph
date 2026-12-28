"""cg135 custom panels: format, versioning, running and shaping, state, redaction, export/import,
rebuild, approval on every tool surface, REST. All data invented (tests/codemode2_fixture.py)."""
import asyncio
import json

import pytest

from tests.codemode2_fixture import build
from canongraph import panels as P
from canongraph.codemode import recipes as R

REC = ('const f = await cg.figures({measure: "revenue", period: params.period}); '
       'return f.rows.map(r => ({entity: r.entity, period: r.period, value: r.value, '
       'doc_id: r.doc_id, locator: r.locator, done: true, day: "2026-03-01"}));')
PARAMS = [{"name": "period", "type": "string", "default": "FY24"}]
TABLE = {"type": "table", "options": {"columns": [
    {"key": "entity", "label": "Company"}, {"key": "value", "label": "Revenue", "format": "currency"}]}}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    S, ents = build(tmp_path, monkeypatch)
    S.ents = ents
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def recipe(S, name="rev", code=REC):
    r = S.recipe_save(name, code, description="Revenue rows", params=PARAMS)
    assert r.get("saved"), r
    return r


def d(**kw):
    base = {"name": "rev-table", "title": "Revenue", "recipe": "rev", "display": TABLE}
    base.update(kw)
    return base


def save(S, **kw):
    return S.panel_save(**{k: v for k, v in d(**kw).items()})


# ── format ───────────────────────────────────────────────────────────────────────────────────

GOOD = {
    "table": TABLE,
    "list": {"type": "list", "options": {"title": "entity", "detail": "period"}},
    "number": {"type": "number", "options": {"value": "value", "label": "Revenue", "format": "currency"}},
    "chart": {"type": "chart", "options": {"kind": "bar", "x": "entity", "y": ["value"]}},
    "timeline": {"type": "timeline", "options": {"date": "day", "label": "entity"}},
    "checklist": {"type": "checklist", "options": {"label": "entity", "done": "done"}},
}


@pytest.mark.parametrize("typ", list(GOOD))
def test_each_display_type_validates(typ):
    assert P.validate_display(GOOD[typ])["type"] == typ


@pytest.mark.parametrize("bad", [
    {"type": "pie", "options": {}},
    {"type": "table", "options": {"columns": []}},
    {"type": "table", "options": {"columns": [{"key": "a", "label": "A", "extra": 1}]}},
    {"type": "table", "options": {"columns": [{"key": "a", "label": "<b>A</b>"}]}},
    {"type": "table", "options": {"columns": [{"key": "a", "label": "see https://x.example"}]}},
    {"type": "table", "options": {"columns": [{"key": "a", "label": "A", "format": "html"}]}},
    {"type": "table", "options": {"columns": [{"key": "<script>", "label": "A"}]}},
    {"type": "table", "options": {"columns": [{"key": "a", "label": "A"}], "onclick": "x"}},
    {"type": "chart", "options": {"kind": "pie", "x": "a", "y": ["b"]}},
    {"type": "chart", "options": {"kind": "bar", "x": "a", "y": []}},
    {"type": "list", "options": {}},
    {"type": "number", "options": {"value": "v"}},
    {"type": "checklist", "options": {"label": "a"}},
    {"type": "timeline", "options": {"date": "a", "label": "b", "href": "x"}},
    {"type": "table", "options": {"columns": [{"key": "a", "label": "x" * 200}]}},
    {"type": "table", "extra": 1, "options": {"columns": [{"key": "a", "label": "A"}]}},
    "table",
])
def test_bad_displays_are_refused(bad):
    with pytest.raises(P.PanelError):
        P.validate_display(bad)


def test_definition_is_strict():
    ok = P.validate_definition(d())
    assert ok["recipe_version"] is None and ok["params"] == {}
    for bad in (d(name="Bad Name"), d(title=""), d(title="<i>x</i>"), d(recipe="No Way"),
                d(recipe_version=0), d(recipe_version=True), d(params=[1]), d(params={"a b": 1}),
                d(description="x" * 400), {**d(), "html": "<b>"}):
        with pytest.raises(P.PanelError):
            P.validate_definition(bad)


def test_the_log_refuses_an_invalid_event(mem):
    st = mem._store()
    with pytest.raises(Exception):
        R._append(st, "t", P.SAVED, {"name": "x", "title": "<b>", "recipe": "r",
                                     "display": TABLE, "actor": "t", "at": "now"})


# ── save, versions, removal ──────────────────────────────────────────────────────────────────

def test_save_versions_and_remove(mem):
    recipe(mem)
    a = save(mem)
    assert a["saved"] == "rev-table" and a["version"] == 1 and a["validated"] is True
    assert save(mem)["version"] == 1                               # same definition: no new version
    assert save(mem, title="Revenue by company")["version"] == 2
    lst = mem.panels()
    assert lst["count"] == 1 and lst["panels"][0]["state"] in ("fresh", "maybe")
    one = mem.panels("rev-table")["panel"]
    assert one["version"] == 2 and [v["version"] for v in one["versions"]] == [1, 2]
    assert mem.panel_remove("rev-table") == {"removed": "rev-table"}
    assert mem.panels()["count"] == 0
    assert mem.panel_remove("rev-table")["code"] == "not_found"
    assert save(mem)["version"] == 1                               # a name can be saved again


def test_save_needs_a_real_recipe_and_params(mem):
    assert "no recipe" in save(mem, recipe="ghost")["error"]
    recipe(mem)
    assert "no param" in save(mem, params={"nope": 1})["error"]
    assert "no version" in save(mem, recipe_version=9)["error"]
    assert mem.panels()["count"] == 0


def test_a_panel_that_does_not_fit_is_not_saved(mem):
    recipe(mem)
    bad = {"type": "table", "options": {"columns": [{"key": "missing", "label": "M"}]}}
    out = save(mem, display=bad)
    assert out["code"] == "does_not_fit" and "missing" in out["error"]
    assert mem.panels()["count"] == 0


# ── running ──────────────────────────────────────────────────────────────────────────────────

def test_run_shapes_rows_with_citations(mem):
    recipe(mem)
    save(mem)
    out = mem.panel("rev-table")
    assert out["problems"] == [] and out["rows"] and out["state"] == "fresh"
    assert set(out["rows"][0]["cells"]) == {"entity", "value"}
    assert all(r["cite"] and r["cite"]["doc_id"] and r["cite"]["locator"] for r in out["rows"])
    assert out["citations"] and out["uncited_rows"] == 0 and out["truncated"] is False
    assert out["title"] == "Revenue" and out["display"] == P.validate_display(TABLE) and out["ran_at"]


@pytest.mark.parametrize("typ", list(GOOD))
def test_every_display_type_runs(mem, typ):
    recipe(mem)
    assert not save(mem, display=GOOD[typ]).get("error")
    out = mem.panel("rev-table")
    assert out["problems"] == [] and out["rows"]
    assert len(out["rows"]) <= (1 if typ == "number" else 500)


def test_shape_array_rows_key_and_mismatches():
    disp = P.validate_display(TABLE)
    rows = [{"entity": "A", "value": 1}, {"entity": "B", "value": 2, "doc_id": "x.md", "locator": "p.1"}]
    a = P.shape(disp, rows)
    b = P.shape(disp, {"rows": rows})
    assert a == b and a["uncited_rows"] == 1 and a["rows"][1]["cite"] == {"doc_id": "x.md", "locator": "p.1"}
    for result, needle in (("text", "returned text"), ({"a": 1}, "returned an object"), ([1], "not an object"),
                           ([{"entity": "A"}], "no field 'value'"),
                           ([{"entity": "A", "value": "n/a"}], "not a number"),
                           ([{"entity": {"x": 1}, "value": 1}], "nested")):
        s = P.shape(disp, result)
        assert s["rows"] == [] and needle in " ".join(s["problems"]), (result, s)


def test_shape_formats_and_caps():
    dl = P.validate_display(GOOD["timeline"])
    assert "not a date" in P.shape(dl, [{"day": "soon", "entity": "A"}])["problems"][0]
    ck = P.validate_display(GOOD["checklist"])
    assert "true or false" in P.shape(ck, [{"entity": "A", "done": "yes"}])["problems"][0]
    many = [{"entity": f"e{i}", "value": i} for i in range(700)]
    s = P.shape(P.validate_display(TABLE), many)
    assert len(s["rows"]) == 500 and s["truncated"] is True
    ch = P.shape(P.validate_display(GOOD["chart"]), many)
    assert len(ch["rows"]) == 200 and ch["truncated"] is True
    long = P.shape(P.validate_display(TABLE), [{"entity": "z" * 900, "value": 1}])
    assert len(long["rows"][0]["cells"]["entity"]) == 300 and long["truncated"] is True


def test_a_failing_recipe_is_a_problem_not_an_exception(mem):
    recipe(mem)
    save(mem)
    mem.recipe_save("rev", "throw new Error('boom')", description="Revenue rows", params=PARAMS,
                    validate=False)
    out = mem.panel("rev-table")
    assert out["rows"] == [] and "boom" in out["problems"][0] and "failed" in out["problems"][0]
    mem.recipe_save("rev", "return 5;", description="Revenue rows", params=PARAMS)
    out = mem.panel("rev-table")
    assert out["rows"] == [] and "array of objects" in out["problems"][0]
    assert "error" in mem.panel("ghost")


def test_a_too_big_result_draws_nothing(mem):
    recipe(mem)
    save(mem)
    mem.recipe_save("rev", 'return Array.from({length: 40000}, (_, i) => ({entity: "e" + i, value: i}));',
                    description="Revenue rows", params=PARAMS, validate=False)
    out = mem.panel("rev-table")
    assert out["rows"] == [] and "too much" in out["problems"][0]


# ── state ────────────────────────────────────────────────────────────────────────────────────

def test_state_is_the_recipes(mem):
    recipe(mem)
    save(mem)
    mem.panel("rev-table")
    assert mem.panels("rev-table")["panel"]["state"] == mem.recipes("rev")["recipe"]["state"] == "fresh"
    mem.ingest_document("ardent-note.md", "Ardent Fabrication - management note, March 2026\n\n"
                        "Ardent Fabrication reported revenue of $121.0M for FY24.", source="ardent-note.md")
    assert mem.recipes("rev")["recipe"]["state"] == "stale"
    assert mem.panels()["panels"][0]["state"] == "stale"
    # what_changed names the recipe once and says which panel it feeds
    lines = R.stale_lines(mem._store())
    assert len(lines) == 1 and 'recipe "rev"' in lines[0] and '"rev-table"' in lines[0]


def test_unrun_and_edited_and_removed_recipe_states(mem):
    recipe(mem)
    save(mem)
    assert mem.panels()["panels"][0]["state"] == "fresh"           # the save test-run recorded one
    mem.recipe_save("rev", REC + " ", description="Revenue rows", params=PARAMS, validate=False)
    assert mem.panels()["panels"][0]["state"] == "edited"
    mem.recipe_remove("rev")
    out = mem.panel("rev-table")
    assert out["state"] == "recipe_removed" and out["rows"] == [] and "no longer saved" in out["problems"][0]
    assert mem.panels()["panels"][0]["state"] == "recipe_removed"


def test_a_pinned_older_version_runs_and_reads_as_edited(mem):
    recipe(mem)
    mem.recipe_save("rev", REC.replace("done: true", "done: false"), description="Revenue rows", params=PARAMS)
    save(mem, recipe_version=1)
    out = mem.panel("rev-table")
    assert out["problems"] == [] and out["state"] == "edited" and out["notes"]


# ── redaction ────────────────────────────────────────────────────────────────────────────────

def test_redaction_withholds_a_panel_that_names_the_document(mem):
    recipe(mem)
    save(mem, name="brindle-view", title="Brindle Tooling revenue", description="from brindle-note.md")
    save(mem, name="plain-view", title="Revenue")
    mem.redact("brindle-note.md")
    by = {p["name"]: p for p in mem.panels()["panels"]}
    held = [p for p in by.values() if p.get("withheld")]
    assert len(held) == 1 and held[0]["title"] == "withheld" and held[0]["state"] == "withheld"
    assert "Brindle" not in json.dumps(mem.panels())
    out = mem.panel(held[0]["name"])
    assert out["rows"] == [] and out["state"] == "withheld" and "withheld" in out["problems"][0]
    row = mem._store().query("SELECT payload FROM event_log WHERE kind='panel_saved'")
    assert "Brindle" not in json.dumps([r["payload"] for r in row])


def test_a_quarantined_recipe_withholds_the_panel(mem):
    mem.recipe_save("brindle-rev", 'return [{entity: "Brindle Tooling", value: 1}]', description="x")
    mem.panel_save(name="b-view", title="Revenue", recipe="brindle-rev", display=TABLE)
    mem.redact("brindle-note.md")
    out = mem.panel("b-view")
    assert out["rows"] == [] and out["state"] in ("withheld", "recipe_removed")


# ── rebuild, export / import ─────────────────────────────────────────────────────────────────

def test_rebuild_gives_the_same_panels(mem):
    recipe(mem)
    save(mem)
    save(mem, name="second", title="Again", display=GOOD["list"])
    mem.panel_remove("second")
    before = P.fold(mem._store())
    mem._store().rebuild_from_log() if hasattr(mem._store(), "rebuild_from_log") else None
    assert P.fold(mem._store()) == before and list(before) == ["rev-table"]


def test_export_import_keeps_panels(tmp_path, monkeypatch):
    import canongraph.server as S
    from canongraph import portable, profile as PR
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CANONGRAPH_EXPORT_DIR", str(tmp_path / "out"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    PR.create_profile("atlas", topology_src="topologies/tech-diligence.yaml")
    PR.set_active_profile("atlas")
    S._reset_backend()
    try:
        S.ingest_document("memo.md", "Harbor Analytics runs on Postgres.", source="memo.md")
        assert S.recipe_save("rows", 'return [{entity: "Harbor", value: 3}]', description="d")["saved"]
        assert S.panel_save(name="rows-view", title="Rows", recipe="rows", display=TABLE)["saved"]
        out = portable.export_archive("atlas")
        res = portable.import_archive(out["path"], name="atlas-copy")
        PR.set_active_profile(res.get("name") or "atlas-copy")
        S._reset_backend()
        lst = S.panels()
        assert lst["count"] == 1 and lst["panels"][0]["name"] == "rows-view"
        assert lst["panels"][0]["title"] == "Rows"
        assert S.panel("rows-view")["rows"][0]["cells"] == {"entity": "Harbor", "value": 3}
    finally:
        S._reset_backend()


# ── approval on both surfaces ────────────────────────────────────────────────────────────────

class Ctx:
    def __init__(self, allow=True, action="accept"):
        self.allow, self.action, self.asked = allow, action, []

    async def elicit(self, message, schema):
        self.asked.append(message)
        data = schema(allow=self.allow) if self.action == "accept" else None
        return type("R", (), {"action": self.action, "data": data})()


@pytest.mark.parametrize("mode", ["lean", "slim"])
def test_save_and_remove_need_the_person(mem, monkeypatch, mode):
    from canongraph import slim
    monkeypatch.setenv("CG_MCP_TOOLS", mode)
    mem._register_read_tools()
    mem._register_write_tools()
    recipe(mem)
    args = d()

    def call(tool, a, ctx):
        if mode == "slim":
            return asyncio.run(slim.manage_tool(tool, a, None, ctx))
        return asyncio.run(mem.mcp._tool_manager._tools[tool].fn(ctx=ctx, **a))

    for ctx in (Ctx(action="decline"), Ctx(allow=False)):
        out = call("panel_save", args, ctx)
        assert "said no" in str(out)
        assert mem.panels()["count"] == 0
    out = call("panel_save", args, None)      # cg137: no prompt possible = a proposal, not a panel
    assert "Overview to approve it" in str(out) and mem.panels()["count"] == 0
    ctx = Ctx()
    out = call("panel_save", args, ctx)
    assert mem.panels()["count"] == 1, out
    q = ctx.asked[0]
    assert "Revenue" in q and "table" in q and 'recipe "rev"' in q and "Allow it?" in q
    # refused without the prompt, with the way the person can allow it
    out = call("panel_remove", {"name": "rev-table"}, None)
    assert "CG_AGENT_REMOVALS=allow" in str(out) and "remove the panel themselves" in str(out) \
        and mem.panels()["count"] == 1
    ctx = Ctx()
    call("panel_remove", {"name": "rev-table"}, ctx)
    assert mem.panels()["count"] == 0 and "rev-table" not in ctx.asked[0] and "Revenue" in ctx.asked[0]
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    ctx = Ctx()
    call("panel_save", args, ctx)
    assert ctx.asked == [] and mem.panels()["count"] == 1


def test_the_direct_functions_are_unguarded_and_read_only_refuses(mem, monkeypatch):
    recipe(mem)
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert "error" in save(mem) and "error" in mem.panel_remove("x")


# ── REST ─────────────────────────────────────────────────────────────────────────────────────

def test_rest_routes(mem):
    from starlette.testclient import TestClient
    recipe(mem)
    save(mem)
    from canongraph.server_rest import build_rest_app
    c = TestClient(build_rest_app())
    lst = c.get("/v1/panels").json()
    assert lst["count"] == 1 and lst["panels"][0]["name"] == "rev-table"
    one = c.get("/v1/panels/rev-table").json()
    assert one["display"]["type"] == "table" and one["recipe"] == "rev" and "versions" in one
    run = c.post("/v1/panels/rev-table/run", json={}).json()
    assert run["rows"] and run["problems"] == []
    assert c.get("/v1/panels/ghost").status_code == 404
    assert c.post("/v1/panels/ghost/run", json={}).status_code == 404
    assert c.post("/v1/panels/rev-table/remove", json={}).json() == {"removed": "rev-table"}
    assert c.get("/v1/panels").json()["count"] == 0
    save(mem)
    assert c.delete("/v1/panels/rev-table").status_code == 200
    assert c.delete("/v1/panels/rev-table").status_code == 404


def test_a_currency_code_is_three_capital_letters_and_optional():
    from canongraph import panels as P
    ok = P.validate_display({"type": "table", "options": {"columns": [
        {"key": "value", "label": "Revenue", "format": "currency", "currency": "EUR"}]}})
    assert ok["options"]["columns"][0]["currency"] == "EUR"
    assert P.validate_display({"type": "number", "options": {
        "value": "value", "label": "Revenue", "format": "currency", "currency": "GBP"}})["options"]["currency"] == "GBP"
    for bad in ("eur", "EURO", "$", 12, "<b>"):
        with pytest.raises(P.PanelError):
            P.validate_display({"type": "chart", "options": {"kind": "bar", "x": "k", "y": ["value"],
                                                           "format": "currency", "currency": bad}})
