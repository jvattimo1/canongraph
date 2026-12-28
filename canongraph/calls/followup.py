"""cg317 part A — "Since the last call": did the things agreed on the last call happen?

Made WITHOUT a model, from the summaries already stored and the transcripts. For a call in a project:

    previous_call(S, doc_id)    the most recent EARLIER call of the same project that shares a person with
                                this one (same person by the project's own name matching), else, when
                                neither call carries a name, the most recent earlier call. Never another
                                project, never an unfiled call, never a call without a day.
    compute(S, doc_id)          the previous call's action items (written summary, else built-in), each
                                marked against THIS call's transcript and summary
    since_last(S, doc_id)       the stored result (`<call-summaries>/<key>.since.json`), recomputed when
                                either call's summary, either transcript or the previous call changes
    view_block(S, doc_id)       the block the page shows: the result with the person's own marks applied
    mark(S, prev, item, status) the person's own status of an item (done / open / dropped / None to clear)
    render_text(block)          the same block as plain text, for the notes an AI app reads

HOW A STATUS IS DECIDED (conservative: when unsure it is `mentioned`, never `done`)
  An item's KEY WORDS are its content words (stop words, short words and the owner's own name left out,
  a light stem so "agreements" meets "agreement"). A sentence COVERS the item when it holds, in the
  stem, either the owner (their name said in it, or they are the speaker) and at least two key words, or
  at least three key words. Sentences come from this call's transcript lines, then its summary's lines.
    done           a covering sentence that also holds a COMPLETION CUE and nothing that makes it unsure.
                   The cues are a closed English list (done, sent, shared, delivered, completed, finished,
                   uploaded, received, signed, resolved ...) and the past tense of the item's own verb
                   ("send" -> "sent"). Unsure = a negation ("not", "n't", "yet", "still"), a future or
                   a wish ("will", "going to", "need to", "by Friday", "tomorrow"), a condition ("if",
                   "once", "until"), or a question. Such a sentence is only `mentioned`.
    mentioned      a covering sentence without a completion cue, or an unsure one: still in progress.
                   (This call's own action items count here only: a repeated item is not a finished one.)
    not mentioned  nothing covers the item.
  `overdue` is set IN ADDITION when the item has a due date before this call's day and it is not done.
  Each status except "not mentioned" cites the minute of the sentence that decided it.

THE PERSON'S OWN STATUS wins over the code's and survives every recompute: it is kept per project, by the
EARLIER call's id and the item's id (`_since_marks.json`, like the person's ticks), so a rewritten summary
of either call changes nothing about it. A tick on the action item (the existing checkbox) counts as done.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import digest as D, render as R, service
from .model import parse_ts

MAX_ITEMS = 15
MARKS = ("done", "open", "dropped")
GROUPS = ("done", "open", "not_mentioned", "dropped")
_GENERIC = re.compile(r"^(?:speaker\s*\d*|others?|unknown(?: speaker)?|me|us|you|everyone|all|team)$", re.I)

_STOP = frozenset("""a an the and or but of to in on at for with from by as is are was were be been being it its this
that these those i we you they he she them us our your their my me do does did doing have has had will would can could
should shall may might must about into over under up down out so than then too very just also not no yes if when while
which who whom what how all any some more most other such only own same few each both per via get got make made let
there here again still now new old one two next last first back off""".split())

# the completion cues: a closed list, English
_CUES = frozenset("""done sent shared delivered completed finished uploaded received signed resolved submitted approved
confirmed booked paid filed fixed closed published returned drafted circulated reviewed checked forwarded emailed
mailed posted installed scheduled arranged organised organized prepared cleared settled wrapped delivered
dispatched provided gave given wrote written handed""".split())
_CUE_PHRASES = ("taken care of", "went out", "came through", "all set", "got back", "has arrived", "have arrived",
                "came in", "is in place", "was sorted", "is sorted")
_IRREGULAR = {"send": ("sent",), "write": ("wrote", "written"), "give": ("gave", "given"), "make": ("made",),
              "take": ("took", "taken"), "pay": ("paid",), "buy": ("bought",), "find": ("found",),
              "bring": ("brought",), "hold": ("held",), "get": ("got", "gotten"), "do": ("did", "done"),
              "build": ("built",), "sign": ("signed",), "share": ("shared",), "meet": ("met",),
              "tell": ("told",), "say": ("said",), "set": ("settled",), "run": ("ran",), "put": ("placed",)}

# what makes a sentence unsure: a negation, the future or a wish, a condition
_UNSURE = re.compile(
    r"\b(?:not|never|no|nothing|nobody|none|without|yet|still|will|won't|wont|going to|gonna|plan(?:s|ned|ning)? to|"
    r"need(?:s|ed)? to|needs|should|shall|would|could|can|cannot|might|may|must|supposed|ought|if|once|until|unless|"
    r"before|after|whenever|tomorrow|tonight|soon|later|waiting|awaiting|pending|expect(?:s|ed|ing)?|hope(?:s|d)?|"
    r"try(?:ing)?|let me|hold off|delayed|slipped|postponed|by (?:mon|tue|wed|thu|fri|sat|sun)\w*|next (?:week|month|"
    r"quarter|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|end of (?:the )?(?:week|month|day)|"
    r"\w+n't|\w+'ll|\w+'d)\b", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+")
_TOKEN = re.compile(r"[a-z0-9]+")
_LOCK = threading.Lock()


# ── words ────────────────────────────────────────────────────────────────────────────────────

def _plain(t: Any) -> str:
    return str(t or "").replace("**", "").replace("’", "'").replace("‘", "'")


def _stem(w: str) -> str:
    if len(w) > 5 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 6 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 5 and w.endswith("ed"):
        return w[:-2]
    if len(w) > 4 and w.endswith("es"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _tokens(text: str) -> List[str]:
    return _TOKEN.findall(_plain(text).casefold().replace("'s ", " "))


def _name_tokens(name: Any) -> set:
    return {t for t in _tokens(str(name or "")) if len(t) >= 3 and t not in _STOP}


def _content(text: str, drop: set) -> set:
    out = set()
    for t in _tokens(text):
        if t in _STOP or t in drop or (len(t) < 3 and not any(c.isdigit() for c in t)):
            continue
        out.add(_stem(t))
    return out


def _verb_of(text: str, drop: set) -> Optional[str]:
    for t in _tokens(text):
        if t in drop or t in _STOP or t in ("to", "will"):
            continue
        return t
    return None


def _pasts(verb: Optional[str]) -> set:
    if not verb or len(verb) < 3:
        return set()
    out = set(_IRREGULAR.get(verb, ()))
    if verb.endswith("e"):
        out.add(verb + "d")
    elif re.search(r"[^aeiou][aeiou][bdgmnprt]$", verb):
        out.add(verb + verb[-1] + "ed")
        out.add(verb + "ed")
    elif verb.endswith("y") and verb[-2:-1] not in "aeiou":
        out.add(verb[:-1] + "ied")
    else:
        out.add(verb + "ed")
    return out


def _has_cue(sentence: str, extra: set) -> bool:
    low = _plain(sentence).casefold()
    toks = set(_tokens(low))
    return bool(toks & (_CUES | extra)) or any(p in low for p in _CUE_PHRASES)


def _unsure(sentence: str) -> bool:
    s = _plain(sentence).strip()
    return s.endswith("?") or bool(_UNSURE.search(s))


# ── judging one item against this call ───────────────────────────────────────────────────────

def _units(lines: List[Dict[str, Any]], summary: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every sentence of this call that can decide an item: the transcript's, then the summary's."""
    out: List[Dict[str, Any]] = []
    for t in lines:
        for s in _SENT.split(str(t.get("text") or "")):
            if s.strip():
                out.append({"text": s.strip(), "ts": t.get("ts"), "speaker": t.get("speaker"), "kind": "transcript"})
    for key in ("takeaways", "context", "overview", "highlights", "decisions", "positions", "open_questions"):
        for x in summary.get(key) or []:
            if isinstance(x, dict) and x.get("text"):
                for s in _SENT.split(_plain(x["text"])):
                    if s.strip():
                        out.append({"text": s.strip(), "ts": x.get("ts"), "speaker": x.get("speaker"), "kind": "summary",
                                    "no_done": key == "open_questions"})
    for tp in summary.get("topics") or []:
        for p in (tp or {}).get("points") or []:
            if isinstance(p, dict) and p.get("text"):
                for s in _SENT.split(_plain(p["text"])):
                    if s.strip():
                        out.append({"text": s.strip(), "ts": p.get("ts"), "speaker": p.get("speaker"), "kind": "summary"})
    for a in summary.get("action_items") or []:
        if isinstance(a, dict) and a.get("text"):                # a repeated item is still open, never finished
            out.append({"text": _plain(a["text"]), "ts": a.get("ts"), "speaker": a.get("owner"), "kind": "summary",
                        "no_done": True})
    return out


