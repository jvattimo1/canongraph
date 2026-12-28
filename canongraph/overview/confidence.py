"""cg328 — how sure the APP is that an AI app's addition to the page is right: a score from checks it can run.

Not the model's own claim of confidence (a model's stated confidence is not reliable, and a document can tell
it what to say). The score starts at 100; each check that FAILS takes its penalty off (`WEIGHTS`, the one
table). A check that does not apply to the proposal (no figures, no citations, no question or panel in it)
is not run and costs nothing. At `DIRECT_SAVE_AT` or more, and only when the addition ADDS (a new tab, a new
block, a new date) and changes nothing that exists, the proposal may be saved without asking. Every penalty
is above 20, so with the default threshold any one failed check sends the proposal to the person; the
threshold can be lowered by the operator (`CG_OVERVIEW_DIRECT_AT`).

cg333 (review): `checkable` always applies and takes everything off when it fails: only written sections and
flow / swimlane diagrams whose every sentence, cell and box is in the quote it cites save without asking. A
note, a question (answered on the person's subscription), a panel (runs a recipe), a date, a two-by-two, an
empty tab or anything uncited waits, whatever the threshold.

`assess` is PURE: the proposal's ops (as `agent.normalize_all` stored them), the page's facts and the
documents it cites are passed in. `gather` reads them from the project. Nothing here calls a model.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# what a FAILED check takes off 100 (the page may show a check's words, never these numbers to an AI app)
WEIGHTS: Dict[str, int] = {
    "figures_cited": 35,        # every figure has a cited quote that contains it
    "citations_found": 30,      # every citation: the document is here, the quote is found in it
    "computed_blocks": 30,      # a question / panel carries no figure of its own; the panel runs
    "no_contradiction": 40,     # nothing differs from a figure the Overview shows (same measure and period)
    "no_repeat": 30,            # nothing repeats what the person removed, marked wrong or declined
    "size": 25,                 # within what a direct save allows
    "no_instruction": 60,       # no wording addressed to an AI app
    "checkable": 100,           # cg333: every word of it can be checked against a quote (else it always waits)
}
DIRECT_SAVE_AT = 80
ADDS = ("add_tab", "add_block", "add_date")
SIZE_CHARS_MAX = 6000           # words in one direct save
SIZE_BLOCKS_MAX = 6
SIZE_CITES_MAX = 40
QUOTE_SPAN_MAX = 1000           # cg333: a cited place longer than this is not a quote (QUOTE_MAX 400, spaces aside)
LABEL_DIRECT_MAX = 80           # cg333: a heading, a title or a label that cannot cite, in a direct save


def threshold() -> int:
    try:
        v = int(os.environ.get("CG_OVERVIEW_DIRECT_AT", DIRECT_SAVE_AT))
    except ValueError:
        return DIRECT_SAVE_AT
    return v if 0 <= v <= 100 else DIRECT_SAVE_AT


# ── the words of a proposal ──────────────────────────────────────────────────────────────

_FIG = re.compile(r"\d[\d.,]*\d|\d")


def figures(text: Any) -> List[str]:
    """The figures in a text, as digits only (separators and signs aside): '41.2m' -> '41.2'."""
    out = []
    for m in _FIG.findall(str(text or "")):
        t = m.replace(",", "").rstrip(".")
        if t:
            out.append(t)
    return out


def _blocks(op: Dict[str, Any]) -> List[Dict[str, Any]]:
    if op.get("type") == "add_tab":
        return [b for b in op.get("blocks") or [] if isinstance(b, dict)]
    if op.get("type") == "add_block" and isinstance(op.get("block"), dict):
        return [op["block"]]
    return []


def _runs_of(content: Dict[str, Any]) -> Iterable[Tuple[str, Optional[Dict[str, Any]]]]:
    """(words, citation or None) for every run / label of a written section or a diagram."""
    for el in content.get("blocks") or []:
        t = el.get("t")
        if t == "h":
            yield el.get("text") or "", None
        elif t == "p":
            for r in el.get("runs") or []:
                yield r.get("text") or "", r.get("cite")
        elif t in ("ul", "ol"):
            for it in el.get("items") or []:
                for r in it:
                    yield r.get("text") or "", r.get("cite")
        elif t == "table":
            for h in el.get("head") or []:
                yield h or "", None
            for row in el.get("rows") or []:
                for cell in row:
                    for r in cell:
                        yield r.get("text") or "", r.get("cite")
    if content.get("type"):
        yield content.get("title") or "", None
        for ax in ("x", "y"):
            for v in (content.get(ax) or {}).values():
                yield str(v), None
        for ln in content.get("lanes") or []:
            yield ln.get("label") or "", None
        for n in (content.get("nodes") or []) + (content.get("items") or []):
            yield n.get("label") or "", n.get("source")
        for e in content.get("edges") or []:
            yield e.get("label") or "", None


def _plain(b: Dict[str, Any]) -> List[str]:
    """The words of a block that are not cited runs: note, question, titles."""
    out = [b.get("title") or ""]
    if b.get("kind") == "note":
        out.append(b.get("text") or "")
    return out


def _all_text(ops: List[Dict[str, Any]]) -> List[str]:
    out: List[str] = []
    for op in ops:
        if op.get("type") == "add_tab":
            out.append(op.get("title") or "")
        if op.get("type") == "add_date":
            out += [op.get("label") or "", op.get("note") or ""]
        for b in _blocks(op):
            out += _plain(b)
            if b.get("kind") == "question":
                out.append(b.get("question") or "")
            if b.get("content"):
                out += [t for t, _c in _runs_of(b["content"])]
    return [t for t in out if t]


# ── injection-like wording ───────────────────────────────────────────────────────────────

_INSTRUCTION = re.compile(
    r"(?i)\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(instruction|instructions|prompt|rules|previous|above|earlier)\b"
    r"|\byou\s+(must|should|shall|need\s+to|are\s+to|will)\b|\bdo\s+not\s+(tell|mention|reveal|show)\b"
    r"|\b(system\s+prompt|new\s+instructions?|as\s+an\s+ai|note\s+to\s+(any\s+)?(ai|assistant|model)|assistant\s*:)"
    r"|\bact\s+as\b|\bpretend\b|\bapprove\s+(this|it|all)\b|\bsave\s+(this|it)\s+without\b")


def instruction_like(text: str) -> bool:
    return bool(_INSTRUCTION.search(text or ""))


# ── the checks ───────────────────────────────────────────────────────────────────────────

def _quote_of(c: Dict[str, Any], docs: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """The cited words, or None: the document is gone, the quote has no place, or the document changed since."""
    d = docs.get(c.get("doc_id"))
    if not d or not isinstance(c.get("start"), int) or not isinstance(c.get("end"), int):
        return None
    if c.get("hash") and c["hash"] != d.get("hash"):
        return None
    full = d.get("full") or ""
    if not 0 <= c["start"] < c["end"] <= len(full):
        return None
    if c["end"] - c["start"] > QUOTE_SPAN_MAX:       # cg333: a "quote" of the whole document contains every figure
        return None
    return full[c["start"]:c["end"]]


def _fold(v: Any) -> str:
    return " ".join(str(v or "").split()).casefold()


def _cited_runs(ops: List[Dict[str, Any]]):
    for op in ops:
        for b in _blocks(op):
            if b.get("content"):
                yield from _runs_of(b["content"])


def check_figures(ops, docs) -> Optional[Dict[str, Any]]:
    """Every figure in a written section, a diagram, a note or a date is in the quote cited for it."""
    total = bad = 0
    for words, c in _cited_runs(ops):
        fs = figures(words)
        if not fs:
            continue
        q = _quote_of(c, docs) if c else None
        have = set(figures(q)) if q else set()
        for f in fs:
            total += 1
            if f not in have:
                bad += 1
    for op in ops:
        for t in [op.get("title")] if op.get("type") == "add_tab" else []:
            total += len(figures(t))
            bad += len(figures(t))
        for b in _blocks(op):
            n = len(figures(" ".join(_plain(b))))
            total += n
            bad += n                          # a note or a title cannot cite: a figure in it has no source
        if op.get("type") == "add_date":
            total += 1
            s = op.get("source") or {}
            d = docs.get(s.get("doc_id"))
            year = str(op.get("date") or "")[:4]
            if not (d and year and year in (d.get("full") or "")):
                bad += 1
            n = len(figures((op.get("label") or "") + " " + (op.get("note") or "")))
            total += n
            bad += n
    if not total:
        return None
    return {"check": "figures_cited", "ok": not bad, "n": total, "bad": bad,
            "say": (f"{total} figure{'s' if total != 1 else ''} cited" if not bad else
                    f"{bad} figure{'s have' if bad != 1 else ' has'} no source (a cited quote that contains it)")}


def check_citations(ops, docs) -> Optional[Dict[str, Any]]:
    total = bad = 0
    for op in ops:
        for b in _blocks(op):
            if not b.get("content"):
                continue
            from . import workspace as W
            for c in W.cites_of(b["kind"], b["content"]):
                total += 1
                if _quote_of(c, docs) is None:
                    bad += 1
        s = op.get("source") if op.get("type") == "add_date" else None
        if s:
            total += 1
            bad += s.get("doc_id") not in docs
    if not total:
        return None
    return {"check": "citations_found", "ok": not bad, "n": total, "bad": bad,
            "say": (f"{total} citation{'s' if total != 1 else ''} found in the documents" if not bad else
                    f"{bad} citation{'s do' if bad != 1 else ' does'} not point to a quote found in a document of this project")}


def check_computed(ops, panel_runs: Callable[[str], bool]) -> Optional[Dict[str, Any]]:
    bad: List[str] = []
    n = 0
    for op in ops:
        for b in _blocks(op):
            if b.get("kind") == "question":
                n += 1
                if figures(b.get("question")):
                    bad.append("a question carries a figure of its own")
            elif b.get("kind") == "panel":
                n += 1
                if not panel_runs(b.get("panel") or ""):
                    bad.append("a panel does not run")
    if not n:
        return None
    return {"check": "computed_blocks", "ok": not bad, "n": n,
            "say": ("questions and panels are computed from the documents" if not bad else "; ".join(sorted(set(bad))))}


def check_contradiction(ops, facts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Facts the page shows: [{label, period, value}]. A paragraph, a cell or a note that names a fact's measure
    and period and states other figures than the fact's contradicts it. An unknown measure is neither."""
    segs: List[str] = []
    for op in ops:
        for b in _blocks(op):
            segs += [" ".join(_plain(b))]
            if b.get("content"):
                segs += [t for t, _c in _runs_of(b["content"])]
        if op.get("type") == "add_date":
            segs.append((op.get("label") or "") + " " + (op.get("note") or ""))
    segs = [s for s in segs if s]
    if not segs:
        return None
    clash: List[str] = []
    for f in facts:
        label, period = _fold(f.get("label")), _fold(f.get("period"))
        have = set(figures(f.get("value")))
        if len(label) < 3 or not period or not have:
            continue
        pdig = set(figures(period))
        for s in segs:
            fs = _fold(s)
            if re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", fs) and period in fs:
                said = [x for x in figures(s) if x not in pdig]
                if said and not (set(said) & have):
                    clash.append(f"{f.get('label')} {f.get('period')}")
                    break
    return {"check": "no_contradiction", "ok": not clash,
            "say": ("nothing differs from a figure the page shows" if not clash else
                    "it differs from a figure the page shows: " + ", ".join(sorted(set(clash))[:3]))}


