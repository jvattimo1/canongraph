"""The measure dictionary: many phrasings of a figure's name, one canonical slot id.

"ARR", "annual recurring revenue" and "Annualised Recurring Revenue (ARR)" are one measure, so
the same figure from a deck, a model and a contract lands in the same slot (A4's slot is
subject + measure + period + basis).

HOW A PHRASE IS READ (pure, deterministic, no model):
  1. period words and basis cue words are stripped first ("ARR FY25 actual" -> "ARR"), and an
     "adjusted / underlying / normalised" qualifier is noted (it becomes `<id>_adjusted`);
  2. the text is normalised (case, punctuation, "&" -> "and", "R&D" -> "rd", plural "s" and
     "-ized" spellings folded);
  3. the LONGEST seeded synonym contained in the text names the measure; ties go to the
     leftmost. The words left over (stop words dropped) are a DIMENSION qualifier, in their
     order, joined with "_" and appended after a colon: "headcount sales and marketing" ->
     `headcount:sales_marketing`, "churn to competitor" -> `churn:competitor`. A different
     slice of a measure is a different slot, never the whole;
  4. nothing seeded matches -> the phrase's own slug (`devices_deployed`), `resolved=False`:
     deterministic and stable, so a later dictionary entry can be applied to the raw label
     (A4 keeps it as `measure_label`) without re-extraction.

DISTINCT FIGURES STAY DISTINCT: MAU, DAU, active / registered users and seats are separate ids;
so are logo churn, revenue churn (gross, net) and customers / clients / logos. A PARENT ("users",
"churn", "customers") links a family for an explicit read expansion (`children`), never one slot.

`hints(id)` gives the unit / currency hint of a seeded measure: advice for writers and
readers, never applied to a stored value.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

# (id, unit hint, is_currency, synonyms). The id itself is always a synonym. unit: currency |
# percent | count | ratio | months | days | score. Synonyms are written naturally; they are
# normalised exactly like the query text.
_SEED: List[Tuple[str, str, bool, List[str]]] = [
    ("arr", "currency", True, ["ARR", "annual recurring revenue", "annualised recurring revenue",
                               "annual recurring revenues"]),
    ("mrr", "currency", True, ["MRR", "monthly recurring revenue"]),
    ("carr", "currency", True, ["CARR", "contracted ARR", "committed ARR",
                                "contracted annual recurring revenue"]),
    ("new_arr", "currency", True, ["new ARR", "new business ARR", "ARR added", "added ARR"]),
    ("churned_arr", "currency", True, ["churned ARR", "ARR churn", "ARR churned", "lost ARR",
                                       "ARR lost"]),
    ("closed_won_arr", "currency", True, ["closed won ARR", "closed-won ARR", "won ARR",
                                          "ARR closed won"]),
    ("open_pipeline_arr", "currency", True, ["open pipeline ARR", "open ARR pipeline",
                                             "current open pipeline ARR"]),
    ("pipeline_created_arr", "currency", True, ["pipeline created ARR", "created pipeline ARR",
                                                "ARR pipeline created"]),
    ("arr_growth", "percent", False, ["ARR growth", "ARR growth rate", "growth in ARR",
                                      "ARR growth yoy"]),
    ("carr_growth", "percent", False, ["CARR growth", "CARR growth rate", "growth in CARR"]),
    ("revenue", "currency", True, ["revenue", "=sales", "total revenue", "turnover", "net sales",
                                   "net revenue", "sales revenue", "total sales", "top line"]),
    ("revenue_growth", "percent", False, ["revenue growth", "sales growth", "growth in revenue",
                                          "revenue growth rate", "turnover growth"]),
    ("recurring_revenue", "currency", True, ["recurring revenue", "subscription revenue",
                                             "SaaS revenue", "contracted recurring revenue"]),
    ("bookings", "currency", True, ["bookings", "booking", "total bookings", "gross bookings"]),
    ("new_bookings", "currency", True, ["new bookings", "total new bookings",
                                        "new business bookings"]),
    ("new_logo_bookings", "currency", True, ["new logo bookings", "new-logo bookings"]),
    ("acv", "currency", True, ["ACV", "annual contract value", "annualised contract value"]),
    ("tcv", "currency", True, ["TCV", "total contract value"]),
    ("contract_value", "currency", True, ["contract value", "contract size"]),
    # churn: a COUNT of customers lost and a share of REVENUE lost are different figures, and
    # gross revenue churn is not net. The bare word stays generic ("churn", the parent).
    ("churn", "percent", False, ["churn", "churn rate", "attrition", "attrition rate"]),
    ("logo_churn", "percent", False, ["logo churn", "customer churn", "logo churn rate",
                                      "customer churn rate", "customer attrition",
                                      "logo attrition", "customers churned", "logos churned",
                                      "logos lost", "customers lost"]),
    ("revenue_churn", "percent", False, ["revenue churn", "revenue churn rate", "dollar churn",
                                         "revenue attrition"]),
    ("gross_revenue_churn", "percent", False, ["gross revenue churn", "gross churn",
                                               "gross dollar churn", "gross churn rate"]),
    ("net_revenue_churn", "percent", False, ["net revenue churn", "net churn", "net dollar churn",
                                             "net churn rate"]),
    ("nrr", "percent", False, ["NRR", "net revenue retention", "net retention",
                               "net dollar retention", "NDR", "net revenue retention rate"]),
    ("grr", "percent", False, ["GRR", "gross revenue retention", "gross retention",
                               "gross dollar retention", "gross retention rate"]),
    ("gross_margin", "percent", False, ["gross margin", "GM", "GP", "gross margin %",
                                        "gross profit margin"]),
    ("gross_profit", "currency", True, ["gross profit", "gross income", "gross margin dollars"]),
    ("depreciation_amortisation", "currency", True, ["depreciation and amortisation", "D&A",
                                                     "depreciation and amortization"]),
    ("total_assets", "currency", True, ["total assets"]),
    ("total_liabilities", "currency", True, ["total liabilities"]),
    ("total_equity_liabilities", "currency", True, ["total equity and liabilities"]),
    ("shareholders_equity", "currency", True, ["equity", "total equity", "shareholders equity",
                                               "stockholders equity"]),
    ("inventory", "currency", True, ["inventory", "inventories"]),
    ("accounts_receivable", "currency", True, ["accounts receivable", "trade receivables",
                                               "trade debtors"]),
    ("accounts_payable", "currency", True, ["accounts payable", "trade payables",
                                            "trade creditors"]),
    ("goodwill", "currency", True, ["goodwill"]),
    ("personnel_cost", "currency", True, ["personnel costs", "staff costs", "employee costs"]),
    ("ebitda", "currency", True, ["EBITDA", "earnings before interest tax depreciation and "
                                  "amortisation", "reported EBITDA"]),
    ("ebitda_adjusted", "currency", True, ["adjusted EBITDA", "EBITDA adjusted", "Adj EBITDA",
                                           "underlying EBITDA", "normalised EBITDA",
                                           "pro forma adjusted EBITDA", "EBITDA before exceptionals"]),
    ("ebitda_margin", "percent", False, ["EBITDA margin", "EBITDA %", "EBITDA margin %"]),
    ("operating_profit", "currency", True, ["trading profit", "operating profit", "operating income", "EBIT",
                                            "profit from operations"]),
    ("operating_loss", "currency", True, ["operating loss", "loss from operations"]),
    ("net_income", "currency", True, ["net income", "net profit", "profit after tax", "PAT",
                                      "profit for the year", "net earnings"]),
    ("net_loss", "currency", True, ["net loss", "loss for the year", "loss after tax"]),
    ("opex", "currency", True, ["opex", "operating expenses", "operating costs",
                                "operating expenditure"]),
    ("sales_marketing_spend", "currency", True, ["S&M spend", "sales and marketing spend",
                                                 "sales and marketing expense",
                                                 "sales and marketing costs", "S&M expense", "=S&M",
                                                 "=sales and marketing"]),
    ("ga_expense", "currency", True, ["G&A", "G&A spend", "G&A expense", "G&A costs",
                                      "general and administrative", "general and administrative "
                                      "expense", "general and administrative costs"]),
    ("rd_expense", "currency", True, ["R&D", "R&D spend", "R&D expense", "R&D costs",
                                      "research and development", "research and development "
                                      "expense"]),
    ("cogs", "currency", True, ["COGS", "cost of goods sold", "cost of sales", "cost of revenue"]),
    ("interest_costs", "currency", True, ["interest costs", "interest expense", "finance costs",
                                          "interest charges", "net interest"]),
    ("capitalised_development", "currency", True, ["capitalised development",
                                                   "capitalised development costs",
                                                   "capitalised R&D", "development costs "
                                                   "capitalised"]),
    ("headcount", "count", False, ["headcount", "employees", "number of employees", "staff",
                                   "team size", "staff numbers", "employee count",
                                   "head count", "total headcount"]),
    ("fte", "count", False, ["FTE", "FTEs", "full time equivalent", "full time equivalents",
                             "full-time equivalent employees"]),
    ("contractors", "count", False, ["contractors", "contractor headcount", "contingent workers",
                                     "number of contractors"]),
    ("cac", "currency", True, ["CAC", "customer acquisition cost", "cost of customer acquisition"]),
    ("cac_payback", "months", False, ["CAC payback", "CAC payback period", "payback period",
                                      "payback months"]),
    ("ltv", "currency", True, ["LTV", "lifetime value", "customer lifetime value", "CLV", "CLTV"]),
    ("ltv_cac", "ratio", False, ["LTV/CAC", "LTV to CAC", "LTV CAC ratio", "LTV:CAC"]),
    ("pipeline_value", "currency", True, ["=pipeline", "pipeline value", "total pipeline",
                                          "open pipeline", "qualified pipeline",
                                          "pipeline coverage value", "sales pipeline"]),
    ("win_rate", "percent", False, ["win rate", "close rate", "win ratio", "closed won rate",
                                    "win rate %"]),
    ("price", "currency", True, ["price", "pricing", "unit price", "list price", "average price"]),
    ("annual_fee", "currency", True, ["annual fee", "annual subscription fee", "annual licence fee"]),
    # users: monthly / daily / active / registered users and seats are different counts.
    ("users", "count", False, ["users", "user count", "number of users", "total users"]),
    ("mau", "count", False, ["MAU", "MAUs", "monthly active users", "monthly active user"]),
    ("dau", "count", False, ["DAU", "DAUs", "daily active users", "daily active user"]),
    ("active_users", "count", False, ["active users", "number of active users",
                                      "active user count"]),
    ("registered_users", "count", False, ["registered users", "number of registered users",
                                          "registered user count", "signed up users"]),
    ("seats", "count", False, ["seats", "licensed seats", "paid seats", "seat count",
                               "number of seats", "licences sold", "licenses sold"]),
    # customers / clients / logos: kept apart (a logo can be a group of customer accounts, a
    # client of a services line is not a product customer); `children` links them for reads.
    ("customers", "count", False, ["customers", "customer count", "active customers",
                                   "number of customers"]),
    ("clients", "count", False, ["clients", "client count", "number of clients",
                                 "active clients"]),
    ("logos", "count", False, ["logos", "customer logos", "logo count", "number of logos"]),
    ("cash", "currency", True, ["cash", "cash balance", "cash and cash equivalents",
                                "cash at bank", "cash position"]),
    ("net_debt", "currency", True, ["net debt", "net financial debt"]),
    ("nwc", "currency", True, ["NWC", "net working capital", "working capital"]),
    ("free_cash_flow", "currency", True, ["free cash flow", "FCF"]),
    ("capex", "currency", True, ["capex", "capital expenditure", "capital expenditures", "capital spend",
                                     "capital spending", "capital investment"]),
    ("burn", "currency", True, ["burn", "burn rate", "net burn", "monthly burn", "cash burn"]),
    ("runway", "months", False, ["runway", "cash runway"]),
    ("enterprise_value", "currency", True, ["EV", "enterprise value"]),
    ("equity_value", "currency", True, ["equity value", "market capitalisation", "market cap"]),
    ("market_size", "currency", True, ["market size", "addressable market", "market opportunity"]),
    ("tam", "currency", True, ["TAM", "total addressable market"]),
    ("capital_raised", "currency", True, ["capital raised", "funds raised", "amount raised",
                                          "total raised", "funding raised"]),
    ("aum", "currency", True, ["AUM", "funds under management", "assets under management"]),
    ("rule_of_40", "score", False, ["rule of 40", "rule of forty", "R40"]),
    ("premiums", "currency", True, ["premiums", "premium", "gross written premium", "GWP",
                                    "total premiums", "premium income"]),
    ("premium_growth", "percent", False, ["premium growth", "premiums growth", "growth in premiums",
                                          "GWP growth"]),
    ("shares", "count", False, ["=shares", "=share", "total shares", "shares outstanding", "share count",
                                "issued shares"]),
    ("share_options", "count", False, ["share options", "total share options", "options "
                                       "outstanding", "option pool"]),
    ("ownership", "percent", False, ["ownership", "shareholding", "share capital %",
                                     "equity stake", "stake"]),
    ("nps", "score", False, ["NPS", "net promoter score"]),
    ("arpu", "currency", True, ["ARPU", "ARPA", "average revenue per user",
                                "average revenue per account"]),
    ("deferred_revenue", "currency", True, ["deferred revenue", "unearned revenue"]),
    ("backlog", "currency", True, ["backlog", "order backlog", "RPO",
                                   "remaining performance obligations"]),
    ("dso", "days", False, ["DSO", "days sales outstanding"]),
    # carve-out / separation figures (G1): a TSA fee is monthly, its term is in months, a stranded
    # cost is not a standalone cost; the generic headcount stays `headcount`.
    ("it_run_rate_cost", "currency", True, ["IT run rate cost", "IT run rate", "IT run-rate cost",
                                            "annual IT run rate cost", "IT run cost",
                                            "run rate IT cost", "IT operating run rate",
                                            # "run rate" is a basis cue and is stripped first,
                                            # so the residue "IT cost" must name it too
                                            "IT cost", "IT costs", "annual IT cost",
                                            # cg49: how carve-out analyses name the same figure
                                            "standalone IT run rate", "standalone IT cost",
                                            "IT operating budget", "IT operating expense",
                                            "technology operating expense",
                                            "technology operating budget", "IT burden"]),
    ("tsa_monthly_fee", "currency", True, ["TSA monthly fee", "monthly TSA fee", "TSA fee",
                                           "monthly TSA charge", "TSA monthly charge",
                                           "TSA monthly cost", "TSA charge per month"]),
    ("tsa_duration_months", "months", False, ["TSA duration", "TSA duration months", "TSA term",
                                              "TSA term months", "TSA length", "TSA period",
                                              "duration of TSA"]),
    ("licence_cost", "currency", True, ["licence cost", "license cost", "licence costs",
                                        "software licence cost", "software license cost",
                                        "licensing cost", "licence fee"]),
    ("one_time_separation_cost", "currency", True, ["one time separation cost",
                                                    "one-time separation cost",
                                                    "one off separation cost", "separation cost",
                                                    "one time separation costs",
                                                    "cost to separate", "TSA one time", "TSA one off", "TSA one time fee",
                                                    "TSA one time cost", "TSA one time charge",
                                                    "TSA one off fee", "TSA one off cost",
                                                    # cg49
                                                    "one off cost", "one time cost",
                                                    "one time spend", "one off spend",
                                                    "separation spend",
                                                    "technology separation cost",
                                                    "one time separation cash"]),
    ("stranded_cost", "currency", True, ["stranded cost", "stranded costs", "stranded overhead"]),
    ("loaded_cost", "currency", True, ["loaded cost", "fully loaded cost",
                                       "fully loaded cost per FTE", "loaded cost per head"]),
    ("standalone_headcount", "count", False, ["standalone headcount", "stand alone headcount",
                                              "standalone FTE", "standalone FTEs",
                                              "standalone staff", "standalone team size"]),
    ("standalone_cost", "currency", True, ["standalone cost", "standalone costs",
                                           "stand alone cost", "standalone cost base"]),
    ("dis_synergies", "currency", True, ["dis-synergies", "dis synergies", "dissynergies",
                                         "disynergies", "dis-synergy"]),
]

# A parent names a family of related but DIFFERENT measures: never one slot, only an explicit
# read expansion (`children`, `observations(include_children=True)`).
_PARENT: Dict[str, str] = {
    "mau": "users", "dau": "users", "active_users": "users", "registered_users": "users",
    "seats": "users",
    "logo_churn": "churn", "revenue_churn": "churn", "gross_revenue_churn": "churn",
    "net_revenue_churn": "churn",
    "clients": "customers", "logos": "customers",
}

_STOP = {"total", "the", "of", "in", "for", "and", "a", "an", "to", "by", "per"}
# words that end in "s" but are not plurals (stemming them would merge or mangle words)
_NOT_PLURAL = {"news", "series", "species", "lens", "canvas", "atlas", "bias", "chassis", "gas",
               "sales", "plus", "bonus", "status", "analysis", "basis", "always", "towards"}
_ADJ = re.compile(r"\b(?:adjusted|adj|underlying|normali[sz]ed)\b\.?", re.IGNORECASE)


def _fold(text: str) -> str:
    t = (text or "").lower().replace("&", " and ")
    t = re.sub(r"\br\s+and\s+d\b", "rd", t)                 # R&D -> rd
    t = re.sub(r"\bs\s+and\s+m\b", "sales and marketing", t)
    t = re.sub(r"\bg\s+and\s+a\b", "general and administrative", t)
    t = re.sub(r"(?<=i)z(?=ed\b|ing\b|ation\b)", "s", t)    # capitalized -> capitalised
    t = re.sub(r"(?<=\w)'s\b", "s", t)
    t = t.replace("%", " pct ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return t.strip()


def _stem(tok: str) -> str:
    if tok in _NOT_PLURAL:
        return tok
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def _tokens(text: str) -> List[str]:
    return [_stem(t) for t in _fold(text).split()]


class MeasureMatch(NamedTuple):
    measure: str            # canonical slot id
    resolved: bool          # a seeded measure named it (False: the phrase's own slug)
    base: Optional[str]     # the seeded id (without dimension / adjusted), if any
    qualifier: Optional[str]   # the dimension suffix after ":", if any
    adjusted: bool
    unit: Optional[str]
    currency: bool


_BY_ID: Dict[str, Tuple[str, bool]] = {i: (u, c) for i, u, c, _ in _SEED}
# (token tuple, id) longest first; the id itself is a synonym.
_SYN: List[Tuple[Tuple[str, ...], str, bool]] = []
for _id, _u, _c, _syns in _SEED:
    _own = _id.replace("_", " ")
    for _s in set(_syns) | ({_own} if _own not in {x.lstrip("=") for x in _syns} else set()):
        _exact_only = _s.startswith("=")            # "=pipeline": the whole phrase only
        _tk = tuple(_tokens(_s.lstrip("=")))
        if _tk:
            _SYN.append((_tk, _id, _exact_only))
_SYN.sort(key=lambda x: (-len(x[0]), x[1]))
_EXACT: Dict[Tuple[str, ...], str] = {}
for _tk, _id, _eo in _SYN:
    _EXACT.setdefault(_tk, _id)
_SYN = [(tk, i) for tk, i, eo in _SYN if not eo]


def seeded() -> List[str]:
    return [i for i, _, _, _ in _SEED]


def parent(measure_id: str) -> Optional[str]:
    """The family a seeded measure belongs to ("mau" -> "users"), or None."""
    return _PARENT.get((measure_id or "").split(":", 1)[0])


def children(measure_id: str) -> List[str]:
    """The measures a parent's family holds ("users" -> mau, dau, ...), for an explicit read
    expansion. Never the same slot."""
    base = (measure_id or "").split(":", 1)[0]
    return sorted(k for k, v in _PARENT.items() if v == base)


def hints(measure_id: str) -> Dict[str, Any]:
    """The unit / currency hint of a (possibly qualified or adjusted) measure id; {} if unknown."""
    base = (measure_id or "").split(":", 1)[0]
    if base in _BY_ID:
        u, c = _BY_ID[base]
        return {"unit": u, "currency": c}
    if base.endswith("_adjusted") and base[:-9] in _BY_ID:
        u, c = _BY_ID[base[:-9]]
        return {"unit": u, "currency": c}
    return {}


def _slug(tokens: List[str]) -> str:
    return "_".join(tokens)


def _strip_context(text: str, basis: Optional[str] = None) -> Tuple[str, bool]:
    """Remove period expressions and basis cue words, report whether 'adjusted' was said.
    With an explicit `basis`, only the cue words that SAY that basis are removed: the others
    are part of the measure's name ("new revenue target" recorded as an actual)."""
    from . import periods as P
    residue, _p, _basis = P.strip(text, only_basis=basis)
    return _ADJ.sub(" ", residue), bool(_ADJ.search(residue))


