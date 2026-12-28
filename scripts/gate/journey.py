"""Stage 5b — the fresh-user journey at the ENGINE level (what the UI harness does not reach).

    python scripts/gate/journey.py --bin <frozen cg-sidecar>  [--result out.json]
    python scripts/gate/journey.py --source                   # the source tree, for iterating

A throwaway HOME + CANONGRAPH_HOME, a mixed corpus, and the engine routes driven exactly the way
their real callers drive them:

  * WATCHED FOLDER + INBOX — a port of the Rust watcher's `ingest_one` / `archive_gone`
    (desktop/src-tauri/src/watch.rs): sha256 -> GET /sources/resolve -> POST /ingest_file ->
    POST /sources/record. Mixed corpus: markdown, a text PDF, an IMAGE-ONLY scanned PDF (OCR),
    xlsx, csv. Then an unchanged re-scan, a move, a copy and a delete (archive, not forget).
  * a table query with cell citations; schema rename + undo (ids survive); pack on + off;
    activity undo EQUALITY (the graph after undo == the graph before the document);
    spot-check answers and their effects; context pack;
  * forget and redact leave NO TRACE: search, the vector store, tables — and the bytes of every
    file in the memory directory, after the engine has stopped.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, Engine, GateError, mktemp, need, stage_main  # noqa: E402

E2E_CORPUS = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
SCAN = os.path.join(REPO, "desktop", "fixtures", "scanned-2p.pdf")
SCAN_EXPECT = "Maria Jensen was appointed Chief Financial Officer"
# Unique strings that must vanish completely when their document is forgotten / redacted.
FORGET_MARK = "quokkaflux7731"
REDACT_MARK = "zebravine4412"
UNDO_DOC = ("Orinoco Tidewater Holdings acquired Belvane Robotics in March 2026. "
            "Talia Brennsworth is the Chief Executive Officer of Belvane Robotics. "
            "Belvane Robotics is headquartered in Tromsø.\n")


# ── corpus ───────────────────────────────────────────────────────────────────────────────────
def build_corpus(root: str) -> dict:
    """The mixed corpus, written into a watched folder and an Inbox."""
    watched, inbox = os.path.join(root, "Projects", "Harbor"), os.path.join(root, "CanonGraph Inbox")
    os.makedirs(watched, exist_ok=True)
    os.makedirs(inbox, exist_ok=True)
    files = {}
    for name in ("Harbor Analytics - Management Overview.md", "Board Minutes - Q2 2026.md"):
        shutil.copy(os.path.join(E2E_CORPUS, name), os.path.join(watched, name))
        files[name] = os.path.join(watched, name)
    # a text PDF, hand-written (tests/_pdf_synth.py — no reportlab, no private documents)
    sys.path.insert(0, REPO)
    from tests._pdf_synth import body_lines, make_pdf
    pdf = make_pdf([[("Harbor Analytics - Customer Review", 18, True, 72, 740)] + body_lines([
        "Meridian Freight renewed its Harbor Analytics contract in June 2026.",
        "Priya Raman is the VP of Operations at Meridian Freight.",
        "The renewal covers port visibility for Rotterdam and Antwerp terminals."])])
    files["Customer Review.pdf"] = os.path.join(watched, "Customer Review.pdf")
    with open(files["Customer Review.pdf"], "wb") as fh:
        fh.write(pdf)
    files["scanned-2p.pdf"] = os.path.join(inbox, "scanned-2p.pdf")
    shutil.copy(SCAN, files["scanned-2p.pdf"])
    files["Pipeline.csv"] = os.path.join(inbox, "Pipeline.csv")
    with open(files["Pipeline.csv"], "w") as fh:
        fh.write("Account,Stage,Value\nNorthwind Cargo,Proposal,\"$240,000\"\n"
                 "Baltic Lines,Negotiation,180000\nKestrel Ports,Closed Won,95000\n")
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Headcount"
        ws.append(["Team", "Region", "Headcount"])
        for row in (["Platform", "EMEA", 42], ["Data Science", "EMEA", 17], ["Sales", "NA", 23]):
            ws.append(row)
        files["Headcount.xlsx"] = os.path.join(watched, "Headcount.xlsx")
        wb.save(files["Headcount.xlsx"])
    except ImportError:
        pass
    return {"watched": watched, "inbox": inbox, "files": files}


# ── the watcher, ported from watch.rs ───────────────────────────────────────────────────────
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def watcher_ingest(eng: Engine, path: str, root: str, memory: str, watch_id: str) -> dict:
    """watch.rs::ingest_one, minus the stat cache: resolve -> ingest_file -> record."""
    sha = sha256_file(path)
    rel = os.path.relpath(path, root)
    q = urllib.parse.urlencode({"sha256": sha, "path": path, "rel": rel, "profile": memory})
    resolved = eng.get(f"/api/v1/sources/resolve?{q}")
    doc_id, why = resolved.get("doc_id") or "", resolved.get("why") or "new"
    out = eng.post("/api/v1/ingest_file", {"path": path, "doc_id": doc_id, "profile": memory},
                   timeout=900)
    recorded = None
    if out.get("extracted") is True and why != "duplicate":
        recorded = eng.post("/api/v1/sources/record", {
            "doc_id": doc_id, "path": path, "state": "present", "root": root, "sha256": sha,
            "watch_id": watch_id, "profile": memory})
    return {"resolved": resolved, "why": why, "doc_id": doc_id, "out": out, "recorded": recorded}


def watcher_gone(eng: Engine, path: str, doc_id: str, memory: str) -> dict:
    """watch.rs::archive_gone for one file."""
    return eng.post("/api/v1/sources/record", {"doc_id": doc_id, "path": path, "state": "missing",
                                               "profile": memory})


# ── graph snapshots ──────────────────────────────────────────────────────────────────────────
def graph_facts(eng: Engine) -> dict:
    """Entities (id -> sorted properties) and relationships, from the app's own graph read."""
    vd = eng.get("/api/v1/viewdata?limit=5000")
    g = vd.get("graph") or {}
    nodes = {n["id"]: json.dumps(n.get("properties") or {}, sort_keys=True, default=str)
             for n in g.get("nodes") or [] if n.get("type") != "document"}
    # edges are {from, to, rel, kind}; kind "rel" is a relationship (the rest are mentions)
    edges = sorted({f'{e.get("from")}|{e.get("rel")}|{e.get("to")}|{e.get("trust")}'
                    for e in g.get("edges") or [] if e.get("kind") == "rel"})
    need(all(e.get("from") and e.get("to") for e in g.get("edges") or []),
         "viewdata edge shape changed (no from/to) — the graph comparison would be blind")
    return {"nodes": nodes, "edges": edges}


