"""EVERY write route is gated — enumerated from the router, not listed by hand.

This codebase has now shipped the same bug eight times: a gate enforced where a verb is REGISTERED
is not enforced where it is CALLED. The eighth was REST `forget` and `proposals/clear`, which had no
read-only check and no role check, so a reader token could delete documents and their facts. The
MCP side was safe only because both verbs sat in `_WRITE_TOOLS`.

A hand-maintained list of "write routes to test" is how that happened — the old read-only test named
three routes and the fourth never got added. So this test walks `build_rest_app().routes` and
REQUIRES every POST route to be classified. A new route that is in neither set fails here until
someone decides which it is.
"""
import pytest
from starlette.testclient import TestClient

from canongraph import server as S

# POST routes that only READ. Anything not listed here is treated as a write and must 403.
READ_POSTS = {
    "/v1/search", "/v1/query", "/v1/resolve", "/v1/benchmark", "/v1/prune/preview",
    # Phase 5b: search + a local-model answer from the passages. Query-time, nothing persisted.
    "/v1/answer",
    # CG 2.1 B1: SQL over extracted tables — read-only connection + SQLite authorizer; and the
    # question -> SQL route on top of it. Nothing written.
    "/v1/tables/query", "/v1/tables/ask", "/v1/tables/read", "/v1/tables/aggregate",
    # 2.1: a cited brief assembled from search + dossiers (+ the model's answer). Persists nothing.
    "/v1/context_pack",
    # 2.3: the diagnostics bundle — built from counts/status + the log lines the app passes in,
    # redacted, returned. Nothing is persisted or sent.
    "/v1/diagnostics",
    # cg135: runs a panel's recipe in the read-only sandbox, as run_script does (a run goes to the
    # local run cache, never the log)
    "/v1/panels/{name}/run",
    # u1: a screen opened or a person action, counted in the local usage log (kind only, an allowlist);
    # it changes nothing in the project, so it works under CG_READ_ONLY and for a reader token
    "/v1/usage_event",
    # u1: the usage log on/off switch (a marker file in the support folder; no project is touched)
    "/v1/usage_log",
    # 25 Dec: the Templates screen's look-up (the word index, one bounded read) and the text of its
    # request. Neither saves anything: test_the_templates_reads_save_nothing.
    "/v1/doc-templates/look-up", "/v1/doc-templates/request",
}


def _post_routes():
    return sorted(r.path for r in S.build_rest_app().routes if "POST" in (r.methods or ()))


WRITE_POSTS = [p for p in _post_routes() if p not in READ_POSTS]


def _concrete(path: str) -> str:
    return "/api" + path.replace("{doc_id}", "d.md").replace("{name}", "x-panel")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    # Isolated: an UNGATED route reaches the backend, and it must reach a throwaway one.
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    yield
    S._reset_backend()


def test_the_read_list_names_only_real_routes():
    assert READ_POSTS <= set(_post_routes()), READ_POSTS - set(_post_routes())


def test_there_are_write_routes_to_check():
    # Guards the guard: if enumeration broke and returned nothing, every test below would pass.
    assert len(WRITE_POSTS) >= 10, WRITE_POSTS


@pytest.mark.parametrize("path", WRITE_POSTS)
def test_every_write_route_refuses_under_read_only(home, monkeypatch, path):
    """DELIBERATE-BREAK (applied, failed, restored): removing the `_read_only()` check from
    `_rest_forget_document` fails the `/v1/documents/{doc_id}/forget` case."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    client = TestClient(S.build_http_app())
    r = client.post(_concrete(path), headers={"Authorization": "Bearer secret"}, json={})
    assert r.status_code == 403, f"{path} is reachable under CG_READ_ONLY ({r.status_code})"


@pytest.mark.parametrize("path", WRITE_POSTS)
def test_every_write_route_refuses_a_reader_token(home, monkeypatch, path):
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("CG_TOKENS", "carol:tokC:reader")
    client = TestClient(S.build_http_app())
    r = client.post(_concrete(path), headers={"Authorization": "Bearer tokC"}, json={})
    assert r.status_code == 403, f"{path} lets a reader token write ({r.status_code})"


# Mutating routes that are not POST (DELETE today: `/v1/llm/endpoint`, Phase 5). The POST sweep above
# enumerates POST only, so a DELETE-only route would have been invisible to it — which is exactly the
# hand-maintained-list gap this file exists to close. Every one of these is a write by definition.
_OTHER_WRITE_METHODS = ("PUT", "PATCH", "DELETE")


def _other_write_routes():
    return sorted((m, r.path) for r in S.build_rest_app().routes
                  for m in (r.methods or ()) if m in _OTHER_WRITE_METHODS)


OTHER_WRITES = _other_write_routes()


def test_there_are_non_post_write_routes_to_check():
    # Guards the guard, as above: an empty sweep would pass vacuously.
    assert ("DELETE", "/v1/llm/endpoint") in OTHER_WRITES, OTHER_WRITES


@pytest.mark.parametrize("method,path", OTHER_WRITES)
def test_every_non_post_write_route_refuses_under_read_only(home, monkeypatch, method, path):
    """DELIBERATE-BREAK (applied, failed, restored): moving the `_read_only()` check in
    `_rest_llm_endpoint` below the `request.method == "DELETE"` branch failed the DELETE case."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    client = TestClient(S.build_http_app())
    r = client.request(method, _concrete(path), headers={"Authorization": "Bearer secret"})
    assert r.status_code == 403, f"{method} {path} is reachable under CG_READ_ONLY ({r.status_code})"


@pytest.mark.parametrize("method,path", OTHER_WRITES)
def test_every_non_post_write_route_refuses_a_reader_token(home, monkeypatch, method, path):
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("CG_TOKENS", "carol:tokC:reader")
    client = TestClient(S.build_http_app())
    r = client.request(method, _concrete(path), headers={"Authorization": "Bearer tokC"})
    assert r.status_code == 403, f"{method} {path} lets a reader token write ({r.status_code})"


def test_the_templates_reads_save_nothing(home, monkeypatch, tmp_path):
    """The two Templates addresses in READ_POSTS answer a reader and leave the log and the files alone."""
    import os
    from canongraph import profile as P
    from canongraph.templates import service as V
    P.create_profile("larch")
    S.use_profile("larch")
    note = tmp_path / "note.txt"
    note.write_text("# Fleet budget\n\nThe fleet budget is 40 vans.\n")
    assert not S.ingest_file(str(note)).get("error")
    name = V.template_add(str(note))["added"]["name"]
    monkeypatch.setenv("CG_READ_ONLY", "1")
    client = TestClient(S.build_rest_app())

    def state():
        head = S._store().query("SELECT max(event_id) AS n, count(*) AS c FROM event_log")[0]
        files = {os.path.relpath(os.path.join(d, f), tmp_path) for d, _s, fs in os.walk(tmp_path) for f in fs
                 if not f.endswith(("-wal", "-shm"))}
        return (head["n"], head["c"]), files
    client.post("/v1/doc-templates/look-up", json={"name": name, "project": "larch"})   # opens the store
    before = state()
    for path in ("/v1/doc-templates/look-up", "/v1/doc-templates/request"):
        r = client.post(path, json={"name": name, "project": "larch"})
        assert r.status_code == 200, (path, r.text)
    assert state() == before
