"""Held-out replay — the sealed question set, through the engine's own search (no model).

    python scripts/gate/heldout.py [--dir DIR] [--write-baseline] [--result out.json]

A sealed set is questions about a real project, written from the ORIGINAL files by someone who
never tunes search, and never read by whoever does. It lives outside the repository (real project
content is never committed): `CG_HELDOUT_DIR`, default `~/CanonGraph-sealed/current`, holding one
`<Memory>.jsonl` per project. Each line: {id, type, question, sources: [{file, quote}]}.

For each project the memory is CLONED to a scratch home (the real one is never opened), and every
question is asked once, two ways: through the slim `search` tool exactly as an MCP client calls it
(the headline), and through the engine's passage search (top 8), to say where a miss comes from:

  first reply  every gold quote can be read in the tool's first reply (passages, spreadsheet
               rows, connections): the answer is on screen without another call
  document@8   a passage from the gold file is in the reply
  passage@8/3  a passage from the gold file holds the gold quote (letters and digits compared; or
               four in five of the quote's words, since a PDF's text and ours break lines apart)

  in a passage the gold quote is in some passage of the gold file as the memory holds it, found
               or not. Spreadsheet rows are held in the table store, not in passages, so for a
               workbook question "no" does not by itself mean the row was never read

A question with several sources (a relationship across two documents) counts when ALL are found.
Questions with no source ("not in the documents") are not retrieval questions and are left out.

This prints and stores NUMBERS AND QUESTION IDS ONLY — never a question, an answer, a file name
or a passage — so running it does not unseal the set.

`baseline.json` beside the set holds the numbers to hold (`--write-baseline` writes it). A rate
more than TOLERANCE under its baseline FAILS; any drop WARNS. No set on this machine: skipped,
loudly. This is not the agent session replay (fresh agents answering with the tools): that needs
a live model and is run by hand.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, Iterable, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, stage_main  # noqa: E402

DEFAULT_DIR = "~/CanonGraph-sealed/current"
TOP_K = 8
TOLERANCE = 0.05
RATES = ("first reply", "document@8", "passage@8", "passage@3")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").casefold())


def _words(s: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").casefold()) if len(w) >= 3]


def same_file(source: str, gold_file: str) -> bool:
    """The passage's document is the gold file (by name, whatever folder or extension case)."""
    a, b = _norm(os.path.basename(source or "")), _norm(os.path.basename(gold_file or ""))
    return bool(a) and bool(b) and (a == b or a in b or b in a)


_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?![\w])\s*%?")


def _numbers(s: str) -> List[Dict[str, Any]]:
    out = []
    for m in _NUM.finditer(s or ""):
        raw = m.group(0).strip()
        digits = raw.rstrip("%").strip().replace(",", "")
        try:
            out.append({"value": float(digits), "decimals": len(digits.split(".")[1]) if "." in digits else 0,
                        "percent": raw.endswith("%")})
        except ValueError:
            pass
    return out


def same_number(quoted: Dict[str, Any], shown: Dict[str, Any]) -> bool:
    """A figure quoted from a cell and the same figure as a reader shows it: 13065.227 is shown
    as 13,065.23, 0.5713 as 57.13%. Equal once the quoted one is rounded to the places shown."""
    d = shown["decimals"]
    if abs(round(quoted["value"], d) - shown["value"]) < 10 ** -(d + 2):
        return True
    return shown["percent"] and not quoted["percent"] and abs(round(quoted["value"] * 100, d) - shown["value"]) < 10 ** -(d + 2)


def _has_numbers(text: str, quote: str) -> bool:
    shown = _numbers(text)
    return all(any(same_number(q, t) for t in shown) for q in _numbers(quote))


def holds_quote(text: str, quote: str) -> bool:
    """`text` holds the quote. Every figure of the quote must be there AS A WHOLE NUMBER (the
    digits "12" inside "2012" are not it), rounded as the reader shows it. Then: a quote that is
    only figures needs nothing more; otherwise its letters and digits as written, or four in
    five of its words."""
    if not _norm(quote):
        return False
    if not _has_numbers(text, quote):
        return False
    want = _words(_NUM.sub(" ", quote))
    if not want:
        return bool(_numbers(quote))
    if _norm(quote) in _norm(text):
        return True
    if len(want) < 4:
        return all(w in set(_words(text)) for w in want) and bool(_numbers(quote))
    have = set(_words(text))
    return sum(1 for w in want if w in have) / len(want) >= 0.8


