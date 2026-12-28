"""cg268 - the SYSTEM pages: one short page per system a company runs, built with NO model call.

A system is known from two places:
  * the tables: an application / system register, an inventory or a licence list (`read_tables`: a table whose
    name column is headed application, system, software ...; every filled, cited cell of a row is a fact);
  * the Overview's Technology tab as Reading stored it (`reading_rows`: the rows with the quote the Overview
    already checked against its document), marked "read by a model" on the page. A page never calls a model.

The same system under a long and a short name is ONE page by the Overview's own rules (`overview/systems.py`,
called here, never copied): `cluster`. Two registers that differ are both shown, never merged. A sentence of a
due-diligence report or a company narrative is quoted only when it names the system, says one thing of the
closed list in `TOPICS`, and is not about another system that merely mentions this one in a list.
"""
from __future__ import annotations

import bisect
import hashlib
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..overview import contracts as CT, state as STT, systems as SY

MAX_QUOTES = 10
MAX_PER_DOC = 3
MAX_DOCS = 25
MAX_FACTS = 120
MAX_SYSTEMS = 1500
MAX_ROWS = 400                       # rows read of one table
READ_CHARS = 400_000
MAX_SENTENCE = 500
KIND_LABEL = {"in use": "In use", "retired": "Retired", "planned": "Planned", "offered": "Offered by a vendor"}

# ── the tables ───────────────────────────────────────────────────────────────────────────────

_SYSNAME = frozenset("application applications app apps system systems software tool tools platform platforms".split())
_SYSNAME_FIRST = frozenset("application applications app apps system systems software".split())
_NAMEFILL = frozenset("name names of the and or a an".split())
_NOT_LIST = frozenset("customer customers client clients complaints complaint request requests response responses prospect "
                      "prospects survey pipeline".split())
_SKIP_NAME = re.compile(r"(?i)^(?:total|totals|sum|n/?a|tbd|none|various|other|others|sonstige|gesamt)$")

_ROLE_WORDS: Tuple[Tuple[str, frozenset], ...] = (
    ("end_of_support", frozenset("eol eos".split())),
    ("contract_end", frozenset("renewal expiry expires expiration".split())),
    ("annual_cost", frozenset("cost costs spend fee fees price tco opex".split())),
    ("vendor", frozenset("vendor supplier maker manufacturer publisher provider developer".split())),
    ("version", frozenset("version release build edition".split())),
    ("hosting", frozenset("hosting hosted deployment environment cloud premises".split())),
    ("owner", frozenset("owner responsible manager sponsor steward custodian verantwortlich".split())),
    ("users", frozenset("users seats".split())),
    ("status", frozenset("status state lifecycle phase".split())),
    ("purpose", frozenset("purpose description function usage scope supports what".split())),
    ("category", frozenset("category type domain area class kind".split())),
)
ROLE_LABEL = {"name": "System", "vendor": "Maker / vendor", "version": "Version", "hosting": "Hosting", "owner": "Owner",
              "users": "Users", "annual_cost": "Annual cost", "contract_end": "Contract end",
              "end_of_support": "End of support", "status": "Status", "purpose": "What it is for",
              "category": "Category", "other": ""}
DIFFERS = ("purpose", "vendor", "version", "hosting", "owner", "users", "annual_cost", "contract_end",
           "end_of_support", "status")
_CATEGORIES = {"erp", "crm", "hr", "finance", "data", "infrastructure", "security", "industry", "other"}


def _toks(label: Any) -> Set[str]:
    return set(CT.fold(label).split())


def name_column(columns: Sequence[Dict[str, Any]], title: Any = None, sheet: Any = None) -> Optional[str]:
    """The column that names the systems of a register / inventory / licence list: a text column whose
    header is only application / system / software / tool / platform (and "name"). None when the table is
    not such a list (a customer list, a request list)."""
    if _toks(f"{title or ''} {sheet or ''}") & _NOT_LIST:
        return None
    best: Optional[Tuple[int, int, str]] = None
    for i, c in enumerate(columns):
        t = _toks(c.get("label") or c["name"])
        if c.get("type") in ("INTEGER", "REAL", "DATE") or not t or len(t) > 4:
            continue
        if t & _SYSNAME and t <= (_SYSNAME | _NAMEFILL):
            # cg270: "Platform" or "Tool" beside "Application" is where an application runs or what it is built
            # with ("Spruce Cloud", "On-premises"), not its name: an application / system / software column wins
            rank = 0 if t & _SYSNAME_FIRST else 1
            if best is None or (rank, i) < best[:2]:
                best = (rank, i, c["name"])
    return best[2] if best else None


