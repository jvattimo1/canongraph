"""Recency in search / Ask / context packs: a TIE-BREAK among comparably relevant passages.

WHY NOT A MULTIPLIER. The old opt-in time-decay (server `_recency_factors`) multiplied the fused
RRF score by up to 2x, which is far wider than the ~1.3x spread of relevance in a pool, and was
measured evicting the only passage that answered a query. This does something much narrower:

  1. Walk the ranked list (after fusion, the reranker and source reliability) and cut it into
     BANDS of comparable relevance: a passage joins the current band while its score is within
     MARGIN of the band's first (best) passage.
       * reranked (cross-encoder logits): MARGIN_LOGIT = 1.0 logit (CG_RECENCY_MARGIN_LOGIT)
       * fused only (RRF scores): MARGIN_RRF = 3% of the band leader's score (CG_RECENCY_MARGIN_RRF)
  2. Inside a band, DATED passages are re-ordered newest first (by their document's "as of"
     date — interval end, then start); UNDATED passages keep their exact slots; equal dates keep
     relevance order.
  2b. OUT OF DATE (reranked only): a confidently relevant passage (logit ≥ RELEVANT_LOGIT = 4.6,
     p(relevant) ≥ 0.99) from a document at least the older-document gap (18 months) older than
     a confidently relevant passage within RELEVANT_SPAN = 2.5 logits below it gives way to it.
     Measured: a 2021 "600 employees" sentence scored 9.0 and a 2026 "headcount reached 1,150
     staff" 6.8 — both certainly answers, 2.3 logits apart on phrasing alone. Limited to the
     out-of-date gap because a wider band cost answer-bearing recall@1 (13/14) and +10%
     tokens-to-answer when every eval document was given a RANDOM date (the adversarial stress
     run; see the 2.6 report) — with the gap it costs neither.

  3. NOT AT ALL when the QUESTION is about a time: it names a date or period ("revenue in FY2020",
     "Q3", "in 2021", "as of March") or asks about the past ("originally", "previously", "at the
     time", "historically"). Measured on the labelled corpus: "What was revenue in FY2020?" put
     the FY2025 figure first with the tie-break on (the cross-encoder scores FY2020 and FY2025
     sentences within 0.3 logit of each other) — the tie-break must not answer a question about
     2020 with 2025's number. A time-scoped question is left to relevance.

So recency can only swap passages the ranker already judged about equally relevant. A passage
that is clearly the best match stays first however old it is, and nothing is dropped by it —
except that a newer passage just past the cut can trade places with an equally relevant older one
at the cut (band-mates are, by construction, comparably relevant). CG_RECENCY_TIEBREAK=off
restores the pure relevance order. Measured: scripts/eval/doc_dates_eval.py (retrieval part) and
the standing retrieval evals (tests/eval/eval.py, tokens_to_answer) — see the 2.6 report.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, List, Optional, Tuple

MARGIN_LOGIT = 1.0
RELEVANT_LOGIT = 4.6
RELEVANT_SPAN = 2.5
MARGIN_RRF = 0.03


def enabled() -> bool:
    return os.getenv("CG_RECENCY_TIEBREAK", "on").strip().lower() not in ("0", "off", "false",
                                                                          "no")


_PAST_WORDS = None


def query_is_dated(query: str) -> bool:
    """Does the question itself name a time (a date, a period, a fiscal label, a quarter) or ask
    about the past? Then recency must not re-order its answers."""
    global _PAST_WORDS
    import re
    from . import parse as P
    q = query or ""
    if P.find(q):
        return True
    if _PAST_WORDS is None:
        _PAST_WORDS = re.compile(
            r"\b(?:Q[1-4]|H[12]|FY\s?\d{2,4}|originally|original|previous(?:ly)?|former(?:ly)?|"
            r"historic(?:al|ally)?|at\s+the\s+time|back\s+in|in\s+the\s+past|used\s+to|"
            r"as\s+(?:of|at)|last\s+year|prior|first|earliest|oldest|then)\b", re.IGNORECASE)
    return bool(_PAST_WORDS.search(q))


def _env(name: str, default: float) -> float:
    try:
        v = os.getenv(name)
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def _comparable(leader: float, score: float, reranked: bool) -> bool:
    if reranked:
        return (leader - score) <= _env("CG_RECENCY_MARGIN_LOGIT", MARGIN_LOGIT)
    if leader <= 0:
        return leader == score
    return (leader - score) <= _env("CG_RECENCY_MARGIN_RRF", MARGIN_RRF) * leader


def tiebreak(ranked: List[Dict], key_of: Callable[[Dict], Optional[Tuple]], reranked: bool,
             score_key: str = "score") -> Tuple[List[Dict], int]:
    """(re-ordered list, how many passages moved). `key_of(passage)` returns the passage's date
    sort key (newer = larger) or None when undated. Pure; stable."""
    if not ranked:
        return ranked, 0
    out: List[Dict] = []
    i = 0
    n = len(ranked)
    while i < n:
        lead = float(ranked[i].get(score_key) or 0.0)
        j = i + 1
        while j < n and _comparable(lead, float(ranked[j].get(score_key) or 0.0), reranked):
            j += 1
        band = ranked[i:j]
        slots = [k for k, p in enumerate(band) if key_of(p) is not None]
        if len(slots) > 1:
            dated = [band[k] for k in slots]
            # stable: newest first, equal dates keep their relevance order
            dated_sorted = sorted(enumerate(dated), key=lambda t: (tuple(-x if isinstance(x, int)
                                                                         else 0 for x in
                                                                         key_of(t[1])[:2]),
                                                                   t[0]))
            band = list(band)
            for k, (_, p) in zip(slots, dated_sorted):
                band[k] = p
        out.extend(band)
        i = j
    if reranked:
        out = _out_of_date_pass(out, key_of, score_key)
    moved = sum(1 for a, b in zip(ranked, out) if a is not b)
    return out, moved


def _out_of_date_pass(ranked: List[Dict], key_of, score_key: str) -> List[Dict]:
    """Rule 2 (reranked lists only): a confidently relevant passage (logit ≥ RELEVANT_LOGIT)
    whose document is OUT OF DATE next to a confidently relevant passage just below it (within
    RELEVANT_SPAN logits) from a document dated at least the older-document gap later (the same
    rule that badges a document "older") gives way to it."""
    from .staleness import superseded_by_date
    rel = _env("CG_RECENCY_RELEVANT_LOGIT", RELEVANT_LOGIT)
    span = _env("CG_RECENCY_RELEVANT_SPAN", RELEVANT_SPAN)
    out = list(ranked)

    def iv(p):
        k = key_of(p)
        return (k[1], k[0]) if k else None
    i = 0
    while i < len(out):
        a = out[i]
        sa = float(a.get(score_key) or 0.0)
        if sa < rel or iv(a) is None:
            i += 1
            continue
        best = None
        for j in range(i + 1, len(out)):
            sb = float(out[j].get(score_key) or 0.0)
            if sb < rel or sa - sb > span:
                break
            if iv(out[j]) and superseded_by_date(iv(a), iv(out[j])) == "a_then_b":
                best = j
                break
        if best is None:
            i += 1
            continue
        out.insert(i, out.pop(best))
        i += 1
    return out
