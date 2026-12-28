"""The local conductor model, as the engine sees it: an OpenAI-compatible endpoint that may or may
not be there.

WHAT THIS IS. The desktop shell supervises a `llama-server` child (desktop/src-tauri/src/
llm_server.rs) and, once its `/health` says the model is loaded, tells the engine where it is with
`POST /api/v1/llm/endpoint {url, key, model_id, model_sha256}` — and `DELETE` when it goes away.
This module holds that endpoint and is the ONLY code in the engine that talks to the model.

═══ THE INVARIANTS (HANDOFF.md, "The Model in the Box") ═══

1. THE FAST PATH NEVER WAITS ON THE MODEL. Nothing here is called from parse → chunk → embed →
   index → cite. Every call has a hard timeout, and with no endpoint every entry point returns
   `None` immediately, without touching the network. A hung model is a missing feature, never a
   dead app.

2. THE MODEL CONDUCTS, THE LOG REMEMBERS, REPLAY OBEYS THE LOG. `decide()` returns exactly what a
   caller must record as an event — model id AND weights hash, the hash of the exact request that
   was sent, the ids of the inputs it saw, and the raw output — so replay reads the decision back
   and never re-asks the model. Wiring any engine decision to it is part B; this module records
   nothing itself.

3. THE KEY NEVER LEAVES LOOPBACK. `set_endpoint` refuses any URL that is not http://127.0.0.1 /
   localhost / [::1] with an explicit port. The endpoint route is admin-gated, but a gate is one
   bug away from open; this is the second lock, so that even a mis-set endpoint cannot make the
   engine ship prompts built from the user's documents (and a bearer key) to another machine.

No new dependencies: urllib + json + hashlib, the same as the rest of the engine's HTTP clients.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

# Generous for a background conductor job on a 4B model (tens of tok/s), and still a deadline: a
# request that has not come back in a minute is a wedged server, and the caller must move on.
DEFAULT_TIMEOUT = float(os.getenv("CG_LLM_TIMEOUT", "60") or 60)
PROBE_TIMEOUT = 1.5

_LOOPBACK_NAMES = {"localhost"}


class ModelUnavailable(RuntimeError):
    """Raised ONLY by `chat`/`decide` called with `strict=True`, when the model could not be
    reached at all (refused, timed out, HTTP error, dropped connection) — as distinct from "it
    answered, but not in the schema's terms", which stays a `None`.

    A conductor JOB needs that distinction: a malformed answer on one chunk is skipped, but a model
    that went away mid-document must fail the whole job WITHOUT filing the half it had gathered
    (Phase 5 gate: kill llama-server mid-job -> no partial events). Every other caller keeps the
    non-strict contract, where both cases are `None`."""

_LOCK = threading.Lock()
_ENDPOINT: Optional[Dict[str, Any]] = None
_STATS: Dict[str, Any] = {"calls": 0, "failures": 0, "last_error": None, "last_ok_at": None}


# ── the endpoint ─────────────────────────────────────────────────────────────────────────────

def _is_loopback_host(host: str) -> bool:
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_url(url: str) -> str:
    """The canonical `http://host:port` for a loopback llama-server, or ValueError.

    Parsed, then checked — not string-matched: `http://127.0.0.1.evil.example:80`,
    `http://127.0.0.1@evil.example:80` and `https://…` all start with the right characters."""
    if not isinstance(url, str) or not url:
        raise ValueError("url is required")
    p = urllib.parse.urlsplit(url)
    if p.scheme != "http":
        raise ValueError("the local model endpoint must be plain http on loopback")
    if p.username is not None or p.password is not None:
        raise ValueError("the local model endpoint may not carry credentials in its URL")
    host = p.hostname or ""
    if not _is_loopback_host(host):
        raise ValueError("the local model endpoint must be on this machine (127.0.0.1)")
    try:
        port = p.port
    except ValueError:
        raise ValueError("the local model endpoint has an invalid port")
    if not port:
        raise ValueError("the local model endpoint must name its port")
    if p.path not in ("", "/") or p.query or p.fragment:
        raise ValueError("the local model endpoint is a bare origin (no path, query or fragment)")
    shown = f"[{host}]" if ":" in host else host
    return f"http://{shown}:{port}"


def set_endpoint(url: str, key: str, model_id: str, model_sha256: Optional[str] = None) -> Dict:
    """Point the engine at a ready llama-server. Raises ValueError on a bad URL or key."""
    global _ENDPOINT
    origin = validate_url(url)
    if not isinstance(key, str) or not key:
        raise ValueError("key is required")
    if not isinstance(model_id, str) or not model_id:
        raise ValueError("model_id is required")
    if model_sha256 is not None and not (isinstance(model_sha256, str) and len(model_sha256) == 64
                                         and all(c in "0123456789abcdef" for c in model_sha256)):
        raise ValueError("model_sha256 must be 64 lowercase hex characters")
    with _LOCK:
        _ENDPOINT = {"url": origin, "key": key, "model_id": model_id,
                     "model_sha256": model_sha256, "set_at": time.time()}
        _STATS.update(last_error=None)
    return status()


def clear_endpoint() -> Dict:
    global _ENDPOINT
    with _LOCK:
        _ENDPOINT = None
    return status()


def _snapshot() -> Optional[Dict[str, Any]]:
    with _LOCK:
        return dict(_ENDPOINT) if _ENDPOINT else None


def configured() -> bool:
    return _snapshot() is not None


def status(probe: bool = False) -> Dict[str, Any]:
    """What Settings → AI shows. Never includes the key.

    `probe=True` adds a live `/health` check (bounded by PROBE_TIMEOUT); the default reads only
    what this process already knows, so a status poll can never be slowed by the model."""
    ep = _snapshot()
    with _LOCK:
        stats = dict(_STATS)
    out: Dict[str, Any] = {
        "configured": ep is not None,
        "url": ep["url"] if ep else None,
        "model_id": ep["model_id"] if ep else None,
        "model_sha256": ep["model_sha256"] if ep else None,
        "calls": stats["calls"],
        "failures": stats["failures"],
        "last_error": stats["last_error"],
        "last_ok_at": stats["last_ok_at"],
        "reachable": None,
    }
    if probe and ep:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(ep["url"] + "/health", timeout=PROBE_TIMEOUT) as r:
                out["reachable"] = r.status == 200
        except Exception:  # noqa: BLE001 - any failure is "not reachable", reported as such
            out["reachable"] = False
    return out


def _note(ok: bool, error: Optional[str] = None) -> None:
    with _LOCK:
        _STATS["calls"] += 1
        if ok:
            _STATS["last_ok_at"] = time.time()
            _STATS["last_error"] = None
        else:
            _STATS["failures"] += 1
            _STATS["last_error"] = error


# ── the client ───────────────────────────────────────────────────────────────────────────────

def _post(ep: Mapping[str, Any], path: str, body: Dict, timeout: float) -> Dict:
    req = urllib.request.Request(
        ep["url"] + path, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {ep['key']}"})
    # No proxies, ever: the endpoint is loopback, and an HTTP(S)_PROXY in the environment must not
    # be handed prompts built from the user's documents.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def response_format(schema: Mapping[str, Any], name: str = "output") -> Dict:
    """The OpenAI `json_schema` response format. llama-server compiles it to a GBNF grammar, so
    the model CANNOT emit tokens outside the schema — the parse below is a check, not a hope."""
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": dict(schema)}}


def build_request(messages: Sequence[Mapping[str, str]], *, model: Optional[str] = None,
                  schema: Optional[Mapping[str, Any]] = None, schema_name: str = "output",
                  max_tokens: int = 512) -> Dict:
    """The exact body sent. Deterministic decoding (temperature 0, fixed seed) so the SAME request
    against the SAME weights is as close to reproducible as llama.cpp makes it — which matters for
    debugging a decision, even though replay never depends on it (it reads the recorded output)."""
    body: Dict[str, Any] = {
        "messages": [dict(m) for m in messages],
        "temperature": 0,
        "seed": 0,
        "max_tokens": int(max_tokens),
        "stream": False,
        # Belt to the server's `--reasoning off`: no thinking preamble in a constrained answer.
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if model:
        body["model"] = model
    if schema is not None:
        body["response_format"] = response_format(schema, schema_name)
    return body


def chat(messages: Sequence[Mapping[str, str]], *, schema: Optional[Mapping[str, Any]] = None,
         schema_name: str = "output", max_tokens: int = 512,
         timeout: Optional[float] = None, strict: bool = False) -> Optional[Dict[str, Any]]:
    """One chat completion, or None (no endpoint, timeout, HTTP error, malformed reply).

    Returns {"content", "model", "usage", "timings", "request"}. With `schema`, `content` is the
    raw JSON text; `decide` is the caller that parses and checks it.

    `strict=True` raises `ModelUnavailable` for the transport failures (see that class) instead of
    returning None; "no endpoint configured" is still None, because that is a setting, not a
    failure."""
    ep = _snapshot()
    if ep is None:
        return None
    body = build_request(messages, model=ep["model_id"], schema=schema, schema_name=schema_name,
                         max_tokens=max_tokens)
    try:
        reply = _post(ep, "/v1/chat/completions", body, timeout or DEFAULT_TIMEOUT)
        content = reply["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("reply content is not text")
    except urllib.error.HTTPError as exc:
        _note(False, f"HTTP {exc.code} from the local model")
        if strict:
            raise ModelUnavailable(f"HTTP {exc.code} from the local model") from exc
        return None
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        # It answered, but not in the OpenAI shape: a malformed reply, not a missing model.
        _note(False, f"{type(exc).__name__}: {exc}")
        return None
    except Exception as exc:  # noqa: BLE001 - timeout, refused, reset: all mean "no answer"
        _note(False, f"{type(exc).__name__}: {exc}")
        if strict:
            raise ModelUnavailable(f"the local model did not answer: {type(exc).__name__}: {exc}") \
                from exc
        return None
    _note(True)
    return {"content": content, "model": reply.get("model"), "usage": reply.get("usage"),
            "timings": reply.get("timings"), "request": body}


# ── schema check (the subset conductor schemas use) ──────────────────────────────────────────

_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def conforms(value: Any, schema: Mapping[str, Any]) -> bool:
    """Does `value` satisfy `schema`? The subset: type, properties, required,
    additionalProperties: false, items, enum, const, anyOf, minItems/maxItems.

    The grammar already constrains decoding; this is the independent check that what we RECORD
    matches what we asked for (a truncated reply at max_tokens is valid-prefix JSON that fails to
    parse; a server that silently ignored `response_format` would fail here)."""
    if "anyOf" in schema:
        # One alternative per allowed shape (the conductor uses it so a relationship's endpoint
        # enums follow its own declared types). Plain alternatives, no sibling keywords.
        return any(conforms(value, alt) for alt in schema["anyOf"])
    if "enum" in schema and value not in schema["enum"]:
        return False
    if "const" in schema and value != schema["const"]:
        return False
    t = schema.get("type")
    if isinstance(t, list):
        return any(conforms(value, {**schema, "type": x}) for x in t)
    if t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return False
    elif t == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
    elif t is not None:
        py = _TYPES.get(t)
        if py is None or not isinstance(value, py) or (t != "boolean" and isinstance(value, bool)):
            return False
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        if any(k not in value for k in schema.get("required") or []):
            return False
        if schema.get("additionalProperties") is False and any(k not in props for k in value):
            return False
        return all(conforms(value[k], s) for k, s in props.items() if k in value)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            return False
        items = schema.get("items")
        return all(conforms(v, items) for v in value) if items else True
    return True


# ── decide: the recordable unit ──────────────────────────────────────────────────────────────

SYSTEM_PROMPT = (
    "You are the conductor inside CanonGraph, a local knowledge-graph app. Answer ONLY with JSON "
    "that matches the given schema. Use only the numbered inputs you are given; if they do not "
    "support an answer, say so in the schema's terms rather than guessing.")


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _normalise_inputs(inputs: Iterable[Any]) -> List[Dict[str, str]]:
    out = []
    for item in inputs:
        if isinstance(item, Mapping):
            iid, text = item.get("id"), item.get("text")
        else:
            iid, text = item
        if not isinstance(iid, str) or not iid or not isinstance(text, str):
            raise ValueError("each input must be {'id': str, 'text': str}")
        out.append({"id": iid, "text": text})
    return out


def render_messages(prompt: str, inputs: Sequence[Mapping[str, str]]) -> List[Dict[str, str]]:
    blocks = "\n\n".join(f"[{i['id']}]\n{i['text']}" for i in inputs)
    user = prompt if not inputs else f"{prompt}\n\nINPUTS:\n\n{blocks}"
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def decide(task: str, schema: Mapping[str, Any], prompt: str, inputs: Iterable[Any], *,
           max_tokens: int = 512, timeout: Optional[float] = None,
           strict: bool = False) -> Optional[Dict[str, Any]]:
    """Ask the conductor one schema-constrained question. Returns None when there is no model, it
    did not answer in time, or its answer does not conform — the caller then does what it did
    before the model existed.

    On success, EXACTLY what must be recorded as an event (part B wires it):

        task           the decision kind, e.g. "schema.induce"
        output         the parsed, schema-conforming JSON
        raw            the text the model returned, byte for byte
        model_id       which catalog model answered
        model_sha256   the weights it answered with (from the verified manifest)
        prompt_sha256  sha256 of the canonical JSON of the full request body — messages, schema,
                       decoding params; NOT the key, which is never in the body
        input_ids      the ids of the inputs (chunk ids) the model saw, in order
        usage, latency_ms
    """
    if not isinstance(task, str) or not task:
        raise ValueError("task is required")
    items = _normalise_inputs(inputs)
    ep = _snapshot()
    if ep is None:
        return None
    messages = render_messages(prompt, items)
    started = time.monotonic()
    reply = chat(messages, schema=schema, schema_name=task.replace(".", "_")[:64],
                 max_tokens=max_tokens, timeout=timeout, strict=strict)
    if reply is None:
        return None
    raw = reply["content"]
    try:
        output = json.loads(raw)
    except ValueError:
        _note(False, f"{task}: the model's answer was not valid JSON (truncated at max_tokens?)")
        return None
    if not conforms(output, schema):
        _note(False, f"{task}: the model's answer does not match the schema")
        return None
    return {
        "task": task,
        "output": output,
        "raw": raw,
        "model_id": ep["model_id"],
        "model_sha256": ep["model_sha256"],
        "prompt_sha256": hashlib.sha256(_canonical(reply["request"])).hexdigest(),
        "input_ids": [i["id"] for i in items],
        "usage": reply.get("usage"),
        "timings": reply.get("timings"),
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


# ── score: a graded decision in ONE forward pass (the JEV pattern) ──────────────────────────
#
# `decide` GENERATES an answer. For a closed question ("does this quote state this claim? A yes /
# B no / C unclear") that is wasteful and throws the model's uncertainty away: the one token it
# emits hides how close the runner-up was. `score` asks for exactly ONE token and reads the
# next-token log-probabilities the server reports (`/v1/chat/completions` with `logprobs` +
# `top_logprobs`, supported by the pinned llama.cpp b11146 — measured), then renormalizes over the
# label set only (a restricted softmax). Every label must be a SINGLE token, checked once per
# endpoint through the server's own `/tokenize`, because a two-token label's first-token
# probability is not the label's probability.
#
# NOT CALIBRATED BY ITSELF. A softmax over three letters is a ranking signal; whether 0.8 means
# "right 80% of the time" is exactly what spot-checks measure (canongraph/autonomy). The policy
# therefore uses it only to LOWER a finding's score (min with the extractor's), never to raise it.

_TOKEN_CACHE: Dict[tuple, int] = {}
SCORE_TOP_LOGPROBS = 20
# The conductor's SYSTEM_PROMPT asks for JSON, which pulls the first token towards "{" (measured:
# the three letters then held 12% of the mass instead of 66%). A graded question gets its own.
SCORE_SYSTEM_PROMPT = ("You are a careful fact checker inside CanonGraph, a local knowledge-graph "
                       "app. Answer with exactly one letter and nothing else.")


def label_token(label: str, ep: Optional[Mapping[str, Any]] = None,
                timeout: float = PROBE_TIMEOUT * 2) -> int:
    """The single token id `label` encodes to on the configured model; ValueError when it is not
    exactly one token (a label like "unclear" is two on Qwen — use a letter)."""
    ep = ep or _snapshot()
    if ep is None:
        raise ValueError("no local model is configured")
    key = (ep["url"], ep["model_id"], label)
    if key not in _TOKEN_CACHE:
        reply = _post(ep, "/tokenize", {"content": label, "add_special": False}, timeout)
        toks = reply.get("tokens") or []
        ids = [t["id"] if isinstance(t, dict) else t for t in toks]
        if len(ids) != 1:
            raise ValueError(f"label {label!r} is {len(ids)} tokens on {ep['model_id']}, not one "
                             "— the score of its first token would not be the label's score")
        _TOKEN_CACHE[key] = int(ids[0])
    return _TOKEN_CACHE[key]


def score(prompt: str, labels: Sequence[str], *, system: Optional[str] = None,
          timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Probabilities over `labels` for the model's NEXT token after `prompt`, from one forward
    pass. Returns None with no endpoint or on any failure (the caller proceeds without it).

    `{probs: {label: p}, label, mass, missing, model_id, model_sha256, prompt_sha256,
    latency_ms}` — `probs` is the restricted softmax over the labels; `mass` is how much of the
    model's full next-token distribution the labels held (low mass = the model wanted to say
    something else, and the probs deserve less weight); `missing` lists labels not among the
    top-k (given the smallest reported log-probability — an upper bound, so never flattering)."""
    import math
    labels = list(labels)
    if len(labels) < 2 or len(set(labels)) != len(labels):
        raise ValueError("score needs at least two distinct labels")
    ep = _snapshot()
    if ep is None:
        return None
    try:
        ids = {lab: label_token(lab, ep) for lab in labels}
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - tokenize unreachable: no score, like any failure
        _note(False, f"tokenize: {type(exc).__name__}: {exc}")
        return None
    msgs = [{"role": "system", "content": system or SCORE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt}]
    body = build_request(msgs, model=ep["model_id"], max_tokens=1)
    body["logprobs"] = True
    body["top_logprobs"] = SCORE_TOP_LOGPROBS
    started = time.monotonic()
    try:
        reply = _post(ep, "/v1/chat/completions", body, timeout or DEFAULT_TIMEOUT)
        top = reply["choices"][0]["logprobs"]["content"][0]["top_logprobs"]
    except Exception as exc:  # noqa: BLE001 - no answer / no logprobs: no score
        _note(False, f"score: {type(exc).__name__}: {exc}")
        return None
    _note(True)
    by_id = {}
    for t in top:
        if isinstance(t, dict) and t.get("id") is not None:
            by_id[int(t["id"])] = float(t["logprob"])
    floor = min(by_id.values()) if by_id else -30.0
    lps, missing = {}, []
    for lab, tid in ids.items():
        if tid in by_id:
            lps[lab] = by_id[tid]
        else:
            lps[lab] = floor
            missing.append(lab)
    m = max(lps.values())
    ex = {lab: math.exp(v - m) for lab, v in lps.items()}
    z = sum(ex.values())
    probs = {lab: round(v / z, 6) for lab, v in ex.items()}
    return {"probs": probs, "label": max(probs, key=probs.get),
            "mass": round(sum(math.exp(lps[lab]) for lab in labels if lab not in missing), 6),
            "missing": missing, "model_id": ep["model_id"], "model_sha256": ep["model_sha256"],
            "prompt_sha256": hashlib.sha256(_canonical(body)).hexdigest(),
            "latency_ms": int((time.monotonic() - started) * 1000)}


def _reset_for_tests() -> None:
    global _ENDPOINT
    with _LOCK:
        _ENDPOINT = None
        _STATS.update(calls=0, failures=0, last_error=None, last_ok_at=None)
    _TOKEN_CACHE.clear()
