"""cg213 - Overview accuracy, round 3. Invented data only. Each rule is tested on two differently
worded examples."""
import pytest

from canongraph.overview import factsheet as F, keydocs as K, page as PG

KEYS = [{"doc_id": "a", "name": "A", "priority": 0}, {"doc_id": "b", "name": "B", "priority": 1}]


def _rev(doc, value, period, quote, unit=None, start=0):
    a = {"id": "revenue", "value": value, "period": period, "basis": "actual", "quote": quote, "start": start}
    if unit:
        a["unit"] = unit
    return doc, a


def _merge(*pairs):
    recs = {}
    for doc, a in pairs:
        recs.setdefault(doc, {"answers": []})["answers"].append(a)
    return F.merge("deal", KEYS, recs)["revenue"]


# ── item 1: a restated or previously reported figure is not a second value ─────────────────

def test_restated_old_figure_is_not_a_second_value_example_one():
    f = _merge(_rev("a", "EUR 500m", "FY2025", "Revenue was EUR 500m in FY2025"),
               _rev("b", "EUR 480m", "FY2025", "Revenue FY2025 was previously reported as EUR 480m before restatement", start=5))
    assert f["value"] == "EUR 500m" and f["values"] == [] and f["also"] == []


def test_restated_old_figure_is_not_a_second_value_example_two():
    f = _merge(_rev("a", "USD 12.4m", "2024", "Net sales of USD 12.4m in 2024"),
               _rev("b", "USD 11.9m", "2024", "Net sales for 2024 were restated from USD 11.9m to USD 12.4m", start=3))
    assert f["values"] == [] and f["also"] == []


def test_the_old_side_never_becomes_the_main_value():
    f = _merge(_rev("a", "1,018", "FY2024", "Net sales FY2024 restated from EUR 1,018m to EUR 1,027m", unit="EUR m"),
               _rev("b", "1,027", "FY2024", "Net sales FY2024: EUR 1,027m (restated)", unit="EUR m", start=9))
    assert f["value"] == "1,027"


def test_a_genuine_second_value_is_still_offered():
    f = _merge(_rev("a", "EUR 500m", "FY2025", "Revenue was EUR 500m in FY2025"),
               _rev("b", "EUR 520m", "FY2025", "Revenue for FY2025 came to EUR 520m", start=5))
    assert [v["value"] for v in f["values"]] == ["EUR 520m"]


def test_superseded_reads_the_side():
    assert F.superseded({"value": "880", "quote": "Orders were previously reported as 880 and are now 905"})
    assert not F.superseded({"value": "905", "quote": "Orders were previously reported as 880 and are now 905"})


# ── item 2: the same figure written three ways is one figure ───────────────────────────────

@pytest.mark.parametrize("a,b,c", [
    (("EUR 1,075m", None), ("EUR 1.075bn", None), ("EUR 1 075m", None)),
    (("2,300", "GBP m"), ("GBP 2.3bn", None), ("GBP 2 300m", None))])
def test_three_notations_are_one_figure(a, b, c):
    keys = [{"doc_id": d, "name": d, "priority": i} for i, d in enumerate("abc")]
    recs = {d: {"answers": [{"id": "revenue", "value": v, "unit": u, "period": "FY2025", "basis": "actual",
                              "quote": "q " + v, "start": 0}]} for d, (v, u) in zip("abc", (a, b, c))}
    f = F.merge("deal", keys, recs)["revenue"]
    assert f["values"] == [] and f["also"] == []


def test_a_thousandfold_difference_is_not_merged():
    keys = [{"doc_id": d, "name": d, "priority": i} for i, d in enumerate("ab")]
    recs = {"a": {"answers": [{"id": "revenue", "value": "EUR 1,075m", "period": "FY2025", "basis": "actual", "quote": "x", "start": 0}]},
            "b": {"answers": [{"id": "revenue", "value": "EUR 1,075k", "period": "FY2025", "basis": "actual", "quote": "y", "start": 0}]}}
    f = F.merge("deal", keys, recs)["revenue"]
    assert len(f["values"]) == 1