def role_of(col: Dict[str, Any], name_col: str) -> str:
    if col["name"] == name_col:
        return "name"
    t = _toks(col.get("label") or col["name"])
    if "support" in t and t & {"end", "ends", "until", "expiry", "eol", "life"}:
        return "end_of_support"
    if t & {"eol", "eos"}:
        return "end_of_support"
    if t & {"contract", "licence", "license", "subscription"} and t & {"end", "ends", "date", "term", "expiry", "renewal"}:
        return "contract_end"
    for role, words in _ROLE_WORDS:
        if t & words:
            return role
    return "other"


def _num(v: Any) -> str:
    if isinstance(v, bool):
        return ""
    if isinstance(v, (int, float)):
        return str(int(v)) if float(v) == int(v) else ("%.6g" % v)
    return "" if v is None else str(v).strip()


def read_tables(store, skip: Iterable[str]) -> List[Dict[str, Any]]:
    """The system rows of the project's tables: [{origin: "table", name, doc_id, document, fields, cells, ...}].
    `cells`: every filled, cited cell of the row {column, label, role, value, cell, quote, char_start, char_end}.
    Never raises: a table that cannot be read is skipped."""
    out: List[Dict[str, Any]] = []
    try:
        from ..tabular import service as TS
        if not TS.supports_tables(store):
            return out
        skip = {str(d) for d in skip}
        tables = [t for t in TS.list_tables(store) if t["doc_id"] not in skip and not t.get("hidden")]
    except Exception:  # noqa: BLE001
        return out
    for t in sorted(tables, key=lambda x: (x["doc_id"], str(x.get("sheet") or ""), x["sql_name"])):
        try:
            nc = name_column(t["columns"], t.get("title"), t.get("sheet"))
            if nc is None:
                continue
            out.extend(_read_table(store, t, nc))
        except Exception:  # noqa: BLE001
            continue
        if len(out) >= MAX_SYSTEMS * 4:
            break
    return out


def _read_table(store, t: Dict[str, Any], nc: str) -> List[Dict[str, Any]]:
    from ..tabular import service as TS
    label = {c["name"]: (c.get("label") or c["name"]) for c in t["columns"]}
    roles = {c["name"]: role_of(c, nc) for c in t["columns"]}
    doc = str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]
    from ..overview import factsheet as FS
    offer = FS.vendor_document(doc)
    rows: List[Dict[str, Any]] = []
    offset = 0
    while offset < MAX_ROWS:
        res = TS.read_rows(store, t["sql_name"], limit=200, offset=offset, cite=True)
        cols = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(cols, r["values"]))
            if vals.get("_kind") not in (None, ""):
                continue                                   # a total or a section line
            name = " ".join(str(vals.get(nc) or "").split())
            if not name or not re.search(r"[^\W\d_]", name) or _SKIP_NAME.match(name):
                continue
            cites = {c["column"]: c for c in r.get("citations") or []}
            if nc not in cites:
                continue
            cells = []
            for c in cols:
                if c.startswith("_") or c not in cites:
                    continue
                text = _num(vals.get(c))
                if not text:
                    continue
                ci = cites[c]
                cells.append({"column": c, "label": label.get(c, c), "role": roles.get(c, "other"), "value": text,
                              "cell": ci.get("cell"), "quote": str(ci.get("raw") if ci.get("raw") is not None else vals.get(c)),
                              "char_start": ci.get("char_start"), "char_end": ci.get("char_end"),
                              "row": str(vals.get("_row"))})
            by = {}
            for x in cells:
                by.setdefault(x["role"], x["value"])
            fields = {"name": name}
            if by.get("vendor"):
                fields["vendor"] = by["vendor"]
            cat = CT.fold(by.get("category") or "")
            if cat in _CATEGORIES:
                fields["category"] = cat
            row = {"origin": "table", "name": name, "doc_id": t["doc_id"], "document": doc, "fields": fields,
                   "cells": cells, "where": cites[nc].get("cell"), "quote": name}
            st = None
            for x in cells:
                if x["role"] == "status":
                    cl = STT.system_state_of_text(x["value"])
                    st = (cl or "in use", x)
                    if cl:
                        break
            if not (st and st[0] == "retired"):
                for x in cells:                              # cg270: "Decommissioned: 2023-06-30", "Retired: Yes"
                    if x["role"] != "name" and _retired_cell(x["label"], x["value"]):
                        st = ("retired", {**x, "value": f"{x['label']}: {x['value']}"})
                        break
            if st:
                row["state"] = {"value": st[0], "text": st[1]["value"], "source": _csrc(row, st[1])}
            if offer:
                # cg270: the Overview's own rule (`factsheet.vendor_document`): what a VENDOR's proposal, brochure or
                # quotation lists is the vendor's product, offered, not a system the company runs
                row["state"] = {"value": "offered", "text": "offered by a vendor in " + doc,
                                "source": _csrc(row, next(x for x in cells if x["role"] == "name"))}
            rows.append(row)
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"]:
            break
    return rows


