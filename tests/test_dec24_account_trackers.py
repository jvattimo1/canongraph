"""24 Dec: a client account's page is read from its own lists and plan, without a model. Invented names only
(the client Larch; Alder Foods, Birch Health, Sorrel Logistics)."""
from __future__ import annotations

import io
from datetime import date

import pytest
from openpyxl import Workbook

from canongraph import cards as C, profile as P
from canongraph.overview import build as BD, trackers as TR
from canongraph.tabular import service as TS, shownscale as SS
from tests.test_cg167_overview import S, _deal  # noqa: F401

TODAY = date(2026, 12, 24)


def _book(rows, sheet="Sheet1"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r, row in rows.items():
        for c, v in enumerate(row, 1):
            ws.cell(r, c, v)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


COMPANIES = {1: ["Simple Name", "Industry", "Offerings", "HQ Country", "Exited?"],
             2: ["Alder Foods", "Food", "Packaged foods", "US", "No"], 3: ["Birch Health", "Healthcare", "Clinics", "US", "No"],
             4: ["Sorrel Logistics", "Transport", "Freight", "UK", "No"], 5: ["Old Mill Paper", "Paper", "Boxes", "US", "Yes"]}
# the headings, a total, an empty stretch, then the records: the shape a tracker with a filter on top has
WINS = {1: ["Close Date (Year)", "Account Name", "Engagement Name", "Fees"], 2: ["Total 2026", None, None, 900000],
        8: [2026, "Alder Foods (Fund II)", "Data platform", 500000], 9: [2026, "Birch Health", "Clinic systems review", 400000],
        10: [2025, "Alder Foods", "Technology review", 250000], 11: [2023, "Sorrel Logistics", "Route study", 90000]}
OPPS = {1: ["Company Name", "Status", "Progress Update", "Next Steps", "Last Updated"],
        2: ["Birch Health", "Potential Opportunity", "Booking system", "Responsible: Priya Nandan. Call the CIO", date(2026, 3, 2)],
        3: ["Alder Foods", "Closed - Won", "Data platform", "", date(2026, 2, 1)],
        4: ["Sorrel Logistics", "Closed - Lost", "Network", "", date(2025, 11, 1)]}
PLAN = """Larch 2027 Account Plan

Account | Larch
Segment | Private Equity
AD | Priya Nandan
2027 Revenue Target | $3M ($2M target in 2026)

2027 account goals
Become the first firm Larch calls when a company it owns needs new systems.
Sell three data projects into three separate Larch companies during the year.

Opportunity | Services | Buying Center | 2027 $ | Timing
Alder | Data platform, second phase | CIO | $1.5M | Q1 2027
TBD | Three AI pilots | Operating partners | $600K | 2027
Total | | | $2.1M |
"""


@pytest.fixture
def account(S, tmp_path):  # noqa: F811
    for name, rows in (("Larch portfolio list 2026-01.xlsx", COMPANIES), ("Larch win tracker.xlsx", WINS),
                       ("Larch opportunity tracker.xlsx", OPPS)):
        p = tmp_path / name
        p.write_bytes(_book(rows))
        S.ingest_file(str(p))
    S.ingest_document("Larch 2027 account plan.md", PLAN)
    return S


def _by(got, tid):
    return [a["fields"] for ans in got["answers"].values() for a in ans if a["id"] == tid]


def test_the_lists_and_the_plan_make_the_page(account):
    got = TR.read(account._store(), "Larch-Account", TODAY)
    tiles = {t["key"]: t for t in got["tiles"]}
    assert [t["key"] for t in got["tiles"]] == ["target", "won", "opps", "companies"]
    assert tiles["target"]["fact"]["value"] == "$3M" and "2026" in tiles["target"]["detail"]
    assert tiles["won"]["label"] == "Won in 2026" and tiles["won"]["fact"]["value"].endswith("900K")
    assert tiles["opps"]["value"] == "3" and "last updated Mar 2026" in tiles["opps"]["detail"]
    assert tiles["companies"]["value"] == "3"                                 # an exited company is not counted
    opps = _by(got, "acct_opps")
    assert [o.get("company") for o in opps] == ["Alder Foods", None, "Birch Health"]      # the plan first; closed ones out
    assert opps[0]["stage"] == "In the plan, Q1 2027" and "$1.5M" in opps[0]["notes"]
    assert opps[2]["owner"] == "Priya Nandan"
    first = _by(got, "acct_companies")[0]
    assert first["name"] == "Alder Foods" and first["working_with"] == "yes" and "2 engagements" in first["work"]
    assert {c["name"]: c.get("working_with") for c in _by(got, "acct_companies") if c.get("working_with")} == {
        "Alder Foods": "yes", "Birch Health": "yes", "Sorrel Logistics": "past"}
    assert got["facts"]["account_name"]["value"] == "Larch" and len(got["facts"]["goals"]["items"]) == 2
    assert got["facts"]["our_leads"]["items"][0]["name"] == "Priya Nandan"


def test_every_row_cites_words_that_stand_in_its_document(account):
    store = account._store()
    for doc, answers in TR.read(store, "Larch-Account", TODAY)["answers"].items():
        text = store.get_document(doc)["text"]
        for a in answers:
            assert a["start"] is not None and a["quote"].split(" | ")[0].split()[0] in text[a["start"]:a["end"] + 1]


def test_a_portfolio_companys_own_customer_list_is_not_the_clients(account, tmp_path):
    p = tmp_path / "customers.xlsx"
    p.write_bytes(_book({1: ["Customer Name", "Industry", "Region", "HQ Country"], 2: ["Quay Bakery", "Food", "East", "US"],
                         3: ["Moss Dental", "Health", "East", "US"], 4: ["Fern Tools", "Retail", "West", "US"]}))
    account.ingest_file(str(p))
    names = {c["name"] for c in _by(TR.read(account._store(), "Larch-Account", TODAY), "acct_companies")}
    assert "Quay Bakery" not in names and "Birch Health" in names


def test_a_list_with_its_total_and_blank_rows_on_top_is_one_table(account):
    ts = TS.list_tables(account._store(), "Larch win tracker.xlsx")
    assert len(ts) == 1 and [c["label"] for c in ts[0]["columns"]][1] == "Account Name"
    assert not SS.split_table(ts)
    cut = [{"sheet": "S", "range": "A1:D2", "header_row": 1, "row_count": 1, "columns": [{"label": x} for x in WINS[1]]},
           {"sheet": "S", "range": "A8:D11", "header_row": 8, "row_count": 3, "columns": [{"label": str(x)} for x in WINS[8]]}]
    assert SS.split_table(cut)


@pytest.mark.parametrize("name,about,why", [
    ("Larch-Account", "", "name"), ("Larch", "Larch is a key private equity account of ours", "description"),
    ("Larch", "The client account for Larch and its companies", "description"), ("Larch", "Our 2027 account plan and contacts", "description"),
    ("Birch", "Technology diligence of Birch Health for our key account Larch", None),
    ("Birch", "Reconciling the client's bank account records", None), ("Birch", "User account migration", None),
    ("Birch-Bank Account", "", None), ("Account migration", "", None), ("Birch", "Diligence of a payments company with 40 key accounts", None)])
def test_what_says_a_project_is_an_account(name, about, why):
    assert TR.says_account(name, about) == why


def test_the_persons_kind_beats_their_description(S, monkeypatch):  # noqa: F811
    name = S._active_name()
    monkeypatch.setattr(P, "read_about", lambda n: "Our key account Larch")
    assert BD.account_why(S) == "description"
    C.set_kind(name, "integration")
    assert BD.account_why(S) is None
    C.set_kind(name, "client account")
    assert BD.account_why(S) == "person"
    C.set_kind(name, None)
    assert BD.account_why(S) is not None


def test_the_page_stands_with_reading_off(account, monkeypatch):
    monkeypatch.setattr(P, "read_about", lambda n: "Our key account Larch")
    from canongraph.overview import view as V
    monkeypatch.setattr(TR, "client_name", lambda p: "Larch")
    base = BD.collect(account)
    page = BD.present(account, base)
    assert page["header"]["kind"] == "account" and page["header"]["account_why"] == "description" and page["needs_reading"]
    glance = page["page"]["tabs"][0]
    assert [b.get("key") for b in glance["blocks"]][:3] == ["tiles", "account_focus", "account_facts"]
    assert "reading" not in [b.get("key") for b in glance["blocks"]] and "sentiment_chart" not in [b["kind"] for b in glance["blocks"]]
    focus = next(b for b in glance["blocks"] if b["kind"] == "account_focus")["data"]
    assert len(focus["opportunities"]) == 3 and [c["name"] for c in focus["companies"]] == ["Alder Foods", "Birch Health"]
    assert not BD.account_moved(account, base)


# ── what must not reach the page (independent review, 24 Dec) ─────────────────────────────

HEAD = ["Year", "Account Name", "Engagement Name", "Fees"]


def _put(S, tmp_path, name, rows):  # noqa: F811
    p = tmp_path / name
    p.write_bytes(_book(dict(enumerate(rows, 1)) if isinstance(rows, list) else rows))
    S.ingest_file(str(p))


def _page(S):  # noqa: F811
    got = TR.read(S._store(), "Larch-Account", TODAY)
    return {t["key"]: (t["label"], t.get("value") or t["fact"]["value"], t["detail"]) for t in got["tiles"]}, got


def test_a_pipeline_is_not_work_won(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch pipeline.xlsx", [
        ["Account Name", "Project", "Status", "Value", "Close Date", "Next Steps"],
        ["Alder Foods", "ERP plan", "Closed - Lost", 500000, date(2026, 3, 1), ""],
        ["Birch Health", "CRM", "Proposal", 700000, date(2027, 3, 1), "Call"],
        ["Fern Tools", "Audit", "Won", 900000, date(2027, 2, 1), ""],                # not before it has happened
        ["Sorrel Logistics", "WMS", "Won", 100000, date(2026, 5, 1), ""]])
    tiles, got = _page(S)
    assert tiles["won"][:2] == ("Won in 2026", "100K") and tiles["opps"][1] == "1"
    assert [(o["name"], o["company"]) for o in _by(got, "acct_opps")] == [("CRM", "Birch Health")]
    assert {c["name"] for c in _by(got, "acct_companies")} == {"Sorrel Logistics"}


