"""One node per real thing: deterministic name folding and defined-term aliases (CanonGraph 2.5).

WHY. Measured on a real 42-document folder (docs/cg2/GRAPH_REVIEW_R2.md): the company the folder
was about appeared as several nodes — its brand written as one word and as two, in capitals in a
heading, and with its legal suffix in a contract — and so did a dozen of its customers ("Acme
Shipping" in the pipeline sheet, "Acme Shipping Limited" in the agreement). Identity keys fold only
case and whitespace (`LogStoreBase._normalize`), and the engine's confident fuzzy fold ships OFF
because its measured precision was 0.833. Neither catches a spelling variant, and a person looking
at the graph sees triplets.

WHAT IS FOLDED (and nothing else). Two names of the same type fold to ONE identity only when they
are the same string once you ignore:

  * case, spacing and punctuation   "Kestrel Point" / "Kestrelpoint" / "KESTREL-POINT" / "Kestrel Point's"
  * a trailing LEGAL FORM           "Acme Shipping" / "Acme Shipping Limited" / "Acme Shipping Ltd."
                                    (only for organization-like types; ambiguous short forms such
                                    as AS/SA/AG/AB/NV/BV/CO count only when written in capitals)

Never folded: two DIFFERENT legal forms ("Acme Ltd" vs "Acme Inc" — sister companies in two
jurisdictions are different entities); descriptors that name another entity ("Acme Holdings",
"Acme Group", "Acme Capital" — a parent is not its subsidiary); names that differ in a number
("Fund II" / "Fund III"); anything shorter than three letters once folded. It is a string identity,
not a similarity: there is no threshold to be wrong at.

DEFINED TERMS. Contracts and reports name a party once in full and then define the short form:
`Tern Ocean Analytics Limited ("Tern Ocean" or the "Supplier")`. That sentence is a QUOTED
statement that the two names are one thing, so the pair is folded too — the long form becomes a
grounded `legal_name` property of the node, and later documents that use either spelling land on
it. A role term defined the same way ("the Supplier", "the Company", "the Customer") is not a name;
it is returned separately so the subject anchor (canongraph/subject.py) can resolve "the Company"
to the party it was defined as, inside that document only.

PURE: strings in, keys and groups out. No store, no model.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# Types whose instances carry legal forms.
ORG_TYPES = frozenset({"organization", "company", "firm", "customer", "vendor", "investor",
                       "competitor", "supplier", "partner", "bank", "fund_manager"})
# Types whose names are folded at all (proper names; a topic or a metric is not).
FOLD_TYPES = ORG_TYPES | frozenset({"person", "place", "technology", "product", "service",
                                    "project", "opportunity", "deal", "fund", "repository",
                                    "event", "document"})

# Legal forms, as token sequences (lowercase, dots removed). Longest first when matching.
_LEGAL = [
    ("public", "limited", "company"), ("private", "limited"), ("pte", "ltd"), ("pty", "ltd"),
    ("sdn", "bhd"), ("co", "ltd"), ("s", "a"), ("s", "l"), ("b", "v"), ("n", "v"),
    ("limited",), ("ltd",), ("inc",), ("incorporated",), ("llc",), ("llp",), ("lp",), ("plc",),
    ("corp",), ("corporation",), ("gmbh",), ("ag",), ("sa",), ("sas",), ("sarl",), ("srl",),
    ("spa",), ("bv",), ("nv",), ("as",), ("asa",), ("ab",), ("oy",), ("oyj",), ("aps",), ("kk",),
    ("kg",), ("pte",), ("pty",), ("co",), ("company",),
]
# Short legal forms that are also ordinary words: they count only when written in capitals.
_CAPS_ONLY = frozenset({"as", "sa", "ag", "ab", "nv", "bv", "co", "oy", "kk", "kg", "lp", "spa",
                        "sas", "aps"})
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_POSSESSIVE = re.compile(r"(?:'s|’s|'|’)$")


def _tokens(name: str) -> List[str]:
    s = unicodedata.normalize("NFKC", str(name or ""))
    s = _POSSESSIVE.sub("", s.strip())
    return _TOKEN.findall(s)


def split_legal(name: str) -> Tuple[List[str], Tuple[str, ...]]:
    """(core tokens as written, legal form as a lowercase token tuple — () when none)."""
    toks = _tokens(name)
    for form in _LEGAL:
        n = len(form)
        if len(toks) <= n:
            continue
        tail = toks[-n:]
        if [t.casefold() for t in tail] != list(form):
            continue
        if n == 1 and form[0] in _CAPS_ONLY and not tail[0].isupper():
            continue
        if n == 2 and all(len(x) == 1 for x in form) and not all(t.isupper() for t in tail):
            continue
        return toks[:-n], tuple(form)
    return toks, ()


def fold_key(entity_type: str, name: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
    """`(core, legal form)` — two names of one type are the same identity when their cores are
    equal and their legal forms agree (equal, or one absent). None: this type/name is not folded."""
    if entity_type not in FOLD_TYPES:
        return None
    if entity_type in ORG_TYPES:
        core, legal = split_legal(name)
    else:
        core, legal = _tokens(name), ()
    key = "".join(t.casefold() for t in core)
    if sum(1 for c in key if c.isalpha()) < 3:
        return None
    return key, legal


def compatible(a: Tuple[str, Tuple[str, ...]], b: Tuple[str, Tuple[str, ...]]) -> bool:
    return a[0] == b[0] and (a[1] == b[1] or not a[1] or not b[1])


class FoldIndex:
    """Known names of each type by fold core -> [(canonical name, legal form)]. `lookup` returns
    the ONE canonical name a new spelling folds onto, or None (no match, or two different legal
    forms share the core — ambiguous, so nothing is guessed)."""

    def __init__(self) -> None:
        self._by: Dict[Tuple[str, str], List[Tuple[str, Tuple[str, ...]]]] = {}

    def add(self, entity_type: str, name: str, canonical: Optional[str] = None) -> None:
        fk = fold_key(entity_type, name)
        if fk is None:
            return
        row = self._by.setdefault((entity_type, fk[0]), [])
        item = (canonical or name, fk[1])
        if item not in row:
            row.append(item)

    def lookup(self, entity_type: str, name: str) -> Optional[str]:
        fk = fold_key(entity_type, name)
        if fk is None:
            return None
        cands = {c for c, legal in self._by.get((entity_type, fk[0]), [])
                 if compatible(fk, (fk[0], legal))}
        if len(cands) != 1:
            return None
        return next(iter(cands))

    def __len__(self) -> int:
        return len(self._by)


def canonical_choice(spellings: Sequence[Tuple[str, int]]) -> str:
    """The display spelling for a NEW fold group: the most used one; ties -> the one without a
    legal form, then the one with more letter-case structure written as words ("Kestrel Point" over
    "KESTRELPOINT"), then alphabetical. Deterministic."""
    def rank(item):
        name, count = item
        core, legal = split_legal(name)
        shouting = name.isupper() and len(name) > 4
        return (-count, bool(legal), shouting, -len(core), name)
    return sorted(spellings, key=rank)[0][0]


# Properties that hold another NAME of a node (a legal name, a defined short form). The linker
# links them as surface forms and the fold index folds them onto the node.
ALIAS_PROPS = ("legal_name", "short_name")


def graph_index(rows: Iterable[Dict[str, object]]) -> Tuple[FoldIndex, Dict[Tuple[str, str], str]]:
    """(fold index, exact names) over the graph's entities. `rows` = [{entity_type, name,
    properties}]. `exact` maps (type, casefolded name or alias) -> the node's display name."""
    idx = FoldIndex()
    exact: Dict[Tuple[str, str], str] = {}
    for r in rows:
        et, name = r.get("entity_type"), r.get("name")
        if not et or not name:
            continue
        name = str(name)
        exact.setdefault((et, _low(name)), name)
        idx.add(et, name)
        for p in ALIAS_PROPS:
            v = (r.get("properties") or {}).get(p)
            if isinstance(v, str) and v.strip():
                exact.setdefault((et, _low(v)), name)
                idx.add(et, v, canonical=name)
    return idx, exact


