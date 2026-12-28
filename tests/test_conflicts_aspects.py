"""Conflicts (2.8): the aspect model — only like is compared with like (conflicts/aspects.py).

Every company, product and number here is fictional."""
import pytest

from canongraph.conflicts import aspects as AS
from canongraph.conflicts import claims as C
from canongraph.conflicts import measures as M
from canongraph.conflicts import service


def _nums(s):
    return [n[2]["text"] for n in C._numbers(s)]


# ── junk numbers ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sentence", [
    "5.4 Data Retention and Backups",       # outline / section number
    "4 No automated backups",                               # a list / row number
    "PRIORITY 1: New Regional Accounts",                      # a list label / rank
    "Certified to ISO 9001 Rev 4 and toolkit v2.1.0", # reference / version numbers
    "Upgrade to SAML 2.0 for sign-in",          # a version number
    "Units running X9QR systems",                           # a digit inside an identifier
    "client data handling is in the annex (see [K.4.1])",  # a reference id
    "Review held 2026-03-14",                              # a date fragment
    "see page 12 and clause 4",                              # page / clause numbers
])
def test_junk_numbers_are_not_quantities(sentence):
    """DELIBERATE-BREAK (applied, failed, restored): _numbers without the junk_number filter —
    every sentence here yielded a number."""
    assert _nums(sentence) == [], sentence


@pytest.mark.parametrize("sentence,want", [
    ("Acme Corp reported ARR of $38.4M.", ["$38.4M"]),
    ("Corvid Logistics operates a fleet of about 1,200 trucks.", ["about 1,200"]),
    ("Orbis Analytics serves 2,400+ clients.", ["2,400"]),
    ("Same-store sales growth was 4% for the year.", ["4%"]),
    ("It is run by a squad of 6–12 developers.", ["6–12"]),
])
def test_real_quantities_survive(sentence, want):
    assert _nums(sentence) == want


def test_a_range_is_one_value_that_agrees_with_anything_inside_it():
    from canongraph.conflicts import normalize as N
    rng = C._numbers("a squad of 6–12 developers")[0][2]
    assert (rng["low"], rng["qualifier"]) == (5.5, "range")
    assert N.numbers_agree(rng, N.parse_number("9")) == (True, "within the stated range")


# ── units ────────────────────────────────────────────────────────────────────────────────────

def test_a_number_that_counts_another_noun_is_not_this_measure():
    s = "Rival - 640k churn - 4 clients"
    end = s.index("4 clients") + 1
    assert AS.counted_noun(s, end) == "clients"
    assert not AS.noun_is_measure("clients", "churn", ["churn", "attrition"])
    assert AS.noun_is_measure("trucks", "fleet", ["trucks", "vehicles", "fleet"])
    assert AS.noun_is_measure("restaurants", "restaurant_count", ["restaurant count"])
    # a number with a currency or a magnitude counts nothing ("$48M reflects …")
    assert AS.counted_noun("$48M reflects demand", 4, {"currency": "USD", "text": "$48M"}) \
        is None


@pytest.mark.parametrize("a,b,ok", [
    ("count", "amount", False), ("count", "currency", False), ("duration", "number", False),
    ("percent", "number", False), ("currency", "amount", True), ("count", "number", True),
    ("currency", "number", True), ("quantity:gwh", "number", True),
    ("quantity:gwh", "quantity:mw", False),
])
def test_unit_compatibility(a, b, ok):
    assert AS.units_compatible(a, b)[0] is ok


def test_text_units():
    assert AS.text_unit({"text": "30K"}, "deal", False, None) == "amount"
    assert AS.text_unit({"text": "14"}, "deal", True, None) == "count"
    assert AS.text_unit({"text": "6"}, "security", False, "duration") == "duration"
    assert AS.text_unit({"text": "340"}, "headcount", False, None) == "count"
    assert AS.after_unit("for the last 9 months", 15)[0] == "duration"
    assert AS.after_unit("capacity is 4 GWh", 13) == ("quantity:gwh", "GWh")


# ── derived measures bind tightly ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sentence,surface,bound", [
    ("Routewise closed deals on 30K and 65K", "deals", False),
    ("Routewise has closed 12 deals so far", "deals", True),
    ("The restaurant count was 64 at the end of 2025.", "restaurant count", True),
    ("Net debt stood at $120M at year end.", "net debt", True),
    ("Providing security across 40+ cloud regions", "security", False),
])
def test_derived_measures_take_only_a_bound_number(sentence, surface, bound):
    n = C._numbers(sentence)[0]
    sa = sentence.lower().index(surface)
    assert AS.bound(sentence, sa, sa + len(surface), n[0], n[1]) is bound


# ── measures ─────────────────────────────────────────────────────────────────────────────────

