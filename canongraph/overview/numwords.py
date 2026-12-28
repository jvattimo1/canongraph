"""cg242 item 5 - a number tile shows a number.

A document may state a count in WORDS ("nine Dutch-based employees and seven full-time offshore contracted
programmers"). `counts` reads the number words of English, German and French (to ninety-nine, round hundreds
and thousands, and the compounds: "twenty-one", "einundzwanzig", "quatre-vingt-dix-sept", "twelve hundred",
"zweitausend") as the counts they state, each with the words that follow it. `tile` then decides what a tile
about EMPLOYEES (or growth) shows:

  one count of employees   that number; the sentence stays as a small note under it
  two counts of different  the count of what the tile is about (employees), never added to the contractors';
  things                   the sentence stays as a small note
  no count that can be     "Stated in words" with the sentence small, never a sentence in headline type
  read
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

STATED_IN_WORDS = "Stated in words"

_EN_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_DE_UNITS = {"null": 0, "ein": 1, "eins": 1, "eine": 1, "einen": 1, "einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4,
             "fuenf": 5, "funf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwoelf": 12,
             "zwolf": 12, "dreizehn": 13, "vierzehn": 14, "fuenfzehn": 15, "funfzehn": 15, "sechzehn": 16, "siebzehn": 17,
             "achtzehn": 18, "neunzehn": 19}
_DE_TENS = {"zwanzig": 20, "dreissig": 30, "dreisig": 30, "vierzig": 40, "fuenfzig": 50, "funfzig": 50, "sechzig": 60,
            "siebzig": 70, "achtzig": 80, "neunzig": 90}
_FR_UNITS = {"zero": 0, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8,
             "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16}
_FR_TENS = {"vingt": 20, "vingts": 20, "trente": 30, "quarante": 40, "cinquante": 50, "soixante": 60}


# cg245: the German and French indefinite articles are spelled as "one": alone they are never a count
_ARTICLES = frozenset({"ein", "eine", "einen", "einem", "einer", "eines", "un", "une"})


def _fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or "").casefold().replace("ß", "ss"))
    return "".join(c for c in t if not unicodedata.combining(c))


# ── German compounds ────────────────────────────────────────────────────────────────────────

def _de(w: str) -> Optional[int]:
    if w in _DE_UNITS:
        return _DE_UNITS[w]
    if w in _DE_TENS:
        return _DE_TENS[w]
    if "tausend" in w:
        left, right = w.split("tausend", 1)
        a = _de(left) if left else 1
        b = _de(right) if right else 0
        return a * 1000 + b if a is not None and b is not None and a < 1000 else None
    if "hundert" in w:
        left, right = w.split("hundert", 1)
        a = _de(left) if left else 1
        b = _de(right) if right else 0
        return a * 100 + b if a is not None and b is not None and a < 10 and b < 100 else None
    if "und" in w:
        a, b = w.split("und", 1)
        if a in _DE_UNITS and 1 <= _DE_UNITS[a] <= 9 and b in _DE_TENS:
            return _DE_UNITS[a] + _DE_TENS[b]
    return None


# ── token-wise English and French ───────────────────────────────────────────────────────────

def _word_value(w: str, lang: str) -> Optional[int]:
    if lang == "en":
        return _EN_UNITS.get(w, _EN_TENS.get(w))
    if lang == "fr":
        return _FR_UNITS.get(w, _FR_TENS.get(w))
    return _de(w)


_MULT = {"en": {"hundred": 100, "hundreds": 100, "thousand": 1000}, "fr": {"cent": 100, "cents": 100, "mille": 1000},
         "de": {}}
_JOIN = {"en": {"and"}, "fr": {"et"}, "de": set()}
_TOKEN = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", re.UNICODE)


def _split(tok: str, lang: str) -> List[str]:
    """A hyphenated token into its words ("twenty-one", "quatre-vingt-dix-sept"); German compounds stay whole."""
    return tok.split("-") if lang != "de" else [tok]


def counts(text: Any) -> List[Dict[str, Any]]:
    """[{n, start, end, words, after, lang}] for every count the text states in number words: `after` is the
    run of words that follow it (up to the next punctuation or conjunction), `words` the number words."""
    src = str(text or "")
    out: List[Dict[str, Any]] = []
    toks = [(m.start(), m.end(), _fold(m.group(0))) for m in _TOKEN.finditer(src)]
    i = 0
    while i < len(toks):
        hit = None
        for lang in ("en", "de", "fr"):
            run = _run(toks, i, lang, src)
            if run and (hit is None or run[1] > hit[1]):
                hit = (lang, run[1], run[0])
        if not hit:
            i += 1
            continue
        lang, j, n = hit
        if j == i + 1 and toks[i][2] in _ARTICLES:
            i += 1                                         # cg245: "eine dreistellige Zahl", "un effectif": an article
            continue
        start, end = toks[i][0], toks[j - 1][1]
        out.append({"n": n, "start": start, "end": end, "words": src[start:end], "lang": lang, "after": _after(src, end)})
        i = j
    return out


def _run(toks, i: int, lang: str, src: str) -> Optional[Tuple[int, int]]:
    """(value, index after the run) of the number words starting at token i in `lang`, or None."""
    total, cur = 0, 0
    j, seen, last_mult = i, False, False
    mult = _MULT[lang]
    while j < len(toks):
        s, e, w = toks[j]
        if j > i and re.search(r"[.,;:()\[\]]", src[toks[j - 1][1]:s]):
            break                                          # punctuation ends a number
        if w in _JOIN[lang]:                               # "one hundred AND twenty", "vingt ET un": only inside a number
            nxt = toks[j + 1][2] if j + 1 < len(toks) else ""
            if seen and ((lang == "en" and last_mult and _starts_number(nxt, lang)) or
                         (lang == "fr" and nxt in ("un", "une", "onze") and cur % 10 == 0 and cur)):
                j += 1
                continue
            break
        parts = _split(w, lang)
        if lang == "fr" and len(parts) > 1:
            parts = _fr_merge(parts)
        vals: List[Tuple[str, Optional[int]]] = []
        for p in parts:
            if p in ("quatre-vingt", "quatre-vingts"):
                vals.append((p, 80))
            elif p in mult:
                vals.append((p, mult[p]))
            else:
                vals.append((p, _word_value(p, lang)))
        if any(v is None for _p, v in vals):
            break
        stop = False
        for p, v in vals:
            if p in mult:
                if v == 100:
                    cur = (cur or 1) * 100
                else:
                    total += (cur or 1) * 1000
                    cur = 0
                last_mult = True
            else:
                if seen and not last_mult and cur and cur % 10 != 0 and v < 10 and lang == "en":
                    stop = True                            # "nine seven" is two counts, not sixteen
                    break
                if seen and not last_mult and lang == "en" and cur and v >= 20 and cur % 10 == 0 and cur < 100 and v < 100:
                    stop = True                            # "forty fifty"
                    break
                cur += v
                last_mult = False
            seen = True
        if stop:
            break
        j += 1
        if lang == "de":
            break                                          # a German number is one word
    if not seen or j == i:
        return None
    return (total + cur, j)


def _fr_merge(parts: List[str]) -> List[str]:
    out: List[str] = []
    k = 0
    while k < len(parts):
        if parts[k] == "quatre" and k + 1 < len(parts) and parts[k + 1] in ("vingt", "vingts"):
            out.append("quatre-vingt")
            k += 2
        else:
            out.append(parts[k])
            k += 1
    return out


def _starts_number(w: str, lang: str) -> bool:
    return _word_value(_split(w, lang)[0], lang) is not None


_STOP_AFTER = re.compile(r"(?i)\b(?:and|und|et|while|plus|as well as|sowie|ainsi que|but|aber|mais|with|mit|avec|of which|davon|dont)\b|[.;()\n]")


def _after(src: str, end: int) -> str:
    """The words that follow a count, up to the next punctuation or conjunction (at most eight)."""
    tail = src[end:end + 90]
    m = _STOP_AFTER.search(tail)
    seg = tail[:m.start()] if m else tail
    seg = seg.split(",")[0]
    return " ".join(seg.split()[:8])


# ── what a tile shows ───────────────────────────────────────────────────────────────────────

_CONTRACTOR = re.compile(
    r"(?i)(?<![^\W_])(?:contract\w*|freelanc\w*|consultants?|outsourc\w*|agency|temp(?:orary)?|subcontract\w*|external\w*|"
    r"interim|leiharbeit\w*|freiberuf\w*|auftragnehmer\w*|dienstleister\w*|prestataires?|sous-traitan\w*|interimaires?|"
    r"vendors?|suppliers?)(?![^\W_])")
_EMPLOYEE = re.compile(
    r"(?i)(?<![^\W_])(?:employees?|staff|people|persons?|workers?|fte|ftes|headcount|colleagues|personnel|team members?|"
    r"mitarbeiter\w*|angestellte\w*|beschaeftigte\w*|beschäftigte\w*|personen|arbeitnehmer\w*|employes?|employés?|"
    r"salaries?|salariés?|collaborat\w+|personnes|effectifs?)(?![^\W_])")
_PERCENT = re.compile(r"(?i)^\s*(?:per ?cent|percent|prozent|pour ?cent|%)")


# a bare "one", "ein", "une" is an article far more often than a count; a count of months, money or places is no headcount
_ARTICLES = {"one", "ein", "eine", "einen", "einem", "einer", "eins", "un", "une"}
_NOT_PEOPLE = re.compile(r"(?i)^(?:months?|years?|weeks?|days?|hours?|per ?cent|percent|million|billion|euros?|dollars?|sites?|plants?|"
                         r"offices?|countr\w+|locations?|monate?|jahre?|wochen?|tage?|mois|ans?|jours?|standorte?|werke?)\b")


def _fmt(n: int) -> str:
    return f"{n:,}"


def tile(value: Any, qid: str) -> Optional[Dict[str, Any]]:
    """What a number tile shows for an answer given in words, or None when the answer has digits (nothing to do).
    {value, note, words, unit?}: `value` is the count (or "Stated in words"), `note` the sentence, small."""
    text = " ".join(str(value or "").split())
    if not text or re.search(r"\d", text):
        return None
    cs = counts(text)
    note = text
    if qid == "employees":
        emp = [c for c in cs if _EMPLOYEE.search(c["after"]) and not _CONTRACTOR.search(c["after"])]
        con = [c for c in cs if _CONTRACTOR.search(c["after"])]
        free = [c for c in cs if c not in emp and c not in con and _fold(c["words"]) not in _ARTICLES
                and not _NOT_PEOPLE.search(c["after"])]
        pick = None
        if len({c["n"] for c in emp}) == 1:
            pick = emp[0]
        elif not emp and len(free) == 1 and (len(cs) == 1 or con):
            pick = free[0]
        if pick is not None:
            return {"value": _fmt(pick["n"]), "note": note, "words": False}
    elif qid == "growth":
        pc = [c for c in cs if _PERCENT.match(text[c["end"]:])]
        if len(pc) == 1 and len(cs) == 1:
            return {"value": _fmt(pc[0]["n"]), "note": note, "words": False, "unit": "%"}
    return {"value": STATED_IN_WORDS, "note": note, "words": True}
