"""cg324 — the Overview is the workspace: a written section and a diagram are blocks a person (or, by approval,
an AI app) keeps on a page. Validation and caps (each refusal one sentence), the citation and quote check, forgetting
a cited document, archive / export / rename, the proposal path and approval, "Change this page" drafting each kind with a
scripted model, panels on the Overview, the AI-read text and its cap. Invented data only (Larch, Sorrel, Alder)."""
import json
import re

import pytest

from canongraph.overview import agent as AG, build as BD, layout as L, personal as PS, view as V, workspace as W
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, fake  # noqa: F401

QUOTE = "Brandt Motors accounts for 18% of revenue"


def manage(action, args=None, topic=None):
    from canongraph import slim
    return slim.manage(action, args, topic)


def propose(op, summary="Add a section"):
    return manage("overview_propose", {"summary": summary, "op": op})


def _ok(text):
    assert text.startswith("Proposed. The user approves it in CanonGraph"), text
    return re.search(r"Proposal id: (pr[0-9a-f]+)", text).group(1)


def page(S):  # noqa: F811
    return V.read(S, build=False)["page"]["tabs"]


def block(S, bid):  # noqa: F811
    return next(b for t in page(S) for b in t["blocks"] if b["id"] == bid)


def doc_id(S, name="Sorrel information memorandum.md"):  # noqa: F811
    return S._store().query("SELECT doc_id FROM document WHERE source = ?", (name,))[0]["doc_id"]


def para(*runs):
    return {"t": "p", "runs": list(runs)}


def refused(fn, *words):
    with pytest.raises(ValueError) as e:
        fn()
    msg = str(e.value)
    assert all(w in msg for w in words), msg
    assert "\n" not in msg and msg.count(". ") <= 2          # one sentence (two at most, the second says what to do)
    return msg


# ── a written section: shape, caps, plain words ──────────────────────────────────────────

def test_a_written_section_is_cleaned_to_its_stored_form():
    c = W.clean_text({"blocks": [
        {"t": "h", "text": "  Larch   renewals "},
        para({"text": "Larch renews "}, {"text": "in March", "b": True}, {"text": " and "}, {"text": "May", "i": True}),
        {"t": "ul", "items": [["one"], [{"text": "two", "b": 1}]]},
        {"t": "ol", "items": ["first", "second"]},
        {"t": "table", "head": ["Site", "Staff"], "rows": [["Graz", "120"], [[{"text": "Lyon"}], "15"]]},
        {"t": "p", "runs": []},                                      # an empty paragraph is dropped
    ]})
    kinds = [e["t"] for e in c["blocks"]]
    assert kinds == ["h", "p", "ul", "ol", "table"]
    assert c["blocks"][0]["text"] == "Larch renewals"
    assert "".join(r["text"] for r in c["blocks"][1]["runs"]) == "Larch renews in March and May"
    assert c["blocks"][2]["items"][1] == [{"text": "two", "b": True}]
    assert c["blocks"][4]["rows"][1][0] == [{"text": "Lyon"}]
    assert W.clean_text(c) == c                                       # cleaning twice changes nothing
    assert W.words(c).splitlines()[0] == "Larch renewals" and "Site | Staff" in W.words(c)


def test_a_written_section_refuses_markup_links_and_script_in_one_sentence():
    for bad in ("<b>x</b>", "see https://larch.example", "www.larch.example", "javascript:alert(1)", "<script>"):
        refused(lambda: W.clean_text({"blocks": [para({"text": bad})]}), "HTML, a link or a script")
    refused(lambda: W.clean_text({"blocks": [{"t": "h", "text": "<i>x</i>"}]}), "HTML, a link or a script")
    refused(lambda: W.clean_text({"blocks": [{"t": "table", "head": ["<b>"], "rows": []}]}), "HTML, a link or a script")