def judge(item: Dict[str, Any], units: List[Dict[str, Any]]) -> Tuple[str, Optional[str]]:
    """(status, cited minute) of one earlier action item against this call: done | mentioned | not mentioned."""
    owner = " ".join(str(item.get("owner") or "").split())
    drop = _name_tokens(owner)
    words = _content(str(item.get("text") or ""), drop)
    if not words:
        return "not mentioned", None
    cues = _pasts(_verb_of(_plain(item.get("text")), drop))
    best_done: Optional[Tuple[int, int, str]] = None
    best_ment: Optional[Tuple[int, int, str]] = None
    for i, u in enumerate(units):
        toks = _tokens(u["text"])
        n = len({_stem(t) for t in toks} & words)
        if n < 2:
            continue
        spoke = bool(owner) and bool(drop & _name_tokens(u.get("speaker")))
        named = bool(drop & set(toks))
        covered = ((spoke or named) and n >= 2) or n >= 3
        if not covered:
            continue
        ts = u.get("ts") if isinstance(u.get("ts"), str) else None
        if u.get("kind") == "transcript" and not ts:
            continue
        if (not u.get("no_done") and _has_cue(u["text"], cues) and not _unsure(u["text"])):
            if best_done is None or n > best_done[0]:
                best_done = (n, -i, ts or "")
        if best_ment is None or n > best_ment[0]:
            best_ment = (n, -i, ts or "")
    if best_done is not None:
        return "done", best_done[2] or None
    if best_ment is not None:
        return "mentioned", best_ment[2] or None
    return "not mentioned", None