def diff_facts(a: dict, b: dict) -> str:
    out = []
    added = sorted(set(b["nodes"]) - set(a["nodes"]))
    gone = sorted(set(a["nodes"]) - set(b["nodes"]))
    changed = sorted(k for k in set(a["nodes"]) & set(b["nodes"]) if a["nodes"][k] != b["nodes"][k])
    eadd = sorted(set(b["edges"]) - set(a["edges"]))
    egone = sorted(set(a["edges"]) - set(b["edges"]))
    for label, xs in (("entities added", added), ("entities gone", gone),
                      ("entities changed", changed), ("edges added", eadd), ("edges gone", egone)):
        if xs:
            out.append(f"{label}: {xs[:6]}{' …' if len(xs) > 6 else ''}")
    return "; ".join(out)


# ── trace scan ───────────────────────────────────────────────────────────────────────────────
def scan_for(data_dirs, needle: str) -> list:
    """Every file (and, for SQLite files, every table) under `data_dirs` that still holds
    `needle` — raw bytes first (catches WAL, free pages and vaults), then row-level to say where."""
    hits = []
    raw = needle.encode()
    for d in data_dirs:
        for dp, _dn, fns in os.walk(d):
            for fn in fns:
                p = os.path.join(dp, fn)
                try:
                    with open(p, "rb") as fh:
                        blob = fh.read()
                except OSError:
                    continue
                if raw not in blob and needle.encode("utf-16-le") not in blob:
                    continue
                where = []
                if blob[:16] == b"SQLite format 3\x00":
                    try:
                        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                            try:
                                for row in con.execute(f'SELECT * FROM "{t}"'):
                                    if needle in json.dumps(row, default=str):
                                        where.append(t)
                                        break
                            except sqlite3.Error:
                                continue
                        con.close()
                    except sqlite3.Error:
                        pass
                hits.append(f"{os.path.relpath(p, d)}" + (f" (tables: {sorted(set(where))})"
                                                         if where else " (raw bytes)"))
    return hits


