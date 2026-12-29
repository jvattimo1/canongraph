"""The desktop app's engine process: the CanonGraph REST server, frozen by PyInstaller.

Run by the Tauri shell with --port, and the auth token supplied through the environment.
Binds loopback only."""
import argparse
import os
import sys
import threading
import time


def _point_hf_at_the_bundle():
    """A frozen build carries the embedder model inside itself. Without this the engine asks the
    HuggingFace hub on every cold load and a machine with no cache and no network fails outright
    — verified in the packaging spike.

    Two independent setdefault calls, so each only takes effect if the user hasn't already set
    the variable themselves: HF_HOME is pointed at the bundled cache, and HF_HUB_OFFLINE is
    forced on. Because these are independent, a user who has pre-set their own HF_HOME (e.g. to
    a custom model directory) still gets HF_HUB_OFFLINE=1 forced onto it — the hub will refuse to
    reach the network even though HF_HOME itself was left alone. That's intentional for a bundled
    offline sidecar, not a bug, but it's the answer if a custom HF_HOME mysteriously can't reach
    the network."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        os.environ.setdefault("HF_HOME", os.path.join(base, "hf"))
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        # The frozen app bundles ONLY the ONNX extractor (torch is excluded from the spec). `auto`
        # would quietly fall back to a torch path that is not there; `onnx` makes a missing export
        # fail loudly in the spotter's report instead.
        os.environ.setdefault("CG_SPOTTER_BACKEND", "onnx")
        # NEW memories embed with bge-small-en-v1.5 (ONNX): +40% nDCG@10 over potion-base-8M on
        # SciFact and NFCorpus, 2.1 s for a 65-page PDF. Existing memories keep the embedder they
        # recorded until the user migrates them (POST /api/v1/embeddings/migrate).
        os.environ.setdefault("CG_DEFAULT_EMBEDDER", "onnx:bge-small-en-v1.5")


def _zero_config_default():
    """CG 2.1 B1: the app's memories — including the first one, auto-created before anyone picks a
    shape — start from the universal base ontology (topologies/universal.yaml) and specialize from
    their documents. setdefault: a user or test that set CG_DEFAULT_TEMPLATE keeps theirs."""
    os.environ.setdefault("CG_DEFAULT_TEMPLATE", "universal")


def _resolve_token(cli_token):
    """The auth token, preferring the ENVIRONMENT over the command line.

    argv is world-readable on a shared machine — `ps`, or /proc/<pid>/cmdline — so a token passed
    as `--token` leaks to any other local user for the life of the process. A child's environment
    does not: reading /proc/<pid>/environ requires being the owner (or ptrace). The Tauri shell
    therefore sets CG_AUTH_TOKEN when it spawns this process and passes no token on the argv.

    `--token` stays supported for running the sidecar by hand, where the leak is the operator's own
    to accept. Passing neither is a hard error: an unauthenticated engine bound to loopback is
    still reachable by every process on the machine."""
    env_token = os.environ.get("CG_AUTH_TOKEN")
    token = env_token or cli_token
    if not token:
        raise SystemExit(
            "no auth token: set CG_AUTH_TOKEN in the environment (preferred — argv is visible to "
            "other local users) or pass --token")
    return token


def _exit_when_orphaned(poll_seconds=2.0):
    """Terminate when the app that spawned us goes away.

    The shell kills this process when its window closes, but that path only runs on a CLEAN exit.
    A crash, a force-quit, or a SIGKILL skips it — verified: killing the shell with a signal left
    this process alive still holding the Kùzu single-writer lock, so the NEXT launch would find
    the user's own memory "in use" by a ghost of the last one.

    WATCHES AN EXPLICIT PID (`CG_PARENT_PID`), NOT `getppid()`. That distinction is the whole
    reason this works: under PyInstaller's --onefile, the bootloader extracts the bundle and then
    runs the real interpreter as a CHILD, so two processes exist and this code's `getppid()` is the
    bootloader — which survives the app's death perfectly happily. A getppid()-based watchdog
    therefore never fires in a frozen build, while passing every test in an unfrozen one. Measured,
    not theorised: the first version of this function did exactly that.

    `os.kill(pid, 0)` signals nothing; it just asks whether the pid is still there. PermissionError
    means the process EXISTS but is not ours to signal, which is very much alive.

    No CG_PARENT_PID (run by hand, or under a supervisor that should own our lifetime) means no
    watchdog — there is nothing to watch, and guessing would risk exiting under a legitimate
    parent."""
    raw = os.environ.get("CG_PARENT_PID")
    try:
        parent = int(raw) if raw else 0
    except ValueError:
        parent = 0
    if parent <= 1:
        return

    def alive():
        try:
            from canongraph import osport
            osport.probe(parent)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return True
        return True

    def watch():
        while True:
            time.sleep(poll_seconds)
            if not alive():
                _kill_model_children()
                os._exit(0)

    threading.Thread(target=watch, name="cg-orphan-watch", daemon=True).start()


def _kill_model_children():
    """B2: a `claude` call of the table mapper runs in its own process group; `os._exit` and a
    SIGTERM with the default handler skip `atexit`, so the engine kills them itself."""
    try:
        from canongraph.tabular import model_map
        model_map._kill_children()
    except Exception:  # noqa: BLE001 — exiting anyway
        pass


def _install_model_child_cleanup():
    """SIGTERM (the app's stop) kills the table mapper's running `claude` children first. Installed
    before uvicorn, which captures SIGTERM while it serves and re-raises it to this handler after
    its graceful shutdown."""
    try:
        from canongraph.tabular import model_map
        model_map.install_sigterm_handler()
    except Exception:  # noqa: BLE001 — the engine serves without it
        pass


def _mcp_main(argv):
    """`cg-sidecar mcp|serve [--profile NAME]` — the SAME stdio MCP server `canongraph serve` runs,
    from the app's own frozen engine (2.1 distribution: "connect works without a developer
    install").

    An AI client (Claude Desktop, Cursor, Codex, Claude Code) starts this through the stable
    launcher the app installs at `~/Library/Application Support/CanonGraph/bin/canongraph-mcp`,
    which execs whichever copy of the app currently exists — so moving or updating the app does
    not break a client's config. It is `canongraph.server.serve()` itself, not a reimplementation:
    the tool list, the write gates, CG_READ_ONLY and the profile pinning are the CLI's.

    STDOUT IS THE PROTOCOL. Nothing may print to it before `serve()` takes it over — logging goes
    to stderr (serve() configures it), and the bundle's env defaults below are silent.

    The app's engine and this server may hold the SAME memory at once: one SQLite store per
    memory, WAL, and writers serialize (verified by scripts/gate/clean_machine.py)."""
    ap = argparse.ArgumentParser(prog="cg-sidecar mcp")
    ap.add_argument("--profile", default=None, help="the memory this server reads and writes")
    args = ap.parse_args(argv)
    _point_hf_at_the_bundle()
    _zero_config_default()
    os.environ["CG_TRANSPORT"] = "stdio"   # a client speaks stdio; an inherited http setting must not win
    # A search never rebuilds a whole-memory view (the conflicts index, the glossary) on the
    # request: it uses the newest saved one and refreshes it behind the reply (derived.py).
    os.environ.setdefault("CG_DERIVED_BACKGROUND", "1")
    from canongraph.server import serve
    serve(args.profile)


def _cli_main(argv):
    """`cg-sidecar cli <args>` — the `canongraph` command line from the app's own engine. The
    Claude Code integration's hooks (`digest`, `spool-transcript`, `capture config`) run through
    the app's `canongraph` launcher, which execs this; a person who only has the app has no other
    `canongraph` to call."""
    _point_hf_at_the_bundle()
    _zero_config_default()
    from canongraph.cli import main as cli_main
    return cli_main(argv)


def _py_main(argv):
    """`cg-sidecar py -c CODE [args]` / `cg-sidecar py - [args]` (code on stdin) / `py FILE [args]`
    — the bundled interpreter as a minimal `python3`, for the Claude Code hooks.

    The hooks format their JSON with small stdlib-only `python3` snippets. A Mac with only the app
    has no python3 — /usr/bin/python3 is a stub that pops "install the command line developer
    tools" — so the app-installed hooks put `<support>/hookbin` first on PATH, where the app's
    `python3` shim execs this. Found by scripts/gate/clean_machine.py: the SessionStart hook
    printed nothing on a clean machine."""
    if argv[:1] == ["-c"] and len(argv) >= 2:
        code, sys.argv = argv[1], ["-c", *argv[2:]]
    elif argv[:1] == ["-"] or not argv:
        code, sys.argv = sys.stdin.read(), ["-", *argv[1:]]
    else:
        with open(argv[0], encoding="utf-8") as f:
            code = f.read()
        sys.argv = list(argv)
    exec(compile(code, sys.argv[0], "exec"), {"__name__": "__main__", "__builtins__": __builtins__})
    return 0


def _refresh_claude_code_integration():
    """The app's engine is starting: if the user connected Claude Code from an OLDER build, bring
    its skills and hooks up to this build's (canongraph/claude_code_integration.py). Background,
    best-effort — the engine never waits on it or fails because of it."""
    def run():
        try:
            from canongraph.claude_code_integration import refresh_if_installed
            refresh_if_installed()
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=run, name="cg-cc-refresh", daemon=True).start()


def _preload_native():
    """Import the native extensions ONCE, on the main thread, before the engine serves anything.

    WHY. Requests are served from a thread pool and the extraction worker warms up its models in
    the background, so the first imports of onnxruntime / tokenizers / pypdfium2 used to happen on
    several threads at once. Measured 2026-10-01: a live engine began reporting its embedder's
    libraries "not installed" and failed every import, search and graph load until restarted.
    A failure here is logged with its real reason and does not stop the engine."""
    import logging
    log = logging.getLogger("canongraph")
    for mod in ("onnxruntime", "tokenizers", "pypdfium2"):
        try:
            __import__(mod)
        except Exception as exc:  # noqa: BLE001 — reported, never fatal
            log.warning("could not preload %s: %s: %s", mod, type(exc).__name__, exc)


def _worker_main(argv):
    """`cg-sidecar worker --lane extract|ingest --profile NAME` — cg29: the engine's background
    work in its own process (canongraph/bgworker.py). Started ONLY by the engine itself (its argv
    is built by `bgworker.argv`), with the engine's environment; it reads the engine's messages on
    stdin and exits when the engine goes away. The same bundle defaults as the engine."""
    _point_hf_at_the_bundle()
    _zero_config_default()
    _preload_native()
    from canongraph import bgworker
    return bgworker.main(argv)


def _jsbox_main():
    """`cg-sidecar jsbox` — cg54 Code Mode's sandbox worker (canongraph/codemode/worker.py): runs
    agents' `run_script` programs in QuickJS, one fresh isolate per script, speaking JSON lines on
    stdin/stdout. Started ONLY by the engine (`codemode.sandbox.worker_argv`), which kills it at
    the script's deadline. Dispatched before any heavy import: it needs nothing but quickjs."""
    from canongraph.codemode import worker
    return worker.main()


def _rxbox_main():
    """`cg-sidecar rxbox` — cg74 `cg.grep`'s regex matcher (canongraph/codemode/rxworker.py): user
    patterns are matched in this child, which the engine SIGKILLs at a batch's deadline, so a
    catastrophic pattern can never freeze the engine. Needs nothing but the standard library."""
    from canongraph.codemode import rxworker
    return rxworker.main()


def main():
    # The app's screens hide the Conflicts feature (desktop/app/src/lib/features.ts): the engine, its workers and
    # the connector then build no conflicts index in the background either. Switch the two together.
    os.environ.setdefault("CG_CONFLICTS", "off")
    if len(sys.argv) > 1 and sys.argv[1] == "jsbox":
        sys.exit(_jsbox_main() or 0)
    if len(sys.argv) > 1 and sys.argv[1] == "rxbox":
        sys.exit(_rxbox_main() or 0)
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        sys.exit(_worker_main(sys.argv[2:]) or 0)
    if len(sys.argv) > 1 and sys.argv[1] == "py":
        sys.exit(_py_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] in ("mcp", "serve"):
        return _mcp_main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "cli":
        sys.exit(_cli_main(sys.argv[2:]) or 0)
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--token", default=None,
                    help="auth token; prefer the CG_AUTH_TOKEN env var, which does not leak "
                         "through the process table")
    args = ap.parse_args()
    _point_hf_at_the_bundle()
    _zero_config_default()
    # cg29: the app's engine runs extraction and imports in worker PROCESSES (canongraph/
    # bgworker.py), so a request is never queued behind a model or a whole-memory pass.
    os.environ.setdefault("CG_EXTRACTION_MODE", "process")
    # ...which write the same memory: a write waits up to a minute for another process's write
    # (a projection) instead of failing at SQLite's 5 s default.
    os.environ.setdefault("CG_SQLITE_BUSY_MS", "60000")
    _exit_when_orphaned()
    _install_model_child_cleanup()
    os.environ["CG_AUTH_TOKEN"] = _resolve_token(args.token)
    _refresh_claude_code_integration()
    _preload_native()
    import uvicorn
    # build_http_app wraps the REST routes in BearerAuthMiddleware, which enforces the
    # token on every path except /health and /ready. build_rest_app() alone has NO auth.
    from canongraph.server import build_http_app
    _start_quiet_migration()
    uvicorn.run(build_http_app(), host="127.0.0.1", port=args.port, log_level="warning")


def _start_quiet_migration():
    """cg83's move of old pending findings, for the memory the engine opens on (a switch starts it
    for the next one). After the first requests, so it never competes with the app's own start."""
    try:
        import canongraph.server as server
        server.start_quiet_migration(delay_s=60.0)
    except Exception as exc:  # noqa: BLE001 — the engine serves without it
        import logging
        logging.getLogger("canongraph").warning("quiet migration not started: %s: %s",
                                                type(exc).__name__, exc)


if __name__ == "__main__":
    # FIRST. Without it a frozen binary re-executes this whole module in every multiprocessing
    # child instead of the worker entry point — recursively. Measured 1,064 relaunches.
    import multiprocessing
    multiprocessing.freeze_support()
    main()
