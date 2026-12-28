"""cg273 (review of cg272) - old against new on RANDOM adversarial projects: the whole JSON of
`list_imports` and `what_changed` (order included), or the same exception, on every project.

The documents are ingested once (several with two or three versions); each project then gives the
arrivals a random clock (so the imports group differently), and replaces every figure row with a
random set built to hit the corners: slots from tiny pools (ties in every sort key), the same text
for different measures, rows that name no version or a version of no arrival, rows of a document
that never arrived, `superseded_by` chains (inside an import, across imports, to nothing), equal
values in another unit / scale / currency, NULLs in every nullable column (and, on an older table
built without the NOT NULL constraints, in the others), values that are not numbers, random page
sizes / chunk sizes, `limit` 1, and a random conflicts index. Every name and figure invented.

CG273_PROJECTS sets how many projects (default 40; the review ran 400)."""
import json
import os
import random

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401
from tests import cg272_changes_old as OLD
from canongraph import changes as NEW

_WORDS = "amber birch cedar dune ember fjord grove heath iris juniper kestrel lumen".split()
_COLS = ("obs_id", "subject_id", "measure", "period", "basis", "value", "unit", "scale",
         "currency", "doc_id", "document_version_id", "chunk_id", "cell", "char_start",
         "char_end", "quote", "superseded_by", "measure_label", "period_label", "trust", "seq")
_LOOSE_DDL = ("CREATE TABLE observation (obs_id TEXT, subject_id TEXT, measure TEXT, period TEXT,"
              " basis TEXT, value REAL, unit TEXT, scale TEXT, currency TEXT, doc_id TEXT,"
              " document_version_id TEXT, chunk_id TEXT, cell TEXT, char_start INTEGER,"
              " char_end INTEGER, quote TEXT, doc_as_of TEXT, extractor TEXT, trust REAL,"
              " seq INTEGER, superseded_by TEXT, supersedes TEXT, measure_label TEXT,"
              " period_label TEXT, basis_label TEXT, measure_raw TEXT, period_raw TEXT,"
              " period_rel TEXT, part TEXT)")


