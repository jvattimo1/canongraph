"""cg228 - Overview accuracy, round 4. Invented data only; each rule is tested on differently shaped examples."""
import pytest

from canongraph.overview import factsheet as F, page as PG

KEYS = [{"doc_id": "a", "name": "A", "priority": 0}, {"doc_id": "b", "name": "B", "priority": 1},
        {"doc_id": "c", "name": "C", "priority": 2}]


def _sys(doc, name, cat=None, vendor=None, start=0):
    f = {"name": name}
    if cat:
        f["category"] = cat
    if vendor:
        f["vendor"] = vendor
    return doc, {"id": "t_systems", "fields": f, "quote": f"{name} is used", "start": start}


def _rows(*pairs):
    recs = {}
    for i, (doc, a) in enumerate(pairs):
        a = {**a, "start": i}
        recs.setdefault(doc, {"answers": []})["answers"].append(a)
    return F.merge_tables(KEYS, recs).get("t_systems", [])


def _names(rows):
    return [r["fields"]["name"] for r in rows]


# ── item 1: one system, long and short ──────────────────────────────────────────────────────

@pytest.mark.parametrize("long,short,vendor", [
    ("Rowanix Ledger Suite Enterprise Edition", "Rowanix Ledger", "Rowanix"),
    ("Hazelmark Pipelines", "Pipelines", "Hazelmark"),
    ("Enterprise Resource Planning", "ERP", None),
    ("Fernwick Staff Planner v4", "Staff Planner", "Fernwick")])
def test_short_and_long_names_are_one_row(long, short, vendor):
    rows = _rows(_sys("a", long, "finance", vendor), _sys("b", short, "finance"))
    assert _names(rows) == [long]
    assert rows[0]["also_written"] == [short]
    assert {s["doc_id"] for s in rows[0]["sources"]} == {"a", "b"}
    t = PG.technology(rows)
    assert t[0]["also_written"] == [short] and len(t[0]["sources"]) == 2


def test_two_rows_of_one_document_are_two_systems():
    rows = _rows(_sys("a", "Rowanix Ledger Suite", "finance", "Rowanix"), _sys("a", "Rowanix Ledger", "finance", "Rowanix"))
    assert len(rows) == 2


def test_a_product_and_its_addon_side_by_side_stay_two():
    rows = _rows(_sys("a", "Larchwell Dashboards", "data", "Larchwell"), _sys("a", "Larchwell Dashboards Mobile", "data", "Larchwell"))
    assert len(rows) == 2


def test_two_products_sharing_a_makers_name_stay_two():
    rows = _rows(_sys("a", "Norvale Cloud", "infrastructure", "Norvale"), _sys("b", "Norvale Dashboards", "data", "Norvale"),
                 _sys("c", "Norvale Workplace", "infrastructure", "Norvale"))
    assert len(rows) == 3


def test_a_short_name_that_fits_two_long_names_merges_with_neither():
    rows = _rows(_sys("a", "Ashgrove Reports Suite", "data", "Ashgrove"), _sys("b", "Ashgrove Reports Studio Pro", "data", "Ashgrove"),
                 _sys("c", "Reports", "data"))
    assert len(rows) == 3


def test_contradicting_categories_do_not_merge():
    rows = _rows(_sys("a", "Quillfield Workflow Suite", "hr", "Quillfield"), _sys("b", "Workflow", "security"))
    assert len(rows) == 2


def test_other_category_does_not_contradict():
    rows = _rows(_sys("a", "Quillfield Workflow Suite", "hr", "Quillfield"), _sys("b", "Workflow", "other"))
    assert _names(rows) == ["Quillfield Workflow Suite"]


def test_maker_name_alone_is_the_one_product_of_that_maker():
    # decided after this round was scored: a report that calls a system by its maker's name alone
    # means the maker's one listed product (tests/test_cg228b_brand_alone.py holds the cases that
    # must NOT merge: two products of one maker, one document, contradicting categories)
    rows = _rows(_sys("a", "Quillfield Workflow Suite", "hr", "Quillfield"), _sys("b", "Quillfield", "hr"))
    assert _names(rows) == ["Quillfield Workflow Suite"]


