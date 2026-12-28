"""cg168c - the split conflicts base survives ordinary use (a decision on a finding that has
gone never loads the second file), and table matching is a project setting. Invented data only."""
import hashlib
import json

import pytest
from starlette.testclient import TestClient

from canongraph import derived
from canongraph.conflicts import issues as I, service as CS
from tests.test_cg168_base import P, _build, _dir, _full, _project  # noqa: F401
from tests.test_cg163_conflicts_cost import S, _quiet  # noqa: F401


def _norm(x):
    return json.loads(json.dumps(x, default=str, sort_keys=True))


def _digest(x) -> str:
    return hashlib.sha256(json.dumps(x, default=str, sort_keys=True).encode()).hexdigest()[:16]


def _same(a, b, what):
    """Compare lengths and a hash first, so a failure prints a line and not a megabyte."""
    na, nb = _norm(a), _norm(b)
    assert (len(json.dumps(na)), _digest(na)) == (len(json.dumps(nb)), _digest(nb)), what


def _decide(s, conflict_id, resolution="not_a_conflict"):
    s.append_events([{"kind": "conflict_resolved", "actor": "tester", "payload": {
        "conflict_id": conflict_id, "actor": "tester", "resolution": resolution,
        "sides": [{"doc_ids": [], "claim_id": "x", "value": 1},
                  {"doc_ids": [], "claim_id": "y", "value": 2}]}}])


class _Opens:
    """Counts the times the explained-findings file is opened."""
    def __init__(self, monkeypatch):
        self.n = 0
        real = derived.load_any

        def spy(s, name, *a, **k):
            if str(name).startswith(CS.EXPLAINED):
                self.n += 1
            return real(s, name, *a, **k)
        monkeypatch.setattr(derived, "load_any", spy)


def _fresh(S):
    s = S._store()
    s.__dict__.pop("_conflicts_index", None)
    s.__dict__.pop("_conflicts_overlay", None)
    derived._MEMO.clear()
    return s


def test_a_decision_on_a_finding_that_has_gone_never_opens_the_second_file(P, monkeypatch):
    s = P._store()
    _decide(s, "gone-finding-0001")
    base = _build(P)
    assert isinstance(base, CS.LazyBase) and base.meta["ids"]
    s = _fresh(P)
    opens = _Opens(monkeypatch)
    idx = CS.index(P)
    assert isinstance(idx, CS.OverlaidSplit)
    out = I.issues(P, "open", limit=100, idx=idx)
    assert out["issues"]
    from canongraph.briefing import build as B
    B.collect(P)
    c = TestClient(P.build_rest_app())
    for url in ("/v1/conflicts", "/v1/conflicts?status=resolved", "/v1/conflicts/issues",
                "/v1/conflicts/issues?status=checked"):
        r = c.get(url)
        assert r.status_code == 200, (url, r.text[:200])
    assert opens.n == 0, "the second file was opened"
    assert not idx.base.loaded()


def test_a_decision_on_a_second_file_finding_still_applies(P, monkeypatch):
    base = _build(P)
    s = P._store()
    rest = [c for c in base.secondary() if c.get("verdict") != "conflict"]
    assert rest
    target = rest[0]["id"]
    assert target in base.second_ids()
    _decide(s, target)
    base = _build(P)
    s = _fresh(P)
    opens = _Opens(monkeypatch)
    idx = CS.index(P)
    got = idx["by_id"][target]
    assert got["status"] == "resolved" and got["resolution"]["resolution"] == "not_a_conflict"
    assert opens.n >= 1


