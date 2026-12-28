"""CLI + MCP surface for alias/merge (Item 10 write-path), driven end-to-end on the embedded
backend (SQLite + Kùzu, no external services)."""
import contextlib
import io
import shutil
import tempfile

import pytest


def _run(cli_module, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli_module.main(argv)
    return code, buf.getvalue()


def _run_err(cli_module, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli_module.main(argv)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture()
def embedded(monkeypatch):
    """An isolated embedded profile: fresh CANONGRAPH_HOME + CG_DATA_DIR pinned to the embedded
    backend + buyout-pe topology, server singletons reset before and after."""
    import canongraph.server as S
    home = tempfile.mkdtemp(prefix="cg-mm-home-")
    data = tempfile.mkdtemp(prefix="cg-mm-data-")
    monkeypatch.setenv("CANONGRAPH_HOME", home)
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", data)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    try:
        yield S
    finally:
        with contextlib.suppress(Exception):
            log, graph = S._backend()
            log.close()
            graph.close()
        S._reset_backend()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(data, ignore_errors=True)


def test_cli_merge_end_to_end(embedded, monkeypatch):
    import canongraph.cli as C
    S = embedded
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
         "payload": {"properties": {"name": "Acme Corp"}}}])
    S._reset_backend()   # the CLI opens its own backend against the same data dir

    code, out = _run(C, ["merge", "Acme Corp", "Acme", "--type", "company"])
    assert code == 0
    assert "merged 'Acme' into 'Acme Corp'" in out
    assert "2 -> 1" in out   # one company entity removed

    # After the merge the loser key resolves to the winner in a fresh backend.
    S._reset_backend()
    hit = S.resolve("Acme", "company")
    winner = S.resolve("Acme Corp", "company")
    assert hit["entity_id"] == winner["entity_id"]


def test_cli_alias_end_to_end(embedded):
    import canongraph.cli as C
    S = embedded
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
               "payload": {"properties": {"name": "Acme Corp"}}}])
    S._reset_backend()

    code, out = _run(C, ["alias", "Acme Corp", "Acme", "--type", "company"])
    assert code == 0
    assert "aliased 'Acme' -> 'Acme Corp'" in out

    S._reset_backend()
    assert S.resolve("Acme", "company")["entity_id"] == \
        S.resolve("Acme Corp", "company")["entity_id"]


def test_cli_merge_requires_type_when_ambiguous(embedded):
    import canongraph.cli as C
    S = embedded
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
               "payload": {"properties": {"name": "Acme"}}}])
    S._reset_backend()
    # buyout-pe declares >1 entity type, so --type is required.
    code, out = _run(C, ["merge", "Acme Corp", "Acme"])
    assert code == 2   # ProfileError -> clean exit 2


def test_mcp_merge_tool(embedded):
    S = embedded
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
         "payload": {"properties": {"name": "Acme Corp"}}}])
    res = S.merge("company", "Acme Corp", "Acme")
    assert res["winner_id"] == S.resolve("Acme Corp", "company")["entity_id"]
    # Loser folded away: exactly one company entity remains and the loser key resolves to it.
    comps = [e for e in S._store().current_entities() if e["entity_type"] == "company"]
    assert len(comps) == 1
    assert S.resolve("Acme", "company")["entity_id"] == res["winner_id"]


def test_mcp_alias_tool(embedded):
    S = embedded
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
               "payload": {"properties": {"name": "Acme Corp"}}}])
    res = S.alias("company", "Acme Corp", "Acme")
    assert res["canonical_id"] == S.resolve("Acme Corp", "company")["entity_id"]
    assert S.resolve("Acme", "company")["entity_id"] == res["canonical_id"]


def test_mcp_alias_refuses_key_owning_own_entity(embedded):
    """Aliasing a key that already has its OWN materialized entity is refused (would leave the
    entity a live zombie while replay redirects new ingests to the canonical). Use merge instead."""
    S = embedded
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
         "payload": {"properties": {"name": "Acme Corp"}}}])
    acme = S.resolve("Acme", "company")["entity_id"]
    corp = S.resolve("Acme Corp", "company")["entity_id"]
    assert acme != corp

    res = S.alias("company", "Acme Corp", "Acme")
    assert "error" in res
    assert "merge" in res["error"].lower()

    # No alias event emitted; both entities intact and still distinct.
    assert not any(e["kind"] == "alias" for e in S._store().read_events())
    assert S.resolve("Acme", "company")["entity_id"] == acme
    assert S.resolve("Acme Corp", "company")["entity_id"] == corp
    comps = [e for e in S._store().current_entities() if e["entity_type"] == "company"]
    assert len(comps) == 2


def test_cli_alias_refuses_key_owning_own_entity(embedded):
    import canongraph.cli as C
    S = embedded
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
         "payload": {"properties": {"name": "Acme Corp"}}}])
    S._reset_backend()

    code, out, err = _run_err(C, ["alias", "Acme Corp", "Acme", "--type", "company"])
    assert code != 0
    assert "merge" in err

    # No alias event emitted; still two distinct entities.
    S._reset_backend()
    assert S.resolve("Acme", "company")["entity_id"] != \
        S.resolve("Acme Corp", "company")["entity_id"]
    assert not any(e["kind"] == "alias" for e in S._store().read_events())
