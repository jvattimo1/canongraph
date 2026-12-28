"""cg272 - the "what changed since each import" cards read the figures of an import a page at a
time, as short tuples, with ONE baseline query per page (not one per figure slot) and the long
fields (quote, cell, offsets, labels) by id for the lines shown. Results are IDENTICAL to the old
way, which is kept verbatim in `tests/cg272_changes_old.py` (the module as of cg263) and compared
here on invented figures: several imports, a re-imported document (a new version), a corrected
figure, a figure restated twice, two retired rows tied in one slot, a forgotten document, an
import with no figures, and an older table that lacks columns. Every name invented."""
import gc
import json
import random
import tracemalloc

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401
from tests import cg272_changes_old as OLD
from canongraph import changes as NEW

_WORDS = "amber birch cedar dune ember fjord grove heath iris juniper kestrel lumen".split()


def _text(tag, n=60):
    return "\n\n".join(f"Section {i} of {tag}. " + " ".join(_WORDS[(i + j) % 12] for j in range(14))
                       for i in range(n // 6))


def _ts(day, sec):
    return f"2026-03-{day:02d} 10:{sec // 60:02d}:{sec % 60:02d}"


def _put(st, rows):
    cols = ("obs_id", "subject_id", "measure", "period", "basis", "value", "unit", "scale",
            "currency", "doc_id", "document_version_id", "chunk_id", "cell", "char_start",
            "char_end", "quote", "superseded_by", "measure_label", "period_label", "trust")
    with st._lock:
        for r in rows:
            st._conn.execute(
                f"INSERT INTO observation ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                tuple(r.get(c) for c in cols))
        st._conn.commit()


def _versions(st):
    """{doc_id: [version ids in arrival order]} and {doc_id: (chunk_id, start, end)}."""
    out = {}
    for a in OLD.arrivals(st):
        out.setdefault(a["doc_id"], []).append(a["version_id"])
    ch = {}
    for r in st.query("SELECT doc_id, chunk_id, char_start, char_end FROM document_chunk "
                      "ORDER BY doc_id, char_start"):
        ch.setdefault(r["doc_id"], r)
    return out, ch


def scenario(S, slots=40, seed=7):
    """Three imports of invented documents with their figures; returns the store."""
    rng = random.Random(seed)
    for d in ("base1", "base2", "base3"):
        S.ingest_document(f"{d}.md", _text(d), source=f"{d}.md")
    for d in ("new1", "new2", "zero", "forgotten"):
        S.ingest_document(f"{d}.md", _text(d), source=f"{d}.md")
    S.ingest_document("base1.md", _text("base1 revised"), source="base1.md")
    S.ingest_document("new3.md", _text("new3"), source="new3.md")
    S.ingest_document("new1.md", _text("new1 corrected"), source="new1.md")
    st = S._store()
    arr = OLD.arrivals(st)
    assert len(arr) == 10
    # the log's own clock: three imports, 1 s apart inside each, 2000 s between
    plan = [(1, 3), (2, 5), (3, 2)]
    i = 0
    with st._lock:
        for day, n in plan:
            for k in range(n):
                st._conn.execute("UPDATE event_log SET ts=? WHERE event_id=?",
                                 (_ts(day, k), arr[i]["event_id"]))
                i += 1
        st._conn.commit()
    ver, ch = _versions(st)
    assert len(OLD.imports(OLD.arrivals(st))) == 3
    seq = [0]

    def row(doc, ver_id, slot, value, **kw):
        seq[0] += 1
        c = ch.get(doc)
        r = {"obs_id": f"o{seq[0]:06d}", "subject_id": f"ent:Subject{slot % 9}",
             "measure": f"measure_{slot % 7}", "period": f"FY{2020 + slot % 5}",
             "basis": "actual" if slot % 4 else "budget", "value": float(value), "unit": "currency",
             "scale": "million" if slot % 3 else None,
             "currency": "USD" if slot % 5 else None, "doc_id": doc,
             "document_version_id": ver_id,
             "chunk_id": c["chunk_id"] if c else None,
             "cell": rng.choice([None, "B7", "12", "Sheet1!C4"]),
             "char_start": (c["char_start"] + 5) if c else None,
             "char_end": (c["char_start"] + 25) if c else None,
             "quote": ("  the figure   was stated\nas " + "word " * rng.randint(2, 80)),
             "measure_label": rng.choice([None, f"Measure {slot % 7}"]),
             "period_label": rng.choice([None, f"fiscal {2020 + slot % 5}"]), "trust": 0.9}
        r.update(kw)
        return r

    # distinct slots: (subject, measure, period, basis) from slot number (collisions are intended)
    base, b2, b3 = [], [], []
    for s_ in range(slots):
        base.append(row("base1.md", ver["base1.md"][0], s_, 100 + s_))
        b2.append(row("base2.md", ver["base2.md"][0], s_, 100 + s_ if s_ % 3 else 90 + s_))
        if s_ % 2:
            b3.append(row("base3.md", ver["base3.md"][0], s_ + 100, 50 + s_))
    # two rows of ONE document in ONE slot, both retired by the same later row (a tie)
    tie_a = row("base2.md", ver["base2.md"][0], 3, 11)
    tie_b = row("base2.md", ver["base2.md"][0], 3, 12)
    # import 2: restatements (some retire the baseline, some do not), agreements, new slots
    n1, n2, rv = [], [], []
    restated = {}
    for s_ in range(slots):
        k = s_ % 6
        if k == 0:                                 # restated: retires base1 and base2 rows
            r = row("new1.md", ver["new1.md"][0], s_, (100 + s_) * rng.choice([1.02, 1.3, 2, 0.4]))
            base[s_]["superseded_by"] = r["obs_id"]
            b2[s_]["superseded_by"] = r["obs_id"]
            restated[s_] = r
            n1.append(r)
        elif k == 1:                               # agrees with the baseline
            n1.append(row("new1.md", ver["new1.md"][0], s_, 100 + s_))
        elif k == 2:                               # differs, retires nothing (a conflict)
            n1.append(row("new2.md", ver["new2.md"][0], s_, 777 + s_))
        elif k == 3:                               # a new slot
            n2.append(row("new2.md", ver["new2.md"][0], s_ + 300, 5 + s_))
        elif k == 4:                               # base1 restated by its own new version
            r = row("base1.md", ver["base1.md"][1], s_, (100 + s_) * 1.5)
            base[s_]["superseded_by"] = r["obs_id"]
            rv.append(r)
        else:                                      # a version row that names no version
            rv.append(row("base1.md", None, s_ + 40, 9 + s_))
    # the tie: one new row retires both
    tr = row("new1.md", ver["new1.md"][0], 3, 20)
    tie_a["superseded_by"] = tr["obs_id"]
    tie_b["superseded_by"] = tr["obs_id"]
    n1.append(tr)
    # new figures of one subject and measure over several periods, a period-looking measure, rows
    # with no currency and rows whose first is currency-less
    for p_ in range(4):
        n2.append(row("new2.md", ver["new2.md"][0], 500, 1 + p_, period=f"FY{2030 + p_}",
                      subject_id="ent:Fresh", measure="fresh_measure", currency=None))
    n2.append(row("new2.md", ver["new2.md"][0], 501, 8, subject_id="ent:Fresh2",
                  measure="Dec23", currency="USD"))
    n2.append(row("new2.md", ver["new2.md"][0], 502, 9, subject_id="ent:Fresh3",
                  measure="fresh_three", currency="USD"))
    for j in range(8):
        n2.append(row("new2.md", ver["new2.md"][0], 600 + j, 3 + j, subject_id=f"ent:Fresh{j + 4}",
                      measure=f"fresh_{j}", currency="USD" if j % 2 else None))
    n2.append(row("forgotten.md", ver["forgotten.md"][0], 1, 424242, subject_id="ent:Forgotten",
                  measure="secret_measure", quote="the forgotten secret quote"))
    # import 3: a corrected figure (new1 v2 retires new1 v1), a figure restated twice, new3 vs base
    c1, c3 = [], []
    for s_ in range(0, slots, 6):
        old = restated[s_]
        r1 = row("new1.md", ver["new1.md"][1], s_, old["value"] * 1.2)
        r2 = row("new1.md", ver["new1.md"][1], s_, old["value"] * 1.9)
        r1["superseded_by"] = r2["obs_id"]         # a re-reading of this import replaced it
        old["superseded_by"] = r2["obs_id"]
        c1 += [r1, r2]
    for s_ in range(0, slots, 4):
        c3.append(row("new3.md", ver["new3.md"][0], s_, (100 + s_) * 1.01))
    _put(st, base + b2 + b3 + [tie_a, tie_b] + n1 + n2 + rv + c1 + c3)
    return st


@pytest.fixture()
def room(mem):
    return mem, scenario(mem)


def _both(S, **kw):
    return OLD.list_imports(S, **kw), NEW.list_imports(S, **kw)


def _same(a, b):
    assert json.dumps(a, sort_keys=False, default=str) == json.dumps(b, sort_keys=False,
                                                                     default=str)


def test_every_card_is_identical_to_the_old_way(room, monkeypatch):
    S, st = room
    monkeypatch.setattr(NEW, "PAGE_ROWS", 7)       # many pages, one slot split across pages
    old, new = _both(S, limit=10, gap_s=600)
    assert len(old["imports"]) == 3
    _same(old, new)
    # list_imports words 12 lines a card; the kinds below need them all: what_changed, limit 200
    old, new = ({"imports": [f(S, import_id=i["id"], limit=200, build_index=False)
                             for i in OLD.imports(OLD.arrivals(st))]} for f in (OLD.what_changed,
                                                                                 NEW.what_changed))
    _same(old, new)
    counts = [c["counts"] for c in new["imports"]]
    # the cases are really there: changes, agreements, new figures, documents
    assert any(c["changed"] for c in counts) and any(c["agree"] for c in counts)
    assert any(c["new_figures"] for c in counts)
    kinds = {l["kind"] for c in new["imports"] for l in c["lines"]}
    assert {"changed", "new_figure", "agree", "updated_document", "new_document"} <= kinds


@pytest.mark.parametrize("page", [1, 2, 7, 50, 5000])
def test_the_page_size_changes_nothing(room, monkeypatch, page):
    S, st = room
    ref = OLD.list_imports(S)
    monkeypatch.setattr(NEW, "PAGE_ROWS", page)
    _same(ref, NEW.list_imports(S))


@pytest.mark.parametrize("limit", [1, 3, 12, 25, 200])
def test_what_changed_is_identical_for_every_import_and_limit(room, monkeypatch, limit):
    S, st = room
    monkeypatch.setattr(NEW, "PAGE_ROWS", 11)
    for imp in OLD.imports(OLD.arrivals(st)):
        o = OLD.what_changed(S, import_id=imp["id"], limit=limit, build_index=False)
        n = NEW.what_changed(S, import_id=imp["id"], limit=limit, build_index=False)
        _same(o, n)
    first = OLD.imports(OLD.arrivals(st))[0]["last_event_id"]
    _same(OLD.what_changed(S, since=first, limit=limit, build_index=False),
          NEW.what_changed(S, since=first, limit=limit, build_index=False))
    _same(OLD.what_changed(S, limit=limit, build_index=False),
          NEW.what_changed(S, limit=limit, build_index=False))


def test_the_changed_lines_beyond_the_limit_are_counted_not_lost(room, monkeypatch):
    S, st = room
    monkeypatch.setattr(NEW, "PAGE_ROWS", 5)
    o = OLD.what_changed(S, limit=2, build_index=False)
    n = NEW.what_changed(S, limit=2, build_index=False)
    _same(o, n)
    assert n["more"] > 0 and len(n["lines"]) == 2


def _index(S):
    """A conflicts index (built by hand): a change over time that repeats a changed figure of the
    import, a conflict and an explained disagreement."""
    st = S._store()
    ch = {r["doc_id"]: r["chunk_id"] for r in st.query(
        "SELECT doc_id, MIN(chunk_id) AS chunk_id FROM document_chunk GROUP BY doc_id")}

    def side(doc, value, **kw):
        return {"doc_id": doc, "value": value, "display": value, "quote": f"quote {value}",
                "chunk_id": ch.get(doc), "char_start": 4, "char_end": 20, **kw}
    # the same change over time as a figure the import already restates (counted once), one that
    # is not a figure's change, a conflict and an explained disagreement
    got = OLD.what_changed(S, limit=200, build_index=False)
    ch_lines = [l for l in got["lines"] if l["kind"] == "changed"]
    same = [{"id": f"dup{i}", "verdict": "change_over_time", "aspect": l["measure"],
             "entity_id": l["entity_id"], "entity": "X", "current": 1, "status": "open",
             "sides": [side("base1.md", repr(l["old"])), side("new1.md", repr(l["new"]))]}
            for i, l in enumerate(ch_lines[:5])]
    return {"conflicts": same + [
        {"id": "f1", "verdict": "change_over_time", "aspect": "measure_0", "entity_id": "ent:Subject0",
         "entity": "Subject0", "current": 1, "status": "open",
         "sides": [side("base1.md", "123456"), side("new1.md", "654321")]},
        {"id": "f2", "verdict": "conflict", "aspect": "measure_1", "entity_id": "ent:Subject1",
         "entity": "Subject1", "status": "open", "materiality": 0.5,
         "sides": [side("new2.md", "$7M"), side("base2.md", "$9M")]},
        {"id": "f3", "verdict": "conflict", "aspect": "measure_2", "entity_id": "ent:Subject2",
         "entity": "Subject2", "status": "auto", "klass": "different_view",
         "sides": [side("new2.md", "$3M"), side("base3.md", "$4M")]}]}


def test_the_findings_and_the_figures_dedupe_the_same_way(room, monkeypatch):
    S, st = room
    idx = _index(S)
    monkeypatch.setattr(OLD, "_index", lambda S_, build: idx)
    monkeypatch.setattr(NEW, "_index", lambda S_, build: idx)
    monkeypatch.setattr(NEW, "PAGE_ROWS", 9)
    old, new = _both(S, gap_s=600)
    _same(old, new)
    kinds = {l["kind"] for c in new["imports"] for l in c["lines"]}
    assert "conflict" in kinds or "explained" in kinds
    # the duplicates were dropped (each change counted once), the odd one out was kept
    with monkeypatch.context() as m:
        m.setattr(OLD, "_index", lambda S_, build: None)
        plain = OLD.what_changed(S, limit=200, build_index=False)["counts"]["changed"]
    withidx = NEW.what_changed(S, limit=200, build_index=True)["counts"]["changed"]
    assert withidx == plain + 1
    for lim in (3, 25):
        _same(OLD.what_changed(S, limit=lim, build_index=True),
              NEW.what_changed(S, limit=lim, build_index=True))


def test_an_import_with_no_figures_and_a_store_with_none(mem):
    for d in ("a", "b"):
        mem.ingest_document(f"{d}.md", _text(d), source=f"{d}.md")
    _same(*_both(mem))
    st = mem._store()
    with st._lock:
        st._conn.execute("DROP TABLE observation")
        st._conn.commit()
    old, new = _both(mem)
    _same(old, new)
    assert new["imports"][0]["counts"]["new_figures"] == 0


def test_an_older_table_that_lacks_columns_answers_the_same(room, monkeypatch):
    S, st = room
    ref = OLD.list_imports(S)
    with st._lock:
        for c in ("measure_label", "period_label"):
            st._conn.execute(f"ALTER TABLE observation DROP COLUMN {c}")
        st._conn.commit()
    monkeypatch.setattr(NEW, "PAGE_ROWS", 13)
    old, new = _both(S)
    _same(old, new)
    # a column the short read needs, gone too: the `SELECT *` answer, as before
    with st._lock:
        st._conn.execute("DROP INDEX IF EXISTS observation_slot")
        st._conn.execute("ALTER TABLE observation DROP COLUMN currency")
        st._conn.commit()
    _same(*_both(S))
    assert ref["imports"][0]["counts"] == new["imports"][0]["counts"]


# ── the statement count: not one query per slot ────────────────────────────────────────────────

class _Count:
    def __init__(self, st):
        self.st, self.sql, self.real = st, [], st.query

    def __enter__(self):
        def spy(sql, params=()):
            self.sql.append(sql)
            return self.real(sql, params)
        self.st.query = spy
        return self

    def __exit__(self, *a):
        self.st.__dict__.pop("query", None)


def _obs_statements(sql):
    """The statements that read figures for the cards (not a finding's own cited figure, which is
    read by id, once, when a finding names one)."""
    return [q for q in sql if "observation" in q and "WHERE obs_id=?" not in q]


def test_the_figure_reads_are_not_one_query_per_slot(mem):
    st = scenario(mem, slots=120)
    slots = st.query("SELECT COUNT(*) AS n FROM (SELECT DISTINCT subject_id, measure, period, basis "
                     "FROM observation)")[0]["n"]
    assert slots > 100
    with _Count(st) as c_old:
        OLD.list_imports(mem)
    with _Count(st) as c_new:
        NEW.list_imports(mem)
    old_n, new_n = len(_obs_statements(c_old.sql)), len(_obs_statements(c_new.sql))
    assert old_n > slots                          # the old way: a statement per slot
    # one page of the import, one baseline, a couple of by-id reads: a handful per import,
    # and the count does not grow with the slots
    assert new_n <= 12 * 3, (new_n, old_n)
    st2 = scenario_more(mem)                      # more slots: the count of statements holds
    with _Count(st2) as c_more:
        NEW.list_imports(mem)
    assert len(_obs_statements(c_more.sql)) <= new_n + 6


def scenario_more(S):
    """Many more figures in the newest import (the same documents): rows only."""
    st = S._store()
    ver, ch = _versions(st)
    rows = [{"obs_id": f"z{i:06d}", "subject_id": f"ent:Z{i}", "measure": "m", "period": "FY2026",
             "basis": "actual", "value": float(i), "unit": "count", "doc_id": "new3.md",
             "document_version_id": ver["new3.md"][0], "quote": "q"} for i in range(900)]
    _put(st, rows)
    return st


def test_the_old_per_slot_loop_is_what_the_statement_pin_catches(mem, monkeypatch):
    """The pin is not vacuous: the old module's reads, run as `change_set` now, break it."""
    st = scenario(mem, slots=60)
    with _Count(st) as c:
        OLD.list_imports(mem)
    per_slot = [q for q in c.sql if "subject_id=? AND measure=?" in q]
    assert len(per_slot) > 60


# ── memory: the pass holds a page, not the import ────────────────────────────────────────────

def _peak(fn):
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_the_peak_memory_is_a_fraction_of_the_old_way(mem, monkeypatch):
    st = scenario(mem, slots=10)
    ver, ch = _versions(st)
    # a large import: 12,000 rows with a long quote each, in new documents' slots of the baseline
    big = "a long quotation about the figure, " * 12
    rows = []
    for i in range(12000):
        rows.append({"obs_id": f"m{i:06d}", "subject_id": f"ent:M{i}", "measure": "rev",
                     "period": "FY2026", "basis": "actual", "value": float(i), "unit": "currency",
                     "currency": "USD", "doc_id": "new3.md",
                     "document_version_id": ver["new3.md"][0], "quote": big + str(i),
                     "cell": "B2", "measure_label": "Revenue", "period_label": "FY2026"})
        if i % 2 == 0:
            rows.append({"obs_id": f"b{i:06d}", "subject_id": f"ent:M{i}", "measure": "rev",
                         "period": "FY2026", "basis": "actual", "value": float(i) + 1,
                         "unit": "currency", "currency": "USD", "doc_id": "base3.md",
                         "document_version_id": ver["base3.md"][0], "quote": big,
                         "cell": "B2", "superseded_by": f"m{i:06d}"})
    _put(st, rows)
    ref = OLD.what_changed(mem, limit=12, build_index=False)
    old = _peak(lambda: OLD.what_changed(mem, limit=12, build_index=False))
    new = _peak(lambda: NEW.what_changed(mem, limit=12, build_index=False))
    _same(ref, NEW.what_changed(mem, limit=12, build_index=False))
    assert ref["counts"]["changed"] >= 6000
    assert new < old * 0.25, (new, old)
    assert new < 10_000_000, new


# ── redaction ───────────────────────────────────────────────────────────────────────────────

def test_nothing_of_a_forgotten_document_comes_back(room):
    S, st = room
    before = json.dumps(NEW.list_imports(S), default=str)
    assert "Forgotten" in before or "forgotten" in before     # present while it is held
    with st._lock:
        for t in ("document", "document_chunk", "observation"):
            st._conn.execute(f"DELETE FROM {t} WHERE doc_id='forgotten.md'")
        st._conn.execute("DELETE FROM event_log WHERE json_extract(payload,'$.doc_id')='forgotten.md'")
        st._conn.commit()
    # a figure of the forgotten document that a purge missed (a row left behind) is not read either
    _put(st, [{"obs_id": "left1", "subject_id": "ent:Forgotten", "measure": "secret_measure",
               "period": "FY2026", "basis": "actual", "value": 1.0, "doc_id": "forgotten.md",
               "quote": "the forgotten secret quote"}])
    old, new = _both(S)
    _same(old, new)
    blob = json.dumps(new, default=str).lower()
    assert "forgotten" not in blob and "secret" not in blob and "424242" not in blob
    one = json.dumps(NEW.what_changed(S, limit=200, build_index=False), default=str).lower()
    assert "forgotten" not in one and "secret" not in one


# ── item 2: a figure that several findings cite is read once ─────────────────────────────────

def test_a_figure_two_findings_cite_is_read_once(room, monkeypatch):
    S, st = room
    ch = {r["doc_id"]: r["chunk_id"] for r in st.query(
        "SELECT doc_id, MIN(chunk_id) AS chunk_id FROM document_chunk GROUP BY doc_id")}
    oid = st.query("SELECT obs_id FROM observation WHERE doc_id='new3.md' LIMIT 1")[0]["obs_id"]

    def side(doc, **kw):
        return {"doc_id": doc, "value": "5", "display": "5", "quote": "q", "chunk_id": ch.get(doc),
                "char_start": 4, "char_end": 20, **kw}
    idx = {"conflicts": [
        {"id": f"c{i}", "verdict": "conflict", "aspect": "measure_1", "entity_id": "ent:Subject1",
         "entity": "Subject1", "status": "open", "materiality": 0.1 * i,
         "sides": [side("new3.md", source_kind="record", claim_id=oid), side("base1.md")]}
        for i in range(5)]}
    monkeypatch.setattr(OLD, "_index", lambda S_, build: idx)
    monkeypatch.setattr(NEW, "_index", lambda S_, build: idx)

    def reads(mod):
        with _Count(st) as c:
            out = mod.what_changed(S, limit=200, build_index=True)
        return out, sum(1 for q in c.sql if "WHERE obs_id=?" in q)
    o, n_old = reads(OLD)
    n, n_new = reads(NEW)
    _same(o, n)
    assert n_old >= 5 and n_new == 1, (n_old, n_new)
