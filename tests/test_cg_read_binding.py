"""cg111 Part A: `cg.read` in run_script is the slim `read` tool's own implementation, as data.
Fictional data room (tests/slim_fixture.py)."""
import json

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_SEEN_ALREADY", raising=False)
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    from canongraph.codemode import sandbox
    sandbox.shutdown()
    S._reset_backend()


def cg_read(S, args):
    out = S.run_script(f"return await cg.read({json.dumps(args)})")
    assert "error" not in out, out
    return out


def test_the_binding_is_registered_and_declared(S):
    from canongraph.codemode import dts, registry as R
    assert "read" in R.bindings() and "read" in R.BINDING_ONLY
    assert dts.compact_line(R.REGISTRY["read"]).startswith("read({doc")
    assert "read(opts" in dts.generate()


@pytest.mark.parametrize("doc,at", [
    ("register.pdf", "p.2"), ("register.pdf", "pp.2-3"), ("deck.pptx", "slide 2"),
    ("fees.xlsx", "Fees"), ("fees.xlsx", "Fees!B2:C3"), ("call.vtt", "1:30"),
    ("note-a.md", None), ("register.pdf", None)])
def test_it_returns_the_text_the_read_tool_returns_for_every_locator_kind(S, doc, at):
    from canongraph import slim
    tool = slim.read(doc, at=at)
    out = cg_read(S, {"doc": doc, **({"at": at} if at else {})})["result"]
    assert out["doc_id"] == doc
    assert out["text"] in tool                      # the same body the tool prints under its header
    assert out["text"].startswith("=== ")
    assert out["units"] and all(u["doc_id"] == doc and u["locator"] for u in out["units"])


def test_citations_are_attached_to_what_the_script_returns(S):
    out = cg_read(S, {"doc": "register.pdf", "at": "p.2"})
    assert {"doc_id": "register.pdf", "locator": "p.2"} in out["citations"]
    # a script that returns only the needed line still carries the citation
    res = S.run_script('const r = await cg.read({doc:"register.pdf", at:"p.2"});'
                       'return r.text.split("\\n").filter(l => l.includes("schedule"))[0]')
    assert "schedule 2" in res["result"]
    assert any(c["doc_id"] == "register.pdf" for c in res["citations"])


def test_a_partial_name_resolves_like_the_tool_and_a_bad_one_is_an_error_not_a_crash(S):
    assert cg_read(S, {"doc": "register", "at": "p.1"})["result"]["doc_id"] == "register.pdf"
    bad = cg_read(S, {"doc": "no-such-file.pdf"})["result"]
    assert "no document" in bad["error"]
    nope = cg_read(S, {"doc": "register.pdf", "at": "p.99"})["result"]
    assert "no \"p.99\"" in nope["error"]


def test_only_documents_not_the_special_slim_refs(S):
    for ref in ("@api", "@templates", "@ledger"):
        assert "error" in cg_read(S, {"doc": ref})["result"]


def test_a_redacted_document_cannot_be_read(S):
    assert "Dovecrest" in cg_read(S, {"doc": "note-b.md"})["result"]["text"]
    S.redact(doc_id="note-b.md")
    out = cg_read(S, {"doc": "note-b.md"})["result"]
    assert "error" in out and "text" not in out
    assert "9,876,543" not in json.dumps(out)


def test_the_size_cap_and_paging_are_the_tools(S, monkeypatch):
    body = "\n".join(f"Line {i}: the fictional Orvana schedule continues here." for i in range(600))
    S.ingest_document("long.md", body, source="long.md")
    monkeypatch.setenv("CG_SLIM_READ_CHARS", "1500")
    got, cursor, rounds = "", 0, 0
    while True:
        r = cg_read(S, {"doc": "long.md", "cursor": cursor})["result"]
        assert len(r["text"]) <= 1500, len(r["text"])
        got += r["text"]
        rounds += 1
        if "next_cursor" not in r:
            break
        cursor = r["next_cursor"]
        assert rounds < 100
    assert rounds > 3 and "Line 599:" in got and "Line 0:" in got
    big = cg_read(S, {"doc": "long.md", "max_chars": 10 ** 9})["result"]
    from canongraph import slim
    assert len(big["text"]) <= slim.budget("READ_MAX")


def test_options_are_type_checked_and_calls_are_counted(S):
    out = S.run_script('try { await cg.read({doc: 5}); return "no" } catch (e) { return String(e) }')
    assert "wrong type" in json.dumps(out) or "doc" in json.dumps(out)
    out = S.run_script('let n = 0; for (let i = 0; i < 250; i++) { await cg.read({doc:"note-a.md"}); n++ } return n')
    assert "error" in out                           # the 200-call cap of the sandbox still applies


def test_cg_read_never_says_already_sent(S, monkeypatch):
    monkeypatch.setenv("CG_SEEN_ALREADY", "on")
    for _ in range(3):
        r = cg_read(S, {"doc": "note-a.md"})["result"]
        assert "already sent" not in r["text"] and "incumbent" in r["text"]
