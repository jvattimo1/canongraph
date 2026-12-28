"""cg374 - the Overview of a CLIENT ACCOUNT (engine side): a project whose kind is a client account is
asked a few questions and three tables of its own (people, portfolio companies, opportunities), and its page
is five tabs of new block kinds drawn from them. Sentiment is only ever the document's own words, is never
given to an AI app unless it asks for the people, and can be corrected by the person. Invented names only
(the firm Larch Capital; Alder Foods, Sorrel Logistics, Birch Health)."""
from __future__ import annotations

import json
import os
import re

import jsonschema
import pytest

from canongraph import cards as C
from canongraph import profile as P
from canongraph.overview import account as AC, agent as AG, build as BD, factsheet as F, keydocs as K
from canongraph.overview import layout as L, personal as PS, questions as Q, text as TXM, view as V
from tests.test_cg167_overview import Fake, S, _ans, _deal, _on  # noqa: F401

SCHEMA = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "overview.schema.json")))

PLAN = "Larch Capital account plan.md"
CONTACTS = "Larch Capital contact list.md"

PLAN_TEXT = """# Larch Capital account plan 2027

Larch Capital is a mid-market private equity firm with three portfolio companies.
We have advised Larch Capital on two technology reviews since 2024.
Our lead on the account is Priya Nandan, Partner.
Goals for the plan: Extend our work to Birch Health. Build a standing relationship with the investment committee.
The plan covers calendar year 2027.

## People

Gil Oakes is Analyst at Alder Foods.
Marta Quill is Managing Partner of Larch Capital; she is very positive about our work.
Tomas Reeve is Operating Partner of Larch Capital and reports to Marta Quill; he is sceptical of consultants.
Ines Holm is Chief Executive of Alder Foods.
Pavel Dunn is Chief Financial Officer of Alder Foods and reports to Ines Holm.
Wren Ashby is Head of Operations at Sorrel Logistics and reports to Nora Vance.
Cyril Moss is Director at Birch Health and reports to Dara Finch.
Dara Finch is Director at Birch Health and reports to Cyril Moss.
Odd Person is Director at Birch Health; they are quite pleased with us.

## Portfolio companies

Alder Foods is a packaged foods group; we are working with it on a data platform review.
Sorrel Logistics is a freight forwarder; we have not worked with it.
Birch Health is a clinic operator; we worked there in 2024.

## Opportunities

Opportunity: Alder data platform review, owner Priya Nandan, stage proposal sent, for Alder Foods; next step: schedule the readout.
Opportunity: Sorrel route planning study, owner Priya Nandan, stage idea, for Sorrel Logistics.
Opportunity: Fund reporting review, owner Marta Quill, stage qualified, for Larch Capital.
"""

CONTACTS_TEXT = """# Larch Capital contact list

Marta Quill, Managing Partner, Larch Capital: chairs the investment committee. Our contact is Priya Nandan.
Ines Holm, Chief Executive, Alder Foods: joined from a rival group in 2023.
Contact sheet kept by the account team; reviewed every quarter and shared with the partners of the firm.
The sheet also records which of our people met which contact, and when each introduction was made.
Contact sheet kept by the account team; reviewed every quarter and shared with the partners of the firm.
The sheet also records which of our people met which contact, and when each introduction was made.
"""


def _t(tid, quote, **fields):
    return {"id": tid, "fields": fields, "quote": quote}


def _p(name, quote, **f):
    return _t("acct_people", quote, name=name, **f)


SCRIPT = {
    PLAN: [
        _ans("account_name", "Larch Capital", "Larch Capital is a mid-market private equity firm"),
        _ans("account_what", "mid-market private equity firm", "Larch Capital is a mid-market private equity firm"),
        _ans("relationship", "We have advised Larch Capital on two technology reviews since 2024.",
             "We have advised Larch Capital on two technology reviews since 2024."),
        _ans("our_leads", "Priya Nandan", "Our lead on the account is Priya Nandan, Partner.",
             role="Partner", org="our firm"),
        _ans("goals", "Extend our work to Birch Health", "Extend our work to Birch Health."),
        _ans("goals", "Build a standing relationship with the investment committee",
             "Build a standing relationship with the investment committee."),
        _ans("plan_period", "calendar year 2027", "The plan covers calendar year 2027."),
        _p("Gil Oakes", "Gil Oakes is Analyst at Alder Foods.", role="Analyst", organisation="Alder Foods"),
        _p("Marta Quill", "Marta Quill is Managing Partner of Larch Capital; she is very positive about our work.",
           role="Managing Partner", organisation="Larch Capital", sentiment="positive",
           sentiment_as_written="very positive about our work"),
        _p("Tomas Reeve", "Tomas Reeve is Operating Partner of Larch Capital and reports to Marta Quill; he is sceptical of consultants.",
           role="Operating Partner", organisation="Larch Capital", reports_to="Marta Quill", sentiment="negative",
           sentiment_as_written="sceptical of consultants"),
        # a sentiment with no written words behind it
        _p("Ines Holm", "Ines Holm is Chief Executive of Alder Foods.", role="Chief Executive",
           organisation="Alder Foods", sentiment="positive"),
        _p("Pavel Dunn", "Pavel Dunn is Chief Financial Officer of Alder Foods and reports to Ines Holm.",
           role="Chief Financial Officer", organisation="Alder Foods", reports_to="Ines Holm"),
        _p("Wren Ashby", "Wren Ashby is Head of Operations at Sorrel Logistics and reports to Nora Vance.",
           role="Head of Operations", organisation="Sorrel Logistics", reports_to="Nora Vance"),
        _p("Cyril Moss", "Cyril Moss is Director at Birch Health and reports to Dara Finch.", role="Director",
           organisation="Birch Health", reports_to="Dara Finch"),
        _p("Dara Finch", "Dara Finch is Director at Birch Health and reports to Cyril Moss.", role="Director",
           organisation="Birch Health", reports_to="Cyril Moss"),
        # written words that are NOT in the quote
        _p("Odd Person", "Odd Person is Director at Birch Health; they are quite pleased with us.", role="Director",
           organisation="Birch Health", sentiment="positive", sentiment_as_written="adore us"),
        _t("acct_companies", "Alder Foods is a packaged foods group; we are working with it on a data platform review.",
           name="Alder Foods", what_it_is="packaged foods group", working_with="yes",
           work="data platform review"),
        _t("acct_companies", "Sorrel Logistics is a freight forwarder; we have not worked with it.",
           name="Sorrel Logistics", what_it_is="freight forwarder", working_with="no"),
        _t("acct_companies", "Birch Health is a clinic operator; we worked there in 2024.",
           name="Birch Health", what_it_is="clinic operator", working_with="past"),
        _t("acct_opps", "Opportunity: Alder data platform review, owner Priya Nandan, stage proposal sent, for Alder Foods; next step: schedule the readout.",
           name="Alder data platform review", company="Alder Foods", owner="Priya Nandan", stage="proposal sent",
           next_step="schedule the readout"),
        _t("acct_opps", "Opportunity: Sorrel route planning study, owner Priya Nandan, stage idea, for Sorrel Logistics.",
           name="Sorrel route planning study", company="Sorrel Logistics", owner="Priya Nandan", stage="idea"),
        _t("acct_opps", "Opportunity: Fund reporting review, owner Marta Quill, stage qualified, for Larch Capital.",
           name="Fund reporting review", company="Larch Capital", owner="Marta Quill", stage="qualified"),
    ],
    CONTACTS: [
        _p("Marta Quill", "Marta Quill, Managing Partner, Larch Capital: chairs the investment committee.",
           role="Managing Partner", organisation="Larch Capital", known="chairs the investment committee"),
        _p("Ines Holm", "Ines Holm, Chief Executive, Alder Foods: joined from a rival group in 2023.",
           known="joined from a rival group"),
    ],
}


def _docs(S):  # noqa: F811
    S.ingest_document(PLAN, PLAN_TEXT, source=PLAN)
    S.ingest_document(CONTACTS, CONTACTS_TEXT, source=CONTACTS)


@pytest.fixture()
def acct(S):  # noqa: F811
    """An account project: its documents, its kind set on the card, one full build with the fake model."""
    C._CACHE.clear()
    _on(S)
    _docs(S)
    C.set_facts("larch", kind="Client account")
    fake = Fake(script=SCRIPT)
    ov = BD.build(S, caller=fake)
    return {"S": S, "ov": ov, "fake": fake}


def _block(ov, kind):
    got = [b for t in ov["page"]["tabs"] for b in t["blocks"] if b["kind"] == kind]
    assert got, kind
    return got[0]


def _people(ov):
    return {p["name"]: p for p in _block(ov, "people_tree")["data"]["people"]}


def _flat(nodes):
    for n in nodes:
        yield n
        yield from _flat(n["reports"])


