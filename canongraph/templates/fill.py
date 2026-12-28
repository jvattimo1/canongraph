"""The fill engine (deterministic, no model): a template + a JSON fill spec -> a real output file.

A fill spec::

    {"fields": {"<key>": <value>, ...},     # {{key}} tokens, content controls, bookmarks, cells
     "slides": [...],                       # pptx: new slides from layouts (see read(@template))
     "sources_slide": true,                 # pptx: a closing Sources slide (default: when cited)
     "sources_section": true,               # docx / text: a closing Sources list (default: when cited)
     "drop_template_slides": false,
     "source_marks": false,                 # no [n] on the pages (a deck: sources in the notes only)
     "version": "..."}                      # the sample version read(at="text") printed

`"p:<n>"` in fields rewrites one paragraph of a finished sample in place (`null` takes it out); see
pieces.py. A value is a string, a number, a list of bullets, or an object::

    {"text": "..."} | {"bullets": ["...", {"text": "...", "cites": [...]}]} | {"rows": [[...], ...]}
    | {"value": 0.12, "format": "0.0%"}   each with an optional "cites": ["doc · locator", {doc, loc, quote}]

Citations are numbered [1], [2] in the text and listed as speaker notes + a Sources slide (pptx),
a Sources list (docx / text) or cell comments + a Sources sheet (xlsx). The returned report says
what was filled, what was not (unfilled placeholders), what overflows, and what the formulas now
evaluate to (errors)."""
from __future__ import annotations

import copy
import html
import os
import re
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import grid, looks, pieces, wordtext
from .structure import TOKEN_RE

CiteCheck = Callable[[Dict[str, str]], Optional[str]]


# ── fields and citations ────────────────────────────────────────────────────────────────────

def parse_cite(c: Any) -> Optional[Dict[str, str]]:
    if isinstance(c, str):
        s = c.strip()
        if not s:
            return None
        if s.lower() in ("user", "the user"):
            return {"doc": "user", "loc": "", "quote": ""}
        parts = [p.strip() for p in re.split(r"\s+[·|]\s+", s, maxsplit=2)]
        d = {"doc": parts[0], "loc": parts[1] if len(parts) > 1 else "",
             "quote": parts[2].strip("\"“”") if len(parts) > 2 else ""}
        return d
    if isinstance(c, dict):
        doc = str(c.get("doc") or c.get("doc_id") or c.get("document") or "").strip()
        if not doc:
            return None
        return {"doc": doc, "loc": str(c.get("loc") or c.get("locator") or "").strip(),
                "quote": str(c.get("quote") or "").strip()}
    return None


_SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "mn": 1e6, "million": 1e6, "bn": 1e9, "b": 1e9,
           "billion": 1e9, "tn": 1e12, "trillion": 1e12, "%": 1.0, "bps": 0.01, "pp": 1.0}
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.,])([$\u20ac\u00a3]\s?)?(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(\.\d+)?"
                     r"(\s?(?:thousand|million|billion|trillion|bps|mm|mn|bn|tn|pp|k|m|b|%)(?![A-Za-z]))?"
                     r"(?![A-Za-z0-9\u00b2\u00b3]|[.,]\d)", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATES = re.compile(rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{2,4}}\b|\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}(?![a-z])"
                    rf"|\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?![\d,.]|[a-z])(?:,?\s+\d{{4}})?|\b{_MONTH}\s+\d{{1,2}},\s*\d{{4}}"
                    rf"|\b\d{{1,2}}:\d{{2}}\b|\[\d+\]", re.I)
# numbers that name a thing: "clause 14.2", "Phase 10", "ISO 27001", a list's own "12."
_LABELS = re.compile(r"\b(?:clause|section|phase|article|schedule|appendix|step|item|note|page|version|wave|iso(?:/iec)?)"
                     r"\s*\d+(?:[.-]\d+)*|(?m:^\s*\d{1,2}[.)](?=\s))", re.I)
_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORD = re.compile(rf"\b(?:({'|'.join(_TENS)})(?:[- ]({'|'.join(list(_WORDS)[1:10])}))?|({'|'.join(_WORDS)}))"
                   r"\b(\s+years?\b)?", re.I)
_PARTS = {"one half": .5, "a half": .5, "one third": 1 / 3, "a third": 1 / 3, "two thirds": 2 / 3,
          "one quarter": .25, "a quarter": .25, "three quarters": .75}
# the quote (or the text) says its figures are in thousands or millions
_HEADED = re.compile(r"000s?\b|[$\u20ac\u00a3]\s?(?:m|k|bn|mn)\b|\b(?:thousands|millions|billions)\b|"
                     r"\(\s?[$\u20ac\u00a3]?\s?(?:m|k|mn|bn)\s?\)", re.I)


