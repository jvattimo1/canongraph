"""cg121: a bad model answer costs one document, not the run; what was paid for is kept as it
arrives; every ending leaves a run record; the scheduler resumes instead of restarting. The caller
is always a stub; the documents are invented."""
import json
import time

import pytest

from canongraph import consent as C, reading as RD
from canongraph.tabular import model_map
from tests.test_reading import S  # noqa: F401 - S is the shared memory fixture


def doc_of(prompt):
    return prompt.split('<document id="', 1)[1].split('"', 1)[0]


class Stub:
    """Answers each kind of prompt; `bad` = call numbers that return text that is not JSON,
    `crash` = call numbers that raise something that is not an answer problem, `bad_kind` = a kind
    of prompt that always gets a bad answer, `always` = an exception every call raises."""

    def __init__(self, bad=(), crash=(), cost=0.01, bad_kind=None, always=None, link=None):
        self.n, self.bad, self.crash, self.cost, self.bad_kind = 0, set(bad), set(crash), cost, bad_kind
        self.always, self.link = always, link
        self.prompts = []

    def kind(self, p):
        if "Write a card" in p:
            return "card"
        if "<shortlist>" in p:
            return "confirm"
        if "mapping what these documents are about" in p:
            return "map"
        return "link"

    def card_docs(self):
        return [doc_of(p) for p in self.prompts if self.kind(p) == "card"]

    def __call__(self, prompt, model, budget):
        self.n += 1
        self.prompts.append(prompt)
        if self.always:
            raise self.always
        if self.n in self.crash:
            raise RuntimeError("boom")
        k = self.kind(prompt)
        if self.n in self.bad or k == self.bad_kind:
            return "this is not json", {"cost_usd": self.cost}
        ans = {"card": {"summary": "A document.", "facts": ["a fact"]},
               "link": self.link or {"relations": [], "conflicts": []},
               "confirm": {"relations": [], "conflicts": []},
               "map": {"things": [], "links": [], "noise": []}}[k]
        return json.dumps(ans), {"cost_usd": self.cost, "input_tokens": 100, "output_tokens": 10}


def _no_real_call(*a):
    raise AssertionError("a test reached the real caller")


@pytest.fixture()
def big(S, monkeypatch):
    """The cards route (documents too big to read whole) over the fixture's documents."""
    monkeypatch.setattr(RD, "WHOLE_MAX_TOKENS", 10)
    monkeypatch.setattr(RD, "CALLER", _no_real_call)
    RD.save_settings(S, engine="claude")
    return S


def use(monkeypatch, stub):
    monkeypatch.setattr(RD, "CALLER", stub)
    return stub


def cards_in_log(S):
    return [e["payload"] for e in S._store().read_events() if e["kind"] == RD.CARD]


def records(S):
    return RD._runs(S)


def test_a_bad_answer_is_retried_once_and_the_run_carries_on(big, monkeypatch):
    n = len(RD.documents(big))
    stub = use(monkeypatch, Stub(bad={3}))
    rep = RD.run(big)
    assert rep["ran"] and rep["outcome"] == "finished" and rep["skipped"] == 0
    assert len(cards_in_log(big)) == n
    docs = stub.card_docs()
    assert len(docs) == n + 1 and docs[2] == docs[3]            # the same document, sent twice
    last = RD.latest(big)
    assert last["outcome"] == "finished" and last["failed_calls"] == 1 and last["progress"]["skipped"] == 0
    assert last["tokens"]["input_tokens"] > 0


