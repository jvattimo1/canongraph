"""cg191: the larger offline place list (GeoNames cities5000) and the certain-match rule."""
import importlib.util
import os
import sys
import time

import pytest

from canongraph.overview import geo

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def small(tmp_path, monkeypatch):
    """A tiny invented list (invented towns, invented populations), loaded instead of the real one."""
    def use(rows):
        p = tmp_path / "places.tsv"
        p.write_text("# test\n" + "".join("\t".join(map(str, r)) + "\n" for r in rows), encoding="utf-8")
        monkeypatch.setattr(geo, "_PATH", str(p))
        monkeypatch.setattr(geo, "_STATE", {})
    return use


def test_a_town_the_old_list_lacked_is_placed():
    got = geo.locate("Dornbirn", "Austria")
    assert got and abs(got["lat"] - 47.41) < 0.1 and abs(got["lon"] - 9.74) < 0.1


def test_exonyms_in_the_local_and_the_english_form():
    assert geo.locate("Wien", "AT")["place"] == "Vienna"
    assert geo.locate("Munchen", "Germany")["place"] == "Munich"
    assert geo.locate("Cologne", "DE")["lat"] > 50.9 and geo.locate("Koln", "DE")["lat"] > 50.9
    assert geo.locate("Praha", "CZ")["place"] == "Prague"


def test_a_primary_name_does_not_beat_a_larger_places_alternate():
    # cg207: Halle (21,000) is the primary name of one place; Halle (Saale), 238,000, lists "Halle" as an
    # alternate. The old list placed "Halle" at Halle (Saale): moving the dot to the town would look like a
    # fact, so neither is certain
    assert geo.locate("Halle", "DE") is None
    assert geo.locate("Halle (Saale)", "DE") is not None


def test_ten_times_rule_both_ways(small):
    small([("Alder", "Alder", "XA", "Aland", 10.0, 10.0, 600000),      # 12 x the next and over 50,000
           ("Alder", "Alder", "XA", "Aland", 20.0, 20.0, 50000),
           ("Birch", "Birch", "XA", "Aland", 11.0, 11.0, 600000),      # only 9.5 x the next
           ("Birch", "Birch", "XA", "Aland", 21.0, 21.0, 63000),
           ("Cedar", "Cedar", "XA", "Aland", 12.0, 12.0, 40000),       # 20 x the next but under 50,000
           ("Cedar", "Cedar", "XA", "Aland", 22.0, 22.0, 2000)])
    assert geo.locate("Alder", "Aland")["lat"] == 10.0
    assert geo.locate("Birch", "Aland") is None
    assert geo.locate("Cedar", "Aland") is None


def test_a_name_shared_in_one_country_stays_unplaced():
    assert geo.locate("Springfield", "US") is None
    assert geo.locate("Portland", "US") is None          # 652,000 against 66,000: not 10 times
    assert geo.locate("Paris", "US") is None


def test_an_alternate_places_only_when_it_is_one_place_and_no_primary(small):
    small([("Gamma Town", "Gamma Town||Gamma", "XB", "Bland", 1.0, 1.0, 9000),
           ("Delta Town", "Delta Town||Delta", "XB", "Bland", 2.0, 2.0, 9000),
           ("Eta Town", "Eta Town||Delta", "XB", "Bland", 30.0, 30.0, 9000),
           ("Gamma", "Gamma", "XB", "Bland", 5.0, 5.0, 5200),
           ("Zeta", "Zeta", "XB", "Bland", 6.0, 6.0, 9500),
           ("Zeta Town", "Zeta Town||Zeta", "XB", "Bland", 7.0, 7.0, 6000)])
    assert geo.locate("Zeta", "Bland")["lat"] == 6.0         # the primary beats a SMALLER place's alternate
    assert geo.locate("Delta", "Bland") is None              # two places have it as an alternate
    assert geo.locate("Gamma", "Bland") is None              # cg207: Gamma Town (9,000, alternate) is larger
    assert geo.locate("Gamma Town", "Bland")["lat"] == 1.0


