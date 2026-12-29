#!/usr/bin/env bash
# Incremental desktop build.
#
# WHY THIS EXISTS. A full rebuild moved ~6 GB for a one-line change and took 15-20 minutes:
# PyInstaller re-collected everything, the 1.7 GB engine was deleted and re-copied, Tauri copied it
# again into the bundle, `ditto` copied the 2.9 GB result to ~/Applications, and `codesign --deep`
# walked every file. Of that engine, 1.4 GB is torch (473 MB) and model weights (952 MB) — bytes
# that DO NOT CHANGE between builds and were being moved every time anyway.
#
# ⚠️ THE RULE THIS SCRIPT MUST NEVER BREAK: a skipped step is announced, loudly, every time. This
# project has already shipped a stale sidecar once — a frozen binary from a previous day carrying
# the pre-fix engine, which made a whole session's testing meaningless. A build that is quietly
# incomplete is worse than a slow one, so every skip prints WHY it was safe to skip.
#
#   ./desktop/build.sh              incremental — rebuild only what changed
#   ./desktop/build.sh --full       force everything, ignore all fingerprints
#   ./desktop/build.sh --no-install build but do not touch ~/Applications
#   ./desktop/build.sh --dmg        also build the installer disk image (CanonGraph-<v>-arm64.dmg)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# NOT under /private/tmp: macOS reaps it, and a half-deleted venv once resolved `python -m pip` to
# the SYSTEM pip (see _venv_ok). A user cache dir survives reboots and is still disposable.
SCRATCH="${CG_BUILD_SCRATCH:-$HOME/Library/Caches/CanonGraph/build}"
VENV="$SCRATCH/buildvenv"
DIST="$SCRATCH/distdir"
WORK="$SCRATCH/builddir"
STAMPS="$SCRATCH/stamps"
ENGINE="$REPO/desktop/src-tauri/engine"
BUNDLE="$REPO/desktop/src-tauri/target/release/bundle/macos/CanonGraph.app"
DEST="$HOME/Applications/CanonGraph.app"

FULL=0; INSTALL=1; DMG="${CG_BUNDLE_DMG:-0}"
for a in "$@"; do
  case "$a" in
    --full) FULL=1 ;;
    --no-install) INSTALL=0 ;;
    --dmg) DMG=1 ;;
  esac
done
mkdir -p "$STAMPS"
# Signing mode (developer_id | local | adhoc), chosen once, here: see desktop/sign_mode.sh.
ENTITLEMENTS="$REPO/desktop/src-tauri/entitlements.plist"
. "$REPO/desktop/sign_mode.sh"
cg_choose_signing || exit 1

# Fingerprint by CONTENT, not mtime. `git checkout` and `cp` both rewrite mtimes without changing
# bytes, and a build keyed on mtime would rebuild constantly while still being able to miss a real
# edit that preserved a timestamp.
fingerprint() {
  find $1 -type f \( -name '*.py' -o -name '*.yaml' -o -name '*.spec' -o -name '*.md' -o -name '*.sh' -o -name '*.json' \) 2>/dev/null \
    | sort | xargs shasum 2>/dev/null | shasum | cut -d' ' -f1
}
changed() {  # changed <name> <value> -> 0 if different from the stored stamp
  local f="$STAMPS/$1"
  [ "$FULL" = "1" ] && return 0
  [ -f "$f" ] || return 0
  [ "$(cat "$f")" != "$2" ]
}
stamp() { printf '%s' "$2" > "$STAMPS/$1"; }

t0=$(date +%s)
say() { printf '  %s\n' "$1"; }
# Each step reports its own wall clock. Without this the total is a single number that says nothing
# about WHICH stage to attack next — the first pass at this cut 489s to 123s and then left me
# guessing where the remaining time went, which is how you end up optimising the 14-second stage.
_tstep=$t0; _prev=""
step() {
  if [ -n "$_prev" ]; then printf '  └ %ss\n' "$(( $(date +%s) - _tstep ))"; fi
  _tstep=$(date +%s); _prev="$1"; printf '\n▸ %s\n' "$1"
}
# Run a noisy tool with its full output in a log, show only the lines that matter, and FAIL LOUDLY
# when it fails. The previous `tool | grep … || true` form swallowed the exit status — a cargo or
# PyInstaller failure let the script carry on and report "done" over a stale artifact.
LOGS="$SCRATCH/logs"; mkdir -p "$LOGS"
quiet() {  # quiet <name> <grep-pattern> <cmd...>
  local name="$1" pat="$2"; shift 2
  local log="$LOGS/$name.log"
  if ! "$@" > "$log" 2>&1; then
    echo "  ✗ $name failed — last lines of $log:"; tail -40 "$log" | sed 's/^/    /'; exit 1
  fi
  grep -E "$pat" "$log" | sed 's/^/  /' || true
}
last_step_time() { if [ -n "$_prev" ]; then printf '  └ %ss\n' "$(( $(date +%s) - _tstep ))"; fi; }

