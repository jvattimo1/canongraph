"""cg291 item 3 - a call in no project waits for its project before a model writes it, when at least one
project on this Mac is set to "no model". Every name is invented (plants and trees); the provider is a
fake one that records each prompt: nothing is sent anywhere."""
import threading

import pytest

from canongraph.calls import calllist, importer, jobs, sorting, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg279_summaries_on import LINES, HB, RF, LO, CALL_DAY, agree, auto, fake, invented_call, settle  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)


def _no_model(Sx, project, on=True):
    with Sx._bind_profile(project):
        summary.save_memory_settings(Sx, no_model=on)


def _restart():
    """A restart, or the AI app's own engine: none of the in-memory records of this process."""
    summary._GAVE_UP.clear()
    summary._KNOWN.clear()
    summary._WRITING.clear()
    summary._INFLIGHT.clear()
    summary._DAY.clear()


def _other(Sx):
    return next(n for n in ("tidewater", "copperline") if n != Sx._active_name())


@pytest.fixture()
def waiting(Sx, auto):
    """A model chosen and agreed to; the other project keeps its calls on this Mac."""
    agree()
    _no_model(Sx, _other(Sx))
    return auto


def test_the_one_gate_says_why_and_says_it_in_one_line(Sx, waiting):
    pl = summary.plan(Sx, unfiled=True)
    assert pl["will_send"] is False and pl["code"] == "waits-for-project"
    assert pl["note"] == ("A model will write this summary when you file the call "
                          "(one of your projects keeps its calls on this Mac).")
    assert summary.plan(Sx)["will_send"] is True                      # a filed call of the open project: unchanged
    assert summary.plan(Sx, unfiled=True, click=True)["will_send"] is True


def test_with_no_project_set_to_no_model_nothing_changes(Sx, auto):
    agree()
    assert summary.plan(Sx, unfiled=True)["will_send"] is True
    invented_call()
    settle()
    assert len(auto.prompts) == 1                                     # automatic at once, as before


def test_a_project_that_goes_back_to_a_model_lifts_the_wait(Sx, waiting):
    assert summary.plan(Sx, unfiled=True)["will_send"] is False
    _no_model(Sx, _other(Sx), False)
    assert summary.plan(Sx, unfiled=True)["will_send"] is True


def test_the_wait_does_not_hide_why_no_model_is_chosen(Sx, auto):
    # nothing agreed: the reason stays "needs-choice", not the wait
    _no_model(Sx, _other(Sx))
    assert summary.plan(Sx, unfiled=True)["code"] == "needs-choice"


# ── no send before filing, on every automatic path ───────────────────────────────────────────

def test_an_import_sends_nothing_and_shows_the_built_in_summary_with_the_line(Sx, waiting):
    cid = invented_call(title="Alder markup")["id"]
    settle()
    assert waiting.prompts == []
    view = calllist.view_unfiled(Sx, cid)
    assert view["note"] == summary.WAITS_LINE and view["kind"] == "rules"


def test_an_ai_apps_import_sends_nothing(Sx, waiting):
    out = Sx.call_import(title="Birch markup", source={"platform": "Larch Meet"}, started=CALL_DAY + "T10:00:00Z",
                         segments=[{"speaker": who, "start_s": s, "text": t} for s, who, t in LINES])
    assert out.get("added"), out
    settle()
    assert waiting.prompts == []


def test_the_end_of_a_recording_sends_nothing(Sx, waiting):
    cid = invented_call(title="Cedar markup")["id"]
    summary.after_unfiled_recording(Sx, cid)                          # what a finished recording calls
    settle()
    assert waiting.prompts == []


def test_the_catch_up_sends_nothing(Sx, waiting):
    invented_call(title="Fir markup")
    for _ in range(3):
        out = summary.catchup_once(Sx)
        assert out["did"] is None
    settle()
    assert waiting.prompts == []
    assert summary.queue_state(Sx)["waiting"] == 0                    # and does not claim to be waiting for a model


def test_a_second_engine_and_a_restart_send_nothing(Sx, waiting):
    cid = invented_call(title="Larch markup")["id"]
    _restart()                                                        # another engine / a restart: no memory
    assert summary.auto_write(Sx, "@" + cid, None, cid) == "blocked"
    assert summary.unfiled_on() is False
    summary.after_unfiled_recording(Sx, cid)
    assert summary.catchup_once(Sx)["did"] is None
    settle()
    assert waiting.prompts == []


# ── the person's own click, and filing ───────────────────────────────────────────────────────

def test_the_persons_own_write_summary_on_an_unfiled_call_writes_at_once(Sx, waiting):
    cid = invented_call(title="Maple markup")["id"]
    w = summary.writer_view(Sx, None, True)
    assert w["will_send"] is True and w["waits"] is True and w["note"] == summary.WAITS_LINE   # the button is there
    got = summary.generate_unfiled(Sx, cid)                           # their click
    assert got["engine"] not in (None, "rules") and len(waiting.prompts) == 1


def test_filed_into_a_project_that_allows_a_model_it_is_sent_once(Sx, waiting):
    cid = invented_call(title="Willow markup")["id"]
    settle()
    assert waiting.prompts == []
    out = sorting.file(Sx, cid, [Sx._active_name()])
    settle()
    assert out["results"][0]["ok"]
    assert len(waiting.prompts) == 1
    for _ in range(2):
        summary.auto_write(Sx, out["results"][0]["doc_id"])           # nothing is sent twice
    settle()
    assert len(waiting.prompts) == 1


def test_filed_into_a_no_model_project_nothing_is_ever_sent(Sx, waiting):
    cid = invented_call(title="Rowan markup")["id"]
    out = sorting.file(Sx, cid, [_other(Sx)])
    settle()
    assert out["results"][0]["ok"]
    _restart()
    for _ in range(2):
        summary.catchup_once(Sx)
    settle()
    assert waiting.prompts == []


# ── cg292 review: a project not opened since the upgrade, whose old record says "off" ───────────

def test_a_project_never_opened_since_the_upgrade_whose_record_says_off_counts_as_no_model(Sx, auto):
    """Its settings file says nothing about `no_model` (written before cg279); its own record holds the
    person's "off". When opened it reads as no model (cg279 migration), so it must count here too,
    without being opened."""
    agree()
    other = _other(Sx)
    with Sx._bind_profile(other):
        from canongraph import consent
        consent.record_change(Sx, "call_summary", False, True, "app")
        consent.record_change(Sx, "call_summary", True, False, "app")     # turned off before the upgrade
        assert summary.memory_settings(Sx)["no_model"] is True             # what it says when it is open
    from canongraph.profile import resolve_read_profile
    from pathlib import Path
    f = Path(resolve_read_profile(other).data_dir) / "call-summary-settings.json"
    if f.exists():
        f.unlink()                                                         # no file of cg279 or later
    assert summary.any_project_no_model(Sx) is True
    assert summary.plan(Sx, unfiled=True)["code"] == "waits-for-project"
    invented_call(title="Hazel markup")
    settle()
    assert auto.prompts == []
