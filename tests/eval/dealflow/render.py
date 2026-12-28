"""Render the deal-flow corpus FROM the world (honesty rule 1: documents second).

    docs = plan(world, spec)                 # every document, its date, format, text and the facts it states
    write_corpus(docs, out_dir, prose_dir)   # files on disk (prose from prose_dir when verified, else template)

Each `Doc` records the world facts it states (`facts`: (deal, field, value) triples) so tests can audit
that every gold fact has at least one carrier and that no document states a false fact except the
planned CRM contradictions (world.noise.contradictions). Documents meant to be LLM-written carry a
`sheet` (the only facts the writer may use) and a templated fallback `text`; prose.py fills them.
Noise follows spec.yaml `noise:` at fixed rates, from a seeded RNG — the same world renders the same plan.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import os
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import lexicon as L
from .world import STAGES, firm_name_at, firm_of, iso, pdate

STAGE_LABEL = {"screened": "Screening", "nda": "NDA signed", "mgmt_meeting": "Management meeting",
               "ioi": "IOI submitted", "ic": "Investment Committee"}
CRM_STAGE = {"screened": "Screening", "nda": "NDA", "mgmt_meeting": "Management Mtg", "ioi": "IOI", "ic": "IC"}
CRM_STATUS = {"passed": "Passed", "lost": "Lost", "won": "Won", "seller_withdrew": "Withdrawn",
              "active": "Active", "Active": "Active"}
OUTCOME_WORD = {"passed": "passed", "lost": "lost", "won": "signed", "seller_withdrew": "withdrawn by the seller"}


@dataclass
class Doc:
    id: str
    kind: str
    path: str                      # relative path inside the corpus
    date: str
    fmt: str                       # eml | txt | md | docx | pdf | csv | xlsx | ics
    text: str = ""                 # templated text (final text for non-prose docs)
    facts: List[Tuple[str, str, Any]] = field(default_factory=list)
    sheet: Optional[Dict[str, Any]] = None      # prose request (None = templated only)
    rows: Optional[List[List[Any]]] = None      # tabular docs (csv / xlsx)
    meta: Dict[str, Any] = field(default_factory=dict)

    def prose_file(self) -> str:
        """Cache file name for this doc's prose: changes whenever its sheet changes (stale prose is never used)."""
        import json
        h = hashlib.sha256(json.dumps(self.sheet, sort_keys=True, default=str).encode()).hexdigest()[:10]
        return f"{self.id}.{h}.txt"


def _rng(*parts: Any) -> random.Random:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return random.Random(int(h[:16], 16))


NO_ARTICLE = {"Texas", "California", "Florida"}


def where(region: str) -> str:
    if region == "national":
        return "the US, with a national footprint"
    return region if region in NO_ARTICLE else f"the {region}"


PROC = {"bilateral": "bilateral process", "carve-out sale": "carve-out sale process"}


def proc(p: str) -> str:
    return PROC.get(p, p)


def money(m: float) -> str:
    return f"${m:,.1f}M" if m < 100 else f"${m:,.0f}M"


class Ctx:
    """World lookups + noisy mention helpers."""

    def __init__(self, world: Dict[str, Any], spec: Dict[str, Any]):
        self.w, self.spec, self.N = world, spec, spec["noise"]
        self.deal = {d["id"]: d for d in world["deals"]}
        self.banker = {b["id"]: b for b in world["bankers"]}
        self.firm = {f["id"]: f for f in world["firms"]}
        self.team = {t["id"]: t for t in world["team"]}
        self.fund = world["fund"]

    # firms
    def firm_name(self, fid: str, day: str, rng: Optional[random.Random] = None, bid: Optional[str] = None) -> str:
        """Firm name as of `day`; after a rename/merger some documents still use the old name."""
        f = self.firm[fid]
        cur = firm_name_at(f, day)["name"]
        if rng is not None and rng.random() < self.N["old_firm_name_rate"]:
            if len(f["names"]) > 1 and day >= f["names"][1]["from"]:
                return f["names"][0]["name"]
            if bid:
                st = [s for s in self.banker[bid]["stints"] if s["from"] <= day]
                if st and st[-1]["how"] == "merger" and len(st) >= 2:
                    return firm_name_at(self.firm[st[-2]["firm"]], st[-2]["from"])["name"]
        return cur

    def firm_domain(self, fid: str, day: str) -> str:
        return firm_name_at(self.firm[fid], day)["domain"]

    def banker_firm(self, bid: str, day: str) -> str:
        return firm_of(self.banker[bid], day) or self.banker[bid]["stints"][-1]["firm"]

    def banker_email(self, bid: str, day: str) -> str:
        b = self.banker[bid]
        return f"{b['first'][0].lower()}{b['last'].lower()}@{self.firm_domain(self.banker_firm(bid, day), day)}"

    # people
    def typo(self, s: str, rng: random.Random) -> str:
        if len(s) < 5:
            return s
        i = rng.randint(1, len(s) - 3)
        return s[:i] + s[i + 1] + s[i] + s[i + 2:]

    def bname(self, bid: str, rng: random.Random, formal: bool = False) -> str:
        """A banker mention: full name, nickname, initial or (rarely) a misspelt surname."""
        b = self.banker[bid]
        last = b["last"]
        if not formal and rng.random() < self.N["typo_rate"]:
            last = self.typo(last, rng)
        if formal or rng.random() >= self.N["nickname_rate"]:
            return f"{b['first']} {last}"
        opts = [f"{n} {last}" for n in b["nicknames"]] + [f"{b['first'][0]}. {last}"]
        return rng.choice(opts)

    def bfirst(self, bid: str, rng: random.Random) -> str:
        b = self.banker[bid]
        return rng.choice(b["nicknames"]) if b["nicknames"] and rng.random() < 0.6 else b["first"]

    def tname(self, tid: str) -> str:
        return self.team[tid]["name"]

    def tfirst(self, tid: str) -> str:
        return self.team[tid]["first"]

    def temail(self, tid: str) -> str:
        return self.team[tid]["email"]


