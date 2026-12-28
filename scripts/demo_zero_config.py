"""Zero-config ingest, end to end (CanonGraph 2.1 Track B1).

    python scripts/demo_zero_config.py [--keep] [--no-model]

Creates a FRESH memory in a throwaway CANONGRAPH_HOME with no template (so: the universal base
ontology), generates a mixed folder of synthetic documents — Markdown, plain text, CSV, XLSX and a
PDF with a ruled table — ingests them exactly as the app does (`ingest_file`, extraction inline with
the bundled GLiNER2 model when its ONNX export is present), runs the additive auto-schema pass, and
prints:

  * the entity types the extractor used, and any types auto-schema ADDED (with their grounding);
  * the SQL tables created from the spreadsheet, the CSV and the PDF;
  * answers to three table questions, computed by SQLite, each with its cell citations.

Nothing here touches your real memories. `--keep` leaves the temp dir for inspection.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tempfile
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# ── the synthetic folder ─────────────────────────────────────────────────────────────────────

BOARD_MD = """# Harbor Freight Lines — Board update, Q2 2026

Present: Maya Okonkwo (CEO), Daniel Ferreira (CFO), Priya Venkataraman (COO) and Victor Hale
(Northbeam Ventures).

## Fleet

Our vessels such as MV Aurora Star, MV Coral Bay and MV Baltic Dawn completed 41 voyages in the
quarter. The vessel MV Aurora Star was dry-docked in Rotterdam in May. MV Coral Bay, a feeder
vessel, now runs the Lisbon–Tangier loop.

## Finance

ARR grew to $3.8M and EBITDA margin to 14%; see the Q2 financial review. Project Keel (the
Bluewater Imports acquisition) moves to LOI, and the Series B closed in April.

## Decisions

The board approved the charter of the vessel MV Northern Light for twelve months. Daniel Ferreira
will present the refinancing plan with First Harbor Bank at the September meeting.

## Actions

- Priya Venkataraman to publish the new maintenance schedule by July 15.
- Daniel Ferreira to send the Q3 budget to Northbeam Ventures.
"""

FINANCE_MD = """# Q2 2026 financial review — Harbor Freight Lines

Prepared by Daniel Ferreira (CFO) for the board and for Northbeam Ventures.

ARR reached $3.8M at the end of June, up 22% year over year. EBITDA margin improved to 14% and
gross margin held at 41%. Net revenue retention was 108%; monthly churn peaked at 4.1% in March.

## Transactions

Project Keel, the acquisition of Bluewater Imports, is in confirmatory diligence; the LOI values
it at $6.5M. The Series B, led by Northbeam Ventures, closed in April at a $40M valuation. The
refinancing of the MV Aurora Star loan with First Harbor Bank is expected to close in September.

## Risks

Customer concentration: Meridian Freight is 38% of ARR. Fuel price exposure remains the largest
margin risk for Project Keel; the Series B covenants cap net debt at 2.5x EBITDA.
"""

OPS_TXT = """Operations call — 3 July 2026
Attendees: Priya Venkataraman, Tom Albrecht (Head of Chartering), Elena Brandt (Port of Rotterdam)

Charter rates rose for vessels including MV Baltic Dawn and MV Northern Light. The vessel MV
Northern Light is a tanker based in Rotterdam and joins the fleet in August. MV Coral Bay and other
vessels will be inspected by Lloyd's Register in September.

