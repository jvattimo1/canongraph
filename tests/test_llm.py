"""The engine's local-model client (canongraph/llm.py), the endpoint route, and the models status.

Against a REAL fake OpenAI-compatible server (http.server on a thread), not a mocked `urlopen`: the
properties that matter — which headers went over the wire, what a slow server does to the caller,
whether an HTTP proxy in the environment captures the request — are properties of the socket.
"""
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from starlette.testclient import TestClient

from canongraph import llm
from canongraph import server as S

SCHEMA = {
    "type": "object",
    "properties": {
        "acquirer": {"type": "string"},
        "target": {"type": "string"},
        "year": {"type": "integer"},
    },
    "required": ["acquirer", "target", "year"],
    "additionalProperties": False,
}
SHA = "a" * 64


class Fake:
    """A fake llama-server. `reply` is the assistant content to return; `delay` stalls; `status`
    forces an HTTP error. Every request is recorded as (path, headers, body)."""

    def __init__(self):
        self.requests = []
        self.reply = json.dumps({"acquirer": "Acme", "target": "Beta", "year": 2024})
        self.delay = 0.0
        self.status = 200
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.requests.append((self.path, dict(self.headers), None))
                self._send(200, {"status": "ok"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                fake.requests.append((self.path, dict(self.headers), body))
                if fake.delay:
                    time.sleep(fake.delay)
                if fake.status != 200:
                    return self._send(fake.status, {"error": "no"})
                self._send(200, {
                    "model": body.get("model"),
                    "choices": [{"message": {"role": "assistant", "content": fake.reply}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                })

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def fake():
    llm._reset_for_tests()
    f = Fake()
    yield f
    f.close()
    llm._reset_for_tests()


def _on(fake):
    return llm.set_endpoint(fake.url, "k-secret", "qwen3.5-4b-q4km", SHA)


# ── degrading to None ───────────────────────────────────────────────────────────────────────

def test_with_no_endpoint_everything_is_none_and_nothing_is_sent(fake):
    t0 = time.monotonic()
    assert llm.chat([{"role": "user", "content": "hi"}]) is None
    assert llm.decide("t.x", SCHEMA, "p", [{"id": "c1", "text": "t"}]) is None
    assert time.monotonic() - t0 < 0.05
    assert fake.requests == []
    assert llm.status()["configured"] is False


def test_a_slow_model_is_abandoned_at_the_timeout(fake):
    """The fast path never waits on the model: a caller's deadline is the deadline."""
    _on(fake)
    fake.delay = 2.0
    t0 = time.monotonic()
    assert llm.decide("t.x", SCHEMA, "p", [], timeout=0.3) is None
    assert time.monotonic() - t0 < 1.5
    assert "timed out" in (llm.status()["last_error"] or "").lower()


def test_an_http_error_is_none_and_is_reported(fake):
    _on(fake)
    fake.status = 401
    assert llm.chat([{"role": "user", "content": "hi"}]) is None
    st = llm.status()
    assert st["failures"] == 1 and "401" in st["last_error"]


def test_clearing_the_endpoint_returns_to_none(fake):
    _on(fake)
    llm.clear_endpoint()
    assert llm.decide("t.x", SCHEMA, "p", []) is None
    assert fake.requests == []


# ── decide: the recordable unit ─────────────────────────────────────────────────────────────

def test_decide_returns_exactly_what_an_event_must_record(fake):
    _on(fake)
    out = llm.decide("rel.extract", SCHEMA, "Who acquired whom?",
                     [{"id": "chunk-1", "text": "Acme bought Beta in 2024."}, ("chunk-2", "More.")])
    assert out["output"] == {"acquirer": "Acme", "target": "Beta", "year": 2024}
    assert out["raw"] == fake.reply
    assert out["model_id"] == "qwen3.5-4b-q4km" and out["model_sha256"] == SHA
    assert out["input_ids"] == ["chunk-1", "chunk-2"]
    assert out["task"] == "rel.extract"

    path, headers, body = fake.requests[-1]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k-secret"
    # The hash is over exactly the body that went over the wire...
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert out["prompt_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    # ...which carries the grammar constraint, deterministic decoding, and never the key.
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["temperature"] == 0 and body["seed"] == 0
    assert "k-secret" not in json.dumps(body)
    assert "[chunk-1]" in body["messages"][-1]["content"]


def test_the_same_question_hashes_the_same_and_a_different_one_does_not(fake):
    _on(fake)
    a = llm.decide("t.x", SCHEMA, "p", [{"id": "c", "text": "x"}])
    b = llm.decide("t.x", SCHEMA, "p", [{"id": "c", "text": "x"}])
    c = llm.decide("t.x", SCHEMA, "p", [{"id": "c", "text": "y"}])
    assert a["prompt_sha256"] == b["prompt_sha256"] != c["prompt_sha256"]


def test_an_answer_that_breaks_the_schema_is_not_returned(fake):
    """DELIBERATE-BREAK (applied, failed, restored): deleting the `if not conforms(...)` check in
    `decide` returned `{"acquirer": "Acme"}` as a decision — a record missing two required fields
    would have been written to the log as if the model had answered the question."""
    _on(fake)
    fake.reply = json.dumps({"acquirer": "Acme"})
    assert llm.decide("t.x", SCHEMA, "p", []) is None
    assert "schema" in llm.status()["last_error"]


def test_truncated_json_is_not_returned(fake):
    _on(fake)
    fake.reply = '{"acquirer": "Acme", "tar'
    assert llm.decide("t.x", SCHEMA, "p", []) is None


def test_bad_inputs_are_a_programming_error_not_a_silent_none(fake):
    _on(fake)
    with pytest.raises(ValueError):
        llm.decide("t.x", SCHEMA, "p", [{"id": "", "text": "x"}])
    with pytest.raises(ValueError):
        llm.decide("", SCHEMA, "p", [])


def test_an_http_proxy_in_the_environment_does_not_capture_the_request(fake, monkeypatch):
    """Prompts are built from the user's documents; they go to loopback or nowhere.

    DELIBERATE-BREAK (applied, failed, restored): building the opener without
    `ProxyHandler({})` in `_post` sent the request to the dead proxy and `decide` returned None."""
    _on(fake)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert llm.decide("t.x", SCHEMA, "p", []) is not None


def test_conforms_covers_the_subset_conductor_schemas_use():
    assert llm.conforms({"a": [1, 2]}, {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "integer"}}}})
    assert not llm.conforms({"a": [1, "x"]}, {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "integer"}}}})
    assert not llm.conforms(True, {"type": "integer"})
    assert llm.conforms(1.5, {"type": "number"})
    assert not llm.conforms("z", {"type": "string", "enum": ["a", "b"]})
    assert llm.conforms(None, {"type": ["string", "null"]})
    assert not llm.conforms([], {"type": "array", "minItems": 1})
    assert not llm.conforms({"x": 1, "y": 2}, {"type": "object", "properties": {"x": {}}, "additionalProperties": False})


