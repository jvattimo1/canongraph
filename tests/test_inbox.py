"""Unit tests for canongraph.inbox — the lock-free capture spool (Fable F1/P1).

Covers the hard constraints from the P1 brief: atomic spool writes (a reader never sees a
partial file), a drained file is removed ONLY on successful ingest, a poison item survives and is
retried (then quarantined after N attempts), a re-spooled doc_id replaces the pending item (no
duplicate), and `pending()` returns oldest-first / handles a missing inbox gracefully. Also covers
the P2 capture ledger (append/read/cap).
"""
import json
import os
import threading
import time

import pytest

from canongraph import inbox


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "profile"
    r.mkdir()
    return str(r)


# ── spool / pending ──────────────────────────────────────────────────────────────────────────

def test_spool_creates_one_json_file_per_doc(root):
    path = inbox.spool_session(root, "doc-1", "hello world", "session:s1", "s1")
    assert os.path.isfile(path)
    assert path.endswith(".json")
    assert os.path.basename(path).startswith("doc-1-")           # readable slug + hash suffix
    assert os.path.dirname(path) == inbox.inbox_dir(root)        # stays inside the inbox dir
    with open(path, encoding="utf-8") as f:
        item = json.load(f)
    assert item["doc_id"] == "doc-1"
    assert item["text"] == "hello world"
    assert item["source"] == "session:s1"
    assert item["session_id"] == "s1"
    assert item["attempts"] == 0


def test_spool_filename_is_path_traversal_proof(root):
    # A crafted session id (doc_id) with path separators must not escape the inbox dir.
    path = inbox.spool_session(root, "session-../../etc/passwd", "x", "session:s1", "s1")
    assert os.path.realpath(os.path.dirname(path)) == os.path.realpath(inbox.inbox_dir(root))
    assert "/" not in os.path.basename(path) and os.sep not in os.path.basename(path)
    with open(path, encoding="utf-8") as f:
        assert json.load(f)["doc_id"] == "session-../../etc/passwd"   # real id preserved in content
    # deterministic: re-spooling the same crafted id replaces, never duplicates
    inbox.spool_session(root, "session-../../etc/passwd", "y", "session:s1", "s1")
    assert len(inbox.pending(root)) == 1


def test_spool_leaves_no_tmp_files_behind(root):
    inbox.spool_session(root, "doc-1", "hello", "session:s1", "s1")
    names = os.listdir(inbox.inbox_dir(root))
    assert len(names) == 1 and names[0].endswith(".json")
    assert not any(".tmp" in n for n in names)


def test_respool_same_doc_id_replaces_not_duplicates(root):
    inbox.spool_session(root, "doc-1", "version one", "session:s1", "s1")
    inbox.spool_session(root, "doc-1", "version two", "session:s1", "s1")
    items = inbox.pending(root)
    assert len(items) == 1
    with open(items[0], encoding="utf-8") as f:
        item = json.load(f)
    assert item["text"] == "version two"


def test_pending_sorted_oldest_first_by_name(root):
    inbox.spool_session(root, "doc-b", "b", "s", "b")
    inbox.spool_session(root, "doc-a", "a", "s", "a")
    inbox.spool_session(root, "doc-c", "c", "s", "c")
    names = [os.path.basename(p) for p in inbox.pending(root)]
    assert names == sorted(names)


def test_pending_empty_when_no_inbox_dir_yet(root):
    assert inbox.pending(root) == []


def test_pending_empty_with_no_profile_root():
    assert inbox.pending("") == []
    assert inbox.pending(None) == []