def test_a_second_value_carries_unit_and_scale():
    f = {"fid": "f1", "value": "EUR 500m", "document": "A", "quote": "q", "start": 0,
         "values": [{"value": "520", "unit": "EUR m", "document": "B", "quote": "q2", "start": 0}]}
    out = PG.fact(f, "revenue")
    assert out["also"][0]["unit"] == "EUR m"


class _Stub:
    def __init__(self, docs):
        self.docs = docs

    def query(self, *a, **k):
        raise RuntimeError("no sql")

    def current_documents(self):
        return self.docs


def _doc(did, text="x " * 400):
    return {"doc_id": did, "source": did, "text": text, "extraction_meta": None}


@pytest.mark.parametrize("old,new", [("Linden Financial Model v2.xlsx", "Linden Financial Model v3.xlsx"),
                                     ("Cedar business plan 2025.xlsx", "Cedar business plan 2026.xlsx")])
def test_an_older_version_is_never_a_key_document(monkeypatch, old, new):
    st = _Stub([_doc(old, "y " * 900), _doc(new)])          # the older one is the larger
    monkeypatch.setattr(K, "older_documents", lambda store: [old])
    got = K.choose(st)
    names = [k["name"] for k in got["key"]]
    assert new in names and old not in names
    assert [k["role"] for k in got["key"] if k["name"] == new] == ["financial_model"]


# ── item 3: the one line always exists ─────────────────────────────────────────────────────

import json

from canongraph.overview import summary as SM


class _Spend:
    model = "sonnet"

    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def ask(self, prompt, docs, n):
        self.prompts.append(prompt)
        if not self.replies:
            raise F.Stop("no more")
        return self.replies.pop(0)


def _facts(name, what, rev, period):
    base = {"quote": "q", "doc_id": "d1", "kind": "text", "start": 0}
    return {"company_name": {**base, "label": "Company", "value": name, "fid": "f_a", "quote": f"{name} is a company"},
            "what_it_does": {**base, "label": "What it does", "value": what, "fid": "f_b", "quote": what},
            "revenue": {**base, "label": "Revenue", "kind": "number", "value": rev, "period": period, "fid": "f_c",
                        "quote": f"Revenue in {period} was {rev}"}}


def _run(monkeypatch, spend, facts):
    monkeypatch.setattr(SM.F, "store_of", lambda S: object())
    monkeypatch.setattr(SM, "stored", lambda store, ver: None)
    monkeypatch.setattr(SM.F, "write", lambda *a, **k: True)
    return SM.write(None, spend, facts)


LONG = json.dumps({"sentences": [{"text": "x" * 200, "facts": ["f1"]}]})


@pytest.mark.parametrize("name,what,rev,period,expect", [
    ("Maple Valves GmbH", "makes industrial valves", "EUR 310m", "FY2025", "Maple Valves GmbH makes industrial valves, EUR 310m in 2025"),
    ("Nordic Tea Co", "sells loose-leaf tea online", "GBP 8.2m", "2024", "Nordic Tea Co sells loose-leaf tea online, GBP 8.2m in 2024")])
def test_a_too_long_sentence_is_asked_once_more_then_composed_by_rule(monkeypatch, name, what, rev, period, expect):
    spend = _Spend([LONG, LONG])
    out = _run(monkeypatch, spend, _facts(name, what, rev, period))
    assert len(spend.prompts) == 2 and "AT MOST" in spend.prompts[1]
    assert out["sentences"][0]["text"] == expect
    assert out["sentences"][0]["facts"] == ["f_a", "f_c", "f_b"] or set(out["sentences"][0]["facts"]) == {"f_a", "f_b", "f_c"}


def test_the_shorter_second_ask_is_used_when_it_passes(monkeypatch):
    short = json.dumps({"sentences": [{"text": "Maple Valves makes valves", "facts": ["f1", "f2"]}]})
    spend = _Spend([LONG, short])
    out = _run(monkeypatch, spend, _facts("Maple Valves GmbH", "makes industrial valves", "EUR 310m", "FY2025"))
    assert len(spend.prompts) == 2 and out["sentences"][0]["text"] == "Maple Valves makes valves"


