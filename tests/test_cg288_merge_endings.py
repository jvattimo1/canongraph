"""cg288 - where "write it again" (cg281) meets the automatic summaries (cg279): an answer that says another
writer holds the transcript, or that nothing was stored, is never reported as written."""
from canongraph.calls import rest
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)


def test_another_writer_holding_the_transcript_is_not_written():
    got = rest._ended({"engine": "rules", "stored": False, "running": True, "note": None})
    assert got["ok"] is False and got["error"] == rest.ALREADY_WRITING


def test_nothing_stored_is_not_written_and_says_why():
    got = rest._ended({"engine": "rules", "stored": False, "note": "Choose who writes summaries."})
    assert got == {"ok": False, "error": "Choose who writes summaries.", "at": got["at"]}
    assert rest._ended({"engine": "rules", "stored": False})["error"] == rest.NOT_WRITTEN


def test_a_stored_summary_is_written_with_its_note():
    got = rest._ended({"engine": "rules", "stored": True, "note": "The model could not be reached."})
    assert got["ok"] is True and got["engine"] == "rules" and got["note"]