def test_a_written_section_caps():
    ok = "x" * 19990
    assert W.clean_text({"blocks": [para({"text": ok})]})
    refused(lambda: W.clean_text({"blocks": [para({"text": "x" * 15000}), para({"text": "y" * 6000})]}),
            "at most 20,000 characters")
    refused(lambda: W.clean_text({"blocks": [{"t": "table", "head": ["a"], "rows": []},
                                             {"t": "table", "head": ["b"], "rows": []}]}), "one table")
    refused(lambda: W.clean_text({"blocks": [{"t": "table", "head": ["a"], "rows": [["x"]] * 31}]}), "30 rows and 8 columns")
    refused(lambda: W.clean_text({"blocks": [{"t": "table", "head": list("abcdefghi"), "rows": []}]}), "30 rows and 8 columns")
    assert W.clean_text({"blocks": [{"t": "table", "head": list("abcdefgh"), "rows": [list("abcdefgh")] * 30}]})
    refused(lambda: W.clean_text({"blocks": [{"t": "h", "text": "x"}] * 201}), "at most 200")
    refused(lambda: W.clean_text({"blocks": [{"t": "ul", "items": ["x"] * 61}]}), "at most 60 items")
    refused(lambda: W.clean_text({"blocks": [{"t": "blink", "text": "x"}]}), "heading, paragraph, list or table")
    refused(lambda: W.clean_text({"blocks": "nope"}), "{blocks")
    refused(lambda: W.clean_text({"blocks": [para(*[{"text": "a", "cite": {"doc_id": "d"}}] * 101)]}), "100 citations")


def test_a_stored_section_never_holds_a_quote():
    c = W.clean_text({"blocks": [para({"text": "x", "cite": {"doc_id": "d1", "locator": "p. 2", "quote": "some words"}})]})
    assert "quote" not in c["blocks"][0]["runs"][0]["cite"]
    kept = W.clean_text({"blocks": [para({"text": "x", "cite": {"doc_id": "d1", "quote": "some words"}})]}, keep_quote=True)
    assert kept["blocks"][0]["runs"][0]["cite"]["quote"] == "some words"


# ── a diagram: shapes and caps ───────────────────────────────────────────────────────────

