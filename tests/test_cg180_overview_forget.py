"""cg180 item 6 — a pending AI-app proposal may quote a document and names none, so a redaction, a
purge or a restore drops every proposal the person has not answered. Invented data."""
import os

from canongraph import forgetting
from canongraph.overview import factsheet as F, personal as PS
import canongraph.server as S
from tests.test_cg169_forget import _left, _one_doc, _plant
from tests.test_prune_commit import _setup, _teardown, _seed_old_company, _make_hard_eligible

WORD = "Quillfeather"


def _propose(s):
    pend = PS.propose(S, "Claude Desktop", f"Add a note: {WORD} owes three invoices",
                      {"type": "add_block", "tab_id": "glance",
                       "block": {"kind": "note", "text": f"{WORD} owes three invoices"}})
    done = PS.propose(S, "Claude Desktop", "Rename the tab",
                      {"type": "rename_tab", "tab_id": "glance", "title": "Start"})
    assert PS.answer_proposal(S, done, True)
    assert [p["pid"] for p in PS.proposals(s)] == [pend]
    return pend, done


def _pending(s):
    return [p["pid"] for p in PS.proposals(s)]


def _on_disk(dd):
    return _left(dd, WORD)


def test_a_redaction_drops_pending_proposals_and_keeps_the_approved_change(monkeypatch):
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        _propose(s)
        assert _on_disk(dd)
        S.redact(did)
        assert _pending(s) == []
        assert _on_disk(dd) == [], "a pending proposal's words are still on disk"
        assert any(p.get("ops") and p["ops"][0].get("title") == "Start" for p in F.payloads(s, "layout"))
    finally:
        _teardown(d)


def test_a_purge_drops_pending_proposals(monkeypatch):
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        _propose(s)
        prov = next((ev["payload"] or {}).get("_prov") or {} for ev in s.read_events()
                    if ev["kind"] == "document" and did in str(ev["payload"]))
        res = S.purge(**{k: v for k, v in prov.items()
                         if k in ("actor", "source_doc_id", "schema_version")}, confirm=True)
        assert res.get("purged_events", 0) >= 1
        assert _pending(s) == [] and _on_disk(dd) == []
    finally:
        _teardown(d)


def test_a_cli_redaction_drops_pending_proposals(monkeypatch):
    from canongraph import cli
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        _propose(s)
        assert cli.main(["redact", did]) == 0
        assert _on_disk(dd) == []
        assert _pending(S._store()) == []
    finally:
        _teardown(d)


def test_a_cli_restore_drops_pending_proposals(monkeypatch):
    from canongraph import cli
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    monkeypatch.delenv("CG_SYNC_KEY", raising=False)
    try:
        from canongraph import prune as P
        _seed_old_company()
        S.prune()
        _make_hard_eligible()
        archive = S.prune_commit()["archive"]
        s = S._store()
        _propose(s)
        assert cli.main(["prune", "restore", archive]) == 0
        assert _pending(s) == []
        assert _on_disk(os.path.dirname(os.path.abspath(s.db_path))) == []
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        _teardown(d)