# ── the project's calls, in time order ───────────────────────────────────────────────────────

def _me(S) -> set:
    out = {"me"}
    try:
        from . import recording
        n = " ".join(str(recording.settings().get("user_name") or "").split()).casefold()
        if n:
            out.add(n)
    except Exception:  # noqa: BLE001
        pass
    return out


def project_calls(S) -> List[Dict[str, Any]]:
    """The project's own calls: [{doc_id, title, day, started, people}], oldest first. A call without a day
    is left out (it cannot be put in order)."""
    store = S._store()
    docs = service.person_call_documents(store, getattr(S._resolved(), "name", None))
    dates = service._dates(store) if docs else {}
    rows = []
    for d in docs:
        call = d["extraction_meta"]["call"]
        dd = dates.get(d["doc_id"])
        day = (dd or {}).get("day") if isinstance(dd, dict) else None
        if not day and isinstance(call.get("started_at"), str):
            day = call["started_at"][:10]
        names = []
        for p in call.get("participants") or []:
            n = p.get("name") if isinstance(p, dict) else p
            if isinstance(n, str) and n.strip():
                names.append(" ".join(n.split()))
        rows.append({"doc_id": d["doc_id"], "title": service._title_of(S, d["doc_id"], call), "day": day,
                     "started": call.get("started_at") if isinstance(call.get("started_at"), str) else "",
                     "participants": names})
    rows = [r for r in rows if r["day"]]
    rows.sort(key=lambda r: (r["day"], r["started"] or "", r["doc_id"]))
    return rows


def _text_of(S, doc_id: str) -> str:
    doc = S._store().get_document(doc_id) or {}
    return doc.get("text") or ""


