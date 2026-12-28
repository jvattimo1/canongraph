"""CG 2.6 document-dates evaluation.

    python scripts/eval/doc_dates_eval.py                 # the labelled fictional corpus
    python scripts/eval/doc_dates_eval.py --folder DIR    # COUNTS ONLY over a private folder
    python scripts/eval/doc_dates_eval.py --json out.json

Corpus mode (tests/eval/doc_dates_corpus/gold.json) builds the files (Office files generated with
the given core properties), ingests them into a throwaway memory and reports:
  * date extraction: exact accuracy (label), precision accuracy, basis accuracy, per case;
  * conflicts: the expected verdicts (newer source wins; a time-scoped pair is not a conflict;
    close dates still conflict);
  * the "older" badge: which documents are badged;
  * ranking: with the recency tie-break on vs off — pairwise "newer preferred" checks and
    "the only relevant old document stays first" checks.

Folder mode reads every file's bytes, extracts its text and resolves its date WITHOUT a memory
(nothing is written anywhere) and prints COUNTS ONLY — by basis, by precision, undated, badged
older (memory-wide rule) — plus, with --list, an index -> date listing for a hand check that is
never written to disk by this script. Never point it at anything but a scratch copy.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
GOLD = os.path.join(REPO, "tests", "eval", "doc_dates_corpus", "gold.json")


def _iso(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)


def build_file(case, folder):
    path = os.path.join(folder, case["file"])
    name = case["file"].lower()
    meta = case.get("meta") or {}
    if name.endswith(".docx"):
        import docx
        d = docx.Document()
        for para in case["text"].split("\n"):
            d.add_paragraph(para)
        if meta.get("created"):
            d.core_properties.created = _iso(meta["created"])
        if meta.get("modified"):
            d.core_properties.modified = _iso(meta["modified"])
        d.save(path)
    elif name.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        for row in case["rows"]:
            ws.append(row)
        if meta.get("created"):
            wb.properties.created = _iso(meta["created"])
        wb.save(path)
    else:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(case["text"])
    return path


def score_dates(cases, got):
    rows, exact, prec, basis = [], 0, 0, 0
    for c in cases:
        w, g = c["want"], got.get(c["file"])
        ok_label = (w is None and g is None) or (w is not None and g is not None
                                                 and g["label"] == w["label"])
        ok_prec = (w is None and g is None) or (w is not None and g is not None
                                                and g["precision"] == w["precision"])
        ok_basis = (w is None and g is None) or (w is not None and g is not None
                                                 and g["basis"] == w["basis"])
        exact += ok_label
        prec += ok_prec
        basis += ok_basis
        rows.append({"file": c["file"], "want": w and w["label"],
                     "got": g and g["label"], "basis": g and g["basis"], "ok": ok_label})
    n = len(cases)
    return {"cases": n, "accuracy": round(exact / n, 3), "precision_accuracy": round(prec / n, 3),
            "basis_accuracy": round(basis / n, 3),
            "dated_correct": sum(1 for c, r in zip(cases, rows) if c["want"] and r["ok"]),
            "undated_correct": sum(1 for c, r in zip(cases, rows) if not c["want"] and r["ok"]),
            "misses": [r for r in rows if not r["ok"]]}


@contextlib.contextmanager
def memory():
    home = tempfile.mkdtemp(prefix="cg-dd-eval-")
    docs = os.path.realpath(tempfile.mkdtemp(prefix="cg-dd-eval-docs-"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_SPOTTER"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_INGEST_ROOTS": docs, "CG_SPOTTER": "off"})
    from canongraph import profile as P
    import canongraph.server as S
    P.create_profile("dd", topology_src=os.path.join(REPO, "canongraph", "topologies",
                                                     "universal.yaml"))
    P.set_active_profile("dd")
    S._reset_backend()
    try:
        yield S, docs
    finally:
        S._reset_backend()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(docs, ignore_errors=True)


def run_corpus():
    gold = json.load(open(GOLD, encoding="utf-8"))
    report = {}
    with memory() as (S, docs):
        S.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
                   "payload": {"properties": {"name": n}}} for t, n in gold["entities"]])
        for c in gold["documents"]:
            r = S.ingest_file(build_file(c, docs))
            assert r.get("extracted"), (c["file"], r)
        from canongraph.docdates import fold as F
        got = F.dates(S._store())
        report["dates"] = score_dates(gold["documents"], got)
        # conflicts
        from canongraph.conflicts import service
        found = service.index(S)["conflicts"]
        cres = []
        for g in gold["conflicts"]:
            hit = next((c for c in found if c["aspect"] == g["aspect"] and
                        {sd["doc_id"] for sd in c["sides"]} == set(g["docs"])), None)
            ok = hit is not None and hit["verdict"] == g["verdict"] and (
                "basis" not in g or hit.get("basis") == g["basis"]) and (
                "current" not in g or hit["sides"][hit["current"]]["doc_id"] == g["current"])
            cres.append({"aspect": g["aspect"], "want": g["verdict"],
                         "got": hit and hit["verdict"], "basis": hit and hit.get("basis"),
                         "ok": ok})
        report["conflicts"] = {"cases": len(cres), "correct": sum(r["ok"] for r in cres),
                               "rows": cres}
        rows = {r["doc_id"]: r for r in S.list_documents(limit=200)["documents"]}
        older = {d for d, r in rows.items() if r.get("older")}
        report["older"] = {"badged": sorted(older),
                           "expected_badged_ok": all(d in older for d in gold["older"]),
                           "expected_unbadged_ok": not any(d in older for d in
                                                           gold["not_older"])}
        # ranking — recency tie-break on vs off
        rank = {}
        for mode in ("off", "on"):
            os.environ["CG_RECENCY_TIEBREAK"] = mode
            ok_pairs, ok_top, detail = 0, 0, []
            for q in gold["retrieval"]:
                order = [p["doc_id"] for p in S.search(q["query"], 8)["passages"]]
                first = list(dict.fromkeys(order))
                if "prefer" in q:
                    good = (q["prefer"] in first and (q["over"] not in first or
                            first.index(q["prefer"]) < first.index(q["over"])))
                    ok_pairs += good
                else:
                    good = bool(first) and first[0] == q["top"]
                    ok_top += good
                detail.append({"query": q["query"], "ok": good, "order": first[:4]})
            rank[mode] = {"newer_preferred": ok_pairs,
                          "pairs": sum(1 for q in gold["retrieval"] if "prefer" in q),
                          "only_relevant_old_kept_first": ok_top,
                          "tops": sum(1 for q in gold["retrieval"] if "top" in q),
                          "detail": detail}
        os.environ.pop("CG_RECENCY_TIEBREAK", None)
        report["ranking"] = rank
    return report


def run_folder(folder, listing=False):
    from canongraph.docdates import meta as M, resolve as R, staleness as ST
    from canongraph.extract import from_bytes
    by_basis, by_prec = collections.Counter(), collections.Counter()
    dates, listed = {}, []
    files = sorted(f for f in os.listdir(folder) if not f.startswith("."))
    unreadable = 0
    for i, name in enumerate(files):
        with open(os.path.join(folder, name), "rb") as fh:
            data = fh.read()
        try:
            text = from_bytes(data, name).text or ""
        except Exception:  # noqa: BLE001
            text, unreadable = "", unreadable + 1
        d = R.resolve(text, name, M.read(data, name))
        dates[str(i)] = d
        by_basis[(d or {}).get("basis", "undated")] += 1
        by_prec[(d or {}).get("precision", "undated")] += 1
        listed.append((i, (d or {}).get("display"), (d or {}).get("basis")))
    badges = ST.badges(_NoMentions(), dates)
    out = {"files": len(files), "dated": sum(1 for v in dates.values() if v),
           "undated": sum(1 for v in dates.values() if not v), "no_text": unreadable,
           "by_basis": dict(by_basis), "by_precision": dict(by_prec),
           "badged_older_memory_wide": len(badges),
           "older_months": ST.older_months()}
    if listing:
        out["listing"] = listed          # index -> date: printed for a hand check, never saved
    return out


class _NoMentions:
    """A store stand-in with no mention table: staleness falls back to the memory-wide rule."""

    def query(self, *a, **k):
        raise RuntimeError("no mentions")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args()
    rep = run_folder(a.folder, a.list) if a.folder else run_corpus()
    print(json.dumps(rep, indent=1, default=str))
    if a.json:
        if a.folder and "listing" in rep:
            rep = {k: v for k, v in rep.items() if k != "listing"}
        json.dump(rep, open(a.json, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
