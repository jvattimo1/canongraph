import pytest
from canongraph.extract.base import ExtractedDoc, Section, normalize_text


def test_sections_are_offsets_into_the_documents_own_text():
    """THE invariant that makes Phase B possible. A section must slice out of the text it
    describes — the same contract chunk_spans already honours — or page/heading metadata
    would point at the wrong words."""
    text = "Intro para.\n\nBackground\nSome body text here."
    doc = ExtractedDoc(text=text, meta={}, parser="t", parser_version="1",
                       sections=[Section(start=13, end=len(text), heading="Background",
                                         level=1, page=None)])
    s = doc.sections[0]
    assert text[s.start:s.end].startswith("Background")


def test_normalize_text_strips_bom_and_normalizes_newlines_only():
    """Deliberately minimal: it must NOT collapse whitespace. Plan 2's span-faithful chunker
    depends on the stored text being what offsets were computed against, and collapsing here
    would silently reintroduce the drift that made citations impossible."""
    assert normalize_text("﻿a\r\nb\rc") == "a\nb\nc"
    assert normalize_text("keep   inner   spaces") == "keep   inner   spaces"
    assert normalize_text("trailing space \n") == "trailing space \n"


def test_extracted_doc_is_frozen():
    doc = ExtractedDoc(text="x", meta={}, sections=[], parser="t", parser_version="1")
    with pytest.raises(Exception):
        doc.text = "mutated"