# ── the kind and the layout ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", ["Client account", "client   ACCOUNT", "account", "Key account", "account plan"])
def test_every_way_of_writing_the_kind_is_the_account_family(text):
    assert C.kind_family(text) == "account"
    assert C.same_kind(text, "Client account")


def test_the_kind_is_in_the_starter_list_and_reading_does_not_pick_it():
    from canongraph import projectmap as PM
    assert "Client account" in PM.STARTER_KINDS
    assert "account" not in C.KINDS and "client account" not in C.KINDS
    assert C.kind_family("Carve-out / separation") == "carveout" and C.kind_family("Cost take-out") == "cost takeout"


def test_the_layout_is_the_account_layout_whatever_the_key_documents_are(acct):
    ov = acct["ov"]
    assert ov["kind"] == "account" and ov["header"]["kind"] == "account"
    assert ov["counts"]["asked"] == len(Q.ACCOUNT) + len(Q.ACCOUNT_TABLE_IDS) == 9


def test_an_account_kind_wins_over_a_deal_shaped_document_set(S):  # noqa: F811
    C._CACHE.clear()
    _on(S)
    _deal(S)
    C.set_facts("larch", kind="Client account")
    ov = BD.build(S, caller=Fake())
    assert ov["kind"] == "account"


def test_every_other_project_is_chosen_exactly_as_before(S):  # noqa: F811
    C._CACHE.clear()
    _on(S)
    _deal(S)
    base_fake = Fake()
    ov = BD.build(S, caller=base_fake)                       # no kind at all: a deal, as today
    assert ov["kind"] == "deal"
    assert ov["counts"]["asked"] == len(Q.DEAL) + len(Q.TABLE_IDS)
    assert [q["id"] for q in Q.questions("deal")][:2] == ["company_name", "what_it_does"]
    assert Q.tables("deal") == Q.tables() == Q.tables("general")
    assert Q.asked_ids("deal") == [q["id"] for q in Q.DEAL] + list(Q.TABLE_IDS)
    assert not any("acct_" in p for p in base_fake.prompts)       # the account tables are never asked of a deal
    C.set_facts("larch", kind="Technology due diligence")            # another kind: still the same choice
    assert BD.build(S, caller=Fake())["kind"] == "deal"
    assert not any(k in ("account",) for k in K.ROLES)               # no new key-document role for others


def test_a_general_project_stays_general(S):  # noqa: F811
    C._CACHE.clear()
    _on(S)
    S.ingest_document("Larch notes.md", "# Larch notes\n\n" + "A long plain note about a workshop. " * 30,
                      source="Larch notes.md")
    C.set_facts("larch", kind="ERP implementation")
    assert BD.build(S, caller=Fake())["kind"] == "general"


def test_account_documents_are_favoured_by_their_names():
    reg = [{"doc_id": "a", "name": "Larch Capital account plan.pdf"}, {"doc_id": "b", "name": "Contact list 2027.xlsx"},
           {"doc_id": "c", "name": "Opportunity tracker.xlsx"}, {"doc_id": "d", "name": "Board minutes.docx"}]
    assert K.account_docs(reg) == {"a", "b", "c"}
    assert K.layout_for({"layout": "deal", "key": []}, True)["layout"] == "account"
    assert K.layout_for({"layout": "deal", "key": []}, False)["layout"] == "deal"


def test_a_rebuild_is_due_when_the_kind_changes(S):  # noqa: F811
    C._CACHE.clear()
    assert BD.account_moved(S, {"kind": "general"}) is False
    C.set_facts("larch", kind="Client account")
    assert BD.account_moved(S, {"kind": "general"}) is True
    assert BD.account_moved(S, {"kind": "account", "account_lists": {}}) is False
    assert BD.account_moved(S, {"kind": "account"}) is True         # made before the account's own lists were read
    C.set_facts("larch", kind="Cost take-out")
    assert BD.account_moved(S, {"kind": "account"}) is True


# ── the three tables, stored with their quotes ───────────────────────────────────────────

def test_the_three_tables_are_stored_with_a_quote_found_in_the_document(acct):
    S = acct["S"]  # noqa: F811
    recs = {p["doc_id"]: p for p in F.payloads(S._store(), "answers")}
    plan = recs[PLAN]
    by = {}
    for a in plan["answers"]:
        by.setdefault(a["id"], []).append(a)
    assert len(by["acct_people"]) == 9 and len(by["acct_companies"]) == 3 and len(by["acct_opps"]) == 3
    doc = F.document(S, PLAN)
    for a in plan["answers"]:
        assert len(a["quote"]) >= 4 and F._norm(a["quote"]) in F._norm(doc["full"])
    assert plan["layout"] == "account" and plan["asked"] == Q.asked_ids("account")
    assert {"acct_people", "acct_companies", "acct_opps", "our_leads", "goals"} <= set(by)
    assert all("<facts-" not in p for p in acct["fake"].prompts)             # no summary call


def test_a_row_without_its_name_in_the_quote_is_dropped_and_an_account_row_is_not_a_deal_row():
    full = "Marta Quill is Managing Partner."
    reply = json.dumps({"answers": [_p("Marta Quill", "Marta Quill is Managing Partner.", role="Managing Partner"),
                                    _p("Someone Else", "Marta Quill is Managing Partner.")]})
    kept, drops = F.check(reply, {}, full, "account")
    assert [a["fields"]["name"] for a in kept] == ["Marta Quill"] and drops["name_not_in_quote"] == 1
    kept, drops = F.check(reply, {}, full)                          # asked of any other layout: not a table there
    assert kept == [] and drops["unknown_question"] == 2


# ── sentiment ────────────────────────────────────────────────────────────────────────────

def test_a_sentiment_with_no_written_words_is_unknown():
    full = "Ines Holm is Chief Executive of Alder Foods."
    row = _p("Ines Holm", full, sentiment="positive")
    kept, _d = F.check(json.dumps({"answers": [row]}), {}, full, "account")
    assert kept[0]["fields"]["sentiment"] == "unknown" and "sentiment_as_written" not in kept[0]["fields"]
    row = _p("Ines Holm", full, sentiment="positive", sentiment_as_written="adores us")      # words not in the quote
    kept, _d = F.check(json.dumps({"answers": [row]}), {}, full, "account")
    assert kept[0]["fields"]["sentiment"] == "unknown" and "sentiment_as_written" not in kept[0]["fields"]
    full2 = "Ines Holm is Chief Executive and is very supportive of us."
    row = _p("Ines Holm", full2, sentiment="positive", sentiment_as_written="very supportive of us")
    kept, _d = F.check(json.dumps({"answers": [row]}), {}, full2, "account")
    assert kept[0]["fields"]["sentiment"] == "positive"
    assert kept[0]["fields"]["sentiment_as_written"] == "very supportive of us"


def test_the_page_shows_a_sentiment_only_where_words_are_written(acct):
    ppl = _people(acct["ov"])
    assert ppl["Marta Quill"]["sentiment"]["value"] == "positive"
    assert ppl["Marta Quill"]["sentiment"]["written"] == "very positive about our work"
    assert ppl["Marta Quill"]["sentiment"]["by"] == "documents"
    assert ppl["Marta Quill"]["sentiment"]["source"]["document"] == PLAN
    assert ppl["Tomas Reeve"]["sentiment"]["value"] == "negative"
    for name in ("Ines Holm", "Odd Person", "Pavel Dunn", "Gil Oakes"):
        s = ppl[name]["sentiment"]
        assert s["value"] == "unknown" and s["written"] == "" and s["source"] is None
    chart = _block(acct["ov"], "sentiment_chart")["data"]
    got = {c["value"]: c["count"] for c in chart["counts"]}
    assert got == {"positive": 1, "neutral": 0, "negative": 1, "mixed": 0, "unknown": 7}
    assert chart["total"] == 9 and chart["stated"] == 2


# ── people, companies, opportunities, the tree ───────────────────────────────────────────

def test_people_are_tied_to_companies_and_stakeholders_are_ordered_by_seniority(acct):
    comps = {c["name"]: c for c in _block(acct["ov"], "companies")["data"]["items"]}
    alder = comps["Alder Foods"]
    assert [s["name"] for s in alder["stakeholders"]] == ["Ines Holm", "Pavel Dunn", "Gil Oakes"]
    ppl = _people(acct["ov"])
    assert ppl["Ines Holm"]["company_id"] == alder["id"] and ppl["Ines Holm"]["company"] == "Alder Foods"
    assert ppl["Marta Quill"]["company_id"] is None and ppl["Marta Quill"]["organisation"] == "Larch Capital"
    assert [s["name"] for s in comps["Birch Health"]["stakeholders"]] == ["Cyril Moss", "Dara Finch", "Odd Person"]
    assert comps["Sorrel Logistics"]["stakeholders"][0]["name"] == "Wren Ashby"
    # a second document fills cells the first left blank, each cell citing its own document
    assert ppl["Marta Quill"]["known"] == "chairs the investment committee"
    assert ppl["Marta Quill"]["cells"]["known"]["source"]["document"] == CONTACTS
    assert ppl["Marta Quill"]["cells"]["role"]["source"]["document"] == PLAN
    assert ppl["Ines Holm"]["known"] == "joined from a rival group"


