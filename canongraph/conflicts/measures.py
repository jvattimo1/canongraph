"""Measures, derived from the memory itself — not only the fixed lexicon.

A claim is only comparable when the engine knows WHAT is being measured. The static lexicon
(scope.ASPECTS, ~20 measures) is the prior; on top of it, per memory:

  metric    every `metric` entity in the graph ("Engineering attrition", "Zinc output")
  table     every numeric column header in an extracted table ("Units shipped", "ARR ($m)"),
            its unit suffix stripped
  pattern   recurring "<measure> of / was / is / totalled / reached / stood at <number>" phrases
            across DOCUMENTS — kept only when the same phrase recurs in at least MIN_DOCS (2)
            documents, is 1–4 words, is not an entity's name and does not start with a
            function word, so one sentence's phrasing never becomes a measure

Each surface maps to a normalized KEY (lower-case, singular, no stop words; a surface the lexicon
already knows maps to the lexicon's key, so "ARR" from a table and "annual recurring revenue" in
prose are one measure) and a KIND inferred from the contexts it occurs in:
  flow   "per quarter / per year / in FY… / in Q… / during / for the year / quarterly / annual"
  stock  "as of / at the end of / at … / by <date> / currently / now / total"
with the lexicon's kind as the prior when the measure is known there, and `stock` otherwise (a
stock's dated values become a change over time; undated ones that differ are a conflict).
Every derived measure records where it came from (`sources`), so the conflicts it enables can be
traced to why the engine thought the two numbers measured the same thing.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from . import normalize as N
from .scope import ASPECTS, _SURFACE

MIN_DOCS = 2
_STOP = {"the", "a", "an", "of", "and", "or", "in", "on", "at", "for", "to", "its", "their",
         "our", "his", "her", "this", "that", "these", "those", "which", "who", "it", "is",
         "was", "were", "are", "be", "by", "with", "from", "as", "total", "some", "about",
         "approximately", "roughly", "around", "over", "under", "more", "less", "than",
         "each", "every", "per", "all", "new", "last", "first", "next", "same", "other",
         # time words: "at the end of 2025" names a date, not a measure
         "end", "start", "beginning", "middle", "close", "year", "years", "quarter", "quarters",
         "month", "months", "week", "weeks", "day", "days", "period", "time", "date", "since",
         "until", "up", "down", "out", "part", "number", "one", "two", "three"}
# modifiers that belong to the SCOPE, not the measure's name: "annual production capacity" and
# "planned production capacity" are one measure (the scope keeps "planned" as a forecast)
_MODIFIERS = {"annual", "annualised", "annualized", "planned", "targeted", "expected",
              "estimated", "current", "reported", "projected", "forecast", "budgeted",
              "quarterly", "monthly", "yearly", "total", "overall", "combined", "group"}
# cg31: a unit or a bare qualifier is not a measure — "hours" heading a table of durations
# paired one document's multi-week journey time with another's support response time
_NOT_MEASURES = {"hour", "day", "week", "month", "year", "minute", "min", "second", "sec",
                 "time", "percent", "pct", "maximum", "minimum", "max", "average", "avg",
                 "no", "number", "item", "unit", "total", "x"}
_VERBS = r"(?:of|was|is|were|are|totall?ed|reached|stood at|came in at|amounted to|hit|grew to|fell to|rose to)"
PATTERN = re.compile(
    r"(?P<m>(?:[A-Za-z][A-Za-z'&-]*\s+){0,3}[A-Za-z][A-Za-z'&-]*)\s+" + _VERBS +
    r"\s+(?:approximately\s+|about\s+|roughly\s+|around\s+|over\s+|nearly\s+)?"
    r"(?=(?:US\$|[$£€]|USD|GBP|EUR)?\s?\d)", re.IGNORECASE)
_FLOW = re.compile(r"\b(?:per\s+(?:quarter|year|month|annum)|in\s+(?:fy|q[1-4]|h[12]|(?:19|20)\d\d)|"
                   r"during|for\s+the\s+(?:year|quarter|period)|quarterly|annual(?:ly)?|"
                   r"year[- ]on[- ]year|in\s+the\s+(?:year|quarter))\b", re.IGNORECASE)
_STOCK = re.compile(r"\b(?:as\s+(?:of|at)|at\s+the\s+end\s+of|by\s+(?:the\s+end\s+of\s+)?"
                    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|currently|now|today|"
                    r"on\s+hand|in\s+total)\b", re.IGNORECASE)
_UNIT_SUFFIX = re.compile(r"\s*[\(\[].*?[\)\]]\s*$|\s*(?:\$m|£m|€m|usd|gbp|eur|%|\(%\))\s*$",
                          re.IGNORECASE)


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def normalize_key(phrase: str) -> Optional[str]:
    words = [w for w in re.findall(r"[a-z][a-z'&-]*", (phrase or "").lower())]
    while words and words[0] in _MODIFIERS:
        words = words[1:]
    while words and words[0] in _STOP:
        words = words[1:]
    while words and words[-1] in _STOP:
        words = words[:-1]
    if not words or len(words) > 4:
        return None
    return "_".join(_singular(w) for w in words)


class Measures:
    """The measure vocabulary for one memory: static lexicon + derived surfaces."""

    def __init__(self, corpus=None, static_only: bool = False):
        self.surfaces: List[Tuple[str, str]] = list(_SURFACE)       # (surface, key)
        self.kinds: Dict[str, str] = {k: v[0] for k, v in ASPECTS.items()}
        self.vtypes: Dict[str, str] = {k: v[1] for k, v in ASPECTS.items()}
        self.sources: Dict[str, List[str]] = {k: ["lexicon"] for k in ASPECTS}
        if corpus is None or static_only:
            self._index()
            return
        # names of THINGS (not of metrics) never become measures
        self._names = {str(n).casefold() for e, n in corpus.names.items()
                       if n and corpus.types.get(e) != "metric"}
        # cg49: ONE key per figure — the measure dictionary the tables' figures are filed under
        # (observations/measures.py) names prose figures too, so "IT burden" in an analysis and
        # "IT run-rate" in a deck are one measure, and the dictionary's carve-out, subscription
        # and balance-sheet measures are known to the miner without a table heading first
        for surf, key, kind in dictionary_surfaces():
            self.add(surf, "dictionary", key=key, kind=kind)
        for eid, name in corpus.names.items():
            if corpus.types.get(eid) == "metric" and name:
                self.add(str(name), "metric")
        for header in _table_headers(corpus):
            self.add(header, "table")
        for phrase, ctxs in _recurring(corpus).items():
            self.add(phrase, "pattern", ctxs)
        self._index()

    # ── building ─────────────────────────────────────────────────────────────────────────────

    def lexicon_key(self, surface: str) -> Optional[str]:
        """The lexicon key a longer surface folds into — only when every extra word is a plain
        modifier ("total ARR", "annual revenue"). CG 2.8: "won ARR", "ARR churned", "renewal ARR",
        "weighted ARR" are DIFFERENT measures (folding them into ARR paired a segment's won ARR
        with a deal's ARR)."""
        s = " ".join(surface.lower().split())
        for surf, key in _SURFACE:
            if s == surf:
                return key
            if s.endswith(" " + surf) or s.startswith(surf + " "):
                extra = s.replace(surf, " ", 1).split()
                return key if all(w in _MODIFIERS for w in extra) else None
        return None

    def surfaces_of(self, key: str) -> List[str]:
        """Every surface that names measure `key`."""
        return [s for s, k in self.surfaces if k == key]

    def add(self, surface: str, source: str, contexts: Optional[List[str]] = None,
            key: Optional[str] = None, kind: Optional[str] = None) -> None:
        surface = _UNIT_SUFFIX.sub("", surface or "").replace("_", " ").strip()
        if not surface or surface.casefold() in getattr(self, "_names", set()):
            return
        low = " ".join(surface.lower().split())
        known = next((k for s, k in _SURFACE if s == low), None)
        if key is not None and known is None:
            # an explicit key (the measure dictionary): only for a surface the lexicon does not
            # already own, and never over a surface another source added first
            if any(s == low for s, _k in self.surfaces):
                return
            self.surfaces.append((low, key))
            self.sources.setdefault(key, [])
            if source not in self.sources[key]:
                self.sources[key].append(source)
            self.vtypes.setdefault(key, "number")
            self.kinds.setdefault(key, kind or "stock")
            return
        key = known or self.lexicon_key(low) or normalize_key(low)
        if not key or key in _NOT_MEASURES:
            return
        if known is None and any(s == low for s, _k in self.surfaces):
            return
        if not any(s == low for s, _k in self.surfaces):
            self.surfaces.append((low, key))
        self.sources.setdefault(key, [])
        if source not in self.sources[key]:
            self.sources[key].append(source)
        self.vtypes.setdefault(key, "number")
        if key not in self.kinds:
            self.kinds[key] = infer_kind(contexts or [])
        self._index()                       # longest surface first, always ("won arr" > "arr")

    def _index(self) -> None:
        self.surfaces.sort(key=lambda x: -len(x[0]))

    # ── reading ──────────────────────────────────────────────────────────────────────────────

    def aspects_in(self, text: str) -> List[Tuple[str, int, int]]:
        low = text.lower()
        taken: List[Tuple[int, int]] = []
        out = []
        for surf, key in self.surfaces:
            # cg29: the pattern is the escaped literal between boundaries, so a surface that is not
            # a SUBSTRING cannot match — skip it before touching the regex engine (and compile each
            # surface's pattern once: several hundred surfaces overflowed `re`'s cache, so every
            # call recompiled them all — 160 s per extraction on a 280-document memory).
            if surf not in low:
                continue
            for m in _surface_re(surf).finditer(low):
                if any(m.start() < b and a < m.end() for a, b in taken):
                    continue
                taken.append((m.start(), m.end()))
                out.append((key, m.start(), m.end()))
        return sorted(out, key=lambda x: x[1])

    def aspect_in(self, text: str) -> Optional[Tuple[str, int, int]]:
        got = self.aspects_in(text)
        return max(got, key=lambda x: x[2] - x[1]) if got else None

    def kind(self, key: str) -> str:
        return self.kinds.get(key, "state")

    def run_rate_keys(self) -> set:
        """The measures a surface names as a run-rate ("IT run-rate"), but not the bare one."""
        return {k for s, k in self.surfaces
                if ("run rate" in s or "run-rate" in s) and k != "run_rate"}

    def unit_hint(self, key: str) -> Optional[str]:
        """The measure dictionary's unit for a measure it names (currency / count / percent …),
        else None. Only for keys the dictionary itself contributed."""
        if "dictionary" not in self.sources.get(key, ()):
            return None
        try:
            from ..observations.measures import hints
            return hints(key).get("unit")
        except Exception:  # noqa: BLE001
            return None

    def currency(self, key: str) -> bool:
        """An amount of money: the lexicon's money measures and the dictionary's currency ones."""
        from .aspects import MONEY_MEASURES
        if key in MONEY_MEASURES or key == "run_rate":
            return True
        try:
            from ..observations.measures import hints
            return bool(hints(key).get("currency"))
        except Exception:  # noqa: BLE001
            return False

    def vtype(self, key: str) -> str:
        return self.vtypes.get(key, "number")

    def describe(self) -> List[Dict]:
        return sorted(({"key": k, "kind": self.kinds.get(k), "sources": v,
                        "surfaces": sorted({s for s, kk in self.surfaces if kk == k})}
                       for k, v in self.sources.items() if v != ["lexicon"]),
                      key=lambda d: d["key"])


_VARIANTS = (("run rate", "run-rate"), ("one time", "one-time"), ("one off", "one-off"),
             ("stand alone", "stand-alone"), ("full time", "full-time"))
# prose names a few dictionary measures WITH the basis word the dictionary's reader strips
# ("IT run-rate", "standalone operating budget"); the claim's scope still records that word
_BASIS_SURFACES = (("run rate", "run_rate"),        # bare: claims.py re-keys or drops it
                   ("it run rate", "it_run_rate_cost"), ("standalone it run rate", "it_run_rate_cost"),
                   ("standalone run rate", "it_run_rate_cost"),
                   ("standalone operating budget", "it_run_rate_cost"),
                   ("it budget", "it_run_rate_cost"))


@lru_cache(maxsize=1)
def dictionary_surfaces() -> Tuple[Tuple[str, str, str], ...]:
    """(surface, measure id, kind) for every MULTI-WORD synonym of the measure dictionary (single
    words are too often ordinary words in prose: "burn", "stake", "premium"), in the spellings
    prose uses ("run-rate", "one-off"). Kind: a currency measure is a flow (an amount OF a
    period), anything else a stock."""
    from ..observations import measures as OM
    out: Dict[str, Tuple[str, str]] = {}
    seed = [(mid, unit, syns) for mid, unit, _cur, syns in OM._SEED]
    unit_of = {mid: unit for mid, unit, _s in seed}
    pairs = [(s, mid) for mid, _u, syns in seed for s in syns if not s.startswith("=")]
    pairs += list(_BASIS_SURFACES)
    for s, mid in pairs:
        low = " ".join(s.lower().split())
        if len(low.split()) < 2:
            continue
        kind = "flow" if unit_of.get(mid, "currency") == "currency" else "stock"
        forms = {low}
        for a, b in _VARIANTS:
            forms |= {f.replace(a, b) for f in forms}
        for f in sorted(forms):
            out.setdefault(f, (mid, kind))
    return tuple((f, mid, kind) for f, (mid, kind) in sorted(out.items()))


@lru_cache(maxsize=50_000)
def _surface_re(surf: str):
    return re.compile(rf"(?<![\w-]){re.escape(surf)}(?![\w-])")


def infer_kind(contexts: List[str]) -> str:
    flow = sum(1 for c in contexts if _FLOW.search(c))
    stock = sum(1 for c in contexts if _STOCK.search(c))
    return "flow" if flow > stock else "stock"


def _table_headers(corpus) -> List[str]:
    try:
        from ..tabular import service as T
        out = []
        from .aspects import header_measure
        for t in T.list_tables(corpus.s):
            for c in t.get("columns") or []:
                if (c.get("type") or "").upper() in ("INTEGER", "REAL"):
                    h = str(c.get("label") or c.get("name") or "")
                    # CG 2.8: a topic heading ("Resilience", "Hiring") is not a measure
                    if header_measure(h, c.get("type"))[0]:
                        out.append(h)
        return out
    except Exception:  # noqa: BLE001
        return []


def _recurring(corpus) -> Dict[str, List[str]]:
    """{phrase: [sentence contexts]} for "<measure> of/was/is <number>" phrases that recur in at
    least MIN_DOCS documents."""
    from .claims import sentences
    seen: Dict[str, Dict[str, List[str]]] = {}
    for doc_id, d in corpus.docs.items():
        for _a, _b, sent in sentences(d["text"]):
            for m in PATTERN.finditer(sent):
                after = sent[m.end():m.end() + 12]
                if re.match(r"\s*(?:19|20)\d\d\b", after) and not re.match(
                        r"\s*(?:19|20)\d\d\s*(?:[a-z%]|\d)", after, re.I):
                    continue                   # "... end of 2025": a year, not a quantity
                phrase = _measure_tail(m.group("m"), m.start("m") == 0)
                if phrase and phrase.lower() not in corpus_names(corpus):
                    seen.setdefault(phrase.lower(), {}).setdefault(doc_id, []).append(sent)
    return {p: [c for cs in docs.values() for c in cs] for p, docs in seen.items()
            if len(docs) >= MIN_DOCS}


_VERBISH = {"generated", "reported", "recorded", "posted", "produced", "had", "has", "have",
            "employs", "employed", "operates", "operated", "supplies", "made", "makes", "saw",
            "delivered", "achieved", "shipped", "sold", "reached", "raised", "paid", "spent"}


def _measure_tail(words_text: str, sentence_initial: bool) -> Optional[str]:
    """The measure words right before the verb: lower-case content words, read leftwards until a
    name (capitalised), a function word or a verb — "Fenwick Foods generated sales" -> "sales",
    "Net revenue retention" (sentence-initial) -> "net revenue retention"."""
    words = words_text.split()
    tail: List[str] = []
    for i in range(len(words) - 1, -1, -1):
        if words[i].lower() in _MODIFIERS:
            break
        w = words[i]
        lw = w.lower().strip("'")
        cap = w[:1].isupper()
        if lw in _STOP or lw in _VERBISH or lw.endswith("'s"):
            break
        if cap and not (i == 0 and sentence_initial):
            break
        tail.insert(0, lw)
    if not tail or len(tail) > 4:
        return None
    return " ".join(tail)


def corpus_names(corpus) -> set:
    got = getattr(corpus, "_name_set", None)
    if got is None:
        got = {str(n).casefold() for e, n in corpus.names.items()
               if n and corpus.types.get(e) != "metric"}
        corpus._name_set = got
    return got
