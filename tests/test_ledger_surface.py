"""cg64 ledger on the slim surface: remember(kind=...), read(doc="@ledger"), the instructions head,
CG_LEDGER=off, the write gate, redaction and purge through the server, the CLI (log-store-only).
Fictional data room (tests/slim_fixture.py)."""
import asyncio
import inspect
import json
import re

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture(autouse=True)
def _ledger_on(monkeypatch):
    # The ledger ships off by default until the eval shows it helps; these tests cover it switched on.
    monkeypatch.setenv("CG_LEDGER", "on")


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_LEDGER", "on")
    from canongraph.ledger import session as SE
    SE.forget_anchors()
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    SE.forget_anchors()
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def tools(S):
    return {t.name: t for t in asyncio.run(S.mcp.list_tools())}


def call(S, name, args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def rid(out):
    m = re.search(r"\[([a-z][0-9a-f]{4,16})\]", out)
    assert m, out
    return m.group(1)


def test_seven_tools_and_the_ledger_is_reachable_through_remember_and_read(S):
    t = tools(S)
    assert set(t) == {"search", "read", "what_changed", "map", "run_script", "remember", "manage"}
    props = t["remember"].inputSchema["properties"]
    assert {"text", "kind", "about", "cite", "project", "p", "by", "title"} <= set(props)
    assert "@ledger" in t["read"].description and len(t["read"].description) <= 420
    assert len(t["remember"].description) <= 420
    assert "@ledger" in S.mcp._mcp_server.instructions and len(S.mcp._mcp_server.instructions) < 900


def test_write_and_read_the_ledger_over_mcp(S):
    out = call(S, "remember", {"text": "Payroll moves to Keltrin in month three", "kind": "conclusion",
                               "cite": "call.vtt · 00:10", "project": "Aspen"})
    assert out.startswith("recorded [c"), out
    c = rid(out)
    h = rid(call(S, "remember", {"text": "ERP hosting is the main transition risk", "kind": "hypothesis",
                                 "project": "Aspen", "p": 0.6}))
    assert "never" in call(S, "remember", {"kind": "verdict", "about": h, "text": "supported: obvious"})
    assert "evidence for" in call(S, "remember", {"kind": "for", "about": h, "cite": "deck.pptx · slide 2",
                                                  "text": "The risks slide names ERP hosting"})
    assert "now supported" in call(S, "remember", {"kind": "verdict", "about": h,
                                                   "text": "supported: the risks slide and the call agree"})
    pid = rid(call(S, "remember", {"kind": "prediction", "text": "Hosting fee is renegotiated #fees",
                                   "p": 0.7, "by": "2027-Q1", "project": "Aspen"}))
    assert "resolved" in call(S, "remember", {"kind": "outcome", "about": pid, "p": 1,
                                              "cite": "call.vtt · 03:05", "text": "agreed to revisit"})
    assert "saved notes/" in call(S, "remember", {"text": "A plain note", "title": "plain"})
    led = call(S, "read", {"doc": "@ledger"})
    assert led.startswith("PROJECT LEDGER") and f"[{c}]" in led and f"[{h}]" in led
    assert "SUPPORTED" in led and "HAPPENED" in led and "Calibration:" in led
    assert "first session" in led
    assert len(led) <= 8000
    assert f"[{h}]" in call(S, "read", {"doc": "@ledger", "at": "Aspen"})
    assert "evidence" in call(S, "read", {"doc": "@ledger", "at": h})
    assert "ledger change(s)" in call(S, "read", {"doc": "@ledger", "at": "history"})
    assert "resolved forecast" in call(S, "read", {"doc": "@ledger", "at": "calibration"})
    assert "no document" in call(S, "remember", {"kind": "conclusion", "text": "x is y",
                                                 "cite": "ghost.pdf"})
    assert "The project ledger" in call(S, "read", {})


def test_since_the_last_session_shows_new_documents(S, monkeypatch):
    from canongraph.ledger import session as SE
    call(S, "remember", {"kind": "decision", "text": "Review ERP hosting first", "project": "Aspen"})
    call(S, "read", {"doc": "@ledger"})                     # session 1 anchors
    SE.forget_anchors()                                     # a new process = a new session
    monkeypatch.setattr(SE, "SAME_SESSION_S", 0)            # ... started later than the window
    S.ingest_document("note-c.md", "Harbor Logistics joins as the second payroll vendor.",
                      source="note-c.md")
    led = call(S, "read", {"doc": "@ledger"})
    since = led.split("== Since the last session ==", 1)[1]
    assert "note-c" in since and "1 document" in since


def test_instructions_carry_the_ledger_head(S):
    call(S, "remember", {"kind": "lesson", "text": "Check the fee schedule before the deck"})
    call(S, "remember", {"kind": "decision", "text": "Review ERP hosting first", "project": "Aspen"})
    S._register_read_tools()
    S._add_ledger_head_to_instructions()
    ins = S.mcp._mcp_server.instructions
    assert "PROJECT LEDGER" in ins and "Check the fee schedule" in ins and "Aspen" in ins
    assert len(ins) <= 4096


def test_ledger_off_restores_the_previous_surface(S, monkeypatch):
    monkeypatch.setenv("CG_LEDGER", "off")
    S._register_read_tools()
    t = tools(S)
    assert "kind" not in t["remember"].inputSchema["properties"]
    assert "@ledger" not in t["read"].description
    assert "@ledger" not in S.mcp._mcp_server.instructions
    assert "@ledger" not in call(S, "read", {"doc": "@ledger"}) or "no document" in call(S, "read", {"doc": "@ledger"})
    monkeypatch.setenv("CG_LEDGER", "on")
    S._register_read_tools()


def test_read_only_refuses_ledger_writes(S, monkeypatch):
    from canongraph.ledger import surface
    monkeypatch.setenv("CG_READ_ONLY", "1")
    out = surface.remember("Payroll is outsourced", kind="conclusion", cite="note-a.md")
    assert out.startswith("not saved") and "READ_ONLY" in out


def test_redact_and_purge_reach_the_ledger(S):
    a = rid(call(S, "remember", {"kind": "conclusion", "text": "Dovecrest runs network operations",
                                 "cite": "note-b.md", "project": "Aspen"}))
    b = rid(call(S, "remember", {"kind": "conclusion", "text": "Orvana is the incumbent payroll provider",
                                 "cite": "note-a.md", "project": "Aspen"}))
    S.redact("note-b.md")
    led = call(S, "read", {"doc": "@ledger"})
    assert "Dovecrest" not in led and "removed with a forgotten document" in led
    assert "Dovecrest" not in call(S, "read", {"doc": "@ledger", "at": "history"})
    preview = S.purge(source_doc_id="note-a.md")
    assert preview.get("ledger_lines") == 1 and preview.get("purged_events") == 0
    res = S.purge(source_doc_id="note-a.md", confirm=True)
    assert not res.get("error"), res
    assert res.get("ledger_lines_scrubbed") == 1
    led = call(S, "read", {"doc": "@ledger"})
    assert "Orvana is the incumbent" not in led
    # an origin purge by ACTOR scrubs what that actor wrote to the ledger
    c = rid(call(S, "remember", {"kind": "decision", "text": "Keltrin onboarding starts in May",
                                 "project": "Aspen"}))
    res = S.purge(actor="assistant", confirm=True)
    assert res.get("ledger_lines_scrubbed", 0) >= 1
    assert "Keltrin onboarding" not in call(S, "read", {"doc": "@ledger", "at": "history"})
    assert a and b and c


def test_cli_ledger_is_log_store_only(S, tmp_path, monkeypatch, capsys):
    from canongraph import cli as C
    call(S, "remember", {"kind": "question", "text": "Who signs the Keltrin contract?", "project": "Aspen"})
    S._reset_backend()                                      # release the server's handle

    def boom(*a, **k):
        raise AssertionError("the ledger CLI must not open the graph")
    monkeypatch.setattr(C, "_open_backend", boom)
    assert C.main(["ledger", "add", "preference", "Figures in $k", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["data"]["id"].startswith("u")
    assert C.main(["ledger", "show", "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert "Who signs the Keltrin contract?" in shown["text"] and "Figures in $k" in shown["text"]
    lid = out["data"]["id"]
    assert C.main(["ledger", "edit", lid, "Figures in $k, as the documents state"]) == 0
    capsys.readouterr()
    assert C.main(["ledger", "undo", lid]) == 0
    capsys.readouterr()
    assert C.main(["ledger", "line", lid]) == 0
    line = capsys.readouterr().out
    assert "v1" in line and "Figures in $k" in line
    assert C.main(["ledger", "history"]) == 0
    assert "(undone)" in capsys.readouterr().out
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert C.main(["ledger", "add", "decision", "nope"]) == 3


def test_remember_signature_matches_its_schema():
    from canongraph.ledger import surface
    params = list(inspect.signature(surface.remember).parameters)
    assert params[:2] == ["text", "kind"]


def test_cli_ledger_write_honours_the_servers_write_refusal(S, monkeypatch, capsys):
    """cg66 M2: the CLI write path asks the same gate the server's writes ask, not only CG_READ_ONLY."""
    from canongraph import cli as C
    from canongraph import server as srv
    with monkeypatch.context() as m:
        m.setattr(srv, "_data_write_refusal",
                  lambda verb: {"error": "forbidden: memory is locked", "reason": "forbidden"})
        assert C.main(["ledger", "add", "decision", "Keep Orvana as payroll provider"]) == 3
        assert "memory is locked" in capsys.readouterr().err
        assert C.main(["ledger", "show"]) == 0              # reads are unaffected
    assert C.main(["ledger", "add", "decision", "Keep Orvana as payroll provider"]) == 0