FLOW = {"type": "flow", "title": "Order to cash", "nodes": [{"id": "a", "label": "Order"}, {"id": "b", "label": "Ship"},
                                                            {"id": "c", "label": "Bill"}],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c", "label": "after dispatch"}, {"from": "c", "to": "a"}]}
SWIM = {"type": "swimlane", "lanes": [{"id": "s", "label": "Sales"}, {"id": "f", "label": "Finance"}],
        "nodes": [{"id": "a", "label": "Quote", "lane": "s"}, {"id": "b", "label": "Invoice", "lane": "f"}],
        "edges": [{"from": "a", "to": "b"}]}
MATRIX = {"type": "matrix", "x": {"label": "Effort", "low": "Low", "high": "High"},
          "y": {"label": "Value", "low": "Low", "high": "High"},
          "items": [{"label": "Larch ERP", "x": 0.2, "y": 0.9}, {"label": "Alder portal", "x": 0.8, "y": 0.4}]}


def test_the_three_diagram_kinds_are_accepted_and_cycles_are_allowed():
    for d in (FLOW, SWIM, MATRIX):
        c = W.clean_diagram(d)
        assert c["type"] == d["type"] and W.clean_diagram(c) == c
        assert W.outline(c)
    assert len(W.clean_diagram(FLOW)["edges"]) == 3                    # a -> b -> c -> a
    assert "Order to Ship" in W.outline(W.clean_diagram(FLOW)) and "Bill to Order" in W.outline(W.clean_diagram(FLOW))


def test_a_diagram_refuses_what_does_not_fit_in_one_sentence():
    nodes = lambda n: [{"id": f"n{i}", "label": f"Box {i}"} for i in range(n)]       # noqa: E731
    refused(lambda: W.clean_diagram({"type": "flow", "nodes": nodes(41), "edges": []}), "at most 40 boxes")
    assert W.clean_diagram({"type": "flow", "nodes": nodes(40), "edges": []})
    e61 = [{"from": "n0", "to": f"n{i % 40}", "label": str(i)} for i in range(61)]
    refused(lambda: W.clean_diagram({"type": "flow", "nodes": nodes(40), "edges": e61}), "at most 60 arrows")
    lanes = lambda n: [{"id": f"l{i}", "label": f"Lane {i}"} for i in range(n)]      # noqa: E731
    refused(lambda: W.clean_diagram({"type": "swimlane", "lanes": lanes(9), "nodes": [], "edges": []}), "at most 8 lanes")
    items = [{"label": f"i{i}", "x": 0.5, "y": 0.5} for i in range(31)]
    refused(lambda: W.clean_diagram({**MATRIX, "items": items}), "at most 30 items")
    refused(lambda: W.clean_diagram({**FLOW, "edges": [{"from": "a", "to": "zz"}]}), "zz", "not one of the boxes")
    refused(lambda: W.clean_diagram({**FLOW, "edges": [{"from": "nope", "to": "a"}]}), "nope", "not one of the boxes")
    refused(lambda: W.clean_diagram({**FLOW, "nodes": FLOW["nodes"] + [{"id": "a", "label": "Again"}]}), "Two boxes")
    refused(lambda: W.clean_diagram({**SWIM, "nodes": [{"id": "a", "label": "Q", "lane": "zz"}], "edges": []}), "lanes")
    refused(lambda: W.clean_diagram({**MATRIX, "items": [{"label": "x", "x": 1.5, "y": 0.2}]}), "from 0 (low) to 1")
    refused(lambda: W.clean_diagram({**MATRIX, "items": [{"label": "x", "x": True, "y": 0.2}]}), "from 0 (low) to 1")
    refused(lambda: W.clean_diagram({"type": "venn"}), "flow, a swimlane or a matrix")
    refused(lambda: W.clean_diagram({**FLOW, "nodes": [{"id": "a b", "label": "x"}], "edges": []}), "letters, digits")
    refused(lambda: W.clean_diagram({**FLOW, "nodes": [{"id": "a", "label": "<b>"}], "edges": []}), "HTML, a link or a script")


# ── the citation and quote check (with the project) ──────────────────────────────────────

def test_a_citation_names_a_live_document_and_its_quote_is_in_it(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    good = {"blocks": [para({"text": "Brandt is 18%", "cite": {"doc_id": did, "locator": "Customers", "quote": QUOTE}})]}
    sealed = W.seal(S, "text", W.clean_text(good, keep_quote=True))
    cite = sealed["blocks"][0]["runs"][0]["cite"]
    assert "quote" not in cite and cite["doc_id"] == did and cite["end"] > cite["start"] >= 0 and cite["hash"]
    # whitespace in the quote does not matter
    spaced = W.clean_text({"blocks": [para({"text": "x", "cite": {"doc_id": did, "quote": QUOTE.replace(" ", "  ")}})]},
                          keep_quote=True)
    assert W.seal(S, "text", spaced)
    wrong = W.clean_text({"blocks": [para({"text": "x", "cite": {"doc_id": did, "quote": "Brandt Motors is 40% of revenue"}})]},
                         keep_quote=True)
    refused(lambda: W.seal(S, "text", wrong), "not in that document, word for word")
    ghost = W.clean_text({"blocks": [para({"text": "x", "cite": {"doc_id": "no-such-doc", "quote": QUOTE}})]}, keep_quote=True)
    refused(lambda: W.seal(S, "text", ghost), "not in this project")
    d = dict(MATRIX, items=[{"label": "Brandt", "x": 0.1, "y": 0.1, "source": {"doc_id": did, "quote": "Orchid Water is the second customer"}}])
    assert W.seal(S, "diagram", W.clean_diagram(d, keep_quote=True))["items"][0]["source"]["hash"]
    d["items"][0]["source"]["quote"] = "Orchid Water is the first customer"
    refused(lambda: W.seal(S, "diagram", W.clean_diagram(d, keep_quote=True)), "not in that document")


def test_the_persons_own_route_checks_and_stores_no_document_words(S, fake):  # noqa: F811
    _built(S, fake)
    c, did = _client(S), doc_id(S)
    ops = [{"op": "tab_add", "tab": {"id": "t1", "title": "Customers memo"}},
           {"op": "block_add", "tab": "t1", "block": {"id": "x1", "kind": "text", "title": "Memo", "content": {"blocks": [
               {"t": "h", "text": "Concentration"},
               para({"text": "Brandt is 18%.", "cite": {"doc_id": did, "quote": QUOTE}})]}}}]
    r = c.post("/v1/overview/layout", json={"ops": ops})
    assert r.status_code == 200, r.text
    b = block(S, "x1")
    assert b["kind"] == "text" and b["by"] == "you" and b["custom"] and b["mark"] == "yours"
    assert b["data"]["as_of"] and b["data"]["changed"] == [] and b["data"]["forgotten"] == 0
    cite = b["data"]["content"]["blocks"][1]["runs"][0]["cite"]
    assert cite["name"] == "Sorrel information memorandum.md" and "quote" not in cite
    stored = json.dumps(PS.layout_events(S._store()))
    assert QUOTE not in stored and "Orchid" not in stored            # no word of the document in the log
    bad = c.post("/v1/overview/layout", json={"ops": [{"op": "block_add", "tab": "t1", "block": {
        "id": "x2", "kind": "text", "content": {"blocks": [para({"text": "x", "cite": {"doc_id": did, "quote": "made up words here"}})]}}}]})
    assert bad.status_code == 400 and "not in that document" in bad.text
    over = c.post("/v1/overview/layout", json={"ops": [{"op": "block_add", "tab": "t1", "block": {
        "id": "x3", "kind": "text", "content": {"blocks": [para({"text": "x" * 20001})]}}}]})
    assert over.status_code == 400 and "20,000" in over.text
    # an AI app cannot claim to be the person: `by` on this route is always "you"
    c.post("/v1/overview/layout", json={"ops": [{"op": "block_add", "tab": "t1", "block": {
        "id": "x4", "kind": "diagram", "by": "Claude Desktop", "content": FLOW}}]})
    assert block(S, "x4")["by"] == "you"


# ── forgetting, staying true ─────────────────────────────────────────────────────────────

def _memo(S, did, name="x1"):  # noqa: F811
    PS.add_op(S, {"op": "tab_add", "tab": {"id": "t1", "title": "Memo"}})
    from canongraph.overview import workspace as W2
    op = W2.seal_op(S, {"op": "block_add", "tab": "t1", "block": {"id": name, "kind": "text", "content": {"blocks": [
        para({"text": "Brandt is 18%. ", "cite": {"doc_id": did, "quote": QUOTE}}, {"text": "This is my own view."})]}}})
    PS.add_op(S, op)


def test_forgetting_a_cited_document_removes_the_citation_and_marks_the_gap_but_keeps_the_words(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    _memo(S, did)
    assert block(S, "x1")["data"]["content"]["blocks"][0]["runs"][0]["cite"]["doc_id"] == did
    S.redact(did)
    b = block(S, "x1")
    runs = b["data"]["content"]["blocks"][0]["runs"]
    assert "cite" not in runs[0] and runs[0]["gap"] is True
    assert "".join(r["text"] for r in runs) == "Brandt is 18%. This is my own view."      # the person's words stay
    assert b["data"]["forgotten"] == 1


def test_a_changed_cited_document_is_named_and_a_new_version_is_noticed(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    _memo(S, did)
    assert block(S, "x1")["data"]["line"] is None
    S.ingest_document(did, "# Sorrel\n\nA different text altogether.", source="Sorrel information memorandum.md")
    d = block(S, "x1")["data"]
    assert d["changed"] == ["Sorrel information memorandum.md"] and d["forgotten"] == 0
    assert d["line"] == "A document cited here changed: Sorrel information memorandum.md"
    assert d["content"]["blocks"][0]["runs"][0]["cite"]["changed"] is True
    assert d["content"]["blocks"][0]["runs"][1]["text"] == "This is my own view."     # the words are never rewritten


def test_archive_export_and_rename_carry_the_blocks(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    _memo(S, did)
    PS.add_op(S, {"op": "tab_rename", "tab": "t1", "title": "Renamed memo"})
    PS.add_op(S, {"op": "block_add", "tab": "t1", "block": {"id": "d1", "kind": "diagram", "content": SWIM}})
    tabs = page(S)
    t1 = next(t for t in tabs if t["id"] == "t1")
    assert t1["title"] == "Renamed memo" and [b["kind"] for b in t1["blocks"]] == ["text", "diagram"]
    saved = L.saved_form(tabs, [t for t in tabs if t["id"] != "t1"])
    st = next(t for t in saved["tabs"] if t["id"] == "t1")
    assert [b["kind"] for b in st["blocks"]] == ["text", "diagram"] and st["blocks"][0]["content"] and st["blocks"][1]["by"] == "you"
    # the project's log is what an archive and an export carry: the layout events hold both blocks, and no quote
    ev = json.dumps(PS.layout_events(S._store()))
    assert '"kind": "diagram"' in ev and '"kind": "text"' in ev and QUOTE not in ev
    # a layout rebuilt from the events alone gives the same blocks (replay)
    replay = L.apply_layout([{"id": "x", "title": "x", "blocks": []}] + [], PS.layout_events(S._store()))
    assert any(t["id"] == "t1" and len(t["blocks"]) == 2 for t in replay)


# ── the AI-app proposal path ─────────────────────────────────────────────────────────────

def test_an_ai_app_proposes_a_written_section_and_the_person_approves_it(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    pid = _ok(propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "text", "title": "Customer view", "content": {"blocks": [
        {"t": "h", "text": "Customers"},
        para({"text": "Brandt is the largest.", "cite": {"doc_id": did, "quote": QUOTE}})]}}}))
    assert not [b for t in page(S) for b in t["blocks"] if b["kind"] == "text"]       # nothing before the yes
    ov = V.read(S, build=False)
    card = next(p for p in ov["proposals"] if p["id"] == pid)
    line = card["steps"][0]["lines"][0]
    assert line["k"].startswith("Written section") and "Customers" in line["t"] and line["content"]["blocks"]
    assert PS.answer_proposal(S, pid, True)
    b = next(b for t in page(S) for b in t["blocks"] if b["kind"] == "text")
    assert b["by"] and b["by"] != "you"                                              # who made it travels with the block
    assert b["custom"] and b["title"] == "Customer view" and b["data"]["content"]["blocks"][1]["runs"][0]["cite"]["name"]
    ops = [o for e in PS.layout_events(S._store()) for o in e["ops"] if o.get("op") == "block_add" and o["block"]["kind"] == "text"]
    assert ops[0]["by"] and ops[0]["block"]["content"]["blocks"][1]["runs"][0]["cite"]["hash"]


def test_a_proposal_is_refused_in_one_sentence_when_the_quote_is_not_in_the_document(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    out = propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "text", "content": {"blocks": [
        para({"text": "x", "cite": {"doc_id": did, "quote": "words that are not there"}})]}}})
    assert out.startswith("overview_propose: error: ") and "not in that document" in out
    out = propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "text", "content": {"blocks": []}}})
    assert "at least one heading" in out
    out = propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "diagram", "content": {"type": "flow", "nodes": [], "edges": []}}})
    assert "at least one box" in out
    out = propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "diagram", "content": {
        **FLOW, "edges": [{"from": "a", "to": "q"}]}}})
    assert "not one of the boxes" in out