# ── document builders ───────────────────────────────────────────────────────────────────────────
def _hdr(frm: str, to: str, subject: str, day: str, cc: str = "", hour: int = 9) -> str:
    d = pdate(day)
    h = f"From: {frm}\nTo: {to}\n"
    if cc:
        h += f"Cc: {cc}\n"
    return h + f"Date: {d.strftime('%a, %d %b %Y')} {hour:02d}:{int(hashlib.md5(subject.encode()).hexdigest(), 16) % 50 + 5:02d}:00 -0500\nSubject: {subject}\n"


def deal_facts(d: Dict[str, Any], *fields: str) -> List[Tuple[str, str, Any]]:
    out = []
    for f in fields:
        if f == "bankers":
            out += [(d["id"], "banker", b) for b in d["bankers"]]
        elif f == "firms":
            out += [(d["id"], "firm", x) for x in d["firms"]]
        elif f == "sector":
            out.append((d["id"], "subsector", d["subsector"]))
        elif f == "financials":
            out += [(d["id"], "ebitda_m", d["ebitda_m"]), (d["id"], "revenue_m", d["revenue_m"])]
        else:
            out.append((d["id"], f, d[f]))
    return out


def banker_email_doc(c: Ctx, d: Dict[str, Any], has_teaser: bool) -> List[Doc]:
    rng = _rng("email", d["id"])
    b1 = d["bankers"][0]
    day = d["received"]
    fid = c.banker_firm(b1, day)
    firm = c.firm_name(fid, day, rng, b1)
    lead = d["lead"]
    others = d["bankers"][1:]
    co = ""
    if others:
        ob = others[0]
        ofid = c.banker_firm(ob, day)
        co = (f"I'm running this one together with my colleague {c.bname(ob, rng, True)}."
              if ofid == fid else
              f"We are co-advising alongside {c.bname(ob, rng, True)} at {c.firm_name(ofid, day, rng, ob)}.")
    attach = "The teaser is attached." if has_teaser else "Happy to send the teaser once you confirm interest."
    named = rng.random() < 0.25
    who = f"{d['company']} ({d['codename']})" if named else d["codename"]
    body_lines = [
        f"Hi {c.tfirst(lead)},", "",
        f"Hope all is well. We've been engaged on {who}, {d['descriptor']} based in {where(d['region'])}.",
        f"The business generated about {money(d['revenue_m'])} of revenue and {money(d['ebitda_m'])} of adjusted EBITDA "
        f"over the last twelve months. We're running a {proc(d['process'])}, with first-round bids expected in about six weeks.",
    ]
    if co:
        body_lines.append(co)
    body_lines += [attach, "", "Let me know if you'd like to set up a call.", "", "Best,",
                   c.bname(b1, rng, True), firm, c.banker_email(b1, day)]
    body = "\n".join(body_lines)
    subject = f"{d['codename']} - {d['descriptor'].split(' ', 1)[1][:60]} - teaser"
    to = c.temail(lead)
    cc = ", ".join(c.banker_email(x, day) for x in others)
    facts = deal_facts(d, "bankers", "firms", "sector", "received", "financials", "codename")
    if named:
        facts.append((d["id"], "company", d["company"]))
    sheet = None
    if rng.random() < c.spec["prose"]["banker_email_prose_rate"]:
        sheet = {"kind": "banker_email", "deal": d["id"],
                 "instructions": "Write the body of an inbound email from a sell-side banker to a private equity "
                                 "investor introducing a sale process. 80-160 words, the banker's own voice "
                                 "(vary formality). Sign off with the signature lines exactly as given.",
                 "facts": {"recipient_first_name": c.tfirst(lead), "project": d["codename"],
                           "company_name": d["company"] if named else None, "business": d["descriptor"],
                           "region": d["region"], "ltm_revenue": money(d["revenue_m"]),
                           "ltm_adj_ebitda": money(d["ebitda_m"]), "process": proc(d["process"]),
                           "co_advisor_sentence": co or None, "teaser": attach,
                           "signature": [c.bname(b1, rng, True), firm, c.banker_email(b1, day)]},
                 "must": [d["codename"], c.banker[b1]["last"]] + ([d["company"]] if named else []),
                 "deals": [d["id"]], "reasons": [],
                 "numbers": [d["revenue_m"], d["ebitda_m"]]}
    docs = []
    fmt = "eml" if rng.random() < c.N["eml_rate"] else "txt"
    head = _hdr(f"{c.bname(b1, rng, True)} <{c.banker_email(b1, day)}>", to, subject, day, cc)
    r = rng.random()
    if r < c.N["forward_rate"]:
        # saved as an internal forward from the lead to the deal team, with the original quoted
        team = [t for t in d["team"] if t != lead]
        fwd_to = ", ".join(c.temail(t) for t in team) or c.temail(lead)
        nick = c.bfirst(b1, rng)
        note = rng.choice([f"{d['sector']} one from {nick} - worth a look?", f"FYI - new one from {firm}.",
                           f"Passing along. {nick} says the process kicks off soon.", "Thoughts?"])
        text = (_hdr(c.temail(lead), fwd_to, f"FW: {subject}", day, hour=11) + "\n" + note + "\n\n"
                + "-----Original Message-----\n" + head + "\n" + "{BODY}")
        docs.append(Doc(f"{d['id']}-email", "banker_email", f"inbox/{day}_FW_{d['codename'].replace(' ', '_')}.{fmt}",
                        day, fmt, text.replace("{BODY}", body), facts, sheet, meta={"wrap": text}))
    else:
        text = head + "\n{BODY}"
        docs.append(Doc(f"{d['id']}-email", "banker_email", f"inbox/{day}_{d['codename'].replace(' ', '_')}.{fmt}",
                        day, fmt, text.replace("{BODY}", body), facts, sheet, meta={"wrap": text}))
    if rng.random() < c.N["reply_chain_rate"] and "nda" in d["stages"]:
        fu_day = d["stages"]["nda"]
        fu = (f"Hi {c.tfirst(lead)},\n\nFollowing up on {d['codename']} - glad to have your NDA back. "
              f"The CIM and data room access are on their way. Let me know when you'd like to speak with management.\n\n"
              f"{c.bfirst(b1, rng)}\n")
        quoted = "\n".join("> " + ln for ln in body.splitlines())
        orig = f"On {pdate(day).strftime('%b %d, %Y')}, {c.bname(b1, rng, True)} wrote:\n{quoted}"
        txt = _hdr(f"{c.bname(b1, rng, True)} <{c.banker_email(b1, fu_day)}>", to, f"RE: {subject}", fu_day) \
            + "\n" + fu + "\n" + orig + "\n"
        docs.append(Doc(f"{d['id']}-followup", "banker_followup",
                        f"inbox/{fu_day}_RE_{d['codename'].replace(' ', '_')}.{'eml' if fmt == 'eml' else 'txt'}",
                        fu_day, fmt, txt, [(d["id"], "banker", b1), (d["id"], "nda", fu_day), (d["id"], "codename", d["codename"])]))
    return docs


