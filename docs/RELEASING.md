# Releasing CanonGraph — the release gate

CanonGraph is **free, open-source (MIT) macOS software**: a signed + notarized DMG downloaded from
the GitHub Releases, updated in place by the app itself from a GitHub Releases
feed. There is **no PyPI package** (the PyPI flow in [PUBLISHING.md](../PUBLISHING.md) is
discontinued and kept only as history).

Before anything is handed to a person, run **one command** on the release machine:

```bash
make release-gate                  # everything except the local model   (~40-60 min)
make release-gate ARGS="--llm"     # + the Qwen tier: llama-server, conductor, written answers
make release-gate-quick            # the fast subset, for iterating       (~10 min)
```

(or `python scripts/release_gate.py [flags]` with the dev venv's Python). It exits non-zero on any
failure and writes a report to `release-report/<timestamp>/`:

- `report.html` — open this: verdict, a stage table, every check, the failures first with their
  log tails, the screenshots from the app e2e runs, and the manual checklist with checkboxes;
- `report.md` — the same for a terminal or a PR description; `report.json` — machine-readable;
- `logs/` — one log per command, `screenshots/e2e*/` — the real-engine e2e screenshots.

`release-report/` is gitignored: reports name local paths.

## What it proves, stage by stage

| # | Stage | What must hold |
|---|---|---|
| 0 | **Preflight** | tools present; tree clean (warning); disk; every pinned model resolvable **offline** (GLiNER2 ONNX, bge-small, reranker, potion, the llama-server tarball's sha256, swiftc for cg-ocr); **versions agree** (pyproject, tauri.conf.json, Cargo.toml, app package.json, the CHANGELOG's top release); **nothing private in tracked files** — credentials, tracked `.env`, the owner's home path, e-mails, and a denylist built from the **names** of the memories under `~/.canongraph` (a memory named after a client) plus an optional `~/.config/canongraph/release-denylist.txt`. Matches are masked in the report; nothing is auto-fixed. |
| 1 | **Unit suites** | `pytest` (the whole suite), the app's vitest + `svelte-check`, the Rust shell's `cargo test` |
| 2 | **Eval gates** | `tests/eval/eval.py` (retrieval, resolution, **table QA** 1.000) and tokens-to-answer against `tests/eval/thresholds.py`; the autonomy eval (no model), the relation-filling eval replaying the **recorded** model scores, the coref rules — against floors, and compared with the committed `tests/eval/*_result.json` (a difference is a *drift warning*); and, where a sealed question set exists on the machine (`~/CanonGraph-sealed/current`, never in the repository), the **held-out replay** (`scripts/gate/heldout.py`): each sealed question through search on a clone of the real project, held against `baseline.json` beside the set — it prints rates and question ids only, never content; skipped loudly elsewhere |
| 3 | **Build + package** | `desktop/build.sh --no-install` in the gate's own scratch (`~/Library/Caches/CanonGraph/build-release-gate`, seeded by an APFS clone of the normal one; `--clean-build` for a from-nothing build); the bundle must be freshly built; size (warn > 1.6 GB); `codesign --verify --deep --strict`; no torch/transformers/kuzu inside; the ONNX models, potion, cg-ocr, llama-server + its dylibs present and runnable; Info.plist (identifier, version, minimum macOS vs what each binary actually needs, privacy usage strings); no build-machine home path baked in |
| 4 | **Frozen smoke + offline proof** | `desktop/smoke_frozen.py` on the BUILT engine — then the same smoke under `sandbox-exec` with all outbound networking denied (loopback allowed), after a positive control proving the sandbox blocks the internet |
| 5 | **Fresh-user journey** | the app e2e harness (`desktop/app/e2e/real.mjs`) against the frozen engine with the bundle's own models — **0 failed API responses, 0 problems** — plus `scripts/gate/journey.py`: the watcher's exact route sequence over a mixed corpus (md, text PDF, image-only scanned PDF → OCR, xlsx, csv) including unchanged / moved / copied / deleted files; **a no-model memory grows a graph** from the e2e corpus (≥ 25 entities, ≥ 5 relationships); tables with cell citations (and a refused write); schema rename + undo (ids survive, graph identical); a pack on + off; **activity undo equality** (graph after undo == graph before); spot-check answers and their effects; a context pack; **forget and redact leave no trace** in search, vectors, tables *and in the bytes of every file of the memory* |
| 6 | **Agent front door** | `uv tool install` of this tree into a temp tool dir; an MCP stdio client on the lean, slim and full surfaces (the registry's tool sets, none retired), ingest → search → describe → context_pack → propose; `CG_READ_ONLY=1` drops every write tool and refuses a write; `POST /api/v1/clients/connect` for Claude Desktop, Cursor, Codex and Claude Code in a throwaway HOME — each config parses, holds no secret, and its command is launched and answers MCP |
| 7 | **Clean machine** | `scripts/gate/clean_machine.py` (= `scripts/clean_machine_test.sh`): the BUILT app copied into a temp `Applications` inside a brand-new temp `HOME`, an environment built from nothing (`PATH=/usr/bin:/bin`, no `HF_HOME`, no uv/node/brew/canongraph), every product process under `sandbox-exec` denying the internet, exec of any Python/uv/node/brew and reads of the owner's HF cache and memories. The app binary installs its launchers; the engine starts as the app starts it; a first memory; the e2e corpus + a scanned PDF (OCR, ≥ 15 entities found, search, cited answers); **Claude Desktop connected** and the command in *its* config driven over stdio MCP (the seven tools, search, a document added through `manage`) **while the app's engine holds the same memory** (each sees the other's writes); the Claude Code integration installed and its SessionStart hook run; everything removed; the owner's own launcher record, client configs and skills unchanged |
| 8 | **Upgrade path** | memories written by the **real earlier code** — `4bb996f` (schema v14, Kùzu era) and `ec86559` (v18, 2.0) via `git archive` — open under the current engine, migrate, keep every document/entity/edge, answer a fixed query set correctly and leave `graph.kuzu` untouched. `--owner-copies` also opens copies of `~/.canongraph/*` made with the SQLite backup API (counts only in the report) |
| 9 | **Performance** | cold start, ingest (returned / graph-ready), search p50/p95 over 50 queries, RSS — budgets in `scripts/gate/perf.py`; fails only on a gross regression |
| 10 | **End-to-end acceptance** | `scripts/e2e_acceptance.py --fast` (via `scripts/gate/acceptance.py`) on the built engine: the fictional data room (`scripts/eval/acceptance_room.py` — the sheets_eval room plus prose, board-pack PDFs, a "- Copy", a v2, a damaged .docx and an unsupported file) imported through the import queue → extraction settled (batch-end passes) → the stand-in reviewer over MCP → Needs you / conflict questions → the Q&A set through the MCP tools (right value AND right citation) → graph health → DB size per MB of input → import-queue rows and failures → route latency during the import and decision latency → a re-import of the unchanged folder → the engine's health monitor. Each row of the plan's scorecard is a check (PASS/WARN/FAIL; MANUAL rows skip); `acceptance/scorecard.md` in the report. Skipped by `--quick`. The full mode (fictional + wow, optional `--folder` copy) is run nightly or by hand; baseline in [docs/cg2/ACCEPTANCE_BASELINE.md](cg2/ACCEPTANCE_BASELINE.md) |
| 11 | **Dependency audit** (`scripts/gate/audit.py`; network, skipped under `--ci`) | `pip-audit` on the hashed `requirements-engine.lock` (what the app ships) and `requirements-lock.txt` (CI), `cargo audit` on `desktop/src-tauri/Cargo.lock`, `npm audit --omit=dev` in `desktop/app`. **High/Critical fail; lower severities warn.** pip-audit rates nothing, so a Python advisory counts as High until fixed or rated in `scripts/gate/audit-allowlist.json` (each entry needs a reason and an expiry date ≤ 180 days out; an expired or reason-less entry fails). A missing tool **fails** the stage — it never passes unaudited. See *Dependency locks* below |
| 12 | **Local model** (`--llm`) | the e2e with `CG_E2E_LLM=1`; answer latency and every written sentence cited; the conductor's fill and a schema-design job. llama-server is always stopped |
| 13 | **Manual checklist** | the native window, drag-and-drop, the folder picker, TCC prompts, Reveal in Finder, menus/quit, the in-app model download, **the DMG in light + dark mode, an update install + restart, Claude Desktop / Claude Code connected for real** — in the report |

## Flags

`--quick` (pytest subset, no build — reuses the existing bundle, says so —, no offline rerun, no
UI e2e, v18 only, no perf) · `--llm` · `--skip-<stage>` / `--only a,b` · `--clean-build` ·
`--engine source` (stages 4-9 against the source tree instead of the frozen build) ·
`--owner-copies` · `--repeat N` (run the Python suite N times; a test that fails in some runs and
passes in others is named as FLAKY) · `--out DIR` · `--python PY` (default: `$CG_GATE_PYTHON`, this tree's `.venv`,
or the main checkout's `.venv` when run from a git worktree).

## Guarantees the gate keeps

- **The owner's machine is not touched.** Every engine runs in a throwaway `HOME` +
  `CANONGRAPH_HOME`; the CLI is installed into a temp uv tool dir; the build never installs to
  `~/Applications`. The last "hygiene" stage **checks** that `~/Applications`, `/Applications`, the
  `~/.local` uv tool + bin and the entries of `~/.canongraph` are unchanged, and that no gate
  process is left running.
- **Nothing is left running.** Every child runs in its own process group, reaped after each stage
  and on exit/SIGTERM — including an engine or llama-server a harness spawned and then died
  without stopping. The Mac is kept awake with `caffeinate -w` for exactly the gate's lifetime.
- **Real failures are reported, not hidden.** A product problem fails its check with the log tail
  attached; the gate never retries a failing check into a pass.

## CI

`.github/workflows/release-gate.yml` runs the CI-able subset on macOS (no model weights, no build):
stages 0-2 and 6-7 against the source engine, on `v*` tags and manual dispatch, and uploads the
report as an artifact. It is a floor, not a substitute: the frozen build, the offline proof, the
app e2e and the local model only run on the release machine.

## The engine is shipped as ordinary Python

The engine is frozen with PyInstaller and ships as Python bytecode, with the package's `.py` files
alongside, exactly as the source in this repository. The source is public, so nothing is compiled
or obscured to hide it, and `desktop/build.sh` has no code-protection step. (Until December 2026 an
optional Nuitka step compiled the package to one native module; it was removed when the project
became MIT-licensed.)

The gate's package stage still checks what a bundle must not contain: no build-machine home path
baked in, no torch/transformers, no source maps in `desktop/app/dist`.

## Signing and notarization

`desktop/build.sh` signs the bundle **inside-out** after `cargo tauri build`: every nested Mach-O
under `Contents/Resources` (the frozen engine and its ~230 libraries, `cg-ocr`, `llama-server` and
its dylibs), deepest paths first, then the `.app` itself, then `codesign --verify --deep --strict`.
Nothing touches the bundle after that (the `~/Applications` install copies bytes and *verifies*).

| Env | Effect |
|---|---|
| *(unset)* | ad-hoc signature (`-`) — a local build; Gatekeeper blocks a downloaded copy |
| `CG_SIGN_IDENTITY="Developer ID Application: … (TEAMID)"` | that identity + `--options runtime` (hardened runtime) + a secure timestamp + `desktop/src-tauri/entitlements.plist` on the executables |
| `CG_NOTARY_PROFILE=<profile>` | after signing: `ditto` a zip, `xcrun notarytool submit --keychain-profile <profile> --wait`, `xcrun stapler staple`, `spctl --assess` |

One-time setup for notarization: `xcrun notarytool store-credentials <profile> --apple-id … --team-id …`
(an app-specific password or an App Store Connect API key). Then:

```bash
CG_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" CG_NOTARY_PROFILE=canongraph \
  ./desktop/build.sh --no-install --dmg
```

With `--dmg` the same identity then signs the disk image, `notarytool` notarizes it and `stapler`
staples it (the app inside was notarized and stapled first), and `hdiutil verify` runs on every
build, signed or not.

**Entitlements are empty on purpose.** Measured with the hardened runtime on (ad-hoc, plus
`disable-library-validation` only because an ad-hoc signature has no Team ID): the frozen engine
passed `smoke_frozen.py` (GLiNER2 + the reranker on onnxruntime, OCR through cg-ocr) and
llama-server generated on Metal. Nothing uses JIT, unsigned executable memory or `DYLD_`
variables; with a Developer ID every library is signed by the same team, so library validation
holds. If a future dependency needs an exception, add it to `entitlements.plist` with the
measurement that proved it necessary.

**Minimum macOS is 13.3** (`tauri.conf.json` → `bundle.macOS.minimumSystemVersion`): the bundled
llama-server is built for 13.3, and the gate fails if any binary needs more than the plist
promises. The build is arm64-only, and every Apple Silicon Mac runs 13.3 or later.

## Distribution

### The disk image — `desktop/build.sh --dmg`

`CanonGraph-<version>-arm64.dmg` in `desktop/src-tauri/target/release/bundle/dmg/`: the signed app,
an `Applications` link, a background in the app's design language (`desktop/dmg/background.html`
→ `background.tiff`, 1x + 2x; re-render with `cd desktop/app && node ../dmg/render_background.mjs`)
and the icon layout (`desktop/dmg/dmg_settings.py`). Built with **dmgbuild** (installed into the
build venv on first use), which writes the Finder layout directly — no AppleScript driving
Finder, so it works headless. Tauri's own DMG bundler is no longer used. `CG_BUNDLE_DMG=1` is an
alias for `--dmg`.

### Cutting a release — `scripts/make_release.py`

```bash
CG_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" CG_NOTARY_PROFILE=canongraph \
CG_RELEASES_REPO=<owner>/<releases-repo> python scripts/make_release.py
```

runs `build.sh --no-install --dmg` (pass `--skip-build` to package what is already built) and
writes `dist-release/<version>/` (gitignored):

| File | What |
|---|---|
| `CanonGraph-<v>-arm64.dmg` | the website download |
| `CanonGraph_<v>_aarch64.app.tar.gz` (+ `.sig`) | the updater's archive of the signed, stapled `.app`, and its minisign signature |
| `latest.json` | the update feed: version, notes (from the CHANGELOG), date, `darwin-aarch64` url + signature |
| `SHA256SUMS.txt` | checksums of all of the above |

The signature is **verified against the public key in `tauri.conf.json`** before `latest.json` is
written. Then, by hand: create a GitHub Release tagged `v<version>` in the public
repository, attach every file, and mark it **latest**. The script never creates or uploads a
release.

### The public repository and the update feed

The app checks `https://github.com/<owner>/<repo>/releases/latest/download/latest.json`.
`<owner>/<repo>` is compiled in: `CG_RELEASES_REPO=<owner>/<repo>` when building (make_release.py
passes it through), or a whole URL with `CG_UPDATE_FEED_URL`. The default is
`jvattimo1/canongraph` (in `desktop/src-tauri/src/updater.rs` and `plugins.updater.endpoints` in
`tauri.conf.json`); a fork sets its own. Never change it
afterwards without shipping a build that knows the new one first. The repository is PUBLIC; the app
only reads its Releases (their assets).

The app checks 8 s after launch (a pill appears only when an update exists: *Update available →
Install and restart*) and on demand in **Settings → Advanced → Updates**. Install = download,
**minisign verification** against `plugins.updater.pubkey`, replace the bundle in place, stop the
engine and llama-server, restart. The updater plugin's own IPC commands are not granted to the
webview (`acl::the_webview_may_not_drive_the_updater`).

Known limit: `cargo tauri signer sign` does not record the version in the signature's trusted
comment, so `requireSignedVersion` stays off — a tampered *feed* could offer an older, genuinely
signed release as "newer" (a downgrade), never a foreign binary. The feed is served over TLS by
GitHub; revisit when the signer records versions.

### Updater key custody

- **Private key:** `~/.config/canongraph/updater/canongraph-updater.key` (0600), generated on the
  release machine with `cargo tauri signer generate`; its **password** in
  `~/.config/canongraph/updater/password` (0600). Neither is ever in the repository.
- **Back both up now**, separately (e.g. a password manager entry holding the password, and an
  encrypted backup of the key file). **If either is lost, no installed copy of CanonGraph can ever
  be updated again** — every user would have to download a new DMG by hand from the website.
- `make_release.py` reads `TAURI_SIGNING_PRIVATE_KEY_PATH` / `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`
  when set (e.g. from a keychain or CI secret), else the two files above.
- **Public key:** `plugins.updater.pubkey` in `desktop/src-tauri/tauri.conf.json` (also
  `~/.config/canongraph/updater/canongraph-updater.key.pub`). Rotating it means shipping one build
  signed with the OLD key that carries the NEW public key.
- `desktop/src-tauri/tests/fixtures/updater/` holds a throwaway TEST keypair's public key and a
  signed payload for the Rust tests — not the release key.

### Testing an update end to end (manual)

The Rust tests prove detection and verification against a local feed
(`updater::tests` — newer release detected and verified, tampered archive refused, same/older
ignored). The install + restart is the owner's check:

Release builds accept **https feeds only** (`dangerousInsecureTransportProtocol` is false in
`tauri.conf.json` — the gate's package stage checks it — and `updater.rs` refuses plain http
outside debug/test builds), so the manual test uses a public **staging** releases repository:

1. Build and install version N (e.g. the current tree) into `/Applications`.
2. Bump the version to N+1 in the five places the preflight checks, build, and
   `python scripts/make_release.py --skip-build --repo <owner>/<releases-staging>`.
3. Create a Release `v<N+1>` in `<owner>/<releases-staging>`, attach `dist-release/<N+1>/*`, mark
   it latest.
4. Launch N with the feed override (https only in a release build):
   `CG_UPDATE_FEED=https://github.com/<owner>/<releases-staging>/releases/latest/download/latest.json /Applications/CanonGraph.app/Contents/MacOS/canongraph-desktop`
5. The pill appears → **Install and restart** → the app returns as N+1 with the same memory.
   Revert the version bump afterwards.

### Connecting AI clients without a developer install

Every launch, the app writes three small scripts into
`~/Library/Application Support/CanonGraph/` (`desktop/src-tauri/src/launcher.rs`):
`bin/canongraph-mcp` (stdio MCP: `cg-sidecar mcp`), `bin/canongraph` (the CLI: `cg-sidecar cli`)
and `hookbin/python3` (the bundled interpreter, for the Claude Code hooks' JSON snippets — a Mac
with only the app has no python3), plus `app-path`, where the app lives. The scripts exec the
engine inside whichever copy of the app exists — the recorded path, else Spotlight by bundle id,
else `/Applications`, `~/Applications` — so moving or updating the app never breaks a client.
`canongraph-desktop --install-mcp-launcher` does the same install without a window.

**Connect** (Settings → AI, `POST /api/v1/clients/connect`) writes the launcher into
Claude Desktop's, Cursor's and Codex's config; an installed `canongraph` CLI is only a fallback
for a machine where the app never ran. For **Claude Code** it installs the whole integration
(`canongraph/claude_code_integration.py`): the skills as `~/.claude/skills/canongraph-*`, the
hooks in `~/.claude/settings.json` (running the app's launchers), the server in `~/.claude.json` —
previewed before anything is written, idempotent, and removed cleanly by *Remove from Claude Code*.
The app's engine and a client's engine may hold the same memory at once (SQLite, WAL, one
writer at a time) — the clean-machine stage proves it.

### The clean-machine test, and the definitive one

`scripts/clean_machine_test.sh [CanonGraph.app] [--keep]` (and the gate's `clean-machine` stage)
is as close to a fresh Mac as one user account allows — see stage 7 above. It cannot prove three
things: a different macOS user (other TCC state, no Xcode tools ever installed), Gatekeeper on a
quarantined download, and a first launch through Finder. The owner runs the **definitive** test
before each public release, on either:

- **a second macOS user account** (System Settings → Users & Groups → Add User; a Standard user):
  log in, download the DMG from the release page in Safari, open it, drag to Applications,
  launch from Finder, walk the manual checklist's *Install + launch* and *Distribution* sections,
  connect Claude Desktop if installed; then delete that macOS user; or
- **a VM** with macOS 13.3 or later on Apple Silicon: [`tart`](https://tart.run)
  (`brew install cirruslabs/cli/tart`, `tart clone ghcr.io/cirruslabs/macos-sonoma-vanilla:latest
  cg-test && tart run cg-test`) or UTM with a macOS IPSW. The vanilla image has no Xcode tools,
  no Python and no Homebrew — the real first-run machine. Copy the DMG in (tart: `--dir`), and run
  the same walk. Delete the VM afterwards.

## After a green gate

1. Walk the manual checklist in `report.html`.
2. `python scripts/make_release.py` with the Developer ID and notary profile (the gate reports an
   ad-hoc signature as a warning), upload `dist-release/<version>/*` to the release, mark it latest.


## Dependency locks (what ships is what was tested and audited)

`desktop/build.sh` installs the engine venv **from a hashed lock**, never from `pyproject.toml`'s
ranges: `uv pip sync --require-hashes requirements-engine.lock`, then the repo itself with
`--no-deps`. A file whose sha256 is not in the lock is refused. `cargo tauri build` runs with
`-- --locked` (and the gate's / CI's `cargo test` with `--locked`), so `Cargo.lock` must be current.

| File | What | Used by |
|---|---|---|
| `requirements-engine.lock` | the runtime extras (`onnx,pdf,docs,calls`) + PyInstaller; universal, Python 3.13, hashed | `desktop/build.sh` (the shipped engine) |
| `requirements-lock.txt` | the same versions + the `dev` extra, hashed; **constrained by the engine lock** so CI tests what ships | CI, the Linux release-gate job |
| `requirements-dmg.lock` | dmgbuild | `build.sh --dmg` |

Inputs: `pyproject.toml` plus `requirements-platform.in` (a requirement uv's universal resolve
drops), `requirements-build.in`, `requirements-dmg.in`.

**Refresh** after changing dependencies in `pyproject.toml` or any `requirements-*.in`:

```bash
scripts/refresh_locks.sh                    # keeps current versions, adds/removes what changed
UPGRADE_PKG=pypdf scripts/refresh_locks.sh  # move one package (e.g. to fix an audit finding)
UPGRADE=1 scripts/refresh_locks.sh          # move everything — then run the full gate
```

Commit the three lock files together. `build.sh` re-syncs when `pyproject.toml` or the lock changes.
There is deliberately no switch to install unlocked ranges.
