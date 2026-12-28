import pytest
from canongraph.extract import from_bytes

from tests._pdf_synth import body_lines, make_pdf

pypdf = pytest.importorskip("pypdf", reason="pypdf not installed")


def _pdf_bytes(pages_text):
    from pypdf import PdfWriter
    import io
    w = PdfWriter()
    for _ in pages_text:
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO(); w.write(buf); return buf.getvalue()


def test_pypdf_fallback_pages_become_sections_carrying_page_numbers():
    """The pypdf reader is the fallback when pypdfium2 is absent, and keeps its old shape."""
    from canongraph.extract import pdf as P
    doc = P._extract_pypdf(_pdf_bytes(["", ""]), "d.pdf")
    assert doc.meta["pages"] == 2
    assert [s.page for s in doc.sections] == [1, 2]
    assert doc.page_spans == []


def test_a_text_free_pdf_says_so_rather_than_looking_empty():
    """A scanned PDF extracts to nothing. Reporting pages-with-no-text is what lets the caller
    say 'this needs OCR' instead of silently indexing an empty document."""
    doc = from_bytes(_pdf_bytes(["", ""]), "scan.pdf")
    assert doc.meta["pages"] == 2
    assert doc.meta["pages_without_text"] == 2
    assert doc.meta["assets_read"] == 0


def test_without_pypdfium2_the_pypdf_reader_is_used(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "pypdfium2" or name.startswith("pypdfium2."):
            raise ImportError("no pdfium")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    doc = from_bytes(_pdf_bytes([""]), "d.pdf")
    assert doc.parser == "pypdf"


# ── PDFium extractor ─────────────────────────────────────────────────────────────────────────

import importlib.util as _ilu

pytestmark_pdfium = pytest.mark.skipif(_ilu.find_spec("pypdfium2") is None,
                                       reason="pypdfium2 not installed")

_LONG = ("The supplier shall deliver the services described in each statement of work with "
         "reasonable skill and care, using appropriately qualified personnel, and shall keep "
         "the customer informed of progress at agreed intervals throughout the engagement.")
_SENTS = [_LONG[i:i + 75] for i in range(0, len(_LONG), 75)]


def _page(n, total, lines):
    """A page carrying the SAME running header and a numbered footer, like a real report."""
    return ([("ACME CORP - CONFIDENTIAL", 8, False, 72, 760)] + lines
            + [(f"Page {n} of {total}", 8, False, 280, 30)])


def _contract():
    return make_pdf([
        _page(1, 3, [("Master Services Agreement", 18, True, 72, 720)]
              + [("Scope", 14, True, 72, 690)]
              + body_lines(_SENTS + _SENTS, top=665)
              + [("Payment", 14, True, 72, 450)]
              + body_lines(_SENTS + ["Late payments accrue interest at one percent a month and the"],
                           top=425)),
        _page(2, 3, body_lines(["supplier may suspend the services after sixty days of non-pay-",
                                "ment, on written notice to the customer."] + _SENTS, top=720)
              + [("Termination", 14, True, 72, 560)]
              + body_lines(_SENTS + _SENTS, top=535)),
        _page(3, 3, [("Signatures", 14, True, 72, 720)]
              + body_lines(_SENTS + _SENTS, top=695)
              + [("template swatch label", 7, False, 72, -40)]),   # below the page box
    ])


def _extract():
    from canongraph.extract import pdf as P
    return P._extract_pdfium(_contract(), "contract.pdf")


@pytestmark_pdfium
def test_running_headers_footers_and_page_numbers_are_removed():
    """DELIBERATE-BREAK (applied, failed, restored): setting `_RUNNING_MIN_PAGES = 99` left the
    header in the text and failed the first assertion."""
    doc = _extract()
    assert "ACME CORP - CONFIDENTIAL" not in doc.text
    assert "Page 2 of 3" not in doc.text
    assert doc.meta["running_lines_removed"] >= 6
    # Content that merely appears once is never touched.
    assert "Master Services Agreement" in doc.text and "Signatures" in doc.text


@pytestmark_pdfium
def test_text_outside_the_page_box_is_dropped():
    assert "template swatch label" not in _extract().text


@pytestmark_pdfium
def test_headings_come_from_font_size_and_nest():
    """DELIBERATE-BREAK (applied, failed, restored): raising `_HEADING_SIZE_RATIO` to 2.0 left no
    size-based headings and the path assertion failed."""
    from canongraph.vault.documents import heading_paths
    doc = _extract()
    paths = [p for p in heading_paths(doc.sections).values() if p]
    assert "Master Services Agreement > Scope" in paths
    assert "Master Services Agreement > Termination" in paths
    levels = {s.heading: s.level for s in doc.sections}
    assert levels["Master Services Agreement"] < levels["Termination"]


@pytestmark_pdfium
def test_page_spans_tile_the_text_in_page_order():
    doc = _extract()
    spans = doc.page_spans
    assert [p for _s, _e, p in spans] == [1, 2, 3]
    assert spans[0][0] == 0 and spans[-1][1] == len(doc.text)
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))


