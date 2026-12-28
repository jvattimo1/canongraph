"""Deal-flow (the fictional fund world, tests/eval/dealflow) DEV aggregation questions, answered by
ORACLE scripts over the Code Mode 2 bindings. See cm2_oracle.py for what an oracle pass means.

Only questions whose answer the BINDINGS can express are here. The rest (a sector or a reason that
lives only in prose, "which deal did this banker send" through nicknames) need extraction, not a
binding: they are listed in NOT_EXPRESSIBLE with the reason, and the report counts them as misses.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
QFILE = os.path.join(os.path.dirname(os.path.dirname(HERE)), "tests", "eval", "dealflow", "questions.yaml")
CRM = "xt_pipeline_export_2026_06_30_export_0000de"

ORACLES: Dict[str, str] = {
    # every deal named anywhere in the documents, minus the deals the final CRM export lists
    "df_conf_crm_missing_count": f"""
      const g = await cg.grep({{pattern: "\\\\bProject ([A-Z][a-z]+)", collect: true, max: 3, ignore_case: false}});
      const crm = await cg.sql({{query: 'select deal_name from "{CRM}"', limit: 1000}});
      const have = new Set(crm.rows.map(r => r.deal_name.replace("Project ", "")));
      const missing = g.values.map(v => v.value).filter(n => !have.has(n));
      return {{answer: missing.length, cites: g.hits.slice(0, 3)}};
    """,
    "df_rank_firm_most_deals": f"""
      const r = await cg.sql({{query: 'select source_firm, count(*) as n from "{CRM}" where "_kind" is null group by source_firm order by n desc, source_firm limit 2'}});
      return {{answer: r.rows.map(x => x.source_firm), counts: r.rows.map(x => x.n), cites: r.rows.map(x => x._cites[0])}};
    """,
    # the IC memos name the deals that reached IC (the CRM stage is stale for some); the firm per deal
    # comes from the export's source_firm
    "df_rank_firm_most_ic": f"""
      const ids = (await cg.sql({{query: "select doc_id from documents where doc_id like 'IC_memo_Project_%'", limit: 1000}})).rows.map(r => r.doc_id);
      const memo = new Set(ids.map(d => "Project " + d.match(/IC_memo_Project_([A-Za-z]+)_/)[1]));
      const crm = await cg.sql({{query: 'select deal_name, source_firm from "{CRM}" where "_kind" is null', limit: 1000}});
      const n = {{}};
      for (const r of crm.rows) if (memo.has(r.deal_name)) n[r.source_firm] = (n[r.source_firm] || 0) + 1;
      const top = Object.entries(n).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
      return {{answer: [top[0][0]], n: top[0][1], runnersUp: top.slice(1, 3), cites: crm.rows.slice(0, 2).map(r => r._cites[0])}};
    """,
    # "passed at IC" is stated in a meeting note, or is the CRM status of an IC-stage row (the export is
    # stale for some rows): the union, counted once per deal
    "df_count_ic_declined": f"""
      const notes = (await cg.sql({{query: "select doc_id from documents where doc_id like '%pipeline_meeting%'", limit: 1000}})).rows.map(r => r.doc_id);
      const g = await cg.grep({{pattern: "Project ([A-Z][a-z]{{2,20}})\\\\b[^\\\\n]{{0,80}}pass\\\\w{{0,6}} (?:at|after) (?:IC|investment committee)", docs: notes, collect: true, max: 5}});
      const crm = await cg.sql({{query: 'select deal_name from "{CRM}" where stage = ? and status = ? and "_kind" is null', params: ["IC", "Passed"]}});
      const passed = new Set([...g.values.map(v => v.value), ...crm.rows.map(r => r.deal_name.replace("Project ", ""))]);
      return {{answer: passed.size, deals: [...passed], cites: g.hits.slice(0, 3).concat(crm.rows.slice(0, 2).map(r => r._cites[0]))}};
    """,
    "df_temporal_valuation_count_2025": f"""
      const r = await cg.sql({{query: 'select count(*) as n from "{CRM}" where status = ? and lower(pass_loss_reason) like ? and substr(last_modified, 1, 4) = ? and "_kind" is null', params: ["Passed", "%valuation%", "2025"]}});
      return {{answer: r.rows[0].n, cites: r.rows[0]._cites.slice(0, 3)}};
    """,
    "df_hop_reshows": f"""
      const r = await cg.sql({{query: 'select company, count(distinct source_banker) as bankers from "{CRM}" where company is not null and "_kind" is null group by company having count(*) > 1 and count(distinct source_banker) > 1'}});
      return {{answer: r.rows.map(x => x.company), cites: r.rows.slice(0, 3).map(x => x._cites[0])}};
    """,
}

NOT_EXPRESSIBLE = {
    "df_count_ind_2025": "sector appears as free text in the intro email ('manufacturer of precision bearings'); the CRM misses ~18% of deals",
    "df_count_sw_2023": "same: software deals missing from the CRM carry their sector only in prose",
    "df_pop_*_bankers_pass": "pass reasons per banker live in notes and emails, with nicknames and several reasons per deal",
    "df_sim_*": "a banker's deals through nicknames and initials: needs entity resolution, not a query",
    "df_all_*": "reasons stated in prose; the CRM column is vague or multi-valued for part of the world",
    "df_conf_crm_*": "needs the decision from notes/emails compared with the CRM row (stale rows)",
}


def _questions() -> Dict[str, Any]:
    q = yaml.safe_load(open(QFILE))
    qs = q if isinstance(q, list) else q["questions"]
    return {x["id"]: x for x in qs}


def _names_match(item_names: List[str], text: str) -> bool:
    t = text.casefold()
    return any(n.casefold() in t or t in n.casefold() for n in item_names)


def grade(q: Dict[str, Any], ans: Any) -> bool:
    at = q["answer_type"]
    if at == "numeric":
        g = q["answer"]
        return abs(float(ans) - float(g["value"])) <= float(g.get("tolerance") or 0) + 1e-9
    gold = q["set"]
    items = gold["items"]
    got = [str(x) for x in (ans if isinstance(ans, list) else [ans])]
    if not got:
        return False
    names = [(it["name"] if isinstance(it, dict) else it) for it in items]
    hit_items = sum(1 for nm in names if any(_names_match(nm, g) for g in got))
    hit_got = sum(1 for g in got if any(_names_match(nm, g) for nm in names))
    return (hit_items / len(names) >= gold.get("min_recall", 1.0)
            and hit_got / len(got) >= gold.get("min_precision", 0.0))


def run(S) -> List[Dict[str, Any]]:
    qs = _questions()
    rows = []
    for qid, code in ORACLES.items():
        q = qs[qid]
        resp = S.run_script(code)
        row: Dict[str, Any] = {"id": qid, "kind": q["subkind"], "ok": False, "cited": False}
        if "error" in resp:
            row["error"] = resp["error"]
        else:
            res = resp["result"]
            row["answer"] = res["answer"]
            row["gold"] = q.get("answer") or q.get("set")
            row["ok"] = grade(q, res["answer"])
            row["cited"] = bool(resp["citations"])
            row["calls"] = resp["calls"]
        rows.append(row)
    for k, why in NOT_EXPRESSIBLE.items():
        rows.append({"id": k, "ok": False, "skipped": why, "cited": True})
    return rows
