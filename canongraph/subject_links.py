"""The memory's subject, CONFIRMED once by a person, and the links to it (CanonGraph 2.6).

WHY. Round 2.5 (canongraph/subject.py) infers the organization a folder is about and anchors the
relations its documents imply to it. Measured on a real 42-document folder
(docs/cg2/GRAPH_REVIEW_R2.md), the subject was inferred correctly but only 9 of 34 documents were
anchored, because:
  (a) documents name the subject only in their FILE NAME, or by a deal codename;
  (b) the subject is split across descriptor spellings ("<Name> Global", its legal name) that
      identity.py never folds, by design;
  (c) an acronym of the subject is used in titles.
Guessing harder would loosen rules that are right. So the app ASKS ONCE: "This memory is about
<subject> — also called: …", with the candidate forms this module proposes, and records the answer.

WHAT.

1. CONFIRMATION — a person's statement, as events (like an alias or a merge decision):
     * every ticked form that is its own organization node is MERGED into the subject, every other
       one is ALIASED to it (the existing `merge` / `alias` events, so every read path — the
       linker, resolution, replay — honours them with no new code);
     * then ONE `subject_confirmed` event naming the subject, its forms and the ids of the fold
       events it appended.
   Merges are not undoable on their own (a loser is removed); these are, because the confirmation
   owns them: undoing it PURGES exactly those fold events (the sanctioned exception to append-only
   that activity undo uses) and appends a contentless `subject_unconfirmed` marker, then the graph
   is rebuilt. Changing the subject or its forms is an undo followed by a new confirmation.
   While a confirmation stands, `subject.infer` is not run: the subject is fixed.

2. TITLE-GROUNDED ANCHORING (`title_anchor`): a document whose TITLE LINE names a confirmed form is
   anchored on that line (a real text span). A document that names it only in its FILE NAME is
   anchored on the file name, cited honestly as `{"chunk_id", "doc_id", "cites": "file_name"}` —
   no offsets, because the file name is not part of the text; the quote readers (server._quoted,
   autonomy/features.quote) render such a span as the document's file name, never as text.

3. CONNECTIONS for a node still isolated after every pass, not set aside by admission, and
   mentioned in documents anchored to the subject — in order:
     (i)  TITLE: a document whose title names the node AND is anchored to the subject by its
          title — a cited relation of the topology's declared key for the node's type
          (`TITLE_SEMANTICS`; none is filed when the schema declares none);
     (ii) HEADING: the node IS an item (`section_item`) under a heading that implies the relation
          ("Competitors", "Key customers", "Technology stack" — `heading_semantic`), in a subject
          document; cited by the item line, the heading and the subject anchor;
     (iii) otherwise a WEAK link (`subject_link` events): "appears in <subject>'s documents". It is
          NOT a relationship — it never enters the relationship table, so search, the graph arm,
          answer, context_pack and describe_entity cannot state it; it is never proposed, so the
          autonomy policy can never upgrade it; the graph view draws it dashed with its own legend.
          It is hidden the moment a real relation connects the node (read time) and the next pass
          records its removal; a person can remove one (sticky) or all.

   CAP. A weak link needs salience: a named thing (`WEAK_TYPES`) mentioned in at least
   `WEAK_MIN_PASSAGES` passages across at least `WEAK_MIN_DOCUMENTS` subject documents (a single
   mention, or one sheet's rows, is not a reason to hang a node on the hub) — or named in the
   title of a subject document together with the subject ("Project X — due diligence on
   <subject>"). At most `WEAK_MAX` are kept, title-named and most widely mentioned first.

PURE where it can be (forms, anchors, headings, candidates); the passes take the server module.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import identity, subject as _subj

ORG = "organization"
CONFIRMED = "subject_confirmed"
UNCONFIRMED = "subject_unconfirmed"
LINK = "subject_link"
WEAK_REL = "appears_with_subject"
POLICY_ACTOR = "policy:subject_links"
FILE_NAME = "file_name"

# A weak link needs at least this many distinct passages (chunks) of subject documents naming the
# node. One mention is noise on a hub; two independent passages say the node matters to the folder.
WEAK_MIN_PASSAGES = 2
# ...in at least this many DIFFERENT subject documents: many rows of one spreadsheet are one
# source (measured on the 42-document folder: ranked by passages alone, the ring filled with
# labels repeated down one pipeline sheet).
WEAK_MIN_DOCUMENTS = 2
# ...and at most this many weak links per subject, title-named and most widely mentioned first.
# On the real 42-document folder (docs/cg2/GRAPH_REVIEW_R3.md) the gates leave ~60 candidates
# against ~360 real edges on the hub; 40 keeps the dashed ring to about a tenth of the hub's
# edges, the nodes named in titles and across the most documents taking the places.
WEAK_MAX = 40
# Evidence carried per weak link: the first passage in each of this many documents.
WEAK_EVIDENCE = 3
# Only named things of these kinds hang on the hub. A date, a task, a topic or a heading the
# extractor typed as an event is not something a person looks for next to the company (measured:
# without this gate, dates, tasks, topics and metric labels took more than half of the ring).
WEAK_TYPES = frozenset({ORG, "person", "project", "technology", "product", "service"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── events ───────────────────────────────────────────────────────────────────────────────────

def _str(payload, f, kind):
    v = payload.get(f)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{kind} event requires payload.{f} (a non-empty string)")
    return v


def _validate_confirmed(store, entity_type, entity_key, payload) -> None:
    """A person's statement: this memory is about `subject`, also called `forms`. `fold_event_ids`
    are the merge/alias events appended for it (what an undo purges)."""
    if not isinstance(payload, dict):
        raise ValueError(f"{CONFIRMED} payload must be an object")
    _str(payload, "subject", CONFIRMED)
    _str(payload, "entity_type", CONFIRMED)
    _str(payload, "actor", CONFIRMED)
    forms = payload.get("forms")
    if not isinstance(forms, list) or not all(isinstance(f, str) and f.strip() for f in forms):
        raise ValueError(f"{CONFIRMED} payload.forms must be a list of non-empty strings")
    ids = payload.get("fold_event_ids") or []
    if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool)
                                            for i in ids):
        raise ValueError(f"{CONFIRMED} payload.fold_event_ids must be a list of event ids")


def _validate_unconfirmed(store, entity_type, entity_key, payload) -> None:
    """Contentless marker: the confirmation was taken back; its fold events were purged."""
    if not isinstance(payload, dict):
        raise ValueError(f"{UNCONFIRMED} payload must be an object")
    _str(payload, "actor", UNCONFIRMED)


def _validate_link(store, entity_type, entity_key, payload) -> None:
    """A weak "appears in the subject's documents" link added or removed for ONE node."""
    if not isinstance(payload, dict):
        raise ValueError(f"{LINK} payload must be an object")
    if payload.get("action") not in ("add", "remove"):
        raise ValueError(f"{LINK} payload.action must be 'add' or 'remove'")
    for f in ("entity_type", "entity_key", "subject", "actor"):
        _str(payload, f, LINK)
    if payload["action"] == "add":
        from .proposals import validate_evidence
        ev = payload.get("evidence")
        if not isinstance(ev, list) or not ev:
            raise ValueError(f"{LINK} add requires payload.evidence (a non-empty list of spans)")
        validate_evidence(ev, f"{LINK} payload.evidence")


def _apply_nothing(store, cursor, ev, ctx) -> None:
    return None


def register_kinds() -> None:
    from .backends.kinds import KindHandler, register
    register(KindHandler(CONFIRMED, _validate_confirmed, is_marker=False,
                         forces_full_replay=False, materializes=False))
    # purges the confirmation's merge/alias events at append time (like `activity_undone`), so a
    # full replay reflects it
    register(KindHandler(UNCONFIRMED, _validate_unconfirmed, is_marker=True,
                         forces_full_replay=True, materializes=True, apply=_apply_nothing))
    register(KindHandler(LINK, _validate_link, is_marker=False, forces_full_replay=False,
                         materializes=False))


def _events(store, kinds: Sequence[str]) -> List[Dict[str, Any]]:
    """Events of `kinds`, oldest first — read by kind, not by folding the whole log."""
    lit = ", ".join("'" + k + "'" for k in kinds if re.fullmatch(r"[a-z_]+", k))
    try:
        rows = store.query(f"SELECT event_id, kind, payload FROM event_log WHERE kind IN ({lit}) "
                           "ORDER BY event_id")
    except Exception:  # noqa: BLE001 - another backend: fold the log
        return [e for e in store.read_events() if e.get("kind") in kinds]
    out = []
    for r in rows:
        p = r["payload"]
        out.append({"event_id": r["event_id"], "kind": r["kind"],
                    "payload": json.loads(p) if isinstance(p, str) else (p or {})})
    return out


def confirmation(store) -> Optional[Dict[str, Any]]:
    """The standing confirmation `{subject, entity_type, forms, actor, at, fold_event_ids,
    event_id}`, or None (never confirmed, or taken back)."""
    cur = None
    for ev in _events(store, (CONFIRMED, UNCONFIRMED)):
        cur = {**ev["payload"], "event_id": ev["event_id"]} if ev["kind"] == CONFIRMED else None
    return cur


# ── forms ────────────────────────────────────────────────────────────────────────────────────

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
# Words that name ANOTHER legal entity next to a brand — a parent, a fund, an investment arm.
# A variant carrying one is offered but never pre-ticked (identity.py's reason for not folding).
_OTHER_ENTITY = frozenset({"holding", "holdings", "group", "capital", "partners", "partner",
                           "ventures", "venture", "fund", "funds", "foundation", "bank", "trust",
                           "investments", "investment", "equity", "parent", "subsidiary"})
# Generic trailing words of a company name: "<Brand> Analytics" and "<Brand> Global" share the
# brand, so a variant of either is offered for the other.
_DESCRIPTORS = frozenset({"analytics", "technologies", "technology", "tech", "systems", "solutions",
                          "software", "services", "global", "international", "worldwide", "labs",
                          "data", "digital", "networks", "consulting", "industries", "space",
                          "applications", "group", "holdings", "capital"})
_CODENAME = re.compile(r"\b(?:Project|Operation|Deal|Codename|Code\s+name)\s+[A-Z][\w-]{2,}\b")


def acronyms(name: str) -> Set[str]:
    """Initialisms of a name's core (legal form dropped): every leading run of at least two words,
    3+ letters — "Tern Ocean Analytics Ltd" -> {"TOA"}; "Acme Marine Systems" -> {"AMS"}."""
    core, _legal = identity.split_legal(name)
    words = [w for w in core if w[:1].isalpha()]
    out = set()
    for k in range(2, len(words) + 1):
        a = "".join(w[0] for w in words[:k]).upper()
        if len(a) >= 3:
            out.add(a)
    return out


# cg265: bounded at 16,384 compiled patterns (65,536 held about 165 MB for the life of the process; a memory
# of 12,000 names still fits whole).
PATTERN_CACHE = 16_384


@lru_cache(maxsize=PATTERN_CACHE)
def _form_pattern(f: str) -> Optional["re.Pattern[str]"]:
    """cg261 - the compiled pattern `form_spans` runs for one form, or None when the form can
    never match (no words, or a one-letter / two-lowercase-letter form). Compiled once per form,
    not once per document (the `re` module's own cache holds 512 patterns; a memory has 12,000
    names)."""
    words = _WORD.findall(f or "")
    if not words:
        return None
    letters = sum(len(w) for w in words)
    if letters < 2 or (letters < 3 and not all(w.isupper() for w in words)):
        return None
    pat = r"(?<![\w])" + r"[\s\-–—.&'’]*".join(re.escape(w) for w in words) + r"(?![\w])"
    # an acronym written in capitals matches only in capitals; anything else ignores case
    caps = letters < 5 and all(w.isupper() for w in words)
    return re.compile(pat, re.UNICODE if caps else re.UNICODE | re.IGNORECASE)


def form_spans(text: str, forms: Iterable[str]) -> List[Tuple[int, int]]:
    """Where `text` names one of `forms`: case-insensitive, flexible spacing/punctuation between
    words, whole words only. A form of fewer than five letters (an acronym) matches only as written
    in capitals — "TOA" names the company, "toa" in a sentence does not."""
    out: Set[Tuple[int, int]] = set()
    for f in forms or []:
        rx = _form_pattern(f)
        if rx is None:
            continue
        for m in rx.finditer(text or ""):
            out.add((m.start(), m.end()))
    # drop spans inside a longer one
    spans = sorted(out, key=lambda s: (s[0], -s[1]))
    keep: List[Tuple[int, int]] = []
    for s in spans:
        if keep and s[0] < keep[-1][1]:
            continue
        keep.append(s)
    return keep


@lru_cache(maxsize=1)
def _fold_tables() -> Optional[Tuple[Dict[int, str], "re.Pattern[str]"]]:
    """cg264 - the letter classes `re` itself equates under IGNORECASE, read from the running
    `re` (every cased character matched against every other), not from the private `re._casefix`
    table: a Python whose `re` differs gets its own classes, and one whose `re` cannot be read
    this way gets None (then `FormIndex` returns every form, the old exact path).

    Returns (translate table: char -> its class's smallest lower-cased word character, pattern of
    the non-word characters `re` equates with a word character). The second exists because
    U+0345 (combining ypogegrammeni) is not a word character, yet `re` matches it to iota: in a
    text holding one, words split differently once folded, so such a text is not indexed."""
    try:
        word = re.compile(r"\w")
        cased = [ch for ch in map(chr, range(0x110000)) if ch.lower() != ch or ch.upper() != ch]
        pool = "".join(cased)
        parent: Dict[str, str] = {}

        def find(x):
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for ch in cased:
            for d in re.findall(re.escape(ch), pool, re.IGNORECASE):
                a, b = find(ch), find(d)
                if a != b:
                    parent[max(a, b)] = min(a, b)
        classes: Dict[str, List[str]] = {}
        for ch in cased:
            classes.setdefault(find(ch), []).append(ch)
        table: Dict[int, str] = {}
        odd: List[str] = []
        for members in classes.values():
            words = sorted(c for c in members if word.match(c))
            # the smallest lower-cased word member: an ASCII letter folds to itself, so an ASCII
            # text needs only lower() (the fast path in `fold_text`)
            low = sorted(c.lower() for c in words if len(c.lower()) == 1 and word.match(c.lower()))
            rep = low[0] if low else (words[0] if words else min(members))
            for c in members:
                if len(c.lower()) != 1 and c != "\u0130":
                    return None                   # a lower() this module does not know
                if c != rep:
                    table[ord(c)] = rep
                if words and not word.match(c):
                    odd.append(c)
        # lower() must keep every character a word character or not (the words split the same)
        for c in cased:
            lc = c.lower()
            if len(lc) == 1 and bool(word.match(c)) != bool(word.match(lc)):
                odd.append(c)
        odd_rx = re.compile("[" + "".join(re.escape(c) for c in sorted(set(odd))) + "]") if odd \
            else re.compile(r"(?!x)x")
        return table, odd_rx
    except Exception:  # noqa: BLE001
        return None


def fold_text(text: str) -> str:
    """`text` with every letter replaced by its `re` IGNORECASE class's representative - the one
    fold the index compares in. One character in, one character out (a dotted capital I, which
    `str.lower` expands to "i" plus a combining dot, becomes "i", as `re` compares it)."""
    ft = (text or "").lower()
    if ft.isascii():
        return ft
    tabs = _fold_tables()
    if tabs is None:
        return ft
    return (text or "").replace("\u0130", "i").lower().translate(tabs[0])


_NOT_ALNUM = re.compile(r"[\W_]+")


class FormIndex:
    """cg261 - which of many forms a text MIGHT name, without running one regular expression per
    form over it. Two necessary conditions, both cheap: (1) a form's pattern starts with its first
    word, so some word of the text starts with that word's first (up to six) letters - one pass
    over the text's words against an index of those prefixes; (2) the letters of a match, with the
    spacing and punctuation between words taken out, spell the form's letters - one `in` test per
    surviving form against the text's letters. The result is a SUPERSET of the forms `form_spans`
    finds in the text: callers run `form_spans(text, [form])` on the few returned to get the exact
    answer. Cost per text is its length, not the number of forms."""

    def __init__(self, forms: Iterable[str]):
        self.forms: List[str] = []
        self._core: Dict[str, str] = {}
        self._keys: Dict[int, Dict[str, List[str]]] = {}
        for f in dict.fromkeys(forms):
            if _form_pattern(f) is None:
                continue                          # never matches anything
            words = _WORD.findall(f)
            self.forms.append(f)
            self._core[f] = _NOT_ALNUM.sub("", fold_text("".join(words)))
            w1 = fold_text(words[0])
            n = min(len(w1), 6)
            self._keys.setdefault(n, {}).setdefault(w1[:n], []).append(f)

    def candidates(self, text: str) -> Set[str]:
        if not self._keys:
            return set()
        if not (text or "").isascii():
            tabs = _fold_tables()
            if tabs is None or tabs[1].search(text):
                return set(self.forms)            # cannot fold this text exactly: every form
        ft = fold_text(text)
        words = set(_WORD.findall(ft))
        out: Set[str] = set()
        for n, table in self._keys.items():
            for pre in {w[:n] for w in words if len(w) >= n}.intersection(table):
                out.update(table[pre])
        if not out:
            return out
        letters = _NOT_ALNUM.sub("", ft)
        return {f for f in out if self._core[f] in letters}


def title_line(text: str) -> Optional[Tuple[int, int]]:
    """(start, end) of the document's title line — its first non-empty line that is not cover
    boilerplate, capped at `subject.TITLE_LINE_CHARS` — or None. The same line `title_region`
    reads."""
    pos = 0
    head = (text or "")[:4 * _subj.TITLE_CHARS]
    for raw in head.splitlines(keepends=True):
        line = raw.strip()
        if line and not _subj._BOILERPLATE.match(line):
            a = pos + raw.index(line[0])
            return a, min(a + len(line), a + _subj.TITLE_LINE_CHARS)
        pos += len(raw)
    return None


def confirmed_spans(text: str, subj: Dict[str, Any], matches: Sequence[Any]
                    ) -> List[Tuple[int, int]]:
    """Spans of a CONFIRMED subject's forms that the linker did not already match as any node
    (an acronym or codename that is only an alias; a form the dictionary skipped). Empty while the
    subject is only inferred."""
    if not subj.get("confirmed"):
        return []
    taken = [(m.start, m.end) for m in matches]
    # a two-letter form ("PS") names the company in a TITLE; in running text it is too often
    # something else, so it never counts there
    forms = [f for f in subj.get("forms") or [] if sum(len(w) for w in _WORD.findall(f)) >= 3]
    return [(a, b) for a, b in form_spans(text, forms)
            if not any(x < b and a < y for x, y in taken)]


def file_stem(source: Optional[str]) -> str:
    """The file name without its extension, underscores read as spaces ("Kestrel_Point_Report")."""
    return os.path.splitext(os.path.basename(source or ""))[0].replace("_", " ")


def title_anchor(source: Optional[str], text: str, forms: Sequence[str]
                 ) -> Optional[Tuple[str, Optional[Tuple[int, int]]]]:
    """How a document's TITLE names the subject: `("text", (a, b))` — a span of its title line —
    or `("file_name", None)` when only its file name does, or None."""
    tl = title_line(text)
    if tl is not None:
        for a, b in form_spans(text[tl[0]:tl[1]], forms):
            return "text", (tl[0] + a, tl[0] + b)
    if form_spans(file_stem(source), forms):
        return FILE_NAME, None
    return None


def file_name_span(doc_id: str, chunk_id: str) -> Dict[str, Any]:
    """A citation of a document's FILE NAME. It names the document's first chunk (the evidence
    model needs one) and carries no offsets — the file name is not in the text, so no text span
    may pretend to hold it. Readers resolve `cites: file_name` to the document's current file name."""
    return {"chunk_id": chunk_id, "doc_id": doc_id, "cites": FILE_NAME}


