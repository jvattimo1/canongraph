"""Immutable, content-addressed asset storage.

The event log references assets by content hash and treats that reference as authoritative, so
the bytes on disk must never drift from the name that addresses them. Two failure modes matter
here, and they are NOT symmetric:

- A referenced-but-missing blob is unrecoverable — nothing can reconstruct bytes that were lost.
- An unreferenced orphan blob is merely garbage a later GC can collect.

Every write therefore goes through a temp file in the SAME directory as the final path (so the
rename is atomic — a temp file on another filesystem would make `os.replace` a non-atomic copy),
is `fsync`'d before close, and only then replaces the final path. If anything goes wrong before
the replace lands, the temp file is removed and the original exception propagates — never leave a
half-written file sitting at the final, hash-addressed path.

`filename` is accepted purely as caller convenience (e.g. so an event can record it) and is
otherwise ignored: it does not affect identity or the on-disk path, and is not persisted here.
Storage is purely content-addressed — two different filenames with identical bytes are one asset.
"""
import hashlib
import os
import re
import tempfile
from pathlib import Path

from canongraph.vault.ids import asset_id

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _sha256_from_asset_id(asset_id_: str) -> str:
    """Extract and VALIDATE the hash. The event log is append-only and syncs between machines,
    so an asset id is untrusted input, not a filename we control: without this check a crafted
    id like `asset:sha256:../../x` escapes the vault root and `delete_if_unreferenced` removes
    an arbitrary file. Never relax this to accept anything that is not a bare sha256."""
    prefix, _, sha256 = asset_id_.rpartition(":")
    if prefix != "asset:sha256" or not _SHA256_RE.match(sha256):
        raise ValueError(f"malformed asset id: {asset_id_!r}")
    return sha256


def file_sha256(path: str) -> str:
    """SHA-256 of a file read in blocks (never whole)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(1 << 20)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


class AssetStore:
    def __init__(self, root: str):
        self.root = Path(root)

    def _dir_for_sha256(self, sha256: str) -> Path:
        return self.root / "assets" / "sha256" / sha256[:2]

    def _path_for_sha256(self, sha256: str) -> Path:
        return self._dir_for_sha256(sha256) / sha256

    def path_for(self, asset_id_: str) -> str:
        sha256 = _sha256_from_asset_id(asset_id_)
        return str(self._path_for_sha256(sha256))

    def exists(self, asset_id_: str) -> bool:
        return Path(self.path_for(asset_id_)).is_file()

    def iter_asset_ids(self):
        """Every blob currently in the vault, as asset ids, in a deterministic order.

        The layout is content-addressed, so the id IS recoverable from the path
        (`<root>/assets/sha256/<xx>/<sha256>`) — no side index to drift out of step with the
        bytes. Anything whose name is not a bare sha256 is skipped: a `.<sha>.*.tmp` left by an
        interrupted `put_bytes` is that method's to clean up, and treating it as an asset would
        hand a caller an id that `path_for` rejects.

        This is what makes GC possible at all. `delete_if_unreferenced` can only be pointed at an
        id someone already knows about; a blob whose last reference was purged from the log is,
        by definition, no longer named anywhere — the filesystem is the only remaining record of
        it, so a sweep has to read it from here.
        """
        root = self.root / "assets" / "sha256"
        if not root.is_dir():
            return []
        out = []
        for shard in sorted(root.iterdir()):
            if not shard.is_dir():
                continue
            for f in sorted(shard.iterdir()):
                if f.is_file() and _SHA256_RE.match(f.name):
                    out.append(asset_id(f.name))
        return out

    def put_bytes(self, data: bytes, filename: str | None) -> dict:
        sha256 = hashlib.sha256(data).hexdigest()
        aid = asset_id(sha256)
        final_path = self._path_for_sha256(sha256)
        byte_size = len(data)

        if final_path.is_file():
            return {
                "asset_id": aid,
                "sha256": sha256,
                "byte_size": byte_size,
                "deduped": True,
            }

        final_dir = self._dir_for_sha256(sha256)
        final_dir.mkdir(parents=True, exist_ok=True)

        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=f".{sha256}.", suffix=".tmp", dir=str(final_dir)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(tmp_fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, final_path)
            # The rename is not durable until the directory entry is flushed. Best-effort: some
            # platforms (Windows) cannot fsync a directory, and a durable-enough write beats a
            # failed one. Without this, power loss can survive the file's bytes but lose the
            # rename, producing exactly the referenced-but-missing blob this module's docstring
            # says must never happen.
            try:
                dir_fd = os.open(str(final_dir), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except (OSError, AttributeError):
                pass
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

        return {
            "asset_id": aid,
            "sha256": sha256,
            "byte_size": byte_size,
            "deduped": False,
        }

    def put_path(self, path: str, filename: str | None) -> dict:
        """`put_bytes` for a file on disk, streamed: the file is hashed and copied in blocks and
        never held whole in memory (cg194: a data-room zip of several GB dropped by path)."""
        sha256 = file_sha256(path)
        aid = asset_id(sha256)
        final_path = self._path_for_sha256(sha256)
        byte_size = os.path.getsize(path)
        if final_path.is_file():
            return {"asset_id": aid, "sha256": sha256, "byte_size": byte_size, "deduped": True}
        final_dir = self._dir_for_sha256(sha256)
        final_dir.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(prefix=f".{sha256}.", suffix=".tmp",
                                            dir=str(final_dir))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(tmp_fd, "wb") as out, open(path, "rb") as src:
                h = hashlib.sha256()
                while True:
                    block = src.read(1 << 20)
                    if not block:
                        break
                    h.update(block)
                    out.write(block)
                if h.hexdigest() != sha256:          # the file changed while it was copied
                    raise OSError("the file changed while it was being stored")
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp_path, final_path)
            try:
                dir_fd = os.open(str(final_dir), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except (OSError, AttributeError):
                pass
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return {"asset_id": aid, "sha256": sha256, "byte_size": byte_size, "deduped": False}

    def delete_if_unreferenced(self, asset_id_: str, refs: int) -> bool:
        if refs > 0:
            return False
        path = Path(self.path_for(asset_id_))
        if path.is_file():
            path.unlink()
            return True
        return False