def normalise_measure(text: str, *, basis: Optional[str] = None,
                      adjusted: bool = False) -> MeasureMatch:
    """The canonical measure for a phrase (see the module doc). Never raises; empty -> ''.

    `basis`: the slot's basis when the caller named it: cue words for a DIFFERENT basis stay in
    the measure. `adjusted`: an "adjusted" said elsewhere (a basis column reading "Adjusted").
    Period words are cut whatever the fiscal year, so the measure does not depend on it."""
    canon = re.fullmatch(r"([a-z0-9_]+)(?::([a-z0-9_]+))?", (text or "").strip())
    if canon and ("_" in text or ":" in text):              # already a canonical id: idempotent
        head = canon.group(1)
        base = head[:-9] if head.endswith("_adjusted") and head[:-9] in _BY_ID else head
        if base in _BY_ID:
            if adjusted and base == head and not base.endswith("_adjusted"):
                return _done(base, canon.group(2), True)
            u, c = _BY_ID[base]
            return MeasureMatch(text.strip(), True, base, canon.group(2), base != head, u, c)
    residue, said = _strip_context(text or "", basis)
    adjusted = adjusted or said
    toks = _tokens(residue)
    if not toks:
        return MeasureMatch("", False, None, None, adjusted, None, False)
    if tuple(toks) in _EXACT:
        mid = _EXACT[tuple(toks)]
        return _done(mid, None, adjusted)
    best: Optional[Tuple[int, int, str, int]] = None        # (-len, start, id, end)
    for tk, mid in _SYN:
        n = len(tk)
        for i in range(0, len(toks) - n + 1):
            if tuple(toks[i:i + n]) == tk:
                cand = (-n, i, mid, i + n)
                if best is None or cand[:2] < best[:2]:
                    best = cand
                break
    if best is None:
        slug = _slug([t for t in toks if t not in _STOP]) or _slug(toks)
        return MeasureMatch(slug + ("_adjusted" if adjusted else ""), False, None, None,
                            adjusted, None, False)
    _, i, mid, j = best
    left = [t for t in toks[:i] + toks[j:] if t not in _STOP]
    if _EXACT.get(tuple(left)) == mid:                  # "Annual Recurring Revenue (ARR)"
        left = []
    rest = list(dict.fromkeys(left))                    # word ORDER kept: no bag collisions
    return _done(mid, _slug(rest) or None, adjusted)


def _done(mid: str, qualifier: Optional[str], adjusted: bool) -> MeasureMatch:
    base = mid
    if adjusted and mid.endswith("_adjusted") is False:
        mid = mid + "_adjusted"
    out = mid + (":" + qualifier if qualifier else "")
    u, c = _BY_ID.get(base, (None, False))
    return MeasureMatch(out, True, base, qualifier, adjusted or base.endswith("_adjusted"), u, c)
