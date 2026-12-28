"""s5 round 3: a curation run's credential reaches the tool call over the real /mcp path, so its
accepted review decisions are recorded and never sent to "ask the person" (a headless agent cannot
be asked)."""
import json

import pytest
from starlette.testclient import TestClient

from tests.autonomy_fixtures import mem  # noqa: F401
from tests.test_cg34_curator import cur  # noqa: F401  (fixture: a memory with pending proposals)
from tests.test_mcp_session_binding import BASE_URL, INITIALIZE, MCP_HEADERS, fresh_manager  # noqa: F401


def _rpc(client, token, sid, ident, method, params=None):
    body = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        body["params"] = params
    h = {**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    if sid:
        h["mcp-session-id"] = sid
    return client.post("/mcp", json=body, headers=h)


def _accept_over_http(S, token, pid):
    with TestClient(S.build_http_app(), base_url=BASE_URL) as client:
        r = _rpc(client, token, None, 1, "initialize", INITIALIZE["params"])
        assert r.status_code == 200, r.text[:300]
        sid = r.headers["mcp-session-id"]
        client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                    headers={**MCP_HEADERS, "Authorization": f"Bearer {token}",
                             "mcp-session-id": sid})
        r = _rpc(client, token, sid, 2, "tools/call",
                 {"name": "review_decide",
                  "arguments": {"decisions": [{"id": pid, "decision": "accept",
                                               "reason": "the passage states it outright"}]}})
        return r.text


def test_a_curators_accept_over_http_is_recorded_not_sent_to_the_person(cur, monkeypatch, fresh_manager):  # noqa: F811
    S = cur
    from canongraph.curator import tokens
    monkeypatch.setenv("CG_AUTH_TOKEN", "app-admin-token")
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    pid = next(r["proposal_id"] for r in S._store().proposals(status="pending", limit=100)
               if "Cortland" in json.dumps(S._store().proposal(r["proposal_id"])["change"]))
    tok = tokens.mint("ar:http", "auto", S._resolved().data_dir, 600)
    try:
        text = _accept_over_http(S, tok, pid)
    finally:
        tokens.revoke(run_id="ar:http")
    assert "needs the user's own yes" not in text and "needs_person" not in text, text[:400]
    assert S._store().proposal(pid)["status"] != "pending", text[:400]
