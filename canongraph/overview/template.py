"""cg294 item 1 - the adviser's own report TEMPLATE feeds nothing.

A deck or workbook of layout is full of placeholders ("[Target]", "X%", "$X", "Product A | Product B | Product C",
"H / M / L", "Lorem ipsum", "TBD", "Not Started", "Insert ... here") and, on some pages, example text left over from
other engagements. Read as the company's own document, it gave systems and customers that are nobody's. By rule, no
call: a document is a template when its placeholders are DENSE, counted as distinct placeholder forms against the
document's size:

  * several different forms (at least `MIN_FORMS`), on several different pages (`MIN_WINDOWS`; a page is a window of
    `WINDOW` characters, the text keeps no page marks), a minimum count of placeholders and a minimum density per
    thousand characters. One "TBD" in a real report is never enough.
  * a file name saying "shell", "template", "skeleton" or "draft v0" lowers each bar but is not enough alone.
  * a LATER VERSION of a template (the same deck, the project's name filled in, the placeholders still dense) is a
    template too: a document whose file name is the same deck's by its stem needs only the lowered bar.
  * a real report that grew out of the template (placeholders mostly gone) is not one.

The plan gives it the kind "template" (`plan.NO_FEED`); every section's reader takes its documents from the plan.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

WINDOW = 1500
MAX_CHARS = 600_000
STRONG = {"forms": 4, "windows": 4, "hits": 12, "density": 0.5, "spread": 0.6}  # density: placeholders per 1000 characters
HINTED = {"forms": 3, "windows": 3, "hits": 6, "density": 0.25, "spread": 0.4}
# cg295: `spread` - the share of the document's pages that hold a placeholder. A real report whose appendix holds a
# few blank forms (all of its placeholders in its last pages) is no template; a template has them on most pages.

# cg295: the same placeholders in German, French and Spanish templates too
_BRACKET = re.compile(r"(?i)\[\s*(?:target|client|company|customer|project(?: name)?|name|date|business|subject|vendor|"
                      r"supplier|product(?: [a-c])?|insert[^\]\n]{0,40}|logo|month|year|quarter|x{1,4}|tbd|tbc|"
                      r"zielunternehmen|zielgesellschaft|unternehmen|kunde|firma|datum|einf\u00fcgen[^\]\n]{0,40}|"
                      r"soci\u00e9t\u00e9|societe|cible|entreprise|ins\u00e9rer[^\]\n]{0,40}|empresa|cliente|fecha|insertar[^\]\n]{0,40})\s*\]")
_PCT = re.compile(r"(?<![\w.])X{1,3}(?:\.X{1,2})?\s?%")
_MONEY = re.compile(r"[$€£]\s?X{1,3}(?:\.X{1,2})?\s?(?:[mkb]n?|million|billion)?(?![A-Za-z])"
                    r"|(?<![\w.])X{1,3}(?:[.,]X{1,2})?\s?(?:Mio\.?\s?|Mrd\.?\s?|k)?(?:€|EUR)(?![A-Za-z])")
_XX = re.compile(r"(?<![\w$€£.])(?:XX{1,2}|X\.X)(?![\w%])")
_PRODUCT = re.compile(r"\b(?:Product|Produkt|Produit|Producto) ([A-C])\b")
_HML = re.compile(r"\bH\s?/\s?M\s?/\s?[LN]\b")
_LOREM = re.compile(r"(?i)\blorem ipsum\b")
_TBD = re.compile(r"(?<![\w])TBD(?![\w])")
_NOT_STARTED = re.compile(r"\b(?:Not Started|Nicht begonnen|Non commenc\u00e9|No iniciado)\b")
_INSERT = re.compile(r"(?i)\binsert\b[^.\n]{0,50}?\bhere\b|\bhier\s+einf\u00fcgen\b|\bins\u00e9rer\b[^.\n]{0,50}?\bici\b|"
                     r"\binsertar\b[^.\n]{0,50}?\baqu\u00ed\b")
_CLICK = re.compile(r"(?i)\bclick to (?:add|edit)\b")

# cg295: "TBD" and "Not Started" are both a tracker's status cells: ONE form, so a request list whose rows are
# mostly "Not Started" / "TBD" never counts them as two different placeholders
_FORMS = (("bracket", _BRACKET), ("percent", _PCT), ("money", _MONEY), ("xx", _XX), ("hml", _HML), ("lorem", _LOREM),
          ("status", _TBD), ("status", _NOT_STARTED), ("insert", _INSERT), ("click", _CLICK))

_NAME_HINT = re.compile(r"(?i)(?<![^\W_])(?:v?shell|templates?|skeleton|draft[ _-]?v0)(?![^\W_])")
_VERSION = re.compile(r"(?i)(?<![^\W_])(?:v\d+|vshell|v0|final|draft|copy|shell|template|skeleton)(?![^\W_])")


def name_hint(name: Any) -> bool:
    return bool(_NAME_HINT.search(str(name or "")))


def stem(name: Any) -> str:
    """The deck's name without its extension, the version marks and the project's code name ("Project Fern")."""
    t = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", str(name or "").replace("\\", "/").rsplit("/", 1)[-1])
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    t = _VERSION.sub(" ", t)
    t = re.sub(r"(?i)\bproject\s+[A-Za-z]+\b", " ", t)
    return " ".join(re.findall(r"[^\W\d_]+", t.casefold()))


def analyse(text: str) -> Dict[str, Any]:
    """{forms: set of placeholder forms, hits, windows, windows_hit, density per 1000 characters}."""
    text = str(text or "")[:MAX_CHARS]
    n = max(1, len(text))
    forms: Set[str] = set()
    hits = 0
    hit_windows: Set[int] = set()
    for name, rx in _FORMS:
        got = list(rx.finditer(text))
        if not got:
            continue
        forms.add(name)
        hits += len(got)
        hit_windows.update(m.start() // WINDOW for m in got)
    prod = list(_PRODUCT.finditer(text))
    if len({m.group(1) for m in prod}) >= 2:                      # a run "Product A | Product B | Product C"
        forms.add("product_abc")
        hits += len(prod)
        hit_windows.update(m.start() // WINDOW for m in prod)
    return {"forms": forms, "hits": hits, "windows": -(-n // WINDOW), "windows_hit": len(hit_windows),
            "density": hits / (n / 1000.0)}


def dense(a: Dict[str, Any], bar: Dict[str, Any]) -> bool:
    return (len(a["forms"]) >= bar["forms"] and a["windows_hit"] >= min(bar["windows"], a["windows"])
            and a["hits"] >= bar["hits"] and a["density"] >= bar["density"]
            and a["windows_hit"] >= bar.get("spread", 0) * a["windows"])


def _bar(name: Any, head: Any = "") -> Dict[str, Any]:
    """cg295: a file name saying template lowers the bar, except for a contract, agreement or other counterparty
    document: a draft agreement ("MSA draft v0") is full of "[Company]" and "[Date]" blanks and is still the deal's."""
    if not name_hint(name):
        return STRONG
    try:
        from .subject import counterparty_document
        if counterparty_document({"name": str(name or ""), "head": str(head or "")}):
            return STRONG
    except Exception:  # noqa: BLE001
        pass
    return HINTED