# The UI (desktop/app) is NOT fingerprinted, and that is deliberate. Its vite build (step below) takes
# seconds, so the only thing a UI stamp could buy is skipping a step that is already cheap — while
# adding a way for a real UI edit to be silently skipped. Cheap steps stay unconditional.
# skills/ + hooks/ ship INSIDE the engine (the Claude Code integration, cg-sidecar.spec) — a
# changed SKILL.md or hook must re-freeze it, hence *.md / *.sh / *.json in the fingerprint.
PY_FP="$(fingerprint "$REPO/canongraph $REPO/desktop/sidecar.py $REPO/desktop/cg-sidecar.spec $REPO/topologies $REPO/skills $REPO/hooks")"

# ── 1. the frozen engine ──────────────────────────────────────────────────────────────────────
step "build venv"
# ⚠️ THE BUILD VENV LIVES IN /private/tmp AND macOS DELETES IT. Found the hard way: a build failed
# with a bare `.../buildvenv/bin/pip: No such file or directory` and no explanation. Worse, the venv
# was HALF gone — `python` survived while every site-package did not — so `python -m pip` silently
# resolved to the SYSTEM pip, and installing through it would have written the whole sidecar
# dependency tree into the user's global environment.
#
# So the venv is verified by IMPORTING what the build actually needs, not by testing for a file.
# A directory that exists proves nothing here.
_venv_ok() {
  [ -x "$VENV/bin/python" ] || return 1
  # The spotter runs on onnxruntime (canongraph/gliner_onnx.py); torch is EXCLUDED from the
  # bundle, so the build venv does not need it either. Verified by import, not by file existence.
  "$VENV/bin/python" - <<'PY' >/dev/null 2>&1
import PyInstaller, onnxruntime, tokenizers, sqlite_vec, model2vec
PY
}

if ! _venv_ok; then
  say "build venv missing or incomplete — recreating (this is the slow path, ~5-10 min)"
  rm -rf "$VENV"
  uv venv --python 3.13 "$VENV" >/dev/null
  # `uv pip install` targeting the venv explicitly. Never a bare `pip`: see above.
  # FROM THE HASHED LOCK, never from pyproject.toml's ranges: what ships must be the exact set
  # that was audited (release gate stage "audit") and tested. `sync` makes the venv EXACTLY the
  # lock (it also removes strays) and refuses any file whose sha256 is not listed. The repo itself
  # goes in afterwards with --no-deps. Refresh the lock with scripts/refresh_locks.sh.
  VIRTUAL_ENV="$VENV" uv pip sync -q --require-hashes "$REPO/requirements-engine.lock" >/dev/null \
    && VIRTUAL_ENV="$VENV" uv pip install -q --no-deps "$REPO" >/dev/null \
    || { echo "  ✗ could not install the build venv from requirements-engine.lock"; exit 1; }
  _venv_ok || { echo "  ✗ venv rebuild did not produce a usable environment"; exit 1; }
  say "venv rebuilt"
  # A fresh venv means the previous fingerprint describes an environment that no longer exists.
  rm -f "$STAMPS/engine"
fi

# DEPENDENCIES FOLLOW pyproject.toml. The venv used to be populated ONCE, when it was created, and
# never again: step 1 below reinstalls canongraph with `--no-deps`. So a dependency added to an
# extra after the venv existed never reached the frozen app — measured in 2.1: `pypdfium2` (the
# Phase 3b PDF reader) was absent from the build venv, and the shipped engine had silently read
# every PDF with the pypdf fallback ever since. Re-sync whenever pyproject.toml OR the lock changes.
#
# THE LOCK IS THE SOURCE OF WHAT SHIPS (2026-11: this step used to install pyproject's version
# RANGES, so the shipped engine drifted from what CI tested and nothing was hash-checked). A
# pyproject.toml change that the lock does not reflect fails here, loudly, instead of shipping
# whatever the resolver picked that day: run scripts/refresh_locks.sh and commit the result.
DEPS_FP="$( { shasum "$REPO/pyproject.toml" "$REPO/requirements-engine.lock" "$REPO/requirements-build.in" "$REPO/requirements-platform.in"; } | shasum | cut -d' ' -f1)"
if changed deps "$DEPS_FP"; then
  VIRTUAL_ENV="$VENV" uv pip sync -q --require-hashes "$REPO/requirements-engine.lock" >/dev/null \
    && VIRTUAL_ENV="$VENV" uv pip install -q --no-deps "$REPO" >/dev/null \
    || { echo "  ✗ could not sync the build venv to requirements-engine.lock"; exit 1; }
  VIRTUAL_ENV="$VENV" uv pip check >/dev/null 2>&1 \
    || { echo "  ✗ the locked set is inconsistent (uv pip check) — refresh it: scripts/refresh_locks.sh"; exit 1; }
  stamp deps "$DEPS_FP"
  rm -f "$STAMPS/engine"     # new dependencies => the engine must be re-frozen with them
  say "dependencies synced to requirements-engine.lock (hash-checked)"
