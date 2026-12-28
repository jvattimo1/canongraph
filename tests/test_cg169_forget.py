"""cg169 item 4 - a restore from the command line and a purge leave nothing of the earlier state
on disk, and a running engine notices a restore made by another process. Invented data."""
import json
import os

from tests.test_prune_commit import (_setup, _teardown, _seed_old_company, _make_hard_eligible)
import canongraph.server as S
from canongraph import forgetting, prune as P


def _plant(dd, word="OldCo"):
    d = os.path.join(dd, "derived")
    os.makedirs(os.path.join(d, "lastgood"), exist_ok=True)
    for rel in ("conflicts_index.json", "briefing.json", os.path.join("lastgood", "documents-x.json")):
        with open(os.path.join(d, rel), "w") as fh:
            json.dump({"says": word}, fh)
    with open(os.path.join(d, "briefing_seen.json"), "w") as fh:
        json.dump({"line": "2026-01-01"}, fh)
    return d


def _left(d, word="OldCo"):
    out = []
    for root, _ds, fs in os.walk(d):
        for f in fs:
            if f == forgetting.MARKER:
                continue
            with open(os.path.join(root, f), "rb") as fh:
                if word.encode() in fh.read():
                    out.append(f)
    return out


def test_a_cli_restore_forgets_saved_state_and_a_running_engine_notices(monkeypatch):
    from canongraph import cli
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    monkeypatch.delenv("CG_SYNC_KEY", raising=False)
    try:
        _seed_old_company()
        S.prune()
        _make_hard_eligible()
        archive = S.prune_commit()["archive"]
        s = S._store()
        dd = os.path.dirname(os.path.abspath(s.db_path))
        der = _plant(dd)
        s.__dict__["_briefing_view"] = {"says": "OldCo"}
        forgetting.notice(S, s)                       # the engine's first look: records only
        assert "_briefing_view" in s.__dict__
        before = s.log_signature()[2]
        assert cli.main(["prune", "restore", archive]) == 0
        assert _left(der) == []                       # nothing of the earlier state on disk
        assert os.path.exists(os.path.join(der, "briefing_seen.json"))
        assert os.path.exists(os.path.join(der, forgetting.MARKER))
        assert s.log_signature()[2] > before          # counted as a rewrite
        assert forgetting.notice(S, s) is True        # the running engine notices
        assert "_briefing_view" not in s.__dict__
        assert forgetting.notice(S, s) is False       # once
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        _teardown(d)


def test_a_purge_leaves_no_saved_view_conflicts_base_or_cache_answer(monkeypatch):
    d = _setup(monkeypatch, hard=False)
    try:
        S.ingest_document("oldco-notes.md", "OldCo is based in Austin.", source="oldco-notes.md")
        s = S._store()
        dd = os.path.dirname(os.path.abspath(s.db_path))
        der = _plant(dd)
        from canongraph import extract_cache
        c = extract_cache.for_data_dir(dd)
        c.put_many({"k1": {"text": "OldCo is based in Austin."}})
        s.__dict__["_briefing_view"] = {"says": "OldCo"}
        s.__dict__["_conflicts_index"] = ((0,), {"says": "OldCo"})
        did = next(r["doc_id"] for r in s.query("SELECT doc_id FROM document"))
        prov = next((ev["payload"] or {}).get("_prov") or {} for ev in s.read_events()
                    if ev["kind"] == "document" and did in str(ev["payload"]))
        res = S.purge(**{k: v for k, v in prov.items()
                         if k in ("actor", "source_doc_id", "schema_version")}, confirm=True)
        assert res.get("purged_events", 0) >= 1
        assert _left(der) == []
        assert "_briefing_view" not in s.__dict__ and "_conflicts_index" not in s.__dict__
        assert c.get_many(["k1"]) == {}
        assert os.path.exists(os.path.join(der, "briefing_seen.json"))
    finally:
        _teardown(d)


# ── cg169b: the per-document files no rebuild touches ─────────────────────────────────────────

