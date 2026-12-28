"""Relation filling by ENGINE-ENUMERATED PAIRS: the engine picks the two entities and the sentence;
the model only says which relation (if any) that sentence states between them.

WHY (CanonGraph 2.1, measured). The first fill design asked the model, per salient entity, to
propose (head, rel, tail) triples with a quote. On the e2e corpus its relation precision was 21%
(3 of 14 right), and every one of the 13 quotes the names-only check rejected was the model
pairing the WRONG entities ("Routewise competes_with Axlebridge" quoted from a sentence naming
only Routewise). Choosing the pair is exactly what a 4B model is bad at and what the engine can do
deterministically: two entities either co-occur in a sentence or they do not.

THE PROCEDURE
  1. For each sentence of a chunk (coref.paragraphs/sentences — never across a heading), collect
     the entities it NAMES (the spotter's entities, every whole-word occurrence) or REFERS to
     (a coref.py reference at or above `coref.bar()`).
  2. Every unordered pair of distinct entities in that sentence whose types the topology connects
     in either direction is a candidate — nothing else is ever asked.
  3. ONE question per (pair, sentence): the sentence (references annotated "It [= Harbor
     Analytics]"), and lettered options — one per legal (relation, direction), a SYMMETRIC relation
     once — plus Z = none. Scored in one forward pass (`llm.score`, JEV-style): the restricted
     softmax over the letters is the graded answer.
  4. The argmax is kept when it is not Z and its probability is at least `CG_PAIR_MIN` (0.5).
     The quote is the sentence the engine chose — located by construction, never the model's text.

THE TWO CONVENTIONS IN THE PROMPT were chosen on the e2e + anaphora corpora (scripts/pairs_eval.py)
from four variants, BEFORE scoring the blind held-out corpus: without them the model filed a former
employer ("joined from Cortland Freight") as works_at and read attendee lines ("Victor Hale
(Northbeam Ventures)") as stating nothing. They are document conventions, not corpus facts.

SYMMETRY. The topology has no symmetric flag; a relation is treated as symmetric when its key
ends in `_with` (competes_with, partners_with…) or is `knows`/`related_to`, or when a topology
declares `symmetric: true` on it. Asymmetric relations between two entities of the same type get
one option per direction; that is how direction is asked — in the same question, not a second one.

Pure planning, like fill.py: no store, no append. `score(prompt, labels)` is `llm.score`.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .. import coref as _coref
from .common import env_float, env_int

TASK = "extract.pair"
NONE = "Z"
_LETTERS = [c for c in string.ascii_uppercase if c != NONE]
_SYMMETRIC_KEYS = frozenset({"knows", "related_to"})

PROMPT = """Sentence: "{sentence}"

Entities: {x} ({xt}) and {y} ({yt}).

A list entry such as "Name (Organization)" or "Name, Organization" states that the person works \
at that organization. "joined from X", "previously at X" or "formerly of X" means the person no \
longer works at X.

Which of these does the sentence itself state? Choose only what the sentence says, not what is \
likely or implied by other sentences.
{options}
{none}. none of these — the sentence states no such relationship between them

