"""cg377: a transcription picked up again after a restart saved through no engine at all and failed with
"could not add the transcript". The worker now falls back to the engine module."""
from canongraph.calls import jobs


def test_a_worker_started_without_a_handle_still_has_an_engine(monkeypatch):
    import canongraph.server as server
    monkeypatch.setattr(jobs, "_S", None)
    assert jobs._engine() is server
    assert hasattr(jobs._engine(), "_resolved") and hasattr(jobs._engine(), "ingest_own_file")


def test_a_handle_given_by_a_caller_is_kept(monkeypatch):
    marker = object()
    monkeypatch.setattr(jobs, "_S", marker)
    assert jobs._engine() is marker