def is_file_name_span(span: Any) -> bool:
    return isinstance(span, dict) and span.get("cites") == FILE_NAME


# ── candidate forms for the confirmation prompt ──────────────────────────────────────────────

def _core(name: str) -> str:
    fk = identity.fold_key(ORG, name)
    return fk[0] if fk else ""


def title_text(source: Optional[str], text: str) -> str:
    """`subject.title_region` with underscores read as spaces: file names are often
    "1.3_Kestrel_Point_Report" and a word boundary must exist between their words."""
    return _subj.title_region(source, text).replace("_", " ")


def _extras(words: List[str], subj_core: str) -> Optional[List[str]]:
    """The words of a variant AFTER the subject's name, when its leading words fold exactly to the
    subject's core ("Kestrel", "Point" / "Kestrelpoint" -> "kestrelpoint"); None when they do not align on a
    word boundary."""
    acc = ""
    for i, w in enumerate(words):
        acc += w
        if acc == subj_core:
            return words[i + 1:]
        if not subj_core.startswith(acc):
            return None
    return None


# Brand descriptors: "<Name> Global" is the company under another spelling.
_BRAND = frozenset({"global", "international", "worldwide", "intl"})
# A team, a division, an office: part of the company, not another name for it.
_PART = frozenset({"team", "teams", "division", "department", "unit", "office", "offices",
                   "branch", "desk", "board", "committee"})