def test_the_rule_line_stays_within_the_limit_and_never_invents(monkeypatch):
    spend = _Spend([LONG, LONG])
    what = "designs and manufactures " + "highly specialised hydraulic components " * 8
    out = _run(monkeypatch, spend, _facts("Maple Valves GmbH", what.strip(), "EUR 310m", "FY2025"))
    t = out["sentences"][0]["text"]
    assert len(t) <= 160 and t.endswith("EUR 310m in 2025") and t.startswith("Maple Valves GmbH designs")


def test_a_stopped_build_still_gets_the_rule_line(monkeypatch):
    out = _run(monkeypatch, _Spend([]), _facts("Nordic Tea Co", "sells tea", "GBP 8.2m", "2024"))
    assert out["sentences"] and out["sentences"][0]["text"].startswith("Nordic Tea Co sells tea")


# ── item 4: a site is counted once ─────────────────────────────────────────────────────────

def _found(city, iso, country, lat, lon, named):
    site = {"city": city, "iso": iso, "country": country, "lat": lat, "lon": lon, "rows": 5, "tables": 1,
            "sources": [{"document": "apps.xlsx", "doc_id": "d", "sheet": "S", "cell": "B2", "value": city}]}
    nm = {"name": named, "iso": iso, "country": country, "lat": lat, "lon": lon, "rows": 3, "tables": 2,
          "placed_by": "name", "sources": [{"document": "apps.xlsx", "doc_id": "d", "sheet": "S", "cell": "C2", "value": named}]}
    return {"sites": [site], "named": [nm]}


@pytest.mark.parametrize("city,iso,country,lat,lon,named", [
    ("Graz", "at", "Austria", 47.07, 15.44, "Graz Technikum"),
    ("Lyon", "fr", "France", 45.76, 4.84, "Usine de Lyon Nord")])
def test_a_named_site_containing_a_placed_city_is_that_site(city, iso, country, lat, lon, named):
    out = PG.locations([], _found(city, iso, country, lat, lon, named))
    assert len(out) == 1 and out[0]["name"] == city and out[0]["label"] == named
    assert out[0]["rows"] == 8
    tile = PG.site_tile(out, PG.location_more(out, None))
    assert tile["value"] == "1"


def test_a_named_site_without_a_placed_city_stays_apart():
    f = _found("Graz", "at", "Austria", 47.07, 15.44, "Delta Hall")
    f["named"][0]["support"] = None
    out = PG.locations([], f)
    assert len(out) == 2


def test_the_same_city_name_in_another_country_is_not_merged():
    out = PG.locations([], _found("Valencia", "es", "Spain", 39.47, -0.38, "Valencia Depot"))
    f = _found("Valencia", "es", "Spain", 39.47, -0.38, "Valencia Depot")
    f["named"][0].update(iso="ve", country="Venezuela", lat=10.16, lon=-68.0)
    assert len(PG.locations([], f)) == 2 and len(out) == 1


# ── item 6: customers are named parties ────────────────────────────────────────────────────

@pytest.mark.parametrize("name,quote,seg", [
    ("Machine builders", "Machine builders increasingly ask suppliers for integrated packages.", True),
    ("Rental fleets", "Rental fleets are an important end market for standard valves.", True),
    ("the public sector", "Sales to the public sector grew in 2025.", True),
    ("Food retailers", "We supply food retailers across the region.", True),
    ("Marlow Machinery GmbH", "Marlow Machinery GmbH accounts for 14.2% of net sales.", False),
    ("Siemens", "Siemens accounts for 9% of net sales.", False),
    ("Atlas Utilities", "Atlas Utilities | 8.0 | Framework agreement", False),
    ("Public Sector", "Public Sector | 12%", True),
])
def test_a_customer_must_be_a_name_not_a_segment(name, quote, seg):
    assert F.is_segment(name, quote) is seg


def test_segments_go_to_their_own_list_and_are_not_customers():
    recs = {"a": {"answers": [
        {"id": "t_customers", "fields": {"name": "Marlow Machinery GmbH", "share": "14"}, "quote": "Marlow Machinery GmbH 14%", "start": 0},
        {"id": "t_customers", "fields": {"name": "Rental fleets"}, "quote": "Rental fleets are an end market", "start": 40},
        {"id": "t_customers", "fields": {"name": "Hartmann Foods"}, "quote": "Hartmann Foods buys more", "start": 80}]}}
    t = F.merge_tables(KEYS[:1], recs)
    assert [r["fields"]["name"] for r in t["t_customers"]] == ["Marlow Machinery GmbH", "Hartmann Foods"]
    assert [r["fields"]["name"] for r in t["customer_segments"]] == ["Rental fleets"]
    assert PG.customer_segments(t["customer_segments"])[0]["name"] == "Rental fleets"


