"""s6d - the autonomy `Sources` rebuilt inside the import transaction (`families.fold.fresh` ->
`cached_sources`) stops reading the text of documents whose signature is already known. Invented
data only (Larch, Alder, Sorrel, Birch, Rowan...).

The rebuild stays exactly where it is. A document's text sha (the key of the MinHash memo) is
remembered against the document's text identity (its latest log events, the s6c trust rule), so a
document already seen costs no text read; a text is read for a new version, or for a document with
no trusted identity. Every answer is checked against the full-read build, kept reachable:
`Sources(document_texts(store, lazy=False))`.
"""
import hashlib
import json
import os

import pytest

from canongraph.autonomy import independence as I
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.docdates import fold as DF
from canongraph.families import fold as FF
from canongraph.observations import store as OBS
from canongraph.topology import load_topology
from canongraph.vault.documents import version_events


# ── helpers ──────────────────────────────────────────────────────────────────────────────────

def _open(tmp_path, name="log.sqlite"):
    t = load_topology("topologies/buyout-pe.yaml")
    log = SqliteLogStore(str(tmp_path / name), resolution=t.resolution_map(),
                         entity_types=[e.key for e in t.entities],
                         relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    return log


@pytest.fixture(autouse=True)
def _clean_process_memo():
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()
    yield
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()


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


def _evs(log, docs, versions=True):
    evs = []
    for name, text in docs.items():
        evs.append({"kind": "document", "payload": {
            "doc_id": name, "text": text, "source": name, "links": []}})
        if versions:
            ve, _c = version_events(name, text, len(log.document_versions(name)) + 1, source=name)
            evs += ve
    return evs


def _put(log, docs, versions=True):
    """One import batch, appended and materialised together, as an import does."""
    with log.write_lock():
        log.append_events(_evs(log, docs, versions))
        log.apply_incremental()


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
    """Run `families.fold.fresh` where the engine runs it: inside the batch's write transaction at
    `finish_batch`. It runs the families compute, the document-dates compute AND the `Sources`
    rebuild (`cached_sources`): the three together are what is counted."""
    real = OBS.finish_batch

    def finish(conn, store, *a, **k):
        if store is log:
            with Reads(log) as r:
                FF.fresh(log)
            seen.append(r)
        return real(conn, store, *a, **k)
    monkeypatch.setattr(OBS, "finish_batch", finish)


def _full(log):
    """The full-read build: every text read, every signature computed from it."""
    return I.Sources(I.document_texts(log, lazy=False))


def _cached(log):
    log.__dict__["_autonomy_sources"] = None
    return I.cached_sources(log)


def _spans(ids):
    out = []
    for i, a in enumerate(ids):
        out.append([{"doc_id": a, "char_start": 10, "char_end": 60}])
        for b in ids[i + 1:]:
            out.append([{"doc_id": a, "char_start": 10, "char_end": 60},
                        {"doc_id": b, "char_start": 10, "char_end": 60}])
    out.append([{"doc_id": d, "char_start": 5, "char_end": 90} for d in ids])
    return out


def _same_sources(log):
    """`Sources` built the cheap way equals `Sources` built by reading every text."""
    got, full = _cached(log), _full(log)
    assert got._sig == full._sig
    assert got.pair_jaccard == full.pair_jaccard
    assert got.cluster == full.cluster
    ids = sorted(full.docs)
    assert sorted(got.docs) == ids
    for d in ids:
        assert set(got.docs[d]["shas"]) == set(full.docs[d]["shas"])
        assert got.docs[d].get("source") == full.docs[d].get("source")
        assert got.docs[d]["text"] == full.docs[d]["text"]
        assert got.context(d, 30, 70) == full.context(d, 30, 70)
        assert got.cluster_of(d) == full.cluster_of(d)
    for sp in _spans(ids[:6]):
        assert got.independent_count(sp) == full.independent_count(sp)
    return got


def _sig_file(log):
    path = I._sig_path(log)
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ── the gain, counted ────────────────────────────────────────────────────────────────────────

def test_a_later_batch_reads_only_the_new_versions_inside_the_transaction(log, monkeypatch):
    """families + dates + Sources together, inside the batch transaction."""
    seen = []
    _in_transaction(monkeypatch, log, seen)
    n = 240
    _put(log, {f"doc{i:03d}.md": _body(i) for i in range(n)})
    first = seen[-1]
    assert first.n >= n                       # the first build has seen nothing: it reads them
    _put(log, {f"doc{n + i:03d}.md": _body(n + i) for i in range(3)})
    second = seen[-1]
    _put(log, {f"doc{n + 3 + i:03d}.md": _body(n + 3 + i) for i in range(3)})
    third = seen[-1]
    one_body = len(_body(0).encode("utf-8"))
    print(f"reads per batch (240 docs, families+dates+Sources): first {first.n} reads / "
          f"{first.bytes} bytes; second {second.n} / {second.bytes}; third {third.n} / {third.bytes}")
    # before s6d: families + dates read 3 per new document, Sources read every document again
    # (second batch: 243 + ~9 more); now only the new versions are read
    assert second.n <= 3 * 4 and third.n <= 3 * 4, (second.n, third.n, second.by)
    assert second.bytes <= 3 * 4 * one_body * 2, second.bytes
    _same_sources(log)


def test_the_sources_rebuild_alone_reads_only_the_new_versions(log):
    _put(log, {f"doc{i:02d}.md": _body(i) for i in range(40)})
    _cached(log)
    _put(log, {"doc40.md": _body(40), "doc41.md": _body(41)})
    with Reads(log) as r:
        _cached(log)
    print("Sources rebuild, second batch of a 40-document project:", r.n, "reads", r.bytes, "bytes")
    assert r.n <= 2, r.by
    _same_sources(log)


def test_a_signature_already_known_needs_no_text_for_its_key(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _cached(log)
    with Reads(log) as r:
        got = _cached(log)
        assert r.n == 0, r.by
        # text asked for later is read then, exactly as before
        assert got.docs["larch.md"]["text"] == _body(1)
        assert r.n == 1


def test_one_engine_small_project_does_no_more_statements_than_before(log):
    _put(log, {f"doc{i}.md": _body(i) for i in range(5)})
    _cached(log)
    _put(log, {"doc5.md": _body(5)})
    with Reads(log) as r:
        _cached(log)
    print("statements, Sources rebuild, second batch of a 6-document project:", r.statements)
    assert r.statements <= 8, r.statements        # 8 before s6d


# ── same answers ─────────────────────────────────────────────────────────────────────────────

def test_same_answers_across_import_second_batch_new_version_delete_redaction_reimport(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2), "birch.md": _body(3)})
    _same_sources(log)
    _put(log, {"rowan.md": _body(4), "sorrel.md": _body(1, "Sorrel")})   # near-copy of larch
    _same_sources(log)
    _put(log, {"alder.md": _body(2).replace("February 2026", "June 2027") + " Added Hazel annex."})
    _same_sources(log)
    with log.write_lock():
        log.redact_document("birch.md")
        log.replay()
    _same_sources(log)
    _put(log, {"birch.md": _body(9, "Elm")})
    _same_sources(log)


