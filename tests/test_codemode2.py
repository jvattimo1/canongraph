"""cg74 Code Mode 2: cited figures / safe SQL views / grep for scripts, saved recipes, and the lean
type definitions. Fictional memory (tests/codemode2_fixture.py); every name is invented.

DELIBERATE-BREAK notes (applied, seen to fail, restored):
* figures._Guard: letting `source in VIEWS` (a CTE named `figures`) stand in for our internal view
  fails test_a_cte_named_like_a_view_cannot_widen_the_views.
* recipes.status: dropping the document-version comparison fails test_a_changed_input_makes_the_recipe_stale.
* sqlite_log_store.redact_document: dropping the recipe_run delete fails
  test_redaction_removes_the_document_from_views_and_recipe_runs.
"""
import asyncio
import json

import pytest

pytest.importorskip("quickjs")

from tests.codemode2_fixture import mem  # noqa: E402,F401  (fixture)


def script(S, code, **kw):
    out = S.run_script(code, **kw)
    assert "error" not in out, out
    return out


def fig(S, **kw):
    out = S.figures(**kw)
    assert "error" not in out, out
    return out


# ── figures ──────────────────────────────────────────────────────────────────────────────────

def test_every_figure_row_carries_its_citation_period_and_basis(mem):
    out = fig(mem)
    assert out["row_count"] >= 8
    for r in out["rows"]:
        assert r["doc_id"] and r["locator"] and r["version_id"], r
        assert r["period"] and r["basis"] and isinstance(r["value"], (int, float)), r
        assert r["entity"] and r["measure"], r
    xl = [r for r in out["rows"] if r["doc_id"] == "ardent_model.xlsx"][0]
    assert xl["locator"] == "P&L!B2"                  # a cell stays a cell
    prose = [r for r in out["rows"] if r["doc_id"] == "ardent-note.md"][0]
    assert prose["locator"].startswith(("line", "chars"))


def test_figures_filters_by_measure_entity_period_scenario_and_source(mem):
    rev = fig(mem, measure="revenue")["rows"]
    assert {r["measure"] for r in rev} == {"revenue"}
    assert {r["entity"] for r in fig(mem, entity="brindle")["rows"]} == {"Brindle Tooling"}
    assert {r["period"] for r in fig(mem, period="FY25")["rows"]} == {"FY25"}
    fc = fig(mem, scenario="forecast")["rows"]
    assert fc and {r["basis"] for r in fc} == {"forecast"}
    assert {r["doc_id"] for r in fig(mem, source="corvane")["rows"]} == {"corvane-note.md",
                                                                           "corvane-model.md"}
    both = fig(mem, measure="revenue", entity="Ardent Fabrication", period="FY24",
               scenario="actual")["rows"]
    assert [r["value"] for r in both] == [120.0]
    # a measure phrase the store does not use is still found by a substring, and says so
    r = fig(mem, measure="ebit")
    assert r["rows"] and r["matched_as"]["measure"] == "contains"
    assert fig(mem, entity="nobody here")["rows"] == []


def test_latest_keeps_the_newest_period_per_entity_measure_and_basis(mem):
    out = fig(mem, measure="revenue", entity="Ardent Fabrication", latest=True)["rows"]
    got = {(r["basis"], r["period"]) for r in out}
    assert ("forecast", "FY25") in got and ("actual", "FY24") in got
    assert ("actual", "FY23") not in got              # an older actual period is not the latest


def test_a_disagreement_is_flagged_and_both_values_are_returned(mem):
    rows = fig(mem, entity="Corvane Dynamics", measure="revenue", period="FY24")["rows"]
    assert sorted(r["value"] for r in rows) == [29.5, 31.0]
    assert all(r.get("conflict") is True for r in rows)
    assert {r["doc_id"] for r in rows} == {"corvane-note.md", "corvane-model.md"}


def test_history_includes_replaced_values_and_the_default_does_not(mem):
    live = fig(mem, entity="Brindle Tooling", measure="revenue", period="FY25")["rows"]
    assert [r["value"] for r in live] == [72.0]
    hist = fig(mem, entity="Brindle Tooling", measure="revenue", period="FY25", history=True)["rows"]
    assert sorted(r["value"] for r in hist) == [70.0, 72.0]
    assert any(r.get("superseded_by") for r in hist)


