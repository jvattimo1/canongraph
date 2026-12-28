"""Does this deserve a node? — a DIFFERENT question from "is this span a metric?".

WHERE THIS CAME FROM. A user, looking at a graph built from a real document: *"the graph also doesn't
really connect anything and creates a lot of nodes"* and *"it is just creating nodes for everything
vs. relationships or properties."*

⚠️ THE MODEL WAS NOT WRONG, WHICH IS WHY NO THRESHOLD FIXED IT. `person: personnel` came back at
0.99 — "personnel" IS a personhood word, and the model was answering the question it was asked.
`metric: revenue` is genuinely a metric word. `metric: "16 million registered users"` is genuinely a
span about a measure. Five rounds of threshold tuning could not separate these from real facts
because confidence is not the axis they differ on:

    CONFIDENCE answers   "is this span an X?"        — asked, and answered correctly
    SALIENCE  answers    "does this X deserve a node?" — never asked at all

A span extractor returns spans, and a span is a name, so ONE BARE NODE is the natural output of the
pipeline for everything it sees. The shape has to be corrected downstream or every noun in the
document becomes an entity.

⚠️ THIS MODULE ANNOTATES. IT DOES NOT DROP. That is not timidity, it is the standing lesson of this
codebase: the spotter's confident duplicate-fold measured 0.833 precision and ships OFF, because a
silent drop of a real thing is invisible and unrecoverable while a bad row in a queue is neither.
There is also no labelled set yet, so any drop threshold would be an eyeballed guess applied where
being wrong is least visible. Signals are FACTS about the corpus; what to do about them is a
decision, and the decision stays with the reviewer until there is evidence to automate it.

WHAT THE SIGNALS ARE, and why each one is computable without a model:

    repetition    how often this surface recurs ACROSS THE WHOLE DOCUMENT. Something stated once in
                  passing and something the document keeps returning to are different things, and
                  the existing pipeline could not tell them apart because it counted within a CHUNK.
    connected     does it participate in a relationship. A thing that relates to nothing is,
                  structurally, not part of the graph — it is a label sitting next to one.
    valued        does it carry any property beyond its own name. `metric: revenue` with no value is
                  not a fact about anything; `metric: revenue, value: EUR 940m` is.
    proper        capitalisation — already shipped as `spotter.looks_like_a_name`, where it was
                  described as a confidence fix. It was always a salience signal.

⚠️ NO WEIGHTED SCORE, DELIBERATELY. The obvious next move is `0.4*repetition + 0.3*connected + …`,
and those coefficients would be invented. This session has already produced five rounds of numbers
chosen from screenshots; a fabricated composite would be a sixth wearing a formula. Instead the
signals are counted and reported individually, and `rank_key` orders by how MANY independent signals
fire — which needs no coefficients and degrades honestly, because "three signals agree" is a
statement about evidence rather than a tuned number.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence


def _surface(item: Dict) -> str:
    return (item.get("text") or item.get("surface") or "").strip()


def _norm(s: str) -> str:
    """Casefolded, whitespace-collapsed — so "VELCO" and "Velco " count as the same mention.

    Punctuation is NOT stripped: "VELCO," and "VELCO" already normalise together via the split, and
    removing interior punctuation would fold "AT&T" into "ATT" and merge genuinely distinct names."""
    return " ".join((s or "").split()).casefold()


def document_repetition(items: Iterable[Dict]) -> Dict[str, int]:
    """{normalised surface: how many times it was found across the WHOLE document}.

    ⚠️ THE SCOPE IS THE POINT. The pipeline extracts chunk by chunk, so everything it knew about
    recurrence was within one chunk — and a term that appears once per chunk across forty chunks
    looked exactly like a term mentioned once. That is the difference between the subject of a
    document and a word in it, and it was invisible."""
    counts: Dict[str, int] = {}
    for it in items:
        s = _norm(_surface(it))
        if s:
            counts[s] = counts.get(s, 0) + 1
    return counts


def related_surfaces(relations: Iterable[Dict]) -> set:
    """Every surface that appears at either end of an extracted relationship.

    Reads BOTH the endpoint text and the endpoint key, because the relation records may carry either
    depending on whether the endpoint resolved to a known entity yet — and a connectedness signal
    that silently missed half the edges would systematically under-rate exactly the entities that
    are most embedded in the graph."""
    out = set()
    for r in relations or ():
        for side in ("from", "to"):
            for field in (side, f"{side}_text", f"{side}_key", f"{side}_surface"):
                v = r.get(field)
                if isinstance(v, str) and v.strip():
                    out.add(_norm(v))
                elif isinstance(v, dict):
                    for k in ("text", "surface", "key", "name"):
                        if isinstance(v.get(k), str) and v[k].strip():
                            out.add(_norm(v[k]))
    return out


def _carries_value(item: Dict) -> bool:
    """Any property beyond the display name.

    `name` is excluded because every entity has one by construction — counting it would make the
    signal fire for everything and therefore mean nothing."""
    props = item.get("properties") or {}
    if not isinstance(props, dict):
        return False
    return any(k != "name" and str(v or "").strip() for k, v in props.items())


# A span that is ONLY a quantity is a value that lost its subject: "16 million registered users",
# "240 basis points", "EUR 940m". These are the clearest instance of the shape problem — the model
# is asked for a metric, the document states the measure and the number in one breath, and the whole
# phrase arrives as one span because that is what a span extractor does.
#
# ⚠️ REPORTED, NOT REWRITTEN. Splitting "16 million registered users" into name + value is a
# judgement about which half is the measure, and this module does not make judgements — a reviewer
# seeing "looks like a value, not a thing" can fix it in one edit, which is the affordance the
# review queue already has.
# Anchored at the start: a value BEGINS with its number. "Q4 2026" does not, and is a period.
# The number is followed by an optional percent sign, and then — crucially — WHITESPACE before
# whatever it measures. See `looks_like_a_quantity` for why that space carries the whole distinction.
# ⚠️ NO `\s*` BEFORE THE PERCENT SIGN. An earlier version had one, and it silently ate the very
# space the test below depends on — `gap` was then always empty and EVERY quantity read as a name.
# The whitespace must reach `gap` unconsumed to be testable at all.
_LEADING_QUANTITY = re.compile(
    r"^\s*(?:(?P<cur>[€$£])\s*)?\d[\d,.]*%?(?P<gap>\s+)?(?P<rest>.*)$",
    re.IGNORECASE | re.DOTALL)


def looks_like_a_quantity(text: str) -> bool:
    """Does this span LEAD with a number, the way a value does and a name does not?

    ⚠️ "3M" IS A COMPANY, AND TWO VERSIONS OF THIS FLAGGED IT AND ITS FRIENDS. Both were caught by
    tests rather than by reading. `3` followed by `M` parses as "3 million" under any sane quantity
    pattern, and "content after the number" — the obvious second attempt — still swept up 7-Eleven,
    23andMe and 3i Group. Silently down-ranking a target company on a diligence graph is precisely
    the damage this module exists to prevent.

    THE DISTINCTION THAT ACTUALLY HOLDS IS THE SPACE. A measurement separates its number from what
    the number is about; a name runs them together:

        "16 million registered users"   16 · space · what it counts    -> a value
        "240 basis points"              240 · space · its unit         -> a value
        "3.5% churn"                    3.5% · space · its subject     -> a value
        "€940m"                         a currency amount              -> a value
        "3M" · "3i Group" · "23andMe" · "7-Eleven"   digit runs straight into the name -> NOT a value
        "Q4 2026"                       does not begin with a digit    -> a period

    A currency symbol settles it outright. Otherwise the span needs whitespace AND content after the
    number. A bare "1,200" is left alone too: with no subject it is as likely a name or a code as a
    measurement, and this module does not guess where guessing is expensive."""
    m = _LEADING_QUANTITY.match(text or "")
    if not m:
        return False
    if m.group("cur"):
        return True          # a currency amount is a value whatever follows it
    # The space is load-bearing — without it, the digits are part of a name.
    return bool(m.group("gap")) and bool((m.group("rest") or "").strip())


def signals(item: Dict, repetition: Dict[str, int], related: set) -> Dict[str, Any]:
    """The salience evidence for ONE finding — facts, not a verdict.

    `proper` is imported lazily from `spotter` so this module stays importable without the
    extraction stack present, which is most of CI and every test in this file."""
    from .spotter import looks_like_a_name

    surface = _surface(item)
    n = _norm(surface)
    times = repetition.get(n, 0)
    connected = n in related
    valued = _carries_value(item)
    proper = looks_like_a_name(surface)
    quantity = looks_like_a_quantity(surface)

    # Counted, NOT weighted — see the module docstring. "How many independent signals agree" is a
    # statement about evidence; a weighted sum would be a statement about coefficients nobody has
    # measured.
    supporting = sum((times > 1, connected, valued, proper))

    return {
        "repetition": times,
        "connected": connected,
        "valued": valued,
        "proper": proper,
        "looks_like_a_quantity": quantity,
        "signals": supporting,
        # The one combination this codebase has actually SEEN produce junk, stated as a description
        # rather than a decision: mentioned once, attached to nothing, carrying no value, not a
        # name. Every example a user flagged — "Template", "profitability", bare "revenue" — is here,
        # and so is every span that is only a number.
        "isolated": (times <= 1 and not connected and not valued and not proper) or quantity,
    }


def annotate(entities: Sequence[Dict], relations: Optional[Sequence[Dict]] = None) -> List[Dict]:
    """Every finding, with its salience evidence attached under `salience`.

    Takes the WHOLE document's findings at once, because repetition is a property of the document
    and cannot be computed one chunk at a time — which is precisely what the pipeline was doing."""
    rep = document_repetition(entities)
    rel = related_surfaces(relations or ())
    return [{**e, "salience": signals(e, rep, rel)} for e in entities]


def rank_key(item: Dict):
    """Sort key putting the best-evidenced findings first — for ORDERING a review queue.

    ⚠️ ORDERING IS THE SAFE USE OF AN UNCALIBRATED SIGNAL, and that is why this exists before any
    gate does. Re-ordering a queue loses nothing: every row is still there, every row is still
    decidable, and being wrong costs a reader a few seconds of scrolling. Dropping a row on the same
    evidence would be irreversible and invisible. With no labelled set there is no precision-recall
    curve, so the strong use has to wait for the measurement and the weak use does not.

    Ties break on confidence, then on the surface, so the order is TOTAL and stable — a queue that
    reshuffles between two loads of the same data is one people stop trusting."""
    s = item.get("salience") or {}
    return (
        -int(s.get("signals") or 0),
        -int(s.get("repetition") or 0),
        -float(item.get("confidence") or 0.0),
        _norm(_surface(item)),
    )


def summarize(annotated: Iterable[Dict]) -> Dict[str, int]:
    """Counts for the sentence a review surface should lead with.

    D13's rule is that a set being decided is visible and COUNTED before it is pressed. "142 of 171
    of these were mentioned once, connect to nothing and carry no value" is the sentence that turns
    an unreadable queue into a decision — and it is the honest version of the "Accept these 50"
    button, which currently offers a bulk action over whatever happens to be on the page."""
    rows = list(annotated)
    iso = [r for r in rows if (r.get("salience") or {}).get("isolated")]
    return {
        "total": len(rows),
        "isolated": len(iso),
        "connected": sum(1 for r in rows if (r.get("salience") or {}).get("connected")),
        "valued": sum(1 for r in rows if (r.get("salience") or {}).get("valued")),
        "repeated": sum(1 for r in rows if ((r.get("salience") or {}).get("repetition") or 0) > 1),
        "quantities": sum(1 for r in rows
                          if (r.get("salience") or {}).get("looks_like_a_quantity")),
    }
