"""The ledger as text, under a hard budget. Deterministic: the same ledger, flags and date render the
same bytes (a stable, cache-friendly session prefix).

    render(led, ...)          the session-start ledger: how we work (lessons, preferences), calibration,
                              then each project, most recently active first, in full while it fits,
                              else one summary line per project; flags inline; what changed since
                              the last session; a two-line "how to write"
    render_project(led, p)    one project in full (paged by the cap)
    render_line(led, id)      one line with its whole history (versions, evidence, verdicts, outcome)
    render_history(events)    the log of ledger changes, newest first
    render_brief(led, cap)    the head that fits in an MCP server's instructions (a few thousand chars)

Budget: `CG_SLIM_LEDGER_CHARS` (default 8000 characters, about 2,000 tokens) and at most 200 lines.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import calibration as CAL
from .fold import Ledger

DEFAULT_CAP = 8000
MAX_LINES = 200
LINE_TEXT = 220

_SECTION_ORDER = (("decision", "Decisions"), ("conclusion", "Conclusions"),
                  ("preference", "Preferences"), ("correction", "Corrections"),
                  ("question", "Open questions"), ("hypothesis", "Hypotheses"),
                  ("prediction", "Predictions"))
WRITE_HELP = ('Write: remember(text, kind=conclusion|decision|preference|correction|question|lesson|'
              'hypothesis|prediction, cite="doc · locator" or "user", project=...). Revise or answer: '
              'about=<id>. Hypothesis evidence: kind=for|against, about=<h id>, cite=...; then '
              'kind=verdict, text="supported: why". Forecast: kind=prediction, p=0..1, by=<date>; '
              'later kind=outcome, about=<p id>, p=1|0, cite=.... kind=drop retires a line; kind=undo / '
              'kind=redo take a change back / restore it.')
MEMO_HINT = ("For a memo or summary: rest the recommendation on the supported hypotheses and their "
             "evidence, give the open forecasts with their probabilities, and name the open questions.")


def cap_chars() -> int:
    raw = os.getenv("CG_SLIM_LEDGER_CHARS")
    try:
        v = int(raw) if raw else DEFAULT_CAP
    except ValueError:
        v = DEFAULT_CAP
    return max(800, v)


def _flat(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _clip(s: str, n: int) -> str:
    s = _flat(s)
    if len(s) <= n:
        return s
    cut = s.rfind(" ", 0, n - 1)
    return s[:cut if cut > n * 0.6 else n - 1].rstrip() + "…"


def _day(at: Optional[str]) -> str:
    return str(at or "")[:10]


def cite_label(c: Dict[str, Any]) -> str:
    if c.get("user"):
        return f"user, {c.get('session') or 'a session'}"
    if c.get("doc_id"):
        return c["doc_id"] + (f" · {c['loc']}" if c.get("loc") else "")
    if c.get("session"):
        return f"session {c['session']}"
    return "?"


def _cites(cs: List[Dict[str, Any]], n: int = 2) -> str:
    labs: List[str] = []
    for c in cs:
        lab = cite_label(c)
        if lab not in labs:
            labs.append(lab)
    if not labs:
        return ""
    return "; ".join(labs[:n]) + (f"; +{len(labs) - n}" if len(labs) > n else "")


def _merged_cites(led: Ledger, e: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = list(e["versions"][-1]["cites"])
    for mid in e.get("merged_from") or []:
        m = led.entries.get(mid)
        if m:
            out += [c for c in m["versions"][-1]["cites"] if c not in out]
    return out


def line(led: Ledger, e: Dict[str, Any], flags: Optional[Dict[str, List[str]]] = None,
         width: int = LINE_TEXT) -> str:
    v = e["versions"][-1]
    text = "(removed with a forgotten document)" if v.get("redacted") and not v["text"] else v["text"]
    head = f"[{e['id']}] {_day(e['updated_at'] or e['created_at'])}"
    t = e["type"]
    if t == "prediction":
        r = e.get("resolution")
        by = f" by {v['by']}" if v.get("by") else ""
        if r:
            head += f" {v.get('p', 0):.0%}{by} -> {'HAPPENED' if r['outcome'] else 'did not happen'}"
        else:
            head += f" {v.get('p', 0):.0%}{by}"
    elif t == "hypothesis":
        nf = sum(1 for x in e["evidence"] if x["direction"] == "for")
        na = len(e["evidence"]) - nf
        conf = e["status_history"][-1].get("confidence") if e["status_history"] else v.get("confidence")
        head += f" {e['hyp_status'].upper()}" + (f" {conf:.0%}" if conf is not None else "") + f" ({nf} for, {na} against)"
    if v["v"] > 1:
        head += f" v{v['v']}"
    out = f"{head}: {_clip(text, width)}"
    if v.get("basis_kind") == "call":
        out += " (from a call, not a document)"
    cs = _cites(_merged_cites(led, e))
    if cs:
        out += f" — {cs}"
    if e.get("supersedes") and e["supersedes"] in led.entries:
        old = led.entries[e["supersedes"]]
        out += f" (answers {old['id']})" if old["type"] == "question" else f" (replaces {old['id']})"
    if t == "hypothesis":
        for d in ("for", "against"):
            xs = [x for x in e["evidence"] if x["direction"] == d]
            if xs:
                x = xs[-1]
                out += f"\n    latest {d}: {_clip(x['text'] or '(removed)', 140)} — {_cites(x['cites'], 1)}"
    fl = (flags or {}).get(e["id"], [])
    for f in fl[:2]:
        out += f"\n    ! {f}"
    if len(fl) > 2:
        out += f"\n    ! +{len(fl) - 2} more (read(doc=\"@ledger\", at=\"{e['id']}\"))"
    return out


def _proj_name(p: Optional[str]) -> str:
    return p if p else "(no project)"


def _groups(led: Ledger) -> Tuple[List[Dict[str, Any]], Dict[Optional[str], List[Dict[str, Any]]]]:
    """(how-we-work lines, {project: [lines in force]}). Memory-wide preferences and every lesson
    are 'how we work'; resolved predictions and retired hypotheses are history, not in force."""
    how: List[Dict[str, Any]] = []
    by: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for e in led.entries.values():
        if e["status"] != "active":
            continue
        if e["type"] == "hypothesis" and e["hyp_status"] == "retired":
            continue
        if e["type"] == "lesson" or (e["type"] in ("preference", "correction") and not e.get("project")):
            how.append(e)
            continue
        by.setdefault(e.get("project"), []).append(e)
    how.sort(key=lambda e: (-(e["last_event"]), e["id"]))
    return how, by


def _at(section: str) -> str:
    return f'read(doc="@ledger", at="{section}")'


def _section(led: Ledger, project: Optional[str], lines: List[Dict[str, Any]],
             flags: Dict[str, List[str]], all_resolved: bool = False) -> List[str]:
    last = max((e["updated_at"] or "" for e in lines), default="")
    out = [f"== {_proj_name(project)} (last change {_day(last)}) =="]
    for t, label in _SECTION_ORDER:
        xs = [e for e in lines if e["type"] == t]
        more = 0
        if t == "prediction":
            open_ = [e for e in xs if not e.get("resolution")]
            # cg65 (Minor 5): the LATEST resolved forecasts, and say how many more there are
            done = sorted((e for e in xs if e.get("resolution")),
                          key=lambda e: (-e["last_event"], e["id"]))
            if not all_resolved and len(done) > 3:
                more = len(done) - 3
                done = done[:3]
            xs = open_ + done
        if not xs:
            continue
        xs.sort(key=lambda e: (-e["last_event"], e["id"]))
        out.append(label + ":")
        out += ["  " + line(led, e, flags).replace("\n", "\n  ") for e in xs]
        if more:
            out.append(f"  +{more} older resolved forecast(s) — {_at(_proj_name(project))}")
    return out


def _summary_line(project: Optional[str], lines: List[Dict[str, Any]]) -> str:
    counts: Dict[str, int] = {}
    for e in lines:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    plural = {"hypothesis": "hypotheses"}
    parts = [f"{n} {t if n == 1 else plural.get(t, t + 's')}" for t, n in sorted(counts.items())]
    last = max((e["updated_at"] or "" for e in lines), default="")
    at = project if project else "(no project)"
    return (f"== {at} (last change {_day(last)}): " + ", ".join(parts)
            + f' — read(doc="@ledger", at="{at}") ==')


def _size(xs: List[str]) -> int:
    return sum(len(x) + 1 for x in xs)


def _nlines(xs: List[str]) -> int:
    return sum(x.count("\n") + 1 for x in xs)


def how_lines(led: Ledger, flags: Optional[Dict[str, List[str]]] = None,
              shared: Iterable[Tuple[str, Dict[str, Any]]] = ()) -> List[str]:
    how, _by = _groups(led)
    return (["  " + line(led, e, flags).replace("\n", "\n  ") for e in how]
            + [f"  (from memory \"{m}\") " + line(led_e_wrap(e), e) for m, e in shared])


def render(led: Ledger, *, memory: str = "", cap: Optional[int] = None,
           flags: Optional[Dict[str, List[str]]] = None, since: Optional[str] = None,
           shared: Iterable[Tuple[str, Dict[str, Any]]] = (), session: str = "",
           write_help: bool = True) -> str:
    """Fitted to `cap` characters and MAX_LINES lines. Nothing is dropped silently (cg65 I6): a
    block that does not fit in full is shortened WITH a "+N more — read(...)" line, every
    project keeps at least its summary line while there is room for summaries, and any project
    left out is counted in a closing "+N more project(s)" line."""
    cap = cap or cap_chars()
    flags = flags or {}
    how, by = _groups(led)
    shared = list(shared)
    n_force = len(how) + sum(len(v) for v in by.values())
    head = (f"PROJECT LEDGER — memory \"{memory}\"" if memory else "PROJECT LEDGER") + \
        f": {n_force} line(s) in force across {len(by)} project(s)" + \
        (f"; this is session {session}" if session else "") + \
        '. read(doc="@ledger", at=<project> | <id> | "how" | "projects" | "history" | "calibration") for more. ' \
        "Lines are dated and cited; documents remain the source of facts."
    head = head[:cap]
    # the tail's SHORT forms are reserved up front, so the body can never squeeze them out
    since_full = ["== Since the last session ==", since.strip()] if since else []
    since_short = (["== Since the last session ==",
                    _clip(since, 600) + (" (cut: call what_changed for all of it)"
                                         if len(_flat(since)) > 600 else "")] if since else [])
    foot_full = ([WRITE_HELP] if write_help else []) + [MEMO_HINT]
    foot_short = [MEMO_HINT]
    budget = cap - _size(since_short) - _size(foot_short)
    lbudget = MAX_LINES - _nlines(since_short) - _nlines(foot_short)
    body: List[str] = [head]

    def room(xs: List[str], reserve: int = 0, lreserve: int = 0) -> bool:
        return (_size(body) + _size(xs) + reserve <= budget
                and _nlines(body) + _nlines(xs) + lreserve <= lbudget)

    order = sorted(by, key=lambda p: (-max(e["last_event"] for e in by[p]), _proj_name(p)))
    summaries = [_summary_line(p, by[p]) for p in order]
    more_proj = f"+{len(order)} more project(s) — {_at('projects')}" if order else ""
    # project summary lines are reserved (up to half the budget) before "how we work" is placed
    proj_res = min(_size(summaries) + len(more_proj) + 1, budget // 2) if order else 0
    proj_lres = min(len(summaries) + 1, lbudget // 2) if order else 0

    items = how_lines(led, flags, shared)
    if items:
        full = ["How we work (all projects):"] + items
        if room(full, proj_res, proj_lres):
            body += full
        else:
            kept: List[str] = ["How we work (all projects):"]
            for i, it in enumerate(items):
                marker = f"  +{len(items) - i - 1} more — {_at('how')}"
                if not room(kept + [it, marker], proj_res, proj_lres):
                    break
                kept.append(it)
            body += kept + [f"  +{len(items) - (len(kept) - 1)} more — {_at('how')}"]
    cal = CAL.sentences(CAL.summary(led.entries.values()))
    if cal:
        for cand in (["Calibration: " + cal[0]] + ["  " + c for c in cal[1:]],
                     ["Calibration: " + cal[0]] + ([f"  +{len(cal) - 1} more — {_at('calibration')}"]
                                                   if len(cal) > 1 else []),
                     [f"Calibration: {_at('calibration')}"]):
            if room(cand, proj_res, proj_lres):
                body += cand
                break
    for i, p in enumerate(order):
        rest = summaries[i + 1:]
        marker = [f"+{len(order) - i - 1} more project(s) — {_at('projects')}"] if rest else []
        full = _section(led, p, by[p], flags)
        if room(full + rest):
            body += full
            continue
        if room([summaries[i]] + marker):
            body.append(summaries[i])
            continue
        body.append(f"+{len(order) - i} more project(s) — {_at('projects')}")
        break
    tail: List[str] = []
    for full, short in ((since_full, since_short), (foot_full, foot_short)):
        if not full:
            continue
        if _size(body) + _size(tail) + _size(full) + _size(foot_short if full is since_full else []) <= cap \
                and _nlines(body) + _nlines(tail) + _nlines(full) + 1 <= MAX_LINES:
            tail += full
        else:
            tail += short
    text = "\n".join(body + tail)
    if len(text) > cap or text.count("\n") + 1 > MAX_LINES:   # a hard ceiling, never reached by design
        keep = text[:cap].split("\n")[:MAX_LINES]
        text = "\n".join(keep[:-1] + [_at("projects")]) if len(keep) > 1 else text[:cap]
    return text


def render_how(led: Ledger, *, flags=None, shared=(), cap: Optional[int] = None) -> str:
    """Every "how we work" line (lessons, memory-wide preferences and corrections)."""
    cap = cap or cap_chars()
    items = how_lines(led, flags, list(shared))
    if not items:
        return "No lessons or memory-wide preferences yet."
    text = "\n".join([f"How we work (all projects): {len(items)} line(s)"] + items)
    if len(text) > cap:
        text = text[:cap - 80].rsplit("\n", 1)[0] + "\n(cut — read a line by its id for its history)"
    return text


def render_projects(led: Ledger) -> str:
    """One summary line per project, most recently active first."""
    _how, by = _groups(led)
    if not by:
        return "No project lines yet."
    order = sorted(by, key=lambda p: (-max(e["last_event"] for e in by[p]), _proj_name(p)))
    return "\n".join([f"{len(order)} project(s):"] + [_summary_line(p, by[p]) for p in order])


def led_e_wrap(e: Dict[str, Any]) -> Ledger:
    """A one-line ledger around a line from another memory (for rendering a shared lesson)."""
    led = Ledger()
    led.entries[e["id"]] = e
    return led


def render_project(led: Ledger, project: str, *, flags=None, cap: Optional[int] = None) -> Optional[str]:
    cap = cap or cap_chars()
    _how, by = _groups(led)
    key = next((p for p in by if (p or "").casefold() == project.casefold()), None)
    if key is None and project.strip().casefold() in ("(no project)", "none", "-"):
        key = None if None in by else "__missing__"
    if key not in by:
        return None
    lines = _section(led, key, by[key], flags or {}, all_resolved=True)
    text = "\n".join(lines)
    if len(text) > cap:
        text = text[:cap - 80].rsplit("\n", 1)[0] + "\n(cut — read a line by its id for its history)"
    return text


def render_line(led: Ledger, lid: str, flags: Optional[Dict[str, List[str]]] = None) -> Optional[str]:
    e = led.entries.get(lid)
    if e is None:
        return None
    out = [f"[{e['id']}] {e['type']}" + (f" · {e['project']}" if e.get("project") else "")
           + f" · {e['status']}"
           + (f" (replaced by {e['superseded_by']})" if e.get("superseded_by") else "")]
    for v in e["versions"]:
        extra = ""
        if v.get("p") is not None:
            extra = f" p={v['p']:.2f}" + (f" by {v['by']}" if v.get("by") else "")
        txt = "(removed with a forgotten document)" if v.get("redacted") and not v["text"] else v["text"]
        out.append(f"  v{v['v']} {v.get('at') or ''} {v.get('actor') or ''}{extra}: {_flat(txt)}"
                   + (f" — {_cites(v['cites'], 4)}" if v["cites"] else ""))
    if e.get("supersedes"):
        out.append(f"  replaces {e['supersedes']}")
    for x in e.get("evidence") or []:
        out.append(f"  evidence {x['id']} ({x['direction']}) {x.get('at') or ''}: {_flat(x['text'])} — "
                   f"{_cites(x['cites'], 3)}")
    for s in e.get("status_history") or []:
        out.append(f"  verdict {s.get('at') or ''}: {s['status']} — {_flat(s['reason'])}")
    if e.get("resolution"):
        r = e["resolution"]
        out.append(f"  outcome {r.get('at') or ''}: {'happened' if r['outcome'] else 'did not happen'}"
                   + (f" — {_flat(r['note'])}" if r.get("note") else "") + f" — {_cites(r['cites'], 3)}")
    if e.get("closed"):
        c = e["closed"]
        out.append(f"  {c['how']} {c.get('at') or ''} by {c.get('actor')}: {_flat(c['reason'])}"
                   + (f" (into {c['into']})" if c.get("into") else ""))
    if e.get("merged_from"):
        out.append("  merged here: " + ", ".join(e["merged_from"]))
    out += [f"  ! {f}" for f in (flags or {}).get(lid, [])]
    return "\n".join(out)


def render_history(events, cap: Optional[int] = None, undone: Optional[set] = None) -> str:
    cap = cap or cap_chars()
    rows = []
    for eid, kind, p in reversed(list(events)):
        what = p.get("entry_id") or p.get("hyp_id") or p.get("pred_id") or p.get("target_op") or ""
        desc = _flat(p.get("text") or p.get("reason") or p.get("note") or p.get("status") or
                     ("share lessons " + ("on" if p.get("share_lessons") else "off")
                      if "share_lessons" in p else ""))
        mark = " (undone)" if undone and p.get("op_id") in undone else ""
        rows.append(f"{_day(p.get('at'))} {p.get('actor') or '?'} {kind} {what}{mark}: {_clip(desc, 140)}")
    text = f"{len(rows)} ledger change(s), newest first:\n" + "\n".join(rows)
    return text if len(text) <= cap else text[:cap - 40].rsplit("\n", 1)[0] + "\n(older changes cut)"


def render_calibration(led: Ledger) -> str:
    summ = CAL.summary(led.entries.values())
    a = summ.get("all")
    if not a:
        return "No resolved predictions yet: record forecasts with kind=prediction and resolve them with kind=outcome."
    out = CAL.sentences(summ)
    out.append("Reliability (forecast bin: n, mean forecast, share that happened):")
    out += [f"  {b['bin']}: {b['n']}, {b['mean_p']:.2f}, {b['happened']:.2f}" for b in a["table"]]
    for key, label in (("tags", "#"), ("projects", "")):
        for g, s in summ[key].items():
            out.append(f"  {label}{g}: n {s['n']}, Brier {s['brier']:.3f}, sure {s['confidence']:.0%}, "
                       f"right {s['called_right']:.0%}")
    return "\n".join(out)


def render_brief(led: Ledger, *, memory: str = "", cap: int = 2800) -> str:
    """The head for the server's instructions (Claude Code keeps 4,096 characters of them): how we
    work and each project's summary line, then where the rest is."""
    how, by = _groups(led)
    if not how and not by:
        return ""
    out = [f"PROJECT LEDGER (memory \"{memory}\"): call read(doc=\"@ledger\") at the start of the "
           "session for the full ledger (conclusions, decisions, open questions, hypotheses, "
           "forecasts, what changed since the last session)."]
    for e in how[:12]:
        out.append("  " + line(led, e, None, width=160).split("\n")[0])
    if len(how) > 12:
        out.append(f"  +{len(how) - 12} more — {_at('how')}")
    order = sorted(by, key=lambda p: (-max(e["last_event"] for e in by[p]), _proj_name(p)))
    for p in order:
        out.append(_summary_line(p, by[p]))
    text = "\n".join(out)
    if len(text) > cap:
        text = text[:cap - 60].rsplit("\n", 1)[0] + '\n(more: read(doc="@ledger"))'
    return text
