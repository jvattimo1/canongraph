"""cg192 — independent review of cg186 (the Overview's locations read from the tables). Invented data."""
from canongraph.overview import page as PG, sites as ST
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg186_overview_sites import APPS, NAMES, _find, _put


def _did(S, part):
    return next(r["doc_id"] for r in S._store().query("SELECT doc_id FROM document") if part in r["doc_id"])


# ── check 4: "not ours" stores only a location column of one of the project's own tables ──

def test_the_exclude_route_refuses_what_is_not_a_location_column_of_a_current_table(S, tmp_path):
    from starlette.testclient import TestClient
    from canongraph.overview import personal as PS, view as V
    _put(S, tmp_path, "apps.xlsx", {"Apps": APPS})
    did = _did(S, "apps")
    c = TestClient(S.build_rest_app())
    bad = [{"doc_id": "made-up", "sheet": "Apps", "column": "Site"},              # no such document
           {"doc_id": did, "sheet": "Elsewhere", "column": "Site"},              # no such sheet
           {"doc_id": did, "sheet": "Apps", "column": "Owner"},                  # not a location column
           {"doc_id": did, "sheet": "Apps", "column": "any free text at all"},
           {"doc_id": 12, "sheet": "Apps", "column": "Site"},                    # not text
           {"doc_id": did, "sheet": "Apps", "column": ["Site"]},
           {"doc_id": did, "sheet": "Apps", "column": "Site", "excluded": "no"}]
    for body in bad:
        assert c.post("/v1/overview/sites/exclude", json=body).status_code == 400, body
    V.join(S)
    assert PS.sites_excluded(S._store()) == []
    assert c.post("/v1/overview/sites/exclude", json={"doc_id": did, "sheet": "Apps", "column": "Site"}).status_code == 200
    V.join(S)
    assert PS.sites_excluded(S._store()) == [(did, "Apps", "Site")]
    assert c.post("/v1/overview/sites/exclude", json={"doc_id": did, "sheet": "Apps", "column": "Site",
                                                      "excluded": False}).status_code == 200
    V.join(S)
    assert PS.sites_excluded(S._store()) == []


def test_a_column_of_a_paged_table_can_be_left_out_as_the_page_cites_it():
    t = {"sheet": None, "page": 3}
    assert ST.sheet_label(t) == "page 3" == PG._excl({"sheet": "page 3", "column": "Site"})["sheet"]
    assert ST.sheet_label({"sheet": "Apps", "page": None}) == "Apps"


# ── check 1 / 2: a two-letter code is a country only in a country column ──

def test_a_code_outside_a_country_column_is_not_a_country(S, tmp_path):
    _put(S, tmp_path, "people.xlsx", {"People": [["Person", "Office"]] + [["A", v] for v in ("IT", "HR", "FI") * 2]})
    _put(S, tmp_path, "stores.xlsx", {"Stores": [["Store", "Location"]] + [["A", v] for v in (
        "Atlanta, GA", "Munich, Germany", "Lyon, France", "Graz, Austria", "Atlanta, GA")]})
    r = _find(S)
    assert {c["country"] for c in r["countries"]} == set()          # not Italy, Croatia, Finland, Gabon
    assert {s["city"] for s in r["sites"]} == {"Munich", "Lyon", "Graz"}
    assert [u["value"] for u in r["unplaced"]] == ["Atlanta, GA"]


def test_codes_still_count_in_a_country_column_and_beside_their_city(S, tmp_path):
    _put(S, tmp_path, "c.xlsx", {"C": [["App", "Country", "Location"], ["A", "DE", "Munich (DE)"],
                                       ["B", "SE", "AT - Graz"], ["C", "SE", "Lyon (FR)"]]})
    r = _find(S)
    assert {s["city"] for s in r["sites"]} == {"Munich", "Graz", "Lyon"}
    _put(S, tmp_path, "d.xlsx", {"D": [["App", "Country"], ["A", "SE"], ["B", "NO"]]})
    assert {c["country"] for c in _find(S)["countries"]} == {"Sweden", "Norway"}


def test_a_state_column_is_not_a_country_or_a_site(S, tmp_path):
    """A US state is not in the city list: "Georgia" became the country, "Jordan" (a surname too)
    another, and "New York" a site, from a column that names states."""
    _put(S, tmp_path, "s.xlsx", {"S": [["Store", "State"]] + [["A", v] for v in (
        "Georgia", "New York", "Jordan", "Georgia", "New York", "Texas")]})
    r = _find(S)
    assert r["countries"] == [] and r["sites"] == [] and r["named"] == [] and r["columns"] == 0
    assert ST.role_of("State") is None and ST.role_of("Site") == "other"


# ── check 2: the city inside a site's name ──

