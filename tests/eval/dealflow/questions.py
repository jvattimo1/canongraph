"""Deal-flow questions with gold computed FROM THE WORLD (honesty rules 1, 3, 4).

    python -m tests.eval.dealflow.questions [--out questions.yaml]

Written from the world before any CanonGraph run. Each question is in the E0d scorer format
(scripts/eval/qa_eval_v2.py: kind / subkind / split / answer_type / set|answer / citations). Gold
citations are the rendered documents whose recorded facts state the answer (from render.plan) — the
generator's own bookkeeping, never CanonGraph output. The DEV / TEST split is a seeded, kind-stratified
draw fixed here; TEST is scored only at phase ends and never inspected for tuning.
"""
from __future__ import annotations

import argparse
import collections
import os
import random
from typing import Any, Dict, Iterable, List, Optional, Set

import yaml

from . import lexicon as L
from .gold import Gold
from .render import plan
from .world import STAGES, load_spec, load_world

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "questions.yaml")
SPLIT_SEED = 6061

REASON_ALIASES = {
    "valuation": ["valuation", "price", "expensive", "multiple"],
    "size_small": ["too small", "size", "sub-scale", "subscale", "small"],
    "size_large": ["too large", "too big", "size", "equity check", "large"],
    "mandate_fit": ["mandate", "sector fit", "strategy", "not a fit", "fit"],
    "customer_concentration": ["customer concentration", "concentration", "top customer"],
    "management": ["management", "succession"],
    "market_dynamics": ["market", "competitive", "competition", "headwinds", "commoditiz", "commoditis"],
    "cyclicality": ["cyclical", "cyclicality", "cycle"],
    "regulatory": ["regulatory", "reimbursement", "regulation"],
    "quality_of_earnings": ["quality of earnings", "qoe", "add-backs", "addbacks", "earnings quality"],
    "growth": ["growth"],
    "carve_out": ["carve-out", "carve out", "separation", "tsa", "standalone"],
    "outbid": ["outbid", "price", "higher bid"],
    "lost_strategic": ["strategic"],
    "seller_withdrew": ["withdrew", "withdrawn", "pulled", "not to sell"],
}


class QB:
    def __init__(self, world: Dict[str, Any], docs):
        self.w, self.g, self.docs = world, Gold(world), docs
        self.qs: List[Dict[str, Any]] = []
        self.by_fact = collections.defaultdict(list)       # (deal, field) -> [doc path]
        for d in docs:
            for f in d.facts:
                self.by_fact[(f[0], f[1])].append(d.path)

    # aliases
    def banker_aliases(self, bid: str) -> List[str]:
        b = self.g.banker[bid]
        out = [b["name"]] + [f"{n} {b['last']}" for n in b["nicknames"]]
        if not b.get("planted_similar"):
            out.append(f"{b['first'][0]}. {b['last']}")
        return list(dict.fromkeys(out))

    def deal_aliases(self, d: Dict[str, Any]) -> List[str]:
        return [d["codename"], d["codename"].replace("Project ", ""), d["company"]]

    def firm_aliases(self, fid: str) -> List[str]:
        return self.g.firm_aliases(fid)

    def cites(self, deal_ids: Iterable[str], fields: Iterable[str], cap: int = 40) -> List[Dict[str, str]]:
        paths: List[str] = []
        for i in deal_ids:
            for f in fields:
                paths += self.by_fact.get((i, f), [])
        paths = list(dict.fromkeys(paths))[:cap]
        return [{"file": os.path.basename(p)} for p in paths] or [{"file": "pipeline_export_2026-06-30.xlsx"}]

    def add(self, qid: str, kind: str, subkind: str, question: str, why: str, cits, **kw):
        q = {"id": f"df_{qid}", "kind": kind, "subkind": subkind, "question": question, "why_hard": why,
             "citations": cits, "verified": "computed from world.json (generator gold, E0e)"}
        q.update(kw)
        self.qs.append(q)

    def set_q(self, qid, kind, subkind, question, why, items, cits, min_precision=0.8, count=None, ignore=None):
        # large sets: allow one miss in ten (documented in the README)
        s: Dict[str, Any] = {"items": items, "min_recall": 1.0 if len(items) <= 15 else 0.9,
                             "min_precision": min_precision}
        if count is not None:
            s["count"] = count
            s["require_count"] = True
        if ignore:
            s["ignore"] = ignore
        self.add(qid, kind, subkind, question, why, cits, answer_type="set", set=s)

    def num_q(self, qid, kind, subkind, question, why, value, cits):
        self.add(qid, kind, subkind, question, why, cits, answer_type="numeric",
                 answer={"value": value, "unit": "count", "tolerance": 0})


