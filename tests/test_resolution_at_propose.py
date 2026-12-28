"""Entity resolution at the proposal boundary — one path, whoever is proposing.

`propose()` did no entity resolution. The discipline lived in `handoff.py` rule 1 — a PROMPT — and
was enforced nowhere. That held while agents were the only caller. A bundled extraction model has
no prompt, so the same document down two paths would disagree about ENTITY IDENTITY.

The properties pinned here, in order of how expensive they are to get wrong:

  1. An already-resolved caller is unaffected, byte for byte. This is added to a working path.
  2. Two spellings of one entity produce ONE proposal id — the D12 duplicate fix.
  3. Near matches are NOT silently folded (the fold's measured precision is 0.833).
  4. Merge and alias keys are never rewritten — doing so turns them into silent no-ops.
"""
import pytest

from canongraph import resolution


def _exact(name):
    return {"exact": {"id": f"e:{name}", "name": name, "properties": {"name": name}},
            "is_new": False, "candidates": [], "is_new_suggested": False}


def _near(candidate, score=0.91):
    return {"exact": None, "is_new": True, "is_new_suggested": False,
            "candidates": [{"id": f"e:{candidate}", "name": candidate, "score": score}]}


def _miss():
    return {"exact": None, "is_new": True, "is_new_suggested": True, "candidates": []}


# ── the property that lets this be added to a working path ────────────────────────────────────

def test_an_already_resolved_proposal_is_returned_byte_identical():
    """THE IDEMPOTENCE GUARANTEE. An agent that followed rule 1 already proposes canonical keys, so
    resolution must be a no-op for it — and not merely an equal-valued no-op: the SAME object, so
    the content-addressed proposal id is bit-for-bit what it was before this code existed.

    Without this, every agent proposal would get a new id the day this shipped, and every
    previously-rejected finding would silently reappear as a fresh row.

    DELIBERATE-BREAK (applied, failed, restored): returning `out` unconditionally from
    `resolve_change` instead of the original `change` fails the identity assertion.
    """
    change = {"kind": "entity", "entity_type": "organization", "entity_key": "VELCO",
              "properties": {"name": "VELCO"}}
    out, warnings = resolution.resolve_change(change, lambda n, t: _exact("VELCO"))
    assert out is change, "an already-canonical proposal was rebuilt, changing its id"
    assert warnings == []


def test_two_spellings_of_one_entity_become_one_proposal():
    """THE D12 FIX, and the reason resolution belongs BEFORE the id is computed rather than after.

    The spotter reads "VELCO GmbH" off the page; the agent, having called `resolve`, proposes
    "VELCO". Both resolve to the same canonical key, so both produce the same content-addressed id
    and collide into ONE review row. Two extraction paths into one memory stop doubling the queue.
    """
    from canongraph import proposals

    spotter = {"kind": "entity", "entity_type": "organization", "entity_key": "VELCO GmbH",
               "properties": {"name": "VELCO GmbH"}}
    agent = {"kind": "entity", "entity_type": "organization", "entity_key": "VELCO",
             "properties": {"name": "VELCO"}}
    resolver = lambda n, t: _exact("VELCO")  # noqa: E731

    a, _ = resolution.resolve_change(spotter, resolver)
    b, _ = resolution.resolve_change(agent, resolver)
    assert a["entity_key"] == b["entity_key"] == "VELCO"
    # The name property moves with the key — an entity whose display name disagrees with its
    # identity is worse than one that was never resolved.
    assert a["properties"]["name"] == "VELCO"
    assert proposals.new_proposal_id("document_extraction", a) == \
           proposals.new_proposal_id("document_extraction", b), \
           "the same entity from two paths still produces two proposals"


# ── what must NOT happen ──────────────────────────────────────────────────────────────────────

