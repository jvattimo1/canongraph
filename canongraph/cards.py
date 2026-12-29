"""Memory cards: one short page per memory, so a question asked in one memory can check every other
memory cheaply and open one only when it matters — the way a person recalls a past project.

A card is written when the memory is READ (reading.py), never when a question is asked: what kind
of project it is, a summary, its workstreams, key figures and decisions (each quoted from a
document), and the names of the things it is about. It lives beside the reading brief, at
`<memory>/reading/card.json`, so checking every card opens no memory at all.

At question time (`notes`): every other memory's card is matched against the question — a name
the card knows, the project kind, or a pattern question ("usually", "past projects") about this
memory's own kind — and only the few that match are searched, keyword-only and read-only, for a
handful of passages. A LINKED memory (a project and its add-on acquisition) is always checked.

A person can correct the kind (`set_kind`) and link memories (`link`); a later read keeps both.
"""
from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

CARD_FILE = "card.json"
KINDS = ("carveout", "cost takeout", "add-on acquisition", "acquisition diligence", "sell-side",
         "integration", "operating review", "other")
CHOICES = KINDS[:-1] + ("client account", "other")       # what a person may set; reading picks one of KINDS
# other ways people write a kind
_KIND_WORDS = {
    "carveout": ("carveout", "carve-out", "carve out"),
    "cost takeout": ("cost takeout", "cost take-out", "cost take out", "cost reduction", "cost savings",
                     "cost-out", "cost out"),
    "add-on acquisition": ("add-on", "add on", "bolt-on", "bolt on", "tuck-in"),
    "acquisition diligence": ("diligence", "buy-side", "buy side"),
    "sell-side": ("sell-side", "sell side", "vendor diligence"),
    "integration": ("integration", "post-merger", "pmi"),
    "operating review": ("operating review", "value creation"),
    # cg374: a client account kept as a project. Not one of reading's KINDS (reading never picks it): a
    # person sets it on the project map ("Client account"), and every way of writing it is one family.
    "account": ("account", "client account", "key account", "account plan"),
}
# cg372: TWO lists name a project's kind. Reading picks one of KINDS above ("carveout"); a person picks
# on the project map from its own, longer list or types their own ("Carve-out / separation",
# projectmap.STARTER_KINDS). Compared as text they never met, so "have we seen this on other projects
# of this kind?" skipped every project whose kind a person had set. Both are read as a FAMILY: the
# reading kind a map kind belongs to, else the kind's own text, folded.
_MAP_FAMILY = {
    "technology due diligence": "acquisition diligence",
    "commercial due diligence": "acquisition diligence",
    "vendor due diligence (sell-side)": "sell-side",
    "carve-out / separation": "carveout",
    "merger integration": "integration",
    "cost take-out": "cost takeout",
}


def _fold_kind(kind: Any) -> str:
    return " ".join(str(kind or "").casefold().split())


def kind_family(kind: Any) -> Optional[str]:
    """The family a kind belongs to, or None for no kind / "other". A reading kind is its own family; a
    starter kind of the map maps to one where the two lists mean the same thing; any other text (a
    kind the person typed) is a family of its own, unless it is just another way of writing a reading
    kind ("Carve out", "bolt-on")."""
    k = _fold_kind(kind)
    if not k or k == "other":
        return None
    if k in KINDS:
        return k
    if k in _MAP_FAMILY:
        return _MAP_FAMILY[k]
    for fam, words in _KIND_WORDS.items():
        if k in words:
            return fam
    return k


def same_kind(a: Any, b: Any) -> bool:
    fa = kind_family(a)
    return fa is not None and fa == kind_family(b)


_ELSEWHERE = re.compile(r"\b(other|another|past|previous|prior|earlier|our)\b", re.I)
_PATTERN = re.compile(r"\b(usually|typically|typical|normally|past|previous|"
                      r"prior|across|benchmark|compare|comparable|precedent|in general|pattern|"
                      r"how long do|how much do|what do .* tend)\b", re.I)
MAX_MEMORIES = 3
# cg92 — WHICH MEMORIES MAY BE OPENED FROM WHICH. Projects are often different clients' work, and
# a passage from one must not turn up in an answer about another unless a person meant it to.
#   linked   (the default) only memories a person LINKED to this one are checked, and only they
#            may check it
#   open     this project may be drawn on by, and may draw on, every other project that is also
#            open — by a name, the project kind, or a pattern question ("usually", "past projects")
#   off      walled: never opened from another memory and never opens another, linked or not
SHARES = ("linked", "open", "off")
SHARE_DEFAULT = "linked"
# cg344 - the project map's per-project facts live on the card (so they travel with the project):
#   status  "active" (default) or "closed". A DISPLAY FACT ONLY. A closed project keeps its data,
#           its links and its sharing setting, and questions in a linked project still reach it
#           exactly as before: nothing in `related`, `may_open` or `link` reads this field.
#   note    one short line of the person's own words
STATUSES = ("active", "closed")
STATUS_DEFAULT = "active"
KIND_CHARS = 60
NOTE_CHARS_MAX = 280
THEME_MIN = 0.65                  # a card theme this close to the question…
THEME_GAP = 0.05                  # …and clearly closer than anything on this project's own card
PASSAGES_EACH = 2
NOTE_CHARS = 1500
SUMMARY_CHARS = 600


# ── where cards live ────────────────────────────────────────────────────────────────────────────

def path_for(name: str) -> Path:
    from .profile import profile_dir
    return Path(profile_dir(name)) / "reading" / CARD_FILE


def own_path(S) -> Optional[Path]:
    """This memory's own card, beside its reading brief (works for any data folder)."""
    from .reading import _dir
    d = _dir(S)
    return d / CARD_FILE if d else None


_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def load(name: str) -> Optional[Dict[str, Any]]:
    return _load(path_for(name))


def own(S) -> Optional[Dict[str, Any]]:
    p = own_path(S)
    return _load(p) if p else None