@pytestmark_pdfium
def test_a_sentence_broken_across_a_page_and_a_hyphen_is_rejoined():
    text = _extract().text
    assert "interest at one percent a month and the\nsupplier may suspend" in text
    assert "non-payment, on written notice" in text


@pytestmark_pdfium
def test_chunks_may_cross_a_page_and_still_cite_their_first_page():
    """The point of pages-as-metadata: a chunk is NOT walled at a page break, and it records the
    page it starts on plus `page_end`.

    DELIBERATE-BREAK (applied, failed, restored): dropping `page_spans=` from the call below gave
    every chunk its SECTION's page, and no chunk carried `page_end`."""
    from canongraph.vault.documents import version_events
    doc = _extract()
    events, chunks = version_events("contract", doc.text, 1, sections=doc.sections,
                                    page_spans=doc.page_spans)
    payload = events[1]["payload"]["chunks"]
    crossing = [c for c in payload if c.get("page_end")]
    assert crossing, "no chunk crossed a page break"
    for c in payload:
        assert c["page"] >= 1
        if "page_end" in c:
            assert c["page_end"] > c["page"]
    # Each chunk's page is the page of its first character.
    from canongraph.vault.documents import _page_at
    for c in payload:
        assert c["page"] == _page_at(doc.page_spans, c["char_start"])


def test_without_page_spans_chunk_payloads_are_unchanged():
    """No `page_spans` (every non-PDF format, and direct-text ingest) -> no `page_end` key, so
    those chunk events stay byte-identical (idem_key stability)."""
    from canongraph.vault.documents import version_events
    events, _ = version_events("d", "One sentence. Another sentence.", 1)
    assert all("page_end" not in c and "page" not in c
               for c in events[1]["payload"]["chunks"])


@pytestmark_pdfium
def test_bodyless_parent_heading_does_not_become_its_own_chunk():
    """'Master Services Agreement' is followed directly by 'Scope': no one-line chunk may hold
    only the title (rule 1 of `_sections`).

    DELIBERATE-BREAK (applied, failed, restored): setting `_MIN_BODY_CHARS = 0` let rule 2 absorb
    Scope into the title's section, and the heading-path assertion failed."""
    from canongraph.vault.documents import version_events
    doc = _extract()
    events, chunks = version_events("c", doc.text, 1, sections=doc.sections,
                                    page_spans=doc.page_spans)
    assert all(c.strip() != "Master Services Agreement" for c in chunks)
    # ...and the title still NESTS: the first chunk is "Title > Scope", not just "Title" (which
    # is what absorbing Scope into a short title section would give).
    assert events[1]["payload"]["chunks"][0]["heading_path"] == \
        "Master Services Agreement > Scope"


def test_page_end_is_validated():
    from canongraph.backends.kinds import _validate_chunk_site
    _validate_chunk_site({"page": 2, "page_end": 3})
    for bad in ({"page": 3, "page_end": 2}, {"page_end": 2}, {"page": 1, "page_end": "2"}):
        with pytest.raises(ValueError):
            _validate_chunk_site(bad)


@pytestmark_pdfium
def test_ingest_file_records_pdf_pages_and_heading_paths(tmp_path, monkeypatch):
    """End to end through `ingest_file`: the persisted chunk rows carry the page a citation
    reads and a heading path from the font sizes. Guards the one-line hand-off of `page_spans`
    in server.ingest_file."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_extract_pdf:_FakeEmbedder")
    P.create_profile("pdfs")
    P.set_active_profile("pdfs")
    S._reset_backend()
    try:
        path = tmp_path / "contract.pdf"
        path.write_bytes(_contract())
        res = S.ingest_file(str(path))
        assert res.get("extracted") is True, res
        store = S._store()
        version = store.document_versions(res.get("doc_id") or "contract.pdf")[-1]
        rows = store.document_chunks(version["document_version_id"])
        assert rows and all(r["page"] for r in rows)
        assert any((r.get("heading_path") or "").endswith("Termination") for r in rows)
        assert any(r["page"] == 2 for r in rows) or any(r["page"] == 3 for r in rows)
    finally:
        S._reset_backend()


class _FakeEmbedder:
    dim = 4

    def embed(self, texts):
        return [[float(len(t) % 7), 1.0, 0.0, 0.5] for t in texts]

    def identity(self):
        return {"provider": "fake", "model": "fake", "dim": 4}
