"""Span-SELECTING chunking: a chunk is an exact slice of its source document.

The load-bearing property is `text[start:end] == chunk`. Everything else here — sentence
awareness, the size cap, the bounded overlap — is chunking practice this module already had;
what changed is that a chunk is no longer TRANSFORMED text.

Why that matters: CanonGraph's promise is that a search result traces to the exact span of text
it came from, so a consumer can highlight the source region a passage was drawn from. The
previous implementation stripped each sentence, rejoined them with single spaces, and PREPENDED
the previous chunk's tail as overlap — so a chunk was generally not a contiguous substring of the
document at all, and no (start, end) pair could recover it. Against any document with double
spaces, ZERO chunks (including chunk 0) appeared verbatim in the source. Offsets were
unrecoverable by construction, not by omission.

`chunk_spans` is therefore the primitive and `chunk_text` is derived from it, which is what makes
the two incapable of disagreeing. Chunks now carry the source's original internal whitespace;
that is not a cosmetic regression, it is precisely what makes the slice exact.
"""
import re
from typing import TYPE_CHECKING, List, Optional, Tuple

if TYPE_CHECKING:  # pragma: no cover - import only for type checkers
    from canongraph.extract.base import Section

CHUNK_CHARS = 1100
OVERLAP = 150

# Sentence boundary: a sentence-ending punctuation mark (.!?), optionally followed by a
# closing quote/bracket, then whitespace. Lightweight and stdlib-only (no nltk/spacy) — good
# enough to keep chunks from cutting mid-sentence, which is the coherence win #12 wants.
_SENT_BOUNDARY = re.compile(r'(?<=[.!?])["\')\]]?\s+')


def _sentence_spans(text: str) -> List[Tuple[int, int]]:
    """`(start, end)` offsets of each sentence, as offsets into `text` ITSELF.

    Same boundaries the old `_split_sentences` produced, expressed positionally: the separator
    (closing quote + whitespace) is excluded from both neighbours, and each span is then trimmed
    of leading/trailing whitespace — which is how the old `.strip()` per sentence survives WITHOUT
    shifting anything, since trimming here moves a boundary rather than rewriting a string.
    Empty spans are dropped, so a run of whitespace contributes nothing. A run of text with no
    sentence punctuation stays a single 'sentence' (the caller hard-splits any that exceed the
    size cap).
    """
    raw: List[Tuple[int, int]] = []
    pos = 0
    for m in _SENT_BOUNDARY.finditer(text):
        raw.append((pos, m.start()))
        pos = m.end()
    raw.append((pos, len(text)))

    out: List[Tuple[int, int]] = []
    for start, end in raw:
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start:
            out.append((start, end))
    return out


def _carry_start(sents: List[Tuple[int, int]], first: int, last: int,
                 size: int, overlap: int) -> int:
    """Index of the sentence the NEXT chunk starts at, given the one just emitted spans sentence
    indices `first..last`.

    Overlap is a BACKWARD EXTENSION of the next chunk's span, not text copied forward: the next
    chunk simply starts earlier. Walking back sentence-by-sentence from the emitted chunk's end
    keeps two invariants the prepend-a-character-tail approach could not:
      * a chunk never starts mid-sentence — the carry is whole sentences or nothing, so a single
        sentence longer than `overlap` carries nothing rather than being cut;
      * the carry never pushes the next chunk past `size` — the final loop gives the carry back
        until the next chunk fits, because the size cap outranks the overlap nicety.
    Returns at least `first + 1`, so the caller always advances.
    """
    b = last + 1
    if overlap > 0:
        for k in range(last, first, -1):          # last, last-1, ..., first+1
            if sents[last][1] - sents[k][0] <= overlap:
                b = k
            else:
                break
    # The carry is a courtesy; the size cap is a contract. Drop carried sentences until the next
    # chunk (which must contain sentence last+1) fits inside `size`.
    while b <= last and sents[last + 1][1] - sents[b][0] > size:
        b += 1
    return b


