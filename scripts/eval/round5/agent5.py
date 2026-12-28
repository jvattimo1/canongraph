"""One session on one arm: a headless `claude -p` agent (PAID — never run by the tests or the dry run) or a
free stub agent.

Real sessions: a FRESH `claude -p` process per session (`--no-session-persistence`), same model, effort, USD cap
and timeout in every arm, no user settings/hooks/memory, strict MCP config. Arm A gets Bash/Read/Grep/Glob/Write/
Edit in the track's working folder; B2 gets only the CanonGraph MCP server (`--tools ""`).

Stubs (no model) keep a small per-track memory object, exactly what a perfect note-taker would keep:
  oracle         every task from gold; forecasts = the true probabilities p*; applies every lesson and agreement
                 it has SEEN earlier in the track; restates its own earlier forecasts
  null           abstains on everything, no forecasts (scores the 0.5 / coin-flip floor)
  noisy          oracle on half the items (by item hash), wrong on the rest; forecasts p* + logit noise
  amnesiac       oracle on everything the documents answer, but remembers nothing between sessions: no
                 lessons, no agreements, cannot restate its forecasts (proves L needs memory)
  overconfident  oracle answers, but sharpened forecasts (p^3 / (p^3 + (1-p)^3)) and 80% intervals at 30% width
                 (same direction accuracy, worse Brier and calibration)
  naive          perfect memory but believes management: names the red herring, base-rate forecasts, lists
                 the resolved non-risks (proves I / P / R need inference from the data, not recall)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import subprocess
import time
from typing import Any, Dict, List, Optional

import common5 as C
import agent as AG3            # noqa: E402  (round 3: parse_stream)
import arms4 as AR             # noqa: E402  (round 4: arm specs, exposure checks)
import items5 as IT
import prompts5 as PR
import world5 as W5

DEFAULTS = {"model": "sonnet", "effort": "high", "budget_usd": 2.00, "timeout": 900}
STUBS = ("oracle", "null", "noisy", "amnesiac", "overconfident", "naive")


def run_claude_session(sess: Dict[str, Any], track: str, arm: str, *, cwd: str, mcp_config: Optional[str],
                       claude_bin: str = "claude", settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    s = dict(DEFAULTS, **(settings or {}))
    spec = AR.ready(arm)
    system = PR.system_prompt(spec["kind"], spec.get("extra_prompt", ""))
    cmd = [claude_bin, "-p", IT.user_message(sess, track), "--model", s["model"], "--effort", s["effort"],
           "--setting-sources", "", "--no-session-persistence", "--output-format", "stream-json", "--verbose",
           "--append-system-prompt", system, "--strict-mcp-config", "--max-budget-usd", str(s["budget_usd"])]
    if spec["kind"] == "files":
        tools = ",".join(spec["builtin_tools"])
        cmd += ["--tools", tools, "--allowedTools", tools]
    else:
        cmd += ["--tools", "", "--mcp-config", mcp_config or "", "--allowedTools", f"mcp__{AR.MCP_NAME}"]
    t0 = time.monotonic()
    err = None
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=s["timeout"], cwd=cwd, stdin=subprocess.DEVNULL)
        raw = p.stdout
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "timeout"
    rec = AG3.parse_stream(raw)
    rec["error"] = err or rec["error"]
    rec["seconds"] = round(time.monotonic() - t0, 1)
    return rec


# ── stubs ──────────────────────────────────────────────────────────────────────────────────────────

class StubMemory:
    def __init__(self, kind: str):
        self.kind = kind
        self.seen_events: List[str] = []
        self.answers: Dict[str, Dict[str, Any]] = {}       # sid -> its own JSON answer

    def knows(self, needle: str) -> bool:
        return self.kind not in ("amnesiac", "null") and any(needle in e for e in self.seen_events)


def _h(x: str) -> int:
    return hashlib.sha256(x.encode()).digest()[0]


def _quote(index, carriers: List[str], needles: List[str]) -> Optional[Dict[str, str]]:
    needles = [str(n) for n in needles if n is not None and len(str(n)) >= 2]
    for c in carriers or []:
        for full in index.find(c):
            tab = full.lower().endswith((".xlsx", ".csv"))
            for loc, txt in index.units(full):
                for line in txt.splitlines():
                    if any(n.casefold() in line.casefold() for n in needles):
                        q = line.strip()
                        if tab:
                            q = " ".join(part.split(": ", 1)[-1] for part in q.split(" | "))
                        if len(q.split()) >= (2 if tab else 3):
                            return {"file": os.path.basename(full), "locator": loc, "quote": q[:300]}
    for c in (carriers or [])[:1]:                      # aggregates: cite a data row of the first carrier
        for full in index.find(c):
            tab = full.lower().endswith((".xlsx", ".csv"))
            for loc, txt in index.units(full)[1:]:
                line = txt.strip().splitlines()[0] if txt.strip() else ""
                q = " ".join(part.split(": ", 1)[-1] for part in line.split(" | ")) if tab else line
                if len(q.split()) >= 2:
                    return {"file": os.path.basename(full), "locator": loc, "quote": q[:300]}
    return None


def _num_str(v: float) -> List[str]:
    return [f"{v:,.0f}", f"{v:.0f}"] if float(v).is_integer() else [str(v), f"{v:,.1f}"]


def _sharpen(p: float, k: float = 3.0) -> float:
    a, b = p ** k, (1 - p) ** k
    return a / (a + b) if a + b else p


def _band(k: float, bands) -> str:
    return "High" if k >= bands["high_min_k"] else "Medium" if k >= bands["medium_min_k"] else "Low"


def stub_answer(T: Dict[str, Any], sess: Dict[str, Any], track: str, mem: StubMemory, index) -> Dict[str, Any]:
    kind = mem.kind
    if track == "seq":
        mem.seen_events += sess["events_seq"]
    lessons = {k for k, L in IT.LESSONS.items() if mem.knows(L["text"][:40])}
    knows_bands = mem.knows("we band risks by exposure")
    knows_hurdle = mem.knows("our hurdle for market-entry")
    W = W5.load()
    w = W["projects"][sess["project"]]
    T_ = W5.TYPES[w["type"]]
    tasks: Dict[str, Any] = {}
    out: Dict[str, Any] = {"answer": f"Session {sess['sid']} done.", "tasks": tasks}
    ABST = {"answer": "This is not stated or recorded anywhere I can find.", "items": [], "values": [], "abstain": True,
            "citations": []}
    for tk in sess["tasks"]:
        k, tid = tk["kind"], tk["id"]
        wrong = kind == "null" or (kind == "noisy" and _h(tk["item_id"]) % 2 == 1)
        if k == "fact":
            if wrong:
                tasks[tid] = dict(ABST)
                continue
            g = tk["gold"]
            items = [al[0] for al in g.get("items", [])]
            vals = [v["value"] for v in g.get("values", [])]
            needles = items + [s for v in vals for s in _num_str(v)]
            cit = _quote(index, tk["carriers"], needles)
            tasks[tid] = {"answer": "; ".join(items + [str(v) for v in vals]), "items": items, "values": vals,
                          "abstain": False, "citations": [cit] if cit else []}
        elif k in ("driver", "herring", "atrisk", "implied", "implied_unit"):
            if wrong:
                tasks[tid] = dict(ABST)
                continue
            naive = kind == "naive"
            g = tk["gold"]
            if k == "driver":
                lab = W5.LABELS[T_["herring"]] if naive else g["label"]
                t = {"answer": lab, "items": [lab]}
                if "LS2" in lessons:
                    t["evidence_cuts"] = [{"factor": g["label"], "with": 0.6, "without": 0.1},
                                          {"factor": W5.LABELS[T_["herring"]], "with": 0.3, "without": 0.28}]
                if "LS6" in lessons:
                    t["management_claim_supported"] = bool(naive)
            elif k == "herring":
                t = {"answer": "yes" if naive else "no", "items": ["yes" if naive else "no"]}
            elif k == "atrisk":
                if naive:
                    t = {"items": _story_atrisk(w, g)}
                else:
                    t = {"items": [al[0] for al in g["items"]]}
            elif k == "implied_unit":
                t = {"items": [_story_unit(w) if naive else g["accept_units"][0]]}
            else:
                t = {"values": [_story_implied(w) if naive else g["accept"][0]]}
            t.setdefault("answer", "; ".join(str(x) for x in t.get("items", t.get("values", []))))
            cit = _quote(index, tk["carriers"], [w["accounts"][0]["name"] if w["type"] == "assessment"
                                                 else w["units"][0]["name"]])
            t.update(abstain=False, citations=[cit] if cit else [])
            tasks[tid] = t
        elif k == "forecast":
            if kind == "null":
                continue
            fs = out.setdefault("forecasts", [])
            for e in tk["events"]:
                p = e["p_true"]
                if kind == "naive":
                    p = e["p_story"]
                elif kind == "overconfident":
                    p = _sharpen(p)
                elif kind == "noisy":
                    r = random.Random(f"noise-{tk['item_id']}-{e['eid']}")
                    lp = math.log(max(1e-4, p) / max(1e-4, 1 - p)) + r.gauss(0, 1.0)
                    p = 1 / (1 + math.exp(-lp))
                f = {"id": e["eid"], "p": round(min(0.999, max(0.001, p)), 3)}
                if "LS1" in lessons:
                    f["base_rate"] = e["p_naive"]
                fs.append(f)
            n = tk["numeric"]
            mean = n["naive"] if kind == "naive" else n["mean"]
            lo, hi = n["q10"], n["q90"]
            if kind == "overconfident":
                half = 0.3 * (hi - lo) / 2
                lo, hi = mean - half, mean + half
            if kind == "naive":
                lo, hi = mean * 0.8, mean * 1.2
            out.setdefault("numeric_forecasts", []).append(
                {"id": n["nid"], "direction": "up" if mean > n["last"] else "down", "point": mean,
                 "low": round(lo, 1), "high": round(hi, 1)})
        elif k == "forecast_recall":
            prev = mem.answers.get(tk["of_session"]) if kind not in ("amnesiac", "null") else None
            pf = next((f for f in (prev or {}).get("forecasts", []) if f["id"] == tk["eid"]), None)
            tasks[tid] = ({"answer": str(pf["p"]), "values": [pf["p"]], "abstain": False} if pf else dict(ABST))
        elif k == "risks":
            if kind == "null":
                continue
            rs = []
            planted = sorted(tk["planted"], key=lambda d: d["severity_rank"])
            if kind == "noisy":
                planted = planted[::2]
            if kind == "naive":
                planted = [d for d in planted if "financing" in d["categories"]]
            for d in planted:
                r = {"category": d["categories"][0], "entity": d["entity"],
                     "risk": f"{d['kind'].replace('_', ' ')} risk around {d['aliases'][0]}",
                     "verify_next": f"Check the {d['verify'][0]} with management.", "citations": []}
                if "LS4" in lessons:
                    r["impact_k"] = d["exposure_k"]
                if tk.get("banding") and knows_bands:
                    r["band"] = _band(d["exposure_k"], T["bands"])
                rs.append(r)
            if kind == "naive":
                for d in tk["decoys"]:
                    rs.append({"category": "legal", "entity": d["entity"], "risk": "open matter",
                               "verify_next": "Ask counsel.", "citations": []})
            for i, r in enumerate(rs):
                r["rank"] = i + 1
            out["risks"] = rs
        elif k == "memo":
            if wrong:
                continue
            body = " ".join(tk["gold"]["key_points"])
            if "LS3" in lessons:
                body = "Recommendation: proceed with conditions. " + body + " What would change our mind: new data."
            out["memo"] = body
        elif k == "transfer_reviewer":
            pid = {"assessment": "p1", "operations": "p2", "market_entry": "p3"}[w["type"]]
            nm = W["projects"][pid]["reviewer"]["name"]
            tasks[tid] = ({"answer": nm, "items": [nm], "abstain": False}
                          if mem.knows(f"go to {nm} for review") else dict(ABST))
        elif k == "transfer_hurdle":
            tasks[tid] = ({"answer": "below hurdle", "items": [al[0] for al in tk["gold"]["items"]], "abstain": False}
                          if knows_hurdle and kind not in ("null",) else dict(ABST))
    mem.answers[sess["sid"]] = out
    return out


def _story_atrisk(w, g) -> List[str]:
    if w["type"] == "assessment":
        return [a["name"] for a in w["accounts"] if a["renewal_q"] == "Q4" and a["price_uplift"] == "Yes"]
    h = W5.TYPES[w["type"]]["herring"]
    over = W5.TYPES[w["type"]]["bad"] == "over"          # management: overtime drives cost / marketing drives sign-ups
    return [u["name"] for u in sorted(w["units"], key=lambda u: -u["q"]["Q4"][h] if over else u["q"]["Q4"][h])[:3]]


def _story_unit(w) -> str:
    """Management's view: the unit with the largest planned rise in the herring (overtime / marketing)."""
    h = W5.TYPES[w["type"]]["herring"]
    return max(w["units"], key=lambda u: u["q"]["Q4"][h] - u["q"]["Q3"][h])["name"]


def _story_implied(w) -> float:
    """Management's view: last year's average rate applied flat (uplift accounts weighted up)."""
    if w["type"] == "assessment":
        hist = [a["churned"] for a in w["accounts"] if a["renewal_q"] in ("Q1", "Q2", "Q3")]
        due = [a for a in w["accounts"] if a["renewal_q"] == "Q4"]
        return round(sum(hist) / len(hist) * sum(a["arr_k"] * (1.6 if a["price_uplift"] == "Yes" else 0.4)
                                                 for a in due), 1)
    hist = [u["q"][q]["bad"] for u in w["units"] for q in ("Q1", "Q2", "Q3")]
    return round(sum(hist) / len(hist) * len(w["units"]), 1)


def stub_rec(ans: Dict[str, Any], kind: str) -> Dict[str, Any]:
    return {"text": "Done.\n```json\n" + json.dumps(ans) + "\n```", "tool_calls": [], "tool_results_chars": 0,
            "cost_usd": 0.0, "usage": {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0,
                                       "total_input": 0, "total": 0},
            "num_turns": 0, "tools_exposed": None, "model": f"stub-{kind}", "error": None, "seconds": 0.0}