def teaser_doc(c: Ctx, d: Dict[str, Any], dup: bool) -> List[Doc]:
    rng = _rng("teaser", d["id"])
    day = d["received"]
    fid = d["firms"][0]
    firm = c.firm_name(fid, day)
    named = rng.random() < c.N["teaser_named_rate"] or bool(d["reshow_of"])
    title = d["company"] if named else d["codename"]
    margin = d["ebitda_m"] / d["revenue_m"] * 100
    lines = [f"{title.upper()}", "Confidential Investment Opportunity", f"Prepared by {firm}", "",
             "Business overview",
             f"{d['company'] if named else 'The Company'} is {d['descriptor']} headquartered in {where(d['region'])}.",
             f"Sector: {d['sector']} - {d['subsector']}", "",
             "Key financials (LTM, $M)",
             f"Revenue: {d['revenue_m']:,.1f}", f"Adjusted EBITDA: {d['ebitda_m']:,.1f}",
             f"Adjusted EBITDA margin: {margin:.0f}%", "",
             "Transaction", f"{firm} has been retained to explore a sale of the Company through a {proc(d['process'])}.",
             "Contacts: " + "; ".join(f"{c.bname(b, rng, True)} ({c.banker_email(b, day)})" for b in d["bankers"]),
             "", "This document is confidential and has been prepared solely for prospective investors."]
    facts = deal_facts(d, "sector", "financials", "firms", "codename" if not named else "company", "bankers")
    fmt = "pdf" if rng.random() < 0.6 else "docx"
    base = f"teasers/{d['codename'].replace(' ', '_')}_teaser" if not named else \
        f"teasers/{d['company'].replace(' ', '_')}_teaser_{day[:4]}"
    out = [Doc(f"{d['id']}-teaser", "teaser", f"{base}.{fmt}", day, fmt, "\n".join(lines), facts)]
    if dup:
        f2 = "docx" if fmt == "pdf" else "pdf"
        p2 = rng.choice([f"{base} (1).{fmt}", f"{base}.{f2}", f"inbox/attachments/{os.path.basename(base)}.{f2}"])
        out.append(Doc(f"{d['id']}-teaser-dup", "teaser", p2, day, p2.rsplit('.', 1)[1], "\n".join(lines), facts))
    return out


def pass_email_doc(c: Ctx, d: Dict[str, Any]) -> Optional[Doc]:
    rng = _rng("pass", d["id"])
    if d["outcome"] != "passed" or d["via"] != "email" or rng.random() >= c.N["pass_email_rate"]:
        return None
    day = d["decision_date"]
    b1 = d["bankers"][0]
    lead = d["lead"]
    vague = not d["reasons"] or rng.random() < c.N["pass_email_vague_rate"]
    reasons = [] if vague else d["reasons"][: rng.choice([1, 2, 3])]
    phr = [rng.choice(L.REASONS[k][1]) for k in reasons]
    if vague:
        why = rng.choice(["After further review, we've decided not to move forward at this time.",
                          "We've taken a close look and it isn't one for us right now.",
                          "Unfortunately we're going to step back from the process."])
    else:
        why = "After discussing with the team, we're going to pass. The main issue" + \
              (" is " if len(phr) == 1 else "s are ") + ", ".join(phr[:-1]) + (" and " if len(phr) > 1 else "") + phr[-1] + "."
    body = (f"Hi {c.bfirst(b1, rng)},\n\nThanks for thinking of us on {d['codename']}. {why} "
            f"We appreciate the look and would be glad to see other opportunities in {d['sector'].lower()}.\n\n"
            f"Best,\n{c.tname(lead)}\n{c.fund['name']}\n")
    head = _hdr(c.temail(lead), c.banker_email(b1, day), f"RE: {d['codename']}", day, hour=16)
    facts = [(d["id"], "outcome", "passed"), (d["id"], "decision_date", day), (d["id"], "banker", b1),
             (d["id"], "codename", d["codename"])] + [(d["id"], "reason", k) for k in reasons]
    sheet = None
    if rng.random() < c.spec["prose"]["pass_email_prose_rate"]:
        sheet = {"kind": "pass_email", "deal": d["id"],
                 "instructions": "Write the body of a short, polite email from a private equity investor declining "
                                 "a deal to the banker who sent it. 50-110 words. " +
                                 ("Do NOT give any specific reason; keep it vague." if vague else
                                  "Give exactly the listed reasons (paraphrase freely) and no other reason or concern."),
                 "facts": {"banker_first_name": c.bfirst(b1, rng), "project": d["codename"],
                           "sector": d["sector"].lower(), "reasons_to_state": phr,
                           "sign_off": [c.tname(lead), c.fund["name"]]},
                 "must": [d["codename"]], "deals": [d["id"]], "reasons": reasons, "vague": vague, "numbers": []}
    fmt = "eml" if rng.random() < c.N["eml_rate"] else "txt"
    return Doc(f"{d['id']}-pass", "pass_email", f"sent/{day}_RE_{d['codename'].replace(' ', '_')}.{fmt}", day, fmt,
               head + "\n" + body, facts, sheet, meta={"wrap": head + "\n{BODY}"})