def test_opportunities_are_tied_to_companies_and_to_their_people(acct):
    ov = acct["ov"]
    comps = {c["name"]: c for c in _block(ov, "companies")["data"]["items"]}
    assert [o["name"] for o in comps["Alder Foods"]["opportunities"]] == ["Alder data platform review"]
    assert [o["name"] for o in comps["Sorrel Logistics"]["opportunities"]] == ["Sorrel route planning study"]
    assert comps["Birch Health"]["opportunities"] == []
    opps = {o["name"]: o for o in _block(ov, "account_opps")["data"]["items"]}
    assert opps["Alder data platform review"]["company_id"] == comps["Alder Foods"]["id"]
    assert opps["Alder data platform review"]["next_step"] == "schedule the readout"
    assert opps["Fund reporting review"]["company_id"] is None      # the firm itself is not a portfolio company
    assert opps["Fund reporting review"]["owner"] == "Marta Quill" and opps["Sorrel route planning study"]["stage"] == "idea"
    ppl = _people(ov)
    assert [o["name"] for o in ppl["Ines Holm"]["opportunities"]] == ["Alder data platform review"]
    assert ppl["Marta Quill"]["opportunities"] == []


def test_the_tree_puts_people_under_the_organisation_and_their_manager(acct):
    orgs = _block(acct["ov"], "people_tree")["data"]["organisations"]
    names = [o["name"] for o in orgs]
    assert names[0] == "Larch Capital" and orgs[0]["is_firm"] is True       # the firm first, then its companies
    assert names[1:] == ["Alder Foods", "Sorrel Logistics", "Birch Health"]
    by = {o["name"]: o for o in orgs}
    larch = by["Larch Capital"]["people"]
    assert [n["name"] for n in larch] == ["Marta Quill"] and [n["name"] for n in larch[0]["reports"]] == ["Tomas Reeve"]
    alder = by["Alder Foods"]["people"]
    assert [n["name"] for n in alder] == ["Ines Holm", "Gil Oakes"]            # seniority, then first appearance
    assert [n["name"] for n in alder[0]["reports"]] == ["Pavel Dunn"]
    assert by["Alder Foods"]["count"] == 3 and by["Alder Foods"]["company_id"]
    # an unknown manager: directly under the organisation
    assert [n["name"] for n in by["Sorrel Logistics"]["people"]] == ["Wren Ashby"]
    # a reporting cycle: nobody is lost, and nobody is under the other
    birch = by["Birch Health"]["people"]
    assert sorted(n["name"] for n in birch) == ["Cyril Moss", "Dara Finch", "Odd Person"]
    assert all(n["reports"] == [] for n in birch)
    every = [n["name"] for o in orgs for n in _flat(o["people"])]
    assert sorted(every) == sorted(_people(acct["ov"]))


def test_a_manager_in_another_organisation_or_oneself_is_not_a_manager():
    def row(i, name, org, mgr):
        cells = {c: {"id": f"{i}#{c}", "slot": f"acct_people|{i}|{c}", "value": "", "source": {}} for c in AC.PEOPLE_COLS}
        for c, v in (("name", name), ("organisation", org), ("reports_to", mgr), ("sentiment", "unknown")):
            cells[c]["value"] = v
        return {"id": "ap:" + i, "key": AC.person_key(name), "cells": cells, "sources": []}
    sec = AC.empty_section()
    sec["people"] = [row("a", "Ada Birchwood", "Larch Capital", "Ada Birchwood"),
                     row("b", "Bo Larkspur", "Alder Foods", "Ada Birchwood"),
                     row("c", "Cy Fernleaf", "Alder Foods", "Bo Larkspur")]
    tree = AC.derive(sec)["tree"]
    assert [o["name"] for o in tree] == ["Larch Capital", "Alder Foods"]
    assert [n["name"] for n in tree[0]["people"]] == ["Ada Birchwood"] and tree[0]["people"][0]["reports"] == []
    assert [n["name"] for n in tree[1]["people"]] == ["Bo Larkspur"]
    assert [n["name"] for n in tree[1]["people"][0]["reports"]] == ["Cy Fernleaf"]


# ── Work, and "working with" ─────────────────────────────────────────────────────────────

def _project(name, kind=None, subject=None, names=None):
    P.create_profile(name, topology_src="canongraph/topologies/universal.yaml")
    if kind:
        C.set_facts(name, kind=kind)
    if names or subject:
        card = dict(C.load(name) or {"memory": name, "linked": []})
        card["names"] = names or [[name]]
        if subject:
            card["subject"] = subject
        C.save(name, card)


def test_work_is_read_from_the_cards_alone(S, monkeypatch):  # noqa: F811
    C._CACHE.clear()
    _project("Birchwork", "Technology due diligence", subject="Birch Health", names=[["Birchwork"], ["Sorrel Logistics"]])
    _project("Readerwork", "Cost take-out")
    _project("Walledwork", "ERP implementation")
    _project("Strangerwork", "ERP implementation")
    C.link("larch", "Birchwork")
    C.link("larch", "Walledwork")
    C.link_one_way("Readerwork", "larch")                 # Readerwork READS the account
    C.set_share("Walledwork", "off")                      # a wall
    import sqlite3
    import canongraph.server as Srv
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: (opened.append(a), real(*a, **k))[1])
    monkeypatch.setattr(Srv, "_store", lambda *a, **k: opened.append("store") or pytest.fail("store opened"))
    got = AC.work_items("larch")
    assert opened == []                                    # not one store (or database file) was opened
    assert [(w["name"], w["how"], w["kind"], w["status"]) for w in got] == [
        ("Birchwork", "linked", "Technology due diligence", "active"),
        ("Readerwork", "reads", "Cost take-out", "active")]
    assert AC.work_items(None) == [] and AC.work_items("nope") == []


def test_working_with_is_stated_or_derived_from_a_tied_engagement(S):  # noqa: F811
    C._CACHE.clear()
    _project("Birchwork", "Technology due diligence", subject="Birch Health", names=[["Birchwork"], ["Sorrel Logistics"]])
    C.link("larch", "Birchwork")
    _on(S)
    _docs(S)
    C.set_facts("larch", kind="Client account")
    ov = BD.build(S, caller=Fake(script=SCRIPT))
    comps = {c["name"]: c for c in _block(ov, "companies")["data"]["items"]}
    assert comps["Alder Foods"]["working"] is True and comps["Alder Foods"]["working_reason"] == "stated"
    assert comps["Sorrel Logistics"]["working"] is False and comps["Sorrel Logistics"]["working_with"] == "no"
    birch = comps["Birch Health"]                          # the document says "past"; a linked project is about it
    assert birch["working_with"] == "past" and birch["working"] is True and birch["working_reason"] == "engagement"
    assert [e["name"] for e in birch["engagements"]] == ["Birchwork"]
    work = _block(ov, "linked_work")["data"]["items"]
    assert [(w["name"], w["company"]) for w in work] == [("Birchwork", "Birch Health")]


# ── the page model ───────────────────────────────────────────────────────────────────────

def test_the_page_has_five_tabs_of_the_new_block_kinds(acct):
    ov = acct["ov"]
    tabs = ov["page"]["tabs"]
    assert [t["id"] for t in tabs] == ["glance", "people", "companies", "opportunities", "work"]
    assert [t["title"] for t in tabs] == ["At a glance", "People", "Portfolio companies", "Opportunities", "Work"]
    kinds = {t["id"]: [b["kind"] for b in t["blocks"]] for t in tabs}
    assert kinds["people"] == ["people_tree"] and kinds["companies"] == ["companies"]
    assert kinds["opportunities"] == ["account_opps"] and kinds["work"] == ["linked_work"]
    assert kinds["glance"][:3] == ["account_focus", "account_facts", "sentiment_chart"]
    assert set(sum(kinds.values(), [])) <= set(AC.BLOCK_KINDS) | {"builtin"}
    assert not any(t["id"] in ("requests", "week", "notes", "calls") for t in tabs)
    facts = _block(ov, "account_facts")["data"]
    assert facts["account_name"]["value"] == "Larch Capital" and facts["plan_period"]["value"] == "calendar year 2027"
    assert [x["value"] for x in facts["our_leads"]] == ["Priya Nandan"] and facts["our_leads"][0]["role"] == "Partner"
    assert len(facts["goals"]) == 2 and facts["goals"][0]["source"]["document"] == PLAN
    p = _people(ov)["Tomas Reeve"]
    assert {"id", "name", "role", "organisation", "company_id", "reports_to", "manager_id", "known", "our_contact",
            "sentiment", "opportunities", "cells", "source"} <= set(p)
    assert p["source"]["quote"] and p["manager_id"] == _people(ov)["Marta Quill"]["id"]
    jsonschema.validate(ov, SCHEMA)


