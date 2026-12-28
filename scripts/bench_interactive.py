"""Interactive latency on a SYNTHETIC large memory, while "another process" writes (cg31).

    python scripts/bench_interactive.py                    # default scale, prints p50/p95, exits 1
                                                           # when a route's p95 exceeds its budget
    python scripts/bench_interactive.py --scale 0.25 --rounds 4 --json out.json

What it builds (fictional, deterministic): organizations, people with roles, relationships
between them, board-pack style documents that state ARR / headcount for many organizations in
different quarters (so the conflicts index has hundreds of findings, near-duplicates included),
and pending findings that dispute people's roles (so the review queue's facets and every dossier
have contested values to evaluate). The engine runs in the desktop engine's mode
(CG_EXTRACTION_MODE=process); between rounds another connection appends to the log, as the
extract worker does, so every whole-memory cache keyed on the log is invalidated each round.

Each route is the request the app makes (desktop/app/src/lib/api.ts, conflicts.ts). Budgets are
p95 seconds per route — generous for a loaded laptop; the regressions this guards against were
10–90 s. tests/test_cg31_latency.py runs it at a small scale in the suite.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# --code PATH: measure another checkout's engine (the before/after comparison) on the same memory
if "--code" in sys.argv:
    REPO = os.path.abspath(sys.argv[sys.argv.index("--code") + 1])
sys.path.insert(0, REPO)

BUDGET = {"viewdata": 2.0, "viewdata_types": 2.0, "entity": 2.0, "neighbors": 1.0,
          "proposals_facets": 3.0, "proposals": 1.5, "conflicts": 1.0, "resolve": 1.5,
          "conflicts_after_resolve": 1.0, "undo": 1.5, "activity": 2.0, "schema": 1.5,
          "topology": 1.5, "schema_auto": 1.0, "status": 1.0, "documents": 1.0}
ROLES = ["Chief Executive Officer", "Chief Financial Officer", "Chief Operating Officer",
         "Head of Sales", "Head of Product", "General Counsel", "Head of Data"]


def _ent(etype, name, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _rel(key, ft, fk, tt, tk):
    return {"kind": "relationship", "payload": {"rel_key": key, "from_type": ft, "from_key": fk,
                                                "to_type": tt, "to_key": tk}}


def _bulk_findings(S, rng, people, docs, chunks, n_accepted, n_pending):
    """cg31: findings at the owner's scale without one `propose` call each — the SAME events the
    write path appends (`proposals.build`, and for an accepted one the fact right before its
    `proposal_resolved`, as `_resolve_proposal` writes them), in batches, then one projection."""
    from datetime import datetime, timezone
    from canongraph import proposals as _p
    s = S._store()
    now = datetime.now(timezone.utc).isoformat()
    lines = []
    for doc_id, text in docs:
        pos = 0
        for line in text.split("\n"):
            if " is the " in line:
                ch = next((c for c in chunks.get(doc_id, []) if c["char_start"] <= pos <
                           c["char_end"]), None)
                if ch:
                    lines.append((doc_id, ch["chunk_id"], pos, pos + len(line)))
            pos += len(line) + 1
    events = []
    for i in range(n_accepted + n_pending):
        name = people[i % len(people)]
        doc_id, chunk_id, a, b = lines[i % len(lines)]
        change = {"kind": "entity", "entity_type": "person", "entity_key": name,
                  "properties": {"name": name, "role": f"{rng.choice(ROLES)} {i}"}}
        pay = _p.build("document_extraction", change, evidence=[{
            "chunk_id": chunk_id, "doc_id": doc_id, "char_start": a, "char_end": b}],
            actor="bench", confidence=0.1)
        events.append({"kind": "proposal_created", "actor": "bench", "payload": pay})
        if i < n_accepted:
            events.append({"kind": "entity", "entity_type": "person", "entity_key": name,
                           "payload": {"properties": change["properties"]}})
            events.append({"kind": "proposal_resolved", "actor": "bench", "payload":
                           _p.build_resolution(pay["proposal_id"], "accepted",
                                               resolved_by="bench", resolved_at=now)})
        if len(events) >= 1500:
            s.append_events(events)
            events = []
    if events:
        s.append_events(events)
    with s.write_lock():
        s.apply_incremental(floor=S._demote_floor())
        S._projector().project()


def build(scale: float = 1.0, seed: int = 31, home: str | None = None,
          findings: int = 0):
    """A fictional memory; returns (server module, home dir, facts about it). `findings`
    (cg31): that many MORE findings, ~80% accepted, written in bulk — the owner's memory had
    13,000 proposals over 7,300 entities."""
    rng = random.Random(seed)
    n_org, n_people = int(1500 * scale) or 20, int(900 * scale) or 12
    n_docs, n_pending = max(6, int(48 * scale)), max(12, int(300 * scale))
    home = home or tempfile.mkdtemp(prefix="cg-bench-int-")
    os.environ["CANONGRAPH_HOME"] = home
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_SPOTTER",
              "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN"):
        os.environ.pop(v, None)
    os.environ.setdefault("CG_EMBEDDER", "model2vec")
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("bench", topology_src=os.path.join(REPO, "canongraph", "topologies",
                                                         "universal.yaml"))
    P.set_active_profile("bench")
    S._reset_backend()
    orgs = [f"Org {i:04d} Holdings" for i in range(n_org)]
    people = [f"Person {i:04d} Example" for i in range(n_people)]
    events = [_ent("organization", o) for o in orgs]
    events += [_ent("person", p, role=rng.choice(ROLES)) for p in people]
    for i in range(0, len(events), 500):
        S.ingest(events[i:i + 500])
    rels = []
    for i, p in enumerate(people):
        rels.append(_rel("works_at", "person", p, "organization", orgs[i % n_org]))
    for _ in range(n_org):
        a, b = rng.sample(orgs, 2)
        rels.append(_rel("partner_of", "organization", a, "organization", b))
    hub = orgs[0]
    for o in orgs[1:min(n_org, 120)]:
        rels.append(_rel("customer_of", "organization", o, "organization", hub))
    for i in range(0, len(rels), 500):
        S.ingest(rels[i:i + 500])
    focus = orgs[:max(8, n_org // 20)]
    docs = []
    for d in range(n_docs):
        q, y = d % 4 + 1, 2024 + (d // 8) % 3
        lines = [f"# Board pack Q{q} {y} - pack {d}", ""]
        for o in rng.sample(focus, min(len(focus), 30)):
            lines.append(f"{o} reported ARR of ${rng.choice([38.4, 41.0, 44.2, 47.5])}M.")
            lines.append(f"{o} has {rng.choice([120, 135, 150])} employees.")
        for p in rng.sample(people, min(len(people), 20)):
            lines.append(f"{p} is the {rng.choice(ROLES)}.")
        text = "\n".join(lines)
        S.ingest_document(f"pack{d:03d}.md", text, source=f"pack{d:03d}.md")
        docs.append((f"pack{d:03d}.md", text))
    if n_docs >= 2:                         # an exact copy: near-duplicate conflicts
        S.ingest_document("pack-copy.md", docs[0][1].replace("pack 0", "pack 0 copy"),
                          source="pack-copy.md")
    chunks = {}
    for c in S._store().document_chunks_all():
        chunks.setdefault(c["doc_id"], []).append(c)
    made = 0
    for doc_id, text in docs:
        for line_start in [i for i, ch in enumerate(text) if ch == "\n"]:
            if made >= n_pending:
                break
            line = text[line_start + 1:text.find("\n", line_start + 1) % (len(text) + 1)]
            if " is the " not in line:
                continue
            name = line.split(" is the ")[0]
            a = line_start + 1
            ch = next((c for c in chunks.get(doc_id, []) if c["char_start"] <= a <
                       c["char_end"]), None)
            if ch is None:
                continue
            S.propose(origin="document_extraction", confidence=0.1, change={
                "kind": "entity", "entity_type": "person", "entity_key": name,
                "properties": {"name": name, "role": rng.choice(ROLES)}},
                evidence=[{"chunk_id": ch["chunk_id"], "doc_id": doc_id, "char_start": a,
                           "char_end": a + len(line)}])
            made += 1
    if findings:
        _bulk_findings(S, rng, people, docs, chunks, int(findings * 0.8),
                       findings - int(findings * 0.8))
        made += findings
    from canongraph.conflicts import service
    service.index(S)                         # what the worker builds at the end of its batch
    return S, home, {"orgs": n_org, "people": n_people, "documents": n_docs + 1,
                     "pending": made, "hub": hub, "person": people[0]}


def _other_process_writes(S, i):
    from canongraph.viewer import _open_log_store
    log = _open_log_store(S._resolved())
    try:
        log.append_events([_ent("topic", f"Worker topic {i}")])
    finally:
        log.close()


def measure(S, facts, rounds: int = 5):
    from urllib.parse import quote
    from starlette.testclient import TestClient
    os.environ["CG_EXTRACTION_MODE"] = "process"
    from canongraph import derived
    real_request = derived.request
    derived.request = lambda *a, **k: None     # no worker in the bench: nothing to ask
    try:
        return _measure(S, facts, rounds)
    finally:
        derived.request = real_request


def _measure(S, facts, rounds):
    from urllib.parse import quote
    from starlette.testclient import TestClient
    cl = TestClient(S.build_rest_app())
    res = {k: [] for k in BUDGET}

    def t(name, method, path, body=None):
        t0 = time.perf_counter()
        r = cl.request(method, path, json=body)
        res[name].append(time.perf_counter() - t0)
        assert r.status_code == 200, (name, r.status_code, r.text[:300])
        return r.json()
    for i in range(rounds):
        _other_process_writes(S, i)
        t("viewdata", "GET", "/v1/viewdata?limit=400")
        t("viewdata_types", "GET", "/v1/viewdata?limit=400&types=organization,person")
        who = facts["hub"] if i % 2 == 0 else facts["person"]
        t("entity", "GET", f"/v1/entity/{quote(who)}")
        t("neighbors", "GET", f"/v1/neighbors/{quote(who)}?hops=1&limit=25")
        t("proposals_facets", "GET", "/v1/proposals?status=pending&facets=1&limit=50")
        t("proposals", "GET", "/v1/proposals?status=pending&limit=50")
        t("schema", "GET", "/v1/schema")
        t("topology", "GET", "/v1/topology")
        t("schema_auto", "GET", "/v1/schema/auto")
        t("status", "GET", "/v1/memory_status")
        t("documents", "GET", "/v1/documents?limit=200")
        lst = t("conflicts", "GET", "/v1/conflicts?limit=200&collapse=1")
        cs = [c for g in lst["groups"] for c in g["conflicts"]]
        if cs:
            c = cs[i % len(cs)]
            t("resolve", "POST", "/v1/conflicts/resolve", {"id": c["id"],
                                                           "resolution": "not_a_conflict"})
            t("conflicts_after_resolve", "GET", "/v1/conflicts?limit=200&collapse=1")
            t("undo", "POST", "/v1/conflicts/undo", {"id": c["id"]})
        t("activity", "GET", "/v1/activity?limit=20")
    out = {}
    for k, v in res.items():
        if not v:
            continue
        v = sorted(v)
        p95 = v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]
        out[k] = {"n": len(v), "p50": round(statistics.median(v), 3), "p95": round(p95, 3),
                  "max": round(v[-1], 3), "budget": BUDGET[k], "ok": p95 <= BUDGET[k]}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--findings", type=int, default=0,
                    help="bulk findings on top (13000 with --scale 3: the owner's size)")
    ap.add_argument("--json")
    ap.add_argument("--code", help="the checkout whose engine is measured (default: this one)")
    a = ap.parse_args()
    t0 = time.time()
    S, home, facts = build(a.scale, findings=a.findings)
    built = round(time.time() - t0, 1)
    try:
        report = measure(S, facts, a.rounds)
    finally:
        S._reset_backend()
        shutil.rmtree(home, ignore_errors=True)
    print(json.dumps({"memory": facts, "built_seconds": built, "routes": report}, indent=1))
    if a.json:
        json.dump({"memory": facts, "routes": report}, open(a.json, "w"), indent=1)
    sys.exit(0 if all(r["ok"] for r in report.values()) else 1)


if __name__ == "__main__":
    main()
