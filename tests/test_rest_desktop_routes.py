# tests/test_rest_desktop_routes.py
"""The desktop app's HTTP reach. Every behaviour already exists as a Python function and an MCP
tool; only fifteen routes existed before this, and none of these were among them."""
import pytest
from starlette.testclient import TestClient

import canongraph.server as S


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("rest", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("rest")
    S._reset_backend()
    yield TestClient(S.build_rest_app())
    S._reset_backend()


def test_documents_profiles_and_status_are_reachable(client):
    assert client.get("/v1/profiles").status_code == 200
    assert "memories" in client.get("/v1/memory_status").json()
    assert isinstance(client.get("/v1/documents").json()["documents"], list)


def test_viewdata_is_served_by_the_main_server_not_the_viewer(client):
    """The viewer runs its own stdlib HTTP server. The app must not run two servers, so the
    graph snapshot has to be reachable here. Assert on the actual shape read_view_data() returns
    (canongraph/viewer.py ~line 388) — a handler that returned {} or a wrong payload would still
    pass a bare status_code==200 check."""
    resp = client.get("/v1/viewdata")
    assert resp.status_code == 200
    body = resp.json()
    for key in ("profile", "graph", "types", "head", "time_range", "recent", "corpus_tokens"):
        assert key in body
    assert isinstance(body["graph"], dict)
    assert "nodes" in body["graph"] and "edges" in body["graph"]


def test_proposals_defaults_to_pending(client):
    body = client.get("/v1/proposals").json()
    assert body["status"] == "pending" and isinstance(body["proposals"], list)


def test_proposals_status_all_includes_resolved_ones_excluded_by_default(client):
    """The default view is `pending` (that's the review-queue point), but `status=all` maps to
    `status=None` in list_proposals — everything, including rejected. Prove the mapping is live:
    create a proposal, reject it, and check it disappears from the default and reappears with
    status=all. A regression that dropped the "all" -> None mapping would pass the old suite."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Rejected Co"}})
    S.reject_proposal(r["proposal_id"], reason="not real", actor="joe")

    default_ids = {p["proposal_id"] for p in client.get("/v1/proposals").json()["proposals"]}
    assert r["proposal_id"] not in default_ids

    all_body = client.get("/v1/proposals?status=all").json()
    assert all_body["status"] is None
    all_ids = {p["proposal_id"] for p in all_body["proposals"]}
    assert r["proposal_id"] in all_ids


def test_proposals_origin_filters_to_that_origin_only(client):
    a = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Doc Extracted Co"}})
    b = S.propose(origin="duplicate",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Duplicate Candidate Co"}})

    body = client.get("/v1/proposals?status=all&origin=document_extraction").json()
    ids = {p["proposal_id"] for p in body["proposals"]}
    assert a["proposal_id"] in ids
    assert b["proposal_id"] not in ids
    assert all(p["origin"] == "document_extraction" for p in body["proposals"])


def test_proposals_limit_must_be_an_integer(client):
    """int(q.get("limit", 50)) with no guard would raise an uncaught ValueError -> a generic 500
    with a server-side stack trace on a bad query param. Must be a clean 400 instead."""
    resp = client.get("/v1/proposals?limit=abc")
    assert resp.status_code == 400
    assert "limit" in resp.json()["error"]

    resp_empty = client.get("/v1/proposals?limit=")
    assert resp_empty.status_code == 400


def test_ingest_file_over_http(client, tmp_path):
    p = tmp_path / "deal.md"
    p.write_text("# Deal\n\nAcme Corporation is acquiring Beta Industries.\n")
    body = client.post("/v1/ingest_file", json={"path": str(p)}).json()
    assert body["extracted"] is True


def test_ingest_file_nonexistent_path_is_400_not_500(client, tmp_path):
    """ingest_file() opens the path directly with `open(path, "rb")`, so a path that does not
    exist raises FileNotFoundError, not ValueError. This is the drag-and-drop path — a moved or
    renamed file is ordinary user input, not an internal error — so it must be a clean 400, never
    the generic 500 the unhandled-exception handler would otherwise produce."""
    missing = tmp_path / "does-not-exist.md"
    resp = client.post("/v1/ingest_file", json={"path": str(missing)})
    assert resp.status_code == 400
    assert "error" in resp.json()


def test_ingest_file_directory_path_is_400_not_500(client, tmp_path):
    """Posting a directory raises IsADirectoryError, not ValueError. Same drag-and-drop concern
    as the nonexistent-path case: must be a 400, not a 500.

    Also carries `reason: "is_directory"` — a structural flag, distinct from the human `error`
    text — so the desktop UI (desktop/ui/library.js) can recognize this specific case and show
    the user an instruction ("drop the files inside it") instead of the raw errno string, without
    guessing client-side from the path."""
    resp = client.post("/v1/ingest_file", json={"path": str(tmp_path)})
    assert resp.status_code == 400
    body = resp.json()
    assert "error" in body
    assert body.get("reason") == "is_directory"


def test_proposal_accept_rejects_non_dict_edit(client):
    """`edit` is passed through to `_proposal_edit`, which does `for k, v in (edit or {}).items()`.
    A truthy non-dict `edit` (e.g. a string) raises AttributeError there, which is not a
    ValueError -- it must be rejected as a 400 before ever reaching accept_proposal."""
    r = S.propose(origin="document_extraction",
                   change={"kind": "entity", "entity_type": "company",
                           "properties": {"name": "Edit Target Co"}})
    resp = client.post("/v1/proposals/accept",
                        json={"proposal_id": r["proposal_id"], "edit": "not-a-dict"})
    assert resp.status_code == 400
    assert "edit" in resp.json()["error"]


def test_write_routes_refuse_in_read_only_mode(client, tmp_path, monkeypatch):
    """CG_READ_ONLY is the blast-radius control. A REST surface that ignored it would be a hole
    of exactly the kind found three times in this codebase already."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    p = tmp_path / "x.md"; p.write_text("# X\n\ntext\n")
    assert client.post("/v1/ingest_file", json={"path": str(p)}).status_code == 403
    assert client.post("/v1/proposals/reject", json={"proposal_id": "p"}).status_code == 403
    assert client.post("/v1/proposals/accept", json={"proposal_id": "p"}).status_code == 403
    assert client.post("/v1/profiles", json={"name": "newmem"}).status_code == 403


def test_accepting_a_schema_proposal_still_requires_admin(client, monkeypatch):
    """accept_proposal can perform a schema migration (a drift proposal's change is an `extend`).
    The route must not become a way around the admin role that _grow_schema_for enforces."""
    token = S._REQUEST_ROLE.set("writer")
    try:
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": f"N{i}", "cusip": f"C{i}"}}}
                  for i in range(3)])
        S.propose_drift(min_occurrences=3)
        pid = S._store().proposals(origin="drift")[0]["proposal_id"]
        r = client.post("/v1/proposals/accept", json={"proposal_id": pid})
        assert r.status_code == 403
        assert "admin" in r.text
    finally:
        S._REQUEST_ROLE.reset(token)


