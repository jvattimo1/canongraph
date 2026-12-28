"""cg181 — independent re-review of cg180: what the Overview worker still did after a switch or a
close. Each test fails without its fix. Invented names only (Larch, Alder, Quillfeather)."""
import threading

import pytest

from canongraph import profile as P
from canongraph.overview import factsheet as F, timeline as T, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg170_overview_tables import _deal_tables  # noqa: F401
from tests.test_cg174_overview_routes import fake  # noqa: F401


def _worker() -> bool:
    return threading.current_thread().name == "cg-overview-build"


def _go(S, how):  # noqa: F811
    """The person switches to another project (or closes this one) — from the worker's thread,
    at the exact moment the test chooses."""
    if how == "switch":
        P.set_active_profile("alder")
    S._reset_backend()


def _wait(store):
    t = V._sched(store).thread
    if t is not None:
        t.join(60)


def _events(store, actions=("answers", "answer", "summary", "run")):
    return [p for p in F.payloads(store) if p.get("action") in actions]


# ── 1. a switch during the build's own reading (people, next steps) opens nothing ────────────

@pytest.mark.parametrize("how", ["switch", "close"])
def test_a_switch_while_the_build_reads_its_calls_opens_no_project(S, fake, monkeypatch, how):  # noqa: F811
    _on(S)
    _deal_tables(S)
    P.create_profile("alder", topology_src="canongraph/topologies/universal.yaml")
    monkeypatch.setattr(F, "CALLER", fake)
    first = S._store()
    real = T.next_steps
    fired = []

    def steps(S_):
        if _worker() and not fired:
            fired.append(1)
            _go(S, how)
        return real(S_)
    monkeypatch.setattr(T, "next_steps", steps)
    V.schedule(S, now=True)
    _wait(first)
    assert fired, "the build never reached its calls"
    assert S._BACKEND is None, "the worker opened a project after the switch / close"


# ── 2. the answers' write: a switch while it waits for the lock writes nothing elsewhere ───

@pytest.mark.parametrize("how", ["switch", "close"])
def test_a_switch_inside_the_answers_write_writes_into_no_other_project(S, fake, monkeypatch, how):  # noqa: F811
    _on(S)
    _deal_tables(S)
    P.create_profile("alder", topology_src="canongraph/topologies/universal.yaml")
    monkeypatch.setattr(F, "CALLER", fake)
    first = S._store()
    n_before = len(_events(first))
    real = F._live
    fired = []

    def live(s):
        if _worker() and not fired:
            fired.append(1)
            _go(S, how)                    # after write()'s gone() check, inside its write lock
        return real(s)
    monkeypatch.setattr(F, "_live", live)
    V.schedule(S, now=True)
    _wait(first)
    assert fired, "the build never wrote"
    assert S._BACKEND is None, "the worker opened a project after the switch / close"
    new = _events(first)[n_before:]
    assert [p for p in new if p.get("action") != "run"] == [], \
        "an answer was stored for a project that is gone"
    runs = [p for p in new if p.get("action") == "run"]
    assert runs and sum(int(p.get("calls") or 0) for p in runs) >= 1, \
        "the calls sent were not recorded in the project the text came from"
    if how == "switch":
        assert _events(S._store()) == [], "something was written to the project now open"


# ── 3. the account is read from the job's own project, and asked again last ───────────────

def test_a_close_while_the_account_is_read_sends_no_call_and_opens_nothing(S, fake, monkeypatch):  # noqa: F811
    _on(S)
    _deal_tables(S)
    first = S._store()
    sent = []

    def caller(prompt, model, budget):
        sent.append(1)
        return fake(prompt, model, budget)
    monkeypatch.setattr(F, "CALLER", caller)
    real = F.calls_today
    seen = {"n": 0}

    def today(store):
        if _worker():
            seen["n"] += 1
            if seen["n"] == 2:             # the first check before a call, after its gone()
                _go(S, "close")
        return real(store)
    monkeypatch.setattr(F, "calls_today", today)
    V.schedule(S, now=True)
    _wait(first)
    assert seen["n"] >= 2
    assert sent == [], "a call was sent for a project that had been closed"
    assert S._BACKEND is None, "the worker opened a project to read today's spend"


# ── 4. a proposal that could not be dropped is reported, never hidden ─────────────────────

def test_a_redaction_reports_pending_proposals_it_could_not_drop(monkeypatch):
    import canongraph.server as Srv
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.overview import personal as PS
    from tests.test_cg169_forget import _one_doc
    from tests.test_prune_commit import _teardown
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        PS.propose(Srv, "Claude Desktop", "Add a note: Quillfeather owes three invoices",
                   {"type": "add_block", "tab_id": "glance",
                    "block": {"kind": "note", "text": "Quillfeather owes three invoices"}})

        def broken(self):
            raise RuntimeError("disk I/O error")
        monkeypatch.setattr(SqliteLogStore, "forget_pending_proposals", broken)
        out = Srv.redact(did)
        assert any("overview" in str(x) for x in (out.get("not_cleaned") or [])), out
    finally:
        _teardown(d)
