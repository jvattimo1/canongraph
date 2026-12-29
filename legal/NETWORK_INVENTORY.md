> Engineering inventory that backs every network claim in [PRIVACY.md](PRIVACY.md); not legal
> advice. Re-verify before each release (method at the bottom).

# CanonGraph — outbound network inventory

Verified against version 2.1.1 (2026-12-28) with the method at the bottom. "Loopback"
means `127.0.0.1` on the user's own Mac; no packet leaves the machine.

## A. Connections to the internet that exist in the code today

| # | What | Where in code | Destination | Trigger | Data sent |
|---|---|---|---|---|---|
| A1 | Local model download (Qwen GGUFs) | `desktop/src-tauri/src/models.rs` (`download_file`, `download_parts`; reqwest, rustls) | `https://huggingface.co/<repo>/resolve/<pinned commit>/<file>` (+ HF CDN redirect hosts) | **User clicks Download** (Welcome, Settings → Models, Tiers). Never automatic. | Standard HTTPS request: IP address, `User-Agent`, `Range` header on resume. No account, no token, no document content. |
| A2 | Experimental "Overnight" runtime (Colibri) | `desktop/src-tauri/src/colibri.rs` (`ARCHIVE_URL`) | `https://github.com/JustVugg/colibri/releases/download/v1.12.1/…` (+ GitHub asset CDN) | **User clicks Install** on the experimental tier. | As A1. |
| A3 | OpenMP runtime for Colibri | `desktop/src-tauri/src/colibri.rs` (`OMP_URL`) | `https://api.anaconda.org/download/conda-forge/llvm-openmp/23.1.2/…` | Same click as A2. | As A1. |
| A4 | Experimental Colibri models | `model_catalog.json` entries with `"runtime": "colibri"` via `models.rs` | `https://huggingface.co/…` | **User clicks Download**. | As A1. |
| A5 | Call-transcription models (Parakeet, pyannote segmentation, ERes2Net, Silero VAD; about 530 MB) | `canongraph/calls/sttmodels.py` (`download`; engine, urllib) | `https://github.com/k2-fsa/sherpa-onnx/releases/download/…` (+ GitHub asset CDN); every file is pinned by sha256 and discarded if it does not match | **User turns on "Enable call transcription"** (Settings, Calls). Never automatic. | Standard HTTPS request: IP address, `User-Agent: CanonGraph`, `Range` header on resume. No account, no token, no document content. Recordings and transcripts never leave the Mac. |

## B. Loopback-only connections (never leave the Mac)

| # | What | Where in code |
|---|---|---|
| B1 | Desktop shell → engine REST API | `desktop/src-tauri/src/engine.rs` binds `127.0.0.1:0`; `proxy.rs`, `watch_cmds.rs`; `desktop/sidecar.py` runs uvicorn on `127.0.0.1` |
| B2 | Engine → local LLM (llama-server) | `canongraph/llm.py` (`urllib`, proxies explicitly disabled); `llm_server.rs` launches llama-server with `--host 127.0.0.1` |
| B3 | Graph viewer | `canongraph/viewer.py` — `127.0.0.1`-bound server |
| B4 | MCP server for the user's AI clients | stdio, or HTTP on `CG_HOST` (default `127.0.0.1`; only a user who sets `CG_HOST=0.0.0.0` exposes it) |

## C. Things that look like network use but are not, in the shipped app

* **Hugging Face hub in the engine** (`canongraph/embed.py`, `onnx_embed.py`, `onnx_rerank.py`): the
  frozen app sets `HF_HUB_OFFLINE=1` and points `HF_HOME` at the bundled models
  (`desktop/sidecar.py`), so the bundled embedder/reranker/extractor never reach the hub.
  (The developer CLI, run outside the app, may download these models on first use.)
  The release gate proves this: `scripts/release_gate.py` runs the frozen engine under
  `sandbox-exec` with all outbound network denied.
* **The webview (UI)**: CSP `connect-src 'self'` (`tauri.conf.json`) — the UI cannot fetch any
  external URL; fonts and icons are bundled.
