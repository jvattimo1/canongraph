"""s6c - the in-transaction families and document-dates computes stop re-reading what has not
changed. Invented data only (Larch, Alder, Sorrel, Birch, Rowan...).

The computes stay exactly where they are (inside the import's write transaction, through
`families.fold.fresh`); the per-document inputs they derive from a document's text are remembered
per document version, so a compute reads the text of the versions it has not seen. Every memoised
answer is checked against the full compute, kept reachable: `families.fold.compute(store,
_uncached=True)` and `docdates.fold._build_uncached(store)`.
"""
import json

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.docdates import fold as DF
from canongraph.docdates import resolve as R
from canongraph.families import fold as FF
from canongraph.observations import store as OBS
from canongraph.topology import load_topology
from canongraph.vault.documents import version_events

# statements the in-transaction compute ran for the second batch of a 6-document project before
# s6c (measured on the unchanged code with the test below); the number may only go down
BEFORE_STATEMENTS_SMALL = 28


# ── helpers ──────────────────────────────────────────────────────────────────────────────────

def _open(tmp_path, name="log.sqlite"):
    t = load_topology("topologies/buyout-pe.yaml")
    log = SqliteLogStore(str(tmp_path / name), resolution=t.resolution_map(),
                         entity_types=[e.key for e in t.entities],
                         relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    return log


@pytest.fixture()
def log(tmp_path):
    lg = _open(tmp_path)
    yield lg
    lg.close()


@pytest.fixture()
def two(tmp_path):
    a, b = _open(tmp_path), _open(tmp_path)
    yield a, b
    a.close()
    b.close()


def _body(i, tag="Larch"):
    """~700 characters of invented prose with names, numbers and a stated date, different per i."""
    return (f"{tag} plan {i}, February 2026\n\n"
            + "".join(f"Sorrel unit {i} paid {i * 7 + j} thousand to Alder Works in week {j}. "
                      f"Rowan Park holds {j + 3} depots under contract {i}-{j}. " for j in range(6)))


def _put(log, docs, versions=True):
    """One import batch: each `name -> text` as a document event (+ its version and chunk events),
    appended and materialised together, as an import does."""
    with log.write_lock():
        evs = []
        for name, text in docs.items():
            evs.append({"kind": "document", "payload": {
                "doc_id": name, "text": text, "source": name, "links": []}})
            if versions:
                ve, _chunks = version_events(name, text, len(log.document_versions(name)) + 1,
                                             source=name)
                evs += ve
        log.append_events(evs)
        log.apply_incremental()


class Reads:
    """What a block reads of document TEXT: statements that return a `text` column, and its bytes."""

    def __init__(self, log):
        self.log, self.n, self.bytes, self.statements, self.by = log, 0, 0, 0, {}

    def __enter__(self):
        real = type(self.log).query

        def counted(sql, params=()):
            rows = real(self.log, sql, params)
            self.statements += 1
            got = [r["text"] for r in rows if isinstance(r.get("text"), str)]
            if got:
                self.n += len(got)
                self.by[sql[:60]] = self.by.get(sql[:60], 0) + len(got)
                self.bytes += sum(len(t.encode("utf-8")) for t in got)
            return rows
        self.log.query = counted
        return self

    def __exit__(self, *a):
        self.log.__dict__.pop("query", None)


def _in_transaction(monkeypatch, log, seen):
    """Run `families.fold.fresh` where the engine runs it: inside the batch's write transaction,
    at `finish_batch`. (With no observation rows the engine does not call it, so this puts the call
    where an import with figures makes it.)"""
    real = OBS.finish_batch
    # `fresh` also rebuilds the autonomy `Sources` (MinHash of every text): a third compute,
    # outside this change (reported, not moved). It is left out so the counts are families + dates.
    from canongraph.autonomy import independence as _ind
    monkeypatch.setattr(_ind, "cached_sources", lambda store: (_ for _ in ()).throw(RuntimeError))

    def finish(conn, store, *a, **k):
        if store is log:
            with Reads(log) as r:
                FF.fresh(log)
            seen.append(r)
        return real(conn, store, *a, **k)
    monkeypatch.setattr(OBS, "finish_batch", finish)


def _same_answers(log):
    """The memoised families and dates equal the full computes, for this store's state now."""
    for attr in ("_families_cache", "_docdates_cache", "_docdates_sig_memo"):
        log.__dict__[attr] = None
    memo = FF.compute(log)
    full = FF.compute(log, _uncached=True)
    assert memo == full
    assert FF.fresh(log) == full
    log.__dict__["_docdates_cache"] = None
    dm, sm = DF._build(log)
    df, sf = DF._build_uncached(log)
    assert json.dumps(dm, sort_keys=True, default=str) == json.dumps(df, sort_keys=True, default=str)
    assert sm == sf
    return full


# ── the gain, counted ────────────────────────────────────────────────────────────────────────

def test_a_later_batch_reads_only_the_new_versions_inside_the_transaction(log, monkeypatch):
    seen = []
    _in_transaction(monkeypatch, log, seen)
    n = 240
    _put(log, {f"doc{i:03d}.md": _body(i) for i in range(n)})
    first = seen[-1]
    assert first.n >= n                       # the first compute has seen nothing: it reads them
    _put(log, {f"doc{n + i:03d}.md": _body(n + i) for i in range(3)})
    second = seen[-1]
    _put(log, {f"doc{n + 3 + i:03d}.md": _body(n + 3 + i) for i in range(3)})
    third = seen[-1]
    one_body = len(_body(0).encode("utf-8"))
    print(f"reads per batch (240 docs): first {first.n} reads / {first.bytes} bytes; "
          f"second {second.n} / {second.bytes}; third {third.n} / {third.bytes}")
    # before s6c: every document's body (and every chunk) again on each batch
    assert second.n <= 3 * 4 and third.n <= 3 * 4, (second.n, third.n, second.by)
    assert second.bytes <= 3 * 4 * one_body * 2, second.bytes
    _same_answers(log)


def test_one_engine_small_project_does_no_more_statements_than_before(log, monkeypatch):
    seen = []
    _in_transaction(monkeypatch, log, seen)
    _put(log, {f"doc{i}.md": _body(i) for i in range(5)})
    _put(log, {"doc5.md": _body(5)})
    print("statements, second batch of a 6-document project:", seen[-1].statements)
    assert seen[-1].statements <= BEFORE_STATEMENTS_SMALL, seen[-1].statements


# ── same answers ─────────────────────────────────────────────────────────────────────────────

def test_same_answers_across_import_second_batch_new_version_delete_redaction_reimport(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2), "birch.md": _body(3)})
    _same_answers(log)
    _put(log, {"rowan.md": _body(4), "sorrel.md": _body(1, "Sorrel")})
    _same_answers(log)
    # a re-import of a changed file: a new version
    _put(log, {"alder.md": _body(2).replace("February 2026", "June 2026") + " Added Hazel annex."})
    _same_answers(log)
    # a delete / redaction, then a re-import of the same name with other text
    with log.write_lock():
        log.redact_document("birch.md")
        log.replay()
    _same_answers(log)
    _put(log, {"birch.md": _body(9, "Elm")})
    _same_answers(log)


