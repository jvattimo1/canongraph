"""The diligence Q&A evaluation over a FICTIONAL data room (CG 3.0, cg30/sheets).

    python -m tests.eval.sheets_eval [--json out.json] [--keep DIR]

Builds the data room (tests/eval/dataroom.py — every name and number invented), ingests it into a
THROWAWAY memory (a temp CANONGRAPH_HOME; never ~/.canongraph), and asks 20 questions the way an
agent would, through the MCP tool functions only:

  1. `tables(op="list", query=<the question>)` and take the TOP hit — discovery is scored, not
     assumed: a wrong top table fails the question;
  2. read the hit's column labels and call `tables(op="aggregate" | "read")` with them;
  3. (one prose question) `search(<question>)`.

Each question is scored on three things, all required for a pass:
  * found     — the top table is in the right document and sheet;
  * correct   — the numbers equal the gold answer (computed by the generator, not by CanonGraph);
  * cited     — every result row cites cell ranges in the right document and sheet, and for a sum
                the CITED cells, re-read from the workbook with openpyxl, add up to the reported
                value (so a citation is checked against the file, not against CanonGraph).

It also reports the ONE-SHOT path: does `search(<question>)` surface the right table in
`table_hits`, and does its deterministic `table_result` get the numbers right.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tests.eval import dataroom  # noqa: E402

TOL = 0.005


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= max(0.01, abs(float(b)) * 1e-6)
    return str(a).strip().casefold() == str(b).strip().casefold()


def _dict_close(got: Dict[str, Any], want: Dict[str, Any]) -> bool:
    if set(map(str, got)) != set(map(str, want)):
        return False
    return all(_close(got[k], want[k]) for k in want)


class Agent:
    """What an agent can do: call the MCP tool functions. Nothing else."""

    def __init__(self, S):
        self.S = S
        self.calls: List[Tuple[str, Dict]] = []

    def tables(self, **kw) -> Dict:
        self.calls.append(("tables", kw))
        return self.S.tables(**kw)

    def search(self, q: str, k: int = 5) -> Dict:
        self.calls.append(("search", {"query": q}))
        return self.S.search(q, k)

    def top(self, question: str) -> Optional[Dict]:
        hits = self.tables(op="list", query=question, limit=5).get("tables") or []
        return hits[0] if hits else None


# ── the questions ───────────────────────────────────────────────────────────────────────────
# Each plan returns (answer, result) where `answer` is compared with the gold and `result` is the
# tool output whose citations are checked. `metric` names the label of the column a sum cites.

def _latest(a: Agent, t: Dict, col: str) -> Any:
    r = a.tables(op="aggregate", table=t["table"], metrics=[{"fn": "max", "column": col}])
    return r["rows"][0]["values"][0]


def _grouped(res: Dict, nkeys: int = 1) -> Dict[str, Any]:
    out = {}
    for row in res.get("rows") or []:
        v = row["values"]
        key = "|".join(str(x) for x in v[:nkeys])
        out[key] = v[nkeys]
    return out


def q_arr_by_product(a, t):
    m = _latest(a, t, "Month")
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:ARR"], group_by="Product",
                 where={"Month": m})
    return _grouped(r), r


def _pivot_month(t):
    """In the pivot, the latest month is the right-most date column."""
    dates = [c for c in t["columns"] if c["label"][:4].isdigit()]
    return dates[-1]["label"] if dates else None


def q_arr_by_product_pivot(a, t):
    m = _pivot_month(t)
    r = a.tables(op="read", table=t["table"], columns=["Product", m])
    return {row["values"][1]: row["values"][2] for row in r["rows"]}, r


def q_arr_total_pivot(a, t):
    m = _pivot_month(t)
    r = a.tables(op="aggregate", table=t["table"], metrics=[f"sum:{m}"])
    return r["rows"][0]["values"][0], r


def q_arr_total(a, t):
    m = _latest(a, t, "Month")
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:ARR"], where={"Month": m})
    return r["rows"][0]["values"][0], r


def q_arr_by_bu(a, t):
    m = _latest(a, t, "Month")
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:ARR"],
                 group_by="Business unit", where={"Month": m})
    return _grouped(r), r


def q_top_customer(a, t):
    m = _latest(a, t, "Month")
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:ARR"], group_by="Customer",
                 where={"Month": m}, limit=1)
    v = r["rows"][0]["values"]
    return (v[0], v[1]), r


def q_committed(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:Annual saving"],
                 where={"Status": "Committed"})
    return r["rows"][0]["values"][0], r


def q_by_phase(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:Annual saving"],
                 group_by="Phase")
    return _grouped(r), r


def q_pending(a, t):
    r = a.tables(op="read", table=t["table"], columns=["ID", "Action"],
                 where={"Status": "Pending"}, include_totals=False)
    return sorted(row["values"][1] for row in r["rows"]), r


def q_hc_reduction(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:Headcount reduction"])
    return r["rows"][0]["values"][0], r


def q_hc_by_dept(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["count"], group_by="Department")
    return _grouped(r), r


def q_payroll(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:Base salary"],
                 group_by=["Department", "Currency"])
    return _grouped(r, 2), r


def q_contractors(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["count"], group_by="Department",
                 where={"Status": "Active"})
    return _grouped(r), r


def q_top_suppliers(a, t):
    r = a.tables(op="read", table=t["table"], columns=["Supplier", "Annual cost"],
                 order_by="-Annual cost", limit=3)
    return [row["values"][1] for row in r["rows"]], r


def q_data_total(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:Annual cost"])
    return r["rows"][0]["values"][0], r


def q_opex_by_fn(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:FY26 Actual"],
                 group_by="Section")
    return _grouped(r), r


def q_opex_total(a, t):
    r = a.tables(op="aggregate", table=t["table"], metrics=["sum:FY26 Actual"])
    return r["rows"][0]["values"][0], r


def q_rd(a, t):
    r = a.tables(op="read", table=t["table"], columns=["Product", "R&D cost"],
                 include_totals=False)
    return {row["values"][1]: row["values"][2] for row in r["rows"]}, r


def q_rev_by_product(a, t):
    r = a.tables(op="read", table=t["table"], columns=["Product", "FY26"], include_totals=False)
    return {row["values"][1]: row["values"][2] for row in r["rows"]}, r


def q_base_growth(a, t):
    r = a.tables(op="read", table=t["table"], columns=["Scenario", "Revenue growth"],
                 where={"Scenario": "Base"})
    return r["rows"][0]["values"][2], r


def q_rev_by_division(a, t):
    # the P&L's line-item column has no heading: the agent reads the column list, finds the label
    # column next to the division sections, and filters it to "Revenue"
    label = next(c["label"] for c in t["columns"] if c["type"] == "TEXT"
                 and c["label"] not in ("Section",) and c["label"] != t["columns"][0]["label"])
    r = a.tables(op="read", table=t["table"], columns=["Section", "FY26 Total"],
                 where={label: "Revenue"})
    return {row["values"][1]: row["values"][2] for row in r["rows"]}, r


def q_nrr(a, _t):
    r = a.search("What net revenue retention did the board pack report?")
    p = (r.get("passages") or [{}])[0]
    return ("108%" in (p.get("text") or "")), r


QUESTIONS: List[Dict[str, Any]] = [
    {"id": "arr_by_product", "q": "What was ARR by product in May 2026?", "file": "cube",
     "sheet": "Cube", "plan": q_arr_by_product, "gold": lambda T: T["arr_may26_by_product"],
     "metric": "ARR ($)",
     # the pivot on the next tab answers it too: an agent may rightly pick either
     "alt": {"sheet": "Pivot", "plan": q_arr_by_product_pivot, "metric": "2026-05-31"}},
    {"id": "arr_total", "q": "What was total ARR at the end of May 2026?", "file": "cube",
     "sheet": "Cube", "plan": q_arr_total, "gold": lambda T: T["arr_may26_total"],
     "metric": "ARR ($)",
     "alt": {"sheet": "Pivot", "plan": q_arr_total_pivot, "metric": "2026-05-31"}},
    {"id": "arr_by_bu", "q": "ARR by business unit for May 2026", "file": "cube",
     "sheet": "Cube", "plan": q_arr_by_bu, "gold": lambda T: T["arr_may26_by_bu"],
     "metric": "ARR ($)"},
    {"id": "top_customer", "q": "Which customer has the largest ARR?", "file": "cube",
     "sheet": "Cube", "plan": q_top_customer,
     "gold": lambda T: tuple(T["arr_may26_top_customer"]), "metric": "ARR ($)"},
    {"id": "committed_savings", "q": "What is the total committed annual saving in the cost "
     "savings plan?", "file": "plan", "sheet": "COST SAVINGS", "plan": q_committed,
     "gold": lambda T: sum(s["annual"] for s in T["savings"] if s["status"] == "Committed"),
     "metric": "Annual saving ($)"},
    {"id": "savings_by_phase", "q": "Cost savings by phase", "file": "plan",
     "sheet": "COST SAVINGS", "plan": q_by_phase,
     "gold": lambda T: _sum_by(T["savings"], "phase", "annual"), "metric": "Annual saving ($)"},
    {"id": "pending_actions", "q": "Which cost savings actions are pending?", "file": "plan",
     "sheet": "COST SAVINGS", "plan": q_pending,
     "gold": lambda T: sorted(s["id"] for s in T["savings"] if s["status"] == "Pending")},
    {"id": "hc_reduction", "q": "Total headcount reduction in the cost savings programme",
     "file": "plan", "sheet": "COST SAVINGS", "plan": q_hc_reduction,
     "gold": lambda T: sum(s["headcount"] for s in T["savings"]),
     "metric": "Headcount reduction"},
    {"id": "hc_by_dept", "q": "Headcount by department from the employee census",
     "file": "census", "sheet": "Census", "plan": q_hc_by_dept,
     "gold": lambda T: T["headcount_by_department"]},
    {"id": "payroll_by_dept", "q": "Base payroll by department and currency", "file": "census",
     "sheet": "Census", "plan": q_payroll,
     "gold": lambda T: T["payroll_by_department_currency"], "metric": "Base salary"},
    {"id": "active_contractors", "q": "How many active contractors does each department have?",
     "file": "contractors", "sheet": "Contractors", "plan": q_contractors,
     "gold": lambda T: T["active_contractors_by_department"]},
    {"id": "top_data_suppliers", "q": "Who are the largest data cost suppliers by annual cost?",
     "file": "deck", "sheet": None, "plan": q_top_suppliers,
     "gold": lambda T: [s for s, _c in sorted(T["data_costs"].items(),
                                               key=lambda x: -x[1])[:3]]},
    {"id": "data_costs_total", "q": "Total annual data costs across suppliers", "file": "deck",
     "sheet": None, "plan": q_data_total, "gold": lambda T: sum(T["data_costs"].values())},
    {"id": "opex_by_function", "q": "Operating expenses by function, FY26 actual",
     "file": "mgmt", "sheet": "OPEX", "plan": q_opex_by_fn,
     "gold": lambda T: T["opex_by_function_actual"], "metric": "FY26 Actual"},
    {"id": "opex_total", "q": "Total operating expenses FY26 actual", "file": "mgmt",
     "sheet": "OPEX", "plan": q_opex_total, "gold": lambda T: T["opex_total_actual"],
     "metric": "FY26 Actual"},
    {"id": "rd_by_product", "q": "R&D allocation by product", "file": "mgmt",
     "sheet": "Revenue by Product", "plan": q_rd, "gold": lambda T: T["rd_by_product"]},
    {"id": "revenue_by_product", "q": "FY26 revenue by product", "file": "mgmt",
     "sheet": "Revenue by Product", "plan": q_rev_by_product,
     "gold": lambda T: T["fy26_revenue_by_product"]},
    {"id": "base_case_growth", "q": "What revenue growth does the base case scenario assume?",
     "file": "plan", "sheet": "Scenario Inputs", "plan": q_base_growth,
     "gold": lambda T: T["base_revenue_growth_pct"]},
    {"id": "revenue_by_division", "q": "FY26 revenue by division from the P&L",
     "file": "mgmt", "sheet": "P&L by Division", "plan": q_rev_by_division,
     "gold": lambda T: T["fy26_revenue_by_division"]},
    {"id": "board_nrr", "q": "What net revenue retention did the board pack report?",
     "file": "board", "sheet": None, "plan": q_nrr, "gold": lambda T: True, "prose": True},
]


def _sum_by(items, key, val):
    out: Dict[str, float] = {}
    for s in items:
        out[s[key]] = out.get(s[key], 0) + s[val]
    return out


# ── scoring ─────────────────────────────────────────────────────────────────────────────────

def _matches(got, want) -> bool:
    if isinstance(want, dict):
        return isinstance(got, dict) and _dict_close({str(k): v for k, v in got.items()},
                                                     {str(k): v for k, v in want.items()})
    if isinstance(want, (list, tuple)):
        return isinstance(got, (list, tuple)) and len(got) == len(want) and all(
            _close(g, w) for g, w in zip(got, want))
    return _close(got, want)


def _cells_sum(path: str, sheet: str, ranges: List[str], letter: str) -> Optional[float]:
    """Re-read the cited cells of one column letter from the workbook FILE and add them up."""
    import openpyxl
    from openpyxl.utils.cell import range_boundaries
    from canongraph.extract.workbook import strip_defined_names
    # the broken-names workbook needs the same in-memory repair to open (cell values untouched)
    with open(path, "rb") as fh:
        wb = openpyxl.load_workbook(io.BytesIO(strip_defined_names(fh.read())), data_only=True)
    ws = wb[sheet]
    total = 0.0
    seen = 0
    for rg in ranges:
        sh, _, ref = rg.rpartition("!")
        if sh and sh != sheet:
            return None
        c0, r0, c1, r1 = range_boundaries(ref)
        from openpyxl.utils import get_column_letter
        if get_column_letter(c0) != letter:
            continue
        for r in range(r0, r1 + 1):
            v = ws.cell(row=r, column=c0).value
            if isinstance(v, (int, float)):
                total += float(v)
                seen += 1
    return total if seen else None


def _check_citations(res: Dict, item: Dict, truth: Dict, room: str) -> Tuple[bool, str]:
    fname = truth["files"][item["file"]]
    srcs = res.get("sources") or []
    if not srcs:
        return False, "no sources"
    if any(s.get("doc_id") != fname for s in srcs):
        return False, "wrong document"
    if item.get("sheet") and any(s.get("sheet") != item["sheet"] for s in srcs):
        return False, "wrong sheet"
    rows = res.get("rows") or []
    if not rows or not all(r.get("cells") or r.get("citations") for r in rows):
        return False, "a result row has no cell citation"
    metric = item.get("metric")
    if metric and item.get("sheet") and fname.endswith((".xlsx", ".xlsm")):
        tcols = (res.get("table") or {}).get("columns") or []
        col = next((c["name"] for c in tcols if c.get("label") == metric), None)
        letter = None
        for r in rows:
            for c in r.get("citations") or []:
                if c.get("column") == col and c.get("src_col"):
                    letter = c["src_col"]
                    break
            if letter:
                break
        if letter is None:
            return False, "no citation of the metric column"
        idx = (res.get("columns") or []).index(next(x for x in res["columns"]
                                                   if x.startswith(("sum_", "count_", "avg_",
                                                                    "max_", "min_")) or x == col))
        for r in rows:
            s = _cells_sum(os.path.join(room, fname), item["sheet"], r.get("cells") or [],
                           letter)
            if s is None or not _close(s, r["values"][idx]):
                return False, f"cited cells add up to {s}, result says {r['values'][idx]}"
    return True, "ok"


def _one_shot(S, item: Dict, truth: Dict) -> Dict[str, Any]:
    r = S.search(item["q"], 5)
    hits = r.get("table_hits") or []
    fname = truth["files"][item["file"]]
    top = hits[0] if hits else None
    sheets = {item.get("sheet"), (item.get("alt") or {}).get("sheet")} - {None}
    surfaced = bool(top and top.get("doc_id") == fname and
                    (not sheets or top.get("sheet") in sheets))
    return {"table_surfaced": surfaced, "table_result": bool(r.get("table_result"))}


def run(keep: Optional[str] = None) -> Dict[str, Any]:
    tmp = keep or tempfile.mkdtemp(prefix="cg-sheets-eval-")
    room = os.path.join(tmp, "room")
    truth = dataroom.build(room)
    env = {"CANONGRAPH_HOME": os.path.join(tmp, "home"), "CG_BACKEND": "embedded",
           "CG_DATA_DIR": os.path.join(tmp, "data"), "CG_TOPOLOGY": "topologies/universal.yaml",
           "CG_INGEST_ROOTS": tmp}
    saved = {k: os.environ.get(k) for k in list(env) + ["CG_READ_ONLY", "CG_TOKENS",
                                                         "CG_AUTH_TOKEN", "CG_SPOTTER"]}
    os.environ.update(env)
    for k in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        os.environ.pop(k, None)
    cwd = os.getcwd()
    os.chdir(REPO)
    import canongraph.server as S
    S._reset_backend()
    try:
        ingest = {}
        t0 = time.time()
        for key, fname in truth["files"].items():
            out = S.ingest_file(os.path.join(room, fname))
            ingest[key] = {"extracted": bool(out.get("extracted")),
                           "chunks": out.get("chunks_indexed", 0),
                           "tables": len((out.get("tables") or {}).get("created") or []),
                           **({"reason": out.get("reason")} if not out.get("extracted") else {})}
        ingest_secs = round(time.time() - t0, 1)
        results = []
        for item in QUESTIONS:
            a = Agent(S)
            rec: Dict[str, Any] = {"id": item["id"], "question": item["q"]}
            try:
                if item.get("prose"):
                    got, res = item["plan"](a, None)
                    p = (res.get("passages") or [{}])[0]
                    rec.update(found=p.get("doc_id") == truth["files"][item["file"]],
                               correct=bool(got), cited=bool(p.get("chunk_id")))
                else:
                    t = a.top(item["q"])
                    fname = truth["files"][item["file"]]
                    alt = item.get("alt")
                    if alt and t and t["doc_id"] == fname and t.get("sheet") == alt["sheet"]:
                        item = {**item, **alt}
                    found = bool(t and t["doc_id"] == fname and
                                 (not item.get("sheet") or t.get("sheet") == item["sheet"]))
                    rec["found"] = found
                    if not found:
                        rec.update(correct=False, cited=False,
                                   why=f"top table was {t and (t['doc_id'], t.get('sheet'))}")
                    else:
                        got, res = item["plan"](a, t)
                        if res.get("error"):
                            rec.update(correct=False, cited=False, why=res["error"])
                        else:
                            want = item["gold"](truth)
                            rec["correct"] = _matches(got, want)
                            if not rec["correct"]:
                                rec["why"] = f"got {got!r}"[:300]
                            ok, why = _check_citations(res, item, truth, room)
                            rec["cited"] = ok
                            if not ok:
                                rec["cite_why"] = why
                rec["one_shot"] = _one_shot(S, item, truth)
            except Exception as e:  # noqa: BLE001 — a crash is a failed question, reported
                rec.update(found=rec.get("found", False), correct=False, cited=False,
                           why=f"{type(e).__name__}: {e}"[:300])
            rec["passed"] = bool(rec.get("found") and rec.get("correct") and rec.get("cited"))
            rec["tool_calls"] = len(a.calls)
            results.append(rec)
        n = len(results)
        report = {
            "questions": n,
            "passed": sum(r["passed"] for r in results),
            "found": sum(bool(r.get("found")) for r in results),
            "correct": sum(bool(r.get("correct")) for r in results),
            "cited": sum(bool(r.get("cited")) for r in results),
            "one_shot_table_surfaced": sum(bool((r.get("one_shot") or {}).get("table_surfaced"))
                                           for r in results if not
                                           next(q for q in QUESTIONS if q["id"] == r["id"]).get(
                                               "prose")),
            "ingest": ingest, "ingest_secs": ingest_secs,
            "results": results,
        }
        report["score"] = round(report["passed"] / n, 3)
        return report
    finally:
        S._reset_backend()
        os.chdir(cwd)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json")
    ap.add_argument("--keep", help="build and keep the data room + memory in this directory")
    args = ap.parse_args(argv)
    rep = run(args.keep)
    for r in rep["results"]:
        flag = "PASS" if r["passed"] else "FAIL"
        extra = r.get("why") or r.get("cite_why") or ""
        print(f"{flag}  {r['id']:<22} found={int(bool(r.get('found')))} "
              f"correct={int(bool(r.get('correct')))} cited={int(bool(r.get('cited')))} "
              f"one-shot-table={int(bool((r.get('one_shot') or {}).get('table_surfaced')))}  "
              f"{extra}")
    print(f"\nscore {rep['passed']}/{rep['questions']} ({rep['score']:.0%}); found "
          f"{rep['found']}, correct {rep['correct']}, cited {rep['cited']}; one-shot table "
          f"surfaced {rep['one_shot_table_surfaced']}")
    print("ingest:", json.dumps(rep["ingest"]))
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(rep, fh, indent=2, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