def test_spool_atomicity_no_partial_reads_under_concurrent_writes(root):
    """A reader (pending() + json.load) must NEVER observe a half-written item file, even while a
    writer is repeatedly re-spooling a large item concurrently — os.replace() semantics."""
    big_text = "x" * 200_000
    errors = []
    stop = threading.Event()

    def writer():
        i = 0
        while not stop.is_set():
            inbox.spool_session(root, "doc-1", big_text + str(i), "s", "s1")
            i += 1

    def reader():
        while not stop.is_set():
            for p in inbox.pending(root):
                try:
                    with open(p, encoding="utf-8") as f:
                        json.load(f)   # must always fully parse -- never a partial file
                except Exception as e:
                    errors.append(e)

    t_w = threading.Thread(target=writer)
    t_r = threading.Thread(target=reader)
    t_w.start(); t_r.start()
    time.sleep(0.5)
    stop.set()
    t_w.join(); t_r.join()
    assert errors == [], f"reader saw {len(errors)} partial/corrupt read(s): {errors[:3]}"


# ── drain ────────────────────────────────────────────────────────────────────────────────────

def test_drain_removes_file_only_on_success(root):
    inbox.spool_session(root, "doc-1", "hi", "s", "s1")
    calls = []

    def ok_ingest(doc_id, text, source=None):
        calls.append(doc_id)

    result = inbox.drain(root, ok_ingest)
    assert result == {"drained": 1, "failed": 0, "remaining": 0}
    assert calls == ["doc-1"]
    assert inbox.pending(root) == []


def test_drain_leaves_failed_item_pending_and_retries_it(root):
    inbox.spool_session(root, "doc-1", "hi", "s", "s1")

    def failing_ingest(doc_id, text, source=None):
        raise RuntimeError("boom")

    result = inbox.drain(root, failing_ingest, max_attempts=5)
    assert result == {"drained": 0, "failed": 1, "remaining": 1}
    remaining = inbox.pending(root)
    assert len(remaining) == 1
    with open(remaining[0], encoding="utf-8") as f:
        item = json.load(f)
    assert item["attempts"] == 1
    assert "boom" in item["last_error"]

    # Retried again -> attempts increments; item still pending (below max_attempts).
    inbox.drain(root, failing_ingest, max_attempts=5)
    with open(remaining[0], encoding="utf-8") as f:
        item = json.load(f)
    assert item["attempts"] == 2


def test_poison_item_quarantined_after_max_attempts(root):
    inbox.spool_session(root, "doc-1", "hi", "s", "s1")

    def failing_ingest(doc_id, text, source=None):
        raise RuntimeError("permanently broken")

    for _ in range(3):
        result = inbox.drain(root, failing_ingest, max_attempts=3)

    # Quarantined on the 3rd failed attempt -- no longer pending, no longer wedging the queue.
    assert inbox.pending(root) == []
    assert result["remaining"] == 0
    failed_dir = os.path.join(inbox.inbox_dir(root), "failed")
    assert os.path.isdir(failed_dir)
    names = os.listdir(failed_dir)
    assert len(names) == 1
    with open(os.path.join(failed_dir, names[0]), encoding="utf-8") as f:
        quarantined = json.load(f)
    assert quarantined["attempts"] == 3
    assert "permanently broken" in quarantined["quarantined_reason"]


def test_one_poison_item_does_not_block_other_items(root):
    inbox.spool_session(root, "doc-bad", "bad", "s", "s1")
    inbox.spool_session(root, "doc-good", "good", "s", "s2")

    def selective_ingest(doc_id, text, source=None):
        if doc_id == "doc-bad":
            raise RuntimeError("nope")

    result = inbox.drain(root, selective_ingest)
    assert result["drained"] == 1
    assert result["failed"] == 1
    remaining = [json.load(open(p, encoding="utf-8")) for p in inbox.pending(root)]
    assert [r["doc_id"] for r in remaining] == ["doc-bad"]