def _plain(s: str) -> str:
    """The same figures written one way: "398 000", "1'234" and "1.234,56" become comma groups,
    "per cent" becomes "%", and both ends of "$1.2-1.5m" carry the unit."""
    s = re.sub(r"\b\d{1,3}(?:\.\d{3})+,\d+\b|\b\d{1,3}(?:\.\d{3}){2,}\b",
               lambda m: m[0].replace(".", "\x00").replace(",", ".").replace("\x00", ","), s)
    s = re.sub(r"\b\d{1,2}(?:,\d{2})+,\d{3}\b", lambda m: f"{int(m[0].replace(',', '')):,}", s)
    s = re.sub(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f'\u2019]\d{3})+(?!\d)", lambda m: re.sub(r"\D", ",", m[0]), s)
    s = re.sub(r"\s*(?:\bper ?cent\b)", "%", s, flags=re.I)
    s = re.sub(r"\s*\bpercentage points?\b", "pp", s, flags=re.I)
    return re.sub(r"(\d+(?:\.\d+)?)(\s?[-\u2013]\s?[$\u20ac\u00a3]?\d+(?:\.\d+)?)\s?(%|(?:million|billion|bn|mn|m|k)\b)",
                  r"\1\3\2\3", s, flags=re.I)


def figures_not_in(text: str, quote: str) -> List[str]:
    """The figures of `text` that `quote` does not give, allowing rounding ($398k, 0.4m for 398,000;
    a round whole number within 2%), a table's scale (398 under "$000") and figures said in words.
    Years, dates, labels (FY26, Q3, clause 4) and small counts are not figures."""
    text, quote = _plain(text), _plain(quote)
    given = []                                    # (value, unit, stated scale or grouped digits)
    for m in _NUMBER.finditer(quote):
        unit = (m.group(4) or "").strip().lower()
        scale = _SCALES.get(unit)
        given.append((float(m.group(2).replace(",", "") + (m.group(3) or "")) * (scale or 1), unit,
                      scale is not None or "," in m.group(2)))
    for m in _WORD.finditer(quote):
        n = _TENS[m[1].lower()] + _WORDS.get((m[2] or "").lower(), 0) if m[1] else _WORDS[m[3].lower()]
        given.append((n, "", False))
        if m[4]:
            given.append((n * 12, "", False))
    given += [(v * 100, "%", True) for w, v in _PARTS.items() if re.search(rf"\b{w}\b", quote, re.I)]
    headed, text_headed = bool(_HEADED.search(quote)), bool(_HEADED.search(text))
    out = []
    for m in _NUMBER.finditer(_LABELS.sub(" ", _DATES.sub(" ", re.sub(r"[$\u20ac\u00a3]?\s?'?000s?\b(?!,)(?=\))", " ", text)))):
        cur, whole, dec, suffix = m.groups()
        digits = whole.replace(",", "")
        value = float(digits + (dec or ""))
        if not (cur or dec or suffix or "," in whole):
            if value < 10 or 1900 <= value <= 2100:
                continue
        unit = (suffix or "").strip().lower()
        scale = _SCALES.get(unit, 1)
        zeros = 0 if dec else len(digits) - len(digits.rstrip("0"))
        step = (10 ** -(len(dec) - 1) if dec else 10 ** zeros) * scale
        value *= scale
        ok = False
        for q, q_unit, plain_scaled in given:
            factors = [1]
            if unit in ("%", "bps", "pp"):
                factors.append(100)                       # 0.4 for 40%
            elif q_unit == "%" and not unit and not cur:
                factors.append(0.01)                      # 40% for 0.4
            if not plain_scaled and headed:               # a bare "398" in a quote headed in thousands
                factors += [1e3, 1e6]
            if not unit and "," not in whole and (not cur or text_headed) and q >= 1000:
                factors += [1e-3, 1e-6]                   # "398" in a table headed in thousands
            for f in factors:
                diff = abs(q * f - value)
                near = diff <= step / 2 + 1e-9
                if near and zeros:                        # "about 400,000": rounding, within 2%
                    near = diff <= abs(q * f) * 0.02 and (unit or cur or value >= 100 or not diff)
                ok = ok or near
        if not ok:
            out.append(m.group(0).strip())
    return out


class Book:
    """Citation numbering shared by one fill: [n] -> (doc, loc, quote)."""

    def __init__(self, check: Optional[CiteCheck] = None):
        self.items: List[Dict[str, str]] = []
        self._ix: Dict[Tuple[str, str], int] = {}
        self.check = check
        self.warnings: List[str] = []
        self.problems: List[str] = []          # what stops an output being "ok"
        self.off_quote: List[str] = []         # figures to look at: often worked out, so never a failure
        self._seen: set = set()
        self.marks = True                      # [n] in the text

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def add(self, cites: Any) -> List[int]:
        out: List[int] = []
        for raw in (cites or []):
            c = parse_cite(raw)
            if c is None:
                self.problem(f"unreadable citation {str(raw)[:60]!r}")
                continue
            key = (c["doc"], c["loc"])
            new = key not in self._ix
            if new:
                self.items.append(dict(c, quote=""))
                self._ix[key] = len(self.items)
            n = self._ix[key]
            said = (key, c["quote"])
            if said not in self._seen:
                self._seen.add(said)
                prob = self.check(c) if self.check and c["doc"] != "user" else None
                if new:
                    self.items[n - 1]["doc"] = c["doc"]          # the checker names the document in full
                if prob:
                    self.problem(f"[{n}] {c['doc']}: {prob}")
                if not (prob and "quoted words" in prob) and not self.items[n - 1]["quote"]:
                    self.items[n - 1]["quote"] = c["quote"]
            if self._ix[key] not in out:
                out.append(self._ix[key])
        return out

    def figures(self, text: str, cites: Any) -> None:
        """List the figures in cited text that its quotes do not give."""
        quotes = [c["quote"] for c in map(parse_cite, cites or []) if c and c["quote"]]
        if not quotes:
            return
        missing = figures_not_in(text, " ".join(quotes))
        if missing:
            said = (f"{', '.join(missing[:4])} is not in the quote cited for it (\u201c{quotes[0][:80]}\u201d): "
                    "fine if it was worked out from it, otherwise check it")
            if said not in self.off_quote:
                self.off_quote.append(said)

    def marker(self, nums: List[int]) -> str:
        return " " + "".join(f"[{n}]" for n in nums) if nums and self.marks else ""

    def label(self, n: int) -> str:
        c = self.items[n - 1]
        who = "the user (said in session)" if c["doc"] == "user" else c["doc"]
        s = (f"[{n}] " if self.marks else "") + who + (f" · {c['loc']}" if c["loc"] else "")
        if c["quote"]:
            s += f" — “{c['quote'][:200]}”"
        return s


class F:
    """One normalized field value."""

    def __init__(self, raw: Any):
        self.text: Optional[str] = None
        self.bullets: List[Tuple[str, Any]] = []
        self.rows: Optional[List[Any]] = None
        self.value: Any = None
        self.fmt: Optional[str] = None
        self.cites: List[Any] = []
        self.overwrite = False
        if isinstance(raw, dict):
            self.cites = list(raw.get("cites") or ([] if not raw.get("cite") else [raw["cite"]]))
            self.fmt = raw.get("format")
            self.overwrite = bool(raw.get("overwrite_formula"))
            if "rows" in raw:
                self.rows = list(raw["rows"] or [])
            if "bullets" in raw:
                self._bul(raw["bullets"])
            if "value" in raw:
                self.value = raw["value"]
            if "text" in raw:
                self.text = None if raw["text"] is None else str(raw["text"])
        elif isinstance(raw, (list, tuple)):
            self._bul(raw)
        elif isinstance(raw, bool) or raw is None:
            self.text = "" if raw is None else str(raw)
        elif isinstance(raw, (int, float)):
            self.value = raw
        else:
            self.text = str(raw)

    def _bul(self, items):
        for it in items or []:
            if isinstance(it, dict):
                self.bullets.append((str(it.get("text", "")), it.get("cites") or []))
            else:
                self.bullets.append((str(it), []))

    def number_text(self) -> str:
        return fmt_number(self.value, self.fmt)

    def scalar(self) -> str:
        if self.text is not None:
            return self.text
        if self.value is not None:
            return self.number_text()
        if self.bullets:
            return "; ".join(t for t, _c in self.bullets)
        return ""


def fmt_number(v: Any, fmt: Optional[str] = None) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)
    if fmt:
        try:
            m = re.match(r"^(.*?)(#,##)?0(?:\.(0+))?(%?)(.*)$", fmt)
            if m and ("0" in fmt) and not fmt.startswith(("{", ",", ".")) and ":" not in fmt:
                dec = len(m.group(3) or "")
                pct = bool(m.group(4))
                x = v * 100 if pct else v
                body = f"{x:,.{dec}f}" if m.group(2) else f"{x:.{dec}f}"
                return f"{m.group(1)}{body}{'%' if pct else ''}{m.group(5)}"
            return format(v, fmt)
        except (ValueError, TypeError):
            pass
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    return str(round(v, 6)) if isinstance(v, float) else str(v)


def norm_fields(spec: Dict[str, Any]) -> Dict[str, F]:
    out: Dict[str, F] = {}
    for k, v in (spec.get("fields") or {}).items():
        out[str(k).strip()] = F(v)
    return out


class Report:
    def __init__(self):
        self.filled: List[str] = []
        self.unused_keys: List[str] = []
        self.unfilled: List[str] = []
        self.overflow: List[str] = []
        self.formula_errors: List[Dict[str, str]] = []
        self.warnings: List[str] = []
        self.uncited: List[str] = []
        self.computed: Dict[str, Any] = {}
        self.notes: List[str] = []
        self.left: List[str] = []              # template content the fill did not replace
        self.problems: List[str] = []
        # pictures and charts of the sample in the file; "look" = what else, or which of them, needs a person
        self.kept: Dict[str, int] = {"pictures": 0, "charts": 0, "look": 0}
        self.cannot: Optional[List[str]] = None   # sample content this tool cannot change (None: not looked for)

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def mark(self, key: str) -> None:
        if key not in self.filled:
            self.filled.append(key)

    def as_dict(self, book: Book) -> Dict[str, Any]:
        bad = list(dict.fromkeys(book.problems + self.problems))
        warns = bad + list(self.warnings) + list(book.warnings)
        why = [f"{len(v)} {what}" for v, what in (
            (self.unfilled, "left unfilled"), (self.unused_keys, "keys matched nothing"),
            (self.overflow, "will not fit"), (self.formula_errors, "formula errors"),
            (book.problems, "citation problems"), (self.problems, "other problems (see warnings)")) if v]
        return {"ok": not why, "reason": "; ".join(why), "left_as_in_template": self.left, "filled": self.filled,
                "unfilled": self.unfilled, "unused_keys": self.unused_keys,
                "overflow": self.overflow, "formula_errors": self.formula_errors,
                "figures_not_in_quote": book.off_quote,
                "warnings": warns, "uncited": self.uncited, "citations": len(book.items),
                "computed": self.computed, "notes": self.notes,
                **({} if self.cannot is None else {"cannot_change": self.cannot, "kept": self.kept})}


# ── token replacement across runs (shared by pptx and docx) ────────────────────────────────

def replace_in_runs(runs, fn: Callable[[str], Optional[str]]) -> bool:
    """Replace each {{key}} for which fn(key) returns text, whatever runs it is split across; the
    replacement takes the formatting of the run the token starts in."""
    runs = list(runs)
    if not runs:
        return False
    full = "".join(r.text for r in runs)
    todo = []
    for m in TOKEN_RE.finditer(full):
        rep = fn(m.group(1).strip())
        if rep is not None:
            todo.append((m.start(), m.end(), rep))
    for start, end, rep in reversed(todo):
        pos = 0
        first = True
        for r in runs:
            t = r.text
            s, e = pos, pos + len(t)
            pos = e
            if e <= start or s >= end:
                if not (first and s <= start < e):
                    if e <= start:
                        continue
                    if s >= end:
                        break
            if s <= start < e or (start == e and first and r is runs[-1]):
                lead = t[:start - s]
                tail = t[end - s:] if end <= e else ""
                r.text = lead + rep + tail
                first = False
            elif s < end and e > start:
                r.text = t[end - s:] if end < e else ""
    return bool(todo)


def set_paragraph_text(p, text: str) -> None:
    runs = list(p.runs)
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r._r.getparent().remove(r._r)
    else:
        p.add_run().text = text


def _resolver(fields: Dict[str, F], book: Book, rep: Report, on_cites: Callable[[List[int]], None],
              used: set, alone: Optional[str] = None):
    """The token function: key -> text (with [n] markers), or None if the spec has no such key."""
    def fn(key: str) -> Optional[str]:
        f = fields.get(key)
        if f is None or f.rows is not None and f.text is None and f.value is None and not f.bullets:
            return None
        used.add(key)
        rep.mark(key)
        nums = book.add(f.cites)
        on_cites(nums)
        text = f.scalar()
        if f.bullets:
            for t, cs in f.bullets:
                on_cites(book.add(cs))
                book.figures(t, cs)
        else:
            book.figures(text, f.cites)
        if not nums and not f.cites:
            if key not in rep.uncited and not (f.bullets and all(c for _t, c in f.bullets)):
                rep.uncited.append(key)
        return text + book.marker(nums)
    return fn