def _load(p: Path) -> Optional[Dict[str, Any]]:
    try:
        mt = p.stat().st_mtime
    except OSError:
        return None
    hit = _CACHE.get(str(p))
    if hit and hit[0] == mt:
        return hit[1]
    try:
        card = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(card, dict):
        return None
    _CACHE[str(p)] = (mt, card)
    return card


def save(name: str, card: Dict[str, Any]) -> None:
    _save(path_for(name), card)


def _save(p: Path, card: Dict[str, Any]) -> None:
    """cg346: a unique temp name per write (two writers sharing one `.tmp` could interleave into a
    broken card, and a card that does not parse reads as sharing "linked"), owner-only, synced,
    then renamed into place."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(card, indent=1, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


_WRITE_LOCK = threading.RLock()
_HELD = threading.local()


@contextlib.contextmanager
def writing(near: Optional[Path] = None):
    """cg346: one card read-modify-write at a time, across this process's threads (RLock) and across
    processes (flock on `<CANONGRAPH_HOME>/.cards.lock`), so a note saved while an unlink runs cannot
    write back the `linked` list it read before the unlink (a link nobody gave, back again)."""
    with _WRITE_LOCK:
        if getattr(_HELD, "depth", 0):           # already held by this thread: flock is not re-entrant
            _HELD.depth += 1
            try:
                yield
            finally:
                _HELD.depth -= 1
            return
        fh = None
        _HELD.depth = 1
        try:
            try:
                from canongraph import osport as fcntl
                if near is not None:
                    # a card written for a bound engine sits at <home>/<project>/reading/card.json: the lock
                    # is that home's (the same file as below in the app), never some other home's
                    home = str(Path(near).parent.parent.parent)
                else:
                    from .profile import canongraph_home
                    home = canongraph_home()
                    os.makedirs(home, exist_ok=True)
                fh = open(os.path.join(home, ".cards.lock"), "a+")
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):
                if fh is not None:
                    fh.close()
                fh = None                    # no flock: the thread lock still holds
            yield
        finally:
            if fh is not None:
                try:
                    from canongraph import osport as fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except (ImportError, OSError):
                    pass
                fh.close()
            _HELD.depth = 0


def all_cards() -> Dict[str, Dict[str, Any]]:
    from .profile import list_profiles
    out: Dict[str, Dict[str, Any]] = {}
    for n in list_profiles():
        c = load(n)
        if c:
            out[n] = c
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _keep_person(prev: Optional[Dict[str, Any]], card: Dict[str, Any]) -> Dict[str, Any]:
    """A person's kind and links survive every rewrite of the card."""
    prev = prev or {}
    if prev.get("kind_by") == "person":
        card["kind"], card["kind_by"] = prev.get("kind"), "person"
        card["kind_reason"] = prev.get("kind_reason") or "set by you"
    card["linked"] = list(prev.get("linked") or [])
    for k in ("reads", "read_by"):                # cg348: one-way links survive a rewrite too
        if prev.get(k):
            card[k] = list(prev[k])
    if prev.get("share") in SHARES:
        card["share"] = prev["share"]
    if prev.get("status") in STATUSES:            # cg344: a person's status and note survive too
        card["status"] = prev["status"]
    if prev.get("note"):
        card["note"] = prev["note"]
    if prev.get("carry_pending"):                 # cg373: a kind that became known and is not yet acted on
        card["carry_pending"] = True
    return card


# ── writing a card ──────────────────────────────────────────────────────────────────────────────

def _names(S) -> List[List[str]]:
    """[[name, other names…]] the memory is about: what reading mapped, else the tagger's names."""
    out: List[List[str]] = []
    try:
        from . import readmap
        for t in readmap.things(S):
            out.append([t["name"]] + [a for a in (t.get("aliases") or []) if a != t["name"]])
    except Exception:  # noqa: BLE001
        pass
    if out:
        return out[:80]
    try:
        from . import readmap, reading
        # cg193: only the ids are needed. `reading.documents` builds every document's text AND the
        # text of all its tables; on a new project of workbooks that was 559 s for one card request
        # (and three threads did it at once), to get a list of ids.
        ids = [d["doc_id"] for d in S._store().current_documents() if not reading._skip(d)]
        count: Dict[str, int] = {}
        for rows in readmap.hints_for(S, ids).values():
            for name, _typ, n in rows:
                count[name] = count.get(name, 0) + int(n)
        # the tagger's names are noisier than a read's: only longer ones a question could mean
        return [[n] for n, _ in sorted(count.items(), key=lambda x: -x[1]) if len(n) >= 5][:40]
    except Exception:  # noqa: BLE001
        return []


def _with_code_name(memory: str, names: List[List[str]]) -> List[List[str]]:
    """The memory's own name is how people point at it ("on Tundra"): always a name on its card."""
    short = re.sub(r"^project[\s_-]*", "", memory, flags=re.I).strip()
    own = [n for n in dict.fromkeys([memory, f"Project {short}", short]) if len(n) >= 4]
    return [own] + [g for g in names if not any(n.casefold() in {o.casefold() for o in own} for n in g)]


def basic(S, name: str) -> Dict[str, Any]:
    """A card with no model call: the documents and the names in them (a memory never read)."""
    s = S._store()
    docs = [d.get("source") or d["doc_id"] for d in s.current_documents()]
    return {"memory": name, "kind": None, "kind_by": None, "kind_reason": "", "summary": "",
            "workstreams": [], "figures": [], "decisions": [], "names": _with_code_name(name, _names(S)),
            "documents": len(docs), "sources": docs[:40], "by": "basic", "updated": _now()}


