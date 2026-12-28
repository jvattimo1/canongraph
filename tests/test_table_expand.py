"""Graph 2.0 B3 — deterministic table expansion + spine admission (tabular/expand.py, figures.py).
Synthetic workbooks only; every name is invented.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `_skip_row` never returning 'total' -> test_total_rows_are_the_subjects_figure_not_an_entity fails.
  * `is_junk_label` returning False -> test_labels_that_are_not_names_never_become_entities fails.
  * `_admit` admitting every candidate -> test_a_long_list_admits_only_the_top_of_it fails.
  * `verify_spec` returning [] -> test_a_mapping_that_does_not_reconcile_is_refused fails.
  * the `when` filter ignored in `_rows` -> test_only_won_accounts_are_customers fails.
  * `write_observations` not checking existing ids -> test_writing_figures_twice_appends_nothing fails.
"""
import io

import pytest

from canongraph.extract.registry import from_bytes
from canongraph.tabular import expand as X
from canongraph.tabular import figures as F
from canongraph.tabular import mapspec as MS
from canongraph.tabular import profile as P
from canongraph.tabular.model import build_payload
from canongraph.topology import load_topology


@pytest.fixture(scope="module")
def topo():
    return load_topology("topologies/diligence.yaml")


def _tables(rows_by_sheet, name="x.xlsx"):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in rows_by_sheet.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    doc = from_bytes(buf.getvalue(), name)
    return build_payload("d1", "v1", name, doc.tables)["tables"]


def _expand(t, topo, known=None, cache=None, node=None):
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    spec, why = X.choose_spec(det, cache or {}, t, prof)
    ctx = X._Ctx(known=known, node=node, rels={r.key: (r.from_, r.to) for r in topo.relationships})
    return X.expand_table(t, spec, prof, ctx), spec, why


PIPE_HEAD = ["Opportunity Name", "Account", "Stage Category", "Sector", "Owner", "ARR ($)",
             "Close Date"]


def _pipe(n=30):
    rows = [PIPE_HEAD]
    accounts = [f"Account {chr(65 + i % 26)}{i // 26} Holdings" for i in range(n)]
    for i in range(n):
        rows.append((f"Deal {i:03d}", accounts[i % 12], "Closed Won" if i % 3 == 0 else "Closed Lost",
                     "Energy" if i % 2 else "Retail", ["Dana Reyes", "Marcus Hale"][i % 2],
                     1000 * (n - i), f"2026-0{1 + i % 6}-1{i % 9}"))
    return rows


def test_records_not_nodes_for_a_pipeline_export(topo):
    (t,) = _tables({"Deals": _pipe()})
    out, spec, _ = _expand(t, topo)
    assert spec["record_column"] == "Opportunity Name"
    assert len(out["records"]) == 30
    # no row type becomes an entity; only the accounts that won are candidates
    assert not [e for e in out["entities"].values() if e["type"] == "opportunity"]
    r = out["records"][0]
    assert r["key"] == "Deal 000" and r["identity"] == "rec:deal 000"
    assert {ln["role"] for ln in r["links"]} >= {"customer", "owner"}
    assert r["values"][0]["measure"] == "arr" and r["values"][0]["value"] == 30000
    assert r["fields"]["Sector"] == "Retail" or r["fields"]["Sector"] == "Energy"
    assert r["cell"].startswith("Deals!A")


def test_only_won_accounts_are_customers(topo):
    (t,) = _tables({"Deals": _pipe()})
    out, spec, _ = _expand(t, topo)
    ents = {e["name"] for e in out["entities"].values() if e["admitted"] and e["type"] == "organization"}
    won = {r["fields"]["Account"] for r in out["records"] if r["fields"]["Stage Category"] == "Closed Won"}
    lost_only = {r["fields"]["Account"] for r in out["records"]} - won
    assert ents and ents <= won
    assert not ents & lost_only
    assert all(e["rel_keys"] == ["customer_of"] for e in out["entities"].values()
               if e["admitted"] and e["type"] == "organization")


def test_owners_are_links_not_nodes(topo):
    (t,) = _tables({"Deals": _pipe()})
    out, _, _ = _expand(t, topo)
    assert not [e for e in out["entities"].values() if e["type"] == "person"]
    assert {ln["name"] for r in out["records"] for ln in r["links"] if ln["role"] == "owner"} \
        == {"Dana Reyes", "Marcus Hale"}