def _fill_paragraph(p, wrap, fields, book, rep, on_cites, used, runs_of=lambda p: p.runs) -> None:
    """One paragraph: a whole-paragraph {{key}} with bullets becomes one paragraph per bullet
    (cloned, so list style and formatting carry); any other token is replaced in place."""
    text = "".join(r.text for r in runs_of(p))
    if "{{" not in text:
        return
    m = TOKEN_RE.fullmatch(text.strip())
    if m:
        f = fields.get(m.group(1).strip())
        if f is not None and len(f.bullets) > 1 or (f is not None and f.bullets and
                                                    f.text is None and f.value is None):
            key = m.group(1).strip()
            used.add(key)
            rep.mark(key)
            field_nums = book.add(f.cites)
            on_cites(field_nums)
            pristine = copy.deepcopy(p._p)
            paras = [p]
            anchor = p._p
            for _ in f.bullets[1:]:
                clone = copy.deepcopy(pristine)
                anchor.addnext(clone)
                anchor = clone
                paras.append(wrap(clone))
            for i, (para, (btxt, bc)) in enumerate(zip(paras, f.bullets)):
                nums = book.add(bc)
                book.figures(btxt, bc)
                if i == len(f.bullets) - 1:
                    nums = nums + [n for n in field_nums if n not in nums]
                on_cites(nums)
                if not nums and not f.cites and key not in rep.uncited:
                    rep.uncited.append(key)
                replace_in_runs(runs_of(para), lambda k, t=btxt + book.marker(nums): t)
            return
    replace_in_runs(runs_of(p), _resolver(fields, book, rep, on_cites, used))


def _cell_number(v: Any) -> str:
    """A number as a table shows it: thousands separated, except what reads as a year."""
    text = fmt_number(v)
    if isinstance(v, (int, float)) and abs(v) >= 1000 and not (isinstance(v, int) and 1900 <= v <= 2100):
        whole, dot, dec = text.partition(".")
        if whole.lstrip("-").isdigit():
            text = f"{int(whole):,}{dot}{dec}"
    return text


def _cell_text(v: Any, book: Book, on_cites) -> str:
    if isinstance(v, dict):
        f = F(v)
        nums = book.add(f.cites)
        on_cites(nums)
        text = f.scalar() if f.text is not None or f.value is None or f.fmt else _cell_number(f.value)
        book.figures(text, f.cites)
        return text + book.marker(nums)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return _cell_number(v)
    return "" if v is None else str(v)


def _unmerge_down(trs) -> bool:
    """Split vertical merges in the rows being filled, so each row keeps its own label."""
    split = False
    for tr in trs:
        for el in list(tr.iter()):
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "vMerge" and el.tag.startswith("{%s}" % W_NS):
                el.getparent().remove(el)
                split = True
            elif tag == "tc" and not el.tag.startswith("{%s}" % W_NS):
                for a in ("rowSpan", "vMerge"):
                    split |= el.attrib.pop(a, None) is not None
    return split


def _heading(text: str) -> str:
    """A heading as the template words it: "Cost [USD]" stays, the [1] added to cite the table does not."""
    return re.sub(r"(?:\s+(?:\[\d+\])+)+\s*$", "", text)


def _row_values(row: Any, i: int, names: List[str], heads: List[str], rep, where: str) -> List[Any]:
    """One row as a list, a value per column: a row may be a list, or {column name: value}."""
    if isinstance(row, dict) and not set(row) <= {"value", "text", "format", "cites", "cite"}:
        given = {" ".join(str(k).split()).casefold(): v for k, v in row.items()}
        unknown = [str(k) for k in row if " ".join(str(k).split()).casefold() not in heads]
        if unknown:
            rep.problem(f"{where}: no column is called {', '.join(unknown[:4])}, so those values were NOT "
                        f"written; use {', '.join(names)}")
        vague = [str(k) for k in row if heads.count(" ".join(str(k).split()).casefold()) > 1]
        if vague:
            rep.problem(f"{where}: more than one column is headed {', '.join(vague[:4])}, so values sent by that "
                        "name were NOT written; send the rows as lists, one value per column")
        return [given.get(h) if heads.count(h) == 1 else None for h in heads]
    cells = list(row) if isinstance(row, (list, tuple)) else [row]
    if any(v not in (None, "") for v in cells[len(names):]):
        rep.problem(f"{where}: it has {len(names)} columns, so the extra values of row {i + 1} were NOT written; "
                    f"send {len(names)} per row")
    return cells[:len(names)]


def _fill_rows(tr_parent_append, trs, header_rows: int, rows: List[Any], set_cell, book, on_cites, rep,
               where: str, names: List[str]) -> None:
    """Fill data rows below the header; clone the last body row when more are needed, drop surplus."""
    heads = [" ".join(t.split()).casefold() for t in names]
    rows = [_row_values(row, i, names, heads, rep, where) for i, row in enumerate(rows)]
    body = trs()[header_rows:]
    if not body:
        raise ValueError("the table has no body row to copy")
    keep = None                                   # a total row that stays at the end, outside the data
    if looks.special_last_row(body):
        last = body[-1]
        first = rows[-1][0] if rows and isinstance(rows[-1], (list, tuple)) and rows[-1] else None
        if looks.is_total_label(first):
            keep = last
        else:
            if looks.is_total_label(looks.row_text(last)) and rows:
                rep.notes.append(f"{where}: the template's total row was dropped because no total row was "
                                 "given (end the rows with one to keep it)")
        last.getparent().remove(last)
        body = body[:-1]
    proto = copy.deepcopy(body[-1])
    data = len(rows) - (1 if keep is not None else 0)
    while len(trs()) - header_rows < data:
        tr_parent_append(copy.deepcopy(proto))
    while len(trs()) - header_rows > max(data, 0):
        extra = trs()[-1]
        extra.getparent().remove(extra)
    if keep is not None:
        tr_parent_append(keep)
    cut = False
    for i, tr in enumerate(trs()[:header_rows]):
        for tc in tr:
            span = int(tc.get("rowSpan", "1"))
            if span > header_rows - i:
                cut = True
                if header_rows - i > 1:
                    tc.set("rowSpan", str(header_rows - i))
                else:
                    del tc.attrib["rowSpan"]
    if _unmerge_down(trs()[header_rows:]) or cut:
        rep.notes.append(f"{where}: cells merged down the rows were split so each row keeps its own label")
    for i, cells in enumerate(rows):
        for j in range(len(names)):                    # every cell, so nothing of the sample stays
            set_cell(header_rows + i, j, _cell_text(cells[j] if j < len(cells) else None, book, on_cites))


def _mark_header(tr, marker: str) -> None:
    """The table's own sources, as [n] on its first header cell."""
    for tc in tr:
        ts = [e for e in tc.iter() if e.tag.rsplit("}", 1)[-1] == "t" and e.text]
        if ts:
            ts[-1].text += marker
            if "wordprocessingml" in ts[-1].tag:
                ts[-1].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            return


# ── pptx ────────────────────────────────────────────────────────────────────────────────────

def _iter_shapes(shapes):
    for sh in shapes:
        yield sh
        if sh.shape_type is not None and str(sh.shape_type).startswith("GROUP") and hasattr(sh, "shapes"):
            yield from _iter_shapes(sh.shapes)


_SKIP_PH = ("DATE", "FOOTER", "SLIDE_NUMBER")
_ph_type = looks.ph_type


def _find_layout(prs, ref: Any):
    lays = list(prs.slide_layouts)
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        i = int(ref)
        if 0 <= i < len(lays):
            return lays[i]
    for lay in lays:
        if lay.name.strip().casefold() == str(ref).strip().casefold():
            return lay
    for lay in lays:
        if str(ref).strip().casefold() in lay.name.casefold():
            return lay
    return None


def _find_ph(slide, key: Any):
    k = str(key).strip()
    kl = k.casefold()
    shapes = list(_iter_shapes(slide.shapes))
    if kl == "title":
        return slide.shapes.title
    if kl == "body":
        for sh in shapes:
            if sh.is_placeholder and _ph_type(sh) in ("BODY", "OBJECT", "SUBTITLE") and sh.has_text_frame:
                return sh
        return None
    if k.isdigit():
        for sh in shapes:
            if sh.is_placeholder and sh.placeholder_format.idx == int(k):
                return sh
    for sh in shapes:
        if sh.name.casefold() == kl:
            return sh
    return None