# ── item 2: a closed or planned site is not a current site ───────────────────────────────────
import datetime as _dt
from canongraph.overview import sites as SITES, state as STATE
from tests.test_cg186_overview_sites import _put
from tests.test_cg167_overview import S, Fake, _on  # noqa: F401

TODAY = _dt.date(2026, 12, 4)


def _cities(r):
    return {s["city"] for s in r["sites"]}


def test_status_column_closed_and_planned_rows_are_set_apart(S, tmp_path):
    rows = [["Site", "Country", "Status", "Staff"], ["Munich", "Germany", "Open", 40], ["Lyon", "France", "Closed", 0],
            ["Graz", "Austria", "Planned", 0], ["Vienna", "Austria", "Operating", 12], ["Turin", "Italy", "Under construction", 0]]
    _put(S, tmp_path, "s1.xlsx", {"Sites": rows})
    r = SITES.find(S._store(), today=TODAY)
    assert _cities(r) == {"Munich", "Vienna"}
    assert {c["iso"] for c in r["countries"]} == set()
    assert {(c["name"], c["state"], c["class"]) for c in r["closed"]} == {
        ("Lyon", "Closed", "closed"), ("Graz", "Planned", "planned"), ("Turin", "Under construction", "planned")}
    lyon = next(c for c in r["closed"] if c["name"] == "Lyon")
    assert lyon["sources"][0]["cell"] == "A3" and lyon["sources"][1]["cell"] == "C3"


def test_german_dates_a_past_closing_closes_a_future_one_does_not(S, tmp_path):
    rows = [["Standort", "Land", "Geschlossen am"], ["Graz", "Österreich", "31.03.2025"], ["Lyon", "Frankreich", "30.06.2027"],
            ["München", "Deutschland", None]]
    _put(S, tmp_path, "s2.xlsx", {"Werke": rows})
    r = SITES.find(S._store(), today=TODAY)
    assert len(r["sites"]) == 2 and "Lyon" in _cities(r)
    assert [c["name"] for c in r["closed"]] == ["Graz"] and "31.03.2025" in r["closed"][0]["state"]


def test_opening_date_in_the_future_is_planned_past_is_open(S, tmp_path):
    rows = [["Plant", "City", "Country", "Opened", "Closed"], ["North works", "Graz", "Austria", "2019-05-01", None],
            ["New works", "Lyon", "France", "2028-01-15", None], ["Old works", "Vienna", "Austria", "1999", "2024-12-31"]]
    _put(S, tmp_path, "s3.xlsx", {"P": rows})
    r = SITES.find(S._store(), today=TODAY)
    assert "Graz" in _cities(r) and "Lyon" not in _cities(r) and "Vienna" not in _cities(r)
    assert {(c["name"], c["class"]) for c in r["closed"]} == {("Lyon", "planned"), ("Vienna", "closed")}


def test_no_status_column_is_as_before(S, tmp_path):
    _put(S, tmp_path, "s4.xlsx", {"S": [["Site", "Country"], ["Graz", "Austria"], ["Lyon", "France"]]})
    r = SITES.find(S._store(), today=TODAY)
    assert _cities(r) == {"Graz", "Lyon"} and r["closed"] == []


def test_a_state_column_of_us_states_is_not_a_status_column(S, tmp_path):
    rows = [["Site", "State", "Country"], ["Springfield", "IL", "USA"], ["Austin", "TX", "USA"]]
    _put(S, tmp_path, "s5.xlsx", {"S": rows})
    r = SITES.find(S._store(), today=TODAY)
    assert r["closed"] == []


def test_reading_rows_with_a_state_leave_the_counts_and_go_to_the_closed_group():
    def row(city, country, st=None, quote=None):
        f = {"city": city, "country": country}
        if st:
            f["state"] = st
        return {"id": "t_sites", "fields": f, "quote": quote or f"{city} {country}", "start": 0}
    recs = {"a": {"answers": [row("Lyon", "France"), row("Graz", "Austria", "closed 2024"),
                              row("Turin", "Italy", None, "Turin: plant under construction"),
                              row("Vienna", "Austria", None, "Vienna office was closed in 2023")]}}
    t = F.merge_tables(KEYS, recs)
    assert [r["fields"]["city"] for r in t["t_sites"]] == ["Lyon"]
    cl = PG.closed_sites(None, t["t_sites_closed"])
    assert {c["name"]: c["state_class"] for c in cl} == {"Graz": "closed", "Turin": "planned", "Vienna": "closed"}
    more = PG.location_more([], None, t["t_sites_closed"])
    assert len(more["closed"]) == 3


