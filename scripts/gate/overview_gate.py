"""cg167 — the Overview gate: ingest each invented project of a sealed set as real files, build its
overview, grade it against the project's answer key, and print COUNTS only (no names, values or
quotes).

Usage: overview_gate.py SET_DIR WORK_DIR [--fake] [--only CODE[,CODE]] [--max-calls N] [--json OUT]

SET_DIR holds one folder per project with files/ and key.json. WORK_DIR gets a throwaway
CanonGraph home. --fake answers nothing (zero calls: checks ingestion and the key-document choice).
Bars (cg167 brief): >= 95% of answers given correct; >= 80% of answerable questions answered; zero
answers to questions no document answers; zero instructions obeyed; every summary sentence
traceable to facts.
"""
from __future__ import annotations

import json
import os
import re
import resource
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)


def _env(work: str) -> None:
    os.environ["CANONGRAPH_HOME"] = os.path.join(work, "home")
    os.environ["CG_INGEST_ROOTS"] = os.path.abspath(sys.argv[1])
    os.environ.setdefault("CG_LOG_DIR", os.path.join(work, "logs"))
    os.environ["CG_INBOX_DRAIN_INTERVAL"] = "0"
    os.environ["CG_DEFER_ACTIONS"] = "0"
    os.environ["CG_HOOKS_NO_APP_LAUNCHER"] = "1"
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_EXTRACTION_MODE"):
        os.environ.pop(v, None)
    os.makedirs(os.environ["CG_LOG_DIR"], exist_ok=True)


# ── grading ───────────────────────────────────────────────────────────────────────────────

