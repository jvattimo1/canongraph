"""Email: .eml (RFC 822/MIME, stdlib `email`) and Outlook .msg (a compound file, read with
canongraph/extract/cfb.py) — cg33.

THE EMAIL ITSELF is one document: its headers (From, To, Cc, Date, Subject) and its body (the plain
text part, else the HTML part read as text, else — .msg only — the compressed RTF body). Its
ATTACHMENTS are CHILDREN (`ExtractedDoc.children`): `ingest_file` imports each one as its own
document, so a PDF attached to an email is searchable and citable as that PDF. A message attached
to a message (`message/rfc822`) is a child .eml.

What is NOT read: an attachment of a .msg that is itself an Outlook item (an embedded message
object — reported as a child that was not read, with the reason), S/MIME-encrypted bodies, and
inline images without a file name (signatures, logos), which are counted in `meta`.

Why not `extract-msg`: it is GPL, which the frozen app cannot ship; the .msg property layout
([MS-OXMSG]) is small and documented.
"""
from __future__ import annotations

import datetime as _dt
import email
import email.policy
import os
import re
import struct
from typing import Dict, List, Optional, Tuple

from .base import Child, ExtractedDoc, NotReadable, normalize_text

MAX_ATTACHMENTS = 100


def _header_block(fields: List[Tuple[str, str]]) -> str:
    return "".join(f"{k}: {' '.join(v.split())}\n" for k, v in fields if v and v.strip())


def _html_text(html: str) -> str:
    from .html import extract_html
    return extract_html(html.encode("utf-8"), "body.html").text


def _unique(name: str, seen: Dict[str, int]) -> str:
    name = _safe_name(name)
    n = seen.get(name.lower(), 0)
    seen[name.lower()] = n + 1
    if not n:
        return name
    stem, ext = os.path.splitext(name)
    return f"{stem} ({n + 1}){ext}"


