"""The project glossary: which names in a memory mean the same thing, as the documents say.

WHY. Measured on a sealed relationship set: 2 of 31 alternative names reached the same thing, and a
planted revenue conflict sat unseen with both sides mined, one filed under an acronym and one under
a contract's defined term. The self-resolve pass (selfresolve.py) merges graph nodes, which is the
wrong tool for most of this: a site code in a spreadsheet or a product's old brand is often no node
at all, and "the Borrower" only means something inside one document. A node merge is also a claim
about the graph that has to be undone if it is wrong.

WHAT. A DERIVED view: groups of names, each name with the rule and the place that put it there,
rebuilt from the documents and never written to the log. Nothing here changes the graph. Search
shows it, entity lookup follows it, and the conflict miner compares figures across it.

THE RULES. Each needs the documents to state the link, or the memory to leave only one reading:

  defined     Acme Widgets Ltd ("AWL"), a quoted defined term
  legend      ASH = Ashgrove, DUN = Dunmore (Site 2): a key of codes in a document
  code        the second plant (Site 2), Dunmore Works (DUN): a code in brackets after its name
  renamed     X, also known as Y; Y was renamed X; "what we used to call Y"
  person      D. Marchetti, Dale M., Dale: another form of the one full name that fits
  short       Calloway for Calloway Hotels Group plc, when no other name starts that way
  holder      the COO: the one person the documents name in that post

Rules that find no single reading add nothing. A wrong group joins two things that differ, so every
rule fails towards leaving names apart. Measured on real contracts, where a first version chained
"Term", "Company" and "Effective Date" into one group of unrelated parties:

  * a quoted term joins across the memory only if it FITS its name (initials or words of it);
    anything else is that contract's own word, held per document. "the Borrower" answers across
    the memory only when every document that defines it agrees
  * a code two names claim ("STA" for two different bodies) joins neither
  * a short name helps FIND things but never compares FIGURES (a brand and its national subsidiary
    are not one set of accounts): `figures` follows only what a document states
  * a group that still grows past MAX_NAMES is a chain gone wrong and is dropped
"""
from __future__ import annotations

import os
import re
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

VERSION = 3
MAX_NAMES = 12
VIEW = "glossary"

_Q_OPEN = "\"“‘'"
_Q_CLOSE = "\"”’'"
_LEGAL = {"ltd", "limited", "inc", "incorporated", "llc", "llp", "plc", "gmbh", "ag", "sa", "bv",
          "nv", "as", "asa", "ab", "corp", "corporation", "co", "company", "pte", "pty"}
_CONNECT = {"of", "and", "&", "for", "the", "de", "du", "von", "van"}
_TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "dame", "lord", "lady"}
# A numbered place. "Big Step (Path 2)" or "(Schedule 2)" numbers an option or a section.
_SITE = re.compile(r"(?:Site|Plant|Unit|Building|Depot|Warehouse|Store|Branch|Factory|Mill|Works|"
                   r"Facility|Location|Hub|DC)\s+\d{1,3}[A-Za-z]?")
# Extra words that make a different company of one brand: a parent, a fund, a region.
from .partial_names import DESCRIPTORS  # noqa: E402
from . import bgpriority as _bgp  # noqa: E402

_WORD = r"[A-Z][\w&'’\-]*\.?"
_LINK = r"(?:of|and|&|for|the|de|du|von|van)"
NAME = r"(?:" + _WORD + r")(?:[ \t]+(?:" + _LINK + r"[ \t]+)?(?:" + _WORD + r"|\d+\b)){0,6}"

_QUOTED = re.compile(r"\(\s*(?:(?:the|hereinafter(?:\s+the)?|together(?:\s*,)?\s+the|each\s+a|a|an)"
                     r"\s+)?[" + _Q_OPEN + r"][^()\n]{1,60}\)")
_TERM = re.compile(r"(?:^|[\s(])(the\s+)?[" + _Q_OPEN + r"](the\s+)?([^" + _Q_CLOSE + r"\n]{1,50})["
                   + _Q_CLOSE + r"]")
_LEGEND_PAIR = re.compile(r"(?<![\w=])([A-Z][A-Z0-9]{1,6})\s*=\s*([A-Z][\w&'’\-]*(?:[ \t]+[A-Z][\w&'’\-]*){0,4}"
                          r"(?:[ \t]+[a-z]+)?)(?:\s*\(([^()\n]{1,30})\))?(?=\s*(?:[,;.|]|\n|$))")
