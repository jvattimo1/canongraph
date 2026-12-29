# CanonGraph: architecture

CanonGraph keeps one memory per project on your Mac: documents and calls in, cited facts, tables
and a map out. It is used by the **desktop app** (a person) and by **agents** (Claude Code, Codex,
Cursor, Claude Desktop over MCP). Content leaves the Mac only through features you agree to first, which send text
to the AI you chose: your own Claude Code (Anthropic), your own Codex (OpenAI) or a command you set;
with the model on your Mac nothing leaves it. The list is [legal/NETWORK_INVENTORY.md](../../legal/NETWORK_INVENTORY.md). The
overview of what each part does is [TECHNICAL.md](../TECHNICAL.md); this page is the map.

## The system today

```
 CanonGraph.app
 +-- Shell (Rust, Tauri 2)  desktop/src-tauri/src
 |     engine.rs      starts cg-sidecar on a loopback port with a generated token; restarts it
 |     proxy.rs       cg_call: the page's only door; route allow-list; adds the token
 |     confirm.rs     native dialog before any route tagged "!" in allowed_routes.txt
 |     window_gate.rs which window may call which command (the call bar, the offer window)
 |     recorder/      call recording: mic + system sound -> WAV chunks; the floating bar
 |     agents.rs      open Claude Code / Codex in Terminal with a prompt (argument list)
 |     watch.rs       Inbox and watched folders;  models.rs, llm_server.rs: optional local model
 +-- Page (Svelte 5)   desktop/app/src     talks to the shell only (invoke), never to the engine
 +-- Engine (Python, frozen as cg-sidecar)  canongraph/
       API process      REST /api/v1 (page), MCP over stdio (AI apps, launched per client)
       worker: ingest   reads queued files           one project at a time by default
       worker: extract  reads documents for facts
       (optional) llama-server   a local Qwen model, loopback only

 ~/.canongraph/<project>/            one folder per project
     log.sqlite                      append-only event log: the source of truth
     (projections, indexes)          entities, relations, FTS5, vectors, table catalog: rebuilt from the log
     extraction_jobs.sqlite          this machine's job queue (not in the log)
     derived/                        saved views: overview.json, overview_text.txt, last-good answers
     mirror/                         one plain-text file per document, for agents with a shell
 the CanonGraph Inbox folder          watched; files dropped there are imported
 ~/Library/Application Support/CanonGraph/   recordings, call queue, the MCP launcher (bin/canongraph-mcp)
```

Who talks to whom:

- Page to shell by Tauri commands; shell to the API process by HTTP on loopback with a bearer
  token. The page never holds the token.
- AI apps start the launcher, which runs the app's own engine in stdio MCP mode on the same files.
  SQLite serialises writers; readers do not wait.
- The API process records work in the job table and starts workers (same binary, `worker --lane`).
  Workers read and write the same project files and report back through them.
- An outside model is reached only through the provider you chose (`canongraph/providers.py`), run
  headless, per feature, after you agree.

## Where things live

| Path | What |
|---|---|
| `canongraph/server.py`, `server_rest.py` | MCP tools and REST routes; the verbs and their gates |
| `canongraph/slim.py`, `codemode/` | the seven-tool agent surface; `run_script` and its sandbox |
| `canongraph/backends/` | the SQLite log and graph stores |
| `canongraph/bgworker.py`, `import_queue.py`, `extraction_jobs.py`, `lanes.py`, `lastgood.py` | workers, the import queue and job table, request lanes, saved last-good views |
| `canongraph/extract/`, `tabular/`, `doclayer/`, `doctypes/` | reading files; tables kept as SQL tables; document types |
| `canongraph/spotter*.py`, `gliner_onnx.py`, `packs.py`, `auto_schema.py`, `topologies/` | GLiNER2 extraction, the universal schema and domain packs |
| `canongraph/autonomy/` | trust states, spot-check calibration, the activity feed |
| `canongraph/conflicts/`, `contradictions.py` | disagreements between sources |
| `canongraph/docdates/` | each document's "as of" date and the recency rule |
| `canongraph/rag/`, `graph_arm.py`, `onnx_*.py` | search and rerank |
| `canongraph/overview/` | the Overview: plan, key documents, fact sheet, readers, page |
| `canongraph/briefing/` | the "what is new" lines on the Overview |
| `canongraph/calls/` | calls: parsing, transcription, summaries, the list, filing, import |
| `canongraph/reading.py`, `consent.py` | Reading and the consent record for every feature that sends text out |
| `canongraph/templates/`, `panels.py` | your templates and filled outputs; panels |
| `canongraph/handoff.py`, `desktop_clients.py`, `clients_rest.py` | handing a document to an agent; detecting and connecting AI apps |
| `skills/`, `hooks/` | the Claude Code plugin |
| `desktop/app/` | the page: `screens/`, `components/`, `lib/` |
| `desktop/src-tauri/src/` | the shell (above) |
| `desktop/build.sh`, `cg-sidecar.spec`, `smoke_frozen.py` | the frozen build and its smoke test |
| `desktop/ocr/` | the Swift helper around macOS Vision |
| `scripts/eval/`, `tests/eval/` | accuracy measurement |

The sections below are older design notes. Each says whether it is still true.

## Pipelines (still true)

- **Sources.** Drag and drop, the Inbox folder, watched folders (`watch.rs`: debounce, ignore
  rules, moves by content hash, archive instead of forget when a file disappears).
- **Ingest, no model.** Parse (PDFium for PDF, Office, CSV and spreadsheets, RTF, e-mail, zip;
  attachments and zip entries become child documents; scans and images through the OCR helper),
  chunk, index (FTS5 and ONNX embeddings), link mentions. Seconds; never waits on a model.