def _low(s: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(s)).casefold().split())


class _DSU:
    def __init__(self):
        self.p: Dict[object, object] = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb, key=str)] = min(ra, rb, key=str)


def canonical_names(spellings: Dict[Tuple[str, str], int], graph: FoldIndex,
                    exact: Dict[Tuple[str, str], str],
                    same: Iterable[Tuple[str, str, str]] = ()) -> Dict[Tuple[str, str], str]:
    """{(type, spelling): canonical spelling} for every spelling that must be REWRITTEN.

    `spellings` = {(type, spelling as written): count in this batch}; `same` = (type, a, b)
    defined-term pairs stated in the batch. Order of precedence: a node the graph already holds
    under this exact name (or alias) keeps it; else the graph node it folds onto; else, among the
    batch's own spellings that fold together (and the defined-term pairs), the `canonical_choice`.
    A fold group whose members carry two DIFFERENT legal forms is left alone (Acme Ltd / Acme Inc)."""
    out: Dict[Tuple[str, str], str] = {}
    dsu = _DSU()
    groups: Dict[object, List[Tuple[str, str]]] = {}
    graph_target: Dict[Tuple[str, str], str] = {}
    for (et, sp) in spellings:
        hit = exact.get((et, _low(sp)))
        if hit is not None:
            graph_target[(et, sp)] = hit
            continue
        g = graph.lookup(et, sp)
        if g is not None:
            graph_target[(et, sp)] = g
    for (et, sp) in spellings:
        fk = fold_key(et, sp)
        node = ("k", et, fk[0]) if fk else ("s", et, _low(sp))
        dsu.find(node)
        groups.setdefault(node, []).append((et, sp))
    for et, a, b in same:
        fa, fb = fold_key(et, a), fold_key(et, b)
        na = ("k", et, fa[0]) if fa else ("s", et, _low(a))
        nb = ("k", et, fb[0]) if fb else ("s", et, _low(b))
        dsu.union(na, nb)
    merged: Dict[object, List[Tuple[str, str]]] = {}
    for node, members in groups.items():
        merged.setdefault(dsu.find(node), []).extend(members)
    for _root, members in merged.items():
        if len(members) < 2 and not any(m in graph_target for m in members):
            continue
        legals = {split_legal(sp)[1] for et, sp in members if et in ORG_TYPES} - {()}
        if len(legals) > 1:
            continue
        targets = {graph_target[m] for m in members if m in graph_target}
        if len(targets) > 1:
            continue          # the batch would join two existing nodes: that is a merge, not ours
        if targets:
            canon = next(iter(targets))
        else:
            canon = canonical_choice([(sp, spellings[(et, sp)]) for et, sp in members])
        for et, sp in members:
            if sp != canon:
                out[(et, sp)] = canon
    return out


