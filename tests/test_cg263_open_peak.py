"""cg263 - the open's memory peak, the "what changed" arrivals read, and the per-caller copy of the
lean log. Every name invented. Results are unchanged: each change is checked against the old way
of getting the same answer."""
import gc
import tracemalloc

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401


def _docs(S, n=12, size=4000):
    words = "amber birch cedar dune ember fjord grove heath iris juniper".split()
    for i in range(n):
        body = " ".join(words[(i + j) % len(words)] + str(j % 97) for j in range(size // 8))
        S.ingest_document(f"d{i}.md", f"Kestrel Growth Partners and Maya Okonkwo (note {i}).\n\n"
                                      f"{body}\n", source=f"d{i}.md")
    return S._store()


# ── what changed: arrivals() does not make SQLite parse the document events ───────────────────

def _old_arrivals(store):
    """changes.arrivals as it was before cg263 (the reference)."""
    from canongraph import changes as C
    rows = store.query("SELECT event_id, ts, kind, payload FROM event_log WHERE "
                       "kind = 'document_version_created' ORDER BY event_id")
    versioned, out, seen_v = set(), [], set()
    for r in rows:
        p = C._payload(r["payload"])
        did, vid = p.get("doc_id"), p.get("document_version_id")
        if not did or (did, vid) in seen_v:
            continue
        seen_v.add((did, vid))
        versioned.add(did)
        out.append({"event_id": r["event_id"], "ts": r["ts"], "doc_id": did, "version_id": vid,
                    "ordinal": p.get("ordinal"), "source": p.get("source") or did})
    heads = store.query("SELECT event_id, json_extract(payload, '$.doc_id') AS did FROM "
                        "event_log WHERE kind = 'document' ORDER BY event_id")
    need = [r["event_id"] for r in heads if r["did"] and r["did"] not in versioned]
    last_text, counts = {}, {}
    for a in out:
        counts[a["doc_id"]] = counts.get(a["doc_id"], 0) + 1
    for i in range(0, len(need), 500):
        part = need[i:i + 500]
        got = store.query("SELECT event_id, ts, payload FROM event_log WHERE event_id IN (%s) "
                          "ORDER BY event_id" % ",".join("?" for _ in part), tuple(part))
        for r in got:
            p = C._payload(r["payload"])
            did = p.get("doc_id")
            if not did or did in versioned:
                continue
            text = p.get("text") or ""
            if last_text.get(did) == text:
                continue
            counts[did] = counts.get(did, 0) + 1
            last_text[did] = text
            out.append({"event_id": r["event_id"], "ts": r["ts"], "doc_id": did,
                        "version_id": None, "ordinal": counts[did], "source": p.get("source") or did})
    out.sort(key=lambda a: a["event_id"])
    live = {r["doc_id"] for r in store.query("SELECT doc_id FROM document")}
    return [a for a in out if a["doc_id"] in live]


class _Spy:
    """A store whose `query` records every statement."""

    def __init__(self, st):
        self._st, self.sql = st, []

    def query(self, sql, params=()):
        self.sql.append(" ".join(sql.split()))
        return self._st.query(sql, params)

    def __getattr__(self, k):
        return getattr(self._st, k)


def test_arrivals_never_parse_a_document_event_when_every_live_document_is_versioned(mem):
    from canongraph import changes as C
    st = _docs(mem)
    spy = _Spy(st)
    got = C.arrivals(spy)
    assert got == _old_arrivals(st) and len(got) == 12
    # the statement that made SQLite parse every document event's payload (its whole text)
    assert not [q for q in spy.sql if "json_extract" in q and "'document'" in q]
    assert not [q for q in spy.sql if "kind = 'document'" in q]


def test_arrivals_still_read_the_document_events_of_a_live_document_with_no_version_rows(mem):
    from canongraph import changes as C
    st = _docs(mem, n=5)
    # an older store: no version rows for d1 and d3 (the events are gone), their text is the arrival
    with st._lock:
        st._conn.execute("DELETE FROM event_log WHERE kind='document_version_created' AND "
                         "json_extract(payload,'$.doc_id') IN ('d1.md','d3.md')")
        st._conn.commit()
    spy = _Spy(st)
    got = C.arrivals(spy)
    assert got == _old_arrivals(st)
    assert {a["doc_id"] for a in got} == {f"d{i}.md" for i in range(5)}
    assert [q for q in spy.sql if "json_extract" in q and "'document'" in q]      # the fallback


def test_arrivals_of_a_document_no_longer_live_are_not_returned(mem):
    from canongraph import changes as C
    st = _docs(mem, n=4)
    with st._lock:
        st._conn.execute("DELETE FROM document WHERE doc_id='d2.md'")
        st._conn.commit()
    got = C.arrivals(st)
    assert got == _old_arrivals(st)
    assert "d2.md" not in {a["doc_id"] for a in got} and len(got) == 3


# ── the lean read: no private copy of every row for a caller that only reads ──────────────────

def _peak(fn):
    gc.collect()
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        keep = fn()                                     # noqa: F841 - held until the peak is read
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_reader_of_the_lean_log_is_handed_the_stores_rows_not_a_copy(mem):
    from canongraph.events_view import lean_events
    st = _docs(mem, n=60, size=400)
    st.read_events(light=True)                          # the memo is warm
    n = len(st.read_events(light=True))
    assert n > 200
    shared = lean_events(st)
    assert shared is st._events_light_memo[2] or all(a is b for a, b in zip(shared, st._events_light_memo[2]))
    # the least of three: the count covers every thread, and another test's background work
    # finishing during one measurement is not this read's allocation
    peak = min(_peak(lambda: lean_events(st)) for _ in range(3))
    assert peak < 20_000, f"a read-only read of {n} lean rows allocated {peak} bytes"
    # the copying read is still available, and its rows are the caller's own
    mine = st.read_events(light=True)
    assert all(a is not b for a, b in zip(mine, st._events_light_memo[2]))
    mine[0]["scribble"] = 1
    assert "scribble" not in st._events_light_memo[2][0]
    assert _peak(lambda: st.read_events(light=True)) > 20 * peak


def test_no_caller_of_the_shared_lean_rows_changes_one(mem, monkeypatch):
    """The rows are made read-only (CG_TEST_FREEZE_LEAN_ROWS): the folds and feeds that read them
    all run, and none sets a key."""
    monkeypatch.setenv("CG_TEST_FREEZE_LEAN_ROWS", "1")
    from canongraph import server as S
    from canongraph.autonomy import activity, logfold
    from canongraph.events_view import FullById, lean_events
    st = _docs(mem, n=8)
    st._events_light_memo = None
    rows = lean_events(st)
    assert rows and all(type(r).__name__ == "_FrozenRow" for r in rows)
    with pytest.raises(TypeError):
        rows[0]["kind"] = "x"
    st._autonomy_fold = None
    f = logfold.cached(st)
    assert f.head == max(r["event_id"] for r in rows)
    FullById(st, lean_events(st)).get(rows[0]["event_id"])
    activity.feed(S)
    activity.groups_cached(st, lean_events(st), f)
    # a full read still hands out rows its caller may change
    full = st.read_events()
    full[0]["scribble"] = 1
    assert "scribble" not in st.read_events()[0]


def test_the_fold_and_the_lean_copy_share_one_decode_of_each_proposal(mem):
    """Why `proposal_created` / `proposal_resolved` / `finding_sighted` stay in the lean copy: the
    fold keeps those payloads (evidence, change) as the very objects the copy holds, so taking the
    events out of the copy would free only their row dicts and make a second decode of the same
    payloads for every other reader (Activity, undo, trust)."""
    from canongraph.autonomy import logfold
    st = _docs(mem, n=6)
    st._events_light_memo = None
    st._autonomy_fold = None
    f = logfold.cached(st)
    memo = {r["event_id"]: r for r in st._events_light_memo[2]}
    shared = 0
    for p in f.proposals.values():
        row = memo.get(p["event_id"])
        if row is None:
            continue
        for k, v in row["payload"].items():
            if isinstance(v, (list, dict)) and p.get(k) is v:
                shared += 1
    if f.proposals:
        assert shared >= len(f.proposals)


# ── the admission evidence reads one document's text at a time ────────────────────────────────

def _put_docs(st, n, size):
    words = [f"w{i}x" for i in range(300)]
    for i in range(n):
        text = (f"North Vessel Reporting Service number {i}. " +
                " ".join(words[(i * 7 + j) % 300] for j in range(size // 5)))
        with st._lock:
            st._conn.execute("INSERT INTO document (doc_id, source, text, links, demoted) "
                             "VALUES (?,?,?,?,0)", (f"big{i:03d}", f"big{i:03d}.txt", text, "[]"))
            st._conn.commit()


def test_iter_document_texts_is_current_documents_one_batch_at_a_time(mem):
    st = _docs(mem, n=10)
    want = [(d["doc_id"], d["text"]) for d in st.current_documents()]
    for batch in (1, 3, 10, 50):
        assert list(st.iter_document_texts(batch)) == want
    assert list(st.iter_document_texts()) == want


def test_the_evidence_is_the_same_and_never_holds_every_text(mem):
    from canongraph import admission as A
    st = _docs(mem, n=2)
    _put_docs(st, 40, 120_000)                         # about 4.8 MB of text
    total = sum(len(d["text"]) for d in st.current_documents())
    assert total > 4_000_000

    def old():                                         # the pre-cg263 loop
        ev = A.MemoryEvidence.__new__(A.MemoryEvidence)
        ev.initialisms, ev.lower = set(), {}
        for d in st.current_documents():
            t = d.get("text") or ""
            ev.initialisms |= A.initialisms(t)
            for w, c in A._lowercase_counts(t).items():
                ev.lower[w] = ev.lower.get(w, 0) + c
        return ev

    ref = old()
    A.MemoryEvidence._CACHE.clear()
    peak = _peak(lambda: A.MemoryEvidence(st))
    A.MemoryEvidence._CACHE.clear()
    got = A.MemoryEvidence(st)
    assert got.initialisms == ref.initialisms and got.lower == ref.lower
    # what the old loop held at once: every body. Now one batch of 20 plus the small per-document
    # parts; a bound that today's whole-list read (>= the text) cannot meet
    assert peak < total * 0.6, f"peak {peak} bytes for {total} bytes of text"
    A.MemoryEvidence._CACHE.clear()


def test_a_forgotten_document_leaves_the_evidence(mem):
    from canongraph import admission as A
    st = _docs(mem, n=3)
    A.MemoryEvidence._CACHE.clear()
    with st._lock:
        st._conn.execute("DELETE FROM document WHERE doc_id='d1.md'")
        st._conn.commit()
    assert [d for d, _t in st.iter_document_texts()] == ["d0.md", "d2.md"]
    A.MemoryEvidence._CACHE.clear()


# ── what changed: only the columns the digest reads are built into row dicts ──────────────────

def test_the_import_digest_is_the_same_with_the_narrow_figure_columns(mem, monkeypatch):
    from canongraph import changes as C
    from canongraph import server as S
    st = _docs(mem, n=3)
    with st._lock:
        for i in range(30):
            st._conn.execute(
                "INSERT INTO observation (obs_id, subject_id, measure, period, basis, value, unit, "
                "currency, doc_id, document_version_id, quote, trust, extractor, part) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"o{i}", f"s{i % 5}", "revenue", f"FY{2020 + i % 3}", "actual", 100.0 + i, "currency",
                 "USD", f"d{i % 3}.md", f"docver:d{i % 3}.md:v1", "revenue was reported", 0.9,
                 "table_figures", "part"))
        st._conn.commit()
    narrow = C.list_imports(S, 10)
    seen = []
    real = st.query

    def spy(sql, params=()):
        if "FROM observation" in sql:
            seen.append(sql)
        return real(sql, params)
    monkeypatch.setattr(st, "query", spy)
    C.list_imports(S, 10)
    assert seen and all("SELECT *" not in q and "trust" not in q for q in seen)
    monkeypatch.setattr(C, "_OBS_COLS", "*")
    assert C.list_imports(S, 10) == narrow
    assert narrow["imports"][0]["counts"]["new_figures"] > 0
