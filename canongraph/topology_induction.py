"""Building a memory's SHAPE from the documents already in it.

WHERE THIS CAME FROM. A user, after watching a diligence SOW get typed through a code vocabulary:
*"I am confused why we would have set topologies? ... make it so in-app you can define the topology
or have the model generate it based on a prompt or information the user can submit, then they click
a button and it builds it based on all uploaded documents."*

Today `handoff.build_topology_prompt` designs a shape from ONE document. That is the right idea
aimed at too little material: a single deck yields the topics that deck happens to cover, and the
type it does not mention is the type the vocabulary will be missing forever — which is exactly how
`SOW` ended up typed as `technology` (the diligence topology has no `document` type at all).

⚠️ WHY THIS DOES NOT BREAK THE "NO LLM AT INDEX TIME" RULE. Schema induction happens ONCE PER
MEMORY, not once per document. It is a design-time decision, not an indexing step, so a model may
be used here without touching the LazyGraphRAG stance — which was always about keeping linguistic
reasoning out of the per-document path, not about banning judgement everywhere. Judging "what types
does this corpus want?" is exactly what GLiNER2 structurally cannot do (it needs the types handed to
it) and what a reading model is good at.

THIS MODULE IS THE PART THAT NEEDS NO MODEL. Choosing WHICH text to reason over, and CHECKING that a
proposed type is attested in the material, are both deterministic. Keeping them here means the agent
path and the offline path share one sampler and one grounding check, so the two surfaces cannot
disagree about what the corpus contains — the same parity rule the extraction schema follows.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

# A chunk shorter than this is very unlikely to carry a distinction worth naming a type after: page
# furniture, a heading on its own, a stray caption. Not a quality judgement about the document — a
# filter on what can possibly inform a SCHEMA decision.
_MIN_INFORMATIVE_CHARS = 200

DEFAULT_SAMPLE = 15      # GraphRAG's default for the same job, and a sane amount of text to read


def sample_corpus(chunks: Iterable[Dict[str, Any]], k: int = DEFAULT_SAMPLE,
                  min_chars: int = _MIN_INFORMATIVE_CHARS) -> List[Dict[str, Any]]:
    """Up to `k` chunks chosen to REPRESENT the whole corpus, deterministically.

    ⚠️ COVERAGE BEATS TYPICALITY HERE, AND THAT IS THE OPPOSITE OF WHAT RETRIEVAL WANTS. The obvious
    approach — embed everything and take the k nearest the centroid, as GraphRAG's `auto` selection
    does — finds the most TYPICAL passages. For schema induction that is the wrong target: the
    centroid of a diligence corpus is boilerplate, and a type mentioned in only one document still
    deserves a place in the vocabulary. Under-sampling rare-but-real types is precisely the failure
    that leaves you with no `document` type and a SOW filed under `technology`.

    So this samples for VARIETY:

      * ROUND-ROBIN ACROSS DOCUMENTS. Every document contributes one chunk before any document
        contributes two. A 200-page CIM cannot drown a 3-page memo whose whole subject is a type
        nothing else mentions.
      * SPREAD WITHIN A DOCUMENT. Successive picks from the same document come from evenly spaced
        positions, not consecutive chunks — the front matter of a deck is not a description of it.

    ⚠️ DETERMINISTIC, DELIBERATELY — no sampling RNG anywhere. A topology is ADDITIVE-ONLY, so what
    this informs is close to permanent. Pressing the button twice and being offered different types
    would make the decision feel arbitrary at the exact moment it is least reversible, and would make
    any measurement of induction quality impossible to reproduce.

    Short chunks are filtered, but the filter FAILS OPEN: if it would empty the pool (a corpus of
    terse notes), the unfiltered chunks are used instead. Returning nothing here would report "we
    could not read your documents" for a memory whose documents are simply brief."""
    rows = [c for c in chunks if (c or {}).get("text")]
    if not rows or k <= 0:
        return []

    informative = [c for c in rows if len(c.get("text") or "") >= min_chars]
    pool = informative or rows          # fail open — see docstring

    # Group by document, preserving the store's deterministic (version, index) order.
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for c in pool:
        by_doc.setdefault(c.get("doc_id") or c.get("document_version_id") or "", []).append(c)
    docs = sorted(by_doc)               # sorted so the result never depends on dict iteration order

    # How many rounds each document will be asked for, so within-document spread can be computed
    # up front rather than drifting as the loop runs.
    per_doc: Dict[str, int] = {d: 0 for d in docs}
    remaining = min(k, len(pool))
    while remaining > 0:
        progressed = False
        for d in docs:
            if remaining <= 0:
                break
            if per_doc[d] < len(by_doc[d]):
                per_doc[d] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break                       # every document exhausted

    picked: List[Dict[str, Any]] = []
    for d in docs:
        want = per_doc[d]
        items = by_doc[d]
        if want <= 0:
            continue
        if want >= len(items):
            picked.extend(items)
            continue
        # Evenly spaced positions across the document. The +0.5 centres each pick inside its band,
        # so a single pick lands mid-document rather than on the title page.
        step = len(items) / want
        for j in range(want):
            picked.append(items[int((j + 0.5) * step)])

    # Back into corpus order so a person reading the sample reads it in a natural sequence.
    order = {id(c): i for i, c in enumerate(pool)}
    picked.sort(key=lambda c: order.get(id(c), 0))
    return picked[:k]


