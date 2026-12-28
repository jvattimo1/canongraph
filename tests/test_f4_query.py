"""Graph 2.0 F4 - the exact, cited population `query` tool. Synthetic; every name is invented.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted - see tests/f4_breaks.py):
  * `norm` not swapping "Last, First"                     -> test_names_match_across_spellings fails
  * `_initial_compatible` accepting any first token       -> test_daniel_is_not_danielle fails
  * the supersession resolver ignored                      -> test_a_newer_export_replaces_older_rows fails
  * the year-prefix bound dropped in _cmp_values           -> test_date_ranges_treat_a_year_as_the_whole_year fails
  * limit not clamped                                      -> test_results_are_bounded fails
  * a join guessing among several candidates               -> test_an_ambiguous_join_is_null_not_a_guess fails
  * group citations dropped                                -> test_every_row_and_group_carries_a_citation fails
"""
import json

import pytest

from canongraph import querytool as Q
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.tabular import records as R


@pytest.fixture()
def log(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"])
    s.init_schema()
    yield s
    s.close()


def _rec(row, deal, sector, banker, firm, status, reason, received, ev=None, doc_row=None):
    f = {"Deal": deal, "Sector": sector, "Source Banker": banker, "Source Firm": firm,
         "Status": status, "Pass Reason": reason, "Received": received}
    if ev is not None:
        f["EV ($M)"] = ev
    return {"row": row, "src_row": row + 1, "cell": f"Export!A{row + 1}", "key": deal,
            "identity": f"rec:{deal.casefold()}", "period": received, "span": None,
            "fields": f, "links": [], "values": []}


ROWS = [
    _rec(1, "Project Alder", "Healthcare", "P. Juock", "Northgate Advisors", "Passed", "Valuation", "2024-02-10", 120),
    _rec(2, "Project Birch", "HC Services", "Juock, Pavel", "Northgate Advisors", "Passed", "Regulatory", "2024-11-02", 80),
    _rec(3, "Project Cedar", "Software", "Pavel Juock", "Northgate Advisors", "Active", None, "2025-01-15", 60),
    _rec(4, "Project Dune", "Healthcare", "Daniel Joett", "Pramisk Gate", "Passed", "Valuation", "2023-12-30", 200),
    _rec(5, "Project Elm", "Healthcare IT", "Danielle Joett", "Davett Pamade", "Withdrawn", "Management", "2024-05-05", 40),
    _rec(6, "Project Fir", "Industrials", "D. Joett", "Pramisk Gate", "Lost", None, "2025-03-03", 90),
]


def _payload(doc="crm.xlsx", rows=None, dvid="v1", sql="xt_crm", sig="s1"):
    return {"doc_id": doc, "document_version_id": dvid, "source": doc, "extractor": "t@1",
            "tables": [{"sql_name": sql, "sheet": "Export", "signature": sig, "records": rows or ROWS}]}


@pytest.fixture()
def mem(log):
    R.write_records(log, _payload())
    return log


def run(store, **spec):
    return Q.run(store, spec)


# ── filters, names, dates ──────────────────────────────────────────────────────────────────

def test_filter_group_and_count_with_distinct_reasons(mem):
    out = run(mem, source="records",
              where=[{"field": "Sector", "op": "contains", "value": "health"},
                     {"field": "Status", "op": "=", "value": "Passed"}],
              group_by=["Source Banker"], agg=["count", "distinct:Pass Reason"])
    assert out["matched"] == 2          # "HC Services" does not contain "health": the caller widens with `in`
    by = {r["Source Banker"]: r for r in out["rows"]}
    assert by["P. Juock"]["distinct_passreason"] == ["Valuation"]
    wide = run(mem, source="records",
               where=[{"field": "Sector", "op": "in", "value": ["Healthcare", "HC Services", "Healthcare IT"]},
                      {"field": "Status", "op": "=", "value": "Passed"}], agg=["count"])
    assert wide["rows"][0]["count"] == 3


def test_names_match_across_spellings(mem):
    out = run(mem, source="records", where=[{"field": "Source Banker", "op": "=", "value": "Pavel Juock"}],
              select=["Deal"])
    assert sorted(r["Deal"] for r in out["rows"]) == ["Project Alder", "Project Birch", "Project Cedar"]
    # the answer says which spellings it took, so a wrong match is visible
    spelled = out["filters"][0]["matched_as"]
    assert set(spelled) == {"P. Juock", "Juock, Pavel", "Pavel Juock"}


def test_daniel_is_not_danielle(mem):
    out = run(mem, source="records", where=[{"field": "Source Banker", "op": "=", "value": "Danielle Joett"}],
              select=["Deal"])
    assert {r["Deal"] for r in out["rows"]} == {"Project Elm", "Project Fir"}     # Fir: "D. Joett"
    assert any("by initial only" in w and "Daniel Joett" in w for w in out["warnings"])
    out = run(mem, source="records", where=[{"field": "Source Banker", "op": "=", "value": "Daniel Joett"}],
              select=["Deal"])
    # "D. Joett" fits both by its own spelling: it is returned, and the answer says so
    assert {r["Deal"] for r in out["rows"]} == {"Project Dune", "Project Fir"}
    assert any("by initial only" in w and "Danielle Joett" in w for w in out["warnings"])


def test_strict_is_exact(mem):
    out = run(mem, source="records", where=[{"field": "Source Banker", "op": "is", "value": "Pavel Juock"}],
              select=["Deal"])
    assert [r["Deal"] for r in out["rows"]] == ["Project Cedar"]


def test_date_transforms_and_group(mem):
    out = run(mem, source="records", group_by=["Received.year"], agg=["count"], sort=["Received.year"])
    assert {r["Received.year"]: r["count"] for r in out["rows"]} == {"2023": 1, "2024": 3, "2025": 2}


def test_date_ranges_treat_a_year_as_the_whole_year(mem):
    out = run(mem, source="records", where=[{"field": "Received", "op": "between", "value": ["2024", "2024"]}],
              agg=["count"])
    assert out["rows"][0]["count"] == 3
    out = run(mem, source="records", where=[{"field": "Received", "op": "<=", "value": "2024"}], agg=["count"])
    assert out["rows"][0]["count"] == 4        # 2023-12-30 and the three of 2024
    out = run(mem, source="records", where=[{"field": "Received", "op": ">", "value": "2024"}], agg=["count"])
    assert out["rows"][0]["count"] == 2


def test_numeric_aggregates_are_exact(mem):
    out = run(mem, source="records", where=[{"field": "Sector", "op": "contains", "value": "health"}],
              agg=["sum:EV ($M)", "avg:EV ($M)", "min:EV ($M)", "max:EV ($M)", "count_distinct:Source Firm"])
    r = out["rows"][0]
    assert (r["sum_evm"], r["min_evm"], r["max_evm"]) == (360, 40, 200)
    assert r["avg_evm"] == 120 and r["count_distinct_sourcefirm"] == 3
    out = run(mem, source="records", where=[{"field": "EV ($M)", "op": ">=", "value": 100}], agg=["count"])
    assert out["rows"][0]["count"] == 2


def test_missing_and_exists(mem):
    out = run(mem, source="records", where=[{"field": "Pass Reason", "op": "missing"}], select=["Deal"])
    assert sorted(r["Deal"] for r in out["rows"]) == ["Project Cedar", "Project Fir"]
    assert run(mem, source="records", where=[{"field": "Pass Reason", "op": "exists"}],
               agg=["count"])["rows"][0]["count"] == 4


def test_zero_matches_counts_zero(mem):
    out = run(mem, source="records", where=[{"field": "Sector", "op": "=", "value": "Mining"}], agg=["count"])
    assert out["rows"][0]["count"] == 0


def test_field_spelling_is_forgiving(mem):
    out = run(mem, source="records", where={"source_banker": "Pavel Juock"}, select=["deal"])
    assert len(out["rows"]) == 3


# ── citations, bounds, safety ───────────────────────────────────────────────────────────────

def test_every_row_and_group_carries_a_citation(mem):
    out = run(mem, source="records", where=[{"field": "Status", "op": "=", "value": "Passed"}], select=["Deal"])
    assert all(r["cite"]["doc"] == "crm.xlsx" and r["cite"]["where"].startswith("Export!A") for r in out["rows"])
    g = run(mem, source="records", group_by=["Status"], agg=["count"])
    assert all(r["cite"] and r["cite"][0]["doc"] == "crm.xlsx" for r in g["rows"])


def test_results_are_bounded(mem):
    big = [_rec(i, f"Project P{i}", "Software", f"B{i % 7}", "F", "Passed", "x", "2024-01-01") for i in range(1, 700)]
    R.write_records(mem, _payload(doc="big.xlsx", rows=big, sql="xt_big", sig="s2"))
    out = run(mem, source="records", table="xt_big", limit=100000)
    assert len(out["rows"]) == Q.MAX_LIMIT and out["truncated"] and out["total"] == 699
    out = run(mem, source="records", table="xt_big", limit=10, offset=5)
    assert len(out["rows"]) == 10 and out["truncated"]


@pytest.mark.parametrize("spec,needle", [
    ({"source": "records", "where": [{"field": "Sector", "op": "like", "value": "x"}]}, "unknown op"),
    ({"source": "records", "where": [{"field": "Nope", "op": "=", "value": "x"}]}, "no table has"),
    ({"source": "records", "agg": ["median:Deal"]}, "unknown aggregate"),
    ({"source": "nodes"}, "source must be"),
    ({"source": "records", "sql": "select 1"}, "unknown spec key"),
    ({"source": "records", "group_by": ["Status"], "sort": ["-nothing"]}, "cannot sort"),
    ({"source": "records", "where": [{"field": "Received", "op": "between", "value": [1]}]}, "between"),
])
def test_bad_specs_are_refused_with_a_message(mem, spec, needle):
    with pytest.raises(Q.QueryError) as e:
        Q.run(mem, spec)
    assert needle in str(e.value)


def test_hostile_values_are_only_ever_bound_parameters(mem):
    before = mem._conn.execute("SELECT COUNT(*) FROM table_record").fetchone()[0]
    for evil in ["x'); DROP TABLE table_record; --", "%' OR '1'='1", '"; select * from entity; --']:
        out = run(mem, source="records", where=[{"field": "Source Banker", "op": "=", "value": evil},
                                                 {"field": "Sector", "op": "contains", "value": evil}],
                  agg=["count"])
        assert out["rows"][0]["count"] == 0
    assert mem._conn.execute("SELECT COUNT(*) FROM table_record").fetchone()[0] == before


def test_it_never_writes(mem):
    head = mem._conn.execute("SELECT COALESCE(MAX(event_id),0) FROM event_log").fetchone()[0]
    run(mem, source="records", group_by=["Status"], agg=["count"])
    Q.describe(mem)
    assert mem._conn.execute("SELECT COALESCE(MAX(event_id),0) FROM event_log").fetchone()[0] == head


# ── supersession and tables ─────────────────────────────────────────────────────────────────

class _Fam:
    def __init__(self, store):
        pass

    def family(self, doc_id):
        return {"old.xlsx": ("fam1", 0), "new.xlsx": ("fam1", 1)}.get(doc_id)


def test_a_newer_export_replaces_older_rows(log, monkeypatch):
    monkeypatch.setattr(Q, "_FamilyResolver", _Fam)
    newer = [dict(r) for r in ROWS]
    newer[0] = _rec(1, "Project Alder", "Healthcare", "P. Juock", "Northgate Advisors", "Lost", "Price", "2024-02-10", 120)
    # the NEWER export is filed first and the older one after it: filing order must not decide
    R.write_records(log, _payload(doc="new.xlsx", rows=newer, dvid="n1", sql="xt_new"))
    R.write_records(log, _payload(doc="old.xlsx", rows=ROWS, dvid="o1", sql="xt_old"))
    out = run(log, source="records", where=[{"field": "Deal", "op": "=", "value": "Project Alder"}], select=["Status"])
    assert [r["Status"] for r in out["rows"]] == ["Lost"]
    assert run(log, source="records", agg=["count"])["rows"][0]["count"] == 6      # not 12


def test_table_choice_by_fragment_and_by_fields(log):
    R.write_records(log, _payload(doc="a.xlsx", sql="xt_deals"))
    other = [{"row": 1, "src_row": 2, "cell": "S!A2", "key": "k", "identity": "rec:k", "period": None,
              "span": None, "fields": {"Banker": "Z", "Title": "VP"}, "links": [], "values": []}]
    R.write_records(log, _payload(doc="b.xlsx", rows=other, sql="xt_bankers", sig="s9"))
    out = run(log, source="records", where={"Title": "VP"}, select=["Banker"])
    assert out["tables"][0]["table"] == "xt_bankers" and out["rows"][0]["Banker"] == "Z"
    out = run(log, source="records", table="deals", agg=["count"])
    assert out["rows"][0]["count"] == 6


# ── joins, relations, observations, documents ───────────────────────────────────────────────

def _entity(store, eid, etype, name, **props):
    store._conn.execute("INSERT INTO entity (entity_id, entity_type, natural_key, properties) VALUES (?,?,?,?)",
                        (eid, etype, f"name={name.casefold()}", json.dumps({"name": name, **props})))


def _rel(store, rk, a, b):
    store._conn.execute("INSERT INTO relationship (rel_key, from_entity_id, to_entity_id) VALUES (?,?,?)",
                        (rk, a, b))


@pytest.fixture()
def graph(mem):
    _entity(mem, "person:1", "person", "Pavel Juock")
    _entity(mem, "person:2", "person", "Daniel Joett")
    _entity(mem, "person:3", "person", "Danielle Joett")
    _entity(mem, "organization:1", "organization", "Northgate Advisors")
    _entity(mem, "organization:2", "organization", "Guvmere Lane")
    _rel(mem, "works_at", "person:1", "organization:1")
    _rel(mem, "works_at", "person:2", "organization:2")
    _rel(mem, "works_at", "person:3", "organization:1")
    mem._conn.commit()
    return mem


def test_a_join_follows_a_typed_link_from_a_cell(graph):
    out = run(graph, source="records", join=[{"on": "Source Banker", "type": "person", "path": ["works_at"],
                                              "as": "banker_firm"}],
              where=[{"field": "Source Banker", "op": "=", "value": "Pavel Juock"}],
              group_by=["banker_firm"], agg=["count"])
    assert out["rows"][0]["banker_firm"] == "Northgate Advisors" and out["rows"][0]["count"] == 3


def test_an_ambiguous_join_is_null_not_a_guess(graph):
    out = run(graph, source="records", join=[{"on": "Source Banker", "type": "person", "as": "who"}],
              where=[{"field": "Deal", "op": "=", "value": "Project Fir"}], select=["Deal", "who"])
    # "D. Joett" could be Daniel or Danielle and no path tells which
    assert "who" not in out["rows"][0]            # null is omitted from a row
    assert any("did not resolve" in w for w in out["warnings"])


def test_relations_are_listed_with_their_evidence(graph):
    graph._conn.execute("INSERT INTO document (doc_id, source, text) VALUES (?,?,?)",
                        ("note.txt", "note.txt", "Came in from Pavel Juock at Northgate Advisors yesterday."))
    graph._conn.execute("INSERT INTO assertion_evidence (evidence_id, subject, chunk_id, doc_id, char_start, char_end,"
                        " rel_key, from_entity_id, to_entity_id) VALUES ('e1','s','c1','note.txt',13,50,"
                        "'works_at','person:1','organization:1')")
    graph._conn.commit()
    out = run(graph, source="relations", where=[{"field": "rel", "op": "=", "value": "works_at"},
                                                {"field": "to", "op": "=", "value": "Northgate Advisors"}])
    assert {r["from"] for r in out["rows"]} == {"Pavel Juock", "Danielle Joett"}
    cited = [r for r in out["rows"] if r["from"] == "Pavel Juock"][0]["cite"][0]
    assert cited["doc"] == "note.txt" and cited["quote"].startswith("Pavel Juock at Northgate")
    g = run(graph, source="relations", group_by=["to"], agg=["count"])
    assert {r["to"]: r["count"] for r in g["rows"]} == {"Northgate Advisors": 2, "Guvmere Lane": 1}


def test_observations_are_current_and_cited(graph):
    from canongraph.observations import store as OS
    OS.ensure_schema(graph._conn)
    ins = ("INSERT INTO observation (obs_id, subject_id, measure, period, basis, value, unit, scale, doc_id, cell,"
           " quote, seq, superseded_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")
    graph._conn.execute(ins, ("o1", "organization:1", "revenue", "FY24", "actual", 10.0, "USD", "million", "m.xlsx", "A1!B2", None, 1, None))
    graph._conn.execute(ins, ("o2", "organization:1", "revenue", "FY24", "actual", 9.0, "USD", "million", "m.xlsx", "A1!B3", None, 0, "o1"))
    graph._conn.execute(ins, ("o3", "organization:2", "revenue", "FY24", "actual", 5.0, "USD", "million", "m.xlsx", "A1!B4", "five", 2, None))
    graph._conn.commit()
    out = run(graph, source="observations", where=[{"field": "measure", "op": "=", "value": "revenue"}],
              agg=["sum:value_base"])
    assert out["rows"][0]["sum_valuebase"] == 15_000_000          # the superseded 9.0 does not count
    one = run(graph, source="observations", where=[{"field": "subject", "op": "=", "value": "Guvmere Lane"}])
    assert one["rows"][0]["cite"] == {"doc": "m.xlsx", "where": "A1!B4", "quote": "five"}
    both = run(graph, source="observations", include_superseded=True, agg=["count"])
    assert both["rows"][0]["count"] == 3


def test_documents_register(graph, monkeypatch):
    from canongraph.doclayer import fold as DLF
    nodes = {"a.pdf": {"type": "board_pack", "as_of": {"day": "2025-06-01"}, "latest": True, "version_count": 1,
                       "cites": {"records": 0}},
             "b.pdf": {"type": "board_pack", "as_of": {"day": "2024-06-01"}, "latest": False, "version_count": 2,
                       "superseded_by": "a.pdf", "cites": {}}}
    monkeypatch.setattr(DLF, "layer", lambda store: {"nodes": nodes, "stats": {}})
    out = run(graph, source="documents", where=[{"field": "type", "op": "=", "value": "board_pack"},
                                                {"field": "latest", "op": "=", "value": True}])
    assert [r["doc"] for r in out["rows"]] == ["a.pdf"]
    assert out["rows"][0]["cite"]["doc"] == "a.pdf"


# ── discovery ───────────────────────────────────────────────────────────────────────────────

def test_describe_is_compact_and_lists_small_field_values(graph):
    more = [_rec(i, f"Project X{i}", "Software", f"B{i}", "F", s, None, "2025-01-01")
            for i, s in zip(range(10, 22), ["Passed", "Active", "Lost", "Won"] * 3)]
    R.write_records(graph, _payload(doc="more.xlsx", rows=more, sql="xt_more", sig="s7"))
    d = Q.describe(graph, ["deals_in_sector"])
    t = [x for x in d["records"]["tables"] if "Status" in x["fields"]][0]
    assert "Status{" in t["fields"] and "Passed" in t["fields"]
    assert "Source Banker" in t["fields"] and "Source Banker{" not in t["fields"]
    assert d["relations"]["types"][0].startswith("works_at: person->organization")
    assert d["named_queries"] == ["deals_in_sector"]
    assert len(json.dumps(d)) < 4000


# ── the tool on the server (spec, catalogue, legacy) ────────────────────────────────────────

def test_the_server_tool_takes_a_spec_and_keeps_named_queries(tmp_path, monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("q", topology_src="topologies/diligence.yaml")
    P.set_active_profile("q")
    S._reset_backend()
    try:
        s = S._store()
        R.write_records(s, _payload())
        cat = S.query()
        assert "records" in cat and cat["records"]["tables"][0]["rows"] == 6
        out = S.query(spec={"source": "records", "group_by": ["Status"], "agg": ["count"]})
        assert {r["Status"]: r["count"] for r in out["rows"]} == {"Passed": 3, "Active": 1, "Withdrawn": 1, "Lost": 1}
        assert S.query(spec={"source": "records", "agg": ["bogus"]})["error"].startswith("unknown aggregate")
        assert "error" in S.query("no_such_query")
        assert "rows" in S.query("capability_catalog") or "error" in S.query("capability_catalog")
    finally:
        S._reset_backend()


def test_grouping_merges_spellings_of_one_person_but_not_of_two(mem):
    out = run(mem, source="records", group_by=["Source Banker"], agg=["count"], limit=100)
    by = {r["Source Banker"]: r for r in out["rows"]}
    # P. Juock / Juock, Pavel / Pavel Juock are one banker, three deals
    assert by["Pavel Juock"]["count"] == 3
    assert set(by["Pavel Juock"]["also_spelled"]) == {"P. Juock", "Juock, Pavel"}
    # "D. Joett" fits both Daniel and Danielle: it stays its own group, never guessed
    assert by["D. Joett"]["count"] == 1 and by["Daniel Joett"]["count"] == 1 and by["Danielle Joett"]["count"] == 1
    d = run(mem, source="records", agg=["count_distinct:Source Banker"])
    assert d["rows"][0]["count_distinct_sourcebanker"] == 4     # Pavel, Daniel, Danielle, and the ambiguous "D. Joett"


def test_earlier_exports_can_be_compared_when_asked_for(log, monkeypatch):
    """Who changed firm between two coverage lists: the older list is hidden by default (the newer
    one replaces it) and visible with include_superseded; `_doc` names the list a row came from."""
    monkeypatch.setattr(Q, "_FamilyResolver", _Fam)

    def cov(rows):
        return [{"row": i, "src_row": i + 1, "cell": f"Export!A{i + 1}", "key": b, "identity": f"rec:{b.casefold()}",
                 "period": None, "span": None, "fields": {"Banker": b, "Firm": f}, "links": [], "values": []}
                for i, (b, f) in enumerate(rows, 1)]
    R.write_records(log, _payload(doc="old.xlsx", rows=cov([("Ann Reed", "Alder"), ("Bo Lin", "Birch")]), dvid="o", sql="xt_cov_old", sig="c"))
    R.write_records(log, _payload(doc="new.xlsx", rows=cov([("Ann Reed", "Cedar"), ("Bo Lin", "Birch")]), dvid="n", sql="xt_cov_new", sig="c"))
    now = run(log, source="records", table="cov", group_by=["Banker"], agg=["distinct:Firm"])
    assert {r["Banker"]: r["distinct_firm"] for r in now["rows"]} == {"Ann Reed": ["Cedar"], "Bo Lin": ["Birch"]}
    both = run(log, source="records", table="cov", include_superseded=True, group_by=["Banker"],
               agg=["count_distinct:Firm", "distinct:_doc"], sort=["-count_distinct_firm"])
    assert both["rows"][0]["Banker"] == "Ann Reed" and both["rows"][0]["count_distinct_firm"] == 2
    assert sorted(both["rows"][0]["distinct_doc"]) == ["new.xlsx", "old.xlsx"]
    assert both["rows"][1]["count_distinct_firm"] == 1


# ── fix round 1 ─────────────────────────────────────────────────────────────────────────────

def test_aggregates_count_base_rows_when_a_join_fans_out(graph):
    """Pavel Juock works at TWO firms: joining his deals to firms must not double his deals."""
    _rel(graph, "works_at", "person:1", "organization:2")
    graph._conn.commit()
    join = [{"on": "Source Banker", "type": "person", "path": ["works_at"], "as": "banker_firm"}]
    where = [{"field": "Source Banker", "op": "=", "value": "Pavel Juock"}]
    tot = run(graph, source="records", join=join, where=where, agg=["count", "sum:EV ($M)"])
    assert tot["rows"][0]["count"] == 3 and tot["rows"][0]["sum_evm"] == 260       # not 6 / 520
    assert tot["fanout"][0]["join"] == "banker_firm" and tot["fanout"][0]["fanned_rows"] == 3
    assert tot["fanout"][0]["base_rows"] == 3 and tot["fanout"][0]["joined_rows"] == 6
    by_sector = run(graph, source="records", join=join, where=where, group_by=["Sector"], agg=["count", "sum:EV ($M)"])
    assert {r["Sector"]: (r["count"], r["sum_evm"]) for r in by_sector["rows"]} == {
        "Healthcare": (1, 120), "HC Services": (1, 80), "Software": (1, 60)}
    # grouped BY the fanned column, each firm legitimately holds all three deals - and it is said
    by_firm = run(graph, source="records", join=join, where=where, group_by=["banker_firm"], agg=["count"])
    assert {r["banker_firm"]: r["count"] for r in by_firm["rows"]} == {"Northgate Advisors": 3, "Guvmere Lane": 3}
    assert any("overlap" in w or "more than once" in w for w in by_firm["warnings"])
    # a listing says how many distinct rows stand behind its joined rows
    listing = run(graph, source="records", join=join, where=where, select=["Deal", "banker_firm"])
    assert listing["total"] == 6 and listing["distinct_rows"] == 3
    # no join, no fanout key
    assert "fanout" not in run(graph, source="records", agg=["count"])


def _txt(rows, sql, doc, sig):
    return _payload(doc=doc, rows=rows, sql=sql, sig=sig, dvid=doc)


def _gen(row, **f):
    return {"row": row, "src_row": row + 1, "cell": f"S!A{row + 1}", "key": f.get("Company") or f"k{row}",
            "identity": f"rec:{row}-{len(f)}-{str(sorted(f.items()))[:40]}", "period": None, "span": None, "fields": f, "links": [], "values": []}


def test_punctuated_values_are_never_dropped_by_the_prefilter(log):
    rows = [_gen(1, Company="AT&T Corp", Unit="R&D"), _gen(2, Company="Johnson & Johnson", Unit="R and D"),
            _gen(3, Company="Johnson and Johnson", Unit="Sales"), _gen(4, Company="Lee Wu Ltd", Unit="X"),
            _gen(5, Company="Wu, Lee", Unit="Y"), _gen(6, Company="L. Wu", Unit="Z")]
    R.write_records(log, _txt(rows, "xt_p", "p.xlsx", "p1"))

    def n(**w):
        return run(log, source="records", where=[w], agg=["count"])["rows"][0]["count"]
    assert n(field="Unit", op="=", value="R&D") == 2                    # "R&D" == "R and D" under name folding
    assert n(field="Company", op="=", value="AT&T Corp") == 1
    assert n(field="Company", op="contains", value="AT&T") == 1
    assert n(field="Company", op="=", value="Johnson & Johnson") == 2    # "&" and "and" are one
    assert n(field="Company", op="in", value=["R&D", "Johnson and Johnson"]) == 2
    # a two-letter surname: the initial form must still be found ("L. Wu" ~ "Lee Wu")
    out = run(log, source="records", where=[{"field": "Company", "op": "=", "value": "Lee Wu"}], select=["Company"])
    assert {r["Company"] for r in out["rows"]} == {"Wu, Lee", "L. Wu"}


def test_a_table_whose_labels_differ_only_in_punctuation_is_not_excluded(log):
    a = [_gen(1, **{"Source Banker": "Pavel Juock", "Deal": "A"})]
    b = [_gen(1, **{"Source_Banker": "P. Juock", "Deal": "B"})]
    R.write_records(log, _txt(a, "xt_a", "a.xlsx", "a1"))
    R.write_records(log, _txt(b, "xt_b", "b.xlsx", "b1"))
    out = run(log, source="records", where=[{"field": "Source Banker", "op": "=", "value": "Pavel Juock"}],
              select=["Deal"])
    assert sorted(r["Deal"] for r in out["rows"]) == ["A", "B"]
    g = run(log, source="records", group_by=["Source Banker"], agg=["count"])
    assert g["rows"][0]["count"] == 2 and len(g["rows"]) == 1


def test_a_numeric_looking_filter_value_is_not_prefiltered_as_text(log):
    rows = [_gen(1, Name="a", Amount=1000.0), _gen(2, Name="b", Amount=1000), _gen(3, Name="c", Amount="1,000")]
    R.write_records(log, _txt(rows, "xt_n", "n.xlsx", "n1"))
    out = run(log, source="records", where=[{"field": "Amount", "op": "in", "value": [1000, "zzz"]}], agg=["count"])
    assert out["rows"][0]["count"] == 3


def test_the_scan_cap_is_enforced(log, monkeypatch):
    rows = [_gen(i, Name=f"item{i}", Group="g") for i in range(1, 60)]
    R.write_records(log, _txt(rows, "xt_c", "c.xlsx", "c1"))
    monkeypatch.setattr(Q, "MAX_GROUPS_SCAN", 20)
    with pytest.raises(Q.QueryError) as e:
        run(log, source="records", group_by=["Group"], agg=["count"])
    assert "narrow" in str(e.value) and "more than 20" in str(e.value)
    out = run(log, source="records", where=[{"field": "Name", "op": "=", "value": "item5"}], agg=["count"])
    assert out["rows"][0]["count"] == 1


def test_documents_honour_include_superseded(graph, monkeypatch):
    from canongraph.doclayer import fold as DLF
    nodes = {"a.pdf": {"type": "board_pack", "latest": True, "cites": {}},
             "b.pdf": {"type": "board_pack", "latest": False, "superseded_by": "a.pdf", "cites": {}}}
    monkeypatch.setattr(DLF, "layer", lambda store: {"nodes": nodes, "stats": {}})
    assert [r["doc"] for r in run(graph, source="documents")["rows"]] == ["a.pdf"]
    assert {r["doc"] for r in run(graph, source="documents", include_superseded=True)["rows"]} == {"a.pdf", "b.pdf"}


def test_relation_rows_always_say_what_backs_them(graph):
    out = run(graph, source="relations", where=[{"field": "rel", "op": "=", "value": "works_at"}])
    assert out["rows"] and all(r["cite"] for r in out["rows"])
    assert out["rows"][0]["cite"][0]["doc"] is None and "no evidence" in out["rows"][0]["cite"][0]["where"]


def test_the_catalogue_cache_follows_a_reingest_with_the_same_row_count(log):
    R.write_records(log, _payload(doc="x.xlsx", rows=[_rec(1, "A", "S", "B", "F", "Passed", None, "2024-01-01")],
                                   dvid="v1", sql="xt_x", sig="sx"))
    assert Q.describe(log)["records"]["tables"][0]["fields"].startswith("Deal")
    f2 = _rec(1, "A", "S", "B", "F", "Passed", None, "2024-01-01")
    f2["fields"] = {"Deal": "A", "Brand New Field": "q"}
    R.write_records(log, _payload(doc="x.xlsx", rows=[f2], dvid="v2", sql="xt_x", sig="sx2"))
    assert "Brand New Field" in json.dumps(Q.describe(log))


def test_no_records_is_said_plainly_and_the_other_sources_still_work(log):
    d = Q.describe(log)
    assert d["records"]["available"] is False and "search" in d["records"]["note"]
    with pytest.raises(Q.QueryError) as e:
        run(log, source="records", agg=["count"])
    assert "no table records" in str(e.value) and "search" in str(e.value)
    assert run(log, source="relations", agg=["count"])["rows"][0]["count"] == 0


def test_query_never_runs_ddl_or_writes_on_the_write_connection(mem):
    class Spy:
        def __init__(self, c):
            self.__dict__["_c"], self.__dict__["log"] = c, []

        def execute(self, sql, *a, **k):
            self.log.append(str(sql).strip().split(None, 1)[0].upper())
            return self._c.execute(sql, *a, **k)

        def __getattr__(self, n):
            return getattr(self._c, n)
    real = mem._conn
    spy = Spy(real)
    mem._conn = spy
    try:
        run(mem, source="records", group_by=["Status"], agg=["count"])
        run(mem, source="records", where=[{"field": "Sector", "op": "=", "value": "Healthcare"}], agg=["count"])
        Q.describe(mem)
    finally:
        mem._conn = real
    bad = [x for x in spy.log if x in ("CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "REPLACE")]
    assert not bad


def test_expansion_is_on_for_deal_flow_schemas_without_the_env(monkeypatch):
    from types import SimpleNamespace as NS
    from canongraph.tabular import expand as X
    monkeypatch.delenv("CG_TABLE_EXPAND", raising=False)

    def topo(*keys):
        return NS(entities=[NS(key=k, retired=False) for k in keys])
    assert X.enabled(topo("person", "organization", "opportunity")) is True
    assert X.enabled(topo("person", "business_unit")) is True
    assert X.enabled(topo("person", "organization")) is False
    monkeypatch.setenv("CG_TABLE_EXPAND", "off")
    assert X.enabled(topo("opportunity")) is False
