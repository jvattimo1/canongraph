"""The setup wizard's ONE action layer (P2): every write surface — the
`canongraph setup submit` CLI and the `setup_apply` MCP tool — dispatches into this
table, so a step can never behave differently depending on who drove it.

Each action is a thin composition of EXISTING tool functions (`server.create_profile`,
`server.ingest_document`, `server.search`, `server.redact`, `server.configure_capture`,
the `cli` config writers) plus the advisory setup state. Nothing here re-implements engine
behavior; an action that can't be a composition belongs in the engine, not here.

Contract (pinned by tests/test_setup_actions.py): `dispatch(name, args)` returns
`{ok: True, ...payload, report: <setup_report>}` on success (`report` omitted for
poll-frequency reads), `{ok: False, error: str}` on failure. Errors are RELAYED VERBATIM —
the UI and the skill show them as-is; nothing downstream rephrases.
"""
import contextlib
import os
import threading
import time
from typing import Dict, Optional

from . import engine

STEPS = ("detect", "install", "create", "topology", "wire", "capture", "smoke", "done")
_WRITABLE_CLIENTS = ("claude-desktop", "cursor", "codex")

_ACTIONS = {}


def _action(fn=None, *, report=True):
    """Register an action. `report=False` marks a poll-frequency read that must stay cheap
    (no readiness probe / backend open on every call)."""
    def register(f):
        _ACTIONS[f.__name__] = (f, report)
        return f
    return register(fn) if fn is not None else register


# ALL wizard writes serialize here, whatever the surface (the setup_apply MCP tool, the CLI).
# The setup state is a read-modify-write JSON file and two threads in one process can reach it,
# so the lock must live at the single choke point they all pass through, not on any one surface.
_DISPATCH_LOCK = threading.RLock()

# Actions that touch the MEMORY rather than the wizard's own advisory state file.
# CG_READ_ONLY must stop all of them; CANONGRAPH_LOCK_MEMORIES additionally stops the
# memory-ADMIN ones (creating a memory, changing capture policy, rewriting a client's MCP config).
_MEMORY_WRITE_ACTIONS = frozenset({
    "create_simple", "create_from_template", "approve_draft", "set_capture", "write_client",
    "smoke_server", "smoke_retract"})
_MEMORY_ADMIN_ACTIONS = frozenset({
    "create_simple", "create_from_template", "approve_draft", "set_capture", "write_client"})


def _env_gate(name: str) -> Optional[str]:
    """Re-assert the environment gates HERE, at the call.

    The verbs underneath (`create_profile`, `configure_capture`, …) carry no internal guard —
    they are protected by `_register_write_tools` DECLINING TO REGISTER them as MCP tools when
    CG_READ_ONLY / CANONGRAPH_LOCK_MEMORIES is set. That protects the MCP surface and nothing
    else, and this action layer is reached by a surface that never touches it: the CLI. Without this check a user who set CG_READ_ONLY=1 precisely to bound an
    agent's blast radius would still have the wizard creating memories and rewriting client MCP
    config — persistence, under a lock that promises the opposite.

    This is the single choke point every surface passes through (see the lock above), so the gate
    belongs here and not on any one of them."""
    if name not in _MEMORY_WRITE_ACTIONS:
        return None
    if os.getenv("CG_READ_ONLY") == "1":
        return (f"CG_READ_ONLY=1: refusing {name!r}. The setup wizard writes to your memory; "
                "unset CG_READ_ONLY to run it.")
    if name in _MEMORY_ADMIN_ACTIONS and os.getenv("CANONGRAPH_LOCK_MEMORIES") == "1":
        return (f"CANONGRAPH_LOCK_MEMORIES=1: refusing {name!r}. Creating a memory, changing "
                "capture policy, and wiring a client are memory-admin actions; unset the lock "
                "to run them.")
    return None