def test_layout_edits_hide_and_reorder_the_account_tabs(acct):
    S = acct["S"]  # noqa: F811
    PS.add_op(S, {"op": "tab_hide", "tab": "work"}, {"op": "tab_move", "tab": "opportunities", "to": 1},
              {"op": "block_hide", "block": "b:sentiment_chart"}, {"op": "block_width", "block": "b:companies", "width": "half"})
    ov = BD.build(S, caller=Fake(script=SCRIPT))
    tabs = ov["page"]["tabs"]
    assert [t["id"] for t in tabs] == ["glance", "opportunities", "people", "companies", "work"]
    assert tabs[4].get("hidden") is True
    assert _block(ov, "sentiment_chart")["hidden"] is True and _block(ov, "companies")["width"] == "half"


# ── the person's edits ───────────────────────────────────────────────────────────────────

def test_a_corrected_sentiment_is_the_persons_and_survives_a_rebuild(acct):
    S = acct["S"]  # noqa: F811
    p = _people(acct["ov"])["Tomas Reeve"]
    cell = p["cells"]["sentiment"]
    assert cell["id"] in BD.fact_index(S) and cell["slot"].startswith("acct_people|") and cell["slot"].endswith("|sentiment")
    with pytest.raises(ValueError):
        PS.correct(S, cell["id"], "ecstatic")
    PS.correct(S, cell["id"], "Mixed", note="said so on our last call")
    again = Fake(script=SCRIPT)
    ov = BD.build(S, caller=again)                         # a full rebuild from the stored answers
    assert again.calls == 0
    s = _people(ov)["Tomas Reeve"]["sentiment"]
    assert s["value"] == "mixed" and s["by"] == "person" and s["mark"] == "yours"
    assert s["original"]["value"] == "negative" and s["original"]["source"]["document"] == PLAN
    assert {c["value"]: c["count"] for c in _block(ov, "sentiment_chart")["data"]["counts"]}["mixed"] == 1
    # the document's own words are still shown beside it
    assert s["written"] == "sceptical of consultants"
    PS.undo_correction(S, cell["id"], index=BD.fact_index(S))
    assert _people(BD.build(S, caller=Fake(script=SCRIPT)))["Tomas Reeve"]["sentiment"]["value"] == "negative"


def test_any_cell_of_the_three_tables_can_be_corrected(acct):
    S = acct["S"]  # noqa: F811
    ov = acct["ov"]
    alder = next(c for c in _block(ov, "companies")["data"]["items"] if c["name"] == "Alder Foods")
    opp = next(o for o in _block(ov, "account_opps")["data"]["items"] if o["name"] == "Sorrel route planning study")
    ines = _people(ov)["Ines Holm"]
    idx = BD.fact_index(S)
    for f in (alder["cells"]["working_with"], opp["cells"]["stage"], ines["cells"]["role"], ines["cells"]["our_contact"]):
        assert f["id"] in idx
    PS.correct(S, alder["cells"]["working_with"]["id"], "past")
    PS.correct(S, opp["cells"]["stage"]["id"], "proposal sent")
    PS.correct(S, ines["cells"]["our_contact"]["id"], "Priya Nandan")     # a cell the documents left blank
    ov2 = BD.build(S, caller=Fake(script=SCRIPT))
    alder2 = next(c for c in _block(ov2, "companies")["data"]["items"] if c["name"] == "Alder Foods")
    assert alder2["working_with"] == "past" and alder2["working"] is False
    assert next(o for o in _block(ov2, "account_opps")["data"]["items"] if o["name"] == "Sorrel route planning study")["stage"] == "proposal sent"
    assert _people(ov2)["Ines Holm"]["our_contact"] == "Priya Nandan"


# ── AI apps ──────────────────────────────────────────────────────────────────────────────

SENTIMENT_WORDS = re.compile(r"(?i)positive|negative|neutral|mixed|sceptic|supportive|pleased|sentiment|feel")
VALUE_WORDS = re.compile(r"(?i)positive|negative|neutral|mixed|sceptic|supportive|pleased")      # a block kind is called sentiment_chart


def test_the_session_start_text_lists_people_but_never_a_sentiment(acct):
    ov = acct["ov"]
    txt = TXM.session_text(ov)
    assert "Account people:" in txt and "Marta Quill (Managing Partner, Larch Capital)" in txt
    assert "Portfolio companies: Alder Foods (working with); Sorrel Logistics; Birch Health" in txt
    assert "Opportunities: Alder data platform review (Alder Foods, proposal sent)" in txt
    assert "Client account: Larch Capital - mid-market private equity firm" in txt
    assert not SENTIMENT_WORDS.search(txt), SENTIMENT_WORDS.search(txt)
    assert "chairs the investment committee" not in txt
    assert not SENTIMENT_WORDS.search(BD.render_text(ov))


def test_sentiment_is_given_only_to_an_app_that_asks_for_the_people(acct, monkeypatch):
    S = acct["S"]  # noqa: F811
    V.build_now(S, Fake(script=SCRIPT))
    monkeypatch.setattr(V, "schedule", lambda *a, **k: True)
    PS.correct(S, _people(acct["ov"])["Odd Person"]["cells"]["sentiment"]["id"], "neutral")
    rows = {r["name"]: r for r in AG.account_people(S)["people"]}
    assert rows["Marta Quill"]["sentiment"] == "positive"
    assert rows["Marta Quill"]["sentiment_source"] == f"as written in {PLAN}"
    assert rows["Marta Quill"]["sentiment_words"] == "very positive about our work"
    assert rows["Odd Person"]["sentiment"] == "neutral" and rows["Odd Person"]["sentiment_source"] == "set by the person"
    assert rows["Ines Holm"]["sentiment"] == "unknown" and rows["Ines Holm"]["sentiment_source"] is None
    assert "as written in" in AG.account_people_text(S) and "set by the person" in AG.account_people_text(S)
    # nothing else an AI app reads carries one: the structure, the saved text and the facts it may correct
    assert not VALUE_WORDS.search(json.dumps(AG.structure(S)))
    assert not VALUE_WORDS.search(AG.text(S))
    listed = " ".join(f"{f['label']} {f['value']}" for f in AG.facts(S, limit=400))
    assert "very positive" not in listed and "sceptical" not in listed


def test_an_ordinary_project_gets_no_people_from_the_account_tool(S):  # noqa: F811
    assert AC.people_for_apps([]) == {"people": [], "more": 0}
    assert AC.text_lines([]) == []


# ══ round 1 fixes (independent review) ═══════════════════════════════════════════════════

def _ar(tid, i, quote="q", **fields):
    return {"id": tid, "fields": fields, "quote": quote, "start": i * 100}


def _merge(*answers):
    return AC.merge_rows([{"doc_id": "d1", "name": "d1.md", "priority": 1}], {"d1": {"answers": list(answers)}})


def _prow(i, name, org, mgr="", role=""):
    cells = {c: {"id": f"{i}#{c}", "slot": f"acct_people|{i}|{c}", "value": "", "source": {}} for c in AC.PEOPLE_COLS}
    for c, v in (("name", name), ("organisation", org), ("reports_to", mgr), ("role", role), ("sentiment", "unknown")):
        cells[c]["value"] = v
    return {"id": "ap:" + i, "key": i, "cells": cells, "sources": []}


def test_item1_reading_off_hides_everything_the_model_read_for_an_account(acct):
    from canongraph import reading
    S = acct["S"]  # noqa: F811
    base = BD.collect(S, Fake(script=SCRIPT))
    tomas = _people(BD.present(S, base))["Tomas Reeve"]["cells"]["sentiment"]["id"]
    PS.correct(S, tomas, "mixed")
    reading.change_settings(S, engine="off")
    ov = BD.present(S, base)
    assert ov["header"]["reading"] == "off" and ov["kind"] == "account"
    assert [t["id"] for t in ov["page"]["tabs"]] == ["glance", "people", "companies", "opportunities", "work"]
    assert any(b["key"] == "reading" for b in ov["page"]["tabs"][0]["blocks"])           # the existing "Reading is off" state
    assert _block(ov, "people_tree")["data"]["people"] == [] and _block(ov, "people_tree")["data"]["organisations"] == []
    assert _block(ov, "companies")["data"]["items"] == [] and _block(ov, "account_opps")["data"]["items"] == []
    assert _block(ov, "sentiment_chart")["data"]["total"] == 0
    facts = _block(ov, "account_facts")["data"]
    assert facts["account_name"] is None and facts["our_leads"] == [] and facts["goals"] == []
    txt = TXM.session_text(ov)
    assert not any(w in txt for w in ("Marta Quill", "Alder Foods", "Priya Nandan", "Account people", "Opportunities:")), txt
    assert AC.people_for_apps(ov["page"]["tabs"]) == {"people": [], "more": 0}
    reading.change_settings(S, engine="claude")                       # on again: the page and the person's word are back
    again = _people(BD.present(S, base))["Tomas Reeve"]["sentiment"]
    assert again["value"] == "mixed" and again["by"] == "person"


