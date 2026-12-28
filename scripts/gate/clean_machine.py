"""The clean-machine test — the most realistic fresh-user run possible on this Mac without admin.

    python scripts/gate/clean_machine.py --app <CanonGraph.app> [--result out.json] [--keep]
    scripts/clean_machine_test.sh [<CanonGraph.app>]            # the same, standalone

THE PRODUCT runs as a person who just downloaded it would run it:
  * a brand-new temp HOME (no ~/.canongraph, no ~/.cache/huggingface, no client configs), the
    built app COPIED into a temp `Applications` folder inside it (codesign re-verified there);
  * an environment built from nothing: HOME, PATH=/usr/bin:/bin, TMPDIR, LANG — no uv, Python,
    node or Homebrew on PATH, no HF_HOME, no CANONGRAPH_HOME, no dev variables;
  * every product process under `sandbox-exec` with a profile that DENIES: all outbound network
    except loopback; exec of any Python / uv / node / brew (/usr/bin/python3, /opt/homebrew,
    /usr/local, ~/.local, ~/.cargo, ~/.pyenv); and reads of the OWNER's HF cache and memories.
    So "works offline, needs no developer tools, borrows nothing from this machine" is enforced,
    not assumed.
It then walks the first run: the app binary installs its launchers (`--install-mcp-launcher`,
the same code every launch runs), the engine starts exactly as the app starts it, a FIRST MEMORY
is created, the e2e corpus + a scanned PDF are ingested (OCR, extraction, search, answers
asserted), Claude Desktop is connected through `/v1/clients/connect` and the command in ITS config
file is launched and driven over stdio MCP (list tools, search, add a document) WHILE the app's
engine keeps the same memory open (two engines, one memory: each sees the other's writes), the
Claude Code integration is installed and its SessionStart hook runs through the app's launcher —
and finally everything is removed and checked gone.

THE OBSERVER (this script, the dev venv's `mcp` client) runs outside the sandbox; it only talks to
the product over HTTP and stdio.

What this cannot prove — a different macOS user, Gatekeeper on a quarantined download, a machine
that has never had Xcode tools — is the manual VM / second-account test in docs/RELEASING.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import (REPO, Checks, Engine, GateError, free_port, need,  # noqa: E402
                                 spawn, stage_main, stop, tail)

CORPUS = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
SCAN = os.path.join(REPO, "desktop", "fixtures", "scanned-2p.pdf")
SCAN_EXPECT = "Maria Jensen was appointed Chief Financial Officer"
MCP_DOC = ("Quillon Maritime signed a five-year charter with Harbor Analytics in August 2026. "
           "Oskar Lindqvist leads the Quillon Maritime account.")
SLIM_TOOLS = ["manage", "map", "read", "remember", "run_script", "search", "what_changed"]
FORBIDDEN_TOOLS = ("uv", "node", "npm", "brew", "canongraph")


def sandbox_profile(real_home: str) -> str:
    rh = real_home.replace('"', '\\"')
    return ("(version 1)(allow default)"
            "(deny network-outbound)"
            '(allow network-outbound (remote ip "localhost:*"))'
            "(allow network-outbound (remote unix-socket))"
            "(deny process-exec"
            ' (literal "/usr/bin/python3") (regex #"^/usr/bin/python") (regex #"^/usr/bin/pip") (regex #"^/Library/Frameworks/Python")'
            ' (subpath "/opt/homebrew") (subpath "/usr/local")'
            f' (subpath "{rh}/.local") (subpath "{rh}/.cargo") (subpath "{rh}/.pyenv")'
            f' (subpath "{rh}/.nvm"))'
            f'(deny file-read* (subpath "{rh}/.cache/huggingface") (subpath "{rh}/.canongraph"))')


class Box:
    """The temp machine: HOME, Applications, the app copy, the clean env, the sandbox."""

    def __init__(self, app: str, keep: bool):
        self.root = tempfile.mkdtemp(prefix="cg-gate-clean-")
        self.home = os.path.join(self.root, "home")
        self.apps = os.path.join(self.home, "Applications")
        self.tmp = os.path.join(self.root, "tmp")
        for d in (self.home, self.apps, self.tmp):
            os.makedirs(d)
        self.app = os.path.join(self.apps, "CanonGraph.app")
        self.src_app = app
        self.keep = keep
        self.real_home = os.path.expanduser("~")
        self.profile = sandbox_profile(self.real_home)
        self.env = {"HOME": self.home, "PATH": "/usr/bin:/bin", "TMPDIR": self.tmp + "/",
                    "LANG": "en_US.UTF-8", "USER": os.environ.get("USER", "user")}

    def wrap(self, cmd):
        return ["/usr/bin/sandbox-exec", "-p", self.profile, *cmd]

    def run(self, cmd, **kw):
        return subprocess.run(self.wrap(cmd), env=self.env, capture_output=True, text=True,
                              cwd=self.home, timeout=kw.pop("timeout", 120), **kw)

    @property
    def engine(self):
        return os.path.join(self.app, "Contents", "Resources", "engine", "cg-sidecar")

    @property
    def support(self):
        return os.path.join(self.home, "Library", "Application Support", "CanonGraph")


async def drive_mcp(box: Box, command: str, args, memory: str) -> dict:
    """Launch the client-config command EXACTLY (sandboxed, clean env) and drive it over stdio."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command="/usr/bin/sandbox-exec",
                                   args=["-p", box.profile, command, *args], env=dict(box.env),
                                   cwd=box.home)
    out: dict = {}
    t0 = time.monotonic()
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await asyncio.wait_for(s.initialize(), 180)
            out["init_s"] = round(time.monotonic() - t0, 1)
            out["tools"] = sorted(t.name for t in (await s.list_tools()).tools)
            res = await s.call_tool("search", {"query": "Who was appointed Chief Financial Officer?",
                                               "top_k": 5})
            out["search"] = res.content[0].text if res.content else ""
            # the seven-tool surface: writes go through `manage`
            res = await s.call_tool("manage", {"action": "ingest_document", "args": {
                "doc_id": "mcp-note-quillon", "text": MCP_DOC, "source": "clean-machine MCP client"}})
            out["ingest"] = res.content[0].text if res.content else ""
            out["ingest_error"] = bool(getattr(res, "isError", False))
            # the REST engine's earlier write, seen from this second engine
            res = await s.call_tool("search", {"query": "Meridian Freight contract renewal", "top_k": 5})
            out["search2"] = res.content[0].text if res.content else ""
    return out


