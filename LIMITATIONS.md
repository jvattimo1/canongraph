# CanonGraph limitations

What does not work yet, or works only in part, grouped by where you meet it. The roadmap
([ROADMAP.md](ROADMAP.md)) says what comes next. If something surprises you and is not here, tell
us.

CanonGraph is a local-first project memory for one person or a small trusted team, shipped as a
free, open-source (MIT) Mac app. It is not a multi-tenant service.

---

## Everywhere

- **Apple Silicon Macs only** for the app, OCR and the bundled model runtime; macOS 13.3 or later.
  Recording the Mac's sound needs macOS 14.4 or later. A build with no signing identity is signed
  ad hoc and Gatekeeper blocks it on another Mac. The engine and CLI run on Linux from a checkout,
  without OCR.
- **No account is needed.** The app has no sign-in. It sends one anonymous "app opened" count a day, which Settings → Privacy switches off.
- **Memory.** A project of about 1,500 documents has been seen using about 6 GB in the engine
  while open (an invented project of that shape measures about 1.5 GB), and the two workers use
  1.7 to 3.6 GB (import) and 5 to 7 GB (extraction) while they run. Two projects importing at once
  can take 20 GB, so only one imports at a time (see Documents).
- **The evaluations are small and mostly invented.** They catch regressions and show direction;
  they do not establish accuracy on your documents. Check the citation before relying on a number.
- **Languages.** The Overview's word lists cover English, German and French. Other languages are
  read less well.
- **Several engines on one project.** The one-project-at-a-time limit is per engine. An AI app's
  own engine serving another project is not held back by the app's, so memory can still add up.

## Overview

- **Needs Reading switched on** for facts from narrative documents; the first build makes roughly
  10 to 45 calls to the AI you chose (Claude Code, Codex or a model on your Mac). Tables are read without it.
- **Unseen kinds of document are the weak spot.** On invented rooms nobody tuned on, what is shown
  about 97% of what is shown is right and 97% of the expected facts are found (about 77% at first
  contact with a new room). Shapes the rooms did not contain have been missed on real projects
  (an industry report read as the company's own statement, an answered request list, a headcount
  in words); each such case is added as a test, and the next unusual one may still be wrong.
- **Odd layouts.** A statement laid out in an unusual way, facts that exist only in a diagram, or a
  table split over several tables can be missed. The "What was read for this page" line says what
  was read, and how many answered request-list rows were left for the next build.
- **Set aside by mistake.** A document can be taken for another company's, a comparison or market
  research. The way back ("use it anyway") is on its line under Key documents. A document named like
  a call, meeting or access list may skip a management table inside it.
- **Dates and periods.** The current year with no flag may be a budget or a partial year and is not
  guessed. "FY25", "2024/25" and "2025" in one table count as one year and the later columns are
  ignored. A fiscal year in one table against a calendar year in another reads as a disagreement.
  A file name that contains a date-shaped product code can date a document.
- **Key measures.** The same name under two site blocks of different tables merges into one value.
  A figure for one site or customer can be shown as the company's; only the prompt stops it. A true
  actual next to the word "target" is held back. A change you make to hide a row takes effect at
  the next build.
- **People and customers.** A title such as "Former CFO, now board adviser" lands under "other
  people". A customer list of more than 80 rows is cut without saying so. A correction about a
  parent or a site is not specially guarded.
- **Systems and sites.** A truly retired system whose quote names its successor can stay "in use".
  A state column about the site that is not read leaves a closed site as current. Two different
  products whose names differ only by spacing can merge.
- **Subsidiary figures.** A headcount taken from a subsidiary's own report may show as a second
  value.

## Documents and importing

- **One project imports at a time** in the app. A second project waits ("Waiting for ...") and
  starts when the first finishes or when you open it. After a relaunch a project that is not on
  screen resumes only when opened. The number of files waiting counts files, queued documents and
  tasks together, so it can exceed what you dropped.
- **An import into a project you switch away from mid-import** can lose at most the one file being
  read; its rows stay queued and resume. This applies to the agent-side engine, not the app's.
- **Deleting or renaming a project while it is opening** can briefly fail or leave an empty file in
  the folder being removed.
- **Tables.** Spreadsheets are exact; a table inside a PDF is read as a table only when its glyph
  positions are clean, otherwise as text.
- **The first search of a session is slow on a large project.** With about 1,500 documents it can take 15 seconds or
  more while the engine gets ready. Later searches usually take a few seconds or less.
