"""cg74 Code Mode 2: regression tests for the review's findings (.superpowers/sdd/codemode2-review.md),
one block per finding, each using the review's own probe. Fictional memory
(tests/codemode2_fixture.py); every name is invented.
"""
import json
import threading
import time

import pytest

pytest.importorskip("quickjs")

from tests.codemode2_fixture import mem, obs  # noqa: E402,F401  (fixture)

PROBES = ["(a*){20}b", "(?:a|aa){1,60}b", ".{0,1000}.{0,1000}.{0,1000}x", r"(\w*){12}!"]


# ── C1: no user regex runs unbounded in the server process ───────────────────────────────────

@pytest.mark.parametrize("pat", PROBES)
def test_c1_the_static_check_refuses_the_review_probes(mem, pat):
    out = mem.grep(pat)
    assert out.get("code") == "invalid_pattern", (pat, out)


@pytest.mark.parametrize("pat", PROBES)
def test_c1_a_runaway_pattern_is_killed_and_the_server_stays_responsive(mem, monkeypatch, pat):
    """Even with the static check switched OFF, the probe runs in the killable matcher: the server's
    other requests answer within 1 s while it runs, and the call ends with a clear error."""
    from canongraph.codemode import grep as G
    monkeypatch.setattr(G, "check_pattern", lambda p: None)
    monkeypatch.setenv("CG_GREP_BATCH_S", "2")
    mem.ingest_document("runaway.md", "Runaway probe\n\n" + "a" * 1000 + "\n", source="runaway.md")
    box = {}

    def go():
        box["out"] = mem.grep(pat, docs=["runaway.md"])

    t0 = time.monotonic()
    th = threading.Thread(target=go, daemon=True)
    th.start()
    time.sleep(0.3)                                  # the match is under way in the child
    lat = []
    for _ in range(3):
        s = time.monotonic()
        fig = mem.figures(entity="Brindle Tooling")   # another request, served meanwhile
        lat.append(time.monotonic() - s)
        assert fig["rows"], fig
    assert max(lat) < 1.0, lat
    th.join(15)
    assert not th.is_alive()
    took = time.monotonic() - t0
    out = box["out"]
    assert out.get("code") == "pattern_too_expensive", out
    assert "too expensive" in out["error"]
    assert took < 8, took
    # the matcher was replaced: an ordinary pattern works right after
    ok = mem.grep("Covenant headroom")
    assert ok["matches"] == 1 and ok["complete"] is True


# ── M3: grep claims completeness / exactness only when true ──────────────────────────────────

def test_m3_grep_says_when_its_counts_are_not_the_whole_memory(mem, monkeypatch):
    from canongraph.codemode import grep as G
    full = mem.grep("revenue")
    assert full["complete"] is True and "note" not in full
    monkeypatch.setattr(G, "DOC_CAP", 2)
    cut = mem.grep("revenue")
    assert cut["complete"] is False and cut["docs_scanned"] <= 2
    assert "only the first" in cut["note"]


def test_m3_matches_count_lines_and_collect_counts_occurrences(mem):
    mem.ingest_document("twice.md", "Twice\n\nQuillon met Quillon.\n", source="twice.md")
    out = mem.grep("Quillon", docs=["twice.md"], collect=True)
    assert out["matches"] == 1 and out["occurrences"] == 2


def test_m3_a_non_numeric_max_is_an_error_not_an_exception(mem):
    out = mem.grep("revenue", max="lots")
    assert out.get("code") == "invalid_request"


# ── I1 / I2: a citation is exact only when its lineage is proven; never a value match ────────

def _docs_of(row):
    return {c["doc_id"] for c in row["_cites"]}


def test_i1_a_scalar_subquery_from_another_entity_is_derived_not_cited(mem):
    out = mem.sql("SELECT (SELECT value FROM figures WHERE entity='Brindle Tooling' AND period='FY24') "
                  "AS brindle_fy24 FROM documents WHERE doc_id='ardent-note.md'")
    assert "error" not in out, out
    assert out["rows"][0]["brindle_fy24"] == 64.0
    assert out["lineage"] == "derived" and out["derived"] == 1
    assert out["rows"][0]["_cites"] == [] and out["rows"][0]["_derived"] is True
    agg = mem.sql("SELECT (SELECT SUM(value) FROM figures WHERE entity='Corvane Dynamics') AS s, "
                  "count(*) AS n FROM documents WHERE doc_id='deals.csv'")
    assert agg["lineage"] == "derived" and agg["rows"][0]["_cites"] == []