else
  say "dependency sync SKIPPED — pyproject.toml and the lock unchanged since the last sync"
fi

ENGINE_FP="$PY_FP"

step "engine (PyInstaller)"
if changed engine "$ENGINE_FP"; then
  # ⚠️ A DELETED MODULE MUST NOT SHIP. setuptools stages the package in "$REPO/build/lib" and
  # never removes a file from it: a module deleted from the source stayed there, went into the
  # wheel, into this venv and into the frozen engine (found 2026-11-12: store.py, walkthrough.py
  # and the browser wizard were in the installed app the day after they were deleted). The
  # staging directory is disposable, so it goes before every install, and the check below fails
  # the build if the installed package holds a module the source does not.
  rm -rf "$REPO/build/lib" "$REPO"/build/bdist.* 2>/dev/null || true
  VIRTUAL_ENV="$VENV" uv pip install -q --reinstall --no-deps "$REPO" >/dev/null
  STALE="$("$VENV/bin/python" - "$REPO/canongraph" <<'PY'
import os, sys, canongraph
src, inst = sys.argv[1], os.path.dirname(canongraph.__file__)
def mods(root):
    out = set()
    for d, _dirs, files in os.walk(root):
        if "__pycache__" in d:
            continue
        for f in files:
            if f.endswith(".py"):
                out.add(os.path.relpath(os.path.join(d, f), root))
    return out
print(" ".join(sorted(mods(inst) - mods(src))))
PY
)"
  if [ -n "$STALE" ]; then
    echo "  ✗ the installed engine holds modules the source no longer has: $STALE"; exit 1
  fi
  # ⚠️ NO --clean. It wipes a 247 MB analysis cache, forcing PyInstaller to re-walk every import in
  # torch and transformers from scratch. The cache is keyed on module content, so reusing it is
  # safe; --clean is for when you suspect the cache ITSELF is corrupt, which is a debugging step
  # and not a build step.
  quiet pyinstaller "Build complete" \
    bash -c 'cd "$1/desktop" && "$2/bin/python" -m PyInstaller --noconfirm --distpath "$3" --workpath "$4" cg-sidecar.spec' \
    _ "$REPO" "$VENV" "$DIST" "$WORK"
  stamp engine "$ENGINE_FP"
else
  say "SKIPPED — no .py, .yaml or .spec content changed since the last build."
fi
# ── 1a. the OCR helper (desktop/ocr/cg-ocr.swift, 2.1) ───────────────────────────────────────
# A tiny Swift binary around Apple Vision that the engine shells out to for scans and photos
# (canongraph/extract/ocr.py). Staged INSIDE the frozen engine's directory, next to cg-sidecar,
# because that is where the frozen engine looks (`dirname(sys.executable)/cg-ocr`) — so the smoke
# below tests exactly the layout that ships. PyInstaller rewrites $DIST/cg-sidecar on every engine
# build, so the copy is unconditional; the COMPILE is cached by the Swift source's hash.
step "OCR helper (swiftc → cg-sidecar/cg-ocr)"
if [ "$(uname -s)" != "Darwin" ]; then
  say "SKIPPED — Apple Vision is macOS-only; scans will report ocr_unavailable in this build"
elif ! command -v swiftc >/dev/null 2>&1; then
  echo "  ✗ swiftc not found — install the Xcode command line tools (xcode-select --install)"; exit 1
else
  OCR_SRC="$REPO/desktop/ocr/cg-ocr.swift"
  OCR_FP="$(shasum -a 256 "$OCR_SRC" | cut -d' ' -f1)"
  OCR_BIN="$SCRATCH/ocr/$OCR_FP/cg-ocr"
  if [ ! -x "$OCR_BIN" ] || [ "$FULL" = "1" ]; then
    mkdir -p "$(dirname "$OCR_BIN")"
    # Deployment target pinned LOW on purpose: built on a new macOS, swiftc otherwise stamps the
    # binary with the BUILD machine's version and it refuses to launch on anything older.
    swiftc -O -target "$(uname -m)-apple-macos12.0" -o "$OCR_BIN.tmp" "$OCR_SRC" \
      || { echo "  ✗ cg-ocr did not compile"; exit 1; }
    mv "$OCR_BIN.tmp" "$OCR_BIN"
    say "compiled ($(du -h "$OCR_BIN" | cut -f1), links only system frameworks)"
  else
    say "cached cg-ocr for this source hash — not recompiled"
  fi
  "$OCR_BIN" --version | grep -q '"ok":true' || { echo "  ✗ the compiled cg-ocr does not run"; exit 1; }
  cp "$OCR_BIN" "$DIST/cg-sidecar/cg-ocr" && chmod +x "$DIST/cg-sidecar/cg-ocr"
  say "staged → \$DIST/cg-sidecar/cg-ocr"
