"""cg33 part E — "we should be able to import any type of file and it should work".

Every type a data room carries either IMPORTS (its text searchable, its bytes in the vault) or is
refused with a SPECIFIC, PERMANENT reason the person can act on — never a 500, never silently
dropped, never retried forever. The MATRIX below drives the real `ingest_file` path with a
generated fixture of every type (no real document anywhere), plus the corrupted variants that
reach a reader in practice: truncated, wrong magic, empty, password-protected, zip bomb.

Containers (email, zip) are documents AND carry CHILD documents: each attachment / entry is
imported as its own document `"<parent doc_id>/<name>"`, through the same readers, with the same
failure reporting, its bytes stored like any file's; re-importing an unchanged container does not
duplicate anything.

DELIBERATE BREAKS (each applied, seen to fail, reverted — 2026-10-07; the script that applied them
lives outside the repo):
  * archive.py `_unsafe` -> `return False`: `test_zip_children_and_their_guards` fails (no
    `unsafe_path` children: `../evil.txt` and `/abs/evil2.txt` were no longer refused).
  * archive.py ratio guard `ratio > MAX_RATIO` -> `ratio > MAX_RATIO * 10**6`: the same test
    fails (the 1000:1 entry was decompressed and became a document attempt, `unsupported_type`
    instead of `archive_limit`).
  * archive.py: BOTH encryption checks removed (the `flag_bits & 0x1` test and the RuntimeError
    catch): the same test fails — the whole archive became `unreadable_content`. Removing either
    one alone passes, by design: they are two layers.
  * archive.py budget `min(MAX_ENTRY_BYTES, MAX_TOTAL_BYTES - total)` -> `MAX_ENTRY_BYTES`:
    `test_the_archive_budget_is_enforced_while_reading` fails.
  * server.py `depth + 1 > MAX_CHILD_DEPTH` -> `depth + 1 > 99`: `test_nesting_is_bounded` fails
    (the third-level zip's entry became a document).
  * server.py per-import child cap -> `elif False:`: `test_the_child_count_is_bounded_per_import`
    fails (6 imported, not 3).
  * server.py: the bytes-unchanged shortcut re-enabled for containers (the `_CONTAINER_EXTS`
    clause -> `True`): `test_a_container_retry_revisits_a_child_that_failed_transiently` fails
    (the retry returned "unchanged" without looking at its children).
  * registry.py: the empty-file check -> `if False:`: the matrix fails on `empty.docx` (`damaged`)
    and `empty.txt` (`no_text`).
  * registry.py: `_effective_ext` bypassed for known extensions: the matrix fails on every
    wrong-magic row (HTML and TSV named .xls, RTF named .doc, a .pptx named .pdf, an .xlsx named
    .xls, the encrypted .docx/.xlsx).
  * legacy.py: the Word `fEncrypted` check -> `if False:`: the matrix fails (`locked.doc` imported).
  * cfb.py `_chain_bytes`: the `sec in seen` cycle check dropped: `test_a_fat_cycle_is_damage_
    not_a_hang` fails (the self-looping chain was read until the size cap instead of refused).
  * xmltext.py: BOTH entity guards removed (the `<!ENTITY` pre-check and the EntityDeclHandler):
    `test_xml_entities_are_never_expanded` fails (the entities were expanded). Either alone holds.
"""
import io
import os
import struct
import sys
import zipfile
from email.message import EmailMessage

import pytest

from tests import _cfb_synth as cfb
from tests._pdf_synth import body_lines, make_pdf


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_OCR_HELPER", "off")           # the "no OCR here" contract, everywhere
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("types")
    P.set_active_profile("types")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


# ── fixture builders (all generated) ─────────────────────────────────────────────────────────

def _docx(text: str) -> bytes:
    import docx
    d = docx.Document()
    d.add_paragraph(text)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def _pptx(text: str) -> bytes:
    import pptx
    p = pptx.Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = text
    b = io.BytesIO()
    p.save(b)
    return b.getvalue()


def _xlsx(rows) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _pdf(text: str) -> bytes:
    return make_pdf([body_lines([text])])


