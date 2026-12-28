"""Document diversity for `search`: one long document must not crowd out every other one.

WHAT WAS WRONG. Each text arm returned its top `pool` CHUNKS, so a document split into many chunks
(a CRM export rendered as 20 row-blocks, a long report) could fill the vector arm's whole pool and
most of the keyword arm's. The fused pool then held one or two documents, the reranker could only
order those, and the answer was ten passages from the same file. On the fictional deal-flow corpus
that was the single largest failure bucket: 24 of the 33 question misses (of 60) had seven or more
of their top 10 passages from one 20-chunk CSV, while the gold notes, emails and teasers sat at
rank 20-50 in each arm. Measured with the defaults below: recall@10 .417 -> .633, MRR .289 -> .400;
known-item probes and the small office corpus unchanged.

THE FIX has two halves, both document-level and both cheap:

  * `cap_per_doc` at the ARM: read each arm deeper (`depth` x pool) and keep at most `arm_cap`
    chunks per document before cutting to the pool, so the pool holds many documents. The pool
    size — and therefore the reranker's cost — is unchanged.
  * `spread` at the ANSWER: after every ranking signal has run, a document's passages beyond
    `out_cap` move behind the other documents' passages (never dropped — a memory with one
    document still gets all of its passages).

Both are knobs (CG_SEARCH_ARM_DOC_CAP, CG_SEARCH_ARM_DEPTH, CG_SEARCH_DOC_CAP; 0 = off).

FAMILIES (r1). Versions of one file are one document family (canongraph/families/). Using only the
family map the document layer already cached (never computed on the request path; a missing or
behind map = today's behaviour), `search` does ONE thing by default:

  * CG_SEARCH_FAMILY_SAME_TEXT (1 = on, the default): among passages of one family with EQUAL text
    (whitespace collapsed, case-folded, nothing else: a sign, currency mark or separator makes a
    different passage), the current version's copy takes the place of the group's best-ranked member
    and the older versions' copies move to the end. The reply keeps its length, and at every prefix
    length the first k rows hold the same texts as before (a text may now come from the current
    version), so a consumer that asks for more and keeps the first k loses nothing.

Two experimental knobs, OFF by default (0): CG_SEARCH_ARM_FAMILY_CAP (chunks per family in each arm's
pool; it changed which file fused first) and CG_SEARCH_FAMILY_CAP (a family's passages beyond the cap
wait behind others once two or more of its documents are listed; nothing protects them from a
consumer that cuts the list).

A question that names a version, a date, a period, a change or a comparison, or looks back
("originally", "v2", "as of March", "what changed") switches all of it off for that call.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

DEFAULT_ARM_CAP = 3        # chunks per document kept in each arm's pool
DEFAULT_ARM_DEPTH = 4      # read the arm this many times deeper than the pool before capping
DEFAULT_OUT_CAP = 3        # passages per document before the next document's turn
DEFAULT_ARM_FAMILY_CAP = 0   # OFF: any arm-level family step changed which file fused first (r1 round 2)
DEFAULT_FAMILY_CAP = 0       # OFF (experimental): the cap pushed passages out of consumers' first k (r1 round 4)
DEFAULT_SAME_TEXT = 1        # 1: the current version's copy of a passage first, older copies last


@dataclass(frozen=True)
class Settings:
    arm_cap: int
    arm_depth: int
    out_cap: int
    arm_family_cap: int = 0
    family_cap: int = 0
    same_text: int = 0

    @property
    def family_active(self) -> bool:
        return self.arm_family_cap > 0 or self.family_cap > 0 or self.same_text > 0


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        v = int(raw)
    except ValueError:
        return default
    return v if v >= 0 else default


def settings() -> Settings:
    return Settings(arm_cap=_int_env("CG_SEARCH_ARM_DOC_CAP", DEFAULT_ARM_CAP),
                    arm_depth=max(1, _int_env("CG_SEARCH_ARM_DEPTH", DEFAULT_ARM_DEPTH)),
                    out_cap=_int_env("CG_SEARCH_DOC_CAP", DEFAULT_OUT_CAP),
                    arm_family_cap=_int_env("CG_SEARCH_ARM_FAMILY_CAP", DEFAULT_ARM_FAMILY_CAP),
                    family_cap=_int_env("CG_SEARCH_FAMILY_CAP", DEFAULT_FAMILY_CAP),
                    same_text=min(1, _int_env("CG_SEARCH_FAMILY_SAME_TEXT", DEFAULT_SAME_TEXT)))


def _default_doc(r: Dict) -> Optional[str]:
    return r.get("doc_id") or r.get("source") or r.get("chunk_id")


def cap_per_doc(rows: List[Dict], cap: int, limit: int,
                doc_of: Optional[Callable[[Dict], Optional[str]]] = None,
                family_of: Optional[FamilyOf] = None, family_cap: int = 0) -> List[Dict]:
    """The first `limit` rows of `rows` (ranked best-first) keeping at most `cap` per document
    and, for documents in a family (`family_of`), at most `family_cap` per family.
    Order is preserved. `cap` <= 0 and `family_cap` <= 0 is off: the plain first `limit` rows."""
    if family_of is None or family_cap <= 0:
        family_of = None
        if cap <= 0:
            return rows[:limit]
    doc_of = doc_of or _default_doc
    seen: Dict[str, int] = {}
    seen_f: Dict[str, int] = {}
    waiting: List[Tuple[Dict, str]] = []
    out = []
    for r in rows:
        d = doc_of(r) or ""
        if cap > 0 and seen.get(d, 0) >= cap:
            continue
        if family_of is not None:
            f = family_of(r)
            if f is not None:
                if seen_f.get(f[0], 0) >= family_cap:
                    waiting.append((r, d))
                    continue
                seen_f[f[0]] = seen_f.get(f[0], 0) + 1
        seen[d] = seen.get(d, 0) + 1
        out.append(r)
        if len(out) >= limit:
            break
    # a family's rows past its cap wait: they fill the pool only when other documents leave room
    # (a project of one family still gets its passages). The per-document cap still applies.
    for r, d in waiting:
        if len(out) >= limit:
            break
        if cap > 0 and seen.get(d, 0) >= cap:
            continue
        seen[d] = seen.get(d, 0) + 1
        out.append(r)
    return out


def spread(rows: List[Dict], cap: int,
           doc_of: Optional[Callable[[Dict], Optional[str]]] = None) -> List[Dict]:
    """Stable re-order: each document's first `cap` passages keep their place relative to the
    others; its passages beyond `cap` move after everything else (in their original order).
    Nothing is dropped. `cap` <= 0 is off."""
    if cap <= 0 or len(rows) <= cap:
        return rows
    doc_of = doc_of or _default_doc
    seen: Dict[str, int] = {}
    head, tail = [], []
    for r in rows:
        d = doc_of(r) or ""
        seen[d] = seen.get(d, 0) + 1
        (head if seen[d] <= cap else tail).append(r)
    return head + tail


# ── families (r1) ────────────────────────────────────────────────────────────────────────────

# family_of(row) -> (family_id, is_current_version) for a document in a family of two or more,
# else None (a document in no family is a family of one).
FamilyOf = Callable[[Dict], Optional[Tuple[str, bool]]]

WORK = {"lookups": 0, "normalised": 0}     # what a call did, for the cost test (never timed)


def family_lookup(store) -> Optional[Callable[[Optional[str]], Optional[Tuple[str, bool]]]]:
    """doc_id -> (family_id, is_current) from the document layer's CACHED state, or None.
    Never builds anything: the layer must already be cached for the log's current signature
    (a missing or behind map returns None and the caller behaves exactly as without families)."""
    try:
        from .doclayer import fold as L
        if not L.enabled():
            return None
        hit = getattr(store, "_doclayer_cache", None)
        if hit is None:
            return None
        sig = L._sig(store)
        if hit[0] != sig or sig[0] == -1:
            return None
        nodes = (hit[1] or {}).get("nodes") or {}
    except Exception:  # noqa: BLE001 - decorates ranking only
        return None
    if not nodes:
        return None
    # a project with no family at all behaves exactly as without this feature: one scan per cached
    # map (remembered beside it), not per search
    flag = getattr(store, "_r1_has_families", None)
    if flag is None or flag[0] is not nodes:
        flag = (nodes, any(int(n.get("version_count") or 1) >= 2 and n.get("family_id")
                           for n in nodes.values()))
        try:
            store._r1_has_families = flag
        except Exception:  # noqa: BLE001
            pass
    if not flag[1]:
        return None

    def lookup(doc_id: Optional[str]) -> Optional[Tuple[str, bool]]:
        WORK["lookups"] += 1
        n = nodes.get(doc_id) if doc_id else None
        if not n or not n.get("family_id") or int(n.get("version_count") or 1) < 2:
            return None
        return n["family_id"], bool(n.get("latest"))
    return lookup


_LOOK_BACK = re.compile(
    r"\b(?:before|after|prior\s+to|earlier|older|oldest|old|initial(?:ly)?|first\s+draft|"
    r"as\s+originally|at\s+signing|at\s+the\s+time\s+of|historical(?:ly)?|used\s+to|"
    r"amend\w*|until|pre|post|chang\w*|differ\w*|compar\w*|redline\w*|histor\w*|evol\w*|"
    r"versus|vs|over\s+time|last\s+time|back\s+then)\b|\b(?:pre|post)-\w+|"
    r"\b(?:was|were)\b[^.?!]{0,40}\bpreviously\b", re.IGNORECASE)
_MONTH = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"\b(?:in|of|during|since|from|until|by|for)\s+may\b", re.IGNORECASE)


def pins_a_version(query: str) -> bool:
    """Does the question name a version, a date or a period, or look back? Then the document layer
    and the recency rules decide which version leads, and the family measures stand aside. Missing a
    look-back question is the harmful direction, so the net is wide: being switched off too often
    only means today's behaviour."""
    from .doclayer import rank as R
    from .docdates import rank as DR
    q = query or ""
    return bool(R.looks_back(q) or R._VERSION.search(q) or _LOOK_BACK.search(q)
                or _MONTH.search(q) or DR.query_is_dated(q))


