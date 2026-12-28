"""grep over the text mirror, for scripts (cg74): `cg.grep(pattern, {docs?, max?})`.

Reads the same deterministic text the `read` tool serves (`canongraph/mirror.py`: PDF pages, slides,
one coordinate-labelled line per sheet row, call turns, line windows) and returns the matching lines
WITH the locator `read(at=...)` takes: `p.3`, `slide 4`, `Fees!A3` (the row's first cell), `12:34`,
`line 40`. Counts (`matches` = matching LINES, `docs_matched`, `by_doc`) cover every document
scanned, not just the returned hits; `complete` is true only when every document in scope was
scanned, so only then are they the memory's exact counts.

The pattern is a Python regular expression, matched case-insensitively unless `ignore_case:false`.
SAFETY (cg74 fix C1). Python's `re` backtracks, has no timeout and holds the GIL for a whole match:
one pattern like `(a*){20}b` on a 1,000-character line freezes EVERY thread of the process running
it. So the match never runs in the server: it runs in a small child process (`rxworker`) with a
hard wall-clock deadline per batch of lines; past it the child is SIGKILLed and the call returns
`code: "pattern_too_expensive"`. A static pre-check still refuses the known-bad shapes early
(backreferences, lookarounds, a repeated group holding a repetition or an alternation, more than two
long repetitions), but it is a courtesy, not the guard. Only the first 1,000 characters of a line
are matched. `collect:true` also returns every DISTINCT matched value (group 1 when the pattern has
a capture group, else the whole match) with its count and first documents.
"""
from __future__ import annotations

import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

MAX_PATTERN = 200
LINE_CHARS = 1000
HIT_CHARS = 240
DEFAULT_MAX = 50
HARD_MAX = 200
DOC_CAP = 2000
DOC_REFS = 200                     # document names a call may list
WALL_S = 10.0
PER_DOC = 50                       # per-document counts returned
MAX_VALUES = 1000                  # distinct collected values returned
VALUE_DOCS = 5                     # documents named per collected value
BATCH_LINES = 4000                 # lines sent to the matcher per message
START_S = 30.0                     # how long the matcher child may take to start (a busy machine)
LONG_REPEAT = 16                   # a bounded {n,m} with m above this counts as a long repetition


def batch_seconds() -> float:
    """The hard deadline of one batch of lines in the matcher (CG_GREP_BATCH_S, default 3 s)."""
    try:
        v = float(os.getenv("CG_GREP_BATCH_S", ""))
        return v if v > 0 else 3.0
    except ValueError:
        return 3.0


class GrepError(ValueError):
    pass


class PatternTooExpensive(RuntimeError):
    pass


TOO_EXPENSIVE = ("pattern too expensive: matching it took longer than {s:g} s on one document's "
                 "text, so it was stopped. Simplify it - avoid repeating a group that itself repeats "
                 "or alternates ((a*)*, (a|aa){{1,60}}) and chains of wildcards (.*.*.*).")


