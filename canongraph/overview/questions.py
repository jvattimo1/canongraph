"""cg167 — the Overview's FIXED questions, one list per layout.

The Overview asks named key documents a fixed list of questions (docs: "Overview — design",
1 Dec 2026, "How the facts are found"). Two layouts:

  deal      a CIM / information memorandum, a management presentation or a process letter is
            among the key documents: the company and the transaction (about 25 questions)
  general   anything else: the project, for whom, its goal, scope and status (about 15)
  account   (cg374) a project whose KIND is a client account: the account, our relationship and leads,
            its goals and period (6), with its own three tables of people, portfolio companies and
            opportunities (`ACCOUNT_TABLES`)

Each question: `id` (stable: stored answers are keyed on it), `label` (shown on the page), `kind`
(text | number | date | list | people), `multi` (several answers allowed), `period` (a number that
needs its year or as-of date), `group` (the page section it feeds: about / metrics / systems /
deal / dates / people / scope), and `ask` (the wording Claude reads). Changing any of these changes
VERSION, and every stored answer is asked again once.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

VERSION = 3
KINDS = ("text", "number", "date", "list", "people")


def _q(qid: str, label: str, kind: str, ask: str, *, multi: bool = False, period: bool = False,
       group: str = "about", dated: bool = False) -> Dict[str, Any]:
    assert kind in KINDS
    return {"id": qid, "label": label, "kind": kind, "multi": multi, "period": period,
            "group": group, "ask": ask, "dated": dated}


DEAL: Tuple[Dict[str, Any], ...] = (
    _q("company_name", "Company", "text",
       "What is the company (the business being sold or invested in) called? Its legal or "
       "trading name as the document writes it."),
    _q("what_it_does", "What it does", "text",
       "What does the company do, in one short phrase (its business, not a slogan)?"),
    _q("headquarters", "Based in", "text", "Where is the company headquartered or based?"),
    _q("sites", "Sites", "list",
       "Which sites, plants, offices or locations does it operate? One answer per site, or one "
       "answer that states the count when only a count is given.", multi=True),
    _q("owner_seller", "Owner / seller", "text",
       "Who owns the company today, or who is selling it?", group="deal"),
    _q("revenue", "Revenue", "number",
       "Revenue (sales, turnover) of the company: the amount, its currency and scale, and the "
       "year or period it is for.", period=True, group="metrics"),
    _q("ebitda", "EBITDA / profit", "number",
       "EBITDA (or, if no EBITDA is stated, operating profit) of the company: the amount, currency "
       "and the year or period.", period=True, group="metrics"),
    _q("growth", "Growth", "number",
       "Revenue growth stated for the company (a percentage or CAGR) and the period it covers.",
       period=True, group="metrics"),
    _q("employees", "Employees", "number",
       "Number of employees (headcount or FTE) and the date or year it is as of.", period=True,
       group="metrics"),
    _q("products", "Main products or services", "list",
       "The company's main products, product lines or services.", multi=True),
    _q("customers", "Main customers or segments", "list",
       "Its main customers, customer types or end-market segments.", multi=True),
    _q("geographies", "Geographies", "list",
       "The countries or regions where it sells or operates.", multi=True),
    _q("erp", "ERP", "text", "The ERP system the company uses (product name as written).",
       group="systems"),
    _q("crm", "CRM", "text", "The CRM system the company uses (product name as written).",
       group="systems"),
    _q("other_systems", "Other core systems", "list",
       "Other named IT systems or platforms the company runs (not the ERP or CRM).", multi=True,
       group="systems"),
    _q("it_team", "IT team / IT spend", "number",
       "The size of the IT team, or the IT spend, if stated, and the year or date.", period=True,
       group="systems"),
    _q("deal_type", "Transaction", "text",
       "What kind of transaction is this? Answer with exactly ONE of: sale, carve-out, minority "
       "stake, merger, refinancing, IPO, other. The quote must be the document's own words that "
       "state it (they contain that word or a synonym such as divestment, spin-off, "
       "recapitalisation); give no answer when none is stated.", group="deal"),
    _q("perimeter", "Perimeter", "text",
       "What exactly is included in the transaction (which entities, divisions or assets)?",
       group="deal"),
    _q("buyer_parties", "Parties", "list",
       "The parties to the transaction other than the seller (buyer, bidders, investor).",
       multi=True, group="deal"),
    _q("advisers", "Advisers", "list",
       "The advisers on the transaction (sell-side or buy-side bank, lawyers, accountants, "
       "consultants), each with its role.", multi=True, group="deal"),
    _q("process_dates", "Key dates of the process", "date",
       "Dated steps of the transaction process (deadlines for bids, management meetings, data "
       "room, signing, closing). One answer per dated step: the step and its date.", multi=True,
       group="dates"),
    _q("key_measures", "Key measures", "number",
       "The operating measures this document ITSELF presents as key measures of the business (for "
       "example a rate, a time, a volume, a count of units or sites, utilisation, quality or service "
       "level, recurring revenue or churn): NOT revenue, profit, margin, cost lines or headcount. One "
       "answer per measure and year: the measure's name exactly as the document writes it in name, "
       "the number in value, its unit in unit (%, days, a count, per day, or a currency and scale), "
       "the year in period, and basis actual, forecast or budget. A target, plan or forecast is never "
       "actual. The quote must contain the name and the number. Give no answer for a month or a "
       "quarter alone.", multi=True, period=True, group="measures"),
    _q("tsa", "Transition services", "text",
       "Any transition services (TSA) stated: what is covered and for how long.", group="deal"),
    _q("our_scope", "Scope of our work", "text",
       "If the document states the scope of the advisory work (due diligence, review) that this "
       "project is doing: what is in scope.", group="scope"),
    _q("key_people", "Key people", "people",
       "Named people who matter to the company or the transaction (management, owners, deal "
       "contacts): each with name, role and organisation.", multi=True, group="people"),
)

GENERAL: Tuple[Dict[str, Any], ...] = (
    _q("project_what", "What this is", "text",
       "What is this project or piece of work, in one short phrase?"),
    _q("client", "For whom", "text", "For whom is the work done (the client or sponsor)?"),
    _q("goal", "Goal", "text", "What is the stated goal or objective of the project?"),
    _q("scope", "Scope", "text", "What is in scope for the project?", group="scope"),
    _q("out_of_scope", "Out of scope", "text", "What is stated as out of scope?", group="scope"),
    _q("deliverables", "Deliverables", "list", "The deliverables the project will produce.",
       multi=True, group="scope"),
    _q("key_dates", "Key dates", "date",
       "Dated milestones, deadlines or meetings of the project. One answer per dated item: the "
       "item and its date.", multi=True, group="dates"),
    _q("parties", "Parties", "list",
       "The organisations involved (client, provider, partners, vendors), each with its role.",
       multi=True),
    _q("budget_fee", "Budget / fee", "number",
       "The project's stated budget, fee or contract value, with currency.", period=False,
       group="metrics"),
    _q("key_figures", "Key figures", "number",
       "Other key figures the documents state about the project or its subject (volumes, users, "
       "sites, savings targets), each with its unit and period.", multi=True, period=True,
       group="metrics"),
    _q("duration", "Duration", "text", "How long does the project run (start and end, or length)?"),
    _q("location", "Location", "text", "Where is the work done or which sites does it concern?"),
    _q("systems", "Systems", "list", "Named IT systems or tools the project concerns.", multi=True,
       group="systems"),
    # cg174: "current status" invited a judgment, and a months-old report's words would show as
    # current. It now asks for what a document STATES, with the date of that statement; an answer
    # whose quote carries no date is dropped by the check (`dated`).
    _q("status", "Stated phase (as of)", "text",
       "What phase or stage of the project does a document state (for example 'design phase', "
       "'60% complete', 'in testing'), and as of what date? Answer with the phase exactly as "
       "stated followed by the date of that statement in brackets, like 'design phase (as of 3 "
       "March 2026)'. The quote must contain the date. If no document states a phase together "
       "with a date, give no answer. Do not judge how the project is going.", dated=True),
    _q("key_people", "Key people", "people",
       "Named people involved (sponsor, project lead, team, client contacts): each with name, "
       "role and organisation.", multi=True, group="people"),
)

# cg227: answered like the others but merged apart (`overview/kpi.py`), so the fact list the tiles and
# the summary read is what it was
SEPARATE = ("key_measures",)

# cg374: a CLIENT ACCOUNT kept as a project (an account plan, contact lists, opportunity lists) is about
# people, the client's portfolio companies, opportunities and the work under way, not about financials. It
# is chosen by the project's KIND (`build.account_kind`), never by its documents, and asks these few
# questions and its own three tables (below); the deal and general layouts are asked exactly as before.
ACCOUNT: Tuple[Dict[str, Any], ...] = (
    _q("account_name", "Account", "text",
       "What is the client account (the client firm or group the account is kept for) called? Its "
       "name as the document writes it."),
    _q("account_what", "What it is", "text",
       "What is the client, in one short phrase (what kind of firm or group it is)?"),
    _q("relationship", "Our relationship", "text",
       "What is our relationship with the client, in one or two sentences, as the documents state it? "
       "Copy the document's own words; never judge the relationship yourself.", group="scope"),
    _q("our_leads", "Our leads", "people",
       "Who are OUR OWN lead or leads on this account (the partners or managers on our side who own "
       "the relationship)? Each with name, role and organisation.", multi=True, group="people"),
    _q("goals", "Goals and priorities", "list",
       "The account's stated goals or priorities for the period the plan covers. One answer per goal "
       "or priority, in the document's own words.", multi=True, group="scope"),
    _q("plan_period", "Period covered", "text",
       "What period does the account plan cover (for example a year or a half-year), as the document "
       "states it?", group="dates"),
)

LAYOUTS = {"deal": DEAL, "general": GENERAL, "account": ACCOUNT}

# ── cg170: questions whose answer is a TABLE (one row per answer, each with its own quote) ─────
#
# A column is {name, type, required?, key?, enum?}. `number` columns: every number in the cell
# must be in the row's quote. `key` is the column whose words must appear in the quote (the row is
# about that thing). Both layouts ask them: a project plan can name systems, sites and vendors.
CATEGORIES = ("erp", "crm", "hr", "finance", "data", "infrastructure", "security", "industry", "other")
HOSTING = ("on-premises", "cloud", "third-party")
SITE_KINDS = ("head office", "plant", "office", "data centre", "warehouse", "other")
BASES = ("actual", "forecast", "budget")
TEAM_KINDS = ("function", "site", "it team", "total")


def _c(name, typ="text", *, required=False, key=False, enum=None):
    return {"name": name, "type": typ, "required": required, "key": key, "enum": enum}


def _t(qid, label, ask, columns, group):
    return {"id": qid, "label": label, "kind": "table", "multi": True, "period": False,
            "group": group, "ask": ask, "columns": columns}


TABLES: Tuple[Dict[str, Any], ...] = (
    _t("t_financials", "Financials",
       "Revenue, EBITDA (or operating profit), margin, capex and any other key financial metric "
       "the document's own summary table or text gives, for each of the three most recent years "
       "stated: ONE ROW per metric and year (at most 8 metrics). value is the number as written, "
       "unit its currency and scale (for example \"EUR m\"; \"%\" for a margin), basis actual, "
       "forecast or budget, scope group or company when both are given.",
       [_c("metric", required=True), _c("period", required=True), _c("value", "number", required=True),
        _c("unit"), _c("basis", enum=BASES), _c("scope", enum=("group", "company"))], "financials"),
    _t("t_systems", "Systems",
       "IT systems the company uses, one row per system: category (erp, crm, hr, finance, data "
       "[data and reporting], infrastructure [infrastructure and hosting], security, industry "
       "[industry-specific], other), the product name as written, its vendor, and where it is "
       "hosted (on-premises, cloud or third-party hosted) when the document says. Give the systems "
       "in use TODAY; for a system the document gives a state for (decommissioned, retired, sunset, "
       "legacy to be replaced, planned, in implementation, pilot), still give its row with state "
       "as the document writes it. Leave state null for a system with no stated state. Never give "
       "a product that a vendor, supplier or bidder offers in its own proposal or brochure.",
       [_c("category", enum=CATEGORIES), _c("name", required=True, key=True), _c("vendor"),
        _c("hosting", enum=HOSTING), _c("state")], "technology"),
    _t("t_sites", "Locations",
       "Each site of the company, one row per site: city, country, what is there (head office, "
       "plant, office, data centre, warehouse), a short description, and its headcount when stated. "
       "When the document gives a site a state (closed, sold, planned, under construction, not yet "
       "open, with a date), give it as written in state; leave state null otherwise.",
       [_c("city", required=True, key=True), _c("country", required=True), _c("kind", enum=SITE_KINDS),
        _c("what"), _c("headcount", "number"), _c("state")], "locations"),
    _t("t_customers", "Key customers",
       "Key customers, one row per NAMED customer (a company or organisation the document names; "
       "never a segment, an end market or a type of customer such as \"retailers\"), with its "
       "share of revenue or of contract value when stated (share as written, for example \"18%\"; basis says revenue or contract value).",
       [_c("name", required=True, key=True), _c("share", "number"), _c("basis"), _c("what")],
       "customers"),
    _t("t_products", "Products and services",
       "Products and services by line, one row per line, with its share of revenue when stated.",
       [_c("name", required=True, key=True), _c("share", "number"), _c("detail")], "products"),
    _t("t_team", "Team",
       "Headcount by function or by site (one row per function or site), and the size of the IT "
       "team: label is the function or site, count the number of people, kind function, site, "
       "it team or total.",
       [_c("label", required=True, key=True), _c("count", "number", required=True),
        _c("kind", enum=TEAM_KINDS), _c("period")], "team"),
    _t("t_vendors", "Vendors and contracts",
       "Suppliers and contracts, one row per supplier: what it supplies, the annual cost (with "
       "currency) and the renewal or end date when stated.",
       [_c("name", required=True, key=True), _c("purpose"), _c("annual_cost", "number"),
        _c("renewal", "number")], "vendors"),
)
TABLE_IDS = tuple(t["id"] for t in TABLES)

# ── cg374: the client account's own tables (asked only under the `account` layout) ────────────
SENTIMENTS = ("positive", "neutral", "negative", "mixed", "unknown")
WORKING_WITH = ("yes", "no", "past", "unknown")

ACCOUNT_TABLES: Tuple[Dict[str, Any], ...] = (
    _t("acct_people", "People",
       "The people the documents name on this client account (client contacts, people at its portfolio "
       "companies, and our own people where they are listed), ONE ROW per person. role is the job title "
       "as written; organisation is the firm itself or the portfolio company the person is with, as "
       "written; reports_to is another person's NAME, only when the document states who the person "
       "reports to; known is what the documents say we know about the person (short, the document's "
       "words); our_contact is who on our side knows the person, when stated. sentiment_as_written is "
       "the document's OWN WORDS about how the person feels about us or the relationship (short, copied "
       "from the row's quote); give it only when the document writes it, never infer it. sentiment is "
       "one of positive, neutral, negative, mixed, unknown: the closest of these to the words in "
       "sentiment_as_written, and unknown when the document says nothing about it.",
       [_c("name", required=True, key=True), _c("role"), _c("organisation"), _c("reports_to"),
        _c("sentiment_as_written"), _c("sentiment", enum=SENTIMENTS), _c("known"), _c("our_contact")],
       "people"),
    _t("acct_companies", "Portfolio companies",
       "The client's portfolio companies (the businesses it owns or invests in), ONE ROW per company. "
       "what_it_is is a short phrase; working_with is one of yes, no, past, unknown: whether WE work "
       "(yes), do not work (no) or used to work (past) with it, as the document states, and unknown when "
       "it does not say; work is what we do or did there, short, when stated.",
       [_c("name", required=True, key=True), _c("what_it_is"), _c("working_with", enum=WORKING_WITH),
        _c("work")], "companies"),
    _t("acct_opps", "Opportunities",
       "The opportunities (leads, pursuits, proposed pieces of work) the documents list for this client "
       "account, ONE ROW per opportunity: owner (who on our side owns it), stage as written, notes (high "
       "level, short), company (the portfolio company it is for, when stated) and next_step (the "
       "follow-up, when stated).",
       [_c("name", required=True, key=True), _c("company"), _c("owner"), _c("stage"), _c("notes"),
        _c("next_step")], "opportunities"),
)
ACCOUNT_TABLE_IDS = tuple(t["id"] for t in ACCOUNT_TABLES)
LAYOUT_TABLES = {"account": ACCOUNT_TABLES}


def questions(layout: str) -> List[Dict[str, Any]]:
    if layout not in LAYOUTS:
        raise ValueError(f"unknown overview layout {layout!r}")
    return [dict(q) for q in LAYOUTS[layout]]


def by_id(layout: str) -> Dict[str, Dict[str, Any]]:
    return {q["id"]: q for q in questions(layout)}


def tables(layout: Any = None) -> List[Dict[str, Any]]:
    """The tables a layout asks. No layout (and the deal and general layouts): the original seven."""
    return [dict(t) for t in LAYOUT_TABLES.get(layout, TABLES)]


def table_by_id(layout: Any = None) -> Dict[str, Dict[str, Any]]:
    return {t["id"]: t for t in tables(layout)}


def table_ids(layout: Any = None) -> Tuple[str, ...]:
    return tuple(t["id"] for t in LAYOUT_TABLES.get(layout, TABLES))


def asked_ids(layout: str) -> List[str]:
    """Every question id a call carries: the layout's questions, then its tables."""
    return [q["id"] for q in questions(layout)] + list(table_ids(layout))