_SPACE = re.compile(r"\s+")


def same_text_key(text: Optional[str]) -> str:
    """Two passages 'say the same thing' only when their text is EQUAL after collapsing runs of
    whitespace and case-folding. Every other character counts (signs, brackets, currency marks,
    decimal and thousands separators, percent, punctuation): a different figure is not a copy."""
    WORK["normalised"] += 1
    return _SPACE.sub(" ", (text or "").strip()).casefold()


def family_order(rows: List[Dict], cap: int, family_of: FamilyOf, same_text: bool = False,
                 doc_of: Optional[Callable[[Dict], Optional[str]]] = None) -> List[Dict]:
    """Stable family-aware re-order of `rows` (ranked best-first). Nothing is dropped, and the list
    keeps its length.

    * same_text (the default step): among passages of ONE family with EQUAL text (`same_text_key`),
      the current version's copy takes the place of the group's best-ranked member and the older
      versions' copies move to the very end. So at every prefix length k the first k rows hold the
      same texts as before, a text possibly coming from the current version instead of an older one,
      and the list is never longer or shorter. A group with no current-version copy is left alone.
    * cap > 0 (experimental, off by default): once the copy step has run, when TWO OR MORE different
      documents of a family remain in the list, the family's passages beyond `cap` move behind the
      other passages (before the older copies). Nothing protects them from a consumer that cuts the
      list; that is why it is off.
    Returns `rows` itself when nothing moves."""
    if (cap <= 0 and not same_text) or len(rows) < 2:
        return rows
    doc_of = doc_of or _default_doc
    info = [family_of(r) for r in rows]
    old_idx: set = set()
    lead_of: Dict[int, int] = {}          # index of a group's first member -> index of its current copy
    skip: set = set()                     # a current copy already placed at the first member's place
    if same_text:
        by: Dict[Tuple[str, str], List[int]] = {}
        for i, r in enumerate(rows):
            if info[i] is not None:
                by.setdefault((info[i][0], same_text_key(r.get("text"))), []).append(i)
        for idx in by.values():
            curs = [i for i in idx if info[i][1]]
            olds = [i for i in idx if not info[i][1]]
            if curs and olds:
                old_idx.update(olds)
                if not info[idx[0]][1]:
                    lead_of[idx[0]] = curs[0]
                    skip.add(curs[0])
    head: List[Dict] = []
    old: List[Dict] = []
    for i, r in enumerate(rows):
        if i in old_idx:
            old.append(r)
            if i in lead_of:
                head.append(rows[lead_of[i]])
        elif i not in skip:
            head.append(r)
    inside, beyond = head, []
    if cap > 0:
        ds: Dict[str, set] = {}
        for i, r in enumerate(head):
            f = family_of(r)
            if f is not None:
                ds.setdefault(f[0], set()).add(doc_of(r) or "")
        capped = {f for f, s in ds.items() if len(s) >= 2}
        if capped:
            inside, seen = [], {}
            for r in head:
                f = family_of(r)
                if f is None or f[0] not in capped:
                    inside.append(r)
                    continue
                seen[f[0]] = seen.get(f[0], 0) + 1
                (inside if seen[f[0]] <= cap else beyond).append(r)
    out = inside + beyond + old
    return rows if all(a is b for a, b in zip(out, rows)) else out