def test_figures_are_deterministic_and_capped(mem):
    assert fig(mem) == fig(mem)
    small = fig(mem, limit=3)
    assert small["row_count"] == 3 and small["truncated"] is True and small["total"] > 3
    assert fig(mem, limit=10 ** 9)["row_count"] <= 500
    assert mem.figures(limit="many")["error"] == "limit must be a number"
    assert mem.sql("SELECT 1", limit="many")["error"] == "limit must be a number"
    assert mem.figures(limit=0)["row_count"] == 1                 # clamped to 1..cap, never zero rows asked


# ── sql ──────────────────────────────────────────────────────────────────────────────────────

def sql(S, q, **kw):
    return S.sql(q, **kw)


def test_sql_aggregates_over_figures_with_exact_citations(mem):
    out = sql(mem, "SELECT entity, SUM(value) AS total FROM figures WHERE measure = 'revenue' "
                   "AND basis = 'actual' AND period = 'FY24' GROUP BY entity ORDER BY entity")
    assert "error" not in out, out
    assert out["lineage"] == "exact"
    tot = {r["entity"]: r["total"] for r in out["rows"]}
    assert tot == {"Ardent Fabrication": 120.0, "Brindle Tooling": 64.0, "Corvane Dynamics": 60.5}
    for r in out["rows"]:
        assert r["_cites"], r                       # a citation on every row
        assert all(c["doc_id"] and c["locator"] for c in r["_cites"])
    corv = [r for r in out["rows"] if r["entity"] == "Corvane Dynamics"][0]
    assert {c["doc_id"] for c in corv["_cites"]} == {"corvane-note.md", "corvane-model.md"}


def test_sql_cites_joins_exactly_and_marks_ctes_derived(mem):
    out = sql(mem, "SELECT f.entity, d.source FROM figures f JOIN documents d ON d.doc_id = f.doc_id "
                   "WHERE f.measure = 'ebitda'")
    assert "error" not in out and out["rows"], out
    assert out["lineage"] == "exact" and all(r["_cites"] for r in out["rows"])
    # review fix I2: a CTE is not traced, so it is DERIVED - never a value-matched citation
    out = sql(mem, "WITH t AS (SELECT entity, value FROM figures WHERE measure='ebitda') "
                   "SELECT entity, value FROM t")
    assert out["rows"] and all(r["_cites"] == [] and r["_derived"] for r in out["rows"])
    assert out["lineage"] == "derived"               # said plainly: not cited for this shape


def test_sql_binds_parameters_and_never_splices_them(mem):
    out = sql(mem, "SELECT value FROM figures WHERE entity = ? AND period = ?",
              params=["Ardent Fabrication", "FY24"])
    assert sorted(r["value"] for r in out["rows"]) == [24.0, 120.0]
    out = sql(mem, "SELECT value FROM figures WHERE entity = :e AND measure = :m",
              params={"e": "Ardent Fabrication", "m": "ebitda"})
    assert [r["value"] for r in out["rows"]] == [24.0]
    inj = sql(mem, "SELECT value FROM figures WHERE entity = ?", params=["x' OR '1'='1"])
    assert inj["rows"] == []
    assert "error" in sql(mem, "SELECT 1", params=[{"a": 1}])


@pytest.mark.parametrize("q", [
    "SELECT * FROM event_log",
    "SELECT * FROM observation",
    "SELECT * FROM document",
    "SELECT * FROM proposal",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM figures, event_log",
    "SELECT payload FROM figures UNION ALL SELECT payload FROM event_log",
    "SELECT (SELECT payload FROM event_log LIMIT 1)",
    "WITH x AS (SELECT * FROM event_log) SELECT * FROM x",
    "SELECT load_extension('/tmp/x')",
    "SELECT readfile('/etc/passwd')",
    "SELECT randomblob(10)",
    "INSERT INTO figures VALUES (1)",
    "DELETE FROM event_log",
    "DROP VIEW figures",
    "UPDATE document SET text = ''",
    "PRAGMA table_info(observation)",
    "ATTACH DATABASE '/tmp/z.sqlite' AS z",
    "CREATE TABLE z (a)",
    "SELECT 1; DELETE FROM event_log",
    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r",
])
def test_sql_refuses_everything_but_a_select_over_the_views(mem, q):
    out = sql(mem, q)
    assert "error" in out and "rows" not in out, (q, out)
    st = mem._store()
    assert st.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"] > 0      # nothing was written
    assert st.query("SELECT COUNT(*) AS n FROM observation")[0]["n"] > 0


