"""The FICTIONAL data room the end-to-end acceptance harness imports (cg35).

    build(dest) -> truth

`tests/eval/dataroom.py` (the cg30 diligence room: seven workbooks, a deck and a board pack — every
name and number invented) EXTENDED with what a real data room also holds and what broke the owner's
imports:

  prose          a company overview (Word), a technology overview and a contract summary (Markdown)
  board packs    two more quarters as PDFs with a real text layer (ARR moves between them: a change
                 over time, not a conflict)
  versions       an exact "- Copy" of the business plan, and a "v2" of the overview with one number
                 updated (headcount) — the document-family shapes Stage B will fold
  damaged        a Word file whose zip is truncated (a corrupted Office file)
  unsupported    a CAD drawing (.dwg) — no extractor exists for it

`truth["prose_qa"]` is the gold for the prose questions (the value, and the documents that may
cite it); `truth["expected_failures"]` are the two files that must fail to import, and only them.
Everything is deterministic and invented; nothing here is drawn from a real data room.
"""
from __future__ import annotations

import io
import os
import shutil
import sys
from typing import Any, Dict

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tests.eval import dataroom  # noqa: E402

CEO = "Liora Northcote"
CFO = "Marek Ashgrove"
FOUNDED = "2011"
HQ = "Aberdeen"
CLOUD = "Stratus Cloud"
CUSTOMERS = 412
NOTICE = "90 days"
HEADCOUNT_V1, HEADCOUNT_V2 = 236, 241
ARR_Q2, ARR_Q3 = 30_400_000, 32_150_000

EXTRA = {
    "overview": "Halvard - Company Overview.docx",
    "overview_v2": "Halvard - Company Overview v2.docx",
    "tech": "Halvard - Technology Overview.md",
    "contract": "Halvard - MSA Summary - Anchor Line.md",
    "board_q2": "Halvard - Board Pack Q2 FY26.pdf",
    "board_q3": "Halvard - Board Pack Q3 FY26.pdf",
    "plan_copy": "Halvard - Business Plan Model v7 - Copy.xlsx",
    "damaged": "Halvard - Board Minutes Q1 FY26.docx",
    "unsupported": "Halvard - Office Fit-out Plan.dwg",
}


def _docx(paragraphs) -> bytes:
    import docx
    d = docx.Document()
    d.add_heading(paragraphs[0], level=1)
    for p in paragraphs[1:]:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _overview(headcount: int, version: str) -> bytes:
    return _docx([
        f"{dataroom.COMPANY} — Company Overview ({version})",
        f"{dataroom.COMPANY} was founded in {FOUNDED} and is headquartered in {HQ}. It sells "
        "maritime data products to shipping lines, port operators and insurers.",
        f"{CEO} is the Chief Executive Officer of {dataroom.COMPANY}. {CFO} is the Chief "
        "Financial Officer and joined the company in 2019.",
        f"The company serves {CUSTOMERS} customers across 31 countries. Its products are "
        "Tidewatch, PortSense, CargoLens, FleetPulse and ComplianceDesk.",
        f"Group headcount is {headcount} employees, most of them in Engineering and Data "
        "Operations.",
    ])


def _tech() -> str:
    return (f"# {dataroom.COMPANY} — Technology Overview\n\n"
            f"The Tidewatch platform is hosted on {CLOUD} in two regions, with a warm standby.\n"
            "Ingestion runs on a streaming pipeline that processes 2.1 billion AIS positions a "
            "month.\n\nThe engineering team deploys to production 14 times a week on average. "
            "PortSense and CargoLens share the same vessel registry service, supplied by "
            "Meridian Registry.\n\nSecurity: the company holds ISO 27001 certification, renewed "
            "in March 2026.\n")


def _contract() -> str:
    return (f"# Master services agreement — Anchor Line\n\n"
            f"{dataroom.COMPANY} provides Tidewatch and FleetPulse to Anchor Line under a master "
            "services agreement signed on 14 February 2024 for an initial term of three years.\n"
            f"Either party may terminate for convenience with {NOTICE} written notice.\n"
            "The agreement caps liability at twelve months of fees.\n")