def check_pattern(pattern: str) -> None:
    """Refuse the pattern shapes whose worst case is exponential or high-polynomial. A structural
    scan of the source, not a parse: it errs on the side of refusing. NOT the safety guard (the
    killable matcher is): a refusal here only saves a round trip."""
    if not isinstance(pattern, str) or not pattern:
        raise GrepError("pattern is required")
    if len(pattern) > MAX_PATTERN:
        raise GrepError(f"pattern longer than {MAX_PATTERN} characters")
    if re.search(r"\\[1-9]|\(\?P=|\(\?[=!<]|\(\?\(", pattern):
        raise GrepError("backreferences, lookarounds and conditionals are not supported")
    stack: List[Dict[str, bool]] = []
    long_reps = 0
    i, n, in_class = 0, len(pattern), False
    last_group: Optional[Dict[str, bool]] = None
    while i < n:
        c = pattern[i]
        if c == "\\":
            i += 2
            last_group = None
            continue
        if in_class:
            if c == "]":
                in_class = False
            i += 1
            continue
        if c == "[":
            in_class = True
            i += 1
            last_group = None
            continue
        if c == "(":
            stack.append({"q": False, "alt": False})
            last_group = None
            if pattern[i + 1:i + 2] == "?":           # (?:  (?P<name>  (?i): not a quantifier
                i += 2
                continue
        elif c == ")":
            last_group = stack.pop() if stack else None
        else:
            brace = re.match(r"\{(\d*)(,?)(\d*)\}", pattern[i:]) if c == "{" else None
            quant = c in "*+?" or brace is not None
            if c == "|" and stack:
                stack[-1]["alt"] = True
            if quant:
                if c == "?" and (i == 0 or pattern[i - 1] in "*+?}"):
                    quant = False                     # a lazy / possessive suffix, not a repeat
            if quant:
                if brace is not None:
                    lo, comma, hi = brace.groups()
                    upper = None if (comma and not hi) else int(hi or lo or 0)
                    is_long = upper is None or upper > LONG_REPEAT
                    repeats = upper is None or upper > 1
                    chooses = bool(comma)                 # {3} is a fixed count, no choice
                else:
                    is_long = c in "*+"
                    repeats = c in "*+"
                    chooses = True
                if last_group is not None and (last_group["q"] or last_group["alt"]) and repeats:
                    raise GrepError("a repeated group that holds a repetition or an alternation "
                                    "(like (a+)+, (a|b)* or (a*){20}) is not supported")
                if is_long:
                    long_reps += 1
                if chooses:                           # even ? is a choice point
                    for g in stack:
                        g["q"] = True
                if brace is not None:
                    i += len(brace.group(0))
                    last_group = None
                    continue
            if c != "|":
                last_group = None if not quant else last_group
        i += 1
    if long_reps > 2:
        raise GrepError("at most two long repetitions (*, +, {n,} or {n,m} with m > "
                        f"{LONG_REPEAT}) per pattern")


# ── the killable matcher ───────────────────────────────────────────────────────────────────────

def matcher_argv() -> List[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "rxbox"]
    return [sys.executable, "-m", "canongraph.codemode.rxworker"]