def test_a_closing_in_the_future_row_stays_current():
    assert STATE.site_state_of_text("to be closed in 2027") == "open"
    assert STATE.site_row_state("close", "Closing date", "2027-06-30", TODAY) is None
    assert STATE.site_row_state("open", "Planned opening", "2027-06-30", TODAY)[0] == "planned"
    assert STATE.site_row_state("status", "Statut", "Fermé", TODAY)[0] == "closed"


# ── item 3: a system that is not in use is not a system in use ───────────────────────────────

def _srow(doc, name, state=None, quote=None, cat="data"):
    f = {"name": name, "category": cat}
    if state:
        f["state"] = state
    return doc, {"id": "t_systems", "fields": f, "quote": quote or f"{name} | {state or 'in use'}", "start": 0}


def _tables(*pairs):
    recs = {}
    for i, (doc, a) in enumerate(pairs):
        recs.setdefault(doc, {"answers": []})["answers"].append({**a, "start": i})
    return F.merge_tables(KEYS, recs)


@pytest.mark.parametrize("state,cls", [("Decommissioned 2024", "retired"), ("Sunset", "retired"), ("Legacy, replaced in 2023", "retired"),
                                       ("Planned", "planned"), ("In implementation", "planned"), ("Pilot", "planned"),
                                       ("Stillgelegt", "retired"), ("En projet", "planned")])
def test_a_state_cell_sets_a_system_apart(state, cls):
    t = _tables(_srow("a", "Cedarline Ledger", None), _srow("a", "Oakmoor Reports", state))
    assert _names(t["t_systems"]) == ["Cedarline Ledger"]
    assert [(r["fields"]["name"], r["state_class"], r["state_text"]) for r in t["t_systems_closed"]] == [("Oakmoor Reports", cls, state)]
    assert PG.technology_closed(t["t_systems_closed"])[0]["state"] == state


@pytest.mark.parametrize("state", ["Active", "Live", "in use", "Production"])
def test_a_system_in_use_stays(state):
    t = _tables(_srow("a", "Oakmoor Reports", state))
    assert _names(t["t_systems"]) == ["Oakmoor Reports"] and "t_systems_closed" not in t


def test_the_rows_own_quote_that_says_retired_drops_it_from_use():
    t = _tables(_srow("a", "Birchfield Archive", None, "Birchfield Archive was decommissioned in March 2024"),
                _srow("a", "Pinegate Planner", None, "Pinegate Planner is planned for next year"),
                _srow("a", "Elmhurst HR", None, "Elmhurst HR (replaced a spreadsheet in 2019) is used by all staff"))
    assert _names(t["t_systems"]) == ["Elmhurst HR"]
    assert {r["fields"]["name"] for r in t["t_systems_closed"]} == {"Birchfield Archive", "Pinegate Planner"}


@pytest.mark.parametrize("doc", ["Willowbank Proposal.docx", "Aspen Product Brochure.pdf", "Quotation 2026-04.pdf"])
def test_a_product_a_vendors_own_document_offers_is_not_a_system(doc):
    keys = KEYS + [{"doc_id": "v", "name": doc, "priority": 3}]
    recs = {"a": {"answers": [_srow("a", "Cedarline Ledger")[1]]}, "v": {"answers": [_srow("v", "Aspen Suite")[1]]}}
    t = F.merge_tables(keys, recs)
    assert _names(t["t_systems"]) == ["Cedarline Ledger"]
    assert t["t_systems_closed"][0]["state_class"] == "offered"


def test_a_vendor_document_that_is_the_only_source_still_gives_no_system():
    keys = [{"doc_id": "v", "name": "Hollin Proposal.docx", "priority": 0}]
    t = F.merge_tables(keys, {"v": {"answers": [_srow("v", "Hollin Suite")[1]]}})
    assert "t_systems" not in t and len(t["t_systems_closed"]) == 1


