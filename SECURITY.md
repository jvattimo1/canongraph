# Security Policy

## Supported versions

CanonGraph ships as a desktop app, updated in place from its releases. Security fixes are applied
to the latest release; update to receive them.

## Reporting a vulnerability

Please **do not** open a public issue for security vulnerabilities.

Instead, use GitHub's private vulnerability reporting: go to the repository's **Security** tab
→ **Report a vulnerability**. This opens a private advisory visible only to the maintainers.

Please include a description of the issue, steps to reproduce, and the impact. We'll acknowledge
your report and keep you updated on the fix. If you cannot use GitHub, write to
canongraphai@gmail.com and leave the details out until we reply. Please do not include real documents or personal
data in a report; use invented examples.

## The security model in short

- **Local by default.** Documents are read, indexed and searched on the Mac. The engine
  (`canongraph/`) makes no telemetry calls and the bundled models run offline. Text reaches
  an AI provider only through the features listed under *What can leave the Mac* below, and only after
  the person has agreed.
- **The app page is not trusted with the engine.** The app's web page never holds the engine's
  token. Every call goes through one Rust proxy that normalises the URL and forwards only the
  method and path pairs in an explicit allow-list (`desktop/src-tauri/allowed_routes.txt`);
  anything else is refused in Rust before any request is made. The same list is read by the proxy,
  a front-end test and a Python test, so a new page call must add its line.
- **Destructive actions need a person.** A route that destroys data (delete a project, remove a
  document, retract, merge, forget, delete a recording, and similar) is tagged `!` in that list.
  Before forwarding it, Rust asks in a **native system dialog** with a fixed sentence per route
  and Cancel as the default (`desktop/src-tauri/src/confirm.rs`). A script in the page cannot draw
  or click that dialog, and a "no" makes no request. A Python test fails on a destructive handler
  without the tag.
- **Agents are limited too.** Every write tool is gated at the call (read-only mode and role), not
  only at registration; `CG_READ_ONLY=1` removes the write tools. Removing CanonGraph from an
  agent asks the person each time. `run_script` runs an agent's short JavaScript in a separate
  process under the macOS Seatbelt sandbox with call, size and time limits; where Seatbelt cannot
  be applied it refuses to run (unless `CG_CODEMODE_ALLOW_UNCONFINED=1` is set on purpose).
- **App data is not a document folder.** Importing a path is confined to the allowed roots (the
  home folder by default, or `CG_INGEST_ROOTS`), hidden files and folders (`.ssh`, `.aws`,
  `.config`) are refused, and so is anything under `~/Library` except cloud-drive folders and the
  app's own import folders, because that is where the app keeps recordings and notes. The refusal
  does not echo the path or say whether it exists.
- **Dependencies are audited before release.** The engine is built from a hashed lock
  (`requirements-engine.lock`, installed with `--require-hashes`), and the release gate runs
  `pip-audit`, `cargo audit` and `npm audit` (`scripts/gate/audit.py`). High and critical findings
  fail the release; an accepted advisory needs a reason and an expiry date in
  `scripts/gate/audit-allowlist.json`. GitHub's code scanning runs on every pull request, and Dependabot
  reports known problems in dependencies. See [docs/RELEASING.md](docs/RELEASING.md).

## Deployment notes

A few things to know when running CanonGraph beyond the app's own loopback engine:

- **HTTP transport requires authentication.** Over HTTP the server enforces a bearer token
  (`CG_AUTH_TOKEN`, or per-user `CG_TOKENS` with reader/writer/admin roles) on every route except
  the unauthenticated liveness probes `/health` and `/ready` (the latter returns only boolean
  readiness checks, never project detail), and it fails closed — it refuses to start unauthenticated unless you explicitly
  set `CG_ALLOW_ANONYMOUS=1`. Only use anonymous mode on a trusted local network, on purpose.
- **The engine writes to local disk** under `CG_DATA_DIR` (default `~/.canongraph/`).
  Treat that directory as containing your ingested data.