_LEGEND_WORD = re.compile(r"(?i)\b(?:codes?|key|legend|abbreviations?|glossary)\b")
_CODE_AFTER = re.compile(r"\(\s*([A-Z][a-z]+\s+\d{1,3}[A-Za-z]?|[A-Z][A-Z0-9]{1,5})\s*\)")

_AKA = (r"(?:a\.k\.a\.?|aka|also\s+known\s+as|also\s+called|d/b/a|dba|doing\s+business\s+as|"
        r"trading\s+as|t/a|known\s+internally\s+as|now\s+known\s+as|"
        r"now\s+called|now\s+branded(?:\s+as)?|formerly(?:\s+known\s+as|\s+called)?|"
        r"previously(?:\s+known\s+as|\s+called)?|f/k/a|fka)")
_RENAMED = [
    re.compile(r"(?P<a>" + NAME + r")\s*(?:,\s*|\(\s*)?" + _AKA + r"\s+[" + _Q_OPEN + r"]?(?P<b>" + NAME + r")"),
    re.compile(r"(?P<a>" + NAME + r")\s+(?:(?:was|has\s+been|had\s+been|is\s+being|will\s+be)\s+)?"
               r"(?:renamed|rebranded)(?:\s+(?:as|to))?\s+[" + _Q_OPEN + r"]?(?P<b>" + NAME + r")"),
    re.compile(r"(?P<a>" + NAME + r")\s+changed\s+its\s+name\s+to\s+(?P<b>" + NAME + r")"),
    re.compile(r"(?:renamed|rebranded)\s+(?P<a>" + NAME + r")\s+(?:as|to)\s+[" + _Q_OPEN + r"]?(?P<b>" + NAME + r")"),
]
_USED_TO_CALL = re.compile(r"(?:\b[Ii]t|\b[Tt]his|\b[Tt]hat)(?:\s+is|'s|’s)\s+(?:what\s+)?(?:we|they|the\s+\w+)\s+"
                           r"(?:used\s+to\s+call(?:ed)?|previously\s+called|formerly\s+called|called)\s+"
                           r"(?:it\s+)?[" + _Q_OPEN + r"]?(" + NAME + r")")
# An employer, provider or auditor line: "Auditor: A (now B)" is a new auditor, not a new name.
_ROLE_LINE = re.compile(r"(?i)\b(?:ceo|cfo|coo|cto|chair\w*|partner|director|manager|head|president|"
                        r"founder|officer|employee|consultant|advis[oe]r|counsel|auditors?|provider|"
                        r"supplier|vendor|lender|banker|broker|competitor|rival|bidder|tender|joined|"
                        r"replac\w*|acquir\w*|successor|predecessor|appointed|hired|switched)\b")


def fold(name: str) -> str:
    """The form names are compared in: case, spacing, a leading "the" and a legal form ignored."""
    s = re.sub(r"\s+", " ", str(name or "")).strip().strip(_Q_OPEN + _Q_CLOSE + ".,;:").casefold()
    s = re.sub(r"^the ", "", s)
    words = s.replace(",", " ").split()
    while len(words) > 1 and words[-1].strip(".") in _LEGAL:
        words.pop()
    return " ".join(words)


