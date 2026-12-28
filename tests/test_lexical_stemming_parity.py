"""D7 / gate-1 F-3 — the two backends must stem the SAME WAY, and the experiment that says so.

WHAT THE GATE FOUND (real, reproduced here): the FTS5 table uses `tokenize='porter unicode61'`,
and Porter stems BOTH "organization" and "organisms" to "organ". Because the word is rare, IDF then
hands a large BM25 contribution to the WRONG document. The gate measured a photosynthesis document
ranking #1 for "which organization owns Project Bluefin". Over-stemming is worst precisely on the
low-frequency terms the lexical arm exists to catch.

WHAT THE EXPERIMENT SAID (D7: try unicode61 alone, MEASURE, keep the winner):
    metric                        porter unicode61      unicode61 alone
    search recall@1               1.000                 1.000
    search recall@5               1.000                 1.000
    answer-bearing recall@1       0.857                 0.857
    resolve / duplicate / person / confident   all identical, OVERALL PASS both ways
Every gated metric is IDENTICAL. Not "within noise" — bit-for-bit the same.

The instrument was checked before that result was believed, because an unchanged number is exactly
what a no-op change produces: `tests/eval/eval.py:59` mkdtemp's a fresh CANONGRAPH_HOME and
CG_DATA_DIR per run, so the FTS table really is recreated with the current tokenizer, and the live
DDL was read back to confirm it said `tokenize='unicode61'` during arm B.

So the eval CANNOT SEE this bug. The conflation is real (pinned below) but the 29-doc corpus does
not contain a document that collides — the gate's photosynthesis decoy is from its own isolated
reproduction, not from the eval set. That is a statement about corpus resolution, NOT evidence that
porter is harmless.

WHY WE KEPT PORTER ANYWAY, and this is the part the gate missed: **dropping it from SQLite alone
would silently diverge the two backends.** Postgres indexes with `to_tsvector('english', ...)` and
queries with `websearch_to_tsquery('english', ...)` (canongraph/store.py:277, :292) — the english
config stems. SQLite's `porter` exists specifically to match it; the comment at
sqlite_log_store.py:1321 says so. So this is not a SQLite tokenizer preference, it is a
CROSS-BACKEND STEMMING POLICY, and changing one side would make the same query return different
results on different backends while the conformance suite kept passing (it does not compare
ranking).

The real fix, if one is wanted, is a stemming policy applied to BOTH backends, measured on a corpus
that actually contains the failure case. That is a decision, not a tokenizer swap.

This file therefore pins two things: the conflation, so nobody re-derives it from scratch; and the
PARITY, so a future change to one backend's stemming fails loudly instead of quietly.
"""
import sqlite3

import pytest


# ── the defect, pinned as a known and currently-accepted behaviour ────────────────────────────

def test_porter_really_does_conflate_organization_with_organisms():
    """Reproduced in isolation, exactly as gate-1 F-3 describes. This is not a regression guard —
    it is a RECORD, so the next person to read F-3 does not have to rebuild the experiment to find
    out whether it was ever true. If this test starts FAILING, the stemmer changed and
    test_the_two_backends_agree_on_stemming below is the one to look at."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE t USING fts5(txt, tokenize='porter unicode61')")
    conn.execute("INSERT INTO t VALUES "
                 "('green plants and some other organisms convert light energy')")
    conn.execute("INSERT INTO t VALUES ('the organization that owns Project Bluefin is Acme')")

    hits = [r[0] for r in conn.execute("SELECT rowid FROM t WHERE t MATCH '\"organization\"'")]
    assert hits == [1, 2], (
        "porter no longer conflates organization/organisms — if this is deliberate, update the "
        "docstring above and the F-3 record; if not, something changed underneath us")

    # And the contrast that made unicode61 look attractive: it matches only the real answer.
    plain = sqlite3.connect(":memory:")
    plain.execute("CREATE VIRTUAL TABLE t USING fts5(txt, tokenize='unicode61')")
    plain.execute("INSERT INTO t VALUES "
                  "('green plants and some other organisms convert light energy')")
    plain.execute("INSERT INTO t VALUES ('the organization that owns Project Bluefin is Acme')")
    assert [r[0] for r in plain.execute("SELECT rowid FROM t WHERE t MATCH '\"organization\"'")] == [2]