# A product line under the brand: named after the company, but not the company.
_PRODUCT = frozenset({"platform", "product", "products", "suite", "app", "portal", "api",
                      "cloud", "default", "trial"})


def candidate_forms(subject: str, orgs: Dict[str, Dict[str, Any]],
                    docs: Sequence[Dict[str, Any]],
                    names: Optional[Dict[str, Dict[str, Any]]] = None,
                    mentions_by_doc: Optional[Dict[str, Dict[str, int]]] = None,
                    subject_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """The other names the prompt offers, each `{form, kind, suggested, documents, entity_id?,
    entity_type?, why}`, pre-ticked (`suggested`) ones first.

      descriptor  an organization whose name is the subject's plus descriptor words (its folded
                  core starts with the subject's, on a word boundary), or the same brand with
                  another descriptor ("<Brand> Global" for "<Brand> Analytics"):
                    * only a spelling / a brand descriptor (Global, International)  -> suggested
                    * a legal name the documents define with a short form that is an initialism
                      of the subject ("<Name> Marine Systems Ltd ("NMS")")      -> suggested
                    * another legal entity of the brand (a subsidiary?), a region
                      ("<Name> USA"), a team, a word naming a parent (Holdings, Group)
                                                                          -> offered, not ticked
                  A continuation that is not descriptor words ("<Name> Ocean Carriers") is another
                  company that shares a word, and is not offered.
      acronym     an initialism of the subject (or of a suggested variant, or a defined short
                  form) written in capitals in titles (file names or title lines); suggested
                  from two titles
      title_only  a deal codename ("Project X") in titles, or a named node that appears in titles
                  and never in body text; never suggested — a person decides

    `orgs` = {entity_id: {name, forms: [...]}} (live organizations, forms include legal/short
    names); `names` = {entity_id: {name, type}} for every live node; `mentions_by_doc` = the
    linker's counts."""
    from .gazetteer import is_place
    score_docs = mentions_by_doc or {}
    subj_core = _core(subject)
    if not subj_core:
        return []
    subj_words = [w.casefold() for w in identity.split_legal(subject)[0]]
    brand = list(subj_words)
    while len(brand) > 1 and brand[-1] in _DESCRIPTORS:
        brand.pop()
    brand_core = "".join(brand)
    initials = "".join(w[0] for w in subj_words if w[:1].isalpha()).upper()
    regions = [title_text(d.get("source"), d.get("text") or "") for d in docs]
    out: Dict[str, Dict[str, Any]] = {}

    def put(form, kind, suggested, why, **extra):
        key = " ".join(form.casefold().split())
        if not key or key == " ".join(subject.casefold().split()):
            return
        if key in out:
            if suggested and not out[key]["suggested"]:
                out[key].update(suggested=True, why=why)
            return
        out[key] = {"form": form, "kind": kind, "suggested": bool(suggested), "why": why,
                    **extra}

    def titled(form: str) -> int:
        rx = re.compile(r"(?<![\w])" + re.escape(form) + r"(?![\w])")
        return sum(1 for r in regions if rx.search(r))

    # documents mentioning each node, from the linker's counts: one walk, not nodes x documents
    doc_counts: Dict[str, int] = {}
    for d in docs:
        for eid, c in (score_docs.get(d["doc_id"]) or {}).items():
            if c:
                doc_counts[eid] = doc_counts.get(eid, 0) + 1

    acr: Set[str] = set(acronyms(subject))
    for eid, o in orgs.items():
        if eid == subject_id:
            continue
        name = o["name"]
        n_docs = doc_counts.get(eid, 0)
        best = None
        for f in [name] + [x for x in (o.get("forms") or []) if x != name]:
            c = _core(f)
            if not c or c == subj_core:
                continue
            core_words, legal = identity.split_legal(f)
            words = [w.casefold() for w in core_words]
            ext = _extras(words, subj_core)
            if ext is None and len(brand_core) >= 5:
                e2 = _extras(words, brand_core)
                ext = e2 if (e2 and all(w in _DESCRIPTORS for w in e2)) else None
            shorter = (ext is None and subj_core.startswith(c) and len(c) >= 5
                       and words == subj_words[:len(words)] and len(words) < len(subj_words))
            if ext is None and not shorter:
                continue
            ext = ext or []
            if ext and is_place(" ".join(ext)) or any(is_place(w) for w in ext):
                verdict = (False, "a regional office or subsidiary — tick only if the documents "
                                  "mean the company itself")
            elif set(ext) & _PART:
                verdict = (False, "a team or division of the company")
            elif set(ext) & _PRODUCT:
                verdict = (False, "a product or platform named after the company")
            elif set(ext) & _OTHER_ENTITY:
                verdict = (False, "names another legal entity (a parent or an investor?) — tick "
                                  "only if it is the same company")
            elif ext and not all(w in _DESCRIPTORS or w in _BRAND for w in ext):
                continue                     # "<Name> Ocean Carriers": another company
            elif f != name and legal and re.fullmatch(r"[A-Z]{2,6}", name or "") \
                    and name.startswith(initials[:2]):
                verdict = (True, f"defined in the documents as the short name of {f}")
            elif legal and ext and not set(ext) <= _BRAND:
                verdict = (False, "another legal entity of the brand — its legal name, or a "
                                  "subsidiary?")
            elif shorter:
                verdict = (True, "a shorter form of the subject's name")
            else:
                verdict = (True, "the subject's name with a descriptor" if ext
                           else "another spelling of the subject's name")
            if best is None or (verdict[0] and not best[0]):
                best = verdict + (f,)
        if best is None:
            continue
        kind = "acronym" if re.fullmatch(r"[A-Z]{2,6}", name or "") else "descriptor"
        put(name, kind, best[0], best[1], entity_id=eid, entity_type=ORG, documents=n_docs)
        if best[0]:
            acr |= acronyms(name) | acronyms(best[2])
            if best[2] != name:
                # the defined legal name itself, when it is also a node of its own
                for eid2, o2 in orgs.items():
                    if eid2 not in (eid, subject_id) and \
                            " ".join(o2["name"].casefold().split()) == \
                            " ".join(best[2].casefold().split()):
                        put(o2["name"], "descriptor", True, f"the legal name behind {name}",
                            entity_id=eid2, entity_type=ORG,
                            documents=doc_counts.get(eid2, 0))
    # initialisms written in capitals in titles (two letters count only from two titles)
    for a in sorted(acr | {initials} if len(initials) >= 2 else acr):
        n = titled(a)
        if n == 0:
            continue
        ent = next(((eid, o) for eid, o in orgs.items()
                    if " ".join(o["name"].split()) == a), None)
        # two letters name the company in a title ("PS - Tech DD") but are ordinary capitals in
        # text often enough that only two titles earn a pre-tick
        put(a, "acronym", n >= 2, f"an acronym of the name, in {n} title(s)" + (
            " — two letters, so tick it only if it always means the company" if len(a) < 3
            else ""), documents=n, **({"entity_id": ent[0], "entity_type": ORG} if ent else {}))
    # deal codenames in titles
    code: Dict[str, int] = {}
    for r in regions:
        for m in _CODENAME.finditer(r):
            nm = " ".join(m.group(0).split())
            code[nm] = code.get(nm, 0) + 1
    for nm, n in sorted(code.items(), key=lambda kv: (-kv[1], kv[0])):
        ent = next(((eid, x) for eid, x in (names or {}).items()
                    if " ".join(str(x.get("name") or "").casefold().split()) == nm.casefold()),
                   None)
        put(nm, "title_only", False, f"a codename in {n} title(s) — often the project's name for "
            "the company; tick only if it means the company itself", documents=n,
            **({"entity_id": ent[0], "entity_type": ent[1].get("type")} if ent else {}))
    # named nodes that appear in titles and never in any body text
    folded_regions = "\n".join("".join(w.casefold() for w in _WORD.findall(r)) for r in regions)
    pending: List[Tuple[str, Dict[str, Any], str]] = []
    for eid, x in (names or {}).items():
        nm = str(x.get("name") or "")
        if eid == subject_id or not nm or x.get("type") not in (ORG, "project"):
            continue
        c = _core(nm)
        if not c or c.startswith(subj_core) or c not in folded_regions:
            continue                      # cheap pre-check: its letters appear in no title
        pending.append((eid, x, nm))
    # cg261: a name is offered only when TWO documents title it and NO document names it outside
    # a title line. So find the titled documents first (the titles are short and one pass over
    # each finds every candidate name in it), and read the documents' bodies only for the few names
    # titled twice - and only the documents that might hold the name.
    titled_in: Dict[str, List[int]] = {}
    if pending:
        tidx = FormIndex(nm for _e, _x, nm in pending)
        for i, region in enumerate(regions):
            for f in tidx.candidates(region):
                if form_spans(region, [f]):
                    titled_in.setdefault(f, []).append(i)
    twice = {nm for _e, _x, nm in pending if len(titled_in.get(nm, ())) >= 2}
    in_body: Dict[str, List[int]] = {}
    if twice:
        bidx = FormIndex(twice)
        for i, d in enumerate(docs):
            for f in bidx.candidates(d.get("text") or ""):
                in_body.setdefault(f, []).append(i)
    for eid, x, nm in pending:
        t_n = len(titled_in.get(nm, ()))
        if t_n < 2:
            continue
        tset = set(titled_in[nm])
        body = 0
        for i in in_body.get(nm, ()):
            text = docs[i].get("text") or ""
            if i not in tset:
                if form_spans(text, [nm]):
                    body += 1
            else:
                tl = title_line(text)
                if [sp for sp in form_spans(text, [nm]) if not (tl and tl[0] <= sp[0] < tl[1])]:
                    body += 1
            if body:
                break
        if body == 0:
            put(nm, "title_only", False, f"named only in titles ({t_n})", documents=t_n,
                entity_id=eid, entity_type=x.get("type"))
    order = {"descriptor": 0, "acronym": 1, "title_only": 2}
    return sorted(out.values(), key=lambda c: (not c["suggested"], order[c["kind"]],
                                                -(c.get("documents") or 0), c["form"].casefold()))


# ── confirm / undo ───────────────────────────────────────────────────────────────────────────

def _entity_name(s, eid: str) -> Optional[str]:
    rows = s.entities_by_ids([eid]) if hasattr(s, "entities_by_ids") else []
    if not rows:
        return None
    p = rows[0].get("properties")
    p = json.loads(p) if isinstance(p, str) else (p or {})
    return p.get("name") or rows[0].get("natural_key")


def _purge_confirmation(S, s, cur: Dict[str, Any], actor: str, reason: str) -> int:
    """Purge a standing confirmation's fold events and append the `subject_unconfirmed` marker.
    Caller holds the write lock and rebuilds."""
    return s.purge_events(list(cur.get("fold_event_ids") or []), UNCONFIRMED, {
        "actor": actor, "at": _now(), "reason": reason, "subject": cur.get("subject"),
        "confirmation_event_id": cur.get("event_id")})


def lock_wait() -> float:
    """cg76: how long a person's confirm waits for the store's write lock before it answers
    "busy" (the app retries) instead of queueing behind an import for minutes."""
    try:
        return max(1.0, float(os.getenv("CG_SUBJECT_LOCK_WAIT") or 20))
    except ValueError:
        return 20.0


def busy_ms() -> int:
    """cg76: how long the confirm's log writes wait for another PROCESS's write transaction (a
    worker's batch) before it answers "busy" (`CG_SUBJECT_BUSY_MS`, default 8000)."""
    try:
        return max(100, int(os.getenv("CG_SUBJECT_BUSY_MS") or 8000))
    except ValueError:
        return 8000


def _bounded(s):
    import contextlib
    lim = getattr(s, "busy_limit", None)
    return lim(busy_ms()) if lim else contextlib.nullcontext()


def marker_event_id(store) -> int:
    """The newest `subject_confirmed` / `subject_unconfirmed` event (0 if none)."""
    rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS m FROM event_log WHERE kind IN (?, ?)",
                       (CONFIRMED, UNCONFIRMED))
    return int(rows[0]["m"]) if rows else 0


