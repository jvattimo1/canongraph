# Built with: pyinstaller desktop/cg-sidecar.spec
# sqlite-vec (loadable ext) needs no special handling — verified in the 2026-08-13 packaging spike
# (see docs/superpowers/specs/2026-08-13-desktop-app-design.md). kuzu is NOT collected: Phase 1
# removed it from the engine (the embedded graph is served from log.sqlite), and a memory created
# before that keeps its graph.kuzu on disk unopened — the frozen app never imports kuzu.
import os
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
# The document extractors (docx / xlsx / pptx / pdf) are in this list because a DESKTOP user cannot
# act on their absence. pyproject's `docs` extra already says they "package cleanly under
# PyInstaller for the desktop app" — but the intent was never wired here, so the shipped app
# reported ".pdf needs `pip install pypdf`" to someone with no environment to install into. Found
# by dropping a real PDF on the built app, not by any test.
#
# Missing here is a SILENT capability gap: every one of these formats fails at ingest time with a
# message aimed at the wrong audience, and only for the file types people most want to drop in.
for pkg in ("canongraph", "sqlite_vec", "model2vec", "tokenizers", "huggingface_hub",
            "pypdf", "docx", "openpyxl", "pptx",
            # pypdfium2: the primary PDF reader (canongraph/extract/pdf.py) — headings from font
            # size, running headers/footers removed, chunks allowed to cross pages. Its native
            # PDFium library lives in the separate `pypdfium2_raw` package; collect BOTH, or the
            # frozen app silently falls back to the pypdf reader (which still works — the failure
            # would be invisible except as worse chunks).
            "pypdfium2", "pypdfium2_raw",
            # onnxruntime: the cross-encoder reranker without torch. Before this, `rerank=True` in
            # the shipped app silently returned the fused RRF order, because the reranker loaded
            # through sentence-transformers and torch is deliberately not here. D8's measured
            # 0.857 -> 1.000 answer-bearing recall gain reached developers only.
            # NOTE it deliberately does NOT pull `transformers`: canongraph/onnx_rerank.py
            # tokenizes with `tokenizers` (already in this list, for model2vec), verified
            # byte-identical to AutoTokenizer. That keeps a large dependency out of the bundle.
            # ...and, since cg2, the extraction model too (canongraph/gliner_onnx.py): GLiNER2 on
            # onnxruntime + tokenizers, span-identical to torch gliner2 1.3.2 on 132/132 parity
            # calls. torch (437 MB), transformers (101 MB), gliner2 and peft are GONE from the
            # bundle — `excludes` below guards against a transitive pull bringing them back.
            "onnxruntime",
            # sherpa_onnx (cg52): speech recognition + voice separation for recordings
            # (canongraph/calls). The wheel carries its own libonnxruntime.dylib next to the
            # pybind module (a second ORT beside the python one above; both load in one process,
            # verified) — collect_all keeps lib/ with the .so. Models are NOT bundled: they are
            # downloaded by Settings -> Calls (canongraph/calls/sttmodels.py). Frozen smoke: a
            # PyInstaller --onedir of VAD + Parakeet decode ran correctly (66 MB dist).
            "sherpa_onnx",
            # quickjs (cg54 Code Mode): the JavaScript engine `run_script` runs agents' scripts
            # in. One C extension (`_quickjs`, QuickJS statically linked) + a small package. It
            # runs in a CHILD process (`cg-sidecar jsbox`, canongraph/codemode/worker.py) that
            # the engine kills at a deadline. Missing -> the MCP surface falls back to `full`
            # without run_script (canongraph/server.py `_register_read_tools`).
            "quickjs"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h
hiddenimports += ["_quickjs", "canongraph.codemode.worker",
                  # cg74 Code Mode 2: imported inside functions (cg.figures / cg.sql / cg.grep)
                  "canongraph.codemode.figures", "canongraph.codemode.grep",
                  "canongraph.codemode.recipes", "canongraph.codemode.rxworker"]

# The embedder, bundled. HF_HOME points here at runtime (see sidecar.py). Sourced from the BUILD
# machine's HF cache — `canongraph doctor` / any prior embed on this machine populates it. Fail
# loudly at build time (a clear message) rather than let PyInstaller's own "no such file" surface
# deep inside collect internals, since a missing model here silently ships a broken bundle.
_model = os.path.expanduser(
    "~/.cache/huggingface/hub/models--minishlab--potion-base-8M")
if not os.path.isdir(_model):
    raise SystemExit(
        f"cg-sidecar.spec: the embedder model is not cached on this build machine ({_model}). "
        "Run `canongraph doctor` (or any command that loads the default embedder) here first so "
        "the model is present to bundle — a build without it ships a binary that fails offline "
        "on first run.")
# ⚠️ model_datas, NOT a whole-directory entry. The HF cache stores each weight ONCE under
# `blobs/<sha>` and symlinks `snapshots/<rev>/<name>` at it. PyInstaller and Tauri both DEREFERENCE,
# so a directory entry ships every weight TWICE — measured on the installed app: blobs 806 MB plus
# snapshots 806 MB for one model, 863 MB of pure duplication across both. `from_pretrained` reads
# through refs/ + snapshots/ only, verified loading offline from a blob-less cache.
# See canongraph/hf_bundle.py — the arithmetic lives there because a .spec cannot be unit-tested.
from canongraph import hf_bundle as _hfb
datas += _hfb.model_datas(_model, "hf/hub/models--minishlab--potion-base-8M")

# ── The reranker, bundled SELECTIVELY ─────────────────────────────────────────────────────────
# Same HF_HOME mechanism as the embedder above, but file-by-file rather than whole-directory, and
# that difference is the point: the upstream repo ships NINE onnx variants (fp32, three
# optimisation levels, fp16, and four per-architecture int8 builds) totalling ~500 MB. A build
# machine that has evaluated more than one — which any machine that chose between them has — would
# bundle all of them. We need exactly three files.
#
# Resolved through huggingface_hub so the HF cache's blob symlinks are followed to real content;
# PyInstaller copies file contents, so the bundle carries plain files with no symlink to dangle.
#
# WHY fp32 AND NOT THE 4x SMALLER int8: measured, the quantized builds are NOT padding-invariant —
# a passage's score changed by up to 0.146 depending on what else was in the batch, enough to
# reorder results — and they were also SLOWER. See canongraph/onnx_rerank.py for the table and
# tests/test_onnx_rerank.py for the guards.
# The path arithmetic lives in canongraph.onnx_rerank.bundle_manifest(), NOT here, because a
# .spec file is not importable by the test suite — and the first version of this logic shipped two
# silent bugs that a single unit test would have caught. See that function's docstring.
# ── The extraction model's weights ────────────────────────────────────────────────────────────
# Whole-directory, unlike the reranker: GLiNER2's repo has ONE weight file, so there is no
# nine-variant explosion to select from, and the HF cache layout is what `from_pretrained` expects
# to find under HF_HOME. Same mechanism as the embedder above.
#
# Fatal if absent, ALSO unlike the reranker — and the difference is the point. Reranking is a
# quality upgrade that degrades to the fused order; the spotter is the entire "drop a document, get
# a graph" promise. A build without it silently produces an app that stores documents and proposes
# nothing, which is precisely the broken-looking state Phase 1 exists to end.
# Fatal if absent, unlike the reranker: the spotter is the entire "drop a document, get a graph"
# promise, and a build without it ships an app that indexes documents and proposes nothing.
import canongraph.gliner_onnx as _go
try:
    datas += _go.bundle_manifest()   # plain files -> hf/canongraph-onnx/gliner2-base-v1/
except FileNotFoundError as _exc:
    raise SystemExit(
        f"cg-sidecar.spec: {_exc}. Export the ONNX extraction model first, in a venv WITH torch: "
        "python scripts/export_gliner2_onnx.py --out "
        "~/.cache/huggingface/canongraph-onnx/gliner2-base-v1")

# ── The ONNX sentence embedder (canongraph/onnx_embed.py), bundled SELECTIVELY ────────────────
# The TARGET of `POST /api/v1/embeddings/migrate` (canongraph/embed_migrate.py): a memory can be
# re-embedded with it in-app, offline. Same staging mechanism as the reranker below (and for the
# same reasons — real names, pinned snapshot, ONE fp32 onnx file out of the repo's seven variants).
# Sourced from the build machine's HF cache at the PINNED revision.
#
# FATAL: it is the default embedder for NEW memories in the app (CG_DEFAULT_EMBEDDER, set in
# desktop/sidecar.py). A build without it would ship an app whose every new memory fails to index.
import tempfile
import canongraph.onnx_embed as _oe
try:
    datas += _oe.bundle_manifest(tempfile.mkdtemp(prefix="cg-embed-"))
except Exception as _exc:
    raise SystemExit(
        f"cg-sidecar.spec: the default ONNX embedder is not cached on this build machine "
        f"({type(_exc).__name__}: {_exc}). Run `python -c \"import canongraph.onnx_embed as e; "
        f"e.OnnxEmbedder().embed(['x'])\"` here with network access first.")

try:
    import tempfile
    import canongraph.onnx_rerank as _rr
    datas += _rr.bundle_manifest(tempfile.mkdtemp(prefix="cg-rerank-"))
except Exception as _exc:
    # NOT fatal, unlike the embedder. The embedder is load-bearing — without it the engine cannot
    # index anything and the app is dead. Reranking is an optional quality upgrade whose absence
    # degrades to the fused RRF order, which is exactly what shipped before this existed. A build
    # on a machine that has never cached the reranker should still produce a working app.
    print(f"cg-sidecar.spec: WARNING — reranker not bundled ({type(_exc).__name__}: {_exc}). "
          f"The app will fall back to the fused order when rerank=True. To include it, run "
          f"`python -c \"import canongraph.onnx_rerank as r; r.cross_encoder()\"` on this machine "
          f"with network access first.")

# ── The Claude Code integration (canongraph/claude_code_integration.py) ─────────────────────
# The app installs the repo's skills/ and hooks/ into Claude Code's user-scope layout, so the
# frozen engine carries them at <_MEIPASS>/claude-code. Fatal if absent: "Connect Claude Code"
# would otherwise fail on the machine of every person who downloaded the app.
_repo = os.path.dirname(os.path.abspath(SPECPATH))
for _d in ("skills", "hooks"):
    if not os.path.isdir(os.path.join(_repo, _d)):
        raise SystemExit(f"cg-sidecar.spec: {_d}/ is missing from the source tree")
    datas += [(os.path.join(_repo, _d), f"claude-code/{_d}")]
# cg170: the Overview's offline gazetteer (GeoNames cities5000 CC BY 4.0 + Natural Earth public domain; legal/components.yaml)
datas += [(os.path.join(_repo, "canongraph/overview/data"), "canongraph/overview/data")]

a = Analysis(["sidecar.py"], pathex=[], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, noarchive=False,
             # The spotter runs on onnxruntime now. Excluded so a transitive import (e.g. the
             # optional sentence-transformers embedder path) cannot silently re-bundle ~600 MB.
             excludes=["torch", "transformers", "gliner2", "peft", "sentence_transformers"])

# no build-machine path in the archive (desktop/scrub_paths.py): PYZ takes a module's code from this cache
import sys as _sys
from PyInstaller.config import CONF as _CONF
_sys.path.insert(0, SPECPATH)
from scrub_paths import scrub_modules as _scrub_modules
_scrub_modules(a.pure, _CONF["code_cache"].setdefault(id(a.pure), {}), os.path.expanduser("~"))

pyz = PYZ(a.pure)
# console=False: this is a headless sidecar that the desktop shell spawns and never a program a
# user runs by hand, and console=True builds it for the Windows console subsystem — which pops a
# console window alongside the app window. tauri-plugin-shell already passes CREATE_NO_WINDOW on
# spawn, so the window was suppressed in the shipped path; this makes the binary itself windowless
# so any OTHER way of launching it (a direct exec of the --onedir inner binary, a future updater,
# a support instruction to run it manually) does not flash one either.
#
# It does NOT cost us the diagnostics: main.rs pipes stdout and stderr and drains them into the
# engine log the failure panel shows, and inherited pipe handles are what Python binds sys.stdout
# to regardless of subsystem. Windowless builds do route FATAL bootloader errors to a message box
# rather than the console — which is strictly better here, since there was no console to read.
# ONEDIR (default) vs ONEFILE (CG_SIDECAR_ONEFILE=1).
#
# onedir is the right end state and stays the default: it starts fast, it is what notarizes
# cleanly, and it does not extract ~94 MB to a temp directory on every launch. But Tauri's
# `externalBin` resolves to exactly ONE file, so shipping onedir also needs bundle.resources plus
# a spawn of the inner binary — a main.rs change that is deliberately deferred.
#
# So the packaging mode is an explicit switch rather than an edit-before-you-build, because the
# alternative is what actually happened: the committed spec said onedir while every shipped binary
# was onefile, and nothing in the repo recorded the difference.
_onefile = os.environ.get("CG_SIDECAR_ONEFILE") == "1"

if _onefile:
    # a.binaries/a.datas passed INTO EXE (not COLLECT) is what makes PyInstaller emit the
    # self-extracting single file.
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="cg-sidecar",
              console=False, target_arch=None)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="cg-sidecar",
              console=False, target_arch=None)
    coll = COLLECT(exe, a.binaries, a.datas, name="cg-sidecar")
