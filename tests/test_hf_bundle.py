"""Shipping a HuggingFace cache once, not twice.

⚠️ MEASURED ON THE INSTALLED APP, which is why this exists at all:

    models--fastino--gliner2-base-v1/blobs        806 MB
    models--fastino--gliner2-base-v1/snapshots    806 MB    <- the same bytes again

The HF cache is content-addressed: `blobs/<sha>` is the real file and `snapshots/<rev>/<name>` is a
symlink at it. Efficient on a dev machine, and a doubling the moment anything dereferences — which
PyInstaller and Tauri's bundler both do, because a bundle cannot carry a symlink into a path that
will not exist on the user's disk.

`from_pretrained` reads through refs/ + snapshots/; blobs/ exists only as the symlink target. So
shipping one side is sufficient, and shipping both is 863 MB of waste across the two models.
"""
import os
import pathlib

import pytest

from canongraph import hf_bundle as H


def _fake_cache(tmp_path, size=2048):
    """An HF-shaped cache: one blob, one snapshot symlinking at it, plus a ref."""
    root = tmp_path / "models--org--thing"
    (root / "blobs").mkdir(parents=True)
    (root / "snapshots" / "abc123").mkdir(parents=True)
    (root / "refs").mkdir(parents=True)
    blob = root / "blobs" / "deadbeef"
    blob.write_bytes(b"x" * size)
    (root / "snapshots" / "abc123" / "model.safetensors").symlink_to(blob)
    (root / "snapshots" / "abc123" / "config.json").write_text("{}")
    (root / "refs" / "main").write_text("abc123")
    return root


def test_the_blob_store_is_not_bundled(tmp_path):
    """⚠️ THE WHOLE POINT. A directory entry copies blobs too; enumerating files is what makes the
    exclusion real."""
    root = _fake_cache(tmp_path)
    entries = H.model_datas(str(root), "hf/hub/models--org--thing")
    assert entries, "nothing was selected for bundling"
    assert not any("blobs" in src for src, _dest in entries), \
        "the blob store is still being bundled — the duplication is unfixed"


def test_the_files_from_pretrained_needs_ARE_bundled(tmp_path):
    """The other half: trimming must not trim away the model. A cache that ships nothing usable
    produces an app that starts and then dies on first run."""
    root = _fake_cache(tmp_path)
    dests = [d for _s, d in H.model_datas(str(root), "hf/hub/models--org--thing")]
    assert any(d.endswith("snapshots/abc123") for d in dests), "snapshots missing"
    assert any(d.endswith("refs") for d in dests), "refs missing — from_pretrained resolves through it"


def test_a_symlinked_weight_is_carried_as_real_content(tmp_path):
    """PyInstaller reads through the symlink and writes the bytes, so the bundle gets ONE real copy
    and no dangling link. Pinned by checking the source path resolves to real content."""
    root = _fake_cache(tmp_path, size=4096)
    srcs = [s for s, _d in H.model_datas(str(root), "x")]
    weight = [s for s in srcs if s.endswith("model.safetensors")]
    assert weight, "the weight file was not selected"
    assert os.path.getsize(weight[0]) == 4096, "the symlink does not resolve to real content"


def test_a_dangling_symlink_is_skipped_rather_than_crashing_the_build(tmp_path):
    """A half-populated cache is a real state (an interrupted download). It must not take the build
    down with a confusing error deep inside PyInstaller."""
    root = _fake_cache(tmp_path)
    (root / "snapshots" / "abc123" / "ghost.bin").symlink_to(root / "blobs" / "missing")
    srcs = [s for s, _d in H.model_datas(str(root), "x")]
    assert not any(s.endswith("ghost.bin") for s in srcs)


def test_an_unexpected_layout_is_FATAL_not_silent(tmp_path):
    """⚠️ THIS PROJECT HAS SHIPPED THREE 'works from source, silently degrades when frozen' BUGS.
    A cache that contributes no files would be a fourth — the app builds, starts, and fails to load
    its model. Build-time error, not a warning."""
    empty = tmp_path / "models--org--empty"
    empty.mkdir()
    with pytest.raises(SystemExit):
        H.model_datas(str(empty), "x")

    with pytest.raises(SystemExit):
        H.model_datas(str(tmp_path / "does-not-exist"), "x")