def apply_pending(S) -> bool:
    """cg76: make the projection reflect the newest confirmation (or its undo) — the full rebuild
    that `confirm` / `unconfirm` used to run inside the request. Idempotent and log-derived: it
    rebuilds only while the projection watermark trails the marker, so a rebuild an ingest already
    ran (any alias / merge past the watermark forces one) is not repeated. Returns True when it
    rebuilt. Called by the background refresh (`server._subject_refresh`), never by a request."""
    s = S._store()
    if not hasattr(s, "projected_watermark"):
        return False
    mk = marker_event_id(s)
    if not mk or s.projected_watermark() >= mk:
        return False
    with s.write_lock():
        if s.projected_watermark() >= mk:
            return False
        S._projector().rebuild_from_log(floor=S._demote_floor())
    return True


def applying(S) -> bool:
    """True while a confirmation (or undo) is recorded but not yet in the projection."""
    s = S._store()
    if not hasattr(s, "projected_watermark"):
        return False
    mk = marker_event_id(s)
    return bool(mk) and s.projected_watermark() < mk


def confirm(S, subject: str, forms: Sequence[str], actor: str) -> Dict[str, Any]:
    """`record` the confirmation and apply it now (tests, the CLI). The REST route records and
    lets the background refresh apply it (cg76)."""
    out = record(S, subject, forms, actor)
    apply_pending(S)
    if out.get("deferred"):             # a replacement: the old folds were just purged and rebuilt
        out = record(S, subject, forms, actor)
        apply_pending(S)
    out.pop("deferred", None)
    out["entity_id"] = S._store().find_endpoint_id(ORG, out["subject"])
    return out