def test_a_document_that_fails_twice_is_skipped_counted_and_taken_up_next_time(big, monkeypatch):
    n = len(RD.documents(big))
    stub = use(monkeypatch, Stub(bad={3, 4}))
    rep = RD.run(big)
    skipped_doc = stub.card_docs()[2]
    assert rep["ran"] and rep["outcome"] == "incomplete" and rep["skipped"] == 1
    assert len(cards_in_log(big)) == n - 1
    last = RD.latest(big)
    assert last["progress"]["skipped"] == 1 and last["progress"]["carded"] == n - 1
    assert skipped_doc not in last["covered"] and len(last["covered"]) == n - 1
    assert last["error"] == "ValueError"
    assert "had no usable answer" in RD.progress_line(last)
    stub2 = use(monkeypatch, Stub())
    rep2 = RD.run(big)
    assert stub2.card_docs() == [skipped_doc]                    # only the one that was skipped
    assert rep2["outcome"] == "finished" and len(cards_in_log(big)) == n


def test_a_crash_mid_stage_keeps_the_cards_already_answered(big, monkeypatch):
    n = len(RD.documents(big))
    s1 = use(monkeypatch, Stub(crash={4}))
    rep = RD.run(big)
    assert rep["ran"] is False and "RuntimeError" in rep["reason"]
    assert len(cards_in_log(big)) == 3                           # the three before the crash
    rec = RD.latest(big)
    assert rec["outcome"] == "error" and rec["error"] == "RuntimeError" and rec["stage"] == "cards"
    assert rec["progress"]["carded"] == 3 and rec["progress"]["remaining"] == n - 3
    s2 = use(monkeypatch, Stub())
    assert RD.run(big)["ran"]
    first = s1.card_docs()[:3]
    assert sorted(first + s2.card_docs()) == sorted(d["doc_id"] for d in RD.documents(big))
    assert not set(first) & set(s2.card_docs())                  # nothing sent twice across the runs


def test_the_budget_stop_leaves_a_record_and_the_next_run_resumes(big, monkeypatch):
    n = len(RD.documents(big))
    RD.save_settings(big, budget_usd=0.5, daily_usd=5.0)
    s1 = use(monkeypatch, Stub(cost=0.2))
    rep = RD.run(big)
    assert rep["ran"] is False and "limit" in rep["reason"] and rep["outcome"] == "budget"
    rec = RD.latest(big)
    assert rec["outcome"] == "budget" and rec["calls"] == 3 and rec["progress"]["read"] == 3
    assert RD.progress_line(rec) == (f"Read 3 of {n} documents; stopped at this run's limit. "
                                     "It carries on next time.")
    assert len(cards_in_log(big)) == 3
    s2 = use(monkeypatch, Stub(cost=0.01))
    assert RD.run(big)["ran"]
    assert not set(s1.card_docs()) & set(s2.card_docs())
    assert len(set(s1.card_docs()) | set(s2.card_docs())) == n


def test_the_daily_limit_is_kept_across_resumed_runs(big, monkeypatch):
    RD.save_settings(big, budget_usd=0.5, daily_usd=1.0)
    use(monkeypatch, Stub(cost=0.2))
    RD.run(big)                                                  # 0.6 spent, stopped at the run's limit
    RD.run(big)                                                  # resumes with what is left of the day
    assert RD._spent_today(big) >= 0.95
    s3 = use(monkeypatch, Stub())
    rep = RD.run(big)
    assert rep["ran"] is False and "today" in rep["reason"] and not s3.prompts


def test_claude_missing_stops_the_run_at_once(big, monkeypatch):
    s = use(monkeypatch, Stub(always=model_map.ModelFailed("Claude Code is not installed or not signed in")))
    rep = RD.run(big)
    assert rep["ran"] is False and rep["outcome"] == "unreachable" and s.n == 1
    rec = RD.latest(big)
    assert rec["outcome"] == "unreachable" and rec["error"] == "Unreachable" and rec["calls"] == 0
    assert "could not be reached" in RD.progress_line(rec)


def test_consecutive_failures_stop_the_run(big, monkeypatch):
    s = use(monkeypatch, Stub(bad_kind="card"))                 # every card answer is bad
    rep = RD.run(big)
    assert rep["ran"] is False and rep["outcome"] == "unreachable"
    assert s.n == RD.MAX_STREAK                                  # not one call per document
    assert RD.latest(big)["failed_calls"] == RD.MAX_STREAK