def sector_of(d: Dict[str, Any], sector: str) -> bool:
    return d["sector"] == sector or d["subsector"] == sector


def build(world: Dict[str, Any], docs) -> List[Dict[str, Any]]:
    qb = QB(world, docs)
    g = qb.g
    deals = world["deals"]
    passed = [d for d in deals if d["outcome"] == "passed"]

    # ── population filters: bankers × sector × passed, with reasons ──
    def bankers_passed(sector: str, years: Optional[Set[int]] = None):
        sel = [d for d in passed if sector_of(d, sector) and (not years or int(d["decision_date"][:4]) in years)]
        by = collections.defaultdict(set)
        for d in sel:
            for b in d["bankers"]:
                by[b] |= set(d["reasons"]) or {"_none"}
        return sel, by

    for qid, sector, label in [("pop_hc_bankers_pass", "Healthcare", "healthcare"),
                               ("pop_medtech_bankers_pass", "Medtech", "medtech"),
                               ("pop_ind_bankers_pass", "Industrials", "industrials"),
                               ("pop_edu_bankers_pass", "Education", "education"),
                               ("pop_fin_bankers_pass", "Financial Services", "financial services"),
                               ("pop_cons_bankers_pass", "Consumer", "consumer"),
                               ("pop_lst_bankers_pass", "Life sciences tools", "life sciences tools"),
                               ("pop_infra_bankers_pass", "Infrastructure Services", "infrastructure services")]:
        sel, by = bankers_passed(sector)
        items = []
        for b, rs in sorted(by.items()):
            attr = [a for r in sorted(rs - {"_none"}) for a in REASON_ALIASES[r]] or ["not recorded", "no reason"]
            items.append({"name": qb.banker_aliases(b), "attr": list(dict.fromkeys(attr))})
        q = ("Which bankers sent us healthcare deals and why did we pass?" if sector == "Healthcare" else
             f"Which bankers sent us {label} deals that we passed on, and why did we pass?")
        qb.set_q(qid, "population", "filter", q,
                 "Sector labels vary (CRM uses many healthcare labels), reasons are often only in notes/pass emails, "
                 "bankers appear under nicknames; co-sourced deals credit two bankers.",
                 items, qb.cites([d["id"] for d in sel], ["reason", "banker"]))

    # ── population: subsector deals reaching a stage, by year, with source ──
    for qid, sub, year in [("pop_hcsvc_mgmt_2024", "HC services", 2024), ("pop_sw_mgmt_2025", "Software", 2025),
                           ("pop_bs_mgmt_2024", "Business Services", 2024)]:
        sel = [d for d in deals if sector_of(d, sub) and int(d["received"][:4]) == year and g.reached(d, "mgmt_meeting")]
        items = [{"name": qb.deal_aliases(d), "attr": [a for b in d["bankers"] for a in qb.banker_aliases(b)]} for d in sel]
        qb.set_q(qid, "population", "filter",
                 f"Which {sub if sub != 'HC services' else 'healthcare services'} deals that we received in {year} got to a "
                 f"management meeting or further, and which banker sent each?",
                 "Stage progress is spread over notes, calendar invites and a stale CRM; sector labels are noisy.",
                 items, qb.cites([d["id"] for d in sel], ["mgmt_meeting", "banker"]))

    # ── rankings / counts ──
    ic = [d for d in deals if g.reached(d, "ic")]
    cnt = collections.Counter(f for d in ic for f in d["firms"])
    top = max(cnt.values())
    tops = [f for f, n in cnt.items() if n == top]
    qb.set_q("rank_firm_most_ic", "population", "ranking",
             "Which advisory firm sent us the most deals that reached Investment Committee, and how many?",
             "Needs every IC deal joined to its source firm as of the deal date; one firm was renamed mid-period.",
             [{"name": qb.firm_aliases(f), "attr": [str(top)]} for f in tops], qb.cites([d["id"] for d in ic], ["ic"]),
             min_precision=0.5)
    cnt_all = collections.Counter(f for d in deals for f in d["firms"])
    top = max(cnt_all.values())
    tops = [f for f, n in cnt_all.items() if n == top]
    qb.set_q("rank_firm_most_deals", "population", "ranking",
             "Which advisory firm sent us the most deals over the whole period?",
             "Counting across ~350 deals and three years; the firm may appear under an old and a new name.",
             [{"name": qb.firm_aliases(f)} for f in tops], qb.cites([d["id"] for d in deals if d["firms"][0] in tops], ["firm"]),
             min_precision=0.5)
    bc = collections.Counter(b for d in deals if d["sector"] == "Healthcare" for b in d["bankers"])
    top = max(bc.values())
    tops = [b for b, n in bc.items() if n == top]
    qb.set_q("rank_banker_most_hc", "population", "ranking",
             "Which banker sent us the most healthcare deals?",
             "Healthcare spans five subsectors with inconsistent labels; names appear as nicknames and initials.",
             [{"name": qb.banker_aliases(b)} for b in tops],
             qb.cites([d["id"] for d in deals if set(d["bankers"]) & set(tops)], ["banker"]), min_precision=0.5)
    for qid, sector, year in [("count_hc_2024", "Healthcare", 2024), ("count_ind_2025", "Industrials", 2025),
                              ("count_sw_2023", "Software", 2023)]:
        sel = [d for d in deals if d["sector"] == sector and int(d["received"][:4]) == year]
        qb.num_q(qid, "population", "count", f"How many {sector.lower()} deals did we receive in {year}?",
                 "A count over the whole year: the CRM export misses ~18% of deals, so documents must be combined.",
                 len(sel), qb.cites([d["id"] for d in sel], ["received"]))
    renamed = [f for f in world["firms"] if len(f["names"]) > 1]
    for f in renamed[:1]:
        sel = [d for d in deals if f["id"] in d["firms"]]
        qb.num_q(f"count_renamed_firm_{f['id']}", "population", "count",
                 f"How many deals in total did {f['current_name']} (including under its earlier name) send us?",
                 f"The firm was renamed from {f['names'][0]['name']} on {f['names'][1]['from']}; older documents use the old name.",
                 len(sel), qb.cites([d["id"] for d in sel], ["firm"]))
    reached_ic_pass = [d for d in passed if d["stage_reached"] == "ic"]
    qb.num_q("count_ic_declined", "population", "count",
             "How many deals did we take to Investment Committee and then pass on?",
             "The IC memo predates the decision; the decision is in notes / pass emails; CRM rows can be stale.",
             len(reached_ic_pass), qb.cites([d["id"] for d in reached_ic_pass], ["outcome", "ic"]))

    # ── multi-hop ──
    target = next(f for f in world["firms"] if f["name"] == L.FIRMS[L.MOVE_TARGET][0])
    movers = [m for m in world["moves"] if m["to_firm"] == target["id"]]
    sel = [d for d in deals for m in movers if m["banker"] in d["bankers"] and d["received"] < m["date"]]
    qb.set_q("hop_deals_by_later_movers", "population", "multi_hop",
             f"Which deals were sent to us by bankers who later moved to {target['current_name']}? Name the deal and the banker.",
             "Needs banker moves (announcements or changed signatures) joined back to deals sent from their previous firm.",
             [{"name": qb.deal_aliases(d), "attr": [a for b in d["bankers"] for a in qb.banker_aliases(b)]} for d in sel],
             qb.cites([d["id"] for d in sel], ["banker"]))
    both = []
    for m in world["moves"]:
        pre = [d for d in deals if m["banker"] in d["bankers"] and d["received"] < m["date"]]
        post = [d for d in deals if m["banker"] in d["bankers"] and d["received"] >= m["date"]]
        if pre and post:
            both.append(m)
    qb.set_q("hop_movers_both_sides", "population", "multi_hop",
             "Which bankers sent us deals both before and after moving to a different advisory firm, and which firms did they move between?",
             "Moves are visible only through announcements (half of them) or a changed email domain / signature.",
             [{"name": qb.banker_aliases(m["banker"]),
               "attr": g.firm_aliases(m["to_firm"])} for m in both],
             qb.cites([d["id"] for d in deals if any(m["banker"] in d["bankers"] for m in both)], ["banker"]))
    merged = next(f for f in world["firms"] if f["merged_into"])
    mday = merged["merged_into"]["date"]
    sel = [d for d in deals if merged["id"] in d["firms"] and d["received"] < mday and g.reached(d, "nda")]
    acq = g.firm[merged["merged_into"]["firm"]]
    qb.set_q("hop_merged_firm_nda", "population", "multi_hop",
             f"Before {merged['names'][0]['name']} was folded into {acq['current_name']}, which of the deals it sent us got past "
             f"NDA, and what happened to each?",
             "The firm stops existing mid-period; its bankers' later mail comes from the acquirer.",
             [{"name": qb.deal_aliases(d), "attr": [{"passed": "pass", "lost": "lost", "won": "won", "active": "active",
                                                     "seller_withdrew": "withdr"}[d["outcome"]]]} for d in sel],
             qb.cites([d["id"] for d in sel], ["outcome", "nda"]))
    re_shown = [d for d in deals if d["reshow_of"]]
    qb.set_q("hop_reshows", "population", "multi_hop",
             "Which companies were brought to us twice, by different bankers? For each, who sent the later version?",
             "The two shows use different project codenames; the link is the company name (notes / named teasers / CRM).",
             [{"name": [d["company"]], "attr": qb.banker_aliases(d["bankers"][0])} for d in re_shown],
             qb.cites([d["id"] for d in re_shown], ["reshow_of", "company"]))

    # ── temporal ──
    for sub in ("HC services", "Healthcare"):
        for year in (2024, 2025):
            sel = [d for d in passed if sector_of(d, sub) and int(d["decision_date"][:4]) == year]
            rs = sorted({r for d in sel for r in d["reasons"]})
            label = "healthcare services" if sub == "HC services" else "healthcare"
            qb.set_q(f"temporal_{'hcsvc' if sub == 'HC services' else 'hc'}_reasons_{year}", "population", "temporal",
                     f"What reasons did we give for passing on {label} deals decided in {year}? List each distinct reason.",
                     "Year of decision (not arrival); reasons scattered across notes, pass emails and CRM picklist values.",
                     [REASON_ALIASES[r] for r in rs], qb.cites([d["id"] for d in sel], ["reason"]), min_precision=0.7)
    for year in (2024, 2025):
        sel = [d for d in passed if int(d["decision_date"][:4]) == year and d["reasons"]]
        c = collections.Counter(r for d in sel for r in d["reasons"])
        top = max(c.values())
        qb.set_q(f"temporal_top_reason_{year}", "population", "temporal",
                 f"What was the single most common reason we passed on deals decided in {year}?",
                 "Needs every pass decision of the year with all of its (often multiple) reasons.",
                 [REASON_ALIASES[r] for r, n in c.items() if n == top], qb.cites([d["id"] for d in sel], ["reason"]),
                 min_precision=0.5)

    # ── disambiguation (planted similar names) ──
    for k, (a, b) in enumerate(L.SIMILAR_PAIRS):
        for who, other in ((a, b), (b, a)):
            bid = next(x["id"] for x in world["bankers"] if x["first"] == who[0] and x["last"] == who[1])
            oid = next(x["id"] for x in world["bankers"] if x["first"] == other[0] and x["last"] == other[1])
            sel = [d for d in deals if bid in d["bankers"]]
            osel = [d for d in deals if oid in d["bankers"] and bid not in d["bankers"]]
            if not sel:
                continue
            firm = g.firm_name(g.banker_firm_at(bid, sel[0]["received"]), sel[0]["received"])
            qb.set_q(f"sim_{k}_{who[0].lower()}_{who[1].lower()}", "similar_named", "disambiguation",
                     f"List every deal that {who[0]} {who[1]} (of {firm}) sent us.",
                     f"{other[0]} {other[1]} is a different banker with a near-identical name"
                     f"{' at the same firm' if g.banker[bid]['stints'][0]['firm'] == g.banker[oid]['stints'][0]['firm'] else ''}"
                     f"; both appear under nicknames.",
                     [qb.deal_aliases(d) for d in sel], qb.cites([d["id"] for d in sel], ["banker"]), min_precision=1.0)

    # ── completeness ──
    for qid, reason, scope, pred in [
        ("all_valuation_sw", "valuation", "software", lambda d: d["sector"] == "Software"),
        ("all_concentration_bs", "customer_concentration", "business services", lambda d: d["sector"] == "Business Services"),
        ("all_regulatory_hc", "regulatory", "healthcare", lambda d: d["sector"] == "Healthcare"),
        ("all_qoe", "quality_of_earnings", None, lambda d: True),
        ("all_management_2025", "management", "2025", lambda d: d["decision_date"] and d["decision_date"][:4] == "2025"),
    ]:
        sel = [d for d in passed if reason in d["reasons"] and pred(d)]
        where = f" {scope}" if scope and not scope.isdigit() else ""
        when = f" decided in {scope}" if scope and scope.isdigit() else ""
        qb.set_q(qid, "list_all", "completeness",
                 f"List all{where} deals{when} where {L.REASON_LABEL[reason]} was one of the reasons we passed.",
                 "Completeness: the reason is often secondary (not in the CRM picklist) and only in prose.",
                 [qb.deal_aliases(d) for d in sel], qb.cites([d["id"] for d in sel], ["reason"]))
    lost_s = [d for d in deals if d["reasons"] == ["lost_strategic"]]
    qb.set_q("all_lost_strategic", "list_all", "completeness",
             "Which deals did we lose to a strategic buyer, and who won each?",
             "Winners are named only in pipeline notes.",
             [{"name": qb.deal_aliases(d), "attr": [d["winner"]]} for d in lost_s],
             qb.cites([d["id"] for d in lost_s], ["winner"]))
    won = [d for d in deals if d["outcome"] == "won"]
    qb.set_q("all_won", "list_all", "completeness",
             "Which deals did we win (sign) over the period, and which banker brought each one?",
             "Signed deals are recorded in notes; the CRM row may be stale.",
             [{"name": qb.deal_aliases(d), "attr": [a for b in d["bankers"] for a in qb.banker_aliases(b)]} for d in won],
             qb.cites([d["id"] for d in won], ["outcome", "banker"]))
    phone = [d for d in deals if d["via"] != "email"]
    qb.set_q("all_phone_conf", "list_all", "completeness",
             "Which deals came to us by phone or at a conference rather than by email, and who brought them?",
             "These deals have no banker email at all; they surface only in pipeline notes (and maybe the CRM).",
             [{"name": qb.deal_aliases(d), "attr": [a for b in d["bankers"] for a in qb.banker_aliases(b)]} for d in phone],
             qb.cites([d["id"] for d in phone], ["banker"]))
    unrec = [d for d in passed if d["reason_recorded"] is False]
    if unrec:
        qb.set_q("all_reason_unrecorded", "list_all", "completeness",
                 "For which passed deals was no reason ever recorded?",
                 "Absence question: requires checking every document that could carry a reason.",
                 [qb.deal_aliases(d) for d in unrec], qb.cites([d["id"] for d in unrec], ["outcome"]), min_precision=0.5)

    # ── conflicts (CRM vs documents; truth source recorded in the world) ──
    crm = world["noise"]["crm"]
    teasered = {f[0] for doc in docs if doc.kind == "teaser" for f in doc.facts}
    sec_conf = [d for d in deals if crm[d["id"]]["present"] and d["id"] in teasered
                and L.LABEL_TO_SECTOR[crm[d["id"]]["sector_label"]] != d["sector"]]
    qb.set_q("conf_crm_sector_vs_teaser", "conflict", "crm_vs_teaser",
             "Which deals have a sector in the CRM export that disagrees with the sector stated in their teaser? Give the true sector.",
             "Includes the planted mislabels and natural label drift (e.g. a healthcare IT deal filed as software).",
             [{"name": qb.deal_aliases(d), "attr": [d["sector"], d["subsector"]]} for d in sec_conf],
             qb.cites([d["id"] for d in sec_conf], ["subsector", "crm_sector_label"]))
    contra = world["noise"]["contradictions"]
    wr = [g.deal[c["deal"]] for c in contra if c["field"] == "pass_reason"]
    qb.set_q("conf_crm_reason_vs_notes", "conflict", "crm_vs_notes",
             "For which deals does the pass reason in the CRM export contradict what the pipeline notes say, and what was the real reason?",
             "The later, explicit source (the notes after the decision) is the truth; the CRM picklist value is wrong.",
             [{"name": qb.deal_aliases(d), "attr": [a for r in d["reasons"] for a in REASON_ALIASES[r]]} for d in wr],
             qb.cites([d["id"] for d in wr], ["reason"]))
    wb = [(g.deal[c["deal"]], c) for c in contra if c["field"] == "source_banker"]
    qb.set_q("conf_crm_wrong_banker", "conflict", "crm_vs_email",
             "For which deals does the CRM export credit a different banker than the one who actually sent the deal? Who really sent it?",
             "The CRM names a colleague at the right firm; only the original email / notes show the true sender.",
             [{"name": qb.deal_aliases(d), "attr": qb.banker_aliases(c["true_value"])} for d, c in wb],
             qb.cites([d["id"] for d, _ in wb], ["banker"]))
    stale_hc = [g.deal[c["deal"]] for c in contra if c["field"] == "status" and g.deal[c["deal"]]["sector"] == "Healthcare"]
    qb.set_q("conf_crm_stale_hc", "conflict", "stale_crm",
             "Which healthcare deals are still shown as Active in the CRM export even though they were already decided? What actually happened?",
             "The CRM row froze at an earlier stage; the outcome is in notes or a pass email.",
             [{"name": qb.deal_aliases(d), "attr": [{"passed": "pass", "lost": "lost", "won": "won",
                                                     "seller_withdrew": "withdr"}[d["outcome"]]]} for d in stale_hc],
             qb.cites([d["id"] for d in stale_hc], ["outcome"]))
    for sector in ("Industrials", "Software", "Business Services"):
        st = [g.deal[c["deal"]] for c in contra if c["field"] == "status" and g.deal[c["deal"]]["sector"] == sector]
        if st:
            qb.set_q(f"conf_crm_stale_{sector.split()[0].lower()}", "conflict", "stale_crm",
                     f"Which {sector.lower()} deals does the CRM export still show as Active although they had already been "
                     f"decided, and what actually happened?",
                     "The CRM row froze at an earlier stage; the outcome is in notes or a pass email.",
                     [{"name": qb.deal_aliases(d), "attr": [{"passed": "pass", "lost": "lost", "won": "won",
                                                             "seller_withdrew": "withdr"}[d["outcome"]]]} for d in st],
                     qb.cites([d["id"] for d in st], ["outcome"]))
    hc_sec = [d for d in sec_conf if d["sector"] == "Healthcare"]
    qb.set_q("conf_crm_sector_hc", "conflict", "crm_vs_teaser",
             "Which healthcare deals are filed under a non-healthcare sector in the CRM export?",
             "The teaser shows the true (healthcare) subsector; the CRM label points elsewhere.",
             [{"name": qb.deal_aliases(d), "attr": [d["subsector"], "healthcare", d["descriptor"].split()[-1]]} for d in hc_sec],
             qb.cites([d["id"] for d in hc_sec], ["subsector", "crm_sector_label"]))
    missing = [d for d in deals if not crm[d["id"]]["present"]]
    qb.num_q("conf_crm_missing_count", "conflict", "crm_completeness",
             "How many of the deals we received over the period are missing from the final CRM export entirely?",
             "Requires reconciling every deal seen in mail / notes / teasers against the export.",
             len(missing), qb.cites([d["id"] for d in missing[:20]], ["received"]))
    qb.set_q("hop_all_moves", "population", "multi_hop",
             "Which bankers changed advisory firm during the period, and which firm did each join?",
             "Half the moves are announced; the rest show only as a new signature / email domain on later mail.",
             [{"name": qb.banker_aliases(m["banker"]), "attr": g.firm_aliases(m["to_firm"])} for m in world["moves"]],
             qb.cites([d["id"] for d in deals if any(m["banker"] in d["bankers"] and d["received"] >= m["date"]
                                                     for m in world["moves"])], ["banker"]))
    ioi = [d for d in deals if g.reached(d, "ioi") and d["competitors"]]
    spons = collections.Counter(x for d in ioi for x in d["competitors"])
    top = max(spons.values())
    qb.set_q("rank_top_competitor", "population", "ranking",
             "Which competing private equity firm did we run into most often on deals where we submitted an IOI?",
             "Competitors are named only in IC memos and notes, and only for some deals.",
             [[x] for x, n in spons.items() if n == top], qb.cites([d["id"] for d in ioi], ["competitor", "winner"]),
             min_precision=0.5)
    for year in (2024, 2025):
        sel = [d for d in passed if int(d["decision_date"][:4]) == year and "valuation" in d["reasons"]]
        qb.num_q(f"temporal_valuation_count_{year}", "population", "temporal",
                 f"How many deals did we pass on in {year} with valuation / price as one of the reasons?",
                 "Year of decision; valuation is often a secondary reason given only in prose.",
                 len(sel), qb.cites([d["id"] for d in sel], ["reason"]))
    for f in renamed[1:2]:
        sel = [d for d in deals if f["id"] in d["firms"] and g.reached(d, "nda")]
        qb.set_q(f"hop_renamed_firm_nda_{f['id']}", "population", "multi_hop",
                 f"Which deals from {f['current_name']} (formerly {f['names'][0]['name']}) got past NDA, and which banker sent each?",
                 "Old and new firm names and email domains both occur.",
                 [{"name": qb.deal_aliases(d), "attr": [a for b in d["bankers"] for a in qb.banker_aliases(b)]} for d in sel],
                 qb.cites([d["id"] for d in sel], ["nda", "banker"]))
    return qb.qs


def assign_split(qs: List[Dict[str, Any]]) -> None:
    rng = random.Random(SPLIT_SEED)
    by = collections.defaultdict(list)
    for q in qs:
        by[q["kind"]].append(q)
    for key in sorted(by):           # stratified by kind; within a kind, subkinds are interleaved
        grp = sorted(by[key], key=lambda q: (q["subkind"], q["id"]))
        off = rng.randint(0, 1)
        pairs = [grp[i:i + 2] for i in range(0, len(grp), 2)]
        for j, pr in enumerate(pairs):
            rng.shuffle(pr)
            for i, q in enumerate(pr):
                q["split"] = "dev" if (i + off + j) % 2 == 0 else "test"


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)
    world = load_world()
    docs = plan(world, load_spec())
    qs = build(world, docs)
    assign_split(qs)
    with open(a.out, "w", encoding="utf-8") as f:
        yaml.safe_dump(qs, f, sort_keys=False, allow_unicode=True, width=120)
    c = collections.Counter((q["split"]) for q in qs)
    print(f"{len(qs)} questions -> {a.out}; {dict(c)}; by kind {dict(collections.Counter(q['kind'] for q in qs))}")


if __name__ == "__main__":
    main()
