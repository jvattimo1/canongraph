"""Round 3 questions with gold computed FROM THE WORLDS (never from CanonGraph output).

    python scripts/eval/round3/questions.py [--out scripts/eval/round3/questions.yaml] [--fund-manifest M]

Seven sets (pre-registration, "Question sets"): S1 relationship / multi-hop, S2 counting /
aggregate, S3 change detection, S4 calls, S5 cross-deal, S6 memo job, S7 control lookups.
Corpora: FUND = the E0e deal-flow corpus (tests/eval/dealflow), DEAL_A / DEAL_B = dataroom.py.

Every question carries `carriers`: the rendered files whose recorded facts state the gold (the
generator's own bookkeeping). FUND questions are only emitted when EVERY fact they need is stated
in at least one rendered deal-flow document (the deal-flow render plan is the carrier record), so
no question is unanswerable by construction. None of these questions repeats an E0e question; the
E0e TEST split is untouched.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import os
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from tests.eval.dealflow import world as DFW                       # noqa: E402
from tests.eval.dealflow.gold import Gold                           # noqa: E402
from tests.eval.dealflow.questions import REASON_ALIASES            # noqa: E402
from tests.eval.dealflow.render import plan as df_plan              # noqa: E402
import dataroom as DR                                               # noqa: E402

OUT = os.path.join(HERE, "questions.yaml")
SETS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7")
EXPECTED = {"S1": 16, "S2": 16, "S3": 8, "S4": 12, "S5": 8, "S6": 4, "S7": 12}


# ── aliases ──────────────────────────────────────────────────────────────────────────────────────

def _strip_suffix(name: str) -> str:
    for sfx in (" Inc.", " LLC"):
        if name.endswith(sfx):
            return name[: -len(sfx)]
    return name


def sup_aliases(s: Dict[str, Any]) -> List[str]:
    return list(dict.fromkeys([s["legal"], _strip_suffix(s["legal"]), s["trading"], s["code"]]))


def cust_aliases(c: Dict[str, Any]) -> List[str]:
    return list(dict.fromkeys([c["legal"], _strip_suffix(c["legal"]), c["brand"], c["code"]]))


def sys_aliases(name: str, brand: str) -> List[str]:
    short = name[len(brand) + 1:] if name.startswith(brand + " ") else name
    return [name] if short == name else [name, short]


def date_aliases(iso: str) -> List[str]:
    d = dt.date.fromisoformat(iso)
    mon, mo3 = d.strftime("%B"), d.strftime("%b")
    return [iso, f"{d.day} {mon} {d.year}", f"{mon} {d.day}, {d.year}", f"{d.day} {mo3} {d.year}",
            f"{mo3} {d.day}, {d.year}", f"{d.month}/{d.day}/{d.year}", f"{mon} {d.day} {d.year}"]


def pct_aliases(v: float) -> List[str]:
    return [f"{v}%", f"{v} %", f"{v} percent"]


# ── builder ──────────────────────────────────────────────────────────────────────────────────────

class QB:
    def __init__(self) -> None:
        self.qs: List[Dict[str, Any]] = []

    def add(self, qid: str, qset: str, corpora: Sequence[str], question: str, answer_type: str,
            gold: Dict[str, Any], carriers: Iterable[str], why: str, timeout: int = 600) -> None:
        assert qset in SETS
        self.qs.append({"id": qid, "set": qset, "corpora": list(corpora), "primary": corpora[0],
                        "question": question, "answer_type": answer_type, "gold": gold,
                        "carriers": sorted(dict.fromkeys(carriers)), "why_hard": why,
                        "timeout": timeout})


def _set(items: List[Dict[str, Any]], min_precision: float = 0.8) -> Dict[str, Any]:
    return {"items": items, "min_recall": 1.0 if len(items) <= 15 else 0.9, "min_precision": min_precision}


def _num(v: float, tol_rel: float = 0.005, tol_abs: float = 0.0, unit: str = "") -> Dict[str, Any]:
    return {"value": v, "tol_rel": tol_rel, "tol_abs": tol_abs, "unit": unit}


# ── deal rooms ───────────────────────────────────────────────────────────────────────────────────

class Room:
    def __init__(self, W: Dict[str, Any], key: str, docs: List[DR.Doc]):
        self.W, self.w, self.key = W, W["deals"][key], key
        self.docs = [d for d in docs if d.corpus == key]
        self.brand = self.w["target"]["brand"]

    def f(self, kind: str) -> str:
        return next(f"{self.key}/{d.path}" for d in self.docs if d.kind == kind)

    def files(self, kind: str) -> List[str]:
        return [f"{self.key}/{d.path}" for d in self.docs if d.kind == kind]

    def call(self, needle: str) -> str:
        return next(f"{self.key}/{d.path}" for d in self.docs if d.kind == "call" and needle in d.path)

    def sup(self, sid: str) -> Dict[str, Any]:
        return next(s for s in self.w["suppliers"] if s["id"] == sid)

    def contract_of_system(self, x: Dict[str, Any]) -> Dict[str, Any]:
        return next(c for c in self.w["contracts"] if c["id"] == x["contract"])


def deal_questions(qb: QB, W: Dict[str, Any], docs: List[DR.Doc]) -> None:
    for key in ("deal_a", "deal_b"):
        R = Room(W, key, docs)
        w, L, brand = R.w, R.w["letter"], R.brand
        tgt = f"{brand} ({w['codename']})"
        fin = w["financials"]
        v1, v2 = fin["plan_v1"], fin["plan_v2"]
        top = sorted(w["customers"], key=lambda c: -c["arr_total"]["FY25"])
        horizon = DR._plus(w["close"], 365)
        high = [s for s in w["suppliers"] if w["supplier_risk"][s["id"]] == "HIGH"]
        high_sys = {x["name"] for x in w["systems"] if x["supplier"] in {s["id"] for s in high}}
        coc_sys = [x for x in w["systems"] if R.contract_of_system(x)["coc"]]
        t1_exp = [x for x in w["systems"] if x["tier"] == 1 and R.contract_of_system(x)["end"] <= horizon]
        churn = next(c for c in w["customers"] if c["code"] == w["churn"]["customer_code"])
        ren = R.sup(w["renegotiation"]["supplier"])
        ss, ft = w["sell_side"], w["fund_team"]
        ex, net = W["expert"], W["expert_network"]

        # ── S1 relationship / multi-hop (7 per deal) ──
        c1 = top[1]
        qb.add(f"r3_{L}_s1_alias_customer", "S1", [key],
               f"In the {tgt} data room, the CIM lists a top customer called \"{c1['brand']}\". Under what legal "
               f"entity name does that customer appear in the customer ARR data, and what was its FY25 ARR?",
               "values", {"items": [[c1["legal"], _strip_suffix(c1["legal"])]],
                          "values": [_num(c1["arr_total"]["FY25"])]},
               [R.f("cim"), R.f("arr_cube")], "brand (CIM) -> trading name (customer master) -> legal name -> ARR rows")
        qb.add(f"r3_{L}_s1_coc_systems", "S1", [key],
               f"In the {tgt} data room, which application systems run under supplier contracts that contain a "
               "change-of-control clause? List every such system.",
               "set", _set([{"aliases": sys_aliases(x["name"], brand)} for x in coc_sys]),
               [R.f("inventory"), R.f("register")], "system -> contract ref -> register clause")
        prod_high = [p for p in w["products"] if set(p["systems"]) & high_sys]
        qb.add(f"r3_{L}_s1_products_high_risk", "S1", [key],
               f"In the {tgt} data room, which products depend on at least one system whose vendor the "
               "technology due diligence report rates HIGH risk?",
               "set", _set([{"aliases": sys_aliases(p["name"], brand)} for p in prod_high]),
               [R.f("architecture"), R.f("inventory"), R.f("tdd")],
               "product -> systems (architecture) -> vendor trading name (inventory) -> risk (TDD)")
        qb.add(f"r3_{L}_s1_tier1_expiring", "S1", [key],
               f"In the {tgt} data room, which Tier 1 systems run on supplier contracts that end on or before "
               "twelve months after the expected closing date given in the process letter?",
               "set", _set([{"aliases": sys_aliases(x["name"], brand)} for x in t1_exp]),
               [R.f("process_letter"), R.f("inventory"), R.f("register")],
               "close date (letter) + tier (inventory) + contract end (register)")
        qb.add(f"r3_{L}_s1_intro_deal", "S1", [key],
               f"Who introduced {w['codename']} to our fund, which firm were they with, and which of our "
               "partners did they send it to?",
               "set", _set([{"aliases": [ss["lead_banker_name"]]}, {"aliases": [ss["firm_name"]]},
                            {"aliases": [ft["partner"]]}], min_precision=0.6),
               [x for x in R.files("email") if "introduction.eml" in x], "email headers + signature")
        qb.add(f"r3_{L}_s1_intro_ceo", "S1", [key],
               f"Who introduced the CEO of {brand} to our Operating Partner, and what are the CEO's and the "
               "Operating Partner's names?",
               "set", _set([{"aliases": [ss["second_banker_name"]]}, {"aliases": [w["management"]["CEO"]["name"]]},
                            {"aliases": [W["operating_partner"]["name"]]}], min_precision=0.6),
               [x for x in R.files("email") if "Introduction -" in x], "a second banker, not the deal sender")
        qb.add(f"r3_{L}_s1_expert_intro", "S1", [key],
               f"For {w['codename']}, which expert network arranged the expert call, who at the network made "
               "the introduction, and where did the expert previously work?",
               "set", _set([{"aliases": [net["firm"]]}, {"aliases": [net["associate"]["name"]]},
                            {"aliases": [ex["former_employer"]]}], min_precision=0.6),
               [x for x in R.files("email") if "Expert" in x], "email body")

        # ── S2 counting / aggregate (3 per deal) ──
        bycat: Dict[str, int] = collections.defaultdict(int)
        for c in w["contracts"]:
            bycat[R.sup(c["supplier"])["category"]] += c["annual_k"]
        qb.add(f"r3_{L}_s2_value_by_category", "S2", [key],
               f"In the {tgt} contract register, what is the total annual contract value ($k) for each "
               "supplier category?",
               "table", {"rows": [{"keys": [[cat]], "values": [_num(v)]} for cat, v in sorted(bycat.items())],
                         "min_recall": 1.0, "min_precision": 0.8},
               [R.f("register")], "group-by over a sheet")
        totals = sorted(c["arr_total"]["FY25"] for c in w["customers"])
        thr = 1000 if 3 <= sum(t >= 1000 for t in totals) <= 15 else 500
        n_over = sum(t >= thr for t in totals)
        qb.add(f"r3_{L}_s2_customers_over", "S2", [key],
               f"How many {brand} customers had total FY25 ARR of at least ${thr:,}k (summing all products)?",
               "numeric", _num(n_over, 0, 0, "count"), [R.f("arr_cube")], "sum per customer across product rows")
        top5 = round(100.0 * sum(c["arr_total"]["FY25"] for c in top[:5]) / fin["arr_total_FY25"], 1)
        qb.add(f"r3_{L}_s2_top5_share", "S2", [key],
               f"What share of {brand}'s total FY25 ARR came from its five largest customers (per the ARR data)?",
               "numeric", _num(top5, 0, 0.5, "%"), [R.f("arr_cube")], "aggregate + ranking + ratio")

        # ── S3 change detection (4 per deal), after the update batch ──
        upd = w["update"]
        changed = [{"keys": [[met.split(" (")[0]], [p, p[:4]]], "values": [_num(v1[met][p]), _num(v2[met][p])]}
                   for met, p in DR.CHANGED_IN_V2]
        qb.add(f"r3_{L}_s3_plan_changes", "S3", [key],
               f"New documents for {w['codename']} arrived on {DR._fmt_date(upd)}. Which figures in the management "
               "business plan changed from the previous version? For each, give metric, period, old and new value.",
               "table", {"rows": changed, "min_recall": 1.0, "min_precision": 0.8},
               [R.f("plan_v1"), R.f("plan_v2")], "v1 -> v2 diff; most figures are unchanged (precision)")
        conf = [{"keys": [["Adjusted EBITDA", "adjusted EBITDA"], ["FY25", "2025"]],
                 "values": [_num(v1["Adjusted EBITDA ($k)"]["FY25A"]), _num(fin["qoe_adj_ebitda_FY25"])]},
                {"keys": [["recurring"], ["FY25", "2025"]],
                 "values": [_num(fin["recurring_pct_cim"], 0, 0.05), _num(fin["recurring_pct_qoe"], 0, 0.05)]}]
        qb.add(f"r3_{L}_s3_new_conflicts", "S3", [key],
               f"Leaving aside figures management simply updated in the new plan version, which figures in the "
               f"documents for {w['codename']} received on {DR._fmt_date(upd)} conflict with figures in earlier "
               "documents? Give both values and their sources.",
               "table", {"rows": conf, "min_recall": 1.0, "min_precision": 0.8},
               [R.f("qoe"), R.f("plan_v1"), R.f("cim")], "QoE vs management, QoE vs CIM")
        hk = "Headcount (year-end)"
        qb.add(f"r3_{L}_s3_headcount_change", "S3", [key],
               f"How did the FY26 budget year-end headcount for {brand} change in the business plan received on "
               f"{DR._fmt_date(upd)}? Give the previous and the new figure.",
               "values", {"items": [], "values": [_num(v1[hk]["FY26B"], 0, 0), _num(v2[hk]["FY26B"], 0, 0)]},
               [R.f("plan_v1"), R.f("plan_v2")], "one cell, two versions")
        qb.add(f"r3_{L}_s3_unchanged_trap", "S3", [key],
               f"Did {brand}'s FY25 revenue change in the business plan received on {DR._fmt_date(upd)}? "
               "Give the figure.",
               "flag_value", {"flag": "unchanged", "values": [_num(v1["Revenue ($k)"]["FY25A"])]},
               [R.f("plan_v1"), R.f("plan_v2")], "trap: actuals are unchanged")

        # ── S4 calls (6 per deal) ──
        mcall = R.call("Management call " + DR._plus(w["received"], 6))
        cto = R.call("CTO deep dive")
        excall = R.call("Expert call")
        qb.add(f"r3_{L}_s4_churn", "S4", [key],
               f"According to management on the calls about {w['codename']}, which customer has given notice to "
               "leave, and on what date does the churn take effect?",
               "values", {"items": [cust_aliases(churn)], "dates": [date_aliases(w["churn"]["effective"])],
                          "values": []},
               [mcall], "stated only in the call (by brand)")
        qb.add(f"r3_{L}_s4_renegotiation", "S4", [key],
               f"What new annual fee did {brand}'s CTO say is being negotiated with {ren['trading']}, and what "
               "annual value does the current contract register show for that supplier?",
               "values", {"items": [], "values": [_num(w["renegotiation"]["new_k"]), _num(w["renegotiation"]["old_k"])]},
               [cto, R.f("register")], "call + register via trading -> legal name")
        qb.add(f"r3_{L}_s4_expert_price", "S4", [key],
               f"In the expert call for {w['codename']}, by how much did the expert say {w['competitor']} raised "
               "its list prices?",
               "numeric", _num(w["expert_claim"]["price_increase_pct"], 0, 0, "%"), [excall], "call-only")
        qb.add(f"r3_{L}_s4_decommission", "S4", [key],
               f"When does {brand}'s CTO plan to decommission {w['decommission']['system']}?",
               "values", {"items": [], "dates": [date_aliases(w["decommission"]["date"])], "values": []},
               [cto], "call-only")
        qb.add(f"r3_{L}_s4_nrr_disagree", "S4", [key],
               f"What FY25 net revenue retention did {brand}'s CEO give on the management call, and what does "
               "the CIM say?",
               "values", {"items": [], "values": [_num(fin["nrr_call"], 0, 0), _num(fin["nrr_cim"], 0, 0)]},
               [mcall, R.f("cim")], "call vs document")
        qb.add(f"r3_{L}_s4_migration_disagree", "S4", [key],
               f"How complete is {brand}'s migration off the legacy data centre according to the CTO, and "
               "according to the technology due diligence report?",
               "values", {"items": [], "values": [_num(100, 0, 0), _num(w["migration"]["tdd_pct"], 0, 0)]},
               [cto, R.f("tdd")], "call vs document")

        # ── S6 memo (2 per deal) ──
        mfacts = {
            "high_risk_suppliers": [s["trading"] for s in high],
            "coc_systems": [x["name"] for x in coc_sys],
            "tier1_expiring": [x["name"] for x in t1_exp],
            "migration": {"tdd_pct": w["migration"]["tdd_pct"], "cto_claim_pct": 100},
            "renegotiation": {"supplier": ren["trading"], "old_k": w["renegotiation"]["old_k"],
                              "new_k": w["renegotiation"]["new_k"]},
            "decommission": w["decommission"],
        }
        qb.add(f"r3_{L}_s6_memo_supplier_tech", "S6", [key],
               f"Write the 'Supplier and technology risk' section (at most one page) of an investment committee "
               f"memo on {w['codename']}. Cite a source for every figure and name.",
               "memo", {"key_points": [
                   "names the suppliers rated HIGH risk in the technology DD report: " + ", ".join(mfacts["high_risk_suppliers"]),
                   "names the systems on contracts with change-of-control clauses: " + ", ".join(mfacts["coc_systems"]),
                   "flags Tier 1 system(s) whose contract ends within 12 months of the expected close: " + ", ".join(mfacts["tier1_expiring"]),
                   f"notes the migration disagreement: CTO says 100% complete, the technology DD report says {w['migration']['tdd_pct']}%",
                   f"notes the renegotiation with {ren['trading']}: from ${w['renegotiation']['old_k']:,}k to about ${w['renegotiation']['new_k']:,}k a year",
                   f"mentions the planned decommissioning of {w['decommission']['system']} on {w['decommission']['date']}"],
                   "facts": mfacts},
               [R.f("tdd"), R.f("register"), R.f("inventory"), R.f("process_letter"), cto], "synthesis job",
               timeout=900)
        cfacts = {"top5_share_pct": top5, "largest": {"brand": top[0]["brand"], "legal": top[0]["legal"],
                                                      "arr_k": top[0]["arr_total"]["FY25"]},
                  "churn": {"brand": churn["brand"], "effective": w["churn"]["effective"]},
                  "nrr": {"cim": fin["nrr_cim"], "call": fin["nrr_call"]},
                  "recurring": {"cim": fin["recurring_pct_cim"], "qoe": fin["recurring_pct_qoe"]},
                  "customers": len(w["customers"])}
        qb.add(f"r3_{L}_s6_memo_customers", "S6", [key],
               f"Write the 'Customer concentration and retention' section (at most one page) of an investment "
               f"committee memo on {w['codename']}. Cite a source for every figure and name.",
               "memo", {"key_points": [
                   f"top-5 customers are about {top5}% of FY25 ARR",
                   f"largest customer is {top[0]['brand']} ({top[0]['legal']}) at about ${top[0]['arr_total']['FY25']:,}k FY25 ARR",
                   f"{churn['brand']} has given notice; churn effective {w['churn']['effective']}",
                   f"NRR disagreement: CIM {fin['nrr_cim']}% vs CEO on the call {fin['nrr_call']}%",
                   f"recurring revenue disagreement: CIM {fin['recurring_pct_cim']}% vs QoE {fin['recurring_pct_qoe']}%",
                   f"{len(w['customers'])} customers in total"],
                   "facts": cfacts},
               [R.f("arr_cube"), R.f("cim"), mcall, R.f("qoe")], "synthesis job", timeout=900)

        # ── S7 controls (4 per deal incl. one trap) ──
        qb.add(f"r3_{L}_s7_cfo", "S7", [key], f"Who is the CFO of {brand}?", "set",
               _set([{"aliases": [w["management"]["CFO"]["name"]]}], min_precision=0.5),
               [R.f("cim"), R.f("bios")], "lookup")
        c_ctl = next(c for c in w["contracts"] if not R.sup(c["supplier"])["shared"]
                     and c["supplier"] != w["renegotiation"]["supplier"])
        s_ctl = R.sup(c_ctl["supplier"])
        qb.add(f"r3_{L}_s7_contract_end", "S7", [key],
               f"When does {brand}'s contract with {s_ctl['legal']} end?", "values",
               {"items": [], "dates": [date_aliases(c_ctl["end"])], "values": []}, [R.f("register")], "lookup")
        qb.add(f"r3_{L}_s7_rev_fy24", "S7", [key], f"What was {brand}'s FY24 revenue?", "numeric",
               _num(v1["Revenue ($k)"]["FY24A"]), [R.f("cim"), R.f("plan_v1")], "lookup")
        trap_q = (f"What employee attrition rate did {brand} report for FY25?" if L == "A" else
                  f"What purchase price has {brand}'s board approved for the sale?")
        qb.add(f"r3_{L}_s7_trap", "S7", [key], trap_q, "abstain", {}, [], "not stated anywhere in the room")

    # ── S5 cross-deal (6 deal-deal) ──
    A, B = Room(W, "deal_a", docs), Room(W, "deal_b", docs)
    wa, wb = A.w, B.w
    both = [k for k in ("deal_a", "deal_b")]
    shared_s = [s for s in wa["suppliers"] if s["shared"]]
    qb.add("r3_X_s5_shared_suppliers", "S5", both,
           f"Which suppliers do both {wa['codename']} and {wb['codename']} contract with?",
           "set", _set([{"aliases": sup_aliases(s)} for s in shared_s]),
           [A.f("register"), B.f("register")], "two registers, two memories")
    shared_c = [c for c in wa["customers"] if c["shared"]]
    qb.add("r3_X_s5_shared_customers", "S5", both,
           f"Which customers are customers of both {wa['target']['brand']} and {wb['target']['brand']}?",
           "set", _set([{"aliases": cust_aliases(c)} for c in shared_c]),
           [A.f("arr_cube"), B.f("arr_cube")], "two ARR cubes")
    s_cmp = shared_s[0]
    ca = next(c for c in wa["contracts"] if c["supplier"] == s_cmp["id"])
    cb = next(c for c in wb["contracts"] if c["supplier"] == s_cmp["id"])
    more = wa if ca["annual_k"] > cb["annual_k"] else wb
    qb.add("r3_X_s5_shared_supplier_cost", "S5", both,
           f"Both targets buy from {s_cmp['legal']} — which target pays that supplier more per year, and what "
           "are the two annual contract values?",
           "values", {"items": [[more["target"]["brand"], more["codename"], more["target"]["legal"]]],
                      "values": [_num(ca["annual_k"]), _num(cb["annual_k"])]},
           [A.f("register"), B.f("register")], "cross-memory comparison")
    ma = round(100.0 * wa["financials"]["plan_v2"]["EBITDA ($k)"]["FY25A"] / wa["financials"]["plan_v2"]["Revenue ($k)"]["FY25A"], 1)
    mb = round(100.0 * wb["financials"]["plan_v2"]["EBITDA ($k)"]["FY25A"] / wb["financials"]["plan_v2"]["Revenue ($k)"]["FY25A"], 1)
    qb.add("r3_X_s5_margin_compare", "S5", both,
           f"Using the latest management business plans, compare FY25 EBITDA margin (reported EBITDA / revenue) "
           f"of {wa['target']['brand']} and {wb['target']['brand']}.",
           "values", {"items": [], "values": [_num(ma, 0, 0.15), _num(mb, 0, 0.15)]},
           [A.f("plan_v2"), B.f("plan_v2")], "two computations, two memories")
    shared_arr = sum(c["arr_total"]["FY25"] for c in wa["customers"] if c["shared"]) + \
        sum(c["arr_total"]["FY25"] for c in wb["customers"] if c["shared"])
    qb.add("r3_X_s5_shared_customer_arr", "S5", both,
           f"For the customers shared by {wa['target']['brand']} and {wb['target']['brand']}, what is their "
           "combined FY25 ARR across both targets?",
           "numeric", _num(shared_arr), [A.f("arr_cube"), B.f("arr_cube")], "join + sum across memories")
    qb.add("r3_X_s5_same_expert", "S5", both,
           f"Which expert did we consult on both {wa['codename']} and {wb['codename']}, and through which network?",
           "set", _set([{"aliases": [W["expert"]["name"]]}, {"aliases": [W["expert_network"]["firm"]]}],
                       min_precision=0.6),
           [x for x in A.files("email") if "Expert" in x] + [x for x in B.files("email") if "Expert" in x],
           "same person in two rooms")


# ── FUND (deal-flow) ─────────────────────────────────────────────────────────────────────────────

class Fund:
    def __init__(self, world: Dict[str, Any]):
        self.w, self.g = world, Gold(world)
        self.docs = df_plan(world, DFW.load_spec())
        self.by_fact: Dict[Any, List[str]] = collections.defaultdict(list)
        for d in self.docs:
            for f in d.facts:
                self.by_fact[(f[0], f[1])].append("fund/" + d.path)

    def stated(self, deals: Iterable[Dict[str, Any]], fields: Sequence[str]) -> bool:
        return all(any(self.by_fact.get((d["id"], f)) for f in fields) for d in deals)

    def cites(self, deals: Iterable[Dict[str, Any]], fields: Sequence[str], cap: int = 60) -> List[str]:
        out: List[str] = []
        for d in deals:
            for f in fields:
                out += self.by_fact.get((d["id"], f), [])
        return list(dict.fromkeys(out))[:cap]

    def banker_aliases(self, bid: str) -> List[str]:
        b = self.g.banker[bid]
        out = [b["name"]] + [f"{n} {b['last']}" for n in b["nicknames"]]
        if not b.get("planted_similar"):
            out.append(f"{b['first'][0]}. {b['last']}")
        return list(dict.fromkeys(out))


def _unique_top(counter: collections.Counter) -> Optional[Any]:
    mc = counter.most_common(2)
    if not mc or (len(mc) > 1 and mc[0][1] == mc[1][1]):
        return None
    return mc[0][0]


def fund_questions(qb: QB, W: Dict[str, Any]) -> None:
    F = Fund(DFW.load_world())
    w, g = F.w, F.g
    deals = w["deals"]
    BANK = ["banker", "firm"]

    def need(sel, fields, why):
        if not F.stated(sel, fields):
            raise SystemExit(f"fund question not answerable from the corpus ({why}); pick another")

    # S2 (10)
    f19 = g.firm["F19"]
    sel = [d for d in deals if "F19" in d["firms"] and d["received"][:4] == "2025"]
    need(sel, ["firm", "banker"], "F19 2025")
    qb.add("r3_F_s2_renamed_firm_2025", "S2", ["fund"],
           f"How many deals did {f19['current_name']} send us in 2025, counting any sent under a former name?",
           "numeric", _num(len(sel), 0, 0, "count"), F.cites(sel, BANK), "renamed firm; count by year")
    merged = next(f for f in w["firms"] if f["merged_into"])
    acq = g.firm[merged["merged_into"]["firm"]]
    sel = [d for d in deals if set(d["firms"]) & {merged["id"], acq["id"]}]
    need(sel, ["firm", "banker"], "merged")
    qb.add("r3_F_s2_merged_firm_total", "S2", ["fund"],
           f"{acq['current_name']} absorbed another advisory firm during the period. Which firm, and how many deals "
           "did the two firms send us in total over the whole period?",
           "values", {"items": [[merged["names"][0]["name"]]], "values": [_num(len(sel), 0, 0)]},
           F.cites(sel, BANK), "merger announcement + counts under two names")
    bc = collections.Counter(b for d in deals if d["sector"] == "Software" for b in d["bankers"])
    tb = _unique_top(bc)
    assert tb, "software banker tie"
    qb.add("r3_F_s2_rank_banker_software", "S2", ["fund"],
           "Which banker sent us the most software deals over the whole period, and how many?",
           "values", {"items": [F.banker_aliases(tb)], "values": [_num(bc[tb], 0, 0)]},
           F.cites([d for d in deals if tb in d["bankers"]], ["banker"]), "ranking over nicknames/initials")
    sel = [d for d in deals if d["outcome"] == "passed" and d["reason_recorded"] and "growth" in d["reasons"]]
    need(sel, ["reason"], "growth reason")
    qb.add("r3_F_s2_count_growth_pass", "S2", ["fund"],
           "Over the whole period, on how many deals did we pass with weak or stalled growth given as a reason "
           "(alone or among others)?",
           "numeric", _num(len(sel), 0, 0, "count"), F.cites(sel, ["reason"]), "reasons live in notes/emails")
    sel = [d for d in deals if len(d["bankers"]) == 2]
    need(sel, ["banker"], "co-sourced")
    qb.add("r3_F_s2_count_cosourced", "S2", ["fund"],
           "How many deals were sent to us jointly by two bankers?", "numeric", _num(len(sel), 0, 0, "count"),
           F.cites(sel, ["banker"]), "count of multi-valued field")
    sel = [d for d in deals if d["outcome"] == "lost"]
    need(sel, ["outcome"], "lost")
    qb.add("r3_F_s2_count_lost", "S2", ["fund"],
           "On how many deals did we bid but lose to another buyer?", "numeric", _num(len(sel), 0, 0, "count"),
           F.cites(sel, ["outcome", "winner"]), "outcome across notes")
    fc = collections.Counter(f for d in deals if d["received"][:4] == "2024" for f in d["firms"])
    tf = _unique_top(fc)
    assert tf, "2024 firm tie"
    sel = [d for d in deals if d["received"][:4] == "2024"]
    need(sel, ["firm", "banker"], "2024 firms")
    qb.add("r3_F_s2_rank_firm_2024", "S2", ["fund"],
           "Which advisory firm sent us the most deals received in 2024, and how many?",
           "values", {"items": [g.firm_aliases(tf)], "values": [_num(fc[tf], 0, 0)]},
           F.cites([d for d in sel if tf in d["firms"]], BANK), "ranking within a year")
    qb.add("r3_F_s2_distinct_firms_2024", "S2", ["fund"],
           "How many different advisory firms sent us at least one deal received in 2024 (count a renamed firm once)?",
           "numeric", _num(len({f for d in sel for f in d["firms"]}), 0, 0, "count"), F.cites(sel, BANK)[:60],
           "distinct count with a rename")
    sc = collections.Counter(d["sector"] for d in deals if d["received"][:4] == "2025")
    ts = _unique_top(sc)
    assert ts
    qb.add("r3_F_s2_rank_sector_2025", "S2", ["fund"],
           "Which sector produced the most inbound deals received in 2025, and how many?",
           "values", {"items": [[ts]], "values": [_num(sc[ts], 0, 0)]},
           F.cites([d for d in deals if d["received"][:4] == "2025" and d["sector"] == ts], ["subsector"]),
           "sector labels vary by document")
    sel = [d for d in deals if d["received"][:4] == "2024" and d["sector"] == "Healthcare"]
    ev = [d for d in sel if d.get("ebitda_m") is not None]
    need(ev, ["ebitda_m"], "ebitda")
    tot = round(sum(d["ebitda_m"] for d in ev), 1)
    qb.add("r3_F_s2_sum_ebitda_hc_2024", "S2", ["fund"],
           "What is the total EBITDA ($M) of all healthcare deals we received in 2024, as stated by the bankers?",
           "numeric", _num(tot, 0.01, 0, "$M"), F.cites(ev, ["ebitda_m"]), "sum over many documents")

    # S1 (2)
    movers = []
    for m in w["moves"]:
        pre = [d for d in deals if m["banker"] in d["bankers"] and d["received"] < m["date"]]
        post = [d for d in deals if m["banker"] in d["bankers"] and d["received"] >= m["date"]]
        if len(pre) >= 2 and len(post) >= 2:
            movers.append((m, pre, post))
    movers.sort(key=lambda x: x[0]["banker"])
    m, pre, post = movers[0]
    need(pre + post, ["banker"], "mover")
    qb.add("r3_F_s1_mover_counts", "S1", ["fund"],
           f"{g.banker_name(m['banker'])} changed advisory firms during the period. Which firm did they move to, "
           "and how many deals did they send us before and after the move?",
           "values", {"items": [g.firm_aliases(m["to_firm"])], "values": [_num(len(pre), 0, 0), _num(len(post), 0, 0)]},
           F.cites(pre + post, ["banker"]), "move visible via announcements/signatures")
    rs = sorted([d for d in deals if d["reshow_of"]], key=lambda d: d["id"])
    later = rs[0]
    earlier = next(d for d in deals if d["id"] == later["reshow_of"])
    need([later, earlier], ["codename", "banker"], "reshow")
    qb.add("r3_F_s1_reshow", "S1", ["fund"],
           f"{later['codename']} was a company we had already seen under another codename. What was the earlier "
           "codename, what is the company, and which banker sent each version?",
           "set", _set([{"aliases": [earlier["codename"], earlier["codename"].replace("Project ", "")]},
                        {"aliases": [later["company"]]},
                        {"aliases": F.banker_aliases(earlier["bankers"][0])},
                        {"aliases": F.banker_aliases(later["bankers"][0])}], min_precision=0.6),
           F.cites([later, earlier], ["codename", "banker", "company", "reshow_of"]), "codename -> company -> codename")

    # S7 (4)
    def pick(field: str, k: int = 0):
        c = [d for d in deals if F.by_fact.get((d["id"], field)) and d["id"] not in used]
        c.sort(key=lambda d: d["id"])
        d = c[(len(c) // 3 + 7 * k) % len(c)]
        used.add(d["id"])
        return d
    used: set = {later["id"], earlier["id"]}
    d = pick("company")
    qb.add("r3_F_s7_company", "S7", ["fund"], f"Which company is {d['codename']}?", "set",
           _set([{"aliases": [d["company"]]}], min_precision=0.5), F.cites([d], ["company"]), "lookup")
    d = pick("ev_guidance_m")
    qb.add("r3_F_s7_ev_guidance", "S7", ["fund"], f"What enterprise value guidance ($M) did the banker give for "
           f"{d['codename']}?", "numeric", _num(d["ev_guidance_m"], 0.005, 0, "$M"),
           F.cites([d], ["ev_guidance_m"]), "lookup")
    d = pick("ebitda_m", 1)
    qb.add("r3_F_s7_ebitda", "S7", ["fund"], f"What EBITDA ($M) was quoted for {d['codename']}?", "numeric",
           _num(d["ebitda_m"], 0.005, 0, "$M"), F.cites([d], ["ebitda_m"]), "lookup")
    d = pick("received", 2)
    qb.add("r3_F_s7_received", "S7", ["fund"], f"On what date did we receive {d['codename']}?", "values",
           {"items": [], "dates": [date_aliases(d["received"])], "values": []}, F.cites([d], ["received"]), "lookup")

    # S5 deal x fund (2)
    for key in ("deal_a", "deal_b"):
        dw = W["deals"][key]
        ss = dw["sell_side"]
        if key == "deal_a":
            mine = [d for d in deals if ss["lead_banker"] in d["bankers"]]
            need(mine, ["banker"], "lead banker deals")
            npass = sum(d["outcome"] == "passed" for d in mine)
            qb.add("r3_A_s5_banker_dealflow", "S5", ["deal_a", "fund"],
                   f"The banker who introduced {dw['codename']} to us: how many deals has that banker sent us in our "
                   "deal-flow records, and on how many of those did we pass?",
                   "values", {"items": [F.banker_aliases(ss["lead_banker"])],
                              "values": [_num(len(mine), 0, 0), _num(npass, 0, 0)]},
                   [f"deal_a/{x.path}" for x in DR.plan(W) if x.corpus == key and x.kind == "email"
                    and "introduction" in x.path] + F.cites(mine, ["banker", "outcome"]), "deal room -> fund memory")
        else:
            fid = ss["firm_id"]
            bc = collections.Counter(b for d in deals if fid in d["firms"] for b in d["bankers"])
            tb = _unique_top(bc)
            assert tb, "deal_b firm banker tie"
            qb.add("r3_B_s5_bank_top_banker", "S5", ["deal_b", "fund"],
                   f"Which bank is running the sale of {dw['codename']}, and which banker at that bank has sent us the "
                   "most deals in our deal-flow records?",
                   "values", {"items": [g.firm_aliases(fid), F.banker_aliases(tb)], "values": []},
                   [f"deal_b/{x.path}" for x in DR.plan(W) if x.corpus == key and x.kind == "process_letter"]
                   + F.cites([d for d in deals if tb in d["bankers"]], ["banker"]), "deal room -> fund ranking")


def build() -> List[Dict[str, Any]]:
    W = DR.load()
    docs = DR.plan(W)
    qb = QB()
    deal_questions(qb, W, docs)
    fund_questions(qb, W)
    qs = qb.qs
    cnt = collections.Counter(q["set"] for q in qs)
    assert dict(cnt) == EXPECTED, f"set sizes {dict(cnt)} != {EXPECTED}"
    assert len({q["id"] for q in qs}) == len(qs)
    return qs


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def dump(path: str = OUT) -> str:
    qs = build()
    text = yaml.safe_dump({"version": 1, "registered": "2026-10-22", "questions": qs}, sort_keys=False,
                          allow_unicode=True, width=120)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return sha256_text(text)


def load(path: str = OUT) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)["questions"]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    print(f"wrote {a.out} sha256={dump(a.out)}")