# ── the endpoint itself ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "https://127.0.0.1:8080",
    "http://example.com:8080",
    "http://127.0.0.1.evil.example:8080",
    "http://user@evil.example:8080",
    "http://127.0.0.1@evil.example:8080",
    "http://10.0.0.5:8080",
    "http://127.0.0.1",
    "http://127.0.0.1:8080/v1",
    "http://127.0.0.1:8080?x=1",
    "ftp://127.0.0.1:21",
    "",
])
def test_the_endpoint_must_be_a_loopback_origin(url):
    """DELIBERATE-BREAK (applied, failed, restored): making `_is_loopback_host` return True failed
    the three bare non-loopback hosts here (and the REST 400 test below) — the key and every prompt
    would have gone off-machine. The userinfo spellings still failed on their own check."""
    with pytest.raises(ValueError):
        llm.validate_url(url)


@pytest.mark.parametrize("url,canonical", [
    ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
    ("http://127.0.0.1:8080/", "http://127.0.0.1:8080"),
    ("http://localhost:9", "http://localhost:9"),
    ("http://[::1]:9", "http://[::1]:9"),
])
def test_loopback_origins_are_accepted_and_normalised(url, canonical):
    assert llm.validate_url(url) == canonical


def test_status_never_carries_the_key_and_can_probe(fake):
    _on(fake)
    st = llm.status(probe=True)
    assert "k-secret" not in json.dumps(st)
    assert st["configured"] and st["reachable"] is True and st["model_id"] == "qwen3.5-4b-q4km"
    fake.close()
    assert llm.status(probe=True)["reachable"] is False
    fake.close = lambda: None