class _Names:
    """Union-find over folded names, keeping each name's first spelling and why it joined."""

    def __init__(self):
        self.up: Dict[str, str] = {}
        self.shown: Dict[str, str] = {}
        self.why: Dict[str, List[Dict[str, Any]]] = {}
        self.claims: Dict[str, List[Tuple[str, str, str, str, Optional[int]]]] = {}

    def add(self, name: str) -> Optional[str]:
        k = fold(name)
        if not k:
            return None
        self.up.setdefault(k, k)
        shown = re.sub(r"\s+", " ", str(name)).strip()
        if k not in self.shown or (self.shown[k].isupper() and not shown.isupper()):
            self.shown[k] = shown
        return k

    def claim(self, name: str, term: str, rule: str, doc_id: str, at: Optional[int]) -> None:
        """`term` means `name`: held until every document is read, because a code two names claim
        joins neither."""
        self.claims.setdefault(fold(term), []).append((name, term, rule, doc_id, at))

    def accepted(self) -> List[Tuple[str, str, str, str, Optional[int]]]:
        """The claims that join: every claim on a term that at most ONE capitalised name claims
        (a code two names claim joins neither). The name book (namebook.py) reads this too."""
        out: List[Tuple[str, str, str, str, Optional[int]]] = []
        for term, said in self.claims.items():
            names = {fold(c[0]) for c in said if c[0][:1].isupper()}
            if len(names) > 1:
                continue
            out.extend(said)                 # a plain description may join one name
        return out

    def settle(self) -> None:
        for name, shown, rule, doc_id, at in self.accepted():
            self.join(name, shown, rule, doc_id, at)

    def find(self, k: str) -> str:
        while self.up.get(k, k) != k:
            self.up[k] = self.up.get(self.up[k], self.up[k])
            k = self.up[k]
        return k

    def join(self, a: str, b: str, rule: str, doc_id: Optional[str] = None,
             at: Optional[int] = None) -> bool:
        ka, kb = self.add(a), self.add(b)
        if not ka or not kb or ka == kb:
            return False
        ra, rb = self.find(ka), self.find(kb)
        if ra != rb:
            self.up[rb] = ra
        self.why.setdefault(ra, []).append({"rule": rule, "doc_id": doc_id, "at": at, "a": a, "b": b})
        return True


def _name_before(text: str, end: int) -> Optional[str]:
    """The capitalised name ending at `end` ("... the Directors, Acme Widgets Ltd" -> the company),
    or None. Stops at punctuation other than the comma of a legal form."""
    head = text[max(0, end - 120):end]
    head = head.rsplit("\n", 1)[-1]
    words = re.findall(r"[^\s]+", head)
    got: List[str] = []
    for w in reversed(words):
        if re.search(r"[:;)]\W*$", w):       # "Parties: Acme Ltd": the label is not the name
            break
        if got and re.fullmatch(r"\W*[\w&'’\-]{3,}\.\W*", w) and w.strip("*_().").casefold() not in _LEGAL:
            break                        # "...Authority. Nomura GmbH": the sentence before
        bare = w.strip("*_()[]:;,")
        if not bare:
            break
        low = bare.strip(".").casefold()
        comma_after = w.rstrip("*_").endswith(",")
        if comma_after and got and got[0].strip(".").casefold() not in _LEGAL:
            break
        if bare[0].isupper() or bare[0].isdigit() and got or low in _LEGAL and not got:
            got.insert(0, bare)
        elif low in _CONNECT and got:
            got.insert(0, bare)
        else:
            break
        if w != bare and not w.endswith(",") and w[0] in "*_(:[":
            break
        if len(got) >= 8:
            break
    while got and (got[0].casefold() in _CONNECT or got[0].rstrip(".").isdigit()):
        got.pop(0)
    while got and got[-1].casefold() in _CONNECT:
        got.pop()
    return " ".join(got) if got else None


def _defined(text: str, doc_id: str, n: _Names, local: Dict[str, Dict[str, str]]) -> None:
    for m in _QUOTED.finditer(text):
        name = _name_before(text, m.start())
        if not name or len(name) < 2:
            continue
        terms = []
        for t in _TERM.finditer(m.group(0)):
            terms.append((bool(t.group(1) or t.group(2)), t.group(3).strip()))
        lead_the = bool(re.match(r"\(\s*(?:the|together)\b", m.group(0), re.I))
        for has_the, term in terms:
            if not term or fold(term) == fold(name):
                continue
            if not (has_the or lead_the or _generic(term)) and _fits(term, name):
                n.claim(name, term, "defined", doc_id, m.start())
            local.setdefault(doc_id, {})[fold(term)] = name       # always true in this document


def _fits(term: str, name: str) -> bool:
    """The term spells the name's initials, or is made of the name's own words."""
    if _letters_fit(re.sub(r"[^\w]", "", term), name):
        return True
    a = [w for w in fold(term).split() if w not in _CONNECT]
    b = set(fold(name).split())
    return bool(a) and set(a) <= b


def _generic(term: str) -> bool:
    from .selfresolve import _role_word
    return _role_word(term) or fold(term) in {"agreement", "contract", "letter", "facility", "parties",
                                              "party", "lender", "company", "business", "services"}


