"""The NAME BOOK (e2): which written names in a project are the same thing, as a derived projection.

WHY. One company, person or system is written several ways ("Larch Holdings Ltd", "Larch
Holdings", "LARCH-HOLDINGS"), and table cells, `cg.sql`, `cg.grep`, `cg.figures` and most of search
compared names as raw text. On an invented 600-document project a count over a table was exact for
38 of 38 questions when names were consistent and for 7 of 31 when they varied, SILENTLY. The
graph's own identity machinery (identity.py, selfresolve.py, alias / merge) works on ENTITIES; a
name that only sits in a spreadsheet cell is no entity at all.

WHAT. A DERIVED projection, never a model and never a graph merge. Rows:

    (fold_key, group_id, surface, rule, doc_id, locator, entity_id or null, status)

`status` is `same` (the surface is in the group) or `candidate` (shown with the rule that proposed
it, NEVER used to widen a result). Built from four sources:

  * entity names and aliases (the name, `legal_name` / `short_name`, alias identifiers);
  * the glossary's statements (glossary.statements: defined, legend, code, renamed; its own rule
    that a term two names claim joins neither, `_Names.accepted`);
  * the DISTINCT text cells of name-like table columns;
  * a person's corrections: the `names_same` / `names_different` events.

AUTOMATIC JOINS (`same`), round 3: only what no reasonable reader could dispute.

  case_space    ONE written node - runs of whitespace, NFC, full / half width forms and
                ligatures, typographic variants of one mark (straight / curly quotes, hyphen /
                en or em dash) - and letter case by `case_ok`: yes when one whole string is upper
                case; otherwise no when a short all-capitals word (2-5 letters, not a legal form)
                is written otherwise in the other ("Fern LED" / "Fern Led"); otherwise yes
  hyphen_space  a hyphen versus a space between the SAME tokens ("Fern-Ledger" / "Fern Ledger"),
                only when both carry the same type evidence (both organisation, both person, or
                both untyped in one column), no token has a digit and case_ok holds
  last_first    "Quill, Maren" / "Maren Quill": BOTH person-typed (a person column or a person
                entity) and the reordered tokens equal the other's exactly
  defined, legend, code, renamed
                a statement in a document that one name is the other (the glossary's rules),
                when one FULL name (legal form included) claims the term AND the term (in any
                spelling one hyphen-space key covers) occurs in no other document, table cell or
                entity: a defined term's scope is its document
  names_same    a person said so (an event; undoable)

Type evidence: an organisation column or entity, or a legal form in the name itself (whatever its
origin); a person column or entity. A person-typed and an organisation-typed name never join
automatically. `names_different` (a person) wins over every rule. Two different legal forms never
join automatically (a person's names_same may join them); a parent and its subsidiary ("Larch" /
"Larch Holdings") never join automatically. Round 4: a group holds only forms that are pairwise
joinable - a form compatible with two forms that a rule refused to join to each other (or two legal
forms) joins neither (`bridge`, a candidate of both), through any chain of automatic rules.

CANDIDATES (shown with their rule, NEVER used to widen a result): legal_form (a legal form added or
dropped), ambiguous_legal_form, joined_spaced ("Ash Ford" / "Ashford"), possessive, punctuation,
trailing_stop ("Fern Led." / "Fern Led"), letter_case ("Fern LED" / "Fern Led"), compatibility
("Tower 1²" / "Tower 12"), digits ("Tower 1-2" / "Tower 12"), diacritics, hyphen_space without
matching types, type_mismatch, ambiguous_term, defined_elsewhere, bridge, abbreviation ("Larch Hldgs",
"LH"), initials ("M. Quill"), first_word, near_spelling.

BUILT by ONE background builder per store object (round 5), never by a read and never by a
caller: every writer - an import (inline or process mode), the batch end, a correction, an undo,
an answer, a replay (redaction, forget, the open-time catch-up) - only ASKS (`request`: a flag,
and the store's own daemon thread started if none is alive) and returns; nothing waits for it.
A trigger while a build runs marks the book behind and the builder goes round again; it stops
when the stamp it saved (the one taken when it read the documents, never a later one) equals the
store's, with a short back-off under a steady stream of writes. It stops with its store
(`stop`: `_retire_store`, `close`, `close_readers`) and then swaps and opens nothing.
Round 6: in the desktop's process mode an import (and a batch end) only queues one
`derive name_book` task, which the extract worker runs to its end in the task's own thread;
elsewhere the builder waits while imports run in its process (and QUIET_S after), so a long
import is built at its end, not once per file. Each round holds the store's write
lock only for short transactions: reading changed document versions (at most READ_SLICE per
transaction) and swapping the derived rows in. The groups are derived from the book's own stored
sources on ONE read snapshot, holding no lock; the swap happens only if the sources did not move
meanwhile. Reads (`current`, `book`) use a read-only connection of their own (the store's: closed
with it) and never wait behind a writer; a book missing or behind reads as empty (as if off). A
full replay clears the derived rows and the stamp (`reset`) in its own transaction; incremental and
full give the same rows (tests/test_e2_name_book.py). A redaction or a forget clears the derived
rows and the document's sources IN THE SAME TRANSACTION (`scrub_documents` -> `forget_docs`), so
a join whose only support was that document is gone before any read. Lazily created tables
(CREATE IF NOT EXISTS, like tabular/project.py): an older engine opening the file never reads them.

Switch: CG_NAME_BOOK=off turns every READ use off (tables, sql, grep, figures, search); the book
itself is still kept.
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import os
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import identity

VERSION = 3
SAME = "same"
CANDIDATE = "candidate"
KIND_SAME = "names_same"
KIND_DIFFERENT = "names_different"
KINDS = (KIND_SAME, KIND_DIFFERENT)
MAX_COL_VALUES = 2000            # distinct cells read per column
MAX_GROUP = 40                   # a group larger than this from statements alone is a chain gone wrong
BUCKET_CAP = 12                  # candidate buckets (a first word shared by more groups is common)
MAX_FORM = 200                   # characters of a surface a correction may name
MAX_PENDING = 50
MAX_BUCKET = 200          # a first word or surname shared by more names than this proposes nothing
STATEMENT_RULES = ("defined", "legend", "code", "renamed")
AUTO_RULES = ("case_space", "hyphen_space", "last_first") + STATEMENT_RULES
CANDIDATE_RULES = ("legal_form", "ambiguous_legal_form", "joined_spaced", "possessive",
                   "punctuation", "digits", "diacritics", "hyphen_space", "type_mismatch",
                   "ambiguous_term", "defined_elsewhere", "letter_case", "trailing_stop",
                   "compatibility", "bridge", "abbreviation", "initials", "first_word",
                   "near_spelling")
NOTE_CANDIDATES = ("legal_form", "ambiguous_legal_form")     # the only candidates a table note names
# what an AI app is told (cg.names, the tool texts): kept equal to the rules above
RULES_SAME = ("one written name up to spacing, quote and dash style and full-width letters; "
              "letter case, unless a short all-capitals word is written otherwise in the other "
              "(\"Fern LED\" / \"Fern Led\") and neither is all capitals; a hyphen for a space "
              "between the same words when both are the same kind of name (company, person, or "
              "one column) and no digit is involved; Last, First for two person names; a "
              "document that defines a term as one full name, when that term appears in no other "
              "document, table or entity; a person's correction. A person and a company never "
              "join automatically, and no chain of these joins two forms that are not the same "
              "as each other.")
RULES_CANDIDATES = ("a legal form added or dropped, joined versus spaced words, a possessive, "
                    "punctuation inside a word, a trailing full stop, a different number or a "
                    "super- or subscript, accents, letter case around a short capitals word, a "
                    "defined term used elsewhere, an abbreviation, initials, a shared first word, "
                    "a near spelling, a term two names claim, a form that would join two forms "
                    "that are not the same as each other: NEVER joined; decide from the "
                    "documents")

ORG_WORDS = frozenset("""
holdings holding group groups systems system partners works labs lab logistics networks network
software technologies technology tech solutions services capital bank consulting industries
ventures investments trust foundation institute associates company corporation enterprises
international global media energy pharma foods motors insurance finance financial properties
realty healthcare analytics digital studios studio manufacturing engineering consultants
""".split())
_COMMON_FIRST = frozenset("""
the new north south east west central first second national general united american british
global international data project system systems service services group annual
""".split())

DDL = (
    "CREATE TABLE IF NOT EXISTS name_src (doc_id TEXT NOT NULL, origin TEXT NOT NULL, "
    " col TEXT NOT NULL, surface TEXT NOT NULL, locator TEXT, "
    " PRIMARY KEY (doc_id, origin, col, surface))",
    "CREATE TABLE IF NOT EXISTS name_col (doc_id TEXT NOT NULL, col TEXT NOT NULL, kind TEXT, "
    " PRIMARY KEY (doc_id, col))",
    "CREATE TABLE IF NOT EXISTS name_link (doc_id TEXT NOT NULL, name TEXT NOT NULL, "
    " term TEXT NOT NULL, rule TEXT NOT NULL, at INTEGER, locator TEXT)",
    "CREATE INDEX IF NOT EXISTS name_link_doc ON name_link (doc_id)",
    "CREATE TABLE IF NOT EXISTS name_src_meta (doc_id TEXT PRIMARY KEY, fp TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS name_book (fold_key TEXT NOT NULL, group_id TEXT NOT NULL, "
    " surface TEXT NOT NULL, rule TEXT NOT NULL, doc_id TEXT, locator TEXT, entity_id TEXT, "
    " status TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS name_book_group ON name_book (group_id)",
    "CREATE INDEX IF NOT EXISTS name_book_surface ON name_book (surface)",
    "CREATE TABLE IF NOT EXISTS name_book_meta (k TEXT PRIMARY KEY, v TEXT)",
)
TABLES = ("name_src", "name_col", "name_link", "name_src_meta", "name_book", "name_book_meta")

_LOCK = threading.Lock()
_DERIVES = [0]                  # derive runs in this process (tests count them)


def enabled() -> bool:
    return (os.getenv("CG_NAME_BOOK") or "on").strip().lower() not in ("0", "off", "false", "no")


# ── pure folds ─────────────────────────────────────────────────────────────────────────────────

_TYPO = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
                       "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
                       "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
                       "―": "-", "−": "-"})


def _fold_char(ch: str) -> str:
    """Round 3: the only compatibility folds that keep a character's identity - full / half width
    forms and ligatures. A super- or subscript, a fraction, a circled or other compatibility form
    stays as written (two names differing by one are a `compatibility` candidate)."""
    d = unicodedata.decomposition(ch)
    if d.startswith("<wide>") or d.startswith("<narrow>") or \
            (d.startswith("<compat>") and "LIGATURE" in unicodedata.name(ch, "")):
        return unicodedata.normalize("NFKC", ch)
    return ch


def node(s: Any) -> str:
    """The written NODE (round 3), case kept: composed (NFC), width forms and ligatures folded, runs
    of whitespace collapsed, typographic variants of one mark unified (curly / straight quotes,
    hyphen / en or em dash). A trailing full stop is KEPT (a candidate: "Fern Led." / "Fern LED")."""
    t = unicodedata.normalize("NFC", str(s or ""))
    if not t.isascii():
        t = "".join(_fold_char(c) for c in t)
    return " ".join(t.translate(_TYPO).split())


def norm(s: Any) -> str:
    """The node, letter case ignored: what a plain text equality in a table already treats as one."""
    return node(s).casefold()


_LEGAL_TOKENS = frozenset(t for form in identity._LEGAL for t in form)


def _short_caps(t: str) -> bool:
    letters = [c for c in t if c.isalpha()]
    return 2 <= len(letters) <= 5 and t.isupper() and \
        "".join(letters).casefold() not in _LEGAL_TOKENS


def case_ok(a: str, b: str) -> bool:
    """Letter case joins two written forms (equal but for case) - the exact rule (round 3):
      * yes when one whole string is entirely upper case ("LARCH HOLDINGS LTD" / "Larch Holdings
        Ltd", "SAGE" / "Sage");
      * otherwise no when, at some word, one form has a short all-capitals word (2-5 letters, not a
        legal form such as LTD) and the other does not write it the same ("Fern LED" / "Fern Led");
      * otherwise yes ("larch holdings" / "Larch Holdings")."""
    a, b = node(a), node(b)
    if a == b:
        return True
    if a.isupper() or b.isupper():
        return True
    ta, tb = a.replace("-", " ").split(), b.replace("-", " ").split()
    if len(ta) != len(tb):
        return False
    return not any(x != y and (_short_caps(x) or _short_caps(y)) for x, y in zip(ta, tb))


def hs_key(s: Any) -> str:
    """norm with a hyphen read as a space ("Fern-Ledger" = "Fern Ledger")."""
    return " ".join(norm(s).replace("-", " ").split())


def _undiac(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def loose_key(s: Any) -> str:
    """The bucket for spelling CANDIDATES: identity tokens joined, diacritics dropped (round 1's
    automatic spelling key; now it only proposes)."""
    return "".join(t.casefold() for t in identity._tokens(_undiac(shown(s))))


def spelling_label(a: str, b: str) -> str:
    """Why two different nodes with one loose key MAY be the same: the candidate's rule."""
    na, nb = norm(a), norm(b)
    if na == nb:
        return "letter_case"               # "Fern LED" / "Fern Led" (see case_ok)
    if unicodedata.normalize("NFKC", na).casefold() == unicodedata.normalize("NFKC", nb).casefold():
        return "compatibility"             # "Tower 1²" / "Tower 12"
    if any(c.isdigit() for c in na + nb):
        return "digits"                    # "Tower 1-2" / "Tower 12"
    if hs_key(na) == hs_key(nb):
        return "hyphen_space"              # automatic only with the same type evidence
    if na.rstrip(".").rstrip() == nb.rstrip(".").rstrip():
        return "trailing_stop"             # "Fern Led." / "Fern Led"
    if _undiac(na) == _undiac(nb):
        return "diacritics"
    if re.sub(r"'s?\b", "", na) == re.sub(r"'s?\b", "", nb) and ("'" in na + nb):
        return "possessive"
    if na.replace(" ", "").replace("-", "") == nb.replace(" ", "").replace("-", ""):
        return "joined_spaced"             # "Ash Ford" / "Ashford"
    return "punctuation"


def shown(s: Any) -> str:
    """A surface as stored: composed, width forms and ligatures folded, spacing collapsed, case
    and every other character kept (round 3: no wider compatibility folding)."""
    t = unicodedata.normalize("NFC", str(s or ""))
    if not t.isascii():
        t = "".join(_fold_char(c) for c in t)
    return " ".join(t.split())


def exact_key(s: str) -> str:
    """Punctuation, hyphen, space and joined forms ignored: identity.py's tokens, joined."""
    return "".join(t.casefold() for t in identity._tokens(s))


def split(s: str) -> Tuple[str, Tuple[str, ...]]:
    """(core key, legal form) with identity.split_legal's rules (short forms only in capitals)."""
    core, legal = identity.split_legal(s)
    return "".join(t.casefold() for t in core), legal


def _letters(k: str) -> int:
    return sum(1 for c in k if c.isalpha())


def looks_name(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    s = shown(v)
    if not s or len(s) > 60 or len(s.split()) > 8:
        return False
    if not s[0].isalpha() or not s[0].isupper():
        return False
    digits = sum(1 for c in s if c.isdigit())
    if digits * 4 > len(s):
        return False
    return _letters(exact_key(s)) >= 3


def org_evidence(s: str) -> bool:
    if split(s)[1]:
        return True
    return any(t.casefold() in ORG_WORDS for t in identity._tokens(s))


_PWORD = re.compile(r"^[A-Z][a-z'’\-]+$")
_INITIAL = re.compile(r"^[A-Z]\.?$")


def person_shaped(s: str) -> bool:
    s = shown(s)
    if s.count(",") == 1:
        last, first = (p.strip() for p in s.split(","))
        parts = last.split() + first.split()
        return 2 <= len(parts) <= 4 and all(_PWORD.match(p) or _INITIAL.match(p) for p in parts)
    parts = s.split()
    if not 2 <= len(parts) <= 3:
        return False
    return all(_PWORD.match(p) or _INITIAL.match(p) for p in parts) and bool(_PWORD.match(parts[-1]))


def last_first(s: str) -> Optional[str]:
    """"Quill, Maren" -> "Maren Quill" (the node, case kept) when the store's person fold reorders
    it, else None."""
    from .backends.log_base import LogStoreBase
    n = node(s)
    if n.count(",") != 1:
        return None
    if LogStoreBase._fold_personal_name(n.casefold()) == n.casefold():
        return None
    last, first_ = (p.strip() for p in n.split(","))
    if not last or not first_:
        return None
    return node(f"{first_} {last}")


# ── reading one document ─────────────────────────────────────────────────────────────────────

def ensure_schema(conn) -> None:
    for ddl in DDL:
        conn.execute(ddl)


# A column's HEADER can only narrow what its cells say: a vendor column is organisation-plausible and
# never a person column; a system or site column is neither (its two-word names look like people).
ORG_HEADERS = frozenset("vendor vendors supplier suppliers company companies counterparty customer "
                        "customers client clients firm provider contractor lessor landlord".split())
THING_HEADERS = frozenset("system systems application applications app apps product products platform "
                          "tool tools module modules site sites location locations project service "
                          "services asset assets".split())


def _header_kind(header: Optional[str]) -> str:
    words = set(re.findall(r"[a-z]+", str(header or "").lower()))
    if words & ORG_HEADERS:
        return "org"
    if words & THING_HEADERS:
        return "thing"
    return ""


def _column_kind(values: Sequence[str], header: Optional[str] = None) -> str:
    """"org" | "person" | "name" | "" for a column's distinct text cells (and its header).

    Only cells that look like names count. "org": MORE than half of them show organisation evidence
    (a legal form or an organisation word), or the header names organisations (vendor, supplier,
    company, ...). "person": NO cell shows organisation evidence, MORE than half are person-shaped
    ("Maren Quill", "Quill, Maren", "M. Quill"), and the header does not name organisations or
    things (system, product, site, ...). Otherwise "name": neither fold applies."""
    names = [v for v in values if looks_name(v)]
    if not names:
        return ""
    hk = _header_kind(header)
    org = sum(1 for v in names if org_evidence(v))
    if org * 2 > len(names) or hk == "org":
        return "org"
    if hk == "thing":
        return "name"
    if org == 0 and sum(1 for v in names if person_shaped(v)) * 2 > len(names):
        return "person"
    return "name"


def _cells(conn, doc_id: str) -> Tuple[List[Tuple[str, str, str]], List[Tuple[str, str]]]:
    """([(col, surface, locator)], [(col, kind)]) for the name-like TEXT columns of a document."""
    from .tabular import project as TP
    src: List[Tuple[str, str, str]] = []
    cols: List[Tuple[str, str]] = []
    for t in TP.catalog(conn, doc_id):
        name = t["sql_name"]
        try:
            rows_of = TP.source_rows(conn, name)
            letters = TP.source_cols(conn, name)
        except Exception:  # noqa: BLE001 - a table without provenance is cited by its name
            rows_of, letters = {}, {}
        for c in t.get("columns") or []:
            if c.get("type") != "TEXT":
                continue
            try:
                got = conn.execute(
                    f'SELECT "{c["name"]}", MIN("_row") FROM "{name}" WHERE "{c["name"]}" IS NOT NULL '
                    f'AND ("_kind" IS NULL OR "_kind" != \'section\') GROUP BY "{c["name"]}" '
                    f'ORDER BY MIN("_row") LIMIT {MAX_COL_VALUES}').fetchall()
            except sqlite3.Error:
                continue
            vals = [(shown(v), r) for v, r in got if isinstance(v, str) and shown(v)]
            if not vals:
                continue
            named = [v for v, _r in vals if looks_name(v)]
            if len(named) * 2 < len(vals):
                continue
            key = f"{name}.{c['name']}"
            cols.append((key, _column_kind([v for v, _r in vals], c.get("name"))))
            seen: Set[str] = set()
            for v, r in vals:
                if not looks_name(v) or v in seen:
                    continue
                seen.add(v)
                L, sr = letters.get(c["name"]), rows_of.get(int(r)) if r is not None else None
                if t.get("sheet") and L and sr and not str(L).isdigit():
                    loc = f"{t['sheet']}!{L}{sr}"
                elif t.get("sheet"):
                    loc = f"{t['sheet']} row {sr or r}"
                else:
                    loc = f"table \"{str(t.get('title') or name)[:60]}\" row {r}"
                src.append((key, v, loc))
    return src, cols


def _statements(doc_id: str, source: Optional[str], text: str) -> List[Tuple[str, str, str, int, str]]:
    from . import glossary
    from . import locators
    out = []
    for name, term, rule, _d, at in glossary.statements(text or "", doc_id):
        at = int(at or 0)
        try:
            loc = locators.locator(source, text=text, char_start=at)
        except Exception:  # noqa: BLE001
            loc = None
        out.append((shown(name), shown(term), rule, at, loc or f"chars {at}"))
    return out


def _doc_fps(conn) -> Dict[str, Tuple[str, Optional[str]]]:
    """{doc_id: (fingerprint, source)}: the current version and the document's tables."""
    out: Dict[str, Tuple[str, Optional[str]]] = {}
    vers = {r[0]: r[1] for r in conn.execute(
        "SELECT v.doc_id, v.content_sha256 FROM document_version v JOIN (SELECT doc_id, "
        "MAX(ordinal) AS o FROM document_version GROUP BY doc_id) m ON m.doc_id = v.doc_id "
        "AND m.o = v.ordinal").fetchall()}
    tabs: Dict[str, List[str]] = {}
    try:
        for r in conn.execute("SELECT doc_id, sql_name, document_version_id, row_count, columns "
                              "FROM table_catalog ORDER BY doc_id, sql_name"):
            tabs.setdefault(r[0], []).append(
                f"{r[1]}:{r[2]}:{r[3]}:{hashlib.sha1(str(r[4]).encode()).hexdigest()[:8]}")
    except sqlite3.Error:
        pass
    for doc_id, source, n in conn.execute("SELECT doc_id, source, length(text) FROM document"):
        base = vers.get(doc_id) or f"len{n}"
        # VERSION: a change to how a document is read (cell typing, statements) re-reads every one
        out[doc_id] = (hashlib.sha1((f"v{VERSION}|" + base + "|" + "|".join(tabs.get(doc_id, [])))
                                    .encode())
                       .hexdigest(), source)
    return out


def _read_doc(store, conn, doc_id: str, source: Optional[str]) -> None:
    store.__dict__["_namebook_docs_read"] = store.__dict__.get("_namebook_docs_read", 0) + 1
    row = conn.execute("SELECT text FROM document WHERE doc_id = ?", (doc_id,)).fetchone()
    text = row[0] if row else ""
    for t in ("name_src", "name_col", "name_link"):
        conn.execute(f"DELETE FROM {t} WHERE doc_id = ?", (doc_id,))
    cells, cols = _cells(conn, doc_id)
    conn.executemany("INSERT OR IGNORE INTO name_src VALUES (?,?,?,?,?)",
                     [(doc_id, "cell", c, s, loc) for c, s, loc in cells])
    conn.executemany("INSERT OR REPLACE INTO name_col VALUES (?,?,?)",
                     [(doc_id, c, k) for c, k in cols])
    links = _statements(doc_id, source, text)
    conn.executemany("INSERT INTO name_link VALUES (?,?,?,?,?,?)",
                     [(doc_id, a, b, rule, at, loc) for a, b, rule, at, loc in links])
    rows = []
    for a, b, _rule, _at, loc in links:
        rows += [(doc_id, "text", "", a, loc), (doc_id, "text", "", b, loc)]
    conn.executemany("INSERT OR IGNORE INTO name_src VALUES (?,?,?,?,?)", rows)


# ── corrections (events) ─────────────────────────────────────────────────────────────────────

def _validate(store, entity_type, entity_key, p) -> None:
    if not isinstance(p.get("actor"), str) or not p["actor"].strip():
        raise ValueError("a names_same / names_different event needs payload.actor")
    if "undo" in p:
        if isinstance(p["undo"], bool) or not isinstance(p["undo"], int):
            raise ValueError("payload.undo must be the event id it undoes")
        return
    for k in ("a", "b"):
        v = p.get(k)
        if not isinstance(v, str) or not v.strip() or len(v) > MAX_FORM:
            raise ValueError(f"payload.{k} must be a name of 1..{MAX_FORM} characters")
    if node(p["a"]) == node(p["b"]):
        raise ValueError("the two names are one written name once spacing is ignored")
    if "proposal" in p and (isinstance(p["proposal"], bool) or not isinstance(p["proposal"], int)):
        raise ValueError("payload.proposal must be the proposal's event id")


def _register() -> None:
    from .backends.kinds import KIND_REGISTRY, KindHandler, register
    for k in KINDS:
        if k not in KIND_REGISTRY:
            register(KindHandler(k, _validate, is_marker=False, forces_full_replay=False,
                                 materializes=False))


_register()


def _events(conn) -> List[Dict[str, Any]]:
    out = []
    for eid, kind, pl in conn.execute(
            "SELECT event_id, kind, payload FROM event_log WHERE kind IN (?, ?) ORDER BY event_id",
            KINDS).fetchall():
        try:
            p = json.loads(pl) if isinstance(pl, str) else dict(pl)
        except (ValueError, TypeError):
            continue
        if isinstance(p, dict):
            p = dict(p)
            p["event_id"], p["_kind"] = int(eid), kind
            out.append(p)
    return out


def fold_corrections(events: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """{active: {pair: (kind, event)}, pending: [proposal events], undone: set} — replayed in log
    order. The latest correction of a pair (same or different) is the one in force; an undo removes
    an event (a correction, or a proposal, which is then declined)."""
    undone = {int(e["undo"]) for e in events if "undo" in e}
    answered = {int(e["proposal"]) for e in events if "proposal" in e and e["event_id"] not in undone}
    active: Dict[frozenset, Tuple[str, Dict[str, Any]]] = {}
    pending = []
    for e in events:
        if "undo" in e or e["event_id"] in undone:
            continue
        pair = frozenset((node(e["a"]), node(e["b"])))
        if e.get("proposed"):
            if e["event_id"] not in answered:
                pending.append(e)
            continue
        active[pair] = (e["_kind"], e)
    return {"active": active, "pending": pending, "undone": undone}


# ── deriving the book ────────────────────────────────────────────────────────────────────────

class _DSU:
    def __init__(self):
        self.up: Dict[str, str] = {}
        self.members: Dict[str, List[str]] = {}
        self.cannot: Dict[str, Set[str]] = {}
        self.types: Dict[str, Set[str]] = {}         # root -> {"org", "person"} evidence

    def add(self, x: str) -> None:
        if x not in self.up:
            self.up[x] = x
            self.members[x] = [x]
            self.cannot.setdefault(x, set())

    def find(self, x: str) -> str:
        while self.up[x] != x:
            self.up[x] = self.up[self.up[x]]
            x = self.up[x]
        return x

    def forbid(self, a: str, b: str) -> None:
        self.cannot.setdefault(a, set()).add(b)
        self.cannot.setdefault(b, set()).add(a)

    def join(self, a: str, b: str) -> bool:
        """Join unless the two groups hold a pair that must stay apart. True = joined (or already)."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        ma, mb = self.members[ra], self.members[rb]
        small, big = (ma, mb) if len(ma) <= len(mb) else (mb, ma)
        bigset = set(big)
        for x in small:
            if self.cannot.get(x, set()) & bigset:
                return False
        if len(ma) < len(mb):
            ra, rb = rb, ra
        self.up[rb] = ra
        self.members[ra] = self.members[ra] + self.members.pop(rb)
        self.types[ra] = self.types.get(ra, set()) | self.types.pop(rb, set())
        return True


def _entities(conn) -> List[Tuple[str, str, str, str]]:
    """[(entity_id, entity_type, surface, how)] for every entity name and alias."""
    out = []
    try:
        rows = conn.execute("SELECT entity_id, entity_type, properties FROM entity "
                            "ORDER BY entity_id").fetchall()
    except sqlite3.Error:
        return out
    for eid, et, props in rows:
        try:
            p = json.loads(props) if isinstance(props, str) else (props or {})
        except ValueError:
            p = {}
        nm = p.get("name")
        if isinstance(nm, str) and nm.strip():
            out.append((eid, et, shown(nm), "name"))
        for k in identity.ALIAS_PROPS:
            v = p.get(k)
            if isinstance(v, str) and v.strip():
                out.append((eid, et, shown(v), k))
    try:
        for et, sid, eid in conn.execute("SELECT entity_type, source_id, entity_id FROM "
                                         "entity_identifier WHERE source = 'alias' "
                                         "ORDER BY entity_type, source_id").fetchall():
            out.append((eid, et, shown(sid), "alias"))
    except sqlite3.Error:
        pass
    return out


def _abbrev(short: str, long: str) -> bool:
    """"hldgs" abbreviates "holdings"; "led" abbreviates "ledger" (first letter equal, letters in order)."""
    s, l = short.casefold().rstrip("."), long.casefold()
    if not s or len(s) >= len(l) or s[0] != l[0]:
        return False
    i = 0
    for ch in l:
        if i < len(s) and ch == s[i]:
            i += 1
    return i == len(s)


def _abbrev_pair(a: List[str], b: List[str]) -> bool:
    if len(a) != len(b) or len(a) < 2 or a[0].casefold() != b[0].casefold():
        return False
    shorter = False
    for x, y in zip(a[1:], b[1:]):
        if x.casefold() == y.casefold():
            continue
        if _abbrev(x, y) or _abbrev(y, x):
            shorter = True
            continue
        return False
    return shorter


def _acronym(code: str, words: List[str]) -> bool:
    w = [t for t in words if t.casefold() not in ("of", "and", "the", "for", "&")]
    return 2 <= len(code) <= 6 and code.isupper() and len(w) >= 2 and \
        code.casefold() == "".join(t[0].casefold() for t in w)


def derive(conn) -> List[Tuple]:
    """Every row of the book, deterministically, from the stored sources, the entities and the
    corrections. Pure in its inputs (no document is read; any read-only connection will do)."""
    _DERIVES[0] += 1
    occ: Dict[str, List[Dict[str, Any]]] = {}        # node -> occurrences
    col_kind = {(d, c): k for d, c, k in conn.execute("SELECT doc_id, col, kind FROM name_col")}
    for doc_id, origin, col, surface, loc in conn.execute(
            "SELECT doc_id, origin, col, surface, locator FROM name_src "
            "ORDER BY doc_id, origin, col, surface"):
        k = col_kind.get((doc_id, col), "") if origin == "cell" else ""
        occ.setdefault(node(surface), []).append(
            {"surface": surface, "doc_id": doc_id, "locator": loc, "entity_id": None,
             "org": k == "org", "person": k == "person", "typed": bool(k),
             "col": col if origin == "cell" else None})
    org_cores: Set[str] = set()
    for eid, et, surface, _how in _entities(conn):
        n = node(surface)
        if not n:
            continue
        org = et in identity.ORG_TYPES
        if org:
            org_cores.add(split(surface)[0])
        occ.setdefault(n, []).append({"surface": surface, "doc_id": None, "locator": None,
                                      "entity_id": eid, "org": org, "person": et == "person", "typed": True})
    nodes = sorted(occ)
    first = {n: occ[n][0]["surface"] for n in nodes}
    for n in nodes:                                 # a display spelling per node: most frequent
        counts: Dict[str, int] = {}
        for o in occ[n]:
            counts[o["surface"]] = counts.get(o["surface"], 0) + 1
        first[n] = identity.canonical_choice(sorted(counts.items()))
    by_core: Dict[str, List[str]] = {}
    legal_of: Dict[str, Tuple[str, ...]] = {}
    for n in nodes:
        core, legal = split(first[n])
        legal_of[n] = legal
        if _letters(core) >= 3:
            by_core.setdefault(core, []).append(n)
    dsu = _DSU()
    # a node's TYPE evidence: an organisation column or entity, or a legal form in the name itself
    # (round 3: whatever the origin, so a statement's firm is an organisation); a person column or
    # entity
    org_n = {n: any(o["org"] for o in occ[n]) or bool(legal_of[n]) for n in nodes}
    per_n = {n: any(o["person"] for o in occ[n]) for n in nodes}
    cols_n = {n: {(o["doc_id"], o["col"]) for o in occ[n] if o.get("col")} for n in nodes}
    for n in nodes:
        dsu.add(n)
        dsu.types[n] = ({"org"} if org_n[n] else set()) | ({"person"} if per_n[n] else set())
    edges: List[Tuple[int, str, str, str]] = []      # (priority, rule, a, b)

    _poll()
    # corrections, in force
    fc = fold_corrections(_events(conn))
    for pair, (kind, _e) in sorted(fc["active"].items(), key=lambda kv: kv[1][1]["event_id"]):
        a, b = sorted(pair)
        if a not in occ or b not in occ:
            continue                                  # inert: a surface no source holds now
        if kind == KIND_DIFFERENT:
            dsu.forbid(a, b)
    legal_apart: List[Tuple[str, str]] = []           # two legal forms: never joined automatically
    candidates: List[Tuple[str, str, str]] = []      # (rule, node, node)
    for core, ns in by_core.items():
        forms = sorted({legal_of[n] for n in ns} - {()})
        if len(forms) > 1:
            for x in ns:
                for y in ns:
                    if x < y and legal_of[x] and legal_of[y] and legal_of[x] != legal_of[y]:
                        legal_apart.append((x, y))     # round 4: a person's names_same may join them
    for pair, (kind, e) in sorted(fc["active"].items(), key=lambda kv: kv[1][1]["event_id"]):
        a, b = sorted(pair)
        if kind == KIND_SAME and a in occ and b in occ:
            edges.append((0, "names_same", a, b))
    # letter case (round 3: case_ok's exact rule), then a hyphen versus a space between the SAME
    # tokens: automatic only with the same type evidence (both organisation, both person, or both
    # untyped in one column), no digit anywhere and letter case allowed by case_ok
    by_hs: Dict[str, List[str]] = {}
    for n in nodes:
        by_hs.setdefault(hs_key(n), []).append(n)
    for k, ns in sorted(by_hs.items()):
        if len(ns) < 2 or len(ns) > MAX_BUCKET:
            continue
        digit = any(c.isdigit() for c in k)
        for i, x in enumerate(ns):
            for y in ns[i + 1:]:
                if norm(x) == norm(y):
                    if case_ok(x, y):
                        edges.append((1, "case_space", x, y))
                    else:
                        candidates.append(("letter_case", x, y))
                    continue
                same_type = (org_n[x], per_n[x]) == (org_n[y], per_n[y]) and \
                    (org_n[x] or per_n[x] or bool(cols_n[x] & cols_n[y]))
                if digit:
                    candidates.append(("digits", x, y))
                elif same_type and case_ok(x, y):
                    edges.append((1, "hyphen_space", x, y))
                else:
                    candidates.append(("hyphen_space", x, y))
    # every other spelling difference (joined / spaced, possessive, punctuation inside a token,
    # digits, a compatibility character, a trailing full stop, diacritics) is a CANDIDATE
    by_loose: Dict[str, List[str]] = {}
    for n in nodes:
        k = loose_key(first[n])
        if _letters(k) >= 3:
            by_loose.setdefault(k, []).append(n)
    for k, ns in sorted(by_loose.items()):
        if len(ns) < 2 or len(ns) > MAX_BUCKET:
            continue
        for i, x in enumerate(ns):
            for y in ns[i + 1:]:
                if hs_key(x) != hs_key(y):
                    candidates.append((spelling_label(first[x], first[y]), x, y))
    # legal form added or dropped
    for core, ns in sorted(by_core.items()):
        forms = sorted({legal_of[n] for n in ns} - {()})
        bare = [n for n in ns if not legal_of[n]]
        if not forms or not bare:
            continue
        for b in bare:
            org = org_n[b] or core in org_cores
            if not org:
                continue
            # e2 STOP (round 1): a CANDIDATE, not a join. With one legal form in sight, "Larch
            # Holdings" / "Larch Holdings Inc" cannot be told from the same company with its
            # suffix dropped. A statement in a document or a person's names_same joins them.
            rule = "legal_form" if len(forms) == 1 else "ambiguous_legal_form"
            for x in ns:
                if legal_of[x]:
                    candidates.append((rule, b, x))
    # Last, First: BOTH sides person-typed (a person column or a person entity), and the
    # reordered tokens equal the other side's exactly (letter case by case_ok)
    by_norm_n: Dict[str, List[str]] = {}
    for n in nodes:
        by_norm_n.setdefault(norm(n), []).append(n)
    for n in nodes:
        if not per_n[n] or org_n[n]:
            continue
        lf = last_first(first[n])
        if not lf:
            continue
        for m in by_norm_n.get(norm(lf), []):
            if m != n and per_n[m] and not org_n[m] and case_ok(lf, m):
                edges.append((3, "last_first", m, n))
    # statements: the glossary's own settling, then the FULL names (legal form included) that
    # claim a term: a term two different full names claim joins neither (a candidate of both).
    # Round 3: a defined term's scope is its document. It joins only when the term (in any
    # spelling one hyphen-space key covers) occurs in no other document, table cell or entity;
    # otherwise it is a `defined_elsewhere` candidate.
    from . import glossary
    claims = glossary._Names()
    claimants: Dict[str, Set[str]] = {}
    defined_in: Dict[str, Set[str]] = {}
    for doc_id, a, b, rule, at, loc in conn.execute(
            "SELECT doc_id, name, term, rule, at, locator FROM name_link "
            "ORDER BY doc_id, at, name, term, rule"):
        claims.claim(a, b, rule, doc_id, at)
        claimants.setdefault(norm(b), set()).add(norm(a))
        defined_in.setdefault(hs_key(b), set()).add(doc_id)
    for a, b, rule, _doc, _at in claims.accepted():
        na, nb = node(a), node(b)
        if na not in occ or nb not in occ or na == nb:
            continue
        if len(claimants.get(norm(nb), set()) | claimants.get(norm(na), set())) > 1:
            for c in sorted(m for x in claimants.get(norm(nb), set()) | claimants.get(norm(na), set())
                            for m in by_norm_n.get(x, [])):
                if c not in (na, nb):
                    candidates.append(("ambiguous_term", c, nb))
            candidates.append(("ambiguous_term", na, nb))
            continue
        scope = defined_in.get(hs_key(nb), set())
        elsewhere = any(o["doc_id"] not in scope for m in by_hs.get(hs_key(nb), [nb])
                        for o in occ[m])
        if elsewhere:
            candidates.append(("defined_elsewhere", na, nb))
            for m in by_hs.get(hs_key(nb), []):
                if m != nb:
                    candidates.append(("defined_elsewhere", na, m))
            continue
        edges.append((4, rule, na, nb))
    _poll()
    # union, person first, then string identity, then statements; names_different always holds;
    # a person-typed and an organisation-typed group never join automatically
    # Round 4 (review 3 MEDIUM-2): an automatic join is never transitive through a form that is
    # compatible with two forms that are not compatible with each other. Two forms a rule looked
    # at and refused (a spelling candidate: letter case, hyphen, digits, ...) must not end in one
    # group through any chain of automatic rules; the forms that bridge them join neither (a
    # `bridge` candidate of both). A person's names_same is not held back by this.
    soft: Dict[str, Set[str]] = {}
    direct = {frozenset((a, b)) for _p, _r, a, b in edges}     # a rule joins them as they are
    # round 5 (review 4 MEDIUM-3): a person's names_same between two legal forms joins the two
    # (core, legal form) classes as wholes - their pairs are not held apart - and the forms the
    # person named are never bridges, so neither side loses its own variants
    def _cls(n):
        return (split(first[n])[0], legal_of[n])
    person_same = [(a, b) for _p, r, a, b in edges if r == "names_same"]
    joined_cls = {frozenset((_cls(a), _cls(b))) for a, b in person_same}
    keep = {x for pair in person_same for x in pair}
    for x, y in legal_apart:
        if frozenset((_cls(x), _cls(y))) in joined_cls:
            continue
        soft.setdefault(x, set()).add(y)
        soft.setdefault(y, set()).add(x)
    for rule, x, y in candidates:
        if rule in _REFUSED_SPELLINGS and frozenset((x, y)) not in direct:
            soft.setdefault(x, set()).add(y)
            soft.setdefault(y, set()).add(x)
    base = dsu
    bridges: Set[str] = set()
    while True:
        dsu = copy.deepcopy(base)
        _poll()
        used: Dict[str, List[Tuple[str, str]]] = {}
        refused: List[Tuple[str, str, List[Tuple[str, str]]]] = []
        mismatched: List[Tuple[str, str, str]] = []
        for _p, rule, a, b in sorted(edges):
            auto = rule != "names_same"
            if auto and (a in bridges or b in bridges):
                continue
            ra, rb = dsu.find(a), dsu.find(b)
            if ra == rb:
                continue
            if rule in STATEMENT_RULES and len(dsu.members[ra]) + len(dsu.members[rb]) > MAX_GROUP:
                continue
            if auto and dsu.types[ra] | dsu.types[rb] >= {"org", "person"}:
                mismatched.append(("type_mismatch", a, b))
                continue
            if auto and soft:
                clash = _soft_clash(dsu.members[ra], dsu.members[rb], soft)
                if clash:
                    refused.append((a, b, clash))
                    continue
            if dsu.join(a, b):
                used.setdefault(a, []).append((b, rule))
                used.setdefault(b, []).append((a, rule))
        new: Set[str] = set()
        strong: Set[str] = set()                   # a form with a rule to BOTH of a refused pair
        for a, b, clash in refused:
            involved = {u for pair in clash for u in pair}
            for p in (a, b):
                if p in involved or p in keep:
                    continue
                new.add(p)
                if any(frozenset((p, u)) in direct and frozenset((p, v)) in direct
                       for u, v in clash):
                    strong.add(p)
        if strong - bridges:
            new = strong                           # the direct bridges first, then look again
        if not new - bridges:
            break
        bridges |= new
    candidates += mismatched
    for _p, rule, a, b in edges:
        if rule != "names_same" and (a in bridges or b in bridges):
            candidates.append(("bridge", a, b))
    for a, b, _clash in refused:
        candidates.append(("bridge", a, b))
    groups: Dict[str, List[str]] = {}
    for n in nodes:
        groups.setdefault(dsu.find(n), []).append(n)
    gid_of: Dict[str, str] = {}
    head_of: Dict[str, str] = {}
    rule_of: Dict[str, str] = {}
    for root, ns in groups.items():
        ns = sorted(ns)
        gid = "ng" + hashlib.sha1("\x1f".join(ns).encode("utf-8")).hexdigest()[:14]
        counts = {n: len(occ[n]) for n in ns}
        head = sorted(ns, key=lambda n: (-counts[n], bool(legal_of[n]), first[n].isupper(),
                                         -len(first[n]), first[n]))[0]
        for n in ns:
            gid_of[n] = gid
            head_of[n] = head
        rule_of[head] = "seen"
        todo = [head]
        while todo:                                  # how each node reached the head
            x = todo.pop(0)
            for y, rule in sorted(used.get(x, [])):
                if y not in rule_of:
                    rule_of[y] = rule
                    todo.append(y)
    rows: List[Tuple] = []
    for n in nodes:
        head_surface = first[head_of[n]]
        for o in occ[n]:
            rule = rule_of.get(n, "seen")
            if n == head_of[n] and o["surface"] != head_surface:
                rule = "case_space"
            elif rule == "seen" and o["surface"] != head_surface:
                rule = "case_space"
            rows.append((split(o["surface"])[0] or exact_key(o["surface"]), gid_of[n], o["surface"],
                         rule, o["doc_id"], o["locator"], o["entity_id"], SAME))
    _poll()
    # candidates between groups (never joined)
    rows += _candidate_rows(nodes, first, occ, gid_of, legal_of, candidates, dsu)
    rows = sorted(set(rows), key=lambda r: tuple("" if x is None else str(x) for x in r))
    return rows


_REFUSED_SPELLINGS = frozenset(("letter_case", "hyphen_space", "digits", "compatibility",
                                "trailing_stop", "diacritics", "possessive", "joined_spaced",
                                "punctuation"))


def _soft_clash(ma: List[str], mb: List[str], soft: Dict[str, Set[str]]) -> List[Tuple[str, str]]:
    """The refused pairs between two groups (a few suffice)."""
    small, big = (ma, mb) if len(ma) <= len(mb) else (mb, ma)
    bigset = set(big)
    out: List[Tuple[str, str]] = []
    for x in small:
        for y in sorted(soft.get(x, set()) & bigset):
            out.append((x, y))
            if len(out) >= 8:
                return out
    return out


def _candidate_rows(nodes, first, occ, gid_of, legal_of, extra, dsu) -> List[Tuple]:
    pairs: Set[Tuple[str, str, str]] = set()
    for rule, a, b in extra:
        pairs.add((rule, a, b))
    toks = {n: identity._tokens(first[n]) for n in nodes}
    # a person: seen in a person column or as a person entity; a name read only from text is taken
    # as a person by its shape (a name in a typed column that is not a person column is not)
    person = {n: any(o["person"] for o in occ[n]) or person_shaped(first[n]) and
              not any(o.get("typed") for o in occ[n]) for n in nodes}
    by_first: Dict[str, List[str]] = {}
    by_last: Dict[str, List[str]] = {}
    for n in nodes:
        t = toks[n]
        if not t:
            continue
        by_first.setdefault(t[0].casefold(), []).append(n)
        if len(t) == 2:
            by_last.setdefault(t[-1].casefold(), []).append(n)
    for w, ns in by_first.items():
        gs = {gid_of[n] for n in ns}
        if len(gs) < 2 or len(ns) > MAX_BUCKET:       # pairwise only inside a small bucket
            continue
        for i, a in enumerate(ns):
            for b in ns[i + 1:]:
                if gid_of[a] == gid_of[b]:
                    continue
                if _abbrev_pair(toks[a], toks[b]):
                    pairs.add(("abbreviation", a, b))
                elif len(gs) <= BUCKET_CAP and len(w) >= 4 and w not in _COMMON_FIRST \
                        and not (person[a] or person[b]) and (len(toks[a]) > 1 or len(toks[b]) > 1):
                    pairs.add(("first_word", a, b))
                elif _near(first[a], first[b]):
                    pairs.add(("near_spelling", a, b))
    for w, ns in by_last.items():                     # M. Quill / Maren Quill
        if len(ns) > MAX_BUCKET:
            continue
        for a in ns:
            ta = toks[a]
            if not _INITIAL.match(ta[0] + ".") or len(ta[0]) != 1:
                continue
            for b in ns:
                tb = toks[b]
                if a != b and len(tb[0]) > 1 and tb[0][0].casefold() == ta[0].casefold() \
                        and gid_of[a] != gid_of[b]:
                    pairs.add(("initials", a, b))
    acr: Dict[str, List[str]] = {}
    for n in nodes:
        t = toks[n]
        if len(t) == 1 and t[0].isupper() and 2 <= len(t[0]) <= 6:
            acr.setdefault(t[0].casefold(), []).append(n)
    if acr:
        for n in nodes:
            t = [x for x in toks[n] if x.casefold() not in ("of", "and", "the", "for")]
            core = identity.split_legal(first[n])[0]
            for cand in {"".join(x[0] for x in t), "".join(x[0] for x in core if x)}:
                for a in acr.get(cand.casefold(), []):
                    if gid_of[a] != gid_of[n] and _acronym(first[a], core or t):
                        pairs.add(("abbreviation", a, n))
    rows = []
    for rule, a, b in sorted(pairs):
        if gid_of[a] == gid_of[b]:
            continue
        for x, y in ((a, b), (b, a)):                 # x is a candidate FOR y's group
            o = occ[x][0]
            rows.append((split(o["surface"])[0] or exact_key(o["surface"]), gid_of[y], o["surface"],
                         rule, o["doc_id"], o["locator"], o["entity_id"], CANDIDATE))
    return rows


def _near(a: str, b: str) -> bool:
    ka, kb = exact_key(a), exact_key(b)
    if len(ka) < 6 or abs(len(ka) - len(kb)) > 2 or ka[:3] != kb[:3]:
        return False
    return difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.9


# ── keeping it current ───────────────────────────────────────────────────────────────────────

def _supported(store) -> bool:
    return isinstance(getattr(store, "_conn", None), sqlite3.Connection) and hasattr(store, "_lock")


def _sig_of(parts: Iterable[str]) -> str:
    h = hashlib.sha1(f"v{VERSION}".encode())
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def _docs_sig(fps: Dict[str, Tuple[str, Optional[str]]]) -> str:
    """What the documents are now (each one's version and tables)."""
    return _sig_of(f"{d}\x1f{fps[d][0]}" for d in sorted(fps))


def _ents_sig(conn) -> str:
    """What the entities and the corrections are now."""
    parts = ["\x1f".join(str(x) for x in e) for e in _entities(conn)]
    parts += [f"{eid}{kind}" for eid, kind in conn.execute(
        "SELECT event_id, kind FROM event_log WHERE kind IN (?, ?) ORDER BY event_id", KINDS)]
    return _sig_of(parts)


def _ents_only_sig(conn) -> str:
    """What the entities are now (round 6: without the corrections; see `listing_current`)."""
    return _sig_of("\x1f".join(str(x) for x in e) for e in _entities(conn))


def _inputs_sig(conn, ents: str) -> str:
    """Everything derive reads: the stored sources (not the documents: a document that adds no
    name changes nothing), the entities and the corrections."""
    parts = [ents]
    for t, order in (("name_src", "doc_id, origin, col, surface"), ("name_col", "doc_id, col"),
                     ("name_link", "doc_id, at, name, term, rule")):
        parts += ["\x1f".join("" if x is None else str(x) for x in r)
                  for r in conn.execute(f"SELECT * FROM {t} ORDER BY {order}")]
    return _sig_of(parts)


def _txn(store):
    tx = getattr(store, "_transaction", None)
    if tx is not None:
        return tx()
    from contextlib import contextmanager

    @contextmanager
    def plain():
        with store._lock:
            yield
            store._conn.commit()
    return plain()


def _builder_txn(store):
    """A write transaction of the BUILDER. The engine's saved views (`derived.external_only`, and
    through it last-good values and the read cache) tell a write of this process from another
    engine's by the shared connection's write count: after one of this process's own writes they
    are recomputed at once instead of being served while a refresh runs behind. The builder writes
    only the name book's tables, which none of those views read, so its rows must not count as
    the person's own write: each mark that was current when the transaction began is carried
    forward by the rows it wrote. A mark that was already behind stays behind, and one taken
    while the transaction ran is left as it is (it reads as behind: one extra recompute)."""
    from contextlib import contextmanager

    @contextmanager
    def quiet():
        lock = getattr(store, "_lock", None)
        conn = getattr(store, "_conn", None)
        if lock is None or not isinstance(conn, sqlite3.Connection):
            with _txn(store):
                yield
            return
        with lock:                                   # reentrant: `_txn` takes it again
            c0 = conn.total_changes
            try:
                with _txn(store):
                    yield
            finally:                                 # rolled-back rows are counted too
                try:
                    d = conn.total_changes - c0
                    marks = store.__dict__.get("_derived_marks")
                    if d > 0 and marks:
                        for k, v in list(marks.items()):
                            # only a mark still as it was read: one another thread
                            # set meanwhile is never overwritten
                            if type(v) is int and v <= c0 and marks.get(k) is v:
                                marks[k] = v + d
                except Exception:  # noqa: BLE001
                    pass
    return quiet()


def read_only() -> bool:
    return os.getenv("CG_READ_ONLY") == "1"


def _exists(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND "
                        "name = 'name_book_meta'").fetchone() is not None


def _file_backed(store) -> bool:
    p = str(getattr(store, "db_path", "") or "")
    return bool(p) and p != ":memory:" and not p.startswith("file::memory")


def _reader_handle(store):
    """The name book's own read-only connection to the store's file, one per thread (round 3):
    its reads never take the store's lock nor wait behind a writer (WAL). Round 4 (review 3
    MEDIUM-3): the connection is the STORE's - registered with its read connections, so
    `close_readers()` / `close()` (a project switch, `_reset_backend`) close it like the store's
    own, never under a read in progress. None once the store's readers are closed."""
    loc = store.__dict__.get("_nb_readers")
    if loc is None:
        loc = store.__dict__.setdefault("_nb_readers", threading.local())
    h = getattr(loc, "h", None)
    if h is not None and not h.retired:
        return h
    from .backends.sqlite_log_store import _ReadHandle, busy_timeout_ms
    guard = getattr(store, "_sig_lock", None) or threading.Lock()
    with guard:
        if getattr(store, "_readers_closed", False):
            return None
        c = sqlite3.connect(store.db_path, isolation_level=None, check_same_thread=False)
        c.execute(f"PRAGMA busy_timeout={busy_timeout_ms()}")
        c.execute("PRAGMA query_only=ON")
        h = _ReadHandle(c)
        reg = getattr(store, "_all_read_conns", None)
        if reg is not None:
            reg.add(h)
        loc.h, loc.conn = h, c
    return h


from contextlib import contextmanager  # noqa: E402


@contextmanager
def _shared(store):
    with store._lock:
        yield store._conn


@contextmanager
def _reading(store):
    """ONE consistent moment of the store, read without its write lock: a read transaction on the
    name book's reader connection. A thread already inside the store's write lock (a writer
    reading what it just wrote), an in-memory store and a store whose readers are closed read the
    shared connection instead."""
    owned = getattr(store._lock, "_is_owned", lambda: False)()
    h = None if owned or not _file_backed(store) else _reader_handle(store)
    if h is None:
        with _shared(store) as c:
            yield c
        return
    with h.lock:
        if h.retired:
            h.close()
            raise sqlite3.ProgrammingError("the store's read connections are closed")
        nested = h.conn.in_transaction            # a read of this thread already holds a moment
        if not nested:
            h.conn.execute("BEGIN")
        try:
            yield h.conn
        finally:
            if not nested:
                try:
                    h.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            if h.retired:
                h.close()


def _catalog_sig(conn) -> str:
    try:
        r = conn.execute("SELECT COUNT(*), group_concat(doc_id || ':' || sql_name || ':' || "
                         "COALESCE(document_version_id, '') || ':' || COALESCE(row_count, ''), "
                         "',') FROM (SELECT * FROM table_catalog ORDER BY doc_id, sql_name)"
                         ).fetchone()
    except sqlite3.Error:
        return ""
    return hashlib.sha1(f"{r[0]}|{r[1]}".encode()).hexdigest()


def _full_sig(store, conn) -> str:
    """The STAMP: what every input of the book hangs on, read cheaply - the rules' VERSION (round 4,
    review 3 LOW-1: a rule change rebuilds), the log signature (events, entities, corrections) and
    the table catalog (a table re-read that writes no event, review 2 LOW-3)."""
    try:
        ls = store._sig_row(conn) if hasattr(store, "_sig_row") else ()
    except sqlite3.Error:
        ls = ()
    return f"v{VERSION}|{tuple(ls)}|{_catalog_sig(conn)}"


def _meta(conn) -> Dict[str, str]:
    if not _exists(conn):
        return {}
    return dict(conn.execute("SELECT k, v FROM name_book_meta").fetchall())


def _new_gen() -> str:
    return hashlib.sha1(os.urandom(16)).hexdigest()[:16]


_SWAP_HOOK = None           # tests: called first thing inside the swap transaction
_DERIVE_HOOK = None         # tests: called before the off-lock derive
READ_SLICE = 25             # documents read per write transaction (round 4: the bound)


class _Stopped(Exception):
    """The builder's store was retired (switched away, closed, archived, deleted)."""


# The builder's back-off (round 5): after a round whose inputs moved under it ("behind"), the next
# round starts at once twice; then it waits BACKOFF_FIRST seconds, doubling up to BACKOFF_MAX, so a
# steady stream of writes from another engine is followed calmly instead of spun on. A round that
# raises is retried after ERROR_WAIT x its count; after MAX_ERRORS in a row the builder stops (one
# content-free log line) until the next trigger, or a read at most once per READ_RETRY_S.
# Round 6: a round never starts while an import is running in this process, nor within QUIET_S
# of the last one ending, so a long import is built once at its end, not once per file.
BACKOFF_FREE = 2
BACKOFF_FIRST = 0.1
BACKOFF_MAX = 1.0
ERROR_WAIT = 0.2
MAX_ERRORS = 3
STOP_JOIN_S = 2.0
QUIET_S = 0.1
READ_RETRY_S = 60.0
CLI_WAIT_S = 120.0

_TLS = threading.local()


def _state(store) -> Dict[str, Any]:
    st = store.__dict__.get("_nb_state")
    if st is None:
        st = store.__dict__.setdefault("_nb_state", {
            "lock": threading.Lock(), "thread": None, "behind": False, "stop": False,
            "stop_ev": threading.Event(), "gave_up": False, "read_retry": -1e9,
            "importing": 0, "import_end": -1e9,
            "counts": {"read": 0, "dropped": 0, "derived": 0, "swapped": 0, "moved": 0,
                       "rounds": 0}})
    return st


def _log_warning(msg: str) -> None:
    import logging
    logging.getLogger("canongraph").warning(msg)


def _check(store) -> None:
    st = store.__dict__.get("_nb_state")
    if (st is not None and st["stop"]) or getattr(store, "_readers_closed", False):
        raise _Stopped()


def _poll() -> None:
    """Inside derive: the builder's store was retired - stop now (round 6: a switch does not wait
    for a whole derive)."""
    st = getattr(_TLS, "st", None)
    if st is not None and st["stop"]:
        raise _Stopped()


def request(store) -> None:
    """THE trigger (round 5): every writer - an import (inline mode), a correction, an undo, an
    answer, a replay (redaction, forget, the open-time catch-up) - only marks the book behind and
    makes sure this store's builder thread is running, then returns. It never derives, never
    sleeps, never retries and never waits (safe under the store's write lock and the engine's open
    lock). In the desktop's process mode an import asks the worker instead (`after_import`)."""
    if not _supported(store) or read_only():
        return
    st = _state(store)
    with st["lock"]:
        if st["stop"]:
            return
        st["behind"] = True
        st["gave_up"] = False
        t = st["thread"]
        if t is not None:
            return                       # alive: it honours the mark before it ends
        t = threading.Thread(target=_loop, args=(store, st), daemon=True,
                             name="cg-namebook-builder")
        st["thread"] = t
    t.start()


def build(store) -> None:
    """A writer's call: the same as `request` (no caller ever builds or waits)."""
    request(store)


ensure = build


def _worker_builds() -> bool:
    """The desktop's process mode: imports are built by the extract worker, in its queued
    `derive name_book` task, never by the API or ingest process."""
    try:
        from . import derived, server
        return server._process_mode() and derived.stale_reads_ok()
    except Exception:  # noqa: BLE001
        return False


def import_begins(store) -> None:
    st = _state(store)
    with st["lock"]:
        st["importing"] += 1


def import_ends(store) -> None:
    import time
    st = _state(store)
    with st["lock"]:
        st["importing"] = max(0, st["importing"] - 1)
        st["import_end"] = time.monotonic()


def after_import(store) -> None:
    """An import (or a batch end) changed something. Process mode: one queued task for the extract
    worker (none added while one is waiting). Otherwise: this store's builder, which waits for the
    imports to go quiet."""
    if _worker_builds():
        try:
            from . import derived, server
            derived.request(server, "name_book", again=True)
            return
        except Exception:  # noqa: BLE001 - fall back to this process's builder
            pass
    request(store)


def build_here(store) -> None:
    """The extract worker's `derive name_book` task: the builder's loop run to its end in the
    task's own thread (so the task's ceiling accounting applies and it is not finished before
    the book is built). A builder thread already running here is waited for first."""
    if not _supported(store) or read_only():
        return
    st = _state(store)
    while True:
        with st["lock"]:
            if st["stop"]:
                return
            st["behind"] = True
            st["gave_up"] = False
            if st["thread"] is None:
                st["thread"] = threading.current_thread()
                break
        settle(store, 600)
    _loop(store, st)


def stop(store, join: bool = True) -> None:
    """The store is retired (`server._retire_store`, `close()`, `close_readers()`; so a project
    switch, archive and delete): the builder stops, swaps and opens nothing more. `join` waits at
    most STOP_JOIN_S for its thread (it stops at its next check: between slices, inside derive,
    before and inside the swap)."""
    st = store.__dict__.get("_nb_state")
    if st is None:
        return
    with st["lock"]:
        st["stop"] = True
        st["stop_ev"].set()
        t = st["thread"]
    if join and t is not None and t is not threading.current_thread() and t.ident is not None:
        t.join(STOP_JOIN_S)


def _flush(st, out: Dict[str, int]) -> None:
    for k, v in out.items():
        st["counts"][k] += v
        out[k] = 0


def _wait_quiet(st) -> None:
    """Round 6: no round while an import runs in this process or within QUIET_S of its end."""
    import time
    while True:
        with st["lock"]:
            busy = st["importing"] > 0
            left = QUIET_S - (time.monotonic() - st["import_end"])
        if not busy and left <= 0:
            return
        if st["stop_ev"].wait(max(0.02, min(left, 0.1)) if not busy else 0.05):
            raise _Stopped()


def _loop(store, st) -> None:
    """The builder: the ONE place the book is built, in its own daemon thread per store object
    (or, in the extract worker, in the `derive name_book` task's thread)."""
    out = {k: 0 for k in st["counts"]}            # this round's counts (added to the store's)
    errors = 0
    behind_rounds = 0
    _TLS.st = st
    try:
        while True:
            _wait_quiet(st)
            with st["lock"]:
                _flush(st, out)
                if st["stop"] or not st["behind"]:
                    st["thread"] = None
                    return
                st["behind"] = False
            # a writer that asked from inside the store's write lock has committed once it lets go
            while not store._lock.acquire(timeout=0.25):
                if st["stop"]:
                    raise _Stopped()
            store._lock.release()
            try:
                res = _build_once(store, True, out)
                out["rounds"] += 1
            except _Stopped:
                raise
            except Exception:  # noqa: BLE001 - the book stays behind: reads answer as if off
                errors += 1
                if errors >= MAX_ERRORS:
                    _log_warning("the name book could not be updated; it reads as off until the "
                                 "next change")
                    with st["lock"]:
                        _flush(st, out)
                        st["gave_up"] = True
                        st["thread"] = None
                    return
                with st["lock"]:
                    st["behind"] = True
                if st["stop_ev"].wait(ERROR_WAIT * errors):
                    raise _Stopped()
                continue
            errors = 0
            if res == "behind":
                with st["lock"]:
                    st["behind"] = True
                behind_rounds += 1
                if behind_rounds > BACKOFF_FREE:
                    wait = min(BACKOFF_MAX, BACKOFF_FIRST * 2 ** (behind_rounds - BACKOFF_FREE - 1))
                    if st["stop_ev"].wait(wait):
                        raise _Stopped()
            else:
                behind_rounds = 0
    except _Stopped:
        pass
    finally:
        _TLS.st = None
        with st["lock"]:
            _flush(st, out)
            if st["thread"] is threading.current_thread():
                st["thread"] = None


def settle(store, timeout: float = 60.0) -> bool:
    """Wait (bounded) until this store's builder is idle. For tests, the CLI's exit and in-process
    callers that must read what a write changed. False on timeout or when called by the builder."""
    import time
    st = store.__dict__.get("_nb_state")
    if st is None:
        return True
    end = time.monotonic() + timeout
    while True:
        with st["lock"]:
            t = st["thread"]
        if t is None or (t.ident is not None and not t.is_alive()):
            return True                  # (a thread not yet started is waited for)
        if t is threading.current_thread() or time.monotonic() > end:
            return False
        if t.ident is None:
            time.sleep(0.005)
        else:
            t.join(min(0.05, max(0.0, end - time.monotonic())))


def gave_up(store) -> bool:
    st = store.__dict__.get("_nb_state")
    return bool(st and st["gave_up"] and st["thread"] is None)


def _read_found_behind(store) -> None:
    """A read found the book behind. A builder that gave up after errors is asked again (at most
    once per READ_RETRY_S, so a lasting error cannot spin); the desktop's worker is asked too."""
    import time
    st = store.__dict__.get("_nb_state")
    if st is not None and st["gave_up"] and st["thread"] is None:
        now = time.monotonic()
        with st["lock"]:
            go = now - st["read_retry"] >= READ_RETRY_S
            if go:
                st["read_retry"] = now
        if go:
            request(store)
    _ask_catch_up(store)


def _build_once(store, derive_now: bool, out: Dict[str, int]) -> str:
    """One round. "same": nothing moved; "swapped": rows and stamp in, and the stamp is the
    store's; "behind": the swap was refused (sources moved) or the stamp saved is older than the
    store's. Raises _Stopped once the store is retired (nothing is swapped then)."""
    # 0. the STAMP (round 4, review 3 HIGH-1): taken in the SAME snapshot as the fingerprints that
    #    decide which documents are read. This is the stamp the swap saves - never a later one: a
    #    write after this moment leaves the saved stamp older than the store's, i.e. behind.
    _check(store)
    with _reading(store) as rc:
        meta = _meta(rc)
        full = _full_sig(store, rc)
        if meta.get("sig") and meta.get("full") == full:
            return "same"
        want = _doc_fps(rc)
        have = {d: fp for d, fp in rc.execute("SELECT doc_id, fp FROM name_src_meta")} \
            if meta or _exists(rc) else {}
    todo = sorted(d for d in want if have.get(d) != want[d][0])
    drop = sorted(set(have) - set(want))
    # 1. sources: the changed documents, at most READ_SLICE per short write transaction
    if todo or drop or not meta.get("src_gen"):
        slices = [todo[i:i + READ_SLICE] for i in range(0, len(todo), READ_SLICE)] or [[]]
        for k, part in enumerate(slices):
            _check(store)
            with _builder_txn(store):
                _check(store)
                conn = store._conn
                ensure_schema(conn)
                have2 = {d: fp for d, fp in conn.execute("SELECT doc_id, fp FROM name_src_meta")}
                if k == 0:
                    for d in drop:
                        if d in have2:
                            for t in ("name_src", "name_col", "name_link", "name_src_meta"):
                                conn.execute(f"DELETE FROM {t} WHERE doc_id = ?", (d,))
                            out["dropped"] += 1
                for d in part:
                    fp, source = want[d]
                    if have2.get(d) == fp:
                        continue                      # another engine read it meanwhile
                    if conn.execute("SELECT 1 FROM document WHERE doc_id = ?",
                                    (d,)).fetchone() is None:
                        continue
                    _read_doc(store, conn, d, source)
                    conn.execute("INSERT OR REPLACE INTO name_src_meta VALUES (?, ?)", (d, fp))
                    out["read"] += 1
                conn.execute("INSERT OR REPLACE INTO name_book_meta VALUES ('src_gen', ?)",
                             (_new_gen(),))
    # 2. derive from ONE read snapshot, holding no lock
    if _DERIVE_HOOK is not None:
        _DERIVE_HOOK(store)
    _check(store)
    with _reading(store) as rc:
        meta0 = _meta(rc)
        gen0 = meta0.get("src_gen")
        ents = _ents_sig(rc)
        ents_only = _ents_only_sig(rc)
        sig = _inputs_sig(rc, ents)
        docs = _sig_of(f"{d}\x1f{fp}" for d, fp in
                       rc.execute("SELECT doc_id, fp FROM name_src_meta ORDER BY doc_id"))
        rows = derive(rc) if meta0.get("sig") != sig else None
    if rows is None and meta0.get("docs") == docs and meta0.get("ents") == ents and \
            meta0.get("full") == full:
        return "same"
    # 3. swap: one short write transaction; no document is read and nothing is derived here
    _check(store)
    with _builder_txn(store):
        _check(store)                              # retired meanwhile: nothing is written
        if _SWAP_HOOK is not None:
            _SWAP_HOOK(store)
        conn = store._conn
        ensure_schema(conn)
        if _meta(conn).get("src_gen") != gen0:
            out["moved"] += 1                      # the sources moved under the derive: again
            return "behind"
        if rows is not None:
            conn.execute("DELETE FROM name_book")
            conn.executemany("INSERT INTO name_book VALUES (?,?,?,?,?,?,?,?)", rows)
            out["derived"] = len(rows)
        conn.executemany("INSERT OR REPLACE INTO name_book_meta VALUES (?, ?)",
                         [("sig", sig), ("docs", docs), ("ents", ents), ("full", full),
                          ("ents_only", ents_only)])
        _check(store)            # round 6: retired while writing - rolled back, nothing lands
        out["swapped"] += 1
        return "swapped" if _full_sig(store, conn) == full else "behind"


def current(store) -> bool:
    """READ ONLY, on the reader connection (no store lock, never waits behind a writer): is the book
    there and in line with the documents, entities and corrections? The saved stamp equals the
    store's: yes at once. Otherwise (something moved since the stamp) the exact inputs are
    compared: the fingerprints of the documents the rows were derived from against the documents
    now, and the entities and corrections then against now (memoized per moment); any difference
    is behind and reads answer as if the book were off."""
    if not _supported(store):
        return False
    try:
        with _reading(store) as rc:
            meta = _meta(rc)
            if "sig" not in meta:
                return False
            full = _full_sig(store, rc)
            if meta.get("full") == full:
                return True
            memo = store.__dict__.get("_namebook_cur")
            key = (full, meta.get("sig"), meta.get("docs"))
            if memo is not None and memo[0] == key:
                return memo[1]
            fps = _doc_fps(rc)
            ok = meta.get("docs") == _sig_of(f"{d}\x1f{fps[d][0]}" for d in sorted(fps)) and \
                meta.get("ents") == _ents_sig(rc)
        store.__dict__["_namebook_cur"] = (key, ok)
        return ok
    except sqlite3.Error:
        return False


def _ask_catch_up(store) -> None:
    """A read found the book missing or behind: ask the engine's existing catch-up for derived
    views (derived.request: the desktop's extract worker builds it; a no-op elsewhere, where the
    next write builds it). Never builds here."""
    try:
        from . import derived, server
        if server._BACKEND and server._BACKEND[0] is store:
            derived.request(server, "name_book")
    except Exception:  # noqa: BLE001
        pass


def reset(conn) -> None:
    """A full replay re-derives the book: its derived rows go now (the replay's end asks for the build, which runs once the write lock is let go)."""
    ensure_schema(conn)
    for t in TABLES:
        conn.execute(f"DELETE FROM {t}")
    conn.execute("INSERT OR REPLACE INTO name_book_meta VALUES ('src_gen', ?)", (_new_gen(),))


def _present(conn, gone: Sequence[str] = ()) -> Set[str]:
    """The nodes some source still holds (a table cell, a statement, an entity). With `gone` (a
    redaction in progress): not an entity every mention of which is in those documents."""
    out = {node(r[0]) for r in conn.execute("SELECT DISTINCT surface FROM name_src")}
    only_gone: Set[str] = set()
    if gone:
        docs_of: Dict[str, Set[str]] = {}
        try:
            for eid, d in conn.execute("SELECT entity_id, doc_id FROM mention"):
                docs_of.setdefault(eid, set()).add(d)
        except sqlite3.Error:
            pass
        only_gone = {e for e, ds in docs_of.items() if ds and ds <= set(gone)}
    out |= {node(e[2]) for e in _entities(conn) if e[0] not in only_gone}
    return out


def forget_docs(conn, doc_ids: Sequence[str]) -> None:
    """In the redaction / forget transaction: the documents' sources and EVERY derived row go, so
    no join whose support was one of them survives (the replay that follows builds the book again;
    until then reads answer as if it were off). An AI app's proposal that cites one of them, or
    whose names now exist nowhere else (an entity only those documents mention counts as gone),
    goes too; a person's correction stays, inert. Round 3: an error here FAILS the redaction (it is
    raised into the redaction's transaction, which then rolls back)."""
    ensure_schema(conn)
    for d in doc_ids:
        for t in ("name_src", "name_col", "name_link", "name_src_meta"):
            conn.execute(f"DELETE FROM {t} WHERE doc_id = ?", (d,))
    conn.execute("DELETE FROM name_book")
    conn.execute("DELETE FROM name_book_meta")
    conn.execute("INSERT INTO name_book_meta VALUES ('src_gen', ?)", (_new_gen(),))
    gone = set(doc_ids)
    present = _present(conn, sorted(gone))
    drop = []
    for e in _events(conn):
        if not e.get("proposed"):
            continue
        if e.get("cite_doc") in gone or node(e.get("a")) not in present \
                or node(e.get("b")) not in present or \
                (e.get("reason") is not None and e.get("reason") not in REASONS):
            drop.append(e["event_id"])
    for eid in drop:
        conn.execute("DELETE FROM event_log WHERE event_id = ?", (eid,))

# ── reading it ──────────────────────────────────────────────────────────────────────────────

class Book:
    """An in-memory snapshot of the book (one per derivation)."""

    def __init__(self, rows: Sequence[Tuple]):
        self.rows = list(rows)
        self.by_node: Dict[str, str] = {}
        self.by_norm: Dict[str, str] = {}             # first group per case-folded form (measures)
        self.by_norm_all: Dict[str, Set[str]] = {}
        self.by_hs: Dict[str, Set[str]] = {}
        self.same: Dict[str, List[Tuple]] = {}
        self.cands: Dict[str, List[Tuple]] = {}
        self.defined_in: Dict[str, Set[str]] = {}     # node of a statement-only form -> its docs
        # A project has a row per place a name is written (915,000 rows for 76,000 names on a
        # 1,500-document project): each name's keys are worked out once, not once per row. This
        # runs inside the first search of a session.
        nodes: Dict[Any, str] = {}
        indexed: Set[Tuple[str, Any]] = set()
        for r in self.rows:
            _fold_key, gid, surface, _rule, _doc, _loc, _eid, status = r
            if surface not in nodes:
                nodes[surface] = node(surface)
            if status == SAME:
                self.same.setdefault(gid, []).append(r)
                if (gid, surface) not in indexed:
                    indexed.add((gid, surface))
                    n = nodes[surface]
                    folded = n.casefold()                  # norm(surface)
                    self.by_node.setdefault(n, gid)
                    self.by_norm.setdefault(folded, gid)
                    self.by_norm_all.setdefault(folded, set()).add(gid)
                    self.by_hs.setdefault(hs_key(surface), set()).add(gid)
            else:
                self.cands.setdefault(gid, []).append(r)
        self.held: Set[str] = set(nodes.values())
        for gid, rs in self.same.items():
            per: Dict[str, List[Tuple]] = {}
            for r in rs:
                per.setdefault(nodes[r[2]], []).append(r)
            for n, xs in per.items():
                if all(x[3] in STATEMENT_RULES and x[4] and not x[6] for x in xs):
                    self.defined_in[n] = {x[4] for x in xs}

    def __len__(self) -> int:
        return len(self.same)

    def group_of(self, name: str) -> Optional[str]:
        """The ONE group `name` is in: as written (the node: spacing and quote or dash style aside),
        else the one group its letter-case-free form names, else - for a name written nowhere - by
        a hyphen read as a space when that names one group and no digit is involved. Nothing looser.
        None: not in the book, or ambiguous."""
        n = node(name)
        if n in self.by_node:
            return self.by_node[n]
        gs = self.by_norm_all.get(norm(name)) or set()
        if len(gs) == 1:
            return next(iter(gs))
        if gs:
            return None
        k = hs_key(name)
        if any(c.isdigit() for c in k):
            return None
        gs = self.by_hs.get(k) or set()
        if len(gs) == 1:
            return next(iter(gs))
        return None

    def forms(self, gid: str) -> List[str]:
        return sorted({r[2] for r in self.same.get(gid, [])})

    def head(self, gid: str) -> Optional[str]:
        for r in self.same.get(gid, []):
            if r[3] == "seen":
                return r[2]
        fs = self.forms(gid)
        return fs[0] if fs else None

    def candidates(self, gid: str) -> List[Tuple]:
        return self.cands.get(gid, [])


def book(store) -> Book:
    """The current book, READ ONLY, on the reader connection (round 3: no store lock, never waits
    behind a writer), cached per derivation on the store object. Missing or behind: an empty book
    - every read then answers exactly as if the name book were off - and the engine's catch-up is
    asked; a read never writes or builds."""
    if not _supported(store):
        return Book([])
    if not current(store):
        _ask_catch_up(store)
        return Book([])
    try:
        with _reading(store) as rc:
            sig = rc.execute("SELECT v FROM name_book_meta WHERE k = 'sig'").fetchone()
            hit = store.__dict__.get("_namebook_cache")
            if hit is not None and sig is not None and hit[0] == sig[0]:
                return hit[1]
            rows = rc.execute(
                "SELECT fold_key, group_id, surface, rule, doc_id, locator, entity_id, status "
                "FROM name_book").fetchall()
    except sqlite3.Error:
        return Book([])
    b = Book([tuple(r) for r in rows])
    if sig is not None:
        store.__dict__["_namebook_cache"] = (sig[0], b)
    return b


def held_names(store) -> Set[str]:
    """The written names the project holds (nodes): the book's surfaces when it is current, else
    every stored source and entity name (read only)."""
    b = book(store)
    if len(b):
        return b.held
    try:
        with _reading(store) as rc:
            if not _exists(rc):
                return {node(e[2]) for e in _entities(rc)}
            return _present(rc)
    except sqlite3.Error:
        return set()


def same_forms(store, name: str, doc_id: Optional[str] = None) -> Optional[List[str]]:
    """Every `same` form of `name`'s group (written forms), or None when the name is not in the
    book (callers then behave exactly as before). Round 4 (review 3 LOW-2): a form that is in the
    group only by a statement (a defined term) counts only in cells of its defining documents
    (`doc_id`: the table's document); anywhere else only the exact name matches."""
    if not enabled():
        return None
    b = book(store)
    gid = b.group_of(name)
    if gid is None:
        return None
    me = node(name)
    if me in b.defined_in and doc_id not in b.defined_in[me]:
        return None
    return [f for f in b.forms(gid) if node(f) == me or node(f) not in b.defined_in
            or doc_id in b.defined_in[node(f)]]


def rows(store) -> List[Tuple]:
    return book(store).rows


def names(store, name: str) -> Dict[str, Any]:
    """`cg.names(x)`: x's group — each form with its rule and one citation and where it occurs
    (tables, text, entities) — plus the candidates with the rule that proposed them. Candidates are
    for the reader to judge: nothing ever joins them automatically."""
    if not current(store):
        _read_found_behind(store)
        if gave_up(store):
            return {"name": name, "found": False, "state": "unavailable",
                    "note": "the name book could not be updated; names are answered as if it "
                            "were off until the next change"}
        return {"name": name, "found": False, "state": "updating",
                "note": "the name book is being updated (a change is being applied); ask again "
                        "in a moment"}
    b = book(store)
    gid = b.group_of(name)
    if gid is None:
        return {"name": name, "found": False, "state": "current",
                "note": "not in the name book: it is no table cell, entity or defined name here"}
    forms: Dict[str, Dict[str, Any]] = {}
    for _fk, _g, surface, rule, doc_id, loc, eid, _st in sorted(
            b.same[gid], key=lambda r: tuple("" if x is None else str(x) for x in r)):
        f = forms.setdefault(surface, {"form": surface, "rule": rule, "cite": None,
                                       "tables": 0, "text": 0, "entities": 0})
        if eid:
            f["entities"] += 1
        elif loc and "!" in str(loc) or str(loc or "").startswith("table "):
            f["tables"] += 1
        else:
            f["text"] += 1
        if f["cite"] is None and doc_id:
            f["cite"] = {"doc_id": doc_id, "locator": loc}
    cands: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for _fk, _g, surface, rule, doc_id, loc, eid, _st in b.candidates(gid):
        c = cands.setdefault((surface, rule), {"form": surface, "rule": rule, "cite": None,
                                               "group": b.group_of(surface)})
        if c["cite"] is None and doc_id:
            c["cite"] = {"doc_id": doc_id, "locator": loc}
    out = {"name": name, "found": True, "state": "current", "group": gid, "head": b.head(gid),
           "same": sorted(forms.values(), key=lambda f: (f["rule"] != "seen", f["form"])),
           "candidates": sorted(cands.values(), key=lambda c: (c["rule"], c["form"])),
           "rules": {"same": RULES_SAME, "candidates": RULES_CANDIDATES}}
    return out


def in_column(store, values: Iterable[Any], name: str) -> Dict[str, Any]:
    """For the silent-undercount line: of the distinct `values` of one column, the ones that are
    other `same` forms of `name`, and the ones that are candidates of its group."""
    b = book(store)
    gid = b.group_of(name)
    if gid is None:
        return {"same": [], "candidates": []}
    forms = {norm(f) for f in b.forms(gid)}
    cand = {norm(r[2]) for r in b.candidates(gid)}
    me = norm(name)
    same, cands = [], []
    for v in values:
        if not isinstance(v, str):
            continue
        nv = norm(v)
        if nv == me:
            continue
        if nv in forms:
            same.append(v)
        elif nv in cand:
            cands.append(v)
    return {"same": sorted(set(same)), "candidates": sorted(set(cands)), "group": gid}


# ── corrections: writing ─────────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _append(store, kind: str, payload: Dict[str, Any]) -> int:
    ev = [{"kind": kind, "payload": payload, "actor": payload.get("actor")}]
    lock = getattr(store, "write_lock", None)
    if lock is not None:
        with lock():
            return store.append_events(ev)[0]
    return store.append_events(ev)[0]


def _raw_book(store) -> Book:
    """The stored rows whether or not they are current (for showing a person what a join of theirs
    brings together; never for answering a read)."""
    try:
        with _reading(store) as rc:
            if not _exists(rc):
                return Book([])
            return Book([tuple(r) for r in rc.execute(
                "SELECT fold_key, group_id, surface, rule, doc_id, locator, entity_id, status "
                "FROM name_book").fetchall()])
    except sqlite3.Error:
        return Book([])


def merge_preview(store, a: str, b: str) -> Tuple[List[str], Optional[Tuple[str, str]], bool]:
    """(every form a person's names_same of `a` and `b` brings together, a pair a names_different
    in force forbids between the two sides or None, whether the listing is complete). Each side
    is its group in the stored book closed over the person's names_same corrections in force
    (folded from the log, as derive does), so the refusal never depends on whether a build has
    landed. The listing is complete only when `listing_current` (round 6). The exact pair
    itself may be turned round (the newer correction of a pair wins)."""
    bk = _raw_book(store)
    fc = fold_corrections(_all_events(store))
    me = frozenset((node(a), node(b)))
    same = [tuple(pair) for pair, (kind, _e) in fc["active"].items()
            if kind == KIND_SAME and len(pair) == 2 and pair != me]

    def side(x):
        forms = {x}
        g = bk.group_of(x)
        if g:
            forms |= set(bk.forms(g))
        nodes = {node(f) for f in forms}
        grew = True
        while grew:
            grew = False
            for p, q in same:
                for u, v in ((p, q), (q, p)):
                    if u in nodes and v not in nodes:
                        nodes.add(v)
                        forms.add(v)
                        g2 = bk.group_of(v)
                        if g2:
                            more = set(bk.forms(g2))
                            forms |= more
                            nodes |= {node(f) for f in more}
                        grew = True
        return forms, nodes
    (fa, na), (fb, nb) = side(a), side(b)
    joined = sorted(fa | fb)
    for pair, (kind, e) in sorted(fc["active"].items(), key=lambda kv: kv[1][1]["event_id"]):
        if kind != KIND_DIFFERENT or pair == me or len(pair) != 2:
            continue
        x, y = sorted(pair)
        if (x in na and y in nb) or (x in nb and y in na):
            return joined, (e.get("a"), e.get("b")), listing_current(store)
    return joined, None, listing_current(store)


def listing_current(store) -> bool:
    """Is the stored book a true base for listing a join: current, or behind ONLY by corrections
    (the documents it was built from and the entities are the store's, and the rules are this
    version's)? The person's names_same corrections since are folded in by `merge_preview`; a
    names_different or undo since can only make the listing show more than lands, never less."""
    if current(store):
        return True
    try:
        with _reading(store) as rc:
            meta = _meta(rc)
            if "sig" not in meta or "ents_only" not in meta or \
                    not str(meta.get("full", "")).startswith(f"v{VERSION}|"):
                return False
            fps = _doc_fps(rc)
            return meta.get("docs") == _sig_of(f"{d}\x1f{fps[d][0]}" for d in sorted(fps)) \
                and meta["ents_only"] == _ents_only_sig(rc)
    except sqlite3.Error:
        return False


def state(store) -> str:
    """"current": the book is in line with the project; "updating": a change (an import, a
    correction) is being applied and reads answer as if the book were off until it lands;
    "unavailable": the builder gave up after repeated errors (a read asks it again at most once
    per READ_RETRY_S; the next change does too)."""
    if current(store):
        return "current"
    return "unavailable" if gave_up(store) else "updating"


NOT_NOW = {"applied": False, "state": "updating",
           "note": "Not saved: the name book is being updated, so what this would join cannot be "
                   "shown yet. Nothing was changed; ask again in a moment."}

APPLYING = {"applying": True, "state": "updating",
            "note": "Saved. The name book is being brought in line with it (seconds on a large "
                    "project); until then names are answered as if the name book were off."}


class NamesError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


def _check_pair(a: Any, b: Any) -> Tuple[str, str]:
    if not isinstance(a, str) or not isinstance(b, str) or not a.strip() or not b.strip():
        raise NamesError("two names are needed (a and b)")
    a, b = shown(a), shown(b)
    if len(a) > MAX_FORM or len(b) > MAX_FORM:
        raise NamesError(f"a name is at most {MAX_FORM} characters")
    if node(a) == node(b):
        raise NamesError("those are one written name once spacing and quote or dash style are "
                         "ignored", "same_string")
    return a, b


# An AI app's proposal carries NO free text (round 2): one reason from this list, and optionally one
# citation (a document id that exists and a locator of a known shape).
REASONS = ("defined_in_a_document", "same_registration_number", "same_address", "same_people",
           "listed_as_the_same", "spelling_of_the_same_name", "abbreviation_of_the_name",
           "different_registration_number", "different_address", "different_legal_form",
           "different_people", "listed_as_different")
MAX_PROPOSAL_FORM = 80
_LOCATOR = re.compile(r"^(p\.\s?\d{1,5}|slide \d{1,4}|line \d{1,7}|\d{1,3}:\d{2}(:\d{2})?|"
                      r"[A-Za-z0-9 _\-]{1,31}![A-Z]{1,3}\d{1,7}|[A-Za-z0-9 _\-]{1,31} row \d{1,7}|"
                      r"chars \d{1,9})$")


def check_proposal(a: Any, b: Any, store=None) -> Tuple[str, str]:
    """The pair an AI app may propose: shown to the person EXACTLY as it will be stored. Refused
    (plain reason) when a name is over 80 characters, changes under the book's cleaning (spacing,
    width forms), or (round 3, with `store`) is not a name the project already holds: a table cell,
    a defined name or an entity name, compared exactly after the cleaning."""
    for x in (a, b):
        if not isinstance(x, str) or not x.strip():
            raise NamesError("two names are needed (a and b)")
        if len(x) > MAX_PROPOSAL_FORM:
            raise NamesError(f"a proposed name is at most {MAX_PROPOSAL_FORM} characters, so the "
                             "person can see it whole", "too_long")
        if shown(x) != x:
            raise NamesError("a proposed name must be written exactly as it will be stored: no "
                             "extra spaces, no compatibility characters (such as full-width "
                             "letters)", "not_clean")
    a, b = _check_pair(a, b)
    if store is not None:
        held = held_names(store)
        for x in (a, b):
            if node(x) not in held:
                raise NamesError("a proposed name must be one the project already holds (a table "
                                 "cell, a defined name or an entity name), written exactly as "
                                 "there", "not_held")
    return a, b


def _check_cite(store, cite: Any) -> Optional[Tuple[str, Optional[str]]]:
    if cite in (None, "", {}):
        return None
    if not isinstance(cite, dict) or not isinstance(cite.get("doc_id"), str):
        raise NamesError("cite must be {doc_id, locator?}")
    doc, loc = cite["doc_id"], cite.get("locator")
    with _reading(store) as rc:
        if rc.execute("SELECT 1 FROM document WHERE doc_id = ?", (doc,)).fetchone() is None:
            raise NamesError("cite: no such document", "not_found")
    if loc is not None and (not isinstance(loc, str) or not _LOCATOR.match(loc)):
        raise NamesError("cite: a locator is a page, slide, line, time or cell (p.3, slide 4, "
                         "line 40, 12:34, Sheet!B5)")
    return doc, loc


def record(store, kind: str, a: str, b: str, actor: str, *, proposed: bool = False,
           proposal: Optional[int] = None, reason: Optional[str] = None,
           cite: Any = None) -> Dict[str, Any]:
    """A person's correction (or, `proposed`, an AI app's proposal that changes nothing until the
    person answers it: one reason label, an optional checked citation, no free text). It returns as
    soon as its event is committed and the build is ASKED for (`request`); until the build lands
    every read answers as if the name book were off and says `state: "updating"`. Round 5: a
    person's names_same lists in `joins` every form it brings together (both sides' groups) and
    is refused when a names_different in force lies between the two sides."""
    if kind not in KINDS:
        raise NamesError(f"kind must be one of {list(KINDS)}")
    a, b = check_proposal(a, b, store) if proposed else _check_pair(a, b)
    p: Dict[str, Any] = {"a": a, "b": b, "actor": actor or "person", "at": _now()}
    if proposed:
        if reason is not None and reason not in REASONS:
            raise NamesError(f"reason must be one of {list(REASONS)}", "bad_reason")
        c = _check_cite(store, cite)
        if len(pending(store)) >= MAX_PENDING:
            raise NamesError(f"{MAX_PENDING} name proposals are already waiting for the person",
                             "too_many_proposals")
        p["proposed"] = True
        if reason:
            p["reason"] = reason
        if c:
            p["cite_doc"] = c[0]
            if c[1]:
                p["cite_loc"] = c[1]
    if proposal is not None:
        p["proposal"] = int(proposal)
    joins = None
    if kind == KIND_SAME and not proposed:
        joins, clash, complete = merge_preview(store, a, b)
        if clash:
            raise NamesError(f"refused: a correction says \"{clash[0]}\" and \"{clash[1]}\" are "
                             "different, and this would put them in one name; undo that first",
                             "names_different")
        if not complete:                 # round 6: nothing applied, nothing promised
            request(store)
            return dict(NOT_NOW, a=a, b=b, kind=kind)
    eid = _append(store, kind, p)
    out = {"id": eid, "kind": kind, "a": a, "b": b, "proposed": proposed}
    if joins is not None:
        out["joins"] = joins
    if not proposed:
        request(store)
        out.update(APPLYING)
    return out


def _all_events(store) -> List[Dict[str, Any]]:
    with _reading(store) as rc:
        return _events(rc)


def _present_now(store) -> Set[str]:
    return held_names(store)


def pending(store) -> List[Dict[str, Any]]:
    out = []
    held = None
    for e in fold_corrections(_all_events(store))["pending"]:
        held = held_names(store) if held is None else held
        if node(e["a"]) not in held or node(e["b"]) not in held:
            continue                     # a name no source holds now: never listed
        r = {"id": e["event_id"], "kind": e["_kind"], "a": e["a"], "b": e["b"],
             "proposed_by": e.get("actor"), "at": e.get("at"), "reason": e.get("reason")}
        if e.get("cite_doc"):
            r["cite"] = {"doc_id": e["cite_doc"], "locator": e.get("cite_loc")}
        out.append(r)
    return out


def corrections(store) -> List[Dict[str, Any]]:
    """The person's corrections in force. One naming a name that no source holds any more (it was
    only in a redacted or deleted document) is kept, INERT: listed by id and kind only, so it can
    be undone, its names never served."""
    fc = fold_corrections(_all_events(store))
    present = _present_now(store)
    out = []
    for k, e in sorted(fc["active"].values(), key=lambda ke: ke[1]["event_id"]):
        if node(e["a"]) in present and node(e["b"]) in present:
            out.append({"id": e["event_id"], "kind": k, "a": e["a"], "b": e["b"],
                        "by": e.get("actor"), "at": e.get("at")})
        else:
            out.append({"id": e["event_id"], "kind": k, "inert": True,
                        "note": "a name it joins is in no document now"})
    return out


def undo(store, event_id: Any, actor: str) -> Dict[str, Any]:
    try:
        eid = int(event_id)
    except (TypeError, ValueError):
        raise NamesError("id must be a correction's id") from None
    evs = {e["event_id"]: e for e in _all_events(store) if "undo" not in e}
    if eid not in evs:
        raise NamesError("no such correction", "not_found")
    if eid in fold_corrections(list(evs.values()) + [
            e for e in _all_events(store) if "undo" in e])["undone"]:
        raise NamesError("that correction was already undone", "not_found")
    kind = evs[eid]["_kind"]
    new = _append(store, kind, {"undo": eid, "actor": actor or "person", "at": _now()})
    request(store)
    return dict({"undone": eid, "id": new}, **APPLYING)


def answer(store, proposal_id: Any, outcome: str, actor: str) -> Dict[str, Any]:
    """The person's answer to an AI app's proposal: approved -> the correction in force (a new
    event naming the proposal); declined -> the proposal is undone."""
    try:
        pid = int(proposal_id)
    except (TypeError, ValueError):
        raise NamesError("id must be a proposal's id") from None
    p = next((x for x in pending(store) if x["id"] == pid), None)
    if p is None:
        raise NamesError("no such proposal waiting", "not_found")
    if outcome == "approved":
        return record(store, p["kind"], p["a"], p["b"], actor, proposal=pid)
    if outcome == "declined":
        return undo(store, pid, actor)
    raise NamesError("outcome must be approved or declined")


def expansion_terms(store, query: str, limit: int = 10) -> List[str]:
    """Search: the other `same` forms of the names a query writes that the book knows and that are
    NOT entities (entities expand through the linker already). Unambiguous groups only; a group's
    forms are added only when the query names it by at least two words or one capitalised word of
    four or more letters."""
    if not enabled():
        return []
    b = book(store)
    if not len(b):
        return []
    words = re.findall(r"[^\W_][\w&'’.\-]*", str(query or ""))
    low = " ".join(norm(query).split())
    out: List[str] = []
    seen: Set[str] = set()
    i = 0
    while i < len(words):
        hit = None
        for size in range(min(6, len(words) - i), 0, -1):
            phrase = " ".join(words[i:i + size]).rstrip(".")
            if size == 1 and not (len(phrase) >= 4 and phrase[:1].isupper()):
                continue
            gid = b.group_of(phrase)
            if gid is None or any(r[6] for r in b.same.get(gid, [])) or node(phrase) in b.defined_in:
                continue
            hit = (size, gid)
            break
        if hit is None:
            i += 1
            continue
        size, gid = hit
        for f in b.forms(gid):
            k = norm(f)
            if k in seen or k in low or len(k) < 3 or node(f) in b.defined_in:
                continue
            seen.add(k)
            out.append(f)
        i += size
    return out[:limit]


def moment(store) -> Optional[str]:
    """The cheap 'did anything the book reads move' stamp (log signature and table catalog), read
    without the store's write lock. None when it cannot be read."""
    if not _supported(store):
        return None
    try:
        with _reading(store) as rc:
            return _full_sig(store, rc)
    except sqlite3.Error:
        return None