# ── item 7: deal facts that keep their own words ───────────────────────────────────────────

def _check_deal(value, quote, full=None):
    full = full or ("Background. " + quote + " More text follows here.")
    reply = json.dumps({"answers": [{"id": "deal_type", "value": value, "quote": quote}]})
    from canongraph.overview import questions as Q
    got, drops = F.check(reply, Q.by_id("deal"), full)
    return got, drops


@pytest.mark.parametrize("value,quote,expect", [
    ("carve-out", "The transaction is a carve-out of the Valves division from its parent.", "carve-out"),
    ("Carve-out of the Valves division", "The transaction is a carve out of the Valves division.", "carve-out"),
    ("sale", "The shareholders are conducting a divestment of the business.", "sale"),
    ("minority stake", "The investor will take a minority position of 30 percent in the company.", "minority stake"),
    ("refinancing", "The group is seeking a refinancing of its term loans.", "refinancing"),
])
def test_the_transaction_type_passes_on_the_word_or_a_synonym(value, quote, expect):
    got, drops = _check_deal(value, quote)
    assert [a["value"] for a in got] == [expect] and not drops


@pytest.mark.parametrize("value,quote", [
    ("merger", "The shareholders are conducting a sale of the business."),
    ("other", "The process is run by the seller."),
    ("carve-out of Valves", "Valves is a business of the group.")])
def test_a_type_the_quote_does_not_state_is_dropped(value, quote):
    got, drops = _check_deal(value, quote)
    assert got == [] and drops["value_not_in_quote"] == 1


def test_the_prompt_carries_the_closed_list_and_the_version_moved_once():
    from canongraph.overview import questions as Q
    ask = Q.by_id("deal")["deal_type"]["ask"]
    for w in ("sale", "carve-out", "minority stake", "merger", "refinancing", "IPO", "other"):
        assert w in ask
    assert F.PROMPT_VERSION == 7 and F.PREVIOUS_PROMPTS == (6, 5, 4, 3, 2)       # cg242 moved it once more


@pytest.mark.parametrize("rows,expect", [
    (["Hawthorn LLP", "Hawthorn LLP (legal counsel to the seller)", "Hawthorn LLP - legal contact", "Legal adviser: Hawthorn LLP"],
     ["Hawthorn LLP (legal counsel to the seller)"]),
    (["Calder Bank - financial adviser", "Calder Bank", "Mercer Tax LLP"], ["Calder Bank - financial adviser", "Mercer Tax LLP"])])
def test_an_adviser_is_listed_once_with_its_role(rows, expect):
    recs = {"a": {"answers": [{"id": "advisers", "value": v, "quote": v, "start": i * 10} for i, v in enumerate(rows)]}}
    items = F.merge("deal", KEYS[:1], recs)["advisers"]["items"]
    assert [i["value"] for i in items] == expect


# ── item 8: fourteen people are fourteen ───────────────────────────────────────────────────

from canongraph.overview import people as PE


@pytest.mark.parametrize("roles", [
    ["Plant clerk", "Head of Sales", "Chief Financial Officer", "Analyst", "Managing Director Finance", "CTO"],
    ["Engineer", "Director of Operations", "President", "Buyer", "Group head of IT", "Chief Legal Officer"]])
def test_people_are_ordered_by_seniority_then_first_appearance(roles):
    facts = {"key_people": {"kind": "people", "items": [{"name": f"Person {i}", "role": r, "value": f"Person {i}",
                                                          "document": "d", "doc_id": "d", "quote": "q"} for i, r in enumerate(roles)]}}
    got = PE.key_people(object(), facts, with_calls=False)
    tiers = [PE.seniority(p["role"]) for p in got]
    assert tiers == sorted(tiers)
    same = [p["name"] for p in got if PE.seniority(p["role"]) == tiers[0]]
    assert same == sorted(same, key=lambda n: int(n.split()[-1]))     # first appearance within a tier