def chunk_spans(text: str, size: int = CHUNK_CHARS,
                overlap: int = OVERLAP) -> List[Tuple[int, int]]:
    """`(start, end)` character offsets into the ORIGINAL `text`, such that `text[start:end]` IS
    the chunk.

    Offsets are the citation primitive: they are what lets a consumer highlight the exact source
    region a passage came from. `text` is NOT stripped first — a leading-whitespace document
    yields a first span whose start is greater than 0, because an offset into a normalized copy
    would point at the wrong place in the document the user actually has.

    Spans are emitted in reading order with non-decreasing starts and strictly increasing ends,
    and are always within `[0, len(text)]`. Consecutive spans may OVERLAP by up to `overlap`
    characters (see `_carry_start`); they are not a partition.
    """
    text = text or ""
    sents = _sentence_spans(text)
    if not sents:
        return []

    out: List[Tuple[int, int]] = []
    i = 0
    n = len(sents)
    while i < n:
        start, end = sents[i]
        if end - start > size:
            # Oversized sentence: no boundary exists to split on, so hard-split it on the
            # character window — the same fallback the old fixed-window chunker used, now
            # producing spans like everything else so an unpunctuated blob is still citable.
            #
            # The loop stops as soon as a window reaches `end` rather than striding blindly to
            # it. A plain `range(start, end, step)` emits a final short window whenever the
            # remainder is under `size` — and that window is WHOLLY CONTAINED in its
            # predecessor, so it indexes a duplicate passage and offers a citation target that
            # is a strict subset of another. Ending here drops nothing: the window that
            # triggers the break already covers through `end`.
            step = max(1, size - overlap)
            j = start
            while j < end:
                out.append((j, min(j + size, end)))
                if j + size >= end:
                    break
                j += step
            i += 1
            continue

        # Pack whole sentences while the SPAN (original whitespace included, so the measurement
        # is of the real chunk) stays inside the cap. An oversized sentence fails this test on
        # its own length, so it is always left to the branch above.
        j = i
        while j + 1 < n and sents[j + 1][1] - start <= size:
            j += 1
        out.append((start, sents[j][1]))
        if j + 1 >= n:
            break
        i = _carry_start(sents, i, j, size, overlap)
    return out


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP) -> List[str]:
    """Sentence-boundary-aware chunking with bounded overlap.

    Packs whole sentences into chunks up to `size` characters; each chunk after the first begins
    up to `overlap` characters EARLIER than the previous one ended (on a sentence boundary), so
    context isn't lost at the seam. A single sentence longer than `size` is hard-split on the
    character window so an unpunctuated blob still gets chunked. Deterministic and stdlib-only —
    no heavy NLP dependency.

    Defined as a slice of `chunk_spans` so the strings and the offsets can never disagree: any
    caller holding a chunk can be handed its span, and the span will resolve to that exact string.
    """
    return [text[s:e] for s, e in chunk_spans(text, size, overlap)]


def _regions(text: str, sections: List["Section"]) -> List[Tuple[int, int, Optional["Section"]]]:
    """`sections` reduced to ORDERED, DISJOINT, GAP-FREE regions covering all of `text`.

    Extractors are third-party parsers behind our own wrapper, so the section list is untrusted
    input: it can arrive unsorted, overlapping, inverted, or pointing off the end of the text.
    Normalizing once here means the chunk loop below never has to reason about any of that, and
    the two properties that matter survive malformed input:
      * gap-free — every character still belongs to exactly one region, so a preamble before the
        first heading (usually the abstract) is chunked rather than dropped;
      * disjoint — no passage is indexed twice, which would give one piece of text two competing
        citation targets.
    Where two sections claim the same characters the EARLIER one keeps them, and a section wholly
    contained in an earlier one contributes nothing; that is arbitrary but it is deterministic,
    which is what an offset-based citation needs.
    """
    n = len(text)
    clipped: List[Tuple[int, int, "Section"]] = []
    for sec in sections:
        start = max(0, min(n, sec.start))
        end = max(0, min(n, sec.end))
        if end > start:                       # inverted and empty sections carry no information
            clipped.append((start, end, sec))
    clipped.sort(key=lambda r: (r[0], r[1]))

    out: List[Tuple[int, int, Optional["Section"]]] = []
    cursor = 0
    for start, end, sec in clipped:
        if end <= cursor:                     # wholly inside a section already emitted
            continue
        if start > cursor:                    # text between sections belongs to no section
            out.append((cursor, start, None))
            cursor = start
        out.append((max(start, cursor), end, sec))
        cursor = end
    if cursor < n:
        out.append((cursor, n, None))
    return out


def chunk_spans_structured(text: str, sections: List["Section"], size: int = CHUNK_CHARS,
                           overlap: int = OVERLAP) -> List[Tuple[int, int, Optional["Section"]]]:
    """Chunk within section boundaries, so no chunk straddles a heading.

    WHY: a chunk spanning two sections mixes two topics into one embedding, and its citation
    cannot say which section it came from. Research consensus is that for documents with real
    structure, splitting on that structure is sufficient AND cheaper than embedding-based
    semantic chunking — which is why semantic chunking is deferred rather than built.

    Returns `(start, end, section_or_None)`, in reading order, with `text[start:end]` still the
    chunk exactly. With no sections this is EXACTLY `chunk_spans`, so a structureless document's
    boundaries do not move and the eval delta stays attributable to the documents that actually
    have structure — that identity is the reason the fallback is a literal delegation and not a
    single section spanning the document (which would chunk the same text but is one refactor
    away from not doing so).

    Text outside every section (a preamble before the first heading) is chunked with section
    None — it is real content, and an abstract is exactly the kind of thing that lives there.
    Overlap is applied WITHIN a region, never across one: the backward extension that gives the
    next chunk its context would otherwise reach into the previous section and reintroduce the
    straddle this function exists to prevent.
    """
    text = text or ""
    if not sections:
        return [(s, e, None) for s, e in chunk_spans(text, size, overlap)]

    out: List[Tuple[int, int, Optional["Section"]]] = []
    for start, end, sec in _regions(text, sections):
        body = text[start:end]
        if not body.strip():                  # a whitespace-only region has nothing to cite
            continue
        for s, e in chunk_spans(body, size, overlap):
            out.append((start + s, start + e, sec))
    return out