class _Fake:
    s = None

    def __init__(self):
        self.docs, self.names, self.types = {}, {}, {}


def test_a_qualified_lexicon_surface_is_a_different_measure():
    """"Won ARR", "renewal ARR", "ARR churned" are not ARR; "Total ARR" is.

    DELIBERATE-BREAK (applied, failed, restored): the old lexicon_key (any one extra word folds
    into the lexicon key) — "won arr" mapped to arr."""
    m = M.Measures(_Fake())
    assert m.lexicon_key("won arr") is None
    assert m.lexicon_key("arr churned") is None
    assert m.lexicon_key("total arr") == "arr"
    m.add("Won ARR ($)", "table")
    # cg49: the measure dictionary names it (one key with the tables' figures)
    assert m.aspect_in("Won ARR ($)")[0] == "closed_won_arr"
    assert m.aspect_in("ARR ($)")[0] == "arr"


@pytest.mark.parametrize("header,ctype,unit", [
    ("Resilience", "INTEGER", None), ("Hiring", "INTEGER", None), ("Readiness", "INTEGER", None),
    ("Deals", "INTEGER", "count"), ("# Opps", "INTEGER", "count"),
    ("ARR ($m)", "REAL", "currency"), ("Order backlog ($m)", "INTEGER", "currency"),
    ("Win Prob", "REAL", "ratio"), ("Avg Days", "REAL", "duration"),
    ("arr_usd", "INTEGER", "currency"), ("Total Amount ($)", "REAL", "currency"),
])
def test_column_headings_that_are_measures(header, ctype, unit):
    assert AS.header_measure(header, ctype)[0] == unit


def test_a_repeating_first_column_is_a_grouping_not_the_rows_entity():
    """DELIBERATE-BREAK (applied, failed, restored): row_key_column returning the first text
    column regardless — the Segment column was taken as each row's entity."""
    cols = [{"name": "segment", "label": "Segment"}, {"name": "opp", "label": "Opportunity"}]
    rows = [{"segment": "Marine", "opp": f"Deal {i}"} for i in range(6)]
    col, why = AS.row_key_column(cols, rows)
    assert col is None and "grouping" in why
    keyed = [{"segment": f"Segment {i}", "opp": "x"} for i in range(6)]
    assert AS.row_key_column(cols, keyed)[0]["name"] == "segment"


# ── end to end ───────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("a", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("a")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for n in ("Orbis Analytics", "Routewise", "Marine Unit")])
    yield Srv
    Srv._reset_backend()


def _found(S):
    return service.index(S)["conflicts"]


def test_a_summary_count_cell_is_never_compared_with_deal_prices(S, tmp_path):
    """The 2.7 false update: "closed deals on 30K" (an amount) vs "Routewise — Deals: 17" (a count).

    DELIBERATE-BREAK (applied, failed, restored): pairs() without the units_compatible check AND
    mine_text without the tight binding for derived measures — 30K vs 17 was paired."""
    (tmp_path / "p.csv").write_text("product,Deals,Total Amount ($)\nRoutewise,17,1250000\n")
    S.ingest_file(str(tmp_path / "p.csv"))
    S.ingest_document("n.md", "# Orbis Analytics sales notes, June 2026\n\nRoutewise pricing is "
                      "acceptable, with closed deals on 30K and 65K.", source="n.md")
    S.ingest_document("m.md", "# Orbis Analytics update, June 2026\n\nRoutewise has closed 12 "
                      "deals so far.", source="m.md")
    got = [c for c in _found(S) if c["entity"] == "Routewise"]
    vals = sorted(tuple(sorted(sd["value"] for sd in c["sides"])) for c in got)
    assert ("12", "17") in vals, got
    assert not [v for v in vals if "30K" in v or "65K" in v], got
    c = next(c for c in got if tuple(sorted(sd["value"] for sd in c["sides"])) == ("12", "17"))
    assert c["compares"].startswith("Routewise · deal · a count"), c["compares"]


def test_per_item_cells_under_a_grouping_column_are_not_the_groups_figures(S, tmp_path):
    (tmp_path / "raw.csv").write_text(
        "Segment,Opportunity Name,ARR ($)\n" + "".join(
            f"Marine Unit,Deal {i},{1000 * (i + 1)}\n" for i in range(5)))
    S.ingest_file(str(tmp_path / "raw.csv"))
    S.ingest_document("u.md", "# Marine Unit review, June 2026\n\nMarine Unit has an ARR of "
                      "$4.2M.", source="u.md")
    assert not [c for c in _found(S) if c["entity"] == "Marine Unit"]


