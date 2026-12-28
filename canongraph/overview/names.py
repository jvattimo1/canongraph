"""cg294 item 2 - a status word or a column heading is never a customer, vendor, system, product or person.

A template slide or a tracker holds cells such as "Not Started", "Notes", "In Progress", "Complete", "N/A": read
as a table of names they became customers and systems. ONE list, used by every section's reader. The name is
compared whole (a real name containing such a word, "Open Systems Ltd" or "Notes Bank", stays), after zero-width
and non-breaking characters are removed.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

STATUS_WORDS = frozenset({
    "not started", "notes", "note", "in progress", "complete", "completed", "n/a", "na", "n.a.", "not applicable",
    "tbd", "tba", "to be determined", "open", "closed", "yes", "no", "comments", "comment", "status", "owner",
    "on hold", "done", "pending", "name", "none", "n.a"})

# cg295: words that are also a real name ("Notes" a system some firms use, "Open" a product, "Status" a vendor): a
# table row named only that is dropped only when the same document also shows an unambiguous status word or a second
# such word (a tracker or a template slide), never on its own
AMBIGUOUS = frozenset({"notes", "note", "open", "closed", "status", "done", "pending", "complete", "completed"})

_INVISIBLE = re.compile("[​‌‍‎‏⁠﻿­‪-‮]")
_SPACES = re.compile(r"[\s    ]+")


def clean(name: Any) -> str:
    """The name folded for comparing: invisible characters out, spaces collapsed, edge punctuation off, lower case."""
    t = _INVISIBLE.sub("", str(name or ""))
    t = _SPACES.sub(" ", t).strip().strip(":;,.-_*|[]()\"'").strip()
    t = re.sub(r"\s*/\s*", "/", t)                     # cg295: "N / A" is "N/A"
    return t.casefold().replace("in-progress", "in progress")


def is_status_word(name: Any) -> bool:
    t = clean(name)
    if not t:
        return False
    return t in STATUS_WORDS or t.rstrip(".") in STATUS_WORDS


def _doc(r: Dict[str, Any]) -> Any:
    return r.get("doc_id") or (r.get("source") or {}).get("doc_id") or r.get("document")


def _name(r: Dict[str, Any], fields) -> Any:
    fl = r.get("fields") or {}
    return next((fl.get(f) for f in fields if fl.get(f)), None)


def status_documents(rows: Iterable[Dict[str, Any]], *fields: str) -> set:
    """cg295: the documents whose rows show a tracker's or a template's status words: an unambiguous one, or two
    different ambiguous ones."""
    amb: Dict[Any, set] = {}
    out = set()
    for r in rows:
        t = clean(_name(r, fields or ("name", "label")))
        if not t or not is_status_word(t):
            continue
        if t.rstrip(".") in AMBIGUOUS:
            amb.setdefault(_doc(r), set()).add(t.rstrip("."))
        else:
            out.add(_doc(r))
    return out | {d for d, ws in amb.items() if len(ws) >= 2}


def drop_rows(rows: Iterable[Dict[str, Any]], *fields: str, context: Iterable[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    """The table rows whose name field (the first of `fields` the row has) is not a status word or a heading. An
    ambiguous word (`AMBIGUOUS`) is dropped only in a document that shows status words (`status_documents` over the
    rows and `context`, rows of the same documents' other tables)."""
    rows = list(rows)
    docs = status_documents(rows + list(context or []), "name", "label", *fields)
    out = []
    for r in rows:
        nm = _name(r, fields)
        if nm is not None and is_status_word(nm):
            if clean(nm).rstrip(".") not in AMBIGUOUS or _doc(r) in docs:
                continue
        out.append(r)
    return out