# ── REST: the route and the status surface ──────────────────────────────────────────────────

@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_READ_ONLY", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    llm._reset_for_tests()
    yield
    S._reset_backend()
    llm._reset_for_tests()


def _client(monkeypatch, tokens):
    monkeypatch.setenv("CG_TOKENS", tokens)
    return TestClient(S.build_http_app())


BODY = {"url": "http://127.0.0.1:18080", "key": "k", "model_id": "m", "model_sha256": SHA}


def test_the_admin_token_sets_and_withdraws_the_endpoint(home, monkeypatch):
    c = _client(monkeypatch, "desk:tokA:admin")
    h = {"Authorization": "Bearer tokA"}
    r = c.post("/api/v1/llm/endpoint", headers=h, json=BODY)
    assert r.status_code == 200, r.text
    assert r.json()["configured"] and "k" not in r.json().values()
    assert llm.configured()
    r = c.delete("/api/v1/llm/endpoint", headers=h)
    assert r.status_code == 200 and r.json()["configured"] is False
    assert not llm.configured()


def test_a_writer_token_may_not_configure_the_model(home, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): removing the `_role_allows("admin")` check from
    `_rest_llm_endpoint` let a writer token point the engine at a model (both assertions failed)."""
    c = _client(monkeypatch, "wes:tokW:writer")
    h = {"Authorization": "Bearer tokW"}
    assert c.post("/api/v1/llm/endpoint", headers=h, json=BODY).status_code == 403
    assert c.delete("/api/v1/llm/endpoint", headers=h).status_code == 403
    assert not llm.configured()


def test_a_non_loopback_url_is_a_400_and_changes_nothing(home, monkeypatch):
    c = _client(monkeypatch, "desk:tokA:admin")
    r = c.post("/api/v1/llm/endpoint", headers={"Authorization": "Bearer tokA"},
               json={**BODY, "url": "http://evil.example:80"})
    assert r.status_code == 400 and "this machine" in r.json()["error"]
    assert not llm.configured()


def test_missing_fields_are_400(home, monkeypatch):
    c = _client(monkeypatch, "desk:tokA:admin")
    h = {"Authorization": "Bearer tokA"}
    for drop in ("url", "key", "model_id"):
        body = {k: v for k, v in BODY.items() if k != drop}
        assert c.post("/api/v1/llm/endpoint", headers=h, json=body).status_code == 400, drop
    assert c.post("/api/v1/llm/endpoint", headers=h, json={**BODY, "model_sha256": 5}).status_code == 400


def test_models_status_reports_every_tier_without_loading_anything(home, monkeypatch):
    c = _client(monkeypatch, "rita:tokR:reader")
    before = (S._EMBED, S._CROSS_ENCODER)
    r = c.get("/api/v1/models/status", headers={"Authorization": "Bearer tokR"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"embedder", "reranker", "extractor", "llm"}
    assert "backend" in body["extractor"] and "enabled" in body["extractor"]
    assert body["llm"]["configured"] is False
    assert (S._EMBED, S._CROSS_ENCODER) == before, "a status read must never load a model"
    llm.set_endpoint("http://127.0.0.1:1", "secret-key", "m", SHA)
    body = c.get("/api/v1/models/status", headers={"Authorization": "Bearer tokR"}).json()
    assert body["llm"]["configured"] and "secret-key" not in json.dumps(body)