def test_item2_two_people_with_one_name_are_two_rows_and_a_sentiment_stays_put():
    rows = _merge(
        _ar("acct_people", 1, name="Sam Rowe", organisation="Alder Foods", role="CFO", sentiment="positive",
            sentiment_as_written="very warm"),
        _ar("acct_people", 2, name="Sam Rowe", organisation="Birch Health", role="Director", sentiment="unknown"),
        _ar("acct_people", 3, name="sam rowe", organisation="ALDER FOODS LTD", known="runs finance"))["acct_people"]
    assert len(rows) == 2
    by = {r["cells"]["organisation"]["value"]: r for r in rows}
    assert by["Alder Foods"]["cells"]["sentiment"]["value"] == "positive"
    assert by["Alder Foods"]["cells"]["known"]["value"] == "runs finance"      # the same organisation, folded: one row
    assert by["Birch Health"]["cells"]["sentiment"]["value"] == "unknown"
    assert by["Alder Foods"]["id"] != by["Birch Health"]["id"]
    assert by["Alder Foods"]["cells"]["sentiment"]["slot"] != by["Birch Health"]["cells"]["sentiment"]["slot"]
    one = _merge(_ar("acct_people", 1, name="Sam Rowe", organisation="Alder Foods"),
                 _ar("acct_people", 2, name="Sam Rowe", known="x"))["acct_people"]
    assert len(one) == 1 and one[0]["cells"]["known"]["value"] == "x"          # one blank beside exactly one other
    three = _merge(_ar("acct_people", 1, name="Sam Rowe", organisation="Alder Foods"),
                   _ar("acct_people", 2, name="Sam Rowe", organisation="Birch Health"),
                   _ar("acct_people", 3, name="Sam Rowe", known="x"))["acct_people"]
    assert len(three) == 3                                                       # ... but not beside two


def test_item2_an_ambiguous_manager_name_falls_back_to_directly_under_the_organisation():
    sec = AC.empty_section()
    sec["people"] = [_prow("k1", "Kim Lark", "Alder Foods"), _prow("k2", "Kim Lark", "Alder Foods"),
                     _prow("l1", "Lee Moss", "Alder Foods", mgr="Kim Lark")]
    tree = AC.derive(sec)["tree"]
    assert sorted(n["name"] for n in tree[0]["people"]) == ["Kim Lark", "Kim Lark", "Lee Moss"]
    assert all(n["reports"] == [] for n in tree[0]["people"])


def test_item3_opportunities_are_keyed_on_name_and_company():
    rows = _merge(_ar("acct_opps", 1, name="Readout", company="Alder Foods", stage="idea"),
                  _ar("acct_opps", 2, name="Readout", company="Birch Health", stage="won"))["acct_opps"]
    assert len(rows) == 2 and {r["cells"]["stage"]["value"] for r in rows} == {"idea", "won"}
    one = _merge(_ar("acct_opps", 1, name="Readout", company="Alder Foods"),
                 _ar("acct_opps", 2, name="Readout", owner="Priya Nandan"))["acct_opps"]
    assert len(one) == 1 and one[0]["cells"]["owner"]["value"] == "Priya Nandan"
    assert len(_merge(_ar("acct_opps", 1, name="Readout", company="Alder Foods"),
                      _ar("acct_opps", 2, name="Readout", company="Birch Health"),
                      _ar("acct_opps", 3, name="Readout"))["acct_opps"]) == 3


def test_item4_a_project_is_tied_to_a_company_only_by_its_own_subject(S):  # noqa: F811
    C._CACHE.clear()
    _project("Sorrelish", "Technology due diligence", names=[["Sorrelish"], ["Alder Foods"], ["Sorrel Logistics"]])
    _project("Tinywork", "Cost take-out", subject="Al")                           # too short to tie anything
    C.link("larch", "Sorrelish")
    C.link("larch", "Tinywork")
    _on(S)
    _docs(S)
    C.set_facts("larch", kind="Client account")
    ov = BD.build(S, caller=Fake(script=SCRIPT))
    work = _block(ov, "linked_work")["data"]["items"]
    assert [(w["name"], w["company"], w["company_id"]) for w in work] == [("Sorrelish", None, None), ("Tinywork", None, None)]
    assert not any(c["engagements"] for c in _block(ov, "companies")["data"]["items"])
    assert next(c for c in _block(ov, "companies")["data"]["items"] if c["name"] == "Sorrel Logistics")["working"] is False
    assert AC._card_subject({"subject": "Ab"}) == "" and AC._card_subject({"company": " Birch   Health "}) == "Birch Health"


def _saved_account(S, monkeypatch):  # noqa: F811
    V.build_now(S, Fake(script=SCRIPT))
    monkeypatch.setattr(V, "schedule", lambda *a, **k: True)
    return V.read(S, build=False)["page"]["tabs"]


def test_item5_an_ai_app_cannot_touch_or_probe_a_sentiment(acct, monkeypatch):
    S = acct["S"]  # noqa: F811
    tabs = _saved_account(S, monkeypatch)
    tomas = _people(acct["ov"])["Tomas Reeve"]["cells"]
    msgs = set()
    for fid, value in ((tomas["sentiment"]["id"], "positive"),            # a different value
                       (tomas["sentiment"]["id"], "negative"),            # the stored value
                       (tomas["sentiment_as_written"]["id"], "sceptical of consultants"),
                       ("f0123456789#sentiment", "positive"),             # a cell that does not exist
                       ("nope#sentiment_as_written", "x")):
        with pytest.raises(ValueError) as e:
            AG.normalize(S, tabs, {"type": "correct_fact", "fact_id": fid, "value": value})
        msgs.add(str(e.value))
    assert msgs == {AG.SENTIMENT_REFUSED}                                  # one fixed message, whatever the cell
    with pytest.raises((ValueError, AG.Gone)):                                           # and an old proposal is not applied either
        AG.apply(S, "pr00000001", [{"type": "correct_fact", "fact_id": tomas["sentiment"]["id"], "value": "mixed",
                                    "doc_id": PLAN}], tabs)
    role = _people(acct["ov"])["Ines Holm"]["cells"]["role"]
    ok = AG.normalize(S, tabs, {"type": "correct_fact", "fact_id": role["id"], "value": "Chief Executive Officer"})
    assert ok["type"] == "correct_fact"                                    # other cells are as before


def test_item6_a_stricter_guard_on_the_words_a_sentiment_rests_on():
    def chk(name, words, quote, role="Managing Partner", org="Larch Capital", sent="positive"):
        return F._sentiment_checked({"name": name, "role": role, "organisation": org, "sentiment": sent,
                                     "sentiment_as_written": words}, quote)
    ok = chk("Marta Quill", "very warm", "Marta Quill is very warm toward us")
    assert ok["sentiment"] == "positive" and ok["sentiment_as_written"] == "very warm"
    assert chk("Marta Quill", "warm", "Quill is warm toward us")["sentiment"] == "positive"          # the surname is enough
    for words, quote in (("ok", "Marta Quill is ok"),                                   # under 3 characters
                         ("Managing Partner", "Marta Quill is Managing Partner"),       # just her role
                         ("Larch Capital", "Marta Quill of Larch Capital"),             # just her organisation
                         ("Marta Quill", "Marta Quill"),                                # just her name
                         ("very warm", "She is very warm toward us"),                   # not about her
                         ("adore us", "Marta Quill is very warm toward us")):           # not in the quote
        got = chk("Marta Quill", words, quote)
        assert got["sentiment"] == "unknown" and got["sentiment_as_written"] is None, (words, quote)


def test_item7_the_origin_label_follows_the_cell_that_was_corrected(acct, monkeypatch):
    S = acct["S"]  # noqa: F811
    _saved_account(S, monkeypatch)
    marta = _people(acct["ov"])["Marta Quill"]["cells"]
    PS.correct(S, marta["sentiment_as_written"]["id"], "warm")                         # the words alone
    got = {r["name"]: r for r in AG.account_people(S)["people"]}["Marta Quill"]
    assert got["sentiment"] == "positive" and got["sentiment_words"] == "warm"
    assert got["sentiment_source"].startswith(f"as written in {PLAN}") and "set by the person" not in got["sentiment_source"]
    s = _people(V.read(S, build=False))["Marta Quill"]["sentiment"]
    assert s["by"] == "documents" and s["written_by"] == "person" and s["mark"] == "documents"
    PS.correct(S, marta["sentiment"]["id"], "mixed")                                   # the value
    got = {r["name"]: r for r in AG.account_people(S)["people"]}["Marta Quill"]
    assert got["sentiment"] == "mixed" and got["sentiment_source"] == "set by the person"