def test_thirty_people_are_kept_and_the_thirty_first_is_not():
    facts = {"key_people": {"kind": "people", "items": [{"name": f"Zed Name{i}x", "role": "Analyst", "value": f"Zed Name{i}x", "quote": "q"} for i in range(34)]}}
    assert len(PE.key_people(object(), facts, with_calls=False)) == 30 == PE.MAX_PEOPLE


# ── item 9: small lists without duplicates ─────────────────────────────────────────────────

from canongraph.overview import timeline as TL


def test_a_country_written_two_ways_is_one_name():
    found = {"sites": [
        {"city": "Brno", "iso": "cz", "country": "Czechia", "lat": 49.19, "lon": 16.61, "rows": 2, "tables": 1, "sources": []},
        {"city": "Ostrava", "iso": "cz", "country": "Czechia", "lat": 49.83, "lon": 18.28, "rows": 2, "tables": 1, "sources": []}]}
    rows = [{"fid": "f1", "fields": {"city": "Prague", "country": "Czech Republic"}, "quote": "q", "document": "d", "doc_id": "d"}]
    out = PG.locations(rows, found)
    assert len({s["country"] for s in out}) == 1 and len(out) == 3
    rows = [{"fid": "f2", "fields": {"city": "Lyon", "country": "France"}, "quote": "q", "document": "d", "doc_id": "d"},
            {"fid": "f3", "fields": {"city": "Nantes", "country": "FR"}, "quote": "q", "document": "d", "doc_id": "d"}]
    assert len({s["country"] for s in PG.locations(rows, None)}) == 1


@pytest.mark.parametrize("a,b,same", [
    ("Management presentation day", "Management presentations", True),
    ("Bid deadline", "Final bid deadline", True),
    ("Signing", "Closing", False),
    ("Data room opens", "Data room closes", False)])
def test_two_labels_of_one_day_are_one_step_when_they_differ_by_a_plural_or_one_word(a, b, same):
    assert TL.same_step(a, b) is same


def test_a_date_stated_twice_is_one_timeline_item():
    facts = {"process_dates": {"items": [
        {"value": "Bid deadline", "date": "14 May 2026", "document": "A", "doc_id": "a", "fid": "f1"},
        {"value": "Final bid deadline", "date": "2026-05-14", "document": "B", "doc_id": "b", "fid": "f2"},
        {"value": "Signing", "date": "2026-06-30", "document": "A", "doc_id": "a", "fid": "f3"},
        {"value": "Closing", "date": "2026-06-30", "document": "A", "doc_id": "a", "fid": "f4"}]}}
    got = TL.items(facts)
    # cg225: of one step said twice, the label that says more stays
    assert [x["what"] for x in got] == ["Final bid deadline", "Signing", "Closing"]


@pytest.mark.parametrize("rows,n", [
    ([("IT team", "212", "2025"), ("IT organisation", "212", "2025"), ("Finance", "40", "2025")], 2),
    ([("Sales team", "30", "2025"), ("Sales department", "30", "2025"), ("Marketing team", "30", "2025")], 2),
    ([("IT Operations", "12", "2025"), ("IT Security", "12", "2025")], 2),
    ([("IT team", "212", "2025"), ("IT organisation", "212", "2024")], 2),
    ([("IT team", "212", "2025"), ("IT organisation", "215", "2025")], 2)])
def test_one_unit_under_two_labels_is_one_row(rows, n):
    recs = {"a": {"answers": [{"id": "t_team", "fields": {"label": l, "count": c, "period": p}, "quote": f"{l} {c}", "start": i * 20}
                              for i, (l, c, p) in enumerate(rows)]}}
    assert len(F.merge_tables(KEYS[:1], recs)["t_team"]) == n


# ── item 10: every document is classed ─────────────────────────────────────────────────────

from canongraph.overview import subject as SJ


def _reg(name, head):
    return {"doc_id": name, "name": name, "head": head}