def test_a_proposal_whose_cited_document_is_forgotten_before_approval_no_longer_applies(S, fake):  # noqa: F811
    _built(S, fake)
    did = doc_id(S)
    pid = _ok(propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "text", "content": {"blocks": [
        para({"text": "x", "cite": {"doc_id": did, "quote": QUOTE}})]}}}))
    # the engine's own check (the page shows "no longer applies")
    tabs = page(S)
    op = PS.ops_of(next(p for p in PS.proposals(S._store()) if p["pid"] == pid))
    assert AG.applies(S, tabs, op)
    from canongraph.overview import factsheet as F
    import types
    S.redact(did)
    assert not AG.applies(S, page(S), op) or not PS.proposals(S._store())         # dropped by the redaction, or no longer applies


def test_an_ai_app_proposes_and_edits_a_diagram(S, fake):  # noqa: F811
    _built(S, fake)
    pid = _ok(propose({"type": "add_tab", "title": "Process", "blocks": [{"kind": "diagram", "title": "Flow", "content": FLOW}]}))
    card = next(p for p in V.read(S, build=False)["proposals"] if p["id"] == pid)
    ln = card["steps"][0]["lines"][0]
    assert ln["kind"] == "diagram" and ln["content"]["type"] == "flow" and "Order" in ln["t"] and "Ship" in ln["t"]
    PS.answer_proposal(S, pid, True)
    d = next(b for t in page(S) for b in t["blocks"] if b["kind"] == "diagram")
    assert d["data"]["content"]["edges"][1]["label"] == "after dispatch" and d["by"]
    pid2 = _ok(propose({"type": "edit_content", "block_id": d["id"], "content": SWIM}))
    PS.answer_proposal(S, pid2, True)
    assert next(b for t in page(S) for b in t["blocks"] if b["id"] == d["id"])["data"]["content"]["type"] == "swimlane"
    out = propose({"type": "edit_content", "block_id": "glance", "content": SWIM})
    assert "overview_propose: error" in out