* **Build time only** (not the user's machine): `desktop/build.sh` downloads the pinned llama.cpp
  tarball from GitHub; the model files bundled in the app are fetched on the build machine.
  The release gate's dependency audit (`scripts/gate/audit.py`) sends **package names and versions**
  (from the lock files, `Cargo.lock`, `package-lock.json`) to public vulnerability databases:
  `pip-audit` -> pypi.org / osv.dev, `cargo audit` -> the RustSec advisory-db on GitHub,
  `npm audit` -> registry.npmjs.org. No user data, no memory content; build machine only, never
  from the shipped app. Package installs from the locks fetch from pypi.org / files.pythonhosted.org.

## D. Data leaving the Mac through tools the USER connects (outside CanonGraph's control)

* **AI clients connected over MCP** (Claude Desktop, Claude Code, Cursor, Codex…): when the user
  connects one (Settings → AI), that client reads from the user's memory and may send what
  it reads to ITS provider's cloud under THAT provider's terms. CanonGraph does not make that
  connection itself.
* **"Send feedback"** (`desktop/app/src/lib/feedback.ts`): opens `https://canongraph.net/feedback/` in
  the person's own browser, with the app's version in the address and nothing else. The app itself
  sends nothing.
* **"Hand off to an agent"** (`desktop/src-tauri/src/agents.rs`): opens Terminal and starts the
  user's own coding agent with a prompt the app prepared from the chosen document. The agent's
  network use is the agent's.
* **Reader providers** (cg244, `canongraph/providers.py`): the engine's own model reading (Reading,
  the Overview's questions, written call summaries, linking, the table mapper) goes through one
  interface with four providers, none on by default, each chosen ONLY by the person in Settings and
  only after a consent that names it and its receiver (`consent_changed` carries `provider` and
  `receiver`; every `text_sent` carries `provider`): (1) `claude-code`, below, text to Anthropic
  through the person's own Claude Code; (2) `codex`: the person's own Codex command-line tool run
  as `codex exec` (read-only sandbox, `--ignore-user-config`, `--ephemeral`, an empty private
  working folder, the prompt on stdin, the reply read from its `-o` file), which sends the text to
  OpenAI under the person's own Codex sign-in. Codex's model has no shell (`--disable shell_tool`,
  with the CLI's other tool families also disabled) and the whole Codex process runs under a macOS
  sandbox profile (`/usr/bin/sandbox-exec`) that denies reading or writing the home folder, other
  volumes and the shared temporary folders, except the call's own folder, `~/.codex` (its sign-in)
  and the CLI's install; without `sandbox-exec` the call is refused. So nothing but the prompt can
  reach OpenAI through it (cg247: a read-only sandbox alone let the model read any file); (3) `local`: the model the app already runs on
  loopback: nothing leaves the Mac and no egress record is written; (4) `command`: a program and
  arguments the person configured in Settings (run with an argv, never a shell, a minimal
  environment with no CG_* variable, a private temporary folder; the prompt on stdin and the reply
  on stdout; its process group is killed when it answers or times out, and no file it writes,
  its reply included, may pass 8 MB). CanonGraph cannot know where that command sends the text. The command is a
  Mac-wide setting written only by the admin-gated route `/api/v1/reading/command`, which the
  desktop shell forwards only after the person says yes in a NATIVE dialog that shows the program
  (by its full path) and every argument exactly as the engine will run them (cg247: the engine
  rewrites nothing, does no PATH lookup and refuses any part that dialog could not show exactly);
  the file is read only if it is the user's own regular file, mode 0600, not a symlink. No MCP
  tool, no project file and no import can set or select it. A settings file that arrives inside a project
  and names a provider sends nothing until the log holds the person's consent to that provider.
  Every call is checked against the project's CURRENT choice before it is sent (cg247): a Reading
  run, an Overview build or a judge run that started with one provider stops when the person
  switches the project to another or turns it off, and a call summary with no agreed provider is
  not sent (never to a default). A prompt larger than the chosen provider can read is refused
  before it is sent: it is not a call, counts against no limit, and the status says it was too
  large for that model.
* **Reading** (`canongraph/reading.py`, Settings → AI → Reading): OFF by default, per memory
  (`<memory folder>/reading/settings.json`, `engine: off|claude|codex|local|command`; `claude` is
  Claude Code). When the user turns it on for a
  memory, the engine starts the user's own Claude Code headless (`claude -p`: no tool, no MCP, own
  settings off, nothing persisted) and gives it THE TEXT OF THAT MEMORY'S DOCUMENTS (whole documents
  while the memory is small, document cards and the passages being compared once it is large),
  including table rows and the column totals CanonGraph computed. Claude Code sends that text to
  Anthropic under the user's subscription. This is the largest amount of document text the product
  can send anywhere; it runs after imports go quiet, within a daily budget, on what changed. Turning
  Reading off stops it; what was already read stays in the memory. Only the app's settings route
  (`/api/v1/reading/settings`) can change the switch; no MCP tool does.
  The **Briefing judge** (`canongraph/briefing/judge.py`, cg162; **off by default** since 1 Dec
  2026: it makes no call unless `CG_JUDGE_DAILY_CALLS` is set above 0) uses the same path under the same
  switch, consent and daily limit: in the background briefing build only, one call per flagged
  disagreement (at most 30 per rebuild and at most `CG_JUDGE_DAILY_CALLS`, default 90, per project
  per local day), each carrying ONLY the two cited passages, their document names and dates, the two
  values and the rule's one-line question. A passage is at most 2,000 characters: for a table cell,
  the sheet name, the table's title, the line above the table, the heading rows over the cell, the
  row's label, the cell's address and value and up to 3 neighbouring cells each way in its row and
  column; for prose, the cited words with up to 500 characters either side, cut at sentence
  boundaries, after the nearest heading. What it sends is recorded as Reading's `text_sent`, one
  record per batch of up to 5 calls, counting the characters of all of the above.
  The **Overview fact sheet** (`canongraph/overview/`, cg167) uses the same path under the same
  switch, consent and daily limit. It sends the WHOLE TEXT of at most six KEY DOCUMENTS of the
  project (plus any the person pins), each with its table rows, in pieces of at most 120,000
  characters, each with the document's name and a fixed list of 15-25 questions plus seven table
  questions (financials, systems, sites, customers, products, team, vendors; each row quoted); then
  one call with only the facts it kept (short values and their quoted words) to write the one line
  under the title (cg170). Two more calls exist, both only on the person's own request: "Your
  question" (the question's words, bounded to 300 characters and sent as data, with the key
  documents, once per question and key document, again only when that document changes) and "AI
  opportunities and risks" (one call carrying only the kept facts and their quotes, never document
  text). Site coordinates come from a bundled offline gazetteer (GeoNames cities5000, CC BY 4.0, with Natural Earth, public domain); no
  geocoding service is called. A
  document is sent again only when its text changes. In numbers (cg173): a fact-sheet call carries
  at most 120,000 characters of one document plus about 9,000 (general) to 11,000 (deal) characters
  of fixed questions and rules; a malformed reply re-sends that call once. The one line carries at
  most 40 facts (values up to 200 and quotes up to 400 characters each); the analysis at most 80;
  a question call at most 120,000 characters of one document plus about 2,000. At most 24 calls per
  build or per question (`overview.factsheet.BUILD_CALLS`; a person's questions re-asked in a build
  share the build's 24), so at most about 3.2 million characters per build, and
  `CG_OVERVIEW_DAILY_CALLS` (default 60) per project per local day. A six-document project whose
  documents each fit one piece takes 7 calls (six documents and the line). Recorded as Reading's
  `text_sent` (one record per step of a build or question: calls, documents, passages = calls, and
  the characters of every prompt sent, as Reading counts them) plus a contentless `overview_fact`
  run record. In this version it runs only when a build is started explicitly (no route, page or
  schedule yet).
* **Consent and "what was sent" records** (`canongraph/consent.py`, cg108): two contentless events in
  the memory's own log, so they travel with an exported memory and are skipped by a build that does
  not know them. `consent_changed` `{feature: reading|call_summary, state: on|off,
  disclosure_version, at, via: app|agent}` is written once per real change of a switch (turning ON
  records first and is refused if the record cannot be written). `text_sent` `{feature, at, model,
  calls, documents?, characters?}` is written each time text is actually sent (Reading: once per run,
  also when a call fails; call summaries: once per summary), counts only, never text or names. The
  disclosure wording and its version live in `consent.py` (a test pins one to the other). Settings
  shows the wording and a line such as "Last sent: 12 documents on 3 Nov" or "Nothing has been sent
  from this memory" beside each switch. NOT covered: the table mapper and the linking pass below
  (off, no screen) write no such record.
* **The table mapper and the linking pass** (`canongraph/tabular/model_map.py`,
  `canongraph/linking.py`): both use the same headless Claude Code call and are switched on by the
  CURATOR setting (`enabled`, default off, `canongraph/curator/store.py`), not by a setting of their
  own; both require the curator's agent to be Claude Code. The table mapper sends a table's heading
  rows and up to ten body rows of real cells; the linking pass sends the names and the sentences
  around them that it is asked to judge. The background curator run and its `/api/v1/curator*`
  routes were removed, and the app has no screen for the setting, so both stay off. (If the curator
  is off and a local model is configured, the table mapper asks that local model instead; nothing
  leaves the Mac.)
* **Re-reading** (cg297, `canongraph/rereading.py`, Settings -> Reading): the second stage of Reading, ON by
  default only where Reading is on and its provider agreed (its own switch turns it off; never the model on
  this Mac). It sends text to the SAME provider as Reading, under the SAME agreement and `text_sent` record
  (feature `reading`): the documents, the transcripts of calls and the notes an AI app saved with
  `remember` that changed since its last run, what is already understood (statements it wrote), and the
  questions asked in AI-app sessions (what the session log already holds). It adds NO new receiver and no
  new egress; Reading's disclosure says so (reading-3). The sample project never runs it; a project that
  keeps its calls on this Mac does not send them. At most 6 calls a run and 30 a day (both settings), only
  when the app has been idle 10 minutes, no call is being recorded or imported and memory pressure is ok.
  It writes notes beside the project (`<memory folder>/rereading/`) and never changes a figure, a document
  or anything the person wrote; each change can be undone.
* **"Change this page" on the Overview** (cg309, cg313, `canongraph/overview/request.py`, routes
  `POST /api/v1/overview/change` (answers at once with a token) and `GET /api/v1/overview/change?token=` (the
  answer)): ON BY DEFAULT (`CG_OVERVIEW_CHANGE=0` turns it off), with its OWN agreement (feature
  `overview_request`, wording `overview-request-2`; Reading's wording and version are untouched). The person
  types one sentence saying what the page should show. Only when Reading is on for the project and agreed with
  the provider it uses, that provider is ready, the person has chosen Continue under this box's own disclosure
  once for that provider (the Mac's own record, `consent-log.jsonl`; a new version of the wording asks again; the
  model on this Mac needs none because nothing leaves the Mac), and the project is neither the sample nor marked
  "no model" (all checked by the engine at each send), ONE prompt goes to the project's Reading provider
  holding: that sentence; the page's outline (each tab's and block's id, kind, title and whether it is hidden or
  the person's own); the page's plain-text read, at most 6,000 characters (summary, key metrics, facts and key
  measures with the document or call each rests on, key documents' names and headings, people's names and roles,
  next steps from the newest calls with their speakers, and the person's own timeline dates and notes; hidden
  tabs are included; never a document's text, nor the text of the person's own note or question blocks); and the fixed list of changes. One retry on an unreadable reply; 30 a day per
  project. Each send writes a `text_sent` record, feature `overview_request` (counts and the provider only).
  The box says beside it, before anything is sent, who receives the sentence and what the page holds, and the first time per provider shows the full disclosure
  naming each kind of thing sent. The reply
  is only a proposal: nothing changes until the person approves the card.
* **Call summaries, written by a model** (calls2b, cg279, `canongraph/calls/summary.py`): ON BY
  DEFAULT, with ONE app-wide choice of who writes them (Settings → Calls → Summaries: a provider
  on this Mac, or "Built-in (no model)"; `summary_writer` in `call-recording.json`; never chosen =
  the provider agreed to for Reading, else the first provider that is ready). Nothing is sent until
  the person has seen that provider's disclosure once (the Mac's own record,
  `consent-log.jsonl`, feature `call_summary_app`; the model on this Mac needs none because nothing
  leaves the Mac); until then the built-in summary is shown with a line saying so. A project may say
  "no model for this project" (`no_model` in `<memory folder>/call-summary-settings.json`); the
  sample project never calls a model. The engine then starts the chosen provider (for Claude Code the
  user's own, headless: `claude -p`, the same hardened one-shot call: no tool, no MCP, own settings
  off, nothing persisted) with the call's transcript lines, the user's notes and the memory's custom
  instructions; the provider sends them under the user's own account. **cg312: for a call FILED in a
  project, the prompt also carries ONE fenced block (`<project>`, `canongraph/calls/summary_context.py`)
  of the project's names as its documents spell them (the subject company with its short names, key
  people and roles, systems, products, customers, vendors) and short key-fact lines with the name of the
  document each comes from, built without a model from the Overview as its page shows it (the person's
  corrections in force, hidden measures and facts of documents no longer in the project left out; cg315),
  with invisible and control characters removed, at most 6,000 characters,
  so that a name the speech-to-text wrote wrongly is written as the documents spell it and a figure said
  on the call can be set beside the documents'. It goes only when ALL hold at send time: the call is filed
  in a project and that project is still the open one (cg315); the summary writer is the provider the
  person agreed to for Reading on THAT project and
  Reading is on there; the project is not "no model" and is not the sample; and the person has agreed to
  the call-summary disclosure `call-summary-2` for that provider (whoever agreed to `call-summary-1` is
  shown the new wording once, and until they continue summaries are written without the block, not
  downgraded to built-in). Otherwise the prompt is exactly what it was before. Each part of a long call
  carries the block; the combining call does not; the block never changes how a call is split (cg315: it
  is shortened at a line boundary or left out when it does not fit). A summary item naming a block name
  that nothing said on the call is near is dropped (cg315). A calls-not-yet-filed summary never carries one. The
  `text_sent` record counts the block's characters in `characters` and, apart, in `project_context`; the
  stored summary records `project_context: true|false`.** It runs when a recording or an
  import lands, and in the background for older calls (one at a time, newest first, never during a
  recording, an import or low memory, inside the daily limit, with a Pause). Small model
  (`sonnet` by default) and a hard per-summary cap (`--max-budget-usd`, default $0.25). Each summary
  writes a `text_sent` record. Recording audio NEVER leaves
  the Mac; live call recording itself (`desktop/src-tauri/src/recorder/`) makes no network
  connection, and the opt-in calendar offer reads EventKit locally only. Recording files the engine
  writes (settings, session state, the transcription queue, staged transcripts) are owner-only
  (files 0600, folders 0700; `canongraph/private_fs.py`, as `private_fs.rs` does for the shell).