def ic_memo_doc(c: Ctx, d: Dict[str, Any]) -> Doc:
    rng = _rng("ic", d["id"])
    day = d["stages"]["ic"]
    risks = list(d["reasons"]) if d["outcome"] == "passed" else []
    extra = [k for k in L.PASS_REASONS if k not in risks and k not in ("size_small", "size_large", "mandate_fit")]
    mitigated = rng.sample(extra, 1 if risks else 2)
    bank = "; ".join(f"{c.bname(b, rng, True)} ({c.firm_name(c.banker_firm(b, day), day)})" for b in d["bankers"])
    team = ", ".join(c.tname(t) for t in d["team"])
    lines = [f"INVESTMENT COMMITTEE MEMORANDUM - {d['codename']} ({d['company']})", f"Date: {day}",
             f"Deal team: {team}", f"Source: {bank}", f"Process: {d['process']}", "",
             "1. The company", f"{d['company']} is {d['descriptor']} ({d['sector']} / {d['subsector']}), "
             f"region: {d['region']}.", "",
             "2. Financials (LTM)", f"Revenue {money(d['revenue_m'])}; adjusted EBITDA {money(d['ebitda_m'])}.",
             f"Banker price guidance: about {money(d['ev_guidance_m'])} enterprise value. "
             f"Our IOI: {money(d['ioi_value_m'])}." if d.get("ioi_value_m") else "", "",
             "3. Key risks"] + [f"- {L.REASON_LABEL[k]} (open)" for k in risks] + \
            [f"- {L.REASON_LABEL[k]} (diligenced; mitigated)" for k in mitigated] + \
            ["", "4. Competitive dynamics",
             ("Known other bidders: " + ", ".join(d["competitors"]) + ".") if d["competitors"] else "Other bidders not disclosed.",
             "", "5. Recommendation", "The deal team recommends approval to submit a final bid, subject to the risks above."]
    facts = deal_facts(d, "company", "codename", "bankers", "sector", "financials", "ev_guidance_m") + \
        [(d["id"], "ic", day)] + [(d["id"], "competitor", x) for x in d["competitors"]] + \
        [(d["id"], "risk", k) for k in risks + mitigated]
    sheet = {"kind": "ic_memo", "deal": d["id"],
             "instructions": "Write an investment committee memo for a private equity fund, 350-600 words, in "
                             "sections (Company, Financials, Investment thesis, Key risks, Competitive dynamics, "
                             "Recommendation). Use ONLY the facts given; describe open risks and mitigated risks "
                             "exactly as listed (no other risks), and do not state any outcome.",
             "facts": {"project": d["codename"], "company": d["company"], "date": day, "deal_team": team,
                       "source_bankers": bank, "business": d["descriptor"], "sector": f"{d['sector']} / {d['subsector']}",
                       "region": d["region"], "process": d["process"], "ltm_revenue": money(d["revenue_m"]),
                       "ltm_adj_ebitda": money(d["ebitda_m"]), "banker_ev_guidance": money(d["ev_guidance_m"]),
                       "our_ioi": money(d["ioi_value_m"]) if d.get("ioi_value_m") else None,
                       "open_risks": [L.REASON_LABEL[k] for k in risks],
                       "mitigated_risks": [L.REASON_LABEL[k] for k in mitigated],
                       "other_bidders": d["competitors"]},
             "must": [d["codename"], d["company"]] + [c.banker[b]["last"] for b in d["bankers"]] + list(d["competitors"]),
             "deals": [d["id"]], "reasons": risks + mitigated,
             "numbers": [d["revenue_m"], d["ebitda_m"], d["ev_guidance_m"]] + ([d["ioi_value_m"]] if d.get("ioi_value_m") else [])}
    fmt = "docx" if rng.random() < 0.6 else "pdf"
    return Doc(f"{d['id']}-ic", "ic_memo", f"ic_memos/IC_memo_{d['codename'].replace(' ', '_')}_{day}.{fmt}", day, fmt,
               "\n".join(x for x in lines if x is not None), facts, sheet)


