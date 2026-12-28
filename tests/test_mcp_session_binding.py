"""S1 — an MCP streamable-HTTP session belongs to the credential that opened it.

WHY THIS FILE EXISTS. On streamable HTTP the MCP session's server task is spawned inside the
`initialize` request's context, so every ContextVar `BearerAuthMiddleware` binds — `_REQUEST_ROLE`,
`_REQUEST_ACTOR`, `_REQUEST_AUTHENTICATED` — FREEZES at initialize and is what every later tool
call on that session runs under. A reader token that replayed an admin's `Mcp-Session-Id` therefore
executed under the ADMIN's frozen role, and its writes were attributed to the admin's identity.
Neither `_role_guarded` nor `require_memory_admin` can see this: by the time they read the
contextvar it already says `admin`, truthfully reporting the credential that OPENED the session
rather than the one making the call.

The SDK ships the compensating control — `StreamableHTTPSessionManager` pins each session to the
credential that created it and answers a mismatched credential with 404 "Session not found" — but
it derives that credential ONLY from `scope["user"]` being an `AuthenticatedUser`. Our hand-rolled
middleware bound the contextvars and never set `scope["user"]`, so `_session_owners` stayed EMPTY
and the comparison was `None != None`: it passed for every caller, always. The control was present,
imported, and inert.

DELIBERATE-BREAK RECORD (gate-6 T3 #19). Each guard below was confirmed to FAIL when
`scope["user"] = _principal_user(...)` is removed from `BearerAuthMiddleware.__call__`:
`test_a_reader_cannot_replay_an_admins_session_id` returns 200 with a full `tools/list` result
instead of 404, and `test_the_session_owner_is_actually_recorded` finds `_session_owners` empty.
`test_the_owner_can_still_use_its_own_session` is the other direction — it fails if the guard is
made to reject everyone — so the pair cannot both be satisfied by a constant.

⚠️ RUN THESE FROM THE WORKTREE. `canongraph` is installed editable against the MAIN repo, so a
script executed by absolute path (which puts the script's own directory on `sys.path[0]` instead of
the cwd) imports the main checkout and silently tests code that does not contain this fix. pytest
inserts the rootdir, so `pytest tests/test_mcp_session_binding.py` from the worktree is correct.
"""
import os

import pytest
from starlette.testclient import TestClient

from canongraph.server import build_http_app

# The MCP endpoint sits behind FastMCP's DNS-rebinding protection, whose allowlist is
# ['127.0.0.1:*', 'localhost:*', '[::1]:*'] — every pattern carries a PORT. TestClient's default
# base_url of "http://testserver" and a bare "http://127.0.0.1" are both rejected with a bare-body
# 421 "Invalid Host header" that looks nothing like an auth failure, so pin host:port here.
BASE_URL = "http://127.0.0.1:8000"

MCP_HEADERS = {"Accept": "application/json, text/event-stream",
               "Content-Type": "application/json"}

INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "session-binding-test", "version": "0"}}}


@pytest.fixture()
def fresh_manager():
    """`mcp` is a MODULE-LEVEL FastMCP singleton and its StreamableHTTPSessionManager refuses a
    second `.run()` ("can only be called once per instance"), so without this every test after the
    first dies on the app lifespan rather than on its own assertion. The manager is created lazily
    (`if self._session_manager is None`), so clearing the slot hands each test a clean one — and,
    importantly, a clean `_session_owners` map, which several tests below read directly."""
    import canongraph.server as S
    S.mcp._session_manager = None
    yield
    S.mcp._session_manager = None


@pytest.fixture()
def two_tokens(tmp_path, monkeypatch, fresh_manager):
    """An admin and a reader on the same process — the multi-credential case the pin exists for."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTH_TOKEN", "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES", "CG_ALLOW_ANONYMOUS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_TOKENS", "alice:tokA:admin,carol:tokC:reader")
    import canongraph.server as S
    S._reset_backend()
    yield
    S._reset_backend()


def _open_session(client, token):
    """Complete `initialize` as `token` and return its Mcp-Session-Id."""
    r = client.post("/mcp", json=INITIALIZE,
                    headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"})
    assert r.status_code == 200, f"initialize failed: {r.status_code} {r.text[:300]}"
    sid = r.headers.get("mcp-session-id")
    assert sid, f"no session id issued; headers={dict(r.headers)}"
    return sid


def _call(client, token, sid, ident=2, method="tools/list"):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": ident, "method": method},
                       headers={**MCP_HEADERS, "Authorization": f"Bearer {token}",
                                "mcp-session-id": sid})


# ── the hole ──────────────────────────────────────────────────────────────────────────────────

def test_a_reader_cannot_replay_an_admins_session_id(two_tokens):
    """The whole point. A DIFFERENT valid credential must not inherit the session's frozen role."""
    with TestClient(build_http_app(), base_url=BASE_URL) as client:
        sid = _open_session(client, "tokA")
        stolen = _call(client, "tokC", sid)

    # 404 + "Session not found" — the SDK deliberately answers as if the session did not exist,
    # so a probing caller cannot distinguish "wrong credential" from "expired session".
    assert stolen.status_code == 404, (
        f"a reader replayed the admin's session and got {stolen.status_code}; "
        f"body={stolen.text[:300]}")
    assert "Session not found" in stolen.text
    # Pin the ABSENCE of the payload the hijack was after, not just the status: a future change
    # that returned 404 alongside a real result would still be the bug.
    assert "list_profiles" not in stolen.text


def test_the_owner_can_still_use_its_own_session(two_tokens):
    """The other direction — the pin must not be 'reject every follow-up request'."""
    with TestClient(build_http_app(), base_url=BASE_URL) as client:
        sid = _open_session(client, "tokA")
        mine = _call(client, "tokA", sid, ident=3)

    assert mine.status_code == 200, mine.text[:300]
    assert "list_profiles" in mine.text, "the owner's own session stopped working"