@pytest.mark.parametrize("subject,other_doc,other_head,expect_other", [
    ("Maple Valves GmbH", "Cedar Freight Technology Review.docx",
     "Cedar Freight - Technology Review\nCedar Freight runs its yards on a single TMS.\nCedar Freight has 9 depots.\nThe Cedar Freight board approved it.\nCedar Freight again.", "Cedar Freight"),
    ("Nordic Tea Co", "dune analytics market study.pdf",
     "Dune Analytics AG Market Study\nDune Analytics AG sells data.\nDune Analytics AG grew 8% in 2025.\nSee Dune Analytics AG for details.\nDune Analytics AG.", "Dune Analytics AG")])
def test_a_document_about_another_company_is_classed_without_being_a_key_document(subject, other_doc, other_head, expect_other):
    reg = [_reg(f"{subject} information memorandum.docx", f"{subject} information memorandum\n{subject} makes things.\n" * 3),
           _reg(other_doc, other_head), _reg("Process letter.docx", "Process letter\nBids are due in May.")]
    ctx = SJ.analyse(reg, {}, {"name": subject}, {}, "")
    assert ctx.kind(other_doc) == "other" and ctx.about[other_doc]["company"] == expect_other
    assert ctx.kind("Process letter.docx") == "unknown"
    assert ctx.other_ids() == {other_doc}


def test_a_document_naming_both_companies_in_its_title_stays_the_subjects():
    subject = "Maple Valves GmbH"
    reg = [_reg("Benchmark Maple vs Cedar.pptx", "Benchmark: Maple Valves and Cedar Freight\nCedar Freight x3 Cedar Freight Cedar Freight\nMaple Valves"),
           _reg("Cedar Freight Technology Review.docx", "Cedar Freight - Technology Review\nCedar Freight a\nCedar Freight b\nCedar Freight c\nCedar Freight d")]
    ctx = SJ.analyse(reg, {}, {"name": subject}, {}, "")
    assert ctx.kind("Benchmark Maple vs Cedar.pptx") != "other"
    assert ctx.kind("Cedar Freight Technology Review.docx") == "other"


def test_a_plain_document_that_never_names_the_subject_is_not_set_aside_by_ordinary_words():
    reg = [_reg("Maple Valves GmbH memo.docx", "Maple Valves GmbH memo\nMaple Valves GmbH\nMaple Valves GmbH"),
           _reg("Status Report.docx", "Status Report\nStatus Report of the work. Status Report again. Status Report third.")]
    ctx = SJ.analyse(reg, {}, {"name": "Maple Valves GmbH"}, {}, "")
    assert ctx.kind("Status Report.docx") == "unknown"


# ── found by the real run: one answer holding three advisers; a statement heading taken as a product ──

def test_one_answer_listing_several_advisers_is_one_entry_per_firm():
    recs = {"a": {"answers": [
        {"id": "advisers", "value": "Sorrel Partners (sell-side adviser); Hawthorn LLP (legal adviser); Rowan Advisory (financial adviser)",
         "quote": "Sorrel Partners (sell-side adviser); Hawthorn LLP (legal adviser); Rowan Advisory (financial adviser)", "start": 0},
        {"id": "advisers", "value": "Hawthorn LLP", "quote": "Hawthorn LLP is our contact", "start": 200}]}}
    items = F.merge("deal", KEYS[:1], recs)["advisers"]["items"]
    assert [i["value"] for i in items] == ["Sorrel Partners (sell-side adviser)", "Hawthorn LLP (legal adviser)", "Rowan Advisory (financial adviser)"]


@pytest.mark.parametrize("quote,fields,kept", [
    ("Segment P&L - Pumps (EUR m)", {"name": "Pumps"}, False),
    ("Income statement by segment - Retail (USD m)", {"name": "Retail"}, False),
    ("Pumps | 34% | mobile hydraulics", {"name": "Pumps", "share": "34", "detail": "mobile hydraulics"}, True),
    ("Segment: Valves | 40%", {"name": "Valves", "share": "40"}, True)])
def test_a_statement_heading_is_not_a_product_line(quote, fields, kept):
    t = F.merge_tables(KEYS[:1], {"a": {"answers": [{"id": "t_products", "fields": fields, "quote": quote, "start": 0}]}})
    assert bool(t.get("t_products")) is kept