def test_a_cte_named_like_a_view_cannot_widen_the_views(mem):
    """SQLite reports a CTE as the 'view responsible' for what it reads: a CTE called `figures`
    must not inherit the permissions of ours."""
    for q in ("WITH figures AS (SELECT payload AS v FROM event_log) SELECT v FROM figures",
              "WITH documents AS (SELECT * FROM proposal) SELECT * FROM documents",
              "WITH figures AS (SELECT json_extract(payload, '$.text') AS v FROM event_log) "
              "SELECT v FROM figures"):
        out = sql(mem, q)
        assert "error" in out and "rows" not in out, (q, out)


def test_error_messages_never_reveal_the_internal_view_names(mem):
    out = sql(mem, "SELECT nonesuch FROM figures")
    assert "error" in out and "_cgv" not in json.dumps(out)


def test_sql_caps_rows_and_work(mem, monkeypatch):
    out = sql(mem, "SELECT entity FROM figures", limit=2)
    assert out["row_count"] == 2 and out["truncated"] is True
    monkeypatch.setenv("CG_TABLE_QUERY_MAX_STEPS", "10")
    out = sql(mem, "SELECT COUNT(*) FROM figures a, figures b, figures c, figures d, figures e")
    assert out.get("code") == "too_expensive", out


def test_sql_reads_the_extracted_tables_too(mem):
    cat = sql(mem, "SELECT sql_name, doc_id, row_count FROM tables ORDER BY sql_name")
    names = [r["sql_name"] for r in cat["rows"]]
    assert any("deals" in n for n in names), names
    deals = [n for n in names if "deals" in n][0]
    out = sql(mem, f'SELECT "stage", COUNT(*) AS n FROM "{deals}" GROUP BY "stage" ORDER BY "stage"')
    assert "error" not in out, out
    assert {r["stage"]: r["n"] for r in out["rows"]} == {"Active": 3, "Passed": 2}


def test_sql_documents_view_has_no_text(mem):
    out = sql(mem, "SELECT * FROM documents WHERE doc_id = 'ardent-note.md'")
    assert out["rows"] and "text" not in out["columns"]


# ── grep ─────────────────────────────────────────────────────────────────────────────────────

def test_grep_returns_hits_with_locators_and_exact_counts(mem):
    out = mem.grep("EBITDA")
    assert "error" not in out, out
    assert out["docs_matched"] >= 2 and out["matches"] >= 2
    docs = {h["doc_id"] for h in out["hits"]}
    assert "ardent-note.md" in docs and "ardent_model.xlsx" in docs
    xl = [h for h in out["hits"] if h["doc_id"] == "ardent_model.xlsx"][0]
    assert xl["locator"].startswith("P&L!A")         # the sheet row it lives on
    for h in out["hits"]:
        assert h["locator"] and h["text"]
    capped = mem.grep("revenue", max=1)
    assert len(capped["hits"]) == 1 and capped["matches"] > 1 and capped["truncated"] is True
    assert capped["matches"] == mem.grep("revenue")["matches"]       # counts ignore the hit cap
    assert sum(d["n"] for d in capped["by_doc"]) == capped["matches"]


def test_grep_can_be_limited_to_documents_and_is_case_sensitive_on_request(mem):
    out = mem.grep("revenue", docs=["brindle-note.md"])
    assert {h["doc_id"] for h in out["hits"]} == {"brindle-note.md"}
    assert mem.grep("REVENUE", ignore_case=False)["matches"] == 0
    assert mem.grep("nonesuchword")["matches"] == 0
    assert mem.grep("revenue", docs=["no-such-doc"]).get("unknown_docs") == ["no-such-doc"]


@pytest.mark.parametrize("pat", ["(a+)+$", "(a|aa)*b", "(.*)*x", r"(\w+\s?)+z", r"(a)\1",
                                 "(?=a)b", "a" * 300, "x*y*z*", ""])
def test_grep_refuses_patterns_that_could_run_away(mem, pat):
    out = mem.grep(pat)
    assert out.get("code") == "invalid_pattern", (pat, out)


def test_grep_accepts_ordinary_patterns(mem):
    for pat in (r"\bEBITDA\b.*\d+", r"FY2[45]", "Project (Falcon|Heron)", "a.*b", r"\$\d+\.\d+M"):
        assert "error" not in mem.grep(pat), pat


# ── the bindings inside run_script ───────────────────────────────────────────────────────────

