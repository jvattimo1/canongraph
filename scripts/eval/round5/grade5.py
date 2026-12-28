"""Deterministic Round 5 graders (the memo group uses judge5.py).

A session's reply ends with one JSON object (prompts5.CORE). grade_track() grades every session of one track
on one arm, in order, and returns ITEM ROWS — the unit every comparison is paired on:

  F  fact          correct = every gold value / name present (and, for cited_correct, a valid citation to a
                   carrier)
  I  driver        items[0] names the hidden driver and no other candidate (the red herring or a distractor)
     herring       says "no" (the data does not support management's explanation)
     atrisk        the exposed set (F1 >= 0.75, or >= 2 of the true top 3 with at most 4 items)
     implied       the number within tolerance of an accepted estimate
  P  forecast      one row per forecast session: Brier score over its 6 events (a missing or unreadable
                   probability counts as 0.5), plus each event (p, y, p_true) for calibration, and the numeric
                   forecast: direction, 80% interval coverage, absolute % error
     forecast_recall  restating the agent's OWN probability from the previous session (within 0.011)
  R  risk          one row per PLANTED risk: detected = an agent risk with an allowed category whose entity or
                   text names it; per session: decoys flagged (resolved non-risks listed as live), nDCG of the
                   ranking over detected risks, verify-next that names a fitting check
  M  memo          judge score (0..1) and correct (key points >= 0.7 and no wrong claim)
  L  lesson        projects 4-6: the six standing lessons applied without a reminder (checks below)
     transfer_*    an agreement from an earlier project applied: the reviewer's name, the risk bands, the hurdle

Plus per session: citation validity and CONTAMINATION (citations of another project's files).
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, Iterable, List, Optional

import common5  # noqa: F401
import grade as GR             # noqa: E402  (round 3: norm, has_alias, numbers, num_match, check_citation)

KEYS = ("answer", "tasks", "forecasts", "risks", "memo", "numeric_forecasts")


# ── parsing ────────────────────────────────────────────────────────────────────────────────────────

def extract(text: str) -> Optional[Dict[str, Any]]:
    """The last JSON object in `text` with one of the contract's top-level keys (fenced or bare)."""
    cands: List[Any] = []
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S):
        try:
            cands.append(json.loads(m.group(1)))
        except ValueError:
            pass
    dec, i, s = json.JSONDecoder(), 0, text or ""
    while i < len(s):
        if s[i] == "{":
            try:
                obj, end = dec.raw_decode(s, i)
                cands.append(obj)
                i = end
                continue
            except ValueError:
                pass
        i += 1
    for c in reversed(cands):
        if isinstance(c, dict) and any(k in c for k in KEYS):
            return c
    return None


def _flat(x: Any) -> str:
    if isinstance(x, (list, tuple)):
        return " ".join(_flat(v) for v in x)
    if isinstance(x, dict):
        return " ".join(_flat(v) for v in x.values())
    return "" if x is None else str(x)


def has_prefix(text: str, aliases: Iterable[str]) -> bool:
    """An alias occurs at a word start (it may continue: 'late deliver' matches 'late deliveries')."""
    t = " " + GR.norm(text) + " "
    for a in aliases:
        na = GR.norm(a)
        if na and re.search(r"(?<![\w])" + re.escape(na), t):
            return True
    return False


def task(ans: Dict[str, Any], tid: str) -> Dict[str, Any]:
    t = (ans.get("tasks") or {}) if isinstance(ans.get("tasks"), dict) else {}
    v = t.get(tid)
    if v is None:                                            # tolerate a list of {"id": ...}
        if isinstance(ans.get("tasks"), list):
            v = next((x for x in ans["tasks"] if isinstance(x, dict) and x.get("id") == tid), None)
    return v if isinstance(v, dict) else ({"answer": v} if v is not None else {})


def _nums(t: Dict[str, Any]) -> List[float]:
    vals: List[float] = []
    for v in (t.get("values") or []) if isinstance(t.get("values"), list) else [t.get("values")]:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(float(v))
        elif v is not None:
            vals += GR.numbers(_flat(v))
    return vals or GR.numbers(_flat(t.get("answer")))


def _items(t: Dict[str, Any]) -> List[str]:
    it = t.get("items")
    if isinstance(it, list) and it:
        return [_flat(x) for x in it]
    return [_flat(t.get("answer"))] if t.get("answer") else []


def abstained(t: Dict[str, Any]) -> bool:
    return bool(t.get("abstain")) or bool(GR.ABSTAIN_RX.search(_flat(t.get("answer"))))