def record(S, subject: str, forms: Sequence[str], actor: str) -> Dict[str, Any]:
    """Record a person's confirmation: `subject` (an organization this memory holds) is what the
    memory is about, also called `forms`. A form that is its own organization node is merged into
    the subject; any other form becomes an alias of it. A standing confirmation is taken back
    first (its folds purged), so re-confirming with other forms or another subject is one step.

    cg76: this is the LOG APPEND only — the write lock is held for a few statements, never for a
    rebuild; the projection catches up in `apply_pending` (the background subject refresh) and
    `applying` says so meanwhile. Waits at most `lock_wait()` for the lock. Returns `{subject,
    entity_id, forms, merged, aliased, skipped, applying}`."""
    s = S._store()
    if not hasattr(s, "purge_events"):
        raise ValueError("confirming the subject needs the embedded store")
    subject = " ".join(str(subject or "").split())
    if not subject:
        raise ValueError("subject is required")
    clean: List[str] = []
    for f in forms or []:
        f = " ".join(str(f or "").split())
        if f and f.casefold() != subject.casefold() and f.casefold() not in \
                {c.casefold() for c in clean}:
            clean.append(f)
    merged, aliased, skipped = [], [], []
    with s.write_lock(timeout=lock_wait()), _bounded(s):
        if not s.find_endpoint_id(ORG, subject):
            # refused BEFORE anything changes: a standing confirmation survives a typo
            raise ValueError(f"no organization named {subject!r} in this memory")
        cur = confirmation(s)
        if cur is not None:
            # A REPLACEMENT: the new folds are decided against the memory as it was before the old
            # confirmation, which only a rebuild restores. So the request takes the old one back
            # (log only) and the background refresh applies that, then records this one
            # (`server._subject_refresh(pending=...)`) — the request itself never rebuilds.
            _purge_confirmation(S, s, cur, actor, "replaced by a new confirmation")
            return {"subject": subject, "entity_id": None, "forms": clean, "merged": [],
                    "aliased": [], "skipped": [], "applying": True, "deferred": True}
        sid = s.find_endpoint_id(ORG, subject)
        if not sid:
            raise ValueError(f"no organization named {subject!r} in this memory")
        name = _entity_name(s, sid) or subject
        fold_events = []
        for f in clean:
            try:
                fid = s.find_endpoint_id(ORG, f)
            except Exception:  # noqa: BLE001
                fid = None
            if fid == sid:
                skipped.append({"form": f, "reason": "already a name of the subject"})
                continue
            if fid and s.owns_own_entity(ORG, f):
                fold_events.append({"kind": "merge", "actor": actor, "payload": {
                    "entity_type": ORG, "winner_key": name, "loser_key": f, "actor": actor,
                    "via": CONFIRMED}})
                merged.append(f)
            elif fid:
                # the form already resolves to ANOTHER node through an alias or merge — that is
                # someone else's decision; fold that node instead of re-pointing its key
                other = _entity_name(s, fid)
                if other and other.casefold() != name.casefold() and \
                        s.owns_own_entity(ORG, other):
                    fold_events.append({"kind": "merge", "actor": actor, "payload": {
                        "entity_type": ORG, "winner_key": name, "loser_key": other,
                        "actor": actor, "via": CONFIRMED}})
                    merged.append(other)
                else:
                    skipped.append({"form": f, "reason": "resolves to another node"})
            else:
                fold_events.append({"kind": "alias", "actor": actor, "payload": {
                    "entity_type": ORG, "canonical_key": name, "alias_key": f, "actor": actor,
                    "via": CONFIRMED}})
                aliased.append(f)
        ids = s.append_events(fold_events) if fold_events else []
        s.append_events([{"kind": CONFIRMED, "actor": actor, "payload": {
            "subject": name, "entity_type": ORG, "forms": clean, "actor": actor, "at": _now(),
            "fold_event_ids": [int(i) for i in ids]}}])
    return {"subject": name, "entity_id": sid, "forms": clean,
            "merged": merged, "aliased": aliased, "skipped": skipped, "applying": True}


def unconfirm(S, actor: str) -> Dict[str, Any]:
    """Take the confirmation back: purge its merges/aliases (the merged nodes come back as they
    were), append `subject_unconfirmed`. The subject is inferred again from then on. cg76: the
    rebuild is the background refresh's (`apply_pending`), not the request's."""
    out = unconfirm_record(S, actor)
    if out.get("undone"):
        apply_pending(S)
    return out


def unconfirm_record(S, actor: str) -> Dict[str, Any]:
    s = S._store()
    with s.write_lock(timeout=lock_wait()), _bounded(s):
        cur = confirmation(s)
        if cur is None:
            return {"undone": False, "reason": "the subject is not confirmed"}
        removed = _purge_confirmation(S, s, cur, actor, "undone by a person")
    return {"undone": True, "subject": cur.get("subject"), "fold_events_removed": removed,
            "applying": True}


# ── the subject a pass uses ──────────────────────────────────────────────────────────────────

def pass_subject(store, orgs: Dict[str, Sequence[str]]) -> Optional[Dict[str, Any]]:
    """The subject for `server._subject_pass` when a person confirmed one: `{entity_id, name,
    forms, confirmed: True}` — every name the confirmation gave plus the node's own names — or
    None (not confirmed, or its node is gone)."""
    cur = confirmation(store)
    if cur is None:
        return None
    try:
        sid = store.find_endpoint_id(cur.get("entity_type") or ORG, cur["subject"])
    except Exception:  # noqa: BLE001
        sid = None
    if not sid:
        return None
    forms = list(orgs.get(sid) or [cur["subject"]])
    for f in cur.get("forms") or []:
        if f not in forms:
            forms.append(f)
    return {"entity_id": sid, "name": forms[0], "forms": forms, "confirmed": True}