Answer with one letter."""


def min_p() -> float:
    return env_float("CG_PAIR_MIN", 0.5)


def max_pairs() -> int:
    return env_int("CG_CONDUCTOR_MAX_PAIRS", 150)


def symmetric(rel) -> bool:
    key = getattr(rel, "key", "") or ""
    return bool(getattr(rel, "symmetric", False)) or key.endswith("_with") or \
        key in _SYMMETRIC_KEYS


@dataclass
class Option:
    rel_key: str
    head: str            # entity name at the relation's `from` end
    tail: str
    from_type: str
    to_type: str
    text: str            # "Samuel Ortega works at Meridian Freight"


@dataclass
class Pair:
    start: int           # the sentence, chunk-relative
    end: int
    x: str
    y: str
    xt: str
    yt: str
    refs: List[Any] = field(default_factory=list)   # coref.Reference for an end that is referred to
    options: List[Option] = field(default_factory=list)
    list_entry: bool = False     # the unit is one entry of a labelled list line


def _phrase(rel, head: str, tail: str) -> str:
    verb = rel.key.replace("_", " ")
    desc = " ".join(str(getattr(rel, "description", "") or "").split())
    return f"{head} {verb} {tail}" + (f" — {desc}" if desc else "")


def legal_options(topo, x: str, xt: str, y: str, yt: str) -> List[Option]:
    out: List[Option] = []
    for r in getattr(topo, "relationships", []) or []:
        ends = []
        if (r.from_, r.to) == (xt, yt):
            ends.append((x, y))
        if (r.from_, r.to) == (yt, xt) and (xt != yt or not symmetric(r)):
            ends.append((y, x))
        for h, t in ends:
            if (h, t) == (y, x) and xt == yt and symmetric(r):
                continue
            out.append(Option(r.key, h, t, r.from_, r.to, _phrase(r, h, t)))
    return out[:len(_LETTERS)]


def enumerate_pairs(text: str, cands: Sequence[Dict], topo,
                    coref_result=None) -> List[Pair]:
    """Every (sentence, entity pair) the engine will ask about, in text order."""
    ents = [(c["name"], c.get("type")) for c in cands if c.get("name") and c.get("type")]
    type_of = {n: t for n, t in ents}
    mentions = _coref.find_mentions(text, ents)
    bar = _coref.bar()
    refs = [r for r in (coref_result.references if coref_result else [])
            if r.confidence >= bar and r.name in type_of]
    out: List[Pair] = []
    for pa, pb in _coref.paragraphs(text):
        units = []
        for sa, sb in _coref.sentences(text, pa, pb):
            segs = segments(text, sa, sb)
            entry = bool(_LABEL_LINE.match(text, sa)) and "\n" not in text[sa:sb]
            units += [(x, y, entry) for x, y in segs]
        for a, b, entry in units:
            present: Dict[str, Optional[Any]] = {}
            first: Dict[str, int] = {}
            for m in mentions:
                if a <= m.start and m.end <= b:
                    present[m.name] = None                     # named: no reference needed
                    first.setdefault(m.name, m.start)
            for r in refs:
                if a <= r.start and r.end <= b and r.name not in present:
                    present[r.name] = r
                    first.setdefault(r.name, r.start)
            names = sorted(present, key=lambda n: first[n])     # text order: x comes first
            for i in range(len(names)):
                for j in range(i + 1, len(names)):
                    x, y = names[i], names[j]
                    if x.casefold() == y.casefold():
                        continue
                    opts = legal_options(topo, x, type_of[x], y, type_of[y])
                    if not opts:
                        continue
                    out.append(Pair(a, b, x, y, type_of[x], type_of[y],
                                    [present[n] for n in (x, y) if present[n] is not None],
                                    opts, entry))
    return out


def probe(score: Callable[..., Optional[Dict]]) -> Optional[str]:
    """None when `score` can answer a lettered question here; else why not. One forward pass,
    once per document (the token ids themselves are cached by llm.label_token)."""
    try:
        got = score("Answer with the letter A.", _LETTERS + [NONE])
    except ValueError as exc:
        return f"single-token labels unavailable: {exc}"
    except Exception as exc:  # noqa: BLE001 - a scorer that cannot run is a fallback, not a crash
        return f"scorer failed: {type(exc).__name__}: {exc}"
    return None if got else "the model returned no log-probabilities"


_ENTRY_SEP = re.compile(r"\)\s*[,;]\s*")
_LABEL_LINE = re.compile(r"[A-Z][A-Za-z ]{0,30}:[ \t]+")


def segments(text: str, a: int, b: int) -> List[Tuple[int, int]]:
    """The units a pair must co-occur in: the sentence — except a LABELLED LIST LINE ("Present:
    Maya Okonkwo (CEO), …, Victor Hale (Northbeam Ventures)", "Interviewer: Elena Brandt, Kestrel
    Growth Partners"), whose entries are separate units split after each closing parenthesis.

    MEASURED (scripts/pairs_eval.py): asked about a whole attendee line, the model answered "none"
    for every person/organization pair — including the true "Victor Hale (Northbeam Ventures)" —
    and it paired every attendee with every organization on the line. One entry per question
    removes the false candidates and states the true one plainly."""
    m = _LABEL_LINE.match(text, a)
    if not m or "\n" in text[a:b]:
        return [(a, b)]
    out, s = [], m.end()
    for sep in _ENTRY_SEP.finditer(text, s, b):
        out.append((s, sep.start() + 1))
        s = sep.end()
    if s < b:
        e = b
        while e > s and text[e - 1] in " .;,":
            e -= 1
        out.append((s, e))
    return [x for x in out if x[1] > x[0]]


def entry_statement(text: str, p: Pair) -> Optional[Option]:
    """A labelled list entry that is EXACTLY "Name (Organization)" or "Name, Organization" states
    the affiliation by its form — when the topology allows exactly one relation between the two
    types, that relation is the reading, with no model call.

    MEASURED (scripts/pairs_eval.py): asked about "Victor Hale (Northbeam Ventures)" alone, with
    the convention spelled out in the prompt, the 4B model still answered "none" at p = 0.99 — as
    it did for all four such entries across two corpora. The form is not ambiguous; the question
    was. Anything else about the entry ("Gail Morrow, former VP Operations, Frostline Logistics")
    does not match and goes to the model."""
    if not p.list_entry or len(p.options) != 1 or p.refs:
        return None
    seg = " ".join(text[p.start:p.end].split()).rstrip(".;,")
    for a, b in ((p.x, p.y), (p.y, p.x)):
        if seg in (f"{a} ({b})", f"{a}, {b}"):
            return p.options[0]
    return None


def question(text: str, p: Pair) -> Tuple[str, List[str]]:
    sentence = " ".join(_coref.annotate(text, p.start, p.end, p.refs).split())
    letters = _LETTERS[:len(p.options)]
    opts = "\n".join(f"{l}. {o.text}" for l, o in zip(letters, p.options))
    return (PROMPT.format(sentence=sentence, x=p.x, xt=p.xt, y=p.y, yt=p.yt, options=opts,
                          none=NONE), letters + [NONE])


def ask_pair(text: str, p: Pair, score: Callable[..., Optional[Dict]],
             timeout: Optional[float] = None) -> Tuple[Optional[Option], Optional[Dict]]:
    """(the chosen option or None, the raw score) — None option for Z, a low probability, or no
    answer."""
    prompt, labels = question(text, p)
    got = score(prompt, labels, timeout=timeout)
    if not got:
        return None, None
    lab = got.get("label")
    if lab == NONE or lab not in labels:
        return None, got
    if float((got.get("probs") or {}).get(lab) or 0.0) < min_p():
        return None, got
    return p.options[labels.index(lab)], got