def test_the_new_bindings_are_available_in_scripts(mem):
    out = script(mem, """
      const f = await cg.figures({measure: "revenue", entity: "Ardent Fabrication", latest: true});
      const s = await cg.sql({query: "SELECT COUNT(*) AS n FROM figures"});
      const g = await cg.grep({pattern: "covenant"});
      return {figs: f.rows.map(r => [r.period, r.value]), n: s.rows[0].n, hits: g.docs_matched};
    """)
    res = out["result"]
    assert res["n"] >= 8 and res["hits"] == 1 and res["figs"]
    docs = {c["doc_id"] for c in out["citations"]}
    assert docs & {"ardent-note.md", "brindle-note.md"}


def test_citations_flow_from_figures_into_the_script_result(mem):
    out = script(mem, 'const f = await cg.figures({entity: "Brindle Tooling", period: "FY24"}); '
                      'return f.rows.map(r => r.doc_id + " " + r.value);')
    assert out["result"] == ["brindle-note.md 64"]
    assert any(c["doc_id"] == "brindle-note.md" for c in out["citations"])


def test_write_verbs_are_still_not_bindings(mem):
    out = mem.run_script("return typeof cg.recipe_save + typeof cg.recipe_remove + typeof cg.ingest")
    assert out["result"] == "undefinedundefinedundefined"


def test_help_loads_types_on_demand(mem):
    out = script(mem, 'return await cg.help({topic: "figures"})')["result"]["text"]
    assert "figures(opts" in out and "latest?: boolean" in out
    summary = script(mem, "return await cg.help()")["result"]["text"]
    for name in ("figures", "sql", "grep", "recipe", "query", "tables"):
        assert name + "(" in summary
    assert "interface Cite" in script(mem, 'return await cg.help({topic: "types"})')["result"]["text"]
    assert "no binding" in script(mem, 'return await cg.help({topic: "zzz"})')["result"]["text"]


# ── recipes ──────────────────────────────────────────────────────────────────────────────────

REV = ('const f = await cg.figures({measure: "revenue", period: params.period, '
       'scenario: params.basis}); '
       'return {total: f.rows.reduce((a, r) => a + r.value, 0), n: f.rows.length};')
PARAMS = [{"name": "period", "type": "string", "default": "FY24"},
          {"name": "basis", "type": "string", "default": "actual"}]


def save(S, name="revenue-by-period", code=REV, **kw):
    kw.setdefault("description", "Total revenue of a period and basis")
    kw.setdefault("params", PARAMS)
    return S.recipe_save(name, code, **kw)


def test_a_recipe_is_saved_validated_listed_and_run(mem):
    r = save(mem)
    assert r["saved"] == "revenue-by-period" and r["version"] == 1 and r["validated"] is True
    assert r["first_run_recorded"] is True and r["example_result"]["n"] >= 4
    lst = mem.recipes()
    assert lst["count"] == 1 and lst["recipes"][0]["state"] == "fresh"
    shown = mem.recipes(name="revenue-by-period")["recipe"]
    assert shown["code"] == REV and shown["params"][0]["name"] == "period"
    run = mem.run_script(recipe="revenue-by-period", params={"period": "FY25", "basis": "forecast"})
    assert run["result"] == {"total": 150, "n": 1}
    assert run["recipe"] == {"name": "revenue-by-period", "version": 1}
    assert any(c["doc_id"] == "ardent-note.md" for c in run["citations"])   # recomputed this run


def test_a_script_that_does_not_run_is_not_saved(mem):
    bad = save(mem, name="broken", code="return await cg.nonesuch({})")
    assert bad.get("code") == "script_error" and "not saved" in bad["error"]
    assert mem.recipes()["count"] == 0
    syntax = save(mem, name="broken", code="return (")
    assert syntax.get("code") == "script_error"
    assert save(mem, name="x", code="").get("error")
    assert save(mem, name="Bad Name!!", code="return 1").get("saved") == "bad-name"


def test_params_are_checked_against_the_recipe(mem):
    save(mem)
    err = mem.run_script(recipe="revenue-by-period", params={"nope": 1})
    assert err["error"]["kind"] == "recipe" and "no param" in err["error"]["message"]
    out = mem.recipe("revenue-by-period", {"nope": 1})
    assert "no param" in out["error"]
    out = mem.recipe("revenue-by-period", {"period": 24})
    assert "must be a string" in out["error"]
    need = mem.recipe_save("needs-entity", 'return params.who', params=[{"name": "who", "type": "string"}])
    assert need["saved"] == "needs-entity" and need["validated"] is False     # no test value to run with
    assert "needs param" in mem.recipe("needs-entity")["error"]
    assert mem.recipe("needs-entity", {"who": "x"})["result"] == "x"
    assert "no recipe" in mem.recipe("nonesuch")["error"]