# ── the journey ──────────────────────────────────────────────────────────────────────────────
def journey(checks: Checks, args) -> None:
    world = mktemp("cg-gate-journey-")
    corpus = build_corpus(world)
    eng = Engine(binary=args.bin, python=args.python, ingest_roots=[world],
                 log_path=args.engine_log, extra_env=_hf_env(args))
    checks.metrics["engine"] = eng.kind
    eng.start()
    checks.ok("engine ready", f"{eng.ready_ms} ms ({eng.kind})", ready_ms=eng.ready_ms)
    try:
        _run(checks, eng, corpus, world, args)
    finally:
        eng.stop()
    # after the engine has STOPPED (WAL checkpointed, handles closed): the bytes on disk
    with checks.step("forget/redact: no trace in any file of the memory") as box:
        data_dirs = [eng.cg_home]
        hits = {m: scan_for(data_dirs, m) for m in (FORGET_MARK, REDACT_MARK)}
        bad = {m: h for m, h in hits.items() if h}
        need(not bad, f"forgotten text still on disk: {bad}")
        box["detail"] = f"scanned {sum(len(f) for _d, _s, f in os.walk(eng.cg_home))} files"


def _hf_env(args) -> dict:
    env = {"HF_HOME": args.hf_home} if args.hf_home else {}
    if args.ocr_helper:
        env["CG_OCR_HELPER"] = args.ocr_helper
    return env