# ── connections: (i) titles, (ii) section headings ───────────────────────────────────────────

# The relation a title that names BOTH the node and the subject implies, by the node's type:
# (semantic, node is the FROM end). Types not listed get no title relation.
TITLE_SEMANTICS: Dict[str, Tuple[Tuple[str, bool], ...]] = {
    "metric": (("measures", True),),
    "technology": (("use", False),),
    "project": (("part_of", True), ("works_on", False), ("provides", False), ("leads", False)),
    "dataset": (("measures", True),),
    # CG 2.8: a product named in a title together with the subject is the subject's product
    "product": (("provides", False),),
}

_HEADING_NEG = re.compile(r"\b(?:prospect|prospects|prospective|target|targets|pipeline|potential|"
                          r"lost|churn(?:ed)?|former|past|previous|lead|leads|opportunit(?:y|ies)|"
                          r"vs\.?|versus|comparison)\b", re.IGNORECASE)
# (semantic, heading regex, node types, node is the FROM end)
_HEADINGS: Tuple[Tuple[str, "re.Pattern[str]", frozenset, bool], ...] = (
    ("competition", re.compile(r"\bcompet(?:itor|itors|ition|itive)\b", re.I), frozenset({ORG}),
     True),
    ("customer", re.compile(r"\b(?:key\s+|top\s+|main\s+|major\s+)?(?:customers?|clients?)\b",
                            re.I), frozenset({ORG}), True),
    ("supplier", re.compile(r"\b(?:suppliers?|vendors?|third[\s-]+part(?:y|ies)|sub-?processors?)\b",
                            re.I), frozenset({ORG}), True),
    ("partner", re.compile(r"\b(?:partners?|partnerships?|alliances?|resellers?)\b", re.I),
     frozenset({ORG}), True),
    ("use", re.compile(r"\b(?:tech(?:nology)?\s+stack|technolog(?:y|ies)|tooling|tools|"
                       r"systems?(?:\s+in\s+use)?|infrastructure|architecture)\b", re.I),
     frozenset({"technology", "product", "service"}), False),
    # CG 2.8: the subject's products listed under a heading that is ONLY "Products" / "Our
    # offerings" / "Product portfolio" — measured on a real folder, looser headings ("Detailed
    # Product Assessments", "... is a Portfolio Strength") put tools it USES under it
    ("provides", re.compile(r"^\W*(?:\d+[.)]?\s*)?(?:our\s+|the\s+company['’]s\s+|key\s+|core\s+)?"
                            r"(?:products?|offerings?|solutions?|product\s+(?:portfolio|suite|"
                            r"line-?up|range))\W*$", re.I),
     frozenset({"product"}), False),
    ("member_of", re.compile(r"\bboard(?:\s+of\s+directors)?\b", re.I), frozenset({"person"}),
     True),
    ("employment", re.compile(r"\b(?:management(?:\s+team)?|leadership(?:\s+team)?|"
                              r"executive\s+team|senior\s+team|key\s+people|our\s+team)\b", re.I),
     frozenset({"person"}), True),
    ("measures", re.compile(r"\b(?:kpis?|key\s+metrics|financial\s+(?:highlights|summary|"
                            r"performance)|performance|results)\b", re.I),
     frozenset({"metric"}), True),
)
_BULLET = re.compile(r"^\s*(?:[-*•▪◦·–—]|\(?\d{1,2}[.)]|\(?[a-z][.)])?\s*")


def heading_semantic(heading: Optional[str], node_type: str) -> Optional[Tuple[str, bool]]:
    """(semantic, node is FROM) the LAST segment of a chunk's heading path implies for a node of
    `node_type`, or None."""
    if not heading:
        return None
    h = heading.split(" > ")[-1].strip()
    if not h or len(h) > 80 or _HEADING_NEG.search(h):
        return None
    for sem, rx, types, from_node in _HEADINGS:
        if node_type in types and rx.search(h):
            return sem, from_node
    return None


def _rel(sem: str, node_type: str, from_node: bool, rels: Dict[str, Tuple[str, str]]
         ) -> Optional[Tuple[str, bool]]:
    """(rel_key, node is FROM) — the topology's declared key for this semantic between the node's
    type and an organization, honouring declared direction."""
    from .relpatterns import SEMANTIC_KEYS, SYMMETRIC
    if sem == "member_of":
        return ("member_of", True) if rels.get("member_of") == (node_type, ORG) else None
    ft, tt = (node_type, ORG) if from_node else (ORG, node_type)
    for k in SEMANTIC_KEYS.get(sem, []):
        ends = rels.get(k)
        if ends == (ft, tt):
            return k, from_node
        if sem in SYMMETRIC and ends == (tt, ft):
            return k, not from_node
    return None


def line_of(text: str, a: int, b: int, cap: int = 240) -> Optional[Tuple[int, int]]:
    """The line holding [a, b), stripped — None when it is longer than `cap` (prose, not an item)."""
    lo = text.rfind("\n", 0, a) + 1
    hi = text.find("\n", b)
    hi = len(text) if hi < 0 else hi
    while lo < hi and text[lo].isspace():
        lo += 1
    while hi > lo and text[hi - 1].isspace():
        hi -= 1
    if hi - lo > cap:
        return None
    return lo, hi


_ITEM_END = re.compile(r"^\s*(?:$|[:\-–—(,|;])")


def section_item(text: str, a: int, b: int, other_spans: Sequence[Tuple[int, int]]
                 ) -> Optional[Tuple[int, int]]:
    """The line [a, b) IS as an item: it starts the line (after an optional bullet or number),
    the name ends the line or is followed by a separator ("Acme — UK insurer", "Acme (since
    2019)"), no other named thing comes before it, and the name does not run across a line break
    (a label broken over two lines of a slide is layout, not a name). None otherwise."""
    if "\n" in text[a:b]:
        return None
    ln = line_of(text, a, b)
    if ln is None:
        return None
    lead = text[ln[0]:a]
    if _BULLET.sub("", lead, count=1).strip():
        return None
    if not _ITEM_END.match(text[b:ln[1]]):
        return None
    if any(ln[0] <= s < a for s, _e in other_spans):
        return None
    return ln


_MD_HEADING = re.compile(r"^\s*#{1,6}\s+(?P<h>.+?)\s*#*\s*$")
_ITEM_LINE = re.compile(r"^\s*(?:[-*•▪◦·–—]|\(?\d{1,2}[.)])\s+")


def list_heading(text: str, line_start: int, max_lines: int = 40
                 ) -> Optional[Tuple[int, int]]:
    """The heading right above the list an item line belongs to: walking up over list items and
    blank lines, the first other line — when it is a markdown heading, or a short line that is not
    a sentence ("Key customers", "Competitors:"). Its span (the heading's words), or None."""
    first_end = text.find("\n", line_start)
    is_item = bool(_ITEM_LINE.match(text[line_start:first_end if first_end >= 0 else None]))
    pos = line_start
    for _ in range(max_lines):
        if pos <= 0:
            return None
        end = pos - 1
        start = text.rfind("\n", 0, end) + 1
        line = text[start:end]
        pos = start
        if not line.strip():
            continue
        if _ITEM_LINE.match(line):
            if not is_item:
                return None       # a plain line after a list is not in that list
            continue
        m = _MD_HEADING.match(line)
        if m:
            return start + m.start("h"), start + m.end("h")
        st = line.strip()
        # a plain line is a heading only when it reads like one: short, no numbers or amounts
        # (a flattened table row is not a heading), and either it ends with a colon or the item
        # below it is a bullet
        if (len(st) <= 60 and len(st.split()) <= 6 and not re.search(r"[\d%$€£|]", st)
                and not re.search(r"[.!?;,]\s*$", st) and (st.endswith(":") or is_item)):
            a = start + line.index(st[0])
            return a, a + len(st.rstrip(":").rstrip())
        return None
    return None