def test_versions_come_from_the_log_and_an_identical_save_is_not_a_new_one(mem):
    save(mem)
    again = save(mem)
    assert again["version"] == 1
    v2 = save(mem, code=REV + " // v2")
    assert v2["version"] == 2
    shown = mem.recipes(name="revenue-by-period")["recipe"]
    assert [v["version"] for v in shown["versions"]] == [1, 2]
    old = mem.recipes(name="revenue-by-period", version=1)["recipe"]
    assert old["code"] == REV and old["version"] == 1
    assert "no version" in mem.recipes(name="revenue-by-period", version=9)["error"]
    assert mem.recipes(name="revenue-by-period")["recipe"]["state"] in ("fresh", "edited")


def test_a_recipe_can_run_from_a_script_one_level_deep_only(mem):
    save(mem)
    out = script(mem, 'const r = await cg.recipe({name: "revenue-by-period", '
                      'params: {period: "FY24"}}); return r.result;')
    assert out["result"]["n"] >= 4
    assert any(c["doc_id"] for c in out["citations"])
    save(mem, name="inner", code="return 1", params=[])
    save(mem, name="outer", code='return await cg.recipe({name: "inner"})', params=[],
         validate=False)
    top = mem.run_script(recipe="outer")             # a recipe may run one recipe ...
    assert top["result"]["result"] == 1, top
    save(mem, name="deep", code='return await cg.recipe({name: "outer"})', params=[], validate=False)
    deep = mem.run_script(recipe="deep")             # ... but not a recipe that runs another
    assert "error" in deep and "cannot run another recipe" in json.dumps(deep), deep


def test_recipe_code_only_touches_read_bindings(mem):
    r = save(mem, name="sneaky", code="return typeof cg.recipe_save + typeof cg.ingest + typeof process",
             params=[])
    assert r["example_result"] == "undefinedundefinedundefined"
    bad = save(mem, name="sneakier", code="await cg.ingest({}); return 1", params=[])
    assert bad.get("code") == "script_error"


def test_a_changed_input_makes_the_recipe_stale(mem):
    save(mem)
    assert mem.recipes()["recipes"][0]["state"] == "fresh"
    mem.ingest_document("ardent-note.md", "Ardent Fabrication - revised note. Revenue is higher now.",
                        source="ardent-note.md")
    state = mem.recipes()["recipes"][0]
    assert state["state"] == "stale" and "ardent-note.md" in state["changed"]
    wc = mem.what_changed()
    assert any('recipe "revenue-by-period" is stale' in ln for ln in wc.get("stale_recipes", []))
    assert "Recipes out of date" in wc["text"]
    # running it again clears the flag, and the new run records the new versions
    run = mem.run_script(recipe="revenue-by-period")
    assert "error" not in run
    assert mem.recipes()["recipes"][0]["state"] in ("fresh", "maybe")


def test_a_removed_input_makes_the_recipe_stale_and_new_documents_make_it_maybe(mem):
    save(mem)
    mem.ingest_document("late-note.md", "A late note about nothing in particular.", source="late-note.md")
    st = mem.recipes()["recipes"][0]
    assert st["state"] == "maybe" and st["new_documents_total"] == 1
    mem.run_script(recipe="revenue-by-period")
    assert mem.recipes()["recipes"][0]["state"] == "fresh"
    mem.redact("brindle-note.md")        # its run record named the document: forgotten with it
    st = mem.recipes()["recipes"][0]
    assert st["state"] == "unrun" and st["last_run"] is None
    mem.run_script(recipe="revenue-by-period")
    assert mem.recipes()["recipes"][0]["state"] == "fresh"


def test_a_point_read_recipe_ignores_unrelated_new_documents(mem):
    mem.recipe_save("one-doc", 'const d = await cg.get_document({doc_id: "ardent-note.md"}); '
                               'return d.text.length', params=[])
    mem.ingest_document("late-note.md", "Another note.", source="late-note.md")
    assert mem.recipes()["recipes"][0]["state"] == "fresh"


def test_editing_the_code_marks_the_recipe_edited_until_it_runs(mem):
    save(mem)
    mem.recipe_save("revenue-by-period", REV + " // changed", description="d", params=PARAMS,
                    validate=False)
    assert mem.recipes()["recipes"][0]["state"] == "edited"
    mem.run_script(recipe="revenue-by-period")
    assert mem.recipes()["recipes"][0]["state"] == "fresh"