Tom Albrecht said the Tangier terminal is congested; the vessel MV Baltic Dawn waited 30 hours.
Risk: port congestion in Tangier could delay the Q3 schedule.
"""

CUSTOMERS_CSV = """Customer,Segment,Region,ARR
Meridian Freight,Enterprise,EMEA,"$1,450,000"
Tidewater Logistics,Enterprise,NA,"$1,120,000"
Northgate Distribution,Mid-market,NA,"$640,000"
Cortland Freight,Mid-market,EMEA,"$410,000"
Bluewater Imports,SMB,EMEA,"$95,000"
Keel & Co,SMB,NA,"$72,000"
"""


def _xlsx() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Churn"
    ws.append(["Monthly churn — 2026"])
    ws.append([])
    ws.append(["Month", "Churn %", "New logos", "Lost logos"])
    for row in [("2026-01", 1.8, 4, 1), ("2026-02", 2.6, 3, 2), ("2026-03", 4.1, 5, 4),
                ("2026-04", 2.2, 6, 2), ("2026-05", 1.5, 4, 1), ("2026-06", 3.3, 2, 3)]:
        ws.append(list(row))
    fleet = wb.create_sheet("Fleet")
    fleet.append(["Vessel", "Type", "Capacity TEU", "Flag"])
    for row in [("MV Aurora Star", "Container", 4200, "Portugal"),
                ("MV Coral Bay", "Feeder", 1100, "Malta"),
                ("MV Baltic Dawn", "Container", 3600, "Netherlands"),
                ("MV Northern Light", "Tanker", 0, "Norway")]:
        fleet.append(list(row))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pdf() -> bytes:
    from tests._pdf_synth import make_pdf
    lines = [("Fleet utilization report - H1 2026", 16, True, 72, 740),
             ("Prepared by Ashgrove Maritime Advisors for Harbor Freight Lines.", 10, False, 72, 718),
             ("Utilization improved for vessels such as MV Aurora Star and MV Baltic Dawn, while",
              10, False, 72, 700),
             ("the vessel MV Coral Bay lost eleven days to repairs in Tangier.", 10, False, 72, 686)]
    y = 656
    rows = [("Vessel", "Q1 TEU", "Q2 TEU"), ("MV Aurora Star", "12,400", "13,100"),
            ("MV Coral Bay", "9,800", "8,750"), ("MV Baltic Dawn", "11,050", "11,900"),
            ("MV Northern Light", "0", "2,300")]
    for i, r in enumerate(rows):
        for x, c in zip((72, 280, 400), r):
            lines.append((c, 10, i == 0, x, y))
        y -= 16
    lines.append(("MV Northern Light, a tanker, entered service in June after its charter.", 10,
                  False, 72, y - 12))
    return make_pdf([lines])


def write_folder(d: str) -> list:
    files = {"board-update.md": BOARD_MD, "q2-financials.md": FINANCE_MD, "ops-call.txt": OPS_TXT,
             "customers.csv": CUSTOMERS_CSV}
    for name, text in files.items():
        with open(os.path.join(d, name), "w") as fh:
            fh.write(text)
    with open(os.path.join(d, "metrics.xlsx"), "wb") as fh:
        fh.write(_xlsx())
    with open(os.path.join(d, "fleet-report.pdf"), "wb") as fh:
        fh.write(_pdf())
    return sorted(os.path.join(d, f) for f in os.listdir(d))


QUESTIONS = ["total ARR by segment", "which month had the highest churn",
             "which vessel had the highest Q2 TEU"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--no-model", action="store_true", help="skip GLiNER2 (tables still work)")
    a = ap.parse_args()
    work = tempfile.mkdtemp(prefix="cg-zero-config-")
    folder = os.path.join(work, "drop")
    os.makedirs(folder)
    os.environ.update({"CANONGRAPH_HOME": os.path.join(work, "home"), "CG_INGEST_ROOTS": work,
                       "CG_EXTRACTION_MODE": "inline", "CG_SPOTTER_BACKEND": "onnx"})
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_DEFAULT_TEMPLATE", "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        os.environ.pop(v, None)
    from canongraph import gliner_onnx
    use_model = not a.no_model and gliner_onnx.files_present()
    os.environ["CG_SPOTTER"] = "on" if use_model else "off"

    import canongraph.server as S
    from canongraph.profile import set_active_profile
    from canongraph.tabular import service as T
    S._reset_backend()
    made = S.create_profile("zero-config")          # no template: the zero-config default
    set_active_profile("zero-config")
    S._reset_backend()
    print(f"memory: zero-config  (topology: {made['topology']}, created with no configuration)")
    print(f"extraction model: {'GLiNER2 (ONNX)' if use_model else 'off'}\n")

    paths = write_folder(folder)
    print(f"ingesting {len(paths)} files from {folder}")
    for p in paths:
        out = S.ingest_file(p)
        tabs = (out.get("tables") or {}).get("created") or []
        sp = out.get("spotted") or {}
        print(f"  · {os.path.basename(p):<20} parser={out.get('parser'):<11} "
              f"chunks={out.get('chunks_indexed', 0):<3} proposals={sp.get('proposals', 0):<3} "
              f"tables={len(tabs)}")

    base_types = {e.key for e in S._topo().entities}
    auto = S._auto_schema_pass(force=True) if use_model else None
    S._reset_backend()
    topo = S._topo()
    added = [e.key for e in topo.entities if e.key not in base_types]

    st = S._store()
    used = Counter()
    for r in st.proposals(status=None, origin="document_extraction", limit=5000):
        ch = r.get("change")
        ch = json.loads(ch) if isinstance(ch, str) else (ch or {})
        if ch.get("kind") == "entity":
            used[ch.get("entity_type")] += 1
    print("\n── types ─────────────────────────────────────────────────────────────")
    print(f"  base ontology: {topo.vertical} core ({len(base_types)} types)")
    print("  used by extraction: " + (", ".join(f"{k} ×{n}" for k, n in used.most_common())
                                       or "(extraction off)"))
    if auto:
        for n, e in ((auto.get("packs") or {}).get("plan") or {}).get("packs", {}).items():
            if e.get("detected") or e.get("decision") == "activate":
                g = e.get("grounding") or {}
                spans = {k: v["spans"] for k, v in (g.get("types") or {}).items() if v["spans"]}
                print(f"  pack {n!r}: {e.get('decision')} — signal in {len(e['signal_docs'])} doc(s)"
                      + (f"; GLiNER2 spans {spans}" if spans else ""))
        for c in auto.get("candidates") or []:
            print(f"  candidate {c['type']!r}: {c['status']} — mined {c['mined_spans']} span(s) in "
                  f"{c['mined_documents']} doc(s); GLiNER2 "
                  f"{c['grounding'].get('gliner2_spans', '-')} span(s) in "
                  f"{c['grounding'].get('gliner2_documents', '-')} doc(s)"
                  + (f" — {c['reason']}" if c.get("reason") else ""))
    from canongraph import packs as _packs
    active = [n for n, v in _packs.status(topo).items() if v == "active"]
    print("  packs active: " + (", ".join(active) or "(none)"))
    print("  ADDED by auto-schema: " + (", ".join(added) or "(none)"))
    for e in topo.entities:
        if e.key in added:
            print(f"    {e.key}: {e.description}")

    print("\n── tables ────────────────────────────────────────────────────────────")
    for t in T.list_tables(st):
        cols = ", ".join(f"{c['name']}:{c['type']}{'(' + c['unit'] + ')' if c.get('unit') else ''}"
                         for c in t["columns"])
        where = f"sheet {t['sheet']}" if t.get("sheet") else (f"page {t['page']}" if t.get("page") else "")
        print(f"  {t['sql_name']:<34} {t['row_count']:>3} rows  from {t['doc_id']} {where}")
        print(f"      {cols}")

    print("\n── table questions (computed by SQLite, cited to cells) ──────────────")
    for q in QUESTIONS:
        r = T.answer_question(st, q, allow_model=False)
        print(f"\nQ: {q}")
        if r is None:
            print("   (no table answer)")
            continue
        print(f"A: {r['answer']}")
        print(f"   SQL: {r['sql']}")
        for row in r["rows"][:3]:
            cites = "; ".join(f"{c['doc_id']} {c['cell']} = {c['raw']!r}"
                              + (f" [chars {c['char_start']}–{c['char_end']}]"
                                 if c.get("char_start") is not None else "")
                              for c in row["citations"][:4])
            more = row["cited_cells"] - min(4, len(row["citations"]))
            print(f"   {row['values']}  ←  {cites}" + (f"  (+{more} more cells)" if more > 0 else ""))
    S._reset_backend()
    if a.keep:
        print(f"\n(kept: {work})")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