def _person_keys(S, names: List[str]) -> set:
    """One key per person: the memory's own entity when the name is exactly (or by alias) a known person,
    else the name folded. 'Speaker 2', 'Me' and the recording person are no names."""
    me = _me(S)
    ld = None
    try:
        ld = S._link_dictionary()
    except Exception:  # noqa: BLE001
        pass
    out = set()
    clean = [" ".join(n.split()) for n in names if isinstance(n, str) and n.strip()]
    clean = [n for n in clean if not _GENERIC.match(n) and n.casefold() not in me]
    hits: Dict[str, str] = {}
    if ld is not None and clean:
        try:
            from . import people as PE
            for row in PE.resolve_participants(ld, [{"name": n} for n in clean]):
                if row.get("match") == "exact" and row.get("entity_id"):
                    hits[row["name"].casefold()] = "e:" + str(row["entity_id"])
        except Exception:  # noqa: BLE001
            pass
    for n in clean:
        out.add(hits.get(n.casefold()) or "n:" + n.casefold())
    return out


def names_of(S, row: Dict[str, Any], text: Optional[str] = None) -> set:
    """Everyone a call names: its participants and the speakers of its transcript."""
    names = list(row.get("participants") or [])
    t = text if text is not None else _text_of(S, row["doc_id"])
    names += [x["speaker"] for x in R.parse_rendered(t) if x.get("speaker")]
    return _person_keys(S, names)


def previous_call(S, doc_id: str, calls: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    calls = calls if calls is not None else project_calls(S)
    me = next((r for r in calls if r["doc_id"] == doc_id), None)
    if me is None:
        return None
    key = (me["day"], me["started"] or "")
    earlier = [r for r in calls if (r["day"], r["started"] or "") < key]
    if not earlier:
        return None
    mine = names_of(S, me)
    if mine:
        for r in reversed(earlier):                               # the most recent first: a call sharing a person
            if mine & names_of(S, r) and items_of(S, r):
                return r
    # Seen on a real project: one call's speakers were never named, the other's were, and an agenda filed as
    # a call sat between them. Without a shared person the previous call is the most recent earlier call of
    # the project that has action items to follow up (one project is one thread far more often than not).
    for r in reversed(earlier):
        if items_of(S, r):
            return r
    return None


# ── the previous call's items ────────────────────────────────────────────────────────────────

def _summary_of(S, row: Dict[str, Any], text: str) -> Dict[str, Any]:
    from . import summary
    rec = summary.stored(S, row["doc_id"])
    sm = (rec or {}).get("summary") if rec else None
    if isinstance(sm, dict) and (rec or {}).get("engine") != "rules":
        return sm
    # Seen on a real project: the built-in summary's "action items" are sentences picked from the transcript
    # by cue words, and following them up produced confident nonsense ("done" on an unrelated line). Only a
    # WRITTEN summary's action items are followed up; a call that has none yet gives no block.
    return {}


def items_of(S, row: Dict[str, Any], text: Optional[str] = None) -> List[Dict[str, Any]]:
    """A call's action items, one per id: {id, text, owner, due, due_date, ts}."""
    from . import summary
    t = text if text is not None else _text_of(S, row["doc_id"])
    sm = _summary_of(S, row, t)
    out = []
    for iid, a in summary.keyed_items(sm.get("action_items") or []):
        if not a.get("text"):
            continue
        due_date = a.get("due_date")
        if not due_date and a.get("due"):
            d = summary.resolve_due(a.get("due"), row["day"])
            due_date = d.isoformat() if d else None
        out.append({"id": iid, "text": _plain(a["text"]), "owner": a.get("owner"),
                    "due": a.get("due"), "due_date": due_date if _iso(due_date) else None,
                    "ts": a.get("ts") if isinstance(a.get("ts"), str) else None})
    return out[:MAX_ITEMS]


def _iso(v: Any) -> bool:
    return isinstance(v, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v))