def _text(tag, n=30):
    return "\n\n".join(f"Part {i} of {tag}. " + " ".join(_WORDS[(i + j) % 12] for j in range(12))
                       for i in range(n // 6))


def _setup(S):
    docs = [f"d{i}.md" for i in range(6)]
    for d in docs:
        S.ingest_document(d, _text(d), source=d)
    S.ingest_document("d0.md", _text("d0 second"), source="d0.md")
    S.ingest_document("d1.md", _text("d1 second"), source="d1.md")
    S.ingest_document("d0.md", _text("d0 third"), source="d0.md")
    S.ingest_document("d6.md", _text("d6"), source="d6.md")
    st = S._store()
    arr = OLD.arrivals(st)
    ver = {}
    for a in arr:
        ver.setdefault(a["doc_id"], []).append(a["version_id"])
    chunks = {}
    for r in st.query("SELECT doc_id, chunk_id, char_start, char_end FROM document_chunk"):
        chunks.setdefault(r["doc_id"], []).append(r)
    return st, arr, ver, chunks


def _clock(st, arr, rng):
    t, out = 1_000_000, []
    for a in arr:
        t += rng.choice([1, 1, 5, 2000, 2000, 7000])
        out.append((f"2026-03-{1 + t // 86400:02d} {t % 86400 // 3600:02d}:"
                    f"{t % 3600 // 60:02d}:{t % 60:02d}", a["event_id"]))
    with st._lock:
        st._conn.executemany("UPDATE event_log SET ts=? WHERE event_id=?", out)
        st._conn.commit()


def _rows(rng, ver, chunks, loose):
    docs = sorted(ver) + ["ghost.md"]                 # a document that never arrived
    n = rng.choice([0, 1, 3, 8, 20, 40, 80, 150, 300])
    subj = [f"ent:S{i}" for i in range(rng.choice([1, 2, 3]))]
    meas = ["revenue", "ebitda", "headcount", "FY25", "rev"][:rng.choice([1, 2, 3, 5])]
    pers = ["FY2023", "FY2024", "2025", ""][:rng.choice([1, 2, 4])]
    bases = ["actual", "budget"][:rng.choice([1, 2])]
    vals = [1.0, 2.0, 2.0, 100.0, 103.0, 1e6, 0.0, -5.0, 1.5e9]
    ids = []
    rows = []
    for _ in range(n):
        oid = "o" + "".join(rng.choice("0123456789abcdef") for _ in range(6))
        if oid in ids:
            continue
        ids.append(oid)
        d = rng.choice(docs)
        vs = ver.get(d, [None])
        v = rng.choice(vs + [vs[-1], vs[-1], None, "v-nowhere"])
        ch = rng.choice((chunks.get(d) or [{}]) + [{}])
        r = {"obs_id": oid, "subject_id": rng.choice(subj), "measure": rng.choice(meas),
             "period": rng.choice(pers), "basis": rng.choice(bases),
             "value": rng.choice(vals), "unit": rng.choice([None, "currency", "percent", "count"]),
             "scale": rng.choice([None, None, "million", "thousand"]),
             "currency": rng.choice([None, "USD", "EUR", ""]), "doc_id": d,
             "document_version_id": v, "chunk_id": ch.get("chunk_id"),
             "cell": rng.choice([None, "B7", "B7", "Sheet1!C4", ""]),
             "char_start": ch.get("char_start"), "char_end": ch.get("char_end"),
             "quote": rng.choice([None, "q", "the figure", "x" * 50]),
             "superseded_by": None,
             "measure_label": rng.choice([None, "Revenue", "Revenue", "Sales"]),
             "period_label": rng.choice([None, "fiscal 2024", ""]),
             "trust": 0.9, "seq": 0}
        if loose and rng.random() < 0.05:
            r[rng.choice(["subject_id", "measure", "period", "basis", "value", "doc_id"])] = None
        rows.append(r)
    # superseded_by: chains, to a later row, an earlier row, to a missing id, to itself
    for i, r in enumerate(rows):
        x = rng.random()
        if x < 0.35 and rows:
            r["superseded_by"] = rng.choice(rows)["obs_id"]
        elif x < 0.40:
            r["superseded_by"] = "o-missing"
        elif x < 0.42:
            r["superseded_by"] = r["obs_id"]
    # restatements in the same slot (the interesting case: a retired baseline row)
    for _ in range(n // 3):
        if len(rows) < 2:
            break
        a, b = rng.sample(rows, 2)
        for k in ("subject_id", "measure", "period", "basis"):
            b[k] = a[k]
        a["superseded_by"] = b["obs_id"]
    # twins: a restatement copied under another measure KEY with the same label, so two changed
    # lines have the same score AND text and differ only in `measure` (their order is the tie)
    if rng.random() < 0.5:
        by = {r["obs_id"]: r for r in rows}
        for a in list(rows):
            b = by.get(a["superseded_by"] or "")
            if b is None or b is a or rng.random() < 0.5 or \
                    (a["obs_id"] + "t") in by or (b["obs_id"] + "t") in by:
                continue
            m2 = "rev" if a["measure"] != "rev" else "revenue"
            a2, b2 = dict(a), dict(b)
            a2["obs_id"], b2["obs_id"] = a["obs_id"] + "t", b["obs_id"] + "t"
            for x in (a, b, a2, b2):
                x["measure_label"] = "Revenue"
            a2["measure"] = b2["measure"] = m2
            a2["superseded_by"] = b2["obs_id"]
            b2["superseded_by"] = None
            rows += [a2, b2]
            by[a2["obs_id"]], by[b2["obs_id"]] = a2, b2
    rng.shuffle(rows)                               # rowid order is not obs_id order
    return rows


def _put(st, rows, loose, drop_cols):
    with st._lock:
        c = st._conn
        c.execute("DROP TABLE IF EXISTS observation")
        if loose:
            c.execute(_LOOSE_DDL)
        else:
            from canongraph.observations import store as OS
            c.execute(OS.DDL)
            for col in OS.EXTRA_COLUMNS:
                try:
                    c.execute(f"ALTER TABLE observation ADD COLUMN {col} TEXT")
                except Exception:  # noqa: BLE001
                    pass
        c.execute("CREATE INDEX IF NOT EXISTS observation_slot ON observation "
                  "(subject_id, measure, period, basis)")
        c.execute("CREATE INDEX IF NOT EXISTS observation_doc ON observation (doc_id)")
        c.executemany(f"INSERT INTO observation ({','.join(_COLS)}) VALUES "
                      f"({','.join('?' * len(_COLS))})", [tuple(r.get(k) for k in _COLS) for r in rows])
        for col in drop_cols:
            c.execute(f"ALTER TABLE observation DROP COLUMN {col}")
        c.commit()


def _index(rng, rows):
    if rng.random() < 0.4 or not rows:
        return None
    out = []
    for i in range(rng.randint(1, 6)):
        a, b = rng.choice(rows), rng.choice(rows)
        out.append({"id": f"f{i}", "verdict": rng.choice(["change_over_time", "conflict",
                                                         "same_value", "different_scope"]),
                    "aspect": a["measure"], "entity_id": a["subject_id"], "entity": "Ent",
                    "current": rng.choice([0, 1, None]), "status": rng.choice(["open", "auto"]),
                    "materiality": 0.3,
                    "sides": [{"doc_id": b["doc_id"], "value": repr(b["value"]), "quote": "q",
                               "source_kind": "record", "claim_id": b["obs_id"]},
                              {"doc_id": a["doc_id"], "value": repr(a["value"]), "quote": "q2"}]})
    return {"conflicts": out}


def _run(fn):
    try:
        return json.dumps(fn(), default=str)
    except Exception as e:  # noqa: BLE001 - both must fail the same way
        if os.environ.get("CG273_TRACE"):
            import traceback
            traceback.print_exc(limit=-3)
        return f"RAISED {type(e).__name__}"


def test_old_and_new_agree_on_random_projects(mem, monkeypatch):
    S = mem
    st, arr, ver, chunks = _setup(S)
    n_proj = int(os.environ.get("CG273_PROJECTS", "40"))
    seed0 = int(os.environ.get("CG273_SEED", "273"))
    bad, raised, rescued, compared, kinds = [], 0, 0, 0, set()
    only = os.environ.get("CG273_ONLY")
    for p in range(n_proj):
        if only and str(p) not in only.split(","):
            continue
        rng = random.Random(seed0 * 100_003 + p)
        _clock(st, arr, rng)
        loose = rng.random() < 0.12
        drop = rng.choice([(), (), (), (), ("measure_label",), ("currency", "period_label"), ("document_version_id",), ("superseded_by",)])
        if rng.random() < 0.08:          # values that are not numbers
            nonnum = True
        else:
            nonnum = False
        rows = _rows(rng, ver, chunks, loose)
        if nonnum and rows:
            for r in rng.sample(rows, max(1, len(rows) // 10)):
                r["value"] = rng.choice(["n/a", "1,000", "12%"])
        _put(st, rows, loose, drop)
        idx = _index(rng, rows)
        monkeypatch.setattr(OLD, "_index", lambda S_, b, idx=idx: idx)
        monkeypatch.setattr(NEW, "_index", lambda S_, b, idx=idx: idx)
        monkeypatch.setattr(NEW, "PAGE_ROWS", rng.choice([1, 2, 3, 5, 7, 16, 2000]))
        monkeypatch.setattr(NEW, "_IN_CHUNK", rng.choice([1, 2, 3, 400]))
        monkeypatch.setattr(NEW, "_WORD_CHUNK", rng.choice([1, 2, 5, 100]))
        lim = rng.choice([1, 2, 3, 10])
        cases = [("list_imports", dict(limit=lim, gap_s=600))]
        imps = OLD.imports(OLD.arrivals(st), 600)
        for imp in imps:
            cases.append(("what_changed", dict(import_id=imp["id"], gap_s=600,
                                               limit=rng.choice([1, 2, 5, 12, 200]),
                                               build_index=False)))
        cases.append(("what_changed", dict(since=arr[rng.randrange(len(arr))]["event_id"],
                                           limit=rng.choice([1, 12, 200]), build_index=False)))
        for fn, kw in cases:
            o = _run(lambda: getattr(OLD, fn)(S, **kw))
            n = _run(lambda: getattr(NEW, fn)(S, **kw))
            if o.startswith("RAISED"):
                # the old way failed (a NULL where the schema says NOT NULL, a value that is not
                # a number): the new may fail elsewhere or answer - neither is a different card
                raised += 1
                rescued += not n.startswith("RAISED")
                continue
            compared += 1
            for c in json.loads(o).get("imports") or [json.loads(o)]:
                kinds |= {l["kind"] for l in c.get("lines") or []}
            if o != n:
                bad.append((p, fn, kw, o[:300], n[:300]))
    print(f"\ncg273 fuzz: {n_proj} projects, {compared} answers compared, {len(bad)} mismatches, "
          f"{raised} old raised ({rescued} of them answered by the new), kinds {sorted(kinds)}")
    for b in bad[:10]:
        print("MISMATCH", b)
    assert not bad, bad[:3]
    assert {"changed", "new_figure", "agree"} <= kinds