def test_i1_a_filtering_subquery_keeps_exact_lineage_of_the_outer_rows(mem):
    out = mem.sql("SELECT entity, value FROM figures WHERE measure='revenue' AND doc_id IN "
                  "(SELECT doc_id FROM documents WHERE doc_id LIKE 'brindle%') ORDER BY value")
    assert out["lineage"] == "exact"
    for r in out["rows"]:
        assert _docs_of(r) == {"brindle-note.md"}


def test_i2_an_aggregate_cites_its_input_rows_never_a_coincidental_value(mem):
    out = mem.sql("SELECT COUNT(*)*12 AS x FROM figures f JOIN entities e ON e.entity_id = f.entity_id "
                  "WHERE e.name='Brindle Tooling'")
    assert out["lineage"] == "exact", out
    row = out["rows"][0]
    assert row["x"] == 24
    assert _docs_of(row) == {"brindle-note.md"}          # NOT Ardent's 24.0 EBITDA
    assert row["_inputs"] == 2
    assert all(c.get("measure") != "ebitda" for c in row["_cites"])


def test_i2_distinct_cites_only_the_rows_of_its_own_filter(mem):
    out = mem.sql("SELECT DISTINCT period FROM figures WHERE entity='Brindle Tooling' AND basis='actual'")
    assert out["lineage"] == "exact", out
    assert [r["period"] for r in out["rows"]] == ["FY24"]
    assert _docs_of(out["rows"][0]) == {"brindle-note.md"}   # no Ardent rows by the period string


def test_i2_a_grouped_join_cites_every_input_of_each_sum(mem):
    out = mem.sql("SELECT f.entity, SUM(f.value) AS s FROM figures f JOIN entities e "
                  "ON e.entity_id = f.entity_id WHERE f.measure='revenue' GROUP BY f.entity "
                  "ORDER BY f.entity")
    assert out["lineage"] == "exact"
    by = {r["entity"]: r for r in out["rows"]}
    ard = by["Ardent Fabrication"]
    assert ard["s"] == 370.5 and ard["_inputs"] == 3
    assert {c["measure"] for c in ard["_cites"]} == {"revenue"}           # never the EBITDA row
    assert {(c["period"], c["doc_id"]) for c in ard["_cites"]} == {
        ("FY23", "ardent_model.xlsx"), ("FY24", "ardent-note.md"), ("FY25", "ardent-note.md")}


def test_i2_an_xt_table_joined_with_the_views_cites_its_cells(mem):
    deals = [r["sql_name"] for r in mem.sql("SELECT sql_name FROM tables")["rows"]
             if "deals" in r["sql_name"]][0]
    out = mem.sql(f'SELECT d."deal", d."size", t.doc_id FROM "{deals}" d JOIN tables t '
                  f"ON t.sql_name = '{deals}' WHERE d.\"stage\" = 'Passed' ORDER BY d.\"deal\"")
    assert "error" not in out, out
    assert out["lineage"] == "exact", out
    for r in out["rows"]:
        locs = {c.get("locator") for c in r["_cites"] if c["doc_id"] == "deals.csv"}
        assert any(l and "row" in str(l) or "!" in str(l) for l in locs), r   # cells, not a table


def test_i2_a_cte_is_derived_and_counted_uncited(mem):
    out = mem.sql("WITH t AS (SELECT entity, value FROM figures WHERE measure='ebitda') "
                  "SELECT entity, value FROM t")
    assert out["lineage"] == "derived" and out["derived"] == len(out["rows"]) >= 1
    assert all(r["_cites"] == [] for r in out["rows"])


# ── M1: one function call cannot allocate without bound ──────────────────────────────────────

def test_m1_printf_cannot_build_a_huge_string(mem):
    import time
    t = time.monotonic()
    out = mem.sql("SELECT length(printf('%.*c', 900000000, 'x')) AS n FROM figures LIMIT 1")
    assert time.monotonic() - t < 2
    assert "error" in out or out["rows"][0]["n"] is None, out        # capped, never 900 MB
    ok = mem.sql("SELECT length(printf('%.*c', 1000, 'x')) AS n FROM figures LIMIT 1")
    assert ok["rows"][0]["n"] == 1000