@pytest.mark.parametrize("which", ["gone", "second"])
def test_the_split_answers_as_the_one_file_base_field_by_field(P, monkeypatch, which):
    s = P._store()
    base = _build(P)
    second = [c["id"] for c in base.secondary()]
    _decide(s, "gone-finding-0002")
    if which == "second":
        _decide(s, second[0])
    monkeypatch.setenv("CG_CONFLICTS_SPLIT", "off")
    ref_base = _build(P)
    assert not isinstance(ref_base, CS.LazyBase)
    ref_idx = CS._overlay(s, ref_base)
    ref = {"conflicts": ref_idx["conflicts"],
           "listing": [CS.listing(P, limit=500, status=st) for st in ("open", "resolved", "all")],
           "issues": [I.issues(P, st, limit=100, idx=ref_idx) for st in ("open", "checked")]}
    # the same read as the split base, through the same entry points
    ref["listing"] = [CS.listing(P, limit=500, status=st) for st in ("open", "resolved", "all")]
    monkeypatch.delenv("CG_CONFLICTS_SPLIT")
    got_base = _build(P)
    assert isinstance(got_base, CS.LazyBase)
    s = _fresh(P)
    idx = CS.index(P)
    listing = [CS.listing(P, limit=500, status=st) for st in ("open", "resolved", "all")]
    issues = [I.issues(P, st, limit=100, idx=idx) for st in ("open", "checked")]
    _same(idx["conflicts"], ref["conflicts"], "findings")
    _same(issues, ref["issues"], "issues")
    # the listing is read before the second file is loaded for the first two, after for "all"
    _same(listing, ref["listing"], "listing")
    s = _fresh(P)
    opens = _Opens(monkeypatch)
    first = CS.listing(P, limit=500)
    if which == "gone":
        assert opens.n == 0
    _same(first, ref["listing"][0], "open listing, first file only")


# ── table matching is a setting of the project ─────────────────────────────────────────────

from canongraph.conflicts import claims as C, tables_setting as TS  # noqa: E402


def _tables(base):
    return [c for c in base["conflicts"] if c.get("detector") == "table"]


def test_the_default_is_one_named_constant_and_the_suite_keeps_tables_on():
    # the product default is off (pinned below); conftest switches the suite's default on so the
    # table-matching tests keep running
    assert TS.DEFAULT_TABLES_ON is False
    assert TS.default_on() is True and TS.effective(None) is True


def test_the_setting_is_stored_with_the_project_and_read_without_the_environment(P):
    s = P._store()
    assert TS.effective(s) is True and TS.describe(s)["source"] == "default"
    TS.apply(P, False, "tester")
    assert TS.effective(s) is False and C.tables_enabled(s) is False
    assert TS.describe(s) == {"tables": False, "default": True, "source": "project"}
    n = len(s.query("SELECT 1 FROM event_log WHERE kind=%s", (TS.KIND,)))
    TS.apply(P, False, "tester")                        # no change: nothing written
    assert len(s.query("SELECT 1 FROM event_log WHERE kind=%s", (TS.KIND,))) == n
    # another process (no memory of this one) reads the same
    assert TS.effective(P._store()) is False


def test_the_environment_variable_only_overrides(P, monkeypatch):
    s = P._store()
    TS.apply(P, False, "tester")
    monkeypatch.setenv("CG_CONFLICTS_TABLES", "on")
    assert TS.effective(s) is True and TS.describe(s)["source"] == "environment"
    monkeypatch.delenv("CG_CONFLICTS_TABLES")
    assert TS.effective(s) is False


def test_a_base_saved_under_the_other_value_is_refused_and_the_next_read_builds(P, monkeypatch):
    on = _build(P)
    assert on["tables"] is True and _tables(on)
    s = _fresh(P)
    sig = CS._sig(s)
    assert CS._versioned(derived.load(s, "conflicts_index", sig), s) is not None
    # the value changes without the log moving (the environment override): the saved file and the
    # one in memory are both refused
    monkeypatch.setenv("CG_CONFLICTS_TABLES", "off")
    assert CS._versioned(derived.load(s, "conflicts_index", sig), s) is None
    s.__dict__["_conflicts_index"] = (sig, on)
    assert not CS._tables_ok(s, on)
    monkeypatch.delenv("CG_CONFLICTS_TABLES")
    # a person switches it off: the next read builds, without table findings
    _fresh(P)
    TS.apply(P, False, "tester")
    idx = CS.index(P)
    assert idx.base["tables"] is False
    assert not _tables(idx)
    # and a process that only loads the saved file gets the same base
    _fresh(P)
    assert CS.index(P).base["tables"] is False
    # back on: refused again, built again
    TS.apply(P, True, "tester")
    again = CS.index(P)
    assert again.base["tables"] is True and _tables(again)
    _same([c["id"] for c in again["conflicts"]], [c["id"] for c in on["conflicts"]], "ids on again")


