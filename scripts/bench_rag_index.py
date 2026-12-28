"""Decide the embedded vector store, with numbers rather than argument.

Two questions, both gates:

  1. Is adding ONE document to a large corpus O(changed) rather than O(corpus)? This is the
     entire reason to move off Kùzu. Kùzu 0.11.3 has no incremental vector insert — every
     document-touching projection drops and recreates the whole Chunk table — so N sequential
     imports cost O(N^2). Bulk document import is the vault's core workload, so that is
     disqualifying rather than merely slow.

  2. Is brute-force KNN latency acceptable at that corpus size? This is sqlite-vec's honest
     weakness: it has no ANN index, so every query scans. For a LOCAL vault of tens of thousands
     of chunks that should be single-digit milliseconds, but it is a claim, not a fact, until
     measured.

WHAT EACH ARM ACTUALLY MEASURES — they are NOT symmetrical, on purpose:
  - sqlite-vec is seeded to the full CORPUS (50,000 chunks) and both gates are measured there.
    The decision rests entirely on this arm.
  - Kùzu is seeded to a DELIBERATELY SMALLER corpus (KZ_CORPUS, printed with the actual row
    count held) because its per-id merge costs O(table) per call — every upsert reads the whole
    table back, drops it, and rebuilds the vector index — so seeding 50k in batches is
    quadratic and would run for hours. Its numbers are context for the incumbent's shape
    (seed cost and +1-doc cost that GROW with corpus size), not a same-size comparison.
    NOTE: before 2026-08-03 this arm under-measured Kùzu badly — its upsert was replace-all at
    the time, so batched seeding silently retained only the LAST batch and the recorded KNN
    figures were measured against a 20-row table while claiming 5,000. The output now prints
    the row count actually held at each step, from the table itself.

If sqlite-vec fails either gate the answer is LanceDB behind the same seam — not a
workaround — and the RagIndex extraction is what makes that cheap.

Run: .venv/bin/python scripts/bench_rag_index.py   (the Kùzu arm alone takes ~3 minutes)
"""
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from canongraph.rag.sqlite_vec_index import SqliteVecRagIndex  # noqa: E402

DIM = 256                  # model2vec potion-base-8M default
CORPUS = 50_000            # chunks; ~2.5k documents at 20 chunks each
CHUNKS_PER_DOC = 20
QUERIES = 50
SEED_BATCH = 1_000
# Kùzu's smaller corpus (rationale in the module docstring and at the call site).
KZ_CORPUS = 5_000
KZ_BATCH = 1_000

# Gates. The incremental one is the disqualifying question; the latency one is the trade.
INCREMENTAL_TARGET_S = 1.0
KNN_P95_TARGET_MS = 50.0


def _vec(rng):
    return [rng.random() for _ in range(DIM)]


def _chunks(rng, start, n, doc_prefix="d"):
    return [{"chunk_id": f"c{i}", "doc_id": f"{doc_prefix}{i // CHUNKS_PER_DOC}",
             "text": f"chunk {i}", "embedding": _vec(rng)}
            for i in range(start, start + n)]


def measure(name, make_index, corpus, seed_batch):
    """Seed `corpus` chunks in batches (the pinned per-id merge contract accumulates them),
    then measure one-document import and KNN latency. `held` is the row count the index
    actually holds when KNN is measured — read back from the store, not assumed — so the
    reported corpus size cannot silently diverge from the real one again."""
    rng = random.Random(0)
    tmp = tempfile.mkdtemp()
    idx = make_index(tmp)
    try:
        t0 = time.perf_counter()
        for start in range(0, corpus, seed_batch):
            idx.upsert_chunks(_chunks(rng, start, min(seed_batch, corpus - start)))
        seed_s = time.perf_counter() - t0
        seeded = idx.count_chunks()
        assert seeded == corpus, f"{name}: seeded {corpus} chunks but index holds {seeded}"

        # GATE 1 — one more document into the seeded corpus.
        t0 = time.perf_counter()
        idx.upsert_chunks([{"chunk_id": f"new{i}", "doc_id": "new-doc",
                            "text": f"new {i}", "embedding": _vec(rng)}
                           for i in range(CHUNKS_PER_DOC)])
        incremental_s = time.perf_counter() - t0
        held = idx.count_chunks()
        assert held == corpus + CHUNKS_PER_DOC, \
            f"{name}: expected {corpus + CHUNKS_PER_DOC} chunks after +1 doc, index holds {held}"

        # GATE 2 — KNN latency at the held corpus size.
        lat = []
        for _ in range(QUERIES):
            q = _vec(rng)
            t0 = time.perf_counter()
            idx.vector_search(q, top_k=10)
            lat.append((time.perf_counter() - t0) * 1000)
        lat.sort()
        p50, p95 = lat[len(lat) // 2], lat[int(len(lat) * 0.95)]
        return {"name": name, "seed_s": seed_s, "incremental_s": incremental_s,
                "held": held, "p50_ms": p50, "p95_ms": p95}
    finally:
        close = getattr(idx, "close", None)
        if close:
            close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    print(f"corpus={CORPUS} chunks  dim={DIM}  queries={QUERIES}\n")

    sv = measure("sqlite-vec", lambda d: SqliteVecRagIndex(path=f"{d}/vec.sqlite", dim=DIM),
                 CORPUS, SEED_BATCH)
    print(f"sqlite-vec   seed {sv['seed_s']:7.1f}s | +1 doc {sv['incremental_s']:7.3f}s | "
          f"KNN p50 {sv['p50_ms']:6.1f}ms p95 {sv['p95_ms']:6.1f}ms | held {sv['held']:,} rows")

    # The Kùzu incumbent arm is gone with Kùzu itself (Phase 1 removed it from the product); the
    # decision this benchmark gated is recorded in canongraph/rag/sqlite_vec_index.py.

    g1 = sv["incremental_s"] < INCREMENTAL_TARGET_S
    g2 = sv["p95_ms"] < KNN_P95_TARGET_MS
    print(f"GATE 1  one-document import is O(changed): {sv['incremental_s']:.3f}s "
          f"< {INCREMENTAL_TARGET_S}s  -> {'PASS' if g1 else 'FAIL'}")
    print(f"GATE 2  KNN p95 at {CORPUS:,} chunks:       {sv['p95_ms']:.1f}ms "
          f"< {KNN_P95_TARGET_MS}ms -> {'PASS' if g2 else 'FAIL'}")
    ok = g1 and g2
    print("\nRESULT:", "PASS — sqlite-vec is the embedded vector path"
          if ok else "FAIL — fall back to LanceDB behind the same RagIndex seam")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