def _zip(entries, encrypt=()) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    raw = bytearray(b.getvalue())
    for name in encrypt:                                  # set the "encrypted" flag bit, as a
        enc = name.encode()                               # password-protected entry carries it
        i = raw.find(b"PK\x03\x04")
        while i != -1:
            nlen = struct.unpack_from("<H", raw, i + 26)[0]
            if raw[i + 30:i + 30 + nlen] == enc:
                raw[i + 6] |= 0x01
            i = raw.find(b"PK\x03\x04", i + 4)
        i = raw.find(b"PK\x01\x02")
        while i != -1:
            nlen = struct.unpack_from("<H", raw, i + 28)[0]
            if raw[i + 46:i + 46 + nlen] == enc:
                raw[i + 8] |= 0x01
            i = raw.find(b"PK\x01\x02", i + 4)
    return bytes(raw)


def _eml(attachments=(), nested=None) -> bytes:
    m = EmailMessage()
    m["From"] = "Ann Example <ann@example.com>"
    m["To"] = "bob@example.com"
    m["Subject"] = "Project Falcon closing checklist"
    m["Date"] = "Tue, 06 Oct 2026 10:00:00 +0000"
    m.set_content("The escrow amount is twelve million.\n")
    for name, data, (maintype, subtype) in attachments:
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    if nested is not None:
        m.add_attachment(nested)
    return m.as_bytes()


def _snappy_literal(raw: bytes) -> bytes:
    """Raw Snappy with literal blocks only (valid Snappy, just uncompressed)."""
    out = bytearray()
    n = len(raw)
    while True:                                           # varint length
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            break
    pos = 0
    while pos < len(raw):
        chunk = raw[pos:pos + 60]
        out.append((len(chunk) - 1) << 2)
        out += chunk
        pos += len(chunk)
    return bytes(out)


def _pb_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def _pb(field: int, wt: int, value) -> bytes:
    key = _pb_varint((field << 3) | wt)
    if wt == 0:
        return key + _pb_varint(value)
    return key + _pb_varint(len(value)) + value


def _iwork(text: str, cells=()) -> bytes:
    """A modern iWork package: Index/Document.iwa holding one TSWP.StorageArchive (type 2001,
    field 3 = text) and, for Numbers, a TST.TableDataList (type 6005) of cell strings."""
    stream = b""
    objs = [(2001, _pb(3, 2, text.encode()))]
    if cells:
        objs.append((6005, b"".join(_pb(3, 2, _pb(1, 0, k) + _pb(3, 2, c.encode()))
                                    for k, c in enumerate(cells))))
    for ident, (mtype, payload) in enumerate(objs, start=1):
        info = _pb(1, 0, ident) + _pb(2, 2, _pb(1, 0, mtype) + _pb(3, 0, len(payload)))
        stream += _pb_varint(len(info)) + info + payload
    comp = _snappy_literal(stream)
    iwa = b"\x00" + len(comp).to_bytes(3, "little") + comp
    return _zip([("Index/Document.iwa", iwa), ("Metadata/Properties.plist", b"<plist/>")])