def calendar_doc(c: Ctx, d: Dict[str, Any]) -> Optional[Doc]:
    rng = _rng("cal", d["id"])
    if "mgmt_meeting" not in d["stages"] or rng.random() >= c.N["calendar_rate"]:
        return None
    day = d["stages"]["mgmt_meeting"]
    b1 = d["bankers"][0]
    att = [c.tname(t) for t in d["team"]] + [c.bname(b1, rng, True)]
    firm = c.firm_name(c.banker_firm(b1, day), day, rng, b1)
    ymd = day.replace("-", "")
    text = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//fund calendar export//EN\nBEGIN:VEVENT\n"
            f"UID:{d['id'].lower()}-mm@{c.fund['domain']}\nDTSTART:{ymd}T140000Z\nDTEND:{ymd}T160000Z\n"
            f"SUMMARY:{d['codename']} - management presentation ({firm})\n"
            f"DESCRIPTION:Management meeting for {d['codename']}. Attendees: {'; '.join(att)}.\n"
            "END:VEVENT\nEND:VCALENDAR\n")
    return Doc(f"{d['id']}-cal", "calendar", f"calendar/{day}_{d['codename'].replace(' ', '_')}_mgmt.ics", day, "ics",
               text, [(d["id"], "mgmt_meeting", day), (d["id"], "banker", b1), (d["id"], "codename", d["codename"])])


# ── weekly pipeline notes ───────────────────────────────────────────────────────────────────────
def notes_docs(c: Ctx, carriers: Dict[str, set]) -> List[Doc]:
    """One note per Monday meeting covering events since the previous meeting."""
    w = c.w
    start, end = pdate(w["period"]["start"]), pdate(w["period"]["end"])
    mondays = []
    d0 = start + dt.timedelta(days=(7 - start.weekday()) % 7)
    while d0 <= end + dt.timedelta(days=7):
        mondays.append(d0)
        d0 += dt.timedelta(days=7)
    rng = _rng("notes-skip")
    skip = set(rng.sample(range(2, len(mondays) - 2), c.N["notes_skip_weeks"]))
    meetings = [m for i, m in enumerate(mondays) if i not in skip]
    events: List[Tuple[str, str, Dict[str, Any], str]] = []   # (date, type, deal, stage)
    for d in w["deals"]:
        events.append((d["received"], "arrival", d, "screened"))
        for s in STAGES[1:]:
            if s in d["stages"]:
                events.append((d["stages"][s], "stage", d, s))
        if d["decision_date"]:
            events.append((d["decision_date"], "decision", d, d["stage_reached"]))
    docs = []
    prev = iso(start - dt.timedelta(days=1))
    for m in meetings:
        mday = iso(m)
        items = [e for e in events if prev <= e[0] < mday]
        prev = mday
        r = _rng("notes", mday)
        keep = []
        for e in items:
            day, typ, d, st = e
            forced = d["id"] in carriers.get(typ, set())
            rate = {"arrival": c.N["notes_arrival_rate"], "stage": c.N["notes_stage_rate"],
                    "decision": c.N["notes_decision_rate"]}[typ]
            if forced or r.random() < rate:
                keep.append(e)
        if not keep and r.random() < 0.5:
            continue
        docs.append(_note(c, mday, keep, r))
    return docs


