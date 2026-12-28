"""cg320 - the Requests of a project: a request list kept live. Invented data only (plants and trees)."""
import pytest

from canongraph import requestlist as RL
from tests.test_cg167_overview import S  # noqa: F401


def _wb(tmp_path, name, sheets):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sn, rows in sheets.items():
        ws = wb.create_sheet(sn)
        for r in rows:
            ws.append(list(r))
    p = tmp_path / name
    wb.save(p)
    return str(p)


HEAD = ["Ref", "Request", "Response", "Status"]
INFRA = [HEAD,
         ["1.1", "Provide the network diagram of the Alder site", "", ""],
         ["1.2", "List the hosting providers and the regions used", "Hosted with two providers in the Larch region.", ""],
         ["1.3", "Provide the disaster recovery plan for the sites", "See attached", ""],
         ["1.4", "Describe the copy schedule for the databases", "Nightly copies are kept for thirty days.", "Open"],
         ["1.5", "Provide the penetration test report of last year", "", "Closed"],
         ["1.6", "Provide a copy of the Sorrel licence agreement", "Not applicable", ""],
         ["1.7", "Provide the staff organisation chart of the team", "To follow", "Pending"],
         ["1.8", "Provide the incident response procedure", "The steps are written in Hazel incident procedure, version four.", ""],
         ["1.9", "Describe the monitoring tools in use today", "Monitoring runs on two tools chosen by the platform team.", "Priority high"]]


def _rows(v):
    return {r["ref"]: r for r in v["rows"]}


def _ingest_doc(S, name, text=None, source=None):
    S.ingest_document(name, text or f"# {name}\n\nSome words about {name} and the Alder site.", source=source or name)


