"""LLM prose for the deal-flow corpus, verified against the world before it is used.

    python -m tests.eval.dealflow.prose --prose-dir DIR [--ids a,b] [--kinds weekly_notes,...] [--limit N]
                                        [--workers 6] [--model sonnet]

Each prose document (render.Doc with a `sheet`) is written by `claude -p` (lean: no tools, no settings,
custom system prompt) from its sheet ONLY. `verify()` then checks the text automatically:
  * every required name (project codename / company) is present;
  * no invented name from another part of the world appears (no cross-deal contamination);
  * no capitalised word that is neither in the sheet, an ordinary word, nor a whitelisted term (no
    hallucinated people / companies);
  * every reason or risk the text expresses is one the sheet lists (and a "vague" pass email gives none);
  * every number > 31 matches a sheet number (1.5% tolerance) and every year is a year in the sheet;
  * nothing hits the private real-data denylist (when DEALFLOW_DENYLIST is set).
Failures are regenerated (max_attempts from spec.yaml); after that the templated text is used. Every
call's cost and outcome is appended to DIR/prose_log.jsonl (generation cost stays visible).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Set

from . import lexicon as L
from . import names as N
from .denylist import Deny
from .render import Doc, plan
from .world import load_spec, load_world

SYSTEM = ("You write realistic internal business documents for a FICTIONAL test corpus. Use ONLY the facts "
          "you are given. Copy every person, firm, company and project name exactly as given; never introduce "
          "any other name, company, person, number, date, reason or risk. Output only the requested text: no "
          "preamble, no commentary, no markdown code fences, no email headers. Write naturally, as the real author "
          "would; never mention these instructions, the facts list, or what the document leaves out. Always write "
          "the word 'management' in full.")

WHITELIST = {
    "ic", "cim", "nda", "ioi", "loi", "ebitda", "qoe", "ltm", "us", "usa", "tsa", "md", "vp", "ceo", "cfo", "coo",
    "hr", "it", "b2b", "aba", "mro", "ot", "crm", "cro", "ev", "pe", "fyi", "re", "fw", "hi", "best", "thanks",
    "regards", "cheers", "q1", "q2", "q3", "q4", "k-12", "hc", "dso", "rcm", "asc", "pt", "dd",
    "pass", "new", "lost", "signed", "won", "action", "items", "next", "steps", "summary", "attendees", "notes",
    "recommendation", "thesis", "financials", "risks", "dynamics", "competitive", "company", "investment",
    "committee", "memorandum", "memo", "key", "open", "mitigated", "deal", "team", "source", "process", "sector",
    "date", "update", "updates", "pipeline", "src", "est", "approx", "tbd", "ytd", "yoy", "ttm", "eod", "eow",
    "pls", "fu", "w", "c", "bps", "lead", "re", "ops", "info", "rev", "adj", "rec'd", "mga", "ria", "iso", "meeting", "decision", "decisions", "stage", "stages", "screening",
}
MONTHS = {m.lower() for m in ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                              "October", "November", "December", "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug",
                              "Sep", "Sept", "Oct", "Nov", "Dec", "Monday", "Tuesday", "Wednesday", "Thursday",
                              "Friday", "Mon", "Tue", "Wed", "Thu", "Fri"]}

REASON_DETECT = {
    "valuation": r"valuation|price expectations?|too expensive|price talk|(?:rich|full|high) multiple|multiple (?:is |was )?too|the multiple|overpriced|too (?:high|rich) a (?:price|multiple)",
    "size_small": r"too small|sub-?scale|below our (?:size|range)|ebitda too small|small(?:er)? than (?:our|we)|undersized",
    "size_large": r"too (?:large|big) for|above our (?:size|range)|equity check|beyond our (?:size|fund)",
    "mandate_fit": r"mandate|sector focus|outside (?:our|the) strategy|not a (?:fit|strategic fit)|strategy fit",
    "customer_concentration": r"concentration|top customer|largest customer|single customer",
    "management": r"management (?:team )?concerns?|weak management|management bench|succession|management depth|bench strength|management (?:team|quality|gaps?|weakness)",
    "market_dynamics": r"competitive intensity|headwinds?|commoditi[sz]|market dynamics|crowded market|competition|competitive (?:pressure|market|landscape|dynamics)",
    "cyclicality": r"cyclical|cyclicality|housing cycle|industrial cycle",
    "regulatory": r"regulat|reimbursement|rule changes?",
    "quality_of_earnings": r"quality of earnings|\bqoe\b|add-?backs?",
    "growth": r"growth (?:has )?stall|stalled growth|low (?:organic )?growth|decelerat|weak growth|slowing growth|flat growth|growth (?:is|was|has been) (?:weak|slow|flat|low)",
    "carve_out": r"carve-?out complexity|separation|\btsa\b|standalone cost",
    "outbid": r"outbid|higher bid|lost on price|came in higher|higher offer",
    "lost_strategic": r"lost (?:out )?to a strategic|strategic (?:buyer|acquirer) (?:won|prevailed|came in|beat)",
    "seller_withdrew": r"pulled the process|process was pulled|withdr[ae]w|decided not to sell|pulled (?:it|the deal)",
}
_REASON_RX = {k: re.compile(v, re.I) for k, v in REASON_DETECT.items()}
_NUM = re.compile(r"(?<![\w.])\$?(\d[\d,]*(?:\.\d+)?)\s*(m\b|mm\b|million|x\b|%)?", re.I)
_CAP = re.compile(r"\b[A-Z][A-Za-z'\-]+\b")

_lock = threading.Lock()
_words: Optional[Set[str]] = None
_invented: Optional[Set[str]] = None


def _ordinary_words() -> Set[str]:
    """Words the system list spells in lower case (so proper names like Sarah do NOT count as ordinary)."""
    global _words
    if _words is None:
        w: Set[str] = set()
        if os.path.exists(N.DICT):
            for line in open(N.DICT, encoding="utf-8", errors="ignore"):
                t = line.strip()
                if t and t[0].islower():
                    w.add(t)
        _words = w
    return _words


def _ordinaryish(k: str, ordinary: Set[str]) -> bool:
    k = re.sub(r"n[’']t$", "", k)
    k = re.sub(r"[’'](?:ve|re|ll|s|d|m|t)$", "", k)
    if k in ("couldn", "didn", "wouldn", "wasn", "isn", "doesn", "don", "won", "can", "aren", "weren", "hasn", "haven"):
        return True
    if k in ordinary or k in ("we", "i", "you", "they"):
        return True
    for suf in ("s", "es", "ed", "d", "ing", "ly"):
        if k.endswith(suf) and (k[: -len(suf)] in ordinary or k[: -len(suf)] + "e" in ordinary):
            return True
    return False


def _invented_tokens() -> Set[str]:
    global _invented
    if _invented is None:
        fz = N.load()
        toks = set()
        for k, v in fz.items():
            if k.startswith("_"):
                continue
            for t in v:
                for x in (t if isinstance(t, list) else [t]):
                    toks.add(x.casefold())
        _invented = toks
    return _invented


def _sheet_text(doc: Doc) -> str:
    return json.dumps(doc.sheet, ensure_ascii=False) + "\n" + doc.text


def _sheet_numbers(doc: Doc) -> List[float]:
    out = [float(x) for x in doc.sheet.get("numbers", [])]
    for m in _NUM.finditer(_sheet_text(doc)):
        try:
            out.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return out


def verify(doc: Doc, text: str, deny: Deny) -> List[str]:
    problems: List[str] = []
    sheet = doc.sheet
    low = text.casefold()
    src = _sheet_text(doc)
    src_low = src.casefold()
    if not text.strip():
        return ["empty"]
    if "```" in text:
        problems.append("code fence")
    for m in sheet.get("must", []):
        if m.casefold() not in low:
            problems.append(f"missing {m!r}")
    words_in_src = set(re.findall(r"[a-z0-9]+", src_low))
    inv = _invented_tokens()
    foreign = sorted({t for t in re.findall(r"[a-z]+", low) if t in inv and t not in words_in_src})
    if foreign:
        problems.append(f"foreign names {foreign[:5]}")
    ordinary = _ordinary_words()
    unknown = set()
    for m in _CAP.finditer(text):
        tok = m.group(0)
        k = tok.casefold().strip("'-")
        before = text[: m.start()].rstrip(" \t*#>-•(\"")
        if (not before or before[-1] in ".!?:\n") and _ordinaryish(k, ordinary):
            continue          # sentence-initial ordinary word
        parts = re.split(r"[-']", k)
        if k in words_in_src or k in WHITELIST or k in MONTHS or all(p in ordinary or p in words_in_src or p in WHITELIST
                                                                    or not p for p in parts):
            continue
        if k.rstrip("s") in ordinary or k.rstrip("s") in words_in_src:
            continue
        unknown.add(tok)
    if unknown:
        problems.append(f"unknown names {sorted(unknown)[:6]}")
    allowed = set(sheet.get("reasons", []))
    if sheet.get("vague"):
        allowed = set()
    stated = {k for k, rx in _REASON_RX.items() if rx.search(text)}
    # a phrase that the sheet itself uses (e.g. the 'carve-out sale' process, a 'Management meeting' stage) is fine
    extra = {k for k in stated - allowed if not _REASON_RX[k].search(src)}
    if doc.kind == "ic_memo":
        extra -= {"valuation", "mandate_fit"}   # an IC memo discusses price and fit whatever the eventual reason
    if extra:
        problems.append(f"unlisted reasons {sorted(extra)}")
    if not sheet.get("vague"):
        missing_r = {k for k in allowed if k in REASON_DETECT and not _REASON_RX[k].search(text)}
        if doc.kind in ("pass_email", "weekly_notes") and missing_r:
            # the label text may be paraphrased; require at least the key words of the label
            really = {k for k in missing_r
                      if not any(w in low for w in L.REASON_LABEL[k].casefold().replace("/", " ").split() if len(w) > 4)}
            if really:
                problems.append(f"reasons not stated {sorted(really)}")
    nums = _sheet_numbers(doc)
    years = set(re.findall(r"\b(20\d\d)\b", src))
    for m in _NUM.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        if re.fullmatch(r"20\d\d", raw) and not m.group(2):
            if raw not in years:
                problems.append(f"year {raw}")
            continue
        if v <= 31 and not m.group(2):
            continue
        if not any(abs(v - n) <= max(0.015 * abs(n), 0.051) for n in nums):
            # margins / multiples derived from sheet numbers are fine
            if m.group(2) in ("%", "x", "X"):
                if any(abs(v - 100 * a / b) <= 1.0 or abs(v - a / b) <= 0.15 for a in nums for b in nums if b):
                    continue
            if any(abs(v - abs(a - b)) <= 0.6 for a in nums for b in nums):
                continue      # a difference of two sheet numbers (e.g. IOI vs guidance gap)
            problems.append(f"number {m.group(0).strip()}")
    if deny.active:
        h = deny.hits(text)
        if h:
            problems.append(f"denylist hit ({len(h)})")
    return problems


def _clean(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items() if v not in (None, [], "")}
    if isinstance(x, list):
        return [_clean(v) for v in x]
    return x


def _prompt(doc: Doc) -> str:
    s = doc.sheet
    return (f"{s['instructions']}\n\nFACTS (the only facts you may use):\n"
            f"{json.dumps(_clean(s['facts']), indent=1, ensure_ascii=False)}\n\nWrite it now.")


def call_claude(prompt: str, model: str, timeout: int = 240) -> Dict[str, Any]:
    cmd = ["claude", "-p", "--model", model, "--system-prompt", SYSTEM, "--tools", "", "--output-format", "json",
           "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config"]
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout)
    try:
        j = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"text": "", "cost": 0.0, "error": (p.stderr or p.stdout)[-300:]}
    return {"text": (j.get("result") or "").strip(), "cost": float(j.get("total_cost_usd") or 0.0),
            "error": j.get("is_error") and j.get("result"),
            "in": (j.get("usage") or {}).get("input_tokens", 0), "out": (j.get("usage") or {}).get("output_tokens", 0)}


def render_one(doc: Doc, prose_dir: str, model: str, attempts: int, deny: Deny) -> Dict[str, Any]:
    out_p = os.path.join(prose_dir, doc.prose_file())
    if os.path.exists(out_p):
        return {"id": doc.id, "skipped": True, "cost": 0.0}
    total, log = 0.0, []
    for a in range(1, attempts + 1):
        r = call_claude(_prompt(doc), model)
        total += r["cost"]
        probs = ["call error: " + str(r["error"])[:120]] if r.get("error") else verify(doc, r["text"], deny)
        log.append({"attempt": a, "cost": r["cost"], "problems": probs})
        if not probs:
            with open(out_p, "w", encoding="utf-8") as f:
                f.write(r["text"].strip() + "\n")
            break
    rec = {"id": doc.id, "kind": doc.kind, "ok": not log[-1]["problems"], "attempts": len(log), "cost": round(total, 5),
           "log": log, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with _lock:
        with open(os.path.join(prose_dir, "prose_log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    return rec


JUDGE = ("You audit generated documents for a fictional test corpus. Compare TEXT with FACTS. List every statement "
         "in TEXT that asserts a fact NOT supported by FACTS: a person, firm, company or project name; a number, date "
         "or year; a pass/loss reason or risk; a deal outcome or stage. Generic courtesy, tone and process boilerplate "
         "(e.g. 'happy to set up a call', 'first-round bids in about six weeks') are fine. Reply with JSON only: "
         '{"ok": true|false, "issues": ["..."]}')


def spotcheck(docs: List[Doc], prose_dir: str, n: int, model: str, seed: int = 11) -> Dict[str, Any]:
    """Independent LLM audit of a random sample of verified prose (a second check, not the writer)."""
    import random as _r
    have = [d for d in docs if os.path.exists(os.path.join(prose_dir, d.prose_file()))]
    pick = _r.Random(seed).sample(have, min(n, len(have)))
    out, cost = [], 0.0
    for d in pick:
        text = open(os.path.join(prose_dir, d.prose_file()), encoding="utf-8").read()
        prompt = f"FACTS:\n{json.dumps(_clean(d.sheet['facts']), indent=1)}\n\nTEXT:\n{text}"
        cmd = ["claude", "-p", "--model", model, "--system-prompt", JUDGE, "--tools", "", "--output-format", "json",
               "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config"]
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=240)
        j = json.loads(p.stdout)
        cost += float(j.get("total_cost_usd") or 0)
        raw = (j.get("result") or "").strip().strip("`").removeprefix("json").strip()
        try:
            v = json.loads(raw)
        except json.JSONDecodeError:
            v = {"ok": None, "issues": [raw[:300]]}
        out.append({"id": d.id, "kind": d.kind, **v})
    rep = {"n": len(out), "ok": sum(1 for x in out if x.get("ok")), "cost": round(cost, 4), "items": out}
    with open(os.path.join(prose_dir, "spotcheck.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    return rep


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prose-dir", required=True)
    ap.add_argument("--ids", default="")
    ap.add_argument("--kinds", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--model", default=None)
    ap.add_argument("--spotcheck", type=int, default=0, help="audit N random verified docs with a judge model")
    ap.add_argument("--judge-model", default="opus")
    a = ap.parse_args(argv)
    spec = load_spec()
    docs = [d for d in plan(load_world(), spec) if d.sheet]
    if a.ids:
        want = set(a.ids.split(","))
        docs = [d for d in docs if d.id in want]
    if a.kinds:
        docs = [d for d in docs if d.kind in set(a.kinds.split(","))]
    if a.limit:
        docs = docs[: a.limit]
    os.makedirs(a.prose_dir, exist_ok=True)
    if a.spotcheck:
        rep = spotcheck(docs, a.prose_dir, a.spotcheck, a.judge_model)
        print(f"spotcheck: {rep['ok']}/{rep['n']} clean, ${rep['cost']:.3f}")
        return
    deny = Deny.from_env()
    model = a.model or spec["prose"]["model"]
    attempts = spec["prose"]["max_attempts"]
    cost, ok, fail = 0.0, 0, 0
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for r in ex.map(lambda d: render_one(d, a.prose_dir, model, attempts, deny), docs):
            cost += r["cost"]
            if r.get("skipped"):
                continue
            ok += r["ok"]
            fail += not r["ok"]
            print(f"{r['id']}: {'ok' if r['ok'] else 'FALLBACK'} after {r['attempts']} (${r['cost']:.4f}) "
                  f"{'' if r['ok'] else r['log'][-1]['problems']}", flush=True)
    print(f"done: {ok} verified, {fail} template fallbacks, ${cost:.3f} this run, deny={'on' if deny.active else 'OFF'}")


if __name__ == "__main__":
    main()
