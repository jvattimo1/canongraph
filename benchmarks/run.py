#!/usr/bin/env python3
"""CanonGraph's benchmark: build an invented project, import it, ask questions with known answers
through the tools an AI app uses, and print what came back right.

    python benchmarks/run.py                      # about 60 files and 120 questions
    python benchmarks/run.py --size 1500          # the same plus 1,500 filler files, for speed at scale
    python benchmarks/run.py --readme README.md   # no run: rewrite the README table from results.json

No model subscription, no real data, no network (after --fetch-models, once). Everything happens in
a throwaway folder; ~/.canongraph is never opened. See benchmarks/README.md.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import datetime as dt
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
QUESTIONS = os.path.join(HERE, "questions.json")
RESULTS = os.path.join(HERE, "results.json")
EMBEDDER = "onnx:bge-small-en-v1.5"                 # what the desktop app gives a new project
RANKED = ("fact", "paraphrase", "table", "code", "call", "two_docs", "newest")
KINDS = RANKED + ("count", "mentions", "absent")
KIND_NAMES = {"fact": "plain fact", "paraphrase": "same fact, other words", "table": "figure in a table",
              "code": "code or id", "call": "said on a call", "two_docs": "needs two documents",
              "newest": "newest of two versions", "count": "exact count or total",
              "mentions": "complete list of documents", "absent": "no answer in the documents"}
KS = (1, 3, 5, 10)
TINY_FILES = {"Integration plan v1.md", "Integration plan v2.md", "Open issues.csv", "Fleet register.xlsx",
              "Supplier spend 2025.xlsx", "Glossary.md", "Meeting note pricing.md", "Data room index.md"}


# ── text matching ─────────────────────────────────────────────────────────────────────────
def norm(s: str) -> str:
    """Lower case, thousands commas removed, runs of space folded: how an answer is compared."""
    return " ".join(re.sub(r"(?<=\d),(?=\d{3})", "", str(s)).lower().split())


def holds(text: str, find: list) -> bool:
    t = norm(text)
    return all(any(norm(a) in t for a in need.split("|")) for need in find)


def needs_of(q: dict) -> list:
    if q.get("needs"):
        return q["needs"]
    return [{"doc": q["doc"], "find": q["find"]}] if q.get("find") else []


# ── the plain baseline: BM25 keyword search over the same passages ────────────────────────
STOP = set("""a an and are as at be been by can could did do does for from had has have how if in into is it its
may me much my of on one or our out over said say shall should so some such than that the their them then there
these they this those to under up us was we were what when where which who whom why will with would you your
after all any being both each list many more most no not only other same very about according did""".split())


def words(s: str) -> list:
    out = []
    for w in re.findall(r"[^\W_]+", norm(s)):
        if w in STOP:
            continue
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


class Keyword:
    def __init__(self, passages: list) -> None:
        self.p = passages
        self.tf = [collections.Counter(words(f"{p['doc']} {p['head']} {p['text']}")) for p in passages]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = sum(self.len) / max(1, len(self.len))
        self.df = collections.Counter(w for c in self.tf for w in c)

    def search(self, query: str, k: int = 10) -> list:
        n, scored = len(self.p), []
        terms = set(words(query))
        for i, c in enumerate(self.tf):
            s = 0.0
            for w in terms:
                if w in c:
                    idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    s += idf * c[w] * 2.5 / (c[w] + 1.5 * (0.25 + 0.75 * self.len[i] / self.avg))
            if s:
                scored.append((-s, i))
        return [self.p[i] for _, i in sorted(scored)[:k]]


def baseline_passages(store) -> tuple:
    """What the keyword search looks through: the same passages CanonGraph holds, plus, for a
    spreadsheet or CSV, every row (with the heading rows) as `read` prints the file, because a large
    sheet's passage carries only its first rows. Also returns each document's full readable text."""
    from canongraph import slim
    passages = [{"doc": r["doc_id"], "head": str(r["heading_path"] or ""), "text": r["text"]} for r in
                store.query("SELECT doc_id, heading_path, text FROM document_chunk ORDER BY doc_id, char_start")]
    full = {}
    for doc in sorted({p["doc"] for p in passages}):
        parts, cursor = [], 0
        while True:
            got = slim.read_data(doc, cursor=cursor, max_chars=12000)
            parts.append(got.get("text") or "")
            cursor = got.get("next_cursor")
            if not cursor:
                break
        full[doc] = "".join(parts)
        if doc.lower().endswith((".xlsx", ".csv")):
            lines = [x for x in full[doc].split("\n") if x.strip()]
            head = lines[:2]
            passages += [{"doc": doc, "head": "", "text": "\n".join(head + lines[i:i + 6])}
                         for i in range(2, len(lines), 6)]
    return passages, full


# ── talking to CanonGraph the way an AI app does ──────────────────────────────────────────
class Tools:
    def __init__(self, create: bool = False) -> None:
        t0 = time.perf_counter()
        import canongraph.server as S
        from canongraph import profile as P
        if create:
            P.create_profile("bench")
        S.use_profile("bench")
        S._register_read_tools()
        self.S = S
        self.loop = asyncio.new_event_loop()
        self.startup_s = time.perf_counter() - t0
        self.seconds = collections.defaultdict(list)

    def call(self, name: str, **args) -> str:
        t0 = time.perf_counter()
        try:
            r = self.loop.run_until_complete(self.S.mcp.call_tool(name, args))
            r = r[0] if isinstance(r, tuple) else r
            text = "".join(getattr(x, "text", "") for x in r)
        except Exception as exc:  # noqa: BLE001 - a failing tool is a result, not a crash
            text = f"tool error: {type(exc).__name__}: {exc}"
        kind = "expand" if args.get("expand") else name
        self.seconds[kind].append(time.perf_counter() - t0)
        return text


HIT = re.compile(r"^(\d+)\. \[([0-9a-f]+)\] (.*)$")


def unsaid(reply: str) -> str:
    """The line of a search reply that names words of the question standing in no document, lowercased; ''."""
    return next((ln.lower() for ln in reply.split("\n") if ln.startswith("not in the text of any document read: ")), "")


def parse_hits(reply: str) -> list:
    """The numbered results of a search reply: handle, document, place, and the printed line."""
    hits, docs = [], {}
    for line in reply.split("\n"):
        m = HIT.match(line)
        if not m:
            continue
        n, rest = int(m[1]), m[3]
        same = re.match(r"\(same file as (\d+)\)(.*)", rest)
        if same:
            rest = docs.get(int(same[1]), "?") + same[2]
        label = re.split(r" — | \[(?=table|disputed|later changed|a newer)| \((?=\d{4}|also )", rest)[0]
        doc, _, place = label.partition(" · ")
        docs[n] = doc
        hits.append({"n": n, "id": m[2], "doc": doc, "place": place, "line": line})
    return hits


# ── phases (each runs in its own process) ─────────────────────────────────────────────────
def phase_import(work: str) -> dict:
    files = os.path.join(work, "files")
    tools = Tools(create=True)
    failed, t0 = [], time.perf_counter()
    names = sorted(os.listdir(files))
    for i, name in enumerate(names, 1):
        try:
            r = tools.S.ingest_file(os.path.join(files, name))
        except Exception as exc:  # noqa: BLE001
            r = {"error": f"{type(exc).__name__}: {exc}"}
        if r.get("error") or r.get("extracted") is False:
            failed.append({"file": name, "why": str(r.get("error") or r.get("reason"))[:200]})
        if i % 250 == 0:
            print(f"  imported {i} of {len(names)}", flush=True)
    return {"files": len(names), "seconds": time.perf_counter() - t0, "failed": failed}


def phase_cold(work: str) -> dict:
    """A new session asks its first question."""
    tools = Tools()
    q = json.load(open(os.path.join(work, "questions.json")))[0]["q"]
    tools.call("search", query=q, k=10)
    return {"startup_s": tools.startup_s, "first_search_s": tools.seconds["search"][0]}


def ask_ranked(tools: Tools, keyword: Keyword, q: dict) -> dict:
    reply = tools.call("search", query=q["q"], k=10)
    hits = parse_hits(reply)
    full = {}

    def passage(h):
        if h["id"] not in full:
            body = tools.call("search", query="", expand=[h["id"]])
            full[h["id"]] = h["line"] + "\n" + body.partition("\n")[2]
        return full[h["id"]]

    base = keyword.search(q["q"], 10)
    ranks, base_ranks, firsts = [], [], []
    for need in needs_of(q):
        first = next((h for h in hits if h["doc"] == need["doc"] and holds(passage(h), need["find"])), None)
        firsts.append((first, need))
        ranks.append(first["n"] if first else None)
        base_ranks.append(next((i for i, p in enumerate(base, 1)
                                if p["doc"] == need["doc"] and holds(p["text"], need["find"])), None))
    def shown(need):                       # one printed line of the reply holds the whole answer
        return any(holds(line, need["find"]) for line in reply.split("\n")[1:])

    out = {"rank": None if None in ranks else max(ranks),
           "keyword_rank": None if None in base_ranks else max(base_ranks),
           "reply_chars": len(reply), "handles": [h["id"] for h in hits],
           "top": [f"{h['doc']} · {h['place']}" for h in hits[:3]],
           "in_reply": all(shown(n) or any(h["doc"] == n["doc"] and holds(passage(h), n["find"]) for h in hits)
                           for n in needs_of(q)),
           "keyword_in_reply": None not in base_ranks, "said": unsaid(reply)}
    if q.get("stale"):
        rank_old = next((h["n"] for h in hits if holds(passage(h), [q["stale"]])), None)
        base_old = next((i for i, p in enumerate(base, 1) if holds(p["text"], [q["stale"]])), None)
        out["old_came_first"] = bool(rank_old and (not out["rank"] or rank_old < out["rank"]))
        out["keyword_old_came_first"] = bool(base_old and (not out["keyword_rank"] or base_old < out["keyword_rank"]))
    # the citation: the place search printed, given back to read, must show the words
    cites = []
    for first, need in firsts:
        if not first:
            continue
        args = {"doc": first["doc"]}
        if first["place"]:
            args["at"] = first["place"]
        page = tools.call("read", **args)
        ok = holds(page, need["find"])
        cites.append({"doc": first["doc"], "place": first["place"], "ok": ok,
                      **({} if ok else {"reply": page[:200]})})
    out["cites"] = cites
    return out


def ask_script(tools: Tools, q: dict) -> dict:
    reply = tools.call("run_script", code=q["script"])
    body = re.split(r"\n(?:cites|logs|warning): ", reply)[0]
    try:
        got = json.loads(body)
    except ValueError:
        got = body[:300]
    want = q["expect"]
    if q["kind"] == "mentions":
        ok = isinstance(got, list) and sorted(got) == sorted(want)
    else:
        ok = isinstance(got, (int, float)) and not isinstance(got, bool) and got == want
    return {"ok": ok, "got": got, "want": want}


def phase_ask(work: str, repeats: int) -> dict:
    questions = json.load(open(os.path.join(work, "questions.json")))
    tools = Tools()
    store = tools.S._store()
    passages, full = baseline_passages(store)
    keyword = Keyword(passages)

    rows = []
    for q in questions:
        row = {"id": q["id"], "set": q["set"], "kind": q["kind"], "q": q["q"]}
        if q["kind"] in ("count", "mentions"):
            row.update(ask_script(tools, q))
        elif q["kind"] == "absent":
            reply = tools.call("search", query=q["q"], k=10)
            row.update(ok=reply.startswith("no passages") or (bool(q.get("word")) and f'"{q["word"].lower()}"' in unsaid(reply)),
                       said=unsaid(reply), keyword_ok=not keyword.search(q["q"]),
                       reply_chars=len(reply), handles=[h["id"] for h in parse_hits(reply)])
        else:
            row.update(ask_ranked(tools, keyword, q))
            row["needs"] = [{"doc": n["doc"], "kept": holds(full.get(n["doc"], ""), n["find"])} for n in needs_of(q)]
        rows.append(row)
    ranked = [(q, r) for q, r in zip(questions, rows) if r.get("handles")]
    step = max(1, len(ranked) // 20)
    unstable = []
    sample = ranked[::step][:20]
    for q, r in sample:
        for _ in range(repeats - 1):
            again = [h["id"] for h in parse_hits(tools.call("search", query=q["q"], k=10))]
            if again != r["handles"]:
                unstable.append(q["id"])
                break
    doc_chars = sum(len(t) for t in full.values())
    return {"rows": rows, "seconds": {k: v for k, v in tools.seconds.items()},
            "startup_s": tools.startup_s, "repeat": {"asked": len(sample), "times": repeats, "changed": unstable},
            "document_chars": doc_chars, "passages": store.query("SELECT count(*) AS n FROM document_chunk")[0]["n"]}


# ── the run ───────────────────────────────────────────────────────────────────────────────
def environment(work: str) -> dict:
    env = dict(os.environ)
    env.update(CANONGRAPH_HOME=os.path.join(work, "home"), CG_LOG_DIR=os.path.join(work, "logs"),
               CG_SUPPORT_DIR=os.path.join(work, "support"), CG_INGEST_ROOTS=os.path.join(work, "files"),
               CG_MCP_TOOLS="slim", CG_DEFAULT_TEMPLATE="universal", CG_EMBEDDER=env.get("CG_EMBEDDER") or EMBEDDER,
               CG_SPOTTER="off", CG_INBOX_DRAIN_INTERVAL="0", CG_HOOKS_NO_APP_LAUNCHER="1",
               HF_HUB_OFFLINE="1", PYTHONPATH=REPO + os.pathsep + env.get("PYTHONPATH", ""))
    for key in ("CG_PROFILE", "CG_DATA_DIR", "CG_SEEN_ALREADY", "CG_READ_ONLY"):
        env.pop(key, None)
    return env


def child(phase: str, work: str, env: dict, repeats: int = 5) -> dict:
    out = os.path.join(work, f"{phase}.json")
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--phase", phase, "--work", work,
                        "--out", out, "--repeats", str(repeats)], env=env, cwd=REPO)
    if p.returncode or not os.path.exists(out):
        sys.exit(f"the {phase} step failed (exit {p.returncode}); the folder is {work}")
    with open(out) as f:
        return json.load(f)


def ocr_helper() -> str | None:
    """The scanned page needs CanonGraph's OCR helper (Apple Vision, macOS). Build it if needed."""
    found = os.getenv("CG_OCR_HELPER") or shutil.which("cg-ocr")
    if found:
        return found
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        return None
    out = os.path.join(HERE, ".cache", "cg-ocr")
    if not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        print("building the OCR helper (once) ...", flush=True)
        r = subprocess.run(["swiftc", "-O", os.path.join(REPO, "desktop", "ocr", "cg-ocr.swift"), "-o", out])
        if r.returncode:
            return None
    return out