def test_counting_the_documents_view_is_allowed_but_base_tables_stay_closed(mem):
    out = mem.sql("SELECT count(*) AS n FROM documents")
    assert "error" not in out, out
    assert out["rows"][0]["n"] == 6
    for q in ("SELECT count(*) FROM event_log", "SELECT count(*) FROM document",
              "SELECT 1 FROM proposal LIMIT 1"):
        assert "error" in mem.sql(q), q


# ── M4: figures say when they were cut ───────────────────────────────────────────────────────

def test_m4_latest_says_when_it_saw_only_part_of_the_figures(mem, monkeypatch):
    from canongraph.codemode import figures as F
    monkeypatch.setattr(F, "FETCH_CAP", 2)
    out = mem.figures(measure="revenue", latest=True)
    assert out["truncated"] is True and "only the first 2" in out["note"]
    monkeypatch.setattr(F, "FETCH_CAP", 5000)
    full = mem.figures(measure="revenue", latest=True)
    assert full["truncated"] is False and "note" not in full


def test_m4_a_conflict_is_flagged_even_when_the_other_reading_is_off_the_page(mem):
    out = mem.figures(entity="Corvane Dynamics", measure="revenue", period="FY24", limit=1)
    assert out["row_count"] == 1 and out["rows"][0].get("conflict") is True


def test_m4_entity_and_source_wildcards_match_themselves(mem):
    assert mem.figures(entity="%")["rows"] == []
    assert mem.figures(source="%")["rows"] == []
    assert {r["doc_id"] for r in mem.figures(source="_")["rows"]} == {"ardent_model.xlsx"}
    assert mem.figures(source="brindle")["rows"]


# ── I3: staleness notices every change to what the recipe read ──────────────────────────────

BRINDLE = ('const f = await cg.figures({entity: "Brindle Tooling", measure: "revenue"}); '
           'return f.rows.map(r => [r.period, r.value]);')


def _state(S, name):
    return [r for r in S.recipes()["recipes"] if r["name"] == name][0]


def test_i3_a_new_figure_on_an_existing_version_makes_the_recipe_stale(mem):
    mem.recipe_save("brindle-rev", BRINDLE, params=[])
    first = mem.run_script(recipe="brindle-rev")["result"]
    assert sorted(first) == [["FY24", 64.0], ["FY25", 72.0]]
    assert _state(mem, "brindle-rev")["state"] == "fresh"
    # the review's probe: a new FY23 observation on the SAME brindle-note.md version
    obs(mem, mem.ents["Brindle Tooling"], "revenue", "FY23", "actual", 55.0, "brindle-note.md",
        "Brindle Tooling revenue")
    st = _state(mem, "brindle-rev")
    assert st["state"] == "stale" and st["figures_changed"] == ["brindle-note.md"], st
    wc = mem.what_changed()
    assert any('"brindle-rev" is stale' in ln and "figures" in ln for ln in wc["stale_recipes"])
    again = mem.run_script(recipe="brindle-rev")["result"]
    assert sorted(again) == [["FY23", 55.0], ["FY24", 64.0], ["FY25", 72.0]]
    assert _state(mem, "brindle-rev")["state"] == "fresh"


def test_i3_a_figure_arriving_on_a_document_it_did_not_read_makes_a_population_recipe_maybe(mem):
    mem.recipe_save("brindle-rev", BRINDLE, params=[])
    obs(mem, mem.ents["Brindle Tooling"], "revenue", "FY26", "forecast", 80.0, "corvane-note.md",
        "Corvane Dynamics revenue")      # attributed to Brindle, on a note the recipe never read
    st = _state(mem, "brindle-rev")
    assert st["state"] == "maybe" and st.get("data_changes", 0) >= 1, st


def test_i3_a_cut_input_list_makes_the_recipe_maybe_when_data_changes(mem, monkeypatch):
    from canongraph.codemode import recipes as R
    monkeypatch.setattr(R, "MAX_INPUTS", 1)
    code = ('const a = await cg.get_document({doc_id: "ardent-note.md"}); '
            'const b = await cg.get_document({doc_id: "brindle-note.md"}); '
            'return a.text.length + b.text.length')
    mem.recipe_save("two-docs", code, params=[])
    from canongraph.codemode import recipes as R2
    run = R2.cache_runs(mem._store())[-1]
    assert run["inputs_total"] == 2 and len(run["inputs"]) == 1
    assert _state(mem, "two-docs")["state"] == "fresh"           # nothing changed yet
    mem.ingest_document("late-note.md", "A late note.", source="late-note.md")
    assert _state(mem, "two-docs")["state"] == "maybe"             # point reads, but the list was cut