def dispatch(name: str, args: Optional[Dict] = None) -> Dict:
    entry = _ACTIONS.get(name)
    if entry is None:
        return {"ok": False, "error": f"unknown action {name!r}"}
    refusal = _env_gate(name)
    if refusal is not None:
        return {"ok": False, "error": refusal}
    fn, wants_report = entry
    with _DISPATCH_LOCK:
        try:
            payload = fn(**(args or {})) or {}
        except TypeError as e:
            # A bad arg shape (unexpected/missing kwarg) is a caller error, not a crash.
            return {"ok": False, "error": f"invalid arguments for {name!r}: {e}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        if "error" in payload:
            return {"ok": False, "error": payload["error"]}
        result = {"ok": True, **payload}
        if wants_report:
            # The action already committed. A report-generation failure (e.g. a broken active
            # pointer) must not turn a successful mutation into an unhandled exception — surface
            # it as advisory data instead.
            try:
                result["report"] = engine.setup_report()
            except Exception as e:
                result["report_error"] = str(e)
        return result


# ── state + narration ──────────────────────────────────────────────────────────────────────


@_action
def status():
    return {}


@_action
def begin(profile: Optional[str] = None):
    engine.begin_setup(profile=profile)
    return {}


@_action
def complete():
    engine.complete_setup()
    return {}


@_action
def advance(step: str):
    if step not in STEPS:
        return {"error": f"unknown step {step!r} (steps: {', '.join(STEPS)})"}
    # Linear flow: landing on a step means everything strictly before it is behind you.
    engine.update_setup_state(step=step, steps_done=list(STEPS[:STEPS.index(step)]))
    return {}


@_action
def note(text: str, actor: str = "wizard"):
    engine.append_setup_event(text, actor=actor)
    return {}


@_action
def request_revision(text: str):
    engine.append_setup_event(f"Revision requested: {text}", actor="user")
    return {}


# ── memory creation + topology flow ────────────────────────────────────────────────────────


def _create_and_activate(name: str, **kwargs):
    from .. import server as S
    result = S.create_profile(name, **kwargs)
    if "error" in result:
        return result
    # use_profile (not a bare set_active_profile) — the wizard IS init, so creating activates,
    # AND a co-resident MCP server must actually retarget: use_profile repoints the cached
    # backend/_RESOLVED, so a following smoke_server ingests into the NEW memory, not the old
    # one the server was started on.
    switch = S.use_profile(name)
    if isinstance(switch, dict) and "error" in switch:
        return switch
    engine.update_setup_state(profile=name)
    return {"created": result["created"], "topology": result.get("topology")}


@_action
def create_simple(name: str):
    result = _create_and_activate(name)
    if "error" not in result:
        engine.append_setup_event(f"Created memory {name!r} with the starter topology")
    return result


@_action
def create_from_template(name: str, template: str):
    result = _create_and_activate(name, template=template)
    if "error" not in result:
        engine.append_setup_event(f"Created memory {name!r} from the {template!r} template")
    return result


def _draft_summary(topo) -> Dict:
    """The preparsed view the topology surface renders: spec-shaped (by_alias) with empty/
    None fields dropped, so the UI never invents placeholders for absent declarations."""
    dump = topo.model_dump(by_alias=True, exclude_none=True)

    def slim(item: Dict) -> Dict:
        return {k: v for k, v in item.items() if v not in (None, [], {})}

    return {
        "vertical": dump.get("vertical"),
        "entities": [slim(e) for e in dump.get("entities", [])],
        "relationships": [slim(r) for r in dump.get("relationships", [])],
        "queries": [{k: q.get(k) for k in ("id", "description", "params", "match", "return",
                                           "order_by", "cypher")
                     if q.get(k) not in (None, [])} for q in dump.get("queries", [])],
    }


@_action
def submit_draft(yaml: str, source: str = "assistant"):
    """Store a topology draft with its validation verdict. A draft with errors is a VALID
    submission (ok: True) — the validation panel is a rendered state, not a transport
    failure. The previous draft's summary is kept as the diff base (never silently swap)."""
    import yaml as _yaml
    from ..topology import Topology, validate_topology

    errors, summary = [], None
    try:
        data = _yaml.safe_load(yaml)
        topo = Topology.model_validate(data)
        errors = list(validate_topology(topo))
        summary = _draft_summary(topo)
    except Exception as e:
        errors = [str(e)]

    prior = (engine.read_setup_state() or {}).get("draft")
    draft = {
        "yaml": yaml,
        "source": source,
        "version": (prior or {}).get("version", 0) + 1,
        "issues": {"errors": errors, "advisories": []},
        "summary": summary,
        "prev": ({"version": prior["version"], "summary": prior.get("summary")}
                 if prior and prior.get("summary") and not prior.get("approved") else None),
    }
    engine.update_setup_state(draft=draft)
    engine.append_setup_event(
        f"Draft v{draft['version']} submitted"
        + (f" — {len(errors)} blocker(s)" if errors else " — validates clean"),
        actor=source)
    return {}


@_action
def approve_draft(name: str):
    state = engine.read_setup_state() or {}
    draft = state.get("draft")
    if not draft:
        return {"error": "no draft to approve — submit one first"}
    if draft["issues"]["errors"]:
        return {"error": "the draft has blockers — fix them before approving"}
    result = _create_and_activate(name, from_spec_yaml=draft["yaml"])
    if "error" in result:
        return result
    engine.update_setup_state(draft={**draft, "approved": True, "prev": None})
    engine.append_setup_event(f"Topology approved — memory {name!r} created")
    return result


# ── client wiring + capture ────────────────────────────────────────────────────────────────


@_action
def write_client(client: str):
    """Merge the canongraph entry into one client's config file, via the SAME (now pure)
    writers the CLI uses — they RETURN their text, so this never swaps process-global streams
    (which would corrupt the MCP stdio server's protocol output). The target path is always
    the client's canonical location: there is deliberately no caller-supplied path, so this
    write can't be steered to an arbitrary file. On a refusal the writer's message IS the
    error (relay verbatim — it names the fix)."""
    if client not in _WRITABLE_CLIENTS:
        return {"error": f"unknown client {client!r} (one of: {', '.join(_WRITABLE_CLIENTS)})"}
    from .. import cli
    from .. import client_repair
    from ..clients_rest import resolve_command

    # The same entry the app's Connect button writes: the app's stable launcher with `serve` and
    # NO project name, so the client follows the project open in the app.
    which, _kind = resolve_command()
    path = cli._client_config_path(client)
    try:
        client_repair.repair_client(client, path, which or "canongraph")
    except client_repair.RepairRefused as e:
        return {"error": str(e)}
    out = ""
    engine.append_setup_event(f"Wired {client} ({path})")
    return {"written": path, "detail": out.strip(), "binary_on_path": bool(which)}


@_action
def set_capture(auto: Optional[bool] = None, demote_floor: Optional[float] = None):
    from .. import server as S
    result = S.configure_capture(auto=auto, demote_floor=demote_floor)
    if "error" in result:
        return result
    engine.append_setup_event("Capture preferences saved")
    return {}


# ── smoke test halves ──────────────────────────────────────────────────────────────────────


def _log_head(profile_name: str) -> int:
    from ..profile import resolve_read_profile
    from ..viewer import _open_log_store
    log = _open_log_store(resolve_read_profile(profile_name))
    try:
        return log.head_event_id()
    finally:
        with contextlib.suppress(Exception):
            log.close()


def _smoke_profile() -> Optional[str]:
    state = engine.read_setup_state() or {}
    if state.get("profile"):
        return state["profile"]
    from ..profile import resolve_profile
    return resolve_profile().name


@_action
def smoke_server():
    """The server half of the payoff: ingest one marked canary document, search it back,
    return the recall WITH its provenance. Timings are real stage clocks — ingest covers
    store+embed+index (that is how the pipeline actually stages); search is search."""
    from .. import server as S
    profile = _smoke_profile()
    doc_id = f"setup-canary-{int(time.time())}"
    text = (f"CanonGraph setup completed on {time.strftime('%Y-%m-%d')} — this canary "
            f"fact proves storage, embedding, indexing and search on this memory.")
    query = "CanonGraph setup completed"

    t0 = time.perf_counter()
    result = S.ingest_document(doc_id=doc_id, text=text, source="setup-wizard",
                               profile=profile)
    ingest_ms = round((time.perf_counter() - t0) * 1000)
    if isinstance(result, dict) and "error" in result:
        return result

    t0 = time.perf_counter()
    hits = S.search(query, profile=profile, top_k=3)
    search_ms = round((time.perf_counter() - t0) * 1000)
    if isinstance(hits, dict) and "error" in hits:
        return hits
    passages = hits.get("passages") or []
    ours = next((p for p in passages if p.get("doc_id") == doc_id), None)
    if ours is None:
        return {"error": "the canary was stored but search did not find it — "
                         "run `canongraph doctor` and check the embedder"}

    recall = {"text": ours.get("text") or text, "doc_id": doc_id,
              "source": "setup-wizard", "observed_at": engine._now_iso(),
              # The REAL query the wizard searched — so the payoff's "You ask" line shows what
              # actually ran, never a fabricated question the system never processed.
              "query": query}
    timings = {"ingest_ms": ingest_ms, "search_ms": search_ms}
    # Persist the payoff (recall + timings), not just the fact it passed — so a reload or a
    # resumed-after-restart smoke step RE-RENDERS the provenance chain from state instead of
    # re-running smoke_server (which would ingest a SECOND canary). The surface keys its
    # "already ran" decision off smoke.server == "ok".
    engine.update_setup_state(smoke={
        "server": "ok", "canary_doc_id": doc_id, "at": engine._now_iso(),
        "recall": recall, "timings": timings,
        # Baseline AFTER our own writes: anything past this head is, by definition,
        # not the wizard's — the honest signal for the client-side half.
        "baseline_event_id": _log_head(profile),
    })
    engine.append_setup_event("Smoke test passed — canary stored and recalled")
    return {"recall": recall, "timings": timings}


@_action
def smoke_retract():
    from .. import server as S
    state = engine.read_setup_state() or {}
    smoke = state.get("smoke") or {}
    doc_id = smoke.get("canary_doc_id")
    if not doc_id:
        return {"error": "no canary to retract"}
    profile = _smoke_profile()
    result = S.redact(doc_id, profile=profile)
    if isinstance(result, dict) and "error" in result:
        return result
    engine.update_setup_state(smoke={**smoke, "canary_doc_id": None, "retracted": True,
                                     "baseline_event_id": _log_head(profile)})
    engine.append_setup_event("Canary retracted — the memory starts empty")
    return {}


@_action(report=False)
def smoke_client_check():
    """Poll-frequency read for the client-side half: has the user's AI client WRITTEN to this
    memory past the smoke baseline? A new log event proves the client -> MCP server -> log
    write path end to end — the half that actually matters (a client that can read but not
    write is the real failure). This is why the surface + skill ask the user to have their
    assistant REMEMBER something (a write), not recall something (a read leaves no log trace).

    Any write past baseline counts as proof: if background auto-capture drains first, the
    pipe is equally proven. Log-store only — cheap, lock-safe. Poll-frequency, so it returns
    no report."""
    state = engine.read_setup_state() or {}
    smoke = state.get("smoke") or {}
    baseline = smoke.get("baseline_event_id")
    if baseline is None:
        return {"verified": False, "reason": "run the server-side smoke test first"}
    verified = _log_head(_smoke_profile()) > baseline
    if verified and not smoke.get("client_verified"):
        engine.update_setup_state(smoke={**smoke, "client_verified": True})
        engine.append_setup_event("Client-side write detected — the whole pipe works")
    return {"verified": verified}
