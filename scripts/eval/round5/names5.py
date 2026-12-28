"""Invented names for the Round 5 project worlds (no real data, by construction).

Same syllable generator as the deal-flow corpus and Round 3 (tests/eval/dealflow/names.py), a NEW seed,
and every token already used by the deal-flow or Round 3 name files excluded (so no Round 5 entity collides
with an earlier eval's). Filtered against the system word lists and, at freeze time, the coordinator's
private real-data denylist (DEALFLOW_DENYLIST; never copied here). Frozen into names_round5.json.

    DEALFLOW_DENYLIST=/path/to/list python scripts/eval/round5/names5.py --freeze
"""
from __future__ import annotations

import json
import os
import random
import sys
from typing import Callable, Dict, List, Set

import common5 as C  # noqa: F401
from tests.eval.dealflow import names as DFN          # noqa: E402
from tests.eval.dealflow.denylist import Deny        # noqa: E402

FROZEN = os.path.join(C.HERE, "names_round5.json")
R3_NAMES = os.path.join(C.R3, "names_round3.json")
SEED = 20_261_024


def _used_tokens() -> Set[str]:
    out: Set[str] = set()
    for p in (DFN.FROZEN, R3_NAMES):
        with open(p, encoding="utf-8") as f:
            for k, v in json.load(f).items():
                if isinstance(v, list):
                    out |= {t.casefold() for t in v if isinstance(t, str)}
    return out


def generate(deny: Deny) -> Dict[str, List[str]]:
    rng = random.Random(SEED)
    words = DFN.dictionary()
    used = _used_tokens()
    seen: Set[str] = set()

    def draw(make: Callable[[random.Random], str], n: int) -> List[str]:
        out: List[str] = []
        guard = 0
        while len(out) < n:
            guard += 1
            if guard > n * 600:
                raise RuntimeError("name generator exhausted")
            t = make(rng)
            k = t.casefold()
            if k in seen or k in used or not DFN._pronounceable(k):
                continue
            if any(k[:5] == s[:5] for s in seen | used):          # no near-duplicates (same first 5 letters)
                continue
            if deny.hits(t) or k in words or k.rstrip("s") in words:
                continue
            seen.add(k)
            out.append(t)
        return out

    return {"surnames": draw(DFN._surname, 140), "company_stems": draw(DFN._stem, 380),
            "place_names": draw(DFN._code, 60), "codenames": draw(DFN._code, 12)}


def freeze() -> Dict[str, object]:
    deny = Deny.from_env()
    if not deny.active:
        raise SystemExit("set DEALFLOW_DENYLIST to the private list to freeze names")
    out: Dict[str, object] = dict(generate(deny))
    out["_filtered_against"] = [f"denylist sha256:{deny.digest} ({deny.n} terms)", "system word lists",
                                "deal-flow and Round 3 name tokens"]
    with open(FROZEN, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    return out


def load() -> Dict[str, List[str]]:
    with open(FROZEN, encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        n = freeze()
        print({k: len(v) for k, v in n.items()})
    else:
        print(__doc__)