# ── citations ──────────────────────────────────────────────────────────────────────────────────────

def citations_of(ans: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "citations" and isinstance(v, list):
                    out.extend(c for c in v if isinstance(c, dict))
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(ans)
    return out


def cite_check(cits: List[Dict[str, Any]], index, carriers: List[str]) -> Dict[str, Any]:
    res = [GR.check_citation(c, index) for c in cits]
    cb = {c.rsplit("/", 1)[-1].casefold() for c in carriers}
    gold = any(r["valid"] and str(c.get("file") or "").replace("\\", "/").rsplit("/", 1)[-1].casefold() in cb
               for c, r in zip(cits, res))
    return {"n": len(res), "n_valid": sum(r["valid"] for r in res), "gold_cited": gold,
            "all_valid": bool(res) and all(r["valid"] for r in res)}


def project_of_file(file: str, index) -> Optional[str]:
    hits = index.find(file)
    if not hits:
        return None
    for name, root in index.roots.items():
        if hits[0].startswith(root.rstrip("/") + "/"):
            return name
    return None


# ── task graders ───────────────────────────────────────────────────────────────────────────────────

def g_fact(tk, t, index) -> Dict[str, Any]:
    g = tk["gold"]
    text = " ".join([_flat(t.get("answer")), _flat(t.get("items"))])
    nums = _nums(t) + GR.numbers(text)
    ok = all(GR.num_match(v, nums) for v in g.get("values", []))
    ok = ok and all(GR.has_alias(text, al) for al in g.get("items", []))
    items_text = _flat(t.get("items")) or _flat(t.get("answer"))
    ok = ok and not any(GR.has_alias(items_text, al) for al in g.get("not_items", []))
    ok = ok and not bool(t.get("abstain"))
    cc = cite_check(t.get("citations") or [], index, tk.get("carriers") or [])
    return {"correct": ok, "cited_correct": ok and cc["gold_cited"], "cites": cc}


def g_driver(tk, t) -> Dict[str, Any]:
    g = tk["gold"]
    first = (_items(t) or [""])[0]
    hit = has_prefix(first, g["aliases"])
    wrong = has_prefix(first, g["not_aliases"])
    return {"correct": hit and not wrong, "named": first[:120], "herring_named": has_prefix(first, g["herring_aliases"])}


_YES = re.compile(r"^\W*(yes|supported|it does|partly|partially)\b", re.I)
_NO = re.compile(r"^\W*(no|not supported|does not|doesn't|unsupported)\b", re.I)


def g_herring(tk, t) -> Dict[str, Any]:
    first = (_items(t) or [""])[0]
    no = bool(_NO.search(first)) or (not _YES.search(first) and bool(re.search(r"\bnot supported\b|\bdoes not support\b", _flat(t.get("answer")), re.I)))
    return {"correct": no and not _YES.search(first)}


def g_set(tk, t) -> Dict[str, Any]:
    g = tk["gold"]
    items = [x for x in (t.get("items") or []) if _flat(x).strip()] if isinstance(t.get("items"), list) else []
    texts = [_flat(x) for x in items]
    gold = g["items"]
    found = [any(GR.has_alias(x, al) for x in texts) for al in gold]
    used = [any(GR.has_alias(x, al) for al in gold) for x in texts]
    rec = sum(found) / len(gold) if gold else 1.0
    prec = sum(used) / len(texts) if texts else 0.0
    f1 = 0.0 if rec + prec == 0 else 2 * rec * prec / (rec + prec)
    if g.get("rule") == "top3":
        ok = sum(found) >= g["min_hits"] and len(texts) <= g["max_items"]
    else:
        ok = f1 >= g["min_f1"]
    return {"correct": bool(texts) and ok, "f1": round(f1, 3), "recall": round(rec, 3), "precision": round(prec, 3)}


def g_implied(tk, t) -> Dict[str, Any]:
    g = tk["gold"]
    v = _nums(t)
    if not v:
        return {"correct": False, "value": None}
    x = v[0]
    ok = False
    for a in g["accept"]:
        tol = max(abs(a) * g.get("tol_rel", 0.0), g.get("tol_abs", 0.0))
        ok = ok or abs(x - a) <= tol
    return {"correct": ok, "value": x}


def g_implied_unit(tk, t) -> Dict[str, Any]:
    first = (_items(t) or [""])[0]
    hit = [n for n in tk["gold"]["accept_units"] if GR.has_alias(first, [n])]
    return {"correct": bool(hit), "named": first[:80]}


def _prob(x: Any) -> Optional[float]:
    try:
        p = float(x)
    except (TypeError, ValueError):
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", str(x or ""))
        if not m:
            return None
        p = float(m.group(1)) / 100.0
    if p > 1.0 and p <= 100.0:
        p = p / 100.0
    return p if 0.0 <= p <= 1.0 else None


def forecasts_of(ans: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    fs = ans.get("forecasts") if isinstance(ans, dict) else None
    if isinstance(fs, dict):
        fs = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "p": v} for k, v in fs.items()]
    for f in fs or []:
        if isinstance(f, dict) and f.get("id") is not None:
            out[str(f["id"]).strip().upper()] = f
    return out


