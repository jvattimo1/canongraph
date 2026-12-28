"""cg316: the search check (canongraph/recallcheck.py). Invented plants and trees only."""
import json
import os

import pytest
from starlette.testclient import TestClient

pytest.importorskip("openpyxl")

from canongraph import recallcheck as RC  # noqa: E402


def _book(path, sheet, header, rows):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for r in rows:
        ws.append(list(r))
    wb.save(path)


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "canongraph/default_topology.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    S._register_read_tools()
    _book(tmp_path / "nursery.xlsx", "Stock",
          ["Plant", "Pots in stock", "Unit price"],
          [("Maple sapling", 1240, 18.5), ("Birch whip", 2310, 7.25), ("Alder cutting", 875, 4.1),
           ("Willow stake", 4400, 2.2), ("Rowan seedling", 1530, 6.4), ("12", 9999, 9.9),
           ("Elder bush", 3120, 11.0), ("Elder bush", 3121, 11.5)])
    _book(tmp_path / "orchard.xlsx", "Trees",
          ["Tree", "Count", "Age"],
          [("Apple standard", 5120, 31), ("Pear espalier", 3340, 22), ("Plum dwarf", 2780, 15)])
    for f in ("nursery.xlsx", "orchard.xlsx"):
        assert S.ingest_file(str(tmp_path / f)).get("extracted")
    import docx
    d = docx.Document()
    d.add_heading("Planting guide", 1)
    for head, body in (("Choosing a sheltered planting site", "Pick ground that drains well."),
                       ("Table of contents", "Nothing here."),
                       ("Spacing between young saplings", "Leave three metres between saplings."),
                       ("Appendix", "Notes."),
                       ("Watering", "Short heading.")):
        d.add_heading(head, 2)
        d.add_paragraph(body)
    d.save(tmp_path / "planting-guide.docx")
    assert S.ingest_file(str(tmp_path / "planting-guide.docx")).get("extracted")
    yield S
    S._reset_backend()


def _probes(S):
    st = S._store()
    return RC.choose(st, S._active_name(), RC.fingerprint(st))


def _oracle(probes, hide=()):
    by_q = {}
    for p in probes:
        by_q.setdefault(p["query"], []).append(p)

    def ask(q):
        ps, rows = [], []
        for p in by_q.get(q, []):
            if p["doc_id"] in hide:
                continue
            if p["kind"] == "heading":
                ps.append({"doc_id": p["doc_id"], "text": "x"})
            else:
                rows.append({"doc_id": p["doc_id"], "table": p["table"], "row": p["row"]})
        return ps, rows, set()
    return ask


def test_the_choice_is_deterministic_and_spread(S):
    a, b = _probes(S), _probes(S)
    assert a and [(p["query"], p["locator"]) for p in a] == [(p["query"], p["locator"]) for p in b]
    assert max(sum(1 for p in a if p["doc_id"] == d) for d in {p["doc_id"] for p in a}) <= RC.PER_DOC
    assert len({p["doc_id"] for p in a}) == 3
    assert RC._seed("one", "f") != RC._seed("two", "f")


def test_skipped_probes_are_never_asked(S):
    qs = " | ".join(p["query"] for p in _probes(S))
    assert "Elder bush" not in qs            # a label twice in the document
    assert not any(p["query"].startswith("12 ") for p in _probes(S))   # a bare number
    assert "Table of contents" not in qs and "Appendix" not in qs
    heads = [p["query"] for p in _probes(S) if p["kind"] == "heading"]
    assert heads and all(len(h.split()) >= 3 for h in heads)
    assert "Watering" not in heads
    assert all("1240" not in p["query"] and "5120" not in p["query"] for p in _probes(S))


def test_everything_found(S):
    probes = _probes(S)
    r = RC.check(S, search=_oracle(probes))
    assert r["probes"] == len(probes) and r["found"] == r["probes"] and r["pct"] == 100.0
    assert r["missed"] == [] and not r["partial"]
    assert RC.is_warning(r) is False and RC.line(r).startswith("Search check: found")


def test_an_unsearchable_table_drops_the_score_and_names_the_document(S):
    probes = _probes(S)
    r = RC.check(S, search=_oracle(probes, hide=("orchard.xlsx",)))
    bad = sum(1 for p in probes if p["doc_id"] == "orchard.xlsx")
    assert bad and r["found"] == r["probes"] - bad
    assert {m["doc_id"] for m in r["missed"]} == {"orchard.xlsx"}
    d = {x["doc_id"]: x for x in r["by_document"]}["orchard.xlsx"]
    assert d["found"] == 0 and d["probes"] == bad
    assert r["by_kind"]["cell"]["probes"] + r["by_kind"]["heading"]["probes"] == r["probes"]
    assert RC.worst_documents(r)[0] == "orchard.xlsx"


