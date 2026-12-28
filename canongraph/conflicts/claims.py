"""Comparable CLAIMS, from every place a memory states a value.

  text   mined deterministically from each document's sentences: an ASPECT the lexicon knows
         (revenue, ARR, headcount, customers …) + a number in the same sentence + the entity the
         sentence names (the linker's dictionary of graph entities; when the sentence names none,
         the document's SUBJECT — the organization it links most — marked as such);
  fact   property values the graph holds or is asked to hold: every accepted value (with its
         sources and trust, from autonomy.trust) and every pending finding's value — for
         single-valued properties, numeric metric values, dates and statuses (not free text:
         two `summary` sentences differing is not a disagreement);
  table  numeric cells of extracted tables: the row's label names the entity, the column
         header names the aspect and (often) the period; cell provenance is the citation.

Every claim carries where it is (doc, chunk, char span, quote), the document's own date, its
trust state when it is a graph fact, and its scope keys (conflicts/scope.py).
"""
from __future__ import annotations

import bisect
import functools
import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import aspects as AS
from . import normalize as N
from .scope import ASPECTS, aspect_in, aspect_kind, aspects_in, scope_of

ENTITY_TYPES_FOR_SUBJECT = ("organization", "company")
NUMERIC_PROPS = ("value", "amount", "price", "headcount", "employees", "revenue", "arr",
                 "count", "size")
DATE_PROPS = ("date", "due", "founded", "deadline", "close_date", "start", "end")
STATUS_PROPS = ("status", "state", "stage")


def claim_id(*parts: Any) -> str:
    return "cl:" + hashlib.sha256(json.dumps(parts, sort_keys=True, default=str)
                                  .encode()).hexdigest()[:16]


_END = re.compile(r"(?<!\b[A-Z])(?<!\b(?:Mr|Ms|Dr|Co|vs|St))[.!?](?=\s|$)|\n")


def sentences(text: str) -> Iterable[Tuple[int, int, str]]:
    """(start, end, sentence) — a sentence ends at . ! ? followed by space/end (so "$38.4M" and
    "U.S." stay whole) or at a newline."""
    text = text or ""
    pos = 0
    for m in _END.finditer(text):
        end = m.end()
        seg = text[pos:end]
        if seg.strip():
            lead = len(seg) - len(seg.lstrip())
            yield pos + lead, pos + lead + len(seg.strip()), seg.strip()
        pos = end
    if text[pos:].strip():
        seg = text[pos:]
        lead = len(seg) - len(seg.lstrip())
        yield pos + lead, pos + lead + len(seg.strip()), seg.strip()


_WORD = re.compile(r"[A-Za-z]+")
_CALENDAR_WORDS = {"january", "february", "march", "april", "may", "june", "july", "august",
                   "september", "october", "november", "december", "monday", "tuesday",
                   "wednesday", "thursday", "friday", "saturday", "sunday", "today",
                   "yesterday", "tomorrow"}


def _doc_year(doc_date) -> Optional[int]:
    return divmod(doc_date[1], 12)[0] if doc_date else None