def _note(c: Ctx, mday: str, items: List[Tuple[str, str, Dict[str, Any], str]], r: random.Random) -> Doc:
    attendees = sorted({c.tname(t) for t in r.sample(list(c.team), r.randint(5, 9))})
    lines = [f"Pipeline meeting - {pdate(mday).strftime('%B %d, %Y')}", f"Attendees: {', '.join(attendees)}", ""]
    facts: List[Tuple[str, str, Any]] = []
    sheet_items = []
    reasons_all: List[str] = []
    must: List[str] = []
    nums: List[float] = []
    for day, typ, d, st in items:
        b1 = d["bankers"][0]
        bref = c.bname(b1, r)
        fref = c.firm_name(c.banker_firm(b1, day), day, r, b1)
        if typ == "arrival":
            via = {"email": "", "phone": " (came in by phone)", "conference": " (met at a conference)"}[d["via"]]
            extra = ""
            if d["reshow_of"]:
                o = c.deal[d["reshow_of"]]
                extra = f" This is {d['company']} again - we saw it as {o['codename']} in {o['received'][:4]}."
                facts += [(d["id"], "company", d["company"]), (d["id"], "reshow_of", o["id"])]
            co, cref = "", None
            if len(d["bankers"]) > 1:
                cref = c.bname(d["bankers"][1], r)
                co = f" with {cref}"
            s = (f"NEW: {d['codename']} - {d['descriptor']}, {money(d['ebitda_m'])} EBITDA, from {bref} at {fref}{co}"
                 f"{via}.{extra} Lead: {c.team[d['lead']]['initials']}.")
            facts += [(d["id"], "banker", b) for b in d["bankers"]] + [(d["id"], "subsector", d["subsector"]),
                                                                       (d["id"], "received", d["received"]),
                                                                       (d["id"], "ebitda_m", d["ebitda_m"])]
            nums.append(d["ebitda_m"])
            sheet_items.append({"type": "new deal", "project": d["codename"], "business": d["descriptor"],
                                "ebitda": money(d["ebitda_m"]), "source_banker": bref, "banker_firm": fref,
                                "co_source": cref,
                                "arrived_via": d["via"], "deal_lead_initials": c.team[d["lead"]]["initials"],
                                "same_company_as_earlier": extra.strip() or None})
            if d["reshow_of"]:
                must.append(d["company"])
            must += [bref.split()[-1]] + ([cref.split()[-1]] if cref else [])
        elif typ == "stage":
            s = f"{d['codename']}: moved to {STAGE_LABEL[st]} ({day})."
            facts.append((d["id"], st, day))
            sheet_items.append({"type": "stage change", "project": d["codename"], "new_stage": STAGE_LABEL[st],
                                "date": day})
        else:
            oc = d["outcome"]
            if oc == "passed":
                rs = d["reasons"]
                why = ("; reason not recorded" if not rs else
                       ": " + ", ".join(r.choice(L.REASONS[k][1]) for k in rs))
                s = f"{d['codename']} ({bref}): PASS at {STAGE_LABEL[st].lower()}{why}."
                must.append(bref.split()[-1])
                reasons_all += rs
                facts += [(d["id"], "outcome", "passed")] + [(d["id"], "reason", k) for k in rs]
                sheet_items.append({"type": "decision", "project": d["codename"], "source_banker": bref,
                                    "decision": f"we passed at {STAGE_LABEL[st].lower()}",
                                    "reasons_in_own_words": [r.choice(L.REASONS[k][1]) for k in rs] or "no reason recorded"})
            elif oc == "lost":
                s = (f"{d['codename']}: lost - {d['winner']} won"
                     f"{' (strategic buyer)' if d['reasons'] == ['lost_strategic'] else ' on price'}.")
                reasons_all += d["reasons"]
                facts += [(d["id"], "outcome", "lost"), (d["id"], "winner", d["winner"])] + \
                         [(d["id"], "reason", k) for k in d["reasons"]]
                must.append(d["winner"])
                sheet_items.append({"type": "decision", "project": d["codename"], "decision": "we lost the deal",
                                    "winner": d["winner"], "why": L.REASON_LABEL[d["reasons"][0]]})
            elif oc == "won":
                s = f"{d['codename']}: SIGNED - {d['company']} - exclusivity granted, IC approved."
                facts += [(d["id"], "outcome", "won"), (d["id"], "company", d["company"])]
                must.append(d["company"])
                sheet_items.append({"type": "decision", "project": d["codename"], "company": d["company"],
                                    "decision": "we won: exclusivity granted and IC approved"})
            else:
                s = f"{d['codename']}: seller pulled the process."
                reasons_all.append("seller_withdrew")
                facts += [(d["id"], "outcome", "seller_withdrew"), (d["id"], "reason", "seller_withdrew")]
                sheet_items.append({"type": "decision", "project": d["codename"], "decision": "the seller withdrew / pulled the process"})
            facts.append((d["id"], "decision_date", day))
        lines.append("- " + s)
        must.append(d["codename"])
    if not items:
        lines.append("- No changes to the pipeline this week.")
    text = "\n".join(lines)
    sheet = None
    if items:
        sheet = {"kind": "weekly_notes", "deals": sorted({i[2]["id"] for i in items}),
                 "instructions": "Write the internal minutes of a private equity fund's weekly pipeline meeting. "
                                 "Start with the title line and the attendees line exactly as given. Cover EVERY "
                                 "item, one short paragraph or bullet each, in the terse voice of an associate "
                                 "taking notes (abbreviations fine; vary the wording from item to item). State each project's name "
                                 "exactly; give each pass reason in your own words (all of them, no other reasons, risks "
                                 "or opinions); do not invent "
                                 "numbers, names, dates or next steps beyond what is given.",
                 "facts": {"title": lines[0], "attendees_line": lines[1], "items": sheet_items},
                 "must": sorted(set(must)), "reasons": sorted(set(reasons_all)), "numbers": nums}
    fmt = "docx" if r.random() < 0.5 else "md"
    return Doc(f"notes-{mday}", "weekly_notes", f"pipeline_notes/{mday}_pipeline_meeting.{fmt}", mday, fmt, text,
               facts, sheet)


# ── CRM exports, coverage lists, announcements ──────────────────────────────────────────────────
CRM_COLS = ["Deal Name", "Company", "Sector", "Source Firm", "Source Banker", "Date Received", "Stage", "Status",
            "Pass/Loss Reason", "EV Guidance ($M)", "EBITDA ($M)", "Deal Lead", "Last Modified"]


def crm_docs(c: Ctx) -> List[Doc]:
    w = c.w
    crm, old = w["noise"]["crm"], w["noise"]["crm_old"]
    rng = _rng("crm")
    rows, facts = [], []
    for d in w["deals"]:
        row = crm[d["id"]]
        if not row["present"]:
            continue
        bid = row["banker"]
        b = c.banker[bid]
        bfmt = rng.choice([f"{b['first']} {b['last']}", f"{b['last']}, {b['first']}", f"{b['first'][0]}. {b['last']}"])
        firm = c.firm_name(d["firms"][0], d["received"])
        reason = ""
        if row["status"] in ("passed", "lost", "seller_withdrew"):
            reason = L.REASONS[row["reason"]][0] if row["reason"] else rng.choice(["", "", "Other"])
        comp = d["company"] if rng.random() < 0.75 else ""
        rows.append([d["codename"], comp, row["sector_label"], firm, bfmt, d["received"], CRM_STAGE[row["stage"]],
                     CRM_STATUS[row["status"]], reason, d["ev_guidance_m"], d["ebitda_m"],
                     c.team[d["lead"]]["initials"], row["last_modified"]])
        facts += [(d["id"], "crm_row", True), (d["id"], "codename", d["codename"]),
                  (d["id"], "crm_banker", bid), (d["id"], "crm_sector_label", row["sector_label"])]
        if not row.get("stale"):
            facts.append((d["id"], "outcome", row["status"]))
        if comp:
            facts.append((d["id"], "company", comp))
    snap = c.spec["crm_snapshot"]
    out = [Doc("crm-final-xlsx", "crm_export", f"crm/pipeline_export_{snap}.xlsx", snap, "xlsx", "", facts,
               rows=[CRM_COLS] + rows)]
    orows = [["Deal", "Sector", "Banker Firm", "Received", "Stage", "Status"]]
    for d in w["deals"]:
        o = old.get(d["id"])
        if not o:
            continue
        orows.append([d["codename"], o["sector_label"], c.firm_name(d["firms"][0], d["received"]), d["received"],
                      CRM_STAGE[o["stage"]], CRM_STATUS[o["status"]]])
    od = c.spec["crm_old_snapshot"]
    out.append(Doc("crm-old-csv", "crm_export", f"crm/old_exports/pipeline_{od}.csv", od, "csv", "", [], rows=orows))
    return out


