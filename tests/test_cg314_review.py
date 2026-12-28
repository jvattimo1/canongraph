"""cg314 — independent review of cg313 ("Change this page" on, its own agreement, the page's read in the
prompt). Each test failed on the branch before the fix it names. Fake callers only: no model, no network.
Invented names only (Oak, Birch, Sorrel)."""
import time

import pytest

from canongraph import consent
from canongraph.overview import factsheet as F, request as RQ, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, fake  # noqa: F401
from tests.test_cg309_overview_request import HIDE, Model, good, ready, sent_events, waiting  # noqa: F401
from tests.test_cg313_change_on import _poll, _settle, unagreed  # noqa: F401


@pytest.fixture(autouse=True)
def _default_on(monkeypatch):
    monkeypatch.delenv("CG_OVERVIEW_CHANGE", raising=False)
    yield
    with RQ._LOCK:
        for k in [k for k in RQ._JOBS if k.startswith("tok-oak-")]:
            RQ._JOBS.pop(k, None)


def _rows():
    return consent._mac_rows(consent.CONSENT, RQ.AGREEMENT)


# ── R1: a token is bound to the project that made it, on BOTH steps ───────────────────────

def test_another_projects_token_tells_nothing_on_the_first_step(ready):
    S = ready  # noqa: F811
    other = object()                                  # another project's store, still alive
    with RQ._LOCK:
        RQ._JOBS["tok-oak-1"] = {"key": id(other), "state": "done", "at": time.monotonic(),
                                 "proposal": {"id": "p-birch", "summary": "Hide the Birch tab", "ops": 1}}
    c = _client(S)
    r = c.post("/v1/overview/change", json={"request": "Hide it", "token": "tok-oak-1"})
    assert "p-birch" not in r.text and "Birch" not in r.text
    assert r.status_code == 400 and r.json()["error"] == RQ.UNKNOWN
    assert _poll(c, "tok-oak-1").status_code == 404


# ── R2: the worker thread is pinned to the project that asked (never opens or writes another) ──

def test_the_worker_thread_is_pinned_to_the_project_that_asked(ready, monkeypatch):
    S = ready  # noqa: F811
    seen = []
    base = Model(good(HIDE))

    def caller(prompt, model, budget):
        seen.append(F.job_store())
        return base(prompt, model, budget)

    monkeypatch.setattr(F, "CALLER", caller)
    store = F.store_of(S)
    c = _client(S)
    assert c.post("/v1/overview/change", json={"request": "Hide the Larch notes tab", "token": "tok-oak-2"}).status_code == 200
    assert _settle(c, "tok-oak-2")["state"] == "done"
    assert len(seen) == 1 and seen[0] is store        # the send ran inside F.job(store, ...), pinned to it
    assert len(waiting(S)) == 1


def test_a_switch_before_the_worker_starts_sends_nothing_and_attaches_nothing(ready, monkeypatch):
    S = ready  # noqa: F811
    m = Model(good(HIDE))
    monkeypatch.setattr(F, "CALLER", m)
    real_gone = F.gone
    switched = {"on": False}
    monkeypatch.setattr(F, "gone", lambda S_, s: switched["on"] or real_gone(S_, s))

    class Late:                                        # the thread runs only after the project "switched"
        def __init__(self, target, args, **kw):
            self.target, self.args = target, args

        def start(self):
            switched["on"] = True
            self.target(*self.args)

    monkeypatch.setattr(RQ.threading, "Thread", Late)
    out = RQ.start(S, "Hide the Larch notes tab", "tok-oak-3")
    assert out["state"] == "waiting"
    assert m.prompts == [] and sent_events(S) == []
    with RQ._LOCK:
        assert RQ._JOBS["tok-oak-3"]["state"] in ("cancelled", "refused")


# ── R3: CG_OVERVIEW_CHANGE=0 turns off every route, the agreement included ───────────────

def test_the_off_switch_records_no_agreement_and_answers_no_token(unagreed, monkeypatch):
    S = unagreed  # noqa: F811
    monkeypatch.setenv("CG_OVERVIEW_CHANGE", "0")
    c = _client(S)
    v = consent.disclosure_version(RQ.AGREEMENT, "claude-code")
    r = c.post("/v1/overview/change/agree", json={"version": v})
    assert r.status_code == 400 and "not turned on" in r.json()["error"]
    assert _rows() == []
    with pytest.raises(RQ.Refused):
        RQ.agree(S, v)
    with RQ._LOCK:
        RQ._JOBS["tok-oak-4"] = {"key": id(F.store_of(S)), "state": "done", "at": time.monotonic(),
                                 "proposal": {"id": "p-oak", "summary": "Hide it", "ops": 1}}
    assert _poll(c, "tok-oak-4").status_code == 404
    assert "change_agreement" not in V.read(S, build=False)["header"]


# ── R4: the wording names everything the prompt can carry ───────────────────────────────

_OV = {
    "summary": {"sentences": [{"text": "Sorrel Ltd runs three depots."}]},
    "facts": {"f1": {"id": "f1", "kind": "text", "label": "Owner", "value": "Oak Holdings", "document": "Birch plan.pdf",
                     "where": "p. 4"}},
    "key_documents": [{"name": "Birch plan.pdf", "covers": "Depots · Staff", "why": "most cited"}],
    "people": [{"name": "Rowan Ash", "role": "Finance lead", "organisation": "Sorrel Ltd"}],
    "key_dates": [{"date": "2027-02-01", "label": "Board", "note": "PERSONALNOTE bring the depot list"}],
    "next_steps": [{"text": "CALLSTEP send the lease", "call": "Call with Hazel", "date": "2026-12-01",
                    "where": "00:12:03 · Hazel Elm"}],
    "page": {"tabs": []},
}


def test_the_read_carries_names_calls_and_the_persons_timeline_notes(ready, monkeypatch):
    S = ready  # noqa: F811
    monkeypatch.setattr(V, "read", lambda S_, build=True: _OV)
    text = RQ.content(S)
    for needle in ("Birch plan.pdf", "Depots · Staff", "Rowan Ash", "Finance lead", "PERSONALNOTE",
                   "CALLSTEP", "Call with Hazel", "Hazel Elm"):
        assert needle in text, needle


@pytest.mark.parametrize("pid", ["claude-code", "codex", "local", "command"])
def test_the_disclosure_names_each_kind_of_thing_the_prompt_can_carry(pid):
    t = consent.disclosure_text_for(RQ.AGREEMENT, pid)
    for words in ("the sentence you type", "titles of its tabs and blocks, including ones you typed",
                  "names of the documents and calls", "document names and headings", "people's names and roles",
                  "next steps from your calls", "the dates and notes you put on its timeline",
                  "Parts of the page you have hidden are included",
                  "The text of your own notes and questions is not sent",
                  "Nothing changes on the page until you approve the drafted change"):
        assert words in t, (pid, words)


def test_a_new_wording_has_a_new_version():
    assert consent.DISCLOSURE["overview_request"]["version"] == "overview-request-2"


def test_the_docs_do_not_say_the_persons_own_notes_never_go():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ("legal/NETWORK_INVENTORY.md", "AGENTS.md"):
        doc = (root / name).read_text(encoding="utf-8")
        part = doc.split('"Change this page"', 1)[1][:2600]
        assert "next steps from" in part and "timeline" in part and "hidden" in part, name
        assert "never the person's own notes or questions" not in part
        assert "never a document's text or the person's own notes or questions" not in part
