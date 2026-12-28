"""The lines of a document's text a pattern can match, read straight from its mirror file.

`cg.grep` parsed every document's mirror into units and sent every line to the matcher. On a project
of 1,474 documents (1.4 GB of mirror text, mostly wide exports) its 10 s ran out after about 500 of
them, on every call. Nearly every pattern holds a word a matching line MUST contain ("termination",
"renewal" or "renews"): `needed` reads it off the parsed pattern, and only the lines that hold it are
matched. The answer is the one a full scan gives: the matcher still decides every line, and wherever
the word test could miss a line (letters outside ASCII that match an ASCII letter when case is
ignored) every line of that document is sent.
"""
from __future__ import annotations

import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from .. import mirror

Line = Tuple[str, int, str]                    # (unit key, line within the unit, the line)

# Letters outside ASCII that Python's re.IGNORECASE treats as an ASCII letter: long s, the Kelvin
# sign, dotted capital I, dotless i.
_ODD = tuple(c.encode("utf-8") for c in "\u017f\u212a\u0130\u0131")
_ODD_SEEN: Dict[Tuple[str, int, int], bool] = {}
_SHAS: Dict[str, Tuple[Any, Dict[str, Optional[str]]]] = {}
_LOCK = threading.Lock()


# ── the words a match must hold ───────────────────────────────────────────────────────────────

def _of(seq) -> Optional[List[str]]:
    """Alternatives (any one of them is in every match), or None when nothing certain is known."""
    best: Optional[List[str]] = None
    run: List[str] = []

    def offer(words: Optional[List[str]]) -> None:
        nonlocal best
        if words and all(words) and (best is None or min(map(len, words)) > min(map(len, best))):
            best = words

    def close() -> None:
        if run:
            offer(["".join(run)])
            run.clear()
    for op, arg in seq:
        name = str(op)
        if name == "LITERAL" and arg < 128 and chr(arg) not in "\n\r":
            run.append(chr(arg).lower())
            continue
        if name == "AT":                          # \b, ^, $: takes no character
            continue
        close()
        if name == "SUBPATTERN":
            offer(_of(arg[3]))
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT") and arg[0] >= 1:
            offer(_of(arg[2]))
        elif name == "ATOMIC_GROUP":
            offer(_of(arg))
        elif name == "BRANCH":
            got = [_of(b) for b in arg[1]]
            if all(got):
                offer(list(dict.fromkeys(w for g in got for w in g)))
    close()
    return best


def needed(pattern: str, flags: int = 0) -> Optional[List[bytes]]:
    """Lower-case ASCII words of which every match holds at least one, or None (scan every line)."""
    try:
        from re import _parser                    # type: ignore[attr-defined]
        got = _of(_parser.parse(pattern, flags))
    except Exception:  # noqa: BLE001 - an unknown shape only costs the shortcut
        return None
    if not got or len(got) > 40:
        return None
    # a word that holds another one adds nothing
    return [w.encode("ascii") for w in got if not any(o != w and o in w for o in got)]


# ── a document's lines ────────────────────────────────────────────────────────────────────────

def shas(store, data_dir: Optional[str]) -> Dict[str, Optional[str]]:
    """{doc_id: hash of its current text}, filled as asked for and kept until the project changes."""
    try:
        sig = store.log_signature()
    except Exception:  # noqa: BLE001 - a store without a signature: nothing is kept
        return {}
    with _LOCK:
        hit = _SHAS.get(str(data_dir))
        if hit is None or hit[0] != sig:
            if len(_SHAS) > 8:
                _SHAS.clear()
            hit = _SHAS[str(data_dir)] = (sig, {})
        return hit[1]


def path_of(data_dir: Optional[str], doc_id: str) -> Optional[str]:
    root = mirror.mirror_dir(data_dir)
    return os.path.join(root, mirror.file_name(doc_id)) if root else None


def size_of(data_dir: Optional[str], doc_id: str) -> int:
    try:
        return os.path.getsize(path_of(data_dir, doc_id) or "")
    except OSError:
        return 0


def _odd(path: str, st: os.stat_result, raw: bytes) -> bool:
    key = (path, st.st_mtime_ns, st.st_size)
    got = _ODD_SEEN.get(key)
    if got is None:
        if len(_ODD_SEEN) > 20000:
            _ODD_SEEN.clear()
        got = _ODD_SEEN[key] = not raw.isascii() and any(o in raw for o in _ODD)
    return got


def lines(data_dir: Optional[str], doc_id: str, sha: str,
          words: Optional[List[bytes]]) -> Optional[Tuple[str, List[Line]]]:
    """(kind, the lines to match) from the mirror file; None when the file is missing or is not the
    current text's (the caller then builds the mirror, as `mirror.load_file` has its caller do)."""
    path = path_of(data_dir, doc_id)
    if path is None:
        return None
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            raw = f.read()
        if b"\r" in raw:                          # line numbers count these another way: the full read decides
            return None
        end = raw.find(b"\n")
        g = mirror._GUARD.match(raw[:end].decode("utf-8")) if end > 0 else None
        if g is None or int(g.group(1)) != mirror.MIRROR_VERSION or g.group(2) != doc_id \
                or g.group(3) != sha[:16]:
            return None
        low = raw.lower() if words else b""
        some = words is not None and not _odd(path, st, raw)
        if some and not any(w in low for w in words or ()):
            return g.group(5), []
        # the units: (where its text starts, its key)
        units: List[Tuple[int, str]] = []
        at = end
        while at >= 0:
            stop = raw.find(b"\n", at + 1)
            stop = len(raw) if stop < 0 else stop
            m = mirror._UNIT_LINE.match(raw[at + 1:stop].decode("utf-8"))
            if m:
                units.append((stop + 1, m.group(1)))
            elif not units:
                return None                       # text before the first unit: not ours
            at = raw.find(b"\n=== ", stop)
        if len(units) != int(g.group(4)) or len({k for _a, k in units}) != len(units):
            return None
        starts = _starts(low, words or [], units[0][0]) if some else None
        return g.group(5), _collect(raw, units, starts)
    except (OSError, UnicodeDecodeError):
        return None


def _starts(low: bytes, words: List[bytes], first: int) -> List[int]:
    """Where the lines holding one of `words` start."""
    out = set()
    for w in words:
        at = low.find(w, first)
        while at >= 0:
            out.add(low.rfind(b"\n", 0, at) + 1)
            nl = low.find(b"\n", at)
            if nl < 0:
                break
            at = low.find(w, nl)
    return sorted(out)


def _collect(raw: bytes, units: List[Tuple[int, str]], starts: Optional[List[int]]) -> List[Line]:
    out: List[Line] = []
    i = 0
    for n, (a, key) in enumerate(units):
        # the unit's text ends where the next unit's own line begins
        b = raw.rfind(b"\n", 0, units[n + 1][0] - 1) if n + 1 < len(units) else len(raw)
        if starts is None:
            out += [(key, li, ln) for li, ln in enumerate(raw[a:b].decode("utf-8").split("\n")) if ln] \
                if b > a else []
            continue
        seen, li = a, 0
        while i < len(starts) and starts[i] < b:
            s = starts[i]
            i += 1
            if s < a:
                continue
            if key.startswith("lines "):          # only these locators need the line's number
                li += raw.count(b"\n", seen, s)
                seen = s
            e = raw.find(b"\n", s, b)
            out.append((key, li, raw[s:b if e < 0 else e].decode("utf-8")))
    return out
