"""Earned autonomy (CanonGraph 2.1 Track A): the graph writes what it is confident about, shows
every write, and a type only earns auto-write rights once a MEASURED precision clears a bar.

THE PIECES, each its own module so the policy stays testable without a server:

  trust.py          every accepted fact's trust state — `confirmed` (a person), `agent` (an agent's
                    explicit write), `auto` (the policy) — FOLDED FROM THE LOG (resolution events,
                    direct fact events, verification markers, spot-check answers). Deterministic:
                    the same log folds to the same states, so a rebuild changes nothing.
  independence.py   how many INDEPENDENT sources state a claim: distinct documents by content hash,
                    versions of one document counted once, near-duplicate documents (MinHash over
                    word shingles) collapsed, and copy-pasted passages (shingle overlap of the
                    cited context) collapsed. Extractor agreement is recorded, never counted.
  timescope.py      dates in a quote ("since July", "in Q2 2026") -> valid_from / as_of, and the
                    rule that two time-scoped values of a single-valued property are a HISTORY.
  policy.py         the per-(kind, type) mode — off / earning / on — the promotion and demotion
                    rule (Wilson lower bound over spot-check answers), user overrides, the hard
                    exclusions, and `decide(features)`: one finding -> auto or review, with why.
  features.py       the facts about one finding the policy reads (verified quote, sources,
                    conflicts, endpoints, scorer) — computed from the store, never from prose.
  spotcheck.py      the engine-chosen, stratified sample and its answers (the ONLY calibration
                    data; bulk accepts/rejects never count).
  engine.py         the sweep: evaluate pending extractor findings and auto-accept the eligible
                    ones through the ordinary accept path, recorded as `auto`.
  activity.py       the human-readable feed of what the engine did, and exact group undo.
  events.py         the event kinds this track adds to the log.

THE TENTATIVE TIER (round 2). A GLiNER2 finding that passes every gate (a verified quote, typed and
in-graph endpoints, no model veto, not a conflict / history / change of a held value, never a merge,
alias or schema change) but that the policy does not yet accept is WRITTEN AT ONCE with trust
`tentative`: visible (drawn dashed), usable by search, the graph arm (at half weight) and answers,
always shown with its trust and evidence. It becomes `auto` when the policy would accept it (a
`trust_upgraded` event: a second independent source, or an earned type), `confirmed` on a
spot-check `right`; a spot-check `wrong` removes it, a contradicting finding re-opens it, and an
activity undo takes it (and any upgrade) back exactly. The review queue then holds only what
needs a person. Precision GUARANTEES (the Wilson bound) apply to `auto` and `confirmed`, never to
`tentative` — which is exactly why it is labelled. Round 3: tentative facts below the `on` threshold are
spot-checked in their own stratum (their answers settle them but never calibrate), and the tier
defaults ON only while the local model can veto (measured: 91% right with the veto, 74% without);
otherwise it is a person's choice — `CG_AUTONOMY_TENTATIVE=on|off` (operator) > the memory's
`autonomy_setting` (admin, `POST /api/v1/autonomy {tentative}`) > auto. `GET /api/v1/autonomy`
reports the effective mode and why.

HOW THIS COMPOSES WITH D9 (the agent-confidence gate). D9 is unchanged: an AGENT that proposes with
its own structured `confidence` at or above the memory's `auto_accept_min` is accepted without a
person, and that acceptance is recorded with trust `agent` — the agent vouched for it, so it is
neither calibrated by spot-checks nor counted in any type's precision. This module governs the
OTHER producer: the engine's own extractors (the bundled GLiNER2 spotter and the local model),
whose scores are softmaxes, not judgements. They never reach D9's threshold (the spotter proposes
with `confidence=None`); their acceptance is decided here, per type, and recorded as `auto`. The
hard exclusions (merge, alias, extend, schema_change — identity and schema decisions) are the SAME
list for both paths (`proposals.NEVER_AUTO_ACCEPT_KINDS`), and D13 still holds: nothing a document
says can change a mode, a threshold or a bar — modes move only on spot-check answers a person
gave, or on a person's explicit override.
"""
