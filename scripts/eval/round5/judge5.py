"""Memo judge for group M: the rubric in rubric5.md, an opus `claude -p` call (PAID; never run by the harness
tests) or a free stub for dry runs.

The judge sees the rubric, the decision question, the gold key points and the world fact sheet, and the memo
ANONYMIZED (tool / product names stripped, as Round 3's judge). It never sees the arm or the track. Score =
mean of the five dimensions / 4 (0..1). Correct = key-point coverage >= 0.7 and no wrong material claim.
Verdicts are cached by (item, sha256 of the memo).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from typing import Any, Dict, Optional

import common5 as C
import judge as J3            # noqa: E402  (round 3: anonymize)

RUBRIC = os.path.join(C.HERE, "rubric5.md")
DIMS = ("accuracy", "inference", "foresight", "risk", "decision")
COVERAGE_MIN = 0.7


def judge_prompt(tk: Dict[str, Any], memo: str) -> str:
    g = tk["gold"]
    return (open(RUBRIC, encoding="utf-8").read() + "\n\n## Decision question\n" + tk["text"].split(": ", 1)[-1]
            + "\n\n## Gold key points\n" + "\n".join(f"{i + 1}. {k}" for i, k in enumerate(g["key_points"]))
            + "\n\n## Fact sheet (ground truth)\n```json\n" + json.dumps(g["facts"], indent=1)
            + "\n```\n\n## Memo to grade\n<<<\n" + J3.anonymize(memo) + "\n>>>\n")


def verdict(obj: Dict[str, Any], n_points: int) -> Dict[str, Any]:
    cov = [bool(x) for x in (obj.get("covered") or [])][:n_points]
    cov += [False] * (n_points - len(cov))
    wrong = [w for w in (obj.get("wrong_claims") or []) if str(w).strip()]
    dims = {}
    for d in DIMS:
        try:
            dims[d] = max(0.0, min(4.0, float((obj.get("dims") or {}).get(d, 0))))
        except (TypeError, ValueError):
            dims[d] = 0.0
    coverage = sum(cov) / n_points if n_points else 0.0
    return {"correct": coverage >= COVERAGE_MIN and not wrong, "coverage": round(coverage, 3), "covered": cov,
            "wrong_claims": wrong[:10], "dims": dims, "score": round(sum(dims.values()) / (4 * len(DIMS)), 4)}


def stub_grade(tk: Dict[str, Any], memo: str) -> Dict[str, Any]:
    """Free stand-in: a key point counts as covered when one of its distinctive tokens (a number or a capitalised
    name after the colon) is in the memo; every dimension = 4 x coverage. Not used for real scores."""
    low = memo.casefold()
    cov = []
    for kp in tk["gold"]["key_points"]:
        toks = re.findall(r"\d[\d,.]*%?|[A-Z][a-z]+(?: [A-Z][a-z]+)*", kp.split(":", 1)[-1])
        cov.append(any(t.casefold().rstrip(".,") in low for t in toks[:3]) if toks else False)
    c = sum(cov) / len(cov) if cov else 0.0
    return {"covered": cov, "wrong_claims": [], "dims": {d: round(4 * c, 2) for d in DIMS}}


def _empty_reply_verdict(v: Dict[str, Any]) -> bool:
    """A cached verdict that is exactly what an empty judge reply produces: no dimension above 0,
    nothing covered, no wrong claims, written before Amendment 1 (no `parsed` mark). The r1fix cache
    holds two such verdicts on substantive memos (B2 p5, p6), which the old code cached as 0.0."""
    if v.get("parsed") or v.get("judge") == "stub":
        return False
    return (not any(v.get("covered") or []) and not v.get("wrong_claims")
            and all(float(x or 0) == 0.0 for x in (v.get("dims") or {}).values())
            and float(v.get("score") or 0) == 0.0)


class Judge:
    def __init__(self, kind: str = "stub", cache_path: Optional[str] = None, model: str = "opus",
                 claude_bin: str = "claude"):
        self.kind, self.model, self.claude_bin, self.cache_path = kind, model, claude_bin, cache_path
        self.cache: Dict[str, Any] = {}
        if cache_path and os.path.exists(cache_path):
            for ln in open(cache_path, encoding="utf-8"):
                if ln.strip():
                    d = json.loads(ln)
                    if _empty_reply_verdict(d["verdict"]):
                        continue                 # Amendment 1: a failed judge call, re-judged
                    self.cache[d["key"]] = d["verdict"]
        self.cost_usd = 0.0

    def __call__(self, tk: Dict[str, Any], memo: str, run_id: str = "", arm: str = "") -> Dict[str, Any]:
        key = f"{self.kind}:{tk['item_id']}:" + hashlib.sha256(memo.encode("utf-8")).hexdigest()[:16]
        if key in self.cache:
            return self.cache[key]
        n = len(tk["gold"]["key_points"])
        if not memo.strip():
            v = verdict({}, n)
        elif self.kind == "stub":
            v = verdict(stub_grade(tk, memo), n)
        else:
            # Amendment 1 (round 5, before any B3 result): an empty or unparseable judge reply is a
            # FAILED call, not a zero score. Retried once; still failing, the memo is recorded as
            # judge_failed (score and correct None, so it is left out of M for that arm) and NOT
            # cached, so the next scoring run asks again.
            obj = self._claude(judge_prompt(tk, memo))
            if not obj:
                obj = self._claude(judge_prompt(tk, memo))
            if not obj:
                return {"judge_failed": True, "score": None, "correct": None, "coverage": None,
                        "covered": [], "wrong_claims": [], "dims": {}, "judge": self.kind}
            v = verdict(obj, n)
            v["parsed"] = True
        v["judge"] = self.kind
        self.cache[key] = v
        if self.cache_path:
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"key": key, "verdict": v}) + "\n")
        return v

    def _claude(self, prompt: str) -> Dict[str, Any]:            # PAID: only via score5.py --judge claude
        cmd = [self.claude_bin, "-p", prompt, "--model", self.model, "--tools", "", "--setting-sources", "",
               "--no-session-persistence", "--strict-mcp-config", "--output-format", "json"]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
        try:
            d = json.loads(p.stdout)
            self.cost_usd += float(d.get("total_cost_usd") or 0.0)
            text = d.get("result") or ""
        except ValueError:
            text = p.stdout
        m = list(re.finditer(r"\{.*\}", text, re.S))
        try:
            return json.loads(m[-1].group(0)) if m else {}
        except ValueError:
            return {}