def test_the_session_owner_is_actually_recorded(two_tokens):
    """`_session_owners` empty is exactly how this failed before: the comparison was None != None.

    Asserting the map is POPULATED (not merely that a request was refused) is what distinguishes
    'the pin works' from 'the pin is inert and something else refused the call'."""
    import canongraph.server as S
    mgr = None
    with TestClient(build_http_app(), base_url=BASE_URL) as client:
        sid = _open_session(client, "tokA")
        mgr = S.mcp._session_manager
        owners = dict(mgr._session_owners)

    assert sid in owners, f"session {sid[:8]} was never pinned to a credential; owners={owners}"
    owner = owners[sid]
    assert owner is not None
    # The identity is the part worth reading in a log, and it must be the credential that opened
    # the session — not the process, not the shared token. AuthorizationContext is a TypedDict,
    # so this is a key lookup, not an attribute.
    assert owner["subject"] == "alice"


def test_two_tokens_produce_different_authorization_contexts(two_tokens):
    """The pin compares (client_id, issuer, subject). If two distinct credentials collapsed to the
    same context the 404 above would never fire — so pin the discrimination itself."""
    import canongraph.server as S
    from mcp.server.auth.middleware.bearer_auth import authorization_context

    tokens = S._load_tokens()
    admin = authorization_context(S._principal_user("tokA", tokens["tokA"]))
    reader = authorization_context(S._principal_user("tokC", tokens["tokC"]))

    assert admin != reader
    assert admin["subject"] == "alice" and reader["subject"] == "carol"
    # client_id is keyed on the TOKEN, not the identity: two tokens issued to the same person at
    # different roles are distinct credentials and must not share a session.
    assert admin["client_id"] != reader["client_id"]
    same_person_two_roles = authorization_context(
        S._principal_user("tokZ", S._Principal("alice", "reader")))
    assert same_person_two_roles["client_id"] != admin["client_id"]


def test_the_raw_token_never_reaches_the_asgi_scope(two_tokens):
    """The scope is passed to every downstream app and is a favourite of debug loggers, and nothing
    in this path needs the secret back — so the credential is published as a DIGEST."""
    import canongraph.server as S
    tokens = S._load_tokens()
    user = S._principal_user("tokA", tokens["tokA"])
    blob = repr(user) + repr(user.access_token.__dict__)
    assert "tokA" not in blob, f"the bearer token leaked onto the scope: {blob[:300]}"


# ── fail-closed at startup ────────────────────────────────────────────────────────────────────

def test_an_authenticated_app_refuses_to_start_without_the_binding(two_tokens, monkeypatch):
    """The hole is INVISIBLE in operation — an unowned session serves every caller happily — so
    'the SDK moved this' must be a startup error, not a silently reopened session-hijack path."""
    import canongraph.server as S
    monkeypatch.setattr(S, "_AuthenticatedUser", None)
    with pytest.raises(RuntimeError, match="session cannot be pinned|AuthenticatedUser"):
        build_http_app()


def test_anonymous_mode_still_starts(tmp_path, monkeypatch):
    """The startup check is scoped to the AUTHENTICATED app: a deliberate single-user anonymous
    run on a trusted network has one credential-less caller and nothing to pin."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOKENS", "CG_AUTH_TOKEN", "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    import canongraph.server as S
    S._reset_backend()
    try:
        assert build_http_app() is not None
    finally:
        S._reset_backend()


# ── the frozen build has no source code ───────────────────────────────────────────────────────

def test_the_binding_check_survives_a_build_with_no_source_files(two_tokens, monkeypatch):
    """THE BUG THIS CAUGHT, found by rebuilding the sidecar rather than by any test.

    The first version of `_require_session_credential_binding` called `inspect.getsource()`. A
    frozen PyInstaller bundle ships BYTECODE ONLY — there are no .py files — so getsource raises
    OSError("could not get source code"), and this fail-closed guard failed closed on entirely the
    wrong thing: the shipped sidecar refused to start, printing a traceback about source code from
    inside a check about session security. Every unfrozen test passed. It is the same shape as the
    getppid watchdog that worked everywhere except under --onefile.

    Simulated here by making `inspect.getsource` raise exactly what the frozen bundle raises. If
    the implementation reaches for source at runtime, this fails.

    DELIBERATE-BREAK (applied, failed, restored): restoring the getsource fallback fails this with
    "OSError: could not get source code", which is verbatim what the real binary printed.
    """
    import inspect

    def no_source(*a, **k):
        raise OSError("could not get source code")

    monkeypatch.setattr(inspect, "getsource", no_source)
    # Must not raise: the SDK is fine, only the ability to read source is gone.
    _require = __import__("canongraph.server", fromlist=["x"])._require_session_credential_binding
    _require()
    # And the app it guards must still build.
    assert build_http_app() is not None


def test_the_check_still_detects_an_sdk_that_dropped_session_ownership(two_tokens, monkeypatch):
    """The other direction — the frozen-safe check must still FAIL when the thing it guards is
    genuinely gone, or it is just a no-op that never fires.

    DELIBERATE-BREAK (applied, failed, restored): making `owned` unconditionally True lets this
    build an app whose sessions are unpinned, and the test fails on the missing RuntimeError.
    """
    import canongraph.server as S
    from mcp.server import streamable_http_manager as mgr

    class Unpinned:
        """An SDK version with no session-ownership map at all."""
        def __init__(self):
            self._server_instances = {}

    monkeypatch.setattr(mgr, "StreamableHTTPSessionManager", Unpinned)
    with pytest.raises(RuntimeError, match="no longer binds MCP sessions"):
        S._require_session_credential_binding()
