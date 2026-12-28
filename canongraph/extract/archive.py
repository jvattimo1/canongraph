"""Zip archives: the archive is a document (its listing) and every file in it is a CHILD — cg33.

`ingest_file` imports each child as its own document (`"<archive doc_id>/<path in archive>"`),
through the same reader and the same failure reporting as a dropped file. The archive's own text is
its listing, so "what was in the data-room zip" is searchable even for entries that could not be
read.

HOSTILE INPUT (a zip is the classic delivery vehicle for a decompression bomb):
  * at most `MAX_ENTRIES` entries are LISTED and `MAX_CHILDREN` become children; the rest are
    reported, not read;
  * an entry larger than `MAX_ENTRY_BYTES`, or whose compression ratio exceeds `MAX_RATIO` (and is
    over `RATIO_FLOOR` bytes), is not decompressed; the archive stops decompressing once
    `MAX_TOTAL_BYTES` have been read in total. Sizes are ENFORCED while reading (a header can lie
    about the uncompressed size), not just checked from the directory;
  * (cg194) children are produced ONE AT A TIME (`ChildStream`): an entry is decompressed when the
    importer asks for it, and the previous one is already gone, so a data room of 5,000 files costs
    the memory of its largest file, not of all of them. A zip dropped by path is opened from that
    path and never read whole. The limits are enforced at that moment, exactly as before;
  * entry names with an absolute path, a drive letter or a `..` component, symbolic links,
    hidden files (`.DS_Store`, `__MACOSX/`) and folders are not children (unsafe or not
    documents); the unsafe ones are reported;
  * an encrypted (password-protected) entry is reported as `encrypted`;
  * nesting is bounded by `ingest_file` (a zip inside a zip inside a zip stops being expanded).
Nothing is ever written to disk: a child is bytes in memory, for as long as it is being read.
"""
from __future__ import annotations

import io
import re
import os
import stat
import zipfile
import zlib
from typing import Callable, Iterator, List, Optional, Union

from .base import Child, ExtractedDoc, NotReadable


# What each limit protects (all are checked while reading, never only from the headers):
MAX_ENTRIES = 20000                    # entries LISTED in the archive's own text and walked: the
                                       # directory of a hostile zip can be made arbitrarily long
MAX_CHILDREN = 5000                    # documents one archive may produce: a data room, not a flood
MAX_ENTRY_BYTES = 1024 * 1024 * 1024   # one entry, decompressed: it is held in memory while read
MAX_TOTAL_BYTES = 20 * 1024 ** 3       # all entries of one dropped file, decompressed in total:
                                       # time and disk the vault would take, not memory (one at a time)
MAX_RATIO = 200                        # compressed:uncompressed above which an entry is a bomb ...
MAX_OFFICE_TOTAL_BYTES = 2 * 1024 ** 3  # one Word / PowerPoint / Excel file or template, all parts
                                       # decompressed: the parsers hold the whole package in memory
RATIO_FLOOR = 1024 * 1024              # ... unless it is small (a sparse spreadsheet compresses 300:1)
OFFICE_RATIO_FLOOR = 100 * 1024 * 1024  # ... or a picture or embedded file in a Word / PowerPoint /
                                       # Excel file: a plain bitmap compresses 1,000:1 and is never
                                       # parsed. The XML parts are, and keep the floor above


def _unsafe(name: str) -> bool:
    n = name.replace("\\", "/")
    if n.startswith("/") or (len(n) > 1 and n[1] == ":"):
        return True
    return any(p == ".." for p in n.split("/"))


def _hidden(name: str) -> bool:
    return any(p.startswith(".") or p == "__MACOSX" for p in name.replace("\\", "/").split("/")
               if p)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


# (an .xlsb keeps its sheets in .bin parts, so .bin alone does not say "embedded")
_NOT_PARSED = re.compile(r"\.(bmp|dib|emf|wmf|tiff?|png|gif|jpe?g|ico|wav|avi)$"
                         r"|/(embeddings|activex|printersettings)/[^/]*\.(bin|ole)$")


