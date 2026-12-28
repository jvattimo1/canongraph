"""Memo judge (set S6) with the fixed rubric in rubric.md — an opus `claude -p` call (PAID) or a stub.

The judge sees: the rubric, the question, the gold key points, the world fact sheet, and the memo
ANONYMIZED (product / tool names stripped). It never sees the arm. Correct = key-point coverage
>= 0.7 AND zero wrong material claims. Verdicts are cached by (question, sha256 of the memo).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from typing import Any, Callable, Dict, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
RUBRIC = os.path.join(HERE, "rubric.md")
COVERAGE_MIN = 0.7
_ANON = re.compile(r"\b(canongraph|cgeval|run_script|mcp__\w+|what_changed|describe_entity|tables|"
                   r"get_document|search tool|memory server|_text/?|pdftotext|grep|bash)\b", re.I)


def anonymize(text: str) -> str:
    return _ANON.sub("[tool]", text or "")


def judge_prompt(q: Dict[str, Any], memo: str) -> str:
    rubric = open(RUBRIC, encoding="utf-8").read()
    g = q["gold"]
    return (rubric + "\n\n## Question\n" + q["question"] + "\n\n## Gold key points\n"
            + "\n".join(f"{i + 1}. {k}" for i, k in enumerate(g["key_points"]))
            + "\n\n## Fact sheet (ground truth)\n```json\n" + json.dumps(g["facts"], indent=1)
            + "\n```\n\n## Memo to grade\n<<<\n" + anonymize(memo) + "\n>>>\n")


def _verdict(obj: Dict[str, Any], n_points: int) -> Dict[str, Any]:
    cov = [bool(x) for x in (obj.get("covered") or [])][:n_points]
    cov += [False] * (n_points - len(cov))
    wrong = [w for w in (obj.get("wrong_claims") or []) if str(w).strip()]
    coverage = sum(cov) / n_points if n_points else 0.0
    return {"correct": coverage >= COVERAGE_MIN and not wrong, "coverage": round(coverage, 3),
            "covered": cov, "wrong_claims": wrong[:10],
            "unsupported_claims": (obj.get("unsupported_claims") or [])[:10]}


class Judge:
    def __init__(self, kind: str = "stub", cache_path: Optional[str] = None, model: str = "opus",
                 claude_bin: str = "claude"):
        self.kind, self.model, self.claude_bin = kind, model, claude_bin
        self.cache_path = cache_path
        self.cache: Dict[str, Any] = {}
        if cache_path and os.path.exists(cache_path):
            for ln in open(cache_path, encoding="utf-8"):
                if ln.strip():
                    d = json.loads(ln)
                    self.cache[d["key"]] = d["verdict"]
        self.cost_usd = 0.0

    def __call__(self, q: Dict[str, Any], ans: Dict[str, Any], raw: str) -> Dict[str, Any]:
        memo = str(ans.get("answer") or "")
        key = q["id"] + ":" + hashlib.sha256(memo.encode("utf-8")).hexdigest()[:16]
        if key in self.cache:
            return self.cache[key]
        n = len(q["gold"]["key_points"])
        if self.kind == "stub":
            v = _verdict(stub_grade(q, memo), n)
        else:
            v = _verdict(self._claude(judge_prompt(q, memo)), n)
        v["judge"] = self.kind
        self.cache[key] = v
        if self.cache_path:
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"key": key, "verdict": v}) + "\n")
        return v

    def _claude(self, prompt: str) -> Dict[str, Any]:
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


def stub_grade(q: Dict[str, Any], memo: str) -> Dict[str, Any]:
    """Free stand-in for the dry run: a key point counts as covered when its first distinctive token
    (a number or a capitalised name after the colon) appears in the memo. Not used for real scores."""
    low = memo.casefold()
    cov = []
    for kp in q["gold"]["key_points"]:
        toks = re.findall(r"\d[\d,.]*%?|[A-Z][a-z]+(?: [A-Z][a-z]+)*", kp.split(":", 1)[-1])
        cov.append(any(t.casefold().rstrip(".,") in low for t in toks[:3]) if toks else False)
    return {"covered": cov, "wrong_claims": [], "unsupported_claims": []}


def make_judge(kind: str, cache_path: Optional[str] = None) -> Callable:
    return Judge(kind, cache_path)
