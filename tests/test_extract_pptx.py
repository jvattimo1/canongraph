"""PPTX — the only extractor that produces a NON-NULL `page`, end to end.

Why this file exists as its own thing: `extract_pptx` is the single producer of a page number that
reaches a `document_chunk` row and, from there, a search passage. Task 3 wrote the producer, Task 7
the column and Task 8 the surface, and every test committed for those tasks used Markdown — which
has no pagination, so `page` is NULL in all of them. The whole `page` half of the citation contract
was therefore correct but unprotected: any of the three links could have been broken by a later
change with the suite still green.

So this goes ALL THE WAY THROUGH: build a deck, `ingest_file` it, and assert the slide number
survives into the persisted chunk AND onto the passage a search returns.
"""
import io

import pytest

from canongraph.extract import from_bytes

pptx = pytest.importorskip("pptx", reason="python-pptx not installed")


def _deck(slides):
    """A real .pptx: one title-only slide per (title, body) pair, body in its own text box."""
    from pptx import Presentation
    from pptx.util import Inches
    pres = Presentation()
    for title, body in slides:
        slide = pres.slides.add_slide(pres.slide_layouts[5])   # "Title Only"
        slide.shapes.title.text = title
        box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(3))
        box.text_frame.text = body
    buf = io.BytesIO(); pres.save(buf); return buf.getvalue()


def test_slides_become_sections_that_carry_their_slide_number():
    data = _deck([("Architecture", "The datastore is PostgreSQL."),
                  ("Retention", "Records are kept ninety days.")])
    doc = from_bytes(data, "deck.pptx")
    assert [s.heading for s in doc.sections] == ["Architecture", "Retention"]
    assert [s.page for s in doc.sections] == [1, 2]
    assert doc.meta["slides"] == 2
    for s in doc.sections:
        assert s.heading in doc.text[s.start:s.end], "slide section offset does not slice"


def test_pptx_reports_embedded_images_so_the_coverage_warning_can_fire():
    """Same claim the DOCX and PDF extractors make: a picture is a fact this parser cannot read,
    and the honest report is what makes `ingest_file` warn instead of looking fully read."""
    from pptx import Presentation
    from pptx.util import Inches
    PIL = pytest.importorskip("PIL", reason="Pillow not installed")
    from PIL import Image
    png = io.BytesIO(); Image.new("RGB", (2, 2), color="red").save(png, format="PNG"); png.seek(0)
    pres = Presentation()
    slide = pres.slides.add_slide(pres.slide_layouts[5])
    slide.shapes.title.text = "Topology"
    slide.shapes.add_picture(png, Inches(1), Inches(2), width=Inches(2))
    buf = io.BytesIO(); pres.save(buf)
    doc = from_bytes(buf.getvalue(), "figures.pptx")
    assert doc.meta["assets"] >= 1
    assert doc.meta["assets_read"] == 0
    assert PIL is not None


# ── end to end: producer -> chunk row -> search passage ───────────────────────────────────────


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write + search path."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("decks")
    P.set_active_profile("decks")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_a_slides_page_number_reaches_the_chunk_row_and_the_search_passage(S, tmp_path):
    """The one path no committed test covered: a NON-NULL `document_chunk.page`, and that same
    page on a cited passage. Markdown can never prove this — it has no pages."""
    p = tmp_path / "stack.pptx"
    p.write_bytes(_deck([("Architecture", "The datastore is PostgreSQL and it matters."),
                         ("Retention", "Records are kept ninety days before deletion.")]))
    res = S.ingest_file(str(p))
    assert res["extracted"] is True and res["parser"] == "python-pptx"

    rows = S._store().document_chunks_all()
    pages = {r.get("page") for r in rows}
    assert pages - {None}, f"no chunk carried a page number: {rows!r}"
    on_slide_two = [r for r in rows if r.get("page") == 2]
    assert on_slide_two, f"slide 2 produced no chunk with page=2: {[r.get('page') for r in rows]}"
    assert any("ninety days" in r["text"] for r in on_slide_two)

    passage = S.search("ninety days", top_k=1)["passages"][0]
    assert passage["cited"] is True
    assert passage["page"] == 2, f"passage lost the slide number: {passage!r}"
    assert "Retention" in (passage.get("heading_path") or "")