def models(fetch: bool) -> None:
    from huggingface_hub import hf_hub_download

    from canongraph import onnx_embed, onnx_rerank
    spec = onnx_embed.spec_for(EMBEDDER.split(":", 1)[1])
    want = [(spec.repo, f, spec.revision) for f in (spec.onnx_file, "tokenizer.json", "config.json")]
    want += [(onnx_rerank.MODEL_REPO, f, None) for f in (onnx_rerank.MODEL_FILE, "tokenizer.json", "config.json")]
    for repo, name, rev in want:
        try:
            hf_hub_download(repo, name, revision=rev, local_files_only=True)
        except Exception:  # noqa: BLE001
            if not fetch:
                sys.exit(f"the search models are not on this machine ({repo}). Run once, with network:\n"
                         "  python benchmarks/run.py --fetch-models")
            print(f"fetching {repo} {name}", flush=True)
            hf_hub_download(repo, name, revision=rev)


def sysctl(name: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def machine() -> dict:
    mem = sysctl("hw.memsize")
    return {"chip": sysctl("machdep.cpu.brand_string") or platform.processor() or platform.machine(),
            "memory_gb": round(int(mem) / 2**30) if mem.isdigit() else None,
            "os": f"macOS {platform.mac_ver()[0]}" if sys.platform == "darwin" else platform.platform(),
            "model_threads": os.getenv("CG_ONNX_THREADS") or "default"}


def version() -> str:
    with open(os.path.join(REPO, "pyproject.toml")) as f:
        return re.search(r'^version = "([^"]+)"', f.read(), re.M)[1]


def commit() -> str:
    def git(*a):
        return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True).stdout.strip()
    try:
        head = git("rev-parse", "--short", "HEAD")
        return head + ("+changes" if git("status", "--porcelain", "--", "canongraph") else "")
    except OSError:
        return ""


