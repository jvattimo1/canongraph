"""cg294 item 2 - a status word or a column heading is never a customer, vendor, system, product or person.
Invented data (Hawthorn Enrollment Systems LLC)."""
import pytest

from canongraph.overview import factsheet as F, names as NM, page as PG, people as PE


def _row(tid, fid, **fields):
    return {"id": tid, "fid": fid, "fields": fields, "doc_id": "d1", "document": "HES Overview.pptx", "quote": "q", "where": "s1"}


WORDS = ["Not Started", "Notes", "In Progress", "Complete", "N/A", "TBD", "Open", "Closed", "Yes", "No", "Comments",
         "Status", "Owner", "NOT STARTED", " notes ", "In-Progress"]


@pytest.mark.parametrize("w", WORDS)
def test_the_words_are_no_name(w):
    assert NM.is_status_word(w)


def test_invisible_characters_are_stripped_before_comparing():
    assert NM.is_status_word("Not Started") and NM.is_status_word("No​t Started") and NM.is_status_word("﻿Notes​")
    assert NM.is_status_word("N/A⁠")


def test_a_real_name_with_such_a_word_stays():
    for n in ("Open Systems Ltd", "Notes Bank", "Yes Bank", "Owner Operators Inc", "Status Quo Software"):
        assert not NM.is_status_word(n)


def test_each_section_drops_them_and_keeps_real_names():
    cust = [_row("t_customers", "c1", name="Not Started"), _row("t_customers", "c2", name="Notes"),
            _row("t_customers", "c3", name="Open Systems Ltd"), _row("t_customers", "c4", name="Elderberry Schools")]
    assert [c["name"] for c in PG.customers(cust)] == ["Open Systems Ltd", "Elderberry Schools"]
    sysr = [_row("t_systems", "s1", name="TBD", category="erp"), _row("t_systems", "s2", name="Quillwort", category="erp")]
    assert [t["name"] for t in PG.technology(sysr)] == ["Quillwort"]
    assert [t["detail"] for t in PG.tiles({}, {"t_systems": sysr}, True)] == ["Quillwort"]
    ven = [_row("t_vendors", "v1", name="Comments"), _row("t_vendors", "v2", name="Reedmace Hosting")]
    assert [v["name"] for v in PG.vendors(ven)] == ["Reedmace Hosting"]
    prod = [_row("t_products", "p1", name="Status"), _row("t_products", "p2", name="Not Started")]
    assert PG.products(prod) == []          # cg295: "Status" alone may be a real name; beside "Not Started" it is not
    team = [_row("t_team", "t1", label="Owner", count="3"), _row("t_team", "t2", label="Support", count="4")]
    assert [h["label"] for h in PG.headcount(team)] == ["Support"]


def test_merge_tables_drops_them_from_the_answers():
    def ans(tid, **fields):
        return {"id": tid, "fields": fields, "start": 0, "end": 5, "quote": "q", "where": "s1"}
    recs = {"d1": {"answers": [ans("t_customers", name="Not Started"), ans("t_customers", name="Elderberry Schools"),
                               ans("t_systems", name="Notes", category="other"), ans("t_vendors", name="N/A")]}}
    out = F.merge_tables([{"doc_id": "d1", "name": "HES Overview.pptx"}], recs)
    assert [r["fields"]["name"] for r in out["t_customers"]] == ["Elderberry Schools"]
    assert "t_systems" not in out and "t_vendors" not in out


def test_a_status_word_is_no_person():
    assert not PE.looks_like_person("Not Started") and not PE.looks_like_person("In Progress")
    assert PE.looks_like_person("Hazel Rowan")
    people = []
    PE._add(people, {"name": "Not Started", "role": "Owner"})
    assert people == []