# ── M2: an unchanged re-run appends nothing; a long description is not re-saved ───────────────

def _n_events(S, kind=None):
    if kind == "recipe_run":                       # runs live in the run cache, not the log
        from canongraph.codemode import recipes as R
        return len(R.cache_runs(S._store()))
    q = "SELECT COUNT(*) AS n FROM event_log" + (" WHERE kind = ?" if kind else "")
    return S._store().query(q, (kind,) if kind else ())[0]["n"]


def test_m2_an_unchanged_rerun_appends_nothing_and_a_changed_one_does(mem):
    mem.recipe_save("brindle-rev", BRINDLE, params=[])
    n = _n_events(mem, "recipe_run")
    for _ in range(3):
        assert "error" not in mem.run_script(recipe="brindle-rev")
    assert _n_events(mem, "recipe_run") == n                       # dedup works
    obs(mem, mem.ents["Brindle Tooling"], "revenue", "FY23", "actual", 55.0, "brindle-note.md",
        "Brindle Tooling revenue")
    mem.run_script(recipe="brindle-rev")
    assert _n_events(mem, "recipe_run") == n + 1
    mem.run_script(recipe="brindle-rev", )
    assert _n_events(mem, "recipe_run") == n + 1


def test_m2_resaving_a_long_description_is_not_a_new_event(mem):
    long = "Total revenue " * 60                                     # > 500 characters
    mem.recipe_save("long-desc", "return 1", description=long, params=[])
    n = _n_events(mem, "recipe_saved")
    mem.recipe_save("long-desc", "return 1", description=long, params=[])
    assert _n_events(mem, "recipe_saved") == n


# ── I4: redaction / purge reach saved recipes ────────────────────────────────────────────────

COVENANT = "return await cg.grep({pattern: 'Covenant headroom', docs: ['brindle-note.md']});"


def _recipe_payloads(S):
    from canongraph.codemode import recipes as R
    return [r["payload"] for r in S._store().query(
        "SELECT payload FROM event_log WHERE kind IN ('recipe_saved', 'recipe_run', 'recipe_removed')")
    ] + [json.dumps(r) for r in R.cache_runs(S._store())]


def _assert_no_trace(S, *terms):
    blob = "\n".join(_recipe_payloads(S)).lower()
    for t in terms:
        assert t.lower() not in blob, t
    shown = json.dumps(S.recipes()).lower()
    for t in terms:
        assert t.lower() not in shown, t


def test_i4_redaction_quarantines_a_recipe_that_named_or_quoted_the_document(mem):
    r = mem.recipe_save("brindle-covenant", COVENANT,
                        description="covenant mentions in brindle-note.md", params=[])
    assert r["saved"] == "brindle-covenant"
    mem.recipe_save("revenue-by-period", 'const f = await cg.figures({measure: "revenue"}); '
                    'return f.rows.length', description="How many revenue figures", params=[])
    mem.redact("brindle-note.md")
    _assert_no_trace(mem, "brindle-note.md", "Covenant headroom", "brindle")
    lst = {x["name"]: x for x in mem.recipes()["recipes"]}
    held = [x for n, x in lst.items() if n.startswith("withheld-")]
    assert len(held) == 1 and held[0]["description"] == "withheld: referenced redacted content"
    assert held[0]["state"] == "unrun"
    out = mem.run_script(recipe=held[0]["name"])
    assert "withheld" in json.dumps(out["error"])
    # an unrelated recipe keeps its code; its run read the document, so it is unrun (not stale
    # on an older run)
    keep = mem.recipes(name="revenue-by-period")["recipe"]
    assert "cg.figures" in keep["code"] and keep["state"] == "unrun"
    # replay does not bring anything back
    mem._projector().rebuild_from_log()
    _assert_no_trace(mem, "brindle-note.md", "Covenant headroom")


def test_i4_a_quote_or_a_term_only_the_document_had_is_withheld_but_common_words_are_not(mem):
    mem.recipe_save("ebitda-check", 'return await cg.grep({pattern: "Mara Quillon"})',
                    description="who flagged the capex risk", params=[])
    mem.recipe_save("ebitda-plain", 'return await cg.grep({pattern: "revenue"})',
                    description="revenue mentions", params=[])
    mem.redact("ardent-note.md")
    payloads = "\n".join(_recipe_payloads(mem))
    assert "Quillon" not in payloads                       # a name only that note held
    plain = mem.recipes(name="ebitda-plain")["recipe"]
    assert plain["code"] == 'return await cg.grep({pattern: "revenue"})'   # in other documents too


