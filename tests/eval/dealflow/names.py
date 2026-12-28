"""Invented-token name generator for the deal-flow world (honesty rule 5: no real data).

Every surname, firm, fund, sponsor, strategic, company stem and project codename in the world is
built from syllables drawn by a seeded generator — never typed in from memory, so none is a real
bank, fund, company, person or client codename by construction — and is then FILTERED against the
coordinator's private denylist (`DEALFLOW_DENYLIST`, see denylist.py) so no token, and no composed
name, collides with a term that occurs in real client material.

The filtered result is frozen into `names_frozen.json` (committed). The world reads only that file,
so the world is reproducible without the private list; regenerating it requires the list:

    DEALFLOW_DENYLIST=/path/to/list python -m tests.eval.dealflow.names --freeze
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
from typing import Callable, Dict, List, Set

from .denylist import Deny

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = os.path.join(HERE, "names_frozen.json")
SEED = 917_311

ONSETS = ["b", "br", "c", "ch", "cl", "d", "dr", "f", "fl", "g", "gr", "h", "k", "l", "m", "n", "p",
          "pr", "qu", "r", "s", "st", "t", "tr", "v", "w", "z", "sk", "th", "j"]
VOWELS = ["a", "e", "i", "o", "u", "a", "e", "o", "ai", "ea"]
CODAS = ["", "", "", "l", "n", "r", "s", "m", "rn", "nd", "rt", "ld", "v"]
STEM_ENDS = ["ara", "ion", "ent", "ica", "ova", "ex", "and", "ora", "ane", "ix", "elle", "ium"]
SURNAME_ENDS = ["ett", "ard", "wick", "mere", "combe", "ell", "ock", "ane", "ery", "isk", "ow",
                "ane", "ith", "orne", "ade", "ant", "ess", "ove", "ury"]
CODE_ENDS = ["a", "o", "ix", "or", "ia", "en", "is", "ara", "el", "um", "eon", "us"]


def _syll(rng: random.Random) -> str:
    return rng.choice(ONSETS) + rng.choice(VOWELS) + rng.choice(CODAS)


def _pronounceable(tok: str) -> bool:
    vow = set("aeiouy")
    run = 0
    for ch in tok:
        run = 0 if ch in vow else run + 1
        if run >= 3:
            return False
    if re.search(r"(.{2,})\1", tok) or re.search(r"[aeiou]{3}", tok):
        return False
    return 5 <= len(tok) <= 10


def _surname(rng: random.Random) -> str:
    return (_syll(rng) + rng.choice(SURNAME_ENDS)).capitalize()


def _code(rng: random.Random) -> str:
    s = _syll(rng) + rng.choice(["", _syll(rng)]) + rng.choice(CODE_ENDS)
    return s.capitalize()


def _stem(rng: random.Random) -> str:
    return (_syll(rng) + rng.choice(STEM_ENDS)).capitalize()


DICT = "/usr/share/dict/words"     # system word lists: a real word or common first name is not "invented"
DICTS = [DICT, "/usr/share/dict/propernames"]


def dictionary() -> Set[str]:
    out: Set[str] = set()
    for p in DICTS:
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="ignore") as f:
                out |= {w.strip().casefold() for w in f if w.strip()}
    return out


def generate(deny: Deny, seed: int = SEED, words: Set[str] = frozenset()) -> Dict[str, List[str]]:
    rng = random.Random(seed)
    seen: Set[str] = set()

    def draw(make: Callable[[random.Random], str], n: int) -> List[str]:
        out: List[str] = []
        guard = 0
        while len(out) < n:
            guard += 1
            if guard > n * 200:
                raise RuntimeError("name generator exhausted")
            t = make(rng)
            k = t.casefold()
            if k in seen or not _pronounceable(k):
                continue
            # no token may be a prefix of another (keeps word-boundary matching unambiguous)
            if any(k.startswith(s) or s.startswith(k) for s in seen):
                continue
            if deny.hits(t) or k in words or k.rstrip("s") in words:
                continue
            seen.add(k)
            out.append(t)
        return out

    return {
        "surnames": draw(_surname, 190),     # bankers, team, similar-name pairs
        "firm_words": draw(_surname, 90),    # advisory firm name parts
        "fund": draw(_stem, 2),
        "sponsors": draw(_stem, 22),
        "strategics": draw(_stem, 10),
        "company_stems": draw(_stem, 70),
        "codenames": draw(_code, 420),
        "near_miss": [],                     # filled below: one-letter variants for disambiguation
    }


def near_variant(tok: str, rng: random.Random) -> str:
    """A spelling that differs in one vowel (e.g. for two different people with near-identical names)."""
    vow = "aeiou"
    idx = [i for i, c in enumerate(tok) if c in vow and i > 0]
    i = rng.choice(idx)
    rep = rng.choice([v for v in vow if v != tok[i]])
    return tok[:i] + rep + tok[i + 1:]


def freeze() -> Dict[str, List[str]]:
    deny = Deny.from_env()
    if not deny.active:
        sys.exit("DEALFLOW_DENYLIST is not set or empty: refusing to freeze names without the filter")
    words = dictionary()
    if not words:
        sys.exit(f"{DICT} missing: refusing to freeze names without the real-word filter")
    names = generate(deny, words=words)
    rng = random.Random(SEED + 1)
    near: List[List[str]] = []
    for s in names["surnames"][:2]:
        for _ in range(50):
            v = near_variant(s, rng)
            if not deny.hits(v) and v.casefold() not in words and v.casefold() not in {x.casefold() for x in names["surnames"]}:
                near.append([s, v])
                break
    names["near_miss"] = near
    names["_filtered_against"] = [f"denylist sha256:{deny.digest} ({deny.n} terms)",
                                  f"system word lists ({len(words)} words)"]
    with open(FROZEN, "w", encoding="utf-8") as f:
        json.dump(names, f, indent=1, sort_keys=True)
        f.write("\n")
    return names


def load() -> Dict[str, List[str]]:
    with open(FROZEN, encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        n = freeze()
        print({k: len(v) for k, v in n.items()})