@pytest.mark.parametrize("name,rows", [
    ("Birch Health customer list.xlsx", [["Company Name", "Industry", "Region", "Type"]] + [
        [f"Quay{c} Stores", "Retail", "East", "Direct"] for c in "ABCDEFGHIJ"] + [[], ["Prepared for Larch by Birch Health"]]),
    ("Birch sales pipeline.xlsx", [["Company Name", "Status", "Next Steps", "Last Updated"], ["Quay Bakery", "Negotiation", "x", date(2026, 11, 2)],
                                   ["Moss Dental", "Qualified", "x", date(2026, 11, 2)], ["Fern Tools", "Demo", "x", date(2026, 11, 3)],
                                   [], ["Owned by Larch since 2022"]]),
    ("Birch Health staff.xlsx", [["First Name", "Last Name", "Title", "Department"], ["Nora", "Quill", "Nurse", "Ward"],
                                 ["Omar", "Tandy", "Clerk", "Billing"], ["Ines", "Vole", "CFO", "Finance"], [], ["Birch Health is a Larch company"]]),
    ("Larch - Birch Health staff.xlsx", [["First Name", "Last Name", "Title", "Department"], ["Nora", "Quill", "Nurse", "Ward"],
                                         ["Omar", "Tandy", "Clerk", "Billing"], ["Ines", "Vole", "CFO", "Finance"]]),
    ("Birch Health customer revenue.xlsx", [["Year", "Client Name", "Project Name", "Revenue"], [2026, "Quay Bakery", "Fit-out", 9000000],
                                            [2027, "Moss Dental", "Ward", 5000000], [2024, "Fern", "W", 1000], [], ["Birch Health, a Larch company"]])])
