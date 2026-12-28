"""Compare a candidate against what the memory ALREADY KNOWS, and choose what it means.

WHERE THIS CAME FROM. A user: *"entity, conflict resolution, contradictory statements, etc. are tracked
as things are uploaded (e.g., upload a call transcript and it raises conflicting information in a
previously uploaded doc)."* And, from the round before: one SOW produced 220 review rows, and a
second document produced 171 more.

⚠️ THE PIPELINE ONLY KNOWS ONE VERB, AND IT IS `ADD`. Every candidate is treated as a NEW candidate.
A document that restates something the graph already holds produces a proposal anyway. A document
that REFINES a known fact produces a second, competing fact. A document that CONTRADICTS one
produces a duplicate rather than a correction. That is why the queue is unmanageable — not because
extraction is noisy, but because nothing in the pipeline can say *"we already know this."*

Every threshold tuned in this codebase was an attempt to shrink the queue by extracting LESS. The
right move is to extract the same amount and DECIDE BETTER about what each finding means relative to
what is already known:

    NOOP      already present, same value          -> never becomes a queue row
    UPDATE    same entity, a property it lacks     -> enriches, rather than competing
    CONFLICT  same single-valued property, differs -> surfaced AS a disagreement
    ADD       genuinely new                        -> an ordinary proposal

**NOOP is what collapses a 171-row queue.** Not a higher threshold.

⚠️ THIS MODULE IS PURE AND DECIDES NOTHING ABOUT TRUTH. It is handed the candidate and a snapshot of
what the graph holds, and returns a verb plus its reason. It never writes, never resolves identity
(that already happened, upstream in `propose`), and never adjudicates which of two conflicting values
is right — a CONFLICT is routed to a human WITH BOTH SIDES, exactly as `contradictions` does for
facts already in the graph. Keeping it pure is also what makes the four verbs testable without a
store, which is where the interesting cases live.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

# ⚠️ IMPORTED FROM `contradictions`, NOT REIMPLEMENTED, AND THE UNDERSCORES ARE ACCEPTED ON PURPOSE.
# "Is this the same value?" must mean ONE thing in this codebase. `contradictions` already decided
# that "  boston " equals "Boston" and that 1 equals 1.0 — a formatting difference is not a
# disagreement. A second copy here would drift, and the drift would be invisible: this module would
# call something a CONFLICT that the contradictions surface then declined to report, or the reverse.
# Two subsystems disagreeing about what disagreement MEANS is worse than one private import.
from .contradictions import _is_empty, _normalize_value, values_agree

# The four verbs. Strings rather than an enum because they cross the REST boundary into proposal
# rows and a UI, and an enum would just be serialized back to these anyway.
NOOP = "noop"
UPDATE = "update"
CONFLICT = "conflict"
ADD = "add"

# Identity is not an assertion ABOUT the entity — it is how the entity was found. `name` matching is
# what "we already know this" MEANS, so counting it as new information would make every restatement
# of a known entity look like an enrichment.
_IDENTITY_FIELDS = frozenset({"name"})


def _informative(props: Optional[Dict]) -> Dict[str, Any]:
    """The properties that actually assert something: not identity, not empty."""
    out = {}
    for k, v in (props or {}).items():
        if k in _IDENTITY_FIELDS or _is_empty(v):
            continue
        out[k] = v
    return out


def decide(change: Dict, known: Optional[Dict],
           single_valued: Optional[set] = None) -> Dict[str, Any]:
    """What does this candidate MEAN relative to what is already known?

    `change` is a resolved proposal change (identity already canonicalised upstream — this module
    would otherwise decide that "VELCO GmbH" is new when the graph holds "VELCO").
    `known` is what the graph currently holds for that entity: its properties, or None when the
    entity does not exist yet.
    `single_valued` is the set of property keys the topology declares single-valued — the ONLY
    properties on which a difference is a contradiction rather than a second legitimate value.

    ⚠️ `single_valued` IS OPT-IN AND STAYS OPT-IN. Guessing which properties may hold only one value
    produces a firehose of false conflicts on genuinely multi-valued ones — a company has many
    `sector` tags and exactly one `headquarters`, and nothing in the data says which is which. The
    same decision `contradictions` already made, for the same reason; with no annotations this
    module reports UPDATE where it would otherwise report CONFLICT, which is the safe direction.
    """
    kind = (change or {}).get("kind")
    if kind == "relationship":
        return _decide_relationship(change, known)
    if kind != "entity":
        # merge · alias · extend · drift are DECISIONS about the schema or about identity, not
        # observations that can already be known. Reconciling them against entity properties would
        # be a category error, and an `extend` that got NOOP'd would silently drop a schema change.
        return {"verb": ADD, "reason": f"{kind} proposals are decisions, not observations"}

    incoming = _informative(change.get("properties"))
    if known is None:
        return {"verb": ADD, "reason": "no entity of this type and key exists yet"}

    existing = _informative(known.get("properties") if "properties" in known else known)
    sv = set(single_valued or ())

    new_props, conflicts, agreed = {}, {}, []
    for key, value in incoming.items():
        if key not in existing:
            new_props[key] = value
            continue
        if values_agree(existing[key], value):
            agreed.append(key)
            continue
        # A difference. Whether it is a CONTRADICTION depends entirely on the topology.
        if key in sv:
            conflicts[key] = {"known": existing[key], "incoming": value}
        else:
            new_props[key] = value

    if conflicts:
        return {
            "verb": CONFLICT,
            "reason": ("this disagrees with what the memory already holds for "
                       + ", ".join(sorted(conflicts))),
            "conflicts": conflicts,
            # An UPDATE riding along with a CONFLICT is still real information; reporting only the
            # conflict would lose it, and re-proposing later would look like a new finding.
            "new_properties": new_props,
        }
    if new_props:
        return {"verb": UPDATE, "reason": "adds " + ", ".join(sorted(new_props)),
                "new_properties": new_props}

    # ⚠️ THE VERB THAT COLLAPSES THE QUEUE. Everything this candidate asserts is already held, with
    # the same values. It is not wrong and it is not new — it is a restatement, and a restatement
    # does not need a human.
    return {"verb": NOOP,
            "reason": ("already known" + (" (" + ", ".join(sorted(agreed)) + " agree)"
                                          if agreed else ""))}


def _decide_relationship(change: Dict, known: Optional[Dict]) -> Dict[str, Any]:
    """An edge is present or it is not — there is no partial version of one.

    Edges carry properties in this schema, but a differing edge property is NOT treated as a
    conflict here: `single_valued` is declared on ENTITY types, so there is no topology annotation
    that could say whether a second value on an edge is a disagreement or an addition. Reporting
    CONFLICT without that annotation is the guessing this module refuses to do."""
    if not known or not known.get("exists"):
        return {"verb": ADD, "reason": "this relationship is not in the graph yet"}
    return {"verb": NOOP, "reason": "this relationship is already in the graph"}


def summarize(decisions) -> Dict[str, int]:
    """Counts per verb — the sentence an ingest should report.

    "12 new, 3 enriched, 1 disagreement, 154 already known" is the honest account of what a document
    did to a memory, and it is the number a user was never shown: a 171-row queue with no indication
    that most of it restated the previous upload."""
    out = {NOOP: 0, UPDATE: 0, CONFLICT: 0, ADD: 0}
    for d in decisions or ():
        verb = (d or {}).get("verb")
        if verb in out:
            out[verb] += 1
        elif isinstance(verb, str):
            # 2.1 (canongraph/autonomy/review.py): corroborate / repeats / history — counted only
            # when they occur, so the four-verb summary of a memory without them is unchanged.
            out[verb] = out.get(verb, 0) + 1
    return out