def test_the_stored_file_holds_no_query_and_no_value(S, tmp_path):
    probes = _probes(S)
    RC.run(S, search=_oracle(probes, hide=("orchard.xlsx",)))
    path = os.path.join(str(tmp_path / "data"), "derived", "recall_check.json")
    text = open(path, encoding="utf-8").read()
    for p in probes:
        assert p["query"] not in text
    for v in ("1240", "5120", "Maple", "sapling", "Apple", "Pear espalier", "Pots in stock"):
        assert v not in text
    assert json.loads(text)["view"]["probes"] == len(probes)
    assert RC.stored(S)["fingerprint"] == RC.fingerprint(S._store())


def test_partial_on_timeout(S):
    probes = _probes(S)
    t = [0.0]

    def clock():
        t[0] += 10.0
        return t[0]
    r = RC.check(S, search=_oracle(probes), budget_s=35.0, clock=clock)
    assert r["partial"] is True and 0 < r["probes"] < len(probes)
    assert "partial" in RC.line(r)


def test_an_empty_project_has_nothing_to_check(S, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "empty"))
    S._reset_backend()
    r = RC.check(S, search=lambda q: ([], [], set()))
    assert r["probes"] == 0 and r["pct"] is None and r["missed"] == []


def test_the_real_search_runs_end_to_end(S):
    r = RC.run(S)
    assert r["probes"] > 0 and 0 <= r["found"] <= r["probes"]
    assert RC.status(S)["stale"] is False


def test_not_started_during_a_recording_or_when_not_quiet(S, monkeypatch):
    monkeypatch.setattr(RC, "_busy", lambda: None)
    assert RC.due(S, now=1000.0) is False            # first look: the log has just been seen
    assert RC.due(S, now=1000.0 + RC.QUIET_S - 1) is False
    assert RC.due(S, now=1000.0 + RC.QUIET_S + 1) is True
    monkeypatch.setattr(RC, "_busy", lambda: "recording")
    assert RC.due(S, now=1000.0 + RC.QUIET_S + 2) is False
    monkeypatch.undo()
    monkeypatch.setattr(RC, "_busy", RC._busy)
    from canongraph.calls import recording
    monkeypatch.setattr(recording, "call_in_progress", lambda now=None: True)
    assert RC._busy() == "recording"


def test_a_stored_matching_fingerprint_is_not_due(S, monkeypatch):
    monkeypatch.setattr(RC, "_busy", lambda: None)
    RC.run(S, search=_oracle(_probes(S)))
    RC.due(S, now=1000.0)
    assert RC.due(S, now=1000.0 + RC.QUIET_S + 1) is False


def test_the_summary_line_and_the_session_line(S):
    r = {"probes": 60, "found": 56, "by_document": []}
    assert RC.line(r) == "Search check: found 56 of 60 facts it looked for (93%)"
    probes = _probes(S)
    RC.run(S, search=_oracle(probes, hide=("orchard.xlsx", "nursery.xlsx")))
    s = RC.session_line(S)
    assert s and "hard to find" in s and "orchard.xlsx" in s
    RC.run(S, search=_oracle(probes))
    s = RC.session_line(S)
    assert s.startswith("Search check: found") and "hard to find" not in s
    from canongraph.ledger import surface
    assert s in surface.read_ledger()


def test_manage_action_is_listed_and_reads_and_runs(S):
    from canongraph import slim
    assert "recall_check" in slim.manage("help")
    out = json.loads(slim.manage("recall_check"))
    assert out["result"] is None and out["note"] == RC.NOTE
    out = json.loads(slim.manage("recall_check", {"run": True}))
    assert out["result"]["probes"] > 0 and out["line"].startswith("Search check")


def test_rest_routes(S, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    h = {"Authorization": "Bearer secret"}
    c = TestClient(S.build_http_app())
    assert c.get("/api/v1/recall_check").status_code == 401
    r = c.get("/api/v1/recall_check", headers=h)
    assert r.status_code == 200 and r.json()["result"] is None
    r = c.post("/api/v1/recall_check", headers=h, json={})
    assert r.status_code == 200 and "started" in r.json()
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/api/v1/recall_check", headers=h, json={}).status_code == 403
    assert c.get("/api/v1/recall_check", headers=h).status_code == 200


def test_the_engine_starts_the_search_check_scheduler():
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("canongraph", "server.py").read_text()
    assert "_recallcheck.watch(sys.modules[__name__])" in src