def test_a_place_of_two_or_three_words_is_read_whole_before_its_last_word():
    """"new" and "san" are ordinary site words, so the run "New York" was skipped and "York" alone
    placed "New York Plant" at York, Pennsylvania (or York, England)."""
    assert ST.place_by_name("New York Plant", [{"us"}])[3] == "New York"
    assert ST.place_by_name("New York Plant", [{"gb"}]) is None
    assert ST.place_by_name("New Orleans Depot", [{"fr", "us"}])[3] == "New Orleans"
    assert ST.place_by_name("New Orleans Depot", [{"fr"}]) is None
    assert ST.place_by_name("Salt Lake City Hub", [{"us"}])[3] == "Salt Lake City"
    assert ST.place_by_name("San Diego Works", [{"us"}])[3] == "San Diego"
    assert ST.place_by_name("North Works", [{"us", "gb"}]) is None
    assert ST.place_by_name("Graz Works", [{"at"}])[3] == "Graz"


def test_a_city_alone_is_not_placed_in_a_country_the_project_does_not_have(S, tmp_path):
    """"Reading" is one place in the gazetteer (England); in a project whose tables name only the
    United States it is a US town, or a word: it was put on the map in England."""
    _put(S, tmp_path, "c.xlsx", {"C": [["App", "Country"], ["A", "United States"], ["B", "United States"]]})
    _put(S, tmp_path, "d.xlsx", {"D": [["App", "City"], ["A", "Reading"], ["B", "Boston"], ["C", "Reading"]]})
    r = _find(S)
    assert [(s["city"], s["iso"]) for s in r["sites"]] == [("Boston", "us")]
    assert [u["value"] for u in r["unplaced"]] == ["Reading"]
    # cg191: the list now has several US towns called Reading (and the English one): with the United States
    # among the project's countries it is not one place, so it stays unplaced even when England is known too
    assert "Reading" not in {s["city"] for s in _find(S, known_iso=["gb", "us"])["sites"]}


# ── check 3: other parties ──

def test_a_banks_or_an_employees_home_country_is_not_the_companys_presence(S, tmp_path):
    _put(S, tmp_path, "b.xlsx", {"Facilities": [["Bank", "Country", "Amount"], ["Larch Bank", "Switzerland", 5],
                                                ["Alder Bank", "Luxembourg", 7]]})
    _put(S, tmp_path, "e.xlsx", {"Staff": [["Employee", "Home country"], ["A", "India"], ["B", "Brazil"]]})
    _put(S, tmp_path, "l.xlsx", {"Lenders": [["Name", "Country"], ["L1", "Japan"], ["L2", "Japan"]]})
    _put(S, tmp_path, "a.xlsx", {"Apps": [["Application", "Vendor", "Country"], ["A", "V1", "Austria"],
                                          ["B", "V2", "Austria"]]})
    r = _find(S)
    assert [c["country"] for c in r["countries"]] == ["Austria"]       # the application list stays
    assert r["left_out"]["other_parties"] == 2
    assert ST.role_of("Country of birth") is None and ST.role_of("Nationality") is None


# ── check 6: two copies of one workbook are one table, not two ──

def test_two_copies_of_one_workbook_do_not_make_a_one_table_name_several(S, tmp_path):
    p = _put(S, tmp_path, "apps.xlsx", {"Apps": NAMES})
    (tmp_path / "apps copy.xlsx").write_bytes(p.read_bytes())
    S.ingest_file(str(tmp_path / "apps copy.xlsx"))
    r = _find(S)
    assert {n["name"]: n["tables"] for n in r["named"]} == {"Alder Yard": 1, "Sorrel Depot": 1, "Larch North Works": 1}
    tile = next(t for t in PG.tiles({}, {}, False, r) if t["key"] == "sites")
    assert tile["value"] == "0"
    # a second, different table naming the same site still makes it a several-table name
    _put(S, tmp_path, "assets.xlsx", {"Assets": [["Asset", "Location"], ["P1", "Alder Yard"], ["P2", "Alder Yard"],
                                                 ["P3", "Birch Quay"], ["P4", "Birch Quay"], ["P5", "Elm Dock"], ["P6", "Elm Dock"]]})
    assert {n["name"]: n["tables"] for n in _find(S)["named"]}["Alder Yard"] == 2


# ── check 1: web sites are not sites ──

def test_web_sites_without_a_scheme_are_not_site_names(S, tmp_path):
    hosts = ["larch.co.uk", "alder.ch", "sorrel.eu", "birch.biz/shop", "www.elm.at"]
    _put(S, tmp_path, "w1.xlsx", {"W": [["App", "Site"]] + [["A", h] for h in hosts * 2]})
    _put(S, tmp_path, "w2.xlsx", {"W": [["Brand", "Web site"]] + [["B", h] for h in hosts]})
    r = _find(S)
    assert r["named"] == [] and r["sites"] == []
    assert ST.role_of("Web site") is None and ST.role_of("Site URL") is None
    assert ST._siteish("St. Gallen Works") and ST._siteish("Larch North Works")
