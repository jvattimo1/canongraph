"""cg31 — which queued document to extract NEXT.

WHY. A dropped diligence folder of ~300 files takes hours to extract fully, and the queue used to
run oldest-request first, i.e. in whatever order the files were dropped. The graph becomes useful
when the documents ABOUT the company — the overview, the strategy, the board pack, the latest
assessment — are in it, not when the HR policy and the third copy of a deck are. So the queue is
ordered by how likely a document is to matter:

  class      weight  what
  subject      3     overview / strategy / summary / board / vision / roadmap / assessment /
                     due-diligence / management-presentation / CIM / teaser / investment memo
  ordinary     2     everything else
  copy         1     a file whose NAME says it is a copy ("- Copy", "Copy 2", "(1)") — its text is
                     usually another file's, which the content cache (extract_cache.py) answers
                     once the original has been read
  low_value    0     policies, terms and conditions, privacy notices, handbooks, codes of conduct,
                     NDAs, templates — boilerplate whose findings rarely matter for diligence

and, within a class, the most RECENT document first (its authoritative "as of" date,
canongraph/docdates; undated documents after dated ones), then the order of request.

NOTHING IS SKIPPED. Every document is still extracted, fully, by the same pass — only later. The
class and the reasons are recorded on the job (`priority`, `priority_meta`) and copied into the
extraction report, so "why did this one run last" has an answer. Deterministic: file name, the
first few hundred characters of text and the document date only.

SWITCH: OFF BY DEFAULT; `CG_EXTRACT_PRIORITY=on` turns it on. MEASURED (docs/cg2/EXTRACT_PERF.md,
the 42-document folder): with it on, the same documents extract in a different order, and the
whole-memory passes (auto-schema, admission) — which run when the queue drains and read whatever
is in by then — decide differently: the final graph moved by 12 entities lost and 27 gained of
636, +5 relationships, and the order (so the result) became timing-dependent. Every other cg31
lever leaves the graph identical to main's, so this one waits for an owner's decision rather than
shipping a different graph by default. Off, the order is the old one (oldest request first).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

SUBJECT, ORDINARY, COPY, LOW_VALUE = "subject", "ordinary", "copy", "low_value"
WEIGHTS = {SUBJECT: 3, ORDINARY: 2, COPY: 1, LOW_VALUE: 0}
# priority = weight * _CLASS + recency (months since year 0; undated = 0) — one sortable integer
_CLASS = 100_000
CLASS_STEP = _CLASS
# cg148: a priority at or above this band is a document somebody explicitly asked for; it runs
# before every class, even with the cg31 switch off.
ASKED_BAND = 4

_SUBJECT = re.compile(
    r"\b(overview|strateg(y|ic)|executive[ _-]?summary|summary|board|vision|roadmap|"
    r"assessment|due[ _-]?diligence|dd|management[ _-]?presentation|cim|teaser|"
    r"investment[ _-]?(memo|memorandum|thesis)|information[ _-]?memorandum|"
    r"business[ _-]?plan|company[ _-]?profile|at[ _-]?a[ _-]?glance|portfolio)\b", re.I)
_LOW_VALUE = re.compile(
    r"\b(polic(y|ies)|terms[ _-]?(and|&)[ _-]?conditions|t\s?&\s?cs?|terms[ _-]?of[ _-]?"
    r"(service|use|business)|privacy|cookie|handbook|code[ _-]?of[ _-]?conduct|"
    r"non[ _-]?disclosure|nda|template|disclaimer|acceptable[ _-]?use|gdpr[ _-]?notice|"
    r"employee[ _-]?benefits|leave[ _-]?policy|whistleblow\w*)\b", re.I)
_COPY = re.compile(r"(\b-?\s*copy(\s*\(?\d+\)?)?$|\(\d+\)$|\bcopy of\b)", re.I)
# the opening of the text, for documents whose file name says nothing
_TEXT_LOW_VALUE = re.compile(
    r"\b(terms and conditions|privacy (policy|notice)|code of conduct|employee handbook|"
    r"non-disclosure agreement|this policy (applies|sets out))\b", re.I)


def enabled() -> bool:
    return (os.getenv("CG_EXTRACT_PRIORITY") or "off").strip().lower() in ("1", "on", "true", "yes")


def _stem(name: str) -> str:
    base = os.path.basename(name or "")
    stem, _ext = os.path.splitext(base)
    return re.sub(r"[_]+", " ", stem).strip()


def classify(name: Optional[str], text: Optional[str] = None,
             to_month: Optional[int] = None) -> Dict[str, Any]:
    """`{priority, class, why}` for one document. Pure."""
    stem = _stem(name or "")
    why = []
    if _LOW_VALUE.search(stem):
        cls = LOW_VALUE
        why.append("its name reads as a policy, terms or other boilerplate")
    elif _COPY.search(stem):
        cls = COPY
        why.append("its name says it is a copy")
    elif _SUBJECT.search(stem):
        cls = SUBJECT
        why.append("its name reads as an overview, strategy, board or assessment document")
    elif text and _TEXT_LOW_VALUE.search(text[:600]):
        cls = LOW_VALUE
        why.append("its opening reads as a policy, terms or other boilerplate")
    else:
        cls = ORDINARY
    recency = int(to_month) if isinstance(to_month, int) and to_month > 0 else 0
    if recency:
        why.append("dated")
    return {"priority": WEIGHTS[cls] * _CLASS + min(recency, _CLASS - 1), "class": cls,
            "why": why}


def for_document(store, doc_id: str) -> Dict[str, Any]:
    """`classify` for a stored document: its source file name, the opening of its text, and its
    authoritative date. Never raises (an unreadable document is ordinary and undated)."""
    name = text = None
    to_month = None
    try:
        d = store.get_document(doc_id) or {}
        name = d.get("source") or doc_id
        text = (d.get("text") or "")[:600]
    except Exception:  # noqa: BLE001
        name = doc_id
    try:
        from .docdates import fold as _fold
        iv = _fold.interval(store, doc_id)
        if iv:
            to_month = int(iv[1])
    except Exception:  # noqa: BLE001
        pass
    return classify(name, text, to_month)