# ── item 4: a study that compares several companies ──────────────────────────────────────────
from canongraph.overview import compare as CMP, keydocs as KD, subject as SJ
from tests.test_cg186_overview_sites import _xlsx

SUBJ = {"name": "Larch Parking B.V.", "names": ["Larch Parking B.V.", "Larch Parking"], "by": "documents"}


def _docx(S, tmp_path, name, paras):
    import docx
    d = docx.Document()
    for p in paras:
        d.add_paragraph(p)
    p = tmp_path / name
    d.save(str(p))
    S.ingest_file(str(p))


def _found(S, subj=SUBJ, others=()):
    store = S._store()
    return CMP.find(store, KD.register(store), subj, others)


def _names_of(S, found):
    store = S._store()
    nm = {d["doc_id"]: d["name"] for d in KD.register(store)}
    return {nm[k]: v["how"] for k, v in found.items()}


def test_company_heads_over_measures_is_a_comparison(S, tmp_path):
    rows = [["Measure", "Larch Parking", "Sorrel Park", "Hazel Mobility", "Peer median"], ["Revenue", 120, 340, 95, 110],
            ["EBITDA", 17, 65, 10, 14], ["Employees", 800, 2100, 640, 700], ["Capex", 6, 20, 4, 5], ["Net debt", 30, 90, 12, 25]]
    _put(S, tmp_path, "Peers 2026.xlsx", {"Operators": rows})
    assert _names_of(S, _found(S)) == {"Peers 2026.xlsx": "tables"}


def test_company_rows_under_a_peer_header_is_a_comparison_without_the_subject(S, tmp_path):
    rows = [["Operator", "Revenue", "Margin"], ["Sorrel Park GmbH", 340, 0.19], ["Hazel Mobility AG", 95, 0.11],
            ["Quince Garages Ltd", 210, 0.15], ["Aspen Lots plc", 160, 0.12]]
    _put(S, tmp_path, "League table.xlsx", {"Ranking": rows})
    assert _names_of(S, _found(S)) == {"League table.xlsx": "tables"}


def test_a_french_benchmark_by_title_and_repeated_names(S, tmp_path):
    body = ["Étalonnage du marché du stationnement", "Sorrel Park GmbH est le plus grand. " * 3 + "Hazel Mobility AG suit. " * 3]
    _docx(S, tmp_path, "etalonnage.docx", body)
    assert _names_of(S, _found(S)) == {"etalonnage.docx": "title"}


def test_a_report_about_the_subject_with_competitors_in_a_paragraph_is_not_one(S, tmp_path):
    _docx(S, tmp_path, "Annual report.docx", ["Larch Parking annual report", "Our competitors include Sorrel Park GmbH, Hazel Mobility AG and Quince Garages Limited. " * 4])
    assert _found(S) == {}


def test_a_customer_list_of_the_subject_is_not_one(S, tmp_path):
    rows = [["Customer", "Revenue", "Share"], ["Sorrel Park GmbH", 34, 0.19], ["Hazel Mobility AG", 9, 0.11],
            ["Quince Garages Ltd", 21, 0.15], ["Aspen Lots plc", 16, 0.12]]
    _put(S, tmp_path, "Larch Customer List.xlsx", {"C": rows})
    assert _found(S) == {}


def test_a_title_with_only_one_other_company_is_not_one(S, tmp_path):
    _docx(S, tmp_path, "Benchmark Larch vs Sorrel.docx", ["Benchmark Larch Parking vs Sorrel Park GmbH", "Sorrel Park GmbH " * 6])
    assert _found(S) == {}


def test_a_deal_document_with_a_peer_table_is_never_classed(S, tmp_path):
    rows = [["Measure", "Larch Parking", "Sorrel Park", "Hazel Mobility", "Aspen Lots"], ["Revenue", 1, 2, 3, 4]]
    _put(S, tmp_path, "Larch Information Memorandum.xlsx", {"Peers": rows})
    assert _found(S) == {}


