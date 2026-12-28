"""The event kinds earned autonomy adds to the log. Registered into the shared kind registry by one
import at the bottom of `backends/kinds.py`, so both backends validate them identically.

Every one of them is either CONSUMED BY READING THE LOG (materializes=False, like `verification`
and `proposal_advice`) or is a contentless marker whose effect happened at append time
(`activity_undone`, like `retraction`). None writes a projection row, so replay and incremental
apply agree by construction.
"""
from ..backends.kinds import KindHandler, register

SPOTCHECK_VERDICTS = ("right", "wrong", "unsure")
MODES = ("off", "earning", "on")
OVERRIDES = ("review", "trust")
POLICY_CAUSES = ("promotion", "demotion", "override")
KINDS_SCOPED = ("entity", "relationship")


def _str(payload, f, kind):
    v = payload.get(f)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{kind} event requires payload.{f} (a non-empty string)")
    return v


def _validate_spotcheck_answered(store, entity_type, entity_key, payload) -> None:
    """A person's answer to one engine-chosen spot-check card. The stratum (`kind`, `type`) is
    carried verbatim so the precision fold never has to re-derive it from a proposal that a later
    rename or undo may have changed."""
    if not isinstance(payload, dict):
        raise ValueError("spotcheck_answered payload must be an object")
    _str(payload, "proposal_id", "spotcheck_answered")
    if payload.get("verdict") not in SPOTCHECK_VERDICTS:
        raise ValueError(f"spotcheck_answered verdict must be one of {SPOTCHECK_VERDICTS}, got "
                         f"{payload.get('verdict')!r}")
    if payload.get("kind") not in KINDS_SCOPED:
        raise ValueError(f"spotcheck_answered kind must be one of {KINDS_SCOPED}")
    _str(payload, "type", "spotcheck_answered")
    _str(payload, "answered_by", "spotcheck_answered")


def _validate_policy_changed(store, entity_type, entity_key, payload) -> None:
    """A per-(kind, type) policy transition: a promotion or demotion the ENGINE made from
    spot-check statistics (carried in `stats`, so a reader can see why), or a person's override."""
    if not isinstance(payload, dict):
        raise ValueError("autonomy_policy_changed payload must be an object")
    if payload.get("kind") not in KINDS_SCOPED:
        raise ValueError(f"autonomy_policy_changed kind must be one of {KINDS_SCOPED}")
    _str(payload, "type", "autonomy_policy_changed")
    cause = payload.get("cause")
    if cause not in POLICY_CAUSES:
        raise ValueError(f"autonomy_policy_changed cause must be one of {POLICY_CAUSES}")
    if cause == "override":
        if payload.get("override") not in OVERRIDES + (None,):
            raise ValueError(f"autonomy_policy_changed override must be one of {OVERRIDES} or "
                             "null (clear)")
    elif payload.get("mode") not in MODES:
        raise ValueError(f"autonomy_policy_changed mode must be one of {MODES}")
    _str(payload, "actor", "autonomy_policy_changed")


def _validate_finding_scored(store, entity_type, entity_key, payload) -> None:
    """The local model's graded answer about one finding (the JEV-style scorer). Recorded like
    every other model output: the answer IS the event, so replay never re-asks the model."""
    if not isinstance(payload, dict):
        raise ValueError("finding_scored payload must be an object")
    _str(payload, "proposal_id", "finding_scored")
    _str(payload, "task", "finding_scored")
    probs = payload.get("probs")
    if not isinstance(probs, dict) or not probs:
        raise ValueError("finding_scored payload.probs must be a non-empty object")
    for k, v in probs.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= float(v) <= 1.0:
            raise ValueError(f"finding_scored probs[{k!r}] must be a probability, got {v!r}")
    model = payload.get("model")
    if not isinstance(model, dict) or not model.get("model_id"):
        raise ValueError("finding_scored requires payload.model.model_id")


def _validate_activity_undone(store, entity_type, entity_key, payload) -> None:
    """Contentless marker: WHICH activity group was undone, the proposal ids it sent back to
    review, and the idem-key hashes of the events it purged (a tombstone, like `retraction`)."""
    if not isinstance(payload, dict):
        raise ValueError("activity_undone payload must be an object")
    _str(payload, "group_id", "activity_undone")
    _str(payload, "actor", "activity_undone")
    if not isinstance(payload.get("proposal_ids") or [], list):
        raise ValueError("activity_undone payload.proposal_ids must be a list")