def _run(checks: Checks, eng: Engine, corpus: dict, world: str, args) -> None:
    prof = eng.get("/api/v1/memory_status").get("profile") or "default"
    memory = prof.get("name") if isinstance(prof, dict) else prof
    files = corpus["files"]
    with checks.step("first memory is the universal ontology") as box:
        topo = eng.get("/api/v1/topology")
        need(topo.get("vertical") == "universal", f"vertical={topo.get('vertical')!r}")
        box["detail"] = f"memory {memory!r}"

    # 1. the watcher: every file of the mixed corpus, the way watch.rs feeds it
    results = {}
    for name, path in files.items():
        root = corpus["inbox"] if path.startswith(corpus["inbox"]) else corpus["watched"]
        wid = "inbox" if root == corpus["inbox"] else "w1"
        with checks.step(f"watcher ingest: {name}") as box:
            t0 = time.monotonic()
            r = watcher_ingest(eng, path, root, memory, wid)
            results[name] = r
            out = r["out"]
            need(out.get("extracted") is True, f"not extracted: {json.dumps(out)[:400]}")
            need(r["why"] == "new", f"resolve said {r['why']!r} for a new file")
            need(r["recorded"] is not None, "the source was not recorded")
            det = [f"{time.monotonic() - t0:.1f}s", f"parser={out.get('parser')}"]
            if name.endswith(".pdf"):
                need(out.get("parser") == "pypdfium2", f"PDF read by {out.get('parser')!r}")
            if name == "scanned-2p.pdf":
                ocr = out.get("ocr") or {}
                need(ocr.get("status") == "ok", f"OCR status {ocr}")
                doc = eng.get("/api/v1/document/" + urllib.parse.quote(r["doc_id"], safe=""))
                need(SCAN_EXPECT in " ".join((doc.get("text") or "").split()),
                     "OCR text missing the expected sentence")
                det.append(f"OCR {ocr.get('pages_ocr')} pages")
            if name.endswith((".csv", ".xlsx")):
                created = (out.get("tables") or {}).get("created") or []
                need(created, f"no table created: {json.dumps(out)[:300]}")
                det.append(f"tables {[t.get('sql_name') for t in created]}")
            box["detail"] = ", ".join(det)
    if "Headcount.xlsx" not in files:
        checks.warn("watcher ingest: xlsx", "openpyxl not available to write the fixture")

    with checks.step("sources list shows every watched file as present") as box:
        rows = eng.get(f"/api/v1/sources?profile={urllib.parse.quote(memory)}")
        rows = rows.get("sources") if isinstance(rows, dict) else rows
        rows = rows if isinstance(rows, list) else list((rows or {}).values())
        present = {r.get("doc_id") for r in rows if r.get("state") == "present"}
        missing = [n for n, r in results.items() if r["doc_id"] not in present]
        need(not missing, f"not recorded as present: {missing}")
        box["detail"] = f"{len(present)} present"

    # 2. watcher edge cases
    md = "Harbor Analytics - Management Overview.md"
    with checks.step("watcher: an unchanged file is the same document, not re-extracted") as box:
        r = watcher_ingest(eng, files[md], corpus["watched"], memory, "w1")
        need(r["why"] == "same_path", f"resolve said {r['why']!r}")
        need(r["doc_id"] == results[md]["doc_id"], "a different doc id")
        need(r["out"].get("unchanged") is True, f"re-ingested: {json.dumps(r['out'])[:200]}")
    with checks.step("watcher: a MOVED file keeps its document") as box:
        src = files["Board Minutes - Q2 2026.md"]
        dst = os.path.join(corpus["watched"], "archive", "Board Minutes Q2.md")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(src, dst)
        watcher_gone(eng, src, results["Board Minutes - Q2 2026.md"]["doc_id"], memory)
        r = watcher_ingest(eng, dst, corpus["watched"], memory, "w1")
        need(r["why"] == "moved", f"resolve said {r['why']!r}: {r['resolved']}")
        need(r["doc_id"] == results["Board Minutes - Q2 2026.md"]["doc_id"], "new doc id on move")
        box["detail"] = f"{r['doc_id']} now at archive/"
    with checks.step("watcher: a COPY into the Inbox is the same document (duplicate)") as box:
        cp = os.path.join(corpus["inbox"], "Overview copy.md")
        shutil.copy(files[md], cp)
        r = watcher_ingest(eng, cp, corpus["inbox"], memory, "inbox")
        need(r["why"] == "duplicate", f"resolve said {r['why']!r}")
        need(r["doc_id"] == results[md]["doc_id"], "a twin document was made")
    with checks.step("watcher: a DELETED file is archived, never forgotten") as box:
        csvp = files["Pipeline.csv"]
        did = results["Pipeline.csv"]["doc_id"]
        os.remove(csvp)
        watcher_gone(eng, csvp, did, memory)
        srcs = eng.get(f"/api/v1/sources?profile={urllib.parse.quote(memory)}&doc_id="
                       f"{urllib.parse.quote(did)}")
        rows = srcs.get("sources") if isinstance(srcs, dict) else srcs
        rows = rows if isinstance(rows, list) else list((rows or {}).values())
        need(any(r.get("state") == "missing" for r in rows), f"not marked missing: {srcs}")
        docs = eng.get("/api/v1/documents?limit=200")
        need(any(d.get("doc_id") == did for d in docs.get("documents") or []),
             "the document was dropped with its file")
        need(any(t.get("doc_id") == did for t in eng.get("/api/v1/tables").get("tables") or []),
             "its table was dropped with its file")

    # 3. background extraction settles
    with checks.step("background extraction settles") as box:
        t0 = time.monotonic()
        st = eng.wait_extraction_idle(timeout=900)
        rows = st.get("documents") or []
        bad = [r for r in rows if r.get("state") not in ("done", "skipped")]
        need(not bad, f"extraction failed: {bad[:3]}")
        box["detail"] = f"{time.monotonic() - t0:.0f}s, counts {st.get('counts')}"

    # 3b. the whole e2e corpus in: a no-model memory must still GROW A GRAPH (tentative facts are
    #     the default without a local model — an empty graph here is the regression to catch)
    with checks.step("graph grows without a model: ≥ 25 entities, ≥ 5 relationships") as box:
        ids = []
        for f in sorted(os.listdir(E2E_CORPUS)):
            dst = os.path.join(corpus["watched"], f)
            if f.startswith(".") or os.path.exists(dst):
                continue
            shutil.copy(os.path.join(E2E_CORPUS, f), dst)
            r = watcher_ingest(eng, dst, corpus["watched"], memory, "w1")
            need(r["out"].get("extracted"), f"{f}: {json.dumps(r['out'])[:200]}")
            ids.append(r["doc_id"])
        eng.wait_extraction_idle(timeout=900)
        g = graph_facts(eng)
        ne, nr = len(g["nodes"]), len(g["edges"])
        box["metrics"] = {"entities": ne, "relationships": nr}
        need(ne >= 25 and nr >= 5, f"{ne} entities, {nr} relationships after the e2e corpus "
                                   f"(want ≥ 25 and ≥ 5)")
        box["detail"] = f"{ne} entities, {nr} relationships (e2e corpus + the mixed corpus)"

    # 4. tables with cell citations
    tables = eng.get("/api/v1/tables").get("tables") or []
    by_doc = {t.get("doc_id"): t for t in tables}
    with checks.step("table query: CSV sum with cell citations") as box:
        t = by_doc.get(results["Pipeline.csv"]["doc_id"])
        need(t, f"no table for the CSV: {tables}")
        q = eng.post("/api/v1/tables/query", {"sql": f'SELECT SUM(value) AS total FROM "{t["sql_name"]}"'})
        row = (q.get("rows") or [{}])[0]
        need(row.get("values") == [515000], f"sum wrong: {row}")
        need(row.get("citations"), f"uncited: {q}")
        box["detail"] = f"total 515000, {len(row['citations'])} citations"
    if "Headcount.xlsx" in files:
        with checks.step("table query: xlsx group-by with cell citations") as box:
            t = by_doc.get(results["Headcount.xlsx"]["doc_id"])
            need(t, "no table for the xlsx")
            q = eng.post("/api/v1/tables/query", {"sql": f'SELECT region, SUM(headcount) AS n FROM '
                                                         f'"{t["sql_name"]}" GROUP BY region ORDER BY region'})
            vals = [r.get("values") for r in q.get("rows") or []]
            need(vals == [["EMEA", 59], ["NA", 23]], f"wrong: {vals}")
            need(all(r.get("citations") for r in q.get("rows") or []), "a row is uncited")
    with checks.step("tables: a write through the query route is refused") as box:
        t = by_doc.get(results["Pipeline.csv"]["doc_id"])
        eng.post("/api/v1/tables/query", {"sql": f'DELETE FROM "{t["sql_name"]}"'},
                 ok_codes=(400, 403, 422))

    # 5. schema edit + undo (entity ids survive the rename)
    with checks.step("schema: rename a type, then undo — ids survive") as box:
        view = eng.get("/api/v1/schema")
        types = [t for t in view.get("types") or [] if (t.get("count") or 0) > 0]
        need(types, f"no populated type to rename: {[t.get('key') for t in view.get('types') or []]}")
        typ = sorted(types, key=lambda t: -t["count"])[0]
        before = graph_facts(eng)
        pv = eng.post("/api/v1/schema/preview", {"op": "rename_type", "from": typ["key"],
                                                 "to": typ["key"] + "_gate"})
        ap = eng.post("/api/v1/schema/apply", {"op": "rename_type", "from": typ["key"],
                                               "to": typ["key"] + "_gate",
                                               "preview_fingerprint": pv["preview_fingerprint"]})
        need(ap.get("applied"), f"not applied: {ap}")
        keys = {t["key"] for t in eng.get("/api/v1/schema").get("types") or []}
        need(typ["key"] + "_gate" in keys and typ["key"] not in keys, f"rename not visible: {keys}")
        mid = graph_facts(eng)
        need(set(mid["nodes"]) == set(before["nodes"]), "entity ids changed on rename")
        hist = eng.get("/api/v1/schema/history").get("history") or []
        need(hist and hist[0].get("kind") == "type_renamed", f"history head {hist[:1]}")
        u = eng.post("/api/v1/schema/undo", {"change_id": hist[0]["change_id"]})
        need(u.get("undoes") == hist[0]["change_id"], f"undo: {u}")
        keys = {t["key"] for t in eng.get("/api/v1/schema").get("types") or []}
        need(typ["key"] in keys, "undo did not restore the type")
        after = graph_facts(eng)
        d = diff_facts(before, after)
        need(not d, f"graph differs after rename+undo: {d}")
        box["detail"] = f"{typ['key']} ({typ['count']}) → {typ['key']}_gate → back; graph identical"

    # 6. packs: activate one, see its types, deactivate
    with checks.step("packs: activate and deactivate a domain pack") as box:
        packs = eng.get("/api/v1/schema/packs").get("packs") or []
        need(packs, "no packs")
        off = [p for p in packs if p.get("status") != "active"]
        pk = (off or packs)[0]
        r = eng.post("/api/v1/schema/packs", {"pack": pk["pack"], "enabled": True})
        topo = {e["key"] for e in eng.get("/api/v1/topology").get("entities") or []}
        want = set(pk.get("types") or [])
        need(want <= topo, f"pack {pk['pack']} types not in the topology: {sorted(want - topo)}")
        r2 = eng.post("/api/v1/schema/packs", {"pack": pk["pack"], "enabled": False})
        st = {p["pack"]: p.get("status") for p in eng.get("/api/v1/schema/packs").get("packs") or []}
        need(st.get(pk["pack"]) != "active", f"still active after off: {st.get(pk['pack'])}")
        box["detail"] = f"{pk['pack']}: +{sorted(want)}; after off: {st.get(pk['pack'])}"
        box["metrics"] = {"on": str(r)[:200], "off": str(r2)[:200]}

    # 7. activity undo EQUALITY
    with checks.step("activity undo: the graph after undo equals the graph before") as box:
        # Without a local model the tentative tier is off (findings wait for a person), so turn it
        # on explicitly: the new document's findings are then WRITTEN, and undo must remove them.
        tent0 = ((eng.get("/api/v1/autonomy").get("tentative") or {}).get("setting")) or "auto"
        eng.post("/api/v1/autonomy", {"tentative": "on"})
        before = graph_facts(eng)
        head0 = eng.get("/api/v1/activity?limit=1").get("head")
        p = os.path.join(corpus["inbox"], "Belvane Robotics.txt")
        with open(p, "w") as fh:
            fh.write(UNDO_DOC)
        r = watcher_ingest(eng, p, corpus["inbox"], memory, "inbox")
        eng.wait_extraction_idle(timeout=600, doc_ids=[r["doc_id"]])
        mid = graph_facts(eng)
        feed = eng.get("/api/v1/activity?limit=200")
        groups = [e for e in feed.get("entries") or []
                  if (e.get("undo") or {}).get("available") and r["doc_id"] in json.dumps(e)]
        if not groups:
            box["status"] = "warn"
            box["detail"] = (f"extraction of the new document wrote nothing to undo "
                             f"(graph delta: {diff_facts(before, mid) or 'none'})")
        else:
            for g in groups:
                eng.post("/api/v1/activity/undo", {"group_id": g["group_id"]})
            after = graph_facts(eng)
            d = diff_facts(before, after)
            need(not d, f"after undoing {len(groups)} group(s): {d}")
            feed2 = eng.get("/api/v1/activity?limit=50")
            need(any(e.get("kind") == "undo" for e in feed2.get("entries") or []), "no undo marker")
            box["detail"] = (f"{len(groups)} group(s) undone; +{len(set(mid['nodes']) - set(before['nodes']))}"
                             f" entities came and went; head {head0}→{feed2.get('head')}")
        eng.post("/api/v1/autonomy", {"tentative": tent0})

    with checks.step("activity undo: a person's accept, undone, leaves the graph as it was") as box:
        pend = eng.get("/api/v1/proposals?status=pending&limit=500").get("proposals") or []
        ent = next((x for x in pend if (x.get("change") or {}).get("kind") == "entity"), None)
        need(ent, "no pending entity proposal to accept")
        before = graph_facts(eng)
        eng.post("/api/v1/proposals/accept", {"proposal_id": ent["proposal_id"]})
        mid = graph_facts(eng)
        need(diff_facts(before, mid), "accepting changed nothing in the graph")
        feed = eng.get("/api/v1/activity?limit=50").get("entries") or []
        g = next((e for e in feed if e.get("kind") == "review"
                  and ent["proposal_id"] in json.dumps(e.get("undo") or {})), None)
        need(g, f"no review entry for the accept: {[e.get('kind') for e in feed[:5]]}")
        eng.post("/api/v1/activity/undo", {"group_id": g["group_id"]})
        d = diff_facts(before, graph_facts(eng))
        need(not d, f"after undo: {d}")
        box["detail"] = f"accepted {ent['change'].get('entity_key')!r} → undone; graph identical"

    # 8. spot-checks and their effects
    with checks.step("spot-check: answers are recorded and take effect") as box:
        a0 = eng.get("/api/v1/autonomy")
        n0 = sum((s.get("n") or 0) + (s.get("unsure") or 0) for s in a0.get("strata") or [])
        cards = eng.get("/api/v1/spotcheck/next").get("cards") or []
        need(cards, "the engine served no cards")
        effects = []
        c = cards[0]
        out = eng.post("/api/v1/spotcheck/answer", {"id": c["id"], "verdict": "right"})
        need(out.get("recorded"), f"not recorded: {out}")
        effects.append(f"right/{c['status']}→{out.get('effect')}")
        want = {"pending": "accepted", "auto": "confirmed", "tentative": "confirmed"}.get(c["status"])
        need(want is None or out.get("effect") == want, f"'right' on {c['status']} → {out.get('effect')}")
        again = eng.post("/api/v1/spotcheck/answer", {"id": c["id"], "verdict": "wrong"})
        need(again.get("already_answered"), f"a second answer was accepted: {again}")
        cards = eng.get("/api/v1/spotcheck/next").get("cards") or []
        wrong = next((x for x in cards if x.get("status") in ("auto", "tentative")), None) or \
            (cards[0] if cards else None)
        if wrong:
            out = eng.post("/api/v1/spotcheck/answer", {"id": wrong["id"], "verdict": "wrong"})
            effects.append(f"wrong/{wrong['status']}→{out.get('effect')}")
            want = "rejected" if wrong["status"] == "pending" else "undone_and_rejected"
            need(out.get("effect") == want, f"'wrong' on {wrong['status']} → {out.get('effect')}")
            pr = eng.get("/api/v1/proposals?status=rejected&limit=500").get("proposals") or []
            need(any(x.get("proposal_id") == wrong["proposal_id"] for x in pr),
                 "the 'wrong' finding is not rejected")
        a1 = eng.get("/api/v1/autonomy")
        n1 = sum((s.get("n") or 0) + (s.get("unsure") or 0) for s in a1.get("strata") or [])
        need(n1 > n0, f"answers did not reach /autonomy ({n0} → {n1})")
        box["detail"] = f"{', '.join(effects)}; strata answers {n0} → {n1}"

    # 9. context pack
    with checks.step("context pack: a cited brief with numbered sources") as box:
        cp = eng.post("/api/v1/context_pack", {"question": "Who leads Harbor Analytics?",
                                               "format": "markdown"})
        md_ = cp.get("markdown") or cp.get("text") or cp.get("pack") or ""
        if not isinstance(md_, str):
            md_ = json.dumps(md_)
        need("[1]" in md_ and "Sources" in md_, f"no numbered sources: {json.dumps(cp)[:300]}")
        box["detail"] = f"{len(md_)} chars, ~{cp.get('tokens') or cp.get('token_estimate')} tokens"

    # 10. forget + redact leave no trace (search + vectors + tables here; bytes after stop)
    fdoc, rdoc = _no_trace_docs(eng, corpus, memory)
    for label, mark, doc_id, verb in (("forget", FORGET_MARK, fdoc, "forget"),
                                      ("redact", REDACT_MARK, rdoc, "redact")):
        with checks.step(f"{label}: gone from search, vectors and tables") as box:
            if verb == "forget":
                eng.post(f"/api/v1/documents/{urllib.parse.quote(doc_id, safe='')}/forget",
                         {"cascade": True})
            else:
                eng.post("/api/v1/redact", {"doc_id": doc_id})
            for rerank in (False, True):
                res = eng.post("/api/v1/search", {"query": mark, "rerank": rerank, "top_k": 10})
                hits = [p_ for p_ in res.get("passages") or []
                        if p_.get("doc_id") == doc_id or mark in (p_.get("text") or "")]
                need(not hits, f"search (rerank={rerank}) still returns it: {hits[:1]}")
            docs = eng.get("/api/v1/documents?limit=500").get("documents") or []
            need(not any(d.get("doc_id") == doc_id and not d.get("redacted") for d in docs),
                 "still listed as a live document")
            tabs = eng.get("/api/v1/tables").get("tables") or []
            need(not any(t.get("doc_id") == doc_id for t in tabs), "its table survived")
            box["detail"] = f"{doc_id}"


