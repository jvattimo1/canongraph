"""cg80 — can the `map` tool answer Round 4's map questions (L map_cover / map_tie)? An ORACLE: no
model, no cost — it calls `map` the way a good agent would and checks the gold.

    python scripts/eval/map_oracle.py --home RUN_HOME_COPY [--json out.json]

<home> holds one memory per deal room (deal_a, deal_b), e.g. a COPY of round4 homes/full or of a
cg80 measurement home; never ~/.canongraph.

  map_cover  "which documents mention supplier X under any of its three names": map(<name>) for
             each name; a carrier document counts when the output names it (ties or "named in").
             Score = carriers named / carriers.
  map_tie    "how does customer C tie to the supplier base": map(C, other=<supplier name>) for each
             gold supplier (any alias); `tie` = a recorded tie path (direct or <= 3 hops), `passage`
             = no tie but a passage naming both. Score = suppliers with a tie / suppliers.
Counts only in the summary; `--json` keeps per-question detail (fictional names).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
EPISODES = os.path.join(REPO, "scripts", "eval", "round4", "episodes.json")


def _bind(home: str, profile: str):
    owner = os.path.realpath(os.path.expanduser("~/.canongraph"))
    if os.path.realpath(home).startswith(owner):
        raise SystemExit("refusing ~/.canongraph")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": os.path.realpath(home), "CG_CONDUCTOR": "off",
                       "CG_SPOTTER": "off", "CG_EXTRACTION_MODE": "inline", "CG_REINDEX": "off"})
    from canongraph import llm, profile as P
    import canongraph.server as S
    llm.clear_endpoint()
    P.set_active_profile(profile)
    S._reset_backend()
    return S


def _stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0].casefold()


def run(home: str):
    from canongraph import slim
    eps = [e for e in json.load(open(EPISODES)) if e.get("template") in ("map_cover", "map_tie")]
    out = []
    for deal in sorted({e["deal"] for e in eps}):
        _bind(home, deal)
        for e in [x for x in eps if x["deal"] == deal]:
            s = e["sessions"][-1]
            q = s["user"]
            if e["template"] == "map_cover":
                m = re.search(r'supplier (.+?) also appears as "(.+?)".*?short code "(.+?)"', q)
                names = list(m.groups()) if m else []
                texts = [slim.map_(n) for n in names]
                blob = "\n".join(texts).casefold()
                carriers = s.get("carriers") or []
                hit = [c for c in carriers if _stem(c) in blob or os.path.basename(c).casefold()
                       in blob]
                out.append({"id": e["id"], "template": "map_cover", "found": len(hit),
                            "of": len(carriers), "score": round(len(hit) / max(1, len(carriers)), 3),
                            "entity_found": [not t.startswith("no entity") for t in texts]})
            else:
                m = re.search(r'customer "(.+?)"', q)
                cust = m.group(1) if m else ""
                items = (s.get("gold") or {}).get("items") or []
                tie = passage = 0
                per = []
                first = slim.map_(cust)
                for it in items:
                    best = "none"
                    for al in it.get("aliases") or []:
                        t = slim.map_(cust, other=al)
                        if "direct tie" in t or "hop(s)" in t:
                            best = "tie"
                            break
                        if "both are named in" in t:
                            best = "passage"
                    tie += best == "tie"
                    passage += best == "passage"
                    per.append(best)
                out.append({"id": e["id"], "template": "map_tie", "tie": tie,
                            "passage": passage, "of": len(items),
                            "score": round(tie / max(1, len(items)), 3),
                            "customer_found": not first.startswith("no entity"), "per": per})
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rows = run(a.home)
    summary = {t: round(sum(r["score"] for r in rows if r["template"] == t) /
                        max(1, sum(1 for r in rows if r["template"] == t)), 3)
               for t in ("map_cover", "map_tie")}
    rep = {"summary": summary, "rows": rows}
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rep, fh, indent=1)
    print(json.dumps(rep, indent=1))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
