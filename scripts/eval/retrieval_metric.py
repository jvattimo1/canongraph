"""Free, model-free retrieval metric: recall@k and MRR of `search` over fictional corpora.

    python scripts/eval/retrieval_metric.py build  --corpus DIR --home HOME [--only-cited Q.yaml]
    python scripts/eval/retrieval_metric.py run    --home HOME --questions Q.yaml [--json out.json]
    python scripts/eval/retrieval_metric.py probes --home HOME --out probes.yaml
    python scripts/eval/retrieval_metric.py run    --home HOME --questions probes.yaml

Two question sources, both document-level (a hit is a returned passage whose source file is one
the question's gold names):

  * the deal-flow questions (tests/eval/dealflow/questions.yaml; gold = `citations[].file`), over
    the corpus `python -m tests.eval.dealflow.render` writes (template prose, no model);
  * known-item probes over any folder (`probes`): three distinctive sentences per document become
    a keyword query (its six rarest words in the corpus), gold = that document. The probe file is
    written ONCE and reused, so two code versions are scored on identical queries.

Reported: recall@1 / @5 / @10 (any gold document among the top k passages), set coverage@10 (share
of the gold documents reached) and MRR (reciprocal rank of the first gold passage). No model call,
no network: the embedder is the bundled one. Never points at ~/.canongraph.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from typing import Dict, List

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
OWNER = os.path.realpath(os.path.expanduser("~/.canongraph"))
PROFILE = "rm"


def _bind(home: str, profile: str = PROFILE):
    if os.path.realpath(home).startswith(OWNER):
        raise SystemExit("refusing to use ~/.canongraph")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CANONGRAPH_PROFILE": profile,
                       "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "background",
                       "CG_SPOTTER": "off"})
    import canongraph.server as S
    from canongraph import llm
    llm.clear_endpoint()
    return S


def _load_q(path: str) -> List[Dict]:
    if path.endswith((".yaml", ".yml")):
        import yaml
        return yaml.safe_load(open(path))
    return json.load(open(path))


def cmd_build(a) -> None:
    home = a.home
    os.makedirs(home, exist_ok=True)
    stage = tempfile.mkdtemp(prefix="rm-stage-")
    os.environ["CG_INGEST_ROOTS"] = os.path.realpath(stage)
    S = _bind(home)
    from canongraph import profile as P
    src = os.path.join(REPO, "topologies", "universal.yaml")
    os.environ["CG_DEFAULT_TEMPLATE"] = "universal"
    P.create_profile(PROFILE, topology_src=src if os.path.exists(src) else None)
    P.set_active_profile(PROFILE)
    S._reset_backend()
    files = sorted(p for p in glob.glob(os.path.join(a.corpus, "**", "*"), recursive=True)
                   if os.path.isfile(p) and f"{os.sep}_text{os.sep}" not in p)   # _text = the agents' mirror
    if a.only_cited:
        cited = {c["file"] for q in _load_q(a.only_cited) for c in q.get("citations", [])}
        keep = [p for p in files if os.path.basename(p) in cited]
        rest = [p for p in files if os.path.basename(p) not in cited]
        random.Random(5).shuffle(rest)
        files = sorted(keep + rest[:a.extra])
    t0 = time.monotonic()
    for p in files:
        dst = os.path.join(os.path.realpath(stage), os.path.basename(p))
        shutil.copy(p, dst)
        try:
            S.ingest_file(dst)
        except Exception as exc:  # noqa: BLE001
            print("ingest failed", type(exc).__name__, file=sys.stderr)
    # Retrieval needs the chunks and their vectors, which exist once ingest returns. Entity
    # extraction (the graph prior) is left out of BOTH sides of any comparison: it is slow, and
    # none of the code under test touches it.
    print(f"built {len(files)} files in {time.monotonic() - t0:.0f}s", flush=True)
    sys.stdout.flush()
    os._exit(0)


_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'-]{3,}")


def cmd_probes(a) -> None:
    S = _bind(a.home)
    docs = S._store().query("SELECT doc_id, source, text FROM document ORDER BY doc_id")
    df: Dict[str, int] = {}
    toks = {}
    for d in docs:
        ws = {w.lower() for w in _WORD.findall(d["text"] or "")}
        toks[d["doc_id"]] = ws
        for w in ws:
            df[w] = df.get(w, 0) + 1
    rnd = random.Random(11)
    out = []
    for d in docs:
        sents = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", d["text"] or "")
                 if 60 <= len(s.strip()) <= 300]
        rnd.shuffle(sents)
        for s in sents[:a.per_doc]:
            ws = sorted({w.lower() for w in _WORD.findall(s)}, key=lambda w: (df.get(w, 0), w))
            if len(ws) < 4:
                continue
            q = " ".join(ws[:6])
            out.append({"id": f"probe{len(out)}", "question": q,
                        "citations": [{"file": os.path.basename(d["source"] or d["doc_id"])}]})
    if a.limit and len(out) > a.limit:
        random.Random(13).shuffle(out)
        out = sorted(out[:a.limit], key=lambda x: x["id"])
        for i, q in enumerate(out):
            q["id"] = f"probe{i}"
            q["type"] = "probe"
    if a.out.endswith((".yaml", ".yml")):
        import yaml
        yaml.safe_dump(out, open(a.out, "w"), sort_keys=False, allow_unicode=True)
    else:
        json.dump(out, open(a.out, "w"), indent=1)
    print(len(out), "probes")


def cmd_mkq(a) -> None:
    """Gold from the Round 4 / Round 5 frozen episode files: each graded question whose `carriers`
    (the documents that carry the answer) are known. type = the round's group letter. Round 4 is
    one memory per deal room, so the question carries its `deal`; a hit is a carrier's basename."""
    out = []
    if a.round == "r4":
        eps = json.load(open(os.path.join(REPO, "scripts", "eval", "round4", "episodes.json")))
        for e in eps:
            for i, s in enumerate(e["sessions"]):
                if s.get("carriers") and not s.get("no_cite") and s.get("graded", True):
                    out.append({"id": f"{e['id']}#{i}", "question": s["user"], "type": e["group"],
                                "deal": e["deal"],
                                "citations": [{"file": os.path.basename(c)} for c in s["carriers"]]})
    else:
        t = json.load(open(os.path.join(REPO, "scripts", "eval", "round5", "tracks5.json")))
        for pid, p in t["projects"].items():
            for sess in p["sessions"]:
                for tk in sess["tasks"]:
                    if tk.get("carriers"):
                        txt = re.sub(r"^[A-Z]+\d+\.\s*", "", tk["text"])
                        out.append({"id": tk["item_id"], "question": txt, "type": tk["group"],
                                    "project": pid,
                                    "citations": [{"file": os.path.basename(c)} for c in tk["carriers"]]})
    json.dump(out, open(a.out, "w"), indent=1)
    print(len(out), "questions")


