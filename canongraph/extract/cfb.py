"""A small, read-only reader for OLE Compound File Binary containers (MS-CFB) — cg33.

WHY IT EXISTS. The legacy Office formats (.doc, .xls, .ppt) and Outlook's .msg are all CFB
containers: a tiny FAT file system inside one file. The usual Python reader (`olefile`, BSD) is not
installed in the app's environment, and the .msg library people reach for (`extract-msg`) is GPL,
which the frozen app cannot ship. The container format itself is small and fully documented
([MS-CFB]), so this module reads it with the stdlib: header, DIFAT, FAT, mini FAT, the directory
tree and stream bytes. Nothing is written, nothing is executed (VBA projects and OLE objects are
just streams nobody reads).

HOSTILE INPUT. Every chain walk is bounded by the number of sectors the file can hold and stops at
a repeated sector (a FAT cycle is the classic way to hang a naive reader); every stream read is
capped (`max_stream`); directory walks are bounded and cycle-safe. Malformed containers raise
`CfbError` (a ValueError), which `ingest_file` reports as a permanent `damaged`.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREESECT, _ENDOFCHAIN, _FATSECT, _DIFSECT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFC
_NOSTREAM = 0xFFFFFFFF
_MAX_ENTRIES = 50_000
DEFAULT_MAX_STREAM = 256 * 1024 * 1024


class CfbError(ValueError):
    """Not a readable compound file. PERMANENT: the same bytes fail the same way."""
    reason_code = "damaged"


def is_cfb(data: bytes) -> bool:
    return data[:8] == MAGIC


@dataclass
class Entry:
    name: str
    kind: int                 # 1 storage, 2 stream, 5 root
    start: int
    size: int
    left: int
    right: int
    child: int
    children: Dict[str, "Entry"] = field(default_factory=dict)   # lower-cased name -> entry


class CompoundFile:
    def __init__(self, data: bytes, max_stream: int = DEFAULT_MAX_STREAM):
        if not is_cfb(data):
            raise CfbError("not an OLE compound file (wrong signature)")
        if len(data) < 512:
            raise CfbError("the compound file is truncated (shorter than its header)")
        self.data = data
        self.max_stream = max_stream
        (major, byte_order, sec_shift, mini_shift) = struct.unpack_from("<HHHH", data, 0x1A)
        if byte_order != 0xFFFE or sec_shift not in (9, 12) or mini_shift != 6:
            raise CfbError("the compound file header is damaged")
        self.sector_size = 1 << sec_shift
        self.mini_size = 1 << mini_shift
        (n_fat, first_dir, _tx, self.cutoff, first_minifat, n_minifat, first_difat,
         n_difat) = struct.unpack_from("<IIIIIIII", data, 0x2C)
        self.n_sectors = max(0, -(-(len(data) - self.sector_size) // self.sector_size))
        # DIFAT: the header's 109 entries, then a chain of DIFAT sectors.
        difat = [x for x in struct.unpack_from("<109I", data, 0x4C)]
        per = self.sector_size // 4 - 1
        sec, seen = first_difat, set()
        for _ in range(min(n_difat, self.n_sectors)):
            if sec in (_ENDOFCHAIN, _FREESECT) or sec in seen:
                break
            seen.add(sec)
            body = self._sector(sec)
            vals = struct.unpack_from(f"<{per + 1}I", body)
            difat.extend(vals[:per])
            sec = vals[per]
        fat: List[int] = []
        for s in difat[:max(n_fat, 0) or len(difat)]:
            if s in (_FREESECT, _ENDOFCHAIN):
                continue
            body = self._sector(s)
            fat.extend(struct.unpack_from(f"<{self.sector_size // 4}I", body))
        if not fat:
            raise CfbError("the compound file has no allocation table")
        self.fat = fat
        dir_bytes = self._chain_bytes(first_dir, self.fat, self._sector, self.sector_size)
        self._entries: List[Entry] = []
        for off in range(0, min(len(dir_bytes), _MAX_ENTRIES * 128), 128):
            raw = dir_bytes[off:off + 128]
            if len(raw) < 128:
                break
            nlen = struct.unpack_from("<H", raw, 64)[0]
            name = raw[:max(0, min(nlen, 64) - 2)].decode("utf-16-le", "replace")
            kind = raw[66]
            left, right, child = struct.unpack_from("<III", raw, 68)
            start = struct.unpack_from("<I", raw, 116)[0]
            size = struct.unpack_from("<Q", raw, 120)[0]
            if self.sector_size == 512:
                size &= 0xFFFFFFFF          # v3 files: the high half is undefined
            self._entries.append(Entry(name, kind, start, size, left, right, child))
        if not self._entries or self._entries[0].kind != 5:
            raise CfbError("the compound file has no root directory")
        self.root = self._entries[0]
        self.minifat: List[int] = []
        if n_minifat and first_minifat not in (_ENDOFCHAIN, _FREESECT):
            mf = self._chain_bytes(first_minifat, self.fat, self._sector, self.sector_size)
            self.minifat = list(struct.unpack_from(f"<{len(mf) // 4}I", mf))
        self._ministream: Optional[bytes] = None
        self._build_tree()

    # ── low level ──────────────────────────────────────────────────────────────────────────
    def _sector(self, n: int) -> bytes:
        off = (n + 1) * self.sector_size
        if n >= self.n_sectors:
            raise CfbError(f"the compound file is truncated (sector {n} is past its end)")
        body = self.data[off:off + self.sector_size]
        if len(body) < self.sector_size:
            body = body + b"\0" * (self.sector_size - len(body))   # a short final sector
        return body

    def _chain_bytes(self, start: int, fat: List[int], getter, unit: int,
                     size: Optional[int] = None) -> bytes:
        out = bytearray()
        sec, seen = start, set()
        limit = size if size is not None else self.max_stream
        while sec not in (_ENDOFCHAIN, _FREESECT) and len(out) < limit:
            if sec in seen or sec >= len(fat):
                # a cycle (the classic way to hang a naive reader) or a pointer past the table
                raise CfbError("the compound file's allocation chain is damaged")
            seen.add(sec)
            out += getter(sec)
            sec = fat[sec]
        if size is not None:
            if len(out) < size:
                raise CfbError("the compound file is truncated (a stream ends early)")
            return bytes(out[:size])
        return bytes(out)

    def _mini_sector(self, n: int) -> bytes:
        if self._ministream is None:
            self._ministream = self._chain_bytes(self.root.start, self.fat, self._sector,
                                                 self.sector_size, min(self.root.size,
                                                                       len(self.data)))
        off = n * self.mini_size
        if off + self.mini_size > len(self._ministream) + self.mini_size:
            raise CfbError("the compound file's mini stream is damaged")
        return self._ministream[off:off + self.mini_size].ljust(self.mini_size, b"\0")

    def _build_tree(self) -> None:
        visited = set()

        def attach(parent: Entry, idx: int, depth: int = 0) -> None:
            stack = [idx]
            while stack:
                i = stack.pop()
                if i == _NOSTREAM or i >= len(self._entries) or i in visited:
                    continue
                visited.add(i)
                e = self._entries[i]
                parent.children[e.name.lower()] = e
                stack.extend((e.left, e.right))
                if e.kind in (1, 5) and depth < 32:
                    attach(e, e.child, depth + 1)
        visited.add(0)
        attach(self.root, self.root.child)

    # ── public ────────────────────────────────────────────────────────────────────────────
    def entry(self, path: str) -> Optional[Entry]:
        e = self.root
        for part in [p for p in path.split("/") if p]:
            e = e.children.get(part.lower())
            if e is None:
                return None
        return e

    def exists(self, path: str) -> bool:
        return self.entry(path) is not None

    def listdir(self, path: str = "") -> List[Entry]:
        e = self.entry(path)
        return list(e.children.values()) if e is not None else []

    def read(self, path: str) -> bytes:
        e = self.entry(path)
        if e is None or e.kind != 2:
            raise KeyError(path)
        size = min(e.size, self.max_stream)
        if size > len(self.data) * 2 + 4096:
            raise CfbError("a stream claims to be larger than the file")
        if size < self.cutoff:
            return self._chain_bytes(e.start, self.minifat, self._mini_sector, self.mini_size,
                                     size)
        return self._chain_bytes(e.start, self.fat, self._sector, self.sector_size, size)


def open_cfb(data: bytes, max_stream: int = DEFAULT_MAX_STREAM) -> CompoundFile:
    try:
        return CompoundFile(data, max_stream=max_stream)
    except CfbError:
        raise
    except (struct.error, IndexError, UnicodeDecodeError, MemoryError) as e:
        raise CfbError(f"the compound file is damaged ({type(e).__name__})") from e


def is_encrypted_ooxml(data: bytes) -> bool:
    """A password-protected .docx/.xlsx/.pptx is NOT a zip: Office wraps the encrypted package in a
    compound file with an `EncryptedPackage` stream."""
    if not is_cfb(data):
        return False
    try:
        cf = open_cfb(data)
    except CfbError:
        return False
    return cf.exists("EncryptedPackage") or cf.exists("EncryptionInfo")
