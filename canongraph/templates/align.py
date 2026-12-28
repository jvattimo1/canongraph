"""Where new words go in an old line (no files here, only text).

A line is a row of pieces: plain runs, links, and fields the program keeps up to date (a page number).
The new words are laid over them so that what did not change keeps its own look: a bold "To: " stays
bold, a tab stays a tab. A field stays in its place, so its words must be in the new text; a link stays
only when its words do."""
from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Sequence, Set, Tuple

MARKS = re.compile(r" (?:\[\d+\])+$")


class Cannot(Exception):
    """This line cannot be changed without damage; the text says why."""


class Atom(NamedTuple):
    kind: str                # plain | link | field
    text: str
    what: str = ""           # what the field is, in words


class Plan(NamedTuple):
    texts: Dict[int, str]              # plain piece -> its new text
    gone: Set[int]                     # links whose words are not in the new text
    added: List[Tuple[int, str]]       # (after which piece, or -1, words with no plain run to go into)
    trim: List[Tuple[int, int]] = []   # (link, 0 or -1): the space at its start or end is not in the new text


def _like(a: str, b: str) -> bool:
    return a == b or (a.isspace() and b.isspace())


def _cuts_word(s: str, i: int) -> bool:
    return 0 < i < len(s) and s[i - 1].isalnum() and s[i].isalnum()


def shared(old: str, new: str) -> Tuple[int, int]:
    """How many characters at the start and at the end are the same, in whole words."""
    top = min(len(old), len(new))
    p = 0
    while p < top and _like(old[p], new[p]):
        p += 1
    while p and (_cuts_word(old, p) or _cuts_word(new, p)):
        p -= 1
    s = 0
    while s < top - p and _like(old[-1 - s], new[-1 - s]):
        s += 1
    while s and (_cuts_word(old, len(old) - s) or _cuts_word(new, len(new) - s)):
        s -= 1
    return p, s


def spread(olds: Sequence[str], new: str, fixed: Set[int] = frozenset(), first: bool = True) -> List[str]:
    """The new text of each run. `fixed` pieces (a line break) are kept or emptied, never written into. The
    `first` runs of a line keep the space it starts with."""
    olds = list(olds)
    if not new:
        return [""] * len(olds)
    old = "".join(olds)
    if first and old[:1].isspace() and not new[:1].isspace():
        new = old[:len(old) - len(old.lstrip())] + new
    body = old if new[-1].isspace() else old.rstrip()
    p, s = shared(body, new)
    end = len(body) - s
    mid = new[p:len(new) - s]
    spans, at = [], 0
    for t in olds:
        spans.append((at, at + len(t)))
        at += len(t)
    lost = [max(0, min(b, end) - max(a, p)) for a, b in spans]
    room = [i for i in range(len(olds)) if i not in fixed]
    if mid:
        pick = [i for i in room if lost[i]] or [i for i in room if spans[i][0] <= p <= spans[i][1]]
        if not pick:
            i = max(room, key=lambda i: len(olds[i]))
            return [new if j == i else "" for j in range(len(olds))]
        target = max(pick, key=lambda i: (lost[i], len(olds[i])))
    out = []
    for i, (a, b) in enumerate(spans):
        head, tail = old[a:max(a, min(b, p))], old[min(b, max(a, end)):min(b, len(body))] if b > end else ""
        out.append(head + (mid if mid and i == target else "") + tail)
    return out


def _find(words: str, new: str, start: int, before: str = "") -> Tuple[int, int]:
    core = r"\s+".join(map(re.escape, words.split()))
    left = r"(?<!\w)" if words.strip()[0].isalnum() else ""
    right = r"(?!\w)" if words.strip()[-1].isalnum() else ""
    lead = re.findall(r"\w+", before)[-1:]
    if lead:                                             # "page 1": the 1 that still follows "page"
        m = re.compile(rf"(?<!\w){re.escape(lead[0])}\W{{0,3}}({left}{core}{right})", re.I).search(new, start)
        if m:
            return m.span(1)
    m = re.compile(left + core + right).search(new, start)
    return m.span() if m else (-1, -1)


def plan(atoms: Sequence[Atom], new: str) -> Plan:
    mark = MARKS.search(new)
    tail = mark[0] if mark else ""
    new = new[:len(new) - len(tail)]
    fixed: List[Tuple[int, int, int]] = []               # (piece, from, to) in the new text
    pos, before = 0, ""
    for i, a in enumerate(atoms):
        if a.kind == "field" and a.text.strip():
            s, e = _find(a.text, new, pos, before)
            if s < 0:
                raise Cannot(f"it holds {a.what} (\u201c{a.text.strip()[:60]}\u201d) that stays as it is: keep those "
                             "words in the new text, in their place")
            fixed.append((i, s, e))
            pos = e
        before = a.text
    gone: Set[int] = set()
    trim: List[Tuple[int, int]] = []
    marks = [(-1, 0, 0), *fixed, (len(atoms), len(new), len(new))]
    whole: List[Tuple[int, int, int]] = []
    for (i0, _s0, e0), (i1, s1, e1) in zip(marks, marks[1:]):
        pos = e0
        for i in range(i0 + 1, i1):
            if atoms[i].kind == "link" and atoms[i].text.strip():
                s, e = _find(atoms[i].text, new[:s1], pos)
                if s < 0:
                    gone.add(i)
                else:
                    pos = e
                    if atoms[i].text[0].isspace() and s:     # its own space at an end is there once, or not at all
                        if new[s - 1].isspace() and s - 1 >= (whole[-1][2] if whole else 0):
                            s -= 1
                        else:
                            trim.append((i, 0))
                    if atoms[i].text[-1].isspace():
                        if new[e:e + 1].isspace() and e < s1:
                            e = pos = e + 1
                        elif new[e:] or tail:
                            trim.append((i, -1))
                    whole.append((i, s, e))
        if i1 < len(atoms):
            whole.append((i1, s1, e1))
    texts: Dict[int, str] = {}
    added: List[Tuple[int, str]] = []
    marks = [(-1, 0, 0), *whole, (len(atoms), len(new), len(new))]
    for (i0, _s0, e0), (i1, s1, _e1) in zip(marks, marks[1:]):
        words = new[e0:s1]
        runs = [i for i in range(i0 + 1, i1) if atoms[i].kind == "plain"]
        room = {n for n, i in enumerate(runs) if atoms[i].what == "break"}
        last = i1 == len(atoms)
        if len(room) < len(runs):
            got = spread([atoms[i].text for i in runs], words, room, i0 < 0)
            if last and tail:
                n = max((n for n in range(len(got)) if n not in room and got[n]), default=max(set(range(len(got))) - room))
                got[n] += tail
            texts.update(zip(runs, got))
        else:
            texts.update({i: "" for i in runs})
            if words or (last and tail):
                added.append((i0, words + (tail if last else "")))
    return Plan(texts, gone, added, trim)
