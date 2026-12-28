"""Seeded ground-truth WORLD for the deal-flow corpus (honesty rule 1: world first).

    world = build_world(load_spec())      # deterministic for a given spec (seed) + lexicon

The world is the only source of truth. Documents are rendered FROM it (render.py) and every gold
answer is computed FROM it (questions.py). It holds:
  firms     advisory firms with name history (renames) and merger
  bankers   with firm stints (hires, personal moves, merger transfers), titles, name variants
  team      our deal team
  deals     each inbound deal: source banker(s) + their firm at that date, sector/subsector,
            financials, process, stage dates, outcome, reasons, team, competitors, re-show links
  noise     how the CRM export misrepresents deals (missing / stale / mislabelled / wrong reason /
            wrong banker) — every CRM-vs-truth contradiction is listed with the source that is right
"""
from __future__ import annotations

import datetime as dt
import math
import os
import random
from typing import Any, Dict, List, Optional

import yaml

from . import lexicon as L

HERE = os.path.dirname(os.path.abspath(__file__))
D = dt.date


def load_spec(path: Optional[str] = None) -> Dict[str, Any]:
    with open(path or os.path.join(HERE, "spec.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def iso(d: dt.date) -> str:
    return d.isoformat()


def pdate(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def wchoice(rng: random.Random, items: List[Any], weights: List[float]) -> Any:
    return rng.choices(items, weights=weights, k=1)[0]


# ── firms ───────────────────────────────────────────────────────────────────────────────────────
def build_firms(start: dt.date, end: dt.date) -> List[Dict[str, Any]]:
    firms = []
    for i, (name, tier, focus, domain) in enumerate(L.FIRMS, 1):
        firms.append({"id": f"F{i:02d}", "name": name, "tier": tier, "focus": focus,
                      "names": [{"name": name, "from": iso(start), "to": None, "domain": domain}],
                      "merged_into": None, "acquired": []})
    by = {f["name"]: f for f in firms}
    for old, new, when, dom in L.FIRM_RENAMES:
        f = by[old]
        f["names"][-1]["to"] = when
        f["names"].append({"name": new, "from": when, "to": None, "domain": dom})
    for acq, acquirer, when in L.FIRM_MERGERS:
        by[acq]["merged_into"] = {"firm": by[acquirer]["id"], "date": when}
        by[acq]["names"][-1]["to"] = when
        by[acquirer]["acquired"].append({"firm": by[acq]["id"], "date": when})
    for f in firms:
        f["current_name"] = f["names"][-1]["name"]
        f["aliases"] = sorted({n["name"] for n in f["names"]})
    return firms


def firm_name_at(firm: Dict[str, Any], day: str) -> Dict[str, Any]:
    for n in firm["names"]:
        if n["from"] <= day and (n["to"] is None or day < n["to"]):
            return n
    return firm["names"][-1]


# ── people ──────────────────────────────────────────────────────────────────────────────────────
def build_team() -> List[Dict[str, Any]]:
    out = []
    for i, (first, last, title, sectors, ini) in enumerate(L.TEAM, 1):
        out.append({"id": f"T{i:02d}", "first": first, "last": last, "name": f"{first} {last}",
                    "title": title, "sectors": sectors, "initials": ini,
                    "email": f"{first[0].lower()}{last.lower().replace('-', '').replace(chr(39), '')}@{L.FUND['domain']}"})
    return out


TITLES = ["Managing Director", "Director", "Vice President", "Associate"]


def build_bankers(rng: random.Random, firms: List[Dict[str, Any]], start: dt.date) -> List[Dict[str, Any]]:
    by_name = {f["name"]: f for f in firms}
    firsts = [n for n in L.FIRST_NAMES]
    used = set()
    bankers: List[Dict[str, Any]] = []

    def new_banker(first: str, last: str, nicks: List[str], firm: Dict[str, Any], title: str,
                   sectors: List[str]) -> Dict[str, Any]:
        b = {"id": f"B{len(bankers) + 1:03d}", "first": first, "last": last, "name": f"{first} {last}",
             "nicknames": nicks, "title": title, "sectors": sectors,
             "activity": round(rng.lognormvariate(0, 0.7), 3),
             "stints": [{"firm": firm["id"], "from": iso(start), "to": None, "how": "start"}]}
        used.add((first, last))
        bankers.append(b)
        return b

    all_sectors = list(L.SECTORS)
    # planted similar-name pairs first, at chosen firms
    roles = [("Managing Director", ["Healthcare"]), ("Director", ["Industrials"]),
             ("Managing Director", ["Software"]), ("Director", ["Consumer"]),
             ("Director", ["Healthcare"]), ("Vice President", ["Healthcare"]),
             ("Managing Director", ["Healthcare", "Business Services"]),
             ("Vice President", ["Healthcare", "Business Services"])]
    plant = [(L.FIRMS[fi][0], t, secs) for fi, (t, secs) in zip(L.PLANT_FIRMS, roles)]
    k = 0
    for a, b in L.SIMILAR_PAIRS:
        for (first, last, nick) in (a, b):
            fname, title, secs = plant[k]
            k += 1
            nb = new_banker(first, last, [nick] if nick != first else [], by_name[fname], title, secs)
            nb["activity"] = max(nb["activity"], 2.2)        # make sure each sends enough deals
            nb["planted_similar"] = True
    counts = {"bulge": (4, 5), "mid-market": (3, 4), "boutique": (2, 3)}
    surnames = list(L.SURNAMES)
    rng.shuffle(surnames)
    si = 0
    for f in firms:
        have = sum(1 for b in bankers if b["stints"][0]["firm"] == f["id"])
        n = rng.randint(*counts[f["tier"]]) - have
        for j in range(max(0, n)):
            while True:
                first = rng.choice(firsts)
                last = surnames[si % len(surnames)]
                si += 1
                if (first, last) not in used and last not in L.PLANTED_SURNAMES:
                    break
            title = wchoice(rng, TITLES, [0.35, 0.3, 0.25, 0.1])
            if f["focus"] == ["*"]:
                secs = rng.sample(all_sectors, rng.choice([1, 1, 2]))
            else:
                secs = rng.sample(f["focus"], min(len(f["focus"]), rng.choice([1, 2, 2])))
            new_banker(first, last, list(L.FIRST_NAMES.get(first, [])), f, title, secs)
    return bankers


def firm_of(banker: Dict[str, Any], day: str) -> Optional[str]:
    for s in banker["stints"]:
        if s["from"] <= day and (s["to"] is None or day < s["to"]):
            return s["firm"]
    return None


def apply_moves(rng: random.Random, bankers: List[Dict[str, Any]], firms: List[Dict[str, Any]],
                n_movers: int) -> List[Dict[str, Any]]:
    fid = {f["name"]: f["id"] for f in firms}
    firm_by_id = {f["id"]: f for f in firms}
    quarry = fid[L.FIRMS[L.MOVE_TARGET][0]]
    merged = {f["id"] for f in firms if f["merged_into"]}
    moves = []
    pool = [b for b in bankers if not b.get("planted_similar") and b["title"] in ("Managing Director", "Director", "Vice President")
            and b["stints"][0]["firm"] != quarry and b["stints"][0]["firm"] not in merged]
    rng.shuffle(pool)
    # 3 healthcare/software bankers go to the MOVE_TARGET boutique (multi-hop question target)
    q_pool = [b for b in pool if set(b["sectors"]) & {"Healthcare", "Software"}][:3]
    rest = [b for b in pool if b not in q_pool][: n_movers - len(q_pool)]
    for b in q_pool + rest:
        when = D(2024, 2, 1) + dt.timedelta(days=rng.randint(0, 640))      # Feb 2024 .. Nov 2025
        while when.weekday() >= 5:
            when += dt.timedelta(days=1)
        old = b["stints"][-1]["firm"]
        if b in q_pool:
            new = quarry
        else:
            cands = [f for f in firms if f["id"] != old and f["id"] not in merged
                     and (f["focus"] == ["*"] or set(f["focus"]) & set(b["sectors"]))]
            new = rng.choice(cands)["id"]
        b["stints"][-1]["to"] = iso(when)
        b["stints"].append({"firm": new, "from": iso(when), "to": None, "how": "move"})
        if firm_by_id[new]["focus"] != ["*"]:
            keep = [s for s in b["sectors"] if s in firm_by_id[new]["focus"]]
            b["sectors"] = keep or [firm_by_id[new]["focus"][0]]
        moves.append({"banker": b["id"], "from_firm": old, "to_firm": new, "date": iso(when)})
    # merger: everyone still at the acquired firm on the date transfers to the acquirer
    for f in firms:
        if not f["merged_into"]:
            continue
        when, acq = f["merged_into"]["date"], f["merged_into"]["firm"]
        for b in bankers:
            if b["stints"][-1]["firm"] == f["id"] and b["stints"][-1]["to"] is None:
                b["stints"][-1]["to"] = when
                b["stints"].append({"firm": acq, "from": when, "to": None, "how": "merger"})
    return moves


# ── deals ───────────────────────────────────────────────────────────────────────────────────────
MULT = {"Healthcare": (10, 15), "Software": (13, 21), "Business Services": (9, 13), "Industrials": (7, 11),
        "Consumer": (8, 13), "Financial Services": (10, 15), "Education": (9, 13), "Infrastructure Services": (8, 12)}
MARGIN = {"Healthcare": (0.12, 0.25), "Software": (0.22, 0.38), "Business Services": (0.10, 0.20),
          "Industrials": (0.12, 0.22), "Consumer": (0.10, 0.20), "Financial Services": (0.20, 0.35),
          "Education": (0.12, 0.25), "Infrastructure Services": (0.10, 0.18)}
STAGE_REASONS = {
    "screened": {"valuation": 3, "mandate_fit": 3, "growth": 2, "cyclicality": 1, "market_dynamics": 2,
                 "customer_concentration": 1.5, "regulatory": 0.6},
    "nda": {"quality_of_earnings": 2.5, "customer_concentration": 2.5, "growth": 2, "valuation": 2,
            "market_dynamics": 1.5, "regulatory": 0.8, "cyclicality": 0.8},
    "mgmt_meeting": {"management": 3, "valuation": 2.5, "growth": 1.5, "quality_of_earnings": 1.5,
                     "customer_concentration": 1},
    "ioi": {"valuation": 3, "quality_of_earnings": 2, "management": 1.5, "customer_concentration": 1},
    "ic": {"valuation": 2.5, "customer_concentration": 2, "regulatory": 1, "management": 1.5,
           "quality_of_earnings": 2, "market_dynamics": 1},
}
SECTOR_REASON_BOOST = {"Healthcare": {"regulatory": 3.5}, "Industrials": {"cyclicality": 3},
                       "Consumer": {"market_dynamics": 2}, "Software": {"valuation": 1.6},
                       "Infrastructure Services": {"cyclicality": 1.5}}
STAGES = ["screened", "nda", "mgmt_meeting", "ioi", "ic"]


def pick_reasons(rng: random.Random, stage: str, sector: str, carve_out: bool, n: int,
                 forced: Optional[str] = None) -> List[str]:
    w = dict(STAGE_REASONS[stage])
    for k, v in SECTOR_REASON_BOOST.get(sector, {}).items():
        if k in w:
            w[k] *= v
    if carve_out and stage in ("nda", "mgmt_meeting", "ic"):
        w["carve_out"] = 3
    out = [forced] if forced else []
    while len(out) < n:
        keys = [k for k in w if k not in out]
        if not keys:
            break
        out.append(wchoice(rng, keys, [w[k] for k in keys]))
    return out


def add_days(day: str, lo: int, hi: int, rng: random.Random, cap: Optional[str] = None) -> str:
    d = pdate(day) + dt.timedelta(days=rng.randint(lo, hi))
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    s = iso(d)
    return min(s, cap) if cap else s


def build_deal(rng: random.Random, did: str, codename: str, received: str, sector: str, subsector: str,
               company: str, descriptor: str, src: List[str], firms_at: List[str], tier: str,
               team: List[Dict[str, Any]], spec: Dict[str, Any], end: str,
               ebitda: Optional[float] = None) -> Dict[str, Any]:
    W = spec["world"]
    lo, hi = MARGIN[sector]
    if ebitda is None:
        ebitda = round(min(95.0, max(2.0, rng.lognormvariate(math.log(14), 0.75))), 1)
    revenue = round(ebitda / rng.uniform(lo, hi), 1)
    mlo, mhi = MULT[sector]
    ev = round(ebitda * rng.uniform(mlo, mhi))
    carve = rng.random() < 0.07
    if carve:
        process = "carve-out sale"
    elif tier == "bulge":
        process = wchoice(rng, ["broad auction", "limited auction", "bilateral"], [0.7, 0.25, 0.05])
    elif tier == "mid-market":
        process = wchoice(rng, ["broad auction", "limited auction", "bilateral"], [0.45, 0.45, 0.10])
    else:
        process = wchoice(rng, ["broad auction", "limited auction", "bilateral"], [0.2, 0.5, 0.3])
    leads = [t for t in team if sector in t["sectors"] and t["title"] in ("Partner", "Principal")]
    lead = rng.choice(leads)
    others = [t for t in team if sector in t["sectors"] and t["title"] not in ("Partner", "Principal")]
    members = [lead["id"]] + [t["id"] for t in rng.sample(others, min(len(others), rng.choice([1, 1, 2])))]
    stages = {"screened": received}
    reached = "screened"
    outcome, reasons, decision = None, [], None
    n_reasons = int(wchoice(rng, list(W["multi_reason"]), list(W["multi_reason"].values())))
    ev_m = ev * 1e6
    mand = L.FUND["mandate"]
    # screening
    if ev_m < mand["ev_min"] and rng.random() < 0.85:
        outcome, reasons = "passed", pick_reasons(rng, "screened", sector, carve, n_reasons, "size_small")
    elif ev_m > mand["ev_max"] and rng.random() < 0.85:
        outcome, reasons = "passed", pick_reasons(rng, "screened", sector, carve, n_reasons, "size_large")
    elif rng.random() < 0.035:
        outcome, reasons = "seller_withdrew", ["seller_withdrew"]
    elif rng.random() < 0.45:
        outcome, reasons = "passed", pick_reasons(rng, "screened", sector, carve, n_reasons)
    if outcome is None:
        p_next = {"nda": 1.0, "mgmt_meeting": 0.5, "ioi": 0.75, "ic": 0.7}
        prev = received
        gaps = {"nda": (3, 16), "mgmt_meeting": (18, 45), "ioi": (10, 35), "ic": (20, 50)}
        for st in ["nda", "mgmt_meeting", "ioi", "ic"]:
            if rng.random() > p_next[st]:
                # we stop at `reached`
                r = rng.random()
                if reached == "ioi" and r < 0.45:
                    outcome, reasons = "lost", ["outbid"]
                elif r < 0.05:
                    outcome, reasons = "seller_withdrew", ["seller_withdrew"]
                else:
                    outcome, reasons = "passed", pick_reasons(rng, reached, sector, carve, n_reasons)
                break
            prev = add_days(prev, *gaps[st], rng)
            stages[st] = prev
            reached = st
        if outcome is None:          # reached IC
            r = rng.random()
            if r < 0.27:
                outcome, reasons = "passed", pick_reasons(rng, "ic", sector, carve, n_reasons)   # IC declined
            elif r < 0.67:
                outcome, reasons = "won", []
            elif r < 0.92:
                outcome, reasons = "lost", ["outbid"]
            else:
                outcome, reasons = "lost", ["lost_strategic"]
    last = stages[reached]
    decision = add_days(last, 2, 20 if reached == "screened" else 30, rng)
    if decision > end:
        outcome, reasons, decision = "active", [], None
        # trim stage dates beyond the period end
        stages = {k: v for k, v in stages.items() if v <= end}
        reached = [s for s in STAGES if s in stages][-1]
    reason_recorded = True
    if outcome == "passed" and reached == "screened" and rng.random() < W["reason_unrecorded_rate"] / 0.6:
        reason_recorded = False
    competitors, winner = [], None
    if reached in ("ioi", "ic") and outcome in ("won", "lost", "passed") and rng.random() < W["competitors_known_rate"]:
        competitors = rng.sample(L.SPONSORS, rng.choice([1, 2, 2, 3]))
    if outcome == "lost":
        if reasons == ["lost_strategic"]:
            winner = rng.choice(L.STRATEGICS)
        else:
            winner = competitors[0] if competitors else rng.choice(L.SPONSORS)
            if winner not in competitors:
                competitors = [winner] + competitors
    ioi_value = None
    if "ioi" in stages:
        ioi_value = round(ev * rng.uniform(0.88, 1.02))
    return {"id": did, "codename": f"Project {codename}", "company": company, "sector": sector,
            "subsector": subsector, "descriptor": descriptor, "region": None,
            "received": received, "bankers": src, "firms": firms_at, "process": process,
            "carve_out": carve, "revenue_m": revenue, "ebitda_m": ebitda, "ev_guidance_m": ev,
            "ioi_value_m": ioi_value, "stages": stages, "stage_reached": reached, "outcome": outcome,
            "decision_date": decision, "reasons": reasons if reason_recorded else [],
            "reason_recorded": reason_recorded if outcome == "passed" else None,
            "team": members, "lead": lead["id"], "competitors": competitors, "winner": winner,
            "reshow_of": None, "reshown_as": None, "via": "email"}


def build_world(spec: Dict[str, Any]) -> Dict[str, Any]:
    rng = random.Random(spec["seed"])
    start, end = pdate(spec["period"]["start"]), pdate(spec["period"]["end"])
    firms = build_firms(start, end)
    firm_by = {f["id"]: f for f in firms}
    team = build_team()
    bankers = build_bankers(rng, firms, start)
    moves = apply_moves(rng, bankers, firms, spec["world"]["banker_movers"])

    codes = list(dict.fromkeys(L.CODENAME_WORDS))
    rng.shuffle(codes)
    company_names = [f"{a} {b}" for a in L.COMPANY_WORDS_A for b in sorted({x for v in L.COMPANY_WORDS_B.values() for x in v})]
    used_companies: set = set()

    def company_for(sector: str, sub: str) -> str:
        words = L.COMPANY_WORDS_SUB.get(sub) or L.COMPANY_WORDS_B[sector]
        while True:
            name = f"{rng.choice(L.COMPANY_WORDS_A)} {rng.choice(words)}"
            if name not in used_companies:
                used_companies.add(name)
                return name

    def eligible(sector: str, day: str, exclude_firms: tuple = ()) -> List[Dict[str, Any]]:
        out = []
        for b in bankers:
            fid = firm_of(b, day)
            if not fid or fid in exclude_firms:
                continue
            if sector in b["sectors"]:
                out.append(b)
        return out

    sectors = list(L.SECTORS)
    sweights = [L.SECTORS[s][0] for s in sectors]
    n = spec["world"]["deals"]
    span = (end - start).days
    days = sorted(start + dt.timedelta(days=rng.randint(0, span - 1)) for _ in range(n))
    deals: List[Dict[str, Any]] = []
    for i, d0 in enumerate(days):
        while d0.weekday() >= 5:
            d0 += dt.timedelta(days=1)
        day = iso(min(d0, end))
        sector = wchoice(rng, sectors, sweights)
        sub = rng.choice(L.SECTORS[sector][1])
        cands = eligible(sector, day)
        b1 = wchoice(rng, cands, [b["activity"] for b in cands])
        src = [b1["id"]]
        if rng.random() < spec["world"]["co_sourced_rate"]:
            same = [b for b in cands if b["id"] != b1["id"] and firm_of(b, day) == firm_of(b1, day)]
            other = [b for b in cands if firm_of(b, day) != firm_of(b1, day)]
            pool = same if (same and rng.random() < 0.7) else other
            if pool:
                src.append(rng.choice(pool)["id"])
        bmap = {b["id"]: b for b in bankers}
        firms_at = list(dict.fromkeys(firm_of(bmap[x], day) for x in src))
        tier = firm_by[firms_at[0]]["tier"]
        deal = build_deal(rng, f"D{i + 1:03d}", codes[i], day, sector, sub, company_for(sector, sub),
                          rng.choice(L.DESCRIPTORS[sub]), src, firms_at, tier, team, spec, iso(end))
        deal["region"] = rng.choice(L.REGIONS)
        if rng.random() < spec["world"]["phone_only_rate"]:
            deal["via"] = rng.choice(["phone", "conference"])
        deals.append(deal)

    # re-shows: same company re-marketed later by a banker at a different firm
    bmap = {b["id"]: b for b in bankers}
    cands = [d for d in deals if d["outcome"] in ("passed", "seller_withdrew") and d["received"] <= "2025-03-31"]
    rng.shuffle(cands)
    k = len(deals)
    made = 0
    for orig in cands:
        if made >= spec["world"]["reshows"]:
            break
        day = add_days(orig["received"], 270, 600, rng)
        if day > "2026-05-15":
            continue
        pool = eligible(orig["sector"], day, exclude_firms=tuple(orig["firms"]))
        pool = [b for b in pool if b["id"] not in orig["bankers"]]
        if not pool:
            continue
        b1 = wchoice(rng, pool, [b["activity"] for b in pool])
        k += 1
        made += 1
        fid = firm_of(b1, day)
        deal = build_deal(rng, f"D{k:03d}", codes[k - 1], day, orig["sector"], orig["subsector"], orig["company"],
                          orig["descriptor"], [b1["id"]], [fid], firm_by[fid]["tier"], team, spec, iso(end),
                          ebitda=round(orig["ebitda_m"] * rng.uniform(1.05, 1.25), 1))
        deal["region"] = orig["region"]
        deal["reshow_of"] = orig["id"]
        orig["reshown_as"] = deal["id"]
        deals.append(deal)
    deals.sort(key=lambda d: (d["received"], d["id"]))

    world = {"version": spec["version"], "seed": spec["seed"], "period": spec["period"],
             "fund": L.FUND, "team": team, "firms": firms, "bankers": bankers, "moves": moves,
             "sponsors": L.SPONSORS, "strategics": L.STRATEGICS, "deals": deals}
    world["noise"] = plan_noise(random.Random(spec["seed"] + 1), world, spec)
    return world


# ── noise plan (how documents will misrepresent the world; truth stays in `deals`) ─────────────────
def plan_noise(rng: random.Random, world: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    N = spec["noise"]
    deals = world["deals"]
    snap = spec["crm_snapshot"]
    crm: Dict[str, Dict[str, Any]] = {}
    contradictions: List[Dict[str, Any]] = []
    ids = [d["id"] for d in deals]
    order = list(ids)
    rng.shuffle(order)
    n_missing = round(len(ids) * N["crm_missing_rate"])
    n_stale = round(len(ids) * N["crm_stale_rate"])
    missing = set(order[:n_missing])
    stale_pool = [i for i in order[n_missing:] if len(next(d for d in deals if d["id"] == i)["stages"]) >= 2
                  or next(d for d in deals if d["id"] == i)["outcome"] != "active"]
    stale = set(stale_pool[:n_stale])
    byid = {d["id"]: d for d in deals}
    for d in deals:
        i = d["id"]
        if i in missing:
            crm[i] = {"present": False}
            continue
        row: Dict[str, Any] = {"present": True, "stale": i in stale}
        if i in stale:
            # frozen at an earlier point: the stage before the last one, status Active
            st = [s for s in STAGES if s in d["stages"]]
            frozen = st[-2] if len(st) >= 2 else st[-1]
            row["stage"] = frozen
            row["status"] = "Active"
            row["last_modified"] = d["stages"][frozen]
            if d["outcome"] != "active":
                contradictions.append({"deal": i, "field": "status", "crm_value": f"Active / {frozen}",
                                       "true_value": f"{d['outcome']} at {d['stage_reached']}",
                                       "truth_source": "later notes / emails (CRM row is stale)"})
        else:
            row["stage"] = d["stage_reached"]
            row["status"] = d["outcome"]
            row["last_modified"] = d["decision_date"] or d["stages"][d["stage_reached"]]
        row["sector_label"] = rng.choice(L.CRM_SECTOR_LABELS[d["subsector"]])
        row["banker"] = d["bankers"][0]
        row["reason"] = None
        if row["status"] in ("passed", "lost", "seller_withdrew") and d["reasons"]:
            row["reason"] = d["reasons"][0] if rng.random() > N["crm_reason_blank_rate"] else None
        crm[i] = row
    # deliberate contradictions on fresh rows
    fresh = [i for i in order if crm[i]["present"] and not crm[i]["stale"]]
    # sector mislabel — only deals that will have a teaser (render forces a teaser for them)
    mis = [i for i in fresh if byid[i]["subsector"] in L.CRM_MISLABEL][: N["crm_mislabel_count"]]
    for i in mis:
        crm[i]["sector_label"] = L.CRM_MISLABEL[byid[i]["subsector"]]
        crm[i]["mislabel"] = True
        contradictions.append({"deal": i, "field": "sector", "crm_value": crm[i]["sector_label"],
                               "true_value": f"{byid[i]['sector']} / {byid[i]['subsector']}",
                               "truth_source": "teaser"})
    wr = [i for i in fresh if i not in mis and byid[i]["outcome"] == "passed" and len(byid[i]["reasons"]) >= 1
          and crm[i]["reason"]][: N["crm_wrong_reason_count"]]
    for i in wr:
        d = byid[i]
        wrong = rng.choice([r for r in L.PASS_REASONS if r not in d["reasons"]
                            and L.REASONS[r][0] not in {L.REASONS[x][0] for x in d["reasons"]}])
        crm[i]["reason"] = wrong
        crm[i]["wrong_reason"] = True
        contradictions.append({"deal": i, "field": "pass_reason", "crm_value": wrong, "true_value": d["reasons"],
                               "truth_source": "pipeline notes after the decision"})
    wb = [i for i in fresh if i not in mis and i not in wr and len(byid[i]["bankers"]) == 1]
    done = 0
    bmap = {b["id"]: b for b in world["bankers"]}
    for i in wb:
        if done >= N["crm_wrong_banker_count"]:
            break
        d = byid[i]
        fid = d["firms"][0]
        colleagues = [b for b in world["bankers"] if b["id"] != d["bankers"][0] and firm_of(b, d["received"]) == fid]
        if not colleagues:
            continue
        crm[i]["banker"] = rng.choice(colleagues)["id"]
        crm[i]["wrong_banker"] = True
        done += 1
        contradictions.append({"deal": i, "field": "source_banker", "crm_value": crm[i]["banker"],
                               "true_value": d["bankers"][0], "truth_source": "banker email"})
    # old partial CSV export (true as of its date: stage/status then; ~60% of deals received by then)
    old = {}
    od = spec["crm_old_snapshot"]
    for d in deals:
        if d["received"] > od or rng.random() < 0.35:
            continue
        st = [s for s in STAGES if s in d["stages"] and d["stages"][s] <= od]
        decided = d["decision_date"] and d["decision_date"] <= od
        old[d["id"]] = {"stage": st[-1], "status": d["outcome"] if decided else "Active",
                        "sector_label": rng.choice(L.CRM_SECTOR_LABELS[d["subsector"]])}
    return {"crm": crm, "crm_old": old, "contradictions": contradictions}


WORLD_JSON = os.path.join(HERE, "world.json")


def dump_world(path: str = WORLD_JSON) -> Dict[str, Any]:
    import json
    world = build_world(load_spec())
    with open(path, "w", encoding="utf-8") as f:
        json.dump(world, f, indent=1, sort_keys=True, default=sorted)
        f.write("\n")
    return world


def load_world(path: str = WORLD_JSON) -> Dict[str, Any]:
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    w = dump_world()
    print(f"world v{w['version']}: {len(w['firms'])} firms, {len(w['bankers'])} bankers, "
          f"{len(w['deals'])} deals, {len(w['moves'])} moves, {len(w['noise']['contradictions'])} contradictions")