def test_a_comparison_document_is_set_aside_and_the_person_can_bring_it_back():
    reg = [{"doc_id": "d1", "name": "Peers.xlsx", "head": ""}]
    ctx = SJ.analyse(reg, {}, None, {}, "")
    ctx.mark_comparison({"d1": {"how": "tables"}})
    assert ctx.other_ids() == {"d1"}
    g = SJ.other_companies(ctx, {"d1": "Peers.xlsx"})
    assert g[0]["compares"] is True and g[0]["name"] == "several companies"
    ctx2 = SJ.analyse(reg, {}, None, {"d1": {"about": "subject"}}, "")
    ctx2.mark_comparison({"d1": {"how": "tables"}}, decided=["d1"])
    assert ctx2.other_ids() == set()


# ── item 5: forecast years of the base-case model ────────────────────────────────────────────
from canongraph.overview import pnl as PL
from tests.test_cg185_overview_pnl import _wb

TY5 = 2026


def _stmt(head, labels, years, flag=""):
    """rows of a statement: heading, unit, blank, header, then one row per label (values grow by year)"""
    rows = [["Statement"], ["EUR m"], [], [labels[0]] + [f"{y}{flag}" if isinstance(flag, str) else flag(y) for y in years]]
    return rows


def _anchor(tmp_path, name="Annual report.xlsx", years=("FY2023A", "FY2024A", "FY2025A"), labels=("Net sales", "Cost of goods sold", "Gross profit", "Sales", "EBITDA", "EBIT"),
            head="Line item", base=1000):
    rows = [["Income statement"], ["EUR m"], [], [head] + list(years)]
    for i, lab in enumerate(labels):
        rows.append([lab] + [base + 100 * n - 150 * i for n, _y in enumerate(years)])
    return _wb(tmp_path, name, {"IS": rows})


def _model(tmp_path, name="Model v3.xlsx", sheet="Base case", years=("FY2023A", "FY2024A", "FY2025A", "FY2026F", "FY2027F", "FY2028F"),
           labels=("Net sales", "Gross profit", "EBITDA", "EBIT", "Sales"), base=1000, shift=0, head="Line item"):
    full = ("Net sales", "Cost of goods sold", "Gross profit", "Sales", "EBITDA", "EBIT")
    rows = [["Model"], ["EUR m"], [], [head] + list(years)]
    for lab in labels:
        i = full.index(lab)
        rows.append([lab] + [base + 100 * n - 150 * i + shift for n, _y in enumerate(years)])
    return _wb(tmp_path, name, {sheet: rows})


def _both(S, tmp_path, anchor, model):
    S.ingest_file(anchor)
    S.ingest_file(model)
    return PL.pnl(F.store_of(S), None, today_year=TY5)


def _cols(res):
    return [(p["id"], p["basis"]) for p in res["periods"]]


def test_forecast_years_of_the_base_model_are_added_when_it_ties(S, tmp_path):
    res = _both(S, tmp_path, _anchor(tmp_path), _model(tmp_path))
    assert res["spine"]["document"].startswith("Annual report")
    assert _cols(res) == [("FY2023", "actual"), ("FY2024", "actual"), ("FY2025", "actual"),
                          ("FY2026", "forecast"), ("FY2027", "forecast"), ("FY2028", "forecast")]
    ns = next(ln for ln in res["lines"] if ln["id"] == "net_sales")
    c = ns["cells"]["FY2027"]
    assert c["value"] == 1400 and c["document"].startswith("Model") and c["cell"] and c["basis"] == "forecast"
    assert res["left_out"]["forecast_from"]["years"] == ["FY2026", "FY2027", "FY2028"]
    assert ns["cells"]["FY2025"]["document"].startswith("Annual report")          # actual years stay the statement's


def test_german_labels_and_other_flags_tie_the_same_way(S, tmp_path):
    a = _anchor(tmp_path, "Jahresbericht.xlsx", ("GJ 2023", "GJ 2024", "GJ 2025"),
                ("Umsatz", "Materialaufwand", "Bruttoergebnis", "Vertriebskosten", "EBITDA", "Betriebsergebnis"), "Position")
    m = _model(tmp_path, "Planung.xlsx", "Basisfall", ("2023A", "2024A", "2025A", "2026E", "2027E"),
               ("Net sales", "Gross profit", "EBITDA", "EBIT"), head="Line")
    res = _both(S, tmp_path, a, m)
    assert _cols(res)[-2:] == [("FY2026", "forecast"), ("FY2027", "forecast")]


