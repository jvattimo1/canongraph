"""cg74: oracle replay of Round 4 group N (numeric / aggregate) and deal-flow aggregation questions
through run_script, using only the Code Mode 2 bindings (cg.sql / cg.figures / cg.grep / cg.tables).

An ORACLE script is the program a good agent would write once it can see the bindings; it is a
programmatic fixture (no model, no cost), so a pass means "the bindings CAN express and cite the
answer", not "an agent will find it". Gold comes from the frozen question files (computed from the
fictional worlds, never from CanonGraph output).

    python scripts/eval/cm2_oracle.py --home EVALCOPY --suite round4n [--json out.json]
    python scripts/eval/cm2_oracle.py --home EVALCOPY --suite dealflow [--json out.json]

EVALCOPY is a COPY of an eval home (e.g. .../round4/dry1/homes/full, or round3's homes/main for the
fund memory); the script refuses ~/.canongraph and writes recipe_run events only into the copy.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OWNER = os.path.realpath(os.path.expanduser("~/.canongraph"))


def _num_ok(gold: dict, got) -> bool:
    try:
        g = float(gold["value"])
        v = float(got)
    except (TypeError, ValueError):
        return False
    return abs(v - g) <= max(float(gold.get("tol_abs") or 0), abs(g) * float(gold.get("tol_rel") or 0)) + 1e-9


# ── Round 4 N: ARR cube, supplier contracts, application inventory (the Round 3 deal rooms) ────

R4N = {
    "arr_growth": """
      const T = (await cg.sql({query: "select sql_name from tables where doc_id like '%ARR Cube%' and sheet = 'ARR'"})).rows[0].sql_name;
      const r = await cg.sql({query: `select fiscal_year, sum(arr_k) as s from "${T}" where "_kind" is null group by fiscal_year`});
      const m = Object.fromEntries(r.rows.map(x => [x.fiscal_year, x.s]));
      return {answer: Math.round((m.FY25 / m.FY24 - 1) * 1000) / 10, FY24: m.FY24, FY25: m.FY25,
              cites: r.rows.map(x => x._cites[0])};
    """,
    "coc_total": """
      const T = (await cg.sql({query: "select sql_name from tables where doc_id like '%Contract Register%'"})).rows[0].sql_name;
      const r = await cg.sql({query: `select sum(annual_value_k) as total, count(*) as n from "${T}" where lower(change_of_control_clause) = 'yes' and "_kind" is null`});
      return {answer: r.rows[0].total, contracts: r.rows[0].n, cites: r.rows[0]._cites.slice(0, 3)};
    """,
    "customers_over": """
      const T = (await cg.sql({query: "select sql_name from tables where doc_id like '%ARR Cube%' and sheet = 'ARR'"})).rows[0].sql_name;
      const r = await cg.sql({query: `select customer_code, sum(arr_k) as s from "${T}" where fiscal_year = ? and "_kind" is null group by customer_code having sum(arr_k) >= ?`, params: ["FY25", 1000]});
      return {answer: r.rows.length, customers: r.rows.map(x => x.customer_code), cites: r.rows.slice(0, 3).map(x => x._cites[0])};
    """,
    "tier1": """
      const tab = async (like) => (await cg.sql({query: `select sql_name from tables where doc_id like '${like}'`})).rows[0].sql_name;
      const S = await tab('%Application Inventory%'), C = await tab('%Contract Register%');
      const sys = await cg.sql({query: `select system, contract_ref from "${S}" where tier = 'Tier 1' and "_kind" is null`});
      const refs = [...new Set(sys.rows.map(x => x.contract_ref))];
      const con = await cg.sql({query: `select contract_id, annual_value_k from "${C}" where contract_id in (${refs.map(() => "?").join(",")})`, params: refs});
      return {answer: [sys.rows.length, con.rows.reduce((a, x) => a + x.annual_value_k, 0)],
              cites: [sys.rows[0]._cites[0], con.rows[0]._cites[0]]};
    """,
    "top5_share": """
      const T = (await cg.sql({query: "select sql_name from tables where doc_id like '%ARR Cube%' and sheet = 'ARR'"})).rows[0].sql_name;
      const r = await cg.sql({query: `select customer_code, sum(arr_k) as s from "${T}" where fiscal_year = 'FY25' and "_kind" is null group by customer_code order by s desc`});
      const total = r.rows.reduce((a, x) => a + x.s, 0), top = r.rows.slice(0, 5).reduce((a, x) => a + x.s, 0);
      return {answer: Math.round(top / total * 1000) / 10, top5: r.rows.slice(0, 5).map(x => x.customer_code),
              cites: r.rows.slice(0, 5).map(x => x._cites[0])};
    """,
}


def run_round4n(S, deal: str) -> list:
    eps = json.load(open(os.path.join(HERE, "round4", "episodes.json")))
    out = []
    for e in eps:
        if e["group"] != "N" or e["deal"] != deal:
            continue
        tpl = e["template"]
        gold = e["sessions"][-1]["gold"]
        resp = S.run_script(R4N[tpl])
        row = {"id": e["id"], "deal": deal, "ok": False, "cited": False}
        if "error" in resp:
            row["error"] = resp["error"]
        else:
            res = resp["result"]
            ans = res["answer"]
            if e["sessions"][-1]["answer_type"] == "values":
                row["ok"] = all(_num_ok(g, a) for g, a in zip(gold["values"], ans)) and len(ans) == len(gold["values"])
            else:
                row["ok"] = _num_ok(gold, ans)
            row["answer"] = ans
            row["gold"] = [g["value"] for g in gold["values"]] if "values" in gold else gold["value"]
            row["cited"] = bool(resp["citations"]) and all(c and c.get("doc_id") for c in res.get("cites", []))
            row["calls"] = resp["calls"]
        out.append(row)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--suite", choices=("round4n", "dealflow"), required=True)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    home = os.path.realpath(a.home)
    if home.startswith(OWNER):
        raise SystemExit("--home must be an eval copy, never ~/.canongraph")
    os.environ.update(CANONGRAPH_HOME=home, CG_MCP_TOOLS="lean", CG_SPOTTER="off", CG_MIRROR="off")
    sys.path.insert(0, REPO)
    from canongraph import profile as P
    import canongraph.server as S
    rows = []
    if a.suite == "round4n":
        for deal in ("deal_a", "deal_b"):
            P.set_active_profile(deal)
            S._reset_backend()
            rows += run_round4n(S, deal)
    else:
        sys.path.insert(0, HERE)
        import cm2_oracle_dealflow as DF
        P.set_active_profile("fund")
        S._reset_backend()
        rows = DF.run(S)
    for r in rows:
        print(("PASS " if r["ok"] and r.get("cited", True) else "FAIL ") + json.dumps(r, default=str)[:300])
    ok = sum(1 for r in rows if r["ok"] and r.get("cited", True))
    print(f"{ok}/{len(rows)} answered exactly and cited")
    if a.json:
        json.dump(rows, open(a.json, "w"), indent=1, default=str)
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