def batch_spellings(items: Iterable[Dict]) -> Tuple[Dict[Tuple[str, str], int],
                                                    Dict[Tuple[str, str], List[Dict]]]:
    """({(type, spelling): count}, {(type, spelling): evidence of its first finding}) over a batch
    of proposal kwargs (entity keys and relationship endpoints)."""
    counts: Dict[Tuple[str, str], int] = {}
    ev: Dict[Tuple[str, str], List[Dict]] = {}
    for k in items:
        ch = k.get("change") or {}
        if ch.get("kind") == "entity":
            ends = [(ch.get("entity_type"), ch.get("entity_key"))]
        elif ch.get("kind") == "relationship":
            ends = [(ch.get("from_type"), ch.get("from_key")), (ch.get("to_type"), ch.get("to_key"))]
        else:
            continue
        for et, sp in ends:
            if not et or not isinstance(sp, str) or not sp.strip():
                continue
            counts[(et, sp)] = counts.get((et, sp), 0) + 1
            if (et, sp) not in ev and ch.get("kind") == "entity" and k.get("evidence"):
                ev[(et, sp)] = list(k["evidence"])[:1]
    return counts, ev


def rewrite(items: List[Dict], mapping: Dict[Tuple[str, str], str]) -> int:
    """Rewrite entity keys / relationship endpoints per `mapping` IN PLACE; each rewritten finding
    records `_identity: [{from, to}]` (it becomes `signals.identity`). Returns how many changed."""
    n = 0
    for k in items:
        ch = k.get("change") or {}
        done = []
        if ch.get("kind") == "entity":
            new = mapping.get((ch.get("entity_type"), ch.get("entity_key")))
            if new:
                done.append({"from": ch["entity_key"], "to": new})
                ch["entity_key"] = new
                ch.setdefault("properties", {})["name"] = new
        elif ch.get("kind") == "relationship":
            for tk, kk in (("from_type", "from_key"), ("to_type", "to_key")):
                new = mapping.get((ch.get(tk), ch.get(kk)))
                if new:
                    done.append({"from": ch[kk], "to": new})
                    ch[kk] = new
        if done:
            k.setdefault("_identity", []).extend(done)
            n += 1
    return n


