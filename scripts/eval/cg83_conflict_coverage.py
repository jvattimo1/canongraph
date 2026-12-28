"""cg83: does every planted GENUINE conflict still reach the person and the agent after the review
queue was removed, and do the explained differences stay off the Conflicts page?

    python scripts/eval/cg83_conflict_coverage.py --home EVALCOPY --suite round4x [--json out.json]
    python scripts/eval/cg83_conflict_coverage.py --home EVALCOPY --suite round5r --profile work

EVALCOPY is a COPY of an eval home (Round 4: .../homes/full with profiles deal_a / deal_b; Round 5:
a memory built from the p4-/p5- folders). The script refuses ~/.canongraph and writes nothing.

For each planted pair of values (the frozen gold, never CanonGraph output) it finds the engine's
finding about that pair in the conflicts index and reports where it surfaces:

  page        an open genuine finding -> an ISSUE on the Conflicts page (conflicts.issues)
  explained   the classifier set it aside (call-vs-document, period, basis, version ...): NOT an
              issue, listed only as an explained difference (the reason is printed)
  answers     an open finding's entity carries a `sources disagree` note (context_notes) and a
              `search` for it prints the note or the [disputed] tag, inside the payload cap
  missing     the engine produced no finding for the pair (a detection gap, not a routing one)
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OWNER = os.path.realpath(os.path.expanduser("~/.canongraph"))
sys.path.insert(0, REPO)


def _close(a: float, b: float, tol_rel: float, tol_abs: float) -> bool:
    return abs(a - b) <= max(tol_abs, abs(b) * tol_rel, 1e-9)


def _scaled_match(x, gold: float, g) -> bool:
    for k in (1, 1000, 0.001, 1e6, 1e-6):
        if _close(x * k, gold, max(g.get("tol_rel") or 0, 0.006), g.get("tol_abs") or 0.051):
            return True
    return False


def _num(text):
    from canongraph.conflicts.normalize import parse_number
    try:
        p = parse_number(str(text or ""))
    except Exception:  # noqa: BLE001
        return None
    v = (p or {}).get("value")
    return float(v) if isinstance(v, (int, float)) else None


def _find(idx, g1, g2):
    out = []
    for c in idx["conflicts"]:
        vs = [_num(sd.get("value")) for sd in c["sides"]]
        if None in vs:
            continue
        a, b = vs
        if (_scaled_match(a, g1["value"], g1) and _scaled_match(b, g2["value"], g2)) or \
                (_scaled_match(b, g1["value"], g1) and _scaled_match(a, g2["value"], g2)):
            out.append(c)
    return out


def pairs_round4x(deal):
    eps = json.load(open(os.path.join(HERE, "round4", "episodes.json")))
    eps = eps if isinstance(eps, list) else eps.get("episodes", eps)
    seen = []
    for e in eps:
        if e.get("group") != "X" or e.get("deal") != deal:
            continue
        gold = e["sessions"][0]["gold"]
        rows = gold.get("rows") or [{"values": gold.get("values") or []}]
        for r in rows:
            v = r["values"]
            if len(v) == 2:
                key = (v[0]["value"], v[1]["value"])
                if key not in [k for k, _ in seen]:
                    seen.append((key, {"episode": e["id"], "template": e.get("template"), "g": v}))
    return [x[1] for x in seen]


def pairs_round5r(project_prefix):
    w = json.load(open(os.path.join(HERE, "round5", "worlds5.json")))
    out = []
    for pid, p in w["projects"].items():
        for r in p["risks"]:
            if r["kind"] == "data_inconsistency":
                out.append({"episode": r["id"], "template": "data_inconsistency", "g": None,
                            "claimed": r.get("claimed"), "pid": pid, "folder": p["folder"]})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--suite", choices=("round4x", "round5r"), required=True)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    home = os.path.realpath(a.home)
    if home.startswith(OWNER):
        raise SystemExit("refusing ~/.canongraph")
    os.environ["CANONGRAPH_HOME"] = home
    os.environ.setdefault("CG_ONNX_THREADS", "2")
    from canongraph import profile as P, slim, context_notes as CN
    import canongraph.server as S
    from canongraph.conflicts import issues as IS, service as CS
    report = {"suite": a.suite, "rows": []}
    profiles = [a.profile] if a.profile else (["deal_a", "deal_b"] if a.suite == "round4x" else [])
    for prof in profiles:
        P.set_active_profile(prof)
        S._reset_backend()
        idx = CS.index(S)
        iss = IS.issues(S, "open", 300)
        issue_keys = {(i["entity_id"], i["aspect"]) for i in iss["issues"]}
        planted = pairs_round4x(prof) if a.suite == "round4x" else pairs_round5r(prof)
        for pl in planted:
            row = {"profile": prof, "episode": pl["episode"], "template": pl["template"]}
            if pl["g"] is None:
                # Round 5 data_inconsistency: the deck claims N accounts / units, the register lists
                # fewer. Look for any finding whose sides are the claimed count and a smaller count.
                hits = [c for c in idx["conflicts"]
                        if any(_num(sd.get("value")) == pl["claimed"] for sd in c["sides"])]
            else:
                hits = _find(idx, pl["g"][0], pl["g"][1])
            if not hits:
                row["result"] = "missing"
                report["rows"].append(row)
                continue
            op = [c for c in hits if c["status"] == "open" and c["verdict"] == "conflict"]
            if op:
                c = op[0]
                row["result"] = "page" if (c["entity_id"], c["aspect"]) in issue_keys else "NOT-ON-PAGE"
                row["entity"], row["aspect"] = c.get("entity"), c["aspect"]
                notes = CN.for_entities(S, [c["entity_id"]], max_lines=4)
                row["note"] = next((n for n in notes if "sources disagree" in n), None)
                txt = slim.search(f"{c.get('entity')} {str(c['aspect']).replace('prop:', '')}")
                row["search_note"] = ("sources disagree" in txt) or ("[disputed]" in txt)
                row["search_chars"] = len(txt)
                row["search_within_cap"] = len(txt) <= slim.budget("SEARCH")
            else:
                c = hits[0]
                row["result"] = "explained" if c["status"] == "auto" else c["status"]
                row["entity"], row["aspect"] = c.get("entity"), c["aspect"]
                row["klass"], row["reason"] = c.get("klass"), c.get("klass_reason")
                row["not_on_page"] = (c["entity_id"], c["aspect"]) not in issue_keys
            report["rows"].append(row)
        report.setdefault("issues_open", {})[prof] = iss["open"]
        report.setdefault("explained", {})[prof] = iss["explained"]
    rows = report["rows"]
    report["summary"] = {k: sum(1 for r in rows if r["result"] == k)
                         for k in ("page", "explained", "missing", "NOT-ON-PAGE")}
    report["summary"]["answers_noted"] = sum(1 for r in rows if r.get("note") and r.get("search_note"))
    report["summary"]["payload_over_cap"] = sum(1 for r in rows if r.get("search_within_cap") is False)
    print(json.dumps(report, indent=1, default=str))
    if a.json:
        json.dump(report, open(a.json, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