def test_drain_ledgers_success_and_failure(root):
    inbox.spool_session(root, "doc-1", "hi", "s", "s1")
    inbox.spool_session(root, "doc-2", "hi2", "s", "s2")
    ledgered = []

    def ledger_fn(step, **fields):
        ledgered.append((step, fields))

    def ingest(doc_id, text, source=None):
        if doc_id == "doc-2":
            raise RuntimeError("broken")

    inbox.drain(root, ingest, ledger_fn=ledger_fn)
    steps = {(s, f.get("doc_id"), f.get("ok", f.get("error") is None)) for s, f in ledgered}
    assert ("drain", "doc-1", True) in [(s, f.get("doc_id"), f.get("ok")) for s, f in ledgered]
    oks = {f.get("doc_id"): f.get("ok") for s, f in ledgered}
    assert oks["doc-1"] is True
    assert oks["doc-2"] is False


def test_broken_ledger_fn_does_not_break_drain(root):
    """Fail-safe: a raising ledger_fn must never prevent the drain itself from succeeding."""
    inbox.spool_session(root, "doc-1", "hi", "s", "s1")

    def bad_ledger(step, **fields):
        raise RuntimeError("ledger is on fire")

    result = inbox.drain(root, lambda doc_id, text, source=None: None, ledger_fn=bad_ledger)
    assert result == {"drained": 1, "failed": 0, "remaining": 0}


def test_corrupt_inbox_item_quarantined_not_retried_forever(root):
    d = inbox.inbox_dir(root)
    bad_path = os.path.join(d, "doc-corrupt.json")
    with open(bad_path, "w", encoding="utf-8") as f:
        f.write("{not valid json")

    result = inbox.drain(root, lambda doc_id, text, source=None: None)
    assert result["failed"] == 1
    assert inbox.pending(root) == []
    failed_dir = os.path.join(d, "failed")
    assert os.path.isfile(os.path.join(failed_dir, "doc-corrupt.json"))


def test_empty_inbox_drain_is_cheap_noop(root):
    result = inbox.drain(root, lambda **kw: None)
    assert result == {"drained": 0, "failed": 0, "remaining": 0}


# ── ledger (P2) ──────────────────────────────────────────────────────────────────────────────

def test_append_and_read_ledger(root):
    inbox.append_ledger(root, "spool", ok=True, doc_id="doc-1", session="s1")
    inbox.append_ledger(root, "drain", ok=False, error="boom")
    entries = inbox.read_ledger(root, n=20)
    assert len(entries) == 2
    assert entries[0]["step"] == "spool"
    assert entries[0]["ok"] is True
    assert entries[0]["doc_id"] == "doc-1"
    assert entries[1]["step"] == "drain"
    assert entries[1]["ok"] is False
    assert "ts" in entries[0]


def test_read_ledger_missing_file_returns_empty(root):
    assert inbox.read_ledger(root) == []


def test_read_ledger_respects_n(root):
    for i in range(5):
        inbox.append_ledger(root, "spool", ok=True, i=i)
    entries = inbox.read_ledger(root, n=2)
    assert len(entries) == 2
    assert entries[-1]["i"] == 4


def test_append_ledger_never_raises_with_bad_root(tmp_path):
    # A profile_root that doesn't exist and can't be created (parent missing) must not raise.
    bogus = str(tmp_path / "does" / "not" / "exist" / "at" / "all")
    inbox.append_ledger(bogus, "spool", ok=True)   # must not raise
    inbox.append_ledger(None, "spool", ok=True)    # must not raise
    inbox.append_ledger("", "spool", ok=True)      # must not raise


def test_ledger_truncates_when_it_grows_large(root, monkeypatch):
    # Force the cheap size gate to trip immediately so we don't need to write 200KB in the test.
    monkeypatch.setattr(inbox, "_LEDGER_TRUNCATE_CHECK_BYTES", 1)
    monkeypatch.setattr(inbox, "_MAX_LEDGER_LINES", 3)
    for i in range(10):
        inbox.append_ledger(root, "spool", ok=True, i=i)
    inbox._maybe_truncate_ledger(root, max_lines=3)
    entries = inbox.read_ledger(root, n=100)
    assert len(entries) == 3
    assert [e["i"] for e in entries] == [7, 8, 9]