def _set_frame(tf, f: F, book: Book, on_cites) -> None:
    nums = book.add(f.cites)
    on_cites(nums)
    items: List[str] = []
    if f.bullets:
        for i, (t, cs) in enumerate(f.bullets):
            n = book.add(cs)
            on_cites(n)
            book.figures(t, cs)
            if i == len(f.bullets) - 1:
                n = n + [x for x in nums if x not in n]
            items.append(t + book.marker(n))
    else:
        items = [f.scalar() + book.marker(nums)]
        book.figures(f.scalar(), f.cites)
    paras = list(tf.paragraphs)
    p0 = paras[0]
    for extra in paras[1:]:
        extra._p.getparent().remove(extra._p)
    pristine = copy.deepcopy(p0._p)
    set_paragraph_text(p0, items[0])
    anchor = p0._p
    from pptx.text.text import _Paragraph
    for it in items[1:]:
        clone = copy.deepcopy(pristine)
        anchor.addnext(clone)
        anchor = clone
        set_paragraph_text(_Paragraph(clone, p0._parent), it)


def _say_kept(before, after, rep: Report) -> None:
    line = pieces.kept(before, after)
    if line:
        rep.left.append(line)


def _too_full(prs) -> Dict[Any, int]:
    """The boxes that look too full in the sample itself, with the length of their text: the estimate is
    rough, and a person was content with them."""
    return {sh._element: len(sh.text_frame.text) for slide in prs.slides for sh in _iter_shapes(slide.shapes)
            if looks.has_text(sh) and sh.text_frame.text.strip()
            and looks.text_overflow(sh, slide, prs)}


def _part_finder(prs):
    """The part a paragraph of a deck is in (where a link's address is kept)."""
    tops = {}
    for sl in prs.slides:
        tops[sl._element] = sl.part
        if sl.has_notes_slide:
            tops[sl.notes_slide._element] = sl.notes_slide.part
        for base in (sl.slide_layout, sl.slide_layout.slide_master):
            tops[base._element] = base.part
    return lambda u: next((tops[a] for a in u.el.iterancestors() if a in tops), None)


def fill_pptx(path: str, out: str, spec: Dict[str, Any], book: Book, rep: Report) -> None:
    from pptx import Presentation
    from pptx.text.text import _Paragraph
    prs = Presentation(path)
    fields = norm_fields(spec)
    edits = pieces.Edits(spec, fields)
    used: set = set()
    slide_nums: Dict[int, List[int]] = {}
    cur = {"i": 0}

    def on_cites(nums):
        for n in nums:
            lst = slide_nums.setdefault(cur["i"], [])
            if n not in lst:
                lst.append(n)

    chrome = looks.chrome_of(prs)
    originals = [] if spec.get("drop_template_slides") else list(prs.slides._sldIdLst)
    moves: Dict[Any, int] = {}

    def finish_new(slide):
        for el in looks.add_chrome(slide, chrome):
            fill_xml(el, _resolver(fields, book, rep, on_cites, used))
    if spec.get("drop_template_slides"):
        ids = prs.slides._sldIdLst
        for sid in list(ids):
            prs.part.drop_rel(sid.rId)
            ids.remove(sid)
    from lxml import etree
    from .parts import fill_xml, scan_tokens
    before = pieces.of_deck(prs) if edits or (spec.get("version") and not scan_tokens(path, "pptx")) else []
    full = _too_full(prs) if edits else {}
    tables = {sh._element: etree.tostring(sh._element) for slide in prs.slides for sh in _iter_shapes(slide.shapes)
              if getattr(sh, "has_table", False) and sh.has_table}
    def cite_on(nums, si):
        cur["i"] = si
        on_cites(nums)
    pieces.rewrite(before, edits, "pptx", book, rep, cite_on, _part_finder(prs) if edits.links else lambda _u: None)
    # 1. tokens and tables on the slides already there
    for si, slide in enumerate(prs.slides, 1):
        cur["i"] = si
        for sh in _iter_shapes(slide.shapes):
            if getattr(sh, "has_table", False) and sh.has_table:
                key = f"table:{sh.name}"
                f = fields.get(key)
                tbl = sh.table
                if f is not None and f.rows is not None:
                    used.add(key)
                    rep.mark(key)
                    nums = book.add(f.cites)
                    on_cites(nums)
                    if nums:
                        _mark_header(tbl._tbl.tr_lst[0], book.marker(nums))
                    if not f.cites:
                        rep.uncited.append(key)
                    def set_cell(r, c, txt, t=tbl, where=f"slide {si}: table '{sh.name}'"):
                        if c >= len(t.columns):
                            return
                        cell = t.cell(r, c)
                        if cell.is_spanned:
                            if txt:
                                rep.problem(f"{where}: row {r} has cells merged across columns, so "
                                            f"\u201c{txt[:30]}\u201d was not placed; "
                                            "send it in the first of those columns")
                            return
                        first = cell.text_frame.paragraphs[0]
                        for extra in cell.text_frame.paragraphs[1:]:
                            extra._p.getparent().remove(extra._p)
                        for x in [x for x in first._p if x.tag.rsplit("}", 1)[-1] in ("br", "fld")]:
                            first._p.remove(x)
                        set_paragraph_text(first, txt)
                    _fill_rows(tbl._tbl.append, lambda t=tbl: t._tbl.tr_lst, 1, f.rows, set_cell, book, on_cites,
                               rep, f"slide {si}: table '{sh.name}'",
                               [_heading(c.text) for c in tbl.rows[0].cells])
                else:
                    for row in tbl.rows:
                        for cell in filter(looks.has_body, row.cells):
                            for p in cell.text_frame.paragraphs:
                                replace_in_runs(p.runs, _resolver(fields, book, rep, on_cites, used))
                continue
            if getattr(sh, "has_chart", False) and sh.has_chart:
                fill_xml(sh.chart._chartSpace, _resolver(fields, book, rep, on_cites, used))
                continue
            if looks.has_text(sh):
                for p in list(sh.text_frame.paragraphs):
                    _fill_paragraph(p, lambda el, par=p: _Paragraph(el, par._parent), fields, book, rep,
                                    on_cites, used)
        if slide.has_notes_slide:
            for p in slide.notes_slide.notes_text_frame.paragraphs:
                replace_in_runs(p.runs, _resolver(fields, book, rep, on_cites, used))
    # 2. new slides (and edits to named shapes on existing ones)
    for item in spec.get("slides") or []:
        if not isinstance(item, dict):
            rep.warnings.append("a slides entry is not an object")
            continue
        if item.get("slide") is not None:
            n = int(item["slide"])
            if not 1 <= n <= len(prs.slides):
                rep.warnings.append(f"slide {n} does not exist")
                continue
            slide = prs.slides[n - 1]
            si = n
        else:
            lay = _find_layout(prs, item["layout"]) if item.get("layout") is not None else looks.text_layout(prs)
            if lay is None:
                rep.warnings.append(f"no layout {item.get('layout')!r}")
                continue
            slide = prs.slides.add_slide(lay)
            si = len(prs.slides)
        cur["i"] = si
        if item.get("slide") is None:
            finish_new(slide)
            if item.get("after") is not None and originals:
                after = int(item["after"])
                if 0 <= after <= len(originals):
                    moves[prs.slides._sldIdLst[-1]] = after
                else:
                    rep.warnings.append(f"after: {after} is not a template slide; the slide was added at the end")
        phs = dict(item.get("placeholders") or {})
        for k in ("title", "body"):
            if k in item:
                phs.setdefault(k, item[k])
        touched: list = []
        for key, raw in phs.items():
            sh = _find_ph(slide, key)
            if sh is None or not getattr(sh, "has_text_frame", False):
                rep.unused_keys.append(f"slide {si}: {key}")
                continue
            f = F(raw)
            if f.rows is not None and f.text is None and f.value is None and not f.bullets:
                rep.unfilled.append(f"slide {si}: {key}: a table cannot be added to a new slide, so the rows "
                                    "were not placed (fill a table already on a template slide)")
                continue
            _set_frame(sh.text_frame, f, book, on_cites)
            if not f.cites and not any(c for _t, c in f.bullets) and str(key).casefold() != "title":
                rep.uncited.append(f"slide {si}: {key}")
            touched.append(sh._element)
            rep.mark(f"slide {si}: {key}")
        for c in item.get("cites") or []:
            on_cites(book.add([c]))
        if item.get("slide") is None:
            for sh in list(slide.placeholders):
                if not any(sh._element is e for e in touched) and _ph_type(sh) not in _SKIP_PH:
                    rep.unfilled.append(f"slide {si}: placeholder '{sh.name}' left empty (removed)")
                    sh._element.getparent().remove(sh._element)
        if item.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(item["notes"])
    # text the layouts and masters put on the slides ({{client}} in a footer line)
    cur["i"] = 0
    shown = {}
    for slide in prs.slides:
        lay = slide.slide_layout
        shown[lay.part] = lay
        shown[lay.slide_master.part] = lay.slide_master
    for base in shown.values():
        for sh in _iter_shapes(base.shapes):
            if not sh.is_placeholder and getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    replace_in_runs(p.runs, _resolver(fields, book, rep, on_cites, used))
    # 3. unused field keys
    edits.finish(rep)
    for key in fields:
        if key not in used and not key.startswith("table:"):
            rep.unused_keys.append(key)
        elif key.startswith("table:") and key not in used:
            rep.unused_keys.append(key)
    # 4. citations: speaker notes on each slide that cites, then a Sources slide
    for si, nums in slide_nums.items():
        if not nums or not 0 < si <= len(prs.slides):
            continue
        slide = prs.slides[si - 1]
        tf = slide.notes_slide.notes_text_frame
        prior = tf.text.strip()
        tf.text = (prior + "\n\n" if prior else "") + "Sources:\n" + "\n".join(book.label(n) for n in sorted(nums))
    if book.items and spec.get("sources_slide", True) and book.marks:
        lay = looks.text_layout(prs)
        labels = [book.label(i + 1) for i in range(len(book.items))]
        chunks, page = [labels], 0
        while page < len(chunks):
            from pptx.util import Pt
            s = prs.slides.add_slide(lay)
            finish_new(s)
            body = next((sh for sh in s.placeholders if _ph_type(sh) in ("BODY", "OBJECT")), None)
            if body is None:                             # no layout has room for text: a box of its own
                edge = int(prs.slide_width * 0.06)
                body = s.shapes.add_textbox(edge, edge * 2, prs.slide_width - 2 * edge,
                                            prs.slide_height - 3 * edge)
                body.text_frame.word_wrap = True
            if not page:
                chunks = looks.pages(labels, body.width, body.height, 14)
            if s.shapes.title is not None:
                s.shapes.title.text = "Sources" + (f" ({page + 1})" if len(chunks) > 1 else "")
            tf = body.text_frame
            set_paragraph_text(tf.paragraphs[0], chunks[page][0])
            for ln in chunks[page][1:]:
                tf.add_paragraph().text = ln
            for p in tf.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(14)
            page += 1
    if originals and (moves or spec.get("remove")):
        rep.warnings.extend(looks.reorder(prs, originals, moves, [int(n) for n in spec.get("remove") or []]))
        rep.notes.append("slide numbers in this report are those before slides were moved or removed")
    else:
        looks.into_sections(prs)
    for si, slide in enumerate(prs.slides, 1):
        for sh in _iter_shapes(slide.shapes):
            if getattr(sh, "has_chart", False) and sh.has_chart:
                rep.left.append(f"slide {si}: chart '{sh.name}' keeps the template's data (this fill does "
                                "not edit charts)")
            elif tables.get(sh._element) == etree.tostring(sh._element) and f"table:{sh.name}" not in used:
                rep.left.append(f"slide {si}: table '{sh.name}' not filled")
    _say_kept(before, pieces.of_deck(prs) if before else [], rep)
    # 5. overflow
    for si, slide in enumerate(prs.slides, 1):
        for sh in _iter_shapes(slide.shapes):
            msg = None
            if getattr(sh, "has_table", False) and sh.has_table:
                msg = looks.table_overflow(sh, slide, prs, list(slide.shapes))
                if msg:
                    rep.overflow.append(f"slide {si} '{sh.name}': {msg}")
            elif looks.has_text(sh) and sh.text_frame.text.strip():
                msg = looks.text_overflow(sh, slide, prs)
                size = len(sh.text_frame.text)
                if msg and size <= full.get(sh._element, -1):
                    continue
                if msg and edits:
                    msg += looks.room(msg, size)
                if msg:
                    rep.overflow.append(f"slide {si} '{sh.name}': {msg}")
    prs.save(out)