fi

# ── 1a'- the sample project (sampleroom/bundle.py, cg249) ────────────────────────────────────
# The invented data room and the answers a perfect reader gives for it, staged INSIDE the frozen engine's
# directory next to cg-sidecar (the engine looks for `dirname(sys.executable)/sample-project`, canongraph/
# sample.py). Generated, not committed; deterministic; under 2 MB; nothing of the evaluation's key but the
# answers. Runnable alone:  PYTHONPATH=. python -m sampleroom.bundle --out <dir>
# Unconditional like the OCR copy: PyInstaller rewrites $DIST/cg-sidecar on every engine build, and the step
# takes seconds. No model is called and nothing is installed.
step "sample project (sampleroom.bundle → cg-sidecar/sample-project)"
( cd "$REPO" && PYTHONPATH="$REPO" "$VENV/bin/python" -m sampleroom.bundle --out "$DIST/cg-sidecar" 2>&1 | grep -v "Fetching" | sed 's/^/  /'; exit "${PIPESTATUS[0]}" ) \
  || { echo "  ✗ the sample project bundle could not be built"; exit 1; }
[ -f "$DIST/cg-sidecar/sample-project/answers.json" ] || { echo "  ✗ the sample project is missing from the engine"; exit 1; }

# ── 1a'. no build-machine paths in the engine ───────────────────────────────────────────────
# `uv pip install "$REPO"` records the checkout's absolute path in the installed package's PEP 610
# `direct_url.json`, and PyInstaller bundles the dist-info — so the shipped app carried the build
# machine's home path. Nothing reads it at runtime (importlib.metadata only needs METADATA).
find "$DIST/cg-sidecar" -path '*.dist-info/direct_url.json' -delete
"$VENV/bin/python" "$REPO/desktop/scrub_paths.py" "$DIST/cg-sidecar/_internal/hf" || { echo "  ✗ could not drop the build paths from the models"; exit 1; }

# ── 1b. prove the FROZEN engine works ─────────────────────────────────────────────────────────
# Runs every build, including when step 1 was skipped: a stale binary is exactly what it catches.
step "frozen smoke (extraction + rerank + OCR, offline)"
if [ "${CG_SKIP_SMOKE:-0}" = "1" ]; then
  say "SKIPPED — CG_SKIP_SMOKE=1. The engine below is UNVERIFIED."
else
  "$VENV/bin/python" "$REPO/desktop/smoke_frozen.py" "$DIST/cg-sidecar/cg-sidecar" \
    || { echo "  ✗ refusing to stage an engine that fails its smoke test"; exit 1; }
fi

# ── 2. stage it as a Tauri resource ───────────────────────────────────────────────────────────
step "stage engine → src-tauri/engine"
# rsync, not rm -rf + cp. 1.4 GB of this tree is torch and model weights that never change; deleting
# and re-copying them every build was most of the wall clock. --delete keeps the tree exact, so this
# is not "copy less and hope" — the result is byte-identical to a fresh copy.
rsync -a --delete "$DIST/cg-sidecar/" "$ENGINE/"
chmod +x "$ENGINE/cg-sidecar"
say "$(du -sh "$ENGINE" | cut -f1) staged"

# ── 2a. the local-model runtime (llama.cpp llama-server, Phase 5) ────────────────────────────
step "stage llama-server → src-tauri/llama"
# PINNED: the llama.cpp release that the stable v0.5.0 tag points at (its `nightly-tag.txt` says
# b11146). The tarball's sha256 is the one GitHub's release API reports for the asset; a download
# that does not hash to it is refused, never staged. Bump all three lines together, deliberately.
LLAMA_TAG="b11146"
LLAMA_ASSET="llama-${LLAMA_TAG}-bin-macos-arm64.tar.gz"
LLAMA_SHA256="1ad3f9eff80edb9dbef4259ad564d1720612ef7eea48fa4afed0e54f5f3d5711"
LLAMA_CACHE="$HOME/Library/Caches/CanonGraph/llama"
LLAMA_STAGE="$REPO/desktop/src-tauri/llama"
mkdir -p "$LLAMA_CACHE"
if [ "$(uname -sm)" != "Darwin arm64" ]; then
  # The pin is the macOS arm64 build. Anywhere else, stage an EMPTY resource dir so the bundler is
  # satisfied, and say so: the app then reports "runtime missing" instead of running a wrong binary.
  mkdir -p "$LLAMA_STAGE"
  say "SKIPPED — no pinned llama-server for $(uname -sm); the local model will report itself missing"
