"""The conductor: the local model (Qwen-class 4B via llama-server, canongraph/llm.py) doing real
work — and every piece of that work landing as an EVENT, so replay never calls the model.

    schema_design   corpus sample -> model proposes types/relationships -> GLiNER2 grounds them
                    -> diff vs the effective topology -> `schema_change` proposals (origin `model`)
    fill            after the spotter: relations + properties for each chunk's salient entities,
                    each with an exact quote located in the source -> proposals, basis
                    `model_extracted`, never auto-accepted
    adjudicate      pending conflicts / identity questions -> `proposal_advice` events (advisory;
                    never a resolution)
    answer          Ask: search -> model answers from numbered passages with [n] citations ->
                    deterministic grounding check per sentence (query time; nothing persisted)
    jobs            background jobs + the per-document pass the extraction worker runs

The three invariants (HANDOFF.md): the model conducts, the log remembers, replay obeys the log;
the fast path never waits on the model; the checker checks grounding, not quality. With no model
endpoint every entry point degrades to what the engine did before (nothing asked, nothing filed).
"""
from .answer import answer, check_sentence  # noqa: F401
from .common import BASIS_MODEL_EXTRACTED, BASIS_MODEL_PROPOSED, locate_quote  # noqa: F401