def _retired_cell(label: Any, value: Any) -> bool:
    """cg270: a column headed with a retirement word of `state.py` ("Decommissioned", "Retired", "Sunset") whose
    cell is a yes-mark, a date that has come, or itself a retirement word. A planned or future retirement
    ("Planned decommission date", a date to come) is not one: the system is in use today."""
    import datetime as _dt
    if STT.system_state_of_text(label) != "retired":
        return False
    v = STT.fold(value).strip()
    if not v or STT._NO.fullmatch(v):
        return False
    if STT._YES.fullmatch(v):
        return True
    d = STT.parse_date(value)
    if d is not None:
        return d[0] <= _dt.date.today()
    return STT.system_state_of_text(value) == "retired"


def _csrc(row: Dict[str, Any], c: Dict[str, Any]) -> Dict[str, Any]:
    return {"document": row["document"], "doc_id": row["doc_id"], "where": c.get("cell"), "quote": c["quote"],
            "char_start": c.get("char_start"), "char_end": c.get("char_end")}


# ── what Reading stored (the Overview's Technology tab) ──────────────────────────────────────

def reading_rows(ov: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The Overview's systems as Reading stored them, in use and not in use (no model call): the same rows the
    Technology tab shows, each with the quote the Overview checked. [] when Reading is off. `ov`: what
    `overview_read.read` returned."""
    tables = (ov or {}).get("tables") or {}
    out: List[Dict[str, Any]] = []
    for tid in ("t_systems", "t_systems_closed"):
        for r in tables.get(tid) or []:
            f = r.get("fields") or {}
            name = " ".join(str(f.get("name") or "").split())
            if not name or not r.get("doc_id"):
                continue
            out.append({"origin": "reading", "name": name, "doc_id": r["doc_id"], "document": r.get("document") or r["doc_id"],
                        "fields": {k: v for k, v in f.items() if v not in (None, "")}, "fid": r.get("fid") or "",
                        "where": r.get("where"), "quote": str(r.get("quote") or ""), "start": r.get("start"), "end": r.get("end"),
                        "also_written": list(r.get("also_written") or []),
                        "sources": [dict(s) for s in r.get("sources") or []],
                        "state_class": r.get("state_class") if tid == "t_systems_closed" else None,
                        "state_text": r.get("state_text") or ""})
    return out


# ── one system under several names ───────────────────────────────────────────────────────────

def _key(name: Any) -> str:
    return SY._fold(" ".join(str(name or "").split()))


def cluster(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """[{host, names, items}]: the items grouped into systems by the Overview's rules (`systems.merge_short_names`:
    the long and the short name of one system, a product written one word, two words or hyphenated, a maker's
    name alone). Two names that stand in one document as two rows are two systems; contradicting categories or
    makers keep names apart; a short name that fits two longer ones merges with neither. Nothing here adds a rule."""
    first: Dict[str, Dict[str, Any]] = {}
    all_rows: List[Dict[str, Any]] = []
    preset: Dict[str, str] = {}                              # Reading's own merge: an alias is its host's name
    for it in items:
        if it["origin"] == "reading":
            for a in it.get("also_written") or []:
                preset.setdefault(_key(a), _key(it["name"]))
    for it in items:
        k = _key(it["name"])
        if not k:
            continue
        if k in preset and preset[k] != k and any(_key(i["name"]) == preset[k] for i in items if i["origin"] == "reading"):
            continue
        row = {"fields": dict(it["fields"]), "doc_id": it["doc_id"], "document": it["document"],
               "where": it.get("where"), "quote": it.get("quote") or ""}
        all_rows.append(row)
        for s in it.get("sources") or []:                    # a merged Reading row also stands in its other documents
            if s.get("doc_id"):
                all_rows.append({**row, "doc_id": s["doc_id"]})
        if k not in first:
            first[k] = {**row, "fields": dict(row["fields"])}
    merged = SY.merge_short_names(list(first.values()), all_rows)
    out: List[Dict[str, Any]] = []
    owner: Dict[str, int] = {}
    for m in merged:
        names = [m["fields"]["name"]] + [a for a in m.get("also_written") or []]
        idx = len(out)
        out.append({"host": m["fields"]["name"], "names": [], "items": [], "keys": set()})
        for n in names:
            owner[_key(n)] = idx
            out[idx]["keys"].add(_key(n))
    for k, host in preset.items():                           # Reading's aliases belong where their host is
        if host in owner and k not in owner:
            owner[k] = owner[host]
            out[owner[host]]["keys"].add(k)
    for it in items:
        k = _key(it["name"])
        i = owner.get(k)
        if i is None:
            continue
        out[i]["items"].append(it)
        for n in [it["name"]] + list(it.get("also_written") or []):
            if n not in out[i]["names"]:
                out[i]["names"].append(n)
    for c in out:
        c["names"] = sorted(set(c["names"]) | {c["host"]}, key=lambda n: (-len(n), n))
    return [c for c in out if c["items"]]


# ── how a name is looked for in a document ───────────────────────────────────────────────────

_VERSION = SY._VERSION


def strength(name: Any) -> Optional[str]:
    """"strong": a name of two or more words that say which system (any case); "weak": ONE word (a short name, an
    acronym, a brand alone) that is looked for only as written, capitalised; None: nothing that says which system
    (only common words, versions and editions: "System", "Cloud Platform"). cg255's guard against a common word
    standing for a vendor, applied to systems."""
    from . import store as PST
    ws = SY.words(name)
    sig = [w for w in ws if w not in SY.GENERIC and w not in SY.EDITION and w not in PST.GENERIC and not _VERSION.match(w)]
    if not sig or sum(len(w) for w in ws) < 3:
        return None
    if len(ws) == 1:
        return "weak" if str(name).strip()[:1].isupper() else None
    return "strong"


def _name_rx(name: str) -> str:
    toks = re.findall(r"[^\W_]+(?:[.'][^\W_]+)*", str(name))
    return r"[\W_]+".join(re.escape(t) for t in toks)


_LEAD = " \t#>*-•●▪–·\"“'‘(["


def _sentence_initial_word(text: str, start: int, word: str) -> bool:
    """cg270: a one-word short name that is an ordinary capitalised word ("Reports", "Pipelines") says nothing
    when it opens a sentence of prose: every word is capitalised there. A cell or a heading that is the name
    alone still counts. An acronym ("ERP") or a name
    with an inner capital ("PineLedger") is still the system's name wherever it stands."""
    w = word.strip()
    if w.isupper() or any(ch.isupper() for ch in w[1:]):
        return False
    before = text[max(0, start - 40):start].rstrip(_LEAD)
    if before and before[-1] not in "\n.!?:;":
        return False
    after = text[start + len(word):start + len(word) + 40]
    return bool(re.match(r"[ \t]+[a-z]", after))          # prose goes on ("Reports were ..."); a cell or a heading does not


