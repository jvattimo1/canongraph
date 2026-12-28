"""cg111 Part B: 'seen already' for the slim read tool. OFF by default; every rule of the design."""
import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_SEEN_ALREADY", raising=False)
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    S._reset_backend()


@pytest.fixture()
def on(monkeypatch):
    from canongraph import seenalready
    monkeypatch.setenv("CG_SEEN_ALREADY", "on")
    monkeypatch.setattr(seenalready, "MIN_TEXT_CHARS", 0)      # the fixture's pages are tiny


def read(*a, **k):
    from canongraph import slim
    return slim.read_fresh(*a, **k)


def tick(n=1):
    from canongraph import seenalready
    for _ in range(n):
        seenalready.tick()


def test_off_by_default_never_stubs_and_the_schema_has_no_fresh(S):
    import asyncio
    for _ in range(3):
        assert "already sent" not in read("note-a.md")
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert "fresh" not in tools["read"].inputSchema["properties"]


def test_when_on_the_schema_offers_fresh(S, on):
    import asyncio
    S._register_read_tools()
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert "fresh" in tools["read"].inputSchema["properties"]


def test_exact_repeat_in_the_window_is_a_stub_that_is_never_bare(S, on):
    first = read("register.pdf", at="p.2")
    assert "schedule 2" in first
    tick(2)
    stub = read("register.pdf", at="p.2")
    assert stub.startswith("already sent in full 2 call(s) ago")
    assert 'register.pdf at "p.2"' in stub                          # locator
    assert "167 chars" in stub or " chars." in stub                 # size is stated
    assert "Section 2" in stub               # a first line of the text
    assert 'fresh=true' in stub and 'read(doc="register.pdf", at="p.2"' in stub


def test_second_repeat_after_a_stub_is_always_full(S, on):
    full = read("note-a.md")
    assert "already sent" in read("note-a.md")
    again = read("note-a.md")                                       # the second repeat
    assert again == full and "already sent" not in again
    assert "already sent" in read("note-a.md")                       # a fresh full send re-arms the stub


def test_fresh_true_sends_full_text(S, on):
    full = read("note-a.md")
    assert read("note-a.md", fresh=True) == full


def test_different_locator_cursor_or_doc_is_never_a_stub(S, on):
    read("register.pdf", at="p.1")
    assert "already sent" not in read("register.pdf", at="p.2")
    assert "already sent" not in read("register.pdf", at="p.3")
    assert "already sent" not in read("note-a.md")
    assert "already sent" not in read("register.pdf")                # whole doc is another request


def test_a_changed_document_is_sent_in_full(S, on):
    read("note-a.md")
    S.ingest_document("note-a.md", "Keltrin Partners is now the payroll provider.", source="note-a.md")
    out = read("note-a.md")
    assert "already sent" not in out and "now the payroll provider" in out


def test_a_redacted_document_is_an_error_never_a_stub(S, on):
    read("note-b.md")
    S.redact(doc_id="note-b.md")
    out = read("note-b.md")
    assert "already sent" not in out and "9,876,543" not in out


def test_window_in_calls(S, on):
    from canongraph import seenalready as SA
    read("note-a.md")
    tick(SA.WINDOW_CALLS + 1)
    assert "already sent" not in read("note-a.md")


def test_window_in_time(S, on, monkeypatch):
    from canongraph import seenalready as SA
    import time
    real = time.monotonic
    read("note-a.md")
    monkeypatch.setattr(SA.time, "monotonic", lambda: real() + SA.WINDOW_S + 1)
    assert "already sent" not in read("note-a.md")


def test_a_stub_does_not_extend_the_window(S, on):
    from canongraph import seenalready as SA
    read("note-a.md")
    tick(SA.WINDOW_CALLS - 1)
    assert "already sent" in read("note-a.md")                       # stub, still inside
    tick(2)
    assert "already sent" not in read("note-a.md")                   # past the original window


def test_project_switch_clears_it(S, on):
    from canongraph import seenalready as SA
    read("note-a.md")
    S._reset_backend()
    assert SA._SEEN == {}
    S._register_read_tools()
    S.ingest_document("note-a.md", "Orvana Shared Services is the incumbent payroll provider.\n"
                      "Keltrin Partners takes over in month three.", source="note-a.md")
    assert "already sent" not in read("note-a.md")


def test_scope_change_without_a_reset_does_not_carry_over(monkeypatch):
    from canongraph import seenalready as SA
    monkeypatch.setattr(SA, "MIN_TEXT_CHARS", 0)
    import os
    os.environ["CG_SEEN_ALREADY"] = "on"
    try:
        SA.reset()
        assert SA.stub_for("/proj/a", "d", None, 0, 100, "text one") is None
        assert SA.stub_for("/proj/b", "d", None, 0, 100, "text one") is None      # other project: full
        assert SA.stub_for("/proj/b", "d", None, 0, 100, "text one") is not None
        assert SA.stub_for("/proj/a", "d", None, 0, 100, "text one") is None      # a was dropped
    finally:
        os.environ.pop("CG_SEEN_ALREADY", None)
        SA.reset()


def test_nothing_is_written_to_disk(S, on, tmp_path):
    import os
    read("note-a.md")                                   # the mirror and derived files are written by any read
    before = {os.path.join(r, f) for r, _, fs in os.walk(tmp_path) for f in fs}
    read("note-a.md"), read("note-a.md")
    after = {os.path.join(r, f) for r, _, fs in os.walk(tmp_path) for f in fs}
    assert after == before


def test_code_mode_and_search_never_stub(S, on):
    read("note-a.md")
    out = S.run_script('const a = await cg.read({doc:"note-a.md"}); const b = await cg.read({doc:"note-a.md"});'
                       'return [a.text, b.text]')
    assert all("already sent" not in t and "incumbent" in t for t in out["result"])
    from canongraph import slim
    assert "already sent" not in slim.search("incumbent payroll provider")


def test_the_plain_read_function_honours_the_switch_too(S, on):
    from canongraph import slim
    slim.read("note-a.md")
    assert "already sent" in slim.read("note-a.md")


def test_a_text_too_small_to_be_worth_a_stub_is_just_resent(S, monkeypatch):
    monkeypatch.setenv("CG_SEEN_ALREADY", "on")
    first = read("note-a.md")
    assert read("note-a.md") == first and "already sent" not in first


def test_a_stub_of_a_long_page_is_much_smaller_than_the_page(S, on, monkeypatch):
    from canongraph import seenalready
    monkeypatch.setattr(seenalready, "MIN_TEXT_CHARS", 500)
    S.ingest_document("long2.md", "\n".join(f"Line {i}: the fictional Orvana schedule." for i in range(300)),
                      source="long2.md")
    first = read("long2.md", max_chars=4000)
    stub = read("long2.md", max_chars=4000)
    assert "already sent" in stub and len(stub) < len(first) / 8
    assert "Line 0" in stub