def test_outline_and_reference_numbers_never_become_claims(S):
    """The 2.7 false update: "(see [K.4.1])" read as a customer count vs "2,400+ clients"."""
    S.ingest_document("a.md", "# Orbis Analytics profile, June 2026\n\nOrbis Analytics serves "
                      "2,400+ clients.", source="a.md")
    S.ingest_document("b.md", "# Orbis Analytics legal review, June 2021\n\n5.4 Data "
                      "Retention. Client data handling is described in the annex (see "
                      "[K.4.1]). Orbis Analytics keeps an access log for the last 9 months.",
                      source="b.md")
    assert not _found(S)


def test_an_extracted_value_must_come_from_a_sentence_that_names_its_entity(S):
    """An extractor's "ARR = 0" from a filter rule that never names the company is not a claim
    about the company.

    DELIBERATE-BREAK (applied, failed, restored): mine_facts without the _names check — the
    rule's 0 was compared with the company's $38.4M."""
    S.ingest_document("r.md", "# Pipeline rules, June 2026\n\nRule: flag rows where ARR = 0, "
                      "Amount = 0.", source="r.md")
    S.ingest_document("p.md", "# Orbis Analytics profile, June 2026\n\nOrbis Analytics has an "
                      "ARR of $38.4M.", source="p.md")
    store = S._store()
    for doc, quote, val in (("r.md", "ARR = 0", "0"), ("p.md", "ARR of $38.4M", "$38.4M")):
        text = store.get_document(doc)["text"]
        a = text.index(quote)
        chunk = next(c for c in store.document_chunks_all() if c["doc_id"] == doc)
        S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "organization",
                          "entity_key": "Orbis Analytics",
                          "properties": {"name": "Orbis Analytics", "arr": val}},
                  evidence=[{"chunk_id": chunk["chunk_id"], "doc_id": doc, "char_start": a,
                             "char_end": a + len(quote)}])
    vals = [sorted(sd["value"] for sd in c["sides"]) for c in _found(S)]
    assert not [v for v in vals if "0" in v], vals


def test_a_breakdown_line_belongs_to_its_label_not_the_document_subject():
    assert AS.breakdown_label("Rival - 4 clients", 15) == "Rival"
    assert AS.breakdown_label("Pricing: 90k churn", 14) == "Pricing"
    assert AS.breakdown_label("Revenue: $30M", 0) is None
    assert AS.breakdown_label("The company has 4 clients", 18) is None


def test_shares_of_different_wholes_are_not_paired():
    """"30% of bookings" and "80% of tickets" are different measures, not one measure in two scopes.

    DELIBERATE-BREAK (applied, failed, restored): pairs() without the share_of check — the two
    shares were paired (different_scope)."""
    from canongraph.conflicts import detect as D

    def cl(i, doc, whole):
        return {"id": f"c{i}", "entity_id": "e", "aspect": "share", "doc_id": doc,
                "char_start": 0, "source_kind": "text", "vtype": "number", "unit": "percent",
                "value_text": f"{i}%", "scope": {"share_of": whole, "partition": "unspecified"}}
    assert D.pairs([cl(30, "a", "bookings"), cl(80, "b", "tickets")]) == []
    assert len(D.pairs([cl(30, "a", "bookings"), cl(25, "b", "bookings")])) == 1


def test_one_document_naming_two_current_targets_is_not_a_conflict_between_sources(S):
    """Two rows of one pipeline export give one deal name two accounts: the name covers two deals.

    DELIBERATE-BREAK (applied, failed, restored): relations() without the same-document skip —
    the pair read `conflict`."""
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
               "payload": {"properties": {"name": "Dana Reyes"}}},
              {"kind": "entity", "entity_type": "organization", "entity_key": "Globex",
               "payload": {"properties": {"name": "Globex"}}}])
    S.ingest_document("x.md", "Dana Reyes works at Orbis Analytics. Dana Reyes works at Globex.",
                      source="x.md")
    store = S._store()
    text = store.get_document("x.md")["text"]
    chunk = next(c for c in store.document_chunks_all() if c["doc_id"] == "x.md")
    for org in ("Orbis Analytics", "Globex"):
        a = text.index(f"Dana Reyes works at {org}")
        S.propose(origin="document_extraction", change={
            "kind": "relationship", "rel_key": "works_at", "from_type": "person",
            "from_key": "Dana Reyes", "to_type": "organization", "to_key": org},
            evidence=[{"chunk_id": chunk["chunk_id"], "doc_id": "x.md", "char_start": a,
                       "char_end": a + len(f"Dana Reyes works at {org}")}])
    assert not [c for c in _found(S) if c["detector"] == "relation"]


