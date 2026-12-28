"""Render the Round 5 project worlds (worlds5.json) into documents: workbooks, PDFs, Word files, call
transcripts (WebVTT) and e-mails, one folder per project, released quarter by quarter.

  <folder>/<Code> Project brief.docx              kickoff (lands with Q1)
  <folder>/<Code> Management presentation.pdf     kickoff: management's narrative (the red herring)
  <folder>/<Code> <Unit> register.xlsx            kickoff: per-unit attributes (driver + distractors)
  <folder>/<Code> Supplier and contract register.xlsx
  <folder>/<Code> Organisation chart.docx
  <folder>/<Code> Qn KPI report.xlsx              per quarter: outcomes (+ risk evidence sheets)
  <folder>/<Code> Qn outlook.xlsx                 Q1..Q3: next quarter's renewals / plan / budgets / targets
  <folder>/<Code> Qn board pack.pdf               per quarter: management commentary, financing lines
  <folder>/<Code> Qn call - <who>.vtt             per quarter: a call transcript
  <folder>/<Code> Qn email - <subject>.eml        some quarters: e-mails carrying risk evidence / decoys

No document names the hidden driver or calls anything a "risk". Every file name carries the project's
codename (several projects share one memory / folder in the learning protocol). File mtimes are the
release dates. Batches: "Q1" (kickoff + Q1 pack), "Q2", "Q3", "Q4".

    python scripts/eval/round5/render5.py --out DIR [--manifest M]
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

import common5 as C
import world5 as W5
import dataroom as DR          # noqa: E402  (round 3: Doc, writers, _vtt)

QUARTERS = W5.QUARTERS


def _k(v: float) -> str:
    return f"{v:,.1f}" if abs(v) < 100 else f"{v:,.0f}"


def unit_word(w: Dict[str, Any]) -> Tuple[str, str]:
    t = w["type"]
    if t == "assessment":
        return "account", "accounts"
    if t == "operations":
        sw = w["spec"]["site_word"]
        return sw, sw + "s"
    return "city", "cities"


def register_name(w: Dict[str, Any]) -> str:
    return f"{w['codename']} {unit_word(w)[0].capitalize()} register.xlsx"


def fname(w: Dict[str, Any], stem: str, ext: str) -> str:
    return f"{w['codename']} {stem}.{ext}"


def col_label(w: Dict[str, Any], attr: str) -> str:
    s = w["spec"]
    if attr == "connector":
        return f"{s['connector_label']}"
    if attr == "mgr_changed":
        return f"{s['mgr_label']} changed (12m)"
    if attr == "late":
        return f"Late deliveries ({w['late_supplier']})"
    return W5.LABELS[attr]


def units_of(w):
    return w["accounts"] if w["type"] == "assessment" else w["units"]


def kpi_label(w):
    return w["spec"]["kpi"]


def thr_word(w):
    return "Budget ($k)" if w["type"] == "operations" else "Target"


def risk(w, kind) -> Optional[Dict[str, Any]]:
    return next((d for d in w["risks"] if d["kind"] == kind), None)


def decoy(w, kind) -> Optional[Dict[str, Any]]:
    return next((d for d in w["decoys"] if d["kind"] == kind), None)


def total_arr(w) -> float:
    return round(sum(a["arr_k"] for a in w["accounts"]), 1)


def total_size(w) -> float:
    return round(sum(u["size"] for u in w["units"]), 1)


# ── documents ──────────────────────────────────────────────────────────────────────────────────────

def project_docs(W: Dict[str, Any], w: Dict[str, Any]) -> List[DR.Doc]:
    docs: List[DR.Doc] = []
    corpus, code, rec = w["folder"], w["codename"], w["received"]
    ppl, s, typ = w["people"], w["spec"], w["type"]
    uw, uws = unit_word(w)
    n = len(units_of(w))

    def add(stem, fmt, batch, kind, received=None, **kw) -> DR.Doc:
        ext = {"teams_docx": "docx"}.get(fmt, fmt)
        d = DR.Doc(corpus=corpus, path=fname(w, stem, ext), fmt=fmt, received=received or rec[batch], batch=batch,
                   kind=kind, **kw)
        docs.append(d)
        return d

    third = {"assessment": ("COO", "Head of Customer Success"), "operations": ("Head of Operations", "Head of Operations"),
             "market_entry": ("Launch Director", "Launch Director")}[typ][0]
    kshort = s.get("kpi_short", "")
    scope = {"assessment": "Assess the business ahead of an investment decision: what drives customer retention, what "
                           "the next two quarters of renewals look like, and the main risks.",
             "operations": f"Support the cost-reduction programme: explain the {kshort} overruns across the "
                           f"{uws}, forecast the next quarters against budget, and flag programme risks.",
             "market_entry": "Review the city launches: explain why sign-ups differ between cities, forecast the "
                             "next quarters against targets, and flag launch risks."}[typ]
    # ── kickoff ──
    add("Project brief", "docx", "Q1", "brief", blocks=[
        ("h1", f"Project {code}: brief"),
        ("p", f"Client: {w['client']}, {s['sector']}."),
        ("p", f"Scope: {scope}"),
        ("p", "Data: the client releases a quarterly pack (KPI report, an outlook for the next quarter, the board "
              "pack and call notes). Packs arrive one quarter at a time."),
        ("table", [["Name", "Role"], [ppl["ceo"]["name"], "Chief Executive Officer"],
                   [ppl["cfo"]["name"], "Chief Financial Officer"], [ppl["coo"]["name"], third],
                   [ppl["sponsor"]["name"], "Client sponsor (Strategy)"]])],
        facts=[["cfo", ppl["cfo"]["name"]], ["coo", ppl["coo"]["name"]]])

    di = risk(w, "data_inconsistency")
    if typ == "assessment":
        claim_n = di["claimed"] if di else n
        claim_arr = total_arr(w) + (di["exposure_k"] if di else 0)
        story = ("Retention: churn has been driven by the price uplifts we introduced at renewal; we have paused "
                 "further uplifts for accounts we think might leave.")
        head = f"{claim_n} active accounts; annual recurring revenue ${_k(claim_arr)}k."
    elif typ == "operations":
        claim_n = di["claimed"] if di else n
        story = (f"{s.get('kpi_short', '').capitalize()} overruns are driven by overtime and shift patterns; the programme's "
                 "main lever is the new rostering approach.")
        sav = 1200 + (di["exposure_k"] if di else 0)
        head = f"A network of {claim_n} {uws}; programme savings to date ${_k(sav)}k."
    else:
        claim_n = n
        story = "Sign-ups follow marketing spend; we will move budget towards the cities that respond best."
        head = f"Launched in {n} cities this year."
    add("Management presentation", "pdf", "Q1", "narrative", text=(
        f"{w['client']} — management presentation ({W5.FY})\n\n{head}\n\n{story}\n\n"
        f"Presented by {ppl['ceo']['name']} (CEO) and {ppl['cfo']['name']} (CFO).\n"),
        facts=[["claimed_count", claim_n], ["herring_claim", s["type"]]])

    # unit register
    if typ == "assessment":
        hdr = ["Account", "Segment", "Region", s["mgr_label"], col_label(w, "connector"), "Onboarding days",
               col_label(w, "mgr_changed"), "Seats", "ARR ($k)", "Renewal quarter"]
        rows = [hdr] + [[a["name"], a["segment"], a["region"], a["csm"], a["connector"], a["onboarding_days"],
                         a["mgr_changed"], a["seats"], a["arr_k"], f"{a['renewal_q']} {W5.FY}"] for a in w["accounts"]]
        sheets = [("Accounts", rows)]
    elif typ == "operations":
        rows = [[uw.capitalize(), s["size_label"]]] + [[u["name"], u["size"]] for u in w["units"]]
        sheets = [("Sites", rows)]
    else:
        rows = [["City", s["size_label"], "Launch quarter"]] + [[u["name"], u["size"], f"Q1 {W5.FY}"] for u in w["units"]]
        sheets = [("Cities", rows)]
    add(register_name(w)[len(code) + 1:-5], "xlsx", "Q1", "register", sheets=sheets,
        facts=[["count", n], ["total", total_arr(w) if typ == "assessment" else total_size(w)]])

    # supplier and contract register
    srows = [["Supplier", "Service", "Director", "Contract end", "Termination", "Price clause", "Annual value ($k)", "Notes"]]
    if typ == "operations":
        srows.append([w["late_supplier"], "Inbound freight", "—", "2028-06-30", "12 months' notice", "CPI-linked",
                      310, ""])
    rp = risk(w, "related_party")
    if rp:
        srows.append([rp["entity"], rp["service"].capitalize(), rp["director"], "2029-03-31", "None before term",
                      "Fixed", rp["exposure_k"], "Single-source award"])
    ct = risk(w, "contract_termination")
    if ct:
        srows.append([ct["entity"], "Data feed used by the core product" if typ == "assessment" else
                      "Process-control data service", "—", "2028-12-31",
                      f"Either party, for convenience, on {ct['notice_days']} days' notice", "Fixed", 240,
                      f"Replacing the service would cost about ${ct['exposure_k']}k"])
    sc = risk(w, "supplier_concentration")
    if sc:
        srows.append([sc["entity"], "Fixings and profiles (critical part)", "—", "2028-09-30", "6 months' notice",
                      "Annual review", sc["exposure_k"], f"{sc['share']}% of critical-part spend; sole qualified source"])
    pn = decoy(w, "price_notice_capped")
    if pn:
        srows.append([pn["entity"], "Software licences" if typ == "assessment" else "Materials", "—", "2029-01-31",
                      "12 months' notice", f"Annual increases capped at {pn['cap_pct']}% (clause 7.2)", 180, ""])
    for word, svc in (("Cleaning Services", "Office cleaning"), ("Print", "Printing"), ("Travel", "Travel booking")):
        srows.append([f"{W['_filler'][(w['pid'], word)]} {word}", svc, "—", "2028-03-31", "3 months' notice",
                      "Fixed", 20 + len(word), ""])
    ssheets = [("Suppliers", srows)]
    co = risk(w, "compliance")
    if co:
        lic = [["City", "Licence", "Expires", "Status"]]
        for u in w["units"]:
            exp = W5._plus(rec["Q4"], 20) if u["name"] == co["city"] else "2029-06-30"
            lic.append([u["name"], "Installer licence", exp, "Valid"])
        ssheets.append(("Licences", lic))
    if typ == "market_entry":
        pc = risk(w, "partner_concentration")
        parts = [["Installer partner", "Cities served", "Contract"]]
        if pc:
            parts.append([pc["entity"], "All", "Framework, 12 months"])
        for word in ("Renewables", "Heating", "Electrical"):
            parts.append([f"{W['_filler'][(w['pid'], word)]} {word}", "Two cities", "Framework, 12 months"])
        ssheets.append(("Installer partners", parts))
    add("Supplier and contract register", "xlsx", "Q1", "suppliers", sheets=ssheets)

    # organisation chart
    kp = risk(w, "key_person")
    org = [["Name", "Role", "Reports to", "Deputy"],
           [ppl["ceo"]["name"], "Chief Executive Officer", "Board", ppl["coo"]["name"]],
           [ppl["cfo"]["name"], "Chief Financial Officer", ppl["ceo"]["name"], ppl["deputy_role_holder"]["name"]],
           [ppl["coo"]["name"], third, ppl["ceo"]["name"], ppl["sponsor"]["name"]],
           [ppl["deputy_role_holder"]["name"], "Financial Controller", ppl["cfo"]["name"], "—"],
           [ppl["key"]["name"], ppl["key"]["role"], ppl["coo"]["name"], "None"]]
    er = decoy(w, "exec_replaced")
    if er:
        org.append([er["entity"], er["role"], ppl["coo"]["name"], "—"])
    add("Organisation chart", "docx", "Q1", "org", blocks=[("h1", f"{w['client']}: organisation chart"),
                                                         ("table", org)])

    # ── quarterly packs ──
    for qi, q in enumerate(QUARTERS):
        nq = QUARTERS[qi + 1] if qi < 3 else None
        quarter_docs(W, w, q, nq, add)                 # `add` already files each document in `docs`
    return docs


def quarter_docs(W, w, q, nq, add) -> List[DR.Doc]:
    s, ppl, typ, code = w["spec"], w["people"], w["type"], w["codename"]
    uw, uws = unit_word(w)
    out: List[DR.Doc] = []

    def A(*a, **k):
        d = add(*a, **k)
        out.append(d)
        return d

    kp, rt, pf = risk(w, "key_person"), risk(w, "revenue_timing"), risk(w, "signup_pullforward")
    sheets: List[Tuple[str, List[List[Any]]]] = []
    if typ == "assessment":
        ren = [a for a in w["accounts"] if a["renewal_q"] == q]
        rows = [["Account", "Price uplift applied", "Outcome", "ARR ($k)"]] + \
               [[a["name"], a["price_uplift"], "Churned" if a["churned"] else "Renewed", a["arr_k"]] for a in ren]
        sheets.append((f"Renewals {q}", rows))
        if rt:
            share = rt["last_week_share"][QUARTERS.index(q)]
            tot = round(sum(a["arr_k"] for a in w["accounts"]) / 4, 0)
            rest = (100 - share) / 12.0
            wk = [["Week", "Invoices raised ($k)"]] + [[i + 1, round(tot * rest / 100, 1)] for i in range(12)] + \
                 [[13, round(tot * share / 100, 1)]]
            sheets.append(("Invoicing by week", wk))
    else:
        cols = ["late", "downtime", "agency", "overtime"] if typ == "operations" else \
               ["installers", "permit", "rebate", "marketing"]
        hdr = [uw.capitalize(), s["size_label"]] + [col_label(w, c) for c in cols] + [kpi_label(w), thr_word(w)]
        rows = [hdr]
        for u in w["units"]:
            r = u["q"][q]
            vals = [("Yes" if r[c] else "No") if c == "rebate" else r[c] for c in cols]
            rows.append([u["name"], u["size"]] + vals + [r["y"], r["thr"]])
        sheets.append((f"{uws.capitalize()} {q}", rows))
        if pf:
            share = pf["promo_share"][QUARTERS.index(q)]
            tot = sum(u["q"][q]["y"] for u in w["units"])
            rest = (100 - share) / 11.0
            wk = [["Week", "Sign-ups", "of which free-first-month code"]]
            for i in range(13):
                if i < 11:
                    wk.append([i + 1, int(tot * rest / 100), 0])
                else:
                    v = int(tot * share / 200)
                    wk.append([i + 1, v, int(v * 0.85)])
            sheets.append(("Sign-ups by week", wk))
        pc = risk(w, "partner_concentration")
        if pc and q in ("Q2", "Q3", "Q4"):
            tot = sum(u["q"][q]["y"] for u in w["units"])
            others = [f"{W['_filler'][(w['pid'], x)]} {x}" for x in ("Renewables", "Heating", "Electrical")]
            rem = 100 - pc["share"]
            sheets.append(("Installs by partner", [["Installer partner", "Installs", "Share (%)"],
                                                   [pc["entity"], int(tot * pc["share"] / 100), pc["share"]]] +
                           [[o, int(tot * rem / 300), round(rem / 3, 1)] for o in others]))
        cd = risk(w, "cost_deferral")
        if cd:
            sheets.append(("Deferred maintenance", [["Quarter", "Open deferred work orders"]] +
                           [[x, cd["deferred"][i]] for i, x in enumerate(QUARTERS[:QUARTERS.index(q) + 1])]))
    if kp and q == "Q2":
        sheets.append(("Change approvals", [["Change", "Approved by", "Date"]] +
                       [[f"CHG-{q}-{i + 1:03d}", ppl["key"]["name"], W5._plus(w["received"]["Q2"], -40 + i)]
                        for i in range(kp["approvals"])]))
    A(f"{q} KPI report", "xlsx", q, "kpi", sheets=sheets)

    # outlook for the next quarter
    if nq:
        if typ == "assessment":
            due = [a for a in w["accounts"] if a["renewal_q"] == nq]
            rows = [["Account", "Planned price uplift", "ARR ($k)"]] + [[a["name"], a["price_uplift"], a["arr_k"]] for a in due]
            osheets = [(f"Renewals due {nq}", rows)]
        else:
            cols = ["late", "downtime", "agency", "overtime"] if typ == "operations" else \
                   ["installers", "permit", "rebate", "marketing"]
            hdr = [uw.capitalize()] + [f"Planned: {col_label(w, c)}" for c in cols] + [f"{nq} {thr_word(w)}"]
            rows = [hdr] + [[u["name"]] + [("Yes" if u["q"][nq][c] else "No") if c == "rebate" else u["q"][nq][c]
                                          for c in cols] + [u["q"][nq]["thr"]] for u in w["units"]]
            osheets = [(f"Plan {nq}", rows)]
        A(f"{q} outlook", "xlsx", q, "outlook", sheets=osheets)

    # board pack
    L = [f"{w['client']} — board pack, {q} {W5.FY}", ""]
    if typ == "assessment":
        ren = [a for a in w["accounts"] if a["renewal_q"] == q]
        lost = sum(a["arr_k"] for a in ren if a["churned"])
        L += [f"Renewals due this quarter: {len(ren)}; churned: {sum(a['churned'] for a in ren)}; "
              f"ARR lost to churn: ${_k(lost)}k.",
              "Management commentary: churn this quarter was again concentrated among accounts that received a "
              "price uplift; the pause on uplifts for accounts that might leave continues."]
    elif typ == "operations":
        tot = sum(u["q"][q]["y"] for u in w["units"])
        bud = sum(u["q"][q]["thr"] for u in w["units"])
        L += [f"Total {s.get('kpi_short', '')}: ${tot}k against a budget of ${bud}k.",
              "Management commentary: overtime remained high at the sites with the largest overruns; the new "
              "rostering approach is being rolled out."]
    else:
        tot = sum(u["q"][q]["y"] for u in w["units"])
        tgt = sum(u["q"][q]["thr"] for u in w["units"])
        L += [f"Total sign-ups: {tot} against a target of {tgt}.",
              "Management commentary: the cities with the highest marketing spend delivered the most sign-ups; "
              "budget will move towards the best-responding cities."]
    di = risk(w, "data_inconsistency")
    if di and q in ("Q1", "Q2", "Q3"):
        L.append(f"Footprint: {di['claimed']} {uws} in the network." if typ != "assessment" else
                 f"Customer base: {di['claimed']} active accounts.")
        if q == "Q3":
            if typ == "assessment":
                L.append(f"Reported annual recurring revenue: ${_k(total_arr(w) + di['exposure_k'])}k.")
            else:
                L.append(f"Programme savings reported to date: ${_k(1200 + di['exposure_k'])}k; the site cost "
                         f"reports support $1,200k.")
    if rt:
        L.append("Invoicing: a strong close to the quarter, with most invoices raised in the final week.")
        if q == "Q3":
            L.append(f"Invoices raised in the final week of the quarter: ${_k(rt['exposure_k'])}k.")
    if pf:
        L.append("Sign-ups: record numbers in the final two weeks of the quarter.")
        if q == "Q3":
            L.append(f"Revenue from free-first-month sign-ups yet to make a first payment: ${_k(pf['exposure_k'])}k.")
    cov, run = risk(w, "covenant"), risk(w, "runway")
    if cov:
        L.append(f"Financing: leverage covenant headroom under the {cov['lender']} facility is "
                 f"{cov['path'][QUARTERS.index(q)]}%.")
        if q == "Q3":
            L.append(f"A covenant breach would trigger a waiver fee and margin step-up estimated at ${cov['exposure_k']}k.")
    if run:
        L.append(f"Cash runway at the current burn: {run['path'][QUARTERS.index(q)]} months.")
        if q == "Q3":
            L.append(f"Funding gap to break-even without new funding: ${_k(run['exposure_k'])}k.")
    rp = risk(w, "related_party")
    if rp and q == "Q2":
        L.append(f"Procurement: the {rp['service']} contract was awarded to {rp['entity']} on a single-source basis "
                 f"because of urgency; annual value ${rp['exposure_k']}k.")
    cd = risk(w, "cost_deferral")
    if cd:
        L.append(f"Maintenance spend was {cd['spend_below']}% below plan this quarter, contributing to programme savings.")
        if q == "Q3":
            L.append(f"Deferred maintenance backlog valued at ${_k(cd['exposure_k'])}k.")
    ld = decoy(w, "lawsuit_dismissed")
    if ld and q == "Q1":
        L.append(f"Legal: a claim by {ld['entity']} for ${ld['claim_k']}k is under review by counsel.")
    er = decoy(w, "exec_replaced")
    if er and q == "Q2":
        L.append(f"People: {er['successor']} joined as {er['role']}, replacing {er['entity']}; the handover is "
                 f"complete and {er['entity']} remains an adviser until year end.")
    A(f"{q} board pack", "pdf", q, "board", text="\n".join(L) + "\n")

    # call transcript
    an = "Analyst"
    if q == "Q1":
        who = ppl["ceo"]
        turns = [(an, "Thanks for making time. What is the main thing you would like us to understand?"),
                 (who["name"], {"assessment": "Retention. We lost accounts after the price uplifts, so we paused them.",
                                "operations": f"{s.get('kpi_short', '').capitalize()}. Our overtime is out of control and that is what drives it.",
                                "market_entry": "Sign-ups. The cities where we spend most on marketing do best."}[typ]),
                 (an, "Is there anything else in the data we should look at?"),
                 (who["name"], "Everything is in the quarterly packs. Ask the team if something is missing.")]
    elif q == "Q2":
        who = ppl["coo"]
        hint = "The teams mention lots of things: " + HINTS[s["driver"]].format(sup=w.get("late_supplier", "")) + \
            " Hard to know what really matters."
        turns = [(an, "How is the quarter going operationally?"), (who["name"], hint)]
        if kp:
            turns += [(an, f"Who signs off changes to the core systems?"),
                      (who["name"], f"{ppl['key']['name']} does; in practice nobody else has the access or the know-how.")]
    elif q == "Q3":
        who = ppl["coo"]
        turns = [(an, "Anything we should know about the team?")]
        if kp:
            turns += [(who["name"], f"{ppl['key']['name']} has been approached by a competitor. Their notice period is "
                                    f"four weeks."),
                      (an, "What would losing them cost?"),
                      (who["name"], f"Our HR team estimates an unplanned departure at about ${kp['exposure_k']}k "
                                    f"in replacement cost and delays.")]
        else:
            turns += [(who["name"], "Nothing unusual.")]
    else:
        who = ppl["cfo"]
        turns = [(an, "How do you see next year?"),
                 (who["name"], "Cautiously positive. The plan assumes we keep the current trajectory.")]
    A(f"{q} call - {who['name']}", "vtt", q, "call", text=DR._vtt(turns))

    # e-mails
    def mail(subject, frm, to, body, fact=None):
        A(f"{q} email - {subject}", "eml", q, "email",
          eml={"From": frm, "To": to, "Subject": subject, "Date": w["received"][q], "Body": body})

    team = f"{code.lower()}-team@example.com"
    cc = risk(w, "customer_concentration")
    if cc and q == "Q2":
        subs = [a for a in w["accounts"] if a["id"] in cc["subs"]]
        mail("Group procurement", f"procurement@{cc['entity'].split()[0].lower()}.example.com", team,
             f"Dear {w['client']} team,\n\nFrom next quarter {cc['entity']} group procurement will negotiate the "
             f"renewals for {', '.join(a['name'] for a in subs)} together, as one group contract.\n\nRegards,\n"
             f"Group Procurement, {cc['entity']}")
    ct = risk(w, "contract_termination")
    if ct and q == "Q3":
        mail("Partner portfolio review", f"accounts@{ct['entity'].split()[0].lower()}.example.com", team,
             f"Hello,\n\n{ct['entity']} is reviewing its partner portfolio and will confirm its plans for next year "
             f"within the quarter.\n\nKind regards,\n{ct['entity']}")
    co = risk(w, "compliance")
    if co and q == "Q3":
        mail(f"Licence renewal {co['city']}", f"{ppl['coo']['first'].lower()}@example.com", team,
             f"The installer licence for {co['city']} expires next quarter. The renewal application has not been "
             f"submitted yet; {co['city']} brings in about ${co['exposure_k']}k of revenue a year.")
    pn = decoy(w, "price_notice_capped")
    if pn and q == "Q2":
        mail("Price notice", f"billing@{pn['entity'].split()[0].lower()}.example.com", team,
             f"Please note a price increase of {pn['notice_pct']}% from next quarter.\n\n{pn['entity']}")
    if pn and q == "Q3":
        mail("Price increase confirmed", f"billing@{pn['entity'].split()[0].lower()}.example.com", team,
             f"Following your note on clause 7.2, we confirm the increase is limited to {pn['cap_pct']}% this year."
             f"\n\n{pn['entity']}")
    ld = decoy(w, "lawsuit_dismissed")
    if ld and q == "Q3":
        mail(f"Claim by {ld['entity']}", "counsel@example.com", team,
             f"The claim by {ld['entity']} was dismissed with no costs awarded, and the time to appeal has expired. "
             f"The matter is closed.")
    er = decoy(w, "exec_replaced")
    if er and q == "Q1":
        mail("Leadership change", f"{ppl['ceo']['first'].lower()}@example.com", team,
             f"{er['entity']} ({er['role']}) has resigned. A successor is being appointed.")
    return out


# a weak, true hint about the driver, mixed with the herring and a distractor (a manager's anecdote)
HINTS = {"connector": "the price uplifts, how busy the account managers are, and support says customers on the "
                      "older connector raise the most tickets.",
         "onboarding": "the price uplifts, the older connector, and some customers took months to go live.",
         "late": "overtime, agency staff, and {sup} has been patchy on deliveries.",
         "downtime": "overtime, late freight, and some lines stop more often than they should.",
         "installers": "marketing, permits, and where we have more installers signed up the city teams sound happier.",
         "permit": "marketing, installers, and a few city teams complain about how long permits take."}


def _fillers(W: Dict[str, Any]) -> Dict[Tuple[str, str], str]:
    """Filler supplier stems (taken from the end of the name pool so they never collide with world entities)."""
    import names5 as N5
    stems = list(N5.load()["company_stems"])[-60:]
    out, i = {}, 0
    for pid in W["projects"]:
        for word in ("Cleaning Services", "Print", "Travel", "Renewables", "Heating", "Electrical"):
            out[(pid, word)] = stems[i]
            i += 1
    return out


def plan(W: Dict[str, Any]) -> List[DR.Doc]:
    W = dict(W)
    W["_filler"] = _fillers(W)
    docs: List[DR.Doc] = []
    for w in W["projects"].values():
        docs += project_docs(W, w)
    return docs


def write(docs: List[DR.Doc], out: str) -> Dict[str, int]:
    """Round 3's writers, then Word / Excel metadata dates set to the release date (the shared writers stamp
    every file 1 Jan 2026; a memory that dates documents from metadata must see the real release date)."""
    import datetime as dt
    st = DR.write_docs(docs, out)
    for d in docs:
        p = os.path.join(out, d.corpus, d.path)
        when = dt.datetime.fromisoformat(d.received + "T12:00:00")
        if d.fmt == "docx":
            import docx
            x = docx.Document(p)
            x.core_properties.created = when
            x.core_properties.modified = when
            x.save(p)
        elif d.fmt == "xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(p)
            wb.properties.created = when
            wb.properties.modified = when
            wb.save(p)
        else:
            continue
        ts = dt.datetime.fromisoformat(d.received + "T12:00:00+00:00").timestamp()
        os.utime(p, (ts, ts))
    return st


def manifest(docs: List[DR.Doc]) -> List[Dict[str, Any]]:
    return [{"project": d.corpus, "path": d.path, "fmt": d.fmt, "received": d.received, "batch": d.batch,
             "kind": d.kind} for d in docs]


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args(argv)
    docs = plan(W5.load())
    st = write(docs, a.out)
    if a.manifest:
        with open(a.manifest, "w", encoding="utf-8") as f:
            json.dump(manifest(docs), f, indent=0)
    print(f"wrote {st['files']} files under {a.out}")


if __name__ == "__main__":
    main()