# ── docx ────────────────────────────────────────────────────────────────────────────────────

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(tag: str) -> str:
    return "{%s}%s" % (W_NS, tag)


def _sdt_room(sdt):
    """Where a content control's text goes: its content, or the one cell it wraps. None when it wraps a
    table or rows, which hold no text of their own."""
    content = sdt.find(_w("sdtContent"))
    if content is None or content.find(_w("tbl")) is not None or content.find(_w("tr")) is not None:
        return None
    cells = content.findall(_w("tc"))
    return (cells[0] if len(cells) == 1 else None) if cells else content


def _docx_set_sdt(sdt, f: F, text_for: Callable[[F], List[str]]) -> None:
    content = _sdt_room(sdt)
    if content is None:
        return
    lines = text_for(f)
    paras = content.findall(_w("p"))
    if paras:
        pristine = copy.deepcopy(paras[0])
        for extra in paras[1:]:
            content.remove(extra)
        runs = paras[0].findall(_w("r"))
        _set_first_run(paras[0], lines[0])
        anchor = paras[0]
        for ln in lines[1:]:
            clone = copy.deepcopy(pristine)
            anchor.addnext(clone)
            anchor = clone
            _set_first_run(clone, ln)
    else:
        runs = content.findall(_w("r"))
        if runs:
            _set_run_text(runs[0], "; ".join(lines))
            for r in runs[1:]:
                content.remove(r)
        else:
            r = content.makeelement(_w("r"), {})
            content.append(r)
            _set_run_text(r, "; ".join(lines))
    pr = sdt.find(_w("sdtPr"))
    if pr is not None:
        for ph in pr.findall(_w("showingPlcHdr")):
            pr.remove(ph)


def _set_run_text(r, text: str) -> None:
    for t in r.findall(_w("t")) + r.findall(_w("br")):
        r.remove(t)
    for i, line in enumerate(text.split("\n")):
        if i:
            r.append(r.makeelement(_w("br"), {}))
        t = r.makeelement(_w("t"), {})
        t.text = line
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        r.append(t)


def _set_first_run(p, text: str) -> None:
    runs = p.findall(_w("r"))
    if runs:
        _set_run_text(runs[0], text)
        for r in runs[1:]:
            p.remove(r)
    else:
        r = p.makeelement(_w("r"), {})
        p.append(r)
        _set_run_text(r, text)


class _In:
    """The parent a python-docx Paragraph needs: the part its styles are looked up in."""

    def __init__(self, part):
        self.part = part


def _docx_roots(d) -> list:
    """(root element, parent) of the body and every header and footer (first and even pages too)."""
    roots = [(d.element.body, d._body)]
    for rel in d.part.rels.values():
        if not rel.is_external and rel.reltype.rsplit("/", 1)[-1] in ("header", "footer"):
            roots.append((rel.target_part.element, _In(rel.target_part)))
    return roots


def _docx_runs(p) -> list:
    """Every run of a paragraph that holds text: in links, content controls and tracked insertions
    too, but not a text box's (its paragraphs are read on their own) or deleted text."""
    from docx.text.run import Run
    out = []
    for r in p._p.iter(_w("r")):
        up = r.getparent()
        while up is not None and up.tag not in (_w("p"), _w("del")):
            up = up.getparent()
        if up is p._p:
            run = Run(r, p)
            if run.text:
                out.append(run)
    return out


def _fill_parts(parts, fn) -> None:
    """Token replacement in chart parts, which the document library holds as bytes."""
    from lxml import etree
    from .parts import fill_xml, parse
    for part in parts:
        if "/charts/chart" in str(part.partname) and b"{{" in part.blob:
            root = getattr(part, "_element", None)
            if root is not None:
                fill_xml(root, fn)
            else:
                root = parse(part.blob)
                if fill_xml(root, fn):
                    part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _add_bullet(par, bullet_style) -> None:
    """Number a paragraph with List Bullet's list, keeping its own style, unless it is a list already."""
    style = par.style
    while style is not None:
        pPr = style.element.pPr
        if pPr is not None and pPr.numPr is not None:
            return
        style = style.base_style
    own = par._p.get_or_add_pPr()
    source = bullet_style.element.pPr
    if own.numPr is None and source is not None and source.numPr is not None:
        own._insert_numPr(copy.deepcopy(source.numPr))


def _controls_named(homes, fields) -> bool:
    """Does the spec fill a named content control?"""
    keys = {k.casefold() for k in fields}
    return any(el.get(_w("val"), "").casefold() in keys for root, _place, _part in homes for sdt in root.iter(_w("sdt"))
               for tag in ("tag", "alias") for el in sdt.findall(f"{_w('sdtPr')}/{_w(tag)}"))


def _settle(homes, rep: Report, joined: int) -> None:
    """A finished sample's tracked changes are accepted and its comments' marks taken off."""
    changes = joined
    for root, _place, _part in homes:
        wordtext.comments_out(root)
        changes += wordtext.accept(root)
        for x in list(root.iter("{%s}dataBinding" % W_NS)):     # else Word fills it from the cleared properties
            x.getparent().remove(x)
    if changes:
        rep.notes.append(f"{changes} tracked change{'s' if changes != 1 else ''} in the sample "
                         f"{'were' if changes != 1 else 'was'} accepted")


