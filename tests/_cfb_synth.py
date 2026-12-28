"""Synthetic OLE compound files for the cg33 file-type tests — legacy .xls / .ppt, Outlook .msg,
password-protected Office files — built from the published specs ([MS-CFB], [MS-XLS], [MS-PPT],
[MS-OXMSG]), with no fixture of anyone's document.

`make_cfb` writes a version-3 compound file (512-byte sectors) with a real mini stream for the
streams under 4096 bytes, exactly as Office lays them out, so the reader's mini-FAT path is
exercised and not only the regular-sector one.
"""
import struct
from typing import Dict, List, Optional, Tuple

_END, _FREE, _FATSECT = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
_NONE = 0xFFFFFFFF


def make_cfb(streams: Dict[str, bytes]) -> bytes:
    """`{"Storage/Stream": bytes}` -> compound-file bytes."""
    ss, mss, cutoff = 512, 64, 4096
    # directory: index 0 is the root; storages are created from the paths
    nodes: List[dict] = [{"name": "Root Entry", "kind": 5, "children": [], "data": None}]
    index: Dict[str, int] = {"": 0}
    for path in sorted(streams):
        parts = path.split("/")
        parent = ""
        for depth, part in enumerate(parts):
            key = "/".join(parts[:depth + 1])
            if key not in index:
                is_stream = depth == len(parts) - 1
                nodes.append({"name": part, "kind": 2 if is_stream else 1, "children": [],
                              "data": streams[path] if is_stream else None})
                index[key] = len(nodes) - 1
                nodes[index[parent]]["children"].append(index[key])
            parent = key
    # mini stream for small streams, regular sectors for the rest
    mini = bytearray()
    minifat: List[int] = []
    big: List[Tuple[int, bytes]] = []
    for i, n in enumerate(nodes):
        if n["kind"] != 2:
            continue
        d = n["data"]
        if len(d) < cutoff:
            start = len(mini) // mss
            count = max(1, -(-len(d) // mss)) if d else 0
            n["start"] = start if count else _END
            for k in range(count):
                minifat.append(start + k + 1 if k < count - 1 else _END)
            mini += d.ljust(count * mss, b"\0")
        else:
            big.append((i, d))
    dir_bytes_len = len(nodes) * 128
    n_dir = -(-dir_bytes_len // ss)
    n_minifat = -(-len(minifat) * 4 // ss) if minifat else 0
    n_mini = -(-len(mini) // ss) if mini else 0
    n_big = sum(-(-len(d) // ss) for _, d in big)
    n_fat = 1
    while True:
        total = n_fat + n_dir + n_minifat + n_mini + n_big
        if n_fat * (ss // 4) >= total:
            break
        n_fat += 1
    assert n_fat <= 109
    fat = [_FREE] * (n_fat * (ss // 4))
    sec = 0
    for _ in range(n_fat):
        fat[sec] = _FATSECT
        sec += 1

    def chain(count: int) -> int:
        nonlocal sec
        if count == 0:
            return _END
        first = sec
        for k in range(count):
            fat[sec] = sec + 1 if k < count - 1 else _END
            sec += 1
        return first
    dir_start = chain(n_dir)
    minifat_start = chain(n_minifat)
    mini_start = chain(n_mini)
    for i, d in big:
        nodes[i]["start"] = chain(-(-len(d) // ss))
    nodes[0]["start"] = mini_start if mini else _END
    nodes[0]["size"] = len(mini)
    # siblings: a right-leaning chain under each storage
    for n in nodes:
        n.setdefault("left", _NONE)
        n.setdefault("right", _NONE)
        n.setdefault("child", _NONE)
    for n in nodes:
        kids = n["children"]
        if kids:
            n["child"] = kids[0]
            for a, b in zip(kids, kids[1:]):
                nodes[a]["right"] = b
    dir_raw = bytearray()
    for n in nodes:
        name = n["name"].encode("utf-16-le")[:62]
        e = bytearray(128)
        e[:len(name)] = name
        struct.pack_into("<HBB", e, 64, len(name) + 2, n["kind"], 1)
        struct.pack_into("<III", e, 68, n["left"], n["right"], n["child"])
        size = len(n["data"]) if n["kind"] == 2 else n.get("size", 0)
        struct.pack_into("<IQ", e, 116, n.get("start", _END) if (n["kind"] != 1) else 0, size)
        dir_raw += e
    header = bytearray(512)
    header[:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<HHHHH", header, 0x18, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIII", header, 0x2C, n_fat, dir_start, 0, cutoff,
                     minifat_start if minifat else _END, n_minifat, _END, 0)
    difat = list(range(n_fat)) + [_FREE] * (109 - n_fat)
    struct.pack_into("<109I", header, 0x4C, *difat)
    body = bytearray()
    body += struct.pack(f"<{len(fat)}I", *fat)
    body += bytes(dir_raw).ljust(n_dir * ss, b"\0")
    if minifat:
        body += struct.pack(f"<{len(minifat)}I", *minifat).ljust(n_minifat * ss, b"\xff")
    if mini:
        body += bytes(mini).ljust(n_mini * ss, b"\0")
    for _, d in big:
        body += d.ljust(-(-len(d) // ss) * ss, b"\0")
    return bytes(header) + bytes(body)


# ── BIFF8 (.xls) ─────────────────────────────────────────────────────────────────────────────

def _rec(rt: int, body: bytes) -> bytes:
    return struct.pack("<HH", rt, len(body)) + body


def _xlstr(s: str, cch_size: int = 2) -> bytes:
    raw = s.encode("utf-16-le")
    cch = struct.pack("<B", len(s)) if cch_size == 1 else struct.pack("<H", len(s))
    return cch + b"\x01" + raw


def make_xls(sheets: Dict[str, List[List[object]]], *, encrypted: bool = False,
             biff5: bool = False) -> bytes:
    """A BIFF8 workbook: strings as LABELSST (shared strings), ints as RK, floats as NUMBER,
    one value as a FORMULA with a cached string result, and a DATE cell (format 14)."""
    strings: List[str] = []
    for rows in sheets.values():
        for row in rows:
            for v in row:
                if isinstance(v, str) and v not in strings:
                    strings.append(v)
    sst = struct.pack("<II", len(strings), len(strings)) + b"".join(_xlstr(s) for s in strings)
    bof = _rec(0x0809, struct.pack("<HHHHII", 0x0500 if biff5 else 0x0600, 0x0005, 0, 0, 0, 0))
    xfs = b"".join(_rec(0x00E0, struct.pack("<HHH", 0, 14 if k == 1 else 0, 0) + b"\0" * 14)
                   for k in range(2))
    glob_head = bof + (_rec(0x002F, b"\0" * 6) if encrypted else b"") + xfs
    sheet_bodies = []
    for rows in sheets.values():
        cells = b""
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                if v is None:
                    continue
                if isinstance(v, str) and v.startswith("="):
                    cells += _rec(0x0006, struct.pack("<HHH", r, c, 0)
                                  + b"\x00\x00\x00\x00\x00\x00\xff\xff" + b"\0" * 6)
                    cells += _rec(0x0207, _xlstr(v[1:]))
                elif isinstance(v, str):
                    cells += _rec(0x00FD, struct.pack("<HHHI", r, c, 0, strings.index(v)))
                elif isinstance(v, tuple) and v[0] == "date":
                    cells += _rec(0x0203, struct.pack("<HHHd", r, c, 1, float(v[1])))
                elif isinstance(v, int):
                    cells += _rec(0x027E, struct.pack("<HHHI", r, c, 0, (v << 2) | 0x02))
                else:
                    cells += _rec(0x0203, struct.pack("<HHHd", r, c, 0, float(v)))
        sheet_bodies.append(_rec(0x0809, struct.pack("<HHHHII", 0x0600, 0x0010, 0, 0, 0, 0))
                            + cells + _rec(0x000A, b""))
    names = list(sheets)
    bs_len = sum(4 + 8 + len(n) * 2 for n in names)
    glob_len = len(glob_head) + bs_len + len(_rec(0x00FC, sst)) + 4
    out_bs = b""
    off = glob_len
    for n, body in zip(names, sheet_bodies):
        out_bs += _rec(0x0085, struct.pack("<IBB", off, 0, 0) + _xlstr(n, 1))
        off += len(body)
    stream = glob_head + out_bs + _rec(0x00FC, sst) + _rec(0x000A, b"") + b"".join(sheet_bodies)
    return make_cfb({"Workbook": stream})


# ── PowerPoint (.ppt) ────────────────────────────────────────────────────────────────────────

def _atom(rtype: int, body: bytes, inst: int = 0) -> bytes:
    return struct.pack("<HHI", (inst << 4) | 0x0, rtype, len(body)) + body


def _container(rtype: int, body: bytes, inst: int = 0) -> bytes:
    return struct.pack("<HHI", (inst << 4) | 0xF, rtype, len(body)) + body


def make_ppt(slides: List[List[str]], master_text: str = "Click to edit Master title style",
             notes: Optional[List[str]] = None) -> bytes:
    """A DocumentContainer with a SlideListWithText (one SlidePersistAtom + text atoms per slide),
    a MainMaster with placeholder text (which must NOT be read) and optional notes."""
    slwt = b""
    for texts in slides:
        slwt += _atom(0x03F3, b"\0" * 20)
        for t in texts:
            slwt += _atom(0x0FA0, t.encode("utf-16-le"))
    doc = _container(0x0FF0, slwt, inst=0)
    if notes:
        nl = b""
        for t in notes:
            nl += _atom(0x03F3, b"\0" * 20) + _atom(0x0FA8, t.encode("cp1252"))
        doc += _container(0x0FF0, nl, inst=2)
    stream = _container(0x03E8, doc)
    stream += _container(0x03F8, _atom(0x0FA0, master_text.encode("utf-16-le")))
    return make_cfb({"PowerPoint Document": stream, "Current User": b"\0" * 20})


# ── Outlook (.msg) ───────────────────────────────────────────────────────────────────────────

def _u(s: str) -> bytes:
    return s.encode("utf-16-le")


def make_msg(subject: str, body: str, sender: str, to: str,
             attachments: List[Tuple[str, bytes]] = (), rtf_only: Optional[bytes] = None) -> bytes:
    """A minimal Outlook message: subject, sender, To, a plain (or only a compressed-RTF) body and
    attachments as `__attach_version1.0_#N` storages."""
    s: Dict[str, bytes] = {
        "__properties_version1.0": b"\0" * 32,
        "__substg1.0_0037001F": _u(subject),
        "__substg1.0_0C1A001F": _u(sender),
        "__substg1.0_0E04001F": _u(to),
    }
    if rtf_only is not None:
        s["__substg1.0_10090102"] = (struct.pack("<IIII", len(rtf_only) + 12, len(rtf_only),
                                                 0x414C454D, 0) + rtf_only)
    else:
        s["__substg1.0_1000001F"] = _u(body)
    for k, (name, data) in enumerate(attachments):
        st = f"__attach_version1.0_#{k:08X}"
        s[f"{st}/__properties_version1.0"] = b"\0" * 8
        s[f"{st}/__substg1.0_3707001F"] = _u(name)
        s[f"{st}/__substg1.0_37010102"] = data
    return make_cfb(s)


def make_encrypted_office() -> bytes:
    """What a password-protected .docx/.xlsx/.pptx really is: a compound file holding
    `EncryptionInfo` + `EncryptedPackage`, not a zip."""
    return make_cfb({"EncryptionInfo": b"\x04\x00\x04\x00" + b"\0" * 60,
                     "EncryptedPackage": b"\0" * 5000})


# ── Word 97-2003 (.doc) ──────────────────────────────────────────────────────────────────────

def make_doc(text: str, *, encrypted: bool = False, nfib: int = 0x00C1,
             compressed: bool = False) -> bytes:
    """A Word 97 binary document: a FIB (FibBase, FibRgW97, FibRgLw97 with ccpText, FibRgFcLcb97
    with fcClx/lcbClx), the text as ONE piece (UTF-16, or 8-bit "compressed"), and the CLX's
    piece table in the 1Table stream. `\\r` ends a paragraph, as in Word."""
    fib = bytearray(32)
    flags = 0x0200 | (0x0100 if encrypted else 0)
    struct.pack_into("<HHHHH", fib, 0, 0xA5EC, nfib, 0, 0x0409, 0)
    struct.pack_into("<H", fib, 0x0A, flags)
    fib += struct.pack("<H", 14) + b"\0" * 28
    rglw = bytearray(88)
    struct.pack_into("<I", rglw, 12, len(text))                      # ccpText
    fib += struct.pack("<H", 22) + rglw
    n_fclcb = 93
    fclcb_off = len(fib) + 2
    fib += struct.pack("<H", n_fclcb) + b"\0" * (n_fclcb * 8)
    fib = fib.ljust(1024, b"\0")
    fc = len(fib)
    body = text.encode("cp1252") if compressed else text.encode("utf-16-le")
    word = bytes(fib) + body
    plc = struct.pack("<II", 0, len(text))
    fc_field = (fc * 2) | 0x40000000 if compressed else fc
    plc += struct.pack("<HIH", 0, fc_field, 0)
    clx = b"\x02" + struct.pack("<I", len(plc)) + plc
    table = b"\0" * 16 + clx
    word = bytearray(word)
    struct.pack_into("<II", word, fclcb_off + 33 * 8, 16, len(clx))
    return make_cfb({"WordDocument": bytes(word), "1Table": table})