def test_a_bad_confirmation_batch_is_skipped_and_its_documents_stay_unread(big, monkeypatch):
    link = {"relations": [{"docs": ["supply.txt", "playbook.txt"], "kind": "explains", "why": "x"}],
            "conflicts": []}
    s = use(monkeypatch, Stub(bad_kind="confirm", link=link))
    rep = RD.run(big)
    assert rep["ran"] and rep["outcome"] == "incomplete" and rep["batches_skipped"] == 1
    rec = RD.latest(big)
    assert "supply.txt" not in rec["covered"] and "playbook.txt" not in rec["covered"]
    assert "office.txt" in rec["covered"]
    assert sum(s.kind(p) == "confirm" for p in s.prompts) == 2   # retried once
    assert rec["map"]["mapped"]                                 # the map still ran


def test_a_bad_map_batch_is_skipped_and_the_rest_mapped(big, monkeypatch):
    n = len(RD.documents(big))
    use(monkeypatch, Stub(bad={n + 2, n + 3}))                   # the first map batch, both tries
    rep = RD.run(big)
    rec = RD.latest(big)
    assert rep["ran"] and rec["outcome"] == "incomplete" and rec["progress"]["map_remaining"] >= 1
    assert len(rec["map"]["mapped"]) == len(RD.documents(big)) - rec["progress"]["map_remaining"]


def test_every_ending_leaves_a_record_without_text(big, monkeypatch):
    for stub in (Stub(), Stub(crash={2}), Stub(cost=0.3, bad={1, 2}),
                 Stub(always=model_map.ModelFailed("Claude Code is not installed or not signed in"))):
        use(monkeypatch, stub)
        before = len(records(big))
        RD.run(big, force=True)
        assert len(records(big)) == before + 1
    last = records(big)[-1]
    blob = json.dumps(last.get("progress")) + str(last.get("error"))
    assert "supply" not in blob and "Omega" not in blob


# ── the scheduler ─────────────────────────────────────────────────────────────────────────────

def test_two_automatic_runs_over_an_unchanged_project_send_nothing_twice(big, monkeypatch):
    RD.save_settings(big, auto=True)
    s = use(monkeypatch, Stub())
    RD._WATCH.clear()
    t = time.time()
    assert RD.due(big, now=t) is False and RD.due(big, now=t + RD.QUIET_S + 1) is True
    assert RD.run(big)["ran"]
    t += 3 * RD.QUIET_S
    assert RD.due(big, now=t) is False                           # the log moved: the quiet clock restarts
    assert RD.due(big, now=t + RD.QUIET_S + 1) is False          # nothing new: nothing due
    assert sorted(s.card_docs()) == sorted(set(s.card_docs()))   # no document twice


def test_a_budget_stopped_project_resumes_on_the_next_automatic_run(big, monkeypatch):
    RD.save_settings(big, auto=True, budget_usd=0.5, daily_usd=5.0)
    s1 = use(monkeypatch, Stub(cost=0.2))
    RD._WATCH.clear()
    t = time.time()
    RD.due(big, now=t)
    assert RD.due(big, now=t + RD.QUIET_S + 1)
    RD.run(big)
    t += 3 * RD.QUIET_S
    RD.due(big, now=t)
    assert RD.due(big, now=t + RD.QUIET_S + 1) is True           # budget stops are not backed off
    s2 = use(monkeypatch, Stub())
    RD.run(big)
    assert not set(s1.card_docs()) & set(s2.card_docs())


