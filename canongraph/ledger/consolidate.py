"""Ledger consolidation — deterministic, model-free.

    plan(led)                 duplicates to merge — ONLY restatements: the same words in the same
                              order once articles and punctuation are set aside, with the same
                              figures and labels; lines that may contradict (the same statement with
                              different figures, or near-identical wording of opposite polarity);
                              near-identical lines that are not exact restatements are flagged
                              "may restate", never merged (cg65 C1); pairs whose merge a person
                              undid are never proposed again (cg65 I3)
    apply(ctx, plan)          append one `ledger_entry_closed` (how=merged) per duplicate, actor
                              "consolidation"; nothing is deleted, an undo takes a merge back
    flags(store, led, today)  derived warnings shown inline in the ledger (no events):
                              a cited document has a newer version than the one cited; a cited quote
                              is no longer in the document; documents arrived since an open
                              hypothesis or forecast was last touched; a forecast is past its date;
                              two lines may contradict
    run(ctx)                  plan + apply + the budget report (`canongraph ledger consolidate`,
                              the server's startup pass)

Determinism: candidates are compared in first-appearance order and the earliest line survives, so the
same ledger always yields the same plan; applying a plan and planning again yields nothing to merge.
The budget is kept by RENDERING (whole projects collapse to one summary line when the payload is
full) — consolidation never retires a line to make room, because a line silently dropped is the
drift this ledger exists to prevent; it reports how far over the line budget the ledger is.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import events as EV
from .fold import Ledger, current

NEAR = 0.85
MIN_TOKENS = 6
LINE_BUDGET = 200
_NUM = re.compile(r"[$€£]?\d[\d,]*(?:\.\d+)?%?(?:[kmb]\b)?", re.I)
_YEAR = re.compile(r"^(19|20)\d\d$")
FACT_TYPES = ("conclusion", "decision", "correction", "preference")


def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9$%][a-z0-9$%.,'-]*", (text or "").casefold())


def _words(text: str) -> List[str]:
    """The statement's words without its figures: two lines that say the same thing about different
    figures compare as the same statement (then the figures decide: merge or contradiction)."""
    return [t for t in _tokens(text) if not _NUM.fullmatch(t.rstrip(".,"))]


def _nums(text: str) -> List[str]:
    return sorted(n.rstrip(".,").replace(",", "").casefold() for n in _NUM.findall(text or ""))


def _is_figure(n: str) -> bool:
    """A measured value ($k, %, decimals, thousands, k/m/b) — not a label (unit 3, Q1, 2027)."""
    if _YEAR.match(n):
        return False
    return bool(re.search(r"[$€£%.kmb]", n)) or len(re.sub(r"\D", "", n)) >= 3


def _split(text: str) -> Tuple[List[str], List[str]]:
    ns = _nums(text)
    return [n for n in ns if _is_figure(n)], [n for n in ns if not _is_figure(n)]


def _jac(a: List[str], b: List[str]) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


# Set aside when comparing two lines for a MERGE: articles only. Nothing that can carry polarity,
# direction or comparison (not, no, never, without, more, less, than, to, from, by, before, after…)
# is ever dropped, and word ORDER is kept, so "A outperforms B" never equals "B outperforms A".
_ARTICLES = frozenset({"a", "an", "the"})
_NEG = frozenset({"not", "no", "never", "none", "nor", "neither", "without", "cannot", "won't",
                  "can't", "don't", "doesn't", "didn't", "isn't", "aren't", "wasn't", "weren't",
                  "shouldn't", "wouldn't", "couldn't", "hasn't", "haven't", "hadn't", "fails",
                  "failed", "unlikely", "against"})


def _seq(text: str) -> List[str]:
    """The statement as an ordered token sequence (figures out, articles out, edge punctuation off).
    Two lines merge only when these sequences are EQUAL."""
    out = []
    for t in _words(text):
        t = t.strip(".,'-")
        if t and t not in _ARTICLES:
            out.append(t)
    return out


def _negated(seq: List[str]) -> bool:
    return sum(1 for t in seq if t in _NEG or t.endswith("n't")) % 2 == 1


def plan(led: Ledger) -> Dict[str, Any]:
    act = sorted((e for e in led.active() if not (e["type"] == "hypothesis" and e["evidence"])),
                 key=lambda e: e["first_event"])
    merges: List[Tuple[str, str]] = []          # (duplicate, into)
    contra: List[Tuple[str, str]] = []
    maybe: List[Tuple[str, str]] = []           # near-identical, not merged: "may restate"
    opposite: List[Tuple[str, str]] = []        # near-identical, opposite polarity
    reordered: List[Tuple[str, str]] = []       # the same words in another order ("A beats B" / "B beats A")
    gone = set()
    blocked = getattr(led, "no_merge", set()) or set()
    for i, a in enumerate(act):
        if a["id"] in gone:
            continue
        ta = a["versions"][-1]["text"]
        sa = _seq(ta)
        wa = _words(ta)
        for b in act[i + 1:]:
            if b["id"] in gone or b["type"] != a["type"] or b.get("project") != a.get("project"):
                continue
            tb = b["versions"][-1]["text"]
            if a["type"] == "prediction" and (a["versions"][-1].get("p") != b["versions"][-1].get("p")
                                              or a["versions"][-1].get("by") != b["versions"][-1].get("by")
                                              or b.get("resolution") or a.get("resolution")):
                continue
            sb = _seq(tb)
            wb = _words(tb)
            fa, la = _split(ta)
            fb, lb = _split(tb)
            if sa and sa == sb:
                if fa == fb and la == lb:
                    if tuple(sorted((a["id"], b["id"]))) in blocked:
                        maybe.append((a["id"], b["id"]))      # a person kept both: say so, no merge
                        continue
                    merges.append((b["id"], a["id"]))
                    gone.add(b["id"])
                elif la == lb and fa and fb and a["type"] in FACT_TYPES:
                    # the same statement about the same things with different figures
                    contra.append((a["id"], b["id"]))
                continue
            if sa and sorted(sa) == sorted(sb) and fa == fb and la == lb:
                reordered.append((a["id"], b["id"]))
                continue
            if len(wa) >= MIN_TOKENS and len(wb) >= MIN_TOKENS and _jac(wa, wb) >= NEAR:
                if _negated(sa) != _negated(sb) and a["type"] in FACT_TYPES:
                    opposite.append((a["id"], b["id"]))
                elif fa != fb and la == lb and fa and fb and a["type"] in FACT_TYPES:
                    contra.append((a["id"], b["id"]))
                else:
                    maybe.append((a["id"], b["id"]))
    return {"merge": merges, "contradict": contra, "opposite": opposite, "reordered": reordered,
            "maybe_dup": maybe}


def apply(ctx, p: Dict[str, Any]) -> List[str]:
    from .service import _append
    done = []
    led = current(ctx.store)
    for dup, into in p.get("merge") or []:
        a, b = led.entries.get(dup), led.entries.get(into)
        if not a or not b or a["status"] != "active" or b["status"] != "active":
            continue                          # another writer closed one since the plan (Minor 1)
        _append(ctx, EV.CLOSED, {"entry_id": dup, "how": "merged", "into": into,
                                 "reason": f"restates [{into}]", "origin": "consolidation"})
        done.append(dup)
    return done


def _parse_by(by: Optional[str]) -> Optional[date]:
    s = str(by or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r"^(\d{4})[- ]?Q([1-4])$", s, re.I) or re.match(r"^Q([1-4])[- ]?(\d{4})$", s, re.I)
    if m:
        y, q = (int(m.group(1)), int(m.group(2))) if len(m.group(1)) == 4 else (int(m.group(2)), int(m.group(1)))
        end = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}[q]
        return date(y, *end)
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            nxt = date(y + (mo == 12), mo % 12 + 1, 1)
            return date.fromordinal(nxt.toordinal() - 1)
    m = re.match(r"^(\d{4})$", s)
    if m:
        return date(int(m.group(1)), 12, 31)
    return None


def _doc_state(store, doc_ids) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for d in sorted(set(doc_ids)):
        try:
            vs = store.document_versions(d)
        except Exception:  # noqa: BLE001
            vs = []
        doc = None
        try:
            doc = store.get_document(d)
        except Exception:  # noqa: BLE001
            doc = None
        out[d] = {"exists": doc is not None, "version": vs[-1]["document_version_id"] if vs else None,
                  "ordinal": vs[-1]["ordinal"] if vs else None, "text": (doc or {}).get("text") or ""}
    return out


def _arrivals(store, after: int) -> List[Tuple[int, str]]:
    try:
        rows = store.query("SELECT event_id, payload FROM event_log WHERE kind = %s AND event_id > %s "
                           "ORDER BY event_id", ("document_version_created", int(after)))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if p.get("doc_id") and not str(p["doc_id"]).startswith("notes/"):
            out.append((int(r["event_id"]), p["doc_id"]))
    return out


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


def flags(store, led: Ledger, today: Optional[date] = None,
          p: Optional[Dict[str, Any]] = None,
          mirror_text: Optional[Callable[[str], str]] = None) -> Dict[str, List[str]]:
    """`mirror_text(doc_id)` (optional) is the text the agent READ the document as (the cg63 mirror:
    sheet grids, call turns without stamps): a quote copied from it is still in the document even
    when the stored text spells it differently (cg65 Minor 10)."""
    today = today or date.today()
    alt: Dict[str, str] = {}

    def quoted(d: str, q: str, text: str) -> bool:
        if _squash(q) in _squash(text):
            return True
        if mirror_text is None:
            return False
        if d not in alt:
            try:
                alt[d] = _squash(mirror_text(d) or "")
            except Exception:  # noqa: BLE001
                alt[d] = ""
        return _squash(q) in alt[d]
    out: Dict[str, List[str]] = {}
    act = [e for e in led.active()]
    docs = [c["doc_id"] for e in act for c in e["versions"][-1]["cites"] if c.get("doc_id")]
    docs += [c["doc_id"] for e in act for x in e.get("evidence") or [] for c in x["cites"] if c.get("doc_id")]
    st = _doc_state(store, docs)

    def add(lid: str, msg: str) -> None:
        if msg not in out.setdefault(lid, []):
            out[lid].append(msg)
    for e in act:
        cites = list(e["versions"][-1]["cites"])
        for x in e.get("evidence") or []:
            cites += x["cites"]
        for c in cites:
            d = c.get("doc_id")
            if not d:
                continue
            s = st.get(d) or {}
            if not s.get("exists"):
                add(e["id"], f"{d} is no longer in the memory")
                continue
            if c.get("version") and s.get("version") and c["version"] != s["version"]:
                add(e["id"], f"{d} has a newer version (v{s['ordinal']}) than the one cited: re-check")
            if c.get("quote") and not quoted(d, c["quote"], s.get("text") or ""):
                add(e["id"], f"the quoted passage is no longer in {d}")
    waiting = [e for e in act if (e["type"] == "hypothesis" and e["hyp_status"] == "open")
               or (e["type"] == "prediction" and not e.get("resolution"))]
    if waiting:
        arr = _arrivals(store, min(e["last_event"] for e in waiting))
        for e in waiting:
            new = []
            for eid, d in arr:
                if eid > e["last_event"] and d not in new:
                    new.append(d)
            if new:
                add(e["id"], f"{len(new)} document(s) arrived since this was last updated: "
                             + ", ".join(new[:3]) + (" …" if len(new) > 3 else "")
                             + (" — weigh them as evidence" if e["type"] == "hypothesis"
                                else " — does one settle it?"))
    for e in act:
        if e["type"] == "prediction" and not e.get("resolution"):
            due = _parse_by(e["versions"][-1].get("by"))
            if due and due < today:
                add(e["id"], f"past its date ({due.isoformat()}): record the outcome (kind=outcome)")
    pl = p or plan(led)
    for a, b in pl.get("contradict", []):
        add(b, f"may contradict [{a}] (same statement, different figures): keep one, revise or drop the other")
    for a, b in pl.get("opposite", []):
        add(b, f"may contradict [{a}] (nearly the same words, opposite polarity): keep one, revise or drop the other")
    for a, b in pl.get("reordered", []):
        add(b, f"may contradict [{a}] (the same words in a different order): check which holds")
    for a, b in pl.get("maybe_dup", []):
        add(b, f"may restate [{a}]: if so, drop one (kind=drop); not merged automatically")
    return out


def run(ctx, today: Optional[date] = None) -> Dict[str, Any]:
    from .service import _locked
    with _locked(ctx):                       # plan and apply as one step (Minor 1)
        return _run(ctx, today)


def _run(ctx, today: Optional[date] = None) -> Dict[str, Any]:
    led = current(ctx.store)
    p = plan(led)
    merged = apply(ctx, p) if p["merge"] else []
    led = current(ctx.store) if merged else led
    in_force = len(led.active())
    return {"merged": merged,
            "contradictions": p["contradict"] + p["opposite"] + p["reordered"],
            "may_restate": p["maybe_dup"], "lines_in_force": in_force,
            "over_line_budget": max(0, in_force - LINE_BUDGET)}