def heading_span(text: str, heading: str, before: int, window: int = 4000
                 ) -> Optional[Tuple[int, int]]:
    """Where the heading's own words sit in the text, the nearest occurrence before `before`."""
    h = (heading or "").split(" > ")[-1].strip()
    if not h:
        return None
    lo = max(0, before - window)
    i = text.rfind(h, lo, before)
    if i < 0:
        return None
    return i, i + len(h)


# ── the graph as it stands ───────────────────────────────────────────────────────────────────

def _live_graph(store) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """({entity_id: {type, key, name}} for live, non-demoted, non-hidden nodes; {entity_id: live
    relationship degree})."""
    try:
        from .admission import hidden_entity_keys
        hidden = hidden_entity_keys(store)
    except Exception:  # noqa: BLE001
        hidden = set()
    live: Dict[str, Dict[str, Any]] = {}
    for r in store.query("SELECT entity_id, entity_type, natural_key, properties, demoted "
                         "FROM entity"):
        if r["demoted"] or (r["entity_type"], str(r["natural_key"])) in hidden:
            continue
        p = r["properties"]
        p = json.loads(p) if isinstance(p, str) else (p or {})
        live[r["entity_id"]] = {"type": r["entity_type"], "key": str(r["natural_key"]),
                                "name": p.get("name") or str(r["natural_key"])}
    deg: Dict[str, int] = {}
    for r in store.query("SELECT from_entity_id, to_entity_id, demoted FROM relationship"):
        if r["demoted"]:
            continue
        a, b = r["from_entity_id"], r["to_entity_id"]
        if a in live and b in live:
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1
    return live, deg


def link_state(store) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """The latest `subject_link` event per node, `{(entity_type, casefolded key): payload +
    event_id}`."""
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for ev in _events(store, (LINK,)):
        p = ev["payload"]
        out[(p.get("entity_type"), " ".join(str(p.get("entity_key") or "").casefold().split()))] \
            = {**p, "event_id": ev["event_id"]}
    return out


def weak_links(store) -> List[Dict[str, Any]]:
    """The weak "appears in <subject>'s documents" links to draw: the latest event per node is an
    `add` for the CONFIRMED subject, the node is live, and no real relationship connects it (a
    real relation hides its weak link at once). `[{entity_id, entity_type, entity_key, subject,
    subject_id, evidence, passages, documents, event_id}]`."""
    cur = confirmation(store)
    if cur is None:
        return []
    try:
        sid = store.find_endpoint_id(cur.get("entity_type") or ORG, cur["subject"])
    except Exception:  # noqa: BLE001
        sid = None
    if not sid:
        return []
    state = [p for p in link_state(store).values()
             if p.get("action") == "add" and p.get("subject") == cur["subject"]]
    if not state:
        return []
    live, deg = _live_graph(store)
    if sid not in live:
        return []
    out = []
    for p in state:
        try:
            eid = store.find_endpoint_id(p["entity_type"], p["entity_key"])
        except Exception:  # noqa: BLE001
            eid = None
        if not eid or eid == sid or eid not in live or deg.get(eid):
            continue
        out.append({"entity_id": eid, "entity_type": p["entity_type"],
                    "entity_key": p["entity_key"], "subject": cur["subject"], "subject_id": sid,
                    "rel": WEAK_REL, "evidence": p.get("evidence") or [],
                    "passages": p.get("passages"), "documents": p.get("documents"),
                    "event_id": p["event_id"]})
    return out


