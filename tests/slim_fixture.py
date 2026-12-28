"""A fictional data room for the cg60 slim-surface tests: a 3-page PDF, a 2-slide deck, a workbook,
a call transcript and two notes, in a throwaway memory with a couple of graph ties."""
import os

import pytest

pytest.importorskip("quickjs")

from tests._pdf_synth import make_pdf  # noqa: E402

VTT = ("WEBVTT\n\n"
       "00:00:05.000 --> 00:00:09.000\nAnna Ferro: Welcome to the Orvana transition call.\n\n"
       "00:00:10.000 --> 00:00:14.000\nBen Hallam: Payroll moves to Keltrin in month three.\n\n"
       "00:01:30.000 --> 00:01:36.000\nAnna Ferro: The ERP hosting fee is the open item.\n\n"
       "00:03:05.000 --> 00:03:12.000\nBen Hallam: We agreed to revisit it at the next review.\n")


def build(tmp_path, monkeypatch, mode="slim"):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "canongraph/default_topology.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_MCP_TOOLS", mode)
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import mirror
    S._reset_backend()
    mirror.forget_cache()
    S._register_read_tools()
    import openpyxl
    from pptx import Presentation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fees"
    ws.append(["Service", "Provider", "Monthly fee"])
    ws.append(["Payroll processing", "Orvana Shared Services", 42000])
    ws.append(["ERP hosting", "Keltrin Partners", 61000])
    ws2 = wb.create_sheet("Terms")
    ws2.append(["Service", "Months"])
    ws2.append(["Payroll processing", 12])
    wb.save(tmp_path / "fees.xlsx")
    prs = Presentation()
    for title, body in (("Transition overview", "Orvana hands payroll to Keltrin."),
                        ("Risks", "ERP hosting is the open item.")):
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        sl.shapes.title.text = title
        sl.placeholders[1].text = body
    prs.save(tmp_path / "deck.pptx")
    words = ["Harbor", "Aster", "Corvid"]
    pdf = make_pdf([[(f"Section {i}: {words[i - 1]} review", 18, True, 72, 720),
                     (f"Clause {i}: Orvana Shared Services supplies payroll to Keltrin Partners "
                      f"under schedule {i}, owner {words[i - 1]}.", 11, False, 72, 690)]
                    for i in (1, 2, 3)])
    (tmp_path / "register.pdf").write_bytes(pdf)
    (tmp_path / "call.vtt").write_text(VTT)
    for f in ("fees.xlsx", "deck.pptx", "register.pdf", "call.vtt"):
        res = S.ingest_file(str(tmp_path / f))
        assert res.get("extracted"), (f, res)
    S.ingest_document("note-a.md", "Orvana Shared Services is the incumbent payroll provider.\n"
                      "Keltrin Partners takes over in month three.", source="note-a.md")
    S.ingest_document("note-b.md", "Dovecrest Systems runs network operations. Revenue was 9,876,543.",
                      source="note-b.md")

    def ent(t, n, **props):
        return {"kind": "entity", "entity_type": t, "entity_key": n,
                "payload": {"properties": {"name": n, **props}}}
    S.ingest([ent("organization", "Orvana Shared Services"), ent("organization", "Keltrin Partners"),
              ent("organization", "Dovecrest Systems"), ent("project", "Project Aspen"),
              {"kind": "relationship", "payload": {"rel_key": "owned_by", "from_type": "project",
                                                   "from_key": "Project Aspen", "to_type": "organization",
                                                   "to_key": "Orvana Shared Services"}},
              {"kind": "relationship", "payload": {"rel_key": "owned_by", "from_type": "project",
                                                   "from_key": "Project Aspen", "to_type": "organization",
                                                   "to_key": "Dovecrest Systems"}}])
    return S