def _xlsb(rows) -> bytes:
    """A minimal .xlsb: workbook.bin (one BrtBundleSh), its rels, sharedStrings.bin and one sheet
    of BrtCellIsst / BrtCellReal / BrtCellRk records."""
    def rec(rt, body=b""):
        out = bytearray()
        v = rt
        while True:
            b = v & 0x7F
            v >>= 7
            out.append(b | (0x80 if v else 0))
            if not v:
                break
        n = len(body)
        while True:
            b = n & 0x7F
            n >>= 7
            out.append(b | (0x80 if n else 0))
            if not n:
                break
        return bytes(out) + body

    def wstr(s):
        return struct.pack("<I", len(s)) + s.encode("utf-16-le")
    strings = [v for r in rows for v in r if isinstance(v, str)]
    sst = rec(159, struct.pack("<II", len(strings), len(strings)))
    sst += b"".join(rec(19, b"\x00" + wstr(s)) for s in strings) + rec(160)
    sheet = rec(129) + rec(145)
    for r, row in enumerate(rows):
        sheet += rec(0, struct.pack("<I", r) + b"\0" * 13)
        for c, v in enumerate(row):
            if isinstance(v, str):
                sheet += rec(7, struct.pack("<III", c, 0, strings.index(v)))
            elif isinstance(v, int):
                sheet += rec(2, struct.pack("<III", c, 0, (v << 2) | 2))
            else:
                sheet += rec(5, struct.pack("<IId", c, 0, float(v)))
    sheet += rec(146) + rec(130)
    wb = rec(131) + rec(143) + rec(156, struct.pack("<II", 0, 1) + wstr("rId1") + wstr("Deals"))
    wb += rec(144) + rec(132)
    rels = (b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
            b'package/2006/relationships"><Relationship Id="rId1" Type="x" '
            b'Target="worksheets/sheet1.bin"/></Relationships>')
    return _zip([("[Content_Types].xml", b"<Types/>"), ("xl/workbook.bin", wb),
                 ("xl/_rels/workbook.bin.rels", rels), ("xl/sharedStrings.bin", sst),
                 ("xl/worksheets/sheet1.bin", sheet)])