- **Extraction, background.** GLiNER2 proposes entities, relations and properties; type-checked,
  quote-verified findings are written by the trust policy below. With the local model running,
  `conductor/` fills relations and properties from quotes and can veto doubtful ones; it never
  forces a write and never resolves a conflict. Every model output is an event; replay never runs
  a model.
- **Search.** Dense, keyword and graph arms fused by reciprocal rank, then a cross-encoder.
- **Schema.** The schema is a fold of schema events in the log (rename, retire, retype, retarget,
  describe, add, undo), so a rename moves no id.

## The gates (still true)

`CG_READ_ONLY=1` registers no write tool and every write verb refuses. Token roles (`CG_TOKENS`
reader, writer, admin) are checked where the verb runs (`server._gate_data_write`,
`authz.require_memory_admin`), pinned by `tests/test_mcp_write_gates.py` and
`tests/test_rest_write_gates.py`. No bulk decision is reachable from document content.

## The MCP surface (superseded)

The 39-tool list that stood here is replaced by the seven-tool default in
[TECHNICAL.md](../TECHNICAL.md#your-ai-tools). Retired tools and what replaced them:
`server._RETIRED_MCP_TOOLS`.

## Workbooks as data (still true; `extract/workbook.py`, `tabular/`)

- `read_workbook` opens any xlsx or xlsm, repairs malformed defined names, follows no external
  links, uses cached formula values, fills merged cells, reads hidden sheets and flags them, and
  records a failing sheet without losing the rest. Row and column bounds: `CG_XLSX_MAX_ROWS`,
  `CG_XLSX_MAX_COLS`.
- Regions are found by shape (`tabular/extract.py`): heading rows, body, section and total rows.
  Each becomes a typed SQL table (`xt_*`) with the source cell of every value
  (`cell_provenance`). The cell budget per document is `CG_TABLE_MAX_CELLS`.
- The text of a table is one short region (heading, header, first rows, totals); the rest lives
  only in SQL.
- Query: MCP `tables` and REST `/v1/tables/*`: ranked discovery, filters, group-by, and read-only
  SQL with a time limit; every row cites its cells. Check: `python -m tests.eval.sheets_eval`.

## Earned autonomy (still true; `autonomy/`)

Write, show, undo, instead of review before write. Trust states: `confirmed` (a person), `agent`,
`auto` (the policy), and `tentative` (passes every gate, not yet earned; usable, labelled, half
weight in the graph arm). A finding becomes `auto` with a verified quote and two independent
sources (content hash, versions, near-duplicates and pasted passages collapsed), or when its type
has earned it by spot-checks (one-sided 95% Wilson lower bound at least 0.90; other projects'
answers are a capped prior). A contradiction re-opens a fact. `GET /api/v1/activity` lists what the
engine did; `POST /api/v1/activity/undo` undoes a group exactly. A date scopes a value only when
its quote binds it; ended values are history, never current.

Superseded: the review queue and the "Needs you" screen are gone. What the engine is unsure of is
set aside (`autonomy/volume.py`) or kept tentative; an agent can read conflicts and record a
conservative check (`review_batch`, `review_decide`, `autonomy/agent_review.py`), undoable as one
activity entry.

## Conflicts (still true, being reworked; `conflicts/`)

Claims are mined from document sentences, graph facts and table cells, normalised (currency,
magnitude, percent, ranges, periods) and compared per entity and aspect. A pair gets a verdict:
conflict, change over time, different scope, rounding or same value. Resolutions are events and
feed a per-document reliability used in ranking. Routes: `GET /v1/conflicts`,
`POST /v1/conflicts/resolve|undo`. The screen is not on the rail; it opens from links.
Table-row findings follow the project's table-matching setting, off unless switched on.

## Graph quality (still true)

Four layers that connect the map without a model, all written as tentative findings through the
same policy: tables to graph (`tabular/mapper.py`; caps `CG_TABLE_GRAPH_MAX_ROWS`,
`CG_TABLE_GRAPH_MAX_DOC_ROWS`), fixed prose patterns (`relpatterns.py`, `CG_REL_PATTERNS=off`),
node admission and demotion of nodes with no edge, value or support (`admission.py`,
`CG_ADMISSION=off`), and **Rebuild graph** (`regraph.py`, Settings, Advanced) which re-reads
every document and sets aside engine-written facts the current engine no longer finds. Measure:
`scripts/eval/graph_quality.py`.

## Document dates and recency (still true; `docdates/`)

- Each document version has one "as of" date: a stated date (title or cover, then file name, then
  a date the text gives as its own), refined by file metadata, never by the file's modified time.
  The fiscal-year start is per project: your setting, else what documents state, else January.
- A document at least 12 months older than one sharing a named entity is badged "older"
  (`CG_OLDER_MONTHS`); information only, nothing is hidden.
- **Recency rule** (`docdates/recency.py`, one decision for conflicts, contradictions, review and
  property history): the newer value wins when the two date intervals do not overlap and the
  property can change; the older becomes dated history, shown as an update with a one-click
  "Keep older". It stays a conflict for a person when periods overlap, a side is undated, the value
  is a fixed fact, or the newer source is much less reliable.
- Ranking uses recency only as a tie-break (`CG_RECENCY_TIEBREAK=off` disables it). Answers state
  the newest source's value with its date and older values only as history.
- Checks: `scripts/eval/doc_dates_eval.py`, `scripts/eval/answer_dates_eval.py`.