def test_a_near_match_is_surfaced_but_never_silently_folded():
    """The engine's confident fold ships OFF (`CG_AUTO_RESOLVE`) because its measured precision is
    0.833 — wrong one time in six. Applying it here anyway would override a decision the project
    already made on evidence, at the least visible point in the system: inside a proposal a human
    is about to skim.

    So the key is left alone and the possibility is REPORTED. The warning is what makes it a human
    decision rather than a silent one.

    DELIBERATE-BREAK (applied, failed, restored): returning `top["name"]` from the near-match
    branch regardless of `auto_fold` fails the key assertion.
    """
    change = {"kind": "entity", "entity_type": "organization", "entity_key": "Acme Inc",
              "properties": {"name": "Acme Inc"}}
    out, warnings = resolution.resolve_change(change, lambda n, t: _near("Acme, Inc."),
                                              auto_fold=False)
    assert out["entity_key"] == "Acme Inc", "a 0.833-precision fold was applied silently"
    assert out is change, "a near match rewrote the proposal and changed its id"
    assert warnings and warnings[0]["basis"] == "near_match"
    assert warnings[0]["applied"] is False
    assert warnings[0]["candidate"] == "Acme, Inc."


def test_the_confident_fold_applies_only_when_the_project_switch_is_on():
    """`CG_AUTO_RESOLVE` is the existing switch; this must not introduce a second one. cli.py:77
    documents what happens in this codebase when two resolvers disagree."""
    change = {"kind": "entity", "entity_type": "organization", "entity_key": "Acme Inc",
              "properties": {"name": "Acme Inc"}}
    out, warnings = resolution.resolve_change(change, lambda n, t: _near("Acme, Inc."),
                                              auto_fold=True)
    assert out["entity_key"] == "Acme, Inc."
    assert warnings[0]["basis"] == "confident_fold"


def test_auto_fold_reads_the_same_env_var_as_the_write_path(monkeypatch):
    monkeypatch.delenv("CG_AUTO_RESOLVE", raising=False)
    assert resolution.auto_fold_enabled() is False
    monkeypatch.setenv("CG_AUTO_RESOLVE", "on")
    assert resolution.auto_fold_enabled() is True


@pytest.mark.parametrize("kind", ["merge", "alias", "extend", "drift"])
def test_identity_decisions_are_never_rewritten(kind):
    """⚠️ THE CARVE-OUT THAT MATTERS MOST.

    A merge proposal deliberately names a LOSER and a WINNER. Canonicalising the loser to the
    winner would turn it into a no-op that silently does nothing while appearing to work — the
    user accepts a merge, and nothing merges. Alias is the same shape of statement.

    These are identity DECISIONS about the graph rather than facts that happen to name entities,
    which is also why they never auto-accept at any confidence.

    DELIBERATE-BREAK (applied, failed, restored): removing `merge`/`alias` from UNRESOLVED_KINDS
    collapses loser_key onto winner_key and fails this.
    """
    change = {"kind": kind, "entity_type": "organization",
              "loser_key": "Acme Inc", "winner_key": "Acme, Inc.",
              "alias_key": "Acme Inc", "canonical_key": "Acme, Inc.", "property": "sector"}
    out, warnings = resolution.resolve_change(change, lambda n, t: _exact("Acme, Inc."))
    assert out is change
    assert warnings == []
    assert out.get("loser_key") == "Acme Inc", "a merge's loser was canonicalised into its winner"


def test_a_relationship_resolves_both_ends():
    """A relationship names two entities and both are identity-bearing. Resolving only one end
    produces an edge that is half-canonical — the worst of both, because it looks resolved."""
    change = {"kind": "relationship", "rel_key": "works_for",
              "from_type": "person", "from_key": "Varga, Marisa",
              "to_type": "organization", "to_key": "VELCO GmbH"}
    names = {"Varga, Marisa": "Marisa Varga", "VELCO GmbH": "VELCO"}
    out, warnings = resolution.resolve_change(change, lambda n, t: _exact(names[n]))
    assert out["from_key"] == "Marisa Varga"
    assert out["to_key"] == "VELCO"
    assert {w["field"] for w in warnings} == {"from_key", "to_key"}