def clean_machine(checks: Checks, args) -> None:
    app = os.path.abspath(args.app)
    need(os.path.isdir(app), f"no app at {app} — build it first (desktop/build.sh --no-install)")
    box = Box(app, args.keep)
    box.owner_before = owner_snapshot(box.real_home)
    eng = None
    try:
        _walk(checks, box)
    finally:
        eng = getattr(box, "eng", None)
        if eng:
            eng.stop()
        with checks.step("cleanup: everything removed, nothing left running") as b:
            if box.keep:
                b["status"], b["detail"] = "warn", f"--keep: left {box.root}"
            else:
                shutil.rmtree(box.root, ignore_errors=True)
                need(not os.path.exists(box.root), f"{box.root} survived rm -rf")
                left = subprocess.run(["pgrep", "-fl", box.root], capture_output=True,
                                      text=True).stdout.strip()
                need(not left, f"still running: {left[:300]}")
                b["detail"] = "temp HOME, app copy, memory and client configs deleted"


def _walk(checks: Checks, box: Box) -> None:
    with checks.step("fresh machine: temp HOME + the app copied into a temp Applications") as b:
        subprocess.run(["/bin/cp", "-cR", box.src_app, box.app], check=True)
        v = subprocess.run(["codesign", "--verify", "--deep", "--strict", box.app],
                           capture_output=True, text=True)
        need(v.returncode == 0, f"the copied app does not verify: {v.stderr[-300:]}")
        present = subprocess.run(
            ["/bin/sh", "-c", "for t in " + " ".join(FORBIDDEN_TOOLS) +
             "; do command -v $t; done; ls -a \"$HOME\""], env=box.env, capture_output=True,
            text=True).stdout.split()
        found = [p for p in present if p.startswith("/")]
        need(not found, f"developer tools visible on the clean PATH: {found}")
        home_entries = sorted(set(present) - {".", ".."})
        need(home_entries == ["Applications"], f"HOME is not fresh: {home_entries}")
        py = subprocess.run(box.wrap(["/usr/bin/python3", "-c", "print(1)"]), env=box.env,
                            capture_output=True, text=True)
        need(py.returncode != 0, "the sandbox let /usr/bin/python3 run")
        pip = subprocess.run(box.wrap(["/usr/bin/pip3", "--version"]), env=box.env, capture_output=True, text=True)
        need(pip.returncode != 0, "the sandbox let /usr/bin/pip3 run")
        net = subprocess.run(box.wrap(["/usr/bin/curl", "-sS", "-m", "8", "-o", "/dev/null",
                                       "https://huggingface.co"]), env=box.env,
                             capture_output=True, text=True)
        need(net.returncode != 0, "the sandbox let the internet through")
        b["detail"] = (f"HOME {box.home}; PATH=/usr/bin:/bin; no uv/node/brew/canongraph; "
                       "python3/pip3 exec (the macOS stubs) + internet + the owner's HF cache and memories DENIED")

    with checks.step("the app binary installs its launchers (as every launch does)") as b:
        exe = os.path.join(box.app, "Contents", "MacOS", "canongraph-desktop")
        r = box.run([exe, "--install-mcp-launcher"])
        need(r.returncode == 0, f"exit {r.returncode}: {r.stderr[-400:]}")
        launcher = r.stdout.strip()
        need(launcher == os.path.join(box.support, "bin", "canongraph-mcp"), f"launcher at {launcher!r}")
        rec = open(os.path.join(box.support, "app-path")).read().strip()
        need(rec == box.app, f"recorded app path {rec!r}")
        need(os.access(os.path.join(box.support, "bin", "canongraph"), os.X_OK), "no CLI launcher")
        box.launcher = launcher
        b["detail"] = "~/Library/Application Support/CanonGraph/bin/{canongraph-mcp,canongraph}"

    with checks.step("the engine starts in the clean env, offline, exactly as the app starts it") as b:
        eng = Engine(binary=box.engine, home=box.home,
                     canongraph_home=os.path.join(box.home, ".canongraph"),
                     wrap=["/usr/bin/sandbox-exec", "-p", box.profile],
                     log_path=os.path.join(box.root, "engine.log"))
        # the app's environment for its engine (engine.rs) — and NOTHING from Engine's defaults
        # that the app does not set (CANONGRAPH_HOME / CG_INGEST_ROOTS are the product's defaults)
        eng.env = {**box.env, "CG_AUTH_TOKEN": eng.token, "CG_PARENT_PID": str(os.getpid()),
                   "CG_SPOTTER": "on", "CG_MCP_LAUNCHER": box.launcher}
        box.eng = eng
        eng.start(timeout=240)
        b["detail"] = f"ready in {eng.ready_ms} ms"
        b["metrics"] = {"cold_start_ms": eng.ready_ms}

    eng = box.eng
    memory = "my-first-memory"
    with checks.step("a first memory is created and selected") as b:
        eng.post("/api/v1/profiles", {"name": memory})
        eng.post("/api/v1/use_profile", {"name": memory})
        st = eng.get("/api/v1/memory_status")
        prof = st.get("profile")
        name = prof.get("name") if isinstance(prof, dict) else prof
        need(name == memory, f"active memory {name!r}")
        topo = eng.get("/api/v1/topology")
        need(topo.get("vertical") == "universal", f"vertical={topo.get('vertical')!r}")
        need(os.path.isdir(os.path.join(box.home, ".canongraph")), "no ~/.canongraph in the temp HOME")
        b["detail"] = f"{memory!r}, universal ontology, under the temp HOME"

    docs_dir = os.path.join(box.home, "Documents", "Harbor")
    os.makedirs(docs_dir)
    for fn in sorted(os.listdir(CORPUS)):
        shutil.copy(os.path.join(CORPUS, fn), docs_dir)
    shutil.copy(SCAN, os.path.join(docs_dir, "scanned-2p.pdf"))
    doc_ids = {}
    with checks.step("the e2e corpus + a scanned PDF ingest (drag-and-drop route)") as b:
        for fn in sorted(os.listdir(docs_dir)):
            out = eng.post("/api/v1/ingest_file", {"path": os.path.join(docs_dir, fn),
                                                   "profile": memory}, timeout=600)
            need(out.get("extracted") is True or out.get("doc_id"), f"{fn}: {json.dumps(out)[:300]}")
            doc_ids[fn] = out.get("doc_id")
            if fn == "scanned-2p.pdf":
                ocr = out.get("ocr") or {}
                need(ocr.get("status") == "ok", f"OCR: {ocr}")
        b["detail"] = f"{len(doc_ids)} files"

    with checks.step("OCR: the scanned PDF's text is in the memory") as b:
        doc = eng.get("/api/v1/document/" + urllib.parse.quote(doc_ids["scanned-2p.pdf"], safe=""))
        need(SCAN_EXPECT in " ".join((doc.get("text") or "").split()), "OCR sentence missing")
        b["detail"] = "Apple Vision via the bundled cg-ocr"

    with checks.step("extraction grows a graph (bundled GLiNER2, no model download)") as b:
        eng.wait_extraction_idle(timeout=900)
        # what was FOUND. The graph draws only names with evidence behind them (spine.py: two documents, a
        # role with a relation, a figure...), and these files name different people: few or none is right.
        mem = next(m for m in eng.get("/api/v1/memory_status")["memories"] if m["name"] == memory)
        need(mem["entities"] >= 15, f"{mem['entities']} entities")
        deadline, g = time.monotonic() + 60, {}
        while time.monotonic() < deadline and not g.get("nodes"):
            g = eng.get("/api/v1/viewdata?limit=5000").get("graph") or {}
            time.sleep(1)
        need(g.get("nodes"), "the graph view never drew anything")
        b["detail"] = f"{mem['entities']} entities, {mem['relationships']} relationships; {len(g['nodes'])} drawn"
        b["metrics"] = {"entities": mem["entities"], "relationships": mem["relationships"]}

    with checks.step("search finds the scanned PDF's sentence and a markdown fact") as b:
        r = eng.post("/api/v1/search", {"query": "Who was appointed Chief Financial Officer?",
                                        "top_k": 5})
        hits = r.get("passages") or r.get("results") or []
        need(any("Maria Jensen" in json.dumps(h) for h in hits[:5]), f"top 5: {json.dumps(hits)[:400]}")
        r2 = eng.post("/api/v1/search", {"query": "Meridian Freight", "top_k": 5})
        need(r2.get("passages") or r2.get("results"), "no hits for Meridian Freight")
        b["detail"] = "CFO question → the OCR'd scan in the top 5"

    with checks.step("answers: cited passages without a local model") as b:
        a = eng.post("/api/v1/answer", {"query": "Who is the Chief Financial Officer?", "top_k": 5},
                     timeout=300)
        blob = json.dumps(a)
        need("Maria Jensen" in blob, f"answer payload lacks the fact: {blob[:500]}")
        need(any(k in a for k in ("passages", "citations", "sources", "results", "answer")),
             f"unexpected answer shape: {sorted(a)[:10]}")
        b["detail"] = f"keys {sorted(a)[:6]}"

    with checks.step("Connect Claude Desktop (no CLI installed) → the config names the app's launcher") as b:
        st = eng.get("/api/v1/clients/connect")
        need(st.get("command_kind") == "app", f"command {st.get('command')!r} kind {st.get('command_kind')!r}")
        out = eng.post("/api/v1/clients/connect", {"client": "claude_desktop", "memory": memory})
        cfg_path = os.path.join(box.home, "Library", "Application Support", "Claude",
                                "claude_desktop_config.json")
        entry = json.load(open(cfg_path))["mcpServers"]["canongraph"]
        need(entry["command"] == box.launcher and ".app/" not in entry["command"], f"{entry}")
        need("token" not in json.dumps(entry).lower(), "a secret in the client config")
        box.entry = entry
        b["detail"] = f"{out.get('config_path', cfg_path).replace(box.home, '~')}: {entry['args']}"

    with checks.step("no account: the launchers serve with no sign-in") as b:
        r = box.run([box.entry["command"], *box.entry["args"]], input="", timeout=120)
        need(r.returncode != 3 and "Traceback" not in r.stderr and "ModuleNotFoundError" not in r.stderr, f"MCP launcher exit {r.returncode}: {r.stderr[-300:]}")
        need("sign in" not in r.stderr.lower(), f"a sign-in message: {r.stderr[-300:]}")
        b["detail"] = "canongraph-mcp starts with no entitlement file and no verifier"

    with checks.step("the Claude Desktop command, driven over stdio MCP, beside the running app engine") as b:
        res = asyncio.run(drive_mcp(box, box.entry["command"], box.entry["args"], memory))
        need(res["tools"] == SLIM_TOOLS, f"tools {res['tools']}")
        need("Maria Jensen" in res["search"], f"MCP search: {res['search'][:300]}")
        need(not res["ingest_error"], f"MCP ingest_document failed: {res['ingest'][:300]}")
        need("Meridian" in res["search2"], "the MCP engine does not see the app engine's documents")
        b["detail"] = (f"initialize {res['init_s']}s, {len(res['tools'])} tools, search + a document added OK; "
                       "the app engine held the same memory throughout")
        b["metrics"] = {"mcp_init_s": res["init_s"]}

    with checks.step("two engines, one memory: the app engine sees the MCP client's write") as b:
        deadline = time.monotonic() + 60
        hit = False
        while time.monotonic() < deadline and not hit:
            r = eng.post("/api/v1/search", {"query": "Quillon Maritime charter", "top_k": 5})
            hit = "Quillon" in json.dumps(r.get("passages") or r.get("results") or [])
            if not hit:
                time.sleep(2)
        need(hit, "the REST engine never saw the document the MCP engine wrote")
        # the list serves its last answer while it refreshes: another engine's write shows up shortly after
        t0, listed = time.monotonic(), False
        while time.monotonic() - t0 < 30 and not listed:
            docs = eng.get("/api/v1/documents?limit=500").get("documents") or []
            listed = any(d.get("doc_id") == "mcp-note-quillon" for d in docs)
            if not listed:
                time.sleep(0.5)
        need(listed, "not in the document list after 30 s")
        b["detail"] = f"search, then the document list {time.monotonic() - t0:.1f}s later; no restart"

    with checks.step("Connect Claude Code → skills + hooks + server; its hook runs the app's engine") as b:
        pv = eng.get(f"/api/v1/integrations/claude-code?memory={urllib.parse.quote(memory)}")
        need(pv.get("changes") and not pv.get("installed"), f"preview: {json.dumps(pv)[:300]}")
        out = eng.post("/api/v1/clients/connect", {"client": "claude_code", "memory": memory})
        need(out.get("integration"), f"{json.dumps(out)[:300]}")
        skills = sorted(os.listdir(os.path.join(box.home, ".claude", "skills")))
        need(len(skills) >= 8 and all(s.startswith("canongraph-") for s in skills), f"{skills}")
        st = json.load(open(os.path.join(box.home, ".claude", "settings.json")))
        cmd = st["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        r = subprocess.run(box.wrap(["/bin/sh", "-c", cmd]), input="{}", env=box.env,
                           capture_output=True, text=True, timeout=180, cwd=box.home)
        need(r.returncode == 0, f"hook exit {r.returncode}: {r.stderr[-300:]}")
        need("Harbor" in r.stdout or "memory" in r.stdout.lower(), f"hook output: {r.stdout[:300]}")
        un = eng.post("/api/v1/integrations/claude-code", {"action": "uninstall"})
        need(un.get("done") and not os.listdir(os.path.join(box.home, ".claude", "skills")),
             "uninstall left skills behind")
        b["detail"] = f"{len(skills)} skills; SessionStart hook → digest via the app launcher; uninstalled clean"

    with checks.step("the owner's own app state and client configs were not touched") as b:
        eng.stop()
        after = owner_snapshot(box.real_home)
        changed = [p for p in box.owner_before if box.owner_before[p] != after.get(p)]
        need(not changed, f"changed outside the temp HOME: {changed}")
        b["detail"] = f"{len(after)} owner paths identical (launcher record, client configs, skills)"


def owner_snapshot(real_home: str) -> dict:
    """mtime/size of what a leaking run would have written on the OWNER's side."""
    paths = ["Library/Application Support/CanonGraph/app-path",
             "Library/Application Support/CanonGraph/bin/canongraph-mcp",
             "Library/Application Support/Claude/claude_desktop_config.json",
             ".claude/skills", ".cursor/mcp.json",
             ".codex/config.toml"]
    out = {}
    for rel in paths:
        try:
            st = os.stat(os.path.join(real_home, rel))
            out[rel] = (st.st_mtime_ns, st.st_size)
        except OSError:
            out[rel] = None
    return out


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--app", required=True, help="the built CanonGraph.app")
    ap.add_argument("--keep", action="store_true", help="keep the temp machine for a post-mortem")
    return ap


if __name__ == "__main__":
    stage_main(clean_machine, _parser)
