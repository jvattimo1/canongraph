"""cg322 - independent review of cg320 (Requests): the cases that made a status, a link, a change or a read wrong.
Invented data only (plants and trees)."""
from canongraph import requestlist as RL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg320_requests import HEAD, _rows, _wb


# ── statuses ──────────────────────────────────────────────────────────────────────────────────

def test_tbc_tbd_and_a_dash_are_outstanding_not_not_applicable():
    # "TBC" (to be confirmed) and "TBD" promise an answer; a lone dash is an empty cell. None of them says the request
    # does not apply. The shared reader (`qa.skip_reason`) files them under "not applicable".
    for resp in ("TBC", "tbd", "To be confirmed", "To be determined", "-", "--", "..."):
        assert RL.decide(resp)[0] == "outstanding", resp
    assert RL.decide("N/A")[0] == "not_applicable"
    assert RL.decide("Not applicable")[0] == "not_applicable"
    assert RL.decide("N/A for the Alder site; the Birch site runs two monitoring tools.")[0] == "answered"


def test_a_response_that_is_only_a_link_points_elsewhere():
    for resp in ("https://share.example.invalid/room/1.1", "See https://share.example.invalid/room/1.1",
                 "<https://share.example.invalid/x>", "Link: www.example.invalid/room/1.2",
                 "https://a.example.invalid/1 https://a.example.invalid/2"):
        assert RL.decide(resp)[0] == "pointed", resp
    assert RL.decide("Hosted on two servers in the Larch region; details at https://a.example.invalid/x")[0] == "answered"


def test_a_header_row_repeated_mid_sheet_is_not_a_request(S, tmp_path):  # noqa: F811
    rows = [HEAD,
            ["1.1", "Provide the network diagram of the Alder site", "", ""],
            ["1.2", "List the hosting providers and the regions used", "Two providers in the Larch region.", ""],
            ["1.3", "Provide the disaster recovery plan for the sites", "", ""],
            HEAD,                                                  # the header again, as printed on page two
            ["2.1", "Provide the staff organisation chart of the team", "", "Open"],
            ["2.2", "Provide the standard employment contract", "", ""]]
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Sheet1": rows}))
    v = RL.view(S)
    assert [r["ref"] for r in v["rows"]] == ["1.1", "1.2", "1.3", "2.1", "2.2"]
    assert v["counts"]["total"] == 5


# ── links ─────────────────────────────────────────────────────────────────────────────────────

def _one_list(refs_responses):
    rows = [{"ref": ref, "response": resp, "request": f"Provide item {i}", "category": ""}
            for i, (ref, resp) in enumerate(refs_responses)]
    RL._prepare(rows)
    return [{"rows": rows}], rows


def _doc(src):
    return {"name": src.rsplit("/", 1)[-1], "source": src, "stored": None}


def test_the_response_names_a_file_only_as_whole_words():
    lists, rows = _one_list([("1.1", "See the Larch site plan 12 for the hosting."),
                             ("1.2", "The Hazel policy v1.20 replaced the earlier one."),
                             ("1.3", "Described in the Larch site plan 1, chapter two.")])
    docs = {"d1": _doc("Larch site plan 1.pdf"), "d2": _doc("Hazel policy v1.2.pdf")}
    RL.link(lists, docs, ())
    got = {r["ref"]: [d["doc_id"] for d in r["docs"]] for r in rows}
    assert got == {"1.1": [], "1.2": [], "1.3": ["d1"]}


def test_a_reference_that_is_a_word_links_no_file_by_its_name():
    # section letters and words ("A", "General") are references in some lists; "A note on pricing.pdf" answers nothing
    lists, rows = _one_list([("A", ""), ("B", ""), ("General", ""), ("A-12", "")])
    docs = {"d1": _doc("A note on pricing.pdf"), "d2": _doc("General - minutes.pdf"),
            "d3": _doc("B/notes.pdf"), "d4": _doc("A-12 policy.pdf")}
    RL.link(lists, docs, ())
    got = {r["ref"]: [d["doc_id"] for d in r["docs"]] for r in rows}
    assert got == {"A": [], "B": [], "General": [], "A-12": ["d4"]}


