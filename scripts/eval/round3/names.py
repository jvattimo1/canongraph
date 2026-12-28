"""Invented names for the Round 3 data rooms (no real data, by construction).

Reuses the deal-flow syllable generator (tests/eval/dealflow/names.py) with a NEW seed, drops every
token already used by the deal-flow names file or world (so a deal-room name never collides with a
deal-flow entity by accident), filters against the system word lists and — at freeze time — the
coordinator's private real-data denylist (DEALFLOW_DENYLIST; never copied here). The result is
frozen into names_round3.json, which is all the world builder reads.

    DEALFLOW_DENYLIST=/path/to/list python scripts/eval/round3/names.py --freeze
"""
from __future__ import annotations

import json
import os
import random
import sys
from typing import Callable, Dict, List, Set

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tests.eval.dealflow import names as DFN          # noqa: E402
from tests.eval.dealflow.denylist import Deny        # noqa: E402

FROZEN = os.path.join(HERE, "names_round3.json")
SEED = 20_261_022


def _used_tokens() -> Set[str]:
    out: Set[str] = set()
    with open(DFN.FROZEN, encoding="utf-8") as f:
        for k, v in json.load(f).items():
            if isinstance(v, list):
                for t in v:
                    if isinstance(t, str):
                        out.add(t.casefold())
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
            if guard > n * 400:
                raise RuntimeError("name generator exhausted")
            t = make(rng)
            k = t.casefold()
            if k in seen or not DFN._pronounceable(k):
                continue
            if any(k.startswith(s) or s.startswith(k) for s in seen | used):
                continue
            if deny.hits(t) or k in words or k.rstrip("s") in words:
                continue
            seen.add(k)
            out.append(t)
        return out

    return {"surnames": draw(DFN._surname, 60), "company_stems": draw(DFN._stem, 130),
            "firm_words": draw(DFN._surname, 20), "codenames": draw(DFN._code, 10)}


def freeze() -> Dict[str, List[str]]:
    deny = Deny.from_env()
    if not deny.active:
        raise SystemExit("set DEALFLOW_DENYLIST to the private list to freeze names")
    out: Dict[str, object] = dict(generate(deny))
    out["_filtered_against"] = [f"denylist sha256:{deny.digest} ({deny.n} terms)", "system word lists",
                                "deal-flow names_frozen.json tokens"]
    with open(FROZEN, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    return out  # type: ignore[return-value]


def load() -> Dict[str, List[str]]:
    with open(FROZEN, encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        n = freeze()
        print({k: len(v) for k, v in n.items()})
    else:
        print(__doc__)
