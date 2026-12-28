"""28 Dec 2026 - a document's mirror file needs its date, not the whole project's "older" badges.

The badges read every document's mentions, and each landed document changes what they are computed
from, so every import (and every workbook the re-read pass reads again) worked them all out again."""
from canongraph import mirror
from canongraph.docdates import service, staleness
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (a project with its own folder)


def test_a_landed_document_is_mirrored_without_working_out_every_badge(S, tmp_path, monkeypatch):
    S.ingest_document("larch-plan.md", "Larch plan\n15 March 2024\nThe first draft.")
    S.ingest_document("alder-plan.md", "Alder plan\n2 June 2025\nThe second draft.")
    store, data_dir = S._store(), S._resolved().data_dir
    mirror.sync(store, S._asset_store(), data_dir)
    calls = []
    real = staleness.badges
    monkeypatch.setattr(staleness, "badges", lambda *a, **k: calls.append(1) or real(*a, **k))

    S.ingest_document("rowan-plan.md", "Rowan plan\n9 May 2026\nThe third draft.")

    assert calls == []
    # the date in the mirror is the date in force, exactly as the full annotation gives it
    d = {"doc_id": "rowan-plan.md"}
    service.annotate_document(S._store(), d)
    want = d["as_of"].get("date") or d["as_of"].get("label")
    assert want
    assert mirror._as_of(S._store(), "rowan-plan.md") == want
    assert mirror._as_of(S._store(), "no-such.md") is None
