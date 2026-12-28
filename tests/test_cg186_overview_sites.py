"""cg186 — the Overview's Locations read from the project's tables (no model). Invented workbooks."""
import io
import json
import os

import pytest

from canongraph.overview import build as BD, geo, page as PG, sites as ST
from tests.test_cg167_overview import S, Fake, _on  # noqa: F401


def _xlsx(sheets):
    from openpyxl import Workbook
    wb = Workbook()
    first = True
    for title, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        first = False
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _put(S, tmp_path, name, sheets):
    p = tmp_path / name
    p.write_bytes(_xlsx(sheets))
    S.ingest_file(str(p))
    return p


APPS = [["Application", "Site", "Country", "Owner"],
        ["Ledger", "Munich", "Germany", "Finance"],
        ["Ledger", "Munich", "Germany", "Finance"],
        ["Payroll", "Lyon", "France", "HR"],
        ["Planner", "Graz", "Austria", "Ops"],
        ["Planner", "Graz", "Austria", "Ops"],
        ["Planner", "Graz", "Austria", "Ops"]]


def _find(S, **kw):
    return ST.find(S._store(), **kw)


def test_site_and_country_columns_give_sites_with_coordinates_rows_and_cells(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    r = _find(S)
    by = {s["city"]: s for s in r["sites"]}
    assert set(by) == {"Munich", "Lyon", "Graz"}
    g = by["Graz"]
    assert g["rows"] == 3 and g["tables"] == 1 and g["country"] == "Austria"
    assert g["lat"] == pytest.approx(47.07, abs=0.2)
    c = g["sources"][0]
    assert c["document"] == "apps.xlsx" and c["sheet"] == "Apps" and c["cell"] == "B5" and c["value"] == "Graz"
    assert r["columns"] == 2 and r["countries"] == [] or all(x["iso"] for x in r["countries"])


def test_a_city_only_column_places_one_place_and_leaves_two(S, tmp_path):
    rows = [["Plant", "Owner"], ["Graz", "A"], ["Graz", "B"], ["Lyon", "C"], ["Springfield", "D"]]
    _put(S, tmp_path, "plants.xlsx", {"P": rows})
    assert len(geo.places_named("Springfield")) > 1 and len(geo.places_named("Graz")) == 1
    r = _find(S)
    assert {s["city"] for s in r["sites"]} == {"Graz", "Lyon"}
    assert [u["value"] for u in r["unplaced"]] == ["Springfield"]
    # the project already has the USA from another row: a name that is one place THERE is placed
    only_us = [p for p in geo.places_named("Springfield") if p[0] == "us"]
    if len(only_us) == 1:
        r2 = _find(S, known_iso=["us"])
        assert "Springfield" in {s["city"] for s in r2["sites"]}


def test_city_country_split_values(S, tmp_path):
    rows = [["Location", "Owner"], ["Munich, Germany", "A"], ["Lyon (FR)", "B"], ["AT - Graz", "C"], ["Munich, Germany", "D"]]
    _put(S, tmp_path, "v.xlsx", {"V": rows})
    r = _find(S)
    by = {s["city"]: s["rows"] for s in r["sites"]}
    assert by == {"Munich": 2, "Lyon": 1, "Graz": 1}


def test_a_country_column_gives_countries(S, tmp_path):
    rows = [["Country", "Staff"], ["Germany", 4], ["Germany", 5], ["Sweden", 2]]
    _put(S, tmp_path, "c.xlsx", {"C": rows})
    r = _find(S)
    assert r["sites"] == []
    assert {(c["country"], c["rows"]) for c in r["countries"]} == {("Germany", 2), ("Sweden", 1)}


def test_a_location_column_of_hosting_values_does_not_qualify(S, tmp_path):
    rows = [["Application", "Location"], ["A", "cloud"], ["B", "on-premises"], ["C", "rack 4"], ["D", "cloud"]]
    _put(S, tmp_path, "h.xlsx", {"H": rows})
    r = _find(S)
    assert r["columns"] == 0 and r["sites"] == [] and r["countries"] == [] and r["unplaced"] == []
    assert r["stats"]["header_columns"] == 1


def test_unplaced_values_are_counted_with_one_citation(S, tmp_path):
    rows = [["Site", "Owner"], ["Graz", "A"], ["Lyon", "B"], ["Munich", "C"], ["Zzyzx Works", "D"], ["Zzyzx Works", "E"]]
    _put(S, tmp_path, "u.xlsx", {"U": rows})
    r = _find(S)
    assert [(u["value"], u["rows"]) for u in r["unplaced"]] == [("Zzyzx Works", 2)]
    assert r["unplaced"][0]["source"]["cell"] == "A5"


def test_deterministic(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    assert json.dumps(_find(S), sort_keys=True) == json.dumps(_find(S), sort_keys=True)


def test_one_grouped_query_per_column(S, tmp_path, monkeypatch):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    from canongraph.tabular import sql as TQ
    seen = []
    real = TQ._connect_ro

    def spy(path):
        c = real(path)
        c.set_trace_callback(lambda q: seen.append(q))
        return c
    monkeypatch.setattr(TQ, "_connect_ro", spy)
    r = _find(S)
    grouped = [q for q in seen if "GROUP BY" in q]
    # two qualifying columns (Site, Country) -> one query each, plus the one pair query of the table
    assert len(grouped) == r["columns"] + 1
    assert not any(q.strip().upper().startswith("SELECT *") for q in seen)


def _t_sites_row(city, country, **kw):
    return {"fid": "r1", "doc_id": "d1", "document": "Memo.md", "where": "p.2", "quote": f"in {city}",
            "fields": {"city": city, "country": country, "kind": "plant", "what": "Pumps", **kw}}


def test_a_table_site_and_a_passage_site_for_the_same_city_are_one_site(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    found = _find(S)
    sites = PG.locations([_t_sites_row("Graz", "Austria", headcount="120")], found)
    graz = [s for s in sites if s["name"] == "Graz"]
    assert len(graz) == 1
    assert graz[0]["kind"] == "plant" and graz[0]["what"] == "Pumps" and graz[0]["rows"] == 3
    assert graz[0]["sources"][0]["where"] == "Apps · B5"
    other = [s for s in sites if s["name"] == "Lyon"][0]
    assert other["kind"] == "other" and other["what"] == "Named in 1 row of apps.xlsx · Apps"


def test_the_tile_count_equals_the_tab(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    found = _find(S)
    rows = [_t_sites_row("Graz", "Austria"), _t_sites_row("Vienna", "Austria")]
    tiles = PG.tiles({}, {"t_sites": rows}, True, found)
    tile = next(t for t in tiles if t["key"] == "sites")
    sites = PG.locations(rows, found)
    assert tile["value"] == str(len(sites)) == "4" and tile["goto"] == "locations"
    assert "3 countries" in tile["detail"]
    off = PG.tiles({}, {}, False, found)
    assert [t["key"] for t in off] == ["sites"] and off[0]["value"] == "3"


def test_served_with_reading_off_and_never_computed_on_a_read(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    S.ingest_document("Larch plan.md", "# Larch plan\n\n" + "A long project plan. " * 80,
                      source="Larch plan.md")
    base = BD.collect(S, None, max_calls=0)          # Reading is off: no call
    assert base["on"] is False
    assert {s["name"] for s in base["sec"]["locations"]} == {"Munich", "Lyon", "Graz"}
    out = BD.present(S, base)
    assert out["header"]["reading"] == "off"
    assert {s["name"] for s in out["locations"]} == {"Munich", "Lyon", "Graz"}
    assert [t["key"] for t in out["tiles"]] == ["sites"]
    assert out["location_more"]["columns"] == 2


def _left(root, word):
    hits = []
    for d, _ds, fs in os.walk(root):
        for f in fs:
            with open(os.path.join(d, f), "rb") as fh:
                if word.encode() in fh.read():
                    hits.append(f)
    return hits


def test_nothing_of_a_redacted_document_remains(S, tmp_path):
    word = "Quillfeather"
    rows = [["Site", "Owner"], ["Graz", "A"], ["Lyon", "B"], ["Munich", "C"], [word + " Works", "D"]]
    _put(S, tmp_path, "secret-sites.xlsx", {"U": rows})
    S.ingest_document("Larch plan.md", "# Larch plan\n\n" + "A long project plan. " * 80,
                      source="Larch plan.md")
    from canongraph.overview import view as V
    base = V.build_now(S, None, max_calls=0)
    assert any(u["value"].startswith(word) for u in base["site_tables"]["unplaced"])
    s = S._store()
    dd = os.path.dirname(os.path.abspath(s.db_path))
    did = next(r["doc_id"] for r in s.query("SELECT doc_id FROM document") if "secret" in r["doc_id"])
    assert any(f == "overview.json" for f in _left(os.path.join(dd, "derived"), word))
    S.redact(did)
    assert _left(os.path.join(dd, "derived"), word) == []
    base2 = V.build_now(S, None, max_calls=0)
    assert base2["site_tables"]["sites"] == [] and word not in json.dumps(base2)
    assert word not in json.dumps(V.read(S))


# ── cg186b: the company's own site names, placed by the city in the name, other parties left out ──

NAMES = [["Application", "Site", "Owner"],
         ["Ledger", "Larch North Works", "Finance"], ["Payroll", "Larch North Works", "HR"],
         ["Planner", "Alder Yard", "Ops"], ["Planner", "Alder Yard", "Ops"], ["Ledger", "Alder Yard", "Ops"],
         ["Quoting", "Sorrel Depot", "Sales"], ["Quoting", "Sorrel Depot", "Sales"]]


def test_a_site_column_of_company_site_names_gives_named_sites(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": NAMES})
    r = _find(S)
    by = {n["name"]: n for n in r["named"]}
    assert set(by) == {"Larch North Works", "Alder Yard", "Sorrel Depot"}
    assert by["Alder Yard"]["rows"] == 3 and by["Alder Yard"]["tables"] == 1
    c = by["Alder Yard"]["sources"][0]
    assert c["document"] == "apps.xlsx" and c["sheet"] == "Apps" and c["cell"] == "B4" and c["column"] == "Site"
    assert all(n["lat"] is None and n["placed_by"] is None for n in r["named"])
    assert r["sites"] == []


def test_a_name_with_a_city_in_it_is_placed_when_the_country_is_known(S, tmp_path):
    rows = [["Application", "Site", "Country"]] + [["A", "Graz Plant", "Austria"]] * 2 + [["B", "Lyon Yard", "Austria"]] * 2 + [["C", "Alder Yard", "Austria"]] * 2
    _put(S, tmp_path, "k.xlsx", {"K": rows})
    by = {n["name"]: n for n in _find(S)["named"]}
    assert by["Graz Plant"]["placed_by"] == "name" and by["Graz Plant"]["country"] == "Austria"
    assert by["Graz Plant"]["lat"] == pytest.approx(47.07, abs=0.2)
    assert by["Lyon Yard"]["lat"] is None            # Lyon is in France, the table says Austria


def test_a_name_is_not_placed_without_a_known_country_or_with_two_places():
    ents = geo.places_named("springfield")
    assert len(ents) > 1
    assert ST.place_by_name("Graz Plant", [set(), set()]) is None                  # no country known
    assert ST.place_by_name("Graz Plant", [set(), {"at"}])[3] == "Graz"
    assert ST.place_by_name("Springfield Works", [{"us"}]) is None                 # two places of that name
    assert ST.place_by_name("Graz Lyon Works", [{"at", "fr"}]) is None             # two candidates
    assert ST.place_by_name("Central Works", [{"at", "us", "fr"}]) is None


def test_an_ordinary_site_word_is_never_taken_as_a_city(monkeypatch):
    assert ST.place_by_name("Graz Works", [{"at"}]) is not None
    monkeypatch.setattr(ST, "SITE_WORDS", ST.SITE_WORDS | {"graz"})
    assert ST.place_by_name("Graz Works", [{"at"}]) is None
    assert "plant" in ST.SITE_WORDS and "cloud" in ST.GENERIC


def test_codes_urls_and_hosting_words_do_not_make_a_site_column(S, tmp_path):
    _put(S, tmp_path, "r.xlsx", {"R": [["App", "Location"]] + [["A", f"R-{i % 4}"] for i in range(8)]})
    _put(S, tmp_path, "u.xlsx", {"U": [["App", "Site"]] + [["A", f"https://x{i % 3}.example.com/p"] for i in range(9)]})
    _put(S, tmp_path, "h.xlsx", {"H": [["App", "Location"]] + [["A", v] for v in ("cloud", "SaaS", "on-premises", "Hybrid") * 2]})
    _put(S, tmp_path, "n.xlsx", {"N": [["App", "Site"]] + [["A", str(1000 + i % 4)] for i in range(8)]})
    r = _find(S)
    assert r["named"] == [] and r["sites"] == [] and r["stats"]["named_columns"] == 0


def test_a_named_column_must_repeat_or_be_in_two_tables(S, tmp_path):
    once = [["App", "Site"], ["A", "Larch North Works"], ["B", "Alder Yard"], ["C", "Sorrel Depot"]]
    _put(S, tmp_path, "one.xlsx", {"O": once})
    assert _find(S)["named"] == []                      # 3 values but one row each
    _put(S, tmp_path, "two.xlsx", {"T": [["Server", "Plant"], ["x", "Alder Yard"], ["y", "Alder Yard"], ["z", "Birch Mill"]]})
    r = _find(S)
    by = {n["name"]: n for n in r["named"]}
    assert (by["Alder Yard"]["tables"], by["Alder Yard"]["rows"]) == (2, 3)


def test_a_single_value_country_column_counts(S, tmp_path):
    _put(S, tmp_path, "s.xlsx", {"S": [["App", "Country"], ["A", "Sweden"], ["B", "Sweden"]]})
    r = _find(S)
    assert [(c["country"], c["rows"]) for c in r["countries"]] == [("Sweden", 2)]
    assert r["stats"]["single_value_columns"] == 1


def test_a_customer_lists_country_column_is_left_out_and_counted(S, tmp_path):
    _put(S, tmp_path, "c.xlsx", {"Customers": [["Name", "Country"], ["Acme", "Germany"], ["Beta", "France"]]})
    _put(S, tmp_path, "d.xlsx", {"Accounts": [["Customer", "Country"], ["Acme", "Germany"], ["Beta", "Sweden"]]})
    _put(S, tmp_path, "a.xlsx", {"Apps": [["App", "Country"], ["A", "Austria"], ["B", "Austria"]]})
    r = _find(S)
    assert [c["country"] for c in r["countries"]] == ["Austria"]
    assert r["left_out"]["other_parties"] == 2


def _cols(r):
    return [(e["sheet"], e["column"]) for e in r["left_out"]["excluded"]]


def test_sites_exclude_removes_survives_a_rebuild_undoes_and_goes_with_its_document(S, tmp_path):
    from canongraph.overview import personal as PS
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    S.ingest_document("Larch plan.md", "# Larch plan\n\n" + "A long project plan. " * 80, source="Larch plan.md")
    s = S._store()
    did = next(r["doc_id"] for r in s.query("SELECT doc_id FROM document") if "apps" in r["doc_id"])
    base = BD.collect(S, None, max_calls=0)
    assert len(base["sec"]["locations"]) == 3
    PS.sites_exclude(S, did, "Apps", "Site", True)
    assert PS.sites_excluded(s) == [(did, "Apps", "Site")]
    base = BD.collect(S, None, max_calls=0)                    # a rebuild
    assert base["sec"]["locations"] == []
    assert [c["country"] for c in base["site_tables"]["countries"]] == ["Austria", "France", "Germany"] or \
        len(base["site_tables"]["countries"]) == 3
    assert _cols(base["site_tables"]) == [("Apps", "Site")]
    assert base["sec"]["location_more"]["left_out"]["excluded"][0]["column"] == "Site"
    PS.sites_exclude(S, did, "Apps", "Site", False)
    assert PS.sites_excluded(s) == []
    assert len(BD.collect(S, None, max_calls=0)["sec"]["locations"]) == 3
    PS.sites_exclude(S, did, "Apps", "Site", True)
    S.redact(did)
    assert PS.sites_excluded(s) == []


def test_the_tile_total_equals_the_tab_with_named_sites(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    _put(S, tmp_path, "names.xlsx", {"N": NAMES})
    found = _find(S)
    sites = PG.locations([], found)
    tile = next(t for t in PG.tiles({}, {}, False, found) if t["key"] == "sites")
    assert len(found["named"]) == 3 and len(sites) == 6
    # the three names are in ONE table: listed, marked, and not counted on the tile
    assert [s2["support"] for s2 in sites if s2.get("named")] == ["one", "one", "one"]
    assert tile["value"] == "3" and "3 more named in one table" in tile["detail"]
    named = [s for s in sites if s.get("named")]
    assert named[0]["what"].startswith("Named in ") and named[0]["sources"]
    assert named[0]["exclude"][0]["column"] == "Site"


def test_named_sites_are_deterministic_and_use_one_query_per_column(S, tmp_path, monkeypatch):
    _put(S, tmp_path, "names.xlsx", {"N": NAMES})
    assert json.dumps(_find(S), sort_keys=True) == json.dumps(_find(S), sort_keys=True)
    from canongraph.tabular import sql as TQ
    seen = []
    real = TQ._connect_ro

    def spy(path):
        c = real(path)
        c.set_trace_callback(lambda q: seen.append(q))
        return c
    monkeypatch.setattr(TQ, "_connect_ro", spy)
    from canongraph.tabular import service as TS
    TS.close_idle(S._store())                 # a connection kept from the calls above would not be watched
    r = _find(S)
    assert len([q for q in seen if "GROUP BY" in q]) == r["stats"]["header_columns"] == 1


def test_the_exclude_route_writes_and_the_next_build_leaves_the_column_out(S, tmp_path):
    from starlette.testclient import TestClient
    from canongraph.overview import personal as PS, view as V
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    S.ingest_document("Larch plan.md", "# Larch plan\n\n" + "A long project plan. " * 80, source="Larch plan.md")
    did = next(r["doc_id"] for r in S._store().query("SELECT doc_id FROM document") if "apps" in r["doc_id"])
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/overview/sites/exclude", json={"doc_id": did, "sheet": "Apps", "column": "Site"})
    assert r.status_code == 200 and r.json()["excluded"] is True
    V.join(S)
    assert PS.sites_excluded(S._store()) == [(did, "Apps", "Site")]
    assert c.post("/v1/overview/sites/exclude", json={"doc_id": "", "column": "Site"}).status_code == 400
    assert c.post("/v1/overview/sites/exclude", json={"doc_id": did, "sheet": "Apps", "column": "Site",
                                                      "excluded": False}).status_code == 200
    assert PS.sites_excluded(S._store()) == []
    V.join(S)                                            # cg228: the build the last POST started ends inside this test


def test_a_name_several_tables_use_is_counted_and_comes_first(S, tmp_path):
    """cg186c: a name in one table may be any category of that column; a name two tables use is a
    site. Only those count on the tile, and they lead the list."""
    _put(S, tmp_path, "apps.xlsx", {"Apps": NAMES})
    _put(S, tmp_path, "assets.xlsx", {"Assets": [["Asset", "Location", "Tag"],
                                                 ["Press 1", "Alder Yard", "A-1"], ["Press 2", "Alder Yard", "A-2"],
                                                 ["Lathe", "Sorrel Depot", "A-3"], ["Lathe 2", "Sorrel Depot", "A-4"],
                                                 ["Crane", "Birch Quay", "A-5"], ["Crane 2", "Birch Quay", "A-6"]]})
    found = _find(S)
    assert [n["name"] for n in found["named"]][:2] == ["Alder Yard", "Sorrel Depot"]      # two tables each
    assert [n["tables"] for n in found["named"]] == [2, 2, 1, 1]
    sites = PG.locations([], found)
    support = {s2["name"]: s2["support"] for s2 in sites if s2.get("named")}
    assert support == {"Alder Yard": "several", "Sorrel Depot": "several",
                       "Larch North Works": "one", "Birch Quay": "one"}
    tile = next(t for t in PG.tiles({}, {}, False, found) if t["key"] == "sites")
    assert tile["value"] == "2" and "2 more named in one table" in tile["detail"]
