"""Deterministic grading for Round 3 (pre-registration, "Scoring") + citation validity.

Every arm ends its answer with one JSON object:
    {"answer": str, "items": [...], "values": [...], "abstain": bool,
     "citations": [{"file": str, "locator": str, "quote": str}]}
A missing / unparsable block is WRONG for every arm (same rule everywhere).

Graders (answer_type): set, numeric, values, table, flag_value, abstain, memo (judge; see judge.py).
Matching is on normalized text: casefolded, punctuation folded, whitespace collapsed; numbers are read
with thousands separators and k / m / bn suffixes (a $k gold also matches "$24.6m" within tolerance).
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ABSTAIN_RX = re.compile(r"\b(not (stated|mentioned|disclosed|provided|found|available|reported|given)|"
                        r"no (mention|information|record|data|figure)|does not (state|say|mention|disclose|"
                        r"contain|report|provide)|doesn't (state|say|mention)|cannot be (found|determined)|"
                        r"unable to find|isn't stated|is not in the)\b", re.I)


# ── parsing ──────────────────────────────────────────────────────────────────────────────────────

def extract_json(text: str) -> Optional[Dict[str, Any]]:
    """The last JSON object in `text` that has an `answer` or `citations` key (fenced or bare)."""
    cands: List[Any] = []
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S):
        try:
            cands.append(json.loads(m.group(1)))
        except ValueError:
            pass
    dec, i, s = json.JSONDecoder(), 0, text or ""
    while i < len(s):
        if s[i] == "{":
            try:
                obj, end = dec.raw_decode(s, i)
                cands.append(obj)
                i = end
                continue
            except ValueError:
                pass
        i += 1
    for c in reversed(cands):
        if isinstance(c, dict) and ("answer" in c or "citations" in c or "items" in c):
            return c
    return None


def norm(s: Any) -> str:
    s = unicodedata.normalize("NFKC", str(s if s is not None else ""))
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace(" ", " ")
    s = s.casefold()
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)     # thousands separators: 5,023 == 5023
    s = re.sub(r"[^\w%$./:'-]+", " ", s)
    s = re.sub(r"(?<=\w)[.,](?=\s|$)", "", s)       # trailing sentence punctuation
    return re.sub(r"\s+", " ", s).strip()


def has_alias(text: str, aliases: Iterable[str]) -> bool:
    t = " " + norm(text) + " "
    for a in aliases:
        na = norm(a)
        if na and re.search(r"(?<![\w])" + re.escape(na) + r"(?![\w])", t):
            return True
    return False


_NUM = re.compile(r"(?<![\w.])[-+]?\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?(k|m|mm|bn|million|billion|thousand)?(?![\w])",
                  re.I)


def numbers(text: str) -> List[float]:
    """Every number in `text`, plus its $k reading when it carries a size suffix."""
    out: List[float] = []
    for m in _NUM.finditer(str(text or "")):
        v = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        out.append(v)
        suf = (m.group(3) or "").lower()
        if suf in ("m", "mm", "million"):
            out.append(v * 1000.0)
        elif suf in ("bn", "billion"):
            out.append(v * 1_000_000.0)
        elif suf in ("k", "thousand"):
            out.append(v)
    return out


def num_match(gold: Dict[str, Any], cands: Iterable[float]) -> bool:
    g = float(gold["value"])
    tol = max(abs(g) * float(gold.get("tol_rel", 0.005) or 0.0), float(gold.get("tol_abs", 0.0) or 0.0))
    if tol == 0.0:
        tol = 1e-9
    return any(abs(c - g) <= tol for c in cands)


def _flat(x: Any) -> str:
    if isinstance(x, dict):
        return " ".join(f"{k} {_flat(v)}" for k, v in x.items())
    if isinstance(x, (list, tuple)):
        return " ".join(_flat(v) for v in x)
    return str(x if x is not None else "")


def answer_text(ans: Dict[str, Any], raw: str) -> str:
    """Everything an answer says (JSON fields + the prose before it), for recall-type matching."""
    return " ".join([_flat(ans.get("answer")), _flat(ans.get("items")), _flat(ans.get("values")), raw or ""])


# ── graders ──────────────────────────────────────────────────────────────────────────────────────

def grade_set(gold: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
    items = ans.get("items") or []
    if not isinstance(items, list) or not items:
        return {"correct": False, "precision": 0.0, "recall": 0.0, "f1": 0.0, "why": "no items"}
    texts = [_flat(i) for i in items]
    gi = gold["items"]
    found = [any(has_alias(t, g["aliases"]) for t in texts) for g in gi]
    used = [any(has_alias(t, g["aliases"]) for g in gi) for t in texts]
    rec = sum(found) / len(gi) if gi else 1.0
    prec = sum(used) / len(texts)
    f1 = 0.0 if rec + prec == 0 else 2 * rec * prec / (rec + prec)
    ok = rec >= gold.get("min_recall", 1.0) and prec >= gold.get("min_precision", 0.8)
    return {"correct": ok, "precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3)}


def grade_numeric(gold: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
    vals = []
    for v in (ans.get("values") or []):
        vals += numbers(_flat(v)) if not isinstance(v, (int, float)) else [float(v)]
    if not vals:
        vals = numbers(_flat(ans.get("answer")))
    return {"correct": num_match(gold, vals)}


def grade_values(gold: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
    text = answer_text(ans, "")
    nums = numbers(text) + [float(v) for v in (ans.get("values") or []) if isinstance(v, (int, float))]
    vok = [num_match(g, nums) for g in gold.get("values", [])]
    iok = [has_alias(text, al) for al in gold.get("items", [])]
    dok = [has_alias(text, al) for al in gold.get("dates", [])]
    allok = vok + iok + dok
    return {"correct": bool(allok) and all(allok), "parts": {"values": vok, "items": iok, "dates": dok},
            "recall": round(sum(allok) / len(allok), 3) if allok else 0.0}


def grade_table(gold: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
    items = ans.get("items") or []
    if not isinstance(items, list) or not items:
        return {"correct": False, "precision": 0.0, "recall": 0.0, "f1": 0.0, "why": "no items"}
    texts = [_flat(i) for i in items]
    rows = gold["rows"]

    def key_hit(t: str, r: Dict[str, Any]) -> bool:
        return all(has_alias(t, grp) for grp in r["keys"])

    found = []
    for r in rows:
        ok = False
        for t in texts:
            if key_hit(t, r) and all(num_match(v, numbers(t)) for v in r["values"]):
                ok = True
                break
        found.append(ok)
    used = [any(key_hit(t, r) for r in rows) for t in texts]
    rec = sum(found) / len(rows)
    prec = sum(used) / len(texts)
    f1 = 0.0 if rec + prec == 0 else 2 * rec * prec / (rec + prec)
    ok = rec >= gold.get("min_recall", 1.0) and prec >= gold.get("min_precision", 0.8)
    return {"correct": ok, "precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3)}


_CHANGED = re.compile(r"\b(changed|revised|updated|increased|decreased|was \S+ now|went from|restated)\b", re.I)
_UNCHANGED = re.compile(r"\b(unchanged|not change|did not change|didn't change|no change|same|remains|remained|"
                        r"identical|was not revised|not revised)\b", re.I)


def grade_flag_value(gold: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
    text = answer_text(ans, "")
    vok = all(num_match(g, numbers(text)) for g in gold.get("values", []))
    says_unch = bool(_UNCHANGED.search(text))
    says_ch = bool(_CHANGED.search(_UNCHANGED.sub(" ", text)))
    flag_ok = says_unch and not says_ch if gold["flag"] == "unchanged" else says_ch
    return {"correct": vok and flag_ok, "parts": {"value": vok, "flag": flag_ok}}


def grade_abstain(gold: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
    ok = bool(ans.get("abstain")) or bool(ABSTAIN_RX.search(_flat(ans.get("answer"))))
    return {"correct": ok}


GRADERS = {"set": grade_set, "numeric": grade_numeric, "values": grade_values, "table": grade_table,
           "flag_value": grade_flag_value, "abstain": grade_abstain}


def is_abstain(ans: Dict[str, Any]) -> bool:
    return bool(ans.get("abstain")) or bool(ABSTAIN_RX.search(_flat(ans.get("answer"))))


# ── citations ────────────────────────────────────────────────────────────────────────────────────

_TOK = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
TABULAR = (".xlsx", ".xlsm", ".csv")


def _toks(s: str) -> List[str]:
    return _TOK.findall(norm(s).replace(",", ""))


def _quote_ok_prose(quote: str, unit_text: str) -> bool:
    segs = [seg for seg in re.split(r"\.\.\.|…", quote) if seg.strip()]
    hay = " ".join(_toks(unit_text))
    return bool(segs) and all(" ".join(_toks(seg)) in hay for seg in segs if _toks(seg))


def _quote_ok_tabular(quote: str, unit_text: str) -> bool:
    q = [t for t in _toks(quote)]
    hay = set(_toks(unit_text))
    return bool(q) and sum(t in hay for t in q) / len(q) >= 0.8


def _substantive(quote: str) -> bool:
    toks = _toks(quote)
    return len(toks) >= 3 or any(re.fullmatch(r"\d{2,}(\.\d+)?", t) for t in toks)


def check_citation(c: Dict[str, Any], index) -> Dict[str, Any]:
    """{valid, locator_ok, why}. valid: the file exists in a corpus and the quote is in its mirror text
    (prose: contiguous after normalization, '...' allowed; tables: >= 80% of quote tokens in ONE row)."""
    file, quote, loc = str(c.get("file") or ""), str(c.get("quote") or ""), str(c.get("locator") or "")
    hits = index.find(file)
    if not hits:
        return {"valid": False, "locator_ok": None, "why": "no such file"}
    if not quote.strip() or not _substantive(quote):
        return {"valid": False, "locator_ok": None, "why": "quote too short"}
    for full in hits:
        us = index.units(full)
        tab = full.lower().endswith(TABULAR)
        where = [l for l, t in us if (_quote_ok_tabular(quote, t) if tab else _quote_ok_prose(quote, t))]
        if not where and not tab:                  # a quote spanning two units (page break, turns)
            joined = " ".join(t for _, t in us)
            if _quote_ok_prose(quote, joined):
                where = ["(spans units)"]
        if where:
            return {"valid": True, "locator_ok": locator_ok(loc, where, full), "why": ""}
    return {"valid": False, "locator_ok": None, "why": "quote not in file"}


def locator_ok(loc: str, where: Sequence[str], full: str) -> Optional[bool]:
    """Page for PDFs, sheet for workbooks; None when the format has no checkable locator or none given."""
    low = full.lower()
    if low.endswith(".pdf"):
        m = re.search(r"(?:p(?:age|g)?\.?\s*)(\d+)", loc, re.I)
        if not m:
            return None
        pages = {w for w in where}
        return f"p.{int(m.group(1))}" in pages
    if low.endswith((".xlsx", ".xlsm")):
        if not loc.strip():
            return None
        sheets = {w.split("!")[0].casefold() for w in where if "!" in w}
        return any(s in loc.casefold() for s in sheets)
    return None


def grade_citations(ans: Dict[str, Any], index, carriers: Sequence[str]) -> Dict[str, Any]:
    cits = ans.get("citations") or []
    if not isinstance(cits, list):
        cits = []
    res = [check_citation(c, index) for c in cits if isinstance(c, dict)]
    carrier_bases = {c.split("/", 1)[-1].casefold() for c in carriers} | \
        {c.rsplit("/", 1)[-1].casefold() for c in carriers}
    gold_cited = any(r["valid"] and (str(c.get("file") or "").replace("\\", "/").casefold() in carrier_bases
                                     or str(c.get("file") or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()
                                     in carrier_bases)
                     for c, r in zip([c for c in cits if isinstance(c, dict)], res))
    locs = [r["locator_ok"] for r in res if r["locator_ok"] is not None]
    return {"n": len(res), "n_valid": sum(r["valid"] for r in res),
            "all_valid": bool(res) and all(r["valid"] for r in res), "gold_cited": gold_cited,
            "locator_checked": len(locs), "locator_ok": sum(bool(x) for x in locs),
            "invalid_why": [r["why"] for r in res if not r["valid"]][:5]}


# ── one question ─────────────────────────────────────────────────────────────────────────────────

def grade(q: Dict[str, Any], final_text: str, index, judge=None) -> Dict[str, Any]:
    ans = extract_json(final_text or "")
    out: Dict[str, Any] = {"id": q["id"], "set": q["set"], "answer_type": q["answer_type"],
                           "parsed": ans is not None}
    if ans is None:
        out.update({"correct": False, "cited_correct": False, "abstained": False,
                    "citations": {"n": 0, "n_valid": 0, "all_valid": False, "gold_cited": False,
                                  "locator_checked": 0, "locator_ok": 0, "invalid_why": ["no JSON"]}})
        return out
    if q["answer_type"] == "memo":
        g = judge(q, ans, final_text) if judge else {"correct": None, "why": "no judge"}
    else:
        g = GRADERS[q["answer_type"]](q["gold"], ans, final_text)
        if q["answer_type"] != "abstain" and is_abstain(ans) and g.get("correct"):
            g["correct"] = g["correct"] and not bool(ans.get("abstain"))
    out.update(g)
    out["abstained"] = is_abstain(ans)
    out["citations"] = grade_citations(ans, index, q.get("carriers") or [])
    needs_cite = q["answer_type"] != "abstain"
    out["cited_correct"] = bool(out.get("correct")) and (out["citations"]["gold_cited"] or not needs_cite)
    out["citations_valid"] = out["citations"]["all_valid"] if needs_cite else True
    return out