def test_i4_cut_runs_and_result_hashes_do_not_survive_a_redaction(mem, monkeypatch):
    from canongraph.codemode import recipes as R
    st = mem._store()
    mem.recipe_save("one", "return 1", params=[])
    rec = R.fold(st)["one"]
    # a legacy run EVENT that kept a result hash, and a cached run whose input list was cut
    R._append(st, "assistant", R.RUN, {
        "name": "one", "version": rec["version"], "code_sha": rec["code_sha"], "params_sha": "x",
        "inputs": [], "inputs_total": 0, "reads": [], "head_event_id": 0, "result_sha": "abcd",
        "ok": True, "cites": 0, "actor": "assistant", "at": R.now()})
    mem.recipe_save("cut", "return 2", params=[])
    rc = R.fold(st)["cut"]
    R._cache_add(st, {
        "name": "cut", "version": rc["version"], "code_sha": rc["code_sha"], "params_sha": "y",
        "inputs": [{"doc_id": "deals.csv"}], "inputs_total": 900, "reads": ["grep"],
        "head_event_id": 0, "ok": True, "cites": 0, "actor": "assistant", "at": R.now()})
    mem.redact("corvane-model.md")
    runs = [json.loads(p) for p in _recipe_payloads(mem) if '"cut"' in p or '"one"' in p]
    assert all("result_sha" not in p for p in runs)
    assert not [p for p in runs if p.get("name") == "cut" and p.get("inputs_total") == 900]


def test_i4_an_origin_purge_reaches_recipes_too(mem):
    mem.ingest([{"kind": "document", "actor": "feed-larkspur", "payload": {
        "doc_id": "feed-note.md", "source": "feed-note.md",
        "text": "Feed note. Kestrel Gauge was mentioned once."}}])
    mem.recipe_save("kestrel", 'return await cg.grep({pattern: "Kestrel Gauge"})',
                    description="mentions of the gauge", params=[])
    out = mem.purge(actor="feed-larkspur", confirm=True)
    assert "error" not in out and out["purged"]["documents"] == 1, out
    _assert_no_trace(mem, "Kestrel Gauge", "feed-note.md")


# ── follow-up: run records are a local cache, never events; run_script stays read-only ──────

def test_run_records_never_touch_the_event_log_and_a_reader_can_run_recipes(mem):
    import asyncio
    from canongraph.authz import _REQUEST_ROLE
    from canongraph.codemode import recipes as R
    mem.recipe_save("brindle-rev", BRINDLE, params=[])
    st = mem._store()
    n_log = _n_events(mem)
    assert st.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='recipe_run'")[0]["n"] == 0
    tok = _REQUEST_ROLE.set("reader")
    try:
        out = mem.run_script(recipe="brindle-rev")
        assert "error" not in out, out
    finally:
        _REQUEST_ROLE.reset(tok)
    assert _n_events(mem) == n_log                         # nothing appended to the log
    tools = {t.name: t for t in asyncio.run(mem.mcp.list_tools())}
    assert tools["run_script"].annotations.readOnlyHint is True


def test_a_lost_run_cache_only_makes_recipes_unrun(mem):
    import os
    from canongraph.codemode import recipes as R
    mem.recipe_save("brindle-rev", BRINDLE, params=[])
    assert _state(mem, "brindle-rev")["state"] == "fresh"
    path = R.cache_path(mem._store())
    assert path and os.path.exists(path)
    os.remove(path)
    assert _state(mem, "brindle-rev")["state"] == "unrun"
    assert "error" not in mem.run_script(recipe="brindle-rev")
    assert _state(mem, "brindle-rev")["state"] == "fresh"


def test_redaction_deletes_the_run_cache_rows(mem):
    from canongraph.codemode import recipes as R
    mem.recipe_save("brindle-rev", BRINDLE, description="Brindle revenue by period", params=[])
    mem.recipe_save("plain", 'return (await cg.figures({measure: "ebitda"})).rows.length', params=[])
    st = mem._store()
    assert any("brindle-note.md" in json.dumps(r) for r in R.cache_runs(st))
    mem.redact("brindle-note.md")
    left = R.cache_runs(st)
    assert all("brindle-note.md" not in json.dumps(r) for r in left)
    assert [r["name"] for r in left] == ["plain"]          # unrelated runs stay