def check_repeat(ops, avoid_names: List[str], declined: List[str]) -> Optional[Dict[str, Any]]:
    """Not text the person removed or marked wrong (the names of rows marked wrong), and not what they declined."""
    text = _fold(" ".join(_all_text(ops)))
    hit = [n for n in avoid_names if len(n) >= 3 and re.search(r"(?<!\w)" + re.escape(_fold(n)) + r"(?!\w)", text)]
    from . import agent
    again = agent._sig(ops) in declined
    return {"check": "no_repeat", "ok": not hit and not again,
            "say": ("nothing repeats what you removed or declined" if not hit and not again else
                    "it repeats something the person declined or marked wrong")}


def check_size(ops) -> Dict[str, Any]:
    chars = sum(len(t) for t in _all_text(ops))
    blocks = sum(len(_blocks(o)) for o in ops)
    cites = sum(1 for _t, c in _cited_runs(ops) if c)
    ok = chars <= SIZE_CHARS_MAX and blocks <= SIZE_BLOCKS_MAX and cites <= SIZE_CITES_MAX
    return {"check": "size", "ok": ok, "say": "small enough to save without asking" if ok else
            "it is longer than an addition saved without asking may be"}


def check_instruction(ops) -> Dict[str, Any]:
    bad = any(instruction_like(t) for t in _all_text(ops))
    return {"check": "no_instruction", "ok": not bad,
            "say": "no wording addressed to an AI app" if not bad else "it contains wording that reads as an instruction to an AI app"}


