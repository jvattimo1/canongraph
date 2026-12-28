"""EVERY registered MCP write tool refuses AT THE CALL — enumerated from the registry, not by hand.

The MCP twin of tests/test_rest_write_gates.py. This repo has shipped "gated at registration, not
at the call" eight times: `_register_write_tools` drops write tools under CG_READ_ONLY=1 and
`_role_guarded` wraps them for the role check, but a direct Python call, a REST handler, the CLI or
another verb never passes through either. So this walks the tools a read-write server actually
registers, keeps the ones annotated `readOnlyHint=False`, and calls the MODULE-LEVEL function (not
the registered wrapper) directly with dummy arguments — the gate must fire before any argument is
looked at.

Refusal is either a returned `{"error": ...}` naming the reason (data writes, `_gate_data_write`)
or a raised `MemoryAdminDenied` (memory-admin verbs, `authz.require_memory_admin`).

DELIBERATE-BREAK (applied, failed, restored): deleting `@_gate_data_write` from `redact` fails
`test_every_write_tool_refuses_under_read_only[redact]` and `..._a_reader_role[redact]`; deleting
the `_data_write_refusal("prune")` line from `prune` fails both `[prune]` cases.
"""
import asyncio
import inspect
import typing

import pytest

from canongraph import server as S
from canongraph.authz import _REQUEST_ROLE, MemoryAdminDenied


def _registered_write_tools():
    tools = asyncio.run(S.mcp.list_tools())
    return sorted(t.name for t in tools
                  if t.annotations is not None and t.annotations.readOnlyHint is False)


WRITE_TOOLS = _registered_write_tools()


def _dummy(param: inspect.Parameter):
    ann = param.annotation
    origin = typing.get_origin(ann)
    if ann is bool:
        return True
    if ann in (int, float):
        return 1
    if ann is dict or origin is dict or ann is typing.Dict:
        return {}
    if ann is list or origin is list or ann is typing.List:
        return []
    return "x"


def _call(name):
    fn = getattr(S, name)
    kwargs = {p.name: _dummy(p) for p in inspect.signature(fn).parameters.values()
              if p.default is inspect.Parameter.empty
              and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)}
    # `confirm=True` where a verb has one: a refusal must not be the verb's own preview step.
    if "confirm" in inspect.signature(fn).parameters:
        kwargs["confirm"] = True
    return fn(**kwargs)


def _assert_refused(name, needle):
    try:
        out = _call(name)
    except MemoryAdminDenied as e:
        assert needle in str(e), f"{name} refused, but not for the expected reason: {e}"
        return
    assert isinstance(out, dict) and "error" in out, f"`{name}` ran when called directly: {out!r}"
    assert needle in out["error"], f"{name} errored, but not with the gate: {out['error']}"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    # Isolated: an UNGATED verb reaches the backend, and it must reach a throwaway one.
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    yield
    S._reset_backend()


def test_the_registry_has_write_tools_to_check():
    # Guards the guard: an enumeration that returned nothing would make every case below vacuous.
    assert len(WRITE_TOOLS) >= 15, WRITE_TOOLS
    assert {"ingest", "redact", "retract", "merge", "schema", "delete_profile"} <= set(WRITE_TOOLS)


@pytest.mark.parametrize("name", WRITE_TOOLS)
def test_every_write_tool_refuses_under_read_only(home, monkeypatch, name):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    _assert_refused(name, "CG_READ_ONLY")


@pytest.mark.parametrize("name", WRITE_TOOLS)
def test_every_write_tool_refuses_a_reader_role(home, name):
    token = _REQUEST_ROLE.set("reader")
    try:
        _assert_refused(name, "forbidden")
    finally:
        _REQUEST_ROLE.reset(token)


def test_prune_read_modes_are_not_gated(home, monkeypatch):
    """The folded read-only modes stay reads: gating them would make a preview impossible for
    exactly the reader who most needs to look before anyone acts."""
    token = _REQUEST_ROLE.set("reader")
    try:
        for mode in ("preview", "status"):
            out = S.prune(mode=mode)
            assert "forbidden" not in str(out.get("error", "")), (mode, out)
    finally:
        _REQUEST_ROLE.reset(token)


def test_propose_kinds_route_to_the_folded_producers(home, monkeypatch):
    """Phase 2 folded `propose_duplicates` / `propose_drift` into `propose(kind=...)`."""
    monkeypatch.setattr(S, "propose_duplicates", lambda **kw: {"routed": "duplicates", **kw})
    monkeypatch.setattr(S, "propose_drift", lambda **kw: {"routed": "drift", **kw})
    assert S.propose(kind="duplicates", entity_type="company", limit=3) == {
        "routed": "duplicates", "entity_type": "company", "min_score": None, "limit": 3,
        "profile": None}
    assert S.propose(kind="drift", min_occurrences=4)["routed"] == "drift"
    assert "kind must be" in S.propose(kind="nonsense")["error"]
    assert "needs `origin`" in S.propose()["error"]