def cmd_run(a) -> None:
    S = _bind(a.home, a.profile or PROFILE)
    qs = [q for q in _load_q(a.questions) if q.get("citations")]
    if a.split:
        qs = [q for q in qs if q.get("split") == a.split]
    if a.deal:
        qs = [q for q in qs if q.get("deal") == a.deal]
    ks = (1, 5, 10)
    hit = {k: 0 for k in ks}
    cov, rr, n = 0.0, 0.0, 0
    per, lat, cpu = [], [], []
    S.search("warm up the models", top_k=3)
    for q in qs:
        gold = {os.path.basename(c["file"]) for c in q["citations"]}
        t0, c0 = time.monotonic(), time.process_time()
        r = S.search(q["question"], top_k=10)
        lat.append(time.monotonic() - t0)
        cpu.append(time.process_time() - c0)
        srcs = [os.path.basename(p.get("source") or p.get("doc_id") or "")
                for p in r.get("passages", [])]
        n += 1
        first = next((i for i, s in enumerate(srcs, 1) if s in gold), None)
        per.append({"id": q["id"], "type": q.get("type") or q.get("kind") or "?", "rank": first,
                    "cov": len(gold & set(srcs)) / len(gold),
                    "p10": sum(1 for x in srcs if x in gold) / max(1, len(srcs))})
        for k in ks:
            if first is not None and first <= k:
                hit[k] += 1
        cov += len(gold & set(srcs)) / len(gold)
        rr += 1.0 / first if first else 0.0
    lat.sort()
    res = {"n": n, **{f"recall@{k}": round(hit[k] / n, 4) for k in ks},
           "coverage@10": round(cov / n, 4), "mrr": round(rr / n, 4),
           "p50_s": round(lat[len(lat) // 2], 3), "p95_s": round(lat[int(len(lat) * .95) - 1], 3),
           "cpu_p50_s": round(sorted(cpu)[len(cpu) // 2], 3),
           "cpu_p95_s": round(sorted(cpu)[int(len(cpu) * .95) - 1], 3)}
    print(json.dumps(res))
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)
    if a.dump:
        json.dump({"summary": res, "per": per}, open(a.dump, "w"))


def cmd_agg(a) -> None:
    """Pool several `run --dump` files into one table: overall and per question type."""
    per = []
    lat = []
    for f in a.dumps:
        d = json.load(open(f))
        per += d["per"]
        lat.append((d["summary"]["p50_s"], d["summary"]["p95_s"],
                    d["summary"].get("cpu_p50_s"), d["summary"].get("cpu_p95_s")))

    def row(items):
        n = len(items)
        r = {"n": n}
        for k in (1, 5, 10):
            r[f"r@{k}"] = round(sum(1 for i in items if i["rank"] and i["rank"] <= k) / n, 3)
        r["mrr"] = round(sum(1 / i["rank"] for i in items if i["rank"]) / n, 3)
        r["p@10"] = round(sum(i.get("p10", 0) for i in items) / n, 3)
        r["cov@10"] = round(sum(i.get("cov", 0) for i in items) / n, 3)
        return r
    print("ALL", json.dumps(row(per)), "p95s", [x[1] for x in lat], "cpu_p50/p95", [(x[2], x[3]) for x in lat])
    for t in sorted({i["type"] for i in per}):
        print(f"  {t:>14}", json.dumps(row([i for i in per if i["type"] == t])))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--corpus", required=True)
    b.add_argument("--home", required=True)
    b.add_argument("--only-cited")
    b.add_argument("--extra", type=int, default=150)
    p = sub.add_parser("probes")
    p.add_argument("--home", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--per-doc", type=int, default=3)
    p.add_argument("--limit", type=int, default=0, help="keep a seeded random sample of this many probes")
    r = sub.add_parser("run")
    r.add_argument("--home", required=True)
    r.add_argument("--questions", required=True)
    r.add_argument("--split")
    r.add_argument("--json")
    r.add_argument("--deal", help="only the questions of this deal room (Round 4 gold)")
    r.add_argument("--profile", help="the memory in --home to search (default: the build's)")
    r.add_argument("--dump", help="write per-question ranks (for `agg`)")
    m = sub.add_parser("mkq")
    m.add_argument("--round", choices=("r4", "r5"), required=True)
    m.add_argument("--out", required=True)
    g = sub.add_parser("agg")
    g.add_argument("dumps", nargs="+")
    a = ap.parse_args()
    {"build": cmd_build, "probes": cmd_probes, "run": cmd_run, "mkq": cmd_mkq,
     "agg": cmd_agg}[a.cmd](a)


if __name__ == "__main__":
    main()