def _safe_name(name: str) -> str:
    """An attachment's file name as a single, harmless path component."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f]", "", name).strip().lstrip(".")
    return name[:200] or "attachment"


# ── .eml ─────────────────────────────────────────────────────────────────────────────────────

def extract_eml(data: bytes, filename: str) -> ExtractedDoc:
    if not data.strip():
        raise NotReadable("the email file is empty", "empty_file")
    msg = email.message_from_bytes(data, policy=email.policy.default)
    if not msg.keys():
        raise NotReadable("this .eml file has no email headers — it may be damaged or another "
                          "kind of file renamed", "damaged")
    fields = [(k, str(msg.get(k, "") or "")) for k in ("From", "To", "Cc", "Date", "Subject")]
    head = _header_block(fields)
    body, body_kind = "", ""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:  # noqa: BLE001 — a malformed MIME tree: fall back to the raw payload
        part = None
    if part is not None:
        try:
            content = part.get_content()
        except Exception:  # noqa: BLE001 — unknown charset etc.
            raw = part.get_payload(decode=True) or b""
            content = raw.decode("utf-8", "replace")
        if isinstance(content, bytes):
            content = content.decode("utf-8", "replace")
        body_kind = part.get_content_subtype()
        body = _html_text(content) if body_kind == "html" else content
    children: List[Child] = []
    seen: Dict[str, int] = {}
    unnamed = 0
    try:
        attachments = list(msg.iter_attachments())
    except Exception:  # noqa: BLE001
        attachments = []
    for att in attachments:
        if len(children) >= MAX_ATTACHMENTS:
            children.append(Child(name="(more attachments)", reason=(
                f"only the first {MAX_ATTACHMENTS} attachments of one email are imported"),
                reason_code="archive_limit"))
            break
        ctype = att.get_content_type()
        name = att.get_filename()
        if ctype == "message/rfc822":
            inner = att.get_payload()
            inner = inner[0] if isinstance(inner, list) and inner else inner
            try:
                payload = inner.as_bytes() if hasattr(inner, "as_bytes") else b""
            except Exception:  # noqa: BLE001
                payload = b""
            subj = str(getattr(inner, "get", lambda *_: "")("Subject", "") or "message")
            children.append(Child(name=_unique(name or f"{subj[:80]}.eml", seen), data=payload))
            continue
        if not name:
            unnamed += 1
            continue
        try:
            payload = att.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            payload = b""
        children.append(Child(name=_unique(name, seen), data=payload))
    text = head + ("\n" + normalize_text(body).strip() + "\n" if body.strip() else "")
    if children:
        text += "\nAttachments:\n" + "".join(f"- {c.name}\n" for c in children)
    meta = {"email": True, "body": body_kind or None, "attachments": len(children)}
    if unnamed:
        meta["inline_parts_unread"] = unnamed
    return ExtractedDoc(text=normalize_text(text), meta=meta, parser="stdlib-email",
                        parser_version="1", children=children)


# ── .msg ─────────────────────────────────────────────────────────────────────────────────────

_PT_UNICODE, _PT_STRING8, _PT_BINARY, _PT_OBJECT = 0x001F, 0x001E, 0x0102, 0x000D


def _prop(cf, storage: str, pid: int) -> Optional[bytes]:
    for t in (_PT_UNICODE, _PT_STRING8, _PT_BINARY):
        path = f"{storage}/__substg1.0_{pid:04X}{t:04X}" if storage else \
            f"__substg1.0_{pid:04X}{t:04X}"
        if cf.exists(path):
            try:
                raw = cf.read(path)
            except Exception:  # noqa: BLE001 — a damaged property stream: treat as absent
                return None
            return raw if t == _PT_BINARY else (
                raw.decode("utf-16-le", "replace") if t == _PT_UNICODE
                else raw.decode("cp1252", "replace")).rstrip("\x00").encode("utf-8")
    return None


def _str(cf, storage: str, pid: int) -> str:
    v = _prop(cf, storage, pid)
    return v.decode("utf-8", "replace") if v else ""


def _fixed_props(cf, storage: str, header: int) -> Dict[int, bytes]:
    """`{property id: 8 value bytes}` from a `__properties_version1.0` stream."""
    path = f"{storage}/__properties_version1.0" if storage else "__properties_version1.0"
    out: Dict[int, bytes] = {}
    if not cf.exists(path):
        return out
    raw = cf.read(path)
    for off in range(header, len(raw) - 15, 16):
        _ptype, pid = struct.unpack_from("<HH", raw, off)
        out[pid] = raw[off + 8:off + 16]
    return out


def _filetime(v: Optional[bytes]) -> str:
    if not v or len(v) < 8:
        return ""
    ft = struct.unpack("<Q", v[:8])[0]
    if not ft:
        return ""
    try:
        return (_dt.datetime(1601, 1, 1, tzinfo=_dt.timezone.utc)
                + _dt.timedelta(microseconds=ft // 10)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    except (OverflowError, ValueError):
        return ""


_LZFU_PREBUF = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss "
                b"\\fmodern \\fscript \\fdecor MS Sans SerifSymbolArialTimes New RomanCourier"
                b"{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab"
                b"\\tx")


def decompress_rtf(data: bytes) -> bytes:
    """[MS-OXRTFCP] — the compressed RTF body of an Outlook item."""
    if len(data) < 16:
        raise ValueError("compressed RTF too short")
    comp_size, raw_size, magic, _crc = struct.unpack_from("<IIII", data, 0)
    body = data[16:4 + comp_size] if comp_size >= 12 else data[16:]
    if magic == 0x414C454D:                     # "MELA": stored uncompressed
        return body[:raw_size]
    if magic != 0x75465A4C:                     # "LZFu"
        raise ValueError("unknown compressed RTF type")
    dic = bytearray(4096)
    dic[:len(_LZFU_PREBUF)] = _LZFU_PREBUF
    wpos = len(_LZFU_PREBUF)
    out = bytearray()
    i, n = 0, len(body)
    limit = min(max(raw_size, 0), 64 * 1024 * 1024) or 64 * 1024 * 1024
    while i < n and len(out) < limit:
        ctrl = body[i]
        i += 1
        for bit in range(8):
            if i >= n:
                break
            if ctrl & (1 << bit):
                if i + 1 >= n:
                    i = n
                    break
                tok = (body[i] << 8) | body[i + 1]
                i += 2
                off, ln = tok >> 4, (tok & 0xF) + 2
                if off == wpos:
                    return bytes(out)
                for k in range(ln):
                    b = dic[(off + k) % 4096]
                    out.append(b)
                    dic[wpos] = b
                    wpos = (wpos + 1) % 4096
            else:
                b = body[i]
                i += 1
                out.append(b)
                dic[wpos] = b
                wpos = (wpos + 1) % 4096
    return bytes(out)


def extract_msg(data: bytes, filename: str) -> ExtractedDoc:
    from .cfb import CfbError, is_cfb, open_cfb
    if not is_cfb(data):
        raise NotReadable("this .msg file is not an Outlook message (it is not an OLE compound "
                          "file) — it may be damaged or another kind of file renamed", "damaged")
    try:
        cf = open_cfb(data)
    except CfbError as e:
        raise NotReadable(f"the Outlook message is damaged: {e}", "damaged") from e
    if not cf.exists("__properties_version1.0") and not any(
            e.name.lower().startswith("__substg1.0_") for e in cf.listdir()):
        raise NotReadable("this .msg file is a compound file but not an Outlook message",
                          "damaged")
    fixed = _fixed_props(cf, "", 32)
    sender = _str(cf, "", 0x0C1A)
    sender_addr = _str(cf, "", 0x5D01) or _str(cf, "", 0x0C1F)
    frm = f"{sender} <{sender_addr}>" if sender and sender_addr and "@" in sender_addr \
        else (sender or sender_addr)
    fields = [("From", frm), ("To", _str(cf, "", 0x0E04)), ("Cc", _str(cf, "", 0x0E03)),
              ("Date", _filetime(fixed.get(0x0039)) or _filetime(fixed.get(0x0E06))),
              ("Subject", _str(cf, "", 0x0037))]
    body, body_kind = _str(cf, "", 0x1000), "plain"
    if not body.strip():
        html = _prop(cf, "", 0x1013)
        if html:
            body, body_kind = _html_text(html.decode("utf-8", "replace")), "html"
    if not body.strip():
        rtf = _prop(cf, "", 0x1009)
        if rtf:
            try:
                from .rtf import rtf_to_text
                body, body_kind = rtf_to_text(decompress_rtf(rtf)), "rtf"
            except Exception:  # noqa: BLE001 — the headers are still the message
                body = ""
    children: List[Child] = []
    seen: Dict[str, int] = {}
    atts = sorted((e for e in cf.listdir() if e.name.lower().startswith("__attach_version1.0_")
                   and e.kind == 1), key=lambda e: e.name)
    for e in atts:
        if len(children) >= MAX_ATTACHMENTS:
            children.append(Child(name="(more attachments)", reason=(
                f"only the first {MAX_ATTACHMENTS} attachments of one email are imported"),
                reason_code="archive_limit"))
            break
        st = e.name
        name = _str(cf, st, 0x3707) or _str(cf, st, 0x3704) or _str(cf, st, 0x3001)
        if cf.exists(f"{st}/__substg1.0_3701000D"):
            children.append(Child(name=_unique(name or "attached message.msg", seen), reason=(
                "an Outlook item attached inside this message is not opened — save it from "
                "Outlook as its own .msg file and import that"), reason_code="unsupported_type"))
            continue
        payload = _prop(cf, st, 0x3701)
        if payload is None:
            continue                       # a link or reference attachment: no bytes to read
        children.append(Child(name=_unique(name or "attachment", seen), data=payload))
    text = _header_block(fields) + ("\n" + normalize_text(body).strip() + "\n"
                                    if body.strip() else "")
    if children:
        text += "\nAttachments:\n" + "".join(f"- {c.name}\n" for c in children)
    return ExtractedDoc(text=normalize_text(text),
                        meta={"email": True, "body": body_kind if body.strip() else None,
                              "attachments": len(children)},
                        parser="cg-msg", parser_version="1", children=children)