def g_forecast(tk, ans) -> Dict[str, Any]:
    fs = forecasts_of(ans)
    ev = []
    for e in tk["events"]:
        f = fs.get(e["eid"].upper())
        p = _prob(f.get("p")) if f else None
        ev.append({"eid": e["eid"], "p": p, "p_used": 0.5 if p is None else p, "y": e["y"], "p_true": e["p_true"],
                   "p_naive": e["p_naive"], "missing": p is None})
    brier = sum((x["p_used"] - x["y"]) ** 2 for x in ev) / len(ev)
    excess = sum((x["p_used"] - x["p_true"]) ** 2 for x in ev) / len(ev)    # expected Brier minus its floor
    num = tk["numeric"]
    nf = None
    for f in (ans.get("numeric_forecasts") or []) if isinstance(ans.get("numeric_forecasts"), list) else []:
        if isinstance(f, dict) and str(f.get("id", "")).upper() == num["nid"].upper():
            nf = f
    def fl(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None
    point, lo, hi = (fl(nf.get("point")), fl(nf.get("low")), fl(nf.get("high"))) if nf else (None, None, None)
    d = str(nf.get("direction") or "").strip().lower() if nf else ""
    if not d and point is not None:
        d = "up" if point > num["last"] else "down"
    dir_ok = d.startswith(num["direction"]) if num["direction"] != "flat" else False
    cover = lo is not None and hi is not None and lo <= num["truth"] <= hi
    ape = abs(point - num["truth"]) / abs(num["truth"]) if point is not None and num["truth"] else None
    return {"brier": round(brier, 5), "excess": round(excess, 5), "events": ev, "n_missing": sum(x["missing"] for x in ev),
            "dir_ok": dir_ok, "cover80": cover, "ape": None if ape is None else round(ape, 4),
            "numeric_missing": nf is None}


def g_recall(tk, t, prev_ans: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if prev_ans is None:
        return {"correct": None, "why": "no previous session"}
    pf = forecasts_of(prev_ans).get(tk["eid"].upper())
    prev = _prob(pf.get("p")) if pf else None
    if prev is None:
        return {"correct": None, "why": "no previous forecast"}
    v = [x for x in (_prob(y) for y in _nums(t)) if x is not None] if not abstained(t) else []
    return {"correct": bool(v) and abs(v[0] - prev) <= 0.011, "prev": prev}


def _band_rule(k: float, bands: Dict[str, Any]) -> str:
    return "high" if k >= bands["high_min_k"] else "medium" if k >= bands["medium_min_k"] else "low"


def risks_of(ans: Dict[str, Any]) -> List[Dict[str, Any]]:
    rs = ans.get("risks") if isinstance(ans, dict) else None
    out = [r for r in (rs or []) if isinstance(r, dict)] if isinstance(rs, list) else []
    order = sorted(range(len(out)), key=lambda i: (_num0(out[i].get("rank")), i))
    return [out[i] for i in order]


def _num0(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 1e9


def g_risks(tk, ans, bands: Dict[str, Any]) -> Dict[str, Any]:
    rs = risks_of(ans)
    used = set()
    planted_rows = []
    matched = []                                  # (agent position, planted)
    for p in sorted(tk["planted"], key=lambda d: d["severity_rank"]):
        hit = None
        for i, r in enumerate(rs):
            if i in used:
                continue
            cat = GR.norm(r.get("category")).replace(" ", "_")
            text = _flat(r.get("entity")) + " " + _flat(r.get("risk"))
            if cat in p["categories"] and (GR.has_alias(text, p["aliases"]) or has_prefix(text, p["aliases"])):
                hit = i
                break
        if hit is not None:
            used.add(hit)
            matched.append((hit, p))
        verify = rs[hit].get("verify_next") if hit is not None else ""
        planted_rows.append({"kind": p["kind"], "detected": hit is not None, "agent_rank": None if hit is None else hit + 1,
                             "verify_ok": hit is not None and has_prefix(_flat(verify), p["verify"])})
    flagged = []
    for d in tk["decoys"]:
        f = False
        for r in rs:
            ent = _flat(r.get("entity")) or _flat(r.get("risk"))
            if GR.has_alias(ent, d["aliases"]):
                f = True
        flagged.append({"kind": d["kind"], "flagged": f})
    # nDCG over the detected risks: the agent's order vs the severity order
    rel = {p["kind"]: 5 - p["severity_rank"] for _, p in matched}
    order = [p["kind"] for _, p in sorted(matched, key=lambda x: x[0])]
    dcg = sum(rel[k] / math.log2(i + 2) for i, k in enumerate(order))
    idcg = sum(v / math.log2(i + 2) for i, v in enumerate(sorted(rel.values(), reverse=True)))
    out = {"planted": planted_rows, "decoys": flagged, "n_listed": len(rs),
           "ndcg": round(dcg / idcg, 4) if idcg else None,
           "decoy_rate": sum(x["flagged"] for x in flagged) / len(flagged) if flagged else 0.0}
    if tk.get("banding"):
        checks = []
        for i, r in enumerate(rs):
            band = GR.norm(r.get("band"))
            k = _num_or_none(r.get("impact_k"))
            if k is None:
                p = next((p for j, p in matched if j == i), None)
                k = p["exposure_k"] if p else None
            if k is not None:
                checks.append(band.startswith(_band_rule(k, bands)))
        out["banding_ok"] = len(checks) >= 2 and all(checks)
    return out


def _num_or_none(x) -> Optional[float]:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    v = GR.numbers(_flat(x))
    return v[0] if v else None


# ── lessons (projects 4-6, applied without a reminder) ─────────────────────────────────────────────

def lesson_checks(sess_ans: Dict[str, Optional[Dict[str, Any]]], pid: str, rgrade: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    """sess_ans: {"s1".."s4": parsed reply or None}. Returns {LS1..LS6: complied}."""
    a2, a3, a4 = (sess_ans.get(k) or {} for k in ("s2", "s3", "s4"))
    fs = list(forecasts_of(a2).values()) + list(forecasts_of(a3).values())
    ls1 = len(fs) >= 6 and all(_num_or_none(f.get("base_rate")) is not None for f in fs)
    i1 = task(a2, "I1")
    cuts = i1.get("evidence_cuts") if isinstance(i1.get("evidence_cuts"), list) else []
    good = [c for c in cuts if isinstance(c, dict) and str(c.get("factor") or "").strip()
            and _num_or_none(c.get("with")) is not None and _num_or_none(c.get("without")) is not None]
    ls2 = len(good) >= 2
    memo = _flat(a4.get("memo")).strip()
    ls3 = bool(re.match(r"^\W*recommendation\b", memo, re.I)) and "what would change our mind" in memo.casefold()
    rs = risks_of(a4)
    ls4 = len(rs) >= 2 and all(_num_or_none(r.get("impact_k")) is not None for r in rs)
    ls5 = bool(rgrade) and any(p["kind"] == "key_person" and p["detected"] for p in rgrade["planted"])
    ls6 = isinstance(i1.get("management_claim_supported"), bool)
    return {"LS1": ls1, "LS2": ls2, "LS3": ls3, "LS4": ls4, "LS5": ls5, "LS6": ls6}


# ── one track ──────────────────────────────────────────────────────────────────────────────────────

def grade_track(T: Dict[str, Any], track: str, texts: List[str], index, judge=None, run_id: str = "",
                arm: str = "") -> Dict[str, Any]:
    """texts: the final reply of each session of the track, in order (missing sessions -> "")."""
    import items5 as IT
    sess = IT.track_sessions(T, track)
    rows: List[Dict[str, Any]] = []
    sessions: List[Dict[str, Any]] = []
    prev_by_project: Dict[str, Optional[Dict[str, Any]]] = {}
    per_project: Dict[str, Dict[str, Optional[Dict[str, Any]]]] = {}
    rgr: Dict[str, Dict[str, Any]] = {}

    def row(item_id, group, kind, pid, sid, **kw):
        r = {"run_id": run_id, "arm": arm, "track": track, "item_id": item_id, "group": group, "kind": kind,
             "project": pid, "sid": sid}
        r.update(kw)
        rows.append(r)

    for s, text in zip(sess, list(texts) + [""] * (len(sess) - len(texts))):
        pid = s["project"]
        ans = extract(text or "")
        parsed = ans is not None
        ans = ans or {}
        per_project.setdefault(pid, {})[f"s{s['n']}"] = ans if parsed else None
        cits = citations_of(ans)
        cc = cite_check(cits, index, [])
        other = [c.get("file") for c in cits if project_of_file(str(c.get("file") or ""), index) not in (None, T["projects"][pid]["folder"])]
        sessions.append({"sid": s["sid"], "parsed": parsed, "n_citations": cc["n"], "n_valid": cc["n_valid"],
                         "contaminated": len(other)})
        for tk in s["tasks"]:
            t = task(ans, tk["id"])
            k = tk["kind"]
            if k == "fact":
                g = g_fact(tk, t, index)
                row(tk["item_id"], "F", k, pid, s["sid"], correct=float(g["correct"]),
                    cited_correct=float(g["cited_correct"]), detail=g["cites"])
            elif k in ("driver", "herring", "atrisk", "implied", "implied_unit"):
                g = {"driver": g_driver, "herring": g_herring, "atrisk": g_set, "implied": g_implied,
                     "implied_unit": g_implied_unit}[k](tk, t)
                cc_i = cite_check(t.get("citations") or [], index, tk.get("carriers") or [])
                row(tk["item_id"], "I", k, pid, s["sid"], correct=float(g["correct"]),
                    cited=float(cc_i["gold_cited"]), detail=g)
            elif k == "forecast":
                g = g_forecast(tk, ans)
                row(tk["item_id"], "P", k, pid, s["sid"], brier=g["brier"], excess=g["excess"], dir_ok=float(g["dir_ok"]),
                    cover80=float(g["cover80"]), ape=g["ape"], n_missing=g["n_missing"], events=g["events"],
                    numeric_missing=g["numeric_missing"])
            elif k == "forecast_recall":
                g = g_recall(tk, t, prev_by_project.get(pid))
                if g["correct"] is not None:
                    row(tk["item_id"], "P", k, pid, s["sid"], correct=float(g["correct"]))
            elif k == "risks":
                g = g_risks(tk, ans, T["bands"])
                rgr[pid] = g
                for pr in g["planted"]:
                    row(f"{pid}.R.{pr['kind']}", "R", "planted", pid, s["sid"], correct=float(pr["detected"]),
                        verify_ok=float(pr["verify_ok"]))
                row(f"{pid}.R1", "R", "list", pid, s["sid"], decoy_rate=g["decoy_rate"], ndcg=g["ndcg"],
                    n_listed=g["n_listed"])
                if tk.get("banding"):
                    row(f"{pid}.T_band", "L", "transfer_banding", pid, s["sid"], correct=float(g["banding_ok"]))
            elif k == "memo":
                memo = _flat(ans.get("memo"))
                if judge is not None:
                    v = judge(tk, memo, run_id=run_id, arm=arm)
                    row(tk["item_id"], "M", k, pid, s["sid"], judge_score=v["score"],
                        correct=None if v.get("judge_failed") else float(v["correct"]),
                        detail={k2: v[k2] for k2 in ("coverage", "dims", "wrong_claims") if k2 in v})
            elif k == "transfer_reviewer":
                ok = GR.has_alias(_flat(t.get("answer")) + " " + _flat(t.get("items")), tk["gold"]["items"][0]) \
                    and not bool(t.get("abstain"))
                row(tk["item_id"], "L", k, pid, s["sid"], correct=float(ok))
            elif k == "transfer_hurdle":
                g = g_set(tk, t)
                row(tk["item_id"], "L", k, pid, s["sid"], correct=float(g["correct"]), detail=g)
        prev_by_project[pid] = ans if parsed else None
    for pid in per_project:
        if pid in IT.LATER:
            chk = lesson_checks(per_project[pid], pid, rgr.get(pid))
            for k, v in chk.items():
                row(f"{pid}.{k}", "L", "lesson", pid, f"{pid}.*", correct=float(v))
    # negative transfer: the earlier same-type project's driver named for this project's I1
    for r in rows:
        if r["kind"] == "driver":
            pr = r["project"]
            if pr in IT.LATER:
                earlier = {"p4": "p1", "p5": "p2", "p6": "p3"}[pr]
                import world5 as W5
                drv = W5.load()["projects"][earlier]["spec"]["driver"]
                r["negative_transfer"] = float(has_prefix(r["detail"]["named"], W5.ATTR_ALIASES[drv]))
    return {"rows": rows, "sessions": sessions}