def test_a_model_that_does_not_tie_adds_nothing_and_says_where_the_forecast_is(S, tmp_path):
    res = _both(S, tmp_path, _anchor(tmp_path), _model(tmp_path, shift=400))
    assert all(b != "forecast" for _i, b in _cols(res))
    assert res["left_out"]["forecast_elsewhere"]["years"] == ["FY2026", "FY2027", "FY2028"]
    assert res["left_out"]["forecast_elsewhere"]["document"].startswith("Model")


@pytest.mark.parametrize("sheet,name", [("Downside case", "Model v3.xlsx"), ("Upside", "Model v3.xlsx"), ("Base", "Model Budget 2026.xlsx")])
def test_a_scenario_or_a_budget_is_never_the_source(S, tmp_path, sheet, name):
    res = _both(S, tmp_path, _anchor(tmp_path), _model(tmp_path, name=name, sheet=sheet))
    assert all(b != "forecast" for _i, b in _cols(res))


def test_a_budget_column_is_not_a_forecast(S, tmp_path):
    m = _model(tmp_path, years=("FY2023A", "FY2024A", "FY2025A", "FY2026B", "FY2027B"))
    res = _both(S, tmp_path, _anchor(tmp_path), m)
    assert all(b != "forecast" for _i, b in _cols(res))


def test_a_hole_in_an_actual_year_is_not_filled(S, tmp_path):
    a = _anchor(tmp_path, years=("FY2021A", "FY2022A", "FY2023A"))
    m = _model(tmp_path, years=("FY2021A", "FY2022A", "FY2023A", "2024", "2025"))
    res = _both(S, tmp_path, a, m)
    assert all(b != "forecast" for _i, b in _cols(res))


def test_a_statement_that_has_its_own_forecast_year_is_left_alone(S, tmp_path):
    a = _anchor(tmp_path, years=("FY2023A", "FY2024A", "FY2025A", "FY2026F"))
    res = _both(S, tmp_path, a, _model(tmp_path))
    assert [i for i, _b in _cols(res)] == ["FY2023", "FY2024", "FY2025", "FY2026"]
    assert res["left_out"]["forecast_from"] is None


# ── item 6: smaller rules ────────────────────────────────────────────────────────────────────
import json as _json
from canongraph.overview import people as PE, questions as Q


def _ppl(*rows):
    items = [{"name": n, "role": r, "org": "Larch", "doc_id": d, "document": d, "where": "p.1", "quote": n} for n, r, d in rows]
    return {"key_people": {"kind": "people", "items": items}}


@pytest.mark.parametrize("stamps,first,second,role,also", [
    ({"a": ((2025, 3, 1), None), "b": ((2026, 1, 5), None)}, "Head of IT", "CIO", "CIO", ["Head of IT"]),
    ({"a": ((2026, 1, 5), None), "b": ((2025, 3, 1), None)}, "CIO", "Head of IT", "CIO", ["Head of IT"]),
    ({"a": (None, (2, 0)), "b": (None, (3, 0))}, "Leiter IT", "Chief Information Officer", "Chief Information Officer", ["Leiter IT"]),
    ({"a": ((2026, 1, 5), (1, 0)), "b": ((2026, 1, 5), (1, 0))}, "Head of IT", "CIO", "Head of IT", ["CIO"])])
def test_the_newest_documents_title_stands_the_older_kept_under_also(stamps, first, second, role, also):
    out = PE.from_facts(_ppl(("Mara Quist", first, "a"), ("Mara Quist", second, "b")), stamps)
    assert len(out) == 1 and out[0]["role"] == role and out[0].get("also_roles", []) == also