- **Data at rest is local plaintext, created owner-only.** The `~/.canongraph/` home and each
  project folder are created with mode `0o700`, and the data files inside them (`log.sqlite`,
  `chunk_vec.sqlite` and their WAL/SHM files, `embed_cache.sqlite`, `config.json`,
  `profile.json`) with mode `0o600`, so a
  co-user on a shared host can't read your private project. The contents themselves are not
  encrypted — rely on filesystem/disk encryption for at-rest confidentiality. (Permissions are
  best-effort on non-POSIX systems.)
- **What `redact` does — and its exact boundary.** Redacting a document (`canongraph redact
  <doc_id>`) physically deletes its document events from the event log — including the
  `document_version_created` / `chunk_set_created` events, which carry a copy of the body —
  rebuilds the projection (dropping the document's Chunk nodes and vector-index entries), purges
  the document's embedding vectors from `embed_cache.sqlite`, and **deletes the stored file the
  document came from** (`<data_dir>/assets/…`) unless another document still references those
  exact bytes. Only a contentless audit marker is retained. **All three** SQLite stores — `log.sqlite`, `embed_cache.sqlite` and
  `chunk_vec.sqlite` (chunk text + vectors) — run with `PRAGMA secure_delete=ON` and, after a
  redact, checkpoint-truncate the WAL and `VACUUM` so freed pages holding the removed
  plaintext/vectors are best-effort scrubbed. The same scrub and the same stored-file deletion run
  on **every** path that forgets a document — `redact`, the provenance-firewall `purge`, and
  `prune commit` — from the MCP tools and the CLI alike. A project is one SQLite store (the
  Kùzu graph database was removed in 2.0). A project created by a build before 2.0 may still have a
  `graph.kuzu` file beside its log: the engine never opens it again, and therefore never redacts
  from it — delete that file yourself once you have upgraded. The release gate checks that
  forgetting and redacting leave no trace in search, vectors, tables or the bytes of any file of a
  project.

  **This is hardening, not a proof of unrecoverability.** Once data has been written to disk, true
  erasure cannot be guaranteed from the application layer: SSD wear-leveling and copy-on-write
  filesystems may retain old copies, and OS page caches, swap, filesystem snapshots, and copies made elsewhere
  are all outside this scrub.
  **Rely on full-disk / filesystem encryption for at-rest confidentiality.** The scrub reduces
  casual recoverability of freed pages; it is not a secure-wipe guarantee.

  **Asset bytes and the crash seam.** A filesystem unlink cannot join the log transaction, so the
  log (the source of truth) is compacted FIRST and the file deleted second. A crash in between
  leaves the log correct and the bytes still on disk. Redaction is therefore idempotent and
  completing — re-running it on an already-redacted document finishes the deletion — and every
  redaction also sweeps any vault file no surviving document version references, so an orphan left
  by an interrupted run is collected by the next redaction of *any* document. If the deletion
  itself fails (permissions, a read-only volume), `redact` surfaces the failure rather than
  reporting success: assume the bytes are still there until a re-run reports otherwise.

  **Redaction removes the document, not derived facts.** `redact` removes the document itself (its
  text, chunks, and embeddings). It does **not** retract structured entities or relationships that
  were previously extracted from that document into the graph — those were separately ingested
  facts. To remove a wrong structured fact, use `retract` (below); redacting a source document does
  not un-say what was already asserted from it.
- **What `retract` does — and its exact boundary.** Fact-level retraction (`canongraph retract
  entity <TYPE> <KEY>` or `canongraph retract relationship <REL_KEY> <FROM_KEY> <TO_KEY>`)
  physically deletes the contributing events from the event log — every `entity` event that
  resolves to that entity (and, cascading, every `relationship` event with it as an endpoint), or
  the specific `relationship` events for one edge — then rebuilds the projection so the fact is
  gone from materialized state **and** the graph (no node/edge; a document that merely mentioned a
  retracted entity survives but loses that MENTIONS edge). Only a contentless audit marker (the
  identifying key(s) + actor, **no** other property values) is retained. This is a **physical
  delete + rebuild**, with the SAME at-rest boundary and caveats as redaction above: the SQLite
  stores run `PRAGMA secure_delete=ON` and, after a retract, checkpoint-truncates the
  WAL and `VACUUM`s to best-effort scrub freed pages — **hardening, not a proof of
  unrecoverability** (SSD wear-leveling, OS caches, backup copies and snapshots remain
  outside this scrub; rely on full-disk / filesystem encryption for at-rest
  confidentiality).

  **Known v1 boundary — retraction refuses merge winners / alias targets.** Retracting an entity
  that is a **merge winner** (another entity was merged into it) or an **alias target** (an alias
  key points at it) is currently **refused** (`retract` returns `{"error": ...}` / the CLI prints
  to stderr and exits non-zero) and deletes nothing. A surviving `alias`/`merge` marker still names
  the retracted key, so cascading the delete would mint a phantom identity on rebuild. Retract a
  fact **before** merging or aliasing it, or treat this as a known limitation of this version.
- **What `purge` (the provenance firewall) does — and its exact boundary.** `distrust` and `purge`
  act on an **origin** (`actor` / `source_doc_id` / `schema_version`) rather than on one fact:
  `distrust` is **reversible** (it appends the same contentless `demotion` markers automated pruning
  uses — nothing is deleted, `prune_undo` restores it), while `purge` **physically deletes** every
  event from that origin by driving `retract_entity` / `retract_relationship` / `redact_document`
  fact-by-fact, then rebuilds the projection, scrubs, and deletes the purged documents' stored
  files — so it carries **exactly the same at-rest
  boundary and caveats as redaction/retraction above** (hardening, not a proof of unrecoverability),
  and the same per-item refusal for merge winners / alias targets (recorded; the batch continues).
  `purge` is `destructiveHint=True`, **suppressed under `CG_READ_ONLY=1`** like `redact`/`retract`,
  and additionally requires an explicit **`confirm=True`** — a bare call previews and purges nothing.
  It also **tombstones the purged documents' content hashes** (`retracted_idem_keys`, hashes only)
  in addition to the ordinary redaction marker, so a re-imported sync segment cannot resurrect a
  purged origin's documents; plain `redact` does not do this.

  **Selection is by provenance metadata only** — actor / source_doc_id / schema_version, *never* the
  text of a stored document — so a prompt-injection string inside retrieved content can never steer
  a distrust or a purge. As with every destructive verb: act only on the user's own direct request.

  **Preview equals action.** Both verbs fold the origin's footprint **inside the same write lock**
  that then acts on it (the recheck-under-the-lock discipline the prune apply path uses), so a
  concurrent write cannot land between what was shown and what was done, and the counts returned
  describe the snapshot actually acted on. **Facts with no recorded provenance match nothing** —
  attribution is never inferred, so a purge is not a guarantee of exhaustiveness over a legacy log.
- **Models.** In the app, the embedder, reranker and extractor are bundled and the engine runs
  with the Hugging Face hub set to offline, so they never reach the network. The local language
  model and the call-transcription models are downloaded only when the person starts the
  download, from pinned revisions and checked by sha256. The developer CLI, run outside the app,
  may fetch the default embedder (`minishlab/potion-base-8M`) or the optional `st` embedder on
  first use; both are pinned to an exact commit revision (`canongraph/embed.py`).

## What can leave the Mac

Documents are read, indexed and searched on the Mac. The features below can send text to a
model. The person chooses which: their own Claude Code (text goes to Anthropic), their own Codex (to
OpenAI), the model on the Mac (nothing leaves it) or a command they set. Claude Code and Codex are
started headless, with their own tools off, and send the text under the person's own plan:

- **Reading** is switched on per project. **Written call summaries** follow one choice for the whole
  app, and a project can say no. Nothing is sent before the person has agreed to a notice that names
  the receiver. The agreement is recorded as a consent event; each time text is sent, a "what was sent" event records the
  counts (never the text or names) in the project's own log (`canongraph/consent.py`). Settings
  shows the last send.
- **The table mapper and the linking pass**: off by default, with no screen of their own, and
  they write no such record.

Everything else the app does over the network is one anonymous, switchable "app opened" count,
update checks, and downloads the person starts. File names,
entity names, questions and answers are never sent. An AI client the person connects (Claude
Desktop, Cursor, Codex, Claude Code) reads from the project and may send what it reads to its own
provider; CanonGraph does not make that connection. The full list is
[legal/NETWORK_INVENTORY.md](legal/NETWORK_INVENTORY.md).

## Desktop app: no account, one anonymous count

The desktop app has no sign-in, no account and no Keychain use. Security-relevant properties, each
backed by tests in `desktop/src-tauri/src/usage.rs`:

- **One event only.** `app_opened`, at most once a day per install, with the app version, the
  operating system name and major version and the CPU architecture. The schema
  (`desktop/src-tauri/src/usage/schema.json`) is closed: an event or property not in it cannot be
  sent. There is no free-text property and no user id; the only identity is a random install id
  made on first run and kept in the app's support folder. GeoIP is off on every event.
- **Off means off.** A build without an analytics key sends nothing, and so does a person who
  switched the count off in Settings. A failure is silent and never delays start-up.
- **Updates are signed.** The app installs an update only after verifying its minisign signature
  against the public key compiled into the app, over HTTPS. Known limit: the signature does not
  record the version, so a tampered feed could offer an older genuine release as "newer" (never a
  foreign binary); see [docs/RELEASING.md](docs/RELEASING.md).

## Team sync (signed log replication)

`canongraph sync export` / `sync import` let two instances share memory by exchanging **signed,
deduplicated log segments**. What it guarantees, and what it deliberately does **not**:

- **The team key is a shared secret — never commit it.** Signing/verification uses an
  HMAC-SHA256 keyed by `CG_SYNC_KEY` (env), or the profile's `sync_key` field as a fallback. The
  env var is the recommended source; the profile.json fallback lives owner-only (`0o600`) under
  `~/.canongraph/`, outside any repository. `.gitignore` already excludes `.env`/`.env.*`. Anyone
  holding the key can produce a segment your instance will accept — treat it like a password and
  share it out of band.
- **Import is fail-closed.** `sync import` verifies the HMAC signature (constant-time compare)
  **and** the topology fingerprint before appending anything. A tampered segment, one signed with a
  **different** key, or one built for an **incompatible topology** is rejected and **nothing** is
  imported. The signature covers the manifest **and** every event, so neither the payload nor the
  attribution can be altered without detection.
- **A segment is not confidential.** The HMAC provides **integrity + authenticity**, not
  encryption — segment files are plaintext JSON of your facts. Transfer them over a channel you
  trust (or encrypt at the transport/file layer); the signature only proves a segment wasn't forged
  or altered by someone without the key.
- **Idempotent + additive only.** Each event carries a stable content-hash idempotency key, so
  re-importing is a no-op. Only additive fact events (`entity`/`relationship`/`document`) are
  shipped; contentless markers (`redaction`/`retraction`/`alias`/`merge`) are **not** exported — a
  teammate's own entity resolution folds same-named entities, and shipping foreign delete/fold
  markers would reference entities the importer may not hold. Importing a segment therefore never
  deletes or retracts anything locally.
- **Verification status is not upgraded through re-sync.** The idempotency key content-addresses the
  fact and deliberately does **not** include the `verified` flag, so a re-sent copy of a fact that
  differs *only* in its verified status collides with the local copy and is skipped — **idempotency
  is by fact content**, and dedup of identical facts is preferred over a re-sync verification
  upgrade. Intended v1 behavior.
- **Retraction survives re-sync (`forget` means forget).** Retracting a fact physically purges its
  events, then records their idempotency keys — **sha256 content-address hashes only, never
  plaintext** (so the physical-purge privacy story is preserved) — in the retained `retraction`
  marker as a **tombstone**. Import dedup consults that tombstone alongside the surviving keys, so
  re-importing the sender's *original* segment does **not** resurrect a fact you locally retracted.
  The tombstone is rebuildable from the log (retraction markers are never purged), so it persists
  across a full replay.
- **Merge semantics — honest v1 boundary: this is signed additive replication, NOT a CRDT.**
  Imported foreign events are appended to the local log and replay in local `event_id` (arrival)
  order; the global replay order is never rewritten. **Non-conflicting facts converge** — teammates
  adding facts about different entities, or additive facts, reach the same union of knowledge after
  a full exchange, and same-named entities fold via entity resolution. But **concurrent edits to
  the SAME field of the SAME entity are NOT auto-reconciled**: the result is last-by-local-replay-
  order, so after a bidirectional exchange the two instances can hold **different** values for that
  one field. There is no principled conflict resolution, vector clock, or CRDT in v1 — do not rely
  on same-field concurrent edits converging.
