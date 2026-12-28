"""Generic XML -> readable text, stdlib expat only — cg33.

Each element that carries text becomes one `path: text` line (attributes as `tag[name]: value`),
so a data export like `<invoice><customer>Acme</customer>` reads `invoice/customer: Acme` — the
labels stay next to the values, as the JSON reader does.

SAFE BY CONSTRUCTION: a document type declaration with ENTITY definitions is refused before
parsing (the "billion laughs" expansion and external entities both need one), and external
entities are never resolved. A malformed file degrades to its raw text with `parse_error`, like
the JSON/YAML readers: a broken file is still a document.
"""
from __future__ import annotations

import re
import xml.parsers.expat
from typing import List

from .base import ExtractedDoc, normalize_text

_ENTITY_DECL = re.compile(rb"<!ENTITY", re.I)
_MAX_LINES = 200_000
_MAX_DEPTH = 64


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def xml_to_text(data: bytes) -> str:
    if _ENTITY_DECL.search(data[:1 << 20]):
        raise ValueError("the XML declares entities, which are not expanded (unsafe)")
    lines: List[str] = []
    path: List[str] = []
    buf: List[List[str]] = []
    p = xml.parsers.expat.ParserCreate(namespace_separator="}")
    p.SetParamEntityParsing(xml.parsers.expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def refuse(*_a):
        raise ValueError("the XML uses entities, which are not expanded (unsafe)")
    p.EntityDeclHandler = refuse
    p.ExternalEntityRefHandler = lambda *a: 0

    def start(name, attrs):
        tag = _local(name)
        path.append(tag)
        buf.append([])
        if len(lines) < _MAX_LINES:
            for k, v in attrs.items():
                v = " ".join(str(v).split())
                if v:
                    lines.append(f"{'/'.join(path[-3:])}[{_local(k)}]: {v}")

    def end(name):
        text = " ".join("".join(buf.pop()).split()) if buf else ""
        if text and len(lines) < _MAX_LINES:
            lines.append(f"{'/'.join(path[-3:])}: {text}")
        if path:
            path.pop()

    def chars(data):
        if buf and len(path) <= _MAX_DEPTH:
            buf[-1].append(data)

    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CharacterDataHandler = chars
    p.Parse(data, True)
    return "\n".join(lines)


def extract_xml(data: bytes, filename: str) -> ExtractedDoc:
    try:
        return ExtractedDoc(text=normalize_text(xml_to_text(data)), meta={},
                            parser="stdlib-expat", parser_version="1")
    except Exception as e:  # noqa: BLE001 — a broken file is still a document (its raw text)
        raw = normalize_text(data.decode("utf-8", errors="replace"))
        return ExtractedDoc(text=raw, meta={"parse_error": str(e)[:200]},
                            parser="stdlib-expat", parser_version="1")