def _fields_kept(units) -> List[str]:
    """Words that Word writes by itself: they stay until Word updates them."""
    out: Dict[str, List[str]] = {}
    for u in units:
        if u.fixed:
            out.setdefault(u.fixed.replace("it is part of ", ""), []).append(u.text)
        else:
            for what, words in wordtext.keep_words(u.el):
                if re.search(r"[^\W\d_]{2}", words):
                    out.setdefault(what, []).append(words)
    return [f"{what}, until it is updated in Word (right-click, Update Field): "
            + "; ".join(f"\u201c{w[:60]}\u201d" for w in words[:8]) + (f"; and {len(words) - 8} more" if len(words) > 8 else "")
            for what, words in out.items()]


def fill_docx(path: str, out: str, spec: Dict[str, Any], book: Book, rep: Report) -> None:
    import docx
    from docx.text.paragraph import Paragraph
    d = docx.Document(path)
    fields = norm_fields(spec)
    edits = pieces.Edits(spec, fields)
    used: set = set()
    nums_all: List[int] = []
    from lxml import etree
    before = [etree.tostring(t._tbl) for t in d.tables]        # to say which tables stayed as they were

    def on_cites(nums):
        nums_all.extend(nums)

    was, homes = [], []
    under: Optional[Dict[Any, List[int]]] = {} if spec.get("source_marks") is True else None
    if edits or spec.get("version"):
        from .parts import scan_tokens
        homes = pieces.word_roots(d)
        rep.finished = not scan_tokens(path, "docx") and not _controls_named(homes, fields)
    if edits or getattr(rep, "finished", False):
        joined = sum(wordtext.join_deleted(root) for root, _place, _part in homes)
        was = pieces.of_word(d)
        if rep.finished:
            _settle(homes, rep, joined)
        tops = {root: part for root, _place, part in homes}
        pieces.rewrite(was, edits, "docx", book, rep, lambda nums, _si: on_cites(nums),
                       lambda u: next((tops[a] for a in u.el.iterancestors() if a in tops), None), under)
    has_bullet_style = any(s.name == "List Bullet" for s in d.styles)
    roots = _docx_roots(d)
    for p in [Paragraph(el, parent) for root, parent in roots for el in root.iter(_w("p"))]:
        txt = "".join(r.text for r in _docx_runs(p))
        m = TOKEN_RE.fullmatch(txt.strip()) if "{{" in txt else None
        bullets = bool(m and fields.get(m.group(1).strip()) and len(fields[m.group(1).strip()].bullets) > 1)
        _fill_paragraph(p, lambda el, par=p: Paragraph(el, par._parent), fields, book, rep, on_cites, used,
                        _docx_runs)
        if bullets and has_bullet_style:
            sib = p._p
            n = len(fields[m.group(1).strip()].bullets)
            nodes = [sib]
            for _ in range(n - 1):
                sib = sib.getnext()
                nodes.append(sib)
            for el in nodes:
                par = Paragraph(el, p._parent)
                if par.style is None or par.style.name in ("Normal", "Body Text"):
                    par.style = d.styles["List Bullet"]
                else:
                    _add_bullet(par, d.styles["List Bullet"])
    _fill_parts(d.part.package.iter_parts(), _resolver(fields, book, rep, on_cites, used))
    # content controls and bookmarks

    def lines_of(f: F) -> List[str]:
        if f.bullets:
            out_l = []
            for t, cs in f.bullets:
                n = book.add(cs)
                on_cites(n)
                book.figures(t, cs)
                out_l.append(t + book.marker(n))
            return out_l or [""]
        n = book.add(f.cites)
        on_cites(n)
        book.figures(f.scalar(), f.cites)
        return [f.scalar() + book.marker(n)]
    for sdt in [el for root, _parent in roots for el in root.iter(_w("sdt"))]:
        pr = sdt.find(_w("sdtPr"))
        names = []
        if pr is not None:
            for tg in ("tag", "alias"):
                el = pr.find(_w(tg))
                if el is not None and el.get(_w("val")):
                    names.append(el.get(_w("val")))
        for nm in names:
            f = fields.get(nm) or next((v for k, v in fields.items() if k.casefold() == nm.casefold()), None)
            if f is not None:
                if _sdt_room(sdt) is None:
                    used.add(next(k for k, v in fields.items() if v is f))
                    rep.notes.append(f"content control '{nm}' holds a table or rows, so it was not filled; "
                                     "fill its cells with a table field")
                    rep.unfilled.append(f"content control '{nm}'")
                    break
                _docx_set_sdt(sdt, f, lines_of)
                used.add(next(k for k, v in fields.items() if v is f))
                rep.mark(nm)
                if not f.cites:
                    rep.uncited.append(nm)
                break
        else:
            content = sdt.find(_w("sdtContent"))
            if names and not getattr(rep, "finished", False) and not (content is not None and any("{{" in (t.text or "") for t in content.iter(_w("t")))):
                rep.unfilled.append(f"content control '{names[0]}'")
    for b in [el for root, _parent in roots for el in root.iter(_w("bookmarkStart"))]:
        nm = b.get(_w("name"))
        f = fields.get(nm) if nm else None
        if f is None:
            continue
        parent, bid = b.getparent(), b.get(_w("id"))
        end = None
        cur = b.getnext()
        proto = None
        while cur is not None:
            if cur.tag == _w("bookmarkEnd") and cur.get(_w("id")) == bid:
                end = cur
                break
            nxt = cur.getnext()
            if cur.tag == _w("r"):
                proto = proto if proto is not None else copy.deepcopy(cur)
                parent.remove(cur)
            cur = nxt
        r = parent.makeelement(_w("r"), {})
        if proto is not None:
            rpr = proto.find(_w("rPr"))
            if rpr is not None:
                r.append(copy.deepcopy(rpr))
        _set_run_text(r, "; ".join(lines_of(f)))
        b.addnext(r)
        used.add(nm)
        rep.mark(nm)
        if not f.cites:
            rep.uncited.append(nm)
    # tables
    for key, f in fields.items():
        m = re.fullmatch(r"table:(\d+)", key)
        if not m or f.rows is None:
            continue
        i = int(m.group(1))
        if i >= len(d.tables):
            rep.warnings.append(f"{key}: the template has {len(d.tables)} table(s)")
            continue
        t = d.tables[i]
        used.add(key)
        rep.mark(key)
        n = book.add(f.cites)
        on_cites(n)
        if not f.cites:
            rep.uncited.append(key)

        def set_cell(r, c, txt, t=t, key=key):
            row = t.rows[r]
            if c < len(row.cells):
                cell = row.cells[c]
                if c and row.cells[c - 1]._tc is cell._tc:          # one cell across several columns
                    if txt:
                        rep.problem(f"{key}: row {r} has cells merged across columns, so \u201c{txt[:30]}\u201d "
                                    "was not placed; send it in the first of those columns")
                    return
                for x in [x for x in cell.paragraphs[0]._p
                          if x.tag.rsplit("}", 1)[-1] in ("hyperlink", "fldSimple", "ins", "sdt", "smartTag")]:
                    x.getparent().remove(x)
                set_paragraph_text(cell.paragraphs[0], txt)
                for extra in cell.paragraphs[1:]:
                    extra._p.getparent().remove(extra._p)
        if n and under is not None:
            under.setdefault(t._tbl, []).extend(n)
        elif n:
            _mark_header(t._tbl.tr_lst[0], book.marker(n))
        _fill_rows(t._tbl.append, lambda t=t: t._tbl.tr_lst, 1, f.rows, set_cell, book, on_cites, rep, key,
                   [_heading(c.text) for c in t.rows[0].cells])
    edits.finish(rep)
    for key in fields:
        if key not in used:
            rep.unused_keys.append(key)
    if was:
        now = pieces.of_word(d)
        _say_kept(was, now, rep)
        rep.cannot = _fields_kept(now)
        pieces.save_notes(d)
    for tbl, nums in (under or {}).items():
        line = tbl.makeelement(_w("p"), {})
        tbl.addnext(line)
        Paragraph(line, d._body).add_run("Sources:" + book.marker(sorted(set(nums))))
    for i, t in enumerate(d.tables):
        if i < len(before) and etree.tostring(t._tbl) == before[i] and f"table:{i}" not in used:
            rep.left.append(f"table:{i} (header {list(dict.fromkeys(c.text for c in t.rows[0].cells))[:4] if t.rows else []}): "
                            "not filled")
    charts = sum(1 for part in d.part.package.iter_parts() if "/charts/chart" in str(part.partname))
    if charts:
        rep.left.append(f"{charts} chart(s) keep the template's data (this fill does not edit charts)")
    if book.items and spec.get("sources_section", True):
        d.add_heading("Sources", level=1)
        for i in range(len(book.items)):
            d.add_paragraph(book.label(i + 1))
    d.save(out)


# ── xlsx ────────────────────────────────────────────────────────────────────────────────────

CELL_ADDR = re.compile(r"^(?:'([^']+)'|([^!:']+))!\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?$")


