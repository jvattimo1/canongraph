"""D0a multi-user: per-user HTTP auth tokens (CG_TOKENS='alice:tokA,bob:tokB'). Each token
authenticates independently (revoke one without touching others) and binds WHO made the request as
the write actor. Falls back to the single shared CG_AUTH_TOKEN."""
import pytest
from starlette.testclient import TestClient

from canongraph.server import build_http_app


@pytest.fixture()
def home(tmp_path, monkeypatch):
    # Isolate so an auth-passing request that reaches the backend can't collide with a real profile.
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield
    S._reset_backend()


def _get(client, tok=None):
    h = {"Authorization": f"Bearer {tok}"} if tok else {}
    return client.get("/api/v1/topology", headers=h).status_code


def test_load_tokens_parsing(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_TOKENS", "alice:tokA, bob:tokB , bareTok")
    # values are _Principal(identity, role); a role-less per-user entry defaults to WRITER (fail-safe,
    # D1 review #1), not admin. namedtuple compares equal to a plain tuple.
    assert S._load_tokens() == {"tokA": ("alice", "writer"), "tokB": ("bob", "writer"),
                                "bareTok": (None, "writer")}
    monkeypatch.delenv("CG_TOKENS")
    monkeypatch.setenv("CG_AUTH_TOKEN", "shared")
    assert S._load_tokens() == {"shared": (None, "admin")}


def test_each_token_authenticates_wrong_and_missing_401(home, monkeypatch):
    monkeypatch.setenv("CG_TOKENS", "alice:tokA,bob:tokB")
    client = TestClient(build_http_app())
    assert _get(client, "tokA") != 401       # alice's token passes auth
    assert _get(client, "tokB") != 401       # bob's token passes auth
    assert _get(client, "nope") == 401       # unknown token rejected
    assert _get(client) == 401               # no token rejected


def test_revoking_one_token_leaves_the_others_working(home, monkeypatch):
    monkeypatch.setenv("CG_TOKENS", "bob:tokB")     # alice's pair removed = revoked
    client = TestClient(build_http_app())
    assert _get(client, "tokA") == 401       # revoked
    assert _get(client, "tokB") != 401       # still valid


def test_single_shared_token_still_works(home, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "shared")   # legacy single-token path
    client = TestClient(build_http_app())
    assert _get(client, "shared") != 401
    assert _get(client, "x") == 401


def test_write_is_attributed_to_the_authenticated_identity(home):
    """D0b invariant: every written event carries WHO made it. A write under an authenticated
    identity (as the HTTP middleware binds it) records that identity as the event's actor — so
    per-user attribution is real end-to-end, and no schema change is needed for later authz."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    tok = S._REQUEST_ACTOR.set("alice")               # what BearerAuthMiddleware does per request
    try:
        S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Zoe",
                   "payload": {"properties": {"name": "Zoe"}}}])
    finally:
        S._REQUEST_ACTOR.reset(tok)
    prov = S.describe_entity("Zoe")["provenance"]
    assert prov and prov[0]["actor"] == "alice"       # the event records the authenticated writer


def test_authenticated_identity_cannot_be_forged(home):
    """Security review #1: with an authenticated identity bound, a client-supplied `actor` in the
    event MUST NOT override it (no attribution forgery). Without auth (stdio/local), the caller's
    per-event actor is still honored (the capture skill sets it legitimately)."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    ev = lambda name, actor: {"kind": "entity", "entity_type": "person", "entity_key": name,
                              "actor": actor, "payload": {"properties": {"name": name}}}
    # authenticated as alice -> forged actor=bob is overwritten to alice
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([ev("Forged", "bob")])
    finally:
        S._REQUEST_ACTOR.reset(tok)
    assert S.describe_entity("Forged")["provenance"][0]["actor"] == "alice"
    # no authenticated identity -> caller-set actor is honored (local capture path)
    S.ingest([ev("Local", "capture-skill")])
    assert S.describe_entity("Local")["provenance"][0]["actor"] == "capture-skill"


def test_load_tokens_hardening(monkeypatch):
    import canongraph.server as S
    for v in ("CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    # #2 whitespace CG_AUTH_TOKEN is NOT auth (would else look authenticated behind a blank token)
    monkeypatch.setenv("CG_AUTH_TOKEN", "   ")
    assert S._load_tokens() == {}
    monkeypatch.delenv("CG_AUTH_TOKEN")
    # #4 'alice:' (empty token placeholder) is skipped, not made a live credential
    monkeypatch.setenv("CG_TOKENS", "alice:")
    assert S._load_tokens() == {}
    # #3 duplicate token -> first identity kept, later ignored (deterministic, warned)
    monkeypatch.setenv("CG_TOKENS", "alice:tok,bob:tok")
    assert S._load_tokens() == {"tok": ("alice", "writer")}


def test_non_ascii_auth_header_is_401_not_500():
    """Security review #5: a non-ASCII bearer must fail closed as 401, not raise (500) inside the
    compare. Driven at the ASGI layer (an HTTP client would reject the raw bytes before us)."""
    import asyncio
    from canongraph.server import BearerAuthMiddleware

    async def _dummy_app(scope, receive, send):        # only runs if auth PASSES
        raise AssertionError("auth must not pass for a non-ASCII bearer")

    mw = BearerAuthMiddleware(_dummy_app, {"secret": None})
    scope = {"type": "http", "path": "/api/v1/topology",
             "headers": [(b"authorization", b"Bearer \xff\xff")]}   # raw non-ASCII bytes
    sent = []

    async def _receive():
        return {"type": "http.request", "body": b""}

    async def _send(msg):
        sent.append(msg)

    asyncio.run(mw(scope, _receive, _send))            # must NOT raise
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    assert status == 401


def test_actor_prefers_authenticated_identity():
    import canongraph.server as S
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        assert S._actor({}) == "alice"                 # bound identity wins
    finally:
        S._REQUEST_ACTOR.reset(tok)
    assert S._actor({"actor": "cfg"}) == "cfg"          # else the profile's configured actor
    assert S._actor({}) == "assistant"                  # else the default