else
  if [ ! -f "$LLAMA_CACHE/$LLAMA_ASSET" ] || \
     [ "$(shasum -a 256 "$LLAMA_CACHE/$LLAMA_ASSET" | cut -d' ' -f1)" != "$LLAMA_SHA256" ]; then
    curl -fL --retry 3 -o "$LLAMA_CACHE/$LLAMA_ASSET.part" \
      "https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA_TAG/$LLAMA_ASSET"
    got="$(shasum -a 256 "$LLAMA_CACHE/$LLAMA_ASSET.part" | cut -d' ' -f1)"
    if [ "$got" != "$LLAMA_SHA256" ]; then
      rm -f "$LLAMA_CACHE/$LLAMA_ASSET.part"
      echo "  ✗ $LLAMA_ASSET hashed to $got, expected $LLAMA_SHA256 — refusing to stage it"; exit 1
    fi
    mv "$LLAMA_CACHE/$LLAMA_ASSET.part" "$LLAMA_CACHE/$LLAMA_ASSET"
  else
    say "cached $LLAMA_ASSET verified (sha256 matches the pin) — not re-downloaded"
  fi
  rm -rf "$LLAMA_CACHE/extract" && mkdir -p "$LLAMA_CACHE/extract"
  tar xzf "$LLAMA_CACHE/$LLAMA_ASSET" -C "$LLAMA_CACHE/extract"
  src="$LLAMA_CACHE/extract/llama-$LLAMA_TAG"
  # ONLY llama-server and the dylibs it links, copied DEREFERENCED (-L) under the exact `.0` names
  # its load commands ask for (@rpath/libX.0.dylib, rpath = @loader_path). The tarball ships them
  # as symlink chains; Tauri's bundler dereferences symlinks anyway (see step 3's note), so staging
  # real files here makes what we test identical to what ships. Metal kernels are embedded in
  # libggml-metal — there is no separate .metallib to forget.
  rm -rf "$LLAMA_STAGE" && mkdir -p "$LLAMA_STAGE"
  cp -L "$src/llama-server" "$src/LICENSE" "$LLAMA_STAGE/"
  for lib in $(otool -L "$src/llama-server" | awk '/@rpath\//{sub("@rpath/","",$1); print $1}'); do
    cp -L "$src/$lib" "$LLAMA_STAGE/$lib"
  done
  # Prove it links and runs before it is bundled — a missing dylib is otherwise a silent "runtime
  # missing" at the user's first click, the same works-from-source/fails-frozen class HANDOFF lists.
  "$LLAMA_STAGE/llama-server" --version 2>&1 | grep -q "build ${LLAMA_TAG#b}" \
    || { echo "  ✗ the staged llama-server does not run"; exit 1; }
  say "$(du -sh "$LLAMA_STAGE" | cut -f1) staged (llama.cpp $LLAMA_TAG, Metal)"
fi

# ── 2b. the frontend (desktop/app) ───────────────────────────────────────────────────────────
step "frontend (desktop/app: npm ci + vite build)"
# Unconditional, like the UI note above: it takes seconds, and a skipped frontend step is how a
# stale bundle would ship. `npm ci` installs exactly package-lock.json. A failure stops the build —
# never piped through `grep ... || true`, which would swallow the exit status.
( cd "$REPO/desktop/app" && npm ci --no-audit --no-fund --loglevel=error >/dev/null && npm run build >/dev/null ) \
  || { echo "  ✗ the desktop/app build failed — run 'npm run build' in desktop/app to see why"; exit 1; }
say "$(du -sh "$REPO/desktop/app/dist" | cut -f1) built → desktop/app/dist (tauri.conf.json frontendDist)"

# ── 2c. third-party notices (legal/THIRD_PARTY_NOTICES.*; scripts/licenses/) ──────────────────
# CG_BUNDLE_NOTICES=1 regenerates the notices from the license audit — after the engine is frozen
# and npm ci ran, so the audit sees exactly what ships — before `cargo tauri build` rebuilds the
# frontend (Settings → About embeds them), and copies the .txt into Contents/Resources/ below.
# Default: ON for release builds (a Developer ID identity or a DMG), OFF for local dev builds.
# Blocking licences do not stop the BUILD (the notices must describe what is in it); the release
# gate's preflight is what refuses to ship them.
# Settings → About shows this build id (desktop/app/src/lib/about.ts); the frontend is rebuilt by
# `cargo tauri build`'s beforeBuildCommand, which inherits it.
export VITE_CG_BUILD="${VITE_CG_BUILD:-$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo local)}"
if [ -z "${CG_BUNDLE_NOTICES:-}" ]; then
  if [ "${CG_BUNDLE_DMG:-0}" = "1" ] || [ "$SIGN_MODE" = "developer_id" ]; then CG_BUNDLE_NOTICES=1; else CG_BUNDLE_NOTICES=0; fi