def _is_markup(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bool:
    """Does this part hold XML, whatever it is called? A package may name its main part `x.bmp`, and the
    readers follow the package, not the name. Looks at the first 4 KB; unsure counts as XML."""
    try:
        with zf.open(info) as fh:
            head = fh.read(4096).strip(b"\xff\xfe\xef\xbb\xbf\x00 \t\r\n")
    except Exception:  # noqa: BLE001
        return True
    return not head or head.startswith(b"<")


def check_zip_limits(data: Union[bytes, str], what: str = "file") -> None:
    """Refuse an Office file (a zip inside) that would expand past this module's limits, from the
    zip directory alone and before any code reads a part. `data` is the bytes or a file path. Raises
    `NotReadable("archive_limit")`. Bytes that are not a zip are left for the parser to report."""
    try:
        with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data) as zf:
            infos = zf.infolist()
            markup = {i.filename for i in infos[:MAX_ENTRIES]
                      if i.file_size > RATIO_FLOOR and i.file_size > MAX_RATIO * max(1, i.compress_size)
                      and _NOT_PARSED.search(i.filename.lower()) and _is_markup(zf, i)}
    except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, OSError):
        return
    if len(infos) > MAX_ENTRIES:
        raise NotReadable(f"not opened: this {what} lists {len(infos):,} parts, over the limit of "
                          f"{MAX_ENTRIES:,} (a possible zip bomb)", "archive_limit")
    total = 0
    for info in infos:
        total += info.file_size
        ratio = info.file_size / max(1, info.compress_size)
        parsed = info.filename in markup or not _NOT_PARSED.search(info.filename.lower())
        if info.file_size > MAX_ENTRY_BYTES or (
                info.file_size > (RATIO_FLOOR if parsed else OFFICE_RATIO_FLOOR) and ratio > MAX_RATIO):
            raise NotReadable(
                f"not opened: a part of this {what} expands to {_size(info.file_size)} at a "
                f"compression ratio of {ratio:.0f}:1, over the archive limits (a possible zip "
                f"bomb)", "archive_limit")
    if total > MAX_OFFICE_TOTAL_BYTES:
        raise NotReadable(f"not opened: this {what} expands to {_size(total)} in total, over the "
                          f"limit of {_size(MAX_OFFICE_TOTAL_BYTES)} (a possible zip bomb)",
                          "archive_limit")


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, budget: int) -> bytes:
    """One entry's bytes, at most `budget + 1` of them (one over means: larger than allowed)."""
    with zf.open(info) as fh:
        return fh.read(budget + 1)


class ChildStream:
    """The children of a zip, produced lazily and one at a time (cg194).

    Iterating yields `Child` objects in archive order. A readable entry is decompressed when the
    iterator reaches it; nothing keeps it afterwards. Each iteration starts afresh (its own byte
    budget, unless the importer shares one across the dropped file: `shared`), so a stream can be
    walked twice. `len()` is the number of children it will yield,
    known from the directory alone."""

    def __init__(self, opener: Callable[[], zipfile.ZipFile], plan: list,
                 names: Optional[dict] = None):
        self._opener = opener
        self._plan = plan                     # Child (already refused) | int (index of an entry)
        self._names = names or {}             # cg200: index -> the name the listing saw
        # cg200: set by the importer before it walks the stream. `shared` is the byte budget of
        # the whole DROPPED file (a dict whose "bytes" every level of nesting adds to), so a zip
        # inside a zip does not get a fresh `MAX_TOTAL_BYTES` of its own; `refuse()` returns a
        # Child the importer would refuse anyway (too deep, too many documents) or None, and is
        # asked BEFORE an entry is decompressed, so a refused entry is never read.
        self.shared: Optional[dict] = None
        self.refuse: Optional[Callable[[str], Optional[Child]]] = None

    def __len__(self) -> int:
        return len(self._plan)

    def __bool__(self) -> bool:
        return bool(self._plan)

    def __getitem__(self, i):
        return list(self)[i]                  # convenience for tests; materialises everything

    def __iter__(self) -> Iterator[Child]:
        if not any(isinstance(x, int) for x in self._plan):
            yield from self._plan
            return
        try:
            zf = self._opener()
        except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, OSError) as e:
            for x in self._plan:
                yield x if isinstance(x, Child) else Child(
                    name=self._names.get(x, "entry").replace("\\", "/"),
                    reason=f"the zip could not be reopened ({type(e).__name__})",
                    reason_code="damaged")
            return
        with zf:
            infos = zf.infolist()
            acc = self.shared if self.shared is not None else {}
            acc.setdefault("bytes", 0)
            for x in self._plan:
                if isinstance(x, Child):
                    yield x
                    continue
                info = infos[x] if x < len(infos) else None
                if info is None or (x in self._names and info.filename != self._names[x]):
                    # cg200: the archive reopened is not the one listed (changed underneath)
                    yield Child(name=self._names.get(x, "entry").replace("\\", "/"),
                                reason="the zip changed while it was being read",
                                reason_code="damaged")
                    continue
                child = info.filename.replace("\\", "/")
                refused = self.refuse(child) if self.refuse is not None else None
                if refused is not None:
                    yield refused
                    continue
                budget = min(MAX_ENTRY_BYTES, MAX_TOTAL_BYTES - acc["bytes"])
                if budget <= 0:
                    yield Child(name=child, reason=(
                        f"not decompressed: the archive already produced "
                        f"{_size(MAX_TOTAL_BYTES)}"), reason_code="archive_limit")
                    continue
                try:
                    body = _read_entry(zf, info, budget)
                except RuntimeError as e:                   # encrypted, flagged differently
                    yield Child(name=child, reason=f"could not be opened: {e}",
                                reason_code="encrypted")
                    continue
                except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, OSError,
                        NotImplementedError) as e:
                    yield Child(name=child, reason=(
                        f"the entry is damaged inside the zip ({type(e).__name__}: "
                        f"{str(e)[:120]})"), reason_code="damaged")
                    continue
                if len(body) > budget:
                    acc["bytes"] += len(body)
                    del body
                    yield Child(name=child, reason=(
                        "not decompressed: the entry is larger than its header claims and "
                        "exceeds the archive limits (a possible zip bomb)"),
                        reason_code="archive_limit")
                    continue
                acc["bytes"] += len(body)
                out = Child(name=child, data=body)
                del body                  # the stream keeps nothing: the importer owns the bytes
                yield out
                del out


