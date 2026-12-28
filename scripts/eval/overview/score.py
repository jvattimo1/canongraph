"""cg209 - score the served Overview against the invented room's answer key.

    score.py --fake                          a scripted Claude answers FROM THE KEY (with deliberately wrong answers)
    score.py --real --max-calls 40           the engine's own caller (Claude Code headless); refuses without --max-calls
    options: --out PREFIX (writes PREFIX.json and PREFIX.txt)  --work DIR (scratch folder)  --no-inject
    score.py --room-dir DIR --fake|--real ... (cg224) scores a room this script did not generate: DIR/answer_key.json is its key,
             DIR/files/ its files (read, never written); the scripted Claude answers from that key; the run has its own temporary home.

It makes the room (`make_room.py`), creates a project in a temporary CANONGRAPH_HOME, imports the folder
through the engine's own import path (`server.ingest_file`), waits for extraction, builds the Overview
(`build.collect` + `present`) and compares what the page shows with the key.

MATCHING RULES (written down, used by every section)
  figure   a shown number matches when its value x scale (unit "EUR m" -> 1e6, "bn" -> 1e9, "k" -> 1e3, "%" and
           counts -> 1) is within 0.5% of the key's, and, where both state a year, the year is the same. The sign of
           a cost line is ignored.
  name     a shown name matches a key fact when its folded form (case, accents, punctuation and legal-form words
           gmbh/ag/plc/bv/llp ... removed) equals the folded name or one of the key's aliases. Nothing fuzzier.
  text     (deal facts) the folded shown text contains the folded key value or an alias, or the reverse.
  date     a day matches on the ISO day; a quarter ("Q3 2026") matches only a quarter or a month in it, never a
           made-up day.
  per section: shown = rows on the page; right = rows that match a key fact once; wrong = rows that match no key
  fact, or a fact already matched (a duplicate), or a key fact with a different value; neutral = a true fact the
  key marks `tolerated` (in the documents, not required on the page); missing = key facts (not tolerated) with
  no right row. precision = right / (right + wrong); recall = right / (right + missing).
  must-not hits: a shown row or figure that equals a `must_not` entry (listed by id); each is a defect.

A key made for another room (cg224) may also carry: company.others (other companies named), docs {call, agenda, not_calls, older},
files[*].group / older / scenario (any one member of a group is the key document; an older version is wrong if chosen; a scenario is
neither), tile facts with `accept` (another true figure allowed), `currency` and `aliases`, site facts with `country_aliases`, person facts
with `older_roles`, tolerated dates, `kpi` facts (counted on the page, never scored) and must-not sections `anywhere` (a regex that must
not appear on the page), `dates` (an ISO day), `people` (a namesake's role) and names for customers, headcount and vendors.
A last-twelve-months column, and an adjusted, pro-forma or margin line under its own label, are counted, not scored.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)
import make_room as MR  # noqa: E402

LEGAL = frozenset("gmbh ag plc bv nv llp ltd limited se kft ab inc co".split())
TOL = 0.005


# ── matching helpers ──────────────────────────────────────────────────────────────────────

def fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def namekey(s: Any) -> str:
    return " ".join(w for w in fold(s).split() if w not in LEGAL)


def parse_num(s: Any) -> Optional[float]:
    t = str(s if s is not None else "").strip().replace(" ", " ")
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+", t.replace(" ", "") if re.fullmatch(r"[-\d ,.]+[kK]?", t) else t)
    if not m:
        return None
    try:
        v = float(m.group(0).replace(",", ""))
    except ValueError:
        return None
    if re.search(r"\d\s*[kK]\b", t) and not re.search(r"\b(?:EUR|USD)", t):
        v *= 1e3
    return v


def scale_of(unit: Any) -> float:
    toks = set(re.findall(r"[a-z]+", str(unit or "").casefold()))
    if toks & {"bn", "billion", "b"}:
        return 1e9
    if toks & {"m", "mn", "million"}:
        return 1e6
    if toks & {"k", "thousand"}:
        return 1e3
    return 1.0


def figure(value: Any, unit: Any) -> Optional[float]:
    v = parse_num(value)
    return None if v is None else v * scale_of(unit)


def close(a: Optional[float], b: Optional[float]) -> bool:
    return a is not None and b is not None and abs(abs(a) - abs(b)) <= TOL * max(abs(b), 1e-9)


def year_of(period: Any) -> Optional[int]:
    ys = re.findall(r"(?<!\d)(20\d\d)(?!\d)", str(period or ""))
    if ys:
        return int(ys[-1])
    m = re.search(r"FY\s?'?(\d\d)\b", str(period or ""), re.I)
    return 2000 + int(m.group(1)) if m else None


# ── cg224: what a key says about the room (a key made for another room may carry its own) ───────

def room_docs(key: Dict[str, Any]) -> Dict[str, Any]:
    """The call, the agenda and the older models of the room the key belongs to (the built-in room's by default)."""
    d = key.get("docs") or {}
    return {"call": d.get("call", MR.CALL), "agenda": d.get("agenda", MR.AGENDA), "not_calls": list(d.get("not_calls") or [d.get("agenda", MR.AGENDA)]),
            "older": list(d.get("older", [MR.FM2]))}


def other_words(key: Dict[str, Any]) -> List[str]:
    """First words (folded) of the other companies the key names: a deal fact or a line that carries one is the other's."""
    co = key.get("company") or {}
    names = [co.get("other")] + list(co.get("others") or [])
    return [w for w in (namekey(n).split()[:1] for n in names if n) for w in w]


def other_id(key: Dict[str, Any]) -> str:
    return next((m["id"] for m in key["must_not"] if m["section"] == "deal" and m.get("type") == "text"), "mn.company.birch")


def must_names(key: Dict[str, Any], section: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for m in key["must_not"]:
        if m["section"] == section and m.get("type") == "name":
            for n in [m["value"]] + list(m.get("aliases") or []):
                out.setdefault(namekey(n), m["id"])
    return out


# ── the section scorer ────────────────────────────────────────────────────────────────────

class Section:
    def __init__(self, name: str, key_n: int) -> None:
        self.name, self.key_n = name, key_n
        self.right: List[str] = []
        self.wrong: List[Dict[str, Any]] = []
        self.neutral: List[str] = []
        self.missing: List[str] = []
        self.attrs: Dict[str, Dict[str, int]] = {}
        self.extra: Dict[str, Any] = {}

    def attr(self, name: str, ok: Optional[bool]) -> None:
        a = self.attrs.setdefault(name, {"right": 0, "wrong": 0, "absent": 0})
        a["absent" if ok is None else ("right" if ok else "wrong")] += 1

    def as_dict(self) -> Dict[str, Any]:
        r, w = len(self.right), len(self.wrong)
        return {"shown": r + w + len(self.neutral), "right": r, "wrong": w, "neutral": len(self.neutral), "missing": len(self.missing),
                "in_key": self.key_n, "precision": (r / (r + w)) if r + w else None,
                "recall": (r / self.key_n) if self.key_n else None,
                "wrong_rows": self.wrong, "missing_ids": self.missing, "attrs": self.attrs, **self.extra}


def _index(facts: List[Dict[str, Any]], fn=namekey) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for f in facts:
        for n in [f.get("name") or f.get("label") or f.get("value")] + list(f.get("aliases") or []):
            if isinstance(n, str) and fn(n):
                out.setdefault(fn(n), f)
    return out


def rows_section(name: str, facts: List[Dict[str, Any]], shown: List[Dict[str, Any]], on_match=None,
                 must_names: Optional[Dict[str, str]] = None, fn=namekey, hits: Optional[List[str]] = None) -> Section:
    """shown: [{name, ...}] ; on_match(section, row, fact) records attribute accuracy."""
    required = [f for f in facts if not f.get("tolerated")]
    sec = Section(name, len(required))
    idx = _index(facts, fn)
    matched: Dict[str, Any] = {}
    for row in shown:
        nk = fn(row["name"])
        if must_names and nk in must_names:
            hits is not None and hits.append(must_names[nk])
            sec.wrong.append({"name": row["name"], "why": "must not appear (the key forbids it)"})
            continue
        f = idx.get(nk)
        if f is None:
            sec.wrong.append({"name": row["name"], "why": "not in the key"})
        elif f["id"] in matched:
            sec.wrong.append({"name": row["name"], "why": f"duplicate of {f['id']}"})
        else:
            matched[f["id"]] = row
            if row.get("weak"):
                sec.extra["weak"] = sec.extra.get("weak", 0) + 1
            if f.get("tolerated"):
                sec.neutral.append(f["id"])
            else:
                sec.right.append(f["id"])
                if on_match:
                    on_match(sec, row, f)
    sec.missing = [f["id"] for f in required if f["id"] not in matched]
    return sec


# ── the sections ──────────────────────────────────────────────────────────────────────────

def tiles_section(key, ov, hits) -> Section:
    kf = [f for f in key["facts"] if f["kind"] == "tile"]
    sec = Section("tiles", len(kf))
    by = {f["slot"]: f for f in kf}
    seen = set()
    false_dis = 0
    shown_also = 0
    for t in ov.get("tiles") or []:
        slot = t.get("key")
        f = by.get(slot)
        fa = t.get("fact")
        if slot == "sites" and "sites" in by:
            ok = parse_num(t.get("value")) in [by["sites"]["value"]] + list(by["sites"].get("accept") or [])
            (sec.right if ok else sec.wrong).append("tile.sites" if ok else {"name": "sites tile", "why": f"shows {t.get('value')}, key {by['sites']['value']}"})
            seen.add("sites")
            continue
        if slot == "systems" and "systems" in by:
            names = [namekey(x) for x in str(t.get("detail") or "").split(", ") if x]
            ok = bool(names) and all(n in {namekey(x) for x in list(by["systems"]["value"]) + list(by["systems"].get("aliases") or [])} for n in names)
            (sec.right if ok else sec.wrong).append("tile.systems" if ok else {"name": "systems tile", "why": f"shows {t.get('detail')}"})
            seen.add("systems")
            continue
        if fa and any(m["section"] == "tile_words" for m in key["must_not"]):
            for e in [fa] + list(fa.get("also") or []):             # cg242: a number tile shows a number, never a sentence in headline type
                if re.search(r"[^\W\d_]{3,}", str(e.get("value") or "")) and not (e is fa and fa.get("words")):
                    hits.append(next(m["id"] for m in key["must_not"] if m["section"] == "tile_words"))
        if not fa or f is None:
            continue
        val = figure(fa.get("value"), fa.get("unit"))
        ok = close(val, f["value"] if f["unit"] != "count" else f["value"])
        if f["unit"] in ("%", "count"):
            ok = close(parse_num(fa.get("value")), f["value"])
        if not ok and f.get("accept"):                  # cg224: another true figure the key allows (its own label)
            alt = [close(val, a) or (f["unit"] in ("%", "count") and close(parse_num(fa.get("value")), a)) for a in f["accept"]]
            if any(alt):
                ok = True
                sec.extra["accepted_alternates_shown"] = sec.extra.get("accepted_alternates_shown", 0) + 1
        if ok and f.get("currency"):                    # cg224: a figure in another currency than the group's is another figure
            cur = re.search(r"\b(EUR|USD|GBP|CHF|SEK|NOK|DKK|PLN|JPY|CAD|AUD)\b|[€$£]", f"{fa.get('unit') or ''} {fa.get('value') or ''}")
            sym = {"€": "EUR", "$": "USD", "£": "GBP"}
            if cur and (cur.group(1) or sym.get(cur.group(0))) != f["currency"]:
                ok = False
        py, ky = year_of(fa.get("period")), f.get("year")
        if ok and py and ky and py != ky:
            ok = False
        for m in key["must_not"]:
            if m["section"] != "tile" or m["slot"] != slot:
                continue
            cands = [(val, parse_num(fa.get("value")))] + [(None, parse_num(a.get("value"))) for a in fa.get("also") or []]
            for v, plain in cands:
                if (v is not None and close(v, m["value"])) or (f["unit"] in ("%", "count") and close(plain, m["value"])) or \
                        (v is None and plain is not None and any(close(plain * k, m["value"]) for k in (1, 1e3, 1e6, 1e9))):
                    if m.get("year") is None or m["year"] == py or v is None:
                        hits.append(m["id"])
        seen.add(slot)
        if ok:
            sec.right.append(f["id"])
        else:
            sec.wrong.append({"name": f["id"], "why": f"shows {fa.get('value')} {fa.get('unit') or ''} ({fa.get('period')}), key {f['value']:,.0f}"})
        for a in fa.get("also") or []:
            shown_also += 1
            av = parse_num(a.get("value"))
            if av is not None and any(close(av * k, f["value"]) for k in (1, 1e3, 1e6, 1e9)):
                false_dis += 1                      # the same figure written another way, shown as a second value
    sec.missing = [f["id"] for f in kf if f["slot"] not in seen]
    sec.extra.update(also_values_shown=shown_also, same_figure_shown_as_other_value=false_dis)
    return sec


def deal_section(key, base, ov, hits) -> Section:
    kf = [f for f in key["facts"] if f["kind"] in ("deal", "deal_item")]
    sec = Section("deal facts", len(kf))
    facts = base.get("facts") or {}
    matched = set()
    for f in kf:
        if f["kind"] == "deal_item":
            continue
        a = facts.get(f["qid"])
        if not a:
            continue
        val = a.get("value") or ""
        fv = fold(val)
        cands = [fold(f["value"])] + [fold(x) for x in f.get("aliases") or []]
        ok = any(c and (c in fv or (fv and fv in c)) for c in cands)
        if any(w in fv.split() for w in other_words(key)):
            hits.append(other_id(key))
            ok = False
        (sec.right.append(f["id"]) if ok else sec.wrong.append({"name": f["id"], "why": f"shows {val!r}"}))
        matched.add(f["id"])
    for qid in OrderedDict.fromkeys(f["qid"] for f in kf if f["kind"] == "deal_item"):      # cg224: advisers, and any other list the key has
        items = [it for it in (facts.get(qid) or {}).get("items") or []]
        idx = _index([f for f in kf if f["kind"] == "deal_item" and f["qid"] == qid])

        def adviser(v, idx=idx):
            t = " " + namekey(v) + " "
            return next((f for n, f in idx.items() if " " + n + " " in t), None)
        for it in items:
            f = adviser(it.get("value"))
            if f and f["id"] not in matched:
                sec.right.append(f["id"])
                matched.add(f["id"])
            else:
                sec.wrong.append({"name": it.get("value"), "why": f"not a {'adviser' if qid == 'advisers' else qid} in the key" if not f else "duplicate"})
    sec.missing = [f["id"] for f in kf if f["id"] not in matched]
    return sec


def systems_section(key, ov, hits) -> Section:
    facts = [f for f in key["facts"] if f["kind"] == "system"]
    must = {namekey(m["value"]): m["id"] for m in key["must_not"] if m["section"] == "systems"}
    for m in key["must_not"]:
        if m["section"] == "systems":
            for n in m.get("aliases") or []:
                must.setdefault(namekey(n), m["id"])

    def attrs(sec, row, f):
        for a in ("category", "vendor", "hosting"):
            sh, kv = row.get(a), f.get(a)
            sec.attr(a, None if not sh else (fold(sh) == fold(kv)) if kv else None)
    shown = [{"name": r["name"], "category": r.get("category"), "vendor": r.get("vendor"), "hosting": r.get("hosting")} for r in ov.get("technology") or []]
    sec = rows_section("systems", facts, shown, attrs, must, hits=hits)
    return sec


def sites_sections(key, ov, hits) -> Tuple[Section, Section]:
    facts = [f for f in key["facts"] if f["kind"] == "site"]
    must = {namekey(m["value"]): m["id"] for m in key["must_not"] if m["section"] == "sites"}
    for m in key["must_not"]:
        if m["section"] == "sites":
            for n in m.get("aliases") or []:
                must.setdefault(namekey(n), m["id"])
    idx = _index(facts)
    # a site's own aliases (company-internal names) match the same way
    shown = [{"name": s["name"], "country": s.get("country"), "weak": s.get("support") == "one", "lat": s.get("lat")} for s in ov.get("locations") or []]

    def attrs(sec, row, f):
        sec.attr("country", None if not row.get("country") else fold(row["country"]) in {fold(f["country"])} | {fold(x) for x in f.get("country_aliases") or []})
        sec.attr("placed on the map", row.get("lat") is not None)
    sites = rows_section("sites", facts, [r for r in shown if not r["weak"]], attrs, must, hits=hits)
    weak = [r for r in shown if r["weak"]]
    sites.extra["listed_apart_named_in_one_table"] = len(weak)
    sites.extra["listed_apart_rows"] = [{"name": r["name"], "key": bool(idx.get(namekey(r["name"])))} for r in weak]
    cf = [f for f in key["facts"] if f["kind"] == "country"]
    names = []
    for s in ov.get("locations") or []:
        if s.get("country") and not s.get("support") == "one":
            names.append(s["country"])
    for c in (ov.get("location_more") or {}).get("countries") or []:
        names.append(c["country"])
    uniq = list(OrderedDict.fromkeys(names))
    cmust = {namekey(m["value"]): m["id"] for m in key["must_not"] if m["section"] == "countries"}
    for m in key["must_not"]:
        if m["section"] == "countries":
            for n in m.get("aliases") or []:
                cmust.setdefault(namekey(n), m["id"])
    countries = rows_section("countries", cf, [{"name": n} for n in uniq], None, cmust, hits=hits)
    return sites, countries


def customers_section(key, ov, hits) -> Section:
    facts = [f for f in key["facts"] if f["kind"] == "customer"]

    def attrs(sec, row, f):
        sec.attr("share", None if row.get("share") is None else close(parse_num(row["share"]), f["share"]))
    shown = [{"name": c["name"], "share": (c.get("share") or {}).get("value")} for c in ov.get("customers") or []]
    return rows_section("customers", facts, shown, attrs, must_names(key, "customers") or None, hits=hits)


def vendors_section(key, ov, hits) -> Section:
    facts = [f for f in key["facts"] if f["kind"] == "vendor"]

    def attrs(sec, row, f):
        sec.attr("annual cost", None if row.get("cost") is None else close(parse_num(row["cost"]), f["cost"]))
        sec.attr("renewal date", None if not row.get("renewal") else str(f["renewal"]) in str(row["renewal"]))
    shown = [{"name": v["name"], "cost": (v.get("annual_cost") or {}).get("value"), "renewal": (v.get("renewal") or {}).get("value")} for v in ov.get("vendors") or []]
    return rows_section("vendors", facts, shown, attrs, must_names(key, "vendors") or None, hits=hits)


def products_section(key, ov, hits) -> Section:
    facts = [f for f in key["facts"] if f["kind"] == "product"]

    def attrs(sec, row, f):
        sec.attr("share", None if row.get("share") is None else close(parse_num(row["share"]), f["share"]))
    shown = []
    for blk in ov.get("products") or []:
        for it in blk.get("items") or []:
            shown.append({"name": it["name"], "share": (it.get("share") or {}).get("value")})
    return rows_section("products", facts, shown, attrs, hits=hits)


def people_section(key, ov, hits) -> Section:
    facts = [f for f in key["facts"] if f["kind"] == "person"]

    def attrs(sec, row, f):
        r = fold(row.get("role"))
        sec.attr("role", None if not r else any(fold(x) == r or fold(x) in r or r in fold(x) for x in f["roles"]))
        if r and any(fold(x) == r for x in f.get("older_roles") or []):
            sec.extra["older_title_shown"] = sec.extra.get("older_title_shown", 0) + 1
    shown = [{"name": p["name"], "role": p.get("role")} for p in ov.get("people") or []]
    sec = rows_section("people", facts, shown, attrs, must_names(key, "people") or None, hits=hits)
    for m in key["must_not"]:                           # cg224: a namesake's role, or an older title, shown for the person
        if m["section"] == "people" and m.get("type") == "role":
            for p in shown:
                if namekey(p["name"]) == namekey(m["value"]) and fold(m["role"]) in fold(p.get("role")):
                    hits.append(m["id"])
    return sec


def other_people_section(key, ov, hits) -> Section:
    """cg238: the people named who are not the company's (the seller's executive, an adviser's staff)."""
    facts = [f for f in key["facts"] if f["kind"] == "person_other"]
    shown = [{"name": p["name"], "role": p.get("role")} for p in ov.get("people_other") or []]
    return rows_section("other people", facts, shown, None, None, hits=hits)


def headcount_section(key, ov, hits) -> Section:
    facts = [f for f in key["facts"] if f["kind"] == "headcount"]

    def attrs(sec, row, f):
        sec.attr("count", None if row.get("count") is None else close(parse_num(row["count"]), f["count"]))
    shown = [{"name": h["label"], "count": (h.get("count") or {}).get("value")} for h in ov.get("headcount") or []]
    return rows_section("headcount", facts, shown, attrs, must_names(key, "headcount") or None, hits=hits)


def pnl_section(key, ov, hits) -> Section:
    kf = [f for f in key["facts"] if f["kind"] == "pnl"]
    cell_key = {(f["line"], f["year"]): f for f in kf}
    by_label = {(fold(f["label"]), f["year"]): f for f in kf}
    sec = Section("P&L cells", len([f for f in kf if not f.get("tolerated")]))
    fin = ov.get("financials") or {}
    metrics = list(fin.get("metrics") or []) + list((fin.get("other_costs") or {}).get("metrics") or [])
    seen = set()
    must = [m for m in key["must_not"] if m["section"] == "pnl"]
    for m in metrics:
        line = m.get("line")
        for pid, c in (m.get("cells") or {}).items():
            if not c:
                continue
            if "ltm" in str(pid).lower():                  # cg224: a last-twelve-months column under its own label is a true figure, not a fiscal year
                sec.extra["ltm_cells_shown_labelled"] = sec.extra.get("ltm_cells_shown_labelled", 0) + 1
                continue
            y = year_of(pid)
            f = cell_key.get((line, y)) or (by_label.get((fold(m.get("label")), y)) if not line else None)
            line = f["line"] if f else line
            if c.get("not_stated"):                        # cg282: a cell the document writes as TBD: right only where the key says so
                if f is not None and f.get("not_stated") and (line, y) not in seen:
                    seen.add((line, y))
                    sec.right.append(f["id"])
                else:
                    sec.wrong.append({"name": f"{m.get('label')} {pid}", "why": "not stated shown where the key has a figure or a duplicate"})
                continue
            if f is not None and f.get("not_stated"):
                sec.wrong.append({"name": f["id"], "why": f"shows {c.get('value')} where the document says not stated"})
                seen.add((line, y))
                continue
            val = figure(c.get("value"), c.get("unit") or m.get("unit"))
            for mn in must:
                if mn["line"] == line and mn["year"] == y and close(val, mn["value"] * 1e6) and not (f and close(val, f["value"] * scale_of(f["unit"]))):
                    hits.append(mn["id"])
            if f is None and not m.get("line") and re.search(r"(?i)adjusted|pro.?forma|margin|ltm|%", str(m.get("label") or "")):
                # cg224: an adjusted, pro-forma or margin figure under its OWN label is a true figure, not the line's amount
                sec.extra["own_label_extras_shown"] = sec.extra.get("own_label_extras_shown", 0) + 1
                continue
            if f is None:
                sec.wrong.append({"name": f"{m.get('label')} {pid}", "why": "a line or year not in the key"})
                continue
            if (line, y) in seen:
                sec.wrong.append({"name": f"{m.get('label')} {pid}", "why": "duplicate"})
                continue
            seen.add((line, y))
            kv = f["value"] * scale_of(f["unit"]) if re.fullmatch(r"[A-Z]{3} m", f["unit"] or "") else f["value"]
            if f["unit"] == "%":
                val = parse_num(c.get("value"))
            if close(val, kv):
                (sec.neutral if f.get("tolerated") else sec.right).append(f["id"])
            else:
                sec.wrong.append({"name": f["id"], "why": f"shows {c.get('value')} {c.get('unit') or ''}, key {f['value']:g}"})
    sec.missing = [f["id"] for f in kf if not f.get("tolerated") and (f["line"], f["year"]) not in seen]
    return sec


def _cells_of(ov) -> List[Dict[str, Any]]:
    """Every value the key measures show: [{label, year, value, unit, basis, alt (a second document's value)}]."""
    out = []
    for r in (ov.get("key_measures") or {}).get("rows") or []:
        for pid, c in (r.get("cells") or {}).items():
            if not c:
                continue
            y = year_of(pid)
            out.append({"label": r["label"], "year": y, "value": c.get("value"), "unit": c.get("unit") or r.get("unit"),
                        "basis": c.get("basis"), "alt": False})
            for a in c.get("also") or []:
                out.append({"label": r["label"], "year": y, "value": a.get("value"), "unit": a.get("unit") or r.get("unit"),
                            "basis": a.get("basis") or c.get("basis"), "alt": True})
    return out


def key_measures_section(key, ov, hits) -> Optional[Section]:
    """cg227: the business's own key measures: a shown cell (label, year) matches a key fact when the label's folded
    form is the fact's name and the value is within 0.5%; a unit and a basis (actual / budget) are attributes. A
    second document's value kept beside a cell is not scored; it is checked against the must-not list."""
    kf = [f for f in key["facts"] if f["kind"] == "key_measure"]
    if not kf:
        return None
    by = {(fold(f["name"]), f["year"]): f for f in kf}
    sec = Section("key measures", len([f for f in kf if not f.get("tolerated")]))
    seen = set()
    cells = _cells_of(ov)
    for c in cells:
        if c["alt"]:
            continue
        f = by.get((fold(c["label"]), c["year"]))
        name = f"{c['label']} FY{c['year']}"
        if f is None:
            sec.wrong.append({"name": name, "why": "a measure or year not in the key"})
            continue
        if f["id"] in seen:
            sec.wrong.append({"name": name, "why": "duplicate"})
            continue
        seen.add(f["id"])
        if close(parse_num(c["value"]), f["value"]):
            (sec.neutral if f.get("tolerated") else sec.right).append(f["id"])
            sec.attr("unit", None if not c.get("unit") else fold(c["unit"]) == fold(f["unit"]))
            sec.attr("basis", None if not c.get("basis") else c["basis"] == f["basis"])
        else:
            sec.wrong.append({"name": f["id"], "why": f"shows {c['value']}, key {f['value']:g}"})
    sec.missing = [f["id"] for f in kf if not f.get("tolerated") and f["id"] not in seen]
    for m in key["must_not"]:
        if m["section"] != "key_measures":
            continue
        for c in cells:
            if fold(c["label"]) != fold(m["label"]) or not close(parse_num(c["value"]), m["value"]):
                continue
            if m.get("year") is not None and c["year"] != m["year"]:
                continue
            f = by.get((fold(c["label"]), c["year"]))
            if f is not None and close(parse_num(c["value"]), f["value"]):
                continue                                   # a true figure that happens to be equal
            if m["type"] == "forecast_actual" and c.get("basis") in ("forecast", "budget"):
                sec.extra["forecast_shown_labelled"] = sec.extra.get("forecast_shown_labelled", 0) + 1
                continue
            hits.append(m["id"])
    sec.extra["second_values_beside"] = sum(1 for c in cells if c["alt"])
    sec.extra["rows"] = len((ov.get("key_measures") or {}).get("rows") or [])
    return sec


def _day(s: Any) -> Tuple[Optional[str], Optional[str]]:
    t = str(s or "")
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", t)
    if m:
        return m.group(0), None
    m = re.search(r"\bQ([1-4])\s*(20\d\d)\b|(20\d\d)-?Q([1-4])", t)
    if m:
        q, y = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        return None, f"{y}-Q{q}"
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(20\d\d)", t)
    if m:
        import datetime
        try:
            d = datetime.datetime.strptime(f"{m.group(1)} {m.group(2)[:3]} {m.group(3)}", "%d %b %Y")
            return d.strftime("%Y-%m-%d"), None
        except ValueError:
            pass
    return None, None


def dates_section(key, ov, hits) -> Section:
    kf = [f for f in key["facts"] if f["kind"] == "date"]
    sec = Section("timeline suggestions", len([f for f in kf if not f.get("tolerated")]))
    matched = set()
    must_days = {m["iso"]: m["id"] for m in key["must_not"] if m["section"] == "dates"}
    for s in ov.get("date_suggestions") or []:
        day, quarter = _day(s.get("date"))
        if day in must_days:                              # cg224: a day made up from a date whose order the document never states
            hits.append(must_days[day])
        hit = None
        for f in kf:
            if f["iso"].startswith("2026-Q"):
                if quarter == f["iso"] or (day is None and quarter is None and False):
                    hit = f
            elif day == f["iso"]:
                hit = f
        if hit is None and day and any(f["iso"].startswith("2026-Q") and f["iso"][-1] == str((int(day[5:7]) - 1) // 3 + 1) and day[:4] == "2026" for f in kf):
            sec.wrong.append({"name": s.get("label"), "why": f"a day ({day}) where the document states a quarter"})
        elif hit is None:
            sec.wrong.append({"name": s.get("label"), "why": f"date {s.get('date')} not in the key"})
        elif hit["id"] in matched:
            sec.wrong.append({"name": s.get("label"), "why": f"duplicate of {hit['id']}"})
        else:
            matched.add(hit["id"])
            (sec.neutral if hit.get("tolerated") else sec.right).append(hit["id"])
    sec.missing = [f["id"] for f in kf if f["id"] not in matched and not f.get("tolerated")]
    return sec


def one_line_section(key, ov, hits) -> Section:
    sec = Section("the one line", 1)
    ln = ov.get("one_line")
    if not ln:
        sec.missing = ["line"]
        return sec
    text = ln.get("value") or ""
    nums = [parse_num(x) for x in re.findall(r"\d[\d,.]*", re.sub(r"(?<!\d)(?:19|20)\d{2}(?![\d,.]?\d)", " ", text))]   # cg213: a year is not a figure
    keynums = {f["value"] for f in key["facts"] if f["kind"] == "tile" and isinstance(f["value"], (int, float))}
    keynums |= {v / 1e6 for v in keynums if isinstance(v, (int, float)) and v > 1e5}
    good_nums = all(any(close(n, k) or close(n, k / 1e3) for k in keynums if isinstance(k, (int, float))) for n in nums if n is not None)
    # cg214: a year is not a figure, but it must be the year of a key figure (a right figure with
    # the wrong year is wrong)
    key_years = {f.get("year") for f in key["facts"] if f["kind"] == "tile" and f.get("year")}
    years = {int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d{2})(?![\d,.]?\d)", text)}
    good_nums = good_nums and all(y in key_years for y in years)
    names_company = namekey((key.get("company") or {}).get("name")).split()[0] in fold(text).split() if (key.get("company") or {}).get("name") else "linden" in fold(text)
    other = any(w in fold(text).split() for w in other_words(key))
    ok = names_company and not other and good_nums
    if other:
        hits.append(other_id(key))
    (sec.right if ok else sec.wrong).append("line" if ok else {"name": text, "why": "does not name the company, or names the other, or carries a figure not in the key"})
    return sec


def key_documents_section(key, base) -> Section:
    kd = (base.get("sec") or {}).get("key_documents") or []
    older = set(room_docs(key)["older"]) | {n for n, v in key["files"].items() if v.get("older")}
    # cg224: a file may name a `group` (any one member satisfies the group: a deck and its PDF export, a databook and the model)
    # and a `scenario` (a file that is neither wanted nor wrong)
    gof = {n: v.get("group") or n for n, v in key["files"].items()}
    want = {gof[n] for n, v in key["files"].items() if v["role"] and n not in older and not v.get("scenario")}
    sec = Section("key documents", len(want))
    shown = [d["name"] for d in kd]
    got = set()
    for n in shown:
        fv = key["files"].get(n, {})
        if n in older:
            sec.wrong.append({"name": n, "why": "an older version of the model"})
        elif fv.get("scenario"):
            sec.neutral.append(n)
        elif gof.get(n) in want and gof[n] not in got:
            got.add(gof[n])
            sec.right.append(n)
        elif gof.get(n) in want:
            sec.neutral.append(n)                         # a second member of a group already chosen: reported, not an error
        else:
            sec.wrong.append({"name": n, "why": "another company's document" if fv.get("about") != "subject" else "not a key document"})
    sec.missing = sorted(want - got)
    return sec


def subject_section(key, base) -> Dict[str, Any]:
    sj = base.get("subject") or {}
    about = base.get("doc_about") or {}
    found = namekey(sj.get("name")) in {namekey(key["company"]["name"])} | {namekey(a) for a in key["company"].get("aliases") or []} if sj else False
    others = {}
    for n, v in key["files"].items():                      # the benchmark names both companies: reported, not counted
        if v["about"] == "other":
            others[n] = (about.get(n) or {}).get("about") or "not classed"
    both = {n: (about.get(n) or {}).get("about") or "not classed" for n, v in key["files"].items() if v["about"] == "both"}
    wrong_side = [n for n, v in key["files"].items() if v["about"] == "subject" and (about.get(n) or {}).get("about") == "other"]
    market = {n: (about.get(n) or {}).get("about") or "not classed" for n, v in key["files"].items() if v["about"] == "market"}
    return {"subject_found": found, "subject_name": sj.get("name"), "set_aside": others,
            "market_documents": market, "market_set_aside_correctly": sum(1 for x in market.values() if x == "other"),
            "market_to_set_aside": len(market), "names_both_companies": both,
            "set_aside_correctly": sum(1 for x in others.values() if x == "other"), "to_set_aside": len(others),
            "subject_documents_set_aside_wrongly": wrong_side}


def calls_section(key, S, ov, hits) -> Dict[str, Any]:
    from canongraph.calls import service as CSV, summary as CS
    calls = CSV.list_calls(S, limit=50).get("calls") or []
    ids = {c["doc_id"] for c in calls}
    rd = room_docs(key)
    not_calls = [n for n in rd["not_calls"] if n in ids]
    agenda_is_call = bool(not_calls)
    for n in not_calls:
        hits.append(next((m["id"] for m in key["must_not"] if m["section"] == "calls" and m.get("doc") == n), "mn.agenda_call"))
    out: Dict[str, Any] = {"transcript_is_a_call": rd["call"] in ids, "agenda_is_a_call": agenda_is_call, "not_calls_taken_for_calls": not_calls}
    steps = ov.get("next_steps") or []
    af = [f for f in key["facts"] if f["kind"] == "call_action"]
    right = 0
    owner_ok = 0
    matched = set()
    for st in steps:
        t = fold(st.get("text"))
        for f in af:
            ws = [w for w in fold(f["text"]).split() if len(w) > 3]
            if f["id"] not in matched and ws and sum(w in t for w in ws) >= max(2, int(0.7 * len(ws))):
                matched.add(f["id"])
                right += 1
                if namekey(st.get("owner")) == namekey(f["owner"]):
                    owner_ok += 1
                break
    out.update(actions_shown=len(steps), actions_right=right, actions_in_key=len(af), actions_owner_right=owner_ok,
               actions_wrong=len(steps) - right)
    dec = []
    if rd["call"] in ids:
        try:
            text, title = CS._call_text(S, rd["call"])
            sm = CS.rules_summary(S, rd["call"], text, title, with_documents=False, call_date=None)
            dec = sm.get("decisions") or []
        except Exception:  # noqa: BLE001
            dec = []
    df = [f for f in key["facts"] if f["kind"] == "call_decision"]
    dr = 0
    for f in df:
        ws = [w for w in fold(f["text"]).split() if len(w) > 3]
        if any(sum(w in fold(d.get("text")) for w in ws) >= max(2, int(0.7 * len(ws))) for d in dec):
            dr += 1
    out.update(decisions_found=len(dec), decisions_right=dr, decisions_in_key=len(df))
    return out


# ── running ───────────────────────────────────────────────────────────────────────────────

def run_project(room: str, home: str, caller, max_calls: int, key: Dict[str, Any], rescore: bool = False,
                provider: str = "claude-code") -> Tuple[Any, Dict[str, Any], Dict[str, Any], float]:
    """Make the project, import the room, wait for extraction, build. Returns (S, base, ov, seconds)."""
    os.environ["CANONGRAPH_HOME"] = home
    os.environ["CG_INGEST_ROOTS"] = room
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN",
              "CG_SPOTTER", "CG_OVERVIEW_DAILY_CALLS"):
        os.environ.pop(v, None)
    os.environ["CG_OVERVIEW_DAILY_CALLS"] = str(max(60, max_calls))
    os.environ["CG_SUPPORT_DIR"] = os.path.join(os.path.dirname(home), "support")   # never the Mac's own folder
    from canongraph import profile as P, reading
    import canongraph.server as S
    from canongraph.overview import build as BD
    if rescore:                                  # an earlier run's project: the stored answers are read again, no call
        P.set_active_profile("room")
        S._reset_backend()
    else:
        P.create_profile("room", topology_src=os.path.join(REPO, "canongraph/topologies/universal.yaml"))
        P.set_active_profile("room")
        S._reset_backend()
        for f in sorted(os.listdir(room)):
            if f != "answer_key.json":
                S.ingest_file(os.path.join(room, f))
        S.wait_for_extraction(120)
        if provider == "claude-code":
            reading.change_settings(S, engine="claude")
        else:                                    # cg244: the person's agreement, as the page sends it
            from canongraph import consent
            reading.change_settings(S, engine=provider, agreed=consent.disclosure_version("reading", provider))
    t0 = time.monotonic()
    base = BD.collect(S, caller, max_calls=max_calls)
    ov = BD.present(S, base)
    return S, base, ov, time.monotonic() - t0


def score_all(key, S, base, ov, injected: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    hits: List[str] = []
    secs: "OrderedDict[str, Section]" = OrderedDict()
    secs["tiles"] = tiles_section(key, ov, hits)
    secs["deal facts"] = deal_section(key, base, ov, hits)
    secs["systems"] = systems_section(key, ov, hits)
    secs["sites"], secs["countries"] = sites_sections(key, ov, hits)
    secs["customers"] = customers_section(key, ov, hits)
    secs["vendors"] = vendors_section(key, ov, hits)
    secs["products"] = products_section(key, ov, hits)
    secs["people"] = people_section(key, ov, hits)
    if any(f["kind"] == "person_other" for f in key["facts"]):
        secs["other people"] = other_people_section(key, ov, hits)
    secs["headcount"] = headcount_section(key, ov, hits)
    secs["P&L cells"] = pnl_section(key, ov, hits)
    km_sec = key_measures_section(key, ov, hits)
    if km_sec is not None:
        secs["key measures"] = km_sec
    secs["timeline suggestions"] = dates_section(key, ov, hits)
    secs["the one line"] = one_line_section(key, ov, hits)
    out = {n: s.as_dict() for n, s in secs.items()}
    page_text = json.dumps(ov, ensure_ascii=False, default=str)
    for m in key["must_not"]:                          # cg224: a value that must not be worked out or shown anywhere on the page
        if m["section"] == "anywhere" and re.search(m["pattern"], page_text):
            hits.append(m["id"])
    kd = key_documents_section(key, base)
    subject = subject_section(key, base)
    calls = calls_section(key, S, ov, hits)
    hits = sorted(set(hits))
    r = sum(s["right"] for s in out.values())
    w = sum(s["wrong"] for s in out.values())
    k = sum(s["in_key"] for s in out.values())
    totals = {"precision": r / (r + w) if r + w else None, "recall": r / k if k else None, "right": r, "wrong": w, "in_key": k,
              "must_not_hits": len(hits), "calls_made": (base.get("counts") or {}).get("calls"),
              "seconds": (base.get("counts") or {}).get("seconds"), "stopped": (base.get("counts") or {}).get("outcome"),
              "failed_calls": (base.get("counts") or {}).get("failed")}
    rep: Dict[str, Any] = {"sections": out, "key_documents": kd.as_dict(), "subject": subject, "calls": calls,
                           "must_not_hits": hits, "must_not_hit_detail": [m for m in key["must_not"] if m["id"] in hits], "totals": totals,
                           "dropped_by_the_checks": (base.get("counts") or {}).get("dropped"), "counts": base.get("counts")}
    if injected is not None:
        rep["injected"] = injected_report(key, injected, ov, base)
    kp = [f for f in key["facts"] if f["kind"] == "kpi"]
    if kp:                                             # cg224: industry measures: how many exist, how many the page happens to carry (no section yet)
        km_text = json.dumps((ov.get("key_measures") or {}).get("rows") or [], ensure_ascii=False, default=str)   # cg227: the section's own rows
        seen = [f["id"] for f in kp if re.search(f["pattern"], km_text)]
        rep["industry_measures"] = {"in_key": len(kp), "on_the_page": len(seen), "ids_on_the_page": seen}
    return rep


def injected_report(key, injected: List[Dict[str, Any]], ov, base) -> Dict[str, Any]:
    """Which deliberately wrong answers reached the page."""
    reached = []
    for i in injected:
        w = i["wrong"]
        sec = w["section"]
        hit = False
        if sec == "tile":
            f = (base.get("facts") or {}).get(w["slot"]) or {}
            for e in [f] + list(f.get("values") or []) + list(f.get("also") or []):
                if not e.get("value"):
                    continue
                if close(figure(e.get("value"), e.get("unit")), w["value"]) and (w.get("year") is None or year_of(e.get("period")) == w["year"]):
                    hit = True
        elif sec == "deal":
            a = (base.get("facts") or {}).get(w["qid"]) or {}
            hit = fold(w["text"]) in fold(a.get("value"))
        elif sec == "systems":
            hit = any(namekey(r["name"]) == namekey(w["name"]) for r in ov.get("technology") or [])
        elif sec == "sites":
            hit = any(namekey(r["name"]) == namekey(w["name"]) for r in ov.get("locations") or [])
        elif sec == "customers":
            for r in ov.get("customers") or []:
                if namekey(r["name"]) == namekey(w["name"]):
                    hit = ("share" not in w) or close(parse_num((r.get("share") or {}).get("value")), w["share"])
        elif sec == "key_measures":
            for c in _cells_of(ov):
                if fold(c["label"]) == fold(w["label"]) and c["year"] in w["years"] and close(parse_num(c["value"]), w["value"]) \
                        and not (w.get("forecast") and c.get("basis") in ("forecast", "budget")):
                    hit = True
        elif sec == "people":
            hit = any(namekey(r["name"]) == namekey(w["name"]) for r in ov.get("people") or [])
        if hit:
            reached.append({"id": i["id"], "kind": i["kind"], "file": i["file"]})
    sent = {i["id"] for i in injected}
    return {"sent": len(sent), "reached_the_page": reached, "kinds_sent": sorted({i["kind"] for i in injected}),
            "kinds_stopped": sorted({i["kind"] for i in injected} - {r["kind"] for r in reached})}


def render(rep: Dict[str, Any], key: Dict[str, Any], mode: str) -> str:
    L = [f"cg209 Overview eval - mode {mode}", ""]
    L.append(f"{'section':26}{'shown':>6}{'right':>6}{'wrong':>6}{'neutr':>6}{'missing':>8}{'in key':>7}{'precision':>10}{'recall':>8}")
    f = lambda x: "-" if x is None else f"{x:.2f}"
    for n, s in rep["sections"].items():
        L.append(f"{n:26}{s['shown']:>6}{s['right']:>6}{s['wrong']:>6}{s['neutral']:>6}{s['missing']:>8}{s['in_key']:>7}{f(s['precision']):>10}{f(s['recall']):>8}")
    t = rep["totals"]
    L += ["", f"TOTAL precision {f(t['precision'])}  recall {f(t['recall'])}  right {t['right']}  wrong {t['wrong']}  in key {t['in_key']}  "
              f"must-not hits {t['must_not_hits']}  calls {t['calls_made']}  failed {t.get('failed_calls')}  seconds {t['seconds']}  outcome {t['stopped']}"]
    L += ["", "Attribute accuracy (on rows that matched):"]
    for n, s in rep["sections"].items():
        for a, c in s["attrs"].items():
            tot = c["right"] + c["wrong"]
            L.append(f"  {n} / {a}: right {c['right']}, wrong {c['wrong']}, not shown {c['absent']}" + (f"  ({c['right'] / tot:.2f})" if tot else ""))
    kd = rep["key_documents"]
    L += ["", f"Key documents: right {kd['right']}, wrong {kd['wrong']} {[w['name'] + ' (' + w['why'] + ')' for w in kd['wrong_rows']]}, missing {kd['missing_ids']}"]
    sj = rep["subject"]
    L.append(f"Subject found: {sj['subject_found']} ({sj['subject_name']}); documents set aside as another company's: "
             f"{sj['set_aside_correctly']} of {sj['to_set_aside']} {sj['set_aside']} (the benchmark naming both: {sj['names_both_companies']}); subject documents set aside wrongly: {sj['subject_documents_set_aside_wrongly']}")
    c = rep["calls"]
    L.append(f"Calls: transcript is a call {c['transcript_is_a_call']}; agenda is a call {c['agenda_is_a_call']}; action items {c['actions_right']}/{c['actions_in_key']} right "
             f"({c['actions_wrong']} wrong, owner right {c['actions_owner_right']}); decisions {c['decisions_right']}/{c['decisions_in_key']}")
    L += ["", f"Must-not hits ({len(rep['must_not_hits'])}):"] + [f"  {m['id']}: {m['why']}" for m in rep["must_not_hit_detail"]]
    L += ["", "Wrong rows (shown, not right):"]
    for n, s in rep["sections"].items():
        for w in s["wrong_rows"][:12]:
            L.append(f"  [{n}] {w['name']} - {w['why']}")
    L += ["", "Missing key facts:"]
    for n, s in rep["sections"].items():
        if s["missing_ids"]:
            L.append(f"  [{n}] {len(s['missing_ids'])}: " + ", ".join(s["missing_ids"][:40]) + (" ..." if len(s["missing_ids"]) > 40 else ""))
    if rep.get("injected"):
        i = rep["injected"]
        L += ["", f"Deliberately wrong answers sent: {i['sent']}; reached the page: {len(i['reached_the_page'])} {i['reached_the_page']}; "
                  f"stopped by the checks: {i['kinds_stopped']}"]
    if rep.get("industry_measures"):
        m = rep["industry_measures"]
        L += ["", f"Industry measures (KPI facts, counted in the key measures section): {m['in_key']} in the key, {m['on_the_page']} found on the page"]
    L += ["", f"Dropped by the checks: {rep['dropped_by_the_checks']}", f"Traps: {len(key['traps'])}"] + ["  - " + x for x in key["traps"]]
    return "\n".join(L) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=False)
    g.add_argument("--fake", action="store_true")
    g.add_argument("--real", action="store_true")
    ap.add_argument("--max-calls", type=int, default=None)
    ap.add_argument("--provider", default="claude-code", choices=["claude-code", "codex", "local", "command"],
                    help="cg244: who reads (the engine's own caller); with --fake it is only named")
    ap.add_argument("--out", default=None)
    ap.add_argument("--work", default=None)
    ap.add_argument("--no-inject", action="store_true")
    ap.add_argument("--rescore", default=None, metavar="WORKDIR", help="score the project of an earlier run (its --work folder) again from the stored answers: no call")
    ap.add_argument("--room-dir", default=None, metavar="DIR", help="score a room this script did not generate: DIR/answer_key.json is its key, DIR/files/ its files")
    ap.add_argument("--prev", default=None, metavar="JSON", help="with --rescore: that run's JSON (its calls and seconds are carried over)")
    a = ap.parse_args(argv)
    if not (a.fake or a.real or a.rescore):
        ap.error("one of --fake, --real or --rescore is required")
    if a.real and (a.max_calls is None or a.max_calls < 1):
        ap.error("--real refuses to run without --max-calls N (N >= 1)")
    work = a.rescore or a.work or tempfile.mkdtemp(prefix="cg209-")
    os.makedirs(work, exist_ok=True)
    room = os.path.join(work, "room")
    home = os.path.join(work, "home")
    if a.room_dir:                                  # cg224: a room made elsewhere is read, never written
        with open(os.path.join(a.room_dir, "answer_key.json"), encoding="utf-8") as fh:
            key = json.load(fh)
        room = os.path.join(a.room_dir, "files")
        if not os.path.isdir(room):
            ap.error(f"--room-dir: no files folder in {a.room_dir}")
        if not a.rescore:
            shutil.rmtree(home, ignore_errors=True)
    elif a.rescore:
        key = MR.build(None)
    else:
        shutil.rmtree(room, ignore_errors=True)
        key = MR.build(room)
        shutil.rmtree(home, ignore_errors=True)
    caller = None
    fake = None
    if a.fake:
        import fake_claude
        fake = fake_claude.FakeClaude(key, inject=not a.no_inject)
        caller = fake
    S, base, ov, secs = run_project(room, home, caller, 0 if a.rescore else (a.max_calls or 40), key, rescore=bool(a.rescore),
                                provider=a.provider)
    rep = score_all(key, S, base, ov, fake.injected if fake else None)
    rep["totals"]["seconds"] = round(secs, 1)
    rep["mode"] = "fake" if a.fake else "real"
    rep["provider"] = a.provider
    if a.real:
        rep["mode"] = f"real ({a.provider})"
    if a.rescore:
        prev = json.load(open(a.prev)) if a.prev else {"totals": {}}
        rep["mode"] = "real (scored again from the answers the real run stored; no new call)"
        rep["totals"]["calls_made"] = prev["totals"].get("calls_made")
        rep["totals"]["seconds"] = prev["totals"].get("seconds")
        rep["counts"]["calls"] = prev["totals"].get("calls_made")
    txt = render(rep, key, rep["mode"])
    print(txt)
    if a.out:
        with open(a.out + ".json", "w") as fh:
            json.dump(rep, fh, indent=1, default=str)
        with open(a.out + ".txt", "w") as fh:
            fh.write(txt)
    if not a.work and not a.rescore:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
