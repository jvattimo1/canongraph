"""cg246: the session log. One row per tool call an AI app makes, in the project's own file: ids and
places, never returned text; sessions; the wall; saved answers; the start-of-chat text; forgetting;
clearing; the usage numbers unchanged."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time

import pytest

pytest.importorskip("quickjs")

from canongraph import question_log as QL  # noqa: E402
from canongraph import session_log as SL  # noqa: E402
from canongraph import usage as U  # noqa: E402

Q = "What is the monthly rent Harbor Analytics pays Corvid Estates?"
SECRET = "Zorblatt"        # a word only in the document text: it must never reach the log


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES", "CG_QUESTION_LOG", "CG_AGENT_REMOVALS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    import canongraph.server as S
    from canongraph.profile import set_active_profile
    S._reset_backend()
    S.create_profile("alpha")
    set_active_profile("alpha")
    S._reset_backend()
    S._register_read_tools()
    SL.reset_state()
    S.ingest_document("contracts/lease.md", f"The lease runs ten years. {SECRET} rent is $4,200 a month "
                      "paid by Harbor Analytics to Corvid Estates.", source="lease.md")
    S.ingest_document("contracts/msa.md", "The master agreement renews every year. Harbor Analytics "
                      "pays Corvid Estates a service fee.", source="msa.md")
    yield S
    S._reset_backend()


def tool(S, name):
    return S.mcp._tool_manager._tools[name].fn


def run(S, name, **kw):
    fn = tool(S, name)
    out = fn(**kw)
    return asyncio.run(out) if asyncio.iscoroutine(out) else out


def root(S):
    return S._resolved().root


def calls(S):
    import sqlite3
    conn = sqlite3.connect(os.path.join(root(S), "question_log.sqlite"))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM call ORDER BY id")]
    finally:
        conn.close()


def test_the_surface_is_still_seven_tools(mem):
    names = sorted(mem.mcp._tool_manager._tools)
    assert names == ["manage", "map", "read", "remember", "run_script", "search", "what_changed"]


def test_a_row_per_tool_with_ids_and_places_not_text(mem):
    run(mem, "search", query="Harbor Analytics rent")
    run(mem, "read", doc="contracts/lease.md")
    run(mem, "remember", text="Rent looks high.", title="check")
    run(mem, "manage", action="help")
    rows = calls(mem)
    assert [r["tool"] for r in rows] == ["search", "read", "remember", "manage"]
    assert rows[0]["query"] == "Harbor Analytics rent"
    assert rows[3]["action"] == "help"
    ids = {p[0] for r in rows for p in json.loads(r["returned"])}
    assert "contracts/lease.md" in ids
    for r in rows:
        assert SECRET not in json.dumps(r) and "$4,200" not in json.dumps(r)
        assert r["ok"] == "ok" and r["ms"] >= 0 and r["reply_chars"] > 0
    assert json.loads(rows[2]["written"])[0][0] == "note"
    assert json.loads(rows[2]["written"])[0][1].startswith("notes/")
    assert len(json.loads(rows[0]["returned"])) <= 50


def test_an_error_is_recorded_with_its_class_and_still_raises(mem):
    def boom(query: str) -> str:
        raise ValueError("no")
    with pytest.raises(ValueError):
        QL.logged("search", "query", usage=False)(boom)("q")
    assert calls(mem)[-1]["ok"] == "ValueError"


def test_query_text_is_kept_to_2000_characters(mem):
    run(mem, "search", query="x" * 5000)
    assert len(calls(mem)[0]["query"]) == 2000


def test_the_usage_numbers_do_not_move(mem):
    run(mem, "search", query="Harbor Analytics rent")
    run(mem, "read", doc="contracts/lease.md")
    run(mem, "remember", text="A note.")
    run(mem, "manage", action="help")
    out = U.summary(mem)
    assert out["tools"] == {"search": 1, "read": 1}      # remember and manage never counted there
    assert out["questions"] == 1
    assert len(QL.rows()) == 2


def test_it_can_be_turned_off_and_what_exists_stays(mem, monkeypatch):
    run(mem, "search", query="one")
    monkeypatch.setenv("CG_QUESTION_LOG", "off")
    run(mem, "search", query="two")
    monkeypatch.delenv("CG_QUESTION_LOG")
    assert len(calls(mem)) == 1
    SL.set_enabled(root(mem), False)
    run(mem, "search", query="three")
    assert len(calls(mem)) == 1 and not SL.enabled(root(mem))
    SL.set_enabled(root(mem), True)
    run(mem, "search", query="four")
    assert [r["query"] for r in calls(mem)] == ["one", "four"]


def test_two_processes_write_at_once(mem):
    code = ("import canongraph.session_log as SL\n"
            "for i in range(25):\n"
            "    SL.record_call('search', None, f'child {i}', {}, 10, 1.0)\n")
    env = {**os.environ, "CANONGRAPH_PROFILE": "alpha"}
    p = subprocess.Popen([sys.executable, "-c", code], env=env, cwd=os.getcwd())
    for i in range(25):
        SL.record_call("search", None, f"parent {i}", {}, 10, 1.0)
    assert p.wait(timeout=120) == 0
    rows = calls(mem)
    assert len(rows) == 50
    assert len({r["session"] for r in rows}) == 2


def test_a_writer_that_cannot_write_drops_the_row_and_does_not_raise(mem, monkeypatch):
    monkeypatch.setattr(SL, "_writer", lambda path: (_ for _ in ()).throw(RuntimeError("locked")))
    t0 = time.perf_counter()
    SL.record_call("search", None, "q", {}, 1, 1.0)
    assert time.perf_counter() - t0 < 1.0


def test_a_session_closes_after_thirty_minutes(mem, monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr(SL.time, "time", lambda: now[0])
    run(mem, "search", query="first question\nsecond line")
    now[0] += 29 * 60
    run(mem, "search", query="still the first session")
    now[0] += 31 * 60
    run(mem, "search", query="a new session")
    got = SL.list_sessions(root(mem))
    assert [s["calls"] for s in got] == [1, 2]                  # newest first
    assert got[1]["title"] == "first question"                  # the first line of the first question
    assert got[0]["title"] == "a new session"


def test_a_session_lists_its_entries_and_search_finds_query_text(mem):
    run(mem, "search", query="Harbor Analytics rent")
    run(mem, "read", doc="contracts/lease.md")
    sid = SL.list_sessions(root(mem))[0]["id"]
    one = SL.entries(root(mem), sid)
    assert [e["tool"] for e in one["entries"]] == ["search", "read"]
    assert one["documents_read"] >= 1
    assert SL.search_entries(root(mem), "HARBOR")[0]["session"] == sid
    assert SL.list_sessions(root(mem), q="nothing like it") == []


def test_an_ai_app_reads_its_own_projects_sessions_and_no_other(mem):
    S = mem
    run(S, "search", query="alpha lease question")
    alpha_sid = SL.list_sessions(root(S))[0]["id"]
    from canongraph.profile import set_active_profile
    S.create_profile("beta")
    set_active_profile("beta")
    S._reset_backend()
    S._register_read_tools()
    S.ingest_document("b.md", "Beta text.", source="b.md")
    run(S, "search", query="beta question")
    listed = json.loads(run(S, "manage", action="sessions"))
    asked = [q for s in listed["sessions"] for q in s["asked"]]
    assert asked == ["beta question"]
    by_id = run(S, "manage", action="sessions", args={"id": alpha_sid})
    assert "no session" in by_id and "alpha lease" not in by_id
    refused = run(S, "manage", action="sessions", args={"profile": "alpha"})
    assert "bad arguments" in refused


def test_what_an_ai_app_sees_is_when_asked_read_and_written(mem):
    run(mem, "search", query="Harbor Analytics rent")
    run(mem, "read", doc="contracts/lease.md")
    run(mem, "remember", text="Rent looks high.", title="check")
    out = json.loads(run(mem, "manage", action="sessions"))
    s = out["sessions"][0]
    assert s["asked"] == ["Harbor Analytics rent"] and s["app"] == "unknown"
    assert {"id": "contracts/lease.md", "name": "lease.md"} in s["read"]
    assert s["wrote"][0]["kind"] == "note"
    assert SECRET not in json.dumps(out)


def test_a_saved_answer_is_linked_to_its_session_and_call(mem):
    run(mem, "search", query=Q)
    res = run(mem, "manage", action="save_answer",
              args={"question": Q, "answer": "Rent is $4,200 a month (lease.md).",
                    "sources": ["contracts/lease.md"]})
    assert "saved" in res
    rows = calls(mem)
    saved = [w for r in rows for w in json.loads(r["written"]) if w[0] == "saved_answer"]
    assert len(saved) == 1
    from canongraph import answer_cache as AC
    assert AC.session_of(int(saved[0][1])) == rows[-1]["session"] == rows[0]["session"]
    out = json.loads(run(mem, "manage", action="sessions"))
    assert out["sessions"][0]["saved"] == [{"kind": "saved_answer", "id": saved[0][1]}]
    # the answer's own text is not in the log
    assert "4,200" not in json.dumps(rows)


def test_the_instruction_says_to_save_a_cited_answer(mem):
    desc = mem.mcp._tool_manager._tools["search"].description
    assert "Save each cited answer" in desc and "save_answer" in desc


def _names(S):
    return S._document_names()


def test_the_start_of_the_next_chat_names_last_time_and_is_silent_without_one(mem, monkeypatch):
    monkeypatch.setattr(SL, "_APP", ["claude-code"])     # cg248: the lines are the same app's only
    assert SL.last_time_lines(root(mem), _names(mem), app="claude-code") == []
    run(mem, "search", query="Harbor Analytics rent")
    run(mem, "read", doc="contracts/lease.md")
    run(mem, "manage", action="save_answer",
        args={"question": Q, "answer": "Rent is $4,200 (lease.md).", "sources": ["contracts/lease.md"]})
    lines = SL.last_time_lines(root(mem), _names(mem), app="claude-code")
    assert lines[0].startswith("Last time here (") and lines[0].endswith("claude-code):")
    assert 2 <= len(lines) <= 6
    text = "\n".join(lines)
    assert "Harbor Analytics rent" in text and "saved answers: #" in text and "lease.md" in text
    assert "4,200" not in text and SECRET not in text


def test_the_start_text_never_reads_another_projects_log(mem):
    S = mem
    run(S, "search", query="alpha secret plan")
    from canongraph.profile import set_active_profile
    S.create_profile("beta")
    set_active_profile("beta")
    S._reset_backend()
    assert SL.last_time_lines(root(S), _names(S)) == []


def test_the_digest_prints_last_time(mem, capsys, monkeypatch):
    monkeypatch.setattr(SL, "_APP", ["claude-code"])
    run(mem, "search", query="Harbor Analytics rent")
    import canongraph.cli as C
    C.main(["digest", "--no-advance", "--app", "claude-code"])
    out = capsys.readouterr().out
    assert "Last time here (" in out and "Harbor Analytics rent" in out


def test_forgetting_a_document_removes_its_ids_and_counts_the_typed_mentions(mem):
    run(mem, "search", query="what does lease.md say")
    run(mem, "read", doc="contracts/lease.md")
    run(mem, "read", doc="contracts/msa.md")
    res = mem.forget_document("contracts/lease.md")
    assert res["redacted"]["session_entries_mentioning"] == 1
    assert res["redacted"]["session_entries_scrubbed"] >= 1
    rows = calls(mem)
    assert all(p[0] != "contracts/lease.md" for r in rows for p in json.loads(r["returned"]))
    assert sum(r["removed"] for r in rows) >= 1                  # the entry stays, with a count
    assert any(p[0] == "contracts/msa.md" for r in rows for p in json.loads(r["returned"]))
    assert rows[0]["query"] == "what does lease.md say"          # their own words are theirs
    out = run(mem, "manage", action="sessions")
    assert "contracts/lease.md" not in json.dumps(json.loads(out)["sessions"][0]["read"])
    raw = open(os.path.join(root(mem), "question_log.sqlite"), "rb").read()
    assert b"contracts/lease.md" not in raw.replace(b"what does lease.md say", b"")


def test_clearing_empties_the_log_not_the_counts_nor_the_answers(mem):
    run(mem, "search", query="Harbor Analytics rent")
    run(mem, "manage", action="save_answer",
        args={"question": Q, "answer": "Rent is $4,200 (lease.md).", "sources": ["contracts/lease.md"]})
    before = U.summary(mem)["questions"]
    out = SL.clear(root(mem))
    assert out["cleared"] == 2 and calls(mem) == []
    assert U.summary(mem)["questions"] == before
    assert all(r["question"] is None for r in QL.rows())
    from canongraph import answer_cache as AC
    assert AC.stats()["kept"] == 1
    assert SL.last_time_lines(root(mem), _names(mem)) == []


def test_the_rest_clear_route_and_the_switch(mem):
    from starlette.testclient import TestClient
    c = TestClient(mem.build_http_app())
    run(mem, "search", query="one")
    st = c.get("/api/v1/session-log").json()
    assert st["on"] and st["calls"] == 1 and st["bytes"] > 0
    assert c.post("/api/v1/session-log/switch", json={"on": False}).json()["on"] is False
    run(mem, "search", query="two")
    assert len(calls(mem)) == 1
    got = c.get("/api/v1/sessions").json()
    assert len(got["sessions"]) == 1
    sid = got["sessions"][0]["id"]
    assert c.get(f"/api/v1/sessions/{sid}").json()["entries"][0]["query"] == "one"
    assert c.get("/api/v1/sessions/nope").status_code == 404
    assert c.post("/api/v1/session-log/clear", json={}).json()["cleared"] == 1
    assert c.get("/api/v1/sessions").json()["sessions"] == []


def test_the_export_does_not_carry_the_log(mem):
    from canongraph import portable
    assert "question_log.sqlite" in portable._DERIVED


def test_the_cost_of_a_row_is_under_two_milliseconds(mem):
    for _ in range(20):
        SL.record_call("search", None, "q", {"returned": [("a", "p.1")] * 8, "written": []}, 100, 1.0)
    t0 = time.perf_counter()
    n = 200
    for _ in range(n):
        SL.record_call("search", None, "q", {"returned": [("a", "p.1")] * 8, "written": []}, 100, 1.0)
    per = (time.perf_counter() - t0) / n * 1000
    print(f"session log row: {per:.3f} ms")
    assert per < 2.0


def test_a_thread_keeps_only_a_few_connections_open(tmp_path, monkeypatch):
    # cg362: one connection per project ever visited stayed open on every thread.
    monkeypatch.setattr(SL._LOCAL, "conns", {}, raising=False)
    conns = {}

    def use(name):
        d = tmp_path / name
        d.mkdir(exist_ok=True)
        conns[name] = SL._writer(SL._path(str(d)))
        return conns[name]

    def held():
        return [os.path.basename(os.path.dirname(p)) for p in SL._LOCAL.conns]
    try:
        larch = use("larch")
        use("alder")
        assert use("larch") is larch                # used again: now the newest
        use("sorrel")                               # so alder goes, not larch
        assert held() == ["larch", "sorrel"] and len(held()) == SL.MAX_HELD
        larch.execute("SELECT 1")
        with pytest.raises(sqlite3.ProgrammingError):   # the dropped one is closed, not leaked
            conns["alder"].execute("SELECT 1")
        use("alder").execute("SELECT count(*) FROM call").fetchone()   # a dropped project opens again
        assert held() == ["sorrel", "alder"]
    finally:
        for _, c in SL._LOCAL.conns.values():
            c.close()


def test_a_saved_conclusion_leads_the_next_chats_lines(mem, monkeypatch):
    """f2: what the last session concluded is named first, with how to read it back."""
    monkeypatch.setattr(SL, "_APP", ["claude-code"])
    run(mem, "search", query="Harbor Analytics rent")
    out = run(mem, "remember", text="Rent is fixed until the 2027 review (contracts/lease.md, section 3).",
              title="Rent review")
    assert "saved notes/rent-review-" in str(out)
    lines = SL.last_time_lines(root(mem), _names(mem), app="claude-code")
    assert lines[1].startswith("  conclusions saved (read(doc=") and "notes/rent-review-" in lines[1]
    assert 'read(doc="<id>")' in lines[1]
    assert "fixed until" not in "\n".join(lines)            # the id only, never the note's text
    assert "wrote: note" not in "\n".join(lines)            # not said twice
    assert SL.last_time_lines(root(mem), _names(mem), app="codex") == []      # the same app's only