def ensure(S, name: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Give a memory a card if it has none, or refresh the names of one no read has written."""
    p = own_path(S)
    if p is None:
        return None
    name = name or p.parent.parent.name
    prev = _load(p)
    if prev and prev.get("by") == "reading":
        return prev
    card = _keep_person(prev, basic(S, name))
    if prev and {k: prev.get(k) for k in ("names", "documents")} == {k: card[k] for k in ("names", "documents")}:
        return prev
    with writing(p):                     # cg346: the person's links/sharing as they are NOW, not as read above
        card = _keep_person(_load(p), card)
        _save(p, card)
    return card


def card_prompt(name: str, docs: List[Dict[str, Any]], things: List[Dict[str, Any]],
                links: List[str], conflicts: List[str], prev: Optional[Dict[str, Any]]) -> str:
    """One call over what reading already found (not the documents again)."""
    lines = [f"You are writing the project card for a memory named {name!r}: a short page another",
             "project's questions will check to decide whether this project is worth looking at.",
             "Use only what is given below. Answer with JSON only:",
             '{"kind": one of ' + json.dumps(list(KINDS)) + ', "kind_reason": "<one sentence>",',
             ' "summary": "<3-5 sentences: what the project is, who the parties are, what is being decided>",',
             ' "workstreams": ["<short label>", ...],',
             ' "figures": [{"what": "<measure>", "value": "<as written>", "as_of": "<date or period if stated>",',
             '              "doc": "<doc id>", "quote": "<exact words from that document>"}],',
             ' "decisions": [{"what": "<a decision, recommendation or outcome>", "doc": "<doc id>",',
             '                "quote": "<exact words from that document>"}],',
             ' "names": [{"name": "<as written>", "aliases": ["<other ways the documents write it>"]}]}',
             "names: up to 25 things distinctive to THIS project that a question about it would name: the",
             "project code name, the companies (buyer, seller, target, advisers), key systems, vendors and sites.",
             "Never generic terms (EBITDA, TSA, agreement, IT, finance, a month); each must appear in the documents.",
             "At most 12 figures and 8 decisions, the ones a later similar project would want to compare.",
             "Every quote must be copied exactly from the document text given; anything else is dropped.",
             "", "<documents>"]
    ranked = sorted(docs, key=_weight)
    each = max(800, min(DIGEST_CHARS, TOTAL_CHARS // max(1, len(docs))))
    used, left = 0, []
    for d in ranked:
        tag = f'<doc id="{d["doc_id"]}" source="{d["source"]}">'
        room = TOTAL_CHARS - used - len(tag) - 8
        if room < 800:
            left.append(d["source"])
            continue
        body = _digest(d["text"], min(each, room))
        used += len(tag) + len(body) + 8
        lines += [tag, body, "</doc>"]
    lines.append("</documents>")
    if left:
        names = "; ".join(left)
        lines.append(f"<also_holds count=\"{len(left)}\">" + _clip(names, 4000) + "</also_holds>")
    if things:
        lines.append("<things>")
        for t in things[:60]:
            also = [a for a in (t.get("aliases") or []) if a != t["name"]]
            lines.append(f"- {t['name']}" + (f" (also {', '.join(also)})" if also else "")
                         + (f": {t.get('about')}" if t.get("about") else ""))
        lines.append("</things>")
    if links:
        lines.append("<links>\n" + "\n".join(f"- {x}" for x in links[:30]) + "\n</links>")
    if conflicts:
        lines.append("<disagreements>\n" + "\n".join(f"- {x}" for x in conflicts[:12]) + "\n</disagreements>")
    if prev and prev.get("kind_by") == "person":
        lines.append(f"The person says this project is a {prev.get('kind')}.")
    return "\n".join(lines)


_SUMMARY_DOC = re.compile(r"diligence|\bdd\b|\bfdd\b|\bvdd\b|findings|\bcim\b|playbook|analysis|overview|"
                          r"presentation|summary|memo|model|\btsa\b|standalone|carve|separation|synerg|"
                          r"process letter|notes|call|transcript|plan|report|deck", re.I)


def _weight(d: Dict[str, Any]) -> Tuple[int, int]:
    """Documents that describe the project first (diligence, CIM, playbook, calls); contracts last."""
    return (0 if _SUMMARY_DOC.search(str(d.get("source") or d.get("doc_id") or "")) else 1, -len(d.get("text") or ""))


DIGEST_CHARS = 6000
TOTAL_CHARS = 120_000             # ~30k tokens whatever the memory's size


def _digest(text: str, limit: int = DIGEST_CHARS) -> str:
    """The start of a document and the lines that carry figures — enough to quote, not the whole."""
    cut = min(2500, limit // 2)
    head = text[:cut]
    rest = [ln.strip() for ln in text[cut:].splitlines()
            if re.search(r"\d", ln) and 12 <= len(ln.strip()) <= 300]
    out = head
    for ln in rest:
        if len(out) + len(ln) + 1 > limit:
            break
        out += "\n" + ln
    return out


def check_card(obj: Dict[str, Any], docs: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], int]:
    """Keep only quoted figures and decisions; a kind outside the list is 'other'."""
    from .reading import _locate
    by_id = {d["doc_id"]: d for d in docs}
    dropped = 0

    def quoted(x: Any) -> bool:
        if not isinstance(x, dict):
            return False
        d = by_id.get(str(x.get("doc") or ""))
        return bool(d and x.get("quote") and _locate(d["text"], str(x["quote"])))

    figs, decs = [], []
    for f in obj.get("figures") or []:
        if quoted(f) and f.get("what") and f.get("value"):
            figs.append({k: str(f.get(k) or "")[:200] for k in ("what", "value", "as_of", "doc", "quote")})
        else:
            dropped += 1
    for x in obj.get("decisions") or []:
        if quoted(x) and x.get("what"):
            decs.append({k: str(x.get(k) or "")[:300] for k in ("what", "doc", "quote")})
        else:
            dropped += 1
    corpus = "\n".join(d["text"] for d in docs).casefold()
    names: List[List[str]] = []
    for x in obj.get("names") or []:
        if not isinstance(x, dict) or not x.get("name"):
            continue
        group = [str(n).strip()[:80] for n in [x["name"]] + list(x.get("aliases") or []) if str(n).strip()]
        group = [n for n in dict.fromkeys(group) if n.casefold() in corpus]
        if group:
            names.append(group)
    kind = str(obj.get("kind") or "").strip().lower()
    return {"names": names[:25], "kind": kind if kind in KINDS else "other",
            "kind_reason": str(obj.get("kind_reason") or "")[:240],
            "summary": str(obj.get("summary") or "")[:SUMMARY_CHARS],
            "workstreams": [str(w)[:60] for w in (obj.get("workstreams") or []) if isinstance(w, str)][:12],
            "figures": figs[:12], "decisions": decs[:8]}, dropped


def refresh(S, name: Optional[str], call, model: str, cap: float) -> Dict[str, Any]:
    """Write the card from what reading found: one call. Raises what `call` raises."""
    from . import reading, readmap
    p = own_path(S)
    if p is None:
        raise ValueError("this memory has no folder for a card")
    name = name or p.parent.parent.name
    docs = reading.documents(S)
    things = readmap.things(S)
    cur = reading.current(S)
    links = [r.get("statement") or "" for r in cur.get("relations") or []]
    links += [x.get("statement") or "" for x in readmap.thing_links(S)]
    conflicts = [f"{c.get('what')}: {c.get('value_a')} ({c.get('doc_a')}) vs {c.get('value_b')} ({c.get('doc_b')})"
                 for c in cur.get("conflicts") or []]
    prev = _load(p)
    got, dropped = check_card(call(card_prompt(name, docs, things, [x for x in links if x], conflicts, prev),
                                   model, cap), docs)
    got["names"] = _with_code_name(name, got.get("names") or _names(S))
    card = {"memory": name, **got, "kind_by": "reading", "documents": len(docs),
            "sources": [d["source"] for d in docs][:40], "by": "reading", "updated": _now(),
            "dropped_unquoted": dropped}
    with writing(p):
        # cg346: `prev` was read before the model call (which can take a minute); a link removed or
        # a sharing change made meanwhile must not be written back from it
        now = _load(p)
        card = _keep_person(now, card)
        _kind_became_known(now, card)        # cg373: reading wrote the kind for the first time
        _save(p, card)
    return _carry_after(name, card)


def forget_document(S, doc_id: str) -> None:
    """cg92: a forgotten document leaves the card: its quoted figures and decisions go, and the
    summary and workstreams (a model's words about the whole project, which may rest on it) are
    cleared until the next read writes them again. A person's kind, links and sharing stay."""
    p = own_path(S)
    if not p or not _load(p):
        return
    try:
        from . import readmap as _readmap
        _readmap._CACHE.clear()
        names = _with_code_name(p.parent.parent.name, _names(S))
    except Exception:  # noqa: BLE001 - no names is safe; the next read writes them
        names = []
    with writing(p):                     # cg346: read, change and write the card as one step
        _forget_from_card(p, doc_id, names)
    _CACHE.clear()


def _forget_from_card(p: Path, doc_id: str, names: List[List[str]]) -> None:
    card = _load(p)
    if not card:
        return
    card = dict(card)
    card["figures"] = [f for f in card.get("figures") or [] if f.get("doc") != doc_id]
    card["decisions"] = [d for d in card.get("decisions") or [] if d.get("doc") != doc_id]
    for k in ("summary", "workstreams", "kind_reason"):
        if card.get("kind_by") == "person" and k == "kind_reason":
            continue
        card.pop(k, None)
    # the names are derived again from what is still held (a thing known only from the forgotten
    # document is no longer one of them); worked out by the caller, outside the card lock
    card["names"] = names
    card["updated"] = _now()
    _save(p, card)


# ── a person's corrections ──────────────────────────────────────────────────────────────────────

def _locked(fn):
    """cg346: a person's card change is one read-modify-write under `writing()`."""
    @functools.wraps(fn)
    def run(*a, **k):
        with writing():
            return fn(*a, **k)
    return run


def _carry_after(name: str, card: Dict[str, Any]) -> Dict[str, Any]:
    """cg373: the card says its kind just became known (`carry_pending`): set the project up like the last one
    of its kind if it is the open one (else at its next Overview read). Never raises. The flag is not part of
    what a caller gets back."""
    if card.get("carry_pending"):
        try:
            from .overview import carry
            carry.apply_if_new(name)
        except Exception:  # noqa: BLE001
            pass
    return {k: v for k, v in card.items() if k != "carry_pending"}


def _kind_became_known(prev: Optional[Dict[str, Any]], card: Dict[str, Any]) -> None:
    if kind_family((prev or {}).get("kind")) is None and kind_family(card.get("kind")) is not None:
        card["carry_pending"] = True


def set_kind(name: str, kind: Optional[str]) -> Dict[str, Any]:
    return _carry_after(name, _set_kind(name, kind))


@_locked
def _set_kind(name: str, kind: Optional[str]) -> Dict[str, Any]:
    """A person sets (or, with None, hands back to reading) what kind of project this is."""
    prev = load(name)
    card = dict(prev or {"memory": name, "names": [], "by": "basic", "linked": []})   # never the cached object
    k = (kind or "").strip().lower()
    if k:
        card.update(kind=k, kind_by="person", kind_reason="set by you")
    else:
        card.update(kind_by="reading" if card.get("by") == "reading" else None)
        if card.get("by") != "reading":
            card["kind"] = None
    _kind_became_known(prev, card)
    card["updated"] = _now()
    save(name, card)
    return card


def share_of(card: Optional[Dict[str, Any]]) -> str:
    v = (card or {}).get("share")
    return v if v in SHARES else SHARE_DEFAULT


@_locked
def set_share(name: str, share: str) -> Dict[str, Any]:
    """A person sets which other memories this one may be opened from (and may open)."""
    v = str(share or "").strip().lower()
    if v not in SHARES:
        raise ValueError("share must be one of: " + ", ".join(SHARES))
    card = dict(load(name) or {"memory": name, "names": [], "by": "basic", "linked": []})   # never the cached object
    card["share"] = v
    card["updated"] = _now()
    save(name, card)
    return card


def clean_line(value: Any, cap: int) -> str:
    """One line of plain text: control characters and line breaks become spaces, runs of spaces
    collapse, and the result is cut at `cap` characters. Markup is kept as the text it is (the page
    only ever draws text), never interpreted here. cg346: bidi controls, zero-width and other
    invisible format characters are removed (they can make a name read as something else), and a
    huge input is cut before it is scanned."""
    s = str(value if value is not None else "")[: max(cap, 1) * 8]
    s = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]+", "", s)
    s = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", s)
    return re.sub(r" {2,}", " ", s).strip()[:cap].strip()


def status_of(card: Optional[Dict[str, Any]]) -> str:
    v = (card or {}).get("status")
    return v if v in STATUSES else STATUS_DEFAULT


_MISSING = object()


def set_facts(name: str, kind: Any = _MISSING, status: Any = _MISSING,
              note: Any = _MISSING) -> Dict[str, Any]:
    return _carry_after(name, _set_facts(name, kind, status, note))


@_locked
def _set_facts(name: str, kind: Any = _MISSING, status: Any = _MISSING,
               note: Any = _MISSING) -> Dict[str, Any]:
    """cg344: a person sets a project's kind (free text, one line, 60 characters; None or "" hands
    it back to reading), its status (active or closed) and a short note, from the project map.
    Writes the project's own card only: never a link, never the sharing setting."""
    if status is not _MISSING and status not in STATUSES:
        raise ValueError("status must be one of: " + ", ".join(STATUSES))
    from .profile import list_profiles
    if name not in set(list_profiles()):
        raise ValueError("that project does not exist")
    prev = load(name)
    card = dict(prev or {"memory": name, "names": [], "by": "basic", "linked": []})   # never the cached object
    card = dict(card)
    if kind is not _MISSING:
        k = clean_line(kind, KIND_CHARS)
        if k:
            card.update(kind=k, kind_by="person", kind_reason="set by you")
        else:
            card.update(kind_by="reading" if card.get("by") == "reading" else None)
            if card.get("by") != "reading":
                card["kind"] = None
    if status is not _MISSING:
        card["status"] = status
    if note is not _MISSING:
        n = clean_line(note, NOTE_CHARS_MAX)
        if n:
            card["note"] = n
        else:
            card.pop("note", None)
    if kind is not _MISSING:
        _kind_became_known(prev, card)
    card["updated"] = _now()
    save(name, card)
    return card


def may_open(mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]], linked: bool) -> bool:
    """May a question asked in `mine`'s memory look into `theirs`? Never across a wall; a linked
    pair always (that is what linking is for); otherwise only when both are open."""
    a, b = share_of(mine), share_of(theirs)
    if a == "off" or b == "off":
        return False
    return linked or (a == "open" and b == "open")