def coverage_docs(c: Ctx) -> List[Doc]:
    out = []
    for day in ("2024-01-08", "2025-09-15"):
        rows = [["Banker", "Title", "Firm", "Coverage", "Email"]]
        for b in sorted(c.w["bankers"], key=lambda x: (c.banker_firm(x["id"], day), x["last"])):
            fid = firm_of(b, day)
            if not fid:
                continue
            rows.append([b["name"], b["title"], firm_name_at(c.firm[fid], day)["name"], ", ".join(b["sectors"]),
                         c.banker_email(b["id"], day)])
        out.append(Doc(f"coverage-{day}", "coverage_list", f"reference/banker_coverage_{day}.xlsx", day, "xlsx", "",
                       [], rows=rows))
    return out


def announcement_docs(c: Ctx) -> List[Doc]:
    out = []
    for m in c.w["moves"]:
        rng = _rng("move", m["banker"])
        if rng.random() >= 0.5:
            continue      # the other half of the moves surface only through new signatures / domains
        b = c.banker[m["banker"]]
        day = m["date"]
        old = firm_name_at(c.firm[m["from_firm"]], iso(pdate(day) - dt.timedelta(days=1)))["name"]
        new = firm_name_at(c.firm[m["to_firm"]], day)["name"]
        body = (f"Dear friends,\n\nAfter several great years at {old}, I'm excited to share that I have joined {new} "
                f"as {b['title']}. My new email is {c.banker_email(b['id'], day)}. I look forward to staying in touch.\n\n"
                f"{b['first']} {b['last']}\n")
        out.append(Doc(f"move-{b['id']}", "announcement", f"inbox/{day}_{b['last']}_new_role.eml", day, "eml",
                       _hdr(f"{b['name']} <{c.banker_email(b['id'], day)}>", "undisclosed-recipients", "Personal news", day)
                       + "\n" + body, [("_banker", b["id"], "move")]))
    for f in c.w["firms"]:
        if len(f["names"]) > 1:
            day = f["names"][1]["from"]
            body = (f"{f['names'][0]['name']} is now {f['names'][1]['name']}. Our people, coverage and commitment "
                    f"to clients are unchanged. Email addresses move to @{f['names'][1]['domain']}.\n")
            out.append(Doc(f"rename-{f['id']}", "announcement", f"inbox/{day}_firm_name_change.eml", day, "eml",
                           _hdr(f"news@{f['names'][1]['domain']}", "undisclosed-recipients",
                                f"{f['names'][0]['name']} is now {f['names'][1]['name']}", day) + "\n" + body, []))
        if f["merged_into"]:
            day = f["merged_into"]["date"]
            acq = c.firm[f["merged_into"]["firm"]]
            body = (f"{acq['current_name']} has completed its combination with {f['names'][0]['name']}. "
                    f"The {f['names'][0]['name']} team joins {acq['current_name']} effective today.\n")
            out.append(Doc(f"merger-{f['id']}", "announcement", f"inbox/{day}_combination_announcement.eml", day, "eml",
                           _hdr(f"news@{firm_name_at(acq, day)['domain']}", "undisclosed-recipients",
                                "Combination completed", day) + "\n" + body, []))
    return out


# ── the plan ────────────────────────────────────────────────────────────────────────────────────
def plan(world: Dict[str, Any], spec: Dict[str, Any]) -> List[Doc]:
    c = Ctx(world, spec)
    N = spec["noise"]
    rng = _rng("plan", world["seed"])
    deals = world["deals"]
    noise = world["noise"]
    mislabelled = {x["deal"] for x in noise["contradictions"] if x["field"] == "sector"}
    docs: List[Doc] = []
    teasered = set()
    for d in deals:
        if d["id"] in mislabelled or rng.random() < N["teaser_rate"]:
            teasered.add(d["id"])
    dup = set(rng.sample(sorted(teasered), N["duplicate_teaser_count"]))
    for d in deals:
        if d["via"] == "email":
            docs += banker_email_doc(c, d, d["id"] in teasered)
        if d["id"] in teasered:
            docs += teaser_doc(c, d, d["id"] in dup)
        p = pass_email_doc(c, d)
        if p:
            docs.append(p)
        if "ic" in d["stages"]:
            docs.append(ic_memo_doc(c, d))
        cal = calendar_doc(c, d)
        if cal:
            docs.append(cal)
    # carriers the notes MUST include (so every gold fact is stated somewhere)
    stated = {}
    for doc in docs:
        for f in doc.facts:
            stated.setdefault((f[0], f[1]), set()).add(str(f[2]))
    crm = noise["crm"]
    contra = {(x["deal"], x["field"]) for x in noise["contradictions"]}
    carriers: Dict[str, set] = {"arrival": set(), "stage": set(), "decision": set()}
    for d in deals:
        i = d["id"]
        if d["via"] != "email" or d["reshow_of"] or (i, "source_banker") in contra:
            carriers["arrival"].add(i)          # phone / conference deals and re-shows only surface in notes
        if d["outcome"] != "active":
            reasons_stated = stated.get((i, "reason"), set())
            crm_ok = crm[i]["present"] and not crm[i].get("stale") and (i, "status") not in contra
            need = (not crm_ok and (i, "outcome") not in stated) or \
                   any(k not in reasons_stated for k in d["reasons"]) or (i, "pass_reason") in contra \
                   or (i, "status") in contra or d["outcome"] in ("lost", "won")
            if need:
                carriers["decision"].add(i)
    docs += notes_docs(c, carriers)
    docs += crm_docs(c)
    docs += coverage_docs(c)
    docs += announcement_docs(c)
    docs.sort(key=lambda x: (x.date, x.path))
    seen = {}
    for doc in docs:      # unique paths
        if doc.path in seen:
            seen[doc.path] += 1
            stem, ext = doc.path.rsplit(".", 1)
            doc.path = f"{stem}_{seen[doc.path]}.{ext}"
        else:
            seen[doc.path] = 1
    return docs