def _no_trace_docs(eng: Engine, corpus: dict, memory: str):
    """Two documents carrying unique markers — each with a CSV twin whose cells carry it too."""
    ids = []
    for mark, stem in ((FORGET_MARK, "Forget me"), (REDACT_MARK, "Redact me")):
        p = os.path.join(corpus["inbox"], f"{stem}.csv")
        with open(p, "w") as fh:
            fh.write(f"Code,Note,Amount\nA1,{mark} ledger line,100\nA2,{mark} second line,250\n")
        r = watcher_ingest(eng, p, corpus["inbox"], memory, "inbox")
        need(r["out"].get("extracted"), f"{stem}: {r['out']}")
        res = eng.post("/api/v1/search", {"query": f"{mark} ledger line", "top_k": 5})
        need(any(x.get("doc_id") == r["doc_id"] for x in res.get("passages") or []),
             f"{stem}: not searchable before removal")
        ids.append(r["doc_id"])
    eng.wait_extraction_idle(timeout=600, doc_ids=ids)
    return ids


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--bin", help="the frozen cg-sidecar to test")
    g.add_argument("--source", action="store_true", help="run desktop/sidecar.py from this tree")
    ap.add_argument("--python", default=sys.executable, help="python for --source")
    ap.add_argument("--hf-home", help="HF_HOME for the engine (default: the frozen bundle's own)")
    ap.add_argument("--engine-log", help="write the engine's output here")
    ap.add_argument("--ocr-helper", help="cg-ocr for --source (the frozen engine carries its own)")
    return ap


if __name__ == "__main__":
    stage_main(journey, _parser)
