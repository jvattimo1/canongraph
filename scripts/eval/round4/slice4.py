"""The fixed 20-episode daily regression slice (pre-registered; frozen in slice.json).

Rule: per group take k episodes in sha256(id) order with DISTINCT templates, alternating deal rooms
(deal_a first, then deal_b, ...) so each room is used about equally; the lookup group must include a
"map" episode, the continuity group takes five. k = L3 V2 T2 C2 N2 X2 S5 A2 = 20.

    python scripts/eval/round4/slice4.py [--write]
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List

import common  # noqa: F401
import episodes as EP          # noqa: E402

HERE = common.HERE
OUT = os.path.join(HERE, "slice.json")
RULE = ("per group k episodes in sha256(id) order, distinct templates, alternating deals; L includes a map episode; "
        "k = L3 V2 T2 C2 N2 X2 S5 A2")
K = {"L": 3, "V": 2, "T": 2, "C": 2, "N": 2, "X": 2, "S": 5, "A": 2}


def _h(eid: str) -> str:
    return hashlib.sha256(("r4-slice-" + eid).encode()).hexdigest()


def pick(eps: List[Dict[str, Any]]) -> List[str]:
    chosen: List[str] = []
    for g, k in K.items():
        cand = sorted((e for e in eps if e["group"] == g), key=lambda e: _h(e["id"]))
        got: List[Dict[str, Any]] = []
        if g == "L":
            got.append(next(e for e in cand if "map" in e["tags"]))
        deals = ["deal_a", "deal_b"]
        while len(got) < k:
            want = deals[len(got) % 2]
            used = {e["template"] for e in got}
            nxt = next((e for e in cand if e["deal"] == want and e["template"] not in used), None) or \
                next(e for e in cand if e["template"] not in used)
            got.append(nxt)
        chosen += [e["id"] for e in got]
    assert len(chosen) == 20 and len(set(chosen)) == 20
    return sorted(chosen)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    eps = EP.load()
    ids = pick(eps)
    by = {e["id"]: e for e in eps}
    doc = {"rule": RULE, "ids": ids,
           "sessions": sum(len(by[i]["sessions"]) for i in ids),
           "groups": {g: sum(by[i]["group"] == g for i in ids) for g in K}}
    if a.write:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1)
            f.write("\n")
    print(json.dumps(doc, indent=1))


if __name__ == "__main__":
    main()