def _png_blank() -> bytes:
    import zlib
    raw = b"".join(b"\x00" + b"\xff" * 8 for _ in range(8))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _matrix():
    """(file name, bytes, expectation). Expectation: ("text", needle) — imported and the needle is
    in the stored text — or ("code", reason_code) — not added, for that specific reason."""
    docx = _docx("The docx says the vendor is Northwind.")
    pptx = _pptx("Pptx slide about the Falcon roadmap")
    xlsx = _xlsx([["Region", "Revenue"], ["North", 1200], ["South", 900]])
    pdf = _pdf("The pdf states the closing date is March first.")
    from tests import _scan_synth as scan
    rows = [
        # the everyday formats
        ("report.pdf", pdf, ("text", "closing date is March first")),
        ("scan.pdf", scan.scanned_pdf(), ("code", "ocr_unavailable")),
        ("memo.docx", docx, ("text", "vendor is Northwind")),
        ("deck.pptx", pptx, ("text", "Falcon roadmap")),
        ("model.xlsx", xlsx, ("text", "North")),
        ("macro.xlsm", xlsx, ("text", "South")),
        ("legacy.doc", cfb.make_doc("Legacy doc mentions Contoso Holdings.\r"),
         ("text", "Contoso Holdings")),
        ("legacy.xls", cfb.make_xls({"P&L": [["Line", "FY24"], ["EBITDA", 4100],
                                             ["Margin", 0.25]]}), ("text", "EBITDA")),
        ("binary.xlsb", _xlsb([["Deal", "Value"], ["Osprey", 77], ["Heron", 12.5]]),
         ("text", "Osprey")),
        ("legacy.ppt", cfb.make_ppt([["Ppt title Kestrel"], ["Second slide text"]]),
         ("text", "Kestrel")),
        ("data.csv", b"name,city\nAcme,Leeds\n", ("text", "city: Leeds")),
        ("data.tsv", b"name\tcity\nAcme\tYork\n", ("text", "city: York")),
        ("notes.txt", b"Plain text about Tailspin Toys.\n", ("text", "Tailspin Toys")),
        ("readme.md", b"# Heading\n\nMarkdown body text.\n", ("text", "Markdown body")),
        ("letter.rtf", b"{\\rtf1\\ansi{\\fonttbl{\\f0 Arial;}}Rich text names Fabrikam.\\par}",
         ("text", "names Fabrikam")),
        ("page.html", b"<html><body><p>Html page about Litware.</p></body></html>",
         ("text", "Litware")),
        ("page.htm", b"<html><body><p>Htm page about Proseware.</p></body></html>",
         ("text", "Proseware")),
        ("data.json", b'{"customer": "Woodgrove"}', ("text", "customer: Woodgrove")),
        ("data.xml", b"<deal><buyer>Adatum</buyer></deal>", ("text", "deal/buyer: Adatum")),
        ("mail.eml", _eml(), ("text", "escrow amount is twelve million")),
        ("mail.msg", cfb.make_msg("Msg subject Lucerne", "The msg body names Wingtip.", "Ann",
                                  "Bob"), ("text", "names Wingtip")),
        ("archive.zip", _zip([("inner/a.txt", b"zipped text")]), ("text", "inner/a.txt")),
        ("doc.pages", _iwork("Pages body names Coho Winery."), ("text", "Coho Winery")),
        ("talk.key", _iwork("Keynote slide names Alpine Ski House."), ("text", "Alpine Ski")),
        ("sheet.numbers", _iwork("Budget", cells=["Cost centre", "Marketing"]),
         ("text", "Marketing")),
        ("photo.png", _png_blank(), ("code", "ocr_unavailable")),
        ("photo.jpg", b"\xff\xd8\xff\xe0" + b"\0" * 64, ("code", "ocr_unavailable")),
        ("photo.heic", b"\0\0\0\x18ftypheic" + b"\0" * 64, ("code", "ocr_unavailable")),
        ("scan.tiff", b"II*\x00" + b"\0" * 64, ("code", "ocr_unavailable")),
        # unknown types: reported, never silently dropped
        ("mystery.xyz", b"\x00\x01opaque", ("code", "unsupported_type")),
        ("page.loop", b"\x00fluid-ish bytes", ("code", "unsupported_type")),
        ("archive.7z", b"7z\xbc\xaf\x27\x1c" + b"\0" * 32, ("code", "unsupported_type")),
        # a download saved under a UUID-like extension: read as what its bytes are
        ("download.3f2a9c1e-77b0-4c1e-9d8e-2b6a0f1c4e55", pdf, ("text", "closing date")),
        # wrong magic: read as what it really is
        ("report.xls", b"<html><body><table><tr><td>Exported Fjord</td></tr></table></body>"
                       b"</html>", ("text", "Exported Fjord")),
        ("export.xls", b"name\tregion\nAcme\tNorth Fjord\n", ("text", "North Fjord")),
        ("letter.doc", b"{\\rtf1\\ansi Rtf saved as doc names Margie.\\par}",
         ("text", "names Margie")),
        ("deck.pdf", pptx, ("text", "Falcon roadmap")),
        ("renamed.xls", xlsx, ("text", "North")),
        # corrupted variants: a specific, permanent reason
        ("broken.pdf", b"this is not a pdf at all", ("code", "damaged")),
        ("broken.docx", b"definitely not a zip", ("code", "damaged")),
        ("truncated.docx", docx[:len(docx) // 2], ("code", "damaged")),
        ("truncated.xlsx", xlsx[:len(xlsx) // 2], ("code", "damaged")),
        ("truncated.zip", _zip([("a.txt", b"x" * 5000)])[:60], ("code", "damaged")),
        ("truncated.xls", cfb.make_xls({"S": [["a"]]})[:700], ("code", "damaged")),
        ("truncated.msg", cfb.make_msg("s", "b", "a", "t")[:1000], ("code", "damaged")),
        ("garbage.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100, ("code", "damaged")),
        ("empty.docx", b"", ("code", "empty_file")),
        ("empty.txt", b"", ("code", "empty_file")),
        ("empty.zip", _zip([]), ("code", "no_text")),
        ("blank.pages", _zip([("Metadata/Properties.plist", b"<plist/>")]), ("code", "no_text")),
        ("locked.docx", cfb.make_encrypted_office(), ("code", "encrypted")),
        ("locked.xlsx", cfb.make_encrypted_office(), ("code", "encrypted")),
        ("locked.xls", cfb.make_xls({"S": [["a"]]}, encrypted=True), ("code", "encrypted")),
        ("locked.doc", cfb.make_doc("x\r", encrypted=True), ("code", "encrypted")),
        ("old95.xls", cfb.make_xls({"S": [["a"]]}, biff5=True), ("code", "unsupported_type")),
    ]
    return rows


def test_the_type_matrix(S, tmp_path):
    """Every row imports with its expected text, or is refused with its specific reason code —
    and every reason code is a registered PERMANENT one (never retried until the file changes)."""
    from canongraph import import_failures as F
    failures = []
    for name, data, (kind, want) in _matrix():
        p = tmp_path / "in" / name
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(data)
        try:
            res = S.ingest_file(str(p))
        except Exception as e:  # noqa: BLE001 — a raise IS the failure being tested for
            failures.append(f"{name}: raised {type(e).__name__}: {e}")
            continue
        if kind == "text":
            if not res.get("extracted"):
                failures.append(f"{name}: not imported: {res.get('reason_code')} "
                                f"{res.get('reason')}")
                continue
            text = S.get_document(res["doc_id"]).get("text") or ""
            if want not in text:
                failures.append(f"{name}: imported but {want!r} not in {text[:160]!r}")
            if not res.get("stored"):
                failures.append(f"{name}: imported but its bytes were not stored")
        else:
            if res.get("extracted"):
                failures.append(f"{name}: imported, expected {want}")
            elif res.get("reason_code") != want:
                failures.append(f"{name}: reason_code {res.get('reason_code')!r} != {want!r} "
                                f"({res.get('reason')})")
            elif F.classify(want) != F.PERMANENT:
                failures.append(f"{name}: {want} is not a PERMANENT reason")
            elif not (res.get("reason") or "").strip():
                failures.append(f"{name}: no human reason")
    assert not failures, "\n".join(failures)


def test_unknown_types_say_what_to_do(S, tmp_path):
    from canongraph.extract import from_bytes, NotReadable
    with pytest.raises(NotReadable) as e:
        from_bytes(b"\x00\x01", "component.loop")
    assert "Loop" in str(e.value) and "no copy was kept" in str(e.value)
    with pytest.raises(NotReadable) as e:
        from_bytes(b"\x00\x01", "x.xyz")
    assert e.value.reason_code == "unsupported_type" and ".xyz" in str(e.value)


def test_sniffed_files_say_what_they_were_read_as(S, tmp_path):
    p = tmp_path / "letter.doc"
    p.write_bytes(b"{\\rtf1\\ansi Hello Margie.\\par}")
    res = S.ingest_file(str(p))
    meta = S._store().document_versions("letter.doc")[-1]
    assert res["extracted"] and res["parser"] == "cg-rtf"
    assert meta  # a version exists; the read_as claim rides the extraction meta
    from canongraph.extract import from_bytes
    doc = from_bytes(p.read_bytes(), "letter.doc")
    assert doc.meta["read_as"] == ".rtf" and doc.meta["named_as"] == ".doc"


# ── children: email attachments and zip entries ──────────────────────────────────────────────

def _doc_ids(S):
    return {r["doc_id"] for r in S.list_documents(limit=500)["documents"]}


def test_email_attachments_become_child_documents(S, tmp_path):
    inner = EmailMessage()
    inner["Subject"] = "Forwarded note"
    inner["From"] = "carol@example.com"
    inner.set_content("The forwarded note names Bellows College.\n")
    raw = _eml(attachments=[
        ("terms.docx", _docx("The attached terms name Graphic Design Institute."),
         ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")),
        ("figures.csv", b"metric,value\nchurn,4%\n", ("text", "csv")),
        ("blob.xyz", b"\x00\x01", ("application", "octet-stream")),
    ], nested=inner)
    p = tmp_path / "thread.eml"
    p.write_bytes(raw)
    res = S.ingest_file(str(p))
    assert res["extracted"], res
    kids = {c["doc_id"]: c for c in res["children"]}
    assert kids["thread.eml/terms.docx"]["extracted"] is True
    assert kids["thread.eml/figures.csv"]["extracted"] is True
    assert kids["thread.eml/blob.xyz"]["reason_code"] == "unsupported_type"
    fwd = [k for k in kids if k.endswith(".eml")]
    assert fwd and kids[fwd[0]]["extracted"] is True
    assert {k: v for k, v in res["children_summary"].items() if k != "by_reason"} == {
        "imported": 3, "unchanged": 0, "not_added": 1, "total": 4}
    assert sum(res["children_summary"]["by_reason"].values()) == 1
    # the child is a real document: text, search, its own stored bytes
    got = S.get_document("thread.eml/terms.docx")
    assert "Graphic Design Institute" in got["text"]
    rows = {r["doc_id"]: r for r in S.list_documents(limit=500)["documents"]}
    assert rows["thread.eml/terms.docx"]["asset_id"], "the attachment's bytes were not stored"
    assert S._asset_store().exists(rows["thread.eml/terms.docx"]["asset_id"])
    # the parent keeps its own text: headers, body and the attachment list
    parent = S.get_document("thread.eml")["text"]
    assert "Subject: Project Falcon closing checklist" in parent
    assert "escrow amount" in parent and "terms.docx" in parent
    # re-import of the unchanged email: same documents, nothing duplicated
    before = _doc_ids(S)
    again = S.ingest_file(str(p))
    assert again.get("unchanged") is True
    assert _doc_ids(S) == before
    assert again["children_summary"]["unchanged"] == 3


def test_msg_attachments_become_child_documents(S, tmp_path):
    raw = cfb.make_msg("Board pack", "See the attached minutes.", "Ann", "Bob",
                       attachments=[("minutes.txt", b"Minutes record the vote on Tailwind."),
                                    ("big.csv", b"a,b\n" + b"1,2\n" * 2000)])
    p = tmp_path / "board.msg"
    p.write_bytes(raw)
    res = S.ingest_file(str(p))
    assert res["extracted"] and res["children_summary"]["imported"] == 2, res
    assert "Tailwind" in S.get_document("board.msg/minutes.txt")["text"]
    assert "Subject: Board pack" in S.get_document("board.msg")["text"]


def test_msg_with_only_an_rtf_body(S, tmp_path):
    raw = cfb.make_msg("Rtf only", "", "Ann", "Bob",
                       rtf_only=b"{\\rtf1\\ansi The rtf body names Humongous.\\par}")
    from canongraph.extract import from_bytes
    doc = from_bytes(raw, "x.msg")
    assert "names Humongous" in doc.text and doc.meta["body"] == "rtf"


def test_zip_children_and_their_guards(S, tmp_path, monkeypatch):
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "RATIO_FLOOR", 4096)
    bomb = b"\0" * (2 * 1024 * 1024)                     # ~1000:1, far over MAX_RATIO
    raw = _zip([("deal/memo.docx", _docx("The zipped memo names Trey Research.")),
                ("deal/numbers.csv", b"k,v\nirr,18%\n"),
                ("../evil.txt", b"path traversal"),
                ("/abs/evil2.txt", b"absolute path"),
                ("__MACOSX/deal/._memo.docx", b"resource fork"),
                (".DS_Store", b"finder"),
                ("bomb.bin", bomb),
                ("secret.txt", b"password protected")],
               encrypt=("secret.txt",))
    p = tmp_path / "dataroom.zip"
    p.write_bytes(raw)
    res = S.ingest_file(str(p))
    assert res["extracted"], res
    kids = {c["doc_id"]: c for c in res["children"]}
    assert kids["dataroom.zip/deal/memo.docx"]["extracted"] is True
    assert kids["dataroom.zip/deal/numbers.csv"]["extracted"] is True
    assert kids["dataroom.zip/bomb.bin"]["reason_code"] == "archive_limit"
    assert kids["dataroom.zip/secret.txt"]["reason_code"] == "encrypted"
    unsafe = [c for c in res["children"] if c.get("reason_code") == "unsafe_path"]
    assert len(unsafe) == 2
    assert not any(".." in k or "__MACOSX" in k or "DS_Store" in k for k in _doc_ids(S))
    assert "Trey Research" in S.get_document("dataroom.zip/deal/memo.docx")["text"]
    listing = S.get_document("dataroom.zip")["text"]
    assert "deal/memo.docx" in listing and "bomb.bin" in listing
    before = _doc_ids(S)
    again = S.ingest_file(str(p))
    assert _doc_ids(S) == before and again["children_summary"]["imported"] == 0


def test_the_archive_budget_is_enforced_while_reading(monkeypatch):
    """The total uncompressed budget is counted from the bytes actually read."""
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 1000)
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 1500)
    raw = _zip([("a.txt", b"a" * 900), ("b.txt", b"b" * 900)])
    doc = archive.extract_zip(raw, "x.zip")
    by = {c.name: c for c in doc.children}
    assert by["a.txt"].data and by["b.txt"].reason_code == "archive_limit"


def test_a_lying_zip_header_is_damage_not_a_bigger_read():
    """An entry whose headers understate its size is never read past the stated size (zipfile
    stops there and the CRC check fails): the entry is `damaged`, the rest of the archive reads."""
    from canongraph.extract import archive
    raw = bytearray(_zip([("big.txt", b"z" * 50_000), ("ok.txt", b"fine")]))
    i = raw.find(b"PK\x03\x04")
    struct.pack_into("<I", raw, i + 22, 100)              # local header: uncompressed size
    j = raw.find(b"PK\x01\x02")
    struct.pack_into("<I", raw, j + 24, 100)              # central directory: uncompressed size
    doc = archive.extract_zip(bytes(raw), "x.zip")
    by = {c.name: c for c in doc.children}
    assert by["big.txt"].data is None and by["big.txt"].reason_code == "damaged"
    assert by["ok.txt"].data == b"fine"


def test_nesting_is_bounded(S, tmp_path):
    lvl3 = _zip([("deep.txt", b"deepest text")])
    lvl2 = _zip([("l3.zip", lvl3)])
    lvl1 = _zip([("l2.zip", lvl2), ("top.txt", b"top level text")])
    p = tmp_path / "nest.zip"
    p.write_bytes(lvl1)
    res = S.ingest_file(str(p))
    kids = {c["doc_id"]: c for c in res["children"]}
    assert kids["nest.zip/top.txt"]["extracted"]
    assert kids["nest.zip/l2.zip"]["extracted"]
    ids = _doc_ids(S)
    assert "nest.zip/l2.zip/l3.zip" in ids, "depth 2 is still a document (its listing)"
    assert "nest.zip/l2.zip/l3.zip/deep.txt" not in ids, "depth 3 must not be expanded"


def test_the_child_count_is_bounded_per_import(S, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "MAX_CHILDREN_PER_IMPORT", 3)
    raw = _zip([(f"f{i}.txt", f"file number {i}".encode()) for i in range(6)])
    p = tmp_path / "many.zip"
    p.write_bytes(raw)
    res = S.ingest_file(str(p))
    assert res["children_summary"]["imported"] == 3
    assert sum(1 for c in res["children"] if c.get("reason_code") == "archive_limit") == 3


def test_a_container_retry_revisits_a_child_that_failed_transiently(S, tmp_path, monkeypatch):
    """A child that failed for a PASSING reason (the machine, not the file) is tried again when
    the unchanged container is retried — the bytes-unchanged shortcut must not skip it."""
    import canongraph.extract as X
    real = X.from_bytes
    calls = {"n": 0}

    def flaky(data, name):
        if name == "b.txt" and calls["n"] == 0:
            calls["n"] += 1
            raise OSError(16, "busy")
        return real(data, name)
    monkeypatch.setattr(X, "from_bytes", flaky)
    p = tmp_path / "pair.zip"
    p.write_bytes(_zip([("a.txt", b"alpha text"), ("b.txt", b"beta text")]))
    first = S.ingest_file(str(p))
    kids = {c["doc_id"]: c for c in first["children"]}
    assert kids["pair.zip/b.txt"]["reason_code"] == "file_busy"
    second = S.ingest_file(str(p))
    kids = {c["doc_id"]: c for c in second["children"]}
    assert kids["pair.zip/b.txt"]["extracted"] is True
    assert "pair.zip/b.txt" in _doc_ids(S)


# ── reader-level guards ───────────────────────────────────────────────────────────────────────

def test_a_fat_cycle_is_damage_not_a_hang():
    import threading
    from canongraph.extract.cfb import CfbError, open_cfb
    raw = bytearray(cfb.make_xls({"S": [["a", "b"]] * 300}))
    # point the first FAT entry of the workbook stream's chain back at itself
    cf = open_cfb(bytes(raw))
    e = cf.entry("Workbook")
    if e.size >= cf.cutoff:
        fat_off = 512 + e.start * 4                   # FAT sector 0 sits right after the header
        struct.pack_into("<I", raw, fat_off, e.start)
    else:
        pytest.skip("stream landed in the mini stream")
    out = {}

    def run():
        try:
            open_cfb(bytes(raw)).read("Workbook")
            out["r"] = "read"
        except CfbError:
            out["r"] = "damaged"
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(10)
    assert out.get("r") == "damaged"


def test_xml_entities_are_never_expanded():
    from canongraph.extract import from_bytes
    bomb = (b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
            b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
            b"<lolz>&lol2;</lolz>")
    doc = from_bytes(bomb, "x.xml")
    assert "parse_error" in doc.meta and "lollollol" not in doc.text


def test_the_legacy_readers_keep_structure():
    from canongraph.extract import from_bytes
    x = from_bytes(cfb.make_xls({"Revenue": [["Region", "Booked"], ["North", ("date", 45000)]]}),
                   "r.xls")
    assert "2023-03-15" in x.text, "a date-formatted cell must read as a date"
    assert x.tables, "an .xls sheet must become a table like an .xlsx one"
    p = from_bytes(cfb.make_ppt([["One"], ["Two"]], notes=["n1", "n2"]), "d.ppt")
    assert "Click to edit Master" not in p.text, "the master's placeholder text was read"
    assert [s.heading for s in p.sections] == ["Slide 1", "Slide 2"] and "Notes: n2" in p.text
    d = from_bytes(cfb.make_doc("Cell A\x07Cell B\x07\x07Next para\r"), "t.doc")
    assert "Cell A | Cell B\nNext para" in d.text


@pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists("/usr/bin/textutil"),
                    reason="macOS textutil makes a real Word .doc")
def test_a_real_word_doc_from_textutil(tmp_path):
    import subprocess
    from canongraph.extract import from_bytes
    src = tmp_path / "t.html"
    src.write_text("<html><body><p>Real Word file names Lamna Healthcare.</p>"
                   "<table><tr><td>A1</td><td>B1</td></tr></table></body></html>")
    out = tmp_path / "t.doc"
    subprocess.run(["/usr/bin/textutil", "-convert", "doc", str(src), "-output", str(out)],
                   check=True, capture_output=True)
    doc = from_bytes(out.read_bytes(), "t.doc")
    assert doc.parser == "cg-doc" and "Lamna Healthcare" in doc.text and "A1 | B1" in doc.text


def test_images_and_scans_route_to_ocr(monkeypatch):
    """With the real Vision helper (built by tests/test_extract_ocr.py's recipe, skipped where it
    cannot be), a scanned PDF and a PNG are READ, not refused."""
    from tests.test_extract_ocr import _build_helper
    from tests import _scan_synth as scan
    monkeypatch.setenv("CG_OCR_HELPER", _build_helper())
    from canongraph.extract import from_bytes
    doc = from_bytes(scan.scanned_pdf(), "scan.pdf")
    assert "Safety incidents" in doc.text and doc.meta["ocr"]["status"] == "ok"
    w, h, rows = scan.rasterise(make_pdf([body_lines(["Photo text says Relecloud."])]))[0]
    from tests.test_extract_ocr import _png_gray
    img = from_bytes(_png_gray(w, h, rows), "photo.png")
    assert "Relecloud" in img.text


def test_the_formats_route_lists_the_new_types():
    from canongraph.sources import formats
    ext = set(formats()["extensions"])
    for e in (".doc", ".xls", ".xlsb", ".ppt", ".rtf", ".xml", ".eml", ".msg", ".zip", ".pages",
              ".numbers", ".key"):
        assert e in ext, e