def compute(S, doc_id: str, calls: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """{call: {id, title, date}, items: [{id, text, owner, due, due_date, status, ts?, prev_ts, overdue}]}
    or None when the call has no previous related call (or it had no action items)."""
    calls = calls if calls is not None else project_calls(S)
    this = next((r for r in calls if r["doc_id"] == doc_id), None)
    prev = previous_call(S, doc_id, calls) if this else None
    if this is None or prev is None:
        return None
    t_this, t_prev = _text_of(S, doc_id), _text_of(S, prev["doc_id"])
    items = items_of(S, prev, t_prev)
    if not items:
        return None
    units = _units(R.parse_rendered(t_this), _summary_of(S, this, t_this))
    out = []
    for it in items:
        status, ts = judge(it, units)
        overdue = bool(it["due_date"]) and it["due_date"] < this["day"] and status != "done"
        row = {"id": it["id"], "text": it["text"], "owner": it["owner"], "due": it["due"], "due_date": it["due_date"],
               "status": status, "overdue": overdue, "prev_ts": it["ts"]}
        if ts:
            row["ts"] = ts
        out.append(row)
    return {"call": {"id": prev["doc_id"], "title": prev["title"], "date": prev["day"]}, "items": out}


# ── stored with the call's summary; recomputed when either side changes ──────────────────────

def _dir(S) -> Optional[Path]:
    from . import summary
    return summary._dir(S)


def _sidecar(d: Path, doc_id: str) -> Path:
    from . import summary
    return d / f"{summary._key(doc_id)}.since.json"


SINCE_VERSION = "items-v2"   # bump when what the cached list holds changes (v2: action ids by owner, s1c)


def _sig(S, this: Dict[str, Any], prev: Dict[str, Any]) -> str:
    from . import summary
    h = hashlib.sha1(SINCE_VERSION.encode())
    for r in (this, prev):
        h.update(r["doc_id"].encode())
        h.update(_text_of(S, r["doc_id"]).encode())
        rec = summary.stored(S, r["doc_id"])
        h.update(json.dumps((rec or {}).get("summary"), sort_keys=True, default=str).encode())
        h.update(str(r["day"]).encode())
    return h.hexdigest()[:20]


def since_last(S, doc_id: str, write: bool = True) -> Optional[Dict[str, Any]]:
    """The code's own result, from the sidecar when neither call has changed since, else recomputed (and
    stored). The person's marks are NOT in it: they are applied by `view_block`."""
    calls = project_calls(S)
    this = next((r for r in calls if r["doc_id"] == doc_id), None)
    if this is None:
        return None
    prev = previous_call(S, doc_id, calls)
    d = _dir(S)
    side = _sidecar(d, doc_id) if d is not None else None
    if prev is None:
        if side is not None and write:
            try:
                side.unlink()
            except OSError:
                pass
        return None
    sig = _sig(S, this, prev)
    if side is not None:
        try:
            got = json.loads(side.read_text(encoding="utf-8"))
            if isinstance(got, dict) and got.get("sig") == sig and isinstance(got.get("since_last"), dict):
                return got["since_last"]
        except (OSError, ValueError):
            pass
    res = compute(S, doc_id, calls)
    if write and side is not None:
        from ..private_fs import write_private
        if res is None:
            try:
                side.unlink()
            except OSError:
                pass
        else:
            write_private(side, json.dumps({"doc_id": doc_id, "sig": sig, "since_last": res}, ensure_ascii=False))
    return res


def refresh(S, doc_id: str) -> None:
    """After a summary is stored: this call's result is made again (never raises)."""
    try:
        since_last(S, doc_id, True)
    except Exception:  # noqa: BLE001 - a bonus; the summary stands
        pass


# ── the person's own status ──────────────────────────────────────────────────────────────────

def _marks_path(d: Path) -> Path:
    return d / "_since_marks.json"


def read_marks(S) -> Dict[str, Dict[str, Dict[str, Any]]]:
    d = _dir(S)
    if d is None:
        return {}
    try:
        obj = json.loads(_marks_path(d).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return obj if isinstance(obj, dict) else {}


def drop_marks(data_dir: Optional[str], doc_id: str, failed: Optional[list] = None) -> bool:
    """cg340: a forgotten call's entries leave the marks file, the others stay. The file is written whole to a
    temp file and then moved over the old one, so a failure leaves the old file whole. Never raises.
    s4: `failed`, when given, gets "failed" appended when the file is there but could not be read or
    rewritten (not the same as nothing to drop)."""
    if not data_dir or not doc_id:
        return False
    path = _marks_path(Path(data_dir) / "call-summaries")
    tmp = None
    try:
        with _LOCK:
            try:
                marks = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return False
            except (OSError, ValueError):
                if failed is not None:
                    failed.append("failed")
                return False
            if not isinstance(marks, dict):
                return False
            keep = {k: v for k, v in marks.items() if k != doc_id}
            if len(keep) == len(marks):
                return False
            import os
            import tempfile
            fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".marks-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(keep, ensure_ascii=False))
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
            tmp = None
            return True
    except Exception:  # noqa: BLE001 - the forget goes on
        if failed is not None:
            failed.append("failed")
        return False
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except Exception:  # noqa: BLE001
                pass


def mark(S, prev_id: str, item: str, status: Optional[str]) -> Dict[str, Any]:
    """The person sets (done / open / dropped) or clears (None) the status of one item of an earlier call."""
    if status is not None and status not in MARKS:
        raise ValueError("status must be done, open or dropped")
    d = _dir(S)
    if d is None:
        raise LookupError("no memory is open")
    from . import summary
    rec_calls = {r["doc_id"]: r for r in project_calls(S)}
    if prev_id not in rec_calls:
        raise LookupError(f"no call {prev_id!r}")
    ids = {i["id"] for i in items_of(S, rec_calls[prev_id])}
    if item not in ids:
        raise ValueError("this call has no such action item")
    from ..private_fs import write_private
    with _LOCK:
        marks = read_marks(S)
        per = marks.setdefault(prev_id, {})
        if status is None:
            per.pop(item, None)
            if not per:
                marks.pop(prev_id, None)
        else:
            per[item] = {"status": status, "at": int(time.time())}
        write_private(_marks_path(d), json.dumps(marks, ensure_ascii=False))
    return {"call": prev_id, "item": item, "status": status}


def shown_of(row: Dict[str, Any], hand: Optional[str], ticked: bool) -> str:
    """The group an item is shown in: the person's mark, else their tick, else the code's status."""
    if hand == "done":
        return "done"
    if hand == "open":
        return "open"
    if hand == "dropped":
        return "dropped"
    if ticked:
        return "done"
    return {"done": "done", "mentioned": "open"}.get(row.get("status") or "", "not_mentioned")


def view_block(S, doc_id: str) -> Optional[Dict[str, Any]]:
    """What the page shows for a call: {call, items: [... shown, mark, status, overdue, ts], counts}."""
    res = since_last(S, doc_id)
    if not res:
        return None
    from . import summary
    prev_id = res["call"]["id"]
    marks = read_marks(S).get(prev_id, {})
    ticks = summary.ticks(S, prev_id)
    items = []
    for it in res["items"]:
        hand = (marks.get(it["id"]) or {}).get("status")
        tk = bool(ticks.get(it["id"]))
        row = dict(it, mark=hand if hand in MARKS else None, ticked=tk)
        row["shown"] = shown_of(it, row["mark"], tk)
        row["overdue"] = bool(it.get("overdue")) and row["shown"] not in ("done", "dropped")
        items.append(row)
    counts = {g: sum(1 for i in items if i["shown"] == g) for g in GROUPS}
    return {"call": res["call"], "items": items, "counts": counts}


HEADS = (("done", "Done"), ("open", "Still open"), ("not_mentioned", "Not mentioned"), ("dropped", "Dropped"))


def render_text(block: Optional[Dict[str, Any]]) -> str:
    """The block as plain text (the notes an AI app reads): grouped, each line with its minute."""
    if not block or not block.get("items"):
        return ""
    c = block["call"]
    out = [f"Since the last call ({c.get('date')}, {c.get('title')})"]
    for g, head in HEADS:
        rows = [i for i in block["items"] if i["shown"] == g]
        if not rows:
            continue
        out.append(head)
        for i in rows:
            who = f"{i['owner']}: " if i.get("owner") else ""
            bits = []
            if i.get("due"):
                bits.append(f"due {i['due_date'] or i['due']}")
            if i.get("overdue"):
                bits.append("overdue")
            if i.get("mark"):
                bits.append(f"marked {i['mark']} by hand")
            elif i.get("ticked"):
                bits.append("ticked by hand")
            elif i.get("status") == "mentioned":
                bits.append("mentioned, no sign it is finished")
            at = f" [{i['ts']}]" if i.get("ts") and not i.get("mark") else ""
            out.append(f"- {who}{i['text']}" + (f" ({', '.join(bits)})" if bits else "") + at)
    return "\n".join(out)