class Corpus:
    """What the claim miners read, gathered once: documents (text, date, chunks), the linker
    dictionary, entity names/types, the trust index and the log fold."""

    def __init__(self, S, store=None):
        from ..autonomy import logfold, timescope, trust
        self.S = S
        self.s = store or S._store()
        self.fold = logfold.cached(self.s)
        self.trust = trust.index(self.s)
        self.docs: Dict[str, Dict[str, Any]] = {}
        # CG 2.6: the AUTHORITATIVE document date (canongraph/docdates), not the header alone
        from ..docdates import fold as _dfold
        _dates = _dfold.dates(self.s)
        # cg27: the memory's fiscal-year start — how "FY26" / "Q3 FY26" in a claim are read
        from ..docdates import fiscal as _fiscal
        self.fy_start = _fiscal.start_month(self.s)
        for d in self.s.current_documents():
            text = d.get("text") or ""
            dd = _dates.get(d["doc_id"]) if d["doc_id"] in _dates else None
            self.docs[d["doc_id"]] = {"text": text, "source": d.get("source") or d["doc_id"],
                                      "date": ((int(dd["from_month"]), int(dd["to_month"]))
                                               if dd else (None if d["doc_id"] in _dates else
                                                           timescope.document_date(text))),
                                      "date_display": (dd or {}).get("display"),
                                      "chunks": []}
        try:
            for c in self.s.document_chunks_all():
                if c.get("doc_id") in self.docs:
                    self.docs[c["doc_id"]]["chunks"].append(c)
        except Exception:  # noqa: BLE001
            pass
        self.dict = S._link_dictionary()
        self.names: Dict[str, str] = {}
        self.types: Dict[str, str] = {}
        for e in self.s.current_entities():
            props = e.get("properties") or {}
            self.names[e["entity_id"]] = props.get("name") or e.get("natural_key")
            self.types[e["entity_id"]] = e.get("entity_type")
        self.degree: Dict[str, int] = {}
        for r in self.s.current_relationships():
            for k in ("from_entity_id", "to_entity_id"):
                self.degree[r[k]] = self.degree.get(r[k], 0) + 1
        self._subjects: Dict[str, Optional[str]] = {}
        self._mentions: Dict[str, List[Tuple[int, int, str, str]]] = {}
        self._starts: Dict[str, List[int]] = {}
        self._measures = None

    # ── cg31: the document's own reporting period, and names that are common nouns ──────────

    def doc_period(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """The period a document REPORTS ON when its title says so ("… Board pack - Q4 FY25",
        "Monthly report - May 2025", "FY2025 annual report"): the file name first, then the
        opening line. A measure over a period that states none, in such a document, is that
        period's figure. None when the title names no dated period."""
        cache = self.__dict__.setdefault("_doc_periods", {})
        if doc_id in cache:
            return cache[doc_id]
        import os
        doc = self.docs.get(doc_id) or {}
        got = None
        for src in (os.path.basename(str(doc.get("source") or "")).replace("_", " "),
                    (doc.get("text") or "")[:160].split("\n", 1)[0]):
            per = N.parse_period(src, None, self.fy_start)
            if per and per.get("first") is not None and per.get("last") is not None and (
                    re.search(r"Q\d|H\d|FY", str(per.get("label") or ""))
                    or (per["first"] == per["last"]
                        and re.search(r"\bmonth(?:ly)?\b", src, re.IGNORECASE))):
                # a REPORTING period: a quarter, a half, a fiscal year, a monthly report's
                # month — not a date ("Overview, March 2026" is when it was written)
                got = per
                break
        cache[doc_id] = got
        return got

    def relative(self, doc_id: str, grain: str) -> Optional[Dict[str, Any]]:
        """`grain` ("quarter" / "month" / "year" / "ytd") of THIS document's period: its title's
        period when that is of the grain, else the one holding the document's date."""
        doc = self.docs.get(doc_id) or {}
        own = self.doc_period(doc_id)
        span = {"quarter": 3, "month": 1, "year": 12}.get(grain)
        if own and span and own["last"] - own["first"] + 1 == span:
            return {**own, "basis": "document"}
        d = doc.get("date")
        end = own["last"] if own else (d[1] if d else None)
        if end is None:
            return None
        y, m0 = divmod(int(end), 12)
        if grain == "quarter":
            first = y * 12 + (m0 // 3) * 3
            return {"label": f"{y}-Q{m0 // 3 + 1}", "first": first, "last": first + 2,
                    "basis": "document"}
        if grain == "month":
            return {"label": f"{y}-{m0 + 1:02d}", "first": end, "last": end, "basis": "document"}
        if grain == "year":
            return {"label": str(y), "first": y * 12, "last": y * 12 + 11, "basis": "document"}
        if grain == "ytd":
            return {"label": f"YTD to {y}-{m0 + 1:02d}", "first": None, "last": None,
                    "basis": "document"}
        return None

    def common_noun(self, eid: Optional[str]) -> bool:
        """An entity whose one-word name is an ordinary word in these documents — written in
        lower case ("widget", "data", "total", "capital", "launch") at least a fifth as often as
        capitalised — or a month / weekday. Such a name in a sentence is the word, not the thing:
        it never makes a claim ABOUT the entity (cg31: 21 of 80 sampled conflicts were statuses
        and figures filed on single common words and month names)."""
        if not eid:
            return False
        stats = self.__dict__.get("_word_stats")
        if stats is None:
            stats = self._word_stats = self._count_words()
        name = str(self.names.get(eid) or "").strip()
        low = name.lower()
        if low in _CALENDAR_WORDS:
            return True
        if not re.fullmatch(r"[A-Za-z][a-z]+", name) and not re.fullmatch(r"[A-Z][A-Z]+", name):
            return False
        lc, tc = stats.get(low, (0, 0))
        # a name is (almost) never written in lower case; a word often is, even when headings
        # and table labels capitalise it more ("Total", "TOTAL")
        return lc >= 3 and lc * 4 >= tc

    def _count_words(self) -> Dict[str, Tuple[int, int]]:
        """{word: (lower-case occurrences, capitalised occurrences)} over every document."""
        from collections import Counter
        low, cap = Counter(), Counter()
        for d in self.docs.values():
            for w in _WORD.findall(d.get("text") or ""):
                if w.islower():
                    low[w] += 1
                else:
                    cap[w.lower()] += 1
        return {k: (low.get(k, 0), cap.get(k, 0)) for k in set(low) | set(cap)}

    def ordinary_word(self, word: str) -> bool:
        """Written in lower case in these documents at least as often as capitalised."""
        stats = self.__dict__.get("_word_stats")
        if stats is None:
            stats = self._word_stats = self._count_words()
        lc, tc = stats.get(word.lower(), (0, 0))
        return lc >= 1 and lc >= tc

    @property
    def measures(self):
        """The measure vocabulary for this memory (conflicts/measures.py) — built lazily."""
        if self._measures is None:
            from .measures import Measures
            self._measures = Measures(self)
        return self._measures

    def mentions(self, doc_id: str) -> List[Tuple[int, int, str, str]]:
        """[(start, end, entity_id, how)] in the DOCUMENT: the linker's matches (names, aliases,
        natural keys — `how` = "linked") plus coreference ("the company", "its CFO", "she" —
        `how` = "coref:<rule>") resolved at or above coref's own confidence bar."""
        if doc_id not in self._mentions:
            text = self.docs[doc_id]["text"]
            ms = [(m.start, m.end, m.entity_ids[0], "linked") for m in self.links(text)]
            try:
                from .. import coref
                if coref.enabled() and ms:
                    named = [coref.Mention(a, b, text[a:b], self.types.get(e) or "", e)
                             for a, b, e, _h in ms]
                    res = coref.resolve(text, named)
                    for r in res.within(0, len(text)):
                        eid = r.entity_id or next((e for a, b, e, _h in ms
                                                   if text[a:b] == r.name), None)
                        if eid:
                            ms.append((r.start, r.end, eid, f"coref:{r.rule}"))
            except Exception:  # noqa: BLE001 - coref is an enhancement; names still link
                pass
            self._mentions[doc_id] = sorted(ms)
        return self._mentions[doc_id]

    def mentions_in(self, doc_id: str, lo: int, hi: int) -> List[Tuple[int, int, str, str]]:
        """The mentions STARTING in [lo, hi], in `mentions` order — a superset of every mention
        inside [lo, hi) found by bisection (cg29: the claim miners filtered the whole document's
        mention list once per sentence; callers keep their own exact conditions)."""
        ms = self.mentions(doc_id)
        starts = self._starts.get(doc_id)
        if starts is None or len(starts) != len(ms):
            starts = self._starts[doc_id] = [m[0] for m in ms]
        i = bisect.bisect_left(starts, lo)
        j = bisect.bisect_right(starts, hi)
        return ms[i:j]

    def chunk_of(self, doc_id: str, a: int, b: int) -> Optional[str]:
        for c in self.docs.get(doc_id, {}).get("chunks") or []:
            ca, cb = c.get("char_start"), c.get("char_end")
            if isinstance(ca, int) and isinstance(cb, int) and ca <= a < cb:
                return c.get("chunk_id")
        return None

    def links(self, text: str):
        from ..linker import link_chunk
        return link_chunk(text, self.dict) if self.dict is not None and len(self.dict) else []

    def confirmed_subject(self) -> Optional[Dict[str, Any]]:
        """cg49: the subject a person CONFIRMED (canongraph/subject_links.py) — `{entity_id,
        forms}` — or None. Read once per corpus."""
        if "_confirmed" not in self.__dict__:
            got = None
            try:
                from .. import subject_links as SL
                cur = SL.confirmation(self.s)
                if cur is not None:
                    sid = self.s.find_endpoint_id(cur.get("entity_type") or "organization",
                                                  cur["subject"])
                    if sid and sid in self.names:
                        forms = [f for f in [self.names.get(sid), cur["subject"],
                                             *(cur.get("forms") or [])] if f]
                        got = {"entity_id": sid, "forms": list(dict.fromkeys(forms))}
            except Exception:  # noqa: BLE001 - no confirmation: the per-document rule decides
                got = None
            self._confirmed = got
        return self._confirmed

    def subject(self, doc_id: str) -> Optional[str]:
        """The organization a document is ABOUT.

        cg49: when a person CONFIRMED the memory's subject and the document's title line or file
        name names one of its forms, the document is about THAT subject — measured on a real
        diligence folder, every document was titled with the deal's codename, yet the most-named
        organization in each title region differed (the advisor's firm on its report's cover, the
        legal name in the management deck, the codename in the analysis), so the same unattributed
        figure was filed on three different subjects and no two documents ever compared.
        Otherwise: the organization it names most in its title region (ties: first named)."""
        if doc_id not in self._subjects:
            conf = self.confirmed_subject()
            if conf is not None:
                from .. import subject_links as SL
                doc = self.docs[doc_id]
                if SL.title_anchor(doc.get("source"), doc.get("text") or "",
                                   conf["forms"]) is not None:
                    self._subjects[doc_id] = conf["entity_id"]
                    return self._subjects[doc_id]
            counts: Dict[str, List[int]] = {}
            for m in self.links(self.docs[doc_id]["text"]):
                eid = m.entity_ids[0]
                if self.types.get(eid) in ENTITY_TYPES_FOR_SUBJECT:
                    counts.setdefault(eid, [0, m.start])[0] += 1
            best = sorted(counts.items(), key=lambda kv: (-kv[1][0], kv[1][1]))
            if not best:                     # a deck may name its subject only in its file name
                named = {m.entity_ids[0] for m in self.links(str(self.docs[doc_id].get("source") or "").replace("_", " "))
                         if self.types.get(m.entity_ids[0]) in ENTITY_TYPES_FOR_SUBJECT}
                best = [(e, [0, 0]) for e in named] if len(named) == 1 else []
            # CG 2.8: a document is ABOUT an organization only when its title says so — the file
            # name or the opening lines name it. The most-named organization of a churn list or a
            # competitor deck is not the subject of every unattributed figure in it.
            doc = self.docs[doc_id]
            head = f"{str(doc.get('source') or '').replace('_', ' ')}\n{(doc.get('text') or '')[:300]}"
            titled = {m.entity_ids[0] for m in self.links(head)}
            best = [kv for kv in best if kv[0] in titled]
            self._subjects[doc_id] = best[0][0] if best else None
        return self._subjects[doc_id]


def _claim(**kw) -> Dict[str, Any]:
    kw["id"] = claim_id(kw["source_kind"], kw["entity_id"], kw["aspect"], kw.get("doc_id"),
                        kw.get("char_start"), kw.get("value_text"))
    return kw


# ── text ────────────────────────────────────────────────────────────────────────────────────

from .shares import mine_shares  # noqa: E402

NOT_SUBJECTS = ("metric", "dataset", "document", "topic")
TABULAR_EXT = (".csv", ".tsv", ".xlsx", ".xls")


def mine_text(corpus: Corpus, doc_id: str) -> List[Dict[str, Any]]:
    doc = corpus.docs[doc_id]
    if str(doc.get("source") or doc_id).lower().endswith(TABULAR_EXT):
        return []           # a spreadsheet's numbers are read as CELLS (mine_tables), with units
    text, year = doc["text"], _doc_year(doc["date"])
    out = []
    for a, b, sent in sentences(text):
        out += _mine_status(corpus, doc_id, doc, a, b, sent)
        # percentage SHARES first (conflicts/shares.py): what they are a share of and whose
        shares, taken = mine_shares(corpus, doc_id, doc, a, b, sent, year)
        out += shares
        found = [f for f in corpus.measures.aspects_in(sent)
                 if not any(f[1] < y and x < f[2] for x, y in taken)]
        if not found:
            continue
        nums = _numbers(sent)
        if figure_row(sent, nums):
            # cg49: a table row flattened into text ("Net sales 407,923 366,047 357,562") — its
            # column headings (the periods, the entities) are not in the sentence, so no figure
            # in it can be attributed; the table, when extracted, is read as cells instead
            continue
        used = {n[0] for n in nums if any(n[0] < y and x < n[1] for x, y in taken)}
        for k, asp in enumerate(found):
            aspect, sa, sb = asp
            # this aspect's CLAUSE: from the previous aspect's end to the next one's start —
            # "sales of £198M and adjusted EBITDA of £27.5M" gives each its own number and scope
            lo = found[k - 1][2] if k else 0
            hi = found[k + 1][1] if k + 1 < len(found) else len(sent)
            if corpus.measures.vtype(aspect) == "date":
                out += _mine_date(corpus, doc_id, doc, a, b, sent, asp)
                continue
            if corpus.measures.vtype(aspect) != "number":
                continue
            # cg31: the measure must be the head of its phrase ("Tax on foreign income",
            # "revenue uplift", "Sales & Marketing" are other measures)
            named = [(m[0] - a, m[1] - a) for m in corpus.mentions_in(doc_id, a, b)
                     if a <= m[0] and m[1] <= b and not corpus.common_noun(m[2])]
            if AS.measure_phrase_reason(sent, sa, sb, named):
                continue
            # CG 2.8 aspect model (conflicts/aspects.py): a number that counts ANOTHER noun
            # ("churn … 4 clients") is not this measure's; a derived measure (a table heading or
            # a recurring phrase, not the lexicon) takes only a number bound to it ("order
            # backlog was $910M"), never one that is merely nearby ("closed deals on 30K")
            # (the measure dictionary is curated like the lexicon: cg49)
            derived = not {"lexicon", "dictionary"} & set(
                corpus.measures.sources.get(aspect, ["lexicon"]))
            surfs = corpus.measures.surfaces_of(aspect)

            def _ok(n, sa=sa, sb=sb, derived=derived, surfs=surfs, aspect=aspect):
                noun = AS.counted_noun(sent, n[1], n[2])
                if noun and not AS.noun_is_measure(noun, aspect, surfs):
                    return False
                return not derived or AS.bound(sent, sa, sb, n[0], n[1])
            cand = [n for n in nums if n[0] not in used and _ok(n) and
                    not _breakdown_of_previous(sent, n, nums)]
            unit_hint = corpus.measures.unit_hint(aspect)
            if unit_hint == "currency":
                # cg49: the measure dictionary says what unit a figure is in — a money measure
                # takes an amount, never the ratio or count beside it ("IT run-rate 1.7% of net
                # sales = $6.4M", "11 FTE, $1.9M loaded")
                cand = [n for n in cand if _is_money(n)]
            elif unit_hint == "count":
                cand = [n for n in cand if not n[2].get("currency") and n[2].get("unit") != "%"]
            elif corpus.measures.currency(aspect) and any(_is_money(n) for n in cand):
                cand = [n for n in cand if _is_money(n)]
            after = [n for n in cand if sb <= n[0] < hi]
            before = [n for n in cand if lo <= n[0] and n[1] <= sa]
            pick = min(after, key=lambda n: n[0] - sb) if after else (
                max(before, key=lambda n: n[1]) if before else None)
            if after and before:
                # cg49: "a $6.9 million annual operating budget, and $11.2 million of …" — the
                # amount attached to the measure (nothing but its modifiers between them) is its
                # figure, not the next one across a comma or an "and"
                nb = max(before, key=lambda n: n[1])
                if not _CLAUSE_GAP.search(sent[nb[1]:sa]) and \
                        _CLAUSE_GAP.search(sent[sb:pick[0]]) and sa - nb[1] <= 40:
                    pick, after = nb, []
            if pick is None or (after and pick[0] - sb > 60) or (not after and sa - pick[1] > 40):
                continue
            used.add(pick[0])
            # the entity: the nearest linked mention BEFORE the aspect in this sentence, else
            # the document's subject (marked)
            # names, aliases and coreference ("the company", "its") before the measure
            # (a `metric` entity named in the sentence is the MEASURE, not the subject)
            prior = [m for m in corpus.mentions_in(doc_id, a, a + sa) if a <= m[0] and m[1] <= a + sa
                     and corpus.types.get(m[2]) not in NOT_SUBJECTS
                     and not corpus.common_noun(m[2])]
            basis = "named"
            if prior:
                eid = prior[-1][2]
                if prior[-1][3] != "linked":
                    basis = prior[-1][3]
            else:
                eid, basis = corpus.subject(doc_id), "document_subject"
                # a BREAKDOWN line ("Rival - 4 clients", "Pricing: 90k churn"): its figures
                # belong to the line's label, a category, not to the document's subject
                if AS.breakdown_label(sent, sa):
                    continue
                # cg31: a table row written out as text ("Founded | <year>" in a comparison of
                # many companies) is a cell of that row's entity, not the document's; a sentence
                # that opens with an unknown name is that name's
                if "|" in sent or _names_another_subject(corpus, doc_id, a, sent):
                    continue
                # cg49b: a LIST of several subjects (a pipeline note's one line per deal, a
                # portfolio list) — the line this sentence sits on names another subject before
                # it ("- Project X: a tutoring company. EBITDA $21M."): the figure is that
                # line's, not the document's subject's — no claim
                if line_names_other(corpus, doc_id, a, eid):
                    continue
                # the sentence names other subjects (after the measure) but not the document's:
                # whose figure it is is ambiguous — no claim
                later = {m[2] for m in corpus.mentions_in(doc_id, a + sa, b) if a + sa <= m[0] and m[1] <= b
                         and corpus.types.get(m[2]) in ENTITY_TYPES_FOR_SUBJECT}
                if later and eid not in later:
                    continue
            if not eid:
                continue
            if corpus.common_noun(eid):
                continue
            val = pick[2]
            unit_cls, unit_txt = AS.after_unit(sent, pick[1])
            noun = AS.counted_noun(sent, pick[1], pick[2])
            unit = AS.text_unit(val, aspect, bool(noun), unit_cls)
            # cg31: a percentage stated for an amount of money is its growth, margin or share —
            # never the amount ("Revenue: N%", "EBITDA%: N%")
            if unit == "percent" and aspect in AS.MONEY_MEASURES:
                continue
            # "1,000 ordinary shares of £1 each": a per-item price is not the measure
            if re.match(r"\s*(?:each|apiece|per\s+(?:share|unit|item|user|seat|licence))\b",
                        sent[pick[1]:pick[1] + 20], re.IGNORECASE):
                continue
            if unit_txt:
                val = {**val, "text": f"{val['text']} {unit_txt}"}
            # the clause ends at the last separator before the NEXT aspect (", and adjusted
            # EBITDA" — "adjusted" qualifies what follows, not this figure)
            cut = hi
            if k + 1 < len(found):
                seps = [m.start() for m in re.finditer(r",|;|\band\b|\bwhile\b|\bwhereas\b",
                                                        sent[pick[1]:hi])]
                if seps:
                    cut = pick[1] + seps[-1]
            clause = sent[lo:cut]
            sc = scope_of(clause, aspect, year, fy_start=corpus.fy_start)
            if sc["period"] is None:           # a period stated once for the whole sentence
                whole = scope_of(sent, aspect, year, fy_start=corpus.fy_start)
                sc.update({k2: whole[k2] for k2 in ("period", "period_first", "period_last")})
            if sc["period"] is None:
                _document_period(corpus, doc_id, clause, sent, sc,
                                 corpus.measures.kind(aspect), aspect)
            out.append(_claim(
                source_kind="text", entity_id=eid, entity=corpus.names.get(eid, eid),
                entity_basis=basis, aspect=aspect, kind=corpus.measures.kind(aspect),
                vtype="number", unit=unit,
                value=val, value_text=val["text"], doc_id=doc_id, char_start=a, char_end=b,
                chunk_id=corpus.chunk_of(doc_id, a, b), quote=sent, scope=sc,
                doc_date=doc["date"], trust=None))
    return _bare_run_rates(corpus, out)


BARE_RUN_RATE = "run_rate"
_MULTIPLE = re.compile(r"\b\d+(?:\.\d+)?\s?x\b", re.IGNORECASE)


def _bare_run_rates(corpus: Corpus, out: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg49: "the $6.5M run-rate" names the run-rate the SAME document names in full ("IT
    run-rate", "IT operating budget"): re-keyed to that measure when the document names exactly
    one; dropped otherwise (whose run-rate is unknowable). A sentence stating a MULTIPLE of the
    run-rate ("1.2x run-rate = $7.7M") states something else."""
    from .. import bgpriority as _bgp
    _bgp.stand_aside_for_tool()          # an AI app's tool call in flight comes first
    named_keys = corpus.measures.run_rate_keys()

    def is_bare(c):
        # "run-rate", and a phrase the miner derived around it ("steady-state run-rate", "annual
        # run-rate") that the dictionary does not name
        k = str(c["aspect"])
        return k == BARE_RUN_RATE or (k not in named_keys and re.search(r"run[-_ ]rate$", k))
    bare = [c for c in out if is_bare(c)]
    if not bare:
        return out
    rest = [c for c in out if not is_bare(c)]
    named = {c["aspect"] for c in rest if c.get("vtype") == "number"
             and c["aspect"] in named_keys}
    if len(named) != 1:
        return rest
    key = next(iter(named))
    for c in bare:
        if _MULTIPLE.search(c.get("quote") or ""):
            continue
        c2 = {**c, "aspect": key, "kind": corpus.measures.kind(key)}
        c2["scope"] = scope_of(c.get("quote") or "", key, _doc_year(c.get("doc_date")),
                               fy_start=corpus.fy_start) if c.get("quote") else c.get("scope")
        c2["id"] = claim_id(c2["source_kind"], c2["entity_id"], key, c2.get("doc_id"),
                            c2.get("char_start"), c2.get("value_text"))
        rest.append(c2)
    return rest


_STARTERS = {"the", "a", "an", "this", "that", "these", "those", "our", "its", "their", "we",
             "it", "in", "for", "on", "at", "by", "with", "as", "of", "to", "from", "and", "or",
             "but", "if", "when", "while", "after", "before", "since", "during", "total", "net",
             "gross", "annual", "current", "q1", "q2", "q3", "q4", "fy", "h1", "h2", "ytd",
             "all", "each", "every", "some", "no", "not", "over", "under", "about", "approximately",
             "around", "nearly", "more", "less", "up", "down", "following", "founded",
             "established", "incorporated", "revenue", "sales"}


def _names_another_subject(corpus: Corpus, doc_id: str, a: int, sent: str) -> bool:
    """cg31: the sentence OPENS with a proper name the memory does not know ("Northwind (“NW”),
    founded by … in 2009", "NW Pacific was incorporated in 2017") — whose figure it is, the
    document's subject is not the answer."""
    m = re.match(r"[\s\-–—•*·>●▪◦]*([A-Z][\w&.-]*)", sent)
    if not m:
        return False
    w = m.group(1).rstrip(".")
    firsts = corpus.__dict__.get("_surface_firsts")
    if firsts is None:
        firsts = corpus._surface_firsts = {s.split()[0] for s, _k in corpus.measures.surfaces if s}
    if w.lower() in _STARTERS or w.lower() in corpus.measures.kinds or \
            w.lower() in AS._ALLOWED_BEFORE or w.lower() in firsts:
        return False
    if re.fullmatch(r"(?:FY|Q|H|CY)?\d[\d-]*|(?:FY|Q[1-4]|H[12])\w*", w, re.IGNORECASE):
        return False                              # a period ("FY2025", "Q2", "2026")
    if "-" in w or corpus.ordinary_word(w.split("-")[0]):
        return False                              # an ordinary word capitalised ("Revenues")
    s0, s1 = a + m.start(1), a + m.end(1)
    return not any(x[0] <= s0 and s1 <= x[1] for x in corpus.mentions_in(doc_id, s0 - 200, s1))


# a line longer than this is prose wrapped as one paragraph, not one row of a list
_LINE_MAX = 600


def line_names_other(corpus: Corpus, doc_id: str, a: int, subject: Optional[str]) -> bool:
    """cg49b: the LINE a sentence starting at `a` sits on names, before the sentence, an entity
    (not a person, a measure or a document) other than `subject` — one row of a multi-subject
    list, whose figures are the row's subject's."""
    text = corpus.docs[doc_id]["text"]
    lo = text.rfind("\n", 0, a) + 1
    if a - lo <= 0 or a - lo > _LINE_MAX:
        return False
    for m in corpus.mentions_in(doc_id, lo, a):
        if not (lo <= m[0] and m[1] <= a) or m[2] == subject:
            continue
        if corpus.types.get(m[2]) in NOT_SUBJECTS + LINE_NOT_SUBJECTS or \
                corpus.common_noun(m[2]):
            continue
        return True
    return False


LINE_NOT_SUBJECTS = ("person", "metric", "period", "location", "place", "city", "country",
                     "region", "sector", "industry", "role", "title", "event", "meeting")


def _document_period(corpus: Corpus, doc_id: str, clause: str, sent: str, sc: Dict,
                     kind: str, aspect: str = "") -> None:
    """cg31: a claim that states no period takes its DOCUMENT's — "in the quarter" / "QoQ" / "YTD"
    / "this year" at that grain, and a measure over a period (a flow) the period the document's
    title reports on ("… Board pack - Q4 FY25"). Two board packs' "ARR growth of $X in the
    quarter" and "$Y in the quarter" are then two quarters, not two answers for one."""
    grain = AS.relative_period(clause) or AS.relative_period(sent)
    per = corpus.relative(doc_id, grain) if grain else None
    from ..docdates.recency import is_period_measure
    if per is None and grain is None and is_period_measure(aspect, kind):
        own = corpus.doc_period(doc_id)
        per = {**own, "basis": "document"} if own else None
    if per is None:
        return
    sc.update({"period": per["label"], "period_first": per.get("first"),
               "period_last": per.get("last"), "period_basis": "document"})


STATUS_TYPES = ("project", "task", "decision", "workstream", "deal", "contract", "product",
                "release")


def _mine_status(corpus, doc_id, doc, a, b, sent) -> List[Dict[str, Any]]:
    """"Project Atlas is complete" / "…is still underway": a status phrase in a sentence that
    names a project-like entity -> (entity, status)."""
    st = N.normalize_status(sent)
    if st is None:
        return []
    text = doc["text"]
    ents = [m for m in corpus.mentions_in(doc_id, a, b) if a <= m[0] and m[1] <= b
            and corpus.types.get(m[2]) in STATUS_TYPES and not corpus.common_noun(m[2])
            # cg31: the name as written must be a name ("replace a widget" is the word)
            and not (text[m[0]:m[1]].islower()
                     and str(corpus.names.get(m[2]) or "") != text[m[0]:m[1]])]
    if not ents:
        return []
    # CG 2.8: the status must be said OF the entity — a status phrase after its name, within a
    # clause ("Project Atlas, the depot automation programme, is complete"); "delivered more …
    # major replatforming deliveries" does not make an entity called Replatforming complete
    low = sent.lower()
    eid = None
    for m in ents:
        e = m[1] - a
        for phrase in N._STATUS_LOOKUP:
            win = low[e:e + 60 + len(phrase)]
            if phrase not in win:              # cg29: exact prefilter before the regex
                continue
            for pm in N.status_pattern(phrase).finditer(win):
                if N._STATUS_LOOKUP[phrase] == st and pm.start() <= 60 and \
                        AS.status_said_of(win[:pm.start()]):
                    eid = m[2]
                    break
            if eid:
                break
        if eid:
            break
    if eid is None:
        return []
    return [_claim(source_kind="text", entity_id=eid, entity=corpus.names.get(eid, eid),
                   entity_basis="named", aspect="prop:status", kind="state", vtype="status",
                   value=st, value_text=st, doc_id=doc_id, char_start=a, char_end=b,
                   chunk_id=corpus.chunk_of(doc_id, a, b), quote=sent,
                   scope=scope_of(sent, "status", _doc_year(doc["date"]),
                                  fy_start=corpus.fy_start),
                   doc_date=doc["date"], trust=None)]


def _mine_date(corpus, doc_id, doc, a, b, sent, asp) -> List[Dict[str, Any]]:
    """"founded in 2014", "expected to close in Q3 2026": the period after a date aspect."""
    aspect, sa, sb = asp
    per = N.parse_period(sent[sb:sb + 40], _doc_year(doc["date"]), corpus.fy_start)
    if per is None or per["first"] is None:
        return []
    prior = [m for m in corpus.mentions_in(doc_id, a, a + sa) if a <= m[0] and m[1] <= a + sa
             and not corpus.common_noun(m[2])]
    eid, basis = (prior[-1][2], "named") if prior else (corpus.subject(doc_id),
                                                         "document_subject")
    if basis == "document_subject" and ("|" in sent or
                                        _names_another_subject(corpus, doc_id, a, sent) or
                                        line_names_other(corpus, doc_id, a, eid)):
        return []
    if not eid or corpus.common_noun(eid):
        return []
    return [_claim(source_kind="text", entity_id=eid, entity=corpus.names.get(eid, eid),
                   entity_basis=basis, aspect=aspect, kind="state", vtype="date",
                   value=per["label"], value_text=per["label"], doc_id=doc_id, char_start=a,
                   char_end=b, chunk_id=corpus.chunk_of(doc_id, a, b), quote=sent,
                   scope={}, doc_date=doc["date"], trust=None)]


_RANGE_SEP = re.compile(r"\s*(?:–|—|-|to)\s*")


def _numbers(sent: str) -> List[Tuple[int, int, Dict[str, Any]]]:
    """The QUANTITIES a sentence states: [(start, end, parsed)]. Not period numbers ("Q2 2026"),
    and not junk (conflicts/aspects.junk_number: identifiers, outline / section / list / page /
    version / reference numbers, date fragments). "6–12 developers" is ONE range value."""
    out: List[Tuple[int, int, Dict[str, Any]]] = []
    ms = [m for m in N.NUMBER_RE.finditer(sent)]
    skip = set()
    for i, m in enumerate(ms):
        if m.start() in skip:
            continue
        got = N.parse_number(sent[m.start():m.end() + 40])
        if not got or got["span"][0] != 0 or _is_period_number(sent, m):
            continue
        end = m.start() + len(m.group(0).rstrip())
        unitless = not (m.group("qual") or m.group("cur") or m.group("pcode") or m.group("mag")
                        or m.group("pct") or m.group("code"))
        if AS.junk_number(sent, m.start(), end, unitless=unitless):
            continue
        # a range: "6–12", "6 to 12" -> [6, 12]
        sep = _RANGE_SEP.match(sent, end)
        if sep and i + 1 < len(ms) and ms[i + 1].start() == sep.end() and got["unit"] is None:
            hi = N.parse_number(sent[ms[i + 1].start():ms[i + 1].end() + 40])
            if hi and hi["span"][0] == 0 and hi["value"] > got["value"]:
                skip.add(ms[i + 1].start())
                end2 = ms[i + 1].start() + len(ms[i + 1].group(0).rstrip())
                got = {**hi, "low": got["low"], "high": hi["high"], "qualifier": "range",
                       "text": sent[m.start():end2].strip()}
                end = end2
        out.append((m.start(), end, got))
    return out


_CLAUSE_GAP = re.compile(r"[,;:(=]|\b(?:and|or|versus|vs|equals?|less|plus|minus)\b")
_ROW_GAP = re.compile(r"^[\s,;|%()$£€x–—-]*$")


def figure_row(sent: str, nums: List[Tuple[int, int, Dict[str, Any]]]) -> bool:
    """cg49: three or more quantities in a row with nothing but spacing, signs or currency between
    them — a table row written out as text."""
    run = 1
    for (a0, b0, _v0), (a1, _b1, _v1) in zip(nums, nums[1:]):
        if _ROW_GAP.match(sent[b0:a1]):
            run += 1
            if run >= 3:
                return True
        else:
            run = 1
    return False


_OPEN_PAREN = re.compile(r"\(\s*(?:~|≈|c\.|ca\.|approx\.?|of which|incl\.?|including)?\s*"
                         r"[$£€]?\s*$", re.IGNORECASE)


def _breakdown_of_previous(sent: str, n: Tuple[int, int, Dict[str, Any]],
                           nums: List[Tuple[int, int, Dict[str, Any]]]) -> bool:
    """cg49b: a figure opening a parenthesis right after another figure — "~80 staff (~30
    production)", "$10M ($8M recurring)" — is a part of that figure, not the measure's own."""
    m = _OPEN_PAREN.search(sent[max(0, n[0] - 16):n[0]])
    if not m:
        return False
    paren = max(0, n[0] - 16) + m.start()
    return any(p[1] <= paren and paren - p[1] <= 30 and not re.search(r"[.;:]", sent[p[1]:paren])
               for p in nums if p is not n)


def _is_money(n: Tuple[int, int, Dict[str, Any]]) -> bool:
    v = n[2]
    return bool(v.get("currency")) and v.get("unit") != "%"


def _is_period_number(sent: str, m) -> bool:
    """A number that is part of a date/period expression ("Q2 2026", "30 June", "FY26")."""
    left = sent[max(0, m.start() - 12):m.start()].lower()
    right = sent[m.end():m.end() + 12].lower()
    if re.search(r"(q[1-4]|h[12]|fy)\s*$", left):
        return True
    if re.match(r"\s*(st|nd|rd|th)?\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", right):
        return True
    if re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*$", left):
        return True
    return False


# ── graph facts (accepted values + pending findings) ─────────────────────────────────────────

def _prop_vtype(prop: str, values: List[Any], single_valued: bool) -> Optional[str]:
    if prop in STATUS_PROPS or all(N.normalize_status(v) for v in values if v):
        return "status" if prop in STATUS_PROPS else None
    if prop in DATE_PROPS:
        return "date"
    if prop in NUMERIC_PROPS or all(N.parse_number(str(v)) for v in values if v):
        return "number" if any(N.parse_number(str(v)) for v in values) else None
    return "text" if single_valued else None


EMPLOYMENT_TYPES = {"contractor", "a contractor", "consultant", "employee", "an employee",
                    "intern", "freelancer", "freelance", "part-time", "part time", "full-time",
                    "full time", "temporary", "permanent", "temp", "staff", "advisor", "adviser",
                    "buyer", "seller", "shareholder", "investor", "director (non-executive)"}


def mine_facts(corpus: Corpus, S) -> List[Dict[str, Any]]:
    from ..autonomy import trust as _t
    sv = {e.key: set(getattr(e, "single_valued", []) or []) for e in S._topo().entities}
    by_key: Dict[Tuple[str, str], List[Dict]] = {}
    for (eid, prop), srcs in corpus.trust.props.items():
        if prop == "name" or eid not in corpus.names:
            continue
        for s in srcs:
            by_key.setdefault((eid, prop), []).append({**s, "status": "accepted"})
    # pending findings about entities the graph holds
    for pid, p in corpus.fold.proposals.items():
        res = corpus.fold.resolutions.get(pid) or {}
        if res.get("status") in ("accepted", "rejected"):
            continue
        ch = p.get("change") or {}
        if ch.get("kind") != "entity":
            continue
        eid = _t._entity_id(corpus.s, ch.get("entity_type"), ch.get("entity_key"),
                            ch.get("properties") or {})
        if not eid or eid not in corpus.names:
            continue
        for k, v in (ch.get("properties") or {}).items():
            if k == "name" or v in (None, ""):
                continue
            by_key.setdefault((eid, k), []).append(
                {"value": v, "trust": "proposed", "proposal_id": pid,
                 "evidence": p.get("evidence") or [], "status": "pending"})
    out = []
    for (eid, prop), srcs in by_key.items():
        if prop in ("role", "title", "position", "job_title"):
            # cg31: an employment TYPE ("contractor", "employee", "intern") is not a role — it
            # answers another question, so it is never compared with a title
            srcs = [s for s in srcs if " ".join(str(s.get("value") or "").casefold().split())
                    not in EMPLOYMENT_TYPES]
            if not srcs:
                continue
        etype = corpus.types.get(eid)
        vtype = _prop_vtype(prop, [s["value"] for s in srcs], prop in sv.get(etype, set()))
        if vtype is None:
            continue
        # a metric entity's value is the metric of the organization it measures (or of its
        # document's subject): "ARR = $38.4M" -> (Harbor Analytics, arr)
        subj, aspect = eid, f"prop:{prop}"
        if etype == "metric" and prop in ("value", "amount"):
            asp = corpus.measures.aspect_in(corpus.names.get(eid) or "")
            aspect = asp[0] if asp else "metric:" + str(corpus.names.get(eid) or "").casefold()
        for s in srcs:
            ev = next((e for e in s.get("evidence") or [] if isinstance(e, dict)
                       and e.get("doc_id") in corpus.docs), None)
            if ev is None:
                continue
            doc = corpus.docs[ev["doc_id"]]
            a, b = _sentence_around(doc["text"], ev.get("char_start"), ev.get("char_end"),
                                    str(s["value"]))
            quote = doc["text"][a:b].strip() if a is not None else str(s["value"])
            ent = subj
            if etype == "metric" and prop in ("value", "amount"):
                ent = corpus.subject(ev["doc_id"]) or eid
            if corpus.common_noun(ent):
                continue                 # cg31: "Launch", "Widget" …
            val = N.parse_number(str(s["value"])) if vtype == "number" else None
            if vtype == "number" and val is None:
                continue
            if val and not val.get("unit") and not val.get("currency") and re.search(
                    rf"(?<![\d.]){re.escape(str(s['value']).strip())}\s?%", quote):
                # cg31: the extractor kept "12" of "ARR growth: 12%" — the quote says percent
                val = N.parse_number(f"{str(s['value']).strip()}%") or val
            if val and val.get("unit") in ("%", "pp") and aspect in AS.MONEY_MEASURES:
                continue
            # CG 2.8: an extracted value whose source sentence does not name its entity is not
            # a claim ABOUT that entity ("ARR = 0" in a filter rule, filed on whatever the
            # extractor had in view). A person's or an agent's value stands on its own.
            if ent == eid and s.get("trust") not in ("confirmed", "agent") and \
                    not _names(corpus, ev["doc_id"], *_span(a, b, ev), eid):
                continue
            if quote.count(" | ") >= 2:
                fscope = {}
            else:
                fscope = scope_of(quote, aspect, _doc_year(doc["date"]), fy_start=corpus.fy_start)
                if vtype == "number" and fscope.get("period") is None and \
                        not aspect.startswith("prop:"):
                    # cg31: as for text claims — "ARR growth of $X in the quarter" is its
                    # document's quarter
                    _document_period(corpus, ev["doc_id"], quote, quote, fscope,
                                     corpus.measures.kind(aspect), aspect)
            out.append(_claim(
                source_kind="fact", entity_id=ent, entity=corpus.names.get(ent, ent),
                entity_basis="graph", aspect=aspect,
                kind=corpus.measures.kind(aspect) if not aspect.startswith("prop:") else "state",
                vtype=vtype, unit=AS.value_unit(val) if val else None,
                value=val if val else str(s["value"]), value_text=str(s["value"]),
                prop=prop, fact_entity_id=eid, doc_id=ev["doc_id"], char_start=a, char_end=b,
                chunk_id=ev.get("chunk_id"), quote=quote,
                # a TABLE ROW's other cells are separate fields: its period / geography words
                # (a "Qualified FQ" column, a customer called "… International") are not the
                # value's scope
                scope=fscope,
                doc_date=doc["date"],
                trust=s.get("trust"), proposal_id=s.get("proposal_id"),
                fact_status=s.get("status"),
                row_orgs=row_orgs(corpus, ev["doc_id"], ev.get("char_start"), ev.get("char_end"),
                                  {eid, ent})))
    return out


def row_orgs(corpus: Corpus, doc_id: str, a, b, own) -> Optional[frozenset]:
    """When the evidence sits in a TABLE ROW (a line of " | "-separated cells): the organizations
    the row names besides `own` — a row's account / customer. Two rows about one name that name
    disjoint organizations describe two different things that share a name (two deals called
    "Deal Alpha", one for each customer), not one thing two sources disagree about. None when
    the evidence is not a table row."""
    text = (corpus.docs.get(doc_id) or {}).get("text") or ""
    if not isinstance(a, int) or not text:
        return None
    b = b if isinstance(b, int) else a
    ls = text.rfind("\n", 0, a) + 1
    le = text.find("\n", b)
    le = len(text) if le < 0 else le
    if text[ls:le].count(" | ") < 2:
        return None
    ms = corpus.mentions(doc_id)
    i = bisect.bisect_left(ms, (ls,))
    out = set()
    while i < len(ms) and ms[i][0] < le:
        m = ms[i]
        if m[1] <= le and m[2] not in own and corpus.types.get(m[2]) in ENTITY_TYPES_FOR_SUBJECT:
            out.add(m[2])
        i += 1
    return frozenset(out)


def _span(a, b, ev) -> Tuple[Optional[int], Optional[int]]:
    """The sentence around the evidence, widened to the evidence span itself."""
    xs = [x for x in (a, ev.get("char_start")) if isinstance(x, int)]
    ys = [y for y in (b, ev.get("char_end")) if isinstance(y, int)]
    return (min(xs) if xs else None), (max(ys) if ys else None)


def _names(corpus: Corpus, doc_id: str, a, b, eid: str) -> bool:
    """Does the document's text in [a, b) name the entity (a linked name, alias or coreference)?"""
    if not isinstance(a, int) or not isinstance(b, int):
        return False
    return any(m[2] == eid and a <= m[0] and m[1] <= b for m in corpus.mentions_in(doc_id, a, b))


@functools.lru_cache(maxsize=16)
def _sentence_index(text: str) -> Tuple[List[int], List[Tuple[int, int]]]:
    """The sentences of one document, once (a str's hash is cached, so the lookup is cheap):
    re-splitting the whole text for every claim was quadratic in a table-sized document."""
    spans = [(sa, sb) for sa, sb, _s in sentences(text)]
    return [sa for sa, _sb in spans], spans


def _sentence_around(text: str, a, b, value: str) -> Tuple[Optional[int], Optional[int]]:
    """The sentence holding the evidence span that states `value` (the property sentence the
    spotter cites), else the span's own sentence."""
    if not isinstance(a, int) or not isinstance(b, int) or not text:
        return None, None
    starts, spans = _sentence_index(text)
    # the same answer as the linear scan it replaces: only a sentence holding `a` or `b` can
    # qualify, and the earliest qualifying one wins
    cands = []
    for pos in (a, b - 1, b):
        i = bisect.bisect_right(starts, pos) - 1
        for j in (i - 1, i, i + 1):
            if 0 <= j < len(spans):
                sa, sb = spans[j]
                if sa <= a < sb or (sa < b <= sb):
                    cands.append(j)
    if cands:
        return spans[min(cands)]
    return a, b


# ── tables ──────────────────────────────────────────────────────────────────────────────────

def mine_tables(corpus: Corpus) -> List[Dict[str, Any]]:
    try:
        from ..tabular import service as T
        from ..tabular import project as TP
        tables = T.list_tables(corpus.s)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for t in tables:
        cols = t.get("columns") or []
        texts = [c for c in cols if (c.get("type") or "").upper() == "TEXT"]
        nums = [c for c in cols if (c.get("type") or "").upper() in ("INTEGER", "REAL")]
        if not texts or not nums:
            continue
        doc = corpus.docs.get(t["doc_id"]) or {}
        title = " ".join(str(x) for x in (t.get("title"), t.get("sheet"), doc.get("source"))
                         if x)
        try:
            with corpus.s._lock:
                rows = corpus.s._conn.execute(
                    f'SELECT * FROM "{t["sql_name"]}" ORDER BY "_row" LIMIT 2000').fetchall()
                names = [d[0] for d in corpus.s._conn.execute(
                    f'SELECT * FROM "{t["sql_name"]}" LIMIT 0').description]
        except Exception:  # noqa: BLE001
            continue
        rows = [dict(zip(names, r)) for r in rows]
        statement = _statement_claims(corpus, t, doc, cols, texts, rows)
        if statement is not None:
            out += statement
            continue
        # CG 2.8: the row's entity comes from the table's KEY column only — a first column that
        # repeats (Segment, Stage) groups items; their cells are not figures of the group
        label, _why = AS.row_key_column(texts, rows)
        if label is None:
            continue
        seen_lab: Dict[str, int] = {}
        for row in rows:
            lab = row.get(label["name"])
            if isinstance(lab, str) and lab.strip():
                k = lab.strip().casefold()
                seen_lab[k] = seen_lab.get(k, 0) + 1
        # each numeric column: is its heading a MEASURE (and of what unit)? A topic heading
        # ("Resilience", "Hiring") or a name is not; a period heading ("FY2026") takes the title's
        # measure
        colm = {}
        for c in nums:
            header = str(c.get("header") or c.get("label") or c["name"]).replace("_", " ")
            unit, _w = AS.header_measure(header, c.get("type"))
            asp = corpus.measures.aspect_in(header) if unit else None
            if asp is None and _is_period_header(header):
                asp, unit = corpus.measures.aspect_in(title), "number"
            found = _row_measure(header)
            if asp is not None and found:    # one key per measure: "Adj. EBITDA" is adjusted EBITDA
                asp = (found[0],) + tuple(asp[1:])
            if asp is not None:
                colm[c["name"]] = (header, asp, unit)
        if not colm:
            continue
        for row in rows:
            lab = row.get(label["name"])
            if not isinstance(lab, str) or not lab.strip():
                continue
            if seen_lab.get(lab.strip().casefold(), 0) > 1:
                continue                     # two rows with one label: which is the entity's?
            ms = corpus.links(lab)
            if not ms or not AS.label_names(lab, ms[0].start, ms[0].end):
                continue
            eid = ms[0].entity_ids[0]
            if corpus.common_noun(eid):
                continue                     # cg31: a "Total" / "Other" row is not an entity
            for c in nums:
                v = row.get(c["name"])
                if v is None or c["name"] not in colm:
                    continue
                header, asp, hunit = colm[c["name"]]
                unit = c.get("unit")
                raw = f"{unit if unit in ('$', '£', '€') else ''}{v}{'%' if unit == '%' else ''}"
                with corpus.s._lock:
                    prov = TP.provenance(corpus.s._conn, t["sql_name"], [row["_row"]],
                                         [c["name"]], limit=1)
                p0 = prov[0] if prov else {}
                val = N.parse_number(str(p0.get("raw") or raw))
                if val is None:
                    continue
                # the header may carry the unit the cells omit: "ARR ($m)", "Revenue (GBP k)"
                hcur, hmult = header_unit(header)
                from_table = 1.0
                measure = _row_measure(header)
                if hmult == 1.0 and unit != "%" and hunit != "percent" and measure and measure[2].currency \
                        and not _OWN_SCALE.search(str(p0.get("raw") or raw)):
                    from_table = float(_table_scale(t))
                if from_table != 1.0:
                    val = {**val, "value": val["value"] * from_table, "low": val["low"] * from_table,
                           "high": val["high"] * from_table, "tol": val["tol"] * from_table}
                elif hmult != 1.0 and val["value"] < hmult:
                    val = {**val, "value": val["value"] * hmult, "low": val["low"] * hmult,
                           "high": val["high"] * hmult, "tol": val["tol"] * hmult}
                if hcur and not val.get("currency"):
                    val = {**val, "currency": hcur, "unit": "currency"}
                if unit == "%" and not val.get("unit"):
                    val = {**val, "unit": "%"}
                quote = f"{lab} — {header}: {p0.get('raw') or raw}"
                unit = ("percent" if val.get("unit") == "%" else
                        "currency" if val.get("currency") else hunit)
                out.append(_claim(
                    source_kind="table", entity_id=eid, entity=corpus.names.get(eid, eid),
                    entity_basis="table_row", aspect=asp[0], kind=corpus.measures.kind(asp[0]),
                    vtype="number", unit=unit, value=val, value_text=str(p0.get("raw") or raw),
                    doc_id=t["doc_id"], char_start=p0.get("char_start"),
                    char_end=p0.get("char_end"), chunk_id=None, quote=quote,
                    cell={"table": t["sql_name"], "row": row["_row"], "column": c["name"],
                          "sheet": p0.get("sheet"), "src_row": p0.get("src_row"),
                          "src_col": p0.get("src_col")},
                    scope=scope_of(header, asp[0], _doc_year(doc.get("date")), extra=title,
                                   fy_start=corpus.fy_start),
                    doc_date=doc.get("date"), trust=None))
    return out


# what a period column may say beside its period: "FY25 Budget", "2024 Actual"
_PERIOD_WORD = re.compile(r"\b(?:actuals?|act|budget(?:ed)?|bud|forecast|fcst|plan|estimated?|est|projected|proj|"
                          r"audited|unaudited|restated|pro\s?forma|[abefp])\b\.?", re.IGNORECASE)
# a word before the measure that says whose basis it is, not which part of the business
_NOT_A_SEGMENT = frozenset({"diligence", "management", "reported", "adjusted", "pro", "forma",
                            "total", "net", "gross", "active", "ending", "closing", "consolidated"})
_OWN_SCALE = re.compile(r"\d\s*(?:k|m|mm|bn?|thousand|million|billion)\b", re.IGNORECASE)
# one measure, two dictionary words
_SAME_MEASURE = {"fte": "headcount"}


def _period_column(header: str) -> bool:
    """A column that holds one period: "FY2024", "FY24A", "LTM Mar-25", "FY25 Budget"."""
    per = N.parse_period(header or "")
    if not per:
        return False
    rest = re.sub(re.escape(per["text"]), "", header, flags=re.I)
    return not _PERIOD_WORD.sub("", rest).strip(" ()-_:")


# words left over from a label that name a different kind of figure from the one matched
_ANOTHER_MEASURE = re.compile(r"\b(?:earnings?|income|profit|margin|flow|ratio|growth|percentage|percent|covenant|facility)\b", re.IGNORECASE)


def _row_measure(label: str) -> Optional[Tuple[str, Optional[str], Any]]:
    """(aspect, segment, match) for a statement row's label, or None when it names no measure.
    "Northeast net sales" is revenue of the Northeast; "Diligence-adjusted EBITDA" is all of it."""
    from ..observations.measures import normalise_measure
    m = normalise_measure(label)
    if not m.resolved:
        return None
    head, _, qual = m.measure.partition(":")
    if _ANOTHER_MEASURE.search(qual.replace("_", " ")):
        return None                          # "Operating cash earnings" is not cash
    segment = None
    word = re.escape(qual).replace("_", r"\s+") if qual else ""
    if qual and qual not in _NOT_A_SEGMENT and (
            re.match(rf"\s*{word}\w*\b", label, re.IGNORECASE)
            or re.search(rf"\b{word}\w*\s*$", label, re.IGNORECASE)):
        segment = qual                       # the dictionary keeps a singular: "Clinics" -> clinic
    return _SAME_MEASURE.get(head, head), segment, m


def _table_scale(t: Dict[str, Any]) -> int:
    from ..tabular.expand import stated_scale
    return stated_scale(t.get("caption"), *[c.get("label") for c in t.get("columns") or []])


def _statement_claims(corpus: Corpus, t: Dict[str, Any], doc: Dict[str, Any], cols, texts,
                      rows) -> Optional[List[Dict[str, Any]]]:
    """A statement: measures down the side, periods across the top, and the document's subject as
    the company. None when this table is not one. The label says WHAT is measured and the column
    WHEN, so scope comes from the column alone: "Net revenue" and "Total revenues" are one measure,
    and a difference between them is a real difference."""
    from ..tabular import project as TP
    from ..tabular.model import _FOOTNOTE_RE
    if not texts:
        return None
    label = texts[0]
    periods = [c for c in cols if c["name"] != label["name"]
               and _period_column(str(c.get("label") or c["name"]))]
    labels = [str(r.get(label["name"]) or "").strip() for r in rows]
    known = {lab: _row_measure(lab) for lab in labels if lab}
    if not periods or sum(1 for v in known.values() if v) * 2 < max(1, len(known)):
        return None
    eid = corpus.subject(t["doc_id"])
    if not eid or corpus.common_noun(eid):
        return []
    scale = _table_scale(t)
    cur, _m = header_unit(str(t.get("caption") or ""))
    year = _doc_year(doc.get("date"))
    out: List[Dict[str, Any]] = []
    for row, lab in zip(rows, labels):
        found = known.get(lab)
        if not found or labels.count(lab) > 1:
            continue                         # two rows with one label: which is the measure?
        asp, segment, match = found
        for c in periods:
            with corpus.s._lock:
                prov = TP.provenance(corpus.s._conn, t["sql_name"], [row["_row"]], [c["name"]], limit=1)
            p0 = prov[0] if prov else {}
            raw = str(p0.get("raw") or row.get(c["name"]) or "").strip()
            note = _FOOTNOTE_RE.match(raw)
            val = N.parse_number(note.group("cell") if note else raw)
            if val is None:
                continue
            header = str(c.get("label") or c["name"])
            if match.currency and val.get("unit") != "%" and scale > 1 and not _OWN_SCALE.search(raw):
                val = {**val, "value": val["value"] * scale, "low": val["low"] * scale,
                       "high": val["high"] * scale, "tol": val["tol"] * scale}
            if match.currency and cur and not val.get("currency"):
                val = {**val, "currency": cur, "unit": "currency"}
            if val.get("unit") == "%" and match.currency:
                continue                     # a percentage on a money row is not the amount
            unit = "percent" if val.get("unit") == "%" else "currency" if match.currency else match.unit
            # a bare "245" may be millions and a bare "70,052" thousands: unstated, it is not compared
            stated = (unit != "currency" or scale > 1 or bool(_OWN_SCALE.search(raw))
                     or abs(val["value"]) >= 1e6)
            sc = scope_of(header, asp, _doc_year(doc.get("date")), fy_start=corpus.fy_start)
            if segment:
                sc["segment"] = segment
            out.append(_claim(
                source_kind="table", entity_id=eid, entity=corpus.names.get(eid, eid),
                entity_basis="document_subject", aspect=asp,
                # a margin or a rate is measured over its column's period, like a flow
                kind="flow" if unit == "percent" else corpus.measures.kind(asp),
                vtype="number", unit=unit, value=val, value_text=raw, doc_id=t["doc_id"],
                scale_known=stated,
                char_start=p0.get("char_start"), char_end=p0.get("char_end"), chunk_id=None,
                quote=f"{lab} \u2014 {header}: {raw}",
                cell={"table": t["sql_name"], "row": row["_row"], "column": c["name"],
                      "sheet": p0.get("sheet"), "src_row": p0.get("src_row"), "src_col": p0.get("src_col")},
                scope=sc, doc_date=doc.get("date"), trust=None))
    return out


def _mark_section_scoped(claims: List[Dict[str, Any]]) -> None:
    """A document giving one measure and period two values holds parts of the company, such as a
    schedule per country, and nothing says which row is the whole: none of them speaks for it."""
    seen: Dict[Tuple, List[Dict[str, Any]]] = {}
    for c in claims:
        if c.get("entity_basis") == "document_subject" and c.get("source_kind") == "table":
            sc = c.get("scope") or {}
            seen.setdefault((c.get("doc_id"), c.get("aspect"), sc.get("period"), sc.get("segment")),
                            []).append(c)
    for group in seen.values():
        if len({(c.get("value") or {}).get("value") for c in group}) > 1:
            for c in group:
                c["section_scoped"] = True


def _is_period_header(header: str) -> bool:
    """A column heading that is only a period ("FY2026", "Q2 2026", "2025")."""
    per = N.parse_period(header or "")
    return bool(per) and not re.sub(re.escape(per["text"]), "", header, flags=re.I).strip(
        " ()-_:")


_HDR_UNIT = re.compile(
    r"(?:\(|\b)\s*(?P<cur>US\$|\$|£|€|USD|GBP|EUR)?\s*(?P<mag>m|mn|mm|millions?|k|000s|"
    r"thousands?|bn|billions?)\s*\)?\s*$", re.IGNORECASE)
_HDR_CUR = re.compile(r"(?P<cur>US\$|\$|£|€|\bUSD\b|\bGBP\b|\bEUR\b)")


def header_unit(header: str) -> Tuple[Optional[str], float]:
    """(currency, multiplier) a column header declares: "ARR ($m)" -> ("USD", 1e6)."""
    cur, mult = None, 1.0
    m = _HDR_UNIT.search(header or "")
    if m and (m.group("cur") or "(" in header):
        mag = (m.group("mag") or "").lower().rstrip("s")
        mult = {"m": 1e6, "mn": 1e6, "mm": 1e6, "million": 1e6, "k": 1e3, "000": 1e3,
                "thousand": 1e3, "bn": 1e9, "billion": 1e9}.get(mag, 1.0)
    c = _HDR_CUR.search(header or "")
    if c:
        cur = N._CUR_SYM.get(c.group("cur")) or N._CUR_CODE.get(c.group("cur").lower())
    return cur, mult


_SAME_COMPANY = re.compile(r"\b(?:parent(?:\s+company)?\s+of|holding\s+company\s+(?:of|for)|"
                           r"formerly\s+(?:known\s+as\s+)?|also\s+known\s+as|doing\s+business\s+as|"
                           r"d/b/a|trading\s+as)\b", re.IGNORECASE)


def _stated_same_company(corpus: Corpus) -> Dict[str, str]:
    """{entity: the name its figures are filed under}, for two organizations a document says are
    one business ("BCC Holdings is the parent company of Brightwater Cold Chain, Inc."). Only when
    a sentence says so and names exactly those two, and only for comparing figures: the graph
    keeps both. The name that more documents are about wins."""
    parent: Dict[str, str] = {}

    def find(e: str) -> str:
        while parent.get(e, e) != e:
            e = parent[e]
        return e

    for doc_id, doc in corpus.docs.items():
        text = doc.get("text") or ""
        if not _SAME_COMPANY.search(text):
            continue
        for _a, _b, sent in sentences(text):
            if not _SAME_COMPANY.search(sent):
                continue
            orgs = list(dict.fromkeys(m.entity_ids[0] for m in corpus.links(sent)
                                      if corpus.types.get(m.entity_ids[0]) in ENTITY_TYPES_FOR_SUBJECT))
            if len(orgs) == 2:
                parent[find(orgs[0])] = find(orgs[1])
    if not parent:
        return {}
    about: Dict[str, int] = {}
    for doc_id in corpus.docs:
        s = corpus.subject(doc_id)
        if s:
            about[s] = about.get(s, 0) + 1
    groups: Dict[str, List[str]] = {}
    for e in set(parent) | set(parent.values()):
        groups.setdefault(find(e), []).append(e)
    out: Dict[str, str] = {}
    for members in groups.values():
        keep = max(sorted(members), key=lambda e: about.get(e, 0))
        out.update({e: keep for e in members if e != keep})
    return out


def _glossary(corpus: Corpus):
    """What the documents state about names, so a figure under an acronym meets the same figure
    under a legal name or a contract's defined term (canongraph/glossary.py)."""
    from .. import glossary
    return glossary.get(corpus.s)


def _one_year_label(sc: Optional[Dict[str, Any]]) -> None:
    """"FY2024" and "2024" cover the same twelve months in a calendar-year memory: one label, or
    two documents about one year read as two periods."""
    if not sc or sc.get("period_first") is None or sc.get("period_last") is None:
        return
    a, b = sc["period_first"], sc["period_last"]
    if a % 12 == 0 and b == a + 11:
        sc["period"] = str(a // 12)


MAX_ROW_LABEL_WORDS = 4


def _fact_stands(c: Dict[str, Any]) -> bool:
    """A stored figure is only as good as its evidence: its number must be in its own quote, and a
    flattened table row cannot say which column the number came from."""
    quote = str(c.get("quote") or "")
    if c.get("vtype") != "number" or not quote:
        return True
    nums = _numbers(quote)
    if figure_row(quote, nums):
        return False
    if len(nums) >= 2 and len(re.sub(r"[\d,.$%()\-]+", " ", quote).split()) <= MAX_ROW_LABEL_WORDS:
        return False                     # "Brightwater 48,034 6,136": a row, not a sentence
    digits = re.sub(r"[^\d.]", "", str(c.get("value_text") or "")).strip(".")
    return not digits or digits in re.sub(r",", "", quote)


# ── cg168: per-document claims, remembered by what they were read from ───────────────────────────
# `mine_text` (the prose claims of one document) was 16 of 35 s of a rebuild on an invented
# 1,500-document project and is a pure function of: the document (text, file name, date, chunks)
# and the corpus-wide inputs the miners read - the measure vocabulary, the entities (names,
# types, link forms), which words read as ordinary words, the fiscal-year start and the
# confirmed subject. Those are hashed into ONE fingerprint per build; a document whose own key and
# the fingerprint are unchanged is not read again. In memory only, per store (a redaction and
# `forget` drop it; entries of documents no longer live are dropped at every build); stored as
# a compressed pickle (claims hold tuples; a reused list equals a fresh one field by field). `CG_CLAIMS_CACHE=off` disables it.

def claims_cache_enabled() -> bool:
    import os
    return (os.getenv("CG_CLAIMS_CACHE") or "on").strip().lower() not in ("0", "off", "false", "no")


def forget_claims_cache(store) -> None:
    try:
        store.__dict__.pop("_claims_cache", None)
    except Exception:  # noqa: BLE001
        pass


def _fingerprint(corpus: "Corpus") -> str:
    """What every document's claims share: the measure vocabulary (its public tables; the
    private ones are built from them), the fiscal-year start and the confirmed subject. What
    depends on ONE document - its text, its mentions and their entities, the word statistics of
    its own words - is in `_doc_key`, so a new document or entity re-reads only the documents it
    touches."""
    import hashlib
    h = hashlib.sha256()

    def put(x: Any) -> None:
        h.update(repr(x).encode("utf-8", "replace"))
        h.update(b"\x00")
    m = corpus.measures
    put(sorted((k, repr(v)) for k, v in vars(m).items() if not k.startswith("_") and not callable(v)))
    put(getattr(corpus, "fy_start", None))
    put(corpus.confirmed_subject())
    return h.hexdigest()


def _doc_key(corpus: "Corpus", doc_id: str) -> str:
    import hashlib
    d = corpus.docs[doc_id]
    text = d.get("text") or ""
    stats = corpus.__dict__.get("_word_stats")
    if stats is None:
        stats = corpus._word_stats = corpus._count_words()
    flags = []
    for w in sorted({x.lower() for x in _WORD.findall(text)}):
        lc, tc = stats.get(w, (0, 0))
        flags.append((w, lc >= 1 and lc >= tc, lc >= 3 and lc * 4 >= tc))
    # cg168b: whether an entity's NAME reads as an ordinary word is counted over every document,
    # and a mention by another form ("Wgtco" for "Widget") does not put that name in this text
    ms = [(a, b, e, how, corpus.names.get(e), corpus.types.get(e), corpus.common_noun(e))
          for a, b, e, how in corpus.mentions(doc_id)]
    sub = corpus.subject(doc_id)
    h = hashlib.sha256()
    h.update(text.encode("utf-8", "replace"))
    h.update(repr((d.get("source"), d.get("date"), d.get("date_display"),
                   [(c.get("chunk_id"), c.get("char_start"), c.get("char_end"))
                    for c in d.get("chunks") or []],
                   flags, ms, sub, corpus.names.get(sub), corpus.types.get(sub),
                   corpus.common_noun(sub))
                  ).encode("utf-8", "replace"))
    return h.hexdigest()


def _mine_texts(corpus: "Corpus") -> List[Dict[str, Any]]:
    """`mine_text` over every document, in document order, reusing what an earlier build of this
    store read from the same inputs (module note above)."""
    import pickle
    import zlib
    ids = sorted(corpus.docs)
    if not claims_cache_enabled():
        out: List[Dict[str, Any]] = []
        for d in ids:
            out += mine_text(corpus, d)
        return out
    store = corpus.s
    try:
        fp = _fingerprint(corpus)
    except Exception:  # noqa: BLE001 - a corpus that cannot be fingerprinted is read as before
        fp = None
    cache = store.__dict__.get("_claims_cache") if fp else None
    if cache is not None and cache.get("fp") != fp:
        cache = None
    docs = dict(cache["docs"]) if cache else {}
    new: Dict[str, Any] = {}
    out = []
    for d in ids:
        key = _doc_key(corpus, d) if fp else None
        hit = docs.get(d)
        if hit is not None and hit[0] == key:
            out += pickle.loads(zlib.decompress(hit[1]))
            new[d] = hit
            continue
        got = mine_text(corpus, d)
        out += got
        if fp:
            try:                      # pickle keeps tuples and every type exactly as mined
                new[d] = (key, zlib.compress(pickle.dumps(got, protocol=5), 1))
            except (pickle.PicklingError, TypeError, ValueError):
                pass
    if fp:
        try:
            store.__dict__["_claims_cache"] = {"fp": fp, "docs": new}   # live documents only
        except Exception:  # noqa: BLE001
            pass
    return out



def tables_enabled(store=None) -> bool:
    """cg168c: table matching - every numeric cell of every workbook table read as a claim and
    compared with the same figure elsewhere - is a source of the conflicts base. It is a setting
    of the project (`tables_setting`), `CG_CONFLICTS_TABLES` only overriding it for tests and
    gates. Off leaves the prose, record, Reading and property sources; the base builds faster and
    holds far fewer findings."""
    from . import tables_setting
    return tables_setting.effective(store)


def all_claims(S, corpus: Optional[Corpus] = None) -> List[Dict[str, Any]]:
    corpus = corpus or Corpus(S)
    out: List[Dict[str, Any]] = []
    out += _mine_texts(corpus)
    out += [c for c in mine_facts(corpus, S) if _fact_stands(c)]
    on = getattr(corpus, "_tables", None)      # the build fixes it once (and records it)
    if on is None:
        on = tables_enabled(getattr(S, "_store", lambda: None)())
    if on:
        out += mine_tables(corpus)
    fy = getattr(corpus, "fy_start", 1) or 1
    same = _stated_same_company(corpus)
    names = _glossary(corpus)
    for c in out:
        c.setdefault("fy_start", fy)     # FY labels in quotes/values (docdates/fiscal.py)
        _one_year_label(c.get("scope"))
        if c.get("entity_id") in same:
            c["entity_id"] = same[c["entity_id"]]
            c["entity"] = corpus.names.get(c["entity_id"], c.get("entity"))
        eid = c.get("entity_id")
        if corpus.types.get(eid) in ENTITY_TYPES_FOR_SUBJECT:
            keep = names.figure_entity(corpus.names.get(eid) or "", c.get("doc_id"))
            if keep and keep != eid and keep in corpus.names:
                c["entity_id"] = keep
                c["entity"] = corpus.names[keep]
    _mark_section_scoped(out)
    return out