def is_template(name: Any, text: str) -> bool:
    return dense(analyse(text), _bar(name, str(text or "")[:4000]))


def person_kept(store) -> Set[str]:
    """cg295: the documents the person pinned as key or said are about the company: never a template (the person's
    word wins over the rule). Read from the store, so every plan (the Overview's and the pages') honours it."""
    out: Set[str] = set()
    try:
        from . import personal as PS
        out.update(PS.pins(store).get("add") or [])
        out.update(d for d, v in (PS.doc_about_words(store) or {}).items() if v.get("about") == "subject")
    except Exception:  # noqa: BLE001
        pass
    return out


def _text(store, doc_id: str) -> str:
    try:
        rows = store.query("SELECT substr(text, 1, ?) AS t FROM document WHERE doc_id = ?", (MAX_CHARS, doc_id))
    except Exception:  # noqa: BLE001
        return ""
    return str((rows[0]["t"] if rows else "") or "")


def find(store, docs: Iterable[Dict[str, Any]], skip: Iterable[str] = ()) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {"how": "placeholders", "why": str}} of the documents that are a template. `docs`: {doc_id, name,
    head}. Only a document whose opening shows a placeholder, or whose file name says template, is read whole.
    Never raises (a document that cannot be read is no template)."""
    out: Dict[str, Dict[str, Any]] = {}
    skip = set(skip) | person_kept(store)
    try:
        docs = [d for d in docs if d["doc_id"] not in skip]
        analysed: Dict[str, Dict[str, Any]] = {}
        for d in docs:
            hint = name_hint(d.get("name"))
            if not hint and not analyse(d.get("head") or "")["forms"]:
                continue
            a = analyse(_text(store, d["doc_id"]))
            analysed[d["doc_id"]] = a
            if dense(a, _bar(d.get("name"), d.get("head"))):
                out[d["doc_id"]] = {"how": "placeholders", "why": "a template (placeholders, not facts)"}
        if out:                                    # a later version of the same deck: the lowered bar is enough
            stems = {stem(d["name"]) for d in docs if d["doc_id"] in out and stem(d["name"])}
            for d in docs:
                did = d["doc_id"]
                if did in out or did not in analysed or stem(d["name"]) not in stems:
                    continue
                if dense(analysed[did], HINTED):
                    out[did] = {"how": "later version", "why": "a template (placeholders, not facts)"}
    except Exception:  # noqa: BLE001
        return out
    return out
