"""Deliverable 5 — the JEV-style scorer: `llm.score(prompt, labels)` reads next-token logprobs from
ONE forward pass (max_tokens 1, `logprobs` + `top_logprobs`), verifies every label is a single
token through `/tokenize`, and renormalizes over the labels. Wired into the policy as a VETO.

Against a real fake server (http.server on a thread), like tests/test_llm.py."""
import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from canongraph import llm
from canongraph.autonomy import logfold, scoring
from tests.autonomy_fixtures import find, mem  # noqa: F401

TOKENS = {"A": 32, "B": 33, "C": 34, "yes": 9405}


class FakeLogprobs:
    def __init__(self):
        self.requests = []
        self.top = [{"id": 33, "token": "B", "logprob": math.log(0.6)},
                    {"id": 32, "token": "A", "logprob": math.log(0.3)},
                    {"id": 34, "token": "C", "logprob": math.log(0.05)},
                    {"id": 7, "token": "The", "logprob": math.log(0.05)}]
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                fake.requests.append((self.path, body))
                if self.path == "/tokenize":
                    c = body["content"]
                    ids = [TOKENS[c]] if c in TOKENS else [1299, 1493]
                    return self._send({"tokens": ids})
                self._send({"choices": [{"message": {"content": "B"}, "logprobs": {
                    "content": [{"id": 33, "token": "B", "logprob": math.log(0.6),
                                 "top_logprobs": fake.top}]}}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def fake():
    llm._reset_for_tests()
    f = FakeLogprobs()
    llm.set_endpoint(f.url, "k", "qwen3.5-4b-q4km", "a" * 64)
    yield f
    f.close()
    llm._reset_for_tests()


def test_score_is_one_forward_pass_renormalized_over_the_labels(fake):
    """DELIBERATE-BREAK (applied, failed, restored): dropping `max_tokens=1` (building the request
    with the default 512) — the one-token assertion on the request failed."""
    r = llm.score("Q?", ["A", "B", "C"])
    assert r["probs"] == pytest.approx({"A": 0.3 / 0.95, "B": 0.6 / 0.95, "C": 0.05 / 0.95},
                                       rel=1e-4)
    assert r["label"] == "B" and r["mass"] == pytest.approx(0.95, rel=1e-4)
    assert r["missing"] == [] and r["model_id"] == "qwen3.5-4b-q4km" and r["prompt_sha256"]
    (path, body), = [x for x in fake.requests if x[0] == "/v1/chat/completions"]
    assert body["max_tokens"] == 1 and body["logprobs"] is True and body["top_logprobs"] >= 3
    assert body["temperature"] == 0


def test_a_multi_token_label_is_refused(fake):
    with pytest.raises(ValueError, match="2 tokens"):
        llm.score("Q?", ["yes", "unclear"])


def test_a_label_outside_the_top_k_gets_the_floor_and_is_reported(fake):
    fake.top = [t for t in fake.top if t["token"] != "C"]
    r = llm.score("Q?", ["A", "B", "C"])
    assert r["missing"] == ["C"]
    assert r["probs"]["C"] <= r["probs"]["A"]        # the floor never flatters a missing label


def test_no_endpoint_means_no_score():
    llm._reset_for_tests()
    assert llm.score("Q?", ["A", "B"]) is None


def test_a_no_from_the_scorer_vetoes_an_automatic_acceptance(mem, fake, monkeypatch):
    """VETO AFTER (2.1): with a model configured the finding is written at once as TENTATIVE (the
    fast lane never waits); it is NOT `auto` until the check runs. The check is recorded as a
    `finding_scored` event, and p(no) >= 0.5 demotes the tentative fact to Needs you — even a
    corroborated one.

    DELIBERATE-BREAK (applied, failed, restored): `features` never setting `scorer_veto` — the
    corroborated Kestrel finding was upgraded to auto after scoring and the status assert
    failed."""
    from canongraph.autonomy import engine
    S = mem
    monkeypatch.setenv("CG_CONDUCTOR", "on")
    S.ingest_document("a.md", "Kestrel Growth Partners signed the letter of intent.",
                      source="a.md")
    S.ingest_document("b.md", "The buyer, Kestrel Growth Partners, is in diligence.",
                      source="b.md")
    (k,) = find(S, "Kestrel Growth Partners")
    assert k["status"] == "accepted"                               # at once...
    assert S.describe_entity("Kestrel Growth Partners")["trust"] == "tentative"   # ...not auto
    out = scoring.score_pending(S)
    assert out["scored"] >= 1
    f = logfold.cached(S._store())
    assert f.scored[k["proposal_id"]]["probs"]["no"] == pytest.approx(0.6 / 0.95, rel=1e-3)
    assert engine.apply_vetoes(S)["vetoed"] == 1
    engine.sweep(S)
    assert find(S, "Kestrel Growth Partners")[0]["status"] == "pending"
    # A later score (a re-check, a better model) is a NEW event; the latest is what the policy
    # reads — and a clean one lets the corroborated finding through.
    S._store().append_events([{"kind": "finding_scored", "payload": {
        "proposal_id": k["proposal_id"], "task": "claim_supported",
        "probs": {"yes": 0.9, "no": 0.05, "unclear": 0.05},
        "model": {"model_id": "qwen3.5-4b-q4km"}}}])
    engine.sweep(S)
    assert find(S, "Kestrel Growth Partners")[0]["status"] == "accepted"
    assert S.describe_entity("Kestrel Growth Partners")["trust"] == "auto"


def test_the_claim_prompt_names_the_type_and_its_definition():
    class T:
        class E:
            key, description = "organization", "A company, fund, firm or institution."
        entities = [E]
        relationships = []
    p = scoring.prompt_for({"kind": "entity", "entity_type": "organization",
                            "entity_key": "Harbor Route", "properties": {"name": "Harbor Route"}},
                           "Harbor Route is the flagship product.", T)
    assert "Harbor Route is an organization (A company, fund, firm or institution.)" in p
    assert p.rstrip().endswith("C = unclear.")