def test_a_city_alone_within_known_countries(small):
    small([("Fenn", "Fenn", "XC", "Cland", 1.0, 1.0, 9000),
           ("Fenn", "Fenn", "XD", "Dland", 40.0, 40.0, 9000),
           ("Holt", "Holt", "XC", "Cland", 3.0, 3.0, 9000),
           ("Holt", "Holt", "XC", "Cland", 33.0, 33.0, 9500)])
    assert len(geo.places_named("Fenn")) == 2               # two countries: no single answer
    assert [e for e in geo.places_named("Fenn") if e[0] == "xc"] == [("xc", 1.0, 1.0, "Fenn")]
    assert len(geo.places_named("Holt")) == 2               # ambiguous inside the country: all candidates


def test_the_old_format_still_loads(small):
    small([("Old", "Old|Olde", "XE", "Eland", 1.0, 1.0, 100)])
    assert geo.locate("Olde", "Eland")["place"] == "Old"


def test_the_real_file_loads_fast_and_is_bounded():
    path = geo._PATH
    assert 3_000_000 < os.path.getsize(path) < 6_000_000   # about 5.9 MB
    saved = dict(geo._STATE)
    geo._STATE.clear()
    try:
        t, w = time.process_time(), time.time()
        geo._load()
        # cg225: the load's own processor time (0.3 s here), which a busy Mac does not stretch the way
        # it stretches the clock (1.52 s under a load average of 14 failed the old 1.5 s clock bound);
        # the clock keeps a bound only a real stall can cross
        assert time.process_time() - t < 1.5
        assert time.time() - w < 15
    finally:
        geo._STATE.clear()
        geo._STATE.update(saved)


