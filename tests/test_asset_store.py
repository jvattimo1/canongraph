import os
from pathlib import Path

import pytest

from canongraph.vault.assets import AssetStore


def _boom(*args, **kwargs):
    raise RuntimeError("crash during os.replace")


def test_identical_bytes_dedupe(tmp_path):
    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"hello", "a.txt")
    b = s.put_bytes(b"hello", "b.txt")
    assert a["asset_id"] == b["asset_id"] and b["deduped"] is True


def test_write_is_atomic_no_partial_file_on_failure(tmp_path, monkeypatch):
    """Bytes land via temp-file + fsync + atomic rename. A crash mid-write must leave NO file at
    the final path — a half-written asset that hashes to a name it does not match is worse than
    a missing one, because everything downstream trusts the hash."""
    s = AssetStore(str(tmp_path))
    monkeypatch.setattr("os.replace", _boom)
    with pytest.raises(RuntimeError):
        s.put_bytes(b"data", "x.bin")
    assert not any(p.is_file() for p in Path(tmp_path).rglob("*") if "tmp" not in p.name)


def test_delete_only_when_unreferenced(tmp_path):
    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"shared", "s.txt")
    assert s.delete_if_unreferenced(a["asset_id"], refs=1) is False
    assert s.exists(a["asset_id"])
    assert s.delete_if_unreferenced(a["asset_id"], refs=0) is True


def test_put_bytes_returns_sha256_and_byte_size(tmp_path):
    import hashlib

    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"hello", "a.txt")
    assert a["sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert a["byte_size"] == 5
    assert a["deduped"] is False


def test_filename_does_not_affect_identity_or_path(tmp_path):
    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"same bytes", "one.txt")
    b = s.put_bytes(b"same bytes", "totally-different-name.pdf")
    assert a["asset_id"] == b["asset_id"]
    assert s.path_for(a["asset_id"]) == s.path_for(b["asset_id"])
    assert ".txt" not in s.path_for(a["asset_id"])
    assert ".pdf" not in s.path_for(b["asset_id"])


def test_path_for_is_content_addressed_sharded(tmp_path):
    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"shard me", None)
    sha = a["sha256"]
    expected = Path(str(tmp_path)) / "assets" / "sha256" / sha[:2] / sha
    assert s.path_for(a["asset_id"]) == str(expected)
    assert expected.is_file()
    assert expected.read_bytes() == b"shard me"


def test_exists_false_for_unknown_asset(tmp_path):
    s = AssetStore(str(tmp_path))
    from canongraph.vault.ids import asset_id

    assert s.exists(asset_id("0" * 64)) is False


def test_dedupe_does_not_rewrite_existing_file(tmp_path):
    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"content", "first.txt")
    path = Path(s.path_for(a["asset_id"]))
    original_mtime_ns = path.stat().st_mtime_ns

    b = s.put_bytes(b"content", "second.txt")

    assert b["deduped"] is True
    assert path.stat().st_mtime_ns == original_mtime_ns
    assert path.read_bytes() == b"content"


def test_path_traversal_asset_id_is_rejected_and_deletes_nothing(tmp_path):
    """Reproduction of the finding: a crafted asset id must not escape the vault root. Against a
    non-empty vault (the realistic case), an unvalidated `path_for` would resolve
    `asset:sha256:../../victim.txt` to a file outside `root`, and `delete_if_unreferenced` would
    remove it."""
    s = AssetStore(str(tmp_path))
    s.put_bytes(b"a real document", "doc.pdf")  # vault non-empty, i.e. any real vault

    victim = tmp_path.parent / "victim.txt"
    victim.write_text("important")
    try:
        with pytest.raises(ValueError):
            s.delete_if_unreferenced("asset:sha256:../../victim.txt", refs=0)
        assert victim.is_file()
        assert victim.read_text() == "important"
    finally:
        victim.unlink(missing_ok=True)


def test_path_for_rejects_wrong_prefix(tmp_path):
    s = AssetStore(str(tmp_path))
    with pytest.raises(ValueError):
        s.path_for("notanasset:sha256:" + "a" * 64)


def test_path_for_rejects_too_short_hash(tmp_path):
    s = AssetStore(str(tmp_path))
    with pytest.raises(ValueError):
        s.path_for("asset:sha256:" + "a" * 10)


def test_path_for_rejects_uppercase_hex(tmp_path):
    s = AssetStore(str(tmp_path))
    with pytest.raises(ValueError):
        s.path_for("asset:sha256:" + "A" * 64)


def test_path_for_valid_round_trip_still_works(tmp_path):
    s = AssetStore(str(tmp_path))
    a = s.put_bytes(b"round trip", "r.txt")
    sha = a["sha256"]
    expected = Path(str(tmp_path)) / "assets" / "sha256" / sha[:2] / sha
    assert s.path_for(a["asset_id"]) == str(expected)