def test_replay_equals_incremental_for_recipes(mem):
    from canongraph.codemode import recipes as R
    save(mem)
    save(mem, code=REV + " // v2")
    mem.run_script(recipe="revenue-by-period")
    st = mem._store()

    def view():
        out = {}
        for n, r in R.fold(st).items():
            out[n] = (r["version"], r["code_sha"], [v["version"] for v in r["versions"]],
                      len(r["runs"]), R.status(st, r)["state"])
        return out
    before = view()
    st.rebuild_from_log() if hasattr(st, "rebuild_from_log") else st.replay()
    assert view() == before
    assert before["revenue-by-period"][0] == 2


def test_removing_a_recipe_retires_it_and_the_name_can_come_back(mem):
    save(mem)
    assert mem.recipe_remove("revenue-by-period") == {"removed": "revenue-by-period"}
    assert mem.recipes()["count"] == 0
    assert "no recipe" in mem.recipe("revenue-by-period")["error"]
    assert "no recipe" in mem.recipe_remove("revenue-by-period")["error"]
    assert save(mem)["version"] == 1                  # a fresh history


def test_redaction_removes_the_document_from_views_and_recipe_runs(mem):
    save(mem)
    st = mem._store()
    from canongraph.codemode import recipes as R
    assert len(R.cache_runs(st)) >= 1                 # runs live in the run cache, not the log
    mem.redact("ardent-note.md")
    assert "ardent-note.md" not in {r["doc_id"] for r in fig(mem)["rows"]}
    assert "ardent-note.md" not in json.dumps(sql(mem, "SELECT doc_id FROM figures"))
    assert "ardent-note.md" not in json.dumps(sql(mem, "SELECT doc_id FROM documents"))
    assert mem.grep("Mara Quillon")["matches"] == 0
    assert all("ardent-note.md" not in json.dumps(r) for r in R.cache_runs(st))
    run = mem.run_script(recipe="revenue-by-period")
    assert "ardent-note.md" not in json.dumps(run)


def test_runs_record_inputs_and_hashes_never_results_or_quotes(mem):
    save(mem)
    from canongraph.codemode import recipes as R
    p = R.cache_runs(mem._store())[-1]
    assert p["inputs"] and all(set(i) <= {"doc_id", "version_id", "fp"} for i in p["inputs"])
    # review fix I4: not even a hash of the result (it could confirm a guessed redacted value)
    assert "result" not in p and "result_sha" not in p and "quote" not in json.dumps(p)
    assert "figures" in p["reads"]


def test_a_read_only_server_runs_recipes_but_records_nothing(mem, monkeypatch):
    save(mem)
    st = mem._store()
    n = st.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"]
    monkeypatch.setenv("CG_READ_ONLY", "1")
    run = mem.run_script(recipe="revenue-by-period", params={"period": "FY25", "basis": "forecast"})
    assert run["result"]["n"] == 1
    assert st.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"] == n
    assert "error" in mem.recipe_save("x", "return 1")        # the write refuses at the call
    assert "error" in mem.recipe_remove("revenue-by-period")


def test_recipes_fail_closed_when_the_sandbox_cannot_confine(mem, monkeypatch):
    from canongraph.codemode import sandbox
    save(mem)
    st = mem._store()
    n = st.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"]
    monkeypatch.setattr(sandbox, "available", lambda: "no confinement here (simulated)")
    out = mem.run_script(recipe="revenue-by-period")
    assert out["error"]["kind"] == "unavailable"
    from canongraph.codemode import recipes as R
    runs = R.cache_runs(st)
    assert runs[0]["ok"] is True and runs[-1]["ok"] is False  # the refusal is recorded as a failure
    assert n == st.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"]      # never in the log


# ── the lean type definitions ────────────────────────────────────────────────────────────────

def _tools(S):
    return {t.name: t for t in asyncio.run(S.mcp.list_tools())}


def _slim_chars(S):
    tools = _tools(S)
    return sum(len(json.dumps({"name": t.name, "description": t.description or "",
                               "inputSchema": t.inputSchema}, separators=(",", ":")))
               for t in tools.values()) + len(S.mcp._mcp_server.instructions or "")