def test_a_breakdown_line_is_not_the_subjects_figure(S):
    """DELIBERATE-BREAK (applied, failed, restored): no breakdown_label skip in mine_text — the
    churn breakdown's "Rival - 4 clients" was compared with the company's client count."""
    S.ingest_document("c.md", "# Orbis Analytics churn analysis, June 2026\n\nChurn by reason:"
                      "\n\nRival - 4 clients\n", source="c.md")
    S.ingest_document("p.md", "# Orbis Analytics profile, June 2026\n\nOrbis Analytics serves "
                      "2,400 clients.", source="p.md")
    assert not _found(S)


def test_a_status_is_said_of_its_entity(S):
    """"delivered … replatforming deliveries" does not make a project called Replatforming complete.

    DELIBERATE-BREAK (applied, failed, restored): _mine_status without the proximity check — the
    two sentences were paired (complete vs in_progress)."""
    S.ingest([{"kind": "entity", "entity_type": "project", "entity_key": "Replatforming",
               "payload": {"properties": {"name": "Replatforming"}}}])
    S.ingest_document("a.md", "# Orbis Analytics engineering, June 2026\n\nThe team shipped "
                      "new tools and two large replatforming deliveries.", source="a.md")
    S.ingest_document("b.md", "# Orbis Analytics plan, June 2026\n\nReplatforming is still in "
                      "progress across the platform.", source="b.md")
    assert not [c for c in _found(S) if c["aspect"] == "status"]


def _row_fact(S, doc, row, value):
    store = S._store()
    text = store.get_document(doc)["text"]
    a = text.index(row)
    chunk = next(c for c in store.document_chunks_all() if c["doc_id"] == doc)
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "project", "entity_key": "Deal Alpha",
                      "properties": {"name": "Deal Alpha", "amount": value}},
              evidence=[{"chunk_id": chunk["chunk_id"], "doc_id": doc, "char_start": a,
                         "char_end": a + len(row)}])


@pytest.mark.parametrize("second_account,paired", [("Globex", False), ("Northwind", True)])
def test_two_table_rows_naming_different_accounts_are_two_things(S, second_account, paired):
    """Two pipeline exports each have a row called "Deal Alpha" — for different customers they are
    two deals that share a name; for the same customer, one deal the exports disagree about.

    DELIBERATE-BREAK (applied, failed, restored): same_subject always True — the Globex case was
    paired (conflict)."""
    S.ingest([{"kind": "entity", "entity_type": "project", "entity_key": "Deal Alpha",
               "payload": {"properties": {"name": "Deal Alpha"}}}] +
             [{"kind": "entity", "entity_type": "organization", "entity_key": n,
               "payload": {"properties": {"name": n}}} for n in ("Northwind", "Globex")])
    S.ingest_document("t.md", "# Pipeline tracker, June 2026\n\nQ2 | Deal Alpha | Northwind | "
                      "Proposal | 1200\n", source="t.md")
    S.ingest_document("r.md", f"# Pipeline report, June 2026\n\nOpen | Deal Alpha | "
                      f"{second_account} | Proposal | 5000\n", source="r.md")
    _row_fact(S, "t.md", "Q2 | Deal Alpha | Northwind | Proposal | 1200", "1200")
    _row_fact(S, "r.md", f"Open | Deal Alpha | {second_account} | Proposal | 5000", "5000")
    got = [c for c in _found(S) if c["entity"] == "Deal Alpha" and c["aspect"] == "amount"]
    assert bool(got) is paired, got


def test_a_table_rows_other_cells_are_not_the_values_scope(S):
    """A row's period columns ("FY2027 Q2" in one export, "Q1 FY27" in the other) are separate
    fields, not the period of the row's ARR: two exports of one month disagreeing is a conflict,
    not a dated change.

    DELIBERATE-BREAK (applied, failed, restored): mine_facts reading scope from the row — the
    pair came back `change_over_time`."""
    S.ingest([{"kind": "entity", "entity_type": "project", "entity_key": "Deal Alpha",
               "payload": {"properties": {"name": "Deal Alpha"}}},
              {"kind": "entity", "entity_type": "organization", "entity_key": "Northwind",
               "payload": {"properties": {"name": "Northwind"}}}])
    S.ingest_document("t.md", "# Pipeline tracker, June 2026\n\nFY2027 Q2 | Deal Alpha | "
                      "Northwind | Proposal | 1200\n", source="t.md")
    S.ingest_document("r.md", "# Pipeline report, June 2026\n\nOpen | Q1 FY27 | Deal Alpha | "
                      "Northwind | Proposal | 5000\n", source="r.md")
    _row_fact(S, "t.md", "FY2027 Q2 | Deal Alpha | Northwind | Proposal | 1200", "1200")
    _row_fact(S, "r.md", "Open | Q1 FY27 | Deal Alpha | Northwind | Proposal | 5000", "5000")
    got = [c for c in _found(S) if c["entity"] == "Deal Alpha" and c["aspect"] == "amount"]
    assert got and got[0]["verdict"] == "conflict", got
