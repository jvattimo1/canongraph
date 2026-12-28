"""cg332 - what re-reading learns about a document starts to count once it has EARNED it.

Re-reading keeps notes on a document: its kind, which company it is about, its period, its status (draft,
final, template, other) and its purpose. Until now those notes were an annotation only. A value of a note now
changes how the document is used once it has proved right, by checks THE APP runs (never the model's own
claim of confidence), and stops counting the moment the person says it is not right.

A value is `earned` when ALL of these hold:

  1. its quote is found word for word in that document (re-reading already requires it before it stores a value),
     and (cg334) the quote itself says it (`quote_says`: a template / draft mark, the company's name, the year);
  2. at least TWO passes that each read the document gave the same value, or one pass gave it and the file's
     name agrees (status, period, kind only; never `about`); a pass that gave another value in between starts
     the count again;
  3. the person never undid it, never said "Not right" to it;
  4. no rule and no person has decided the field (their word wins, as it always did); and
  5. re-reading's RECORD for this field in this project is good: from `MIN_JUDGED` judgments on (undone or
     "Not right" = did not stand; "Right" = stood) at least `EARN_AT` percent stood; with fewer, the field is
     closed only once `WRONG_TO_CLOSE` of them did not stand; and while fewer than `MIN_JUDGED` are judged it
     needs `MIN_CANDIDATES` values that passed checks 1 to 4. A value the person confirmed with "Right" skips
     checks 1b, 2 and 5 (their word is the proof).
An earned `about` then sets a document aside only within `guard_about` (cg334).

What an earned value changes is in `effects` (each small, each behind one switch, each undone at once by
"Not right"). The pieces here are pure; the ones that need the project's files take `S` and read them.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

# -- the table: every threshold in one place ---------------------------------------------------------------
EARN_AT_DEFAULT = 80          # percent of judged values of a field that stood (CG_REREAD_EARN_AT)
PASSES = 2                    # passes that each read the document and gave the same value
PASSES_WITH_NAME = 1          # ... or one, when the file's name agrees
MIN_JUDGED = 5                # judgments before the percentage alone decides a field's record
MIN_CANDIDATES = 5            # values that passed checks 1 to 4 before an unjudged field counts as good
WRONG_TO_CLOSE = 2            # cg334: with fewer than MIN_JUDGED judgments, "Not right" twice closes the field
SEARCH_FACTOR = 0.8           # an earned template's passages: rank position divided by this (never removed)
RUNS_KEPT = 8                 # passes remembered per value
FIELDS = ("kind", "about", "period", "status", "purpose")
EFFECT_STATUSES = ("template", "draft")


def earn_at() -> int:
    try:
        v = int(str(os.getenv("CG_REREAD_EARN_AT") or EARN_AT_DEFAULT).strip())
    except ValueError:
        return EARN_AT_DEFAULT
    return v if 1 <= v <= 100 else EARN_AT_DEFAULT


def empty() -> Dict[str, Any]:
    return {"seen": {}, "wrong": {}, "right": {}, "judged": {}}


def _norm(v: Any) -> str:
    return " ".join(str(v or "").casefold().split())


def _key(doc: str, field: str) -> str:
    return f"{doc}|{field}"


def _t(u: Dict[str, Any]) -> Dict[str, Any]:
    t = u.get("trust")
    if not isinstance(t, dict):
        t = u["trust"] = {}
    for k, v in empty().items():
        if not isinstance(t.get(k), dict):
            t[k] = v
    return t


# -- what a pass, an undo and a click write -----------------------------------------------------------------

def see(u: Dict[str, Any], doc: str, field: str, value: str, run: str) -> None:
    """A pass that READ `doc` gave `value` for `field`. The same value from another pass adds a pass; another
    value starts the count again (a value that flips never earns)."""
    run = re.sub(r"b\d+$", "", str(run))           # a run's batches are one pass
    t, k = _t(u), _key(doc, field)
    if k in t["wrong"] and _norm(t["wrong"][k]) == _norm(value):
        t["wrong"].pop(k, None)                   # its evidence changed (the caller got past the dismissal)
    cur = t["seen"].get(k)
    if not cur or _norm(cur.get("value")) != _norm(value):
        t["seen"][k] = {"value": value, "runs": [run]}
        return
    if run not in cur["runs"]:
        cur["runs"] = (cur["runs"] + [run])[-RUNS_KEPT:]


def wrong(u: Dict[str, Any], doc: str, field: str, value: Any) -> None:
    """The person undid the value or said "Not right": it does not stand, it counts against the field."""
    t, k = _t(u), _key(doc, field)
    t["wrong"][k] = str(value or "")
    t["right"].pop(k, None)
    t["seen"].pop(k, None)
    j = t["judged"].setdefault(field, {"stood": 0, "wrong": 0})
    j["wrong"] = int(j.get("wrong") or 0) + 1


def right(u: Dict[str, Any], doc: str, field: str, value: Any) -> bool:
    """The person confirmed the value ("Right"). False when they had already."""
    t, k = _t(u), _key(doc, field)
    if _norm(t["right"].get(k)) == _norm(value) and k in t["right"]:
        return False
    t["wrong"].pop(k, None)
    t["right"][k] = str(value or "")
    j = t["judged"].setdefault(field, {"stood": 0, "wrong": 0})
    j["stood"] = int(j.get("stood") or 0) + 1
    return True


def forget(u: Dict[str, Any], doc: str) -> int:
    """A document was forgotten: nothing here names it any more."""
    t = u.get("trust")
    n = 0
    if isinstance(t, dict):
        for part in ("seen", "wrong", "right"):
            d = t.get(part)
            if isinstance(d, dict):
                for k in [k for k in d if k.startswith(doc + "|")]:
                    del d[k]
                    n += 1
    return n


# -- the file name -------------------------------------------------------------------------------------------

def _words(text: Any) -> List[str]:
    return re.findall(r"[a-z0-9]+", str(text or "").casefold())


def name_agrees(name: Any, field: str, value: Any) -> bool:
    """Does the file's name say the same? status: the word itself; about / kind / period: a word of the value
    (four letters or more, or a year) is in the name; purpose: never."""
    if field in ("purpose", "about"):
        return False            # cg334: a company's name inside a file name does not show the file is ABOUT it
    nw = set(_words(name))
    if not nw:
        return False
    if field == "status":
        return _norm(value) in nw
    if field == "period":       # cg334: every date part of the period (its years, and its quarter or half) is in the name
        v = str(value or "").casefold()
        parts = _YEARS.findall(v) + re.findall(r"\b([qh][1-4])\b", v)
        return bool(_YEARS.findall(v)) and all(p in nw or any(p in w for w in nw if w.isdigit() or len(w) <= 6)
                                               for p in parts)
    if field == "kind":         # cg334: every word of the kind, not one of them
        vw = [w for w in re.split(r"[^a-z0-9]+", _norm(value)) if len(w) >= 3]
        return bool(vw) and all(w in nw for w in vw)
    return False


# -- the quote itself says it (cg334) -------------------------------------------------------------------------

_LEGAL = {"inc", "ltd", "llc", "llp", "plc", "gmbh", "group", "holdings", "holding", "company", "co", "corp",
          "corporation", "limited", "the", "and", "of", "sa", "ag", "bv", "nv", "srl", "spa", "lp"}
_YEARS = re.compile(r"(?:19|20)\d\d")
# the words by which a document says, in its own text, that it is a template or a draft (final and other change nothing)
_STATUS_MARKS = {
    "template": re.compile(r"\b(?:templates?|blank|placeholders?|replace|insert|fill(?:ed)? in|example|"
                           r"sample|xx+|tbc|tbd|to be (?:completed|confirmed))\b|\[[^\]]*\]|<[^>]*>|_{3,}"),
    "draft": re.compile(r"\b(?:drafts?|preliminary|not final|for discussion|work in progress|wip|"
                        r"subject to (?:change|review)|unreviewed|tbc|tbd)\b"),
}


def quote_says(field: str, value: Any, quote: Any) -> bool:
    """cg334: the kept quote, which is found word for word in THIS document, states the value itself: the
    status word ("template", "draft"), the company's own name (every word of it but legal suffixes), the
    period's year(s). Without it a model steered by text in ANOTHER document of the same batch could hang a
    label on this one with any sentence of it. kind and purpose: no word test (kind only fills what no rule found)."""
    q = str(quote or "").casefold()
    if field == "status":
        marks = _STATUS_MARKS.get(_norm(value))
        return True if marks is None else bool(marks.search(q))
    if field == "about":
        need = [w for w in _words(value) if w not in _LEGAL and len(w) >= 2]
        qw = set(_words(q))
        return bool(need) and all(w in qw for w in need)
    if field == "period":
        ys = _YEARS.findall(str(value or ""))
        if ys:
            return all(y in q for y in ys)
        vw = [w for w in _words(value) if len(w) >= 3]
        return bool(vw) and any(w in set(_words(q)) for w in vw)
    return True


# -- the checks ----------------------------------------------------------------------------------------------

def _record(trust: Dict[str, Any], field: str, candidates: int, at: int) -> Dict[str, Any]:
    j = (trust.get("judged") or {}).get(field) or {}
    stood, bad = int(j.get("stood") or 0), int(j.get("wrong") or 0)
    judged = stood + bad
    pct = round(100.0 * stood / judged) if judged else None
    if judged >= MIN_JUDGED:
        good = pct is not None and pct >= at
        why = f"{stood} of {judged} {field} values you judged stood ({pct}%, needs {at}%)"
    elif judged:              # cg334: one "Not right" among the first judgments does not close the field; two do
        good = candidates >= MIN_CANDIDATES and bad < WRONG_TO_CLOSE
        why = (f"{bad} of the {judged} {field} values you judged did not stand (closed at {WRONG_TO_CLOSE} until "
               f"{MIN_JUDGED} are judged, then {at}% must stand) and {candidates} candidates so far "
               f"(needs {MIN_CANDIDATES})")
    else:
        good = candidates >= MIN_CANDIDATES
        why = f"no {field} value judged yet, {candidates} candidates so far (needs {MIN_CANDIDATES})"
    return {"field": field, "judged": judged, "stood": stood, "wrong": bad, "percent": pct,
            "candidates": candidates, "good": bool(good), "why": why}


def evaluate(meta: Dict[str, Any], trust: Optional[Dict[str, Any]],
             decided: Callable[[str, str], Optional[str]], at: Optional[int] = None
             ) -> Dict[str, Any]:
    """{values: {doc: {field: {earned, value, why, missing, seen_in_passes, confirmed}}},
        records: {field: {judged, stood, wrong, percent, candidates, good, why}}}.
    `meta`: re-reading's {doc: {field: {value, quote, run, name}}}. `decided(doc, field)`: "person", "rule"
    or None. Pure: no file, no model."""
    at = earn_at() if at is None else at
    trust = trust if isinstance(trust, dict) else {}
    seen, bad, ok = trust.get("seen") or {}, trust.get("wrong") or {}, trust.get("right") or {}
    pre: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for doc, fields in (meta or {}).items():
        for field, rec in (fields or {}).items():
            if field not in FIELDS or not isinstance(rec, dict) or not rec.get("value"):
                continue
            k, val = _key(doc, field), rec["value"]
            why: List[str] = []
            missing: List[str] = []
            if rec.get("quote"):
                why.append("its quote is found word for word in the document")
            else:
                missing.append("no quote of it is kept")
            s = seen.get(k)
            runs = list(s["runs"]) if s and _norm(s.get("value")) == _norm(val) else ([rec["run"]] if rec.get("run") else [])
            n = len(runs)
            by_name = name_agrees(rec.get("name"), field, val)
            confirmed = k in ok and _norm(ok[k]) == _norm(val)
            if rec.get("quote") and not confirmed:
                if quote_says(field, val, rec["quote"]):
                    if field in ("status", "about", "period"):
                        why.append("the quote itself says it")
                else:
                    missing.append("the quote does not itself say it")
            if confirmed:
                why.append("you confirmed it")
            elif n >= PASSES:
                why.append(f"{n} passes that read the document gave the same value")
            elif n >= PASSES_WITH_NAME and by_name:
                why.append("one pass gave it and the file's name says the same")
            else:
                missing.append(f"only {n} pass{'es' if n != 1 else ''} gave it (needs {PASSES}, or one and the file's name)")
            if k in bad and _norm(bad[k]) == _norm(val):
                missing.append("you said it is not right")
            else:
                why.append("you have not undone it or said it is not right")
            who = decided(doc, field)
            if who == "rule":
                missing.append("a rule has already decided this field")
            elif who:
                missing.append("you have already decided this field")
            else:
                why.append("no rule and no one has decided this field")
            pre[(doc, field)] = {"value": val, "why": why, "missing": missing, "seen_in_passes": n,
                                 "confirmed": confirmed, "earned": False}
    cands: Dict[str, int] = {}
    for (doc, field), r in pre.items():
        if not r["missing"]:
            cands[field] = cands.get(field, 0) + 1
    records = {f: _record(trust, f, cands.get(f, 0), at) for f in FIELDS}
    values: Dict[str, Dict[str, Any]] = {}
    for (doc, field), r in pre.items():
        if not r["missing"]:
            if r["confirmed"]:
                pass                                  # the person's word is the proof: no record needed
            elif records[field]["good"]:
                r["why"].append(f"re-reading's record for {field} is good: {records[field]['why']}")
            else:
                r["missing"].append(f"re-reading's record for {field} is not good enough yet: {records[field]['why']}")
        r["earned"] = not r["missing"]
        values.setdefault(doc, {})[field] = r
    return {"values": values, "records": records}


# -- the project: the switch, the earned values, what they change -------------------------------------------------

STATUS_WORDS = {"template": "a template", "draft": "a draft"}
_CACHE: Dict[str, Tuple[Any, Dict[str, Any]]] = {}


def switch(S) -> bool:
    """Settings > Project > Reading: let what re-reading learns about a document change how it is used once it
    has proved right. On by default. Off: every note is an annotation only, at once."""
    try:
        from . import rereading
        return bool(rereading.settings(S).get("act", True))
    except Exception:  # noqa: BLE001
        return False


def _stamp(S) -> Any:
    from . import rereading
    d = rereading._dir(S)
    parts: List[Any] = [os.getenv("CG_REREAD_EARN_AT")]
    for name in ("understanding.json", "settings.json"):
        try:
            st = (d / name).stat() if d else None
            parts.append((st.st_mtime_ns, st.st_size) if st else None)
        except OSError:
            parts.append(None)
    try:
        parts.append(S._store().log_signature())
    except Exception:  # noqa: BLE001
        parts.append(None)
    return tuple(parts)


def snapshot(S) -> Dict[str, Any]:
    """{values, records, on, status, about, kind, period}: every note judged, and (when the switch is on) the
    earned values by what they change. Cached until a file or the project's log moves."""
    from . import rereading
    d = rereading._dir(S)
    ck = str(d) if d else ""
    stamp = _stamp(S)
    hit = _CACHE.get(ck)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    u = rereading.load(S)
    ev = evaluate(u["meta"], u.get("trust"), rereading.Decider(S))
    on = switch(S)
    out: Dict[str, Any] = {"values": ev["values"], "records": ev["records"], "on": on,
                           "status": {}, "about": {}, "kind": {}, "period": {}}
    if on:
        for doc, fields in ev["values"].items():
            for field, r in fields.items():
                if not r["earned"]:
                    continue
                v = r["value"]
                if field == "status" and _norm(v) in EFFECT_STATUSES:
                    out["status"][doc] = _norm(v)
                elif field == "about":
                    out["about"][doc] = str(v)
                elif field == "kind":
                    from .doctypes import classify
                    if classify.valid(_norm(v)):
                        out["kind"][doc] = _norm(v)
                elif field == "period":
                    out["period"][doc] = str(v)
    periods: Dict[str, Any] = {}
    if out["period"]:
        try:                                     # only where the document's own date is unknown, and only a period that reads as a date
            from .docdates import fold as DF, parse as DP
            base = DF._bundle(S._store())[0]
            for doc, v in out["period"].items():
                d = DP.parse_one(v) if doc in base and not base[doc] else None
                if d:
                    periods[doc] = {**{k: x for k, x in DP.public(d).items() if k != "fiscal_src"},
                                    "basis": "re-reading", "evidence": str(v)[:60]}
        except Exception:  # noqa: BLE001
            periods = {}
        out["period"] = {d: v for d, v in out["period"].items() if d in periods}
    try:
        st = S._store()
        if st.__dict__.get("_earned_kinds", {}) != out["kind"] or st.__dict__.get("_earned_periods", {}) != periods:
            # cg334: versions are ordered by the dates (and read the types); that cache keys on the log, which a
            # judgment or the switch does not move: drop it so the older-documents set follows at once
            for attr in ("_families_cache", "_autonomy_sources"):
                st.__dict__[attr] = None
        st.__dict__["_earned_kinds"] = dict(out["kind"])                 # doctypes.fold.types reads it
        st.__dict__["_earned_periods"] = periods                         # docdates.fold.dates reads it
    except Exception:  # noqa: BLE001
        pass
    _CACHE[ck] = (stamp, out)
    return out


