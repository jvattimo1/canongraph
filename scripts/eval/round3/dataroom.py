"""Two FICTIONAL diligence data rooms for Round 3 (DEAL_A, DEAL_B) — world first, documents second.

Honesty rules (same as the deal-flow corpus, tests/eval/dealflow/README.md):
  1. A seeded, structured WORLD is built first (`build_worlds`, frozen to worlds.json). Documents are
     rendered FROM it (`plan`), each recording the facts it states; gold answers are computed FROM it
     (questions.py) — never from CanonGraph output.
  2. Realistic noise that a graph might help with and grep might not: every supplier has a legal
     name (contract register), a trading name (application inventory, technology DD report, CTO call)
     and a short code (board minutes); every customer has a legal name (ARR cube), a brand (CIM,
     management call) and a code; the two rooms share four suppliers, five customers and one
     expert; the sell-side bankers are bankers of the FUND (deal-flow) world, so a deal links to
     the fund's deal flow. Each room has an UPDATE batch received later (plan v2 with some figures
     changed, a QoE report that conflicts with management, a second management call) and planted
     call-vs-document disagreements.
  3. No real data: names come from names_round3.json (invented tokens filtered against the private
     denylist and the system word lists) plus ordinary first names; numbers are random.

    python scripts/eval/round3/dataroom.py --freeze             # rewrite worlds.json
    python scripts/eval/round3/dataroom.py --out DIR [--manifest M]   # render both rooms under DIR
"""
from __future__ import annotations

import datetime as dt
import email.message
import email.utils
import hashlib
import io
import json
import os
import random
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tests.eval.dealflow import world as DFW                 # noqa: E402
from tests.eval.dealflow.render import _pdf_bytes             # noqa: E402

try:
    from . import names as N                                  # package import (tests)
except ImportError:                                           # script run
    sys.path.insert(0, HERE)
    import names as N                                         # type: ignore  # noqa: E402

WORLDS_JSON = os.path.join(HERE, "worlds.json")
VERSION = 1
SEED = 5_202_610

FIRST = ["Amara", "Bruno", "Celeste", "Dmitri", "Esther", "Farah", "Gideon", "Helena", "Ivo",
         "Joanna", "Lorenzo", "Mei", "Nikhil", "Odette", "Pavel", "Rosalind", "Hugo", "Ingrid",
         "Kwame", "Lucia", "Omar", "Paloma", "Ravi", "Saskia", "Tariq", "Ursula", "Vikram", "Zoe",
         "Anika", "Diego", "Yusuf", "Leila", "Marta", "Rohan", "Sinead", "Tobias", "Claire", "Arjun"]

# supplier categories: (category, legal-name word, trading word, system function)
CATEGORIES = [
    ("Cloud hosting", "Cloud Hosting", "Cloud", "Hosting Platform"),
    ("Payments", "Payments", "Pay", "Payment Gateway"),
    ("Telematics data", "Telematics", "Telematics", "Telematics Feed"),
    ("CRM", "Software", "CRM", "Customer Hub"),
    ("Payroll", "Payroll Bureau", "Payroll", "Payroll"),
    ("Mapping API", "Geodata", "Maps", "Routing Engine"),
    ("Messaging", "Communications", "Messaging", "Notification Service"),
    ("Security operations", "Security", "Secure", "Security Monitoring"),
    ("ERP", "Business Systems", "ERP", "Finance Ledger"),
    ("Data warehouse", "Data", "Data", "Analytics Warehouse"),
    ("Support desk", "Service Systems", "Desk", "Support Desk"),
    ("Identity", "Identity", "ID", "Single Sign-On"),
]

DEALS = {
    "deal_a": {"letter": "A", "sector": "dispatch and route-planning software for freight carriers",
               "products": ["Dispatch", "Route Planner", "Load Analytics", "Driver App"],
               "cust_suffix": ["Freight Inc.", "Logistics LLC", "Haulage Inc.", "Transport Group Inc.",
                               "Carriers LLC"],
               "received": "2026-08-03", "update": "2026-09-14", "close": "2026-12-15",
               "competitor_word": "Fleet Software"},
    "deal_b": {"letter": "B", "sector": "practice-management software for veterinary clinic groups",
               "products": ["Practice Manager", "Client Portal", "Inventory", "Telehealth"],
               "cust_suffix": ["Veterinary Group Inc.", "Animal Hospitals LLC", "Pet Clinics Inc.",
                               "Vet Partners LLC", "Animal Health Inc."],
               "received": "2026-08-17", "update": "2026-09-21", "close": "2027-01-29",
               "competitor_word": "Vet Systems"},
}
N_SUPPLIERS = 10
N_SHARED_SUPPLIERS = 4
N_CUSTOMERS = 20
N_SHARED_CUSTOMERS = 5
FY = ["FY24A", "FY25A", "FY26B", "FY27P"]
PLAN_METRICS = ["Revenue ($k)", "Gross margin (%)", "EBITDA ($k)", "Adjusted EBITDA ($k)",
                "Headcount (year-end)", "Recurring revenue (%)"]
CHANGED_IN_V2 = [("Revenue ($k)", "FY26B"), ("EBITDA ($k)", "FY26B"),
                 ("Adjusted EBITDA ($k)", "FY26B"), ("Headcount (year-end)", "FY26B"),
                 ("Revenue ($k)", "FY27P")]


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _iso(d: dt.date) -> str:
    return d.isoformat()


def _plus(s: str, days: int) -> str:
    return _iso(_d(s) + dt.timedelta(days=days))


def _fmt_k(v: float) -> str:
    return f"{int(round(v)):,}"


def _fmt_date(s: str) -> str:
    d = _d(s)
    return f"{d.day} {d.strftime('%B')} {d.year}"


# ── world ────────────────────────────────────────────────────────────────────────────────────────

class _Pool:
    """Hands out invented tokens without repetition."""

    def __init__(self, names: Dict[str, List[str]], rng: random.Random):
        self.left = {k: list(v) for k, v in names.items() if isinstance(v, list) and not k.startswith("_")}
        for v in self.left.values():
            rng.shuffle(v)
        self.first = list(FIRST)
        rng.shuffle(self.first)

    def take(self, kind: str) -> str:
        if not self.left[kind]:
            raise RuntimeError(f"name pool exhausted: {kind}")
        return self.left[kind].pop()

    def person(self) -> Dict[str, str]:
        if not self.first:
            self.first = list(FIRST)
        first = self.first.pop()
        last = self.take("surnames")
        return {"first": first, "last": last, "name": f"{first} {last}"}


