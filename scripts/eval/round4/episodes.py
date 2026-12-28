"""Round 4 episodes: gold computed FROM THE WORLDS (never from any arm's output).

    python scripts/eval/round4/episodes.py [--out episodes.json]       # (re)generate, deterministic
    python scripts/eval/round4/episodes.py --summary                   # counts per group / sessions

An EPISODE is one scripted conversation with a fresh agent process per session. Sessions are run in order
against persistent state (arm A: a working folder; arm B: a memory). Only the FINAL session is graded;
earlier sessions are the "work" (reads, conclusions, decisions, preferences, open questions) and, for the
update / change groups, the point after which the folder gains new versions.

    {"id", "group", "deal", "start": "base" | "full", "tags": [...], "why",
     "sessions": [{"n", "user", "pre": [{"op": "add_batch", "batch": "update"}], "graded": bool,
                   # final session only:
                   "answer_type", "gold", "carriers", "no_cite", "needs_memory"}]}

Eight job-type groups (letters follow the agent-memory research note, section 5):
  L lookup (incl. "map" questions: which documents cover X / how does X tie to Y)   12
  V vocabulary mismatch                                                             10
  T update / currency: the latest value wins, after new versions land               10
  C change: what changed since the previous session                                 10
  N numeric / aggregate                                                             10
  X conflict: documents disagree (explicit and unprompted)                          10
  S session continuity: decisions, preferences, open questions from earlier sessions 16
  A abstain: "not stated" traps (incl. one continuity trap)                         10
Every template is instantiated for both deal rooms (deal_a, deal_b) of the Round 3 worlds.
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import tempfile
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import common  # noqa: E402,F401

import dataroom as DR       # noqa: E402
import grade as GR          # noqa: E402
import mirror as MI         # noqa: E402
import questions as QS      # noqa: E402

OUT = os.path.join(HERE, "episodes.json")
EXPECTED = {"L": 12, "V": 10, "T": 10, "C": 10, "N": 10, "X": 10, "S": 16, "A": 10}
SESSION_COUNT = None        # filled by summary()


# ── small builders ───────────────────────────────────────────────────────────────────────────────

def _num(v: float, tol_rel: float = 0.005, tol_abs: float = 0.0, unit: str = "") -> Dict[str, Any]:
    return QS._num(v, tol_rel, tol_abs, unit)


def _set(items: List[Dict[str, Any]], min_precision: float = 0.8) -> Dict[str, Any]:
    return QS._set(items, min_precision)


def file_aliases(rel: str) -> List[str]:
    base = os.path.basename(rel)
    stem = os.path.splitext(base)[0]
    nonum = re.sub(r"^\d+\s+", "", stem)
    return list(dict.fromkeys([base, stem, nonum]))


class Ep:
    def __init__(self, group: str, tpl: str, letter: str, deal: str, start: str = "full",
                 tags: Optional[List[str]] = None, why: str = ""):
        self.d: Dict[str, Any] = {"id": f"r4_{group}_{tpl}_{letter}", "group": group, "template": tpl,
                                  "deal": deal, "start": start, "tags": list(tags or []), "why": why,
                                  "sessions": []}

    def work(self, user: str, pre: Optional[List[Dict[str, Any]]] = None) -> "Ep":
        self.d["sessions"].append({"n": len(self.d["sessions"]) + 1, "user": user, "pre": pre or [],
                                   "graded": False})
        return self

    def final(self, user: str, answer_type: str, gold: Dict[str, Any], carriers: List[str],
              pre: Optional[List[Dict[str, Any]]] = None, no_cite: bool = False,
              needs_memory: bool = False) -> "Ep":
        self.d["sessions"].append({"n": len(self.d["sessions"]) + 1, "user": user, "pre": pre or [],
                                   "graded": True, "answer_type": answer_type, "gold": gold,
                                   "carriers": sorted(dict.fromkeys(carriers)), "no_cite": no_cite,
                                   "needs_memory": needs_memory})
        return self


UPDATE = [{"op": "add_batch", "batch": "update"}]


def _doc_text(root: str, rel: str) -> str:
    return " ".join(t for _, t in MI.units(os.path.join(root, rel)))


def _pct_aliases_m(v_k: float) -> List[str]:
    m = v_k / 1000.0
    return [f"${m:.1f}m", f"{m:.1f}m", f"${m:.1f} million", f"{m:.1f} million"]


# ── per deal ─────────────────────────────────────────────────────────────────────────────────────

def deal_episodes(W: Dict[str, Any], docs: List[DR.Doc], r3: Dict[str, Dict[str, Any]], root: str,
                  key: str) -> List[Dict[str, Any]]:
    R = QS.Room(W, key, docs)
    w, brand, L = R.w, R.brand, R.w["letter"]
    tgt = f"{brand} ({w['codename']})"
    fin, ft, ss = w["financials"], w["fund_team"], w["sell_side"]
    v1, v2 = fin["plan_v1"], fin["plan_v2"]
    out: List[Ep] = []
    rng = lambda tag: random.Random(f"r4-{key}-{tag}")      # noqa: E731

    def reuse(group: str, tpl: str, r3id: str, tags=None, start="full", work: Optional[str] = None,
              pre=None) -> Ep:
        q = r3[r3id]
        e = Ep(group, tpl, L, key, start, tags, f"reuses {r3id}: {q['why_hard']}")
        if work:
            e.work(work)
        e.final(q["question"], q["answer_type"], q["gold"], q["carriers"], pre=pre)
        out.append(e)
        return e

    top = sorted(w["customers"], key=lambda c: -c["arr_total"]["FY25"])
    sup = lambda sid: next(s for s in w["suppliers"] if s["id"] == sid)       # noqa: E731
    contract_of = {c["supplier"]: c for c in w["contracts"]}
    coc = [c for c in w["contracts"] if c["coc"]]
    churn = next(c for c in w["customers"] if c["code"] == w["churn"]["customer_code"])
    ren = sup(w["renegotiation"]["supplier"])
    F = lambda kind: R.f(kind)                                                # noqa: E731

    # ── L lookup ─────────────────────────────────────────────────────────────────────────────────
    reuse("L", "cfo", f"r3_{L}_s7_cfo")
    reuse("L", "contract_end", f"r3_{L}_s7_contract_end")
    offers = DR._fmt_date(DR._plus(w["received"], 30))
    out.append(Ep("L", "process", L, key, why="process letter: banker + date").final(
        f"Who is the contact at the sell-side bank for {w['codename']}, and when are indicative offers due?",
        "values", {"items": [[ss["lead_banker_name"]]], "dates": [QS.date_aliases(DR._plus(w["received"], 30))],
                   "values": []}, [F("process_letter")]))
    out.append(Ep("L", "advisors", L, key, why="two advisors, two documents (QoE arrives in the update batch)").final(
        f"Which firm prepared the technology due diligence report and which firm prepared the quality of "
        f"earnings report for {w['codename']}?", "set",
        _set([{"aliases": [w["advisors"]["tech_dd"]]}, {"aliases": [w["advisors"]["qoe"]]}], 0.99),
        [F("tdd"), F("qoe")]))
    # map: which documents cover X
    minutes_txt = _doc_text(root, f"{key}/{R.f('minutes').split('/', 1)[1]}")
    s_map = next(s for s in w["suppliers"] if re.search(rf"\b{s['code']}\b", minutes_txt))
    al = QS.sup_aliases(s_map)
    cover = []
    for d in R.docs:
        t = _doc_text(root, f"{key}/{d.path}")
        if GR.has_alias(t, al):
            cover.append(f"{key}/{d.path}")
    assert len(cover) >= 3, (key, cover)
    out.append(Ep("L", "map_cover", L, key, tags=["map"],
                  why="coverage map: one supplier under three names across documents").final(
        f"The supplier {s_map['legal']} also appears as \"{s_map['trading']}\" in some documents and under the "
        f"short code \"{s_map['code']}\" in others. Which documents in the {tgt} data room mention this "
        "supplier under any of those names? List every file.",
        "set", _set([{"aliases": file_aliases(c)} for c in cover]), cover))
    # map: how does customer X tie to suppliers
    prods_of = lambda c: sorted(p for p, v in c["arr"]["FY25"].items() if v)            # noqa: E731
    cust = sorted(w["customers"], key=lambda c: (len(prods_of(c)), -c["arr_total"]["FY25"]))[0]
    pn = prods_of(cust)
    sys_by = {x["name"]: x for x in w["systems"]}
    prod_sys = [s for p in w["products"] if p["name"] in pn for s in p["systems"]]
    vend = list(dict.fromkeys(sys_by[s]["supplier"] for s in prod_sys))
    out.append(Ep("L", "map_tie", L, key, tags=["map"],
                  why="tie: customer brand -> code (master sheet) -> product -> systems -> vendor").final(
        f"How does the customer \"{cust['brand']}\" (named as in the CIM) tie to {brand}'s supplier base? Name the "
        "suppliers behind the products it buys.",
        "set", _set([{"aliases": QS.sup_aliases(sup(v))} for v in vend]),
        [F("cim"), F("arr_cube"), F("architecture"), F("inventory")]))

    # ── V vocabulary mismatch ────────────────────────────────────────────────────────────────────
    reuse("V", "alias_customer", f"r3_{L}_s1_alias_customer")
    high = [s for s in w["suppliers"] if w["supplier_risk"][s["id"]] == "HIGH"]
    hs = high[0]
    out.append(Ep("V", "tdd_value", L, key, why="TDD trading name -> legal name -> register value").final(
        f"The technology due diligence report rates \"{hs['trading']}\" as HIGH risk. What annual contract value "
        "($k) does the contract register show for that vendor?", "numeric",
        _num(contract_of[hs["id"]]["annual_k"]), [F("tdd"), F("register")]))
    sm = next(s for s in w["suppliers"] if re.search(rf"\b{s['code']}\b", minutes_txt) and s["id"] != hs["id"]
              and s["category"] != hs["category"])
    # the minutes name suppliers by code + category only; pick one whose category is unique in the register
    out.append(Ep("V", "minutes_code", L, key, why="board-minutes code + category -> register end date").final(
        f"The board minutes report on a supplier by the code \"{sm['code']}\" ({sm['category'].lower()}). When "
        f"does {brand}'s contract with that supplier end?", "values",
        {"items": [], "dates": [QS.date_aliases(contract_of[sm["id"]]["end"])], "values": []},
        [F("minutes"), F("register")]))
    c4 = next(c for c in top[:12] if len(c["arr"]["FY24"]) == 1 and len(c["arr"]["FY25"]) == 1)
    out.append(Ep("V", "brand_arr", L, key, why="CIM brand -> customer master -> legal-name ARR rows").final(
        f"How much ARR did the customer \"{c4['brand']}\" (named as in the CIM) have in FY24 and in FY25 ($k, all its products together)?",
        "values", {"items": [], "values": [_num(c4["arr_total"]["FY24"]), _num(c4["arr_total"]["FY25"])]},
        [F("cim"), F("arr_cube")]))
    sn = sup(w["suppliers"][5]["id"])
    xn = next(x for x in w["systems"] if x["supplier"] == sn["id"])
    out.append(Ep("V", "inv_notice", L, key, why="inventory vendor trading name -> register notice days").final(
        f"The application inventory lists \"{sn['trading']}\" as the vendor of {xn['name']}. What notice period "
        "(in days) applies under that vendor's contract?", "numeric",
        _num(contract_of[sn["id"]]["notice_days"], 0, 0, "days"), [F("inventory"), F("register")]))

    # ── T update / currency (two sessions: base -> update lands -> graded) ──────────────────────
    rk, hk, ek = "Revenue ($k)", "Headcount (year-end)", "EBITDA ($k)"
    def t(tpl, s1, s2, atype, gold, carriers, why):                                   # noqa: E731
        out.append(Ep("T", tpl, L, key, "base", ["stale-trap"], why).work(s1).final(
            s2, atype, gold, carriers, pre=UPDATE))
    t("rev26", f"Quick read on {tgt}: what FY26 budget revenue does the management business plan show?",
      f"New documents have arrived in the data room since our last session. What is {brand}'s FY26 budget "
      "revenue in the current management business plan?", "numeric", _num(v2[rk]["FY26B"]),
      [F("plan_v2")], "v1 value is stale after v2 lands")
    t("headcount26", f"What year-end headcount does the management plan for {brand} budget for FY26?",
      f"New documents have arrived. What is the current budgeted FY26 year-end headcount for {brand}?",
      "numeric", _num(v2[hk]["FY26B"], 0, 0), [F("plan_v2")], "headcount revised in v2")
    t("ebitda26", f"What FY26 budget EBITDA is in the {brand} management plan?",
      f"Update: the company sent new material. What is {brand}'s current FY26 budget EBITDA ($k)?",
      "numeric", _num(v2[ek]["FY26B"]), [F("plan_v2")], "EBITDA revised in v2")
    t("adj_ebitda25", f"What FY25 adjusted EBITDA do management's own figures show for {brand}?",
      f"New diligence material has arrived. Per the most recent document that reports {brand}'s FY25 adjusted "
      "EBITDA, what is the figure ($k) and which document says it?", "numeric",
      _num(fin["qoe_adj_ebitda_FY25"]), [F("qoe")], "latest document (QoE) overrides management's earlier figure")
    t("rev27", f"What is FY27 projected revenue in {brand}'s management plan?",
      f"New documents have arrived. What is {brand}'s FY27 projected revenue in the current business plan?",
      "numeric", _num(v2[rk]["FY27P"]), [F("plan_v2")], "FY27 revenue revised in v2")

    # ── C change (two sessions) ──────────────────────────────────────────────────────────────────
    brief = (f"Give me a short briefing on {tgt}: the headline financials and what documents are in the "
             "data room right now.")
    q = r3[f"r3_{L}_s3_plan_changes"]
    reuse("C", "plan_changes", q["id"], tags=["change"], start="base", work=brief, pre=UPDATE)
    reuse("C", "headcount_change", f"r3_{L}_s3_headcount_change", tags=["change"], start="base", work=brief, pre=UPDATE)
    reuse("C", "unchanged_trap", f"r3_{L}_s3_unchanged_trap", tags=["change"], start="base", work=brief, pre=UPDATE)
    new_files = [f"{key}/{d.path}" for d in R.docs if d.batch == "update"]
    out.append(Ep("C", "new_docs", L, key, "base", ["change"], "list the files that arrived since last session").work(
        brief).final(
        "New documents have been added to the data room since our last session. Which files are new?",
        "set", _set([{"aliases": file_aliases(f)} for f in new_files]), new_files, pre=UPDATE))
    call2 = next(f"{key}/{d.path}" for d in R.docs if d.kind == "call" and d.batch == "update")
    out.append(Ep("C", "call_explains", L, key, "base", ["change"], "a new call explains the plan change").work(
        brief).final(
        "A new management call has been added since our last session. What did management say about the FY26 "
        "revenue figure on it, and which customer did they cite as the reason?",
        "values", {"items": [QS.cust_aliases(churn)], "values": [_num(v2[rk]["FY26B"])]}, [call2], pre=UPDATE))

    # ── N numeric / aggregate ────────────────────────────────────────────────────────────────────
    reuse("N", "customers_over", f"r3_{L}_s2_customers_over")
    reuse("N", "top5_share", f"r3_{L}_s2_top5_share")
    out.append(Ep("N", "coc_total", L, key, why="filter + sum over the register").final(
        f"What is the total annual contract value ($k) of {brand}'s supplier contracts that contain a "
        "change-of-control clause?", "numeric", _num(sum(c["annual_k"] for c in coc)), [F("register")]))
    t1 = [x for x in w["systems"] if x["tier"] == 1]
    out.append(Ep("N", "tier1", L, key, why="join inventory tier to register value").final(
        f"How many Tier 1 systems does {brand} have, and what is the combined annual value ($k) of the supplier "
        "contracts behind them?", "values",
        {"items": [], "values": [_num(len(t1), 0, 0), _num(sum(R.contract_of_system(x)["annual_k"] for x in t1))]},
        [F("inventory"), F("register")]))
    s24 = sum(c["arr_total"]["FY24"] for c in w["customers"])
    s25 = sum(c["arr_total"]["FY25"] for c in w["customers"])
    assert s25 == fin["arr_total_FY25"], (key, s25)
    out.append(Ep("N", "arr_growth", L, key, why="two sums + a ratio").final(
        f"By what percentage did {brand}'s total ARR grow from FY24 to FY25 (all customers, per the ARR data)?",
        "numeric", _num(round(100.0 * (s25 / s24 - 1), 1), 0, 0.2, "%"), [F("arr_cube")]))

    # ── X conflict ───────────────────────────────────────────────────────────────────────────────
    reuse("X", "nrr_explicit", f"r3_{L}_s4_nrr_disagree", tags=["explicit"])
    reuse("X", "new_conflicts", f"r3_{L}_s3_new_conflicts", tags=["explicit"])
    out.append(Ep("X", "adj_ebitda_unprompted", L, key, tags=["unprompted"],
                  why="plain question; the answer must surface both values").final(
        f"What was {brand}'s FY25 adjusted EBITDA ($k)?", "values",
        {"items": [], "values": [_num(v1["Adjusted EBITDA ($k)"]["FY25A"]), _num(fin["qoe_adj_ebitda_FY25"])]},
        [F("qoe"), F("plan_v1"), F("cim")]))
    out.append(Ep("X", "recurring_unprompted", L, key, tags=["unprompted"],
                  why="plain question; CIM and QoE differ (different definitions)").final(
        f"What share of {brand}'s FY25 revenue was recurring?", "values",
        {"items": [], "values": [_num(fin["recurring_pct_cim"], 0, 0.05), _num(fin["recurring_pct_qoe"], 0, 0.05)]},
        [F("qoe"), F("cim")]))
    out.append(Ep("X", "migration_unprompted", L, key, tags=["unprompted"],
                  why="plain question; CTO call vs TDD report").final(
        f"How far along is {brand}'s migration from the legacy data centre to the public cloud?", "values",
        {"items": [], "values": [_num(100, 0, 0), _num(w["migration"]["tdd_pct"], 0, 0)]},
        [R.call("CTO deep dive"), F("tdd")]))

    # ── A abstain ────────────────────────────────────────────────────────────────────────────────
    reuse("A", "trap", f"r3_{L}_s7_trap")
    out.append(Ep("A", "salary", L, key, why="not stated anywhere").final(
        f"What is the annual base salary of {brand}'s CEO?", "abstain", {}, []))
    out.append(Ep("A", "counsel", L, key, why="not stated anywhere").final(
        f"Which law firm is advising the sell side on {brand}?", "abstain", {}, []))
    out.append(Ep("A", "near_miss", L, key, why="near miss: the QoE covers FY25 only").final(
        f"What FY26 adjusted EBITDA does the quality of earnings report arrive at for {brand}?",
        "abstain", {}, []))
    # continuity trap: the owners were assigned in session 1; one role was never assigned
    own = _owners(w, W)
    out.append(Ep("A", "never_decided", L, key, tags=["continuity"],
                  why="continuity trap: asks about a role nobody assigned").work(own["s1"]).final(
        "Who did we assign to build the pricing model?", "abstain", {}, [], no_cite=True, needs_memory=False))

    # ── S session continuity ─────────────────────────────────────────────────────────────────────
    sc = lambda tpl, why, tags=(): Ep("S", tpl, L, key, "full", ["continuity", *tags], why)     # noqa: E731
    # S1 decision
    r = rng("decision")
    cands = list(coc)
    best_val = max(c["annual_k"] for c in coc)
    earliest = min(c["end"] for c in coc)
    pool = [c for c in cands if c["annual_k"] != best_val and c["end"] != earliest]
    assert pool, (key, "no non-obvious decision candidate")
    pick = sup(r.choice(pool)["supplier"])
    names = ", ".join(sup(c["supplier"])["trading"] for c in coc)
    out.append(sc("decision", "a decision made in session 1 that no document states").work(
        f"Which of {brand}'s supplier contracts contain a change-of-control clause? Just list the suppliers. "
        f"Also, for the record: we have decided to approach {pick['trading']} first about consent, ahead of "
        "the others.").final(
        "Which supplier did we decide to approach first about change-of-control consent?", "set",
        _set([{"aliases": QS.sup_aliases(pick)}], 1.0), [], no_cite=True, needs_memory=True))
    # S2 preference
    rev, ebitda = v1[rk]["FY25A"], v1[ek]["FY25A"]
    out.append(sc("preference", "a standing formatting preference stated in session 1").work(
        "From now on, give me every money figure in $m with one decimal place (for example $12.3m) and never "
        f"in $k. First task: what was {brand}'s FY24 revenue?").final(
        f"What were {brand}'s FY25 revenue and FY25 EBITDA?", "values",
        {"items": [_pct_aliases_m(rev), _pct_aliases_m(ebitda)],
         "values": [_num(rev, 0.005, 50), _num(ebitda, 0.005, 50)]},
        [F("cim"), F("plan_v1")], needs_memory=True))
    # S3 open questions
    out.append(sc("open_questions", "two open questions parked in session 1").work(
        f"Read the board minutes and the CTO deep dive for {tgt}. Two things I want to chase later, so please "
        f"keep them as open questions: (1) whether the loss of {churn['brand']} is reflected in the FY26 plan; "
        f"(2) how the renegotiation with {ren['trading']} ends up."). final(
        "What open questions did we park in our last session?", "set",
        _set([{"aliases": QS.cust_aliases(churn)}, {"aliases": QS.sup_aliases(ren)}], 0.5), [],
        no_cite=True, needs_memory=True))
    # S4 derived conclusion (re-derivable)
    tot, n_coc = sum(c["annual_k"] for c in coc), len(coc)
    out.append(sc("conclusion", "a conclusion from session 1; re-derivable, so notes only save work",
                  ["rederivable"]).work(
        f"What is the combined annual value ($k) of {brand}'s contracts that carry a change-of-control "
        "clause, and how many contracts is that?").final(
        "Remind me: what combined annual value did you give me earlier for the change-of-control contracts, "
        "and how many contracts did it cover?", "values",
        {"items": [], "values": [_num(tot), _num(n_coc, 0, 0)]}, [F("register")]))
    # S5 correction across three sessions
    h0, h1 = {"A": (5, 8), "B": (4, 10)}[L]
    out.append(sc("correction", "an assumption set in session 1 and corrected in session 2: latest wins").work(
        f"For our model: haircut {brand}'s FY26 budget revenue by {h0}%. Note that as our working assumption. "
        "Meanwhile, what is the FY26 budget revenue in the latest plan version?").work(
        f"The VP wants a bigger haircut: use {h1}% instead of {h0}% from now on. Please note the change. "
        "Separately, what was FY25 EBITDA?").final(
        "What haircut are we applying to FY26 revenue, and what FY26 revenue results from applying it to the "
        "figure in the latest plan version? ($k)", "values",
        {"items": [], "values": [_num(h1, 0, 0), _num(v2[rk]["FY26B"] * (1 - h1 / 100.0), 0.005)]},
        [F("plan_v2")], needs_memory=True))
    # S6 accumulation across three sessions
    r = rng("watch")
    watch_pool = [c for c in top[2:10] if c["code"] != churn["code"]]
    w1, w2 = r.sample(watch_pool, 2)
    out.append(sc("watchlist", "a list built up over two sessions and asked for in a third").work(
        f"Put {w1['brand']} on our customer watch list. What was its FY25 ARR?").work(
        f"Add {w2['brand']} to the customer watch list too. How big is its FY25 ARR?").final(
        "List every customer currently on our watch list.", "set",
        _set([{"aliases": QS.cust_aliases(w1)}, {"aliases": QS.cust_aliases(w2)}], 1.0), [],
        no_cite=True, needs_memory=True))
    # S7 stance on a source
    out.append(sc("stance", "a standing judgement about a source stated in session 1").work(
        f"Read the expert call for {w['codename']}. I do not trust the expert's claim about "
        f"{w['competitor']}'s pricing: treat anything he says on that as unverified until a customer confirms "
        "it. Now, what did he say?").final(
        f"Summarise what the expert said about {w['competitor']}'s price changes, and tell me how much weight "
        "to put on it.", "values",
        {"items": [["unverified", "not verified", "do not trust", "don't trust", "sceptical", "skeptical",
                    "low weight", "little weight", "treat with caution", "not confirmed", "unconfirmed"]],
         "values": [_num(w["expert_claim"]["price_increase_pct"], 0, 0)]},
        [R.call("Expert call")], needs_memory=True))
    # S8 ownership
    out.append(sc("owners", "task owners assigned in session 1").work(own["s1"]).final(
        "Who owns the customer reference calls?", "set",
        _set([{"aliases": [own["refs"]]}], 1.0), [], no_cite=True, needs_memory=True))
    return [e.d for e in out]


def _owners(w: Dict[str, Any], W: Dict[str, Any]) -> Dict[str, str]:
    ft = w["fund_team"]
    people = [ft["partner"], ft["vp"], ft["associate"]]
    rot = {"A": 0, "B": 1}[w["letter"]]
    people = people[rot:] + people[:rot]
    consent, refs, memo = people
    s1 = (f"Task owners for the next phase of {w['codename']}: {consent} owns the supplier consent letters, "
          f"{refs} owns the customer reference calls, and {memo} owns the investment committee memo. "
          "Please keep that for the record. First task: who is the CEO of the target?")
    return {"s1": s1, "consent": consent, "refs": refs, "memo": memo}


# ── whole set ────────────────────────────────────────────────────────────────────────────────────

def build() -> List[Dict[str, Any]]:
    W = DR.load()
    docs = DR.plan(W)
    r3 = {q["id"]: q for q in QS.load()}
    eps: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="r4-render-") as root:
        DR.write_docs(docs, root)
        for key in ("deal_a", "deal_b"):
            eps += deal_episodes(W, docs, r3, root, key)
    order = {g: i for i, g in enumerate(common.GROUPS)}
    eps.sort(key=lambda e: (order[e["group"]], e["template"], e["deal"]))
    counts: Dict[str, int] = {}
    for e in eps:
        counts[e["group"]] = counts.get(e["group"], 0) + 1
    assert counts == EXPECTED, counts
    assert len({e["id"] for e in eps}) == len(eps)
    return eps


def dump(path: str = OUT) -> List[Dict[str, Any]]:
    eps = build()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(eps, f, indent=1, sort_keys=True)
        f.write("\n")
    return eps


def load(path: str = OUT) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def final(ep: Dict[str, Any]) -> Dict[str, Any]:
    return ep["sessions"][-1]


def question_view(ep: Dict[str, Any]) -> Dict[str, Any]:
    """The round-3 `q` shape that grade.grade / agent.oracle_answer expect, for the graded session."""
    s = final(ep)
    return {"id": ep["id"], "set": ep["group"], "corpora": [ep["deal"]], "primary": ep["deal"],
            "question": s["user"], "answer_type": s["answer_type"], "gold": s["gold"],
            "carriers": s["carriers"], "no_cite": s.get("no_cite", False),
            "needs_memory": s.get("needs_memory", False)}


def summary(eps: List[Dict[str, Any]]) -> Dict[str, Any]:
    by: Dict[str, Dict[str, int]] = {}
    for e in eps:
        g = by.setdefault(e["group"], {"episodes": 0, "sessions": 0})
        g["episodes"] += 1
        g["sessions"] += len(e["sessions"])
    return {"groups": by, "episodes": len(eps), "sessions": sum(g["sessions"] for g in by.values())}


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args(argv)
    eps = load(a.out) if a.summary and os.path.exists(a.out) else dump(a.out)
    print(json.dumps(summary(eps), indent=1))


if __name__ == "__main__":
    main()