def sync(S) -> None:
    """Put the earned kinds where the document types read them. Never raises."""
    try:
        from . import rereading
        _CACHE.pop(str(rereading._dir(S)), None)
        snapshot(S)
    except Exception:  # noqa: BLE001
        pass


def effects_key(S) -> Any:
    """cg334: what the earned values change now, as one comparable value (empty when the switch is off)."""
    try:
        snap = snapshot(S)
        if not snap["on"]:
            return ()
        return tuple(tuple(sorted((k, str(v)) for k, v in snap[f].items())) for f in ("status", "about", "kind", "period"))
    except Exception:  # noqa: BLE001
        return None


def earned_status(S) -> Dict[str, str]:
    """{doc: "template" | "draft"} for key-document choice."""
    try:
        return dict(snapshot(S)["status"])
    except Exception:  # noqa: BLE001
        return {}


def earned_other(S, subject_names: Any) -> Dict[str, Dict[str, Any]]:
    """{doc: {about: "other", company, by: "re-reading"}}: earned `about` values that name a company that is not
    the subject, in the shape of the person's own word per document. Never a model call."""
    try:
        snap = snapshot(S)
        if not snap["about"] or not subject_names:
            return {}
        from .overview import subject as SJ
        out = {}
        for doc, name in snap["about"].items():
            nm = SJ.clean_name(name)
            if nm and not SJ.same_company(nm, subject_names):
                out[doc] = {"about": "other", "company": nm, "by": "re-reading"}
        return out
    except Exception:  # noqa: BLE001
        return {}


