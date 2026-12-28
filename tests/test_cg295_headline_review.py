"""cg295 - review of cg294 item 3 (the headline's year). Invented data (Hawthorn Enrollment Systems LLC).

One tile quoted from a document ("746,095", period "2024") stood beside one taken from the statement ("-159833",
"FY2024"): one year, two formats and two period labels. A group figure in the statement could be the headline, and
a year counted as complete by its EBIT showed EBITDA "not stated"."""
from canongraph.overview import page as PG
from tests.test_cg294_headline_year import _cell, _pnl, _tiles


def _q(fid, value, period):
    return {"fid": fid, "id": fid, "label": "Revenue", "kind": "number", "value": value, "unit": "USD", "period": period,
            "quote": f"revenue of {value} in {period}", "doc_id": "d2", "document": "HES Memo.pdf"}


def test_both_tiles_share_one_period_label_and_one_number_format():
    pn = _pnl({2023: (612000, -98000), 2024: (746095, -159833)})
    t = _tiles(pn, {"revenue": _q("r1", "746,095", "2024")})     # a quoted revenue only, no quoted EBITDA
    assert t["revenue"]["period"] == t["ebitda"]["period"] == "FY2024"
    assert t["revenue"]["value"] == "746,095" and t["ebitda"]["value"] == "-159,833"
    # both quoted: the quoted figures stand, under the statement's period
    t = _tiles(pn, {"revenue": _q("r1", "746,095", "2024"), "ebitda": dict(_q("e1", "-159,833", "2024"), label="EBITDA")})
    assert t["revenue"]["period"] == t["ebitda"]["period"] == "FY2024"
    assert t["revenue"]["value"] == "746,095" and t["ebitda"]["value"] == "-159,833"


def test_a_group_figure_in_the_statement_is_never_the_headline():
    pn = _pnl({2024: (746095, -159833), 2025: (6840000, 902000)})
    pn["lines"][0]["cells"]["FY2025"]["scope"] = "group"
    t = _tiles(pn)
    assert t["revenue"]["period"] == "FY2024"


def test_a_year_complete_by_its_ebit_shows_that_ebit():
    pn = _pnl({2024: (746095, "TBD"), 2025: (800000, "TBD")})
    pn["lines"].append({"id": "ebit", "label": "EBIT", "group": "profit", "yoy": {},
                        "cells": {"FY2024": _cell(-120000), "FY2025": None}})
    t = _tiles(pn)
    assert t["revenue"]["period"] == t["ebitda"]["period"] == "FY2024"
    assert t["ebitda"]["value"] == "-120,000"
    h = PG.headline_facts({}, pn)
    assert h["ebitda"]["fid"] == "pnl:ebit:FY2024"


def test_the_persons_correction_of_a_tile_survives_when_the_tile_now_comes_from_the_statement():
    pn = _pnl({2023: (612000, -98000), 2024: (746095, -159833)})
    sec = {"tiles": PG.tiles({}, {}, True, None, pn)}
    PG.apply_corrections(sec, {"revenue": {"value": "750,000", "original": {"value": "746095"}, "at": "2026-12-01"}})
    t = {x["key"]: x["fact"] for x in sec["tiles"]}
    assert t["revenue"]["value"] == "750,000" and t["revenue"]["corrected"]["original"]["value"] == "746095"
    assert "newer" not in t["revenue"]["corrected"]                 # "746,095" is the same figure as "746095"