def _resolve_ref(wb, key: str) -> Optional[Tuple[str, str]]:
    """key -> (sheet, 'B2' | 'A5:C9') for a cell/range address or a defined name."""
    m = CELL_ADDR.match(key)
    if m:
        sheet = m.group(1) or m.group(2)
        a = f"{m.group(3)}{m.group(4)}" + (f":{m.group(5)}{m.group(6)}" if m.group(5) else "")
        return (sheet, a) if sheet in wb.sheetnames else None
    try:
        dn = wb.defined_names.get(key)
    except AttributeError:
        dn = None
    if dn is not None and getattr(dn, "attr_text", None):
        m = CELL_ADDR.match(dn.attr_text.replace("$", ""))
        if m:
            sheet = m.group(1) or m.group(2)
            a = f"{m.group(3)}{m.group(4)}" + (f":{m.group(5)}{m.group(6)}" if m.group(5) else "")
            return (sheet, a) if sheet in wb.sheetnames else None
    return None


def _xl_value(f: F) -> Any:
    if f.value is not None:
        return f.value
    s = f.scalar()
    if isinstance(s, str) and re.fullmatch(r"-?\d+(\.\d+)?", s.strip()):
        return float(s) if "." in s else int(s)
    return s


def fill_xlsx(path: str, out: str, spec: Dict[str, Any], book: Book, rep: Report) -> None:
    """Fill a workbook in place (the package is copied part by part: charts, pivots, images and macros
    are kept byte for byte). Only when that path cannot parse the file does the openpyxl path run."""
    with zipfile.ZipFile(path) as z:
        macros = any(n.endswith("vbaProject.bin") for n in z.namelist())
    if macros and not out.lower().endswith(".xlsm"):
        raise ValueError("this template has macros: its output must be an .xlsm file")
    from .xlsx_inplace import fill_xlsx_inplace
    snap = copy.deepcopy((book.items, book._ix, book.warnings, rep.__dict__))
    try:
        fill_xlsx_inplace(path, out, spec, book, rep)
        return
    except Exception as e:  # noqa: BLE001 - a file the in-place path cannot parse
        book.items, book._ix, book.warnings = snap[0], snap[1], snap[2]
        rep.__dict__.clear()
        rep.__dict__.update(snap[3])
        try:
            os.remove(out)
        except OSError:
            pass
        rep.notes.append(f"the in-place fill could not read this workbook ({type(e).__name__}); "
                         "it was filled through the fallback path")
    _fill_xlsx_openpyxl(path, out, spec, book, rep)


def _fill_xlsx_openpyxl(path: str, out: str, spec: Dict[str, Any], book: Book, rep: Report) -> None:
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.utils import range_boundaries
    with zipfile.ZipFile(path) as z:
        lost = sorted({n.split("/")[1] for n in z.namelist()
                       if n.startswith("xl/") and n.count("/") >= 2 and
                       n.split("/")[1] in ("charts", "drawings", "pivotTables", "media")})
    if lost:
        rep.warnings.append("the template has " + ", ".join(lost) + " that this fill cannot preserve (openpyxl "
                            "drops charts, images and pivots); fill a copy without them or re-add after")
    # A macro-enabled workbook keeps its macros: openpyxl carries the VBA project through only
    # when asked, and the output must then be saved as .xlsm (the caller names it so). The macros
    # are bytes to this code: never read, changed or run.
    macros = False
    with zipfile.ZipFile(path) as z:
        macros = "xl/vbaProject.bin" in z.namelist()
    wb = openpyxl.load_workbook(path, keep_vba=macros)
    if macros:
        if not out.lower().endswith(".xlsm"):
            raise ValueError("this template has macros: its output must be an .xlsm file")
        rep.warnings.append("the template has macros: they are kept in the output as they are "
                            "(CanonGraph never runs them)")
    wb.template = False                          # a filled .xltx is a workbook now
    fields = norm_fields(spec)
    used: set = set()
    touched: List[Tuple[str, str]] = []
    cell_nums: Dict[Tuple[str, str], List[int]] = {}

    def comment(ws, coord, nums):
        if not nums:
            return
        cell_nums[(ws.title, coord)] = nums
        txt = "Sources:\n" + "\n".join(book.label(n) for n in nums)
        cm = Comment(txt, "CanonGraph")
        cm.width, cm.height = 380, 40 + 28 * len(nums)
        ws[coord].comment = cm

    def put(ws, coord, f: F, fmt=None):
        c = ws[coord]
        if isinstance(c.value, str) and c.value.startswith("=") and not f.overwrite:
            rep.warnings.append(f"{ws.title}!{coord} holds a formula; not overwritten "
                                "(pass overwrite_formula: true to replace it)")
            return False
        c.value = (grid.iso_date(f.text) if c.is_date and grid.iso_date(f.text) else _xl_value(f))
        if f.fmt and (f.value is not None):
            c.number_format = f.fmt
        touched.append((ws.title, coord))
        return True

    for key, f in fields.items():
        tm = re.fullmatch(r"table:(.+)", key)
        if tm:
            name = tm.group(1)
            hit = None
            for ws in wb.worksheets:
                if name in ws.tables:
                    hit = (ws, ws.tables[name])
            if hit is None or f.rows is None:
                continue
            ws, tab = hit
            c1, r1, c2, r2 = range_boundaries(tab.ref)
            hdr = [str(ws.cell(r1, c).value or "") for c in range(c1, c2 + 1)]
            fit = r2 - r1
            while fit < len(f.rows) and all(ws.cell(r1 + 1 + fit, c).value is None for c in range(c1, c2 + 1)):
                fit += 1
            if len(f.rows) > fit:
                rep.overflow.append(f"table {name}: only {fit} of {len(f.rows)} rows fit above what is under it; "
                                    "the rest were NOT written")
            for i, row in enumerate(f.rows[:fit]):
                vals = [row.get(h) for h in hdr] if isinstance(row, dict) else list(row)
                for j, v in enumerate(vals[:len(hdr)]):
                    if isinstance(v, dict):
                        cv = F(v)
                        comment(ws, ws.cell(r1 + 1 + i, c1 + j).coordinate, book.add(cv.cites))
                        v = _xl_value(cv)
                    cell = ws.cell(r1 + 1 + i, c1 + j)
                    if r1 + 1 + i > r2 and ws.cell(r2, c1 + j).has_style:
                        cell._style = copy.copy(ws.cell(r2, c1 + j)._style)
                    cell.value = v
                    touched.append((ws.title, cell.coordinate))
            new_end = max(r2, r1 + min(len(f.rows), fit))
            from openpyxl.utils import get_column_letter as gl
            tab.ref = f"{gl(c1)}{r1}:{gl(c2)}{new_end}"
            if tab.autoFilter is not None:
                tab.autoFilter.ref = tab.ref
            used.add(key)
            rep.mark(key)
            n = book.add(f.cites)
            comment(ws, f"{gl(c1)}{r1}", n)
            if not f.cites:
                rep.uncited.append(key)
            continue
        ref = _resolve_ref(wb, key)
        if ref is None:
            continue
        sheet, a = ref
        ws = wb[sheet]
        if ":" in a:
            if f.rows is None:
                continue
            c1, r1, _c2, _r2 = range_boundaries(a)
            for i, row in enumerate(f.rows):
                for j, v in enumerate(row if isinstance(row, (list, tuple)) else [row]):
                    cell = ws.cell(r1 + i, c1 + j)
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        rep.warnings.append(f"{sheet}!{cell.coordinate} holds a formula; not overwritten")
                        continue
                    cell.value = v
                    touched.append((sheet, cell.coordinate))
            first = ws.cell(r1, c1).coordinate
            comment(ws, first, book.add(f.cites))
        else:
            if not put(ws, a, f):
                continue
            comment(ws, a, book.add(f.cites))
        used.add(key)
        rep.mark(key)
        if not f.cites:
            rep.uncited.append(key)
    # {{token}} cells
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and "{{" in c.value:
                    whole = TOKEN_RE.fullmatch(c.value.strip())
                    if whole and whole.group(1).strip() in fields:
                        k = whole.group(1).strip()
                        f = fields[k]
                        nums = book.add(f.cites)
                        c.value = _xl_value(f) if f.rows is None else c.value
                        if f.fmt and f.value is not None:
                            c.number_format = f.fmt
                        comment(ws, c.coordinate, nums)
                        used.add(k)
                        rep.mark(k)
                        touched.append((ws.title, c.coordinate))
                        if not f.cites:
                            rep.uncited.append(k)
                    else:
                        def fn(k, ws=ws, c=c):
                            f = fields.get(k)
                            if f is None:
                                return None
                            used.add(k)
                            rep.mark(k)
                            comment(ws, c.coordinate, book.add(f.cites))
                            if not f.cites:
                                rep.uncited.append(k)
                            return f.scalar()
                        c.value = TOKEN_RE.sub(lambda m: (lambda r: m.group(0) if r is None else r)(fn(m.group(1).strip())), c.value)
                        touched.append((ws.title, c.coordinate))
    for key in fields:
        if key not in used:
            rep.unused_keys.append(key)
    # a Sources sheet
    if book.items and spec.get("sources_section", True):
        name = "Sources"
        while name in wb.sheetnames:
            name += "_"
        ss = wb.create_sheet(name)
        ss.append(["#", "Document", "Locator", "Quote"])
        for i, c in enumerate(book.items, 1):
            ss.append([i, c["doc"], c["loc"], c["quote"][:300]])
        ss.column_dimensions["B"].width = 36
        ss.column_dimensions["C"].width = 24
        ss.column_dimensions["D"].width = 70
    # overflow: text wider than its column, or a number too wide to show
    for sheet, coord in touched:
        c = wb[sheet][coord]
        w = wb[sheet].column_dimensions[c.column_letter].width or 8.43
        if isinstance(c.value, str) and not c.value.startswith("="):
            nxt = wb[sheet].cell(c.row, c.column + 1).value
            if len(c.value) > w * 1.15 and nxt is not None and not (c.alignment and c.alignment.wrap_text):
                rep.overflow.append(f"{sheet}!{coord}: {len(c.value)} characters in a column about {w:.0f} wide, "
                                    "next cell is occupied (text will be cut off)")
        elif isinstance(c.value, (int, float)) and len(fmt_number(c.value, c.number_format
                                                                    if c.number_format != "General" else None)) > w + 2:
            rep.overflow.append(f"{sheet}!{coord}: the number may show as #### in a column {w:.0f} wide")
    try:
        wb.calculation.fullCalcOnLoad = True
    except AttributeError:
        pass
    wb.save(out)
    arch = getattr(wb, "vba_archive", None)      # keep_vba holds the source archive open
    if arch is not None:
        try:
            arch.close()
        except Exception:  # noqa: BLE001
            pass
    from . import calc
    res = calc.evaluate(openpyxl.load_workbook(out))
    rep.formula_errors.extend(res["errors"])
    if res.get("truncated"):
        rep.problem(f"only the first {calc.FORMULA_LIMIT:,} formulas were checked; the rest may hold errors")
    for k, v in list(res["values"].items())[:30]:
        rep.computed[k] = round(v, 6) if isinstance(v, float) else v
    if res["unsupported"]:
        rep.notes.append(f"{res['unsupported']} formula(s) use functions the checker does not evaluate "
                         "(they recalculate when the file is opened)")
    rep.notes.append("formulas recalculate when the file is opened in Excel (calculation on load is set)")