def _board(quarter: str, arr: int, nrr: str) -> bytes:
    return dataroom._pdf([f"{dataroom.COMPANY} - Board pack, {quarter} FY26",
                          "KPI summary",
                          f"ARR at the end of {quarter} FY26 was ${arr:,.0f}.",
                          f"Net revenue retention for the trailing twelve months was {nrr}.",
                          "Gross margin was 66% as cloud hosting costs fell.",
                          f"{CEO} presented the product roadmap to the board."])


def build(dest: str, seed: int = 30) -> Dict[str, Any]:
    """Write the extended room into `dest`; return the truth (sheets_eval's, plus the extras)."""
    truth = dataroom.build(dest, seed=seed)
    blobs = {
        "overview": _overview(HEADCOUNT_V1, "March 2026"),
        "overview_v2": _overview(HEADCOUNT_V2, "June 2026"),
        "tech": _tech().encode(),
        "contract": _contract().encode(),
        "board_q2": _board("Q2", ARR_Q2, "106%"),
        "board_q3": _board("Q3", ARR_Q3, "107%"),
    }
    for k, b in blobs.items():
        with open(os.path.join(dest, EXTRA[k]), "wb") as fh:
            fh.write(b)
    shutil.copyfile(os.path.join(dest, dataroom.FILES["plan"]),
                    os.path.join(dest, EXTRA["plan_copy"]))
    good = _overview(HEADCOUNT_V1, "draft")
    with open(os.path.join(dest, EXTRA["damaged"]), "wb") as fh:
        fh.write(good[: len(good) // 3])                  # a zip cut off mid-stream
    with open(os.path.join(dest, EXTRA["unsupported"]), "wb") as fh:
        fh.write(b"AC1032" + bytes(range(256)) * 16)       # a DWG header and noise
    truth["extra_files"] = dict(EXTRA)
    truth["copies"] = {dataroom.FILES["plan"]: [EXTRA["plan_copy"]]}
    truth["expected_failures"] = sorted([EXTRA["damaged"], EXTRA["unsupported"]])
    ov = [EXTRA["overview"], EXTRA["overview_v2"]]
    truth["prose_qa"] = [
        {"id": "ceo", "q": f"Who is the Chief Executive Officer of {dataroom.COMPANY}?",
         "text": [CEO], "docs": ov},
        {"id": "founded", "q": f"When was {dataroom.COMPANY} founded?", "text": [FOUNDED],
         "docs": ov},
        {"id": "customers", "q": "How many customers does Halvard serve?",
         "numbers": [CUSTOMERS], "docs": ov},
        {"id": "headcount_latest", "q": "What is the group headcount in the latest company "
         "overview?", "numbers": [HEADCOUNT_V2], "docs": [EXTRA["overview_v2"]]},
        {"id": "cloud", "q": "Which cloud provider hosts the Tidewatch platform?",
         "text": [CLOUD], "docs": [EXTRA["tech"]]},
        {"id": "notice", "q": "What notice period applies to terminating the Anchor Line "
         "agreement for convenience?", "text": [NOTICE], "docs": [EXTRA["contract"]]},
        {"id": "arr_q3", "q": "What was ARR at the end of Q3 FY26?", "numbers": [ARR_Q3],
         "docs": [EXTRA["board_q3"]]},
        {"id": "nrr_q2", "q": "What net revenue retention did the Q2 FY26 board pack report?",
         "text": ["106%"], "docs": [EXTRA["board_q2"]]},
    ]
    return truth


if __name__ == "__main__":
    import json
    out = sys.argv[1] if len(sys.argv) > 1 else "acceptance-room"
    t = build(out)
    print(json.dumps({"files": sorted(os.listdir(out)), "expected_failures":
                      t["expected_failures"]}, indent=1))