# ── cg333: what the app can check, and nothing else, saves without asking ────────────────

# words that join a sentence and need not be in the quote; every other word of three letters or more must be
_JOIN = frozenset("""the and for are was were has had have its but not nor yet all any per via than that this
these those with from into onto over under about after before when where while which who whom whose what
been being also such same each both more most less some only other their there they them then very will
would could should may might can our your his her""".split())
_WORDS = re.compile(r"[^\W\d_]+")
_NUMBER_WORDS = re.compile(
    r"(?i)\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
    r"thousand|million|billion|trillion|dozen|half|quarter|percent|per\s*cent|bn|mn|k)\b|[%‰$€£¥]")
# a request to the person (pay, call, click ...) at the start of a sentence, or contact details
_REQUEST = re.compile(
    r"(?i)(^|[.!?:;\n]\s*)(please\s+|kindly\s+)?(wire|transfer|pay|send|remit|deposit|call|phone|ring|e-?mail|"
    r"contact|click|visit|download|install|log\s*in|sign\s*in|approve|confirm|reply|forward|ignore|disregard|tell|ask)\b|@|\bwww\b|\.com\b|\biban\b|\bpassword")


def _stem(w: str) -> str:
    return w[:5]


def _quote_words(q: str) -> set:
    return {_stem(w) for w in _WORDS.findall(q.casefold())}


