"""A chart drawn in a deck is read: every series with its category labels, so its figures are in the text."""
import io

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from canongraph.extract import office


def _deck(with_title=True):
    pres = Presentation()
    slide = pres.slides.add_slide(pres.slide_layouts[6])            # blank: the chart is all there is
    data = CategoryChartData()
    data.categories = ["Northfield", "Harrowgate", "Quillmere"]
    data.add_series("Depot cost 2031", (412.5, 380, 96.25))
    data.add_series("Depot cost 2032", (430, 371, None))
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(6), Inches(4), data)
    if with_title:
        gf.chart.has_title = True
        gf.chart.chart_title.text_frame.text = "Cost by depot"
    buf = io.BytesIO()
    pres.save(buf)
    return buf.getvalue()


def _read(data):
    for name in ("extract_pptx", "_pptx", "pptx_doc", "extract"):
        fn = getattr(office, name, None)
        if fn is None:
            continue
        try:
            return fn(data, "deck.pptx")
        except TypeError:
            continue
    raise AssertionError("no slide reader found")


def test_a_chart_only_slide_is_not_empty_and_pairs_label_with_value():
    doc = _read(_deck())
    assert "Chart: Cost by depot" in doc.text
    assert "Depot cost 2031: Northfield = 412.5; Harrowgate = 380; Quillmere = 96.25" in doc.text
    assert "Depot cost 2032: Northfield = 430; Harrowgate = 371" in doc.text      # a gap is left out
    assert "Quillmere = None" not in doc.text


def test_a_chart_without_a_title_still_reads():
    doc = _read(_deck(with_title=False))
    assert "Chart\n" in doc.text and "Harrowgate = 380" in doc.text


def test_a_long_series_says_how_many_more(monkeypatch):
    monkeypatch.setattr(office, "CHART_POINTS", 2)
    doc = _read(_deck())
    assert "Northfield = 412.5; Harrowgate = 380; and 1 more" in doc.text