def alias_property_findings(mapping: Dict[Tuple[str, str], str],
                            ev: Dict[Tuple[str, str], List[Dict]],
                            defined: Iterable[Tuple[str, str, str, List[Dict]]] = ()
                            ) -> List[Dict]:
    """Entity findings that record a folded LONG form on its node: `legal_name` when the rewritten
    spelling carried a legal form ("Acme Shipping Limited" -> node "Acme Shipping"), and for a
    defined term (`defined` = (type, long, short, evidence)) whichever of the two is not the node's
    name. Cited by the span that wrote the long form (or the defining parenthesis)."""
    out: List[Dict] = []
    seen = set()

    def emit(et, node, prop, value, evidence, why):
        k = (et, node, prop)
        if k in seen or not evidence or _low(value) == _low(node):
            return
        seen.add(k)
        out.append({"change": {"kind": "entity", "entity_type": et, "entity_key": node,
                               "properties": {"name": node, prop: value}},
                    "evidence": list(evidence), "confidence": None, "_basis": "extracted",
                    "_competing": None, "_text": node, "_extractor": "pattern",
                    "rationale": why})
    for et, long_, short, evidence in defined:
        node = mapping.get((et, long_)) or mapping.get((et, short)) or short
        other = long_ if _low(node) != _low(long_) else short
        prop = "legal_name" if other == long_ and split_legal(long_)[1] else (
            "short_name" if other == short else "legal_name")
        emit(et, node, prop, other, evidence,
             f"Defined in the document: {long_} (“{short}”)")
    for (et, sp), node in sorted(mapping.items()):
        if et in ORG_TYPES and split_legal(sp)[1] and not split_legal(node)[1]:
            emit(et, node, "legal_name", sp, ev.get((et, sp)),
                 f"The same name with its legal form: {sp}")
    return out


# ── defined terms ────────────────────────────────────────────────────────────────────────────
_Q_OPEN = "\"“‘'"
_Q_CLOSE = "\"”’'"
# Inside the parenthesis right after a name: (“Short”), (the “Company”), (“Short” or the
# “Supplier”), (together, the “Group”), (hereinafter “Short”).
_DEF_PAREN = re.compile(r"^\s*\(\s*(?P<body>[^()]{1,160})\)")
_DEF_TERM = re.compile(r"(?:(?:the|a|an)\s+)?[" + _Q_OPEN + r"](?P<t>[^" + _Q_CLOSE
                       + r"]{1,60})[" + _Q_CLOSE + r"]", re.IGNORECASE)
_DEF_BARE_ROLE = re.compile(r"^\s*(?:hereinafter\s+|together\s*,?\s*)?the\s+(?P<t>Company|Group|"
                            r"Target|Supplier|Customer|Client|Vendor|Provider|Licensor|Licensee|"
                            r"Buyer|Seller|Purchaser|Borrower|Lender|Business)\s*$", re.IGNORECASE)
ROLE_TERMS = frozenset({"company", "group", "target", "supplier", "customer", "client", "vendor",
                        "provider", "licensor", "licensee", "buyer", "seller", "purchaser",
                        "borrower", "lender", "business", "parties", "party", "agreement",
                        "services", "service", "platform", "product", "products", "software"})


def defined_terms(text: str, mentions: Iterable[Tuple[int, int, str, str]]
                  ) -> Tuple[List[Dict[str, object]], List[Dict[str, object]]]:
    """Defined-term statements right after a mention: `(aliases, roles)`.

    `mentions` = (start, end, name, type). Returns
      aliases: [{type, name, alias, span: (a, b)}]  — "X (“Y”)": Y is another name of X
      roles:   [{type, name, role, span: (a, b)}]    — "X (the “Company”)": the Company = X
    `span` covers the name and its parenthesis: the quote a finding cites."""
    aliases: List[Dict[str, object]] = []
    roles: List[Dict[str, object]] = []
    for a, b, name, et in mentions:
        m = _DEF_PAREN.match(text[b:b + 200])
        if not m:
            continue
        body = m.group("body")
        span = (a, b + m.end())
        terms = [t.group("t").strip() for t in _DEF_TERM.finditer(body)]
        bare = _DEF_BARE_ROLE.match(body)
        if not terms and bare:
            terms = [bare.group("t")]
        if not terms:
            # CG 2.8: an unquoted acronym that spells the name's initials — "Kestrel Maritime
            # Data (KMD)" — defines it too (canongraph/partial_names.py)
            from .partial_names import acronym_of
            b0 = body.strip()
            if " " not in b0 and acronym_of(b0, name, et):
                terms = [b0]
        for t in terms:
            low = " ".join(t.casefold().split())
            if not low or low == " ".join(str(name).casefold().split()):
                continue
            if low in ROLE_TERMS or low.startswith("the "):
                roles.append({"type": et, "name": name, "role": low.removeprefix("the "),
                              "span": span})
            elif any(c.isupper() for c in t) and len(t) <= 60:
                aliases.append({"type": et, "name": name, "alias": " ".join(t.split()),
                                "span": span})
    return aliases, roles
