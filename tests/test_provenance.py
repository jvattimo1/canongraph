"""Plan B2 end-to-end: the server ingest path stamps actor + schema_version provenance,
callers may override actor, and `canongraph show` surfaces it ("why do you believe this")."""
import contextlib
import io
import shutil
import tempfile

import pytest

import canongraph.server as S


@pytest.fixture()
def embedded(monkeypatch):
    """Drive the embedded backend (SqliteLogStore + KuzuGraphStore, zero external services)
    through the server module, resetting the process-wide singleton before and after."""
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    try:
        yield d
    finally:
        _close_backend()
        shutil.rmtree(d, ignore_errors=True)


def _close_backend():
    """Close + drop the process-wide backend singleton (idempotent). Closing the embedded
    Kùzu store releases its file lock so a subsequent open (e.g. the CLI on the same data_dir)
    doesn't collide."""
    if S._BACKEND is not None:
        log, graph = S._BACKEND
        for c in (log, graph):
            with contextlib.suppress(Exception):
                c.close()
    S._reset_backend()


def _prov_for(entity_type, name):
    key = S._store().derive_key(entity_type, {"name": name})
    return S._store().entity_provenance(entity_type, key)


def test_ingest_defaults_actor_assistant_and_stamps_schema_version(embedded):
    from canongraph.topology import schema_fingerprint

    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "NYC"}}, "source": "memo"}])

    prov = _prov_for("company", "Acme")
    assert len(prov) == 1
    assert prov[0]["actor"] == "assistant"                 # default: facts written by Claude
    assert prov[0]["source"] == "memo"
    assert prov[0]["schema_version"] == schema_fingerprint(S._topo())


def test_ingest_caller_may_override_actor(embedded):
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
         "payload": {"properties": {"name": "Beta"}}, "actor": "user"}])
    prov = _prov_for("company", "Beta")
    assert prov[0]["actor"] == "user"
    assert prov[0]["schema_version"] is not None


def test_ingest_document_records_assistant_provenance(embedded):
    S.ingest_document("d1", "Acme is a strong company.", source="memo")
    ev = [e for e in S._store().read_events()
          if e["kind"] == "document" and e["payload"].get("doc_id") == "d1"][0]
    assert ev["payload"]["_prov"]["actor"] == "assistant"


def test_show_displays_provenance(embedded, monkeypatch):
    import canongraph.cli as C

    # Route the CLI at the SAME embedded profile the server fixture built (ad-hoc env target).
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}, "source": "memo"}])
    _close_backend()   # release the Kùzu file lock so the CLI can open the same data_dir

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(["show", "Acme"])
    out = buf.getvalue()
    assert code == 0
    assert "Provenance:" in out
    assert "assistant" in out
    assert "memo" in out


def test_show_legacy_fact_none_recorded(embedded):
    import canongraph.cli as C

    # A legacy fact: appended straight to the log with NO provenance fields (no actor/source).
    S._store().append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Legacy",
         "payload": {"properties": {"name": "Legacy"}}}])
    S._store().replay()
    _close_backend()   # release the Kùzu file lock so the CLI can open the same data_dir

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(["show", "Legacy"])
    out = buf.getvalue()
    assert code == 0
    assert "Provenance:" in out
    assert "(none recorded)" in out