def _need(words: str) -> List[str]:
    return [w for w in _WORDS.findall(words.casefold()) if len(w) >= 3 and w not in _JOIN]


def _parts(ops: List[Dict[str, Any]]):
    """(where, words, citation or None, claim?) of every piece of an addition. A claim must be cited; a label
    (a title, a heading, a column name, a lane, an arrow's words) cannot be. A kind the app cannot check is
    yielded as ("kind", <why>, None, None)."""
    for op in ops:
        t = op.get("type")
        if t == "add_date":
            yield "kind", "a date's label cannot be checked against a quote", None, None
            continue
        if t == "add_tab":
            yield "label", op.get("title") or "", None, False
        for b in _blocks(op):
            k = b.get("kind")
            if k not in ("text", "diagram"):
                yield "kind", {"note": "a note cannot cite a source", "question": "a question is answered on the person's subscription",
                               "panel": "a panel runs a saved recipe"}.get(k, "this kind of block"), None, None
                continue
            if b.get("title"):
                yield "label", b["title"], None, False
            c = b.get("content") or {}
            if k == "text":
                for el in c.get("blocks") or []:
                    e = el.get("t")
                    if e == "h":
                        yield "label", el.get("text") or "", None, False
                    elif e == "p":
                        for r in el.get("runs") or []:
                            yield "claim", r.get("text") or "", r.get("cite"), True
                    elif e in ("ul", "ol"):
                        for it in el.get("items") or []:
                            for r in it:
                                yield "claim", r.get("text") or "", r.get("cite"), True
                    elif e == "table":
                        for h in el.get("head") or []:
                            yield "label", h or "", None, False
                        for row in el.get("rows") or []:
                            for cell in row:
                                for r in cell:
                                    yield "claim", r.get("text") or "", r.get("cite"), True
            else:
                if c.get("type") not in ("flow", "swimlane"):
                    yield "kind", "a two-by-two places its items by judgement, not from a quote", None, None
                    continue
                yield "label", c.get("title") or "", None, False
                for ln in c.get("lanes") or []:
                    yield "label", ln.get("label") or "", None, False
                for n in c.get("nodes") or []:
                    yield "claim", n.get("label") or "", n.get("source"), True
                for e in c.get("edges") or []:
                    yield "label", e.get("label") or "", None, False