def score_question(sources: List[Dict[str, str]], passages: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Ranks (1-based, None = not in the reply) at which EVERY gold source was found: its file,
    and its quote. None for a question with no source."""
    if not sources:
        return None
    doc_ranks, quote_ranks = [], []
    for src in sources:
        d = q = None
        for i, p in enumerate(passages, 1):
            if not same_file(p.get("source") or p.get("doc_id") or "", src.get("file", "")):
                continue
            d = d or i
            if holds_quote(p.get("text") or "", src.get("quote", "")):
                q = i
                break
        doc_ranks.append(d)
        quote_ranks.append(q)
    worst = lambda rs: None if any(r is None for r in rs) else max(rs)  # noqa: E731
    return {"document": worst(doc_ranks), "passage": worst(quote_ranks)}


def in_reply(sources: List[Dict[str, str]], reply: str) -> bool:
    """Every gold quote can be read in the client's FIRST search reply (the slim `search` tool's
    text: passages, spreadsheet rows, connections) - the answer is on screen without another call.
    A quote counts when one line of the reply holds it (`holds_quote`)."""
    lines = [ln for ln in (reply or "").splitlines() if ln.strip()]
    return bool(sources) and all(any(holds_quote(ln, s.get("quote", "")) for ln in lines) for s in sources)


def in_index(sources: List[Dict[str, str]], chunks: Iterable[Dict[str, Any]]) -> bool:
    """Every gold quote is in SOME passage of its gold file as this memory holds it - whether or
    not search returned it. False = the text was read differently (or not at all): no ranking
    change can find it, the reader has to."""
    chunks = list(chunks)
    return all(any(same_file(c.get("source") or "", s.get("file", "")) and holds_quote(c.get("text") or "", s.get("quote", ""))
                   for c in chunks) for s in sources)


def rates(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    rows = [r for r in rows if r.get("score")]
    n = len(rows)
    hit = lambda key, k: sum(1 for r in rows if r["score"][key] and r["score"][key] <= k)  # noqa: E731
    if not n:
        return {"n": 0}
    out = {"n": n, "document@8": round(hit("document", 8) / n, 4), "passage@8": round(hit("passage", 8) / n, 4),
           "passage@3": round(hit("passage", 3) / n, 4)}
    if any("indexed" in r["score"] for r in rows):
        out["in the index"] = round(sum(1 for r in rows if r["score"].get("indexed")) / n, 4)
    if any("reply" in r["score"] for r in rows):
        out["first reply"] = round(sum(1 for r in rows if r["score"].get("reply")) / n, 4)
        out["reply tokens"] = round(sum(r["score"].get("reply_tokens") or 0 for r in rows) / n)
    return out


# ── the child: one memory clone, every question once ────────────────────────────────────────────

def _child(home: str, memory: str, qfile: str) -> None:
    os.environ.update(CANONGRAPH_HOME=home, CANONGRAPH_PROFILE=memory, CG_QUESTION_LOG="off")
    for k in ("CG_DATA_DIR", "CG_BACKEND"):
        os.environ.pop(k, None)
    import logging
    logging.disable(logging.WARNING)
    import canongraph.server as S
    os.environ["CG_MCP_TOOLS"] = "slim"
    S._register_read_tools()
    import asyncio

    def reply_of(q: str) -> str:            # what an MCP client gets back, as text
        res = asyncio.run(S.mcp.call_tool("search", {"query": q, "fresh": True}))
        blocks = res[0] if isinstance(res, tuple) else res
        return json.dumps(blocks) if isinstance(blocks, dict) else "".join(getattr(b, "text", "") for b in blocks)

    chunks = S._store().query("SELECT d.source AS source, c.text AS text FROM document_chunk c "
                              "JOIN document d ON d.doc_id = c.doc_id")
    out = []
    for line in open(qfile, encoding="utf-8"):
        if not line.strip():
            continue
        it = json.loads(line)
        try:
            passages = S.search(it["question"], top_k=TOP_K).get("passages", [])
            row = {"id": it.get("id"), "type": it.get("type") or "?", "score": score_question(it.get("sources") or [], passages)}
            if row["score"]:
                row["score"]["indexed"] = in_index(it["sources"], chunks)
                reply = reply_of(it["question"])
                row["score"]["reply"] = in_reply(it["sources"], reply)
                row["score"]["reply_tokens"] = len(reply) // 4
        except Exception as exc:  # noqa: BLE001 - a failed search is a miss with its reason, not a crash
            row = {"id": it.get("id"), "type": it.get("type") or "?", "error": type(exc).__name__,
                   "score": {"document": None, "passage": None} if it.get("sources") else None}
        out.append(row)
    print("HELDOUT_ROWS " + json.dumps(out))


def _run_memory(python: str, memory: str, qfile: str, src_home: str) -> List[Dict[str, Any]]:
    tmp = tempfile.mkdtemp(prefix="cg-heldout-")
    try:
        cfg = os.path.join(src_home, "config.json")
        if os.path.exists(cfg):
            shutil.copy(cfg, tmp)
        subprocess.run(["cp", "-cR", os.path.join(src_home, memory), tmp], check=True)
        lock = os.path.join(tmp, memory, "engine.lock")
        if os.path.exists(lock):
            os.remove(lock)
        res = subprocess.run([python, os.path.abspath(__file__), "--child", tmp, memory, qfile],
                             capture_output=True, text=True, timeout=3600, cwd=REPO)
        for line in res.stdout.splitlines():
            if line.startswith("HELDOUT_ROWS "):
                return json.loads(line[len("HELDOUT_ROWS "):])
        raise RuntimeError(f"no result from the search run (exit {res.returncode}): {res.stderr[-400:]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def heldout(checks: Checks, args) -> None:
    d = os.path.realpath(os.path.expanduser(args.dir or os.getenv("CG_HELDOUT_DIR") or DEFAULT_DIR))
    sets = sorted(f for f in os.listdir(d) if f.endswith(".jsonl")) if os.path.isdir(d) else []
    if not sets:
        checks.skip("held-out replay", f"NOT RUN: no sealed question set at {d} (it holds real project "
                                       "content and is never in the repository)")
        return
    src_home = os.path.expanduser(args.home or "~/.canongraph")
    base_path = os.path.join(d, "baseline.json")
    baseline = json.load(open(base_path)) if os.path.exists(base_path) else {}
    current: Dict[str, Any] = {}
    for f in sets:
        memory = f[:-len(".jsonl")]
        if not os.path.isdir(os.path.join(src_home, memory)):
            checks.skip(f"held-out: {memory}", "NOT RUN: this project is not on this machine")
            continue
        with checks.step(f"held-out: {memory} ran"):
            rows = _run_memory(args.python, memory, os.path.join(d, f), src_home)
        by_type: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            by_type.setdefault(r["type"], []).append(r)
        now = {"all": rates(rows), **{t: rates(rs) for t, rs in sorted(by_type.items())}}
        now["missed"] = sorted(str(r["id"]) for r in rows if r.get("score") and not r["score"]["passage"])
        now["not_in_reply"] = sorted(str(r["id"]) for r in rows if r.get("score") and r["score"].get("reply") is False)
        now["not_indexed"] = sorted(str(r["id"]) for r in rows if r.get("score") and r["score"].get("indexed") is False)
        now["errors"] = sorted(str(r["id"]) for r in rows if r.get("error"))
        current[memory] = now
        if now["errors"]:
            checks.fail(f"held-out: {memory} searches ran", f"{len(now['errors'])} failed: {', '.join(now['errors'][:12])}")
        for t, r in now.items():
            if not isinstance(r, dict) or not r.get("n"):
                continue
            then = (baseline.get(memory) or {}).get(t) or {}
            text = " · ".join(f"{k} {r[k]:.2f}" + (f" (was {then[k]:.2f})" if k in then else "") for k in RATES if k in r)
            if "in the index" in r:
                text += f" · quote in a passage of the index {r['in the index']:.2f}"
            if "reply tokens" in r:
                text += f" · about {r['reply tokens']} tokens a reply" + (f" (was {then['reply tokens']})" if "reply tokens" in then else "")
            drop = max([then[k] - r[k] for k in RATES if k in then and k in r] or [0.0])
            status = "pass" if drop <= 0 else ("warn" if drop <= TOLERANCE or t != "all" else "fail")
            checks.add(f"held-out: {memory} / {t} (n={r['n']})", status, text, **{k: r[k] for k in RATES if k in r})
        checks.ok(f"held-out: {memory} answer not in the first reply", ", ".join(now["not_in_reply"]) or "none")
        checks.ok(f"held-out: {memory} quote not in the top 8 passages", ", ".join(now["missed"]) or "none")
        checks.ok(f"held-out: {memory} quote in no passage (spreadsheet rows are held elsewhere: not all are reading gaps)",
                  ", ".join(now["not_indexed"]) or "none")
    if args.write_baseline and current:
        with open(base_path, "w") as fh:
            json.dump(current, fh, indent=1)
        checks.ok("held-out: baseline written", base_path)
    elif current and not baseline:
        checks.warn("held-out: no baseline to hold", "run once with --write-baseline on the build to hold")


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--dir", help=f"the sealed set (default CG_HELDOUT_DIR or {DEFAULT_DIR})")
    ap.add_argument("--home", help="where the memories are (default ~/.canongraph; only ever cloned)")
    ap.add_argument("--write-baseline", action="store_true")
    return ap


if __name__ == "__main__":
    sys.path.insert(0, REPO)
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        _child(*sys.argv[2:5])
    else:
        stage_main(heldout, _parser)