def test_create_profile_over_http(client):
    body = client.post("/v1/profiles", json={"name": "newmem"}).json()
    assert body["created"] == "newmem"
    names = {p["name"] for p in client.get("/v1/profiles").json()["profiles"]}
    assert "newmem" in names


def test_create_profile_requires_admin_role(client):
    """create_profile is a memory-ADMIN verb (_MEMORY_ADMIN_TOOLS): at the MCP layer it is
    registered behind `admin`, not merely `writer` (_register_write_tools), and the underlying
    `create_profile` function does none of that checking itself — it relies entirely on that
    registration-time wrapping. This REST route bypasses the MCP registration layer entirely, so
    a writer-role token must still be refused here, the same way accept_proposal's schema-growth
    path is refused above."""
    token = S._REQUEST_ROLE.set("writer")
    try:
        r = client.post("/v1/profiles", json={"name": "shouldnotexist"})
        assert r.status_code == 403
        assert "admin" in r.text
    finally:
        S._REQUEST_ROLE.reset(token)


def test_create_profile_respects_lock_memories(client, monkeypatch):
    """CANONGRAPH_LOCK_MEMORIES=1 unregisters create_profile at the MCP layer (_MEMORY_ADMIN_TOOLS
    in _register_write_tools). REST bypasses that registration, so the lock has to be re-asserted
    at the call — the same pattern _grow_schema_for uses for accept_proposal."""
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    r = client.post("/v1/profiles", json={"name": "shouldnotexist2"})
    assert r.status_code == 403
    assert "LOCK_MEMORIES" in r.text