@pytest.fixture()
def project(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    return S


def test_every_status_and_the_status_column_that_disagrees(project):
    v = RL.view(project)
    r = _rows(v)
    assert [x["list"] for x in v["rows"]][0] == "Birch request list.xlsx"
    assert r["1.1"]["status"] == "outstanding"                  # no response
    assert r["1.2"]["status"] == "answered"
    assert r["1.3"]["status"] == "pointed"                      # "see attached"
    assert r["1.4"]["status"] == "outstanding" and "open" in r["1.4"]["note"].lower()
    assert r["1.5"]["status"] == "pointed" and r["1.5"]["note"] == "Marked closed in the list, no response written"
    assert r["1.6"]["status"] == "not_applicable"
    assert r["1.7"]["status"] == "outstanding"                  # "To follow" and "Pending"
    assert r["1.8"]["status"] == "answered"
    assert r["1.9"]["status"] == "answered"                     # "Priority high" is not an explicit status
    assert v["counts"] == {"answered": 3, "received": 0, "outstanding": 3, "pointed": 2, "not_applicable": 1, "total": 9}
    assert r["1.2"]["row"] and r["1.2"]["doc_id"] == "Birch request list.xlsx"


# ── documents that answer a request ─────────────────────────────────────────────────────────

def _docs_of(v, ref):
    return {d["name"]: d["why"] for d in _rows(v)[ref]["docs"]}


def test_a_document_is_linked_by_file_name_prefix_and_says_why(project):
    _ingest_doc(project, "1.1_network diagram.md")
    _ingest_doc(project, "1.1.2_notes on the diagram.md")           # another request's number, not 1.1
    _ingest_doc(project, "1.2 hosting.md")
    _ingest_doc(project, "1.5-pentest summary.md")
    v = RL.view(project)
    assert _docs_of(v, "1.1") == {"1.1_network diagram.md": "file name starts with 1.1"}
    assert "1.1.2_notes on the diagram.md" not in str(_rows(v)["1.1"]["docs"])
    assert "1.2 hosting.md" in _docs_of(v, "1.2")
    assert "1.5-pentest summary.md" in _docs_of(v, "1.5")


def test_a_document_is_linked_by_the_folder_it_sits_in(project):
    _ingest_doc(project, "plan.md", source="1.3 Recovery/plan.md")
    v = RL.view(project)
    assert _docs_of(v, "1.3") == {"plan.md": "sits in folder 1.3 Recovery"}


def test_a_document_the_response_names_is_linked(project):
    _ingest_doc(project, "Hazel incident procedure.md")
    v = RL.view(project)
    assert _docs_of(v, "1.8") == {"Hazel incident procedure.md": "the response names this file"}
    assert _rows(v)["1.8"]["status"] == "answered"                  # it has its own written response


def test_a_name_shorter_than_eight_characters_is_not_a_link(S, tmp_path):  # noqa: F811
    rows = [HEAD, ["1", "Provide the long term budget plan", "See the file Plan 1", ""],
            ["2", "Provide the Alder staff list", "", ""], ["3", "Provide the supplier list please", "", ""]]
    S.ingest_file(_wb(tmp_path, "Ash request list.xlsx", {"Sheet1": rows}))
    _ingest_doc(S, "Plan 1.md")
    v = RL.view(S)
    assert _rows(v)["1"]["docs"] == []


def test_a_bare_integer_links_only_with_three_documents_named_that_way(S, tmp_path):  # noqa: F811
    rows = [HEAD, ["1", "Provide the long term budget plan", "", ""],
            ["2", "Provide the Alder staff list for the year", "", ""], ["3", "Provide the supplier list please", "", ""]]
    S.ingest_file(_wb(tmp_path, "Ash request list.xlsx", {"Sheet1": rows}))
    _ingest_doc(S, "2 pager.md")
    assert _rows(RL.view(S))["2"]["docs"] == []                    # one document in the pattern: "2 pager"
    assert _rows(RL.view(S))["2"]["status"] == "outstanding"
    _ingest_doc(S, "1_budget.md")
    _ingest_doc(S, "3_suppliers.md")
    v = RL.view(S)                                                 # three now: the pattern is used
    assert _docs_of(v, "2") == {"2 pager.md": "file name starts with 2"}
    assert _rows(v)["2"]["status"] == "received"


def test_a_bare_integer_does_not_link_when_the_references_are_not_all_integers(S, tmp_path):  # noqa: F811
    rows = [HEAD, ["1", "Provide the long term budget plan", "", ""],
            ["A-2", "Provide the Alder staff list for the year", "", ""], ["3", "Provide the supplier list please", "", ""]]
    S.ingest_file(_wb(tmp_path, "Ash request list.xlsx", {"Sheet1": rows}))
    for n in ("1_budget.md", "3_suppliers.md", "4_other.md", "2_a.md"):
        _ingest_doc(S, n)
    v = RL.view(S)
    assert _rows(v)["1"]["docs"] == [] and _rows(v)["3"]["docs"] == []


def test_a_document_received_without_a_written_response_is_received_not_answered(project):
    _ingest_doc(project, "1.1_network diagram.md")                  # 1.1: no response
    _ingest_doc(project, "1.3_recovery plan.md")                    # 1.3: "see attached"
    _ingest_doc(project, "1.2_hosting.md")                          # 1.2: a response is written
    _ingest_doc(project, "1.6_licence.md")                          # 1.6: not applicable
    _ingest_doc(project, "1.4_copies.md")                          # 1.4: marked open but with a response
    v = RL.view(project)
    r = _rows(v)
    assert r["1.1"]["status"] == "received" and r["1.3"]["status"] == "received"
    assert r["1.2"]["status"] == "answered"
    assert r["1.6"]["status"] == "not_applicable"
    assert r["1.4"]["status"] == "outstanding"
    assert v["counts"]["received"] == 2


def test_a_list_marked_open_where_a_document_has_arrived_says_so(S, tmp_path):  # noqa: F811
    rows = [HEAD, ["1.1", "Provide the network diagram of the Alder site", "", "Open"],
            ["1.2", "Provide the staff list for the Fern team", "", ""], ["1.3", "Provide the supplier list please", "", ""]]
    S.ingest_file(_wb(tmp_path, "Ash request list.xlsx", {"Sheet1": rows}))
    _ingest_doc(S, "1.1_network.md")
    r = _rows(RL.view(S))["1.1"]
    assert r["status"] == "received" and "document has arrived" in r["note"]


def test_the_request_lists_themselves_are_never_linked_as_answers(S, tmp_path):  # noqa: F811
    rows = [HEAD, ["Birch", "Provide the network diagram of the Alder site", "", ""],
            ["1.2", "Provide the staff list for the Fern team", "", ""], ["1.3", "Provide the supplier list please", "", ""]]
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Sheet1": rows}))
    assert _rows(RL.view(S))["Birch"]["docs"] == []


# ── two lists, versions ──────────────────────────────────────────────────────────────────────

def test_two_lists_in_one_project_each_give_their_requests(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Birch technology requests.xlsx", {"Systems": INFRA}))
    hr = [["Ref", "Category", "Request", "Response", "Status"],
          ["A-1", "People", "Provide the employee headcount by team", "Forty people in six teams.", ""],
          ["A-2", "People", "Provide the standard employment contract", "", "Open"],
          ["A-3", "Pay", "Provide the bonus plan for managers", "To follow", ""]]
    S.ingest_file(_wb(tmp_path, "Fern people requests.xlsx", {"Sheet1": hr}))
    _ingest_doc(S, "A-2 contract.md")
    v = RL.view(S)
    assert [x["name"] for x in v["lists"]] == ["Birch technology requests.xlsx", "Fern people requests.xlsx"]
    assert v["counts"]["total"] == 12
    assert set(v["categories"]) == {"People", "Pay"}
    assert _rows(v)["A-2"]["status"] == "received" and _rows(v)["A-1"]["category"] == "People"
    rows, err = RL.select(v, "outstanding", "people")
    assert err is None and [r["ref"] for r in rows] == []         # A-2 is received now
    rows, _ = RL.select(v, "received", "People")
    assert [r["ref"] for r in rows] == ["A-2"]
    assert RL.select(v, "nonsense")[1]


def _v(rows, sheet="Sheet1"):
    return {sheet: [HEAD] + rows}


def test_a_newer_version_of_a_list_shows_each_kind_of_change(S, tmp_path):  # noqa: F811
    old = [["1.1", "Provide the network diagram of the Alder site", "", ""],
           ["1.2", "List the hosting providers and the regions used", "Two providers.", ""],
           ["1.3", "Provide the disaster recovery plan for the sites", "", ""],
           ["1.4", "Describe the copy schedule for the databases", "", "Open"],
           ["1.5", "Provide the penetration test report of last year", "Report one.", ""]]
    new = [["1.1", "Provide the network diagram of the Alder site", "Diagram of the Alder site, drawn in May.", ""],   # newly answered
           ["1.2", "List the hosting providers and the regions used", "Three providers in total.", ""],              # response changed
           ["1.3", "Provide the disaster recovery plan for the sites", "", "Closed"],                               # status changed
           ["1.4", "Describe the copy schedule for the databases", "", "Open"],                                   # unchanged
           ["1.6", "Provide the staff organisation chart of the team", "", ""]]                                     # added (1.5 removed)
    S.ingest_file(_wb(tmp_path, "Birch request list v1.xlsx", _v(old)))
    S.ingest_file(_wb(tmp_path, "Birch request list v2.xlsx", _v(new)))
    v = RL.view(S)
    assert [x["name"] for x in v["lists"]] == ["Birch request list v2.xlsx"]
    assert v["lists"][0]["previous"] == "Birch request list v1.xlsx"
    ch = v["changes"][0]
    assert ch["counts"] == {"added": 1, "removed": 1, "newly_answered": 1, "response_changed": 1, "status_changed": 1}
    by = {x["kind"]: x for x in ch["rows"]}
    assert by["added"]["ref"] == "1.6" and by["removed"]["ref"] == "1.5" and by["newly_answered"]["ref"] == "1.1"
    assert by["response_changed"]["before"] == "Two providers." and by["status_changed"]["after"] == "Points elsewhere"


# ── privacy, cache, reads ────────────────────────────────────────────────────────────────────

def test_a_redacted_list_and_a_redacted_linked_document_disappear_at_the_next_read(project):
    _ingest_doc(project, "1.1_network diagram.md")
    assert _rows(RL.view(project))["1.1"]["status"] == "received"
    project.redact("1.1_network diagram.md")
    v = RL.view(project)
    assert _rows(v)["1.1"]["docs"] == [] and _rows(v)["1.1"]["status"] == "outstanding"
    project.redact("Birch request list.xlsx")
    v = RL.view(project)
    assert v["lists"] == [] and v["rows"] == [] and RL.present(v) is None
    assert RL.text_section(v) == "" and RL.for_page(project) is None


def test_the_saved_copy_lives_with_the_project_and_a_redaction_removes_it(S, tmp_path, monkeypatch):  # noqa: F811
    import os
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")           # the desktop engine: values are saved beside the project
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    c = TestClient(S.build_rest_app())
    got = c.get("/v1/requests")
    assert got.status_code == 200 and got.json()["total"] == 9
    d = os.path.join(S._store().db_path and os.path.dirname(os.path.abspath(S._store().db_path)), "derived", "lastgood")
    saved = [os.path.join(d, f) for f in os.listdir(d)] if os.path.isdir(d) else []
    saved = [p for p in saved if os.path.basename(p).startswith("requests-")]
    assert saved and "network diagram of the Alder site" in open(saved[0], encoding="utf-8").read()
    S.redact("Birch request list.xlsx")
    assert not [p for p in saved if os.path.exists(p)]


def test_no_request_list_no_tab_and_no_text(S):  # noqa: F811
    _ingest_doc(S, "Plain note.md")
    v = RL.view(S)
    assert v["lists"] == [] and RL.for_page(S) is None
    assert RL.add_tab([{"id": "glance"}], None) == [{"id": "glance"}]
    assert RL.text_section(v) == ""


def test_the_overview_page_gets_the_tab_the_text_section_and_the_person_can_hide_it(project):
    from canongraph.overview import layout as L, text as TX
    v = RL.for_page(project)
    tabs = RL.add_tab([{"id": "glance", "title": "At a glance", "blocks": []}], v)
    assert [t["id"] for t in tabs] == ["glance", "requests"]
    assert tabs[1]["blocks"][0]["key"] == "requests" and tabs[1]["blocks"][0]["id"] == "b:requests"
    hidden = L.apply_layout(tabs, [{"op": "tab_hide", "tab": "requests", "hidden": True}])
    assert hidden[1]["hidden"] is True
    assert "requests" in L.APP_TAB_IDS
    txt = TX.lines({"header": {}, "requests": v})
    line = next(x for x in txt if x.startswith("Requests ("))
    assert "9 requests, 3 answered, 0 document received, 3 outstanding, 1 not applicable, 2 point elsewhere" in line
    assert "Outstanding: 1.1, 1.4, 1.7." in line
    assert line.count("1.1") == 1


def test_the_text_for_an_ai_app_caps_the_outstanding_references():
    rows = [{"ref": f"R{i}", "request": "x" * 20, "status": "outstanding"} for i in range(60)]
    v = {"lists": [{"name": "Plum list"}], "as_of": "4 Mar 2026",
         "counts": {"total": 60, "answered": 0, "received": 0, "outstanding": 60, "pointed": 0, "not_applicable": 0}, "rows": rows}
    t = RL.text_section(v)
    assert "as of 4 Mar 2026" in t and "R39" in t and "R40" not in t and "and 20 more" in t


def test_the_rest_read_filters_and_refuses_a_bad_status(project):
    from starlette.testclient import TestClient
    c = TestClient(project.build_rest_app())
    got = c.get("/v1/requests", params={"status": "outstanding"}).json()
    assert [r["ref"] for r in got["rows"]] == ["1.1", "1.4", "1.7"] and got["total"] == 3
    assert got["counts"]["total"] == 9 and got["lists"][0]["name"] == "Birch request list.xlsx"
    assert c.get("/v1/requests", params={"status": "nonsense"}).status_code == 400
    assert c.get("/v1/requests", params={"category": "none such"}).json()["rows"] == []


def test_the_route_is_allow_listed_and_served():
    from pathlib import Path
    lst = (Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "allowed_routes.txt").read_text().splitlines()
    assert "GET /api/v1/requests" in lst


def test_manage_requests_returns_the_rows_and_is_listed_in_help(tmp_path, monkeypatch):
    pytest.importorskip("quickjs")
    import json
    from tests import slim_fixture
    from tests.test_manage_tool import manage
    S = slim_fixture.build(tmp_path, monkeypatch)
    try:
        S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
        got = json.loads(manage(S, "requests", {"status": "outstanding"}))
        assert [r["ref"] for r in got["rows"]] == ["1.1", "1.4", "1.7"]
        assert got["counts"]["total"] == 9
        assert "status must be one of" in manage(S, "requests", {"status": "bogus"})
        assert "requests - " in manage(S, "help")
        assert "status: " in manage(S, "help", topic="requests")
    finally:
        monkeypatch.setenv("CG_MCP_TOOLS", "lean")
        S._register_read_tools()
        S._reset_backend()


def test_the_overview_read_carries_the_requests_tab_the_view_and_the_text(project):
    from canongraph.overview import text as TX, view as V
    _ingest_doc(project, "1.1_network diagram.md")
    V.build_now(project, None, max_calls=0)
    ov = V.read(project, build=False)
    assert ov["requests"]["counts"]["received"] == 1 and ov["requests"]["lists"][0]["name"] == "Birch request list.xlsx"
    tabs = ov["page"]["tabs"]
    assert tabs[-2]["id"] == "requests" and tabs[-2]["title"] == "Requests" and tabs[-1]["id"] == "week"
    assert any(x.startswith("Requests (") for x in TX.lines(ov))


def test_the_overview_read_without_a_request_list_has_no_requests_tab(S):  # noqa: F811
    from canongraph.overview import view as V
    _ingest_doc(S, "Plain note.md")
    V.build_now(S, None, max_calls=0)
    ov = V.read(S, build=False)
    assert ov["requests"] is None and "requests" not in [t["id"] for t in ov["page"]["tabs"]]


# ── cost: measured on a big invented project (set CG320_MEASURE=<documents> to run it) ───────

def test_cost_on_a_big_project(S, tmp_path, capsys):  # noqa: F811
    import os
    import time
    n = int(os.getenv("CG320_MEASURE") or 0)
    if not n:
        pytest.skip("measurement only: CG320_MEASURE=1500")
    rows = [HEAD] + [[f"{i // 20 + 1}.{i % 20 + 1}", f"Provide the document number {i} about the {('Alder', 'Larch', 'Fern')[i % 3]} site",
                      ("" if i % 3 == 0 else "See attached" if i % 3 == 1 else f"The answer for item {i} is written here in words."), ""]
                     for i in range(300)]
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Sheet1": rows}))
    for i in range(n):
        ref = f"{i // 20 + 1}.{i % 20 + 1}"
        S.ingest_document(f"{ref}_evidence {i}.md", f"# Evidence {i}\n\nWords about item {i}.", source=f"{ref}_evidence {i}.md")
    from canongraph import lastgood
    store = S._store()
    lastgood.drop(store)
    from canongraph.families import fold as FF
    from canongraph.tabular import service as TS
    t0 = time.perf_counter()
    FF.families(store)                     # shared with the Library, the conflicts index ...: cached by the log signature
    fam_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    TS.list_tables(store)
    tables_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    v = RL.view(S)
    cold = time.perf_counter() - t0
    t0 = time.perf_counter()
    RL.view(S)
    warm = time.perf_counter() - t0
    S.ingest_document("1.1_one more.md", "# One more\n\nWords.", source="1.1_one more.md")
    t0 = time.perf_counter()
    v2 = RL.view(S)
    again = time.perf_counter() - t0
    with capsys.disabled():
        print(f"\nCG320 families={fam_s:.3f}s list_tables={tables_s:.3f}s documents={n} requests={v['counts']['total']} cold={cold:.3f}s warm={warm:.4f}s after_new_document={again:.3f}s "
              f"received={v['counts']['received']} -> {v2['counts']['received']}")
    assert v["counts"]["total"] == 300 and v2["counts"]["received"] >= v["counts"]["received"]


def test_a_slide_deck_with_a_questions_table_is_not_a_request_list(S, tmp_path, monkeypatch):  # noqa: F811
    """Seen on a real project: a report deck's "key questions / answer" table was listed as a request list."""
    from canongraph import requestlist as R
    assert R.is_deck("Larch diligence report (v1).PPTX") and R.is_deck("Alder findings.key")
    assert not R.is_deck("Birch request list.xlsx") and not R.is_deck("Birch requests.docx") and not R.is_deck(None)
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    assert R.compute(S._store())["lists"]
    monkeypatch.setattr(R, "is_deck", lambda name: True)
    assert not R.compute(S._store())["lists"]
