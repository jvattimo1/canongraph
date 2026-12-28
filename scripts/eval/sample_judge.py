"""Sampled precision judge (real-use evaluation): how many of the facts a built memory holds are
right, measured on a stratified random sample read against its own evidence.

    python scripts/eval/sample_judge.py run <memory dir | log.sqlite> --out DIR
                                        [--n 150] [--seed 7] [--model opus] [--batch 10]
                                        [--cache FILE] [--status accepted,pending]
    python scripts/eval/sample_judge.py sample <memory> --out DIR      # draw + show, no judging
    --graph   sample only facts the GRAPH holds now: an accepted entity that is a live node (not
              demoted; a spine node when admission is on — Graph 2.0 D2, canongraph/spine.py,
              `CG_SPINE_ADMISSION=off` for the same memory without it) and an accepted relation
              whose edge is live between two such nodes. Needs the repo importable.

FACT KINDS (strata)
  entity       an entity finding (node) from document extraction
  relation     a relationship finding, sub-stratified by relation type (rel_key)
  observation  a dated metric observation (subject · measure · period = value) with its quote/cell
  table        any finding whose extractor is the table reader (rows/cells -> nodes/edges)
Only findings whose status is in --status are sampled (default accepted + pending, i.e. what the
graph shows as fact or tentative fact). The quota is split evenly over the non-empty kinds and,
within `relation`, over relation types by sqrt(count) (>= 1 each).

EVIDENCE: the document text around each evidence span (±--window chars, span marked «…»), or the
observation's quote / cell. A judge (Claude headless, default opus, no tools) reads the evidence
and marks each fact right / wrong / unsure with a one-line reason, in batches.

CACHE: judgements are keyed by (fact fingerprint, evidence hash) in a JSONL cache, so a rerun on a
rebuilt memory only judges facts (or evidence) it has not seen.

OUTPUT: DIR/sample.jsonl, DIR/judgements.jsonl, DIR/precision.json, DIR/precision.md — precision
= right / (right + wrong) per kind, per relation type and per status, with 95% Wilson intervals;
unsure is reported apart. Holds no client content; the outputs do (keep them outside the repo).
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import hashlib
import json
import math
import os
import random
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import headless as H  # noqa: E402

KINDS = ("entity", "relation", "observation", "table")

JUDGE_SYSTEM = """You audit facts that a document-reading system extracted into a knowledge graph.
For each numbered fact you get the fact and the evidence passage it was extracted from (the span
it came from is marked «like this»). Judge ONLY against that evidence:
- right: the evidence states or directly implies the fact (names, direction of the relation,
  number, unit and period all correct). For an entity: it is a real, specific thing of that type
  named in the evidence (not a heading, column label, sentence fragment, generic phrase or number).
- wrong: the evidence contradicts it, the type/direction/value/period is wrong, or the "entity" is
  junk (label, fragment, generic term) or of the wrong type.