def pctl(values: list, p: float) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, max(0, math.ceil(p * len(v)) - 1))] if v else 0.0


def timing(values: list) -> dict:
    return {"n": len(values), "median_s": round(statistics.median(values), 3) if values else None,
            "p95_s": round(pctl(values, 0.95), 3) if values else None}


def score(rows: list) -> dict:
    out = {}
    for s in ("dev", "held"):
        rs = [r for r in rows if r["set"] == s]
        ranked = [r for r in rs if r["kind"] in RANKED]
        sec = {"questions": len(rs), "ranked_questions": len(ranked)}
        for k in KS:
            sec[f"at_{k}"] = sum(1 for r in ranked if r["rank"] and r["rank"] <= k)
            sec[f"keyword_at_{k}"] = sum(1 for r in ranked if r["keyword_rank"] and r["keyword_rank"] <= k)
        sec["in_reply"] = sum(1 for r in ranked if r["in_reply"])
        sec["keyword_in_reply"] = sum(1 for r in ranked if r["keyword_in_reply"])
        kinds = {}
        for kind in KINDS:
            kr = [r for r in rs if r["kind"] == kind]
            if not kr:
                continue
            if kind in RANKED:
                kinds[kind] = {"n": len(kr), **{f"at_{k}": sum(1 for r in kr if r["rank"] and r["rank"] <= k) for k in KS},
                               **{f"keyword_at_{k}": sum(1 for r in kr if r["keyword_rank"] and r["keyword_rank"] <= k) for k in KS}}
            else:
                kinds[kind] = {"n": len(kr), "ok": sum(1 for r in kr if r["ok"])}
                if kind == "absent":
                    kinds[kind]["keyword_ok"] = sum(1 for r in kr if r["keyword_ok"])
        sec["kinds"] = kinds
        for name, group in (("exact", ("count", "mentions")), ("absent", ("absent",))):
            g = [r for r in rs if r["kind"] in group]
            sec[name] = {"n": len(g), "ok": sum(1 for r in g if r["ok"])}
        sec["absent"]["keyword_ok"] = sum(1 for r in rs if r["kind"] == "absent" and r["keyword_ok"])
        cites = [c for r in ranked for c in r["cites"]]
        sec["citations"] = {"n": len(cites), "ok": sum(1 for c in cites if c["ok"])}
        old = [r for r in ranked if "old_came_first" in r]
        sec["old_first"] = {"n": len(old), "came_first": sum(r["old_came_first"] for r in old),
                            "keyword_came_first": sum(r["keyword_old_came_first"] for r in old)}
        out[s] = sec
    return out