def test_the_namesake_at_another_organisation_does_not_lend_a_title():
    f = _ppl(("Mara Quist", "CIO", "a"))
    f["key_people"]["items"].append({"name": "Mara Quist", "role": "Adviser", "org": "Hollin Advisory", "doc_id": "b", "document": "b"})
    out = PE.from_facts(f, {"a": ((2025, 1, 1), None), "b": ((2026, 1, 1), None)})
    assert [p["role"] for p in out][0] == "CIO" and not out[0].get("also_roles")


def test_document_stamps():
    assert PE.doc_stamp("Plan v3.docx", "Status 5 March 2026 ...") == ((2026, 3, 5), (3, 0))
    assert PE.doc_stamp("x.docx", "Stand: 05.03.2026")[0] == (2026, 3, 5)
    assert PE.doc_stamp("x.docx", "Date 2026-03-05")[0] == (2026, 3, 5)
    assert PE.doc_stamp("x.docx", "no date here") == (None, None)


def _num(doc, value, quote, period="FY2025", start=0, unit=None):
    a = {"id": "revenue", "value": value, "period": period, "basis": "actual", "quote": quote, "start": start, "scope": "company"}
    if unit:
        a["unit"] = unit
    return doc, a


def _rev(currency, *pairs):
    recs = {}
    for doc, a in pairs:
        recs.setdefault(doc, {"answers": []})["answers"].append(a)
    return F.merge("deal", KEYS, recs, currency=currency)["revenue"]


@pytest.mark.parametrize("pairs,cur,main,other", [
    ((_num("a", "EUR 100m", "Revenue EUR 100m"), _num("b", "GBP 86m", "Revenue GBP 86m", start=2)), "GBP", "GBP 86m", "EUR 100m"),
    ((_num("a", "USD 540m", "Umsatz USD 540m"), _num("a", "CHF 480m", "Umsatz CHF 480m", start=9)), "CHF", "CHF 480m", "USD 540m"),
    ((_num("a", "SEK 1,200m", "Net sales SEK 1,200m"), _num("b", "EUR 108m", "Net sales EUR 108m", start=4)), "EUR", "EUR 108m", "SEK 1,200m")])
def test_the_tile_is_in_the_anchor_currency_the_other_only_as_a_second_value(pairs, cur, main, other):
    f = _rev(cur, *pairs)
    assert f["value"] == main and [v["value"] for v in f["values"]] == [other]


def test_no_anchor_currency_changes_nothing():
    f = _rev(None, _num("a", "EUR 100m", "Revenue EUR 100m"), _num("b", "GBP 86m", "Revenue GBP 86m", start=2))
    assert f["value"] == "EUR 100m"


def test_a_subsidiarys_figure_does_not_stand_for_the_companys():
    f = _rev(None, _num("a", "EUR 40m", "Revenue of the subsidiary Quince Ltd was EUR 40m"),
             _num("b", "EUR 900m", "Revenue was EUR 900m", start=3))
    assert f["value"] == "EUR 900m"


@pytest.mark.parametrize("heading,dropped", [
    ("Illustrative example: savings", True), ("Beispielrechnung Einsparungen", True), ("Exemple de calcul des économies", True),
    ("For illustration purposes only", True), ("Revenue by segment", False), ("Savings potential", False)])
def test_figures_on_a_page_headed_as_an_illustration_are_never_facts(heading, dropped):
    quote = "Revenue of EUR 500m in 2025"
    full = f"Intro text about the company.\n\nSlide 4\n\n{heading}\n\n{quote}\n\nSlide 5\n\nOther"
    reply = _json.dumps({"answers": [{"id": "revenue", "value": "EUR 500m", "period": "2025", "basis": "actual", "quote": quote}]})
    kept, drops = F.check(reply, Q.by_id("deal"), full)
    assert (kept == []) is dropped and (drops.get("illustrative", 0) == 1) is dropped


def test_an_example_in_prose_or_on_another_page_does_not_drop_a_figure():
    quote = "Revenue of EUR 500m in 2025"
    full = f"Illustrative example\n\nSlide 4\n\nHistory\n\nFor example, {quote}\n"
    reply = _json.dumps({"answers": [{"id": "revenue", "value": "EUR 500m", "period": "2025", "basis": "actual", "quote": quote}]})
    kept, _d = F.check(reply, Q.by_id("deal"), full)
    assert len(kept) == 1


