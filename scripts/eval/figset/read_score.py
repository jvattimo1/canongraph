"""Reader score: how much of each planted table survives the PDF reader, cell by cell.

    python scripts/eval/figset/read_score.py --root DIR --split dev [--json out.json]

No memory is built and nothing is written. For each gold cell it asks three questions of the
reader's output, from weakest to strongest:

  in_text    the number appears in the document's text at all
  in_table   the number sits in a detected table, in a row whose first cell is the right label
  right_col  ...and under the right period's column
  unit_ok    ...and the table carries its scale (caption or header says thousands / millions)

Prose cells are scored for in_text only, because they have no table to be in.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("CG_SCORE_REPO") or os.path.dirname(os.path.dirname(HERE)))


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().casefold()


def digits(s) -> str:
    """The number in a cell, ignoring a footnote mark after it."""
    return re.sub(r"[^\d.]", "", re.sub(r"\(\d{1,2}\)$|\*+$", "", str(s or "").strip()))


def table_cells(t):
    header = t.get("header") or []
    for row in t.get("rows") or []:
        yield header, row


SCALE = re.compile(r"\b(thousands?|millions?|\$000s?|\$m|\$k|000s)\b|\$000|\$m\b", re.I)


def has_unit(t) -> bool:
    return bool(SCALE.search(" ".join(str(x) for x in [t.get("caption"), t.get("title")] + list(t.get("header") or []))))


def score_cell(c, doc):
    r = {"in_text": False, "in_table": False, "right_col": False, "unit_ok": False}
    r["in_text"] = c["shown"] in doc.text
    if c["prose"]:
        return r
    lab, per = norm(c["label"]), norm(c["period_label"])
    if c["style"] == "entity_rows":      # rows are companies, so the column names the measure
        per = {"revenue": "revenue", "adj_ebitda": "adj. ebitda"}[c["metric"]]
    for t in doc.tables or []:
        h = [norm(x) for x in (t.get("header") or [])]
        for row in t.get("rows") or []:
            if not row or lab not in norm(row[0]):
                continue
            hits = [i for i, v in enumerate(row) if digits(v) == digits(c["shown"]) and digits(v)]
            if not hits:
                continue
            r["in_table"] = True
            if any(i < len(h) and per in h[i] for i in hits):
                r["right_col"] = True
                needs = c["unit"] == "usd"
                r["unit_ok"] = has_unit(t) if needs else True
    return r


def rollup(rows, key):
    out = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        k = r[key] if key else "ALL"
        out[k]["n"] += 1
        for f in ("in_text", "in_table", "right_col", "unit_ok"):
            out[k][f] += r[f]
    return {k: dict(v) for k, v in sorted(out.items(), key=lambda kv: str(kv[0]))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--split", required=True, choices=["dev", "heldout", "exam2", "exam3"])
    ap.add_argument("--json")
    a = ap.parse_args()
    from canongraph.extract.pdf import extract_pdf
    rows = []
    tables = 0
    for gold_path in sorted(glob.glob(os.path.join(a.root, a.split, "*", "gold.json"))):
        gold = json.load(open(gold_path, encoding="utf-8"))
        docs = {}
        for p in glob.glob(os.path.join(os.path.dirname(gold_path), "docs", "*.pdf")):
            docs[os.path.basename(p)] = extract_pdf(open(p, "rb").read(), os.path.basename(p))
            tables += len(docs[os.path.basename(p)].tables or [])
        for c in gold["cells"]:
            rows.append({**c, "world": gold["world"], **score_cell(c, docs[c["file"]])})
    tab = [r for r in rows if not r["prose"]]
    res = {"tables_found": tables, "all": rollup(rows, None), "table_cells": rollup(tab, None),
           "by_style": rollup(tab, "style"), "by_unit_at": rollup([r for r in tab if r["unit"] == "usd"], "unit_at")}
    print(json.dumps(res, indent=1))
    if a.json:
        json.dump({"summary": res, "rows": rows}, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