## E. Usage count and updates

| # | What | Where in code | Destination | Trigger | Data sent |
|---|---|---|---|---|---|
| E1 | Update check + download (Tauri updater, minisign-verified) | `src-tauri/src/updater.rs` | `https://github.com/<releases repo>/releases/latest/download/latest.json` and the release asset | **Automatic**, 8 seconds after launch, only inside the desktop app (`desktop/app/src/components/UpdateNotice.svelte`); also Settings → "Check for updates" | IP address, `User-Agent`, current app version/platform/arch (Tauri updater request). |
| E3 | The anonymous "app opened" count — PostHog | `src-tauri/src/usage.rs` (closed schema `src-tauri/src/usage/schema.json`; config `src-tauri/usage.config.json`; the page only has the Settings switch, `desktop/app/src/lib/usageCount.ts`) | `https://{us,eu}.i.posthog.com/capture/` (set in `usage.config.json`) | At most once per UTC day, shortly after launch, only when the build carries a key and the Settings → Advanced → Privacy switch is on (default on); a failure is silent and not retried until the next launch | ONLY `app_opened` with app version, OS name, OS major version, CPU architecture, plus the random install id as `distinct_id`. No account or user id exists. IP address reaches the host as with any request (GeoIP disabled per event; the project should also discard client IP data). |

E1: `tauri.conf.json` sets `plugins.updater.dangerousInsecureTransportProtocol: false`, and
`updater.rs` restricts runtime overrides to https (loopback only in debug builds).

## How this was verified

```
grep -rnE "requests\.|httpx|urllib\.request|urlopen|hf_hub_download|snapshot_download|from_pretrained" canongraph desktop/sidecar.py
grep -rnoE '"https?://[^"]+' desktop/src-tauri/src/*.rs
grep -rn "reqwest::" desktop/src-tauri/src
grep -rnE "fetch\(|https?://" desktop/app/src          # UI; plus the CSP in tauri.conf.json
grep -rniE "posthog|clerk|workos|telemetry|analytics" canongraph desktop   # only src-tauri/src/usage.rs and its schema
```
Each hit was read in context; test-only URLs (`evil.example`, local mirrors) are excluded.
