"""cg209 - a scripted Claude that answers the Overview's prompts FROM THE ANSWER KEY.

It plays a perfect reader (every `read` of the key whose words are in the piece it is given is
answered, quote and all), plus the deliberate WRONG answers of the key's `injections`: so what the
Overview's own checks do with a wrong answer is scored. It makes no network call.

    fake = FakeClaude(key, inject=True)
    BD.collect(S, fake, max_calls=40)
    fake.injected     # [{id, kind, file}] the wrong answers it sent
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Tuple

_WHERE = re.compile(r'Document: "(.*?) · part (\d+) of (\d+) · from character ([\d,]+)"')


def _piece(prompt: str) -> Tuple[str, str]:
    m = re.search(r"<document-([0-9a-f]+)>\n(Document: .*?)\n\n(.*?)\n</document-\1>", prompt, re.S)
    if not m:
        return "", ""
    w = _WHERE.match(m.group(2))
    return (w.group(1) if w else ""), m.group(3)


def quote_of(piece: str, needle: str) -> str:
    """The line of `piece` that holds `needle`; a long line is cut to its sentence."""
    i = piece.find(needle)
    if i < 0:
        return ""
    ls = piece.rfind("\n", 0, i) + 1
    le = piece.find("\n", i)
    le = len(piece) if le < 0 else le
    line = piece[ls:le]
    if len(line) <= 300:
        return line.strip()
    s = max(ls, piece.rfind(". ", ls, i) + 2 if piece.rfind(". ", ls, i) >= 0 else ls)
    e = piece.find(". ", i + len(needle), le)
    e = le if e < 0 else e + 1
    return piece[s:e].strip()


def quote_of_response(piece: str, needle: str) -> str:
    """cg242: in a request list's pairs a perfect reader quotes only a RESPONSE line (never a request), cut to its
    sentence, without the label."""
    for ln in piece.splitlines():
        if ln.startswith("RESPONSE:") and needle in ln:
            body = ln[len("RESPONSE:"):].strip()
            if len(body) <= 300:
                return body
            i = body.find(needle)
            s0 = body.rfind(". ", 0, i) + 2 if body.rfind(". ", 0, i) >= 0 else 0
            e0 = body.find(". ", i + len(needle))
            return body[s0:(len(body) if e0 < 0 else e0 + 1)].strip()
    return ""


class FakeClaude:
    def __init__(self, key: Dict[str, Any], inject: bool = True) -> None:
        self.key, self.inject = key, inject
        self.by_file: Dict[str, List[Dict[str, Any]]] = {}
        for r in key["reads"]:
            self.by_file.setdefault(r["file"], []).append(r)
        self.inj_by_file: Dict[str, List[Dict[str, Any]]] = {}
        for r in key["injections"]:
            self.inj_by_file.setdefault(r["file"], []).append(r)
        self.calls = 0
        self.prompts: List[str] = []
        self.injected: List[Dict[str, Any]] = []
        self.asked_files: List[str] = []

    def _answer(self, qid: str, ans: Dict[str, Any], quote: str) -> Dict[str, Any]:
        if qid.startswith("t_"):
            return {"id": qid, "fields": ans["fields"], "quote": quote}
        out = {"id": qid, "value": ans.get("value"), "unit": ans.get("unit"), "period": ans.get("period"),
               "basis": ans.get("basis"), "scope": ans.get("scope"), "date": ans.get("date"),
               "name": ans.get("name"), "role": ans.get("role"), "org": ans.get("org"), "quote": quote}
        if qid == "key_people":
            out["name"] = ans.get("value")
        return out

    def __call__(self, prompt: str, model: str, budget: float):
        self.calls += 1
        self.prompts.append(prompt)
        if "<facts-" in prompt:
            return self._summary(prompt), {"cost_usd": 0.0}
        if "<listed-" in prompt:                         # a follow-up: the first pass gave every row
            return json.dumps({"answers": []}), {"cost_usd": 0.0}
        name, piece = _piece(prompt)
        self.asked_files.append(name)
        out: List[Dict[str, Any]] = []
        seen = set()
        qa = "\nREQUEST: " in piece or "] REQUEST: " in piece          # cg242: a request list's pairs
        pick = quote_of_response if qa else quote_of
        for r in self.by_file.get(name, []):
            q = pick(piece, r["needle"])
            if not q:
                continue
            k = (r["qid"], json.dumps(r["ans"], sort_keys=True), q)
            if k in seen:
                continue
            seen.add(k)
            out.append(self._answer(r["qid"], r["ans"], q))
        if self.inject:
            for r in self.inj_by_file.get(name, []):
                q = quote_of(piece, r["needle"])
                if not q:
                    continue
                ans = dict(r["ans"])
                out.append(self._answer(r["qid"], ans, ans.get("quote") or q))
                self.injected.append({"id": r["id"], "kind": r["kind"], "file": name, "wrong": r["wrong"]})
        return json.dumps({"answers": out}), {"cost_usd": 0.0}

    @staticmethod
    def _summary(prompt: str) -> str:
        facts: Dict[str, Dict[str, Any]] = {}
        for ln in prompt.splitlines():
            if ln.startswith('{"id": "f'):
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                facts.setdefault(str(d.get("fact")), d)
        name, what = facts.get("Company"), facts.get("What it does")
        if not name:
            return json.dumps({"sentences": []})
        text = f"{name['value']} makes {what['value']}." if what else f"{name['value']}."
        ids = [name["id"]] + ([what["id"]] if what else [])
        return json.dumps({"sentences": [{"text": text[:160], "facts": ids}]})