def _legend(text: str, doc_id: str, n: _Names) -> None:
    for line in text.split("\n"):
        if "=" not in line:
            continue
        pairs = list(_LEGEND_PAIR.finditer(line))
        if len(pairs) < 2 and not (pairs and _LEGEND_WORD.search(line)):
            continue                     # "EBITDA = Revenue" is a formula, not a key of codes
        for p in pairs:
            n.claim(p.group(2), p.group(1), "legend", doc_id, text.find(line))
            alt = (p.group(3) or "").strip()
            if alt and _SITE.fullmatch(alt):
                n.claim(p.group(2), alt, "legend", doc_id, text.find(line))


def _letters_fit(code: str, name: str) -> bool:
    """A code that spells the name's initials ("WLS") or abbreviates its first word ("DUN")."""
    code = code.casefold()
    words = [w for w in re.findall(r"[^\W\d_]+", name.casefold()) if w not in _CONNECT]
    if not words:
        return False
    core = [w for w in words if w not in _LEGAL] or words
    if code in ("".join(w[0] for w in words), "".join(w[0] for w in core)):
        return True
    return len(code) >= 3 and core[0].startswith(code)


def _codes(text: str, doc_id: str, n: _Names) -> None:
    for m in _CODE_AFTER.finditer(text):
        code = m.group(1)
        before = text[max(0, m.start() - 60):m.start()].rsplit("\n", 1)[-1]
        if code.isupper() or code.replace(" ", "").isalnum() and code[0:2].isupper():
            name = _name_before(text, m.start())
            if name and _letters_fit(code, name):
                n.claim(name, code, "code", doc_id, m.start())
            continue
        if not _SITE.fullmatch(code):
            continue
        # "the second laundry (Site 2)": a plain description names a numbered thing
        low = re.search(r"\bthe((?:\s+[a-z][a-z\-]+){1,4})\s*$", before)
        name = _name_before(text, m.start()) or (low.group(1).strip() if low else None)
        if name and fold(name) != fold(code):
            n.claim(name, code, "code", doc_id, m.start())


def _clean_end(name: str) -> str:
    """A name match stops at a sentence end ("LinenTrace. Marketing has..." -> "LinenTrace")."""
    return re.sub(r"[.,;:]+$", "", re.split(r"(?<=\w\w)\.\s", name)[0]).strip()


# What each pattern of _RENAMED cannot match without: the fixed words of its middle, and the whole
# middle to confirm them. Tried from every capital letter, the four patterns took 99% of the
# glossary's time (minutes on a 1,500-document project, after every change to it).
_RENAMED_WORDS = [
    (("a.k.a", "aka", "also", "d/b/a", "dba", "doing", "trading", "t/a", "known", "now", "formerly",
      "previously", "f/k/a", "fka"), re.compile(_AKA + r"\s+[" + _Q_OPEN + r"]?[A-Z]")),
    (("renamed", "rebranded"), re.compile(r"(?:renamed|rebranded)\s")),
    (("changed",), re.compile(r"changed\s+its\s+name\s+to\s")),
    (("renamed", "rebranded"), re.compile(r"(?:renamed|rebranded)\s")),
]


def _lines_around(text: str, at: int, lines: int = 5) -> Tuple[int, int]:
    """(start, end) of the lines `at` stands in, with `lines` more that hold text on either side: a
    name stays on one line, and the words between two names may each stand on their own."""
    start = text.rfind("\n", 0, at) + 1
    for _ in range(lines):
        k = start
        while k > 0 and text[k - 1].isspace():
            k -= 1
        if k == 0:
            start = 0
            break
        start = text.rfind("\n", 0, k) + 1
    end = at
    for _ in range(lines + 1):
        while end < len(text) and text[end].isspace():
            end += 1
        nl = text.find("\n", end)
        if nl < 0:
            return start, len(text)
        end = nl
    return start, end


def _near(rx, words, text: str):
    """`rx.finditer(text)`, tried only on the lines around the words it needs."""
    literals, middle = words
    at: Set[int] = set()
    for w in literals:
        i = text.find(w)
        while i >= 0:
            if middle.match(text, i):
                at.add(i)
            i = text.find(w, i + 1)
    spans: List[List[int]] = []
    for i in sorted(at):
        a, b = _lines_around(text, i)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(b, spans[-1][1])
        else:
            spans.append([a, b])
    for a, b in spans:
        yield from rx.finditer(text, a, b)


