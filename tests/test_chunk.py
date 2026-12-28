from canongraph.chunk import OVERLAP, chunk_spans, chunk_text

def test_chunk_empty():
    assert chunk_text("") == []

def test_chunk_windows_with_overlap():
    # An unpunctuated blob has no sentence boundary, so it hard-splits on the char window
    # exactly like the old fixed-window chunker (the fallback path is preserved).
    chunks = chunk_text("x" * 2500, size=1000, overlap=150)
    assert len(chunks) == 3            # 0-1000, 850-1850, 1700-2500
    assert all(len(c) <= 1000 for c in chunks)

def test_chunk_short_single():
    assert chunk_text("hello world") == ["hello world"]


def test_chunk_respects_sentence_boundaries():
    """A short multi-sentence doc packs into one chunk; sentences are never split mid-way."""
    text = "The cat sat. The dog ran. Birds fly."
    chunks = chunk_text(text, size=1000, overlap=50)
    assert chunks == ["The cat sat. The dog ran. Birds fly."]


def test_chunk_splits_on_sentence_not_midword():
    """When a doc exceeds the size cap, the split lands on a sentence boundary — no chunk ends
    mid-sentence, and every sentence is wholly contained in some chunk."""
    sentences = [f"Sentence number {i} has some words in it." for i in range(20)]
    text = " ".join(sentences)
    chunks = chunk_text(text, size=120, overlap=20)
    assert len(chunks) > 1
    # Each original sentence appears intact inside at least one chunk (never cut across a seam).
    for s in sentences:
        assert any(s in c for c in chunks), s
    assert all(len(c) <= 120 for c in chunks)


def test_chunk_overlap_carries_context():
    """Consecutive chunks share a bounded overlap so context isn't lost at the seam."""
    text = " ".join(f"Alpha{i} beta gamma delta." for i in range(30))
    chunks = chunk_text(text, size=100, overlap=30)
    assert len(chunks) >= 2
    # The tail words of chunk[0] reappear at the head of chunk[1] (bounded overlap).
    assert chunks[0].split()[-1] in chunks[1]


# ── spans: the citation primitive (Task 4b) ──────────────────────────────────────────────────
#
# Task 5's citations are `document_text[char_start:char_end] == passage_text`. That is only
# satisfiable if a chunk is a SLICE of the source rather than text rebuilt from it, so these pin
# the slice contract itself — not merely that some offsets exist.


def test_every_chunk_is_an_exact_slice_of_the_source():
    """THE invariant Task 5 depends on. If this fails, a citation cannot point at a real span.

    The doubled spaces are the whole point: the old chunker normalized them away, so no chunk —
    not even chunk 0 — appeared verbatim in this text."""
    full = ("Alpha beta gamma delta.   Epsilon zeta eta theta.  " * 40).strip()
    spans = chunk_spans(full)
    assert spans
    for s, e in spans:
        assert full[s:e] in full          # trivially true, but pins the contract
    assert [full[s:e] for s, e in spans] == chunk_text(full)


def test_spans_are_ordered_and_within_bounds():
    """Spans read forward through the document and never point outside it."""
    full = ("Alpha beta gamma delta.  Epsilon zeta eta theta. " * 40).strip()
    spans = chunk_spans(full)
    assert len(spans) > 1
    for s, e in spans:
        assert 0 <= s < e <= len(full)
    assert [s for s, _ in spans] == sorted(s for s, _ in spans)      # non-decreasing starts
    ends = [e for _, e in spans]
    assert ends == sorted(ends) and len(set(ends)) == len(ends)      # strictly forward progress


def test_overlap_never_exceeds_the_budget():
    """Overlap is a BACKWARD extension of the next chunk's span, and it stays bounded — a chunk
    that reached back arbitrarily far would duplicate the corpus in the index.

    Only an UPPER bound is asserted. Consecutive spans are not required to touch: when every
    sentence is longer than the budget the carry is correctly zero, and the inter-sentence
    separator then sits between the two spans."""
    full = ("Alpha beta gamma delta.  Epsilon zeta eta theta. " * 40).strip()
    spans = chunk_spans(full)
    assert len(spans) > 1
    assert any(pe > ns for (_, pe), (ns, _) in zip(spans, spans[1:]))   # overlap really happens
    for (_, prev_end), (next_start, _) in zip(spans, spans[1:]):
        assert prev_end - next_start <= OVERLAP


def test_a_sentence_longer_than_the_overlap_budget_carries_nothing():
    """Never start a chunk mid-sentence: if even one whole sentence exceeds the budget, the
    correct carry is zero rather than a truncated fragment of it."""
    sentence = "Alpha " * 40 + "omega."                 # ~246 chars, well over OVERLAP
    full = " ".join(sentence for _ in range(12))
    spans = chunk_spans(full, size=1100, overlap=OVERLAP)
    assert len(spans) > 1
    for (_, prev_end), (next_start, _) in zip(spans, spans[1:]):
        assert next_start > prev_end                    # no carry at all, only the separator


def test_hard_split_emits_no_window_contained_in_its_predecessor():
    """A striding hard split emits a final short window whenever the remainder is under `size` —
    and that window is WHOLLY CONTAINED in the one before it, so it indexes a duplicate passage
    and offers a citation target that is a strict subset of another. 85 chars at size=50/step=40
    is the smallest case that shows it: the naive loop yields (0,50), (40,85), (80,85)."""
    full = "z" * 85
    spans = chunk_spans(full, size=50, overlap=10)
    assert spans == [(0, 50), (40, 85)]
    assert spans[-1][1] == len(full)                        # the tail is still covered


def test_oversized_unpunctuated_blob_still_produces_spans():
    """The hard-split fallback yields spans like every other path, so even an unpunctuated blob
    stays citable."""
    full = "y" * 2500
    spans = chunk_spans(full, size=1000, overlap=150)
    assert len(spans) == 3
    assert all(e - s <= 1000 for s, e in spans)
    assert [full[s:e] for s, e in spans] == chunk_text(full, size=1000, overlap=150)


def test_empty_and_whitespace_only_input_have_no_spans():
    assert chunk_spans("") == []
    assert chunk_spans("   \n\t  ") == []
    assert chunk_text("   \n\t  ") == []


def test_single_short_sentence_is_one_span_covering_it():
    assert chunk_spans("The cat sat.") == [(0, 12)]


def test_offsets_are_into_the_original_unstripped_text():
    """Proves offsets index the document the USER has, not a normalized copy of it. A chunker
    that stripped up front would report start=0 here and every citation would be shifted."""
    full = "\n\n   The cat sat. The dog ran.   \n"
    spans = chunk_spans(full)
    assert spans[0][0] != 0
    assert full[spans[0][0]:spans[0][1]] == "The cat sat. The dog ran."