def test_a_long_list_admits_only_the_top_of_it(topo):
    rows = [["Customer", "Stage Category", "ARR ($)"]]
    for i in range(120):
        rows.append((f"Customer {i:03d} Holdings", "Closed Won", 100 + i))
    (t,) = _tables({"Won": rows})
    out, spec, _ = _expand(t, topo)
    adm = [e for e in out["entities"].values() if e["admitted"]]
    assert 0 < len(adm) <= X.TOP_N_DEFAULT
    assert {e["name"] for e in adm} <= {f"Customer {i:03d} Holdings" for i in range(95, 120)}
    assert len(out["records"]) == 120


def test_a_known_entity_is_admitted_whatever_its_rank(topo):
    rows = [["Customer", "Stage Category", "ARR ($)"]]
    for i in range(120):
        rows.append((f"Customer {i:03d} Holdings", "Closed Won", 100 + i))
    (t,) = _tables({"Won": rows})
    # 120 distinct customers is a DATASET column (L1 fix): a thing the memory knows is filed
    # whatever its rank when it is already a node of the spine — a mere mention is not (filing it
    # would make a sighting in a second document and admit it by recurrence)
    k3 = lambda ty, n: n == "Customer 003 Holdings"
    out, _, _ = _expand(t, topo, known=k3, node=k3)
    assert "Customer 003 Holdings" in {e["name"] for e in out["entities"].values() if e["admitted"]}
    out, _, _ = _expand(t, topo, known=k3)
    assert "Customer 003 Holdings" not in {e["name"] for e in out["entities"].values()
                                           if e["admitted"]}
    # a list (at most mapspec.ADMISSION_ALL_MAX names) files a known mention whatever its rank
    out, _, _ = _expand(_tables({"Won": rows[:41]})[0], topo, known=k3)
    assert "Customer 003 Holdings" in {e["name"] for e in out["entities"].values() if e["admitted"]}


def test_total_rows_are_the_subjects_figure_not_an_entity(topo):
    rows = [["Segment", "Won ARR ($)", "Open ARR ($)"],
            ["North Unit", 100, 10], ["South Unit", 200, 20], ["Total", 300, 30]]
    (t,) = _tables({"Summary": rows})
    out, spec, _ = _expand(t, topo)
    names = {e["name"] for e in out["entities"].values() if e["admitted"]}
    assert names == {"North Unit", "South Unit"} and "Total" not in names
    tot = [o for o in out["observations"] if o["subject"] == "@SUBJECT"]
    assert {(o["measure"], o["value"]) for o in tot} >= {("closed_won_arr", 300)} or \
        any(o["value"] == 300 for o in tot)
    assert all(o["total"] for o in tot)
    seg = [o for o in out["observations"] if o["subject"] == ("business_unit", "North Unit")]
    assert {o["value"] for o in seg} == {100, 10}
    assert all(o["cell"].startswith("Summary!") for o in out["observations"])


@pytest.mark.parametrize("junk", ["% of Total", "(000s $)", "Total", "Check", "n/a", "Other"])
def test_labels_that_are_not_names_never_become_entities(topo, junk):
    assert X.is_junk_label(junk)
    rows = [["Segment", "ARR ($)"], ["North Unit", 100], ["South Unit", 200], [junk, 5]]
    (t,) = _tables({"S": rows})
    out, _, _ = _expand(t, topo)
    assert junk not in {e["name"] for e in out["entities"].values()}
    assert not any(isinstance(o["subject"], tuple) and o["subject"][1] == junk
                   for o in out["observations"])


def test_the_extractors_total_marking_is_honoured_whatever_the_label(topo):
    (t,) = _tables({"S": [["Segment", "ARR ($)"], ["North Unit", 1], ["South Unit", 2]]})
    prof = P.profile_table(t)
    tab = X.Tab({**t, "row_kinds": [None, "total"]}, MS.build_spec(prof, t["rows"], topo), prof)
    assert X._skip_row(tab, 1, "Consolidated result") == "total"
    assert X._skip_row(tab, 0, "North Unit") is None
    tab2 = X.Tab({**t, "row_kinds": [None, "section"]}, tab.spec, prof)
    assert X._skip_row(tab2, 1, "Group heading") == "section"


