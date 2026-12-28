"""cg29 — the per-document extraction cost was O(memory) in several pure helpers. Each speedup
below must return EXACTLY what the code it replaced returned; these tests pin that against the
original (reference) implementations, on randomized inputs.

Deliberate breaks (applied, seen to fail, reverted):
  * linker.Dictionary.add recording length 1 in `first` -> test_linker_scan_matches_reference fails;
  * measures.aspects_in prefilter `surf in text` instead of `surf in low` -> the mixed-case
    reference test fails;
  * SqliteLogStore.log_signature keyed on total_changes alone (no data_version) ->
    test_log_signature_sees_another_connection fails.
"""
import random
import re
import sqlite3

import pytest

from canongraph import linker
from canongraph.conflicts import measures as M
from canongraph.conflicts import normalize as N


# ── linker.scan ────────────────────────────────────────────────────────────────────────────

def _reference_scan(text, d):
    if not d.forms or not text:
        return []
    toks = linker.tokenize(text)
    out = []
    i, n = 0, len(toks)
    while i < n:
        hit = None
        for L in range(min(d.max_len, n - i), 0, -1):
            key = tuple(t for t, _s, _e in toks[i:i + L])
            ids = d.forms.get(key)
            if ids:
                hit = (L, ids)
                break
        if hit is None:
            i += 1
            continue
        L, ids = hit
        start, end = toks[i][1], toks[i + L - 1][2]
        out.append(linker.Match(start, end, tuple(sorted(ids)), text[start:end]))
        i += L
    return out


WORDS = ["acme", "harbor", "route", "labs", "bank", "of", "america", "the", "aspen", "north",
         "wind", "global", "data", "harbor", "lantern", "group", "ridgeline", "analytics"]


def test_linker_scan_matches_reference():
    rng = random.Random(29)
    for _trial in range(60):
        d = linker.Dictionary()
        for k in range(rng.randint(1, 40)):
            form = " ".join(rng.choice(WORDS).title() for _ in range(rng.randint(1, 4)))
            d.add(f"e{rng.randint(0, 25)}", rng.choice(["organization", "project"]), form)
        text = " ".join(rng.choice(WORDS + ["and", "with", ",", "."]) for _ in range(200))
        assert linker.scan(text, d) == _reference_scan(text, d)


def test_linker_dictionary_built_without_add_still_scans():
    d = linker.Dictionary(forms={("acme", "labs"): {"e1"}, ("acme",): {"e2"}}, max_len=2)
    assert [m.surface for m in linker.scan("Acme Labs and Acme", d)] == ["Acme Labs", "Acme"]


# ── conflicts.measures.aspects_in ──────────────────────────────────────────────────────────

def _reference_aspects_in(self, text):
    low = text.lower()
    taken, out = [], []
    for surf, key in self.surfaces:
        for m in re.finditer(rf"(?<![\w-]){re.escape(surf)}(?![\w-])", low):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append((key, m.start(), m.end()))
    return sorted(out, key=lambda x: x[1])


def test_aspects_in_matches_reference():
    ms = M.Measures(static_only=True)
    for extra in ("won arr", "net revenue retention", "units shipped", "gross margin"):
        ms.add(extra, "table")
    texts = ["Gross Margin rose to 41% while ARR hit $12m and Won ARR was $2m.",
             "Net Revenue Retention (NRR) of 112%; headcount 214; churn 4% — EBITDA margin up.",
             "Units shipped-in-total, revenue-share and arr-like words must not match.",
             "REVENUE was $10m. Revenue growth 20%. ebitda $3m"]
    for t in texts:
        assert ms.aspects_in(t) == _reference_aspects_in(ms, t)


# ── conflicts.normalize.normalize_status ───────────────────────────────────────────────────

def _reference_status(text):
    t = " ".join(str(text or "").casefold().split()).strip(" .")
    if t in N._STATUS_LOOKUP:
        return N._STATUS_LOOKUP[t]
    for phrase in sorted(N._STATUS_LOOKUP, key=len, reverse=True):
        if re.search(rf"\b{re.escape(phrase)}\b", t):
            return N._STATUS_LOOKUP[phrase]
    return None


@pytest.mark.parametrize("s", ["Project Atlas is complete.", "The rollout is still UNDERWAY",
                               "We have scrapped plans for X", "on hold", "Live since May",
                               "nothing to see", "relive the past", "the deal was signed off"])
def test_normalize_status_matches_reference(s):
    assert N.normalize_status(s) == _reference_status(s)


# ── SqliteLogStore.log_signature ───────────────────────────────────────────────────────────