def _renamed(text: str, doc_id: str, n: _Names) -> None:
    for rx, words in zip(_RENAMED, _RENAMED_WORDS):
        for m in _near(rx, words, text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            if _ROLE_LINE.search(text[max(line_start, m.start() - 80):m.start()]):
                continue
            a, b = _clean_end(m.group("a")), _clean_end(m.group("b"))
            if _a_name(a) and _a_name(b):
                n.claim(a, b, "renamed", doc_id, m.start())
    for m in _USED_TO_CALL.finditer(text):
        head = text[max(0, m.start() - 200):m.start()]
        cut = max(head.rfind(". "), head.rfind("\n"))
        prev = head[:cut + 1] if m.start() and head[cut + 1:].strip() == "" else ""
        sent = re.split(r"(?<=[.!?])\s+|\n", (prev or head).strip())
        sent = [x for x in sent if x.strip()]
        if not sent:
            continue
        last = sent[-1]
        inner = last[1:] if last else last
        found = list(dict.fromkeys(x.group(0) for x in re.finditer(r"(?<![\w.])" + NAME, inner)
                                   if not _sentence_word(x.group(0))))
        if len(found) == 1:              # "use SmartTag everywhere. It is what we used to call X."
            n.claim(_clean_end(found[0]), _clean_end(m.group(1)), "renamed", doc_id, m.start())


_SENTENCE_WORDS = {"it", "this", "that", "these", "those", "we", "they", "he", "she", "the", "a",
                   "an", "our", "their", "its", "there", "here", "note", "can", "will", "fine"}


def _sentence_word(name: str) -> bool:
    return fold(name) in _SENTENCE_WORDS


def _a_name(name: str) -> bool:
    k = fold(name)
    return len(k) >= 3 and k not in _SENTENCE_WORDS and k not in _LEGAL and not _generic(name)


# ── people ───────────────────────────────────────────────────────────────────────────────────

def _person_words(name: str) -> List[str]:
    words = [w for w in re.split(r"\s+", str(name).strip()) if w]
    while words and words[0].strip(".").casefold() in _TITLES:
        words.pop(0)
    return words


def _is_initial(w: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z]\.?", w))


def _people(ents: Sequence[Tuple[str, str, str]], n: _Names) -> None:
    full: Dict[str, Tuple[str, str]] = {}          # shown name -> (first, last), folded
    for _e, etype, name in ents:
        w = _person_words(name)
        if etype == "person" and len(w) == 2 and not any(_is_initial(x) for x in w):
            full[name] = (w[0].casefold(), w[-1].casefold())
    if not full:
        return

    def only(match) -> Optional[str]:
        hits = [nm for nm, fl in full.items() if match(*fl)]
        return hits[0] if len(hits) == 1 else None

    orgs = {fold(nm) for _e, t, nm in ents if t != "person" and len(nm.split()) > 1}
    for _e, etype, name in ents:
        if name in full or etype not in ("person", "organization"):
            continue
        w = _person_words(name)
        hit = None
        if len(w) == 2 and _is_initial(w[0]):        # D. Marchetti
            i, last = w[0][0].casefold(), w[1].casefold()
            hit = only(lambda f, l: l == last and f[0] == i)
        elif len(w) == 2 and _is_initial(w[1]):      # Dale M.
            first, i = w[0].casefold(), w[1][0].casefold()
            hit = only(lambda f, l: f == first and l[0] == i)
        elif len(w) == 1 and etype == "person" and fold(name) not in orgs:   # Dale; Marchetti; DALE
            one = w[0].casefold()
            hit = only(lambda f, l: one in (f, l))
        if hit:
            n.join(hit, name, "person", None, None)


def _ordinary_words(docs: Sequence[Tuple[str, str]]) -> Set[str]:
    """Words written in lower case at least as often as capitalised: "corporate", "landlord"."""
    low: Dict[str, int] = {}
    cap: Dict[str, int] = {}
    for _d, text in docs:
        for w in re.findall(r"[^\W\d_]{4,}", text):
            box = low if w.islower() else cap
            box[w.casefold()] = box.get(w.casefold(), 0) + 1
    return {w for w, c in low.items() if c >= cap.get(w, 0)}


def _short_forms(ents: Sequence[Tuple[str, str, str]], n: _Names, ordinary: Set[str]) -> None:
    """Calloway -> Calloway Hotels Group plc, across types because the extractor often files a lone
    surname-like word as a person: only when one long organization starts that way, its extra
    words make it more than a parent or region of the brand, no person has that surname, and the
    word is not an ordinary one in these documents."""
    from .gazetteer import is_place
    longs: Dict[str, List[str]] = {}
    surnames: Set[str] = set()
    for _e, etype, name in ents:
        w = _person_words(name)
        if etype == "person" and len(w) >= 2:
            surnames.add(w[-1].casefold())
        k = fold(name)
        if etype == "organization" and len(k.split()) >= 2:
            longs.setdefault(k.split()[0], [])
            if k not in longs[k.split()[0]]:
                longs[k.split()[0]].append(k)
    size: Dict[str, int] = {}
    for x in n.up:
        size[n.find(x)] = size.get(n.find(x), 0) + 1
    for _e, etype, name in ents:
        k = fold(name)
        if etype not in ("organization", "person") or not k or " " in k or len(k) < 4:
            continue
        if k in surnames or k in ordinary or k in _SENTENCE_WORDS or size.get(n.find(k), 1) > 1:
            continue                     # a word, or already a form of someone or something else
        hits = longs.get(k) or []
        if len({n.find(h) for h in hits}) != 1:
            continue
        extra = [w for w in hits[0].split()[1:] if w not in _CONNECT]
        if extra and not all(w in DESCRIPTORS or is_place(w) for w in extra) \
                and not any(is_place(w) for w in extra):
            n.join(n.shown[hits[0]], name, "short")


def _holders(docs: Sequence[Tuple[str, str]], ents: Sequence[Tuple[str, str, str]], n: _Names,
             local: Dict[str, Dict[str, str]]) -> None:
    """The COO -> the person, in a document that says so; across the memory only when at least two
    documents name that person and none names anyone else, because a data room holds many CFOs."""
    from . import coref
    people = [(nm, t, e) for e, t, nm in ents if t == "person"]
    if not people:
        return
    held: Dict[str, Dict[str, Set[str]]] = {}
    for doc_id, text in docs:
        if not coref._ROLE_RE.search(text):
            continue
        ms = coref.find_mentions(text, [p for p in people if p[0] in text])
        for role, holders in coref.roles_in(text, ms).items():
            roots = {n.find(k) for k in (n.add(h) for h in holders) if k}
            for r in roots:
                held.setdefault(role, {}).setdefault(r, set()).add(doc_id)
            if len(roots) == 1:
                local.setdefault(doc_id, {})[role] = n.shown[next(iter(roots))]
    for role, by_person in held.items():
        if len(by_person) != 1:
            continue
        root, where = next(iter(by_person.items()))
        if len(where) < 2:
            continue
        who = n.shown[root]
        n.join(who, role.upper() if " " not in role else role, "holder")
        for _e, _t, nm in ents:          # "Chief Operating Officer" the extractor kept as a person
            if coref.role_key(nm) == role and fold(nm) != role:
                n.join(who, nm, "holder")


# ── the view ─────────────────────────────────────────────────────────────────────────────────

def _figure_keys(stated: Dict[str, str], ents, types) -> Dict[str, str]:
    """{folded name: the entity its figures are filed under}, over what documents STATE."""
    ids: Dict[str, str] = {}
    for e, t, nm in ents:
        if t == "organization":
            ids.setdefault(fold(nm), e)
    groups: Dict[str, List[str]] = {}
    for k, root in stated.items():
        groups.setdefault(root, []).append(k)
    out: Dict[str, str] = {}
    for ks in groups.values():
        have = [k for k in ks if k in ids]
        if len(ks) < 2 or len(ks) > MAX_NAMES or not have:
            continue
        keep = ids[max(have, key=lambda k: (len(k.split()), len(k), k))]
        out.update({k: keep for k in ks})
    return out


def statements(text: str, doc_id: str) -> List[Tuple[str, str, str, str, Optional[int]]]:
    """The claims ONE document states (defined, legend, code, renamed): [(name, term, rule, doc_id,
    char offset)], before any settling. The same rules `build_from` runs, for a caller that reads
    one document at a time (the name book, namebook.py)."""
    n = _Names()
    local: Dict[str, Dict[str, str]] = {}
    _defined(text, doc_id, n, local)
    _legend(text, doc_id, n)
    _codes(text, doc_id, n)
    _renamed(text, doc_id, n)
    return [c for said in n.claims.values() for c in said]


def build_from(docs: Sequence[Tuple[str, str]], ents: Sequence[Tuple[str, str, str]],
               read: Sequence[Tuple[str, str, str]] = ()) -> Dict[str, Any]:
    """`docs` [(doc_id, text)], `ents` [(entity_id, entity_type, name)], `read` [(name, name, doc
    id)] that a model read as one thing (reading.py) -> the JSON view."""
    n = _Names()
    local: Dict[str, Dict[str, str]] = {}
    for _e, _t, name in ents:
        n.add(name)
    for doc_id, text in docs:
        _defined(text, doc_id, n, local)
        _legend(text, doc_id, n)
        _codes(text, doc_id, n)
        _renamed(text, doc_id, n)
    n.settle()
    stated = {k: n.find(k) for k in n.up}
    for a, b, doc_id in read:            # read and quoted, but a model's reading: finds, never compares
        n.join(a, b, "read", doc_id)
    _people(ents, n)
    _short_forms(ents, n, _ordinary_words(docs))
    _holders(docs, ents, n, local)
    members: Dict[str, List[str]] = {}
    for k in n.up:
        members.setdefault(n.find(k), []).append(k)
    types = {fold(nm): t for _e, t, nm in reversed(list(ents))}
    groups: List[Dict[str, Any]] = []
    by_key: Dict[str, int] = {}
    for root, ks in members.items():
        if len(ks) < 2 or len(ks) > MAX_NAMES:
            continue
        ids = [e for e, _t, nm in ents if fold(nm) in set(ks)]
        roles = {w.get("b") and fold(w["b"]) for k in ks for w in n.why.get(k, []) if w["rule"] == "holder"}
        head = max(ks, key=lambda k: (k not in roles, types.get(k) in ("organization", "person"),
                                      len(k.split()), len(k), k))
        why: List[Dict[str, Any]] = []
        for k in ks:
            why += n.why.get(k, [])
        by_key.update({k: len(groups) for k in ks})
        groups.append({"head": n.shown[head], "names": sorted(n.shown[k] for k in ks),
                       "entities": sorted(set(ids)), "why": why[:12]})
    return {"version": VERSION, "groups": groups, "keys": by_key, "local": local,
            "figures": _figure_keys(stated, ents, types)}


class Glossary:
    def __init__(self, view: Optional[Dict[str, Any]] = None):
        self.view = view or {"groups": [], "keys": {}, "local": {}}
        self.groups = self.view.get("groups") or []
        self.keys = self.view.get("keys") or {}
        self.local = self.view.get("local") or {}
        self._rx = None

    def group(self, name: str, doc_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """The group `name` belongs to: first as a term of that document, then in the memory. A
        role term with no document answers only when every document that defines it agrees."""
        k = fold(name)
        if doc_id:
            nm = (self.local.get(doc_id) or {}).get(k)
            if nm:
                k = fold(nm)
        elif k not in self.keys:
            means = {fold(t[k]) for t in self.local.values() if k in t}
            if len(means) == 1:
                k = next(iter(means))
        i = self.keys.get(k)
        if i is not None:
            return self.groups[i]
        return None

    def same(self, a: str, b: str) -> bool:
        ga, gb = self.group(a), self.group(b)
        return ga is not None and ga is gb

    def within(self, ref: str) -> Optional[Dict[str, Any]]:
        """The one group a longer description names: "Dunmore plant" -> the Dunmore group."""
        g = self.group(ref)
        if g is not None:
            return g
        words = fold(ref).split()
        hits = []
        for size in range(len(words) - 1, 0, -1):
            for i in range(len(words) - size + 1):
                got = self.group(" ".join(words[i:i + size]))
                if got is not None and got not in hits:
                    hits.append(got)
            if hits:
                break
        return hits[0] if len(hits) == 1 else None

    def figure_entity(self, name: str, doc_id: Optional[str] = None) -> Optional[str]:
        """The entity figures filed under `name` belong with, on what the documents state."""
        figures = self.view.get("figures") or {}
        k = fold(name)
        if doc_id:
            k = fold((self.local.get(doc_id) or {}).get(k) or k)
        return figures.get(k)

    def named_in(self, text: str, limit: int = 6) -> List[Dict[str, Any]]:
        """The groups whose names occur in `text`, in order of first appearance."""
        if not self.keys:
            return []
        if self._rx is None:
            keys = sorted((k for k in self.keys if len(k) >= 2), key=len, reverse=True)
            self._rx = re.compile(r"(?<![\w])(?:" + "|".join(re.escape(k) for k in keys) + r")(?![\w])")
        out: List[Dict[str, Any]] = []
        for m in self._rx.finditer(str(text or "").casefold()):
            g = self.groups[self.keys[m.group(0)]]
            if g not in out:
                out.append(g)
                if len(out) >= limit:
                    break
        return out


_LOCK = _bgp.Turn()                  # a background job inside never makes way for the call waiting for it


def enabled() -> bool:
    return (os.getenv("CG_GLOSSARY") or "on").strip().lower() not in ("0", "off", "false", "no")


def _inputs(s) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str, str]]]:
    docs = [(d["doc_id"], d.get("text") or "") for d in s.current_documents()]
    ents = []
    for e in s.current_entities():
        name = (e.get("properties") or {}).get("name")
        if name:
            ents.append((e.get("entity_id"), e.get("entity_type") or "", str(name)))
    return docs, ents