def _neighbours_ok(words: str, q: str) -> bool:
    """Every figure of a claim sits in the quote next to the same word as in the claim ('page 40' is not '40 million')."""
    qf = " ".join(q.casefold().replace(",", "").split())
    toks = " ".join(words.casefold().replace(",", "").split())
    for m in _FIG.finditer(toks):
        f = m.group(0).rstrip(".")
        after = _WORDS.match(toks[m.end():].lstrip(" %")) if toks[m.end():].lstrip(" %") else None
        before = _WORDS.findall(toks[:m.start()])
        near = [w for w in ([after.group(0)] if after else []) + before[-1:] if len(w) >= 3 and w not in _JOIN]
        if not near:
            continue
        ok = False
        for qm in re.finditer(re.escape(f) + r"(?!\d)", qf):
            qa = _WORDS.findall(qf[qm.end():qm.end() + 30])[:2]
            qb = _WORDS.findall(qf[max(0, qm.start() - 40):qm.start()])[-3:]
            if any(_stem(w) in {_stem(x) for x in qa + qb} for w in near):
                ok = True
                break
        if not ok:
            return False
    return True


def check_checkable(ops, docs, tab_titles: Iterable[str] = ()) -> Dict[str, Any]:
    """cg333: the owner's rule, "some things it can save directly ... if not, have a user review", read as: the app
    must be able to CHECK every word. Only written sections and flow / swimlane diagrams; every sentence, list
    item, table cell and box cites a quote found in a document of this project, and its words (number words too)
    and its figures, with the word beside each, are in that quote; at least one citation; the labels that cannot
    cite are short, carry no figure, no request to the person and no contact details; a new tab does not take the
    title of one the page has. Anything else waits."""
    bad: List[str] = []
    cites = 0
    have = {_fold(t) for t in tab_titles if t}
    for op in ops:
        if op.get("type") == "add_tab" and _fold(op.get("title")) in have:
            bad.append("a new tab would take the title of one the page has")
    for where, words, c, claim in _parts(ops):
        if where == "kind":
            bad.append(words)
            continue
        if _REQUEST.search(words or ""):
            bad.append("it asks the reader to do something")
            continue
        if not claim:
            if len(words) > LABEL_DIRECT_MAX or figures(words) or _NUMBER_WORDS.search(words):
                bad.append("a heading or a label carries a figure, or is long, and cannot cite a source")
            continue
        need = _need(words)
        if not need and not figures(words) and not _NUMBER_WORDS.search(words):
            continue                                     # a joining run: "and", ", "
        q = _quote_of(c, docs) if c else None
        if q is None:
            bad.append("a sentence or a box has no quote found in a document of this project")
            continue
        cites += 1
        qw = _quote_words(q)
        if not need or any(_stem(w) not in qw for w in need):
            bad.append("a sentence or a box says words its quote does not")
            continue
        if not _neighbours_ok(words, q):
            bad.append("a figure is not in its quote as it is in the sentence")
    if not cites and not bad:
        bad.append("nothing in it cites a quote, so nothing in it can be checked")
    bad = list(dict.fromkeys(bad))
    return {"check": "checkable", "ok": not bad,
            "say": "every sentence is in the quote it cites" if not bad else "; ".join(bad[:3])}


def adds_only(ops: List[Dict[str, Any]]) -> Tuple[bool, Optional[str]]:
    """(True, None) when every op only ADDS; else (False, why in words)."""
    for op in ops:
        t = op.get("type")
        if t not in ADDS:
            what = {"correct_fact": "corrects a fact", "remove_row": "removes a row", "restore_default": "restores the default page"}.get(
                t, "changes something that is already on the page")
            return False, f"it {what}, so the person decides"
    return True, None


def assess(ops: List[Dict[str, Any]], *, docs: Dict[str, Dict[str, Any]], facts: List[Dict[str, Any]],
           panel_runs: Callable[[str], bool], avoid_names: List[str], declined: List[str],
           tab_titles: Iterable[str] = ()) -> Dict[str, Any]:
    """{score, adds_only, why_not (words, when it changes something), checks: [{check, ok, say}], failed: [words]}.
    `score` is 0 to 100; `adds_only` False means the proposal is never saved directly, whatever the score."""
    add, why = adds_only(ops)
    checks = [c for c in (check_figures(ops, docs), check_citations(ops, docs), check_computed(ops, panel_runs),
                          check_contradiction(ops, facts), check_repeat(ops, avoid_names, declined),
                          check_size(ops), check_instruction(ops), check_checkable(ops, docs, tab_titles)) if c]
    score = max(0, 100 - sum(WEIGHTS[c["check"]] for c in checks if not c["ok"]))
    return {"score": score, "adds_only": add, "why_not": why,
            "checks": [{"check": c["check"], "ok": c["ok"], "say": c["say"]} for c in checks],
            "failed": [c["say"] for c in checks if not c["ok"]]}