# ── Connections rail (Task 10) ──────────────────────────────────────────────────────────────
#
# canongraph.desktop_clients.detect_clients() reuses canongraph.wizard.engine.client_wiring(),
# which itself resolves paths via canongraph.cli._client_config_path — so these tests exercise
# the real path-resolution and config-parsing behind the rail, not a reimplementation of it.
# $HOME is redirected to an empty tmp_path so the result is deterministic regardless of what is
# actually configured on the machine running the suite.

@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    return user_home


def test_detect_clients_reports_wired_false_when_no_config_files_exist(fake_home):
    """No client has ever been configured on this (fake) machine — every row must read
    wired: False, never a crash, never a guess."""
    from canongraph.desktop_clients import detect_clients

    rows = detect_clients()
    assert rows, "detect_clients() returned no rows at all"
    assert all(r["wired"] is False for r in rows), rows
    for r in rows:
        assert set(r.keys()) == {"client", "wired", "path"}


def test_detect_clients_reports_wired_false_for_a_malformed_config(fake_home):
    """A config file that exists but is not parseable JSON must still read wired: False for
    THAT client — never raise, and never guess it's connected just because the file exists."""
    from canongraph.cli import _client_config_path
    from canongraph.desktop_clients import detect_clients

    path = _client_config_path("claude-desktop")
    import os
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not valid json,,,")

    rows = {r["client"]: r for r in detect_clients()}
    assert rows["Claude Desktop"]["wired"] is False
    assert rows["Claude Desktop"]["path"] == path


def test_detect_clients_reports_wired_true_for_a_real_canongraph_entry(fake_home):
    """A config that genuinely carries a canongraph mcpServers entry must read wired: True —
    and only that client, not every row."""
    import json
    import os

    from canongraph.cli import _client_config_path
    from canongraph.desktop_clients import detect_clients

    path = _client_config_path("cursor")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"mcpServers": {"canongraph": {"command": "canongraph",
                                                   "args": ["serve"]}}}, f)

    rows = {r["client"]: r for r in detect_clients()}
    assert rows["Cursor"]["wired"] is True
    assert rows["Cursor"]["path"] == path
    # Nothing else was configured — a bug that defaulted every row to True instead of reading
    # its own file would slip past a test that only checked the one row above.
    assert rows["Claude Desktop"]["wired"] is False
    assert rows["Codex"]["wired"] is False


def test_detect_clients_never_reports_a_connector():
    """CanonGraph has no connector framework — GitHub/Drive/etc. must never appear in
    detect_clients()'s output; the desktop UI renders those itself, statically, as inert."""
    from canongraph.desktop_clients import detect_clients

    names = {r["client"] for r in detect_clients()}
    for connector in ("GitHub", "Google Drive", "Drive", "Slack", "Notion"):
        assert connector not in names


def test_clients_route_is_reachable_and_shaped(client, fake_home):
    """GET /v1/clients (mounted at /api/v1/clients for the desktop shell) serves
    detect_clients()'s output as {"clients": [...]}."""
    resp = client.get("/v1/clients")
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body["clients"], list) and body["clients"]
    for row in body["clients"]:
        assert set(row.keys()) == {"client", "wired", "path"}
        assert isinstance(row["wired"], bool)