def test_would_duplicate_detects_the_condition(tmp_path):
    root = _fake_cache(tmp_path)
    assert H.would_duplicate(str(root)) is True

    flat = tmp_path / "models--org--flat"
    (flat / "snapshots" / "r").mkdir(parents=True)
    (flat / "blobs").mkdir()
    (flat / "snapshots" / "r" / "w.bin").write_bytes(b"y" * 16)   # a real file, not a link
    assert H.would_duplicate(str(flat)) is False


def test_savings_are_measured_not_asserted(tmp_path):
    """The number this fix claims must be computed from the cache in front of it, so it stays true
    as models change rather than being a figure that was right once."""
    root = _fake_cache(tmp_path, size=10_000)
    s = H.savings(str(root))
    assert s["bundled_whole"] > s["bundled_trimmed"]
    assert s["saved"] >= 10_000, s


@pytest.mark.skipif(
    not os.path.isdir(os.path.expanduser(
        "~/.cache/huggingface/hub/models--minishlab--potion-base-8M")),
    reason="the embedder is not cached on this machine")
def test_the_real_embedder_cache_would_have_duplicated(tmp_path):
    """Against the ACTUAL cache this app bundles — the claim is about this machine's models, not a
    synthetic fixture."""
    real = os.path.expanduser("~/.cache/huggingface/hub/models--minishlab--potion-base-8M")
    assert H.would_duplicate(real), "the real cache no longer symlinks — re-measure before trusting"
    s = H.savings(real)
    assert s["saved"] > 0
    assert H.model_datas(real, "hf/hub/x"), "the real cache selected no files"


# ── the failure this file exists to prevent, pinned by name ─────────────────────────────────────

def test_the_repo_tree_listing_is_bundled(tmp_path):
    """⚠️ THE BUG THAT ESCAPED THE FIRST VERSION, and it only appeared in the frozen binary.

    `_NEEDED` originally held just ("refs", "snapshots"). The engine built, started, reported healthy
    — and died on first ingest with:

        OfflineModeIsEnabled: Cannot reach
        https://huggingface.co/api/models/minishlab/potion-base-8M/tree/<sha>?recursive=true

    `trees/<sha>.json` is huggingface_hub's CACHED REPO LISTING. Without it the library asks the API
    what files the revision contains — a network call, fatal offline, and completely invisible from a
    source tree where the full cache and the network are both present."""
    root = _fake_cache(tmp_path)
    (root / "trees").mkdir()
    (root / "trees" / "abc123.json").write_text('[{"path": "config.json"}]')

    dests = [d for _s, d in H.model_datas(str(root), "hf/hub/models--org--thing")]
    assert any(d.endswith("trees") for d in dests), \
        "the cached repo listing is missing — the frozen app will try to reach huggingface.co"


def test_the_negative_cache_is_bundled(tmp_path):
    """`.no_exist` records "this optional file is absent from this repo". Without it, every probe for
    a file the repo does not have becomes another network call — the same failure class as `trees`,
    one step later."""
    root = _fake_cache(tmp_path)
    (root / ".no_exist" / "abc123").mkdir(parents=True)
    (root / ".no_exist" / "abc123" / "adapter_config.json").write_text("")

    dests = [d for _s, d in H.model_datas(str(root), "hf/hub/models--org--thing")]
    assert any(".no_exist" in d for d in dests), \
        "the negative cache is missing — absent optional files will trigger network lookups"


def test_the_needed_set_is_stated_explicitly():
    """A guard on the list itself. Every entry here was learned from a failure; a future trim should
    have to delete a name from a test, not quietly drop a directory."""
    assert set(H._NEEDED) == {"refs", "snapshots", "trees", ".no_exist"}
    assert "blobs" not in H._NEEDED, "blobs is the duplication this module exists to remove"
