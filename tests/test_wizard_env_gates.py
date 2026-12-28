"""The wizard's action layer must honour CG_READ_ONLY / CANONGRAPH_LOCK_MEMORIES.

WHY. The verbs underneath (`create_profile`, `configure_capture`, …) carry no internal guard —
they are protected by `_register_write_tools` declining to REGISTER them as MCP tools when those
env vars are set. That protects the MCP surface and nothing else. The wizard's action layer is
reached by a surface that never passes through tool registration: the CLI.

So without a check at the action layer, a user who set CG_READ_ONLY=1 precisely to bound an
agent's blast radius would still get memories created and client MCP config rewritten — which is
persistence, under a lock that promises the opposite.

This is the same failure mode found twice in Plan 4's review: a gate enforced at REGISTRATION is
not enforced at the CALL.
"""
import pytest

from canongraph.wizard import actions


MEMORY_WRITES = ["create_simple", "create_from_template", "approve_draft", "set_capture",
                 "write_client", "smoke_server", "smoke_retract"]
ADMIN_ONLY = ["create_simple", "create_from_template", "approve_draft", "set_capture",
              "write_client"]


@pytest.mark.parametrize("action", MEMORY_WRITES)
def test_read_only_refuses_every_memory_write(action, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    out = actions.dispatch(action, {})
    assert out["ok"] is False
    assert "CG_READ_ONLY" in out["error"]


@pytest.mark.parametrize("action", ADMIN_ONLY)
def test_locked_memories_refuses_every_memory_admin_action(action, monkeypatch):
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    out = actions.dispatch(action, {})
    assert out["ok"] is False
    assert "CANONGRAPH_LOCK_MEMORIES" in out["error"]


def test_the_refusal_happens_before_the_action_runs(monkeypatch):
    """Refused, not attempted-and-failed. A gate that let the function run and then discarded the
    result would already have created the memory."""
    called = []
    real = actions._ACTIONS["create_simple"]
    actions._ACTIONS["create_simple"] = (lambda **kw: called.append(kw), real[1])
    try:
        monkeypatch.setenv("CG_READ_ONLY", "1")
        out = actions.dispatch("create_simple", {"name": "should-not-exist"})
        assert out["ok"] is False
        assert called == [], "the action body ran despite the read-only refusal"
    finally:
        actions._ACTIONS["create_simple"] = real


def test_reads_are_unaffected_by_the_locks(monkeypatch):
    """The wizard must still be able to SHOW you why it is refusing. Gating the read path too
    would leave a user staring at a dead wizard with no explanation."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    out = actions.dispatch("status", {})
    assert out.get("ok") is True


def test_the_gated_set_matches_the_actions_that_touch_a_memory():
    """A new wizard action that writes to a memory must be added to the gate. This fails loudly
    when someone adds one and forgets — which is exactly how the hole appeared in the first place."""
    registered = set(actions._ACTIONS)
    assert actions._MEMORY_WRITE_ACTIONS <= registered, (
        "the gate names actions that no longer exist: "
        f"{sorted(actions._MEMORY_WRITE_ACTIONS - registered)}")
    assert actions._MEMORY_ADMIN_ACTIONS <= actions._MEMORY_WRITE_ACTIONS
