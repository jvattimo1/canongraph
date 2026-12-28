"""CanonGraph 2.1 Track C — the scheduling policy, engine side (canongraph/conductor/schedule.py).

The desktop shell reads power / memory pressure / heat and announces the model with
`{..., defer: "on battery" | null, role: "interactive" | "batch"}`. What must hold:

  * heavy background model work (the per-document relation/property pass, schema jobs) WAITS while
    `defer` is set — visibly (`conductor.state == "deferred"`, reason "paused: on battery") — and
    continues when it clears;
  * INGEST AND EXTRACTION NEVER WAIT: the document is searchable and the spotter's proposals are
    filed while the model pass is deferred;
  * a batch (overnight) endpoint is never asked an interactive question;
  * the route validates what it is given and is still admin-gated (the route walk in
    tests/test_rest_write_gates.py covers the gate; this file covers the new fields).
"""
import threading
import time

import pytest

from canongraph import llm
from canongraph.conductor import jobs as CJ
from canongraph.conductor import schedule
from tests.test_conductor import (BOARD, SHA, FakeLLM, _client, _model_rows,  # noqa: F401
                                  fake, fill_handler, mem, spotting)


@pytest.fixture(autouse=True)
def _clean_schedule():
    schedule._reset_for_tests()
    yield
    schedule._reset_for_tests()


def _announce(c, fake, **extra):
    return c.post("/api/v1/llm/endpoint",
                  json={"url": fake.url, "key": "k", "model_id": "qwen3.5-4b-q4km",
                        "model_sha256": SHA, **extra})


def _conductor_state(S, doc):
    return S.extraction_status(doc)["documents"][0]["conductor"]


def _until(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    return pred()


def test_the_route_carries_role_and_defer_and_validates_them(mem, fake):
    c = _client()
    r = _announce(c, fake, defer="on battery", role="interactive")
    assert r.status_code == 200, r.text
    assert r.json()["paused"] == "on battery" and r.json()["role"] == "interactive"
    assert schedule.deferred() == "on battery"
    assert _announce(c, fake, role="overnight").status_code == 400
    assert _announce(c, fake, defer=5).status_code == 400
    assert _announce(c, fake, defer="").status_code == 400
    # A re-announce without the fields (an older shell) means "no reason to wait".
    assert _announce(c, fake).json()["paused"] is None
    # Withdrawing the model clears the policy with it.
    _announce(c, fake, defer="memory pressure", role="batch")
    assert c.delete("/api/v1/llm/endpoint").status_code == 200
    assert schedule.snapshot() == {"paused": None, "role": "interactive"}
    # The jobs route reports it.
    _announce(c, fake, defer="on battery")
    assert c.get("/api/v1/conductor/jobs").json()["schedule"]["paused"] == "on battery"


def test_on_battery_the_model_pass_waits_but_ingest_and_extraction_do_not(spotting, fake):
    """THE TRACK C GATE. Unplugged: the document is ingested, searchable and its spotter
    proposals filed; the model pass is `deferred` with the reason and asks the model NOTHING.
    Plugged back in: the pass runs and files its quoted proposals.

    DELIBERATE-BREAK (applied, failed, restored): deleting the `schedule.wait_until_allowed(...)`
    call from `jobs.document_pass` let the model pass run on battery — `fake.requests` was
    non-empty and the state went straight to `done`."""
    c = _client()
    assert _announce(c, fake, defer="on battery").status_code == 200
    t0 = time.monotonic()
    out = spotting.ingest_document("b.md", BOARD, source="b.md")
    assert out["extraction"] == {"status": "queued"}
    assert time.monotonic() - t0 < 10, "ingest never waits on the model"
    st = _until(lambda: (lambda s: s if s["state"] == "deferred" else None)(
        _conductor_state(spotting, "b.md")))
    assert st and st["state"] == "deferred" and st["reason"] == "paused: on battery", st
    doc = spotting.extraction_status("b.md")["documents"][0]
    assert doc["state"] == "done" and doc["proposals"] >= 2      # the spotter's, filed
    assert spotting.search("Chief Financial Officer", 3)["passages"], "searchable while deferred"
    assert fake.requests == [], "nothing asked of the model on battery"
    assert not _model_rows(spotting, status=None)

    assert _announce(c, fake, defer=None).status_code == 200      # plugged in
    assert spotting.wait_for_extraction(30)
    assert _conductor_state(spotting, "b.md")["state"] == "done"
    assert fake.requests and _model_rows(spotting)


def test_a_deferred_pass_whose_model_goes_away_ends_as_model_off(spotting, fake):
    c = _client()
    _announce(c, fake, defer="memory pressure")
    spotting.ingest_document("b.md", BOARD, source="b.md")
    assert _until(lambda: _conductor_state(spotting, "b.md")["state"] == "deferred")
    c.delete("/api/v1/llm/endpoint")
    assert spotting.wait_for_extraction(30)
    st = _conductor_state(spotting, "b.md")
    assert st["state"] == "skipped" and st["reason"] == "local model off", st
    assert fake.requests == []


def test_schema_jobs_wait_queued_and_then_run(mem, fake):
    fake.handlers["schema_design"] = lambda body: {"types": [], "relationships": []}
    c = _client()
    _announce(c, fake, defer="the Mac is running hot")
    r = c.post("/api/v1/conductor/schema", json={"mode": "design"})
    assert r.status_code == 202, r.text
    jid = r.json()["job_id"]
    time.sleep(0.3)
    job = c.get(f"/api/v1/conductor/jobs?job_id={jid}").json()
    assert job["job"]["state"] == "queued" and job["schedule"]["paused"] == "the Mac is running hot"
    assert fake.requests == []
    _announce(c, fake)
    assert CJ.wait_idle(30)
    assert c.get(f"/api/v1/conductor/jobs?job_id={jid}").json()["job"]["state"] in ("done", "failed")


def test_a_batch_endpoint_is_never_asked_an_interactive_answer(mem, fake):
    """DELIBERATE-BREAK (applied, failed, restored): removing the `interactive_ok()` check from
    `answer` sent the question to the overnight model (fake.requests grew)."""
    c = _client()
    mem.ingest_document("b.md", BOARD, source="b.md")
    _announce(c, fake, role="batch")
    from canongraph import server as S
    from canongraph.conductor.answer import answer
    a = answer("Who is the CFO?", 3, search_fn=lambda q, k: S.search(q, k))
    assert a["answer"] is None and "overnight model" in a["reason"]
    assert a["passages"], "Ask still shows the passages"
    assert fake.requests == []


def test_wait_until_allowed_tells_once_and_wakes_on_change():
    schedule.set_state(None, "on battery")
    told = []
    result = {}
    t = threading.Thread(target=lambda: result.setdefault(
        "ok", schedule.wait_until_allowed(on_wait=told.append, poll=0.05)))
    t.start()
    time.sleep(0.2)
    assert told == ["on battery"] and t.is_alive()
    schedule.set_state(None, None)
    t.join(2)
    assert result == {"ok": True}
    schedule.set_state(None, "on battery")
    assert schedule.wait_until_allowed(timeout=0.1, poll=0.02) is False
    assert schedule.wait_until_allowed(still_wanted=lambda: False, poll=0.02) is False
