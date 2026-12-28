"""Office files are checked against the archive limits before a parser gets the bytes."""
import io
import zipfile

import pytest

from canongraph.extract import archive, from_bytes
from canongraph.extract.base import NotReadable


def _office(extra: bytes, name: str, base: str) -> bytes:
    """A real tiny Office file with one more part of `extra` bytes (compresses very well)."""
    buf = io.BytesIO()
    if base == "docx":
        import docx
        d = docx.Document()
        d.add_paragraph("Invented note")
        d.save(buf)
    elif base == "pptx":
        import pptx
        p = pptx.Presentation()
        p.save(buf)
    else:
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active["A1"] = "Invented"
        wb.save(buf)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zin, \
            zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for i in zin.infolist():
            zout.writestr(i, zin.read(i.filename))
        zout.writestr(name, extra)
    return out.getvalue()


@pytest.mark.parametrize("base", ["docx", "pptx", "xlsx"])
def test_a_part_with_a_bomb_ratio_is_refused_with_a_reason(base):
    data = _office(b"\0" * (archive.RATIO_FLOOR * 5), "customXml/filler.bin", base)
    assert len(data) < 200_000
    with pytest.raises(NotReadable) as e:
        from_bytes(data, f"invented.{base}")
    assert e.value.reason_code == "archive_limit"
    assert "compression ratio" in str(e.value)


@pytest.mark.parametrize("base", ["docx", "pptx", "xlsx"])
def test_a_part_over_the_size_limit_is_refused(base, monkeypatch):
    data = _office(b"x" * 5000, "customXml/filler.bin", base)
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 4000)
    with pytest.raises(NotReadable) as e:
        from_bytes(data, f"invented.{base}")
    assert e.value.reason_code == "archive_limit"


def test_the_total_over_the_limit_is_refused(monkeypatch):
    data = _office(b"x" * 100, "customXml/a.bin", "docx")
    monkeypatch.setattr(archive, "MAX_OFFICE_TOTAL_BYTES", 1000)
    with pytest.raises(NotReadable):
        from_bytes(data, "invented.docx")


@pytest.mark.parametrize("base", ["docx", "pptx", "xlsx"])
def test_a_normal_file_still_reads(base):
    data = _office(b"x" * 100, "customXml/a.bin", base)
    assert from_bytes(data, f"invented.{base}").parser


def test_core_xml_is_read_with_a_bound(monkeypatch):
    from canongraph.docdates import meta
    core = (b'<cp:coreProperties xmlns:dcterms="d"><dcterms:created>2020-01-02T00:00:00Z'
            b'</dcterms:created></cp:coreProperties>')
    data = _office(b"x", "customXml/a.bin", "docx")
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zin, zipfile.ZipFile(out, "w") as zout:
        for i in zin.infolist():
            if i.filename == "docProps/core.xml":
                continue
            zout.writestr(i, zin.read(i.filename))
        zout.writestr("docProps/core.xml", core + b" " * 2_000_000)
    reads = []
    real = zipfile.ZipExtFile.read

    def spy(self, n=-1):
        reads.append(n)
        return real(self, n)
    monkeypatch.setattr(zipfile.ZipExtFile, "read", spy)
    got = meta._ooxml(out.getvalue())
    assert got.get("created") == "2020-01-02T00:00:00Z"
    assert -1 not in reads and all(n <= 65536 for n in reads)


# ── round 2: the check runs before ANY code reads a part ─────────────────────────────────────

def _bomb_in(base: str, part: str) -> bytes:
    """A small file whose `part` would expand to ~8 MB at a ratio far over the limit."""
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_office(b"x", "customXml/a.bin", base))) as zin, \
            zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for i in zin.infolist():
            if i.filename != part:
                zout.writestr(i, zin.read(i.filename))
        zout.writestr(part, b"<w:t>10:00 </w:t>" * 480_000)
    return buf.getvalue()