def _names_list(card: Optional[Dict[str, Any]], key: str) -> List[str]:
    v = (card or {}).get(key)
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def reads_in_force(reader: str, reader_card: Optional[Dict[str, Any]],
                   source: str, source_card: Optional[Dict[str, Any]]) -> bool:
    """cg348: does `reader` read `source` (a one-way link)? Only when BOTH cards say so: the
    reader's card lists the source in `reads` AND the source's card lists the reader in `read_by`.
    One card alone grants nothing. Direction matters: this is False for the reverse pair."""
    return (reader != source and source in _names_list(reader_card, "reads")
            and reader in _names_list(source_card, "read_by"))


def linked_to(reader: Optional[str], source: str, reader_card: Optional[Dict[str, Any]],
              source_card: Optional[Dict[str, Any]]) -> bool:
    """cg348: is `source` linked to `reader`, as far as a look-up from `reader` goes? Linked both ways
    (either card names the other), or `reader` reads `source` (one-way, in force on both cards). In
    that direction only: nothing here looks at whether `source` reads `reader`."""
    return (source in ((reader_card or {}).get("linked") or [])
            or bool(reader) and reader in ((source_card or {}).get("linked") or [])
            or bool(reader) and reads_in_force(reader, reader_card, source, source_card))


def may_read(reader: Optional[str], source: str, reader_card: Optional[Dict[str, Any]] = None,
             source_card: Optional[Dict[str, Any]] = None) -> bool:
    """cg354: THE rule for "may a look-up from `reader`'s memory read `source`'s". Used by the automatic
    look-ups (`related`) and by an AI app that names a project (`server._refuse_unlinked_from_ai_app`):
    linked (both ways, or one-way in `reader`'s favour) or both set to "open", and never across a
    wall. The sample never opens, and is never opened. A project always reads itself. Cards are read
    from disk when not given."""
    if not reader or not source:
        return False
    if reader == source:
        return True
    from . import sample
    if sample.is_sample_name(reader) or sample.is_sample_name(source):
        return False
    if reader_card is None:
        reader_card = load(reader)
    if source_card is None:
        source_card = load(source)
    return may_open(reader_card, source_card, linked_to(reader, source, reader_card, source_card))


