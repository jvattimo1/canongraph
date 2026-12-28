"""cg.grep reads only the lines that can match, and gives the answer a full scan gives."""
import itertools
import random
import re

import pytest

from canongraph import mirror
from canongraph.codemode import scan


@pytest.mark.parametrize("pattern,want", [
    ("termination for convenience", ["termination for convenience"]),
    (r"(?:renewal|renews)\s+date", ["renew"]),
    (r"(?:alpha|beta)\s?\d", ["alpha", "beta"]),
    (r"\bSLA\b.*credit", ["credit"]),
    (r"(?:foo|\d+)bar", ["bar"]),
    ("[a-z]+", None), ("a|", None), ("(ab)?", None), (r"x{0,3}\d", None), (r"(?:foo|\d+)", None),
])
def test_the_words_a_match_must_hold(pattern, want):
    got = scan.needed(pattern, re.I)
    assert (None if got is None else [g.decode() for g in got]) == want


def test_every_match_holds_a_needed_word():
    rnd = random.Random(7)
    atoms = ["a", "bc", "K", r"\d", "[bc]", "(?:ab|c)", "(b|cd)?", "a+", "c{2}", r"\b", ".", "(?:a|)", "d*", "(?:b(?:c|d))+"]
    texts = ["".join(t) for n in range(1, 6) for t in itertools.product("abcdk1", repeat=n) if rnd.random() < .12]
    for _ in range(400):
        p = "".join(rnd.choice(atoms) for _ in range(rnd.randint(1, 4)))
        words = scan.needed(p, re.I)
        if words is None:
            continue
        for t in texts:
            if re.search(p, t, re.I):
                assert any(w.decode() in t.lower() for w in words), (p, t, words)


def _write(tmp_path, kind, units, sha="ab" * 32, doc="x.txt"):
    m = mirror.Mirror(doc, doc, sha, kind, [mirror.Unit(k, t) for k, t in units])
    mirror.write_file(str(tmp_path), m)
    return m


def _plain(m):
    return [(u.key, li, ln) for u in m.units for li, ln in enumerate(m.shown(u.text).split("\n")) if ln]


@pytest.mark.parametrize("kind,units", [
    ("sheet", [("Fees", "A1: Item | B1: Fee\nA2: Harbour | B2: 12\n\nA4: Quay | B4: 9"), ("Empty", ""), ("Quay", "A1: harbour")]),
    ("text", [("lines 1-4", "Harbour\n\nthe quay\nHARBOUR quay\n"), ("lines 5-6", "Quay\u00e9 harbour\nlast")]),
    ("call", [("00:13", "[00:13] Tove: The harbour is done."), ("00:20", "[00:20] Aas: And the quay?")]),
    ("pdf", [("p.1", ""), ("p.2", "a harbour\nb quay\nc harbour")]),
])
@pytest.mark.parametrize("word", ["harbour", "quay", "zz", "e"])
def test_the_lines_are_the_mirrors_own(tmp_path, kind, units, word):
    m = _write(tmp_path, kind, units)
    every = [(k, li, ln) for k, li, ln in _plain(m)]
    k, got = scan.lines(str(tmp_path), "x.txt", m.sha, None)
    assert k == kind and got == every
    _k, some = scan.lines(str(tmp_path), "x.txt", m.sha, [word.encode()])
    want = [x for x in every if word in x[2].lower()]
    if kind in ("text",):
        assert some == want
    else:
        assert [(a, c) for a, _b, c in some] == [(a, c) for a, _b, c in want]


def test_an_old_or_broken_file_is_not_used(tmp_path):
    m = _write(tmp_path, "text", [("lines 1-1", "harbour")])
    assert scan.lines(str(tmp_path), "x.txt", "cd" * 32, None) is None
    assert scan.lines(str(tmp_path), "other.txt", m.sha, None) is None
    m = _write(tmp_path, "text", [("lines 1-2", "harbour\n=== not a unit ===")], doc="y.txt")
    assert scan.lines(str(tmp_path), "y.txt", m.sha, None) is None


def test_a_letter_that_only_looks_different_is_still_found(tmp_path):
    m = _write(tmp_path, "text", [("lines 1-2", "300 \u212aelvin\nplain")])
    assert re.search("kelvin", "\u212aelvin", re.I)
    _k, got = scan.lines(str(tmp_path), "x.txt", m.sha, scan.needed("kelvin", re.I))
    assert [ln for _u, _i, ln in got] == ["300 \u212aelvin", "plain"]




def test_text_with_other_line_ends_is_left_to_the_full_read(tmp_path):
    m = _write(tmp_path, "pdf", [("p.2", "a harbour\r\nb quay\rc harbour")])
    assert scan.lines(str(tmp_path), "x.txt", m.sha, None) is None
