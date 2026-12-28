"""A PDF whose text layer decodes to garbage is OCR'd (when the helper exists) and the better
reading kept; a normal PDF is left alone. Synthetic text only; OCR itself is faked."""
import pytest

from canongraph.extract import from_bytes, ocr
from tests import _pdf_synth as synth

PROSE = ("The company reported that the revenue of the segment was higher than the prior year and "
         "the board of directors has approved the plan for the next period. It is expected that "
         "the margin will be stable as the costs of the supply chain are under control and we "
         "have no other material items to report in this section of the document.")


def _shift(s, k=3):
    return "".join(chr((ord(c) - 97 + k) % 26 + 97) if c.islower() else c for c in s)


def _lines(text, n=6):
    words, per = text.split(), 12
    chunks = [" ".join(words[i:i + per]) for i in range(0, len(words), per)]
    return [(c, 10, False, 50, 700 - 14 * i) for i, c in enumerate(chunks[:n])]


def _fake_run(calls, text=PROSE):
    def run(data, kind, pages=None):
        calls.append(list(pages or []))
        lines = [ocr.OcrLine(text=t, conf=0.9, bbox=[0.1, 0.1 + 0.05 * i, 0.8, 0.04])
                 for i, t in enumerate(text.split(". "))]
        return ocr.OcrResult(pages=[ocr.OcrPage(page=p, width=1, height=1, lines=lines)
                                    for p in (pages or [])],
                             engine="fake", revision=1, skipped_pages=[])
    return run


def test_detector_flags_shifted_junk_and_pua_but_not_prose_or_numbers():
    assert ocr.is_garbled(_shift(PROSE.lower()))
    assert ocr.is_garbled("� " * 30)
    assert not ocr.is_garbled(PROSE)
    assert not ocr.is_garbled("Revenue 1,234 5,678 9,012 Total 3,456 7,890 " * 3)
    assert not ocr.is_garbled("short")


@pytest.mark.parametrize("reader", ["pdfium", "pypdf"])
def test_garbled_page_is_ocrd_and_ocr_text_kept(monkeypatch, reader):
    if reader == "pypdf":
        monkeypatch.setitem(__import__("sys").modules, "pypdfium2", None)
    calls = []
    monkeypatch.setattr(ocr, "run", _fake_run(calls))
    monkeypatch.setattr(ocr, "status", lambda: {"available": True, "helper": "x"})
    pdf = synth.make_pdf([_lines(PROSE), _lines(_shift(PROSE.lower()))])
    doc = from_bytes(pdf, "a.pdf")
    assert calls == [[2]]                       # only the garbled page, not the good one
    assert "board of directors" in doc.text
    assert "ehdfk" not in doc.text and "frpsdqb" not in doc.text   # shifted junk gone
    assert doc.meta["ocr"]["garbled_pages"] == 1
    assert doc.meta["ocr"]["garbled_replaced"] == 1


def test_normal_pdf_never_calls_ocr(monkeypatch):
    calls = []
    monkeypatch.setattr(ocr, "run", _fake_run(calls))
    doc = from_bytes(synth.make_pdf([_lines(PROSE)]), "a.pdf")
    assert calls == []
    assert "ocr" not in doc.meta


def test_garbled_layer_kept_when_ocr_is_worse(monkeypatch):
    pdf = synth.make_pdf([_lines(_shift(PROSE.lower()))])
    monkeypatch.setattr(ocr, "run", _fake_run([], text="~~ ## @@ ^^ " * 20))
    doc = from_bytes(pdf, "a.pdf")
    assert doc.meta["ocr"]["garbled_pages"] == 1
    assert doc.meta["ocr"]["garbled_replaced"] == 0
    assert "frpsdqb" in doc.text


def test_garbled_layer_kept_when_ocr_unavailable(monkeypatch):
    monkeypatch.setenv("CG_OCR_HELPER", "off")
    doc = from_bytes(synth.make_pdf([_lines(_shift(PROSE.lower()))]), "a.pdf")
    assert doc.meta["ocr"]["status"] == "unavailable"
    assert doc.meta["ocr"]["garbled_pages"] == 1
    assert "frpsdqb" in doc.text


# 24 Dec: pages in another language (or lists) look garbled by the English test; recognising all of
# them took ~50 times longer and was thrown away. A sample is tried first.
GERMAN = ("Der Vertrag wird zwischen den Parteien geschlossen und gilt für die gesamte Laufzeit. "
          "Die Lieferung erfolgt monatlich an das Lager im Norden gemäß dem beigefügten Plan. "
          "Zahlungen sind innerhalb von dreißig Tagen nach Erhalt der Rechnung fällig. "
          "Änderungen bedürfen der Schriftform und der Zustimmung beider Seiten.")


def _by_page(calls, read):
    def run(data, kind, pages=None):
        calls.append(list(pages or []))
        return ocr.OcrResult(pages=[ocr.OcrPage(page=p, width=1, height=1, lines=[
            ocr.OcrLine(text=t, conf=0.9, bbox=[0.1, 0.1 + 0.05 * i, 0.8, 0.04])
            for i, t in enumerate(read(p).split(". "))]) for p in (pages or [])],
            engine="fake", revision=1, skipped_pages=[])
    return run


@pytest.mark.parametrize("reader", ["pdfium", "pypdf"])
def test_pages_that_recognition_cannot_improve_are_sampled_not_all_read_again(monkeypatch, reader):
    if reader == "pypdf":
        monkeypatch.setitem(__import__("sys").modules, "pypdfium2", None)
    assert ocr.is_garbled(GERMAN)
    calls = []
    monkeypatch.setattr(ocr, "run", _by_page(calls, lambda p: GERMAN))
    doc = from_bytes(synth.make_pdf([_lines(GERMAN)] * 20), "a.pdf")
    assert calls == [[1, 10, 20]]
    assert "dreißig" in doc.text
    assert doc.meta["ocr"]["garbled_replaced"] == 0


def test_scrambled_pages_among_them_are_still_recognised(monkeypatch):
    calls = []
    monkeypatch.setattr(ocr, "run", _by_page(calls, lambda p: PROSE if p == 3 else GERMAN))
    pages = [_lines(GERMAN)] * 8
    pages[2] = _lines(_shift(PROSE.lower()))
    doc = from_bytes(synth.make_pdf(pages), "a.pdf")
    assert any(3 in c for c in calls) and len(sum(calls, [])) == 4
    assert "board of directors" in doc.text


def test_when_a_sample_reads_better_every_suspect_is_recognised(monkeypatch):
    calls = []
    monkeypatch.setattr(ocr, "run", _by_page(calls, lambda p: PROSE))
    # a scramble the letters alone do not give away (vowels stay vowels)
    swapped = PROSE.lower().translate(str.maketrans("aeioutnshr", "eiouanshrt"))
    doc = from_bytes(synth.make_pdf([_lines(swapped)] * 6), "a.pdf")
    assert sorted(sum(calls, [])) == [1, 2, 3, 4, 5, 6]
    assert doc.meta["ocr"]["garbled_replaced"] == 6