class Matcher:
    """Finds the systems named in a text. One pass: every strong name (case-insensitive, any separators) and every
    weak name (as written). A match inside a longer match ("ERP" in "Alderline ERP") is not counted for the
    shorter name."""

    def __init__(self, clusters: List[Dict[str, Any]]):
        strong: Dict[str, Optional[int]] = {}
        weak: Dict[str, Optional[int]] = {}
        for i, c in enumerate(clusters):
            for n in c["names"]:
                s = strength(n)
                if s is None:
                    continue
                if s == "strong":
                    k = " ".join(SY.words(n))
                    strong[k] = i if strong.get(k, i) == i else None
                else:
                    k = " ".join(str(n).split())
                    weak[k] = i if weak.get(k, i) == i else None
        self._strong, self._weak = strong, weak
        names_s = sorted((n for n, i in strong.items() if i is not None), key=len, reverse=True)
        self._names_s = {}
        self.rx_strong = None
        if names_s:
            parts = []
            for k in names_s:
                parts.append(r"[\W_]+".join(re.escape(w) for w in k.split()))
            self.rx_strong = re.compile(r"(?<![^\W_])(?:" + "|".join(parts) + r")(?![^\W_])", re.I)
        names_w = sorted((n for n, i in weak.items() if i is not None), key=len, reverse=True)
        self.rx_weak = re.compile(r"(?<![^\W_])(?:" + "|".join(re.escape(n) for n in names_w) + r")(?![^\W_])") if names_w else None

    def find(self, text: str) -> List[Tuple[int, int, int]]:
        """[(start, end, cluster index)] of the matches that are not inside a longer one."""
        spans: List[Tuple[int, int, int]] = []
        if self.rx_strong is not None:
            for m in self.rx_strong.finditer(text):
                i = self._strong.get(" ".join(SY.words(m.group(0))))
                if i is not None:
                    spans.append((m.start(), m.end(), i))
        if self.rx_weak is not None:
            for m in self.rx_weak.finditer(text):
                i = self._weak.get(" ".join(m.group(0).split()))
                if i is not None and not _sentence_initial_word(text, m.start(), m.group(0)):
                    spans.append((m.start(), m.end(), i))
        spans.sort(key=lambda s: (s[0], -(s[1] - s[0]), s[2]))
        out: List[Tuple[int, int, int]] = []
        end = -1
        for a, b, i in spans:
            if b <= end:
                continue                                    # inside a longer name
            out.append((a, b, i))
            end = max(end, b)
        return out


# ── quotes: sentences of due-diligence reports and company narratives ────────────────────────

