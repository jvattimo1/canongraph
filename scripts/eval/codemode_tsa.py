"""cg54 Code Mode eval: a FICTIONAL transition-services (TSA) schedule and five aggregate questions.

    python scripts/eval/codemode_tsa.py build --home EVAL_HOME [--qa OUT.yaml]

Writes a seeded, invented TSA schedule (services, providers, functions, monthly fees, durations,
plus the sheet's own TOTAL row and a short cover note) into a fresh memory `tsa` under EVAL_HOME
and the five questions — gold computed here, from the same rows — in the qa_eval_v2 format.
Every name is invented. Refuses the owner's ~/.canongraph.
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import random
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import headless as H  # noqa: E402

PROVIDERS = ["Orvana Shared Services", "Keltrin Partners", "Dovecrest Systems", "Mirabel Payroll Co"]
FUNCTIONS = {"Finance": ["General ledger", "Accounts payable", "Treasury operations", "Tax filings",
                         "Payroll processing", "Expense audit"],
             "IT": ["ERP hosting", "IT helpdesk", "Network operations", "Email and collaboration",
                    "Data centre colocation", "Identity management", "Endpoint support"],
             "HR": ["Benefits administration", "HRIS access", "Recruiting systems"],
             "Procurement": ["Supplier onboarding", "Purchase order processing"],
             "Facilities": ["Site security", "Office leases admin"],
             "Legal": ["Contract repository", "Entity management"]}
SEED = 5402


def rows():
    rnd = random.Random(SEED)
    out = []
    n = 0
    for fn, services in FUNCTIONS.items():
        for svc in services:
            n += 1
            prov = rnd.choice(PROVIDERS)
            fee = rnd.randrange(30, 640) * 100
            months = rnd.choice([3, 6, 9, 12, 12, 18, 24])
            out.append({"Service ID": f"TSA-{n:03d}", "Service": svc, "Function": fn,
                        "Provider": prov, "Monthly fee (USD)": fee, "Duration (months)": months})
    return out


def csv_text(rs) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rs[0]))
    w.writeheader()
    for r in rs:
        w.writerow(r)
    w.writerow({"Service ID": "TOTAL", "Service": "", "Function": "", "Provider": "",
                "Monthly fee (USD)": sum(r["Monthly fee (USD)"] for r in rs),
                "Duration (months)": ""})
    return buf.getvalue()


COVER = ("Project Wrenfield - Transition services schedule (draft 3), May 2026\n\n"
         "The seller (Brantmoor Industrial Group) will provide the services in the attached "
         "schedule to the carved-out business for the durations listed. Fees are monthly, in USD, "
         "fixed for the term. Exit from each service requires 60 days' notice.")


def questions(rs):
    total = sum(r["Monthly fee (USD)"] for r in rs)
    by_prov = {}
    for r in rs:
        by_prov[r["Provider"]] = by_prov.get(r["Provider"], 0) + r["Monthly fee (USD)"]
    top_prov = max(by_prov, key=by_prov.get)
    long_n = sum(1 for r in rs if r["Duration (months)"] > 12)
    it_tcv = sum(r["Monthly fee (USD)"] * r["Duration (months)"] for r in rs if r["Function"] == "IT")
    by_fn_tcv = {}
    for r in rs:
        by_fn_tcv[r["Function"]] = by_fn_tcv.get(r["Function"], 0) + r["Monthly fee (USD)"] * r["Duration (months)"]
    top_fn = max(by_fn_tcv, key=by_fn_tcv.get)
    cite = [{"file": "wrenfield_tsa_schedule.csv"}]
    base = {"kind": "population", "split": "dev", "citations": cite,
            "verified": "computed from the generator rows (scripts/eval/codemode_tsa.py)"}
    return [
        dict(base, id="tsa_total_monthly", subkind="aggregate", answer_type="numeric",
             question="What is the total monthly fee across all transition services in the Wrenfield TSA schedule?",
             answer={"value": total, "unit": "USD", "tolerance": 0.001}),
        dict(base, id="tsa_top_provider_fee", subkind="ranking", answer_type="numeric",
             question="Which provider charges the most per month in total under the Wrenfield TSA, and what is that monthly total?",
             answer={"value": by_prov[top_prov], "unit": "USD", "tolerance": 0.001},
             note=f"top provider: {top_prov}"),
        dict(base, id="tsa_count_long", subkind="count", answer_type="numeric",
             question="How many Wrenfield TSA services run for more than 12 months?",
             answer={"value": long_n, "unit": "count", "tolerance": 0}),
        dict(base, id="tsa_it_contract_value", subkind="aggregate", answer_type="numeric",
             question="What is the total contract value (monthly fee times duration) of the IT services in the Wrenfield TSA?",
             answer={"value": it_tcv, "unit": "USD", "tolerance": 0.001}),
        dict(base, id="tsa_top_function_tcv", subkind="ranking", answer_type="set",
             question="Which function has the largest total contract value (monthly fee times duration) in the Wrenfield TSA?",
             set={"items": [{"name": [top_fn]}], "min_recall": 1.0, "min_precision": 0.5}),
    ]


def build(home: str, qa_out: str) -> None:
    H.refuse_owner_home(home)
    home = os.path.realpath(home)
    files = os.path.join(os.path.dirname(home), "tsa_files")
    os.makedirs(files, exist_ok=True)
    rs = rows()
    open(os.path.join(files, "wrenfield_tsa_schedule.csv"), "w").write(csv_text(rs))
    open(os.path.join(files, "wrenfield_tsa_cover.md"), "w").write(COVER)
    os.environ.update(CANONGRAPH_HOME=home, CG_INGEST_ROOTS=files, CG_INBOX_DRAIN_INTERVAL="0",
                      CG_CONDUCTOR="off")
    from canongraph import profile as P
    import canongraph.server as S
    if "tsa" not in P.list_profiles():
        P.create_profile("tsa", topology_src=os.path.join(H.REPO, "topologies", "universal.yaml"))
    P.set_active_profile("tsa")
    S._reset_backend()
    for f in ("wrenfield_tsa_schedule.csv", "wrenfield_tsa_cover.md"):
        r = S.ingest_file(os.path.join(files, f))
        print(f, r.get("doc_id"), (r.get("tables") or {}).get("created"))
    yaml.safe_dump(questions(rs), open(qa_out, "w"), sort_keys=False, allow_unicode=True)
    print("questions ->", qa_out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--home", required=True)
    b.add_argument("--qa", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        build(a.home, a.qa)


if __name__ == "__main__":
    main()
