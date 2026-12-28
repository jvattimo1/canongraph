"""24 Dec: web tables ran together and hidden parts were read; a locked PDF said it might be damaged."""
import io

import pytest

from canongraph.extract import from_bytes
from canongraph.extract.base import NotReadable
from tests import _pdf_synth as synth


def _html(body: str):
    return from_bytes(f"<html><body>{body}</body></html>".encode(), "a.html")


def test_table_cells_are_separated():
    doc = _html("<table><tr><th>Role</th><th>Notice</th></tr><tr><td>Diver</td><td>12 months</td></tr>"
                "<tr><td></td><td>x</td></tr></table>")
    assert "Role | Notice" in doc.text and "Diver | 12 months" in doc.text and " | x" in doc.text


def test_hidden_parts_are_left_out():
    doc = _html('<p>Shown.</p><div style="display: none"><p>Old price 9</p><br></div>'
                '<span hidden>draft</span><p style="visibility:hidden">gone</p><ul><li hidden>no<li>yes</ul>'
                '<p>Also shown.</p>')
    for word in ("Old price", "draft", "gone", "no\n"):
        assert word not in doc.text
    assert "Shown." in doc.text and "yes" in doc.text and "Also shown." in doc.text


def test_a_hidden_part_that_never_closes_loses_nothing():
    assert "Kept text" in _html('<div hidden><p>Kept text</p>').text


@pytest.mark.parametrize("reader", ["pdfium", "pypdf"])
def test_a_locked_pdf_says_so(monkeypatch, reader):
    from pypdf import PdfReader, PdfWriter
    if reader == "pypdf":
        monkeypatch.setitem(__import__("sys").modules, "pypdfium2", None)
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(synth.make_pdf([[("Fee 5", 10, False, 72, 700)]]))))
    w.encrypt("secret", algorithm="RC4-128")
    out = io.BytesIO()
    w.write(out)
    with pytest.raises(NotReadable) as e:
        from_bytes(out.getvalue(), "a.pdf")
    assert e.value.reason_code == "encrypted" and "password" in str(e.value)