def _plant_doc_files(dd, did, word="OldCo"):
    from canongraph import mirror
    from canongraph.calls import summary
    m = os.path.join(dd, "mirror", mirror.file_name(did))
    os.makedirs(os.path.dirname(m), exist_ok=True)
    with open(m, "w") as fh:
        fh.write(f"# canongraph-mirror/1 doc={did} sha=0\n{word} is based in Austin.\n")
    c = os.path.join(dd, "call-summaries", f"{summary._key(did)}.json")
    os.makedirs(os.path.dirname(c), exist_ok=True)
    with open(c, "w") as fh:
        json.dump({"doc_id": did, "summary": f"{word} is based in Austin."}, fh)
    return m, c


def _one_doc(monkeypatch):
    d = _setup(monkeypatch, hard=False)
    S.ingest_document("oldco-notes.md", "OldCo is based in Austin.", source="oldco-notes.md")
    s = S._store()
    dd = os.path.dirname(os.path.abspath(s.db_path))
    did = next(r["doc_id"] for r in s.query("SELECT doc_id FROM document"))
    return d, s, dd, did


def test_a_purge_removes_the_mirror_file_and_the_call_summary(monkeypatch):
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        m, c = _plant_doc_files(dd, did)
        prov = next((ev["payload"] or {}).get("_prov") or {} for ev in s.read_events()
                    if ev["kind"] == "document" and did in str(ev["payload"]))
        res = S.purge(**{k: v for k, v in prov.items()
                         if k in ("actor", "source_doc_id", "schema_version")}, confirm=True)
        assert res.get("purged_events", 0) >= 1
        assert not os.path.exists(m) and not os.path.exists(c)
    finally:
        _teardown(d)


def test_a_redaction_removes_the_mirror_file_and_the_call_summary(monkeypatch):
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        m, c = _plant_doc_files(dd, did)
        S.redact(did)
        assert not os.path.exists(m) and not os.path.exists(c)
    finally:
        _teardown(d)


def test_a_cli_redaction_forgets_saved_state_and_leaves_the_marker(monkeypatch):
    from canongraph import cli
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        der = _plant(dd)
        m, c = _plant_doc_files(dd, did)
        s.__dict__["_briefing_view"] = {"says": "OldCo"}
        forgetting.notice(S, s)                       # the engine's first look: records only
        assert cli.main(["redact", did]) == 0
        assert _left(der) == []
        assert not os.path.exists(m) and not os.path.exists(c)
        assert forgetting.notice(S, s) is True        # the running engine notices
        assert "_briefing_view" not in s.__dict__
    finally:
        _teardown(d)


def test_a_view_built_before_the_engines_first_look_is_still_dropped(monkeypatch):
    # cg169b: at launch the Briefing view is built in memory before anything reads it; a CLI
    # redaction after that must still make the engine drop it (the first look used to only record)
    from canongraph import cli
    d, s, dd, did = _one_doc(monkeypatch)
    try:
        s.__dict__["_briefing_view"] = {"says": "OldCo"}     # built, never read through `saved`
        assert cli.main(["redact", did]) == 0
        assert forgetting.notice(S, s) is True
        assert "_briefing_view" not in s.__dict__
    finally:
        _teardown(d)


def test_noticing_another_process_forgot_also_drops_the_remembered_claims():
    """Merged with cg168: the conflicts build keeps each document's claims in memory. When another
    process redacts or restores, a running engine must drop those with its other copies."""
    from canongraph import forgetting

    class _S:                                    # a store-shaped object is enough here
        pass
    s = _S()
    s.__dict__["_conflicts_index"] = ((1, 1, 0), {"conflicts": []})
    s.__dict__["_claims_cache"] = {"fp": "x", "docs": {"larch.md": ["claim"]}}
    forgetting._drop_memory(None, s)
    assert "_conflicts_index" not in s.__dict__ and "_claims_cache" not in s.__dict__