# the closed list: (what the sentence is about, the words and phrases that say it). The order is the order of choice.
TOPICS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("version and end of support", ("end of support", "end of life", "out of support", "unsupported", "no longer supported",
                                    "version", "release", "patch level", "eol")),
    ("migration or replacement", ("migrate", "migrated", "migrating", "migration", "replace", "replaced", "replacing",
                                  "replacement", "decommission", "decommissioned", "retire", "retired", "sunset",
                                  "phase out", "phased out", "switch to", "switched to", "moved to")),
    ("outage or incident", ("outage", "outages", "incident", "incidents", "downtime", "breach", "disruption", "unplanned",
                            "failure", "failed", "crashed")),
    ("integration", ("integrate", "integrates", "integrated", "integration", "integrations", "interface", "interfaces",
                     "api", "middleware", "connector", "connects", "synchronised", "synchronized")),
    ("customisation", ("customised", "customized", "customisation", "customization", "customisations", "customizations",
                       "bespoke", "custom code", "modified", "modifications", "tailored")),
    ("licensing", ("licence", "licences", "license", "licenses", "licensing", "subscription", "named users", "seats",
                   "per user")),
    ("hosting", ("hosted", "hosting", "on premises", "on premise", "on prem", "cloud", "data centre", "data center",
                 "saas", "colocation", "virtualised", "virtualized")),
)
KINDS = tuple(k for k, _ in TOPICS)
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(\[])")
_BULLET = re.compile(r"^[\s\-•●▪–*·►>]+")


def topic_of(sentence: str) -> Optional[str]:
    """The closed-list topic a sentence is about, or None. Words only."""
    joined = " " + " ".join(re.findall(r"[a-z0-9]+", sentence.casefold())) + " "
    for kind, phrases in TOPICS:
        if any(f" {p} " in joined for p in phrases):
            return kind
    return None


def sentence_ranges(text: str) -> List[Tuple[int, int]]:
    """(start, end) of each sentence (a line, or a piece of a line up to a full stop), leading bullet marks
    and white space left out: `text[a:b]` is always the document's own characters."""
    out: List[Tuple[int, int]] = []
    pos = 0
    for line in text.split("\n"):
        line_end = pos + len(line)
        cuts = [pos] + [pos + m.end() for m in _SPLIT.finditer(line)] + [line_end + 1]
        for i in range(len(cuts) - 1):
            a, b = cuts[i], min(cuts[i + 1], line_end)
            seg = text[a:b]
            lead = len(_BULLET.match(seg).group(0)) if _BULLET.match(seg) else 0
            a += lead
            b = a + len(text[a:b].rstrip())
            if b > a:
                out.append((a, b))
        pos = line_end + 1
    return out


def choose_quotes(cands: List[Dict[str, Any]], limit: int = MAX_QUOTES) -> List[Dict[str, Any]]:
    """Up to `limit` candidates: the first of each topic of the closed list in turn (the list's order), then
    more in the documents' order; at most MAX_PER_DOC of one document. Deterministic."""
    cands = sorted(cands, key=lambda c: (c["doc_id"], c["start"]))
    per: Dict[str, int] = {}
    taken: List[Dict[str, Any]] = []

    def take(c):
        if len(taken) >= limit or c in taken or per.get(c["doc_id"], 0) >= MAX_PER_DOC:
            return
        taken.append(c)
        per[c["doc_id"]] = per.get(c["doc_id"], 0) + 1
    for kind in KINDS:
        for c in cands:
            if c["kind"] == kind:
                take(c)
                break
    for c in cands:
        take(c)
    return sorted(taken, key=lambda c: (c["doc_id"], c["start"]))


# ── one pass over the documents ──────────────────────────────────────────────────────────────

def _texts(store, doc_ids: Sequence[str]):
    for d in doc_ids:
        try:
            rows = store.query("SELECT text FROM document WHERE doc_id=?", (d,))
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            yield d, str(rows[0].get("text") or "")


def scan(store, doc_ids: Sequence[str], quote_docs: Set[str], matcher: Matcher,
         wanted: Dict[str, List[str]]) -> Tuple[Dict[int, Dict[str, int]], Dict[int, List[Dict[str, Any]]], Dict[Tuple[str, str], Tuple[int, int]]]:
    """One document at a time (nothing but the compact results is kept): ({cluster: {doc_id: places}},
    {cluster: quote candidates}, {(doc_id, quote): (start, end)} for the Reading quotes in `wanted`)."""
    places: Dict[int, Dict[str, int]] = {}
    cands: Dict[int, List[Dict[str, Any]]] = {}
    ranges: Dict[Tuple[str, str], Tuple[int, int]] = {}
    for did, text in _texts(store, doc_ids):
        for q in wanted.get(did, ()):
            a = text.find(q)
            if a >= 0:
                ranges[(did, q)] = (a, a + len(q))
        found = matcher.find(text[:READ_CHARS])
        if not found:
            continue
        for _a, _b, i in found:
            d = places.setdefault(i, {})
            d[did] = d.get(did, 0) + 1
        if did not in quote_docs:
            continue
        starts = [a for a, _b, _i in found]
        for a, b in sentence_ranges(text[:READ_CHARS]):
            lo, hi = bisect.bisect_left(starts, a), bisect.bisect_left(starts, b)
            hit = [found[j] for j in range(lo, hi) if found[j][1] <= b]
            if not hit:
                continue
            named = []
            for _x, _y, i in hit:
                if i not in named:
                    named.append(i)
            if len(named) >= 3 or b - a > MAX_SENTENCE:      # a list of systems is about none of them
                continue
            i = named[0]                                     # a sentence about the first system it names, not the others
            kind = topic_of(text[a:b])
            if kind:
                cands.setdefault(i, []).append({"doc_id": did, "start": a, "end": b, "kind": kind, "text": text[a:b]})
    return places, cands, ranges


