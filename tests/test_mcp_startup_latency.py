"""cg41: the MCP server answers `initialize` / `tools/list` BEFORE any model or memory load.

A Claude Code session gives the server 30 s; a loaded machine can spend longer than that opening
the memory, loading the embedder and draining the inbox. That work now runs behind the protocol."""
import json
import os
import selectors
import subprocess
import sys
import textwrap
import time

import pytest


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    monkeypatch.setenv("CG_INBOX_DRAIN_INTERVAL", "0")
    return tmp_path


def test_serve_returns_to_the_protocol_loop_before_the_warmup_finishes(home, monkeypatch):
    import threading
    import canongraph.server as S
    release = threading.Event()
    calls = []

    def slow_backend():
        calls.append("backend")
        release.wait(20)

    monkeypatch.setattr(S, "_backend", slow_backend)
    monkeypatch.setattr(S, "_drain_inbox_if_pending", lambda: calls.append("drain"))
    ran = []
    monkeypatch.setattr(S.mcp, "run", lambda: ran.append(list(calls)))
    monkeypatch.setenv("CG_TRANSPORT", "stdio")
    t0 = time.time()
    S.serve()
    assert time.time() - t0 < 5
    assert ran and "drain" not in ran[0]           # mcp.run started with the warm-up still blocked
    release.set()
    S._STARTUP_THREAD.join(10)
    assert calls == ["backend", "drain"]           # ...and it still completes, in the old order


def test_a_real_stdio_server_answers_initialize_while_the_backend_is_still_loading(tmp_path):
    driver = textwrap.dedent("""
        import time, canongraph.server as S
        S._backend = lambda: time.sleep(60)          # the memory / embedder load, made slow
        S._drain_inbox_if_pending = lambda: time.sleep(60)
        S.serve()
    """)
    env = {**os.environ, "CG_TRANSPORT": "stdio", "CANONGRAPH_HOME": str(tmp_path), "CG_INBOX_DRAIN_INTERVAL": "0",
           "PYTHONPATH": os.pathsep.join(filter(None, [os.getcwd(), os.environ.get("PYTHONPATH", "")]))}
    p = subprocess.Popen([sys.executable, "-c", driver], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env)
    try:
        def ask(obj, want):
            p.stdin.write((json.dumps(obj) + "\n").encode())
            p.stdin.flush()
            end = time.time() + 20
            sel = selectors.DefaultSelector()       # poll/kqueue: select() fails past fd 1024 on Linux
            sel.register(p.stdout, selectors.EVENT_READ)
            while time.time() < end:
                if not sel.select(0.2):
                    continue
                m = json.loads(p.stdout.readline())
                if m.get("id") == want:
                    return m
            pytest.fail("no answer")
        t0 = time.time()
        r = ask({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                            "clientInfo": {"name": "t", "version": "0"}}}, 1)
        assert "serverInfo" in r["result"]
        p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        tl = ask({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, 2)
        assert len(tl["result"]["tools"]) > 10
        assert time.time() - t0 < 10               # import time on a busy CI box, not a model load
    finally:
        p.kill()