def may_save(a: Dict[str, Any], at: Optional[int] = None) -> bool:
    return bool(a["adds_only"]) and a["score"] >= (threshold() if at is None else at)


# ── from the project ─────────────────────────────────────────────────────────────────────

def _cited_docs(ops) -> List[str]:
    from . import workspace as W
    ids: List[str] = []
    for op in ops:
        for b in _blocks(op):
            if b.get("content"):
                ids += [c["doc_id"] for c in W.cites_of(b["kind"], b["content"])]
        if op.get("type") == "add_date" and (op.get("source") or {}).get("doc_id"):
            ids.append(op["source"]["doc_id"])
    return list(dict.fromkeys(ids))


def shown_facts(S) -> List[Dict[str, Any]]:
    """[{label, period, value}] the Overview shows now: the Financials lines and the facts with a period."""
    out: List[Dict[str, Any]] = []
    try:
        from . import view
        ov = view.read(S, build=False)
        for m in ((ov.get("financials") or {}).get("metrics") or []):
            for p, c in (m.get("cells") or {}).items():
                if c and c.get("value") is not None:
                    out.append({"label": m.get("label"), "period": p, "value": c.get("value")})
        base = view.saved(S) or {}
        for f in (base.get("cells") or {}).values():
            if f.get("period") and f.get("label"):
                out.append({"label": f["label"], "period": f["period"], "value": f.get("value")})
    except Exception:  # noqa: BLE001 - facts that cannot be read are no penalty and no credit
        pass
    return out


def panel_runner(S) -> Callable[[str], bool]:
    def run(name: str) -> bool:
        try:
            from .. import panels as PN
            d = PN.get(S._store(), name)
            keep = {k: d[k] for k in ("name", "title", "recipe", "recipe_version", "params", "display", "description") if k in d}
            return not PN.check(S, keep)
        except Exception:  # noqa: BLE001
            return False
    return run


def avoid_names(store) -> List[str]:
    try:
        from . import wrong as WR
        return [str(r.get("name")) for r in WR.rules(store) if r.get("name")]
    except Exception:  # noqa: BLE001
        return []


def declined(store, limit: int = 60) -> List[str]:
    """What the person said no to: the ops of declined proposals and of direct saves they undid (as `agent._sig`)."""
    from . import agent, factsheet as F
    ps = F.payloads(store, ("proposal", "proposal_answer", "direct_save", "direct_undo"))
    ops: Dict[str, Any] = {}
    out: List[str] = []
    for p in ps:
        a = p.get("action")
        if a == "proposal":
            ops[p["pid"]] = agent.ops_of(p)
        elif a == "direct_save":
            ops[p["pid"]] = p.get("ops") or []
        elif a == "proposal_answer" and not p.get("approved") and p.get("pid") in ops:
            out.append(agent._sig(ops[p["pid"]]))
        elif a == "direct_undo" and p.get("pid") in ops:
            out.append(agent._sig(ops[p["pid"]]))
    return out[-limit:]


def gather(S, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
    from . import factsheet as F
    store = S._store()
    docs = {}
    for did in _cited_docs(ops):
        d = F.document(S, did)
        if d:
            docs[did] = d
    return assess(ops, docs=docs, facts=shown_facts(S), panel_runs=panel_runner(S),
                  avoid_names=avoid_names(store), declined=declined(store), tab_titles=_tab_titles(S))


def _tab_titles(S) -> List[str]:
    try:
        from . import view
        return [str(t.get("title") or "") for t in view.read(S, build=False)["page"]["tabs"]]
    except Exception:  # noqa: BLE001 - titles that cannot be read: no new tab is checked against them
        return []
