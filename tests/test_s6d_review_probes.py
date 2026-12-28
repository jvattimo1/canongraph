"""s6d review probes. Invented data only. Run from the worktree:
PYTHONPATH=$PWD ~/context-graph-poc/.venv/bin/python -m pytest -p no:cacheprovider -q <this file>
"""
import hashlib
import json
import os

import pytest

from canongraph.autonomy import independence as I
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.docdates import fold as DF
from canongraph.families import fold as FF
from canongraph.topology import load_topology
from canongraph.vault.documents import version_events


def _open(tmp_path, name="log.sqlite"):
    t = load_topology("topologies/buyout-pe.yaml")
    log = SqliteLogStore(str(tmp_path / name), resolution=t.resolution_map(),
                         entity_types=[e.key for e in t.entities],
                         relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    return log


@pytest.fixture(autouse=True)
def _clean():
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()
    yield
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()


def _body(i, tag="Larch"):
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
    with log.write_lock():
        ids = log.append_events(_evs(log, docs, versions))
        log.apply_incremental()
    return ids


def _sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _full(log):
    return I.Sources(I.document_texts(log, lazy=False))


def _cached(log):
    log.__dict__["_autonomy_sources"] = None
    return I.cached_sources(log)


def _sig_file(log):
    p = I._sig_path(log)
    if not p or not os.path.exists(p):
        return {"sigs": {}}
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


# R1 - asserts the CORRECT behaviour (fails on the branch if the defect is real): a batch whose
# events and Sources compute run inside one transaction that rolls back leaves (doc, ident) -> sha
# in the memo; SQLite AUTOINCREMENT hands the same event ids to the next batch (the sqlite_sequence
# bump rolls back too), so the next, different text of the same document gets the same identity.
def test_r1_rolled_back_batch_identity_reused(tmp_path):
    log = _open(tmp_path)
    try:
        tb = _body(2, "Birch")
        _put(log, {"alder.md": _body(1, "Alder"), "birch.md": tb})
        _cached(log)
        try:
            with log.write_lock(), log.exclusive():
                rolled = log.append_events(_evs(log, {"alder.md": tb}))     # alder := birch's text
                log.apply_incremental()
                with DF.trusted_projection(max(rolled), log):
                    FF.fresh(log)                       # the batch-end compute, as finish_batch runs it
                raise RuntimeError("the batch fails after its compute")
        except RuntimeError:
            pass
        tc = _body(3, "Cedar")
        again = _put(log, {"alder.md": tc})              # a different text, retried
        print("rolled-back ids", rolled, "retry ids", again)
        assert rolled == again, "event ids were not reused (then this probe proves nothing)"
        got, full = _cached(log), _full(log)
        assert got._sig["alder.md"] == full._sig["alder.md"], "stale signature served for alder.md"
        assert got.cluster == full.cluster, (got.cluster, full.cluster)
    finally:
        log.close()


# R2 - asserts the CORRECT behaviour (fails on the branch if the defect is real): a document
# written without version rows (bare `document` event, as a batched ingest or a team-sync import
# writes it), redacted by an engine process that has not built `Sources` since it started (no
# hash memo, no cached Sources, empty process MinHash memo): its signature must leave
# derived/minhash.json.
def test_r2_redaction_in_a_cold_process_of_an_unversioned_document(tmp_path):
    a = _open(tmp_path)
    secret = _body(4, "Birch") + " The Zorblaxington account is 8123456."
    try:
        _put(a, {"larch.md": _body(1), "birch.md": secret}, versions=False)
        _cached(a)
        assert _sha(secret) in _sig_file(a)["sigs"]
    finally:
        a.close()
    I._MINHASH_MEMO.clear()           # another process: its own (empty) memo
    I._SIG_FILE.clear()
    b = _open(tmp_path)
    try:
        with b.write_lock():
            b.redact_document("birch.md")
        assert _sha(secret) not in _sig_file(b)["sigs"], "redacted text's signature still on disk"
    finally:
        b.close()


# R3 - same as R2 for a versioned document whose current text came from a later bare `document`
# event (no version for it): the version shas the redaction reads do not include the current text.
def test_r3_redaction_cold_process_text_replaced_without_version(tmp_path):
    a = _open(tmp_path)
    secret = _body(5, "Birch") + " The Zorblaxington account is 8123456."
    try:
        _put(a, {"larch.md": _body(1), "birch.md": _body(5, "Birch")})
        _put(a, {"birch.md": secret}, versions=False)
        _cached(a)
        assert _sha(secret) in _sig_file(a)["sigs"]
    finally:
        a.close()
    I._MINHASH_MEMO.clear()
    I._SIG_FILE.clear()
    b = _open(tmp_path)
    try:
        with b.write_lock():
            b.redact_document("birch.md")
        assert _sha(secret) not in _sig_file(b)["sigs"], "redacted text's signature still on disk"
    finally:
        b.close()


# R4 - asserts the CORRECT behaviour (expected to PASS): two documents with identical text, one
# deleted by "another engine": the vanished-document drop keeps the shared signature and the
# answers equal the full read.
def test_r4_identical_text_two_ids_one_redacted_elsewhere(tmp_path):
    a, b = _open(tmp_path), _open(tmp_path)
    try:
        t = _body(6, "Rowan")
        _put(a, {"larch.md": _body(1), "rowan.md": t, "rowan-copy.md": t})
        _cached(a)
        with b.write_lock():
            b.redact_document("rowan-copy.md")
            b.replay()
        got, full = _cached(a), _full(a)
        assert got._sig == full._sig and got.cluster == full.cluster
        assert _sha(t) in I._MINHASH_MEMO
    finally:
        a.close()
        b.close()