def test_a_companys_own_files_never_reach_the_clients_page(account, tmp_path, name, rows):
    before = _page(account)
    _put(account, tmp_path, name, rows)
    after = _page(account)
    assert after[0] == before[0] and name not in after[1]["docs"]


def test_companies_of_like_names_stay_apart(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins.xlsx", [HEAD, [2026, "Alder", "Plan", 100000], [2026, "Alder Foods", "ERP", 200000],
                                          [2026, "Alder Health", "CRM", 300000]])
    assert len({c["name"] for c in _by(_page(S)[1], "acct_companies")}) == 3
    book = TR._Companies(["Alder", "Birch Health", "Sorrel Logistics", "Sorrel Marine"])
    assert [book.of(n) for n in ("Alder Holdings Inc", "Alder Marine", "Birch", "Birch Health (Fund II)", "Sorrel")] == [
        "Alder", None, "Birch Health", "Birch Health", None]


@pytest.mark.parametrize("head,fees,value,detail", [
    ("Fees", ["$200,000", "£300,000"], "2 engagements", "more than one currency"),
    ("Fees", ["$200,000", "USD 60,000"], "$260K", "2 engagements"),
    ("Fees", ["$200,000", "about 60"], "2 engagements", "not every fee"),
    ("Fees ($000)", [200, 360], "$560K", "2 engagements"),
    ("Fees", [200000, None], "200K", "2 engagements")])