- unsure: the evidence is insufficient to decide either way.
Reply with ONLY a JSON array: [{"i": <number>, "verdict": "right"|"wrong"|"unsure", "reason": "<= 20 words"}]"""


def _open(path: str) -> sqlite3.Connection:
    if os.path.isdir(path):
        cand = sorted(glob.glob(os.path.join(path, "**", "log.sqlite"), recursive=True))
        if not cand:
            raise SystemExit(f"no log.sqlite under {path}")
        path = cand[0]
    H.refuse_owner_home(path)
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _j(raw: Any) -> Any:
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None


def _short_props(props: Any, limit: int = 6) -> str:
    if not isinstance(props, dict):
        return ""
    items = [(k, v) for k, v in props.items() if k != "name" and v not in (None, "", [], {})]
    s = "; ".join(f"{k}={str(v)[:60]}" for k, v in items[:limit])
    return f" [{s}{'; …' if len(items) > limit else ''}]" if s else ""


class Memory:
    def __init__(self, path: str, window: int = 400):
        self.conn = _open(path)
        self.window = window
        self._docs: Dict[str, str] = {}

    def doc_text(self, doc_id: str) -> str:
        if doc_id not in self._docs:
            r = self.conn.execute("SELECT text FROM document WHERE doc_id = ?", (doc_id,)).fetchone()
            self._docs[doc_id] = (r[0] or "") if r else ""
        return self._docs[doc_id]

    def span(self, doc_id: str, a: Optional[int], b: Optional[int], quote: str = "") -> str:
        t = self.doc_text(doc_id)
        if t and isinstance(a, int) and isinstance(b, int) and 0 <= a <= b <= len(t):
            lo, hi = max(0, a - self.window), min(len(t), b + self.window)
            return (("…" if lo else "") + t[lo:a] + "«" + t[a:b] + "»" + t[b:hi] + ("…" if hi < len(t) else ""))
        if quote and t:
            i = t.find(quote)
            if i >= 0:
                return self.span(doc_id, i, i + len(quote))
        return f"«{quote}»" if quote else ""

    def graph_filter(self, path: str):
        """(entity ok?, relation ok?) predicates over a change: is that fact in the graph now."""
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from canongraph.topology import load_topology
        from canongraph.backends.sqlite_log_store import SqliteLogStore
        from canongraph import spine
        d = path if os.path.isdir(path) else os.path.dirname(path)
        t = load_topology(os.path.join(d, "topology.yaml"))
        st = SqliteLogStore(os.path.join(d, "log.sqlite"), **t.store_kwargs())
        st._spine_topology_hint = t
        adm = spine.admission(st)
        live = {r["entity_id"] for r in st.query("SELECT entity_id FROM entity WHERE demoted = 0")}
        nodes = live & adm.admitted if adm.active else live
        edges = {(r["rel_key"], r["a"], r["b"]) for r in st.query(
            "SELECT rel_key, from_entity_id a, to_entity_id b FROM relationship WHERE demoted = 0")}
        self.graph_stats = {"admission": adm.stats, "nodes": len(nodes)}

        def eid(t_, k):
            try:
                return st.find_endpoint_id(t_, k)
            except Exception:  # noqa: BLE001
                return None

        def ent_ok(ch):
            return eid(ch.get("entity_type"), ch.get("entity_key")) in nodes

        def rel_ok(ch):
            a, b = eid(ch.get("from_type"), ch.get("from_key")), eid(ch.get("to_type"), ch.get("to_key"))
            return a in nodes and b in nodes and (ch.get("rel_key"), a, b) in edges \
                and (not adm.active or adm.edge_ok(ch.get("rel_key"), a, b))
        return ent_ok, rel_ok

    def facts(self, statuses: Tuple[str, ...], graph: Optional[str] = None) -> List[Dict[str, Any]]:
        q = self.conn.execute
        ent_ok = rel_ok = None
        if graph:
            ent_ok, rel_ok = self.graph_filter(graph)
        status = {pid: st for pid, st in q("SELECT proposal_id, status FROM proposal")}
        out: List[Dict[str, Any]] = []
        seen = set()
        for (payload,) in q("SELECT payload FROM event_log WHERE kind = 'proposal_created'"):
            p = _j(payload) or {}
            pid = p.get("proposal_id")
            st = status.get(pid)
            if not pid or pid in seen or st not in statuses:
                continue
            seen.add(pid)
            ch = p.get("change") or {}
            ev = [e for e in (p.get("evidence") or []) if isinstance(e, dict) and e.get("doc_id")]
            if not ev:
                continue
            extractor = str((p.get("signals") or {}).get("extractor") or p.get("origin") or "")
            if graph and ((ch.get("kind") == "entity" and not ent_ok(ch)) or
                          (ch.get("kind") == "relationship" and not rel_ok(ch))):
                continue
            if ch.get("kind") == "entity":
                text = f"ENTITY: “{ch.get('entity_key')}” is a {ch.get('entity_type')}{_short_props(ch.get('properties'))}"
                sub = ch.get("entity_type") or "?"
                fp = ["entity", ch.get("entity_type"), str(ch.get("entity_key")).casefold()]
            elif ch.get("kind") == "relationship":
                text = (f"RELATION: “{ch.get('from_key')}” ({ch.get('from_type')}) —{ch.get('rel_key')}→ "
                        f"“{ch.get('to_key')}” ({ch.get('to_type')})")
                sub = ch.get("rel_key") or "?"
                fp = ["relation", ch.get("rel_key"), str(ch.get("from_key")).casefold(),
                      str(ch.get("to_key")).casefold()]
            else:
                continue
            kind = "table" if "table" in extractor.lower() else fp[0]
            e = ev[0]
            out.append({"kind": kind, "sub": sub, "status": st, "pid": pid, "fact": text,
                        "fingerprint": fp, "doc_id": e.get("doc_id"),
                        "ev": [e.get("char_start"), e.get("char_end")], "extractor": extractor})
        cols = {r[1] for r in q("PRAGMA table_info(observation)")}
        if {"obs_id", "value", "measure"} <= cols:
            names = {eid: (_j(pr) or {}).get("name") or nk
                     for eid, nk, pr in q("SELECT entity_id, natural_key, properties FROM entity")}
            for (oid, sid, meas, per, basis, val, unit, scale, cur, doc, cell, a, b, quote, trust,
                 sup, mlab, plab) in q(
                    "SELECT obs_id, subject_id, measure, period, basis, value, unit, scale, currency, "
                    "doc_id, cell, char_start, char_end, quote, trust, superseded_by, measure_label, "
                    "period_label FROM observation"):
                if sup or not doc:
                    continue
                st = "accepted" if str(trust or "").lower() not in ("tentative", "pending", "low") else "pending"
                if st not in statuses:
                    continue
                vtxt = " ".join(str(x) for x in (cur, val, scale, unit) if x not in (None, ""))
                text = (f"OBSERVATION: {names.get(sid, sid)} · {mlab or meas} · {plab or per}"
                        f"{' · ' + str(basis) if basis else ''} = {vtxt}")
                out.append({"kind": "observation", "sub": str(meas or "?"), "status": st, "pid": oid,
                            "fact": text, "fingerprint": ["observation", sid, meas, per, basis, val],
                            "doc_id": doc, "ev": [a, b], "quote": quote or "", "cell": cell or ""})
        return out

    def evidence(self, f: Dict[str, Any]) -> str:
        a, b = (f.get("ev") or [None, None])[:2]
        txt = self.span(f["doc_id"], a, b, f.get("quote") or "")
        if f.get("cell"):
            txt = f"(cell {f['cell']}) " + txt
        return f"[{f['doc_id']}]\n{txt}"


def sample(facts: List[Dict[str, Any]], n: int, seed: int) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    by_kind: Dict[str, List] = collections.defaultdict(list)
    for f in facts:
        by_kind[f["kind"]].append(f)
    kinds = [k for k in KINDS if by_kind[k]]
    if not kinds:
        return []
    quota = {k: n // len(kinds) + (1 if i < n % len(kinds) else 0) for i, k in enumerate(kinds)}
    # unused quota (a small kind) flows to the others
    spare = sum(max(0, quota[k] - len(by_kind[k])) for k in kinds)
    for k in kinds:
        quota[k] = min(quota[k], len(by_kind[k]))
    for k in sorted(kinds, key=lambda k: -len(by_kind[k])):
        add = min(spare, len(by_kind[k]) - quota[k])
        quota[k] += add
        spare -= add
    picked: List[Dict[str, Any]] = []
    for k in kinds:
        pool = by_kind[k]
        if k != "relation":
            picked += rng.sample(pool, quota[k])
            continue
        subs: Dict[str, List] = collections.defaultdict(list)
        for f in pool:
            subs[f["sub"]].append(f)
        if len(subs) > quota[k]:          # more types than quota: one each from the largest types
            keep = sorted(subs, key=lambda s: -len(subs[s]))[:quota[k]]
            subs = {s: subs[s] for s in keep}
        w = {s: math.sqrt(len(v)) for s, v in subs.items()}
        tot = sum(w.values())
        alloc = {s: min(len(subs[s]), max(1, round(quota[k] * w[s] / tot))) for s in subs}
        # trim / top up to the quota
        order = sorted(subs, key=lambda s: -len(subs[s]))
        while sum(alloc.values()) > quota[k]:
            s = max((s for s in order if alloc[s] > 1), key=lambda s: alloc[s], default=None)
            if s is None:
                break
            alloc[s] -= 1
        for s in order:
            while sum(alloc.values()) < quota[k] and alloc[s] < len(subs[s]):
                alloc[s] += 1
        for s in order:
            picked += rng.sample(subs[s], alloc[s])
    return picked


def _h(x: Any) -> str:
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


def judge(items: List[Dict[str, Any]], model: str, batch: int, cache_path: str) -> List[Dict[str, Any]]:
    cache: Dict[str, Dict[str, Any]] = {}
    if os.path.exists(cache_path):
        for line in open(cache_path, encoding="utf-8"):
            try:
                d = json.loads(line)
                cache[d["key"]] = d
            except (ValueError, KeyError):
                continue
    todo = [it for it in items if it["key"] not in cache]
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        prompt = "\n\n".join(f"### FACT {j}\n{it['fact']}\nEVIDENCE:\n{it['evidence']}"
                             for j, it in enumerate(chunk, 1))
        r = H.run_claude(prompt, model=model, system=JUDGE_SYSTEM, timeout=600)
        arr = H.extract_json(r.get("text") or "")
        got = {}
        if isinstance(arr, list):
            for v in arr:
                if isinstance(v, dict) and isinstance(v.get("i"), int):
                    got[v["i"]] = v
        with open(cache_path, "a", encoding="utf-8") as f:
            for j, it in enumerate(chunk, 1):
                v = got.get(j)
                if not v or v.get("verdict") not in ("right", "wrong", "unsure"):
                    continue          # unanswered: judged again next run
                rec = {"key": it["key"], "verdict": v["verdict"], "reason": str(v.get("reason", ""))[:200],
                       "model": model, "at": dt.datetime.now().isoformat(timespec="seconds")}
                cache[it["key"]] = rec
                f.write(json.dumps(rec) + "\n")
        print(f"judged {min(i + batch, len(todo))}/{len(todo)} new "
              f"({len(items) - len(todo)} cached)", flush=True)
    out = []
    for it in items:
        c = cache.get(it["key"])
        out.append({**it, "verdict": c["verdict"] if c else "unjudged", "reason": c.get("reason", "") if c else ""})
    return out


def precision(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    c = collections.Counter(r["verdict"] for r in rows)
    k, n = c["right"], c["right"] + c["wrong"]
    return {"sampled": len(rows), "right": k, "wrong": c["wrong"], "unsure": c["unsure"],
            "unjudged": c["unjudged"], "precision": round(k / n, 3) if n else None,
            "ci95": H.wilson(k, n)}


def report(judged: List[Dict[str, Any]], population: collections.Counter, meta: Dict[str, Any]) -> Dict[str, Any]:
    by = lambda key: {k: precision([r for r in judged if key(r) == k])  # noqa: E731
                      for k in sorted({key(r) for r in judged} - {None})}
    bk = by(lambda r: r["kind"])
    # population-weighted precision: strata are sampled equally, so re-weight by their size
    tot = sum(population.get(k, 0) for k in bk)
    wp = var = 0.0
    for k, p in bk.items():
        n = p["right"] + p["wrong"]
        if not n or not tot:
            continue
        w = population.get(k, 0) / tot
        wp += w * p["precision"]
        var += w * w * p["precision"] * (1 - p["precision"]) / n
    weighted = {"precision": round(wp, 3) if tot else None,
                "ci95": [round(max(0.0, wp - 1.96 * var ** 0.5), 3), round(min(1.0, wp + 1.96 * var ** 0.5), 3)]
                if tot else None}
    return {"meta": meta, "population": dict(population), "overall": precision(judged),
            "overall_weighted": weighted,
            "by_kind": by(lambda r: r["kind"]),
            "by_relation_type": by(lambda r: r["sub"] if r["kind"] == "relation" else None),
            "by_status": by(lambda r: r["status"]),
            "by_kind_status": by(lambda r: f"{r['kind']}/{r['status']}")}


def _fmt(p: Dict[str, Any]) -> str:
    if p["precision"] is None:
        return "—"
    lo, hi = p["ci95"]
    return f"{p['precision']:.0%} ({lo:.0%}–{hi:.0%})"


def markdown(rep: Dict[str, Any]) -> str:
    L = [f"# Sampled precision — {rep['meta'].get('date', '')}", "",
         f"Judge {rep['meta'].get('model')} · sample {rep['overall']['sampled']} of "
         f"{sum(rep['population'].values())} facts · seed {rep['meta'].get('seed')}", "",
         "Precision = right / (right + wrong), 95% Wilson interval; unsure is not counted either way.", "",
         "| slice | population | sampled | right | wrong | unsure | precision |", "|---|---|---|---|---|---|---|"]

    def row(name, p, pop=""):
        return (f"| {name} | {pop} | {p['sampled']} | {p['right']} | {p['wrong']} | {p['unsure']} | "
                f"{_fmt(p)} |")
    L.append(row("**overall (sample)**", rep["overall"], sum(rep["population"].values())))
    w = rep.get("overall_weighted") or {}
    if w.get("precision") is not None:
        L.append(f"| **overall, weighted by population** | | | | | | {w['precision']:.0%} "
                 f"({w['ci95'][0]:.0%}–{w['ci95'][1]:.0%}, normal approx.) |")
    for k, p in rep["by_kind"].items():
        L.append(row(f"kind: {k}", p, rep["population"].get(k, "")))
    for k, p in rep["by_status"].items():
        L.append(row(f"status: {k}", p))
    for k, p in rep["by_relation_type"].items():
        L.append(row(f"relation: {k}", p))
    return "\n".join(L) + "\n"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "sample"):
        p = sub.add_parser(name)
        p.add_argument("memory")
        p.add_argument("--out", required=True)
        p.add_argument("--n", type=int, default=150)
        p.add_argument("--seed", type=int, default=7)
        p.add_argument("--status", default="accepted,pending")
        p.add_argument("--window", type=int, default=400)
        p.add_argument("--graph", action="store_true",
                       help="only facts the graph holds now (see the module docstring)")
        if name == "run":
            p.add_argument("--model", default="opus")
            p.add_argument("--batch", type=int, default=10)
            p.add_argument("--cache", help="judgement cache (default DIR/judge_cache.jsonl)")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    mem = Memory(a.memory, window=a.window)
    facts = mem.facts(tuple(s.strip() for s in a.status.split(",") if s.strip()),
                      graph=a.memory if a.graph else None)
    population = collections.Counter(f["kind"] for f in facts)
    picked = sample(facts, a.n, a.seed)
    for f in picked:
        f["evidence"] = mem.evidence(f)
        f["key"] = _h(f["fingerprint"]) + ":" + _h(f["evidence"])
    with open(os.path.join(a.out, "sample.jsonl"), "w", encoding="utf-8") as fh:
        for f in picked:
            fh.write(json.dumps(f, default=str) + "\n")
    print(f"population {dict(population)}  sampled {collections.Counter(f['kind'] for f in picked)}")
    if a.cmd == "sample":
        return
    judged = judge(picked, a.model, a.batch, a.cache or os.path.join(a.out, "judge_cache.jsonl"))
    with open(os.path.join(a.out, "judgements.jsonl"), "w", encoding="utf-8") as fh:
        for r in judged:
            fh.write(json.dumps({k: r[k] for k in ("kind", "sub", "status", "pid", "fact", "doc_id",
                                                   "verdict", "reason", "key")}, default=str) + "\n")
    rep = report(judged, population, {"date": dt.date.today().isoformat(), "model": a.model,
                                      "seed": a.seed, "n": a.n})
    json.dump(rep, open(os.path.join(a.out, "precision.json"), "w"), indent=1, default=str)
    open(os.path.join(a.out, "precision.md"), "w").write(markdown(rep))
    o = rep["overall"]
    print(f"precision {_fmt(o)}  right {o['right']} wrong {o['wrong']} unsure {o['unsure']} "
          f"unjudged {o['unjudged']}")


if __name__ == "__main__":
    main()
