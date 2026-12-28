"""cg174 — the Overview as plain text, capped: what an AI app receives at the start of a chat
(`canongraph digest`, in place of the list of new entity names).

ONLY what the documents state (each with its source) and what the person corrected (marked). It never
carries the app's own analysis (the AI opportunities and risks), a note of the person's, or a question
of theirs. Built from the page's sections, so a correction shows here as it does on the page.
"""
from __future__ import annotations

from typing import Any, Dict, List

CAP = 2800


def _shown(v: Any) -> str:
    """A figure as a person writes it: a spreadsheet cell's stray decimals (6181285.377519) say nothing
    and cost the reader a second look. The cell itself, cited beside it, keeps every digit."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if isinstance(v, str) and len(v.partition(".")[2]) <= 2:
        return v
    if x != x or abs(x) == float("inf"):
        return str(v)
    if x == int(x) and 1900 <= x <= 2100:
        return str(int(x))                        # a year
    if abs(x) >= 100_000:
        return f"{x:,.0f}"
    if abs(x) >= 1000:                            # 1,234.56 may be in millions: its decimals count
        return f"{x:,.2f}".rstrip("0").rstrip(".")
    return f"{x:.2f}".rstrip("0").rstrip(".") if abs(x) >= 0.01 or not x else f"{x:.2g}"


def _src(f: Dict[str, Any]) -> str:
    s = (f or {}).get("source") or {}
    doc = s.get("document") or ""
    return f"{doc}, {s['where']}" if doc and s.get("where") else doc


def _val(f: Dict[str, Any]) -> str:
    v = " ".join(x for x in (str(f.get("value") or ""), str(f.get("unit") or "")) if x)
    if f.get("period") and str(f["period"]) not in v:
        v += f" ({f['period']})"
    if f.get("corrected"):
        v += f" [corrected by the person; the documents said {f['corrected']['original'].get('value')}]"
    return v


def row_mark(ov: Dict[str, Any], r: Dict[str, Any]) -> str:
    """cg318: the marks a row carries, in words an AI app reads: a row that rests on one source says so, and a row
    from an earlier version of a document says that."""
    m = (ov.get("row_marks") or {}).get(r.get("id")) or {}
    out = ""
    if m.get("one_source"):
        out += f" [from one source: {m['one_source'].get('document')}]"
    if m.get("earlier"):
        out += " [from an earlier version]"
    return out


def timeline_line(dates: List[Dict[str, Any]], n: int = 8) -> str:
    """cg188: the PERSON'S timeline only (never what the documents state): upcoming first, then
    the past, at most `n`."""
    ahead = [d for d in dates if d.get("state") != "past"]
    past = [d for d in dates if d.get("state") == "past"][::-1]
    got = (ahead + past)[:n]
    return ("Timeline (set by the user): " + "; ".join(f"{d['date']} {d['label']}" for d in got)) if got else ""


def _understanding_lines(ov: Dict[str, Any], cap: int = 900) -> List[str]:
    """cg297: the top lines of what re-reading understands, each with its mark: a deduction or an assumption is
    never given to an AI app as a stated fact."""
    u = ov.get("understanding") or {}
    sts = u.get("statements") or []
    if not sts:
        return []
    out = ["What we understand so far (stated = a document or a call says it; from a note = only a saved note says "
           "it; deduced and assumed are not facts):"]
    n = len(out[0])
    for s in sts[:12]:
        word = 'from a note' if s['mark'] == 'note' else s['mark']
        if s.get("earlier"):                     # cg305: a newer version exists; never read as current
            word += " (from an earlier version)"
        ln = f"- {word}: {s['text']}"
        if n + len(ln) + 1 > cap:
            break
        out.append(ln)
        n += len(ln) + 1
    return out if len(out) > 1 else []


def lines(ov: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    hd = ov.get("header") or {}
    out.append(f"Overview of the project '{hd.get('project') or ''}' (from its documents, as of "
               f"{str(ov.get('as_of') or '')[:10]}; the person's corrections included):")
    if hd.get("sample"):          # cg251: an AI app is told what the page tells the person
        out.append("This is the SAMPLE project: " + str(hd.get("sample_note") or "invented data, facts prepared in advance."))
    out.extend(_understanding_lines(ov))
    if ov.get("needs_reading"):
        out.append("The summary and key figures need Reading switched on for this project.")
    if ov.get("one_line"):
        out.append(ov["one_line"]["value"])
    for t in ov.get("tiles") or []:
        if t.get("fact"):
            out.append(f"- {t['label']}: {_val(t['fact'])} ({_src(t['fact'])})")
        elif t.get("detail"):
            out.append(f"- {t['label']}: {t['detail']}")
    fin = ov.get("financials")
    if fin:
        for m in fin["metrics"]:
            cells = [(p, m["cells"].get(p)) for p in fin["periods"] if m["cells"].get(p)]
            if cells:
                # cg232: a forecast year of the model is said to be one, and the line is cited to an actual
                actual = [c for _p, c in cells if c.get("basis") != "forecast"] or [cells[-1][1]]
                out.append(f"- {m['label']}" + (f" ({m['unit']})" if m.get("unit") else "") + ": "
                           + "; ".join(f"{p}{' forecast' if c.get('basis') == 'forecast' else ''} {_shown(c['value'])}"
                                       + (" [corrected]" if c.get("corrected") else "")
                                       for p, c in cells) + f" ({_src(actual[-1])})")
    prods = [i for g in ov.get("products") or [] for i in g.get("items") or []]       # cg318: the rows say what they rest on
    for key, label, name in (("technology", "Systems", "name"), ("locations", "Sites", "name"),
                             ("customers", "Key customers", "name"), ("vendors", "Suppliers", "name")):
        rows = ov.get(key) or []
        if rows:
            out.append(f"- {label}: " + ", ".join(str(r.get(name)) + row_mark(ov, r) for r in rows[:10]))
    if prods:
        out.append("- Products: " + ", ".join(str(r.get("name")) + row_mark(ov, r) for r in prods[:10]))
    from .. import requestlist as RQ                  # cg320: the request list's counts and what is outstanding
    rq = RQ.text_section(ov.get("requests"))
    fnd = ov.get("findings")                         # cg321: the one list says what is outstanding
    if rq and fnd and fnd.get("lines"):               # cg321: the list names what is outstanding; keep the counts
        rq = rq.split(" Outstanding: ")[0].rstrip(".") + "."
    if rq:
        out.append(rq)
    if ov.get("key_documents"):
        out.append("Key documents: " + "; ".join(d["name"] for d in ov["key_documents"]))
    if ov.get("people"):
        out.append("Key people: " + "; ".join(
            p["name"] + (f" ({p['role']})" if p.get("role") else "") + row_mark(ov, p) for p in ov["people"][:8]))
    if (ov.get("header") or {}).get("kind") == "account":     # cg374: people, companies, opportunities; never a sentiment
        from . import account as AC
        out.extend(AC.text_lines((ov.get("page") or {}).get("tabs") or []))
    tl = timeline_line(ov.get("key_dates") or [])
    if tl:
        out.append(tl)
    try:
        from . import kept as KP                      # cg328: the pages the person keeps, ONE line
        kl = KP.line((ov.get("page") or {}).get("tabs") or [])
    except Exception:  # noqa: BLE001
        kl = None
    if kl:
        out.append(kl)
    if fnd and fnd.get("lines"):
        out.extend(fnd["lines"][:5])               # cg321: at most five lines, in place of the next-step lines
    return out


def session_text(ov: Dict[str, Any], cap: int = CAP) -> str:
    """At most `cap` characters after assembly (cg175: the "…" counted too): whole lines only, so
    no figure or marker is cut."""
    out: List[str] = []
    ls = lines(ov)
    n = -1                                   # the joined length so far (no newline before the first)
    for i, ln in enumerate(ls):
        last = i == len(ls) - 1
        room = cap if last else cap - 2      # a line that is not the last leaves room for "\n…"
        if n + 1 + len(ln) > room:
            out.append("…")                  # fits: every line kept left room for it
            break
        out.append(ln)
        n += 1 + len(ln)
    return "\n".join(out)