# ── text ────────────────────────────────────────────────────────────────────────────────────

def fill_text(path: str, out: str, spec: Dict[str, Any], book: Book, rep: Report) -> None:
    from .parts import html_text
    with open(path, encoding="utf-8") as f:
        src = f.read()
    fields = norm_fields(spec)
    used: set = set()
    lines_out: List[str] = []
    page = out.lower().endswith((".html", ".htm"))       # every value is written as text, never markup
    edits = pieces.Edits(spec, fields)
    if edits:
        same = [u._replace(el=u.n) for u in pieces.of_text(src, page)]
        line = pieces.kept(same, [u for u in same if f"p:{u.n}" not in edits.values])
        if line:
            rep.left.append(line)
        src = pieces.rewrite_text(src, edits, page, book, rep)
        edits.finish(rep)
    esc = html.escape if page else (lambda s: s)
    between = html_text(src) if page else []
    at = 0

    def refused(key: str, start: int, end: int) -> bool:
        """In a page a value is only ever text between tags: never in a tag, script, style or comment."""
        if not page or any(a <= start and end <= b for a, b in between) and not src[:start].endswith(("<", "</")):
            return False
        used.add(key)
        rep.problem(f"{{{{{key}}}}} was not filled: it sits inside a tag, script, style, comment or template "
                    "block; only text between tags can be filled, so move the field there in the template")
        return True

    for line in src.split("\n"):
        start, at = at, at + len(line) + 1
        m = TOKEN_RE.fullmatch(line.strip()) if "{{" in line else None
        f = fields.get(m.group(1).strip()) if m else None
        if f is not None and f.bullets:
            key = m.group(1).strip()
            if refused(key, start + line.index("{{"), start + len(line.rstrip())):
                lines_out.append(line)
                continue
            indent = line[:len(line) - len(line.lstrip())]
            nums = book.add(f.cites)
            used.add(key)
            rep.mark(key)
            if not f.cites and not all(c for _t, c in f.bullets) and key not in rep.uncited:
                rep.uncited.append(key)
            for i, (t, cs) in enumerate(f.bullets):
                n = book.add(cs)
                book.figures(t, cs)
                if i == len(f.bullets) - 1:
                    n = n + [x for x in nums if x not in n]
                item = esc(t) + book.marker(n)
                lines_out.append(f"{indent}<li>{item}</li>" if page else f"{indent}- {item}")
            continue

        def fn(k, mm):
            f2 = fields.get(k)
            if f2 is None or refused(k, start + mm.start(), start + mm.end()):
                return None
            used.add(k)
            rep.mark(k)
            nums2 = book.add(f2.cites)
            book.figures(f2.scalar(), f2.cites)
            if not f2.cites:
                rep.uncited.append(k)
            return esc(f2.scalar()) + book.marker(nums2)
        lines_out.append(TOKEN_RE.sub(lambda mm: (lambda r: mm.group(0) if r is None else r)(fn(mm.group(1).strip(), mm)),
                                      line))
    text = "\n".join(lines_out)
    if book.items and spec.get("sources_section", True):
        labels = [book.label(i + 1) for i in range(len(book.items))]
        if page:
            listed = "<h2>Sources</h2>\n<ul>\n" + "".join(f"<li>{esc(x)}</li>\n" for x in labels) + "</ul>\n"
            ends = [m.start() for m in re.finditer(r"</body\s*>", text, re.I)
                    if any(a <= m.start() <= b for a, b in html_text(text))]
            end = ends[-1] if ends else -1
            text = text[:end] + listed + text[end:] if end >= 0 else text + "\n" + listed
        else:
            text = text.rstrip("\n") + "\n\nSources\n" + "\n".join(labels) + "\n"
    for key in fields:
        if key not in used:
            rep.unused_keys.append(key)
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    if edits:
        rep.cannot = []
        if page:
            from . import finish
            finish.page(text, rep)


# ── entry point ─────────────────────────────────────────────────────────────────────────────

KNOWN_TOP = {"fields", "slides", "sources_slide", "sources_section", "drop_template_slides", "remove", "title",
             "note", "version", "source_marks"}


def fill(template_path: str, kind: str, spec: Any, out_path: str,
         cite_check: Optional[CiteCheck] = None,
         known: Optional[Callable[[str], Optional[bool]]] = None) -> Tuple[Dict[str, Any], Book]:
    """Fill `template_path` from `spec` into `out_path`. Returns (report, citation book). `known` says
    whether a word is in the project (None: it cannot tell)."""
    if isinstance(spec, str):
        import json
        spec = json.loads(spec)
    if not isinstance(spec, dict):
        raise ValueError("the fill spec must be an object: {\"fields\": {...}}")
    from ..extract.archive import check_zip_limits
    check_zip_limits(template_path, "template")        # s5: before any part is read
    book = Book(cite_check)
    book.marks = spec.get("source_marks") is not False
    rep = Report()
    for k in spec:
        if k not in KNOWN_TOP:
            rep.warnings.append(f"unknown top-level spec key {k!r} ignored")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    from .ooxml import as_document
    from .parts import scan_tokens
    with as_document(template_path) as src:
        {"pptx": fill_pptx, "docx": fill_docx, "xlsx": fill_xlsx, "text": fill_text}[kind](
            src, out_path, spec, book, rep)
        # a sample filled by its own paragraphs or cells: look the finished file over (finish.py)
        by_number = any(str(k).strip().startswith("p:") for k in (spec.get("fields") or {}))
        if kind != "text" and (by_number or spec.get("version")):
            whole = getattr(rep, "finished", True) and not scan_tokens(src, kind)
            if by_number or whole:                       # fields and controls only: left exactly as filled
                from . import finish
                finish.office(src, out_path, kind, spec, rep, whole, known)
        elif kind == "xlsx" and any("!" in k for k in rep.filled) and not scan_tokens(src, kind):
            rep.left.insert(0, "not checked: this workbook has no fields and the spec had no \"version\", so the sample's own "
                               "labels, author and comments may still be in the file. To clear and list them, read the "
                               "template with at=\"text\" and send the \"version\" it prints with the same fields")
    # unfilled placeholders: a {{token}} still in the output
    for t in scan_tokens(out_path, kind):
        if t not in rep.unfilled:
            rep.unfilled.append("{{" + t + "}}")
    rep.unused_keys = list(dict.fromkeys(rep.unused_keys))
    return rep.as_dict(book), book
