"""Bundling a HuggingFace cache into a frozen app without shipping every weight twice.

⚠️ MEASURED ON THE SHIPPED APP. The staged engine was 952 MB and the installed `.app` was 1.8 GB —
not overhead, DUPLICATION:

    models--fastino--gliner2-base-v1/blobs        806 MB
    models--fastino--gliner2-base-v1/snapshots    806 MB    <- the same bytes again

The HF cache is content-addressed by design: `blobs/<sha>` holds the real file and
`snapshots/<rev>/<name>` is a SYMLINK pointing at it. That is efficient on a developer machine and
becomes a doubling the moment anything dereferences — which both PyInstaller and Tauri's bundler do,
because a bundle cannot contain a symlink into a path that will not exist on the user's disk.

THE FIX IS TO SHIP ONE SIDE, NOT BOTH. `from_pretrained` reads through `refs/` and `snapshots/`;
`blobs/` exists only as the target of those symlinks. Dereference the snapshots into plain files and
the blobs are pure redundancy. VERIFIED: a cache carrying only `refs/` + `snapshots/` loads the
embedder offline, with `HF_HUB_OFFLINE=1`, and produces the same vectors.

⚠️ WHY THIS LIVES HERE AND NOT IN THE .spec. A `.spec` file is not importable, so nothing in it can
be unit-tested — and the last piece of path arithmetic that lived there shipped two silent bugs (a
doubled `snapshots/snapshots/` path, and weights bundled under a blob hash instead of their real
name) whose only symptom was a feature quietly not working. `onnx_rerank.bundle_manifest` was moved
out for exactly this reason; this follows it.
"""
from __future__ import annotations

import os
from typing import List, Tuple

# ⚠️ `trees` AND `.no_exist` ARE NOT OPTIONAL, and the first version of this list omitted both. The
# frozen sidecar then failed on first ingest with:
#
#   OfflineModeIsEnabled: Cannot reach
#   https://huggingface.co/api/models/minishlab/potion-base-8M/tree/<sha>?recursive=true
#
# `trees/<sha>.json` is huggingface_hub's cached repo LISTING — without it the library asks the API
# what files the revision contains, which is a network call, which is fatal offline. `.no_exist` is
# the negative cache ("this optional file is absent from this repo"); without it every probe for a
# file the repo does not have becomes another network call.
#
# Neither is large. Both were invisible in a source-tree test because a developer machine has the
# whole cache and network access — this only appeared when the frozen binary ran with
# HF_HUB_OFFLINE=1 against a trimmed copy, which is exactly why that test exists.
#
# `blobs` stays excluded (the module docstring explains why) and `.locks` is build-machine
# bookkeeping a read-only bundle genuinely never needs.
_NEEDED = ("refs", "snapshots", "trees", ".no_exist")


def model_datas(cache_dir: str, dest_root: str) -> List[Tuple[str, str]]:
    """PyInstaller `datas` entries for ONE cached model, without its blob store.

    `cache_dir` is a `models--org--name` directory inside an HF hub cache; `dest_root` is where it
    should land in the bundle (e.g. `hf/hub/models--org--name`).

    Returns per-FILE entries rather than one per-directory entry, and that is the whole mechanism:
    a directory entry copies everything under it, blobs included, which is the bug. Enumerating the
    files we want is what makes the exclusion real.

    ⚠️ RAISES IF THE RESULT WOULD BE EMPTY. A model that silently contributes no files produces a
    bundle that looks fine and dies on first run with a missing-weights error — the exact failure
    mode this project has shipped three times. An empty result is a build-time error, not a warning.
    """
    if not os.path.isdir(cache_dir):
        raise SystemExit(f"hf_bundle: {cache_dir} is not a directory")

    out: List[Tuple[str, str]] = []
    for sub in _NEEDED:
        src_sub = os.path.join(cache_dir, sub)
        if not os.path.isdir(src_sub):
            continue
        for root, _dirs, files in os.walk(src_sub):
            rel = os.path.relpath(root, cache_dir)
            for name in files:
                src = os.path.join(root, name)
                # `os.walk` lists a symlink as a file; PyInstaller reads through it and writes the
                # content, which is exactly what is wanted — one real copy, no dangling link.
                if os.path.exists(src):          # False for a symlink whose target is missing
                    out.append((src, os.path.join(dest_root, rel)))

    if not out:
        raise SystemExit(
            f"hf_bundle: {cache_dir} produced NO files to bundle. Expected {_NEEDED} under it — a "
            "cache in an unexpected layout would ship an app that starts and then fails to load its "
            "model, so this is fatal at build time rather than a warning.")
    return out


def would_duplicate(cache_dir: str) -> bool:
    """Whether bundling this cache WHOLE would ship its weights twice.

    Used by the packaging test to prove the saving is real on this machine rather than asserting a
    number that only held when it was written."""
    blobs = os.path.join(cache_dir, "blobs")
    snaps = os.path.join(cache_dir, "snapshots")
    if not (os.path.isdir(blobs) and os.path.isdir(snaps)):
        return False
    for root, _d, files in os.walk(snaps):
        for name in files:
            if os.path.islink(os.path.join(root, name)):
                return True
    return False


def _tree_bytes(path: str, follow: bool) -> int:
    total = 0
    for root, _d, files in os.walk(path):
        for name in files:
            f = os.path.join(root, name)
            try:
                total += os.stat(f).st_size if follow else os.lstat(f).st_size
            except OSError:
                pass
    return total


def savings(cache_dir: str) -> dict:
    """What excluding `blobs/` actually saves for this cache, in bytes — measured, not estimated."""
    whole = _tree_bytes(cache_dir, follow=True)
    kept = sum(_tree_bytes(os.path.join(cache_dir, s), follow=True)
               for s in _NEEDED if os.path.isdir(os.path.join(cache_dir, s)))
    return {"bundled_whole": whole, "bundled_trimmed": kept, "saved": whole - kept}