def test_an_unknown_entity_passes_through_untouched():
    """A genuinely new entity is the common case for a first document. It must not be bent onto
    whatever happened to be closest."""
    change = {"kind": "entity", "entity_type": "organization", "entity_key": "Novel Corp",
              "properties": {"name": "Novel Corp"}}
    out, warnings = resolution.resolve_change(change, lambda n, t: _miss())
    assert out is change
    assert warnings == []


def test_a_failing_resolver_does_not_break_propose():
    """Resolution improves a proposal that is already valid without it. A resolver that raises —
    a locked memory, a backend hiccup — must not convert a working `propose` into an error.

    DELIBERATE-BREAK (applied, failed, restored): removing the try/except in `_resolve_key`
    propagates the exception and fails this.
    """
    def boom(name, entity_type):
        raise RuntimeError("graph is held by another process")

    change = {"kind": "entity", "entity_type": "organization", "entity_key": "VELCO",
              "properties": {"name": "VELCO"}}
    out, warnings = resolution.resolve_change(change, boom)
    assert out is change
    assert warnings == []


# ── through the real engine, not the pure function ────────────────────────────────────────────

@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTO_RESOLVE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("res", topology_src="topologies/personal.yaml")
    P.set_active_profile("res")
    S._reset_backend()
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Marisa Varga",
               "payload": {"properties": {"name": "Marisa Varga", "role": "CEO"}}}])
    yield S
    S._reset_backend()


def test_two_extraction_paths_produce_one_review_row(engine):
    """THE WHOLE POINT, end to end through the real engine.

    The agent proposes the canonical spelling because rule 1 told it to. The spotter proposes what
    it read off the page. Before this, that was two rows in the review queue for one person, and
    at forty documents it is the queue-doubling D9 and D13 exist to prevent.

    MEASURED here: identical proposal id, `deduped` true, ONE row.

    DELIBERATE-BREAK (applied, failed, restored): moving the `resolve_change` call to AFTER
    `_proposals.build` — so the id is computed from the unresolved change — produces two distinct
    ids and fails on the queue length. That mutation is the natural "tidy this up" edit, which is
    why the ordering is commented at the call site.
    """
    agent = engine.propose("document_extraction",
                           {"kind": "entity", "entity_type": "person",
                            "entity_key": "Marisa Varga",
                            "properties": {"name": "Marisa Varga", "role": "CEO"}},
                           confidence=0.5)
    spotter = engine.propose("document_extraction",
                             {"kind": "entity", "entity_type": "person",
                              "entity_key": "Varga, Marisa",
                              "properties": {"name": "Varga, Marisa", "role": "CEO"}},
                             confidence=0.5)

    assert agent["proposal_id"] == spotter["proposal_id"]
    assert spotter["deduped"] is True
    assert spotter["change"]["entity_key"] == "Marisa Varga"
    assert len(engine.list_proposals().get("proposals", [])) == 1


def test_the_caller_is_told_its_key_was_rewritten(engine):
    """Resolution changed what the caller sent. An extractor that proposed "Varga, Marisa" and
    receives a proposal keyed "Marisa Varga" must be able to SEE that, or it reports a fact it
    did not make and cannot distinguish a dedup from a silent rewrite."""
    r = engine.propose("document_extraction",
                       {"kind": "entity", "entity_type": "person",
                        "entity_key": "Varga, Marisa",
                        "properties": {"name": "Varga, Marisa", "role": "CEO"}},
                       confidence=0.5)
    w = r.get("resolution_warnings") or []
    assert w, "the caller was not told its entity key changed"
    assert w[0]["from"] == "Varga, Marisa" and w[0]["to"] == "Marisa Varga"
    assert w[0]["basis"] == "exact"
