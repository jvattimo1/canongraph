"""cg242 item 2 - published market research is not the company.

An industry report, a market study, a sector outlook or a broker note about the sector is about the
MARKET. Its figures (a market's size, a cost structure as a share of revenue) are never the company's
statement, tiles, sites, people or vendors. It is classed on STRONG evidence only, one of:

  title         the file name, the title or the opening says industry / market / sector report, outlook,
                study, survey, forecast, analysis or research (German and French words too), AND the
                subject is named neither in the file name, the title nor the opening, AND the whole text
                names the subject at most twice (a report that discusses the company is about the company
                too), AND the document is not one a deal team reads as its own (no key-document role, no
                contract / letter / proposal).
  common_size   a statement-shaped table of the document is COMMON-SIZE (its revenue line is 100 in every
                period, or its words say its numbers are shares of revenue), the document has no money
                statement, the subject is named neither in its title nor its opening nor more than
                twice in its text, and (cg245) the file name or the text says industry / sector / market /
                peers / benchmark: a meaningless-named workbook of the company's own margins stays.

Never classed (the ordinary documents it must not hide): the company's own memorandum, presentation or
report with a market chapter; a commercial due diligence report ABOUT the company (it has a role and
names it); the company's own common-size margin table beside its money table (the table is left out of
the statement, the document stays); a five-year summary where revenue happens to be 100 in one year;
anything the person decided about ("use it anyway").

A document so classed is set aside like another company's (`subject.Context.about`, `market` true): never
a key document, its tables never feed the page, and the person has the same way back.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from . import subject as SJ

MARKET = "the market"             # the "company" a market report is set aside under
MAX_SUBJECT_MENTIONS = 2          # the whole text names the subject at most this often
OPENING_CHARS = 1500
TITLE_CHARS = 400

_KIND = (r"report|outlook|study|survey|forecast|analysis|research|review|assessment")
_LEAD = r"(?:(?:size|sizing|growth|trends?|share|data|dynamics)\s+)?"
# industry / market / sector <report ...>: no word in between, so "market risk report" and "marketing plan" never match
_EN = re.compile(rf"(?i)(?<![^\W_])(?:industry|market|sector)\s+{_LEAD}(?:{_KIND})s?(?![^\W_])")
_EN2 = re.compile(rf"(?i)(?<![^\W_])(?:(?:global|european|regional|national|worldwide|annual|\d{{4}})\s+)?(?:industry|market|sector)\s+"
                  rf"(?:outlook|overview and forecast|size and forecast)(?![^\W_])")
_DE = re.compile(r"(?i)(?<![^\W_])(?:branchen|markt|sektor)(?:report|bericht|studie|analyse|ausblick|prognose|umfeld-?analyse)\w*"
                 r"|(?<![^\W_])(?:branchenbericht|marktbericht|marktstudie|marktanalyse)(?![^\W_])")
_FR = re.compile(r"(?i)(?<![^\W_])(?:etude|étude|rapport|analyse|perspectives)\s+(?:sectorielle|de march[eé]|du march[eé]|de la branche|"
                 r"de l.industrie|sur le march[eé])(?![^\W_])|(?<![^\W_])(?:march[eé]|secteur|industrie)\s+(?:rapport|[eé]tude)(?![^\W_])")


# cg245: the words a deal document uses for the company it is about, never a published report's: a defined term
# ("the Company", "the Target", "die Gesellschaft", "la Société", capitalised as a defined term) or the deal's code
# name ("Project Rowan"). A board paper titled "Market outlook" or a due diligence market chapter saved as its own
# file names the company only so; neither is about the market alone.
_SELF = re.compile(r"(?<![^\W_])(?:[Tt]he (?:Company|Target|Target Company)(?! profiles?\b)(?!'s peers)|"
                   r"[Dd]ie (?:Gesellschaft|Zielgesellschaft)|[Ll]a (?:Société|Societe|Cible)|"
                   r"Project [A-Z][a-z]+|Projekt [A-Z][a-z]+|Projet [A-Z][a-z]+)(?![^\W_])")


# cg245: the words that make a table of shares of revenue the MARKET's: without one of them in the file name, a sheet
# name or the text, a common-size table is the company's own margin analysis (most workbooks never name the company)
_MARKET_WORD = re.compile(r"(?i)(?<![^\W_])(?:industry|industries|sector|sectors|market|markets|peer|peers|benchmark\w*|"
                          r"league table|branche\w*|markt\w*|sektor\w*|secteur\w*|march[eé]s?|industrie\w*)(?![^\W_])")


def _market_words(store, doc_id: str, name: str) -> bool:
    try:
        rows = store.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
    except Exception:  # noqa: BLE001
        rows = []
    return bool(_MARKET_WORD.search(str(name or "") + " \n " + str((rows[0]["text"] if rows else "") or "")))


def self_reference(text: str) -> bool:
    """The text speaks of the company as a deal document does (a defined term or the deal's code name)."""
    return bool(_SELF.search(str(text or "")))


def says_market_report(text: str) -> bool:
    """The text names a published report about an industry, market or sector."""
    return bool(_EN.search(text) or _EN2.search(text) or _DE.search(text) or _FR.search(text))


def _mentions(store, doc_id: str, rx_forms: List[str]) -> int:
    """How many times the whole text of the document names any form of the subject (folded)."""
    try:
        rows = store.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
    except Exception:  # noqa: BLE001
        return 0
    text = SJ.fold(rows[0]["text"] if rows else "")
    rx = SJ.matcher(rx_forms)
    return SJ.count(text, rx) if rx is not None else 0


def find(store, reg: List[Dict[str, Any]], subj: Optional[Dict[str, Any]], skip: Iterable[str] = ()
         ) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {"how": "title" | "common_size", "why": str}} of the documents that are market research.
    `reg`: every current document ({doc_id, name, head}). `skip`: documents already set aside or that the
    person decided about. Without a known subject nothing is classed (the evidence needs it). Never raises."""
    from . import keydocs as K
    out: Dict[str, Dict[str, Any]] = {}
    if not subj or not subj.get("names"):
        return out
    skip = set(skip)
    names = list(subj["names"])
    rx = SJ.matcher(names)
    if rx is None:
        return out
    try:
        pending: List[Dict[str, Any]] = []
        for d in reg:
            did = d["doc_id"]
            if did in skip or SJ.counterparty_document(d):
                continue
            name, head = d.get("name") or "", d.get("head") or ""
            role, _s = K.role_of(name, head)
            if role:
                continue                      # a memorandum, a due diligence report, a model ...: the deal team's own
            if SJ.count(SJ.fold(SJ._stem(name) + " \n " + SJ._title(head)), rx):
                continue                      # the subject is named in the file name or the title
            if self_reference(head[:OPENING_CHARS]):
                continue                      # cg245: "the Company" / "Project Rowan": a deal document about the company
            title_zone = SJ._stem(name) + " \n " + SJ._title(head) + " \n " + head[:TITLE_CHARS]
            # cg245: one or two mentions in the opening (a league table) do not make a published report the company's;
            # the whole text naming it more than twice does
            if says_market_report(title_zone) and _mentions(store, did, names) <= MAX_SUBJECT_MENTIONS:
                out[did] = {"how": "title", "why": "a published report about the market"}
                continue
            if SJ.count(SJ.fold(head[:OPENING_CHARS]), rx):
                continue                      # a table's document that names the subject in its opening is its own
            pending.append(d)
        # common-size: only documents that could hold such a table, and only on strong evidence
        if pending:
            from . import pnl as PNL
            scan = PNL.common_size_scan(store, [d["doc_id"] for d in pending])
            for d in pending:
                got = scan.get(d["doc_id"])
                # cg283: a table of percentages ("percent_unit": the company's own margins) is left out of the statement,
                # but is no evidence that the WHOLE document is about the market
                strong = [w for w in (got or {}).get("common") or [] if w != "percent_unit"]
                if got and strong and not got["money"] and \
                        _mentions(store, d["doc_id"], names) <= MAX_SUBJECT_MENTIONS and \
                        _market_words(store, d["doc_id"], d.get("name") or ""):
                    out[d["doc_id"]] = {"how": "common_size", "why": "its statement table is a share of revenue"}
    except Exception:  # noqa: BLE001 - a document that cannot be classed stays as it was
        return out
    return out


def find_any(store, reg: List[Dict[str, Any]], subj: Optional[Dict[str, Any]], skip: Iterable[str] = ()
             ) -> Dict[str, Dict[str, Any]]:
    """cg282: `find`, and besides it the documents whose own title says they are a published report about the
    market when the subject is NOT known (Reading gave no company name) or when only the opening text, not the
    file name, gave the document a deal role. Rules only, no call. A document that speaks of the company as a
    deal document does (a defined term, a code name), names the subject in its file name or title, or has a deal
    role by its FILE NAME is never classed here."""
    from . import keydocs as K
    out = find(store, reg, subj, skip)
    skip = set(skip) | set(out)
    names = list((subj or {}).get("names") or [])
    rx = SJ.matcher(names) if names else None
    try:
        for d in reg:
            did = d["doc_id"]
            if did in skip or SJ.counterparty_document(d):
                continue
            name, head = d.get("name") or "", d.get("head") or ""
            role, sig = K.role_of(name, head)
            if role and (sig == "file name" or role in K.DEAL_ROLES):
                continue                      # cg283: a memorandum or management presentation by its opening is the company's own
            if rx is not None and SJ.count(SJ.fold(SJ._stem(name) + " \n " + SJ._title(head)), rx):
                continue
            if self_reference(head[:OPENING_CHARS]):
                continue
            title_zone = SJ._stem(name) + " \n " + SJ._title(head) + " \n " + head[:TITLE_CHARS]
            if not says_market_report(title_zone):
                continue
            if rx is not None and _mentions(store, did, names) > MAX_SUBJECT_MENTIONS:
                continue
            if rx is None and _whole_text_self_reference(store, did):
                continue
            out[did] = {"how": "title", "why": "a published report about the market"}
    except Exception:  # noqa: BLE001
        return out
    return out


def _whole_text_self_reference(store, doc_id: str) -> bool:
    try:
        rows = store.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
    except Exception:  # noqa: BLE001
        return False
    return self_reference(str((rows[0]["text"] if rows else "") or ""))