def test_decisions_on_table_findings_stay_inert_while_off_and_return_when_on(P):
    s = P._store()
    on = _build(P)
    tab = [c for c in _tables(on) if c.get("verdict") == "conflict"]
    assert tab, "the invented project has a table disagreement"
    target = tab[0]["id"]
    _decide(s, target)
    TS.apply(P, False, "tester")
    _fresh(P)
    off = CS.index(P)
    assert target not in off["by_id"]
    assert I.issues(P, "open", limit=100, idx=off) is not None
    assert CS.listing(P, limit=50) is not None
    TS.apply(P, True, "tester")
    _fresh(P)
    back = CS.index(P)
    assert back["by_id"][target]["status"] == "resolved"


def test_review_and_health_with_tables_off_see_fewer_findings_and_say_nothing_wrong(P):
    from canongraph import health
    full = health.report(P, with_queues=False)["conflicts"]
    TS.apply(P, False, "tester")
    _fresh(P)
    less = health.report(P, with_queues=False)["conflicts"]
    assert full is not None and less is not None
    assert sum(less["by_verdict"].values()) <= sum(full["by_verdict"].values())
    rb = P.review_batch("conflicts", size=5)
    assert "error" not in rb


def test_the_settings_route_reads_and_writes_the_setting(P):
    c = TestClient(P.build_rest_app())
    assert c.get("/v1/conflicts/settings").json() == {"tables": True, "default": True,
                                                      "source": "default"}
    assert c.post("/v1/conflicts/settings", json={"tables": "no"}).status_code == 400
    r = c.post("/v1/conflicts/settings", json={"tables": False})
    assert r.status_code == 200 and r.json()["tables"] is False
    assert c.get("/v1/conflicts/settings").json()["source"] == "project"
    assert TS.effective(P._store()) is False


# ── the smaller screens that read the second file on first touch ──────────────────────────

def test_health_and_search_notes_answer_from_the_first_file_and_as_the_one_file_base(P, monkeypatch):
    from canongraph import context_notes, health
    s = P._store()
    monkeypatch.setenv("CG_CONFLICTS_SPLIT", "off")
    _build(P)
    _fresh(P)
    ref_health = health.report(P, with_queues=False)["conflicts"]
    ref_notes = context_notes._open_genuine(P)
    monkeypatch.delenv("CG_CONFLICTS_SPLIT")
    _build(P)
    _fresh(P)
    opens = _Opens(monkeypatch)
    got_health = health.report(P, with_queues=False)["conflicts"]
    got_notes = context_notes._open_genuine(P)
    assert opens.n == 0, "health and the notes opened the second file"
    assert got_health["by_verdict"] and ref_health["auto_resolved"] > 0
    _same(got_health, ref_health, "health counts")
    _same(got_notes, ref_notes, "notes findings")


def test_table_matching_is_off_unless_a_project_switches_it_on(monkeypatch):
    """The product default (2 Dec 2026): off. The suite's own default is set on in conftest; here
    it is removed to pin what a person gets."""
    from canongraph.conflicts import tables_setting as TS
    monkeypatch.delenv("CG_CONFLICTS_TABLES_DEFAULT", raising=False)
    monkeypatch.delenv("CG_CONFLICTS_TABLES", raising=False)
    assert TS.DEFAULT_TABLES_ON is False
    assert TS.default_on() is False and TS.effective(None) is False

    class _Store:                                   # a project that chose for itself
        def __init__(self, on):
            self._on = on

        def query(self, sql, args=()):
            return [] if self._on is None else [{"payload": {"actor": "user", "tables": self._on}}]
    assert TS.effective(_Store(None)) is False
    assert TS.effective(_Store(True)) is True
    assert TS.describe(_Store(True)) == {"tables": True, "default": False, "source": "project"}
    assert TS.describe(_Store(None)) == {"tables": False, "default": False, "source": "default"}


def test_row_level_table_findings_follow_the_same_setting(P, monkeypatch):  # noqa: F811
    """Table matching off means no finding built from table rows either (they were 135 of 156
    candidates on the real project after cell matching alone went off)."""
    from canongraph.conflicts import records as RC
    calls = []
    real = RC.findings
    monkeypatch.setattr(RC, "findings", lambda *a, **k: calls.append(1) or real(*a, **k))
    s = P._store()
    monkeypatch.setenv("CG_CONFLICTS_TABLES", "off")
    s.__dict__.pop("_conflicts_index", None)
    CS._build_base(P, s, s.log_signature())
    assert calls == []
    monkeypatch.setenv("CG_CONFLICTS_TABLES", "on")
    CS._build_base(P, s, s.log_signature())
    assert calls == [1]
