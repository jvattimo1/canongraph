"""Stage 7 — the upgrade path: memories written by EARLIER builds open, migrate and answer the same.

    python scripts/gate/upgrade.py [--bin <frozen cg-sidecar>] [--owner-copies] [--result out.json]

The fixtures are not reconstructions — they are written by the real earlier code:
  * v14 — the Kùzu era: commit 4bb996f (the last commit before "Phase 1 — one SQLite store per
    memory, Kùzu removed"; schema v14, a graph.kuzu beside the log, uuid entity ids, potion
    embeddings).
  * v18 — CanonGraph 2.0: commit ec86559 ("Phase 2 — cleanup, MCP 58->35"; schema v18, before
    every 2.1 change).
Each is extracted with `git archive` into a temp dir and run with the dev Python (the dev venv
still carries kuzu for exactly this). It creates a memory, writes entities, a relationship and
three documents, and RECORDS its own answers to a fixed query set. The current engine — the
frozen binary when given — then opens a COPY of that memory and must: reach the current schema
version, keep every document and entity, answer each query with the same top document, describe
the same entities, and leave graph.kuzu byte-identical.

--owner-copies additionally copies each of the owner's memories (~/.canongraph/*/log.sqlite +
chunk_vec.sqlite, through the SQLite BACKUP API — consistent even while the app has them open)
into a temp CANONGRAPH_HOME and opens the copies with the current engine. The originals are never
opened for writing; the report carries COUNTS only — no names, no content.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, Engine, mktemp, need, stage_main, tail  # noqa: E402

ERAS = [("v14 (Kùzu era, 4bb996f)", "4bb996f", 14), ("v18 (2.0, ec86559)", "ec86559", 18)]
DOCS = ["Harbor Analytics - Management Overview.md", "Tech DD - Platform Findings.md",
        "Commercial DD - Market Summary.md"]
# query -> the document that answers it (ground truth). The upgraded memory must answer each with
# that document; the OLD build's own answer is recorded and compared, but not required — a newer
# engine that answers a query the old one missed is an improvement, not a regression.
TRUTH = {"Who is the CEO of Harbor Analytics?": "Harbor Analytics - Management Overview.md",
         "engineering attrition in the platform team": "Tech DD - Platform Findings.md",
         "fleet routing software market size": "Commercial DD - Market Summary.md",
         "net revenue retention and gross margin": "Harbor Analytics - Management Overview.md"}
QUERIES = list(TRUTH)
ENTITIES = [("organization", "Harbor Analytics"), ("person", "Daniel Ferreira"),
            ("organization", "Meridian Freight")]

# Runs INSIDE the old tree (PYTHONPATH=<old>): writes the memory and records its answers.
WRITER = r"""
import json, os, sys
import canongraph.server as S
from canongraph import profile as P
spec = json.loads(os.environ["CG_GATE_SPEC"])
P.create_profile("legacy", topology_src="topologies/tech-diligence.yaml")
P.set_active_profile("legacy")
S._reset_backend()
S.ingest(events=[{"kind": "entity", "entity_type": t, "entity_key": k,
                  "payload": {"properties": {"name": k}}} for t, k in spec["entities"]])
S.ingest(events=[{"kind": "relationship", "payload": {
    "rel_key": "works_at", "from_type": "person", "from_key": "Daniel Ferreira",
    "to_type": "organization", "to_key": "Harbor Analytics", "properties": {}}}])
for name, text in spec["docs"].items():
    S.ingest_document(doc_id=name, text=text, source=name,
                      links=[{"entity_type": "organization", "entity_key": "Harbor Analytics"}])
ans = {"queries": {}, "entities": {}}
for q in spec["queries"]:
    ans["queries"][q] = [p["doc_id"] for p in S.search(q, top_k=3)["passages"]]
for t, k in spec["entities"]:
    d = S.describe_entity(k)
    ans["entities"][k] = sorted((d.get("properties") or (d.get("entity") or {}).get("properties") or {}).items())
