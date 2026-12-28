"""Reference resolution: which named entity does "she", "the company", "its CFO" point at?

WHY THIS EXISTS (CanonGraph 2.1, "reference resolution"). Relation filling requires the quote that
proves an edge to NAME both endpoints, and prose does not: "She joined the company in 2022", "Its
CFO…", "The firm acquired…". Measured on the e2e corpus, the conductor's quote check
(`conductor/fill.py`, `quote_missing_endpoint`) was the largest single reason a model-read relation
was dropped. The limit was not the model's size — it was the rule.

WHAT IT IS. Deterministic, offline, TRANSPARENT rules over one text (a chunk, or a document) and
the entity mentions already found in it (spotter spans, or linker dictionary matches). Every output
names the rule that produced it and a confidence the rule assigns — not a model probability. There
is no model on this path; an optional adjudicator (`llm_adjudicator`, the local model's one-pass
`llm.score`) may break a tie between candidates the rules could not separate, and is never needed.

THE RULES (rule id -> what it resolves):
  pron.person   he/she/him/her/his/hers/himself/herself -> the one compatible PERSON before it in
                the paragraph. Gender only when the TEXT makes it explicit (an honorific "Mr./Ms."
                before the name, or an earlier unambiguous gendered pronoun for that person) — a
                name is never read as a gender. Two candidates the text cannot separate: unresolved.
  pron.plural   they/them/their -> the one person or organization in scope, at LOW confidence (0.7,
                under the default bar): "they" is at least as often a group as a person.
  pron.it       it/its -> an ORGANIZATION only: sentence-initial "It"/"Its" -> the previous
                sentence's subject when that subject is an organization; mid-sentence -> the one
                organization earlier in the same sentence, with no other noun phrase in between.
                "It is estimated that…" (pleonastic) is skipped.
  org.nominal   "the company / firm / business / target / organisation" -> the one organization in
                the paragraph before it. A restrictive "the company that…" names a new thing.
  def.type      "the <noun>" -> the one earlier entity whose TYPE is that noun ("the product" ->
                a `product`) or whose NAME ends in it ("the platform" -> "Harbor Data Platform").
                Synonyms are deliberately not used for types: "the platform" is not "PostgreSQL".
  role          "the CFO", "its Chief Technology Officer", "Harbor's CTO" -> the one person the
                DOCUMENT says holds that role ("Daniel Ferreira (CFO)", "X is the CFO", "X, CFO,").
                Predicative ("is the CFO", "as CFO") and appositive ("the CFO, Dana Reyes") uses are
                not references and are skipped.

SCOPE. Within a paragraph; a sentence boundary is crossed only when exactly one candidate is in
scope; NEVER across a heading (a heading starts a new section and a new paragraph). Role holders
are the exception — a role is a fact the document states once and uses anywhere, so they are read
from the whole text given. Pronouns inside quotation marks are not resolved (the speaker's "he" is
not the narrator's), and a pronoun in a leading subordinate clause whose name comes later in the
sentence ("Before she joined Harbor, Maya…") is cataphora and left unresolved.

AMBIGUITY -> UNRESOLVED. An unresolved reference is a miss (the relation is not verified, the
passage is still found by text search); a wrong one is a citation that proves the wrong fact. Every
rule fails in the unresolved direction, and `Result.unresolved` says why for each.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

PERSON, ORG = "person", "org"

DEFAULT_BAR = 0.8

# Type keys (or their last `_`-separated token) that denote a person / an organization. A topology
# names its own types; these are the common spellings, and `type_class` is the one place they live.
PERSON_TYPES = frozenset("""person people individual contact employee executive founder
stakeholder member advisor_person candidate""".split())
ORG_TYPES = frozenset("""organization organisation company org firm business vendor customer
investor competitor fund bank client partner supplier acquirer sponsor lender institution agency
target portfolio_company""".split())

ORG_NOUNS = ("company", "firm", "business", "target", "organisation", "organization")

_SUBORDINATORS = frozenset("""before after when while although though since as if once until
because whereas unless""".split())
_COMPOUND_HEADS = frozenset("""team teams website site name names board account accounts office
offices headquarters strategy policy policies plan plans roadmap data database logo brand culture
size value valuation revenue revenues report reports filing filings owner owners founder founders
staff employees management executives leadership share shares stock debt model standard profile
overview page email address manager managers lead leads owner group level wide-area contract
contracts pipeline budget budgets launch release team's documentation architecture engineers
engineering support pricing price prices tier tiers user users customers roadmap version""".split())
_PREDICATIVE = frozenset("""is was are were be been being as remains remained became becomes
become named appointed serves served acting interim""".split())
_ABBREV = ("Mr.", "Mrs.", "Ms.", "Dr.", "Prof.", "Inc.", "Ltd.", "Co.", "Corp.", "St.", "e.g.",
           "i.e.", "vs.", "U.S.", "No.", "Jr.", "Sr.")
_HONORIFIC = re.compile(r"(?:\b(Mr|Mrs|Ms|Miss|Sir|Dame|Lady|Lord)\.?\s+)$")
_GENDER_OF_HONORIFIC = {"mr": "m", "sir": "m", "lord": "m",
                        "mrs": "f", "ms": "f", "miss": "f", "dame": "f", "lady": "f"}

_PRONOUNS = {"he": ("m", PERSON), "him": ("m", PERSON), "his": ("m", PERSON),
             "himself": ("m", PERSON),
             "she": ("f", PERSON), "her": ("f", PERSON), "hers": ("f", PERSON),
             "herself": ("f", PERSON),
             "they": (None, "plural"), "them": (None, "plural"), "their": (None, "plural"),
             "theirs": (None, "plural"), "themselves": (None, "plural"),
             "it": (None, ORG), "its": (None, ORG), "itself": (None, ORG)}
_PRON_RE = re.compile(r"\b(" + "|".join(sorted(_PRONOUNS, key=len, reverse=True)) + r")\b",
                      re.IGNORECASE)
_PLEONASTIC = re.compile(r"^it\s+(?:is|was|has been|had been|will be|would be|seems|seemed|"
                         r"appears|appeared|remains)\s+(?:\w+\s+){0,3}?(?:that|to|whether)\b",
                         re.IGNORECASE)
_ORG_NOM_RE = re.compile(r"\b(the|this)\s+(" + "|".join(ORG_NOUNS) + r")\b", re.IGNORECASE)
_DEF_RE = re.compile(r"\b(the|this)\s+([a-z][a-z\-]+)\b", re.IGNORECASE)
_ACRONYM_ROLES = ("CEO", "CFO", "CTO", "COO", "CRO", "CMO", "CPO", "CIO", "CISO", "CHRO", "CCO",
                  "CSO", "CDO")
_ROLE_PHRASE = (r"(?:" + "|".join(_ACRONYM_ROLES) + r"|Chief(?:\s+[A-Z][a-z]+){1,3}\s+Officer"
                r"|President|Chair(?:man|woman|person)?|General\s+Counsel)")
_ROLE_RE = re.compile(r"\b" + _ROLE_PHRASE + r"\b")
_WORD = re.compile(r"[A-Za-z][\w'’\-]*")


# ── the public shapes ──────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Mention:
    """A NAMED mention of an entity: `text[start:end] == surface` names `name` (of `etype`)."""
    start: int
    end: int
    name: str
    etype: str
    entity_id: Optional[str] = None


@dataclass(frozen=True)
class Reference:
    """A resolved reference: `text[start:end]` ("She") refers to `name` (named at ante_start..)."""
    start: int
    end: int
    surface: str
    rule: str
    name: str
    etype: str
    ante_start: int
    ante_end: int
    confidence: float
    entity_id: Optional[str] = None
    adjudicated: bool = False

    def as_dict(self) -> Dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass(frozen=True)
class Unresolved:
    start: int
    end: int
    surface: str
    rule: str
    reason: str
    candidates: Tuple[str, ...] = ()


@dataclass
class Result:
    references: List[Reference] = field(default_factory=list)
    unresolved: List[Unresolved] = field(default_factory=list)

    def within(self, a: int, b: int, min_conf: Optional[float] = None) -> List[Reference]:
        """Resolved references wholly inside [a, b) at or above the bar."""
        bar_ = bar() if min_conf is None else min_conf
        return [r for r in self.references if a <= r.start and r.end <= b and r.confidence >= bar_]

    def refers_to(self, a: int, b: int, name: str,
                  min_conf: Optional[float] = None) -> Optional[Reference]:
        """The strongest reference inside [a, b) whose antecedent is `name` (case-insensitive)."""
        want = _fold(name)
        hits = [r for r in self.within(a, b, min_conf) if _fold(r.name) == want]
        return max(hits, key=lambda r: (r.confidence, -r.start)) if hits else None


def enabled() -> bool:
    """`CG_COREF` (default on). Off restores the both-names-in-the-quote rule exactly."""
    return (os.getenv("CG_COREF") or "on").strip().lower() not in ("0", "off", "false", "no")


def bar() -> float:
    """The confidence a reference needs to count as naming its antecedent (`CG_COREF_MIN`)."""
    try:
        v = os.getenv("CG_COREF_MIN")
        return float(v) if v not in (None, "") else DEFAULT_BAR
    except ValueError:
        return DEFAULT_BAR


def type_class(etype: Optional[str]) -> Optional[str]:
    """PERSON / ORG / None for a topology type key."""
    k = (etype or "").strip().lower()
    if not k:
        return None
    last = re.split(r"[_\-\s]+", k)[-1]
    if k in PERSON_TYPES or last in PERSON_TYPES:
        return PERSON
    if k in ORG_TYPES or last in ORG_TYPES:
        return ORG
    return None


def _fold(s: str) -> str:
    return " ".join((s or "").casefold().split())


# ── finding named mentions ─────────────────────────────────────────────────────────────────────

def find_mentions(text: str, entities: Iterable[Tuple]) -> List[Mention]:
    """Every whole-word occurrence of each entity's name in `text` — `entities` are
    `(name, etype)` or `(name, etype, entity_id)`. Leftmost-longest: "Harbor Analytics" is one
    mention, never also "Harbor". Case-sensitive for single-token names (so "Harbor" the name is
    not "harbor" the noun), case-insensitive for longer ones."""
    by_name: Dict[str, Tuple[str, str, Optional[str]]] = {}
    for ent in entities:
        name, etype = (ent[0] or "").strip(), ent[1]
        eid = ent[2] if len(ent) > 2 else None
        if len(name) >= 2 and name not in by_name:
            by_name[name] = (name, etype, eid)
    spans: List[Tuple[int, int, str]] = []
    for name in sorted(by_name, key=len, reverse=True):
        flags = 0 if " " not in name else re.IGNORECASE
        for m in re.finditer(r"(?<![\w])" + re.escape(name) + r"(?![\w])", text or "", flags):
            if any(not (m.end() <= a or b <= m.start()) for a, b, _n in spans):
                continue
            spans.append((m.start(), m.end(), name))
    out = [Mention(a, b, by_name[n][0], by_name[n][1], by_name[n][2]) for a, b, n in spans]
    return sorted(out, key=lambda m: (m.start, m.end))


# ── segmentation ───────────────────────────────────────────────────────────────────────────────

_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+\S.*$", re.MULTILINE)


def paragraphs(text: str) -> List[Tuple[int, int]]:
    """[(start, end)] of paragraphs: blank-line separated, and a heading line is always its own
    block — so nothing after a heading can reach back before it."""
    cuts = [0, len(text)]
    for m in re.finditer(r"\n[ \t]*\n", text):
        cuts += [m.start(), m.end()]
    for m in _HEADING.finditer(text):
        cuts += [m.start(), m.end()]
    cuts = sorted(set(cuts))
    out = []
    for a, b in zip(cuts, cuts[1:]):
        seg = text[a:b]
        if not seg.strip() or _HEADING.fullmatch(seg.strip("\n")):
            continue
        lead = len(seg) - len(seg.lstrip())
        out.append((a + lead, a + len(seg.rstrip())))
    return out


def sentences(text: str, a: int, b: int) -> List[Tuple[int, int]]:
    """[(start, end)] of the sentences of text[a:b]; a newline is always a boundary."""
    out, s = [], a
    i = a
    while i < b:
        ch = text[i]
        boundary = False
        if ch == "\n":
            boundary = True
            end = i
        elif ch in ".!?" and (i + 1 >= b or text[i + 1].isspace() or text[i + 1] in "\"'”’"):
            j = i + 1
            while j < b and text[j] in "\"'”’":
                j += 1
            word = text[max(a, i - 6):i + 1]
            if not any(word.endswith(ab) for ab in _ABBREV):
                boundary = True
                end = j
                i = j - 1
        if boundary:
            if text[s:end].strip():
                lead = len(text[s:end]) - len(text[s:end].lstrip())
                out.append((s + lead, end))
            s = end + (1 if ch == "\n" else 0)
            while s < b and text[s].isspace():
                s += 1
            i = s - 1
        i += 1
    if s < b and text[s:b].strip():
        out.append((s, s + len(text[s:b].rstrip())))
    return out


def _quote_regions(text: str, a: int, b: int) -> List[Tuple[int, int]]:
    out = []
    for m in re.finditer(r"“[^”]*”|\"[^\"\n]*\"", text[a:b]):
        out.append((a + m.start(), a + m.end()))
    return out


# ── roles ──────────────────────────────────────────────────────────────────────────────────────

def role_key(role: str) -> str:
    """"Chief Financial Officer" and "CFO" -> the same key ("cfo")."""
    words = [w for w in re.split(r"\s+", (role or "").strip()) if w]
    if len(words) == 1:
        return words[0].casefold()
    if words and words[0].casefold() == "chief":
        return "".join(w[0] for w in words).casefold()
    return _fold(role)


def roles_in(text: str, mentions: Sequence[Mention],
             extra: Optional[Dict[str, Iterable[str]]] = None) -> Dict[str, Set[str]]:
    """{role key: {person names}} the TEXT states: "Name (CFO)", "Name, Chief Financial Officer,",
    "Name is (the) CFO", "Name … remains Chief Executive Officer". `extra` adds holders known from
    elsewhere in the same document (the spotter's `role` properties)."""
    out: Dict[str, Set[str]] = {}
    persons = [m for m in mentions if type_class(m.etype) == PERSON]
    for m in persons:
        tail = text[m.end:m.end + 80]
        pat = re.match(r"\s*(?:\(|,\s*(?:the\s+)?|\s+(?:is|was|remains|became|serves as|as)\s+"
                       r"(?:the\s+|its\s+|our\s+)?)(" + _ROLE_PHRASE + r")\b", tail)
        if pat:
            out.setdefault(role_key(pat.group(1)), set()).add(m.name)
    for role, names in (extra or {}).items():
        for n in names:
            rm = _ROLE_RE.fullmatch((role or "").strip())
            if rm:
                out.setdefault(role_key(role), set()).add(n)
    return out


# ── the resolver ───────────────────────────────────────────────────────────────────────────────

@dataclass
class _Item:
    """A mention or an already-resolved reference, in text order — what later anaphors see."""
    start: int
    end: int
    name: str
    etype: str
    cls: Optional[str]
    ante_start: int
    ante_end: int
    entity_id: Optional[str]
    sent: int


Adjudicator = Callable[[str, str, List[str]], Optional[Tuple[int, float]]]


_RESOLVE_MEMO: Dict[Tuple, "Result"] = {}
_RESOLVE_MEMO_MAX = 4096


def resolve(text: str, mentions: Sequence[Mention], *,
            roles: Optional[Dict[str, Iterable[str]]] = None,
            role_text: Optional[str] = None,
            adjudicate: Optional[Adjudicator] = None) -> Result:
    """Memoized `_resolve` (cg29): a pure function of the text and its named mentions when no
    roles, role text or adjudicator are given — the linked-mention refresh, the conflicts corpus
    and the subject pass re-resolve the same documents after every extraction batch. Callers
    treat the Result as read-only."""
    from . import bgpriority as _bgp
    _bgp.stand_aside_for_tool()          # an AI app's tool call in flight comes first
    if roles is not None or role_text is not None or adjudicate is not None or not text:
        return _resolve(text, mentions, roles=roles, role_text=role_text, adjudicate=adjudicate)
    import hashlib
    key = (hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest(), len(text),
           tuple(mentions))
    got = _RESOLVE_MEMO.get(key)
    if got is None:
        got = _resolve(text, mentions)
        if len(_RESOLVE_MEMO) >= _RESOLVE_MEMO_MAX:
            _RESOLVE_MEMO.clear()
        _RESOLVE_MEMO[key] = got
    return got


def _resolve(text: str, mentions: Sequence[Mention], *,
             roles: Optional[Dict[str, Iterable[str]]] = None,
             role_text: Optional[str] = None,
             adjudicate: Optional[Adjudicator] = None) -> Result:
    """Resolve every anaphor in `text` against `mentions` (named, with offsets into `text`).

    `roles`: extra {role: [person names]} known for this document. `role_text`: the text to read
    role statements from (default `text`; pass the whole document when `text` is one chunk — the
    mentions' names are searched in it). `adjudicate(context, anaphor, [candidate names])` may
    pick among 2–4 tied candidates -> (index, p); used only where the rules found a tie."""
    res = Result()
    if not text:
        return res
    mentions = sorted(mentions, key=lambda m: (m.start, m.end))
    if role_text is not None and role_text is not text:
        role_mentions = find_mentions(role_text, {(m.name, m.etype, m.entity_id) for m in mentions})
        role_map = roles_in(role_text, role_mentions, roles)
    else:
        role_map = roles_in(text, mentions, roles)
    by_name = {}
    for m in mentions:
        by_name.setdefault(_fold(m.name), m)
    gender: Dict[str, str] = {}
    for m in mentions:
        h = _HONORIFIC.search(text[max(0, m.start - 8):m.start])
        if h and type_class(m.etype) == PERSON:
            gender[_fold(m.name)] = _GENDER_OF_HONORIFIC[h.group(1).lower()]

    for pa, pb in paragraphs(text):
        sents = sentences(text, pa, pb)
        quotes = _quote_regions(text, pa, pb)
        items = [_Item(m.start, m.end, m.name, m.etype, type_class(m.etype), m.start, m.end,
                       m.entity_id, _sent_of(sents, m.start))
                 for m in mentions if pa <= m.start and m.end <= pb]
        # cg29: only the named mentions that overlap THIS paragraph can overlap an anaphor in it
        # (every anaphor lies inside [pa, pb)), so the rest are not checked — the same result
        # without scanning the whole document's mentions for every pronoun.
        taken = [(m.start, m.end) for m in mentions if not (pb <= m.start or m.end <= pa)]
        anaphors = _anaphors(text, pa, pb, taken)
        for kind, a, b, extra in anaphors:
            si = _sent_of(sents, a)
            if si < 0:
                continue
            sa, sb = sents[si]
            if kind != "role" and any(qa <= a < qb for qa, qb in quotes):
                res.unresolved.append(Unresolved(a, b, text[a:b], _rule(kind, extra),
                                                 "inside quoted speech"))
                continue
            got = _resolve_one(text, kind, a, b, extra, si, sents, items, gender, role_map,
                               by_name, mentions)
            if isinstance(got, Unresolved) and got.candidates and adjudicate and \
                    2 <= len(got.candidates) <= 4 and got.reason.startswith("ambiguous"):
                pick = adjudicate(text[sa:sb], text[a:b], list(got.candidates))
                if pick is not None and 0 <= pick[0] < len(got.candidates):
                    name = got.candidates[pick[0]]
                    ante = _latest(items, name, a)
                    if ante is not None:
                        got = Reference(a, b, text[a:b], got.rule, ante.name, ante.etype,
                                        ante.ante_start, ante.ante_end,
                                        round(min(0.8, float(pick[1])), 3), ante.entity_id, True)
            if isinstance(got, Reference):
                res.references.append(got)
                cls = type_class(got.etype)
                items.append(_Item(a, b, got.name, got.etype, cls, got.ante_start, got.ante_end,
                                   got.entity_id, si))
                items.sort(key=lambda it: it.start)
                g = _PRONOUNS.get(text[a:b].lower(), (None, None))[0]
                if g and got.confidence >= 0.9 and kind == "pron":
                    gender.setdefault(_fold(got.name), g)
            elif got is not None:
                res.unresolved.append(got)
    res.references.sort(key=lambda r: r.start)
    return res


def _rule(kind: str, extra) -> str:
    if kind == "pron":
        cls = _PRONOUNS[extra][1]
        return {"person": "pron.person", "plural": "pron.plural", ORG: "pron.it"}[cls]
    return {"orgnom": "org.nominal", "def": "def.type", "role": "role"}[kind]


def _sent_of(sents: List[Tuple[int, int]], pos: int) -> int:
    for i, (a, b) in enumerate(sents):
        if a <= pos < b:
            return i
    return -1


def _anaphors(text: str, pa: int, pb: int, taken) -> List[Tuple[str, int, int, object]]:
    """(kind, start, end, extra) of every candidate anaphor in the paragraph, in order, skipping
    anything inside a named mention."""
    seg = text[pa:pb]
    out = []

    def free(a, b):
        return not any(not (b <= x or y <= a) for x, y in taken)

    for m in _PRON_RE.finditer(seg):
        a, b = pa + m.start(), pa + m.end()
        if free(a, b):
            out.append(("pron", a, b, m.group(1).lower()))
    for m in _ORG_NOM_RE.finditer(seg):
        a, b = pa + m.start(), pa + m.end()
        if free(a, b):
            out.append(("orgnom", a, b, m.group(2).lower()))
    for m in _DEF_RE.finditer(seg):
        noun = m.group(2).lower()
        a, b = pa + m.start(), pa + m.end()
        if noun in ORG_NOUNS or not free(a, b):
            continue
        out.append(("def", a, b, noun))
    for m in _ROLE_RE.finditer(seg):
        a, b = pa + m.start(), pa + m.end()
        if free(a, b):
            out.append(("role", a, b, m.group(0)))
    out.sort(key=lambda t: (t[1], -t[2]))
    kept, last_end = [], -1
    for t in out:
        if t[1] >= last_end:
            kept.append(t)
            last_end = t[2]
        elif t[0] == "role":
            kept.append(t)              # "its CFO": the pronoun and the role are both references
    return kept


def _latest(items: List[_Item], name: str, before: int) -> Optional[_Item]:
    best = None
    for it in items:
        if it.end <= before and _fold(it.name) == _fold(name):
            best = it
    return best


def _distinct(cands: List[_Item]) -> List[str]:
    seen, out = set(), []
    for it in reversed(cands):          # most recent first
        k = _fold(it.name)
        if k not in seen:
            seen.add(k)
            out.append(it.name)
    return out


def _next_word(text: str, b: int) -> str:
    m = re.match(r"(?:'s|’s)?\s*([A-Za-z][\w\-]*)", text[b:b + 40])
    return m.group(1) if m else ""


def _compound(text: str, b: int) -> bool:
    """"the platform team", "the company website": the description MODIFIES a following noun and
    is not itself the reference. A closed list of the head nouns business prose puts there — a
    list, not a guess about parts of speech ("the company full time" is a reference)."""
    m = re.match(r"[ \t]+([a-z][\w\-]*)", text[b:b + 40])
    return bool(m) and m.group(1) in _COMPOUND_HEADS


def _restrictive(text: str, b: int) -> bool:
    """"the company that leads the market": a restrictive clause introduces a NEW referent."""
    return bool(re.match(r"\s+(that|which|who|whose|whom)\b", text[b:b + 12]))


def _new_referent(text: str, a: int, b: int) -> bool:
    """Does text[a:b] introduce a noun phrase ("a custom WMS", "its warehouses", "the billing
    system") other than a predicate nominal right after a copula ("is a software company")?"""
    for m in re.finditer(r"\b(a|an|the|its|this)\s+[a-z]", text[a:b], re.IGNORECASE):
        before = text[a:a + m.start()].split()
        if before and before[-1].lower() in ("is", "was", "remains", "became"):
            continue
        return True
    return False


def _conf(si: int, ante_sent: int) -> float:
    gap = si - ante_sent
    return 0.95 if gap <= 0 else 0.9 if gap == 1 else 0.85


def _resolve_one(text, kind, a, b, extra, si, sents, items, gender, role_map, by_name, mentions):
    surface = text[a:b]
    sa, sb = sents[si]
    before = [it for it in items if it.end <= a]
    rule = _rule(kind, extra)

    def unresolved(reason, cands=()):
        return Unresolved(a, b, surface, rule, reason, tuple(cands))

    def ref(it: _Item, conf: float):
        return Reference(a, b, surface, rule, it.name, it.etype, it.ante_start, it.ante_end,
                         round(conf, 3), it.entity_id)

    if kind == "pron":
        g, cls = _PRONOUNS[extra]
        if cls == ORG:
            return _resolve_it(text, a, b, si, sents, before, surface, rule)
        pool = [it for it in before if it.cls == PERSON or (cls == "plural" and it.cls == ORG)]
        # cataphora: "Before she joined Harbor, Maya Okonkwo ran…"
        first = re.match(r"\s*([A-Za-z]+)", text[sa:sb])
        comma = text.find(",", sa, sb)
        if first and first.group(1).lower() in _SUBORDINATORS and comma > a and any(
                it.cls == PERSON and comma < it.start < sb for it in items):
            return unresolved("cataphora: the name comes later in the sentence")
        if not pool:
            return unresolved("no antecedent in the paragraph")
        names = _distinct(pool)
        if g:
            names = [n for n in names if gender.get(_fold(n), g) == g]
        if cls == "plural":
            last = max(it.start for it in pool)
            gap = text[last:a]
            if re.search(r"\b(and|&)\b", text[max(pa_of(sents), last - 60):a]) or re.search(
                    r"\b(the|these|those|its|their|our|other|several|many|all)\s+[a-z]+s\b", gap):
                return unresolved("a plural noun phrase is also in scope", names)
        if not names:
            return unresolved("no candidate of the pronoun's gender")
        if len(names) > 1:
            return unresolved("ambiguous: more than one candidate", names)
        it = _latest(pool, names[0], a)
        conf = _conf(si, it.sent)
        if cls == "plural":
            conf = 0.7
        return ref(it, conf)

    if kind == "orgnom":
        if _restrictive(text, b) or _compound(text, b):
            return None
        pool = [it for it in before if it.cls == ORG]
        if not pool:
            return unresolved("no organization earlier in the paragraph")
        names = _distinct(pool)
        if len(names) > 1:
            return unresolved("ambiguous: more than one organization", names)
        it = _latest(pool, names[0], a)
        return ref(it, min(0.9, _conf(si, it.sent)))

    if kind == "def":
        noun = extra
        if _restrictive(text, b) or _compound(text, b):
            return None
        pool = []
        for it in before:
            et = (it.etype or "").lower()
            last_type = re.split(r"[_\-\s]+", et)[-1]
            head = (it.name.split() or [""])[-1].casefold()
            if noun in (et, last_type) or (head == noun and " " in it.name.strip()):
                pool.append(it)
        if not pool:
            return None                     # an ordinary noun phrase, not a reference
        names = _distinct(pool)
        if len(names) > 1:
            return unresolved("ambiguous: more than one entity of that kind", names)
        it = _latest(pool, names[0], a)
        if re.search(r"(?:^|[.!?]\s+|\s)(?:A|a|An|an)\s+[a-z]", text[it.end:a]):
            # "…completed Project Nimbus. A rewrite of the billing engine has been discussed; the
            # project would take 18 months": a NEW referent was introduced in between (h40).
            return unresolved("a new noun phrase was introduced between the name and the "
                              "description", names)
        return ref(it, 0.85 if _conf(si, it.sent) >= 0.9 else 0.8)

    if kind == "role":
        det = re.search(r"(?:\b(the|its|their|his|her)|([\w’']+)(?:'s|’s))\s+$", text[max(0, a - 40):a],
                        re.IGNORECASE)
        if not det:
            return None                     # a bare title ("CFO Daniel Ferreira", "(CFO)")
        pre = text[max(0, a - 40):a - len(det.group(0))]
        prev = re.search(r"([A-Za-z]+)\W*$", pre)
        if prev and prev.group(1).lower() in _PREDICATIVE:
            return None                     # "is the CFO", "as Harbor's COO": predicative
        if re.match(r"\s*,\s*[A-Z]", text[b:b + 4]) and any(
                it.cls == PERSON and b < it.start <= b + 4 for it in items):
            return None                     # "the CFO, Dana Reyes": the name is right there
        if re.match(r"\s+(?:of|at)\s+(?:the\s+)?[A-Z]", text[b:b + 12]):
            # "the CFO of Harbor Point Capital": qualified by an organization, and the document's
            # role statements do not say whose CFO they were (held-out case h44).
            return unresolved("the role is qualified by an organization")
        holders = sorted(role_map.get(role_key(extra)) or [])
        if not holders:
            return unresolved("no one in the document is stated to hold this role")
        if len(holders) > 1:
            return unresolved("ambiguous: more than one holder of this role", holders)
        m = by_name.get(_fold(holders[0]))
        if m is None:
            cand = [mm for mm in mentions if _fold(mm.name) == _fold(holders[0])]
            m = cand[0] if cand else None
        if m is None:
            return unresolved("the role holder is not named in this text")
        it = _latest(items, m.name, a) or _Item(m.start, m.end, m.name, m.etype, PERSON,
                                                m.start, m.end, m.entity_id, -1)
        return ref(it, 0.9)
    return None


def pa_of(sents) -> int:
    return sents[0][0] if sents else 0


def _resolve_it(text, a, b, si, sents, before, surface, rule):
    sa, sb = sents[si]
    if _PLEONASTIC.match(text[a:sb]):
        return None
    lead = text[sa:a].strip(" \t\"'“(")
    if not lead:
        # sentence-initial: the previous sentence's subject
        if si == 0:
            return Unresolved(a, b, surface, rule, "no previous sentence in the paragraph")
        pa_, pb_ = sents[si - 1]
        subj = [it for it in before if pa_ <= it.start < pb_]
        if not subj:
            return Unresolved(a, b, surface, rule, "the previous sentence's subject is not a "
                                                   "known entity")
        s0 = min(subj, key=lambda it: it.start)
        opener = text[pa_:s0.start].strip()
        if opener and opener.lower() not in ("the",):
            return Unresolved(a, b, surface, rule, "the previous sentence does not open with a "
                                                   "known entity")
        if s0.cls != ORG:
            return Unresolved(a, b, surface, rule, "the previous sentence's subject is not an "
                                                   "organization")
        if re.match(r"'s|’s", text[s0.end:s0.end + 2]):
            # "Tidewater Marine's flagship product, HullGuard, … It accounts for 60%": the name
            # is a possessor, and the subject is the product (held-out case h19).
            return Unresolved(a, b, surface, rule, "the previous sentence's subject is a "
                                                   "possessive, not the organization")
        if _new_referent(text, s0.end, pb_):
            # "Northstar Retail runs its warehouses on a custom WMS. It has no failover": a noun
            # phrase introduced after the subject competes for "It" (held-out case h20).
            return Unresolved(a, b, surface, rule, "another noun phrase in the previous sentence "
                                                   "could be what \"it\" is")
        return Reference(a, b, surface, rule, s0.name, s0.etype, s0.ante_start, s0.ante_end,
                         0.9, s0.entity_id)
    in_sent = [it for it in before if sa <= it.start]
    orgs = [it for it in in_sent if it.cls == ORG]
    if not orgs:
        return Unresolved(a, b, surface, rule, "no organization earlier in the sentence")
    names = _distinct(orgs)
    if len(names) > 1:
        return Unresolved(a, b, surface, rule, "ambiguous: more than one organization",
                          tuple(names))
    last = max(orgs, key=lambda it: it.start)
    if any(it.cls != ORG and it.start > last.end for it in in_sent):
        return Unresolved(a, b, surface, rule, "another entity sits between")
    if re.search(r"\b(the|a|an|this|that|these|those)\s+[a-z]", text[last.end:a]):
        return Unresolved(a, b, surface, rule, "a noun phrase sits between the organization "
                                               "and the pronoun")
    return Reference(a, b, surface, rule, last.name, last.etype, last.ante_start, last.ante_end,
                     0.85, last.entity_id)


# ── rendering a citation ───────────────────────────────────────────────────────────────────────

def annotate(text: str, a: int, b: int, refs: Sequence[Reference]) -> str:
    """text[a:b] with each reference inside it followed by its antecedent:
    "She [= Maya Chen] joined the company [= Harbor Analytics] in 2022." """
    out, pos = [], a
    for r in sorted((r for r in refs if a <= r.start and r.end <= b), key=lambda r: r.start):
        out.append(text[pos:r.end])
        out.append(f" [= {r.name}]")
        pos = r.end
    out.append(text[pos:b])
    return "".join(out)


def endpoint_support(text: str, a: int, b: int, name: str, result: Optional[Result],
                     min_conf: Optional[float] = None) -> Tuple[bool, Optional[Reference]]:
    """Does text[a:b] name `name`, or refer to it through a resolved reference?
    -> (named, reference). `named` True means no reference was needed."""
    if name and re.search(r"(?<!\w)" + re.escape(name.casefold()) + r"(?!\w)",
                          text[a:b].casefold()):
        return True, None
    if result is None:
        return False, None
    return False, result.refers_to(a, b, name, min_conf)


# ── optional: the local model breaks a tie ─────────────────────────────────────────────────────

def llm_adjudicator(timeout: float = 10.0, min_p: float = 0.8) -> Adjudicator:
    """An `adjudicate` callable over `llm.score` (one forward pass, JEV-style): the model picks a
    letter for the candidate the anaphor refers to, or N for none. Its probability is NOT
    calibrated, so the reference it produces is capped at 0.8 confidence and marked
    `adjudicated`; a pick under `min_p` is no pick."""
    from . import llm

    def _adj(context: str, anaphor: str, candidates: List[str]):
        letters = [chr(ord("A") + i) for i in range(len(candidates))]
        opts = "\n".join(f"{l}. {c}" for l, c in zip(letters, candidates))
        prompt = (f"Sentence: {context}\n\nIn this sentence, who or what does \"{anaphor}\" "
                  f"refer to?\n{opts}\nN. none of these / cannot tell\n\nAnswer with one letter.")
        got = llm.score(prompt, letters + ["N"], timeout=timeout)
        if not got or got.get("label") == "N":
            return None
        p = float(got["probs"].get(got["label"]) or 0.0)
        if p < min_p:
            return None
        return letters.index(got["label"]), p
    return _adj