def _validate_finding_sighted(store, entity_type, entity_key, payload) -> None:
    """The SAME finding seen again, in another document. Proposal ids are content-addressed, so a
    second document stating "Kestrel Growth Partners" collides with the first document's proposal
    and its evidence would otherwise be dropped — making real corroboration invisible. This keeps
    the second citation (spans only, validated like any proposal evidence)."""
    from ..proposals import validate_evidence
    if not isinstance(payload, dict):
        raise ValueError("finding_sighted payload must be an object")
    _str(payload, "proposal_id", "finding_sighted")
    ev = payload.get("evidence")
    if not isinstance(ev, list) or not ev:
        raise ValueError("finding_sighted payload.evidence must be a non-empty list of spans")
    validate_evidence(ev, "finding_sighted payload.evidence")


TRUST_UPGRADES = ("auto",)


def _validate_trust_upgraded(store, entity_type, entity_key, payload) -> None:
    """A TENTATIVE fact the policy now accepts outright (a second independent source arrived, or
    its type earned autonomy): the acceptance it names is `auto` from here on. Read off the log;
    it changes no projection row — the fact is already in the graph."""
    if not isinstance(payload, dict):
        raise ValueError("trust_upgraded payload must be an object")
    _str(payload, "proposal_id", "trust_upgraded")
    if payload.get("to") not in TRUST_UPGRADES:
        raise ValueError(f"trust_upgraded 'to' must be one of {TRUST_UPGRADES}")
    _str(payload, "rule", "trust_upgraded")


TENTATIVE_SETTINGS = ("on", "off", "auto")


# cg32 (canongraph/autonomy/volume.py, agent_review.py): the review-volume switches.
SWITCH_SETTINGS = ("set_aside", "known", "agent_review")
SWITCH_VALUES = ("on", "off")


def _validate_autonomy_setting(store, entity_type, entity_key, payload) -> None:
    """A per-memory autonomy setting a person chose (admin): `tentative` — on / off / auto (auto =
    on only while the local model can veto) — and (cg32) the review-volume switches `set_aside`,
    `known` and `agent_review` (on / off). At least one setting per event."""
    if not isinstance(payload, dict):
        raise ValueError("autonomy_setting payload must be an object")
    present = [k for k in ("tentative",) + SWITCH_SETTINGS if k in payload]
    if not present:
        raise ValueError("autonomy_setting names no setting")
    if "tentative" in payload and payload.get("tentative") not in TENTATIVE_SETTINGS:
        raise ValueError(f"autonomy_setting tentative must be one of {TENTATIVE_SETTINGS}")
    for k in SWITCH_SETTINGS:
        if k in payload and payload[k] not in SWITCH_VALUES:
            raise ValueError(f"autonomy_setting {k} must be one of {SWITCH_VALUES}")
    _str(payload, "actor", "autonomy_setting")