def one_way_state(cs: Dict[str, Dict[str, Any]], names: Iterable[str]) -> Tuple[Dict[str, List[str]], Dict[str, List[str]], Dict[str, List[Tuple[str, str]]]]:
    """({project: [projects it reads]}, {project: [projects that read it]}, {project: [(other, "reads"|"read_by")
    leftovers where only one card says so]}) over the existing projects `names`."""
    have = set(names)
    reads: Dict[str, List[str]] = {n: [] for n in have}
    read_by: Dict[str, List[str]] = {n: [] for n in have}
    broken: Dict[str, List[Tuple[str, str]]] = {n: [] for n in have}
    pairs = set()
    for n in have:
        for o in _names_list(cs.get(n), "reads"):
            pairs.add((n, o))
        for o in _names_list(cs.get(n), "read_by"):
            pairs.add((o, n))
    for r, s in sorted(pairs):
        if r == s or r not in have or s not in have:
            continue
        if reads_in_force(r, cs.get(r), s, cs.get(s)):
            reads[r].append(s)
            read_by[s].append(r)
        else:
            broken[r].append((s, "reads"))
            broken[s].append((r, "read_by"))
    return reads, read_by, broken


def _check_pair(a: str, b: str, on: bool, what: str) -> None:
    from .profile import list_profiles
    known = set(list_profiles())
    if a == b or a not in known or b not in known:
        raise ValueError(f"{what} needs two different memories that exist")
    if on:
        for x in (a, b):
            if share_of(load(x)) == "off":
                raise ValueError(f"{x} is set to \"Not used by other projects\", so it cannot be linked. "
                                 "Change its sharing first.")
        from . import sample
        if sample.is_sample_name(a) or sample.is_sample_name(b):
            raise ValueError("the sample project cannot be linked to another project. " + sample.REFUSED)