fi
if [ "$CG_BUNDLE_NOTICES" = "1" ]; then
  step "third-party notices (license audit)"
  CG_BUILD_SCRATCH="$SCRATCH" "$VENV/bin/python" "$REPO/scripts/licenses/notices.py" --allow-blocking \
    | sed 's/^/  /' || { echo "  ✗ could not generate THIRD_PARTY_NOTICES"; exit 1; }
fi

# ── 3. the app ────────────────────────────────────────────────────────────────────────────────
step "app (cargo tauri build)"
# The anonymous "app opened" count: the project key (public, write-only) lives OUTSIDE the repo so
# the tracked usage.config.json keeps its placeholder, and a build with the placeholder sends
# nothing. If CG_USAGE_CONFIG_FILE exists it is compiled in for this build only; the tracked file
# is restored on exit, whatever happens. (No sign-in exists: nothing else is staged.)
USAGE_CFG="$REPO/desktop/src-tauri/usage.config.json"
USAGE_SRC="${CG_USAGE_CONFIG_FILE:-}"
if [ -n "$USAGE_SRC" ] && [ -f "$USAGE_SRC" ]; then
  cp "$USAGE_CFG" "$SCRATCH/usage.config.tracked.json"
  trap 'cp "$SCRATCH/usage.config.tracked.json" "$USAGE_CFG"' EXIT
  cp "$USAGE_SRC" "$USAGE_CFG"
  # A staged key file must be well-formed: https host and a real key (not the placeholder).
  "$VENV/bin/python" -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["host"].startswith("https://") and d["api_key"] and not d["api_key"].startswith("__")' "$USAGE_CFG" \
    || { echo "  ✗ $USAGE_SRC is not a valid usage config (needs an https host and a real api_key)"; exit 1; }
  echo "  usage count: compiled-in config from $USAGE_SRC"
else
  echo "  usage count: no key staged — this build sends nothing"
fi
# ⚠️ DO NOT "OPTIMISE" THIS BY UPDATING THE .app IN PLACE. I tried exactly that and it failed on
# both counts — wrong AND slower. Recording it so it does not get re-attempted.
#
# The temptation is real: on a no-op build, cargo compiles in 4.3 s and the other ~82 s is the
# bundler re-copying the engine to update a 14 MB binary. So: `cargo build --release`, rsync the
# binary and engine into the existing .app, skip the bundler. Measured result:
#
#     real bundler                     89 s   16701 files
#     in-place rsync update           117 s   16701 files, DIFFERENT CONTENT
#
# WHY IT IS WRONG. The HuggingFace hub cache stores `snapshots/<rev>/model.safetensors` as a
# SYMLINK into `blobs/<sha>`. `rsync -a` preserves symlinks; Tauri's bundler DEREFERENCES them. The
# two bundles therefore disagree on ~30 files including every model weight — a real difference in
# the artifact, not a metadata quibble.
#
# WHY IT IS ALSO SLOWER. Source (symlinks) and destination (real files) differ structurally, so
# rsync replaces ~1.4 GB every run instead of skipping it. The `--delete` reconciliation costs more
# than the copy it was meant to avoid.
#
# `rsync -aL` would dereference and match the bundler, and would converge to a fast no-op after one
# slow run. It is deliberately NOT used: the failure mode of a subtly-wrong bundle is a build that
# looks fine and behaves strangely, which this project has already paid for once. 89 s from the tool
# that owns the format beats 20 s from a reimplementation of it.
#
# --bundles app: build the .app, NOT Tauri's .dmg. The installer image is built by step 3c below
# (`--dmg`, or CG_BUNDLE_DMG=1) from the SIGNED bundle, with our own layout — the bundler's
# `bundle_dmg.sh` drives Finder through AppleScript, which fails headless, and it would package the
# bundle before step 3a signs it.
BUNDLES="app"
# No build-machine paths in the shipped binary: rustc embeds source paths (panic locations,
# tracing targets) — remap the cargo registry, this checkout and $HOME to neutral prefixes.
# CARGO_ENCODED_RUSTFLAGS (0x1f-separated) so a HOME with a space cannot split a flag.
US=$'\x1f'
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$HOME/.cargo/registry/src=/cargo/registry${US}--remap-path-prefix=$HOME/.cargo/git/checkouts=/cargo/git${US}--remap-path-prefix=$REPO=/canongraph${US}--remap-path-prefix=$HOME=/home"
quiet cargo-tauri "bundle/macos|Finished|^error" \
  bash -c 'cd "$1/desktop/src-tauri" && "$HOME/.cargo/bin/cargo" tauri build --bundles "$2" -- --locked' _ "$REPO" "$BUNDLES"