def _spy_reads(monkeypatch):
    big = []
    real = zipfile.ZipExtFile.read

    def spy(self, n=-1):
        out = real(self, n)
        if len(out) > 1_000_000:
            big.append(len(out))
        return out
    monkeypatch.setattr(zipfile.ZipExtFile, "read", spy)
    real_zf = zipfile.ZipFile.read

    def spy_zf(self, name, pwd=None):
        out = real_zf(self, name, pwd)
        if len(out) > 1_000_000:
            big.append(len(out))
        return out
    monkeypatch.setattr(zipfile.ZipFile, "read", spy_zf)
    return big


def test_a_word_file_with_a_bomb_in_its_main_part_is_refused_before_the_call_check(monkeypatch):
    data = _bomb_in("docx", "word/document.xml")
    assert len(data) < 100_000
    big = _spy_reads(monkeypatch)
    with pytest.raises(NotReadable) as e:
        from_bytes(data, "invented-call.docx")
    assert e.value.reason_code == "archive_limit"
    assert big == []                       # nothing large was ever decompressed


def test_the_call_sniff_reads_a_bounded_start_of_the_main_part(monkeypatch):
    from canongraph.calls import parsers
    data = _office(b"x", "customXml/a.bin", "docx")
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zin, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for i in zin.infolist():
            if i.filename != "word/document.xml":
                zout.writestr(i, zin.read(i.filename))
        zout.writestr("word/document.xml", b" " * 3_000_000)
    big = _spy_reads(monkeypatch)
    assert parsers.parse_docx(buf.getvalue(), "x.docx") is None
    assert big == []


def test_a_template_with_a_bomb_is_refused_on_add_and_nothing_is_stored(tmp_path, monkeypatch):
    from canongraph.templates import store
    monkeypatch.setattr(store, "_files_dir", lambda: str(tmp_path / "files"))
    monkeypatch.setattr(store, "_load", lambda: {})
    src = tmp_path / "invented.docx"
    src.write_bytes(_bomb_in("docx", "word/document.xml"))
    big = _spy_reads(monkeypatch)
    with pytest.raises(store.TemplateError) as e:
        store.add_with_structure(str(src), "invented")
    assert "zip bomb" in str(e.value) and big == []
    assert not (tmp_path / "files").exists() or list((tmp_path / "files").iterdir()) == []


def test_template_fill_and_in_place_xlsx_editing_refuse_a_bomb_before_reading(tmp_path, monkeypatch):
    from canongraph.templates import fill, xlsx_inplace
    for base, part in (("docx", "word/document.xml"), ("xlsx", "xl/worksheets/sheet1.xml")):
        f = tmp_path / f"invented.{base}"
        f.write_bytes(_bomb_in(base, part))
        big = _spy_reads(monkeypatch)
        with pytest.raises(NotReadable):
            fill.fill(str(f), base, {"fields": {}}, str(tmp_path / f"out.{base}"))
        assert big == []
    with pytest.raises(NotReadable):
        xlsx_inplace._Pkg(str(tmp_path / "invented.xlsx"))
    assert big == []


def test_document_dates_are_not_read_from_a_refused_file(monkeypatch):
    from canongraph.docdates import meta
    data = _bomb_in("docx", "word/document.xml")
    big = _spy_reads(monkeypatch)
    assert meta._ooxml(data) == {} and big == []


def test_the_transcript_reader_called_directly_refuses_a_bomb_before_reading(monkeypatch):
    # "It is a call: import it anyway" (calls/inword.py) and the background re-check (calls/recheck.py)
    # call the reader without going through from_bytes
    from canongraph.calls import parsers
    data = _bomb_in("docx", "word/document.xml")
    big = _spy_reads(monkeypatch)
    assert parsers.parse_docx(data, "invented.docx") is None
    assert parsers.detect_ex(data, "invented.docx", ext=".docx", force=True)[0] is None
    assert big == []
