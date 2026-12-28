"""The local question log: it records, it stays out of the event log, and it never gets in the way."""
import asyncio

import pytest

from canongraph import profile as P
from canongraph import question_log as Q


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    import canongraph.server as S
    P.create_profile("qlog")
    P.set_active_profile("qlog")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_a_question_is_recorded_with_its_size_and_time(memory):
    def tool(query: str, k: int = 8) -> str:
        return "x" * 40
    assert Q.logged("search", "query")(tool)("FY24 revenue") == "x" * 40
    row = Q.rows()[0]
    assert (row["tool"], row["question"], row["reply_chars"], row["ok"]) == ("search", "FY24 revenue", 40, 1)
    assert row["ms"] >= 0


def test_the_keyword_form_and_an_async_tool_are_recorded(memory):
    async def tool(query: str) -> str:
        return "ab"
    asyncio.run(Q.logged("search", "query")(tool)(query="q2"))
    assert Q.rows()[0]["question"] == "q2"


def test_a_failed_tool_is_recorded_and_still_raises(memory):
    def tool(query: str) -> str:
        raise ValueError("no")
    with pytest.raises(ValueError):
        Q.logged("search", "query")(tool)("q3")
    assert Q.rows()[0]["ok"] == 0


def test_a_broken_log_never_reaches_the_caller(memory, monkeypatch):
    monkeypatch.setattr(Q, "_path", lambda: "/nonexistent/dir/q.sqlite")
    assert Q.logged("search", "query")(lambda query: "ok")("q") == "ok"


def test_it_can_be_turned_off(memory, monkeypatch):
    monkeypatch.setenv("CG_QUESTION_LOG", "off")
    Q.logged("search", "query")(lambda query: "ok")("q")
    assert Q.rows() == []


def test_the_wrapper_keeps_the_tool_signature_the_client_sees():
    import inspect

    def tool(query: str, k: int = 8) -> str:
        """Doc."""
        return ""
    wrapped = Q.logged("search", "query")(tool)
    assert inspect.signature(wrapped) == inspect.signature(tool) and wrapped.__doc__ == "Doc."


def test_asking_does_not_move_the_memory_signature(memory):
    before = memory._store().log_signature()
    Q.record("search", "q", 1, 1.0)
    assert memory._store().log_signature() == before