# ── 3a. sign, inside-out ──────────────────────────────────────────────────────────────────────
# The bundler does not sign the app without a configured identity, so what it produced carried
# only the LINKER's ad-hoc signature on the main binary: `codesign --verify --deep --strict` failed
# ("code has no resources but signature indicates they must be present") and Gatekeeper refuses
# it. Sign every nested Mach-O first (deepest paths first), then the bundle — never `--deep`
# (Apple: it applies one set of options to everything and is not meant for signing), and nothing
# may touch the bundle after this step (the install below copies bytes, it does not re-sign).
#   CG_SIGN_IDENTITY   three modes (desktop/sign_mode.sh): unset → the local identity "CanonGraph
#                      Local Signing" if the login keychain has it, else ad hoc; "-" → ad hoc; a
#                      self-signed name → local; a "Developer ID Application: …"
#                      identity → hardened runtime + secure timestamp + entitlements, ready for
#   CG_NOTARY_PROFILE  a `xcrun notarytool store-credentials` profile → submit, wait, staple.
if [ "$CG_BUNDLE_NOTICES" = "1" ]; then   # before signing: the seal must cover it
  cp "$REPO/legal/THIRD_PARTY_NOTICES.txt" "$BUNDLE/Contents/Resources/THIRD_PARTY_NOTICES.txt"
  say "THIRD_PARTY_NOTICES.txt → Contents/Resources/"
fi
# An extension compiled on this machine (quickjs has no ready-made wheel for this Python) names its
# build folder in the debug entries: dropped here, before the one signing below. The code is untouched.
while IFS= read -r lib; do
  strip -S "$lib" 2>/dev/null || { echo "  ✗ could not drop the build paths from $lib"; exit 1; }
  if LC_ALL=C grep -qaF "$HOME/" "$lib"; then
    echo "  ✗ $lib still names this machine's home folder"; exit 1
  fi
  say "dropped the build paths from $(basename "$lib")"
done < <(find "$BUNDLE/Contents/Resources" -type f \( -name '*.so' -o -name '*.dylib' \) -exec env LC_ALL=C grep -laF "$HOME/" {} +)
step "sign (inside-out)"
# SIGN_ID / SIGN_MODE / SIGN_OPTS / ENT_OPTS were chosen above (desktop/sign_mode.sh).
nested=0
while IFS= read -r f; do
  # executables get the entitlements (hardened runtime applies to the process); libraries do not
  if [ -x "$f" ] && [[ "$f" != *.dylib && "$f" != *.so ]]; then
    codesign "${SIGN_OPTS[@]}" ${ENT_OPTS[@]+"${ENT_OPTS[@]}"} "$f" >/dev/null 2>&1 || { echo "  ✗ could not sign $f"; codesign "${SIGN_OPTS[@]}" "$f"; exit 1; }
  else
    codesign "${SIGN_OPTS[@]}" "$f" >/dev/null 2>&1 || { echo "  ✗ could not sign $f"; codesign "${SIGN_OPTS[@]}" "$f"; exit 1; }
  fi
  nested=$((nested + 1))
done < <(find "$BUNDLE/Contents/Resources" -type f -print0 | xargs -0 file | awk -F': ' '/Mach-O/{print $1}' \
         | awk '{print gsub("/","/"), $0}' | sort -rn | cut -d' ' -f2-)
codesign "${SIGN_OPTS[@]}" ${ENT_OPTS[@]+"${ENT_OPTS[@]}"} "$BUNDLE"
codesign --verify --deep --strict "$BUNDLE" || { echo "  ✗ the signed bundle does not verify"; exit 1; }
say "signed $nested nested Mach-O files + the bundle ($SIGN_MODE$([ "$SIGN_MODE" = adhoc ] || echo ": $SIGN_ID")); verify --deep --strict OK"

if [ -n "${CG_NOTARY_PROFILE:-}" ]; then
  step "notarize ($CG_NOTARY_PROFILE)"
  [ "$SIGN_MODE" = "developer_id" ] || { echo "  ✗ notarization needs CG_SIGN_IDENTITY (a Developer ID), not a local or ad-hoc signature"; exit 1; }
  ZIP="$SCRATCH/CanonGraph-notarize.zip"
  rm -f "$ZIP" && ditto -c -k --keepParent "$BUNDLE" "$ZIP"
  xcrun notarytool submit "$ZIP" --keychain-profile "$CG_NOTARY_PROFILE" --wait \
    || { echo "  ✗ notarization failed — see: xcrun notarytool log <id> --keychain-profile $CG_NOTARY_PROFILE"; exit 1; }
  xcrun stapler staple "$BUNDLE" && spctl --assess --type execute --verbose "$BUNDLE"
