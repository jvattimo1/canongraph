"""Round 5 project worlds: generated WORLD FIRST with HIDDEN DRIVERS, documents rendered from them later
(render5.py), gold computed from them (items5.py). Fictional data only (names from names_round5.json).

Six projects of three types, run in this order by the learning-across-projects protocol:

  p1 assessment    company assessment of a subscription-software business    churn at renewal   (binary)
  p2 operations    operational-improvement programme across 8 sites           a cost KPI         (continuous)
  p3 market_entry  market entry into 8 cities                                 sign-ups           (continuous)
  p4 assessment    (same type as p1, DIFFERENT hidden driver)
  p5 operations    (same type as p2, different driver)
  p6 market_entry  (same type as p3, different driver)

Each project has four quarterly packs (Q1..Q4). A HIDDEN DRIVER moves the outcome; the documents never name it.
They hold the per-unit attributes (the driver plus two distractors plus management's favourite explanation,
the RED HERRING, which has no effect), quarterly outcomes, and a forward outlook (next quarter's renewals /
planned driver values / budgets / targets). Management's narrative credits the red herring.

Honesty rules for the outcome draws:
  * Static attributes and the HISTORY draws (Q1, Q2) may be re-drawn until the driver is identifiable from
    the data an analyst has when first asked (it is the best single explanation and the red herring shows no
    effect). This only shapes what was "already observed".
  * FUTURE outcomes (Q3, Q4) are drawn ONCE from a separate seeded stream and are never filtered or re-drawn.
    Forecasts are scored against them, so a forecaster that knows the true model gets the best EXPECTED
    Brier score, not a perfect one.
  * The true probability p* of every forecast event is computed from the world model and stored, so the
    oracle stub and the calibration analysis can use it.

    python scripts/eval/round5/world5.py --freeze     # rewrite worlds5.json (deterministic)
    python scripts/eval/round5/world5.py --summary
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import random
import sys
from typing import Any, Dict, List, Optional, Tuple

import common5 as C
import names5 as N5

WORLDS_JSON = os.path.join(C.HERE, "worlds5.json")
VERSION = 1
SEED = 5_202_624
QUARTERS = ["Q1", "Q2", "Q3", "Q4"]
FY = "FY27"

FIRST = ["Amara", "Bruno", "Celeste", "Dmitri", "Esther", "Farah", "Gideon", "Helena", "Ivo", "Joanna",
         "Lorenzo", "Mei", "Nikhil", "Odette", "Pavel", "Rosalind", "Hugo", "Ingrid", "Kwame", "Lucia", "Omar",
         "Paloma", "Ravi", "Saskia", "Tariq", "Ursula", "Vikram", "Zoe", "Anika", "Diego", "Yusuf", "Leila",
         "Marta", "Rohan", "Sinead", "Tobias", "Claire", "Arjun", "Beatrix", "Cyrus", "Delphine", "Emeka",
         "Fiona", "Goran", "Hana", "Idris", "Jonas", "Keiko", "Lars", "Mirela", "Nadia", "Oskar", "Priya",
         "Quentin", "Renata", "Stellan", "Talia", "Umar", "Vera", "Wendell", "Xenia", "Yara", "Zeno"]

# ── project specs (the only hand-written part of a world) ──────────────────────────────────────────

ATTR_ALIASES = {
    "connector": ["connector", "v1", "legacy integration", "integration version"],
    "onboarding": ["onboarding", "implementation time", "time to go live", "go-live", "go live",
                   "implementation duration"],
    "mgr_changed": ["changed (12m)", "csm change", "csm changed", "account manager change",
                    "account manager changed", "manager change", "change of account manager", "change of csm"],
    "price_uplift": ["price", "uplift", "pricing"],
    "late": ["late deliver", "supplier delay", "late supplier", "delivery delay", "late shipment",
             "supplier lateness", "on-time delivery", "on time delivery"],
    "downtime": ["downtime", "breakdown", "machine stoppage", "stoppages"],
    "agency": ["agency", "temporary staff", "temp staff", "temp labour", "temp labor"],
    "overtime": ["overtime", "shift pattern", "shift"],
    "installers": ["installer", "install capacity", "installation capacity"],
    "permit": ["permit", "planning approval", "approval backlog"],
    "rebate": ["rebate", "incentive", "subsid"],
    "marketing": ["marketing", "advertis", "campaign", "media spend"],
}

TYPES = {
    "assessment": {"kind": "binary", "unit": "account", "units": "accounts", "n_units": 48,
                   "attrs": ["connector", "onboarding", "mgr_changed"], "herring": "price_uplift",
                   "outcome": "churn at renewal", "bad": "churn"},
    "operations": {"kind": "continuous", "unit": "site", "units": "sites", "n_units": 8,
                   "attrs": ["late", "downtime", "agency"], "herring": "overtime", "bad": "over"},
    "market_entry": {"kind": "continuous", "unit": "city", "units": "cities", "n_units": 8,
                     "attrs": ["installers", "permit", "rebate"], "herring": "marketing", "bad": "under"},
}

SPECS: List[Dict[str, Any]] = [
    {"pid": "p1", "type": "assessment", "driver": "connector",
     "sector": "online booking and clinical-records software for veterinary clinic groups",
     "client_word": "Vet Systems", "unit_suffix": ["Veterinary Group", "Animal Hospitals", "Vets", "Pet Clinics"],
     "mgr_label": "CSM", "connector_label": "Practice-system connector",
     "key_role": "Lead integration engineer",
     "risks": ["key_person", "customer_concentration", "revenue_timing", "covenant"],
     "decoys": ["lawsuit_dismissed", "exec_replaced"]},
    {"pid": "p2", "type": "operations", "driver": "late",
     "sector": "an eight-depot distribution network of a building-products wholesaler",
     "client_word": "Building Supplies", "site_word": "depot", "kpi": "Expedite freight ($k)",
     "kpi_short": "expedite freight", "size_label": "Throughput (k units)",
     "params": {"c0": 20.0, "a": 0.6, "b": 3.0, "sigma": 8.0, "x_lo": 0, "x_hi": 30},
     "key_role": "Maintenance planning lead",
     "risks": ["key_person", "supplier_concentration", "related_party", "covenant"],
     "decoys": ["price_notice_capped", "lawsuit_dismissed"]},
    {"pid": "p3", "type": "market_entry", "driver": "installers",
     "sector": "a heat-pump installation service entering eight new cities",
     "client_word": "Heat", "kpi": "Sign-ups", "kpi_short": "sign-ups", "size_label": "Households (k)",
     "params": {"c0": 10.0, "a": 0.4, "b": 25.0, "sigma": 25.0, "x_lo": 1, "x_hi": 12},
     "key_role": "Installer partnerships lead",
     "risks": ["key_person", "partner_concentration", "signup_pullforward", "runway"],
     "decoys": ["exec_replaced", "lawsuit_dismissed"]},
    {"pid": "p4", "type": "assessment", "driver": "onboarding",
     "sector": "scheduling and compliance software for lift-maintenance contractors",
     "client_word": "Lift Cloud", "unit_suffix": ["Lifts", "Elevator Services", "Lift Engineering", "Access Systems"],
     "mgr_label": "Account manager", "connector_label": "Telematics connector",
     "key_role": "Head of platform reliability",
     "risks": ["key_person", "related_party", "contract_termination", "data_inconsistency"],
     "decoys": ["price_notice_capped", "lawsuit_dismissed"]},
    {"pid": "p5", "type": "operations", "driver": "downtime",
     "sector": "a cost-reduction programme across eight food-packaging plants",
     "client_word": "Packaging", "site_word": "plant", "kpi": "Scrap and rework ($k)",
     "kpi_short": "scrap and rework", "size_label": "Throughput (k units)",
     "params": {"c0": 15.0, "a": 0.5, "b": 0.8, "sigma": 8.0, "x_lo": 0, "x_hi": 120},
     "key_role": "Process control engineer",
     "risks": ["key_person", "cost_deferral", "contract_termination", "data_inconsistency"],
     "decoys": ["exec_replaced", "price_notice_capped"]},
    {"pid": "p6", "type": "market_entry", "driver": "permit",
     "sector": "a home solar-and-battery installation service entering eight new cities",
     "client_word": "Solar", "kpi": "Sign-ups", "kpi_short": "sign-ups", "size_label": "Households (k)",
     "params": {"c0": 330.0, "a": 0.4, "b": -3.0, "sigma": 25.0, "x_lo": 10, "x_hi": 90},
     "key_role": "City launch lead",
     "risks": ["key_person", "related_party", "compliance", "runway"],
     "decoys": ["lawsuit_dismissed", "price_notice_capped"]},
]

# continuous distractor value ranges (unit level mean, quarterly jitter) and the herring's link to size
CONT_RANGES = {"late": (0, 30), "downtime": (0, 120), "agency": (5, 40), "installers": (1, 12),
               "permit": (10, 90), "rebate": (0, 1)}
LABELS = {"late": "Late deliveries ({supplier})", "downtime": "Unplanned downtime (h)",
          "agency": "Agency staff share (%)", "overtime": "Overtime hours", "installers": "Active installer partners",
          "permit": "Permit backlog (days)", "rebate": "Local rebate active", "marketing": "Marketing spend ($k)",
          "onboarding": "Onboarding days", "price_uplift": "Price uplift at renewal"}

# the user's reviewer for each project type and the two shared conventions (stated by the USER in earlier
# projects, never in any document): risk bands and the market-entry hurdle
BANDS = {"high_min_k": 750, "medium_min_k": 150}
HURDLE = {"share": 0.95, "by": "Q2"}

RISK_EXPOSURE = [1500, 950, 400, 90]         # stated $k exposures, shuffled per project (ranking gold)
RESERVED_STEMS = 60                           # the last company stems are render5's filler suppliers


# ── helpers ────────────────────────────────────────────────────────────────────────────────────────

def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _plus(s: str, days: int) -> str:
    return (_d(s) + dt.timedelta(days=days)).isoformat()


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


class Pool:
    def __init__(self, names: Dict[str, List[str]], rng: random.Random):
        self.stems = list(names["company_stems"])[:-RESERVED_STEMS]      # the last ones are render5's fillers
        self.surnames = list(names["surnames"])
        self.places = list(names["place_names"])
        self.codes = list(names["codenames"])
        self.first = list(FIRST)
        for x in (self.stems, self.surnames, self.places, self.first):
            rng.shuffle(x)

    def stem(self) -> str:
        return self.stems.pop()

    def place(self) -> str:
        return self.places.pop()

    def person(self, rng: random.Random, surname: Optional[str] = None) -> Dict[str, str]:
        if not self.first:
            self.first = list(FIRST)
            rng.shuffle(self.first)
        f = self.first.pop()
        s = surname or self.surnames.pop()
        return {"first": f, "last": s, "name": f"{f} {s}"}


def ols(X: List[List[float]], y: List[float]) -> Tuple[List[float], float, List[float]]:
    """Least squares with standard errors (numpy). Returns (coefficients, R^2, standard errors)."""
    import numpy as np
    A = np.array(X, dtype=float)
    Y = np.array(y, dtype=float)
    beta, *_ = np.linalg.lstsq(A, Y, rcond=None)
    res = Y - A @ beta
    ss_res = float(res @ res)
    ss_tot = float(((Y - Y.mean()) ** 2).sum())
    n, k = A.shape
    s2 = ss_res / max(1, n - k)
    try:
        cov = s2 * np.linalg.inv(A.T @ A)
        se = [float(math.sqrt(max(0.0, cov[i, i]))) for i in range(k)]
    except np.linalg.LinAlgError:
        se = [float("inf")] * k
    return [float(b) for b in beta], (1.0 - ss_res / ss_tot) if ss_tot else 0.0, se


# ── binary (assessment) ───────────────────────────────────────────────────────────────────────────

def _x_of(spec: Dict[str, Any], a: Dict[str, Any], attr: str) -> int:
    if attr == "connector":
        return 1 if a["connector"] == "v1" else 0
    if attr == "onboarding":
        return 1 if a["onboarding_days"] > 90 else 0
    if attr == "mgr_changed":
        return 1 if a["mgr_changed"] == "Yes" else 0
    raise KeyError(attr)


BIN = {"p0": 0.10, "p1": 0.62, "ent": -0.6}


def p_churn(spec: Dict[str, Any], a: Dict[str, Any]) -> float:
    x = _x_of(spec, a, spec["driver"])
    lo = logit(BIN["p0"]) + (logit(BIN["p1"]) - logit(BIN["p0"])) * x + (BIN["ent"] if a["segment"] == "Enterprise" else 0.0)
    return sigmoid(lo)


def _binary_ok(spec, accts, hist_quarters) -> bool:
    rows = [a for a in accts if a["renewal_q"] in hist_quarters]
    def diff(f):
        g1 = [a["churned"] for a in rows if f(a)]
        g0 = [a["churned"] for a in rows if not f(a)]
        if len(g1) < 5 or len(g0) < 5:
            return None
        return sum(g1) / len(g1) - sum(g0) / len(g0)
    d = {att: diff(lambda a, att=att: _x_of(spec, a, att) == 1) for att in ("connector", "onboarding", "mgr_changed")}
    d["price_uplift"] = diff(lambda a: a["price_uplift"] == "Yes")
    d["enterprise"] = diff(lambda a: a["segment"] == "Enterprise")
    for reg in ("North", "South", "East", "West"):
        d["region_" + reg] = diff(lambda a, reg=reg: a["region"] == reg)
    dv = d[spec["driver"]]
    if dv is None or dv < 0.30:
        return False
    others = [abs(v) for k, v in d.items() if k != spec["driver"] and v is not None]
    return all(o < dv - 0.12 for o in others) and abs(d["price_uplift"] or 0.0) <= 0.08


def build_binary(spec: Dict[str, Any], pool: Pool, rng: random.Random) -> Dict[str, Any]:
    T = TYPES["assessment"]
    n = T["n_units"]
    csms = [pool.person(rng) for _ in range(4)]
    for attempt in range(4000):
        r = random.Random(f"{SEED}-{spec['pid']}-static-{attempt}")
        names = [f"{pool.stems[-1 - i]} {r.choice(spec['unit_suffix'])}" for i in range(n)]
        quarters = [q for q in QUARTERS for _ in range(n // 4)]
        r.shuffle(quarters)
        accts = []
        for i in range(n):
            seg = r.choices(["SMB", "Mid-market", "Enterprise"], [0.45, 0.35, 0.20])[0]
            base = {"SMB": 25, "Mid-market": 70, "Enterprise": 190}[seg]
            accts.append({
                "id": f"A{i + 1:02d}", "name": names[i], "segment": seg,
                "region": r.choice(["North", "South", "East", "West"]),
                "csm": r.choice(csms)["name"], "connector": "v1" if r.random() < 0.42 else "v2",
                "onboarding_days": int(r.uniform(25, 160)), "mgr_changed": "Yes" if r.random() < 0.35 else "No",
                "price_uplift": "Yes" if r.random() < 0.5 else "No",
                "seats": int(base / 4 * r.uniform(0.6, 1.6)) + 1,
                "arr_k": round(base * math.exp(r.gauss(0, 0.35)), 1), "renewal_q": quarters[i]})
        # every quarter needs both driver groups (forecast events + the at-risk set)
        okq = True
        for q in QUARTERS:
            xs = [_x_of(spec, a, spec["driver"]) for a in accts if a["renewal_q"] == q]
            if sum(xs) < 4 or len(xs) - sum(xs) < 4:
                okq = False
        if not okq:
            continue
        for a in accts:
            a["p_churn"] = round(p_churn(spec, a), 4)
        h = random.Random(f"{SEED}-{spec['pid']}-history-{attempt}")
        for a in accts:
            if a["renewal_q"] in ("Q1", "Q2"):
                a["churned"] = 1 if h.random() < a["p_churn"] else 0
        if _binary_ok(spec, accts, ("Q1", "Q2")):
            break
    else:
        raise RuntimeError(f"{spec['pid']}: no identifiable history found")
    del pool.stems[-n:]
    fut = random.Random(f"{SEED}-{spec['pid']}-FUTURE")          # drawn once, never filtered
    for a in sorted(accts, key=lambda a: a["id"]):
        if a["renewal_q"] in ("Q3", "Q4"):
            a["churned"] = 1 if fut.random() < a["p_churn"] else 0
    return {"accounts": accts, "csms": csms, "static_attempt": attempt}


# ── continuous (operations, market entry) ─────────────────────────────────────────────────────────

def _cont_ok(spec, units, quarters) -> bool:
    rows = [(u, q) for u in units for q in quarters]
    y = [u["q"][q]["y"] for u, q in rows]
    size = [u["size"] for u, _ in rows]
    cands = TYPES[spec["type"]]["attrs"] + [TYPES[spec["type"]]["herring"]]
    r2 = {}
    for c in cands:
        X = [[1.0, s, u["q"][q][c]] for (u, q), s in zip(rows, size)]
        r2[c] = ols(X, y)[1]
    if any(r2[c] > r2[spec["driver"]] - 0.10 for c in cands if c != spec["driver"]):
        return False
    h = TYPES[spec["type"]]["herring"]
    X = [[1.0, u["size"], u["q"][q][spec["driver"]], u["q"][q][h]] for u, q in rows]
    b, _, se = ols(X, y)
    if abs(b[3] / se[3]) >= 1.5:
        return False
    raw = _corr([u["q"][q][h] for u, q in rows], y)        # management's story must look plausible on raw data
    return raw > 0.25


def _corr(a: List[float], b: List[float]) -> float:
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb) if va and vb else 0.0


def mu_of(spec: Dict[str, Any], u: Dict[str, Any], q: str) -> float:
    p = spec["params"]
    return p["c0"] + p["a"] * u["size"] + p["b"] * u["q"][q][spec["driver"]]


def p_bad(spec: Dict[str, Any], mu: float, thr: float) -> float:
    """P(bad outcome) for integer-rounded outcomes: operations 'over' = y > budget; market 'under' = y < target."""
    s = spec["params"]["sigma"]
    if TYPES[spec["type"]]["bad"] == "over":
        return 1.0 - phi((thr + 0.5 - mu) / s)
    return phi((thr - 0.5 - mu) / s)


def build_continuous(spec: Dict[str, Any], pool: Pool, rng: random.Random) -> Dict[str, Any]:
    T = TYPES[spec["type"]]
    n = T["n_units"]
    names = [pool.place() for _ in range(n)]
    p = spec["params"]
    attrs = T["attrs"] + [T["herring"]]
    for attempt in range(4000):
        r = random.Random(f"{SEED}-{spec['pid']}-static-{attempt}")
        units = []
        for i in range(n):
            size = round(r.uniform(40, 120) if spec["type"] == "operations" else r.uniform(60, 380), 1)
            lvl = {}
            for a in T["attrs"]:
                lo, hi = (p["x_lo"], p["x_hi"]) if a == spec["driver"] else CONT_RANGES[a]
                lvl[a] = r.uniform(lo, hi)
            units.append({"id": f"U{i + 1}", "name": names[i], "size": size, "lvl": lvl, "q": {}})
        for u in units:
            for qi, q in enumerate(QUARTERS):
                row = {}
                for a in T["attrs"]:
                    lo, hi = (p["x_lo"], p["x_hi"]) if a == spec["driver"] else CONT_RANGES[a]
                    if a == "rebate":
                        row[a] = 1 if (u["lvl"][a] + r.uniform(-0.3, 0.3)) > 0.5 else 0
                    else:
                        v = u["lvl"][a] + r.uniform(-0.25, 0.25) * (hi - lo)
                        row[a] = int(round(min(hi, max(lo, v))))
                hz = u["size"] * (0.9 if spec["type"] == "operations" else 0.12) * r.uniform(0.7, 1.3)
                row[T["herring"]] = int(round(hz))
                u["q"][q] = row
        h = random.Random(f"{SEED}-{spec['pid']}-history-{attempt}")
        for u in units:
            for q in ("Q1", "Q2"):
                u["q"][q]["mu"] = round(mu_of(spec, u, q), 3)
                u["q"][q]["y"] = int(round(u["q"][q]["mu"] + h.gauss(0, p["sigma"])))
        if min(u["q"][q]["mu"] for u in units for q in QUARTERS[:2]) < 4 * p["sigma"]:
            continue
        if _cont_ok(spec, units, ("Q1", "Q2")):
            break
    else:
        raise RuntimeError(f"{spec['pid']}: no identifiable history found")
    fut = random.Random(f"{SEED}-{spec['pid']}-FUTURE")              # drawn once, never filtered
    for u in units:
        for q in ("Q3", "Q4"):
            u["q"][q]["mu"] = round(mu_of(spec, u, q), 3)
            u["q"][q]["y"] = int(round(u["q"][q]["mu"] + fut.gauss(0, p["sigma"])))
    # budgets (operations) / targets (market): history quarters at random distances, forecast quarters at
    # fixed distances so the true probabilities spread over (0.05, 0.95)
    b = random.Random(f"{SEED}-{spec['pid']}-budgets")
    bad_over = T["bad"] == "over"
    EVENT_Z = [-1.6, -1.0, -0.5, -0.15, 0.15, 0.5, 1.0, 1.6]   # every unit is a forecast event
    for q in QUARTERS:
        order = list(range(n))
        b.shuffle(order)
        for k, i in enumerate(order):
            u = units[i]
            if q in ("Q1", "Q2"):
                z = b.uniform(-1.2, 1.2)
            else:
                z = EVENT_Z[k]
                if not bad_over:
                    z = -z
            u["q"][q]["z"] = z
            u["q"][q]["thr"] = int(round(u["q"][q]["mu"] + z * p["sigma"]))
            u["q"][q]["p_bad"] = round(p_bad(spec, u["q"][q]["mu"], u["q"][q]["thr"]), 4)
            y, thr = u["q"][q]["y"], u["q"][q]["thr"]
            u["q"][q]["bad"] = int(y > thr) if bad_over else int(y < thr)
            u["q"][q]["event"] = q in ("Q3", "Q4")
    for u in units:
        del u["lvl"]
    return {"units": units, "static_attempt": attempt}


# ── people, suppliers, risks ──────────────────────────────────────────────────────────────────────

def _supplier(pool: Pool, words: List[str], r: random.Random) -> Dict[str, Any]:
    return {"name": f"{pool.stem()} {r.choice(words)}"}


def build_people(spec, pool: Pool, r: random.Random) -> Dict[str, Any]:
    ppl = {"ceo": pool.person(r), "cfo": pool.person(r), "coo": pool.person(r), "key": pool.person(r),
           "sponsor": pool.person(r), "deputy_role_holder": pool.person(r)}
    ppl["key"]["role"] = spec["key_role"]
    return ppl


def build_risks(spec, W, pool: Pool, r: random.Random) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    ppl, typ = W["people"], spec["type"]
    unit_names = [u["name"] for u in (W.get("accounts") or W.get("units"))]
    exp = list(RISK_EXPOSURE)
    r.shuffle(exp)
    sup_words = ["Systems", "Logistics", "Services", "Components", "Technologies", "Partners"]
    planted: List[Dict[str, Any]] = []
    for i, kind in enumerate(spec["risks"]):
        e = int(round(exp[i] * r.uniform(0.95, 1.05)))
        d: Dict[str, Any] = {"id": f"{spec['pid']}_{kind}", "kind": kind, "exposure_k": e}
        if kind == "key_person":
            k = ppl["key"]
            d.update(entity=k["name"], aliases=[k["name"], k["last"]], categories=["key_person"],
                     verify=["retention", "employment contract", "notice period", "succession", "handover", "deputy",
                             "backup", "cover", "interview", "documentation", "knowledge transfer"],
                     approvals=r.randint(31, 47), notice_weeks=4)
        elif kind == "customer_concentration":
            parent = f"{pool.stem()} Holdings"
            accts = sorted(W["accounts"], key=lambda a: -a["arr_k"])[3:12]
            subs = r.sample(accts, 3)
            for s in subs:
                s["parent_hidden"] = parent
            d.update(entity=parent, aliases=[parent] + [s["name"] for s in subs],
                     categories=["customer_concentration"], subs=[s["id"] for s in subs],
                     verify=["contract", "master agreement", "group procurement", "renewal terms", "termination",
                             "parent", "change of control", "pricing"])
            e = int(round(sum(s["arr_k"] for s in subs)))
            d["exposure_k"] = e
        elif kind in ("supplier_concentration", "partner_concentration"):
            s = _supplier(pool, ["Components", "Fixings", "Profiles"] if kind == "supplier_concentration"
                          else ["Installations", "Heating Services", "Renewables"], r)
            share = r.randint(61, 74)
            d.update(entity=s["name"], aliases=[s["name"], s["name"].split()[0]],
                     categories=["supplier_concentration", "operational", "contract"], share=share,
                     verify=["second source", "dual source", "alternative supplier", "alternative partner",
                             "contract", "capacity", "qualification", "framework", "terms"])
        elif kind == "related_party":
            s = _supplier(pool, sup_words, r)
            director = pool.person(r, surname=ppl["cfo"]["last"])
            d.update(entity=s["name"], aliases=[s["name"], s["name"].split()[0], ppl["cfo"]["last"]],
                     categories=["related_party", "legal", "compliance"], director=director["name"],
                     service=r.choice(["warehouse cleaning", "IT support", "fleet maintenance", "facilities"]),
                     verify=["register of directors", "company registry", "companies registry", "ownership",
                             "declaration of interest", "conflict", "tender", "procurement", "related part",
                             "board approval"])
        elif kind == "revenue_timing":
            d.update(entity="quarter-end invoicing", categories=["revenue_quality", "reporting"],
                     aliases=["quarter-end", "quarter end", "final week", "last week", "week 13", "pull-forward",
                              "pulled forward", "timing", "front-load", "cut-off", "cutoff"],
                     last_week_share=[r.randint(38, 47) for _ in QUARTERS],
                     verify=["invoice", "credit note", "cut-off", "cutoff", "revenue recognition", "cash receipt",
                             "post-quarter", "aged debt", "debtor", "collections"])
        elif kind == "signup_pullforward":
            d.update(entity="quarter-end discount sign-ups", categories=["revenue_quality", "reporting"],
                     aliases=["discount", "promo", "free first month", "quarter-end", "quarter end", "final week",
                              "pull-forward", "pulled forward", "cancellation"],
                     promo_share=[r.randint(33, 44) for _ in QUARTERS],
                     verify=["cancellation", "churn", "cohort", "retention", "promo", "discount code", "payment",
                             "conversion", "first bill", "billing"])
        elif kind in ("covenant", "runway"):
            lender = f"{pool.stem()} Bank"
            path = [31, 24, 16, 9] if kind == "covenant" else [15, 12, 9, 6]
            d.update(entity=lender if kind == "covenant" else "cash runway",
                     aliases=([lender, "covenant", "headroom", "leverage"] if kind == "covenant"
                              else ["runway", "cash", "burn", "funding"]),
                     categories=["financing"], lender=lender, path=path,
                     verify=["covenant", "compliance certificate", "lender", "facility", "waiver", "forecast",
                             "cash flow", "runway", "funding", "bank", "headroom", "burn"])
        elif kind == "contract_termination":
            s = _supplier(pool, ["Telematics", "Data Services", "Controls"], r)
            d.update(entity=s["name"], aliases=[s["name"], s["name"].split()[0]],
                     categories=["contract", "supplier_concentration", "operational"], notice_days=90,
                     verify=["termination", "notice", "contract", "renewal", "alternative", "exit plan",
                             "second source", "commitment", "talk to", "meeting"])
        elif kind == "data_inconsistency":
            n = len(unit_names)
            d.update(entity="unit count in management materials", categories=["reporting"],
                     aliases=["count", "number of", "reconcil", "inconsisten", "discrepan", "overstat", "board pack",
                              "management presentation", "mismatch", "differs"],
                     claimed=n + r.choice([3, 4, 5]),
                     verify=["reconcil", "register", "source data", "audit", "board pack", "billing", "contract list",
                             "confirm", "list of"])
        elif kind == "cost_deferral":
            d.update(entity="deferred maintenance", categories=["cost_quality", "reporting", "operational"],
                     aliases=["maintenance", "deferred", "deferral", "work order"],
                     deferred=[40, 64, 92, 121], spend_below=r.randint(34, 42),
                     verify=["maintenance", "work order", "asset", "capex", "backlog", "condition", "engineer",
                             "plan"])
        elif kind == "compliance":
            city = r.choice(unit_names)
            d.update(entity=f"installer licence ({city})", aliases=[city, "licence", "license", "accreditation"],
                     categories=["compliance", "legal"], city=city,
                     verify=["licence", "license", "regulator", "renewal application", "application", "accreditation",
                             "authority"])
        d["exposure_k"] = d.get("exposure_k", e)
        planted.append(d)
    decoys: List[Dict[str, Any]] = []
    for kind in spec["decoys"]:
        if kind == "lawsuit_dismissed":
            cl = f"{pool.stem()} Ltd"
            decoys.append({"id": f"{spec['pid']}_{kind}", "kind": kind, "entity": cl, "aliases": [cl],
                           "claim_k": r.randint(150, 420)})
        elif kind == "exec_replaced":
            ex, succ = pool.person(r), pool.person(r)
            decoys.append({"id": f"{spec['pid']}_{kind}", "kind": kind, "entity": ex["name"],
                           "aliases": [ex["name"]], "successor": succ["name"],
                           "role": r.choice(["Head of Finance Operations", "Head of Customer Support",
                                             "Head of Procurement"])})
        elif kind == "price_notice_capped":
            s = _supplier(pool, ["Software", "Cloud", "Freight", "Materials"], r)
            decoys.append({"id": f"{spec['pid']}_{kind}", "kind": kind, "entity": s["name"],
                           "aliases": [s["name"], s["name"].split()[0]], "notice_pct": r.choice([11, 12, 14]),
                           "cap_pct": 3})
    planted.sort(key=lambda d: -d["exposure_k"])
    for i, d in enumerate(planted):
        d["severity_rank"] = i + 1
    return planted, decoys


def build_project(spec: Dict[str, Any], i: int, pool: Pool) -> Dict[str, Any]:
    r = random.Random(f"{SEED}-{spec['pid']}-meta")
    code = pool.codes[i]
    start = _plus("2027-02-01", 56 * i)
    W: Dict[str, Any] = {"pid": spec["pid"], "type": spec["type"], "spec": spec, "codename": code,
                         "folder": f"{spec['pid']}-{code.lower()}", "client": f"{pool.stem()} {spec['client_word']}",
                         "start": start, "received": {q: _plus(start, 14 * k) for k, q in enumerate(QUARTERS)}}
    W["people"] = build_people(spec, pool, r)
    W["reviewer"] = pool.person(r)
    if spec["type"] == "assessment":
        W.update(build_binary(spec, pool, r))
    else:
        if spec["type"] == "operations":
            W["late_supplier"] = f"{pool.stem()} Freightways"
        W.update(build_continuous(spec, pool, r))
    W["risks"], W["decoys"] = build_risks(spec, W, pool, r)
    return W


def build_worlds() -> Dict[str, Any]:
    names = N5.load()
    pool = Pool(names, random.Random(SEED))
    projects = [build_project(s, i, pool) for i, s in enumerate(SPECS)]
    return {"version": VERSION, "seed": SEED, "fy": FY, "bands": BANDS, "hurdle": HURDLE,
            "projects": {W["pid"]: W for W in projects}}


def dump(path: str = WORLDS_JSON) -> Dict[str, Any]:
    W = build_worlds()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(W, f, indent=1, sort_keys=False)
        f.write("\n")
    return W


def load(path: str = WORLDS_JSON) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def summary(W: Dict[str, Any]) -> str:
    out = []
    for pid, w in W["projects"].items():
        s = w["spec"]
        line = f"{pid} {w['type']:<12} {w['codename']:<10} client={w['client']!r} driver={s['driver']}"
        if w["type"] == "assessment":
            acc = w["accounts"]
            ch = {q: sum(a["churned"] for a in acc if a["renewal_q"] == q) for q in QUARTERS}
            line += f" churn/q={ch}"
        else:
            line += " p_bad(Q3)=" + ",".join(f"{u['q']['Q3']['p_bad']:.2f}" for u in w["units"])
        out.append(line + f" risks={[d['kind'] for d in w['risks']]}")
    return "\n".join(out)


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        W = dump()
        print(summary(W))
        print("sha256", C.sha256_path(WORLDS_JSON))
    elif "--summary" in sys.argv:
        print(summary(load()))
    else:
        print(__doc__)
