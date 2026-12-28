"""Gold for the FICTIONAL cg30 data room (tests/eval/dataroom.py), written from its truth so it can
never drift from the generated files. Every name and number is invented.

    python tests/eval/graph_gold/dataroom_gold.py <dest dir>    # writes the room + gold/<id>.yaml

Scored by scripts/eval/graph_gold.py: the room's files go in <dest>/files, the gold in <dest>/gold.
"""
from __future__ import annotations

import os
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, REPO)

from tests.eval import dataroom as D  # noqa: E402

SUBJECT = D.COMPANY


def golds(truth):
    f = truth["files"]
    units = [{"name": d, "type": "business_unit"} for d in D.DIVISIONS]
    prods = [{"name": p, "type": "product"} for p, _bu in D.PRODUCTS]
    subj = {"name": SUBJECT, "type": "organization", "aliases": ["Halvard"]}
    out = {}
    out["board"] = {
        "id": "board", "file": f["board"], "doc_type": "board_pack", "scope": "full", "subject": SUBJECT,
        "entities": [subj], "acceptable": [],
        "not_nodes": ["KPI summary", "Board pack", "Net revenue retention", "Gross margin", "ARR", "Group headcount"],
        "relations": [],
        "metrics": [
            {"subject": SUBJECT, "measure": "ARR", "period": "2026-05", "value": truth["arr_may26_total"]},
            {"subject": SUBJECT, "measure": "net revenue retention", "period": "FY26", "value": 1.08},
            {"subject": SUBJECT, "measure": "headcount", "period": "2026-06", "value": truth["headcount_total"]},
            {"subject": SUBJECT, "measure": "gross margin", "period": "FY26", "value": 0.68},
        ]}
    out["cube"] = {
        "id": "cube", "file": f["cube"], "doc_type": "arr_cube", "scope": "full", "subject": SUBJECT,
        "entities": units + prods,
        "acceptable": [SUBJECT, "EMEA", "Americas", "APAC"],
        "table_records": [{"sheet": "Cube", "header_row": 3, "column": "Customer", "type": "organization"}],
        "not_nodes": ["Customer", "Product", "Business unit", "Region", "Month", "ARR ($)", "Pivot", "Notes", "Total"],
        "relations": [{"from": p, "rel": "in_unit", "to": bu} for p, bu in D.PRODUCTS]
                     + [{"from": d, "rel": "unit_of", "to": SUBJECT} for d in D.DIVISIONS],
        "tables": [{"sheet": "Cube", "columns": ["Customer", "Product", "Business unit", "Region", "Month", "ARR ($)"]}],
        "metrics": [{"subject": p, "measure": "ARR", "period": "2026-05", "value": v}
                    for p, v in truth["arr_may26_by_product"].items()]
                   + [{"subject": bu, "measure": "ARR", "period": "2026-05", "value": v}
                      for bu, v in truth["arr_may26_by_bu"].items()]}
    out["census"] = {
        "id": "census", "file": f["census"], "doc_type": "census", "scope": "full", "subject": SUBJECT,
        "entities": [], "acceptable": [SUBJECT, "London", "Boston", "Oslo"] + list(truth["headcount_by_department"]),
        "table_records": [{"sheet": "Census", "header_row": 1, "column": "Name", "type": "person"}],
        "not_nodes": ["Employee ID", "Name", "Department", "Team", "Location", "Base salary", "Currency", "FTE", "Start date"],
        "relations": [],
        "tables": [{"sheet": "Census", "header_row": 1, "columns": ["Employee ID", "Name", "Department", "Team", "Location",
                                                                     "Base salary", "Currency", "FTE", "Start date"]}],
        "metrics": [{"subject": SUBJECT, "measure": "headcount", "period": "2026-06", "value": truth["headcount_total"]}]
                   + [{"subject": SUBJECT, "measure": f"headcount {d}", "period": "2026-06", "value": n}
                      for d, n in truth["headcount_by_department"].items()]}
    return out


def main(dest: str) -> None:
    files = os.path.join(dest, "files")
    gold = os.path.join(dest, "gold")
    os.makedirs(gold, exist_ok=True)
    truth = D.build(files)
    for gid, g in golds(truth).items():
        with open(os.path.join(gold, f"{gid}.yaml"), "w", encoding="utf-8") as fh:
            yaml.safe_dump(g, fh, sort_keys=False, allow_unicode=True, width=200)


if __name__ == "__main__":
    main(sys.argv[1])
