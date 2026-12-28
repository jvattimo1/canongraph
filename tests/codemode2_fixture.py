"""A fictional memory for the cg74 Code Mode 2 tests: three invented companies with cited figures
(FY23-FY25, actual / budget / forecast), a model workbook, banker notes, a deals CSV, one conflict
and one superseded value. No real names, by construction."""
import os

import pytest

pytest.importorskip("quickjs")

NOTE_ARDENT = ("Ardent Fabrication - management note, March 2026\n\n"
               "Ardent Fabrication reported revenue of $120.0M for FY24 and expects $150.0M in "
               "FY25. EBITDA was $24.0M in FY24. Headcount stood at 410.\n"
               "The CFO, Mara Quillon, flagged tooling capex as the main risk.")
NOTE_BRINDLE = ("Brindle Tooling - lender update, April 2026\n\n"
                "Brindle Tooling revenue was $64.0M for FY24; the FY25 budget is $70.0M (revised to $72.0M). "
                "Leverage is 3.1x. Covenant headroom is thin.")
MODEL_CORVANE = ("Corvane Dynamics - data room model extract\n\n"
                 "The model shows Corvane Dynamics revenue for FY24 of $29.5M.")
NOTE_CORVANE = ("Corvane Dynamics - diligence call notes\n\n"
                "Corvane Dynamics revenue for FY24 was $31.0M per the seller, but the data room "
                "model says $29.5M. We have not reconciled the two.")
DEALS_CSV = ("Deal,Sponsor,Stage,Size\n"
             "Project Falcon,Larkspur Partners,Passed,120\n"
             "Project Heron,Larkspur Partners,Active,80\n"
             "Project Egret,Wyndham Capital,Active,45\n"
             "Project Plover,Wyndham Capital,Passed,60\n"
             "Project Avocet,Larkspur Partners,Active,95\n")


def build(tmp_path, monkeypatch, mode="lean"):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_MCP_TOOLS", mode)
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR",
              "CG_CODEMODE_TYPES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import mirror
    S._reset_backend()
    mirror.forget_cache()
    S._register_read_tools()
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "P&L"
    ws.append(["Metric", "FY23 Actual", "FY24 Actual", "FY25 Budget"])
    ws.append(["Revenue", 100.5, 120.0, 150.0])
    ws.append(["EBITDA", 20.0, 24.0, 33.0])
    ws.append(["Headcount", 380, 410, 460])
    wb.save(tmp_path / "ardent_model.xlsx")
    (tmp_path / "deals.csv").write_text(DEALS_CSV)
    for f in ("ardent_model.xlsx", "deals.csv"):
        res = S.ingest_file(str(tmp_path / f))
        assert res.get("extracted"), (f, res)
    S.ingest_document("ardent-note.md", NOTE_ARDENT, source="ardent-note.md")
    S.ingest_document("brindle-note.md", NOTE_BRINDLE, source="brindle-note.md")
    S.ingest_document("corvane-note.md", NOTE_CORVANE, source="corvane-note.md")
    S.ingest_document("corvane-model.md", MODEL_CORVANE, source="corvane-model.md")
    ents = {}
    for name in ("Ardent Fabrication", "Brindle Tooling", "Corvane Dynamics"):
        S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": name,
                   "payload": {"properties": {"name": name}}}])
        ents[name] = S._store().query(
            "SELECT entity_id FROM entity WHERE natural_key LIKE ?", (f"%{name.lower()}%",))[0]["entity_id"]
    A, B, C = (ents[n] for n in ("Ardent Fabrication", "Brindle Tooling", "Corvane Dynamics"))
    obs(S, A, "revenue", "FY24", "actual", 120.0, "ardent-note.md", "revenue of $120.0M for FY24")
    obs(S, A, "revenue", "FY25", "forecast", 150.0, "ardent-note.md", "expects $150.0M in FY25")
    obs(S, A, "ebitda", "FY24", "actual", 24.0, "ardent-note.md", "EBITDA was $24.0M in FY24")
    obs(S, A, "revenue", "FY23", "actual", 100.5, "ardent_model.xlsx", "Revenue", cell="P&L!B2")
    obs(S, B, "revenue", "FY24", "actual", 64.0, "brindle-note.md", "revenue was $64.0M for FY24")
    obs(S, B, "revenue", "FY25", "budget", 70.0, "brindle-note.md", "FY25 budget is $70.0M")
    obs(S, C, "revenue", "FY24", "actual", 31.0, "corvane-note.md", "revenue for FY24 was $31.0M")
    # a second live source disagreeing with the first: a conflict, both rows kept
    obs(S, C, "revenue", "FY24", "actual", 29.5, "corvane-model.md", "revenue for FY24 of $29.5M")
    # a later reading of the same source replaces the earlier one (history keeps it)
    obs(S, B, "revenue", "FY25", "budget", 72.0, "brindle-note.md", "revised to $72.0M")
    return S, ents


def obs(S, subject, measure, period, basis, value, doc, anchor, cell=None):
    from canongraph.observations import service as OS
    st = S._store()
    text = st.get_document(doc)["text"]
    i = text.find(anchor)
    assert i >= 0, (doc, anchor)
    vid = st.document_versions(doc)[-1]["document_version_id"]
    src = {"doc_id": doc, "quote": anchor, "document_version_id": vid}
    if cell:
        src["cell"] = cell
    else:
        src.update(char_start=i, char_end=i + len(anchor))
        ch = st.query("SELECT chunk_id FROM document_chunk WHERE doc_id=? ORDER BY chunk_index",
                      (doc,))
        src["chunk_id"] = ch[0]["chunk_id"]
    with st.write_lock():
        OS.record_observation(st, subject, measure, period, basis, value, source=src,
                              unit="USD", scale="million", extractor="test")


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    S, ents = build(tmp_path, monkeypatch)
    S.ents = ents
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()