- **Large projects.** Vector search is exact brute force, not an approximate index. The graph view shows the most connected nodes only,
  and says so.

## Ask and search

- **Another project by name** (`profile=`) is searched by keyword only. A linked project is
  searched with vectors and reranking, read-only.
- **Local model.** Optional. It can veto, fill and score; schema refinement from it is poor.
  Tiers above Lite need 48 GB (Standard) or 96 GB (Max) of RAM; Overnight is experimental.
- **Relations are the weak half.** Relations the local tagger reads from prose are held, not
  accepted; a pronoun-only relation always goes to a person.

## Calls

- **Recording is new and has had little real use.** Known rough edges: after "mute my side" is
  lifted, a few queued blocks can be written as sound (about 10 ms, more under load); the bar may
  not appear above another app's full-screen window or hide from screen capture; the remembered
  position can be off on displays of different density, and two identical displays share one spot.
- **A call recorded from the middle** is flagged as partial, from the calendar or from a
  mid-sentence start; neither sign is always present.
- **Opening a call of a project that is not open** opens that project fully, which can start its
  extraction worker. The same holds for a tick, "write again" or "Write with Claude" there.
- **Filing.** A call filed into two projects keeps its ticks, title and summary in the first only.
  Filing from the command line and the app at the same moment is not covered. A call filed and then
  taken out gets back the ticks it had before filing. The audio of a live recording is not moved when
  the call is taken out. After filing from "Not filed" the page can fail to open the call
  ("not found") until you reopen it.
- **A typed title** is used in the list and by AI apps, not in search, exports or the Overview.
- **Summaries.** "Write with Claude" follows the open project's setting, not the one the call was
  filed into (the engine is right and falls back to rules). The daily limit for Claude summaries
  resets when the engine restarts. The Mac-wide switch for calls not yet filed is shown only in
  Settings, Calls.
- **An AI app that knows a call's job id** can still read a call filed into a walled project; the
  list no longer hands out such ids.
- **Any process of your user can read the engine's environment**, including its token. An AI app
  with a shell could use it to reach every route. This predates the current build.

## Findings and History

- **Conflicts are hidden while they are reworked** (they gave too many false alarms). The switch is
  one line in `desktop/app/src/lib/features.ts`. An AI app can still be told of a disagreement.
- **The engine adds and never overwrites.** A wrong low-confidence entity or an undecided duplicate
  shows only as a stray or doubled node on the map until someone looks.
- **Autonomy is earned slowly** on a small project: a type needs about 25 error-free spot-checks
  before its facts are accepted without a second source. Until then they stay tentative.
- **The contradiction radar** compares only properties a topology declares single-valued, by
  normalised equality, so "NYC" and "New York" read as different, and a newer claim more than 90
  days later is treated as an update. Facts captured with no source and actor are invisible to it.
- **Retracting a merged-away entity** leaves an inert redirect row. Retract before merging, and
  prune before merging: pruning markers do not follow merges.
- **Demotion is whole-fact.** A later low-confidence value on a trusted entity is handled at recall
  by its confidence, not by the demoted flag.

## Outputs and panels

- **Panels** an AI proposes are saved only when you approve them in the app.
- **Existing projects keep the schema they were created with**; template improvements reach new
  projects, or old ones through a schema edit.

## Privacy and forgetting

- **Opt-in features do send text out.** Reading and written call summaries send text to the
  AI you choose (through your own Claude Code or Codex, or a model on your Mac); nothing is sent until you agree, and what was sent is recorded.
- **Forgetting is hardening, not cryptographic erasure.** `redact`, `retract` and `purge` delete the
  events and scrub the stores, but the SQLite write-ahead log, copies you made and sync segments already
  sent may keep the data until they are rotated. Rely on full-disk encryption.
- **Data is not encrypted at rest** by CanonGraph.
- **Origin purge is only as good as the recorded origin.** Facts written before provenance was
  stamped match nothing. Its query reads the whole log each time.

## Teams

- **Single user or a trusted team.** Per-user tokens have reader, writer and admin roles on MCP and
  REST; there are no permissions inside a project.
- **Team sync is signed additive replication, not a merge.** Concurrent edits to the same field of
  the same entity are not reconciled; the last import wins.
- **`as_of` is transaction time**, what the log knew by then, not what was true in the world.

## Capture hook

- **Automatic capture writes to the project it resolves at run time.** With several projects, set
  `CANONGRAPH_PROFILE=<name>` so a detached capture cannot land in another one.
