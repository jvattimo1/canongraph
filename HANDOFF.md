# CanonGraph — handoff

*Updated 2026-12-28 for 2.1.1. Read this first, then
[docs/cg2/ARCHITECTURE.md](docs/cg2/ARCHITECTURE.md) for the picture and [AGENTS.md](AGENTS.md)
for conventions. How a release is proven: [docs/RELEASING.md](docs/RELEASING.md). Older phase
reports are in the project's internal history: they describe the code of their day.*

---

## What the product is now

A **free, open-source (MIT), local-first desktop app** (macOS, Tauri 2, shipped as a DMG from
github.com/jvattimo1/canongraph) that is also an **MCP memory server for agents**. The person works in
**projects**; in code, routes and tool names the same thing is a "memory" or "profile". Drop
documents in, or record a call: they are parsed, chunked, embedded and searchable in seconds. A
background extractor (GLiNER2 on ONNX) and, optionally, a small local model (Qwen via
llama-server) propose entities, relationships and properties, each with a verified quote. Search,
Ask and agents use the result, and every fact cites the document span, cell or call minute.

- **Nothing waits for a person (cg83).** There is no review queue and no "Needs you" screen.
  Findings are kept tentatively or set aside by `canongraph/autonomy/quiet.py`; an uncertain
  "same thing?" pair stays apart and shows as a note where either is used; genuine source
  disagreements show in answers, in What changed and on the Conflicts page. `skills/review` triages
  conflicts only. `canongraph/curator/` keeps the queue/store/token/agent-detection modules that
  Reading, linking, call summaries and the table mapper use.
- **Where a model is called.** The engine runs offline and replay never calls a model. Text goes
  to a model only in specific, opt-in features: the local Qwen tier (on loopback); and, through the
  person's own Claude Code or Codex run headless, Reading (per project), written call summaries (one
  choice for the app; consent and "what was sent" events for both, `canongraph/consent.py`), and the table mapper and linking pass (off,
  no screen). The exact list is `legal/NETWORK_INVENTORY.md`; keep it true.
- **Processes** (the project's internal history): imports and extraction
  run in worker processes of the same binary from a durable queue, so the app stays responsive.
- **One SQLite store per project:** the append-only event log is the truth (the schema too);
  everything else is a rebuildable projection. Kùzu is gone.
- **Models:** bge-small-en-v1.5 embedder, a cross-encoder reranker and GLiNER2, all ONNX, no torch
  in the app. Call transcription models download on request.
- **App screens (`desktop/app`, Svelte 5):** the rail has Overview (the page a project opens on),
  Documents, Ask, Findings (Links, History), Outputs (Templates, Panels) and Calls; Settings and
  Schema sit at its foot; Conflicts opens from links. The page reaches the engine only through the Rust `cg_call` proxy and its
  route allow-list (`desktop/src-tauri/allowed_routes.txt`); routes that destroy data are marked
  and Rust asks the person in a native dialog first.
- **Agents:** the Claude Code plugin (`skills/`, `hooks/`) over MCP. The default surface is **7
  tools** (`search`, `read`, `map`, `what_changed`, `run_script`, `remember`, `manage`); `lean` and
  `full` register the individual verbs too. In `run_script`, `cg.read` reads a document by
  locator. Removing an agent's connection asks the person for every tool set. Retired tools and
  their replacements: `canongraph/server.py:_RETIRED_MCP_TOOLS`.
- **The Overview** (`canongraph/overview/`): a saved page per project, built in the background from
  a reading plan per document, readers of tables that call no model, and a fixed list of questions
  put to the key documents (each answer's quote checked word for word). `GET /api/v1/overview`
  never computes. Accuracy is scored on invented rooms (`scripts/eval/overview/`).
- **Calls** (`canongraph/calls/`, `desktop/src-tauri/src/recorder/`): recording with a floating
  bar, transcription on the Mac, one list of every call, filing into projects, import from other
  tools through your AI app.
- **Also in:** document dates and recency, templates and built outputs, the project ledger, and
  vector search in linked projects (read-only). Detail is in AGENTS.md's module table.
- **Workers:** one project imports at a time in the app's engine (`CG_IMPORT_PROJECTS_AT_ONCE`).

## Build, test, run

```bash
# Python engine (3.13; the shipped engine is built from requirements-engine.lock)
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev,onnx,pdf,docs,calls]"
.venv/bin/python -m pytest -q          # the whole suite is long; run the files that cover your change while working

# The app
cd desktop/app && npm ci && npm test && npm run build      # vitest + vite
npm run dev                                                # every screen on mock fixtures
npm run e2e:real                                           # the app against the real engine

# The Rust shell (needs desktop/src-tauri/{llama,engine}/ staged — gitignored; CI stages stubs)
cd desktop/src-tauri && cargo test --locked

# The shipped app — frozen sidecar, the app, the bundle; gates on the FROZEN binary
./desktop/build.sh                                         # runs desktop/smoke_frozen.py

# Before publishing anything: the release gate
make release-gate                                          # see docs/RELEASING.md
```

CI (`.github/workflows/ci.yml`) runs on every pull request: the suite on macOS in ten parts, Python 3.13 from
the hashed `requirements-lock.txt`, plus a job for the app's `npm test` + `npm run build` and `cargo test --locked`. Release-gate stages
include the sealed held-out replay (where a sealed set exists) and the dependency audit.
`.github/workflows/release-gate.yml` runs the CI-able subset on tags.

**End to end:** `./desktop/build.sh`, open the app, create a project from a template, drop a PDF,
watch Library show it indexed and the extraction status go to done, then Ask.

## The gates (do not weaken)

- **Every write is gated where it RUNS.** `CG_READ_ONLY=1` and token roles
  (`CG_TOKENS=name:tok:reader|writer|admin`) are checked inside the verb
  (`server._gate_data_write`, `authz.require_memory_admin`), not only at MCP registration.
  `tests/test_mcp_write_gates.py` walks the MCP registry and `tests/test_rest_write_gates.py` walks
  the REST router.
- **`cg_call` is the app's whole privilege boundary** (its token is `admin`): URL built, normalised,
  validated, then matched against the allow-list; the webview never holds the token. Adding a page
  call to a new route means adding its line; a destructive route needs the `!` tag and a dialog
  sentence (`src-tauri/src/confirm.rs`). `tests/test_proxy_allowlist.py` enforces both.
- **No bulk decision reachable from document content.**
- **The frozen binary is what is tested before shipping** (`desktop/smoke_frozen.py`).
- **No real data in the repo or commit messages**; scan before every push.

## Known weaknesses

The list is [LIMITATIONS.md](LIMITATIONS.md). In short: relations and properties from the local
model are weak; the eval sets are small (regression checks, not proof); existing projects keep the
topology they were created with; conflicts are being reworked.

## Conventions

- **Deliberate-break testing.** Every guard ships with a mutation that was applied, seen to fail,
  and reverted, recorded in the test's docstring.
- **Annotate, don't suppress.** Salience ranks, reconcile labels, advice advises; none removes.
- **Measure before claiming.** Several confident diagnoses in this project were wrong.
- **The fast path never waits on a model.**