def _sql_sig(path):
    c = sqlite3.connect(path)
    try:
        h, n = c.execute("SELECT COALESCE(MAX(event_id), 0), COUNT(*) FROM event_log").fetchone()
        rw = c.execute("SELECT n FROM log_rewrites WHERE id = 1").fetchone()[0]
        # cg48 fix round: + the materialized and projected watermarks
        m, p = c.execute("SELECT COALESCE(last_materialized_event_id, 0), "
                         "COALESCE(last_projected_event_id, 0) FROM projection_state "
                         "WHERE id = 1").fetchone()
        return int(h), int(n), int(rw), int(m), int(p)
    finally:
        c.close()


@pytest.fixture
def log_store(tmp_path):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"], relationships={})
    s.init_schema()
    yield s, str(tmp_path / "log.sqlite")
    s.close()


def _ev(name):
    return {"kind": "entity", "entity_type": "organization", "entity_key": name,
            "payload": {"properties": {"name": name}}}


def test_log_signature_tracks_own_writes(log_store):
    s, path = log_store
    assert s.log_signature() == _sql_sig(path)
    s.append_events([_ev("Acme")])
    assert s.log_signature() == _sql_sig(path)
    s.append_events([_ev("Beta"), _ev("Gamma")])
    assert s.log_signature() == _sql_sig(path)


def test_log_signature_sees_another_connection(log_store):
    """A second PROCESS (here: a second connection) appending must move the signature."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    s, path = log_store
    before = s.log_signature()
    other = SqliteLogStore(path, resolution={"organization": ["name"]},
                           entity_types=["organization"], relationships={})
    other.init_schema()
    try:
        other.append_events([_ev("Delta")])
    finally:
        other.close()
    after = s.log_signature()
    assert after != before
    assert after == _sql_sig(path)


# ── conflicts Corpus.mentions_in ───────────────────────────────────────────────────────────

def test_mentions_in_is_a_superset_window():
    from canongraph.conflicts.claims import Corpus
    c = Corpus.__new__(Corpus)
    rng = random.Random(3)
    ms = sorted((a, a + rng.randint(1, 9), f"e{rng.randint(0, 5)}", "linked")
                for a in (rng.randint(0, 500) for _ in range(200)))
    c._mentions = {"d": ms}
    c._starts = {}
    for _ in range(200):
        a = rng.randint(0, 520)
        b = a + rng.randint(0, 80)
        want = [m for m in ms if a <= m[0] and m[1] <= b]
        got = [m for m in c.mentions_in("d", a, b) if a <= m[0] and m[1] <= b]
        assert got == want


# ── SqliteLogStore.read_events (incrementally decoded) ─────────────────────────────────────

def _sql_events(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    try:
        import json as _json
        out = []
        for r in c.execute("SELECT * FROM event_log ORDER BY event_id"):
            d = dict(r)
            d["payload"] = _json.loads(d["payload"])
            d["verified"] = bool(d["verified"])
            out.append(d)
        return out
    finally:
        c.close()


def test_read_events_incremental_equals_a_full_read(log_store):
    """Appends (own and another connection's), a purge and a caller mutating a returned row: every
    read equals a fresh full read of the table.

    Deliberate break (applied, failed, reverted): accepting the incremental read without checking
    that the count grew by exactly the new rows AND without `purge_events` dropping the cache —
    the read after the purge still returned the purged event. (Either guard alone catches it.)"""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    s, path = log_store
    assert s.read_events() == _sql_events(path)
    s.append_events([_ev("Acme"), _ev("Beta")])
    first = s.read_events()
    assert first == _sql_events(path)
    first[0]["kind"] = "tampered"                       # callers may set keys on their rows
    assert s.read_events() == _sql_events(path)
    other = SqliteLogStore(path, resolution={"organization": ["name"]},
                           entity_types=["organization"], relationships={})
    other.init_schema()
    try:
        other.append_events([_ev("Gamma")])
    finally:
        other.close()
    assert s.read_events() == _sql_events(path)
    victim = s.read_events()[0]["event_id"]
    s.purge_events([victim], "activity_undone", {"group_id": "g1", "actor": "user", "at": "2026-10-01T00:00:00+00:00"})
    got = s.read_events()
    assert got == _sql_events(path)
    assert victim not in {e["event_id"] for e in got}


def test_an_in_place_rewrite_moves_the_signature_and_reloads_events(log_store):
    """An UPDATE of a logged event (a redaction's evidence edit, a test re-stamping `ts`) changes
    neither head nor count; the rewrite counter its trigger bumps does.

    Deliberate break (applied, failed, reverted): leaving `rewrites` out of `log_signature` —
    read_events kept serving the pre-UPDATE timestamp."""
    s, path = log_store
    s.append_events([_ev("Acme")])
    before = s.log_signature()
    assert s.read_events()[0]["ts"] != "2020-01-01T00:00:00+00:00"
    c = sqlite3.connect(path)
    c.execute("UPDATE event_log SET ts = '2020-01-01T00:00:00+00:00'")
    c.commit()
    c.close()
    assert s.log_signature() != before
    assert s.log_signature() == _sql_sig(path)
    assert s.read_events() == _sql_events(path)