def _builder():
    spec = importlib.util.spec_from_file_location("build_places", os.path.join(REPO, "scripts", "data", "build_places.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_build_is_deterministic_and_follows_the_rules(tmp_path):
    B = _builder()
    d = tmp_path / "gn"
    d.mkdir()
    (d / "countryInfo.txt").write_text("# c\nXA\tXAL\t1\tXX\tAlandia\n", encoding="utf-8")
    cols = lambda gid, name, asc, alts, pop, iso="XA": "\t".join(  # noqa: E731
        [str(gid), name, asc, alts, "10.00049", "20.0", "P", "PPL", iso, "", "", "", "", "", str(pop), "", "0", "UTC", "2026-01-%02d" % (gid % 28 + 1)])
    (d / "cities5000.txt").write_text("\n".join([
        cols(1, "Köln", "Koln", "Cologne,NYC,Köln,Кёльн,K2,X,Keulen,Colonia", 1000),
        cols(2, "Köln", "Koln", "", 5000),
        cols(3, "Abel", "Abel", "", 100),
    ]) + "\n", encoding="utf-8")
    legacy = tmp_path / "legacy.tsv"
    legacy.write_text("", encoding="utf-8")
    a = B.build(str(d), str(legacy))
    b = B.build(str(d), str(legacy))
    assert a == b
    lines = [ln for ln in a.splitlines() if not ln.startswith("#")]
    assert [ln.split("\t")[0] for ln in lines] == ["Köln", "Köln", "Abel"]      # most people first in a country
    assert lines[0].endswith("\t5000") and lines[1].endswith("\t1000")
    assert "GeoNames" in a.splitlines()[0] and "Attribution 4.0" in a.splitlines()[0] and "2026-01" in a.splitlines()[0]
    row = [ln for ln in lines if "Cologne" in ln][0].split("\t")
    assert row[1] == "Köln||Cologne|Keulen|Colonia"                 # no code (NYC), no Cyrillic, no digit, no short
    assert row[3] == "Alandia" and row[4] == "10.000"


def test_the_build_keeps_the_old_country_name_and_spellings(tmp_path):
    B = _builder()
    d = tmp_path / "gn"
    d.mkdir()
    (d / "countryInfo.txt").write_text("AT\tAUT\t40\tAU\tAustria\n", encoding="utf-8")
    (d / "cities5000.txt").write_text("\t".join(
        ["9", "Vienna", "Vienna", "Wien,A1,Bienna", "48.2", "16.4", "P", "PPLC", "AT", "", "", "", "", "", "1900000", "", "0", "x", "2026-02-02"]) + "\n", encoding="utf-8")
    legacy = tmp_path / "legacy.tsv"
    legacy.write_text("Vienna\tVienna|Wien\tAT\tAustria (old name)\t48.2\t16.36\t2400000\n", encoding="utf-8")
    out = [ln for ln in B.build(str(d), str(legacy)).splitlines() if not ln.startswith("#")][0].split("\t")
    assert out[3] == "Austria (old name)" and "Wien" in out[1]


def test_the_frozen_spec_bundles_the_data_folder():
    spec = open(os.path.join(REPO, "desktop", "cg-sidecar.spec"), encoding="utf-8").read()
    assert 'canongraph/overview/data"), "canongraph/overview/data"' in spec
    assert os.path.isfile(geo._PATH)


def test_what_the_old_list_placed_is_still_placed():
    """300 rows sampled from the list this one replaced: each (city, country) it placed is placed again
    within 0.3 degrees, or is one of the few now ambiguous / absent (counted, bounded)."""
    old = {}
    cname = {}
    path = os.path.join(REPO, "tests", "data_cg191_old_places_sample.tsv")
    for ln in open(path, encoding="utf-8"):
        if ln.startswith("#") or not ln.strip():
            continue
        name, names, iso, c, lat, lon, _p = ln.rstrip("\n").split("\t")
        iso = iso.lower() if iso != "-99" else geo.fold(c)
        cname[iso] = c
        for n in set(names.split("|")) | {name}:
            old.setdefault((geo.fold(n), iso), []).append((float(lat), float(lon)))
    kept = moved = lost = 0
    for (f, iso), ents in old.items():
        if len(ents) != 1 or not geo.country_code(cname[iso]):
            continue
        got = geo.locate(f, cname[iso])
        if got and abs(got["lat"] - ents[0][0]) <= 0.3 and abs(got["lon"] - ents[0][1]) <= 0.3:
            kept += 1
        elif got:
            moved += 1
        else:
            lost += 1
    assert kept >= 0.75 * (kept + moved + lost) and moved <= 0.03 * (kept + moved + lost), (kept, moved, lost)


def test_an_alternate_shared_by_a_big_city_and_a_village_is_the_city():
    # "Kwangju" is an alternate of two Gwangjus (1.4 million and 82,000 people): the 10 times rule applies
    # ("New York" is such an alternate too, of New York City and of a village called York, but the earlier
    # Natural Earth list's own "New York" row is in the file now)
    got = geo.locate("New York", "US")
    assert got and got["place"] == "New York" and 40 < got["lat"] < 41
    assert geo.locate("Kwangju", "KR")["place"] == "Gwangju"


def test_a_two_letter_alternate_is_not_a_name():
    assert geo.locate("Hr", "SE") is None and geo.locate("It", "TR") is None


def test_the_build_adds_the_earlier_rows_the_new_list_does_not_hold(tmp_path):
    """The union: a small place, a spelling GeoNames lacks and a country GeoNames does not list stay."""
    B = _builder()
    d = tmp_path / "gn"
    d.mkdir()
    (d / "countryInfo.txt").write_text("AT\tAUT\t40\tAU\tAustria\n", encoding="utf-8")
    (d / "cities5000.txt").write_text("\t".join(
        ["9", "Vienna", "Vienna", "Wien", "48.2", "16.4", "P", "PPLC", "AT", "", "", "", "", "", "1900000", "", "0", "x", "2026-02-02"]) + "\n", encoding="utf-8")
    old = tmp_path / "ne.tsv"
    old.write_text("\n".join([
        "Vienna\tVienna|Wien\tAT\tAustria\t48.2\t16.36\t2400000",          # held: not repeated
        "Hamlet\tHamlet\tAT\tAustria\t47.0\t12.0\t900",                   # under 5,000 people
        "Wien Mitte\tWien Mitte|Vienna\tAT\tAustria\t48.2\t16.4\t100",    # a spelling GeoNames lacks
        "Berbera\tBerbera\t-99\tSomaliland\t10.4\t45.0\t70000",           # a country GeoNames does not list
    ]) + "\n", encoding="utf-8")
    rows = [ln.split("\t") for ln in B.build(str(d), str(old)).splitlines() if not ln.startswith("#")]
    assert sorted(r[0] for r in rows) == ["Berbera", "Hamlet", "Vienna", "Wien Mitte"]
    assert [r for r in rows if r[0] == "Berbera"][0][2:4] == ["-99", "Somaliland"]
    assert B.build(str(d), str(old)) == B.build(str(d), str(old))


def test_the_old_places_of_small_towns_and_unlisted_countries_are_in_the_real_file():
    assert geo.locate("Berbera", "Somaliland") is not None
    assert geo.locate("Hargeysa", "Somaliland") is not None


def test_one_file_of_place_names_and_the_build_takes_the_old_list_from_the_command_line(tmp_path):
    """cg207: the earlier list is not kept as a second file of place names; the script reads it from a
    path given on the command line (the header says how to write it from git history)."""
    assert not os.path.exists(os.path.join(REPO, "scripts", "data", "natural_earth_places.tsv"))
    tracked = os.popen(f"git -C {REPO} ls-files '*.tsv'").read().split()
    assert [t for t in tracked if "places" in t and not t.startswith("tests/")] == ["canongraph/overview/data/places.tsv"]
    B = _builder()
    assert "git show fd65bb61:canongraph/overview/data/places.tsv" in (B.__doc__ or "")
    with pytest.raises(SystemExit):
        B.main([str(tmp_path), "--out", str(tmp_path / "x.tsv")])          # no --old: refused
    with pytest.raises(SystemExit):
        B.main([str(tmp_path), "--old", str(tmp_path / "missing.tsv"), "--out", str(tmp_path / "x.tsv")])


# ── cg207: a one-word town with no country beside it ──

from tests.test_cg167_overview import S  # noqa: E402,F401

ORDINARY = [("Deal", "gb"), ("March", "gb"), ("Wells", "gb"), ("Boom", "be"), ("Page", "us"), ("Orange", "fr"),
            ("Orange", "au"), ("Bar", "me"), ("Hall", "de"), ("Male", "br"), ("Lincoln", "ar"), ("Sale", "au")]


@pytest.mark.parametrize("word,iso", ORDINARY)
def test_a_small_town_named_like_an_ordinary_word_is_not_a_dot_from_a_site_name(word, iso):
    from canongraph.overview import sites as ST
    assert ST.place_by_name(f"{word} Works", [{iso}]) is None
    assert ST.place_by_name(word, [{iso}]) is None


def test_a_small_namesake_in_the_tables_own_country_blocks_instead_of_moving_the_dot():
    from canongraph.overview import sites as ST
    # Deal (England, 31,000) is in the table's own country: no dot, and not a fall-through to another one
    assert ST.place_by_name("Deal Plant", [{"gb"}, {"gb", "us"}]) is None


def test_a_large_city_or_a_two_word_town_alone_is_still_placed():
    from canongraph.overview import sites as ST
    assert ST.place_by_name("Graz Works", [{"at"}])[3] == "Graz"
    assert ST.place_by_name("Reading Depot", [{"gb"}])[3] == "Reading"         # 318,000
    assert ST.place_by_name("Bad Vilbel Works", [{"de"}])[3] == "Bad Vilbel"     # two words, 36,000


def test_a_city_column_alone_places_no_small_ordinary_word(S, tmp_path):
    from tests.test_cg186_overview_sites import _find, _put
    _put(S, tmp_path, "c.xlsx", {"C": [["App", "Country"], ["A", "United Kingdom"], ["B", "United Kingdom"]]})
    _put(S, tmp_path, "d.xlsx", {"D": [["App", "City"], ["A", "Deal"], ["B", "Glasgow"], ["C", "March"]]})
    r = _find(S)
    assert [(s["city"], s["iso"]) for s in r["sites"]] == [("Glasgow", "gb")]
    assert sorted(u["value"] for u in r["unplaced"]) == ["Deal", "March"]


def test_what_the_old_list_placed_is_never_moved_to_a_smaller_town():
    """cg207: of the old sample, no (city, country) is now placed at a SMALLER place than before."""
    path = os.path.join(REPO, "tests", "data_cg191_old_places_sample.tsv")
    (prim, alt), _c = geo._load()
    for ln in open(path, encoding="utf-8"):
        if ln.startswith("#") or not ln.strip():
            continue
        name, names, iso, c, lat, lon, pop = ln.rstrip("\n").split("\t")
        got = geo.locate(name, c)
        if not got or (abs(got["lat"] - float(lat)) <= 0.3 and abs(got["lon"] - float(lon)) <= 0.3):
            continue
        k = (geo.fold(name), got["iso"])
        newpop = max(e[3] for e in geo._ents(prim.get(k)) + geo._ents(alt.get(k))
                     if abs(e[0] - got["lat"]) < 0.01 and abs(e[1] - got["lon"]) < 0.01)
        assert newpop >= float(pop or 0), name
