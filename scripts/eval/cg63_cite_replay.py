"""cg63 free measure: does what the slim `read` tool returns VERIFY when an agent quotes it verbatim?

No model, no `claude`. The Round 4 citation checker (scripts/eval/round3/grade.py::check_citation, frozen) is
run on quotes cut from `read` output of a COPY of a round 4 memory home:

  corpus    every line (>= 3 tokens) of every document's full `read`, quoted as the agent would; the share
            that verifies is the product's quotability.
  b2        each invalid citation of a recorded B2 run: read the cited sheet/page, find the line that states the
            same numbers, quote it verbatim, check it.

    python scripts/eval/cg63_cite_replay.py --run ~/.local/share/canongraph-eval/round4/dry1 \
        --home full --deal deal_a [--results r1fix] [--out /tmp/cg63.json]

Run it once per deal (a server binds one memory). The memory is COPIED; ~/.canongraph is refused.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--home", default="full")
    ap.add_argument("--deal", required=True)
    ap.add_argument("--results", default="r1fix")
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-lines", type=int, default=400)
    ap.add_argument("--repo", default=None, help="measure THIS checkout's canongraph/ (default: this one)")
    a = ap.parse_args()
    run = os.path.expanduser(a.run)
    if os.path.realpath(run).startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing the owner's ~/.canongraph")
    scratch = tempfile.mkdtemp(prefix="cg63cites-")
    home = os.path.join(scratch, "home")
    shutil.copytree(os.path.join(run, "homes", a.home), home)
    os.environ.update(CANONGRAPH_HOME=home, CANONGRAPH_PROFILE=a.deal, CG_CONDUCTOR="off",
                      CG_ONNX_THREADS="2", OMP_NUM_THREADS="2", CG_TRANSPORT="stdio")
    sys.path[:0] = [os.path.abspath(a.repo) if a.repo else REPO, os.path.join(REPO, "scripts", "eval", "round4"), os.path.join(REPO, "scripts", "eval", "round3")]
    import common                                   # noqa: F401
    import grade as GR
    import mirror as MI
    from canongraph import slim
    roots = {a.deal: os.path.join(run, "corpora", a.deal)}
    idx = MI.CorpusIndex(roots)

    def read_all(doc: str) -> str:
        out, cursor = [], 0
        for _ in range(60):
            t = slim.read(doc=doc, cursor=cursor)
            m = re.search(r'\(more: read\(doc=".*?", cursor=(\d+)\)', t)
            out.append(re.sub(r"\n\(more: read\(.*$", "", t, flags=re.S))
            if not m:
                break
            cursor = int(m.group(1))
        return "\n".join(out)

    docs = [d for d in re.findall(r"^- (.+?)(?: \[|$)", slim.read(), re.M)]
    res = {"deal": a.deal, "corpus": {"lines": 0, "valid": 0, "invalid": []}, "b2": []}
    files = [os.path.basename(f) for f in MI.corpus_files(roots[a.deal]) if not f.startswith(".") and "/" not in f]
    for f in files:
        did = f
        text = read_all(did)
        if text.startswith("no document"):
            continue
        n = 0
        for ln in text.splitlines():
            ln = ln.strip()
            if len(GR._toks(ln)) < 3 or ln.startswith(("=== ", "(more:")) or ln.startswith(did):
                continue
            if n >= a.max_lines:
                break
            n += 1
            v = GR.check_citation({"file": f, "locator": "", "quote": ln}, idx)
            m = re.match(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\] (([^:]{1,60}): (.+))$", ln)
            if m:                      # a call turn: quote it with the [mm:ss] stamp, without it, or the words alone
                c = res["corpus"]
                c["turns"] = c.get("turns", 0) + 1
                c["turns_as_printed"] = c.get("turns_as_printed", 0) + bool(v["valid"])
                nostamp = GR.check_citation({"file": f, "locator": "", "quote": m.group(2)}, idx)["valid"]
                words = GR.check_citation({"file": f, "locator": "", "quote": m.group(4)}, idx)["valid"]
                c["turns_without_stamp"] = c.get("turns_without_stamp", 0) + bool(nostamp)
                c["turns_words_only"] = c.get("turns_words_only", 0) + bool(nostamp or words)
            res["corpus"]["lines"] += 1
            res["corpus"]["valid"] += bool(v["valid"])
            if not v["valid"] and len(res["corpus"]["invalid"]) < 400:
                res["corpus"]["invalid"].append([f, ln[:100], v["why"]])
    rec_path = os.path.join(run, "results", a.results, "B2.jsonl")
    for l in open(rec_path):
        r = json.loads(l)
        ans = GR.extract_json(r.get("text") or "") or {}
        for c in ans.get("citations") or []:
            if not isinstance(c, dict):
                continue
            old = GR.check_citation(c, idx)
            if old["valid"] or old["why"] != "quote not in file":
                continue
            f = str(c.get("file") or "")
            if r["id"].split("_")[-1] and a.deal != ("deal_a" if r["id"].endswith("_A") else "deal_b"):
                continue
            sheet = (str(c.get("locator") or "").split("!")[0]) or None
            page = slim.read(doc=f, at=sheet) if sheet else read_all(f)
            nums = {n for n in re.findall(r"\d+(?:\.\d+)?", str(c.get("quote"))) if len(n) >= 3}
            best = None
            for ln in page.splitlines():
                got = set(re.findall(r"\d+(?:\.\d+)?", ln))
                if nums and nums <= got and (best is None or len(ln) < len(best)):
                    best = ln.strip()
            row = {"id": r["id"], "file": f, "old_quote": c.get("quote"), "new_quote": best}
            if best:
                row["new_valid"] = GR.check_citation({"file": f, "locator": c.get("locator"), "quote": best}, idx)["valid"]
            else:
                row["new_valid"] = None             # the figure is not on that page at all (derived / wrong doc)
            res["b2"].append(row)
    shutil.rmtree(scratch, ignore_errors=True)
    
    if a.out:
        json.dump(res, open(a.out, "w"), indent=1)
    c = res["corpus"]
    print({k: v for k, v in c.items() if k.startswith("turns")})
    print(f"corpus lines verbatim-valid: {c['valid']}/{c['lines']} = {c['valid'] / max(c['lines'], 1):.3f}")


if __name__ == "__main__":
    main()