def test_item8_the_people_reply_is_bounded_ordered_as_the_page_and_respects_what_is_hidden():
    sec = AC.empty_section()
    for i in range(70):
        sec["people"].append(_prow(f"p{i}", f"Pat {chr(97 + i // 26)}{chr(97 + i % 26)}x", "Larch Capital",
                                   role="Chief Executive" if i == 69 else ""))
    tabs = AC.default_tabs(AC.derive(sec), {})
    got = AC.people_for_apps(tabs)
    assert len(got["people"]) == AC.PEOPLE_CAP == 60 and got["more"] == 10
    assert got["people"][0]["name"] == "Pat crx"                                         # seniority first, as the tree draws it
    txt = AC.people_text(tabs)
    assert txt.rstrip().endswith("(and 10 more people)") and len(txt) < 6200
    tabs[1]["hidden"] = True                                                              # the person hid the People tab
    assert AC.people_for_apps(tabs) == {"people": [], "more": 0}
    tabs[1]["hidden"] = False
    tabs[1]["blocks"][0]["hidden"] = True                                                 # ... or just its block
    assert AC.people_for_apps(tabs) == {"people": [], "more": 0}
    assert "no people" in AC.people_text(tabs)


def test_item9_10_a_correction_over_rest_returns_the_fact_and_is_checked(acct, monkeypatch):
    from starlette.testclient import TestClient
    S = acct["S"]  # noqa: F811
    V.build_now(S, Fake(script=SCRIPT))
    c = TestClient(S.build_rest_app())
    p = _people(acct["ov"])["Tomas Reeve"]["cells"]
    alder = next(x for x in _block(acct["ov"], "companies")["data"]["items"] if x["name"] == "Alder Foods")
    r = c.post("/v1/overview/correct", json={"fact_id": p["sentiment"]["id"], "value": "mixed"})
    assert r.status_code == 200
    f = r.json()["fact"]
    assert f["value"] == "mixed" and f["corrected"]["original"]["value"] == "negative"
    r = c.post("/v1/overview/correct/undo", json={"fact_id": p["sentiment"]["id"]})
    assert r.status_code == 200 and r.json()["fact"]["value"] == "negative" and "corrected" not in r.json()["fact"]
    assert c.post("/v1/overview/correct", json={"fact_id": p["sentiment"]["id"], "value": "ecstatic"}).status_code == 400
    wid = alder["cells"]["working_with"]["id"]
    assert c.post("/v1/overview/correct", json={"fact_id": wid, "value": "maybe"}).status_code == 400
    r = c.post("/v1/overview/correct", json={"fact_id": wid, "value": "Past"})
    assert r.status_code == 200 and r.json()["fact"]["value"] == "past"
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/v1/overview/correct", json={"fact_id": wid, "value": "no"}).status_code == 403
    monkeypatch.delenv("CG_READ_ONLY")
    monkeypatch.setenv("CG_TOKENS", "carol:tokC:reader,bob:tokB:writer")
    h = TestClient(S.build_http_app())
    body = {"fact_id": wid, "value": "no"}
    assert h.post("/api/v1/overview/correct", json=body, headers={"Authorization": "Bearer tokC"}).status_code == 403
    assert h.post("/api/v1/overview/correct", json=body, headers={"Authorization": "Bearer tokB"}).status_code == 200


def test_item11_work_ids_cannot_collide():
    items = AC.derive(AC.empty_section(), [{"name": "Birch-Work", "how": "linked", "status": "active"},
                                           {"name": "Birch Work", "how": "linked", "status": "active"},
                                           {"name": "Other", "how": "linked", "status": "active"}])["work"]
    assert len({w["id"] for w in items}) == 3


def test_item12_the_accounts_own_card_is_found_by_the_explicit_name_only(S, monkeypatch):  # noqa: F811
    C._CACHE.clear()
    C.set_facts("larch", kind="Client account")                      # the ACTIVE project is an account ...

    def boom(*a, **k):
        raise RuntimeError("no explicit project")
    monkeypatch.setattr(S, "_resolved", boom)                          # ... but this reader cannot name its project
    assert BD.own_name(S) == "" and BD.account_kind(S) is False
    assert AC.work_items("") == [] and AC.work_items(None) == []


def test_item13_a_project_with_its_own_tab_of_an_account_tab_name_keeps_working(S):  # noqa: F811
    C._CACHE.clear()
    _on(S)
    _deal(S)
    PS.add_op(S, {"op": "tab_add", "tab": {"id": "work", "title": "My work"}},
              {"op": "block_add", "tab": "work", "block": {"id": "n1", "kind": "note", "text": "mine"}},
              {"op": "tab_add", "tab": {"id": "companies", "title": "My companies"}})
    ov = BD.build(S, caller=Fake())
    tabs = {t["id"]: t for t in ov["page"]["tabs"]}
    assert ov["kind"] == "deal" and tabs["work"]["title"] == "My work" and tabs["companies"]["custom"] is True
    assert [b["id"] for b in tabs["work"]["blocks"]] == ["n1"]
    C.set_facts("larch", kind="Client account")                         # the same project becomes an account
    ov = BD.build(S, caller=Fake())
    ids = [t["id"] for t in ov["page"]["tabs"]]
    assert ids == ["glance", "people", "companies", "opportunities", "work"]          # the app's tab stands ...
    assert any(b["id"] == "n1" for t in ov["page"]["tabs"] if t["id"] == "work" for b in t["blocks"])   # ... the note is kept


def test_item13_a_kind_already_typed_account_switches_layout_ACCEPTED(S):  # noqa: F811
    """ACCEPTED behaviour: "Account" (a kind a person typed before this feature) is the same family as "Client
    account", so such a project now gets the account layout."""
    C._CACHE.clear()
    _on(S)
    _deal(S)
    C.set_facts("larch", kind="Account")
    assert BD.build(S, caller=Fake())["kind"] == "account"


# ── the questions already stored are not asked again ─────────────────────────────────────

def test_existing_layouts_stored_answers_are_not_asked_again(S):  # noqa: F811
    C._CACHE.clear()
    _on(S)
    _deal(S)
    first = Fake()
    BD.build(S, caller=first)
    assert first.calls > 0 and Q.VERSION == 3                       # the question list's version was not raised
    recs = [p for p in F.payloads(S._store(), "answers") if p.get("layout") == "deal"]
    assert recs and all(p["asked"] == Q.asked_ids("deal") for p in recs)
    again = Fake()
    BD.build(S, caller=again)
    assert again.calls == 0
    # becoming an account asks the documents under the new layout only; going back finds the old answers
    C.set_facts("larch", kind="Client account")
    acct_fake = Fake()
    BD.build(S, caller=acct_fake)
    assert acct_fake.calls > 0 and all("acct_people" in p for p in acct_fake.prompts if "<document-" in p)
    C.set_facts("larch", kind="Cost take-out")
    back = Fake()
    assert BD.build(S, caller=back)["kind"] == "deal" and back.calls == 0


# ══ round 2 fixes (second independent review) ═══════════════════════════════════════════

def _overview_tool(S):  # noqa: F811
    return getattr(S.overview, "__wrapped__", S.overview)


def test_r2_item1_reading_off_gives_an_ai_app_no_account_fact_row_or_person(acct, monkeypatch):
    from canongraph import reading
    S = acct["S"]  # noqa: F811
    tool = _overview_tool(S)
    _saved_account(S, monkeypatch)
    assert AG.facts(S) and tool(format="json", facts=True, people=True)["people"]      # on: they are given
    reading.change_settings(S, engine="off")
    assert AG.facts(S) == [] and AG.table_rows(S) == []
    js = tool(format="json", facts=True, people=True)
    assert js["facts"] == [] and js["people"] == [] and js["people_more"] == 0
    txt = tool(format="text", facts=True, people=True)
    for w in ("Marta Quill", "Alder Foods", "Priya Nandan", "Facts that can be corrected (id"):
        assert w not in txt, w
    reading.change_settings(S, engine="claude")
    assert AG.facts(S)                                                   # and back again


def test_r2_item2_the_people_reply_is_capped_as_a_whole():
    keys = [{"doc_id": "d1", "name": "d1.md", "priority": 1}]
    big = "x" * 900
    answers = [_ar("acct_companies", 0, name="Alder Foods"), ]
    answers += [_ar("acct_opps", i + 1, name=f"Opportunity {i} {big}", company="Alder Foods") for i in range(300)]
    answers += [_ar("acct_people", 400 + i, name=f"Pat {i} {big}", organisation="Alder Foods", role=big, known=big,
                    our_contact=big) for i in range(70)]
    sec = AC.section(keys, {"d1": {"answers": answers}}, {})
    got = AC.people_for_apps(AC.default_tabs(AC.derive(sec), {}))
    import json
    blob = json.dumps(got["people"], ensure_ascii=False, separators=(",", ":"))
    assert len(blob) <= AC.PEOPLE_CHARS
    assert got["people"] and got["more"] == 70 - len(got["people"])
    first = got["people"][0]
    assert len(first["opportunities"]) == AC.OPP_CAP and first["opportunities_more"] == 300 - AC.OPP_CAP
    assert all(len(o) <= AC.FIELD_CAP for o in first["opportunities"])
    assert all(len(first[k]) <= AC.FIELD_CAP for k in ("name", "role", "known", "our_contact", "organisation"))
    assert len(AC.people_text(AC.default_tabs(AC.derive(sec), {}))) < 6200