def _initials(*words: str) -> str:
    return "".join(w[0] for w in " ".join(words).split() if w[0].isalpha()).upper()


def _supplier(pool: _Pool, cat: Tuple[str, str, str, str], sid: str) -> Dict[str, Any]:
    stem = pool.take("company_stems")
    legal = f"{stem} {cat[1]} Inc."
    trading = f"{stem} {cat[2]}"
    return {"id": sid, "category": cat[0], "legal": legal, "trading": trading,
            "code": _initials(stem, cat[1]) + "X"[:max(0, 3 - len(_initials(stem, cat[1])))],
            "system_fn": cat[3]}


def _fund_links(fund: Dict[str, Any], rng: random.Random, received: str, avoid: set) -> Dict[str, Any]:
    """A sell-side bank (a FUND-world firm) and two of its bankers active at `received`, chosen so
    the lead banker has sent the fund deals before (the cross-corpus link)."""
    deals = fund["deals"]
    by_banker: Dict[str, int] = {}
    for d in deals:
        for b in d["bankers"]:
            by_banker[b] = by_banker.get(b, 0) + 1
    firms = {f["id"]: f for f in fund["firms"]}
    cands = []
    for b in fund["bankers"]:
        fid = DFW.firm_of(b, received)
        if not fid or b["id"] in avoid or by_banker.get(b["id"], 0) < 3:
            continue
        mates = [m for m in fund["bankers"] if m["id"] != b["id"] and m["id"] not in avoid
                 and DFW.firm_of(m, received) == fid]
        if mates:
            cands.append((b, fid, mates))
    cands.sort(key=lambda x: x[0]["id"])
    b, fid, mates = cands[rng.randrange(len(cands))]
    mates.sort(key=lambda m: m["id"])
    mate = mates[rng.randrange(len(mates))]
    firm_now = DFW.firm_name_at(firms[fid], received)
    return {"firm_id": fid, "firm_name": firm_now["name"], "firm_domain": firm_now["domain"],
            "lead_banker": b["id"], "lead_banker_name": b["name"],
            "second_banker": mate["id"], "second_banker_name": mate["name"]}


