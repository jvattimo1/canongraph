"""Shared pieces of the conductor: asking the model, recording who answered, finding a quote.

Everything here is deterministic except `ask`, which is the ONLY place the conductor reaches the
model — and it reaches it through `llm.decide(strict=True)`, so a model that went away raises
`llm.ModelUnavailable` (the caller fails its job and files nothing) while a model that answered
badly returns None (the caller skips that one question).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .. import llm

# The basis a model-made proposal carries, so the review surface can say "the local model read
# this" rather than "the extractor found this span". Distinct from spotter.BASIS_EXTRACTED.
BASIS_MODEL_EXTRACTED = "model_extracted"
BASIS_MODEL_PROPOSED = "model_proposed"       # a schema change the model suggested


def env_float(name: str, default: float) -> float:
    try:
        v = os.getenv(name)
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def env_int(name: str, default: int) -> int:
    try:
        v = os.getenv(name)
        return int(v) if v not in (None, "") else default
    except ValueError:
        return default


def available() -> bool:
    """Is a local model endpoint configured? (Reachability is discovered by asking.)"""
    return llm.configured()


def ask(task: str, schema: Mapping[str, Any], prompt: str, inputs: Iterable[Any], *,
        max_tokens: int = 1024, timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """One schema-constrained question. None = answered off-schema (skip it); raises
    llm.ModelUnavailable = the model is gone (fail the job, file nothing)."""
    return llm.decide(task, schema, prompt, inputs, max_tokens=max_tokens, timeout=timeout,
                      strict=True)


def provenance(decision: Mapping[str, Any]) -> Dict[str, Any]:
    """What a model-made event carries so the log can answer "which model said this, from what?"
    — model id AND weights hash, the hash of the exact request, the input chunk ids. Not the raw
    text: the parsed, checked output is what the event itself encodes."""
    return {"task": decision.get("task"), "model_id": decision.get("model_id"),
            "model_sha256": decision.get("model_sha256"),
            "prompt_sha256": decision.get("prompt_sha256"),
            "input_ids": list(decision.get("input_ids") or [])}


# ── locating a quote ─────────────────────────────────────────────────────────────────────────

_WS = re.compile(r"\s+")
_FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                       "–": "-", "—": "-", " ": " "})


def _normalised(text: str) -> Tuple[str, List[int]]:
    """`text` with whitespace runs collapsed to one space and typographic quotes/dashes folded,
    plus a map from each normalised character back to its offset in `text`."""
    out, where = [], []
    prev_space = False
    for i, ch in enumerate(text):
        ch = ch.translate(_FOLD)
        if ch.isspace():
            if prev_space:
                continue
            prev_space = True
            out.append(" ")
        else:
            prev_space = False
            out.append(ch)
        where.append(i)
    return "".join(out), where


MIN_QUOTE_CHARS = 6


def locate_quote(text: str, quote: str) -> Optional[Tuple[int, int]]:
    """Where `quote` sits in `text`, as (start, end) offsets that SLICE THE SOURCE, or None.

    ⚠️ THE MODEL'S QUOTE IS A CLAIM, NOT A CITATION. A generative model paraphrases while believing
    it quotes; a citation that does not slice the source is worse than none, because it looks like
    proof. So the span is FOUND here, deterministically, and never taken from the model:
      1. exact substring (first occurrence — deterministic);
      2. the same text modulo whitespace runs and typographic quotes/dashes (a model routinely
         collapses a line break into a space). The returned offsets still slice the ORIGINAL text.
    Nothing looser — no case folding, no fuzzy match. A quote the model altered is dropped."""
    if not isinstance(text, str) or not isinstance(quote, str):
        return None
    q = quote.strip()
    if len(q) < MIN_QUOTE_CHARS:
        return None
    i = text.find(q)
    if i >= 0:
        return i, i + len(q)
    nt, where = _normalised(text)
    nq, _ = _normalised(q)
    nq = nq.strip()
    if len(nq) < MIN_QUOTE_CHARS:
        return None
    j = nt.find(nq)
    if j < 0:
        return None
    start = where[j]
    end = where[j + len(nq) - 1] + 1
    return start, end


def verified_span(text: str, quote: str) -> Optional[Dict[str, Any]]:
    """`locate_quote`, then the spotter's own load-bearing check (`_verified_span`): the offsets
    must slice exactly the surface they claim. One implementation of "is this a real citation"."""
    at = locate_quote(text, quote)
    if at is None:
        return None
    from ..spotter import _verified_span
    return _verified_span(text, {"start": at[0], "end": at[1], "text": text[at[0]:at[1]],
                                 "confidence": 0.0})


def chunk_evidence(chunk: Mapping[str, Any], doc_id: str, start: int, end: int) -> Dict[str, Any]:
    """A chunk-relative span -> a document-relative evidence span (the shift spotter.to_proposals
    documents as the single most likely place for a citation to be subtly wrong)."""
    base = int(chunk.get("char_start") or 0)
    return {"chunk_id": chunk.get("chunk_id"), "doc_id": doc_id,
            "char_start": base + start, "char_end": base + end}


def slug(key: Any, limit: int = 40) -> Optional[str]:
    """A model-suggested name -> a schema key (`^[a-z][a-z0-9_]*$`), or None."""
    if not isinstance(key, str):
        return None
    k = re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")[:limit].strip("_")
    if not k or not k[0].isalpha():
        return None
    return k


def names_in(text: str, names: Sequence[str]) -> List[str]:
    """Which of `names` occur (case-insensitively, as whole words) in `text`."""
    low = text.casefold()
    out = []
    for n in names:
        if n and re.search(r"(?<!\w)" + re.escape(n.casefold()) + r"(?!\w)", low):
            out.append(n)
    return out