# ── the pages ────────────────────────────────────────────────────────────────────────────────

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", CT.fold(text)).strip("-")[:60] or "x"


def system_id(host: str, taken: Set[str]) -> str:
    pid = "system:" + _slug(host)
    if pid in taken:
        pid += "-" + hashlib.sha1(_key(host).encode()).hexdigest()[:6]
    return pid


def _norm_val(role: str, v: str) -> str:
    if role == "annual_cost":
        return re.sub(r"[^0-9.]", "", str(v).replace(",", ""))
    return CT.fold(v)


def _model_src(it: Dict[str, Any], ranges: Dict[Tuple[str, str], Tuple[int, int]], src: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    s = src or {"document": it["document"], "doc_id": it["doc_id"], "where": it.get("where"), "quote": it.get("quote") or ""}
    r = ranges.get((s["doc_id"], s.get("quote") or ""))
    return {"document": s.get("document") or it["document"], "doc_id": s["doc_id"], "where": s.get("where"),
            "quote": s.get("quote") or "", "char_start": r[0] if r else s.get("char_start"),
            "char_end": r[1] if r else s.get("char_end")}


def row_key(it: Dict[str, Any]) -> str:
    """cg277: a short id of one register row (its document and the cell of its name)."""
    return "r" + hashlib.sha1(f"{it['doc_id']}|{it.get('where')}".encode()).hexdigest()[:6]


def _cut_at_row(facts: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """cg277: the first `limit` facts, but never in the middle of a register row: a row is kept whole or left out."""
    if len(facts) <= limit:
        return facts
    cut = limit
    r = facts[cut].get("row")
    if r and facts[cut - 1].get("row") == r:
        while cut > 0 and facts[cut - 1].get("row") == r:
            cut -= 1
    return facts[:cut] if cut else facts[:limit]


def row_groups(c: Dict[str, Any], facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg277: the register rows the page's facts come from, in order: {id, document, where}. The facts name their row
    (`fact["row"]`); a person and an AI app both read a row's cells together."""
    have = {f["row"] for f in facts if f.get("row")}
    out = []
    for it in c["items"]:
        if it["origin"] == "table":
            k = row_key(it)
            if k in have and all(o["id"] != k for o in out):
                out.append({"id": k, "document": it["document"], "where": it.get("where")})
    return out


def _facts(pid: str, c: Dict[str, Any], ranges) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    facts: List[Dict[str, Any]] = []
    for it in c["items"]:
        if it["origin"] == "table":
            rk = row_key(it)
            for x in it["cells"]:
                if x["role"] == "name":
                    continue
                # cg277: every cell carries the row it came from, so a version is never read beside another
                # row's environment (one row per environment of one system)
                facts.append({"id": pid + ":" + hashlib.sha1(f"{it['doc_id']}|{x['row']}|{x['column']}|{x['cell']}".encode()).hexdigest()[:8],
                              "role": x["role"], "label": x["label"], "value": x["value"], "source": _csrc(it, x), "row": rk})
            continue
        own = _model_src(it, ranges)
        pool = [own] + [_model_src(it, ranges, s) for s in it.get("sources") or [] if s.get("doc_id")]
        for role, key, label in (("vendor", "vendor", "Maker / vendor"), ("hosting", "hosting", "Hosting"),
                                 ("category", "category", "Category")):
            v = it["fields"].get(key)
            if not v:
                continue
            src = own
            if role == "vendor":                              # cited to the quote that says it
                src = next((s for s in pool if CT.fold(v) and CT.fold(v) in CT.fold(s["quote"])), own)
            facts.append({"id": pid + ":" + hashlib.sha1(f"{it['doc_id']}|{it['fid']}|{key}".encode()).hexdigest()[:8],
                          "role": role, "label": label, "value": str(v), "source": src, "by_model": True})
    facts = _cut_at_row(facts, MAX_FACTS)
    diffs: List[Dict[str, Any]] = []
    for role in DIFFERS:
        mine = [f for f in facts if f["role"] == role]
        per: Dict[str, Set[str]] = {}
        for f in mine:                                        # a register is a document, or a sheet of one
            sheet = str(f["source"].get("where") or "").split("!")[0] if "!" in str(f["source"].get("where") or "") else ""
            per.setdefault(f["source"]["doc_id"] + "|" + sheet, set()).add(_norm_val(role, f["value"]))
        if len(per) > 1 and len({frozenset(v) for v in per.values()}) > 1:
            for f in mine:
                f["differs"] = True
            diffs.append({"role": role, "label": mine[0]["label"],
                          "values": [{"value": f["value"], "source": f["source"]} for f in mine]})
    return facts, diffs


_RANK = {"retired": 3, "planned": 2, "offered": 1, "in use": 0}


def _state(c: Dict[str, Any], ranges) -> Dict[str, Any]:
    """In use, retired, planned (the Overview's `state.py` words) or offered by a vendor, with the cell or quote it
    comes from. Sources that disagree are all listed; the first of the stronger word is the state ("retired" over
    "planned" over "in use"), and `differs` says so."""
    seen: List[Dict[str, Any]] = []
    for it in c["items"]:
        if it["origin"] == "table":
            st = it.get("state")
            if st:
                seen.append({"value": st["value"], "text": st["text"], "source": st["source"]})
        elif it.get("state_class"):
            seen.append({"value": it["state_class"], "text": it.get("state_text") or "", "source": _model_src(it, ranges),
                         "by_model": True})
    plain = any(not (it.get("state") if it["origin"] == "table" else it.get("state_class")) for it in c["items"])
    if plain or any(s["value"] != "offered" for s in seen):        # cg270: the company's own row, even silent, wins
        seen = [s for s in seen if s["value"] != "offered"]
    if not seen:
        return {"value": "in use"}
    seen.sort(key=lambda s: -_RANK.get(s["value"], 0))
    best = seen[0]
    out = {"value": best["value"], "text": best["text"], "source": best["source"]}
    if best.get("by_model"):
        out["by_model"] = True
    if len({s["value"] for s in seen}) > 1:
        out["differs"] = True
        out["also"] = [{"value": s["value"], "text": s["text"], "source": s["source"]} for s in seen[1:]]
    return out


def _yours(names: List[str], notes: List[Dict[str, Any]], corrections: Dict[str, Dict[str, Any]],
           longer: Sequence[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    own = {CT.fold(n) for n in names}
    cl = []
    for slot, c in sorted(corrections.items()):
        parts = slot.split("|")
        if len(parts) < 3 or parts[0] != "t_systems" or CT.fold(parts[1]) not in own:
            continue
        orig = c.get("original") or {}
        src = orig.get("source") or {}
        cl.append({"label": {"row": "This system"}.get(parts[2], parts[2]), "value": c.get("value"), "was": orig.get("value"),
                   "was_source": {k: src.get(k) for k in ("document", "doc_id", "where", "quote") if src.get(k)} or None,
                   "note": (str(c["note"]).splitlines() or [""])[0][:160] if c.get("note") else None, "at": c.get("at")})
    if cl:
        out["corrections"] = cl
    keys = [CT.fold(n) for n in names if strength(n) == "strong"]
    drop = [re.compile(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])") for k in sorted(longer, key=len, reverse=True)]
    mine = []
    for n in notes:
        text = n["folded"]
        for rx in drop:
            text = rx.sub(" ", text)
        if any(re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", text) for k in keys):
            mine.append({"id": n["id"], "first_line": n["first_line"]})
    if mine:
        out["notes"] = mine[:10]
    return out


def build(ov: Dict[str, Any], store, docs: List[Dict[str, Any]], names_of: Dict[str, str], kind_of, excluded: Set[str], older: Sequence[str],
          vendor_pages: Dict[str, Dict[str, Any]], notes, corrections) -> Dict[str, Dict[str, Any]]:
    """{page id: system page}. `vendor_pages`: {the vendor's exact key (`pages.build._pkey`): {id, title}} of the
    vendor pages that exist: a system links to its vendor's page only by the same vendor, never by a guess."""
    from . import build as B
    skip = set(excluded) | set(older)
    items = reading_rows(ov) + read_tables(store, skip)
    if not items:
        return {}
    have = _existing(store, {i["doc_id"] for i in items})
    items = [i for i in items if i["doc_id"] in have]                   # a forgotten document's rows are never used
    clusters = cluster(items)[:MAX_SYSTEMS]
    if not clusters:
        return {}
    matcher = Matcher(clusters)
    wanted: Dict[str, List[str]] = {}
    for c in clusters:
        for it in c["items"]:
            if it["origin"] == "reading":
                for s in [{"doc_id": it["doc_id"], "quote": it.get("quote")}] + list(it.get("sources") or []):
                    if s.get("doc_id") and s.get("quote"):
                        wanted.setdefault(s["doc_id"], []).append(str(s["quote"]))
    doc_ids = [d["doc_id"] for d in docs if d["doc_id"] not in skip]
    quote_docs = {d for d in doc_ids if kind_of(d) in ("dd_report", "company_narrative")}
    places, cands, ranges = scan(store, doc_ids, quote_docs, matcher, wanted)
    pages: Dict[str, Dict[str, Any]] = {}
    taken: Set[str] = set()
    for i, c in enumerate(clusters):
        pid = system_id(c["host"], taken)
        taken.add(pid)
        facts, diffs = _facts(pid, c, ranges)
        reg_docs = {it["doc_id"] for it in c["items"] if it["origin"] == "table"}
        read_docs = {it["doc_id"] for it in c["items"] if it["origin"] == "reading"}
        for it in c["items"]:
            read_docs |= {s["doc_id"] for s in it.get("sources") or [] if s.get("doc_id")}
        mine = places.get(i, {})
        docs_out = []
        seen: Set[str] = set()
        for did in sorted(reg_docs):
            docs_out.append({"doc_id": did, "name": names_of.get(did, _doc_name(c, did)), "role": "register", "places": mine.get(did, 0)})
            seen.add(did)
        for did in sorted(read_docs - seen):
            docs_out.append({"doc_id": did, "name": names_of.get(did, _doc_name(c, did)), "role": "report", "places": mine.get(did, 0)})
            seen.add(did)
        for n, did in sorted(((n, d) for d, n in mine.items() if d not in seen), key=lambda x: (-x[0], x[1]))[:MAX_DOCS]:
            docs_out.append({"doc_id": did, "name": names_of.get(did, did), "role": "mentions", "places": n})
        quotes = []
        for q in choose_quotes(cands.get(i, [])):
            quotes.append({"id": pid + ":q" + hashlib.sha1(f"{q['doc_id']}|{q['start']}".encode()).hexdigest()[:8],
                           "clause": q["kind"], "heading": None, "text": q["text"],
                           "source": {"document": names_of.get(q["doc_id"], q["doc_id"]), "doc_id": q["doc_id"],
                                      "where": f"characters {q['start']}-{q['end']}", "quote": q["text"],
                                      "char_start": q["start"], "char_end": q["end"]}})
        vendors = []
        for f in facts:
            if f["role"] == "vendor":
                v = vendor_pages.get(B._pkey(f["value"]))
                if v and all(x["id"] != v["id"] for x in vendors):
                    vendors.append({"id": v["id"], "title": v["title"]})
        keyset = {CT.fold(n) for n in c["names"]}
        longer = sorted({CT.fold(n) for o in clusters if o is not c for n in o["names"]
                         if CT.fold(n) not in keyset and any(re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", CT.fold(n)) for k in keyset if k)})
        rows = row_groups(c, facts)
        page = {"id": pid, "kind": "system", "title": c["host"], "names": sorted(c["names"]), "state": _state(c, ranges),
                "facts": facts, "differences": diffs, **({"rows": rows} if rows else {}), "documents": docs_out, "vendors": vendors, "quotes": quotes,
                "yours": _yours(c["names"], notes, corrections, longer),
                "read_by_model": any(f.get("by_model") for f in facts)}
        if facts or quotes or docs_out:
            pages[pid] = page
    return pages


def _doc_name(c: Dict[str, Any], did: str) -> str:
    for it in c["items"]:
        if it["doc_id"] == did:
            return it["document"]
        for s in it.get("sources") or []:
            if s.get("doc_id") == did and s.get("document"):
                return s["document"]
    return did


def _existing(store, ids: Set[str]) -> Set[str]:
    out: Set[str] = set()
    ids = sorted(ids)
    for i in range(0, len(ids), 200):
        part = ids[i:i + 200]
        try:
            rows = store.query(f"SELECT doc_id FROM document WHERE doc_id IN ({','.join('?' * len(part))})", tuple(part))
        except Exception:  # noqa: BLE001
            continue
        out |= {r["doc_id"] for r in rows}
    return out


def match_keys(page: Dict[str, Any]) -> Dict[str, List[str]]:
    """How a question names this system: the strong names as folded text ("keys"), the weak ones (a short name
    that is a single word) only as written, capitalised ("cs": matched against the question as typed)."""
    from . import store as PST
    keys, cs = [], []
    for n in page["names"]:
        s = strength(n)
        if s == "strong" and PST._specific(CT.fold(n)):
            keys.append(CT.fold(n))
        elif s == "weak":
            cs.append(" ".join(str(n).split()))
    return {"keys": sorted(set(keys)), "cs": sorted(set(cs))}