def test_near_duplicates_cluster_the_same(log):
    base = _body(1)
    _put(log, {"larch.md": base, "larch (final).md": base + " Footer v2.", "alder.md": _body(2),
               "larch copy.md": base})
    got = _same_sources(log)
    assert got.cluster_of("larch (final).md") == got.cluster_of("larch.md")
    assert got.cluster_of("alder.md") != got.cluster_of("larch.md")


def test_a_document_without_version_events_is_exact_too(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)}, versions=False)
    _same_sources(log)
    _put(log, {"alder.md": _body(2) + " More about Hazel Yards."}, versions=False)
    _same_sources(log)


def test_text_changed_by_a_bare_document_event_after_its_version_is_seen(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_sources(log)
    _put(log, {"larch.md": _body(1, "Hazel") + " Plus Quince Row."}, versions=False)
    got = _same_sources(log)
    assert got._sig["larch.md"] == I.minhash(_body(1, "Hazel") + " Plus Quince Row.")


def test_the_log_ahead_of_the_projection_is_never_remembered_under_the_new_identity(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_sources(log)
    new_text = _body(1, "Hazel") + " Quince Row."
    with log.write_lock():                       # appended, not yet materialised (the gap)
        log.append_events(_evs(log, {"larch.md": new_text}, versions=False))
    _cached(log)                                 # a reader in the gap
    with log.write_lock():
        log.apply_incremental()
    got = _same_sources(log)
    assert got._sig["larch.md"] == I.minhash(new_text)


def test_a_writer_bound_trusts_only_what_it_applied(log):
    """Inside a batch the writer's bound vouches for the rows it applied; a reader's compute
    outside it trusts only the projection watermark."""
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_sources(log)
    with log.write_lock():
        log.append_events(_evs(log, {"larch.md": _body(1, "Hazel") + " Quince Row."}))
    top = log.head_event_id()
    with DF.trusted_projection(top - 100, log):      # a bound that does not cover the new events
        _same_sources(log)
    with log.write_lock():
        log.apply_incremental()
    _same_sources(log)


def test_a_fresh_process_with_the_persisted_file(log):
    _put(log, {f"d{i}.md": _body(i) for i in range(8)})
    _same_sources(log)
    assert _sig_file(log) and len(_sig_file(log)["sigs"]) == 8
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()
    log.__dict__.pop("_autonomy_sha_memo", None)
    calls = []
    real = I._minhash
    I._minhash = lambda t: calls.append(1) or real(t)
    try:
        got = _cached(log)
    finally:
        I._minhash = real
    assert not calls                              # every signature came from the file
    assert got._sig == _full(log)._sig


@pytest.mark.parametrize("damage", ["missing", "garbage", "wrong_length", "wrong_type"])
def test_a_damaged_or_missing_persisted_file(log, damage):
    _put(log, {f"d{i}.md": _body(i) for i in range(5)})
    _same_sources(log)
    path = I._sig_path(log)
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()
    log.__dict__.pop("_autonomy_sha_memo", None)
    if damage == "missing":
        os.remove(path)
    elif damage == "garbage":
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
    elif damage == "wrong_length":
        data = _sig_file(log) if os.path.exists(path) else {"sigs": {}}
        data["sigs"] = {k: v[:5] for k, v in data["sigs"].items()}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    else:
        data = _sig_file(log)
        data["sigs"] = {k: ["x"] * 128 for k in data["sigs"]}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    _same_sources(log)


def test_two_engines_importing_alternately(two):
    a, b = two
    _put(a, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_sources(a)
    _put(b, {"rowan.md": _body(3), "alder.md": _body(2) + " Revised by Hazel."})
    _same_sources(b)
    _same_sources(a)                             # A sees B's new version and B's new document
    _put(a, {"sorrel.md": _body(4), "larch.md": _body(1, "Elm")})
    _same_sources(a)
    _same_sources(b)
    with b.write_lock():
        b.redact_document("rowan.md")
        b.replay()
    _same_sources(a)
    _same_sources(b)
    _put(a, {"rowan.md": _body(8, "Quince")})    # same name back, other text, after B's redaction
    _same_sources(b)
    _same_sources(a)


def test_a_head_going_down_empties_the_hash_memo_and_the_texts_are_read_again(log):
    _put(log, {"larch.md": _body(1), "alder.md": _body(2)})
    _same_sources(log)
    assert log.__dict__["_autonomy_sha_memo"]
    with Reads(log) as r:
        _cached(log)
    assert r.n == 0                                       # warm
    log.__dict__["_autonomy_sha_memo_head"] = 10 ** 9      # the head "went down": emptied
    with Reads(log) as r:
        _cached(log)
    assert r.n == 2                                       # the keys are no longer trusted
    _same_sources(log)


# ── redaction and delete ─────────────────────────────────────────────────────────────────────

def test_redaction_leaves_no_signature_in_memory_or_in_the_file(log):
    secret = "Zorblaxington"
    t1 = _body(3) + f" The {secret} account is 8123456."
    t2 = t1 + " Revised wording."
    _put(log, {"larch.md": _body(1), "birch.md": t1})
    _put(log, {"birch.md": t2})                       # a second version: both texts get signed
    _same_sources(log)
    # both versions' signatures were made (the first while it was current)
    I.minhash(t1)
    I.minhash(t2)
    assert _sha(t2) in I._MINHASH_MEMO and _sha(t1) in I._MINHASH_MEMO
    _cached(log)
    f = _sig_file(log)
    assert f and _sha(t2) in f["sigs"]
    with log.write_lock():
        log.redact_document("birch.md")
    for t in (t1, t2):
        assert _sha(t) not in I._MINHASH_MEMO
        assert _sha(t) not in (_sig_file(log) or {"sigs": {}})["sigs"]
    memo = log.__dict__.get("_autonomy_sha_memo") or {}
    assert not any(k[0] == "birch.md" for k in memo)
    assert secret not in repr(memo)
    # the others are untouched in the file
    assert _sha(_body(1)) in _sig_file(log)["sigs"]
    log.replay()
    got = _same_sources(log)
    assert "birch.md" not in got.docs
    assert _sha(t2) not in I._MINHASH_MEMO
    assert _sha(t2) not in _sig_file(log)["sigs"]


def test_a_reimport_after_redaction_computes_afresh(log):
    t = _body(3) + " The Zorblaxington account."
    _put(log, {"larch.md": _body(1), "birch.md": t})
    _same_sources(log)
    with log.write_lock():
        log.redact_document("birch.md")
        log.replay()
    _same_sources(log)
    calls = []
    real = I._minhash
    I._minhash = lambda s: calls.append(1) or real(s)
    try:
        _put(log, {"birch.md": t})
        got = _same_sources(log)
    finally:
        I._minhash = real
    assert calls                                  # the signature was computed again, not kept
    assert got._sig["birch.md"] == I.minhash(t)


def test_a_redaction_in_another_process_is_seen_by_this_one(two):
    a, b = two
    t = _body(3) + " The Zorblaxington account."
    _put(a, {"larch.md": _body(1), "birch.md": t})
    _same_sources(a)
    with b.write_lock():
        b.redact_document("birch.md")
        b.replay()
    got = _same_sources(a)
    assert "birch.md" not in got.docs
    assert _sha(t) not in (_sig_file(a) or {"sigs": {}})["sigs"]


# ── what is held ─────────────────────────────────────────────────────────────────────────────

def test_the_sha_memo_holds_identities_and_hashes_not_text(log):
    import sys
    n = 60
    docs = {f"doc{i:03d}.md": _body(i) for i in range(n)}
    _put(log, docs)
    _same_sources(log)
    memo = log.__dict__["_autonomy_sha_memo"]
    assert len(memo) == n
    for t in docs.values():
        assert t not in repr(memo)
    assert all(isinstance(v, str) and len(v) == 64 for v in memo.values())
    size = sum(sys.getsizeof(k) + sys.getsizeof(k[1]) + sys.getsizeof(v) for k, v in memo.items())
    print(f"sha memo: {size // n} bytes per document, {size // n * 1500 / 1e6:.2f} MB for 1,500 documents")
    assert size // n < 600