def test_a_sum_is_shown_only_when_every_fee_adds_up(S, tmp_path, head, fees, value, detail):  # noqa: F811
    _put(S, tmp_path, "Larch wins.xlsx", [HEAD[:3] + [head], [2026, "Alder Foods", "ERP", fees[0]], [2026, "Birch Health", "CRM", fees[1]],
                                          [2024, "Sorrel Marine", "Study", 1 if "000" in head else 1000]])
    _label, got, said = _page(S)[0]["won"]
    assert got == value and detail in said


def test_a_scale_said_above_the_list_leaves_only_a_count(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins.xlsx", [["Fees in $ thousands"], HEAD, [2026, "Alder Foods", "ERP", 200], [2026, "Birch Health", "CRM", 300]])
    assert _page(S)[0]["won"][1] == "2 engagements"


def test_lists_of_one_year_are_joined_and_copies_are_not(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins East.xlsx", [HEAD, ["FY26", "Alder Foods", "ERP", 100000], ["FY26", "Birch Health", "CRM", 210000]])
    _put(S, tmp_path, "Larch wins West.xlsx", [HEAD, ["FY26", "Sorrel Marine", "Study", 800000], ["FY26", "Fern Tools", "Audit", 5000]])
    assert _page(S)[0]["won"][:2] == ("Won in 2026", "1.1M")
    _put(S, tmp_path, "Larch wins East copy.xlsx", [HEAD, ["FY26", "Alder Foods", "ERP", 100000], ["FY26", "Birch Health", "CRM", 210000]])
    assert _page(S)[0]["won"][1] == "1.1M"


@pytest.mark.parametrize("status,state", [
    ("Rejected", "lost"), ("No go", "lost"), ("Not pursuing", "lost"), ("Closed - On Hold", "lost"), ("Closed", "shut"), ("Signed", "won"),
    ("Closed - Won (recent)", "won"), ("Open, not won yet", "open"), ("Proposal completed", "open"), ("Potential Opportunity", "open"),
    ("Introduction that has led to a call", "open"), ("Proposal declined", "lost")])
def test_what_a_status_says(status, state):
    assert TR._state(status) == state


@pytest.mark.parametrize("name,about", [
    ("Fern", "Diligence of Fern, a provider of account management software"), ("Fern", "Sell-side work; sourced through key account Larch"),
    ("Fern", "Cost takeout for private equity owned account services firm"), ("Fern", "Rolling out account planning software"),
    ("Trust Account", ""), ("Fern savings account", "")])
def test_a_piece_of_work_is_not_an_account(name, about):
    assert TR.says_account(name, about) is None


def test_lists_alone_make_a_page_and_a_new_kind_is_built_at_once(S, tmp_path, monkeypatch):  # noqa: F811
    from canongraph.overview import view as V
    monkeypatch.setattr(TR, "client_name", lambda p: "Larch")
    _put(S, tmp_path, "Larch win tracker.xlsx", WINS)
    base = BD.collect(S)
    assert base["state"] == "empty"
    asked = []
    monkeypatch.setattr(V, "schedule", lambda *a, **k: asked.append(k) or True)
    monkeypatch.setattr(V, "saved", lambda S_: {**base, "n_docs": 1})
    V.read(S)
    assert asked == []
    C.set_kind(S._active_name(), "client account")
    V.read(S)
    assert asked == [{"now": True}]                              # not held back by the pace of ordinary rebuilds
    now = BD.collect(S)
    assert now["state"] == "ready" and not BD.account_moved(S, now)
    C.set_kind(S._active_name(), "integration")
    asked.clear()
    monkeypatch.setattr(V, "saved", lambda S_: {**now, "n_docs": 1})
    V.read(S)
    assert asked == [{"now": True}]


def test_a_stored_table_with_an_amount_for_a_heading_is_read_again():
    t = lambda *ls: [{"columns": [{"label": x} for x in ls]}]  # noqa: E731
    assert SS.amount_in_heading(t("Proposal", "BASELINE 200000")) and SS.amount_in_heading(t("A", "200500"))
    assert not SS.amount_in_heading(t("Company", "202603", "Q1 2026", "20260331"))


# ── second review: only what a list proves is said ───────────────────────────────────────

PIPE = ["Account Name", "Project", "Status", "Value", "Close Date"]


@pytest.mark.parametrize("words", [("Identified", "Shortlisted"), ("Potential", "Exploring"), ("Open", "Submitted"),
                                   ("Awaiting signed SOW", "To be signed"), ("Parked", "Whatever")])
def test_no_status_that_does_not_say_won_is_counted_as_won(S, tmp_path, words):  # noqa: F811
    _put(S, tmp_path, "Larch pipeline 2026.xlsx", [PIPE] + [
        [n, f"Job {n}", w, 500000, date(2026, 3, 1)] for n, w in zip(("Alder Foods", "Birch Health"), words)])
    assert "won" not in _page(S)[0]


def test_a_chance_of_winning_is_not_a_win(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch engagements 2026.xlsx", [["Account Name", "Project", "Value", "Close Date", "Probability"],
                                                      ["Alder Foods", "ERP", 500000, date(2026, 3, 1), 0.2], ["Birch Health", "CRM", 300000, date(2026, 3, 1), 0.4]])
    assert "won" not in _page(S)[0]


@pytest.mark.parametrize("status,state", [
    ("Not won", "lost"), ("Unsuccessful", "lost"), ("No longer pursuing", "lost"), ("Went to competitor", "lost"), ("Awarded", "won"),
    ("Won, kickoff call booked", "won"), ("Won't proceed", "lost"), ("Not awarded", "lost"), ("Completed diligence, no engagement", "lost"), ("Awarded to another firm", "lost"),
    ("Contract signed with a rival firm", "lost"), ("Likely won", "open"), ("Won?", "open"), ("Rival won", "lost"), ("Won by Northgate", "lost"), ("75% won", "open"), ("Verbally won", "open"),
    ("Won (not invoiced)", "won"), ("Delivered, not invoiced", "won"), ("Won, no contract yet", "won"), ("Closed won, other vendor shortlisted", "won"), ("Closed - not awarded", "lost"), ("Paid pilot being discussed", "open"), ("Not completed", "lost"),
    ("SOW signed, kickoff meeting booked", "won"), ("Proposal won", "won"), ("Delivered; new opportunity identified", "won"), ("NDA signed", "open"), ("Closed Won - NDA signed", "won"), ("To be signed", "open"), ("", "unknown"), ("Converted", "unknown")])
def test_more_of_what_a_status_says(status, state):
    assert TR._state(status) == state


def test_a_win_list_never_takes_the_opportunity_trackers_place(account, tmp_path):
    _put(account, tmp_path, "Larch win tracker 2026-11.xlsx", [HEAD + ["Status"], [2026, "Alder Foods", "Data platform", 500000, "Won"],
                                                               [2026, "Birch Health", "Audit", 200000, "Proposal"]])
    got = _page(account)[1]
    assert {"Birch Health", "Audit"} <= {o["name"] for o in _by(got, "acct_opps")}


@pytest.mark.parametrize("name,rows", [
    ("Larch - Birch revenue.xlsx", [["Year", "Client Name", "Project Name", "Revenue"], [2026, "Quay Bakery", "Fit-out", 9000000], [2026, "Moss Dental", "Ward", 5000000]]),
    ("Larch - Birch sales pipeline.xlsx", [["Company Name", "Status", "Next Steps"], ["Quay Bakery", "Proposal", "x"], ["Moss Dental", "Demo", "x"]]),
    ("Larch - Birch contacts.xlsx", [["First Name", "Last Name", "Title"], ["Nora", "Quill", "Nurse"], ["Omar", "Tandy", "Clerk"]]),
    ("Larch account team.xlsx", [["First Name", "Last Name", "Title"], ["Nora", "Quill", "Partner"], ["Omar", "Tandy", "Manager"]]),
    ("Larch acquisition targets 2026-11.xlsx", [["Company Name", "Industry", "Region", "Type"]] + [
        [f"Quay{c} Stores", "Retail", "East", "Direct"] for c in "ABCDEFGHIJKL"])])
def test_the_clients_name_on_a_file_is_not_enough(account, tmp_path, name, rows):
    before = _page(account)[0]
    _put(account, tmp_path, name, rows)
    after, got = _page(account)
    assert after == before and name not in got["docs"]


@pytest.mark.parametrize("head", ["Start Date", "Date", "Date Won"])
def test_each_row_is_counted_in_its_own_year(S, tmp_path, head):  # noqa: F811
    _put(S, tmp_path, "Larch wins 2026-06.xlsx", [[head] + HEAD[1:], [date(2022, 3, 1), "Alder Foods", "A", 300000],
                                                  [date(2024, 3, 1), "Birch Health", "B", 200000], [date(2026, 3, 1), "Fern Tools", "C", 50000]])
    assert _page(S)[0]["won"][:2] == ("Won in 2026", "50K")


@pytest.mark.parametrize("head,fees,value", [
    ("Fees (k)", [200, 300], "500K"), ("Fees (thousands)", [200, 300], "500K"), ("Fees ($M)", [1.5, 0.5], "$2M"),
    ("Fees", ["1,2M", "2M"], "2 engagements"), ("Fees", ["€1.200", "€300"], "2 engagements")])
def test_a_fee_is_read_for_certain_or_not_added(S, tmp_path, head, fees, value):  # noqa: F811
    _put(S, tmp_path, "Larch wins.xlsx", [HEAD[:3] + [head], [2026, "Alder Foods", "ERP", fees[0]], [2026, "Birch Health", "CRM", fees[1]]])
    assert _page(S)[0]["won"][1] == value


def test_a_currency_column_and_a_row_without_a_date_stop_the_sum(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins.xlsx", [HEAD + ["Currency"], [2026, "Alder Foods", "ERP", 200000, "USD"], [2026, "Birch Health", "CRM", 300000, "GBP"]])
    assert "more than one currency" in _page(S)[0]["won"][2]
    _put(S, tmp_path, "Larch wins.xlsx", [HEAD, [2026, "Alder Foods", "ERP", 200000], [None, "Birch Health", "CRM", 300000], ["3/1/26", "Fern Tools", "X", 50000]])
    assert _page(S)[0]["won"][1:] == ("2 engagements", "2 companies; some rows have no date")


def test_a_renamed_company_is_not_a_second_job_and_a_list_left_out_is_named(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins 2026-05.xlsx", [HEAD, [2026, "Alder Foods", "ERP", 200000]])
    _put(S, tmp_path, "Larch wins 2026-06.xlsx", [HEAD, [2026, "AF Group", "ERP", 200000]])
    assert _page(S)[0]["won"][1] == "200K"
    _put(S, tmp_path, "Larch wins 2026-04.xlsx", [HEAD, [2026, "AF Group", "Audit", 700000], [2026, "Fern Tools", "X", 50000]])
    assert "lists others, not added" in _page(S)[0]["won"][2]


def test_a_company_called_tracker_does_not_block_the_trackers(account, tmp_path):
    _put(account, tmp_path, "Larch portfolio list 2026-02.xlsx", {**COMPANIES, 6: ["Active", "Media", "Ads", "US", "No"], 7: ["Tracker", "Media", "Ads", "US", "No"]})
    tiles = _page(account)[0]
    assert tiles["won"][1].endswith("900K") and tiles["companies"][1] == "5"


@pytest.mark.parametrize("name,about,why", [
    ("Larch", "Key account Larch: technology diligence and carve-out work across its portfolio", "description"),
    ("Larch-Account", "Sell-side and buy-side work", "name"),
    ("Larch", "Our client account for Larch, a private equity firm; we do diligence for them", "description")])
def test_an_account_we_do_deals_for_is_still_an_account(name, about, why):
    assert TR.says_account(name, about) == why


# ── third review ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("listed,name", [("Summit Marine", "Larch - Summit engagements.xlsx"), ("Kite Health", "Larch - Kite engagements.xlsx")])
def test_a_listed_companys_file_stays_its_own_though_a_buyer_is_listed(S, tmp_path, listed, name):  # noqa: F811
    _put(S, tmp_path, "Larch portfolio list.xlsx", {**COMPANIES, 6: [listed, "Boats", "Hulls", "US", "No"]})
    _put(S, tmp_path, name, [HEAD, [2026, "Alder Foods", "Fit-out", 9000000], [2026, "Moss Dental", "Ward", 5000000]])
    assert "won" not in _page(S)[0]


def test_work_under_way_is_not_an_opportunity(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch engagements.xlsx", [HEAD + ["Status"], [2026, "Alder Foods", "A", 200000, "Completed"],
                                                 [2026, "Birch Health", "B", 300000, "In progress"], [2026, "Fern Tools", "C", 50000, "On hold"]])
    tiles = _page(S)[0]
    assert tiles["won"][1] == "500K" and "opps" not in tiles


def test_two_regions_with_a_like_job_are_both_counted(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins East.xlsx", [HEAD, [2026, "Alder Foods", "Technology review", 100000], [2026, "Birch Health", "CRM", 200000]])
    _put(S, tmp_path, "Larch wins West.xlsx", [HEAD, [2026, "Fern Tools", "Technology review", 100000], [2026, "Moss Dental", "ERP", 900000]])
    assert _page(S)[0]["won"][1] == "1.3M"


def test_the_year_of_the_win_not_of_the_investment(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins.xlsx", [["Investment Year", "Account Name", "Engagement Name", "Fees", "Close Date"],
                                          [2021, "Alder Foods", "A", 300000, date(2026, 2, 1)], [2019, "Birch Health", "B", 200000, date(2026, 3, 1)]])
    assert _page(S)[0]["won"][:2] == ("Won in 2026", "500K")


@pytest.mark.parametrize("name,label", [("Larch projects.xlsx", "Work listed for 2026"), ("Larch revenue 2026.xlsx", "Work listed for 2026"),
                                        ("Larch engagements 2026.xlsx", "Won in 2026")])
def test_a_list_that_does_not_say_won_is_shown_as_work_listed(S, tmp_path, name, label):  # noqa: F811
    _put(S, tmp_path, name, [HEAD, [2026, "Alder Foods", "A", 300000], [2026, "Larch Capital", "B", 80000]])
    assert _page(S)[0]["won"][:2] == (label, "380K")


def test_the_full_name_on_one_file_and_no_name_on_others(S, tmp_path):  # noqa: F811
    for n, r in (("Portfolio companies.xlsx", COMPANIES), ("Win tracker.xlsx", WINS)):
        _put(S, tmp_path, n, r)
    S.ingest_document("Larch Capital Partners NDA.md", "# NDA\n\nBetween Larch Capital Partners and us.\n")
    _put(S, tmp_path, "Larch opportunity tracker.xlsx", OPPS)
    got = TR.read(S._store(), "Larch Capital Partners-Account", TODAY)
    assert {t["key"] for t in got["tiles"]} == {"won", "opps", "companies"}


# ── fourth review ────────────────────────────────────────────────────────────────────────

def test_a_list_that_does_not_say_won_never_joins_or_replaces_the_wins(account, tmp_path):
    before = _page(account)[0]
    _put(account, tmp_path, "Larch company projects.xlsx", [["Year", "Company", "Project", "Value"], [2026, "Birch Health", "Ward", 3000000], [2026, "Sorrel Logistics", "Depot", 2000000]])
    assert _page(account)[0] == before


@pytest.mark.parametrize("name", ["Larch value creation projects.xlsx", "Larch capex projects.xlsx", "Larch cost estimates 2026.xlsx", "Larch budgets.xlsx"])
def test_spending_is_not_work_of_ours(S, tmp_path, name):  # noqa: F811
    _put(S, tmp_path, name, [HEAD, [2026, "Alder Foods", "Oven", 3000000], [2026, "Birch Health", "Ward", 2000000]])
    assert not _page(S)[0]


def test_work_listed_says_nothing_of_who_we_work_with(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch projects.xlsx", [HEAD, [2026, "Alder Foods", "A", 300000], [2026, "Birch Health", "B", 80000]])
    tiles, got = _page(S)
    assert tiles["won"] == ("Work listed for 2026", "380K", "2 lines, 2 companies") and "worked" not in str(tiles["companies"])
    assert all("working_with" not in c for c in _by(got, "acct_companies"))


@pytest.mark.parametrize("words", [("Won", "In progress", "Won"), ("Completed", "Active", "Declined"), ("Completed", "In progress", "Proposal")])
def test_a_job_in_progress_in_a_list_of_engagements_is_work_won(S, tmp_path, words):  # noqa: F811
    _put(S, tmp_path, "Larch engagements.xlsx", [HEAD + ["Status"]] + [[2026, n, f"Job {n}", 100000, w] for n, w in zip(("Alder Foods", "Birch Health", "Fern Tools"), words)])
    tiles, got = _page(S)
    assert tiles["won"][1].startswith("300K" if words[2] == "Won" else "200K") and "Birch Health" not in str(_by(got, "acct_opps"))


@pytest.mark.parametrize("name", ["Larch (Kite) engagements.xlsx", "Larch - KH engagements.xlsx"])
def test_a_company_in_brackets_or_by_its_initials(S, tmp_path, name):  # noqa: F811
    _put(S, tmp_path, "Larch portfolio list.xlsx", {**COMPANIES, 6: ["Kite Health", "Care", "Clinics", "US", "No"]})
    _put(S, tmp_path, name, [HEAD, [2026, "Alder Foods", "Fit-out", 9000000], [2026, "Moss Dental", "Ward", 5000000]])
    assert "won" not in _page(S)[0]


@pytest.mark.parametrize("project,file,shown", [
    ("Blue Larch Partners-Account", "Blue Harbor engagements.xlsx", False), ("Blue Larch Partners-Account", "Blue Larch engagements.xlsx", True),
    ("The Larch Group-Account", "Larch engagements.xlsx", True), ("New Larch Capital-Account", "New Larch engagements.xlsx", True),
    ("KL Partners-Account", "KL engagements.xlsx", True), ("Larch Capital Partners-Account", "Larch engagements.xlsx", True)])
def test_the_part_of_a_name_that_is_the_clients_own(S, tmp_path, project, file, shown):  # noqa: F811
    _put(S, tmp_path, file, [HEAD, [2026, "Alder Foods", "ERP", 200000]])
    assert bool(TR.read(S._store(), project, TODAY)["tiles"]) is shown


def test_a_second_list_of_other_jobs_at_the_same_companies_is_named(S, tmp_path):  # noqa: F811
    _put(S, tmp_path, "Larch wins East.xlsx", [HEAD, [2026, "Alder Foods", "Technology review", 100000], [2026, "Birch Health", "CRM", 200000]])
    _put(S, tmp_path, "Larch wins West.xlsx", [HEAD, [2026, "Alder Foods", "Audit", 100000], [2026, "Birch Health", "Planning", 700000]])
    assert "lists others, not added" in _page(S)[0]["won"][2]