def test_help_and_read_text_show_both_kinds(S, fake):  # noqa: F811
    _built(S, fake)
    h = manage("help", topic="overview_propose")
    assert '"type":"edit_content"' in h and "diagram" in h and "cut" not in h
    PS.add_op(S, {"op": "tab_add", "tab": {"id": "t1", "title": "Memo"}},
              {"op": "block_add", "tab": "t1", "block": {"id": "x1", "kind": "text", "content": {"blocks": [
                  {"t": "h", "text": "Renewals"}, para({"text": "Alder renews in March."})]}}},
              {"op": "block_add", "tab": "t1", "block": {"id": "d1", "kind": "diagram", "content": FLOW}})
    txt = manage("overview")
    assert "words: Renewals / Alder renews in March." in txt
    assert "Flow \"Order to cash\": boxes Order, Ship, Bill. Arrows: Order to Ship; Ship to Bill (after dispatch); Bill to Order." in txt
    assert len(txt) <= 6000
    js = json.loads(manage("overview", {"format": "json"}))
    assert any(b.get("read") for t in js["tabs"] for b in t["blocks"])


def test_what_an_ai_app_reads_of_sections_is_capped_inside_the_budget(S, fake):  # noqa: F811
    _built(S, fake)
    ops = [{"op": "tab_add", "tab": {"id": "t1", "title": "Memo"}}]
    for i in range(30):
        ops.append({"op": "block_add", "tab": "t1", "block": {"id": f"x{i}", "kind": "text", "content": {"blocks": [
            para({"text": ("word " * 400)})]}}})
    PS.add_op(S, *ops)
    txt = manage("overview")
    assert len(txt) <= 6000
    read = [ln for ln in txt.splitlines() if ln.strip().startswith("words:")]
    assert read and all(len(ln) <= AG.READ_BLOCK_CHARS + 20 for ln in read)
    assert sum(len(ln) for ln in read) <= AG.READ_BLOCKS_TOTAL + 100
    js = manage("overview", {"format": "json"})
    assert len(js) <= 10000