def run(size: int, tiny: bool, keep: bool, work: str | None, repeats: int, cold: int) -> dict:
    sys.path.insert(0, REPO)
    from benchmarks import corpus
    started = time.time()
    own = work is None
    work = work or tempfile.mkdtemp(prefix="cg-bench-")
    files = os.path.join(work, "files")
    if os.path.exists(os.path.join(work, "home")) or os.path.exists(files):
        sys.exit(f"{work} already holds a run; give an empty folder")
    with open(QUESTIONS, encoding="utf-8") as f:
        questions = json.load(f)
    texts = corpus.build(files, size=size, only=TINY_FILES if tiny else None)
    if tiny:
        questions = [q for q in questions
                     if (q["kind"] == "absent" and q["id"] <= "q113")
                     or (needs_of(q) and all(n["doc"] in TINY_FILES for n in needs_of(q)))
                     or (q["kind"] == "count" and q["doc"] in TINY_FILES)]
    # the answer key is checked against what the generator wrote, before anything is imported
    bad = [f"{q['id']}: {n['doc']} does not say {n['find']}" for q in questions for n in needs_of(q)
           if not holds(texts.get(n["doc"], ""), n["find"])]
    if bad:
        sys.exit("the answer key and the files disagree:\n  " + "\n  ".join(bad))
    with open(os.path.join(work, "questions.json"), "w", encoding="utf-8") as f:
        json.dump(questions, f)
    made = len(os.listdir(files))
    env = environment(work)
    os.environ["HF_HUB_OFFLINE"] = "1"
    ocr = None if tiny else ocr_helper()       # the tiny run has no scanned page
    env["CG_OCR_HELPER"] = ocr or "off"
    if not ocr and not tiny:
        print("note: no OCR helper (needs macOS and swiftc); the questions on the scanned page will fail")
    print(f"importing {made} files ...", flush=True)
    imp = child("import", work, env)
    print(f"asking {len(questions)} questions ...", flush=True)
    colds = [child("cold", work, env) for _ in range(cold)]
    ask = child("ask", work, env, repeats)
    rows = ask["rows"]
    kept = [n["kept"] for r in rows for n in r.get("needs", [])]
    replies = [r["reply_chars"] for r in rows if r.get("reply_chars")]
    sec = ask["seconds"]
    result = {
        "machine": machine(), "version": version(), "commit": commit(), "date": dt.date.today().isoformat(),
        "size": size, "files": made, "project_files": made - size, "questions": len(rows),
        "passages": ask["passages"], "ocr": bool(ocr), "embedder": env["CG_EMBEDDER"],
        "import": {"seconds": round(imp["seconds"], 1), "files_a_minute": round(imp["files"] * 60 / imp["seconds"]),
                   "failed": imp["failed"], "facts": len(kept), "facts_kept": sum(kept)},
        "scores": score(rows),
        "speed": {"first_search_new_session": {**timing([c["first_search_s"] for c in colds]),
                                               "each_s": [round(c["first_search_s"], 2) for c in colds]},
                  "session_startup": timing([c["startup_s"] for c in colds]),
                  "search": timing(sec.get("search", [])[1:]), "read": timing(sec.get("read", [])),
                  "script": timing(sec.get("run_script", []))},
        "reply_size": {"median_search_reply_chars": round(statistics.median(replies)),
                       "document_chars": ask["document_chars"]},
        "repeat": ask["repeat"], "run_seconds": round(time.time() - started),
        "rows": [{k: v for k, v in r.items() if k not in ("handles",)} for r in rows],
    }
    if keep or not own:
        print(f"the files and the project are in {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return result


# ── printing ──────────────────────────────────────────────────────────────────────────────
def frac(ok: int, n: int) -> str:
    return f"{ok} of {n} ({round(100 * ok / n)}%)" if n else "-"


def secs(x) -> str:
    return "-" if x is None else (f"{x * 1000:.0f} ms" if x < 0.95 else f"{x:.1f} s")


def report(r: dict) -> str:
    L = [f"\nCanonGraph {r['version']} ({r['commit']}) · {r['machine']['chip']}, {r['machine']['memory_gb']} GB, "
         f"{r['machine']['os']}, model threads {r['machine']['model_threads']} · {r['date']}",
         f"{r['files']} files, {r['passages']} passages, {r['questions']} questions\n",
         f"{'right passage in the first ...':30}{'set':6}{'n':>4}  " + "".join(f"{k:>6}" for k in KS) + "   keyword search: " + "/".join(map(str, KS))]
    for kind in RANKED:
        for s in ("dev", "held"):
            k = r["scores"][s]["kinds"].get(kind)
            if k:
                L.append(f"{KIND_NAMES[kind]:30}{s:6}{k['n']:>4}  " + "".join(f"{k[f'at_{i}']:>6}" for i in KS)
                         + "   " + "/".join(str(k[f"keyword_at_{i}"]) for i in KS))
    for s in ("dev", "held"):
        x = r["scores"][s]
        L.append(f"{'ALL':30}{s:6}{x['ranked_questions']:>4}  " + "".join(f"{x[f'at_{i}']:>6}" for i in KS)
                 + "   " + "/".join(str(x[f"keyword_at_{i}"]) for i in KS))
    L.append("")
    for s in ("dev", "held"):
        x = r["scores"][s]
        L.append(f"{s:5} answer anywhere in the first reply {frac(x['in_reply'], x['ranked_questions'])} "
                 f"(keyword, 10 full passages: {frac(x['keyword_in_reply'], x['ranked_questions'])})")
        L.append(f"{s:5} exact counts and lists {frac(x['exact']['ok'], x['exact']['n'])} · citation opens "
                 f"{frac(x['citations']['ok'], x['citations']['n'])} · says there is no answer "
                 f"{frac(x['absent']['ok'], x['absent']['n'])} · older version came first "
                 f"{x['old_first']['came_first']} of {x['old_first']['n']} (keyword {x['old_first']['keyword_came_first']}) · questions "
                 f"with an answer that also carry the 'not in any document' line "
                 f"{frac(sum(1 for q in r['rows'] if q['set'] == s and q['kind'] in RANKED and q.get('said')), x['ranked_questions'])}")
    sp, im = r["speed"], r["import"]
    L += ["", "seconds (middle / slowest 5%): " + " · ".join(
        f"{n} {secs(sp[k]['median_s'])} / {secs(sp[k]['p95_s'])}" for n, k in
        (("first search, new session", "first_search_new_session"), ("later search", "search"), ("read", "read"), ("script", "script"))),
          f"import: {im['files_a_minute']} files a minute; {im['facts_kept']} of {im['facts']} planted facts in the imported text; {len(im['failed'])} files failed",
          f"reply: {r['reply_size']['median_search_reply_chars']:,} characters (middle search) against {r['reply_size']['document_chars']:,} in the documents",
          f"same question {r['repeat']['times']} times: {r['repeat']['asked'] - len(r['repeat']['changed'])} of {r['repeat']['asked']} gave the same list",
          f"run took {r['run_seconds']} s", "", "FAILED:"]
    for f in im["failed"]:
        L.append(f"  import {f['file']}: {f['why']}")
    for x in r["rows"]:
        why = []
        if x["kind"] in RANKED:
            if not x["rank"]:
                lost = [n["doc"] for n in x["needs"] if not n["kept"]]
                why.append(f"not imported from {', '.join(lost)}" if lost else "not in the first 10")
            elif x["rank"] > 5:
                why.append(f"came {x['rank']}th")
            if x.get("old_came_first"):
                why.append("the older version came first")
            why += [f"citation does not open: {c['doc']} at '{c['place']}'" for c in x["cites"] if not c["ok"]]
        elif not x["ok"]:
            why.append("no 'not found' signal" if x["kind"] == "absent" else f"wanted {x['want']}, got {x['got']}")
        if why:
            L.append(f"  {x['id']} {x['set']:5}{x['kind']:11}{x['q']}  -> {'; '.join(why)}")
    return "\n".join(L)


# ── the README table ──────────────────────────────────────────────────────────────────────
def kpi_block(results: dict) -> str:
    runs = results["runs"]
    if "0" not in runs:
        sys.exit("results.json has no default run; run python benchmarks/run.py first")
    r = runs["0"]
    h, sp = r["scores"]["held"], r["speed"]
    n = h["ranked_questions"]
    rows = [("Right passage is the first result", frac(h["at_1"], n), frac(h["keyword_at_1"], n)),
            ("Right passage in the first 5 results", frac(h["at_5"], n), frac(h["keyword_at_5"], n)),
            ("Answer anywhere in the first reply²", frac(h["in_reply"], n), frac(h["keyword_in_reply"], n)),
            ("Counts, totals and complete lists exactly right¹", frac(h["exact"]["ok"], h["exact"]["n"]), "not offered"),
            ("The place cited opens and shows the words", frac(h["citations"]["ok"], h["citations"]["n"]), "-"),
            ("Says so when the documents hold no answer", frac(h["absent"]["ok"], h["absent"]["n"]),
             frac(h["absent"]["keyword_ok"], h["absent"]["n"]))]
    sizes = [r] + [v for k, v in sorted(runs.items(), key=lambda kv: int(kv[0])) if k != "0" and v["version"] == r["version"]]
    at = " / ".join(f"{x['files']:,}" for x in sizes)
    rows.append((f"A typical search at {at} files", " / ".join(secs(x["speed"]["search"]["median_s"]) for x in sizes), "-"))
    rows.append((f"First search of a new session at {at} files, typical (worst)",
                 " / ".join(f"{secs(x['speed']['first_search_new_session']['median_s'])} "
                            f"({secs(x['speed']['first_search_new_session']['p95_s'])})" for x in sizes), "-"))
    size = r["reply_size"]
    rows.append(("A search reply against all the documents",
                 f"{size['median_search_reply_chars']:,} of {size['document_chars']:,} characters", "-"))
    m = r["machine"]
    lines = ["| Held-out questions on an invented project | CanonGraph | Plain keyword search |", "|---|---|---|"]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    lines += ["", "¹ Through a script the authors wrote for each question. ² CanonGraph's reply is about "
              f"{size['median_search_reply_chars']:,} characters; keyword search is given its 10 best passages in full.",
              "", f"{m['chip']}, {m['memory_gb']} GB, CanonGraph {r['version']}, {r['date']}. The authors wrote the files "
              "and the questions; [method and limits](benchmarks/README.md)."]
    return "\n".join(lines)


def write_readme(path: str, results_path: str) -> None:
    with open(results_path, encoding="utf-8") as f:
        block = kpi_block(json.load(f))
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"(<!-- KPI:BEGIN[^\n]*?-->\n)(.*?)(<!-- KPI:END -->)", text, re.S)
    if not m:
        sys.exit(f"{path} has no '<!-- KPI:BEGIN -->' ... '<!-- KPI:END -->' pair; nothing changed")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text[:m.start(2)] + block + "\n" + text[m.end(2):])
    print(f"rewrote the table in {path}")


