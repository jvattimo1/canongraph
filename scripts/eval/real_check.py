"""A content-free retrieval and name-variant check that can run on ANY project (numbers only).

The owner runs this on a PRIVATE COPY of a real project, where there is no answer key, and where
whoever reads the output must not see any content. So the measurements need no truth and no model,
and the output is integers, floats, booleans and fixed labels and nothing else. Every value (and every
key) goes through `scrub`, which refuses anything that is not a number, a boolean or one of the
labels in LABELS. No query, term, title, name, path, document id or hash of any of them is ever
written, printed or put into an error message.

    CANONGRAPH_HOME=<folder holding the COPY of the projects> CG_SUPPORT_DIR=<any empty folder> \
    python scripts/eval/real_check.py --project <project name> --out <file outside the project>.json

The script sets CG_READ_ONLY=1, CG_QUESTION_LOG=off and CG_USAGE_LOG=off BEFORE the engine is
imported, and it must write NOTHING into the project: the project folder's files (relative name,
size, modification time) are listed before and after, and any difference stops the run with a
count (never a name) and exit code 3.

A  Known-item retrieval. Up to --n passages (at most 2 per document, documents spread evenly over
   the list). Two queries per passage/document, built with no model:
     passage query  the 8 highest-IDF terms of the passage (IDF over the project's own passages;
                    pure numbers and terms under 3 letters skipped), in their original order
     title query    the document's file stem split into words (extension and dates removed)
   The same `search` an AI app calls (top 10). Recorded: the source document in the top 1 / 5 / 10;
   the exact passage in the top 5 / 10 (passage query only); when the source document is not first,
   whether the first result is a sibling (same document family, or the same title stem).
B  The same split by document kind, by passages per document, and with `--subset K` (only the
   first K documents' passages are sampled; the whole corpus is still searched: this shows whether
   early documents differ from late ones and is NOT a scale effect).
C  Name variants, counts only, from entity records, linked mentions and table columns that look
   like names: distinct strings, groups and the share of strings that collapse together under a
   strict and under a loose normalisation, and the group-size distribution.
D  Timing (median and 90th percentile search time) and the project's size.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
try:
    import resource
except ImportError:      # Windows
    resource = None
import statistics
import sys
import time
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_N = 300
DEFAULT_SEED = 20261220
PASSAGE_TERMS = 8
TOP_K = 10
MAX_PER_DOC = 2
MAX_TABLE_ROWS = 5000          # rows read per table for the name-like columns (counts only)
READ_ENV = {"CG_READ_ONLY": "1", "CG_QUESTION_LOG": "off", "CG_USAGE_LOG": "off"}

# ── the fixed label set: the ONLY strings that may appear in the output (keys and values) ───────

FAMILY_BAND_LABELS = ("family_size_1", "family_size_2_to_3", "family_size_4_to_9",
                      "family_size_10_plus")
KINDS = ("spreadsheet", "document", "deck", "pdf", "transcript", "other")
LENGTHS = ("passages_1", "passages_2_to_5", "passages_6_to_20", "passages_21_plus")
SIZE_BANDS = ("documents_under_50", "documents_50_to_199", "documents_200_to_999",
              "documents_1000_plus")
SIZE_BUCKETS = ("size_1", "size_2", "size_3", "size_4", "size_5_to_9", "size_10_plus")
_BASE_LABELS = FAMILY_BAND_LABELS + (
    "check", "real_check_v1", "size", "seed", "n_requested", "subset_k", "sample", "documents",
    "passages", "entities", "relationships", "tables", "size_band", "all", "by_kind",
    "by_length", "subset_first_k_documents", "subset_note", "corpus_whole_not_a_scale_effect",
    "n_passages", "n_documents", "n_titles", "passage_query", "title_query", "doc_top1",
    "doc_top5", "doc_top10", "passage_top5", "passage_top10", "not_first", "not_first_sibling",
    "not_first_sibling_share", "retrieval", "names", "strings", "strict_groups", "loose_groups",
    "strict_collapsed_share", "loose_collapsed_share", "ambiguous_groups_gap",
    "ambiguous_share_gap", "strict_group_sizes", "loose_group_sizes", "by_source",
    "entity_records", "linked_mentions", "table_columns", "name_columns", "all_sources",
    "timing", "phase_setup_open_s", "phase_settle_s", "phase_idf_s", "phase_family_reads_s",
    "phase_warm_up_models_s", "phase_size_counts_s", "phase_searches_s",
    "phase_sampling_and_scoring_s", "phase_name_variants_s", "phase_close_s", "phase_guard_s",
    "phase_other_s", "family_top1", "family_top5", "family_top10", "mean_distinct_documents",
    "mean_distinct_families", "sibling_first", "sibling_first_latest_share", "family_size_share",
    "by_family_size", "misses", "chars_under_200", "chars_200_to_800", "chars_over_800",
    "terms_under_4_share", "searches", "search_ms_median", "search_ms_p90", "run_seconds", "peak_memory_mb",
    "project_unchanged", "files_checked", "settle_files_changed", "engine_cache_files_written", "no_usable_query", "sample_documents",
)
LABELS = frozenset(_BASE_LABELS) | frozenset(KINDS) | frozenset(LENGTHS) | frozenset(SIZE_BANDS) \
    | frozenset(SIZE_BUCKETS)


class ScrubError(ValueError):
    """The output held something that is not a number, a boolean or a fixed label. The message
    never carries the offending value."""


class ProjectChanged(RuntimeError):
    """The project folder changed during the check. The message carries counts only."""


def scrub(obj: Any, _top: bool = True) -> Any:
    """The one function every output value passes through. Allowed: booleans, finite ints and
    floats, strings that are in LABELS, and lists / dicts of those (dict keys are strings too and
    must be labels). Returns `obj` unchanged, or raises ScrubError."""
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ScrubError("a number that is not finite")
        return obj
    if isinstance(obj, str):
        if obj not in LABELS:
            raise ScrubError("a string that is not a fixed label")
        return obj
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str) or k not in LABELS:
                raise ScrubError("a key that is not a fixed label")
            scrub(v, False)
        return obj
    if isinstance(obj, (list, tuple)):
        for v in obj:
            scrub(v, False)
        return obj
    raise ScrubError("a value of a type that is not allowed")


# ── the project must not change ─────────────────────────────────────────────────────────────────

def snapshot(folder: str) -> Dict[str, Tuple[int, int]]:
    """{relative path: (size, modification time ns)} of every file under `folder`. The paths are
    used for comparing only; they are never printed."""
    out: Dict[str, Tuple[int, int]] = {}
    for root, _dirs, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out[os.path.relpath(p, folder)] = (st.st_size, st.st_mtime_ns)
    return out


def _exempt(rel: str) -> bool:
    """Files the engine itself keeps and that hold no project content: the disposable derived/
    caches it builds on first read (AGENTS.md: everything but the log is a disposable projection)
    and the write-ahead sidecars of its SQLite files. They are counted, not ignored."""
    parts = rel.replace("\\", "/").split("/")
    return parts[0] == "derived" or rel.endswith(("-wal", "-shm"))


def exempt_changes(before: Dict[str, Tuple[int, int]], after: Dict[str, Tuple[int, int]]) -> int:
    keys = set(before) | set(after)
    return sum(1 for k in keys if _exempt(k) and before.get(k) != after.get(k))


def assert_unchanged(before: Dict[str, Tuple[int, int]], after: Dict[str, Tuple[int, int]]) -> None:
    """Stops the run when any file other than the exempt ones was added, removed or changed. The
    message carries counts only."""
    b = {k: v for k, v in before.items() if not _exempt(k)}
    a = {k: v for k, v in after.items() if not _exempt(k)}
    added = len(set(a) - set(b))
    removed = len(set(b) - set(a))
    changed = sum(1 for k in set(b) & set(a) if b[k] != a[k])
    if added or removed or changed:
        raise ProjectChanged(f"the project folder changed during the check: {added} files added, "
                             f"{removed} removed, {changed} changed")


def outside(folder: str, out_path: str) -> bool:
    f = os.path.realpath(folder)
    o = os.path.realpath(out_path)
    return o != f and not o.startswith(f + os.sep)


# ── text helpers ────────────────────────────────────────────────────────────────────────────────

_TOKEN = re.compile(r"[^\W\d_]+(?:['\-][^\W\d_]+)*|\d+", re.UNICODE)


def tokens(text: str) -> List[str]:
    return [t.lower() for t in _TOKEN.findall(text or "")]


def usable_terms(text: str) -> List[str]:
    """Terms eligible for a passage query: not a pure number, at least 3 letters."""
    return [t for t in tokens(text) if not t.isdigit() and sum(c.isalpha() for c in t) >= 3]


def passage_query(text: str, df: Dict[str, int], n_passages: int,
                  k: int = PASSAGE_TERMS) -> str:
    """The `k` usable terms with the highest inverse document frequency, in original order."""
    seen: List[str] = []
    for t in usable_terms(text):
        if t not in seen:
            seen.append(t)
    if len(seen) < 3:
        return ""
    idf = {t: math.log((1 + n_passages) / (1 + df.get(t, 0))) for t in seen}
    best = sorted(seen, key=lambda t: (-idf[t], t))[:k]
    keep = set(best)
    return " ".join(t for t in seen if t in keep)


_DATE_PATTERNS = tuple(re.compile(p, re.I) for p in (
    r"(?<![A-Za-z0-9])(?:19|20)\d{2}[-_.]\d{1,2}[-_.]\d{1,2}(?![A-Za-z0-9])",
    r"(?<![A-Za-z0-9])\d{1,2}[-_.]\d{1,2}[-_.](?:19|20)?\d{2}(?![A-Za-z0-9])",
    r"(?<![A-Za-z0-9])(?:19|20)\d{6}(?![A-Za-z0-9])",
    r"(?<![A-Za-z0-9])(?:19|20)\d{2}[-_.]?(?:q[1-4]|h[12])(?![A-Za-z0-9])",
    r"(?<![A-Za-z0-9])(?:19|20)\d{2}(?![A-Za-z0-9])",
))
_EXT = re.compile(r"\.(?:[A-Za-z0-9]{1,5})$")
_VERSIONISH = {"v", "final", "copy", "draft", "rev", "revised", "clean", "signed", "executed",
               "new", "old", "updated", "latest"}


def title_words(source: str) -> List[str]:
    """The words of a file name: directory, extension and dates removed."""
    base = os.path.basename((source or "").replace("\\", "/"))
    base = _EXT.sub("", base)
    base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base)           # camelCase
    for pat in _DATE_PATTERNS:
        base = pat.sub(" ", base)
    return [w for w in re.split(r"[^A-Za-z0-9]+", base) if w]


def title_query(source: str) -> str:
    return " ".join(title_words(source))


def title_stem(source: str) -> str:
    """The words of the title that stay the same between versions of one document."""
    words = [w.lower() for w in title_words(source)]
    words = [w for w in words if not w.isdigit() and not re.fullmatch(r"v\d+", w)
             and w not in _VERSIONISH]
    return " ".join(words)


_EXT_KIND = {"xlsx": "spreadsheet", "xlsm": "spreadsheet", "xls": "spreadsheet",
             "csv": "spreadsheet", "tsv": "spreadsheet", "ods": "spreadsheet",
             "docx": "document", "doc": "document", "md": "document", "markdown": "document",
             "txt": "document", "rtf": "document", "html": "document", "htm": "document",
             "odt": "document", "eml": "document", "pptx": "deck", "ppt": "deck", "key": "deck",
             "odp": "deck", "pdf": "pdf", "vtt": "transcript", "srt": "transcript"}


def doc_kind(source: str) -> str:
    base = os.path.basename((source or "").replace("\\", "/"))
    ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
    if "transcript" in base.lower() or ext in ("vtt", "srt"):
        return "transcript"
    return _EXT_KIND.get(ext, "other")


def length_band(n_passages: int) -> str:
    if n_passages <= 1:
        return "passages_1"
    if n_passages <= 5:
        return "passages_2_to_5"
    if n_passages <= 20:
        return "passages_6_to_20"
    return "passages_21_plus"


def size_band(n_documents: int) -> str:
    if n_documents < 50:
        return "documents_under_50"
    if n_documents < 200:
        return "documents_50_to_199"
    if n_documents < 1000:
        return "documents_200_to_999"
    return "documents_1000_plus"


# ── reading the project (through the engine's own read paths) ───────────────────────────────────

class Project:
    """What the check reads from the engine, held in memory as numbers and private text. Nothing
    here is ever written out."""

    def __init__(self, S, phases: Optional[Dict[str, float]] = None):
        self.S = S
        self.phases = phases if phases is not None else {}
        t0 = time.perf_counter()
        st = S._store()
        try:
            rows = st.query("SELECT doc_id, source FROM document ORDER BY rowid")
        except Exception:                                    # noqa: BLE001
            rows = st.query("SELECT doc_id, source FROM document ORDER BY doc_id")
        self.docs: List[str] = [r["doc_id"] for r in rows]
        self.source: Dict[str, str] = {r["doc_id"]: (r["source"] or r["doc_id"]) for r in rows}
        self.phases["setup_open"] = self.phases.get("setup_open", 0.0) + time.perf_counter() - t0
        t0 = time.perf_counter()
        self.df: Counter = Counter()
        self.chunks_of: Dict[str, List[str]] = {}            # doc_id -> chunk ids (current version)
        self.n_passages = 0
        for i in range(0, len(self.docs), 400):
            batch = self.docs[i:i + 400]
            marks = ",".join("?" for _ in batch)
            for r in st.query(
                    "SELECT c.doc_id, c.chunk_id, c.text FROM document_chunk c "
                    "WHERE c.doc_id IN (" + marks + ") AND c.document_version_id = "
                    "(SELECT v.document_version_id FROM document_version v "
                    " WHERE v.doc_id = c.doc_id ORDER BY v.ordinal DESC LIMIT 1) "
                    "ORDER BY c.doc_id, c.chunk_index", tuple(batch)):
                self.chunks_of.setdefault(r["doc_id"], []).append(r["chunk_id"])
                self.n_passages += 1
                for t in set(usable_terms(r["text"])):
                    self.df[t] += 1
        self.phases["idf"] = time.perf_counter() - t0
        t0 = time.perf_counter()
        self.family: Dict[str, str] = {}              # doc_id -> family id (documents in a family)
        self.family_size: Dict[str, int] = {}         # family id -> members
        self.family_latest: Dict[str, str] = {}       # family id -> its current (latest) document
        try:
            from canongraph.families import service as _fams    # the engine's own grouping
            fam = _fams.families(st) or {}
            self.family = dict(fam.get("of") or {})
            for f in fam.get("families") or []:
                self.family_size[f["family_id"]] = len(f.get("members") or [])
                self.family_latest[f["family_id"]] = f.get("latest")
        except Exception:                                    # noqa: BLE001
            self.family, self.family_size, self.family_latest = {}, {}, {}
        try:        # the document layer's cached map is what search reads (the app keeps it warm)
            from canongraph.doclayer import fold as _dl
            _dl.layer(st)
        except Exception:                                    # noqa: BLE001
            pass
        self.phases["family_reads"] = time.perf_counter() - t0

    def text_of(self, chunk_id: str) -> str:
        rows = self.S._store().query("SELECT text FROM document_chunk WHERE chunk_id = ?",
                                     (chunk_id,))
        return rows[0]["text"] if rows else ""

    def size(self) -> Dict[str, int]:
        st = self.S._store()

        def count(sql: str) -> int:
            try:
                return int(st.query(sql)[0]["n"])
            except Exception:                                # noqa: BLE001
                return 0
        try:
            n_tables = len(self.S.tables(op="list", limit=100000).get("tables") or [])
        except Exception:                                    # noqa: BLE001
            n_tables = 0
        return {"documents": len(self.docs), "passages": self.n_passages,
                "entities": count("SELECT COUNT(*) n FROM entity"),
                "relationships": count("SELECT COUNT(*) n FROM relationship"),
                "tables": n_tables}


# ── A and B: known-item retrieval ───────────────────────────────────────────────────────────────

def choose_sample(docs: Sequence[str], chunks_of: Dict[str, List[str]], n: int, seed: int,
                  first_k: Optional[int] = None) -> List[Tuple[str, str]]:
    """Up to `n` (doc_id, chunk_id), at most MAX_PER_DOC per document, documents spread evenly over
    the list (and over the first `first_k` documents when given). Deterministic for the seed."""
    pool = [d for d in (docs[:first_k] if first_k else docs) if chunks_of.get(d)]
    if not pool or n <= 0:
        return []
    want = min(len(pool), -(-n // MAX_PER_DOC))
    picked = [pool[(i * len(pool)) // want] for i in range(want)]
    rng = random.Random(seed)
    out: List[Tuple[str, str]] = []
    for d in picked:
        cs = chunks_of[d]
        for c in (cs if len(cs) <= MAX_PER_DOC else sorted(rng.sample(cs, MAX_PER_DOC))):
            out.append((d, c))
    return out[:n]


FAMILY_BANDS = FAMILY_BAND_LABELS


def family_band(size: int) -> str:
    if size <= 1:
        return "family_size_1"
    if size <= 3:
        return "family_size_2_to_3"
    if size <= 9:
        return "family_size_4_to_9"
    return "family_size_10_plus"


def _rank_of(passages: List[Dict], pred) -> int:
    for i, p in enumerate(passages, 1):
        if pred(p):
            return i
    return 0


def run_searches(P: Project, sample: List[Tuple[str, str]], times_ms: List[float]
                 ) -> Dict[str, List[Dict[str, Any]]]:
    """Run the passage queries and the title queries. Returns the raw per-query records (private:
    they carry document ids, so they never leave this module's functions)."""
    S = P.S

    def unit(doc: Optional[str]) -> str:
        """The family a document belongs to (the engine's grouping), else the document itself."""
        return P.family.get(doc) or ("doc:" + str(doc))

    def search(q: str) -> List[Dict]:
        t0 = time.perf_counter()
        res = S.search(q, top_k=TOP_K)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
        return res.get("passages") or []

    def judge(doc: str, hits: List[Dict]) -> Dict[str, Any]:
        fam_unit = unit(doc)
        r_doc = _rank_of(hits, lambda p: p.get("doc_id") == doc)
        r_fam = _rank_of(hits, lambda p: unit(p.get("doc_id")) == fam_unit)
        top = hits[0].get("doc_id") if hits else None
        same_family = bool(top) and top != doc and unit(top) == fam_unit and bool(P.family.get(doc))
        same_stem = False
        if hits and top != doc:
            stem = title_stem(P.source.get(doc, ""))
            same_stem = bool(stem) and stem == title_stem(P.source.get(top, ""))
        fid = P.family.get(top) if top else None
        return {"r_doc": r_doc, "r_fam": r_fam,
                "sibling": bool(r_doc != 1 and (same_family or same_stem)),
                "family_first": bool(r_doc != 1 and same_family),
                "family_first_latest": bool(r_doc != 1 and same_family
                                            and P.family_latest.get(fid) == top),
                "distinct_docs": len({p.get("doc_id") for p in hits}),
                "distinct_families": len({unit(p.get("doc_id")) for p in hits})}

    passage_rows: List[Dict[str, Any]] = []
    title_rows: Dict[str, Dict[str, Any]] = {}
    skipped = 0
    for doc, chunk in sample:
        text = P.text_of(chunk)
        q = passage_query(text, P.df, P.n_passages)
        if not q:
            skipped += 1
            continue
        hits = search(q)
        row = judge(doc, hits)
        row.update({"doc": doc, "r_chunk": _rank_of(hits, lambda p: p.get("chunk_id") == chunk), "chars": len(text),
                    "few_terms": len(set(usable_terms(text))) < 4})
        passage_rows.append(row)
        if doc not in title_rows:
            tq = title_query(P.source.get(doc, ""))
            if not tq:
                title_rows[doc] = {"doc": doc, "empty": True}
                continue
            tr = judge(doc, search(tq))
            tr.update({"doc": doc, "empty": False})
            title_rows[doc] = tr
    return {"passage": passage_rows, "title": [t for t in title_rows.values() if not t["empty"]],
            "skipped": [{"n": skipped}], "empty_titles": [{"n": sum(1 for t in title_rows.values()
                                                                    if t["empty"])}]}


def _rate(num: int, den: int) -> float:
    return round(num / den, 4) if den else 0.0


def _mean(xs: List[float]) -> float:
    return round(sum(xs) / len(xs), 3) if xs else 0.0


def _fam_block(rows: List[Dict[str, Any]], docs: Dict[str, str]) -> Dict[str, Any]:
    n = len(rows)
    sib = [r for r in rows if r["family_first"]]
    return {
        "family_top1": _rate(sum(1 for r in rows if r["r_fam"] == 1), n),
        "family_top5": _rate(sum(1 for r in rows if 1 <= r["r_fam"] <= 5), n),
        "family_top10": _rate(sum(1 for r in rows if 1 <= r["r_fam"] <= 10), n),
        "mean_distinct_documents": _mean([r["distinct_docs"] for r in rows]),
        "mean_distinct_families": _mean([r["distinct_families"] for r in rows]),
        "sibling_first": len(sib),
        "sibling_first_latest_share": _rate(sum(1 for r in sib if r["family_first_latest"]),
                                            len(sib)),
        "family_size_share": {b: _rate(sum(1 for r in rows if docs.get(r["doc"]) == b), n)
                              for b in FAMILY_BANDS},
    }


def aggregate(raw: Dict[str, List[Dict[str, Any]]], keep=None, fam_band=None) -> Dict[str, Any]:
    """Numbers for the (optionally filtered by document) records. `keep(doc_id) -> bool`;
    `fam_band` maps doc_id to its family-size band label."""
    keep = keep or (lambda d: True)
    fam_band = fam_band or {}
    ps = [r for r in raw["passage"] if keep(r["doc"])]
    ts = [r for r in raw["title"] if keep(r["doc"])]
    nf = [r for r in ps if r["r_doc"] != 1]
    tnf = [r for r in ts if r["r_doc"] != 1]
    miss = [r for r in ps if r["r_doc"] == 0 and r["r_fam"] == 0]
    out = {
        "n_passages": len(ps),
        "n_documents": len({r["doc"] for r in ps}),
        "n_titles": len(ts),
        "passage_query": {
            "doc_top1": _rate(sum(1 for r in ps if r["r_doc"] == 1), len(ps)),
            "doc_top5": _rate(sum(1 for r in ps if 1 <= r["r_doc"] <= 5), len(ps)),
            "doc_top10": _rate(sum(1 for r in ps if 1 <= r["r_doc"] <= 10), len(ps)),
            "passage_top5": _rate(sum(1 for r in ps if 1 <= r["r_chunk"] <= 5), len(ps)),
            "passage_top10": _rate(sum(1 for r in ps if 1 <= r["r_chunk"] <= 10), len(ps)),
            "not_first": len(nf),
            "not_first_sibling": sum(1 for r in nf if r["sibling"]),
            "not_first_sibling_share": _rate(sum(1 for r in nf if r["sibling"]), len(nf)),
            **_fam_block(ps, fam_band),
            "misses": {
                "n_passages": len(miss),
                "chars_under_200": _rate(sum(1 for r in miss if r["chars"] < 200), len(miss)),
                "chars_200_to_800": _rate(sum(1 for r in miss if 200 <= r["chars"] <= 800),
                                          len(miss)),
                "chars_over_800": _rate(sum(1 for r in miss if r["chars"] > 800), len(miss)),
                "terms_under_4_share": _rate(sum(1 for r in miss if r["few_terms"]), len(miss)),
            },
        },
        "title_query": {
            "doc_top1": _rate(sum(1 for r in ts if r["r_doc"] == 1), len(ts)),
            "doc_top5": _rate(sum(1 for r in ts if 1 <= r["r_doc"] <= 5), len(ts)),
            "doc_top10": _rate(sum(1 for r in ts if 1 <= r["r_doc"] <= 10), len(ts)),
            "not_first": len(tnf),
            "not_first_sibling": sum(1 for r in tnf if r["sibling"]),
            "not_first_sibling_share": _rate(sum(1 for r in tnf if r["sibling"]), len(tnf)),
            **_fam_block(ts, fam_band),
        },
    }
    return out


def retrieval(P: Project, n: int, seed: int, subset_k: int, times_ms: List[float]
              ) -> Dict[str, Any]:
    kind = {d: doc_kind(P.source.get(d, "")) for d in P.docs}
    band = {d: length_band(len(P.chunks_of.get(d, []))) for d in P.docs}
    fb = {d: family_band(P.family_size.get(P.family.get(d), 1)) for d in P.docs}
    sample = choose_sample(P.docs, P.chunks_of, n, seed)
    raw = run_searches(P, sample, times_ms)
    out: Dict[str, Any] = {"all": aggregate(raw, fam_band=fb)}
    out["all"]["no_usable_query"] = raw["skipped"][0]["n"]
    out["by_kind"] = {}
    for k in KINDS:
        agg = aggregate(raw, lambda d, k=k: kind.get(d) == k, fb)
        if agg["n_passages"] or agg["n_titles"]:
            out["by_kind"][k] = agg
    out["by_length"] = {}
    for b in LENGTHS:
        agg = aggregate(raw, lambda d, b=b: band.get(d) == b, fb)
        if agg["n_passages"] or agg["n_titles"]:
            out["by_length"][b] = agg
    out["by_family_size"] = {}
    for b in FAMILY_BANDS:
        agg = aggregate(raw, lambda d, b=b: fb.get(d) == b, fb)
        if agg["n_passages"] or agg["n_titles"]:
            out["by_family_size"][b] = agg
    if subset_k and subset_k > 0:
        sub = choose_sample(P.docs, P.chunks_of, n, seed, first_k=subset_k)
        sraw = run_searches(P, sub, times_ms)
        out["subset_first_k_documents"] = aggregate(sraw, fam_band=fb)
        out["subset_note"] = "corpus_whole_not_a_scale_effect"
    out["sample"] = {"sample_documents": len({d for d, _ in sample}), "n_passages": len(sample)}
    return out


# ── C: name variants (counts only) ──────────────────────────────────────────────────────────────

_LEGAL = {"ltd", "limited", "llc", "inc", "incorporated", "gmbh", "corp", "corporation", "co",
          "company", "plc", "ag", "sa", "bv", "nv", "srl", "spa", "lp", "llp", "pty", "pte", "oy",
          "ab", "kk", "sarl", "sas", "ltda"}
_STOP = {"the", "a", "an", "of", "and"}


def strict_key(s: str) -> str:
    """Case, punctuation, whitespace, legal suffixes and "Last, First" reordering."""
    t = (s or "").strip()
    if t.count(",") == 1:
        last, first = (x.strip() for x in t.split(","))
        if last and first:
            t = f"{first} {last}"
    words = [w for w in re.split(r"[\W_]+", t.casefold()) if w]
    while len(words) > 1 and words[-1] in _LEGAL:
        words.pop()
    return " ".join(words)


def loose_key(s: str) -> str:
    """The first distinctive word of the strict form."""
    words = strict_key(s).split()
    for w in words:
        if w not in _STOP and w not in _LEGAL:
            return w
    return " ".join(words)


def _bucket(size: int) -> str:
    if size >= 10:
        return "size_10_plus"
    if size >= 5:
        return "size_5_to_9"
    return f"size_{size}"


def group_stats(strings: Iterable[str]) -> Dict[str, Any]:
    uniq = sorted({s.strip() for s in strings if s and s.strip()})
    out: Dict[str, Any] = {"strings": len(uniq)}
    stats = {}
    for label, fn in (("strict", strict_key), ("loose", loose_key)):
        groups = Counter(fn(s) for s in uniq)
        n_groups = len(groups)
        collapsed = sum(c for c in groups.values() if c >= 2)
        dist = Counter(_bucket(c) for c in groups.values())
        out[f"{label}_groups"] = n_groups
        out[f"{label}_collapsed_share"] = _rate(collapsed, len(uniq))
        out[f"{label}_group_sizes"] = {b: dist.get(b, 0) for b in SIZE_BUCKETS}
        stats[label] = (n_groups, collapsed)
    out["ambiguous_groups_gap"] = stats["strict"][0] - stats["loose"][0]
    out["ambiguous_share_gap"] = round(
        _rate(stats["loose"][1], len(uniq)) - _rate(stats["strict"][1], len(uniq)), 4)
    return out


_PARTICLES = {"of", "de", "van", "von", "der", "den", "la", "le", "du", "da", "di", "del", "the",
              "and", "&", "al", "bin", "ibn", "y"}


def looks_like_name(cell: Any) -> bool:
    """1 to 5 capitalised words (small particles allowed), no digits."""
    if not isinstance(cell, str):
        return False
    t = cell.strip()
    if not t or len(t) > 80 or any(c.isdigit() for c in t):
        return False
    words = t.split()
    if not 1 <= len(words) <= 5:
        return False
    for w in words:
        core = w.strip(",.;:()'\"")
        if not core:
            return False
        if core.lower() in _PARTICLES:
            continue
        if not core[0].isupper():
            return False
    return True


def name_column(cells: Sequence[Any]) -> bool:
    """A text column where most cells are names. A short list of mostly one-word values (a status,
    a category) is not a name column."""
    vals = [c.strip() for c in cells if isinstance(c, str) and c.strip()]
    if len(vals) < 3:
        return False
    if sum(1 for v in vals if looks_like_name(v)) < 0.7 * len(vals):
        return False
    distinct = set(vals)
    if len(distinct) <= 12 and sum(1 for v in distinct if len(v.split()) == 1) >= 0.9 * len(distinct):
        return False
    return True


def table_name_strings(S, page: int = 500, cap: int = MAX_TABLE_ROWS) -> Tuple[List[str], int]:
    """(distinct cell strings of every name-like column, number of such columns)."""
    out: List[str] = []
    n_cols = 0
    try:
        listing = S.tables(op="list", limit=100000).get("tables") or []
    except Exception:                                        # noqa: BLE001
        return out, 0
    for t in listing:
        cols = [c.get("name") for c in (t.get("columns") or []) if c.get("name")]
        cells: Dict[str, List[Any]] = {c: [] for c in cols}
        offset = 0
        while cols and offset < cap:
            try:
                res = S.tables(op="read", table=t.get("table"), columns=cols, limit=page,
                               offset=offset, include_totals=False)
            except Exception:                                # noqa: BLE001
                break
            rows = res.get("rows") or []
            names = res.get("columns") or []
            for r in rows:
                vals = r.get("values") or []
                for nm, v in zip(names, vals):
                    if nm in cells:
                        cells[nm].append(v)
            if len(rows) < page:
                break
            offset += page
        for c, vs in cells.items():
            if name_column(vs):
                n_cols += 1
                out.extend(v.strip() for v in vs if looks_like_name(v))
    return out, n_cols


def entity_strings(st) -> List[str]:
    out: List[str] = []
    for r in st.query("SELECT properties FROM entity"):
        props = r["properties"]
        if isinstance(props, str):
            try:
                props = json.loads(props)
            except ValueError:
                props = {}
        props = props or {}
        if isinstance(props.get("name"), str):
            out.append(props["name"])
        al = props.get("aliases")
        if isinstance(al, list):
            out.extend(a for a in al if isinstance(a, str))
    return out


def mention_strings(st) -> List[str]:
    """The text of every evidence / linked mention span. Each chunk's text is read once (not once
    per mention)."""
    spans: Dict[str, List[Tuple[int, int]]] = {}
    for r in st.query(
            "SELECT chunk_id, char_start AS a, char_end AS b FROM mention "
            "WHERE source IN ('evidence', 'linked') AND char_start IS NOT NULL "
            "AND char_end IS NOT NULL"):
        if isinstance(r["a"], int) and isinstance(r["b"], int):
            spans.setdefault(r["chunk_id"], []).append((r["a"], r["b"]))
    out: List[str] = []
    ids = sorted(spans)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in st.query("SELECT chunk_id, text FROM document_chunk WHERE chunk_id IN (%s)"
                          % ",".join("?" for _ in part), tuple(part)):
            text = r["text"] or ""
            for a, b in spans.get(r["chunk_id"], []):
                if 0 <= a < b <= len(text) and b - a <= 80:
                    out.append(text[a:b])
    return out


def name_variants(S) -> Dict[str, Any]:
    st = S._store()
    ents = entity_strings(st)
    ments = mention_strings(st)
    cells, n_cols = table_name_strings(S)
    out: Dict[str, Any] = {"all_sources": group_stats(ents + ments + cells),
                           "name_columns": n_cols}
    out["by_source"] = {"entity_records": {"strings": group_stats(ents)["strings"]},
                        "linked_mentions": {"strings": group_stats(ments)["strings"]},
                        "table_columns": {"strings": group_stats(cells)["strings"]}}
    return out


# ── the whole check ─────────────────────────────────────────────────────────────────────────────

def _percentile(xs: List[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(math.ceil(p * len(s))) - 1)]


def project_folder(S) -> str:
    return S._resolved().data_dir


def settle() -> int:
    """Open the project once and close it (read-only), the way the app does on every launch:
    a copy last closed uncleanly holds leftover write-ahead files that the first open folds in.
    Returns how many files that changed. The guarded window of run_check starts after it."""
    for k, v in READ_ENV.items():
        os.environ[k] = v
    import canongraph.server as S
    folder = project_folder(S)
    before = snapshot(folder)
    try:
        S._store()
        S.search("settle", top_k=1)          # opens (and so folds in) the vector index too
        try:     # the maps search reads (families, document layer): their engine caches are written here
            from canongraph.families import service as _fams
            from canongraph.doclayer import fold as _dl
            _fams.families(S._store())
            _dl.layer(S._store())
        except Exception:                                    # noqa: BLE001
            pass
    finally:
        S._reset_backend()
        try:      # a closed project's connections are only let go by a later collection, and the last
            S._reap_orphans()   # one to go folds the write-ahead file in: do it here, not mid-check
        except Exception:                                    # noqa: BLE001
            pass
    after = snapshot(folder)
    keys = [k for k in set(before) | set(after) if not _exempt(k)]   # the guard's own view
    return sum(1 for k in keys if before.get(k) != after.get(k))


def run_check(n: int = DEFAULT_N, seed: int = DEFAULT_SEED, subset_k: int = 0,
              out_path: Optional[str] = None, settle_first: bool = False) -> Dict[str, Any]:
    """Run the whole check on the project the environment resolves to. The caller sets
    CANONGRAPH_HOME and the project (CANONGRAPH_PROFILE, or CG_DATA_DIR with CG_TOPOLOGY)."""
    for k, v in READ_ENV.items():
        os.environ[k] = v
    t0 = time.perf_counter()          # monotonic: a Mac that sleeps mid-run must not inflate it
    import canongraph.server as S
    folder = project_folder(S)
    if out_path is not None and not outside(folder, out_path):
        raise ValueError("--out must be a file outside the project folder")
    ph: Dict[str, float] = {}
    tp = time.perf_counter()
    settled = 0
    if settle_first:                  # until quiet: the vector index folds pending writes in on its
        for _ in range(4):            # first searches, which one open-and-close does not always finish
            moved = settle()
            settled += moved
            if not moved:
                break
    ph["settle"] = time.perf_counter() - tp
    tp = time.perf_counter()
    before = snapshot(folder)
    ph["guard"] = time.perf_counter() - tp
    times_ms: List[float] = []
    try:
        P = Project(S, ph)
        tp = time.perf_counter()
        if P.docs:                                           # one untimed search: the models load
            S.search("warm up", top_k=1)
        ph["warm_up_models"] = time.perf_counter() - tp
        result: Dict[str, Any] = {"check": "real_check_v1", "seed": seed, "n_requested": n,
                                  "subset_k": max(0, int(subset_k))}
        tp = time.perf_counter()
        size = P.size()
        ph["size_counts"] = time.perf_counter() - tp
        result["size"] = dict(size)
        result["size"]["size_band"] = size_band(size["documents"])
        tp = time.perf_counter()
        result["retrieval"] = retrieval(P, n, seed, subset_k, times_ms)
        ph["retrieval_wall"] = time.perf_counter() - tp
        tp = time.perf_counter()
        result["names"] = name_variants(S)
        ph["name_variants"] = time.perf_counter() - tp
    finally:
        tp = time.perf_counter()
        S._reset_backend()
        ph["close"] = time.perf_counter() - tp
    tp = time.perf_counter()
    after = snapshot(folder)
    ph["guard"] += time.perf_counter() - tp
    assert_unchanged(before, after)
    cache_written = exempt_changes(before, after)
    result["timing"] = {"searches": len(times_ms),
                        "search_ms_median": round(statistics.median(times_ms), 1) if times_ms else 0.0,
                        "search_ms_p90": round(_percentile(times_ms, 0.9), 1),
                        "run_seconds": round(time.perf_counter() - t0, 1),
                        "peak_memory_mb": _peak_mb()}
    total = time.perf_counter() - t0
    searches_s = sum(times_ms) / 1000.0
    phases = {
        "phase_setup_open_s": ph.get("setup_open", 0.0),
        "phase_settle_s": ph.get("settle", 0.0),
        "phase_idf_s": ph.get("idf", 0.0),
        "phase_family_reads_s": ph.get("family_reads", 0.0),
        "phase_warm_up_models_s": ph.get("warm_up_models", 0.0),
        "phase_size_counts_s": ph.get("size_counts", 0.0),
        "phase_searches_s": searches_s,
        "phase_sampling_and_scoring_s": max(0.0, ph.get("retrieval_wall", 0.0) - searches_s),
        "phase_name_variants_s": ph.get("name_variants", 0.0),
        "phase_close_s": ph.get("close", 0.0),
        "phase_guard_s": ph.get("guard", 0.0),
    }
    phases["phase_other_s"] = max(0.0, total - sum(phases.values()))
    result["timing"].update({k: round(v, 2) for k, v in phases.items()})

    result["project_unchanged"] = True
    result["files_checked"] = len(before)
    result["engine_cache_files_written"] = cache_written
    if settle_first:
        result["settle_files_changed"] = settled
    return scrub(result)


def _peak_mb() -> int:
    if resource is None:
        return 0
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(r / (1024 * 1024)) if sys.platform == "darwin" else int(r / 1024)


# ── a short printed table (numbers and labels only) ─────────────────────────────────────────────

def render(res: Dict[str, Any]) -> str:
    scrub(res)
    L: List[str] = []
    sz = res["size"]
    L.append("size   documents %d  passages %d  entities %d  relationships %d  tables %d  (%s)"
             % (sz["documents"], sz["passages"], sz["entities"], sz["relationships"], sz["tables"],
                sz["size_band"]))

    def row(label: str, a: Dict[str, Any]) -> str:
        p, t = a["passage_query"], a["title_query"]
        return ("%-18s %5d  %5.2f %5.2f %5.2f  %5.2f %5.2f %5.2f  %5.2f %5.2f  %5.2f   %5d  %5.2f %5.2f %5.2f  %5.2f %5.2f %5.2f"
                % (label, a["n_passages"], p["doc_top1"], p["doc_top5"], p["doc_top10"],
                   p["family_top1"], p["family_top5"], p["family_top10"],
                   p["passage_top5"], p["passage_top10"], p["not_first_sibling_share"],
                   a["n_titles"], t["doc_top1"], t["doc_top5"], t["doc_top10"],
                   t["family_top1"], t["family_top5"], t["family_top10"]))
    L.append("%-18s %5s  %5s %5s %5s  %5s %5s %5s  %5s %5s  %5s   %5s  %5s %5s %5s  %5s %5s %5s"
             % ("passage query", "n", "d@1", "d@5", "d@10", "f@1", "f@5", "f@10", "p@5",
                "p@10", "sib", "n", "d@1", "d@5", "d@10", "f@1", "f@5", "f@10"))
    ret = res["retrieval"]
    L.append(row("all", ret["all"]))
    for k, a in ret["by_kind"].items():
        L.append(row(k, a))
    for k, a in ret["by_length"].items():
        L.append(row(k, a))
    for k, a in ret.get("by_family_size", {}).items():
        L.append(row(k, a))
    for qt in ("passage_query", "title_query"):
        q = ret["all"][qt]
        L.append("%s  distinct documents %.2f  distinct families %.2f  sibling-first is latest %.2f"
                 % (qt, q["mean_distinct_documents"], q["mean_distinct_families"],
                    q["sibling_first_latest_share"]))
    if "subset_first_k_documents" in ret:
        L.append(row("first_k_documents", ret["subset_first_k_documents"]))
    nm = res["names"]["all_sources"]
    L.append("names  strings %d  strict groups %d (%.2f collapsed)  loose groups %d (%.2f collapsed)"
             "  gap %d groups"
             % (nm["strings"], nm["strict_groups"], nm["strict_collapsed_share"],
                nm["loose_groups"], nm["loose_collapsed_share"], nm["ambiguous_groups_gap"]))
    tm = res["timing"]
    L.append("timing search median %.1f ms  p90 %.1f ms  (%d searches)  run %.1f s  peak %d MB"
             % (tm["search_ms_median"], tm["search_ms_p90"], tm["searches"], tm["run_seconds"],
                tm["peak_memory_mb"]))
    L.append("phases (s) " + "  ".join("%s %.1f" % (k[6:-2], v) for k, v in tm.items()
                                    if k.startswith("phase_")))
    L.append("project unchanged: %s (%d files checked; the engine wrote %d disposable cache files)"
             % (res["project_unchanged"], res["files_checked"], res["engine_cache_files_written"]))
    return "\n".join(L)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Content-free retrieval and name-variant check "
                                 "(numbers only). Run it on a private COPY of a project.")
    ap.add_argument("--project", help="the project's name (sets CANONGRAPH_PROFILE); omit when "
                    "CANONGRAPH_PROFILE or CG_DATA_DIR with CG_TOPOLOGY is set")
    ap.add_argument("--out", required=True, help="where to write the JSON: a file OUTSIDE the project")
    ap.add_argument("--n", type=int, default=DEFAULT_N, help="passages to sample (default 300)")
    ap.add_argument("--subset", type=int, default=0, help="also repeat A over the first K documents")
    ap.add_argument("--settle", action="store_true", help="open and close the project once BEFORE the "
                    "guarded run (a copy last closed uncleanly changes on its first open); the number "
                    "of files that changed is reported")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a = ap.parse_args(argv)
    if a.project:
        os.environ["CANONGRAPH_PROFILE"] = a.project
    if not (os.environ.get("CANONGRAPH_PROFILE") or
            (os.environ.get("CG_DATA_DIR") and os.environ.get("CG_TOPOLOGY"))):
        print("name the project: --project NAME (with CANONGRAPH_HOME set), or set "
              "CANONGRAPH_PROFILE", file=sys.stderr)
        return 2
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    try:
        res = run_check(a.n, a.seed, a.subset, a.out, settle_first=a.settle)
    except ProjectChanged as e:
        print("STOP: " + str(e), file=sys.stderr)
        return 3
    except ScrubError as e:
        print("STOP: the output held a value that is not allowed (" + str(e) + "); nothing written",
              file=sys.stderr)
        return 4
    except ValueError as e:
        print("STOP: " + str(e), file=sys.stderr)
        return 2
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(res, indent=2, sort_keys=True) + "\n")
    print(render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
