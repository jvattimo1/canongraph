#!/usr/bin/env python3
"""cg218 - a SYNTHETIC large project of the shape of a real one, for memory measurement.

Built deterministically (no model, no network, invented names only) through the engine's own write
paths: documents and their tables through `server._ingest_document_impl` (chunks, versions, the
dated record, tables), findings through `server._propose_batch` (a proposal per entity, accepted
by the policy with its evidence span; the same finding in another document is a sighting),
relationships the same way, and one projection at the end.

Shape at `--scale 1.0` (the real project the numbers came from, counts only):
  1,500 documents, text 5 KB to 2 MB, about 600 MB in all
  2,700 tables, 47,000 columns, 440,000 rows (in 300 workbooks)
  11,000 entities with 60,000 mentions spread over the documents (a long tail: most named once)
  300 documents in 60 families (five versions of one document), 100 calls

`--shape text` (the default, cg218) is that text-heavy project. `--shape real` (cg241) is the
shape of the real large project measured on 4 Dec 2026 (counts and bytes only): LITTLE text (45 MB,
60,000 chunks), 635,000 `observation` events (a long tail: most documents a few, some
spreadsheets tens of thousands), 412 workbooks of 500,000 rows of 40 columns whose `table_records`
(1.1 GB) and `table_extracted` (400 MB) are payloads of up to 129 MB and 32 MB each, 1,500 reading
cards and the proposal / finding / entity events of the text shape. Every name and number invented.

    python scripts/eval/memory/make_project.py --out /path/to/dir --scale 0.1 [--shape real]

`--out` becomes CANONGRAPH_HOME (profile `synth`, active). It may take many minutes at 1.0; it is
not a test (tests build a 0.02 project through `build()`).
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import random
import sys
import time
from typing import Any, Dict, List, Tuple

SHAPE = {"documents": 1500, "text_mb": 600, "tables": 2700, "columns": 47000, "rows": 440000,
         "entities": 11000, "mentions": 60000, "family_docs": 300, "families": 60, "calls": 100,
         "relationships": 3000}

_SYL = ["ba", "ke", "lo", "mi", "ra", "ta", "ve", "zu", "no", "pe", "shi", "qua", "dor", "len",
        "mar", "sen", "tor", "vil", "cro", "fen", "gar", "hul", "jem", "kos", "nip", "ost", "pra",
        "sul", "tev", "wyn"]
_TYPES = [("person", 0.34), ("organization", 0.34), ("product", 0.10), ("project", 0.06),
          ("event", 0.06), ("decision", 0.04), ("place", 0.06)]


def _env(out: str) -> None:
    out = os.path.abspath(out)
    os.makedirs(out, exist_ok=True)
    os.environ["CANONGRAPH_HOME"] = os.path.join(out, "home")
    os.environ["CG_LOG_DIR"] = os.path.join(out, "logs")
    os.environ["CG_SUPPORT_DIR"] = os.path.join(out, "support")
    os.environ["CG_SPOTTER"] = "off"
    os.environ["CG_MAX_DOC_BYTES"] = str(4_000_000)
    os.environ["CG_INBOX_DRAIN_INTERVAL"] = "0"
    os.environ["CG_DEFER_ACTIONS"] = "0"
    os.environ["CG_MCP_TOOLS"] = "lean"
    os.environ.setdefault("CG_TABLE_MAX_CELLS", "1000000")
    for d in ("logs", "support"):
        os.makedirs(os.path.join(out, d), exist_ok=True)


def _words(rng: random.Random, n: int) -> List[str]:
    seen, out = set(), []
    while len(out) < n:
        w = "".join(rng.choice(_SYL) for _ in range(rng.randint(2, 4)))
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def _names(rng: random.Random, n: int) -> List[Tuple[str, str]]:
    """(type, invented name), unique case-folded; people get two words, organizations a suffix."""
    firsts, lasts, cores = _words(rng, 700), _words(rng, 900), _words(rng, 2500)
    suffix = ["Group", "Partners", "Holdings", "Labs", "Works", "Capital", "Systems", "Logistics"]
    out, seen = [], set()
    cum, acc = [], 0.0
    for _t, w in _TYPES:
        acc += w
        cum.append(acc)
    while len(out) < n:
        r = rng.random()
        t = _TYPES[min(bisect.bisect_left(cum, r), len(_TYPES) - 1)][0]
        if t == "person":
            nm = f"{rng.choice(firsts).title()} {rng.choice(lasts).title()}"
        elif t == "organization":
            nm = f"{rng.choice(cores).title()} {rng.choice(suffix)}"
        elif t == "product":
            nm = f"{rng.choice(cores).title()} {rng.choice(['Suite', 'Platform', 'Engine', 'Core'])}"
        elif t == "project":
            nm = f"Project {rng.choice(cores).title()}"
        elif t == "event":
            nm = f"{rng.choice(cores).title()} Summit {rng.randint(2019, 2026)}"
        elif t == "decision":
            nm = f"Adopt {rng.choice(cores)} for {rng.choice(cores)} rollout"
        else:
            nm = f"{rng.choice(cores).title()}ville"
        k = nm.casefold()
        if k in seen:
            continue
        seen.add(k)
        out.append((t, nm))
    return out


REAL = {"text_mb": 45, "workbooks": 412, "records_workbooks": 170, "rows": 720000, "columns": 50,
        "giant_rows": 60000, "records_rows": 660000, "observations": 635359, "cards": 1492, "trust": 1895}


def _sizes(rng: random.Random, n: int, total: int, lo: int = 5_000) -> List[int]:
    """Long-tailed text sizes in characters, `lo` to 2 MB, summing to about `total`."""
    raw = [min(max(rng.lognormvariate(0, 1.25), 0.02), 40.0) for _ in range(n)]
    scale = total / sum(raw)
    return [int(min(max(r * scale, lo), 2_000_000)) for r in raw]


def _wb_plan(rng: random.Random, n_wb: int, scale: float) -> List[Tuple[int, int]]:
    """[(rows, tables)] per workbook, the real shape: workbook 0 is the giant one (58,000 rows
    x 40 columns: about 129 MB of records and 32 MB of extracted cells at scale 1.0), the others a
    long tail sharing the rest of the 500,000 rows."""
    total = max(n_wb * 6, int(REAL["rows"] * scale))
    giant = max(40, int(REAL["giant_rows"] * scale))
    n_rec = max(1, int(REAL["records_workbooks"] * scale))      # the workbooks with records
    rec_rows = max(n_rec * 5, int(REAL["records_rows"] * scale))
    oth_rows = max(n_wb * 5, total - giant - rec_rows)
    w = [rng.lognormvariate(0, 1.0) for _ in range(n_wb - 1)]
    sr = sum(w[:n_rec - 1]) or 1.0
    so = sum(w[n_rec - 1:]) or 1.0
    plan = [(giant, 1)]
    for i, x in enumerate(w):
        rows = max(5, int((rec_rows * x / sr) if i < n_rec - 1 else (oth_rows * x / so)))
        rows = min(rows, max(5, int(giant * 0.8)))        # the giant one is the largest
        plan.append((rows, 1 + min(5, rows // 4000)))
    return plan


def _tables_fixed(rng: random.Random, vocab: List[str], n: int, rows: int, ncol: int) -> List[Dict[str, Any]]:
    out = []
    per = max(5, rows // n)
    for t in range(n):
        nc = max(4, int(rng.gauss(ncol, 3)))
        header = [f"{rng.choice(vocab)} {j}" for j in range(nc)]
        kinds = [rng.random() < 0.65 for _ in range(nc)]
        body = []
        for r in range(per):
            body.append([(round(rng.uniform(1, 9000), 2) if kinds[j] else
                          f"{rng.choice(vocab)}-{r % 97}") for j in range(nc)])
        out.append({"sheet": f"Sheet{t + 1}", "header": header, "rows": body, "header_row": 1,
                    "src_rows": list(range(2, per + 2)),
                    "src_cols": [chr(65 + j % 26) + (str(j // 26) if j >= 26 else "")
                                 for j in range(nc)]})
    return out


def _entity_plan(rng: random.Random, n_ent: int, n_mentions: int, n_docs: int,
                 sizes: List[int]) -> Dict[int, List[int]]:
    """doc index -> entity indexes named there. Most entities once; a Pareto tail of the rest."""
    counts = [1] * n_ent
    extra = max(0, n_mentions - n_ent)
    heavy = [rng.random() for _ in range(n_ent)]
    order = sorted(range(n_ent), key=lambda i: heavy[i])
    # the tail: 30% of the entities share the extra mentions by a power law
    tail = order[: max(1, int(n_ent * 0.3))]
    wts = [1.0 / (j + 1) ** 0.9 for j in range(len(tail))]
    cw = [0.0]
    for w in wts:
        cw.append(cw[-1] + w)
    for _ in range(extra):
        r = rng.random() * cw[-1]
        counts[tail[min(bisect.bisect_left(cw, r) - 1 if bisect.bisect_left(cw, r) else 0,
                        len(tail) - 1)]] += 1
    cum = []
    acc = 0
    for s in sizes:
        acc += s
        cum.append(acc)
    plan: Dict[int, List[int]] = {}
    for e, c in enumerate(counts):
        docs = set()
        while len(docs) < min(c, n_docs):
            docs.add(min(bisect.bisect_left(cum, rng.random() * acc), n_docs - 1))
        for d in docs:
            plan.setdefault(d, []).append(e)
    return plan


def _doc_text(rng: random.Random, vocab: List[str], size: int, ents: List[str],
              head: str) -> Tuple[str, List[Tuple[int, int, int]]]:
    """A document of about `size` characters; each of `ents` named once in its own sentence.
    Returns (text, [(entity position in `ents`, char_start, char_end)])."""
    parts: List[str] = [head + "\n\n"]
    pos = len(parts[0])
    spans: List[Tuple[int, int, int]] = []
    at = sorted(rng.sample(range(max(size // 700, len(ents) + 1)), len(ents))) if ents else []
    k = 0
    n_par = max(1, size // 700)
    for p in range(n_par):
        while k < len(at) and at[k] <= p:
            nm = ents[k]
            pre = "Per the review, "
            sent = f"{pre}{nm} confirmed the {rng.choice(vocab)} {rng.choice(vocab)} plan.\n\n"
            spans.append((k, pos + len(pre), pos + len(pre) + len(nm)))
            parts.append(sent)
            pos += len(sent)
            k += 1
        para = " ".join(rng.choices(vocab, k=110)).capitalize() + ".\n\n"
        parts.append(para)
        pos += len(para)
    while k < len(ents):
        nm = ents[k]
        sent = f"Also {nm} was present.\n\n"
        spans.append((k, pos + 5, pos + 5 + len(nm)))
        parts.append(sent)
        pos += len(sent)
        k += 1
    return "".join(parts), spans


def _tables(rng: random.Random, vocab: List[str], n: int, cols_avg: float, rows_avg: float,
            tag: str) -> List[Dict[str, Any]]:
    out = []
    for t in range(n):
        ncol = max(3, int(rng.gauss(cols_avg, 4)))
        nrow = max(5, int(rng.lognormvariate(math.log(rows_avg) - 0.3, 0.8)))
        header = [f"{rng.choice(vocab)} {rng.choice(vocab)} {j}" for j in range(ncol)]
        kinds = [rng.random() < 0.65 for _ in range(ncol)]
        rows = []
        for r in range(nrow):
            rows.append([(round(rng.uniform(1, 9000), 2) if kinds[j] else
                          f"{rng.choice(vocab)}-{r % 97}") for j in range(ncol)])
        out.append({"sheet": f"Sheet{t + 1}", "header": header, "rows": rows, "header_row": 1,
                    "src_rows": list(range(2, nrow + 2)),
                    "src_cols": [chr(65 + j % 26) + (str(j // 26) if j >= 26 else "")
                                 for j in range(ncol)]})
    return out


THIN = [10 ** 6, 10 ** 6]      # (fields, values) kept per record; the real shape sets (30, 3)


def _write_records(store, doc_id: str, source: str, raw: List[Dict[str, Any]],
                   created: List[Dict[str, Any]], rng: random.Random, pool: List[str]) -> None:
    """The `table_records` event of a workbook (what the table mapper writes): one record per row
    with its cells as fields, up to two links to named things (a column of at most 40 distinct
    names, so the spine's table door sees it) and a value per numeric cell."""
    from canongraph.tabular import records as R
    tabs = []
    for t, c in zip(raw, created):
        header = t["header"]
        a = rng.sample(pool, min(40, len(pool)))
        b = rng.sample(pool, min(25, len(pool)))
        recs = []
        for i, row in enumerate(t["rows"]):
            fields = {str(h)[:80]: v for h, v in list(zip(header, row))[:THIN[0]]}
            links = [{"role": "subject", "name": a[i % len(a)], "type": "organization",
                      "column": header[0]},
                     {"role": "owner", "name": b[(i * 7) % len(b)], "type": "person",
                      "column": header[-1]}]
            vals = [{"column": h, "measure": str(h)[:40], "value": float(v), "unit": None}
                    for h, v in zip(header, row) if isinstance(v, (int, float))][:THIN[1]]
            recs.append({"row": i + 1, "src_row": i + 2, "identity": f"{a[i % len(a)]}|{i + 1}",
                         "key": a[i % len(a)], "period": None, "fields": fields, "links": links,
                         "values": vals})
        tabs.append({"sql_name": c["sql_name"], "sheet": t.get("sheet"), "signature": f"s{len(header)}",
                     "records": recs})
    if tabs:
        with store.write_lock():
            R.write_records(store, {"doc_id": doc_id, "source": source, "extractor": "synthetic",
                                    "tables": tabs})


def _stream_records(store, doc_id: str, source: str, raw: List[Dict[str, Any]],
                    created: List[Dict[str, Any]], rng: random.Random, pool: List[str]) -> int:
    """The same `table_records` event as `_write_records`, built as one JSON string a record at a
    time and inserted into the log directly (no decoded copy, no validation): for the workbook
    whose event is over 100 MB, which `write_records` would hold three times over. The final
    projection reads it like any other. Returns its bytes."""
    import hashlib
    tabs = []
    for t, c in zip(raw, created):
        header = t["header"]
        a = rng.sample(pool, min(40, len(pool)))
        b = rng.sample(pool, min(25, len(pool)))
        hk = [str(h)[:80] for h in header]
        recs = []
        for i, row in enumerate(t["rows"]):
            fields = dict(zip(hk, row))
            links = [{"role": "subject", "name": a[i % len(a)], "type": "organization",
                      "column": header[0]},
                     {"role": "owner", "name": b[(i * 7) % len(b)], "type": "person",
                      "column": header[-1]}]
            vals = [{"column": h, "measure": str(h)[:40], "value": float(v), "unit": None}
                    for h, v in zip(header, row) if isinstance(v, (int, float))][:6]
            recs.append(json.dumps({"row": i + 1, "src_row": i + 2,
                                    "identity": f"{a[i % len(a)]}|{i + 1}", "key": a[i % len(a)],
                                    "period": None, "fields": fields, "links": links,
                                    "values": vals}, sort_keys=True))
        tabs.append('{"records": [' + ", ".join(recs) + '], "sheet": ' + json.dumps(t.get("sheet"))
                    + ', "signature": ' + json.dumps(f"s{len(header)}") + ', "sql_name": '
                    + json.dumps(c["sql_name"]) + "}")
        del recs
    payload = ('{"doc_id": ' + json.dumps(doc_id) + ', "extractor": "synthetic", "source": '
               + json.dumps(source) + ', "tables": [' + ", ".join(tabs) + "]}")
    del tabs
    idem = hashlib.sha256(("synthetic-records:" + doc_id).encode()).hexdigest()
    with store.write_lock():
        with store._transaction():
            store._conn.execute(
                "INSERT INTO event_log (kind, entity_type, entity_key, payload, source, confidence,"
                " verified, idem_key) VALUES ('table_records', NULL, NULL, ?, NULL, NULL, 0, ?)",
                (payload, idem))
    n = len(payload)
    del payload
    return n


_MEASURES = ["revenue", "gross margin", "ebitda", "net income", "operating cost", "headcount",
             "capex", "cash", "arr", "churn", "backlog", "orders", "units", "price", "discount"]
_PERIODS = ["FY2021", "FY2022", "FY2023", "FY2024", "Q1 FY24", "Q2 FY24", "Q3 FY24", "Q4 FY24",
            "LTM", "Q1 FY25", "Q2 FY25", "FY2025"]


def _write_observations(S_, rng: random.Random, vocab: List[str], docs: List[Tuple[str, bool]],
                        n_obs: int, log=print) -> int:
    """`n_obs` observation events, the keys and proportions of the real project's (counts and
    bytes only): a long tail over the documents (most a few, some workbooks tens of thousands),
    `part` on 82%, `unit` on 29%, `scale` on 17%. Through `append_events` (validated, hashed)."""
    subjects = [r["entity_id"] for r in S_.query("SELECT entity_id FROM entity LIMIT 20000")] \
        or ["subj-0"]
    w = [rng.lognormvariate(0, 2.0) * (40.0 if wb else 1.0) for _d, wb in docs]
    sw = sum(w)
    nwb = max(1, sum(1 for _d, wb in docs if wb))
    cap = max(50, int(n_obs * 0.06), 2 * n_obs // nwb)    # no document holds more than 6%
    counts = [min(cap, max(1, int(n_obs * x / sw))) for x in w]
    over = n_obs - sum(counts)
    order = [i for i, (_d, wb) in enumerate(docs) if wb] or list(range(len(docs)))
    j = 0
    while over != 0:                       # top up (or trim) round-robin: always terminates
        i = order[j % len(order)]
        j += 1
        if over > 0:
            counts[i] += 1
            over -= 1
        elif counts[i] > 1:
            counts[i] -= 1
            over += 1
        elif j > 50 * len(order) + abs(over) * 2:
            break
    done, batch = 0, []
    for (doc_id, wb), c in zip(docs, counts):
        for k in range(c):
            m = rng.choice(_MEASURES)
            per = rng.choice(_PERIODS)
            cell = f"Sheet{1 + k // 5000}!{chr(65 + k % 26)}{2 + k // 26}"
            quote = f"{m} {per} {round(rng.uniform(1, 9000), 2)} {' '.join(rng.choices(vocab, k=5))}"
            p: Dict[str, Any] = {
                "subject_id": rng.choice(subjects), "measure": m, "measure_label": m.title(),
                "period": per, "basis": rng.choice(("actual", "actual", "actual", "budget", "forecast")),
                "value": round(rng.uniform(1, 90000), 2), "extractor": "table_figures",
                "doc_as_of": f"20{21 + k % 5}-{1 + k % 12:02d}-{1 + k % 28:02d}",
                "source": {"doc_id": doc_id, "cell" if wb else "chunk_id": cell if wb else f"{doc_id}:c{k % 40}",
                           "document_version_id": f"dv-{doc_id}-1", "quote": quote}}
            if rng.random() < 0.82:
                p["part"] = f"Line {k}: {' '.join(rng.choices(vocab, k=5))} {k}"
            if rng.random() < 0.29:
                p["unit"] = rng.choice(("USD", "%", "EUR", "units"))
            if rng.random() < 0.17:
                p["scale"] = rng.choice((1000, 1000000, 100))
            batch.append({"kind": "observation", "payload": p})
            if len(batch) >= 5000:
                S_.append_events(batch, canonicalize=False)
                done += len(batch)
                batch = []
                _trim(S_)
                if (done // 5000) % 20 == 0:
                    log(f"  observations {done}/{n_obs}  {_mb():.0f} MB held", flush=True)
    if batch:
        S_.append_events(batch, canonicalize=False)
        done += len(batch)
    return done


def _write_cards_trust(S_, rng: random.Random, vocab: List[str], doc_ids: List[str],
                       n_cards: int, n_trust: int) -> None:
    import hashlib
    ev = []
    for i in range(n_cards):
        d = doc_ids[i % len(doc_ids)]
        ev.append({"kind": "reading_card", "payload": {
            "doc_id": d, "hash": hashlib.sha256(f"{d}:{i}".encode()).hexdigest()[:16],
            "summary": " ".join(rng.choices(vocab, k=90)),
            "facts": [" ".join(rng.choices(vocab, k=8)) for _ in range(12)]}})
    pids = [r["pid"] for r in S_.query(
        "SELECT json_extract(payload,'$.proposal_id') pid FROM event_log WHERE "
        "kind='proposal_created' LIMIT ?", (max(1, n_trust),)) if r["pid"]]
    for pid in pids[:n_trust]:
        ev.append({"kind": "trust_upgraded", "payload": {"proposal_id": pid, "to": "auto",
                                                          "rule": "second_source"}})
    for i in range(0, len(ev), 1000):
        S_.append_events(ev[i:i + 1000], canonicalize=False)


SYNTH_RUN = "synth-run"


def _graph2_run(S, S_) -> None:
    """cg241: the memory is on Graph 2.0 and one backfill run is on record (what the real project
    has), so `graph2.decisions_at_risk` has work: the run's own events are those tagged with its
    id (the findings below), and it counts the decisions made since."""
    import copy
    import datetime
    from canongraph import graph2 as G2
    from canongraph.tabular import backfill as BF
    first = S_.query("SELECT payload FROM event_log WHERE kind='topology_set' ORDER BY event_id LIMIT 1")
    if not first:
        return
    pl = copy.deepcopy(json.loads(first[0]["payload"]))
    pl["actor"], pl["reason"] = G2.ACTOR, G2.REASON
    pl["at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    S_.append_events([{"kind": "topology_set", "payload": pl}])
    BF.save_state(S, {"done": {}, "runs": [{
        "run_id": SYNTH_RUN, "at": pl["at"], "status": "done", "pid": None,
        "head_before": S_.head_event_id(), "docs": [], "progress": {}, "attempts": {}}]})


def _trim(store) -> None:
    """Let go of what the store caches of the log it decoded (the generator writes, it does not
    read: those caches grow with the project and the generator must stay small)."""
    import gc
    for a in ("_events_memo", "_events_light_memo", "_autonomy_fold", "_autonomy_sources",
              "_families_cache", "_families_doc_memo", "_eei", "_light_shared"):
        if a in store.__dict__:
            store.__dict__[a] = None
    gc.collect()


def _mb() -> float:
    try:
        from canongraph import sysmem
        return sysmem.footprint_mb() or 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def build(out: str, scale: float = 0.02, seed: int = 218, log=print,
          shape: str = "text") -> Dict[str, Any]:
    """Build the project under `out` (CANONGRAPH_HOME), return its counts. `shape` is "text" (the
    cg218 text-heavy project) or "real" (cg241: the real project's shape, see the module doc)."""
    real = shape == "real"
    THIN[0], THIN[1] = (20, 3) if real else (10 ** 6, 10 ** 6)
    _env(out)
    rng = random.Random(seed)
    t0 = time.time()
    from canongraph import profile as P
    from canongraph import server as S
    P.create_profile("synth", topology_src=os.path.join(
        os.path.dirname(os.path.abspath(P.__file__)), "topologies", "universal.yaml"))
    P.set_active_profile("synth")
    S._reset_backend()
    n_docs = max(30, int(SHAPE["documents"] * scale))
    n_ent = max(60, int(SHAPE["entities"] * scale))
    n_men = max(n_ent, int(SHAPE["mentions"] * scale))
    n_tab = max(6, int(SHAPE["tables"] * scale))
    n_fam = max(2, int(SHAPE["families"] * scale))
    n_fdoc = n_fam * 5
    n_calls = max(2, int(SHAPE["calls"] * scale))
    n_wb = max(2, int((REAL["workbooks"] if real else 300) * scale))
    n_plain = n_docs - n_fdoc - n_calls - n_wb
    vocab = _words(rng, 6000)
    names = _names(rng, n_ent)
    total = int((REAL["text_mb"] if real else SHAPE["text_mb"]) * 1_000_000 * scale
                * (0.6 if real else 1.25))                     # the cuts below lose about a fifth
    sizes = _sizes(rng, n_docs, total, lo=1_200 if real else 5_000)
    wbplan = _wb_plan(rng, n_wb, scale) if real else None
    big_n = max(1, int(REAL["records_workbooks"] * scale)) if real else n_wb
    big_bytes = 0
    plan = _entity_plan(rng, n_ent, n_men, n_docs, sizes)

    # documents: [plain ... | workbooks | family versions | calls]
    kinds: List[Tuple[str, Any]] = [("doc", i) for i in range(n_plain)]
    kinds += [("wb", i) for i in range(n_wb)]
    kinds += [("fam", i) for i in range(n_fdoc)]
    kinds += [("call", i) for i in range(n_calls)]
    fam_text: Dict[int, str] = {}
    per_wb = max(1, n_tab // n_wb)
    ent_spans: Dict[str, List[Tuple[int, int, int]]] = {}
    S_ = S._store()
    pj = S._projector()
    if real:
        _graph2_run(S, S_)
    done_chars = 0
    for di, (kind, k) in enumerate(kinds):
        ents_i = plan.get(di, [])
        ent_names = [names[e][1] for e in ents_i]
        size = sizes[di]
        extra: Dict[str, Any] = {}
        tables = None
        if kind == "doc":
            doc_id, source = f"doc-{k:05d}", f"folder{k % 40}/Memo {_cap(vocab, k)} {2018 + k % 8}.docx"
            text, spans = _doc_text(rng, vocab, size, ent_names, f"Memo {doc_id}")
        elif kind == "wb":
            doc_id, source = f"wb-{k:04d}", f"models/Model {_cap(vocab, k + 7)} {2019 + k % 7}.xlsx"
            if real:
                rows_i, tabs_i = wbplan[k]
                tables = _tables_fixed(rng, vocab, tabs_i, rows_i, REAL["columns"])
            else:
                tables = _tables(rng, vocab, per_wb, SHAPE["columns"] / SHAPE["tables"],
                                 SHAPE["rows"] / SHAPE["tables"], doc_id)
            text, spans = _doc_text(rng, vocab, min(size, 60_000), ent_names, f"Workbook {doc_id}")
        elif kind == "fam":
            f, v = divmod(k, 5)
            doc_id, source = f"fam-{f:03d}-v{v + 1}", f"reports/Quarterly Review {_cap(vocab, f)} v{v + 1}.docx"
            if v == 0:
                fam_text[f], _ = _doc_text(rng, vocab, min(size, 400_000), [], f"Review {f}")
            base = fam_text[f]
            tail = f"\n\nRevision {v}: " + " ".join(rng.choices(vocab, k=60)) + ".\n\n"
            text, spans = base + tail, []
            ent_names = []
        else:
            doc_id, source = f"call-{k:04d}", f"calls/Call {_cap(vocab, k + 3)} {k}.vtt"
            text, spans = _doc_text(rng, vocab, min(size, 60_000), ent_names, f"Call {k}")
            extra = {"extraction_meta": {"call": {"v": 1, "title": f"Call {k}", "format": "vtt",
                                                   "turns": 40, "speakers": 2, "participants": [],
                                                   "timed": False}}}
        res = S._ingest_document_impl(doc_id, text, source=source, defer_projection=False,
                                      tables=tables, max_bytes=4_000_000, **extra)
        if tables and (not real or k < big_n):
            made = (res.get("tables") or {}).get("created") or []
            pool = [nm for t, nm in names if t in ("organization", "person")]
            if real and k == 0 and sum(len(t["rows"]) for t in tables) > 2000:
                big_bytes = _stream_records(S_, doc_id, source, tables, made, rng, pool)
            else:
                _write_records(S_, doc_id, source, tables, made, rng, pool)
        tables = None
        ent_spans[doc_id] = [(ents_i[j], a, b) for j, a, b in spans]
        done_chars += len(text)
        if di % 20 == 0:
            _trim(S_)
        if di % 50 == 0:
            log(f"  docs {di + 1}/{n_docs}  {done_chars / 1e6:.0f} MB text  {time.time() - t0:.0f}s"
                f"  {_mb():.0f} MB held", flush=True)

    # findings: per document, its names with their spans (chunk found by offset)
    orig_projector = S.__dict__.get("_projector")
    S._projector = lambda _p=pj: _NoProject(_p)          # no projection per batch
    seen_ent = set()
    for di, (kind, k) in enumerate(kinds):
        doc_id = [f"doc-{k:05d}", f"wb-{k:04d}", None, f"call-{k:04d}"][("doc", "wb", "fam", "call").index(kind)] \
            if kind != "fam" else None
        if doc_id is None or not ent_spans.get(doc_id):
            continue
        ch = S_.query("SELECT chunk_id, char_start, char_end FROM document_chunk WHERE doc_id=? "
                      "ORDER BY chunk_index", (doc_id,))
        starts = [c["char_start"] or 0 for c in ch]
        items = []
        for e, a, b in ent_spans[doc_id]:
            ci = max(0, bisect.bisect_right(starts, a) - 1)
            if not ch:
                continue
            t, nm = names[e]
            props = {"name": nm}
            if t == "person" and e % 3 == 0:
                props["role"] = "Director"
            items.append({"change": {"kind": "entity", "entity_type": t, "entity_key": nm,
                                     "properties": props},
                          "evidence": [{"chunk_id": ch[ci]["chunk_id"], "doc_id": doc_id,
                                        "char_start": a, "char_end": b}],
                          "confidence": 0.99})
            seen_ent.add(e)
        from canongraph.backends.log_base import run_tag
        with run_tag(SYNTH_RUN if real else None):
            for i in range(0, len(items), 200):
                S._propose_batch("document_extraction", items[i:i + 200])
        if di % 100 == 0:
            _trim(S_)
            log(f"  findings at doc {di + 1}/{n_docs}  {time.time() - t0:.0f}s  {_mb():.0f} MB held",
                flush=True)

    # relationships between entities that exist
    persons = [e for e in seen_ent if names[e][0] == "person"]
    orgs = [e for e in seen_ent if names[e][0] == "organization"]
    rels = []
    for _ in range(int(SHAPE["relationships"] * scale)):
        if not persons or not orgs:
            break
        a, b = rng.choice(persons), rng.choice(orgs)
        rels.append({"change": {"kind": "relationship", "rel_key": "works_at",
                                "from_type": "person", "from_key": names[a][1],
                                "to_type": "organization", "to_key": names[b][1],
                                "properties": {}}, "confidence": 0.99})
    for i in range(0, len(rels), 200):
        S._propose_batch("document_extraction", rels[i:i + 200])

    S._projector = lambda _p=pj: _p
    _trim(S_)
    n_obs = 0
    if real:
        dlist = [(r["doc_id"], r["doc_id"].startswith("wb-")) for r in
                 S_.query("SELECT doc_id FROM document ORDER BY doc_id")]
        n_obs = _write_observations(S_, rng, vocab, dlist, int(REAL["observations"] * scale), log)
        _write_cards_trust(S_, rng, vocab, [d for d, _w in dlist], int(REAL["cards"] * scale),
                           int(REAL["trust"] * scale))
        _trim(S_)
        log(f"  observations {n_obs}; materializing them ...  {_mb():.0f} MB held", flush=True)
        with S_.write_lock():            # the real project's figures are rows of the `observation` table
            S_.apply_incremental()
    log(f"  projecting ...  {_mb():.0f} MB held", flush=True)
    with S_.write_lock():
        pj.project()
    counts = {
        "documents": S_.query("SELECT COUNT(*) n FROM document")[0]["n"],
        "text_mb": round(S_.query("SELECT COALESCE(SUM(LENGTH(text)),0) n FROM document")[0]["n"] / 1e6, 1),
        "entities": S_.query("SELECT COUNT(*) n FROM entity")[0]["n"],
        "mentions": S_.query("SELECT COUNT(*) n FROM mention")[0]["n"],
        "relationships": S_.query("SELECT COUNT(*) n FROM relationship")[0]["n"],
        "tables": S_.query("SELECT COUNT(*) n FROM table_catalog")[0]["n"],
        "table_rows": sum(r["row_count"] for r in S_.query("SELECT row_count FROM table_catalog")),
        "table_records": S_.query("SELECT COUNT(*) n FROM table_record")[0]["n"],
        "observations": n_obs,
        "seconds": round(time.time() - t0),
    }
    S._reset_backend()
    if orig_projector is not None:           # a caller (a test) keeps its own server module intact
        S._projector = orig_projector
    return counts


class _NoProject:
    def __init__(self, p):
        self._p = p

    def project(self, *a, **k):
        return None

    def __getattr__(self, n):
        return getattr(self._p, n)


def _cap(vocab: List[str], k: int) -> str:
    return vocab[(k * 37) % len(vocab)].title()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, help="directory (becomes CANONGRAPH_HOME)")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=218)
    ap.add_argument("--shape", choices=("text", "real"), default="text")
    a = ap.parse_args()
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))))
    print(json.dumps(build(a.out, a.scale, a.seed, shape=a.shape), indent=1))


if __name__ == "__main__":
    main()