# ── writers ─────────────────────────────────────────────────────────────────────────────────────
def _pdf_bytes(text: str) -> bytes:
    """Minimal multi-page PDF (Helvetica, WinAnsi) — enough for text extraction; no external deps."""
    import textwrap
    lines: List[str] = []
    for ln in text.splitlines():
        lines += textwrap.wrap(ln, 92) or [""]
    pages = [lines[i:i + 54] for i in range(0, max(1, len(lines)), 54)] or [[""]]
    objs: List[bytes] = []

    def esc(s: str) -> str:
        s = s.encode("cp1252", "replace").decode("cp1252")
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    kids = []
    n_pages = len(pages)
    # object numbers: 1 catalog, 2 pages, 3 font, then (page, content) pairs
    for i, pg in enumerate(pages):
        stream = "BT /F1 10 Tf 13 TL 50 790 Td " + " ".join(f"({esc(l)}) Tj T*" for l in pg) + " ET"
        sb = stream.encode("cp1252", "replace")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(sb)).encode() + b" >>\nstream\n" + sb + b"\nendstream")
        kids.append(f"{4 + 2 * i} 0 R")
    head = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {n_pages} >>".encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    allo = head + objs
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offs = []
    for k, o in enumerate(allo, 1):
        offs.append(out.tell())
        out.write(f"{k} 0 obj\n".encode() + o + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(allo) + 1}\n0000000000 65535 f \n".encode())
    for o in offs:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(allo) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def _docx(text: str, path: str) -> None:
    import docx
    doc = docx.Document()
    for i, ln in enumerate(text.splitlines()):
        st = ln.strip()
        if len(st) > 4 and st.startswith("**") and st.endswith("**"):
            doc.add_heading(st.strip("*").strip(), level=2)
            continue
        ln = ln.replace("**", "")
        if i == 0:
            doc.add_heading(ln.lstrip("# "), level=1)
        elif ln.startswith("#"):
            doc.add_heading(ln.lstrip("# "), level=2)
        elif ln.startswith(("- ", "* ")):
            doc.add_paragraph(ln[2:], style="List Bullet")
        else:
            doc.add_paragraph(ln)
    doc.core_properties.author = ""
    doc.save(path)


def _xlsx(rows: List[List[Any]], path: str) -> None:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Export"
    for r in rows:
        ws.append(r)
    wb.save(path)


def final_text(doc: Doc, prose_dir: Optional[str]) -> Tuple[str, bool]:
    """The document's text: verified prose when available, else the template. Returns (text, is_prose)."""
    if doc.sheet and prose_dir:
        p = os.path.join(prose_dir, doc.prose_file())
        if os.path.exists(p):
            body = open(p, encoding="utf-8").read().strip() + "\n"
            wrap = doc.meta.get("wrap")
            return (wrap.replace("{BODY}", body) if wrap else body), True
    return doc.text, False


def write_corpus(docs: List[Doc], out_dir: str, prose_dir: Optional[str] = None) -> Dict[str, int]:
    stats = {"files": 0, "prose": 0}
    for doc in docs:
        p = os.path.join(out_dir, doc.path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if doc.rows is not None:
            if doc.fmt == "xlsx":
                _xlsx(doc.rows, p)
            else:
                with open(p, "w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerows(doc.rows)
        else:
            text, is_prose = final_text(doc, prose_dir)
            stats["prose"] += is_prose
            if doc.fmt == "pdf":
                with open(p, "wb") as f:
                    f.write(_pdf_bytes(text))
            elif doc.fmt == "docx":
                _docx(text, p)
            else:
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
        stats["files"] += 1
    return stats


def main(argv: Optional[List[str]] = None) -> None:
    """python -m tests.eval.dealflow.render --out CORPUS_DIR [--prose-dir DIR] [--ids a,b] [--manifest PATH]

    The manifest (doc id, path, kind, date, prose?, facts) is gold-adjacent: keep it OUTSIDE the corpus folder.
    """
    import argparse
    import json
    from .world import load_spec, load_world
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--prose-dir", default=None)
    ap.add_argument("--ids", default="")
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args(argv)
    docs = plan(load_world(), load_spec())
    if a.ids:
        want = set(a.ids.split(","))
        docs = [d for d in docs if d.id in want]
    st = write_corpus(docs, a.out, a.prose_dir)
    if a.manifest:
        with open(a.manifest, "w", encoding="utf-8") as f:
            json.dump([{"id": d.id, "path": d.path, "kind": d.kind, "date": d.date, "fmt": d.fmt,
                        "prose": bool(d.sheet and a.prose_dir and os.path.exists(os.path.join(a.prose_dir, d.prose_file()))),
                        "facts": d.facts} for d in docs], f, indent=0, default=str)
    print(f"wrote {st['files']} files ({st['prose']} with verified LLM prose) to {a.out}")


if __name__ == "__main__":
    main()
