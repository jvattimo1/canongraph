"""Synthetic PDFs for the extractor tests — no reportlab, no fixture files, no private documents.

Writes a minimal but valid PDF by hand: one content stream per page, text placed at explicit
positions in Helvetica / Helvetica-Bold at explicit sizes. That is exactly the information the
PDFium extractor reads (font size, weight, vertical position), so a test can state the layout it
means — "a 10 pt body, an 18 pt heading, the same footer on every page" — and assert on it.
"""
from typing import List, Sequence, Tuple, Union

# (text, size, bold, x, y) — y in PDF points from the BOTTOM of a 612x792 page.
Line = Tuple[str, float, bool, float, float]


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: Sequence[Sequence[Line]], width: float = 612, height: float = 792) -> bytes:
    objs: List[Union[bytes, None]] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font_regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                       b"/Encoding /WinAnsiEncoding >>")
    font_bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
                    b"/Encoding /WinAnsiEncoding >>")
    pages_id = len(objs) + 1
    objs.append(None)          # placeholder for the Pages tree, filled once kids are known
    kids = []
    for lines in pages:
        ops = []
        for text, size, bold, x, y in lines:
            ops.append(f"BT /{'F2' if bold else 'F1'} {size:g} Tf {x:g} {y:g} Td "
                       f"({_esc(text)}) Tj ET")
        stream = "\n".join(ops).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            (f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {width:g} {height:g}] "
             f"/Resources << /Font << /F1 {font_regular} 0 R /F2 {font_bold} 0 R >> >> "
             f"/Contents {content} 0 R >>").encode()))
    objs[pages_id - 1] = (f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
                          f"/Count {len(kids)} >>").encode()
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, catalog, xref))
    return bytes(out)


def body_lines(sentences: Sequence[str], top: float = 700, size: float = 10,
               pitch: float = 13, x: float = 72) -> List[Line]:
    """Consecutive body lines going down the page at a regular pitch."""
    return [(s, size, False, x, top - i * pitch) for i, s in enumerate(sentences)]