def _ids(payload, kind):
    ids = payload.get("proposal_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
        raise ValueError(f"{kind} payload.proposal_ids must be a non-empty list of ids")


def _validate_set_aside(store, entity_type, entity_key, payload) -> None:
    """cg32 — pending findings SET ASIDE as zero-value (mentioned once, connected to nothing,
    carrying no value, not grounded in a table), by the policy (`policy:set-aside`). Contentless:
    ids, a reason code per id, the actor. Reversible (`proposal_restored`)."""
    if not isinstance(payload, dict):
        raise ValueError("proposal_set_aside payload must be an object")
    _ids(payload, "proposal_set_aside")
    _str(payload, "actor", "proposal_set_aside")
    if not isinstance(payload.get("reasons") or {}, dict):
        raise ValueError("proposal_set_aside payload.reasons must be an object")


def _validate_restored(store, entity_type, entity_key, payload) -> None:
    """cg32 — set-aside findings back in Needs you: by the policy (they earned a place: a second
    mention, an edge, a value) or by a person (an undo, a Restore) — a person's restore pins the
    finding, so the policy never sets it aside again."""
    if not isinstance(payload, dict):
        raise ValueError("proposal_restored payload must be an object")
    _ids(payload, "proposal_restored")
    _str(payload, "actor", "proposal_restored")


def _apply_set_aside(store, cursor, ev, ctx) -> None:
    store._set_proposal_status_rows(cursor, ev["payload"].get("proposal_ids") or [],
                                    "pending", "set_aside")


def _apply_restored(store, cursor, ev, ctx) -> None:
    store._set_proposal_status_rows(cursor, ev["payload"].get("proposal_ids") or [],
                                    "set_aside", "pending")


AGENT_DECISIONS = ("accept", "reject", "merge", "resolve", "unsure", "propose",
                   # cg34 (autonomy/doubts.py): a lone node's decisions
                   "set_aside", "keep")
AGENT_ITEMS = ("proposal", "conflict", "conflict_group", "schema", "node")


def _validate_agent_reviewed(store, entity_type, entity_key, payload) -> None:
    """cg32 — an AGENT's review decision on one item (a pending proposal or an open conflict),
    with its reason, whether it was APPLIED or held for a person (and why), and the run it belongs
    to. The decision a person can audit (`agent_review_audited`) and undo with the run."""
    if not isinstance(payload, dict):
        raise ValueError("agent_reviewed payload must be an object")
    if payload.get("item") not in AGENT_ITEMS:
        raise ValueError(f"agent_reviewed item must be one of {AGENT_ITEMS}")
    _str(payload, "id", "agent_reviewed")
    if payload.get("decision") not in AGENT_DECISIONS:
        raise ValueError(f"agent_reviewed decision must be one of {AGENT_DECISIONS}")
    _str(payload, "reason", "agent_reviewed")
    _str(payload, "actor", "agent_reviewed")
    if not isinstance(payload.get("applied"), bool):
        raise ValueError("agent_reviewed payload.applied must be a boolean")


AUDIT_VERDICTS = ("right", "wrong", "unsure")


def _validate_agent_audited(store, entity_type, entity_key, payload) -> None:
    """cg32 — a PERSON's audit of one agent decision (engine-chosen sample): right / wrong /
    unsure. These answers measure the agent's accuracy per stratum; they never calibrate an
    extractor (that is `spotcheck_answered`'s alone)."""
    if not isinstance(payload, dict):
        raise ValueError("agent_review_audited payload must be an object")
    if payload.get("item") not in AGENT_ITEMS:
        raise ValueError(f"agent_review_audited item must be one of {AGENT_ITEMS}")
    _str(payload, "id", "agent_review_audited")
    if payload.get("verdict") not in AUDIT_VERDICTS:
        raise ValueError(f"agent_review_audited verdict must be one of {AUDIT_VERDICTS}")
    _str(payload, "answered_by", "agent_review_audited")


def _validate_fact_vetoed(store, entity_type, entity_key, payload) -> None:
    """The local model's check doubted TENTATIVE facts: their fact + acceptance events were
    purged at append time (like `activity_undone`) and they are pending again. `restore` carries
    those events verbatim so a person's undo can put them back exactly — which is why this marker,
    unlike a retraction, is not contentless: it holds what the graph held a moment ago, no more."""
    if not isinstance(payload, dict):
        raise ValueError("fact_vetoed payload must be an object")
    _str(payload, "actor", "fact_vetoed")
    if not isinstance(payload.get("proposal_ids"), list) or not payload["proposal_ids"]:
        raise ValueError("fact_vetoed payload.proposal_ids must be a non-empty list")
    if not isinstance(payload.get("restore") or [], list):
        raise ValueError("fact_vetoed payload.restore must be a list of events")


def _apply_nothing(store, cursor, ev, ctx) -> None:
    """`activity_undone` materializes by PURGING the undone events at append time (exactly like
    `retraction`), and forces a full replay so the purge is reflected. Nothing is left to apply."""
    return None


register(KindHandler("spotcheck_answered", _validate_spotcheck_answered, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("autonomy_policy_changed", _validate_policy_changed, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("finding_scored", _validate_finding_scored, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("finding_sighted", _validate_finding_sighted, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("trust_upgraded", _validate_trust_upgraded, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("autonomy_setting", _validate_autonomy_setting, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("proposal_set_aside", _validate_set_aside, is_marker=True,
                     forces_full_replay=False, materializes=True, apply=_apply_set_aside))
register(KindHandler("proposal_restored", _validate_restored, is_marker=True,
                     forces_full_replay=False, materializes=True, apply=_apply_restored))
register(KindHandler("agent_reviewed", _validate_agent_reviewed, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("agent_review_audited", _validate_agent_audited, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("fact_vetoed", _validate_fact_vetoed, is_marker=True,
                     forces_full_replay=True, materializes=True, apply=_apply_nothing))
register(KindHandler("activity_undone", _validate_activity_undone, is_marker=True,
                     forces_full_replay=True, materializes=True, apply=_apply_nothing))


# cg119 (canongraph/autonomy/legacy_prose.py): "this project's earlier tagger links were reviewed
# once". Read off the log, never projected - a build that does not know it skips it on replay.
from . import legacy_prose as _legacy_prose  # noqa: E402

register(KindHandler(_legacy_prose.KIND, _legacy_prose.validate, is_marker=False,
                     forces_full_replay=False, materializes=False))
