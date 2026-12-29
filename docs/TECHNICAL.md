# CanonGraph: technical reference

How the app is put together, what it sends out, how it is measured and how to build it. For what
it does, see the [README](../README.md); to try it, [FIRST-RUN](FIRST-RUN.md). The app
ships as the signed download from the GitHub Releases.

A "project" in the app is called a "memory" or "profile" in code, routes and tool names.

---

## The parts

| Part | What it is | Where |
|---|---|---|
| Shell | A Rust (Tauri 2) app. Windows, the call recorder, the engine's supervisor, the model downloads. | `desktop/src-tauri/` |
| Page | The screens (Svelte 5). It holds no data; it asks the engine. | `desktop/app/` |
| Engine | A Python program frozen into the app (`cg-sidecar`). Reads files, stores, answers the page over loopback HTTP (`/api/v1`) and your AI tools over MCP. | `canongraph/`, `desktop/sidecar.py` |

The page reaches the engine only through one Rust door, `cg_call`. It builds and normalises the
URL, refuses any method and path not listed in `desktop/src-tauri/allowed_routes.txt`, and adds
the engine token, which the page never sees. Routes that destroy or cannot be taken back (delete a
project, forget a document, retract, merge, discard a recording, unfile a call, "this is not a
call", approve or remove a panel) are tagged `!` there; Rust asks the
person in a native system dialog (`src-tauri/src/confirm.rs`) before forwarding them, and Cancel
forwards nothing. The small windows (the call bar and the "record this meeting?" offer) may call
only a short list of commands (`src-tauri/src/window_gate.rs`).

### The store

One folder per project, `~/.canongraph/<project>/`, SQLite files only.

- **The event log is the truth.** Documents, their text and tables, extracted facts, schema
  changes, your corrections and notes are all appended as events. Entities, relations, search
  indexes, the map and the Overview are projections that can be rebuilt from the log
  (`canongraph rebuild`). Replay never calls a model. Undo appends another event.
- **Reads by kind.** The engine does not keep the decoded log in memory. It reads the kinds it
  needs in SQL; the "light" read leaves out document text, which is read when asked. This is what
  holds an open project of about 1,500 documents near 1.5 GB in a measurement on an invented
  project of that shape; a real one has been seen at about 6 GB and is being reduced.
- **Derived indexes.** Full-text (FTS5), vectors (sqlite-vec) and the table catalog sit beside the
  log. The Overview, the conflicts index and a few whole-project views are saved to disk and served
  as "last good", refreshed in the background.
- **Tables stay tables.** CSV and spreadsheet sheets, and ruled tables in PDFs, are kept as typed
  SQL tables with the source cell of every value (`canongraph/tabular/`). Numbers are computed by
  SQLite and cited to cell ranges.
- **Machine-local state** is not in the log: the job queue (`extraction_jobs.sqlite`), the
  embedding cache, saved views.

### Workers and the one-project rule

The engine process answers the app and does no heavy work. It records work in the project's job
table and starts worker processes of the same binary (`canongraph/bgworker.py`):

| Lane | Does |
|---|---|
| `ingest` | Reads queued files: parse, OCR, chunk, embed. A file is searchable when this is done. |
| `extract` | Reads documents for entities and facts (GLiNER2), then the whole-project passes when the queue drains. |

- Each file in the import queue reports where it is: queued, reading, searchable, extracting,
  done, unchanged or failed with the real reason (`canongraph/import_queue.py`). A quit or crash
  resumes on the next start.
- **One project imports at a time.** The project on screen always runs; a second project's lane is
  not started while another has a live worker and work left, and its rows wait in the queue
  (the tray says "Waiting for <project>"). `CG_IMPORT_PROJECTS_AT_ONCE` raises this, up to 4.
- Never two workers for one lane of one project (an exclusive lock file per lane). A worker exits
  when idle, when its parent is gone, or when it passes a memory ceiling, and is restarted when
  work is left.
- Requests are in two lanes too (`canongraph/lanes.py`): heavy reads (search, activity, conflicts
  and similar) run at most 3 at once and identical ones are coalesced; everything else runs on its
  own thread pool. A heavy request that waits too long gets `engine_busy`.

---

## Extraction, trust and search

**Extraction.** GLiNER2 on onnxruntime (no torch in the app) proposes entities, relations and
properties from a small universal schema; domain packs (deals, legal, product, research,
software, personal) switch on when the documents show evidence for them. Every fact cites a quote
the engine can find in the source.

**Trust.** The engine adds facts and never overwrites one. A fact is *tentative* (usable, labelled)
until a second independent source agrees (copies, versions and pasted paragraphs are not
independent), or its type has earned automatic acceptance, or a person confirms it. A type earns
it when the one-sided 95% Wilson lower bound of its spot-check precision reaches 0.90
(`canongraph/autonomy/policy.py`; at least 20 answers, 25 with no error). A changed value or a
conflict stays visible with both quotes. Everything the engine did is in **Findings, History**,
with undo.

**The optional local model.** Settings, AI downloads a Qwen model (sha-pinned) and runs it
under a supervised `llama-server` on loopback only. Tiers: Lite, Standard, Max, and an
experimental Overnight, suggested from your RAM. It can veto a tentative fact, fill properties
from exact quotes, score relation pairs, and write Ask answers from retrieved passages with every
sentence checked. Without it everything else works.

**Search.** Three arms fused by reciprocal rank (dense, keyword, and a graph arm that walks one or
two hops from entities in the query), then an ONNX cross-encoder reranks. Linked projects are
searched with the vector arm, read-only; another project by name (`profile=`) is keyword-only.

---

## The Overview

`canongraph/overview/`. A page of tabs and blocks for one project, every value cited.

- **A saved view.** `GET /api/v1/overview` only lays your edits over the saved result
  (`derived/overview.json`); it never computes and never calls a model. A background worker per
  project builds the result (`view.py`, `build.py`).
- **A reading plan per document** (`plan.py`), worked out with no model call: what the document is
  (company narrative, due-diligence report, statement workbook, register, question-and-answer
  document, contract, call, market research, comparison, another company's, an older version),
  whom it is about, which sections it may feed, and which readers apply. After a build it also
  records what each reader read and why anything was skipped. The page shows this as the line
  **What was read for this page**.
- **Key documents** (`keydocs.py`): up to six (thirteen on a deal) chosen by role (information
  memorandum, management presentation, model, process letter, engagement letter, due-diligence
  report, answered request list, and others), then by size and how often other documents refer to
  them. You can pin one. The layout is "deal" when a memorandum, management presentation or process
  letter is among them, otherwise "general".
- **Fact sheet** (`factsheet.py`, `questions.py`): a fixed list of questions (about 25 for a deal,
  about 15 otherwise) put to each key document, whole, in pieces. The check is in code: the quote
  must be found word for word in the document, every number in the answer must be in the quote,
  otherwise the answer is dropped and counted. A document is asked once per version of the
  question list, prompt and document; nothing is asked twice.
- **Readers that use no model** (they read the tables):

| Reader | Gives |
|---|---|
| Statement (`pnl.py`) | The P&L by line and year, from one source table; when there is none, a small statement from quoted passages, labelled as such |
| Key measures (`kpi.py`) | The business's own operating figures by year, each cited; a target, a market figure or a peer's is not shown |
| Registers (`contracts.py`) | Vendors, contracts and customers from lists with a name and an amount or end date |
| People (`people.py`) | Up to 30, from tables, answers and calls, ranked by title |
| Sites (`sites.py`, `geo.py`, `state.py`) | Places from location columns, placed offline on a bundled list of about 70,000 places; closed and planned sites listed apart |
| Systems (`systems.py`) | One system written long and short is one row |
| Question-and-answer rows (`qa.py`) | An answered request list: each answered row is one fact, cited to its response cell |

- **Documents set aside** (`subject.py`, `compare.py`, `market.py`, `plan.py`): about another
  company, a study comparing several companies, published market research and older versions
  never feed the page. They are listed under Key documents with a way back for each.
- **Yours.** Corrections (stored with the document they name, so forgetting the document removes
  them), hidden rows, a pinned or excluded item, notes, your own questions (answered from the key
  documents with the same checks), your timeline (dates found in documents are only suggestions),
  and the page layout.
- **Proposals from AI apps** (`agent.py`). `manage(action="overview")` reads the page's structure
  and `overview_propose` proposes a change. A proposal is validated with the page's own checks and
  shown as a card. Nothing changes until you approve it in the app.
- **On request only:** AI opportunities and risks (`opportunities.py`, one call, every point cites
  facts).

---

## Calls

`canongraph/calls/` (the engine) and `desktop/src-tauri/src/recorder/` (the shell).

- **Recording.** The shell captures your microphone and the Mac's sound as two tracks of short WAV
  chunks. No bot joins the meeting. A small always-on-top bar shows both levels with pause, stop
  and "mute my side"; muting writes silence and drops your lines in that span. The recording stops
  when the call's app hangs up. An opt-in calendar offer ("meeting starting, record?") exists.
- **Transcription** is on the Mac: Silero voice detection, Parakeet speech to text, a speaker
  model that numbers voices, and rules that name them from what was said ("this is Sarah").
  It runs while the call goes on and is assembled at stop. One recording at a time, in the
  background, waiting for free memory.
- **The list.** One list of every call on this Mac, newest first, grouped by day
  (`calllist.py`). A call recorded without a project waits under *Not filed*; you file it into a
  project, one or several at once, or take it out again. Ticks on action items and a typed title
  move with the call.
- **Summaries.** By rules, on the Mac, always: decisions, action items, figures and who said them,
  each with its minute. Written by the AI you choose once you agree (see below). Every line is
  checked against the transcript.
- **Import** (`importer.py`). Your AI app reads another tool (Notion, Fireflies, Otter, a Teams
  export) with its own connector and hands one call to CanonGraph through
  `manage(action="call_import")`. CanonGraph holds no other platform's credentials and makes no
  network call. A schedule, agenda or plan is not a call; "This is not a call" turns a wrongly read
  one back into an ordinary document.
- **Who sees which calls.** An AI app sees the open project's calls, calls not yet filed and
  those of linked projects, not those of a project that is walled off.

---

## Reading and everything that sends text out

Content leaves the Mac only through these, and only after you agree to a notice that names who
receives it. You choose who reads: **your own Claude Code** (the text goes to Anthropic) or **your own
Codex** (to OpenAI), both run headless with no tools under your own plan, the model on your Mac
(nothing leaves it), or a command you set:

| Feature | Switch | What is sent |
|---|---|---|
| Reading | per project | Document text and table rows, to build the Overview's facts and to read documents against each other |
| Re-reading | with Reading; its own switch | What changed since the last run, and the notes and questions of AI-app sessions |
| Written call summaries | one choice for the app; a project can say no | The transcript and your notes for that call, and for a filed call the project's names and key facts |
| "Change this page" on the Overview | asks the first time | Your sentence and the page's own text |
| Table matching, linking pass | no screen; a per-project setting, off | Table rows |

Each switch records who turned it on, when, and under which wording, and each run records what
was sent (counts, not text) in the project's log (`canongraph/consent.py`). Reading works within a
per-run and a daily limit. Recorded audio never leaves the Mac. The rest runs offline with bundled
models. The app needs no account; it sends one anonymous "app opened" count a day (switchable off in
Settings, Advanced, Privacy; `desktop/src-tauri/src/usage.rs`), checks for updates, and downloads models you ask for (pinned by sha256).
The full list: [legal/NETWORK_INVENTORY.md](../legal/NETWORK_INVENTORY.md) and
[legal/PRIVACY.md](../legal/PRIVACY.md); keep them true when network behaviour changes.

Data is not encrypted at rest (rely on disk encryption). `redact`, `retract` and `purge` delete
events and scrub the stores, which is hardening, not cryptographic erasure
([SECURITY.md](../SECURITY.md)).

---

## Your AI tools

**Connecting.** Settings, AI: **Connect** writes the MCP entry for Claude Code, Codex,
Claude Desktop or Cursor, backing up the old config and keeping other servers. The entry points at
the launcher the app installs (`~/Library/Application Support/CanonGraph/bin/canongraph-mcp`),
which runs the app's own engine in stdio mode, so no Python is needed. The integration
does not work without it. For Claude Code, Connect
also installs the plugin's skills and hooks.

**The seven tools** (the default, `CG_MCP_TOOLS=slim`; payloads are capped):

| Tool | Does |
|---|---|
| `search` | One line per hit: document, locator, snippet; `expand` for the passage |
| `read` | A document, page, slide, sheet range or call minute, from the text mirror |
| `map` | How things tie together and which documents to read; never a figure |
| `what_changed` | What the newest documents changed, cited |
| `run_script` | A short JavaScript program against the read API in a sandbox (no files or network; limits on time and memory; read-only); returns the result and its citations. Needs macOS Seatbelt, otherwise off |
| `remember` | A session note later sessions can search |
| `manage` | Write and admin actions in one entry (`ingest`, schema, merges, projects, `call_import`, `overview`, `overview_propose`, `help`); destructive ones keep their confirmations |

The text mirror is one plain file per document under `<project>/mirror/` (`canongraph mirror`
prints the path), so an agent with a shell can `grep` it. `CG_MCP_TOOLS=lean` and `full`
register the individual read and write verbs as tools too; the HTTP engine server defaults to lean.
Writes are gated where the verb runs (`CG_READ_ONLY=1`, token roles reader, writer, admin), pinned
by `tests/test_mcp_write_gates.py` and `tests/test_rest_write_gates.py`. Agents propose and write
data; people decide what the engine may add on its own.

**Skills and hooks** (`skills/`, `hooks/`): setup, context-init, capture, recall, manage-memory,
review (reads the conflicts and records a conservative check), build-output (fills your template),
import-calls, extend (proposes a panel), and the code-component skills. With the hooks the memory
keeps itself up to date as you work: they save each session as a searchable document and print a
"since you were last here" line at the start of the next. Capture is extractive: the hooks run
the CLI and no LLM is called. `CANONGRAPH_NO_AUTOCAPTURE=1` turns capture off.

**Hand a document to an agent.** The app can open Claude Code or Codex in Terminal with a prompt
for the document (`src-tauri/src/agents.rs`; an argument list, no shell string). Only agents whose
CLI takes a prompt are launchable, and only if wired to CanonGraph.

**Context packs.** `context_pack(topic, max_tokens)` returns a cited brief; the **Context pack**
button on an Ask result builds the same.

**REST.** `CG_TRANSPORT=http canongraph serve` serves MCP and `/api/v1` on one loopback port
behind a bearer token (`CG_AUTH_TOKEN`, or `CG_TOKENS`); it refuses to start without one.

---

## How accuracy is measured

**The Overview** (`scripts/eval/overview/`). `make_room.py` writes an invented data room (files of
every kind a project has) with an answer key: the facts the page must show and the values it must
never show (another company's figures, a superseded number, a closed site). `score.py` imports the
room through the engine's own path, builds the Overview and scores precision, recall and forbidden
values per section.

- `--fake`: a scripted Claude answers from the key, with deliberately wrong answers; free,
  deterministic, run in the test suite.
- `--real --max-calls N`: the engine's own caller, Claude Code. It refuses to run without a limit.
- Held-out rooms, written once and kept outside the repository, are scored by `--room-dir`. Whoever
  fixes the Overview gets categories of failure only, never the room. Every round is also reviewed
  for what a fix might hide.

The README gives the latest figures. **Retrieval and other checks:** `tests/eval/`,
`scripts/eval/` (retrieval, conflicts, document dates, answers with dates), and the release gate.
All of these are small and mostly invented; they catch regressions and show direction.

---

## Install

This section builds from a checkout. People install the free signed DMG from the GitHub Releases;
there is no PyPI package. The app, OCR and the bundled model runtime need an Apple Silicon Mac.

Prerequisites: Xcode command line tools (`xcode-select --install`, for the Swift OCR helper),
[uv](https://docs.astral.sh/uv/), Python 3.13, Node 22 with npm, Rust 1.77 or later and the Tauri
CLI (`cargo install tauri-cli --version "^2"`).
The engine supports Python `>=3.12,<3.14`; Python 3.14 is not supported yet.

The build bundles the embedding, reranker and GLiNER2 models from your local Hugging Face cache,
so fetch them once:

```bash
uv venv --python 3.13 .venv && VIRTUAL_ENV=.venv uv pip install -e ".[onnx,pdf,docs,calls]"

.venv/bin/canongraph warmup                                                        # potion embedder (older projects)
.venv/bin/python -c "import canongraph.onnx_embed as e; e.OnnxEmbedder().embed(['x'])"   # bge-small (new projects)
.venv/bin/python -c "import canongraph.onnx_rerank as r; r.cross_encoder()"             # reranker

# GLiNER2 must be exported to ONNX once, in a throwaway venv that has torch:
uv venv /tmp/cg-export && VIRTUAL_ENV=/tmp/cg-export uv pip install ".[spotter,onnx]" onnx
/tmp/cg-export/bin/python scripts/export_gliner2_onnx.py \
    --out ~/.cache/huggingface/canongraph-onnx/gliner2-base-v1
```

Then build:

```bash
./desktop/build.sh            # incremental; --full rebuilds everything, --no-install skips ~/Applications, --dmg also builds the installer
```

`build.sh` installs the engine venv from the hashed `requirements-engine.lock` (refresh with
`scripts/refresh_locks.sh`), freezes the engine with PyInstaller, compiles the OCR helper,
downloads the pinned `llama-server` (refused unless the sha256 matches), runs a smoke test on the
**frozen** binary (extraction, rerank, OCR, offline), builds the page, bundles `CanonGraph.app` and
installs it to `~/Applications`, signed ad hoc unless `CG_SIGN_IDENTITY` names a Developer ID.
Every skipped step is announced with its reason. The local LLM is not part of the build.

The CLI and MCP server from a checkout: `pip install -e ".[dev,onnx,pdf,docs,calls]"`,
`canongraph init --name work`, `canongraph doctor`. The app and CLI share `~/.canongraph/`;
`canongraph -h` lists the subcommands. The engine and CLI also run on Linux, without OCR.

---

## Develop

```bash
uv venv --python 3.13 .venv && VIRTUAL_ENV=.venv uv pip install -e ".[dev,onnx,pdf,docs,calls]"
.venv/bin/python -m pytest -q                     # the engine suite; no external services; run the files you touch
cd desktop/app && npm ci && npm test && npm run build
npm run dev                                       # every screen on mock data
npm run e2e:real                                  # the page against the real engine
cd ../src-tauri && cargo test --locked            # the shell (needs llama/ and engine/ staged)
make release-gate                                 # everything a release must pass; see RELEASING.md
```

Read [HANDOFF.md](../HANDOFF.md) first, then [ARCHITECTURE](cg2/ARCHITECTURE.md) and
[AGENTS.md](../AGENTS.md). Before shipping: [RELEASING.md](RELEASING.md). Also
[CONTRIBUTING.md](../CONTRIBUTING.md), [LIMITATIONS.md](../LIMITATIONS.md), the
[roadmap](../ROADMAP.md).

## License

MIT ([LICENSE](../LICENSE)). Versions released under Apache-2.0 and the contributions credited in
[CONTRIBUTORS.md](../CONTRIBUTORS.md) stay under that licence
([legal/APACHE-2.0-HISTORICAL.txt](../legal/APACHE-2.0-HISTORICAL.txt)). Third-party components:
[legal/THIRD_PARTY_NOTICES.md](../legal/THIRD_PARTY_NOTICES.md), [NOTICE](../NOTICE). All demo and
screenshot data is invented.