print("GATE-ANSWERS " + json.dumps(ans))
"""


def build_fixture(era: tuple, python: str, out_home: str, log_path: str) -> dict:
    label, commit, _ver = era
    tree = mktemp(f"cg-gate-old-{commit}-")
    arch = subprocess.run(["git", "archive", commit, "canongraph", "topologies"], cwd=REPO,
                          capture_output=True, check=True).stdout
    subprocess.run(["tar", "x", "-C", tree], input=arch, check=True)
    corpus = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
    spec = {"entities": ENTITIES, "queries": QUERIES,
            "docs": {d: open(os.path.join(corpus, d)).read() for d in DOCS}}
    home = mktemp("cg-gate-oldhome-")
    env = {"PATH": "/usr/bin:/bin", "HOME": home, "CANONGRAPH_HOME": out_home, "PYTHONPATH": tree,
           "HF_HOME": os.environ.get("HF_HOME") or os.path.expanduser("~/.cache/huggingface"),
           "HF_HUB_OFFLINE": os.environ.get("CG_GATE_HF_OFFLINE", "1"), "CG_GATE_SPEC": json.dumps(spec), "PYTHONUNBUFFERED": "1"}
    with open(log_path, "ab") as log:
        log.write(f"\n=== writing the {label} fixture with {commit} ===\n".encode())
        log.flush()
        r = subprocess.run([python, "-c", WRITER], cwd=tree, env=env, capture_output=True,
                           timeout=900)
        log.write(r.stdout + r.stderr)
    need(r.returncode == 0, f"the {commit} writer failed:\n{tail(log_path, 20)}")
    line = next(ln for ln in r.stdout.decode().splitlines() if ln.startswith("GATE-ANSWERS "))
    return json.loads(line[len("GATE-ANSWERS "):])


def _sha(p: str) -> str:
    h = hashlib.sha256()
    for dp, _dn, fns in sorted(os.walk(p)) if os.path.isdir(p) else [(os.path.dirname(p), [], [os.path.basename(p)])]:
        for fn in sorted(fns):
            with open(os.path.join(dp, fn), "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def _schema_version(data_dir: str) -> int:
    con = sqlite3.connect(f"file:{os.path.join(data_dir, 'log.sqlite')}?mode=ro", uri=True)
    try:
        return con.execute("SELECT max(version) FROM schema_version").fetchone()[0] or 0
    finally:
        con.close()


def _counts(data_dir: str) -> dict:
    con = sqlite3.connect(f"file:{os.path.join(data_dir, 'log.sqlite')}?mode=ro", uri=True)
    try:
        out = {}
        for t in ("event_log", "entity", "relationship", "document"):
            try:
                out[t] = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            except sqlite3.Error:
                out[t] = None
        return out
    finally:
        con.close()


def upgrade(checks: Checks, args) -> None:
    log = args.log or os.path.join(mktemp("cg-gate-up-"), "upgrade.log")
    for era in ERAS:
        label, commit, ver = era
        if args.only and args.only not in label:
            continue
        if subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=REPO,
                          capture_output=True).returncode:
            checks.skip(f"{label}: opens, migrates, answers the same",
                        f"this copy's history has no commit {commit}; run it on the release machine")
            continue
        with checks.step(f"{label}: opens, migrates, answers the same") as box:
            written = mktemp("cg-gate-fixture-")
            ans = build_fixture(era, args.python, written, log)
            data = os.path.join(written, "legacy")
            v0, c0 = _schema_version(data), _counts(data)
            need(v0 == ver, f"the fixture is schema v{v0}, expected v{ver}")
            kuzu = os.path.join(data, "graph.kuzu")
            k0 = _sha(kuzu) if os.path.exists(kuzu) else None
            # the current engine opens a COPY (the fixture stays pristine for a post-mortem)
            home = mktemp("cg-gate-upgraded-")
            shutil.copytree(written, os.path.join(home, "cg"))
            eng = Engine(binary=args.bin, python=args.python, canongraph_home=os.path.join(home, "cg"),
                         log_path=log, spotter=False,
                         extra_env={"HF_HOME": args.hf_home} if args.hf_home else {})
            eng.start()
            try:
                eng.post("/api/v1/use_profile", {"name": "legacy"})
                got, mism, same = {}, [], 0
                for q, was in ans["queries"].items():
                    res = eng.post("/api/v1/search", {"query": q, "top_k": 3})
                    got[q] = [p["doc_id"] for p in res.get("passages") or []]
                    same += got[q][:1] == was[:1]
                    if got[q][:1] != [TRUTH[q]]:
                        mism.append(f"{q!r}: now {got[q][:1]} (old build: {was[:1]}, "
                                    f"truth: {TRUTH[q]})")
                # The list is served as of its last build while a fresh one is made behind it, so the
                # first answer after opening can be empty: ask again until it settles.
                t_docs = time.monotonic()
                docs = eng.get("/api/v1/documents?limit=100").get("documents") or []
                while len(docs) < len(DOCS) and time.monotonic() - t_docs < 20:
                    time.sleep(0.25)
                    docs = eng.get("/api/v1/documents?limit=100").get("documents") or []
                docs_s = time.monotonic() - t_docs
                need(sorted(d["doc_id"] for d in docs) == sorted(DOCS),
                     f"documents: {[d['doc_id'] for d in docs]}")
                for _t, k in ENTITIES:
                    e = eng.get("/api/v1/entity/" + k.replace(" ", "%20"))
                    props = sorted((e.get("properties") or {}).items())
                    for kv in ans["entities"][k]:
                        need(list(kv) in [list(p) for p in props], f"{k}: lost {kv} → {props}")
                rel = eng.get("/api/v1/neighbors/Daniel%20Ferreira")
                need("Harbor Analytics" in json.dumps(rel), "works_at edge lost")
                ms = eng.get("/api/v1/memory_status")
            finally:
                eng.stop()
            v1, c1 = _schema_version(os.path.join(home, "cg", "legacy")), _counts(os.path.join(home, "cg", "legacy"))
            from_code = _current_schema()
            need(v1 == from_code, f"migrated to v{v1}, the code is at v{from_code}")
            need(c1["document"] == c0["document"] and c1["entity"] == c0["entity"],
                 f"counts changed: {c0} → {c1}")
            if k0:
                need(_sha(os.path.join(home, "cg", "legacy", "graph.kuzu")) == k0,
                     "graph.kuzu was modified by the upgrade")
            need(not mism, "wrong answers after upgrade: " + "; ".join(mism))
            box["detail"] = (f"v{v0}→v{v1}; {c1['document']} docs, {c1['entity']} entities, "
                             f"{len(QUERIES)}/{len(QUERIES)} queries answered right "
                             f"({same}/{len(QUERIES)} identical to the old build's own answer)"
                             + ("; graph.kuzu untouched" if k0 else "")
                             + f"; list settled in {docs_s:.1f}s"
                             )
            box["metrics"] = {"old_answers": ans["queries"], "new_answers": got,
                              "memory_status_keys": sorted(ms)[:20]}
    if args.owner_copies:
        owner_copies(checks, args, log)
    else:
        checks.skip("owner memories (copies)", "opt-in: --owner-copies")


def _current_schema() -> int:
    import re
    src = open(os.path.join(REPO, "canongraph", "backends", "log_base.py")).read()
    body = src.split("_MIGRATIONS = [", 1)[1].split("\n]\n", 1)[0]
    return max(int(v) for v in re.findall(r"^    \((\d+), ", body, re.M))


def owner_copies(checks: Checks, args, log: str) -> None:
    """COPIES of ~/.canongraph/* via the SQLite backup API; counts only in the report."""
    src_home = os.path.expanduser("~/.canongraph")
    names = [n for n in sorted(os.listdir(src_home))
             if os.path.isfile(os.path.join(src_home, n, "log.sqlite"))]
    home = mktemp("cg-gate-owner-")
    cg = os.path.join(home, "cg")
    os.makedirs(cg)
    for n in names:
        dst = os.path.join(cg, n)
        os.makedirs(dst)
        for f in ("log.sqlite", "chunk_vec.sqlite"):
            s = os.path.join(src_home, n, f)
            if os.path.exists(s):
                a = sqlite3.connect(f"file:{s}?mode=ro", uri=True)
                b = sqlite3.connect(os.path.join(dst, f))
                a.backup(b)
                a.close()
                b.close()
        for f in ("topology.yaml", "profile.json"):
            if os.path.exists(os.path.join(src_home, n, f)):
                shutil.copy(os.path.join(src_home, n, f), os.path.join(dst, f))
    ok = bad = 0
    eng = Engine(binary=args.bin, python=args.python, canongraph_home=cg, log_path=log,
                 spotter=False, extra_env={"HF_HOME": args.hf_home} if args.hf_home else {})
    eng.start()
    try:
        for i, n in enumerate(names):
            before = _counts(os.path.join(cg, n))
            try:
                eng.post("/api/v1/use_profile", {"name": n})
                eng.post("/api/v1/search", {"query": "overview", "top_k": 3}, timeout=600)
                eng.get("/api/v1/viewdata?limit=50", timeout=600)
                after = _counts(os.path.join(cg, n))
                need(after["entity"] == before["entity"] and after["document"] == before["document"],
                     "counts changed")
                ok += 1
            except Exception as exc:  # noqa: BLE001
                bad += 1
                checks.fail(f"owner memory #{i + 1} (copy)", f"{type(exc).__name__} "
                            "(details withheld — owner data; see the stage log)")
                with open(log, "a") as fh:
                    fh.write(f"owner memory #{i + 1}: {exc}\n")
    finally:
        eng.stop()
    checks.expect("owner memories (copies) open and answer", bad == 0,
                  f"{ok}/{len(names)} opened, searched and read with unchanged counts")


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bin", help="the frozen cg-sidecar (default: the source tree)")
    ap.add_argument("--python", default=sys.executable, help="the dev python (runs the old code)")
    ap.add_argument("--hf-home")
    ap.add_argument("--log")
    ap.add_argument("--only", help="run only the era whose label contains this")
    ap.add_argument("--owner-copies", action="store_true")
    return ap


if __name__ == "__main__":
    stage_main(upgrade, _parser)
