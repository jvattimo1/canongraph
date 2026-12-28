"""Deterministic entity linking: which known entities does a piece of text name?

WHY THIS EXISTS. Retrieval could only walk from a passage into the graph through two doors:
accepted EVIDENCE (a reviewer-approved span) and caller-supplied document LINKS. Most real facts
have neither — an agent that writes "Dana Reyes leads Project Bluefin" through `ingest` supplies no
span, and an uploaded file supplies no links — so, measured on a real five-document memory, every
`search` passage came back with `mentions: []` and the graph prior never fired. The app papered over
it by name-matching on the client. That belongs here, once, deterministically.

WHAT IT IS. A dictionary match, no model: every entity contributes its SURFACE FORMS (its `name`,
its identity-key value when the type has exactly one resolution key, and every natural-key/alias
identifier that resolves to it), and a text is scanned token by token for the LONGEST form starting
at each position. Replay-deterministic by construction — the output is a pure function of the
materialized entities and the text — so a rebuild from the log reproduces exactly the rows an
incremental projection wrote (tested).

NORMALIZATION is the identity normalization (`LogStoreBase._normalize`: NFKC + casefold), applied
per TOKEN so offsets stay in the ORIGINAL text. Tokens are `\\w+` runs, which gives word boundaries
for free: "Aspen" never matches inside "Aspendale", and "harbor-route" (a slug key) matches
"Harbor Route".

WHAT IS NOT A SURFACE FORM, and why:
  * shorter than 3 characters ("AI", "HR") — at that length a form matches ordinary prose more
    often than it names the entity (the graph prior learned this first; same bound);
  * made only of digits ("2024", "4471") — a number is a value, not a name, and a year would link
    every dated sentence;
  * made only of stopwords ("The Company", "It") — no information;
  * a COMPOSITE key's parts — a person keyed by (name, employer) must not be linked wherever the
    employer's name appears.

AMBIGUITY — THE DECISION. A form that belongs to more than one entity (the same name under two
types — "Aspen" the project and "Aspen" the organization — or two same-type entities awaiting a
merge) is NOT linked in stored chunk mentions. It still CONSUMES its span, so a shorter unambiguous
form inside it ("Aspen" inside an ambiguous "Aspen Labs") cannot link by accident. Why skip rather
than record at a lower weight: a stored mention is what the graph arm EXPANDS from; a wrong link is
not a mildly weaker signal, it is a seed that walks one to two hops into a wrong neighbourhood and
promotes passages about the wrong thing, with the error amplified by fan-out. A skipped link is a
miss — the passage is still found by the text arms — which is the fail-closed direction every
ranking signal in this engine takes. Query-side linking (`link_query`) is different: it reports
every candidate of an ambiguous form, because there the caller asked about that name and the arm
only reorders passages that the text arms also see.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

MIN_FORM_CHARS = 3
# Longest surface form considered, in tokens. Names longer than this are sentences, not names.
MAX_FORM_TOKENS = 8

_TOKEN = re.compile(r"\w+", re.UNICODE)

# Deliberately small: only words that can never carry identity on their own. A form made ONLY of
# these is not linked; a form CONTAINING one ("Bank of America") is, as a whole.
STOPWORDS: FrozenSet[str] = frozenset("""
a an and are as at be been but by can could did do does for from had has have he her his how i
if in into is it its me my no not of on or our she so than that the their them then there these
they this those to up us was we were what when where which who whom whose why will with would you
your all any each few more most other some such only own same too very just new one two three
company project person team group inc llc ltd corp co org
""".split())


@lru_cache(maxsize=200_000)
def norm_token(tok: str) -> str:
    """The identity normalization applied to ONE token (NFKC + casefold). Memoized: a pure
    function of the string, called once per token of every chunk the linker reads (cg29)."""
    return unicodedata.normalize("NFKC", tok).casefold()


def tokenize(text: str) -> List[Tuple[str, int, int]]:
    """`[(normalized token, start, end)]` with offsets into the ORIGINAL `text`."""
    return [(norm_token(m.group(0)), m.start(), m.end()) for m in _TOKEN.finditer(text or "")]


def form_tokens(form) -> Optional[Tuple[str, ...]]:
    """The token tuple a surface form matches as, or None when it is not linkable (see the module
    docstring for each rule)."""
    if not isinstance(form, str):
        return None
    toks = tuple(t for t, _s, _e in tokenize(form))
    if not toks or len(toks) > MAX_FORM_TOKENS:
        return None
    if len("".join(toks)) < MIN_FORM_CHARS:
        return None
    if all(t.isdigit() for t in toks):
        return None
    if all(t in STOPWORDS for t in toks):
        return None
    return toks


@dataclass(frozen=True)
class Match:
    start: int                    # offsets into the scanned text
    end: int
    entity_ids: Tuple[str, ...]   # sorted; more than one => ambiguous
    surface: str                  # the text as written

    @property
    def ambiguous(self) -> bool:
        return len(self.entity_ids) > 1


@dataclass
class Dictionary:
    """token-tuple -> the entity ids that own that surface form."""
    forms: Dict[Tuple[str, ...], Set[str]] = field(default_factory=dict)
    types: Dict[str, str] = field(default_factory=dict)
    max_len: int = 0
    # cg29: first token -> the longest form that starts with it. `scan` consults it before
    # building any candidate tuple, so a position whose token begins no form costs one dict
    # lookup instead of up to `max_len` tuple builds. Exactly the same matches (a form can only
    # match where its first token occurs, and never be longer than the longest form starting so).
    first: Dict[str, int] = field(default_factory=dict)

    def add(self, entity_id: str, entity_type: str, form) -> None:
        toks = form_tokens(form)
        if toks is None or not entity_id:
            return
        self.forms.setdefault(toks, set()).add(entity_id)
        self.types[entity_id] = entity_type
        if len(toks) > self.max_len:
            self.max_len = len(toks)
        if len(toks) > self.first.get(toks[0], 0):
            self.first[toks[0]] = len(toks)

    def forms_of(self, entity_ids: Iterable[str]) -> List[Tuple[str, ...]]:
        want = set(entity_ids)
        return [f for f, ids in self.forms.items() if ids & want]

    def __len__(self) -> int:
        return len(self.forms)


def build_dictionary(entries: Iterable[Tuple[str, str, object]]) -> Dictionary:
    """`entries` = `(entity_id, entity_type, surface form)`; see LogStoreBase.link_surface_forms."""
    d = Dictionary()
    for eid, etype, form in entries:
        d.add(eid, etype, form)
    return d


def scan(text: str, d: Dictionary) -> List[Match]:
    """Leftmost-longest dictionary matches over `text`, ambiguous ones included (flagged).

    At each token position the LONGEST form starting there wins and its tokens are consumed —
    "Ridgeline Analytics" is one match, never "Ridgeline Analytics" plus a separate "Analytics"."""
    if not d.forms or not text:
        return []
    toks = tokenize(text)
    words = [t for t, _s, _e in toks]
    first = d.first
    if not first:                                      # a Dictionary filled without `add`
        for f in d.forms:
            if len(f) > first.get(f[0], 0):
                first[f[0]] = len(f)
    out: List[Match] = []
    i, n = 0, len(toks)
    while i < n:
        hit = None
        longest = first.get(words[i], 0)
        for L in range(min(longest, n - i), 0, -1):
            key = tuple(words[i:i + L])
            ids = d.forms.get(key)
            if ids:
                hit = (L, ids)
                break
        if hit is None:
            i += 1
            continue
        L, ids = hit
        start, end = toks[i][1], toks[i + L - 1][2]
        out.append(Match(start, end, tuple(sorted(ids)), text[start:end]))
        i += L
    return out


def link_chunk(text: str, d: Dictionary) -> List[Match]:
    """Stored-mention linking: unambiguous matches only (see AMBIGUITY in the module docstring)."""
    return [m for m in scan(text, d) if not m.ambiguous]


def link_query(text: str, d: Dictionary) -> List[Match]:
    """Query-side linking: every match, ambiguous ones included — the caller named it."""
    return scan(text, d)


def first_spans(matches: Sequence[Match]) -> Dict[str, Tuple[int, int]]:
    """`{entity_id: (start, end)}` of each entity's FIRST occurrence — one stored row per
    (chunk, entity); every span is recomputed on read where it is needed (search annotation)."""
    out: Dict[str, Tuple[int, int]] = {}
    for m in matches:
        for eid in m.entity_ids:
            out.setdefault(eid, (m.start, m.end))
    return out


def may_contain(text_folded: str, forms: Sequence[Tuple[str, ...]]) -> bool:
    """Cheap PREFILTER for incremental maintenance: could `text_folded` (already `norm_token`-ed as
    a whole) contain any of `forms`? A superset test — every token of some form occurs as a
    substring — never a false negative, so a document it rejects provably links none of them."""
    for f in forms:
        if all(t in text_folded for t in f):
            return True
    return False