def _write_pair(edits: List[Tuple[str, Dict[str, Any]]]) -> None:
    """Save each (name, card) and put every earlier card back if a later save fails."""
    done: List[Tuple[str, Optional[Dict[str, Any]]]] = []
    try:
        for x, card in edits:
            before = load(x)
            save(x, card)
            done.append((x, before))
    except BaseException:
        for x, before in done:
            try:
                if before is None:
                    path_for(x).unlink()
                else:
                    save(x, before)
            except OSError:
                pass
        _CACHE.clear()
        raise


def _without(card: Dict[str, Any], key: str, name: str) -> None:
    if key in card:
        left = [n for n in _names_list(card, key) if n != name]
        if left:
            card[key] = left
        else:
            card.pop(key, None)


@_locked
def link_one_way(reader: str, source: str, on: bool = True) -> Dict[str, Any]:
    """cg348: `reader` reads `source` (the source "feeds" the reader): a question in `reader` also
    looks in `source`; a question in `source` never looks in `reader`. The reader's card gets
    `reads`, the source's card gets `read_by`; the link is in force only when both say so. A pair is
    two-way, one-way (one direction) or not linked: adding this to a two-way pair converts it;
    asking for both directions is refused. Removing is always allowed (and clears either side)."""
    _check_pair(reader, source, on, "a one-way link")
    cr = dict(load(reader) or {"memory": reader, "names": [], "by": "basic", "kind": None, "kind_by": None})
    cs = dict(load(source) or {"memory": source, "names": [], "by": "basic", "kind": None, "kind_by": None})
    converted = False
    if on:
        if reads_in_force(source, cs, reader, cr):
            raise ValueError("Use a two-way link.")
        converted = source in _names_list(cr, "linked") or reader in _names_list(cs, "linked")
        _without(cr, "linked", source)
        _without(cs, "linked", reader)
        _without(cr, "read_by", source)         # a leftover of the reverse direction goes
        _without(cs, "reads", reader)
        cr["reads"] = [n for n in _names_list(cr, "reads") if n != source] + [source]
        cs["read_by"] = [n for n in _names_list(cs, "read_by") if n != reader] + [reader]
    else:
        _without(cr, "reads", source)
        _without(cs, "read_by", reader)
    # the source's card is written first: until the reader's is written too, nothing is in force
    _write_pair([(source, cs), (reader, cr)])
    return {"reads": {reader: source if on else None}, "converted": converted}


@_locked
def link(a: str, b: str, on: bool = True) -> Dict[str, List[str]]:
    """Link (or unlink) two memories both ways: each is always checked from the other."""
    from .profile import list_profiles
    known = set(list_profiles())
    if a == b or a not in known or b not in known:
        raise ValueError("link needs two different memories that exist")
    if on:
        # cg344: a project set to "Not used by other projects" is walled (may_open is False for it
        # whatever is linked), so a link to it would promise something that never happens. Taking a
        # link AWAY from such a project is always allowed.
        for x in (a, b):
            if share_of(load(x)) == "off":
                raise ValueError(f"{x} is set to \"Not used by other projects\", so it cannot be linked. "
                                 "Change its sharing first.")
    from . import sample
    if on and (sample.is_sample_name(a) or sample.is_sample_name(b)):
        # cg251: the sample's invented passages never answer a question about a real project, and a real
        # project's passages never turn up in the sample
        raise ValueError("the sample project cannot be linked to another project. " + sample.REFUSED)
    out = {}
    done: List[Tuple[str, Optional[Dict[str, Any]]]] = []
    try:
        for x, y in ((a, b), (b, a)):
            before = load(x)
            # a copy: the loaded card is the cache's own object, and a failed save must not leave the
            # cache saying "linked" while the file does not (cg346)
            card = dict(before or {"memory": x, "names": [], "by": "basic", "kind": None, "kind_by": None})
            ls = [n for n in (card.get("linked") or []) if n != y]
            if on:
                ls.append(y)
                # cg348: a pair is two-way, one-way or not linked: two-way replaces a one-way link
                _without(card, "reads", y)
                _without(card, "read_by", y)
            else:
                # cg351 (F7): removing "both" removes whatever link there is between the pair,
                # a one-way link in either direction included
                _without(card, "reads", y)
                _without(card, "read_by", y)
            card["linked"] = ls
            save(x, card)
            done.append((x, before))
            out[x] = ls
    except BaseException:
        # cg346: either card naming the other is a whole link (`related` reads both ways), so a pair
        # written on one side only is not "half" a permission. Put the first card back and report.
        for x, before in done:
            try:
                if before is None:
                    path_for(x).unlink()
                else:
                    save(x, before)
            except OSError:
                pass
        _CACHE.clear()
        raise
    return out


# ── question time ───────────────────────────────────────────────────────────────────────────────

def _has(q: str, phrase: str) -> bool:
    p = phrase.strip()
    if len(p) < 3:
        return False
    return re.search(r"(?<![\w])" + re.escape(p.casefold()) + r"s?(?![\w])", q) is not None


def _kind_in(q: str, kind: Optional[str]) -> bool:
    fam = kind_family(kind)
    if fam is None:
        return False
    # the kind as it is written on the card, its family, and the other ways people write the family
    return any(_has(q, w) for w in dict.fromkeys((_fold_kind(kind), fam) + _KIND_WORDS.get(fam, ())))