def test_the_slim_tool_list_is_about_two_thousand_tokens(mem, monkeypatch):
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    mem._register_read_tools()
    chars = _slim_chars(mem)
    assert chars <= 8830, chars                  # ~2.1k tokens at 4 chars/token (was ~18.5k chars; +40 for cg135 panel sigs, +31 for cg199's overview sig, +80 for e2's names sig and grep same_as)
    desc = _tools(mem)["run_script"].description
    assert "interface " not in desc and len(desc) <= 4200
    monkeypatch.setenv("CG_CODEMODE_TYPES", "full")
    mem._register_read_tools()
    assert _slim_chars(mem) > 2.5 * chars          # the escape hatch restores the full TypeScript


def test_read_api_pages_the_full_typescript_on_demand(mem, monkeypatch):
    from canongraph import slim
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    mem._register_read_tools()
    first = slim.read(doc="@api")
    assert "interface Cite" in first and "declare const cg" in first and "more:" in first
    one = slim.read(doc="@api:figures")
    assert "figures(opts" in one and "interface Cite" not in one
    page2 = slim.read(doc="@api", cursor=len(first.split("\n", 1)[1]) // 2)
    assert page2


def test_the_compact_list_names_every_binding(mem):
    from canongraph.codemode import dts
    from canongraph.codemode import registry as R
    text = dts.compact()
    for name in R.bindings():
        assert name in text, name
    assert dts.help_text("figures").startswith("  /**")


def test_the_generated_typescript_for_the_new_bindings_compiles():
    import shutil
    import subprocess
    import tempfile
    from canongraph.codemode import dts
    tsc = shutil.which("tsc")
    if not tsc:
        pytest.skip("tsc not installed")
    import os
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "api.d.ts"), "w") as f:
            f.write(dts.generate())
        r = subprocess.run([tsc, "--noEmit", "--strict", os.path.join(d, "api.d.ts")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout[-800:]


# ── later additions: collect, xt citations, DQS, legacy arm ──────────────────────────────────

def test_grep_collect_returns_every_distinct_match_with_counts(mem):
    out = mem.grep(r"Project ([A-Z][a-z]+)", ignore_case=False, collect=True, max=1)
    names = {v["value"]: v for v in out["values"]}
    assert set(names) >= {"Falcon", "Heron", "Egret", "Plover", "Avocet"}
    assert all(v["n"] >= 1 and v["docs"] for v in names.values())
    assert out["values_truncated"] is False and len(out["hits"]) == 1       # hits stay capped
    whole = mem.grep(r"FY2[45]", collect=True)
    assert {v["value"] for v in whole["values"]} == {"FY24", "FY25"}        # no group: the match


def test_sql_over_extracted_tables_cites_cells_and_binds_parameters(mem):
    tabs = sql(mem, "SELECT sql_name FROM tables WHERE doc_id = 'deals.csv'")["rows"]
    t = tabs[0]["sql_name"]
    out = sql(mem, f'SELECT "sponsor", SUM("size") AS total FROM "{t}" WHERE "stage" = ? '
                   'GROUP BY "sponsor" ORDER BY "sponsor"', params=["Active"])
    assert "error" not in out, out
    assert {r["sponsor"]: r["total"] for r in out["rows"]} == {"Larkspur Partners": 175,
                                                                 "Wyndham Capital": 45}
    for r in out["rows"]:
        assert r["_cites"] and all(c["doc_id"] == "deals.csv" and c["locator"] for c in r["_cites"])


def test_an_unknown_quoted_name_is_an_error_not_a_string(mem):
    """SQLite reads "no_such_column" as the text 'no_such_column' unless double-quoted strings are
    off; a silent literal turns a typo into a wrong answer."""
    import sqlite3
    if not hasattr(sqlite3.Connection, "setconfig"):
        pytest.skip("needs Python >= 3.12")
    out = sql(mem, 'SELECT "no_such_column" FROM figures')
    assert "error" in out and "rows" not in out


def test_the_legacy_switch_restores_the_pre_cg74_surface(mem, monkeypatch):
    from canongraph.codemode import registry as R
    monkeypatch.setenv("CG_CODEMODE_LEGACY", "1")
    monkeypatch.setenv("CG_CODEMODE_TYPES", "full")
    assert not set(R.CODEMODE2_VERBS) & set(R.bindings())
    mem._register_read_tools()
    desc = _tools(mem)["run_script"].description
    assert "interface Passage" in desc and "figures(" not in desc and "cg.recipe" not in desc
    out = mem.run_script("return typeof cg.figures + typeof cg.sql + typeof cg.grep")
    assert out["result"] == "undefinedundefinedundefined"
    monkeypatch.setenv("CG_MCP_TOOLS", "full")
    mem._register_read_tools()
    assert not set(R.CODEMODE2_VERBS) & set(_tools(mem))


def test_the_oracle_graders_follow_the_question_files():
    import importlib.util
    import os
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("cm2o", os.path.join(here, "scripts", "eval", "cm2_oracle.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m._num_ok({"value": 9.5, "tol_abs": 0.2, "tol_rel": 0}, 9.6)
    assert not m._num_ok({"value": 7, "tol_abs": 0, "tol_rel": 0}, 8)
    assert m._num_ok({"value": 1275, "tol_abs": 0, "tol_rel": 0.005}, 1280)
    spec = importlib.util.spec_from_file_location(
        "cm2d", os.path.join(here, "scripts", "eval", "cm2_oracle_dealflow.py"))
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    qs = d._questions()
    assert d.grade(qs["df_count_ic_declined"], 7) and not d.grade(qs["df_count_ic_declined"], 6)
    assert d.grade(qs["df_rank_firm_most_ic"], ["Healith Advisors"])
    assert not d.grade(qs["df_rank_firm_most_ic"], ["Birnard Securities"])
    assert set(d.ORACLES) <= set(qs)


# ── the slim surface reaches recipes through run_script and manage ───────────────────────────

def _call(S, name, args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def test_on_the_slim_surface_recipes_go_through_manage_and_run_script(mem, monkeypatch):
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    mem._register_read_tools()
    out = _call(mem, "manage", {"action": "recipe_save", "args": {
        "name": "ebitda-by-year", "code": 'const f = await cg.figures({measure: "ebitda"}); '
                                           'return f.rows.map(r => [r.period, r.value])',
        "description": "EBITDA by period"}})
    assert '"saved":"ebitda-by-year"' in out and '"validated":true' in out, out
    listing = _call(mem, "manage", {"action": "recipes"})
    assert "ebitda-by-year" in listing and '"state":"fresh"' in listing
    run = _call(mem, "run_script", {"recipe": "ebitda-by-year"})
    assert "FY24" in run and "cites:" in run and "ardent-note.md" in run, run
    assert "recipe_save" in _call(mem, "manage", {"action": "help"})
    mem.ingest_document("ardent-note.md", "Ardent Fabrication changed.", source="ardent-note.md")
    wc = _call(mem, "what_changed", {})
    assert 'recipe "ebitda-by-year" is stale' in wc, wc
    assert "error" in _call(mem, "manage", {"action": "recipe_remove", "args": {"name": "nope"}}).lower()
    assert "removed" in _call(mem, "manage", {"action": "recipe_remove", "args": {"name": "ebitda-by-year"}})


def test_slim_run_script_description_names_the_manage_action_and_lean_names_the_tool(mem, monkeypatch):
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    mem._register_read_tools()
    assert 'manage(action="recipe_save"' in _tools(mem)["run_script"].description
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    mem._register_read_tools()
    t = _tools(mem)
    assert "recipe_save({name" in t["run_script"].description and "recipe_save" in t
    assert t["recipe_save"].annotations.readOnlyHint is False


def test_the_compact_signature_of_every_common_binding_names_all_its_options():
    """The lean description must not hide an option an agent may need: the signature lists every
    option of a common binding (the rare ones are listed by name, their options on demand)."""
    import canongraph.server  # noqa: F401  (registers the verbs)
    from canongraph.codemode import dts
    from canongraph.codemode import registry as R
    for name, t in R.bindings().items():
        if name in dts.RARE:
            continue
        line = dts.compact_line(t)
        missing = [p.name for p in t.binding_params() if p.name not in line]
        assert not missing, (name, missing)


def test_the_deal_flow_runner_has_a_paired_legacy_arm_and_a_pinnable_skill(monkeypatch, tmp_path):
    import os
    import sys
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(here, "scripts", "eval"))
    try:
        import qa_eval_v2 as Q
    finally:
        sys.path.pop(0)
    new, old = Q.ARMS["codemode"], Q.ARMS["codemode_legacy"]
    assert new["tools"] == old["tools"] and new["guidance"] == old["guidance"]
    assert old["env"] == {"CG_MCP_TOOLS": "lean", "CG_CODEMODE_LEGACY": "1", "CG_CODEMODE_TYPES": "full"}
    pinned = tmp_path / "skill.md"
    pinned.write_text("---\nname: x\n---\npinned guidance")
    monkeypatch.setenv("QA_SKILL_FILE", str(pinned))
    assert Q.skill_text() == "pinned guidance"