def save(result: dict, path: str) -> None:
    """results.json holds one run per --size; a run replaces only its own."""
    runs = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            runs = json.load(f).get("runs", {})
    runs[str(result["size"])] = result
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"runs": runs}, f, indent=1, ensure_ascii=False)
        f.write("\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size", type=int, default=0, help="extra invented filler files (try 1500)")
    ap.add_argument("--tiny", action="store_true", help="a few files and questions, to check the harness")
    ap.add_argument("--out", help="where to write the results (default benchmarks/results.json)")
    ap.add_argument("--readme", help="rewrite the table between the KPI markers in this file from the results; no run")
    ap.add_argument("--fetch-models", action="store_true", help="download the two search models first (needs network)")
    ap.add_argument("--keep", action="store_true", help="keep the invented files and the project")
    ap.add_argument("--work", help="an empty folder to use instead of a temporary one")
    ap.add_argument("--repeats", type=int, default=5, help=argparse.SUPPRESS)
    ap.add_argument("--phase", choices=("import", "cold", "ask"), help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.phase:
        sys.path.insert(0, REPO)
        fn = {"import": lambda: phase_import(a.work), "cold": lambda: phase_cold(a.work),
              "ask": lambda: phase_ask(a.work, a.repeats)}[a.phase]
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(fn(), f)
        sys.stdout.flush()
        os._exit(0)                      # background threads are not waited for
    if a.readme:
        write_readme(a.readme, a.out or RESULTS)
        return
    if a.tiny and not a.out:
        ap.error("--tiny needs --out, so it cannot overwrite the published results")
    sys.path.insert(0, REPO)
    models(a.fetch_models)
    result = run(a.size, a.tiny, a.keep, a.work, a.repeats, cold=1 if a.tiny else 3)
    save(result, a.out or RESULTS)
    print(report(result))
    print(f"\nwritten: {a.out or RESULTS}")


if __name__ == "__main__":
    main()