def extract_zip(data: bytes, filename: str) -> ExtractedDoc:
    """A zip that is already bytes in memory (an attachment, an entry of another archive)."""
    return _extract(lambda: zipfile.ZipFile(io.BytesIO(data)), filename)


def extract_zip_path(path: Union[str, Callable[[], str]], filename: str) -> ExtractedDoc:
    """A zip dropped by PATH: opened from the file, never read whole into memory. `path` may be a
    callable giving the path at each opening (cg200: the vault's copy moves from its staged name
    to its final one between the listing and the children)."""
    where = path if callable(path) else (lambda: path)
    return _extract(lambda: zipfile.ZipFile(where()), filename)


def _extract(opener: Callable[[], zipfile.ZipFile], filename: str) -> ExtractedDoc:
    try:
        zf = opener()
        infos = zf.infolist()
    except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, OSError) as e:
        raise NotReadable(f"the zip archive is damaged and cannot be opened ({type(e).__name__}: "
                          f"{str(e)[:120]})", "damaged") from e
    lines: List[str] = []
    plan: list = []
    names: dict = {}
    listed = 0
    indexed = [(n, i) for n, i in enumerate(infos) if not i.is_dir()]
    if not indexed:
        zf.close()
        return ExtractedDoc(text="", meta={"entries": 0}, parser="stdlib-zip",
                            parser_version="1")
    stats = {"entries": len(indexed), "children": 0, "skipped": 0}
    with zf:
        for n, info in indexed:
            name = info.filename
            if listed >= MAX_ENTRIES:
                break
            listed += 1
            lines.append(f"{name} ({_size(info.file_size)})")
            mode = (info.external_attr >> 16) & 0xFFFF
            if _unsafe(name) or stat.S_ISLNK(mode):
                stats["skipped"] += 1
                plan.append(Child(name=os.path.basename(name.replace("\\", "/")) or "entry",
                                  reason="not read: the entry's path is unsafe (absolute, "
                                         "'..' or a link)", reason_code="unsafe_path"))
                continue
            if _hidden(name):
                continue                                     # .DS_Store, __MACOSX/… : not documents
            child = name.replace("\\", "/")
            if len(plan) >= MAX_CHILDREN:
                stats["skipped"] += 1
                plan.append(Child(name=child, reason=(
                    f"not opened: an archive is read for at most {MAX_CHILDREN:,} files; this "
                    f"one is past that — split the zip and import the rest"),
                    reason_code="archive_limit"))
                continue
            if info.flag_bits & 0x1:
                plan.append(Child(name=child, reason="the file is password-protected inside "
                                  "the zip — extract it with the password and import it",
                                  reason_code="encrypted"))
                continue
            ratio = info.file_size / max(1, info.compress_size)
            if info.file_size > MAX_ENTRY_BYTES or (info.file_size > RATIO_FLOOR
                                                    and ratio > MAX_RATIO):
                plan.append(Child(name=child, reason=(
                    f"not decompressed: {_size(info.file_size)} at a compression ratio of "
                    f"{ratio:.0f}:1 exceeds the archive limits (a possible zip bomb)"),
                    reason_code="archive_limit"))
                continue
            plan.append(n)                      # read later, when the importer reaches it
            names[n] = info.filename
    more = len(indexed) - listed
    stats["children"] = sum(1 for c in plan if isinstance(c, int))
    head = f"Archive {os.path.basename(filename)} — {len(indexed)} file{'s' * (len(indexed) != 1)}\n"
    text = head + "".join(f"{ln}\n" for ln in lines)
    if more:
        text += f"[{more} more entries are not listed or read: over the limit of {MAX_ENTRIES}]\n"
        stats["skipped"] += more
    capped = stats["skipped"]
    if len(plan) > MAX_CHILDREN:
        text += (f"[only the first {MAX_CHILDREN} files are imported as documents]\n")
    return ExtractedDoc(text=text, meta={"archive": "zip", **stats,
                                         **({"not_imported": capped} if capped else {})},
                        parser="stdlib-zip", parser_version="1",
                        children=ChildStream(opener, plan, names))