def related(active: Optional[str], query: str, cards: Optional[Dict[str, Dict[str, Any]]] = None,
            limit: int = MAX_MEMORIES, mine: Optional[Dict[str, Any]] = None,
            embedder: Any = None) -> List[Tuple[str, Dict[str, Any], str]]:
    """[(memory, card, why)] worth checking for this question, best first; linked ones always.

    A memory opens when the question names something only it holds (its code name, a company, a
    system), when it is linked, or when the question reaches beyond this project ("usually",
    "other carve-outs") and the memory is that kind of project. A name this project also holds is
    not a reason: "EBITDA" or "TSA" is in every project. With an embedder, a memory also opens when
    one of its card's themes (workstreams, figures, decisions) is close to the question and clearly
    closer than anything on this project's own card — the question put in other words."""
    from . import sample
    if active and sample.is_sample_name(active):
        return []                       # cg251: a question in the sample never opens another project
    cards = all_cards() if cards is None else cards
    cards = {n: c for n, c in cards.items() if not sample.is_sample_name(n)}   # ...nor is the sample opened
    mine = mine if mine is not None else (cards.get(active) or {}) if active else {}
    q = query.casefold()
    pattern = bool(_PATTERN.search(query))
    elsewhere = pattern or bool(_ELSEWHERE.search(query))
    here = _own_text(mine)
    themes = _theme_scores(embedder, query, active, mine, cards) if embedder is not None else {}
    home = themes.get(active, (0.0, ""))[0]
    scored = []
    for name, card in cards.items():
        if name == active:
            continue
        why, score = [], 0
        is_linked = linked_to(active, name, mine, card)
        if not may_read(active, name, mine, card):
            continue                    # not linked and not both open, or one of them is walled
        if is_linked:
            why.append("linked")
            score += 100
        hits = []
        for group in card.get("names") or []:
            for n in group:
                if len(n) >= 4 and _has(q, n) and n.casefold() not in here:
                    hits.append(group[0])
                    break
        if hits:
            why.append("names " + ", ".join(dict.fromkeys(hits[:3])))
            score += 10 * len(set(hits))
        if elsewhere and _kind_in(q, card.get("kind")):
            why.append(f"a {card.get('kind')}")
            score += 3
        elif pattern and same_kind(card.get("kind"), mine.get("kind")):
            why.append(f"also a {card.get('kind')}")
            score += 3
        sim, unit = themes.get(name, (0.0, ""))
        if score < 10 and sim >= THEME_MIN and sim - home >= THEME_GAP:
            why.append(f"about {_clip(unit, 60)}")
            score += 5
        if score:
            scored.append((score, name, card, "; ".join(why)))
    if not pattern and any(sc >= 10 for sc, *_ in scored):
        scored = [x for x in scored if x[0] >= 10]       # named: just the ones named (and linked)
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [(n, c, w) for _s, n, c, w in scored[:limit]]


def _units(card: Dict[str, Any]) -> List[str]:
    """What a card is about, as short phrases: workstreams, figure and decision labels, summary."""
    u = [str(w) for w in card.get("workstreams") or []]
    u += [str(f.get("what") or "") for f in card.get("figures") or []]
    u += [str(d.get("what") or "") for d in card.get("decisions") or []]
    u += [x for x in re.split(r"(?<=[.;])\s+", card.get("summary") or "") if len(x) > 20]
    return [x for x in dict.fromkeys(u) if x.strip()][:60]


_VEC: Dict[Tuple[int, str, str], List[List[float]]] = {}


def _theme_scores(embedder: Any, query: str, active: Optional[str], mine: Dict[str, Any],
                  cards: Dict[str, Dict[str, Any]]) -> Dict[Optional[str], Tuple[float, str]]:
    """{memory: (best cosine, the theme)} for every card with themes, this project's own included.
    Card phrases are embedded once per card version and kept; the question once per search."""
    from .embed import embed_documents, embed_query
    try:
        q = embed_query(embedder, [query])[0]
        out: Dict[Optional[str], Tuple[float, str]] = {}
        for name, card in list(cards.items()) + [(active, mine)]:
            units = _units(card or {})
            if not units:
                continue
            key = (id(embedder), str(name), str((card or {}).get("updated") or ""))
            if key not in _VEC:
                _VEC[key] = embed_documents(embedder, units)
            out[name] = max((_cos(q, v), u) for v, u in zip(_VEC[key], units))
        return out
    except Exception:  # noqa: BLE001 - themes are a bonus; names and links still work without them
        return {}