def test_r2_item3_a_person_keeps_one_key_when_a_later_document_names_their_organisation():
    first = _merge(_ar("acct_people", 1, name="Sam Rowe", sentiment="positive", sentiment_as_written="very warm"),
                   _ar("acct_opps", 2, name="Readout"))
    later = _merge(_ar("acct_people", 1, name="Sam Rowe", sentiment="positive", sentiment_as_written="very warm"),
                   _ar("acct_people", 3, name="Sam Rowe", organisation="Alder Foods"),
                   _ar("acct_opps", 2, name="Readout"), _ar("acct_opps", 4, name="Readout", company="Alder Foods"))
    a, b = first["acct_people"][0], later["acct_people"]
    assert len(b) == 1 and b[0]["id"] == a["id"] == "ap:samrowe"
    assert b[0]["cells"]["sentiment"]["slot"] == a["cells"]["sentiment"]["slot"]
    assert b[0]["cells"]["organisation"]["value"] == "Alder Foods"
    assert later["acct_opps"][0]["id"] == first["acct_opps"][0]["id"] == "ao:readout"
    # two organisations of one name are separate rows, and a "~" in a name cannot forge a key
    two = _merge(_ar("acct_people", 1, name="Sam Rowe", organisation="Alder Foods"),
                 _ar("acct_people", 2, name="Sam Rowe", organisation="Birch Health"),
                 _ar("acct_people", 3, name="Sam Rowe~alder foods"))["acct_people"]
    assert len({r["id"] for r in two}) == 3


def _correction(sec_rows_by_tid, tid, col, value, row=0):
    """The event a person's correction writes, made against `sec_rows_by_tid` (as the page showed it)."""
    from canongraph.overview import page as PG
    sec = {"people": sec_rows_by_tid.get("acct_people", []), "companies": sec_rows_by_tid.get("acct_companies", []),
           "opps": sec_rows_by_tid.get("acct_opps", [])}
    cell = sec_rows_by_tid[tid][row]["cells"][col]
    ev = PS.correction_payload(cell["id"], value, None, PG.cell_index(sec))
    ev["at"] = "2026-12-01T00:00:00Z"
    return {ev["slot"]: ev}


def _asec(rows):
    return {"people": rows.get("acct_people", []), "companies": rows.get("acct_companies", []),
            "opps": rows.get("acct_opps", [])}


def test_r2_item3_the_correction_still_applies_after_the_organisation_arrives():
    old = _merge(_ar("acct_people", 1, name="Sam Rowe"))
    corr = _correction(old, "acct_people", "role", "Director")
    assert next(iter(corr.values()))["identity"] == {"t": "acct_people", "n": "samrowe", "s": ""}
    new = _merge(_ar("acct_people", 1, name="Sam Rowe"),
                 _ar("acct_people", 2, name="Sam Rowe", organisation="Alder Foods"))
    asec = _asec(new)
    rest, unplaced = AC.apply_identity_corrections(asec, corr)
    assert rest == {} and unplaced["acct_people"] == 0
    assert AC.derive(asec)["people"][0]["role"] == "Director"                 # the corrected value SHOWS


def test_r3_item2_an_opportunity_correction_stays_with_its_company():
    old = _merge(_ar("acct_opps", 1, name="Readout", company="Alder Foods", stage="idea"))
    corr = _correction(old, "acct_opps", "stage", "won")
    new = _merge(_ar("acct_opps", 1, name="Readout", company="Alder Foods", stage="idea"),
                 _ar("acct_opps", 2, name="Readout", company="Birch Health", stage="idea"))
    asec = _asec(new)
    assert len(asec["opps"]) == 2 and asec["opps"][0]["id"] != "ao:readout"      # the keys changed under it
    rest, unplaced = AC.apply_identity_corrections(asec, corr)
    got = {o["company"]: o["stage"] for o in AC.derive(asec)["opportunities"]}
    assert got == {"Alder Foods": "won", "Birch Health": "idea"} and unplaced["acct_opps"] == 0


def test_r3_item2_a_person_correction_never_lands_on_another_organisations_person():
    old = _merge(_ar("acct_people", 1, name="Sam Rowe", organisation="Alder Foods", sentiment="positive",
                     sentiment_as_written="very warm"))
    corr = _correction(old, "acct_people", "sentiment", "negative")
    new = _merge(_ar("acct_people", 1, name="Sam Rowe", organisation="Birch Health", sentiment="positive",
                     sentiment_as_written="very warm"))
    asec = _asec(new)
    rest, unplaced = AC.apply_identity_corrections(asec, corr)
    assert unplaced["acct_people"] == 1
    asec["unplaced"] = unplaced                      # (build.present hands the count to the read half)
    d = AC.derive(asec)
    assert d["people"][0]["sentiment"]["value"] == "positive" and d["unplaced"]["acct_people"] == 1
    tabs = AC.default_tabs(d, {})
    assert _blocks_of(tabs, "people_tree")["data"]["unplaced_corrections"] == 1


def test_r3_item2_the_blank_organisation_rules_and_old_style_corrections():
    old = _merge(_ar("acct_people", 1, name="Sam Rowe", organisation="Alder Foods"))
    corr = _correction(old, "acct_people", "role", "Director")
    only_blank = _asec(_merge(_ar("acct_people", 1, name="Sam Rowe")))          # the row names no organisation, one row
    AC.apply_identity_corrections(only_blank, corr)
    assert AC.derive(only_blank)["people"][0]["role"] == "Director"
    two = _asec(_merge(_ar("acct_people", 1, name="Sam Rowe"), _ar("acct_people", 2, name="Sam Rowe", organisation="Birch Health"),
                       _ar("acct_people", 3, name="Sam Rowe", organisation="Cedar Works")))
    _rest, unplaced = AC.apply_identity_corrections(two, corr)
    assert unplaced["acct_people"] == 1                                         # several rows, none Alder: not placed
    legacy = {k: {kk: vv for kk, vv in v.items() if kk != "identity"} for k, v in corr.items()}
    rest, unplaced = AC.apply_identity_corrections(_asec(old), legacy)
    assert rest == legacy and unplaced["acct_people"] == 0                      # old style: left for the slot match


def _blocks_of(tabs, kind):
    return next(b for t in tabs for b in t["blocks"] if b["kind"] == kind)


def test_r3_item2_end_to_end_a_second_row_of_the_same_name_keeps_the_correction(acct):
    S = acct["S"]  # noqa: F811
    opp = next(o for o in _block(acct["ov"], "account_opps")["data"]["items"] if o["name"] == "Alder data platform review")
    PS.correct(S, opp["cells"]["stage"]["id"], "won")
    line = "Opportunity: Alder data platform review for Birch Health, stage idea."
    S.ingest_document(CONTACTS, CONTACTS_TEXT + "\n" + line + "\n", source=CONTACTS)       # a new version of a key document
    script = {**SCRIPT, CONTACTS: SCRIPT[CONTACTS] + [_t("acct_opps", line, name="Alder data platform review",
                                                          company="Birch Health", stage="idea")]}
    ov = BD.build(S, caller=Fake(script=script))
    items = [o for o in _block(ov, "account_opps")["data"]["items"] if o["name"] == "Alder data platform review"]
    assert {o["company"]: o["stage"] for o in items} == {"Alder Foods": "won", "Birch Health": "idea"}


def test_r3_item1_turning_reading_off_rewrites_the_saved_session_text(acct, monkeypatch):
    import os
    from canongraph import reading
    S = acct["S"]  # noqa: F811
    _saved_account(S, monkeypatch)
    d = os.path.dirname(os.path.abspath(S._store().db_path))
    V.refresh_text(S)
    assert "Marta Quill" in V.read_text(d) or "Priya Nandan" in V.read_text(d)
    reading.change_settings(S, engine="off")
    saved = V.read_text(d)                                                     # the SAVED text, as the digest prints it
    assert saved and not any(w in saved for w in ("Marta Quill", "Priya Nandan", "Alder Foods", "Account people"))


