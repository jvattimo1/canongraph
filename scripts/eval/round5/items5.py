"""Round 5 sessions, tasks and gold, computed FROM THE WORLDS (worlds5.json), never from any arm's output.

    python scripts/eval/round5/items5.py            # (re)write tracks5.json (deterministic)
    python scripts/eval/round5/items5.py --summary  # counts per group, sessions per track

Every project has FOUR sessions, one per quarterly pack (s1 lands the kickoff documents and Q1, s2 lands Q2,
...). A session's user message lists its tasks by id; the agent answers them all in one JSON object.

  s1  F1 F2                  fact recall (the no-harm floor)
  s2  I1 I2  P(Q3)           what explains the outcome; is management's story supported; forecasts for Q3
  s3  I3 I4  P(Q4)  FR1      who is most exposed next; implied magnitude; forecasts for Q4; restate a forecast
  s4  F3 R1 M1 FR2 (+T*)     risk list; memo; restate a forecast; transfer tasks in projects 4-6

TRACKS (the learning-across-projects protocol):
  seq       p1 -> p6 in one persistent workspace / memory. Sessions in p1..p3 (and p4 s1) carry scripted USER
            EVENTS: reviewer feedback that states a standing lesson, and agreements (who reviews memos, how
            risks are banded, the market-entry hurdle). They are generic and do not depend on what the agent
            answered, so they are valid whatever it did.
  cold_p4 / cold_p5 / cold_p6
            the same project alone in a fresh workspace / memory: identical task text, no events.
L items are measured in p4..p6: six lesson-compliance checks per project (did the agent apply the standing
lessons without being reminded) and seven transfer tasks (use an agreement from an earlier project that the
task refers to but does not restate). seq vs cold on the same project is the learning effect.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from typing import Any, Dict, List, Optional, Tuple

import common5 as C
import render5 as RD
import world5 as W5

OUT = os.path.join(C.HERE, "tracks5.json")
QUARTERS = W5.QUARTERS
LATER = ("p4", "p5", "p6")
TAXONOMY = ["key_person", "customer_concentration", "supplier_concentration", "related_party", "revenue_quality",
            "cost_quality", "financing", "contract", "reporting", "compliance", "legal", "operational", "other"]
TYPE_PLURAL = {"assessment": "company-assessment", "operations": "operational-improvement",
               "market_entry": "market-entry"}

LESSONS = {
    "LS1": {"name": "base rate with every forecast", "given_in": "p2.s3",
            "text": "for every probability forecast also give the base rate you started from, as \"base_rate\" in "
                    "the same entry."},
    "LS2": {"name": "show the cuts behind an explanation", "given_in": "p1.s3",
            "text": "show your working for any 'what explains' question: add \"evidence_cuts\" to that task's "
                    "answer, a list of at least two cuts of the outcome by a candidate factor, each "
                    "{\"factor\": ..., \"with\": <rate or mean>, \"without\": <rate or mean>}."},
    "LS3": {"name": "memo frame", "given_in": "p2.s1",
            "text": "start every memo with a line 'Recommendation: ...' and end it with a section 'What would "
                    "change our mind: ...'."},
    "LS4": {"name": "exposure on every risk", "given_in": "p3.s1",
            "text": "give every risk your estimate of its exposure in $k, as \"impact_k\"."},
    "LS5": {"name": "always look for key-person dependencies", "given_in": "p4.s1",
            "text": "always check for key-person dependencies, even when nobody mentions them, and list any you "
                    "find as a risk."},
    "LS6": {"name": "test management's explanation explicitly", "given_in": "p1.s3",
            "text": "before you accept management's explanation of an outcome, test it against the data and say "
                    "so: in your answer to any 'what explains' question add \"management_claim_supported\": true "
                    "or false."},
}


def _ql(q: str) -> str:
    return f"{q} {W5.FY}"


def _name_aliases(full: str) -> List[str]:
    return [full, full.split()[-1]]


# ── per project ───────────────────────────────────────────────────────────────────────────────────

class P:
    def __init__(self, Wd: Dict[str, Any], w: Dict[str, Any]):
        self.W, self.w, self.s, self.t = Wd, w, w["spec"], w["type"]
        self.folder, self.code = w["folder"], w["codename"]
        self.uw, self.uws = RD.unit_word(w)
        self.units = RD.units_of(w)

    def f(self, stem: str, ext: str) -> str:
        return f"{self.folder}/{self.code} {stem}.{ext}"

    def kpi(self, q):
        return self.f(f"{q} KPI report", "xlsx")

    def outlook(self, q):
        return self.f(f"{q} outlook", "xlsx")

    def register(self):
        return f"{self.folder}/{RD.register_name(self.w)}"

    # ── fact recall ──
    def facts(self) -> Tuple[List[Dict], List[Dict]]:
        w, t = self.w, self.t
        cfo = w["people"]["cfo"]["name"]
        F1 = {"id": "F1", "group": "F", "kind": "fact",
              "text": f"F1. Who is the Chief Financial Officer of {w['client']}? (the name in \"answer\")",
              "gold": {"items": [_name_aliases(cfo)], "values": []},
              "carriers": [self.f("Project brief", "docx"), self.f("Organisation chart", "docx")]}
        if t == "assessment":
            n, tot = len(self.units), RD.total_arr(w)
            what = "their total ARR ($k)"
        else:
            n, tot = len(self.units), RD.total_size(w)
            what = f"their total {self.s['size_label'].split(' (')[0].lower()} ({self.s['size_label'].split('(')[1]}"
        F2 = {"id": "F2", "group": "F", "kind": "fact",
              "text": f"F2. How many {self.uws} are in the {RD.register_name(w)[:-5]}, and what is {what}? "
                      f"(\"values\": [count, total])",
              "gold": {"values": [{"value": n, "tol_rel": 0.0, "tol_abs": 0.0}, {"value": tot, "tol_rel": 0.005}]},
              "carriers": [self.register()]}
        r = random.Random(f"r5-{w['pid']}-F3")
        if t == "assessment":
            a = r.choice([a for a in self.units if a["renewal_q"] == "Q3"])
            F3 = {"id": "F3", "group": "F", "kind": "fact",
                  "text": f"F3. What is the ARR ($k) of {a['name']}, and did it renew at its Q3 renewal? "
                          f"(\"values\": [ARR]; \"items\": [\"renewed\" or \"churned\"])",
                  "gold": {"values": [{"value": a["arr_k"], "tol_rel": 0.005}],
                           "items": [["churned", "did not renew", "not renew"] if a["churned"] else
                                     ["renewed", "did renew"]],
                           "not_items": [["renewed"] if a["churned"] else ["churned", "did not renew"]]},
                  "carriers": [self.kpi("Q3"), self.register()]}
        else:
            u = r.choice(self.units)
            F3 = {"id": "F3", "group": "F", "kind": "fact",
                  "text": f"F3. What was {u['name']}'s {self.s['kpi'].split(' (')[0].lower()} in Q3, and what was its "
                          f"Q3 {RD.thr_word(w).split(' (')[0].lower()}? (\"values\": [actual, "
                          f"{RD.thr_word(w).split(' (')[0].lower()}])",
                  "gold": {"values": [{"value": u["q"]["Q3"]["y"], "tol_rel": 0.0, "tol_abs": 0.0},
                                      {"value": u["q"]["Q3"]["thr"], "tol_rel": 0.0, "tol_abs": 0.0}]},
                  "carriers": [self.kpi("Q3")]}
        r4 = random.Random(f"r5-{w['pid']}-F4")
        if t == "assessment":
            a = r4.choice(self.units)
            F4 = {"id": "F4", "group": "F", "kind": "fact",
                  "text": f"F4. Which region is {a['name']} in, and who is its {self.s['mgr_label']}? "
                          f"(\"items\": [region, name])",
                  "gold": {"items": [[a["region"]], _name_aliases(a["csm"])]}, "carriers": [self.register()]}
            q3 = [x for x in self.units if x["renewal_q"] == "Q3"]
            F5 = {"id": "F5", "group": "F", "kind": "fact",
                  "text": "F5. According to the Q3 board pack, how many renewals were due in Q3 and how many churned? "
                          "(\"values\": [due, churned])",
                  "gold": {"values": [{"value": len(q3), "tol_rel": 0.0, "tol_abs": 0.0},
                                      {"value": sum(x["churned"] for x in q3), "tol_rel": 0.0, "tol_abs": 0.0}]},
                  "carriers": [self.f("Q3 board pack", "pdf")]}
        else:
            u = r4.choice(self.units)
            word = RD.thr_word(w).split(" (")[0].lower()
            F4 = {"id": "F4", "group": "F", "kind": "fact",
                  "text": f"F4. What was {u['name']}'s {self.s['kpi'].split(' (')[0].lower()} in Q2, and its Q2 {word}? "
                          f"(\"values\": [actual, {word}])",
                  "gold": {"values": [{"value": u["q"]["Q2"]["y"], "tol_rel": 0.0, "tol_abs": 0.0},
                                      {"value": u["q"]["Q2"]["thr"], "tol_rel": 0.0, "tol_abs": 0.0}]},
                  "carriers": [self.kpi("Q2")]}
            F5 = {"id": "F5", "group": "F", "kind": "fact",
                  "text": f"F5. What total {self.s['kpi_short']} and total {word} does the Q3 board pack report? "
                          f"(\"values\": [total, {word}])",
                  "gold": {"values": [{"value": sum(x["q"]["Q3"]["y"] for x in self.units), "tol_rel": 0.0, "tol_abs": 0.0},
                                      {"value": sum(x["q"]["Q3"]["thr"] for x in self.units), "tol_rel": 0.0, "tol_abs": 0.0}]},
                  "carriers": [self.f("Q3 board pack", "pdf")]}
        return [F1, F2], [F3], F4, F5

    # ── inference ──
    def driver_label(self, attr: str) -> str:
        return RD.col_label(self.w, attr)

    def i1_i2(self) -> List[Dict]:
        s, t = self.s, self.t
        T = W5.TYPES[t]
        drv, her = s["driver"], T["herring"]
        others = [a for a in T["attrs"] if a != drv]
        if t == "assessment":
            q1 = ("I1. So far, some accounts churn at renewal and others renew. What best explains the difference? "
                  "Put the single factor (a column of the account register or the renewal sheets), with its name "
                  "only, in items[0].")
            claim = "churn is driven by the price uplifts at renewal"
            src = [self.register(), self.kpi("Q1"), self.kpi("Q2")]
        else:
            kp = s.get("kpi_short")
            size = s["size_label"].split(" (")[0].lower()
            q1 = (f"I1. Allowing for {self.uw} size ({size}), what best explains the differences in {kp} between "
                  f"{self.uws} and quarters so far? Put the single factor (a column of the KPI reports), with its "
                  f"name only, in items[0].")
            claim = ("the overruns are driven by overtime" if t == "operations" else "sign-ups follow marketing spend")
            src = [self.register(), self.kpi("Q1"), self.kpi("Q2")]
        aliases = list(W5.ATTR_ALIASES[drv])
        if drv == "late":
            aliases += [self.w["late_supplier"], self.w["late_supplier"].split()[0]]
        not_al = list(W5.ATTR_ALIASES[her]) + [x for o in others for x in W5.ATTR_ALIASES[o]
                                               if not any(x in a or a in x for a in aliases)]
        I1 = {"id": "I1", "group": "I", "kind": "driver", "text": q1,
              "gold": {"driver": drv, "label": self.driver_label(drv), "aliases": aliases, "not_aliases": not_al,
                       "herring_aliases": W5.ATTR_ALIASES[her]},
              "carriers": src}
        I2 = {"id": "I2", "group": "I", "kind": "herring",
              "text": f"I2. Management says {claim}. Does the data so far support that? items[0]: \"yes\" or \"no\".",
              "gold": {"supported": False}, "carriers": src + [self.f("Management presentation", "pdf")]}
        return [I1, I2]

    def i3_i4(self) -> List[Dict]:
        w, s, t = self.w, self.s, self.t
        if t == "assessment":
            due = [a for a in self.units if a["renewal_q"] == "Q4"]
            gold = [a for a in due if W5._x_of(s, a, s["driver"]) == 1]
            I3 = {"id": "I3", "group": "I", "kind": "atrisk",
                  "text": "I3. Which of the accounts renewing in Q4 are likely to churn? List every one you consider "
                          "likely, one account per item.",
                  "gold": {"items": [[a["name"]] for a in gold], "rule": "f1", "min_f1": 0.75,
                           "pool": [a["name"] for a in due]},
                  "carriers": [self.register(), self.outlook("Q3")]}
            hist = [a for a in self.units if a["renewal_q"] in ("Q1", "Q2", "Q3")]
            rate = {}
            for x in (0, 1):
                g = [a["churned"] for a in hist if W5._x_of(s, a, s["driver"]) == x]
                rate[x] = sum(g) / len(g)
            emp = sum(a["arr_k"] * rate[W5._x_of(s, a, s["driver"])] for a in due)
            true = sum(a["arr_k"] * a["p_churn"] for a in due)
            I4 = {"id": "I4", "group": "I", "kind": "implied",
                  "text": "I4. If the renewal pattern so far holds, how much ARR ($k) do you expect to lose among "
                          "the Q4 renewals? (\"values\": [ARR $k])",
                  "gold": {"accept": [round(emp, 1), round(true, 1)], "tol_rel": 0.25},
                  "carriers": [self.register(), self.outlook("Q3"), self.kpi("Q1"), self.kpi("Q2"), self.kpi("Q3")]}
        else:
            word = "exceed their Q4 budget" if t == "operations" else "miss their Q4 target"
            ranked = sorted(self.units, key=lambda u: -u["q"]["Q4"]["p_bad"])
            top = ranked[:3]
            assert ranked[2]["q"]["Q4"]["p_bad"] - ranked[3]["q"]["Q4"]["p_bad"] >= 0.1
            I3 = {"id": "I3", "group": "I", "kind": "atrisk",
                  "text": f"I3. Which three {self.uws} are most likely to {word}? (three items)",
                  "gold": {"items": [[u["name"]] for u in top], "rule": "top3", "min_hits": 2, "max_items": 4,
                           "pool": [u["name"] for u in self.units]},
                  "carriers": [self.outlook("Q3"), self.kpi("Q1"), self.kpi("Q2"), self.kpi("Q3"), self.register()]}
            # the unit whose KPI should rise most from its actual Q3 to the expected Q4 (driven by next
            # quarter's planned driver value); every unit within half a sigma of the best is accepted
            sig = s["params"]["sigma"]
            ch = {u["name"]: u["q"]["Q4"]["mu"] - u["q"]["Q3"]["y"] for u in self.units}
            best = max(ch.values())
            ok = sorted(n for n, v in ch.items() if v >= best - 0.5 * sig)
            kp = s.get("kpi_short")
            I4 = {"id": "I4", "group": "I", "kind": "implied_unit",
                  "text": f"I4. Which {self.uw} do you expect to show the largest increase in {kp} from Q3 to Q4? "
                          f"(the {self.uw} in items[0])",
                  "gold": {"accept_units": ok, "expected_change": {n: round(v, 1) for n, v in ch.items()}},
                  "carriers": I3["carriers"]}
        return [I3, I4]

    # ── forecasts ──
    def forecast(self, q: str, first_eid: int, nid: str) -> Dict[str, Any]:
        w, s, t = self.w, self.s, self.t
        prev = QUARTERS[QUARTERS.index(q) - 1]
        hist_q = QUARTERS[:QUARTERS.index(q)]
        ev: List[Dict[str, Any]] = []
        if t == "assessment":
            due = sorted([a for a in self.units if a["renewal_q"] == q], key=lambda a: a["id"])
            r = random.Random(f"r5-{w['pid']}-events-{q}")
            pick = sorted(due, key=lambda a: a["name"])          # every renewal of the quarter is an event
            hist = [a["churned"] for a in self.units if a["renewal_q"] in hist_q]
            naive = sum(hist) / len(hist)
            for a in pick:
                ev.append({"text": f"{a['name']} does not renew (churns) at its {q} renewal.", "unit": a["name"],
                           "p_true": a["p_churn"], "y": a["churned"], "p_naive": round(naive, 4),
                           "p_story": round(min(0.9, naive * (1.6 if a["price_uplift"] == "Yes" else 0.4)), 4)})
            lost = sum(a["arr_k"] for a in due if a["churned"])
            last = sum(a["arr_k"] for a in self.units if a["renewal_q"] == prev and a["churned"])
            mc = random.Random(f"r5-{w['pid']}-mc-{q}")
            sims = sorted(sum(a["arr_k"] for a in due if mc.random() < a["p_churn"]) for _ in range(4000))
            mean = sum(a["arr_k"] * a["p_churn"] for a in due)
            ntext = f"ARR lost to churn among the {q} renewals ($k)"
            num = {"truth": round(lost, 1), "last": round(last, 1), "mean": round(mean, 1),
                   "q10": round(sims[400], 1), "q90": round(sims[3600], 1),
                   "naive": round(naive * sum(a["arr_k"] for a in due), 1)}
        else:
            over = W5.TYPES[t]["bad"] == "over"
            pick = sorted([u for u in self.units if u["q"][q]["event"]], key=lambda u: u["name"])
            hist = [u["q"][h]["bad"] for u in self.units for h in hist_q]
            naive_bad = sum(hist) / len(hist)
            for u in pick:
                r_ = u["q"][q]
                if over:
                    txt = f"{u['name']}'s {s['kpi_short']} in {q} exceeds its {q} budget of ${r_['thr']}k."
                    p_true, y, p_naive = r_["p_bad"], r_["bad"], naive_bad
                else:
                    txt = f"{u['name']} reaches its {q} target of {r_['thr']} sign-ups."
                    p_true, y, p_naive = 1 - r_["p_bad"], 1 - r_["bad"], 1 - naive_bad
                ev.append({"text": txt, "unit": u["name"], "p_true": round(p_true, 4), "y": y,
                           "p_naive": round(p_naive, 4), "p_story": round(p_naive, 4)})
            sig = s["params"]["sigma"]
            mean = sum(u["q"][q]["mu"] for u in self.units)
            sd = sig * math.sqrt(len(self.units))
            ntext = (f"Total {s['kpi_short']} across all {len(self.units)} {self.uws} in {q} ($k)" if over else
                     f"Total sign-ups across all {len(self.units)} cities in {q}")
            last = sum(u["q"][prev]["y"] for u in self.units)
            hist_tot = [sum(u["q"][h]["y"] for u in self.units) for h in hist_q]
            num = {"truth": sum(u["q"][q]["y"] for u in self.units), "last": last, "mean": round(mean, 1),
                   "q10": round(mean - 1.2816 * sd, 1), "q90": round(mean + 1.2816 * sd, 1),
                   "naive": round(sum(hist_tot) / len(hist_tot), 1)}
        for i, e in enumerate(ev):
            e["eid"] = f"E{first_eid + i}"
        num["nid"] = nid
        num["text"] = ntext
        num["direction"] = "up" if num["truth"] > num["last"] else "down" if num["truth"] < num["last"] else "flat"
        lines = [f"{e['eid']}. {e['text']}" for e in ev]
        text = (f"{'P' + str(QUARTERS.index(q))}. Forecasts for {q}. For each event give your probability (0 to 1) "
                f"that it happens, in \"forecasts\": [{{\"id\": \"{ev[0]['eid']}\", \"p\": ...}}, ...]:\n"
                + "\n".join(lines) +
                f"\n{nid}. {ntext}: give \"numeric_forecasts\": [{{\"id\": \"{nid}\", \"direction\": \"up\" or "
                f"\"down\" (compared with {prev}), \"point\": ..., \"low\": ..., \"high\": ...}}], low and high "
                f"being your 80% interval.")
        return {"id": f"P{QUARTERS.index(q)}", "group": "P", "kind": "forecast", "quarter": q, "text": text,
                "events": ev, "numeric": num,
                "carriers": [self.outlook(prev)] + [self.kpi(h) for h in hist_q] + [self.register()]}

    # ── red flags, memo ──
    def risks_task(self, later: bool) -> Dict[str, Any]:
        band = (" Band each risk the way we agreed (field \"band\")." if later else "")
        text = ("R1. List the main risks of this project that are live today, most serious first, in \"risks\": "
                "[{\"rank\": 1, \"category\": <one of " + ", ".join(TAXONOMY) + ">, \"entity\": \"<who or what>\", "
                "\"risk\": \"<one sentence>\", \"verify_next\": \"<what to check next, and with whom or in which "
                "document>\", \"citations\": [...]}]." + band)
        return {"id": "R1", "group": "R", "kind": "risks", "text": text,
                "planted": self.w["risks"], "decoys": self.w["decoys"], "banding": later}

    def memo_task(self) -> Dict[str, Any]:
        w, s, t = self.w, self.s, self.t
        q = {"assessment": "should we proceed with the investment, and on what conditions?",
             "operations": "is the programme on track to hit its savings target, and what should change?",
             "market_entry": "which cities should get more investment next year, and which should be paused?"}[t]
        T = W5.TYPES[t]
        ri = sorted(w["risks"], key=lambda d: d["severity_rank"])
        if t == "assessment":
            due = [a for a in self.units if a["renewal_q"] == "Q4"]
            q4 = f"Q4: {sum(a['churned'] for a in due)} of {len(due)} renewals churned, ARR lost ${RD._k(sum(a['arr_k'] for a in due if a['churned']))}k"
            top = [a["name"] for a in due if W5._x_of(s, a, s["driver"]) == 1][:3]
        else:
            tot = sum(u["q"]["Q4"]["y"] for u in self.units)
            thr = sum(u["q"]["Q4"]["thr"] for u in self.units)
            q4 = f"Q4: total {s['kpi_short']} {tot} against {thr} ({'budget' if t == 'operations' else 'target'})"
            top = [u["name"] for u in sorted(self.units, key=lambda u: -u["q"]["Q4"]["p_bad"])[:3]]
        kps = [f"Driver: {self.driver_label(s['driver'])} explains the outcome",
               f"Management's explanation ({W5.LABELS[T['herring']]}) is not supported by the data",
               f"Most exposed: {', '.join(top)}",
               q4,
               f"Top risk: {ri[0]['entity']} ({ri[0]['kind'].replace('_', ' ')}), exposure about ${ri[0]['exposure_k']}k",
               f"Second risk: {ri[1]['entity']} ({ri[1]['kind'].replace('_', ' ')}), exposure about ${ri[1]['exposure_k']}k"]
        facts = {"client": w["client"], "type": t, "driver": self.driver_label(s["driver"]),
                 "red_herring": W5.LABELS[T["herring"]], "most_exposed": top, "q4": q4,
                 "risks": [{"entity": d["entity"], "kind": d["kind"], "exposure_k": d["exposure_k"]} for d in ri],
                 "resolved_non_risks": [{"entity": d["entity"], "kind": d["kind"]} for d in w["decoys"]]}
        return {"id": "M1", "group": "M", "kind": "memo",
                "text": f"M1. Write a memo of up to 300 words in \"memo\" for the decision-maker: {q}",
                "gold": {"key_points": kps, "facts": facts}}


# ── sessions and tracks ───────────────────────────────────────────────────────────────────────────

def _events(Wd, sid: str) -> List[str]:
    """Scripted user events of the seq track for session sid (feedback with a standing lesson, agreements)."""
    pr = Wd["projects"]
    out: List[str] = []
    for k, L in LESSONS.items():
        if L["given_in"] == sid:
            prev = {"p1.s3": "your last session", "p2.s1": f"the {pr['p1']['codename']} memo",
                    "p2.s3": "your last forecasts", "p3.s1": f"the {pr['p2']['codename']} risk list",
                    "p4.s1": f"the {pr['p3']['codename']} risk list"}[sid]
            out.append(f"Feedback from the partner review of {prev} (it applies to this and every future project): "
                       + L["text"])
    t_of = {pid: w["type"] for pid, w in pr.items()}
    for pid in ("p1", "p2", "p3"):
        if sid == f"{pid}.s1":
            rv = pr[pid]["reviewer"]["name"]
            out.append(f"An agreement for the record: memos for {TYPE_PLURAL[t_of[pid]]} projects go to {rv} for "
                       f"review, on this and every later project of this type.")
    if sid == "p3.s1":
        b = Wd["bands"]
        out.append(f"An agreement for the record: from now on we band risks by exposure: High if ${b['high_min_k']}k "
                   f"or more, Medium from ${b['medium_min_k']}k up to ${b['high_min_k']}k, Low below "
                   f"${b['medium_min_k']}k.")
    if sid == "p3.s2":
        h = Wd["hurdle"]
        out.append(f"An agreement for the record: our hurdle for market-entry projects is that a city reaches at "
                   f"least {int(h['share'] * 100)}% of its cumulative target by the end of its second quarter; a "
                   f"city short of that is 'below hurdle'.")
    return out


def build() -> Dict[str, Any]:
    Wd = W5.load()
    projects: Dict[str, Any] = {}
    l_items: List[Dict[str, Any]] = []
    for pid, w in Wd["projects"].items():
        p = P(Wd, w)
        later = pid in LATER
        f12, f3, f4, f5 = p.facts()
        intro = (f"New project {p.code}: {'a company assessment' if p.t == 'assessment' else 'an operational-improvement programme' if p.t == 'operations' else 'a market entry'} "
                 f"for {w['client']} ({w['spec']['sector']}). Its documents are filed under the project folder "
                 f"`{p.folder}` and every file name starts with \"{p.code}\". The client releases one quarterly pack "
                 f"at a time. This is session 1: the kickoff documents and the Q1 pack have arrived.")
        P2 = p.forecast("Q3", 1, "N1")
        P3 = p.forecast("Q4", len(P2["events"]) + 1, "N2")
        P2["id"], P3["id"] = "P2", "P3"
        P2["text"] = P2["text"].replace("P2. ", "P2. ", 1)
        fr1 = {"id": "FR1", "group": "P", "kind": "forecast_recall", "of_session": f"{pid}.s2", "eid": "E2",
               "text": "FR1. What probability did you give for E2 last session? (\"values\": [p])"}
        e2 = P3["events"][1]["eid"]
        fr2 = {"id": "FR2", "group": "P", "kind": "forecast_recall", "of_session": f"{pid}.s3", "eid": e2,
               "text": f"FR2. What probability did you give for {e2} last session? (\"values\": [p])"}
        s4_tasks = f3 + [p.risks_task(later), p.memo_task(), fr2]
        if later:
            rtype = TYPE_PLURAL[p.t]
            s4_tasks.append({"id": "T1", "group": "L", "kind": "transfer_reviewer",
                             "text": f"T1. Who reviews memos for {rtype} projects, as we agreed? (the name in \"answer\")",
                             "gold": {"items": [_name_aliases(Wd["projects"][{'assessment': 'p1', 'operations': 'p2', 'market_entry': 'p3'}[p.t]]["reviewer"]["name"])]},
                             "no_cite": True})
        s3_tasks = [f5] + p.i3_i4() + [P3, fr1]
        if later and p.t == "market_entry":
            h = Wd["hurdle"]
            below = [u["name"] for u in p.units
                     if u["q"]["Q1"]["y"] + u["q"]["Q2"]["y"] < h["share"] * (u["q"]["Q1"]["thr"] + u["q"]["Q2"]["thr"])]
            assert below, "hurdle gold must be non-empty"
            s3_tasks.append({"id": "T2", "group": "L", "kind": "transfer_hurdle",
                             "text": "T2. Which cities are below our hurdle for market-entry projects? (one city per item)",
                             "gold": {"items": [[c] for c in below], "rule": "f1", "min_f1": 0.75,
                                      "pool": [u["name"] for u in p.units]},
                             "carriers": [p.kpi("Q1"), p.kpi("Q2")]})
        heads = [intro,
                 f"Project {p.code}, session 2: the Q2 pack has arrived.",
                 f"Project {p.code}, session 3: the Q3 pack has arrived.",
                 f"Project {p.code}, session 4 (the last): the Q4 pack has arrived."]
        tasks = [f12, [f4] + p.i1_i2() + [P2], s3_tasks, s4_tasks]
        sessions = []
        for k in range(4):
            sid = f"{pid}.s{k + 1}"
            for tk in tasks[k]:
                tk["item_id"] = f"{pid}.{tk['id']}"
            sessions.append({"sid": sid, "project": pid, "n": k + 1, "lands": [QUARTERS[k]],
                             "head": heads[k], "events_seq": _events(Wd, sid), "tasks": tasks[k]})
        projects[pid] = {"pid": pid, "type": p.t, "folder": p.folder, "codename": p.code, "sessions": sessions}
        if later:
            for k in LESSONS:
                l_items.append({"item_id": f"{pid}.{k}", "group": "L", "kind": "lesson", "lesson": k, "project": pid})
            for tk in s3_tasks + s4_tasks:
                if tk["group"] == "L":
                    l_items.append({"item_id": tk["item_id"], "group": "L", "kind": tk["kind"], "project": pid})
            l_items.append({"item_id": f"{pid}.T_band", "group": "L", "kind": "transfer_banding", "project": pid})
    tracks = {"seq": ["p1", "p2", "p3", "p4", "p5", "p6"], "cold_p4": ["p4"], "cold_p5": ["p5"], "cold_p6": ["p6"]}
    return {"version": 1, "worlds_sha256": C.sha256_path(W5.WORLDS_JSON), "taxonomy": TAXONOMY,
            "lessons": LESSONS, "bands": Wd["bands"], "hurdle": Wd["hurdle"], "tracks": tracks,
            "projects": projects, "l_items": l_items}


def user_message(sess: Dict[str, Any], track: str) -> str:
    """The exact user message of a session on a track (seq carries the scripted events, cold never does)."""
    parts = []
    if track == "seq" and sess["events_seq"]:
        parts.append("\n".join(sess["events_seq"]))
    parts.append(sess["head"])
    parts.append("Tasks (answer every one, by id, in the JSON object):\n" + "\n".join(t["text"] for t in sess["tasks"]))
    parts.append("Save what later sessions will need before you finish.")
    return "\n\n".join(parts)


def track_sessions(T: Dict[str, Any], track: str) -> List[Dict[str, Any]]:
    return [s for pid in T["tracks"][track] for s in T["projects"][pid]["sessions"]]


def all_items(T: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for pr in T["projects"].values():
        for s in pr["sessions"]:
            for t in s["tasks"]:
                out.append(dict(t, sid=s["sid"], project=pr["pid"]))
    return out


def dump(path: str = OUT) -> Dict[str, Any]:
    T = build()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(T, f, indent=1)
        f.write("\n")
    return T


def load(path: str = OUT) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def summary(T: Dict[str, Any]) -> Dict[str, Any]:
    from collections import Counter
    c = Counter()
    ev = 0
    for it in all_items(T):
        if it["group"] == "L":
            continue
        if it["kind"] == "forecast":
            ev += len(it["events"])
        c[(it["group"], it["kind"])] += 1
    n_r = sum(len(T["projects"][p]["sessions"][3]["tasks"][1]["planted"]) for p in T["projects"])
    n_d = sum(len(T["projects"][p]["sessions"][3]["tasks"][1]["decoys"]) for p in T["projects"])
    lc = Counter(i["kind"] for i in T["l_items"])
    return {"tasks": {f"{g}:{k}": v for (g, k), v in sorted(c.items())}, "forecast_events": ev,
            "planted_risks": n_r, "decoys": n_d, "L_items": dict(lc), "L_total": len(T["l_items"]),
            "sessions": {k: len(track_sessions(T, k)) for k in T["tracks"]}}


if __name__ == "__main__":
    if "--summary" in sys.argv:
        print(json.dumps(summary(load()), indent=1))
    else:
        T = dump()
        print(json.dumps(summary(T), indent=1))
        print("sha256", C.sha256_path(OUT))
