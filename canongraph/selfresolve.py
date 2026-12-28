"""Self-resolving duplicates (cg80): decide "are these two the same thing?" from evidence, and ask
a person only when the evidence cannot settle it.

WHY. On a real memory the Needs-you queue held about 400 questions, most of them "same thing?" —
an acronym next to its expansion, a company with and without its legal form, two spellings of one
name. The documents usually settle those; a person should only see the pairs they cannot.

THE VERDICT. `classify(a, b, ctx)` -> `{verdict, code, reason, winner, loser, span}` for two live
nodes of one type, `verdict` one of:

  merge     STRONG evidence they are one thing — merged automatically (recorded, undoable):
              stated      a document SAYS so: "X (formerly Y)", "X, also known as Y", "X d/b/a Y",
                          "X, trading as Y", "Y (now X)", "Y was renamed X", "Y rebranded as X",
                          "Y changed its name to X", a quoted definition `X Ltd (“Y”)`, and — for
                          an acronym or a short form of the other — an unquoted `X (Y)`
              spelling    the same name once case, spacing and punctuation are ignored
              legal_form  the same name with an equivalent or absent legal form ("Ltd" =
                          "Limited", "Inc." = "Incorporated", "Pte Ltd" = "Pte. Limited")
              identifier  the same registry identifier (LEI, company number, DUNS, ISIN, VAT,
                          ticker), or the same non-generic e-mail (people) / website (an
                          organization and a SHORT form of its name)
              acronym     an acronym of 3+ capitals spelling exactly the initials of the other's
                          capitalised words, when no other name in the memory spells it and no
                          document expands it as something else
  distinct  the evidence says they DIFFER — kept apart without asking (set aside, restorable):
              numbers     the names differ in a number ("Fund II" / "Fund III", "2021" / "2022")
              related     the graph holds an edge between them
              identifiers two different registry identifiers
              parent      a parent, region or other legal entity of the brand ("Acme" / "Acme
                          Holdings" / "Acme UK"; a parent is not its subsidiary)
              legal_family two different legal forms (sister companies in two jurisdictions)
              registered  a short name and a registered company of the brand ("Acme" / "Acme
                          Shipping Company LLC" — usually a subsidiary)
              siblings    one brand, two different businesses ("Acme Foods" / "Acme Technologies")
              edition     a product or project and a longer name of it (another edition / module)
              people      two people: different surnames, incompatible first names, or different
                          organizations
  ask       anything else: a short form never defined, two first names that could be one
            person, an acronym two names spell, a similar spelling. Only these reach Needs you.

A document statement beats every negative except an edge between the two — "unless a document
says they're the same" (a parent defined as the short name of its subsidiary in a contract is the
same party for that contract). Nothing here is a similarity score: there is no threshold to be
wrong at. PURE: names, properties, documents and edges in; verdicts out.
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import identity
from . import partial_names as PN

ACTOR = PN.ACTOR
MERGE, DISTINCT, ASK = "merge", "distinct", "ask"

# Legal forms that are the same form written two ways (identity._LEGAL token tuples).
_FAMILY = {
    ("limited",): "ltd", ("ltd",): "ltd", ("private", "limited"): "ltd", ("co", "ltd"): "ltd",
    ("inc",): "inc", ("incorporated",): "inc",
    ("corp",): "corp", ("corporation",): "corp",
    ("co",): "co", ("company",): "co",
    ("plc",): "plc", ("public", "limited", "company"): "plc",
    ("pte", "ltd"): "pte", ("pte",): "pte",
    ("pty", "ltd"): "pty", ("pty",): "pty",
    ("s", "a"): "sa", ("sa",): "sa", ("b", "v"): "bv", ("bv",): "bv", ("n", "v"): "nv",
    ("nv",): "nv", ("s", "l"): "sl",
    ("pte", "limited"): "pte", ("pty", "limited"): "pty", ("co", "limited"): "ltd",
}


def legal_family(form: Tuple[str, ...]) -> Optional[str]:
    if not form:
        return None
    return _FAMILY.get(tuple(form), "+".join(form))


# "Private Limited" is what Ltd / Pte Ltd / Pty Ltd stand for: compatible with each of them
_PRIVATE = "private"
_FAMILY[("private", "limited")] = _PRIVATE


def families_compatible(fa: Optional[str], fb: Optional[str]) -> bool:
    if not fa or not fb or fa == fb:
        return True
    return _PRIVATE in (fa, fb) and {fa, fb} - {_PRIVATE} <= {"ltd", "pte", "pty"}


# Business acronyms that are not names even when an extractor typed them as one.
GENERIC_ACRONYMS = frozenset("""
ERP CRM HR IT AI ML API SDK CEO CFO COO CTO CIO CMO CRO VP SVP EVP GM MD USA UK EU EBITDA ARR
MRR KPI OKR ESG IPO ROI NPV IRR NDA SOW RFP RFQ LOI SPA TSA SLA QA QC MVP POC PMO SOC ISO
LLC LTD PLC INC FAQ PDF CSV TBD TBC YOY QOQ CAGR GMV AOV LTV CAC NPS SKU POS EBIT EPS CAPEX OPEX
FTE FTES PE VC LP GP AUM BMS HVAC IOT CPU GPU SQL AWS GCP GTM B2B B2C P&L PNL
AGM EGM PCI KYC AML TAM QBR RFI SOX
""".upper().split())

STRONG_ID_KEYS = ("lei", "company_number", "registration_number", "registry_number", "duns",
                  "isin", "vat_number", "vat", "cik", "crn", "ein")
WEAK_ID_KEYS = ("ticker", "symbol")   # one exchange's code, not a global identity
EMAIL_KEYS = ("email", "emails", "e_mail", "email_address")
WEB_KEYS = ("website", "url", "domain", "homepage", "web", "site")
GENERIC_MAIL = frozenset("""
info contact hello admin sales support team office enquiries enquiry inquiries noreply no-reply
mail help billing accounts finance hr jobs careers press media marketing service services
""".split())
WEBMAIL = frozenset("""
gmail.com googlemail.com outlook.com hotmail.com live.com yahoo.com icloud.com me.com aol.com
proton.me protonmail.com gmx.com gmx.de mail.com yandex.ru qq.com 163.com
""".split())

# A few given-name variants (a nickname never merges on its own; it only keeps two first names
# from reading as two people).
_NICK = {frozenset(p) for p in (
    ("robert", "bob"), ("robert", "rob"), ("robert", "bobby"), ("william", "bill"),
    ("william", "will"), ("william", "liam"), ("richard", "rick"), ("richard", "dick"),
    ("james", "jim"), ("james", "jimmy"), ("michael", "mike"), ("christopher", "chris"),
    ("christina", "chris"), ("christine", "chris"), ("elizabeth", "liz"), ("elizabeth", "beth"),
    ("katherine", "kate"), ("catherine", "kate"), ("katherine", "kathy"), ("margaret", "maggie"),
    ("margaret", "meg"), ("jonathan", "jon"), ("nathan", "nate"), ("nathaniel", "nate"),
    ("daniel", "dan"), ("daniel", "danny"), ("samuel", "sam"), ("samantha", "sam"),
    ("alexander", "alex"), ("alexandra", "alex"), ("benjamin", "ben"), ("thomas", "tom"),
    ("joseph", "joe"), ("joshua", "josh"), ("matthew", "matt"), ("andrew", "andy"),
    ("anthony", "tony"), ("edward", "ed"), ("edward", "ted"), ("frederick", "fred"),
    ("patricia", "pat"), ("patrick", "pat"), ("stephen", "steve"), ("steven", "steve"),
    ("timothy", "tim"), ("victoria", "vicky"), ("jennifer", "jen"), ("rebecca", "becky"),
    ("priyanka", "priya"), ("susan", "sue"), ("deborah", "deb"), ("david", "dave"),
    ("gregory", "greg"), ("jeffrey", "jeff"), ("kenneth", "ken"), ("lawrence", "larry"),
    ("nicholas", "nick"), ("peter", "pete"), ("ronald", "ron"), ("donald", "don"),
    ("charles", "charlie"), ("charles", "chuck"), ("henry", "harry"), ("john", "jack"),
)}

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9,
          "x": 10, "xi": 11, "xii": 12}
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass
class Node:
    entity_id: str
    entity_type: str
    name: str
    props: Dict[str, Any] = field(default_factory=dict)
    degree: int = 0


def _low(s: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(s or "")).casefold().split())


def _words(s: str) -> List[str]:
    return [w.casefold() for w in _WORD.findall(unicodedata.normalize("NFKC", str(s or "")))]


_NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}
_NUMBER_WORDS.update({w: i for i, w in enumerate(
    "zeroth first second third fourth fifth sixth seventh eighth ninth tenth".split())})


def _numbers(name: str) -> List[int]:
    """Digit runs ("5.0" is 5), roman numerals and number words written as their own word after
    the first ("Fund II" -> [2], "Draftwell Seven" -> [7]; never "I. Marsh", "One Group")."""
    n = re.sub(r"(\d)\.0+\b", r"\1", str(name or ""))
    out = [int(x) for x in re.findall(r"\d+", n)]
    # a roman numeral is a word of its own after the first ("Fund II", "Phase IV Rollout") —
    # never a letter inside "Q&V" or an initial "I. Marsh"
    for m in re.finditer(r"(?<=\s)([IVX]{1,4})(?=$|[\s,;:)])", n):
        if m.group(1).casefold() in _ROMAN:
            out.append(_ROMAN[m.group(1).casefold()])
    for i, w in enumerate(_WORD.findall(n)):
        if i and not w.isdigit() and w.casefold() in _NUMBER_WORDS:
            out.append(_NUMBER_WORDS[w.casefold()])
    return sorted(out)


def numbers_differ(a: str, b: str) -> bool:
    if _numbers(a) != _numbers(b):
        return True
    wa = _norm_words(_WORD.findall(a))
    wb = _norm_words(_WORD.findall(b))
    if len(wa) == len(wb) and len(wa) >= 2:
        diff = [(x, y) for x, y in zip(wa, wb) if x != y]
        if len(diff) == 1 and len(diff[0][0]) == 1 and len(diff[0][1]) == 1:
            return True                      # "Series B" / "Series C", "Fund A" / "Fund B"
    return False


def strip_legal(name: str) -> Tuple[List[str], Tuple[str, ...]]:
    """`identity.split_legal`, repeated: "Peltrix Pte. Limited" -> (["Peltrix"], ("pte",
    "limited")); a trailing "Co" / "Co." counts in any case when two words remain."""
    core, legal = identity.split_legal(name)
    while legal:
        more_core, more = identity.split_legal(" ".join(core))
        joined = tuple(more) + tuple(legal)
        # only a combination that IS one legal form ("Pte. Limited"); "Shipping Company LLC"
        # keeps "Company" — part of a registered company's name, usually another entity
        if not more or not more_core or joined not in _FAMILY:
            break
        core, legal = more_core, joined
    if not legal and len(core) >= 3 and core[-1].casefold() == "co":
        core, legal = core[:-1], ("co",)
    return core, legal


def _core(etype: str, name: str) -> Tuple[str, Tuple[str, ...]]:
    """(folded core with roman numerals as numbers, legal form)."""
    name = re.sub(r"(\d)\.0+\b", r"\1", str(name or ""))      # "5.0" = "5"
    if etype in identity.ORG_TYPES:
        core, legal = strip_legal(name)
    else:
        core, legal = identity._tokens(name), ()
    return "".join(_norm_words(core)), tuple(legal)


def _norm_words(core: Sequence[str]) -> List[str]:
    """Lowercased words with numbers written one way: roman numerals and number words after the
    first word, "v4", "Version 4" -> "4"."""
    parts = []
    for i, t in enumerate(core):
        low = t.casefold()
        if i and t.isupper() and low in _ROMAN and len(t) <= 4:
            parts.append(str(_ROMAN[low]))
        elif i and low in _NUMBER_WORDS:
            parts.append(str(_NUMBER_WORDS[low]))
        elif re.fullmatch(r"v\d+", low):
            parts.append(low[1:])                    # "v4" = "4"
        elif low in ("version", "ver") and i + 1 < len(core) and core[i + 1].isdigit():
            continue                                 # "Version 4" = "4"
        else:
            parts.append(low)
    return parts


# ── identifiers ─────────────────────────────────────────────────────────────────────────────

def _vals(props: Dict[str, Any], keys: Sequence[str]) -> List[str]:
    out = []
    for k in keys:
        v = (props or {}).get(k)
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            if isinstance(x, (str, int)) and str(x).strip():
                out.append(str(x).strip())
    return out


def _email(v: str) -> Optional[str]:
    v = v.strip().strip("<>").casefold()
    m = re.fullmatch(r"([a-z0-9._%+\-]+)@([a-z0-9.\-]+\.[a-z]{2,})", v)
    if not m:
        return None
    if m.group(1) in GENERIC_MAIL or m.group(2) in WEBMAIL or \
            re.search(r"family|household|home|team|office|shared", m.group(1)):
        return None
    return v


def _domain(v: str) -> Optional[str]:
    v = v.strip().casefold()
    v = re.sub(r"^[a-z]+://", "", v)
    v = v.split("/")[0].split("?")[0].split("#")[0]
    if v.startswith("www."):
        v = v[4:]
    if "@" in v:
        v = v.split("@", 1)[1]
    if not re.fullmatch(r"[a-z0-9\-]+(\.[a-z0-9\-]+)+", v) or v in WEBMAIL:
        return None
    return v


def _registry(props) -> Dict[str, str]:
    out = {}
    for k in STRONG_ID_KEYS:
        vs = _vals(props, (k,))
        if vs:
            out[k] = re.sub(r"[\s\-.]", "", vs[0]).casefold()
    return out


def identifiers(a: Node, b: Node) -> Optional[str]:
    """'registry' (one shared registry id), 'conflict' (two different ones of one kind), 'email',
    'website' (a shared non-generic e-mail / domain), or None."""
    ra, rb = _registry(a.props), _registry(b.props)
    shared = [k for k in ra if k in rb]
    if any(ra[k] != rb[k] for k in shared):
        return "conflict"
    if shared:
        return "registry"
    ea = {e for e in (_email(v) for v in _vals(a.props, EMAIL_KEYS)) if e}
    eb = {e for e in (_email(v) for v in _vals(b.props, EMAIL_KEYS)) if e}
    if ea & eb:
        return "email"
    da = {d for d in (_domain(v) for v in _vals(a.props, WEB_KEYS)) if d}
    db = {d for d in (_domain(v) for v in _vals(b.props, WEB_KEYS)) if d}
    if da & db:
        return "website"
    ta = {v.casefold() for v in _vals(a.props, WEAK_ID_KEYS)}
    tb = {v.casefold() for v in _vals(b.props, WEAK_ID_KEYS)}
    if ta & tb:
        return "website"                  # as weak as a shared website
    if da and db:
        return "websites_differ"
    return None


# ── what documents say ──────────────────────────────────────────────────────────────────────

_Q = "\"“”‘’'"
# cg80 review C1: only an explicit IDENTITY statement merges ("X, also known as Y", "X d/b/a Y",
# "X (trading as Y)", a quoted defined term). "formerly / previously / now / renamed / rebranded /
# changed its name / converted" may be a rename, a replacement or a succession of providers
# ("Auditor: Brightmoor LLP (now Calder LLP)") — never merged automatically, at most asked.
_KEY_IDENTITY = (r"(?:a\.k\.a\.?|aka|also\s+known\s+as|d/b/a|dba|doing\s+business\s+as|trading\s+as|"
                 r"operating\s+as|t/a|(?:which|that|who)\s+trades\s+as|trades\s+as)")
_KEY_CHANGE = r"(?:formerly(?:\s+known\s+as)?|previously(?:\s+known\s+as)?|f/k/a|fka)"
_KEY_AFTER = r"(?:" + _KEY_CHANGE + r"|" + _KEY_IDENTITY + r")"
_END = r"(?![\w'’])(?!\s+[A-Z0-9])"
_LEGAL_TAIL = (r"(?:(?:\s*,\s*|\s+)(?:Ltd\.?|Limited|Inc\.?|Incorporated|LLC|LLP|plc|PLC|GmbH|AG|SA|"
               r"S\.A\.|BV|B\.V\.|NV|AS|ASA|AB|Corp\.?|Corporation|Co\.?|Company|"
               r"Pte\.?\s+(?:Ltd\.?|Limited)|Pty\.?\s+(?:Ltd\.?|Limited))){0,2}")          # the name ends here: no 's, no further capitalised word

IDENTITY, CHANGE, ROLE = "identity", "change", "role"

# A role, label or bio before the statement: the clause is about a person's employer, a provider
# or an auditor, not the organization's own name ("Auditor: A (now B)", "Dana Reyes – CFO, Nexa
# (formerly Corvel)", "Partner at Nexa, formerly Corvel", "went to Nexa, previously Corvel").
_ROLE_CTX = re.compile(
    r"(?i)(?::|[–—]|\s-\s|\b(?:ceo|cfo|coo|cto|cio|cmo|chair\w*|partner|director|manager|head|vp|"
    r"svp|evp|president|founder|co-?founder|officer|employee|consultant|analyst|associate|"
    r"principal|advis[oe]r|counsel|auditor|auditors|audit|provider|supplier|vendor|lender|bank|"
    r"banker|broker|customer|client|competitor|rival|bidder|contract|tender|at|joined|from|with|"
    r"by|via|to|replac\w*|acquir\w*|successor|predecessor|went|moved|switched|appointed|hired|"
    r"engaged|uses|used|since|until)\b)")


def _role_context(text: str, start: int) -> bool:
    """A role / label / bio word on the same line, up to 80 characters before `start`."""
    lo = max(0, start - 80)
    head = text[lo:start]
    cut = max(head.rfind("\n"), head.rfind(". "))
    if cut >= 0:
        head = head[cut + 1:]
    return bool(_ROLE_CTX.search(head))


def _nm(name: str) -> str:
    return r"[" + _Q + r"]?" + re.escape(name) + r"[" + _Q + r"]?"


_ROLE_WORDS = frozenset(identity.ROLE_TERMS | {
    "purchaser", "purchasers", "buyers", "vendors", "guarantor", "guarantors",
    "borrowers", "lenders", "obligors", "shareholders", "investors", "managers", "partners",
    "consortium", "bidder", "bidders", "acquirer", "issuer", "licensors", "licensees",
    "contractor", "subcontractor", "employer", "landlord", "tenant", "owner", "operator"})


def _role_word(name: str) -> bool:
    words = _low(name).removeprefix("the ").split()
    if not words:
        return False
    phrase = " ".join(words)
    return phrase in _ROLE_WORDS or phrase.rstrip("s") in _ROLE_WORDS


def stated(text: str, x: str, y: str, related: bool) -> Optional[Tuple[int, int, str, str]]:
    """(start, end, current name, strength) of a sentence in `text` stating that `x` and `y` name
    one thing, or None. `strength` is IDENTITY (an explicit identity statement outside any role /
    bio / provider context: the only kind that merges) or CHANGE ("formerly", "now", "renamed" …,
    or an identity wording in a role context: at most asked). `related`: the two names are an
    acronym / short form of each other, so the bare parenthesis `X (Y)` defines too
    (partial_names.definition)."""
    if x not in text or y not in text:
        return None
    if _role_word(x) or _role_word(y):
        return None                  # "the Purchaser" names a role in one document, not a party
    found = None
    for cur, old in ((x, y), (y, x)):
        c, o = re.escape(cur), _nm(old)
        pats = [
            # X (also known as Y) / X, d/b/a Y — identity
            (IDENTITY, r"(?<!\w)" + c + r"(?:\s*(?:,\s*)?\(\s*|\s*,\s*|\s+)" + _KEY_IDENTITY
             + r"\s+" + o + _END),
            # X Ltd (“Y”) — a quoted defined term that is not a role — identity
            (IDENTITY, r"(?<!\w)" + c + _LEGAL_TAIL + r"\s*\(\s*(?:the\s+|"
             r"hereinafter\s+(?:the\s+)?|together\s*,?\s*the\s+)?[" + _Q + r"]" + re.escape(old)
             + r"[" + _Q + r"]\s*(?:\)|,|;|\s+or\b)"),
            # X (formerly Y) — a rename, a replacement or a new provider: asked
            (CHANGE, r"(?<!\w)" + c + r"(?:\s*(?:,\s*)?\(\s*|\s*,\s*|\s+)" + _KEY_CHANGE + r"\s+"
             + o + _END),
            # Y (now X) / Y, now X,
            (CHANGE, r"(?<!\w)" + _nm(old) + r"\s*(?:\(|,)\s*now\s+" + _nm(cur) + r"\s*(?:\)|,|;)"),
            # Y was renamed X / Y rebranded as X / Y changed its name to X
            (CHANGE, r"(?<!\w)" + _nm(old) + r"\s+(?:(?:was|has\s+been|had\s+been|is\s+being)\s+)?"
             r"(?:renamed(?:\s+itself)?|rebranded)(?:\s+(?:as|to))?\s+" + _nm(cur) + _END),
            (CHANGE, r"(?<!\w)" + _nm(old) + r"\s+changed\s+its\s+name\s+to\s+" + _nm(cur) + _END),
            # Y converted into X / Y re-registered as X
            (CHANGE, r"(?<!\w)" + _nm(old) + r"\s+(?:was\s+)?(?:converted\s+(?:in)?to|re-?registered\s+"
             r"as)\s+" + _nm(cur) + _END),
            # (someone) rebranded / renamed Y as X
            (CHANGE, r"(?:rebranded|renamed)\s+" + _nm(old) + r"\s+(?:as|to)\s+" + _nm(cur) + _END),
        ]
        for strength, p in pats:
            m = re.search(p, text)
            if not m:
                continue
            if _role_context(text, m.start()):
                strength = ROLE            # a bio / provider / auditor line: never filed, never merged
            hit = (m.start(), m.end(), cur, strength)
            if strength == IDENTITY:
                return hit
            if found is None or (found[3] == ROLE and strength == CHANGE):
                found = hit
    if related:
        sp = PN.definition(text, x, y) or PN.definition(text, y, x)
        if sp:
            long_ = x if len(x) >= len(y) else y
            strength = ROLE if _role_context(text, sp[0]) else IDENTITY
            hit = (sp[0], sp[1], long_, strength)
            if strength == IDENTITY:
                return hit
            found = found or hit
    return found


# ⚠️ ONE way to split every whitespace run (review cg80 #2): `\s+(?:connector\s+)?Word`, never
# `\s+connector?\s*Word` — the latter backtracks super-polynomially on column-spaced text, and
# Python's `re` holds the GIL. Texts are also whitespace-collapsed before these run (`_flat`).
_CONN = r"(?:of|and|&|for|the|de|du|von|van)"
_ACR_DEF = re.compile(r"([A-Z][\w&\-]*(?:\s+(?:" + _CONN + r"\s+)?[A-Z][\w&\-]*){1,7})"
                      r"\s?\(\s?([A-Z][A-Za-z.&]{1,9})\s?\)")
_ACR_ANY = re.compile(r"(?<![\w])([A-Z]{2,9})\s?\(\s?([A-Za-z]\w*(?:[ \-][A-Za-z]\w*){1,7})"
                      r"\s?\)|(?<![\w])([A-Za-z]\w*(?:[ \-][A-Za-z]\w*){1,7})\s?\(\s?([A-Z]{2,9})\s?\)")
_ACR_DEF_REV = re.compile(r"(?<![\w])([A-Z][A-Z.&]{1,9})\s?\(\s?([A-Z][\w&\-]*(?:\s+(?:" + _CONN
                          + r"\s+)?[A-Z][\w&\-]*){1,7})\s?\)")


def _flat(text: str) -> str:
    """Whitespace runs as one space — what the name-scanning regexes read (offsets not needed)."""
    return re.sub(r"\s+", " ", text or "")


BRAND_FAMILY_MIN = 3
_GROUP_REL = re.compile(
    r"(?i)\b(?:subsidiar(?:y|ies)|parent(?:\s+company)?|affiliat\w*|a\s+member\s+of|owned\s+by|"
    r"wholly[- ]owned|majority[- ]owned|general\s+partner|limited\s+partner|fund\s+vehicle|"
    r"investment\s+vehicle|feeder\s+fund|managed\s+by|advised\s+by|manager\s+of|sister\s+compan\w*|"
    r"controlled\s+by|holding\s+company\s+(?:of|for)|spun\s+(?:off|out)|spin-?off|"
    r"division\s+of|branch\s+of|unit\s+of)\b")


class Context:
    """What a verdict may read besides the two nodes: every live node of the memory (for "does
    another name spell this acronym?"), the documents, the edges, and the pairs a person undid."""

    def __init__(self, nodes: Iterable[Node], docs: Iterable[Tuple[str, str]] = (),
                 edges: Iterable[Tuple[str, str]] = (),
                 undone: Iterable[tuple] = (),
                 merged: Iterable[Tuple[str, str]] = ()):
        """`undone`: pairs kept apart by a person — `(type, a, b)` (a rejection: never merged,
        never asked again automatically) or `(type, a, b, docs)` (an undone automatic merge and
        the documents that justified it: never merged again, but asked when NEW evidence comes).
        `merged`: (winner name, loser name) of every merge still in the log — the clusters a
        "kept apart" pair must never be joined across (review cg80 I4: a third spelling)."""
        self.nodes = list(nodes)
        self.docs = [(d, t or "") for d, t in docs]
        self.edges = {frozenset((a, b)) for a, b in edges if a and b and a != b}
        self._uf: Dict[str, str] = {}
        for w, l in merged:
            if w and l:
                self._union(_low(w), _low(l))
        # keyed on names only, never the type: a retyped node keeps its constraint (review M2)
        self.undone: Set[Tuple[str, str]] = set()
        self._reask: Dict[frozenset, Set[str]] = {}
        self._never: Set[frozenset] = set()
        for row in undone:
            t, a, b = row[0], row[1], row[2]
            if not a or not b:
                continue
            self.undone.add((_low(a), _low(b)))
            key = frozenset((self._root(_low(a)), self._root(_low(b))))
            if len(key) < 2:
                key = frozenset((a, b))       # a case-only pair ("ACME" / "Acme"): exact names
            if len(row) > 3 and row[3] is not None:
                self._reask.setdefault(key, set()).update(row[3])
            else:
                self._never.add(key)
        self._initials: Dict[str, Set[str]] = {}
        for n in self.nodes:
            if n.entity_type == "person":
                continue
            for ini in (PN.initials(n.entity_type, n.name), PN.initials("", n.name)):
                if ini:
                    self._initials.setdefault(ini, set()).add(_low(n.name))
        self._defs: Optional[Dict[str, Set[str]]] = None

    # ── "kept apart" constraints over merge clusters (union-find on names) ──
    def _root(self, x: str) -> str:
        uf = self._uf
        r = x
        while uf.get(r, r) != r:
            r = uf[r]
        while uf.get(x, x) != r:
            uf[x], x = r, uf[x]
        return r

    def _union(self, a: str, b: str) -> None:
        ra, rb = self._root(a), self._root(b)
        if ra != rb:
            self._uf[rb] = ra

    def kept_apart(self, a: Node, b: Node) -> Optional[str]:
        """'never' (a person rejected a pair across these two clusters), 'reask' (an automatic
        merge across them was undone) or None."""
        key = frozenset((self._root(_low(a.name)), self._root(_low(b.name))))
        if len(key) < 2:
            key = frozenset((a.name, b.name))
            if len(key) < 2:
                return None
        if key in self._never:
            return "never"
        if key in self._reask:
            return "reask"
        return None

    def reask_docs(self, a: Node, b: Node) -> Set[str]:
        key = frozenset((self._root(_low(a.name)), self._root(_low(b.name))))
        if len(key) < 2:
            key = frozenset((a.name, b.name))
        return set(self._reask.get(key) or ())

    def group_relation(self, x: str, y: str) -> bool:
        """A document sentence states a parent / subsidiary / affiliate / fund-vehicle relation
        between the two names ("Brindle Ltd is the UK subsidiary of Brindle") — review cg80 I2.
        The shorter name must occur on its own (not only inside the longer one, and not followed
        by another capitalised word: "Brindle Group" is not "Brindle")."""
        long_, short = (x, y) if len(x) >= len(y) else (y, x)
        rx_short = re.compile(r"(?<![\w])" + re.escape(short) + r"(?![\w'’])(?!\s+[A-Z0-9])")
        for _d, t in self.docs_naming(long_):
            if short not in t:
                continue
            for sent in re.split(r"(?<=[.!?;])\s+|\n+", t):
                if long_ not in sent:
                    continue
                rest = sent.replace(long_, " \u0000 ")
                if short != long_ and not rx_short.search(rest):
                    continue
                if _GROUP_REL.search(sent):
                    return True
        return False

    def prefix_family(self, et: str, short: str) -> int:
        """How many OTHER live names (any type but a person — a brand's products are often filed
        as products) are `short` followed by more words."""
        key = (et, _low(short))
        fam = getattr(self, "_fam", None)
        if fam is None:
            fam = self._fam = {}
        if key not in fam:
            base = _low(short) + " "
            fam[key] = len({_low(n.name) for n in self.nodes
                            if n.entity_type != "person" and _low(n.name).startswith(base)})
        return fam[key]

    def related(self, a: Node, b: Node) -> bool:
        return frozenset((a.entity_id, b.entity_id)) in self.edges

    def expansions(self, letters: str) -> Set[str]:
        return set(self._initials.get(letters, set()))

    def acronym_definitions(self) -> Dict[str, Set[str]]:
        """letters -> the expansions documents write for them ("Battery Management System (BMS)",
        "BMS (Battery Management System)")."""
        if self._defs is None:
            from .admission import acronym_letters
            out: Dict[str, Set[str]] = {}
            for _d, t in self.docs:
                if "(" not in t:
                    continue
                t = _flat(t)
                for m in _ACR_DEF.finditer(t):
                    long_, acr = m.group(1), m.group(2)
                    self._add_def(out, acronym_letters(acr), long_)
                for m in _ACR_DEF_REV.finditer(t):
                    acr, long_ = m.group(1), m.group(2)
                    self._add_def(out, acronym_letters(acr), long_)
                for m in _ACR_ANY.finditer(t):
                    acr, long_ = (m.group(1), m.group(2)) if m.group(1) else (m.group(4),
                                                                              m.group(3))
                    letters = acronym_letters(acr)
                    ws = [w for w in re.split(r"[\s\-]+", long_) if w and
                          w.casefold() not in PN._CONNECT]
                    if letters and len(ws) >= len(letters):
                        tail = ws[-len(letters):]
                        if "".join(w[0] for w in tail).upper() == letters:
                            out.setdefault(letters, set()).add(_low(" ".join(tail)))
            self._defs = out
        return self._defs

    @staticmethod
    def _add_def(out, letters, long_):
        if not letters:
            return
        words = long_.split()
        # the expansion is the LAST len(letters)+connectors words that spell it
        for i in range(len(words)):
            cand = " ".join(words[i:])
            ini = PN.initials("organization", cand)
            if ini == letters:
                out.setdefault(letters, set()).add(_low(cand))
                return

    def nee(self, given: List[str], sa: str, sb: str):
        """(doc, start, end) of `Given Surname (née Other)` naming the two surnames, or None."""
        if not given or not sa or not sb:
            return None
        g = re.escape(given[0])
        for x, y in ((sa, sb), (sb, sa)):
            rx = re.compile(r"(?<!\w)" + g + r"\s+(?:\w\.?\s+)?" + re.escape(x) +
                            r"\s*\(\s*(?:n[ée]e|born|formerly)\s+" + re.escape(y) + r"\s*\)",
                            re.IGNORECASE)
            for d, t in self.docs_naming_ci(x):
                m = rx.search(t)
                if m:
                    return d, m.start(), m.end()
        return None

    def nickname(self, ga: List[str], gb: List[str], surname: str):
        """(doc, start, end) of `First "Nick" Surname` naming both first names, or None."""
        if not ga or not gb or not surname or ga[0] == gb[0]:
            return None
        for x, y in ((ga[0], gb[0]), (gb[0], ga[0])):
            rx = re.compile(r"(?<!\w)" + re.escape(x) + r"\s+[\"“‘'(]\s*" + re.escape(y)
                            + r"\s*[\"”’')]\s+" + re.escape(surname) + r"(?!\w)", re.IGNORECASE)
            for d, t in self.docs_naming_ci(surname):
                m = rx.search(t)
                if m:
                    return d, m.start(), m.end()
        return None

    def used_as_noun(self, acronym: str) -> bool:
        """'the AGM', 'an NDA', 'its BMS': a determiner before the acronym, anywhere."""
        rx = re.compile(r"(?<!\w)(?:the|a|an|its|our|their|this|that|each|every|per)\s+"
                        + re.escape(acronym) + r"(?!\w)", re.IGNORECASE)
        rx_exact = re.compile(re.escape(acronym))
        for _d, t in self.docs_naming(acronym):
            for m in rx.finditer(t):
                if rx_exact.search(m.group(0)):
                    return True
        return False

    def defined_as_phrase(self, acronym: str, long_: str) -> bool:
        """'KMT stands for kilometric tonnage', 'PCG, i.e. ...', 'trk (truck)': the documents say
        what the acronym means and it is not `long_`; or it is written in lowercase as a word."""
        low = acronym.casefold()
        rx = re.compile(r"(?<!\w)" + re.escape(acronym) + r"\s*(?:,\s*)?(?:stands\s+for|is\s+short"
                        r"\s+for|short\s+for|means|meaning|i\.e\.,?|refers\s+to|=)\s+([^.;,\n)]{3,80})",
                        re.IGNORECASE)
        lw = _low(long_)
        for _d, t in self.docs_naming_ci(low):
            for m in rx.finditer(t):
                phrase = _low(m.group(1))
                if not phrase.startswith(lw) and lw not in phrase:
                    return True
            if re.search(r"(?<![\w])" + re.escape(low) + r"(?![\w])", t) and \
                    re.search(r"(?<![\w])" + re.escape(low) + r"\s*\(\s*[a-z]", t):
                return True                       # "trk (truck)": a lowercase abbreviation
        return False

    def same_sentence(self, x: str, y: str) -> bool:
        for _d, t in self.docs_naming(x):
            if y not in t:
                continue
            for sent in re.split(r"(?<=[.!?;])\s+|\n+", t):
                if x in sent and y in sent:
                    return True
        return False

    def docs_naming_ci(self, word: str) -> List[Tuple[str, str]]:
        w = word.casefold()
        return [(d, t) for d, t in self.docs if w and w in t.casefold()]

    def docs_naming(self, name: str) -> List[Tuple[str, str]]:
        return [(d, t) for d, t in self.docs if name and name in t]

    def spelled_otherwise(self, acronym: str, letters: str, long_: str) -> bool:
        """Does a document that writes the acronym also hold a run of words (any case, hyphens
        split, connectors skipped) whose initials spell it and that is not the expansion — "PCG,
        i.e. pinecrest catering group", "RDL stands for rapid design language"?"""
        want = _low(long_)
        n = len(letters)
        for _d, t in self.docs_naming(acronym):
            words = [w for w in re.split(r"[^\w&]+", t) if w]
            words = [w for w in words if w.casefold() not in PN._CONNECT]
            for i in range(0, max(0, len(words) - n + 1)):
                run = words[i:i + n]
                if "".join(w[0] for w in run).upper() != letters:
                    continue
                if any(w.isupper() and len(w) > 1 for w in run):
                    continue                      # an all-capital word is not an expansion
                phrase = " ".join(run).casefold()
                if phrase == " ".join(w.casefold() for w in re.split(r"[^\w&]+", long_)
                                      if w and w.casefold() not in PN._CONNECT):
                    continue
                if phrase in want:
                    continue
                return True
        return False

    def statement(self, a: Node, b: Node, related: bool
                  ) -> Optional[Tuple[str, int, int, str, str]]:
        """(doc, start, end, current name, strength): the first IDENTITY statement in any document,
        else the first CHANGE one, else None."""
        return _best_statement(((d, t) for d, t in self.docs), a, b, related)

    def first_span(self, name: str) -> Optional[Tuple[str, int, int]]:
        for d, t in self.docs:
            hit = PN.first_span(t, name)
            if hit:
                return d, hit[0], hit[1]
        return None


def _best_statement(docs, a: Node, b: Node, related: bool):
    first = None
    for d, t in docs:
        hit = stated(t, a.name, b.name, related)
        if hit:
            row = (d, hit[0], hit[1], hit[2], hit[3])
            if hit[3] == IDENTITY:
                return row
            if first is None or (first[4] == ROLE and hit[3] == CHANGE):
                first = row
    return first


def _v(verdict: str, code: str, reason: str, a: Node, b: Node,
       winner: Optional[Node] = None, span=None) -> Dict[str, Any]:
    out = {"verdict": verdict, "code": code, "reason": reason, "a": a.name, "b": b.name,
           "entity_type": a.entity_type}
    if verdict == MERGE:
        w = winner or _default_winner(a, b)
        loser = b if w is a else a
        out.update(winner=w.name, loser=loser.name, winner_id=w.entity_id,
                   loser_id=loser.entity_id, span=span)
    return out


def _default_winner(a: Node, b: Node) -> Node:
    """Better-connected, then the longer name (the record a person recognises), then lexical."""
    return sorted([a, b], key=lambda n: (-int(n.degree or 0), -len(n.name), n.name))[0]


def _clean_winner(a: Node, b: Node) -> Node:
    """For spellings of one name: the one without a legal form, then better-connected, then the
    spelling `identity.canonical_choice` prefers."""
    la = bool(identity.split_legal(a.name)[1]) if a.entity_type in identity.ORG_TYPES else False
    lb = bool(identity.split_legal(b.name)[1]) if b.entity_type in identity.ORG_TYPES else False
    if la != lb:
        return b if la else a
    if (a.degree or 0) != (b.degree or 0):
        return a if (a.degree or 0) > (b.degree or 0) else b
    pick = identity.canonical_choice([(a.name, 1), (b.name, 1)])
    return a if pick == a.name else b


# ── people ──────────────────────────────────────────────────────────────────────────────────

# A courtesy title says nothing about who someone is; a professional or honorific one may be
# what tells two namesakes apart ("Dr. Anna Voss" the cardiologist, "Anna Voss" the CFO).
_COURTESY = frozenset("mr mrs ms miss mx".split())
_TITLES = _COURTESY | frozenset("dr prof professor sir dame lord lady rev hon".split())
_GENERATION = frozenset("jr sr junior senior ii iii iv".split())
_POSTNOM = frozenset("phd md mba cpa cfa esq dds frcs qc kc obe mbe cbe".split())


def person_name(name: str) -> Tuple[List[str], str, Tuple[str, ...]]:
    """(given names / initials, surname, generation marks) — titles and post-nominals dropped,
    "Last, First" turned round."""
    n = unicodedata.normalize("NFKC", str(name or "")).strip()
    n = re.sub(r"(?<=\w)['’](?=\w)", "", n)          # O'Neel = ONeel
    if n.count(",") == 1:
        last, first = (x.strip() for x in n.split(","))
        fw = [w.casefold().strip(".") for w in first.split()]
        if first and last and " " not in last and not (set(fw) & (_GENERATION | _POSTNOM)):
            n = f"{first} {last}"
    ws = [re.sub(r"[^\w\-]", "", w).strip("-").casefold() for w in n.split()]
    ws = [w for w in ws if w]
    gen = tuple(w for w in ws if w in _GENERATION)
    ws = [w for w in ws if w not in _TITLES and w not in _GENERATION and w not in _POSTNOM]
    if not ws:
        return [], "", gen
    return ws[:-1], ws[-1], gen


_GENDERED = {"mr": "m", "mrs": "f", "ms": "f", "miss": "f"}


def _courtesy(name: str) -> Set[str]:
    return {_GENDERED[w.casefold()] for w in _WORD.findall(str(name or ""))
            if w.casefold() in _GENDERED}


def _titles(name: str) -> Set[str]:
    return {w.casefold() for w in _WORD.findall(str(name or ""))
            if w.casefold() in (_TITLES - _COURTESY) | _POSTNOM}


def _person_parts(name: str) -> Tuple[List[str], str]:
    g, s, _gen = person_name(name)
    return g, s


def _given_compatible(ga: List[str], gb: List[str]) -> Tuple[bool, bool]:
    """(compatible, exact) for two lists of given names / initials."""
    if not ga or not gb:
        return True, False
    a, b = ga[0], gb[0]
    if a == b:
        return True, True
    if len(a) == 1 or len(b) == 1:
        return a[0] == b[0], False
    if frozenset((a, b)) in _NICK:
        return True, False
    if min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True, False                    # "Bart" / "Bartholomew", "Ros" / "Rosalind"
    return False, False


def _person(a: Node, b: Node, ids: Optional[str], ctx: Context) -> Dict[str, Any]:
    ga, sa, gen_a = person_name(a.name)
    gb, sb, gen_b = person_name(b.name)
    if gen_a != gen_b:
        return _v(DISTINCT, "people", "two people: a generation mark (Jr., Sr., III) differs",
                  a, b)
    ca, cb = _courtesy(a.name), _courtesy(b.name)
    if ca and cb and ca != cb:
        return _v(DISTINCT, "people", "two people: Mr and Mrs / Ms", a, b)
    if sa and sb and sorted(ga + [sa]) == sorted(gb + [sb]) and ga + [sa] != gb + [sb]:
        return _v(ASK, "person_unclear", "the same words in another order — one person or "
                                         "two?", a, b)
    if sa != sb:
        nee = ctx.nee(ga, sa, sb) if ga and ga[:1] == gb[:1] else None
        if nee:
            w = _default_winner(a, b)
            return _v(MERGE, "stated", "a document gives her or his former surname (née)", a, b,
                      w, span=nee)
        if ids == "email" and (set(ga) & set(gb)):
            return _v(MERGE, "identifier", "the same e-mail address", a, b,
                      _default_winner(a, b), span=ctx.first_span(_default_winner(a, b).name))
        if sa and sb and ("-" in sa or "-" in sb) and (sa.split("-")[0] == sb.split("-")[0]
                                                        or sa.split("-")[-1] == sb.split("-")[-1]):
            return _v(ASK, "person_unclear", "a double-barrelled surname — one person or two?",
                      a, b)
        return _v(DISTINCT, "people", "two people: different surnames", a, b)
    nick = ctx.nickname(ga, gb, sa)
    if nick:
        w = _default_winner(a, b)
        return _v(MERGE, "stated", "a document writes the nickname with the name", a, b, w,
                  span=nick)
    ok, _exact = _given_compatible(ga, gb)
    if not ok:
        if ids == "email":
            return _v(ASK, "person_unclear", "two first names on one e-mail address (a shared "
                                             "inbox, or a nickname?)", a, b)
        return _v(DISTINCT, "people", "two people: different first names", a, b)
    if ids == "email":
        w = _default_winner(a, b)
        return _v(MERGE, "identifier", "the same e-mail address", a, b, w,
                  span=ctx.first_span(w.name))
    fa = _low(str(a.props.get("affiliation") or ""))
    fb = _low(str(b.props.get("affiliation") or ""))
    if fa and fb:
        ka, kb = identity.fold_key("organization", fa), identity.fold_key("organization", fb)
        if not (ka and kb and identity.compatible(ka, kb)) and fa != fb:
            return _v(DISTINCT, "people", "two people: they work for different organizations",
                      a, b)
    ea = {e.split("@")[1] for e in (_email(v) for v in _vals(a.props, EMAIL_KEYS)) if e}
    eb = {e.split("@")[1] for e in (_email(v) for v in _vals(b.props, EMAIL_KEYS)) if e}
    if ea and eb and not (ea & eb):
        return _v(DISTINCT, "people", "two people: e-mail addresses at different organizations",
                  a, b)
    if ga == gb and sa and _titles(a.name) == _titles(b.name):
        w = _clean_winner(a, b)
        return _v(MERGE, "spelling", "the same name, written in another order or case", a,
                  b, w, span=ctx.first_span((b if w is a else a).name) or ctx.first_span(w.name))
    if ga == gb and sa:
        return _v(ASK, "person_unclear", "the same name, one with a title — one person or two?",
                  a, b)
    return _v(ASK, "person_unclear", "one person or two? nothing in the documents says", a, b)


# ── organizations and everything else ───────────────────────────────────────────────────────

def _cont(short: List[str], long_: List[str]) -> Optional[List[str]]:
    return long_[len(short):] if len(long_) > len(short) and long_[:len(short)] == short else None


def _names_related(et: str, a: str, b: str, pk) -> bool:
    """Two names that could be one thing's: an acronym / short form of the other, or the same
    leading word."""
    if pk is not None and pk[0] in ("acronym", "short_form"):
        return True
    wa = [w.casefold() for w in PN._core_words(et, a)]
    wb = [w.casefold() for w in PN._core_words(et, b)]
    return bool(wa and wb and wa[0] == wb[0])


def _siblings(et: str, a: str, b: str) -> bool:
    """One brand, two different businesses: a shared leading word, then continuations that share
    nothing and are not a prefix of each other ("Acme Foods" / "Acme Technologies")."""
    wa = _norm_words(PN._core_words(et, re.sub(r"(\d)\.0+\b", r"\1", a)))
    wb = _norm_words(PN._core_words(et, re.sub(r"(\d)\.0+\b", r"\1", b)))
    if len(wa) < 2 or len(wb) < 2 or wa[0] != wb[0]:
        return False
    i = 0
    while i < min(len(wa), len(wb)) and wa[i] == wb[i]:
        i += 1
    ra, rb = wa[i:], wb[i:]
    if not ra or not rb or set(ra) & set(rb):
        return False
    if ra[0].startswith(rb[0]) or rb[0].startswith(ra[0]):
        return False                          # "Health" / "Healthcare": a spelling, not a sibling
    pre = len(os.path.commonprefix([ra[0], rb[0]]))
    if pre >= 4 and pre >= 0.6 * min(len(ra[0]), len(rb[0])):
        return False                          # "Optics" / "Optical": one stem
    if all(w in PN.DESCRIPTORS for w in ra + rb):
        return False
    return True


# Legal forms a bare brand name is commonly written without, in the same jurisdiction. A foreign
# or fund form next to a bare name (GmbH, AG, SA, BV, LLC, LP, SICAV …) is often another entity of
# the group — a subsidiary abroad, a fund vehicle — so it is asked (review cg80 I2).
_BARE_OK_FAMILIES = frozenset({"ltd", "inc", "corp", "co", "plc", "pte", "pty", _PRIVATE})

# Asked pairs that are worth a question in Needs you (filed as a proposal by the pass).
FILE_CODES = frozenset({"stated_change", "undone_new_evidence"})


def _ask_filed(code: str, reason: str, a: Node, b: Node, cur: Optional[Node], span) -> Dict:
    v = _v(ASK, code, reason, a, b)
    if span is not None:
        w = cur or _default_winner(a, b)
        loser = b if w is a else a
        v.update(file=True, span=span, winner=w.name, loser=loser.name, winner_id=w.entity_id,
                 loser_id=loser.entity_id)
    return v


def classify(a: Node, b: Node, ctx: Context) -> Dict[str, Any]:
    """The verdict for one pair (see the module doc)."""
    if a.entity_type != b.entity_type:
        return _v(ASK, "cross_type", "two types: never merged", a, b)
    # a pair a person kept apart — directly or across a third spelling merged since (review cg80
    # I4) — is never merged automatically; checked BEFORE every merge, even one of case (M1)
    kept = ctx.kept_apart(a, b)
    if kept == "never":
        return _v(ASK, "undone", "a person rejected this merge (or one joining the same two "
                                 "records)", a, b)
    if kept == "reask":
        v = _classify(a, b, ctx)
        sp = v.get("span") if v["verdict"] == MERGE else None
        if sp and sp[0] not in ctx.reask_docs(a, b):
            w = a if v.get("winner_id") == a.entity_id else b
            return _ask_filed("undone_new_evidence", "a person undid this merge; another document "
                                                     "now suggests they are one — same thing?",
                              a, b, w, sp)
        return _v(ASK, "undone", "a person took this merge back", a, b)
    return _classify(a, b, ctx)


def _acronym_doubt(short: str, long_: str, ctx: Context, defined: bool = False
                   ) -> Optional[Tuple[str, str]]:
    """(code, reason) when an acronym could be something else in this memory, else None.
    `defined`: a document defines it as `long_` — only another candidate (a name or a definition
    spelling it otherwise) or a generic acronym still makes it unclear."""
    from .admission import acronym_letters
    letters = acronym_letters(short) or ""
    if len(letters) < 3:
        return "acronym_short", "a two-letter acronym"
    if letters in GENERIC_ACRONYMS or short.upper() in GENERIC_ACRONYMS:
        return "acronym_generic", "a common business acronym"
    if ctx.expansions(letters) - {_low(long_)}:
        return "acronym_ambiguous", "another name in the memory spells the same acronym"
    if ctx.acronym_definitions().get(letters, set()) - {_low(long_), _low(" ".join(
            strip_legal(long_)[0]))}:
        return "acronym_ambiguous", "a document expands the acronym as something else"
    if defined:
        return None
    if ctx.spelled_otherwise(short, letters, long_):
        return "acronym_ambiguous", "words beside the acronym spell it as something else"
    if ctx.defined_as_phrase(short, long_):
        return ("acronym_ambiguous", "a document says what the acronym stands for, and it is "
                                     "something else")
    if ctx.used_as_noun(short):
        return "acronym_generic", f"the documents write it as a common noun ('the {short}')"
    return None


def _classify(a: Node, b: Node, ctx: Context) -> Dict[str, Any]:
    et = a.entity_type
    ids0 = identifiers(a, b)
    same_core = et != "person" and _core(et, a.name)[0] == _core(et, b.name)[0]
    if ids0 == "conflict":
        # hard evidence of two things beats even an identical name (a trading company and a
        # dormant shell of the same name) — but one name with two numbers may be a typo: asked
        if same_core or _low(a.name) == _low(b.name):
            return _v(ASK, "identifiers", "one name, two different registry identifiers", a, b)
        return _v(DISTINCT, "identifiers", "two different registry identifiers", a, b)
    if _low(a.name) == _low(b.name) and et != "person":
        if ids0 == "websites_differ":
            return _v(ASK, "unclear", "the same name with two different websites", a, b)
        return _v(MERGE, "spelling", "the same name", a, b, _clean_winner(a, b),
                  span=ctx.first_span(a.name))
    pk = PN.pair_kind(a.name, b.name, et)
    if ctx.related(a, b):
        return _v(DISTINCT, "related", "the graph holds an edge between the two", a, b)
    st = ctx.statement(a, b, related=pk is not None and pk[0] in ("acronym", "short_form",
                                                                   "descriptor"))
    rel = et != "person" and ctx.group_relation(a.name, b.name)
    if st and st[4] == IDENTITY:
        doc, s0, s1, cur = st[:4]
        w = a if cur == a.name else b
        if rel:
            return _v(ASK, "group_relation", "a document names them as one, and another as "
                                             "parent and subsidiary — which is it?", a, b)
        if pk is not None and pk[0] == "acronym":
            doubt = _acronym_doubt(pk[1], pk[2], ctx, defined=True)
            if doubt and doubt[0] != "acronym_short":
                return _v(ASK, doubt[0], doubt[1], a, b)
        return _v(MERGE, "stated", "a document says they are one", a, b, w, span=(doc, s0, s1))
    v = _classify_rest(a, b, ctx, ids0, pk, rel)
    if st and st[4] == CHANGE and v["verdict"] != MERGE:
        # "X (formerly Y)", "Y (now X)", "Y was renamed X": a rename, or a new provider / auditor
        # in its place? Never merged on the wording (review cg80 C1) — a person is asked
        doc, s0, s1, cur = st[:4]
        return _ask_filed("stated_change", "a document says one became the other (formerly / now "
                                           "/ renamed) — the same company renamed, or a new one "
                                           "in its place?", a, b, a if cur == a.name else b,
                          (doc, s0, s1))
    return v


def _classify_rest(a: Node, b: Node, ctx: Context, ids, pk, rel: bool) -> Dict[str, Any]:
    et = a.entity_type
    if et != "person" and numbers_differ(a.name, b.name):
        return _v(DISTINCT, "numbers", "the names differ in a number (another fund, version or "
                                       "phase)", a, b)
    if et == "person":
        return _person(a, b, ids, ctx)
    if rel:
        return _v(DISTINCT, "group_relation", "a document states a parent / subsidiary / "
                                              "affiliate relation between them", a, b)
    ca, cb = _core(et, a.name), _core(et, b.name)
    if ca[0] and ca[0] == cb[0] and sum(c.isalpha() for c in ca[0]) >= 3:
        fa, fb = legal_family(ca[1]), legal_family(cb[1])
        if not families_compatible(fa, fb):
            return _v(DISTINCT, "legal_family", "two different legal forms (sister companies in "
                                                "two jurisdictions?)", a, b)
        if ids == "websites_differ":
            return _v(ASK, "unclear", "the same name with two different websites", a, b)
        cw = PN._core_words(et, a.name)
        if bool(fa) != bool(fb) and cw and cw[-1].casefold() in ("group", "holdings", "holding"):
            # "Trevalle Group" (the group) vs "Trevalle Group Ltd" (its parent company)
            return _v(ASK, "unclear", "a group name with and without a legal form — the group or "
                                      "its parent company?", a, b)
        if bool(fa) != bool(fb) and (fa or fb) not in _BARE_OK_FAMILIES:
            # "Brindle" / "Brindle GmbH", "Harrowgate Capital" / "Harrowgate Capital LP"
            return _v(ASK, "legal_form_foreign", "a brand and a company with a foreign or fund "
                                                 "legal form — the same company, or a subsidiary "
                                                 "/ fund vehicle?", a, b)
        code = "legal_form" if (fa or fb) else "spelling"
        w = _clean_winner(a, b)
        return _v(MERGE, code, "the same name" + (" with its legal form" if code == "legal_form"
                                                   else ", spelled differently"), a, b, w,
                  span=ctx.first_span((b if w is a else a).name) or ctx.first_span(w.name))
    if ids == "registry":
        if pk is not None and pk[0] == "descriptor" or _siblings(et, a.name, b.name) or \
                not _names_related(et, a.name, b.name, pk):
            return _v(ASK, "unclear", "one registry identifier on two unrelated names (a copied "
                                      "number?)", a, b)
        w = _default_winner(a, b)
        return _v(MERGE, "identifier", "the same registry identifier", a, b, w,
                  span=ctx.first_span(w.name))
    if pk is not None:
        kind, short, long_ = pk
        ns = a if a.name == short else b
        nl = b if ns is a else a
        if kind == "descriptor":
            if ids in ("registry", "website", "email"):
                return _v(ASK, "unclear", "a parent-like name, but one identifier — the same "
                                          "entity or its parent?", a, b)
            return _v(DISTINCT, "parent", "a parent, region or other entity of the brand — a "
                                          "parent is not its subsidiary", a, b)
        if kind == "acronym":
            from .admission import acronym_letters
            letters = acronym_letters(short) or ""
            doubt = _acronym_doubt(short, long_, ctx)
            if doubt:
                return _v(ASK, doubt[0], doubt[1], a, b)
            # initials alone never merge (review cg80 I1: "KKR" / "Kestrel Kite Resources"): THIS
            # memory's documents must spell the acronym out as this name
            if _low(long_) not in ctx.acronym_definitions().get(letters, set()):
                return _v(ASK, "acronym_undefined", "an acronym of the name, but no document "
                                                    "spells it out", a, b)
            return _v(MERGE, "acronym", "a document spells the acronym out as the name, and no "
                                        "other name in the memory spells it", a, b, nl,
                      span=ctx.first_span(long_ + " (" + short + ")") or ctx.first_span(short)
                      or ctx.first_span(long_))
        # a short form of a longer name
        if PN.self_defined(short, long_, et) is not None:
            return _v(MERGE, "stated", "the name written with its own acronym", a, b, ns,
                      span=ctx.first_span(long_) or ctx.first_span(short))
        if et in identity.ORG_TYPES and identity.split_legal(long_)[1]:
            return _v(DISTINCT, "registered", "a registered company of the brand (usually a "
                                              "subsidiary)", a, b)
        if et not in identity.ORG_TYPES and et not in ("place",):
            return _v(DISTINCT, "edition", "a longer name of a product or project (often another "
                                           "edition or module)", a, b)
        if ids in ("website", "email"):
            # a shared website is supporting evidence only: groups host their divisions and
            # products on one domain (review cg80 I3: "Orrin" / "Orrin Payments")
            return _v(ASK, "short_form", "a short form of the name on the same website — the "
                                         "company, or a division or product of it?", a, b)
        if ctx.prefix_family(et, short) >= BRAND_FAMILY_MIN:
            # "Acme" next to "Acme Client Portal", "Acme Support Desk", "Acme Payroll", ...: a
            # brand with several products or units — each longer name is its own thing
            return _v(DISTINCT, "brand_family", "a brand and one of its several products or "
                                                "units", a, b)
        return _v(ASK, "short_form", "a short form of the name, never defined", a, b)
    if _siblings(et, a.name, b.name):
        if ids in ("website", "email"):
            return _v(ASK, "unclear", "one brand, two names, one website — a trading name?", a, b)
        if et in identity.ORG_TYPES:
            return _v(DISTINCT, "siblings", "one brand, two different businesses", a, b)
        return _v(DISTINCT, "edition", "two editions or modules of one name", a, b)
    return _v(ASK, "unclear", "similar names; nothing says they are one", a, b)


# ── candidate pairs over a memory ───────────────────────────────────────────────────────────

def candidate_pairs(ctx: Context, types: Optional[Set[str]] = None
                    ) -> List[Tuple[Node, Node]]:
    """Pairs worth a verdict that no proposal named: one fold core (spellings, legal forms), one
    identifier, an acronym and the one name that spells it, and two names a document states as
    one. Deterministic order."""
    by_type: Dict[str, List[Node]] = {}
    for n in ctx.nodes:
        if types is None or n.entity_type in types:
            by_type.setdefault(n.entity_type, []).append(n)
    seen: Set[Tuple[str, str]] = set()
    out: List[Tuple[Node, Node]] = []

    def add(x: Node, y: Node):
        if x.entity_id == y.entity_id:
            return
        k = (min(x.entity_id, y.entity_id), max(x.entity_id, y.entity_id))
        if k in seen:
            return
        seen.add(k)
        out.append((x, y) if x.entity_id < y.entity_id else (y, x))

    from .admission import acronym_letters
    stated_all = [xy for _d, t in ctx.docs for xy in _stated_names(t)]   # once per document
    for et in sorted(by_type):
        rows = sorted(by_type[et], key=lambda n: n.entity_id)
        cores: Dict[str, List[Node]] = {}
        ids: Dict[str, List[Node]] = {}
        inits: Dict[str, List[Node]] = {}
        by_low: Dict[str, Node] = {}
        for n in rows:
            by_low.setdefault(_low(n.name), n)
            c = _core(et, n.name)[0]
            if c and sum(ch.isalpha() for ch in c) >= 3:
                cores.setdefault(c, []).append(n)
            for k, v in _registry(n.props).items():
                ids.setdefault(f"{k}:{v}", []).append(n)
            for e in (_email(v) for v in _vals(n.props, EMAIL_KEYS)):
                if e:
                    ids.setdefault(f"email:{e}", []).append(n)
            if et != "person":
                ini = PN.initials(et, n.name)
                if ini and len(ini) >= 3:
                    inits.setdefault(ini, []).append(n)
        for group in list(cores.values()) + list(ids.values()):
            if 2 <= len(group) <= 12:
                for i in range(len(group)):
                    for j in range(i + 1, len(group)):
                        add(group[i], group[j])
        for n in rows:
            letters = acronym_letters(n.name)
            if letters and len(letters) >= 3:
                exp = inits.get(letters) or []
                if len(exp) == 1:
                    add(n, exp[0])
        # a document statement naming two nodes of this type
        for x, y in stated_all:
                nx, ny = by_low.get(_low(x)), by_low.get(_low(y))
                if nx is not None and ny is not None:
                    add(nx, ny)
    return out


_NAME = r"[A-Z][\w&'’.\-]*(?:\s(?:" + _CONN + r"\s)?[A-Z0-9][\w&'’.\-]*){0,6}"
_STATE = [
    re.compile(r"(" + _NAME + r")\s*(?:,|\()?\s*" + _KEY_AFTER + r"\s+[" + _Q + r"]?(" + _NAME
               + r")"),
    re.compile(r"(" + _NAME + r")\s*(?:\(|,)\s*now\s+(" + _NAME + r")"),
    re.compile(r"(" + _NAME + r")\s+(?:(?:was|has\s+been|had\s+been)\s+)?(?:renamed(?:\s+itself)?|"
               r"rebranded)(?:\s+(?:as|to))?\s+(" + _NAME + r")"),
    re.compile(r"(" + _NAME + r")\s+changed\s+its\s+name\s+to\s+(" + _NAME + r")"),
    re.compile(r"(" + _NAME + r")\s+(?:was\s+)?(?:converted\s+(?:in)?to|re-?registered\s+as)\s+("
               + _NAME + r")"),
    re.compile(r"(?:rebranded|renamed)\s+(" + _NAME + r")\s+(?:as|to)\s+(" + _NAME + r")"),
    re.compile(r"(" + _NAME + r")\s*\(\s*(?:the\s+|hereinafter\s+(?:the\s+)?)?[" + _Q + r"](" + _NAME
               + r")[" + _Q + r"]"),
]
_STATE_HINT = re.compile(r"formerly|previously|f/k/a|\bfka\b|a\.k\.a|\baka\b|also known as|d/b/a|"
                         r"\bdba\b|doing business as|trading as|trades as|operating as|"
                         r"re-?registered|converted|\bt/a\b|\bnow\b|renamed|rebranded|"
                         r"changed its name|[(][" + _Q + r"]|[(]\s*(?:the|hereinafter)",
                         re.IGNORECASE)


def _trim(name: str) -> List[str]:
    """A captured name and its shorter tails/heads (a capture may swallow a leading word)."""
    ws = name.strip(" .,;").split()
    out = []
    for i in range(len(ws)):
        for j in range(len(ws), i, -1):
            out.append(" ".join(ws[i:j]))
    return out[:24]


def _stated_names(text: str) -> List[Tuple[str, str]]:
    if not _STATE_HINT.search(text):
        return []
    text = _flat(text)
    out = []
    for rx in _STATE:
        for m in rx.finditer(text):
            xs, ys = _trim(m.group(1)), _trim(m.group(2))
            for x in xs:
                for y in ys:
                    if _low(x) != _low(y):
                        out.append((x, y))
    return out


# ── the pass over a memory ──────────────────────────────────────────────────────────────────

R_MERGED = "merged"                 # a pending "same thing?" the pass answered by merging
R_DIFFERENT = "different_things"    # ... or by keeping the two apart
R_GONE = "no_longer_two"            # ... or it no longer asks anything: an end is gone
R_ALREADY = "already_one"           # ... or the two are one node already
SET_ASIDE_REASONS = {
    R_MERGED: "answered: the documents show these are one thing, so they were merged "
              "automatically. To separate them, undo that one merge in Activity — bringing this "
              "question back does not unmerge them",
    R_DIFFERENT: "answered: the evidence says these are two different things (a parent and its "
                 "subsidiary, two funds, two people …), so they were kept apart",
    R_GONE: "answered: one of the two names is no longer in the memory, so there is nothing "
            "left to merge",
    R_ALREADY: "answered: the two names are one node already",
}


def enabled() -> bool:
    import os
    return (os.getenv("CG_SELF_RESOLVE") or "on").strip().lower() not in (
        "0", "off", "false", "no")


class _DocIndex:
    """Which documents name a string — computed once per name (the pass asks many times)."""

    def __init__(self, docs: Sequence[Tuple[str, str]]):
        self.docs = list(docs)
        self._hits: Dict[str, List[int]] = {}

    def having(self, name: str) -> List[int]:
        got = self._hits.get(name)
        if got is None:
            got = [i for i, (_d, t) in enumerate(self.docs) if name and name in t]
            self._hits[name] = got
        return got


class MemoryContext(Context):
    """A `Context` over a whole memory: statements and spans read only the documents that name
    both names (an index per name), so a pass over a thousand documents stays cheap."""

    def __init__(self, nodes, docs, edges=(), undone=(), merged=()):
        super().__init__(nodes, docs, edges, undone, merged)
        self.index = _DocIndex(self.docs)

    def statement(self, a: Node, b: Node, related: bool):
        ia, ib = self.index.having(a.name), self.index.having(b.name)
        both = sorted(set(ia) & set(ib))
        return _best_statement((self.docs[i] for i in both), a, b, related)

    def docs_naming(self, name: str):
        return [self.docs[i] for i in self.index.having(name)]

    def first_span(self, name: str):
        for i in self.index.having(name):
            d, t = self.docs[i]
            hit = PN.first_span(t, name)
            if hit:
                return d, hit[0], hit[1]
        return None


def load_nodes(store, types: Optional[Set[str]] = None, include_demoted: bool = False
               ) -> Tuple[List[Node], List[Tuple[str, str]]]:
    """(live nodes of `types`, live edges as (from_id, to_id)) from the projection."""
    import json as _json
    deg: Dict[str, int] = {}
    edges: List[Tuple[str, str]] = []
    for r in store.query("SELECT from_entity_id, to_entity_id, demoted FROM relationship"):
        if r["demoted"]:
            continue
        a, b = r["from_entity_id"], r["to_entity_id"]
        edges.append((a, b))
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    nodes = []
    for r in store.query("SELECT entity_id, entity_type, natural_key, properties, demoted "
                         "FROM entity"):
        if r["demoted"] and not include_demoted:
            continue
        if types is not None and r["entity_type"] not in types:
            continue
        p = r["properties"]
        p = _json.loads(p) if isinstance(p, str) else (p or {})
        name = str(p.get("name") or r["natural_key"] or "")
        if name.startswith("name="):
            name = name[5:]
        if not name.strip():
            continue
        nodes.append(Node(r["entity_id"], r["entity_type"], name, p, deg.get(r["entity_id"], 0)))
    return nodes, edges


def key_name(k) -> Optional[str]:
    """The name in an entity key: a plain string, `name=…`, or a composite key's `name`."""
    if isinstance(k, dict):
        k = k.get("name")
    if not isinstance(k, str) or not k.strip():
        return None
    return k[5:] if k.startswith("name=") else k


def merged_pairs(store) -> List[Tuple[str, str]]:
    """(winner, loser) names of every merge event still in the log (purged ones are gone)."""
    import json as _json
    out = []
    try:
        rows = store.query("SELECT payload FROM event_log WHERE kind = 'merge'")
    except Exception:  # noqa: BLE001
        return out
    for r in rows:
        p = r["payload"]
        p = _json.loads(p) if isinstance(p, str) else (p or {})
        w, l = key_name(p.get("winner_key")), key_name(p.get("loser_key"))
        if w and l:
            out.append((w, l))
    return out


def undone_with_evidence(store) -> List[Tuple[str, str, str, Set[str]]]:
    """(type, short, long, {doc ids that justified it}) for every automatic merge a person took
    back — a whole pass undone, or one merge of it (`activity_undone` with `pairs`)."""
    import json as _json
    out = []
    try:
        rows = store.query("SELECT kind, payload FROM event_log WHERE kind IN (?, ?)",
                           (PN.FOLDED, "activity_undone"))
    except Exception:  # noqa: BLE001
        return out
    groups: Dict[str, List[Dict[str, Any]]] = {}
    marks = []
    for r in rows:
        p = r["payload"]
        p = _json.loads(p) if isinstance(p, str) else (p or {})
        if r["kind"] == PN.FOLDED:
            groups[p.get("activity") or ""] = p.get("pairs") or []
        else:
            marks.append(p)
    for p in marks:
        prs = p.get("pairs") if p.get("pairs") else groups.get(p.get("group_id") or "", [])
        for pr in prs:
            docs = {e.get("doc_id") for e in (pr.get("evidence") or []) if isinstance(e, dict)}
            out.append((pr.get("entity_type"), pr.get("short") or "", pr.get("long") or "",
                        {d for d in docs if d}))
    return out


def plan(store, docs: Sequence[Dict[str, Any]], subject_id: Optional[str] = None,
         types: Optional[Set[str]] = None, pinned: Iterable[str] = (),
         set_aside: Iterable[str] = ()) -> Dict[str, Any]:
    """What the pass would do, mutating nothing:

      merge    [{entity_type, winner, loser, winner_id, loser_id, code, reason, span}] — one fold
               per name per pass (chains settle next pass), never the confirmed subject
      aside    {proposal_id: R_MERGED | R_DIFFERENT} — pending "same thing?" proposals answered
      propose  partial-name pairs (partial_names.plan) whose verdict is ASK: still filed for a
               person, exactly as before
      verdicts {code: count} over every pair considered"""
    out: Dict[str, Any] = {"merge": [], "aside": {}, "propose": [], "file": [], "verdicts": {},
                           "skipped": {}}
    if not enabled():
        return out
    # every live node, so an acronym another type also spells counts (review cg80 #10); pairs
    # are judged only between nodes of `types`
    nodes, edges = load_nodes(store, None)
    by_id = {n.entity_id: n for n in nodes}
    # a pending question may name a MENTION (an entity admission keeps out of the graph view):
    # it is still an entity a merge can fold, so the question is judged too
    all_by_id = {n.entity_id: n for n in load_nodes(store, None, include_demoted=True)[0]}
    texts = [(d["doc_id"], d.get("text") or "") for d in docs]
    undone = list(undone_with_evidence(store))
    # a pair a PERSON rejected is never merged automatically (review cg80 #1), composite keys too
    try:
        for r in store.proposals(status="rejected", limit=10 ** 7):
            ch = r.get("change") or {}
            if ch.get("kind") == "merge":
                lk, wk = key_name(ch.get("loser_key")), key_name(ch.get("winner_key"))
                if lk and wk:
                    undone.append((ch.get("entity_type"), lk, wk))
    except Exception:  # noqa: BLE001
        pass
    ctx = MemoryContext(nodes, texts, edges, undone, merged_pairs(store))
    pinned, already = set(pinned), set(set_aside)

    def count(v):
        key = f"{v['verdict']}:{v['code']}"
        out["verdicts"][key] = out["verdicts"].get(key, 0) + 1

    verdicts: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def judge(x: Node, y: Node) -> Dict[str, Any]:
        k = (min(x.entity_id, y.entity_id), max(x.entity_id, y.entity_id))
        if k not in verdicts:
            v = classify(x, y, ctx)
            if v["verdict"] == MERGE and subject_id and subject_id in k:
                v = _v(ASK, "subject", "names the memory's subject: the subject confirmation's "
                                       "call", x, y)
            verdicts[k] = v
            count(v)
        return verdicts[k]

    # 1. pending "same thing?" proposals (any origin: the partial-name pass, Find duplicates, an
    #    agent) — the person's queue is what this pass exists to empty
    by_name: Dict[Tuple[str, str], Node] = {}
    for n in nodes:
        by_name.setdefault((n.entity_type, _low(n.name)), n)
    try:
        rows = store.proposals(status="pending", limit=10 ** 7)
        # cg83: a pair kept apart quietly as "possibly the same" is judged again with each pass —
        # new evidence can settle it (merge) or rule it out (distinct)
        from .autonomy.logfold import cached as _cached
        quiet = {pid for pid, m in _cached(store).set_aside.items()
                 if m.get("reason") == "possible_same"}
        if quiet:
            rows = list(rows) + [r for r in store.proposals(status="set_aside", limit=10 ** 7)
                                 if r.get("proposal_id") in quiet]
    except Exception:  # noqa: BLE001
        rows = []
    for r in rows:
        ch = r.get("change") or {}
        pid = r.get("proposal_id")
        if ch.get("kind") != "merge" or not pid or pid in pinned or pid in already:
            continue
        et = ch.get("entity_type")
        wk, lk = ch.get("winner_key"), ch.get("loser_key")
        if not isinstance(wk, str) or not isinstance(lk, str):
            continue
        try:
            wid, lid = store.find_endpoint_id(et, wk), store.find_endpoint_id(et, lk)
        except Exception:  # noqa: BLE001
            continue
        if wid is not None and lid is not None and wid == lid:
            out["aside"][pid] = R_ALREADY          # already one node (merged since it was asked)
            continue
        if wid is None or lid is None:
            out["aside"][pid] = R_GONE             # an end is gone (merged away or retracted)
            continue
        nw, nl = all_by_id.get(wid), all_by_id.get(lid)
        if nw is None or nl is None or (types is not None and nw.entity_type not in types):
            continue                               # no such entity, or a type not folded here
        v = judge(nw, nl)
        if v["verdict"] == DISTINCT:
            out["aside"][pid] = R_DIFFERENT
        elif v["verdict"] == MERGE:
            v.setdefault("proposals", []).append(pid)

    # 2. pairs no proposal named: spellings, legal forms, identifiers, acronyms, statements
    for x, y in candidate_pairs(ctx, types):
        judge(x, y)

    # 3. the partial-name pass's pairs (definitions merge; the likely ones are proposed when the
    #    evidence cannot decide)
    try:
        pl = PN.plan(store, docs, subject_id,
                     types=(set(types) & PN.TYPES) if types else PN.TYPES)
    except Exception:  # noqa: BLE001
        pl = {"merge": [], "propose": [], "skipped": {}}
    for k, n in (pl.get("skipped") or {}).items():
        out["skipped"][k] = out["skipped"].get(k, 0) + n
    for item in list(pl.get("merge") or []) + list(pl.get("propose") or []):
        et = item["entity_type"]
        ns, nl = by_name.get((et, _low(item["short"]))), by_name.get((et, _low(item["long"])))
        if ns is None or nl is None:
            continue
        v = judge(ns, nl)
        if v["verdict"] == ASK and item in (pl.get("propose") or []):
            out["propose"].append(item)

    # asked pairs worth a question (a stated rename, an undone pair with new evidence)
    out["file"] = [v for v in verdicts.values()
                   if v["verdict"] == ASK and v.get("file") and v["code"] in FILE_CODES]
    # one fold per name per pass, strongest evidence first
    rank = {"stated": 0, "identifier": 1, "legal_form": 2, "spelling": 3, "acronym": 4}
    done: Set[str] = set()
    for v in sorted((v for v in verdicts.values() if v["verdict"] == MERGE),
                    key=lambda v: (rank.get(v["code"], 9), v["entity_type"], v["winner"],
                                   v["loser"])):
        if v["winner_id"] in done or v["loser_id"] in done:
            for pid in v.get("proposals") or []:
                out["aside"].pop(pid, None)        # asked again next pass, after the chain settles
            continue
        done |= {v["winner_id"], v["loser_id"]}
        out["merge"].append(v)
        for pid in v.get("proposals") or []:
            out["aside"][pid] = R_MERGED
    return out