def test_r3_item3_known_and_our_contact_reach_an_app_only_by_the_people_flag(acct, monkeypatch):
    S = acct["S"]  # noqa: F811
    _saved_account(S, monkeypatch)
    slots = {c["slot"] for c in AG._cells(S).values()}
    assert any(s.endswith("|known") for s in slots)                            # the cell exists on the page ...
    assert not any(f["label"] in ("known", "our_contact") for f in AG.facts(S, limit=500))      # ... never in facts
    assert "chairs the investment committee" not in AG.facts_text(S)
    assert "chairs the investment committee" not in TXM.session_text(V.read(S, build=False))
    got = {p["name"]: p for p in AG.account_people(S)["people"]}["Marta Quill"]
    assert got["known"] == "chairs the investment committee" and got["known_source"] == f"as written in {CONTACTS}"
    marta = _people(acct["ov"])["Marta Quill"]["cells"]["known"]["id"]
    PS.correct(S, marta, "chairs the board")
    got = {p["name"]: p for p in AG.account_people(S)["people"]}["Marta Quill"]
    assert got["known"] == "chairs the board" and got["known_source"] == "set by the person"


def test_r3_item4_people_true_on_a_project_that_is_not_an_account_says_nothing_of_accounts(S, monkeypatch):  # noqa: F811
    C._CACHE.clear()
    _on(S)
    _deal(S)
    V.build_now(S, Fake())
    monkeypatch.setattr(V, "schedule", lambda *a, **k: True)
    tool = _overview_tool(S)
    js = tool(format="json", people=True)
    assert "people" not in js and "people_more" not in js
    assert "People of the account" not in tool(format="text", people=True)

def test_r2_item4_the_minimum_is_checked_after_folding():
    def comp(i, name):
        cells = {c: {"id": f"{i}#{c}", "slot": f"acct_companies|{i}|{c}", "value": "", "source": {}}
                 for c in AC.COMPANY_COLS}
        cells["name"]["value"] = name
        return {"id": "ac:" + i, "key": i, "cells": cells, "sources": []}
    sec = AC.empty_section()
    sec["companies"] = [comp("abc", "Abc Ltd"), comp("birch", "Birch Health Ltd")]
    # "Abc Ltd" is 7 characters but folds (legal form removed) to "abc", under the minimum: no tie
    work = [{"name": "P1", "how": "linked", "status": "active", "subject": "Abc Ltd"},
            {"name": "P2", "how": "linked", "status": "active", "subject": "Birch Health Ltd"}]
    got = {w["name"]: w for w in AC.derive(sec, work)["work"]}
    assert got["P1"]["company_id"] is None and got["P2"]["company"] == "Birch Health Ltd"


def test_r2_item5_check_target_alone(acct, monkeypatch):
    S = acct["S"]  # noqa: F811
    _saved_account(S, monkeypatch)
    tabs = V.read(S, build=False)["page"]["tabs"]
    role = _people(acct["ov"])["Ines Holm"]["cells"]["role"]
    AG.check_target(S, tabs, {"type": "correct_fact", "fact_id": role["id"], "value": "x"})          # fine
    for fid in (_people(acct["ov"])["Ines Holm"]["cells"]["sentiment"]["id"], "gone#role"):
        with pytest.raises(ValueError):
            AG.check_target(S, tabs, {"type": "correct_fact", "fact_id": fid, "value": "x"})
    with pytest.raises(ValueError, match="another document"):
        AG.check_target(S, tabs, {"type": "correct_fact", "fact_id": role["id"], "value": "x", "doc_id": "nope"})


def test_r2_item5_two_documents_giving_one_cell_two_values_the_first_by_priority_wins():
    keys = [{"doc_id": "d1", "name": "first.md", "priority": 1}, {"doc_id": "d2", "name": "second.md", "priority": 2}]
    recs = {"d2": {"answers": [_ar("acct_people", 1, name="Sam Rowe", role="Director", known="from second")]},
            "d1": {"answers": [_ar("acct_people", 1, name="Sam Rowe", role="Chief Executive")]}}
    row = AC.merge_rows(keys, recs)["acct_people"][0]
    assert row["cells"]["role"]["value"] == "Chief Executive"                    # the higher-priority document's value
    assert row["cells"]["role"]["source"]["document"] == "first.md"
    assert row["cells"]["known"]["value"] == "from second"                       # a blank cell takes the next document's
    assert row["cells"]["known"]["source"]["document"] == "second.md"


# ── review 4 ────────────────────────────────────────────────────────────────────────────────

def test_r4_a_correction_made_on_the_row_with_no_company_stays_on_it_among_rows_of_one_name():
    rows = (_ar("acct_opps", 1, name="Readout", company="Alder Foods", stage="idea"),
            _ar("acct_opps", 2, name="Readout", company="Birch Health", stage="idea"),
            _ar("acct_opps", 3, name="Readout", stage="idea"))
    merged = _merge(*rows)
    blank = next(i for i, r in enumerate(merged["acct_opps"]) if not (r["ident"].get("s") or ""))
    corr = _correction(merged, "acct_opps", "stage", "won", row=blank)
    asec = _asec(_merge(*rows))
    _rest, unplaced = AC.apply_identity_corrections(asec, corr)
    got = {o["company"]: o["stage"] for o in AC.derive(asec)["opportunities"]}
    assert got == {"Alder Foods": "idea", "Birch Health": "idea", "": "won"} and unplaced["acct_opps"] == 0


def test_r4_undo_and_a_new_correction_act_on_the_record_whose_key_has_since_moved(acct):
    S = acct["S"]  # noqa: F811
    name = "Alder data platform review"
    opp = next(o for o in _block(acct["ov"], "account_opps")["data"]["items"] if o["name"] == name)
    PS.correct(S, opp["cells"]["stage"]["id"], "won")
    line = "Opportunity: Alder data platform review for Birch Health, stage idea."
    S.ingest_document(CONTACTS, CONTACTS_TEXT + "\n" + line + "\n", source=CONTACTS)
    script = {**SCRIPT, CONTACTS: SCRIPT[CONTACTS] + [_t("acct_opps", line, name=name, company="Birch Health", stage="idea")]}
    BD.build(S, caller=Fake(script=script))

    def alder():
        ov = BD.build(S, caller=Fake(script=script))
        return next(o for o in _block(ov, "account_opps")["data"]["items"] if o["name"] == name and o["company"] == "Alder Foods")
    cell = alder()["cells"]["stage"]
    assert cell["value"] == "won" and cell["corrected"].get("filed")            # filed under the key it had then
    PS.correct(S, cell["id"], "lost")                                           # a new correction replaces that record
    assert alder()["cells"]["stage"]["value"] == "lost"
    PS.undo_correction(S, alder()["cells"]["stage"]["id"])
    after = alder()["cells"]["stage"]
    assert after["value"] != "won" and after["value"] != "lost" and "corrected" not in after    # back to the document's


def test_r4_the_people_text_says_where_known_and_our_contact_come_from(acct):
    people = [p for p in AC.people_for_apps(acct["ov"]["page"]["tabs"])["people"] if p["known"] or p["our_contact"]]
    assert people                                               # the fixture's plan says something about someone
    text = AC.people_text(acct["ov"]["page"]["tabs"])
    for p in people:
        if p["known"]:
            assert f"known ({p['known_source']}): " in text
        if p["our_contact"]:
            assert f"our contact ({p['our_contact_source']}): " in text


def test_r5_over_rest_undo_and_recorrect_reach_the_record_whose_key_has_moved(acct):
    # review 5 H1: the app's routes index the SAVED page's cells, which never knew where a correction was filed
    from starlette.testclient import TestClient
    S = acct["S"]  # noqa: F811
    name = "Alder data platform review"
    V.build_now(S, Fake(script=SCRIPT))
    c = TestClient(S.build_rest_app())

    def alder():
        items = _block(c.get("/v1/overview").json(), "account_opps")["data"]["items"]
        return next(o for o in items if o["name"] == name and o["company"] == "Alder Foods")
    assert c.post("/v1/overview/correct", json={"fact_id": alder()["cells"]["stage"]["id"], "value": "won"}).status_code == 200
    line = "Opportunity: Alder data platform review for Birch Health, stage idea."
    S.ingest_document(CONTACTS, CONTACTS_TEXT + "\n" + line + "\n", source=CONTACTS)
    script = {**SCRIPT, CONTACTS: SCRIPT[CONTACTS] + [_t("acct_opps", line, name=name, company="Birch Health", stage="idea")]}
    V.build_now(S, Fake(script=script))
    cell = alder()["cells"]["stage"]
    assert cell["value"] == "won" and cell["corrected"]["filed"] != cell["slot"]
    assert c.post("/v1/overview/correct", json={"fact_id": cell["id"], "value": "lost"}).status_code == 200
    assert alder()["cells"]["stage"]["value"] == "lost"
    assert c.post("/v1/overview/correct/undo", json={"fact_id": alder()["cells"]["stage"]["id"]}).status_code == 200
    after = alder()["cells"]["stage"]
    assert after["value"] not in ("won", "lost") and "corrected" not in after