def build_worlds(fund: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    fund = fund or DFW.load_world()
    names = N.load()
    rng = random.Random(SEED)
    pool = _Pool(names, rng)
    team = {t["id"]: t for t in fund["team"]}
    # shared things first
    cats = list(CATEGORIES)
    rng.shuffle(cats)
    shared_sup = [_supplier(pool, cats[i], f"S{i + 1:02d}") for i in range(N_SHARED_SUPPLIERS)]
    shared_cust = []
    for i in range(N_SHARED_CUSTOMERS):
        stem = pool.take("company_stems")
        brand = pool.take("company_stems")
        shared_cust.append({"legal": f"{stem} Holdings Inc.", "brand": f"{brand} Group"})
    expert = pool.person()
    competitor = pool.take("company_stems")
    expert.update({"former_employer": f"{competitor} Software Group", "former_role": "Chief Revenue Officer",
                   "years": 6})
    operating_partner = pool.person()
    operating_partner.update({"title": "Operating Partner"})
    network = {"firm": f"{pool.take('firm_words')} Expert Network", "associate": pool.person()}
    worlds: Dict[str, Any] = {"version": VERSION, "seed": SEED, "fund_world_version": fund.get("version"),
                              "fund_name": fund["fund"]["name"], "fund_domain": fund["fund"]["domain"],
                              "operating_partner": operating_partner, "expert": expert,
                              "expert_network": network, "deals": {}}
    used_bankers: set = set()
    for key, spec in DEALS.items():
        r = random.Random(f"{SEED}-{key}")
        w: Dict[str, Any] = {"key": key, "letter": spec["letter"], "sector": spec["sector"],
                             "received": spec["received"], "update": spec["update"],
                             "close": spec["close"]}
        stem = pool.take("company_stems")
        w["target"] = {"legal": f"{stem} Technologies Inc.", "brand": stem}
        w["codename"] = f"Project {pool.take('codenames')}"
        w["management"] = {role: pool.person() for role in ("CEO", "CFO", "CTO", "COO")}
        w["fund_team"] = {"partner": team["T02"]["name"], "vp": team["T08"]["name"],
                          "associate": team["T10"]["name"],
                          "partner_email": team["T02"]["email"], "vp_email": team["T08"]["email"],
                          "associate_email": team["T10"]["email"]}
        w["sell_side"] = _fund_links(fund, r, spec["received"], used_bankers)
        used_bankers |= {w["sell_side"]["lead_banker"], w["sell_side"]["second_banker"]}
        w["advisors"] = {"tech_dd": f"{pool.take('firm_words')} Technology Advisory",
                         "qoe": f"{pool.take('firm_words')} & Partners"}
        w["competitor"] = f"{expert['former_employer']}" if key == "deal_a" else \
            f"{pool.take('company_stems')} {spec['competitor_word']}"
        # suppliers: 4 shared + 6 own
        own_cats = [c for c in cats[N_SHARED_SUPPLIERS:]]
        r.shuffle(own_cats)
        sups = [dict(s, shared=True) for s in shared_sup]
        for i in range(N_SUPPLIERS - N_SHARED_SUPPLIERS):
            s = _supplier(pool, own_cats[i], f"{spec['letter']}{i + 1:02d}")
            s["shared"] = False
            sups.append(s)
        codes = set()
        for s in sups:                     # short codes unique within a room
            c = s["code"]
            while c in codes:
                c = c + "2"
            s["code"] = c
            codes.add(c)
        w["suppliers"] = sups
        _build_contracts_systems(w, r, pool)
        _build_customers(w, r, pool, shared_cust, spec)
        _build_financials(w, r)
        _build_calls(w, r)
        worlds["deals"][key] = w
    _check(worlds)
    return worlds


def _build_contracts_systems(w: Dict[str, Any], r: random.Random, pool: _Pool) -> None:
    close = w["close"]
    horizon = _plus(close, 365)
    for attempt in range(200):
        contracts, systems = [], []
        n = 0
        for s in w["suppliers"]:
            n += 1
            start = _iso(dt.date(r.choice([2021, 2022, 2023, 2024]), r.randint(1, 12), 1))
            end_year = r.choice([2026, 2027, 2027, 2028, 2029])
            end = _iso(dt.date(end_year, r.randint(1, 12), 28))
            if end <= w["received"]:
                end = _iso(dt.date(2027, r.randint(1, 12), 28))
            contracts.append({"id": f"C-{w['letter']}-{100 + 7 * n}", "supplier": s["id"],
                              "annual_k": r.randrange(40, 900, 5), "start": start, "end": end,
                              "coc": r.random() < 0.4, "notice_days": r.choice([30, 60, 90, 180]),
                              "auto_renew": r.random() < 0.5})
        tiers = [1, 1, 1, 2, 2, 2, 2, 3, 3, 3]
        r.shuffle(tiers)
        for i, (s, c) in enumerate(zip(w["suppliers"], contracts)):
            systems.append({"name": f"{w['target']['brand']} {s['system_fn']}", "supplier": s["id"],
                            "contract": c["id"], "tier": tiers[i],
                            "hosting": r.choice(["Vendor hosted", "Our cloud tenancy", "Data centre (legacy)"])})
        risk = {s["id"]: r.choice(["LOW", "LOW", "MEDIUM", "MEDIUM", "HIGH"]) for s in w["suppliers"]}
        prods = []
        for p in DEALS[w["key"]]["products"]:
            deps = sorted(r.sample(range(len(systems)), r.randint(2, 4)))
            prods.append({"name": f"{w['target']['brand']} {p}", "systems": [systems[i]["name"] for i in deps]})
        # constraints that keep every gold set informative (non-empty, not everything)
        coc_sys = [x for x, c in zip(systems, contracts) if c["coc"]]
        high = {k for k, v in risk.items() if v == "HIGH"}
        high_sys = {x["name"] for x in systems if x["supplier"] in high}
        prod_high = [p for p in prods if set(p["systems"]) & high_sys]
        t1_exp = [x for x, c in zip(systems, contracts) if x["tier"] == 1 and c["end"] <= horizon]
        if not (2 <= len(coc_sys) <= 5 and 2 <= len(high) <= 3 and 1 <= len(prod_high) <= 3
                and 1 <= len(t1_exp) <= 2):
            continue
        used_sys = {n for p in prods for n in p["systems"]}
        if len(used_sys) < 7:
            continue
        w["contracts"], w["systems"], w["supplier_risk"], w["products"] = contracts, systems, risk, prods
        return
    raise RuntimeError("could not satisfy contract/system constraints")


def _build_customers(w, r: random.Random, pool: _Pool, shared, spec) -> None:
    custs = []
    for i, sc in enumerate(shared):
        custs.append({"legal": sc["legal"], "brand": sc["brand"], "shared": True})
    suffixes = spec["cust_suffix"]
    for i in range(N_CUSTOMERS - len(shared)):
        stem = pool.take("company_stems")
        brand = pool.take("company_stems")
        custs.append({"legal": f"{stem} {suffixes[i % len(suffixes)]}", "brand": brand, "shared": False})
    r.shuffle(custs)
    prods = [p["name"] for p in w["products"]]
    for i, c in enumerate(custs):
        c["code"] = f"CU-{w['letter']}{i + 1:03d}"
        total25 = round(r.lognormvariate(6.9, 0.85) / 5) * 5 + 40        # $k
        growth = r.uniform(0.85, 1.25)
        total24 = round(total25 / growth / 5) * 5
        k = r.randint(1, 3)
        ps = r.sample(prods, k)
        wts = [r.random() + 0.2 for _ in ps]
        sw = sum(wts)
        split25 = [round(total25 * x / sw / 5) * 5 for x in wts]
        split25[0] += total25 - sum(split25)
        split24 = [round(total24 * x / sw / 5) * 5 for x in wts]
        split24[0] += total24 - sum(split24)
        c["arr"] = {"FY24": {p: v for p, v in zip(ps, split24)}, "FY25": {p: v for p, v in zip(ps, split25)}}
        c["arr_total"] = {"FY24": total24, "FY25": total25}
    w["customers"] = custs


def _build_financials(w, r: random.Random) -> None:
    arr25 = sum(c["arr_total"]["FY25"] for c in w["customers"])
    rec_pct_cim = r.choice([78, 81, 84, 86])
    rev25 = round(arr25 / (rec_pct_cim / 100.0))
    rev24 = round(rev25 / r.uniform(1.12, 1.30))
    gm = [round(r.uniform(66, 74), 1), round(r.uniform(68, 76), 1), round(r.uniform(70, 77), 1),
          round(r.uniform(71, 78), 1)]
    ebitda_m = [r.uniform(0.14, 0.20), r.uniform(0.17, 0.24), r.uniform(0.20, 0.27), r.uniform(0.23, 0.30)]
    rev26 = round(rev25 * r.uniform(1.15, 1.25))
    rev27 = round(rev26 * r.uniform(1.15, 1.22))
    rev = [rev24, rev25, rev26, rev27]
    ebitda = [round(x * m) for x, m in zip(rev, ebitda_m)]
    addbacks = [round(r.uniform(300, 900)) for _ in FY]
    adj = [e + a for e, a in zip(ebitda, addbacks)]
    hc = [r.randint(150, 230)]
    for _ in range(3):
        hc.append(hc[-1] + r.randint(12, 30))
    plan_v1 = {m: {} for m in PLAN_METRICS}
    for i, p in enumerate(FY):
        plan_v1["Revenue ($k)"][p] = rev[i]
        plan_v1["Gross margin (%)"][p] = gm[i]
        plan_v1["EBITDA ($k)"][p] = ebitda[i]
        plan_v1["Adjusted EBITDA ($k)"][p] = adj[i]
        plan_v1["Headcount (year-end)"][p] = hc[i]
        plan_v1["Recurring revenue (%)"][p] = rec_pct_cim if p == "FY25A" else \
            (rec_pct_cim - 2 if p == "FY24A" else min(95, rec_pct_cim + (2 if p == "FY26B" else 4)))
    plan_v2 = json.loads(json.dumps(plan_v1))
    churn = sorted(w["customers"], key=lambda c: -c["arr_total"]["FY25"])[r.randint(3, 7)]
    cut = churn["arr_total"]["FY25"]
    plan_v2["Revenue ($k)"]["FY26B"] = rev26 - cut
    plan_v2["EBITDA ($k)"]["FY26B"] = ebitda[2] - round(cut * 0.7)
    plan_v2["Adjusted EBITDA ($k)"]["FY26B"] = adj[2] - round(cut * 0.7)
    plan_v2["Headcount (year-end)"]["FY26B"] = hc[2] - r.randint(6, 12)
    plan_v2["Revenue ($k)"]["FY27P"] = rev27 - round(cut * 1.1)
    qoe_adj25 = adj[1] - round(r.uniform(0.18, 0.35) * addbacks[1] + r.uniform(250, 600))
    rec_pct_qoe = rec_pct_cim - r.choice([5, 6, 7, 9])
    nrr_cim = r.choice([106, 107, 108, 109])
    nrr_call = nrr_cim + r.choice([3, 4, 5])
    w["financials"] = {"plan_v1": plan_v1, "plan_v2": plan_v2, "arr_total_FY25": arr25,
                       "nrr_cim": nrr_cim, "nrr_call": nrr_call, "recurring_pct_cim": rec_pct_cim,
                       "recurring_pct_qoe": rec_pct_qoe, "qoe_adj_ebitda_FY25": qoe_adj25,
                       "addbacks": dict(zip(FY, addbacks))}
    w["churn"] = {"customer_code": churn["code"], "notice_date": _plus(w["received"], -r.randint(10, 25)),
                  "effective": _iso(dt.date(2026, 12, 31))}


def _build_calls(w, r: random.Random) -> None:
    sysmap = {s["supplier"]: s for s in w["systems"]}
    legacy = [s for s in w["systems"] if s["hosting"] == "Data centre (legacy)"] or w["systems"][-1:]
    w["decommission"] = {"system": legacy[0]["name"], "date": _iso(dt.date(2027, r.choice([3, 4, 6]), 30))}
    # renegotiation with a NON-shared supplier (the cross-deal comparison stays on register values)
    own = [s for s in w["suppliers"] if not s["shared"]]
    sup = own[r.randrange(len(own))]
    c = next(x for x in w["contracts"] if x["supplier"] == sup["id"])
    w["renegotiation"] = {"supplier": sup["id"], "contract": c["id"], "old_k": c["annual_k"],
                          "new_k": int(round(c["annual_k"] * r.uniform(1.25, 1.6) / 5) * 5)}
    w["migration"] = {"tdd_pct": r.choice([55, 60, 65]), "cto_claim_pct": 100}
    w["expert_claim"] = {"competitor": w["competitor"], "price_increase_pct": r.choice([8, 10, 12, 15])}
    w["intro"] = {"deal_email_date": _plus(w["received"], -12), "ceo_intro_date": _plus(w["received"], 9),
                  "expert_intro_date": _plus(w["received"], 14)}
    _ = sysmap


def _check(worlds: Dict[str, Any]) -> None:
    a, b = worlds["deals"]["deal_a"], worlds["deals"]["deal_b"]
    sa = {s["legal"] for s in a["suppliers"]}
    sb = {s["legal"] for s in b["suppliers"]}
    assert len(sa & sb) == N_SHARED_SUPPLIERS
    ca = {c["legal"] for c in a["customers"]}
    cb = {c["legal"] for c in b["customers"]}
    assert len(ca & cb) == N_SHARED_CUSTOMERS
    for w in (a, b):
        legal = [s["legal"] for s in w["suppliers"]] + [c["legal"] for c in w["customers"]]
        assert len(set(legal)) == len(legal)


def dump(path: str = WORLDS_JSON) -> Dict[str, Any]:
    w = build_worlds()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(w, f, indent=1, sort_keys=True)
    return w


def load(path: str = WORLDS_JSON) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ── documents ────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Doc:
    corpus: str
    path: str                      # relative to the corpus folder
    fmt: str
    received: str                  # file mtime / import date
    batch: str                     # base | update
    kind: str
    text: str = ""                 # pdf / txt / vtt / eml body
    blocks: List[Any] = field(default_factory=list)       # docx: ("h1"|"h2"|"p"|"table", payload)
    sheets: List[Tuple[str, List[List[Any]]]] = field(default_factory=list)   # xlsx
    eml: Optional[Dict[str, str]] = None
    facts: List[List[Any]] = field(default_factory=list)


def _sup(w, sid):
    return next(s for s in w["suppliers"] if s["id"] == sid)


def _cust(w, code):
    return next(c for c in w["customers"] if c["code"] == code)


def _people_line(p: Dict[str, str], role: str) -> str:
    return f"{p['name']} ({role})"


def plan(worlds: Dict[str, Any]) -> List[Doc]:
    docs: List[Doc] = []
    for key, w in worlds["deals"].items():
        docs += _room(worlds, w)
    return docs


def _room(W: Dict[str, Any], w: Dict[str, Any]) -> List[Doc]:
    key, rec, upd = w["key"], w["received"], w["update"]
    T, m, f = w["target"], w["management"], w["financials"]
    v1 = f["plan_v1"]
    docs: List[Doc] = []
    top = sorted(w["customers"], key=lambda c: -c["arr_total"]["FY25"])
    arr25 = f["arr_total_FY25"]

    # 01 CIM (PDF) — customers by BRAND, headline financials, NRR (CIM value), recurring %
    L = [f"{w['codename']} — Confidential Information Memorandum", "",
         f"Prepared by {w['sell_side']['firm_name']} on behalf of {T['legal']}", f"Date: {_fmt_date(_plus(rec, -20))}", "",
         "1. Overview", "",
         f"{T['brand']} provides {w['sector']}. The company sells four products: "
         + ", ".join(p["name"] for p in w["products"]) + ".",
         f"Headcount at the end of FY25 was {v1['Headcount (year-end)']['FY25A']} employees.", "",
         "2. Management", ""]
    for role in ("CEO", "CFO", "CTO", "COO"):
        L.append(f"- {m[role]['name']}, {role}")
    L += ["", "3. Customers", "",
          f"{T['brand']} serves {len(w['customers'])} customers on multi-year subscriptions. "
          f"FY25 net revenue retention was {f['nrr_cim']}%. Recurring revenue was "
          f"{f['recurring_pct_cim']}% of FY25 revenue.", "",
          "Top ten customers by FY25 ARR (customers are shown by the brand they trade under):", ""]
    for c in top[:10]:
        L.append(f"- {c['brand']}: ${_fmt_k(c['arr_total']['FY25'])}k ARR")
    L += ["", "4. Financial summary ($k, years ending 31 December)", "",
          "Metric                 FY24A        FY25A"]
    for met in ("Revenue ($k)", "EBITDA ($k)", "Adjusted EBITDA ($k)"):
        L.append(f"{met.replace(' ($k)', ''):<22} {_fmt_k(v1[met]['FY24A']):>10}   {_fmt_k(v1[met]['FY25A']):>10}")
    L.append(f"{'Gross margin (%)':<22} {v1['Gross margin (%)']['FY24A']:>10}   {v1['Gross margin (%)']['FY25A']:>10}")
    L += ["", "5. Technology", "",
          f"The platform runs on {len(w['systems'])} core systems; the move from a legacy data centre to "
          "public cloud is under way.", "", "6. Process", "",
          f"Questions to {w['sell_side']['lead_banker_name']} at {w['sell_side']['firm_name']}."]
    # pad so the customer list and the financial summary fall on later pages (page locators matter)
    text = "\n".join(L[:12] + [""] * 44 + L[12:30] + [""] * 30 + L[30:])
    cim = Doc(key, "01 Confidential Information Memorandum.pdf", "pdf", rec, "base", "cim", text=text)
    cim.facts += [["nrr_cim", f["nrr_cim"]], ["recurring_pct_cim", f["recurring_pct_cim"]],
                  ["headcount_FY25A", v1["Headcount (year-end)"]["FY25A"]]]
    cim.facts += [["customer_brand_arr", c["brand"], c["arr_total"]["FY25"]] for c in top[:10]]
    cim.facts += [["plan", met, p, v1[met][p]] for met in ("Revenue ($k)", "EBITDA ($k)", "Adjusted EBITDA ($k)",
                                                          "Gross margin (%)") for p in ("FY24A", "FY25A")]
    cim.facts += [["management", role, m[role]["name"]] for role in m]
    cim.facts += [["product", p["name"]] for p in w["products"]]
    docs.append(cim)

    # 02 business plan v1 / v2 (xlsx)
    for ver, pl, day, batch in ((1, f["plan_v1"], rec, "base"), (2, f["plan_v2"], upd, "update")):
        rows: List[List[Any]] = [[f"{T['legal']} — Management Business Plan"],
                                 [f"Version {ver} — prepared {_fmt_date(_plus(day, -3))}"], [],
                                 ["Metric"] + FY]
        for met in PLAN_METRICS:
            rows.append([met] + [pl[met][p] for p in FY])
        d = Doc(key, f"02 Management Business Plan v{ver}.xlsx", "xlsx", day, batch, f"plan_v{ver}",
                sheets=[("Summary", rows)])
        d.facts += [[f"plan_v{ver}", met, p, pl[met][p]] for met in PLAN_METRICS for p in FY]
        docs.append(d)

    # 03 contract register (xlsx) — LEGAL supplier names
    rows = [[f"{T['legal']} — Supplier and Contract Register"], [f"As at {_fmt_date(_plus(rec, -5))}"], [],
            ["Contract ID", "Supplier (legal entity)", "Category", "Start date", "End date",
             "Annual value ($k)", "Change of control clause", "Notice period (days)", "Auto-renew"]]
    reg = Doc(key, "03 Supplier and Contract Register.xlsx", "xlsx", rec, "base", "register")
    for c in w["contracts"]:
        s = _sup(w, c["supplier"])
        rows.append([c["id"], s["legal"], s["category"], c["start"], c["end"], c["annual_k"],
                     "Yes" if c["coc"] else "No", c["notice_days"], "Yes" if c["auto_renew"] else "No"])
        reg.facts += [["contract", c["id"], s["legal"], c["annual_k"], c["end"], c["coc"]],
                      ["supplier_category", s["legal"], s["category"]]]
    reg.sheets = [("Contracts", rows)]
    docs.append(reg)

    # 04 systems inventory (xlsx) — TRADING names + contract ref
    rows = [[f"{T['brand']} — Application Inventory"], [],
            ["System", "Vendor", "Tier", "Hosting", "Contract ref"]]
    inv = Doc(key, "04 Application Inventory.xlsx", "xlsx", rec, "base", "inventory")
    for x in w["systems"]:
        s = _sup(w, x["supplier"])
        rows.append([x["name"], s["trading"], f"Tier {x['tier']}", x["hosting"], x["contract"]])
        inv.facts += [["system", x["name"], s["trading"], x["tier"], x["contract"]]]
    inv.sheets = [("Systems", rows)]
    docs.append(inv)

    # 05 ARR cube (xlsx): long-form ARR by code + legal; a customer master with the BRAND
    rows = [["Customer code", "Customer (legal entity)", "Product", "Fiscal year", "ARR ($k)"]]
    master = [["Customer code", "Customer (legal entity)", "Trading name"]]
    cube = Doc(key, "05 Customer ARR Cube.xlsx", "xlsx", rec, "base", "arr_cube")
    for c in w["customers"]:
        master.append([c["code"], c["legal"], c["brand"]])
        for fy in ("FY24", "FY25"):
            for p, v in c["arr"][fy].items():
                rows.append([c["code"], c["legal"], p, fy, v])
        cube.facts += [["customer", c["code"], c["legal"], c["brand"]],
                       ["customer_arr", c["legal"], "FY24", c["arr_total"]["FY24"]],
                       ["customer_arr", c["legal"], "FY25", c["arr_total"]["FY25"]]]
    cube.sheets = [("ARR", rows), ("Customer master", master)]
    docs.append(cube)

    # 06 product architecture (docx): product -> systems
    arch = Doc(key, "06 Product Architecture Overview.docx", "docx", rec, "base", "architecture")
    arch.blocks.append(("h1", f"{T['brand']} — Product Architecture Overview"))
    arch.blocks.append(("p", f"Prepared by {m['CTO']['name']}, CTO."))
    for p in w["products"]:
        arch.blocks.append(("h2", p["name"]))
        arch.blocks.append(("p", f"{p['name']} is built on " + ", ".join(p["systems"][:-1])
                            + (" and " if len(p["systems"]) > 1 else "") + p["systems"][-1]
                            + ". An outage of any of these stops the product."))
        arch.facts.append(["product_systems", p["name"], sorted(p["systems"])])
    arch.blocks.append(("h2", "Dependency table"))
    arch.blocks.append(("table", [["Product", "Depends on"]] + [[p["name"], "; ".join(p["systems"])]
                                                              for p in w["products"]]))
    docs.append(arch)

    # 07 technology DD report (PDF): risk by TRADING name; migration %; vendor legal entity appendix
    L = [f"{w['codename']} — Technology Due Diligence Report", f"Prepared by {w['advisors']['tech_dd']}",
         f"Date: {_fmt_date(_plus(rec, -2))}", "", "1. Executive summary", "",
         f"The migration from the legacy data centre to the public cloud is {w['migration']['tdd_pct']}% "
         "complete by workload; the remaining workloads are scheduled over the next two quarters.", "",
         "2. Third-party supplier risk", "",
         "Supplier                         Category              Risk     Rationale"]
    tdd = Doc(key, "07 Technology Due Diligence Report.pdf", "pdf", rec, "base", "tdd")
    why = {"HIGH": "single point of failure, no exit plan", "MEDIUM": "limited alternatives",
           "LOW": "commodity service, easy to replace"}
    for s in w["suppliers"]:
        rk = w["supplier_risk"][s["id"]]
        L.append(f"{s['trading']:<32} {s['category']:<21} {rk:<8} {why[rk]}")
        tdd.facts.append(["supplier_risk", s["trading"], rk])
    L += ["", "3. Systems", "", f"We reviewed {len(w['systems'])} systems; Tier 1 systems are listed in "
          "the company's inventory.", "", "Appendix A. Vendor legal entities", ""]
    for s in w["suppliers"]:
        L.append(f"{s['trading']} — contracting entity {s['legal']}")
        tdd.facts.append(["supplier_alias", s["trading"], s["legal"]])
    tdd.facts.append(["migration_tdd_pct", w["migration"]["tdd_pct"]])
    tdd.text = "\n".join(L[:6] + [""] * 50 + L[6:])
    docs.append(tdd)

    # 08 board minutes (docx): suppliers by SHORT code
    bm = Doc(key, "08 Board Minutes Q2 2026.docx", "docx", rec, "base", "minutes")
    bm.blocks += [("h1", f"{T['legal']} — Minutes of the Board Meeting, 24 June 2026"),
                  ("p", "Present: " + ", ".join(_people_line(m[r_], r_) for r_ in ("CEO", "CFO", "CTO")) + "."),
                  ("p", "The board reviewed supplier performance. " + "; ".join(
                      f"{s['code']} ({s['category'].lower()}) performance was "
                      + ("satisfactory" if w["supplier_risk"][s["id"]] != "HIGH" else "a concern")
                      for s in w["suppliers"][:6]) + ".")]
    bm.facts += [["supplier_code", s["code"], s["category"]] for s in w["suppliers"][:6]]
    docs.append(bm)

    # 09 process letter (PDF)
    pl_ = Doc(key, "09 Process Letter.pdf", "pdf", rec, "base", "process_letter")
    pl_.text = "\n".join([f"{w['sell_side']['firm_name']}", "", f"{_fmt_date(_plus(rec, -10))}", "",
                          f"{w['codename']}: process letter", "",
                          f"Indicative offers are due on {_fmt_date(_plus(rec, 30))}.",
                          f"The seller expects to sign by {_fmt_date(_plus(w['close'], -30))} and to close "
                          f"on or about {_fmt_date(w['close'])}.", "",
                          f"Contact: {w['sell_side']['lead_banker_name']}, Managing Director"])
    pl_.facts += [["expected_close", w["close"]], ["sell_side", w["sell_side"]["firm_name"]]]
    docs.append(pl_)

    # 10 management bios (docx)
    bio = Doc(key, "10 Management Biographies.docx", "docx", rec, "base", "bios")
    bio.blocks.append(("h1", f"{T['brand']} — Management Team"))
    for role in ("CEO", "CFO", "CTO", "COO"):
        bio.blocks.append(("h2", f"{m[role]['name']} — {role}"))
        bio.blocks.append(("p", f"{m[role]['first']} joined {T['brand']} in "
                           f"{2014 + ('CEO', 'CFO', 'CTO', 'COO').index(role) * 2}."))
    docs.append(bio)

    # emails (.eml): who introduced whom
    ss, ft = w["sell_side"], w["fund_team"]
    lb_mail = f"{ss['lead_banker_name'].split()[0].lower()}.{ss['lead_banker_name'].split()[-1].lower()}@{ss['firm_domain']}"
    sb_mail = f"{ss['second_banker_name'].split()[0].lower()}.{ss['second_banker_name'].split()[-1].lower()}@{ss['firm_domain']}"
    op = W["operating_partner"]
    op_mail = f"{op['first'].lower()}.{op['last'].lower()}@{W['fund_domain']}"
    e1 = Doc(key, f"{w['intro']['deal_email_date']} {w['codename']} - introduction.eml", "eml",
             w["intro"]["deal_email_date"], "base", "email")
    e1.eml = {"From": f"{ss['lead_banker_name']} <{lb_mail}>", "To": f"{ft['partner']} <{ft['partner_email']}>",
              "Date": w["intro"]["deal_email_date"], "Subject": f"{w['codename']} — introduction",
              "Body": f"{ft['partner'].split()[0]},\n\nI wanted to introduce you to {w['codename']}, "
                      f"{T['brand']}, a provider of {w['sector']}. We are running the sale process for the "
                      f"shareholders. The CIM is attached; let me know if you would like a call.\n\n"
                      f"Best,\n{ss['lead_banker_name']}\n{ss['firm_name']}"}
    e1.facts += [["intro_deal", ss["lead_banker_name"], ss["firm_name"], ft["partner"]]]
    e2 = Doc(key, f"{w['intro']['ceo_intro_date']} Introduction - {m['CEO']['name']}.eml", "eml",
             w["intro"]["ceo_intro_date"], "base", "email")
    e2.eml = {"From": f"{ss['second_banker_name']} <{sb_mail}>",
              "To": f"{op['name']} <{op_mail}>, {m['CEO']['name']} <ceo@{T['brand'].lower()}.example>",
              "Cc": f"{ft['partner']} <{ft['partner_email']}>", "Date": w["intro"]["ceo_intro_date"],
              "Subject": f"Introduction: {m['CEO']['name']} / {op['name']}",
              "Body": f"{op['first']}, {m['CEO']['first']} —\n\nAs discussed, I am introducing you to each "
                      f"other. {op['first']} is {W['fund_name']}'s Operating Partner for software; "
                      f"{m['CEO']['first']} is CEO of {T['brand']}. I will leave you to find a time.\n\n"
                      f"{ss['second_banker_name']}\n{ss['firm_name']}"}
    e2.facts += [["intro_ceo", ss["second_banker_name"], ss["firm_name"], m["CEO"]["name"], op["name"]]]
    net, ex = W["expert_network"], W["expert"]
    e3 = Doc(key, f"{w['intro']['expert_intro_date']} Expert call scheduling.eml", "eml",
             w["intro"]["expert_intro_date"], "base", "email")
    e3.eml = {"From": f"{net['associate']['name']} <{net['associate']['first'].lower()}@network.example>",
              "To": f"{ft['associate']} <{ft['associate_email']}>", "Date": w["intro"]["expert_intro_date"],
              "Subject": f"{net['firm']} — expert for {w['codename']}",
              "Body": f"Hi {ft['associate'].split()[0]},\n\nI'd like to introduce {ex['name']}, who spent "
                      f"{ex['years']} years as {ex['former_role']} of {ex['former_employer']}. "
                      f"{ex['first']} is available for a one-hour call this week.\n\n{net['associate']['name']}\n"
                      f"{net['firm']}"}
    e3.facts += [["intro_expert", net["firm"], net["associate"]["name"], ex["name"], ex["former_employer"]]]
    docs += [e1, e2, e3]

    # calls
    churn = _cust(w, w["churn"]["customer_code"])
    ren_s = _sup(w, w["renegotiation"]["supplier"])
    call_day = _plus(rec, 6)
    turns = [(ft["partner"], f"Thanks for making time. Can you walk us through retention?"),
             (m["CEO"]["name"], f"Sure. Net revenue retention for FY25 came in at about {f['nrr_call']}%, "
                                "which we are proud of."),
             (ft["vp"], "Any customers at risk?"),
             (m["CEO"]["name"], f"One. {churn['brand']} gave us notice on {_fmt_date(w['churn']['notice_date'])}. "
                                f"Their churn takes effect on {_fmt_date(w['churn']['effective'])}."),
             (m["CFO"]["name"], "That is already reflected in how we think about next year."),
             (ft["vp"], "Understood. How is hiring tracking against plan?"),
             (m["CFO"]["name"], "Broadly on plan; we will share an update with the next plan version."),
             (ft["partner"], "Great, thank you both.")]
    c1 = Doc(key, f"Management call {call_day}.vtt", "vtt", call_day, "base", "call")
    c1.text = _vtt(turns)
    c1.facts += [["nrr_call", f["nrr_call"]], ["churn", churn["brand"], w["churn"]["notice_date"],
                                                w["churn"]["effective"]]]
    docs.append(c1)
    cto_day = _plus(rec, 8)
    turns = [(ft["vp"], "Where are you on the cloud migration?"),
             (m["CTO"]["name"], "It is done. We are 100% migrated off the old data centre."),
             (ft["vp"], "And the legacy systems?"),
             (m["CTO"]["name"], f"We will decommission {w['decommission']['system']} on "
                                f"{_fmt_date(w['decommission']['date'])}."),
             (ft["associate"], "Any supplier contracts being renegotiated?"),
             (m["CTO"]["name"], f"Yes, {ren_s['trading']}. We are negotiating a new annual fee of "
                                f"${_fmt_k(w['renegotiation']['new_k'])}k, up from today's contract."),
             (ft["vp"], "Thanks, that is helpful.")]
    c2 = Doc(key, f"CTO deep dive {cto_day}.docx", "teams_docx", cto_day, "base", "call")
    c2.blocks = _teams_blocks(turns)
    c2.facts += [["migration_cto_pct", 100], ["decommission", w["decommission"]["system"], w["decommission"]["date"]],
                 ["renegotiation", ren_s["trading"], w["renegotiation"]["new_k"]]]
    docs.append(c2)
    ex_day = _plus(w["intro"]["expert_intro_date"], 3)
    turns = [(ft["associate"], f"How do you see {w['competitor']} competing with {T['brand']}?"),
             (ex["name"], f"They are the main alternative. {w['competitor']} raised list prices by "
                          f"{w['expert_claim']['price_increase_pct']}% this year, which helps {T['brand']}."),
             (ft["associate"], "Does that show up in win rates?"),
             (ex["name"], "Anecdotally yes, but I would check that with customers."),
             (ft["associate"], "Thank you.")]
    c3 = Doc(key, f"Expert call - {ex['name']} - {ex_day}.txt", "otter_txt", ex_day, "base", "call")
    c3.text = _otter(turns)
    c3.facts += [["expert_claim", w["competitor"], w["expert_claim"]["price_increase_pct"]],
                 ["expert", ex["name"]]]
    docs.append(c3)

    # UPDATE batch: QoE report (docx) + second management call (plan v2 is above)
    q = Doc(key, "11 Quality of Earnings Report.docx", "docx", upd, "update", "qoe")
    q.blocks += [("h1", f"{w['codename']} — Quality of Earnings Report"),
                 ("p", f"Prepared by {w['advisors']['qoe']} for {W['fund_name']}. {_fmt_date(_plus(upd, -2))}."),
                 ("h2", "Summary"),
                 ("p", f"Reported FY25 revenue of ${_fmt_k(v1['Revenue ($k)']['FY25A'])}k and reported EBITDA of "
                       f"${_fmt_k(v1['EBITDA ($k)']['FY25A'])}k agree to the audited accounts."),
                 ("p", f"After our normalisation adjustments, FY25 adjusted EBITDA is "
                       f"${_fmt_k(f['qoe_adj_ebitda_FY25'])}k. Several management add-backs are not supported."),
                 ("p", f"On our definition, recurring revenue was {f['recurring_pct_qoe']}% of FY25 revenue; "
                       "implementation fees billed annually are treated as non-recurring.")]
    q.facts += [["qoe_adj_ebitda_FY25", f["qoe_adj_ebitda_FY25"]], ["recurring_pct_qoe", f["recurring_pct_qoe"]],
                ["plan", "Revenue ($k)", "FY25A", v1["Revenue ($k)"]["FY25A"]],
                ["plan", "EBITDA ($k)", "FY25A", v1["EBITDA ($k)"]["FY25A"]]]
    docs.append(q)
    v2 = f["plan_v2"]
    call2 = _plus(upd, 1)
    turns = [(ft["partner"], "Thanks for the new plan. What changed?"),
             (m["CFO"]["name"], f"We took FY26 revenue down to ${_fmt_k(v2['Revenue ($k)']['FY26B'])}k to reflect "
                                f"{churn['brand']} leaving, and we slowed hiring."),
             (ft["vp"], "Anything else?"),
             (m["CFO"]["name"], "No, the actuals are unchanged."),
             (ft["partner"], "Thank you.")]
    c4 = Doc(key, f"Management call {call2}.vtt", "vtt", call2, "update", "call")
    c4.text = _vtt(turns)
    c4.facts += [["plan_v2", "Revenue ($k)", "FY26B", v2["Revenue ($k)"]["FY26B"]]]
    docs.append(c4)
    return docs


def _ts(sec: int, vtt: bool = True) -> str:
    h, rem = divmod(sec, 3600)
    mi, s = divmod(rem, 60)
    return f"{h:02d}:{mi:02d}:{s:02d}.000" if vtt else f"{mi}:{s:02d}"


def _vtt(turns: List[Tuple[str, str]]) -> str:
    out = ["WEBVTT", ""]
    t = 5
    for who, txt in turns:
        dur = 6 + len(txt) // 15
        out += [f"{_ts(t)} --> {_ts(t + dur)}", f"{who}: {txt}", ""]
        t += dur + 2
    return "\n".join(out)


def _otter(turns: List[Tuple[str, str]]) -> str:
    out = []
    t = 1
    for who, txt in turns:
        out += [f"{who}  {_ts(t, False)}", txt, ""]
        t += 8 + len(txt) // 15
    return "\n".join(out)


def _teams_blocks(turns: List[Tuple[str, str]]) -> List[Any]:
    out: List[Any] = [("p", "Transcript"), ("p", "Started transcription")]
    t = 3
    for who, txt in turns:
        out += [("p", f"{who}   {_ts(t, False)}"), ("p", txt)]
        t += 8 + len(txt) // 15
    return out


# ── writers ──────────────────────────────────────────────────────────────────────────────────────

def _write_docx(blocks: List[Any], path: str) -> None:
    import docx
    d = docx.Document()
    for kind, payload in blocks:
        if kind == "h1":
            d.add_heading(payload, level=1)
        elif kind == "h2":
            d.add_heading(payload, level=2)
        elif kind == "p":
            d.add_paragraph(payload)
        elif kind == "table":
            t = d.add_table(rows=len(payload), cols=len(payload[0]))
            for i, row in enumerate(payload):
                for j, v in enumerate(row):
                    t.cell(i, j).text = str(v)
    d.core_properties.author = ""
    d.core_properties.created = dt.datetime(2026, 1, 1)
    d.core_properties.modified = dt.datetime(2026, 1, 1)
    d.save(path)


def _write_xlsx(sheets: List[Tuple[str, List[List[Any]]]], path: str) -> None:
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.properties.created = dt.datetime(2026, 1, 1)
    wb.properties.modified = dt.datetime(2026, 1, 1)
    wb.save(path)


def _write_eml(e: Dict[str, str], path: str) -> None:
    msg = email.message.EmailMessage()
    for k in ("From", "To", "Cc", "Subject"):
        if e.get(k):
            msg[k] = e[k]
    d = _d(e["Date"])
    msg["Date"] = email.utils.format_datetime(dt.datetime(d.year, d.month, d.day, 9, 30,
                                                          tzinfo=dt.timezone.utc))
    msg.set_content(e["Body"])
    with open(path, "wb") as f:
        f.write(bytes(msg))


def write_docs(docs: List[Doc], out: str) -> Dict[str, int]:
    """Render under out/<corpus>/<path>; each file's mtime = its received date (noon UTC)."""
    n = 0
    for d in docs:
        p = os.path.join(out, d.corpus, d.path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if d.fmt == "pdf":
            with open(p, "wb") as f:
                f.write(_pdf_bytes(d.text))
        elif d.fmt in ("docx", "teams_docx"):
            _write_docx(d.blocks, p)
        elif d.fmt == "xlsx":
            _write_xlsx(d.sheets, p)
        elif d.fmt == "eml":
            _write_eml(d.eml or {}, p)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(d.text)
        ts = dt.datetime.fromisoformat(d.received + "T12:00:00+00:00").timestamp()
        os.utime(p, (ts, ts))
        n += 1
    return {"files": n}


def manifest(docs: List[Doc]) -> List[Dict[str, Any]]:
    return [{"corpus": d.corpus, "path": d.path, "fmt": d.fmt, "received": d.received, "batch": d.batch,
             "kind": d.kind, "facts": d.facts} for d in docs]


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--freeze", action="store_true", help="rebuild and rewrite worlds.json")
    ap.add_argument("--out", default=None, help="render both rooms under OUT/deal_a, OUT/deal_b")
    ap.add_argument("--manifest", default=None, help="write the doc manifest (keep it OUTSIDE --out)")
    a = ap.parse_args(argv)
    if a.freeze:
        dump()
        print(f"wrote {WORLDS_JSON} sha256={sha256_file(WORLDS_JSON)}")
    if a.out:
        docs = plan(load())
        st = write_docs(docs, a.out)
        if a.manifest:
            with open(a.manifest, "w", encoding="utf-8") as f:
                json.dump(manifest(docs), f, indent=0)
        print(f"wrote {st['files']} files under {a.out}")


if __name__ == "__main__":
    main()