def test_a_sheet_headed_as_an_example_is_no_statement(S, tmp_path):
    rows = [["Income statement"], ["EUR m"], [], ["Line", "FY2023A", "FY2024A", "FY2025A"], ["Net sales", 1, 2, 3], ["Gross profit", 1, 2, 3],
            ["EBITDA", 1, 2, 3], ["EBIT", 1, 2, 3], ["Sales", 1, 2, 3]]
    S.ingest_file(_wb(tmp_path, "m.xlsx", {"Illustrative example": rows}))
    assert PL.pnl(F.store_of(S), None, today_year=TY5) is None


def test_an_ordinary_word_town_is_placed_when_the_row_names_its_country(S, tmp_path):
    rows = [["Site", "Country"], ["Wells depot", "United Kingdom"], ["Wells depot", "United Kingdom"], ["Deal yard", "United Kingdom"],
            ["Deal yard", "United Kingdom"], ["March plant", "United Kingdom"], ["March plant", "United Kingdom"]]
    _put(S, tmp_path, "depots.xlsx", {"D": rows})
    r = SITES.find(S._store(), today=TODAY)
    named = {n["name"]: n for n in r["named"]}
    assert named["Wells depot"]["lat"] is not None and named["Wells depot"]["iso"] == "gb"


def test_without_a_country_the_ordinary_word_town_is_still_not_placed(S, tmp_path):
    rows = [["Site", "Owner"], ["Wells depot", "A"], ["Wells depot", "B"], ["Deal yard", "C"], ["Deal yard", "D"], ["March plant", "E"], ["March plant", "F"]]
    _put(S, tmp_path, "depots2.xlsx", {"D": rows})
    r = SITES.find(S._store(), today=TODAY, known_iso=["gb"])
    assert all(n["lat"] is None for n in r["named"])


# ── item 7: an action item said in the first person on a call ───────────────────────────────
from canongraph.calls import digest as DG


def _turns(*pairs):
    return [{"speaker": sp, "text": tx, "ts": f"00:0{i}:00", "start_s": i * 60.0} for i, (sp, tx) in enumerate(pairs)]


@pytest.mark.parametrize("text", ["I'll draft the vendor comparison before the next call.", "I will send the revised plan to the group tomorrow.",
                                  "Let me take that and come back with numbers.", "I can take the follow-up with the landlord.",
                                  "I'll look into the invoice mismatch by Friday.", "I've got that, I will write up the notes."])
def test_a_first_person_commitment_is_an_action_item_owned_by_the_speaker(text):
    dec, acts = DG.call_cues(_turns(("Mara", "Thanks everyone for joining."), ("Joris", text)))
    assert len(acts) == 1 and acts[0]["owner"] == "Joris"


@pytest.mark.parametrize("text", ["I'll say that the quarter was strong.", "I think the margin was fine last year.",
                                  "We grew eight percent in the period.", "Let me be clear, this was not a surprise."])
def test_ordinary_first_person_talk_is_not_an_action_item(text):
    dec, acts = DG.call_cues(_turns(("Joris", text)))
    assert acts == []


def test_a_status_column_of_an_application_list_is_not_a_site_state(S, tmp_path):
    rows = [["Application", "Site", "Country", "Status"], ["Ledger", "Munich", "Germany", "Planned"], ["Payroll", "Lyon", "France", "Retired"],
            ["Planner", "Graz", "Austria", "Closed"]]
    _put(S, tmp_path, "applist.xlsx", {"Apps": rows})
    r = SITES.find(S._store(), today=TODAY)
    assert r["closed"] == [] and _cities(r) == {"Munich", "Lyon", "Graz"}


def test_an_organisation_chart_of_people_is_not_a_comparison(S, tmp_path):
    rows = [["Name", "Position", "Function", "Site"], ["Anna Kofler", "CEO", "Management", "Linz"], ["Bruno Engl", "CFO", "Finance", "Linz"],
            ["Carla Rahm", "COO", "Operations", "Wels"], ["Dario Lenz", "CTO", "IT", "Graz"]]
    _put(S, tmp_path, "Org.xlsx", {"Organisation": rows})
    assert _found(S) == {}