def _read_names(s) -> List[Tuple[str, str, str]]:
    try:
        from . import reading, server
        if server._store() is not s:
            return []
        return reading.names(server)
    except Exception:  # noqa: BLE001 - names stay apart
        return []


def _sig(s) -> Tuple[int, int]:
    fast = getattr(s, "log_signature", None)
    if fast is not None:
        return fast()
    rows = s.query("SELECT COALESCE(MAX(event_id), 0) AS h, COUNT(*) AS n FROM event_log")
    return int(rows[0]["h"]), int(rows[0]["n"])


def forget(s) -> None:
    """e2: a redaction or purge drops the glossary - the copy in memory and the saved view
    (derived/glossary.json). Both are built from documents only, and `get(stale_ok=True)` serves
    either without checking the log, so a group read from a removed document outlived it."""
    try:
        s.__dict__.pop("_glossary", None)
    except Exception:  # noqa: BLE001
        pass
    from . import derived
    p = derived._path(s, VIEW)
    if p and os.path.exists(p):
        os.remove(p)


def get(s, stale_ok: bool = False) -> Glossary:
    """The memory's glossary, rebuilt when the log has moved. Never raises: names simply stay apart.

    `stale_ok`: a read that only decorates a reply takes the newest saved view while the desktop
    engine's worker is writing (derived.py): a rebuild reads every document, and the conflicts
    index refreshes this view at the end of every batch."""
    if not enabled():
        return Glossary()
    from . import derived
    try:
        sig = _sig(s)
        hit = getattr(s, "_glossary", None)
        if hit is not None and hit[0] == sig:
            return hit[1]
        if stale_ok and derived.stale_reads_ok():
            if hit is not None:
                return hit[1]
            old = derived.load(s, VIEW, None)
            if old and old.get("version") == VERSION:
                return Glossary(old)
        elif stale_ok and derived.background_ok():
            # an agent's MCP server (cg92): the newest glossary there is, at once; the conflicts
            # index rebuild that the same search starts behind the reply refreshes this view too
            if hit is not None:
                return hit[1]
            old = derived.load(s, VIEW, None)
            if old and old.get("version") == VERSION:
                return Glossary(old)
        with _LOCK:
            view = derived.load(s, VIEW, sig)
            if not view or view.get("version") != VERSION:
                view = build_from(*_inputs(s), read=_read_names(s))
                derived.save(s, VIEW, sig, view)
            g = Glossary(view)
            try:
                s._glossary = (sig, g)
            except Exception:  # noqa: BLE001 - a store that takes no attributes: rebuilt next read
                pass
            return g
    except Exception:  # noqa: BLE001 - an enhancement; the tools work without it
        return Glossary()


def line(groups: Iterable[Dict[str, Any]], limit: int = 3, chars: int = 240) -> Optional[str]:
    """One short line for a search reply."""
    parts = []
    for g in list(groups)[:limit]:
        others = [x for x in g["names"] if x != g["head"]]
        parts.append(f'{g["head"]} = ' + ", ".join(others[:5]))
    if not parts:
        return None
    text = "Same thing: " + "; ".join(parts)
    return text[:chars]
