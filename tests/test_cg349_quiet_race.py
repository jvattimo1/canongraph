"""cg349 - the intermittent failure of the quiet Findings test, and the short answer that was kept.
Invented data only (plants and trees)."""
import pytest

from canongraph import requestlist as RL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg320_requests import HEAD, _wb
from tests.test_cg342_review import _cold, _OLD, V1


def _warm(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    S.ingest_file(_wb(tmp_path, V1, {"Sheet1": [HEAD] + _OLD}))
    _cold(S)
    RL.for_page_state(S)
    assert startup.join(30)
    store = S._store()
    store.__dict__.pop("_findings_quiet", None)
    return store


def test_a_part_that_failed_once_is_not_kept_as_the_exact_answer(S, tmp_path, monkeypatch):  # noqa: F811
    from canongraph import findings as FD
    store = _warm(S, tmp_path, monkeypatch)
    real, fail = FD._approvals, [True]

    def flaky(S_):
        if fail[0]:
            fail[0] = False
            raise RuntimeError("the store was held")
        return real(S_)

    monkeypatch.setattr(FD, "_approvals", flaky)
    short = FD.collect(S)
    assert short["skipped"] == ["approvals"]
    assert "_findings_cache" not in store.__dict__           # a short answer is never the answer
    whole = FD.collect(S)
    assert whole["skipped"] == [] and whole is not short
    assert FD.collect(S) is whole                            # the whole one is kept


def test_a_part_that_failed_once_is_not_kept_in_the_quiet_entry(S, tmp_path, monkeypatch):  # noqa: F811
    from canongraph import findings as FD
    store = _warm(S, tmp_path, monkeypatch)
    stale = {"rows": [], "lists": [], "counts": {}, "as_of": "2026-01-01T00:00:00Z", "updating": True}
    monkeypatch.setattr(RL, "quiet", lambda S_: (dict(stale), False))      # the view is older than the log
    real, fail = FD._approvals, [True]

    def flaky(S_):
        if fail[0]:
            fail[0] = False
            raise RuntimeError("the store was held")
        return real(S_)

    monkeypatch.setattr(FD, "_approvals", flaky)
    short = FD.collect(S, quiet=True)
    assert short["skipped"] == ["approvals"]
    assert "_findings_quiet" not in store.__dict__ and "_findings_cache" not in store.__dict__
    whole = FD.collect(S, quiet=True)
    assert whole["skipped"] == [] and whole is not short
    assert FD.collect(S, quiet=True) is whole                # the whole one is kept for its 60 s
    assert "_findings_cache" not in store.__dict__


def test_an_answer_a_background_thread_made_first_is_what_the_quiet_read_gets(S, tmp_path, monkeypatch):  # noqa: F811
    """The interleaving behind the intermittent failure: something behind (the Overview's decoration) read the
    quiet Findings for the very same state before the test's spy went in, so the test's first read is a hit
    and `_approvals` is not called at all (seen == []). Not a fault: the entry is whole and for that state."""
    from canongraph import findings as FD
    store = _warm(S, tmp_path, monkeypatch)
    stale = {"rows": [], "lists": [], "counts": {}, "as_of": "2026-01-01T00:00:00Z", "updating": True}
    monkeypatch.setattr(RL, "quiet", lambda S_: (dict(stale), False))
    behind = FD.collect(S, quiet=True)                       # the background reader, before the spy
    seen = []
    real = FD._approvals
    monkeypatch.setattr(FD, "_approvals", lambda S_: seen.append(1) or real(S_))
    assert FD.collect(S, quiet=True) is behind and seen == []
