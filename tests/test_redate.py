"""cg53 redate: documents indexed under the OLD date resolver (a file stamp, a template's 2013) are
re-dated from their stored text; reversible, idempotent, a person's correction survives.
Fictional documents only."""
import json

import pytest
from starlette.testclient import TestClient

from canongraph.docdates import fold as F, parse as P, redate as RD, resolve as R

TPL = {"created": "2013-12-23T10:00:00Z", "modified": "2013-12-23T10:00:00Z"}


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as Pr
    import canongraph.server as Srv
    Pr.create_profile("rd", topology_src="canongraph/topologies/universal.yaml")
    Pr.set_active_profile("rd")
    Srv._reset_backend()
    yield Srv
    Srv._reset_backend()


def _old_style(S, doc_id, source, meta, text_unused=None):
    """Record what the OLD resolver decided: the file stamp alone."""
    stamp = P.from_iso_timestamp(meta["created"])
    date = {**P.public(stamp), "basis": "metadata_created", "evidence": meta["created"],
            "resolver": "docdates/1"}
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "document_dated", "actor": "resolver", "source": source,
                          "payload": {"doc_id": doc_id, "actor": "resolver", "date": date,
                                      "meta": meta, "fiscal_year": None}}])
        s.apply_incremental(floor=S._demote_floor())


def _build(S):
    S.ingest_document("a.md", "Orchard Fleet Review\nJune 2026\n\nThe Orchard fleet grew.",
                      source="orchard-review.docx")
    S.ingest_document("b.md", "Meadow plan.\nNothing here carries a date.", source="meadow.docx")
    S.ingest_document("c.md", "Quarry notes\n\nbody\nLast updated: 12 March 2024\n",
                      source="quarry.docx")
    _old_style(S, "a.md", "orchard-review.docx", TPL)
    _old_style(S, "b.md", "meadow.docx", {"created": "2024-05-06T00:00:00Z"})
    _old_style(S, "c.md", "quarry.docx", TPL)


def _lab(S, d):
    return (F.date_of(S._store(), d) or {}).get("label")


def test_old_stamp_dates_become_content_dates(S):
    _build(S)
    assert _lab(S, "a.md") == "2013-12-23" and _lab(S, "c.md") == "2013-12-23"
    rep = RD.run(S)
    assert rep["state"] == "done"
    assert (rep["changed"], rep["unchanged"], rep["still_stamp_only"]) == (2, 1, 1)
    assert _lab(S, "a.md").startswith("2026-06")
    assert _lab(S, "c.md") == "2024-03-12"
    assert _lab(S, "b.md") == "2024-05-06"                      # only a stamp: kept, reported


def test_dry_run_writes_nothing_and_second_run_appends_nothing(S):
    _build(S)
    head = S._store().head_event_id()
    rep = RD.run(S, dry_run=True)
    assert rep["changed"] == 2 and rep["state"] == "dry_run"
    assert S._store().head_event_id() == head and _lab(S, "a.md") == "2013-12-23"
    RD.run(S)
    head = S._store().head_event_id()
    again = RD.run(S)
    assert again["state"] == "nothing_to_do" and again["changed"] == 0
    assert S._store().head_event_id() == head


def test_undo_restores_the_old_dates_and_a_replay_agrees(S):
    _build(S)
    rep = RD.run(S)
    assert [r["run_id"] for r in RD.runs(S)] == [rep["run_id"]]
    assert RD.undo(S)["state"] == "undone"
    assert _lab(S, "a.md") == "2013-12-23" and not RD.runs(S)
    assert RD.undo(S)["state"] == "nothing_to_undo"
    RD.run(S)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    assert _lab(S, "a.md").startswith("2026-06")


def test_a_persons_correction_survives_a_redate(S):
    _build(S)
    c = TestClient(S.build_rest_app())
    assert c.post("/v1/documents/a.md/date", json={"date": "Feb 2021"}).status_code == 200
    rep = RD.run(S)
    assert rep["kept_correction"] == 1
    d = F.date_of(S._store(), "a.md")
    assert d["basis"] == "user" and d["label"] == "2021-02"
    assert d["automatic"]["display"] and "2013" not in d["automatic"]["display"]


def test_rest_route_redates_and_is_a_gated_write(S, monkeypatch):
    _build(S)
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/documents/redate", json={"dry_run": True})
    assert r.status_code == 200 and r.json()["changed"] == 2
    r = c.post("/v1/documents/redate", json={})
    assert r.json()["state"] == "done" and _lab(S, "c.md") == "2024-03-12"
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/v1/documents/redate", json={}).status_code == 403


def test_cli_redate_lists_and_undoes(S, capsys):
    from canongraph import cli
    _build(S)
    for argv in (["redate", "--dry-run", "--json"], ["redate", "--json"], ["redate", "--list"],
                 ["redate", "--undo"]):
        try:
            cli.main(argv)
        except SystemExit:
            pass
    out = capsys.readouterr().out
    assert '"dry_run": true' in out and '"state": "done"' in out and '"state": "undone"' in out
    assert _lab(S, "a.md") == "2013-12-23"


def test_a_memory_opened_after_the_rules_improved_re_dates_itself(S):
    """No button to find: the open-time pass re-dates. Break: drop the redate step from
    _quiet_migration -> the template's 2013 stays."""
    _build(S)
    S._QUIET_STARTED.clear()
    t = S.start_quiet_migration()
    t.join(60)
    assert _lab(S, "c.md") == "2024-03-12"
    assert S._quiet_migration()["redated"] == 0                  # idempotent