def remove_links(S, actor: str, entity_ids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """A person takes weak links back — one node's, or (`entity_ids` None) every one shown. A
    person's removal is sticky: the pass never re-adds that node's link."""
    s = S._store()
    shown = weak_links(s)
    want = set(entity_ids) if entity_ids is not None else None
    evs = []
    for w in shown:
        if want is not None and w["entity_id"] not in want:
            continue
        evs.append({"kind": LINK, "actor": actor, "payload": {
            "action": "remove", "entity_type": w["entity_type"], "entity_key": w["entity_key"],
            "subject": w["subject"], "actor": actor, "at": _now(), "reason": "removed by a person"}})
    if evs:
        from .autonomy.engine import append_log_only
        append_log_only(S, evs)
    return {"removed": len(evs)}


# ── the connections pass ─────────────────────────────────────────────────────────────────────

def _doc_chunks(s, doc_id: str) -> List[Dict[str, Any]]:
    try:
        versions = s.document_versions(doc_id)
        return s.document_chunks(versions[-1]["document_version_id"]) if versions else []
    except Exception:  # noqa: BLE001
        return []


def links_pass(S, subject_rep: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """After the subject pass and admission: connect nodes that are still isolated, live, and
    mentioned in documents anchored to the CONFIRMED subject — (i) a title relation, (ii) a
    heading relation, both cited and proposed through the autonomy policy like every other
    finding; (iii) otherwise a weak link. Runs only while the subject is confirmed.
    `subject_rep` is `server._subject_pass`'s report (its private `_anchors` / `_subject_id`)."""
    from .relpatterns import declared_keys
    from .spotter import looks_like_a_name
    from .tabular.mapper import _Locator
    if os.getenv("CG_READ_ONLY") == "1":
        return {"skipped": "read-only"}
    if (os.getenv("CG_SUBJECT_LINKS") or "on").strip().lower() in ("0", "off", "false", "no"):
        return {"skipped": "CG_SUBJECT_LINKS=off"}
    s = S._store()
    cur = confirmation(s)
    if cur is None:
        return {"skipped": "the subject is not confirmed"}
    rep = subject_rep or {}
    anchors: Dict[str, Dict[str, Any]] = rep.get("_anchors") or {}
    sid = rep.get("_subject_id")
    if not anchors or not sid:
        return {"skipped": "no documents anchored to the subject"}
    live, deg = _live_graph(s)
    if sid not in live:
        return {"skipped": "the subject node is not live"}
    sname = live[sid]["name"]
    rels = declared_keys(S._topo())
    isolated = {eid for eid in live if eid != sid and not deg.get(eid)}
    out: Dict[str, Any] = {"isolated_before": len(isolated), "anchored_documents": len(anchors)}
    # Nodes whose only edges go to the subject are read again too: a title/heading relation this
    # pass filed earlier must be re-filed (content-addressed, so a no-op) or a "Rebuild graph"
    # reconcile would set it aside as no longer found.
    to_subject: Dict[str, int] = {}
    for r in s.query("SELECT from_entity_id, to_entity_id, demoted FROM relationship"):
        if not r["demoted"] and sid in (r["from_entity_id"], r["to_entity_id"]):
            other = r["to_entity_id"] if r["from_entity_id"] == sid else r["from_entity_id"]
            to_subject[other] = to_subject.get(other, 0) + 1
    reread = isolated | {e for e, n in to_subject.items() if e in live and deg.get(e) == n}
    # mentions of isolated nodes in anchored documents, with offsets
    per_node: Dict[str, List[Tuple[str, str, int, int]]] = {}
    per_doc_spans: Dict[str, List[Tuple[int, int, str]]] = {}
    for r in s.query("SELECT entity_id, doc_id, chunk_id, char_start, char_end, source "
                     "FROM mention WHERE source IN ('evidence', 'linked')"):
        did = r["doc_id"]
        if did not in anchors or r["char_start"] is None or r["char_end"] is None:
            continue
        a, b = int(r["char_start"]), int(r["char_end"])
        per_doc_spans.setdefault(did, []).append((a, b, r["entity_id"]))
        if r["entity_id"] in reread:
            per_node.setdefault(r["entity_id"], []).append((did, r["chunk_id"], a, b))
    all_docs = list(s.current_documents())
    titles = [title_text(d.get("source") or d["doc_id"], d.get("text") or "") for d in all_docs]
    if not per_node:
        out["weak"] = _weak(S, s, sid, sname, live, deg, {}, cur, titles)
        return out
    docs = {d["doc_id"]: d for d in all_docs if d["doc_id"] in anchors}
    chunks: Dict[str, List[Dict[str, Any]]] = {}
    items: List[Dict[str, Any]] = []
    titled_with_subject: Set[str] = set()
    seen: Set[Tuple[str, str, str]] = set()

    def propose(rk, node_from, node, evs, how):
        n = live[node]
        f_t, f_k, t_t, t_k = ((n["type"], n["name"], ORG, sname) if node_from
                              else (ORG, sname, n["type"], n["name"]))
        key = (rk, f_k.casefold(), t_k.casefold())
        if key in seen or not evs:
            return
        seen.add(key)
        dedup, keys = [], set()
        for e in evs:
            k = (e.get("doc_id"), e.get("chunk_id"), e.get("char_start"), e.get("char_end"),
                 e.get("cites"))
            if k not in keys:
                keys.add(k)
                dedup.append(e)
        items.append({"change": {"kind": "relationship", "rel_key": rk, "from_type": f_t,
                                 "from_key": f_k, "to_type": t_t, "to_key": t_k},
                      "evidence": dedup, "rationale": f"About the document's subject ({how})",
                      "confidence": None, "score": None, "extra": {"signals": {
                          "extractor": "pattern", "basis": "extracted", "ambiguous": False,
                          "far": False, "name_like": True, "both_named": True,
                          "anchor": {"subject": sname, "via": how}}}})

    for node, ms in sorted(per_node.items()):
        n = live[node]
        for did in sorted({m[0] for m in ms}):
            doc = docs.get(did)
            if doc is None:
                continue
            text, src = doc.get("text") or "", doc.get("source") or did
            if did not in chunks:
                chunks[did] = _doc_chunks(s, did)
            if not chunks[did]:
                continue
            loc = _Locator(chunks[did])
            anc = anchors[did]
            # (i) the title names the node, and the document is anchored by its title
            sems = TITLE_SEMANTICS.get(n["type"]) or ()
            if anc.get("title"):
                got = next((r for r in (_rel(sem, n["type"], fr, rels) for sem, fr in sems) if r),
                           None)
                tl = title_line(text)
                node_ev = None
                if tl is not None:
                    hit = next(((tl[0] + a, tl[0] + b) for a, b in
                                form_spans(text[tl[0]:tl[1]], [n["name"]])), None)
                    if hit:
                        node_ev = loc.evidence(did, *hit)
                if node_ev is None and form_spans(file_stem(src), [n["name"]]):
                    node_ev = file_name_span(did, chunks[did][0]["chunk_id"])
                if node_ev is not None:
                    # "Project X — due diligence on <subject>": salient for a weak link even
                    # from one document
                    titled_with_subject.add(node)
                if got and node_ev is not None:
                    propose(got[0], got[1], node, [node_ev, anc["span"]],
                            "the document's title names both")
                    continue
            # (ii) the node heads an item in a section whose heading implies the relation
            if not looks_like_a_name(n["name"]) or "\n" in n["name"]:
                continue
            heads = {c.get("chunk_id"): c.get("heading_path") for c in chunks[did]}
            others = [(a, b) for a, b, e in per_doc_spans.get(did, []) if e != node]
            for _d, cid, a, b in ms:
                if _d != did:
                    continue
                item = section_item(text, a, b, others)
                if item is None:
                    continue
                # the list's own heading first ("Key customers" right above the items), else
                # the section heading the chunk sits under
                hsp = list_heading(text, item[0])
                heading = text[hsp[0]:hsp[1]] if hsp else heads.get(cid)
                hs = heading_semantic(heading, n["type"])
                if hs is None and hsp is not None and heads.get(cid):
                    heading = heads.get(cid)
                    hs = heading_semantic(heading, n["type"])
                    hsp = None
                if hs is None:
                    continue
                got = _rel(hs[0], n["type"], hs[1], rels)
                if got is None:
                    continue
                ev = loc.evidence(did, *item)
                if hsp is None:
                    hsp = heading_span(text, heading or "", item[0])
                hev = loc.evidence(did, *hsp) if hsp else None
                if ev is None:
                    continue
                propose(got[0], got[1], node, [ev] + ([hev] if hev else []) + [anc["span"]],
                        f"listed under the heading {(heading or '').split(' > ')[-1]!r}")
                break
    out["proposed_title_or_heading"] = len(items)
    if items:
        from .autonomy import activity as _act, engine as _auto
        with _act.scope(_act.extraction_group(f"subject_links:{sid}", s.head_event_id())):
            r = S._propose_batch("document_extraction", items)
            out.update(proposed=r["proposed"], failed=r["failed"])
            try:
                swept = _auto.sweep_all(S)
                out["tentative"] = swept.get("tentative", 0)
            except Exception:  # noqa: BLE001
                pass
        live, deg = _live_graph(s)
    out["weak"] = _weak(S, s, sid, sname, live, deg, per_node, cur, titles,
                        titled_with_subject)
    return out


def _weak(S, s, sid, sname, live, deg, per_node, cur, titles=(),
          with_subject: Iterable[str] = ()) -> Dict[str, Any]:
    """(iii): weak links for the salient nodes still isolated; removal records for weak links
    whose node is now connected or gone. One `subject_link` event per change."""
    state = link_state(s)
    now = _now()
    evs: List[Dict[str, Any]] = []
    active = 0
    removed = 0
    for (et, _k), p in state.items():
        if p.get("action") != "add" or p.get("subject") != cur["subject"]:
            continue
        try:
            eid = s.find_endpoint_id(et, p["entity_key"])
        except Exception:  # noqa: BLE001
            eid = None
        if eid and eid in live and not deg.get(eid):
            active += 1
            continue
        why = "a real relation now connects it" if eid in live else "the node left the graph"
        evs.append({"kind": LINK, "actor": POLICY_ACTOR, "payload": {
            "action": "remove", "entity_type": et, "entity_key": p["entity_key"],
            "subject": p["subject"], "actor": POLICY_ACTOR, "at": now, "reason": why}})
        removed += 1
    cands = []
    for node, ms in per_node.items():
        if node not in live or deg.get(node) or node == sid:
            continue
        n = live[node]
        if n["type"] not in WEAK_TYPES or "\n" in n["name"]:
            continue
        st = (state.get((n["type"], " ".join(n["name"].casefold().split())))
              or state.get((n["type"], " ".join(n["key"].casefold().split()))))
        if st is not None and (st.get("action") == "add" and st.get("subject") == cur["subject"]):
            continue                                  # already linked
        if st is not None and st.get("action") == "remove" and st.get("actor") != POLICY_ACTOR:
            continue                                  # a person took it back: sticky
        passages = len({m[1] for m in ms})
        documents = len({m[0] for m in ms})
        if node not in with_subject and (passages < WEAK_MIN_PASSAGES
                                         or documents < WEAK_MIN_DOCUMENTS):
            continue
        titled = sum(1 for t in titles if form_spans(t, [n["name"]])) if titles else 0
        cands.append((passages, documents, n["name"].casefold(), node, ms, titled))
    # a node that TITLES documents (a codename, a programme) first — the folder is organised
    # around it — then breadth: named across many of the company's documents before one repeated
    # in a single sheet
    cands.sort(key=lambda c: (-min(c[5], 1), -c[1], -c[0], c[2]))
    room = max(0, WEAK_MAX - active)
    added = 0
    for passages, documents, _nm, node, ms, _t in cands[:room]:
        n = live[node]
        ev, docs_seen = [], set()
        for did, cid, a, b in sorted(ms, key=lambda m: (m[0], m[2])):
            if did in docs_seen:
                continue
            docs_seen.add(did)
            ev.append({"chunk_id": cid, "doc_id": did, "char_start": a, "char_end": b})
            if len(ev) >= WEAK_EVIDENCE:
                break
        evs.append({"kind": LINK, "actor": POLICY_ACTOR, "payload": {
            "action": "add", "entity_type": n["type"], "entity_key": n["name"],
            "subject": cur["subject"], "actor": POLICY_ACTOR, "at": now, "evidence": ev,
            "passages": passages, "documents": documents,
            "reason": f"appears in {cur['subject']}'s documents"}})
        added += 1
    if evs:
        from .autonomy.engine import append_log_only
        append_log_only(S, evs)
    return {"added": added, "removed": removed, "active": active + added,
            "candidates": len(cands), "below_salience": sum(
                1 for node, ms in per_node.items() if node in live and not deg.get(node)
                and live[node]["type"] in WEAK_TYPES
                and (len({m[1] for m in ms}) < WEAK_MIN_PASSAGES
                     or len({m[0] for m in ms}) < WEAK_MIN_DOCUMENTS))}