# ── "Change this page": a scripted model drafts each kind, with no figure the sentence lacks ──

def _ask(S, reply, sentence):  # noqa: F811
    from canongraph.overview import request as R
    return R.check(S, json.dumps(reply), sentence)


def test_change_this_page_may_draft_a_written_section_and_a_diagram(S, fake):  # noqa: F811
    _built(S, fake)
    summary, ops = _ask(S, {"summary": "Add a section and a diagram", "ops": [
        {"type": "add_tab", "title": "Onboarding", "blocks": [
            {"kind": "text", "content": {"blocks": [{"t": "h", "text": "Steps"}, {"t": "ul", "items": ["Sign", "Pay"]}]}},
            {"kind": "diagram", "content": {"type": "flow", "nodes": [{"id": "a", "label": "Sign"}, {"id": "b", "label": "Pay"}],
                                            "edges": [{"from": "a", "to": "b"}]}}]}]},
                        "Add an onboarding tab with the steps sign and pay, and a diagram of it")
    kinds = [b["kind"] for b in ops[0]["blocks"]]
    assert kinds == ["text", "diagram"]
    from canongraph.overview import request as R
    for bad, why in (
            ({"kind": "text", "content": {"blocks": [{"t": "p", "runs": [{"text": "Revenue is 42 million"}]}]}}, "figure"),
            ({"kind": "text", "content": {"blocks": [{"t": "p", "runs": [{"text": "ok", "cite": {"doc_id": "d1"}}]}]}}, "source"),
            ({"kind": "diagram", "content": {"type": "flow", "nodes": [{"id": "a", "label": "Step 2"}], "edges": []}}, "figure"),
            ({"kind": "diagram", "content": {"type": "matrix", "x": {"label": "E", "low": "l", "high": "h"},
                                             "y": {"label": "V", "low": "l", "high": "h"},
                                             "items": [{"label": "A", "x": 0.5, "y": 0.5, "source": {"doc_id": "d"}}]}}, "source")):
        with pytest.raises(ValueError):
            R.check(S, json.dumps({"summary": "x", "ops": [{"type": "add_block", "tab_id": "glance", "block": bad}]}),
                    "Add an onboarding tab")


def test_the_drafting_prompt_lists_both_kinds_and_edit_content(S, fake):  # noqa: F811
    from canongraph.overview import request as R
    p = R.prompt("add a section", {"tabs": []})
    assert '"kind":"text"' in p and '"kind":"diagram"' in p and '"type":"edit_content"' in p
    assert "swimlane" in p and "matrix" in p
    assert set(R.DRAFT_BLOCKS) == {"note", "question", "text", "diagram"}
