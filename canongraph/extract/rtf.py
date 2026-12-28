"""Rich Text Format -> plain text, stdlib only — cg33.

RTF is a text format with control words; reading it means keeping the text runs and dropping the
groups that are not body text (font/colour/style tables, document info, pictures, embedded
objects, field instructions, every `{\\*\\...}` ignorable destination). Also used for the RTF
body of an Outlook .msg (canongraph/extract/mail.py), including Outlook's HTML-in-RTF
(`\\fromhtml1`), whose `\\*\\htmltag` groups are ignorable destinations and fall away here too.

Not a renderer: tables become ` | `-separated lines, lists lose their bullets, and anything drawn
(pictures, shapes) is not read.
"""
from __future__ import annotations

import re
from typing import List

from .base import ExtractedDoc, NotReadable, normalize_text

_TOKEN = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|"
                    rb"([\r\n]+)|([^\\{}\r\n]+)", re.S)

# Destinations whose content is not body text.
_SKIP = {
    b"fonttbl", b"colortbl", b"stylesheet", b"info", b"pict", b"object", b"objdata",
    b"themedata", b"colorschememapping", b"latentstyles", b"datastore", b"xmlnstbl",
    b"listtable", b"listoverridetable", b"rsidtbl", b"generator", b"filetbl", b"revtbl",
    b"fldinst", b"header", b"footer", b"headerl", b"headerr", b"headerf", b"footerl",
    b"footerr", b"footerf", b"pgdsctbl", b"mmathPr", b"bkmkstart", b"bkmkend", b"nonshppict",
    b"shppict", b"sp", b"sn", b"sv", b"xe", b"tc", b"txe", b"private", b"pntext", b"pntxtb",
    b"pntxta", b"listtext", b"expandedcolortbl", b"htmltag", b"mhtmltag", b"protusertbl",
}
_NEWLINE = {b"par", b"line", b"row", b"sect", b"page"}
_SPECIAL = {b"tab": "\t", b"emdash": "\u2014", b"endash": "\u2013", b"bullet": "\u2022",
            b"lquote": "\u2018", b"rquote": "\u2019", b"ldblquote": "\u201c",
            b"rdblquote": "\u201d", b"emspace": " ", b"enspace": " ", b"qmspace": " ",
            b"cell": " | ", b"nestcell": " | "}

MAX_RTF_BYTES = 64 * 1024 * 1024


def _codec(cp: int) -> str:
    if cp in (0, 1, 65001):
        return "cp1252" if cp != 65001 else "utf-8"
    return f"cp{cp}"


def rtf_to_text(data: bytes) -> str:
    if len(data) > MAX_RTF_BYTES:
        data = data[:MAX_RTF_BYTES]
    out: List[str] = []
    pending = bytearray()          # \'hh bytes, decoded together (multi-byte code pages)
    codec = "cp1252"
    # group stack entries: (skip, uc)
    stack = [(False, 1)]
    skip, uc = False, 1
    to_skip = 0                    # characters still to drop after a \uN
    first_in_group = False
    star = False

    def flush():
        if pending:
            try:
                out.append(pending.decode(codec, "replace"))
            except LookupError:
                out.append(pending.decode("cp1252", "replace"))
            pending.clear()

    for m in _TOKEN.finditer(data):
        word, arg, hexb, sym, brace, nl, text = m.groups()
        if brace is not None:
            flush()
            if brace == b"{":
                stack.append((skip, uc))
                first_in_group, star = True, False
            else:
                if len(stack) > 1:
                    skip, uc = stack.pop()
                first_in_group = False
            to_skip = 0
            continue
        if nl is not None:
            continue                         # raw line breaks in RTF are not text
        if word is not None:
            was_first = first_in_group
            first_in_group = False
            if was_first and (star or word in _SKIP):
                skip = True
            if skip:
                continue
            if word == b"ansicpg" and arg:
                codec = _codec(int(arg))
                continue
            if word == b"uc" and arg:
                uc = max(0, int(arg))
                continue
            if word == b"u" and arg is not None:
                flush()
                n = int(arg)
                if n < 0:
                    n += 65536
                out.append(chr(n) if n < 0x110000 else "\ufffd")
                to_skip = uc
                continue
            flush()
            if word in _NEWLINE:
                out.append("\n")
            elif word in _SPECIAL:
                out.append(_SPECIAL[word])
            continue
        if sym is not None:
            if sym == b"*":
                if first_in_group:
                    star = True
                    # stays "first": the destination word follows
                continue
            first_in_group = False
            if skip:
                continue
            if sym in (b"\\", b"{", b"}"):
                if to_skip:
                    to_skip -= 1
                    continue
                flush()
                out.append(sym.decode())
            elif sym == b"~":
                flush()
                out.append(" ")
            elif sym == b"_":
                flush()
                out.append("-")
            elif sym in (b"\n", b"\r"):
                flush()
                out.append("\n")
            continue
        if hexb is not None:
            first_in_group = False
            if skip:
                continue
            if to_skip:
                to_skip -= 1
                continue
            pending.append(int(hexb, 16))
            continue
        if text is not None:
            first_in_group = False
            if skip:
                continue
            if to_skip:
                drop = min(to_skip, len(text))
                text = text[drop:]
                to_skip -= drop
            if text:
                flush()
                pending.extend(text)
    flush()
    txt = "".join(out)
    txt = re.sub(r"[ \t]*\| *\n", "\n", txt)        # a row's trailing cell separator
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt.strip("\n") + ("\n" if txt.strip() else "")


def extract_rtf(data: bytes, filename: str) -> ExtractedDoc:
    head = data[:64].lstrip()
    if not head.startswith(b"{\\rtf"):
        raise NotReadable(f"this .rtf file is not Rich Text (it does not start with '{{\\rtf'); "
                          f"it may be damaged or another kind of file renamed", "damaged")
    return ExtractedDoc(text=normalize_text(rtf_to_text(data)), meta={"bytes": len(data)},
                        parser="cg-rtf", parser_version="1")