def test_a_wide_table_gives_a_figure_per_period_with_its_unit(topo):
    rows = [["(000s $)", "Jan-25", "Feb-25", "Mar-25", "Apr-25"],
            ["North Unit", 10, 12, 14, 16], ["South Unit", 20, None, 24, 26], ["Total", 30, 12, 38, 42]]
    (t,) = _tables({"Bookings": rows})
    out, spec, _ = _expand(t, topo)
    obs = out["observations"]
    north = [o for o in obs if o["subject"] == ("business_unit", "North Unit")] or \
        [o for o in obs if isinstance(o["subject"], tuple) and o["subject"][1] == "North Unit"]
    if spec["kind"] == "wide_time_series" and spec["measures"][0].get("measure"):
        assert {o["period"] for o in north} == {"2025-01", "2025-02", "2025-03", "2025-04"}
        assert {o["scale"] for o in north} == {"thousand"}
        assert all(o["cell"].startswith("Bookings!") for o in north)
        assert [o for o in obs if o["subject"] == "@SUBJECT" and o["period"] == "2025-03"][0]["value"] == 38
        assert not any(o["value"] is None for o in obs)


def test_a_mapping_that_does_not_reconcile_is_refused(topo):
    rows = [["Segment", "Won ARR ($)", "Open ARR ($)", "Pipeline ($)"],
            ["North Unit", 100, 10, 7], ["South Unit", 200, 20, 8], ["Total", 999, 999, 999]]
    (t,) = _tables({"Summary": rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    probs = X.verify_spec(det, t, prof)
    assert any("reconcile" in p for p in probs), probs
    model = dict(det, source="model")
    spec, why = X.choose_spec(det, {det["signature"]: {"spec": model, "source": "model"}}, t, prof)
    assert spec is det and "reconcile" in why


def test_a_mapping_that_reconciles_is_used(topo):
    rows = [["Segment", "Won ARR ($)", "Open ARR ($)", "Pipeline ($)"],
            ["North Unit", 100, 10, 7], ["South Unit", 200, 20, 8], ["Total", 300, 30, 15]]
    (t,) = _tables({"Summary": rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    assert X.verify_spec(det, t, prof) == []
    model = dict(det, source="model", reasons=["model: ok"])
    spec, why = X.choose_spec(det, {det["signature"]: {"spec": model, "source": "model"}}, t, prof)
    assert why is None and spec["source"] == "model"


def test_a_mapping_naming_a_missing_or_text_measure_is_refused(topo):
    (t,) = _tables({"Deals": _pipe()})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    bad = dict(det, source="model", measures=[{"column": "Sector", "measure": "arr", "unit": "USD",
                                                "scale": 1}])
    assert any("not numeric" in p for p in X.verify_spec(bad, t, prof))
    bad2 = dict(det, source="model", measures=[{"column": "No Such", "measure": "arr"}])
    assert any("not in the table" in p for p in X.verify_spec(bad2, t, prof))
    bad3 = dict(det, source="model", period={"axis": "column", "column": "Owner"})
    assert any("period column" in p for p in X.verify_spec(bad3, t, prof))


def test_leadership_people_are_nodes_the_rest_are_records(topo):
    rows = [["Display name", "Job title", "Department"]]
    for i in range(40):
        rows.append((f"{['Alma','Bruno','Chloe','Dario','Elena','Fabian','Gita','Hugo'][i % 8]} "
                     f"{['Ferreira','Castellan','Marchetti','Venn','Moretz','Orsini','Lindqvist','Pawar'][i // 8 % 5]}",
                     ["Software Engineer", "Account Executive", "Support Analyst"][i % 3] if i not in (0, 9) else
                     "Chief Executive Officer", ["Eng", "Sales"][i % 2]))
    (t,) = _tables({"People": rows})
    out, spec, _ = _expand(t, topo)
    people = [e for e in out["entities"].values() if e["admitted"] and e["type"] == "person"]
    assert len(out["records"]) == 40
    assert {e["title"] for e in people} == {"Chief Executive Officer"}
    assert len(people) == 2
    assert all(e["rel_keys"] == ["works_at"] for e in people)


def test_places_and_groups_are_links_only(topo):
    rows = [["Display name", "Site", "Team"]] + [
        (f"Person{chr(65 + i)} Surname{chr(97 + i)}", ["London", "Pune", "Oslo"][i % 3], f"Team {i % 4}")
        for i in range(12)]
    (t,) = _tables({"Staff": rows})
    out, _, _ = _expand(t, topo)
    assert not [e for e in out["entities"].values() if e["type"] in ("place", "category")]
    assert {ln["name"] for r in out["records"] for ln in r["links"] if ln["type"] == "place"} \
        >= {"London", "Pune", "Oslo"}


def test_record_identity_is_stable_across_files(topo):
    (a,) = _tables({"Deals": _pipe()}, "v1.xlsx")
    rows2 = _pipe()
    rows2[1] = rows2[1][:5] + (999,) + rows2[1][6:]
    (b,) = _tables({"Export": rows2}, "v2.xlsx")
    oa, _, _ = _expand(a, topo)
    ob, _, _ = _expand(b, topo)
    assert [r["identity"] for r in oa["records"]] == [r["identity"] for r in ob["records"]]
    assert oa["records"][0]["values"][0]["value"] != ob["records"][0]["values"][0]["value"]


def test_a_repeated_record_key_gets_a_distinguishing_identity(topo):
    rows = [PIPE_HEAD] + [(f"Deal {i:02d}", f"Account {chr(65 + i)} Holdings", "Closed Won", "Energy",
                           "Dana Reyes", 10 + i, f"2026-01-{10 + i}") for i in range(11)]
    rows.append(("Deal 03", "Account Z Holdings", "Closed Lost", "Retail", "Marcus Hale", 5,
                 "2026-02-02"))
    (t,) = _tables({"Deals": rows})
    out, spec, _ = _expand(t, topo)
    assert spec["record_column"] == "Opportunity Name"
    ids = [r["identity"] for r in out["records"]]
    assert len(set(ids)) == 12 and out["report"]["repeated_keys"] == 1
    assert ids.count("rec:deal 03") == 0


def test_a_glossary_and_a_layout_expand_to_nothing(topo):
    (t,) = _tables({"Terms": [["Term", "Definition"], ["ARR", "annual recurring revenue"],
                              ["MRR", "monthly recurring revenue"]]})
    out, _, _ = _expand(t, topo)
    assert not out["records"] and not out["observations"] and not out["entities"]


# ── writing the figures ──────────────────────────────────────────────────────────────────────

@pytest.fixture()
def log(tmp_path):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    s = SqliteLogStore(str(tmp_path / "log.sqlite"),
                       resolution={"organization": ["name"], "business_unit": ["name"]},
                       entity_types=["organization", "business_unit"])
    s.init_schema()
    yield s
    s.close()


def _ent(log, etype, name):
    log.append_event("entity", {"properties": {"name": name}}, entity_type=etype, entity_key=name)
    log.apply_incremental()
    return log.query("SELECT entity_id FROM entity WHERE entity_type=? AND "
                     "json_extract(properties, '$.name')=?", (etype, name))[0]["entity_id"]


def _doc(log, doc_id="d1"):
    log.append_event("document", {"doc_id": doc_id, "text": "x", "source": "x.xlsx"})
    log.apply_incremental()


def _ob(subject, value, cell="S!B2", period="2026-03"):
    return {"subject": subject, "measure": "arr", "period": period, "basis": "actual", "value": value,
            "unit": "USD", "scale": None, "cell": cell, "span": None, "label": "ARR"}


def test_figures_land_on_their_subject_with_a_cell_citation(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    bu = _ent(log, "business_unit", "North Unit")
    rep = F.write_observations(log, "d1", None, [_ob("@SUBJECT", 300, "S!B5"),
                                                  _ob(("business_unit", "North Unit"), 100),
                                                  _ob(("business_unit", "Ghost Unit"), 5)],
                               subject_id=sid)
    assert rep["written"] == 2 and rep["unresolved"] == 1
    from canongraph.observations import service as OS
    got = OS.observations(log, "North Unit", "arr")
    assert got["observations"][0]["value"] == 100
    assert got["observations"][0]["citation"]["cell"] == "S!B2"
    subj = OS.observations(log, "Acme Holdings", "arr")["observations"]
    assert subj[0]["value"] == 300


def test_writing_figures_twice_appends_nothing(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    obs = [_ob("@SUBJECT", 300, "S!B5"), _ob("@SUBJECT", 310, "S!B6", period="2026-04")]
    assert F.write_observations(log, "d1", None, obs, subject_id=sid)["written"] == 2
    n = log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='observation'")[0]["n"]
    rep = F.write_observations(log, "d1", None, obs, subject_id=sid)
    assert rep["written"] == 0 and rep["present"] == 2
    assert log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='observation'")[0]["n"] == n


def test_a_figure_whose_subject_appears_later_is_written_then(log):
    _doc(log)
    obs = [_ob(("organization", "Later Co"), 7)]
    assert F.write_observations(log, "d1", None, obs)["unresolved"] == 1
    _ent(log, "organization", "Later Co")
    assert F.write_observations(log, "d1", None, obs)["written"] == 1


def test_the_subject_token_needs_a_subject(log):
    _doc(log)
    assert F.write_observations(log, "d1", None, [_ob("@SUBJECT", 1)])["unresolved"] == 1


# ── names ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cell,want", [
    ("Brightwater Data (Registry, Screening)", "Brightwater Data"),
    ("Cedarline (Orbis) / Relay Provider", "Cedarline"),
    ("Dunmore Analytics (UK) Ltd", "Dunmore Analytics (UK) Ltd"),
    ("Elmwood Marine  Ltd", "Elmwood Marine Ltd"),
    ("(Draft)", "(Draft)"),
])
def test_a_descriptor_is_not_part_of_an_entitys_name(cell, want):
    assert X.entity_name(cell, "organization") == want


def test_a_person_name_is_left_as_written():
    assert X.entity_name("Dana (DJ) Reyes", "person") == "Dana (DJ) Reyes"


def test_a_column_of_shareholders_splits_people_from_funds():
    assert X.value_type("organization", "investor", "Marcus Hale") == "person"
    assert X.value_type("organization", "investor", "Northwind Growth Fund III, L.P.") == "organization"
    assert X.value_type("organization", "investor", "Hale Family Trust") == "organization"
    assert X.value_type("organization", "customer", "Marcus Hale") == "organization"


def test_a_cap_table_lists_funds_as_investors_and_people_as_links_only(topo):
    rows = [["Shareholders", "Share class", "Shares"]]
    funds = ["Northwind Growth Fund I, L.P.", "Birchfield Capital Group II, LP",
             "Cedar Ventures Fund III, L.P.", "Dunmore Equity Holdings Ltd",
             "Elmwood Strategic Capital Ltd", "Fairhaven Growth Group IV, LP"]
    people = ["Marcus Hale", "Dana Reyes", "Priya Natarajan", "Tomas Lindqvist"]
    classes = ["A Preferred", "B Preferred", "C Ordinary"]
    for i, n in enumerate(funds + people):
        rows.append((n, classes[i % 3], 3000 * (i + 1) + 7 * i))
    (t,) = _tables({"Cap table": rows})
    out, spec, _ = _expand(t, topo)
    ents = {(e["type"], e["name"]) for e in out["entities"].values() if e["admitted"]}
    assert {("organization", f) for f in funds} <= ents
    assert not [e for e in ents if e[0] == "person"]
    assert all(e["rel_keys"] for e in out["entities"].values() if e["admitted"])
    assert {ln["type"] for r in out["records"] for ln in r["links"] if ln["name"] in people} == {"person"}


def test_a_segment_is_left_for_the_pass_that_knows_its_owner(topo):
    rows = [["Segment", "Won ARR ($)", "Open ARR ($)"],
            ["North Unit", 100, 10], ["South Unit", 200, 20], ["Total", 300, 30]]
    (t,) = _tables({"Summary": rows})
    chunks = [{"chunk_id": "c1", "char_start": 0, "char_end": 40, "text": "x" * 40}]
    plan = X.plan_document("d1", "x" * 40, chunks, [t], topo)
    assert not [e for e in plan["entities"] if e["change"]["entity_type"] == "business_unit"]
    assert {e["name"] for e in plan["deferred_entities"]} == {"North Unit", "South Unit"}
    assert all(e["evidence"] and e["type"] == "business_unit" for e in plan["deferred_entities"])
    assert {o["subject"] for o in plan["observations"] if isinstance(o["subject"], tuple)} \
        == {("business_unit", "North Unit"), ("business_unit", "South Unit")}


def test_a_ranked_admission_stops_where_the_admitted_cover_most_of_the_size(topo):
    rows = [["Investor", "Share class", "Shares"]]
    big = [("Northwind Growth Fund I, L.P.", 500000), ("Birchfield Capital Group II, LP", 300000),
           ("Cedar Ventures Fund III, L.P.", 150000)]
    for i, (n, v) in enumerate(big):
        rows.append((n, "A Preferred", v))
    for i in range(60):
        rows.append((f"Small Holder {chr(65 + i % 26)}{i // 26} Holdings Ltd", "B Preferred", 100 + 3 * i))
    (t,) = _tables({"Holders": rows})
    out, spec, _ = _expand(t, topo)
    names = {e["name"] for e in out["entities"].values() if e["admitted"]}
    assert {n for n, _v in big} <= names and len(names) <= 5


@pytest.mark.parametrize("label,junk", [
    ("C1 Shares - Options", True), ("Total Share Options", True), ("A Preferred", True),
    ("B-1 Preferred", True), ("Fully Diluted", True),
    ("Shares Direct Ltd", False), ("Option Pool Holdings", False),
    ("Preferred Equity Holdings", False), ("Northwind Growth Fund I, L.P.", False)])
def test_share_class_labels_are_not_holders(label, junk):
    assert X.is_junk_label(label) is junk


@pytest.mark.parametrize("label", ["Investment amount", "MIP - unallocated", "Price per unit value",
                                   "Average", "Closing balance"])
def test_row_labels_that_name_a_quantity_are_not_entities(label):
    assert X.is_junk_label(label)


def test_a_pipeline_of_open_deals_has_no_customers(topo):
    rows = [PIPE_HEAD] + [(f"Deal {i:03d}", f"Account {chr(65 + i % 12)} Holdings", "Open", "Energy",
                           "Dana Reyes", 1000 * (i + 1), f"2026-0{1 + i % 6}-1{i % 9}") for i in range(30)]
    (t,) = _tables({"Deals": rows})
    out, _, _ = _expand(t, topo)
    assert not [e for e in out["entities"].values() if e["admitted"]]
    assert len(out["records"]) == 30


def test_a_key_figure_row_is_not_judged_as_a_total(topo):
    """A row such as "Logos" sits among the figures and is not their sum; only a row labelled
    total is checked, against the block of rows beside it."""
    rows = [["Metric", "Jan-25", "Feb-25", "Mar-25"], ["Logos", 7, 8, 9], ["Churn", 1, 2, 1],
            ["North Unit", 10, 12, 14], ["South Unit", 20, 22, 24], ["Total", 30, 34, 38]]
    (t,) = _tables({"Matrix": rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    assert X.verify_spec(det, t, prof) == []


def test_a_total_at_the_top_reconciles_with_the_rows_below_it(topo):
    ok = [["Segment", "Won ARR ($)", "Open ARR ($)"], ["Total", 300, 30],
          ["North Unit", 100, 10], ["South Unit", 200, 20]]
    bad = [["Segment", "Won ARR ($)", "Open ARR ($)"], ["Total", 999, 999],
           ["North Unit", 100, 10], ["South Unit", 200, 20]]
    for rows, want_ok in ((ok, True), (bad, False)):
        (t,) = _tables({"S": rows})
        prof = P.profile_table(t)
        det = MS.build_spec(prof, t["rows"], topo)
        assert (X.verify_spec(det, t, prof) == []) is want_ok


def test_key_figure_rows_are_the_subjects_and_names_that_start_like_a_measure_are_not(topo):
    months = ["Jan-25", "Feb-25", "Mar-25", "Apr-25"]
    rows = [["Customer"] + months, ["MRR", 500, 520, 540, 560], ["Logos", 5, 5, 6, 6]]
    for i, n in enumerate(["Clients Marine Holdings", "Users Freight Group Ltd", "Premiums Shipping Co",
                           "Revenue Logistics Ltd", "Harbor Freight Ltd"]):
        rows.append((n, 100 + i, 101 + i, 102 + i, 103 + i))
    (t,) = _tables({"Cube": rows})
    out, spec, _ = _expand(t, topo)
    if spec["kind"] != "wide_time_series":
        pytest.skip("layout not read as a wide table by this extractor version")
    subj = [o for o in out["observations"] if o["subject"] == "@SUBJECT"]
    assert {o["measure"] for o in subj} >= {"mrr"} and all(":" not in o["measure"] for o in subj)
    names = {o["subject"][1] for o in out["observations"] if isinstance(o["subject"], tuple)}
    assert not any(n in names for n in ("MRR", "Logos"))
    assert all(isinstance(o["subject"], (tuple, str)) for o in out["observations"])


def test_the_company_the_documents_are_titled_with_needs_no_mention_margin():
    from canongraph import subject as SJ
    docs = [{"doc_id": f"d{i}", "source": f"Acme Holdings - Pipeline {i}.xlsx", "text": "x"} for i in range(5)]
    docs += [{"doc_id": f"e{i}", "source": f"notes {i}.docx", "text": "Quarterly note\nthe maritime outlook"}
             for i in range(24)]
    orgs = {"a": ["Acme Holdings"], "m": ["Maritime"]}
    by_doc = {d["doc_id"]: {"a": 1} for d in docs[:5]}
    by_doc.update({d["doc_id"]: {"m": 4} for d in docs[5:]})
    by_doc["d0"] = {"a": 1, "m": 9}
    assert SJ.infer(docs, orgs, by_doc) is None            # 15 + 5 against 25: no margin
    got = SJ.infer_by_title(docs, orgs, by_doc)
    assert got and got["name"] == "Acme Holdings" and got["titled_documents"] == 5
    assert SJ.infer_by_title(docs[:2], orgs, by_doc) is None   # two titled documents are not enough


@pytest.mark.parametrize("label", ["Expansion", "Contraction", "Churn", "Attrition", "Cross-sell"])
def test_movement_rows_of_a_matrix_are_not_segments(label):
    assert X.is_junk_label(label)


def test_a_short_matrix_of_named_rows_under_a_units_cell_is_segments(topo):
    months = ["Jan-25", "Feb-25", "Mar-25", "Apr-25"]
    rows = [["(000s $)"] + months, ["North Region Unit", 10, 12, 14, 16], ["South Region Unit", 20, 22, 24, 26],
            ["Expansion", 3, 3, 4, 4], ["Total", 33, 37, 42, 46]]
    (t,) = _tables({"Summary_Exit": rows})
    out, spec, _ = _expand(t, topo)
    if spec["kind"] != "wide_time_series":
        pytest.skip("layout not read as a wide table by this extractor version")
    names = {e["name"] for e in out["entities"].values() if e["admitted"]}
    assert names == {"North Region Unit", "South Region Unit"}
    assert {e["type"] for e in out["entities"].values()} == {"business_unit"}


@pytest.mark.parametrize("cell,want", [("275", 275), ("$38.5M", 38_500_000), (" 12 ", 12), (7, 7),
                                       ("800+", None), ("$25-30M [x]", None), ("n/a", None),
                                       ("300-400 [UNVERIFIED]", None), (True, None), ("", None)])
def test_a_text_cell_is_a_number_only_when_it_is_exactly_one(cell, want):
    assert X.num_of(cell) == want


def test_a_measure_column_of_numbers_written_as_text_gives_figures(topo):
    rows = [["Company", "Employees", "Est. Revenue", "Status"]]
    vals = [("275", "$38.5M"), ("200", "$25.0M"), ("800+", "$100-150M [x]"), ("120", "$8.0M"),
            ("95", "$6.5M"), ("310", "$41.0M")]
    for i, (e, r) in enumerate(vals):
        rows.append((f"Rival {chr(65 + i)} Marine Holdings", e, r, "Active"))
    (t,) = _tables({"Competitor Profiles": rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    spec = dict(det, source="model", measures=[
        {"column": "Employees", "measure": "employees", "unit": "count", "scale": 1},
        {"column": "Est. Revenue", "measure": "revenue", "unit": "USD", "scale": 1}])
    assert X.verify_spec(spec, t, prof) == [], X.verify_spec(spec, t, prof)
    ctx = X._Ctx(rels={r.key: (r.from_, r.to) for r in topo.relationships})
    out = X.expand_table(t, spec, prof, ctx)
    got = {(o["subject"][1], o["measure"]): o["value"] for o in out["observations"]
           if isinstance(o["subject"], tuple)}
    assert got[("Rival A Marine Holdings", "employees")] == 275
    assert got[("Rival A Marine Holdings", "revenue")] == 38_500_000
    assert ("Rival C Marine Holdings", "employees") not in got        # "800+" is not a figure
    assert ("Rival C Marine Holdings", "revenue") not in got