def test_a_broken_setup_is_not_retried_in_a_loop(big, monkeypatch):
    RD.save_settings(big, auto=True)
    s = use(monkeypatch, Stub(always=model_map.ModelFailed("Claude Code is not installed or not signed in")))
    RD._WATCH.clear()
    t = time.time()
    RD.due(big, now=t)
    assert RD.due(big, now=t + RD.QUIET_S + 1)
    RD.run(big)
    assert RD.latest(big)["outcome"] == "unreachable"
    for i in range(1, 4):                                        # the log moves; ten minutes pass, again and again
        t += RD.QUIET_S + 5
        RD.due(big, now=t)
        assert RD.due(big, now=t + RD.QUIET_S + 1) is False, i
        RD._WATCH.update(sig=None, read_sig=None)                # as if the log changed again
    assert s.n == 1
    far = t + RD.BACKOFF_S + 100                                 # after the wait it may try once more
    RD._WATCH.update(sig=None, read_sig=None)
    RD.due(big, now=far)
    assert RD.due(big, now=far + RD.QUIET_S + 1) is True


# ── consent ───────────────────────────────────────────────────────────────────────────────────

def consent_events(S):
    return [e for e in S._store().read_events() if e["kind"] == C.CONSENT]


def test_turning_reading_on_through_the_rest_route_records_consent(S):
    from starlette.testclient import TestClient
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    assert consent_events(S) == []
    r = c.post("/v1/reading/settings", json={"engine": "claude"})
    assert r.status_code == 200
    ev = consent_events(S)
    assert len(ev) == 1 and ev[0]["payload"]["state"] == "on" and ev[0]["payload"]["via"] == "app"
    c.post("/v1/reading/settings", json={"engine": "claude"})     # no change: no second event
    assert len(consent_events(S)) == 1
    assert c.get("/v1/reading/settings").json()["progress_line"] == ""      # nothing read yet


def test_save_settings_called_directly_writes_no_consent_event(S):
    RD.save_settings(S, engine="claude")                          # documents current behaviour: no trail
    assert consent_events(S) == []


def test_a_call_claude_stops_for_the_limit_ends_the_run_as_budget_not_unreachable(big, monkeypatch):
    from canongraph.tabular import model_map
    use(monkeypatch, Stub(always=model_map.ModelFailed("Claude returned an error (error_max_budget_usd)")))
    rep = RD.run(big)
    last = RD.latest(big)
    assert last["outcome"] == "budget" and last["error"] is None and last["failed_calls"] == 0


def test_a_run_that_used_two_models_still_records_what_it_sent(big, monkeypatch):
    from canongraph import consent
    use(monkeypatch, Stub())
    RD.run(big)
    consent.record_sent(big, "reading", "haiku+sonnet", 3, documents=2, characters=10)
    assert consent.last_sent(big, "reading")["model"] == "haiku+sonnet"


def test_a_long_prompt_reports_tokens_and_the_kind_of_error(monkeypatch):
    """Prompts too long for one argument go on stdin; that path reports usage like the short one."""
    import subprocess as sp
    from canongraph.tabular import model_map
    from canongraph.curator import agents
    monkeypatch.setattr(model_map, "_claude_program", lambda: "/bin/echo")
    monkeypatch.setattr(agents, "json_call_argv", lambda *a: ["/bin/echo"])
    monkeypatch.setattr(agents, "child_env", lambda *a: {})
    out = {"result": "{}", "total_cost_usd": 0.5, "usage": {"input_tokens": 7, "output_tokens": 3}}

    class P:
        stdout = json.dumps(out)
    monkeypatch.setattr(RD.subprocess, "run", lambda *a, **k: P())
    long_prompt = "x" * (RD.ARG_MAX_CHARS + 1)
    _, usage = RD._call_claude(long_prompt, "sonnet", 1.0)
    assert usage["input_tokens"] == 7 and usage["output_tokens"] == 3 and usage["cost_usd"] == 0.5
    P.stdout = json.dumps({"is_error": True, "subtype": "error_max_budget_usd"})
    with pytest.raises(model_map.ModelFailed, match="max_budget"):
        RD._call_claude(long_prompt, "sonnet", 1.0)
