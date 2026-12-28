"""Test helpers (cg33): Office packages with ONE damaged part, made in memory.

`corrupt_crc` flips the stored CRC-32 of one member (central directory and local header) while
leaving its bytes intact — exactly the shape of the real failure ("Bad CRC-32 for file
'ppt/fonts/font1.fntdata'"): zipfile reads the member, computes its CRC and refuses it.
"""
import io
import struct
import zipfile

FONT_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/font"
IMAGE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"


def corrupt_crc(data: bytes, member: str) -> bytes:
    buf = bytearray(data)
    sig = b"PK\x01\x02"
    i = buf.find(sig)
    while i != -1:
        nlen = struct.unpack_from("<H", buf, i + 28)[0]
        if bytes(buf[i + 46:i + 46 + nlen]).decode() == member:
            crc = struct.unpack_from("<I", buf, i + 16)[0]
            struct.pack_into("<I", buf, i + 16, crc ^ 0xDEADBEEF)
            off = struct.unpack_from("<I", buf, i + 42)[0]
            struct.pack_into("<I", buf, off + 14, crc ^ 0xDEADBEEF)
            return bytes(buf)
        i = buf.find(sig, i + 4)
    raise KeyError(member)


def add_part(data: bytes, name: str, body: bytes, rels_part: str, rel_type: str, target: str,
             ext: str, ctype: str) -> bytes:
    """`data` with one more part, referenced from `rels_part` (so a reader loads it)."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in zin.infolist():
            b = zin.read(it.filename)
            if it.filename == "[Content_Types].xml" and f'Extension="{ext}"'.encode() not in b:
                b = b.replace(b"<Default ", f'<Default Extension="{ext}" ContentType="{ctype}"/>'
                              f'<Default '.encode(), 1)
            if it.filename == rels_part:
                b = b.replace(b"</Relationships>",
                              f'<Relationship Id="rIdCG33" Type="{rel_type}" Target="{target}"/>'
                              f'</Relationships>'.encode())
            z.writestr(it, b)
        z.writestr(name, body)
    return out.getvalue()


def pptx_bytes(title="Quarterly review", body="Revenue grew 12% in Q3") -> bytes:
    import pptx
    p = pptx.Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = title
    s.placeholders[1].text = body
    b = io.BytesIO()
    p.save(b)
    return b.getvalue()


def docx_bytes(text="The vendor renewed the contract in March.") -> bytes:
    import docx
    d = docx.Document()
    d.add_paragraph(text)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def xlsx_bytes() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Revenue"
    ws.append(["Region", "Revenue"])
    ws.append(["North", 120])
    ws.append(["South", 80])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def pptx_with_bad_font() -> bytes:
    data = add_part(pptx_bytes(), "ppt/fonts/font1.fntdata", b"\x00FONT" * 2000,
                    "ppt/_rels/presentation.xml.rels", FONT_REL, "fonts/font1.fntdata",
                    "fntdata", "application/x-fontdata")
    return corrupt_crc(data, "ppt/fonts/font1.fntdata")


def docx_with_bad_font() -> bytes:
    data = add_part(docx_bytes(), "word/fonts/font1.odttf", b"\x00FONT" * 2000,
                    "word/_rels/document.xml.rels", FONT_REL, "fonts/font1.odttf",
                    "odttf", "application/vnd.openxmlformats-officedocument.obfuscatedFont")
    return corrupt_crc(data, "word/fonts/font1.odttf")


def xlsx_with_bad_font() -> bytes:
    data = add_part(xlsx_bytes(), "xl/fonts/font1.fntdata", b"\x00FONT" * 2000,
                    "xl/_rels/workbook.xml.rels", FONT_REL, "fonts/font1.fntdata",
                    "fntdata", "application/x-fontdata")
    return corrupt_crc(data, "xl/fonts/font1.fntdata")


def pptx_with_bad_slide() -> bytes:
    return corrupt_crc(pptx_bytes(), "ppt/slides/slide1.xml")