def test_a_dated_file_name_or_version_is_no_reference():
    lists, rows = _one_list([("1.1", ""), ("1.2", ""), ("2026", ""), ("11.1", "")])
    docs = {"d1": _doc("2026-11-03 notes.pdf"), "d2": _doc("v1.2 policy.pdf"), "d3": _doc("1.10_network.pdf"),
            "d4": _doc("1.1_network.pdf")}
    RL.link(lists, docs, ())
    got = {r["ref"]: [d["doc_id"] for d in r["docs"]] for r in rows}
    assert got["1.1"] == ["d4"] and got["1.2"] == [] and got["11.1"] == []
    assert got["2026"] == []                                       # a year at the start of a name is a date


# ── changes between versions ──────────────────────────────────────────────────────────────────

def _r(ref, cat, req, resp="", base="outstanding"):
    return {"ref": ref, "category": cat, "request": req, "response": resp, "base": base}


def test_two_tabs_with_the_same_references_are_compared_tab_by_tab():
    old = [_r("1.1", "Finance", "Provide the audited accounts"), _r("1.2", "Finance", "Provide the budget")]
    new = [_r("1.1", "Finance", "Provide the audited accounts"), _r("1.2", "Finance", "Provide the budget"),
           _r("1.1", "Legal", "Provide the articles of the Rowan company"),
           _r("1.2", "Legal", "Provide the board minutes", "Minutes of four meetings, signed.", "answered")]
    c = RL.changes(new, old)
    assert c["counts"]["added"] == 2
    assert {x["request"] for x in c["rows"] if x["kind"] == "added"} == {"Provide the articles of the Rowan company",
                                                                          "Provide the board minutes"}


# ── reads: fresh for an AI app, never stale served as fresh ───────────────────────────────────

def test_the_ai_read_is_exact_and_a_stale_read_says_updating(monkeypatch):
    seen = {}

    def fake_view(S, fresh=False, persist=False):
        seen.update(fresh=fresh, persist=persist)
        return {"lists": [{"doc_id": "x", "name": "x", "n": 0, "previous": None}], "rows": [], "counts": {},
                "categories": [], "changes": [], "as_of": None, "updating": True}
    monkeypatch.setattr(RL, "view", fake_view)
    from canongraph import server
    out = server.requests()
    assert seen["fresh"] is True                                   # an agent answer is never a last-good value
    out = RL.read_for_ai(server)
    assert out.get("updating") is True                             # the REST read says when it was served stale


def test_a_view_computed_from_families_still_rebuilding_is_not_kept_as_fresh(S, tmp_path, monkeypatch):  # noqa: F811
    old = [["1.1", "Provide the network diagram of the Alder site", "", ""],
           ["1.2", "List the hosting providers and the regions used", "Two providers.", ""],
           ["1.3", "Provide the disaster recovery plan for the sites", "", ""]]
    S.ingest_file(_wb(tmp_path, "Birch request list v1.xlsx", {"Sheet1": [HEAD] + old}))
    assert len(RL.view(S)["lists"]) == 1
    from canongraph.families import fold as FF
    stale = FF.families(S._store())                                # the families of the log before v2
    S.ingest_file(_wb(tmp_path, "Birch request list v2.xlsx", {"Sheet1": [HEAD] + old}))
    real = FF.families
    monkeypatch.setattr(FF, "families", lambda store: stale)       # a refresh is in flight: the old answer comes back
    first = RL.view(S)
    assert len(first["lists"]) == 2 and first.get("updating") is True
    monkeypatch.setattr(FF, "families", real)                      # the refresh lands; the log has not moved
    again = RL.view(S)
    assert [x["name"] for x in again["lists"]] == ["Birch request list v2.xlsx"]
    assert not again.get("updating")