def _cos(a: List[float], b: List[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    den = (sum(x * x for x in a) ** 0.5) * (sum(y * y for y in b) ** 0.5)
    return num / den if den else 0.0


def _own_text(card: Dict[str, Any]) -> str:
    """What this project's own card says, to tell a shared word from a name only another holds."""
    parts = [n for g in card.get("names") or [] for n in g]
    parts += [card.get("summary") or ""] + list(card.get("workstreams") or [])
    parts += [f.get("what", "") for f in card.get("figures") or []]
    return "\n".join(parts).casefold()


_STOP = {"what", "the", "and", "how", "did", "does", "for", "have", "has", "with", "are", "was", "were",
         "this", "that", "from", "about", "which", "who", "when", "where", "our", "their", "its", "any",
         "all", "can", "will", "would", "should", "much", "many", "long", "usually", "typically"}


def _words(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", s.casefold()) if len(w) >= 3 and w not in _STOP}


def notes(S, query: str, active: Optional[str] = None) -> List[str]:
    """Search lines from other memories: their card, and a few of their passages, labelled."""
    active = active or S._active_name()
    try:
        emb = S._embedder()
    except Exception:  # noqa: BLE001
        emb = None
    try:
        qvec = S._question_vec(query) if emb is not None else None   # the one embedding of the question
    except Exception:  # noqa: BLE001
        qvec = None
    rel = related(active, query, mine=own(S) or {}, embedder=emb)
    if not rel:
        return []
    qw = _words(query)
    out: List[str] = []
    used = 0
    for name, card, why in rel:
        kind = card.get("kind") or "project"
        head = f"other memory {name} ({kind}; {why})"
        if card.get("summary"):
            head += ": " + _clip(card["summary"], 220)
        block = [head]
        for f in card.get("figures") or []:
            if qw & _words(f.get("what", "") + " " + f.get("value", "")):
                block.append(f"  card figure: {f['what']} = {f['value']}"
                             + (f" ({f['as_of']})" if f.get("as_of") else "") + f" — {f['doc']}")
                if len(block) > 3:
                    break
        try:
            got = S._search_keyword_cross(query, PASSAGES_EACH, [name], vec=qvec)
            for p in (got.get("passages") or [])[:PASSAGES_EACH]:
                src = p.get("source") or p.get("doc_id") or "?"
                block.append(f"  [{name} · {src}] {_clip(' '.join(str(p.get('text') or '').split()), 220)}")
        except Exception:  # noqa: BLE001 - a memory that cannot be opened is skipped
            pass
        text = "\n".join(block)
        if used + len(text) > NOTE_CHARS and out:
            break
        out.append(text)
        used += len(text)
        if len(block) == 1 and not card.get("summary"):
            continue                    # cg358: only its name was shown; nothing of it was used
        try:                            # cg355: one more question in `active` answered with something from `name`
            from . import linkuse
            linkuse.record(active, name)     # a pair and a day, nothing else; never raises
        except Exception:  # noqa: BLE001
            pass
    return out


def _clip(s: str, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def drop_project(name: str, renamed_to: Optional[str] = None, restored: bool = False) -> None:
    """cg348: a project that is deleted or renamed leaves every other card's `linked`, `reads` and
    `read_by` (before this, `linked` was never cleaned, so a NEW project given the old name would
    have inherited its links, and a one-way link would have been inherited the same way). On a
    rename (`renamed_to`) the renamed project's own one-way lists are cleared too, since the
    projects they name no longer agree with it. cg350: a RESTORED project (`restored`, with
    `renamed_to` its name now) loses its own two-way `linked` list as well: the others left it when it
    was archived, and a two-way link is in force when EITHER card names the other, so keeping it
    would bring the link back on one side only. Best effort: never fails the delete or the rename."""
    try:
        from .profile import canongraph_home
        home = Path(canongraph_home())
        with writing():
            for d in sorted(home.iterdir()) if home.is_dir() else []:
                p = d / "reading" / CARD_FILE
                if (d.name == name and d.name != renamed_to) or not p.is_file():
                    continue
                card = _load(p)
                if not card:
                    continue
                card = dict(card)
                keys = ((("linked",) if restored else ()) + ("reads", "read_by")) if d.name == renamed_to else ("linked", "reads", "read_by")
                before = json.dumps({k: card.get(k) for k in keys}, sort_keys=True)
                for k in keys:
                    if d.name == renamed_to:
                        card.pop(k, None)
                    else:
                        _without(card, k, name)
                if json.dumps({k: card.get(k) for k in keys}, sort_keys=True) != before:
                    _save(p, card)
    except Exception:  # noqa: BLE001
        pass
    _CACHE.clear()
    try:                                # cg358: and every link-use count naming it (delete, archive, restore,
        from . import linkuse           # a fresh create, a rename that fell back to dropping the old name)
        linkuse.forget(name)
    except Exception:  # noqa: BLE001
        pass


def rename_project(old: str, new: str) -> None:
    """cg351 (F6, and the rename version of F4): a rename keeps every link of the project exactly as it
    was, two-way and one-way alike: on each OTHER card `old` becomes `new` in `linked`, `reads` and
    `read_by`. The renamed project's own card names the others and needs no change. Before adopting
    `new`, a stale `new` left on any other card by an earlier project of that name is removed, so the
    renamed project inherits nothing it was not given. All under `writing()`; every card written is
    put back if a later write fails, and the error is raised (the caller then falls back to dropping
    the old name, which grants nothing). Call it after the project's folder has moved."""
    from .profile import canongraph_home
    home = Path(canongraph_home())
    keys = ("linked", "reads", "read_by")
    with writing():
        done: List[Tuple[Path, Dict[str, Any]]] = []
        try:
            for d in sorted(home.iterdir()) if home.is_dir() else []:
                p = d / "reading" / CARD_FILE
                if d.name == new or not p.is_file():
                    continue
                card = _load(p)
                if not card:
                    continue
                before = dict(card)
                edited = dict(card)
                for k in keys:
                    names = _names_list(edited, k)
                    if old not in names and new not in names:
                        continue
                    had_old = old in names
                    _without(edited, k, new)             # a stale `new` from an earlier project
                    _without(edited, k, old)
                    if had_old:
                        edited[k] = _names_list(edited, k) + [new]
                if {k: edited.get(k) for k in keys} != {k: before.get(k) for k in keys}:
                    _save(p, edited)
                    done.append((p, before))
        except BaseException:
            for p, before in done:
                try:
                    _save(p, before)
                except OSError:
                    pass
            _CACHE.clear()
            raise
    _CACHE.clear()
    try:                                # cg358: the link-use counts go with the project too
        from . import linkuse
        linkuse.rename(old, new)
    except Exception:  # noqa: BLE001
        pass


def strip_own_links(project_dir: str) -> None:
    """cg350: drop `linked`, `reads` and `read_by` from the card inside a project folder that is not
    placed yet (a restore): a restored project starts with no links. Raises when the card is there
    but cannot be rewritten, so the caller can refuse rather than place a project still linked."""
    p = Path(project_dir) / "reading" / CARD_FILE
    if not p.is_file():
        return
    card = _load(p)
    if not card:
        return
    if any(k in card for k in ("linked", "reads", "read_by")):
        card = dict(card)
        for k in ("linked", "reads", "read_by"):
            card.pop(k, None)
        _save(p, card)