def test_a_document_without_version_events_is_exact_too(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)}, versions=False)
    _same_answers(log)
    _put(log, {"alder.md": _body(2) + " More about Hazel Yards."}, versions=False)
    _same_answers(log)


def test_text_changed_by_a_bare_document_event_after_its_version_is_seen(log):
    """The document row follows its latest `document` event, versions or not: a bare event after a
    version event changes the text without a new version."""
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_answers(log)
    _put(log, {"larch.md": _body(1, "Hazel") + " Plus Quince Row."}, versions=False)
    _same_answers(log)


def test_the_log_ahead_of_the_projection_is_never_remembered_under_the_new_identity(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_answers(log)
    with log.write_lock():                       # appended, not yet materialised (the gap)
        log.append_events([{"kind": "document", "payload": {
            "doc_id": "larch.md", "text": _body(1, "Hazel") + " Quince Row.", "source": "larch.md",
            "links": []}}])
    FF.compute(log)                              # a reader in the gap
    DF._build(log)
    with log.write_lock():
        log.apply_incremental()
    _same_answers(log)


def test_a_changed_rules_constant_re_reads_everything(log, monkeypatch):
    seen = []
    _put(log, {f"doc{i}.md": _body(i) for i in range(12)})
    _same_answers(log)
    _in_transaction(monkeypatch, log, seen)
    _put(log, {"doc12.md": _body(12)})
    assert seen[-1].n <= 12                      # warm: only the new one
    monkeypatch.setattr(FF, "MEMO_REV", FF.MEMO_REV + 1)
    _put(log, {"doc13.md": _body(13)})
    assert seen[-1].n >= 14                      # the families memo was keyed on it: all re-read
    _same_answers(log)
    monkeypatch.setattr(R, "RESOLVER", "docdates/test-bump")
    _put(log, {"doc14.md": _body(14)})
    assert seen[-1].n >= 15
    _same_answers(log)


def test_two_engines_importing_alternately(two):
    a, b = two
    _put(a, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_answers(a)
    _put(b, {"rowan.md": _body(3), "alder.md": _body(2) + " Revised by Hazel."})
    _same_answers(b)
    _same_answers(a)                             # A sees B's new version and B's new document
    _put(a, {"sorrel.md": _body(4), "larch.md": _body(1, "Elm")})
    _same_answers(a)
    _same_answers(b)
    with b.write_lock():
        b.redact_document("rowan.md")
        b.replay()
    _same_answers(a)
    _same_answers(b)
    _put(a, {"rowan.md": _body(8, "Quince")})    # same name back, other text, after B's redaction
    _same_answers(b)
    _same_answers(a)


# ── what the memo holds ──────────────────────────────────────────────────────────────────────

def test_redaction_drops_everything_derived_from_the_text(log):
    secret = "Zorblaxington"
    _put(log, {"larch.md": _body(1), "birch.md": _body(3) + f" The {secret} account is 8123456."})
    _same_answers(log)
    fam = log.__dict__["_families_doc_memo"]
    dd = log.__dict__["_docdates_doc_memo"]
    # round 2: the families memo keeps a 16-byte digest of a document's names and numbers, not the
    # words; the dates memo keeps dates with their evidence
    assert not any(secret in repr(v) for v in fam.values())
    with log.write_lock():
        log.redact_document("birch.md")
    assert not any(k[0] == "birch.md" for k in fam)
    assert not any(k[1] == "birch.md" for k in dd)
    assert secret not in repr(fam) and secret not in repr(dd)
    assert "8123456" not in repr(fam)
    log.replay()
    _same_answers(log)
    assert secret not in repr(log.__dict__["_families_doc_memo"])
    assert secret not in repr(log.__dict__["_docdates_doc_memo"])


def test_the_memo_holds_fingerprints_not_text(log):
    n = 60
    docs = {f"doc{i:03d}.md": _body(i) for i in range(n)}
    _put(log, docs)
    _same_answers(log)
    fam = log.__dict__["_families_doc_memo"]
    longest = max(len(w) for v in fam.values() for w in v[2])
    assert longest <= 40                         # sha1 digests, never a passage
    assert all(isinstance(v[3], bytes) and len(v[3]) == 16 for v in fam.values())
    for t in docs.values():
        assert t not in repr(fam)
    import sys
    size = sum(sys.getsizeof(k) + sum(sys.getsizeof(w) for w in v[2]) + sys.getsizeof(v[3])
               for k, v in fam.items())
    print(f"families memo: {size // n} bytes per document of ~700 characters, "
          f"{size // n * 1500 / 1e6:.1f} MB for 1,500 documents")


def test_the_dates_path_selects_columns_not_every_document_row(log):
    _put(log, {f"doc{i}.md": _body(i) for i in range(8)})
    log.__dict__["_docdates_cache"] = None
    log.__dict__["_docdates_sig_memo"] = None
    seen = []
    real = type(log).query

    def spy(sql, params=()):
        seen.append(sql)
        return real(log, sql, params)
    log.query = spy
    try:
        DF._build(log)
    finally:
        log.__dict__.pop("query", None)
    assert not any("SELECT * FROM document" in s for s in seen)
    full = []
    real_cd = type(log).current_documents
    log.current_documents = lambda: full.append(1) or real_cd(log)
    try:
        log.__dict__["_docdates_cache"] = None
        DF._build(log)
    finally:
        log.__dict__.pop("current_documents", None)
    assert not full




# ── round 2: the memo equals the full compute whatever another engine does, at any moment ────────

def _docs_evs(log, docs, versions=True):
    evs = []
    for name, text in docs.items():
        evs.append({"kind": "document", "payload": {
            "doc_id": name, "text": text, "source": name, "links": []}})
        if versions:
            ve, _c = version_events(name, text, len(log.document_versions(name)) + 1, source=name)
            evs += ve
    return evs


def _body_when(i, tag, when):
    return _body(i, tag).replace("February 2026", when) + " Quince Row."


def _inputs_equal(log):
    for attr in ("_families_cache", "_docdates_cache", "_docdates_sig_memo"):
        log.__dict__[attr] = None
    a = {d["doc_id"]: (d["chunks"], d["marks"]) for d in FF.inputs(log)}
    b = {d["doc_id"]: (d["chunks"], d["marks"]) for d in FF.inputs(log, _memo=False)}
    return a == b


def test_a_reader_calling_fresh_in_the_gap_does_not_poison_the_dates(log):
    """`families.fold.fresh` (what the query tool's records path reaches) between a log append and
    its materialisation grants no trust: the new identity is not stored under the old text's value."""
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_answers(log)
    with log.write_lock():
        log.append_events(_docs_evs(log, {"larch.md": _body_when(1, "Hazel", "June 2026")},
                                    versions=False))
    FF.fresh(log)
    with log.write_lock():
        log.apply_incremental()
    _same_answers(log)
    assert DF._build(log)[0]["larch.md"]["label"] == "2026-06"


def test_a_reader_calling_fresh_in_the_gap_does_not_poison_the_family_inputs(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    assert _inputs_equal(log)
    with log.write_lock():
        log.append_events(_docs_evs(log, {"larch.md": _body_when(1, "Hazel", "June 2026")}))
    FF.fresh(log)
    with log.write_lock():
        log.apply_incremental()
    assert _inputs_equal(log)


def test_another_engine_appending_between_the_batch_read_and_its_transaction(two, monkeypatch):
    """`apply_incremental` reads its events before it opens its transaction; engine B appends a new
    version of larch.md in between. A's batch (trusted up to ITS highest applied event) must not
    take B's event ids as the identity of the rows it has not written."""
    a, b = two
    _put(a, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_answers(a)
    real_fin = OBS.finish_batch

    def fin(conn, store, *x, **k):
        if store is a:
            FF.fresh(a)                          # what an import with figures runs at this point
        return real_fin(conn, store, *x, **k)
    monkeypatch.setattr(OBS, "finish_batch", fin)
    real_tx = type(a)._transaction
    fired = []

    def tx(*x, **k):
        if not fired:
            fired.append(1)
            b.append_events(_docs_evs(b, {"larch.md": _body_when(1, "Hazel", "June 2026")}))
        return real_tx(a, *x, **k)
    with a.write_lock():
        a.append_events(_docs_evs(a, {"birch.md": _body(5)}))
        a.__dict__["_transaction"] = tx
        try:
            a.apply_incremental()
        finally:
            a.__dict__.pop("_transaction", None)
    monkeypatch.setattr(OBS, "finish_batch", real_fin)
    with b.write_lock():
        b.apply_incremental()
    assert fired
    _same_answers(a)
    assert _inputs_equal(a)
    assert DF._build(a)[0]["larch.md"]["label"] == "2026-06"


def test_a_writer_bound_trusts_only_the_documents_at_or_below_it(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    with log.write_lock():
        log.append_events(_docs_evs(log, {"larch.md": _body_when(1, "Hazel", "June 2026")}))
    ids, untrusted = DF.text_identities(log)
    assert "alder.md" in ids and "larch.md" not in ids and untrusted == 1   # per document, not all
    top = log.head_event_id()
    with DF.trusted_projection(top, log):
        ids, untrusted = DF.text_identities(log)
    assert "larch.md" in ids and untrusted == 0
    with DF.trusted_projection(top - 100, log):
        assert "larch.md" not in DF.text_identities(log)[0]
    assert not getattr(DF._TRUST, "bounds", None)
    with DF.trusted_projection(top, object()):          # a writer for ANOTHER store vouches for nothing here
        assert "larch.md" not in DF.text_identities(log)[0]


def test_the_identity_read_is_a_covering_index_read(log):
    _put(log, {"larch.md": _body(1)})
    plan = log.query(
        "EXPLAIN QUERY PLAN SELECT kind AS k, json_extract(payload, '$.doc_id') AS d, "
        "event_id AS e FROM event_log WHERE kind IN (?, ?, ?)", DF._IDENT_KINDS)
    assert "COVERING INDEX" in " | ".join(str(dict(r).get("detail")) for r in plan)


def test_the_fallback_reads_each_text_once_and_the_key_and_value_share_it(log, monkeypatch):
    n = 12
    _put(log, {f"d{i:02d}.md": _body(i) for i in range(n)})
    DF._build(log)
    with log.write_lock():                       # the gap: three documents' new texts are in the log only
        log.append_events(_docs_evs(log, {f"d{i:02d}.md": _body_when(i, "Hazel", "June 2026")
                                          for i in range(3)}, versions=False))
    log.__dict__["_docdates_cache"] = None
    log.__dict__["_docdates_sig_memo"] = None
    with Reads(log) as r:
        DF._build(log)
    print(f"fallback dates compute: {r.n} text reads for 3 of {n} documents keyed on a hash, "
          f"{r.statements} statements")
    assert r.n <= 3, r.n                         # round 1: 4 per such document
    # all keyed on hashes (every document): one read each, the same as before s6c (one SELECT *)
    for i in range(n):
        DF.forget_doc(log, f"d{i:02d}.md")
    with log.write_lock():
        log.append_events(_docs_evs(log, {"zz.md": _body(99)}, versions=False))
    log.__dict__["_docdates_cache"] = None
    log.__dict__["_docdates_sig_memo"] = None

    monkeypatch.setattr(DF, "text_identities", lambda store: ({}, n))   # no document trusted
    with Reads(log) as r:
        DF._build(log)
    assert r.n <= n, r.n                        # before s6c: n; round 1: 4n


def test_a_compute_running_when_a_document_is_forgotten_does_not_put_it_back(log, monkeypatch):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    log.__dict__["_docdates_cache"] = None
    log.__dict__["_docdates_sig_memo"] = None
    log.__dict__.pop("_docdates_doc_memo", None)
    real = DF._current
    fired = []

    def current(st, d, start):
        got = real(st, d, start)
        if d["doc_id"] == "larch.md" and not fired:
            fired.append(1)
            DF.forget_doc(log, "larch.md")       # a redaction lands while this compute runs
        return got
    monkeypatch.setattr(DF, "_current", current)
    DF._build(log)
    assert fired
    assert not any(k[1] == "larch.md" for k in log.__dict__["_docdates_doc_memo"])
    assert any(k[1] == "alder.md" for k in log.__dict__["_docdates_doc_memo"])


def test_a_replaced_database_file_or_a_head_going_down_empties_the_memo(log, monkeypatch):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    DF._build(log)
    assert log.__dict__["_docdates_doc_memo"]
    monkeypatch.setattr(DF, "_file_id", lambda store: ("another file",))
    DF.DocMemo(log, "_docdates_doc_memo", DF.memo_consts())
    assert not log.__dict__["_docdates_doc_memo"]
    monkeypatch.undo()
    log.__dict__["_docdates_cache"] = None
    log.__dict__["_docdates_sig_memo"] = None
    DF._build(log)
    assert log.__dict__["_docdates_doc_memo"]
    log.__dict__["_docdates_doc_memo_head"] = 10 ** 9       # the log is shorter than what it was filled at
    DF.DocMemo(log, "_docdates_doc_memo", DF.memo_consts())
    assert not log.__dict__["_docdates_doc_memo"]