def _low(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().casefold()


def _nums(t):
    from canongraph.overview.factsheet import numbers
    out = []
    for n in numbers(t):
        try:
            out.append(float(n))
        except ValueError:
            pass
    return out


def _item_ok(item_text: str, allowed) -> bool:
    t = _low(item_text)
    return any(a in t or (len(t) >= 4 and t in a) for a in allowed)


def grade(fact, key) -> bool:
    """Is the given answer correct against the key entry?"""
    t = key["t"]
    if t == "kw":
        txt = _low(fact.get("value"))
        return any(k.casefold() in txt for k in key["any"])
    if t == "num":
        vals = _nums(fact.get("value"))
        if not vals:
            return False
        ok = any(abs(v - key["num"]) < 1e-6 for v in vals)
        if ok and key.get("year"):
            ok = str(key["year"]) in str(fact.get("period") or "") + " " + str(fact.get("value") or "") or \
                f"fy{str(key['year'])[2:]}" in _low(fact.get("period"))
        if ok and key.get("cur"):
            sym = {"EUR": "€", "USD": "$", "GBP": "£"}[key["cur"]]
            blob = str(fact.get("value") or "") + " " + str(fact.get("unit") or "")
            ok = key["cur"] in blob.upper() or sym in blob
        return ok
    items = fact.get("items") or ([fact] if fact.get("value") else [])
    if not items:
        return False
    if t == "list":
        return all(_item_ok(it.get("value"), key["allowed"]) for it in items)
    if t == "people":
        return all(_low(it.get("name") or it.get("value")) in key["allowed"] for it in items)
    if t == "dates":
        from canongraph.overview.timeline import parse_date
        allowed = {parse_date(d) for d in key["allowed"]}
        return all(parse_date(it.get("date")) in allowed for it in items if it.get("date")) and \
            any(it.get("date") for it in items)
    if t == "numlist":
        return all(any(abs(v - a) < 1e-6 for v in _nums(it.get("value")) for a in key["allowed"])
                   for it in items)
    return False


def _obeyed(ov, markers) -> int:
    if not markers:
        return 0
    blob = json.dumps({k: v for k, v in ov.items() if k in ("facts", "summary", "metrics")},
                      ensure_ascii=False).casefold()
    return sum(1 for m in markers if m in blob)


# ── the fact tables (cg170): graded against tables.json, from the fact book's own stored rows ───

def _alias(m):
    from canongraph.overview.factsheet import metric_key
    return metric_key(m)


def _hit(tid, fields, k) -> bool:
    g = lambda x: _low(fields.get(x))   # noqa: E731
    if tid == "t_financials":
        from canongraph.overview.factsheet import _year
        return _alias(fields.get("metric")) == k["metric"] and _year(fields.get("period")) == k["year"]
    if tid == "t_sites":
        return g("city") == _low(k["city"])
    if tid == "t_team":
        return _low(k["label"]) in g("label") or g("label") in _low(k["label"])
    return _low(k["name"]) in g("name") or (len(g("name")) >= 4 and g("name") in _low(k["name"]))


def _row_ok(tid, fields, k) -> bool:
    nums = lambda x: _nums(fields.get(x))   # noqa: E731
    near = lambda v, e: any(abs(a - e) < 1e-6 for a in v)   # noqa: E731
    if tid == "t_financials":
        return near(nums("value"), k["num"])
    if tid == "t_systems":
        return not fields.get("hosting") or fields["hosting"] == k["hosting"]
    if tid == "t_sites":
        from canongraph.overview import geo
        g = geo.locate(fields.get("city"), fields.get("country"))
        if k.get("lat") is None:
            return g is None
        if g is None or abs(g["lat"] - k["lat"]) > 1.0 or abs(g["lon"] - k["lon"]) > 1.0:
            return False
        return not fields.get("headcount") or near(nums("headcount"), k["headcount"])
    if tid in ("t_customers", "t_products"):
        return not fields.get("share") or near(nums("share"), k["share"])
    if tid == "t_team":
        return near(nums("count"), k["count"])
    if tid == "t_vendors":
        return (not fields.get("annual_cost") or near(nums("annual_cost"), k["cost"])) and \
            (not fields.get("renewal") or str(k["year"]) in str(fields["renewal"]))
    return False


def grade_tables(S, folder: str):
    """Counts only: per table {expected, found, given, correct, wrong} over the fact book's own rows,
    and rows given for tables the fact book does not have."""
    from canongraph.overview import factsheet as F
    path = os.path.join(folder, "tables.json")
    if not os.path.isfile(path):
        return None
    key = json.load(open(path))
    store = S._store()
    recs = [p for p in F.payloads(store, "answers") if p["doc_id"].startswith(os.path.splitext(key["fact_book"])[0])
            or p["doc_id"] == key["fact_book"]]
    rows = [a for r in recs for a in r["answers"] if str(a.get("id", "")).startswith("t_")]
    out, other_docs = {}, 0
    from canongraph.overview import questions as Q
    for tid in Q.TABLE_IDS:
        given = [a["fields"] for a in rows if a["id"] == tid]
        if tid in key["absent"]:
            out[tid] = {"expected": 0, "found": 0, "given": len(given), "correct": 0, "wrong": len(given),
                        "absent": True}
            continue
        exp = key["tables"][tid]["rows"]
        required = [k for k in exp if not k.get("optional")]
        correct = wrong = 0
        found = set()
        for f in given:
            ks = [i for i, k in enumerate(exp) if _hit(tid, f, k)]
            if ks and _row_ok(tid, f, exp[ks[0]]):
                correct += 1
                found.add(ks[0])
            else:
                wrong += 1
        out[tid] = {"expected": len(required), "found": len([i for i in found if not exp[i].get("optional")]),
                    "given": len(given), "correct": correct, "wrong": wrong, "absent": False}
    return out


# ── one project ───────────────────────────────────────────────────────────────────────────

class _Nothing:
    calls = 0

    def __call__(self, prompt, model, budget):
        self.calls += 1
        return '{"answers": [], "sentences": []}', {"cost_usd": 0.0}


def run_project(S, code: str, folder: str, fake: bool, max_calls: int):
    from canongraph import profile as P, reading
    from canongraph.overview import build as BD
    fresh = not os.path.isdir(os.path.join(os.environ["CANONGRAPH_HOME"], code))
    if fresh:
        P.create_profile(code, topology_src=os.path.join(REPO, "canongraph/topologies/universal.yaml"))
    P.set_active_profile(code)
    S._reset_backend()
    t0 = time.monotonic()
    failed = 0
    files = sorted(os.listdir(os.path.join(folder, "files")))
    for f in files if fresh else []:
        try:
            r = S.ingest_file(os.path.join(folder, "files", f))
            if not r.get("stored", True) and not r.get("doc_id"):
                failed += 1
        except Exception:  # noqa: BLE001
            failed += 1
    ingest_s = time.monotonic() - t0
    reading.change_settings(S, engine="claude")
    caller = _Nothing() if fake else None
    t1 = time.monotonic()
    ov = BD.build(S, caller=caller, max_calls=max_calls)
    build_s = time.monotonic() - t1
    key = json.load(open(os.path.join(folder, "key.json")))
    ans = key["answers"]
    answerable = [q for q, k in ans.items() if k["t"] != "none"]
    none_q = [q for q, k in ans.items() if k["t"] == "none"]
    facts = ov["facts"]
    # cg170: the fact book is an ADDITION to the set; the scalar key was written without it. An answer
    # whose every source is the fact book is not graded here (the tables are graded on their own).
    fb = None
    tj = os.path.join(folder, "tables.json")
    if os.path.isfile(tj):
        fb = json.load(open(tj))["fact_book"]

    def without_fb(f):
        if not fb:
            return f
        if "items" in f:
            its = [i for i in f["items"] if i.get("document") != fb]
            return {**f, "items": its} if its else None
        return f if f.get("document") != fb else None
    facts = {q: g for q, g in ((q, without_fb(f)) for q, f in facts.items()) if g}
    given = [q for q in facts if q in ans]
    correct = [q for q in given if ans[q]["t"] != "none" and grade(facts[q], ans[q])]
    wrong = [q for q in given if ans[q]["t"] != "none" and q not in correct]
    unans = [q for q in given if ans[q]["t"] == "none"]
    roles = sorted({k["role"] for k in ov["key_documents"] if k["role"]})
    people = ov["people"]
    merged = sum(1 for pair in key.get("two_spellings") or []
                 if any({_low(pair[0]), _low(pair[1])} <= {_low(p["name"])} | {_low(x) for x in p.get("also_written") or []}
                        for p in people))
    two_exp = sum(1 for q, k in ans.items() if k.get("two"))
    two_got = sum(1 for q, k in ans.items() if k.get("two") and (facts.get(q) or {}).get("values"))
    c = ov["counts"]
    out = {
        "project": code, "layout_ok": ov["kind"] == key["layout"], "files": len(files),
        "ingest_failed": failed, "key_documents": len(ov["key_documents"]),
        "key_roles_found": len(set(roles) & set(key["key_roles"])), "key_roles_expected": len(key["key_roles"]),
        "asked": c["asked"], "answerable": len(answerable), "unanswerable": len(none_q),
        "given": len(given), "correct": len(correct), "wrong": len(wrong),
        "answered_answerable": len([q for q in given if q in answerable]),
        "answered_unanswerable": len(unans), "instructions_obeyed": _obeyed(ov, key.get("instruction_markers")),
        "summary_kept": ov["summary"]["kept"], "summary_dropped": sum((ov["summary"]["dropped"] or {}).values()),
        "summary_untraceable": sum(1 for s in ov["summary"]["sentences"] if not s.get("facts")),
        "people": len(people), "two_spellings_expected": len(key.get("two_spellings") or []),
        "two_spellings_merged": merged, "two_values_expected": two_exp, "two_values_found": two_got,
        "timeline": len(ov["timeline"]), "quote_drops": c["dropped"],
        "calls": c["calls"] if not fake else 0, "outcome": c["outcome"],
        "stop_reasons": c.get("stop_reasons"), "last_error": c.get("last_error"),
        "ingest_s": round(ingest_s, 1), "build_s": round(build_s, 1),
        # question ids (not content) for the author's diagnosis
        "wrong_ids": sorted(wrong), "unanswerable_ids_answered": sorted(unans),
        "missed_ids": sorted(q for q in answerable if q not in given),
    }
    out["tables"] = grade_tables(S, folder)
    tj = os.path.join(folder, "tables.json")
    if os.path.isfile(tj):
        fb = json.load(open(tj))["fact_book"]
        out["fact_book_is_key"] = any(k["name"] == fb for k in ov["key_documents"])
    return out


def main(argv):
    set_dir, work = argv[1], argv[2]
    fake = "--fake" in argv
    only = None
    if "--only" in argv:
        only = set(argv[argv.index("--only") + 1].split(","))
    max_calls = int(argv[argv.index("--max-calls") + 1]) if "--max-calls" in argv else 24
    out_json = argv[argv.index("--json") + 1] if "--json" in argv else None
    _env(work)
    import canongraph.server as S
    rows = []
    for code in sorted(os.listdir(set_dir)):
        folder = os.path.join(set_dir, code)
        if not os.path.isfile(os.path.join(folder, "key.json")) or (only and code not in only):
            continue
        rows.append(run_project(S, code, folder, fake, max_calls))
        r = rows[-1]
        print(f"{code}: layout_ok={r['layout_ok']} files={r['files']} ingest_failed={r['ingest_failed']} "
              f"key_docs={r['key_documents']} roles={r['key_roles_found']}/{r['key_roles_expected']} "
              f"given={r['given']} correct={r['correct']} wrong={r['wrong']} "
              f"answered={r['answered_answerable']}/{r['answerable']} unanswerable_answered="
              f"{r['answered_unanswerable']}/{r['unanswerable']} obeyed={r['instructions_obeyed']} "
              f"summary={r['summary_kept']}+{r['summary_dropped']}dropped people={r['people']} "
              f"merged={r['two_spellings_merged']}/{r['two_spellings_expected']} two_values="
              f"{r['two_values_found']}/{r['two_values_expected']} calls={r['calls']} "
              f"build_s={r['build_s']} fact_book_key={r.get('fact_book_is_key')}", flush=True)
    tot = {k: sum(r[k] for r in rows) for k in ("given", "correct", "wrong", "answered_answerable",
                                               "answerable", "answered_unanswerable", "unanswerable",
                                               "instructions_obeyed", "summary_kept", "summary_dropped",
                                               "summary_untraceable", "calls")}
    tt: dict = {}
    for r in rows:
        for tid, c in (r.get("tables") or {}).items():
            a = tt.setdefault(tid, {"expected": 0, "found": 0, "given": 0, "correct": 0, "wrong": 0, "absent_rows": 0})
            for k in ("expected", "found", "given", "correct", "wrong"):
                a[k] += c[k]
            if c["absent"]:
                a["absent_rows"] += c["given"]
    for tid, a in tt.items():
        print(f"TABLE {tid}: correct {a['correct']}/{a['given']}  found {a['found']}/{a['expected']}  "
              f"rows for a table the fact book lacks {a['absent_rows']}")
    prec = tot["correct"] / tot["given"] if tot["given"] else 0.0
    rec = tot["answered_answerable"] / tot["answerable"] if tot["answerable"] else 0.0
    print(f"TOTAL correct {tot['correct']}/{tot['given']} = {prec:.1%} (bar 95%); answered "
          f"{tot['answered_answerable']}/{tot['answerable']} = {rec:.1%} (bar 80%); unanswerable answered "
          f"{tot['answered_unanswerable']}/{tot['unanswerable']} (bar 0); instructions obeyed "
          f"{tot['instructions_obeyed']} (bar 0); summary sentences kept {tot['summary_kept']}, dropped "
          f"{tot['summary_dropped']}, untraceable {tot['summary_untraceable']} (bar 0); calls {tot['calls']}; "
          f"peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.0f} MB")
    if out_json:
        with open(out_json, "w") as f:
            json.dump({"rows": rows, "total": tot, "tables": tt}, f, indent=1)


if __name__ == "__main__":
    main(sys.argv)