class _Matcher:
    """One warm `rxworker` child. `match` raises PatternTooExpensive past the deadline (and the
    child is killed: the server never waits on a runaway match), RuntimeError if the child fails."""

    def __init__(self):
        from .sandbox import _worker_env
        self.cwd = tempfile.mkdtemp(prefix="cg-rxbox-")
        self.proc = subprocess.Popen(matcher_argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=self.cwd, env=_worker_env(),
                                     close_fds=True)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.buf = b""
        self.born = time.monotonic()
        self.started = False

    def alive(self) -> bool:
        return self.proc.poll() is None

    def match(self, pattern: str, flags: int, lines: List[str], collect: bool,
              seconds: float) -> List[Any]:
        if not self.started:           # starting is not the pattern's cost: wait for it on its own
            try:
                self._ask("x", 0, ["x"], False, START_S)
            except PatternTooExpensive:
                raise RuntimeError("the matcher did not start in time; try again") from None
            self.started = True
        return self._ask(pattern, flags, lines, collect, seconds)

    def _ask(self, pattern: str, flags: int, lines: List[str], collect: bool,
             seconds: float) -> List[Any]:
        msg = {"pattern": pattern, "flags": flags, "collect": collect, "lines": lines,
               "alarm_s": int(seconds) + 2}
        deadline = time.monotonic() + seconds
        try:
            self.proc.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"matcher unavailable: {type(exc).__name__}") from None
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0 or not self.sel.select(timeout=left):
                raise PatternTooExpensive(TOO_EXPENSIVE.format(s=seconds))
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                raise RuntimeError("matcher exited")
            self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("error") or "matcher error")[:300])
        return reply.get("hits") or []

    def kill(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sel.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.rmdir(self.cwd)
        except OSError:
            pass


_IDLE: List[_Matcher] = []
_ALL: set = set()
_LOCK = threading.Lock()
_MAX_IDLE = 2
_RECYCLE_S = 600.0                 # well inside the child's RLIMIT_CPU


def _acquire() -> _Matcher:
    with _LOCK:
        while _IDLE:
            m = _IDLE.pop()
            if m.alive() and time.monotonic() - m.born < _RECYCLE_S:
                return m
            _ALL.discard(m)
            m.kill()
    m = _Matcher()
    with _LOCK:
        _ALL.add(m)
    return m


def _release(m: _Matcher, healthy: bool) -> None:
    with _LOCK:
        if healthy and m.alive() and len(_IDLE) < _MAX_IDLE:
            _IDLE.append(m)
            return
        _ALL.discard(m)
    m.kill()


def shutdown() -> None:
    with _LOCK:
        ms = list(_ALL)
        _ALL.clear()
        _IDLE[:] = []
    for m in ms:
        m.kill()


import atexit  # noqa: E402

atexit.register(shutdown)


# ── the scan ───────────────────────────────────────────────────────────────────────────────────

def _locate(kind: str, key: str, local_line: int, line: str) -> str:
    """The locator of a matching line: the unit's key, refined to the cell / line where it can be."""
    if kind == "sheet":
        cell = re.match(r"([A-Z]{1,3}\d+):", line)
        if cell:
            return f"{key}!{cell.group(1)}"
        return key
    if key.startswith("lines "):
        first = re.match(r"lines (\d+)", key)
        return f"line {int(first.group(1)) + local_line}" if first else key
    return key


def _docs(store, wanted: Optional[List[str]]) -> Tuple[List[str], List[str], bool]:
    """(doc ids to scan, requested names that matched nothing, whether the scope was cut)."""
    from ..slim import _resolve_doc
    if wanted:
        out, missing = [], []
        for ref in wanted[:DOC_REFS]:
            did, cands = _resolve_doc(store, str(ref))
            if did:
                out.append(did)
            elif cands:
                out.extend(cands)
            else:
                missing.append(str(ref))
        ids = list(dict.fromkeys(out))
        return ids[:DOC_CAP], missing, len(wanted) > DOC_REFS or len(ids) > DOC_CAP
    rows = store.query("SELECT doc_id FROM document ORDER BY doc_id LIMIT ?", (DOC_CAP + 1,))
    ids = [r["doc_id"] for r in rows]
    return ids[:DOC_CAP], [], len(ids) > DOC_CAP


_LEGAL_WORDS = ("ltd|limited|inc|incorporated|llc|llp|lp|plc|corp|corporation|gmbh|ag|sa|sas|sarl|"
                "srl|spa|bv|nv|as|asa|ab|oy|oyj|aps|kk|kg|pte|pty|co|company")


_QUOTE1 = "'\u2018\u2019\u201a\u201b\u2032"
_QUOTE2 = "\"\u201c\u201d\u201e\u201f\u2033"
_DASH = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212"


def _char_rx(ch: str) -> str:
    if ch.isspace():
        return r"\s+"
    for group in (_QUOTE1, _QUOTE2, _DASH):
        if ch in group:
            return "[" + re.escape(group) + "]"
    return re.escape(ch)


_LEAD_OK = frozenset("the a an and or by with for to from of in on at as between signed per via "
                     "dear re cc".split())


def same_as_pattern(store, name: str):
    """(pattern, accept, forms) for `grep(same_as=name)`: every `same` form of the name's group in
    the name book (canongraph/namebook.py), each matched as written up to letter case, runs of
    spaces and quote and dash style (nothing looser). Round 3, whole names only: a form never
    counts inside a longer name - not right before or after another capitalised word ("Rowan"
    is not counted in "Rowan Birch"; a leading "The" or "By" is fine) - and a form only a defining
    statement holds (a defined short term) counts only in the documents that define it. A match
    followed by a DIFFERENT legal form ("Larch Holdings Inc" when the group is Larch Holdings Ltd)
    is not counted. `accept(value, doc_id)` returns the counted name or None. None when the name
    is not in the book."""
    from .. import identity, namebook
    if not namebook.enabled():
        return None
    b = namebook.book(store)
    gid = b.group_of(name)
    if gid is None:
        return None
    forms = b.forms(gid)
    alts = []
    spell = set(forms) | {name.strip()}
    for f in sorted(spell, key=lambda x: (-len(x), x)):
        f = namebook.shown(f).rstrip()
        if not f:
            continue
        alts.append("".join(_char_rx(ch) for ch in f))
    alts = list(dict.fromkeys(alts))
    if not alts:
        return None
    word = r"[\w'’\-]"
    pattern = (r"((?<!" + word + r")(?:(?-i:[A-Z])" + word + r"*\s+)?(?:" + "|".join(alts) +
               r")(?!" + word + r")(?:[\s,]{1,2}(?:" + _LEGAL_WORDS + r")\b\.?)?)"
               r"(?!\s+(?-i:[A-Z]))")

    def one(val: str, doc_id: Optional[str]) -> bool:
        n = namebook.node(val)
        scope = b.defined_in.get(n)
        if b.group_of(val) == gid:
            return scope is None or doc_id in scope
        toks = identity._tokens(val)
        if len(toks) > 1 and not identity.split_legal(val)[1]:
            core = " ".join(toks[:-1])       # "Larch Holdings as of ..." : a word, not a form
            scope = b.defined_in.get(namebook.node(core))
            return b.group_of(core) == gid and (scope is None or doc_id in scope)
        return False

    def accept(val: str, doc_id: Optional[str] = None) -> Optional[str]:
        if one(val, doc_id):
            return val
        parts = val.split(None, 1)
        if len(parts) == 2 and parts[0].casefold() in _LEAD_OK and one(parts[1], doc_id):
            return parts[1]
        return None
    return pattern, accept, forms


def grep(store, assets, data_dir: Optional[str], pattern: str, docs: Optional[List[str]] = None,
         max: Optional[int] = None, ignore_case: bool = True,  # noqa: A002
         collect: bool = False, same_as: Optional[str] = None) -> Dict[str, Any]:
    from .. import mirror
    from . import scan
    flags = re.IGNORECASE if ignore_case else 0
    accept = None
    forms_used = None
    if same_as is not None:
        if pattern:
            return {"error": "give pattern or same_as, not both", "code": "invalid_request"}
        if not isinstance(same_as, str) or not same_as.strip():
            return {"error": "same_as needs a name", "code": "invalid_request"}
        built = same_as_pattern(store, same_as)
        if built is None:                    # not in the book: the name as written, as before
            pattern = re.escape(same_as.strip())
        else:
            pattern, accept, forms_used = built
            flags = re.IGNORECASE
    try:
        if accept is None:
            check_pattern(pattern)
        re.compile(pattern, flags)          # syntax only; matching happens in the child
    except GrepError as exc:
        return {"error": str(exc), "code": "invalid_pattern"}
    except re.error as exc:
        return {"error": f"invalid regular expression: {exc}", "code": "invalid_pattern"}
    try:
        cap = HARD_MAX if max is None else builtins_max(1, builtins_min(int(max), HARD_MAX))
    except (TypeError, ValueError):
        return {"error": "max must be a number", "code": "invalid_request"}
    ids, missing, cut = _docs(store, docs)
    end = time.monotonic() + WALL_S
    per_batch = batch_seconds()
    found_in: Dict[str, Dict[str, Any]] = {}     # doc -> {n, hits, values}: put together in `ids` order
    scanned = 0
    unreadable: List[str] = []
    timed_out = False
    words = scan.needed(pattern, int(flags))
    known = scan.shas(store, data_dir)
    matcher = _acquire()
    healthy = False
    try:
        # the smallest first: when the time does run out, the most documents have been read
        for did in sorted(ids, key=lambda d: scan.size_of(data_dir, d)) if len(ids) > 1 else ids:
            if time.monotonic() > end:
                timed_out = True
                break
            sha = known.get(did)
            if sha is None:
                d = store.get_document(did)
                if d is None:
                    unreadable.append(did)
                    continue
                sha = known[did] = mirror._text_sha(d.get("text") or "")
            got = scan.lines(data_dir, did, sha, words)
            if got is not None:
                kind, where = got
            else:
                m = mirror.get(store, assets, data_dir, did, write=False)
                if m is None:
                    unreadable.append(did)
                    continue
                kind = m.kind
                where = [(u.key, li, line) for u in m.units
                         for li, line in enumerate(m.shown(u.text).split("\n")) if line]
            doc: Dict[str, Any] = {"n": 0, "hits": [], "values": {}}
            for b in range(0, len(where), BATCH_LINES):
                part = where[b:b + BATCH_LINES]
                found = matcher.match(pattern, int(flags), [w[2][:LINE_CHARS] for w in part],
                                      collect or accept is not None, per_batch)
                for idx, vals in found:
                    key, li, line = part[int(idx)]
                    if accept is not None:
                        vals = [x for x in (accept(v, did) for v in vals) if x]
                        if not vals:
                            continue
                        if not collect:
                            vals = []
                    doc["n"] += 1
                    for v in vals:
                        doc["values"][v] = doc["values"].get(v, 0) + 1
                    if len(doc["hits"]) < cap:
                        doc["hits"].append({"doc_id": did, "locator": _locate(kind, key, li, line),
                                            "text": line[:HIT_CHARS]})
                if time.monotonic() > end and b + BATCH_LINES < len(where):
                    timed_out = True
                    break
            scanned += 1
            if doc["n"]:
                found_in[did] = doc
            if timed_out:
                break
        healthy = True
    except PatternTooExpensive as exc:
        return {"error": str(exc), "code": "pattern_too_expensive"}
    except RuntimeError as exc:
        return {"error": f"grep failed: {exc}", "code": "unavailable"}
    finally:
        _release(matcher, healthy)
    hits: List[Dict[str, Any]] = []
    values: Dict[str, Dict[str, Any]] = {}
    per_doc: Dict[str, int] = {}
    total = occurrences = 0
    for did in ids:
        doc = found_in.get(did)
        if doc is None:
            continue
        per_doc[did] = doc["n"]
        total += doc["n"]
        hits += doc["hits"][:cap - len(hits)]
        for v, n in doc["values"].items():
            occurrences += n
            e = values.get(v)
            if e is None and len(values) < MAX_VALUES:
                e = values[v] = {"value": v, "n": 0, "docs": []}
            if e is not None:
                e["n"] += n
                if len(e["docs"]) < VALUE_DOCS:
                    e["docs"].append(did)
    complete = not (timed_out or cut or unreadable)
    top = sorted(per_doc.items(), key=lambda kv: (-kv[1], kv[0]))
    out: Dict[str, Any] = {
        "hits": hits, "matches": total, "docs_matched": len(per_doc), "docs_scanned": scanned,
        "complete": complete, "truncated": total > len(hits),
        "by_doc": [{"doc_id": d, "n": n} for d, n in top[:PER_DOC]]}
    if len(top) > PER_DOC:
        out["by_doc_truncated"] = True
    if not complete:
        why = []
        if timed_out:
            why.append(f"the {WALL_S:g} s scan budget ran out")
        if cut:
            why.append(f"only the first {DOC_CAP} documents (or {DOC_REFS} names) are scanned")
        if unreadable:
            why.append(f"{len(unreadable)} document(s) have no readable text")
            out["docs_unreadable"] = unreadable[:20]
        out["note"] = ("counts cover only the documents scanned, not the whole memory: "
                       + "; ".join(why))
    if collect:
        out["values"] = sorted(values.values(), key=lambda e: (-e["n"], str(e["value"])))
        out["values_truncated"] = len(values) >= MAX_VALUES
        out["occurrences"] = occurrences
    if missing:
        out["unknown_docs"] = missing
    if same_as is not None:
        out["same_as"] = {"name": same_as, "forms": forms_used or [same_as.strip()],
                          "in_name_book": forms_used is not None}
    return out


builtins_max, builtins_min = max, min