def coverage(samples: Iterable[Dict[str, Any]], all_chunks: Iterable[Dict[str, Any]]) -> Dict:
    """What the sample actually covers — shown to the user BEFORE they accept a shape built from it.

    D13's rule is that the set being decided is visible and counted before it is pressed, and a
    topology is the highest-leverage bulk decision in the system: additive-only, so every mistake is
    permanent. "Built from 15 passages across 4 of your 4 documents" is the difference between a
    considered decision and a button press."""
    samples = list(samples)
    all_chunks = list(all_chunks)
    sampled_docs = {c.get("doc_id") for c in samples if c.get("doc_id")}
    corpus_docs = {c.get("doc_id") for c in all_chunks if c.get("doc_id")}
    missed = sorted(corpus_docs - sampled_docs)
    return {
        "chunks_sampled": len(samples),
        "chunks_total": len(all_chunks),
        "documents_sampled": len(sampled_docs),
        "documents_total": len(corpus_docs),
        # Named, not just counted: "3 of 4 documents" invites the question "which one?", and a
        # document contributing nothing to the vocabulary is exactly what a person needs to notice.
        "documents_missed": missed,
        "characters": sum(len(c.get("text") or "") for c in samples),
    }


def ground_candidates(candidates: Iterable[Dict[str, Any]],
                      spotted: Dict[str, List[Any]]) -> List[Dict[str, Any]]:
    """Filter proposed entity types down to those the material actually ATTESTS.

    ⚠️ THE FAILURE THIS EXISTS TO PREVENT is the documented one for LLM schema induction: a model
    asked to design a schema will confidently propose fields that are absent from the data. The
    countermeasure in the literature is closed-world grounding — restrict the output to what is
    attested, and let deterministic methods decide structure before semantic naming happens.

    Here that is concrete and cheap: run the SAME extractor the memory will actually use over the
    SAME sampled passages, with the proposed types as its schema, and count the spans that come
    back. A type nothing matches is not a type this corpus wants, however plausible it sounds.

    `spotted` maps type key -> matched spans. Returns every candidate annotated with its support,
    ORDERED BY SUPPORT and WITHOUT DROPPING ANYTHING — the decision is the user's. A silently
    filtered list would hide the most interesting cases: a type with zero support is either a bad
    proposal or a real distinction this corpus states in words the extractor missed, and those two
    are worth telling apart by eye rather than by threshold."""
    out = []
    for c in candidates:
        key = (c or {}).get("key")
        spans = list(spotted.get(key) or []) if key else []
        surfaces, seen = [], set()
        for s in spans:
            text = getattr(s, "surface", None) or (s.get("surface") if isinstance(s, dict) else None)
            if text and text not in seen:
                seen.add(text)
                surfaces.append(text)
        out.append({
            **c,
            "support": len(spans),
            "distinct_surfaces": len(seen),
            # A handful of real examples persuades where a count does not: "organization — 12 spans
            # (VELCO, Cobalt, SVP)" is checkable at a glance, "organization — 12" is not.
            "examples": surfaces[:5],
            "attested": bool(spans),
        })
    out.sort(key=lambda c: (-c["support"], c.get("key") or ""))
    return out