fi

# ── 3c. the installer disk image (--dmg) ──────────────────────────────────────────────────────
# desktop/dmg/: the background (background.html → background.tiff, 1x + 2x, the app's design
# language), the window layout (dmg_settings.py: the app on the left plate, an /Applications link
# on the right). dmgbuild writes the Finder layout directly — no AppleScript, works headless.
# Then: signed when CG_SIGN_IDENTITY is a real identity, notarized + stapled with CG_NOTARY_PROFILE,
# and `hdiutil verify` always.
if [ "$DMG" = "1" ]; then
  step "installer disk image (dmgbuild)"
  VERSION="$(/usr/bin/plutil -extract CFBundleShortVersionString raw "$BUNDLE/Contents/Info.plist")"
  DMG_DIR="$REPO/desktop/src-tauri/target/release/bundle/dmg"
  DMG_OUT="$DMG_DIR/CanonGraph-$VERSION-$(uname -m).dmg"
  mkdir -p "$DMG_DIR" && rm -f "$DMG_OUT"
  if ! "$VENV/bin/python" -c "import dmgbuild" >/dev/null 2>&1; then
    VIRTUAL_ENV="$VENV" uv pip install -q --require-hashes -r "$REPO/requirements-dmg.lock" >/dev/null \
      || { echo "  ✗ could not install dmgbuild into the build venv"; exit 1; }
  fi
  quiet dmgbuild "a-pattern-that-never-matches" "$VENV/bin/python" -m dmgbuild -s "$REPO/desktop/dmg/dmg_settings.py" \
    -D app="$BUNDLE" -D background="$REPO/desktop/dmg/background.tiff" \
    -D icon="$REPO/desktop/src-tauri/icons/icon.icns" "CanonGraph" "$DMG_OUT"
  if [ "$SIGN_MODE" != "adhoc" ]; then
    codesign --force $([ "$SIGN_MODE" = developer_id ] && echo --timestamp) --sign "$SIGN_ID" "$DMG_OUT" \
      || { echo "  ✗ could not sign the disk image"; exit 1; }
    codesign --verify --strict "$DMG_OUT" || { echo "  ✗ the signed disk image does not verify"; exit 1; }
  fi
  if [ -n "${CG_NOTARY_PROFILE:-}" ]; then
    xcrun notarytool submit "$DMG_OUT" --keychain-profile "$CG_NOTARY_PROFILE" --wait \
      || { echo "  ✗ notarizing the disk image failed"; exit 1; }
    xcrun stapler staple "$DMG_OUT" && xcrun stapler validate "$DMG_OUT" \
      || { echo "  ✗ could not staple the disk image"; exit 1; }
    spctl --assess --type open --context context:primary-signature --verbose "$DMG_OUT"
  fi
  hdiutil verify "$DMG_OUT" >/dev/null 2>&1 || { echo "  ✗ hdiutil verify failed for $DMG_OUT"; exit 1; }
  say "$(du -h "$DMG_OUT" | cut -f1) $(basename "$DMG_OUT") — $([ "$SIGN_MODE" = adhoc ] && echo "unsigned (ad-hoc app inside)" || echo "signed")$([ -n "${CG_NOTARY_PROFILE:-}" ] && echo ", notarized + stapled"); hdiutil verify OK"
  say "→ $DMG_OUT"
fi

# ── 4. install ────────────────────────────────────────────────────────────────────────────────
if [ "$INSTALL" = "1" ]; then
  step "install → ~/Applications"
  osascript -e 'tell application "CanonGraph" to quit' 2>/dev/null || true
  sleep 2; pkill -f "CanonGraph.app/Contents" 2>/dev/null || true; sleep 1
  # rsync again rather than rm -rf + ditto: same 2.9 GB, almost all of it unchanged.
  rsync -a --delete "$BUNDLE/" "$DEST/"
  # The bundle was signed in step 3a; rsync copies it byte for byte, so the signature travels with
  # it. VERIFY rather than re-sign: re-signing here would ship something other than what was tested.
  codesign --verify --deep --strict "$DEST" || { echo "  ✗ the installed copy does not verify"; exit 1; }
fi

last_step_time
printf '\n✓ done in %ss\n' "$(( $(date +%s) - t0 ))"
# `[ ... ] && say ...` as the last statement would exit 1 under `set -e` whenever the test is false,
# turning every incremental build into a reported failure. An `if` has no such trap.
if [ "$FULL" = "1" ]; then say "(--full: every fingerprint ignored)"; fi