ABOUT_SHARE = 10              # cg334: at most this percent of a project's documents set aside by earned `about` ...
ABOUT_MAX = 20                # ... and never more than this many, unless the person said "Right" to each


def about_cap(total: int) -> int:
    return min(ABOUT_MAX, max(1, int(total) * ABOUT_SHARE // 100))


def guard_about(S, earned: Dict[str, Dict[str, Any]], protected: Dict[str, str], total: int
                ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """cg334: of the earned `about` values (`earned_other`), those that may set their document aside now, and
    {doc: why it is kept} for the others. A value the person confirmed ("Right") is their word and always counts.
    Any other never sets aside a document in `protected` ({doc: reason}: one the Overview takes its facts from,
    a key or pinned document), and no more than `about_cap(total)` of them count (most passes first)."""
    try:
        vals = snapshot(S)["values"]
    except Exception:  # noqa: BLE001
        vals = {}

    def rec(d):
        return (vals.get(d) or {}).get("about") or {}
    kept: Dict[str, Dict[str, Any]] = {}
    held: Dict[str, str] = {}
    cap, n = about_cap(total), 0
    for d in sorted(earned, key=lambda d: (-int(rec(d).get("seen_in_passes") or 0), d)):
        if rec(d).get("confirmed"):
            kept[d] = earned[d]
        elif d in protected:
            held[d] = protected[d]
        elif n >= cap:
            held[d] = (f"kept: re-reading may set aside at most {cap} of this project's {total} documents "
                       "without your word")
        else:
            kept[d] = earned[d]
            n += 1
    return kept, held


def demote_order(docs: List[str], weights: Dict[str, float], keep_within: Optional[int] = None) -> List[int]:
    """cg334: the new order of passages (by their documents' ids) with an earned template's rank position divided by
    its factor. A passage inside the first `keep_within` (what the reply returns) stays inside them: the factor
    reorders the reply, it never pushes a passage out of it."""
    def block(lo, hi):
        return sorted(range(lo, hi), key=lambda i: ((i - lo + 1) / weights.get(docs[i], 1.0), i))
    n = len(docs)
    k = n if keep_within is None else max(0, min(int(keep_within), n))
    return block(0, k) + block(k, n)


def search_weights(S, doc_ids: Any) -> Dict[str, float]:
    """{doc: SEARCH_FACTOR} for an earned template among `doc_ids`; used as a rank demotion, never a removal."""
    try:
        st = snapshot(S)["status"]
    except Exception:  # noqa: BLE001
        return {}
    return {d: SEARCH_FACTOR for d in doc_ids if st.get(d) == "template"}


def affected(S) -> Dict[str, Any]:
    """{count, documents}: the documents an earned value changes now (what the Settings line counts)."""
    try:
        snap = snapshot(S)
        docs = set(snap["status"]) | set(snap["kind"]) | set(snap["period"])
        if snap["about"]:
            from .overview import subject as SJ, view as OV
            base = OV.saved(S) or {}
            names = (base.get("subject") or {}).get("names") or []
            held = base.get("earned_held") or {}
            for d, v in snap["about"].items():
                aside = ((base.get("doc_about") or {}).get(d) or {})
                if d in held:                        # cg334: kept on the Overview (a fact source, key, pinned, or over the cap)
                    continue
                if (aside.get("about") == "other" and aside.get("by") == "re-reading") or \
                        (names and not SJ.same_company(SJ.clean_name(v), names)):
                    docs.add(d)
        return {"count": len(docs), "documents": sorted(docs)}
    except Exception:  # noqa: BLE001
        return {"count": 0, "documents": []}


def _effect_text(S, field: str, value: str, base: Dict[str, Any], doc: str) -> Optional[str]:
    v = _norm(value)
    if field == "status" and v in EFFECT_STATUSES:
        t = "not chosen as a key document while a final version or another document covers the same ground"
        return t + ("; search lowers its passages a little (never removes them)" if v == "template" else "")
    if field == "about":
        aside = ((base or {}).get("doc_about") or {}).get(doc) or {}
        held = ((base or {}).get("earned_held") or {}).get(doc)
        if held:                                  # cg334: what keeps it, said where the value is shown
            return f"not set aside although re-reading found it is about {value}: {held}"
        if aside.get("about") == "other" and aside.get("by") == "re-reading":
            return f"set aside from the facts on the Overview: it is about {value}"
        return f"will be set aside from the facts on the Overview at the next build, if {value} is not this project's company"
    if field == "kind":
        return "its document type is used where the rules found none"
    if field == "period":
        return "its period is used to order it among versions and to say \"as of\", because it has no date of its own"
    return None


def details(S, doc: str) -> List[Dict[str, Any]]:
    """What re-reading noted about one document, for its details: [{field, value, earned, seen_in_passes, why,
    missing, effect, becauses}] where `effect` (when earned and the switch is on) is the sentence the page shows
    with "because re-reading found ... (seen in N passes)". Never a quote."""
    from . import rereading
    snap = snapshot(S)
    u = rereading.load(S)
    base: Dict[str, Any] = {}
    try:
        from .overview import view as OV
        base = OV.saved(S) or {}
    except Exception:  # noqa: BLE001
        pass
    out = []
    for field in FIELDS:
        r = (snap["values"].get(doc) or {}).get(field)
        if not r:
            continue
        n = r["seen_in_passes"]
        item = {"field": field, "value": r["value"], "earned": bool(r["earned"]), "applied": False,
                "seen_in_passes": n, "why": list(r["why"]), "missing": list(r["missing"]),
                "confirmed": bool(r["confirmed"]), "effect": None, "because": None}
        if r["earned"] and snap["on"]:
            eff = _effect_text(S, field, r["value"], base, doc)
            if eff:
                item["applied"] = not eff.startswith("not set aside")      # cg334: kept by guard_about
                item["effect"] = eff
                item["because"] = (f"because re-reading found {_found(field, r['value'])} "
                                   f"(seen in {n} pass{'es' if n != 1 else ''})")
        out.append(item)
    return out


def _found(field: str, value: str) -> str:
    v = _norm(value)
    if field == "status":
        return f"it is {STATUS_WORDS.get(v, v)}"
    if field == "about":
        return f"it is about {value}"
    if field == "kind":
        return f"its kind is {value}"
    if field == "period":
        return f"its period is {value}"
    return f"its {field} is {value}"


def notes_for_apps(S, cap: int = 400) -> str:
    """One line an AI app reads with the Overview: the documents an earned value marks "template", "draft" or
    "about <other company>". Empty when there are none or the switch is off. At most `cap` characters."""
    try:
        snap = snapshot(S)
        if not snap["on"]:
            return ""
        names = {}
        try:
            for r in S._store().document_register():
                names[r["doc_id"]] = str(r.get("source") or r["doc_id"])
        except Exception:  # noqa: BLE001
            pass
        bits: List[str] = []
        for doc in sorted(snap["status"]):
            bits.append(f"{names.get(doc, doc)} is a {snap['status'][doc]}")
        aff = set(affected(S)["documents"])
        for doc in sorted(snap["about"]):
            if doc in aff and doc not in snap["status"]:
                bits.append(f"{names.get(doc, doc)} is about {snap['about'][doc]}")
        if not bits:
            return ""
        head = "Re-reading found (checked by the app, the person can say it is not right): "
        line = head
        for i, b in enumerate(bits):
            add = ("; " if i else "") + b
            if len(line) + len(add) + 1 > cap:
                line += "…"
                break
            line += add
        return line
    except Exception:  # noqa: BLE001
        return ""


def note_for_document(S, doc: str) -> str:
    """The short note `read` shows at the top of a document: "template" / "draft" / "about X" for an earned value."""
    try:
        snap = snapshot(S)
        if not snap["on"]:
            return ""
        bits = []
        if doc in snap["status"]:
            bits.append(f"a {snap['status'][doc]}")
        if doc in affected(S)["documents"] and doc in snap["about"]:
            bits.append(f"about {snap['about'][doc]}")
        n = (snap["values"].get(doc) or {}).get("status", {}).get("seen_in_passes") or 0
        return ("re-reading found this is " + " and ".join(bits) + (f" (seen in {n} passes)" if n else "")) if bits else ""
    except Exception:  # noqa: BLE001
        return ""
